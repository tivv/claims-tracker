import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, selectinload

from app.alerts import compute_flags, compute_raw_flags
from app.claim_summary import get_coinsurance_pcts, infer_claim_network, summarize_claims
from app.config import plan_year_dates
from app.database import get_db
from app.extraction import extract_submission_fields
from app.matching import _first_name, _provider_matches, run_matching
from app.models import AnthemClaim, Match, ProviderAlias, Submission
from app.resolution import snapshot_flags
from app.schemas import (
    AlertOut, AnthemTotalsOut, CandidateClaimOut, ExtractionResult,
    MatchedClaimOut, SubmissionCreate, SubmissionRef, SubmissionResponse,
    SubmissionUpdate, SupersedeRequest,
)
from app.storage import get_storage

router = APIRouter()


def latest_ingest_at(db: Session) -> Optional[datetime]:
    """Timestamp of the most recent claims ingest (max last_seen_at across all
    anthem_claims). Used to detect claims that dropped out of Anthem's export."""
    return db.scalar(select(func.max(AnthemClaim.last_seen_at)))


def _to_response(
    submission: Submission,
    latest_ingest: Optional[datetime] = None,
    in_pct: int = 10,
    oon_pct: int = 30,
) -> SubmissionResponse:
    matches = [m for m in (submission.matches or []) if m.anthem_claim is not None]
    matches.sort(key=lambda m: (m.anthem_claim.service_date, m.anthem_claim_number))

    summary = summarize_claims(submission, matches)
    flags = compute_flags(
        submission, matches, latest_ingest_at=latest_ingest, in_pct=in_pct, oon_pct=oon_pct
    )

    matched_claims = []
    for m in matches:
        inferred, rate = infer_claim_network(m.anthem_claim, in_pct=in_pct, oon_pct=oon_pct)
        matched_claims.append(MatchedClaimOut(
            claim_number=m.anthem_claim.claim_number,
            claim_type=m.anthem_claim.claim_type,
            patient_name=m.anthem_claim.patient_name,
            service_date=m.anthem_claim.service_date,
            received_date=m.anthem_claim.received_date,
            processed_date=m.anthem_claim.processed_date,
            status=m.anthem_claim.status,
            provider_name=m.anthem_claim.provider_name,
            billed=m.anthem_claim.billed,
            plan_discount=m.anthem_claim.plan_discount,
            allowed=m.anthem_claim.allowed,
            plan_paid=m.anthem_claim.plan_paid,
            additional_savings=m.anthem_claim.additional_savings,
            deductible=m.anthem_claim.deductible,
            coinsurance=m.anthem_claim.coinsurance,
            copay=m.anthem_claim.copay,
            not_covered=m.anthem_claim.not_covered,
            your_cost=m.anthem_claim.your_cost,
            last_seen_at=m.anthem_claim.last_seen_at,
            match_type=m.match_type,
            matched_at=m.matched_at,
            inferred_network=inferred,
            coinsurance_rate_pct=rate,
        ))

    anthem_totals = (
        AnthemTotalsOut(
            claim_count=summary.claim_count,
            approved_count=summary.approved_count,
            pending_count=summary.pending_count,
            denied_count=summary.denied_count,
            missing_info_count=summary.missing_info_count,
            billed=summary.billed,
            plan_discount=summary.plan_discount,
            allowed=summary.allowed,
            plan_paid=summary.plan_paid,
            additional_savings=summary.additional_savings,
            deductible=summary.deductible,
            coinsurance=summary.coinsurance,
            copay=summary.copay,
            not_covered=summary.not_covered,
            your_cost=summary.your_cost,
            all_billed=summary.all_billed,
        )
        if summary.claim_count > 0
        else None
    )

    return SubmissionResponse(
        id=submission.id,
        member_name=submission.member_name,
        provider_name=submission.provider_name,
        service_date=submission.service_date,
        service_date_end=submission.service_date_end,
        amount_billed=submission.amount_billed,
        expected_reimbursement=submission.expected_reimbursement,
        network_treatment=submission.network_treatment,
        submitted_date=submission.submitted_date,
        submission_method=submission.submission_method,
        pdf_path=submission.pdf_path,
        notes=submission.notes,
        escalated_at=submission.escalated_at,
        resolved_at=submission.resolved_at,
        created_at=submission.created_at,
        updated_at=submission.updated_at,
        matched_claims=matched_claims,
        anthem_totals=anthem_totals,
        anthem_claim_count=summary.claim_count,
        anthem_claim_status=summary.aggregate_status,
        anthem_allowed=summary.allowed if summary.claim_count > 0 else None,
        anthem_plan_paid=summary.plan_paid if summary.claim_count > 0 else None,
        superseded_by=SubmissionRef.model_validate(submission.superseded_by) if submission.superseded_by else None,
        supersedes=[SubmissionRef.model_validate(s) for s in submission.supersedes],
        flags=[AlertOut(flag=a.flag, severity=a.severity, details=a.details) for a in flags],
    )


