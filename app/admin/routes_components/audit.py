import csv
from datetime import UTC, datetime, time, timedelta
from io import StringIO

from flask import Response, abort, render_template, request, stream_with_context
from sqlalchemy import or_

from app.extensions import db
from app.models.user import ActivityLog
from app.utils.clock import CAMPING_TIME_ZONE, camping_datetime, parse_calendar_date
from app.utils.csv_export import csv_cell

from .. import admin_bp
from ..access import superuser_required


ACTION_LABELS = {
    'NEWS_PUBLISH': 'Publicación de novedad',
    'NEWS_EDIT': 'Edición de novedad',
    'NEWS_REPLACE': 'Sustitución de novedad',
    'NEWS_REMOVE': 'Retiro de novedad',
    'BOOKING_POLICY_UPDATE': 'Cambio en los plazos de reservas',
    'ADMIN_ACCOUNT_CREATE': 'Alta de administrador',
    'ADMIN_ACCOUNT_UPDATE': 'Edición de administrador',
    'ADMIN_ACCOUNT_DELETE': 'Eliminación de administrador',
    'ADMIN_LOGIN_CAPTCHA_FAIL': 'Captcha incorrecto',
    'ADMIN_LOGIN_FAIL': 'Intento de acceso fallido',
    'ADMIN_LOGIN_STEP1_SUCCESS': 'Código del panel solicitado',
    'ADMIN_LOGIN_2FA_SUCCESS': 'Inicio de sesión en el panel',
    'ADMIN_LOGIN_2FA_FAIL': 'Código del panel inválido',
    'ADMIN_LOGOUT': 'Cierre de sesión',
    'API_LOGIN_FAIL': 'Intento de acceso por API fallido',
    'API_LOGIN_STEP1_SUCCESS': 'Código de API solicitado',
    'API_LOGIN_2FA_SUCCESS': 'Inicio de sesión por API',
    'API_LOGIN_2FA_FAIL': 'Código de API inválido',
    'AMENITY_UPSERT': 'Comodidad guardada',
    'AMENITY_DELETE': 'Comodidad eliminada',
    'HERO_IMAGE_UPLOAD': 'Foto de portada subida',
    'HERO_IMAGE_TOGGLE': 'Visibilidad de portada modificada',
    'HERO_IMAGE_DELETE': 'Foto de portada eliminada',
    'LOCALITY_CREATE': 'Localidad creada',
    'LOCALITY_DELETE': 'Localidad eliminada',
    'MEDIA_DELETE': 'Archivo eliminado',
    'PRE_RESERVATION_CREATE_ADMIN': 'Reserva creada en recepción',
    'PRE_RESERVATION_CREATE_WEB': 'Pre-reserva creada en la web',
    'PRE_RESERVATION_CONFIRM': 'Pago confirmado',
    'PRE_RESERVATION_RESEND': 'Correo de reserva reenviado',
    'CHECK_IN': 'Llegada registrada',
    'PRE_RESERVATION_ARCHIVE': 'Reserva cancelada',
    'PRE_RESERVATION_COMPLETE': 'Estadía finalizada',
    'PROCEDURE_CREATE': 'Trámite creado',
    'PROCEDURE_DELETE': 'Trámite eliminado',
    'PROCEDURE_UPDATE': 'Trámite actualizado',
    'RESERVATION_CREATE_ADMIN': 'Reserva de turno creada',
    'RESERVATION_CANCEL_ADMIN': 'Reserva de turno cancelada',
    'RESERVATION_ATTENDED': 'Turno atendido',
    'RESERVATION_NO_SHOW': 'Ausencia en turno',
    'SERVICE_UPSERT': 'Alojamiento guardado',
    'SERVICE_UPDATE': 'Alojamiento actualizado',
    'SERVICE_DELETE': 'Alojamiento eliminado',
    'SERVICE_IMAGE_DELETE': 'Imagen de alojamiento eliminada',
    'SLOT_CREATE': 'Turno creado',
    'SLOT_UPDATE': 'Turno actualizado',
    'SLOT_DELETE': 'Turno eliminado',
    'SUGGESTION_CREATE': 'Sugerencia enviada',
    'SUGGESTION_STATUS_UPDATE': 'Estado de sugerencia actualizado',
    'TESTIMONIAL_UPSERT': 'Testimonio guardado',
    'TESTIMONIAL_UPDATE': 'Testimonio actualizado',
    'TESTIMONIAL_DELETE': 'Testimonio eliminado',
}


