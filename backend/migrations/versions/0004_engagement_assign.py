"""engagement-based assignment and linked Mergo sheets on outreach

Revision ID: 0004_engagement_assign
Revises: 0003_outreach
Create Date: 2026-12-03 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0004_engagement_assign'
down_revision = '0003_outreach'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('outreaches', schema=None) as batch_op:
        batch_op.add_column(sa.Column('auto_assign', sa.JSON(), server_default='{}', nullable=False))
        batch_op.add_column(sa.Column('mergo_sheets', sa.JSON(), server_default='[]', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('outreaches', schema=None) as batch_op:
        batch_op.drop_column('mergo_sheets')
        batch_op.drop_column('auto_assign')
