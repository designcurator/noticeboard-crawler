"""Workable public jobs widget (no key). Many Nigerian firms hire through Workable.

GET https://apply.workable.com/api/v1/widget/accounts/{board}
"""
from __future__ import annotations

from ..models import Opportunity, Source
from .common import in_scope, iso


def api_url(source: Source) -> str:
    return f"https://apply.workable.com/api/v1/widget/accounts/{source.board}"


def parse(payload: dict, source: Source) -> list[Opportunity]:
    out = []
    for j in payload.get("jobs") or []:
        locs = j.get("locations") or [{"city": j.get("city"), "region": j.get("state"),
                                       "country": j.get("country")}]
        places = ["; ".join(", ".join(x for x in (l.get("city"), l.get("region"), l.get("country")) if x)
                            for l in locs)]
        place = places[0] or None
        if not in_scope(source, place):
            continue
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=j["title"].strip(),
            organisation=source.organisation or source.name,
            url=j.get("url") or j.get("shortlink") or f"https://apply.workable.com/{source.board}/j/{j['shortcode']}/",
            external_id=str(j.get("shortcode") or j.get("url")), location=place,
            country=source.country, workplace="remote" if j.get("telecommuting") else None,
            posted_at=iso(j.get("published_on") or j.get("created_at")),
            employment_type_raw=j.get("employment_type"), apply_url=j.get("application_url"),
        ))
    return out
