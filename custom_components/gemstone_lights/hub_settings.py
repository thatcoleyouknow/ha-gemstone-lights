"""Read values from a controller's hub settings for the diagnostic entities."""

from __future__ import annotations

from typing import Any


def as_text(value: Any) -> str | None:
    """Return a non-empty string, or None for anything else."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def as_bool(value: Any) -> bool | None:
    """Return a boolean the controller may have sent as text.

    Hub2 firmware 1.1.5 reports ``dstActive`` as the string ``"true"``, and
    ``bool("false")`` is True, so text has to be compared explicitly. Anything
    unrecognised is None, which Home Assistant shows as unknown.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().casefold()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
    return None


def nested(settings: dict[str, Any], *keys: str) -> Any:
    """Return a value from nested dictionaries, or None if any level is missing."""
    value: Any = settings
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value
