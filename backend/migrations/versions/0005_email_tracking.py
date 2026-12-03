"""email tracking: tracked emails, Gmail connection, link email events to tracked emails

Revision ID: 0005_email_tracking
Revises: 0004_engagement_assign
Create Date: 2026-12-03 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0005_email_tracking'
down_revision = '0004_engagement_assign'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'email_messages',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('tracking_id', sa.String(length=32), nullable=False),
        sa.Column('student_id', sa.Integer(), nullable=False),
        sa.Column('lead_id', sa.Integer(), nullable=True),
        sa.Column('course_id', sa.Integer(), nullable=True),
        sa.Column('employee_id', sa.Integer(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('campaign_id', sa.Integer(), nullable=True),
        sa.Column('to_email', sa.String(length=255), nullable=False),
        sa.Column('subject', sa.String(length=300), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('links', sa.JSON(), nullable=False),
        sa.Column('provider', sa.String(length=20), nullable=False),
        sa.Column('send_status', sa.String(length=20), nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('rfc_message_id', sa.String(length=255), nullable=True),
        sa.Column('gmail_message_id', sa.String(length=64), nullable=True),
        sa.Column('gmail_thread_id', sa.String(length=64), nullable=True),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('open_count', sa.Integer(), nullable=False),
        sa.Column('first_opened_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_opened_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('click_count', sa.Integer(), nullable=False),
        sa.Column('first_clicked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_clicked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reply_count', sa.Integer(), nullable=False),
        sa.Column('replied_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('bounced_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('bounce_reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['campaign_id'], ['campaigns.id']),
        sa.ForeignKeyConstraint(['course_id'], ['courses.id']),
        sa.ForeignKeyConstraint(['employee_id'], ['employees.id']),
        sa.ForeignKeyConstraint(['lead_id'], ['course_leads.id']),
        sa.ForeignKeyConstraint(['student_id'], ['students.id']),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('email_messages', schema=None) as b:
        b.create_index('ix_email_messages_tracking_id', ['tracking_id'], unique=True)
        for col in ('student_id', 'lead_id', 'course_id', 'employee_id', 'campaign_id', 'rfc_message_id',
                    'gmail_message_id', 'gmail_thread_id', 'tenant_id'):
            b.create_index(f'ix_email_messages_{col}', [col], unique=False)

    op.create_table(
        'gmail_connections',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=False),
        sa.Column('refresh_token_enc', sa.Text(), nullable=False),
        sa.Column('scopes', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('history_id', sa.String(length=32), nullable=True),
        sa.Column('watch_expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_sync_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('connected_by', sa.Integer(), nullable=True),
        sa.Column('connected_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('tenant_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['connected_by'], ['users.id']),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('gmail_connections', schema=None) as b:
        b.create_index('ix_gmail_connections_tenant_id', ['tenant_id'], unique=False)

    with op.batch_alter_table('email_events', schema=None) as b:
        b.add_column(sa.Column('email_message_id', sa.Integer(), nullable=True))
        b.create_index('ix_email_events_email_message_id', ['email_message_id'], unique=False)
        b.create_foreign_key('fk_email_events_email_message_id', 'email_messages', ['email_message_id'], ['id'])


def downgrade() -> None:
    with op.batch_alter_table('email_events', schema=None) as b:
        b.drop_constraint('fk_email_events_email_message_id', type_='foreignkey')
        b.drop_index('ix_email_events_email_message_id')
        b.drop_column('email_message_id')
    op.drop_table('gmail_connections')
    op.drop_table('email_messages')
