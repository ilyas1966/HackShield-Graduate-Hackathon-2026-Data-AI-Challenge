"""Resume only the three packets authorized after the first quota window."""
import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

from run import CASES, HERE, OUT, ROOT, run, verify

IDS = ("M83", "J29", "R65")


def main():
    verify()
    assert hashlib.sha256((HERE / "freeze.json").read_bytes()).hexdigest() == "e5ae3809a445505763c85c54767875a16f9d6941fe128adc95063e65494c05a5"
    with tempfile.TemporaryDirectory() as tmp:
        runtime = Path(tmp) / "runtime"
        with ZipFile(HERE.parent / "arm-b/cli.zip") as archive:
            archive.extractall(runtime)
        for cid in IDS:
            folder = Path(tmp) / cid
            folder.mkdir()
            for name, value in CASES[cid].items():
                (folder / name).write_text(value)
            shutil.copyfile(HERE / "policy.md", folder / "policy.md")
            saved = Path(tmp) / "b.json"
            result = run(runtime, Path(tmp) / "decision.json", "run", cid, "--dataset", folder, "--save-store", saved)
            assert result["exit_code"] == 0 and json.loads(saved.read_text()) == json.loads((OUT / f"{cid}-B-store.json").read_text())
    previous = OUT / "M83-C.json"
    assert json.loads(previous.read_text())["exit_code"] != 0
    for cid in IDS:
        if (OUT / f"{cid}-C-store.json").exists():
            raise RuntimeError(f"{cid} already completed")
    with (OUT / "M83-C-first-window.json").open("x") as backup:
        backup.write(previous.read_text())
    for cid in IDS:
        (OUT / f"{cid}-attempt-reset").touch(exist_ok=False)
        result = run(ROOT, OUT / f"{cid}-C.json", "context-review", OUT / f"{cid}-B-store.json",
                     "--gemini", "--save-store", OUT / f"{cid}-C-store.json")
        print(cid, result["output"].get("route", result["output"].get("error")), flush=True)
        if result["output"].get("error") == "context_unavailable":
            break
        if cid != IDS[-1]:
            time.sleep(15)
    verify()


if __name__ == "__main__":
    main()
