"""Listing pages: each matching link on the page is one opportunity.

Config per source (sources.yaml):
    link_pattern: regex the link URL must match (optional)
    link_keywords: words the link text must contain at least one of (optional)
    title_end: regex; the title stops where it matches, for sites whose link text runs the
               title into the contract type and place (optional)
"""
from __future__ import annotations

import re

from ..htmltext import parse as parse_html, visible_text
from ..models import Opportunity, Source

RESPONSE = "text"
# SuccessFactors career sites answer an empty search with their newest jobs worldwide.
NO_MATCHES = "there are currently no open positions matching"


def api_url(source: Source) -> str:
    return source.url


def parse(text: str, source: Source) -> list[Opportunity]:
    if NO_MATCHES in " ".join(visible_text(text, source.url).lower().split()):
        return []
    _, links = parse_html(text, source.url)
    pattern = re.compile(source.link_pattern) if source.link_pattern else None
    words = [w.lower() for w in source.link_keywords]
    seen, out = set(), []
    end = re.compile(source.title_end) if source.title_end else None
    for href, label in links:
        if end and (m := end.search(label)) and m.start() >= 6:
            label = label[:m.start()].strip()
        if pattern and not pattern.search(href):
            continue
        if words and not any(w in label.lower() for w in words):
            continue
        if href in seen or len(label) < 6:
            continue
        seen.add(href)
        out.append(Opportunity(source_slug=source.slug, tracker=source.tracker, title=label,
                               organisation=source.organisation or source.name, url=href,
                               external_id=href, country=source.country))
    return out
