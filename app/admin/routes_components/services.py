import re
import unicodedata

from flask import abort, current_app, render_template, request, redirect, url_for, flash
from flask_login import login_required
from app.extensions import db
from app.services.cache_service import cache_service
from app.models.camping import CampingService, ServiceImage, MediaAsset, Amenity
from app.utils.logging_helper import log_activity
from app.services.minio_service import minio_service, prepare_photo
from app.services.reservation_service import inventory_commitments, lock_camping_service
from .. import admin_bp


class ServiceInputError(ValueError):
    pass


def _slug_available(slug, service_id):
    matching = db.session.scalar(db.select(CampingService.id).where(CampingService.slug == slug))
    return matching is None or matching == service_id


def _generate_slug(name, service_id):
    latin = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode('ascii').lower()
    base = re.sub(r'[^a-z0-9]+', '-', latin).strip('-') or 'servicio'
    candidate = base[:120].rstrip('-')
    counter = 2
    while not _slug_available(candidate, service_id):
        suffix = f'-{counter}'
        candidate = base[:120 - len(suffix)].rstrip('-') + suffix
        counter += 1
    return candidate


def _update_service_fields(service):
    form = request.form
    name_es = form.get('name_es', '').strip()
    description_es = form.get('description_es', '').strip()
    service_type = form.get('service_type', '').strip().lower()
    if not (name_es and description_es and service_type):
        raise ServiceInputError('Completá el nombre, la descripción y el tipo de alojamiento.')

    total_units = form.get('total_units', type=int)
    total_units = (service.total_units or 0) if total_units is None else total_units
    available_units = form.get('available_units', type=int)
    if 'available_units' not in form and service.id:
        available_units = service.available_units
    elif form.get('available_units') and available_units is None:
        raise ServiceInputError('Ingresá una cantidad de unidades válida.')
    elif available_units is None:
        available_units = total_units
    if not 0 <= available_units <= total_units:
        raise ServiceInputError('Las unidades habilitadas deben estar entre cero y el total de unidades.')
    capacity = form.get('capacity', type=int)
    price = form.get('price', type=int)
    if not capacity or capacity < 1 or price is None or price < 0 or max(total_units, price, capacity) > 2_147_483_647:
        raise ServiceInputError('Revisá las cantidades y el precio por noche.')
    if service.id:
        peak, minimum = inventory_commitments(service.id)
        if available_units < peak:
            raise ServiceInputError(f'Hay reservas vigentes que necesitan al menos {peak} unidades habilitadas.')
        if capacity < minimum:
            raise ServiceInputError(f'Hay una reserva para {minimum} personas. Revisala antes de reducir la capacidad.')

    slug = form.get('slug', '').strip().lower() or service.slug or _generate_slug(name_es, service.id)
    if len(slug) > 120:
        raise ServiceInputError('El identificador admite hasta 120 caracteres.')
    if not _slug_available(slug, service.id):
        raise ServiceInputError('Ya existe un alojamiento con ese identificador.')

    service.slug = slug
    service.service_type = service_type
    service.name_es = name_es
    service.name_en = form.get('name_en', '').strip() or service.name_en or name_es
    service.name_pt = form.get('name_pt', '').strip() or service.name_pt or name_es
    service.description_es = description_es
    service.description_en = form.get('description_en', '').strip() or service.description_en or description_es
    service.description_pt = form.get('description_pt', '').strip() or service.description_pt or description_es
    service.price = price
    service.currency = (form.get('currency') or 'UYU').strip().upper()
    service.capacity = capacity
    service.total_units = total_units
    service.available_units = available_units
    service.is_featured = form.get('is_featured') == 'on'
    service.is_promo = form.get('is_promo') == 'on'
    service.is_active = form.get('is_active') == 'on'
    amenity_ids = form.getlist('amenity_ids', type=int)
    service.amenities = Amenity.query.filter(Amenity.id.in_(amenity_ids)).all()