def _load_options():
    return (
        selectinload(Submission.matches).selectinload(Match.anthem_claim),
        selectinload(Submission.superseded_by),
        selectinload(Submission.supersedes),
    )


def _validate_date_range(start: date, end: Optional[date]) -> Optional[date]:
    if end is None or end == start:
        return None
    if end < start:
        raise HTTPException(
            status_code=422,
            detail="service_date_end must be on or after service_date",
        )
    return end


@router.get("/submissions", response_model=list[SubmissionResponse])
def list_submissions(
    member: Optional[str] = None,
    status: Optional[str] = None,
    flag: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    year: Optional[int] = None,
    db: Session = Depends(get_db),
):
    if year is None:
        year = date.today().year
    start, end = plan_year_dates(year)
    q = select(Submission).where(
        Submission.service_date >= start,
        Submission.service_date <= end,
    ).order_by(Submission.service_date.desc()).options(*_load_options())
    submissions = db.scalars(q).all()

    latest_ingest = latest_ingest_at(db)
    in_pct, oon_pct = get_coinsurance_pcts(db)
    results = [_to_response(s, latest_ingest, in_pct=in_pct, oon_pct=oon_pct) for s in submissions]

    if member:
        results = [r for r in results if member.lower() in r.member_name.lower()]
    if status == "matched":
        results = [r for r in results if r.anthem_claim_count > 0]
    elif status == "unmatched":
        results = [r for r in results if r.anthem_claim_count == 0]
    if flag:
        results = [r for r in results if any(f.flag == flag for f in r.flags)]

    return results


@router.post("/submissions", response_model=SubmissionResponse, status_code=201)
def create_submission(body: SubmissionCreate, db: Session = Depends(get_db)):
    data = body.model_dump()
    data["service_date_end"] = _validate_date_range(data["service_date"], data.get("service_date_end"))
    sub = Submission(
        id=str(uuid.uuid4()),
        **data,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(sub)
    db.commit()
    run_matching(db)

    # Re-query with relationships loaded
    sub = db.scalars(
        select(Submission).where(Submission.id == sub.id).options(*_load_options())
    ).one()
    in_pct, oon_pct = get_coinsurance_pcts(db)
    return _to_response(sub, latest_ingest_at(db), in_pct=in_pct, oon_pct=oon_pct)


@router.get("/submissions/{id}", response_model=SubmissionResponse)
def get_submission(id: str, db: Session = Depends(get_db)):
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(*_load_options())
    ).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    in_pct, oon_pct = get_coinsurance_pcts(db)
    return _to_response(sub, latest_ingest_at(db), in_pct=in_pct, oon_pct=oon_pct)


