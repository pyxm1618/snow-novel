"""Pure offline measurement contract against the actual check dispatch boundary."""

import asyncio
from types import SimpleNamespace

import pytest
from conftest import test_candidate as fixture_candidate

from app.editorial.assessment import Candidate, ReviewLane, bind, check_candidates
from app.editorial.contracts import ReviewRequest
from app.editorial.reading import Span
from benchmarks.review.m2_evidence import expected_check_packet


@pytest.mark.parametrize("route", ["literary", "free", "independent"])
@pytest.mark.parametrize("linked", [False, True])
def test_reconstructed_packet_excludes_only_actual_private_candidate_fields(route, linked):
    private = [{"id": "note", "content_hash": "a" * 64}] if linked else []
    candidate = Candidate.model_validate({**fixture_candidate(), "source_units": private})
    chapter = "10000000-0000-4000-8000-000000000001"
    req = ReviewRequest(
        operation_id="10000000-0000-4000-8000-000000000002",
        scope="chapter",
        chapter_id=chapter,
        version=1,
        context="target",
    )
    core = [
        Span(
            "p1",
            chapter,
            1,
            "10000000-0000-4000-8000-000000000003",
            None,
            0,
            0,
            candidate.evidence[0].quote,
        )
    ]
    identity = route + ".synthetic.1"
    opinion = bind(identity, route, candidate, core, [], [], req)
    payload = {
        "core": [s.visible() for s in core],
        "sources": [],
        "observations": {},
        "task": {"standards": [], "scope": "chapter"},
        "gaps": [],
    }

    class StopAtActualRequest(Exception):
        pass

    class Probe:
        request = req
        rate = SimpleNamespace(
            input_limit=2000000,
            output_tokens=1000000,
            alias="synthetic",
            thinking=False,
            bytes_per_token=3,
        )

        async def invoke(self, route, stage, part, prompt, payload, schema):
            assert stage == "check"
            self.actual = payload["candidates"][0]
            raise StopAtActualRequest

    probe = Probe()
    with pytest.raises(StopAtActualRequest):
        asyncio.run(
            check_candidates(
                probe,
                ReviewLane(route, []),
                "part.0",
                core,
                [],
                payload,
                [(opinion, candidate)],
                full_target=core,
            )
        )
    measured = expected_check_packet(identity, route, candidate, opinion.extent)
    assert measured == probe.actual
    assert "source_units" not in measured and candidate.source_units == private
    assert ("dimension" not in measured) == (route == "independent")
    assert measured["evidence"] == candidate.model_dump(mode="json")["evidence"]
    assert measured["premises"] == [
        {**fact.model_dump(mode="json"), "source": measured["evidence_ids"][fact.source]}
        for fact in candidate.premises
    ]
    # The complete projection remains invariant to the private declaration.
    no_link = Candidate.model_validate(candidate.model_dump(mode="json", exclude={"source_units"}))
    assert expected_check_packet(identity, route, no_link, opinion.extent) == measured
