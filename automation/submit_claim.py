"""
File an out-of-network medical claim with Anthem.

Drives Anthem's claim wizard as far as the upload step: Medical → "Doctor or
other medical specialist" → patient → claims submission requirements → upload
the PDF → wait out Anthem's file processing. Then STOPS on the "Claim details"
step and hands the browser to the user, who checks the extracted data, completes
the remaining steps and clicks Submit. Nothing is ever filed without a human.

Stopping there is not just caution about filing. "Claim details" is where
Anthem shows what *its* extraction read off the PDF ("Here's what we found in
your claim") — provider NPI, tax ID, diagnosis and procedure codes, amounts.
That page ships with errors (a 9-digit provider ZIP flagged as invalid on the
run this was written against), and every field feeds a real reimbursement
claim, so a human reviews it.

Inputs come from env vars (set by backend/app/automation.py:run_claim_filing):
    CLAIM_SUBMISSION_ID (logging only), CLAIM_MEMBER, CLAIM_PDF_PATH
    CLAIM_DRY_RUN=1 stops before the upload step — uploading is what makes
    Anthem save a draft, so everything above it stays repeatable against the
    real site with no side effects.

Usage (manual):
    CLAIM_MEMBER="Nolan" CLAIM_PDF_PATH=/tmp/claim.pdf \
        python automation/submit_claim.py
"""
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from playwright.sync_api import Page, sync_playwright

import auth

QUESTIONNAIRE_URL = "https://membersecure.anthem.com/member/claims/submission/questionnaire"

# Hold the window open for the user to finish Claim details → Additional
# information → Reimbursement → Submit. Sized (with the login
# wait and the processing poll) below _FILING_TIMEOUT_S in
# backend/app/automation.py so we exit cleanly rather than being killed.
_HANDOFF_TIMEOUT_MS = 900_000  # 15 min
# A failed run leaves the window open so the user can see what happened and
# finish by hand — but only briefly. Reusing the 15-minute handoff hold here
# turned a 60-second auth error into a 16-minute silent hang.
_ERROR_REVIEW_TIMEOUT_MS = 180_000  # 3 min
# The questionnaire page must actually render. Generous because auth.login can
# return early on an expired-but-cookied session — this is where the user gets
# time to sign in in the open window.
_READY_TIMEOUT_MS = 240_000
# Anthem scans/OCRs the upload on "Processing files" before enabling Continue.
_PROCESSING_TIMEOUT_MS = 180_000

# ── Selectors ────────────────────────────────────────────────────────────────
# Anthem's claims flow is a react-native-web micro-app: its controls are <div>s
# carrying a role and a data-testid — never <button> or <a>. Tag-based selectors
# ('button:has-text(...)') and get_by_role("button") therefore match nothing,
# which is exactly how the pre-2026-08 version of this file broke: the text was
# on the page, but nothing clickable held it.
#
# Prefer data-testid. The css-*/r-* class names are generated per build and are
# never usable. Text/aria fallbacks sit one layer down so a renamed testid
# degrades instead of failing outright.

_MEDICAL_GET_STARTED = [
    '[data-testid="claims.claimSubmissionTypeCard.card-MEDICAL_CLAIMS-button"]',
    '[aria-label="Get Started with Medical"]',
    # Legacy markup, kept in case Anthem rolls back.
    '[class*="card"]:has-text("Medical") button:has-text("Get Started")',
]
_DOCTOR_OPTION = "Doctor or other medical specialist"
_CLAIM_TYPE_NEXT = ['[data-testid="claims.claimsSubmissionFormTypeSelection.next-button"]']
_PATIENT_TRIGGER = [
    '[data-testid="claims.patientDetails.patient-dropdown"]',
    '[role="combobox"][aria-label*="Patient name" i]',
    '[role="combobox"]',
]
# The node that HOLDS the chosen name, which is not the node you click.
# `patient-dropdown` is a wrapper <div>; the value lives in the <input> one
# level down, and that input drops its role and aria-label once the menu
# closes, so it can only be reached by its own testid or by descent.
_PATIENT_VALUE = [
    '[data-testid="claims.patientDetails.patient-dropdown-search"]',
    '[data-testid="claims.patientDetails.patient-dropdown"] input',
    'input[role="combobox"]',
]
_PATIENT_NEXT = ['[data-testid="claims.patientDetails.next-button"]']
_REQUIREMENTS_NEXT = ['[data-testid="claims.claimSubmissionRequirements.next-button"]']
_UPLOAD_DROPZONE_BUTTON = [
    '[data-testid="documentUpload-document-documentUpload-dropZone-select-button"]',
]
_UPLOAD_NEXT = ['[data-testid="stepNavigationButtons-continue-button"]']
_PROCESSING_CONTINUE = ['[data-testid="claims.fileProcessor.continueButton"]']
_NEXT_BUTTON = ["Next", "Continue"]
_UPLOAD_BUTTON = ["Select document(s) to upload", "Select Document(s) to Upload", "Upload"]

# Step gates. Each is a selector that exists ONLY on its own step.
#
# Body text cannot gate these steps: every ai-flow page renders the full
# sub-step list ("Upload files … Processing files … Claim details …") in its
# progress rail, so waiting for the text "Claim details" returns true while
# still sitting on Processing — the same skip-a-step failure the old five-page
# "Step N of 5" needles were written to prevent.
_STEP_LANDING = '[data-testid="claims.claimSubmissionTypes.card-list"]'
_STEP_CLAIM_TYPE = '[data-testid="claims.claimsSubmissionFormTypeSelection.options-card"]'
_STEP_PATIENT = '[data-testid="claims.patientDetails.patient-dropdown"]'
# "Claims submission requirements" — a read-only interstitial Anthem inserted
# between the patient page and the upload page (seen 2026-09-01). Nothing on it
# to fill in, but the wizard will not move past it on its own.
_STEP_REQUIREMENTS = '[data-testid="claims.claimSubmissionRequirements.title"]'
_STEP_UPLOAD = '[data-testid="documentUpload-document-documentUpload-dropZone"]'
_STEP_PROCESSING = '[data-testid="claims.fileProcessor.continueButton"]'
_STEP_CLAIM_DETAILS = '[data-testid="groupRenderer-claimDetailsFound.title"]'

