from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db import bind_scope, sessions
from app.memory.models import Batch, Entry, Observation


async def test_policies_and_cross_book_reference(author):
    client, path, _ = author
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = UUID(path.split("/")[-1])
    other = UUID((await client.post("books", json={"title": "另一部"})).json()["id"])
    body = {"title": "序", "operation_id": str(uuid4()), "catalog_version": 0}
    chapter_id = UUID((await client.post(path + "/chapters", json=body)).json()["id"])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book)
        db.add(
            Entry(
                owner_id=owner,
                book_id=book,
                kind="consent",
                scope_id=uuid4(),
                revision=1,
                memory_version=1,
                payload={"enabled": True},
            )
        )
        await db.flush()
        for model in (Batch, Entry, Observation):
            policies = await db.execute(
                text(
                    "SELECT relrowsecurity,relforcerowsecurity,has_table_privilege(oid,'UPDATE'),"
                    "has_table_privilege(oid,'DELETE') FROM pg_class WHERE relname=:name"
                ),
                {"name": model.__tablename__},
            )
            assert policies.one() == (True, True, False, False)
        await bind_scope(db, owner, other)
        assert not (await db.scalars(select(Entry))).all()
        await bind_scope(db, uuid4(), book)
        assert not (await db.scalars(select(Entry))).all()
    for scope, target, code in [(other, book, "42501"), (other, other, "23503")]:
        with pytest.raises(DBAPIError) as error:
            async with sessions().begin() as db:
                await bind_scope(db, owner, scope)
                db.add(
                    Batch(
                        owner_id=owner,
                        book_id=target,
                        chapter_id=chapter_id,
                        version=1,
                        source="local",
                        run_id=uuid4(),
                    )
                )
        assert error.value.orig.sqlstate == code
