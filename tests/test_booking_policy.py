from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest

from app.extensions import db
from app.models.booking_policy import BookingPolicy
from app.models.camping import PreReservation
from app.models.user import ActivityLog
from app.services.reservation_service import archive_expired_pre_reservations
from test_payment_holds import ADMIN, CHECK, PAYLOAD, START, WEB, reception, stock


SETTINGS = '/admin/camping/plazos'
STAFF = '/api/admin/availability'
PUBLIC = '/api/public/availability'


def settings(hours=24, months=None, version=0):
    return dict(version=version, hold_mode='unlimited' if hours is None else 'limited',
                hold_hours=hours, calendar_mode='unlimited' if months is None else 'limited',
                advance_months=months)


def save(client, *args, **kwargs):
    response = client.post(SETTINGS, data=settings(*args, **kwargs))
    assert response.status_code == 302 and response.location.endswith(SETTINGS)


def test_policy_is_private_versioned_and_audited(reception):
    client, _, _ = reception
    anonymous = client.application.test_client()
    assert anonymous.get(SETTINGS).status_code in (302, 401)
    assert anonymous.post(SETTINGS, data=settings(None, 1)).status_code in (302, 401)
    assert anonymous.get(STAFF).status_code in (302, 401)
    assert 'Plazos de reservas' in client.get('/admin/opciones').text
    assert SETTINGS in client.get(ADMIN).text
    assert '24 horas' in client.get(SETTINGS).text
    save(client, 48, 2)
    page = client.get(SETTINGS)
    assert page.cache_control.no_store and '48 horas' in page.text and '31/05/2030' in page.text
    assert client.post(SETTINGS, data=settings(None, 0)).status_code == 409
    assert client.get(CHECK).json['policy'] == {
        'today': '2030-03-01', 'hold_hours': 48, 'last_checkout': '2030-06-01', 'version': 1,
    }
    limits = anonymous.get('/api/public/booking-policy')
    assert limits.cache_control.no_store and limits.json == client.get(CHECK).json['policy']
    event = ActivityLog.query.filter_by(action='BOOKING_POLICY_UPDATE').one()
    assert event.username == 'Ana' and '24 horas' in event.details and '48 horas' in event.details
    save(client, 24, None, 1)
    assert client.get(CHECK).json['policy']['last_checkout'] is None


@pytest.mark.parametrize('invalid', [
    {'hold_hours': '0'}, {'hold_hours': '-1'}, {'hold_hours': '0.5'}, {'hold_hours': ''},
    {'advance_months': '-1'}, {'advance_months': '1.2'}, {'advance_months': '9' * 100},
    {'hold_mode': 'bad'}, {'calendar_mode': ''},
])
def test_invalid_settings_cannot_partially_update(reception, invalid):
    client, _, _ = reception
    assert client.post(SETTINGS, data={**settings(48, 3), **invalid}).status_code == 400
    assert client.get(CHECK).json['policy']['hold_hours'] == 24
    assert client.get(CHECK).json['policy']['last_checkout'] is None
    assert ActivityLog.query.filter_by(action='BOOKING_POLICY_UPDATE').count() == 0


@pytest.mark.parametrize('source', ['web', 'telefono', 'ventanilla'])
def test_custom_timeout_and_resend_survive_changes(reception, source):
    client, clock, messages = reception
    save(client, 6)
    if source == 'web':
        response = client.post(WEB, json=PAYLOAD)
        assert response.status_code == 201 and response.json['hold_hours'] == 6
        assert response.json['expires_at'] == '2030-03-02T08:30:00+00:00'
    else:
        assert client.post(ADMIN, data={**PAYLOAD, 'source': source}).status_code == 302
    assert '6 horas' in messages[0].body and '05:30' in messages[0].html
    save(client, None, 0, 1)
    clock[0] += timedelta(hours=6) - timedelta(microseconds=1)
    assert stock(client) == [0, 0, 1]
    assert client.post(ADMIN + '/1/resend').status_code == 302
    assert len(messages) == 2 and '6 horas' in messages[1].body
    clock[0] += timedelta(microseconds=1)
    assert stock(client) == [1, 1, 1]
    assert archive_expired_pre_reservations() == 1
    original = PreReservation.query.one()
    assert original.archived_at == START + timedelta(hours=6) and '24 horas' not in original.archive_reason
    assert client.post(WEB, json=PAYLOAD).json['expires_at'] is None


@pytest.mark.parametrize(('lang', 'text'), [
    ('es', 'no vence automáticamente'), ('en', 'does not expire automatically'),
    ('pt', 'não expira automaticamente'), ('zh', '不会自动过期'),
])
def test_indefinite_hold_can_be_confirmed_and_never_leaks_storage_value(reception, lang, text):
    client, clock, messages = reception
    save(client, None)
    request = {**PAYLOAD, 'lang': lang, 'check_in': '2030-05-02', 'check_out': '2030-05-04',
               'request_id': str(uuid4()), 'expected_policy_version': 1}
    response = client.post(WEB, json=request)
    assert response.status_code == 201 and response.json['expires_at'] is None
    assert response.json['hold_hours'] is None and '9999' not in response.text
    assert PreReservation.query.one().to_admin_dict()['expires_at'] is None
    save(client, 1, 0, 1)
    clock[0] += timedelta(days=10)
    assert archive_expired_pre_reservations() == 0
    replay = client.post(WEB, json=request)
    assert replay.status_code == 200 and replay.json['code'] == response.json['code']
    assert len(messages) == 1
    for path in [ADMIN, ADMIN + '/export']:
        page = client.get(path)
        assert 'Sin vencimiento automático' in page.text and '9999' not in page.text
    client.post(ADMIN + '/1/resend')
    for message in messages:
        assert text in message.body and text in message.html
        assert '9999' not in message.body and '24 hora' not in message.body
    assert client.post(ADMIN + '/1/confirm', data={'payment_method': 'whatsapp'}).status_code == 302
    assert PreReservation.query.one().status == 'confirmado'
    assert text not in messages[-1].body


