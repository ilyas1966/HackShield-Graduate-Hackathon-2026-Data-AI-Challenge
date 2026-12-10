"""Index a policy document and resolve decision questions using stored text only."""
from collections import defaultdict, deque
import hashlib
import re
from decimal import Decimal, localcontext
from pathlib import Path

from .errors import ClaimError
from .pdf_pages import read_pdf_pages


CLAUSE_ID = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
HEADING = re.compile(rf"^##\s+(?:(?:Clause|Article|Section)\s+)?({CLAUSE_ID})\s+[-–—:]\s+(.+?)\s*$", re.I)
# A conservative controlled policy language. Retrieval may find other wording;
# only these interpretations may authorize a substantive automatic outcome.
RULE_TEXT = {
    "collision coverage": (
        "Collision damage is covered when the incident occurs between the policy effective dates "
        "and the reported damage is consistent with the declared event."
    ),
    "mechanical exclusion": "Mechanical failure without an insured collision is excluded from collision_damage coverage.",
    "evidence requirement": (
        "The claimant must provide a description of the incident and reasonable evidence of the damage. "
        "Missing evidence does not prove fraud; it requires human review."
    ),
    "fraud review": (
        "Material contradictions between the declared date, the damage description, the repair estimate and available "
        "history require a fraud review. A fraud signal is not, by itself, proof of fraud."
    ),
    "deductible": (
        "When a covered claim is accepted, the deductible stated in the policy is subtracted from the eligible repair amount."
    ),
}
TOPICS = {
    "collision coverage": r"\bcollision\b",
    "mechanical exclusion": r"\b(?:mechanical|breakdown)\b",
    "evidence requirement": r"\b(?:evidence|proof|documentation)\b",
    "fraud review": r"\b(?:fraud|contradictions)\b",
    "deductible": r"\b(?:deductible|excess|franchise)\b",
}

def normalize_clause_heading(line):
    """Recognize printed Article, Clause and Section headings as well as Markdown."""
    if re.match(r"^(?:Article|Clause|Section)\s+", line, re.I) and HEADING.fullmatch("## " + line):
        return "## " + line
    return line



# Section titles may narrow an otherwise supported rule. Accept neutral
# headings; send unrecognized qualifications to review alongside their text.
NEUTRAL_TITLE_WORDS = frozenset(
    "collision damage coverage mechanical failure breakdown exclusion evidence requirement requirements "
    "fraud review investigation deductible deductibles excess policy contract calculation application "
    "payment repair covered amount terms conditions benefit benefits proof documentation".split()
)


def normalized(text):
    return " ".join(text.casefold().replace("`", "").split())


SUPPORTED_WORDING = {normalized(text): rule for rule, text in RULE_TEXT.items()}
SUPPORTED_WORDING.update({
    "for a covered collision, subtract the policy deductible from the eligible repair amount.": "deductible",
})


def _eligible_amount(index):
    amount = Decimal(str(index["ev-repair-estimate"]["attributes"]["amount_eur"]))
    deductible = Decimal(str(index["ev-policy-terms"]["attributes"]["deductible_eur"]))
    with localcontext() as context:
        context.prec = max(amount.adjusted(), deductible.adjusted(), 0) + 4
        eligible = max(Decimal(0), amount - deductible)
    amount_eur = int(eligible) if eligible == eligible.to_integral_value() else float(eligible)
    if Decimal(str(amount_eur)) != eligible:
        raise ClaimError("invalid_input", "Eligible EUR amount cannot be represented to the cent")
    return amount_eur


