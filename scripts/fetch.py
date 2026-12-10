# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx[http2,brotli,zstd]"]
#
# [tool.uv]
# python-preference = "only-managed"
# ///
"""Fetch every URL in a list file (comments skipped) into OUTDIR/NN.out with browser-like headers.

Usage: uv run scripts/fetch.py urls.txt OUTDIR
Prints one line per URL: NN http_status bytes http_version url

Runs on uv's own Python build (python-preference = only-managed), not the system Python:
WordPress.com blocks the TLS handshake of the older system OpenSSL (Ubuntu 24.04: 3.0) with
"Checking your browser...", but lets the newer OpenSSL of uv's builds through.
"""
import pathlib
import sys

import httpx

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


def main(list_file: str, outdir: str) -> None:
    out = pathlib.Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    urls = [line.strip() for line in pathlib.Path(list_file).read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")]
    with httpx.Client(http2=True, headers=HEADERS, follow_redirects=True, timeout=25) as client:
        for n, url in enumerate(urls, 1):
            try:
                response = client.get(url)
            except httpx.HTTPError as error:
                print(f"{n:02d} ERR {type(error).__name__} {url}")
                continue
            (out / f"{n:02d}.out").write_bytes(response.content)
            print(f"{n:02d} {response.status_code} {len(response.content)} {response.http_version} {url}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
