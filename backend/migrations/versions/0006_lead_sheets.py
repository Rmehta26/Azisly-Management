"""lead sheets: one Google Sheet of assigned leads per employee, synced both ways

Revision ID: 0006_lead_sheets
Revises: 0005_email_tracking
Create Date: 2026-12-04 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0006_lead_sheets'
down_revision = '0005_email_tracking'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'lead_sheets',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('employee_id', sa.Integer(), nullable=False),
        sa.Column('spreadsheet_id', sa.String(length=100), nullable=False),
        sa.Column('url', sa.String(length=500), nullable=False),
        sa.Column('sheet_gid', sa.Integer(), nullable=False),
        sa.Column('shared_with', sa.String(length=255), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('data_hash', sa.String(length=64), nullable=True),
        sa.Column('row_messages', sa.JSON(), nullable=False),
        sa.Column('last_pushed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_pulled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_changes', sa.Integer(), nullable=False),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['employee_id'], ['employees.id']),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'employee_id', name='uq_lead_sheet_employee'),
    )
    op.create_index('ix_lead_sheets_employee_id', 'lead_sheets', ['employee_id'])
    op.create_index('ix_lead_sheets_tenant_id', 'lead_sheets', ['tenant_id'])


def downgrade() -> None:
    op.drop_index('ix_lead_sheets_tenant_id', table_name='lead_sheets')
    op.drop_index('ix_lead_sheets_employee_id', table_name='lead_sheets')
    op.drop_table('lead_sheets')
