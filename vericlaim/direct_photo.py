"""Direct claim/photo assessment for the opt-in demo."""
import base64
import hashlib
import json
import os
from http.client import HTTPException
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image

from .errors import ClaimError
from .images import MAX_PHOTO_BYTES
from .visual_consistency import validate_grounding_review

MODEL = "gemini-3.6-flash"
PROMPT = """Assess only the stated proposition about visible condition. Use insufficient_evidence
when the relevant area or property cannot be assessed. A missing observation alone cannot
contradict a statement. Return JSON with verdict (supports, contradicts, or insufficient_evidence)
and reason (one specific visible observation or visibility limitation)."""


def live_assessment(statement, content):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ClaimError("photo_verification_unavailable", "Set GEMINI_API_KEY for live photo verification.")
    with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as image:
        mime = Image.MIME[image.format]
    parts = [{"text": PROMPT + "\nClaim statement: " + json.dumps(statement)},
             {"inlineData": {"mimeType": mime, "data": base64.b64encode(content).decode("ascii")}}]
    payload = {"contents": [{"role": "user", "parts": parts}],
               "generationConfig": {"responseMimeType": "application/json"}}
    request = Request(f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
                      data=json.dumps(payload).encode(), headers={"Content-Type": "application/json",
                                                                  "x-goog-api-key": key})
    try:
        with urlopen(request, timeout=120) as response:
            raw = json.load(response)
        candidate = raw["candidates"][0]
        if candidate.get("finishReason") != "STOP":
            raise ValueError("Incomplete response")
        answer = json.loads("".join(p["text"] for p in candidate["content"]["parts"] if not p.get("thought")))
        version, verdict, reason = raw["modelVersion"], answer["verdict"], answer["reason"]
        if (verdict not in ("supports", "contradicts", "insufficient_evidence")
                or not isinstance(reason, str) or not reason.strip()
                or not isinstance(version, str) or not version.strip()):
            raise ValueError("Invalid verdict, reason or model version")
        return {"model_version": version, "verdict": verdict, "reason": reason}
    except HTTPError as exc:
        exc.close()
        raise ClaimError("photo_verification_unavailable", f"Gemini returned HTTP {exc.code}.") from exc
    except (URLError, OSError, HTTPException) as exc:
        raise ClaimError("photo_verification_unavailable", "Gemini request did not complete.") from exc
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ClaimError("invalid_model_response", "Gemini returned incomplete photo assessment data.") from exc


def assess_photo(statement, path, observation, records):
    with path.open("rb") as f:
        content = f.read(MAX_PHOTO_BYTES + 1)
    digest = hashlib.sha256(content).hexdigest()
    if len(content) > MAX_PHOTO_BYTES or digest != observation["attributes"]["sha256"]:
        raise ClaimError("invalid_input", "Photo changed after extraction.")
    if records is None:
        try:
            answer = live_assessment(statement, content)
        except ClaimError as exc:
            if exc.code not in {"photo_verification_unavailable", "invalid_model_response"}:
                raise
            answer = {"status": "extraction_failed", "error_code": exc.code,
                      "message": str(exc), "requested_model": MODEL}
    else:
        matches = [r for r in records if r.get("statement") == statement and r.get("photo_sha256") == digest]
        if len(matches) != 1:
            raise ClaimError("recording_mismatch", "Expected exactly one recording for the exact statement and photo.")
        answer = {key: matches[0].get(key) for key in ("model_version", "verdict", "reason")}
        if "grounding_review" in matches[0]:
            answer["grounding_review"] = matches[0]["grounding_review"]
    assessment = {**answer, "statement": statement, "photo_evidence_id": observation["evidence_id"],
                  "photo_sha256": digest, "mode": "live" if records is None else "recorded"}
    if "status" not in assessment:
        if (assessment["verdict"] not in ("supports", "contradicts", "insufficient_evidence")
                or not all(isinstance(assessment[k], str) and assessment[k].strip() for k in ("reason", "model_version"))):
            raise ClaimError("invalid_input", "The photo assessment lacks a valid verdict, reason or model version.")
        assessment["assessment_id"] = "assessment-" + observation["evidence_id"]
    validate_grounding_review(assessment)
    return assessment
