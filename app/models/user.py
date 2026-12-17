import secrets
from datetime import timedelta
from app.utils.clock import utc_now
from flask_login import UserMixin
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from app.extensions import db

ph = PasswordHasher()

class AdminUser(UserMixin, db.Model):
    __tablename__ = 'admin_users'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255))
    is_active = db.Column(db.Boolean, default=True)
    is_superuser = db.Column(db.Boolean, default=False)
    session_version = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    created_at = db.Column(db.DateTime, default=utc_now)

    # Relationship to 2FA codes
    two_factor_codes = db.relationship('TwoFactorCode', backref='user', lazy='dynamic')

    def get_id(self):
        return f'{self.id}:{self.session_version}'

    @classmethod
    def from_session_id(cls, session_id, *, lock=False):
        account_id, separator, version = str(session_id).partition(':')
        try:
            account_id = int(account_id)
            # Las sesiones anteriores a la migración contienen únicamente el ID.
            version = int(version) if separator else 0
        except ValueError:
            return None
        if not 1 <= account_id <= 2_147_483_647:
            return None
        user = db.session.get(cls, account_id, populate_existing=lock, with_for_update=lock)
        return user if user and user.is_active and user.session_version == version else None

    def set_password(self, password):
        self.password_hash = ph.hash(password)
        if self.id is None:
            # Evita que una cuenta nueva herede sesiones si la base reutiliza un ID eliminado.
            self.session_version = secrets.randbelow(2**30) + 1

    def check_password(self, password):
        try:
            return ph.verify(self.password_hash, password)
        except (VerifyMismatchError, Exception):
            return False

    def __repr__(self):
        return f'<AdminUser {self.username}>'

class TwoFactorCode(db.Model):
    __tablename__ = 'two_factor_codes'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('admin_users.id'), nullable=False)
    code_hash = db.Column(db.String(255), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    consumed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utc_now)

    def __init__(self, user_id, code):
        self.user_id = user_id
        self.code_hash = ph.hash(code)
        self.expires_at = utc_now() + timedelta(minutes=10)

    def verify_code(self, code):
        if self.consumed_at or utc_now() > self.expires_at:
            return False
        try:
            return ph.verify(self.code_hash, code)
        except (VerifyMismatchError, Exception):
            return False

class ActivityLog(db.Model):
    __tablename__ = 'activity_logs'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('admin_users.id'), nullable=True) # Null for failed logins or attempts
    username = db.Column(db.String(64), nullable=True) 
    
    action = db.Column(db.String(100), nullable=False) # Ej: LOGIN_SUCCESS, REPORT_UPDATE, CONTACT_DELETE
    details = db.Column(db.Text, nullable=True)
    
    ip_address = db.Column(db.String(45), nullable=True)
    user_agent = db.Column(db.Text, nullable=True)
    timestamp = db.Column(db.DateTime, default=utc_now, index=True)

    # Relationship to user
    owner = db.relationship('AdminUser', backref=db.backref('activity_logs', lazy='dynamic'))

    def __repr__(self):
        return f'<ActivityLog {self.action} by {self.username} at {self.timestamp}>'
