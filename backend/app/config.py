import os
from dataclasses import dataclass, field
from pathlib import Path

from vericlaim.model_config import LocalModels

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    storage: Path
    origins: tuple[str, ...]
    max_file: int = 16 * 1024 * 1024
    max_request: int = 40 * 1024 * 1024
    max_files: int = 16
    models: LocalModels = field(default_factory=LocalModels)

    @classmethod
    def load(cls):
        origins = os.getenv(
            "VERICLAIM_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        )
        return cls(
            Path(os.getenv("VERICLAIM_STORAGE", ROOT / ".vericlaim-data")).resolve(),
            tuple(value.strip() for value in origins.split(",") if value.strip()),
            models=LocalModels.from_env(),
        )
