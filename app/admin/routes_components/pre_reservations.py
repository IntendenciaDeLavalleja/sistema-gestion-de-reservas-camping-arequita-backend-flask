import csv
import io
import re
import uuid
from datetime import timedelta

from flask import abort, current_app, flash, make_response, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models.camping import CampingService, PreReservation
from app.models.booking_policy import BookingPolicy
from app.services.email_service import send_camping_pre_reservation_email
from app.services.occupancy import active_stay
from app.services.reservation_service import (
    ACTIVE_STATUSES, CONFIRMED_STATUSES, PAYMENT_METHODS, PENDING_STATUSES, StayUnavailable,
    archive_expired_pre_reservations, camping_today, confirm_pre_reservation, create_booking,
    expire_if_due, local_time, lock_pre_reservation, parse_calendar_date, utc_now,
)
from app.utils.logging_helper import log_activity
from app.utils.csv_export import csv_cell
from .. import admin_bp

LIST = 'admin.camping_pre_reservations'
SOURCES = {'web': 'Web', 'telefono': 'Teléfono', 'ventanilla': 'Ventanilla', 'admin': 'Panel anterior'}
STATES = {'pendiente': 'Por cobrar', 'confirmado': 'Confirmada', 'activo': 'En el camping',
          'completado': 'Finalizada', 'expirado': 'Vencida', 'archivado_admin': 'Cancelada'}


def _date(key):
    try:
        return parse_calendar_date(request.args.get(key, '')).isoformat()
    except ValueError:
        return ''


def _filters():
    filters = {key: _date(key) for key in ('start_date', 'end_date', 'departure_date')}
    for key, options in [('status', STATES), ('source', SOURCES)]:
        if request.args.get(key) in options:
            filters[key] = request.args[key]
    if request.args.get('occupancy') == '1' and filters.get('status') in ('activo', 'confirmado'):
        filters['occupancy'] = '1'
    for key in ('contact', 'accommodation'):
        if request.args.get(key, type=int):
            filters[key] = request.args.get(key, type=int)
    if request.args.get('search'):
        filters['search'] = request.args['search']
    return {key: value for key, value in filters.items() if value}


def _phone_digits():
    result = PreReservation.phone
    for char in ' ()+.-':
        result = func.replace(result, char, '')
    return result


def _phone_key(phone):
    digits = re.sub(r'[^0-9]', '', phone)
    if digits.startswith('00598'):
        digits = digits[5:]
    elif digits.startswith('598') and len(digits) >= 11:
        digits = digits[3:]
    return digits.lstrip('0') if len(digits) >= 8 else digits


def _contact_match(booking):
    conditions = [PreReservation.id == booking.id]
    if booking.email:
        conditions.append(func.lower(PreReservation.email) == booking.email.lower())
    number = _phone_key(booking.phone)
    if len(number) >= 6:
        numbers = [number, '0' + number, '598' + number, '00598' + number]
        conditions.append(_phone_digits().in_(numbers))
    return or_(*conditions)


def _history(filters):
    query = PreReservation.query.options(joinedload(PreReservation.service))
    if filters.get('occupancy'):
        # Consultar o exportar el detalle del conteo no debe cerrar las estadías que se van a revisar.
        condition = active_stay(utc_now()) if filters['status'] == 'activo' else PreReservation.status.in_(CONFIRMED_STATUSES)
        query = query.filter(condition)
    else:
        archive_expired_pre_reservations()
        if 'status' in filters:
            query = query.filter_by(status=filters['status'])
    if 'source' in filters:
        query = query.filter_by(source=filters['source'])
    if 'accommodation' in filters:
        query = query.filter_by(service_id=filters['accommodation'])
    if 'start_date' in filters:
        query = query.filter(PreReservation.check_in >= parse_calendar_date(filters['start_date']))
    if 'end_date' in filters:
        query = query.filter(PreReservation.check_in <= parse_calendar_date(filters['end_date']))
    if 'departure_date' in filters:
        query = query.filter(PreReservation.check_out == parse_calendar_date(filters['departure_date']))
    if 'contact' in filters:
        query = query.filter(_contact_match(db.get_or_404(PreReservation, filters['contact'])))
    if 'search' in filters:
        if filters['search'] != session.get('search_key'):
            # Una búsqueda vieja nunca debe descargar por accidente el historial completo.
            return query.filter(False)
        term = session['reservation_search']
        conditions = [
            field.icontains(term, autoescape=True)
            for field in (PreReservation.full_name, PreReservation.email, PreReservation.code)
        ]
        if re.fullmatch(r'[0-9+(). -]+', term) and (digits := _phone_key(term)):
            conditions.append(_phone_digits().contains(digits))
        query = query.filter(or_(*conditions))
    return query


def _prior_expirations(items):
    if not items:
        return {}
    # Solo comparar datos de contacto, nunca atribuir antecedentes por el nombre.
    rows = db.session.execute(db.select(PreReservation.id, PreReservation.email, PreReservation.phone)
        .where(PreReservation.status == 'expirado', or_(*(_contact_match(item) for item in items))))
    expired = [(row.id, row.email.lower(), _phone_key(row.phone)) for row in rows]
    return {item.id: sum(
        1 for rid, email, phone in expired
        if rid != item.id and ((email and email == item.email.lower()) or
                               (len(phone) >= 6 and phone == _phone_key(item.phone)))
    ) for item in items}


