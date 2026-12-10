# newsletter-unroll

Unrolls security newsletters into their links: one RSS feed per newsletter, one item per relevant link, published on GitHub Pages so a feed reader (e.g. Feedly) can ingest them.

**Feeds:** https://dim0x69.github.io/newsletter-unroll/

## How it works

`newsletters.toml` lists the newsletters: their own RSS or Atom feed, and whether the full issue is in the feed or only on the issue's web page.

`scripts/unroll.py` takes each newsletter's issues of the last 30 days and turns every relevant link into an RSS item: title = link text, link = URL, description = the issue it came from. It leaves out links to the newsletter's own site, bare social profiles, share and subscribe links, podcast apps, images, and any `skip_domains` of the newsletter. No newsletter text is copied.

The `unroll` workflow runs every 6 hours (and on changes to the list, the script or the workflow) and deploys the feeds to GitHub Pages.

## Failures

**The workflow fails if any newsletter can't be fetched or its latest issue yields fewer links than its minimum** (default 5). The other feeds are still published, and the failed newsletter keeps its previously published feed. GitHub sends failed scheduled runs to the user who last changed the schedule; check that *Settings → Notifications → Actions* has notifications for failed workflows switched on.

A newsletter with no new issue for 45 days is only a warning.

## Run locally

```sh
uv run scripts/unroll.py --out site
```

The script runs on uv's own Python build, not the system Python: WordPress.com answers the older OpenSSL of Ubuntu's system Python with a "Checking your browser..." page.