# Draft-blocked list controls (verified 2026-12-12 via probe_claim_wizard.py).
_DRAFT_CARD = '[data-testid="claims.draftClaimCardDesktop.draft-card-0"]'
_DRAFT_CONTINUE = '[data-testid="claims.draftActionButtons.continue-0"]'
_DRAFT_DELETE = '[data-testid="claims.draftActionButtons.delete-0"]'

# Claim details service-line table and inline Add-line form (verified 2026-12-12
# via probe_claim_wizard.py --follow).
_SERVICE_ADD_BUTTON = '[data-testid="repeatableGroup-add-button-serviceList"]'
_SERVICE_SAVE_BUTTON = '[data-testid="repeatableGroup-inline-save-serviceList"]'
_SERVICE_DISCARD_BUTTON = '[data-testid="repeatableGroup-inline-discard-serviceList"]'
_SERVICE_CODE_CELLS = '[data-testid^="serviceList.procedureCode."][data-testid$=".cell"]'
_SERVICE_DATE_CELLS = '[data-testid^="serviceList.serviceDate."][data-testid$=".cell"]'
_SERVICE_AMOUNT_CELLS = '[data-testid^="serviceList.amount."][data-testid$=".cell"]'
_SERVICE_LOCATION_CELLS = '[data-testid^="serviceList.serviceLocation."][data-testid$=".cell"]'
_LINE_CODE_INPUT = 'input[aria-label="service information, Procedure code"]'
_LINE_MODIFIER_INPUT = 'input[aria-label="service information, Modifier"]'
_LINE_AMOUNT_INPUT = 'input[aria-label="service information, Amount (USD)"]'
_LINE_DATE_INPUT = 'input[aria-label^="service information, Service date"]'
_LINE_LOCATION_TRIGGER = '[aria-label="service information, Service location"]'
_LINE_SESSIONS_INPUT = 'input[aria-label="service information, Number of sessions"]'
_LINE_MODIFIER_ERROR = '[data-testid*=".modifier-error-"]'

# Banner text that means Anthem rejected the upload outright — fail fast rather
# than polling for the full processing timeout.
_UPLOAD_REJECTED = ("could not be processed", "upload failed", "unsupported file")

# Anthem refuses to start a new claim while an unfinished draft exists and
# diverts the wizard to the draft list. Every abandoned run leaves one behind,
# so this is a routine state, not an exotic one — detect it and say so rather
# than timing out on whichever page we were expecting.
_DRAFT_BLOCK = "continue or delete your draft submissions"


class AmbiguousPatientError(RuntimeError):
    """Zero or 2+ dropdown options matched the member — refuse to guess."""


class DraftSubmissionBlockedError(RuntimeError):
    """An unfinished draft in Anthem is blocking any new claim."""


# ── Patient matching (pure, unit-tested) ─────────────────────────────────────

_DOB_SUFFIX = re.compile(r"\s*\(\s*\d{1,2}/\d{1,2}/\d{4}\s*\)\s*$")
_PLACEHOLDER = re.compile(r"^\s*(select a patient|select|choose|--)", re.I)


def _normalize_name(raw: str) -> tuple[str, str]:
    """"JOHN G O'LEARY (01/19/1981)" -> ("john", "oleary").

    Strips the trailing (DOB), reorders "Last, First" to "First Last",
    lowercases, drops punctuation so O'LEARY and OLeary agree, and removes
    middle initials (single-letter interior tokens). Returns (first, last);
    last is "" for single-token names like "Newborn".
    """
    s = _DOB_SUFFIX.sub("", raw or "").strip()
    if "," in s:
        last_part, first_part = s.split(",", 1)
        if first_part.strip():
            s = f"{first_part} {last_part}"
    s = re.sub(r"[^a-z0-9 ]", "", s.lower())
    parts = [p for p in s.split() if p]
    if len(parts) >= 3:
        parts = [parts[0]] + [p for p in parts[1:-1] if len(p) > 1] + [parts[-1]]
    if not parts:
        return "", ""
    return parts[0], (parts[-1] if len(parts) > 1 else "")


def match_patient_options(options: list[str], member: str) -> list[str]:
    """Dropdown options matching the submission's member_name.

    Compares first names always, and surnames only when BOTH sides have one —
    submissions store either "Nolan" or "Nolan O'Leary", and the "Newborn"
    option has no surname at all. Also accepts reversed "Last First" order
    when both sides have two names (extractors may output either order, with
    or without a comma). Returns every hit; the caller refuses to act unless
    there is exactly one.
    """
    m_first, m_last = _normalize_name(member)
    if not m_first:
        return []
    hits = []
    for opt in options:
        if _PLACEHOLDER.match(opt or ""):
            continue
        o_first, o_last = _normalize_name(opt)
        direct = o_first == m_first and (not m_last or not o_last or m_last == o_last)
        swapped = bool(m_last and o_last) and (o_first == m_last and o_last == m_first)
        if direct or swapped:
            hits.append(opt)
    return hits


def _one_match(options: list[str], member: str) -> str:
    hits = match_patient_options(options, member)
    if len(hits) == 1:
        return hits[0]
    raise AmbiguousPatientError(
        f"Could not pick the patient for member {member!r}: "
        f"{len(hits)} of {len(options)} options matched ({hits or 'none'}). "
        f"Options offered: {options}. "
        "Choose the patient in the open browser window and continue there."
    )


# ── Page helpers ─────────────────────────────────────────────────────────────

def _wait_for_close(page: Page, timeout_ms: int = _HANDOFF_TIMEOUT_MS) -> None:
    """Block until the user closes the window (or the hold elapses)."""
    try:
        page.wait_for_event("close", timeout=timeout_ms)
    except Exception:
        pass


def _save_error_screenshot(page: Page) -> None:
    try:
        path = Path(__file__).parent.parent / "data" / "claim_filing_last_error.png"
        page.screenshot(path=str(path))
        print(f"Saved screenshot to {path}")
    except Exception:
        pass


def _body_text(page: Page) -> str:
    try:
        return (page.inner_text("body") or "").lower()
    except Exception:
        return ""


