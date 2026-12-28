"""Persistent identities and versioned records. Manuscript content lives only in editions."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Column, DateTime, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


def now() -> datetime:
    return datetime.now(UTC)


def timestamp():
    return Field(default_factory=now, sa_column=Column(DateTime(timezone=True), nullable=False))


def json_field(factory=dict):
    return Field(default_factory=factory, sa_column=Column(JSONB, nullable=False))


def book_fk():
    return ForeignKeyConstraint(["owner_id", "book_id"], ["book.owner_id", "book.id"])


class Account(SQLModel, table=True):
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    username: str = Field(unique=True)
    password_hash: str


class Login(SQLModel, table=True):
    digest: str = Field(primary_key=True)
    owner_id: UUID = Field(foreign_key="account.id", index=True)
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))


class Book(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("owner_id", "id"),)
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    owner_id: UUID = Field(foreign_key="account.id")
    title: str
    revision: int = 0
    catalog_version: int = 0
    profile_version: int = 0
    memory_version: int = 0
    profile: dict = json_field()
    revoked: bool = False
    created_at: datetime = timestamp()


class Scoped(SQLModel):
    owner_id: UUID
    book_id: UUID


class Volume(Scoped, table=True):
    __table_args__ = (book_fk(), UniqueConstraint("owner_id", "book_id", "id"))
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    title: str
    position: int


class Head(Scoped, table=True):
    __table_args__ = (
        book_fk(),
        UniqueConstraint("owner_id", "book_id", "id"),
        ForeignKeyConstraint(
            ["owner_id", "book_id", "volume_id"], ["volume.owner_id", "volume.book_id", "volume.id"]
        ),
        Index("head_order", "owner_id", "book_id", "position"),
    )
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    volume_id: UUID | None = None
    position: int
    title: str
    version: int = 1


class Edition(Scoped, table=True):
    __table_args__ = (
        book_fk(),
        ForeignKeyConstraint(
            ["owner_id", "book_id", "chapter_id"], ["head.owner_id", "head.book_id", "head.id"]
        ),
    )
    chapter_id: UUID = Field(primary_key=True)
    version: int = Field(primary_key=True)
    revision: int
    title: str
    paragraphs: list = json_field(list)
    lineage: list = json_field(list)
    restored_from: int | None = None
    created_at: datetime = timestamp()


class Material(Scoped, table=True):
    __table_args__ = (book_fk(),)
    book_id: UUID = Field(primary_key=True)
    version: int = Field(primary_key=True)
    profile: dict = json_field()
    created_at: datetime = timestamp()


class Receipt(Scoped, table=True):
    __table_args__ = (book_fk(),)
    book_id: UUID = Field(primary_key=True)
    operation_id: UUID = Field(primary_key=True)
    fingerprint: str
    response: dict = json_field()
    created_at: datetime = timestamp()


class Upload(Scoped, table=True):
    __table_args__ = (book_fk(), UniqueConstraint("owner_id", "book_id", "id"))
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    filename: str
    size: int
    sha256: str
    encoding: str
    status: str = "uploading"
    chunk_size: int = 512 * 1024
    received: list = json_field(list)
    warnings: list = json_field(list)
    chapter_count: int = 0
    parser_version: int = 2
    created_at: datetime = timestamp()


class Staged(Scoped, table=True):
    __table_args__ = (
        book_fk(),
        ForeignKeyConstraint(
            ["owner_id", "book_id", "upload_id"], ["upload.owner_id", "upload.book_id", "upload.id"]
        ),
    )
    upload_id: UUID = Field(primary_key=True)
    position: int = Field(primary_key=True)
    parser_version: int
    start_byte: int
    end_byte: int
    digest: str
    parts: dict = json_field()
    chapter_id: UUID | None = None
    volume_id: UUID | None = None
    title: str
    paragraphs: list = json_field(list)
