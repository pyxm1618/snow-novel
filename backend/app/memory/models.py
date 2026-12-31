"""Immutable chapter coverage, sourced observations and author operations."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import ForeignKeyConstraint, Index
from sqlmodel import Field

from app.models import Scoped, book_fk, json_field, timestamp


class Batch(Scoped, table=True):
    __tablename__ = "memory_batch"
    __table_args__ = (
        book_fk(),
        ForeignKeyConstraint(
            ["owner_id", "book_id", "chapter_id"],
            ["head.owner_id", "head.book_id", "head.id"],
        ),
        ForeignKeyConstraint(["chapter_id", "version"], ["edition.chapter_id", "edition.version"]),
    )
    owner_id: UUID = Field(primary_key=True)
    book_id: UUID = Field(primary_key=True)
    chapter_id: UUID = Field(primary_key=True)
    version: int = Field(primary_key=True)
    source: str = Field(primary_key=True, max_length=12)
    run_id: UUID
    coverage: dict = json_field()
    created_at: datetime = timestamp()


class Observation(Scoped, table=True):
    __tablename__ = "memory_observation"
    __table_args__ = (
        book_fk(),
        ForeignKeyConstraint(
            ["owner_id", "book_id", "chapter_id", "version", "source"],
            [
                "memory_batch.owner_id",
                "memory_batch.book_id",
                "memory_batch.chapter_id",
                "memory_batch.version",
                "memory_batch.source",
            ],
        ),
        Index("memory_name", "owner_id", "book_id", "name"),
        Index("memory_subject", "owner_id", "book_id", "subject", "name", "story_order"),
        Index("memory_object", "owner_id", "book_id", "target", "subject"),
        Index("memory_scene", "owner_id", "book_id", "chapter_id", "version", "position"),
    )
    id: UUID = Field(primary_key=True)
    chapter_id: UUID
    version: int
    source: str = Field(max_length=12)
    position: int
    kind: str = Field(max_length=32)
    name: str = Field(max_length=256)
    subject: str = Field(max_length=256)
    target: str = Field(max_length=256)
    story_order: int | None = None
    detail: dict = json_field()


class Entry(Scoped, table=True):
    __tablename__ = "memory_entry"
    __table_args__ = (
        book_fk(),
        Index("memory_changes", "owner_id", "book_id", "kind", "memory_version"),
        Index("memory_request", "owner_id", "book_id", "scope_id", "kind", unique=True),
    )
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    scope_id: UUID
    revision: int
    memory_version: int
    kind: str = Field(max_length=32)
    payload: dict = json_field()
    created_at: datetime = timestamp()