def _raise_if_draft_blocked(body: str) -> None:
    """Anthem parks the wizard on the draft list instead of the page we wanted."""
    if _DRAFT_BLOCK in body:
        raise DraftSubmissionBlockedError(
            "Anthem has an unfinished draft submission and won't start a new claim "
            "until it's dealt with. Open the Claim Submission Center in the browser "
            "window and either Continue that draft (to finish it) or Delete it, then "
            "run this again."
        )


def _wait_for_any_step(page: Page, steps: dict[str, str], what: str,
                       timeout_ms: int = 30_000, poll_ms: int = 500,
                       clock=time.monotonic) -> str:
    """Block until one of several step gates exists; return its key.

    Anthem adds and removes interstitials without warning (the "Claims
    submission requirements" screen appeared between the patient and upload
    steps in 2026-09), so a step that may or may not be there has to be waited
    for alongside the one after it rather than gated on alone.

    Draft-blocking is checked on every poll: Anthem answers a blocked claim by
    diverting to the draft list, where none of these steps will ever appear.
    """
    deadline = clock() + timeout_ms / 1000
    while True:
        for key, selector in steps.items():
            try:
                if page.locator(selector).count() > 0:
                    return key
            except Exception:
                pass
        body = _body_text(page)
        _raise_if_draft_blocked(body)
        if "check your network" in body:
            try:
                retry = page.get_by_role("button", name="Retry", exact=False).first
                if retry.count() > 0:
                    print("Anthem showed 'check your network' — clicking Retry…")
                    retry.click(timeout=5_000)
            except Exception:
                pass
        if clock() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for {what} (looking for "
                f"{' or '.join(steps.values())}) after {timeout_ms // 1000}s. "
                f"Current URL: {page.url}. "
                "Update submit_claim.py if Anthem changed their wizard."
            )
        page.wait_for_timeout(poll_ms)


def _wait_for_step(page: Page, selector: str, what: str, timeout_ms: int = 30_000,
                   poll_ms: int = 500, clock=time.monotonic) -> None:
    """Block until `selector` — a control unique to one wizard step — exists.

    The selector form of _wait_for_page, and the right gate for the ai-flow
    steps, whose body text is not step-specific.
    """
    _wait_for_any_step(page, {what: selector}, what, timeout_ms=timeout_ms,
                       poll_ms=poll_ms, clock=clock)


def _click_text(page: Page, texts: list[str], name: str) -> None:
    for t in texts:
        try:
            page.get_by_text(t, exact=False).first.click(timeout=10_000)
            return
        except Exception:
            continue
    raise RuntimeError(
        f"Could not find {name}.\n"
        f"Texts tried: {texts}\n"
        f"Update submit_claim.py if Anthem changed their wizard."
    )


def _click_button(page: Page, names: list[str], what: str) -> None:
    """Click a wizard button. Prefers the button role, falling back to text so
    it tolerates minor markup differences."""
    for n in names:
        try:
            page.get_by_role("button", name=n, exact=False).first.click(timeout=8_000)
            return
        except Exception:
            continue
    _click_text(page, names, what)


def _click_selector(page: Page, selectors: list[str], what: str,
                    fallback_texts: list[str] | None = None) -> None:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() == 0:
                continue
            loc.click(timeout=8_000)
            return
        except Exception:
            continue
    if fallback_texts:
        _click_button(page, fallback_texts, what)
        return
    raise RuntimeError(
        f"Could not find {what}.\n"
        f"Selectors tried: {selectors}\n"
        f"Update submit_claim.py if Anthem changed their wizard."
    )


def _check_radio(page: Page, label: str, what: str) -> None:
    """Select a radio option.

    Anthem's radios are <div role="radio" aria-label="..."> with no <input>
    behind them, so a plain click is the reliable action; check() is kept as a
    fallback for a native control.
    """
    radio = page.get_by_role("radio", name=label, exact=False).first
    try:
        radio.click(timeout=8_000)
        if (radio.get_attribute("aria-checked") or "true").lower() != "false":
            return
    except Exception:
        pass
    try:
        radio.check(timeout=8_000)
        return
    except Exception:
        pass
    _click_text(page, [label], what)


def _upload_document(page: Page, pdf_path: str) -> None:
    """Attach the PDF. Sets the hidden file input directly (no native dialog);
    falls back to the file chooser."""
    try:
        page.locator('input[type="file"]').first.set_input_files(pdf_path, timeout=10_000)
        return
    except Exception:
        pass
    with page.expect_file_chooser(timeout=15_000) as fc:
        _click_selector(page, _UPLOAD_DROPZONE_BUTTON, "the upload button",
                        fallback_texts=_UPLOAD_BUTTON)
    fc.value.set_files(pdf_path)


def _is_enabled(btn) -> bool:
    """Playwright's is_enabled() only understands the native `disabled`
    attribute; this wizard's Next may be greyed out via aria-disabled or a
    class instead."""
    try:
        if not btn.is_enabled():
            return False
        if (btn.get_attribute("aria-disabled") or "").lower() == "true":
            return False
        if btn.get_attribute("disabled") is not None:
            return False
        return "disabled" not in (btn.get_attribute("class") or "").lower()
    except Exception:
        return False


def wait_for_processing_done(page: Page, timeout_ms: int = _PROCESSING_TIMEOUT_MS,
                             poll_ms: int = 1_000, clock=time.monotonic) -> bool:
    """Poll the "Processing files" step until Anthem finishes scanning the PDF.

    Returns True if Continue became clickable and the caller should click it,
    False if the wizard advanced to "Claim details" on its own — in which case
    clicking Continue again would skip a step. Raises if Anthem rejected the
    upload, or on timeout.
    """
    deadline = clock() + timeout_ms / 1000
    while True:
        if page.locator(_STEP_CLAIM_DETAILS).count() > 0:
            print("Wizard auto-advanced past processing.")
            return False
        body = _body_text(page)
        for bad in _UPLOAD_REJECTED:
            if bad in body:
                raise RuntimeError(
                    f"Anthem rejected the uploaded PDF ({bad!r}). "
                    "Check the file in the open browser window."
                )
        # Re-resolve each poll: the button node is replaced when processing ends.
        btn = page.locator(_PROCESSING_CONTINUE[0]).last
        if btn.count() and _is_enabled(btn):
            return True
        if clock() >= deadline:
            raise RuntimeError(
                "Continue never became enabled on the 'Processing files' step after "
                f"{timeout_ms // 1000}s. Anthem may still be scanning the PDF, or the "
                "button markup changed — update _PROCESSING_CONTINUE in submit_claim.py."
            )
        page.wait_for_timeout(poll_ms)


