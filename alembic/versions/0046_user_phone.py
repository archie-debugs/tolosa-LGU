"""Accounts get an optional phone number, which the user sets in Edit profile."""

from alembic import op
import sqlalchemy as sa


revision = "0046_user_phone"
down_revision = "0045_feedback"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    if "phone" in columns:
        return
    op.add_column("users", sa.Column("phone", sa.String(30), nullable=True))


def downgrade():
    op.drop_column("users", "phone")
