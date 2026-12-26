from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

from app.alerts import compute_flags, compute_raw_flags
from app import config


def _make_submission(
    submitted_date=None,
    amount_billed=240_000,
    expected_reimbursement=180_000,
    network_treatment="out_of_network",
):
    s = MagicMock()
    s.submitted_date = submitted_date or (date.today() - timedelta(days=5))
    s.amount_billed = amount_billed
    s.expected_reimbursement = expected_reimbursement
    s.network_treatment = network_treatment
    s.superseded_by_id = None
    # MagicMock auto-creates truthy attributes, so the flag-suppressing fields must be
    # nulled explicitly or every test below would short-circuit to no flags.
    s.resolved_at = None
    return s


def _make_match(
    claim_number="CLM-001",
    status="Pending",
    billed=240_000,
    plan_paid=0,
    your_cost=0,
    received_date=None,
    plan_paid_val=None,
    last_seen_at=None,
):
    claim = MagicMock()
    claim.claim_number = claim_number
    claim.status = status
    claim.billed = billed
    claim.plan_discount = 0
    claim.allowed = billed
    claim.plan_paid = plan_paid_val if plan_paid_val is not None else plan_paid
    claim.additional_savings = 0
    claim.deductible = 0
    claim.coinsurance = 0
    claim.copay = 0
    claim.not_covered = 0
    claim.your_cost = your_cost
    claim.received_date = received_date
    claim.last_seen_at = last_seen_at or datetime(2026, 6, 16, 12, 0, 0)
    match = MagicMock()
    match.anthem_claim_number = claim_number
    match.anthem_claim = claim
    return match


