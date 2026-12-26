from pathlib import Path
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

_DATA_DIR = Path(__file__).parent.parent.parent / "data"
DATABASE_URL = f"sqlite:///{_DATA_DIR / 'claims.db'}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    """FastAPI dependency — yields a DB session, closes on exit."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _migrate(eng=engine) -> None:
    """Apply lightweight, idempotent column additions that create_all can't do.

    SQLAlchemy's create_all only creates missing tables, never ALTERs existing
    ones, so columns added to a model after a DB was first created need a manual
    ALTER. Each step checks the live schema first and is safe to run repeatedly.
    """
    inspector = inspect(eng)
    tables = set(inspector.get_table_names())
    if "submissions" in tables:
        cols = {c["name"] for c in inspector.get_columns("submissions")}
        if "escalated_at" not in cols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE submissions ADD COLUMN escalated_at DATETIME"))
        if "superseded_by_id" not in cols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE submissions ADD COLUMN superseded_by_id VARCHAR"))
        if "resolved_at" not in cols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE submissions ADD COLUMN resolved_at DATETIME"))
        if "resolved_flags" not in cols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE submissions ADD COLUMN resolved_flags VARCHAR"))
        if "service_date_end" not in cols:
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE submissions ADD COLUMN service_date_end DATE"))

    if "matches" in tables:
        pk_cols = inspector.get_pk_constraint("matches").get("constrained_columns") or []
        if pk_cols == ["submission_id"]:
            if "old_matches" in tables:
                raise RuntimeError(
                    "Cannot migrate matches table: 'old_matches' backup table already exists"
                )
            with eng.begin() as conn:
                conn.execute(text("ALTER TABLE matches RENAME TO old_matches"))
                conn.execute(text(
                    "CREATE TABLE matches ("
                    "anthem_claim_number VARCHAR NOT NULL, "
                    "submission_id VARCHAR NOT NULL, "
                    "match_type VARCHAR(9) NOT NULL, "
                    "matched_at DATETIME NOT NULL, "
                    "confirmed_at DATETIME, "
                    "PRIMARY KEY (anthem_claim_number), "
                    "FOREIGN KEY(submission_id) REFERENCES submissions (id), "
                    "FOREIGN KEY(anthem_claim_number) REFERENCES anthem_claims (claim_number)"
                    ")"
                ))
                conn.execute(text(
                    "INSERT INTO matches "
                    "(anthem_claim_number, submission_id, match_type, matched_at, confirmed_at) "
                    "SELECT anthem_claim_number, submission_id, match_type, matched_at, confirmed_at "
                    "FROM old_matches"
                ))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_matches_submission_id "
                    "ON matches (submission_id)"
                ))
        elif pk_cols == ["anthem_claim_number"]:
            with eng.begin() as conn:
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_matches_submission_id "
                    "ON matches (submission_id)"
                ))

    if "anthem_claims" in tables:
        # Claims ingested before the rename hold Anthem's wire word "Deleted" for
        # what its portal calls "Missing Info: New Claim Needed" (see
        # ingest._STATUS_BY_WIRE). Rewrite them so one vocabulary is stored.
        # The status column is a plain VARCHAR with no CHECK constraint, and
        # SQLite does not enforce declared lengths, so the longer word fits.
        with eng.begin() as conn:
            conn.execute(text(
                "UPDATE anthem_claims SET status = 'Missing Info' WHERE status = 'Deleted'"
            ))


def init_db() -> None:
    """Create all tables, then apply migrations. Safe to call multiple times."""
    from app.models import Base
    Base.metadata.create_all(bind=engine)
    _migrate()
