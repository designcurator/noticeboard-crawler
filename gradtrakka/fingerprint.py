"""Stable fingerprints used to de-duplicate the same opening across runs and sources."""
from __future__ import annotations

import hashlib
import re

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\s]")


def normalise(text: str | None) -> str:
    if not text:
        return ""
    text = _PUNCT.sub(" ", text.lower())
    return _WS.sub(" ", text).strip()


def fingerprint(organisation: str, title: str, location: str | None = None,
                intake: str | None = None) -> str:
    key = "|".join(normalise(p) for p in (organisation, title, location, intake))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()
