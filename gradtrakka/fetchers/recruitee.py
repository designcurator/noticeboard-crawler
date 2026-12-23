"""Recruitee public offers API (no key).

GET https://{board}.recruitee.com/api/offers/
"""
from __future__ import annotations

import html as htmllib

from ..htmltext import visible_text
from ..models import Opportunity, Source
from ..normalise import salary
from .common import in_scope, iso


def api_url(source: Source) -> str:
    return f"https://{source.board}.recruitee.com/api/offers/"


def parse(payload: dict, source: Source) -> list[Opportunity]:
    out = []
    for j in payload.get("offers") or []:
        place = j.get("location") or ", ".join(x for x in (j.get("city"), j.get("country")) if x) or None
        if not in_scope(source, place):
            continue
        text = visible_text(htmllib.unescape(j["description"])) if j.get("description") else None
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=j["title"].strip(),
            organisation=source.organisation or source.name, url=j["careers_url"],
            external_id=str(j["id"]), location=place, country=source.country,
            excerpt=(text or "")[:500] or None, description=text,
            workplace="remote" if j.get("remote") else None, posted_at=iso(j.get("published_at")),
            employment_type_raw=j.get("employment_type_code"),
            **salary(*(((j.get("salary") or {}).get(k)) for k in ("min", "max", "currency", "period"))),
        ))
    return out
