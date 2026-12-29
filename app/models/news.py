from uuid import uuid4

from sqlalchemy import inspect
from sqlalchemy.orm import defer

from app.extensions import db
from app.utils.clock import camping_datetime, utc_now


class CampingNews(db.Model):
    """Una sola publicación. La revisión protege las ediciones simultáneas."""

    __tablename__ = 'camping_news'
    __table_args__ = (db.CheckConstraint('id = 1', name='ck_camping_news_singleton'),)

    id = db.Column(db.Integer, primary_key=True, autoincrement=False, default=1)
    revision = db.Column(db.String(32), nullable=False)
    title = db.Column(db.String(140), nullable=False)
    content = db.Column(db.JSON, nullable=False)
    desktop_url = db.Column(db.String(512), nullable=False)
    mobile_url = db.Column(db.String(512), nullable=False)
    published_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __mapper_args__ = {
        'version_id_col': revision,
        'version_id_generator': lambda previous: uuid4().hex,
    }

    @classmethod
    def installed(cls):
        return inspect(db.session.connection()).has_table(cls.__tablename__)

    @classmethod
    def current(cls, *, banner_only=False):
        # También funciona con la revisión anterior durante un despliegue gradual.
        if not cls.installed():
            return None
        options = [defer(cls.content)] if banner_only else []
        return db.session.get(cls, 1, options=options, populate_existing=True)

    def public_data(self, *, banner_only=False):
        data = dict(title=self.title, desktop_url=self.desktop_url, mobile_url=self.mobile_url)
        if not banner_only:
            data.update(content=self.content, published_at=camping_datetime(self.published_at).isoformat())
        return data
