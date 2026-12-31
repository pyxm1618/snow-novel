"""Rebuild current state from in-scope witnesses. Never rewrite the extraction history."""

import re
from collections import defaultdict
from dataclasses import dataclass

from .boundaries import reconcile
from .local import IMPLICIT_RECOVERY, PERSON, RECOVERY, names
from .store import Window, identity

BUCKET = {
    "person": "people",
    "relation": "relations",
    "thread": "threads",
    "hook": "hooks",
    "knowledge": "knowledge",
    "goals": "goals",
    "events": "events",
    "alerts": "alerts",
    "world": "world",
}
MENTION_LABELS = {
    "mention": "提及",
    "recall": "回忆",
    "appearance": "出场候选",
    "uncertain": "待核",
}
CHANNEL_LABELS = {
    "sent": "送出",
    "received": "接收",
    "read": "读到",
    "heard": "听到",
    "witnessed": "目击",
    "missed": "本次未接收",
    "believed": "相信",
    "withdrawn": "不再相信",
    "misbelief": "误信",
    "guess": "猜测",
    "lie": "谎言",
    "probe": "试探",
    "claim": "对外说法",
    "forgotten": "遗忘",
    "corrected": "纠正",
    "knows": "知情",
    "uncertain": "渠道待核",
}
EXTRA = (
    "state",
    "channel",
    "story_time",
    "story_order",
    "before",
    "after",
    "cost",
    "reason",
    "person_id",
    "chapter_id",
    "modality",
    "goal",
    "motive",
    "decider",
    "executor",
    "opportunity",
    "address",
    "event_key",
    "earliest",
    "latest",
    "due",
    "quantity",
    "owner",
    "condition",
    "exception",
    "deadline",
    "payer",
    "veto",
    "opportunities",
    "people",
)


def anchors(items):
    unique = {}
    for e in items:
        unique.setdefault(
            (e["chapter_id"], e["version"], e["paragraph_id"], e["start"], e["end"]), e
        )
    return list(unique.values())


def statement(row):
    return row.get("summary") or row["evidence"][0]["quote"]


def record(row, kind):
    return {
        "id": row["id"],
        "kind": kind,
        "title": row["name"],
        "summary": statement(row),
        "evidence": row["evidence"],
        "counter": row.get("counter", []),
        "source": row["source"],
        **{key: row[key] for key in EXTRA if key in row},
    }


def new_person(key, name):
    return {
        "id": key,
        "name": name,
        "summary": "",
        "faction": "",
        "aliases": [],
        "analysis": [],
        "evidence": [],
        "followed": False,
        "merged_from": [],
    }


def new_thread(key, title, kind="支线"):
    return {
        "id": key,
        "title": title,
        "kind": kind,
        "events": [],
        "summary": "",
        "goal": "",
        "state": "待核",
        "people": [],
    }


def new_hook(key, title):
    return {
        "id": key,
        "title": title,
        "kind": "期待",
        "state": "planned",
        "summary": "",
        "followed": False,
        "reminder": "normal",
        "evidence": [],
    }


@dataclass
class Library:
    view: Window
    rows: list[dict]
    changes: list[dict]
    items: dict
    gaps: list[str]
    questions: list[str]
    history: list[dict]

    def bucket(self, kind):
        return self.items[BUCKET[kind]]

    def key(self, *parts):
        return identity(self.view.book_id, *parts)

    def person(self, name, discriminator=""):
        return self.key("person", name, discriminator)

    def describe(self):
        return {name: list(table.values()) for name, table in self.items.items()}

    def retire(self, change):
        self.history.append(change)


def participants(row):
    kind = row["kind"]
    if kind == "person":
        yield row["name"]
    if kind == "alias" and row.get("category") not in {"物件", "地点", "object", "place"}:
        yield row["name"]
        yield row["target"]
    if kind in {"knowledge", "relation", "analysis"}:
        yield row["subject"]
    if kind == "relation":
        yield row["target"]
    for field in ("decider", "executor", "veto", "payer"):
        if who := row.get(field):
            yield who
    yield from row.get("people", [])


