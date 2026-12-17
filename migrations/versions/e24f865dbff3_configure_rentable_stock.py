"""Recover configured stock from the legacy global availability counter.

Revision ID: e24f865dbff3
Revises: b7f7d9c2e41a
Create Date: 2026-11-26
"""
from alembic import op
import sqlalchemy as sa


revision = 'e24f865dbff3'
down_revision = 'b7f7d9c2e41a'
branch_labels = None
depends_on = None


def _convert_stock(restore_configured_stock):
    services = sa.table('camping_services', sa.column('id'), sa.column('available_units'), sa.column('total_units'))
    reservations = sa.table('pre_reservations', sa.column('service_id'), sa.column('status'))
    occupied = (
        sa.select(sa.func.count())
        .where(
            reservations.c.service_id == services.c.id,
            reservations.c.status.in_(('confirmado', 'activo', 'confirmed', 'active')),
        )
        .correlate(services)
        .scalar_subquery()
    )
    stock = services.c.available_units + occupied if restore_configured_stock else services.c.available_units - occupied
    op.execute(
        services.update().values(available_units=sa.case(
            (sa.or_(stock < 0, services.c.total_units <= 0), 0),
            (stock > services.c.total_units, services.c.total_units),
            else_=stock,
        ))
    )


def upgrade():
    _convert_stock(restore_configured_stock=True)


def downgrade():
    _convert_stock(restore_configured_stock=False)
