import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool

from app.database import _migrate
from app.models import Base


def _legacy_engine():
    """Create an in-memory SQLite DB matching the exact pre-migration 1:1 schema."""
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with eng.begin() as conn:
        conn.execute(text(
            "CREATE TABLE submissions ("
            "id VARCHAR NOT NULL PRIMARY KEY, "
            "member_name VARCHAR NOT NULL, "
            "provider_name VARCHAR NOT NULL, "
            "service_date DATE NOT NULL, "
            "amount_billed INTEGER NOT NULL, "
            "expected_reimbursement INTEGER NOT NULL, "
            "network_treatment VARCHAR(20) NOT NULL, "
            "submitted_date DATE, "
            "submission_method VARCHAR(6) NOT NULL, "
            "pdf_path VARCHAR, "
            "notes VARCHAR, "
            "escalated_at DATETIME, "
            "resolved_at DATETIME, "
            "resolved_flags VARCHAR, "
            "superseded_by_id VARCHAR, "
            "created_at DATETIME NOT NULL, "
            "updated_at DATETIME NOT NULL"
            ")"
        ))
        conn.execute(text(
            "CREATE TABLE anthem_claims ("
            "claim_number VARCHAR NOT NULL PRIMARY KEY, "
            "status VARCHAR(12) NOT NULL"
            ")"
        ))
        conn.execute(text(
            "CREATE TABLE matches ("
            "submission_id VARCHAR NOT NULL, "
            "anthem_claim_number VARCHAR NOT NULL, "
            "match_type VARCHAR(9) NOT NULL, "
            "matched_at DATETIME NOT NULL, "
            "confirmed_at DATETIME, "
            "PRIMARY KEY (submission_id), "
            "FOREIGN KEY(submission_id) REFERENCES submissions (id), "
            "UNIQUE (anthem_claim_number), "
            "FOREIGN KEY(anthem_claim_number) REFERENCES anthem_claims (claim_number)"
            ")"
        ))
        conn.execute(text(
            "INSERT INTO submissions (id, member_name, provider_name, service_date, "
            "amount_billed, expected_reimbursement, network_treatment, submission_method, "
            "created_at, updated_at) VALUES "
            "('sub-1', 'Alex', 'Prov A', '2026-01-10', 480500, 480500, 'out_of_network', 'portal', '2026-01-10 00:00:00', '2026-01-10 00:00:00'), "
            "('sub-2', 'Alex', 'Prov B', '2026-02-01', 100000, 100000, 'out_of_network', 'portal', '2026-02-01 00:00:00', '2026-02-01 00:00:00')"
        ))
        conn.execute(text(
            "INSERT INTO anthem_claims (claim_number, status) VALUES "
            "('CLM-1', 'Approved'), ('CLM-2', 'Approved'), ('CLM-3', 'Approved')"
        ))
        conn.execute(text(
            "INSERT INTO matches (submission_id, anthem_claim_number, match_type, matched_at, confirmed_at) VALUES "
            "('sub-1', 'CLM-1', 'auto', '2026-04-06 10:00:00', NULL), "
            "('sub-2', 'CLM-2', 'confirmed', '2026-04-07 10:00:00', '2026-04-07 11:00:00')"
        ))
    return eng


def test_migrate_renames_to_old_matches_and_enables_1_to_n():
    eng = _legacy_engine()
    _migrate(eng)

    insp = inspect(eng)
    tables = set(insp.get_table_names())
    assert "matches" in tables
    assert "old_matches" in tables

    # New PK is anthem_claim_number, and submission_id is indexed
    assert insp.get_pk_constraint("matches")["constrained_columns"] == ["anthem_claim_number"]
    indexes = {idx["name"] for idx in insp.get_indexes("matches")}
    assert "ix_matches_submission_id" in indexes

    # submissions gained service_date_end
    sub_cols = {c["name"] for c in insp.get_columns("submissions")}
    assert "service_date_end" in sub_cols

    # Both matches and old_matches preserve the original rows
    with eng.begin() as conn:
        new_rows = conn.execute(text(
            "SELECT submission_id, anthem_claim_number, match_type, matched_at, confirmed_at "
            "FROM matches ORDER BY anthem_claim_number"
        )).all()
        old_rows = conn.execute(text(
            "SELECT submission_id, anthem_claim_number, match_type, matched_at, confirmed_at "
            "FROM old_matches ORDER BY anthem_claim_number"
        )).all()
        assert new_rows == old_rows
        assert len(new_rows) == 2

        # Multiple claims can now link to the same submission_id
        conn.execute(text(
            "INSERT INTO matches (anthem_claim_number, submission_id, match_type, matched_at) "
            "VALUES ('CLM-3', 'sub-1', 'manual', '2026-04-08 10:00:00')"
        ))
        sub1_claims = conn.execute(text(
            "SELECT anthem_claim_number FROM matches WHERE submission_id = 'sub-1' ORDER BY anthem_claim_number"
        )).scalars().all()
        assert sub1_claims == ["CLM-1", "CLM-3"]


def test_migrate_matches_is_idempotent():
    eng = _legacy_engine()
    _migrate(eng)
    _migrate(eng)

    insp = inspect(eng)
    assert insp.get_pk_constraint("matches")["constrained_columns"] == ["anthem_claim_number"]
    with eng.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM matches")).scalar() == 2
        assert conn.execute(text("SELECT COUNT(*) FROM old_matches")).scalar() == 2


def test_migrate_refuses_to_overwrite_existing_old_matches():
    eng = _legacy_engine()
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE old_matches (id INTEGER PRIMARY KEY)"))
    with pytest.raises(RuntimeError, match="old_matches"):
        _migrate(eng)


def test_fresh_db_has_new_schema_and_no_old_matches():
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(bind=eng)
    _migrate(eng)

    insp = inspect(eng)
    assert insp.get_pk_constraint("matches")["constrained_columns"] == ["anthem_claim_number"]
    assert "old_matches" not in insp.get_table_names()
    assert "service_date_end" in {c["name"] for c in insp.get_columns("submissions")}
