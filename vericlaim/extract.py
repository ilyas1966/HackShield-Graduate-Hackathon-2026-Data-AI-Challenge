"""Build the EvidenceStore from the evaluator's local synthetic dataset."""

import json
from pathlib import Path

from .payment_history import load_record
from .auditing import assess_dossier, validate_form
from .contracts import clause_rows
from .errors import ClaimError, stage_outcomes
from .documents import classify_attachment


def _record(path, key, value):
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ClaimError("invalid_input", f"Cannot read {path.name}: {exc}") from exc
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ClaimError("invalid_input", f"{path.name} must contain an array of records.")
    matches = [(i, row) for i, row in enumerate(rows) if row.get(key) == value]
    if len(matches) != 1:
        raise ClaimError("invalid_input", f"Expected one {key}={value!r} in {path.name}, found {len(matches)}.")
    index, row = matches[0]
    return row, f"{path.name}#/{index}"


def _fields(record, names, source):
    if not isinstance(record, dict):
        raise ClaimError("invalid_input", f"Expected an object at {source}.")
    try:
        return {name: record[name] for name in names}
    except KeyError as exc:
        raise ClaimError("invalid_input", f"{source} is missing {exc.args[0]}.") from exc


def _evidence(evidence_id, source_type, source_ref, claim, attributes, confidence=1.0):
    return {
        "evidence_id": evidence_id,
        "source_type": source_type,
        "source_ref": source_ref,
        "claim": claim,
        "confidence": confidence,
        "attributes": attributes,
    }


def _attachment_paths(dataset, attachments, attachment_ref, *, standalone=False):
    if not isinstance(attachments, list):
        raise ClaimError("invalid_input", f"Expected a list of attachment paths at {attachment_ref}.")
    paths = []
    for entry in attachments:
        if standalone:
            attachment = _fields(entry, ("type", "path"), attachment_ref)
            ref = attachment["path"]
        else:
            ref = entry
        if not isinstance(ref, str) or not ref.strip() or "\x00" in ref or Path(ref).is_absolute():
            raise ClaimError("invalid_input", f"Expected a relative attachment path at {attachment_ref}.")
        path = (dataset / ref).resolve()
        if not path.is_relative_to(dataset if standalone else dataset.parent):
            raise ClaimError("invalid_input", f"Attachment {ref!r} is outside the data directory.")
        declared_type = attachment["type"] if standalone else None
        if standalone and (not isinstance(declared_type, str) or not declared_type.strip()):
            raise ClaimError("invalid_input", f"Unsupported attachment type for {ref!r}.")
        paths.append(classify_attachment(ref, path, declared_type))
    return paths


def _repair_evidence(attachments, attachment_ref):
    candidates = [item for item in attachments if item.record["role"] == "repair_estimate"]
    if len(candidates) == 1 and candidates[0].estimate:
        document = candidates[0]
        ref = document.record["source_ref"]
        facts = document.estimate
        fmt = document.record["format"]
        if fmt == "text":
            start, end = sorted(field["line"] for field in facts["provenance"].values())
            location = f"{ref}#L{start}-L{end}"
        else:
            location = f"{ref}#page={facts['provenance']['amount_eur']['page']}"
        confidence = min(point.get("confidence", 1.0) for point in facts["provenance"].values())
        return _evidence("ev-repair-estimate", fmt, location,
                         f"The repair estimate dated {facts['date']} totals {facts['amount_eur']} EUR.", facts, confidence)
    reason = "No usable repair estimate could be identified in the claim's attachment list."
    code = "extraction_failed"
    if len(candidates) > 1:
        reason, code = "Multiple repair estimates require a reviewer to select the applicable document.", "low_quality"
    elif candidates:
        reason, code = candidates[0].record["message"], candidates[0].record["error_code"]
    return _evidence("ev-estimate-status", "form", attachment_ref, reason, {"reason": reason, "error_code": code})


def _batch_inputs(dataset, claim_id):
    claim, form_ref = _record(dataset / "claims.json", "claim_id", claim_id)
    if claim.get("domain", "auto") != "auto":
        raise ClaimError("invalid_input", "Only auto claim dossiers are supported.")
    form = _fields(claim, ("incident", "policy_id", "estimated_amount_eur", "attachments"), form_ref)
    if not isinstance(form["policy_id"], str) or not form["policy_id"].strip():
        raise ClaimError("invalid_input", f"Expected a policy ID at {form_ref}/policy_id.")
    incident = _fields(form["incident"], ("type", "date", "description"), form_ref + "/incident")
    policy, policy_ref = _record(dataset / "policies.json", "policy_id", form["policy_id"])
    terms = _fields(policy, ("policy_id", "effective_from", "effective_to", "coverage", "deductible_eur"), policy_ref)
    if "contract_ref" in policy:
        terms["contract_ref"] = policy["contract_ref"]
    declared = form["estimated_amount_eur"]
    policy_claim = (f"Policy {terms['policy_id']} lists {terms['coverage']} from {terms['effective_from']} "
                    f"through {terms['effective_to']}, with a {terms['deductible_eur']} EUR deductible.")
    return (incident, declared, form_ref, form_ref + "/estimated_amount_eur", form["attachments"],
            _evidence("ev-policy-terms", "contract", policy_ref, policy_claim, terms))


