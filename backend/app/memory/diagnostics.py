"""Linear scans over concrete witnesses, with separate counterexamples and unknowns."""

import re
from collections import defaultdict
from typing import NamedTuple

from .attribution import framing
from .line_plan import explicit_change, intention
from .local import day_number
from .objects import linked_night
from .projection import anchors


def evidence(records):
    return anchors(e for record in records for e in record.get("evidence", []))


def flag(lib, category, title, summary, support, counter=(), reason="", scope_id=None):
    quotes = evidence(support)
    against = evidence(counter)
    if not quotes:
        return
    key = lib.key("alert", category, title, [r["id"] for r in [*support, *counter]])
    lib.bucket("alerts")[key] = {
        "id": key,
        "kind": category,
        "title": title,
        "summary": summary,
        "evidence": quotes,
        "counter": against,
        "reason": reason,
        "chapter_id": quotes[-1]["chapter_id"],
        "source": "comparison",
        "scope_id": scope_id,
    }


def world(lib):
    states = defaultdict(list)
    rules = []
    for item in lib.bucket("world").values():
        if item["kind"] == "rule":
            rules.append(item)
        elif item["kind"] == "object":
            states[item["scope_id"]].append(item)
        if item.get("due") is not None:
            due = item["due"]
            low = item.get("earliest", item.get("story_order"))
            high = item.get("latest", item.get("story_order"))
            if low is not None and low > due:
                flag(
                    lib,
                    "doubt",
                    "核对书内期限 · " + item["title"],
                    f"可确定的最早时间为第 {low} 天，已晚于第 {due} 天。需核对起算点和例外。",
                    [item],
                )
            elif high is None or high > due:
                flag(
                    lib,
                    "doubt",
                    "时间区间待核 · " + item["title"],
                    "事件时间有不确定区间，无法认定必然超期。",
                    [item],
                )
    original = {r["id"]: r for r in lib.rows if r["kind"] == "object"}
    for chain in states.values():
        object_history(lib, chain, rules, original)


def story_day(event):
    day = event.get("story_order")
    if event.get("earliest", day) == event.get("latest", day) == day:
        return day
    return None


class ObjectReference(NamedTuple):
    # Empty scope is a bare noun. None means that identity is unresolved.
    scope: str | None
    unique: bool = False
    continuing: bool = False


CLASSIFIER = r"[枚块柄只张个件面盏方口本把座对套]"
UNIQUE = re.compile(rf"唯一(?:的)?(?:[这那]?一?{CLASSIFIER})?$")
INDEFINITE = re.compile(rf"(?:[一二三四五六七八九十两几数0-9]+|另){CLASSIFIER}$")


def object_reference(item, source):
    """Use the noun phrase of this assertion, never arbitrary words elsewhere in evidence."""
    unknown = ObjectReference(None)
    if (
        not item["evidence"]
        or item.get("quantity", 1) != 1
        or item.get("condition")
        or item.get("exception")
    ):
        return unknown
    witness = item["evidence"][0]
    before, quote, after = framing(witness, item["source"])
    if source["evidence"][0] == witness:
        before = source.get("sentence_prefix", before)
        after = source.get("sentence_suffix", after)
    if before is None or after is None:
        return unknown
    title = item["title"]
    sentence = before + quote + after
    if sentence.count(title) != 1:
        return unknown
    prefix, suffix = sentence.split(title)
    clauses = re.split(r"[，,。：:；;！？!?]", prefix)
    lead = re.split(r"把|将|(?:摔碎|击碎|砸碎|烧毁|毁掉|焚毁|销毁)了?", clauses[-1])[-1].strip()
    lead = re.sub(r"^第[零一二三四五六七八九十百两0-9]+[天日]", "", lead)
    unique = UNIQUE.search(lead)
    if unique:
        lead = lead[: unique.start()]
    elif "唯一" in lead or INDEFINITE.search(lead):
        return unknown
    pointer = re.search(rf"(?:这|那|同一|原来那|此前那){CLASSIFIER}?$", lead)
    if pointer:
        lead = lead[: pointer.start()]
    scope = lead.removesuffix("的")
    # A detached place phrase can still limit “唯一” to one room or one household.
    if not scope and len(clauses) > 1 and re.search(r"(?:里|内|中|上|家|院|府|库)$", clauses[-2]):
        scope = clauses[-2].removeprefix("在")
    owner = item.get("owner")
    if owner and scope and owner not in scope:
        return unknown
    if re.search(r"^(?:他|她|它|某|别人|另一|自己|本人)|同名|新买|新制|新换|仿制|复制|赝品", scope):
        return unknown
    continuing = bool(pointer or re.match(r"仍|依旧|依然|一直", suffix))
    return ObjectReference(scope or owner or "", bool(unique), continuing)


