# /// script
# requires-python = ">=3.13"
# dependencies = ["feedparser"]
# ///
"""Summarise each fetched file: RSS/Atom feed stats, or HTML page stats and bot-block markers.

Usage: uv run scripts/check.py OUTDIR
"""
import pathlib
import re
import sys
from html import unescape

import feedparser

BLOCK = re.compile(r"checking your browser|just a moment|cf-chl|captcha|access denied|are you a robot|datadome|px-captcha|unusual activity", re.I)
LINK = re.compile(r"<a\s[^>]*href", re.I)


def feed(raw: bytes) -> str | None:
    parsed = feedparser.parse(raw)
    if not parsed.version:  # not RSS or Atom
        return None
    if not parsed.entries:
        return f"feed ({parsed.version}): 0 items"
    first = parsed.entries[0]
    full = max((c.value for c in first.get("content", [])), key=len, default="")
    excerpt = first.get("summary", "")
    links = len(LINK.findall(full or excerpt))
    return (f"feed ({parsed.version}): {len(parsed.entries)} items, latest {first.get('title', '')[:45]!r}: "
            f"full={len(full)} excerpt={len(excerpt)} links={links}")


def page(raw: bytes) -> str:
    html = raw.decode("utf-8", "replace")
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    body = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", body))).strip()
    heads = [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r"<h[23][^>]*>(.*?)</h[23]>", html, re.S)]
    marks = sorted({m.lower() for m in BLOCK.findall(html[:200000])})
    return (f"page: title={unescape(title.group(1).strip())[:45] if title else ''!r} text={len(text)} "
            f"links={len(LINK.findall(html))} headings={heads[:8]} block_markers={marks}")


for path in sorted(pathlib.Path(sys.argv[1]).glob("*.out")):
    raw = path.read_bytes()
    print(path.stem, feed(raw) or page(raw))
