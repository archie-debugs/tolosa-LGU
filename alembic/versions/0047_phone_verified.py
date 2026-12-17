"""A Super Administrator can mark a user's phone number verified after calling or texting it."""

from alembic import op
import sqlalchemy as sa


revision = "0047_phone_verified"
down_revision = "0046_user_phone"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    if "phone_verified_at" in columns:
        return
    op.add_column("users", sa.Column("phone_verified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("users", "phone_verified_at")
