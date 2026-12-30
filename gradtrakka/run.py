"""Run one monitoring pass.

    python -m gradtrakka.run --tier hourly            # real run (needs env vars)
    python -m gradtrakka.run --tier fast,hourly       # several tiers in one pass
    python -m gradtrakka.run --tier hourly --dry-run  # no database, prints alerts
    python -m gradtrakka.run --telegram-test          # send one test message

Env: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
     GEMINI_API_KEY (optional; without it study items get "Funding not stated"),
     GEMINI_MODEL (optional)
"""
from __future__ import annotations

import argparse
import logging
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from .alerts import PrintSink, Telegram, build_messages
from . import audience, career_rules
from .extract import Extractor, GeminiExtractor, verify
from .store import _requirements_row
from .fetchers import PARSERS, fetch, make_client
from .fetchers.common import in_scope
from .access import country_from_location, work_access
from .filters import (category_for, is_early_career, level, matches_study, study_category_for,
                      touches_domain)
from .htmltext import visible_text
from .fingerprint import fingerprint
from .enrich import enrich
from .models import Checked, Opportunity, Source
from . import normalise as nm
from .robots import RobotsCache
from .sources import load_checked, load_sources, load_withdrawn
from . import health
from .store import MemoryStore, Store, SupabaseStore, needs_baseline, now_iso

log = logging.getLogger("gradtrakka")

PER_REQUEST_DELAY = 1.0    # seconds between requests to one site, to stay polite
READERS = 8                # sites read at the same time (never two readers on one site)
CAREER_RULES_PER_RUN = 500  # job postings read by rule per run (no network, no AI)
AUDIENCES_PER_RUN = 300    # openings whose audience is read by rule per run (no network, no AI)
EXTRACT_PER_RUN = 10       # cap AI calls per run; the rest wait for the next run
EXTRACT_POOL = 100         # waiting pages the run's few are drawn from
EXTRACT_SECONDS = 15       # start no new page after this long; dead sites can't eat the run
EXTRACT_TIMEOUT = 10       # seconds to wait for one official page
BACKFILL_PER_SOURCE = 100  # post dates filled in per source per run for older rows
SOON_DAYS = 7              # "closing soon" alert this many days before a deadline
DEFAULT_MODEL = "gemini-3.5-flash-lite"

NO_AI_FACTS = {
    "is_opportunity": True, "covers_tuition": "not_stated", "covers_living": "not_stated",
    "covers_travel": "not_stated", "label": "unknown", "stipend_amount": None,
    "currency": None, "deadline": None, "deadline_confidence": "unknown", "intake": None,
    "summary": None, "evidence": [],
}


def between_rounds(src: Source, today: date | None = None) -> bool:
    """sources.yaml says this programme isn't taking applications yet (`closed_until`)."""
    return bool(src.closed_until and (today or date.today()).isoformat() < src.closed_until)


def keep(src: Source, o) -> bool:
    if between_rounds(src):
        return False   # its opening closes now and reopens on the first run after the date
    if src.tracker == "career":
        # Every early-career posting is stored; each user's feed decides what fits them.
        # In Nigeria a title rarely says "graduate", so there a posting is kept unless its
        # title is senior or it asks for more than MAX_ENTRY_YEARS of experience.
        if is_early_career(o.title):
            return True
        if (country_from_location(o.location) or o.country or src.country) != "NG":
            return False
        return level(o.title, o.description) in ("entry", "unknown")
    if src.kind == "page" or src.keep_all:
        return True   # the page is the programme itself, or the list is curated (Erasmus Mundus)
    return matches_study(o.title, o.excerpt, require_domain=src.require_domain)


def categorise(src: Source, title: str) -> str:
    if src.category:
        return src.category
    return category_for(title) if src.tracker == "career" else study_category_for(title)


def normalise_item(src: Source, o: Opportunity) -> Opportunity:
    """Fill the common shape from what the adapter read. Nothing is guessed."""
    o.category = categorise(src, o.title)
    if src.tracker == "career":
        o.country = country_from_location(o.location) or o.country
        o.work_access = work_access(o.description, o.location, o.workplace)
    o.employment_type = nm.employment_type(o.employment_type_raw, o.title if src.tracker == "career" else None)
    o.remote_status = nm.remote_status(o.workplace, o.location, o.title)
    o.subtype = nm.subtype(src.tracker, o.title)
    o.fingerprint = fingerprint(o.organisation, o.title, o.location)
    return o


