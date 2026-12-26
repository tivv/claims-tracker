import base64
import json
import logging
import os
from typing import Optional

import anthropic
import requests

from app import credentials
from app.ingest import _parse_date, _parse_money
from app.schemas import ExtractionResult, ServiceLineItem, ServiceLinesExtractionResult

logger = logging.getLogger(__name__)

_MODEL = "claude-sonnet-4-6"
_GEMINI_MODEL = "gemini-flash-latest"

_SCHEMA = {
    "type": "object",
    "properties": {
        "member_name": {"type": "string", "description": "Patient or member full name in First Last order (not Last, First); empty string if not found"},
        "provider_name": {"type": "string", "description": "Provider, practice, or facility name; empty string if not found"},
        "first_service_date": {"type": "string", "description": "Earliest date of service if several appear, ISO YYYY-MM-DD preferred; empty string if not found"},
        "last_service_date": {"type": "string", "description": "Latest date of service if several distinct dates appear, ISO YYYY-MM-DD preferred; empty string if only one date or not found"},
        "amount_billed": {"type": "string", "description": "Total amount billed including the dollar sign, e.g. \"$570.00\"; empty string if not found"},
    },
    "required": ["member_name", "provider_name", "first_service_date", "last_service_date", "amount_billed"],
    "additionalProperties": False,
}

_GEMINI_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "member_name": {"type": "STRING", "description": "Patient or member full name in First Last order (not Last, First); empty string if not found"},
        "provider_name": {"type": "STRING", "description": "Provider, practice, or facility name; empty string if not found"},
        "first_service_date": {"type": "STRING", "description": "Earliest date of service if several appear, ISO YYYY-MM-DD preferred; empty string if not found"},
        "last_service_date": {"type": "STRING", "description": "Latest date of service if several distinct dates appear, ISO YYYY-MM-DD preferred; empty string if only one date or not found"},
        "amount_billed": {"type": "STRING", "description": "Total amount billed including the dollar sign, e.g. \"$570.00\"; empty string if not found"},
    },
    "required": ["member_name", "provider_name", "first_service_date", "last_service_date", "amount_billed"],
}

_PROMPT = (
    "This is a medical claim or superbill PDF. Extract the member name, the provider "
    "name, the earliest date of service, the latest date of service (if several distinct "
    "dates are listed, otherwise empty string), and the total amount billed, and return "
    "them in the required JSON format. If a field cannot be determined, use an empty string."
)


_LINES_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "service_date": {"type": "string", "description": "Date of service, ISO YYYY-MM-DD preferred"},
                    "procedure_code": {"type": "string", "description": "5-character CPT or HCPCS procedure code (e.g. 97112, 97032, 36415)"},
                    "code_suffix": {"type": "string", "description": "Any extra characters appended to the procedure code in the PDF (e.g. GS from 97112GS); empty string if none"},
                    "modifiers": {"type": "array", "items": {"type": "string"}, "description": "Modifier codes from the Modifiers column (e.g. ['59'], ['GP', 'GY']); empty array if none"},
                    "amount": {"type": "string", "description": "Charge amount for this line including dollar sign, e.g. \"$200.00\""},
                    "service_location": {"type": "string", "description": "2-digit CMS place-of-service code: '11' for in-office, '02' for telehealth/phone/virtual care, '10' for telehealth at home"},
                    "sessions": {"type": "integer", "description": "Number of sessions or units for this line; 1 if not specified"},
                },
                "required": ["service_date", "procedure_code", "code_suffix", "modifiers", "amount", "service_location", "sessions"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["lines"],
    "additionalProperties": False,
}

_GEMINI_LINES_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "lines": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "service_date": {"type": "STRING", "description": "Date of service, ISO YYYY-MM-DD preferred"},
                    "procedure_code": {"type": "STRING", "description": "5-character CPT or HCPCS procedure code (e.g. 97112, 97032, 36415)"},
                    "code_suffix": {"type": "STRING", "description": "Any extra characters appended to the procedure code in the PDF (e.g. GS from 97112GS); empty string if none"},
                    "modifiers": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Modifier codes from the Modifiers column (e.g. ['59'], ['GP', 'GY']); empty array if none"},
                    "amount": {"type": "STRING", "description": "Charge amount for this line including dollar sign, e.g. \"$200.00\""},
                    "service_location": {"type": "STRING", "description": "2-digit CMS place-of-service code: '11' for in-office, '02' for telehealth/phone/virtual care, '10' for telehealth at home"},
                    "sessions": {"type": "INTEGER", "description": "Number of sessions or units for this line; 1 if not specified"},
                },
                "required": ["service_date", "procedure_code", "code_suffix", "modifiers", "amount", "service_location", "sessions"],
            },
        },
    },
    "required": ["lines"],
}