def _save_service(service, *, replace_images, action):
    uploaded_objects = []
    try:
        _update_service_fields(service)
        images = [image for image in request.files.getlist('images') if image.filename]

        if service.id is None:
            db.session.add(service)
            db.session.flush()

        if images:
            gallery = ServiceImage.query.filter_by(service_id=service.id)
            current_count = 0 if replace_images else gallery.count()
            if current_count + len(images) > 3:
                raise ServiceInputError('Cada alojamiento admite hasta tres imágenes.')
            if replace_images:
                gallery.delete()

            for index, uploaded in enumerate(images):
                try:
                    photo = prepare_photo(uploaded)
                except ValueError as error:
                    raise ServiceInputError(str(error)) from error
                object_name = minio_service.upload_file(photo, 'image/webp')
                uploaded_objects.append(object_name)
                image_url = minio_service.get_file_url(object_name)
                if not image_url:
                    raise ServiceInputError('No se pudo generar la URL pública de la imagen.')

                db.session.add(ServiceImage(service_id=service.id, url=image_url, sort_order=current_count + index))
                db.session.add(MediaAsset(
                    object_name=object_name,
                    url=image_url,
                    mime_type='image/webp',
                    size_bytes=len(photo),
                    usage_type='service',
                    reference_id=service.id,
                ))

        db.session.commit()
    except Exception as error:
        db.session.rollback()
        for object_name in uploaded_objects:
            minio_service.remove_object(object_name)
        if isinstance(error, ServiceInputError):
            flash(str(error), 'error')
        else:
            current_app.logger.exception('No se pudo guardar el alojamiento')
            flash('No se pudo guardar el alojamiento. Intentá nuevamente.', 'error')
        return False

    cache_service.clear_prefix('public_')
    log_activity(action, f'Alojamiento guardado: {service.slug}')
    flash('Alojamiento guardado correctamente.', 'success')
    return True


@admin_bp.route('/camping/services', methods=['GET', 'POST'])
@login_required
def camping_services():
    if request.method == 'POST':
        service_id = request.form.get('service_id', type=int)
        service = lock_camping_service(service_id) if service_id else CampingService()
        if service is None:
            flash('Servicio no encontrado', 'error')
            return redirect(url_for('admin.camping_services'))

        _save_service(service, replace_images=True, action='SERVICE_UPSERT')
        return redirect(url_for('admin.camping_services'))

    all_services = CampingService.query.order_by(CampingService.created_at.desc()).all()
    all_amenities = Amenity.query.order_by(Amenity.name_es.asc()).all()
    return render_template('admin/camping_services.html', services=all_services, amenities=all_amenities)


@admin_bp.route('/camping/services/<int:service_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_camping_service(service_id):
    if request.method == 'POST':
        service = lock_camping_service(service_id)
        if service is None:
            abort(404)
        if _save_service(service, replace_images=False, action='SERVICE_UPDATE'):
            return redirect(url_for('admin.camping_services'))
        return redirect(url_for('admin.edit_camping_service', service_id=service_id))

    service = CampingService.query.get_or_404(service_id)
    available_amenities = Amenity.query.order_by(Amenity.name_es.asc()).all()
    return render_template('admin/camping_service_edit.html', service=service, available_amenities=available_amenities)


@admin_bp.route('/camping/services/image/<int:image_id>/delete', methods=['POST'])
@login_required
def delete_service_image(image_id):
    image = ServiceImage.query.get_or_404(image_id)
    service_id = image.service_id
    try:
        asset = MediaAsset.query.filter_by(url=image.url).first()
        if asset:
            if not minio_service.remove_object(asset.object_name):
                flash('No se pudo eliminar la imagen del almacenamiento.', 'error')
                return redirect(url_for('admin.edit_camping_service', service_id=service_id))
            db.session.delete(asset)
        db.session.delete(image)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('No se pudo eliminar la imagen del alojamiento')
        flash('No se pudo eliminar la imagen.', 'error')
        return redirect(url_for('admin.edit_camping_service', service_id=service_id))

    cache_service.clear_prefix('public_')
    log_activity('SERVICE_IMAGE_DELETE', f'Imagen eliminada de servicio ID: {service_id}')
    flash('Imagen eliminada de la galería', 'success')
    return redirect(url_for('admin.edit_camping_service', service_id=service_id))


@admin_bp.route('/camping/services/<int:service_id>/delete', methods=['POST'])
@login_required
def delete_camping_service(service_id):
    service = lock_camping_service(service_id)
    if service is None:
        abort(404)
    slug = service.slug
    if service.pre_reservations.first():
        flash('Este alojamiento tiene historial de reservas. Desmarcá «Mostrar en el sitio web» para dejar de ofrecerlo.', 'error')
        return redirect(url_for('admin.edit_camping_service', service_id=service_id))
    try:
        db.session.delete(service)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('No se pudo eliminar el alojamiento')
        flash('No se pudo eliminar el alojamiento.', 'error')
        return redirect(url_for('admin.camping_services'))
    cache_service.clear_prefix("public_")
    log_activity('SERVICE_DELETE', f'Servicio eliminado: {slug}')
    flash('Servicio eliminado', 'success')
    return redirect(url_for('admin.camping_services'))
