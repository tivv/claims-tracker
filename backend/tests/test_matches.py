from datetime import date
from fastapi.testclient import TestClient
from app.models import AnthemClaim


SUBMISSION_BODY = {
    "member_name": "Alex Carter",
    "provider_name": "Sunrise Behavior Therapy",
    "service_date": "2026-04-28",
    "amount_billed": 240000,
    "expected_reimbursement": 180000,
    "network_treatment": "out_of_network",
    "submitted_date": "2026-05-01",
    "submission_method": "portal",
}


def _create_submission(client):
    return client.post("/api/submissions", json=SUBMISSION_BODY).json()


def _add_claim(db, claim_number="CLM-001"):
    c = AnthemClaim(
        claim_number=claim_number, claim_type="Medical",
        patient_name="Alex Carter", service_date=date(2026, 4, 28),
        status="Pending", provider_name="Sunrise Behavior Therapy",
        billed=240_000, plan_discount=0, allowed=240_000,
        plan_paid=0, additional_savings=0, deductible=0,
        coinsurance=0, copay=0, not_covered=0, your_cost=0,
    )
    db.add(c)
    db.commit()
    return c


def test_create_manual_match(client, db):
    sub = _create_submission(client)
    _add_claim(db)
    resp = client.post("/api/matches", json={
        "submission_id": sub["id"],
        "anthem_claim_number": "CLM-001",
        "match_type": "manual",
    })
    assert resp.status_code == 201


def test_duplicate_submission_match_returns_409(client, db):
    sub = _create_submission(client)
    _add_claim(db)
    client.post("/api/matches", json={
        "submission_id": sub["id"],
        "anthem_claim_number": "CLM-001",
        "match_type": "manual",
    })
    resp = client.post("/api/matches", json={
        "submission_id": sub["id"],
        "anthem_claim_number": "CLM-001",
        "match_type": "manual",
    })
    assert resp.status_code == 409


def test_delete_match(client, db):
    sub = _create_submission(client)
    _add_claim(db)
    client.post("/api/matches", json={
        "submission_id": sub["id"],
        "anthem_claim_number": "CLM-001",
        "match_type": "manual",
    })
    resp = client.delete(f"/api/matches/{sub['id']}")
    assert resp.status_code == 204


def test_delete_match_not_found(client):
    import uuid
    resp = client.delete(f"/api/matches/{uuid.uuid4()}")
    assert resp.status_code == 404


def test_suggestions_empty(client):
    resp = client.get("/api/matches/suggestions")
    assert resp.status_code == 200
    assert resp.json() == []


def test_suggestion_full_name_submission_matches_first_name_claim(client, db):
    # Submission holds a full member name; Anthem stores patient_name first-name-only.
    # Provider differs, so this is a tier-2 suggestion. The endpoint must match members
    # by first name (as run_matching does), not by full-name equality — otherwise the
    # ingest counts a suggestion the Match Review page can't surface.
    sub = client.post("/api/submissions", json={
        **SUBMISSION_BODY,
        "member_name": "Jordan Rivera",
        "provider_name": "Bluebird Speech",
        "service_date": "2026-06-03",
    }).json()
    c = AnthemClaim(
        claim_number="CLM-JORDAN", claim_type="Medical",
        patient_name="Jordan", service_date=date(2026, 6, 3),
        status="Pending", provider_name="Dana Fletcher",
        billed=240_000, plan_discount=0, allowed=240_000,
        plan_paid=0, additional_savings=0, deductible=0,
        coinsurance=0, copay=0, not_covered=0, your_cost=0,
    )
    db.add(c)
    db.commit()

    resp = client.get("/api/matches/suggestions")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["submission"]["id"] == sub["id"]
    assert [c["claim_number"] for c in body[0]["candidates"]] == ["CLM-JORDAN"]


def test_multiple_claims_linked_to_one_submission(client, db):
    sub = _create_submission(client)
    _add_claim(db, "CLM-001")
    _add_claim(db, "CLM-002")
    r1 = client.post("/api/matches", json={
        "submission_id": sub["id"], "anthem_claim_number": "CLM-001", "match_type": "manual",
    })
    r2 = client.post("/api/matches", json={
        "submission_id": sub["id"], "anthem_claim_number": "CLM-002", "match_type": "manual",
    })
    assert r1.status_code == 201
    assert r2.status_code == 201

    fetched = client.get(f"/api/submissions/{sub['id']}").json()
    assert fetched["anthem_claim_count"] == 2
    assert {c["claim_number"] for c in fetched["matched_claims"]} == {"CLM-001", "CLM-002"}


def test_batch_match_links_all_and_deduplicates_aliases(client, db):
    sub = client.post("/api/submissions", json={
        **SUBMISSION_BODY,
        "provider_name": "Bluebird Speech",
        "expected_reimbursement": 240_000,
    }).json()
    for num in ("CLM-B1", "CLM-B2"):
        db.add(AnthemClaim(
            claim_number=num, claim_type="Medical", patient_name="Alex",
            service_date=date(2026, 4, 28), status="Approved",
            provider_name="Patient View Only",
            billed=120_000, plan_discount=0, allowed=120_000,
            plan_paid=90_000, additional_savings=0, deductible=0,
            coinsurance=30_000, copay=0, not_covered=0, your_cost=30_000,
        ))
    db.commit()

    resp = client.post("/api/matches/batch", json={
        "submission_id": sub["id"],
        "anthem_claim_numbers": ["CLM-B1", "CLM-B2", "CLM-B1"],
        "match_type": "confirmed",
    })
    assert resp.status_code == 201
    assert resp.json()["anthem_claim_numbers"] == ["CLM-B1", "CLM-B2"]

    fetched = client.get(f"/api/submissions/{sub['id']}").json()
    assert fetched["anthem_claim_count"] == 2
    assert fetched["anthem_plan_paid"] == 180_000
    assert fetched["anthem_totals"]["billed"] == 240_000
    assert fetched["anthem_totals"]["coinsurance"] == 60_000
    assert fetched["flags"] == []

    # Provider alias learned once without unique-constraint collision
    aliases = client.get("/api/providers/aliases").json()
    assert len(aliases) == 1
    assert aliases[0]["canonical_name"] == "bluebird speech"
    assert aliases[0]["anthem_name"] == "patient view only"


def test_delete_single_match_preserves_other_linked_claims(client, db):
    sub = _create_submission(client)
    _add_claim(db, "CLM-001")
    _add_claim(db, "CLM-002")
    client.post("/api/matches/batch", json={
        "submission_id": sub["id"],
        "anthem_claim_numbers": ["CLM-001", "CLM-002"],
        "match_type": "manual",
    })
    resp = client.delete(f"/api/matches/{sub['id']}/CLM-001")
    assert resp.status_code == 204

    fetched = client.get(f"/api/submissions/{sub['id']}").json()
    assert [c["claim_number"] for c in fetched["matched_claims"]] == ["CLM-002"]

    # Deleting a non-linked claim returns 404
    assert client.delete(f"/api/matches/{sub['id']}/CLM-001").status_code == 404
