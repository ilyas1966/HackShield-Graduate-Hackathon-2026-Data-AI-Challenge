"""Local WAV transcription and replayable comparison of explicit damage statements."""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import wave
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .errors import ClaimError
from .model_config import model_identity

MAX_AUDIO_BYTES = 12 * 1024 * 1024
MAX_DURATION_SECONDS = 60
TARGET_RATE = 16_000


class AudioSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Segment(AudioSchema):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=4096)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_ms <= self.start_ms or not self.text.strip():
            raise ValueError(
                "Expected a nonempty transcript segment with increasing timestamps."
            )
        return self


class Transcript(AudioSchema):
    model: str = Field(min_length=1)
    segments: list[Segment] = Field(min_length=1, max_length=256)


class AudioRecord(AudioSchema):
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    duration_ms: int | None = Field(default=None, ge=1, le=MAX_DURATION_SECONDS * 1000)
    model: str = Field(min_length=1)
    segments: list[Segment] = Field(default_factory=list, max_length=256)
    error: str | None = None

    @model_validator(mode="after")
    def coherent(self):
        if self.error:
            if self.segments:
                raise ValueError(
                    "A failed transcription cannot contain accepted speech segments."
                )
            return self
        if not self.sha256 or not self.duration_ms or not self.segments:
            raise ValueError(
                "Successful transcription requires the audio identity, duration and text."
            )
        previous = 0
        for segment in self.segments:
            if segment.start_ms < previous or segment.end_ms > self.duration_ms:
                raise ValueError(
                    "Transcript segment lies outside its source recording."
                )
            previous = segment.end_ms
        return self


class Comparison(AudioSchema):
    audio_id: str
    segment_index: int
    part: str
    condition: Literal["damaged", "intact"]
    verdict: Literal["supports", "contradicts", "insufficient_evidence"]
    source_id: str | None = None
    source_ref: str | None = None
    excerpt: str | None = None


def _model_name() -> str:
    try:
        return f"pocketsphinx-{version('pocketsphinx')}/en-us"
    except PackageNotFoundError:
        return "pocketsphinx/en-us"