def object_claims(chain, original):
    """A short model excerpt and its enclosing local claim are one witness."""
    claims = {}
    refs = {}
    for item in chain:
        key = item["id"]
        source = original[key]
        ref = object_reference(item, source)
        # Only collapse the same state at the same position of this edition.
        # Unknown frames and author edits retain their independent evidence.
        occurrence = key
        prefix = source.get("sentence_prefix")
        if prefix is not None and not item.get("author_corrected"):
            quote = item["evidence"][0]
            occurrence = (
                quote["chapter_id"],
                quote["version"],
                quote["paragraph_id"],
                quote["start"] - len(prefix),
                item.get("state"),
                item.get("modality"),
                story_day(item),
            )
        if occurrence in claims:
            previous = claims[occurrence]["id"]
            prior = refs[previous]
            scopes = {prior.scope, ref.scope} - {""}
            if None in scopes or len(scopes) > 1:
                refs[previous] = ObjectReference(None)
            elif scopes:
                refs[previous] = prior._replace(scope=next(iter(scopes)))
            continue
        claims[occurrence] = item
        refs[key] = ref
    return list(claims.values()), refs


def object_witness(item, original):
    passage = original[item["id"]].get("object_passage")
    if not passage or item.get("author_corrected"):
        return item
    return dict(item, evidence=[passage])


def same_night(first, last, original):
    """Require both a personal retrospective reference and independent calendar evidence."""
    if first.get("author_corrected") or last.get("author_corrected"):
        return False
    prior, current = original[first["id"]], original[last["id"]]
    return current.get("personal") and linked_night(
        prior.get("object_frame"),
        current.get("object_frame"),
        current.get("recalled_damage"),
        day_number,
    )


