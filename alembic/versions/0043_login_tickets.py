"""Logins waiting for their Continue-with-Google second step."""

from alembic import op
import sqlalchemy as sa


revision = "0043_login_tickets"
down_revision = "0042_public_submissions"
branch_labels = None
depends_on = None


def upgrade():
    if "login_tickets" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "login_tickets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ticket_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("state_id", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_login_tickets_user_id", "login_tickets", ["user_id"])


def downgrade():
    op.drop_table("login_tickets")
