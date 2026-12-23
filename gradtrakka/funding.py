"""Funding label rules. Code decides the label from three facts; the AI only supplies
the facts, each backed by a sentence quoted from the page.

A tuition waiver alone is NEVER fully funded: fully funded needs tuition, living
costs AND travel all stated as covered.
"""
from __future__ import annotations

import re

YES, NO, PARTIAL, NOT_STATED = "yes", "no", "partial", "not_stated"


def label(tuition: str, living: str, travel: str) -> str:
    if tuition == PARTIAL:
        return "partial"
    if tuition == YES and living == YES and travel == YES:
        return "fully_funded"
    if tuition == YES and living == YES:
        return "partial"           # travel missing
    if tuition == YES:
        return "tuition_only"      # living not covered or not stated
    if living == YES:
        return "partial"           # stipend without tuition
    if tuition == living == travel == NOT_STATED:
        return "unknown"           # the page says nothing about money
    return "self_funded"


LABEL_TEXT = {
    "fully_funded": "Fully funded",
    "partial": "Partly funded",
    "tuition_only": "Tuition only",
    "self_funded": "Self-funded",
    "paid_role": "Paid role",
    "unknown": "Funding not stated",
}


# --- Six-way classification and itemised components (migration 0009) ----------------
#
# Classification is what the money actually covers, never the page's marketing words:
#   fully_funded          tuition + living stipend + travel
#   tuition_plus_stipend  tuition + living stipend, travel not stated or not covered
#   tuition_only          tuition only (a waiver counts as tuition, nothing more)
#   partially_funded      part of tuition, or a stipend or travel without full tuition
#   unfunded              the page says the student pays and nothing is covered
#   unclear               the page says nothing about money
#
# The old `label` stays as it was so the app keeps working; this sits beside it.

CLASSIFICATION_TEXT = {
    "fully_funded": "Fully funded",
    "tuition_plus_stipend": "Tuition and stipend",
    "tuition_only": "Tuition only",
    "partially_funded": "Partly funded",
    "unfunded": "Not funded",
    "unclear": "Funding not stated",
}

# Costs a Nigerian applicant has to cover one way or another to take up an award abroad.
ESSENTIAL = ("tuition", "stipend", "airfare", "accommodation", "health_insurance", "visa")

_FACT_COMPONENT = {"covers_tuition": "tuition", "covers_living": "stipend",
                   "covers_travel": "airfare"}
_COVERAGE = {YES: "full", PARTIAL: "partial", NO: "none", NOT_STATED: "not_stated"}


def classify(tuition: str, living: str, travel: str) -> str:
    if tuition == YES and living == YES and travel == YES:
        return "fully_funded"
    if tuition == YES and living == YES:
        return "tuition_plus_stipend"
    if tuition == YES:
        return "tuition_only"
    if tuition == PARTIAL or living == YES or travel == YES:
        return "partially_funded"
    if tuition == living == travel == NOT_STATED:
        return "unclear"
    return "unfunded"


def components(facts: dict, evidence_url: str | None = None, model: str | None = None) -> list[dict]:
    """One row per component the page states something about, each with its quote.

    Unstated components are left out (not stored as "not covered"): the page's silence is
    shown as unknown, never as a no. Itemised rows (extraction v2) win over the three
    legacy facts for the same component.
    """
    legacy = _legacy_components(facts, evidence_url, model)
    items = {r["component"]: r | {"evidence_url": evidence_url, "model": model}
             for r in facts.get("items") or []}
    merged = {r["component"]: r for r in legacy} | items
    return [merged[c] for c in COMPONENTS if c in merged]


_CLASS_RANK = {"fully_funded": 5, "tuition_plus_stipend": 4, "tuition_only": 3,
               "partially_funded": 2, "unfunded": 1, "unclear": 0}


def strictest(*classes: str) -> str:
    """The less generous of several classifications (unclear only if all are unclear)."""
    known = [c for c in classes if c and c != "unclear"]
    return min(known, key=_CLASS_RANK.get) if known else "unclear"


