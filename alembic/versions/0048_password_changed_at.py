"""Settings → Security shows when the password was last changed."""

from alembic import op
import sqlalchemy as sa


revision = "0048_password_changed_at"
down_revision = "0047_phone_verified"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    if "password_changed_at" in columns:
        return
    op.add_column("users", sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("users", "password_changed_at")
