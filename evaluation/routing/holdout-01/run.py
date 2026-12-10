"""Evaluate the frozen dossiers using the repository CLI from this interpreter."""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def verify():
    for name, digest in json.loads((HERE / "freeze.json").read_text()).items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Frozen input changed: {name}")


def main():
    verify()
    outputs = {}
    for claim_id, files in json.loads((HERE / "dossiers.json").read_text()).items():
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "policy.md").write_bytes((HERE / "policy.md").read_bytes())
            for name, content in files.items():
                (path / name).write_text(content)
            run = subprocess.run([sys.executable, "-m", "vericlaim", "run", claim_id, "--dataset", folder],
                                 cwd=ROOT, capture_output=True, text=True)
            outputs[claim_id] = json.loads(run.stderr if run.returncode else run.stdout)
    verify()
    gold = json.loads((HERE / "expected.json").read_text())
    assert set(outputs) == {row["claim_id"] for row in gold}
    for row in gold:
        result = outputs[row["claim_id"]]
        print(row["claim_id"], row["route"], result.get("route", "error"), result.get("fraud_score"))
    (HERE / "results.json").write_text(json.dumps(outputs, indent=2) + "\n")


if __name__ == "__main__":
    main()
