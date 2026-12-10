"""Freeze and score a deterministic sample of the annotated VehiDE release."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
from zlib import crc32

from PIL import Image


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SEED = "VeriClaim-VehiDE-v1/"
COUNT = 128
PRIOR = [{"bbox": [0.25, 0.25, 0.75, 0.75], "score": 1.0}]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def freeze(data):
    train_path = data / "0Train_via_annos.json"
    candidates = sorted(data.glob("*Test*annos.json")) or [data / "0Val_via_annos.json"]
    if len(candidates) != 1:
        raise ValueError(f"Expected one official held-out annotation file, found {candidates}")
    heldout_path, = candidates
    train = json.loads(train_path.read_bytes())
    heldout = json.loads(heldout_path.read_bytes())
    train_folder = "image/image"
    heldout_folder = "validation/validation" if heldout_path.name == "0Val_via_annos.json" else "test/test"
    zip_index_path = data / "zip-index.json"
    zip_index = json.loads(zip_index_path.read_bytes()) if zip_index_path.exists() else None
    if zip_index is None:
        train_keys = {digest(data / train_folder / name) for name in train}
    else:
        train_keys = {tuple(zip_index[f"{train_folder}/{name}"]) for name in train}
    seen = set()
    rows = []
    skipped = Counter()
    for name in sorted(heldout, key=lambda n: sha256((SEED + n).encode()).digest()):
        if name in train:
            skipped["train_name"] += 1
            continue
        # Identical bytes have identical (CRC32, length); conservatively skip
        # any matching ZIP key even if the files happen to be different.
        member = f"{heldout_folder}/{name}"
        if zip_index is not None and tuple(zip_index[member]) in train_keys:
            skipped["duplicate_bytes"] += 1
            continue
        content = (data / member).read_bytes()
        image_hash = sha256(content).hexdigest()
        if zip_index is not None and (crc32(content), len(content)) != tuple(zip_index[member]):
            raise ValueError(f"Downloaded bytes disagree with ZIP index: {name}")
        if image_hash in train_keys or image_hash in seen:
            skipped["duplicate_bytes"] += 1
            continue
        seen.add(image_hash)
        rows.append({"name": name, "sha256": image_hash})
        if len(rows) == COUNT:
            break
    if len(rows) != COUNT:
        raise ValueError(f"Only {len(rows)} distinct eligible held-out images available")
    return {
        "seed": SEED, "split": heldout_path.name, "image_directory": heldout_folder,
        "annotation_sha256": digest(heldout_path),
        "train_annotation_sha256": digest(train_path), "train_images_checked": len(train),
        "heldout_population": len(heldout), "skipped_during_selection": dict(skipped), "photos": rows,
    }


def intersection_over_union(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersect = width * height
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return intersect / (area_a + area_b - intersect)


def score_photo(references, detections):
    available = list(range(len(references)))
    categories = Counter(category for category, _ in references)
    matched = Counter()
    for detection in sorted(detections, key=lambda d: -d["score"]):
        box = detection["bbox"]
        if (len(box) != 4 or not all(math.isfinite(v) and 0 <= v <= 1 for v in box)
                or box[0] >= box[2] or box[1] >= box[3]):
            raise ValueError(f"Invalid normalized detection box: {box}")
        if not available:
            continue
        best = max(available, key=lambda i: intersection_over_union(references[i][1], box))
        if intersection_over_union(references[best][1], box) >= 0.5:
            matched[references[best][0]] += 1
            available.remove(best)
    hits = sum(matched.values())
    return {
        "tp": hits, "fp": len(detections) - hits, "fn": len(available),
        "by_category": {key: {"regions": total, "matched": matched[key]} for key, total in sorted(categories.items())},
    }


def summarize(rows):
    tp, fp, fn = (sum(row[key] for row in rows) for key in ("tp", "fp", "fn"))
    totals, matched = Counter(), Counter()
    for row in rows:
        for category, values in row["by_category"].items():
            totals[category] += values["regions"]
            matched[category] += values["matched"]
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0,
        "photos_with_detections": sum(row["tp"] + row["fp"] > 0 for row in rows),
        "photos_without_detections": sum(row["tp"] + row["fp"] == 0 for row in rows),
        "photos_with_correct_localization": sum(row["tp"] > 0 for row in rows),
        "photos_with_reference_damage": sum(row["tp"] + row["fn"] > 0 for row in rows),
        "by_category": {k: {"regions": count, "matched": matched[k], "recall": matched[k] / count}
                        for k, count in sorted(totals.items())},
    }


def display_point(x, y, orientation):
    if orientation in (2, 3, 7, 8):
        x = 1 - x
    if orientation in (3, 4, 6, 7):
        y = 1 - y
    return (y, x) if orientation in (5, 6, 7, 8) else (x, y)


def reference_boxes(record, path):
    with Image.open(path) as image:
        width, height = image.size
        orientation = image.getexif().get(274, 1)
    boxes = []
    for region in record["regions"]:
        xs, ys = region["all_x"], region["all_y"]
        if len(xs) != len(ys) or len(xs) < 3:
            raise ValueError(f"Invalid annotation polygon in {path.name}")
        points = (display_point(min(1, max(0, x/width)), min(1, max(0, y/height)), orientation)
                  for x, y in zip(xs, ys))
        px, py = zip(*points)
        box = [min(px), min(py), max(px), max(py)]
        if box[2] <= box[0] or box[3] <= box[1]:
            raise ValueError(f"Degenerate annotation box in {path.name}")
        boxes.append((region["class"], box))
    return boxes


def evaluate(data, manifest_path):
    from vericlaim.images import image_evidence
    from vericlaim.photo_model import MODEL_ID, WEIGHTS

    manifest = json.loads(manifest_path.read_bytes())
    annotation_path = data / manifest["split"]
    if digest(annotation_path) != manifest["annotation_sha256"]:
        raise ValueError("Held-out annotations differ from the frozen manifest.")
    annotations = json.loads(annotation_path.read_bytes())
    model_rows, baseline_rows, per_photo = [], [], []
    input_errors = 0
    weights_digest = digest(WEIGHTS)
    for entry in manifest["photos"]:
        name = entry["name"]
        path = data / manifest["image_directory"] / name
        if digest(path) != entry["sha256"]:
            raise ValueError(f"Photo changed after freeze: {name}")
        # The exact production extractor sees only the image file. Polygons are
        # read separately below and influence scoring only.
        photo = image_evidence("attachment.jpg", path, 1, model="v1")
        attributes = photo["attributes"]
        if attributes.get("media_kind") != "photo":
            raise ValueError(f"Extractor did not handle {name} as a photo.")
        if attributes.get("model_id") != MODEL_ID:
            # A confidently graded miss must not mask missing weights or a
            # broken inference pipeline. Allow only independently verified
            # unreadable image files to count as input failures in this run.
            try:
                with Image.open(path) as raw:
                    raw.load()
            except (OSError, ValueError, Image.DecompressionBombError):
                input_errors += 1
                categories = Counter(region["class"] for region in annotations[name]["regions"])
                failed = {"tp": 0, "fp": 0, "fn": sum(categories.values()), "by_category": {
                    k: {"regions": n, "matched": 0} for k, n in categories.items()}}
                model_rows.append(failed)
                baseline_rows.append(failed)
                per_photo.append({"name": name, "input_error": True, "reference_count": failed["fn"],
                                  "detection_count": 0, "matches": 0, "baseline_matches": 0})
                continue
            raise ValueError(f"Photo model failed on decodable {name}: {attributes.get('reason')}")
        if attributes.get("sha256") != entry["sha256"]:
            raise ValueError(f"Extractor reported different input bytes for {name}")
        detections = attributes["detections"]
        if any(d["label"] != "visible_damage" or not 0 <= d["score"] <= 1 for d in detections):
            raise ValueError(f"Unexpected model output for {name}")
        refs = reference_boxes(annotations[name], path)
        model_row = score_photo(refs, detections)
        baseline_row = score_photo(refs, PRIOR)
        model_rows.append(model_row)
        baseline_rows.append(baseline_row)
        per_photo.append({"name": name, "reference_count": len(refs), "detection_count": len(detections),
                          "matches": model_row["tp"], "baseline_matches": baseline_row["tp"]})
    if weights_digest != digest(WEIGHTS):
        raise RuntimeError("Model artifact changed during evaluation")
    return {
        "manifest_sha256": digest(manifest_path), "photos": len(per_photo), "iou_threshold": 0.5,
        "model_id": MODEL_ID, "weights_sha256": weights_digest, "input_errors": input_errors,
        "detector": summarize(model_rows), "central_box_baseline": summarize(baseline_rows),
        "per_photo": per_photo,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["freeze", "score"])
    parser.add_argument("--data", type=Path, default=ROOT / "data/raw/vehide")
    parser.add_argument("--manifest", type=Path, default=HERE / "manifest.json")
    args = parser.parse_args()
    report = freeze(args.data) if args.command == "freeze" else evaluate(args.data, args.manifest)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
