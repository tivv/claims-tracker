from datetime import date

from app.alerts import Alert
from app.escalation import build_escalation_message


# ── per-flag templates, claim-specific values plugged in ─────────────────────

def test_generic_mentions_provider_and_service_date(make_submission):
    sub = make_submission(provider_name="Sunrise Behavior Therapy", service_date=date(2025, 11, 4))
    msg = build_escalation_message(sub, [])
    assert "Sunrise Behavior Therapy" in msg
    assert "November 4, 2025" in msg
    assert "resolv" in msg.lower()


def test_stale_pending(make_submission):
    sub = make_submission(submitted_date=date(2025, 11, 10))
    msg = build_escalation_message(sub, [Alert("STALE_PENDING", "yellow", {"days_pending": 45})])
    assert "45" in msg
    assert "pending" in msg.lower()


def test_missing(make_submission):
    sub = make_submission(submitted_date=date(2025, 11, 10))
    msg = build_escalation_message(
        sub, [Alert("MISSING", "red", {"submitted_date": "2025-11-10", "days_waiting": 60})]
    )
    assert "60" in msg
    assert "November 10, 2025" in msg


def test_denied(make_submission):
    sub = make_submission()
    msg = build_escalation_message(sub, [Alert("DENIED", "red", {})])
    assert "deni" in msg.lower()  # denial / denied


def test_underpaid_includes_dollar_amounts(make_submission):
    sub = make_submission()
    msg = build_escalation_message(sub, [Alert("UNDERPAID", "yellow", {
        "expected_cents": 180_000, "plan_paid_cents": 50_000, "diff_cents": 130_000,
    })])
    assert "$1,800.00" in msg  # expected
    assert "$500.00" in msg    # plan paid
    assert "$1,300.00" in msg  # shortfall


def test_vanished(make_submission):
    sub = make_submission()
    msg = build_escalation_message(sub, [Alert("VANISHED", "red", {})])
    assert "disappear" in msg.lower()


# ── in-network exception approved but paid $0 ────────────────────────────────

def test_inn_exception_approved_zero_paid_proposes_oon_processing(make_submission, make_claim):
    sub = make_submission(network_treatment="in_network_exception")
    claim = make_claim(status="Approved", plan_paid=0)
    msg = build_escalation_message(sub, [], claim=claim)
    assert "in-network exception" in msg.lower()
    assert "processed as out-of-network" in msg.lower()
    assert "$0.00" in msg              # plan paid
    assert "$1,800.00" in msg          # expected reimbursement


def test_inn_exception_template_beats_underpaid(make_submission, make_claim):
    sub = make_submission(network_treatment="in_network_exception")
    claim = make_claim(status="Approved", plan_paid=0)
    msg = build_escalation_message(sub, [Alert("UNDERPAID", "yellow", {
        "expected_cents": 180_000, "plan_paid_cents": 0, "diff_cents": 180_000,
    })], claim=claim)
    assert "in-network exception" in msg.lower()
    assert "shortfall" not in msg.lower()


def test_inn_exception_template_yields_to_vanished(make_submission, make_claim):
    sub = make_submission(network_treatment="in_network_exception")
    claim = make_claim(status="Approved", plan_paid=0)
    msg = build_escalation_message(sub, [Alert("VANISHED", "red", {})], claim=claim)
    assert "disappear" in msg.lower()


def test_out_of_network_approved_zero_paid_uses_normal_template(make_submission, make_claim):
    sub = make_submission(network_treatment="out_of_network")
    claim = make_claim(status="Approved", plan_paid=0)
    msg = build_escalation_message(sub, [], claim=claim)
    assert "in-network exception" not in msg.lower()


def test_inn_exception_with_payment_uses_normal_template(make_submission, make_claim):
    sub = make_submission(network_treatment="in_network_exception")
    claim = make_claim(status="Approved", plan_paid=180_000)
    msg = build_escalation_message(sub, [], claim=claim)
    assert "in-network exception" not in msg.lower()


def test_inn_exception_omits_expected_note_when_expecting_nothing(make_submission, make_claim):
    sub = make_submission(network_treatment="in_network_exception", expected_reimbursement=0)
    claim = make_claim(status="Approved", plan_paid=0)
    msg = build_escalation_message(sub, [], claim=claim)
    assert "in-network exception" in msg.lower()
    assert "I had expected reimbursement" not in msg


# ── claim number ─────────────────────────────────────────────────────────────