def _legacy_components(facts: dict, evidence_url: str | None = None, model: str | None = None) -> list[dict]:
    quotes = {e.get("fact"): e.get("quote") for e in facts.get("evidence") or []}
    out = []
    for fact, component in _FACT_COMPONENT.items():
        value = facts.get(fact, NOT_STATED)
        if value == NOT_STATED:
            continue
        row = {"component": component, "coverage": _COVERAGE.get(value, "not_stated"),
               "amount": None, "currency": None, "frequency": None,
               "evidence_quote": quotes.get(fact), "evidence_url": evidence_url,
               "model": model, "verification_status": "extracted"}
        if component == "stipend" and value == YES:
            row["amount"] = facts.get("stipend_amount")
            row["currency"] = facts.get("currency")
        out.append(row)
    return out


def completeness(rows: list[dict]) -> int:
    """Share of the essential costs the page says anything about (0 to 100)."""
    stated = {r["component"] for r in rows if r.get("coverage") not in (None, "not_stated")}
    return round(100 * len(stated & set(ESSENTIAL)) / len(ESSENTIAL))


def uncovered(rows: list[dict]) -> list[str]:
    """Essential costs not confirmed as covered: the applicant must plan for these."""
    covered = {r["component"] for r in rows if r.get("coverage") in ("full", "partial")}
    return [c for c in ESSENTIAL if c not in covered]


# --- Itemised extraction (Phase 4) ----------------------------------------------------
#
# The model lists every cost the page says the award pays for, each with a quote. Code
# keeps an item only if its quote is on the page, and keeps an amount only if that number
# appears in the quote, so a figure can never come from the model's memory.

COMPONENTS = ("tuition", "stipend", "accommodation", "accommodation_allowance", "airfare",
              "domestic_travel", "visa", "health_insurance", "research_allowance", "books",
              "installation_allowance", "relocation_allowance", "dependants_allowance",
              "application_fee", "other")
COVERAGES = ("full", "partial", "none")
FREQUENCIES = ("one_off", "monthly", "annual", "per_term", "total")
COMPONENT_TEXT = {
    "tuition": "Tuition", "stipend": "Living stipend", "accommodation": "Accommodation",
    "accommodation_allowance": "Housing allowance", "airfare": "Flights",
    "domestic_travel": "Local travel", "visa": "Visa", "health_insurance": "Health insurance",
    "research_allowance": "Research allowance", "books": "Books", "installation_allowance":
    "Arrival allowance", "relocation_allowance": "Relocation", "dependants_allowance":
    "Dependants", "application_fee": "Application fee", "other": "Other",
}
_RANK = {"full": 3, "partial": 2, "none": 1, "not_stated": 0}


_NUM = re.compile(r"\d[\d,.\u00a0 ]*\d|\d")


def _number_values(text: str) -> set[int]:
    """Whole numbers written in the text: "1,300", "1.300", "1 300" and "1,300.00" are 1300."""
    out = set()
    for m in _NUM.findall(text or ""):
        m = m.replace("\u00a0", " ").strip()
        m = re.sub(r"[.,]\d{2}$", "", m)          # pence or cents
        digits = re.sub(r"[^\d]", "", m)
        if digits:
            out.add(int(digits))
    return out


def amount_in_quote(amount, quote: str) -> bool:
    """True when the amount is written in the quote, so it came from the page."""
    if amount is None or not quote:
        return False
    try:
        n = float(amount)
    except (TypeError, ValueError):
        return False
    return int(round(n)) in _number_values(quote)


# Words a quote must contain to count as evidence for a cost. A blanket line such as
# "Chevening Scholarships are fully-funded" names no cost, so it can't prove tuition (or
# anything else) is paid: it is kept as the page's claim instead (see `full_funding_claim`).
_COST_WORDS = {
    "tuition": r"tuition|fee|waive|waiver|programme costs?|program costs?|participation costs?|study costs?",
    "stipend": r"stipend|allowance|living|maintenance|salary|monthly|per month|a month|bursary|subsistence",
    "accommodation": r"accommodation|housing|dormitor|residence|hostel|room",
    "accommodation_allowance": r"accommodation|housing|rent",
    "airfare": r"flight|air ?fare|air ?ticket|airline|travel|ticket|journey|economy",
    "domestic_travel": r"travel|transport|ticket|journey",
    "visa": r"visa|entry clearance|residence permit|immigration",
    "health_insurance": r"health|medical|insurance|nhs|surcharge",
    "research_allowance": r"research|fieldwork|conference|allowance|grant",
    "books": r"book|material|equipment|allowance",
    "installation_allowance": r"arrival|installation|settling|settle|allowance",
    "relocation_allowance": r"relocat|moving|allowance",
    "dependants_allowance": r"dependan|family|spouse|child",
    "application_fee": r"application fee|fee",
}
_FACT_WORDS = {"covers_tuition": _COST_WORDS["tuition"], "covers_living": _COST_WORDS["stipend"],
               "covers_travel": _COST_WORDS["airfare"]}


