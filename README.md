# newsletter-unroll

Unrolls security newsletters into their stories: one RSS item per linked story, one feed per newsletter, published on GitHub Pages so a feed reader can ingest them.

**Status:** test only. The `fetch-test` workflow checks whether a GitHub-hosted runner can fetch the newsletters' RSS feeds and pages (`urls.txt`).

Run it from the Actions tab, or with `gh workflow run fetch-test`.
