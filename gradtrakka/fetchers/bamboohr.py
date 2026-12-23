"""BambooHR careers list (no key).

GET https://{board}.bamboohr.com/careers/list
"""
from __future__ import annotations

from ..models import Opportunity, Source
from .common import in_scope


def api_url(source: Source) -> str:
    return f"https://{source.board}.bamboohr.com/careers/list"


def parse(payload: dict, source: Source) -> list[Opportunity]:
    out = []
    for j in payload.get("result") or []:
        loc = j.get("atsLocation") or j.get("location") or {}
        place = ", ".join(x for x in (loc.get("city"), loc.get("state"), loc.get("country")) if x) or None
        if not in_scope(source, place):
            continue
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=j["jobOpeningName"].strip(),
            organisation=source.organisation or source.name,
            url=f"https://{source.board}.bamboohr.com/careers/{j['id']}",
            external_id=str(j["id"]), location=place, country=source.country,
            team=j.get("departmentLabel"), workplace="remote" if j.get("isRemote") else None,
            employment_type_raw=j.get("employmentStatusLabel"),
        ))
    return out