@router.get("/submissions/{id}/candidate-claims", response_model=list[CandidateClaimOut])
def list_candidate_claims(
    id: str,
    all_dates: bool = False,
    q: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Return unmatched Anthem claims for the submission's member, ranked by
    likelihood of belonging to this submission (date range, shared received_date,
    matching provider)."""
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(*_load_options())
    ).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")

    unmatched = db.scalars(
        select(AnthemClaim).where(
            ~exists().where(Match.anthem_claim_number == AnthemClaim.claim_number)
        )
    ).all()
    aliases = [
        (a.canonical_name, a.anthem_name)
        for a in db.scalars(select(ProviderAlias)).all()
    ]

    member_first = _first_name(sub.member_name)
    start_date = sub.service_date
    end_date = sub.service_date_end or start_date
    has_range = sub.service_date_end is not None and sub.service_date_end != sub.service_date
    existing_rcvd = {
        m.anthem_claim.received_date
        for m in sub.matches
        if m.anthem_claim is not None and m.anthem_claim.received_date is not None
    }

    win_start = start_date - timedelta(days=7)
    win_end = end_date + timedelta(days=45)
    year_start, year_end = plan_year_dates(start_date.year)
    q_norm = q.strip().lower() if q else None

    in_pct, oon_pct = get_coinsurance_pcts(db)
    ranked: list[tuple[tuple, CandidateClaimOut]] = []
    for c in unmatched:
        if _first_name(c.patient_name) != member_first:
            continue
        same_rcvd = c.received_date is not None and c.received_date in existing_rcvd
        in_window = win_start <= c.service_date <= win_end
        in_year = year_start <= c.service_date <= year_end
        if all_dates:
            if not (in_year or in_window or same_rcvd):
                continue
        else:
            if not (in_window or same_rcvd):
                continue
        if q_norm and q_norm not in c.claim_number.lower() and q_norm not in c.provider_name.lower():
            continue

        in_range = start_date <= c.service_date <= end_date
        same_provider = _provider_matches(sub.provider_name, c.provider_name, aliases)
        date_label = "In date range" if has_range else "Same service date"

        if in_range and same_rcvd and same_provider:
            tier, hint = 0, f"{date_label} · Same received date"
        elif same_rcvd and same_provider:
            tier, hint = 1, "Same received date"
        elif in_range and same_provider:
            tier, hint = 2, date_label
        elif same_provider:
            tier, hint = 3, "Same provider"
        elif in_range:
            tier, hint = 4, date_label
        elif same_rcvd:
            tier, hint = 5, "Same received date"
        else:
            tier, hint = 6, None

        inferred, rate = infer_claim_network(c, in_pct=in_pct, oon_pct=oon_pct)
        out = CandidateClaimOut(
            claim_number=c.claim_number,
            claim_type=c.claim_type,
            patient_name=c.patient_name,
            service_date=c.service_date,
            received_date=c.received_date,
            processed_date=c.processed_date,
            status=c.status,
            provider_name=c.provider_name,
            billed=c.billed,
            plan_discount=c.plan_discount,
            allowed=c.allowed,
            plan_paid=c.plan_paid,
            additional_savings=c.additional_savings,
            deductible=c.deductible,
            coinsurance=c.coinsurance,
            copay=c.copay,
            not_covered=c.not_covered,
            your_cost=c.your_cost,
            first_seen_at=c.first_seen_at,
            last_seen_at=c.last_seen_at,
            is_matched=False,
            matched_submission_id=None,
            inferred_network=inferred,
            coinsurance_rate_pct=rate,
            match_hint=hint,
        )
        sort_key = (tier, abs((c.service_date - start_date).days), c.service_date, c.claim_number)
        ranked.append((sort_key, out))

    ranked.sort(key=lambda item: item[0])
    return [out for _, out in ranked]


@router.patch("/submissions/{id}", response_model=SubmissionResponse)
def update_submission(id: str, body: SubmissionUpdate, db: Session = Depends(get_db)):
    sub = db.get(Submission, id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    updates = body.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if field == "service_date_end":
            # Explicitly allow clearing service_date_end to None.
            sub.service_date_end = value
        elif value is not None:
            setattr(sub, field, value)
    sub.service_date_end = _validate_date_range(sub.service_date, sub.service_date_end)
    sub.updated_at = datetime.now(timezone.utc)
    db.commit()
    run_matching(db)
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(*_load_options())
    ).one()
    in_pct, oon_pct = get_coinsurance_pcts(db)
    return _to_response(sub, latest_ingest_at(db), in_pct=in_pct, oon_pct=oon_pct)


@router.post("/submissions/{id}/supersede", response_model=SubmissionResponse)
def supersede_submission(id: str, body: SupersedeRequest, db: Session = Depends(get_db)):
    """Deprecate a submission by pointing it at the submission that follows it up.
    A superseded submission raises no alerts and drops out of the default views."""
    sub = db.get(Submission, id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    if body.superseded_by_id == id:
        raise HTTPException(status_code=400, detail="A submission cannot supersede itself")
    successor = db.get(Submission, body.superseded_by_id)
    if not successor:
        raise HTTPException(status_code=404, detail="Successor submission not found")
    sub.superseded_by_id = body.superseded_by_id
    sub.updated_at = datetime.now(timezone.utc)
    db.commit()
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(*_load_options())
    ).one()
    in_pct, oon_pct = get_coinsurance_pcts(db)
    return _to_response(sub, latest_ingest_at(db), in_pct=in_pct, oon_pct=oon_pct)


@router.delete("/submissions/{id}/supersede", response_model=SubmissionResponse)
def unsupersede_submission(id: str, db: Session = Depends(get_db)):
    """Undo a deprecation — clear the supersede pointer."""
    sub = db.get(Submission, id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    sub.superseded_by_id = None
    sub.updated_at = datetime.now(timezone.utc)
    db.commit()
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(*_load_options())
    ).one()
    in_pct, oon_pct = get_coinsurance_pcts(db)
    return _to_response(sub, latest_ingest_at(db), in_pct=in_pct, oon_pct=oon_pct)


@router.post("/submissions/{id}/resolve", response_model=SubmissionResponse)
def resolve_submission(id: str, db: Session = Depends(get_db)):
    """Manually close out a submission whose flags are accurate but no longer actionable
    (e.g. an overpayment). A resolved submission raises no alerts and drops out of the
    default views. The flags it has right now are snapshotted, so a later ingest that
    raises a flag type it didn't have reopens it (see app.resolution)."""
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(*_load_options())
    ).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    in_pct, oon_pct = get_coinsurance_pcts(db)
    flags = compute_raw_flags(
        sub, sub.matches, latest_ingest_at=latest_ingest_at(db), in_pct=in_pct, oon_pct=oon_pct
    )
    sub.resolved_at = datetime.now(timezone.utc)
    sub.resolved_flags = snapshot_flags(flags)
    sub.updated_at = datetime.now(timezone.utc)
    db.commit()
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(*_load_options())
    ).one()
    return _to_response(sub, latest_ingest_at(db), in_pct=in_pct, oon_pct=oon_pct)


