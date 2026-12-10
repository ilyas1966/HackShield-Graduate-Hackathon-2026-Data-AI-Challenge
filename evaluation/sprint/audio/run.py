"""Exercise actual STT through the public CLI, then replay each stored decision offline."""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def cli(*args):
    return json.loads(
        subprocess.check_output([sys.executable, "-m", "vericlaim", *args], cwd=ROOT)
    )


def main():
    expected = json.loads((HERE / "expected.json").read_text())
    challenge = json.loads(
        (ROOT / "evaluation/contract-sprint/challenge.json").read_text()
    )
    for case in expected["samples"]:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            claim = challenge["form"]
            (folder / "claim.json").write_text(json.dumps(claim))
            (folder / "motor.md").write_text(challenge["policy"])
            (folder / "workshop.txt").write_text(
                challenge["workshop"] + expected["workshop_statement"]
            )
            shutil.copy(HERE / case["file"], folder)
            start = monotonic()
            decision = cli(
                "run",
                claim["claim_id"],
                "--dataset",
                folder,
                "--audio",
                case["file"],
                "--save-store",
                folder / "store.json",
            )
            elapsed = monotonic() - start
            store = json.loads((folder / "store.json").read_text())
            transcript = next(
                row for row in store["evidences"] if row["source_type"] == "audio"
            )
            result = next(
                item
                for item in store["specialist_findings"]
                if item["stage"] == "audio"
            )
            (folder / case["file"]).unlink()
            assert cli("replay", folder / "store.json") == decision
            print(
                json.dumps(
                    {
                        "file": case["file"],
                        "model": transcript["attributes"]["model"],
                        "segments": transcript["attributes"]["segments"],
                        "status": result["status"],
                        "route": decision["route"],
                        "expected": case["route"],
                        "seconds": round(elapsed, 3),
                        "comparisons": result["details"]["comparisons"],
                    }
                )
            )


if __name__ == "__main__":
    main()
