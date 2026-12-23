"""Keyword rules that decide whether a job posting is an early-career fit for the profile.

Rules, not an LLM: a posting must look early-career, must not look senior, and must
touch at least one domain keyword (process, chemical, manufacturing, energy, ...).
"""
from __future__ import annotations

import re

from .fingerprint import normalise

EARLY_CAREER = [
    "graduate", "grad", "new grad", "trainee", "intern", "internship", "co op", "coop",
    "placement", "entry level", "early career", "junior", "apprentice", "apprenticeship",
    "associate engineer", "engineer i", "rotational", "rotation program", "fellowship",
    # Wording Nigerian employers use for the same thing
    "nysc", "corps member", "corps members", "corper", "youth corper", "siwes",
    "industrial training", "industrial attachment", "young graduate", "young graduates",
    "graduate programme", "graduate program", "management trainee", "executive trainee",
    "entry level", "fresh graduate", "fresh graduates", "school leaver",
]

SENIOR = [
    "senior", "sr", "staff", "principal", "lead", "director", "head of", "vp",
    "vice president", "manager", "chief", "expert", "engineer ii", "engineer iii",
    "phd intern",  # PhD-only internships rarely accept BSc holders
    # Seen in Nigerian titles on 19 Dec 2026: roles that always ask for years in post.
    "head", "supervisor", "business partner", "consultant", "consultancy",
    "cardiologist", "surgeon", "physician", "pharmacist in charge",
]

# Talent pools and calls for consultants, not openings a graduate can apply to.
NOT_A_JOB = ["talent network", "talent pool", "submit your cv", "expression of interest",
             "expressions of interest", "general application", "open application"]

# A posting that asks for this many years or fewer still counts as entry-level.
MAX_ENTRY_YEARS = 2

# "management trainee" contains "manager"-like wording but is early-career.
ALLOW_DESPITE_SENIOR = ["management trainee", "graduate management", "manager in training",
                        "junior consultant", "associate consultant", "graduate consultant",
                        "consultant intern", "consulting intern"]

DOMAIN = [
    "process", "chemical", "manufacturing", "production", "automation", "industrial",
    "energy", "materials", "mechanical", "plant", "operations", "quality", "r d",
    "research", "sustainability", "carbon", "battery", "hydrogen", "digital twin",
    "simulation", "modelling", "modeling", "controls", "reliability", "supply chain",
    "industry 4 0", "smart factory", "additive", "3d printing", "petroleum", "refinery",
]


def _has(text: str, words: list[str]) -> bool:
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in words)


def is_early_career(title: str) -> bool:
    t = normalise(title)
    if _has(t, ALLOW_DESPITE_SENIOR):
        return True
    return _has(t, EARLY_CAREER) and not _has(t, SENIOR)


def min_experience_years(description: str | None) -> int | None:
    """The smallest years-of-experience bar a description states, or None."""
    from .career_rules import read   # late import: career_rules is the one reader of these phrases
    req = read("", description) or {}
    months = req.get("min_experience_months")
    if months is None and req.get("max_experience_months") is not None:
        return 0   # "0-2 years": the range starts at none
    return None if months is None else months // 12


def level(title: str, description: str | None = None) -> str:
    """entry | unknown | mid | senior, from the title first, then the experience bar.

    Most Nigerian entry roles never say "graduate" or "junior" in the title ("Sales
    Executive", "Customer Service Officer", "Analyst"), so a title that is neither
    early-career nor senior is judged by the years of experience the posting asks for.
    """
    t = normalise(title)
    if _has(t, NOT_A_JOB):
        return "senior"   # never kept on the Nigeria rule (it isn't a role at all)
    if is_early_career(title):
        return "entry"
    if _has(normalise(title), SENIOR):
        return "senior"
    years = min_experience_years(description)
    if years is None:
        return "unknown"
    return "entry" if years <= MAX_ENTRY_YEARS else "mid"


def touches_domain(title: str, team: str | None = None, excerpt: str | None = None) -> bool:
    text = " ".join(normalise(x) for x in (title, team, excerpt) if x)
    return _has(text, DOMAIN)


def matches(title: str, team: str | None = None, excerpt: str | None = None) -> bool:
    return is_early_career(title) and touches_domain(title, team, excerpt)


def category_for(title: str) -> str:
    t = normalise(title)
    if _has(t, ["intern", "internship", "co op", "coop", "placement"]):
        return "internship"
    if _has(t, ["graduate", "grad", "trainee", "rotational", "apprentice", "apprenticeship"]):
        return "grad_trainee"
    return "early_career"


# ---------------------------------------------------------------------------
# Study tracker (scholarships, master's programmes, funded research posts)

STUDY = [
    "master", "masters", "msc", "m sc", "mres", "meng", "mphil", "mba", "postgraduate",
    "graduate school", "scholarship", "scholarships", "fellowship", "studentship",
    "funded", "funding", "grant", "bursary", "award", "erasmus mundus", "joint master",
    "research assistant", "research assistantship",
]
STUDY_EXCLUDE = ["postdoc", "postdoctoral", "professor", "lecturer", "undergraduate only",
                 "high school", "secondary school"]


def matches_study(title: str, excerpt: str | None = None, require_domain: bool = False) -> bool:
    text = " ".join(normalise(x) for x in (title, excerpt) if x)
    if not _has(text, STUDY) or _has(normalise(title), STUDY_EXCLUDE):
        return False
    return touches_domain(title, None, excerpt) if require_domain else True


def study_category_for(title: str) -> str:
    t = normalise(title)
    if _has(t, ["erasmus mundus", "joint master"]):
        return "erasmus_mundus"
    if _has(t, ["studentship", "research assistant", "research assistantship", "phd"]):
        return "research_post"
    if _has(t, ["scholarship", "scholarships", "fellowship", "bursary", "grant", "award"]):
        return "scholarship"
    if _has(t, ["master", "masters", "msc", "m sc", "mres", "meng", "mphil", "mba"]):
        return "msc"
    return "other"