def test_includes_claim_number_when_present(make_submission):
    sub = make_submission()
    msg = build_escalation_message(sub, [], claim_number="CLM-123")
    assert "CLM-123" in msg


def test_omits_claim_number_when_absent(make_submission):
    sub = make_submission()
    msg = build_escalation_message(sub, [])
    assert "claim #" not in msg.lower()


# ── template selection by flag priority ──────────────────────────────────────

def test_denied_takes_priority_over_stale_pending(make_submission):
    sub = make_submission()
    msg = build_escalation_message(sub, [
        Alert("STALE_PENDING", "yellow", {"days_pending": 45}),
        Alert("DENIED", "red", {}),
    ])
    assert "deni" in msg.lower()
    assert "pending for 45" not in msg.lower()


def test_always_returns_nonempty(make_submission):
    sub = make_submission()
    assert build_escalation_message(sub, []).strip()


# ── submission date stated in every template ─────────────────────────────────

def test_every_template_states_submission_date(make_submission):
    sub = make_submission(submitted_date=date(2025, 11, 10))
    flag_sets = [
        [],
        [Alert("DENIED", "red", {})],
        [Alert("VANISHED", "red", {})],
        [Alert("STALE_PENDING", "yellow", {"days_pending": 45})],
        [Alert("MISSING", "red", {"days_waiting": 60})],
        [Alert("UNDERPAID", "yellow", {"expected_cents": 1, "plan_paid_cents": 0, "diff_cents": 1})],
    ]
    for flags in flag_sets:
        msg = build_escalation_message(sub, flags)
        assert "I submitted this claim on November 10, 2025" in msg


def test_inn_exception_template_states_submission_date(make_submission, make_claim):
    sub = make_submission(network_treatment="in_network_exception",
                          submitted_date=date(2025, 11, 10))
    claim = make_claim(status="Approved", plan_paid=0)
    msg = build_escalation_message(sub, [], claim=claim)
    assert "I submitted this claim on November 10, 2025" in msg


def test_submission_date_omitted_when_never_submitted(make_submission):
    sub = make_submission(submitted_date=None)
    msg = build_escalation_message(sub, [])
    assert "I submitted this claim on" not in msg
    assert msg.strip()


def test_multiple_claims_and_date_range_formatting(make_submission, make_claim):
    sub = make_submission(
        service_date=date(2026, 1, 10),
        service_date_end=date(2026, 1, 31),
        amount_billed=60_000,
        expected_reimbursement=42_000,
    )
    c1 = make_claim(claim_number="CLM-1", status="Approved", billed=30_000, plan_paid=10_000)
    c2 = make_claim(claim_number="CLM-2", status="Approved", billed=30_000, plan_paid=10_000)
    msg = build_escalation_message(
        sub,
        [Alert("UNDERPAID", "yellow", {"expected_cents": 42_000, "plan_paid_cents": 20_000, "diff_cents": 22_000})],
        claims=[c1, c2],
    )
    assert "January 10, 2026 – January 31, 2026" in msg
    assert "Anthem claims #CLM-1, #CLM-2" in msg
    assert "$200.00" in msg
    assert "$420.00" in msg


def test_billed_mismatch_template(make_submission, make_claim):
    sub = make_submission(amount_billed=60_000, expected_reimbursement=0)
    c1 = make_claim(claim_number="CLM-1", status="Approved", billed=30_000, plan_paid=0)
    msg = build_escalation_message(
        sub,
        [Alert("BILLED_MISMATCH", "yellow", {
            "submitted_billed_cents": 60_000, "approved_billed_cents": 30_000, "diff_cents": -30_000,
        })],
        claims=[c1],
    )
    assert "$600.00" in msg
    assert "$300.00" in msg
    assert "Anthem claim #CLM-1" in msg


def test_processed_as_oon_template(make_submission, make_claim):
    sub = make_submission(network_treatment="in_network_exception")
    c1 = make_claim(claim_number="CLM-OON", status="Approved", billed=15_000, allowed=15_000, coinsurance=4_500, plan_paid=10_500)
    msg = build_escalation_message(
        sub,
        [Alert("PROCESSED_AS_OON", "yellow", {
            "claim_numbers": ["CLM-OON"], "coinsurance_pct": 30.0, "expected_pct": 10,
        })],
        claims=[c1],
    )
    assert "30.0% coinsurance" in msg
    assert "10%" in msg
    assert "out-of-network" in msg.lower()
    assert "Anthem claim #CLM-OON" in msg
