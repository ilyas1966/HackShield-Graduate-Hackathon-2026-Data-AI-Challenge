"""Shared specialist execution boundary for the CLI and local application service."""

from pathlib import Path

from .audio_agent import analyze_audio
from .contract_rag import analyze_contract
from .model_config import LocalModels
from .vision_agent import analyze_vision


def enrich_store(
    store: dict,
    folder: Path,
    audio_paths: list[Path],
    *,
    models: LocalModels | None = None,
) -> None:
    models = models or LocalModels.from_env()
    declared_audio = [
        Path(item["source_ref"])
        for item in store["attachment_manifest"]
        if item["role"] == "audio_statement"
    ]
    # A CLI flag may name a recording that is also in the submission manifest.
    recordings = list(
        dict.fromkeys(
            (folder / path).resolve() for path in [*declared_audio, *audio_paths]
        )
    )
    results = [
        analyze_contract(store, folder, model_path=models.contract),
        analyze_audio(store, folder, recordings, model=models.speech),
        analyze_vision(
            store, folder, local_model=models.vision, local_projector=models.projector
        ),
    ]
    store["specialist_version"] = 1
    store["specialist_findings"] = [
        finding for finding in results if finding is not None
    ]
