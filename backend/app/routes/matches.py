from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claim_summary import get_coinsurance_pcts
from app.database import get_db
from app.matching import classify_matches, load_matching_inputs, normalize
from app.models import AnthemClaim, Match, ProviderAlias, Submission
from app.routes.anthem_claims import _to_response as _claim_to_response
from app.routes.submissions import _load_options, _to_response as _sub_to_response, latest_ingest_at
from app.schemas import MatchBatchCreate, MatchCreate, MatchSuggestion

router = APIRouter()


def _learn_provider_alias(
    db: Session,
    sub: Submission,
    claim: AnthemClaim,
    seen_pairs: set[tuple[str, str]],
) -> None:
    canonical = normalize(sub.provider_name)
    anthem_name = normalize(claim.provider_name)
    if not canonical or not anthem_name or canonical == anthem_name:
        return
    pair = (canonical, anthem_name)
    if pair in seen_pairs:
        return
    seen_pairs.add(pair)
    existing_alias = db.scalars(
        select(ProviderAlias).where(
            ProviderAlias.canonical_name == canonical,
            ProviderAlias.anthem_name == anthem_name,
        )
    ).first()
    if not existing_alias:
        db.add(ProviderAlias(canonical_name=canonical, anthem_name=anthem_name))


@router.get("/matches/suggestions", response_model=list[MatchSuggestion])
def get_suggestions(db: Session = Depends(get_db)):
    # Suggestions are computed on read (not stored) via the same classifier that
    # run_matching() uses to count them at ingest — see matching.classify_matches.
    # Includes both unmatched submissions and active partially-matched ones whose
    # billed amount isn't yet fully accounted for.
    active_subs = db.scalars(
        select(Submission)
        .where(
            Submission.resolved_at.is_(None),
            Submission.superseded_by_id.is_(None),
        )
        .options(*_load_options())
    ).all()

    submissions, unmatched_claims, aliases = load_matching_inputs(
        db, submissions=active_subs
    )
    latest_ingest = latest_ingest_at(db)
    in_pct, oon_pct = get_coinsurance_pcts(db)

    return [
        MatchSuggestion(
            submission=_sub_to_response(outcome.submission, latest_ingest, in_pct=in_pct, oon_pct=oon_pct),
            candidates=[_claim_to_response(c, in_pct=in_pct, oon_pct=oon_pct) for c in outcome.claims],
            recommended_claim_numbers=outcome.recommended_claim_numbers,
        )
        for outcome in classify_matches(submissions, unmatched_claims, aliases)
        if outcome.kind == "suggestion"
    ]


@router.post("/matches", status_code=201)
def create_match(body: MatchCreate, db: Session = Depends(get_db)):
    sub = db.get(Submission, body.submission_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    claim = db.get(AnthemClaim, body.anthem_claim_number)
    if not claim:
        raise HTTPException(status_code=404, detail="Anthem claim not found")

    if db.get(Match, body.anthem_claim_number):
        raise HTTPException(status_code=409, detail="Anthem claim already matched")

    now = datetime.now(timezone.utc)
    match = Match(
        submission_id=body.submission_id,
        anthem_claim_number=body.anthem_claim_number,
        match_type=body.match_type,
        matched_at=now,
        confirmed_at=now if body.match_type == "confirmed" else None,
    )
    db.add(match)

    if body.match_type == "confirmed":
        _learn_provider_alias(db, sub, claim, set())

    db.commit()
    return {"submission_id": body.submission_id, "anthem_claim_number": body.anthem_claim_number}


@router.post("/matches/batch", status_code=201)
def create_matches_batch(body: MatchBatchCreate, db: Session = Depends(get_db)):
    claim_numbers = list(dict.fromkeys(body.anthem_claim_numbers))
    if not claim_numbers:
        raise HTTPException(status_code=422, detail="At least one claim number is required")

    sub = db.get(Submission, body.submission_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")

    claims: list[AnthemClaim] = []
    for num in claim_numbers:
        claim = db.get(AnthemClaim, num)
        if not claim:
            raise HTTPException(status_code=404, detail=f"Anthem claim not found: {num}")
        if db.get(Match, num):
            raise HTTPException(status_code=409, detail=f"Anthem claim already matched: {num}")
        claims.append(claim)

    now = datetime.now(timezone.utc)
    seen_aliases: set[tuple[str, str]] = set()
    for claim in claims:
        db.add(Match(
            submission_id=body.submission_id,
            anthem_claim_number=claim.claim_number,
            match_type=body.match_type,
            matched_at=now,
            confirmed_at=now if body.match_type == "confirmed" else None,
        ))
        if body.match_type == "confirmed":
            _learn_provider_alias(db, sub, claim, seen_aliases)

    db.commit()
    return {"submission_id": body.submission_id, "anthem_claim_numbers": claim_numbers}


@router.delete("/matches/{submission_id}/{anthem_claim_number}", status_code=204)
def delete_single_match(submission_id: str, anthem_claim_number: str, db: Session = Depends(get_db)):
    match = db.get(Match, anthem_claim_number)
    if not match or match.submission_id != submission_id:
        raise HTTPException(status_code=404, detail="Match not found")
    db.delete(match)
    db.commit()


@router.delete("/matches/{submission_id}", status_code=204)
def delete_submission_matches(submission_id: str, db: Session = Depends(get_db)):
    matches = db.scalars(
        select(Match).where(Match.submission_id == submission_id)
    ).all()
    if not matches:
        raise HTTPException(status_code=404, detail="Match not found")
    for m in matches:
        db.delete(m)
    db.commit()
