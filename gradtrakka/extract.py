"""AI fact extraction for study opportunities.

The model reads the official page and returns facts, each with a sentence quoted from
the page. Every quote is then checked against the page text: a fact whose quote is not
on the page is downgraded to "not_stated". The funding label is computed afterwards by
`funding.label`, never by the model.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Protocol

import httpx

from .fingerprint import normalise
from . import funding as fundmod
from .funding import NOT_STATED, label

MAX_PAGE_CHARS = 15000
# 2 = itemised funding components and the fuller eligibility list (Phase 4).
# 3 = the statement's word limit and questions, for Trakka Coach (migration 0019).
# 4 = a quote must name the cost it proves ("fully funded" alone proves nothing), the
#     page's own "fully funded" claim is kept apart, and sources can add a funding page.
# 5 = the year of a deadline is never the model's guess, and a fee-payment date is not one.
# Pages read with an older version are read again, a few per run.
EXTRACTION_VERSION = 5
MIN_QUOTE_CHARS = 12

PROMPT = """You extract facts about a scholarship or study programme from its official web page.
Answer ONLY from the page text below. Do not use outside knowledge. If the page does not
say something, use "not_stated" or null.

For each funding fact, copy one sentence (or clause) from the page, word for word, as
evidence. If you cannot quote the page, the value must be "not_stated".

Rules:
- covers_tuition: "yes" if tuition fees are fully covered or waived, "partial" if only
  part of tuition (for example a 50% waiver or a fixed reduction), "no" if the page says
  students pay tuition, else "not_stated".
- covers_living: "yes" only if a monthly stipend, living allowance or salary is provided.
  A tuition waiver is NOT living support.
- covers_travel: "yes" only if flights, travel costs or a travel allowance are provided.
- deadline: the application deadline for the next intake as YYYY-MM-DD, with the quoted
  sentence in deadline_evidence. null if not stated or already past with no new date.
  Today is {today}. A date for paying fees or accepting an offer is not the deadline.

Return one JSON object with exactly these keys:
{{
  "is_opportunity": true or false (false if the page is not about a specific programme or scholarship),
  "covers_tuition": {{"value": "yes|partial|no|not_stated", "evidence": "quote or null"}},
  "covers_living":  {{"value": "yes|no|not_stated", "evidence": "quote or null"}},
  "covers_travel":  {{"value": "yes|no|not_stated", "evidence": "quote or null"}},
  "stipend_amount": number or null,
  "currency": "ISO code or null",
  "deadline": "YYYY-MM-DD or null",
  "deadline_evidence": "quote or null",
  "intake": "e.g. 2027 autumn, or null",
  "summary": "one plain sentence: what it is and who it is for",
  "funding_items": [
    {{"component": "tuition|stipend|accommodation|accommodation_allowance|airfare|domestic_travel|visa|health_insurance|research_allowance|books|installation_allowance|relocation_allowance|dependants_allowance|application_fee|other",
      "coverage": "full|partial|none",
      "amount": number or null, "currency": "ISO code or null",
      "frequency": "one_off|monthly|annual|per_term|total or null",
      "duration_months": number or null,
      "conditions": "short condition, e.g. 'only for the first year', or null",
      "evidence": "quote"}}
  ],
  "requirements": {{
    "nationalities":          {{"value": ["country names"] or null, "evidence": "quote or null"}},
    "excluded_nationalities": {{"value": ["country names"] or null, "evidence": "quote or null"}},
    "degree_levels":          {{"value": ["bachelor|master|phd"] or null, "evidence": "quote or null"}},
    "fields":                 {{"value": ["field of study"] or null, "evidence": "quote or null"}},
    "min_class":              {{"value": "first|upper_second|lower_second|third|pass" or null, "evidence": "quote or null"}},
    "min_gpa_percent":        {{"value": number or null, "evidence": "quote or null"}},
    "grad_year_min":          {{"value": number or null, "evidence": "quote or null"}},
    "grad_year_max":          {{"value": number or null, "evidence": "quote or null"}},
    "min_experience_months":  {{"value": number or null, "evidence": "quote or null"}},
    "max_experience_months":  {{"value": number or null, "evidence": "quote or null"}},
    "tests":                  {{"value": [{{"test": "IELTS|TOEFL|GRE|...", "min": number}}] or null, "evidence": "quote or null"}},
    "max_age":                {{"value": number or null, "evidence": "quote or null"}},
    "residence_countries":    {{"value": ["country names"] or null, "evidence": "quote or null"}},
    "min_cgpa":               {{"value": {{"cgpa": number, "scale": number or null}} or null, "evidence": "quote or null"}},
    "final_year_ok":          {{"value": true or false or null, "evidence": "quote or null"}},
    "nysc_required":          {{"value": true or false or null, "evidence": "quote or null"}},
    "excluded_prior_degrees": {{"value": ["master|phd"] or null, "evidence": "quote or null"}},
    "previous_award_excluded":{{"value": true or null, "evidence": "quote or null"}},
    "return_home_years":      {{"value": number or null, "evidence": "quote or null"}},
    "referees":               {{"value": number or null, "evidence": "quote or null"}},
    "documents":              {{"value": ["e.g. transcript, CV, personal statement"] or null, "evidence": "quote or null"}},
    "statement_word_limit":   {{"value": number or null, "evidence": "quote or null"}},
    "statement_prompts":      {{"value": ["each question the statement must answer"] or null, "evidence": "quote or null"}}
  }}
}}

