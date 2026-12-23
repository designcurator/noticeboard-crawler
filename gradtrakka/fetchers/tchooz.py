"""Tchooz (eMundus) application portals, e.g. https://smart-sustaincheme.tchooz.app/.

Many Erasmus Mundus consortia take applications on a Tchooz portal. Its home page lists
each open application round ("campaign") with a closing date, often weeks before the
programme reaches the EACEA catalogue. One campaign is one opening.

Shape seen from GitHub's servers, December 2026:
    <a href="https://<portal>/<campaign-slug>">
      <h3 class="mod_emundus_campaign__campaign_title" title="...">Application to X - Academic years 2027-2029</h3>
    </a> ... Closing: ... <span class="em-camp-end ..."> 29/01/2027 at 23:59</span>
    ... <div class="mod_emundus_campaign__list_content_resume ..."><p> summary ...

The source's `name` is the programme's name; the opening's title is that name plus the
intake years, since campaign titles ("Application to SMART SUSTAINCHEME") say little.
"""
from __future__ import annotations

import html as htmllib
import re
from urllib.parse import urljoin

from ..models import Opportunity, Source

RESPONSE = "text"

_TITLE = re.compile(
    r'<a[^>]*href="([^"]+)"[^>]*>\s*<h3[^>]*class="[^"]*mod_emundus_campaign__campaign_title[^"]*"[^>]*>(.*?)</h3>',
    re.S | re.I)
_END = re.compile(r'class="[^"]*em-camp-end[^"]*"[^>]*>\s*(\d{1,2})/(\d{1,2})/(\d{4})', re.I)
_RESUME = re.compile(r'mod_emundus_campaign__list_content_resume[^>]*>(.*?)</div>', re.S | re.I)
_YEARS = re.compile(r"\b(20\d\d)\s*[-–/]\s*(20\d\d)\b")
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def api_url(source: Source) -> str:
    return source.url


def _text(fragment: str) -> str:
    return _WS.sub(" ", htmllib.unescape(_TAG.sub(" ", fragment))).strip()


def _title(source: Source, campaign: str) -> str:
    years = _YEARS.search(campaign)
    if years:
        return f"{source.name}, {years.group(1)}-{years.group(2)} intake"
    return f"{source.name}: {campaign}" if source.name.lower() not in campaign.lower() else campaign


def parse(text: str, source: Source) -> list[Opportunity]:
    matches = list(_TITLE.finditer(text))
    out, seen = [], set()
    for i, m in enumerate(matches):
        # Some portals link a round by a relative "/details?view=programme&cid=4".
        href = urljoin(source.url, htmllib.unescape(m.group(1)).strip())
        campaign = _text(m.group(2))
        if not href.startswith("http") or not campaign or href in seen:
            continue
        seen.add(href)
        # Facts for this campaign sit between its title and the next campaign's.
        block = text[m.end(): matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        end = _END.search(block)
        deadline = f"{end.group(3)}-{int(end.group(2)):02d}-{int(end.group(1)):02d}" if end else None
        resume = _RESUME.search(block)
        summary = _text(resume.group(1))[:500] if resume else None
        out.append(Opportunity(
            source_slug=source.slug, tracker=source.tracker, title=_title(source, campaign),
            organisation=source.organisation or source.name, url=href, external_id=href,
            country=source.country, excerpt=summary or campaign, deadline=deadline,
            apply_url=href))
    return out
