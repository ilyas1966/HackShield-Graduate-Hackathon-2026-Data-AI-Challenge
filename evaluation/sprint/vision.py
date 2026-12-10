"""Run one new statement against a local photo and replay after removing the raw files."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("projector", type=Path)
    args = parser.parse_args()
    env = dict(os.environ)
    env.pop("GEMINI_API_KEY", None)
    env.pop("VERICLAIM_CONTRACT_GGUF", None)
    env.update(
        VERICLAIM_VISION_MODEL=str(args.model.resolve()),
        VERICLAIM_VISION_PROJECTOR=str(args.projector.resolve()),
    )
    fixture = json.loads(
        (ROOT / "evaluation/contract-sprint/challenge.json").read_text()
    )
    form = fixture["form"]
    form["incident"]["description"] = "The left rear lamp cover is cracked."
    name = "photo" + args.photo.suffix.lower()
    form["attachments"].append({"type": "image", "path": name})
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "dossier"
        folder.mkdir()
        (folder / "claim.json").write_text(json.dumps(form))
        (folder / "motor.md").write_text(fixture["policy"])
        (folder / "workshop.txt").write_text(fixture["workshop"])
        shutil.copy(args.photo, folder / name)
        store_file = Path(tmp) / "store.json"
        cmd = [sys.executable, "-m", "vericlaim"]
        start = perf_counter()
        decision = json.loads(
            subprocess.check_output(
                [
                    *cmd,
                    "run",
                    form["claim_id"],
                    "--dataset",
                    folder,
                    "--specialists",
                    "--save-store",
                    store_file,
                ],
                cwd=ROOT,
                env=env,
            )
        )
        elapsed = perf_counter() - start
        folder.rename(Path(tmp) / "hidden-sources")
        for key in ("VERICLAIM_VISION_MODEL", "VERICLAIM_VISION_PROJECTOR"):
            env.pop(key, None)
        replay = json.loads(
            subprocess.check_output([*cmd, "replay", store_file], cwd=ROOT, env=env)
        )
        store = json.loads(store_file.read_text())
        finding = next(
            row for row in store["specialist_findings"] if row["stage"] == "vision"
        )
        print(
            json.dumps(
                {
                    "source_image": args.photo.name,
                    "comparisons": finding["details"]["comparisons"],
                    "mode": finding["mode"],
                    "status": finding["status"],
                    "route": decision["route"],
                    "fraud_score": decision["fraud_score"],
                    "seconds": round(elapsed, 3),
                    "replay_identical": replay == decision,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
