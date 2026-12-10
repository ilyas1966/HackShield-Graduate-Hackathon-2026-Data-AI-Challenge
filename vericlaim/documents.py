"""Local intake of repair documents, with field-level source provenance."""

import codecs
import hashlib
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from .contracts import HEADING, normalize_clause_heading
from .pdf_pages import read_pdf_pages
from .errors import ClaimError


MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
LABELS = {
    "montant total ttc": "amount_eur", "total ttc": "amount_eur", "total including tax": "amount_eur",
    "estimate total": "amount_eur", "date du devis": "date", "estimate date": "date",
}
ESTIMATE_TITLE = re.compile(r"\b(?:devis|repair estimate|repair quotation)\b", re.I)
IMAGES = {"svg", "png", "jpeg", "webp"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".svg"}


@dataclass
class Attachment:
    path: Path
    record: dict
    estimate: dict | None = None


def _detect(data):
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "wav"
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    try:
        sample = codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=False)
    except UnicodeError:
        return "unknown"
    if re.match(r"^\s*(?:<\?xml[^>]*>\s*)?<svg(?:\s|>)", sample):
        return "svg"
    return "text" if sample.strip() and "\x00" not in sample else "unknown"


def _parse_estimate(pages, fmt, ref, digest):
    fields = {}
    statements = []
    recognized = False
    for page, (method, lines) in enumerate(pages, start=1):
        for number, (line, score) in enumerate(lines, start=1):
            recognized |= bool(ESTIMATE_TITLE.search(line))
            label, sep, value = line.partition(":")
            key = LABELS.get(label.casefold().strip())
            location = {"method": method, "line": number, "excerpt": line}
            if fmt == "pdf":
                location["page"] = page
            if method == "ocr":
                location["confidence"] = score
            if not sep or not key:
                if line.strip():
                    statements.append(location)
                continue
            if key in fields:
                raise ClaimError("low_quality", f"The repair estimate {ref} has duplicate {label.strip()} fields.")
            if not 0.80 <= score <= 1:
                raise ClaimError("low_quality", f"OCR confidence for {label} on page {page} is too low.")
            fields[key] = value.strip(), location
    if not recognized and "date" not in fields:
        return None
    if set(fields) != {"amount_eur", "date"}:
        raise ClaimError("low_quality", f"The repair estimate {ref} is missing a total or issue date.")
    try:
        issue_date = date.fromisoformat(fields["date"][0]).isoformat()
    except ValueError as exc:
        raise ClaimError("low_quality", f"The repair estimate {ref} has an invalid issue date.") from exc
    match = re.fullmatch(r"(\d{1,12}(?:[.,]\d{1,2})?)\s*(?:EUR|€)", fields["amount_eur"][0], re.I)
    if not match:
        raise ClaimError("low_quality", f"The repair estimate {ref} has an invalid EUR total.")
    amount = Decimal(match[1].replace(",", "."))
    numeric = int(amount) if amount == amount.to_integral_value() else float(amount)
    if Decimal(str(numeric)) != amount:
        raise ClaimError("low_quality", f"The repair estimate {ref} total cannot be represented to the cent.")
    return {"reported_statements": statements, "amount_eur": numeric, "date": issue_date, "sha256": digest,
            "provenance": {k: location for k, (_, location) in fields.items()}}


def classify_attachment(ref, path, declared_type):
    record = {"source_ref": ref, "declared_type": declared_type, "format": "unknown",
              "role": "unknown", "status": "unclassified"}
    attachment = Attachment(path, record)
    try:
        if not path.is_file():
            raise ClaimError("extraction_failed", f"The listed attachment {ref} is missing or unreadable.")
        with path.open("rb") as source:
            sample = source.read(8192)
            fmt = _detect(sample)
            record["format"] = fmt
            if fmt == "wav":
                if declared_type not in (None, "audio", "audio_statement"):
                    raise ClaimError("invalid_input", f"The declared type disagrees with the audio in {ref}.")
                record.update(role="audio_statement", status="classified")
                return attachment
            if fmt in IMAGES:
                if declared_type not in (None, "image", "damage_photo"):
                    raise ClaimError("invalid_input", f"The declared type disagrees with the detected image in {ref}.")
                record.update(role="damage_image", status="classified")
                return attachment
            if fmt == "pdf" and declared_type in ("image", "damage_photo", "text"):
                raise ClaimError("invalid_input", f"The detected PDF {ref} disagrees with its declared type.")
            image_hint = declared_type in ("image", "damage_photo") or (
                declared_type is None and path.suffix.lower() in IMAGE_SUFFIXES
            )
            if image_hint and fmt != "pdf":
                if fmt == "text" and ESTIMATE_TITLE.search(sample.decode("utf-8", errors="ignore")):
                    raise ClaimError("invalid_input", f"The apparent document {ref} was listed as an image.")
                record["role"] = "damage_image"
                raise ClaimError("low_quality", f"The declared image {ref} could not be decoded as an image.")
            if declared_type not in (None, "pdf", "text", "repair_estimate", "document", "policy_contract", "contract"):
                raise ClaimError("invalid_input", f"The declared type for {ref} is unsupported.")
            data = sample + source.read(MAX_DOCUMENT_BYTES + 1 - len(sample))
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ClaimError("extraction_failed", f"The document {ref} exceeds the processing size limit.")
        record["sha256"] = hashlib.sha256(data).hexdigest()
        if fmt == "text":
            lines = data.decode("utf-8-sig").splitlines()
            pages = [("text", [(line, 1.0) for line in lines])]
        elif fmt == "pdf":
            pages = read_pdf_pages(data, estimate_labels=LABELS)
            record["page_count"] = len(pages)
        else:
            raise ClaimError("invalid_input", f"The format of {ref} is unsupported.")
        if any(HEADING.fullmatch(normalize_clause_heading(line)) for _, lines in pages for line, _ in lines):
            if declared_type not in (None, "pdf", "text", "document", "policy_contract", "contract"):
                raise ClaimError("invalid_input", f"The declared type disagrees with the policy clauses in {ref}.")
            record.update(role="policy_contract", status="classified")
            return attachment
        if declared_type in ("contract", "policy_contract"):
            raise ClaimError("low_quality", f"The declared contract {ref} contains no supported clause headings.")
        record["role"] = "repair_estimate"
        attachment.estimate = _parse_estimate(pages, fmt, ref, record["sha256"])
        if attachment.estimate is None:
            record["role"] = "unknown"
            raise ClaimError("low_quality", f"The role of document {ref} could not be identified from its contents.")
        if fmt == "pdf":
            attachment.estimate["page_count"] = len(pages)
        record["status"] = "classified"
    except (OSError, UnicodeError, ClaimError) as exc:
        if record["role"] == "unknown" and not path.is_file() and (
                declared_type in ("image", "damage_photo") or path.suffix.lower() in IMAGE_SUFFIXES):
            record["role"] = "damage_image"
        record.update(status="unavailable", error_code=exc.code if isinstance(exc, ClaimError) else "extraction_failed",
                      message=str(exc))
    return attachment
