# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx[http2,brotli,zstd]", "feedparser", "beautifulsoup4", "feedgen"]
#
# [tool.uv]
# python-preference = "only-managed"
# ///
"""Unroll the newsletters in newsletters.toml into one RSS feed per newsletter, one item per link.

Usage: uv run scripts/unroll.py [newsletters.toml] [--out site] [--site-url URL] [--cache titles.json]

Each relevant outgoing link of an issue becomes an item: title = the linked page's title, link = the URL,
description = the link text and the issue it came from. Page titles come from og:title, twitter:title
or <title>; each URL is fetched once and its title kept in a JSON cache (--cache). If a page can't be
fetched (paywall, bot check, login wall), the title falls back to the link text and the domain. Left out: links to the newsletter's own site, bare social
profiles, share and subscribe links, podcast apps, images and links that only wrap an image, and the
newsletter's skip_domains. No newsletter text is copied.

Exits 1 if any newsletter fails (fetch error, bot check, not a feed, or fewer links in its latest
issue than its minimum), so a scheduled run fails and GitHub notifies. A failed newsletter keeps its
previously published feed, copied from --site-url, so feed readers don't lose it.

Runs on uv's own Python build (python-preference = only-managed), not the system Python:
WordPress.com blocks the TLS handshake of the older system OpenSSL (Ubuntu 24.04: 3.0) with
"Checking your browser...", but lets the newer OpenSSL of uv's builds through.
"""
# ---------------------------------------------------------------------------------------------------
# SCRAPING NOTES: what was tested on 2026-12-09/10, from a home connection and from GitHub's
# ubuntu-latest runners (Azure addresses). Results were the same in both places unless noted.
#
# Newsletters (the only pages this script must fetch):
# - Every newsletter's own RSS/Atom feed can be fetched without login or token.
# - Full issue in the feed: Entra.News and Defender Weekly (Substack), this week in security and
#   Risky.Biz (Ghost) in content:encoded; Bad Sector Labs in Atom <content>; Computer Newsletter
#   Attack (Buttondown) in <description>, i.e. feedparser's `summary`.
# - Excerpt only: This Week In 4n6 (WordPress.com, ~120 characters). Its issue page is complete
#   (7 sections, ~570 links); the issue body is `.entry-content`.
# - Feedly holds the same excerpt for 4n6 and never filled `fullContent` for it, so Feedly is no
#   way around a short feed. The Feedly API has no lookup by URL either: /v3/entries and /v3/tags
#   take entry ids only, and POST /v3/entries stores text you send without fetching the page.
# - Claude's WebFetch tool is no good for long newsletter pages: on the 64k-character 4n6 issue it
#   returned the first ~40k characters verbatim and a partly wrong summary of the rest.
#
# TLS handshake, not headers, decides WordPress.com's bot check:
# - Python 3.12 from Ubuntu 24.04 (system OpenSSL 3.0.13; GitHub's ubuntu-latest is the same) got
#   HTTP 403 "Checking your browser..." for the 4n6 feed and page, reproducibly, with any headers.
# - The same code on uv's managed Python (3.13 with OpenSSL 3.5.4 locally, 3.15 with OpenSSL 3.5.10
#   on the runner) gets HTTP 200. Hence python-preference = "only-managed" above.
# - curl 8.5.0 (also OpenSSL 3.0.13) got through, so it's Python's handshake on the old OpenSSL, not
#   the OpenSSL version alone.
# - With managed Python, Chrome-like headers, a bare User-Agent, httpx's default User-Agent and an
#   honest bot User-Agent all got HTTP 200 from 4n6. The Chrome-like headers are kept because they
#   cost nothing; they are not what makes it work.
# - httpx needs its brotli and zstd extras: without them a server answering with br or zstd gives
#   undecoded bytes (seen with Bad Sector Labs' Atom feed).
#
# Linked pages (only for titles; a failure here only costs a nicer title):
# - About 82-85% of ~2,400 linked pages give a usable title, locally and on the runner.
# - No title, blocked or paywalled: reuters.com (401), bloomberg.com (403 "Are you a robot?"),
#   ft.com (403 "Security verification"), bleepingcomputer.com (403 Cloudflare "Just a moment..."),
#   cisa.gov (403 "Access Denied"), nytimes.com, wsj.com, axios.com, apnews.com, medium.com.
#   JavaScript-only pages without a title in the HTML: cve.org, Pony Mail list archives.
# - X, Bluesky, LinkedIn and other login-walled sites are not fetched at all (NO_TITLE_HOSTS). X
#   without login shows next to nothing, and its terms forbid scraping; posts get "Post by @user on X".
# - Don't detect block pages by searching the page body: GitHub pages mention "captcha" in their
#   scripts, which marked 111 GitHub links as blocked. Judge the title instead (BLOCK_TITLE).
# - Some pages give only a generic title ("Reddit", "Pony Mail", "Loading...", GitHub's "Build
#   software better, together"); GENERIC_TITLE falls back to the link text for those.
#
# Link extraction:
# - feedparser drops Risky.Biz's embedded podcast player (logo, episode and podcast-app links) from
#   content:encoded; that is wanted, not a bug.
# - Computer Newsletter Attack's issues are mostly embedded tweets whose links have no text; it needed
#   textless_links = true. It and Bad Sector Labs were dropped on 2026-12-10: no issue in 30 days.
# ---------------------------------------------------------------------------------------------------
import argparse
import asyncio
import datetime as dt
import json
import html
import os
import pathlib
import re
import sys
import tomllib
from dataclasses import dataclass
from urllib.parse import urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup
from feedgen.feed import FeedGenerator

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}
BLOCKED = re.compile(r"checking your browser|just a moment|cf-chl|captcha|are you a robot|access denied|datadome|px-captcha", re.I)
SKIP_LINK = re.compile(r"/intent/|sharer|/share\?|/subscribe|/unsubscribe|action=share|utm_medium=share|google\.com/preferences/source", re.I)
SOCIAL_HOSTS = {"twitter.com", "x.com", "bsky.app", "tiktok.com", "threads.net", "instagram.com", "github.com",
                "patreon.com", "linkedin.com", "youtube.com", "facebook.com", "mastodon.social", "infosec.exchange"}
