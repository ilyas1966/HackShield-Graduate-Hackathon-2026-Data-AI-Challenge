# VehiDE photo localization benchmark

## Protocol fixed before model development

Use the official VehiDE test split if supplied, otherwise the official validation split. Reserve 128 distinct photos using ascending SHA-256 of the UTF-8 string `VeriClaim-VehiDE-v1/` followed by the annotation's exact filename. Skip exact photo bytes present in the official training split, and repeated bytes within the held-out selection. Keep photos with zero regions. Freeze the identifiers, content hashes and split annotation digest before inference. Do not use the held-out photos or annotations to fit the model or select a threshold.

Measure whether the production photo extractor localizes annotated damage. Convert each annotation polygon to its axis-aligned bounding rectangle, and normalize coordinates by the image dimensions. Within each photo, sort predictions by decreasing score and match each to the unmatched reference box with greatest intersection-over-union (IoU). A match requires IoU ≥ 0.50. Each prediction and each annotation can contribute at most one match. Pool matches, extra predictions and missed annotations across all 128 photos to compute precision, recall and F1 at the deployed threshold. The primary metric is F1. Report the same metrics for a fixed central-box baseline that predicts one box spanning the middle half of the width and height on every photo.

Also report the number of photos with detections, abstentions, and at least one correct localization. Include abstentions in the denominator and count every unmatched ground-truth region as a miss. Report recall by annotated category if the release provides damage-type labels. The class-agnostic detector predicts a damage region without assigning a damage type. This benchmark measures localization in the released vehicle photo collection. It does not measure insurance coverage decisions, fraud or real-world prevalence.

## Frozen cohort

The Kaggle version 1 checkout supplies Train and Val annotations. The manifest contains 128 of the 2,324 official Val photos. One candidate matched a Train image by archive CRC32 and uncompressed size and was skipped. All selected photos have distinct SHA-256 hashes and pass the archive integrity checks. The split has 349 annotated instances across seven native categories. All 128 selected photos contain annotated damage, so the benchmark cannot estimate how often the detector would falsely flag a clean vehicle. The split controls exact duplicates; it does not guarantee that two different photos depict different vehicles. [Frozen manifest](manifest.json)

## Reproduction

From the repository root, install the CLI dependencies. Place the version 1 release under `data/raw/vehide/` with the two annotation files and the `image/image/` (Train) and `validation/validation/` (Val) directories. The manifest records the held-out annotation hash and a SHA-256 for each selected photo. Reproduce the selection from the full release, compare it with the recorded manifest, then run the same extractor used for claim attachments.

```sh
.venv/bin/python -m evaluation.vehide.evaluate freeze > /tmp/vehide-manifest.json
cmp evaluation/vehide/manifest.json /tmp/vehide-manifest.json
.venv/bin/python -m evaluation.vehide.evaluate score
```

With a partial local download, the freeze command also accepts `data/raw/vehide/zip-index.json`, mapping each release archive member name to its integer CRC32 and uncompressed size. It checks all Train member keys, excludes matching validation keys, and verifies the size and CRC32 of each selected photo before hashing its bytes. Identical bytes necessarily have the same size and CRC32. Scoring requires only the selected photos, their annotation file, and the frozen manifest.

## Measured results

The local detector matched 16 of 349 annotated regions on 128 held-out photographs. Of its 181 proposals, 165 missed the required overlap. It abstained on 27 photos. All 128 inputs decoded. The fixed central box matched 17 regions. Every photo had annotated damage, so the false-alarm rate on undamaged cars remains unknown. These scores support keeping the boxes advisory. [Per-photo results and model digest](results.json)

| Method | Precision | Recall | F1 at IoU 0.50 |
| --- | ---: | ---: | ---: |
| Local detector | 0.0884 | 0.0458 | 0.0604 |
| Fixed central box | 0.1328 | 0.0487 | 0.0713 |

The model used 813 official Train photos to fit its texture and geometry classifier and 185 other Train photos to choose the reporting threshold of 0.7184. Two of the 1,000 selected Train photos were excluded because of EXIF orientation. Scores rank candidate regions. To reproduce training into temporary files, run the following command from the repository root. [Training manifest](training-manifest.json)

```sh
.venv/bin/python -m evaluation.vehide.train data/raw/vehide --manifest /tmp/training-manifest.json --weights /tmp/vehide_locator.json
```

## Comparing a second detector

The primary comparison uses pooled region F1 at IoU 0.50 on fresh official validation photos. Run all three methods on identical images and polygon boxes. Report precision, recall, number of proposals and misses alongside F1. A new CLI default requires a strictly higher F1 than both the original detector and the fixed central box on this sample. Choose the model parameters and operating point using official Train data before the comparison. Each photo command also accepts `--model v1` or `--model v2` for explicit reproduction.

V2 learned to rank 1,600 box templates from color and edge patterns in a 4×4 grid. Training used 813 photos and their horizontal flips. Another 185 official Train photos selected the ridge penalty, threshold and box count. The deployed settings are a penalty of 1,000, threshold of 0.15 and at most three boxes per photo.

| Method | Matches | Extra boxes | Missed regions | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| V2 spatial detector | 42 | 124 | 287 | .253 | .128 | .170 |
| V1 texture detector | 38 | 147 | 291 | .205 | .116 | .148 |
| Fixed central box | 10 | 117 | 319 | .079 | .030 | .044 |

All three methods were scored on 128 fresh files containing 329 annotated regions. One archive-verified file failed decoding and its three regions counted as misses for each method. Paired bootstrap resampling of photographs (10,000 draws, NumPy seed 42) gave a 95% percentile interval for the V2 F1 improvement of −0.009 to +0.054 over V1 and +0.077 to +0.180 over the central box. The observed F1 meets the criterion for switching the advisory CLI default to V2. [Per-photo counts and artifact hashes](fresh-results.json)

Reproduce from the repository root with the original release installed locally.

```sh
.venv/bin/python -m evaluation.vehide.train_v2 data/raw/vehide --weights /tmp/vehide_spatial.npz
.venv/bin/python -m evaluation.vehide.compare freeze > /tmp/fresh-manifest.json
cmp /tmp/fresh-manifest.json evaluation/vehide/fresh-manifest.json
.venv/bin/python -m evaluation.vehide.compare score
```
