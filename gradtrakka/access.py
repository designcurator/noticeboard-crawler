"""Where a job can be done from, read from the posting text with rules (no LLM).

work_access values:
  relocation       relocation support or visa sponsorship is stated
  remote_open      remote, and open to worldwide / Africa / EMEA / Nigeria
  remote_limited   remote, but only inside some other region (e.g. "US only")
  restricted       citizens only, security clearance, no sponsorship, or must already
                   have the right to work there
  None             nothing stated either way
"""
from __future__ import annotations

import re

NG_PLACES = [
    "nigeria", "lagos", "abuja", "port harcourt", "ibadan", "kano", "enugu", "warri",
    "benin city", "kaduna", "abeokuta", "owerri", "uyo", "calabar", "ilorin", "jos",
    "onitsha", "asaba", "akure", "lekki", "ikeja", "victoria island", "yaba", "ikoyi",
]

# Country names and common place names to ISO codes, for locations an ATS gives as text.
PLACES = {
    "NG": NG_PLACES,
    "GH": ["ghana", "accra", "kumasi"],
    "KE": ["kenya", "nairobi", "mombasa"],
    "ZA": ["south africa", "johannesburg", "cape town", "pretoria", "durban"],
    "EG": ["egypt", "cairo"],
    "RW": ["rwanda", "kigali"],
    "GB": ["united kingdom", "uk", "england", "london", "manchester", "scotland", "edinburgh", "cambridge, uk", "oxford"],
    "US": ["united states", "usa", "u.s.", "remote - us", "new york", "san francisco", "california", "texas",
           "seattle", "boston", "los angeles", "hawthorne", "austin", "washington, dc", "denver", "chicago"],
    "CA": ["canada", "toronto", "vancouver", "montreal", "ottawa"],
    "DE": ["germany", "berlin", "munich", "hamburg", "frankfurt"],
    "NL": ["netherlands", "amsterdam", "rotterdam", "eindhoven"],
    "FR": ["france", "paris"],
    "IE": ["ireland", "dublin"],
    "SE": ["sweden", "stockholm"],
    "AE": ["united arab emirates", "dubai", "abu dhabi"],
    "IN": ["india", "bangalore", "bengaluru", "mumbai", "hyderabad", "pune"],
    "SG": ["singapore"],
    "AU": ["australia", "sydney", "melbourne"],
    "JP": ["japan", "tokyo"],
    "PL": ["poland", "warsaw"],
    "PT": ["portugal", "lisbon"],
    "ES": ["spain", "madrid", "barcelona"],
}

_RELOCATION = [
    r"relocation (?:assistance|support|package|allowance|bonus|is provided|provided|available)",
    r"(?:we|will) (?:help you )?relocate",
    r"help(?:ing)? (?:you )?(?:with )?relocat",
    r"visa sponsorship (?:is )?(?:available|provided|offered|possible)",
    r"(?:we|will|can|able to) sponsor (?:your |a |work )?(?:visa|work permit)",
    r"sponsorship (?:is )?available",
    r"open to (?:international|global) (?:candidates|applicants)",
]
_RESTRICTED = [
    r"u\.?s\.? citizen", r"united states citizen", r"us citizenship", r"u\.s\. person",
    r"\bitar\b", r"security clearance", r"active clearance", r"export control",
    r"(?:not|unable to|cannot|can't|won't|do not|does not) (?:offer |provide )?(?:visa )?sponsor",
    r"no (?:visa )?sponsorship", r"sponsorship (?:is )?not (?:available|provided|offered)",
    r"must (?:already )?(?:have|hold) (?:the )?(?:legal )?right to work",
    r"must be (?:legally )?(?:authori[sz]ed|eligible) to work in",
    r"(?:uk|british|eu|canadian|australian) citizens? only",
]
_REMOTE = r"\bremote\b|work from home|work from anywhere|fully distributed"
_REMOTE_OPEN = r"anywhere|worldwide|global(?:ly)?|africa|emea|nigeria|any (?:country|location)|all time ?zones"
_REMOTE_LIMITED = (r"remote[^.\n]{0,25}(?:us|u\.s\.|usa|united states|uk|canada|europe|eu|latam|apac)"
                   r"(?:[- ]only|[- ]based)?\b|(?:us|uk|eu)[- ]only|must (?:be based|reside|live) in")


def _any(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text) for p in patterns)


US_STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
                "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
CA_PROVINCES = set("AB BC MB NB NL NS NT NU ON PE QC SK YT".split())


def country_from_location(location: str | None) -> str | None:
    """ISO code for a free-text ATS location, or None when unclear or several."""
    if not location:
        return None
    t = f" {location.lower()} "
    hits = [code for code, names in PLACES.items()
            if any(re.search(rf"(?<![a-z]){re.escape(n)}(?![a-z])", t) for n in names)]
    if len(hits) == 1:
        return hits[0]
    if "NG" in hits:
        return "NG"
    if not hits:
        # "Somerville, MA" or "Toronto, ON": a trailing state or province code.
        m = re.search(r",\s*([A-Z]{2})\s*$", location.strip())
        if m and m.group(1) in US_STATES:
            return "US"
        if m and m.group(1) in CA_PROVINCES:
            return "CA"
    return None


def work_access(text: str | None, location: str | None = None,
                workplace: str | None = None) -> str | None:
    t = " ".join(x for x in (location, workplace, text) if x).lower()
    if not t.strip():
        return None
    # Restrictions first: "we are unable to sponsor visas" must not read as sponsorship.
    if _any(_RESTRICTED, t):
        return "restricted"
    if _any(_RELOCATION, t):
        return "relocation"
    remote = bool(re.search(_REMOTE, t)) or (workplace or "").lower() == "remote"
    if remote and re.search(_REMOTE_OPEN, t) and not re.search(_REMOTE_LIMITED, t):
        return "remote_open"
    if remote and re.search(_REMOTE_LIMITED, t):
        return "remote_limited"
    return None
