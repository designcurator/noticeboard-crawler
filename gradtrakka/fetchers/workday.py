"""Workday career sites (many multinationals hiring in Nigeria use these).

The public careers page calls a JSON endpoint; we call the same one:
    POST https://{tenant}.wd{N}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
    body {"appliedFacets": {...}, "limit": 20, "offset": 0, "searchText": ""}

Config: url = the careers page, e.g. https://bakerhughes.wd5.myworkdayjobs.com/BakerHughes
        locations = [Nigeria]  (matched against the site's own location facets, so
        "2 Locations" jobs that include Lagos still come through)
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from ..models import Opportunity, Source
from .common import FetchError, http_error, in_scope, scope_words

PAGE = 20          # Workday's maximum page size
MAX_JOBS = 200     # a filtered country list is rarely longer; stops runaway paging
COUNTRY_FACETS = ("locationCountry", "Location_Country", "locationMainGroup")
_LOCALE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")


def parts(source: Source) -> tuple[str, str, str]:
    u = urlsplit(source.url)
    segs = [s for s in u.path.split("/") if s and not _LOCALE.match(s)]
    if not segs:
        raise FetchError("workday url needs the site name, e.g. https://x.wd5.myworkdayjobs.com/External")
    return u.netloc, u.netloc.split(".")[0], segs[0]


def api_url(source: Source) -> str:
    host, tenant, site = parts(source)
    return f"https://{host}/wday/cxs/{tenant}/{site}/jobs"


def _facet_ids(facets: list, words: tuple[str, ...]) -> dict[str, list[str]]:
    """Find location facet values whose label names one of the words, at any depth."""
    found: dict[str, list[str]] = {}

    def walk(nodes, param=None):
        for node in nodes or []:
            p = node.get("facetParameter") or param
            if "id" in node and "descriptor" in node and p and "loc" in p.lower():
                if any(w in node["descriptor"].lower() for w in words):
                    found.setdefault(p, []).append(node["id"])
            walk(node.get("values"), p)

    walk(facets)
    # Prefer a country facet over a list of city facets when both exist.
    for name in COUNTRY_FACETS:
        if name in found:
            return {name: found[name]}
    return found


def posted(text: str | None, today: datetime | None = None) -> str | None:
    """'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago' -> ISO date."""
    if not text:
        return None
    today = today or datetime.now(timezone.utc)
    t = text.lower()
    if "today" in t:
        days = 0
    elif "yesterday" in t:
        days = 1
    else:
        m = re.search(r"(\d+)\+?\s*days?", t)
        if not m or "+" in t:
            return None   # "30+ Days Ago" is too vague to be useful
        days = int(m.group(1))
    return (today - timedelta(days=days)).date().isoformat()


def fetch_items(source: Source, client: httpx.Client) -> list[Opportunity]:
    host, _, site = parts(source)
    url = api_url(source)
    words = scope_words(source)

    def page(offset: int, facets: dict) -> dict:
        resp = client.post(url, json={"appliedFacets": facets, "limit": PAGE,
                                      "offset": offset, "searchText": ""},
                           headers={"Accept": "application/json"})
        if resp.status_code != 200:
            raise FetchError(http_error(resp))
        return resp.json()

    first = page(0, {})
    facets: dict = {}
    if words:
        facets = _facet_ids(first.get("facets") or [], words)
        if not facets:
            return []   # the company has no openings in these places right now
        first = page(0, facets)

    jobs = list(first.get("jobPostings") or [])
    total = int(first.get("total") or len(jobs))
    while len(jobs) < min(total, MAX_JOBS):
        more = page(len(jobs), facets).get("jobPostings") or []
        if not more:
            break
        jobs.extend(more)

    out = []
    for j in jobs:
        path = j.get("externalPath")
        if not path or not j.get("title"):
            continue
        loc = j.get("locationsText")
        # With a facet applied every job is in scope; "2 Locations" can't be checked locally.
        if not facets and not in_scope(source, loc):
            continue
        bullets = j.get("bulletFields") or []
        if facets and (not loc or re.match(r"^\d+ Locations$", loc)):
            loc = ", ".join(source.locations)   # several places, at least one of them ours
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=j["title"].strip(),
            organisation=source.organisation or source.name,
            url=f"https://{host}/en-US/{site}{path}",
            external_id=bullets[0] if bullets else path,
            location=loc,
            country=source.country, posted_at=posted(j.get("postedOn")),
        ))
    return out
