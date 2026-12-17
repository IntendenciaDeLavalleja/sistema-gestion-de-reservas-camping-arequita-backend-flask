from flask import current_app, has_request_context, request
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models.user import ActivityLog


def add_activity(action, details=None, user=None):
    """Añade un evento a la transacción actual."""
    in_request = has_request_context()
    actor = user if user is not None else (current_user if in_request else None)
    db.session.add(ActivityLog(
        user_id=actor.id if actor and actor.is_authenticated else None,
        username=actor.username if actor and actor.is_authenticated else 'ANÓNIMO',
        action=action,
        details=details,
        ip_address=(request.remote_addr or '')[:45] if in_request else None,
        user_agent=request.user_agent.string[:1024] if in_request else None,
    ))


def log_activity(action, details=None, user=None):
    """Registra un evento tras completar una operación que ya se guardó."""
    try:
        add_activity(action, details, user)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception('No se pudo registrar el evento %s', action)
