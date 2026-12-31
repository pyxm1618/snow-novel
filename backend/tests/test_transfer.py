import hashlib
import io
import json
from uuid import uuid4
from zipfile import ZipFile


async def start(client, book, raw):
    body = {
        "operation_id": str(uuid4()),
        "filename": "书稿.txt",
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    result = await client.post(book + "/imports", json=body)
    assert result.status_code == 200, result.text
    return book + "/imports/" + result.json()["id"], result.json()["chunk_size"]


async def test_txt_import_resume_verification_and_export(author):
    client, book, _ = author
    text = "\ufeff第一卷 云\r\n\r\n第一回 旧题\n\r\n第九章，我借了邻桌的书才读完。\r\n第1章 旧题\r云\n第三章 海\n  𠮷☀️  "
    raw = text.encode()
    upload, _ = await start(client, book, raw)
    assert (await client.post(upload + "/publish", json={"catalog_version": 0})).status_code == 409
    assert (await client.put(upload + "/chunks/0", content=raw)).json()["received"] == [0]
    assert (await client.put(upload + "/chunks/0", content=raw)).status_code == 200
    assert (await client.put(upload + "/chunks/0", content=b"_" + raw[1:])).status_code == 409
    result = await client.post(upload + "/publish", json={"catalog_version": 0})
    assert result.status_code == 200, result.text
    assert result.json()["chapter_count"] == 3
    assert len(result.json()["warnings"]) == 2
    assert (
        await client.post(upload + "/publish", json={"catalog_version": 0})
    ).json() == result.json()
    assert (await client.get(upload + "/original")).content == raw
    catalog = (await client.get(book)).json()
    assert [c["title"] for c in catalog["chapters"]] == ["第一回 旧题", "第1章 旧题", "第三章 海"]
    assert all(c["volume_id"] == catalog["volumes"][0]["id"] for c in catalog["chapters"])
    path = book + "/chapters/" + catalog["chapters"][0]["id"]
    first = (await client.get(path)).json()
    assert [p["text"] for p in first["paragraphs"]] == ["", "第九章，我借了邻桌的书才读完。"]
    plain = (await client.get(book + "/export")).content
    assert plain == raw
    zipped = (await client.get(book + "/export?format=zip")).content
    with ZipFile(io.BytesIO(zipped)) as source:
        assert source.read("manuscript.txt") == plain
        assert json.loads(source.read("snapshot.json"))["chapters"][0] == first
    other = (await client.post("books", json={"title": "旁册"})).json()["id"]
    assert (await client.get(upload.replace(catalog["id"], other) + "/original")).status_code == 404


async def test_broken_utf8_and_modified_file_do_not_publish(author):
    client, book, _ = author
    for actual in [b"abc\xe5", b"abcd"]:
        upload, _ = await start(client, book, b"abc\xe5")
        assert (await client.put(upload + "/chunks/0", content=actual)).status_code == 200
        result = await client.post(upload + "/publish", json={"catalog_version": 0})
        assert result.status_code == 422
        assert (await client.get(upload)).json()["status"] == "failed"
        assert (await client.get(book)).json()["chapters"] == []


async def test_1001_chapters_multi_chunk_out_of_order(author):
    client, book, _ = author
    raw = "".join(f"第{i}章 桥\n" + "甲" * 180 + "\n" for i in range(1, 1002)).encode()
    upload, size = await start(client, book, raw)
    assert (await client.put(upload + "/chunks/1", content=raw[size:])).json()["received"] == [1]
    assert (await client.put(upload + "/chunks/0", content=raw[:size])).json()["received"] == [0, 1]
    result = await client.post(upload + "/publish", json={"catalog_version": 0})
    assert result.status_code == 200, result.text
    assert result.json()["chapter_count"] == 1001
    catalog = (await client.get(book)).json()
    assert [c["title"] for c in catalog["chapters"]] == [f"第{i}章 桥" for i in range(1, 1002)]
    assert (await client.get(upload + "/original")).content == raw


async def test_twenty_thousand_codepoints_keep_text_during_daily_update(author):
    client, book, _ = author
    body = "星𠮷🙃\u0301" * 5000
    assert len(body) == 20_000
    raw = ("第一章初见\r\n" + body).encode()
    upload, _ = await start(client, book, raw)
    assert (await client.put(upload + "/chunks/0", content=raw)).status_code == 200
    assert (await client.post(upload + "/publish", json={"catalog_version": 0})).status_code == 200
    first = (await client.get(book)).json()["chapters"][0]
    assert first["title"] == "第一章初见"
    appended = await client.post(
        book + "/chapters",
        json={"operation_id": str(uuid4()), "catalog_version": 1, "title": "第二章"},
    )
    assert appended.status_code == 200
    chapter = (await client.get(book + "/chapters/" + first["id"])).json()
    assert chapter["paragraphs"][0]["text"] == body
    assert (await client.get(upload + "/original")).content == raw
    assert body + "\n第二章" in (await client.get(book + "/export")).content.decode()


async def test_publication_is_atomic_and_can_resume_after_first_batch(author, monkeypatch):
    import asyncio
    from uuid import UUID

    from sqlalchemy import select
    from sqlalchemy.exc import SQLAlchemyError

    from app import transfer
    from app.db import bind_scope, sessions
    from app.models import Staged

    client, book, _ = author
    raw = "".join(f"第{number}回 夜航\n风\r\n" for number in range(1, 103)).encode()
    upload, _ = await start(client, book, raw)
    assert (await client.put(upload + "/chunks/0", content=raw)).status_code == 200
    owner = UUID((await client.get("auth/me")).json()["id"])
    original = transfer.stage_batch

    async def fail_after_first(request, item, rows, source):
        if rows[0].position >= 100:
            raise SQLAlchemyError("interrupted")
        await original(request, item, rows, source)

    async def ranges():
        async with sessions().begin() as db:
            await bind_scope(db, owner, UUID(book.split("/")[-1]))
            return (
                await db.execute(
                    select(Staged.start_byte, Staged.end_byte, Staged.digest).order_by(
                        Staged.position
                    )
                )
            ).all()

    with monkeypatch.context() as patch:
        patch.setattr(transfer, "stage_batch", fail_after_first)
        assert (
            await client.post(upload + "/publish", json={"catalog_version": 0})
        ).status_code == 503
    assert (await client.get(book)).json()["chapters"] == []
    assert len(await ranges()) == 100
    responses = await asyncio.gather(
        *(client.post(upload + "/publish", json={"catalog_version": 0}) for _ in range(2))
    )
    assert [r.status_code for r in responses] == [200, 200]
    assert responses[0].json() == responses[1].json()
    assert len((await client.get(book + "/jobs")).json()) == 1
    cursor = 0
    for start_byte, end_byte, digest in await ranges():
        assert start_byte == cursor
        assert digest == hashlib.sha256(raw[start_byte:end_byte]).hexdigest()
        cursor = end_byte
    assert cursor == len(raw)


async def test_concurrent_writing_wins_over_unpublished_import(author, monkeypatch):
    from app import transfer

    client, book, _ = author
    raw = "第一回 逆风\n甲\r\n".encode("gb18030")
    body = {
        "operation_id": str(uuid4()),
        "filename": "旧稿.txt",
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "encoding": "gb18030",
    }
    upload = book + "/imports/" + (await client.post(book + "/imports", json=body)).json()["id"]
    assert (await client.put(upload + "/chunks/0", content=raw)).status_code == 200
    original = transfer.stage

    async def save_then_publish(request, item):
        staged = await original(request, item)
        response = await client.post(
            book + "/chapters",
            json={"operation_id": str(uuid4()), "title": "先写的稿件", "catalog_version": 0},
        )
        assert response.status_code == 200
        return staged

    monkeypatch.setattr(transfer, "stage", save_then_publish)
    assert (await client.post(upload + "/publish", json={"catalog_version": 0})).status_code == 409
    assert [c["title"] for c in (await client.get(book)).json()["chapters"]] == ["先写的稿件"]
    assert (await client.get(upload + "/original")).content == raw


async def test_twenty_imports_release_connections_before_staging(author, monkeypatch):
    import asyncio

    from app import transfer
    from app.db import sessions

    client, active, _ = author
    raw = "".join(f"第{i}章 航迹\n" + "海" * 256 + "\n" for i in range(1, 121)).encode()
    uploads = []
    for _ in range(20):
        book = "books/" + (await client.post("books", json={"title": "航迹"})).json()["id"]
        upload, _ = await start(client, book, raw)
        assert (await client.put(upload + "/chunks/0", content=raw)).status_code == 200
        uploads.append(upload)
    arrived = asyncio.Barrier(21)
    release = asyncio.Event()
    stage = transfer.stage

    async def hold_parser(request, source):
        await arrived.wait()
        await release.wait()
        return await stage(request, source)

    monkeypatch.setattr(transfer, "stage", hold_parser)
    async with asyncio.timeout(15), asyncio.TaskGroup() as group:
        tasks = [
            group.create_task(client.post(path + "/publish", json={"catalog_version": 0}))
            for path in uploads
        ]
        await arrived.wait()
        assert sessions().kw["bind"].pool.checkedout() == 0
        result = await client.post(
            active + "/chapters",
            json={"operation_id": str(uuid4()), "title": "日更", "catalog_version": 0},
        )
        assert result.status_code == 200
        release.set()
    assert all(
        job.result().status_code == 200 and job.result().json()["chapter_count"] == 120
        for job in tasks
    )


async def test_logout_between_staging_and_publication_denies_commit(author, monkeypatch):
    from app import transfer

    client, book, credentials = author
    raw = "第一回 云\n甲".encode()
    upload, _ = await start(client, book, raw)
    assert (await client.put(upload + "/chunks/0", content=raw)).status_code == 200
    stage = transfer.stage

    async def revoke(request, source):
        staged = await stage(request, source)
        assert (await client.post("auth/logout")).status_code == 200
        return staged

    with monkeypatch.context() as patch:
        patch.setattr(transfer, "stage", revoke)
        assert (
            await client.post(upload + "/publish", json={"catalog_version": 0})
        ).status_code == 401
    assert (await client.post("auth/login", json=credentials)).status_code == 200
    assert (await client.get(book)).json()["chapters"] == []
    assert (await client.get(book + "/jobs")).json() == []
    assert (await client.post(upload + "/publish", json={"catalog_version": 0})).status_code == 200


async def publish_text(client, book, text):
    raw = text.encode()
    upload, size = await start(client, book, raw)
    for offset in range(0, len(raw), size):
        assert (
            await client.put(
                upload + f"/chunks/{offset // size}", content=raw[offset : offset + size]
            )
        ).status_code == 200
    response = await client.post(upload + "/publish", json={"catalog_version": 0})
    assert response.status_code == 200, response.text
    return upload, (await client.get(book)).json()


async def assert_exports(client, book, expected):
    plain = (await client.get(book + "/export")).content
    assert plain == expected.encode()
    with ZipFile(io.BytesIO((await client.get(book + "/export?format=zip")).content)) as source:
        assert source.read("manuscript.txt") == plain
        return json.loads(source.read("snapshot.json"))


async def test_mixed_ordinals_and_compact_references_with_punctuation(author):
    client, book, _ = author
    text = (
        "第一章 起\n第七章请留到冬天再读！\n第二章怎能读懂？\n"
        "\n第二章谁在楼下？\n云\n第三回 等等！\n夜\n第一百零2章 末卷\n风"
    )
    _, view = await publish_text(client, book, text)
    assert [c["title"] for c in view["chapters"]] == [
        "第一章 起",
        "第二章谁在楼下？",
        "第三回 等等！",
        "第一百零2章 末卷",
    ]
    assert any("混用" in w and "102" in w for w in view["imports"][0]["warnings"])
    snapshot = await assert_exports(client, book, text)
    assert [p["text"] for p in snapshot["chapters"][0]["paragraphs"]] == [
        "第七章请留到冬天再读！",
        "第二章怎能读懂？",
        "",
    ]


async def test_period_ending_headings_keep_chapter_order_original_and_edits(author):
    client, book, _ = author
    text = (
        "\ufeff第一章 秋\r\n山间渐暗。\r\n\n第二章 归航。\r帆影渐远。\r\n"
        "　\r第三回：又一夜。\n没能道别。\r\n\r\n第４章　后会有期。\n潮水退了。"
    )
    upload, view = await publish_text(client, book, text)
    titles = ["第一章 秋", "第二章 归航。", "第三回：又一夜。", "第４章　后会有期。"]
    assert not view["imports"][0]["warnings"]
    assert [c["title"] for c in view["chapters"]] == titles
    snapshot = await assert_exports(client, book, text)
    assert [[p["text"] for p in c["paragraphs"]] for c in snapshot["chapters"]] == [
        ["山间渐暗。", ""],
        ["帆影渐远。", "　"],
        ["没能道别。", ""],
        ["潮水退了。"],
    ]
    last = snapshot["chapters"][-1]
    path = book + "/chapters/" + last["id"]
    saved = await client.put(
        path,
        json={
            "operation_id": str(uuid4()),
            "base_version": 1,
            "title": last["title"],
            "paragraphs": [{**last["paragraphs"][0], "text": "船来了。"}],
        },
    )
    assert saved.json()["version"] == 2
    await assert_exports(client, book, text.replace("潮水退了。", "船来了。"))
    restored = await client.post(
        path + "/restore", json={"operation_id": str(uuid4()), "base_version": 2, "version": 1}
    )
    assert restored.json()["version"] == 3
    await assert_exports(client, book, text)
    assert (await client.get(upload + "/original")).content == text.encode()


async def test_numbering_exceptions_do_not_swallow_standalone_headings(author):
    client, book, _ = author
    text = (
        "\ufeff第一卷 海风。\r\n第一回：夜航。\r天将破晓。\n\n第三章 靠岸。\n人群散去。\n"
        "\n第３章：靠岸。\r\n船空了。\r\n\r\n第二回·抵达。\n夜深。\n"
        "第一百零2章——新岁。\n雨停。\n第二卷 空卷\n第三卷 新地\n"
        "第一章 回家。\n灯火。\n\n第二章：回家。\n潮声。\n第四卷 待续"
    )
    upload, view = await publish_text(client, book, text)
    expected = [
        "第一回：夜航。",
        "第三章 靠岸。",
        "第３章：靠岸。",
        "第二回·抵达。",
        "第一百零2章——新岁。",
        "第一章 回家。",
        "第二章：回家。",
    ]
    assert [c["title"] for c in view["chapters"]] == expected
    assert [v["title"] for v in view["volumes"]] == [
        "第一卷 海风。",
        "第二卷 空卷",
        "第三卷 新地",
        "第四卷 待续",
    ]
    assert [c["volume_id"] for c in view["chapters"]] == (
        [view["volumes"][0]["id"]] * 5 + [view["volumes"][2]["id"]] * 2
    )
    info = view["imports"][0]
    assert info["parser_version"] == 12 and info["chapter_count"] == 7
    warnings = info["warnings"]
    assert len(warnings) == 5
    assert sum("缺章" in w for w in warnings) == sum("重号" in w for w in warnings) == 2
    assert any("混用" in w and "102" in w for w in warnings)
    for title in expected[1:5]:
        byte = text.encode().index(title.encode())
        assert any(f"字节 {byte} 处" in warning for warning in warnings)
    replay = await client.post(upload + "/publish", json={"catalog_version": 0})
    assert replay.json() == info
    snapshot = await assert_exports(client, book, text)
    assert [c["title"] for c in snapshot["chapters"]] == expected
    assert (await client.get(upload + "/original")).content == text.encode()


async def test_first_title_and_uncertain_boundaries_keep_prose_and_source_locations(author):
    client, book, _ = author
    prose = [
        "第七章，读过几遍了？",
        "第八章，请慢点读！",
        "第二章怎么读懂？",
        "第三章等到夜里再读！",
        "我在纸页上写了第二章：离别。",
    ]
    uncertain = ["第二章 雪停。", "第三章：过河，天晴。"]
    lines = ["第一章 启程。", *prose, uncertain[0], "黎明。", "", uncertain[1], "日落。"]
    text = "\r\n".join(lines)
    upload, view = await publish_text(client, book, text)
    assert [c["title"] for c in view["chapters"]] == [lines[0]]
    warnings = view["imports"][0]["warnings"]
    assert len(warnings) == len(uncertain)
    for title, issue, reason in zip(uncertain, warnings, ["空行", "标点"], strict=True):
        assert f"字节 {text.encode().index(title.encode())} 处疑似章标题" in issue
        assert reason in issue and "正文" in issue
    snapshot = await assert_exports(client, book, text)
    assert [p["text"] for p in snapshot["chapters"][0]["paragraphs"]] == lines[1:]
    assert (await client.get(upload + "/original")).content == text.encode()


def test_period_boundaries_preserve_old_stage_versions_and_byte_intervals():
    from app.models import Upload
    from app.parser import parse, verify_section

    raw = "第一卷 山\n\n第一章：黎明。\n光。\n\n第二章：黎明。\n云。".encode()
    for version, titles in [
        (2, ["卷首正文"]),
        (3, ["卷首正文"]),
        (4, ["第一章：黎明。", "第二章：黎明。"]),
    ]:
        upload = Upload(
            owner_id=uuid4(),
            book_id=uuid4(),
            filename="旧页.txt",
            size=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
            parser_version=version,
            encoding="utf-8",
        )
        warnings = []
        rows = list(parse(raw, upload, warnings))
        assert [r.title for r in rows if r.chapter_id] == titles
        assert [r.model_dump() for r in rows] == [r.model_dump() for r in parse(raw, upload, [])]
        if version < 4:
            assert len(warnings) == 2 and all("旧版" in w for w in warnings)
            assert all(set(r.parts) == {"body_start", "endings", "kind"} for r in rows)
        else:
            assert not warnings
        cursor = 0
        for row in rows:
            assert row.start_byte == cursor and row.parser_version == version
            verify_section(raw, row, upload.encoding)
            cursor = row.end_byte
        assert cursor == len(raw)


async def test_resume_after_parser_upgrade_keeps_the_first_hundred_staged_ranges(
    author, monkeypatch
):
    from sqlalchemy.exc import SQLAlchemyError

    from app import transfer

    client, book, _ = author
    text = "第一章 夜\n云。\n\n第二章 林间。\n雨。\n\n第四章：晴日。\n雾。\n"
    text += "".join(f"第{i}回 雪\n风。\n" for i in range(3, 104))
    raw = text.encode()
    original = transfer.stage_batch
    staged = []

    async def interrupt(request, item, rows, source):
        await original(request, item, rows, source)
        staged.extend((r.parser_version, r.start_byte, r.end_byte, r.digest) for r in rows)
        raise SQLAlchemyError("test restart after staging")

    with monkeypatch.context() as patch:
        patch.setattr(transfer, "PARSER_VERSION", 3)
        patch.setattr(transfer, "stage_batch", interrupt)
        upload, _ = await start(client, book, raw)
        assert (await client.put(upload + "/chunks/0", content=raw)).status_code == 200
        failed = await client.post(upload + "/publish", json={"catalog_version": 0})
        assert failed.status_code == 503
    assert len(staged) == 100 and transfer.PARSER_VERSION == 12
    for version, start_byte, end_byte, digest in staged:
        assert version == 3 and hashlib.sha256(raw[start_byte:end_byte]).hexdigest() == digest
    reply = await client.post(upload + "/publish", json={"catalog_version": 0})
    assert reply.status_code == 200
    assert reply.json()["parser_version"] == 3 and reply.json()["chapter_count"] == 103
    assert any("旧版" in warning for warning in reply.json()["warnings"])
    assert (
        await client.post(upload + "/publish", json={"catalog_version": 0})
    ).json() == reply.json()
    snapshot = await assert_exports(client, book, text)
    assert snapshot["chapters"][1]["title"] == "第二章 林间。"
    assert "第四章：晴日。" in [p["text"] for p in snapshot["chapters"][1]["paragraphs"]]
    assert (await client.get(upload + "/original")).content == raw


async def test_period_ending_prose_and_numbering_warnings_are_preserved(author):
    client, book, _ = author
    prose = [
        "读到第二章 再见。他把书合上了。",
        "第二章 他读过两遍。",
        "",
        "第二章，我已读完。",
        "",
        "第二章我还记得。",
        "",
        "第二章 我翻到末页，发现只剩白纸。",
        "",
        "第二章 还没写完。过几日再看。",
        "",
        "第二章 " + "读" * 35 + "。",
        "",
    ]
    text = "\n".join(["第一章 灯", *prose, "第二章：告别。", "风", "第四章 远", "第4章 近"])
    _, view = await publish_text(client, book, text)
    assert [c["title"] for c in view["chapters"]] == [
        "第一章 灯",
        "第二章：告别。",
        "第四章 远",
        "第4章 近",
    ]
    warnings = view["imports"][0]["warnings"]
    assert len(warnings) == 2 and "缺章" in warnings[0] and "重号" in warnings[1]
    snapshot = await assert_exports(client, book, text)
    assert [p["text"] for p in snapshot["chapters"][0]["paragraphs"]] == prose


def test_previously_staged_period_ending_prose_retains_byte_ranges_and_warns():
    from app.models import Upload
    from app.parser import parse, verify_section

    prefix = "\ufeff第一章 红叶\n秋雨。\r\n\r".encode()
    raw = prefix + "第二章 又见。\n冬雪。".encode()
    upload = Upload(
        owner_id=uuid4(),
        book_id=uuid4(),
        filename="红叶.txt",
        size=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        parser_version=2,
        encoding="utf-8",
    )
    warnings = []
    (section,) = list(parse(raw, upload, warnings))
    assert section.start_byte == 0 and section.end_byte == len(raw)
    verify_section(raw, section, upload.encoding)
    assert len(warnings) == 1 and f"字节 {len(prefix)} 处疑似章标题" in warnings[0]


async def test_volume_prelude_empty_volume_and_mixed_line_endings_survive_restore(author):
    client, book, _ = author
    text = (
        "\ufeff\r\n  第一卷 近岸  \r\n\n引子\r\n第二行\r第一回 秋\n\n雨\r\n"
        "第二卷 冬\n\r\n第三卷 春\r\n  \n第一章 风\r林间\r\n第四卷 待写\n\r\n"
    )
    upload, view = await publish_text(client, book, text)
    assert [c["title"] for c in view["chapters"]] == ["卷首正文", "第一回 秋", "第一章 风"]
    assert len(view["volumes"]) == 4
    snapshot = await assert_exports(client, book, text)
    assert [p["text"] for p in snapshot["chapters"][0]["paragraphs"]] == ["引子", "第二行"]
    paths = [book + "/chapters/" + entry["id"] for entry in view["chapters"]]
    for index, word in [(0, "楔子"), (2, "晨雾")]:
        chapter = snapshot["chapters"][index]
        paragraphs = [{**chapter["paragraphs"][0], "text": word}, *chapter["paragraphs"][1:]]
        saved = await client.put(
            paths[index],
            json={
                "operation_id": str(uuid4()),
                "title": chapter["title"],
                "base_version": 1,
                "paragraphs": paragraphs,
            },
        )
        assert saved.json()["version"] == 2
    await assert_exports(client, book, text.replace("引子", "楔子").replace("林间", "晨雾"))
    for index in (2, 0):
        restored = await client.post(
            paths[index] + "/restore",
            json={"operation_id": str(uuid4()), "version": 1, "base_version": 2},
        )
        assert restored.json()["version"] == 3
        await assert_exports(client, book, text.replace("引子", "楔子") if index else text)
    assert (await client.get(upload + "/original")).content == text.encode()
    appended = await client.post(
        book + "/chapters",
        json={
            "operation_id": str(uuid4()),
            "title": "续篇",
            "catalog_version": 1,
            "volume_id": view["volumes"][2]["id"],
        },
    )
    assert appended.status_code == 200
    canonical = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    await assert_exports(client, book, canonical.replace("第四卷", "续篇\n\n第四卷"))
    assert (await client.get(upload + "/original")).content == text.encode()


async def test_directory_and_reading_order_agree_with_volume_moves(author):
    from app.editorial.contracts import ReviewRequest
    from app.editorial.reading import select_chapters

    client, book, _ = author
    volumes = [
        (
            await client.post(
                book + "/volumes",
                json={"operation_id": str(uuid4()), "title": name, "catalog_version": index},
            )
        ).json()
        for index, name in enumerate(["甲卷", "乙卷"])
    ]
    a, b = [v["id"] for v in volumes]
    entries = []
    for index, volume in enumerate([a, b, a, None]):
        created = await client.post(
            book + "/chapters",
            json={
                "operation_id": str(uuid4()),
                "title": f"第{index + 1}章",
                "volume_id": volume,
                "catalog_version": index + 2,
            },
        )
        entries.append(created.json())
    ids = [entry["id"] for entry in entries]
    catalog = (await client.get(book)).json()
    expected = [ids[3], ids[0], ids[2], ids[1]]
    assert [entry["id"] for entry in catalog["chapters"]] == expected
    snapshot = await assert_exports(client, book, "第4章\n\n甲卷\n第1章\n\n第3章\n\n乙卷\n第2章\n")
    assert [row["id"] for row in snapshot["chapters"]] == expected
    range_request = ReviewRequest(
        operation_id=uuid4(), scope="range", chapter_id=ids[0], version=1, end_chapter_id=ids[2]
    )
    assert select_chapters(range_request, snapshot) == (expected[1:3], expected[:3])
    move = {
        "operation_id": str(uuid4()),
        "catalog_version": 6,
        "volumes": list(reversed(volumes)),
        "chapters": [{"id": i, "volume_id": v} for i, v in zip(ids, [a, b, b, None], strict=True)],
    }
    moved = (await client.put(book + "/catalog", json=move)).json()
    assert [row["id"] for row in moved["chapters"]] == [ids[3], ids[1], ids[2], ids[0]]
    assert (
        await client.put(book + "/catalog", json={**move, "operation_id": str(uuid4())})
    ).status_code == 409
    await assert_exports(client, book, "第4章\n\n乙卷\n第2章\n\n第3章\n\n甲卷\n第1章\n")


async def test_whitespace_only_sections_and_heading_without_body_preserve_bytes(author):
    client, _, _ = author
    for text in [
        "\ufeff\n \r\n\r",
        "\r\n第一卷 山\r\n\r\n第一回 林\n\n第二回 湖",
        "第一章 影\n第二章 明\r\n",
    ]:
        book = "books/" + (await client.post("books", json={"title": "间隔"})).json()["id"]
        upload, catalog = await publish_text(client, book, text)
        await assert_exports(client, book, text)
        chapter = catalog["chapters"][-1]
        route = book + "/chapters/" + chapter["id"]
        saved = await client.put(
            route,
            json={
                "operation_id": str(uuid4()),
                "base_version": 1,
                "title": chapter["title"],
                "paragraphs": [{"id": str(uuid4()), "text": "新句"}],
            },
        )
        assert saved.json()["version"] == 2
        restored = await client.post(
            route + "/restore", json={"operation_id": str(uuid4()), "base_version": 2, "version": 1}
        )
        assert restored.json()["version"] == 3
        await assert_exports(client, book, text)
        assert (await client.get(upload + "/original")).content == text.encode()
