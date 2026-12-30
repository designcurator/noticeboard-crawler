from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Source:
    slug: str
    name: str
    kind: str          # see fetchers.PARSERS
    tracker: str       # study | career
    url: str
    tier: str = "hourly"
    country: str | None = None
    board: str | None = None   # ATS board token, e.g. "spacex"
    organisation: str | None = None   # who offers it, if different from the source name
    category: str | None = None       # fixed category for every item (e.g. erasmus_mundus)
    link_pattern: str | None = None   # html listings: regex the link URL must match
    link_keywords: tuple[str, ...] = ()  # html listings: words the link text must contain
    require_domain: bool = False      # study feeds: also require an engineering keyword
    locations: tuple[str, ...] = ()   # career boards: keep only jobs whose location names one
    enrich: bool = False              # read each new opening's page for JobPosting data
    keep_all: bool = False            # curated study list: keep every item, skip keyword filters
    funding_url: str | None = None    # study pages: the official page that itemises what the
                                      # award pays, read with the main page (e.g. Chevening FAQ)
    rebaseline: str | None = None     # YYYY-MM-DD: a crawl baselined before this is redone once
                                      # (the source's scope widened; old finds aren't news)
    deadline: str | None = None       # page kind, YYYY-MM-DD: this round's date, checked by hand;
                                      # it wins over the AI's reading until it passes
    # A programme page stays online after its round closes, so these say when it isn't open.
    closed_until: str | None = None   # YYYY-MM-DD: off the board until then (checked by hand)
    closed_notice: str | None = None  # page kind: off the board while the page shows these words
    # Registry facts about who runs the source (all optional; see organisations table)
    org_type: str | None = None       # company | university | government | foundation | ...
    industry: str | None = None
    sector: str | None = None
    website: str | None = None
    priority: str | None = None       # critical | high | standard | low; default from tier
    org_name: str | None = None       # registry name when several sources share one company
    hq_country: str | None = None     # ISO code of the company's headquarters
    title_end: str | None = None      # html listings: regex; the link text is cut where it matches


@dataclass(frozen=True)
class Checked:
    """What a person read on an opening's official page. It wins over the rules."""
    audience: tuple[str, ...] = ()    # undergraduate, graduate
    quote: str | None = None          # the page's own words on who can apply
    deadline: str | None = None       # YYYY-MM-DD, listings only (page sources use `deadline`)
    country: str | None = None        # listings only, when the listing gives the place in no field we read
    summary: str | None = None        # shown instead of the AI's own, for what it could miss


@dataclass
class Opportunity:
    source_slug: str
    tracker: str
    title: str
    organisation: str
    url: str
    external_id: str | None = None
    location: str | None = None
    country: str | None = None
    category: str = "other"
    excerpt: str | None = None
    team: str | None = None
    fingerprint: str = field(default="")
    content_hash: str | None = None   # page sources: hash of visible text
    page_text: str | None = None      # page sources: text kept in memory for extraction
    description: str | None = None    # job text kept in memory to read work access
    workplace: str | None = None      # ATS workplace type: remote | onsite | hybrid
    work_access: str | None = None    # see access.py
    posted_at: str | None = None      # when the employer posted it (ISO), if the ATS says
    # Common shape (normalise.py). None = the source does not say.
    employment_type_raw: str | None = None   # the board's own words, e.g. "Full-time"
    employment_type: str | None = None
    remote_status: str | None = None
    subtype: str | None = None
    apply_url: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    discovery: str | None = None             # published | discovered
    deadline: str | None = None              # YYYY-MM-DD, only when the source states it
    title_provisional: bool = False          # title guessed from a URL; not tracked for changes


@dataclass
class FetchResult:
    status: str                    # ok | not_modified | error
    http_code: int | None = None
    items: list[Opportunity] = field(default_factory=list)
    etag: str | None = None
    error: str | None = None
    # The fetcher stopped early (throttled), so a missing item doesn't mean it was removed.
    partial: bool = False
