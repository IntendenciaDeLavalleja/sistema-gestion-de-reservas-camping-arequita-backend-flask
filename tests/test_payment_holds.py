from datetime import datetime, timedelta
from io import BytesIO
from uuid import uuid4

import pytest
from flask import g
from PIL import Image

from app import create_app
from app.config import Config
from app.extensions import db, mail
from app.models.camping import CampingService, PreReservation
from app.models.user import ActivityLog, AdminUser
from app.services import reservation_service as stays
from app.services.email_service import ReservationConnection
from app.services.minio_service import minio_service, prepare_photo

ADMIN = '/admin/camping/pre-reservations'
WEB = '/api/public/pre-reservations'
CHECK = '/api/public/availability?start_date=2030-03-02&end_date=2030-03-05'
PAYLOAD = dict(service_id=1, full_name='Ana García', email='ana@example.com', phone='+598 99 123 456',
               check_in='2030-03-02', check_out='2030-03-04', guests=3, lang='es')
START = datetime(2030, 3, 2, 2, 30)


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = 'only-for-tests'
    SQLALCHEMY_DATABASE_URI = 'sqlite://'
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    MAIL_DEFAULT_SENDER = 'camping@example.com'
    PAYMENT_PHONE = '+598 4440 2503'
    MAIL_SUPPRESS_SEND = True


@pytest.fixture
def reception(monkeypatch):
    clock = [START]
    monkeypatch.setattr(stays, 'utc_now', lambda: clock[0])
    monkeypatch.setattr(stays, 'camping_today', lambda: (clock[0] - timedelta(hours=3)).date())
    monkeypatch.setattr('app.admin.routes_components.pre_reservations.utc_now', lambda: clock[0])
    monkeypatch.setattr('app.admin.routes_components.pre_reservations.camping_today', stays.camping_today)
    monkeypatch.setattr('app.admin.routes.utc_now', lambda: clock[0])
    monkeypatch.setattr('app.admin.routes.camping_today', stays.camping_today)
    monkeypatch.setattr('app.admin.routes_components.booking_policy.camping_today', stays.camping_today)
    monkeypatch.setattr('app.api.camping_today', stays.camping_today)
    monkeypatch.setattr('app.init_redis', lambda app: app.config.update(REDIS_AVAILABLE=False))
    monkeypatch.setattr(minio_service, 'init_app', lambda app: None)
    app = create_app(TestConfig)
    # Las pruebas consultan SQL dentro de un contexto compartido. Renovar la identidad
    # en cada petición, como hace Flask al crear un contexto por petición en producción.
    @app.before_request
    def refresh_identity():
        g.pop('_login_user', None)

    with app.app_context():
        db.create_all()
        service = CampingService(
            slug='sauce', service_type='cabin', name_es='Sauce', name_en='Sauce', name_pt='Sauce',
            description_es='Casa', description_en='House', description_pt='Casa', price=1500,
            total_units=1, available_units=1, capacity=4, is_active=True,
        )
        db.session.add_all([service, AdminUser(username='Ana', email='admin@example.com')])
        db.session.commit()
        client = app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = '1'
            session['_fresh'] = True
        with mail.record_messages() as messages:
            yield client, clock, messages


def stock(client):
    result = client.get(CHECK)
    assert result.status_code == 200 and result.cache_control.no_store
    return [day['available_units'] for day in result.json['services'][0]['days']]


@pytest.mark.parametrize('source', ['telefono', 'ventanilla', 'web'])
def test_hold_expires_at_exact_deadline_without_cron_and_keeps_history(reception, source):
    client, clock, messages = reception
    if source == 'web':
        response = client.post(WEB, json=PAYLOAD)
        assert response.status_code == 201 and response.json['email_sent']
        assert response.json['expires_at'] == '2030-03-03T02:30:00+00:00'
        assert response.json['payment_email'] == TestConfig.PAYMENT_EMAIL
        assert response.json['payment_phone'] == TestConfig.PAYMENT_PHONE
        assert len(messages) == 1
        for body in (messages[0].body, messages[0].html):
            for text in ('24 horas', '02/03/2030 a las 23:30', 'Llamá a recepción al +598 4440 2503',
                         'para consultar dónde realizar el pago',
                         'ventanilla', 'comprobante', response.json['code']):
                assert text in body
            assert '@' not in body and 'mailto:' not in body
        assert 'href="tel:+59844402503"' in messages[0].html
        assert messages[0].recipients == [PAYLOAD['email']]
        assert not messages[0].reply_to
    else:
        result = client.post(ADMIN, data={**PAYLOAD, 'source': source, 'email': ''})
        assert result.status_code == 302 and not messages
    item = PreReservation.query.one()
    assert item.source == source and item.expires_at - item.created_at == timedelta(hours=24)
    assert stock(client) == [0, 0, 1]
    clock[0] += timedelta(hours=24) - timedelta(microseconds=1)
    assert stock(client) == [0, 0, 1]
    assert client.post(WEB, json=PAYLOAD).status_code == 409
    clock[0] += timedelta(microseconds=1)
    assert stock(client) == [1, 1, 1]
    assert client.get('/api/public/services').json[0]['available'] == 1
    client.post(f'{ADMIN}/1/confirm', data={'payment_method': 'email'})
    item = PreReservation.query.one()
    assert item.status == 'expirado' and item.confirmed_at is None
    assert client.post(WEB, json=PAYLOAD).status_code == 201
    assert stock(client) == [0, 0, 1]
    assert 'otra reserva vencida' in client.get(ADMIN).text


