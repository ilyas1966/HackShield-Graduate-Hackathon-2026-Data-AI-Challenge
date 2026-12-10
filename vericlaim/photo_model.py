"""Class-agnostic damage proposals from VehiDE training photographs.

All coordinates are fractions of the displayed image, with the origin at top
left. The shipped JSON contains numeric parameters only. No data or model
downloads occur during inference.
"""

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from .errors import ClaimError


WEIGHTS = Path(__file__).with_name("vehide_locator.json")
MODEL_ID = "vehide-texture-locator-v1"
GRID = 32
MAX_DETECTIONS = 5


def _proposal_grid(anchors):
    boxes = []
    for width, height in anchors:
        nx = min(18, max(2, int(np.ceil((1 - width) / (width / 3))) + 1))
        ny = min(18, max(2, int(np.ceil((1 - height) / (height / 3))) + 1))
        left, top = np.meshgrid(np.linspace(0, 1 - width, nx), np.linspace(0, 1 - height, ny))
        boxes.append(np.column_stack([left.ravel(), top.ravel(), left.ravel() + width, top.ravel() + height]))
    return np.clip(np.concatenate(boxes).astype(np.float32), 0, 1)


def _texture_integral(image):
    rgb = image.convert("RGB").resize((GRID * 4, GRID * 4), Image.Resampling.BILINEAR)
    color = np.asarray(rgb, dtype=np.float32) / 255
    grey = np.asarray(rgb.convert("L"), dtype=np.float32) / 255
    blur = np.asarray(rgb.convert("L").filter(ImageFilter.GaussianBlur(2)), dtype=np.float32) / 255
    dy, dx = np.gradient(grey)
    grad = np.hypot(dx, dy)
    angle = np.mod(np.arctan2(dy, dx), np.pi)
    channels = [grey, grey**2, color.max(2) - color.min(2), color[:, :, 0] - color[:, :, 2],
                np.abs(grey - blur), grad, (grad > .08), (grey < .18), (grey > .85)]
    for direction in range(4):
        channels.append(grad * (np.floor(angle * 4 / np.pi) == direction))
    pixels = np.stack(channels, axis=-1)
    grid = pixels.reshape(GRID, 4, GRID, 4, -1).mean(axis=(1, 3))
    return np.pad(grid.cumsum(0).cumsum(1), ((1, 0), (1, 0), (0, 0)))


def _mean_features(integral, left, top, right, bottom):
    x1 = np.clip(np.floor(left * GRID).astype(int), 0, GRID - 1)
    y1 = np.clip(np.floor(top * GRID).astype(int), 0, GRID - 1)
    x2 = np.clip(np.ceil(right * GRID).astype(int), x1 + 1, GRID)
    y2 = np.clip(np.ceil(bottom * GRID).astype(int), y1 + 1, GRID)
    total = integral[y2, x2] - integral[y2, x1] - integral[y1, x2] + integral[y1, x1]
    return total / ((x2 - x1) * (y2 - y1))[:, None]


def region_features(image, boxes):
    """Measure local color, texture and edge direction inside and around each proposal."""
    integral = _texture_integral(image)
    left, top, right, bottom = boxes.T
    width, height = right - left, bottom - top
    cx, cy = left + width / 2, top + height / 2
    inside = _mean_features(integral, left, top, right, bottom)
    surround = _mean_features(integral, left - width / 2, top - height / 2, right + width / 2, bottom + height / 2)
    parts = [inside, inside - surround]
    for x1, x2 in ((left, cx), (cx, right)):
        for y1, y2 in ((top, cy), (cy, bottom)):
            parts.append(_mean_features(integral, x1, y1, x2, y2))
    parts.extend([cx, cy, width, height, np.log(width / height), width * height])
    return np.column_stack(parts).astype(np.float32)


def box_iou(boxes, box):
    overlap = np.maximum(0, np.minimum(boxes[:, 2:], box[2:]) - np.maximum(boxes[:, :2], box[:2]))
    intersection = np.prod(overlap, axis=1)
    union = np.prod(boxes[:, 2:] - boxes[:, :2], axis=1) + np.prod(box[2:] - box[:2]) - intersection
    return intersection / np.maximum(union, 1e-12)


def rank_regions(boxes, scores):
    """Highest scores first, suppressing duplicate overlapping windows."""
    indices = np.argsort(-scores, kind="stable")
    kept = []
    while len(indices) and len(kept) < MAX_DETECTIONS:
        index = indices[0]
        kept.append(index)
        others = indices[1:]
        indices = others[box_iou(boxes[others], boxes[index]) < .35]
    return kept


def region_scores(features, parameters):
    scaled = np.clip((features - parameters["mean"]) / parameters["scale"], -8, 8)
    hidden = np.maximum(0, scaled @ parameters["w1"] + parameters["b1"])
    logits = hidden @ parameters["w2"] + parameters["b2"]
    return 1 / (1 + np.exp(-np.clip(logits, -30, 30)))


@lru_cache(maxsize=1)
def _load_model():
    try:
        model = json.loads(WEIGHTS.read_text(encoding="utf-8"))
        if model["model_id"] != MODEL_ID:
            raise ValueError("Unsupported VehiDE photo model format")
        anchors = np.asarray(model["anchors"], dtype=np.float32)
        if anchors.shape != (12, 2) or not np.all((anchors > 0) & (anchors <= 1)):
            raise ValueError("Invalid proposal anchors")
        parameters = {}
        for name, shape in {"mean": (84,), "scale": (84,), "w1": (84, 40), "b1": (40,),
                            "w2": (40,), "b2": ()}.items():
            value = np.asarray(model["parameters"][name], dtype=np.float32)
            if value.shape != shape or not np.all(np.isfinite(value)):
                raise ValueError(f"Invalid parameter {name}")
            parameters[name] = value
        threshold = float(model["threshold"])
        if not 0 <= threshold <= 1 or np.any(parameters["scale"] <= 0):
            raise ValueError("Invalid model threshold or feature scale")
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        raise ClaimError("photo_model_unavailable", f"Cannot load photo locator {WEIGHTS.name}: {exc}") from exc
    return _proposal_grid(anchors), parameters, threshold


def predict_photo(image):
    """Score decoded, EXIF-oriented photo pixels. No finding means abstention."""
    boxes, parameters, threshold = _load_model()
    scores = region_scores(region_features(image, boxes), parameters)
    detections = [
        {"bbox": boxes[i].tolist(), "label": "visible_damage", "score": float(scores[i])}
        for i in rank_regions(boxes, scores) if scores[i] >= threshold
    ]
    return {
        "model_id": MODEL_ID, "threshold": threshold, "score": float(scores.max()),
        "view": "unknown", "damage": "detected" if detections else "unknown", "detections": detections,
    }
