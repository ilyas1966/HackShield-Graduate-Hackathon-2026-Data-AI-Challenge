"""Fit the offline damage locator using only the official VehiDE Train file."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from vericlaim.photo_model import (
    MODEL_ID, WEIGHTS, _proposal_grid, box_iou, rank_regions, region_features, region_scores,
)


def fingerprint(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ground_truth(record, image):
    width, height = image.size
    boxes = []
    for region in record["regions"]:
        x, y = region["all_x"], region["all_y"]
        if not x or len(x) != len(y):
            raise ValueError(f"Invalid polygon metadata for {record['name']}")
        bounds = np.clip([min(x) / width, min(y) / height,
                          max(x) / width, max(y) / height], 0, 1)
        if bounds[2] > bounds[0] and bounds[3] > bounds[1]:
            boxes.append(bounds)
    return np.array(boxes, dtype=np.float32).reshape(-1, 4)


def anchor_shapes(train, rng):
    boxes = np.concatenate([gt for _, gt in train])
    sizes = np.log(np.clip(boxes[:, 2:] - boxes[:, :2], .035, .98))
    centers = sizes[rng.choice(len(sizes), size=12, replace=False)]
    for _ in range(35):
        labels = np.argmin(((sizes[:, None, :] - centers) ** 2).sum(axis=2), axis=1)
        for i in range(len(centers)):
            if (labels == i).any():
                centers[i] = sizes[labels == i].mean(0)
    return np.exp(centers).round(5).tolist()


def training_examples(train, proposals, rng):
    features, targets = [], []
    for path, truth in train:
        overlaps = np.zeros(len(proposals))
        for box in truth:
            overlaps = np.maximum(overlaps, box_iou(proposals, box))
        # Sample a mixture of background and nearby, partially overlapping windows.
        groups = [(overlaps < .15, 36), ((overlaps >= .15) & (overlaps < .35), 24),
                  (overlaps >= .5, 30)]
        indices = []
        for mask, limit in groups:
            choices = np.flatnonzero(mask)
            indices.extend(rng.choice(choices, size=min(len(choices), limit), replace=False))
        selected = np.array(indices, dtype=int)
        boxes = np.concatenate([proposals[selected], truth])
        with Image.open(path) as im:
            features.append(region_features(im, boxes))
        targets.extend(overlaps[selected] >= .5)
        targets.extend([True] * len(truth))
    return np.concatenate(features), np.array(targets, dtype=np.float32)


def fit_classifier(x, y, rng):
    mean, scale = x.mean(axis=0), x.std(axis=0).clip(.001)
    x = np.clip((x - mean) / scale, -8, 8)
    params = {
        "w1": rng.normal(0, np.sqrt(2 / x.shape[1]), (x.shape[1], 40)).astype(np.float32),
        "b1": np.zeros(40, np.float32), "w2": rng.normal(0, .1, 40).astype(np.float32),
        "b2": np.array(0., dtype=np.float32),
    }
    first = {name: np.zeros_like(value) for name, value in params.items()}
    second = {name: np.zeros_like(value) for name, value in params.items()}
    step = 0
    for _ in range(24):
        permutation = rng.permutation(len(y))
        for start in range(0, len(y), 256):
            idx = permutation[start:start + 256]
            batch = x[idx]
            act = np.maximum(0, batch @ params["w1"] + params["b1"])
            logits = act @ params["w2"] + params["b2"]
            residual = (1 / (1 + np.exp(-np.clip(logits, -30, 30))) - y[idx]) / len(idx)
            back = (residual[:, None] * params["w2"]) * (act > 0)
            gradients = {"w1": batch.T @ back + .00015 * params["w1"], "b1": back.sum(0),
                         "w2": act.T @ residual + .00015 * params["w2"], "b2": residual.sum()}
            step += 1
            for key, gradient in gradients.items():
                first[key] = .9 * first[key] + .1 * gradient
                second[key] = .999 * second[key] + .001 * gradient**2
                params[key] -= .001 * (first[key] / (1 - .9**step)) / (np.sqrt(second[key] / (1 - .999**step)) + 1e-8)
    return {**params, "mean": mean, "scale": scale}


def choose_threshold(calibration, proposals, parameters):
    results = []
    truth_count = 0
    for path, truth in calibration:
        truth_count += len(truth)
        matched = np.zeros(len(truth), dtype=bool)
        with Image.open(path) as im:
            scores = region_scores(region_features(im, proposals), parameters)
        for i in rank_regions(proposals, scores):
            overlaps = box_iou(truth, proposals[i])
            overlaps[matched] = 0
            hit = len(overlaps) > 0 and overlaps.max() >= .5
            if hit:
                matched[overlaps.argmax()] = True
            results.append((float(scores[i]), int(hit)))
    results.sort(reverse=True)
    hits = np.cumsum([hit for _, hit in results])
    f1 = 2 * hits / (truth_count + np.arange(1, len(hits) + 1))
    i = int(np.argmax(f1))
    return results[i][0], float(f1[i])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="Local directory containing 0Train_via_annos.json")
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--weights", type=Path, default=WEIGHTS)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    if args.limit < 30:
        parser.error("Use at least 30 official training images.")

    annotations = (args.dataset / "0Train_via_annos.json").read_bytes()
    records = list(json.loads(annotations).values())
    records.sort(key=lambda r: fingerprint("VeriClaim-VehiDE-train-v1/" + r["name"]))
    root = args.dataset / "image" / "image"
    train, calibration, manifest = [], [], []
    for row in records[:args.limit]:
        name = row["name"]
        path = root / name
        # Freeze membership by name before looking at labels, image content or results.
        # Filenames with the same timestamp are assigned to the same partition.
        group = name.split("image")[0]
        split = "calibration" if int(fingerprint("cal/" + group)[:8], 16) % 5 == 0 else "fit"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as im:
            if im.getexif().get(274, 1) != 1:
                # Polygons use the original coordinate space; do not reorient the labels.
                manifest.append({"name": name, "sha256": digest, "split": "skipped-orientation"})
                continue
            truth = ground_truth(row, im)
        (train if split == "fit" else calibration).append((path, truth))
        manifest.append({"name": name, "sha256": digest, "split": split})
    calibration_hashes = {r["sha256"] for r in manifest if r["split"] == "calibration"}
    overlap = {r["sha256"] for r in manifest if r["split"] == "fit"} & calibration_hashes
    if overlap:
        raise ValueError("Fit and calibration include identical image bytes.")
    rng = np.random.default_rng(20261209)
    anchors = anchor_shapes(train, rng)
    grid = _proposal_grid(anchors)
    x, y = training_examples(train, grid, rng)
    print(f"Fitting {len(x)} proposals across {len(train)} photos", flush=True)
    parameters = fit_classifier(x, y, rng)
    threshold, f1 = choose_threshold(calibration, grid, parameters)
    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    args.manifest.write_bytes(manifest_bytes)
    model = {
        "model_id": MODEL_ID, "anchors": anchors, "threshold": threshold,
        "provenance": {
            "dataset": "VehiDE", "official_split": "Train", "fit_images": len(train),
            "calibration_images": len(calibration), "sample_limit": args.limit,
            "train_annotations_sha256": hashlib.sha256(annotations).hexdigest(),
            "training_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "calibration_f1_iou50": f1,
        },
        "parameters": {k: v.tolist() for k, v in parameters.items()},
    }
    args.weights.write_text(json.dumps(model, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Selected threshold {threshold:.4f} from {len(calibration)} calibration images, F1@.50={f1:.4f}")


if __name__ == "__main__":
    main()
