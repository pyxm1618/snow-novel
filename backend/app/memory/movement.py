"""Direct object movements and inferred search candidates. No changes to character knowledge."""

import re
from collections import defaultdict

from .objects import COMPETING, DETERMINER, MARK, NOUN, SHIFT, UNIT

PLACEMENT = re.compile(
    rf"(?:把|将)(?:(?P<unique>[\u3400-\u9fff]{{0,6}}?唯一的?)(?:一?{UNIT})?|{DETERMINER})"
    rf"(?P<name>{NOUN})(?:塞进|塞入|藏进|藏入|放进|放入|锁进|锁入|装进|装入)了?"
    r"(?P<where>[\u3400-\u9fff]{2,16})(?=[，,。；;！!？?]|$)"
)
CARRY = re.compile(
    rf"(?:^|[，,])(?P<who>他|她|[\u3400-\u9fff]{{2,4}}?)(?:把|将){DETERMINER}(?P<name>{NOUN})"
    r"(?:揣进|揣入|收入|收进|放进|放入|塞进|塞入)了?(?P<where>怀里|怀中|衣袋|内袋|袖中|袖里|口袋里?)(?=[，,。；;！!？?]|$)"
)
ACCESS = re.compile(
    r"(?:^|[，,。；;])(?P<actor>[\u3400-\u9fff]{2,4}?)(?:独自|单独|独个儿|一个人)"
    r"(?:爬上|登上|走进|钻进|来到|进入|潜入|赶到|回到)(?P<place>[\u3400-\u9fff]{2,8})[，,]"
    r"(?:拧开|打开|掀开|揭开|撬开|推开|拉开|翻开|卸下)(?:了)?(?:那[个只口扇])?"
    r"(?P<container>[\u3400-\u9fff]{2,8})[。；;]"
    r"(?P<who>[他她])(?:看清|看见|看到|瞧见|瞧清|辨出|摸到)(?:了)?"
    r"(?P<feature>[\u3400-\u9fff]{1,5}?)(?:面|身|背|沿|底|把|柄|上|侧|口|盖)"
    r"[^，,。；;]{0,15}[，,](?:认出|认得|确认|辨认出|辨明)[^，,。；;]{0,12}[。；;]$"
)


def movements(text, lead):
    if "把" not in text and "将" not in text:
        return
    carries = {m.start("name"): m for m in CARRY.finditer(text)}
    for match in PLACEMENT.finditer(text):
        if match.start("name") in carries or len(match["name"]) < 2:
            continue
        record = {"name": match["name"], "after": match["where"]}
        place, _, container = match["where"].partition("的")
        if len(place) >= 2 and len(container) >= 2:
            record["placement"] = [place, container]
            record["sole_object"] = bool(match["unique"])
        yield record
    for carry in carries.values():
        name, who = carry["name"], carry["who"]
        record = {"name": name}
        if who in {"他", "她"}:
            match = ACCESS.search(lead)
            if (
                not match
                or match["who"] != who
                or match["feature"] != name
                or MARK.search(lead)
                or SHIFT.search(lead)
                or COMPETING.search(lead)
                or re.search("错认|误认|仿品|假冒|伪造|假[的货]|冒牌|误以为", lead)
            ):
                continue
            who = match["actor"]
            record.update(
                after=f"收在{carry['where']}，携带人可能是{who}",
                retrieval=[match["place"], match["container"]],
                lead_length=len(lead),
                reason=f"据同段独自到场、辨认和携带动作推测由{who}携带，物件全称仍待核。",
            )
        elif len(name) >= 2:
            record["after"] = f"{who}携带，收在{carry['where']}"
        else:
            continue
        yield record


def related_movements(lib, query):
    """Use only available observation rows, never the unfiltered book or an alias merge."""
    if len(query) < 2 or len(query) > 8:
        return {}
    origins = defaultdict(set)
    carried = {}
    for row in lib.rows:
        if not (row.get("placement") or row.get("retrieval")) or row.get("modality") != "fact":
            continue
        projected = lib.bucket("world").get(row["id"])
        if not projected or projected.get("author_corrected"):
            continue
        name = row["name"]
        if not query.endswith(name[-1]):
            continue
        if row.get("placement"):
            place, box = row["placement"]
            for i in range(len(box) - 1):
                origins[name[-1], place, box[i:]].add((name, row["sole_object"]))
        elif query.endswith(name) and query != name:
            place, box = row["retrieval"]
            if origins[name[-1], place, box] == {(query, True)}:
                witness = row["object_passage"]
                carried[witness["chapter_id"], witness["paragraph_id"]] = witness
    return carried
