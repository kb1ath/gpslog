"""ISO-8601 UTC helpers. Layer 0."""

from __future__ import annotations

from datetime import UTC, datetime


def now_iso() -> str:
    """Current UTC time as ISO-8601 with trailing `Z`."""
    return format_iso(datetime.now(tz=UTC))


def format_iso(dt: datetime) -> str:
    """Format *dt* as ISO-8601 UTC with `Z` suffix.

    Accepts naive datetimes (assumed UTC) and timezone-aware
    ones (converted to UTC).
    """
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    # Use milliseconds precision to keep rows compact.
    stamp = aware.strftime("%Y-%m-%dT%H:%M:%S")
    millis = f"{aware.microsecond // 1000:03d}"
    return f"{stamp}.{millis}Z"


def parse_iso(value: str) -> datetime:
    """Parse an ISO-8601 string to an aware UTC datetime.

    Accepts trailing ``Z`` as UTC (which ``datetime.fromisoformat``
    handles natively from 3.11 onward) and offsets like ``+07:00``.
    Raises ``ValueError`` on anything it can't parse.
    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
