"""Compare explicit, attributed registration plate declarations in stored evidence."""
import re


# Require a complete clause to avoid treating a third party's or negated plate
# as the claimant's vehicle. Preserve punctuation and case in the citation.
PLATE = r"(?P<value>[A-Z0-9]+(?:[ -][A-Z0-9]+)*)"
CLAIMANT = re.compile(r"(?:my|our) (?:vehicle(?:'s)? )?(?:registration |license |licence )?plate(?: number)?(?: is|:)\s*" + PLATE, re.I | re.ASCII)
WORKSHOP = re.compile(r"(?:vehicle |inspected vehicle(?:'s)? )?(?:registration |license |licence )?plate(?: number)?(?: is|:)\s*" + PLATE, re.I | re.ASCII)


def _plate_mentions(text, pattern):
    for clause in re.split(r"[.!?;\n]", text):
        match = pattern.fullmatch(clause.strip())
        if match:
            value = match["value"]
            qualifiers = {"NOT", "OR", "AND", "WAS", "NOW", "FORMERLY", "MAYBE", "POSSIBLY", "UNKNOWN"}
            if qualifiers.intersection(value.upper().split()):
                continue
            normalized = re.sub(r"[ -]", "", value.upper())
            if 2 <= len(normalized) <= 12 and any(c.isdigit() for c in normalized):
                yield normalized, value


def compare_vehicle_plates(form, estimate):
    description = form["attributes"]["description"]
    claimant = {}
    for normalized, value in _plate_mentions(description, CLAIMANT):
        claimant[normalized] = {"value": value, "excerpt": description, "evidence_id": form["evidence_id"],
                                "source_ref": form["source_ref"] + "/description"}
    if len(claimant) != 1:
        return None

    workshop = {}
    source = estimate["source_ref"].rsplit("#", 1)[0]
    for point in estimate["attributes"].get("reported_statements", []):
        if point["method"] == "ocr" and point["confidence"] < 0.8:
            continue
        for normalized, value in _plate_mentions(point["excerpt"], WORKSHOP):
            location = f"L{point['line']}"
            if "page" in point:
                location = f"page={point['page']}&line={point['line']}"
            workshop[normalized] = {"value": value, "excerpt": point["excerpt"],
                                    "evidence_id": estimate["evidence_id"], "source_ref": f"{source}#{location}"}
    if len(workshop) != 1:
        return None
    first, second = next(iter(claimant)), next(iter(workshop))
    return {"identifier": "registration_plate", "result": "match" if first == second else "mismatch",
            "claimant": claimant[first], "workshop": workshop[second]}