def _pcm(data: bytes) -> tuple[bytes, int]:
    """Read bounded uncompressed PCM before allowing ffmpeg to resample it."""
    try:
        with wave.open(io.BytesIO(data), "rb") as stream:
            channels, width, rate, count, encoding, _ = stream.getparams()
            if (
                encoding != "NONE"
                or width != 2
                or channels not in (1, 2)
                or not 8000 <= rate <= 48000
            ):
                raise ClaimError(
                    "invalid_input",
                    "Provide a 16-bit PCM WAV with one or two channels at 8–48 kHz.",
                )
            if not 0 < count <= rate * MAX_DURATION_SECONDS:
                raise ClaimError(
                    "invalid_input", "Audio must contain up to 60 seconds of speech."
                )
            pcm = stream.readframes(count)
    except (wave.Error, EOFError) as exc:
        raise ClaimError(
            "invalid_input", "The WAV header is missing or unreadable."
        ) from exc
    if len(pcm) != count * width * channels:
        raise ClaimError("invalid_input", "The WAV recording is truncated.")
    duration_ms = max(1, round(count * 1000 / rate))
    if channels == 1 and rate == TARGET_RATE:
        return pcm, duration_ms
    command = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-f",
        "s16le",
        "-ar",
        str(rate),
        "-ac",
        str(channels),
        "-i",
        "pipe:0",
        "-f",
        "s16le",
        "-ar",
        str(TARGET_RATE),
        "-ac",
        "1",
        "pipe:1",
    ]
    try:
        converted = subprocess.run(
            command, input=pcm, capture_output=True, timeout=15, check=True
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ClaimError(
            "extraction_failed", "Could not convert the recording to mono 16 kHz PCM."
        ) from exc
    return converted.stdout, duration_ms


def _whisper(pcm: bytes, model: Path) -> Transcript:
    """Run whisper.cpp on a validated canonical WAV. No hosted fallback."""

    try:
        identity = model_identity(model)
        with TemporaryDirectory(prefix="vericlaim-audio-") as tmp:
            output = Path(tmp) / "words"
            wav = Path(tmp) / "input.wav"
            with wave.open(str(wav), "wb") as stream:
                stream.setparams((1, 2, TARGET_RATE, 0, "NONE", "not compressed"))
                stream.writeframes(pcm)
            subprocess.run(
                [
                    "whisper-cli",
                    "-m",
                    str(model),
                    "-f",
                    str(wav),
                    "-l",
                    "en",
                    "-oj",
                    "-of",
                    str(output),
                    "-ng",
                    "-t",
                    "4",
                ],
                check=True,
                timeout=90,
                capture_output=True,
            )
            rows = json.loads(output.with_suffix(".json").read_text())["transcription"]
        segments = [
            Segment(
                start_ms=r["offsets"]["from"],
                end_ms=r["offsets"]["to"],
                text=r["text"].strip(),
            )
            for r in rows
            if r["text"].strip() and r["offsets"]["to"] > r["offsets"]["from"]
        ]
        return Transcript(model="whisper.cpp/" + identity, segments=segments)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as error:
        raise ClaimError(
            "extraction_failed",
            "Local Whisper could not return a timestamped English transcript.",
        ) from error


def transcribe(pcm: bytes, duration_ms: int) -> Transcript:
    """Decode English speech locally with the bundled, general-vocabulary model."""
    try:
        from pocketsphinx import Decoder

        decoder = Decoder(samprate=TARGET_RATE, frate=100, loglevel="ERROR")
        decoder.start_utt()
        decoder.process_raw(pcm, False, True)
        decoder.end_utt()
        segments = []
        words = []
        start_ms = end_ms = 0
        for word in decoder.seg() or ():
            if word.word.startswith(("<", "[")):
                continue
            start = word.start_frame * 10
            end = min(duration_ms, (word.end_frame + 1) * 10)
            if start >= end:
                continue
            if words and start - end_ms > 600:
                segments.append(
                    Segment(start_ms=start_ms, end_ms=end_ms, text=" ".join(words))
                )
                words = []
            if not words:
                start_ms = start
            words.append(re.sub(r"\(\d+\)$", "", word.word))
            end_ms = end
        if words:
            segments.append(
                Segment(start_ms=start_ms, end_ms=end_ms, text=" ".join(words))
            )
    except (ImportError, RuntimeError, OSError, ValueError) as exc:
        raise ClaimError(
            "extraction_failed",
            "The local English speech recognizer was unavailable or failed.",
        ) from exc
    if not segments:
        raise ClaimError(
            "low_quality",
            "The recognizer could not recover speech from this recording.",
        )
    return Transcript(model=_model_name(), segments=segments)


def _audio_row(folder: Path, path: Path, model: Path | None) -> dict:
    resolved = path.resolve() if path.is_absolute() else (folder / path).resolve()
    if not resolved.is_relative_to(folder):
        raise ClaimError("invalid_input", "Audio must belong to the current dossier.")
    source_ref = resolved.relative_to(folder).as_posix()
    digest = None
    duration = None
    try:
        with resolved.open("rb") as stream:
            data = stream.read(MAX_AUDIO_BYTES + 1)
        if len(data) > MAX_AUDIO_BYTES:
            raise ClaimError(
                "invalid_input", "WAV file exceeds the 12 MiB intake limit."
            )
        digest = hashlib.sha256(data).hexdigest()
        pcm, duration = _pcm(data)
        transcript = _whisper(pcm, model) if model else transcribe(pcm, duration)
        record = AudioRecord(
            sha256=digest,
            duration_ms=duration,
            model=transcript.model,
            segments=transcript.segments,
        )
    except (ClaimError, OSError, ValidationError) as exc:
        error = (
            str(exc)
            if isinstance(exc, ClaimError)
            else "The audio or its timestamped transcript could not be validated."
        )
        record = AudioRecord(
            sha256=digest,
            duration_ms=duration,
            model="whisper.cpp" if model else _model_name(),
            error=error,
        )
    return _record_row(source_ref, record)


def _record_row(source_ref: str, record: AudioRecord) -> dict:
    attrs = record.model_dump()
    packet = json.dumps(
        [source_ref, attrs], sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    evidence_id = "ev-audio-" + hashlib.sha256(packet).hexdigest()
    text = record.error or " ".join(segment.text for segment in record.segments)
    return {
        "evidence_id": evidence_id,
        "source_type": "audio",
        "source_ref": source_ref,
        "claim": text,
        "confidence": 0.0,
        "attributes": attrs,
    }


# Compare the same named exterior component across sources. Different components can
# both be damaged; a changed location alone therefore cannot establish disagreement.
_COMPONENT = r"(?:(?:front|rear|back|left|right) ){0,2}(?:bumper|door|mirror|window|wheel|windshield|windscreen|hood|bonnet|roof)"
_STATE = (
    r"(?:damaged|broken|cracked|dented|scratched|intact|undamaged|unbroken|not damaged)"
)
_STATEMENT = re.compile(
    rf"(?:the |my |our )?(?P<part>{_COMPONENT}) (?:is|was) (?P<state>{_STATE})",
    re.IGNORECASE,
)


def _fact(text: str) -> tuple[str, str] | None:
    match = _STATEMENT.fullmatch(" ".join(text.lower().split()).strip(" .!"))
    if not match:
        return None
    part = re.sub(r"\bback\b", "rear", match["part"])
    state = (
        "intact"
        if match["state"] in ("intact", "undamaged", "unbroken", "not damaged")
        else "damaged"
    )
    return part, state


def _document_statements(store: dict):
    for row in store["evidences"]:
        eid = row["evidence_id"]
        attrs = row.get("attributes", {})
        if eid == "ev-form-incident":
            yield eid, row["source_ref"] + "/description", attrs["description"]
        elif eid == "ev-repair-estimate":
            for point in attrs.get("reported_statements", []):
                if point.get("confidence", 1.0) < 0.8:
                    continue
                location = f"L{point['line']}"
                if "page" in point:
                    location = f"page={point['page']}&line={point['line']}"
                yield (
                    eid,
                    row["source_ref"].split("#", 1)[0] + "#" + location,
                    point["excerpt"],
                )


def _assess(store: dict) -> dict:
    documents = []
    for eid, ref, excerpt in _document_statements(store):
        for sentence in re.split(r"(?<=[.!?])\s+", excerpt):
            fact = _fact(sentence)
            if fact:
                documents.append((eid, ref, excerpt, fact))
    observations = []
    audio_ids = []
    failed = unresolved = False
    for row in store["evidences"]:
        if row["source_type"] != "audio":
            continue
        record = AudioRecord.model_validate(row["attributes"])
        if row != _record_row(row["source_ref"], record):
            raise ClaimError(
                "citation_invalid",
                "The stored audio row no longer matches its transcript and provenance.",
            )
        eid = row["evidence_id"]
        audio_ids.append(eid)
        if record.error:
            failed = True
        for number, segment in enumerate(record.segments):
            fact = _fact(segment.text)
            if not fact:
                unresolved = True
                continue
            matches = [
                (key, ref, excerpt, other[1])
                for key, ref, excerpt, other in documents
                if other[0] == fact[0]
            ]
            fields = {
                "audio_id": eid,
                "segment_index": number,
                "part": fact[0],
                "condition": fact[1],
            }
            if not matches:
                observations.append(
                    Comparison(**fields, verdict="insufficient_evidence")
                )
            for key, ref, excerpt, other_state in matches:
                verdict = "supports" if other_state == fact[1] else "contradicts"
                observations.append(
                    Comparison(
                        **fields,
                        verdict=verdict,
                        source_id=key,
                        source_ref=ref,
                        excerpt=excerpt,
                    )
                )
    cited = list(
        dict.fromkeys(
            audio_ids + [item.source_id for item in observations if item.source_id]
        )
    )
    declared = {
        r["source_ref"]
        for r in store.get("attachment_manifest", [])
        if r["role"] == "audio_statement"
    }
    processed = {
        r["source_ref"] for r in store["evidences"] if r["source_type"] == "audio"
    }
    if not declared.issubset(processed):
        raise ClaimError(
            "citation_invalid", "A declared recording is missing its audio evidence."
        )
    if not audio_ids:
        raise ClaimError(
            "citation_invalid", "An audio assessment requires an audio evidence row."
        )
    if failed:
        status, summary = (
            "failed",
            "Transcription failed; a reviewer must check the original audio.",
        )
    elif any(item.verdict == "contradicts" for item in observations):
        status, summary = (
            "review",
            "The transcribed component condition conflicts with a cited dossier statement.",
        )
    elif unresolved or any(
        item.verdict == "insufficient_evidence" for item in observations
    ):
        status, summary = (
            "review",
            "A reviewer must reconcile a transcribed statement with the dossier.",
        )
    else:
        status, summary = (
            "ok",
            "The transcribed component condition agrees with the cited dossier statement.",
        )
    return {
        "stage": "audio",
        "mode": "local_failed" if failed else "live_local",
        "status": status,
        "summary": summary,
        "citations": cited,
        "details": {
            "audio_ids": audio_ids,
            "comparisons": [item.model_dump() for item in observations],
        },
    }


def analyze_audio(
    store: dict, folder: Path, audio_paths: list[Path], *, model: Path | None = None
) -> dict | None:
    if not audio_paths:
        return None
    rows = [_audio_row(folder.resolve(), path, model) for path in audio_paths]
    if len({r["source_ref"] for r in rows}) != len(rows):
        raise ClaimError("invalid_input", "A recording was listed more than once.")
    store["evidences"].extend(rows)
    return _assess(store)


def validate_audio(result: dict, store: dict) -> None:
    """Recompute from the frozen source rows; no file or recognizer access."""
    try:
        expected = _assess(store)
    except (ValidationError, KeyError, TypeError) as exc:
        raise ClaimError("invalid_input", "Invalid stored audio evidence.") from exc
    if result != expected:
        raise ClaimError(
            "citation_invalid",
            "The audio finding differs from the stored, cited statements.",
        )