PODCAST_HOSTS = {"podcasts.apple.com", "open.spotify.com", "overcast.fm", "pca.st", "pocketcasts.com",
                 "music.amazon.com", "castbox.fm", "podcasts.google.com", "music.youtube.com"}
BLOCK_TITLE = re.compile(r"^(just a moment|access denied|attention required|are you a robot|security verification|"
                         r"checking your browser|verify you are human|403 forbidden|404 not found|not found|"
                         r"page not found|error|robot check|captcha)|are you a robot|- are you a robot", re.I)
GENERIC_TITLE = re.compile(r"^(reddit|pony mail|telegram widget|build software better, together|loading\.*|home|welcome|"
                           r"help|nvd - home|log ?in|sign in)$", re.I)
NO_TITLE_HOSTS = {"x.com", "twitter.com", "bsky.app", "linkedin.com", "facebook.com", "instagram.com", "threads.net"}
TITLE_FETCHES = 16       # parallel page fetches for titles
TITLE_BYTES = 300_000    # read at most this much of a page to find its title
TITLE_RETRY_DAYS = 7     # retry pages whose title couldn't be fetched after this many days
DEFAULT_MIN_LINKS = 5
DAYS = 30            # issues older than this are left out of the feeds
STALE_DAYS = 45      # only a warning: a quiet newsletter is not a broken one


