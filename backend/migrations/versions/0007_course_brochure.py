"""course brochure (attached to the Mergo Gmail draft); lead sheet snapshot of the cells the CRM last wrote

Revision ID: 0007_course_brochure
Revises: 0006_lead_sheets
Create Date: 2026-12-04 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0007_course_brochure'
down_revision = '0006_lead_sheets'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('courses') as b:
        b.add_column(sa.Column('brochure_filename', sa.String(length=255), nullable=True))
        b.add_column(sa.Column('brochure_path', sa.String(length=500), nullable=True))
    with op.batch_alter_table('lead_sheets') as b:
        b.add_column(sa.Column('pushed_values', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('lead_sheets') as b:
        b.drop_column('pushed_values')
    with op.batch_alter_table('courses') as b:
        b.drop_column('brochure_path')
        b.drop_column('brochure_filename')
