"""Compare the two production CLI modes on the frozen paired benchmark."""

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from corpus import HERE, ROOT, materialise

FROZEN_SHA256 = "299202a5465f3bb61948a51016e6e6164ed292c84f22ca1e36c51f0b7daaa712"


def fingerprint(dataset, label_bytes):
    digest = hashlib.sha256()
    for path in sorted(dataset.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(dataset).as_posix().encode() + b"\0")
            digest.update(path.read_bytes() + b"\0")
    digest.update(label_bytes)
    return digest.hexdigest()


def prediction(dataset, claim_id, store_file, options):
    command = [sys.executable, "-m", "vericlaim", "run", claim_id,
               "--dataset", str(dataset), "--save-store", str(store_file), *options]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if completed.returncode:
        raise RuntimeError(f"CLI failed for {claim_id} with {options}: {completed.stderr}")
    store = json.loads(store_file.read_text())
    if store["claim_id"] != claim_id:
        raise ValueError(f"CLI returned the wrong claim for {claim_id}")
    return store["consistency"]["status"] == "inconsistent"


def metrics(rows, mode):
    tp = sum(row["inconsistent"] and row[mode] for row in rows)
    fp = sum(not row["inconsistent"] and row[mode] for row in rows)
    fn = sum(row["inconsistent"] and not row[mode] for row in rows)
    tn = len(rows) - tp - fp - fn
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0,
    }


def evaluate():
    label_bytes = (HERE / "labels.json").read_bytes()
    labels = json.loads(label_bytes)
    with tempfile.TemporaryDirectory() as tmp:
        dataset = Path(tmp) / "dataset"
        ids = materialise(dataset)
        if set(ids) != set(labels) or len(ids) != len(labels):
            raise ValueError("Evaluation labels must match the corpus one-to-one")
        digest = fingerprint(dataset, label_bytes)
        if digest != FROZEN_SHA256:
            raise ValueError("Evaluation inputs or labels differ from the frozen corpus")
        rows = []
        for claim_id in ids:
            row = {"claim_id": claim_id, "inconsistent": labels[claim_id]}
            for mode, options in (("baseline", ["--no-images"]), ("with_images", [])):
                store_file = Path(tmp) / f"{claim_id}-{mode}.json"
                row[mode] = prediction(dataset, claim_id, store_file, options)
            rows.append(row)
    return {
        "corpus_sha256": digest, "claims": len(rows),
        "baseline": metrics(rows, "baseline"), "with_images": metrics(rows, "with_images"),
        "per_claim": rows,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
