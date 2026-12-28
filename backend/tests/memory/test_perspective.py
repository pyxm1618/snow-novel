"""Only names and evidence available to the selected reader or character."""

from urllib.parse import urlencode

from .test_changes import apply
from .test_lookup import search


async def people(book, **scope):
    return (await book.get("/memory/people?" + urlencode(scope)))["people"]


async def test_role_before_later_revelation_keeps_name_id_and_own_material(book, offline):
    first = await book.append("砚客看见绿灯，檐下另藏药盒。")
    await book.work()
    scope = {"through": first["id"]}
    initial = await people(book, **scope)
    assert len(initial) == 1
    role = initial[0]
    assert role["name"] == "砚客" and role["aliases"] == []
    offline.response = {
        "answer": "见到绿灯。",
        "evidence": [{"ref": "p1", "quote": "看见绿灯"}],
        "counter": [],
        "gaps": [],
    }
    for after in (False, True):
        if after:
            await book.append("砚客本名曾一。", "曾一听见铜铃。")
            await book.work()
            current = (await people(book))[0]
            assert current["name"] == "曾一" and current["aliases"] == ["砚客"]
            await apply(book, "person", "edit", id=current["id"], aliases=["执事"])
            assert "执事" not in str(await people(book))
            assert (await people(book, **scope)) == initial
            refused = await book.client.post(
                book.path + "/memory/search",
                json={"q": "绿灯", **scope, "person_id": current["id"]},
            )
            assert refused.status_code == 404
        result = await search(book, "绿灯", **scope, person_id=role["id"])
        assert [r["summary"] for r in result["results"]] == ["砚客看见绿灯"]
        answer = await book.post(
            "ask", question="看到了什么？", **scope, person_id=role["id"], allow_model=True
        )
        assert answer.status_code == 202, answer.text
        await book.work("memory.ask")
        reply = await book.get("/memory/ask/" + answer.json()["job_id"])
        assert reply["results"][0]["evidence"][0]["quote"] == "看见绿灯"
        assert all(
            forbidden not in str([offline.inputs, result, reply])
            for forbidden in ("曾一", "执事", "药盒", "铜铃")
        )
    assert len(offline.inputs) == 2 and offline.inputs[0] == offline.inputs[1]


async def test_role_cut_and_story_day_precede_identity_resolution(book):
    sentence = "第二天，南风读到旧约。"
    first = await book.append(sentence + "第五天，南风本名段舟。", "段舟看见赤绳。")
    later = await book.append("第六天，段舟听到雷声。")
    await book.work()
    cut = {
        "through": first["id"],
        "paragraph_id": first["paragraphs"][0]["id"],
        "offset": len(sentence),
    }
    early = await people(book, **cut)
    assert [(p["name"], p["aliases"]) for p in early] == [("南风", [])]
    assert await people(book, **{**cut, "offset": 0}) == []
    assert await people(book, story_order=2) == []
    assert await people(book, **cut, story_order=2) == []
    assert await people(book, story_order=5) == early
    assert (await people(book, story_order=6))[0]["name"] == "段舟"
    assert (await people(book, **{"from": later["id"]}))[0]["aliases"] == []
    for scope in (cut, {"story_order": 5}, {**cut, "story_order": 5}):
        result = await search(book, "旧约", **scope, person_id=early[0]["id"])
        assert [r["summary"] for r in result["results"]] == ["南风读到旧约"]
        assert not any(word in str(result) for word in ("段舟", "雷声", "赤绳"))
    path = book.path + "/memory/people"
    current = await book.get()
    expected = {k: current[k] for k in ("revision", "memory_version")}
    assert await people(book, **cut, **expected) == early
    for fields, status in (
        ({"revision": 1}, 422),
        ({"story_order": -1}, 422),
        ({"offset": 1}, 422),
        ({**expected, "revision": current["revision"] + 1}, 409),
    ):
        assert (await book.client.get(path, params=fields)).status_code == status


async def test_named_roles_stay_separate_and_unwitnessed_model_names_stay_out(book, offline):
    for text in ("夏梧辨出蝉鸣。", "夏梧辨出雨声。"):
        await book.append(text)
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    for discriminator, text in (("商人", "夏梧辨出蝉鸣"), ("歌者", "夏梧辨出雨声")):
        offline.response["observations"] = [
            {
                "kind": "knowledge",
                "name": "辨声",
                "identity": discriminator,
                "subject": "夏梧",
                "channel": "辨出",
                "state": "heard",
                "modality": "fact",
                "summary": "听到身旁的声音。",
                "evidence": [{"ref": "p1", "quote": text}],
            },
            {
                "kind": "alias",
                "name": "无据绰号",
                "target": "夏梧",
                "modality": "fact",
                "summary": "未经证实的别名。",
                "evidence": [{"ref": "p1", "quote": "夏梧"}],
            },
        ]
        await book.work("memory.extract")
    choices = await people(book)
    assert all(role["name"] == "夏梧" and not role["aliases"] for role in choices)
    results = []
    for role in choices:
        private = await search(book, "听到什么", person_id=role["id"])
        results.extend(r["summary"] for r in private["results"])
        assert len(private["results"]) <= 1
    assert sorted(results) == sorted(["夏梧辨出蝉鸣", "夏梧辨出雨声"])
