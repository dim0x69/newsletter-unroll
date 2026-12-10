# newsletter-unroll

Unrolls security newsletters into their stories: one RSS item per linked story, one feed per newsletter, published on GitHub Pages so a feed reader can ingest them.

**Status:** test only. The `fetch-test` workflow checks whether a GitHub-hosted runner can fetch the newsletters' RSS feeds and pages (`urls.txt`).

Run it from the Actions tab, or with `gh workflow run fetch-test`. Locally: `uv run scripts/fetch.py urls.txt out && uv run scripts/check.py out`.

The fetch script runs on uv's own Python build, not the system Python: WordPress.com answers the older OpenSSL of Ubuntu's system Python with a "Checking your browser..." page.
