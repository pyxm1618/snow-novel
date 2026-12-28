"""Keep immutable chapter indexes, source anchors and author corrections per book."""

from alembic import op

revision = "003_memory"
down_revision = "002_editorial"


def upgrade():
    op.execute("""
        CREATE TABLE memory_batch (
            owner_id uuid NOT NULL, book_id uuid NOT NULL, chapter_id uuid NOT NULL,
            version int NOT NULL, source varchar(12) NOT NULL, run_id uuid NOT NULL,
            coverage jsonb NOT NULL, created_at timestamptz NOT NULL,
            PRIMARY KEY (owner_id, book_id, chapter_id, version, source),
            FOREIGN KEY (owner_id, book_id) REFERENCES book(owner_id, id),
            FOREIGN KEY (owner_id, book_id, chapter_id) REFERENCES head(owner_id, book_id, id),
            FOREIGN KEY (chapter_id, version) REFERENCES edition(chapter_id, version)
        )
    """)
    op.execute("""
        CREATE TABLE memory_observation (
            owner_id uuid NOT NULL, book_id uuid NOT NULL, id uuid PRIMARY KEY,
            chapter_id uuid NOT NULL, version int NOT NULL, source varchar(12) NOT NULL,
            position int NOT NULL, kind varchar(32) NOT NULL, name varchar(256) NOT NULL,
            subject varchar(256) NOT NULL, target varchar(256) NOT NULL,
            story_order int, detail jsonb NOT NULL,
            FOREIGN KEY (owner_id, book_id) REFERENCES book(owner_id, id),
            FOREIGN KEY (owner_id, book_id, chapter_id, version, source)
                REFERENCES memory_batch(owner_id, book_id, chapter_id, version, source)
        )
    """)
    op.execute("""
        CREATE TABLE memory_entry (
            owner_id uuid NOT NULL, book_id uuid NOT NULL, id uuid PRIMARY KEY,
            scope_id uuid NOT NULL, revision int NOT NULL, memory_version int NOT NULL,
            kind varchar(32) NOT NULL, payload jsonb NOT NULL, created_at timestamptz NOT NULL,
            FOREIGN KEY (owner_id, book_id) REFERENCES book(owner_id, id)
        )
    """)
    op.execute("CREATE INDEX memory_name ON memory_observation(owner_id, book_id, name)")
    op.execute("""
        CREATE INDEX memory_subject ON memory_observation
        (owner_id, book_id, subject, name, story_order)
    """)
    op.execute(
        "CREATE INDEX memory_object ON memory_observation(owner_id, book_id, target, subject)"
    )
    op.execute("""
        CREATE INDEX memory_scene ON memory_observation
        (owner_id, book_id, chapter_id, version, position)
    """)
    op.execute(
        "CREATE INDEX memory_changes ON memory_entry(owner_id, book_id, kind, memory_version)"
    )
    op.execute("""
        CREATE UNIQUE INDEX memory_request ON memory_entry(owner_id, book_id, scope_id, kind)
    """)
    for table in ("memory_batch", "memory_observation", "memory_entry"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant ON {table} TO snow_app USING (
                owner_id = nullif(current_setting('snow.owner',true),'')::uuid AND
                book_id = nullif(current_setting('snow.book',true),'')::uuid
            )
        """)
        op.execute(f"GRANT SELECT, INSERT ON {table} TO snow_app")


def downgrade():
    raise RuntimeError("Restore a matching backup to retain author corrections and evidence")
