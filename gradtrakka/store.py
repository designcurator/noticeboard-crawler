"""Persistence. SupabaseStore talks to PostgREST; MemoryStore backs tests and --dry-run."""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Protocol

import httpx

from . import funding as fundmod
from .models import FetchResult, Opportunity, Source
from .normalise import MAX_DESCRIPTION, TRACKED, snapshot, snapshot_hash, text_hash


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store(Protocol):
    def ensure_source(self, src: Source) -> dict: ...
    def known(self, source_id: str) -> dict[str, dict]: ...
    def insert_new(self, source_id: str, opps: list[Opportunity]) -> list[dict]: ...
    def touch(self, ids: list[str]) -> None: ...
    def close(self, ids: list[str]) -> None: ...
    def add_events(self, events: list[dict]) -> None: ...
    def record_check(self, source_row: dict, result: FetchResult, items_new: int) -> int: ...
    def update_hash(self, opp_id: str, content_hash: str) -> None: ...
    def set_posted(self, opp_id: str, posted_at: str) -> None: ...
    def reset_funding(self, opp_id: str) -> None: ...
    def needing_extraction(self, limit: int) -> list[dict]: ...
    def careers_needing_requirements(self, limit: int) -> list[dict]: ...
    def save_requirements(self, rows: list[dict]) -> None: ...
    def save_extraction(self, opp_id: str, facts: dict, model: str) -> None: ...
    def unalerted_new(self) -> list[dict]: ...
    def mark_alerted(self, event_ids: list[int]) -> None: ...
    def reopen(self, ids: list[str]) -> None: ...
    def open_with_deadline_by(self, day: str) -> list[dict]: ...
    def event_ids_with_kind(self, opp_ids: list[str], kind: str) -> set[str]: ...
    # Migration 0009 (v2). A store whose database lacks it reports v2 = False and the
    # run skips these, so the worker keeps working before the SQL is applied.
    v2: bool
    def ids_for_fingerprints(self, fps: list[str]) -> dict[str, str]: ...
    def update_fields(self, opp_id: str, patch: dict) -> None: ...
    def add_versions(self, rows: list[dict]) -> None: ...
    def save_content(self, rows: list[dict]) -> None: ...
    def record_sightings(self, source_id: str, rows: list[dict]) -> None: ...
    def schedule(self) -> dict[str, dict]: ...
    def last_check_at(self) -> str | None: ...
    def retire_missing(self, active: set[str]) -> int: ...
    def withdraw(self, slugs: set[str]) -> int: ...
    # Migration 0027. False until its SQL has been run; the run then skips the audience pass.
    audiences: bool
    def needing_audience(self, limit: int) -> list[dict]: ...
    def by_urls(self, urls: list[str]) -> list[dict]: ...
    def save_audiences(self, rows: list[dict]) -> None: ...


def withdrawn_patch(row: dict) -> dict:
    """Takes an opening off the board without deleting it (someone may have saved it).

    Not relevant = in no feed, search or notification. The fingerprint is freed so that the
    same job read from the employer's own site is stored as a new opening, with its own link.
    """
    return {"status": "closed", "relevant": False, "fingerprint": f"withdrawn:{row['id']}"}


def _opp_row(source_id: str, o: Opportunity, v2: bool = False,
             organisation_id: str | None = None) -> dict:
    row = {
        "tracker": o.tracker, "category": o.category, "title": o.title,
        "organisation": o.organisation, "country": o.country, "location": o.location,
        "url": o.url, "source_id": source_id, "external_id": o.external_id,
        "fingerprint": o.fingerprint, "excerpt": o.excerpt, "status": "open",
        "content_hash": o.content_hash,
        "work_access": o.work_access,
        "posted_at": o.posted_at,
        "deadline": o.deadline,
        "deadline_confidence": "stated" if o.deadline else None,
    }
    if v2:
        snap = snapshot(o)
        row |= {k: snap[k] for k in TRACKED if k != "title"} | {
            "organisation_id": organisation_id, "subtype": o.subtype,
            "discovery": o.discovery, "snapshot_hash": snapshot_hash(snap), "version": 1,
        }
    return row


# Scheduling (0009). Intervals come from the source row, else from its tier.
TIER_MINUTES = {"fast": 30, "hourly": 60, "6h": 360, "daily": 1440}
TIER_PRIORITY = {"fast": "high", "hourly": "high", "6h": "standard", "daily": "low"}
MAX_BACKOFF_MINUTES = 1440
ATS_KINDS = {"greenhouse", "lever", "workday", "workable", "bamboohr", "recruitee", "ashby",
             "breezy", "smartrecruiters", "seamlesshiring"}


