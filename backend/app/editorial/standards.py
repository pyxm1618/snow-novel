"""Resolve author-approved criteria separately from optional, local reading suggestions."""

import re

from fastapi import HTTPException

from app.schemas import SavedStandard

from .policy import digest

UNKNOWN = {"未知", "未定", "待定", "还没想好", "未指定"}


def role_key(person):
    return (person["kind"], person["id"]) if person else None


async def available_people(ctx, name):
    """Names narrow the list. Only an explicitly selected book-local identity binds a rule."""
    if not name:
        return []
    from app.memory.library import load
    from app.memory.store import window

    people = {}
    for item in ctx.book.profile.get("standards", []):
        p = item.get("person")
        if p and p["kind"] == "author" and p["name"] == name:
            people[role_key(p)] = p
    library = await load(ctx, await window(ctx))
    for p in library.bucket("person").values():
        if p["name"] != name or p.get("ambiguous"):
            continue
        target = {
            "kind": "memory",
            "id": p["id"],
            "name": p["name"],
            "label": p.get("faction") or "人物档案",
        }
        people[role_key(target)] = target
    return list(people.values())


async def validate_identity(ctx, person, choices=None):
    if not person:
        return
    raw = person.model_dump(mode="json")
    if person.kind == "memory":
        if choices is None:
            choices = await available_people(ctx, person.name)
        if raw not in choices:
            raise HTTPException(409, "人物身份或所属资料已变更，请重新选择人物")
    else:
        for item in ctx.book.profile.get("standards", []):
            old = item.get("person")
            if role_key(old) == role_key(raw) and old != raw:
                raise HTTPException(409, "此人物标识已有其他姓名或区分说明，请重新选择")


async def versioned_profile(ctx, profile):
    """Preserve stored rules on older clients. Only the server stamps their version."""
    result = profile.model_dump(mode="json")
    previous = ctx.book.profile.get("standards", [])
    if profile.standards is None:
        if previous:
            result["standards"] = previous
        return result
    old = {SavedStandard.model_validate(item).key(): item for item in previous}
    checked = set()
    for item, row in zip(profile.standards, result["standards"], strict=True):
        known = old.get(item.key())
        row["version"] = known["version"] if known else 1
        if row != known:
            key = role_key(row["person"])
            if item.person and key not in checked:
                await validate_identity(ctx, item.person)
                checked.add(key)
            row["version"] = ctx.book.profile_version + 1
    return result


def standard_id(route, name, person=None):
    binding = [route, name]
    if person:
        binding.extend(role_key(person))
    return "criterion." + digest(binding)[:24]


def definition(name, question, positive, negative, basic, strong, exceptional):
    return {
        "dimension": name,
        "question": question,
        "positive_signs": positive,
        "negative_signs": negative,
        "anchors": {"6": basic, "8": strong, "10": exceptional},
    }


