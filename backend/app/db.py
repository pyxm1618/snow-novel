import os
from collections.abc import AsyncIterator
from functools import lru_cache
from uuid import UUID

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@lru_cache
def sessions():
    url = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+asyncpg")
    engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
    return async_sessionmaker(engine, expire_on_commit=False)


async def transaction() -> AsyncIterator[AsyncSession]:
    async with sessions().begin() as db:
        yield db


# Finish the commit before serializing a successful HTTP response to the network.
Session = Depends(transaction, scope="function")


async def bind_scope(db: AsyncSession, owner_id: UUID, book_id: UUID | None = None):
    await db.execute(
        text("SELECT set_config('snow.owner',:owner,true), set_config('snow.book',:book,true)"),
        {"owner": str(owner_id), "book": str(book_id or "")},
    )