def slugify(text: str) -> str:
    """'Nestlé Nigeria' -> 'nestle-nigeria'."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:80] or "org"


def organisation_row(src: Source) -> dict:
    """What the source config says about who runs it. Unknown fields are left out so an
    upsert never blanks what someone filled in by hand."""
    name = src.org_name or src.organisation or src.name
    row = {"slug": slugify(name), "name": name,
           "org_type": src.org_type or ("company" if src.tracker == "career" else "scholarship_body"),
           "country": src.hq_country or src.country, "industry": src.industry, "sector": src.sector,
           "website": src.website,
           "ats_provider": src.kind if src.kind in ATS_KINDS else None,
           "ats_board": src.board if src.kind in ATS_KINDS else None,
           "careers_url": src.url if src.tracker == "career" else None}
    return {k: v for k, v in row.items() if v is not None}


def single_organisation(src: Source) -> bool:
    """A job board or a programme page belongs to one organisation; a listing does not."""
    if src.kind == "workable_jobs":   # listings from many employers
        return False
    return src.tracker == "career" or src.kind in ("page", "tchooz")


def health_patch(row: dict, result: FetchResult, items_new: int, duration_ms: int | None,
                 now: datetime | None = None) -> dict:
    """Source health and next due time after a check (0009 columns)."""
    now = now or datetime.now(timezone.utc)
    ok = result.status != "error"
    fails = 0 if ok else row.get("fail_count", 0) + 1
    minutes = row.get("interval_minutes") or TIER_MINUTES.get(row.get("source_tier") or row.get("tier") or "", 60)
    if not ok:   # back off: 2x, 4x, 8x, 16x the interval, at most a day
        minutes = min(minutes * 2 ** min(fails, 4), MAX_BACKOFF_MINUTES)
    retry = (result.error or "")
    m = re.search(r"retry after (\d+)s", retry)
    if m:
        minutes = max(minutes, int(m.group(1)) // 60 + 1)
    patch = {"last_attempt_at": now.isoformat(),
             "next_check_at": (now + timedelta(minutes=minutes)).isoformat(),
             "health": "healthy" if ok else ("failing" if fails >= 3 else "degraded")}
    if ok:
        patch["last_success_at"] = now.isoformat()
        if needs_baseline(row) and result.status == "ok":
            patch["baseline_at"] = now.isoformat()
    if items_new:
        patch["last_new_at"] = now.isoformat()
    if duration_ms is not None:
        prev = row.get("avg_response_ms")
        patch["avg_response_ms"] = int(duration_ms if prev is None else 0.7 * prev + 0.3 * duration_ms)
    return patch


def needs_baseline(row: dict) -> bool:
    """True when this crawl of the source is a baseline: its first, or the first after
    sources.yaml set `rebaseline` to a later date (its scope widened, so what it finds
    now is mostly old, not news)."""
    done = row.get("baseline_at")
    redo = row.get("rebaseline")
    return not done or bool(redo and str(done)[:10] < redo)


# Columns added by later migrations. If the database hasn't had that migration yet,
# rows are stored without them instead of failing the run.
OPTIONAL_COLUMNS = ("work_access", "posted_at")


ALERT_KINDS = ("new", "page_changed", "deadline_soon")


def alert_ready(opp: dict, funding_label: str | None) -> bool:
    """Study items wait for fact extraction so the alert can show the funding label."""
    if opp.get("relevant") is False:
        return False
    return opp.get("tracker") != "study" or funding_label is not None


def _funding_row(opp_id: str, f: dict, model: str, comps: list[dict] | None = None,
                 v3: bool = True) -> dict:
    row = {"opportunity_id": opp_id, "covers_tuition": f["covers_tuition"],
           "covers_living": f["covers_living"], "covers_travel": f["covers_travel"],
           "stipend_amount": f["stipend_amount"], "currency": f["currency"],
           "label": f["label"], "evidence": f["evidence"], "notes": f["notes"],
           "model": model, "updated_at": now_iso()}
    if comps is not None:
        row |= {"classification": f.get("classification") or fundmod.classify(
                    f["covers_tuition"], f["covers_living"], f["covers_travel"]),
                "completeness": fundmod.completeness(comps),
                "uncovered": fundmod.uncovered(comps)}
    if v3:
        row["extraction_version"] = f.get("extraction_version") or 1
    return row


def _deadline_change(opp_id: str, old: str | None, new: str | None, version: int) -> tuple[dict, dict] | None:
    """An event and a version row when re-reading a page moved its deadline."""
    if not old or not new or old == new:
        return None
    event = {"opportunity_id": opp_id, "kind": "deadline_changed", "old_value": old, "new_value": new}
    ver = {"opportunity_id": opp_id, "version": version + 1, "snapshot": {"deadline": new},
           "changed_fields": ["deadline"], "previous": {"deadline": old}}
    return event, ver


REQ_KEYS = ("nationalities", "excluded_nationalities", "degree_levels", "fields", "min_class",
            "min_gpa_percent", "grad_year_min", "grad_year_max", "min_experience_months",
            "max_experience_months", "tests", "max_age")
# Migration 0011 (Phase 4).
REQ_KEYS_V3 = ("residence_countries", "min_cgpa", "cgpa_scale", "final_year_ok", "nysc_required",
               "excluded_prior_degrees", "previous_award_excluded", "return_home_years",
               "referees", "documents")
# Migration 0019 (Trakka Coach).
REQ_KEYS_V4 = ("statement_word_limit", "statement_prompts")
REEXTRACT_PER_RUN = 3   # pages read before itemised funding, read again a few per run


def _requirements_row(opp_id: str, f: dict, model: str, v3: bool = True,
                      v4: bool = True) -> dict | None:
    req = f.get("requirements") or {}
    if not req.get("evidence"):
        return None
    keys = REQ_KEYS + (REQ_KEYS_V3 if v3 else ()) + (REQ_KEYS_V4 if v3 and v4 else ())
    row = {k: req.get(k) for k in keys}
    # Don't store the evidence for facts the table can't hold yet.
    req = req | {"evidence": [e for e in req["evidence"] if e["fact"] in keys]}
    for k in ("excluded_nationalities", "fields", "excluded_prior_degrees", "documents", "tests",
              "statement_prompts"):
        if k in row:
            row[k] = row[k] or []
    return row | {"opportunity_id": opp_id, "evidence": req["evidence"], "model": model,
                  "updated_at": now_iso()}


def _opp_patch(f: dict) -> dict:
    patch = {"summary": f["summary"], "intake": f["intake"], "relevant": f["is_opportunity"],
             "deadline_confidence": f["deadline_confidence"]}
    if f["deadline"]:
        patch["deadline"] = f["deadline"]
    return patch


AUDIENCE_KEYS = ("audience_stated", "audience_inferred", "audience_quote", "audience_rules")


class MemoryStore:
    """In-memory store for tests and --dry-run. Behaves like a migrated (0009) database.

    baselined=True treats every source as one we already watch (its first crawl happened
    before), so new openings count as published; False starts each source fresh.
    """
    v2 = True
    audiences = True

    def __init__(self, baselined: bool = False) -> None:
        self.baselined = baselined
        self.sources: dict[str, dict] = {}
        self.orgs: dict[str, dict] = {}            # slug -> row
        self.opps: dict[str, dict] = {}          # id -> row
        self.events: list[dict] = []
        self.checks: list[dict] = []
        self.funding: dict[str, dict] = {}
        self.components: dict[str, list[dict]] = {}
        self.requirements: dict[str, dict] = {}
        self.versions: list[dict] = []
        self.content: dict[str, dict] = {}
        self.sightings: dict[tuple[str, str], dict] = {}
        self._n = 0

    def _id(self) -> str:
        self._n += 1
        return f"id{self._n}"

    def ensure_source(self, src: Source) -> dict:
        row = self.sources.setdefault(src.slug, {
            "id": self._id(), "etag": None, "fail_count": 0, "organisation_id": None,
            "baseline_at": "before" if self.baselined else None, "interval_minutes": None})
        row.update(slug=src.slug, name=src.name, tier=src.tier)
        if row["organisation_id"] is None:
            org = organisation_row(src)
            stored = self.orgs.setdefault(org["slug"], {"id": self._id()})
            stored.update(org)
            row["organisation_id"] = stored["id"]
        row["single_org"] = single_organisation(src)
        return row

    def last_check_at(self) -> str | None:
        return max((c["started_at"] for c in self.checks if c.get("started_at")), default=None)

    def retire_missing(self, active: set[str]) -> int:
        n = 0
        for slug, r in self.sources.items():
            if slug not in active and r.get("active", True):
                r["active"], r["health"] = False, "disabled"
                n += 1
        return n

    def withdraw(self, slugs: set[str]) -> int:
        ids = {r["id"] for slug, r in self.sources.items() if slug in slugs}
        rows = [r for r in self.opps.values()
                if r["source_id"] in ids and r.get("relevant", True)]
        for r in rows:
            r.update(withdrawn_patch(r))
        return len(rows)

    def schedule(self) -> dict[str, dict]:
        """slug -> {next_check_at, paused} for every source the database knows."""
        return {slug: {"next_check_at": r.get("next_check_at"), "paused": r.get("paused", False)}
                for slug, r in self.sources.items()}

    def known(self, source_id: str) -> dict[str, dict]:
        sighted = {oid for (sid, oid) in self.sightings if sid == source_id}
        return {r["fingerprint"]: r | {"own": r["source_id"] == source_id}
                for r in self.opps.values() if r["source_id"] == source_id or r["id"] in sighted}

    def insert_new(self, source_id: str, opps: list[Opportunity],
                   organisation_id: str | None = None) -> list[dict]:
        taken = {r["fingerprint"] for r in self.opps.values()}
        out = []
        for o in opps:
            if o.fingerprint in taken:
                continue  # same opening already stored from another source
            row = _opp_row(source_id, o, True, organisation_id) | {
                "id": self._id(), "first_seen_at": now_iso()}
            self.opps[row["id"]] = row
            taken.add(o.fingerprint)
            out.append(row)
        return out

    def ids_for_fingerprints(self, fps: list[str]) -> dict[str, str]:
        want = set(fps)
        return {r["fingerprint"]: r["id"] for r in self.opps.values() if r["fingerprint"] in want}

    def update_fields(self, opp_id: str, patch: dict) -> None:
        self.opps[opp_id].update(patch)

    def add_versions(self, rows: list[dict]) -> None:
        self.versions.extend(rows)

    def save_content(self, rows: list[dict]) -> None:
        for r in rows:
            self.content[r["opportunity_id"]] = r

    def record_sightings(self, source_id: str, rows: list[dict]) -> None:
        for r in rows:
            key = (source_id, r["opportunity_id"])
            first = self.sightings.get(key, {}).get("first_seen_at", now_iso())
            self.sightings[key] = r | {"source_id": source_id, "first_seen_at": first,
                                       "last_seen_at": now_iso()}

    def touch(self, ids: list[str]) -> None:
        for i in ids:
            self.opps[i]["last_seen_at"] = now_iso()

    def reopen(self, ids: list[str]) -> None:
        for i in ids:
            self.opps[i]["status"] = "open"

    def open_with_deadline_by(self, day: str) -> list[dict]:
        return [r for r in self.opps.values()
                if r["status"] == "open" and r.get("deadline") and r["deadline"] <= day]

    def event_ids_with_kind(self, opp_ids: list[str], kind: str) -> set[str]:
        return {e["opportunity_id"] for e in self.events
                if e["kind"] == kind and e["opportunity_id"] in opp_ids}

    def close(self, ids: list[str]) -> None:
        for i in ids:
            self.opps[i]["status"] = "closed"

    def add_events(self, events: list[dict]) -> None:
        for e in events:
            self.events.append(e | {"id": len(self.events) + 1, "alerted_at": None})

    def record_check(self, source_row: dict, result: FetchResult, items_new: int,
                     items_updated: int = 0, duration_ms: int | None = None) -> int:
        self.checks.append({"source": source_row["slug"], "status": result.status,
                            "started_at": now_iso(),
                            "items_found": len(result.items), "items_new": items_new,
                            "items_updated": items_updated, "error": result.error,
                            "duration_ms": duration_ms})
        source_row.update(health_patch(source_row, result, items_new, duration_ms))
        source_row["fail_count"] = source_row["fail_count"] + 1 if result.status == "error" else 0
        if result.etag:
            source_row["etag"] = result.etag
        return source_row["fail_count"]

    def update_hash(self, opp_id: str, content_hash: str) -> None:
        self.opps[opp_id]["content_hash"] = content_hash

    def set_posted(self, opp_id: str, posted_at: str) -> None:
        self.opps[opp_id]["posted_at"] = posted_at

    def reset_funding(self, opp_id: str) -> None:
        self.funding.pop(opp_id, None)
        self.components.pop(opp_id, None)

    def needing_extraction(self, limit: int) -> list[dict]:
        from .extract import EXTRACTION_VERSION
        rows = [r for r in self.opps.values()
                if r["tracker"] == "study" and r["status"] == "open" and r["id"] not in self.funding]
        old = [r for r in self.opps.values()
               if r["tracker"] == "study" and r["status"] == "open" and r["id"] in self.funding
               and self.funding[r["id"]].get("extraction_version", 1) < EXTRACTION_VERSION]
        return rows[:limit] + old[:REEXTRACT_PER_RUN]

    def careers_needing_requirements(self, limit: int) -> list[dict]:
        rows = [{"id": r["id"], "title": r["title"],
                 "description": (self.content.get(r["id"]) or {}).get("description")}
                for r in self.opps.values()
                if r["tracker"] == "career" and r["status"] == "open" and r["id"] not in self.requirements
                and r["id"] in self.content]
        return rows[:limit]

    def save_requirements(self, rows: list[dict]) -> None:
        for r in rows:
            self.requirements[r["opportunity_id"]] = r

    def save_extraction(self, opp_id: str, facts: dict, model: str, url: str | None = None,
                        old_deadline: str | None = None, version: int = 0) -> None:
        comps = fundmod.components(facts, url, model)
        if not facts.get("extraction_version"):
            facts = facts | {"extraction_version": 1}
        self.funding[opp_id] = _funding_row(opp_id, facts, model, comps)
        self.components[opp_id] = comps
        self.opps[opp_id].update(_opp_patch(facts) | {"audience_rules": None})
        req = _requirements_row(opp_id, facts, model)
        if req:
            self.requirements[opp_id] = req
        change = _deadline_change(opp_id, old_deadline, facts.get("deadline"), version)
        if change:
            self.add_events([change[0]])
            self.add_versions([change[1]])
            self.opps[opp_id]["version"] = version + 1

    def unalerted_new(self) -> list[dict]:
        out = []
        for e in self.events:
            if e["kind"] not in ALERT_KINDS or e["alerted_at"] is not None:
                continue
            opp = self.opps[e["opportunity_id"]]
            label = (self.funding.get(opp["id"]) or {}).get("label")
            if alert_ready(opp, label):
                out.append(e | {"opportunity": opp | {"funding_label": label}})
        return out

    def mark_alerted(self, event_ids: list[int]) -> None:
        for e in self.events:
            if e["id"] in event_ids:
                e["alerted_at"] = now_iso()

    def needing_audience(self, limit: int) -> list[dict]:
        rows = [r | {"description": (self.content.get(r["id"]) or {}).get("description")}
                for r in self.opps.values() if r["status"] == "open" and r.get("audience_rules") is None]
        return rows[:limit]

    def by_urls(self, urls: list[str]) -> list[dict]:
        return [dict(r) for r in self.opps.values() if r["url"] in urls]

    def save_audiences(self, rows: list[dict]) -> None:
        for r in rows:
            self.opps[r["id"]].update({k: r[k] for k in AUDIENCE_KEYS})


KNOWN_COLUMNS = "id,fingerprint,status,content_hash,deadline,relevant"
KNOWN_V2 = ("source_id,external_id,snapshot_hash,version," + ",".join(TRACKED))



def _component_rows(opp_id: str, comps: list[dict]) -> list[dict]:
    """Funding rows ready for one batch insert. PostgREST refuses a batch whose rows have
    different keys ("All object keys must match"), and an upsert can't touch the same
    component twice, so keys are made uniform and the first row per component is kept."""
    seen: dict[str, dict] = {}
    for c in comps:
        seen.setdefault(c.get("component"), c)
    rows = [c | {"opportunity_id": opp_id, "updated_at": now_iso()} for c in seen.values()]
    keys = sorted({k for r in rows for k in r})
    return [{k: r.get(k) for k in keys} for r in rows]

class SupabaseStore:
    def __init__(self, url: str, service_key: str, client: httpx.Client | None = None,
                 v2: bool | None = None):
        url, service_key = url.strip(), service_key.strip()
        self.base = url.rstrip("/") + "/rest/v1"
        self.http = client or httpx.Client(timeout=30)
        self.headers = {"apikey": service_key, "Content-Type": "application/json"}
        # New-style keys (sb_secret_...) go on the apikey header only. Legacy
        # service_role keys are JWTs (start with "eyJ") and also need Bearer.
        if service_key.startswith("eyJ"):
            self.headers["Authorization"] = f"Bearer {service_key}"
        self._v2 = v2

    @property
    def v3(self) -> bool:
        """True once migration 0011 is applied (checked once per run)."""
        if getattr(self, "_v3", None) is None:
            resp = self.http.get(f"{self.base}/grading_scales",
                                 params={"select": "scale", "limit": "1"}, headers=self.headers)
            self._v3 = resp.status_code == 200
        return self._v3

    @property
    def v4(self) -> bool:
        """True once migration 0019 is applied (checked once per run)."""
        if getattr(self, "_v4", None) is None:
            resp = self.http.get(f"{self.base}/opportunity_requirements",
                                 params={"select": "statement_word_limit", "limit": "1"},
                                 headers=self.headers)
            self._v4 = resp.status_code == 200
        return self._v4

    @property
    def audiences(self) -> bool:
        """True once migration 0027 is applied (checked once per run)."""
        if getattr(self, "_audiences", None) is None:
            resp = self.http.get(f"{self.base}/opportunities",
                                 params={"select": "audience_rules", "limit": "1"}, headers=self.headers)
            self._audiences = resp.status_code == 200
        return self._audiences

    @property
    def v2(self) -> bool:
        """True once migration 0009 is applied (checked once per run)."""
        if self._v2 is None:
            resp = self.http.get(f"{self.base}/opportunity_versions",
                                 params={"select": "id", "limit": "1"}, headers=self.headers)
            self._v2 = resp.status_code == 200
        return self._v2

    def _req(self, method: str, path: str, *, params=None, json=None, prefer=None):
        headers = dict(self.headers)
        if prefer:
            headers["Prefer"] = prefer
        resp = self.http.request(method, f"{self.base}/{path}", params=params,
                                 json=json, headers=headers)
        if resp.status_code >= 400:
            # Supabase error bodies say why (bad key, missing grant) and never echo the key.
            raise httpx.HTTPStatusError(
                f"Supabase {resp.status_code} on {method} /{path.split('?')[0]}: {resp.text[:300]}",
                request=resp.request, response=resp)
        return resp.json() if resp.content else None

    @staticmethod
    def _in(ids) -> str:
        return "in.(" + ",".join(str(i) for i in ids) + ")"

    def ensure_source(self, src: Source) -> dict:
        body = {"slug": src.slug, "name": src.name, "kind": src.kind, "tracker": src.tracker,
                "url": src.url, "country": src.country, "tier": src.tier, "active": True}
        if self.v2 and src.priority:
            body["priority"] = src.priority
        try:
            rows = self._req("POST", "sources", params={"on_conflict": "slug"}, json=body,
                             prefer="resolution=merge-duplicates,return=representation")
        except httpx.HTTPStatusError as exc:
            if "source_kind" not in str(exc) and "tier" not in str(exc):
                raise
            # Database not migrated to 0007 yet: record it as a generic API source.
            body |= {"kind": "api", "tier": "hourly"}
            rows = self._req("POST", "sources", params={"on_conflict": "slug"}, json=body,
                             prefer="resolution=merge-duplicates,return=representation")
        row = rows[0]
        if self.v2:
            if not row.get("organisation_id"):
                org = self._req("POST", "organisations", params={"on_conflict": "slug"},
                                json=organisation_row(src),
                                prefer="resolution=merge-duplicates,return=representation")
                row["organisation_id"] = org[0]["id"]
                self._req("PATCH", "sources", params={"id": f"eq.{row['id']}"},
                          json={"organisation_id": row["organisation_id"]})
            row["single_org"] = single_organisation(src)
        return row

    def last_check_at(self) -> str | None:
        rows = self._req("GET", "source_checks", params={
            "select": "started_at", "order": "started_at.desc", "limit": "1"})
        return rows[0]["started_at"] if rows else None

    def retire_missing(self, active: set[str]) -> int:
        """Sources removed from sources.yaml (or set active: false) stop counting as failing:
        mark them turned off so health pages and alerts ignore them."""
        if not active:
            return 0   # never retire everything because the file failed to load
        rows = self._req("GET", "sources", params={"select": "slug", "active": "eq.true"}) or []
        gone = [r["slug"] for r in rows if r["slug"] not in active]
        if not gone:
            return 0
        patch = {"active": False} | ({"health": "disabled"} if self.v2 else {})
        self._req("PATCH", "sources", params={"slug": self._in(gone)}, json=patch)
        return len(gone)

    def withdraw(self, slugs: set[str]) -> int:
        if not slugs:
            return 0
        sources = self._req("GET", "sources", params={"slug": self._in(sorted(slugs)), "select": "id"})
        if not sources:
            return 0
        n = 0
        while True:   # PostgREST caps a page, and each pass shrinks what is left
            rows = self._req("GET", "opportunities", params={
                "source_id": self._in([r["id"] for r in sources]), "relevant": "is.true",
                "select": "id", "limit": "500"})
            for r in rows or []:
                self.update_fields(r["id"], withdrawn_patch(r))
            n += len(rows or [])
            if len(rows or []) < 500:
                return n

    def schedule(self) -> dict[str, dict]:
        """slug -> {next_check_at, paused}. Before 0009 nothing is recorded: all are due."""
        if not self.v2:
            return {}
        rows = self._req("GET", "sources", params={"select": "slug,next_check_at,paused"})
        return {r["slug"]: r for r in rows or []}

    def known(self, source_id: str) -> dict[str, dict]:
        if self.v2:
            cols = f"{KNOWN_COLUMNS},posted_at,{KNOWN_V2}"
            rows = self._req("GET", "opportunities", params={
                "source_id": f"eq.{source_id}", "select": cols})
            # Openings first stored from another source but also listed here.
            seen = self._req("GET", "opportunity_sightings", params={
                "source_id": f"eq.{source_id}", "select": "opportunity_id"})
            mine = {r["id"] for r in rows}
            other = [s["opportunity_id"] for s in seen if s["opportunity_id"] not in mine]
            for i in range(0, len(other), 100):
                rows += self._req("GET", "opportunities", params={
                    "id": self._in(other[i:i + 100]), "select": cols})
            return {r["fingerprint"]: r | {"own": r.get("source_id") == source_id} for r in rows}
        try:
            rows = self._req("GET", "opportunities", params={
                "source_id": f"eq.{source_id}", "select": KNOWN_COLUMNS + ",posted_at"})
        except httpx.HTTPStatusError as exc:
            if "posted_at" not in str(exc):
                raise
            # Not migrated yet: rows come back without posted_at, so nothing is backfilled.
            rows = self._req("GET", "opportunities", params={
                "source_id": f"eq.{source_id}", "select": KNOWN_COLUMNS})
        return {r["fingerprint"]: r for r in rows}

    def insert_new(self, source_id: str, opps: list[Opportunity],
                   organisation_id: str | None = None) -> list[dict]:
        if not opps:
            return []
        rows = [_opp_row(source_id, o, self.v2, organisation_id) for o in opps]
        while True:
            try:
                return self._req("POST", "opportunities", params={"on_conflict": "fingerprint"},
                                 json=rows, prefer="resolution=ignore-duplicates,return=representation")
            except httpx.HTTPStatusError as exc:
                missing = [c for c in OPTIONAL_COLUMNS if c in str(exc) and c in rows[0]]
                if not missing:
                    raise
                for r in rows:
                    r.pop(missing[0], None)

    def ids_for_fingerprints(self, fps: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for i in range(0, len(fps), 50):
            rows = self._req("GET", "opportunities", params={
                "fingerprint": self._in(fps[i:i + 50]), "select": "id,fingerprint"})
            out |= {r["fingerprint"]: r["id"] for r in rows}
        return out

    def update_fields(self, opp_id: str, patch: dict) -> None:
        self._req("PATCH", "opportunities", params={"id": f"eq.{opp_id}"}, json=patch)

    def add_versions(self, rows: list[dict]) -> None:
        if rows:
            self._req("POST", "opportunity_versions", params={"on_conflict": "opportunity_id,version"},
                      json=rows, prefer="resolution=ignore-duplicates")

    def save_content(self, rows: list[dict]) -> None:
        if rows:
            self._req("POST", "opportunity_content", params={"on_conflict": "opportunity_id"},
                      json=rows, prefer="resolution=merge-duplicates")

    def record_sightings(self, source_id: str, rows: list[dict]) -> None:
        # first_seen_at is left out so the database default keeps the first value on update.
        body = [r | {"source_id": source_id, "last_seen_at": now_iso()} for r in rows]
        for i in range(0, len(body), 500):
            self._req("POST", "opportunity_sightings", params={"on_conflict": "source_id,opportunity_id"},
                      json=body[i:i + 500], prefer="resolution=merge-duplicates")

    def touch(self, ids: list[str]) -> None:
        if ids:
            self._req("PATCH", "opportunities", params={"id": self._in(ids)},
                      json={"last_seen_at": now_iso()})

    def reopen(self, ids: list[str]) -> None:
        if ids:
            self._req("PATCH", "opportunities", params={"id": self._in(ids)},
                      json={"status": "open"})

    def open_with_deadline_by(self, day: str) -> list[dict]:
        return self._req("GET", "opportunities", params={
            "status": "eq.open", "deadline": f"lte.{day}",
            "select": "id,title,url,deadline", "limit": "1000"})

    def event_ids_with_kind(self, opp_ids: list[str], kind: str) -> set[str]:
        if not opp_ids:
            return set()
        rows = self._req("GET", "opportunity_events", params={
            "opportunity_id": self._in(opp_ids), "kind": f"eq.{kind}",
            "select": "opportunity_id"})
        return {r["opportunity_id"] for r in rows}

    def close(self, ids: list[str]) -> None:
        if ids:
            self._req("PATCH", "opportunities", params={"id": self._in(ids)},
                      json={"status": "closed"})

    def add_events(self, events: list[dict]) -> None:
        if events:
            # A bulk insert needs every row to carry the same keys (PostgREST PGRST102),
            # and events from different code paths don't always set the same optional ones.
            keys = sorted({k for e in events for k in e})
            self._req("POST", "opportunity_events", json=[{k: e.get(k) for k in keys} for e in events])

    def record_check(self, source_row: dict, result: FetchResult, items_new: int,
                     items_updated: int = 0, duration_ms: int | None = None) -> int:
        check = {"source_id": source_row["id"], "status": result.status,
                 "http_code": result.http_code, "items_found": len(result.items),
                 "items_new": items_new, "error": result.error}
        if self.v2:
            check |= {"items_updated": items_updated, "duration_ms": duration_ms}
        self._req("POST", "source_checks", json=check)
        fails = source_row.get("fail_count", 0) + 1 if result.status == "error" else 0
        patch = {"last_checked_at": now_iso(), "fail_count": fails}
        if result.etag:
            patch["etag"] = result.etag
        if self.v2:
            patch |= health_patch(source_row, result, items_new, duration_ms)
        self._req("PATCH", "sources", params={"id": f"eq.{source_row['id']}"}, json=patch)
        return fails

    def update_hash(self, opp_id: str, content_hash: str) -> None:
        self._req("PATCH", "opportunities", params={"id": f"eq.{opp_id}"},
                  json={"content_hash": content_hash})

    def set_posted(self, opp_id: str, posted_at: str) -> None:
        self._req("PATCH", "opportunities", params={"id": f"eq.{opp_id}"},
                  json={"posted_at": posted_at})

    def reset_funding(self, opp_id: str) -> None:
        self._req("DELETE", "funding", params={"opportunity_id": f"eq.{opp_id}"})
        if self.v2:
            self._req("DELETE", "funding_components", params={"opportunity_id": f"eq.{opp_id}"})

    def careers_needing_requirements(self, limit: int) -> list[dict]:
        # Jobs with a stored description and no requirements row yet (needs 0009).
        if not self.v2:
            return []
        rows = self._req("GET", "opportunities", params={
            "tracker": "eq.career", "status": "eq.open", "opportunity_requirements": "is.null",
            "select": "id,title,opportunity_content!inner(description),opportunity_requirements(opportunity_id)",
            "order": "first_seen_at.desc", "limit": str(limit)}) or []
        return [{"id": r["id"], "title": r["title"],
                 "description": (r.get("opportunity_content") or {}).get("description")} for r in rows]

    def save_requirements(self, rows: list[dict]) -> None:
        # Same keys on every row, or PostgREST refuses the batch.
        keys = sorted({k for r in rows for k in r})
        body = [{k: r.get(k) for k in keys} for r in rows]
        for i in range(0, len(body), 200):
            self._req("POST", "opportunity_requirements", params={"on_conflict": "opportunity_id"},
                      json=body[i:i + 200], prefer="resolution=merge-duplicates")

    def needing_extraction(self, limit: int) -> list[dict]:
        # Embedded-resource filter: study opportunities that have no funding row yet.
        cols = "id,title,url,tracker,deadline" + (",version" if self.v2 else "")
        rows = self._req("GET", "opportunities", params={
            "tracker": "eq.study", "status": "eq.open", "funding": "is.null",
            "select": cols + ",funding(opportunity_id)",
            "order": "first_seen_at.asc", "limit": str(limit)})
        if self.v3:
            from .extract import EXTRACTION_VERSION
            rows += self._req("GET", "opportunities", params={
                "tracker": "eq.study", "status": "eq.open",
                "funding.extraction_version": f"lt.{EXTRACTION_VERSION}",
                "select": cols + ",funding!inner(extraction_version)",
                "order": "deadline.asc.nullslast", "limit": str(REEXTRACT_PER_RUN)})
        return rows

    def save_extraction(self, opp_id: str, facts: dict, model: str, url: str | None = None,
                        old_deadline: str | None = None, version: int = 0) -> None:
        comps = fundmod.components(facts, url, model) if self.v2 else None
        self._req("POST", "funding", params={"on_conflict": "opportunity_id"},
                  json=_funding_row(opp_id, facts, model, comps, v3=self.v3),
                  prefer="resolution=merge-duplicates")
        if self.v2:   # a re-read replaces what the earlier read itemised
            self._req("DELETE", "funding_components", params={"opportunity_id": f"eq.{opp_id}"})
        if comps:
            self._req("POST", "funding_components", params={"on_conflict": "opportunity_id,component"},
                      json=_component_rows(opp_id, comps), prefer="resolution=merge-duplicates")
        patch = _opp_patch(facts)
        if self.audiences:
            patch["audience_rules"] = None   # the new summary may say who it is for
        change = _deadline_change(opp_id, old_deadline, facts.get("deadline"), version) if self.v2 else None
        if change:
            patch |= {"version": version + 1, "modified_at": now_iso()}
        self._req("PATCH", "opportunities", params={"id": f"eq.{opp_id}"}, json=patch)
        if change:
            self.add_events([change[0]])
            self.add_versions([change[1]])
        req = _requirements_row(opp_id, facts, model, v3=self.v3, v4=self.v4)
        if req:
            try:
                self._req("POST", "opportunity_requirements",
                          params={"on_conflict": "opportunity_id"}, json=req,
                          prefer="resolution=merge-duplicates")
            except httpx.HTTPStatusError as exc:
                # Table missing until migration 0004 is applied: keep the funding facts.
                if exc.response.status_code != 404:
                    raise

    def unalerted_new(self) -> list[dict]:
        rows = self._req("GET", "opportunity_events", params={
            "kind": f"in.({','.join(ALERT_KINDS)})", "alerted_at": "is.null",
            "order": "at.asc", "limit": "50",
            "select": "id,kind,opportunity_id,opportunities(title,organisation,location,url,excerpt,"
                      "category,tracker,deadline,relevant,funding(label))"})
        out = []
        for r in rows:
            opp = r.pop("opportunities")
            label = (opp.pop("funding", None) or {}).get("label")
            if alert_ready(opp, label):
                out.append(r | {"opportunity": opp | {"funding_label": label}})
        return out

    def mark_alerted(self, event_ids: list[int]) -> None:
        if event_ids:
            self._req("PATCH", "opportunity_events", params={"id": self._in(event_ids)},
                      json={"alerted_at": now_iso()})

    def needing_audience(self, limit: int) -> list[dict]:
        if not self.audiences:
            return []
        from .audience import RULES
        rows = self._req("GET", "opportunities", params={
            "status": "eq.open", "or": f"(audience_rules.is.null,audience_rules.lt.{RULES})",
            "select": "id,url,title,category,country,summary,opportunity_content(description)",
            "order": "first_seen_at.desc", "limit": str(limit)}) or []
        return [r | {"description": (r.pop("opportunity_content", None) or {}).get("description")} for r in rows]

    def by_urls(self, urls: list[str]) -> list[dict]:
        if not self.audiences or not urls:
            return []
        quoted = ['"' + u.replace("\\", "\\\\").replace('"', '\\"') + '"' for u in urls]
        out: list[dict] = []
        for i in range(0, len(quoted), 25):
            out += self._req("GET", "opportunities", params={
                "url": self._in(quoted[i:i + 25]), "select": "id,url,deadline,country,summary," + ",".join(AUDIENCE_KEYS)}) or []
        return out

    def save_audiences(self, rows: list[dict]) -> None:
        # Most openings share a few answers, so rows with the same one are written together.
        same: dict[str, tuple[dict, list[str]]] = {}
        for r in rows:
            patch = {k: r[k] for k in AUDIENCE_KEYS}
            same.setdefault(json.dumps(patch, sort_keys=True), (patch, []))[1].append(r["id"])
        for patch, ids in same.values():
            for i in range(0, len(ids), 100):
                self._req("PATCH", "opportunities", params={"id": self._in(ids[i:i + 100])}, json=patch)