def natural_standard(name):
    """Draft a testable question, never a conclusion about how the author performed."""
    if any(token in name for token in ("反派", "动机", "犯蠢", "智力", "决策", "选择")):
        return definition(
            name,
            f"围绕「{name}」，当事人行动前知道什么，有哪些已写明的可行选择？",
            "已收到的消息、误信、利益冲突或代价足以解释选择。",
            "只凭读者后来得知的真相指责角色，或行动与已知可行方案冲突且无解释。",
            "能从当时已知信息解释行动",
            "选择在不同利益和代价之间形成可辨的取舍",
            "另一可行选择的代价也清晰，当前决定体现难以替代的人物逻辑",
        )
    if any(token in name for token in ("悬疑", "谜面", "线索", "铺垫", "伏笔")):
        return definition(
            name,
            "首次读到这里时能看到哪些线索，哪些解释仍然成立？",
            "线索先于结论出现，不同解释各有正文依据。",
            "解答依赖此前不可见的信息，或关键疑问被提前说破。",
            "问题明确且有可追踪的线索",
            "不同解释随新线索自然收窄",
            "揭晓后重读能看见早已成立的因果，首次阅读仍有公平的意外",
        )
    if any(token in name for token in ("卷末", "揭晓", "收束", "结局", "兑现")):
        return definition(
            name,
            "先前承诺在何处得到回应，答案改变了谁的处境？",
            "回应可以追溯到先前铺设的条件，并引发新的选择。",
            "只有宣布答案，没有可回查的铺垫或对当事人的影响。",
            "核心问题已有可定位的回应",
            "回应改变后续选择或代价",
            "同一处回应同时改写前文含义和人物处境，难以用直接交代替代",
        )
    if any(token in name for token in ("追更", "追读", "连载", "翻页")):
        return definition(
            name,
            "本次阅读回应了什么期待，读者有何具体理由继续读？",
            "人物的选择或代价推动下一个有意义的问题。",
            "只延迟答案，风险和可选行动都没有变化。",
            "能指出继续阅读的具体疑问",
            "本段既兑现一项承诺又产生新期待",
            "追读理由来自人物不可逆的选择，无法由任意断章替代",
        )
    if any(token in name for token in ("叙述距离", "视角", "听觉")):
        return definition(
            name,
            "谁能感知这段信息，亲历、转述和推断能否分清？",
            "叙述贴近当事人所见所闻，距离改变时有可辨的提示。",
            "未经说明跳入旁人意识，或把猜测说成亲历。",
            "能辨别感知者与信息来源",
            "距离变化能调节读者掌握的信息",
            "视角限制同时塑造人物和悬念，换个观察位置就失去主要效果",
        )
    if name == "文学完成度":
        return definition(
            name,
            "哪些动作、叙述顺序或留白改变了阅读体验？",
            "可指出具体措辞或动作如何改变读者对人物和处境的理解。",
            "抽象评价替代可感知的经历，或段落反复表达相同信息。",
            "段落能完成基本叙事任务",
            "叙事选择带来清楚可辨的表达效果",
            "措辞、节奏与人物处境不可拆分，替换后主要效果会消失",
        )
    return definition(
        name,
        f"哪些原句支持或削弱「{name}」，适用条件是什么？",
        f"能指出「{name}」在具体动作、前后变化或读者感受中的表现。",
        "相邻原文提供相反信息，或只能引用目标说明而无实际表现。",
        f"有原句说明「{name}」的基本作用",
        f"能具体解释「{name}」带来的独特变化",
        f"结合反例仍能说明为何「{name}」的效果难以替代",
    )


def goal_parts(goal, version, choice, source):
    """Preserve the original for history. Only the effective goal is used to review."""
    effect, checks, original_checks = [], [], []
    for clause in re.split(r"[，,；;。\n]+", goal):
        clause = clause.strip()
        if not clause or clause in UNKNOWN:
            continue
        if re.search(r"(?:是否|能否|有没有|只查|核对|检查|[？?])", clause):
            checks.append(clause)
            original_checks.append(clause)
        elif re.search(r"(?:追读|翻页|追更)", clause) and effect:
            checks.append("读者在这里有什么具体理由继续读下去？")
            original_checks.append(clause)
        else:
            effect.append(clause)

    def part(suggested, value):
        if value is not None:
            return {"text": value.strip(), "source": "author" if value.strip() else "removed"}
        return {"text": suggested, "source": "suggested" if suggested else "unknown"}

    selected_effect = choice.effect if choice else None
    selected_check = choice.check if choice else None
    if selected_effect is None and selected_check is None:
        effective = goal if effect or checks else ""
    else:
        # Keeping one side must retain its actual wording, never a generated suggestion.
        parts = [
            selected_effect.strip() if selected_effect is not None else "，".join(effect),
            selected_check.strip() if selected_check is not None else "，".join(original_checks),
        ]
        effective = "，".join(value for value in parts if value)
    if len(effective) > 4000:
        raise HTTPException(422, "本次生效的阅读效果与核查问题合计超过 4000 字，请缩短")
    return {
        "original": goal,
        "effective": effective,
        "profile_version": version,
        "source": source,
        "effect": part("，".join(effect), selected_effect),
        "check": part("；".join(checks), selected_check),
    }


def suggestions(req, profile, goal):
    """Optional suggestions cite only information the author actually supplied."""
    items = []

    def add(name, reason, question=None):
        item = natural_standard(name)
        if question:
            item["question"] = question
        items.append({**item, "reason": reason})

    chapter = req.chapter_type.strip()
    if chapter and chapter not in UNKNOWN:
        add(f"{chapter}的作用", f"章型 · {chapter}")
    if req.scope == "character" and req.subject.strip():
        add("人物选择", f"人物 · {req.subject.strip()}")
    genre = profile.get("genre", "").strip()
    if genre and genre not in UNKNOWN:
        add(f"{genre[:70]}的阅读期待", "题材 · " + genre[:100])
    audience = profile.get("audience", "").strip()
    if audience and audience not in UNKNOWN:
        add(
            "目标读者的进入门槛",
            "读者 · " + audience[:100],
            f"面向{audience[:100]}，哪些必要信息已写清，哪些需要额外背景才能理解？",
        )
    platform = profile.get("platform", "").strip()
    if platform and platform not in UNKNOWN:
        add(
            "连载衔接",
            "发布背景 · " + platform[:100],
            f"计划在{platform[:100]}连载，隔次阅读时哪些原文能接回上次的期待？不推定平台规则。",
        )
    if goal.strip() and goal.strip() not in UNKNOWN:
        # This question can be saved and reused after the goal changes. Only
        # the live recommendation and frozen goal assessment quote its text.
        add(
            "追读动力" if any(k in goal for k in ("追更", "追读", "翻页")) else "创作意图的表现",
            "本次目标 · " + goal[:90],
            "对照本次生效的创作目标，原文已提供哪些可观察的变化，还欠缺什么？",
        )
    return items


