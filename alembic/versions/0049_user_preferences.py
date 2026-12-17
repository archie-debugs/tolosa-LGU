"""Settings -> Preferences are kept per account."""

from alembic import op
import sqlalchemy as sa


revision = "0049_user_preferences"
down_revision = "0048_password_changed_at"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    if "preferences" in columns:
        return
    op.add_column("users", sa.Column("preferences", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("users", "preferences")
