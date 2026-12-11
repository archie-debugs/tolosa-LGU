"""Documents get "Okay for public": switched off, a document can never be made public."""

from alembic import op
import sqlalchemy as sa


revision = "0044_public_allowed"
down_revision = "0043_login_tickets"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("documents")}
    if "public_allowed" in columns:
        return
    # Every existing document stays okay for public; nothing already public changes.
    op.add_column("documents", sa.Column("public_allowed", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column("documents", "public_allowed")