def participant_keys(book_id, row):
    for name in dict.fromkeys(participants(row)):
        label = row.get("identity", "") if name in (row["name"], row.get("subject")) else ""
        yield identity(book_id, "person", name, label), name


NAMESAKE = re.compile(
    r"(?:同名|重名)[^。！？；;!?\n]{0,48}?(?:无关|没有关系|毫无关系|不是同一|并非同一|不同人)"
)


def namesake_denial(text, name):
    """A denial must identify this participant, not just occur in the same paragraph."""
    for match in NAMESAKE.finditer(text):
        lead = re.split(r"[。！？；;!?，,\n]", text[max(0, match.start() - 60) : match.start()])
        subject = lead[-1].strip()
        # Resolve an explicit personal reference only to a unique nearby subject.
        if (
            len(lead) > 1
            and re.fullmatch(
                r"(?:他|她|此人|这人|这个人)(?:是|只是|其实是|却是)另(?:一)?位", subject
            )
            and names(lead[-2].strip()) == [name]
        ):
            return True
        if re.fullmatch(
            r"(?:(?:这里|此处|文中|眼前|现在|这儿|下文|此时)的)?"
            + re.escape(name)
            + r"(?:是|为|乃|只是|虽|虽然|其实是|却是|与.{1,12}|和.{1,12})?(?:另(?:一)?[位个])?",
            subject,
        ):
            return True
        # A forward introduction points only to the next named subject.
        if re.search(r"(?:^|换成|换为|改成|改为|写|指|指的是|说的是)另(?:一)?位$", subject):
            following = text[match.end() : match.end() + 60]
            if after := re.match(r"[^。！？；;!?，,\n]*[。！？；;!?，,]\s*", following):
                actor = PERSON.match(following[after.end() :])
                if actor and actor["name"] == name:
                    return True
    return False


def continuous_identity(change, original):
    for key, eligible in change.get("legacy_sources", {}).items():
        if not any(e["chapter_id"] in eligible for e in original.get(key, {}).get("evidence", [])):
            return False
    broken = {tuple(place) for place in change.get("interrupted", [])}
    for key, source in change.get("person_sources", {}).items():
        person = original.get(key)
        if not person or person["name"] != source["name"]:
            return False
        retained = {
            (cid, pid): version
            for cid, pid, version in source["mentions"]
            if (cid, pid, version) not in broken
        }
        for e in person["evidence"]:
            place = (e["chapter_id"], e["paragraph_id"])
            if place not in retained:
                continue
            if (
                e["version"] != retained[place]
                and list(place) not in source.get("distinguished", [])
                and namesake_denial(e.get("context") or e["quote"], source["name"])
            ):
                continue
            break
        else:
            return False
    return True