def _action_label(action):
    return ACTION_LABELS.get(action, action.replace('_', ' ').capitalize())


def _filters():
    filters = {
        key: request.args.get(key, '').strip()
        for key in ('date_from', 'date_to', 'action', 'username', 'search')
    }
    # Compatibilidad con enlaces del filtro anterior de un solo día.
    if not filters['date_from'] and not filters['date_to'] and request.args.get('date'):
        filters['date_from'] = filters['date_to'] = request.args['date']
    return {key: value for key, value in filters.items() if value}


def _utc_start(day):
    return datetime.combine(day, time.min, CAMPING_TIME_ZONE).astimezone(UTC).replace(tzinfo=None)


def _activity_query(filters):
    try:
        start = parse_calendar_date(filters['date_from']) if 'date_from' in filters else None
        end = parse_calendar_date(filters['date_to']) if 'date_to' in filters else None
        start_time = _utc_start(start) if start else None
        end_time = _utc_start(end + timedelta(days=1)) if end else None
    except (ValueError, OverflowError) as error:
        raise ValueError('Ingresá fechas válidas para la consulta.') from error
    if start and end and end < start:
        raise ValueError('La fecha final debe ser igual o posterior a la inicial.')

    statement = db.select(ActivityLog).order_by(ActivityLog.timestamp.desc(), ActivityLog.id.desc())
    if start_time is not None:
        statement = statement.where(ActivityLog.timestamp >= start_time)
    if end_time is not None:
        statement = statement.where(ActivityLog.timestamp < end_time)
    if 'action' in filters:
        statement = statement.where(ActivityLog.action == filters['action'])
    if 'username' in filters:
        statement = statement.where(ActivityLog.username == filters['username'])
    if search := filters.get('search'):
        if len(search) > 120:
            raise ValueError('La búsqueda admite hasta 120 caracteres.')
        statement = statement.where(or_(
            ActivityLog.details.icontains(search, autoescape=True),
            ActivityLog.ip_address.icontains(search, autoescape=True),
        ))
    return statement


@admin_bp.get('/audit-logs')
@superuser_required
def audit_logs():
    filters = _filters()
    pagination = None
    error = None
    try:
        statement = _activity_query(filters)
    except ValueError as invalid_filter:
        error = str(invalid_filter)
    else:
        page = request.args.get('page', default=1, type=int)
        if not 1 <= page <= 2_147_483_647:
            abort(404)
        pagination = db.paginate(statement, page=page, per_page=50)

    actions = db.session.scalars(db.select(ActivityLog.action).distinct()).all()
    users = db.session.scalars(
        db.select(ActivityLog.username).where(ActivityLog.username.isnot(None))
        .distinct().order_by(ActivityLog.username)
    ).all()
    return render_template(
        'admin/audit_logs.html', filters=filters, pagination=pagination, filter_error=error,
        actions=sorted(actions, key=_action_label), users=users,
        action_label=_action_label, local_datetime=camping_datetime,
    ), 400 if error else 200


@admin_bp.get('/audit-logs/export')
@superuser_required
def export_audit_logs():
    try:
        statement = _activity_query(_filters())
    except ValueError as error:
        abort(400, description=str(error))

    def generate_csv():
        output = StringIO(newline='')
        writer = csv.writer(output, quoting=csv.QUOTE_ALL)
        output.write('\ufeff')
        writer.writerow(['id', 'timestamp', 'username', 'action', 'ip_address', 'user_agent', 'details'])
        yield output.getvalue()
        with db.session.scalars(statement.execution_options(yield_per=500)) as logs:
            for log in logs:
                output.seek(0)
                output.truncate()
                writer.writerow(map(csv_cell, (
                    log.id,
                    camping_datetime(log.timestamp).isoformat(timespec='seconds') if log.timestamp else '',
                    log.username, log.action, log.ip_address, log.user_agent, log.details,
                )))
                yield output.getvalue()

    return Response(
        stream_with_context(generate_csv()),
        content_type='text/csv; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename=audit_logs.csv'},
    )
