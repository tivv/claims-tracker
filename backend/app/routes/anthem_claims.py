from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.claim_summary import get_coinsurance_pcts, infer_claim_network
from app.config import plan_year_dates
from app.database import get_db
from app.models import AnthemClaim
from app.schemas import AnthemClaimResponse

router = APIRouter()


def _to_response(claim: AnthemClaim, in_pct: int = 10, oon_pct: int = 30) -> AnthemClaimResponse:
    inferred, rate = infer_claim_network(claim, in_pct=in_pct, oon_pct=oon_pct)
    return AnthemClaimResponse(
        claim_number=claim.claim_number,
        claim_type=claim.claim_type,
        patient_name=claim.patient_name,
        service_date=claim.service_date,
        received_date=claim.received_date,
        processed_date=claim.processed_date,
        status=claim.status,
        provider_name=claim.provider_name,
        billed=claim.billed,
        plan_discount=claim.plan_discount,
        allowed=claim.allowed,
        plan_paid=claim.plan_paid,
        additional_savings=claim.additional_savings,
        deductible=claim.deductible,
        coinsurance=claim.coinsurance,
        copay=claim.copay,
        not_covered=claim.not_covered,
        your_cost=claim.your_cost,
        first_seen_at=claim.first_seen_at,
        last_seen_at=claim.last_seen_at,
        is_matched=claim.match is not None,
        matched_submission_id=claim.match.submission_id if claim.match else None,
        inferred_network=inferred,
        coinsurance_rate_pct=rate,
    )


@router.get("/anthem-claims", response_model=list[AnthemClaimResponse])
def list_anthem_claims(
    matched: Optional[str] = None,
    status: Optional[str] = None,
    patient: Optional[str] = None,
    year: Optional[int] = None,
    db: Session = Depends(get_db),
):
    if year is None:
        year = date.today().year
    start, end = plan_year_dates(year)
    claims = db.scalars(
        select(AnthemClaim)
        .where(
            AnthemClaim.service_date >= start,
            AnthemClaim.service_date <= end,
        )
        .options(selectinload(AnthemClaim.match))
    ).all()
    in_pct, oon_pct = get_coinsurance_pcts(db)
    results = [_to_response(c, in_pct=in_pct, oon_pct=oon_pct) for c in claims]

    if matched == "true":
        results = [r for r in results if r.is_matched]
    elif matched == "false":
        results = [r for r in results if not r.is_matched]
    if status:
        results = [r for r in results if r.status == status]
    if patient:
        results = [r for r in results if patient.lower() in r.patient_name.lower()]

    return results


@router.get("/anthem-claims/{claim_number}", response_model=AnthemClaimResponse)
def get_anthem_claim(claim_number: str, db: Session = Depends(get_db)):
    claim = db.scalars(
        select(AnthemClaim)
        .where(AnthemClaim.claim_number == claim_number)
        .options(selectinload(AnthemClaim.match))
    ).first()
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found")
    in_pct, oon_pct = get_coinsurance_pcts(db)
    return _to_response(claim, in_pct=in_pct, oon_pct=oon_pct)
