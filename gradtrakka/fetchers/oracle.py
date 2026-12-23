"""Oracle Recruiting Cloud (Oracle Fusion HCM) career sites, used by Ecobank, Heirs
Energies and other large employers. The public careers page calls this JSON endpoint;
we call the same one, read-only and without signing in:

    GET https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions
        ?onlyData=true&expand=requisitionList
        &finder=findReqs;siteNumber={site},limit=25,offset=0,sortBy=POSTING_DATES_DESC

Config: url = the careers page, e.g.
    https://fa-emqf-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1004
        locations = [Nigeria] for groups that hire in several countries
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

import httpx

from ..models import Opportunity, Source
from .common import FetchError, http_error, in_scope, iso

PAGE = 25
MAX_JOBS = 250
COUNTRY_NAMES = {"NG": "Nigeria", "GH": "Ghana", "KE": "Kenya", "ZA": "South Africa",
                 "GB": "United Kingdom", "US": "United States"}


def parts(source: Source) -> tuple[str, str]:
    u = urlsplit(source.url)
    m = re.search(r"/sites/([A-Za-z0-9_]+)", u.path)
    if not m:
        raise FetchError("oracle url needs the site, e.g. https://x.fa.ocs.oraclecloud.com/"
                         "hcmUI/CandidateExperience/en/sites/CX_1")
    return u.netloc, m.group(1)


def api_url(source: Source, offset: int = 0) -> str:
    host, site = parts(source)
    return (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
            f"?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber={site},"
            f"limit={PAGE},offset={offset},sortBy=POSTING_DATES_DESC")


def parse_page(payload: dict, source: Source) -> tuple[list[Opportunity], int, int]:
    """(openings in scope, jobs on this page, total jobs on the site)."""
    host, site = parts(source)
    items = payload.get("items") or [{}]
    head = items[0]
    reqs = head.get("requisitionList") or []
    out = []
    for r in reqs:
        code = r.get("PrimaryLocationCountry")
        place = r.get("PrimaryLocation") or None
        country_name = COUNTRY_NAMES.get(code or "", code)
        if not in_scope(source, place, country_name):
            continue
        workplace = (r.get("WorkplaceType") or "").lower() or None
        desc = (r.get("ShortDescriptionStr") or "").strip() or None
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=(r.get("Title") or "").strip(),
            organisation=source.organisation or source.name,
            url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{r['Id']}",
            external_id=str(r["Id"]), location=place,
            country=code if code and len(code) == 2 else source.country,
            workplace="remote" if workplace and "remote" in workplace else workplace,
            posted_at=iso(r.get("PostedDate")), deadline=(r.get("PostingEndDate") or "")[:10] or None,
            employment_type_raw=r.get("ContractType") or r.get("JobType") or r.get("WorkerType"),
            description=desc, excerpt=desc[:500] if desc else None,
        ))
    return out, len(reqs), int(head.get("TotalJobsCount") or len(reqs))


def fetch_items(source: Source, client: httpx.Client) -> list[Opportunity]:
    out, offset = [], 0
    while offset < MAX_JOBS:
        resp = client.get(api_url(source, offset), headers={"Accept": "application/json"})
        if resp.status_code != 200:
            raise FetchError(http_error(resp))
        try:
            payload = resp.json()
        except ValueError as exc:
            raise FetchError(f"parse failed: {exc}") from exc
        found, on_page, total = parse_page(payload, source)
        out += found
        offset += on_page
        if not on_page or offset >= total:
            break
    return out
