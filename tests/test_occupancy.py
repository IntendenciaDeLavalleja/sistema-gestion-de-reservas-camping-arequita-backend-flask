import csv
from datetime import datetime, timedelta
from io import StringIO
from uuid import uuid4

import pytest

from app import create_app
from app.config import Config
from app.extensions import db, mail
from app.models.camping import CampingService, PreReservation
from app.models.user import AdminUser
from app.services.minio_service import minio_service
from app.services.occupancy import current_occupancy, occupancy_history


LIVE = '/admin/camping/ocupacion'
HISTORY = LIVE + '/historial'
NOW = datetime(2030, 2, 10, 18)  # 15:00 en Uruguay
TODAY = NOW.date()
DAY = timedelta(days=1)


class OccupancyConfig(Config):
    TESTING = True
    SECRET_KEY = 'test-occupancy-only'
    SQLALCHEMY_DATABASE_URI = 'sqlite://'
    RATELIMIT_ENABLED = False
    WTF_CSRF_ENABLED = False
    MAIL_SUPPRESS_SEND = True


def add_service(index, kind, name, visible=True):
    db.session.add(CampingService(
        id=index, slug=f'test-{index}', service_type=kind, name_es=name, name_en=name, name_pt=name,
        description_es='Test', description_en='Test', description_pt='Test',
        capacity=8, total_units=20, available_units=20, is_active=visible,
    ))


def stay(service, people, status='activo', entered=NOW, left=None, start=TODAY, end=TODAY + DAY):
    booking = PreReservation(
        service_id=service, code=uuid4().hex[:12], guests=people, status=status, full_name='Titular privado',
        email='privado@example.org', phone='099123456', confirmation_token=uuid4().hex,
        expires_at=NOW + DAY, check_in=start, check_out=end, checked_in_at=entered, completed_at=left,
    )
    db.session.add(booking)
    return booking


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr('app.init_redis', lambda app: app.config.update(REDIS_AVAILABLE=False))
    monkeypatch.setattr(minio_service, 'init_app', lambda app: None)
    monkeypatch.setattr('app.admin.routes_components.occupancy.utc_now', lambda: NOW)
    monkeypatch.setattr('app.admin.routes_components.pre_reservations.utc_now', lambda: NOW)
    monkeypatch.setattr('app.admin.routes_components.pre_reservations.camping_today', lambda: TODAY)
    monkeypatch.setattr('app.services.reservation_service.utc_now', lambda: NOW)
    monkeypatch.setattr('app.services.reservation_service.camping_today', lambda: TODAY)
    app = create_app(OccupancyConfig)
    with app.app_context():
        db.create_all()
        add_service(1, 'cabin', 'Sauce')
        add_service(2, 'cabin', 'Ceibo', visible=False)
        add_service(3, 'camping', 'Parcelas')
        add_service(4, 'motorhome', 'Rodantes')
        add_service(5, 'legacy', '=Anterior')
        db.session.add_all([
            AdminUser(id=1, username='Recepción', email='recepcion@example.org'),
            AdminUser(id=2, username='Gerencia', email='gerencia@example.org', is_superuser=True),
        ])
        db.session.commit()
    return app


def signed_in(panel, account=1):
    client = panel.test_client()
    with client.session_transaction() as session:
        session['_user_id'] = str(account)
        session['_fresh'] = True
    return client


def test_only_admins_can_consult_and_empty_views_are_usable(panel):
    for url in (LIVE, HISTORY, HISTORY + '?format=csv'):
        assert panel.test_client().get(url).status_code in (302, 401)
        for user in (1, 2):
            result = signed_in(panel, user).get(url)
            assert result.status_code == 200 and result.cache_control.no_store
            if url == LIVE:
                assert 'No hay estadías activas' in result.text
                assert 'id="occupancy-total">0<' in result.text
            elif url == HISTORY:
                assert 'No hay estadías con presencia registrada' in result.text
            else:
                assert len(list(csv.reader(StringIO(result.text)))) == 8


