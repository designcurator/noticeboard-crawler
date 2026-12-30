"""Telegram alerts. Messages use Telegram's HTML parse mode."""
from __future__ import annotations

from html import escape

import httpx

from .funding import LABEL_TEXT

MAX_LEN = 3800  # Telegram's hard limit is 4096 characters per message

CATEGORY_LABEL = {
    "internship": "Internship",
    "grad_trainee": "Graduate / trainee",
    "early_career": "Early career",
    "msc": "Master's",
    "erasmus_mundus": "Erasmus Mundus",
    "scholarship": "Scholarship",
    "programme": "Programme",
    "research_post": "Funded research post",
}

LABEL_ICON = {"fully_funded": "🟢", "partial": "🟡", "tuition_only": "🟠",
              "self_funded": "⚪", "unknown": "❔"}


def format_item(opp: dict, updated: bool = False, closing: bool = False) -> str:
    cat = CATEGORY_LABEL.get(opp.get("category"), opp.get("category") or "")
    where = f" · {escape(opp['location'])}" if opp.get("location") else ""
    prefix = "⏳ Closing soon: " if closing else ("✏️ Updated: " if updated else "")
    lines = [prefix + f"<b>{escape(opp['title'])}</b>",
             f"{escape(opp['organisation'])}{where} · {escape(cat)}"]
    label = opp.get("funding_label")
    if label:
        lines.append(f"{LABEL_ICON.get(label, '')} {LABEL_TEXT.get(label, label)}".strip())
    if opp.get("deadline"):
        lines.append(f"Deadline: {escape(str(opp['deadline']))}")
    lines.append(f"<a href=\"{escape(opp['url'], quote=True)}\">Open page</a>")
    return "\n".join(lines)


def build_messages(opps: list[dict], updated_ids: set | None = None,
                   closing_ids: set | None = None) -> list[str]:
    """Split items into as few messages as fit under Telegram's length limit."""
    if not opps:
        return []
    updated_ids = updated_ids or set()
    closing_ids = closing_ids or set()
    n_close = sum(1 for o in opps if o.get("id") in closing_ids)
    n_upd = sum(1 for o in opps if o.get("id") in updated_ids and o.get("id") not in closing_ids)
    n_new = len(opps) - n_upd - n_close
    parts = []
    if n_new:
        parts.append(f"{n_new} new {'opening' if n_new == 1 else 'openings'}")
    if n_upd:
        parts.append(f"{n_upd} updated")
    if n_close:
        parts.append(f"{n_close} closing soon")
    header = f"🎯 Noticeboard: {', '.join(parts)}\n\n"
    messages, current = [], header
    for opp in opps:
        block = format_item(opp, updated=opp.get("id") in updated_ids,
                            closing=opp.get("id") in closing_ids) + "\n\n"
        if len(current) + len(block) > MAX_LEN and current != header:
            messages.append(current.rstrip())
            current = ""
        current += block
    messages.append(current.rstrip())
    return messages


class Telegram:
    def __init__(self, token: str, chat_id: str, client: httpx.Client | None = None):
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id = chat_id
        self.http = client or httpx.Client(timeout=30)

    def send(self, text: str) -> None:
        resp = self.http.post(self.url, json={
            "chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": True})
        resp.raise_for_status()


class PrintSink:
    """Used by --dry-run: prints instead of sending."""
    def send(self, text: str) -> None:
        print("----- telegram -----\n" + text)
