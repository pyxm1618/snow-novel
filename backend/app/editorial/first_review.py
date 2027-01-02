"""The new full first report: finish original lanes before optional refinement."""
from .assessment import evaluate, score
from .first_omission import apply_omission
from .first_read import revisit_turns
from .first_revision import apply_revisions
from .publication import shortlist


async def first_review_lanes(session, scope, readings, *, preview_sink=None):
    lanes = []
    for reading in readings:
        await revisit_turns(session, scope, reading)
        lanes.append(await evaluate(session, scope, reading, collect_revisions=True))
    # The original draft/Check artifacts have been independently sealed
    # before any first-report refinement. No provisional score is inherited.
    for lane in lanes:
        await apply_revisions(session, lane)
    await apply_omission(session, scope, readings, lanes)
    for i, lane in enumerate(lanes, 1):
        await score(session, lane, await shortlist(session, lane))
        if preview_sink and i < len(lanes):
            await preview_sink(lanes[:i])
    return lanes
