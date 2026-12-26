"""Shared aggregation and network-inference helpers for multi-claim submissions.

Used by alerts, submissions routes, anthem_claims routes, resolution, matching,
and escalations so financial rollups, billed-coverage checks, coinsurance rate
inference, and derived statuses stay consistent everywhere.
"""

from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from app import config
from app.models import PlanConfig


def get_coinsurance_pcts(db: Session) -> tuple[int, int]:
    """Return (in_network_coinsurance_pct, out_of_network_coinsurance_pct)."""
    cfg = db.get(PlanConfig, 1)
    if cfg is None:
        return (10, 30)
    return (cfg.in_network_coinsurance_pct, cfg.out_of_network_coinsurance_pct)


def infer_claim_network(
    claim,
    in_pct: int = 10,
    oon_pct: int = 30,
    tolerance_pct: float = 2.0,
) -> tuple[Optional[str], Optional[float]]:
    """Infer whether an Approved claim was processed as in-network or out-of-network
    from its coinsurance rate: coinsurance / (allowed - deductible).

    Returns (inferred_network, coinsurance_rate_pct) where inferred_network is
    'in_network', 'out_of_network', or None when no conclusive coinsurance signal
    is present (e.g. $0 coinsurance after OOP max, deductible-only, or mid-claim
    OOP cap producing a partial rate like 3.6%).
    """
    if getattr(claim, "status", None) != "Approved":
        return (None, None)
    coinsurance = getattr(claim, "coinsurance", 0) or 0
    allowed = getattr(claim, "allowed", 0) or 0
    deductible = getattr(claim, "deductible", 0) or 0
    base = allowed - deductible
    if coinsurance <= 0 or base <= 0:
        return (None, None)

    rate = round(100.0 * coinsurance / base, 1)
    if in_pct != oon_pct:
        if abs(rate - oon_pct) <= tolerance_pct:
            return ("out_of_network", rate)
        if abs(rate - in_pct) <= tolerance_pct:
            return ("in_network", rate)
    return (None, rate)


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
