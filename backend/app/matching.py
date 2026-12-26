import re
from dataclasses import dataclass, field
from datetime import date
from typing import Optional
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import select, exists

from app import config
from app.claim_summary import extract_claims
from app.models import Submission, AnthemClaim, Match, ProviderAlias


def normalize(s: str) -> str:
    """Lowercase, collapse whitespace, strip non-alphanumeric except spaces."""
    s = s.lower().strip()
    s = re.sub(r'\s+', ' ', s)
    s = re.sub(r'[^a-z0-9 ]', '', s)
    return s


def _first_name(s: str) -> str:
    """Normalized first name only. Anthem claims store first-name-only patient
    names, while submissions may hold a full member name (including "Last, First")
    — compare on first name so the two still link."""
    if "," in s:
        _, after = s.split(",", 1)
        if after.strip():
            s = after
    parts = normalize(s).split(' ')
    return parts[0] if parts and parts[0] else ''


def _provider_matches(
    sub_provider: str,
    claim_provider: str,
    alias_pairs: list[tuple[str, str]],
) -> bool:
    """True if providers match by exact name, prefix, or known alias."""
    n_sub = normalize(sub_provider)
    n_claim = normalize(claim_provider)

    if n_sub == n_claim:
        return True
    if n_sub.startswith(n_claim) or n_claim.startswith(n_sub):
        return True
    for canonical, anthem in alias_pairs:
        if canonical == n_sub and anthem == n_claim:
            return True
    return False


def _unique_exact_received_group(
    claims: list[AnthemClaim],
    target_billed: int,
    preferred_received_dates: Optional[set[date]] = None,
) -> Optional[list[AnthemClaim]]:
    """Find a unique non-null received_date group of active (Approved/Pending)
    claims whose billed amounts sum exactly to target_billed.

    Anthem masks most OON providers as 'Patient View Only', so a multi-week date
    range can contain unrelated claims. Grouping by received_date and requiring
    an exact billed sum isolates split claims cleanly without merging noise.
    """
    if target_billed <= 0:
        return None
    by_rcvd: dict[date, list[AnthemClaim]] = {}
    for c in claims:
        if c.received_date is not None and c.status in ("Approved", "Pending"):
            by_rcvd.setdefault(c.received_date, []).append(c)

    if preferred_received_dates:
        preferred_matches = [
            grp for rcvd, grp in by_rcvd.items()
            if rcvd in preferred_received_dates and sum(c.billed for c in grp) == target_billed
        ]
        if len(preferred_matches) == 1:
            return preferred_matches[0]

    exact_groups = [
        grp for grp in by_rcvd.values()
        if sum(c.billed for c in grp) == target_billed
    ]
    if len(exact_groups) == 1:
        return exact_groups[0]
    return None


@dataclass
class MatchResult:
    auto_matched: list[tuple[str, str]] = field(default_factory=list)
    suggestions: list[tuple[str, list[str]]] = field(default_factory=list)


@dataclass
class MatchOutcome:
    """One submission's classification against the unmatched-claim pool.

    kind == "auto":       ``claims`` holds the confident match (single claim, or
                          unique exact-billed received_date split group).
    kind == "suggestion": ``claims`` holds the candidates needing human review.
                          ``recommended_claim_numbers`` highlights an exact-sum
                          subset when one is uniquely identifiable.
    """
    submission: Submission
    kind: str
    claims: list[AnthemClaim]
    recommended_claim_numbers: list[str] = field(default_factory=list)


def load_matching_inputs(db: Session, submissions=None):
    """Load the (candidate submissions, unmatched claims, aliases) triple that
    the matcher operates on. Includes both unmatched and active partially-matched
    submissions; call sites needing extra relationships loaded may pass their own
    ``submissions`` list."""
    if submissions is None:
        submissions = db.scalars(
            select(Submission)
            .where(
                Submission.resolved_at.is_(None),
                Submission.superseded_by_id.is_(None),
            )
            .options(selectinload(Submission.matches).selectinload(Match.anthem_claim))
        ).all()
    unmatched_claims = db.scalars(
        select(AnthemClaim).where(
            ~exists().where(Match.anthem_claim_number == AnthemClaim.claim_number)
        )
    ).all()
    aliases = [
        (a.canonical_name, a.anthem_name)
        for a in db.scalars(select(ProviderAlias)).all()
    ]
    return submissions, unmatched_claims, aliases


