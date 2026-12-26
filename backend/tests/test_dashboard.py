from datetime import date, timedelta
from app.models import AnthemClaim, BenefitsSnapshot, Match, Submission
import uuid


def _add_submission(db, submitted_date=None, provider="Sunrise Behavior Therapy"):
    s = Submission(
        id=str(uuid.uuid4()),
        member_name="Alex Carter",
        provider_name=provider,
        service_date=date(2026, 4, 28),
        amount_billed=240_000,
        expected_reimbursement=180_000,
        network_treatment="out_of_network",
        submitted_date=submitted_date or date.today(),
        submission_method="portal",
    )
    db.add(s)
    db.commit()
    return s


def test_dashboard_empty(client):
    resp = client.get("/api/dashboard")
    assert resp.status_code == 200
    data = resp.json()
    assert data["counts"] == {
        "missing": 0,
        "stale_pending": 0,
        "denied": 0,
        "needs_refile": 0,
        "underpaid": 0,
        "billed_mismatch": 0,
        "processed_as_oon": 0,
        "overpaid": 0,
        "unsubmitted": 0,
        "vanished": 0,
    }
    assert data["alerts"] == []


def test_dashboard_missing_flag(client, db):
    _add_submission(db, submitted_date=date.today() - timedelta(days=35))
    resp = client.get("/api/dashboard")
    data = resp.json()
    assert data["counts"]["missing"] == 1
    assert any(a["flag"] == "MISSING" for a in data["alerts"])


def test_dashboard_denied_flag(client, db):
    sub = _add_submission(db)
    claim = AnthemClaim(
        claim_number="CLM-001", claim_type="Medical", patient_name="Alex Carter",
        service_date=date(2026, 4, 28), status="Denied",
        provider_name="Sunrise Behavior Therapy",
        billed=240_000, plan_discount=0, allowed=0, plan_paid=0,
        additional_savings=0, deductible=0, coinsurance=0, copay=0,
        not_covered=240_000, your_cost=240_000,
    )
    db.add(claim)
    db.add(Match(submission_id=sub.id, anthem_claim_number="CLM-001", match_type="auto"))
    db.commit()
    resp = client.get("/api/dashboard")
    data = resp.json()
    assert data["counts"]["denied"] == 1
    assert any(a["flag"] == "DENIED" and a["severity"] == "red" for a in data["alerts"])


def test_dashboard_needs_refile_flag(client, db):
    sub = _add_submission(db)
    claim = AnthemClaim(
        claim_number="CLM-001", claim_type="Medical", patient_name="Alex Carter",
        service_date=date(2026, 4, 28), status="Missing Info",
        provider_name="Sunrise Behavior Therapy",
        billed=240_000, plan_discount=0, allowed=0, plan_paid=0,
        additional_savings=0, deductible=0, coinsurance=0, copay=0,
        not_covered=240_000, your_cost=240_000,
    )
    db.add(claim)
    db.add(Match(submission_id=sub.id, anthem_claim_number="CLM-001", match_type="auto"))
    db.commit()
    resp = client.get("/api/dashboard")
    data = resp.json()
    assert data["counts"]["needs_refile"] == 1
    assert any(a["flag"] == "NEEDS_REFILE" and a["severity"] == "red" for a in data["alerts"])


def test_dashboard_unsubmitted_count(client, make_submission):
    make_submission(submitted_date=None, service_date=date(2026, 5, 6))
    resp = client.get("/api/dashboard?year=2026")
    assert resp.status_code == 200
    data = resp.json()
    assert data["counts"]["unsubmitted"] == 1
    assert any(a["flag"] == "UNSUBMITTED" for a in data["alerts"])
