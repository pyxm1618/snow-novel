"""Append an inspected operation, then replay it over source identities and anchors."""

from uuid import UUID

from fastapi import HTTPException

from app.platform import chapter

from .local import anchor
from .projection import anchors, namesake_denial, new_hook, new_thread, participant_keys

COMMON = "title summary state channel story_time story_order chapter_id person_id evidence"
RULES = {
    "person": {
        "create": "name summary aliases faction evidence",
        "edit": "name summary aliases faction",
        "merge": "ids",
        "split": "ids",
        "follow": "followed",
    },
    "relation": {
        "create": "source target label visibility summary motive cost evidence",
        "edit": "label visibility summary motive cost",
    },
    **{k: {"edit": COMMON, "create": COMMON} for k in ["knowledge", "world", "events", "alerts"]},
    "goals": {"edit": COMMON, "create": COMMON, "dismiss": ""},
    "hook": {
        "create": "title summary evidence",
        "edit": "title summary planned_chapter_id thread_id deadline",
        "defer": "remind_on planned_chapter_id",
        "open": "",
        "restore": "",
        "partial": "summary evidence",
        "paid": "summary evidence",
        "follow": "followed",
    },
    "thread": {
        "create": "title summary state goal category",
        "edit": "title summary state goal category",
        "merge": "ids title",
        "split": "event_ids title",
    },
    "thread_event": {
        "create": "title summary thread_id event_kind chapter_id evidence",
        "edit": "thread_id event_kind summary",
    },
}


def events(lib):
    return {
        event["id"]: (thread, event)
        for thread in lib.bucket("thread").values()
        for event in thread["events"]
    }


async def checked_evidence(ctx, items):
    result = []
    by_chapter = {}
    for e in items:
        cid = UUID(e["chapter_id"])
        if cid not in by_chapter:
            raw = await chapter(ctx, cid)
            by_chapter[cid] = raw, {p["id"]: p for p in raw["paragraphs"]}
        raw, paragraphs = by_chapter[cid]
        if raw["version"] != e["version"]:
            raise HTTPException(409, "引文来自旧稿，请重新选择现稿")
        para = paragraphs.get(e["paragraph_id"])
        if not para or para["text"][e["start"] : e["end"]] != e["quote"]:
            raise HTTPException(422, "原句、段号和码点范围不一致")
        result.append(anchor(raw, para, e["start"], e["end"]))
    return anchors(result)


def require(ok, reason):
    if not ok:
        raise HTTPException(422, reason)


def validate_patch(lib, body, fields):
    kind, action, key = body.kind, body.action, str(body.id)
    allowed = RULES[kind].get(action)
    require(allowed is not None and fields.keys() <= set(allowed.split()), "该操作不支持所填字段")
    for name, value in fields.items():
        require(
            value is not None
            or name in {"planned_chapter_id", "thread_id", "chapter_id", "person_id"},
            "补充内容为空，请核对填写项",
        )
    if action == "create":
        require(not body.id, "新建请使用新的操作号")
        if any(str(body.operation_id) in table for table in lib.items.values()) or str(
            body.operation_id
        ) in events(lib):
            raise HTTPException(409, "操作号与已有记录编号冲突")
        title = {"person": "name", "relation": "label"}.get(kind, "title")
        require(fields.get(title), "新建须填写名称")
    elif not body.id:
        raise HTTPException(422, "校正需要原记录编号")
    if action == "edit":
        require(fields, "缺少要校正的内容")
    if action == "follow":
        require("followed" in fields, "缺少关注状态")
    for name in ("chapter_id", "planned_chapter_id"):
        if fields.get(name) and fields[name] not in lib.view.versions:
            raise HTTPException(404, "关联章不在本书中")
    for name in ("person_id", "source", "target", "thread_id"):
        collection = "thread" if name == "thread_id" else "person"
        if fields.get(name) and fields[name] not in lib.bucket(collection):
            raise HTTPException(404, "关联人物或故事线不在当前书稿中")
    if kind == "relation" and action == "create":
        require(
            body.source and body.target and body.source != body.target, "关系需指定不同的起点、终点"
        )
    if kind == "hook" and action in {"partial", "paid", "create"}:
        require(body.evidence, "手标或回收伏笔须提供现稿原句")
    if kind == "thread_event":
        if action == "create":
            require(
                body.thread_id and body.event_kind and (body.evidence or body.chapter_id),
                "事件需要故事线、类型和原句或章号",
            )
        if "thread_id" in fields:
            require(body.thread_id, "事件须指定所属故事线")
        item = events(lib).get(key)
        current = item[1] if item else None
    else:
        current = lib.bucket(kind).get(key)
    if action != "create" and not current:
        raise HTTPException(404, "原记录已不在当前书稿，请刷新资料")
    if action == "dismiss":
        require(
            current["kind"] == "实写推断" and current["source"] in {"local", "model"},
            "只能移除系统根据正文推断的目标",
        )
        # Bind the dismissal to the immutable inference, even when an earlier
        # author correction changed the visible evidence or removed the quote.
        current = next(r for r in lib.rows if r["kind"] == "goal" and r["id"] == key)
    if action in {"merge", "split"}:
        ids = fields.get("ids") or fields.get("event_ids") or []
        require(ids and len(set(ids)) == len(ids) and key not in ids, "请选择不同的原始记录")
        if kind == "thread":
            require(body.title, "请填写调整后的故事线名称")
        if action == "merge":
            candidates = lib.bucket(kind)
        elif kind == "person":
            candidates = {x["id"] for x in current["merged_from"]}
        else:
            candidates = {e["id"] for e in current["events"]}
            require(len(ids) < len(candidates), "拆分后原线须保留事件")
        require(set(ids) <= set(candidates), "所选对象已不属于该记录")
    return current


