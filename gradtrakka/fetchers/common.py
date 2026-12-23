"""Small helpers shared by the ATS parsers."""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

from ..models import Source

# Words that place a job in Nigeria. A source's `locations` list replaces this when set.
NIGERIA = ("nigeria", "lagos", "abuja", "port harcourt", "ibadan", "kano", "enugu", "warri",
           "benin city", "kaduna", "onne", "bonny", "eket", "ikeja", "lekki", "victoria island")


class FetchError(Exception):
    """A source answered, but not with something we can use."""


def scope_words(source: Source) -> tuple[str, ...]:
    """The place words for a source's filter; "Nigeria" also means its main cities."""
    words = tuple(w.lower() for w in source.locations)
    return tuple(dict.fromkeys(NIGERIA + words)) if "nigeria" in words else words


def in_scope(source: Source, *places: str | None) -> bool:
    """True when the source has no location filter, or one of the places matches it."""
    if not source.locations:
        return True
    text = " ".join(p for p in places if p).lower()
    return any(w in text for w in scope_words(source))


def iso_from_ms(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def iso(value) -> str | None:
    """Accept an ISO date or datetime string; return it normalised, or None."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def http_error(resp: httpx.Response) -> str:
    """'HTTP 429' plus a hint of why, when the server says (Retry-After, a short body)."""
    msg = f"HTTP {resp.status_code}"
    if resp.headers.get("Retry-After"):
        msg += f", retry after {resp.headers['Retry-After']}s"
    body = " ".join(resp.text.split())[:80] if resp.status_code in (403, 422, 429) else ""
    return f"{msg}: {body}" if body else msg
