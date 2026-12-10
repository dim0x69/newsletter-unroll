# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx[http2,brotli,zstd]", "feedparser", "beautifulsoup4"]
#
# [tool.uv]
# python-preference = "only-managed"
# ///
"""Check that every newsletter in newsletters.toml can be fetched and its latest issue extracted.

Usage: uv run scripts/check_newsletters.py [newsletters.toml]

For each newsletter: fetch the feed, take the latest issue, get its full text (from the feed entry,
or from the issue's web page), and count the story links in it. Exits 1 if any newsletter fails,
so a scheduled workflow run fails and GitHub notifies.

Runs on uv's own Python build (python-preference = only-managed), not the system Python:
WordPress.com blocks the TLS handshake of the older system OpenSSL (Ubuntu 24.04: 3.0) with
"Checking your browser...", but lets the newer OpenSSL of uv's builds through.
"""
import datetime as dt
import os
import re
import sys
import tomllib
from dataclasses import dataclass

import feedparser
import httpx
from bs4 import BeautifulSoup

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
DEFAULT_MIN_LINKS = 5
STALE_DAYS = 45  # only a warning: a quiet newsletter is not a broken one


@dataclass
class Result:
    name: str
    ok: bool
    detail: str
    issue: str = ""
    links: int = 0
    stale: bool = False


def story_links(html: str, textless: bool = False) -> int:
    """Links with an http(s) target and, unless textless, visible text (so icons and logos don't count)."""
    soup = BeautifulSoup(html, "html.parser")
    return sum(1 for a in soup.find_all("a", href=True)
               if a["href"].startswith(("http://", "https://")) and (textless or a.get_text(strip=True)))


def get(client: httpx.Client, url: str) -> str:
    response = client.get(url)
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code} for {url}")
    if BLOCKED.search(response.text[:20000]):
        raise RuntimeError(f"bot check or block page at {url}")
    return response.text


def check(client: httpx.Client, newsletter: dict) -> Result:
    name = newsletter["name"]
    min_links = newsletter.get("min_links", DEFAULT_MIN_LINKS)
    try:
        parsed = feedparser.parse(get(client, newsletter["feed"]))
        if not parsed.version:
            return Result(name, False, "feed is not RSS or Atom")
        if not parsed.entries:
            return Result(name, False, "feed has no entries")
        latest = parsed.entries[0]
        issue = latest.get("title", "")
        if newsletter["text"] == "page":
            html = get(client, latest["link"])
        else:
            html = max([c.value for c in latest.get("content", [])] + [latest.get("summary", "")], key=len)
        links = story_links(html, newsletter.get("textless_links", False))
        published = latest.get("published_parsed") or latest.get("updated_parsed")
        stale = bool(published) and (dt.datetime.now(dt.UTC) - dt.datetime(*published[:6], tzinfo=dt.UTC)).days > STALE_DAYS
        if links < min_links:
            return Result(name, False, f"only {links} story links (minimum {min_links})", issue, links, stale)
        return Result(name, True, "ok", issue, links, stale)
    except (httpx.HTTPError, RuntimeError, KeyError) as error:
        return Result(name, False, f"{type(error).__name__}: {error}")


def main(config: str) -> int:
    with open(config, "rb") as f:
        newsletters = tomllib.load(f)["newsletter"]
    with httpx.Client(http2=True, headers=HEADERS, follow_redirects=True, timeout=30) as client:
        results = [check(client, n) for n in newsletters]

    lines = ["| Newsletter | Result | Latest issue | Story links |", "|---|---|---|---|"]
    for r in results:
        status = "ok" if r.ok else f"**FAILED**: {r.detail}"
        if r.stale:
            status += f" (no new issue for over {STALE_DAYS} days)"
        lines.append(f"| {r.name} | {status} | {r.issue[:60]} | {r.links} |")
        print(f"{'ok    ' if r.ok else 'FAILED'} {r.name}: {r.detail} | {r.issue[:60]} | {r.links} links")
        if not r.ok:
            print(f"::error title=Newsletter failed::{r.name}: {r.detail}")
        elif r.stale:
            print(f"::warning title=Newsletter quiet::{r.name}: no new issue for over {STALE_DAYS} days")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as f:
            f.write("\n".join(lines) + "\n")
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "newsletters.toml"))
