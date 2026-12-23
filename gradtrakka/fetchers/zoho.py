"""Zoho Recruit career sites (GTCO, Polaris Bank, Babban Gona and many other Nigerian
employers). The careers page carries its open jobs as JSON in a hidden field:

    GET https://{account}.zohorecruit.com/jobs/Careers
        <input type="hidden" value="[{...job...}, ...]" id="jobs">

robots.txt allows /jobs/*. Config: url = the careers page, kind = zoho.
"""
from __future__ import annotations

import html
import json
import re
from urllib.parse import urlsplit

from ..models import Opportunity, Source
from .common import FetchError, in_scope, iso

RESPONSE = "text"
# Zoho's Target_Date is the recruiter's internal hiring target, not a closing date for
# applicants, so it is never used as a deadline.
_JOBS = re.compile(r'<input[^>]*?value="(\[[^"]*\])"[^>]*?id="jobs"|<input[^>]*?id="jobs"[^>]*?value="(\[[^"]*\])"')


def api_url(source: Source) -> str:
    return source.url


def _slug(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")


def parse(body: str, source: Source) -> list[Opportunity]:
    m = _JOBS.search(body if isinstance(body, str) else body.decode("utf-8", "replace"))
    if not m:
        raise FetchError("parse failed: no job list on the Zoho careers page")
    try:
        jobs = json.loads(html.unescape(m.group(1) or m.group(2)))
    except ValueError as exc:
        raise FetchError(f"parse failed: {exc}") from exc
    base = "https://" + urlsplit(source.url).netloc
    out = []
    for j in jobs:
        if j.get("Publish") is False:
            continue
        title = (j.get("Posting_Title") or j.get("Job_Opening_Name") or "").strip()
        if not title or not j.get("id"):
            continue
        place = ", ".join(str(x) for x in (j.get("City"), j.get("State"), j.get("Country")) if x) or None
        if not in_scope(source, place):
            continue
        remote = j.get("Remote_Job")
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=title,
            organisation=source.organisation or source.name,
            url=f"{base}/jobs/Careers/{j['id']}/{_slug(title)}?source=CareerSite",
            external_id=str(j["id"]), location=place, country=source.country,
            workplace="remote" if remote is True or str(remote).lower() == "true" else None,
            posted_at=iso(j.get("Date_Opened")),
            employment_type_raw=j.get("Job_Type"),
        ))
    return out