Funding items: list every cost the page says the award pays (or explicitly does not pay),
one item per cost, each with a word-for-word quote. "Tuition fees waived" -> tuition full.
"50% tuition reduction" -> tuition partial. "Monthly allowance of EUR 1,400" -> stipend
full, amount 1400, currency EUR, frequency monthly. "Economy return flight" -> airfare full.
"A contribution to travel costs" -> airfare partial. "Students must pay their own
flights" -> airfare none. Put the amount only if the quote states it. Do not list costs the
page does not mention, and do not infer from the award's reputation. A general line such
as "this scholarship is fully funded" names no cost: it is not evidence for tuition,
living costs or travel. Quote the line that names the cost.

Requirements rules: only what the page states as a condition for applying or for the
scholarship. "Open to citizens of eligible countries" with a list -> nationalities is that
list. A UK 2:1 is "upper_second". "At least two years of work experience" ->
min_experience_months 24. "Applicants must be resident in Nigeria" -> residence_countries.
"Minimum CGPA of 3.5 on a 5-point scale" -> min_cgpa {{"cgpa": 3.5, "scale": 5}}. "GPA of
4.0 on the ECTS scale" or a GPA with no scale -> "scale": null; never guess the scale.
"Final-year students may apply" -> final_year_ok true; "must have graduated" -> false.
"Must have completed NYSC" -> nysc_required true. "Must not already hold a master's
degree" -> excluded_prior_degrees ["master"]. "Previous recipients are not eligible" ->
previous_award_excluded true. "Must return home for at least two years" ->
return_home_years 2. "A motivation letter of no more than 1,000 words" ->
statement_word_limit 1000 (convert "two pages" or characters only if the page gives words).
"In your statement, explain why you chose this programme and how it fits your career
plans" -> statement_prompts ["Why did you choose this programme?", "How does it fit your
career plans?"], with that sentence as evidence. Leave a requirement null when the page
does not state it.

Title: {title}
URL: {url}

