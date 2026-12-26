from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerts import compute_flags
from app.claim_summary import get_coinsurance_pcts
from app.config import plan_year_dates
from app.database import get_db
from app.models import Submission
from app.routes.submissions import _load_options, latest_ingest_at
from app.schemas import DashboardAlert, DashboardCounts, DashboardResponse

router = APIRouter()


@router.get("/dashboard", response_model=DashboardResponse)
def get_dashboard(year: Optional[int] = None, db: Session = Depends(get_db)):
    if year is None:
        year = date.today().year
    start, end = plan_year_dates(year)
    submissions = db.scalars(
        select(Submission)
        .where(Submission.service_date >= start, Submission.service_date <= end)
        .options(*_load_options())
    ).all()

    counts = DashboardCounts()
    alerts: list[DashboardAlert] = []
    latest_ingest = latest_ingest_at(db)
    in_pct, oon_pct = get_coinsurance_pcts(db)

    for sub in submissions:
        flags = compute_flags(
            sub, sub.matches, latest_ingest_at=latest_ingest, in_pct=in_pct, oon_pct=oon_pct
        )
        for flag in flags:
            alerts.append(DashboardAlert(
                submission_id=sub.id,
                flag=flag.flag,
                severity=flag.severity,
                details=flag.details,
            ))
            if flag.flag == "MISSING":
                counts.missing += 1
            elif flag.flag == "STALE_PENDING":
                counts.stale_pending += 1
            elif flag.flag == "DENIED":
                counts.denied += 1
            elif flag.flag == "NEEDS_REFILE":
                counts.needs_refile += 1
            elif flag.flag == "UNDERPAID":
                counts.underpaid += 1
            elif flag.flag == "BILLED_MISMATCH":
                counts.billed_mismatch += 1
            elif flag.flag == "PROCESSED_AS_OON":
                counts.processed_as_oon += 1
            elif flag.flag == "OVERPAID":
                counts.overpaid += 1
            elif flag.flag == "VANISHED":
                counts.vanished += 1
            elif flag.flag == "UNSUBMITTED":
                counts.unsubmitted += 1

    # Sort: red first, then yellow, then info
    severity_order = {"red": 0, "yellow": 1, "info": 2}
    alerts.sort(key=lambda a: severity_order.get(a.severity, 99))

    return DashboardResponse(counts=counts, alerts=alerts)
