"""schema.org JobPosting from a page's JSON-LD, the structured data employers publish
for search engines. Read as data only: nothing in the page is executed.

Every field comes from the employer's own markup. Missing fields stay None.
"""
from __future__ import annotations

import html as htmllib
import json
import re

from .fetchers.common import iso
from .htmltext import visible_text
from .normalise import salary

_SCRIPT = re.compile(
    r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.S | re.I)


def _objects(node):
    """Every dict in a JSON-LD tree (lists, @graph, nested values)."""
    if isinstance(node, list):
        for x in node:
            yield from _objects(x)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "itemListElement", "item", "mainEntity"):
            if key in node:
                yield from _objects(node[key])


def _is_job(obj: dict) -> bool:
    t = obj.get("@type")
    types = t if isinstance(t, list) else [t]
    return "JobPosting" in types


def job_postings(page: str) -> list[dict]:
    out = []
    for raw in _SCRIPT.findall(page or ""):
        raw = raw.strip().strip(";")
        try:
            data = json.loads(raw)
        except ValueError:
            try:   # some sites leave raw control characters in strings
                data = json.loads(re.sub(r"[\x00-\x1f]", " ", raw))
            except ValueError:
                continue
        out += [o for o in _objects(data) if _is_job(o)]
    return out


def _text(value) -> str | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("@value")
    if isinstance(value, list):
        value = ", ".join(str(_text(v)) for v in value if _text(v))
    if value is None:
        return None
    s = " ".join(str(value).split())
    return s or None


def _place(job: dict) -> str | None:
    locs = job.get("jobLocation")
    locs = locs if isinstance(locs, list) else [locs] if locs else []
    names = []
    for loc in locs:
        if not isinstance(loc, dict):
            continue
        addr = loc.get("address") or {}
        if isinstance(addr, str):
            names.append(addr)
            continue
        country = _text(addr.get("addressCountry"))
        parts = [_text(addr.get("addressLocality")), _text(addr.get("addressRegion")), country]
        name = ", ".join(dict.fromkeys(p for p in parts if p))
        if name:
            names.append(name)
    return "; ".join(dict.fromkeys(names)) or None


def _salary(job: dict) -> dict:
    base = job.get("baseSalary")
    if not isinstance(base, dict):
        return {}
    value = base.get("value")
    if isinstance(value, dict):
        lo, hi = value.get("minValue"), value.get("maxValue")
        if lo is None and hi is None:
            lo = value.get("value")
        unit = value.get("unitText")
    else:
        lo, hi, unit = value, None, base.get("unitText")
    return salary(lo, hi, base.get("currency"), unit)


def _date(value) -> str | None:
    s = _text(value)
    if not s:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        s += "T00:00:00+00:00"
    return iso(s)


def fields(job: dict) -> dict:
    """The JobPosting's facts in GradTrakka's field names."""
    desc = job.get("description")
    text = visible_text(htmllib.unescape(desc)) if isinstance(desc, str) and desc else None
    valid = _date(job.get("validThrough"))
    remote = "remote" if str(job.get("jobLocationType") or "").upper() == "TELECOMMUTE" else None
    etype = job.get("employmentType")
    etype = etype[0] if isinstance(etype, list) and etype else etype
    org = _text(job.get("hiringOrganization"))
    return {
        "title": _text(job.get("title")),
        "organisation": org,
        "location": _place(job),
        "posted_at": _date(job.get("datePosted")),
        "deadline": valid[:10] if valid else None,
        "employment_type_raw": _text(etype),
        "description": text,
        "workplace": remote,
        "apply_url": _text(job.get("url")),
        **_salary(job),
    }
