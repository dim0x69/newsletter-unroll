# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Summarise each fetched file: RSS/Atom feed stats, or HTML page stats and bot-block markers."""
import pathlib, re, sys
import xml.etree.ElementTree as ET
from html import unescape

ATOM = "{http://www.w3.org/2005/Atom}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
BLOCK = re.compile(r"just a moment|cf-chl|captcha|access denied|are you a robot|datadome|px-captcha|unusual activity", re.I)


def feed(raw: bytes) -> str | None:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return None
    items = root.findall(".//item") or root.findall(f".//{ATOM}entry")
    if not items:
        return "feed: 0 items"
    first = items[0]
    full = first.findtext(CONTENT) or first.findtext(f"{ATOM}content") or ""
    desc = first.findtext("description") or first.findtext(f"{ATOM}summary") or ""
    links = len(re.findall(r"<a\s[^>]*href", unescape(full or desc)))
    title = first.findtext("title") or first.findtext(f"{ATOM}title") or ""
    return f"feed: {len(items)} items, latest {title[:45]!r}: full={len(full)} excerpt={len(desc)} links={links}"


def page(raw: bytes) -> str:
    html = raw.decode("utf-8", "replace")
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    body = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", body))).strip()
    heads = [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r"<h[23][^>]*>(.*?)</h[23]>", html, re.S)]
    links = len(re.findall(r"<a\s[^>]*href", html))
    marks = sorted({m.lower() for m in BLOCK.findall(html[:200000])})
    return (f"page: title={unescape(title.group(1).strip())[:45] if title else ''!r} text={len(text)} "
            f"links={links} headings={heads[:8]} block_markers={marks}")


for path in sorted(pathlib.Path(sys.argv[1]).glob("*.out")):
    raw = path.read_bytes()
    print(path.stem, feed(raw) or page(raw))
