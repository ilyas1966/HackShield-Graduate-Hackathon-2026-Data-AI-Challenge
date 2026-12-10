"""Local dossier storage and orchestration. The core owns every insurance decision."""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import BinaryIO
from uuid import uuid4

from vericlaim.analysis import enrich_store
from vericlaim.decision import decide
from vericlaim.errors import ClaimError
from vericlaim.extract import build_store
from vericlaim.storage import save_store

from ..config import ROOT, Settings
from ..schemas import Case, Submission


class MissingCase(Exception):
    pass


class NotAnalyzed(Exception):
    pass


DATA = ROOT / "data/synthetic-dataset"
REPLAYS = ROOT / "evaluation/routing/paired-02/runs"
SUFFIXES = {".txt", ".md", ".pdf", ".jpeg", ".jpg", ".webp", ".png", ".wav"}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def safe_filename(name: str) -> str:
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,99}", name)
        or Path(name).suffix.lower() not in SUFFIXES
    ):
        raise ClaimError(
            "invalid_input", "Use a supported file with a simple filename."
        )
    return name


def verify_format(path: Path):
    suffix = path.suffix.lower()
    with path.open("rb") as stream:
        header = stream.read(16)
    signatures = {
        ".pdf": b"%PDF-",
        ".png": b"\x89PNG\r\n\x1a\n",
        ".jpg": b"\xff\xd8\xff",
        ".jpeg": b"\xff\xd8\xff",
    }
    if suffix in signatures and not header.startswith(signatures[suffix]):
        raise ClaimError("invalid_input", f"{path.name} does not match its file type.")
    if suffix in {".webp", ".wav"} and (
        header[:4] != b"RIFF"
        or header[8:12] != (b"WAVE" if suffix == ".wav" else b"WEBP")
    ):
        raise ClaimError("invalid_input", f"{path.name} has an invalid media header.")
    if suffix in {".txt", ".md"}:
        try:
            if "\x00" in path.read_text(encoding="utf-8"):
                raise ValueError
        except (ValueError, UnicodeError) as error:
            raise ClaimError(
                "invalid_input", f"{path.name} must contain UTF-8 text."
            ) from error


class ClaimService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = settings.storage
        self.demos = {c["claim_id"]: c for c in read_json(DATA / "claims.json")}
        self.replays = {
            p.name.removesuffix("-C-store.json"): p
            for p in REPLAYS.glob("*-C-store.json")
        }
        self.lock = Lock()

    def case(self, key: str) -> Case:
        if key in self.demos:
            description = self.demos[key]["incident"]["description"]
            item = Case(
                id=key,
                claim_id=key,
                description=description,
                status="ready",
                source="Organizer",
            )
        elif key in self.replays:
            store = read_json(self.replays[key])
            row = next(
                e for e in store["evidences"] if e["evidence_id"] == "ev-form-incident"
            )
            item = Case(
                id=key,
                claim_id=key,
                description=row["attributes"]["description"],
                status="analyzed",
                route=decide(store)["route"],
                source="Recorded replay",
            )
        elif (
            re.fullmatch(r"[a-f0-9]{32}", key)
            and (self.root / key / "claim.json").is_file()
        ):
            claim = read_json(self.root / key / "claim.json")
            item = Case(
                id=key,
                claim_id=claim["claim_id"],
                description=claim["incident"]["description"],
                status="ready",
                source="Submission",
            )
        else:
            raise MissingCase
        saved = self.root / key / "store.json"
        if saved.is_file():
            item.status = "analyzed"
            try:
                item.route = decide(read_json(saved))["route"]
            except (ValueError, OSError):
                item.status = "invalid"
                item.route = None
        return item

    def list_cases(self) -> list[Case]:
        uploaded = sorted(
            (
                p
                for p in self.root.glob("*/claim.json")
                if re.fullmatch("[0-9a-f]{32}", p.parent.name)
            ),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        return [
            self.case(key)
            for key in [
                *(p.parent.name for p in uploaded),
                *self.demos,
                *sorted(self.replays),
            ]
        ]

    def submit(self, form: Submission, files: list[tuple[str, BinaryIO]]) -> Case:
        if len(files) > self.settings.max_files:
            raise ClaimError("invalid_input", "Too many attachments.")
        self.root.mkdir(parents=True, exist_ok=True)
        key = uuid4().hex
        with TemporaryDirectory(dir=self.root) as tmp:
            stage = Path(tmp) / "dossier"
            stage.mkdir()
            names = set()
            claim = form.model_dump(mode="json", exclude_none=True)
            policy_ref = (claim.get("policy") or {}).get("contract_ref")
            attachments = []
            total = 0
            for filename, stream in files:
                name = safe_filename(filename)
                if name.casefold() in names:
                    raise ClaimError(
                        "invalid_input", "Attachment filenames must be unique."
                    )
                names.add(name.casefold())
                path = stage / name
                size = 0
                with path.open("xb") as output:
                    while chunk := stream.read(65536):
                        size += len(chunk)
                        total += len(chunk)
                        if total > self.settings.max_request:
                            raise ClaimError(
                                "invalid_input",
                                "Attachments exceed the dossier size limit.",
                            )
                        if size > self.settings.max_file:
                            raise ClaimError(
                                "invalid_input",
                                "An attachment exceeds the file size limit.",
                            )
                        output.write(chunk)
                if not size:
                    raise ClaimError("invalid_input", "Empty attachment.")
                verify_format(path)
                if name == policy_ref:
                    if path.suffix.lower() not in {".pdf", ".md", ".txt"}:
                        raise ClaimError(
                            "invalid_input", "Policy wording must be a document."
                        )
                elif path.suffix.lower() == ".wav":
                    attachments.append({"type": "audio", "path": name})
                else:
                    kind = (
                        "image"
                        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
                        else "document"
                    )
                    attachments.append({"type": kind, "path": name})
            if policy_ref and (
                safe_filename(policy_ref) != policy_ref
                or not (stage / policy_ref).is_file()
            ):
                raise ClaimError(
                    "invalid_input",
                    "The selected policy document must be included in the upload.",
                )
            claim["attachments"] = attachments
            save_store(stage / "claim.json", claim)
            stage.rename(self.root / key)
        return self.case(key)

    def store(self, key: str) -> dict:
        if self.case(key).status == "invalid":
            raise ClaimError(
                "invalid_input",
                "This saved evidence could not be validated. Inspect the original dossier.",
            )
        path = self.replays.get(key, self.root / key / "store.json")
        if not path.is_file():
            raise NotAnalyzed
        return read_json(path)

    def analyze(self, key: str) -> dict:
        with self.lock:
            case = self.case(key)
            if case.status in {"analyzed", "invalid"}:
                store = self.store(key)
            else:
                folder = DATA if key in self.demos else self.root / key
                store = build_store(folder, case.claim_id)
                enrich_store(store, folder, [], models=self.settings.models)
                decision = decide(store)
                save_store(self.root / key / "store.json", store)
                return {"decision": decision, "store": store}
        return {"decision": decide(store), "store": store}
