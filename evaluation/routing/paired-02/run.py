"""Run from repository root; pass --live only for the four authorized Gemini requests."""
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = HERE / "runs"
CASES = json.loads((HERE / "dossiers.json").read_text())


def verify():
    for name, digest in json.loads((HERE / "freeze.json").read_text()).items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Changed frozen input: {name}")


def run(folder, output, *args):
    start = time.monotonic()
    proc = subprocess.run([sys.executable, "-m", "vericlaim", *args], cwd=folder, capture_output=True, text=True)
    result = {"seconds": time.monotonic() - start, "exit_code": proc.returncode,
              "output": json.loads(proc.stderr if proc.returncode else proc.stdout)}
    output.write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    verify()
    OUT.mkdir(exist_ok=True)
    if "--live" in sys.argv:
        for cid in CASES:
            # Exclusive creation counts even an interrupted request against this run's budget.
            (OUT / f"{cid}-attempt").touch(exist_ok=False)
            result = run(ROOT, OUT / f"{cid}-C.json", "context-review", OUT / f"{cid}-B-store.json",
                         "--gemini", "--save-store", OUT / f"{cid}-C-store.json")
            print(cid, result["output"].get("route", result["output"].get("error")), flush=True)
            if result["output"].get("error") == "context_unavailable":
                break
    else:
        with tempfile.TemporaryDirectory() as tmp:
            for arm in ("A", "B"):
                runtime = Path(tmp) / arm
                with ZipFile(HERE.parent / f"arm-{arm.lower()}" / "cli.zip") as archive:
                    archive.extractall(runtime)
                for cid, files in CASES.items():
                    dossier = runtime / cid
                    dossier.mkdir()
                    for name, contents in files.items():
                        (dossier / name).write_text(contents)
                    (dossier / "policy.md").write_bytes((HERE / "policy.md").read_bytes())
                    opts = ["--save-store", OUT / f"{cid}-B-store.json"] if arm == "B" else []
                    result = run(runtime, OUT / f"{cid}-{arm}.json", "run", cid, "--dataset", dossier, *opts)
                    if result["exit_code"]:
                        raise RuntimeError(result)
    verify()


if __name__ == "__main__":
    main()
