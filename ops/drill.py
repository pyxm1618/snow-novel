"""Exercise a synthetic author, pending chunks and revocation through a named restore."""

import asyncio
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg

VAULT = Path(__file__).with_name("vault.py")


def uid():
    return str(uuid4())


def admin():
    password = (Path(os.environ["SNOW_SECRETS"]) / "snow_admin").read_text().strip()
    return psycopg.connect(password=password)


async def seed(client):
    login = await client.post(
        "auth/register", json={"username": uid(), "password": uid()}
    )
    login.raise_for_status()
    created = await client.post("books", json={"title": "合成演练"})
    created.raise_for_status()
    key = created.json()["id"]
    book = "books/" + key
    raw = ("第一章 合成\r\n" + "甲" * 180000 + "\n第二章 校验\n乙").encode()
    for number, content in enumerate((raw, raw, b"invalid-utf8:\xe5")):
        details = {
            "filename": "synthetic.txt",
            "size": len(content),
            "operation_id": uid(),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        started = await client.post(book + "/imports", json=details)
        started.raise_for_status()
        item = started.json()
        path = book + "/imports/" + item["id"]
        size = item["chunk_size"]
        part = await client.put(path + "/chunks/0", content=content[:size])
        part.raise_for_status()
        if content == raw:
            if number == 1:
                continue  # Deliberate interruption after the first chunk of import #2.
            second = await client.put(path + "/chunks/1", content=content[size:])
            second.raise_for_status()
            published = await client.post(
                path + "/publish", json={"catalog_version": 0}
            )
            published.raise_for_status()
            original = path + "/original"
        else:
            invalid = await client.post(path + "/publish", json={"catalog_version": 1})
            assert invalid.status_code == 422
    catalog = (await client.get(book)).json()
    assert len(catalog["chapters"]) == 2
    chapter = book + "/chapters/" + catalog["chapters"][0]["id"]
    edition = (await client.get(chapter)).json()
    paragraph = {"id": edition["paragraphs"][0]["id"], "text": "演练改稿"}
    changed = await client.put(
        chapter,
        json={
            "operation_id": uid(),
            "base_version": 1,
            "title": "改稿",
            "paragraphs": [paragraph],
        },
    )
    changed.raise_for_status()
    restored = await client.post(
        chapter + "/restore",
        json={"base_version": 2, "operation_id": uid(), "version": 1},
    )
    assert restored.json()["version"] == 3
    assert restored.json()["paragraphs"] == edition["paragraphs"]
    revoked = (await client.post("books", json={"title": "合成撤权"})).json()["id"]
    with admin() as conn:
        result = conn.execute(
            "UPDATE book SET revoked=true WHERE id=%s AND owner_id=%s",
            (revoked, login.json()["id"]),
        )
        assert result.rowcount == 1
    assert (await client.get("books/" + revoked)).status_code == 404
    return book, original, raw, chapter, revoked


def run(*params, refuse=False):
    command = [
        sys.executable,
        VAULT,
        "--password-file",
        Path(os.environ["SNOW_SECRETS"]) / "snow_admin",
        *params,
    ]
    result = subprocess.run(command, check=not refuse, capture_output=refuse, text=True)
    if refuse:
        assert result.returncode != 0 and refuse in result.stderr, result.stderr


async def drill(stage):
    from app.db import sessions
    from app.main import app

    assert os.environ["SNOW_TEST_DATABASE"] == "1"
    assert stage.name.startswith("snow-recovery-") or stage.name.startswith(
        "snow-recovery."
    )
    assert Path(os.environ["PRIVATE_STORAGE"]) == stage / "objects"
    with admin() as conn:
        path = conn.execute("SHOW data_directory").fetchone()[0]
        assert Path(path).resolve() == stage / "data"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://localhost/api/",
        headers={"X-Snow-Novel": "1"},
    ) as client:
        book, original, raw, chapter, revoked = await seed(client)
        await sessions().kw["bind"].dispose()
        sessions.cache_clear()
        snapshot = stage / "bundle"
        live = stage / "objects"
        target = stage / "recovered"
        run(
            "backup",
            snapshot,
            "--release",
            "synthetic",
            "--objects",
            live,
            "--socket",
            os.environ["PGHOST"],
            "--wal",
            stage / "wal",
        )
        checksum = hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest()
        params = ["restore", snapshot, target, "--checksum", checksum]
        run(*params)
        run(*params, refuse="Target already exists")
        run(
            "restore",
            snapshot,
            stage / "other",
            "--checksum",
            "0" * 64,
            refuse="Manifest digest mismatch",
        )
        assert not (stage / "other").exists()
        # A partial copy preserves the valid bundle and checks fail-closed handling.
        damaged = stage / "incomplete"
        damaged.mkdir()
        for name in ("manifest.json", "base", "wal"):
            source = snapshot / name
            if source.is_file():
                shutil.copyfile(source, damaged / name)
            else:
                shutil.copytree(source, damaged / name, copy_function=os.link)
        (damaged / "objects").mkdir()
        run(
            "restore",
            damaged,
            stage / "rejected",
            "--checksum",
            checksum,
            refuse="Originals digest mismatch",
        )
        assert not (stage / "rejected").exists()
        # Use the same session to read restored editions through the real application.
        original_socket = os.environ["PGHOST"]
        copy = Path(tempfile.mkdtemp(prefix="snow-read-", dir="/tmp"))
        os.environ["PRIVATE_STORAGE"] = str(target / "objects")
        os.environ["DATABASE_URL"] = os.environ["DATABASE_URL"].replace(
            original_socket, str(copy)
        )
        ctl = ["pg_ctl", "-D", target / "pgdata", "-w"]
        await asyncio.to_thread(
            subprocess.run,
            [
                *ctl,
                "-l",
                stage / "read.log",
                "-o",
                f"--listen_addresses= --unix_socket_directories={copy} --archive_mode=off",
                "start",
            ],
            check=True,
        )
        try:
            assert (await client.get(original)).content == raw
            assert (await client.get(chapter)).json()["version"] == 3
            assert (await client.get(book)).json()["chapters"][1][
                "title"
            ] == "第二章 校验"
            assert (await client.get("books/" + revoked)).status_code == 404
            assert (await client.get(chapter + "?version=2")).json()["paragraphs"][0][
                "text"
            ] == "演练改稿"
            print(
                "Restored original, author history, catalog order and revocation verified"
            )
        finally:
            await sessions().kw["bind"].dispose()
            await asyncio.to_thread(
                subprocess.run, [*ctl, "-m", "fast", "stop"], check=True
            )
            copy.rmdir()


if __name__ == "__main__":
    asyncio.run(drill(Path(sys.argv[1])))