def match_known(items: list[Opportunity], known: dict[str, dict]) -> tuple[list, list]:
    """Pair each item with its stored row: by the source's own id first, then fingerprint.

    Matching on the provider id means a retitled job is the same job, updated, rather than
    a new one plus a closed one.
    """
    by_ext: dict[str, dict] = {}
    for r in known.values():   # this source's own rows win over rows it only sighted
        if r.get("external_id") and (r["external_id"] not in by_ext or r.get("own")):
            by_ext[r["external_id"]] = r
    pairs, fresh = [], []
    for o in items:
        row = by_ext.get(o.external_id) if o.external_id else None
        row = row or known.get(o.fingerprint)
        (pairs.append((o, row)) if row else fresh.append(o))
    return pairs, fresh


def track_changes(store: Store, src_row: dict, pairs: list[tuple[Opportunity, dict]],
                  limit: int = BACKFILL_PER_SOURCE) -> tuple[list[dict], list[dict], list[dict]]:
    """Compare each stored opening with what the source shows now (0009 stores).

    Returns (events, versions, content rows). Rows stored before 0009 have no snapshot:
    they get one quietly, as version 1, without an "updated" event.
    """
    events, versions, content = [], [], []
    filled = 0
    for o, row in pairs:
        if row.get("source_id") not in (None, src_row["id"]):
            continue   # another source owns this row; it only records a sighting here
        snap = nm.snapshot(o)
        h = nm.snapshot_hash(snap)
        if row.get("snapshot_hash") == h:
            continue
        desc = {"opportunity_id": row["id"], "description": (o.description or "")[:nm.MAX_DESCRIPTION],
                "content_hash": snap["description_hash"]} if o.description else None
        fields = {k: snap[k] for k in nm.TRACKED if snap[k] is not None}
        if row.get("snapshot_hash") is None:
            if filled >= limit:
                continue
            filled += 1
            store.update_fields(row["id"], fields | {"snapshot_hash": h, "version": 1,
                                                     "subtype": o.subtype})
            versions.append({"opportunity_id": row["id"], "version": 1, "snapshot": snap,
                             "changed_fields": [], "previous": {}, "source_id": src_row["id"]})
            content += [desc] if desc else []
            continue
        changed = nm.diff(row, snap)
        if not changed:
            store.update_fields(row["id"], {"snapshot_hash": h})
            continue
        version = (row.get("version") or 1) + 1
        patch = {k: snap[k] for k in changed} | {"snapshot_hash": h, "version": version,
                                                   "modified_at": now_iso()}
        if "title" in changed:
            patch["subtype"] = o.subtype
        if store.audiences and {"title", "description_hash"} & set(changed):
            patch["audience_rules"] = None   # who it is for is read again
        store.update_fields(row["id"], patch)
        versions.append({"opportunity_id": row["id"], "version": version, "snapshot": snap,
                         "changed_fields": changed,
                         "previous": {k: row.get(k) for k in changed},
                         "source_id": src_row["id"]})
        events.append({"opportunity_id": row["id"], "kind": "updated",
                       "new_value": ",".join(changed)})
        if desc and "description_hash" in changed:
            content.append(desc)
    return events, versions, content


