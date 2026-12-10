"""Score the fixed denominator and check replay of accepted live decisions."""
import json
import subprocess
import sys

from run import CASES, HERE, OUT, ROOT, verify

verify()
labels = json.loads((HERE / "expected.json").read_text())
summary = {}
for arm in "ABC":
    routes = {}
    timings = []
    for cid in CASES:
        path = OUT / f"{cid}-{arm}.json"
        if not path.exists():
            routes[cid] = "not_run"
            continue
        run = json.loads(path.read_text())
        decision = run["output"]
        timings.append(run["seconds"])
        routes[cid] = decision.get("route", decision.get("error"))
        if arm == "C" and run["exit_code"] == 0:
            store = OUT / f"{cid}-C-store.json"
            replay = subprocess.check_output([sys.executable, "-m", "vericlaim", "replay", store], cwd=ROOT)
            assert json.loads(replay) == decision
            prior = json.loads((OUT / f"{cid}-B-store.json").read_text())
            current = json.loads(store.read_text())
            assert {k: v for k, v in current.items() if k not in ("context_review", "context_metrics")} == prior
    summary[arm] = {"routes": routes, "correct": sum(r == labels[i]["route"] for i, r in routes.items()),
                    "denominator": len(labels), "wall_seconds": timings,
                    "false_fraud_referrals": [i for i,r in routes.items() if r=="fraud_review" and labels[i]["route"]!=r],
                    "missed_fraud_referrals": [i for i,r in routes.items() if labels[i]["route"]=="fraud_review" and r in ("automatic", "human_review")],
                    "no_decision": [i for i,r in routes.items() if r not in ("automatic", "human_review", "fraud_review")],
                    "risky_automatic": [i for i,r in routes.items() if r=="automatic" and labels[i]["route"]!=r]}
(HERE / "summary.json").write_text(json.dumps(summary, indent=2)+"\n")
print(json.dumps(summary))
