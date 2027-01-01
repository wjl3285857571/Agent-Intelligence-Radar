"""Offline helpers for building claim-review fixtures bound to exact claims/quotes."""

from air.research.review import build_review_request


def make_review(synthesis, evidence_pack, verdicts=None, *, claim_assessments=None,
                reviewer=None, default_verdict="direct_support", default_conclusion="direct",
                default_impact="direct"):
    """Build a valid ``claim_review.json`` fixture from a synthesis + evidence pack.

    ``verdicts`` maps ``(claim_index_or_id, evidence_id)`` -> verdict.  For the
    same evidence quoted twice in one claim the key can also be
    ``(claim_index_or_id, evidence_id, quote_prefix)``.
    ``claim_assessments`` maps claim index/id -> dict overriding conclusion,
    conclusion_basis, impact, impact_basis.
    """
    request = build_review_request(synthesis, evidence_pack)
    verdicts = dict(verdicts or {})
    claim_assessments = dict(claim_assessments or {})
    reviews = []
    assessments = []
    for index, claim in enumerate(request["claims"]):
        cid = claim["claim_id"]
        override = {}
        for key in (index, cid, claim["claim"].get("name")):
            if key in claim_assessments:
                override = claim_assessments[key]
                break
        assessments.append({
            "claim_id": cid, "claim_hash": claim["claim_hash"],
            "conclusion": override.get("conclusion", default_conclusion),
            "conclusion_basis": override.get("conclusion_basis", "fixture conclusion basis"),
            "impact": override.get("impact", default_impact),
            "impact_basis": override.get("impact_basis", "fixture impact basis"),
        })
        for cand in claim["candidates"]:
            if (cand.get("problem") or not cand.get("quote_hash")
                    or not cand.get("source_hash") or not cand.get("context_hash")
                    or not cand.get("location")):
                continue
            verdict = default_verdict
            for key in ((index, cand["evidence_id"], cand["quote"][:24]),
                        (cid, cand["evidence_id"], cand["quote"][:24]),
                        (index, cand["evidence_id"]), (cid, cand["evidence_id"]),
                        (index, cand["evidence_id"], cand["quote"])):
                if key in verdicts:
                    verdict = verdicts[key]
                    break
            reviews.append({
                "claim_id": cid, "claim_hash": claim["claim_hash"],
                "evidence_id": cand["evidence_id"],
                "quote_hash": cand["quote_hash"], "source_hash": cand["source_hash"],
                "context_hash": cand["context_hash"], "location": cand["location"],
                "verdict": verdict,
                "what_it_proves": f"fixture: {verdict} proves the stated sentence",
                "what_it_cannot_prove": "fixture: cannot prove anything beyond the source sentence",
                "rationale": "fixture review",
            })
    return {"schema": "air.research.claim_review.v1",
            "reviewer": reviewer or {"type": "host_model", "name": "fixture-reviewer"},
            "reviewed_at": "2026-12-31T12:30:00Z",
            "claim_assessments": assessments, "reviews": reviews}