def test_no_automatic_release_until_cancellation(reception):
    client, clock, _ = reception
    save(client, None)
    request = {**PAYLOAD, 'check_in': '2030-03-20', 'check_out': '2030-03-22'}
    assert client.post(ADMIN, data={**request, 'source': 'telefono'}).status_code == 302
    clock[0] += timedelta(days=5)
    assert client.post(WEB, json=request).status_code == 409
    client.post(ADMIN + '/1/archive', data={'reason': 'Cambio de planes'})
    assert client.post(WEB, json=request).status_code == 201


def test_calendar_limits_nights_only_for_public_channel(reception):
    client, _, messages = reception
    save(client, 1, 0)
    dates = dict(start_date='2030-03-31', end_date='2030-04-03', service_id=1)
    public = client.get(PUBLIC, query_string=dates)
    assert public.cache_control.no_store and public.json['policy']['last_checkout'] == '2030-04-01'
    service = public.json['services'][0]
    assert service['available_units'] == 0 and [d['available_units'] for d in service['days']] == [1, 0, 0]
    assert client.get(STAFF, query_string=dates).json['services'][0]['available_units'] == 1
    for arrival in ('2030-03-31', '2030-04-01'):
        result = client.post(WEB, json={**PAYLOAD, 'check_in': arrival, 'check_out': '2030-04-02',
                                      'source': 'telefono', 'advance_months': 12})
        assert result.status_code == 409 and '01/04/2030' in result.json['error']
    assert not messages and not PreReservation.query.count()
    assert client.post(WEB, json={**PAYLOAD, 'check_in': '2030-03-31', 'check_out': '2030-04-01'}).status_code == 201
    assert '1 hora para pagar' in messages[0].body
    client.post(ADMIN, data={**PAYLOAD, 'source': 'ventanilla', 'check_in': '2030-04-01', 'check_out': '2030-04-02'})
    assert PreReservation.query.filter_by(source='ventanilla').one().status == 'pendiente'


def test_rolling_calendar_uses_uruguay_midnight_and_leap_day(reception):
    client, clock, messages = reception
    clock[0] = datetime(2032, 1, 1, 2, 59, 59)
    save(client, 72, 2)
    assert client.get(CHECK).json['policy']['last_checkout'] == '2032-03-01'
    assert BookingPolicy.load().last_checkout(date(2032, 1, 31)) == date(2032, 4, 1)
    data = {**PAYLOAD, 'check_in': '2032-02-29', 'check_out': '2032-03-02'}
    assert client.post(WEB, json=data).status_code == 409
    clock[0] += timedelta(seconds=1)
    assert client.get(CHECK).json['policy']['last_checkout'] == '2032-04-01'
    assert client.post(WEB, json={**data, 'expected_policy_version': 0}).status_code == 409
    assert not messages and not PreReservation.query.count()
    assert client.post(WEB, json={**data, 'expected_policy_version': 1}).status_code == 201
    assert '72 horas' in messages[0].html


def test_previous_schema_keeps_working_until_migration(reception):
    client, _, _ = reception
    BookingPolicy.__table__.drop(db.engine)
    assert client.get('/ready').status_code == 200
    assert client.get(SETTINGS).status_code == 503
    assert client.post(SETTINGS, data=settings(None, 0)).status_code == 503
    assert client.get(CHECK).json['policy']['last_checkout'] is None
    assert client.post(WEB, json=PAYLOAD).json['hold_hours'] == 24
    assert stock(client) == [0, 0, 1]


def test_front_desk_rechecks_payment_terms_and_keeps_the_form(reception):
    client, _, messages = reception
    assert 'name="expected_policy_version" value="0"' in client.get(ADMIN + '?new=1').text
    save(client, 36, 0)
    draft = {**PAYLOAD, 'source': 'telefono', 'expected_policy_version': '0'}
    rejected = client.post(ADMIN, data=draft)
    assert 'Cambiaron las condiciones' in rejected.text and PAYLOAD['full_name'] in rejected.text
    assert 'name="expected_policy_version" value="1"' in rejected.text
    assert not messages and not PreReservation.query.count()
    assert client.post(ADMIN, data={**draft, 'expected_policy_version': '1'}).status_code == 302
    assert PreReservation.query.one().hold_hours == 36


def test_pending_bookings_keep_their_old_deadline_when_calendar_closes(reception):
    client, clock, messages = reception
    data = {**PAYLOAD, 'check_in': '2030-06-01', 'check_out': '2030-06-04'}
    assert client.post(WEB, json=data).status_code == 201
    save(client, None, 0)
    assert PreReservation.query.one().payment_deadline == START + timedelta(hours=24)
    clock[0] += timedelta(hours=24)
    assert archive_expired_pre_reservations() == 1
    assert PreReservation.query.one().status == 'expirado'
    assert len(messages) == 1