def process_source(src: Source, store: Store, client: httpx.Client, robots: RobotsCache,
                   alert_sink) -> dict:
    row = store.ensure_source(src)
    row["source_tier"] = src.tier   # sources.yaml decides how often, unless the row sets an interval
    row["rebaseline"] = src.rebaseline
    v2 = store.v2
    started = time.monotonic()
    # With a hand-set date, between rounds, and on the first read after, a "not modified" answer would leave the
    # opening as it was, so the page is always read in full.
    result = fetch(src, client, robots, etag=None if src.closed_until or src.deadline else row.get("etag"))
    read_at = time.monotonic()   # when we last asked this site for something
    duration_ms = int((read_at - started) * 1000)

    new_rows: list[dict] = []
    updated = 0
    if result.status == "ok":
        kept = [normalise_item(src, o) for o in result.items if keep(src, o)]
        result.items = kept
        by_fp = {o.fingerprint: o for o in kept}

        known = store.known(row["id"])
        pairs, fresh = match_known(kept, known)
        if src.enrich and fresh:
            enrich(fresh, client, robots)
            read_at = time.monotonic()
            for o in fresh:   # contract type, remote status and subtype from the page's data
                o.employment_type = nm.employment_type(o.employment_type_raw, o.title if src.tracker == "career" else None)
                o.remote_status = nm.remote_status(o.workplace, o.location, o.title)
                o.subtype = nm.subtype(src.tracker, o.title)
                if src.tracker == "career":
                    o.country = country_from_location(o.location) or o.country
                    o.work_access = work_access(o.description, o.location, o.workplace)
            if src.locations:
                # A sitemap lists every job worldwide and says nothing about place, so the
                # location filter can only run once the page has been read. Openings with
                # no known place yet wait for a later run's enrichment.
                fresh = [o for o in fresh if o.location and in_scope(src, o.location, o.country)]
        still_there = [r for _, r in pairs]
        matched_ids = {r["id"] for r in still_there}
        # Only rows this source owns can be closed by it disappearing from this source.
        # A partial read (throttled part-way) says nothing about what was removed.
        gone = [] if result.partial else [
            r for r in known.values() if r["id"] not in matched_ids and r["status"] == "open"
            and r.get("source_id") in (None, row["id"])]
        item_for = {r["id"]: o for o, r in pairs}

        # Work out reopen/close events before any write changes the rows' status.
        changed_pages = [r for r in still_there
                         if item_for[r["id"]].content_hash and r.get("content_hash")
                         and item_for[r["id"]].content_hash != r["content_hash"]]
        today = date.today().isoformat()
        if src.deadline and src.deadline >= today:
            for r in still_there:   # put back a date or a page that a wrong reading changed
                if r.get("source_id") in (None, row["id"]) and (
                        r.get("deadline") != src.deadline or r.get("relevant") is False):
                    fix = {"deadline": src.deadline, "deadline_confidence": "stated", "relevant": True}
                    store.update_fields(r["id"], fix)
                    r |= fix
        changed_ids = {r["id"] for r in changed_pages}
        # A changed page may announce the next intake, so it is re-read even if its old
        # deadline closed it; the deadline sweep closes it again if the date is still past.
        reopened = [r for r in still_there if r["status"] == "closed"
                    and (r["id"] in changed_ids or not (r.get("deadline") and r["deadline"] < today))]
        changes = (
            [{"opportunity_id": r["id"], "kind": "reopened"} for r in reopened]
            + [{"opportunity_id": r["id"], "kind": "closed", "new_value": "removed_from_source"}
               for r in gone]
            + [{"opportunity_id": r["id"], "kind": "page_changed"} for r in changed_pages]
        )
        for r in changed_pages:
            store.update_hash(r["id"], item_for[r["id"]].content_hash)
            store.reset_funding(r["id"])   # re-read the facts from the new page
        # Openings stored before boards' post dates were kept get theirs now, so the feed
        # can tell a job posted last month from one posted today. Capped per run so the
        # first pass after the upgrade can't run past the job's time limit.
        backfill = [(r["id"], item_for[r["id"]].posted_at) for r in still_there
                    if "posted_at" in r and not r["posted_at"] and item_for[r["id"]].posted_at]
        for opp_id, posted in backfill[:BACKFILL_PER_SOURCE]:
            store.set_posted(opp_id, posted)

        versions: list[dict] = []
        content: list[dict] = []
        if v2:
            # News or a late find: the first crawl of a board is a baseline, not news.
            baselined = not needs_baseline(row)
            for o in fresh:
                o.discovery = nm.discovery(o.posted_at, baselined)
            upd_events, versions, content = track_changes(store, row, pairs)
            changes += upd_events
            updated = len(upd_events)

        org_id = row.get("organisation_id") if row.get("single_org") else None
        new_rows = store.insert_new(row["id"], fresh, org_id) if v2 else store.insert_new(row["id"], fresh)
        store.touch([r["id"] for r in still_there])
        store.reopen([r["id"] for r in reopened])
        store.close([r["id"] for r in gone])

        new_events = []
        for r in new_rows:
            kind = "discovered" if v2 and r.get("discovery") == "discovered" else "new"
            new_events.append({"opportunity_id": r["id"], "kind": kind})
        store.add_events(new_events + changes)

        if v2:
            inserted = {r["fingerprint"]: r["id"] for r in new_rows}
            # Same opening already stored from another source: link it, don't drop it.
            dupes = [o.fingerprint for o in fresh if o.fingerprint not in inserted]
            ids = inserted | (store.ids_for_fingerprints(dupes) if dupes else {})
            for r in new_rows:
                o = by_fp[r["fingerprint"]]
                versions.append({"opportunity_id": r["id"], "version": 1, "snapshot": nm.snapshot(o),
                                 "changed_fields": [], "previous": {}, "source_id": row["id"]})
                if o.description:
                    content.append({"opportunity_id": r["id"],
                                    "description": o.description[:nm.MAX_DESCRIPTION],
                                    "content_hash": nm.text_hash(o.description)})
            store.add_versions(versions)
            store.save_content(content)
            sightings = [{"opportunity_id": r["id"], "external_id": o.external_id, "url": o.url}
                         for o, r in pairs]
            sightings += [{"opportunity_id": ids[o.fingerprint], "external_id": o.external_id,
                           "url": o.url} for o in fresh if o.fingerprint in ids]
            # One row per opening even if a board lists it twice.
            store.record_sightings(row["id"], list({s["opportunity_id"]: s for s in sightings}.values()))

    prev_health, prev_avg = row.get("health"), row.get("avg_response_ms")
    fails = store.record_check(row, result, len(new_rows), updated, duration_ms)
    if result.status == "error":
        log.warning("%s: %s", src.slug, result.error)
    health.send(alert_sink, health.source_alerts(src.name, prev_health, prev_avg, fails,
                                                 result.error, duration_ms))
    log.info("%s: %s, %d matching, %d new, %d updated", src.slug, result.status,
             len(result.items), len(new_rows), updated)
    return {"slug": src.slug, "status": result.status, "new": len(new_rows), "updated": updated,
            "read_at": read_at}


