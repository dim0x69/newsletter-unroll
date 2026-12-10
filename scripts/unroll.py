# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx[http2,brotli,zstd]", "feedparser", "beautifulsoup4", "feedgen"]
#
# [tool.uv]
# python-preference = "only-managed"
# ///
"""Unroll the newsletters in newsletters.toml into one RSS feed per newsletter, one item per link.

Usage: uv run scripts/unroll.py [newsletters.toml] [--out site] [--site-url URL]

Each relevant outgoing link of an issue becomes an item: title = the link text, link = the URL,
description = the issue it came from. Left out: links to the newsletter's own site, bare social
profiles, share and subscribe links, podcast apps, images and links that only wrap an image, and the
newsletter's skip_domains. No newsletter text is copied.

Exits 1 if any newsletter fails (fetch error, bot check, not a feed, or fewer links in its latest
issue than its minimum), so a scheduled run fails and GitHub notifies. A failed newsletter keeps its
previously published feed, copied from --site-url, so feed readers don't lose it.

Runs on uv's own Python build (python-preference = only-managed), not the system Python:
WordPress.com blocks the TLS handshake of the older system OpenSSL (Ubuntu 24.04: 3.0) with
"Checking your browser...", but lets the newer OpenSSL of uv's builds through.
"""
import argparse
import datetime as dt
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


def write_feed(newsletter: dict, issues: list[Issue], path: pathlib.Path, site_url: str) -> int:
    fg = FeedGenerator()
    fg.title(f"{newsletter['name']} (unrolled)")
    fg.link(href=newsletter["feed"], rel="alternate")
    fg.link(href=f"{site_url}/{path.name}", rel="self")
    fg.description(f"One item per link in {newsletter['name']}, unrolled from {newsletter['feed']}")
    fg.language("en")
    count = 0
    for issue in sorted(issues, key=lambda i: i.published):
        source = f'From {html.escape(newsletter["name"])}: <a href="{html.escape(issue.link)}">{html.escape(issue.title)}</a>'
        for url, text in issue.links:
            guid = f"{issue.link}#{url}"
            fe = fg.add_entry(order="append")
            fe.id(guid)
            fe.guid(guid, permalink=False)
            fe.title(text or url)
            fe.link(href=url)
            fe.published(issue.published)
            fe.description(source)
            count += 1
    fg.rss_file(str(path), pretty=True)
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("config", nargs="?", default="newsletters.toml")
    parser.add_argument("--out", default="site")
    parser.add_argument("--site-url", default="https://dim0x69.github.io/newsletter-unroll")
    args = parser.parse_args()
    with open(args.config, "rb") as f:
        newsletters = tomllib.load(f)["newsletter"]
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    rows, failed = [], False
    with httpx.Client(http2=True, headers=HEADERS, follow_redirects=True, timeout=30) as client:
        for newsletter in newsletters:
            name, path = newsletter["name"], out / f"{newsletter.get('slug', slug(newsletter['name']))}.xml"
            minimum = newsletter.get("min_links", DEFAULT_MIN_LINKS)
            try:
                issues, latest_links, stale = unroll(client, newsletter)
                if latest_links < minimum:
                    raise RuntimeError(f"latest issue has only {latest_links} links (minimum {minimum})")
                items = write_feed(newsletter, issues, path, args.site_url)
                status = "ok" + (f" (no new issue for over {STALE_DAYS} days)" if stale else "")
                print(f"ok     {name}: {len(issues)} issues, {items} links, latest issue {latest_links} links")
                if stale:
                    print(f"::warning title=Newsletter quiet::{name}: no new issue for over {STALE_DAYS} days")
            except (httpx.HTTPError, RuntimeError, KeyError) as error:
                failed, items = True, 0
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
            rows.append((name, path.name, status, items))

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
