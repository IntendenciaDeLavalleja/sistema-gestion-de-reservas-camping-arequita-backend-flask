from io import BytesIO
import json
from uuid import uuid4

import pytest
from PIL import Image

from app.extensions import db
from app.models.camping import MediaAsset
from app.models.news import CampingNews
from app.models.user import ActivityLog
from app.services.minio_service import minio_service
from app.services.news import read_content
from test_payment_holds import reception


ADMIN = '/admin/camping/novedades'
NEWS = '/api/public/news'
CLEANUP = '/admin/camping/media-cleanup'
CONTENT = [
    {'insert': 'Paseos por el río'},
    {'insert': '\n', 'attributes': {'header': 2}},
    {'insert': 'Sábado', 'attributes': {'bold': True}},
    {'insert': '\n', 'attributes': {'list': 'bullet'}},
    {'insert': 'Mapa', 'attributes': {'link': 'https://example.org/plano'}},
    {'insert': '\n'},
]


def image(size):
    source = BytesIO()
    Image.new('RGB', size, 'seagreen').save(source, 'PNG')
    source.seek(0)
    return source, 'paseo.png'


def payload(action='publish', revision='', **changes):
    data = dict(action=action, revision=revision, title='Paseo guiado', content=json.dumps(CONTENT))
    if action in ('publish', 'replace'):
        data.update(desktop=image((1920, 480)), mobile=image((800, 400)))
    data.update(changes)
    return data


@pytest.fixture
def site(reception, monkeypatch):
    objects = {}

    def upload(content, mime):
        assert mime == 'image/webp'
        key = str(uuid4()) + '.webp'
        with Image.open(BytesIO(content)) as photo:
            assert photo.format == 'WEBP'
            objects[key] = photo.size
        return key

    monkeypatch.setattr(minio_service, 'upload_file', upload)
    monkeypatch.setattr(minio_service, 'get_file_url', lambda name: f'https://images.example.org/{name}')
    monkeypatch.setattr(minio_service, 'remove_object', lambda name: bool(objects.pop(name, None)))
    return reception[0], objects


def test_news_permissions_and_empty_state(site):
    client, objects = site
    guest = client.application.test_client()
    assert guest.get(ADMIN).status_code in (302, 401)
    assert guest.post(ADMIN, data=payload()).status_code in (302, 401)
    assert guest.get(NEWS).json is None and guest.get(NEWS + '/banner').json is None
    assert not objects
    assert 'Novedades' in client.get('/admin/opciones').text
    assert 'Publicar novedad' in client.get(ADMIN).text


def test_full_publication_cycle_keeps_only_current_news(site):
    client, objects = site
    assert client.post(ADMIN, data=payload()).status_code == 200
    first = CampingNews.query.one()
    revision = first.revision
    previous_url = first.desktop_url
    assert set(objects.values()) == {(1920, 480), (800, 400)}
    detail = client.get(NEWS)
    assert detail.cache_control.no_store and detail.json['content'] == CONTENT
    assert detail.json['published_at'].endswith('-03:00')
    banner = client.get(NEWS + '/banner')
    assert banner.json == {key: detail.json[key] for key in ('title', 'desktop_url', 'mobile_url')}
    assert banner.cache_control.no_store
    assert 'Guardar cambios' in client.get(ADMIN).text
    assert 'no podrás recuperarla' in client.get(ADMIN + '?nueva=1').text

    edit = payload('edit', revision, title='Cambio de horario')
    assert client.post(ADMIN, data=edit).status_code == 200
    second = CampingNews.query.one()
    assert second.revision != revision
    assert second.desktop_url == previous_url
    assert client.get(NEWS).json['published_at'] == detail.json['published_at']
    assert client.post(ADMIN, data=edit).status_code == 409
    assert client.post(ADMIN, data=payload()).status_code == 409
    assert client.post(ADMIN, data=payload('replace', second.revision)).status_code == 400
    assert client.post(ADMIN, data=payload('replace', second.revision, confirm='replace', mobile=None)).status_code == 400
    assert client.get(NEWS).json['title'] == 'Cambio de horario'
    assert len(objects) == 2

    before = set(objects)
    data = payload('edit', second.revision, desktop=image((1920, 480)))
    assert client.post(ADMIN, data=data).status_code == 200
    assert len(before.intersection(objects)) == 1 and len(objects) == 2
    revision = CampingNews.query.one().revision
    before = set(objects)
    replacement = payload('replace', revision, title='Nueva temporada', confirm='replace')
    assert client.post(ADMIN, data=replacement).status_code == 200
    assert not before.intersection(objects)
    assert len(objects) == MediaAsset.query.count() == 2
    assert client.get(NEWS).json['title'] == 'Nueva temporada'
    assert CampingNews.query.count() == 1

    remove = dict(action='remove', revision=CampingNews.query.one().revision)
    assert client.post(ADMIN, data=remove).status_code == 400
    assert client.post(ADMIN, data={**remove, 'confirm': 'remove'}).status_code == 200
    assert client.get(NEWS).json is None
    assert not objects and MediaAsset.query.count() == 0
    assert [log.action for log in ActivityLog.query.order_by(ActivityLog.id)] == [
        'NEWS_PUBLISH', 'NEWS_EDIT', 'NEWS_EDIT', 'NEWS_REPLACE', 'NEWS_REMOVE',
    ]


