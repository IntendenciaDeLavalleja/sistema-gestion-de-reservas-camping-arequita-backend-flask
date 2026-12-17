"""Hold accommodation for 24 hours, with recorded payment verification."""
from collections import defaultdict
from datetime import UTC, datetime, timedelta
import logging
from zoneinfo import ZoneInfo

from alembic import context, op
import sqlalchemy as sa

revision = 'a13c57be924d'
down_revision = 'e24f865dbff3'
branch_labels = None
depends_on = None

fields = {'payment_method': 20, 'confirmed_by': 64, 'cancelled_by': 64, 'request_id': 36, 'email_state': 16}


def _add_payment_columns():
    with op.batch_alter_table('pre_reservations') as batch:
        batch.add_column(sa.Column('quoted_rate', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('quoted_currency', sa.String(8), nullable=True))
        for name, length in fields.items():
            batch.add_column(sa.Column(name, sa.String(length), nullable=True))
        batch.create_unique_constraint('uq_pre_reservations_request_id', ['request_id'])


def upgrade():
    connection = op.get_bind()
    metadata = sa.MetaData()
    bookings = sa.Table('pre_reservations', metadata, autoload_with=connection)
    action = context.get_x_argument(as_dictionary=True).get('reservas_anteriores', 'conservar')
    if action not in ('conservar', 'eliminar'):
        raise RuntimeError('Usá reservas_anteriores=conservar o reservas_anteriores=eliminar.')
    if action == 'eliminar':
        # e24f865dbff3 ya recuperó las unidades ocupadas. Fijar el corte antes
        # del DDL y borrar recién al completarlo, sin reiniciar el autoincremento.
        last_id = connection.scalar(sa.select(sa.func.max(bookings.c.id)))
        _add_payment_columns()
        removed = 0
        if last_id is not None:
            result = connection.execute(bookings.delete().where(bookings.c.id <= last_id))
            removed = result.rowcount
        logging.getLogger('alembic.runtime.migration').info(
            'Reservas anteriores del camping eliminadas: %d', removed,
        )
        return

    now = datetime.now(UTC)
    today = now.astimezone(ZoneInfo('America/Montevideo')).date()
    now = now.replace(tzinfo=None)
    services = sa.Table('camping_services', metadata, autoload_with=connection)
    capacities = {
        row.id: min(row.total_units, row.available_units)
        for row in connection.execute(sa.select(services))
    }
    deadlines = []
    changes = defaultdict(lambda: defaultdict(int))
    # Antes del primer DDL (MariaDB hace commit implícito), verificar las solicitudes
    # que antes no consumían cupo. Nunca elegir automáticamente quién pierde su lugar.
    for row in connection.execute(sa.select(bookings).where(
        bookings.c.status.in_(('pendiente', 'pending', 'confirmado', 'confirmed', 'activo', 'active')),
    )):
        if row.status in ('pendiente', 'pending'):
            deadline = min(row.expires_at, row.created_at + timedelta(hours=24)) if row.created_at else row.expires_at
            deadlines.append((row.id, deadline))
            if deadline <= now:
                continue
        if row.check_out > today and row.check_in < row.check_out:
            changes[row.service_id][max(today, row.check_in)] += 1
            changes[row.service_id][row.check_out] -= 1
    for service_id, events in changes.items():
        used = 0
        for day, change in sorted(events.items()):
            used += change
            if used > capacities[service_id]:
                raise RuntimeError(
                    f'Revisá el alojamiento {service_id} para el {day}. Hay {used} reservas '
                    f'vigentes. Cupos habilitados: {capacities[service_id]}. Resolvé el exceso antes de migrar.'
                )

    _add_payment_columns()
    for booking_id, deadline in deadlines:
        values = {'expires_at': deadline}
        if deadline <= now:
            values.update(status='expirado', archived_at=deadline, archive_reason='Venció el plazo de pago.')
        connection.execute(bookings.update().where(bookings.c.id == booking_id).values(**values))
    for previous, current in {
        'pending': 'pendiente', 'confirmed': 'confirmado', 'active': 'activo',
        'completed': 'completado', 'expired': 'expirado', 'cancelled': 'archivado_admin',
        'archived_admin': 'archivado_admin',
    }.items():
        connection.execute(bookings.update().where(bookings.c.status == previous).values(status=current))


def downgrade():
    # Las reservas eliminadas solo se pueden recuperar desde el respaldo.
    with op.batch_alter_table('pre_reservations') as batch:
        batch.drop_constraint('uq_pre_reservations_request_id', type_='unique')
        batch.drop_column('quoted_currency')
        batch.drop_column('quoted_rate')
        for name in fields:
            batch.drop_column(name)
