"""A careers page that carries its openings as schema.org JobPosting JSON-LD.

The page's own structured data, read as data only. Each JobPosting is one opening.
"""
from __future__ import annotations

from ..jsonld import fields, job_postings
from ..models import Opportunity, Source
from .common import in_scope

RESPONSE = "text"


def api_url(source: Source) -> str:
    return source.url


def parse(text: str, source: Source) -> list[Opportunity]:
    out = []
    for job in job_postings(text):
        f = fields(job)
        if not f["title"] or not in_scope(source, f["location"]):
            continue
        url = f["apply_url"] or source.url
        ident = job.get("identifier")
        ident = ident.get("value") if isinstance(ident, dict) else ident
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=f["title"],
            organisation=source.organisation or source.name, url=url,
            external_id=str(ident) if ident else url,
            location=f["location"], country=source.country,
            excerpt=(f["description"] or "")[:500] or None, description=f["description"],
            workplace=f["workplace"], posted_at=f["posted_at"], deadline=f["deadline"],
            employment_type_raw=f["employment_type_raw"],
            **{k: f[k] for k in ("salary_min", "salary_max", "salary_currency", "salary_period") if k in f},
        ))
    return out
