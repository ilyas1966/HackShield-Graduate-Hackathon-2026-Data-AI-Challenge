"""Run the frozen contract challenge using the CLI and compare source-free replay."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def cli(args, env):
    return json.loads(
        subprocess.check_output(
            [sys.executable, "-m", "vericlaim", *args], cwd=ROOT, env=env
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", type=Path, help="Optional local Qwen2.5 Instruct GGUF."
    )
    args = parser.parse_args()
    challenge = json.loads((HERE / "challenge.json").read_text())
    env = dict(os.environ)
    for key in (
        "GEMINI_API_KEY",
        "VERICLAIM_CONTRACT_GGUF",
        "VERICLAIM_VISION_MODEL",
        "VERICLAIM_VISION_PROJECTOR",
    ):
        env.pop(key, None)
    replay_env = env.copy()
    if args.model:
        env["VERICLAIM_CONTRACT_GGUF"] = str(args.model.resolve())
    rows = []
    for case in challenge["cases"]:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "claim"
            folder.mkdir()
            form = json.loads(json.dumps(challenge["form"]))
            if "description" in case:
                form["incident"]["description"] = case["description"]
            (folder / "claim.json").write_text(json.dumps(form))
            (folder / "motor.md").write_text(
                challenge["policy"] + case.get("append", "")
            )
            (folder / "workshop.txt").write_text(challenge["workshop"])
            if "other_policy" in case:
                (folder / "other.md").write_text(case["other_policy"])
            path = Path(tmp) / "store.json"
            start = perf_counter()
            decision = cli(
                [
                    "run",
                    form["claim_id"],
                    "--dataset",
                    folder,
                    "--specialists",
                    "--save-store",
                    path,
                ],
                env,
            )
            seconds = round(perf_counter() - start, 3)
            folder.rename(Path(tmp) / "hidden-sources")
            replay = cli(["replay", path], replay_env)
            finding = json.loads(path.read_text())["specialist_findings"][0]
            details = finding["details"]
            clauses = [p["clause_id"] for p in details["passages"]]
            rows.append(
                {
                    "case": case["id"],
                    "expected_route": case["expected_route"],
                    "route": decision["route"],
                    "amount_eur": decision.get("eligible_amount_eur"),
                    "expected_amount_eur": case["eligible_amount_eur"],
                    "matches": (decision["route"], decision.get("eligible_amount_eur"))
                    == (case["expected_route"], case["eligible_amount_eur"]),
                    "clauses": clauses,
                    "required_retrieved": set(case["required_clauses"]) <= set(clauses),
                    "foreign_clauses": sorted(
                        set(case.get("forbidden_clauses", [])) & set(clauses)
                    ),
                    "status": finding["status"],
                    "inference": details["inference"],
                    "seconds": seconds,
                    "replay_identical": replay == decision,
                }
            )
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