def _select_patient(page: Page, member: str) -> str:
    """Pick the patient from the "Patient name" dropdown.

    The control is a role=combobox that opens a role=option list; there is no
    native <select> behind it, so the options have to be read from the open
    menu. Options are plain names ("NOLAN F O'LEARY") — Anthem dropped the
    trailing (DOB) that used to disambiguate them, so identical first names in
    one household are now distinguishable only by surname. That is precisely
    why _one_match refuses to act on anything but a single hit.
    """
    _click_selector(page, _PATIENT_TRIGGER, "the Patient name dropdown")
    page.wait_for_timeout(750)

    opts = page.get_by_role("option")
    if opts.count() == 0:
        opts = page.locator('[role="option"], li[class*="option"], li[role="menuitem"]')
    options = [t.strip() for t in opts.all_text_contents()]
    chosen = _one_match(options, member)

    # Click the option element itself rather than its text: the chosen name also
    # renders in the combobox once selected, so a text click can hit the wrong node.
    try:
        page.get_by_role("option", name=chosen, exact=True).first.click(timeout=8_000)
    except Exception:
        page.get_by_text(chosen, exact=True).first.click(timeout=8_000)

    print(f"Selected patient: {chosen}")

    if not _selection_took(page, chosen):
        raise RuntimeError(
            f"Patient selection did not take effect (expected {chosen!r} in the "
            "Patient name field). Pick the patient in the open browser window."
        )
    return chosen


def _control_value(page: Page, selectors: list[str]) -> str:
    """The current value of a form control, whichever way it stores one.

    Two passes, and the order matters. inner_text() is checked only after every
    selector's real value has been tried, because a wrapper element's inner_text
    is its floating label — a truthy string that is not a value. Returning it
    early is what made the 2026-09-01 failure silent: the first selector
    answered "Patient name*" and the fallbacks were never reached.
    """
    def _resolve(sel):
        try:
            loc = page.locator(sel).first
            return loc if loc.count() else None
        except Exception:
            return None

    found = [loc for loc in (_resolve(s) for s in selectors) if loc is not None]
    for reads in ((lambda loc: loc.input_value(timeout=2_000),
                   lambda loc: loc.get_attribute("value")),
                  (lambda loc: loc.inner_text(),)):
        for loc in found:
            for read in reads:
                try:
                    value = read(loc)
                except Exception:
                    continue
                if value:
                    return value
    return ""


def _selection_took(page: Page, chosen: str, attempts: int = 20,
                    poll_ms: int = 250) -> bool:
    """Confirm the patient click landed — a click that hits nothing is silent.

    Reads _PATIENT_VALUE, not _PATIENT_TRIGGER: the name goes into the <input>
    nested inside the wrapper you click, and inner_text() never returns input
    values, so both the wrapper and the page body report every successful
    selection as a failure. The body is still checked as a fallback, for a
    widget that renders its selection as text.

    Polls rather than sampling once. React writes the value on a commit after
    the click event, so a single immediate read races it; attempts × poll_ms is
    the window that race gets.
    """
    first, _ = _normalize_name(chosen)
    if not first:
        return True
    for attempt in range(attempts):
        haystacks = (_control_value(page, _PATIENT_VALUE), _body_text(page))
        if any(first in re.sub(r"[^a-z0-9 ]", "", (h or "").lower())
               for h in haystacks):
            return True
        if attempt < attempts - 1:
            page.wait_for_timeout(poll_ms)
    return False


# ── Claim details total check & service-line filler ──────────────────────────

def _parse_dollars_to_cents(raw: str) -> int:
    """Parse '$20.00', '$100', or '$3,940.00' into integer cents; 0 on invalid."""
    cleaned = re.sub(r"[^0-9.]", "", raw or "")
    if not cleaned:
        return 0
    try:
        return int(round(float(cleaned) * 100))
    except ValueError:
        return 0


def diff_service_lines(
    existing: list[tuple[str, str, int]],
    extracted: list[dict],
) -> tuple[list[dict], list[tuple[str, str, int]]]:
    """Compare Anthem's table rows against LLM-extracted PDF lines.

    Returns ``(missing_from_anthem, unexpected_in_anthem)`` using a multiset
    keyed by ``(procedure_code, service_date, amount_cents)`` so duplicate
    identical lines on the same date are handled accurately.
    """
    have = Counter(
        (code.strip().upper(), svc_date.strip(), int(cents))
        for code, svc_date, cents in existing
    )
    missing: list[dict] = []
    for line in extracted:
        key = (
            str(line.get("procedure_code", "")).strip().upper(),
            str(line.get("service_date", "")).strip(),
            int(line.get("amount_cents", 0)),
        )
        if have[key] > 0:
            have[key] -= 1
        else:
            missing.append(line)

    unexpected: list[tuple[str, str, int]] = []
    for key, count in have.items():
        for _ in range(count):
            unexpected.append(key)
    return missing, unexpected


def compute_missing_lines(
    existing: list[tuple[str, str, int]],
    extracted: list[dict],
) -> list[dict]:
    """Convenience wrapper returning only the lines missing from Anthem's table."""
    missing, _ = diff_service_lines(existing, extracted)
    return missing


def _read_service_lines(page: Page) -> tuple[list[tuple[str, str, int]], int]:
    """Read (procedure_code, service_date, amount_cents) rows from Anthem's table."""
    try:
        codes = [t.strip() for t in page.locator(_SERVICE_CODE_CELLS).all_text_contents()]
        dates = [t.strip() for t in page.locator(_SERVICE_DATE_CELLS).all_text_contents()]
        amounts = [t.strip() for t in page.locator(_SERVICE_AMOUNT_CELLS).all_text_contents()]
    except Exception:
        return [], 0
    n = min(len(codes), len(dates), len(amounts))
    rows = [(codes[i].upper(), dates[i], _parse_dollars_to_cents(amounts[i])) for i in range(n)]
    return rows, sum(r[2] for r in rows)


