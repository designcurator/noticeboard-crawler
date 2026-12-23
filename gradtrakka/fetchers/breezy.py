"""Breezy HR public JSON feed (no key).

GET https://{board}.breezy.hr/json
"""
from __future__ import annotations

from ..models import Opportunity, Source
from .common import in_scope, iso


def api_url(source: Source) -> str:
    return f"https://{source.board}.breezy.hr/json"


def parse(payload: list, source: Source) -> list[Opportunity]:
    out = []
    for j in payload or []:
        loc = j.get("location") or {}
        country = (loc.get("country") or {}).get("name") if isinstance(loc.get("country"), dict) else loc.get("country")
        place = loc.get("name") or ", ".join(x for x in (loc.get("city"), country) if x) or None
        if not in_scope(source, place):
            continue
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=j["name"].strip(),
            organisation=source.organisation or source.name, url=j["url"],
            external_id=str(j.get("id") or j["url"]), location=place, country=source.country,
            workplace="remote" if loc.get("is_remote") else None,
            posted_at=iso(j.get("published_date")),
            employment_type_raw=(j.get("type") or {}).get("name") if isinstance(j.get("type"), dict) else j.get("type"),
        ))
    return out
