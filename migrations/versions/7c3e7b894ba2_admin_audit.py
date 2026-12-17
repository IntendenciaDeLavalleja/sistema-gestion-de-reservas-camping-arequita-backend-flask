"""Versionar sesiones administrativas e indexar las fechas de auditoría.

Revision ID: 7c3e7b894ba2
Revises: a13c57be924d
"""

from alembic import op
import sqlalchemy as sa


revision = '7c3e7b894ba2'
down_revision = 'a13c57be924d'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('admin_users', sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'))
    op.create_index('ix_activity_logs_timestamp', 'activity_logs', ['timestamp'])


def downgrade():
    op.drop_index('ix_activity_logs_timestamp', table_name='activity_logs')
    op.drop_column('admin_users', 'session_version')
