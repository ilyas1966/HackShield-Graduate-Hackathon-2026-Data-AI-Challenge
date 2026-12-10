"""Materialise the frozen synthetic claim inputs without exposing evaluation labels."""

import json
import shutil
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STARTER = ROOT / "data" / "sample-claim"
SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])

# The public vehicle silhouettes provide a shared illustration convention. Replace
# the original damage layers and identifying captions before drawing each new view.
TEMPLATES = {
    "front": ("damage-front-bumper.svg", "VUE AVANT", 515, 455),
    "rear": ("damage-rear-view.svg", "VUE ARRIERE", 560, 400),
    "side": ("damage-left-side.svg", "VUE LATERALE GAUCHE", 502, 315),
}


def draw(path, view, marked, variant):
    if view == "unreadable":
        path.write_bytes(b"unreadable attachment")
        return
    filename, title, x, y = TEMPLATES[view]
    root = ET.parse(STARTER / filename).getroot()
    root.attrib.pop("aria-labelledby", None)
    for elem in list(root):
        if elem.tag in {SVG + name for name in ("title", "desc", "text")}:
            root.remove(elem)
        elif view == "side" and (elem.get("stroke-dasharray") or elem.get("stroke") == "#fff"):
            root.remove(elem)
    ET.SubElement(root, SVG + "title").text = title
    ET.SubElement(root, SVG + "text", {"x":"55", "y":"80", "font-size":"34"}).text = title
    # Vary the paint and damage geometry independently of the claim wording.
    paint = ("#dce7f1", "#d6dfd7", "#ece6d4", "#e4e0ed")[variant % 4]
    next(shape for shape in root if shape.tag == SVG + "path").set("fill", paint)
    if marked:
        x += 5 * (variant % 7)
        y += 2 * (variant % 5)
        width = 64 + (variant % 4) * 6
        ET.SubElement(root, SVG + "path", {
            "d":f"M{x} {y} l{width} 2 -6 31 -{width} -1 Z",
            "fill":"#dc4b4b", "fill-opacity":".78", "stroke":"#a82222",
            "stroke-width":"5", "stroke-dasharray":"8 4",
        })
    path.write_bytes(ET.tostring(root, encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def materialise(dataset):
    dataset.mkdir()
    attachments = dataset / "attachments"
    attachments.mkdir()
    shutil.copytree(ROOT / "data/synthetic-dataset/contracts", dataset / "contracts")
    write_json(dataset / "policies.json", [{
        "policy_id":"H-POLICY", "coverage":["collision_damage"], "deductible_eur":270,
        "effective_from":"2026-01-01", "effective_to":"2026-12-31",
    }])
    claims = []
    cases = json.loads((HERE / "cases.json").read_text())
    for i, case in enumerate(cases):
        incident = date(2026, 7, 1) + timedelta(days=i * 2)
        estimate = incident + timedelta(days=case.get("estimate_days", 2))
        doc = f"attachments/q{100+i}.txt"
        (dataset / doc).write_text(
            f"DEVIS DE REPARATION\nMontant total TTC: {case['total']} EUR\nDate du devis: {estimate}\n",
            encoding="utf-8",
        )
        paths = [doc]
        for j, (view, marked) in enumerate(case["views"]):
            image = f"attachments/i{300+3*i+j}.svg"
            draw(dataset / image, view, marked, i+j)
            paths.append(image)
        claims.append({
            "claim_id":case["id"], "policy_id":"H-POLICY", "incident":{
                "type":"collision", "date":incident.isoformat(), "description":case["description"],
            }, "estimated_amount_eur":case.get("declare", case["total"]), "attachments":paths,
        })
    write_json(dataset / "claims.json", claims)
    return [claim["claim_id"] for claim in claims]