def object_history(lib, chain, rules, original):
    """Use only exact story days to establish order. Keep narrative anchors intact."""
    # A quotation of an earlier state is not a second event or a repair.
    # The matching verdict, when visible, qualifies the original witness.
    chain = [item for item in chain if not original[item["id"]].get("chapter_reference")]
    if not chain:
        return
    title = chain[0]["title"]
    relevant = [
        rule
        for rule in rules
        if title in rule["summary"] or any(title in e["quote"] for e in rule["evidence"])
    ]
    chain, refs = object_claims(chain, original)
    uncertain = [r for r in chain if r.get("modality") != "fact"]
    facts = [r for r in chain if r.get("modality") == "fact" and r.get("state")]
    sequence = {r["id"]: i for i, r in enumerate(facts)}
    repairs = [r for r in facts if r["state"] == "restored"]
    scopes = {ref.scope for ref in refs.values() if ref.scope}
    if len(scopes) == 1:
        # “城里唯一的铜锁…铜锁仍然完好” can continue the sole named chain.
        for key, ref in refs.items():
            if ref.scope == "" and ref.continuing:
                refs[key] = ref._replace(scope=next(iter(scopes)))

    def applicable(records, scope):
        if not scope:
            return records
        return [r for r in records if refs[r["id"]].scope in {scope, "", None}]

    # One chronological scan for established days, plus the written order
    # for pairs involving an unknown day. Never sort an unknown into a date.
    dated = [r for r in facts if story_day(r) is not None]
    priority = {"destroyed": 0, "intact": 1, "restored": 2}
    dated.sort(key=lambda r: (story_day(r), priority.get(r["state"], 3)))
    for events, known in ((dated, True), (facts, False)):
        destroyed = {}
        kept = None
        for item in events:
            current = refs[item["id"]]
            scope = current.scope
            if item["state"] == "原样收存":
                kept = item
            elif item["state"] in {"destroyed", "restored", "transferred"}:
                kept = None
            elif (
                kept
                and not known
                and not destroyed
                and item["state"] == "intact"
                and same_night(kept, item, original)
            ):
                alternatives = [*uncertain, *relevant, *repairs]
                flag(
                    lib,
                    "doubt" if alternatives else "conflict",
                    title + " · 原样收好与回述毁坏抵触",
                    "前文写原样收好，次日却说昨晚亲手毁坏了这件物品，眼下仍完好。请核对收好后是否又有变化。",
                    [object_witness(kept, original), object_witness(item, original)],
                    alternatives,
                    "同一人物、相邻日期及当下状态共同指向这次回述。",
                )
            if item["state"] == "destroyed":
                destroyed.pop(scope, None)
                destroyed[scope] = item
                continue
            if not destroyed:
                continue
            # An interleaved namesake cannot replace the matching witness.
            destruction = destroyed.get(scope) or next(reversed(destroyed.values()))
            prior = refs[destruction["id"]]
            same_scope = scope is not None and scope == prior.scope
            if item["state"] == "restored":
                if (same_scope or (scope == "" and len(destroyed) == 1)) and (
                    not known or story_day(destruction) < story_day(item)
                ):
                    destroyed.pop(prior.scope)
                continue
            if item["state"] != "intact":
                continue
            first, last = story_day(destruction), story_day(item)
            if not known and first is not None and last is not None:
                continue
            before, after = sequence[destruction["id"]], sequence[item["id"]]

            pair_scope = scope if same_scope else None
            possible_repairs = applicable(repairs, pair_scope)
            if any(
                story_day(r) is None and before < sequence[r["id"]] < after
                for r in possible_repairs
            ):
                continue
            ordered = known and first < last
            alternatives = [
                *applicable(uncertain, pair_scope),
                *relevant,
                # A dated repair with an unresolved owner could explain the
                # discrepancy even when it cannot clear a particular chain.
                *(
                    r
                    for r in possible_repairs
                    if (day := story_day(r)) in {None, first, last}
                    or (ordered and first < day < last)
                ),
            ]
            unique = same_scope and (prior.unique or current.unique)
            linked = same_night(destruction, item, original)
            confirmed = (ordered and unique or linked) and not alternatives
            description = (
                "前文写物件已毁坏，次日又回指昨晚亲手毁坏的同一件物品，眼下却完好。"
                if linked
                else f"按故事日，第 {first} 天写毁坏，第 {last} 天写完好。"
                if ordered
                else "两处分别写毁坏和完好，先后仍需核实。"
            )
            flag(
                lib,
                "conflict" if confirmed else "doubt",
                title + " · 毁坏后又完好" if ordered or linked else title + " · 毁坏与完好待核",
                description + "请对照是否同一件、有无修复、复制或例外。",
                [object_witness(destruction, original), object_witness(item, original)],
                alternatives,
                "同一人物、相邻日期及回述共同指向先前的毁坏。"
                if linked and confirmed
                else "明确了唯一性和先后。"
                if confirmed
                else "同名、行文先后或未核例外不足以单独证明穿帮。",
            )


