from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from app import config
from app.claim_summary import extract_claims, infer_claim_network, summarize_claims


@dataclass
class Alert:
    flag: str
    severity: str  # "red" | "yellow" | "info"
    details: dict = field(default_factory=dict)


def _fmt_ts(dt: datetime) -> str:
    """Format a timestamp for display as a date only — time isn't meaningful here."""
    return dt.date().isoformat()


def compute_flags(
    submission,
    matches=None,
    latest_ingest_at: Optional[datetime] = None,
    in_pct: int = 10,
    oon_pct: int = 30,
) -> list[Alert]:
    """Compute alert flags for a submission across its linked matches.

    `matches` may be a sequence of Match ORM objects, a single Match, or None.
    `latest_ingest_at` is the timestamp of the most recent claims ingest (the max
    last_seen_at across all anthem_claims). When provided, any matched claim whose
    last_seen_at predates it — i.e. it dropped out of Anthem's latest export — is
    flagged VANISHED.
    """
    # A resolved submission has been manually closed out by the user; a superseded
    # (deprecated) one has been followed up by another submission. Either way it is no
    # longer "interesting" and raises no flags anywhere compute_flags is used.
    # A resolution isn't permanent — app.resolution reopens it when new flags appear.
    if getattr(submission, "resolved_at", None) or getattr(submission, "superseded_by_id", None):
        return []
    return compute_raw_flags(
        submission,
        matches,
        latest_ingest_at=latest_ingest_at,
        in_pct=in_pct,
        oon_pct=oon_pct,
    )


def compute_raw_flags(
    submission,
    matches=None,
    latest_ingest_at: Optional[datetime] = None,
    in_pct: int = 10,
    oon_pct: int = 30,
) -> list[Alert]:
    """The flags a submission raises on its merits, ignoring any manual resolution.

    Callers wanting the user-visible flags want compute_flags. This variant exists for
    the reopen sweep, which has to see through a resolution to decide whether it still
    holds, and for capturing the flag snapshot at resolve time.
    """
    alerts: list[Alert] = []
    today = date.today()
    claims = extract_claims(matches)

    if not claims:
        if submission.submitted_date is None:
            alerts.append(Alert("UNSUBMITTED", "info", {}))
            return alerts
        days = (today - submission.submitted_date).days
        if days > config.MISSING_DAYS:
            alerts.append(Alert("MISSING", "red", {
                "submitted_date": str(submission.submitted_date),
                "days_waiting": days,
            }))
        return alerts

    summary = summarize_claims(submission, matches)
    approved = [c for c in claims if c.status == "Approved"]
    pending = [c for c in claims if c.status == "Pending"]
    denied = [c for c in claims if c.status == "Denied"]
    missing_info = [c for c in claims if c.status == "Missing Info"]

    if latest_ingest_at is not None:
        vanished = [c for c in claims if c.last_seen_at < latest_ingest_at]
        if vanished:
            earliest_seen = min(c.last_seen_at for c in vanished)
            alerts.append(Alert("VANISHED", "red", {
                "last_seen_at": _fmt_ts(earliest_seen),
                "latest_ingest_at": _fmt_ts(latest_ingest_at),
                "claim_numbers": [c.claim_number for c in vanished],
            }))

    stale_pending = [
        c for c in pending
        if c.received_date is not None and (today - c.received_date).days > config.STALE_PENDING_DAYS
    ]
    if stale_pending:
        oldest = min(stale_pending, key=lambda c: c.received_date)
        alerts.append(Alert("STALE_PENDING", "yellow", {
            "received_date": str(oldest.received_date),
            "days_pending": (today - oldest.received_date).days,
            "claim_numbers": [c.claim_number for c in stale_pending],
        }))

    # If Approved claims already cover the submission's billed amount, co-linked
    # Denied or Missing Info claims are superseded reprocessing history and do
    # not raise alerts. Partial split denials still fire.
    if denied and not summary.billed_covered:
        alerts.append(Alert("DENIED", "red", {
            "claim_numbers": [c.claim_number for c in denied],
            "partial": len(approved) > 0,
        }))

    # "Missing Info" is Anthem refusing the claim for missing/invalid data; the
    # fix is to file a new one, so the flag names the action, not the status.
    if missing_info and not summary.billed_covered:
        alerts.append(Alert("NEEDS_REFILE", "red", {
            "claim_numbers": [c.claim_number for c in missing_info],
            "partial": len(approved) > 0,
        }))

    if approved:
        # `expected_reimbursement` represents the expected Allowed amount (typically
        # 100% of billed) — comparing against `summary.allowed` avoids false alerts
        # whenever deductible/coinsurance shift across reprocessings.
        expected = submission.expected_reimbursement
        tolerance = config.UNDERPAID_TOLERANCE_CENTS

        # OVERPAID fires immediately even if another linked claim is Pending,
        # since total allowed can only increase further.
        overpaid_by = summary.allowed - expected
        if overpaid_by > tolerance:
            alerts.append(Alert("OVERPAID", "info", {
                "expected_cents": expected,
                "allowed_cents": summary.allowed,
                "plan_paid_cents": summary.plan_paid,
                "diff_cents": overpaid_by,
            }))

        # Detect in-network-exception claims processed at OON coinsurance (~30% vs 10%).
        if submission.network_treatment == "in_network_exception":
            oon_claims = []
            oon_rates = []
            for c in approved:
                inferred, rate = infer_claim_network(c, in_pct=in_pct, oon_pct=oon_pct)
                if inferred == "out_of_network":
                    oon_claims.append(c.claim_number)
                    if rate is not None:
                        oon_rates.append(rate)
            if oon_claims:
                alerts.append(Alert("PROCESSED_AS_OON", "yellow", {
                    "claim_numbers": oon_claims,
                    "coinsurance_pct": oon_rates[0] if oon_rates else oon_pct,
                    "expected_pct": in_pct,
                }))

        # Hold shortfall and billed-mismatch checks while any linked claim is still Pending.
        if not pending:
            underpaid_by = expected - summary.allowed
            if underpaid_by > tolerance:
                alerts.append(Alert("UNDERPAID", "yellow", {
                    "expected_cents": expected,
                    "allowed_cents": summary.allowed,
                    "plan_paid_cents": summary.plan_paid,
                    "diff_cents": underpaid_by,
                }))

            if summary.plan_paid == 0 and summary.your_cost > 0 and expected > 0:
                alerts.append(Alert("APPROVED_ZERO_PAID", "info", {
                    "your_cost_cents": summary.your_cost,
                }))

            billed_diff = summary.billed - submission.amount_billed
            if abs(billed_diff) > config.BILLED_MISMATCH_TOLERANCE_CENTS:
                alerts.append(Alert("BILLED_MISMATCH", "yellow", {
                    "submitted_billed_cents": submission.amount_billed,
                    "approved_billed_cents": summary.billed,
                    "diff_cents": billed_diff,
                }))

    return alerts
