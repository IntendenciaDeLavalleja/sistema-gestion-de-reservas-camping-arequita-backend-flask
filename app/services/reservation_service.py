import re
import secrets
import string
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta

from flask import current_app
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models.booking_policy import BookingPolicy
from app.models.camping import CampingService, PreReservation
from app.utils.clock import CAMPING_TIME_ZONE, camping_datetime, parse_calendar_date, utc_now
from app.utils.logging_helper import add_activity


MAX_STAY_NIGHTS = 366
PAYMENT_METHODS = {
    'email': 'Comprobante por correo',
    'whatsapp': 'Comprobante por WhatsApp',
    'ventanilla': 'Comprobante en ventanilla',
    'presencial': 'Pago en el camping',
}
EXPIRED_REASON = 'Venció el plazo de la pre-reserva sin pago confirmado.'
PENDING_STATUSES = ('pendiente', 'pending')
CONFIRMED_STATUSES = ('confirmado', 'confirmed')
ACTIVE_STATUSES = ('activo', 'active')
OCCUPIED_STATUSES = CONFIRMED_STATUSES + ACTIVE_STATUSES


class StayUnavailable(Exception):
    def __init__(self, message='No hay disponibilidad para las fechas seleccionadas.'):
        super().__init__(message)


def camping_today() -> date:
    return datetime.now(CAMPING_TIME_ZONE).date()


def local_time(value: datetime) -> str:
    return camping_datetime(value).strftime('%d/%m/%Y a las %H:%M')


def occupies_unit():
    # El vencimiento surte efecto aunque ningún proceso haya archivado la fila.
    return or_(
        PreReservation.status.in_(OCCUPIED_STATUSES),
        and_(PreReservation.status.in_(PENDING_STATUSES), PreReservation.expires_at > utc_now()),
    )


def validate_stay_dates(check_in: date, check_out: date) -> None:
    nights = (check_out - check_in).days
    if nights < 1:
        raise ValueError('La fecha de salida debe ser posterior a la de ingreso.')
    if nights > MAX_STAY_NIGHTS:
        raise ValueError(f'El rango admite hasta {MAX_STAY_NIGHTS} noches.')


def bookable_units(service: CampingService) -> int:
    return max(0, min(service.total_units, service.available_units))


def available_units_by_night(
    services: list[CampingService], start_date: date, end_date: date,
    *, exclude_id: int | None = None,
) -> dict[int, list[int]]:
    if not services:
        return {}

    occupied_stays = db.session.execute(
        select(PreReservation.service_id, PreReservation.check_in, PreReservation.check_out)
        .where(
            PreReservation.service_id.in_([service.id for service in services]),
            occupies_unit(),
            PreReservation.id != exclude_id,
            PreReservation.check_in < end_date,
            PreReservation.check_out > start_date,
            PreReservation.check_in < PreReservation.check_out,
        )
    )
    changes = defaultdict(lambda: defaultdict(int))
    for service_id, check_in, check_out in occupied_stays:
        changes[service_id][max(check_in, start_date)] += 1
        changes[service_id][min(check_out, end_date)] -= 1

    result = {}
    for service in services:
        occupied = 0
        stock = bookable_units(service)
        daily_changes = changes[service.id]
        units = []
        for day_offset in range((end_date - start_date).days):
            day = start_date + timedelta(days=day_offset)
            occupied += daily_changes.get(day, 0)
            units.append(max(0, stock - occupied))
        result[service.id] = units
    return result


def inventory_commitments(service_id: int) -> tuple[int, int]:
    """Unidades simultáneas y personas por unidad comprometidas desde hoy."""
    today = camping_today()
    stays = db.session.execute(
        select(PreReservation.check_in, PreReservation.check_out, PreReservation.guests)
        .where(PreReservation.service_id == service_id, PreReservation.check_out > today, occupies_unit())
    )
    changes = defaultdict(int)
    minimum_capacity = 0
    for start, end, guests in stays:
        changes[max(start, today)] += 1
        changes[end] -= 1
        minimum_capacity = max(minimum_capacity, guests)
    occupied = peak = 0
    for day in sorted(changes):
        occupied += changes[day]
        peak = max(peak, occupied)
    return peak, minimum_capacity