def lines(lib, order):
    outline = lib.view.profile.get("outline", "")
    sentences = re.split("[。！；;\n]", outline) if outline else ()
    states = {
        c["id"]: c
        for c in lib.changes
        if c["kind"] == "thread" and "state" in c["fields"] and c not in lib.history
    }
    for thread in lib.bucket("thread").values():
        events = thread["events"]
        events.sort(key=lambda e: order.get(e.get("chapter_id"), -1))
        if not events:
            continue
        mentions = []
        last = None
        pause = None
        for event in events:
            kind = event["kind"]
            if kind == "pause":
                pause = event
                mentions = []
            elif kind == "mention":
                mentions.append(event)
            else:
                if kind in {"consequence", "payoff"} and not last:
                    flag(
                        lib,
                        "doubt",
                        thread["title"] + " · 回查中间行动",
                        "先见到结果，尚未定位使结果成立的行动或消息。请核对是否有意省略或稍后补叙。",
                        [*mentions, event],
                        scope_id=thread["id"],
                    )
                pause = None
                last = event
                mentions = []
        plan, basis = intention(sentences, thread["title"], lib.view)
        edit = states.get(thread["id"])
        override = explicit_change(edit["fields"]["state"]) if edit else None
        if edit and override and (at := edit.get("state_at")):
            latest = pause or last
            if latest and order.get(latest.get("chapter_id"), -1) > order.get(at, -1):
                override = edit = None
        if not edit:
            thread["state"] = (
                "暂停" if pause else "已兑现" if last and last["kind"] == "payoff" else "待核"
            )
        references = ([pause or last] if pause or last else []) + mentions
        resumed = (
            last
            and last["kind"] == "action"
            and any(explicit_change(e["quote"]) == "resume" for e in last["evidence"])
        )
        planned = plan == "pause" and not resumed
        if override == "pause" or (not override and (pause or planned)):
            reason = (
                "作者将本线标为暂停。"
                if override == "pause"
                else "正文事件记录了暂停。"
                if pause
                else f"大纲安排为“{basis}”。计划与正文进展需分开核对。"
            )
            flag(
                lib,
                "plan",
                thread["title"] + " · 有暂停依据",
                "恢复时读者可能需要重新辨认此前的承诺，仅凭间隔不足以认定遗忘。",
                references,
                scope_id=thread["id"],
                reason=reason,
            )
        elif len(mentions) >= 2:
            reason = "核对实质变化及有意的留白，仅限列出的场景。"
            if plan == "unknown":
                reason += "大纲未明确暂停的适用范围或条件，请核对本段安排。"
            elif plan == "resume":
                reason += f"大纲安排为“{basis}”，实际变化以正文为准。"
            flag(
                lib,
                "doubt",
                thread["title"] + " · 多次提及后发生了什么",
                "这几处重申目标，尚未查到新的选择、信息或代价。若读者已明白目标，再提可能只延长等待；也可核对情绪是否在加深。",
                references,
                scope_id=thread["id"],
                reason=reason,
            )
        elif plan == "unknown":
            flag(
                lib,
                "doubt",
                thread["title"] + " · 计划范围待核",
                "目前无法确认暂停或恢复安排是否适用于这些场景。",
                references,
                scope_id=thread["id"],
                reason=f"请核对大纲中“{basis}”的适用范围。",
            )
        if thread.get("source") != "author" and events[-1].get("source") == "author":
            thread["summary"] = events[-1]["summary"]
    for h in lib.bucket("hook").values():
        planned = h.get("planned_chapter_id")
        if h["reminder"] != "normal" or h["state"] == "paid":
            continue
        if planned and order.get(planned, len(order)) < len(order) - 1:
            flag(
                lib,
                "plan",
                h["title"] + " · 已过拟回收章",
                "已过作者指定的回收位置，现有证据尚未标明全部兑现。请核对是否继续留白。",
                [h],
                reason="仅对照章节计划，不把章节数当作故事时间。",
            )


