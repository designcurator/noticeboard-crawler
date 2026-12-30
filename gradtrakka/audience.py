"""Who an opening is for: undergraduates, graduates, or both. By rule; no AI, no network.

Three answers are kept apart:
  stated     the posting (or a person who read the official page) says so
  inferred   the kind of opening suggests it, e.g. a summer internship abroad
  neither    the posting doesn't say; the site shows that instead of a guess

A rule needs its phrase. When a title names a level ("PhD Intern", "Undergraduate Trainee")
it settles the matter, because descriptions often mention other levels in passing.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass

RULES = 3   # raise to have every open opening read again

UG, GRAD = "undergraduate", "graduate"
LEVELS = (UG, GRAD)

# "B.S.", "Ph.D." -> same length without the dots, so a sentence can end at a real full stop.
_DEGREE_DOTS = re.compile(r"\b(?:B\.\s?(?:Sc|Eng|Tech|S|A)|M\.\s?(?:Sc|Eng|Phil|S|A)|Ph\.\s?D)\.?", re.I)

_BACHELOR = r"(?:undergraduate|under-graduate|bachelor'?s?\b|b\.?sc\b|b\.?eng\b|bs\b(?=[ /,])|ba\b(?=[ /,])|first degree)"
_MASTER = r"(?:master'?s?\s+(?:degree|student|program\w*|level|or|in)\b|master'?s\b|m\.?sc\b|ms\b(?=[ /,])|mba\b|mphil\b|" \
          r"ph\.?\s?d\b|doctora\w+|graduate degree|(?<=degree or )graduate program|advanced degree|graduate school|postgraduate)"
_STUDYING = r"(?:pursuing|working (?:towards?|on)|studying (?:for|towards?)|enrol?led|candidates? for|completing|in the process of (?:completing|obtaining))"
# What may sit between "pursuing" and the degree; "pursuing a master's, having completed a BSc" may not.
_GAP = r"(?:(?!\b(?:hold|holds|holding|have|having|has|completed|obtained|earned|after|graduated)\b)[^.\n;•]){0,110}?"

_UG = re.compile(
    rf"{_STUDYING}\b(?: (?:or|and/or) (?:have |has )?(?:recently |just )?(?:completed|obtained|earned))?{_GAP}\b{_BACHELOR}"
    r"|\b(?:current |full[- ]time |enrolled |outstanding |talented )?undergraduates?\b(?!(?:\s*(?:/|,|and/or|and|or)\s*(?:post-?)?graduate)?(?:\s+level)?\s+(?:degree|qualification|diploma|certificate|gpa|course ?work|education))"
    r"|\bbachelor'?s?(?:\s+(?:or|and|/)\s+master'?s?)?(?:\s+degree)?\s+students?\b"
    r"|\bpenultimate[- ]year\b(?! of (?:(?:an?|your|their) )?(?:master|m\.?sc|ph\.?\s?d|graduate))|\bSIWES\b|\bindustrial (?:training|attachment)\b"
    r"|\b(?:200|300|400)[- ]level\b", re.I)
_GRAD = re.compile(
    rf"{_STUDYING}\b{_GAP}\b{_MASTER}"
    r"|\bmaster'?s?(?:\s+degree)?\s+students?\b|\bph\.?\s?d\s+(?:students?|candidates?)\b|\bgraduate students?\b"
    r"|\bundergraduates?\s*(?:/|and|or)\s*graduate\s+(?:applicants?|candidates?|program\w*)\b"
    r"|\brecent(?:ly)? graduat\w+|\bfresh graduates?\b|\b(?:must|should) (?:have|be a) (?:already )?graduate\w*\b"
    r"|\b(?:completed|completion of|discharged from)\b[^.\n;•]{0,30}\bNYSC\b|\bNYSC (?:discharge|completion|certificate|exemption)"
    rf"|\b(?:hold|holds|holding|possess|possesses|must have|completed|obtained|minimum of|with)\s+(?:an?\s+|your\s+|their\s+|at least\s+)*(?:{_BACHELOR}|HND\b|university degree)",
    re.I)
# "A graduation date in Spring 2028 with a Bachelor's degree": an intern who is still studying.
_FUTURE = re.compile(rf"\b(?:graduation date|graduating) (?:in|between|by|of|from)\b[^.\n;•]{{0,60}}?\bwith (?:an? )?{_BACHELOR}", re.I)
_NEGATED = re.compile(r"\b(?:not|no longer|isn't|aren't|cannot|can't|unable|except|excluding|unlike|mentor\w*|supervis\w*|teach\w*)\b", re.I)

_T_SCHOOL = re.compile(r"\bhigh[- ]?school\b|\bsecondary school\b", re.I)
_T_UG = re.compile(r"\bunder-?graduates?\b|\bbachelor'?s?\b|\bb\.?sc\b|\bSIWES\b|\bindustrial (?:training|attachment)\b|\bpenultimate\b", re.I)
_T_GRAD = re.compile(r"\bph\.?\s?d\b|\bdoctora\w+|\bpost-?doc\w*|\bmaster'?s\b|\bmaster in\b|\bm\.?sc\b|\bmba\b|\bmres\b|\bmphil\b|"
                     r"\bm[12]\b|\bpost-?graduate\b|\b(?<!under)(?<!under-)graduates?\b|\bgraduated\b|\bnew grad\b|\bgrad\b|\bNYSC\b", re.I)


@dataclass(frozen=True)
class Audience:
    stated: tuple[str, ...] = ()
    inferred: tuple[str, ...] = ()
    quote: str | None = None

    def row(self) -> dict:
        return {"audience_stated": list(self.stated), "audience_inferred": list(self.inferred),
                "audience_quote": self.quote, "audience_rules": RULES}


_BLOCK = re.compile(r"</?(?:p|li|ul|ol|div|br|h[1-6]|tr|td|table|section)\b[^>]*>", re.I)
_TAG = re.compile(r"</?[a-z][^>]*>", re.I)


def _plain(text: str) -> str:
    """Some job boards give the posting as HTML. A quote must be the words alone."""
    text = _TAG.sub("", _BLOCK.sub("\n", text))
    return html.unescape(text).replace("\xa0", " ")


def _mask(text: str) -> str:
    text = text.replace("’", "'")
    return _DEGREE_DOTS.sub(lambda m: re.sub(r"[.\s]", "", m.group(0)).ljust(len(m.group(0))), text)


def _bounds(masked: str, start: int, end: int) -> tuple[int, int]:
    a = max(masked.rfind(c, 0, start) for c in (". ", "\n", "•", ";")) + 1
    stops = [i for i in (masked.find(". ", end), masked.find("\n", end), masked.find("•", end), masked.find(";", end)) if i != -1]
    return a, min(stops) if stops else len(masked)


def _find(rule: re.Pattern, text: str, masked: str) -> str | None:
    """The first sentence where the rule holds and isn't turned around ("not open to...")."""
    for m in rule.finditer(masked):
        a, b = _bounds(masked, m.start(), m.end())
        if _NEGATED.search(masked[a:m.start()]) or re.match(r"[^.\n;•]{0,30}\bnot (?:eligible|accepted|considered)", masked[m.end():], re.I):
            continue
        quote = " ".join(text[a:b].split()).strip(" -*·")
        if len(quote) > 240:
            mid = m.start() - a
            cut = " ".join(text[a:b][max(0, mid - 60): mid + 170].split())
            quote = "…" + cut.partition(" ")[2].rpartition(" ")[0] + "…"
        return quote
    return None


