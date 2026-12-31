"""Append-only review history, including reading receipts and author decisions."""

from alembic import op

revision = "002_editorial"
down_revision = "001_core"


def upgrade():
    op.execute("""
        CREATE TABLE editorial_artifact (
            owner_id uuid NOT NULL,
            book_id uuid NOT NULL,
            scope_id uuid NOT NULL,
            kind varchar(32) NOT NULL,
            key varchar(128) NOT NULL,
            rev int NOT NULL,
            payload jsonb NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id, book_id, scope_id, kind, key, rev),
            FOREIGN KEY (owner_id, book_id) REFERENCES book (owner_id, id)
        )
    """)
    op.execute(
        "CREATE INDEX editorial_by_kind ON editorial_artifact(owner_id,book_id,kind,created_at)"
    )
    op.execute("ALTER TABLE editorial_artifact ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE editorial_artifact FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant ON editorial_artifact TO snow_app USING (
            owner_id = nullif(current_setting('snow.owner',true),'')::uuid AND
            book_id = nullif(current_setting('snow.book',true),'')::uuid
        )
    """)
    op.execute("GRANT SELECT,INSERT ON editorial_artifact TO snow_app")


def downgrade():
    raise RuntimeError("Restore a matching pre-migration backup to preserve review history")