@pytest.mark.parametrize('method', ['ventanilla', 'email', 'whatsapp', 'presencial'])
def test_only_staff_can_confirm_payment_exactly_once(reception, method):
    client, clock, messages = reception
    response = client.post(WEB, json=PAYLOAD)
    assert response.status_code == 201
    token = PreReservation.query.one().confirmation_token
    assert client.get(f'{WEB}/confirm?token={token}').status_code == 410
    client.post(f'{ADMIN}/1/confirm')
    assert PreReservation.query.one().status == 'pendiente'
    client.post(f'{ADMIN}/1/confirm', data={'payment_method': method})
    assert len(messages) == 2 and 'Reserva confirmada' in messages[1].subject
    assert 'dónde realizar el pago' not in messages[1].body
    if method == 'whatsapp':
        assert 'Comprobante por WhatsApp' in client.get(ADMIN).text
        assert 'Comprobante por WhatsApp' in client.get(ADMIN + '/export').text
    clock[0] += timedelta(hours=25)
    client.post(f'{ADMIN}/1/confirm', data={'payment_method': 'email'})
    item = PreReservation.query.one()
    assert (item.status, item.payment_method, item.confirmed_by) == ('confirmado', method, 'Ana')
    assert stock(client) == [0, 0, 1]
    client.post(f'{ADMIN}/1/archive', data={'reason': 'Cambio', 'expected_status': 'pendiente'})
    client.post(f'{ADMIN}/1/archive', data={'reason': ' '})
    assert stock(client) == [0, 0, 1]
    client.post(f'{ADMIN}/1/archive', data={'reason': 'Desistió'})
    client.post(f'{ADMIN}/1/archive', data={'reason': 'Otro motivo'})
    item = PreReservation.query.one()
    assert (item.archive_reason, item.cancelled_by) == ('Desistió', 'Ana')
    assert stock(client) == [1, 1, 1]


def test_history_filters_export_and_cannot_rewrite_expiry(reception):
    client, clock, _ = reception
    client.post(ADMIN, data={**PAYLOAD, 'source': 'telefono'})
    clock[0] += timedelta(hours=24)
    client.post(ADMIN, data={**PAYLOAD, 'source': 'ventanilla', 'email': '', 'phone': '099-123-456'})
    client.post(f'{ADMIN}/1/archive', data={'reason': 'No corresponde'})
    assert PreReservation.query.order_by(PreReservation.id).first().status == 'expirado'
    assert '2 reservas' in client.get(ADMIN + '?contact=2').text
    for query in ['ANA', '099 123 456', 'ana@example.com', PreReservation.query.first().code]:
        search = client.post(ADMIN + '/search?status=expirado&source=telefono', data={'q': query})
        assert query not in search.location
        page = client.get(search.location)
        assert '1 reserva' in page.text and 'Vencida' in page.text
        export = client.get(ADMIN + '/export?' + search.location.split('?')[1])
        assert 'Vencida' in export.text and 'Ventanilla' not in export.text
        assert export.text.count('\n') == 2
    client.post(ADMIN + '/search', data={'q': 'sin coincidencias'})
    assert client.get(ADMIN + '/export?' + search.location.split('?')[1]).text.count('\n') == 1
    assert '0 reservas' in client.get(ADMIN + '?source=web').text


