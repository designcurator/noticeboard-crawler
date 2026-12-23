from __future__ import annotations

from pathlib import Path

import yaml

from .models import Source

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "sources.yaml"


def _later(a: str | None, b: str | None) -> str | None:
    return max((x for x in (a, b) if x), default=None)


def load_withdrawn(path: Path = DEFAULT_PATH) -> set[str]:
    """Slugs of dropped sources whose openings must leave the board as well."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return set(data.get("withdrawn") or ()) - set(data.get("sources") or {})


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
            deadline=str(cfg["deadline"]) if cfg.get("deadline") else None,
            closed_until=str(cfg["closed_until"]) if cfg.get("closed_until") else None,
            closed_notice=cfg.get("closed_notice"),
            rebaseline=_later(str(cfg["rebaseline"]) if cfg.get("rebaseline") else None,
                              career_redo if cfg["tracker"] == "career" else None),
        ))
    return out
