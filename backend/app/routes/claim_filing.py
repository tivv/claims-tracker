from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import automation, extraction
from app.database import get_db
from app.models import Submission
from app.schemas import ClaimFilingStatus
from app.storage import get_storage

router = APIRouter()


class DraftActionRequest(BaseModel):
    action: Literal["continue_draft", "delete_draft"]


@router.post("/submissions/{id}/file-with-anthem/run", status_code=202)
def file_with_anthem_run(id: str, db: Session = Depends(get_db)):
    """Drive Anthem's claim wizard for this submission. The wizard is only taken
    as far as the upload step — the user finishes and confirms it themselves."""
    sub = db.get(Submission, id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    if not sub.pdf_path:
        raise HTTPException(status_code=400, detail="Submission has no PDF to upload")
    started = automation.run_claim_filing(
        submission_id=sub.id,
        member_name=sub.member_name,
        pdf_key=sub.pdf_path,
        amount_billed_cents=sub.amount_billed,
    )
    if not started:
        return {"detail": "Automation already running"}
    return {"detail": "Claim filing started"}


@router.get("/claim-filing/status", response_model=ClaimFilingStatus)
def claim_filing_status():
    state = automation.get_claim_filing_status()
    return ClaimFilingStatus(
        status=state["status"],
        submission_id=state.get("submission_id"),
        last_run_at=state.get("last_run_at"),
        summary=state.get("summary"),
        handoff=state.get("handoff"),
    )


@router.post("/claim-filing/fill-lines")
def claim_filing_fill_lines(db: Session = Depends(get_db)):
    """Extract all service lines from the active claim's PDF via LLM and send
    them to the open Anthem browser window to fill missing lines."""
    state = automation.get_claim_filing_status()
    if state.get("status") != "running" or not state.get("submission_id"):
        raise HTTPException(status_code=409, detail="No active claim filing run")
    sub = db.get(Submission, state["submission_id"])
    if not sub or not sub.pdf_path:
        raise HTTPException(status_code=404, detail="Submission PDF not found")
    try:
        pdf_bytes = get_storage().get(sub.pdf_path)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not read stored PDF: {e}")
    res = extraction.extract_service_lines(pdf_bytes)
    if not res.configured:
        raise HTTPException(status_code=400, detail="No Gemini or Anthropic API key configured")
    if res.error:
        raise HTTPException(status_code=502, detail=f"LLM extraction failed: {res.error}")
    if not res.lines:
        raise HTTPException(status_code=422, detail="No service lines could be extracted from the PDF")
    if not automation.request_claim_filing_fill([line.model_dump() for line in res.lines]):
        raise HTTPException(status_code=409, detail="Claim filing run is no longer active")
    return {
        "detail": "Filling service lines",
        "line_count": len(res.lines),
        "total_cents": res.total_cents,
    }


@router.post("/claim-filing/draft-action")
def claim_filing_draft_action(body: DraftActionRequest):
    """Continue or delete an unfinished Anthem draft that blocked the wizard."""
    if not automation.request_claim_filing_action({"action": body.action}):
        raise HTTPException(status_code=409, detail="No active claim filing run")
    return {"detail": body.action}


@router.post("/claim-filing/cancel")
def claim_filing_cancel():
    """Cancel any currently running Playwright automation and close its browser."""
    cancelled = automation.cancel_running_automation()
    return {"detail": "Cancelled" if cancelled else "No active automation"}