_LINES_PROMPT = (
    "This is a medical claim or superbill PDF (possibly multi-page). Extract EVERY individual "
    "service line across ALL pages in order — do not omit or summarize any rows. "
    "For each row, split any practice-specific suffix off the 5-character CPT/HCPCS code into "
    "code_suffix (for example, '97112GS' -> procedure_code='97112', code_suffix='GS'; "
    "'36415ADD' -> procedure_code='36415', code_suffix='ADD'). "
    "Put modifiers from the Modifiers column in modifiers. Use service_location='02' for "
    "telemedicine/phone/virtual visits and '11' for in-office visits unless the PDF specifies another POS code."
)


def _clean(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    s = s.strip()
    return s or None


def _extract_with_anthropic(
    pdf_bytes: bytes,
    key: str,
    *,
    schema: dict = _SCHEMA,
    prompt: str = _PROMPT,
    max_tokens: int = 1024,
) -> dict:
    client = anthropic.Anthropic(api_key=key)
    b64 = base64.standard_b64encode(pdf_bytes).decode("utf-8")
    message = client.messages.create(
        model=_MODEL,
        max_tokens=max_tokens,
        output_config={"format": {"type": "json_schema", "schema": schema}},
        messages=[{
            "role": "user",
            "content": [
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}},
                {"type": "text", "text": prompt},
            ],
        }],
    )
    text = next((b.text for b in message.content if getattr(b, "type", None) == "text"), "")
    return json.loads(text)


def _extract_with_gemini(
    pdf_bytes: bytes,
    key: str,
    *,
    schema: dict = _GEMINI_SCHEMA,
    prompt: str = _PROMPT,
    max_output_tokens: int | None = None,
) -> dict:
    model = os.environ.get("GEMINI_MODEL", _GEMINI_MODEL)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    b64 = base64.standard_b64encode(pdf_bytes).decode("utf-8")
    gen_config: dict = {
        "responseMimeType": "application/json",
        "responseSchema": schema,
    }
    if max_output_tokens is not None:
        gen_config["maxOutputTokens"] = max_output_tokens
    resp = requests.post(
        url,
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "contents": [{
                "parts": [
                    {"inline_data": {"mime_type": "application/pdf", "data": b64}},
                    {"text": prompt},
                ],
            }],
            "generationConfig": gen_config,
        },
        timeout=90,
    )
    if not resp.ok:
        logger.warning(
            "Gemini API HTTP %s for model %s: %s",
            resp.status_code,
            model,
            (resp.text or "")[:1000],
        )
    resp.raise_for_status()
    body = resp.json()
    candidates = body.get("candidates") or []
    parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
    text = next((p["text"] for p in parts if "text" in p), "")
    if not text:
        logger.warning(
            "Gemini API returned no text part for model %s: %s",
            model,
            json.dumps(body)[:1000],
        )
    return json.loads(text)


def extract_submission_fields(pdf_bytes: bytes) -> ExtractionResult:
    """Send a claim PDF to Gemini or Claude and extract submission fields.

    Returns configured=False when neither GEMINI_API_KEY nor ANTHROPIC_API_KEY
    is set, and configured=True with an error string when the call or parse
    fails. Never raises — callers fall back to manual entry.
    """
    gemini_key = (
        credentials.get_gemini_key()
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
    )
    anthropic_key = credentials.get_anthropic_key() or os.environ.get("ANTHROPIC_API_KEY")
    if not gemini_key and not anthropic_key:
        return ExtractionResult(configured=False)

    provider = "gemini" if gemini_key else "anthropic"
    try:
        if gemini_key:
            data = _extract_with_gemini(pdf_bytes, gemini_key)
        else:
            data = _extract_with_anthropic(pdf_bytes, anthropic_key)  # type: ignore[arg-type]
    except Exception as e:  # noqa: BLE001 — degrade gracefully to manual entry
        logger.exception("PDF extraction failed via %s (%d bytes)", provider, len(pdf_bytes))
        return ExtractionResult(configured=True, error=str(e))

    billed_raw = _clean(data.get("amount_billed"))
    date_raw = _clean(data.get("first_service_date"))
    last_date_raw = _clean(data.get("last_service_date"))
    try:
        service_date = _parse_date(date_raw) if date_raw else None
    except ValueError:
        service_date = None

    try:
        last_service_date = _parse_date(last_date_raw) if last_date_raw else None
    except ValueError:
        last_service_date = None

    if service_date is not None and last_service_date is not None and last_service_date <= service_date:
        last_service_date = None

    try:
        amount_cents = _parse_money(billed_raw) if billed_raw else None
    except (ValueError, AttributeError):
        amount_cents = None

    return ExtractionResult(
        configured=True,
        member_name=_clean(data.get("member_name")),
        provider_name=_clean(data.get("provider_name")),
        first_service_date=service_date,
        last_service_date=last_service_date,
        amount_billed_cents=amount_cents,
    )


