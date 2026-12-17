from flask import Blueprint, jsonify
from sqlalchemy.exc import SQLAlchemyError

from .extensions import db
from .models.camping import CampingService, PreReservation
from .models.user import AdminUser

health_bp = Blueprint('health', __name__)


@health_bp.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok'}), 200


@health_bp.get('/ready')
def ready():
    """Comprobar acceso a las tablas y columnas necesarias incluso si están vacías."""
    try:
        db.session.execute(db.select(CampingService.available_units).limit(1))
        db.session.execute(db.select(
            PreReservation.request_id, PreReservation.payment_method, PreReservation.email_state,
            PreReservation.quoted_rate, PreReservation.quoted_currency, PreReservation.confirmed_by,
            PreReservation.cancelled_by, PreReservation.expires_at,
        ).limit(1))
        db.session.execute(db.select(AdminUser.session_version).limit(1))
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({'status': 'not_ready'}), 503
    return jsonify({'status': 'ready'}), 200
