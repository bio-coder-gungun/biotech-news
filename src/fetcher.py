"""Pull raw items from configured news sources (RSS feeds + ClinicalTrials.gov).

Each source is normalised into a flat dict shape so the summarizer and renderer
don't need to know where an item came from:

    {
        "title":     str,
        "url":       str,
        "source":    str,   # human-readable source name
        "published": datetime | None,
        "summary":   str,   # raw text snippet from the source (may be HTML)
    }
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import feedparser
import requests
from dateutil import parser as date_parser

CTGOV_API = "https://clinicaltrials.gov/api/v2/studies"
GPATENTS_API = "https://patents.google.com/xhr/query"
PATENTSVIEW_API = "https://search.patentsview.org/api/v1/patent/"
USER_AGENT = "biotech-news-curator/1.0 (+https://github.com/)"
# Google's xhr endpoint expects a browser-ish UA; its own UA is rejected.
GPATENTS_UA = "Mozilla/5.0 (compatible; biotech-news-curator/1.0)"
HTTP_TIMEOUT = 30


def _strip_html(text: str) -> str:
    """Turn an HTML snippet into a clean single-line plain-text string."""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


# Common US timezone abbreviations dateutil can't resolve on its own (offsets
# in seconds). Without these, feeds that print "EDT"/"PST" parse as naive.
_TZINFOS = {
    "EST": -5 * 3600, "EDT": -4 * 3600,
    "CST": -6 * 3600, "CDT": -5 * 3600,
    "MST": -7 * 3600, "MDT": -6 * 3600,
    "PST": -8 * 3600, "PDT": -7 * 3600,
}


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = date_parser.parse(value, tzinfos=_TZINFOS)
    except (ValueError, OverflowError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _fetch_rss(feed: dict) -> list[dict]:
    """Fetch and normalise a single RSS/Atom feed."""
    parsed = feedparser.parse(feed["url"], agent=USER_AGENT)
    items: list[dict] = []
    for entry in parsed.entries:
        published = (
            _parse_date(entry.get("published"))
            or _parse_date(entry.get("updated"))
        )
        items.append(
            {
                "title": _strip_html(entry.get("title", "Untitled")),
                "url": entry.get("link", ""),
                "source": feed["name"],
                "published": published,
                "summary": _strip_html(
                    entry.get("summary", "") or entry.get("description", "")
                ),
            }
        )
    return items


def _fetch_ctgov(feed: dict) -> list[dict]:
    """Fetch studies from the ClinicalTrials.gov v2 REST API."""
    params = dict(feed.get("params", {}))
    params.setdefault("format", "json")
    resp = requests.get(
        CTGOV_API,
        params=params,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    studies = resp.json().get("studies", [])

    items: list[dict] = []
    for study in studies:
        proto = study.get("protocolSection", {})
        ident = proto.get("identificationModule", {})
        status = proto.get("statusModule", {})
        design = proto.get("designModule", {})

        nct_id = ident.get("nctId", "")
        phases = ", ".join(design.get("phases", [])) or "N/A"
        overall_status = status.get("overallStatus", "")
        published = _parse_date(
            (status.get("lastUpdatePostDateStruct") or {}).get("date")
        )

        summary_bits = [
            f"Phase: {phases}",
            f"Status: {overall_status}",
            _strip_html(
                (proto.get("descriptionModule", {}) or {}).get(
                    "briefSummary", ""
                )
            ),
        ]
        items.append(
            {
                "title": _strip_html(
                    ident.get("briefTitle", nct_id or "Untitled study")
                ),
                "url": f"https://clinicaltrials.gov/study/{nct_id}"
                if nct_id
                else "https://clinicaltrials.gov/",
                "source": feed["name"],
                "published": published,
                "summary": " — ".join(b for b in summary_bits if b),
            }
        )
    return items


def _fetch_googlepatents(feed: dict) -> list[dict]:
    """Fetch recently published patents from Google Patents' JSON endpoint.

    Key-free. `query` is a Google Patents search string (e.g. terms, assignees);
    `num` caps results. Sorted newest-first by publication date.
    """
    terms = feed.get("query", "biotech")
    num = feed.get("num", 15)
    # The endpoint takes a single `url` param holding the urlencoded query string.
    inner = f"q={terms}&sort=new&type=PATENT&num={num}"
    params = {"url": inner, "exp": ""}
    headers = {
        "User-Agent": GPATENTS_UA,
        "Accept": "application/json",
        # Google's xhr endpoint rate-limits/blank-pages bare requests; a Referer
        # makes it behave like the in-page fetch it expects.
        "Referer": "https://patents.google.com/",
    }

    # The endpoint intermittently returns a non-JSON/empty body when hit in
    # quick succession. Retry a few times with backoff before giving up.
    clusters: list = []
    last_err: Exception | None = None
    for attempt in range(4):
        try:
            resp = requests.get(
                GPATENTS_API, params=params, headers=headers, timeout=HTTP_TIMEOUT
            )
            resp.raise_for_status()
            clusters = resp.json().get("results", {}).get("cluster", []) or []
            if clusters:
                break
        except Exception as exc:  # noqa: BLE001 — transient; retry
            last_err = exc
        time.sleep(1.5 * (attempt + 1))
    else:
        if last_err is not None and not clusters:
            print(f"  ! Google Patents unavailable after retries: {last_err}")

    items: list[dict] = []
    for cluster in clusters:
        for entry in cluster.get("result", []) or []:
            patent = entry.get("patent", {})
            pub_no = patent.get("publication_number", "")
            assignee = _strip_html(patent.get("assignee", ""))
            filing = patent.get("filing_date", "")
            published = _parse_date(
                patent.get("publication_date")
                or patent.get("grant_date")
                or patent.get("priority_date")
            )

            detail_bits = []
            if assignee:
                detail_bits.append(f"Assignee: {assignee}")
            if pub_no:
                detail_bits.append(f"Publication: {pub_no}")
            if filing:
                detail_bits.append(f"Filed: {filing}")
            snippet = _strip_html(patent.get("snippet", ""))
            if snippet:
                detail_bits.append(snippet)

            items.append(
                {
                    "title": _strip_html(patent.get("title", pub_no or "Untitled patent")),
                    "url": (
                        f"https://patents.google.com/patent/{urllib.parse.quote(pub_no)}/en"
                        if pub_no
                        else "https://patents.google.com/"
                    ),
                    "source": feed["name"],
                    "published": published,
                    "summary": " — ".join(detail_bits),
                }
            )
    return items


def _fetch_patentsview(feed: dict) -> list[dict]:
    """Fetch granted patents from PatentsView (USPTO's official search API).

    Needs a *free* API key in the PATENTSVIEW_API_KEY env var (requested at
    https://patentsview.org/apis/keyrequest). More reliable than the Google
    Patents endpoint, which rate-limits unauthenticated traffic. If the key is
    absent, the feed is skipped gracefully (the section shows "No recent items").

    Feed params:
        query_text: text to match in patent title/abstract
        num:        max results (default 20)
        since_days: only patents granted within this many days (default 365)
    """
    api_key = os.environ.get("PATENTSVIEW_API_KEY")
    if not api_key:
        print("  · PATENTSVIEW_API_KEY not set — skipping PatentsView feed")
        return []

    query_text = feed.get("query_text", "biotechnology pharmaceutical")
    num = feed.get("num", 20)
    since = (
        datetime.now(timezone.utc) - timedelta(days=feed.get("since_days", 365))
    ).strftime("%Y-%m-%d")

    q = {
        "_and": [
            {"_gte": {"patent_date": since}},
            {"_text_any": {"patent_title": query_text}},
        ]
    }
    fields = [
        "patent_id",
        "patent_title",
        "patent_date",
        "patent_abstract",
        "assignees.assignee_organization",
    ]
    params = {
        "q": json.dumps(q),
        "f": json.dumps(fields),
        "s": json.dumps([{"patent_date": "desc"}]),
        "o": json.dumps({"size": num}),
    }
    resp = requests.get(
        PATENTSVIEW_API,
        params=params,
        headers={"X-Api-Key": api_key, "Accept": "application/json"},
        timeout=HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    patents = resp.json().get("patents", []) or []

    items: list[dict] = []
    for patent in patents:
        pid = patent.get("patent_id", "")
        assignees = patent.get("assignees") or []
        assignee = ""
        if assignees:
            assignee = _strip_html(assignees[0].get("assignee_organization", ""))

        detail_bits = []
        if assignee:
            detail_bits.append(f"Assignee: {assignee}")
        if pid:
            detail_bits.append(f"Patent: US{pid}")
        abstract = _strip_html(patent.get("patent_abstract", ""))
        if abstract:
            detail_bits.append(abstract[:400])

        items.append(
            {
                "title": _strip_html(patent.get("patent_title", pid or "Untitled patent")),
                "url": (
                    f"https://patents.google.com/patent/US{urllib.parse.quote(pid)}"
                    if pid
                    else "https://www.patentsview.org/"
                ),
                "source": feed["name"],
                "published": _parse_date(patent.get("patent_date")),
                "summary": " — ".join(detail_bits),
            }
        )
    return items


_FETCHERS = {
    "rss": _fetch_rss,
    "ctgov": _fetch_ctgov,
    "googlepatents": _fetch_googlepatents,
    "patentsview": _fetch_patentsview,
}


def fetch_category(feeds: list[dict], lookback_days: int, max_items: int) -> list[dict]:
    """Fetch every feed in a category, filter by recency, dedupe, and trim."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    collected: list[dict] = []

    for feed in feeds:
        fetcher = _FETCHERS.get(feed.get("kind", "rss"))
        if fetcher is None:
            print(f"  ! unknown source kind: {feed.get('kind')!r} — skipping")
            continue
        try:
            collected.extend(fetcher(feed))
        except Exception as exc:  # noqa: BLE001 — one bad feed shouldn't kill the run
            print(f"  ! failed to fetch {feed.get('name')!r}: {exc}")

    # Keep items that are recent (or undated, which we treat as worth showing).
    recent = [
        item
        for item in collected
        if item["published"] is None or item["published"] >= cutoff
    ]

    # Dedupe by URL, then by title.
    seen: set[str] = set()
    deduped: list[dict] = []
    for item in recent:
        key = item["url"] or item["title"]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)

    # Newest first; undated items sink to the bottom.
    deduped.sort(
        key=lambda i: i["published"] or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    return deduped[:max_items]