def get_camping_availability(
    start_date: date, end_date: date, *, service_id: int | None = None, lang: str = 'es',
    last_checkout: date | None = None,
) -> list[dict]:
    validate_stay_dates(start_date, end_date)
    query = select(CampingService).where(CampingService.is_active.is_(True))
    if service_id is not None:
        query = query.where(CampingService.id == service_id)
    services = db.session.scalars(query.order_by(CampingService.name_es, CampingService.id)).all()
    availability = available_units_by_night(services, start_date, end_date)
    if last_checkout is not None and end_date > last_checkout:
        # Los calendarios pueden consultar meses que cruzan el límite. Se conserva
        # un resultado por noche, con cero cupos web a partir de la primera cerrada.
        offset = max(0, (last_checkout - start_date).days)
        for nights in availability.values():
            nights[offset:] = [0] * (len(nights) - offset)
    return [
        {
            'service_id': service.id,
            'name': service.localized_name(lang),
            'type': service.service_type,
            'capacity': service.capacity,
            'total_units': service.total_units,
            'bookable_units': bookable_units(service),
            'available_units': min(availability[service.id]),
            'price': service.price,
            'currency': service.currency,
            'days': [
                {'date': (start_date + timedelta(days=offset)).isoformat(), 'available_units': units}
                for offset, units in enumerate(availability[service.id])
            ],
        }
        for service in services
    ]


def lock_camping_service(service_id: int) -> CampingService | None:
    # Flask-Login or a token lookup may have opened a read snapshot. Start a fresh
    # transaction before taking the service lock so subsequent reads see prior bookings.
    db.session.rollback()
    return db.session.get(CampingService, service_id, populate_existing=True, with_for_update=True)


def lock_pre_reservation(reservation: PreReservation) -> tuple[CampingService | None, PreReservation | None]:
    service_id, reservation_id = reservation.service_id, reservation.id
    service = lock_camping_service(service_id)
    locked_reservation = db.session.get(
        PreReservation, reservation_id, populate_existing=True, with_for_update=True,
    )
    return service, locked_reservation


def require_stay_availability(service: CampingService, check_in: date, check_out: date, *, exclude_id=None) -> None:
    daily_units = available_units_by_night([service], check_in, check_out, exclude_id=exclude_id)[service.id]
    if not daily_units or min(daily_units) == 0:
        raise StayUnavailable()