def fold_people(lib):
    original = {}
    aliases = defaultdict(set)
    for row in lib.rows:
        for key, name in participant_keys(lib.view.book_id, row):
            person = original.setdefault(key, new_person(key, name))
            person["evidence"].extend(row["evidence"])
            if row["kind"] == "person" and row["source"] == "model":
                person["summary"] = statement(row)
            if row["kind"] in {"analysis", "choice"}:
                person["analysis"].append(record(row, row.get("category", "选择与行动")))
        if row["kind"] == "alias":
            key = lib.person(row["target"])
            if (
                key in original
                and row.get("category") not in {"物件", "地点", "object", "place"}
                and row.get("state") == "explicit"
                and lib.person(row["name"]) in original
            ):
                aliases[key].add(lib.person(row["name"]))
    owners = {k: k for k in original}
    homonyms = defaultdict(set)
    for key, person in original.items():
        homonyms[person["name"]].add(key)
    # An unlabeled local mention cannot adjudicate between two identities
    # explicitly distinguished in the material visible to this reader.
    for name, ids in homonyms.items():
        if len(ids) > 2 and (key := lib.person(name)) in ids:
            aliases[key].update(ids - {key})
    for key, options in aliases.items():
        if len(options) == 1:
            owner = next(iter(options))
            seen = {key}
            while owner in aliases and len(aliases[owner]) == 1 and owner not in seen:
                seen.add(owner)
                owner = next(iter(aliases[owner]))
            if owner not in seen:
                owners[key] = owner
                continue
        original[key]["ambiguous"] = True
        original[key]["candidates"] = [
            {"id": pid, "name": original[pid]["name"]} for pid in sorted(options)
        ]
        lib.questions.append(f"“{original[key]['name']}”可能指向不同人物，是否需要拆分身份？")
    # Validate all source identities before applying a rename or a merge.
    # Display names must never become the evidence for a later correction.
    active = []
    for change in lib.changes:
        if continuous_identity(change, original):
            active.append(change)
        else:
            lib.retire(change)
    lib.changes = active
    for change in lib.changes:
        if change["kind"] != "person":
            continue
        key = change["id"]
        fields = change["fields"]
        action = change["action"]
        if action == "create":
            original[key] = new_person(key, fields["name"])
            owners[key] = key
        elif key not in original:
            lib.retire(change)
            continue
        if action in {"merge", "split"}:
            ids = set(fields["ids"])
            if not ids <= original.keys():
                lib.retire(change)
                continue
            if action == "merge":
                if owners[key] != key or any(owners[i] not in ids | {key} for i in ids):
                    lib.retire(change)
                    continue
                for i, group in owners.items():
                    if group in ids:
                        owners[i] = key
            else:
                for i in ids:
                    if owners[i] == key:
                        owners[i] = i
        else:
            original[key].update(fields)
    groups = defaultdict(list)
    for key, owner in owners.items():
        if key != owner:
            groups[owner].append(original[key])
    people = lib.bucket("person")
    for key, person in original.items():
        if owners[key] != key:
            continue
        for child in groups[key]:
            person["merged_from"].append({"id": child["id"], "name": child["name"]})
            person["aliases"].extend([child["name"], *child["aliases"]])
            person["analysis"].extend(child["analysis"])
            person["evidence"].extend(child["evidence"])
        person["aliases"] = list(dict.fromkeys(a for a in person["aliases"] if a != person["name"]))
        person["evidence"] = anchors(person["evidence"])
        if not person["summary"] and person["evidence"]:
            person["summary"] = "已定位相关原文，出场和提及请结合语境核对。"
        people[key] = person
    return owners