def resolve_standards(req, catalog, goal, selection):
    """An explicit text list selects the entire set. Item edits override only their names."""
    options = req.standard_options
    profile = catalog["profile"]
    version = catalog["profile_version"]
    person = options.person.model_dump(mode="json") if options and options.person else None
    if person and (req.scope != "character" or person["name"] != req.subject.strip()):
        raise HTTPException(422, "人物标准必须绑定本次选择的人物")
    if req.mode == "reader":
        return {
            "criteria": [],
            "criteria_source": "cleared",
            "standards": [],
            "changes": [],
            "inherited": [],
        }
    names = list(
        dict.fromkeys(t.strip() for t in profile.get("criteria", "").splitlines() if t.strip())
    )
    if selection is not None and len(set(selection)) != len(selection):
        raise HTTPException(422, "本次标准名称重复，请保留一项")

    def draft(name, source):
        return {
            **natural_standard(name),
            "source": source,
            "version": max(1, version) if source == "book" else 1,
        }

    book = {name: draft(name, "book") for name in names}
    stored = profile.get("standards", [])
    character = {}
    for saved in stored:
        target = saved.get("person")
        if not target:
            book[saved["dimension"]] = {**saved, "source": "book"}
        elif person and role_key(target) == role_key(person) and target["name"] == person["name"]:
            character[saved["dimension"]] = {**saved, "source": "character"}
    defaults = {**book, **character}
    current = (
        defaults.copy()
        if selection is None
        else {name: defaults.get(name) or draft(name, "run") for name in selection}
    )
    if options:
        for removed in options.removals:
            current.pop(removed, None)
        for edit in options.edits:
            prior = current.get(edit.dimension) or defaults.get(edit.dimension)
            current[edit.dimension] = {
                **edit.model_dump(),
                "source": "run",
                "version": prior["version"] + 1 if prior else 1,
            }
    if len(current) > 24:
        raise HTTPException(422, "本次最多选 24 条自定义标准，请精简后再试")
    changes = [
        {"dimension": name, "before": defaults.get(name), "after": current.get(name)}
        for name in dict.fromkeys([*defaults, *current])
        if defaults.get(name) != current.get(name)
    ]
    source = "character" if any(f["source"] == "character" for f in defaults.values()) else "book"
    if selection is not None or changes:
        source = "override" if current else "cleared"
    changes = [
        {"dimension": name, "before": book[name], "after": item}
        for name, item in character.items()
        if name in book
    ] + changes

    active = {}
    if req.mode == "full":
        active["文学完成度"] = draft("文学完成度", "default")
        if goal:
            active["作者意图达成"] = {
                **draft("作者意图达成", "default"),
                "question": f"从原文如何判断「{goal[:200]}」是否实现？目标说明本身不能作证。",
            }
    active.update(current)
    role = "focused" if req.mode == "focused" else "literary"
    entries = [(role, rule) for rule in active.values()]
    if req.mode == "full":
        entries.append(("commercial", draft("连载吸引力", "default")))
    frozen = []
    for route, item in entries:
        name = item["dimension"]
        subject = req.subject.strip() or "本次所选材料"
        if person:
            subject += " · " + person["label"]
        adapted = {
            **item,
            "route": route,
            "id": standard_id(route, name, person),
            "scope": req.scope,
            "applies_to": subject,
            "chapter_type": req.chapter_type,
        }
        if (
            req.chapter_type
            and req.chapter_type.strip() not in UNKNOWN
            and item["source"] == "default"
        ):
            stage = natural_standard(req.chapter_type)
            adapted["question"] = f"以{req.chapter_type}为章型，" + item["question"]
            if route == "literary" and name == "文学完成度":
                adapted["question"] += stage["question"]
                for field in ("positive_signs", "negative_signs", "anchors"):
                    adapted[field] = stage[field]
        frozen.append(adapted)
    return {
        "criteria": list(current),
        "criteria_source": source,
        "standards": frozen,
        "changes": changes,
        "inherited": list(defaults.values()),
    }
