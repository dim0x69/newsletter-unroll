# newsletter-unroll

Unrolls security newsletters into their links: one RSS feed per newsletter, one item per relevant link, published on GitHub Pages so a feed reader (e.g. Feedly) can ingest them.

**Feeds:** https://dim0x69.github.io/newsletter-unroll/

## How it works

`newsletters.toml` lists the newsletters: their own RSS or Atom feed, and whether the full issue is in the feed or only on the issue's web page.

`scripts/unroll.py` takes each newsletter's issues of the last 30 days and turns every relevant link into an RSS item: title = the linked page's title, link = URL, description = the link text and the issue it came from. It leaves out links to the newsletter's own site, bare social profiles, share and subscribe links, podcast apps, images, and any `skip_domains` of the newsletter. No newsletter text is copied.

**Titles** come from each linked page (`og:title`, `twitter:title` or `<title>`). Each URL is fetched once; the titles are cached in `titles.json`, which the workflow publishes with the feeds and downloads again on the next run. Where a page can't be fetched (paywall, bot check, login wall like X) or only has a generic title, the item title is the link text and the domain, e.g. `said (reuters.com)`; pages without a title are retried after 7 days.

The `unroll` workflow runs every 6 hours (and on changes to the list, the script or the workflow) and deploys the feeds to GitHub Pages.

## Failures

**The workflow fails if any newsletter can't be fetched or its latest issue yields fewer links than its minimum** (default 5). The other feeds are still published, and the failed newsletter keeps its previously published feed. GitHub sends failed scheduled runs to the user who last changed the schedule; check that *Settings → Notifications → Actions* has notifications for failed workflows switched on.

A newsletter with no new issue for 45 days is only a warning.

## Scraping notes

What worked and what didn't when fetching newsletters and linked pages (TLS and bot checks, paywalls, Feedly's limits) is written down at the top of `scripts/unroll.py`. Read it before changing how pages are fetched.

## Run locally

```sh
uv run scripts/unroll.py --out site
```

The script runs on uv's own Python build, not the system Python: WordPress.com answers the older OpenSSL of Ubuntu's system Python with a "Checking your browser..." page.
