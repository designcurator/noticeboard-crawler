from __future__ import annotations

import ssl
from pathlib import Path

import httpx

from .. import USER_AGENT
from ..models import FetchResult, Source
from ..robots import RobotsCache
from . import (ashby, jsonld, bamboohr, breezy, eacea, greenhouse, html, lever, oracle, page,
               pinpoint, recruitee, rss, seamlesshiring, sitemap, tchooz, workable, workable_jobs, workday, zoho)
from .common import FetchError, http_error

# Each module has api_url(source). Most also have parse(body, source) for one GET;
# a module that needs several requests (Workday pages through a POST API) has
# fetch_items(source, client) instead.
PARSERS = {
    "greenhouse": greenhouse,
    "lever": lever,
    "workday": workday,
    "workable": workable,
    "bamboohr": bamboohr,
    "recruitee": recruitee,
    "ashby": ashby,
    "breezy": breezy,
    "rss": rss,       # also SuccessFactors and Teamtailor career-site feeds
    "html": html,
    "page": page,
    "sitemap": sitemap,   # job pages in an XML sitemap; read with enrich
    "jsonld": jsonld,     # a careers page that carries JobPosting data itself
    "oracle": oracle,     # Oracle Recruiting Cloud career sites (paged JSON)
    "zoho": zoho,         # Zoho Recruit career sites (job list embedded in the page)
    "eacea": eacea,       # the Erasmus Mundus catalogue, every page
    "tchooz": tchooz,     # Tchooz/eMundus application portals (open rounds + closing dates)
    "workable_jobs": workable_jobs,   # jobs.workable.com search: every employer posting in Nigeria
    "seamlesshiring": seamlesshiring,   # Nigerian employers' own SeamlessHiring careers pages
    "pinpoint": pinpoint,   # Pinpoint careers sites' public JSON (Sun King)
}


INTERMEDIATES = Path(__file__).parent.parent / "intermediates.pem"


def tls_context() -> ssl.SSLContext:
    """The normal certificate checks, plus the intermediates some sites forget to send."""
    ctx = httpx.create_ssl_context()
    ctx.load_verify_locations(cafile=str(INTERMEDIATES))
    # An intermediate may link a site to a trusted root but never be trusted by itself.
    ctx.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
    return ctx


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=20,
        follow_redirects=True,
        transport=transport,
        verify=tls_context(),
    )


def fetch(source: Source, client: httpx.Client, robots: RobotsCache,
          etag: str | None = None) -> FetchResult:
    module = PARSERS.get(source.kind)
    if module is None:
        return FetchResult(status="error", error=f"no fetcher for kind '{source.kind}' yet")

    try:
        url = module.api_url(source)
    except FetchError as exc:
        return FetchResult(status="error", error=str(exc))
    if not robots.allowed(url):
        return FetchResult(status="error", error="blocked by robots.txt")

    if hasattr(module, "fetch_items"):
        try:
            if getattr(module, "CURSOR", False):   # resumes where the last run stopped
                items = module.fetch_items(source, client, cursor=etag)
            else:
                items = module.fetch_items(source, client)
        except httpx.HTTPError as exc:
            return FetchResult(status="error", error=f"{type(exc).__name__}: {exc}")
        except FetchError as exc:
            return FetchResult(status="error", error=str(exc))
        except (ValueError, KeyError, TypeError, SyntaxError) as exc:  # ParseError is a SyntaxError
            return FetchResult(status="error", http_code=200, error=f"parse failed: {exc}")
        return FetchResult(status="ok", http_code=200, items=list(items),
                           partial=bool(getattr(items, "partial", False)),
                           etag=getattr(items, "cursor", None))

    headers = {"If-None-Match": etag} if etag else {}
    try:
        resp = client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        return FetchResult(status="error", error=f"{type(exc).__name__}: {exc}")

    if resp.status_code == 304:
        return FetchResult(status="not_modified", http_code=304, etag=etag)
    if resp.status_code != 200:
        return FetchResult(status="error", http_code=resp.status_code,
                           error=http_error(resp))
    try:
        body = resp.text if getattr(module, "RESPONSE", "json") == "text" else resp.json()
        items = module.parse(body, source)
    except FetchError as exc:
        return FetchResult(status="error", http_code=200, error=str(exc))
    except (ValueError, KeyError, TypeError, SyntaxError) as exc:  # ParseError is a SyntaxError
        return FetchResult(status="error", http_code=200, error=f"parse failed: {exc}")
    return FetchResult(status="ok", http_code=200, items=items,
                       etag=resp.headers.get("ETag"))
