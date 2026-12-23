"""Ashby public job board API (no key).

GET https://api.ashbyhq.com/posting-api/job-board/{board}
"""
from __future__ import annotations

from ..models import Opportunity, Source
from .common import in_scope, iso


def api_url(source: Source) -> str:
    return f"https://api.ashbyhq.com/posting-api/job-board/{source.board}"


def parse(payload: dict, source: Source) -> list[Opportunity]:
    out = []
    for j in payload.get("jobs") or []:
        extra = [s.get("location") for s in j.get("secondaryLocations") or []]
        place = "; ".join(x for x in [j.get("location"), *extra] if x) or None
        if not in_scope(source, place):
            continue
        plain = (j.get("descriptionPlain") or "").strip()
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=j["title"].strip(),
            organisation=source.organisation or source.name, url=j["jobUrl"],
            external_id=str(j["id"]), location=place, country=source.country,
            excerpt=plain[:500] or None, description=plain or None,
            workplace=(j.get("workplaceType") or "").lower() or None,
            posted_at=iso(j.get("publishedAt")),
            employment_type_raw=j.get("employmentType"), apply_url=j.get("applyUrl"),
        ))
    return out
