import os
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient


@pytest.fixture
async def author():
    from app.db import sessions
    from app.main import app

    if os.getenv("SNOW_TEST_DATABASE") != "1":
        pytest.fail("Run only against an isolated database and set SNOW_TEST_DATABASE=1")
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://localhost/api/",
        headers={"X-Snow-Novel": "1"},
    ) as client:
        credentials = {"username": "writer-" + uuid4().hex, "password": uuid4().hex}
        registered = await client.post("auth/register", json=credentials)
        assert registered.status_code == 200, registered.text
        book = await client.post("books", json={"title": "测试书"})
        assert book.status_code == 200, book.text
        yield client, "books/" + book.json()["id"], credentials
    await sessions().kw["bind"].dispose()
    sessions.cache_clear()
