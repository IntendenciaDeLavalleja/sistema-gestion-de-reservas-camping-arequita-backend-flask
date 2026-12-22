import os
from dotenv import load_dotenv
from sqlalchemy.engine import make_url
from .redis_utils import build_redis_url_from_env

load_dotenv()


def _parse_list_from_env(name: str) -> list[str]:
    raw = os.environ.get(name)
    if raw:
        return [item.strip() for item in raw.split(',') if item.strip()]
    return []


def default_engine_options(database_url):
    options = {'pool_pre_ping': True}
    if database_url and make_url(database_url).get_backend_name() != 'sqlite':
        options.update(
            pool_recycle=int(os.environ.get('DB_POOL_RECYCLE', '1800')),
            pool_timeout=int(os.environ.get('DB_POOL_TIMEOUT', '30')),
            pool_size=int(os.environ.get('DB_POOL_SIZE', '10')),
            max_overflow=int(os.environ.get('DB_MAX_OVERFLOW', '20')),
        )
    return options


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY')
    MAX_CONTENT_LENGTH = 40 * 1024 * 1024
    SQLALCHEMY_DATABASE_URI = (
        os.environ.get('DATABASE_URL')
        or os.environ.get('DATABASE_URI')
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Mail Config
    MAIL_SERVER = os.environ.get('MAIL_SERVER')
    MAIL_PORT = int(os.environ.get('MAIL_PORT') or 587)
    MAIL_USE_TLS = os.environ.get('MAIL_USE_TLS') == 'True'
    MAIL_USE_SSL = os.environ.get('MAIL_USE_SSL') == 'True'
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER')
    PAYMENT_EMAIL = os.environ.get('PAYMENT_EMAIL', '').strip() or 'info@campingarequita.uy'
    PAYMENT_PHONE = os.environ.get('PAYMENT_PHONE') or '+598 4440 2503'

    # MinIO Config
    MINIO_ENDPOINT = os.environ.get('MINIO_ENDPOINT', 'localhost:9000')
    MINIO_ACCESS_KEY = os.environ.get('MINIO_ACCESS_KEY')
    MINIO_SECRET_KEY = os.environ.get('MINIO_SECRET_KEY')
    MINIO_SECURE = os.environ.get('MINIO_SECURE', 'False') == 'True'
    MINIO_BUCKET_NAME = os.environ.get(
        'MINIO_BUCKET_NAME',
        'ombudsman-uploads',
    )
    MINIO_PUBLIC_URL = os.environ.get('MINIO_PUBLIC_URL')

    # Frontend URL for email links
    FRONTEND_URL = os.environ.get('FRONTEND_URL') or 'http://localhost:5173'

    # Redis Settings
    REDIS_HOST = os.environ.get('REDIS_HOST', 'redis')
    REDIS_PORT = os.environ.get('REDIS_PORT', '6379')
    REDIS_DB = os.environ.get('REDIS_DB', '0')
    REDIS_PASSWORD = os.environ.get('REDIS_PASSWORD')
    REDIS_URL = build_redis_url_from_env(os.environ)

    # Flask-Limiter
    RATELIMIT_STORAGE_URI = os.environ.get(
        'RATELIMIT_STORAGE_URI',
        'memory://',
    )

    CORS_ALLOWED_ORIGINS = _parse_list_from_env('CORS_ORIGINS')

    PROPAGATE_EXCEPTIONS = False
    TRAP_HTTP_EXCEPTIONS = False