def _write_handoff_state(path: str, data: dict) -> None:
    if not path:
        return
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(p)
    except Exception:
        pass


def _consume_action(path: str) -> dict | None:
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text())
        p.unlink(missing_ok=True)
        return data
    except Exception:
        return None


def _select_service_location(page: Page, loc: str) -> None:
    """Open the Service location dropdown and pick the requested POS code.

    Retries open+click up to 3×: Anthem's dropdown can swallow the first click
    right after filling the date input, and scrolling the page while the menu
    is open can dismiss/detach it mid-click.
    """
    target_sel = f'[data-testid$="-item-{loc}"]'
    fallback_sel = '[data-testid$="-item-11"]'
    trigger = page.locator(_LINE_LOCATION_TRIGGER).first
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            trigger.scroll_into_view_if_needed(timeout=5_000)
            trigger.click(timeout=5_000)
            page.locator(f"{target_sel}, {fallback_sel}").first.wait_for(
                state="visible", timeout=1_500
            )
            item = page.locator(target_sel).first
            if item.count() == 0:
                item = page.locator(fallback_sel).first
            item.click(timeout=3_000, force=(attempt > 0))
            return
        except Exception as e:
            last_err = e
            page.wait_for_timeout(200)
    if last_err is not None:
        raise last_err


def _add_service_line(page: Page, line: dict) -> tuple[bool, str]:
    """Add one service line via Anthem's inline 'Add line' form.

    Tries each modifier in line['modifier_candidates'] in order; if Anthem
    rejects a modifier, falls back to the next candidate (ending with blank).
    """
    code = str(line.get("procedure_code", "")).strip().upper()
    svc_date = str(line.get("service_date", "")).strip()
    amount_cents = int(line.get("amount_cents", 0))
    loc = str(line.get("service_location", "11")).strip() or "11"
    sessions = str(line.get("sessions", 1))
    candidates = list(line.get("modifier_candidates") or [""])
    if "" not in candidates:
        candidates.append("")

    page.locator(_SERVICE_ADD_BUTTON).first.click(timeout=10_000)
    page.locator(_SERVICE_SAVE_BUTTON).first.wait_for(state="visible", timeout=10_000)

    page.locator(_LINE_CODE_INPUT).first.fill(code, timeout=8_000)
    page.locator(_LINE_AMOUNT_INPUT).first.fill(f"{amount_cents / 100:.2f}", timeout=8_000)
    page.locator(_LINE_DATE_INPUT).first.fill(svc_date, timeout=8_000)

    _select_service_location(page, loc)

    page.locator(_LINE_SESSIONS_INPUT).first.fill(sessions, timeout=8_000)

    for mod in candidates:
        mod_input = page.locator(_LINE_MODIFIER_INPUT).first
        mod_input.fill(mod, timeout=8_000)
        page.locator(_SERVICE_SAVE_BUTTON).first.click(timeout=8_000)

        saved = False
        for _ in range(10):
            page.wait_for_timeout(250)
            if page.locator(_SERVICE_SAVE_BUTTON).count() == 0:
                saved = True
                break
            if mod and page.locator(_LINE_MODIFIER_ERROR).count() > 0:
                break
        if saved:
            return True, mod

    try:
        if page.locator(_SERVICE_DISCARD_BUTTON).count() > 0:
            page.locator(_SERVICE_DISCARD_BUTTON).first.click(timeout=5_000)
            page.wait_for_timeout(300)
    except Exception:
        pass
    return False, f"Anthem rejected line {code} on {svc_date} (${amount_cents / 100:.2f})"


def _has_missing_service_location(page: Page) -> int:
    """Count Anthem table rows whose Service location is missing ('Not applicable')."""
    try:
        cells = page.locator(_SERVICE_LOCATION_CELLS).all_text_contents()
    except Exception:
        return 0
    return sum(
        1 for c in cells
        if "not applicable" in (c or "").lower() or "no service location" in (c or "").lower()
    )


_LOCATION_MODAL_TITLE = "Please select a service location"


def _click_modal_button(page: Page, label: str) -> None:
    try:
        btn = page.get_by_role("button", name=label, exact=True).last
        if btn.count() > 0:
            btn.click(timeout=5_000)
            return
    except Exception:
        pass
    page.get_by_text(label, exact=True).last.click(timeout=5_000)


