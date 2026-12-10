"""Bounded local PDF text and OCR extraction with per-page method and quality."""

import csv
import io
import os
import re
import subprocess
import tempfile
from pathlib import Path

from .errors import ClaimError

MAX_PAGES = 30


def _run(command):
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=True,
            timeout=30,
            text=True,
            env={**os.environ, "LC_ALL": "C"},
        )
    except FileNotFoundError as exc:
        raise ClaimError(
            "extraction_failed", f"Local document tool {command[0]} is unavailable."
        ) from exc
    except (subprocess.SubprocessError, UnicodeError, OSError) as exc:
        raise ClaimError(
            "extraction_failed",
            f"Local document tool {command[0]} could not process this document.",
        ) from exc
    return result.stdout


def _ocr_page(image):
    """Group Tesseract words into lines, retaining the weakest word confidence."""
    tsv = _run(["tesseract", str(image), "stdout", "--psm", "6", "tsv"])
    lines = {}
    for word in csv.DictReader(
        io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE
    ):
        if word["level"] == "5" and word["text"].strip():
            key = tuple(word[name] for name in ("block_num", "par_num", "line_num"))
            lines.setdefault(key, []).append((word["text"], float(word["conf"]) / 100))
    return [
        (" ".join(word for word, _ in words), min(score for _, score in words))
        for words in lines.values()
    ]


def read_pdf_pages(data: bytes, *, estimate_labels=()):
    with tempfile.TemporaryDirectory(prefix="vericlaim-pdf-") as tmp:
        path = Path(tmp) / "document.pdf"
        path.write_bytes(data)
        info = _run(["pdfinfo", str(path)])
        page_match = re.search(r"^Pages:\s+(\d+)\s*$", info, re.MULTILINE)
        if re.search(r"^Encrypted:\s+yes", info, re.MULTILINE) or not page_match:
            raise ClaimError(
                "extraction_failed",
                "The PDF is encrypted or has no readable page count.",
            )
        count = int(page_match[1])
        if not 1 <= count <= MAX_PAGES:
            raise ClaimError(
                "extraction_failed",
                f"The PDF exceeds the {MAX_PAGES}-page processing limit.",
            )
        pages = []
        for page in range(1, count + 1):
            select = ["-f", str(page), "-l", str(page)]
            text = _run(
                ["pdftotext", *select, "-layout", "-enc", "UTF-8", str(path), "-"]
            )
            lines = [(line.strip(), 1.0) for line in text.splitlines() if line.strip()]
            has_image = _page_has_image(path, select) if lines else True
            if has_image and any(
                line.partition(":")[0].casefold().strip() in estimate_labels
                for line, _ in lines
            ):
                raise ClaimError(
                    "low_quality",
                    f"PDF page {page} mixes native estimate fields with raster content. "
                    "A reviewer must check both for additional or conflicting fields.",
                )
            if lines and not has_image:
                pages.append(("native", lines))
            else:
                prefix = Path(tmp) / "scan"
                _run(
                    [
                        "pdftoppm",
                        *select,
                        "-singlefile",
                        "-scale-to",
                        "2200",
                        "-png",
                        str(path),
                        str(prefix),
                    ]
                )
                lines = _ocr_page(prefix.with_suffix(".png"))
                if not lines:
                    raise ClaimError(
                        "low_quality", f"PDF page {page} contains no readable text."
                    )
                pages.append(("ocr", lines))
        return pages


def _page_has_image(path, select):
    listing = _run(["pdfimages", *select, "-list", str(path)])
    return any(re.match(r"^\s*\d+\s+\d+\s+", line) for line in listing.splitlines())