def clause_rows(dataset, policy, source_ref, *, standalone, attached_refs=()):
    """Bind an explicit policy reference, otherwise require one unique contract candidate."""
    def unavailable(message):
        return [{"evidence_id": "ev-contract-status", "source_type": "form", "source_ref": source_ref,
                 "claim": message, "confidence": 1.0, "attributes": {"stage": "contract_ingestion"}}]

    boundary = dataset if standalone else dataset.parent
    if "contract_ref" in policy:
        ref = policy["contract_ref"]
        if not isinstance(ref, str) or not ref.strip() or "\x00" in ref or Path(ref).is_absolute():
            raise ClaimError("invalid_input", "Policy contract_ref must be a relative path.")
        path = dataset / ref
    else:
        folder = dataset / "contracts"
        if not folder.resolve().is_relative_to(boundary):
            raise ClaimError("invalid_input", "Contract directory is outside the dossier boundary.")
        try:
            choices = sorted(p for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []
        except OSError:
            return unavailable("The policy document directory could not be read.")
        by_path = {p.resolve(): p for p in choices}
        for attachment_ref in attached_refs:
            candidate = dataset / attachment_ref
            by_path[candidate.resolve()] = candidate
        if len(by_path) != 1:
            return unavailable("The policy has ambiguous contract documents; specify contract_ref."
                               if by_path else "The dossier supplies no policy clause text.")
        path, = by_path.values()
        ref = str(path.relative_to(dataset))
    if not path.resolve().is_relative_to(boundary):
        raise ClaimError("invalid_input", "Policy contract_ref is outside the dossier boundary.")
    try:
        with path.open("rb") as document:
            data = document.read(4_000_001)
        if len(data) > 4_000_000:
            return unavailable("The contract exceeds the supported document size.")
        locations = []
        if data.startswith(b"%PDF-"):
            lines = []
            for page, (method, contents) in enumerate(read_pdf_pages(data), 1):
                for text, confidence in contents:
                    if confidence < 0.8:
                        return unavailable(f"Uncertain OCR on policy page {page} requires human review.")
                    locations.append((page, method, confidence))
                    lines.append(normalize_clause_heading(text))
        else:
            lines = [normalize_clause_heading(line) for line in data.decode("utf-8-sig").splitlines()]
    except (OSError, UnicodeError, ClaimError):
        return unavailable(f"The bound contract {ref} is missing or unreadable.")
    headings = [i for i, line in enumerate(lines) if line.startswith("## ")]
    if not headings or any(line.strip() and not re.fullmatch(r"# [^#].*", line) for line in lines[:headings[0]]):
        return unavailable(f"The contract {ref} has unindexed wording or no clause headings.")
    digest = hashlib.sha256(data).hexdigest()
    rows = []
    identifiers = set()
    for start, end in zip(headings, headings[1:] + [len(lines)]):
        heading = HEADING.fullmatch(lines[start])
        body = "\n".join(lines[start + 1:end]).strip()
        if not heading or not body:
            return unavailable(f"The contract {ref} contains an unsupported or empty section at line {start + 1}.")
        clause_id, title = heading.groups()
        if clause_id in identifiers or clause_id.casefold().startswith("ev-"):
            return unavailable(f"The contract {ref} contains an ambiguous clause identifier at line {start + 1}.")
        identifiers.add(clause_id)
        slug = clause_id.lower()
        if not re.fullmatch(r"[a-z0-9-]+", slug) or any(r["evidence_id"] == f"ev-clause-{slug}" for r in rows):
            slug = "id-" + hashlib.sha256(clause_id.encode()).hexdigest()
        rows.append({"evidence_id": f"ev-clause-{slug}", "source_type": "contract",
                     "source_ref": f"{ref}#L{start + 1}-L{end}", "claim": body, "confidence": 1.0,
                     "attributes": {"clause_id": clause_id, "title": title, "document_sha256": digest}})
        if locations:
            rows[-1]["confidence"] = min(v[2] for v in locations[start:end])
            rows[-1]["attributes"].update(first_page=locations[start][0], last_page=locations[end-1][0],
                                           extraction_methods=sorted({v[1] for v in locations[start:end]}))
    rows.append({"evidence_id": "ev-contract-index", "source_type": "contract", "source_ref": ref,
                 "claim": "Clause inventory extracted from the bound policy wording.", "confidence": 1.0,
                 "attributes": {"retrieval_version": 2, "clause_ids": sorted(identifiers), "document_sha256": digest,
                                "policy_id": policy.get("policy_id")}})
    return rows


def linked_clauses(clauses, seeds):
    """Follow named references in either direction within the bound policy."""
    identifiers = {row["attributes"]["clause_id"] for row in clauses}
    neighbors = defaultdict(set)
    reference = re.compile(rf"\b(?:clause|article|section)\s+({CLAUSE_ID})", re.I)
    for row in clauses:
        source = row["attributes"]["clause_id"]
        wording = row["attributes"]["title"] + " " + row["claim"]
        for match in reference.finditer(wording):
            target = match[1]
            if target not in identifiers:
                target = target.rstrip(".")
            if target in identifiers:
                neighbors[source].add(target)
                neighbors[target].add(source)
    seen = set(seeds)
    queue = deque(seeds)
    while queue:
        for target in neighbors[queue.popleft()] - seen:
            seen.add(target)
            queue.append(target)
    return sorted(seen.difference(seeds))


def contract_finding(evidences, fraud, consistency, failures=(), *, version=2):
    """Determine the policy basis and unresolved questions from source-linked evidence."""
    index = {r["evidence_id"]: r for r in evidences}
    if version == 1:
        return _legacy_finding(index, fraud, consistency, failures)
    clauses = [row for row in evidences if "clause_id" in row.get("attributes", {})]
    inventory = index.get("ev-contract-index")
    if "ev-contract-status" in index:
        if clauses or inventory:
            raise ClaimError("invalid_input", "Contract absence conflicts with the supplied clause records.")
        return {"citations": ["ev-contract-status"], "issues": [index["ev-contract-status"]["claim"]]}
    if not inventory:
        raise ClaimError("citation_invalid", "Missing clause inventory for the bound policy.")
    binding = inventory.get("attributes", {})
    policy = index["ev-policy-terms"]["attributes"]
    if (inventory["source_type"] != "contract" or binding.get("policy_id") != policy.get("policy_id")
            or policy.get("contract_ref", inventory["source_ref"]) != inventory["source_ref"]
            or sorted(row["attributes"]["clause_id"] for row in clauses) != binding.get("clause_ids")
            or not re.fullmatch(r"[0-9a-f]{64}", str(binding.get("document_sha256", "")))):
        raise ClaimError("citation_invalid", "Stored clause inventory does not resolve to the bound policy.")
    for row in clauses:
        lines = re.fullmatch(re.escape(inventory["source_ref"]) + r"#L([1-9][0-9]*)-L([1-9][0-9]*)", row["source_ref"])
        if (row["attributes"].get("document_sha256") != binding["document_sha256"]
                or not isinstance(row["attributes"].get("title"), str)
                or not lines or int(lines[1]) > int(lines[2])):
            raise ClaimError("citation_invalid", "Contract clause has inconsistent document provenance.")
    mechanical = index["ev-form-incident"]["attributes"]["type"] == "mechanical_failure"
    has_estimate = "ev-repair-estimate" in index
    questions = []
    if mechanical:
        questions.append("mechanical exclusion")
    elif has_estimate:
        questions.append("collision coverage")
    if not has_estimate or failures:
        questions.append("evidence requirement")
    if fraud["score"] == 1:
        questions.append("fraud review")
    elif not mechanical and has_estimate and not consistency["issues"]:
        questions.append("deductible")
    candidates = {q: [] for q in questions}
    unknown = []
    for row in clauses:
        text = normalized(row["claim"])
        rule = SUPPORTED_WORDING.get(text)
        title = normalized(row["attributes"].get("title", ""))
        if rule is not None and title and set(re.findall(r"\w+", title)) <= NEUTRAL_TITLE_WORDS:
            if rule in candidates:
                candidates[rule].append((row, True))
            continue
        wording = title + " " + text
        topics = [q for q, pattern in TOPICS.items() if re.search(pattern, wording)]
        if not any(q in candidates for q in topics):
            unknown.append(row)
        for topic in topics:
            if topic in candidates:
                candidates[topic].append((row, False))
    citations, issues = [], []
    for question, rows in candidates.items():
        citations.extend(row["attributes"]["clause_id"] for row, _ in rows)
        if not rows:
            issues.append(f"No applicable clause establishes the {question} rule.")
        elif len(rows) > 1 or not rows[0][1]:
            issues.append(f"The {question} wording requires review before applying the policy.")
    if binding.get("retrieval_version") == 2:
        linked = linked_clauses(clauses, citations)
        if linked:
            citations.extend(linked)
            issues.append("Linked policy wording requires review before applying the cited clauses.")
    if unknown:
        issues.append("Unclassified policy wording requires an applicability review.")
        # Use a document inventory citation for the unresolved scope, leaving unrelated
        # clauses out of the decision's list of supporting clauses.
    if unknown or not citations:
        citations.append("ev-contract-index")
    finding = {"citations": list(dict.fromkeys(citations)), "issues": issues}
    if "deductible" in candidates and not issues:
        finding["eligible_amount_eur"] = _eligible_amount(index)
    return finding

def _legacy_finding(index, fraud, consistency, failures):
    """Read historical, unversioned assessments using the clause contract they were saved with."""
    if "ev-contract-status" in index:
        return {"citations": ["ev-contract-status"], "issues": []}
    mechanical = index["ev-form-incident"]["attributes"]["type"] == "mechanical_failure"
    has_estimate = "ev-repair-estimate" in index
    citations, issues = [], []
    if mechanical:
        citations.append("C-02")
    elif has_estimate:
        citations.append("C-01")
        if fraud["score"] == 1:
            citations.append("C-04")
        elif not consistency["issues"]:
            citations.append("C-05")
    if not has_estimate or failures:
        citations.append("C-03")
    clause_text = {row["attributes"]["clause_id"]: row["claim"] for row in index.values()
                   if "clause_id" in row.get("attributes", {})}
    if any(clause not in clause_text for clause in citations):
        raise ClaimError("citation_invalid", "Missing cited legacy contract clause.")
    finding = {"citations": citations, "issues": issues}
    if "C-05" in citations:
        if " ".join(clause_text["C-05"].split()) == RULE_TEXT["deductible"]:
            finding["eligible_amount_eur"] = _eligible_amount(index)
        else:
            issues.append("Clause C-05 differs from the supported deductible rule. "
                          "A reviewer must determine the applicable deductible before calculating payment.")
    return finding
