import csv
from datetime import date
from io import StringIO

from flask import Response, render_template, request
from flask_login import login_required

from app.extensions import db
from app.models.camping import CampingService
from app.services.occupancy import CATEGORIES, DAY, category, current_occupancy, occupancy_history
from app.utils.clock import camping_datetime, parse_calendar_date, utc_now
from app.utils.csv_export import csv_cell

from .. import admin_bp


@admin_bp.get('/camping/ocupacion')
@login_required
def occupancy():
    now = utc_now()
    return render_template('admin/occupancy.html', local=camping_datetime(now),
                           categories=CATEGORIES, category=category, **current_occupancy(now))


def _filters(today, services):
    try:
        start = parse_calendar_date(request.args.get('date_from', (today - 6 * DAY).isoformat()))
        end = parse_calendar_date(request.args.get('date_to', today.isoformat()))
    except ValueError as error:
        raise ValueError('Completá las dos fechas con días válidos.') from error
    if start < date(1000, 1, 1) or end > today:
        raise ValueError('Elegí fechas desde el año 1000 hasta hoy.')
    if start > end:
        raise ValueError('La fecha final debe ser igual o posterior a la inicial.')
    if (end - start).days >= 366:
        raise ValueError('Consultá hasta 366 días por vez.')
    scope = request.args.get('scope', '')
    if not scope:
        return start, end, None, 'Todo el camping'
    if scope in CATEGORIES:
        return start, end, [s.id for s in services if category(s.service_type) == scope], CATEGORIES[scope]
    for service in services:
        if scope == str(service.id):
            return start, end, [service.id], service.name_es
    raise ValueError('Elegí un alojamiento o una categoría de la lista.')


def _export(days, label, local, skipped):
    buffer = StringIO()
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow(['Fecha', 'Selección', 'Ingresos', 'Salidas', 'Pico simultáneo', 'Hora del primer pico', 'Personas al corte',
                     *[name + ' al corte' for name in CATEGORIES], 'Corte en Uruguay',
                     'Estadías sin datos completos en el período', 'Personas con salida registrada fuera de fecha'])
    for day in days:
        writer.writerow([day.day.isoformat(), csv_cell(label), day.arrivals, day.departures,
                         day.peak, day.peak_at.strftime('%H:%M:%S') if day.peak_at else '',
                         day.closing, *[day.by_type.get(key, 0) for key in CATEGORIES],
                         local.strftime('%H:%M:%S') if day.day == local.date() else 'Fin del día',
                         skipped, day.late_departures])
    response = Response(buffer.getvalue(), content_type='text/csv; charset=utf-8')
    response.headers['Content-Disposition'] = (
        f'attachment; filename=ocupacion_{days[0].day}_{days[-1].day}.csv'
    )
    return response


@admin_bp.get('/camping/ocupacion/historial')
@login_required
def occupancy_history_view():
    now = utc_now()
    local = camping_datetime(now)
    today = local.date()
    services = db.session.execute(db.select(
        CampingService.id, CampingService.name_es, CampingService.service_type,
    ).order_by(CampingService.name_es, CampingService.id)).all()
    options = dict(
        local=local, today=today, services=services,
        categories={key: value for key, value in CATEGORIES.items()
                    if key != 'other' or any(category(s.service_type) == key for s in services)},
        scope=request.args.get('scope', ''),
        presets=[('Ayer', today - DAY, today - DAY), ('7 días', today - 6 * DAY, today),
                 ('30 días', today - 29 * DAY, today), ('Este mes', today.replace(day=1), today)],
    )
    try:
        start, end, service_ids, label = _filters(today, services)
    except ValueError as error:
        return render_template('admin/occupancy_history.html', error=str(error),
                               start=request.args.get('date_from', ''), end=request.args.get('date_to', ''),
                               **options), 400

    days, skipped = occupancy_history(start, end, now, service_ids)
    if request.args.get('format') == 'csv':
        return _export(days, label, local, skipped)

    # Seleccionar el pico real de cada tramo, sin sumar los picos de días distintos.
    blocks = {}
    for day in days:
        if len(days) <= 31:
            key = day.day
        elif len(days) <= 120:
            key = day.day.isocalendar()[:2]
        else:
            key = day.day.year, day.day.month
        blocks.setdefault(key, []).append(day)
    peaks = [max(block, key=lambda d: d.peak) for block in blocks.values()]
    return render_template(
        'admin/occupancy_history.html', **options, start=start.isoformat(), end=end.isoformat(),
        label=label, days=days, skipped=skipped, peaks=peaks, peak=max(peaks, key=lambda d: d.peak),
        arrivals=sum(day.arrivals for day in days), departures=sum(day.departures for day in days),
        late_departures=sum(day.late_departures for day in days),
    )
