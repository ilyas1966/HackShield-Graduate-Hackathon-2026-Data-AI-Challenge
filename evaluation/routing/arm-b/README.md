# Arm B freeze

Run `.venv/bin/python evaluation/routing/arm-b/verify.py` from the repository root. The verifier checks the archive, dossier bundle, policy, labels and recorded decision checksums. It restores the CLI in a temporary directory and compares all decision fields for the 14 development cases. The manifest records Python, installed Python packages and the observed Poppler and Tesseract versions. These dependencies are external to the archive.

Arm B matched 10/14 expected routes. Its fraud referrals comprised two true positives and one false positive (H04). F02, F03 and F04 reached ordinary review. No expected specialist case was automatically processed. These cases informed development.

## Offline arm C entry point

Given a validated saved arm B store, run:

```sh
python -m vericlaim context-packet b.json > packet.json
python -m vericlaim context-review b.json --record fixture.json --save-store c.json
python -m vericlaim replay c.json
```

The packet contains the original store's evidence rows, domain, available attachment manifest and photo results. The derived routing and risk outputs are excluded. The fixture binds its review questions to the SHA-256 of UTF-8 JSON with sorted keys, compact separators and unescaped Unicode. Each question cites complete stored excerpts from two source types. See `tests/test_contextual_replay.py` for a complete recording. The recording represents offline candidate output; no provider is invoked. Quotation validation establishes source resolution. Whether the sources support a model's interpretation still requires grounding evaluation.