def names_cost(key: str, quote: str | None) -> bool:
    """True when the quote names the cost it is evidence for (component or legacy fact)."""
    words = _COST_WORDS.get(key) or _FACT_WORDS.get(key)
    if words is None:
        return True   # "other": any quote will do
    return bool(quote) and re.search(words, quote, re.I) is not None


_CLAIM = re.compile(r"\b(fully[- ]funded|full(?:y)? funding|full scholarships?|fully[- ]paid|"
                    r"covers? all (?:costs|expenses)|all expenses paid)\b", re.I)


def full_funding_claim(text: str) -> str | None:
    """The first sentence where the page calls the award fully funded, or None. Shown as
    the provider's own words; it never makes the label "Fully funded" on its own."""
    for line in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        line = line.strip()
        if 12 <= len(line) <= 300 and _CLAIM.search(line):
            return line
    return None


def verify_items(raw_items, quoted, evidence_url: str | None = None, model: str | None = None) -> list[dict]:
    """Checked component rows from the model's list. `quoted(text)` says if a quote is on
    the page. One row per component; when the page says two things, the stronger
    coverage wins (a 'full' tuition waiver beats a 'partial' mention)."""
    best: dict[str, dict] = {}
    for it in raw_items or []:
        if not isinstance(it, dict):
            continue
        comp, cov, quote = it.get("component"), it.get("coverage"), it.get("evidence")
        if comp not in COMPONENTS or cov not in COVERAGES or not quoted(quote):
            continue
        if cov != "none" and not names_cost(comp, quote):
            continue   # e.g. "fully funded" offered as proof that tuition is paid
        amount = it.get("amount")
        keep_amount = isinstance(amount, (int, float)) and amount > 0 and amount_in_quote(amount, quote)
        freq = it.get("frequency") if it.get("frequency") in FREQUENCIES else None
        months = it.get("duration_months")
        row = {"component": comp, "coverage": cov,
               "amount": amount if keep_amount else None,
               "currency": (str(it.get("currency") or "").upper()[:3] or None) if keep_amount else None,
               "frequency": freq if keep_amount else None,
               "duration_months": int(months) if isinstance(months, (int, float)) and 0 < months <= 120 else None,
               "conditions": (str(it.get("conditions") or "").strip()[:300] or None),
               "evidence_quote": quote, "evidence_url": evidence_url, "model": model,
               "verification_status": "extracted"}
        old = best.get(comp)
        if old is None or _RANK[cov] > _RANK[old["coverage"]] or (
                _RANK[cov] == _RANK[old["coverage"]] and row["amount"] and not old["amount"]):
            best[comp] = row
    return [best[c] for c in COMPONENTS if c in best]


def classify_components(rows: list[dict]) -> str:
    """Six-way class from itemised components. Strict: fully funded needs tuition in full,
    a living stipend (or full accommodation plus a stipend) and flights in full."""
    cov = {r["component"]: r["coverage"] for r in rows}
    tuition, stipend, air = cov.get("tuition"), cov.get("stipend"), cov.get("airfare")
    if not cov:
        return "unclear"
    living = stipend in ("full", "partial")
    if tuition == "full" and living and air == "full":
        return "fully_funded"
    if tuition == "full" and living:
        return "tuition_plus_stipend"
    if tuition == "full":
        return "tuition_only"
    if any(v in ("full", "partial") for v in cov.values()):
        return "partially_funded"
    return "unfunded"


def facts_from_components(rows: list[dict]) -> dict:
    """The three legacy facts (covers_tuition/living/travel) implied by the components,
    used where the model left a legacy fact unstated."""
    cov = {r["component"]: r["coverage"] for r in rows}
    out = {}
    if "tuition" in cov:
        out["covers_tuition"] = {"full": YES, "partial": PARTIAL, "none": NO}[cov["tuition"]]
    if "stipend" in cov:
        out["covers_living"] = YES if cov["stipend"] in ("full", "partial") else NO
    if cov.get("airfare") == "full":
        out["covers_travel"] = YES
    elif cov.get("airfare") == "none":
        out["covers_travel"] = NO
    return out
