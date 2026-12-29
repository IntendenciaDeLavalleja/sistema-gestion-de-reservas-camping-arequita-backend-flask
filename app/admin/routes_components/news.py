from flask import current_app, flash, jsonify, render_template, request
from flask_login import login_required
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.extensions import db
from app.models.news import CampingNews
from app.services.news import (
    BANNERS, MAX_TEXT, MAX_TITLE, discard_files, prepare_banners, read_content,
    retire_banners, upload_banners,
)
from app.utils.clock import camping_datetime, utc_now
from app.utils.logging_helper import add_activity
from .. import admin_bp


STALE = 'Otra persona modificó la novedad. Recargá la página antes de continuar.'


@admin_bp.get('/camping/novedades')
@login_required
def camping_news():
    if not CampingNews.installed():
        return render_template('admin/camping_news.html', installed=False), 503
    news = db.session.get(CampingNews, 1)
    editing = bool(news and request.args.get('nueva') != '1')
    return render_template(
        'admin/camping_news.html', installed=True, news=news, editing=editing,
        banners=BANNERS, max_title=MAX_TITLE, max_text=MAX_TEXT,
        updated=camping_datetime(news.updated_at) if news else None,
    )


@admin_bp.post('/camping/novedades')
@login_required
def publish_news():
    if not CampingNews.installed():
        return jsonify(error='Falta actualizar la base de datos para publicar novedades.'), 503
    current = db.session.get(CampingNews, 1, populate_existing=True)
    action = request.form.get('action')
    if request.form.get('revision') != (current.revision if current else ''):
        return jsonify(error=STALE), 409
    if action not in (('edit', 'replace', 'remove') if current else ('publish',)):
        return jsonify(error='Operación no válida para la novedad actual.'), 400
    if action in ('replace', 'remove') and request.form.get('confirm') != action:
        return jsonify(error='Confirmá la operación. Este cambio no se puede deshacer.'), 400

    old_urls = {current.desktop_url, current.mobile_url} if current else set()
    if action != 'remove':
        title = request.form.get('title', '').strip()
        if not 1 <= len(title) <= MAX_TITLE:
            return jsonify(error=f'Escribí un título de hasta {MAX_TITLE} caracteres.'), 400
        try:
            content = read_content(request.form.get('content'))
            photos = prepare_banners(request.files, editing=action == 'edit')
        except ValueError as error:
            return jsonify(error=str(error)), 400

    created = []
    try:
        if action == 'remove':
            detail = current.title
            db.session.delete(current)
        else:
            news = current or CampingNews(id=1)
            detail = f'{current.title} → {title}' if action == 'replace' else title
            news.title, news.content = title, content
            news.updated_at = utc_now()
            if action != 'edit':
                news.published_at = news.updated_at
            upload_banners(news, photos, created)
            old_urls.difference_update((news.desktop_url, news.mobile_url))
            db.session.add(news)
        add_activity(f'NEWS_{action.upper()}', detail)
        db.session.commit()
    except (StaleDataError, IntegrityError):
        db.session.rollback()
        discard_files(created)
        return jsonify(error=STALE), 409
    except Exception:
        db.session.rollback()
        discard_files(created)
        current_app.logger.exception('No se pudo guardar la novedad.')
        return jsonify(error='No se guardaron los cambios. Revisá la conexión y volvé a intentar.'), 503

    retire_banners(old_urls)
    messages = {
        'publish': 'Novedad publicada en la portada.',
        'edit': 'Cambios guardados en la novedad publicada.',
        'replace': 'La nueva novedad sustituyó a la anterior.',
        'remove': 'Novedad retirada del sitio.',
    }
    flash(messages[action], 'success')
    return jsonify(ok=True)