def funding_pages(sources: list[Source]) -> dict[str, str]:
    """Opening URL -> the official page that itemises its funding, where sources.yaml names one."""
    return {s.url: s.funding_url for s in sources if s.funding_url}


def hand_deadlines(sources: list[Source], today: date | None = None) -> dict[str, str]:
    """Opening URL -> this round's closing date from sources.yaml, until it passes."""
    day = (today or date.today()).isoformat()
    return {s.url: s.deadline for s in sources if s.deadline and s.deadline >= day}


def _extra_text(client: httpx.Client, robots: RobotsCache, url: str | None) -> str:
    """Visible text of a second official page, or "" when it can't be read this run."""
    if not url or not robots.allowed(url):
        return ""
    try:
        resp = client.get(url, timeout=EXTRACT_TIMEOUT)
    except httpx.HTTPError as exc:
        log.warning("funding page %s: %s", url, exc)
        return ""
    return visible_text(resp.text, url) if resp.status_code < 400 else ""


def extract_pending(store: Store, extractor: Extractor | None, client: httpx.Client,
                    robots: RobotsCache, limit: int = EXTRACT_PER_RUN,
                    delay: float = PER_REQUEST_DELAY, extra: dict[str, str] | None = None,
                    checked: dict[str, str] | None = None) -> int:
    """Read the official page of each study item without funding facts yet. Where the
    source names a separate funding page, its text is read too, so costs the main page
    only sums up ("fully funded") are itemised from the provider's own list."""
    done = 0
    extra = extra if extra is not None else funding_pages(load_sources())
    checked = checked if checked is not None else hand_deadlines(load_sources())
    waiting = store.needing_extraction(max(limit, EXTRACT_POOL))
    # A page that doesn't answer stays in the queue. Drawing at random, instead of always
    # taking the oldest, stops a few dead sites from blocking everything behind them.
    if len(waiting) > limit:
        waiting = random.sample(waiting, limit)
    started = time.monotonic()
    for i, row in enumerate(waiting):
        if time.monotonic() - started > EXTRACT_SECONDS:
            log.info("extraction: out of time, %d pages left for the next run", len(waiting) - i)
            break
        if extractor is None:
            store.save_extraction(row["id"], NO_AI_FACTS | {"notes": ["no AI key configured"]}, "none")
            done += 1
            continue
        if i and delay:
            time.sleep(delay)
        if not robots.allowed(row["url"]):
            store.save_extraction(row["id"], NO_AI_FACTS | {"notes": ["blocked by robots.txt"]}, "none")
            continue
        if robots.silent(row["url"]):   # it just didn't answer; don't wait for it twice
            log.warning("extract %s: no answer, left for a later run", row["url"])
            continue
        try:
            resp = client.get(row["url"], timeout=EXTRACT_TIMEOUT)
        except httpx.HTTPError as exc:
            log.warning("extract fetch %s: %s", row["url"], exc)
            continue   # network trouble: try again next run
        if resp.status_code >= 400:
            store.save_extraction(row["id"], NO_AI_FACTS | {"notes": [f"page HTTP {resp.status_code}"]}, "none")
            continue
        text = visible_text(resp.text, row["url"])
        more = _extra_text(client, robots, extra.get(row["url"]))
        if more:
            text = f"{text}\n\n{more}"
        try:
            raw = extractor.extract(row["title"], row["url"], text)
        except Exception as exc:   # rate limit, bad JSON, outage: leave it pending
            log.warning("extract %s: %s", row["url"], exc)
            continue
        facts = verify(raw, text)
        if row["url"] in checked:   # a person read this page: their date and choice stand
            facts |= {"deadline": checked[row["url"]], "deadline_confidence": "stated",
                      "is_opportunity": True}
        store.save_extraction(row["id"], facts, extractor.model, url=row["url"],
                              old_deadline=row.get("deadline"), version=row.get("version") or 0)
        done += 1
    return done


