"""Draft text only after the persisted evidence has passed the arbiter."""

from vericlaim.decision import decide

from ..schemas import Letter


def render_letter(store: dict) -> Letter:
    decision = decide(store)
    if decision["route"] == "fraud_review":
        subject = "Specialist review requested"
        opening = "Your claim has been referred for specialist review. Coverage remains undetermined."
    elif decision["route"] == "human_review":
        subject = "Further review of your claim"
        opening = "A claims reviewer must assess the outstanding evidence before determining coverage."
    elif decision["decision"] == "covered":
        subject = "Coverage decision"
        opening = f"The eligible amount for this claim is EUR {decision['eligible_amount_eur']:,.2f}."
    else:
        subject = "Coverage declined"
        opening = "The reported loss is excluded under the cited policy terms."
    clauses = [
        row["attributes"]["clause_id"]
        for row in store["evidences"]
        if row.get("attributes", {}).get("clause_id") in decision["citations"]
    ]
    requests = list(decision.get("information_requests", ()))
    if decision["needs_human_review"]:
        if "ev-estimate-status" in decision["citations"]:
            requests.append(
                "Please send an itemized, dated repair estimate for the claimed vehicle."
            )
        if decision.get("fraud_signals"):
            requests.append(
                "Please confirm the incident chronology and provide the underlying repair and payment documents for review."
            )
        if decision.get("context_review", {}).get("findings"):
            requests.append(
                "Please confirm which vehicle and incident each supporting document concerns."
            )
        if not requests:
            requests.append(
                "Please clarify the cited documents and the reported loss with your claims reviewer."
            )
    paragraphs = [
        f"Claim {decision['claim_id']}",
        subject,
        "Dear policyholder,",
        opening,
    ]
    if requests:
        paragraphs.append(
            "Information requested"
            + "\n"
            + "\n".join(f"• {item}" for item in dict.fromkeys(requests))
        )
    else:
        paragraphs.append(decision["explanation"])
    if clauses:
        paragraphs.append("Policy references: " + ", ".join(clauses))
    paragraphs.append("VeriClaim claims review team")
    return Letter(subject=subject, body="\n\n".join(paragraphs))
