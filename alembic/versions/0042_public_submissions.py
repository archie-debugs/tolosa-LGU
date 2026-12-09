"""Complaints and documents sent in from the public site, each tracked by a secret link."""

from alembic import op
import sqlalchemy as sa


revision = "0042_public_submissions"
down_revision = "0041_main_office"
branch_labels = None
depends_on = None


def upgrade():
    if "public_submissions" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "public_submissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("reference", sa.String(), nullable=True),
        sa.Column("token", sa.String(64), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("contact", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=True),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("original_filename", sa.String(), nullable=True),
        sa.Column("stored_path", sa.String(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("viewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("viewed_by", sa.String(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_by", sa.String(), nullable=True),
        sa.CheckConstraint("kind IN ('Complaint', 'Document')", name="ck_public_submissions_kind"),
    )
    op.create_index("ix_public_submissions_kind", "public_submissions", ["kind"])
    op.create_index("ix_public_submissions_reference", "public_submissions", ["reference"], unique=True)
    op.create_index("ix_public_submissions_token", "public_submissions", ["token"], unique=True)


def downgrade():
    op.drop_table("public_submissions")