def automatic(lib, owners):
    seen_events = {}
    for row in lib.rows:
        k = row["kind"]
        if k in {"person", "scene", "analysis"}:
            continue
        if (
            k == "object"
            and row["source"] == "local"
            and IMPLICIT_RECOVERY.fullmatch(row["name"])
            and RECOVERY.search(row["evidence"][0]["quote"])
        ):
            # Immutable older readers sometimes promoted a bare time/adverbial
            # clause to an object. Keep the source rule and its witness.
            continue
        key = row["id"]
        name = row["name"]
        state = row.get("state", "待核")
        if k in {"relation", "knowledge"}:
            subject = lib.person(row["subject"], row.get("identity", ""))
            source = owners[subject]
            if k == "knowledge":
                lib.bucket(k)[key] = dict(
                    record(row, CHANNEL_LABELS.get(state, "待核认知")), person_id=source
                )
            else:
                target = owners[lib.person(row["target"])]
                if source != target:
                    lib.bucket(k)[key] = dict(
                        record(row, "relation"),
                        source=source,
                        target=target,
                        label=name,
                        visibility=row.get("visibility", "未明"),
                        start_chapter_id=row["chapter_id"],
                        origin_subject=subject,
                        origin_target=lib.person(row["target"]),
                    )
        elif k == "thread":
            tid = lib.key("thread", name, row.get("identity", ""))
            thread = lib.bucket(k).setdefault(
                tid, new_thread(tid, name, row.get("category", "候选线"))
            )
            thread["events"].append(record(row, state))
            thread["people"] = list(dict.fromkeys([*thread["people"], *row.get("people", [])]))
            thread["summary"] = statement(row)
            thread["goal"] = row.get("goal") or thread["goal"] or name
        elif k == "hook":
            hid = lib.key("hook", name, row.get("identity", ""))
            hook = lib.bucket(k).setdefault(hid, new_hook(hid, name))
            hook.update(state=state, summary=statement(row), kind=row.get("category", "期待"))
            if row.get("deadline"):
                hook["deadline"] = row["deadline"]
            hook["evidence"].extend(row["evidence"])
        elif k == "goal":
            lib.bucket("goals")[key] = record(row, "实写推断")
        elif k == "alert":
            category = row.get("category", "doubt")
            lib.bucket("alerts")[key] = record(
                row,
                category if category in {"conflict", "doubt", "plan", "personality"} else "doubt",
            )
        elif k == "alias":
            event = dict(record(row, "别称"), after=row["target"])
            if row.get("category") not in {"物件", "地点", "object", "place"}:
                owner = owners.get(lib.person(row["name"]))
                if not owner or owner != owners.get(lib.person(row["target"])):
                    event["state"] = "disputed"
            lib.bucket("events")[key] = event
        else:
            table = lib.bucket("world" if k in {"place", "object", "rule"} else "events")
            event_key = (
                k,
                name,
                row.get("event_key"),
                state,
                row.get("subject"),
                row.get("target"),
            )
            if (
                row.get("event_key")
                and event_key in seen_events
                and row.get("modality") == "retelling"
            ):
                previous = seen_events[event_key]
                previous["evidence"] = anchors(previous["evidence"] + row["evidence"])
                continue
            event = record(row, k)
            if row.get("event_key"):
                seen_events[event_key] = event
            if k in {"object", "place", "rule"}:
                event["scope_id"] = lib.key(k, name, row.get("identity", ""))
            table[key] = event
    for field, label in (("goal", "作者目标"), ("outline", "作者计划")):
        if value := lib.view.profile.get(field):
            key = lib.key("profile", field, value)
            lib.bucket("goals")[key] = {
                "id": key,
                "title": label,
                "summary": value,
                "kind": label,
                "state": "计划",
                "source": "profile",
                "evidence": [],
            }


def phases(relations):
    previous = {}
    for edge in relations:
        key = (edge["source"], edge["target"], edge["visibility"])
        prior = previous.get(key)
        if prior and prior["label"] != edge["label"]:
            edge.setdefault("before", prior["label"])
            if (
                prior.get("story_order") is not None
                and edge.get("story_order") is not None
                and prior["story_order"] < edge["story_order"]
            ):
                prior["end_chapter_id"] = edge.get("start_chapter_id")
        previous[key] = edge


def projection(view, rows, changes, *, pairs, partial=False):
    from .changes import replay
    from .diagnostics import compare
    from .disputes import reconcile_disputes

    lib = Library(
        view,
        reconcile(rows, pairs),
        [],
        {name: {} for name in BUCKET.values()},
        [view.reference_gap] if view.reference_gap else [],
        [],
        [],
    )
    current = view.versions
    for change in changes:
        requirements = change.get("dependencies", []) + change["fields"].get("evidence", [])
        if all(current.get(e["chapter_id"]) == e["version"] for e in requirements):
            lib.changes.append(change)
        else:
            lib.retire(change)
    owners = fold_people(lib)
    reconcile_disputes(lib, owners)
    automatic(lib, owners)
    replay(lib, owners, alerts=False)
    phases(lib.bucket("relation").values())
    compare(lib)
    replay(lib, owners, alerts=True)
    if lib.history and not partial:
        lib.gaps.append(f"有 {len(lib.history)} 条作者标记的原稿或关联对象已变化，已移至历史待核。")
    return lib
