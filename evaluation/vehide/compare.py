"""Freeze a fresh validation split and compare two frozen detectors to a fixed prior."""
import argparse
from hashlib import sha256
import json
from zlib import crc32

from PIL import Image, ImageOps

from .evaluate import HERE, ROOT, PRIOR, digest, reference_boxes, score_photo, summarize


SEED = "VeriClaim-VehiDE-challenger-v2/"
DATA = ROOT / "data/raw/vehide"
VAL_FOLDER = "validation/validation"
MANIFEST = HERE / "fresh-manifest.json"


def fresh_names(keys, old, train_keys, count):
    used = set(train_keys) | {keys[n] for n in old}
    selected = []
    for name in sorted(keys, key=lambda n: sha256((SEED + n).encode()).digest()):
        if keys[name] in used:
            continue
        used.add(keys[name])
        selected.append(name)
        if len(selected) == count:
            return selected
    raise ValueError("Insufficient distinct eligible validation photos")


def selection():
    old = json.loads((HERE / "manifest.json").read_text())
    train = json.loads((DATA / "0Train_via_annos.json").read_bytes())
    val = json.loads((DATA / "0Val_via_annos.json").read_bytes())
    index_path = DATA / "zip-index.json"
    if index_path.exists():
        index = json.loads(index_path.read_bytes())
        def key(folder, name):
            return tuple(index[f"{folder}/{name}"])
    else:
        def key(folder, name):
            content = (DATA / folder / name).read_bytes()
            return crc32(content), len(content)
    train_keys = {key("image/image", n) for n in train}
    keys = {n: key(VAL_FOLDER, n) for n in val}
    old_names = {p["name"] for p in old["photos"]}
    return fresh_names(keys, old_names | (train.keys() & val.keys()), train_keys, 128), keys


def freeze():
    names, keys = selection()
    rows = []
    for name in names:
        content = (DATA / VAL_FOLDER / name).read_bytes()
        if (crc32(content), len(content)) != keys[name]:
            raise ValueError(f"Archive fingerprint mismatch for {name}")
        rows.append({"name": name, "sha256": sha256(content).hexdigest()})
    return {"seed": SEED, "prior_manifest_sha256": digest(HERE / "manifest.json"),
            "annotation_sha256": digest(DATA / "0Val_via_annos.json"), "photos": rows}


def compare():
    from vericlaim import photo_model, photo_v2

    models = {"current": photo_model, "challenger": photo_v2}
    artifacts = {k: {"model_id": m.MODEL_ID, "weights_sha256": digest(m.WEIGHTS)} for k, m in models.items()}
    manifest = json.loads(MANIFEST.read_text())
    annotation_path = DATA / "0Val_via_annos.json"
    if digest(annotation_path) != manifest["annotation_sha256"]:
        raise ValueError("Validation annotations changed")
    annotations = json.loads(annotation_path.read_bytes())
    rows = {"current": [], "challenger": [], "center_box": []}
    per_photo = []
    unreadable = []
    for item in manifest["photos"]:
        name = item["name"]
        path = DATA / VAL_FOLDER / name
        if digest(path) != item["sha256"]:
            raise ValueError(f"Photo hash mismatch for {name}")
        try:
            with Image.open(path) as raw:
                image = ImageOps.exif_transpose(raw).convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            # Mirror the original benchmark: an unreadable photo is a miss for
            # all methods, including the center prior. Retain its annotations.
            unreadable.append(name)
            predictions = {method: [] for method in rows}
            refs = [(region["class"], None) for region in annotations[name]["regions"]]
        else:
            predictions = {"current": photo_model.predict_photo(image)["detections"],
                           "challenger": photo_v2.predict_photo(image)["detections"], "center_box": PRIOR}
            refs = reference_boxes(annotations[name], path)
        counts = {}
        for method, detections in predictions.items():
            result = score_photo(refs, detections)
            rows[method].append(result)
            counts[method] = {k: result[k] for k in ("tp", "fp", "fn")}
        per_photo.append({"name": name, "counts": counts})
    if any(digest(m.WEIGHTS) != artifacts[k]["weights_sha256"] for k, m in models.items()):
        raise ValueError("Model weights changed during scoring")
    return {"unreadable_photos": unreadable, "artifacts": artifacts, "manifest_sha256": digest(MANIFEST), "photos": len(per_photo), "iou_threshold": 0.5,
            "methods": {k: summarize(v) for k, v in rows.items()}, "per_photo": per_photo}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "score"])
    action = parser.parse_args().action
    print(json.dumps(freeze() if action == "freeze" else compare(), indent=2))
