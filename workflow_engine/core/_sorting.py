"""Internal ordering helpers shared by the read-model projections (metrics, To-Do)."""

from __future__ import annotations

import re
from typing import Final

__all__ = ["natural_key"]

_CHUNKS: Final = re.compile(r"(\d+)")


def natural_key(key: str | None) -> tuple[int, tuple[tuple[int, int | str], ...]]:
    """Sort key for repeat ``instance_key`` values.

    ``None`` (a non-repeated task) sorts first; digit runs compare numerically, so
    ``floor_2`` < ``floor_10`` (a plain string sort would put ``floor_10`` first).
    """
    if key is None:
        return (0, ())
    parts = tuple(
        (0, int(chunk)) if chunk.isdigit() else (1, chunk) for chunk in _CHUNKS.split(key) if chunk
    )
    return (1, parts)
