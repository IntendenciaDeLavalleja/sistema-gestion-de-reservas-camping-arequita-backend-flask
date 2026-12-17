import csv
import re
from datetime import datetime
from io import StringIO

import pytest

from app import create_app
from app.config import Config
from app.extensions import db
from app.models.user import ActivityLog, AdminUser, TwoFactorCode
from app.services.minio_service import minio_service


ACCOUNTS = '/admin/administradores'
CREATE = f'{ACCOUNTS}/nuevo'
DELETE = f'{ACCOUNTS}/2/eliminar'
AUDIT = '/admin/audit-logs'
EXPORT = f'{AUDIT}/export'
PASSWORD = 'contraseña inicial de prueba'


class PanelConfig(Config):
    TESTING = True
    SECRET_KEY = 'isolated-admin-test'
    SQLALCHEMY_DATABASE_URI = 'sqlite://'
    RATELIMIT_ENABLED = False
    MAIL_SUPPRESS_SEND = True


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr('app.init_redis', lambda app: app.config.update(REDIS_AVAILABLE=False))
    monkeypatch.setattr(minio_service, 'init_app', lambda app: None)
    app = create_app(PanelConfig)
    with app.app_context():
        db.create_all()
        db.session.add_all([
            AdminUser(id=1, username='Encargada', email='encargada@example.org', is_superuser=True),
            AdminUser(id=2, username='Recepción', email='recepcion@example.org'),
        ])
        db.session.commit()
    return app


