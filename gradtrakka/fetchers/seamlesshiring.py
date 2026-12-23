"""SeamlessHiring careers pages ({board}.seamlesshiring.com), the hiring software many
Nigerian employers run their own openings on (Wema Bank, 9PSB, Oilserv, TGI, ARM).

The public careers page loads its list from this endpoint; we call the same one, read-only
and without signing in (robots.txt, Dec 2026: nothing disallowed):

    GET https://{board}.seamlesshiring.com/v2/jobs/job-list?page=1     (20 a page)

Each record also carries the names and emails of the employer's recruiters. Only the job
fields below are read; nothing about those people is kept.
"""
from __future__ import annotations

import re
import time
from datetime import date

import httpx

from ..htmltext import visible_text
from ..models import Opportunity, Source
from .common import FetchError, http_error, in_scope, iso

MAX_PAGES = 10
PAUSE = 0.5   # seconds between pages
# Employers try the software out on their live page ("AI RANKING PROBE TEST", "MAIL RELAY
# TEST - CREDIT OFFICER"). "Test Engineer" and "Engineer in Test" are real jobs.
TRIAL_POST = re.compile(r"(?<!\bin )\btest\b\s*(?:$|[-–:(])", re.I)
TEXT_FIELDS = ("summary", "details", "experience", "qualification")


def api_url(source: Source, page: int = 1) -> str:
    if not source.board:
        raise FetchError("seamlesshiring needs a board, the name before .seamlesshiring.com")
    base = f"https://{source.board}.seamlesshiring.com/v2/jobs/job-list"
    return base if page == 1 else f"{base}?page={page}"


def _day(value) -> str | None:
    """'2026-12-31 00:00:00' -> '2026-12-31'; anything that isn't a date -> None."""
    try:
        return date.fromisoformat(str(value or "")[:10]).isoformat()
    except ValueError:
        return None


def parse(payload: dict, source: Source, today: date | None = None) -> list[Opportunity]:
    today_iso = (today or date.today()).isoformat()
    out = []
    for j in payload["data"]["jobs"]["data"]:
        title = " ".join((j.get("title") or "").split())
        deadline = _day(j.get("expiry_date")) or _day(j.get("closing_date"))
        if not title or (j.get("status") or "ACTIVE").upper() != "ACTIVE":
            continue
        if TRIAL_POST.search(title):
            continue
        if j.get("is_private") or j.get("is_for") == "internal":
            continue   # for the employer's own staff
        if deadline and deadline < today_iso:
            continue
        place = j.get("location") or (j.get("location_details") or {}).get("name") or None
        if not in_scope(source, place):
            continue
        text = "\n".join(visible_text(j[f]) for f in TEXT_FIELDS if j.get(f)).strip() or None
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=title,
            organisation=source.organisation or source.name,
            url=f"https://{source.board}.seamlesshiring.com/job/view/{j['id']}",
            external_id=str(j["id"]), location=place, country=source.country,
            workplace=(j.get("work_style") or "").lower() or None,
            employment_type_raw=j.get("job_type"), posted_at=iso(j.get("post_date")),
            deadline=deadline, description=text, excerpt=text[:500] if text else None,
        ))
    return out


def fetch_items(source: Source, client: httpx.Client) -> list[Opportunity]:
    out = []
    for page in range(1, MAX_PAGES + 1):
        if page > 1:
            time.sleep(PAUSE)
        resp = client.get(api_url(source, page), headers={"Accept": "application/json"})
        if resp.status_code != 200:
            raise FetchError(http_error(resp))
        payload = resp.json()
        out += parse(payload, source)
        if page >= int(payload["data"]["jobs"].get("last_page") or 1):
            break
    return out