@pytest.mark.parametrize('change', ['wrong_size', 'fake', 'missing', 'title', 'blank', 'object'])
def test_invalid_content_or_size_never_uploads(site, change):
    client, objects = site
    invalid = {
        'wrong_size': dict(mobile=image((1920, 480))),
        'fake': dict(desktop=(BytesIO(b'invalid'), 'invalid.png')),
        'missing': dict(desktop=None),
        'title': dict(title='  '),
        'blank': dict(content=json.dumps([{'insert': '  \n'}])),
        'object': dict(content='{}'),
    }
    assert client.post(ADMIN, data=payload(**invalid[change])).status_code == 400
    assert not objects and client.get(NEWS).json is None


@pytest.mark.parametrize('op', [
    {'insert': {'image': 'https://example.org/imagen.png'}},
    {'insert': 'Texto', 'attributes': {'link': 'javascript:void(0)'}},
    {'insert': 'Texto', 'attributes': {'link': 'data:text/html,abc'}},
    {'insert': 'Texto', 'attributes': {'color': '#FFF'}},
    {'insert': 'Texto', 'attributes': {'header': 2}},
    {'insert': 'a' * 20001},
    {'delete': 3},
])
def test_invalid_rich_text(op):
    with pytest.raises(ValueError):
        read_content(json.dumps([op, {'insert': '\n'}]))


def test_old_news_survives_upload_or_write_failure(site, monkeypatch):
    client, objects = site
    assert client.post(ADMIN, data=payload()).status_code == 200
    expected = client.get(NEWS).json
    revision = CampingNews.query.one().revision
    original = set(objects)
    upload = minio_service.upload_file

    def fail(*args, **kwargs):
        raise RuntimeError('temporary failure')

    def fail_second(*args):
        return upload(*args) if len(objects) == 2 else fail()

    for target, method, replacement in [
        (minio_service, 'upload_file', fail_second),
        (db.session, 'commit', fail),
    ]:
        with monkeypatch.context() as patch:
            patch.setattr(target, method, replacement)
            response = client.post(ADMIN, data=payload('replace', revision, title='Otra', confirm='replace'))
            assert response.status_code == 503
        assert original == set(objects) and client.get(NEWS).json == expected
        assert MediaAsset.query.count() == 2 and ActivityLog.query.count() == 1


def test_cleanup_skips_active_banners(site, monkeypatch):
    client, objects = site
    assert client.post(ADMIN, data=payload()).status_code == 200
    name = next(iter(objects))
    assert name not in client.get(CLEANUP).text
    assert client.post(CLEANUP, data={'object_name': name}).status_code == 302
    assert name in objects and MediaAsset.query.count() == 2
    monkeypatch.setattr(minio_service, 'remove_object', lambda name: False)
    delete = dict(action='remove', revision=CampingNews.query.one().revision, confirm='remove')
    assert client.post(ADMIN, data=delete).status_code == 200
    assert name in client.get(CLEANUP).text


def test_rollout_before_migration(site):
    client, objects = site
    CampingNews.__table__.drop(db.engine)
    assert client.get(NEWS).json is None
    assert client.get(NEWS + '/banner').json is None
    assert client.get(ADMIN).status_code == 503
    assert client.post(ADMIN, data=payload()).status_code == 503
    assert client.get('/admin/').status_code == 200
    assert not objects