Page text:
\"\"\"
{text}
\"\"\"
"""


class Extractor(Protocol):
    model: str

    def extract(self, title: str, url: str, text: str) -> dict: ...


# Tried in order after the configured model when Gemini is busy (429/503), times out,
# or does not know a model name (404). Lighter models are less often overloaded.
FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.8-flash")
RETRY_STATUS = {404, 429, 500, 503}


class GeminiExtractor:
    """Calls the Gemini API generateContent endpoint and asks for JSON output."""

    def __init__(self, api_key: str, model: str, client: httpx.Client | None = None,
                 fallbacks: tuple[str, ...] = FALLBACK_MODELS):
        self.models = [model] + [m for m in fallbacks if m != model]
        self.model = model  # the model that produced the last answer
        self.headers = {"x-goog-api-key": api_key.strip(), "Content-Type": "application/json"}
        self.http = client or httpx.Client(timeout=90)

    @staticmethod
    def _url(model: str) -> str:
        return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def extract(self, title: str, url: str, text: str) -> dict:
        prompt = PROMPT.format(today=date.today().isoformat(), title=title, url=url, text=text[:MAX_PAGE_CHARS])
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }
        last_error: Exception | None = None
        for model in self.models:
            try:
                resp = self.http.post(self._url(model), headers=self.headers, json=body)
            except httpx.TimeoutException as e:
                last_error = e
                continue
            if resp.status_code in RETRY_STATUS:
                last_error = httpx.HTTPStatusError(
                    f"Gemini {resp.status_code} for model {model}: {resp.text[:400]}",
                    request=resp.request, response=resp)
                continue
            if resp.status_code >= 400:
                # Gemini's error body names the problem (bad key, bad request); no key echoed.
                raise httpx.HTTPStatusError(
                    f"Gemini {resp.status_code} for model {model}: {resp.text[:400]}",
                    request=resp.request, response=resp)
            self.model = model
            parts = resp.json()["candidates"][0]["content"]["parts"]
            return parse_json("".join(p.get("text", "") for p in parts))
        raise last_error or RuntimeError("no Gemini model available")


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json(text: str) -> dict:
    text = _FENCE.sub("", text.strip())
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def _quoted(evidence: str | None, page_norm: str) -> bool:
    if not evidence:
        return False
    ev = normalise(evidence)
    return len(ev) >= MIN_QUOTE_CHARS and ev in page_norm


REQ_LIST = ("nationalities", "excluded_nationalities", "degree_levels", "fields",
            "residence_countries", "excluded_prior_degrees", "documents")
REQ_NUM = ("min_gpa_percent", "grad_year_min", "grad_year_max", "min_experience_months",
           "max_experience_months", "max_age", "return_home_years", "referees")
MAX_PROMPTS, MAX_PROMPT_CHARS = 8, 300
REQ_BOOL = ("final_year_ok", "nysc_required", "previous_award_excluded")
CGPA_SCALES = {4, 4.0, 5, 5.0, 7, 10, 20, 100}
CLASSES = {"first", "upper_second", "lower_second", "third", "pass"}
LEVELS = {"bachelor", "master", "phd"}


def verify_requirements(raw: dict | None, page_norm: str) -> dict:
    """Keep only requirements whose quote is on the page. Unknown stays out (= null)."""
    out: dict = {"evidence": []}
    if not isinstance(raw, dict):
        return out
    for key, item in raw.items():
        if not isinstance(item, dict) or item.get("value") in (None, [], ""):
            continue
        value, quote = item["value"], item.get("evidence")
        if not _quoted(quote, page_norm):
            continue
        if key in REQ_LIST and isinstance(value, list):
            vals = [str(v).strip().lower() for v in value if str(v).strip()][:60]
            if key in ("degree_levels", "excluded_prior_degrees"):
                vals = [v for v in vals if v in LEVELS]
            if key == "documents":
                vals = [v[:80] for v in vals][:20]
            if vals:
                out[key] = vals
        elif key == "statement_word_limit" and isinstance(value, (int, float)):
            if not 50 <= value <= 5000:
                continue
            out[key] = int(value)
        elif key == "statement_prompts" and isinstance(value, list):
            # Kept as written (not lower-cased): they are shown to the user and the coach.
            prompts = [" ".join(str(v).split())[:MAX_PROMPT_CHARS] for v in value if str(v).strip()]
            if not prompts:
                continue
            out[key] = prompts[:MAX_PROMPTS]
        elif key in REQ_NUM and isinstance(value, (int, float)) and value >= 0:
            out[key] = int(value) if key != "min_gpa_percent" else float(value)
        elif key == "min_class" and value in CLASSES:
            out[key] = value
        elif key in REQ_BOOL and isinstance(value, bool):
            if key == "previous_award_excluded" and not value:
                continue
            out[key] = value
        elif key == "min_cgpa" and isinstance(value, dict):
            cgpa, scale = value.get("cgpa"), value.get("scale")
            if not isinstance(cgpa, (int, float)) or cgpa <= 0:
                continue
            if scale is None:  # the page names no number: keep the bar, compare nothing
                if cgpa <= 20:
                    out["min_cgpa"] = float(cgpa)
                continue
            if not (isinstance(scale, (int, float)) and scale in CGPA_SCALES and cgpa <= scale):
                continue
            out["min_cgpa"], out["cgpa_scale"] = float(cgpa), float(scale)
        elif key == "tests" and isinstance(value, list):
            tests = [{"test": str(t["test"]).upper(), "min": t["min"]} for t in value
                     if isinstance(t, dict) and t.get("test")
                     and isinstance(t.get("min"), (int, float))]
            if tests:
                out[key] = tests
        else:
            continue
        out["evidence"].append({"fact": key, "quote": quote})
    return out


_YEAR = re.compile(r"\b20\d\d\b")
_SHORT_YEAR = re.compile(r"\d[/.-]\d{1,2}[/.-]\d\d\b")   # 15/01/27
_PAYMENT = re.compile(r"\bpa(?:y|ying|yments?|id)\b", re.I)
_OPENS = re.compile(r"\bopen(?:s|ed|ing)?\b", re.I)
_CLOSES = re.compile(r"\b(?:clos(?:e[sd]?|ing)|deadlines?|due|until|till|to|by|before|latest|last|end(?:s|ing)?)\b|[-\u2013\u2014]", re.I)
_APPLY = re.compile(r"\bappl(?:y|ying|ications?|icants?)\b", re.I)
JUST_CLOSED_DAYS = 180


def read_deadline(value, quote: str, page_text: str, today: date) -> tuple[str | None, str, str | None]:
    """(deadline, confidence, note) for a quoted deadline.

    Pages often say only "15 January". The model then has to pick a year and has picked
    long-gone ones, which closed open awards. So a year must be in the quote; without one
    the date is the next 15 January, marked as inferred ("estimated" on the site).
    """
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        return None, "unknown", "deadline not a valid date"
    if _PAYMENT.search(quote) and not _APPLY.search(quote):
        return None, "unknown", "deadline dropped: quote is about a payment"
    if _OPENS.search(quote) and not _CLOSES.search(quote):
        return None, "unknown", "deadline dropped: quote is about opening"
    years = {int(y) for y in _YEAR.findall(quote)}
    if day.year in years or _SHORT_YEAR.search(quote):
        return day.isoformat(), "stated", None
    if years:
        return None, "unknown", "deadline dropped: its year is not in the quote"
    age = (today - day).days
    # A round that closed lately, on a page that names that year, really is over.
    just_closed = 0 < age <= JUST_CLOSED_DAYS and str(day.year) in page_text
    if not just_closed and not -366 <= age <= 0:
        for year in (today.year, today.year + 1):
            try:
                day = day.replace(year=year)
            except ValueError:   # 29 February
                return None, "unknown", "deadline dropped: no year in the quote"
            if day >= today:
                break
    return day.isoformat(), "inferred", None


def verify(raw: dict, page_text: str, today: date | None = None) -> dict:
    """Turn the model's answer into checked facts plus the rule-based label."""
    page_norm = normalise(page_text)
    facts, evidence, notes = {}, [], []
    allowed = {"covers_tuition": {"yes", "partial", "no"},
               "covers_living": {"yes", "no"}, "covers_travel": {"yes", "no"}}
    for key, ok_values in allowed.items():
        item = raw.get(key) or {}
        value = item.get("value", NOT_STATED) if isinstance(item, dict) else NOT_STATED
        quote = item.get("evidence") if isinstance(item, dict) else None
        if value in ok_values and value != "no" and _quoted(quote, page_norm) \
                and not fundmod.names_cost(key, quote):
            notes.append(f"{key}={value} dropped: quote names no cost")
            facts[key] = NOT_STATED
            continue
        if value in ok_values and _quoted(quote, page_norm):
            facts[key] = value
            evidence.append({"fact": key, "value": value, "quote": quote})
        else:
            if value in ok_values:
                notes.append(f"{key}={value} dropped: quote not found on page")
            facts[key] = NOT_STATED

    # Itemised components: each quote checked; legacy facts the model left unstated are
    # filled from them, so the three-fact label and the itemised class agree.
    items = fundmod.verify_items(raw.get("funding_items"), lambda q: _quoted(q, page_norm))
    for key, value in fundmod.facts_from_components(items).items():
        if facts[key] == NOT_STATED:
            facts[key] = value
            quote = next(r["evidence_quote"] for r in items
                         if r["component"] == {"covers_tuition": "tuition", "covers_living": "stipend",
                                               "covers_travel": "airfare"}[key])
            evidence.append({"fact": key, "value": value, "quote": quote})

    claim = fundmod.full_funding_claim(page_text)
    if claim:   # the provider's own words, shown beside the strict label, never as it
        evidence.append({"fact": "funding_claim", "value": "fully_funded", "quote": claim})

    deadline, confidence = None, "unknown"
    if raw.get("deadline") and _quoted(raw.get("deadline_evidence"), page_norm):
        deadline, confidence, note = read_deadline(raw["deadline"], raw["deadline_evidence"],
                                                   page_text, today or date.today())
        if note:
            notes.append(note)
        if deadline:
            evidence.append({"fact": "deadline", "value": deadline,
                             "quote": raw["deadline_evidence"]})

    amount = raw.get("stipend_amount")
    stipend_quote = next((e["quote"] for e in evidence if e["fact"] == "covers_living"), None)
    if not fundmod.amount_in_quote(amount, stipend_quote or ""):
        stip = next((r for r in items if r["component"] == "stipend" and r["amount"]), None)
        amount = stip["amount"] if stip else None
        raw = raw | {"currency": stip["currency"] if stip else None}
    classification = fundmod.classify(facts["covers_tuition"], facts["covers_living"], facts["covers_travel"])
    if items:
        classification = fundmod.strictest(classification, fundmod.classify_components(items))
    funding_label = label(facts["covers_tuition"], facts["covers_living"], facts["covers_travel"])
    if funding_label == "fully_funded" and classification != "fully_funded":
        funding_label = "partial"   # e.g. flights only partly paid: never shown as fully funded
    return {
        "is_opportunity": raw.get("is_opportunity", True) is not False,
        "classification": classification,
        "covers_tuition": facts["covers_tuition"],
        "covers_living": facts["covers_living"],
        "covers_travel": facts["covers_travel"],
        "label": funding_label,
        "stipend_amount": amount if isinstance(amount, (int, float)) and facts["covers_living"] == "yes" else None,
        "currency": raw.get("currency") if facts["covers_living"] == "yes" else None,
        "deadline": deadline,
        "deadline_confidence": confidence,
        "intake": raw.get("intake"),
        "summary": (raw.get("summary") or "")[:300] or None,
        "evidence": evidence,
        "notes": notes,
        "requirements": verify_requirements(raw.get("requirements"), page_norm),
        "items": items,
        "extraction_version": EXTRACTION_VERSION,
    }
