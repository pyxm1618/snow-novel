"""Find minimum proof obligations in affirmative editorial claims."""

import re

from .intent import assertion_groups

BOOK = re.compile(r"全书|整(?:部|本)(?:作品|小说|书)|全篇|通篇|贯穿全[书文篇]|全(?:部|本)章节")
UNIVERSAL = re.compile(
    r"唯一(?:一|的)?(?:次|回|场|处|例外)|仅此一次|只出现过?一次|无例外|从来都不|从未|从来(?:没有|没|不|未)|从不|始终|自始至终|毫无例外|没有例外|"
    r"没有一次|从头到尾|一概|概无|一律|无一(?![个件])|再(?:也)?没(?:有)?(?:过|出现|见|喊|叫)|"
    r"每(?:一)?(?:次|回|场|章|卷|逢|当)|次次|回回|场场|所有.{0,16}(?:都|均|皆)|"
    r"(?:无论|历次|每一(?:个|处|段)).{0,16}(?:都|均|皆)|总是|永远|一直(?:都|没|不|由|是)|从头至尾"
)
FIRST = re.compile(
    r"首次|头一(?:回|次)|第一次|初次|初读|首读|最早(?:出现|提及|得知|获知|揭晓)|"
    r"读者.{0,10}(?:到这里|此时|此刻|才|方).{0,4}(?:知道|得知|获知|明白|认出|看出|看懂|发现|知晓)|"
    r"(?:此前|在此之前|当时|此时|此刻|截至此处)(?:读者|角色|人物).{0,5}(?:知道|可知|能知|明白|认出|得知)"
)
REPEATED = re.compile(r"反复|多次|多处|屡次|一再|重复出现|频繁|数次")
BOUNDED = re.compile(
    r"第[一二三四五六七八九十百千\d]+(?:章|节|卷|幕|回|段)|"
    r"(?:[这那此本该]|以上|上述|所引|已读|已查|当前|仅限)(?:一|两|三|几|个|\d)*(?:场|次|处|章|段|句|幕|页|回|范围)"
)
HYPOTHESIS = re.compile(
    r"能否|是否|可否|有没有|也许|不排除|假设|假如|倘若|如果|会不会|不确定|说不准|假使|"
    r"不(?:能|足以|可|宜)(?:据此)?(?:断定|确定|说|证明|认为|推断)|无法(?:确认|断定|证明)|"
    r"尚待|有待|未必|并非|并不(?:是|能)|不是|不见得|不一定|不代表|不等于|"
    r"^(?:建议|请|还需|需|先)?(?:核实|核对|检查|回查|确认一下|查明|试想)"
)


def obligations(candidate):
    """A trend needs examples. A universal needs every applicable opportunity."""
    required = {candidate.extent}
    for field in (candidate.judgment, candidate.effect, candidate.priority_reason):
        for clauses in assertion_groups(field):
            claim = ",".join(clauses)
            first = FIRST.search(claim)
            book = BOOK.search(claim)
            universal = UNIVERSAL.search(claim)
            # Modality must govern the assertion. A later suggestion to check
            # the consequences does not undo an absolute claim already made.
            marker = universal or first or book
            if not marker or HYPOTHESIS.search(claim[: marker.start()]):
                continue
            if first:
                required.add("first")
            if universal and (
                book
                or universal[0].startswith(("唯一", "仅此"))
                or not BOUNDED.search(claim[: universal.start()])
            ):
                required.add("whole")
            elif book and not first:
                required.add("book_trend" if REPEATED.search(claim) else "whole")
    return required
