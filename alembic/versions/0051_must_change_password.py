"""A new Administrator changes the temporary password the System Owner gave them at first sign-in (#211)."""

from alembic import op
import sqlalchemy as sa


revision = "0051_must_change_password"
down_revision = "0050_rename_super_administrator"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    if "must_change_password" in columns:
        return
    op.add_column("users", sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("users", "must_change_password")
