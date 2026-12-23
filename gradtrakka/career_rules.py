"""Hard requirements read from a job or internship description, by rule. No AI, no network.

Study pages go through the AI extractor (funding needs reading in context). Job postings
state their bars in a handful of stock phrases ("expected to graduate between Fall 2027
and Summer 2028", "2+ years of experience", "minimum of second class upper", "must have
completed NYSC"), so rules read them for free, for every posting, on every run.

Each fact comes with the sentence it was read from, as for AI-read requirements. A rule
that doesn't find its phrase leaves the fact unset: unknown never becomes "not required".
"""
from __future__ import annotations

import re

RULES_MODEL = "rules-1"

_YEAR = r"(20\d\d)"
_WHEN = r"(?:(?:spring|summer|fall|autumn|winter|january|february|march|april|may|june|july|august|" \
        r"september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\s+)?"
_GRAD = r"(?:graduat\w*|completion of (?:your|their) degree)\s+(?:date\s+)?"

GRAD_RANGE = re.compile(_GRAD + r"(?:between|from)\s+" + _WHEN + _YEAR + r"\s*(?:and|to|through|-|–)\s*" + _WHEN + _YEAR, re.I)
GRAD_ONE = re.compile(_GRAD + r"(?:in|of|by|during)\s+(?:the\s+)?" + _WHEN + _YEAR
                      + r"(?:\s*(?:or|and|/)\s*" + _WHEN + _YEAR + r")?", re.I)
CLASS_OF = re.compile(r"\bclass of\s+" + _YEAR + r"(?:\s*(?:or|and|/)\s*" + _YEAR + r")?", re.I)

EXP_RANGE = re.compile(r"\b(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*\+?\s*years?'?\s+(?:of\s+)?(?:[\w-]+\s+){0,3}experience", re.I)
EXP_MIN = re.compile(r"(?:\b(?:minimum|at least)\s+(?:of\s+)?)?\b(\d{1,2})\s*(?:\+|or more)?\s*years?'?\s+(?:of\s+)?(?:[\w-]+\s+){0,3}experience", re.I)
EXP_FLOOR = re.compile(r"\b(?:minimum|at least)\s+(?:of\s+)?(\d{1,2})\s*years?", re.I)

CLASS_PHRASES = [
    ("first", r"first class"),
    ("upper_second", r"second class upper|2[:.]1\b|upper second"),
    ("lower_second", r"second class lower|2[:.]2\b|lower second"),
]
BAR = r"(?:minimum|at least|or better|or above|and above|or higher|minimum of)"

NYSC = re.compile(r"[^.\n]*\bNYSC\b[^.\n]*", re.I)
NYSC_DONE = re.compile(r"complet|discharge|exemption|certificate|must have (?:done|served)", re.I)
NYSC_SERVING_OK = re.compile(r"currently serving|ongoing|serving corps|corps members? (?:are|is) (?:also )?(?:welcome|eligible)", re.I)

AGE = re.compile(r"(?:not (?:be )?(?:older|above|more) than|maximum age(?: of| limit(?: of)?)?|"
                 r"under the age of|age limit(?: of)?|below the age of|not exceed(?:ing)?)\s*:?\s*(\d{2})\s*(?:years)?", re.I)

PHD_TITLE = re.compile(r"\bph\.?\s?d\b", re.I)
MBA_TITLE = re.compile(r"\bmba\b|\bmaster'?s\b", re.I)


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence (or bullet) holding text[start:end], trimmed for display."""
    a = max(text.rfind(".", 0, start), text.rfind("\n", 0, start), text.rfind("•", 0, start)) + 1
    stops = [i for i in (text.find(".", end), text.find("\n", end)) if i != -1]
    b = min(stops) if stops else len(text)
    s = " ".join(text[a:b].split())
    if len(s) > 220:
        mid = (start + end) // 2 - a
        s = s[max(0, mid - 110): mid + 110].strip()
    return s


def read(title: str, description: str | None) -> dict | None:
    """Requirements in the extractor's shape, or None when the posting states none we read."""
    text = description or ""
    req: dict = {}
    evidence: list[dict] = []

    def put(fact: str, quote: str, **values) -> None:
        # Evidence is keyed by column, as the AI extractor's is.
        req.update(values)
        evidence.extend({"fact": k, "quote": quote} for k in values)

    m = GRAD_RANGE.search(text)
    if m:
        lo, hi = sorted((int(m.group(1)), int(m.group(2))))
        put("grad_year_min", _sentence(text, m.start(), m.end()), grad_year_min=lo, grad_year_max=hi)
    else:
        m = GRAD_ONE.search(text) or CLASS_OF.search(text)
        if m and not re.search(r"graduated", m.group(0), re.I):
            years = sorted(int(y) for y in m.groups() if y)
            put("grad_year_min", _sentence(text, m.start(), m.end()), grad_year_min=years[0], grad_year_max=years[-1])

    m = EXP_RANGE.search(text)
    if m:
        lo, hi = sorted((int(m.group(1)), int(m.group(2))))
        q = _sentence(text, m.start(), m.end())
        if lo > 0:
            put("min_experience_months", q, min_experience_months=lo * 12)
        put("max_experience_months", q, max_experience_months=hi * 12)
    else:
        m = EXP_MIN.search(text) or EXP_FLOOR.search(text)
        if m and 0 < int(m.group(1)) <= 15:
            put("min_experience_months", _sentence(text, m.start(), m.end()), min_experience_months=int(m.group(1)) * 12)

    for cls, phrase in CLASS_PHRASES:
        m = re.search(rf"{BAR}[^.\n]{{0,40}}(?:{phrase})|(?:{phrase})[^.\n]{{0,30}}{BAR}", text, re.I)
        if m:
            put("min_class", _sentence(text, m.start(), m.end()), min_class=cls)
            break

    m = NYSC.search(text)
    if m and NYSC_DONE.search(m.group(0)) and not NYSC_SERVING_OK.search(m.group(0)):
        put("nysc_required", " ".join(m.group(0).split())[:220], nysc_required=True)

    m = AGE.search(text)
    if m and 18 <= int(m.group(1)) <= 45:
        put("max_age", _sentence(text, m.start(), m.end()), max_age=int(m.group(1)))

    if PHD_TITLE.search(title or ""):
        put("degree_levels", title, degree_levels=["phd"])
    elif MBA_TITLE.search(title or ""):
        put("degree_levels", title, degree_levels=["master"])

    if not evidence:
        return None
    return req | {"evidence": evidence}