def classify_matches(submissions, unmatched_claims, aliases):
    """Yield a MatchOutcome for each eligible submission that has ≥1 candidate claim.

    A claim auto-matched to an earlier submission is dropped from later
    submissions' candidate pools, so one claim is never offered twice in a pass.

    Single source of truth for the candidate filter and tiering — shared by
    run_matching() (persists auto-matches, counts suggestions) and the
    /matches/suggestions endpoint (surfaces those same suggestions). Keep them
    consuming this so the two can't drift.
    """
    claimed: set[str] = set()
    for submission in submissions:
        if getattr(submission, "resolved_at", None) or getattr(submission, "superseded_by_id", None):
            continue

        existing_claims = extract_claims(getattr(submission, "matches", None))
        accounted_billed = sum(
            c.billed for c in existing_claims if c.status in ("Approved", "Pending")
        )
        if existing_claims and accounted_billed >= submission.amount_billed - config.BILLED_MISMATCH_TOLERANCE_CENTS:
            continue

        start_date = submission.service_date
        end_date = getattr(submission, "service_date_end", None) or start_date
        member_first = _first_name(submission.member_name)

        candidates = [
            c for c in unmatched_claims
            if c.claim_number not in claimed
            and start_date <= c.service_date <= end_date
            and _first_name(c.patient_name) == member_first
        ]
        if not candidates:
            continue

        tier1 = [
            c for c in candidates
            if _provider_matches(submission.provider_name, c.provider_name, aliases)
        ]

        # Partially-matched / uncovered submission: never auto-match, always surface
        # for human review with exact-remaining recommendation if unique.
        if existing_claims:
            offered = tier1 if tier1 else candidates
            remaining_billed = submission.amount_billed - accounted_billed
            existing_rcvd = {c.received_date for c in existing_claims if c.received_date is not None}
            rec = _unique_exact_received_group(offered, remaining_billed, preferred_received_dates=existing_rcvd)
            yield MatchOutcome(
                submission,
                "suggestion",
                offered,
                recommended_claim_numbers=[c.claim_number for c in rec] if rec else [],
            )
            continue

        # Unmatched submission (0 existing matches)
        if len(tier1) == 1:
            claim = tier1[0]
            if getattr(submission, "service_date_end", None) is None or claim.billed == submission.amount_billed:
                claimed.add(claim.claim_number)
                yield MatchOutcome(submission, "auto", [claim])
            else:
                yield MatchOutcome(submission, "suggestion", [claim])
        elif len(tier1) > 1:
            exact_group = _unique_exact_received_group(tier1, submission.amount_billed)
            if exact_group is not None:
                for c in exact_group:
                    claimed.add(c.claim_number)
                yield MatchOutcome(submission, "auto", exact_group)
            else:
                yield MatchOutcome(submission, "suggestion", tier1)
        else:
            rec = _unique_exact_received_group(candidates, submission.amount_billed)
            yield MatchOutcome(
                submission,
                "suggestion",
                candidates,
                recommended_claim_numbers=[c.claim_number for c in rec] if rec else [],
            )


def run_matching(db: Session) -> MatchResult:
    result = MatchResult()
    submissions, unmatched_claims, aliases = load_matching_inputs(db)

    for outcome in classify_matches(submissions, unmatched_claims, aliases):
        sub_id = outcome.submission.id
        if outcome.kind == "auto":
            for claim in outcome.claims:
                db.add(Match(
                    submission_id=sub_id,
                    anthem_claim_number=claim.claim_number,
                    match_type="auto",
                ))
                result.auto_matched.append((sub_id, claim.claim_number))
        else:
            result.suggestions.append((sub_id, [c.claim_number for c in outcome.claims]))

    db.commit()
    return result
