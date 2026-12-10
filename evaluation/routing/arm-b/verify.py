"""Restore the frozen CLI and verify each historical decision in isolation."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
BASELINE = HERE.parent / "holdout-01"


def main():
    archive = HERE / "cli.zip"
    manifest = json.loads((HERE / "manifest.json").read_text())
    if hashlib.sha256(archive.read_bytes()).hexdigest() != manifest["archive_sha256"]:
        raise ValueError("Arm B archive checksum mismatch")
    for name, digest in manifest["inputs"].items():
        if hashlib.sha256((BASELINE / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Development input changed: {name}")
    if hashlib.sha256((HERE / "results.json").read_bytes()).hexdigest() != manifest["results_sha256"]:
        raise ValueError("Frozen decisions changed")
    with tempfile.TemporaryDirectory() as tmp:
        runtime = Path(tmp) / "runtime"
        with ZipFile(archive) as bundle:
            bundle.extractall(runtime)
        dossiers = json.loads((BASELINE / "dossiers.json").read_text())
        expected = json.loads((HERE / "results.json").read_text())
        if dossiers.keys() != expected.keys():
            raise ValueError("Baseline case IDs disagree")
        for claim_id, files in dossiers.items():
            folder = Path(tmp) / claim_id
            folder.mkdir()
            for name, content in files.items():
                (folder / name).write_text(content)
            (folder / "policy.md").write_bytes((BASELINE / "policy.md").read_bytes())
            output = subprocess.check_output(
                [sys.executable, "-m", "vericlaim", "run", claim_id, "--dataset", str(folder)], cwd=runtime
            )
            if json.loads(output) != expected[claim_id]:
                raise ValueError(f"Decision differs for {claim_id}")
    print(f"Verified {len(expected)} frozen decisions")


if __name__ == "__main__":
    main()
