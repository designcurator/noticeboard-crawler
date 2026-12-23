"""Small stdlib HTML helpers: visible text and links. No third-party parser needed."""
from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urljoin

_SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer"}
_BLOCK = {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"}
_WS = re.compile(r"[ \t\r\f\v]+")


class _Parser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base = base_url
        self.skip = 0
        self.text: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
        if tag in _BLOCK:
            self.text.append("\n")
        if tag == "a":
            href = dict(attrs).get("href")
            if href and not href.startswith(("#", "mailto:", "javascript:")):
                self._href = urljoin(self.base, href)
                self._link_text = []

    def handle_endtag(self, tag):
        if tag in _SKIP and self.skip:
            self.skip -= 1
        if tag == "a" and self._href:
            label = _WS.sub(" ", "".join(self._link_text)).strip()
            if label:
                self.links.append((self._href, label))
            self._href = None

    def handle_data(self, data):
        if self.skip:
            return
        self.text.append(data)
        if self._href:
            self._link_text.append(data)


def parse(html: str, base_url: str) -> tuple[str, list[tuple[str, str]]]:
    p = _Parser(base_url)
    p.feed(html)
    lines = (_WS.sub(" ", ln).strip() for ln in "".join(p.text).splitlines())
    return "\n".join(ln for ln in lines if ln), p.links


def visible_text(html: str, base_url: str = "") -> str:
    return parse(html, base_url)[0]
