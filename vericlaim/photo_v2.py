"""Rank learned damage-box templates from the spatial appearance of a vehicle photo."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from .errors import ClaimError
from .photo_model import rank_regions

MODEL_ID = "vehide-spatial-v2"
WEIGHTS = Path(__file__).with_name("vehide_spatial.npz")


def image_features(image):
    rgb = np.asarray(image.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR),
                     dtype=np.float32) / 255
    grey = rgb.mean(axis=2)
    dy, dx = np.gradient(grey)
    magnitude = np.hypot(dx, dy)
    angle = np.mod(np.arctan2(dy, dx), np.pi)
    channels = [*rgb.transpose(2, 0, 1), grey**2, magnitude]
    channels.extend(magnitude * (np.floor(angle * 4 / np.pi) == i) for i in range(4))
    tiled = np.stack(channels, axis=-1).reshape(4, 16, 4, 16, -1).mean(axis=(1, 3))
    return np.append(tiled.ravel(), np.log(image.width / image.height)).astype(np.float32)


@lru_cache(maxsize=1)
def load_model():
    try:
        with np.load(WEIGHTS, allow_pickle=False) as archive:
            return {key: archive[key] for key in archive.files}
    except (ValueError, OSError) as exc:
        raise ClaimError("photo_model_unavailable", f"Cannot load {WEIGHTS.name}: {exc}") from exc


def region_scores(features, model):
    scaled = np.clip((features - model["mean"]) / model["scale"], -4, 4)
    return np.clip(model["prior"] + scaled @ model["coeff"], 0, 1)


def predict_photo(image):
    model = load_model()
    scores = region_scores(image_features(image), model)
    threshold = float(model["threshold"])
    indices = rank_regions(model["boxes"], scores)[:int(model["limit"])]
    detections = [{"bbox": model["boxes"][i].tolist(), "label": "visible_damage", "score": float(scores[i])}
                  for i in indices if scores[i] >= threshold]
    return {"model_id": MODEL_ID, "threshold": threshold, "score": float(scores.max()),
            "damage": "detected" if detections else "unknown", "view": "unknown", "detections": detections}