def person_sources(lib, body, fields):
    """Keep original participant IDs and paragraph witnesses, including split children."""
    keys = {fields[k] for k in ("source", "target", "person_id") if fields.get(k)}
    if body.kind == "person" and body.id:
        keys.update((str(body.id), *fields.get("ids", [])))
    if not keys:
        return {}
    sources = {}
    for row in lib.rows:
        for key, name in participant_keys(lib.view.book_id, row):
            if key not in keys:
                continue
            item = sources.setdefault(key, {"name": name, "mentions": set()})
            for quote in row["evidence"]:
                item["mentions"].add((quote["chapter_id"], quote["paragraph_id"], quote["version"]))
                if namesake_denial(quote.get("context") or quote["quote"], name):
                    place = [quote["chapter_id"], quote["paragraph_id"]]
                    if place not in item.setdefault("distinguished", []):
                        item["distinguished"].append(place)
    return {key: dict(item, mentions=sorted(item["mentions"])) for key, item in sources.items()}


async def prepare(ctx, lib, body):
    fields = body.model_dump(
        mode="json",
        exclude_unset=True,
        exclude={"kind", "action", "id", "operation_id", "revision", "base_version"},
    )
    keep_state = fields.pop("keep_state", False)
    current = validate_patch(lib, body, fields)
    if keep_state:
        require(
            body.action == "edit"
            and body.kind in {"world", "events", "knowledge", "alerts", "goals"}
            and "state" in fields
            and fields["state"] == current.get("state"),
            "沿用判断仅适用于校正，且须与原判断一致",
        )
    if fields.get("evidence"):
        fields["evidence"] = await checked_evidence(ctx, fields["evidence"])
    # Hooks and judgment corrections must not inherit an expired premise. Identity edits
    # stay attached to their original entity, never to a similarly spelled replacement.
    dependencies = []
    if current and body.kind not in {"person", "thread"}:
        dependencies = [
            {"chapter_id": cid, "version": v}
            for cid, v in dict.fromkeys(
                (e["chapter_id"], e["version"])
                for e in current.get("evidence", []) + current.get("counter", [])
            )
        ]
    return {
        "kind": body.kind,
        "id": str(body.id or body.operation_id),
        "action": body.action,
        "operation_id": str(body.operation_id),
        "fields": fields,
        **({"keep_state": True} if keep_state else {}),
        "dependencies": dependencies,
        "person_sources": person_sources(lib, body, fields),
        **(
            {"state_at": lib.view.chapters[-1]["id"]}
            if body.kind == "thread" and "state" in fields and lib.view.chapters
            else {}
        ),
        "bindings": {
            p["id"]: p["name"]
            for p in lib.bucket("person").values()
            if p["id"] in {str(body.id), *fields.get("ids", [])} and body.kind == "person"
        },
    }


