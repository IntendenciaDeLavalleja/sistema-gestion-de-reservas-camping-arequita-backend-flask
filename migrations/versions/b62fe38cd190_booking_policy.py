"""Agregar la configuración del camping sin modificar las reservas existentes.

Revision ID: b62fe38cd190
Revises: 7c3e7b894ba2
"""

from alembic import op
import sqlalchemy as sa


revision = 'b62fe38cd190'
down_revision = '7c3e7b894ba2'
branch_labels = None
depends_on = None


def upgrade():
    table = op.create_table(
        'camping_booking_policy',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column('hold_hours', sa.Integer(), nullable=True),
        sa.Column('advance_months', sa.Integer(), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.CheckConstraint('id = 1', name='ck_policy_singleton'),
        sa.CheckConstraint('hold_hours >= 1', name='ck_policy_hours'),
        sa.CheckConstraint('advance_months >= 0', name='ck_policy_months'),
    )
    op.bulk_insert(table, [dict(id=1, hold_hours=24, advance_months=None, version=0)])


def downgrade():
    op.drop_table('camping_booking_policy')
