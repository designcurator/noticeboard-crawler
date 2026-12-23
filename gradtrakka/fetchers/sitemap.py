"""Job pages listed in an employer's XML sitemap (or sitemap index).

Config per source (sources.yaml):
    url:          the sitemap (or sitemap index) URL
    link_pattern: regex a page URL must match to count as a job, e.g. "/jobs?/"

The title comes from the URL's last part ("graduate-trainee-2027" -> "Graduate Trainee
2027") and is marked provisional; the run reads the job page's JobPosting data for new
openings (enrich) to get the real title, dates and pay.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

import httpx

from ..models import Opportunity, Source
from .common import FetchError, http_error

MAX_URLS = 2000
MAX_CHILD_SITEMAPS = 5


def api_url(source: Source) -> str:
    return source.url


def _locs(xml: str) -> tuple[list[str], list[str]]:
    """(page URLs, child sitemap URLs). Namespaces are ignored."""
    root = ElementTree.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    pages, children = [], []
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] != "loc" or not el.text:
            continue
        (children if root.tag.endswith("sitemapindex") else pages).append(el.text.strip())
    return pages, children


def title_from_url(url: str) -> str:
    last = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    last = re.sub(r"\.(html?|php|aspx?)$", "", last)
    words = [w for w in re.split(r"[-_+\s]+", last) if w and not re.fullmatch(r"[0-9a-f]{8,}|\d{5,}", w)]
    return " ".join(w if w.isupper() else w.capitalize() for w in words) or url


def parse_pages(pages: list[str], source: Source) -> list[Opportunity]:
    pattern = re.compile(source.link_pattern) if source.link_pattern else None
    out, seen = [], set()
    for url in pages:
        if (pattern and not pattern.search(url)) or url in seen:
            continue
        seen.add(url)
        out.append(Opportunity(source_slug=source.slug, tracker=source.tracker,
                               title=title_from_url(url), title_provisional=True,
                               organisation=source.organisation or source.name, url=url,
                               external_id=url, country=source.country))
        if len(out) >= MAX_URLS:
            break
    return out


def fetch_items(source: Source, client: httpx.Client) -> list[Opportunity]:
    resp = client.get(source.url)
    if resp.status_code != 200:
        raise FetchError(http_error(resp))
    pages, children = _locs(resp.text)
    if children:
        # Prefer child sitemaps whose name says jobs or careers.
        wanted = [c for c in children if re.search(r"job|career|vacanc|position", c, re.I)] or children
        for child in wanted[:MAX_CHILD_SITEMAPS]:
            r = client.get(child)
            if r.status_code == 200:
                pages += _locs(r.text)[0]
    return parse_pages(pages, source)