def test_email_failure_retry_and_repeated_post_do_not_reserve_twice(reception, monkeypatch):
    client, clock, messages = reception
    data = {**PAYLOAD, 'request_id': str(uuid4())}
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError('SMTP offline')
        patch.setattr(ReservationConnection, 'send', fail)
        response = client.post(WEB, json=data)
    assert response.status_code == 201 and not response.json['email_sent']
    assert 'Correo sin enviar' in client.get(ADMIN).text
    assert client.post(WEB, json=data).json['code'] == response.json['code']
    assert PreReservation.query.count() == 1
    public_event = ActivityLog.query.filter_by(action='PRE_RESERVATION_CREATE_WEB').one()
    assert response.json['code'] in public_event.details
    assert PAYLOAD['email'] not in public_event.details
    clock[0] += timedelta(hours=2)
    client.post(f'{ADMIN}/1/resend')
    item = PreReservation.query.one()
    assert item.email_state == 'sent' and len(messages) == 1
    assert item.expires_at == START + timedelta(hours=24)


def test_paid_at_reception_and_stock_protection(reception):
    client, clock, _ = reception
    client.post(ADMIN, data={**PAYLOAD, 'source': 'ventanilla', 'payment_method': 'presencial', 'email': ''})
    assert PreReservation.query.one().status == 'confirmado'
    client.post(f'{ADMIN}/1/check-in')
    assert PreReservation.query.one().status == 'confirmado'
    details = dict(name_es='Sauce', description_es='Casa', service_type='cabin',
                   capacity=4, total_units=2, available_units='', price=1500, is_active='on')
    for update in [{'available_units': 0}, {'capacity': 2}]:
        client.post('/admin/camping/services/1/edit', data={**details, **update})
        service = CampingService.query.one()
        assert service.available_units == 1 and service.capacity == 4
    client.post('/admin/camping/services/1/edit', data=details)
    assert stock(client) == [1, 1, 2]
    clock[0] += timedelta(hours=12)
    client.post(f'{ADMIN}/1/check-in')
    assert PreReservation.query.one().status == 'activo'
    client.post(f'{ADMIN}/1/complete')
    assert PreReservation.query.one().status == 'completado'
    assert stock(client) == [2, 2, 2]
    client.post('/admin/camping/services/1/delete')
    assert CampingService.query.count() == PreReservation.query.count() == 1


def test_pre_reservation_validation(reception):
    client, _, messages = reception
    for bad in [{'phone': 'abcdef'}, {'guests': 5}, {'check_in': '2029-12-30'},
                {'check_out': '2030-03-02'}, {'full_name': []}, {'check_out': '2033-03-02'}]:
        assert client.post(WEB, json={**PAYLOAD, **bad}).status_code == 400
    assert not messages and not PreReservation.query.count()


def test_readiness_requires_booking_schema(reception):
    client, _, _ = reception
    assert client.get('/ready').status_code == 200
    PreReservation.__table__.drop(db.engine)
    assert client.get('/ready').status_code == 503
    assert client.get('/health').status_code == 200


@pytest.mark.parametrize(('lang', 'term'), [('en', '24 hours'), ('pt', '24 horas'), ('zh', '24小时')])
def test_email_language(reception, lang, term):
    client, _, messages = reception
    assert client.post(WEB, json={**PAYLOAD, 'lang': lang}).status_code == 201
    for body in (messages[0].body, messages[0].html):
        assert term in body and TestConfig.PAYMENT_PHONE in body
        assert '@' not in body and 'mailto:' not in body


def test_original_quote_survives_price_changes(reception):
    client, _, messages = reception
    assert client.post(WEB, json={**PAYLOAD, 'expected_rate': 1700}).status_code == 409
    receipt = client.post(WEB, json={**PAYLOAD, 'expected_rate': 1500, 'expected_currency': 'UYU'})
    assert receipt.json['estimated_total'] == 3000
    CampingService.query.one().price = 2100
    db.session.commit()
    client.post(f'{ADMIN}/1/confirm', data={'payment_method': 'email'})
    assert 'UYU 3.000' in client.get(ADMIN).text
    assert 'UYU 3.000' in messages[-1].body


def test_photo_upload_accepts_mobile_images_and_rejects_non_images():
    from werkzeug.datastructures import FileStorage
    for fmt in ('JPEG', 'PNG', 'WEBP'):
        image = BytesIO()
        Image.new('RGB', (20, 20)).save(image, fmt)
        image.seek(0)
        assert Image.open(BytesIO(prepare_photo(FileStorage(image)))).format == 'WEBP'
    with pytest.raises(ValueError):
        prepare_photo(FileStorage(BytesIO(b'Not a photo')))
