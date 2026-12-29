from datetime import datetime, timedelta, UTC
import json
from flask import current_app, Blueprint, jsonify, request
from flask_login import login_required
from werkzeug.datastructures import MultiDict
from wtforms import Form, StringField, IntegerField, DateField, TextAreaField
from wtforms.validators import DataRequired, Email, Length, NumberRange
from app.extensions import db, limiter
from app.services.cache_service import cache_service
from app.models.camping import CampingService, HeroImage, ServiceTestimonial, Suggestion
from app.models.booking_policy import BookingPolicy
from app.models.news import CampingNews
from app.services.email_service import send_camping_pre_reservation_email
from app.services.reservation_service import (
    StayUnavailable,
    available_units_by_night,
    camping_today,
    create_booking,
    get_camping_availability,
    parse_calendar_date,
)
from app.utils.logging_helper import add_activity

api_bp = Blueprint('api', __name__)

# Registrar rutas API de autenticación (2FA para panel/app externa)
from . import auth


class PreReservationForm(Form):
    service_id = IntegerField('service_id', validators=[DataRequired()])
    full_name = StringField('full_name', validators=[DataRequired(), Length(min=2, max=140)])
    email = StringField('email', validators=[DataRequired(), Email(), Length(max=140)])
    phone = StringField('phone', validators=[DataRequired(), Length(min=6, max=40)])
    guests = IntegerField('guests', validators=[DataRequired(), NumberRange(min=1)])
    check_in = DateField('check_in', validators=[DataRequired()], format='%Y-%m-%d')
    check_out = DateField('check_out', validators=[DataRequired()], format='%Y-%m-%d')
    notes = TextAreaField('notes', validators=[Length(max=2000)])
    lang = StringField('lang', validators=[Length(max=5)])


class SuggestionForm(Form):
    name = StringField('name', validators=[DataRequired(), Length(min=2, max=120)])
    email = StringField('email', validators=[DataRequired(), Email(), Length(max=140)])
    category = StringField('category', validators=[DataRequired(), Length(min=2, max=50)])
    message = TextAreaField('message', validators=[DataRequired(), Length(min=10, max=3000)])
    lang = StringField('lang', validators=[Length(max=5)])


def _safe_lang(value: str | None) -> str:
    if value in ('es', 'en', 'pt', 'zh'):
        return value
    return 'es'


def _request_payload() -> dict:
    payload = request.get_json(silent=True)
    if isinstance(payload, dict):
        return payload

    if request.form:
        return request.form.to_dict(flat=True)

    raw = request.get_data(as_text=True)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except (TypeError, ValueError):
            pass

    return {}


@api_bp.route('/public/services', methods=['GET'])
def public_services():
    lang = _safe_lang(request.args.get('lang'))
    search = (request.args.get('q') or '').strip().lower()
    service_type = (request.args.get('type') or '').strip().lower()

    query = CampingService.query.filter_by(is_active=True)
    if service_type and service_type != 'all':
        query = query.filter(CampingService.service_type == service_type)

    services = query.order_by(CampingService.is_featured.desc(), CampingService.created_at.desc()).all()

    if search:
        services = [
            service for service in services
            if search in service.localized_name(lang).lower()
            or search in service.localized_description(lang).lower()
            or search in service.service_type.lower()
        ]

    today = camping_today()
    nightly = available_units_by_night(services, today, today + timedelta(days=1))
    response = jsonify([
        {**service.to_public_dict(lang), 'available': nightly[service.id][0],
         'bookable_units': service.available_units, 'availability_date': today.isoformat()}
        for service in services
    ])
    response.cache_control.no_store = True
    return response


@api_bp.get('/public/news', defaults={'banner_only': False})
@api_bp.get('/public/news/banner', defaults={'banner_only': True})
def public_news(banner_only):
    news = CampingNews.current(banner_only=banner_only)
    response = jsonify(news.public_data(banner_only=banner_only) if news else None)
    response.cache_control.no_store = True
    return response


@api_bp.route('/public/hero-images', methods=['GET'])
def public_hero_images():
    cache_key = "public_hero_images"
    cached_data = cache_service.get(cache_key)
    if cached_data:
        return jsonify(cached_data)

    images = HeroImage.query.filter_by(is_active=True).order_by(HeroImage.sort_order.asc(), HeroImage.id.asc()).all()
    result = [img.url for img in images]
    
    cache_service.set(cache_key, result, timeout=3600) # Cache por 1 hora
    return jsonify(result)


