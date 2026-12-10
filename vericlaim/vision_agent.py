"""Compare each material declaration or workshop observation against each image."""

import hashlib
import json
import re
from pathlib import Path

from .errors import ClaimError
from .vision_model import LocalPhotoVerifier, VisualAnswer
from .visual_consistency import validate_grounding_review, view_assertions, visual_scope

ARCHIVE = Path(__file__).resolve().parents[1] / "data/vlm-demo/direct-responses.json"


def _statements(store):
    for row in store["evidences"]:
        if row["evidence_id"] == "ev-form-incident":
            points = [
                (row["source_ref"] + "/description", row["attributes"]["description"])
            ]
        elif row["evidence_id"] == "ev-repair-estimate":
            points = [
                (
                    row["source_ref"].split("#")[0]
                    + "#"
                    + (f"page={p['page']}&" if "page" in p else "")
                    + f"L{p['line']}",
                    p["excerpt"],
                )
                for p in row["attributes"].get("reported_statements", [])
                if p.get("confidence", 1) >= 0.8
            ]
        else:
            continue
        for ref, text in points:
            if (
                view_assertions(text)
                or visual_scope({"type": "collision", "description": text})
                == "material"
            ):
                yield row["evidence_id"], ref, text


def _assess(store, local, archive):
    images = [r for r in store["evidences"] if r["source_type"] == "image"]
    if not images:
        return None
    rows = []
    cited = []
    modes = set()
    for eid, ref, statement in _statements(store):
        for image in images:
            attrs = image["attributes"]
            digest = attrs.get("sha256")
            record = next(
                (
                    a
                    for a in archive
                    if a["statement"] == statement and a["photo_sha256"] == digest
                ),
                None,
            )
            view = attrs.get("view")
            state = view_assertions(statement).get(view)
            part = location = damage = None
            mode, grounded = "unavailable", False
            verdict, reason = (
                "insufficient_evidence",
                "The available view does not establish this statement.",
            )
            if record:
                validate_grounding_review(record)
                mode, grounded = "recorded", record["grounding_review"]["grounded"]
                verdict, reason = record["verdict"], record["reason"]
                if verdict != "insufficient_evidence" and grounded:
                    named = re.search(
                        r"\b(?:tail light lens cover|light lens cover|trim|glass|bumper|window)\b",
                        reason,
                        re.IGNORECASE,
                    )
                    part = named.group() if named else None
                    position = re.search(
                        r"\b(?:left rear|right rear|front left|front right|below the (?:arrow|tyre))\b",
                        reason,
                        re.IGNORECASE,
                    )
                    location = position.group() if position else None
                    damage = reason
            elif (
                state
                and image["confidence"] >= 0.8
                and attrs.get("damage") in {"marked", "unmarked"}
            ):
                mode, grounded = "diagram", True
                verdict = "supports" if state == attrs["damage"] else "contradicts"
                part = location = view
                damage = attrs["damage"]
                reason = f"The {view} view is {damage}."
            elif (ref, image["evidence_id"]) in local:
                observation = local[(ref, image["evidence_id"])]
                mode = observation["mode"]
                answer = VisualAnswer.model_validate(observation["answer"])
                verdict, reason = answer.verdict, answer.reason
                part, location, damage = (
                    answer.visible_part,
                    answer.location,
                    answer.damage_description,
                )
            modes.add(mode)
            cited.extend([eid, image["evidence_id"]])
            rows.append(
                {
                    "statement": statement,
                    "statement_ref": ref,
                    "source_id": eid,
                    "photo_id": image["evidence_id"],
                    "photo_sha256": digest,
                    "verdict": verdict,
                    "reason": reason,
                    "grounded": grounded,
                    "mode": mode,
                    "visible_part": part,
                    "location": location,
                    "damage_description": damage,
                    "model_version": record["model_version"]
                    if record
                    else local.get((ref, image["evidence_id"]), {}).get("model"),
                }
            )
    unresolved = any(
        not any(
            r["grounded"] and r["verdict"] == "supports"
            for r in rows
            if r["statement_ref"] == ref
        )
        for ref in {r["statement_ref"] for r in rows}
    )
    conflict = any(r["verdict"] == "contradicts" for r in rows)
    failed = "failed" in modes
    status = "failed" if failed else ("review" if unresolved or conflict else "ok")
    summary = {
        "failed": "Local photo verification failed. Inspect the original image.",
        "review": "Review the cited image and statement before determining coverage.",
        "ok": "Image comparisons complete."
        if rows
        else "Image evidence collected; no material visual assertion identified.",
    }[status]
    return {
        "stage": "vision",
        "mode": "+".join(sorted(modes)) or "advisory",
        "status": status,
        "summary": summary,
        "citations": list(dict.fromkeys(cited or [r["evidence_id"] for r in images])),
        "details": {
            "comparisons": rows,
            "local_records": list(local.values()),
            "reviewed_records": archive,
        },
    }


def analyze_vision(store, folder, *, local_model=None, local_projector=None):
    images = {
        r.get("attributes", {}).get("sha256")
        for r in store["evidences"]
        if r["source_type"] == "image"
    }
    statements = {text for _, _, text in _statements(store)}
    records = [
        r
        for r in json.loads(ARCHIVE.read_text())
        if r["photo_sha256"] in images and r["statement"] in statements
    ]
    reviewed = {(r["statement"], r["photo_sha256"]) for r in records}
    verifier = None
    local = {}
    if local_model or local_projector:
        for _, ref, statement in _statements(store):
            for image in store["evidences"]:
                if image.get("attributes", {}).get("media_kind") != "photo":
                    continue
                if (statement, image["attributes"].get("sha256")) in reviewed:
                    continue
                model = "unavailable"
                try:
                    if not local_model or not local_projector:
                        raise ClaimError(
                            "invalid_input", "Both local model files are required."
                        )
                    if len(local) >= 4:
                        raise ClaimError(
                            "low_quality",
                            "Local comparison budget reached. Inspect the remaining photos.",
                        )
                    if verifier is None:
                        verifier = LocalPhotoVerifier(local_model, local_projector)
                    model = verifier.identity
                    path = (folder / image["source_ref"]).resolve()
                    if not path.is_relative_to(folder.resolve()):
                        raise ClaimError("invalid_input", "Photo outside dossier.")
                    data = path.read_bytes()
                    if (
                        hashlib.sha256(data).hexdigest()
                        != image["attributes"]["sha256"]
                    ):
                        raise ClaimError("invalid_input", "Photo hash mismatch.")
                    answer = verifier.verify(statement, data)
                    mode = "live_local"
                except (ClaimError, OSError) as exc:
                    answer = VisualAnswer(
                        verdict="insufficient_evidence", reason=str(exc)
                    )
                    mode = "failed"
                local[(ref, image["evidence_id"])] = {
                    "ref": ref,
                    "image": image["evidence_id"],
                    "model": model,
                    "mode": mode,
                    "answer": answer.model_dump(),
                }
    return _assess(store, local, records)


def validate_vision(result, store):
    try:
        local = {(r["ref"], r["image"]): r for r in result["details"]["local_records"]}
        if any(
            r["mode"] not in {"live_local", "failed"} for r in local.values()
        ) or result != _assess(store, local, result["details"]["reviewed_records"]):
            raise ValueError
    except (TypeError, ValueError, KeyError) as exc:
        raise ClaimError(
            "citation_invalid", "Image finding does not match the saved evidence."
        ) from exc