@admin_bp.post('/camping/pre-reservations/search')
@login_required
def search_pre_reservations():
    # El término puede contener datos personales. Mantenerlo fuera de la URL y los logs.
    filters = _filters()
    filters.pop('search', None)
    term = request.form.get('q', '').strip()[:140]
    if term:
        session['reservation_search'] = term
        session['search_key'] = filters['search'] = uuid.uuid4().hex
    else:
        session.pop('reservation_search', None)
        session.pop('search_key', None)
    return redirect(url_for(LIST, **filters))


def _notify(booking):
    if booking.email and not send_camping_pre_reservation_email(booking):
        flash('La reserva quedó guardada, pero falló el correo. Podés reenviarlo desde Ver datos.', 'error')


def _create():
    form = request.form
    try:
        status = form.get('status', 'confirmado' if form.get('payment_method') else 'pendiente')
        source = form.get('source', 'telefono')
        if status not in ('pendiente', 'confirmado') or source not in ('telefono', 'ventanilla'):
            raise ValueError('Revisá el origen y el estado de la reserva.')
        if not form.get('service_id', type=int) or not form.get('check_in') or not form.get('check_out'):
            raise ValueError('Elegí el alojamiento y las dos fechas.')
        booking, created = create_booking(
            service_id=form.get('service_id', type=int), full_name=form.get('full_name', '').strip(),
            email=form.get('email', '').strip().lower(), phone=form.get('phone', '').strip(),
            guests=form.get('guests', type=int), check_in=parse_calendar_date(form['check_in']),
            check_out=parse_calendar_date(form['check_out']), notes=form.get('notes', '').strip(),
            lang=form['lang'] if form.get('lang') in ('es', 'en', 'pt') else 'es',
            source=source, request_id=form.get('request_id'),
            expected_policy_version=form.get('expected_policy_version'),
            method=form.get('payment_method', '') if status == 'confirmado' else None,
            operator=current_user.username,
        )
        if created:
            log_activity('PRE_RESERVATION_CREATE_ADMIN', f'{booking.code} · {source} · {booking.payment_method or status}')
            _notify(booking)
        if booking.confirmed_at:
            message = 'Pago confirmado.'
        elif booking.payment_deadline:
            message = f'Cupo guardado hasta el {local_time(booking.payment_deadline)}. Confirmá el pago antes de esa hora.'
        else:
            message = 'Cupo guardado sin vencimiento automático. Queda pendiente el pago.'
        flash(f'{booking.code} · {message}', 'success')
        return redirect(url_for(LIST))
    except (LookupError, ValueError, StayUnavailable) as error:
        db.session.rollback()
        flash(str(error), 'error')
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Falló el alta de reserva')
        flash('No se pudo completar la operación. Revisá el listado antes de volver a intentar.', 'error')
    return None


@admin_bp.route('/camping/pre-reservations', methods=['GET', 'POST'])
@login_required
def camping_pre_reservations():
    if request.method == 'POST':
        response = _create()
        if response:
            return response

    filters = _filters()
    query = _history(filters)
    if 'search' in filters and filters['search'] != session.get('search_key'):
        flash('Esta búsqueda cambió en otra pestaña. Volvé a ingresar el nombre, teléfono, correo o código.', 'info')
    if filters.get('status') == 'pendiente':
        query = query.order_by(PreReservation.expires_at)
    pagination = query.order_by(PreReservation.created_at.desc(), PreReservation.id.desc()).paginate(
        page=max(1, request.args.get('page', 1, type=int)), per_page=10, error_out=False)
    services = CampingService.query.order_by(CampingService.name_es).all()
    check_in = request.form.get('check_in') or _date('check_in')
    try:
        check_out = (parse_calendar_date(check_in) + timedelta(days=1)).isoformat()
    except (ValueError, OverflowError):
        check_in = check_out = ''
    return render_template(
        'admin/camping_pre_reservations.html', reservations=pagination.items, pagination=pagination,
        policy=BookingPolicy.load(),
        filters=filters, term=session.get('reservation_search', '') if filters.get('search') == session.get('search_key') else '',
        states=STATES, sources=SOURCES, methods=PAYMENT_METHODS, local_time=local_time, today=camping_today(),
        expirations=_prior_expirations(pagination.items), all_services=services,
        services=[s for s in services if s.is_active], new=request.method == 'POST' or request.args.get('new') == '1',
        request_id=request.form.get('request_id') or str(uuid.uuid4()),
        initial_service_id=request.form.get('service_id', type=int) or request.args.get('service_id', type=int),
        initial_check_in=check_in, initial_check_out=request.form.get('check_out') or check_out,
    )


