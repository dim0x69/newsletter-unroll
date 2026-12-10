# newsletter-unroll

Unrolls security newsletters into their stories: one RSS item per linked story, one feed per newsletter, published on GitHub Pages so a feed reader can ingest them.

## Newsletters

`newsletters.toml` lists the newsletters: their own feed, and whether the full issue is in the feed or only on the issue's web page.

## Check

The `check-newsletters` workflow runs daily (and on changes to the list or the script). It fetches each newsletter's latest issue and counts its story links. **It fails if any newsletter can't be fetched or yields fewer story links than its minimum**, so a broken source shows up as a failed run. GitHub sends failed scheduled runs to the user who last changed the schedule; check that *Settings → Notifications → Actions* has notifications for failed workflows switched on.

A newsletter with no new issue for 45 days is only a warning.

Locally: `uv run scripts/check_newsletters.py`.

The script runs on uv's own Python build, not the system Python: WordPress.com answers the older OpenSSL of Ubuntu's system Python with a "Checking your browser..." page.
