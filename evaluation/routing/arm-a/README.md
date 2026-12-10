# Frozen deterministic CLI (arm A)

From the repository root, run `.venv/bin/python evaluation/routing/arm-a/verify.py`. The verifier checks the archive digest, extracts into a temporary directory, and compares complete CLI decision objects with all 14 historical results. These cases now serve as development regressions.

For a new dossier, unpack `cli.zip` into a separate directory, change into that directory, and run the environment’s Python executable with `-m vericlaim run CLAIM_ID --dataset /absolute/path/to/dossier`. The archive contains the runtime, weights, EvidenceStore schema, dependency requirements and public synthetic/sample inputs. Use externally supplied dossier assets where required. The manifest records the Python, dependency and system tool versions used for the freeze. System tools and Python itself are prerequisites.