def test_count_people_across_services_and_do_not_close_overdue_stays(panel):
    with panel.app_context():
        stay(1, 3, entered=NOW - 2 * DAY, start=TODAY - 2 * DAY, end=TODAY)
        stay(2, 2, 'active', entered=NOW - 3 * DAY, start=TODAY - 3 * DAY, end=TODAY - DAY)
        stay(3, 5)
        stay(4, 1)
        stay(5, 4, entered=None)
        stay(1, 2, 'completado', NOW - timedelta(hours=3), NOW - timedelta(hours=1))
        stay(3, 4, 'confirmado', entered=None)
        for state in ('pendiente', 'archivado_admin', 'expirado', 'pending'):
            stay(3, 6, state, entered=None)
        stay(1, 3, 'confirmed', entered=None, start=TODAY + DAY, end=TODAY + DAY * 2)
        db.session.commit()
        data = current_occupancy(NOW)
        assert data['total'].people == 15 and data['total'].stays == 5
        assert data['total'].due == 3 and data['total'].overdue == 2
        assert data['arrivals'] == 8 and data['departures'] == 2
        assert data['expected'] == 4 and data['undated'] == 4
        assert {k: v.people for k, v in data['groups'].items()} == {
            'cabin': 5, 'camping': 5, 'motorhome': 1, 'other': 4,
        }
    response = signed_in(panel).get(LIVE)
    assert response.status_code == 200
    assert 'id="occupancy-total">15<' in response.text and 'Revisá las salidas' in response.text
    assert 'Ceibo' in response.text and 'Titular privado' not in response.text
    with panel.app_context():
        assert PreReservation.query.filter_by(status='active').count() == 1


def test_overdue_links_group_people_and_open_only_the_matching_stays(panel):
    with panel.app_context():
        parties = [stay(1, people, entered=NOW - 4 * DAY, start=TODAY - 4 * DAY, end=TODAY - delay * DAY)
                   for people, delay in [(2, 2), (3, 2), (1, 1), (4, 0)]]
        db.session.commit()
        codes = [party.code for party in parties]
        assert current_occupancy(NOW)['overdue_dates'] == [(TODAY - 2 * DAY, 5), (TODAY - DAY, 1)]
    client = signed_in(panel)
    report = client.get(LIVE)
    assert '08/02/2030 · 5 personas' in report.text and '09/02/2030 · 1 persona' in report.text
    link = '/admin/camping/pre-reservations?status=activo&departure_date=2030-02-08&occupancy=1'
    assert link.replace('&', '&amp;') in report.text
    detail = client.get(link)
    assert detail.status_code == 200
    assert [code in detail.text for code in codes] == [True, True, False, False]
    assert 'Volver a Ocupación' in detail.text
    exported = client.get(link.replace('pre-reservations?', 'pre-reservations/export?'))
    assert [code in exported.text for code in codes] == [True, True, False, False]
    assert 'id="occupancy-total">10<' in client.get(LIVE).text


def test_normal_reservation_list_still_closes_overdue_stays(panel):
    with panel.app_context():
        stay(1, 3, entered=NOW - 3 * DAY, start=TODAY - 3 * DAY, end=TODAY - DAY)
        stay(1, 4, 'confirmado', entered=None)
        db.session.commit()
    client = signed_in(panel)
    reservations = '/admin/camping/pre-reservations'
    assert client.get(reservations + '?status=confirmado&occupancy=1').status_code == 200
    assert 'id="occupancy-total">3<' in client.get(LIVE).text
    assert client.get(reservations).status_code == 200
    live = client.get(LIVE).text
    assert 'id="occupancy-total">0<' in live and 'Salida registrada fuera de fecha' in live
    assert 'Salida registrada fuera de fecha' in client.get(HISTORY).text
    export = client.get(HISTORY + '?format=csv')
    rows = list(csv.DictReader(StringIO(export.data.decode('utf-8-sig'))))
    assert rows[-1]['Personas con salida registrada fuera de fecha'] == '3'
    assert rows[-2]['Personas con salida registrada fuera de fecha'] == '0'
    with panel.app_context():
        assert PreReservation.query.filter_by(status='completado').one().completed_at == NOW
        assert current_occupancy(NOW)['departures'] == 3