@dataclass
class Issue:
    title: str
    link: str
    published: dt.datetime
    links: list[tuple[str, str]]  # (url, link text)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def base_domain(url: str) -> str:
    """news.risky.biz -> risky.biz (good enough for the newsletters here; not for co.uk-style suffixes)."""
    return ".".join((urlparse(url).hostname or "").removeprefix("www.").split(".")[-2:])


def is_profile(url: str) -> bool:
    """A bare social-media profile (author's socials, follow-me links), not a post on it."""
    parsed = urlparse(url)
    parts = [p for p in parsed.path.split("/") if p]
    host = (parsed.hostname or "").removeprefix("www.")
    if host == "bsky.app":
        return len(parts) <= 2 and (not parts or parts[0] == "profile")
    if host == "linkedin.com":
        return len(parts) <= 2 and (not parts or parts[0] in ("in", "company"))
    if len(parts) == 1 and parts[0].startswith("@"):  # Mastodon and other fediverse profiles
        return True
    return host in SOCIAL_HOSTS and len(parts) <= 1


def get(client: httpx.Client, url: str) -> str:
    response = client.get(url)
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code} for {url}")
    if BLOCKED.search(response.text[:20000]):
        raise RuntimeError(f"bot check or block page at {url}")
    return response.text


def issue_html(client: httpx.Client, newsletter: dict, entry) -> str:
    if newsletter["text"] == "page":
        page = BeautifulSoup(get(client, entry["link"]), "html.parser")
        body = page.select_one(newsletter.get("content", "article"))
        if body is None:
            raise RuntimeError(f"no {newsletter.get('content', 'article')!r} on {entry['link']}")
        return str(body)
    return max([c.value for c in entry.get("content", [])] + [entry.get("summary", "")], key=len)


def links(body: str, skip_domains: set[str], textless: bool) -> list[tuple[str, str]]:
    """The issue's outgoing links as (url, text), in order, each URL once."""
    soup = BeautifulSoup(body, "html.parser")
    found: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        url, text = a["href"].strip(), a.get_text(" ", strip=True)
        if not url.startswith(("http://", "https://")) or SKIP_LINK.search(url) or a.find_parent("figure"):
            continue
        if base_domain(url) in skip_domains or is_profile(url) or urlparse(url).hostname in PODCAST_HOSTS:
            continue
        if not text and (not textless or a.find("img")):
            continue
        if url not in found or (text and not found[url]):
            found[url] = text
    return list(found.items())


def unroll(client: httpx.Client, newsletter: dict) -> tuple[list[Issue], int, bool]:
    """Return the issues of the last DAYS days, the link count of the latest issue, and staleness."""
    parsed = feedparser.parse(get(client, newsletter["feed"]))
    if not parsed.version:
        raise RuntimeError("feed is not RSS or Atom")
    if not parsed.entries:
        raise RuntimeError("feed has no entries")
    own_domains = {base_domain(u) for u in (newsletter["feed"], parsed.feed.get("link", "")) if u}
    own_domains |= set(newsletter.get("skip_domains", []))
    textless = newsletter.get("textless_links", False)
    now = dt.datetime.now(dt.UTC)
    issues, latest_links, stale = [], None, False
    for entry in parsed.entries:
        when = entry.get("published_parsed") or entry.get("updated_parsed")
        published = dt.datetime(*when[:6], tzinfo=dt.UTC) if when else now
        if latest_links is not None and (now - published).days > DAYS:
            continue
        found = links(issue_html(client, newsletter, entry), own_domains | {base_domain(entry["link"])}, textless)
        if latest_links is None:  # feeds list the newest issue first
            latest_links = len(found)
            stale = (now - published).days > STALE_DAYS
        if (now - published).days <= DAYS:
            issues.append(Issue(entry.get("title", ""), entry["link"], published, found))
    return issues, latest_links or 0, stale