class TestComputeFlags:
    def test_no_flags_recent_unmatched(self):
        sub = _make_submission(submitted_date=date.today() - timedelta(days=5))
        assert compute_flags(sub, matches=[]) == []

    def test_missing_flag_old_unmatched(self):
        sub = _make_submission(submitted_date=date.today() - timedelta(days=config.MISSING_DAYS + 1))
        flags = compute_flags(sub, matches=[])
        assert len(flags) == 1
        assert flags[0].flag == "MISSING"
        assert flags[0].severity == "red"

    def test_stale_pending_flag(self):
        sub = _make_submission()
        match = _make_match(status="Pending", received_date=date.today() - timedelta(days=config.STALE_PENDING_DAYS + 1))
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "STALE_PENDING" for f in flags)

    def test_no_stale_if_no_received_date(self):
        sub = _make_submission()
        match = _make_match(status="Pending", received_date=None)
        flags = compute_flags(sub, matches=[match])
        assert not any(f.flag == "STALE_PENDING" for f in flags)

    def test_denied_flag(self):
        sub = _make_submission()
        match = _make_match(status="Denied")
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "DENIED" and f.severity == "red" for f in flags)

    def test_needs_refile_flag(self):
        # "Missing Info" means Anthem could not process the claim and needs a new
        # one filed — actionable, not voided.
        sub = _make_submission()
        match = _make_match(status="Missing Info")
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "NEEDS_REFILE" and f.severity == "red" for f in flags)

    def test_superseded_submission_raises_no_flags(self):
        sub = _make_submission()
        sub.superseded_by_id = "some-other-submission-id"
        match = _make_match(status="Missing Info")
        assert compute_flags(sub, matches=[match]) == []
        overdue = _make_submission(submitted_date=date.today() - timedelta(days=config.MISSING_DAYS + 1))
        overdue.superseded_by_id = "some-other-submission-id"
        assert compute_flags(overdue, matches=[]) == []

    def test_resolved_submission_raises_no_flags(self):
        sub = _make_submission(expected_reimbursement=51_300)
        sub.resolved_at = datetime(2026, 8, 4, 12, 0, 0)
        overpaid = _make_match(status="Approved", plan_paid_val=68_400)
        assert compute_flags(sub, matches=[overpaid]) == []
        assert compute_flags(sub, matches=[_make_match(status="Denied")]) == []

    def test_raw_flags_see_through_a_resolution(self):
        sub = _make_submission()
        sub.resolved_at = datetime(2026, 8, 4, 12, 0, 0)
        match = _make_match(status="Denied")
        assert [f.flag for f in compute_raw_flags(sub, matches=[match])] == ["DENIED"]

    def test_underpaid_by_dollars(self):
        sub = _make_submission(expected_reimbursement=180_000)
        match = _make_match(status="Approved", plan_paid_val=150_000)  # $300 diff > $25 threshold
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "UNDERPAID" for f in flags)

    def test_not_underpaid_when_overpaid(self):
        sub = _make_submission(expected_reimbursement=51_300)
        match = _make_match(status="Approved", plan_paid_val=68_400)
        flags = compute_flags(sub, matches=[match])
        assert not any(f.flag == "UNDERPAID" for f in flags)

    def test_overpaid_flag(self):
        sub = _make_submission(expected_reimbursement=51_300)
        match = _make_match(status="Approved", plan_paid_val=68_400)
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "OVERPAID" and f.severity == "info" for f in flags)

    def test_not_overpaid_small_diff(self):
        sub = _make_submission(expected_reimbursement=180_000)
        match = _make_match(status="Approved", plan_paid_val=181_000)
        flags = compute_flags(sub, matches=[match])
        assert not any(f.flag == "OVERPAID" for f in flags)

    def test_not_underpaid_small_diff(self):
        sub = _make_submission(expected_reimbursement=180_000)
        match = _make_match(status="Approved", plan_paid_val=179_000)
        flags = compute_flags(sub, matches=[match])
        assert not any(f.flag == "UNDERPAID" for f in flags)

    def test_approved_zero_paid_flag(self):
        sub = _make_submission()
        match = _make_match(status="Approved", plan_paid_val=0, your_cost=50_000)
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "APPROVED_ZERO_PAID" and f.severity == "info" for f in flags)

    def test_no_approved_zero_if_your_cost_zero(self):
        sub = _make_submission()
        match = _make_match(status="Approved", plan_paid_val=0, your_cost=0)
        flags = compute_flags(sub, matches=[match])
        assert not any(f.flag == "APPROVED_ZERO_PAID" for f in flags)

    def test_vanished_flag_when_claim_older_than_latest_ingest(self):
        sub = _make_submission()
        match = _make_match(last_seen_at=datetime(2026, 5, 22, 6, 6, 47, 266333))
        flags = compute_flags(sub, matches=[match],
                              latest_ingest_at=datetime(2026, 6, 16, 20, 51, 33, 128513))
        vanished = [f for f in flags if f.flag == "VANISHED"]
        assert len(vanished) == 1
        assert vanished[0].severity == "red"
        assert vanished[0].details["last_seen_at"] == "2026-05-22"
        assert vanished[0].details["latest_ingest_at"] == "2026-06-16"

    def test_no_vanished_when_claim_seen_in_latest_ingest(self):
        sub = _make_submission()
        latest = datetime(2026, 6, 16, 20, 0, 0)
        match = _make_match(last_seen_at=latest)
        flags = compute_flags(sub, matches=[match], latest_ingest_at=latest)
        assert not any(f.flag == "VANISHED" for f in flags)

    def test_no_vanished_when_latest_ingest_unknown(self):
        sub = _make_submission()
        match = _make_match(last_seen_at=datetime(2026, 5, 22, 6, 0, 0))
        flags = compute_flags(sub, matches=[match], latest_ingest_at=None)
        assert not any(f.flag == "VANISHED" for f in flags)

    def test_unsubmitted_flag_when_no_submitted_date(self):
        sub = _make_submission()
        sub.submitted_date = None
        flags = compute_flags(sub, matches=[])
        assert len(flags) == 1
        assert flags[0].flag == "UNSUBMITTED"
        assert flags[0].severity == "info"

    def test_no_missing_when_unsubmitted(self):
        sub = _make_submission()
        sub.submitted_date = None
        flags = compute_flags(sub, matches=[])
        assert not any(f.flag == "MISSING" for f in flags)


