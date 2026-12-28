"""One append-only history. Every key lives inside the owner and book boundary."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Column, DateTime, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models import book_fk


class Artifact(SQLModel, table=True):
    __tablename__ = "editorial_artifact"
    __table_args__ = (
        book_fk(),
        Index("editorial_by_kind", "owner_id", "book_id", "kind", "created_at"),
    )
    owner_id: UUID = Field(primary_key=True)
    book_id: UUID = Field(primary_key=True)
    scope_id: UUID = Field(primary_key=True)
    kind: str = Field(max_length=32, primary_key=True)
    key: str = Field(max_length=128, primary_key=True)
    rev: int = Field(primary_key=True)
    payload: dict = Field(sa_column=Column(JSONB, nullable=False))
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