def _fix_missing_service_locations(
    page: Page,
    lines: list[dict],
    handoff_state_path: str,
    base_state: dict,
) -> tuple[int, int, list[str]]:
    """Fix existing Anthem rows that are missing a Service location.

    Clicks the cell's 'Select a service location' link to open Anthem's
    'Please select a service location' radio modal, selects the LLM-extracted
    POS code (defaulting to '11'), and clicks Save.
    """
    loc_by_key = {
        (
            str(l.get("procedure_code", "")).strip().upper(),
            str(l.get("service_date", "")).strip(),
            int(l.get("amount_cents", 0)),
        ): (str(l.get("service_location", "11")).strip() or "11")
        for l in lines
    }
    try:
        count = page.locator(_SERVICE_LOCATION_CELLS).count()
    except Exception:
        return 0, 0, []

    to_fix: list[tuple[int, str, str, int, str]] = []
    for i in range(count):
        try:
            cell = page.locator(f'[data-testid="serviceList.serviceLocation.{i}.cell"]').first
            if cell.count() == 0:
                continue
            text = (cell.inner_text() or "").lower()
            if "not applicable" not in text and "no service location" not in text:
                continue
            code = (page.locator(f'[data-testid="serviceList.procedureCode.{i}.cell"]').first.inner_text() or "").strip().upper()
            svc_date = (page.locator(f'[data-testid="serviceList.serviceDate.{i}.cell"]').first.inner_text() or "").strip()
            amount_cents = _parse_dollars_to_cents(
                page.locator(f'[data-testid="serviceList.amount.{i}.cell"]').first.inner_text() or ""
            )
            loc = loc_by_key.get((code, svc_date, amount_cents), "11")
            to_fix.append((i, code, svc_date, amount_cents, loc))
        except Exception:
            continue

    if not to_fix:
        return 0, 0, []

    fixed = 0
    skipped: list[str] = []
    modal_title = page.get_by_text(_LOCATION_MODAL_TITLE, exact=False).first

    _write_handoff_state(handoff_state_path, {
        **base_state,
        "stage": "fixing_locations",
        "fixed_locations": 0,
        "total_to_fix_locations": len(to_fix),
    })

    for i, code, svc_date, amount_cents, loc in to_fix:
        try:
            cell = page.locator(f'[data-testid="serviceList.serviceLocation.{i}.cell"]').first
            link = cell.get_by_text("Select a service location", exact=False).first
            link.scroll_into_view_if_needed(timeout=5_000)
            link.click(timeout=8_000)
            modal_title.wait_for(state="visible", timeout=5_000)

            opt_prefix = f"{loc} -"
            if page.get_by_text(opt_prefix, exact=False).count() == 0:
                opt_prefix = "11 -"
            _check_radio(page, opt_prefix, f"service location {opt_prefix}")
            page.wait_for_timeout(150)
            _click_modal_button(page, "Save")

            closed = False
            for _ in range(16):
                page.wait_for_timeout(250)
                if modal_title.count() == 0 or not modal_title.is_visible():
                    closed = True
                    break
            if closed:
                fixed += 1
            else:
                skipped.append(f"Service location on {code} ({svc_date}): modal did not close after Save")
                try:
                    _click_modal_button(page, "Cancel")
                except Exception:
                    pass
        except Exception as e:
            print(f"  Could not fix service location on row {i} ({code} {svc_date}): {e}")
            skipped.append(f"Service location on {code} ({svc_date}): {e}")
            try:
                if modal_title.count() > 0 and modal_title.is_visible():
                    _click_modal_button(page, "Cancel")
                    page.wait_for_timeout(250)
            except Exception:
                pass
        _write_handoff_state(handoff_state_path, {
            **base_state,
            "stage": "fixing_locations",
            "fixed_locations": fixed,
            "total_to_fix_locations": len(to_fix),
        })

    print(f"Fixed missing Service location on {fixed}/{len(to_fix)} Anthem row(s).")
    return fixed, len(to_fix), skipped


def _fill_missing_lines(
    page: Page,
    lines: list[dict],
    handoff_state_path: str,
    expected_billed_cents: int | None,
) -> dict:
    existing, anthem_total = _read_service_lines(page)
    missing, unexpected = diff_service_lines(existing, lines)
    llm_total = sum(int(line.get("amount_cents", 0)) for line in lines)
    print(
        f"LLM extracted {len(lines)} lines (${llm_total / 100:,.2f}); "
        f"{len(missing)} missing from Anthem, {len(unexpected)} unexpected in Anthem."
    )

    if unexpected:
        unexpected_desc = [
            f"{code} on {svc_date} (${cents / 100:,.2f})"
            for code, svc_date, cents in unexpected
        ]
        result = {
            "stage": "unexpected_lines",
            "anthem_total_cents": anthem_total,
            "expected_total_cents": expected_billed_cents,
            "llm_total_cents": llm_total,
            "anthem_line_count": len(existing),
            "llm_line_count": len(lines),
            "unexpected_lines": unexpected_desc,
            "mismatch": True,
        }
        _write_handoff_state(handoff_state_path, result)
        print(
            "Stopped before adding lines: Anthem's table contains line(s) not matching "
            f"the PDF: {unexpected_desc}. Edit or delete them in the browser, then retry."
        )
        return result

    added = 0
    skipped: list[str] = []
    if missing:
        _write_handoff_state(handoff_state_path, {
            "stage": "filling",
            "anthem_total_cents": anthem_total,
            "expected_total_cents": expected_billed_cents,
            "llm_total_cents": llm_total,
            "anthem_line_count": len(existing),
            "added": 0,
            "total_to_add": len(missing),
            "skipped": [],
        })

        for idx, line in enumerate(missing, 1):
            try:
                ok, detail = _add_service_line(page, line)
            except Exception as e:
                ok, detail = False, f"{line.get('procedure_code')} on {line.get('service_date')}: {e}"
                try:
                    if page.locator(_SERVICE_DISCARD_BUTTON).count() > 0:
                        page.locator(_SERVICE_DISCARD_BUTTON).first.click(timeout=3_000)
                except Exception:
                    pass
            if ok:
                added += 1
            else:
                print(f"  Skipped line {idx}/{len(missing)}: {detail}")
                skipped.append(detail)
            _write_handoff_state(handoff_state_path, {
                "stage": "filling",
                "anthem_total_cents": anthem_total,
                "expected_total_cents": expected_billed_cents,
                "llm_total_cents": llm_total,
                "anthem_line_count": len(existing) + added,
                "added": added,
                "total_to_add": len(missing),
                "skipped": skipped,
            })

    fixed_locs, total_to_fix_locs, loc_skipped = _fix_missing_service_locations(
        page,
        lines,
        handoff_state_path,
        {
            "anthem_total_cents": anthem_total,
            "expected_total_cents": expected_billed_cents,
            "llm_total_cents": llm_total,
            "anthem_line_count": len(existing) + added,
            "added": added,
            "total_to_add": len(missing),
            "skipped": skipped,
        },
    )
    skipped.extend(loc_skipped)

    new_rows, new_total = _read_service_lines(page)
    remaining_missing_locs = _has_missing_service_location(page)
    result = {
        "stage": "filled",
        "anthem_total_cents": new_total,
        "expected_total_cents": expected_billed_cents,
        "llm_total_cents": llm_total,
        "anthem_line_count": len(new_rows),
        "added": added,
        "total_to_add": len(missing),
        "fixed_locations": fixed_locs,
        "total_to_fix_locations": total_to_fix_locs,
        "missing_locations": remaining_missing_locs,
        "skipped": skipped,
        "mismatch": expected_billed_cents is not None and new_total != expected_billed_cents,
    }
    _write_handoff_state(handoff_state_path, result)
    print(
        f"Added {added}/{len(missing)} line(s), fixed {fixed_locs}/{total_to_fix_locs} "
        f"location(s). Anthem table now has {len(new_rows)} line(s) totaling ${new_total / 100:,.2f}."
    )
    return result