def sweep_deadlines(store: Store, today: date | None = None, hand: dict[str, str] | None = None) -> dict:
    """Close items whose deadline has passed and flag those closing within SOON_DAYS.

    A listing that stays online after its deadline is still closed: the date wins. Where a
    person listed a later round of the same page, the opening moves on to it instead.
    """
    today = today or date.today()
    hand = hand if hand is not None else hand_deadlines(load_sources(), today)
    rows = store.open_with_deadline_by((today + timedelta(days=SOON_DAYS)).isoformat())
    for r in rows:
        later = hand.get(r.get("url") or "")
        if later and r["deadline"] < today.isoformat() <= later:
            store.update_fields(r["id"], {"deadline": later, "deadline_confidence": "stated"})
            r["deadline"] = later
    rows = [r for r in rows if r["deadline"] <= (today + timedelta(days=SOON_DAYS)).isoformat()]
    past = [r for r in rows if r["deadline"] < today.isoformat()]
    soon = [r for r in rows if r["deadline"] >= today.isoformat()]
    already = store.event_ids_with_kind([r["id"] for r in soon], "deadline_soon")
    soon = [r for r in soon if r["id"] not in already]
    store.close([r["id"] for r in past])
    store.add_events(
        [{"opportunity_id": r["id"], "kind": "closed", "new_value": "deadline_passed"} for r in past]
        + [{"opportunity_id": r["id"], "kind": "deadline_soon", "new_value": r["deadline"]}
           for r in soon])
    return {"closed": len(past), "soon": len(soon)}


