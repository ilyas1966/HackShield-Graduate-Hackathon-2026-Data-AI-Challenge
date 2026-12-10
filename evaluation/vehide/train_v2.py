"""Train the spatial template ranker exclusively on VehiDE Train."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from PIL import Image

from evaluation.vehide.train import ground_truth
from vericlaim.photo_model import box_iou, rank_regions
from vericlaim.photo_v2 import WEIGHTS, image_features, region_scores


def load_examples(root, manifest):
    annotations = json.loads((root / "0Train_via_annos.json").read_bytes())
    fit, calibration = [], []
    for row in manifest:
        if row["split"] not in {"fit", "calibration"}:
            continue
        path = root / "image/image" / row["name"]
        if sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(f"Train file differs from the manifest: {path.name}")
        with Image.open(path) as image:
            boxes = ground_truth(annotations[path.name], image)
            sample = (image_features(image), boxes)
            if row["split"] == "calibration":
                calibration.append(sample)
                continue
            fit.append(sample)
            flipped = boxes.copy()
            flipped[:, [0, 2]] = 1 - boxes[:, [2, 0]]
            fit.append((image_features(image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)), flipped))
    return fit, calibration


def select_policy(scores, boxes, calibration):
    matches, confidences = [], []
    for row, (_, truth) in zip(scores, calibration):
        indices = rank_regions(boxes, row)
        available = list(range(len(truth)))
        hits = []
        for index in indices:
            overlap = box_iou(truth[available], boxes[index])
            hit = bool(len(overlap) and overlap.max() >= .5)
            if hit:
                available.pop(int(overlap.argmax()))
            hits.append(hit)
        matches.append(hits)
        confidences.append(row[indices])
    total = sum(len(truth) for _, truth in calibration)
    best = (-1., 0, 0.)
    for limit in (1, 2, 3, 4, 5):
        confidence = np.array(confidences)[:, :limit]
        hit = np.array(matches)[:, :limit]
        for threshold in (0., .05, .1, .15, .2, .25):
            keep = confidence >= threshold
            f1 = 2 * (keep & hit).sum() / (total + keep.sum())
            if f1 > best[0]:
                best = (float(f1), limit, threshold)
    return best


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("data", type=Path)
    p.add_argument("--weights", type=Path, default=WEIGHTS)
    p.add_argument("--manifest", type=Path, default=Path(__file__).with_name("training-manifest.json"))
    args = p.parse_args()
    fit, cal = load_examples(args.data, json.loads(args.manifest.read_bytes()))
    sample = np.concatenate([truth for _, truth in fit])
    # Sample observed box geometries in proportion to their frequency.
    rng = np.random.default_rng(42)
    boxes = sample[rng.choice(len(sample), min(1600, len(sample)), replace=False)]
    x = np.stack([features for features, _ in fit])
    mean, scale = x.mean(0), x.std(0).clip(.01)
    x = np.clip((x - mean) / scale, -4, 4)
    targets = np.stack([np.max([box_iou(boxes, box) for box in truth], axis=0) for _, truth in fit])
    # A smooth approximation to a match supplies training signal near the IoU cutoff.
    y = np.clip((targets - .35) / .3, 0, 1)
    prior = y.mean(0)
    cross = x.T @ (y - prior)
    gram = x.T @ x
    cal_x = np.stack([features for features, _ in cal])
    best_f1 = -1
    for regularization in (100, 1000, 5000, 20000):
        coeff = np.linalg.solve(gram + regularization * np.eye(len(mean)), cross).astype(np.float32)
        model = dict(mean=mean, scale=scale, prior=prior, coeff=coeff, boxes=boxes)
        f1, limit, threshold = select_policy(region_scores(cal_x, model), boxes, cal)
        if f1 > best_f1:
            best_f1 = f1
            best_model = dict(**model, limit=limit, threshold=threshold, regularization=regularization)
    np.savez_compressed(args.weights, **best_model)
    print(f"fit={len(fit)//2} calibration={len(cal)} calibration_f1={best_f1:.6f}",
          {key: best_model[key] for key in ('regularization', 'limit', 'threshold')})


if __name__ == "__main__":
    main()
