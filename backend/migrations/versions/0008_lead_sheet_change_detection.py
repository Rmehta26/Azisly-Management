"""lead sheets: cheap change detection (CRM fingerprint + Google modifiedTime) so idle sheets aren't rebuilt

Revision ID: 0008_sheet_change_check
Revises: 0007_course_brochure
Create Date: 2026-12-08 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0008_sheet_change_check'
down_revision = '0007_course_brochure'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('lead_sheets') as b:
        b.add_column(sa.Column('fingerprint', sa.String(length=64), nullable=True))
        b.add_column(sa.Column('sheet_modified', sa.String(length=40), nullable=True))
        b.add_column(sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('lead_sheets') as b:
        b.drop_column('checked_at')
        b.drop_column('sheet_modified')
        b.drop_column('fingerprint')
