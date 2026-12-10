# Paired held-out image evaluation

The evaluation asks whether image evidence improves **claim-level inconsistency detection** in synthetic vehicle diagrams. One claim is one observation. The baseline and the image-enabled run see identical declarations, policy terms, estimates and attachment lists. The production CLI's `--no-images` switch selects the baseline.

## Protocol fixed before implementation

- The corpus contains 16 newly authored claims with new identifiers, dates and estimates. Known contradictions can be visual, financial, temporal or combined. Controls include corroborating evidence, another vehicle view, an unspecified damage location, missing imagery and an unreadable attachment.
- A positive label means an evidenced contradiction. A front view can contradict an explicit front-damage assertion. A clear front view provides no information about rear damage. Missing or unreadable evidence alone carries a negative inconsistency label; it can still justify review. Fraud and coverage are separate outcomes.
- The illustration generator reuses the public SVG vehicle silhouettes, removes the original damage layers and descriptive text, varies paint, and draws new damage overlays. Visible view captions identify only the view. The claims and image instances are held out; the illustration style and source silhouettes are shared with development. The set is balanced with eight inconsistent and eight other cases.
- The independent author assigned the labels before detector implementation and kept them outside the runtime dataset. The scorer verifies a SHA-256 of the materialised files and label bytes. The frozen digest is `299202a5465f3bb61948a51016e6e6164ed292c84f22ca1e36c51f0b7daaa712`.
- Each case runs twice through `python -m vericlaim run`. A prediction is positive exactly when the saved EvidenceStore's `consistency.status` equals `inconsistent`. An execution failure aborts scoring. The primary comparison is F1, with higher F1 as the improvement criterion. Report confusion counts, precision, recall and paired per-claim outcomes. An empty precision, recall or F1 denominator yields 0.

## Results on the frozen claims

| Evidence available | True positives | False positives | Misses | True negatives | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Form, policy and estimate | 3 | 0 | 5 | 8 | 1.000 | 0.375 | 0.545 |
| Same evidence plus images | 8 | 0 | 0 | 8 | 1.000 | 1.000 | 1.000 |

Image evidence recovered all five contradictions missed by the baseline. For example, HX-71 reports visible damage to the front bumper. Its estimate agrees with the declaration, but its front-view drawing has no damage marking. HX-46 reports rear damage and supplies only a front view. Both runs correctly left it unflagged. [Paired predictions and unrounded metrics](results.json)

These results apply to this 16-claim synthetic benchmark. The detector recognizes three starter vehicle silhouettes and their red damage overlays. The descriptions use a limited vocabulary. A photo, an unfamiliar drawing style, or an unrecognized description can leave a genuine discrepancy undetected. Independent vehicle designs, natural photographs and real-world performance remain untested.

From the repository root, reproduce the paired results with the following command.

```sh
.venv/bin/python evaluation/image_damage/evaluate.py
```