def _handoff_wait(
    page: Page,
    expected_billed_cents: int | None,
    handoff_state_path: str,
    action_path: str,
    timeout_ms: int = _HANDOFF_TIMEOUT_MS,
) -> None:
    """Hold on Claim details, check totals & missing locations, and honor actions."""
    if not handoff_state_path and not action_path and expected_billed_cents is None:
        _wait_for_close(page, timeout_ms=timeout_ms)
        return

    existing, anthem_total = _read_service_lines(page)
    missing_locs = _has_missing_service_location(page)
    mismatch = expected_billed_cents is not None and anthem_total != expected_billed_cents
    needs_fix = mismatch or missing_locs > 0
    state = {
        "stage": "mismatch" if needs_fix else "handoff",
        "anthem_total_cents": anthem_total,
        "expected_total_cents": expected_billed_cents,
        "anthem_line_count": len(existing),
        "missing_locations": missing_locs,
        "mismatch": mismatch,
    }
    _write_handoff_state(handoff_state_path, state)
    if needs_fix:
        print(
            f"Claim details needs attention: Anthem extracted ${anthem_total / 100:,.2f} "
            f"({len(existing)} lines, {missing_locs} missing service location) vs expected "
            f"${(expected_billed_cents or 0) / 100:,.2f}."
        )

    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        try:
            if page.is_closed():
                return
        except Exception:
            return
        action = _consume_action(action_path)
        if action and action.get("action") == "fill_lines":
            _fill_missing_lines(
                page,
                action.get("lines") or [],
                handoff_state_path,
                expected_billed_cents,
            )
            deadline = time.monotonic() + timeout_ms / 1000
        try:
            page.wait_for_timeout(500)
        except Exception:
            return


_ICON_CHARS = re.compile(r"[\ue000-\uf8ff\U000f0000-\U0010ffff]+")


def _clean_draft_summary(raw: str) -> str:
    """Strip Anthem's icon-font glyphs, column headers, and action button labels."""
    s = _ICON_CHARS.sub(" ", raw or "")
    s = " ".join(s.split())
    s = re.sub(r"^Member\s+Date saved\s+Status\s+Action needed\s*", "", s, flags=re.I)
    s = re.sub(r"\s*Continue\s+Delete(\s+View document)?\s*$", "", s, flags=re.I)
    return s.strip()[:240]


def _handle_draft_block(
    page: Page,
    handoff_state_path: str,
    action_path: str,
    timeout_ms: int = _HANDOFF_TIMEOUT_MS,
) -> str:
    """Pause on Anthem's draft-blocked screen and wait for Continue or Delete."""
    draft_summary = ""
    try:
        card = page.locator(_DRAFT_CARD).first
        if card.count() > 0:
            draft_summary = _clean_draft_summary(card.inner_text() or "")
    except Exception:
        pass

    _write_handoff_state(handoff_state_path, {
        "stage": "draft_blocked",
        "draft_summary": draft_summary,
        "anthem_total_cents": 0,
        "expected_total_cents": None,
        "anthem_line_count": 0,
    })
    print(
        "Anthem has an unfinished draft blocking new submissions. "
        "Choose 'Continue existing draft' or 'Delete draft & start fresh' in Claims Tracker."
    )

    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        try:
            if page.is_closed():
                break
        except Exception:
            break
        action = _consume_action(action_path)
        kind = action.get("action") if action else None
        if kind == "continue_draft":
            _write_handoff_state(handoff_state_path, {
                "stage": "resuming_draft",
                "anthem_total_cents": 0,
                "expected_total_cents": None,
                "anthem_line_count": 0,
            })
            _click_selector(
                page,
                [_DRAFT_CONTINUE, '[aria-label="Continue draft submission"]'],
                "Continue draft button",
                fallback_texts=["Continue"],
            )
            print("Continuing existing Anthem draft…")
            return "continue"
        if kind == "delete_draft":
            _write_handoff_state(handoff_state_path, {
                "stage": "deleting_draft",
                "anthem_total_cents": 0,
                "expected_total_cents": None,
                "anthem_line_count": 0,
            })
            _click_selector(
                page,
                [_DRAFT_DELETE, '[aria-label="Delete draft submission"]'],
                "Delete draft button",
                fallback_texts=["Delete"],
            )
            # Wait briefly for the draft card to clear before restarting.
            for _ in range(20):
                page.wait_for_timeout(500)
                try:
                    if page.locator(_DRAFT_CARD).count() == 0:
                        break
                except Exception:
                    break
            print("Deleted existing Anthem draft — restarting wizard…")
            page.goto(QUESTIONNAIRE_URL, wait_until="domcontentloaded", timeout=60_000)
            return "deleted"
        try:
            page.wait_for_timeout(500)
        except Exception:
            break

    raise DraftSubmissionBlockedError(
        "Anthem has an unfinished draft submission and won't start a new claim "
        "until it's dealt with."
    )