def _public_testimonials_response():
    lang = _safe_lang(request.args.get('lang'))
    service_id = request.args.get('service_id', type=int)
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 8, type=int)
    
    cache_key = f"public_testimonios_{lang}_{service_id}_{page}_{per_page}"
    cached_data = cache_service.get(cache_key)
    if cached_data:
        return jsonify(cached_data)

    query = ServiceTestimonial.query.filter_by(is_published=True)
    if service_id:
        query = query.filter_by(service_id=service_id)
        
    pagination = query.order_by(ServiceTestimonial.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
    
    testimonials = [testimonial.to_public_dict(lang) for testimonial in pagination.items]
    result = {
        'testimonials': testimonials,
        'reviews': testimonials,
        'total': pagination.total,
        'pages': pagination.pages,
        'current_page': pagination.page
    }

    cache_service.set(cache_key, result, timeout=300)
    return jsonify(result)


@api_bp.route('/public/testimonios', methods=['GET'])
def public_testimonios():
    return _public_testimonials_response()


@api_bp.route('/public/reviews', methods=['GET'])
def public_reviews_alias():
    return _public_testimonials_response()


def _public_policy(policy, today, last_checkout):
    return {
        'today': today.isoformat(), 'last_checkout': last_checkout.isoformat() if last_checkout else None,
        'hold_hours': policy.hold_hours, 'version': policy.version,
    }


@api_bp.get('/public/booking-policy')
def public_booking_policy():
    # Para abrir el buscador sin consultar el inventario completo de cada mes.
    today = camping_today()
    policy = BookingPolicy.load()
    response = jsonify(_public_policy(policy, today, policy.last_checkout(today)))
    response.cache_control.no_store = True
    return response


@api_bp.route('/public/availability', methods=['GET'])
def public_availability():
    return _availability_response(public=True)


@api_bp.get('/admin/availability')
@login_required
def staff_availability():
    return _availability_response(public=False)


def _availability_response(*, public):
    service_id = request.args.get('service_id', type=int)
    if 'service_id' in request.args and (service_id is None or not 1 <= service_id <= 2_147_483_647):
        return jsonify({'error': 'Servicio inválido.'}), 400

    try:
        start_date = parse_calendar_date(request.args.get('start_date', ''))
        end_date = parse_calendar_date(request.args.get('end_date', ''))
    except ValueError:
        return jsonify({'error': 'Ingresá las dos fechas en formato AAAA-MM-DD.'}), 400

    policy = BookingPolicy.load() if public else None
    today = camping_today()
    last_checkout = policy.last_checkout(today) if policy else None
    try:
        services = get_camping_availability(
            start_date, end_date, service_id=service_id, lang=_safe_lang(request.args.get('lang')),
            last_checkout=last_checkout,
        )
    except ValueError as error:
        return jsonify({'error': str(error)}), 400

    if service_id is not None and not services:
        return jsonify({'error': 'Servicio no encontrado.'}), 404

    data = {'start_date': start_date.isoformat(), 'end_date': end_date.isoformat(), 'services': services}
    if policy:
        data['policy'] = _public_policy(policy, today, last_checkout)
    response = jsonify(data)
    response.cache_control.no_store = True
    return response


@api_bp.route('/public/pre-reservations', methods=['POST'])
@limiter.limit("15 per minute")
def create_pre_reservation():
    payload = _request_payload()
    if any(not isinstance(v, (str, int)) or isinstance(v, bool) for v in payload.values()):
        return jsonify({'error': 'Datos inválidos.'}), 400
    form = PreReservationForm(formdata=MultiDict({key: str(value) for key, value in payload.items()}))
    if not form.validate():
        return jsonify({'error': 'Datos inválidos', 'details': form.errors}), 400
    if not 1 <= form.service_id.data <= 2_147_483_647:
        return jsonify({'error': 'Servicio no encontrado'}), 404
    try:
        reservation, created = create_booking(
            service_id=form.service_id.data, check_in=form.check_in.data, check_out=form.check_out.data,
            guests=form.guests.data, full_name=form.full_name.data.strip(),
            email=form.email.data.strip().lower(), phone=form.phone.data.strip(), notes=(form.notes.data or '').strip(),
            lang=_safe_lang(form.lang.data), source='web', request_id=str(payload.get('request_id', '')),
            expected_rate=payload.get('expected_rate'), expected_currency=payload.get('expected_currency'),
            expected_policy_version=payload.get('expected_policy_version'),
        )
    except LookupError as error:
        return jsonify({'error': str(error)}), 404
    except ValueError as error:
        return jsonify({'error': str(error)}), 400
    except StayUnavailable as error:
        return jsonify({'error': str(error), 'code': 'availability_conflict'}), 409

    sent = send_camping_pre_reservation_email(reservation) if created else reservation.email_state == 'sent'
    deadline = reservation.payment_deadline
    hours = reservation.hold_hours
    if reservation.status in ('confirmado', 'confirmed'):
        message = 'Reserva confirmada.'
    elif deadline is None:
        message = 'Pre-reserva registrada sin vencimiento automático. El pago sigue pendiente.'
    elif hours:
        term = '1 hora' if hours == 1 else f'{hours} horas'
        message = f'Pre-reserva registrada. Tenés {term} para pagar y presentar el comprobante.'
    else:
        message = 'Pre-reserva registrada. Revisá la fecha de vencimiento del pago.'
    return jsonify({
        'message': message,
        'code': reservation.code,
        'expires_at': deadline.replace(tzinfo=UTC).isoformat() if deadline else None,
        'hold_hours': hours,
        'email_sent': sent,
        'payment_phone': current_app.config['PAYMENT_PHONE'],
        'payment_email': current_app.config['PAYMENT_EMAIL'],
        'estimated_total': reservation.estimated_total,
        'currency': reservation.quoted_currency,
    }), 201 if created else 200


@api_bp.route('/public/pre-reservations/confirm', methods=['GET'])
def confirm_public_pre_reservation():
    return jsonify({'error': 'Solo recepción puede confirmar el pago. Comunicate con el camping.'}), 410


@api_bp.route('/public/suggestions', methods=['POST'])
def create_suggestion():
    payload = _request_payload()
    form = SuggestionForm(formdata=MultiDict(payload))
    if not form.validate():
        return jsonify({'error': 'Datos inválidos', 'details': form.errors}), 400

    suggestion = Suggestion(
        name=form.name.data.strip(),
        email=form.email.data.strip().lower(),
        category=form.category.data.strip().lower(),
        message=form.message.data.strip(),
        lang=_safe_lang(form.lang.data),
    )

    db.session.add(suggestion)
    db.session.flush()
    add_activity('SUGGESTION_CREATE', f'Sugerencia #{suggestion.id} recibida desde el sitio.')
    db.session.commit()
    return jsonify({'message': 'Sugerencia registrada'}), 201


@api_bp.route('/public/health', methods=['GET'])
def public_health():
    return jsonify({'status': 'ok', 'timestamp': datetime.now(UTC).isoformat()})
