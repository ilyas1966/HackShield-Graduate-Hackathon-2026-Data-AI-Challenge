"""Compare explicit claims about visible damage with the synthetic drawing markers."""

import hashlib
import json
import re
import unicodedata

from .errors import ClaimError


VIEWS = {
    "front": re.compile(r"\b(front|frontal|avant)\b"),
    "rear": re.compile(r"\b(rear|back|arriere)\b"),
    "side": re.compile(r"\b(side|lateral|laterale|door|doors|portiere|portieres|flanc|cote)\b"),
}
DAMAGE = (r"(?:damage(?:d)?|dent(?:s|ed)?|scratch(?:es|ed)?|crack(?:s|ed)?|crush(?:ed)?|broken"
          r"|deform(?:ed)?|dommages?|degats?|bosses?|rayures?|rayee?s?|enfoncements?|enfoncee?s?|endommagee?s?)")
MARKED = re.compile(rf"\b{DAMAGE}\b")
CLEAR = re.compile(
    rf"\b(?:(?:no|without|not|aucun[e]?|sans|pas de) (?:signs? of |trace de )?(?:(?:visible|apparent|visibly|notable) )?{DAMAGE}"
    r"|damage[- ]free|undamaged|unmarked|unscratched|intact[e]?|unharmed|unscathed)\b"
)
UNCERTAIN = re.compile(
    r"\b(?:may|might|could|possibly|possible|suspected|uncertain|unclear|unknown|inspect|check"
    r"|whether|unsure|if|unlikely|prior|previous|repaired|internal|hidden|other (?:car|vehicle)"
    r"|peut|incertain)\b"
)
GLOBAL_CLEAR = re.compile(
    r"(?:(?:there (?:is|was) )?no (?:visible )?damage(?: (?:is|was) (?:seen|visible|observed))? "
    r"(?:anywhere|on (?:the |my )?(?:car|vehicle)(?: exterior)?)"
    r"|(?:the |my )?(?:entire )?(?:car|vehicle|exterior) (?:is|was) (?:undamaged|intact))"
)