def archive_expired_pre_reservations() -> int:
    now = utc_now()
    today = camping_today()
    try:
        expired = db.session.execute(
            update(PreReservation)
            .where(PreReservation.status.in_(PENDING_STATUSES), PreReservation.expires_at <= now)
            .values(
                status='expirado',
                archived_at=PreReservation.expires_at,
                archive_reason=EXPIRED_REASON,
            )
        )
        finished = db.session.execute(
            update(PreReservation)
            .where(PreReservation.status.in_(ACTIVE_STATUSES), PreReservation.check_out < today)
            .values(status='completado', completed_at=now)
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception('No se pudieron archivar las pre-reservas vencidas')
        return 0

    return expired.rowcount + finished.rowcount


def expire_if_due(reservation: PreReservation, now: datetime) -> bool:
    if reservation.status not in PENDING_STATUSES or reservation.expires_at > now:
        return False
    reservation.status = 'expirado'
    reservation.archived_at = reservation.expires_at
    reservation.archive_reason = EXPIRED_REASON
    db.session.commit()
    return True


def confirm_pre_reservation(pre_reservation: PreReservation, method: str, operator: str) -> tuple[bool, str]:
    if method not in PAYMENT_METHODS:
        return False, 'Indicá cómo verificaste el pago.'
    service, reservation = lock_pre_reservation(pre_reservation)
    if reservation is None or service is None:
        return False, 'Alojamiento no encontrado.'
    if reservation.status not in PENDING_STATUSES:
        return False, f'La pre-reserva ya está en estado {reservation.status}.'

    now = utc_now()
    if expire_if_due(reservation, now):
        return False, 'La pre-reserva expiró. Elegí nuevas fechas para alquilar.'
    if reservation.check_out <= camping_today():
        return False, 'Ya pasó la estadía. Creá una nueva reserva con las fechas correctas.'
    if not 1 <= reservation.guests <= service.capacity:
        return False, 'La cantidad de huéspedes supera la capacidad actual del servicio.'

    try:
        validate_stay_dates(reservation.check_in, reservation.check_out)
    except ValueError as error:
        return False, str(error)

    require_stay_availability(service, reservation.check_in, reservation.check_out, exclude_id=reservation.id)
    reservation.status = 'confirmado'
    reservation.confirmed_at = now
    reservation.email_state = 'pending' if reservation.email else None
    reservation.payment_method = method
    reservation.confirmed_by = operator
    db.session.commit()
    return True, 'Pre-reserva confirmada'


def new_code():
    while True:
        letters = ''.join(secrets.choice(string.ascii_uppercase) for _ in range(3))
        code = f'ARQ-{letters}-{secrets.randbelow(10000):04}'
        if not db.session.scalar(select(PreReservation.id).where(PreReservation.code == code)):
            return code


def create_booking(*, service_id, check_in, check_out, guests, full_name, email, phone,
                   notes, lang, source, request_id=None, method=None, operator=None,
                   expected_rate=None, expected_currency=None, expected_policy_version=None):
    validate_stay_dates(check_in, check_out)
    if check_in < camping_today():
        raise ValueError('La fecha de ingreso debe ser hoy o posterior.')
    if not 2 <= len(full_name) <= 140 or len(notes) > 2000:
        raise ValueError('Revisá el nombre y las notas de la reserva.')
    if not re.fullmatch(r'[0-9+(). -]{6,40}', phone) or len(re.sub(r'\D', '', phone)) < 6:
        raise ValueError('Ingresá un teléfono con al menos 6 dígitos.')
    if email or source == 'web':
        try:
            validate_email(email, check_deliverability=False)
        except EmailNotValidError as error:
            raise ValueError('Revisá el correo electrónico.') from error
        if len(email) > 140:
            raise ValueError('El correo es demasiado largo.')
    if method is not None and (method not in PAYMENT_METHODS or not operator):
        raise ValueError('Indicá cómo verificaste el pago.')
    if request_id:
        try:
            request_id = str(uuid.UUID(request_id))
        except ValueError as error:
            raise ValueError('Identificador de solicitud inválido.') from error

    service = lock_camping_service(service_id)
    if not service or not service.is_active:
        raise LookupError('Alojamiento no encontrado o inactivo.')
    values = dict(service_id=service_id, full_name=full_name, email=email, phone=phone, guests=guests,
                  check_in=check_in, check_out=check_out, notes=notes, source=source, payment_method=method)
    if request_id:
        previous = PreReservation.query.filter_by(request_id=request_id).first()
        if previous:
            if any(getattr(previous, key) != value for key, value in values.items()):
                raise ValueError('La solicitud ya fue procesada. Revisá la reserva antes de volver a cargarla.')
            if previous.status in PENDING_STATUSES and previous.expires_at <= utc_now():
                raise StayUnavailable()
            if previous.status not in PENDING_STATUSES + CONFIRMED_STATUSES:
                raise StayUnavailable()
            db.session.rollback()
            return previous, False
    policy = BookingPolicy.load(booking=True)
    if source == 'web':
        last_checkout = policy.last_checkout(camping_today())
        if last_checkout and check_out > last_checkout:
            raise StayUnavailable(f'El calendario web admite salidas hasta el {last_checkout:%d/%m/%Y}.')
    if method is None and expected_policy_version is not None and str(policy.version) != str(expected_policy_version):
        raise StayUnavailable('Cambiaron las condiciones de reserva. Revisá las fechas y el plazo de pago.')
    if not guests or not 1 <= guests <= service.capacity:
        raise ValueError(f'La cantidad de personas debe estar entre 1 y {service.capacity}.')
    if ((expected_rate is not None and str(service.price) != str(expected_rate))
            or (expected_currency is not None and service.currency != expected_currency)):
        raise StayUnavailable('La tarifa cambió. Revisá el nuevo total antes de reservar.')
    require_stay_availability(service, check_in, check_out)
    now = utc_now().replace(microsecond=0)
    reservation = PreReservation(
        **values, code=new_code(), request_id=request_id or None, confirmation_token=str(uuid.uuid4()),
        lang=lang, created_at=now, expires_at=policy.expiry(now),
        quoted_rate=service.price, quoted_currency=service.currency,
        status='confirmado' if method else 'pendiente', confirmed_at=now if method else None,
        confirmed_by=operator if method else None, email_state='pending' if email else None,
    )
    db.session.add(reservation)
    if source == 'web':
        add_activity('PRE_RESERVATION_CREATE_WEB', f'{reservation.code} · Alojamiento #{service_id}')
    db.session.commit()
    return reservation, True