def alter_thread(lib, change):
    threads = lib.bucket("thread")
    key, action, fields = change["id"], change["action"], change["fields"]
    if change["kind"] == "thread_event":
        target = fields.get("thread_id")
        if target and target not in threads:
            return lib.retire(change)
        if action == "create":
            record = {
                "id": key,
                "evidence": fields.get("evidence", []),
                "title": fields["title"],
                "summary": fields.get("summary", ""),
                "kind": fields["event_kind"],
                "source": "author",
            }
            record["chapter_id"] = fields.get("chapter_id") or record["evidence"][0]["chapter_id"]
            threads[target]["events"].append(record)
            return
        old = events(lib).get(key)
        if not old:
            return lib.retire(change)
        thread, item = old
        if target and target != thread["id"]:
            thread["events"].remove(item)
            threads[target]["events"].append(item)
        item.update({k: v for k, v in fields.items() if k == "summary"})
        if "event_kind" in fields:
            item["kind"] = fields["event_kind"]
        item["source"] = "author"
        return
    if action == "create":
        threads[key] = new_thread(key, fields["title"], fields.get("category", "支线"))
    if key not in threads:
        return lib.retire(change)
    thread = threads[key]
    if action == "merge":
        if not set(fields["ids"]) <= threads.keys():
            return lib.retire(change)
        for child in fields["ids"]:
            merged = threads.pop(child)
            thread["events"].extend(merged["events"])
            thread["people"] = list(dict.fromkeys([*thread["people"], *merged["people"]]))
            for hook in lib.bucket("hook").values():
                if hook.get("thread_id") == child:
                    hook["thread_id"] = key
        thread["title"] = fields["title"]
    elif action == "split":
        ids = set(fields["event_ids"])
        if not ids < {e["id"] for e in thread["events"]}:
            return lib.retire(change)
        tid = change["operation_id"]
        split = new_thread(tid, fields["title"], thread["kind"])
        split["events"] = [e for e in thread["events"] if e["id"] in ids]
        thread["events"] = [e for e in thread["events"] if e["id"] not in ids]
        threads[tid] = split
    else:
        thread.update(fields)
        if "category" in fields:
            thread["kind"] = fields["category"]
    thread["source"] = "author"


def replay(lib, owners, *, alerts):
    for change in lib.changes:
        kind, action, key, fields = (
            change["kind"],
            change["action"],
            change["id"],
            change["fields"].copy(),
        )
        if kind == "person" or (kind == "alerts") != alerts:
            continue
        if kind in {"thread", "thread_event"}:
            alter_thread(lib, change)
            continue
        table = lib.bucket(kind)
        for field in ("person_id", "source", "target"):
            if fields.get(field):
                fields[field] = owners.get(fields[field], fields[field])
        if any(
            fields.get(f) and fields[f] not in lib.bucket("person")
            for f in ("source", "target", "person_id")
        ) or (fields.get("thread_id") and fields["thread_id"] not in lib.bucket("thread")):
            lib.retire(change)
            continue
        if action == "create":
            item = {
                "id": key,
                "source": "author",
                "summary": "",
                "evidence": [],
                "kind": "作者补充",
            }
            if kind == "relation":
                if fields["source"] == fields["target"]:
                    continue
                item["visibility"] = "未明"
                if fields.get("evidence"):
                    item["start_chapter_id"] = fields["evidence"][0]["chapter_id"]
            if kind == "hook":
                item = new_hook(key, fields["title"])
                item["state"] = "planted"
            if kind == "goals":
                item.update(kind="作者目标", state="计划")
            if kind == "alerts":
                item["kind"] = "doubt"
            table[key] = item
        if key not in table:
            lib.retire(change)
            continue
        item = table[key]
        if action == "dismiss":
            if kind == "goals" and item["kind"] == "实写推断":
                del table[key]
            else:
                lib.retire(change)
            continue
        if action in {"partial", "paid"}:
            item["state"] = action
            item["evidence"] = anchors(item["evidence"] + fields.pop("evidence"))
        elif action in {"defer", "open", "restore"}:
            item["reminder"] = "normal" if action == "restore" else action
            if action != "defer":
                item.pop("remind_on", None)
        if action == "edit" and kind in {"world", "events", "knowledge", "alerts", "goals"}:
            # Legacy edits may have supplied a literal English judgment. Only
            # inherit a system label when no author state has superseded it.
            if "state" in fields and not change.get("keep_state"):
                item["system_state"] = False
            elif not item.get("author_corrected") and item.get("source") != "author":
                item["system_state"] = True
        item.update(fields)
        item["author_corrected"] = True
