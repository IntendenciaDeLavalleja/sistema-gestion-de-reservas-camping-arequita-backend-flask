from datetime import date, datetime, timedelta

from sqlalchemy import inspect, select

from app.extensions import db


# expires_at es DATETIME NOT NULL. Este extremo de su rango conserva el índice
# y los filtros de cupos existentes, incluso en una versión anterior del backend.
NO_EXPIRY = datetime(9999, 12, 31, 23, 59, 59)
DEFAULT_HOURS = 24


class BookingPolicy(db.Model):
    """Una política para todo el camping. NULL desactiva cada límite por separado."""

    __tablename__ = 'camping_booking_policy'
    __table_args__ = (
        db.CheckConstraint('id = 1', name='ck_policy_singleton'),
        db.CheckConstraint('hold_hours >= 1', name='ck_policy_hours'),
        db.CheckConstraint('advance_months >= 0', name='ck_policy_months'),
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=False)
    hold_hours = db.Column(db.Integer, nullable=True)
    advance_months = db.Column(db.Integer, nullable=True)
    version = db.Column(db.Integer, nullable=False)
    installed = True

    @classmethod
    def load(cls, *, editing=False, booking=False):
        # Durante el despliegue se puede arrancar contra la revisión anterior.
        # Solo la ausencia de la tabla permite usar los valores anteriores.
        installed = inspect(db.session.connection()).has_table(cls.__tablename__)
        if installed:
            query = select(cls).where(cls.id == 1).execution_options(populate_existing=True)
            if editing or booking:
                query = query.with_for_update(read=booking)
            saved = db.session.scalar(query)
            if saved is not None:
                return saved
        return cls(id=1, hold_hours=DEFAULT_HOURS, advance_months=None, version=0, installed=installed)

    def expiry(self, created: datetime) -> datetime:
        return NO_EXPIRY if self.hold_hours is None else created + timedelta(hours=self.hold_hours)

    def last_checkout(self, today: date) -> date | None:
        """La primera noche cerrada todavía se puede elegir como salida."""
        if self.advance_months is None:
            return None
        years, month = divmod(today.month + self.advance_months, 12)
        return date(today.year + years, month + 1, 1)

    @property
    def hold_label(self):
        if self.hold_hours is None:
            return 'Sin vencimiento automático'
        return '1 hora' if self.hold_hours == 1 else f'{self.hold_hours} horas'

    @property
    def calendar_label(self):
        if self.advance_months is None:
            return 'Sin límite de anticipación'
        if not self.advance_months:
            return 'Solo el mes actual'
        return f"Mes actual + {self.advance_months} {'mes' if self.advance_months == 1 else 'meses'}"