def _build_modifier_candidates(code_suffix: str, explicit_modifiers: list[str]) -> list[str]:
    """Ordered modifier strings to try in Anthem's single Modifier field.

    A 2-char alphanumeric code suffix (e.g. 'GS' from '97112GS', 'VR' from
    '97112VR') is tried first, followed by explicit modifiers from the Modifiers
    column, and finally '' (skip modifier if Anthem rejects every candidate).
    """
    seen: list[str] = []

    def _add(m: str) -> None:
        m = m.strip().upper()
        if len(m) == 2 and m.isalnum() and m not in seen:
            seen.append(m)

    _add(code_suffix)
    for mod in explicit_modifiers:
        for part in str(mod).replace(";", ",").split(","):
            _add(part)
    seen.append("")
    return seen


def extract_service_lines(pdf_bytes: bytes) -> ServiceLinesExtractionResult:
    """Extract every individual service line from a claim/superbill PDF."""
    gemini_key = (
        credentials.get_gemini_key()
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
    )
    anthropic_key = credentials.get_anthropic_key() or os.environ.get("ANTHROPIC_API_KEY")
    if not gemini_key and not anthropic_key:
        return ServiceLinesExtractionResult(configured=False)

    provider = "gemini" if gemini_key else "anthropic"
    try:
        if gemini_key:
            data = _extract_with_gemini(
                pdf_bytes,
                gemini_key,
                schema=_GEMINI_LINES_SCHEMA,
                prompt=_LINES_PROMPT,
                max_output_tokens=16384,
            )
        else:
            data = _extract_with_anthropic(
                pdf_bytes,
                anthropic_key,  # type: ignore[arg-type]
                schema=_LINES_SCHEMA,
                prompt=_LINES_PROMPT,
                max_tokens=8192,
            )
    except Exception as e:  # noqa: BLE001
        logger.exception("Service-line extraction failed via %s (%d bytes)", provider, len(pdf_bytes))
        return ServiceLinesExtractionResult(configured=True, error=str(e))

    items: list[ServiceLineItem] = []
    for raw in data.get("lines") or []:
        date_raw = _clean(raw.get("service_date"))
        code_raw = (_clean(raw.get("procedure_code")) or "").upper()
        suffix_raw = (_clean(raw.get("code_suffix")) or "").upper()
        amount_raw = _clean(raw.get("amount"))
        if not date_raw or not code_raw or not amount_raw:
            continue
        # If the model left a suffix attached to a 5-char CPT code, split it.
        if len(code_raw) > 5 and not suffix_raw:
            suffix_raw = code_raw[5:]
            code_raw = code_raw[:5]
        try:
            d = _parse_date(date_raw)
            amount_cents = _parse_money(amount_raw)
        except (ValueError, AttributeError):
            continue
        loc = (_clean(raw.get("service_location")) or "11").strip()
        if len(loc) == 1 and loc.isdigit():
            loc = f"0{loc}"
        sessions = raw.get("sessions")
        sessions_int = sessions if isinstance(sessions, int) and sessions >= 1 else 1
        modifiers_raw = raw.get("modifiers") or []
        candidates = _build_modifier_candidates(
            suffix_raw,
            modifiers_raw if isinstance(modifiers_raw, list) else [str(modifiers_raw)],
        )
        items.append(ServiceLineItem(
            service_date=d.strftime("%m/%d/%Y"),
            procedure_code=code_raw,
            modifier_candidates=candidates,
            amount_cents=amount_cents,
            service_location=loc or "11",
            sessions=sessions_int,
        ))

    return ServiceLinesExtractionResult(
        configured=True,
        lines=items,
        total_cents=sum(i.amount_cents for i in items),
    )
