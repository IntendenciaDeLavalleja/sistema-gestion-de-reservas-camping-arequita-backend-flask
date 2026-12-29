from datetime import date, timedelta

from flask import render_template, request
from flask_login import login_required
from app.models.camping import PreReservation
from app.services.reservation_service import (
    ACTIVE_STATUSES,
    CONFIRMED_STATUSES,
    PENDING_STATUSES,
    utc_now,
    camping_today,
    get_camping_availability,
    parse_calendar_date,
)
from . import admin_bp

# Importar todos los componentes de rutas
from .routes_components import accounts
from .routes_components import booking_policy
from .routes_components import auth
from .routes_components import localities
from .routes_components import procedures
from .routes_components import slots
from .routes_components import reservations
from .routes_components import audit
from .routes_components import amenities
from .routes_components import services
from .routes_components import hero_images
from .routes_components import news
from .routes_components import reviews
from .routes_components import pre_reservations
from .routes_components import occupancy
from .routes_components import suggestions
from .routes_components import media_cleanup

@admin_bp.route('/')
@login_required
def dashboard():
    today = camping_today()
    try:
        selected = parse_calendar_date(request.args.get('date', today.isoformat()))
    except ValueError:
        selected = today
    if not today <= selected <= date.max - timedelta(days=7):
        selected = today

    categories = {'cabin': 'Cabañas', 'camping': 'Parcelas', 'motorhome': 'Motorhomes'}
    selected_type = request.args.get('type', '')
    if selected_type not in categories:
        selected_type = ''

    inventory = get_camping_availability(selected, selected + timedelta(days=1))
    if selected_type:
        inventory = [service for service in inventory if service['type'] == selected_type]

    arrivals = PreReservation.query.filter(
        PreReservation.check_in == selected, PreReservation.status.in_(CONFIRMED_STATUSES),
    ).count()
    departures = PreReservation.query.filter(
        PreReservation.check_out == selected, PreReservation.status.in_(ACTIVE_STATUSES),
    ).count()
    week_start = max(today, selected - timedelta(days=selected.weekday()))
    pending = PreReservation.query.filter(
        PreReservation.status.in_(PENDING_STATUSES), PreReservation.expires_at > utc_now(),
    ).count()
    return render_template(
        'admin/dashboard.html',
        today=today,
        selected=selected,
        previous=selected - timedelta(days=1) if selected > today else None,
        following=selected + timedelta(days=1),
        week=[week_start + timedelta(days=offset) for offset in range(7)],
        weekdays=('Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'),
        months=('enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'),
        categories=categories,
        selected_type=selected_type,
        inventory=inventory,
        free_units=sum(service['available_units'] for service in inventory),
        arrivals=arrivals,
        departures=departures,
        pending=pending,
    )


@admin_bp.route('/opciones')
@login_required
def tools():
    return render_template('admin/tools.html')
