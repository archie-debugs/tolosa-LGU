"""Super Administrator is now called Administrator (#207): rename the stored role values."""

from alembic import op
import sqlalchemy as sa


revision = "0050_rename_super_administrator"
down_revision = "0049_user_preferences"
branch_labels = None
depends_on = None

# (table, column) holding a role name.
ROLE_COLUMNS = [("users", "role"), ("registration_requests", "assigned_role"), ("feedback", "role"), ("roles", "name")]


def _rename(old, new):
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    for table, column in ROLE_COLUMNS:
        if table not in tables:
            continue
        if table == "roles":  # names are unique: drop the old row if the new name is already there
            bind.execute(sa.text("DELETE FROM roles WHERE name = :old AND EXISTS (SELECT 1 FROM roles r WHERE r.name = :new)"),
                         {"new": new, "old": old})
        bind.execute(sa.text(f"UPDATE {table} SET {column} = :new WHERE {column} = :old"), {"new": new, "old": old})


def upgrade():
    _rename("Super Administrator", "Administrator")


def downgrade():
    _rename("Administrator", "Super Administrator")