def _fill_wizard_through_upload(
    page: Page,
    member: str,
    pdf_path: str,
    dry_run: bool,
) -> bool:
    """Drive steps 0–5 (landing through processing). Returns False on dry_run."""
    # 0. The Claims Submission Center must actually render. auth.login can
    #    return a false positive on an expired-but-cookied session — this gate
    #    is where the user signs in if that happens.
    _wait_for_step(page, _STEP_LANDING, "the Claims Submission Center",
                   timeout_ms=_READY_TIMEOUT_MS)

    # 1. Medical → Get Started. Four cards (Medical, Dental, Vision, Spending
    #    Account) carry an identical control, so this must stay scoped to the
    #    Medical card rather than taking the first match.
    _click_selector(page, _MEDICAL_GET_STARTED, "Get Started under Medical")

    # 2. "I want to submit a medical claim for" → Doctor or other medical specialist
    _wait_for_step(page, _STEP_CLAIM_TYPE, "the claim-type page")
    _check_radio(page, _DOCTOR_OPTION, f"the {_DOCTOR_OPTION!r} option")
    _click_selector(page, _CLAIM_TYPE_NEXT, "the Next button (claim type)",
                    fallback_texts=_NEXT_BUTTON)

    # 3. Patient name.
    _wait_for_step(page, _STEP_PATIENT, "the patient page")
    _select_patient(page, member)
    if dry_run:
        # Exit immediately rather than holding the window: a dry run exists to
        # iterate on selectors, so it must not block for the handoff period.
        print("CLAIM_DRY_RUN=1 — stopping before the upload. Nothing was filed.")
        return False
    _click_selector(page, _PATIENT_NEXT, "the Next button (patient)",
                    fallback_texts=_NEXT_BUTTON)

    # 4. "Claims submission requirements" — a read-only interstitial with
    #    nothing to fill in, which Anthem inserted here in 2026-09. Treated as
    #    optional because it is exactly the kind of screen that comes and goes
    #    (and may only appear on a first submission): wait for it or the upload
    #    page, whichever arrives, so its removal doesn't hang the run either.
    if _wait_for_any_step(page, {"requirements": _STEP_REQUIREMENTS,
                                 "upload": _STEP_UPLOAD},
                          "the requirements or upload page") == "requirements":
        _click_selector(page, _REQUIREMENTS_NEXT,
                        "the Next button (submission requirements)",
                        fallback_texts=_NEXT_BUTTON)

        # 5. Upload files. This is the step that creates Anthem's draft, so
        #    everything above it is repeatable and everything below it is not.
        _wait_for_step(page, _STEP_UPLOAD, "the upload page")
    _upload_document(page, pdf_path)
    print("Uploaded the claim PDF.")
    _click_selector(page, _UPLOAD_NEXT, "the Next button (upload)",
                    fallback_texts=_NEXT_BUTTON)

    # 5. Processing files: Continue starts disabled while Anthem scans the PDF.
    _wait_for_step(page, _STEP_PROCESSING, "the processing page")
    print("Waiting for Anthem to finish processing the upload…")
    if wait_for_processing_done(page):
        _click_selector(page, _PROCESSING_CONTINUE, "the Continue button (processing)",
                        fallback_texts=_NEXT_BUTTON)
    return True


# ── The wizard ───────────────────────────────────────────────────────────────

def fill_wizard(
    page: Page,
    member: str,
    pdf_path: str,
    dry_run: bool = False,
    expected_billed_cents: int | None = None,
    handoff_state_path: str = "",
    action_path: str = "",
) -> None:
    for attempt in range(2):
        try:
            proceed = _fill_wizard_through_upload(page, member, pdf_path, dry_run)
            if not proceed:
                return
            break
        except DraftSubmissionBlockedError:
            if not (handoff_state_path and action_path) or attempt > 0:
                raise
            decision = _handle_draft_block(page, handoff_state_path, action_path)
            if decision == "continue":
                break
            # decision == "deleted": retry the wizard from the landing page.

    # 6. Handoff on "Claim details" — see the module docstring for why this is
    #    the stopping point and not merely a convenient one.
    _wait_for_step(page, _STEP_CLAIM_DETAILS, "the Claim details step")
    print(
        "Anthem's wizard is on 'Claim details'. Check the information Anthem "
        "extracted from the PDF — provider NPI, tax ID, ZIP, diagnosis and "
        "procedure codes, amounts — correct anything wrong, then finish the "
        "remaining steps and click Submit in the browser window. Nothing is filed "
        f"until you do. This window closes automatically in "
        f"{_HANDOFF_TIMEOUT_MS // 60_000} minutes; close it yourself when you're done."
    )
    _handoff_wait(
        page,
        expected_billed_cents=expected_billed_cents,
        handoff_state_path=handoff_state_path,
        action_path=action_path,
    )


def main() -> int:
    submission_id = os.environ.get("CLAIM_SUBMISSION_ID", "")
    member = os.environ.get("CLAIM_MEMBER", "")
    pdf_path = os.environ.get("CLAIM_PDF_PATH", "")
    dry_run = os.environ.get("CLAIM_DRY_RUN") == "1"
    handoff_state_path = os.environ.get("CLAIM_HANDOFF_STATE_PATH", "")
    action_path = os.environ.get("CLAIM_ACTION_PATH", "")
    billed_raw = os.environ.get("CLAIM_AMOUNT_BILLED_CENTS", "").strip()
    expected_billed_cents = int(billed_raw) if billed_raw.isdigit() else None

    if not pdf_path or not os.path.exists(pdf_path):
        print(f"[input] ERROR: no PDF at {pdf_path!r} — a PDF is required to file a claim.")
        return 1
    if submission_id:
        print(f"Filing submission {submission_id} for member {member!r}.")

    username, password = auth.get_credentials()

    errors: list[str] = []
    with sync_playwright() as pw:
        context = auth.launch_context(pw)
        page = context.new_page()
        try:
            auth.login(page, username, password)
            page.goto(QUESTIONNAIRE_URL, wait_until="domcontentloaded", timeout=60_000)
            auth.check_for_site_error(page)
        except Exception as e:
            print(f"[auth] ERROR: {e}")
            errors.append(f"auth: {e}")
        else:
            try:
                fill_wizard(
                    page,
                    member,
                    pdf_path,
                    dry_run=dry_run,
                    expected_billed_cents=expected_billed_cents,
                    handoff_state_path=handoff_state_path,
                    action_path=action_path,
                )
            except DraftSubmissionBlockedError as e:
                print(f"[draft] ERROR: {e}")
                errors.append(f"draft: {e}")
            except AmbiguousPatientError as e:
                print(f"[patient] ERROR: {e}")
                errors.append(f"patient: {e}")
            except Exception as e:
                print(f"[wizard] ERROR: {e}")
                errors.append(f"wizard: {e}")

        # On failure, don't slam the window shut — capture the page and leave it
        # open so the user can see what happened and finish by hand.
        if errors:
            _save_error_screenshot(page)
            print(
                "Leaving the browser open for "
                f"{_ERROR_REVIEW_TIMEOUT_MS // 60_000} minutes — finish in the window, "
                "or close it to exit now."
            )
            _wait_for_close(page, timeout_ms=_ERROR_REVIEW_TIMEOUT_MS)

        try:
            context.close()
        except Exception:
            pass

    if errors:
        print(f"\nCompleted with {len(errors)} error(s):")
        for err in errors:
            print(f"  - {err}")
        return 1

    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
