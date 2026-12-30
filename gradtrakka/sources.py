from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml

from .audience import LEVELS
from .models import Checked, Source

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "sources.yaml"


def _later(a: str | None, b: str | None) -> str | None:
    return max((x for x in (a, b) if x), default=None)


def next_deadline(value, today: date | None = None) -> str | None:
    """The hand-checked closing date to show. A page with several rounds lists them all in
    sources.yaml: the next one still to come counts, or the last once every round is over."""
    if not value:
        return None
    rounds = sorted(str(d) for d in (value if isinstance(value, list) else [value]))
    day = (today or date.today()).isoformat()
    return next((d for d in rounds if d >= day), rounds[-1])


def load_withdrawn(path: Path = DEFAULT_PATH) -> set[str]:
    """Slugs of dropped sources whose openings must leave the board as well."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return set(data.get("withdrawn") or ()) - set(data.get("sources") or {})


def load_checked(path: Path = DEFAULT_PATH) -> dict[str, Checked]:
    """Opening URL -> who it is for, for page sources with an `audience` and for single
    openings of a listing (`checked_openings`)."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    found = {cfg["url"]: cfg for cfg in (data.get("sources") or {}).values()
             if cfg.get("audience") and cfg.get("active", True) is not False}
    pages = set(found)
    found |= data.get("checked_openings") or {}
    out = {}
    for url, cfg in found.items():
        levels = tuple(cfg.get("audience") or ())
        if set(levels) - set(LEVELS):
            raise ValueError(f"{url}: audience must be one or both of {', '.join(LEVELS)}")
        out[url] = Checked(levels, cfg.get("audience_quote"),
                           next_deadline(cfg.get("deadline")) if url not in pages else None,
                           None if url in pages else cfg.get("country"),
                           " ".join(cfg["summary"].split()) if cfg.get("summary") else None)
    return out


def load_sources(path: Path = DEFAULT_PATH) -> list[Source]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    # A date set here re-baselines every career source once (their keep rule widened),
    # so postings that were there all along aren't announced as new.
    career_redo = str(data["career_rebaseline"]) if data.get("career_rebaseline") else None
    out = []
    for slug, cfg in (data.get("sources") or {}).items():
        if cfg.get("active", True) is False:
            continue
        out.append(Source(
            slug=slug, name=cfg["name"], kind=cfg["kind"], tracker=cfg["tracker"],
            url=cfg["url"], tier=cfg.get("tier", "hourly"), country=cfg.get("country"),
            board=cfg.get("board"), organisation=cfg.get("organisation"),
            category=cfg.get("category"), link_pattern=cfg.get("link_pattern"),
            link_keywords=tuple(cfg.get("link_keywords") or ()),
            require_domain=bool(cfg.get("require_domain", False)),
            locations=tuple(cfg.get("locations") or ()),
            org_type=cfg.get("org_type"), industry=cfg.get("industry"),
            sector=cfg.get("sector"), website=cfg.get("website"),
            priority=cfg.get("priority"), org_name=cfg.get("org_name"),
            hq_country=cfg.get("hq_country"), enrich=bool(cfg.get("enrich", False)),
            keep_all=bool(cfg.get("keep_all", False)), funding_url=cfg.get("funding_url"),
            deadline=next_deadline(cfg.get("deadline")),
            closed_until=str(cfg["closed_until"]) if cfg.get("closed_until") else None,
            closed_notice=cfg.get("closed_notice"), title_end=cfg.get("title_end"),
            rebaseline=_later(str(cfg["rebaseline"]) if cfg.get("rebaseline") else None,
                              career_redo if cfg["tracker"] == "career" else None),
        ))
    return out
