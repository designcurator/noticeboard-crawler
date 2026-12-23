"""RSS 2.0 and Atom feeds, parsed with the standard library."""
from __future__ import annotations

import xml.etree.ElementTree as ET

from ..htmltext import visible_text
from ..models import Opportunity, Source

ATOM = "{http://www.w3.org/2005/Atom}"
RESPONSE = "text"   # tells the dispatcher to pass resp.text, not JSON


def api_url(source: Source) -> str:
    return source.url


def parse(text: str, source: Source) -> list[Opportunity]:
    root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = visible_text(item.findtext("description") or "")[:500] or None
        guid = item.findtext("guid") or link
        if title and link:
            out.append(_opp(source, title, link, guid, desc))
    for entry in root.iter(f"{ATOM}entry"):
        title = (entry.findtext(f"{ATOM}title") or "").strip()
        # Element truthiness depends on children, so compare with None explicitly.
        link_el = entry.find(f"{ATOM}link[@rel='alternate']")
        if link_el is None:
            link_el = entry.find(f"{ATOM}link")
        link = link_el.get("href", "").strip() if link_el is not None else ""
        summary = visible_text(entry.findtext(f"{ATOM}summary") or "")[:500] or None
        guid = entry.findtext(f"{ATOM}id") or link
        if title and link:
            out.append(_opp(source, title, link, guid, summary))
    return out


def _opp(source, title, link, guid, excerpt):
    return Opportunity(source_slug=source.slug, tracker=source.tracker, title=title,
                       organisation=source.organisation or source.name, url=link,
                       external_id=guid, country=source.country, excerpt=excerpt)
