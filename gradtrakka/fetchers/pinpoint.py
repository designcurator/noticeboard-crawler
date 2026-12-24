"""Pinpoint careers sites ({board}.pinpointhq.com), used by Sun King and others.

The public careers page has a JSON twin, read-only and without signing in:

    GET https://{board}.pinpointhq.com/postings.json

It gives no posting date, so none is stored.
"""
from __future__ import annotations

from ..htmltext import visible_text
from ..models import Opportunity, Source
from .common import FetchError, in_scope

TEXT_FIELDS = ("description", "key_responsibilities", "skills_knowledge_expertise")


def api_url(source: Source) -> str:
    if not source.board:
        raise FetchError("pinpoint needs a board, the name before .pinpointhq.com")
    return f"https://{source.board}.pinpointhq.com/postings.json"


def parse(payload: dict, source: Source) -> list[Opportunity]:
    out = []
    for j in payload["data"]:
        title = " ".join((j.get("title") or "").split())
        if not title or not j.get("url"):
            continue
        loc = j.get("location") or {}
        # "Lagos, Nigeria": the city is often blank and the country is the location's name.
        place = ", ".join(dict.fromkeys(x for x in (loc.get("city"), loc.get("province"), loc.get("name")) if x)) or None
        if not in_scope(source, place or title):
            continue
        text = "\n".join(visible_text(j[f]) for f in TEXT_FIELDS if j.get(f)).strip() or None
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=title,
            organisation=source.organisation or source.name, url=j["url"],
            external_id=str(j["id"]), location=place, country=source.country,
            workplace=(j.get("workplace_type") or "").lower() or None,
            employment_type_raw=j.get("employment_type_text"),
            deadline=(j.get("deadline_at") or "")[:10] or None,
            description=text, excerpt=text[:500] if text else None,
        ))
    return out
