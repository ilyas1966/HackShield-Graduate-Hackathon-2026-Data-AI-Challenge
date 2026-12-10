# Claim–photo comparison pilot

The hackathon pilot is complete. The protocol below also describes the larger study originally proposed. The experiment uses Gemini 3.6 Flash and has no runtime dependency in VeriClaim. The two approaches and a claim-only control receive the same 36 statements in isolated requests.

## Review before inference

Copy review.csv for each of two reviewers. Use photos.json to open each original in data/raw/vehide/validation/validation/. Work independently at full resolution. Give each pair one verdict (supports, contradicts, insufficient_evidence) and a short visible reason. A missing VehiDE polygon cannot establish an intact part. Treat externally invisible conditions and illegible areas as insufficient. Resolve disagreements together before any test inference. If a statement is ambiguous, revise it and have both reviewers reassess. Finalize 12 cases per verdict. Save the adjudicated review.csv as gold.csv. Keep each original review. The four development photos in photos.json can be used to check instructions beforehand.

The evaluation photos were chosen from locally available, decodable validation images outside the two earlier localization holdouts. The selection excluded training-image archive fingerprints and repeated image bytes. The 12 evaluation photos were deliberately chosen for contrastive visible-detail and visibility-limit questions. This small constructed set measures behavior on these cases.

## Run

Use an authorized Gemini API project and photos cleared for the provider. Supply GEMINI_API_KEY via the environment. Set the account budget or quota as agreed for the pilot. From the repository root run:

```sh
.venv/bin/python evaluation/vlm/pilot.py run --gold /path/to/gold.csv --out data/raw/vlm-run
```

A sends only the statement and photo. B sends only the photo to the extractor, once per unique photo. It stores individually schema-validated image evidence entries with source hash and unscored confidence (zero sentinel). Its verifier receives the statement and those exact entries. Every positive or contradictory finding must cite an entry. The control receives only the statement. Gold labels are excluded from all request bodies. Calls use the same model, isolated contexts and independently shuffled verification jobs. Saved responses support resuming a stopped run. Extraction failures and malformed answers block reporting until accounted for. Report failures and any repeated billable requests separately.

## Blind review and scoring

Reviewers see grounding.csv and the photos. Keep grading-key.json private until grading is complete. Mark grounded=yes only when the reason accurately describes a visible feature or a genuine limit of visibility and provides evidence relevant to the proposition. An invented detail or unsupported inference earns no. Adjudicate disputed judgments before scoring. Inspect B's citations separately for whether each cited record supports its reason.

```sh
.venv/bin/python evaluation/vlm/pilot.py score --gold /path/to/gold.csv --out data/raw/vlm-run --input-rate INPUT --cached-rate CACHED --output-rate OUTPUT
```

Supply the actual project tier's per-million-token rates. Cost is an estimate from recorded usage including thinking tokens. Verify any charges against billing. Latencies are observed client round trips. For B, report verifier-only latency, cold extraction plus verification, and extraction amortized over three statements. Costs include the 12 extraction calls once. [Provider pricing](https://aistudio.google.com/docs/pricing)

Report correct verdicts, grounded reasons and jointly correct and grounded out of 36. Report false contradictions among all 24 noncontradictory pairs and separately among the 12 insufficient pairs. The agreed screening rule requires at least 29 jointly correct and grounded, zero false contradictions among the 12 insufficient cases and verdict accuracy higher than the text-only control. Compare paired disagreements on the same photographs. If both pass with similar performance, B offers reusable visual evidence and a claim-independent extraction step. Keep the architecture decision open until measured.

## December 11 deadline pilot

The completed sample contains six statements across P01 and P02. All 18 explanations received a blind grounding judgment. Approach A is the hackathon demo choice.

| Method | Correct verdict | Grounded reason | Both correct and grounded | False contradictions | Calls | Mean API seconds per pair |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A · Direct | 6/6 | 6/6 | 6/6 | 0/4 | 6 | 3.7 |
| B · Evidence-first | 4/6 | 2/6 | 2/6 | 1/4 | 8 | 5.6 |
| Text only | 3/6 | 1/6 | 1/6 | 0/4 | 6 | 4.0 |

All three methods had zero false contradictions on the two insufficient-evidence cases. B missed a visible opening on P01 and twice described P02's visible cracks as internal. The free-tier estimate for the 20 successful requests was USD 0. Latency includes extraction amortized across B's three statements per photo and excludes deliberate pacing. This two-photo sample supports a demo choice and leaves general accuracy uncertain.

### Reproduce the six-pair pilot offline

From the repository root, after installing the README dependencies, run

```sh
for photo in P01 P02; do
  env -u GEMINI_API_KEY .venv/bin/python evaluation/vlm/pilot.py score \
    --photo "$photo" --gold evaluation/vlm/archive/gold.csv --out evaluation/vlm/archive \
    --input-rate 0 --cached-rate 0 --output-rate 0
done
```

Compare the three output rows per photo with [the recorded scores](pilot-results.json). The archive includes the adjudicated labels, blind judgments, grading keys, extracted observations, final model answers, token counts and measured round-trip times. The visual reference notes were drafted by the assistant. The team reported agreement on the six verdicts.

The repo distributes text evidence and photo hashes. The original VehiDE photos and the reviewer PDF embedding them stay local under the project’s [dataset distribution instructions](../../data/vehide/README.md). Obtain the originals separately to inspect the pixels. Individual working sheets stay local to preserve reviewer privacy. The published records omit provider response identifiers, opaque signatures and request payloads. Scoring uses the final answers and requires neither image files nor a provider account.
