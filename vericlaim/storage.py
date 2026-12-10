"""JSON snapshot persistence shared by the CLI and web service."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def save_store(path: Path, store: dict | list) -> None:
    """Replace the destination only once the complete JSON has been written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as tmp:
            temporary_path = Path(tmp.name)
            json.dump(store, tmp, ensure_ascii=False, indent=2, allow_nan=False)
            tmp.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
