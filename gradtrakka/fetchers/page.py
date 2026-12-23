"""A single-programme page (e.g. Chevening, Swedish Institute). The page itself is the
opportunity; when its visible text changes, the run records a `page_changed` event.

A source with a `closed_notice` lists nothing while the page shows those words, so the run
closes the opening, and reopens it once the notice is gone."""
from __future__ import annotations

import hashlib

from ..htmltext import visible_text
from ..models import Opportunity, Source

RESPONSE = "text"


def api_url(source: Source) -> str:
    return source.url


def _plain(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").split()).casefold()


def parse(text: str, source: Source) -> list[Opportunity]:
    body = visible_text(text, source.url)
    if source.closed_notice and _plain(source.closed_notice) in _plain(body):
        return []
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return [Opportunity(source_slug=source.slug, tracker=source.tracker,
                        title=source.name, organisation=source.organisation or source.name,
                        url=source.url, external_id=source.url, country=source.country,
                        deadline=source.deadline, excerpt=body[:500], content_hash=digest, page_text=body)]
