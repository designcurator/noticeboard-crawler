"""Workable's public job search (jobs.workable.com), filtered to Nigeria.

Thousands of Nigerian employers, in every sector, post their openings on Workable: banks,
agencies, law firms, oil service companies, hospitals, NGOs. Most of them have no careers
page we could find, so instead of guessing each company's Workable account we read the
search that jobs.workable.com itself shows for each Nigerian city:

    GET https://jobs.workable.com/api/v1/jobs?location=Lagos[&pageToken=...]
        -> {"totalSize": 230, "nextPageToken": "...", "jobs": [{id, title, url, company,
            location: {city, subregion, countryName}, created, description, ...}]}

Every item is the employer's own posting, linked to its own Workable page, so nothing is
copied from a reposting site. robots.txt allows /api/ (it disallows only /search with a
query string). One source lists many employers, so each item carries its own company.

The API answers about ten quick requests, then throttles (HTTP 429) for several minutes,
and waiting it out doesn't help (tried Dec 2026: 6.5 s apart and a 65 s wait still got
429). One run therefore reads ~100 of the ~280 Nigerian jobs. So each run carries on where
the last one stopped: the place and page token it reached are kept in the source's etag
column (see CURSOR below), and the next run starts there. Three or so runs cover every job.

Config: url = https://jobs.workable.com/api/v1/jobs
        locations = the places to search (default: the main Nigerian cities)
Companies that already have their own Workable source in sources.yaml are skipped here,
so their openings keep that source's sector and organisation.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode

import httpx
import yaml

from ..htmltext import visible_text
from ..models import Opportunity, Source
from .common import FetchError, http_error, iso

log = logging.getLogger(__name__)
API = "https://jobs.workable.com/api/v1/jobs"
# Each search covers the area around the place: Lagos also covers Ikeja and Lekki. Kano,
# Benin City and Enugu add jobs the others don't (Dec 2026: Lagos 186, Kano 27, Abuja 20).
PLACES = ("Lagos", "Abuja", "Port Harcourt", "Ibadan", "Kano", "Benin City", "Enugu", "Nigeria")
MAX_PAGES = 30          # per place; a page is ~10 jobs, ordered by the API's score
START = "start"         # cursor meaning "begin at the first place" (an empty etag isn't saved)
PAUSE = 2.0             # seconds between pages: the API throttles faster callers (HTTP 429)
BACKOFF = 20.0          # seconds to wait once after a 429 before trying that page again
COUNTRY = "nigeria"
SOURCES_FILE = Path(__file__).resolve().parents[2] / "sources.yaml"
_SUFFIX = re.compile(r"\b(plc|ltd|limited|llc|inc|group|holdings?|nigeria|ng|company|co|the)\b")


def norm_company(name: str | None) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", (name or "").lower())
    return " ".join(_SUFFIX.sub(" ", text).split())


@lru_cache(maxsize=1)
def own_boards(path: Path = SOURCES_FILE) -> frozenset[str]:
    """Normalised names of companies that have their own Workable source."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError:
        return frozenset()
    names = set()
    for cfg in (data.get("sources") or {}).values():
        if cfg.get("kind") != "workable" or cfg.get("active", True) is False:
            continue
        for key in ("name", "organisation", "org_name", "board"):
            n = norm_company(cfg.get(key))
            if n:
                names.add(n)
    return frozenset(names)


def api_url(source: Source) -> str:
    return source.url


def _place(loc: dict | None) -> tuple[str | None, str]:
    loc = loc or {}
    country = (loc.get("countryName") or "").strip()
    place = ", ".join(x for x in (loc.get("city"), loc.get("subregion"), country) if x) or None
    return place, country.lower()


