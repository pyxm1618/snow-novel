"""Determine who asserts an event, using only this chapter's visible edition."""

import re
from bisect import bisect_right

PAIRS = {"“": "”", "‘": "’", "「": "」", "『": "』", '"': '"'}
MARK = re.compile(r'[“”‘’「」『』"]')
MEDIUM = re.compile(
    r"信(?:件|函)?|纸|书页|日记|便条|档案|告示|碑文|记录|故事|小说|传记|童话|寓言|剧本|台词"
)
PLAN = re.compile(r"计划|大纲|草案|预案|设想|构想|打算|剧本")
CONTENT_LEAD = r"(?:[写说记读念讲问答]道|[写记印刻抄]着|(?:内容|原文|文字)如下)"
INTRODUCED = re.compile(CONTENT_LEAD + "$")
END_QUOTE = re.compile(r'[”’」』"]+[，,]')
DIRECT = re.compile(
    r"(?:亲眼(?:所见|看见)|眼前|事实|实情|实际情况|真相)(?:是|如下)?$|^第[一二三四五六七八九十0-9]+[天日]$"
)


def source_index(paragraphs, *, clipped=False):
    """Index outer quotation boundaries once, including nested or multiline dialogue."""
    stack = []
    spans = {}
    uncertain_from = None
    continued = {}
    pending = None
    for index, para in enumerate(paragraphs):
        text = para["text"]
        if not text.strip():
            continue
        if pending:
            continued[index] = pending
        pending = introduction(text.rstrip()[:-1]) if text.rstrip().endswith(("：", ":")) else None
        for mark in MARK.finditer(text):
            token = mark[0]
            if stack and token == stack[-1][0]:
                _, start = stack.pop()
                spans[start] = (index, mark.end())
            elif token in PAIRS:
                start = index, mark.start()
                stack.append((PAIRS[token], start))
                # An orphaned opener still qualifies its own paragraph.
                spans[start] = (index + 1, 0)

    for _, (index, offset) in stack:
        # A clipped chapter may simply not have reached the closing mark.
        # A letter or other explicit introduction also needs independent
        # verification, unless the next paragraph repeats the opening mark.
        text = paragraphs[index]["text"]
        lead = text[:offset].rstrip()
        if index + 1 < len(paragraphs) and paragraphs[index + 1]["text"].lstrip().startswith(
            text[offset]
        ):
            continue
        if (
            clipped
            or lead.endswith(("：", ":"))
            or INTRODUCED.search(lead)
            or (not lead and index in continued)
        ):
            uncertain_from = index + 1
            break

    # In opening order, merge overlapping ranges. A balanced inner quote
    # still has its own extent if its outer opening mark was a typo.
    boundaries = []
    for start, end in spans.items():
        if boundaries and start <= boundaries[-1]:
            boundaries[-1] = max(boundaries[-1], end)
        else:
            boundaries.extend((start, end))

    def source(position, offset, lead):
        if bisect_right(boundaries, (position, offset)) % 2:
            return "claim"
        if uncertain_from is not None and position >= uncertain_from:
            return "uncertain"
        if position in continued and lead is not None and offset == len(lead):
            return continued[position]
        if not lead:
            return None
        # A colon opens an embedded proposition. A quoted passage that has
        # already closed cannot govern a later independent action.
        colon = max(lead.rfind("："), lead.rfind(":"))
        if colon >= 0 and not re.search(r'[”’」』"]', lead[colon + 1 :]):
            return introduction(lead[:colon])
        phrase = re.split("[，,]", lead)[-1]
        if PLAN.search(phrase):
            return "hypothesis"
        if INTRODUCED.search(phrase) or (
            MEDIUM.search(phrase) and re.search(r"(?:里|中|上|内)[^，,]{0,8}$", phrase)
        ):
            return "claim"
        return None

    return source


def introduction(prefix):
    phrase = re.split(r"[，,。！？!?；;]", prefix)[-1].strip()
    if not phrase or DIRECT.search(phrase):
        return None
    if PLAN.search(phrase):
        return "hypothesis"
    if MEDIUM.search(phrase) or INTRODUCED.search(phrase):
        return "claim"
    return "uncertain"