@router.delete("/submissions/{id}/resolve", response_model=SubmissionResponse)
def unresolve_submission(id: str, db: Session = Depends(get_db)):
    """Undo a manual resolution — the submission's flags come back."""
    sub = db.get(Submission, id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    sub.resolved_at = None
    sub.resolved_flags = None
    sub.updated_at = datetime.now(timezone.utc)
    db.commit()
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(*_load_options())
    ).one()
    in_pct, oon_pct = get_coinsurance_pcts(db)
    return _to_response(sub, latest_ingest_at(db), in_pct=in_pct, oon_pct=oon_pct)


@router.delete("/submissions/{id}", status_code=204)
def delete_submission(id: str, db: Session = Depends(get_db)):
    sub = db.scalars(
        select(Submission).where(Submission.id == id).options(selectinload(Submission.matches))
    ).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    for m in list(sub.matches):
        db.delete(m)
    # Clear any pointers to this submission so no dangling supersede link is left behind.
    for orphan in db.scalars(select(Submission).where(Submission.superseded_by_id == id)).all():
        orphan.superseded_by_id = None
    db.delete(sub)
    db.commit()


@router.post("/submissions/extract", response_model=ExtractionResult)
async def extract_submission(file: UploadFile):
    data = await file.read()
    return extract_submission_fields(data)


@router.post("/submissions/{id}/pdf", status_code=204)
async def upload_pdf(id: str, file: UploadFile, db: Session = Depends(get_db)):
    sub = db.get(Submission, id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    key = f"{id}/{file.filename}"
    data = await file.read()
    get_storage().save(key, data)
    sub.pdf_path = key
    sub.updated_at = datetime.now(timezone.utc)
    db.commit()


@router.get("/submissions/{id}/pdf")
def download_pdf(id: str, db: Session = Depends(get_db)):
    sub = db.get(Submission, id)
    if not sub or not sub.pdf_path:
        raise HTTPException(status_code=404, detail="PDF not found")
    try:
        data = get_storage().get(sub.pdf_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="PDF file missing from storage")
    return Response(content=data, media_type="application/pdf")