def send_alerts(store: Store, sink) -> int:
    if sink is None:   # no Telegram here: leave them for the next run that has it
        return 0
    events = store.unalerted_new()
    if not events:
        return 0
    # One line per opening, however many events it had since the last run (a page that
    # changed three times is one "updated" line, not three).
    seen: set[str] = set()
    opps = []
    for e in events:
        if e["opportunity_id"] not in seen:
            seen.add(e["opportunity_id"])
            opps.append(e["opportunity"] | {"id": e["opportunity_id"]})
    # Telegram is the owner's channel: career alerts stay on the owner's engineering topics.
    opps = [o for o in opps if o.get("tracker") != "career"
            or touches_domain(o.get("title") or "", None, o.get("excerpt"))]
    updated = {e["opportunity_id"] for e in events if e.get("kind") == "page_changed"}
    closing = {e["opportunity_id"] for e in events if e.get("kind") == "deadline_soon"}
    for msg in build_messages(opps, updated, closing):
        sink.send(msg)
    store.mark_alerted([e["id"] for e in events])
    return len(events)


# A run may start a few minutes early or late (cron, queueing), so a source counts as due
# when its next check falls within this many minutes from now.
DUE_GRACE_MINUTES = 10


def due_sources(sources: list[Source], schedule: dict[str, dict], now: datetime | None = None,
                grace: int = DUE_GRACE_MINUTES) -> list[Source]:
    """Sources whose next check time has come (or was never set), minus paused ones.
    Failing sources are pushed back by their backoff, so they are skipped until then."""
    now = now or datetime.now(timezone.utc)
    cutoff = now + timedelta(minutes=grace)
    out = []
    for s in sources:
        row = schedule.get(s.slug) or {}
        if row.get("paused"):
            continue
        nxt = row.get("next_check_at")
        if nxt and datetime.fromisoformat(str(nxt).replace("Z", "+00:00")) > cutoff:
            continue
        out.append(s)
    return out


def site_of(src: Source) -> str:
    """The site a source is read from, e.g. "workable.com" for every Workable board.

    Only the last two labels count, so unrelated .edu.ng sites share a group. That is
    slower than it could be, never less polite.
    """
    try:
        host = urlsplit(PARSERS[src.kind].api_url(src)).netloc
    except Exception:   # misconfigured: process_source reports it
        host = urlsplit(src.url or "").netloc
    return ".".join(host.lower().split(".")[-2:])


def check_sources(sources: list[Source], store: Store, sink, client: httpx.Client,
                  robots: RobotsCache, delay: float, readers: int = 1) -> list[dict]:
    """Check every source. Different sites are read side by side; sources on the same site
    are read one after another with `delay` seconds between them."""
    def check(src: Source) -> dict:
        try:
            return process_source(src, store, client, robots, sink)
        except Exception as exc:  # one bad source must not stop the run
            log.exception("%s crashed", src.slug)
            return {"slug": src.slug, "status": "crash", "error": str(exc)}

    def check_site(group: list[Source]) -> list[dict]:
        out: list[dict] = []
        for src in group:
            if out and delay:   # time spent saving the last source counts towards the pause
                since = time.monotonic() - out[-1].get("read_at", time.monotonic())
                time.sleep(max(0.0, delay - since))
            out.append(check(src))
        return out

    if readers <= 1:
        groups = [sources]
    else:
        by_site: dict[str, list[Source]] = {}
        for src in sources:
            by_site.setdefault(site_of(src), []).append(src)
        groups = sorted(by_site.values(), key=len, reverse=True)   # the longest first
    with ThreadPoolExecutor(max_workers=max(1, readers)) as pool:
        results = [r for rows in pool.map(check_site, groups) for r in rows]
    order = {s.slug: i for i, s in enumerate(sources)}
    return sorted(results, key=lambda r: order[r["slug"]])


def read_career_requirements(store: Store, limit: int = CAREER_RULES_PER_RUN) -> int:
    """Read the hard requirements of jobs from their stored descriptions, by rule.

    Every posting gets a row, an empty one when nothing was found, so it isn't read again.
    """
    rows = []
    for r in store.careers_needing_requirements(limit):
        found = career_rules.read(r["title"], r.get("description"))
        # With nothing found, the same full row (every list empty) records that it was read.
        placeholder = {"evidence": [{"fact": "none", "quote": ""}]}
        row = _requirements_row(r["id"], {"requirements": found or placeholder}, career_rules.RULES_MODEL)
        rows.append(row)
    if rows:
        store.save_requirements(rows)
    return sum(1 for r in rows if r["evidence"])


