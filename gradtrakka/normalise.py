"""Turn what each adapter returns into the common opportunity shape, and tell real
changes and real news apart.

Rules, not an LLM: everything here is a deterministic reading of fields the source
published. Anything the source does not say stays None.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from .fingerprint import normalise as norm_text
from .models import Opportunity

# --- employment type, remote status, subtype ---------------------------------------

_EMPLOYMENT = [
    ("internship", ("intern", "internship", "industrial training", "siwes", "co op", "coop",
                    "placement", "industrial attachment")),
    ("part_time", ("part time", "parttime")),
    ("contract", ("contract", "contractor", "fixed term", "freelance", "consultant")),
    ("temporary", ("temporary", "temp", "seasonal")),
    ("volunteer", ("volunteer", "volunteering")),
    ("full_time", ("full time", "fulltime", "permanent", "regular")),
]


def _has(text: str, words) -> bool:
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in words)


def employment_type(raw: str | None, title: str | None = None) -> str | None:
    """From the board's own field when it has one ("Full-time", "FullTime", "Intern"),
    else from the title only for internships, which titles state reliably."""
    if raw:
        # "FullTime" -> "full time"; "full_time" -> "full time"
        text = norm_text(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", raw).replace("_", " "))
        for kind, words in _EMPLOYMENT:
            if _has(text, words):
                return kind
        return "other"
    if title and _has(norm_text(title), _EMPLOYMENT[0][1]):
        return "internship"
    return None


def remote_status(workplace: str | None, location: str | None = None,
                  title: str | None = None) -> str | None:
    w = norm_text(workplace)
    if w in ("remote", "hybrid"):
        return w
    if w in ("onsite", "on site", "in office", "office"):
        return "onsite"
    text = " ".join(norm_text(x) for x in (location, title) if x)
    if _has(text, ("hybrid",)):
        return "hybrid"
    if _has(text, ("remote", "work from home", "anywhere")):
        return "remote"
    return None


_SUBTYPES_CAREER = [
    ("siwes", ("siwes", "industrial training", "industrial attachment")),
    ("nysc", ("nysc", "corps member", "corps members", "corper", "youth corper")),
    ("management_trainee", ("management trainee", "executive trainee", "graduate management",
                            "manager in training")),
    ("graduate_trainee", ("graduate trainee", "graduate programme", "graduate program",
                          "graduate scheme", "trainee")),
    ("apprenticeship", ("apprentice", "apprenticeship")),
    ("internship", ("intern", "internship", "co op", "coop", "placement")),
    ("graduate_engineer", ("graduate engineer", "graduate process engineer",
                           "graduate chemical engineer", "engineer i")),
    ("fellowship", ("fellowship", "fellow")),
    ("entry_level", ("entry level", "junior", "graduate", "new grad", "fresh graduate",
                     "young graduate", "early career", "associate")),
]
_SUBTYPES_STUDY = [
    ("phd", ("phd", "doctoral", "doctorate", "dphil")),
    ("research_assistantship", ("research assistant", "research assistantship", "studentship")),
    ("teaching_assistantship", ("teaching assistant", "teaching assistantship")),
    ("joint_masters", ("erasmus mundus", "joint master", "joint degree")),
    ("masters", ("master", "masters", "msc", "m sc", "mres", "meng", "mphil", "mba", "llm")),
    ("postgraduate_diploma", ("postgraduate diploma", "pgdip", "pg diploma")),
    ("graduate_certificate", ("graduate certificate", "postgraduate certificate", "pgcert")),
    ("fellowship", ("fellowship", "fellow")),
    ("research_grant", ("research grant", "grant")),
    ("scholarship", ("scholarship", "scholarships", "bursary", "award", "studentship")),
]


def subtype(tracker: str, title: str) -> str | None:
    t = norm_text(title)
    for kind, words in (_SUBTYPES_CAREER if tracker == "career" else _SUBTYPES_STUDY):
        if _has(t, words):
            return kind
    return None


# --- salary --------------------------------------------------------------------------

_PERIODS = {"hour": "hour", "hourly": "hour", "day": "day", "daily": "day", "week": "week",
            "weekly": "week", "month": "month", "monthly": "month", "year": "year",
            "yearly": "year", "annual": "year", "annually": "year", "per year": "year",
            "per month": "month", "per hour": "hour", "per-year-salary": "year",
            "per-month-salary": "month", "per-hour-wage": "hour", "per-week-salary": "week",
            "per-day-wage": "day", "one-time": None}


def salary_period(raw: str | None) -> str | None:
    if not raw:
        return None
    key = raw.strip().lower().replace("_", "-")
    if key in _PERIODS:
        return _PERIODS[key]
    words = norm_text(raw)
    for k, v in _PERIODS.items():
        if v and k.replace("-", " ") in words:
            return v
    return None


def _num(value) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def salary(min_value=None, max_value=None, currency: str | None = None,
           period: str | None = None) -> dict:
    """Published pay only. Returns {} when the source gives no number."""
    lo, hi = _num(min_value), _num(max_value)
    if lo is None and hi is None:
        return {}
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    cur = (currency or "").strip().upper() or None
    if cur and not re.fullmatch(r"[A-Z]{3}", cur):
        cur = None
    return {"salary_min": lo, "salary_max": hi, "salary_currency": cur,
            "salary_period": salary_period(period)}


# --- change detection ------------------------------------------------------------------

MAX_DESCRIPTION = 20000

# Fields whose change makes a new version. A None from the source never erases a stored
# value: a listing that omits a field (or a title guessed from a URL) is not a change.
TRACKED = ("title", "location", "url", "apply_url", "employment_type", "remote_status",
           "salary_min", "salary_max", "salary_currency", "salary_period", "description_hash")


def text_hash(text: str | None) -> str | None:
    if not text:
        return None
    return hashlib.sha256(norm_text(text).encode("utf-8")).hexdigest()[:32]


def snapshot(o: Opportunity) -> dict:
    return {
        "title": None if o.title_provisional else o.title, "location": o.location, "url": o.url, "apply_url": o.apply_url,
        "employment_type": o.employment_type, "remote_status": o.remote_status,
        "salary_min": o.salary_min, "salary_max": o.salary_max,
        "salary_currency": o.salary_currency, "salary_period": o.salary_period,
        "description_hash": text_hash(o.description),
    }


def snapshot_hash(snap: dict) -> str:
    return hashlib.sha256(json.dumps(snap, sort_keys=True, default=str).encode()).hexdigest()[:32]


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return a == b


def diff(stored: dict, snap: dict) -> list[str]:
    """Tracked fields whose value changed, in TRACKED order."""
    out = []
    for f in TRACKED:
        new = snap.get(f)
        if new is None:
            continue
        if not _same(stored.get(f), new):
            out.append(f)
    return out


# --- published or discovered ------------------------------------------------------------

FRESH = timedelta(hours=72)   # posted this recently = news, even on a board's first crawl
STALE = timedelta(days=7)     # posted longer ago than this = found late, not news


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def discovery(posted_at: str | None, source_baselined: bool,
              now: datetime | None = None) -> str:
    """'published' when this is news, 'discovered' when we only just found an older opening.

    On a source's first crawl everything already on the board is 'discovered', unless the
    board dates it within FRESH. Afterwards an unseen opening is 'published' unless the
    board dates it older than STALE (a filter change, a board added late, a re-post).
    """
    now = now or datetime.now(timezone.utc)
    posted = _parse(posted_at)
    if not source_baselined:
        return "published" if posted and now - posted <= FRESH else "discovered"
    if posted and now - posted > STALE:
        return "discovered"
    return "published"
