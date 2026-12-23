"""Greenhouse public job board API (no key needed).

GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true
Boards shown on job-boards.eu.greenhouse.io are served by the same API host
(there is no boards-api.eu.greenhouse.io; checked December 2026).
"""
from __future__ import annotations

import html as htmllib

from ..htmltext import visible_text
from ..models import Opportunity, Source
from .common import in_scope, iso


def api_url(source: Source) -> str:
    return f"https://boards-api.greenhouse.io/v1/boards/{source.board}/jobs?content=true"


def parse(payload: dict, source: Source) -> list[Opportunity]:
    out = []
    for job in payload["jobs"]:
        location = (job.get("location") or {}).get("name")
        if not in_scope(source, location):
            continue
        content = job.get("content")
        text = visible_text(htmllib.unescape(content)) if content else None
        out.append(Opportunity(
            source_slug=source.slug,
            tracker=source.tracker,
            title=job["title"].strip(),
            organisation=source.organisation or source.name,
            url=job["absolute_url"],
            external_id=str(job["id"]),
            location=location,
            country=source.country,
            excerpt=(text or "")[:500] or None,
            description=text,
            posted_at=iso(job.get("first_published") or job.get("updated_at")),
        ))
    return out