def _standalone_inputs(dataset, claim_id):
    claim = json.loads((dataset / "claim.json").read_text(encoding="utf-8"))
    if not isinstance(claim, dict) or claim.get("claim_id") != claim_id or claim.get("domain") != "auto":
        raise ClaimError("invalid_input", "Expected a matching standalone auto claim in claim.json.")
    form = _fields(claim, ("incident", "attachments"), "claim.json")
    incident = _fields(form["incident"], ("date", "description", "estimated_amount_eur"), "claim.json#/incident")
    declared = incident.pop("estimated_amount_eur")
    incident["type"] = form["incident"].get("type", "unspecified")
    terms = claim.get("policy")
    if terms is None:
        terms = {}
    if not isinstance(terms, dict):
        raise ClaimError("invalid_input", "Expected embedded policy details in claim.json.")
    policy = _evidence("ev-policy-terms", "contract", "claim.json#/policy",
                       "Policy details supplied with the standalone claim.", terms)
    return incident, declared, "claim.json#", "claim.json#/incident/estimated_amount_eur", form["attachments"], policy


def build_store(dataset: Path, claim_id: str, *, include_images: bool = True, verify_photos=False, photo_records=None, payment_path=None) -> dict:
    if not isinstance(claim_id, str) or not claim_id.strip():
        raise ClaimError("invalid_input", "Expected a non-empty claim identifier.")
    dataset = dataset.resolve()
    standalone = (dataset / "claim.json").is_file() and not (dataset / "claims.json").exists()
    load = _standalone_inputs if standalone else _batch_inputs
    incident, declared, form_ref, amount_ref, attachments, policy = load(dataset, claim_id)
    validate_form(incident, declared)
    attachment_ref = form_ref + "/attachments"
    paths = _attachment_paths(dataset, attachments, attachment_ref, standalone=standalone)
    attached_refs = [item.record["source_ref"] for item in paths if item.record["role"] == "policy_contract"]
    clauses = clause_rows(dataset, policy["attributes"], policy["source_ref"], standalone=standalone,
                         attached_refs=attached_refs)
    evidences = [
        _evidence("ev-form-incident", "form", form_ref + "/incident",
                  f"Declared {incident['type']} on {incident['date']}: {incident['description']}", incident),
        _evidence("ev-form-amount", "form", amount_ref,
                  f"The claimant declared an estimated amount of {declared} EUR.", {"amount_eur": declared}),
        policy, _repair_evidence(paths, attachment_ref), *clauses,
    ]
    bound_digests = {row["attributes"]["document_sha256"] for row in clauses
                     if "document_sha256" in row["attributes"]}
    for number, item in enumerate(paths, start=1):
        record = item.record
        additional_contract = (record["role"] == "policy_contract" and bound_digests
                               and record["sha256"] not in bound_digests)
        if additional_contract:
            record.update(status="unavailable", error_code="low_quality",
                          message=f"The attached policy document {record['source_ref']} differs from the bound "
                                  "policy. A reviewer must check whether its terms or amendments apply.")
        if record["role"] == "unknown" or additional_contract:
            reason = record["message"]
            evidences.append(_evidence(f"ev-attachment-{number}-status", "form", record["source_ref"],
                                       reason, {"reason": reason, "error_code": record["error_code"]}))
    assessments = []
    verification_failures = []
    if include_images:
        from .images import image_evidence

        for number, item in enumerate(paths, start=1):
            if item.record["role"] == "damage_image":
                ref, path = item.record["source_ref"], item.path
                observation = image_evidence(ref, path, number, detected_format=item.record["format"])
                evidences.append(observation)
                if "reason" in observation["attributes"]:
                    item.record.update(status="unavailable", error_code="low_quality",
                                       message=observation["attributes"]["reason"])
                if verify_photos and observation["attributes"].get("media_kind") == "photo":
                    from .direct_photo import assess_photo

                    if "reason" in observation["attributes"]:
                        reason = f"Requested photo verification could not read {ref}: {observation['attributes']['reason']}"
                        evidences.append(_evidence(f"ev-attachment-{number}-status", "form", ref, reason,
                                                   {"stage": "photo_verification", "reason": reason,
                                                    "error_code": "low_quality"}))
                        continue
                    statement = incident["description"]
                    if not isinstance(statement, str) or not statement.strip():
                        raise ClaimError("invalid_input", "Photo verification requires a claim statement.")
                    assessment = assess_photo(statement, path, observation, photo_records)
                    assessment["statement_ref"] = form_ref + "/incident/description"
                    if assessment.get("status") == "extraction_failed":
                        verification_failures.append(assessment)
                    else:
                        assessments.append(assessment)
    if payment_path is not None:
        evidences.append(load_record(payment_path, claim_id))
    fraud, consistency, contract = assess_dossier(evidences, verification_failures, assessments, version=2, compare_vehicles=True, group_quotes=True, check_payments=True)
    store = {"schema_version": 2, "identity_check_version": 1, "quote_grouping_version": 1, "payment_check_version": 1, "claim_id": claim_id, "domain": "auto", "evidences": evidences, "fraud": fraud, "consistency": consistency}
    store["stage_outcomes"] = stage_outcomes(evidences, verification_failures)
    store["contract_finding"] = contract
    store["attachment_manifest"] = [item.record for item in paths]
    if assessments:
        store["photo_assessments"] = assessments
    if verification_failures:
        store["photo_verification_failures"] = verification_failures
    return store
