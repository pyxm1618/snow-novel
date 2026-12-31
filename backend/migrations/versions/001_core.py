"""Immutable manuscript editions, account scope and transactionally dispatched jobs."""

from importlib.resources import files
from pathlib import Path

from alembic import op

revision = "001_core"
down_revision = None

APPEND_ONLY = {"edition", "receipt", "material"}
SCOPE = (
    "owner_id = nullif(current_setting('snow.owner',true),'')::uuid AND "
    "book_id = nullif(current_setting('snow.book',true),'')::uuid"
)


def protect(table, predicate, grants):
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant ON {table} TO snow_app USING ({predicate}) WITH CHECK ({predicate})"
    )
    op.execute(f"GRANT {grants} ON {table} TO snow_app")


def upgrade():
    connection = op.get_bind()
    # Keep the queue schema coupled to the reviewed dependency in uv.lock.
    queue = files("procrastinate.sql").joinpath("schema.sql").read_text()
    connection.exec_driver_sql(queue, execution_options={"no_parameters": True})
    for name in ("workers", "jobs", "periodic_defers", "events"):
        op.execute(f"GRANT SELECT,INSERT,UPDATE,DELETE ON procrastinate_{name} TO snow_queue")
    op.execute("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO snow_queue")
    ddl = Path(__file__).with_name("001_core.sql").read_text()
    connection.exec_driver_sql(ddl, execution_options={"no_parameters": True})
    op.execute("GRANT SELECT,INSERT ON account TO snow_app")
    op.execute("GRANT SELECT,INSERT,DELETE ON login TO snow_app")
    protect(
        "book",
        """
        owner_id = nullif(current_setting('snow.owner',true),'')::uuid AND NOT revoked AND
        (current_setting('snow.book',true) = '' OR id = nullif(current_setting('snow.book',true),'')::uuid)
    """,
        "SELECT,INSERT,UPDATE",
    )
    for table in ("job", "head", "volume", "edition", "receipt", "material", "upload", "staged"):
        permissions = "SELECT,INSERT" if table in APPEND_ONLY else "SELECT,INSERT,UPDATE"
        protect(table, SCOPE, permissions)
    # Queue operators may resolve only the outbox, never manuscript tables.
    op.execute("CREATE POLICY dispatcher ON job TO snow_queue USING (true) WITH CHECK (true)")
    op.execute("GRANT SELECT,UPDATE ON job TO snow_queue")


def downgrade():
    raise RuntimeError(
        "Restore a matching pre-migration backup. This migration never drops manuscripts."
    )
