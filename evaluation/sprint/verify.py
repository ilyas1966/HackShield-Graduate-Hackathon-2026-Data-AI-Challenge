"""Verify the four organizer decisions and the archived Arm C outputs with no provider keys."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "evaluation/routing/paired-02/runs"


def main():
    env = dict(os.environ)
    for key in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "VERICLAIM_CONTRACT_GGUF",
        "VERICLAIM_SPEECH_MODEL",
        "VERICLAIM_VISION_MODEL",
        "VERICLAIM_VISION_PROJECTOR",
    ):
        env.pop(key, None)

    def cli(*args):
        return json.loads(
            subprocess.check_output(
                [sys.executable, "-m", "vericlaim", *args], cwd=ROOT, env=env
            )
        )

    labels = json.loads(
        (ROOT / "data/synthetic-dataset/expected-results.json").read_text()
    )
    with TemporaryDirectory() as tmp:
        for case in labels:
            key = case["claim_id"]
            store = Path(tmp) / (key + ".json")
            start = perf_counter()
            result = cli("run", key, "--specialists", "--save-store", store)
            elapsed = perf_counter() - start
            assert (
                result["route"] == case["route"]
                and result["decision"] == case["coverage_decision"]
            ), key
            assert set(case["required_citations"]) <= set(result["citations"]), key
            assert result["fraud_risk"] == case["fraud_risk"], key
            assert cli("replay", store) == result, key
            print(
                key,
                result["decision"],
                result["route"],
                result.get("eligible_amount_eur"),
                f"{elapsed:.3f}s",
            )
    for path in sorted(ARCHIVE.glob("*-C-store.json")):
        key = path.name.removesuffix("-C-store.json")
        result = cli("replay", path)
        expected = json.loads((ARCHIVE / (key + "-C.json")).read_text())["output"]
        assert result == expected, key
        print(key, result["route"], "identical to archived decision")


if __name__ == "__main__":
    main()
