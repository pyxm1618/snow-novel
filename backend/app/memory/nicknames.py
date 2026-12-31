"""Only bind a childhood name when the narrator identifies its bearer."""

import re

from .actors import NAME, NON_SUBJECT, SKIP, plausible_actor

CHILD_NAME = r"(?:乳名|小名)"
DIRECT = re.compile(
    rf"^\s*(?:原来|其实)?(?P<owner>{NAME})(?:的)?{CHILD_NAME}"
    rf"(?:叫做|叫作?|是|为)[“「]?(?P<label>{NAME})[”」]?[。！!]?\s*$"
)
# Quoted speech here supplies only a vocative. Both the reply and the
# narrator's identification must belong to the same short passage.
CALL_REPLY = re.compile(
    r"[^“”「」。！？；，,]{0,16}?(?:叫|喊|唤)(?:道|了?一?声|了)?[：:]?"
    rf"[“「](?P<label>{NAME})[！!]?[”」][。，,！!]?\s*"
    rf"(?P<owner>{NAME})(?:便|就|立刻|随即)?(?:答应|应|回|答|回应)了?(?:一声|声)"
    r"(?:[，,](?P<action>(?:替|给|帮|继续|接着|随手|转身|低头|抬手)[^，,。！？；]{1,22}))?"
    r"[。，,！!]\s*"
    rf"(?:[他她](?:从小|自小|小时候)?(?:就|一直)?叫(?:这|那)个{CHILD_NAME}"
    rf"|[这那](?:正|就|原来)?是[他她](?:小时候)?的{CHILD_NAME})[。！!]\s*$"
)
# Bare descriptions and particles attached to a verb are not names,
# even when a complete description identifies someone in the scene.
UNNAMED = re.compile(
    r"^(?:[这那]|另[一有]|一[个位名旁]|旁边|旁观|别人|陌生|路过|有人|某[人个]|"
    r"少年|姑娘|男子|女子|老人|孩子|男孩|女孩|年轻人|小孩|身旁|人群)"
    r"|(?<=.)[和与跟](?=.)"
    r"|(?<=..)(?:说|称|道|喊|叫|问|着|替|帮|代|抢先|也|都|才|又|却|的|们)$"
)
UNRESOLVED = re.compile(
    r"^(?:一个|[个这那]|什么|谁|未知|不详|秘密|传言|误会|别人的)"
    r"|[吧吗呢么呀啊]$"
)
DOUBTFUL = re.compile(
    r"冒|假|骗|装|谎|自称|代[他她人]|代答|代回|误|错|替.*(?:应|答|回)|"
    r"听人说|听人讲|猜|以为|据|传闻|传言|也[应回答]|都[应回答]|并非|不|没|[？?]"
)


def childhood_alias(text, lead, report, modal):
    if "乳名" not in text and "小名" not in text:
        return
    match = DIRECT.search(text)
    if match:
        passage = text
    else:
        passage = lead + text
        match = CALL_REPLY.fullmatch(passage)
        if match and re.search("[喊唤叫说应答回对问称另他她]", match["action"] or ""):
            # A second speech act or a new referent breaks pronoun continuity.
            return
    if not match or report.search(passage) or modal.search(passage) or DOUBTFUL.search(passage):
        return
    owner, label = match["owner"], match["label"]
    if owner == label or NON_SUBJECT.fullmatch(owner) or UNNAMED.search(owner):
        return
    if UNRESOLVED.search(label):
        return
    if any(SKIP.match(n) or not plausible_actor(n) for n in (owner, label)):
        return
    return {
        "kind": "alias",
        "name": owner,
        "target": label,
        "category": "人物",
        "state": "explicit",
        # Negative offsets include the original adjacent sentences in the
        # anchor; the scope has already been clipped before extraction.
        "clause": (len(text) - len(passage), len(text)),
    }
