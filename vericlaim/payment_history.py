"""Compare an attributed workshop statement with a claim-scoped, operator-supplied ledger row."""
import hashlib
import json
import math
import re

from .errors import ClaimError

RECORD_ID = "ev-authorized-payment"
IDENTIFIER = r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}"
REPORT = re.compile(rf"(?:this|the) (?:repair|quotation|estimate|invoice) (?:was|has been) "
                    rf"(?:already )?(?:reimbursed|paid) under claim ({IDENTIFIER})", re.I)
REPAIR = re.compile(rf"repair reference:\s*({IDENTIFIER})", re.I)


def validate_record(record, claim_id):
    fields = {"for_claim_id", "prior_claim_id", "repair_ref", "vehicle_plate", "payment_id", "status", "amount_eur"}
    if not isinstance(record, dict) or set(record) != fields:
        raise ClaimError("invalid_input", "Expected one claim-scoped payment export with the documented fields.")
    if record["for_claim_id"] != claim_id or record["prior_claim_id"] == claim_id:
        raise ClaimError("invalid_input", "Payment export scope or prior claim reference is invalid.")
    for key in ("prior_claim_id", "repair_ref", "payment_id"):
        if not isinstance(record[key], str) or not re.fullmatch(IDENTIFIER, record[key]):
            raise ClaimError("invalid_input", f"Invalid payment record field {key}.")
    plate = record["vehicle_plate"]
    if not isinstance(plate, str) or not re.fullmatch(r"[A-Za-z0-9]+(?:[ -][A-Za-z0-9]+)*", plate):
        raise ClaimError("invalid_input", "Invalid vehicle plate in payment export.")
    amount = record["amount_eur"]
    if (record["status"] not in ("settled", "pending", "reversed") or type(amount) not in (int, float)
            or not 0 < amount <= 10**12 or not math.isfinite(amount)):
        raise ClaimError("invalid_input", "Invalid payment amount or settlement status.")


def load_record(path, claim_id):
    data = path.read_bytes()
    record = json.loads(data)
    validate_record(record, claim_id)
    return {"evidence_id": RECORD_ID, "source_type": "payment_record", "source_ref": path.name + "#",
            "claim": "Operator-supplied payment ledger entry.", "confidence": 1.0,
            "attributes": {"record": record, "sha256": hashlib.sha256(data).hexdigest()}}


def prior_reimbursement(estimate, identity, payment):
    facts = estimate["attributes"]
    reports = []
    repair_refs = set()
    for point in facts.get("reported_statements", []):
        if point.get("confidence", 1) < 0.8:
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", point["excerpt"].strip()):
            sentence = sentence.rstrip(".")
            match = REPORT.fullmatch(sentence)
            if match:
                reports.append((match[1], point))
            repair = REPAIR.fullmatch(sentence)
            if repair:
                repair_refs.add(repair[1])
    if not reports:
        return None
    prior_id, point = reports[0]
    anchor = f"L{point['line']}" if "page" not in point else f"page={point['page']}&line={point['line']}"
    finding = {"status": "reported_only", "prior_claim_id": prior_id, "workshop": {
        "excerpt": point["excerpt"], "source_ref": estimate["source_ref"].rsplit("#", 1)[0] + "#" + anchor,
        "evidence_id": estimate["evidence_id"]}, "history_status": "not_supplied"}
    if payment:
        record = payment["attributes"]["record"]
        finding.update(record_evidence_id=RECORD_ID, history_status="no_confirmed_match")
        if identity and identity["result"] == "match":
            plate = re.sub("[ -]", "", identity["claimant"]["value"]).upper()
            matches = (record["status"] == "settled" and record["amount_eur"] == facts["amount_eur"]
                       and {r for r, _ in reports} == {record["prior_claim_id"]}
                       and repair_refs == {record["repair_ref"]}
                       and plate == re.sub("[ -]", "", record["vehicle_plate"]).upper())
            if matches:
                finding.update(status="matched_payment", history_status="matched", payment_id=record["payment_id"],
                               repair_ref=record["repair_ref"], vehicle_plate=plate, amount_eur=record["amount_eur"])
    return finding