def read_audiences(store: Store, checked: dict[str, Checked] | None = None,
                   limit: int = AUDIENCES_PER_RUN) -> int:
    """Work out who each opening is for (0027). What a person checked always wins."""
    if not store.audiences:
        return 0
    checked = load_checked() if checked is None else checked
    today = date.today().isoformat()
    rows = []
    for r in store.by_urls(list(checked)):
        c = checked[r["url"]]
        if c.deadline and c.deadline >= today and r.get("deadline") != c.deadline:
            store.update_fields(r["id"], {"deadline": c.deadline, "deadline_confidence": "stated"})
        if c.country and r.get("country") != c.country:
            store.update_fields(r["id"], {"country": c.country})
        if c.summary and r.get("summary") != c.summary:
            store.update_fields(r["id"], {"summary": c.summary})
        if not c.audience:   # only the date or the country was checked; the page says who it is for
            continue
        want = audience.Audience(stated=c.audience, quote=c.quote).row()
        if any(r.get(k) != v for k, v in want.items()):
            rows.append(want | {"id": r["id"]})
    for r in store.needing_audience(limit):
        if r["url"] not in checked or not checked[r["url"]].audience:
            rows.append(audience.read(r["title"], r["category"], r.get("country"), r.get("description"),
                                      r.get("summary")).row() | {"id": r["id"]})
    store.save_audiences(rows)
    return len(rows)


def finish_pass(store: Store, sink, client: httpx.Client, robots: RobotsCache,
                extractor: Extractor | None, delay: float, sweep: bool = True,
                funding: bool = True) -> dict:
    try:
        n = read_career_requirements(store)
        log.info("job requirements read: %d postings with stated bars", n)
    except Exception:   # e.g. 0009 not run; the rest of the pass still counts
        log.exception("job requirements pass failed")
    extracted = extract_pending(store, extractor, client, robots, delay=delay) if funding else 0
    try:
        if n := read_audiences(store):
            log.info("audience read: %d openings", n)
    except Exception:
        log.exception("audience pass failed")
    swept = {"closed": 0, "soon": 0}
    if sweep:
        try:
            swept = sweep_deadlines(store)
        except Exception:   # e.g. database not yet migrated to 0004; the rest of the run still counts
            log.exception("deadline sweep failed")
    sent = send_alerts(store, sink)
    return {"extracted": extracted, "sent": sent, **swept}


def run(tier: str, store: Store, sink, client: httpx.Client, only: str | None = None,
        delay: float = PER_REQUEST_DELAY, extractor: Extractor | None = None,
        due: bool = False, readers: int = 1, funding: bool = True) -> list[dict]:
    tiers = set(tier.split(","))
    configured = load_sources()
    if only is None:
        try:
            if n := store.retire_missing({s.slug for s in configured}):
                log.info("turned off %d sources no longer in sources.yaml", n)
        except Exception:
            log.exception("could not turn off removed sources")
        try:
            if n := store.withdraw(load_withdrawn()):
                log.info("took %d openings of withdrawn sources off the board", n)
        except Exception:
            log.exception("could not take withdrawn openings off the board")
    sources = [s for s in configured if s.tier in tiers and (only is None or s.slug == only)]
    if any(s.category == "programme" for s in sources) and not store.audiences:
        sources = [s for s in sources if s.category != "programme"]   # a category 0027 adds
    if due and only is None:
        picked = due_sources(sources, store.schedule())
        log.info("%d of %d sources due", len(picked), len(sources))
        sources = picked
    robots = RobotsCache(client)
    started = time.monotonic()
    if tiers & {"fast", "hourly"} and only is None:
        try:
            health.send(sink, [m for m in [health.late_alert(store.last_check_at())] if m])
        except Exception:
            log.exception("late-check test failed")
    summary = check_sources(sources, store, sink, client, robots, delay, readers)
    done = finish_pass(store, sink, client, robots, extractor, delay, funding=funding)
    health.send(sink, health.run_alerts(summary, time.monotonic() - started))
    log.info("run done: %d sources, %d extracted, %d closed by deadline, %d closing soon, "
             "%d alerted", len(summary), done["extracted"], done["closed"], done["soon"], done["sent"])
    return summary