def choices(lib, volumes):
    cases = defaultdict(list)
    contacts = defaultdict(list)
    by_id = {}
    for person in lib.bucket("person").values():
        for name in [person["name"], *person["aliases"]]:
            by_id.setdefault(name, []).append(person)

    def canonical(name):
        matches = by_id.get(name, [])
        return matches[0]["name"] if len(matches) == 1 else name

    for row in lib.bucket("events").values():
        if row["kind"] not in {"choice", "contact"}:
            continue
        people = {canonical(p) for p in row.get("people", [])}
        if row.get("executor"):
            people.add(canonical(row["executor"]))
        if row.get("decider"):
            people.add(canonical(row["decider"]))
        if row["kind"] == "choice":
            for p in sorted(people):
                cases[p].append(row)
        else:
            # Keep the actual encounter even when the old form of address is absent.
            contacts[tuple(sorted(people))].append(row)
    for person, group in cases.items():
        observed = []
        self_chosen = []
        others = []
        unknown = []
        no_chance = []
        decisions = {}
        for row in group:
            who = canonical(row.get("decider"))
            if row.get("opportunity") == "none":
                no_chance.append(row)
                continue
            if not who or not row["evidence"] or row.get("state") in {"uncertain", "mention"}:
                unknown.append(row)
                continue
            # A shorter model quote can overlap the local witness. They are
            # one decision, even when the two records have different IDs.
            first = row["evidence"][0]
            key = (first["chapter_id"], first["version"], first["paragraph_id"], who)
            end = decisions.get(key, -1)
            decisions[key] = max(end, first["end"])
            if first["start"] < end:
                continue
            if who == person:
                self_chosen.append(row)
            else:
                others.append(row)
                if canonical(row.get("executor")) == person:
                    observed.append(row)
        if len(others) < 2 and not (self_chosen and others):
            continue
        book_volumes = {volumes.get(r.get("chapter_id")) for r in [*others, *self_chosen]}
        label = "跨卷选择" if len(book_volumes) > 1 else "选择与执行"
        decision_names = "、".join(dict.fromkeys(canonical(r["decider"]) for r in others))
        effect = (
            f"这些场景中由{decision_names}作决定。能定位{person}执行的有 {len(observed)} 处。"
            "若此处要写其独立承担，读者可能只看见执行，难以看见取舍。"
        )
        if self_chosen:
            effect += f"另有 {len(self_chosen)} 处由{person}决断，不能概括成一直被动；要核对行动前后和揭示时点。"
        reason = (
            f"需核对当时能否拒绝及谁付出代价。另有 {len(unknown)} 处不明、"
            f"{len(no_chance)} 处没有选择机会，均不算被动。"
        )
        flag(lib, "personality", f"{person} · {label}", effect, others, self_chosen, reason)
        for profile in by_id.get(person, []):
            if profile["name"] == person:
                profile["analysis"].append(next(reversed(lib.bucket("alerts").values())))
    for people, group in contacts.items():
        if len(people) < 2:
            continue
        earlier = next((i for i, r in enumerate(group) if r.get("address")), None)
        if earlier is None:
            continue
        later = group[earlier + 1 :]
        omitted = [r for r in later if not r.get("address") and r.get("opportunity") != "none"]
        if omitted:
            flag(
                lib,
                "personality",
                "与".join(people) + " · 称呼变化",
                f"前文曾称“{group[earlier]['address']}”，后列 {len(omitted)} 处接触未定位同样称呼。"
                "礼数可能仍在，亲近感却有变化。也须核对是否转为远景或间接叙述。",
                [group[earlier], *omitted],
                [r for r in later if r.get("address")],
            )


def plan_appearances(lib):
    from .local import day_number

    outline = lib.view.profile.get("outline", "")
    if not outline:
        return
    mentions = defaultdict(list)
    for row in lib.rows:
        if row["kind"] == "person":
            mentions[(row["chapter_id"], row["name"])].append(row)
    for sentence in re.split("[。！？\n]", outline):
        target = re.search(r"第([0-9一二三四五六七八九十]+)章", sentence)
        if not target or not re.search("出场|登场|现身|露面", sentence):
            continue
        number = day_number("第" + target[1] + "天")
        if not number or number > len(lib.view.chapters):
            continue
        cid = lib.view.chapters[number - 1]["id"]
        for person in lib.bucket("person").values():
            labels = [person["name"], *person["aliases"]]
            if not any(label in sentence for label in labels):
                continue
            rows = [row for label in labels for row in mentions.get((cid, label), ())]
            if rows and all(row.get("state") in {"recall", "mention"} for row in rows):
                flag(
                    lib,
                    "plan",
                    person["name"] + " · 计划出场待核",
                    f"大纲安排在目录第 {number} 章出场。原句只定位到提及或回忆，请核对是否已有当场行动。",
                    rows,
                    reason="此项仅对照作者大纲，不能据此认定穿帮。",
                    scope_id=person["id"],
                )


def compare(lib):
    order = {c["id"]: i for i, c in enumerate(lib.view.chapters)}
    world(lib)
    lines(lib, order)
    plan_appearances(lib)
    choices(lib, {c["id"]: c["volume_id"] for c in lib.view.chapters})