def page_title(head: str) -> str | None:
    soup = BeautifulSoup(head, "html.parser")
    for attrs in ({"property": "og:title"}, {"name": "twitter:title"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content", "").strip():
            return re.sub(r"\s+", " ", tag["content"]).strip()
    if soup.title and soup.title.get_text(strip=True):
        return re.sub(r"\s+", " ", soup.title.get_text()).strip()
    return None


async def fetch_title(client: httpx.AsyncClient, url: str) -> str | None:
    """The page's title, or None if the page can't be fetched, is blocked, or isn't HTML."""
    try:
        async with client.stream("GET", url) as response:
            if response.status_code != 200 or "html" not in response.headers.get("content-type", ""):
                return None
            head = b""
            async for chunk in response.aiter_bytes():
                head += chunk
                if len(head) > TITLE_BYTES or b"</head>" in head.lower():
                    break
    except (httpx.HTTPError, UnicodeError):
        return None
    title = page_title(head.decode(response.encoding or "utf-8", "replace"))
    # judge the title, not the page: many normal pages mention "captcha" in their scripts
    return None if not title or BLOCK_TITLE.search(title) else title


async def fetch_titles(urls: list[str]) -> dict[str, str | None]:
    limit = asyncio.Semaphore(TITLE_FETCHES)
    async with httpx.AsyncClient(http2=True, headers=HEADERS, follow_redirects=True, timeout=15) as client:
        async def one(url: str) -> tuple[str, str | None]:
            async with limit:
                return url, await fetch_title(client, url)
        return dict(await asyncio.gather(*(one(u) for u in urls)))


def update_titles(cache: dict, issues: list[Issue]) -> tuple[int, int]:
    """Fetch the titles of links not in the cache (or failed more than TITLE_RETRY_DAYS ago)."""
    now = dt.datetime.now(dt.UTC)
    todo = set()
    for issue in issues:
        for url, _ in issue.links:
            if (urlparse(url).hostname or "").removeprefix("www.") in NO_TITLE_HOSTS:
                continue
            cached = cache.get(url)
            if cached is None or (cached["title"] is None
                                  and (now - dt.datetime.fromisoformat(cached["checked"])).days >= TITLE_RETRY_DAYS):
                todo.add(url)
    found = asyncio.run(fetch_titles(sorted(todo))) if todo else {}
    for url, title in found.items():
        cache[url] = {"title": title, "checked": now.isoformat(timespec="seconds")}
    return len(todo), sum(1 for t in found.values() if t)


def item_title(url: str, text: str, cache: dict) -> str:
    """The page title, unless it's missing or says less than the link text (generic, or 1-2 words)."""
    title = (cache.get(url) or {}).get("title")
    weak = not title or GENERIC_TITLE.match(title) or (len(title.split()) <= 2 and len(text.split()) >= 3)
    if title and not weak:
        return title
    host = (urlparse(url).hostname or "").removeprefix("www.")
    if title and not text:
        return title
    if host in ("x.com", "twitter.com") and "/status/" in url:
        return f"Post by @{urlparse(url).path.split('/')[1]} on X" + (f": {text}" if text else "")
    return f"{text} ({host})" if text else url


def write_feed(newsletter: dict, issues: list[Issue], path: pathlib.Path, site_url: str, titles: dict) -> int:
    fg = FeedGenerator()
    fg.title(f"{newsletter['name']} (unrolled)")
    fg.link(href=newsletter["feed"], rel="alternate")
    fg.link(href=f"{site_url}/{path.name}", rel="self")
    fg.description(f"One item per link in {newsletter['name']}, unrolled from {newsletter['feed']}")
    fg.language("en")
    count = 0
    for issue in sorted(issues, key=lambda i: i.published):
        source = f'{html.escape(newsletter["name"])}: <a href="{html.escape(issue.link)}">{html.escape(issue.title)}</a>'
        for url, text in issue.links:
            # The "v2:" prefix was added once on 2026-12-10 so Feedly re-ingests the items with page
            # titles (it keeps the title of a guid it has seen). Changing the guid scheme again makes
            # every feed reader load all items a second time.
            guid = f"v2:{issue.link}#{url}"
            fe = fg.add_entry(order="append")
            fe.id(guid)
            fe.guid(guid, permalink=False)
            fe.title(item_title(url, text, titles))
            fe.link(href=url)
            fe.published(issue.published)
            linked = f"Linked as “{html.escape(text)}” in " if text else "Linked in "
            fe.description(f"<p>{linked}{source}</p>")
            count += 1
    fg.rss_file(str(path), pretty=True)
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("config", nargs="?", default="newsletters.toml")
    parser.add_argument("--out", default="site")
    parser.add_argument("--site-url", default="https://dim0x69.github.io/newsletter-unroll")
    parser.add_argument("--cache", default="titles.json", help="JSON cache of page titles, read and updated")
    args = parser.parse_args()
    with open(args.config, "rb") as f:
        newsletters = tomllib.load(f)["newsletter"]
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cache_path = pathlib.Path(args.cache)
    titles = json.loads(cache_path.read_text()) if cache_path.exists() else {}

    results, failed = [], False  # (newsletter, path, issues or None, status)
    with httpx.Client(http2=True, headers=HEADERS, follow_redirects=True, timeout=30) as client:
        for newsletter in newsletters:
            name, path = newsletter["name"], out / f"{newsletter.get('slug', slug(newsletter['name']))}.xml"
            minimum = newsletter.get("min_links", DEFAULT_MIN_LINKS)
            try:
                issues, latest_links, stale = unroll(client, newsletter)
                if latest_links < minimum:
                    raise RuntimeError(f"latest issue has only {latest_links} links (minimum {minimum})")
                status = "ok" + (f" (no new issue for over {STALE_DAYS} days)" if stale else "")
                print(f"ok     {name}: {len(issues)} issues, latest issue {latest_links} links")
                if stale:
                    print(f"::warning title=Newsletter quiet::{name}: no new issue for over {STALE_DAYS} days")
                results.append((newsletter, path, issues, status))
            except (httpx.HTTPError, RuntimeError, KeyError) as error:
                failed = True
                status = f"**FAILED**: {error}"
                print(f"FAILED {name}: {error}")
                print(f"::error title=Newsletter failed::{name}: {error}")
                try:  # keep the last good feed online
                    previous = client.get(f"{args.site_url}/{path.name}")
                    if previous.status_code == 200:
                        path.write_bytes(previous.content)
                        status += " (kept the previously published feed)"
                except httpx.HTTPError:
                    pass
                results.append((newsletter, path, None, status))

    all_issues = [issue for _, _, issues, _ in results if issues for issue in issues]
    fetched, with_title = update_titles(titles, all_issues)
    print(f"titles: fetched {fetched} new pages, {with_title} with a title; {len(titles)} in cache")
    cache_path.write_text(json.dumps(titles, indent=0, sort_keys=True))

    rows = []
    for newsletter, path, issues, status in results:
        items = write_feed(newsletter, issues, path, args.site_url, titles) if issues is not None else 0
        rows.append((newsletter["name"], path.name, status, items))

    links = "".join(f'<li><a href="{p}">{html.escape(n)}</a> ({i} links)</li>' for n, p, _, i in rows if (out / p).exists())
    (out / "index.html").write_text(
        f"<!doctype html><meta charset=utf-8><title>newsletter-unroll</title>"
        f"<h1>newsletter-unroll</h1><p>Security newsletters, one RSS item per link. "
        f'Source: <a href="https://github.com/dim0x69/newsletter-unroll">github.com/dim0x69/newsletter-unroll</a></p>'
        f"<ul>{links}</ul>", encoding="utf-8")
    table = ["| Newsletter | Feed | Result | Links |", "|---|---|---|---|"]
    table += [f"| {n} | `{p}` | {s} | {i} |" for n, p, s, i in rows]
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as f:
            f.write("\n".join(table) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
