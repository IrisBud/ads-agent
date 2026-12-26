"""Small, safe file helpers. Secrets are written with owner-only permissions."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from ads_agent.errors import AdsAgentError

M = TypeVar("M", bound=BaseModel)


def read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def load_json(path: Path, model: type[M]) -> M:
    try:
        return model.model_validate(read_json(path))
    except ValueError as exc:  # not JSON, or JSON that doesn't fit (values stay out of the text)
        raise AdsAgentError(
            f"{path} can't be read. If you edited it by hand, undo that edit. "
            "Otherwise rename the file and start again; nothing in your ads is affected."
        ) from exc


def write_json(path: Path, data: Any, *, private: bool = False) -> None:
    """Write JSON atomically. With private=True the file is 0600 and its folder 0700."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if private:
        os.chmod(path.parent, 0o700)
    payload = data.model_dump(mode="json") if isinstance(data, BaseModel) else data
    tmp = path.with_suffix(path.suffix + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(tmp, flags, 0o600 if private else 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False, sort_keys=False)
        f.write("\n")
    os.replace(tmp, path)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