def items(jobs: list[dict], source: Source, skip: frozenset[str] = frozenset()) -> list[Opportunity]:
    out, seen = [], set()
    for j in jobs:
        jid, title, url = j.get("id"), (j.get("title") or "").strip(), j.get("url")
        if not jid or not title or not url or jid in seen:
            continue
        place, country = _place(j.get("location"))
        remote = (j.get("workplace") or "").lower() == "remote" or any(
            "telecommute" in str(x).lower() for x in j.get("locations") or [])
        if country != COUNTRY:
            continue
        company = j.get("company") or {}
        name = (company.get("title") or "").strip()
        if not name or norm_company(name) in skip:
            continue
        seen.add(jid)
        parts = [j.get("description"), j.get("requirementsSection"), j.get("benefitsSection")]
        text = visible_text(" ".join(p for p in parts if p), url).strip() or None
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=title, organisation=name,
            url=url, external_id=str(jid), location=place, country="NG",
            excerpt=text[:500] if text else None, description=text,
            workplace="remote" if remote else ((j.get("workplace") or "").lower() or None),
            posted_at=iso(j.get("created")), employment_type_raw=j.get("employmentType"),
        ))
    return out


def _get(client: httpx.Client, url: str) -> httpx.Response:
    resp = client.get(url, headers={"Accept": "application/json"})
    if resp.status_code == 429:   # throttled: wait once, as long as it asks (at least BACKOFF)
        try:
            wait = max(float(resp.headers.get("Retry-After") or 0), BACKOFF)
        except ValueError:
            wait = BACKOFF
        time.sleep(min(wait, 120))
        resp = client.get(url, headers={"Accept": "application/json"})
    return resp


# The run stores FetchResult.etag on the source and hands it back next time; for this
# fetcher it is the resume cursor, not an HTTP ETag.
CURSOR = True


class Read(list):
    """Items from one run's read. `cursor` says where the next run starts."""
    partial = False
    cursor: str | None = None


class Partial(Read):
    """Items from a search that stopped early."""
    partial = True


def read_cursor(cursor: str | None, places: tuple[str, ...]) -> tuple[int, str | None]:
    """(index of the place to start at, page token within it) from a saved cursor."""
    if not cursor or cursor == START:
        return 0, None
    try:
        data = json.loads(cursor)
        return places.index(data["place"]), data.get("token")
    except (ValueError, KeyError, TypeError):
        return 0, None


def make_cursor(place: str, token: str | None) -> str:
    return json.dumps({"place": place, "token": token}, separators=(",", ":"))


def fetch_items(source: Source, client: httpx.Client, cursor: str | None = None) -> list[Opportunity]:
    """Read the search from the saved cursor until it ends or the API throttles us.
    A read that stops early is Partial (nothing is closed as removed) and carries the
    cursor for the next run; a read that reaches the last place sets it back to START."""
    base = api_url(source)
    places = source.locations or PLACES
    first, token = read_cursor(cursor, places)
    jobs: list[dict] = []

    def stop(place: str, at: str | None) -> Partial:
        out = Partial(items(jobs, source, own_boards()))
        out.cursor = make_cursor(place, at)
        log.info("workable search: throttled at %s after %d jobs; next run starts there",
                 place, len(jobs))
        return out

    for place in places[first:]:
        for _ in range(MAX_PAGES):
            q = {"location": place} | ({"pageToken": token} if token else {})
            resp = _get(client, f"{base}?{urlencode(q)}")
            if resp.status_code == 429 and jobs:
                return stop(place, token)
            if resp.status_code != 200 and token:
                # An old page token may have expired: read this place again from its start.
                log.info("workable search: saved page token for %s refused (%s)", place, resp.status_code)
                token = None
                continue
            if resp.status_code != 200:
                raise FetchError(http_error(resp))
            data = resp.json()
            jobs.extend(data.get("jobs") or [])
            token = data.get("nextPageToken")
            time.sleep(PAUSE)
            if not token or not data.get("jobs"):
                break
        token = None
    # Began part-way through: the earlier places weren't read this time.
    out = (Partial if first else Read)(items(jobs, source, own_boards()))
    out.cursor = START
    return out
