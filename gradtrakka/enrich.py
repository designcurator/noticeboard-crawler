"""Read each new opening's own page once for its JobPosting data (title, post date,
closing date, contract type, pay, description). Only for sources marked `enrich: true`,
only for openings not seen before, and capped per run. robots.txt is respected.
"""
from __future__ import annotations

import logging
import time

import httpx

from . import normalise as nm
from .jsonld import fields, job_postings
from .models import Opportunity
from .robots import RobotsCache

log = logging.getLogger("gradtrakka")

ENRICH_PER_RUN = 25


def apply(o: Opportunity, f: dict) -> None:
    """Fill what the listing did not give. The listing's own values win, except a title
    guessed from a URL, which the page's real title replaces."""
    if f.get("title") and o.title_provisional:
        o.title = f["title"]
    for key in ("location", "posted_at", "deadline", "employment_type_raw", "apply_url",
                "salary_min", "salary_max", "salary_currency", "salary_period", "workplace"):
        if f.get(key) is not None and getattr(o, key) is None:
            setattr(o, key, f[key])
    if f.get("description") and not o.description:
        o.description = f["description"]
        o.excerpt = o.excerpt or f["description"][:500]


def enrich(items: list[Opportunity], client: httpx.Client, robots: RobotsCache,
           limit: int = ENRICH_PER_RUN, delay: float = 0.5) -> int:
    done = 0
    for i, o in enumerate(items[:limit]):
        if i and delay:
            time.sleep(delay)
        if not robots.allowed(o.url):
            continue
        try:
            resp = client.get(o.url)
        except httpx.HTTPError as exc:
            log.info("enrich %s: %s", o.url, exc)
            continue
        if resp.status_code != 200:
            continue
        jobs = job_postings(resp.text)
        if not jobs:
            continue
        apply(o, fields(jobs[0]))
        done += 1
    return done
