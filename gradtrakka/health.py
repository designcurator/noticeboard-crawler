"""Health alerts for the person running Noticeboard, sent to the same Telegram chat as the
opportunity alerts: a board that starts failing or gets much slower, a board that comes
back, checks that stopped running on time, and runs that come close to their time limit.

Each alert fires on a change (the third failure in a row, not every failure after it),
so a board that stays broken doesn't send a message every hour.
"""
from __future__ import annotations

import html
from datetime import datetime, timezone

FAILING_AFTER = 3            # same as health "failing" in store.health_patch
SLOW_MS = 15_000             # a check this slow and ...
SLOW_FACTOR = 4              # ... this many times its usual time is worth a message
LATE_AFTER_MINUTES = 150     # fast and hourly boards should be checked at least hourly
RUN_WARN_SECONDS = 300       # a run should take about 2 minutes; the job is stopped at 10


def _h(text) -> str:
    return html.escape(str(text or ""))


def source_alerts(name: str, prev_health: str | None, prev_avg_ms: int | None,
                  fails: int, error: str | None, duration_ms: int | None) -> list[str]:
    out = []
    if fails == FAILING_AFTER:
        out.append(f"⚠️ <b>{_h(name)}</b> has failed {fails} checks in a row, so it is "
                   f"checked less often until it answers.\nLast error: {_h(error)[:300]}")
    elif fails == 0 and prev_health == "failing":
        out.append(f"✅ <b>{_h(name)}</b> is answering again.")
    if (fails == 0 and duration_ms and prev_avg_ms and duration_ms >= SLOW_MS
            and duration_ms >= SLOW_FACTOR * prev_avg_ms):
        out.append(f"🐢 <b>{_h(name)}</b> took {duration_ms / 1000:.0f}s to answer "
                   f"(usually {prev_avg_ms / 1000:.1f}s).")
    return out


def late_alert(last_check: str | None, now: datetime | None = None,
               after_minutes: int = LATE_AFTER_MINUTES) -> str | None:
    """A message when the previous check was too long ago (cron stopped, token expired)."""
    if not last_check:
        return None
    now = now or datetime.now(timezone.utc)
    last = datetime.fromisoformat(str(last_check).replace("Z", "+00:00"))
    gap = (now - last).total_seconds() / 60
    if gap < after_minutes:
        return None
    hours = gap / 60
    return (f"⏰ <b>Checks were late</b>: the last one before this run was {hours:.1f} hours ago "
            "(they should run every hour). If this repeats, the Supabase schedule or its "
            "GitHub token may have stopped working.")


def run_alerts(summary: list[dict], seconds: float, warn_seconds: int = RUN_WARN_SECONDS) -> list[str]:
    out = []
    crashed = [s["slug"] for s in summary if s.get("status") == "crash"]
    if summary and len(crashed) == len(summary):
        out.append(f"🛑 <b>Every board crashed in this run</b> ({len(crashed)}). Something "
                   "broke in the crawler or the database; check the latest Monitor run on GitHub.")
    elif len(crashed) >= 3:
        out.append(f"🛑 {len(crashed)} boards crashed in this run: {_h(', '.join(crashed[:8]))}")
    if seconds >= warn_seconds:
        out.append(f"🐢 This run took {seconds / 60:.1f} minutes, close to its limit. "
                   "Boards may start being skipped.")
    return out


def send(sink, messages: list[str]) -> None:
    for m in messages:
        try:
            sink.send("🛠 <b>Noticeboard health</b>\n" + m)
        except Exception:   # a health message must never break the run
            pass
