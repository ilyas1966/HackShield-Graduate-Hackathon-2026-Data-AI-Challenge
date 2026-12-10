"""Operator-selected local model files. Paths never come from a claim upload."""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LocalModels:
    contract: Path | None = None
    vision: Path | None = None
    projector: Path | None = None
    speech: Path | None = None

    @classmethod
    def from_env(cls):
        def path(name):
            value = os.getenv(name)
            return Path(value).expanduser() if value else None

        return cls(
            path("VERICLAIM_CONTRACT_GGUF"),
            path("VERICLAIM_VISION_MODEL"),
            path("VERICLAIM_VISION_PROJECTOR"),
            path("VERICLAIM_SPEECH_MODEL"),
        )


def model_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def model_identity(path: Path) -> str:
    return f"{path.name}:sha256:{model_sha256(path)}"
