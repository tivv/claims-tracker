"""Build an Included Health escalation message for a submission.

No runtime LLM call: the wording barely changes between escalations, so instead
of asking Claude every time we keep one fixed, Claude-authored template per
escalation type (selected by the submission's dominant flag) and plug in the
claim-specific values. Always returns a non-empty, ready-to-send paragraph.
"""
from datetime import date
from typing import Optional, Sequence

from app.alerts import Alert

# One template per escalation type. Placeholders: {provider}, {service_date},
# {claim_ref}, {submitted} (common to all); plus flag-specific {days_pending},
# {days_waiting}, {plan_paid}, {expected}, {expected_note}, {diff},
# {submitted_billed}, {approved_billed}. {submitted} expands to
# " I submitted this claim on <date>." (or "" when the claim was never submitted);
# {expected_note} to " I had expected reimbursement of <amount>."
_GENERIC = (
    "I'm following up on a member submitted claim for {provider} (date of service "
    "{service_date}{claim_ref}).{submitted} I would appreciate your help getting it "
    "fully processed and resolved. Please let me know if you need any additional "
    "information from me."
)

_TEMPLATES = {
    "DENIED": (
        "I'm contesting the denial of a member submitted claim for {provider} (date "
        "of service {service_date}{claim_ref}).{submitted} I believe this claim should "
        "be covered under my plan benefits, and I'd like help understanding the reason "
        "for the denial and getting it reviewed. Please let me know what additional "
        "information would support an appeal."
    ),
    "VANISHED": (
        "I'm following up on a member submitted claim for {provider} (date of service "
        "{service_date}{claim_ref}).{submitted} This claim previously appeared in my "
        "Anthem account but has since disappeared from my claims, and I'm concerned "
        "it may have been dropped. Could you help confirm its status and make sure "
        "it's still being processed? I'm happy to provide any documentation you need."
    ),
    "MISSING": (
        "I'm following up on a member submitted claim for {provider} (date of service "
        "{service_date}{claim_ref}).{submitted} That was {days_waiting} days ago, and "
        "it still hasn't appeared in my claims. Could you help confirm it was received "
        "and make sure it gets processed? I'm happy to resend any documentation you "
        "need."
    ),
    "STALE_PENDING": (
        "I'm following up on a member submitted claim for {provider} (date of service "
        "{service_date}{claim_ref}).{submitted} It has now been pending for "
        "{days_pending} days without a resolution. I'd appreciate your help finding "
        "out why it's delayed and getting it processed. Please let me know if you "
        "need anything further from me."
    ),
    "UNDERPAID": (
        "I'm following up on a member submitted claim for {provider} (date of service "
        "{service_date}{claim_ref}).{submitted} The claim was approved with an allowed "
        "amount of {allowed} versus the {expected} I expected — a shortfall of {diff}. "
        "I'd appreciate your help reviewing how it was processed and correcting the "
        "reimbursement if it was underpaid. Please let me know if you need anything "
        "further."
    ),
    "PROCESSED_AS_OON": (
        "I'm following up on a member submitted claim for {provider} (date of service "
        "{service_date}{claim_ref}) that has an approved in-network exception.{submitted} "
        "Anthem applied {coinsurance_pct}% coinsurance instead of my {expected_pct}% "
        "in-network coinsurance rate. I believe this claim was processed as out-of-network "
        "and would appreciate your help getting it reprocessed under the in-network exception."
    ),
    "BILLED_MISMATCH": (
        "I'm following up on a member submitted claim for {provider} (date of service "
        "{service_date}{claim_ref}).{submitted} I submitted a total billed amount of "
        "{submitted_billed}, but Anthem's approved claims only account for "
        "{approved_billed} — a difference of {diff}. I'd appreciate your help checking "
        "whether part of my submission was missed or still needs to be processed."
    ),
    "INN_EXCEPTION_NOT_APPLIED": (
        "I'm following up on a member submitted claim for {provider} (date of service "
        "{service_date}{claim_ref}) that has an approved in-network exception."
        "{submitted} Anthem shows the claim as approved, but the plan paid {plan_paid} "
        "toward it.{expected_note} I believe the claim was processed as out-of-network "
        "when it should have been processed as in-network."
    ),
}

