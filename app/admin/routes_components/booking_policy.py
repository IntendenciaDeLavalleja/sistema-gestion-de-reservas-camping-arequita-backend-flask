from datetime import date, timedelta

from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models.booking_policy import BookingPolicy, DEFAULT_HOURS
from app.services.reservation_service import camping_today
from app.utils.logging_helper import add_activity

from .. import admin_bp


def _limit(mode, name, minimum, maximum, label):
    choice = request.form.get(mode)
    if choice == 'unlimited':
        return None
    value = request.form.get(name, '').strip()
    if (choice != 'limited' or not value.isascii() or not value.isdecimal()
            or len(value) > len(str(maximum)) or not minimum <= int(value) <= maximum):
        raise ValueError(f'Indicá {label} en números enteros entre {minimum} y {maximum}.')
    return int(value)


@admin_bp.route('/camping/plazos', methods=['GET', 'POST'])
@login_required
def booking_settings():
    today = camping_today()
    # Mantener vencimientos y fechas del calendario dentro de los años de cuatro cifras.
    max_hours = (date(9999, 12, 29) - today).days * 24
    max_months = (9998 - today.year) * 12 + 12 - today.month
    saving = request.method == 'POST'
    policy = BookingPolicy.load(editing=saving)
    status = 200
    if not policy.installed:
        flash('Falta aplicar la migración de plazos. Se mantienen las condiciones anteriores.', 'error')
        status = 503
    elif saving and request.form.get('version') != str(policy.version):
        db.session.rollback()
        flash('Los plazos cambiaron en otra sesión. Revisá los valores actuales antes de guardar.', 'error')
        status = 409
    elif saving:
        try:
            hours = _limit('hold_mode', 'hold_hours', 1, max_hours, 'las horas')
            months = _limit('calendar_mode', 'advance_months', 0, max_months, 'los meses')
            if (hours, months) != (policy.hold_hours, policy.advance_months):
                before = f'{policy.hold_label} · {policy.calendar_label}'
                policy.hold_hours, policy.advance_months = hours, months
                policy.version += 1
                db.session.add(policy)
                add_activity('BOOKING_POLICY_UPDATE',
                             f'{before} → {policy.hold_label} · {policy.calendar_label}')
                db.session.commit()
                flash('Plazos guardados. Ya se aplican a las nuevas pre-reservas.', 'success')
            else:
                db.session.rollback()
                flash('Los plazos ya tenían esos valores.', 'info')
            return redirect(url_for('admin.booking_settings'))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), 'error')
            status = 400
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception('No se pudieron guardar los plazos de reservas')
            flash('No se pudieron guardar los cambios. Revisá los plazos e intentá nuevamente.', 'error')
            policy = BookingPolicy.load()
            status = 503

    checkout = policy.last_checkout(today)
    return render_template(
        'admin/booking_settings.html', policy=policy, today=today, default_hours=DEFAULT_HOURS,
        max_hours=max_hours, max_months=max_months, checkout=checkout,
        last_night=checkout - timedelta(days=1) if checkout else None,
    ), status