def signed_in(app, user_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session['_user_id'] = str(user_id)
        session['_fresh'] = True
    return client


def csrf_token(response):
    return re.search(r'name="csrf_token"[^>]*value="([^"]+)"', response.get_data(as_text=True)).group(1)


def account_data(token, **overrides):
    return dict({
        'csrf_token': token, 'username': 'Operadora', 'email': 'operadora@example.org',
        'role': 'admin', 'is_active': 'y', 'password': PASSWORD, 'password_confirmation': PASSWORD,
    }, **overrides)


def test_account_and_audit_routes_require_superadministrator(panel):
    assert panel.test_client().get(ACCOUNTS).status_code == 302
    receptionist = signed_in(panel, 2)
    tools = receptionist.get('/admin/opciones').get_data(as_text=True)
    assert ACCOUNTS not in tools and AUDIT not in tools
    for path in (ACCOUNTS, CREATE, f'{ACCOUNTS}/1/editar', AUDIT, EXPORT):
        assert receptionist.get(path).status_code == 403

    supervisor = signed_in(panel, 1)
    tools = supervisor.get('/admin/opciones').get_data(as_text=True)
    assert ACCOUNTS in tools and AUDIT in tools
    assert supervisor.get(f'{ACCOUNTS}/1/editar').status_code == 403
    assert supervisor.post(CREATE, data=account_data('')).status_code == 400

    token = csrf_token(supervisor.get(CREATE))
    with supervisor.session_transaction() as session:
        session_token = session['csrf_token']
    with receptionist.session_transaction() as session:
        session['csrf_token'] = session_token
    assert receptionist.post(CREATE, data=account_data(token, role='superadmin')).status_code == 403
    assert receptionist.post(f'{ACCOUNTS}/2/editar', data=account_data(token, role='superadmin')).status_code == 403
    data = dict(csrf_token=token, confirm_account='1:0', username='Encargada')
    assert receptionist.post(f'{ACCOUNTS}/1/eliminar', data=data).status_code == 403
    assert supervisor.post(f'{ACCOUNTS}/1/eliminar', data=data).status_code == 403
    assert supervisor.get(DELETE).status_code == 405
    assert supervisor.post(DELETE, data={'confirm_account': '2:0', 'username': 'Recepción'}).status_code == 400
    with panel.app_context():
        assert db.session.get(AdminUser, 2).is_superuser is False
        assert db.session.scalar(db.select(db.func.count(AdminUser.id))) == 2


@pytest.mark.parametrize('role', ('admin', 'superadmin'))
def test_create_account_and_sign_in_with_existing_2fa(panel, monkeypatch, role):
    supervisor = signed_in(panel, 1)
    data = account_data(csrf_token(supervisor.get(CREATE)), role=role)
    assert supervisor.post(CREATE, data=data).location == ACCOUNTS
    assert supervisor.post(CREATE, data=data).status_code == 400
    with panel.app_context():
        account = db.session.scalar(db.select(AdminUser).filter_by(email=data['email']))
        assert account.is_active and account.is_superuser == (role == 'superadmin')
        assert account.check_password(PASSWORD)
        activity = db.session.scalars(db.select(ActivityLog).filter_by(action='ADMIN_ACCOUNT_CREATE')).one()
        assert activity.user_id == 1 and account.username in activity.details
        assert PASSWORD not in activity.details

    sent = {}
    monkeypatch.setattr(
        'app.admin.routes_components.auth.send_2fa_email',
        lambda email, code: sent.update({email: code}),
    )
    operator = panel.test_client()
    login_token = csrf_token(operator.get('/admin/login'))
    with operator.session_transaction() as session:
        captcha = session['captcha_result']
    login = operator.post('/admin/login', data={
        'csrf_token': login_token, 'email': data['email'], 'password': PASSWORD, 'captcha': captcha,
    })
    assert login.location == '/admin/verify-2fa'
    token = csrf_token(operator.get(login.location))
    challenge = operator.post(login.location, data={'csrf_token': token, 'code': sent[data['email']]})
    assert challenge.status_code == 302
    assert operator.get(AUDIT).status_code == (200 if role == 'superadmin' else 403)


def test_edit_role_and_access_revokes_existing_sessions_and_codes(panel):
    supervisor = signed_in(panel, 1)
    receptionist = signed_in(panel, 2)
    with panel.app_context():
        db.session.add(TwoFactorCode(user_id=2, code='123456'))
        db.session.commit()
    assert receptionist.get('/admin/opciones').status_code == 200
    path = f'{ACCOUNTS}/2/editar'
    token = csrf_token(supervisor.get(path))
    data = account_data(token, role='superadmin', is_active='')
    assert supervisor.post(path, data=data).location == ACCOUNTS
    assert receptionist.get('/admin/opciones').status_code == 302
    data.update(is_active='y', password='', password_confirmation='')
    assert supervisor.post(path, data=data).location == ACCOUNTS
    assert receptionist.get('/admin/opciones').status_code == 302
    with panel.app_context():
        updated = db.session.get(AdminUser, 2)
        assert updated.is_active and updated.is_superuser and updated.check_password(PASSWORD)
        assert updated.session_version == 2
        assert updated.two_factor_codes.one().consumed_at
        logs = db.session.scalars(db.select(ActivityLog).filter_by(action='ADMIN_ACCOUNT_UPDATE')).all()
        assert len(logs) == 2 and all(log.user_id == 1 for log in logs)
        assert all(PASSWORD not in log.details for log in logs)


@pytest.mark.parametrize('is_superuser', (False, True))
def test_delete_other_account_revokes_access_and_preserves_audit(panel, is_superuser):
    with panel.app_context():
        db.session.get(AdminUser, 2).is_superuser = is_superuser
        db.session.add_all([
            TwoFactorCode(user_id=2, code='123456'),
            ActivityLog(user_id=2, username='Turno anterior', action='ADMIN_LOGIN_SUCCESS'),
            ActivityLog(user_id=2, action='ADMIN_LOGOUT'),
        ])
        db.session.commit()
    supervisor = signed_in(panel, 1)
    receptionist = signed_in(panel, 2)
    assert receptionist.get('/admin/opciones').status_code == 200
    page = supervisor.get(ACCOUNTS)
    assert DELETE in page.text and f'{ACCOUNTS}/1/eliminar' not in page.text
    data = dict(csrf_token=csrf_token(page), confirm_account='2:0', username='Recepción')
    assert supervisor.post(DELETE, data=data).location == ACCOUNTS
    assert receptionist.get('/admin/opciones').status_code == 302
    assert supervisor.post(DELETE, data=data).status_code == 404
    with panel.app_context():
        assert db.session.get(AdminUser, 2) is None
        assert db.session.get(AdminUser, 1).is_superuser
        assert db.session.scalar(db.select(TwoFactorCode).filter_by(user_id=2)) is None
        history = db.session.scalars(db.select(ActivityLog).order_by(ActivityLog.id)).all()
        assert [(log.user_id, log.username) for log in history[:2]] == [(None, 'Turno anterior'), (None, 'Recepción')]
        deleted, = [log for log in history if log.action == 'ADMIN_ACCOUNT_DELETE']
        assert deleted.user_id == 1 and '#2 (Recepción)' in deleted.details
        assert ('Superadministrador' if is_superuser else 'Administrador') in deleted.details


def test_delete_requires_current_confirmation_even_if_account_id_is_reused(panel):
    supervisor = signed_in(panel, 1)
    previous_session = signed_in(panel, 2)
    token = csrf_token(supervisor.get(ACCOUNTS))
    data = dict(csrf_token=token, confirm_account='2:0', username='Recepción')
    for invalid in (dict(csrf_token=token), dict(data, username='Otra'), dict(data, confirm_account='2:1')):
        assert supervisor.post(DELETE, data=invalid).location == ACCOUNTS
    with panel.app_context():
        assert db.session.get(AdminUser, 2) is not None
        assert db.session.scalar(db.select(ActivityLog)) is None

    assert supervisor.post(DELETE, data=data).location == ACCOUNTS
    replacement = account_data(token, username='Recepción', email='recepcion@example.org')
    assert supervisor.post(CREATE, data=replacement).location == ACCOUNTS
    assert previous_session.get('/admin/opciones').status_code == 302
    assert supervisor.post(DELETE, data=data).location == ACCOUNTS
    with panel.app_context():
        assert db.session.get(AdminUser, 2).session_version != 0


def test_failed_deletion_rolls_back_account_codes_and_history(panel):
    supervisor = signed_in(panel, 1)
    with panel.app_context():
        db.session.add_all([TwoFactorCode(user_id=2, code='123456'), ActivityLog(user_id=2, action='ADMIN_LOGOUT')])
        db.session.execute(db.text("""
            CREATE TRIGGER reject_delete_audit BEFORE INSERT ON activity_logs
            WHEN NEW.action = 'ADMIN_ACCOUNT_DELETE' BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END
        """))
        db.session.commit()
    data = dict(csrf_token=csrf_token(supervisor.get(ACCOUNTS)), confirm_account='2:0', username='Recepción')
    response = supervisor.post(DELETE, data=data, follow_redirects=True)
    assert 'No se pudo eliminar la cuenta' in response.text
    with panel.app_context():
        assert db.session.get(AdminUser, 2).two_factor_codes.count() == 1
        assert db.session.scalars(db.select(ActivityLog)).one().user_id == 2


def test_audit_date_actor_type_search_and_csv_share_filters(panel):
    action = 'PRE_RESERVATION_CREATE_WEB'
    match = dict(action=action, username='Recepción', details='Código %_ de prueba')
    with panel.app_context():
        db.session.add_all([
            ActivityLog(**match, timestamp=datetime(2026, 8, 5, 3, 0)) for _ in range(50)
        ])
        db.session.add_all([
            ActivityLog(**dict(match, details='=1+1, "Código %_"'), timestamp=datetime(2026, 8, 6, 2, 59, 59)),
            ActivityLog(**match, timestamp=datetime(2026, 8, 6, 3, 0)),
            ActivityLog(**match, timestamp=datetime(2026, 8, 5, 2, 59, 59)),
            ActivityLog(**dict(match, details='Código cualquiera'), timestamp=datetime(2026, 8, 5, 4, 0)),
            ActivityLog(**dict(match, username='Otro'), timestamp=datetime(2026, 8, 5, 4, 0)),
            ActivityLog(**dict(match, action='ADMIN_LOGOUT'), timestamp=datetime(2026, 8, 5, 4, 0)),
        ])
        db.session.commit()
    client = signed_in(panel, 1)
    params = dict(date_from='2026-08-05', date_to='2026-08-05', action=action, username='Recepción', search='%_')
    response = client.get(AUDIT, query_string=params)
    page = response.get_data(as_text=True)
    assert response.status_code == 200 and 'Página 1 de 2' in page
    assert '05/08/2026 23:59:59' in page and 'Código cualquiera' not in page
    assert client.get(AUDIT, query_string=dict(params, page=2)).status_code == 200
    with client.get(EXPORT, query_string=params, buffered=True) as download:
        assert download.mimetype == 'text/csv' and download.cache_control.no_store
        rows = list(csv.DictReader(StringIO(download.get_data(as_text=True).lstrip('\ufeff'))))
    assert len(rows) == 51 and all(row['username'] == 'Recepción' and row['action'] == action for row in rows)
    assert rows[0]['details'] == '\'=1+1, "Código %_"'
    assert rows[0]['timestamp'] == '2026-08-05T23:59:59-03:00'
    assert client.get(EXPORT, query_string=dict(params, date_to='2026-08-04')).status_code == 400
    assert client.get(AUDIT, query_string=dict(params, date_from='inválida')).status_code == 400


def test_public_suggestion_audit_uses_reference(panel):
    data = dict(name='Bárbara', email='barbara@example.org', category='general', message='Consulta de prueba.')
    assert panel.test_client().post('/api/public/suggestions', json=data).status_code == 201
    with panel.app_context():
        log = db.session.scalars(db.select(ActivityLog).filter_by(action='SUGGESTION_CREATE')).one()
        assert log.user_id is None and 'Sugerencia #1' in log.details
        assert all(data[key] not in log.details for key in ('name', 'email', 'message'))
