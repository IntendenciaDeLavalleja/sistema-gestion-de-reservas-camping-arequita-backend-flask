"""Personas alojadas, según los movimientos que registró recepción."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import and_, case, func, or_, select

from app.extensions import db
from app.models.camping import CampingService, PreReservation
from app.services.reservation_service import ACTIVE_STATUSES, CONFIRMED_STATUSES
from app.utils.clock import CAMPING_TIME_ZONE, camping_datetime


CATEGORIES = {'cabin': 'Cabañas', 'camping': 'Parcelas', 'motorhome': 'Motorhomes', 'other': 'Otros'}
COMPLETED = ('completado', 'completed')
DAY = timedelta(days=1)


def category(service_type):
    return service_type if service_type in CATEGORIES else 'other'


def _midnight(day):
    """Límite del día uruguayo en el mismo UTC sin zona que usa MariaDB."""
    return datetime.combine(day, time.min, CAMPING_TIME_ZONE).astimezone(UTC).replace(tzinfo=None)


@dataclass
class Occupants:
    people: int = 0
    stays: int = 0
    due: int = 0
    overdue: int = 0


def active_stay(now):
    """El informe y su detalle deben incluir exactamente las mismas estadías."""
    return and_(
        PreReservation.status.in_(ACTIVE_STATUSES),
        PreReservation.completed_at.is_(None),
        or_(PreReservation.checked_in_at.is_(None), PreReservation.checked_in_at <= now),
    )


def current_occupancy(now):
    today = camping_datetime(now).date()
    midnight = _midnight(today)
    booking = PreReservation
    service = CampingService

    # También cuentan los servicios ocultos en el portal que aún tienen huéspedes.
    active = active_stay(now)
    expected = and_(booking.status.in_(CONFIRMED_STATUSES), booking.check_in == today)
    finished_today = and_(
        booking.status.in_(COMPLETED), booking.completed_at.between(midnight, now),
        booking.checked_in_at <= booking.completed_at,
    )
    arrived = booking.checked_in_at.between(midnight, now)

    def guests_if(condition):
        return func.sum(case((condition, booking.guests), else_=0))

    statement = select(
        service.id, service.name_es, service.service_type,
        guests_if(active).label('people'),
        func.count(case((active, 1))).label('stays'),
        guests_if(and_(active, booking.check_out == today)).label('due'),
        guests_if(and_(active, booking.check_out < today)).label('overdue'),
        guests_if(expected).label('expected'),
        guests_if(and_(or_(active, finished_today), arrived)).label('arrivals'),
        guests_if(finished_today).label('departures'),
        guests_if(and_(finished_today, booking.check_out < today)).label('late_departures'),
        guests_if(and_(active, booking.checked_in_at.is_(None))).label('undated'),
    ).join(booking, booking.service_id == service.id).where(
        or_(active, expected, finished_today)
    ).group_by(service.id, service.name_es, service.service_type).order_by(service.name_es, service.id)

    total = Occupants()
    groups = {key: Occupants() for key in CATEGORIES}
    services = []
    arrivals = departures = late_departures = expected_people = undated = 0
    for item in db.session.execute(statement):
        arrivals += int(item.arrivals)
        departures += int(item.departures)
        late_departures += int(item.late_departures)
        expected_people += int(item.expected)
        undated += int(item.undated)
        if not item.stays:
            continue
        key = category(item.service_type)
        for count in (total, groups[key]):
            count.people += int(item.people)
            count.stays += item.stays
            count.due += int(item.due)
            count.overdue += int(item.overdue)
        services.append(item)
    services.sort(key=lambda item: -item.people)
    if not groups['other'].stays:
        del groups['other']
    overdue_dates = []
    if total.overdue:
        overdue_dates = db.session.execute(
            select(booking.check_out, func.sum(booking.guests))
            .where(active, booking.check_out < today)
            .group_by(booking.check_out).order_by(booking.check_out)
        ).all()
    return dict(total=total, groups=groups, services=services, arrivals=arrivals, departures=departures,
                expected=expected_people, undated=undated, overdue_dates=overdue_dates, late_departures=late_departures)


@dataclass
class DayCount:
    day: date
    arrivals: int = 0
    departures: int = 0
    late_departures: int = 0
    peak: int = 0
    peak_at: datetime | None = None
    by_type: dict = field(default_factory=dict)

    def record(self, instant, people):
        if people > self.peak:
            self.peak = people
            self.peak_at = camping_datetime(instant)

    @property
    def closing(self):
        return sum(self.by_type.values())


def occupancy_history(start, end, now, service_ids=None):
    """Barrido de intervalos [ingreso, salida), con un solo acceso a las estadías."""
    first = _midnight(start)
    stop = _midnight(end + DAY)
    booking = PreReservation
    entered = booking.checked_in_at
    left = booking.completed_at
    active = booking.status.in_(ACTIVE_STATUSES)
    completed = booking.status.in_(COMPLETED)
    # Las fechas previstas solo sirven para avisar de registros incompletos.
    incomplete = or_(entered.is_(None), and_(completed, left.is_(None)), left < entered,
                     left > now, and_(active, left.is_not(None)))
    overlap = and_(entered < stop, entered <= now, or_(left >= first, and_(active, left.is_(None))))
    query = select(
        CampingService.service_type, booking.guests, entered, left, booking.status, booking.check_out,
    ).join(CampingService, booking.service_id == CampingService.id).where(
        or_(active, completed),
        or_(overlap, and_(incomplete, booking.check_in <= end, or_(booking.check_out >= start, active))),
    )
    if service_ids is not None:
        query = query.where(booking.service_id.in_(service_ids))

    days = [DayCount(start + DAY * offset) for offset in range((end - start).days + 1)]
    inside = Counter()
    events = defaultdict(Counter)
    skipped = 0
    for kind, people, arrival, departure, status, planned_end in db.session.execute(query):
        if (arrival is None or (status in COMPLETED and departure is None)
                or (departure is not None and (status in ACTIVE_STATUSES or not arrival <= departure <= now))):
            skipped += 1
            continue
        key = category(kind)
        if arrival < first:
            inside[key] += people
        else:
            events[arrival][key] += people
            days[(camping_datetime(arrival).date() - start).days].arrivals += people
        if departure is not None and departure < stop:
            events[departure][key] -= people
            day = days[(camping_datetime(departure).date() - start).days]
            day.departures += people
            if day.day > planned_end:
                day.late_departures += people

    # Agrupar movimientos simultáneos evita picos ficticios al rotar una unidad.
    # Las salidas justo a medianoche ya no ocupan el día que empieza.
    ordered = iter(sorted(events))
    instant = next(ordered, None)
    for day in days:
        beginning = _midnight(day.day)
        boundary = _midnight(day.day + DAY)
        if instant != beginning:
            day.record(beginning, sum(inside.values()))
        while instant is not None and instant < boundary:
            inside.update(events[instant])
            day.record(instant, sum(inside.values()))
            instant = next(ordered, None)
        day.by_type = dict(inside)
    return days, skipped
