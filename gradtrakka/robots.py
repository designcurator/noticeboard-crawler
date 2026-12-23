"""robots.txt checks, cached per host for the life of one run.

Python's urllib.robotparser ignores the `*` and `$` wildcards that most sites now use
(e.g. Jobberman's "Disallow: /*experience=*"), so it would let us fetch pages a site has
asked crawlers to skip. This follows the rules as Google documents them (RFC 9309):
the group for our user agent (else `*`), the longest matching rule wins, and Allow wins
a tie. `*` matches any run of characters and a trailing `$` anchors the end of the URL.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

import httpx

from . import USER_AGENT

AGENT_TOKEN = USER_AGENT.split("/")[0].lower()   # "gradtrakkabot"


class Rules:
    def __init__(self, rules: list[tuple[bool, str]]):
        # (allowed, pattern, compiled regex); empty patterns ("Disallow:") allow everything
        self.rules = [(allow, p, _compile(p)) for allow, p in rules if p]

    def allowed(self, target: str) -> bool:
        best: tuple[int, bool] | None = None
        for allow, pattern, rx in self.rules:
            if rx.match(target):
                key = (len(pattern), allow)   # longer wins; on a tie, Allow (True) wins
                if best is None or key > best:
                    best = key
        return True if best is None else best[1]


def _compile(pattern: str) -> re.Pattern:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    rx = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(rx + ("$" if anchored else ""))


def parse(text: str, agent: str = AGENT_TOKEN) -> Rules:
    """The rules that apply to `agent`: its own group if robots.txt names it, else `*`."""
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        field, value = (x.strip() for x in line.split(":", 1))
        field = field.lower()
        if field == "user-agent":
            if rules:   # a new group starts after the previous one's rules
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
        elif field in ("allow", "disallow") and agents:
            rules.append((field == "allow", value))
    if agents:
        groups.append((agents, rules))
    mine = [r for names, r in groups if any(n != "*" and n in agent for n in names)]
    if not mine:
        mine = [r for names, r in groups if "*" in names]
    return Rules([rule for r in mine for rule in r])


def target_of(url: str) -> str:
    parts = urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


class RobotsCache:
    def __init__(self, client: httpx.Client):
        self.client = client
        self._rules: dict[str, Rules | None] = {}
        self._silent: set[str] = set()   # hosts that didn't answer at all this run

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host not in self._rules:
            self._rules[host] = self._load(host)
        rules = self._rules[host]
        return True if rules is None else rules.allowed(target_of(url))

    def silent(self, url: str) -> bool:
        """True when this host timed out or couldn't be reached for robots.txt."""
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}" in self._silent

    def _load(self, host: str) -> Rules | None:
        try:
            resp = self.client.get(f"{host}/robots.txt", timeout=15)
        except httpx.HTTPError as exc:
            if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError)):
                self._silent.add(host)
            return None  # unreachable robots.txt: treat as no rules, like most crawlers
        if resp.status_code >= 400:
            return None
        return parse(resp.text)
