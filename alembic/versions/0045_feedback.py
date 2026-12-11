"""Feedback sent from the staff, SB Member and public apps, for the Super Admin."""

from alembic import op
import sqlalchemy as sa


revision = "0045_feedback"
down_revision = "0044_public_allowed"
branch_labels = None
depends_on = None


def upgrade():
    if "feedback" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "feedback",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("screen", sa.String(), nullable=True),
        sa.Column("username", sa.String(), nullable=True),
        sa.Column("role", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("contact", sa.String(), nullable=True),
        sa.Column("screenshot_path", sa.String(), nullable=True),
        sa.Column("original_filename", sa.String(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("status", sa.String(), nullable=False, server_default="New"),
        sa.Column("handled_by", sa.String(), nullable=True),
        sa.Column("handled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('Bug', 'Suggestion', 'Question')", name="ck_feedback_kind"),
        sa.CheckConstraint("status IN ('New', 'Read', 'Resolved')", name="ck_feedback_status"),
    )
    op.create_index("ix_feedback_username", "feedback", ["username"])
    op.create_index("ix_feedback_status", "feedback", ["status"])


def downgrade():
    op.drop_table("feedback")