@admin_bp.get('/camping/pre-reservations/export')
@login_required
def export_camping_pre_reservations():
    rows = _history(_filters()).order_by(PreReservation.created_at.desc(), PreReservation.id.desc())
    output = io.StringIO()
    output.write('\ufeff')
    writer = csv.writer(output)
    writer.writerow(['Código', 'Alojamiento', 'Origen', 'Cliente', 'Correo', 'Teléfono', 'Personas', 'Llegada',
                     'Salida', 'Estado', 'Creación', 'Vencimiento', 'Pago', 'Confirmó', 'Confirmación',
                     'Canceló', 'Motivo', 'Cierre', 'Total estimado', 'Moneda'])
    for item in rows:
        writer.writerow(map(csv_cell, [
            item.code, item.service.name_es, SOURCES.get(item.source, item.source), item.full_name, item.email,
            item.phone, item.guests, item.check_in, item.check_out, STATES.get(item.status, item.status),
            local_time(item.created_at) if item.created_at else '',
            local_time(item.payment_deadline) if item.payment_deadline else 'Sin vencimiento automático',
            PAYMENT_METHODS.get(item.payment_method, ''), item.confirmed_by,
            local_time(item.confirmed_at) if item.confirmed_at else '', item.cancelled_by, item.archive_reason,
            local_time(item.archived_at or item.completed_at) if item.archived_at or item.completed_at else '',
            item.estimated_total, item.quoted_currency,
        ]))
    response = make_response(output.getvalue())
    response.headers['Content-Disposition'] = 'attachment; filename=pre_reservas_camping.csv'
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    response.cache_control.no_store = True
    return response


def _back():
    return redirect(url_for(LIST, **_filters()))


@admin_bp.post('/camping/pre-reservations/<int:reservation_id>/confirm')
@login_required
def confirm_camping_pre_reservation(reservation_id):
    item = db.get_or_404(PreReservation, reservation_id)
    method = request.form.get('payment_method', '')
    try:
        ok, message = confirm_pre_reservation(item, method, current_user.username)
    except StayUnavailable as error:
        ok, message = False, str(error)
    if ok:
        log_activity('PRE_RESERVATION_CONFIRM', f'{item.code} · {PAYMENT_METHODS[method]}')
        _notify(item)
        flash(f'Pago registrado. Reserva {item.code} confirmada.', 'success')
    else:
        flash(message, 'error')
    return _back()


def _locked(reservation_id):
    _, booking = lock_pre_reservation(db.get_or_404(PreReservation, reservation_id))
    if booking is None:
        abort(404)
    expire_if_due(booking, utc_now())
    return booking


@admin_bp.post('/camping/pre-reservations/<int:reservation_id>/resend')
@login_required
def resend_pre_reservation(reservation_id):
    item = _locked(reservation_id)
    if not item.email or item.status not in PENDING_STATUSES + CONFIRMED_STATUSES:
        flash('Esta reserva ya no permite reenviar el correo.', 'error')
    elif send_camping_pre_reservation_email(item):
        log_activity('PRE_RESERVATION_RESEND', item.code)
        flash('Correo reenviado. El plazo original se mantiene.', 'success')
    else:
        flash('No se pudo enviar el correo. Contactá a la persona por teléfono.', 'error')
    return _back()


@admin_bp.post('/camping/pre-reservations/<int:reservation_id>/check-in')
@login_required
def check_in_reservation(reservation_id):
    item = _locked(reservation_id)
    if item.status not in CONFIRMED_STATUSES or not item.check_in <= camping_today() < item.check_out:
        flash('Solo se puede registrar una llegada confirmada dentro de la estadía.', 'error')
    else:
        item.status = 'activo'
        item.checked_in_at = utc_now()
        db.session.commit()
        log_activity('CHECK_IN', item.code)
        flash(f'Llegada registrada para {item.full_name}.', 'success')
    return _back()


@admin_bp.post('/camping/pre-reservations/<int:reservation_id>/archive')
@login_required
def archive_camping_pre_reservation(reservation_id):
    reason = request.form.get('reason', '').strip()
    item = _locked(reservation_id)
    if not 1 <= len(reason) <= 1000:
        flash('Indicá un motivo de hasta 1000 caracteres para cancelar.', 'error')
    elif item.status not in PENDING_STATUSES + CONFIRMED_STATUSES or request.form.get('expected_status', item.status) != item.status:
        flash('El estado cambió. Revisá la reserva antes de cancelarla.', 'error')
    else:
        item.status = 'archivado_admin'
        item.archive_reason = reason
        item.cancelled_by = current_user.username
        item.archived_at = utc_now()
        db.session.commit()
        log_activity('PRE_RESERVATION_ARCHIVE', f'{item.code} · {reason}')
        flash(f'Reserva {item.code} cancelada. Cupo liberado.', 'success')
    return _back()


@admin_bp.post('/camping/pre-reservations/<int:reservation_id>/complete')
@login_required
def complete_active_reservation(reservation_id):
    item = _locked(reservation_id)
    if item.status not in ACTIVE_STATUSES:
        flash('Solo se pueden finalizar estadías activas.', 'error')
    else:
        item.status = 'completado'
        item.completed_at = utc_now()
        db.session.commit()
        log_activity('PRE_RESERVATION_COMPLETE', item.code)
        flash(f'Salida registrada para {item.full_name}.', 'success')
    return _back()
