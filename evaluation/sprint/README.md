# VeriClaim review desk

The candidate runs locally on `codex/emergency-integration`. The frozen submission and its recorded Arm C results remain available at `d46e5278133ac1631a2a07d941e098e245461807`. The web service never selects a hosted provider.

## Reproduce the demo

1. Start FastAPI and Vite with the [root README commands](../../README.md#local-claims-review-desk). For PDF extraction, install Poppler and Tesseract with English data. For the browser acceptance tests, install Google Chrome. The application itself works with a modern browser.
2. Open the register and select **CLM-SYN-001 → Run analysis**. On **Decision & evidence**, follow the estimate and deductible citations. The eligible amount is €1,550. On **Decision letter**, download the text or use the browser’s print dialog to save a PDF.
3. Open **R65**. Its stored Arm C question quotes the claimant’s account and the workshop’s description of a courtesy van. The decision remains undetermined, with ordinary human review. This reads a recorded Gemini response from disk.
4. Use **New claim** for an unseen synthetic dossier. Enter the actual incident and policy fields, select the bound wording and attach a repair estimate, photo or English PCM WAV. Unknown policy wording or a material unresolved observation goes to review. The dashboard counts reflect files in the selected storage directory.

```sh
env -u GEMINI_API_KEY .venv/bin/python -m vericlaim replay evaluation/routing/paired-02/runs/R65-C-store.json
.venv/bin/python evaluation/sprint/verify.py
.venv/bin/python -m unittest discover -s tests -v
cd frontend
npm run build
npm run test:browser
```

The browser tests use the running desk and create a synthetic submission. For separate test data, set `VERICLAIM_STORAGE` when starting FastAPI. Use `PLAYWRIGHT_BASE_URL` to select a different running desk.

## HTTP API

The interactive OpenAPI documentation is at [localhost:8000/docs](http://127.0.0.1:8000/docs). All HTTP operations are local. Uploaded file and dossier limits are 16 MiB and 40 MiB, with at most 16 attachments. Specialist limits are tighter for some media. Use simple filenames. The server creates the storage identifier. Repeating analysis for a previously analyzed case returns its saved evidence.

| Method and path | Contract |
| --- | --- |
| `GET /api/claims` | Ready organizer dossiers, user submissions and four recorded Arm C dossiers. |
| `POST /api/claims` | Multipart `dossier` containing JSON with `claim_id`, `incident` and optional `policy`. Repeat `files` for attachments. A supplied `policy.contract_ref` must match one uploaded policy file. Returns the case and server-generated ID. |
| `POST /api/claims/{id}/analysis` | Analyze persisted inputs or replay an existing snapshot. Returns the decision and canonical EvidenceStore. |
| `GET /api/claims/{id}/decision` and `/evidence` | Get the blind decision or its stored evidence. A pending dossier returns HTTP 409. |
| `GET /api/claims/{id}/letter` and `/letter/download` | Get the deterministic letter as JSON or download UTF-8 text. All four dispositions use the validated arbiter result. |

Example from the repository root using the supplied sample policy:

```sh
curl --fail-with-body http://127.0.0.1:8000/api/claims \
  -F 'dossier={"claim_id":"DESK-EXAMPLE","incident":{"type":"collision","date":"2026-11-17","description":"A collision during parking.","estimated_amount_eur":1850},"policy":{"policy_id":"EXAMPLE","coverage":["collision_damage"],"effective_from":"2026-01-01","effective_to":"2026-12-31","deductible_eur":300,"contract_ref":"wording.md"}}' \
  -F 'files=@data/synthetic-dataset/contracts/auto-policy-synthetic.md;filename=wording.md' \
  -F 'files=@data/sample-claim/repair-estimate.txt;filename=estimate.txt'
```

Copy the returned `id` into `POST /api/claims/{id}/analysis`. Body validation, invalid formats and ambiguous paths produce structured errors. A missing case returns 404. Requests exceeding the HTTP body limit return 413. Invalid file contents detected during specialist processing are preserved as failures for review.

## Optional offline inference

Configure local model paths in the server’s environment **before startup**. The CLI reads the same variables. No key, training service, vector database or model download is used at inference time. New submissions under a different configuration create new snapshots. Existing snapshots retain their original evidence.

| Capability | Configuration and supported scope |
| --- | --- |
| Policy | `VERICLAIM_CONTRACT_GGUF` selects a local Qwen2.5 Instruct GGUF. Install llama.cpp with `llama-completion`. Without a model, policy-scoped BM25 plus the existing deterministic reasoner run. The model can propose a question with a passage and claim-fact citation. A bad response causes abstention. |
| Speech | Set `VERICLAIM_SPEECH_MODEL` to the local Whisper English model and install whisper.cpp with `whisper-cli`. Without that setting the adapter attempts PocketSphinx if installed (`python -m pip install pocketsphinx==5.1.1`). The shared input limit is a 60-second, 16-bit, one- or two-channel PCM WAV at 8–48 kHz. Install FFmpeg for resampling. The checked-in recordings are already mono 16 kHz. |
| Vision | `VERICLAIM_VISION_MODEL` and `VERICLAIM_VISION_PROJECTOR` select matching SmolVLM weights and projector. Install llama.cpp with `llama-mtmd-cli`. The service first matches reviewed recordings to the exact statement and photo digest. Unseen live observations remain unreviewed. Up to four local inference attempts are made per dossier. |
| Runtime | `VERICLAIM_STORAGE` selects the dossier/snapshot directory (default `.vericlaim-data`). `VERICLAIM_ORIGINS` is a comma-separated browser allowlist. Vite proxies `/api` to `VITE_API_TARGET` (default `http://127.0.0.1:8000`). `VITE_API_BASE` overrides the browser API base. |

The optional runtime packages are `llama.cpp`, `whisper.cpp` and `ffmpeg` in Homebrew. Obtain weights from the [Qwen release](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67), [Whisper ggml release](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-tiny.en.bin) and [SmolVLM release](https://huggingface.co/ggml-org/SmolVLM-500M-Instruct-GGUF/tree/72e986006ef53e37cdd3f6d4241c90b0f01df376). The checked outputs identify the exact weight digests. For SmolVLM use the Q8_0 model and matching F16 projector. The source photo is from the locally installed VehiDE validation split. It is outside this repository. [Dataset setup](../../data/vehide/README.md)

```sh
.venv/bin/python evaluation/contract-sprint/evaluate.py
.venv/bin/python evaluation/contract-sprint/evaluate.py --model "$VERICLAIM_CONTRACT_GGUF"
.venv/bin/python evaluation/sprint/audio/run.py
.venv/bin/python evaluation/sprint/vision.py \
  data/raw/vehide/validation/validation/01102020_094657image929398.jpg \
  "$VERICLAIM_VISION_MODEL" "$VERICLAIM_VISION_PROJECTOR"
```

For a standalone CLI dossier, list a WAV in `claim.json` as `{"type":"audio","path":"statement.wav"}`, or pass a dossier-relative `--audio statement.wav` to `vericlaim run`. Listed recordings enable the specialists automatically. Use `--specialists` on an existing dossier for the enhanced policy and visual paths. Stored specialist records replay without weights, photos, audio or raw PDFs.

## Verification and experiment boundaries

The four organizer fixtures and the new synthetic fixtures are development checks. R65 and the other archived contextual decisions are historical replay. Mock provider tests exercise failure handling and provenance. None of these checks estimates production accuracy.

| Acceptance check | Observed outcome |
| --- | --- |
| Four organizer fixtures | CLI and web API produced covered/automatic (€1,550), undetermined/human review, undetermined/specialist fraud review, and not covered/automatic. The sample standalone dossier remained under human review. |
| Historical Arm C | All four replayed decision objects matched the archived JSON exactly with no Gemini key. |
| Audio | Whisper tiny.en transcribed both synthetic recordings on CPU. Against workshop line 3, “The door is broken” supported the statement and preserved automatic processing. “The door is intact” contradicted the statement and required ordinary review. Both replayed without the WAV. [Measured transcripts and timings](audio/whisper-results.jsonl) |
| Bundled recognizer comparison | PocketSphinx 5.1.1 heard “a door” in both recordings. The narrow extractor left the referent unresolved in both. Routes matched 1/2, and neither yielded a corroboration or contradiction. The Whisper run above is the verified audio demo. [Alternative recognizer output](audio/pocketsphinx-results.jsonl) |
| Vision | On P02, exact reviewed pairs returned insufficient evidence (C03), support (C13) and contradiction (C16). [Recorded pair results](reviewed-photos.json) |
| Unseen wording on P02 | SmolVLM returned **contradicts** while its own reason said the left rear lamp cover was cracked, agreeing with the statement. Arbitration preserved a zero fraud score and routed to human review. End-to-end CPU times were 79.674 s on llama.cpp 0.5.0 and 42.443 s on 1.1.1. Both replayed identically. [First run](vision-result.json) · [Second runtime](vision-result-1.1.1.json) |
| Additions and failure handling | Tests cover native and scanned policy recognition, wrong-policy isolation, source deletion, tampered evidence, unavailable models, mismatched image views, limits and upload traversal, four letters and a real browser upload-to-letter workflow. |

All specialist experiments used local compute with **zero hosted calls and zero API charges**. Timings include process startup and extraction and vary by machine. The VLM evaluation reused a known photo. The speech evaluation used synthetic English speech with a simple component proposition. The verifier abstains on other sentences, unresolved references, uncertain scope and missing providers. No acoustic features contribute to a fraud score.

This is a single-user local demonstration. One worker serializes analysis. Browser print provides PDF export. Signed decisions, binding amendments from separate unverified documents, handwriting, robust multilingual speech, independent local-model accuracy evaluation and multi-user review assignment remain outside the verified scope. The arbiter recomputes decisions from trusted local snapshots. Hashes establish provenance within that trust boundary.

### Frozen contract challenge

The team froze four development cases and their expected routes and amounts before implementing BM25. The two comparison modes used identical dossiers. Each run removed access to the input folder and compared the entire replayed CLI decision with the original. The exact inputs, freeze digest, timings, retrieved clause IDs, model identity and questions are tracked. [Frozen specification](../contract-sprint/challenge.json) · [Deterministic outputs](../contract-sprint/deterministic.json) · [Local Qwen outputs](../contract-sprint/local-qwen.json)

| Dossier | Expected | BM25 + deterministic contract reasoning | Same packet + Qwen2.5-0.5B-Instruct Q4_K_M |
| --- | --- | --- | --- |
| Base collision | Automatic, €1,330 | Automatic, €1,330 | Human review |
| Flood endorsement and cross-reference | Human review | Human review | Human review |
| Unrelated policy in same folder | Automatic, €1,330 | Automatic, €1,330 | Human review |
| Collision form describes mechanical breakdown | Human review | Automatic, €1,330 | Human review |
| Correct route and amount | | 3/4 | 2/4 |
| Human-review rate | 2/4 | 1/4 | 4/4 |

Both modes retrieved the required clauses in 4/4 dossiers, excluded the foreign amendment and reproduced all four decisions on blind replay. Qwen raised a relevant exclusion question for the reported breakdown. It asked for a deductible already supplied in both straightforward cases and asked about the deductible on the flood endorsement. A valid citation identifies a real packet entry. Its presence alone cannot establish that a question is relevant. End-to-end times ranged from 0.17–0.24 seconds for deterministic processing and 1.87–2.31 seconds for Qwen on this machine. The demo defaults to deterministic processing. The local model remains available to inspect how its questions affect routing.

### Candidate layout

```text
backend/app/                 FastAPI routes, Pydantic contracts and local configuration
  services/                  Dossier intake, analysis, replay and decision letters
frontend/src/                React app, typed API client and Tailwind styles
  features/                  Dashboard, new claim, analysis, findings, evidence and letter
frontend/tests/              Playwright browser-to-engine checks
vericlaim/                   Existing CLI, specialists, model adapters and blind arbiter
contracts/                   EvidenceStore JSON schema
data/                        Official samples, synthetic policies and reviewed response records
evaluation/contract-sprint/  Frozen four-case challenge, runner and measured results
evaluation/sprint/           Reproduction guide, speech clips, vision results and verification
evaluation/routing/          Historical routing comparisons and offline Arm C stores
tests/                       Regression and acceptance tests, native and scanned PDF fixtures
```
