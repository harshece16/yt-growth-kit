# yt-growth-kit

A free YouTube growth toolkit in one Python file. It reads YouTube's own APIs and tells you what to
change to get more views: which videos to follow up, where viewers leave, which searches find you,
when to publish, and which competitor videos are beating their own channel's usual.

No paid plan, no server, no account with anyone but Google. Python 3.11+, standard library only.

![The report page, made from the built-in demo data](docs/report.png)

## What it does

| Command | What you get | Needs sign-in |
|---|---|---|
| `keywords "seed"` | YouTube's search-box suggestions; the top ones scored for demand, competition and how many small channels rank | no |
| `outliers REF` | A channel's videos against its own usual views (2x and up is an outlier) | no |
| `compete SLUG add @a @b` / `ideas SLUG` | A competitor list, and their recent videos that beat their own usual by 2x or more | no |
| `video URL` | Views per hour, outlier score, tags, and an SEO and title checklist for any public video | no |
| `title "text"` | A title checklist | no |
| `trending` | Most popular videos in a region, by category | no |
| `audit SLUG` | Your own analytics read for you: retention, swipe-away rate on Shorts, traffic sources, search terms, best publish slot, best subscriber-converting video | yes |
| `report` | One HTML page with all of the above for every channel you have signed in | yes |

"No" still needs either a free API key in `YT_API_KEY` or one signed-in channel, because YouTube's
Data API does not answer anonymous calls. `REF` is a signed-in name, an `@handle`, a `UC...` id or a
channel URL. Put `--json` before the command for JSON.

```
python3 ytg.py report --demo --out demo.html    # try the report with made-up data, no setup
python3 ytg.py audit demo                       # the same data as text
python3 ytg.py selftest
```

## What it looks like

`audit` reads your analytics and says what to change, most urgent first. This is the built-in demo
channel (made-up numbers):

![audit: a ranked list of fixes, then the top videos](docs/audit.png)

`outliers` on any public channel shows which videos beat that channel's own usual:

![outliers: a channel's videos ranked against its usual views](docs/outliers.png)

`video` scores one public video's title and search basics:

![video: views per hour, outlier score, title and SEO checklists](docs/video.png)

`keywords` turns one seed into search-box suggestions and scores the top ones:

![keywords: suggestions scored for demand and competition](docs/keywords.png)

The last three are real output on public data, captured on 26 December 2026.

## Sign in (once per channel, read-only)

1. In [Google Cloud Console](https://console.cloud.google.com/) make a project and enable
   **YouTube Data API v3** and **YouTube Analytics API**.
2. Create an OAuth client of type **Desktop app** and save its JSON as `~/.config/ytg/client.json`.
   Add your Google account as a test user on the consent screen.
3. `python3 ytg.py auth mychannel`, open the printed link in the browser where that channel is
   signed in, and approve. The tool asks only for read access (`youtube.readonly`,
   `yt-analytics.readonly`); it cannot change or upload anything.

Repeat step 3 with another name for each channel. A refresh token is saved per channel in
`~/.config/ytg/` with owner-only permissions. Google expires refresh tokens of an app left in
"Testing" after 7 days; publish the consent screen to "In production" to keep them.

Settings: `YTG_CONF` (sign-in folder), `YTG_DATA` (report and view snapshots, default
`~/.local/share/ytg`), `YTG_REGION` (default `US`), `YT_API_KEY`.

## How the numbers are made

- **Outlier score** is a video's lifetime views over the median of the channel's other videos of the
  same format (Shorts against Shorts, long against long). A video a few days old reads low.
- **Keyword score** is `(demand + 100 - competition) / 2`, read off the current top 15 results:
  demand from their median views a day, competition from the median subscriber count of the channels
  ranking and how many titles already contain the phrase. These are proxies. Nobody outside YouTube
  has real search volume, and this tool does not pretend to.
- **Views an hour** in the report is measured between two runs of `report` (it keeps a small
  snapshot file); on the first run it is the lifetime average.
- **Advice** comes from fixed rules over your numbers (for example: Shorts where under 60% of viewers
  stay, a retention drop of 35% in the first tenth of a video). The thresholds are in `tips()` and
  are rules of thumb, not YouTube guidance.
- **Quota**: every call here costs 1 unit of the free 10,000 a day. Search goes through
  [yt-dlp](https://github.com/yt-dlp/yt-dlp) instead of the API's 100-unit search, so `keywords`
  scoring needs `yt-dlp` installed. A five-channel report uses about 25 units.

## What it cannot do

- **Impressions and click-through rate.** YouTube's Analytics API refuses those metrics; they exist
  only in YouTube Studio. So there is no thumbnail CTR advice here.
- **Real search volume**, as above.
- **Thumbnail scoring, AI titles or ideas, earnings estimates, A/B tests.** Not built.
- **Shorts are guessed by length** (180 seconds or less), so a short horizontal video is counted as
  a Short.
- It has been run on small channels only. The advice thresholds are untested on large ones.

Open items are in the [issues](../../issues).

## Compared with paid tools

It covers the parts of tools like vidIQ and TubeBuddy that rest on public data and your own
analytics: keyword ideas, outliers, competitor tracking, a per-video scorecard, trending, a channel
audit. It does not copy their code or call their services, and their scores come from data this tool
does not have, so numbers will differ. Not affiliated with vidIQ, TubeBuddy or YouTube.

MIT licence.
