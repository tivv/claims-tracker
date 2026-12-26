from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

from app.alerts import compute_flags, compute_raw_flags
from app.claim_summary import infer_claim_network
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
    allowed=None,
    plan_paid=0,
    deductible=0,
    coinsurance=0,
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
    claim.allowed = allowed if allowed is not None else billed
    claim.plan_paid = plan_paid_val if plan_paid_val is not None else plan_paid
    claim.additional_savings = 0
    claim.deductible = deductible
    claim.coinsurance = coinsurance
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
        sub = _make_submission(amount_billed=240_000, expected_reimbursement=240_000)
        match = _make_match(status="Approved", billed=240_000, allowed=150_000, plan_paid_val=150_000)
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "UNDERPAID" for f in flags)

    def test_not_underpaid_when_allowed_matches_despite_coinsurance(self):
        # 10% in-network coinsurance reduces plan_paid, but allowed == expected so no UNDERPAID.
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        match = _make_match(status="Approved", billed=60_000, allowed=60_000, coinsurance=6_000, plan_paid_val=54_000)
        flags = compute_flags(sub, matches=[match])
        assert not any(f.flag == "UNDERPAID" for f in flags)

    def test_not_underpaid_when_overpaid(self):
        sub = _make_submission(amount_billed=51_300, expected_reimbursement=51_300)
        match = _make_match(status="Approved", billed=51_300, allowed=68_400, plan_paid_val=68_400)
        flags = compute_flags(sub, matches=[match])
        assert not any(f.flag == "UNDERPAID" for f in flags)

    def test_overpaid_flag(self):
        sub = _make_submission(amount_billed=51_300, expected_reimbursement=51_300)
        match = _make_match(status="Approved", billed=51_300, allowed=68_400, plan_paid_val=68_400)
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "OVERPAID" and f.severity == "info" for f in flags)

    def test_exact_allowed_match_no_underpaid_or_overpaid(self):
        sub = _make_submission(amount_billed=180_000, expected_reimbursement=180_000)
        match = _make_match(status="Approved", billed=180_000, allowed=180_000, plan_paid_val=180_000)
        flags = compute_flags(sub, matches=[match])
        assert not any(f.flag in ("UNDERPAID", "OVERPAID") for f in flags)

    def test_small_allowed_shortfall_still_flags_underpaid(self):
        # Mirrors 20261012A0985: $150.00 expected allowed vs $148.63 allowed ($1.37 cut).
        sub = _make_submission(amount_billed=15_000, expected_reimbursement=15_000)
        match = _make_match(status="Approved", billed=15_000, allowed=14_863, plan_paid_val=0)
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "UNDERPAID" and f.details["diff_cents"] == 137 for f in flags)

    def test_small_allowed_excess_flags_overpaid(self):
        sub = _make_submission(amount_billed=180_000, expected_reimbursement=180_000)
        match = _make_match(status="Approved", billed=180_000, allowed=181_000, plan_paid_val=181_000)
        flags = compute_flags(sub, matches=[match])
        assert any(f.flag == "OVERPAID" for f in flags)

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
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, allowed=30_000, plan_paid=27_000)
        m2 = _make_match("CLM-2", status="Approved", billed=30_000, allowed=30_000, plan_paid=27_000)
        assert compute_flags(sub, matches=[m1, m2]) == []

    def test_split_approved_and_recent_pending_holds_underpaid_and_billed_mismatch(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, allowed=30_000, plan_paid=30_000)
        m2 = _make_match("CLM-2", status="Pending", billed=30_000, allowed=0, plan_paid=0,
                         received_date=date.today() - timedelta(days=5))
        assert compute_flags(sub, matches=[m1, m2]) == []

    def test_split_approved_and_stale_pending_fires_stale_pending_only(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, allowed=30_000, plan_paid=30_000)
        m2 = _make_match("CLM-2", status="Pending", billed=30_000, allowed=0, plan_paid=0,
                         received_date=date.today() - timedelta(days=config.STALE_PENDING_DAYS + 5))
        flags = compute_flags(sub, matches=[m1, m2])
        assert [f.flag for f in flags] == ["STALE_PENDING"]
        assert flags[0].details["claim_numbers"] == ["CLM-2"]

    def test_overpaid_fires_even_when_another_claim_pending(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        m1 = _make_match("CLM-1", status="Approved", billed=75_000, allowed=75_000, plan_paid=75_000)
        m2 = _make_match("CLM-2", status="Pending", billed=10_000, allowed=0, plan_paid=0)
        flags = compute_flags(sub, matches=[m1, m2])
        assert [f.flag for f in flags] == ["OVERPAID"]

    def test_missing_split_claim_triggers_billed_mismatch_and_underpaid(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, allowed=30_000, plan_paid=30_000)
        flags = compute_flags(sub, matches=[m1])
        assert {f.flag for f in flags} == {"UNDERPAID", "BILLED_MISMATCH"}
        bm = next(f for f in flags if f.flag == "BILLED_MISMATCH")
        assert bm.details["submitted_billed_cents"] == 60_000
        assert bm.details["approved_billed_cents"] == 30_000
        assert bm.details["diff_cents"] == -30_000

    def test_partial_split_denial_fires_denied_underpaid_and_billed_mismatch(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, allowed=30_000, plan_paid=30_000)
        m2 = _make_match("CLM-2", status="Denied", billed=30_000, allowed=0, plan_paid=0)
        flags = compute_flags(sub, matches=[m1, m2])
        names = {f.flag for f in flags}
        assert names == {"DENIED", "UNDERPAID", "BILLED_MISMATCH"}
        denied = next(f for f in flags if f.flag == "DENIED")
        assert denied.details["partial"] is True
        assert denied.details["claim_numbers"] == ["CLM-2"]

    def test_reprocessed_approved_suppresses_superseded_denied_and_missing_info(self):
        sub = _make_submission(amount_billed=394_000, expected_reimbursement=394_000)
        matches = [
            _make_match("CLM-A1", status="Approved", billed=186_000, allowed=186_000, plan_paid=186_000),
            _make_match("CLM-A2", status="Approved", billed=156_000, allowed=156_000, plan_paid=156_000),
            _make_match("CLM-A3", status="Approved", billed=52_000, allowed=52_000, plan_paid=52_000),
            _make_match("CLM-D1", status="Denied", billed=186_000, allowed=186_000, plan_paid=0),
            _make_match("CLM-D2", status="Denied", billed=156_000, allowed=156_000, plan_paid=0),
            _make_match("CLM-M1", status="Missing Info", billed=52_000, allowed=0, plan_paid=0),
        ]
        assert compute_flags(sub, matches=matches) == []

    def test_reprocessed_approved_underpaid_suppresses_denied_but_flags_underpaid(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        m1 = _make_match("CLM-D", status="Denied", billed=60_000, allowed=0, plan_paid=0)
        m2 = _make_match("CLM-A", status="Approved", billed=60_000, allowed=40_000, plan_paid=40_000)
        flags = compute_flags(sub, matches=[m1, m2])
        assert [f.flag for f in flags] == ["UNDERPAID"]

    def test_overlinked_claims_fire_billed_mismatch_and_overpaid(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        m1 = _make_match("CLM-1", status="Approved", billed=60_000, allowed=60_000, plan_paid=60_000)
        m2 = _make_match("CLM-2", status="Approved", billed=20_000, allowed=20_000, plan_paid=20_000)
        flags = compute_flags(sub, matches=[m1, m2])
        assert {f.flag for f in flags} == {"OVERPAID", "BILLED_MISMATCH"}

    def test_single_vanished_claim_in_multi_claim_set_flags_vanished(self):
        sub = _make_submission(amount_billed=60_000, expected_reimbursement=60_000)
        latest = datetime(2026, 6, 16, 20, 0, 0)
        m1 = _make_match("CLM-1", status="Approved", billed=30_000, allowed=30_000, plan_paid=30_000, last_seen_at=latest)
        m2 = _make_match("CLM-2", status="Approved", billed=30_000, allowed=30_000, plan_paid=30_000,
                         last_seen_at=datetime(2026, 5, 20, 12, 0, 0))
        flags = compute_flags(sub, matches=[m1, m2], latest_ingest_at=latest)
        assert [f.flag for f in flags] == ["VANISHED"]
        assert flags[0].details["claim_numbers"] == ["CLM-2"]


class TestNetworkInferenceAndExceptionHeuristic:
    def test_infers_10_pct_in_network_after_deductible(self):
        # Mirrors real claim 20260072A1706: allowed $150.00, ded $14.11, coins $13.59 -> 10.0%
        m = _make_match("CLM-INN", status="Approved", billed=15_000, allowed=15_000, deductible=1_411, coinsurance=1_359, plan_paid=12_230)
        assert infer_claim_network(m.anthem_claim, in_pct=10, oon_pct=30) == ("in_network", 10.0)

    def test_infers_30_pct_out_of_network_after_deductible(self):
        # Mirrors real claim 2026143755224: allowed $94.35, ded $23.68, coins $21.20 -> 30.0%
        m = _make_match("CLM-OON", status="Approved", billed=15_000, allowed=9_435, deductible=2_368, coinsurance=2_120, plan_paid=4_947)
        assert infer_claim_network(m.anthem_claim, in_pct=10, oon_pct=30) == ("out_of_network", 30.0)

    def test_oop_cap_partial_rate_returns_rate_without_guessing_network(self):
        # Mirrors real claim 2026101720288: allowed $1,560, coins $56.10 -> 3.6% (OOP cap hit mid-claim)
        m = _make_match("CLM-CAP", status="Approved", billed=156_000, allowed=156_000, coinsurance=5_610, plan_paid=150_390)
        assert infer_claim_network(m.anthem_claim, in_pct=10, oon_pct=30) == (None, 3.6)

    def test_processed_as_oon_flag_fires_for_in_network_exception_with_30_pct_coinsurance(self):
        sub = _make_submission(
            amount_billed=15_000, expected_reimbursement=15_000, network_treatment="in_network_exception"
        )
        m = _make_match("CLM-OON", status="Approved", billed=15_000, allowed=15_000, deductible=0, coinsurance=4_500, plan_paid=10_500)
        flags = compute_flags(sub, matches=[m], in_pct=10, oon_pct=30)
        assert [f.flag for f in flags] == ["PROCESSED_AS_OON"]
        assert flags[0].details["coinsurance_pct"] == 30.0
        assert flags[0].details["expected_pct"] == 10

    def test_no_processed_as_oon_for_10_pct_or_regular_oon_submission(self):
        sub_inn = _make_submission(amount_billed=60_000, expected_reimbursement=60_000, network_treatment="in_network_exception")
        m_10 = _make_match("CLM-10", status="Approved", billed=60_000, allowed=60_000, coinsurance=6_000, plan_paid=54_000)
        assert compute_flags(sub_inn, matches=[m_10], in_pct=10, oon_pct=30) == []

        sub_oon = _make_submission(amount_billed=60_000, expected_reimbursement=60_000, network_treatment="out_of_network")
        m_30 = _make_match("CLM-30", status="Approved", billed=60_000, allowed=60_000, coinsurance=18_000, plan_paid=42_000)
        assert compute_flags(sub_oon, matches=[m_30], in_pct=10, oon_pct=30) == []
