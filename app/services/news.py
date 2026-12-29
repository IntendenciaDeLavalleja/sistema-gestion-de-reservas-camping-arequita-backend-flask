import json
from urllib.parse import urlsplit

from flask import current_app

from app.extensions import db
from app.models.camping import MediaAsset
from app.services.minio_service import minio_service, prepare_photo

BANNERS = {
    'desktop': ('Escritorio', (1920, 480)),
    'mobile': ('Celular', (800, 400)),
}
MAX_TEXT = 20000
MAX_TITLE = 140


def _valid_link(value):
    if not isinstance(value, str) or len(value) > 2048 or '\\' in value or any(
        char.isspace() or ord(char) < 32 for char in value
    ):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in ('http', 'https') and bool(parsed.hostname) and not parsed.username
    except ValueError:
        return False


def read_content(raw):
    """Solo se aceptan operaciones de texto de Quill, nunca HTML ni objetos incrustados."""
    invalid = 'El contenido tiene un formato no admitido. Revisá el texto y los enlaces.'
    if not raw or len(raw) > 150_000:
        raise ValueError('Revisá la extensión del contenido de la novedad.')
    try:
        ops = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ValueError(invalid) from error
    if not isinstance(ops, list) or not 1 <= len(ops) <= 2000:
        raise ValueError(invalid)
    pieces = []
    for op in ops:
        if not isinstance(op, dict) or op.keys() - {'insert', 'attributes'}:
            raise ValueError(invalid)
        text = op.get('insert')
        attrs = op.get('attributes', {})
        if not isinstance(text, str) or not text or not isinstance(attrs, dict):
            raise ValueError(invalid)
        if any(0xd800 <= ord(char) <= 0xdfff for char in text):
            raise ValueError(invalid)
        if attrs.keys() & {'header', 'list', 'blockquote'}:
            if len(attrs) != 1 or text.strip('\n'):
                raise ValueError(invalid)
        for key, value in attrs.items():
            if key in ('bold', 'italic', 'underline', 'blockquote') and value is True:
                continue
            if key == 'header' and type(value) is int and value in (2, 3):
                continue
            if key == 'list' and value in ('ordered', 'bullet'):
                continue
            if key == 'link':
                if not _valid_link(value):
                    raise ValueError('Usá enlaces completos que empiecen con https:// o http://.')
                continue
            raise ValueError(invalid)
        pieces.append(text)
    body = ''.join(pieces)
    if not body.strip() or not body.endswith('\n') or len(body) > MAX_TEXT + 1:
        raise ValueError(f'Escribí el contenido de la novedad (hasta {MAX_TEXT} caracteres).')
    return ops


def prepare_banners(files, *, editing):
    photos = {}
    for key, (label, size) in BANNERS.items():
        uploaded = files.get(key)
        if not uploaded or not uploaded.filename:
            if not editing:
                raise ValueError(f'Falta el banner para {label.lower()}.')
            continue
        try:
            photos[key] = prepare_photo(uploaded, required_size=size)
        except ValueError as error:
            raise ValueError(f'{label}. {error}') from error
    return photos


def upload_banners(news, photos, created):
    for key, photo in photos.items():
        name = minio_service.upload_file(photo, 'image/webp')
        created.append(name)
        url = minio_service.get_file_url(name)
        if not url:
            raise RuntimeError('No se obtuvo la URL de la imagen.')
        setattr(news, f'{key}_url', url)
        db.session.add(MediaAsset(
            object_name=name, url=url, mime_type='image/webp', size_bytes=len(photo),
            usage_type=f'news_{key}', reference_id=1,
        ))


def discard_files(names):
    for name in names:
        if not minio_service.remove_object(name):
            current_app.logger.warning('No se pudo retirar el banner %s de MinIO.', name)


def retire_banners(urls):
    """Solo después del commit. Si MinIO falla, queda disponible en Archivos del sitio."""
    if not urls:
        return
    try:
        old = MediaAsset.query.filter(
            MediaAsset.usage_type.in_(['news_desktop', 'news_mobile']),
            MediaAsset.url.in_(urls),
        ).all()
        for asset in old:
            if minio_service.remove_object(asset.object_name):
                db.session.delete(asset)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Quedaron banners pendientes de limpieza.')