class TestMultiClaimFlags:
    def test_split_approved_claims_sum_to_clean_match(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=42_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, plan_paid=21_000)
        m2 = _make_match("CLM-2", status="Approved", billed=30_000, plan_paid=21_000)
        assert compute_flags(sub, matches=[m1, m2]) == []

    def test_split_approved_and_recent_pending_holds_underpaid_and_billed_mismatch(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=42_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, plan_paid=21_000)
        m2 = _make_match("CLM-2", status="Pending", billed=30_000, plan_paid=0,
                         received_date=date.today() - timedelta(days=5))
        assert compute_flags(sub, matches=[m1, m2]) == []

    def test_split_approved_and_stale_pending_fires_stale_pending_only(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=42_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, plan_paid=21_000)
        m2 = _make_match("CLM-2", status="Pending", billed=30_000, plan_paid=0,
                         received_date=date.today() - timedelta(days=config.STALE_PENDING_DAYS + 5))
        flags = compute_flags(sub, matches=[m1, m2])
        assert [f.flag for f in flags] == ["STALE_PENDING"]
        assert flags[0].details["claim_numbers"] == ["CLM-2"]

    def test_overpaid_fires_even_when_another_claim_pending(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=42_000)
        m1 = _make_match("CLM-1", status="Approved", billed=60_000, plan_paid=55_000)
        m2 = _make_match("CLM-2", status="Pending", billed=10_000, plan_paid=0)
        flags = compute_flags(sub, matches=[m1, m2])
        assert [f.flag for f in flags] == ["OVERPAID"]

    def test_missing_split_claim_triggers_billed_mismatch_even_with_zero_expected(self):
        # Deductible claim ($0 expected) where only half the billed amount came through.
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=0)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, plan_paid=0)
        flags = compute_flags(sub, matches=[m1])
        assert [f.flag for f in flags] == ["BILLED_MISMATCH"]
        assert flags[0].details["submitted_billed_cents"] == 60_000
        assert flags[0].details["approved_billed_cents"] == 30_000
        assert flags[0].details["diff_cents"] == -30_000

    def test_partial_split_denial_fires_denied_underpaid_and_billed_mismatch(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=42_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, plan_paid=21_000)
        m2 = _make_match("CLM-2", status="Denied", billed=30_000, plan_paid=0)
        flags = compute_flags(sub, matches=[m1, m2])
        names = {f.flag for f in flags}
        assert names == {"DENIED", "UNDERPAID", "BILLED_MISMATCH"}
        denied = next(f for f in flags if f.flag == "DENIED")
        assert denied.details["partial"] is True
        assert denied.details["claim_numbers"] == ["CLM-2"]

    def test_reprocessed_approved_suppresses_superseded_denied_and_missing_info(self):
        # Mirrors real July 2026 Azzolino case: 3 Approved sum to $3,940 + Denied/Missing Info duplicates.
        sub = _make_submission(amount_billed=394_000, expected_reimbursement=394_000)
        matches = [
            _make_match("CLM-A1", status="Approved", billed=186_000, plan_paid=186_000),
            _make_match("CLM-A2", status="Approved", billed=156_000, plan_paid=156_000),
            _make_match("CLM-A3", status="Approved", billed=52_000, plan_paid=52_000),
            _make_match("CLM-D1", status="Denied", billed=186_000, plan_paid=0),
            _make_match("CLM-D2", status="Denied", billed=156_000, plan_paid=0),
            _make_match("CLM-M1", status="Missing Info", billed=52_000, plan_paid=0),
        ]
        assert compute_flags(sub, matches=matches) == []

    def test_reprocessed_approved_underpaid_suppresses_denied_but_flags_underpaid(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=42_000)
        m1 = _make_match("CLM-D", status="Denied", billed=60_000, plan_paid=0)
        m2 = _make_match("CLM-A", status="Approved", billed=60_000, plan_paid=20_000)
        flags = compute_flags(sub, matches=[m1, m2])
        assert [f.flag for f in flags] == ["UNDERPAID"]

    def test_overlinked_claims_fire_billed_mismatch_and_overpaid(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=42_000)
        m1 = _make_match("CLM-1", status="Approved", billed=60_000, plan_paid=42_000)
        m2 = _make_match("CLM-2", status="Approved", billed=20_000, plan_paid=14_000)
        flags = compute_flags(sub, matches=[m1, m2])
        assert {f.flag for f in flags} == {"OVERPAID", "BILLED_MISMATCH"}

    def test_single_vanished_claim_in_multi_claim_set_flags_vanished(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=42_000)
        latest = datetime(2026, 6, 16, 20, 0, 0)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, plan_paid=21_000, last_seen_at=latest)
        m2 = _make_match("CLM-2", status="Approved", billed=30_000, plan_paid=21_000,
                         last_seen_at=datetime(2026, 5, 20, 12, 0, 0))
        flags = compute_flags(sub, matches=[m1, m2], latest_ingest_at=latest)
        assert [f.flag for f in flags] == ["VANISHED"]
        assert flags[0].details["claim_numbers"] == ["CLM-2"]