# Which template wins when a submission carries several flags (most actionable first).
_PRIORITY = [
    "DENIED", "VANISHED", "MISSING", "STALE_PENDING",
    "PROCESSED_AS_OON", "INN_EXCEPTION_NOT_APPLIED", "UNDERPAID", "BILLED_MISMATCH",
]


def _dollars(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _long_date(d: Optional[date]) -> Optional[str]:
    if d is None:
        return None
    return f"{d:%B} {d.day}, {d.year}"


def _service_date_str(submission) -> str:
    start = _long_date(submission.service_date) or ""
    end_d = getattr(submission, "service_date_end", None)
    if end_d and end_d != submission.service_date:
        return f"{start} – {_long_date(end_d)}"
    return start


def _inn_exception_not_applied(submission, claims: Sequence) -> bool:
    """True when an in-network-exception submission has approved claims, nothing
    pending, and paid $0 total.

    That combination almost always means Anthem adjudicated the claim at the
    out-of-network benefit level instead of honoring the exception, so the
    escalation should propose that as the reason.
    """
    if not claims or submission.network_treatment != "in_network_exception":
        return False
    approved = [c for c in claims if c.status == "Approved"]
    pending = [c for c in claims if c.status == "Pending"]
    return len(approved) > 0 and not pending and sum(c.plan_paid for c in approved) == 0


def _format_claim_ref(claim_numbers: Sequence[str]) -> str:
    nums = [n for n in claim_numbers if n]
    if not nums:
        return ""
    if len(nums) == 1:
        return f"; Anthem claim #{nums[0]}"
    return "; Anthem claims " + ", ".join(f"#{n}" for n in nums)


def build_escalation_message(
    submission,
    flags: list[Alert],
    claim_number: str | None = None,
    claim=None,
    claims: Optional[Sequence] = None,
) -> str:
    """Select the template for the submission's dominant flag and fill it in.

    `claims` is the sequence of matched AnthemClaim objects (or None). Legacy
    single-claim `claim` / `claim_number` kwargs remain supported for callers
    and tests. Pure (no I/O) and never raises — a non-empty paragraph is always
    returned.
    """
    resolved_claims = list(claims) if claims is not None else ([claim] if claim is not None else [])
    by_flag = {f.flag: f for f in flags}
    if _inn_exception_not_applied(submission, resolved_claims):
        by_flag["INN_EXCEPTION_NOT_APPLIED"] = Alert(
            "INN_EXCEPTION_NOT_APPLIED", "yellow",
            {"plan_paid_cents": 0, "expected_cents": submission.expected_reimbursement},
        )
    chosen = next((f for f in _PRIORITY if f in by_flag), None)
    template = _TEMPLATES.get(chosen, _GENERIC)

    details = by_flag[chosen].details if chosen else {}
    submitted = _long_date(submission.submitted_date)
    expected_cents = details.get("expected_cents", 0)

    # Prefer flag-specific claim numbers (e.g. only the denied or vanished claims)
    # when present; otherwise cite all linked claim numbers.
    flag_nums = details.get("claim_numbers")
    if flag_nums:
        ref_nums = list(flag_nums)
    elif resolved_claims:
        ref_nums = [c.claim_number for c in resolved_claims]
    elif claim_number:
        ref_nums = [claim_number]
    else:
        ref_nums = []

    allowed_cents = details.get("allowed_cents", details.get("plan_paid_cents", 0))
    values = {
        "provider": submission.provider_name,
        "service_date": _service_date_str(submission),
        "claim_ref": _format_claim_ref(ref_nums),
        "submitted": f" I submitted this claim on {submitted}." if submitted else "",
        "days_pending": details.get("days_pending", ""),
        "days_waiting": details.get("days_waiting", ""),
        "allowed": _dollars(allowed_cents),
        "plan_paid": _dollars(details.get("plan_paid_cents", 0)),
        "expected": _dollars(expected_cents),
        "expected_note": (
            f" I had expected reimbursement of {_dollars(expected_cents)}."
            if expected_cents else ""
        ),
        "diff": _dollars(abs(details.get("diff_cents", 0))),
        "submitted_billed": _dollars(details.get("submitted_billed_cents", 0)),
        "approved_billed": _dollars(details.get("approved_billed_cents", 0)),
        "coinsurance_pct": details.get("coinsurance_pct", ""),
        "expected_pct": details.get("expected_pct", ""),
    }
    return template.format(**values)
