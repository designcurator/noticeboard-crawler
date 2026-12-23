"""Lever public postings API (no key needed).

GET https://api.lever.co/v0/postings/{board}?mode=json
"""
from __future__ import annotations

from ..models import Opportunity, Source
from ..normalise import salary
from .common import in_scope, iso_from_ms


def api_url(source: Source) -> str:
    return f"https://api.lever.co/v0/postings/{source.board}?mode=json"


def parse(payload: list, source: Source) -> list[Opportunity]:
    out = []
    for post in payload:
        cats = post.get("categories") or {}
        if not in_scope(source, cats.get("location"), *(cats.get("allLocations") or [])):
            continue
        plain = (post.get("descriptionPlain") or "").strip()
        lists = " ".join(
            f"{l.get('text', '')} {l.get('content', '')}" for l in post.get("lists") or [])
        full = " ".join(x for x in (plain, lists, post.get("additionalPlain") or "") if x)
        pay = post.get("salaryRange") or {}
        out.append(Opportunity(
            source_slug=source.slug,
            tracker=source.tracker,
            title=post["text"].strip(),
            organisation=source.organisation or source.name,
            url=post["hostedUrl"],
            external_id=str(post["id"]),
            location=cats.get("location"),
            country=source.country,
            team=cats.get("team"),
            excerpt=plain[:500] or None,
            description=full or None,
            workplace=post.get("workplaceType"),
            posted_at=iso_from_ms(post.get("createdAt")),
            employment_type_raw=cats.get("commitment"),
            apply_url=post.get("applyUrl"),
            **salary(pay.get("min"), pay.get("max"), pay.get("currency"), pay.get("interval")),
        ))
    return out