def test_existing_reception_actions_drive_report_without_extra_writes(panel):
    with panel.app_context():
        party = stay(3, 4, 'confirmado', entered=None)
        db.session.commit()
        url = f'/admin/camping/pre-reservations/{party.id}'
    client = signed_in(panel)
    with mail.record_messages() as messages:
        assert 'id="occupancy-total">0<' in client.get(LIVE).text
        assert client.post(url + '/check-in').status_code == 302
        assert 'id="occupancy-total">4<' in client.get(LIVE).text
        assert client.post(url + '/complete').status_code == 302
        assert 'id="occupancy-total">0<' in client.get(LIVE).text
        assert client.get(HISTORY).status_code == 200
        assert not messages
    with panel.app_context():
        assert PreReservation.query.one().status == 'completado'


def test_overnight_stays_ties_midnight_and_local_cutoff(panel):
    midnight = datetime(2030, 2, 10, 3)
    with panel.app_context():
        stay(1, 4, 'completado', midnight - 3 * DAY, midnight)
        stay(3, 2, 'completed', midnight - timedelta(minutes=1), midnight + timedelta(hours=1))
        stay(4, 3, 'completado', midnight + timedelta(hours=1), midnight + timedelta(hours=3))
        stay(2, 2, entered=midnight + timedelta(hours=2))
        stay(1, 8, 'confirmado', entered=None)
        stay(1, 3, 'activo', entered=NOW + timedelta(minutes=1))
        db.session.commit()
        days, skipped = occupancy_history(TODAY - DAY, TODAY, NOW)
        assert skipped == 0
        assert [(d.arrivals, d.departures, d.peak, d.closing) for d in days] == [(2, 0, 6, 6), (5, 9, 5, 2)]
        assert days[0].by_type == {'cabin': 4, 'camping': 2}
        assert days[0].peak_at.strftime('%H:%M') == '23:59'
        assert days[1].peak_at.strftime('%H:%M') == '02:00'
        today, _ = occupancy_history(TODAY, TODAY, NOW)
        assert today[0] == days[-1]
        assert current_occupancy(NOW)['total'].people == today[0].closing
    client = signed_in(panel)
    page = client.get(HISTORY + '?date_from=2030-02-09&date_to=2030-02-10')
    assert page.status_code == 200 and 'Pico de 6 el 09/02/2030' in page.text


def test_filtered_csv_excludes_unreliable_dates_and_contains_no_contact_data(panel):
    with panel.app_context():
        stay(2, 2)
        stay(1, 3)
        stay(3, 4)
        stay(5, 1)
        stay(1, 2, 'completado', NOW - DAY, None)
        stay(1, 2, 'completado', NOW, NOW - DAY)
        stay(1, 6, 'activo', entered=None)
        db.session.commit()
    client = signed_in(panel)
    for scope, count in [('cabin', 5), ('1', 3), ('2', 2), ('other', 1), ('motorhome', 0), ('', 10)]:
        query = dict(date_from='2030-02-10', date_to='2030-02-10', scope=scope)
        response = client.get(HISTORY, query_string={**query, 'format': 'csv'})
        assert response.status_code == 200 and response.mimetype == 'text/csv'
        assert 'attachment' in response.headers['Content-Disposition']
        assert not any(s in response.text for s in ('Titular privado', 'privado@example.org', '099123456'))
        rows = list(csv.DictReader(StringIO(response.data.decode('utf-8-sig'))))
        assert len(rows) == 1 and int(rows[0]['Personas al corte']) == count
        assert rows[0]['Hora del primer pico'] == ('15:00:00' if count else '')
        if scope == 'cabin':
            assert '3 estadías' in client.get(HISTORY, query_string=query).text
        if scope == 'other':
            assert rows[0]['Selección'] == 'Otros'
    safe = client.get(HISTORY + '?scope=5&format=csv')
    assert "'=Anterior" in safe.text


@pytest.mark.parametrize('query', [
    'date_from=2029-02-29', 'date_from=2030-02-10&date_to=2030-02-09',
    'date_to=2030-02-11', 'date_from=2028-02-10', 'date_from=0001-01-01',
    'scope=99999', 'scope=unrecognized&format=csv',
])
def test_history_rejects_invalid_filters_without_exporting_everything(panel, query):
    response = signed_in(panel).get(HISTORY + '?' + query)
    assert response.status_code == 400
    assert response.mimetype == 'text/html' and 'Restablecer filtros' in response.text