def view_assertions(description):
    """Return a single unambiguous damage state per named view in the declaration."""
    text = unicodedata.normalize("NFKD", description.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    assertions = {}
    for phrase in re.split(r"[.;!\n]|\b(?:but|whereas|mais)\b", text):
        if "?" in phrase or UNCERTAIN.search(phrase):
            continue
        # Doors face sideways even when the form specifies a front or rear door.
        location = re.sub(r"\b(?:front|rear|back) (?:left |right )?door\b|\bportiere (?:avant|arriere)\b",
                          "door", phrase)
        if GLOBAL_CLEAR.fullmatch(location.strip()):
            for view in VIEWS:
                assertions.setdefault(view, set()).add("unmarked")
            continue
        views = [name for name, pattern in VIEWS.items() if pattern.search(location)]
        if len(views) != 1:
            continue
        polarity = VIEWS[views[0]].sub(" ", location)
        polarity = " ".join(polarity.replace("-end", "").split())
        clear = CLEAR.search(polarity) is not None
        remaining = CLEAR.sub("", polarity)
        # Unrecognised negations must not turn into positive damage findings.
        if re.search(r"\b(?:no|not|never|without|aucun|pas|sans|ni)\b", remaining):
            continue
        marked = MARKED.search(remaining) is not None
        if clear != marked:
            assertions.setdefault(views[0], set()).add("unmarked" if clear else "marked")
    return {view: next(iter(states)) for view, states in assertions.items() if len(states) == 1}


def visual_conflicts(evidences, form, min_confidence):
    """Return citable disagreements for reliable, comparable diagrams only."""
    incident = form["attributes"]
    if incident["type"] != "collision" or form["confidence"] < min_confidence:
        return {}
    assertions = view_assertions(incident["description"])
    conflicts = {}
    for evidence in evidences:
        if evidence["source_type"] != "image" or evidence["confidence"] < min_confidence:
            continue
        attributes = evidence.get("attributes", {})
        view, damage = attributes.get("view"), attributes.get("damage")
        if view not in ("front", "rear", "side") or damage not in ("marked", "unmarked"):
            continue
        if view in assertions and assertions[view] != damage:
            declared = "visible damage" if damage == "unmarked" else "no visible damage"
            image = "no damage marker" if damage == "unmarked" else "a damage marker"
            conflicts[evidence["evidence_id"]] = (
                f"The form reports {declared} on the {view}, but the {view} image shows {image}."
            )
    return conflicts


def assessment_digest(assessment):
    """Bind a reviewer judgment to the exact proposition, image and model response."""
    fields = ("statement", "photo_sha256", "model_version", "verdict", "reason")
    payload = {key: assessment.get(key) for key in fields}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_grounding_review(assessment):
    if "grounding_review" not in assessment:
        return
    review = assessment["grounding_review"]
    if (not isinstance(review, dict) or type(review.get("grounded")) is not bool
            or not all(isinstance(review.get(k), str) and review[k].strip() for k in ("source_ref", "reviewer"))
            or review.get("assessment_sha256") != assessment_digest(assessment)):
        raise ClaimError("invalid_input", "The grounding review does not identify this exact photo assessment.")


# Visible condition of a vehicle or exterior component is material to the supported
# collision-damage decision. A description of scenery, colour, or weather alone is not.
EXTERIOR = re.compile(
    r"\b(car|vehicle|bodywork|paint|body|bumper|fender|wing|panel|door|hood|bonnet|boot|trunk|"
    r"lamp|headlamp|headlight|taillight|light|windscreen|windshield|window|wheel|tyre|tire|"
    r"trim|mirror|roof|grille|glass|pare-brise|phare|pare-chocs|aile|portiere|capot|vitre|"
    r"vehicule|voiture|roue|pneu|carrosserie)s?\b"
)
CONDITION = re.compile(r"\b(chipped|shattered|smashed|split|opening|hole|continuous|fissur\w*|brise\w*)\b")


def visual_scope(incident):
    if incident.get("type") != "collision":
        return "incidental"
    text = unicodedata.normalize("NFKD", incident["description"].casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    phrases = [p for p in re.split(
        r"[.;!?\n]|\b(?:whereas|but|mais|(?:and|et) (?=the |a |it |la |le |elle |il ))\b", text
    ) if p.strip()]
    for phrase in phrases:
        if EXTERIOR.search(phrase) and (MARKED.search(phrase) or CLEAR.search(phrase) or CONDITION.search(phrase)):
            if len(phrases) != 1 or "?" in text or UNCERTAIN.search(phrase):
                return "unresolved"
            return "material"
    return "incidental"


def audit_photo_assessments(assessments, incident):
    """Return grounded conflicts, unresolved material propositions and assessment citations.

    All assessments for this dossier refer to the same incident description. One
    reviewed supporting view can resolve an otherwise out-of-frame view. An
    affirmative reviewed contradiction always remains visible for adjudication.
    """
    conflicts = {}
    unresolved = {}
    supporting = []
    scope = visual_scope(incident)
    for assessment in assessments:
        validate_grounding_review(assessment)
        if scope == "incidental":
            continue
        pid = assessment["photo_evidence_id"]
        grounded = assessment.get("grounding_review", {}).get("grounded") is True
        verdict = assessment["verdict"]
        if scope == "unresolved":
            unresolved[pid] = f"The statement assessed in {pid} needs review to isolate the material visible condition."
        elif grounded and verdict == "contradicts":
            conflicts[pid] = (
                f"Reviewed photo {pid} contradicts the material statement {assessment['statement']!r}. "
                f"Visible observation: {assessment['reason']}"
            )
        elif grounded and verdict == "supports":
            supporting.append(assessment["assessment_id"])
        elif verdict == "insufficient_evidence" and grounded:
            unresolved[pid] = f"The required visible condition is unresolved in {pid}: {assessment['reason']}"
        else:
            unresolved[pid] = (
                f"The required visible condition in {pid} needs confirmation; "
                "the model assessment lacks a positive human grounding review."
            )
    if supporting:
        unresolved.clear()
    cited = [a["assessment_id"] for a in assessments if a["photo_evidence_id"] in conflicts or a["photo_evidence_id"] in unresolved]
    return conflicts, unresolved, supporting + cited
