"""Publicación única de novedades del camping.

Revision ID: 9d73ac1be602
Revises: b62fe38cd190
"""

from alembic import op
import sqlalchemy as sa


revision = '9d73ac1be602'
down_revision = 'b62fe38cd190'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'camping_news',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column('revision', sa.String(32), nullable=False),
        sa.Column('title', sa.String(140), nullable=False),
        sa.Column('content', sa.JSON(), nullable=False),
        sa.Column('desktop_url', sa.String(512), nullable=False),
        sa.Column('mobile_url', sa.String(512), nullable=False),
        sa.Column('published_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('id = 1', name='ck_camping_news_singleton'),
    )


def downgrade():
    op.drop_table('camping_news')
