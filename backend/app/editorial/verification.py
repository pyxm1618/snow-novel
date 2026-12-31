"""A second editor sees neutral questions, never a first editor's answer."""

from .policy import ModelFailure


def coordinates(e):
    return {k: e[k] for k in ("chapter_id", "version", "paragraph_id", "start", "end")}


def proposition(fact):
    # A proposition does not include whether it held or which sentence proved it.
    return {k: fact[k] for k in ("subject", "predicate", "object", "time", "channel")}


def known_evidence(finding):
    """Original citations and system checks both count as previously seen material."""
    known = finding["evidence"] + finding["counter"]
    if support := finding.get("checked_support"):
        known.append(support)
    return known


def fact_evidence(finding):
    """A system match only exists for one premise and one unrelated draft citation."""
    if support := finding.get("checked_support"):
        return [support]
    return finding["evidence"]


def blind_focus(report, target):
    """Private matching keys. Only neutral_questions builds the second editor's input."""
    named_grade = "finding_ids" in target
    ids = set(target["finding_ids"] if named_grade else [target["id"]])
    grades = [
        a
        for a in report["assessments"]
        if a["route"] == target["route"]
        and (a["id"] == target["id"] if named_grade else target["id"] in a["finding_ids"])
    ]
    questions = []
    origins = []
    for item in report["findings"]:
        if item["id"] not in ids:
            continue
        basis = report.get("basis", {}).get(item["id"])
        if not basis or item["route"] != target["route"]:
            continue
        origins.append(item["id"])
        questions.append(
            {
                "dimension": item["dimension"],
                "criterion_ids": [
                    grade["criterion_id"]
                    for grade in grades
                    if grade.get("criterion_id") and item["id"] in grade["finding_ids"]
                ],
                "perspective": basis["perspective"],
                "extent": basis["extent"],
                "objects": [proposition(f) for f in basis["facts"]],
                "anchors": [coordinates(e) for e in fact_evidence(item)],
                "cut": basis.get("cut"),
            }
        )
    return {
        "perspective": target["route"],
        "dimensions": [a["dimension"] for a in grades],
        "named_grade": named_grade,
        "questions": questions,
        "count": len(ids),
        "origins": origins,
    }


def neutral_questions(focus, scope, request):
    if not focus["questions"] or len(focus["questions"]) != focus["count"]:
        raise ModelFailure("另审缺少可核对的原题对象或证据锚点，原判保留")
    refs = {(r.chapter_id, r.version, r.paragraph_id): r for r in scope.context}
    tasks = []
    for item in focus["questions"]:
        ranges = []
        for anchor in item["anchors"]:
            row = refs.get((anchor["chapter_id"], anchor["version"], anchor["paragraph_id"]))
            if not row or anchor["start"] < row.start or anchor["end"] > row.end:
                raise ModelFailure("另审原题已越过可查范围，原判保留")
            ranges.append({"ref": row.ref, "start": anchor["start"], "end": anchor["end"]})
        # The first editor's label and even its subject, predicate and time
        # can contain conclusions. Only frozen criteria, enums and positions
        # belong here. Resolve all prose matching after the blind submission.
        cut = item["cut"]
        tasks.append(
            {
                "criterion_ids": item["criterion_ids"],
                "perspective": item["perspective"],
                "extent": item["extent"],
                "anchors": ranges,
                "cut": {k: cut[k] for k in ("ref", "start", "offset")} if cut else None,
            }
        )
    return {
        "route": focus["perspective"],
        "dimensions": focus["dimensions"],
        "scope": request.scope,
        "context": request.context,
        "questions": tasks,
        "end": {"ref": scope.target[-1].ref, "offset": scope.target[-1].end},
    }


def overlaps(a, b):
    return (
        all(a[k] == b[k] for k in ("chapter_id", "version", "paragraph_id"))
        and a["start"] < b["end"]
        and b["start"] < a["end"]
    )


def answers(question, opinion, basis):
    if basis["perspective"] != question["perspective"] or basis["extent"] != question["extent"]:
        return False
    if question["cut"] != basis.get("cut"):
        return False
    criteria = set(question["criterion_ids"])
    if criteria and not criteria.intersection(basis["criterion_ids"]):
        return False
    objects = [proposition(f) for f in basis["facts"]]
    if question["objects"]:
        # The same event may be disproved by testimony in a different paragraph.
        return all(key in objects for key in question["objects"])
    # A free reading without a fact or an anchored standard still needs a
    # matching topic as well as a shared location. Never supply that topic.
    if not criteria and question["dimension"] != opinion["dimension"]:
        return False
    return any(overlaps(a, e) for a in question["anchors"] for e in opinion["evidence"])


def verify_submission(focus, report):
    if report["gaps"] or not report["first_screen"]:
        raise ModelFailure(
            "另审未完成，保留原判。" + "。".join(report["gaps"] or ["缺少已核实判断"])
        )
    matched = {}
    for origin, question in zip(focus["origins"], focus["questions"], strict=True):
        matches = {
            op["id"]
            for op in report["findings"]
            if op["status"] == "verified" and answers(question, op, report["basis"][op["id"]])
        }
        covered = {c for key in matches for c in report["basis"][key]["criterion_ids"]}
        if not matches or not set(question["criterion_ids"]) <= covered:
            raise ModelFailure("另审没有核实原题的对象、视角、时间与维度，原判保留")
        if focus["named_grade"] and not any(
            a["dimension"] in focus["dimensions"]
            and a["criterion_id"] in question["criterion_ids"]
            and a["score"] is not None
            and matches.intersection(a["finding_ids"])
            for a in report["assessments"]
        ):
            raise ModelFailure("另审未提交所问评分的同题依据，原判保留")
        # Only the citations backing the matching facts are transferable.
        citations = []
        for op in report["findings"]:
            if op["id"] not in matches:
                continue
            facts = report["basis"][op["id"]]["facts"]
            for index, ref in enumerate(fact_evidence(op)):
                original_facts = [
                    n
                    for n, key in enumerate(question["objects"])
                    if any(proposition(f) == key and f["source"] == index for f in facts)
                ]
                if question["objects"]:
                    if not original_facts:
                        continue
                elif not any(overlaps(a, ref) for a in question["anchors"]):
                    continue
                citations.append({"source": op["id"], "evidence": ref, "facts": original_facts})
        if not citations:
            raise ModelFailure("另审原题没有可追溯的同题引文，原判保留")
        matched[origin] = citations
    return matched


def words_in_interval(reference, start, end):
    """Compare the omitted interval only. A punctuation edit belongs to another version."""
    from unicodedata import category

    text = reference["quote"][start - reference["start"] : end - reference["start"]]
    return any(not c.isspace() and not category(c).startswith("P") for c in text)


def same_passage(a, b):
    if not overlaps(a, b):
        return False
    if (a["start"], a["end"]) == (b["start"], b["end"]):
        return True
    return words_in_interval(a, max(a["start"], b["start"]), min(a["end"], b["end"]))


def additional_text(reference, known):
    """Remove all already cited ranges before testing for newly supplied content."""
    cursor = reference["start"]
    ranges = sorted((item["start"], item["end"]) for item in known if overlaps(item, reference))
    for left, right in ranges:
        if cursor < left and words_in_interval(reference, cursor, left):
            return True
        cursor = max(cursor, right)
    return cursor < reference["end"] and words_in_interval(reference, cursor, reference["end"])
