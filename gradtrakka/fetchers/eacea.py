"""The EACEA Erasmus Mundus catalogue: every funded joint master's, 20 cards a page.

The page used to be read as one html listing, which saw only the first 20 of ~220
programmes (and a keyword filter cut those to 14). This reader walks every page until one
comes back with no new cards. Newest programmes are listed first.

Each card is one programme: the title links to the programme's own website, and a
"<ACRONYM> - Project overview" line links to its Erasmus+ project record. The catalogue
says nothing about deadlines; the study extractor reads those from the programme's site.
"""
from __future__ import annotations

import html as htmllib
import re
import time

import httpx

from ..models import Opportunity, Source
from .common import FetchError, http_error

MAX_PAGES = 30   # ~11 pages today; a hard stop in case the pager misbehaves
PAGE_DELAY = 1.0  # seconds between pages, to stay polite

_CARD = re.compile(r'<article[^>]*class="ecl-card"[^>]*>(.*?)</article>', re.S | re.I)
_TITLE = re.compile(r'ecl-content-block__title"[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_OVERVIEW = re.compile(r'<p>\s*([^<]{1,80}?)\s*-\s*Project overview', re.I)
_PROJECT = re.compile(r'erasmus-plus\.ec\.europa\.eu/projects/search/details/(\d+)')
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def api_url(source: Source, page: int = 0) -> str:
    sep = "&" if "?" in source.url else "?"
    return f"{source.url}{sep}page={page}"


def _text(fragment: str) -> str:
    return _WS.sub(" ", htmllib.unescape(_TAG.sub(" ", fragment))).strip()


def parse_page(text: str, source: Source) -> list[Opportunity]:
    out = []
    for card in _CARD.findall(text):
        m = _TITLE.search(card)
        if not m:
            continue
        href, title = htmllib.unescape(m.group(1)).strip(), _text(m.group(2))
        if not title or not href.startswith("http"):
            continue
        acr = _OVERVIEW.search(card)
        proj = _PROJECT.search(card)
        bits = []
        if acr:
            bits.append(_text(acr.group(1)))
        bits.append("Erasmus Mundus Joint Master. Full scholarships for selected students.")
        if proj:
            bits.append(f"Erasmus+ project {proj.group(1)}.")
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=title,
            organisation=source.organisation or source.name, url=href,
            # Programme URL, as the old html reader used, so stored rows still match.
            external_id=href, country=source.country, excerpt=" ".join(bits)))
    return out


def fetch_items(source: Source, client: httpx.Client) -> list[Opportunity]:
    out: list[Opportunity] = []
    seen: set[str] = set()
    for page in range(MAX_PAGES):
        if page and PAGE_DELAY:
            time.sleep(PAGE_DELAY)
        resp = client.get(api_url(source, page))
        if resp.status_code != 200:
            raise FetchError(http_error(resp))
        fresh = [o for o in parse_page(resp.text, source) if o.external_id not in seen]
        if not fresh:
            break
        for o in fresh:
            seen.add(o.external_id)
        out.extend(fresh)
    if not out:
        raise FetchError("no programme cards found; the catalogue layout may have changed")
    return out
