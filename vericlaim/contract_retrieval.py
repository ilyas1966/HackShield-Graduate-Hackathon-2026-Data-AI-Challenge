"""Rank exact text spans from the clause inventory of a validated claim store."""

import json
import re
from collections import Counter
from hashlib import sha256
from math import log1p

from .contracts import linked_clauses
from .errors import ClaimError

_LIMIT = 900
_STOP = frozenset(
    [
        "a",
        "an",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "of",
        "on",
        "or",
        "the",
        "to",
        "with",
        "is",
        "was",
        "my",
        "i",
        "it",
        "that",
    ]
)


def _tokens(text):
    return [
        word for word in re.findall(r"[^\W_]+", text.casefold()) if word not in _STOP
    ]


def _passages(row):
    """Keep paragraph and subheading boundaries, plus exact offsets within the clause."""
    text = row["claim"]
    attr = row["attributes"]
    heading = [attr["title"]]
    for paragraph in re.finditer(r"[^\n]+(?:\n(?!\n|#{2,6}\s)[^\n]+)*", text):
        start, end = paragraph.span()
        if text[start:end].startswith("#"):
            first = text[start:end].splitlines()[0]
            heading = [attr["title"], first.lstrip("#").strip()]
        while start < end:
            stop = min(start + _LIMIT, end)
            if stop < end:
                cut = text.rfind(" ", start, stop)
                if cut > start:
                    stop = cut + 1
            yield {
                "passage_id": f"{row['evidence_id']}@{start}-{stop}",
                "evidence_id": row["evidence_id"],
                "clause_id": attr["clause_id"],
                "heading": list(heading),
                "source_ref": row["source_ref"],
                "document_sha256": attr["document_sha256"],
                "start": start,
                "end": stop,
                "excerpt": text[start:stop],
                **{
                    k: attr[k]
                    for k in ("first_page", "last_page", "extraction_methods")
                    if k in attr
                },
            }
            start = stop


def _rank(passages, query):
    # Okapi BM25, k1=1.2 and b=0.75. Use stable document order to break ties.
    counts = [
        Counter(_tokens(" ".join(p["heading"]) + " " + p["excerpt"])) for p in passages
    ]
    lengths = [sum(c.values()) for c in counts]
    average = sum(lengths) / len(lengths) or 1
    df = Counter(term for c in counts for term in c)
    scores = []
    for i, count in enumerate(counts):
        score = 0.0
        for term in sorted(query.intersection(count)):
            idf = log1p((len(counts) - df[term] + 0.5) / (df[term] + 0.5))
            score += (
                idf
                * (count[term] * 2.2)
                / (count[term] + 1.2 * (0.25 + 0.75 * lengths[i] / average))
            )
        scores.append(score)
    return sorted(range(len(scores)), key=lambda i: -scores[i]), scores


def contract_packet(store):
    index = {row["evidence_id"]: row for row in store["evidences"]}
    inventory = index.get("ev-contract-index")
    if not inventory:
        return None
    policy = index["ev-policy-terms"]["attributes"]
    binding = inventory["attributes"]
    if binding["policy_id"] != policy["policy_id"]:
        raise ClaimError(
            "citation_invalid", "Policy and clause inventory do not match."
        )
    clauses = [
        r
        for r in store["evidences"]
        if r.get("source_type") == "contract"
        and r.get("attributes", {}).get("clause_id") in binding["clause_ids"]
        and r["attributes"].get("document_sha256") == binding["document_sha256"]
    ]
    if len(clauses) != len(binding["clause_ids"]):
        raise ClaimError("citation_invalid", "A clause falls outside the bound policy.")
    facts = {}
    for eid in ("ev-form-incident", "ev-form-amount", "ev-repair-estimate"):
        if eid in index:
            facts[eid] = index[eid]["claim"]
    incident = index["ev-form-incident"]["attributes"]
    operation = (
        "mechanical breakdown exclusion"
        if incident["type"] == "mechanical_failure"
        else "collision coverage deductible"
    )
    passages = [p for row in clauses for p in _passages(row)]
    if not passages:
        raise ClaimError("citation_invalid", "Bound policy has no readable passages.")
    query = operation + " " + incident["description"]
    ranked, scores = _rank(passages, set(_tokens(query)))
    seeds = [i for i in ranked if scores[i] > 0][:3]
    purposes = {i: "bm25" for i in seeds}
    # Keep the existing verified policy basis alongside ranking results.
    anchors = set(store["contract_finding"]["citations"])
    seed_ids = {passages[i]["clause_id"] for i in seeds}
    linked = set(linked_clauses(clauses, seed_ids | anchors))
    for i in ranked:
        clause = passages[i]["clause_id"]
        if clause in anchors:
            purposes.setdefault(i, "contract basis")
        elif clause in linked:
            purposes.setdefault(i, "clause reference")
    ordered = list(purposes)
    selected = [
        dict(passages[i], retrieval=purposes[i], score=round(scores[i], 6))
        for i in ordered[:10]
    ]
    return {
        "version": "contract-bm25-v1",
        "policy_id": policy["policy_id"],
        "policy_terms": index["ev-policy-terms"]["claim"],
        "claim_id": store["claim_id"],
        "document_sha256": binding["document_sha256"],
        "query": query,
        "facts": facts,
        "passages": selected,
        "omitted_passages": max(0, len(ordered) - len(selected)),
    }


def packet_hash(packet):
    data = json.dumps(
        packet,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return sha256(data.encode("utf-8")).hexdigest()