def loop(store: Store, sink, client: httpx.Client, extractor: Extractor | None = None,
         delay: float = PER_REQUEST_DELAY, passes: int | None = None,
         sleep=time.sleep, now=lambda: datetime.now(timezone.utc), readers: int = 1) -> int:
    """Always-on mode for a small server: check whatever is due, then sleep until the next
    source is due (at least 1 minute, at most 10), forever. sources.yaml is re-read on
    every pass. Deadlines are swept hourly."""
    robots = RobotsCache(client)
    last_sweep = None
    n = 0
    while passes is None or n < passes:
        n += 1
        started = now()
        if (n % 60) == 0:
            robots = RobotsCache(client)   # pick up robots.txt changes every so often
        sources = due_sources(load_sources(), store.schedule(), now=started, grace=1)
        summary = check_sources(sources, store, sink, client, robots, delay, readers)
        sweep = last_sweep is None or started - last_sweep >= timedelta(hours=1)
        done = finish_pass(store, sink, client, robots, extractor, delay, sweep=sweep)
        if sweep:
            last_sweep = started
        log.info("pass %d: %d sources checked, %d alerted", n, len(summary), done["sent"])
        upcoming = [datetime.fromisoformat(str(r["next_check_at"]).replace("Z", "+00:00"))
                    for r in store.schedule().values() if r.get("next_check_at") and not r.get("paused")]
        wait = 600.0
        if upcoming:
            wait = (min(upcoming) - now()).total_seconds()
        sleep(min(max(wait, 60.0), 600.0))
    return n


TIERS = ("fast", "hourly", "6h", "daily")


def _tiers(value: str) -> str:
    bad = [t for t in value.split(",") if t not in TIERS]
    if bad:
        raise argparse.ArgumentTypeError(f"unknown tier {bad[0]!r}; use {', '.join(TIERS)}")
    return value


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gradtrakka")
    p.add_argument("--tier", default="hourly", type=_tiers,
                   help="one or more of fast,hourly,6h,daily, comma separated")
    p.add_argument("--only", help="run a single source slug")
    p.add_argument("--due", action="store_true",
                   help="only sources whose next check time has come (failing ones back off)")
    p.add_argument("--loop", action="store_true",
                   help="always-on mode: keep checking whatever is due (ignores --tier)")
    p.add_argument("--dry-run", action="store_true", help="no database, print alerts")
    p.add_argument("--telegram-test", action="store_true", help="send one test message")
    p.add_argument("--local", action="store_true",
                   help="running on someone's computer: Telegram and Gemini are optional, and "
                        "what needs them waits for a run that has them")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.dry_run:
        sink = PrintSink()
    elif args.local and not os.environ.get("TELEGRAM_BOT_TOKEN"):
        sink = None
    else:
        try:
            sink = Telegram(os.environ["TELEGRAM_BOT_TOKEN"].strip(), os.environ["TELEGRAM_CHAT_ID"].strip())
        except KeyError as exc:
            log.error("missing env var %s", exc)
            return 2

    if args.telegram_test:
        sink.send("✅ Noticeboard is connected. Alerts will arrive here.")
        return 0

    if args.dry_run:
        store: Store = MemoryStore()
    else:
        store = SupabaseStore(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])

    extractor = None
    if os.environ.get("GEMINI_API_KEY"):
        extractor = GeminiExtractor(os.environ["GEMINI_API_KEY"],
                                    os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL)

    readers = 1 if args.dry_run else READERS   # the in-memory store isn't thread-safe
    with make_client() as client:
        if args.loop:
            loop(store, sink, client, extractor=extractor, readers=readers)
            return 0
        summary = run(args.tier, store, sink, client, only=args.only, extractor=extractor,
                      due=args.due, readers=readers,
                      funding=not args.local or extractor is not None)
    crashed = [s for s in summary if s["status"] == "crash"]
    return 1 if crashed and len(crashed) == len(summary) else 0


if __name__ == "__main__":
    sys.exit(main())
