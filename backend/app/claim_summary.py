"""Shared aggregation logic for multi-claim submissions (1:N matching).

Used by alerts, submissions routes, resolution, matching, and escalations so
financial rollups, billed-coverage checks, and derived statuses stay consistent
everywhere.
"""

from dataclasses import dataclass
from typing import Optional

from app import config


@dataclass
class ClaimSummary:
    claim_count: int
    approved_count: int
    pending_count: int
    denied_count: int
    missing_info_count: int
    # Summed over Approved claims (reconciliation basis)
    billed: int
    plan_discount: int
    allowed: int
    plan_paid: int
    additional_savings: int
    deductible: int
    coinsurance: int
    copay: int
    not_covered: int
    your_cost: int
    # Summed over ALL linked claims (useful when Pending/Denied claims exist)
    all_billed: int
    # Derived status & coverage
    aggregate_status: Optional[str]
    billed_covered: bool


def extract_claims(matches) -> list:
    """Normalize matches (None, a single Match, or an iterable of Match) into AnthemClaims."""
    if matches is None:
        return []
    if hasattr(matches, "anthem_claim"):
        return [matches.anthem_claim] if matches.anthem_claim is not None else []
    return [m.anthem_claim for m in matches if getattr(m, "anthem_claim", None) is not None]


def summarize_claims(submission, matches) -> ClaimSummary:
    """Aggregate financials, status counts, and billed coverage for a submission's matches."""
    claims = extract_claims(matches)
    approved = [c for c in claims if c.status == "Approved"]
    pending = [c for c in claims if c.status == "Pending"]
    denied = [c for c in claims if c.status == "Denied"]
    missing_info = [c for c in claims if c.status == "Missing Info"]

    approved_billed = sum(c.billed for c in approved)
    all_billed = sum(c.billed for c in claims)
    billed_covered = (
        len(approved) > 0
        and approved_billed >= submission.amount_billed - config.BILLED_MISMATCH_TOLERANCE_CENTS
    )

    if len(claims) == 0:
        agg_status: Optional[str] = None
    elif len(claims) == 1:
        agg_status = claims[0].status
    else:
        statuses = {c.status for c in claims}
        if len(statuses) == 1:
            agg_status = next(iter(statuses))
        elif pending:
            agg_status = "Pending"
        elif approved and billed_covered:
            agg_status = "Approved"
        elif approved:
            agg_status = "Partial"
        else:
            agg_status = "Denied"

    return ClaimSummary(
        claim_count=len(claims),
        approved_count=len(approved),
        pending_count=len(pending),
        denied_count=len(denied),
        missing_info_count=len(missing_info),
        billed=approved_billed,
        plan_discount=sum(c.plan_discount for c in approved),
        allowed=sum(c.allowed for c in approved),
        plan_paid=sum(c.plan_paid for c in approved),
        additional_savings=sum(c.additional_savings for c in approved),
        deductible=sum(c.deductible for c in approved),
        coinsurance=sum(c.coinsurance for c in approved),
        copay=sum(c.copay for c in approved),
        not_covered=sum(c.not_covered for c in approved),
        your_cost=sum(c.your_cost for c in approved),
        all_billed=all_billed,
        aggregate_status=agg_status,
        billed_covered=billed_covered,
    )