def read(title: str, category: str, country: str | None = None, description: str | None = None,
         summary: str | None = None) -> Audience:
    title = title or ""
    if _T_SCHOOL.search(title):
        return Audience()   # for pupils, or a job in a school: neither audience is stated
    from_title = tuple(lv for lv, rule in ((UG, _T_UG), (GRAD, _T_GRAD)) if rule.search(title))
    if from_title:
        return Audience(stated=from_title)

    text = _plain(description or "")
    masked = _mask(text)
    if category == "internship" and (q := _find(_FUTURE, text, masked)):
        return Audience(stated=(UG,), quote=q)
    found = {lv: q for lv, rule in ((UG, _UG), (GRAD, _GRAD)) if (q := _find(rule, text, masked))}
    if found:
        return Audience(stated=tuple(lv for lv in LEVELS if lv in found), quote=found.get(UG) or found[GRAD])

    if category in ("msc", "erasmus_mundus", "research_post", "grad_trainee", "early_career"):
        return Audience(inferred=(GRAD,))
    if category == "internship" and country and country != "NG" and not _UG.search(masked):
        # Abroad an internship is for people still studying. In Nigeria the word covers SIWES
        # students and graduates alike, so there it stays unknown until the posting says.
        # (A posting that names undergraduates only to turn them away stays unknown as well.)
        return Audience(inferred=(UG,))
    if category in ("scholarship", "programme") and summary:
        # The summary is our own wording of the page, so it can only suggest.
        s = _mask(summary)
        return Audience(inferred=tuple(lv for lv, rule in ((UG, _T_UG), (GRAD, _T_GRAD)) if rule.search(s)))
    return Audience()
