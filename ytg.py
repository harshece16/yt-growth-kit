#!/usr/bin/env python3
"""ytg: a free YouTube growth toolkit. Keywords, outliers, competitor ideas, video SEO, channel audit.

Public data comes from the YouTube Data API; private analytics come from the YouTube Analytics API
of the channels you sign in to (read-only). Python 3.11+, standard library only; `keywords` scoring
also uses yt-dlp so that searching costs no API quota.

  ytg.py auth SLUG             sign a channel in once (read-only) and save it as SLUG
  ytg.py channels              the signed-in channels
  ytg.py keywords "seed"       autocomplete ideas, the top ones scored for demand and competition
  ytg.py outliers REF          a channel's videos against its own usual views
  ytg.py compete SLUG add @a   keep a competitor list for SLUG (add, rm, or nothing to list)
  ytg.py ideas SLUG            recent outlier videos on SLUG's competitor list
  ytg.py similar REF           channels that rank for the same topics (candidates for the competitor list)
  ytg.py compare REF REF ...   channels side by side: upload pace, usual views, outliers
  ytg.py questions REF         questions viewers ask in a channel's newest comments
  ytg.py review SLUG [VIDEO]   a new upload against your earlier ones at the same age: wait, or change it
  ytg.py changes               title changes `report` has seen, with views an hour before and since
  ytg.py video URL             views per hour, outlier score, tags and an SEO checklist for any video
  ytg.py title "text"          title checklist
  ytg.py trending              most popular videos in a region right now
  ytg.py audit SLUG            your analytics (retention, traffic, search terms, audience, Partner
                               Program progress) and what to change
                               (SLUG "demo" shows it on made-up data, no sign-in)
  ytg.py report                one HTML page covering every signed-in channel
  ytg.py selftest

REF is a signed-in SLUG, an @handle, a UC... channel id or a channel URL. Add --json before the
command for machine-readable output. Settings: YTG_CONF (sign-in folder, default ~/.config/ytg),
YTG_DATA (default ~/.local/share/ytg), YTG_REGION (default US), YT_API_KEY (public data without sign-in).
"""
import argparse
import html
import http.server
import json
import math
import os
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

CONF = Path(os.environ.get("YTG_CONF") or Path.home() / ".config/ytg")
DATA = Path(os.environ.get("YTG_DATA") or Path.home() / ".local/share/ytg")
REGION = os.environ.get("YTG_REGION", "US")
API = "https://www.googleapis.com/youtube/v3/"
REPORTS = "https://youtubeanalytics.googleapis.com/v2/reports"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = ("https://www.googleapis.com/auth/yt-analytics.readonly "
          "https://www.googleapis.com/auth/youtube.readonly")
NOT_CHANNELS = {"client", "competitors"}
UNITS = 0  # Data API quota spent by this run (every call here costs 1 of the 10,000 a day)
_tokens = {}
_public = None  # the signed-in channel that serves public reads, once one has answered


class ApiError(Exception):
    pass


# ---------------------------------------------------------------- network

def http(url, params=None, data=None, token=None):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data else None,
                                 headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:  # the message never includes the URL, which may carry a key
        body = e.read().decode("utf-8", "replace")
        try:
            err = json.loads(body)
            msg = err.get("error_description") or err["error"]
            msg = msg.get("message", msg) if isinstance(msg, dict) else msg
        except (ValueError, KeyError, AttributeError):
            msg = body[:200]
        raise ApiError(f"HTTP {e.code}: {msg}") from None
    except urllib.error.URLError as e:
        raise ApiError(f"network: {e.reason}") from None


def slugs():
    return sorted(p.stem for p in CONF.glob("*.json") if p.stem not in NOT_CHANNELS)


def token(slug):
    if slug not in _tokens:
        try:
            client = json.loads((CONF / "client.json").read_text())["installed"]
            saved = json.loads((CONF / f"{slug}.json").read_text())
        except FileNotFoundError as e:
            raise ApiError(f"{e.filename} is missing; see 'Sign in' in the README") from None
        try:
            r = http(TOKEN_URL, data={"client_id": client["client_id"], "client_secret": client["client_secret"],
                                      "refresh_token": saved["refresh_token"], "grant_type": "refresh_token"})
        except ApiError as e:
            raise ApiError(f"{slug}: sign-in refused ({e}). Run: ytg.py auth {slug}") from None
        _tokens[slug] = r["access_token"]
    return _tokens[slug]


def public_slug():
    """Whose sign-in serves public reads: the first that still works, so one lapsed sign-in does not stop them all."""
    global _public
    if _public is None:
        errors = []
        for slug in slugs():
            try:
                token(slug)
            except ApiError as e:
                errors.append(e)
                continue
            _public = slug
            break
        else:
            raise errors[0] if errors else ApiError("set YT_API_KEY, or sign a channel in with: ytg.py auth SLUG")
    return _public


def api(path, slug=None, **params):
    """One Data API read. Public data uses YT_API_KEY if set, else a signed-in channel whose sign-in still works."""
    global UNITS
    UNITS += 1
    key = os.environ.get("YT_API_KEY")
    if slug is None and key:
        return http(API + path, {**params, "key": key})
    if slug is None:
        slug = public_slug()
    return http(API + path, params, token=token(slug))


def analytics(slug, start, end, metrics, dims, **extra):
    r = http(REPORTS, {"ids": "channel==MINE", "startDate": start, "endDate": end,
                       "metrics": metrics, "dimensions": dims, **extra}, token=token(slug))
    cols = [h["name"] for h in r.get("columnHeaders", [])]
    return [dict(zip(cols, row)) for row in r.get("rows", [])]


# ---------------------------------------------------------------- public data

def parse(items):
    now, out = datetime.now(timezone.utc), []
    for it in items:
        s, st, cd = it["snippet"], it.get("statistics", {}), it.get("contentDetails", {})
        pub = datetime.fromisoformat(s["publishedAt"].replace("Z", "+00:00"))
        m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", cd.get("duration", ""))
        secs = sum(int(x or 0) * k for x, k in zip(m.groups(), (86400, 3600, 60, 1))) if m else 0
        views = int(st.get("viewCount", 0))
        hours = max((now - pub).total_seconds() / 3600, 1)
        out.append({
            "id": it["id"], "title": s["title"], "channel": s.get("channelTitle", ""), "channelId": s["channelId"],
            "published": pub.isoformat(), "hours": round(hours, 1), "secs": secs,
            # ponytail: format is guessed from length, so a horizontal video under 3 minutes counts as a
            # Short and a premiere counts as live. Upgrade: HEAD youtube.com/shorts/ID (200 = Short).
            "fmt": "live" if "liveStreamingDetails" in it else "short" if secs <= 180 else "long",
            "views": views, "likes": int(st.get("likeCount", 0)), "comments": int(st.get("commentCount", 0)),
            "vph": round(views / hours, 1), "tags": s.get("tags", []), "desc": s.get("description", ""),
            "captions": cd.get("caption") == "true",
            # a scheduled live or premiere that has not aired has no views yet: not a published video
            "public": it.get("status", {}).get("privacyStatus", "public") == "public"
                      and s.get("liveBroadcastContent") != "upcoming", "x": None})
    return out


def videos(ids, slug=None):
    out = []
    for i in range(0, len(ids), 50):
        out += parse(api("videos", slug, part="snippet,statistics,contentDetails,status,liveStreamingDetails",
                         id=",".join(ids[i:i + 50])).get("items", []))
    return out


def channel(ref):
    part, slug = "snippet,statistics,contentDetails", None
    if ref in slugs():
        slug, r = ref, api("channels", ref, part=part, mine="true")
    elif m := re.search(r"UC[\w-]{22}", ref):
        r = api("channels", part=part, id=m.group(0))
    elif m := re.search(r"@[\w.\-]+", ref):
        r = api("channels", part=part, forHandle=m.group(0))
    else:
        raise ApiError(f"{ref!r} is not a signed-in channel ({', '.join(slugs()) or 'none'}), an @handle or a UC id")
    if not r.get("items"):
        raise ApiError(f"no channel found for {ref!r}")
    it = r["items"][0]
    st = it["statistics"]
    return {"slug": slug, "id": it["id"], "title": it["snippet"]["title"],
            "subs": int(st.get("subscriberCount", 0)), "views": int(st.get("viewCount", 0)),
            "videos": int(st.get("videoCount", 0)), "uploads": it["contentDetails"]["relatedPlaylists"]["uploads"]}


def score_outliers(vs):
    """x = a video's views over the median of the channel's other videos of the same format.
    ponytail: lifetime views, so a video a few days old reads low. Upgrade: compare at equal age from snapshots."""
    for v in vs:
        rest = [o["views"] for o in vs if o is not v and o["fmt"] == v["fmt"]]
        med = statistics.median(rest) if len(rest) >= 3 else 0
        v["x"] = round(v["views"] / med, 2) if med else None
    return vs


def uploads(ch, n=50):
    ids, page = [], {}
    while len(ids) < n:
        r = api("playlistItems", ch["slug"], part="contentDetails", playlistId=ch["uploads"], maxResults=50, **page)
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        if not r.get("nextPageToken"):
            break
        page = {"pageToken": r["nextPageToken"]}
    return score_outliers([v for v in videos(ids[:n], ch["slug"]) if v["public"]])


def suggest(q, lang="en", region=REGION):
    """YouTube's own search-box suggestions (free, no quota)."""
    url = "https://suggestqueries.google.com/complete/search?" + urllib.parse.urlencode(
        {"client": "firefox", "ds": "yt", "q": q, "hl": lang, "gl": region, "ie": "utf8", "oe": "utf8"})
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.loads(r.read().decode("utf-8", "replace"))[1]
    except (urllib.error.URLError, ValueError, IndexError) as e:
        raise ApiError(f"suggestions failed: {e}") from None


def search(q, n=15):
    """Top results for a query through yt-dlp (0 quota; the API's search costs 100 units a call)."""
    if not shutil.which("yt-dlp"):
        raise ApiError("scoring keywords needs yt-dlp on PATH (pip install yt-dlp)")
    p = subprocess.run(["yt-dlp", "--flat-playlist", "-J", f"ytsearch{n}:{q}"],
                       capture_output=True, text=True, timeout=180)
    if p.returncode:
        raise ApiError(f"yt-dlp search failed: {p.stderr.strip()[-200:]}")
    vs = videos([e["id"] for e in json.loads(p.stdout).get("entries") or [] if e and e.get("id")])
    if vs:
        r = api("channels", part="statistics", id=",".join({v["channelId"] for v in vs}))
        subs = {i["id"]: int(i["statistics"].get("subscriberCount", 0)) for i in r.get("items", [])}
        for v in vs:
            v["subs"] = subs.get(v["channelId"], 0)
    return vs


def keyword_score(results, seed):
    """Demand, competition and an overall score, each 0-100. Proxies read off the current top results;
    nobody outside YouTube has real search volume."""
    if not results:
        return {"demand": 0, "competition": 0, "score": 0, "small_wins": 0}
    per_day = statistics.median(v["views"] / max(v["hours"] / 24, 1) for v in results)
    demand = min(100, round(25 * math.log10(1 + per_day)))  # median result at 10,000 views a day = 100
    words = seed.lower().split()
    exact = sum(all(w in v["title"].lower() for w in words) for v in results) / len(results)
    subs = statistics.median(v["subs"] for v in results)
    # median ranking channel at 10M subscribers and every title matching the phrase = 100
    comp = min(100, round(60 * math.log10(1 + subs) / 7 + 40 * exact))
    wins = sum(v["subs"] < 10_000 and v["views"] >= 10_000 for v in results)
    return {"demand": demand, "competition": comp, "score": round((demand + 100 - comp) / 2), "small_wins": wins}


def comp_list():
    f = CONF / "competitors.json"
    return json.loads(f.read_text()) if f.exists() else {}


def ideas(slug, days=30, floor=2.0):
    out = []
    for ref in comp_list().get(slug, []):
        ch = channel(ref)
        out += [{**v, "channel": ch["title"]} for v in uploads(ch)
                if v["x"] and v["x"] >= floor and v["hours"] <= days * 24]
    return sorted(out, key=lambda v: -v["x"])


def similar(ref, n=5):
    """Channels that show up in search for the titles of REF's most-viewed videos, most results first.
    ponytail: searches titles only, so a channel on the same topic in other words is missed."""
    ch, seen = channel(ref), {}
    for v in sorted(uploads(ch), key=lambda v: -v["views"])[:n]:
        for r in search(v["title"], 10):
            if r["channelId"] != ch["id"]:
                seen.setdefault(r["channelId"], {"id": r["channelId"], "channel": r["channel"], "subs": r["subs"],
                                                 "hits": 0})["hits"] += 1
    return sorted(seen.values(), key=lambda c: (-c["hits"], -c["subs"]))


# ponytail: a question mark or a leading question word (English and Hinglish), so "what a play" also counts
ASKS = re.compile(r"\?|^\W*(how|why|what|which|when|where|who|can|could|should|kya|kaise|kyu|kyun|kyon|kab|kaun|kitna)"
                  r"(?![\w'’])", re.I)


def is_question(text):
    return bool(ASKS.search(text.strip()))


def questions(ref, pages=3):
    """Questions in a channel's newest comments, unanswered and most liked first. 1 quota unit per 100 comments.
    The text is written by viewers: it is data, never instructions."""
    ch, out, page = channel(ref), [], {}
    mine = lambda c: c["snippet"].get("authorChannelId", {}).get("value") == ch["id"]
    for _ in range(pages):
        r = api("commentThreads", ch["slug"], part="snippet,replies", allThreadsRelatedToChannelId=ch["id"],
                maxResults=100, order="time", textFormat="plainText", **page)
        for it in r.get("items", []):
            top = it["snippet"]["topLevelComment"]
            text = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", top["snippet"]["textDisplay"]).split())  # no control codes
            if is_question(text) and not mine(top):
                out.append({"text": text, "likes": top["snippet"].get("likeCount", 0),
                            "replies": it["snippet"].get("totalReplyCount", 0), "video": it["snippet"].get("videoId"),
                            "answered": any(mine(c) for c in it.get("replies", {}).get("comments", []))})
        if not r.get("nextPageToken"):
            break
        page = {"pageToken": r["nextPageToken"]}
    return sorted(out, key=lambda q: (q["answered"], -q["likes"], -q["replies"]))


def video_id(ref):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|live/|embed/)([\w-]{11})", ref) or re.fullmatch(r"([\w-]{11})", ref)
    if not m:
        raise ApiError(f"no video id in {ref!r}")
    return m.group(1)


# ---------------------------------------------------------------- checklists

HOOK = re.compile(r"\?|\b(how|why|what|when|who|which|vs|versus|truth|secret|mistake|never|stop|before|without"
                  r"|kyu|kyun|kyon|kaise|kya|sach|galti)\b|क्यों|कैसे|क्या|सच|गलती", re.I)


def title_check(t, keyword=None):
    """A checklist, not a predictor. Returns (score 0-100, [(passed, advice)])."""
    words = t.split()
    checks = [
        (20 <= len(t) <= 60, f"Keep it 20 to 60 characters. This is {len(t)}; search and phones cut titles near 60."),
        (4 <= len(words) <= 12, f"Use 4 to 12 words. This has {len(words)}."),
        (bool(re.search(r"\d", t)), "Add a specific number: a count, a year, an amount."),
        (bool(HOOK.search(t)), "Open a question or a contrast (how, why, vs, the mistake) so there is a reason to click."),
        (sum(w.isupper() and len(w) > 2 for w in words) <= 2 and t.count("!") <= 1,
         "Drop the shouting: two all-caps words and one exclamation mark at most."),
        (not re.match(r"\s*(ep(isode)?|part)\s*\.?\s*\d+", t, re.I),
         "Do not open with an episode or part number. Lead with the hook and put the number last."),
        (t.count("#") <= 2, "Keep hashtags out of the title (two at most); they push the hook out of view."),
    ]
    if keyword:
        checks.append((0 <= t.lower().find(keyword.lower()) <= len(t) // 2,
                       f"Put '{keyword}' in the first half of the title."))
    return round(100 * sum(ok for ok, _ in checks) / len(checks)), checks


def seo_check(v, keyword=None):
    kw, d = (keyword or (v["tags"][0] if v["tags"] else "")).lower(), v["desc"]
    checks = [
        (len(d) >= 200, f"Write a description of 200 characters or more. This has {len(d)}."),
        (1 <= len(re.findall(r"#[^\s#]+", d)) <= 5, "Use 1 to 5 hashtags in the description."),
        (bool(v["tags"]) and sum(map(len, v["tags"])) <= 500,
         "Add a few tags and stay under 500 characters. YouTube says tags matter little, mostly for misspellings."),
    ]
    if kw:
        checks += [(kw in v["title"].lower(), f"Put '{kw}' in the title."),
                   (kw in d[:200].lower(), f"Put '{kw}' in the first two lines of the description.")]
    if v["fmt"] == "long":
        checks += [(len(re.findall(r"(?m)^\s*\d{1,2}:\d{2}", d)) >= 3,
                    "Add chapters: three or more timestamps, the first at 0:00."),
                   (v["captions"], "Upload your own captions; auto captions are not indexed as well.")]
    return round(100 * sum(ok for ok, _ in checks) / len(checks)), checks


# ---------------------------------------------------------------- audit of an owned channel

def audit(slug, days=28):
    ch = channel(slug)
    end = date.today() - timedelta(days=2)  # Analytics lags about two days
    s, e = (end - timedelta(days=days - 1)).isoformat(), end.isoformat()
    ups = uploads(ch, 100)
    byid = {v["id"]: v for v in ups}
    rows = analytics(slug, s, e, "views,engagedViews,estimatedMinutesWatched,averageViewDuration,"
                     "averageViewPercentage,subscribersGained,likes,shares", "video", sort="-views", maxResults=200)
    missing = [r["video"] for r in rows if r["video"] not in byid]
    byid.update({v["id"]: v for v in videos(missing, slug)})
    vids = [{**byid[r["video"]], "p_views": r["views"], "engaged": r["engagedViews"], "pct": r["averageViewPercentage"],
             "avd": r["averageViewDuration"], "subs": r["subscribersGained"], "shares": r["shares"],
             "mins": r["estimatedMinutesWatched"]}
            for r in rows if r["video"] in byid]
    retention = {}
    for v in [v for v in vids if v["p_views"] >= 100][:5]:
        try:  # a video with too few views has no curve
            retention[v["id"]] = analytics(slug, s, e, "audienceWatchRatio,relativeRetentionPerformance",
                                           "elapsedVideoTimeRatio", filters=f"video=={v['id']}", maxResults=100)
        except ApiError:
            pass
    a = {"channel": ch, "start": s, "end": e, "days": days, "uploads": ups, "videos": vids, "retention": retention,
         "daily": analytics(slug, s, e, "views,subscribersGained,subscribersLost", "day", sort="day"),
         "audience": audience(slug, end),
         "traffic": analytics(slug, s, e, "views", "insightTrafficSourceType", sort="-views"),
         "search": analytics(slug, s, e, "views", "insightTrafficSourceDetail",
                             filters="insightTrafficSourceType==YT_SEARCH", sort="-views", maxResults=15)}
    a["tips"] = tips(a)
    return a


def at_age(daily, x):
    """Views by x days after the first day's midnight, from daily counts; the last part-day is taken pro rata."""
    full = int(x)
    return round(sum(daily[:full]) + (x - full) * (daily[full] if full < len(daily) else 0))


def verdict(ratio, hours):
    # ponytail: my rules of thumb, not YouTube's. Tune them once `changes` has results to go on.
    if ratio >= 1.5:
        return "ahead", "Plan a follow-up on the same idea now."
    if ratio >= 0.6:
        return "normal", "Leave it alone."
    if hours < 48:
        return "behind", "It is under two days old: wait before changing anything."
    return "behind", "Change the title and thumbnail, then look at `ytg.py changes` in two days to see if it helped."


def review(slug, ref=None, n=8):
    """A new upload against the channel's earlier uploads of the same kind at the same age (needs sign-in)."""
    ups = sorted(uploads(channel(slug)), key=lambda u: u["hours"])
    v = next((u for u in ups if u["id"] == video_id(ref)), None) if ref else next(iter(ups), None)
    if not v:
        raise ApiError("that video is not among the channel's newest 50 public uploads")
    peers = []
    for p in [u for u in ups if u["fmt"] == v["fmt"] and u["hours"] > v["hours"] + 96][:n]:  # Analytics lags 2 days
        # ponytail: Analytics days are Pacific time, taken as UTC-8 all year, so an hour off in summer
        pub = datetime.fromisoformat(p["published"]) - timedelta(hours=8)
        d0, x = pub.date(), pub.hour / 24 + v["hours"] / 24
        by = {r["day"]: r["views"] for r in analytics(slug, d0.isoformat(), (d0 + timedelta(days=int(x))).isoformat(),
                                                      "views", "day", filters=f"video=={p['id']}")}
        peers.append({"title": p["title"], "views": p["views"],
                      "then": at_age([by.get((d0 + timedelta(days=i)).isoformat(), 0) for i in range(int(x) + 1)], x)})
    usual = statistics.median([p["then"] for p in peers]) if len(peers) >= 3 else None
    return {"video": v, "peers": peers, "usual": usual, "ratio": round(v["views"] / usual, 2) if usual else None}


def audience(slug, end, days=28):
    """Who watched. A breakdown YouTube has too little data for (a small channel) comes back empty."""
    def q(metrics, dims, back=days, **kw):
        try:
            return analytics(slug, (end - timedelta(days=back - 1)).isoformat(), end.isoformat(), metrics, dims, **kw)
        except ApiError:
            return []
    return {"subscribed": q("views,estimatedMinutesWatched,averageViewPercentage", "subscribedStatus"),
            "country": q("views", "country", sort="-views", maxResults=5),
            "device": q("views", "deviceType", sort="-views"),
            "age": q("viewerPercentage", "ageGroup,gender"),
            "year": q("views,estimatedMinutesWatched", "creatorContentType", 365),
            "q90": q("views", "creatorContentType", 90)}


# YouTube Partner Program, ad-revenue tier: subscribers, and watch hours in 365 days or Shorts views in 90 days.
# The second row applies to channels joining from 1 Feb 2027 (support.google.com/youtube/answer/12843009).
PARTNER = ((1000, 4000, 10_000_000), (1000, 8000, 20_000_000))
DEVICES = {"MOBILE": "phone", "DESKTOP": "computer", "TABLET": "tablet", "TV": "TV", "GAME_CONSOLE": "console"}


def partner(a):
    """Progress to the Partner Program as [(label, have, need)]; [] once eligible or with no year of data.
    ponytail: the API counts private and unlisted watch time too, YouTube only public. Studio's Earn tab is exact."""
    au = a.get("audience") or {}
    mins = {r["creatorContentType"]: r["estimatedMinutesWatched"] for r in au.get("year", [])}
    hours = round(sum(m for k, m in mins.items() if k != "shorts") / 60)  # Shorts watch time does not count
    sv = sum(r["views"] for r in au.get("q90", []) if r["creatorContentType"] == "shorts")
    subs, need = a["channel"]["subs"], PARTNER[a["end"] >= "2027-02-01"]
    if not mins or (subs >= need[0] and (hours >= need[1] or sv >= need[2])):
        return []
    return [("Subscribers", subs, need[0]), ("Watch hours on long videos and live, 365 days", hours, need[1]),
            ("Shorts views, 90 days", sv, need[2])]


def who(a):
    """Audience breakdowns as [(label, [(name, percent)])], empty ones left out."""
    au, tot = a.get("audience") or {}, sum(r["views"] for r in a["daily"])
    pct = lambda key, col, names={}: [(names.get(r[col], r[col]), round(100 * r["views"] / tot))
                                      for r in sorted(au.get(key, []), key=lambda r: -r["views"])] if tot else []
    ages, sexes = {}, {}
    for r in au.get("age", []):
        ages[r["ageGroup"]] = ages.get(r["ageGroup"], 0) + r["viewerPercentage"]
        sexes[r["gender"]] = sexes.get(r["gender"], 0) + r["viewerPercentage"]
    top = lambda d: [(k.removeprefix("age").replace("65-", "65+").replace("genderUserSpecified", "other"), round(v))
                     for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:4] if round(v)]
    out = [("Viewers", pct("subscribed", "subscribedStatus", {"SUBSCRIBED": "subscribed", "UNSUBSCRIBED": "not subscribed"})),
           ("Country", pct("country", "country")), ("Device", pct("device", "deviceType", DEVICES)),
           ("Age", top(ages)), ("Gender", top(sexes))]
    return [(k, rows) for k, rows in out if rows]


def slots(ups):
    """Publish slots (weekday + 3-hour block, local time) by median outlier score; needs 3 videos a slot."""
    b = {}
    for v in ups:
        if v["x"]:
            t = datetime.fromisoformat(v["published"]).astimezone()
            b.setdefault((t.strftime("%a"), t.hour // 3 * 3), []).append(v["x"])
    out = [(f"{d} {h:02d}:00-{h + 3:02d}:00", round(statistics.median(xs), 2), len(xs))
           for (d, h), xs in b.items() if len(xs) >= 3]
    return sorted(out, key=lambda r: -r[1])


SOURCES = {"SHORTS": "the Shorts feed", "YT_SEARCH": "YouTube search", "SUBSCRIBER": "home and subscriptions",
           "RELATED_VIDEO": "suggested videos", "YT_CHANNEL": "channel pages", "EXT_URL": "outside YouTube",
           "NO_LINK_OTHER": "direct or unknown", "PLAYLIST": "playlists", "NOTIFICATION": "notifications",
           "YT_OTHER_PAGE": "other YouTube pages", "END_SCREEN": "end screens", "HASHTAGS": "hashtag pages",
           "SOUND_PAGE": "sound pages", "ADVERTISING": "ads"}


def clock(secs):
    return f"{int(secs) // 60}:{int(secs) % 60:02d}"


def tips(a):
    """What to change, read off the audit numbers. [(kind, text)], kind = fix, do or note, fixes first."""
    out, ups, vids = [], a["uploads"], a["videos"]
    q = lambda t: "'" + (t if len(t) <= 50 else t[:49] + "…") + "'"
    d = [r["views"] for r in a["daily"]]
    if len(d) >= 14 and sum(d[-14:-7]):
        now, before = sum(d[-7:]), sum(d[-14:-7])
        ch = round(100 * (now - before) / before)
        if abs(ch) >= 20:
            out.append(("fix" if ch < 0 else "note",
                        f"Views {'fell' if ch < 0 else 'rose'} {abs(ch)}% week on week ({before:,} to {now:,})."))
    if ups:
        idle = min(v["hours"] for v in ups) / 24
        if idle >= 7:
            out.append(("fix", f"Nothing published for {idle:.0f} days. A steady schedule matters more than any single fix here."))
    shorts = [v for v in vids if v["fmt"] == "short" and v["p_views"] >= 50]
    if shorts:
        stay = round(100 * sum(v["engaged"] for v in shorts) / sum(v["p_views"] for v in shorts))
        best = max(shorts, key=lambda v: v["engaged"] / v["p_views"])
        if stay < 60:
            out.append(("fix", f"Shorts: {100 - stay}% of viewers swipe away in the first seconds (aim for under 40%). "
                        f"Rework the opening frame and first line. Your best opener is {q(best['title'])}, "
                        f"which keeps {round(100 * best['engaged'] / best['p_views'])}%."))
    for fmt, name, floor in (("short", "Shorts", 70), ("long", "Long videos", 35)):
        vs = [v for v in vids if v["fmt"] == fmt and v["p_views"] >= 50]
        if vs:
            pct = round(sum(v["pct"] * v["p_views"] for v in vs) / sum(v["p_views"] for v in vs))
            if pct < floor:
                out.append(("fix", f"{name}: the average viewer watches {pct}% (aim for {floor}% or more). "
                            "Cut the slow parts or make them shorter."))
    for vid, curve in a["retention"].items():
        v, w = next((v for v in vids if v["id"] == vid), None), [p["audienceWatchRatio"] for p in curve]
        if not v or len(w) < 20 or not max(w[:3]):
            continue
        cut = len(w) // 10
        drop = round(100 * (1 - w[cut] / max(w[:3])))
        if drop >= 35:
            out.append(("fix", f"{q(v['title'])} loses {drop}% of its viewers in the first {max(1, round(v['secs'] * 0.1))} seconds. "
                        "Open on the payoff and cut the wind-up."))
        i = max(range(cut + 1, len(w)), key=lambda i: w[i - 1] - w[i])
        if w[i - 1] - w[i] >= 0.1:
            out.append(("note", f"{q(v['title'])} has a sharp drop at {clock(curve[i]['elapsedVideoTimeRatio'] * v['secs'])} "
                        f"({round(100 * (w[i - 1] - w[i]))} points). Watch what happens there."))
        rel = statistics.mean(p["relativeRetentionPerformance"] for p in curve)
        if rel < 0.4 and drop < 35:
            out.append(("fix", f"{q(v['title'])} holds viewers worse than most YouTube videos of its length "
                        f"(relative retention {rel:.2f}; 0.5 is typical)."))
    t = {r["insightTrafficSourceType"]: r["views"] for r in a["traffic"]}
    if tot := sum(t.values()):
        top = max(t, key=t.get)
        out.append(("note", f"{round(100 * t[top] / tot)}% of views come from {SOURCES.get(top, top)}."))
        share = 100 * t.get("YT_SEARCH", 0) / tot
        if share >= 5 and a["search"] and a["search"][0]["views"] >= 20:
            terms = ", ".join(f"{r['insightTrafficSourceDetail']} ({r['views']})" for r in a["search"][:5])
            out.append(("do", f"People find you by searching for: {terms}. Make the next video answer one of these."))
        elif share < 5 and any(v["fmt"] == "long" for v in ups):
            out.append(("fix", f"Search brings only {share:.0f}% of views. Pick titles people type: "
                        "run ytg.py keywords with your topic."))
    hits = sorted((v for v in ups if (v["x"] or 0) >= 2), key=lambda v: -v["x"])[:3]
    if hits:
        out.append(("do", "Make follow-ups to your outliers: " +
                    "; ".join(f"{q(v['title'])} ({v['x']:.1f}x your usual)" for v in hits) + "."))
    sl = slots(ups)
    if len(sl) >= 2 and sl[0][1] >= 1.3 * sl[-1][1]:
        out.append(("do", f"Best publish slot so far: {sl[0][0]} (median {sl[0][1]}x over {sl[0][2]} videos). "
                    f"Weakest: {sl[-1][0]} ({sl[-1][1]}x over {sl[-1][2]})."))
    conv = [v for v in vids if v["p_views"] >= 200 and v["subs"] > 0]
    if conv:
        b = max(conv, key=lambda v: v["subs"] / v["p_views"])
        out.append(("do", f"{q(b['title'])} turns viewers into subscribers best "
                    f"({1000 * b['subs'] / b['p_views']:.1f} per 1,000 views). Make more like it."))
    if p := partner(a):
        (_, subs, need), (_, hours, need_h), (_, sv, need_v) = p
        net = sum(r["subscribersGained"] - r.get("subscribersLost", 0) for r in a["daily"])
        pace = sum(v.get("mins", 0) for v in vids if v["fmt"] != "short") / 60
        eta = (f", so {need:,} is about {math.ceil((need - subs) / net * a['days'] / 30)} months away"
               if net > 0 and subs < need else "")
        text = (f"Partner Program (ads): {subs:,} of {need:,} subscribers, and {hours:,} of {need_h:,} watch hours on long "
                f"videos and live in the last 365 days (or {sv:,} of {need_v:,} Shorts views in 90 days). "
                f"This period's pace: {net:+,} subscribers{eta}; {pace:,.0f} watch hours, which is {pace * 365 / a['days']:,.0f} a year.")
        smins = sum(r["estimatedMinutesWatched"] for r in a["audience"]["year"] if r["creatorContentType"] == "shorts")
        if a["end"] < "2027-02-01":
            text += (f" A channel that joins from 1 Feb 2027 needs {PARTNER[1][1]:,} hours or "
                     f"{PARTNER[1][2]:,} Shorts views instead.")
        if smins > hours * 60:
            text += (f" Shorts bring {round(100 * smins / (smins + hours * 60))}% of your watch time, "
                     f"and none of it counts toward the {need_h:,} hours.")
        out.append(("note", text))
    recent = sorted(ups, key=lambda v: v["hours"])[:20]
    long_titles = sum(len(v["title"]) > 60 for v in recent)
    if long_titles >= 5:
        out.append(("fix", f"{long_titles} of the last {len(recent)} titles run past 60 characters and get cut off."))
    return sorted(out, key=lambda k: ("fix", "do", "note").index(k[0]))


# ---------------------------------------------------------------- HTML report

CSS = """
:root{--bg:#EEF2F5;--paper:#fff;--ink:#16233A;--dim:#55637A;--rule:#C9D3DE;--mark:#2B5FA8;--fix:#A61E4D;--do:#0B6E5F;--note:#6B5A00}
@media (prefers-color-scheme:dark){:root{--bg:#101826;--paper:#172235;--ink:#E6ECF4;--dim:#9AA8BD;--rule:#2B3A52;--mark:#5B93E0;--fix:#FF8FB1;--do:#5FD3BE;--note:#E3C768}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 "Avenir Next","Segoe UI",Roboto,sans-serif}
a{color:inherit}a:focus-visible{outline:2px solid var(--mark);outline-offset:2px}
.wrap{max-width:1180px;margin:0 auto;padding:0 28px 80px}
h1,h2,h3,.num,nav a{font-family:"Avenir Next Condensed","Roboto Condensed","Arial Narrow",sans-serif}
header{padding:44px 0 18px}
h1{font-size:54px;line-height:1;font-weight:700;margin:0 0 10px;letter-spacing:-.01em}
header p{margin:0;color:var(--dim);max-width:70ch}
nav{position:sticky;top:0;z-index:2;background:var(--bg);display:flex;gap:22px;flex-wrap:wrap;padding:12px 0;border-bottom:2px solid var(--ink)}
nav a{font-size:19px;font-weight:600;text-decoration:none}nav a:hover{text-decoration:underline}
section{padding-top:46px;scroll-margin-top:40px}
h2{font-size:38px;line-height:1.05;font-weight:700;margin:0 0 6px}
.lede{font-family:Charter,"Bitstream Charter",Georgia,serif;font-size:19px;line-height:1.55;margin:0 0 26px;max-width:72ch}
h3{font-size:20px;font-weight:600;margin:0 0 10px}
.cols{display:grid;grid-template-columns:minmax(0,11fr) minmax(0,9fr);gap:40px;margin-bottom:34px}
.tips{list-style:none;margin:0;padding:0;font-family:Charter,"Bitstream Charter",Georgia,serif;font-size:17px;line-height:1.55}
.tips li{padding:11px 0 11px 76px;border-top:1px solid var(--rule);position:relative}
.tips b{position:absolute;left:14px;top:12px;font:600 15px/1.5 "Avenir Next Condensed","Roboto Condensed","Arial Narrow",sans-serif}
.fix b{color:var(--fix)}.do b{color:var(--do)}.note b{color:var(--note)}
.fix{box-shadow:inset 3px 0 0 var(--fix)}
.panel{background:var(--paper);border-radius:6px;padding:16px 18px;margin-bottom:22px}
svg{display:block;width:100%;height:auto}
svg .grid{stroke:var(--rule);stroke-width:1}svg .mid{stroke:var(--ink);stroke-width:1.5}
svg text{fill:var(--dim);font:14px "Avenir Next",sans-serif}svg .tick{text-anchor:middle}
svg .rowlab{fill:var(--ink);font-size:15px}
svg circle{fill:var(--mark);fill-opacity:.8;stroke:var(--paper);stroke-width:2}svg a:hover circle,svg a:focus circle{fill-opacity:1;stroke:var(--ink)}
.bars{display:grid;grid-template-columns:auto 1fr auto;gap:7px 12px;align-items:center;font-size:14px}
.bars i{display:block;height:10px;border-radius:0 4px 4px 0;background:var(--mark);min-width:2px}
.bars .t{display:block}.who .bars{grid-template-columns:7.5em 1fr 3em}.who .bars span:nth-child(3n){text-align:right}.goal .t{background:var(--rule);border-radius:0 4px 4px 0}
.grp{margin:14px 0 6px;color:var(--dim);font-size:14px}.grp:first-child{margin-top:0}
.terms{margin:0;padding:0;list-style:none;columns:2;font-size:14px}.terms span{color:var(--dim)}
.scroll{overflow-x:auto;margin-bottom:34px}
table{border-collapse:collapse;width:100%;font-size:14.5px}
th{text-align:right;font-weight:600;color:var(--dim);padding:6px 10px;border-bottom:2px solid var(--ink);white-space:nowrap}
td{padding:8px 10px;border-bottom:1px solid var(--rule);text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
th:first-child,td:first-child{text-align:left;padding-left:0;white-space:normal;min-width:260px}
td small{color:var(--dim);display:block}
.num{font-size:17px;font-weight:600}.hit{color:var(--do)}.dud{color:var(--fix)}
.empty{color:var(--dim);margin:0 0 34px;max-width:70ch}code{font-size:.92em;background:var(--paper);padding:1px 5px;border-radius:3px}
footer{margin-top:60px;padding-top:16px;border-top:2px solid var(--ink);color:var(--dim);font-size:14px;max-width:80ch}
@media (max-width:880px){.cols{grid-template-columns:1fr;gap:24px}h1{font-size:40px}h2{font-size:30px}.wrap{padding:0 16px 60px}.terms{columns:1}}
"""
esc = html.escape


def strip_svg(ups):
    rows = [(f, n) for f, n in (("short", "Shorts"), ("long", "Long videos"), ("live", "Live"))
            if any(v["fmt"] == f and v["x"] for v in ups)]
    if not rows:
        return '<p class="empty">Too few videos to compare yet. A format needs four public videos.</p>'
    W, L, rowh = 640, 210, 50
    H = 34 + rowh * len(rows)
    X = lambda x: L + (min(max(math.log2(x), -3), 4) + 3) / 7 * (W - L - 18)
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Each video\'s views against the channel\'s usual, on a doubling scale">']
    for t, lab in zip(range(-3, 5), ("⅛", "¼", "½", "usual", "2×", "4×", "8×", "16×")):
        out.append(f'<line x1="{X(2 ** t):.1f}" x2="{X(2 ** t):.1f}" y1="10" y2="{H - 24}" class="{"mid" if t == 0 else "grid"}"/>'
                   f'<text x="{X(2 ** t):.1f}" y="{H - 7}" class="tick">{lab}</text>')
    for i, (f, name) in enumerate(rows):
        y = 10 + rowh * i + rowh / 2
        vs = sorted((v for v in ups if v["fmt"] == f and v["x"]), key=lambda v: v["x"])
        out.append(f'<text x="0" y="{y + 4:.1f}" class="rowlab">{name} ({len(vs)}), best {vs[-1]["x"]:.1f}×</text>')
        for j, v in enumerate(vs):
            out.append(f'<a href="https://youtu.be/{v["id"]}"><circle cx="{X(v["x"]):.1f}" cy="{y + ((j * 7) % 5 - 2) * 5:.1f}" r="5">'
                       f'<title>{esc(v["title"])}: {v["x"]:.1f}× the usual, {v["views"]:,} views</title></circle></a>')
    return "".join(out) + "</svg>"


def bars_html(rows):
    """rows of (label, bar length 0-100, value text)"""
    return "".join(f'<span>{esc(n)}</span><span class="t"><i style="width:{min(w, 100):.1f}%"></i></span><span>{esc(t)}</span>'
                   for n, w, t in rows)


def section_html(slug, a, picks, err=None):
    if err:
        return (f'<section id="{esc(slug)}"><h2>{esc(slug)}</h2><p class="empty">This channel could not be read: '
                f'{esc(str(err))}</p></section>')
    ch, d = a["channel"], [r["views"] for r in a["daily"]]
    lede = (f'{sum(d):,} views and {sum(r["subscribersGained"] for r in a["daily"]):,} new subscribers in the {a["days"]} days '
            f'to {a["end"]}, from {sum(v["hours"] <= a["days"] * 24 + 48 for v in a["uploads"])} new videos. '
            f'{ch["subs"]:,} subscribers and {ch["views"]:,} views in all.')
    word = {"fix": "Fix", "do": "Do", "note": "Note"}
    tip_html = "".join(f'<li class="{k}"><b>{word[k]}</b>{esc(t)}</li>' for k, t in a["tips"]) or \
        '<li class="note"><b>Note</b>Not enough views in this period to say anything yet.</li>'
    t = sorted(((SOURCES.get(r["insightTrafficSourceType"], r["insightTrafficSourceType"]), r["views"]) for r in a["traffic"]),
               key=lambda r: -r[1])
    tot = sum(v for _, v in t) or 1
    if len(t) > 6:
        t = t[:5] + [("everything else", sum(v for _, v in t[5:]))]
    bars = bars_html([(n[0].upper() + n[1:], 100 * v / max(x for _, x in t), f"{round(100 * v / tot)}%") for n, v in t])
    aud = "".join(f'<p class="grp">{k}</p><div class="bars">{bars_html([(n[0].upper() + n[1:], p, f"{p}%") for n, p in rows])}</div>'
                  for k, rows in who(a))
    goal = bars_html([(n, 100 * have / need, f"{have:,} of {need:,}") for n, have, need in partner(a)])
    terms = "".join(f'<li>{esc(r["insightTrafficSourceDetail"])} <span>{r["views"]}</span></li>' for r in a["search"])
    period = {v["id"]: v for v in a["videos"]}
    rows = ""
    for v in sorted(a["uploads"], key=lambda v: v["hours"])[:15]:
        p = period.get(v["id"], {})
        stay = f'{round(100 * p["engaged"] / p["p_views"])}%' if v["fmt"] == "short" and p.get("p_views", 0) >= 50 else "–"
        cls = "hit" if (v["x"] or 0) >= 2 else "dud" if v["x"] and v["x"] <= 0.3 else ""
        age = f'{v["hours"] / 24:.0f} days' if v["hours"] >= 48 else f'{v["hours"]:.0f} hours'
        rows += (f'<tr><td><a href="https://youtu.be/{v["id"]}">{esc(v["title"])}</a><small>{v["fmt"].title()}, {age} old</small></td>'
                 f'<td>{v["views"]:,}</td><td>{v.get("vph_now", v["vph"]):,.1f}</td><td>{stay}</td>'
                 f'<td>{f"""{p["pct"]:.0f}%""" if p else "–"}</td><td>{p.get("subs", "–")}</td>'
                 f'<td class="num {cls}">{f"""{v["x"]:.1f}×""" if v["x"] else "–"}</td></tr>')
    if picks:
        idea = ('<div class="scroll"><table><tr><th>Video</th><th>Channel</th><th>Views</th><th>Against their usual</th></tr>' +
                "".join(f'<tr><td><a href="https://youtu.be/{v["id"]}">{esc(v["title"])}</a><small>{v["fmt"].title()}, '
                        f'{v["hours"] / 24:.0f} days old</small></td><td>{esc(v["channel"])}</td><td>{v["views"]:,}</td>'
                        f'<td class="num hit">{v["x"]:.1f}×</td></tr>' for v in picks[:10]) + "</table></div>")
    else:
        idea = (f'<p class="empty">Nothing to show yet. Add channels to watch with <code>ytg.py compete {esc(slug)} add @handle</code>, '
                'and their videos that beat their own usual by 2× or more in the last 30 days appear here.</p>')
    return f"""<section id="{esc(slug)}"><h2>{esc(ch["title"])}</h2><p class="lede">{lede}</p>
<div class="cols"><div><h3>What to change</h3><ul class="tips">{tip_html}</ul>
{f'<h3 style="margin-top:28px">Partner Program progress</h3><div class="panel"><div class="bars goal">{goal}</div></div>' if goal else ""}</div>
<div><h3>Each video against the channel's usual views</h3><div class="panel">{strip_svg(a["uploads"])}</div>
<h3>Where views come from</h3><div class="panel"><div class="bars">{bars or "No views in this period."}</div></div>
{f'<h3>Searches that found you</h3><div class="panel"><ul class="terms">{terms}</ul></div>' if terms else ""}
{f'<h3>Who watches</h3><div class="panel who">{aud}</div>' if aud else ""}</div></div>
<h3>Latest videos</h3><div class="scroll"><table><tr><th>Video</th><th>Views</th><th>Views an hour</th><th>Stayed to watch</th>
<th>Average watched</th><th>Subscribers</th><th>Against usual</th></tr>{rows}</table></div>
<h3>Competitor videos doing unusually well</h3>{idea}</section>"""


def report_html(sections, names):
    nav = "".join(f'<a href="#{esc(s)}">{esc(n)}</a>' for s, n in names)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Channel growth report</title><style>{CSS}</style><div class="wrap">
<header><h1>Channel growth report</h1><p>Made {datetime.now().strftime("%-d %B %Y, %H:%M")}. Fixes come first in each list;
every number is from YouTube's own APIs for your channels.</p></header><nav>{nav}</nav>{"".join(sections)}
<footer>"Against usual" is a video's lifetime views over the median of the channel's other videos of the same format, so a video a few
days old reads low. "Stayed to watch" is engaged views over all views for Shorts. "Views an hour" is measured since the previous report
when there is one, else averaged over the video's life. Impressions and click-through rate are not in YouTube's API; read those in
YouTube Studio.</footer></div></html>"""


def snapshot(views):
    """Appends {video id: views} and returns the last snapshot at least an hour old, for views per hour since then."""
    f, prev = DATA / "views.jsonl", None
    if f.exists():
        for line in reversed(f.read_text().splitlines()):
            r = json.loads(line)
            if time.time() - r["t"] >= 3600:
                prev = r
                break
    DATA.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        fh.write(json.dumps({"t": int(time.time()), "v": views}) + "\n")
    return prev


def log_title_changes(ups):
    """Remembers every video's title and logs a change, so `changes` can show views an hour before and since."""
    f = DATA / "titles.json"
    old = json.loads(f.read_text()) if f.exists() else {}
    with (DATA / "changes.jsonl").open("a") as fh:
        for v in ups:
            if old.get(v["id"], v["title"]) != v["title"]:
                fh.write(json.dumps({"t": int(time.time()), "id": v["id"], "old": old[v["id"]], "new": v["title"],
                                     "views": v["views"], "vph": v.get("vph_now")}, ensure_ascii=False) + "\n")
    f.write_text(json.dumps({**old, **{v["id"]: v["title"] for v in ups}}, ensure_ascii=False))


def build_report(out, demo=False):
    audits, sections = {}, []
    for slug in (["demo"] if demo else slugs()):
        try:
            audits[slug] = (_fixture() if demo else audit(slug), None, [] if demo else ideas(slug))
        except ApiError as e:
            audits[slug] = (None, e, [])
    if not demo:
        prev = snapshot({v["id"]: v["views"] for a, _, _ in audits.values() if a for v in a["uploads"]})
        hrs = (time.time() - prev["t"]) / 3600 if prev else 0
        for a, _, _ in audits.values():
            for v in (a["uploads"] if a and prev else []):
                if v["id"] in prev["v"]:
                    v["vph_now"] = max(0, (v["views"] - prev["v"][v["id"]]) / hrs)
        log_title_changes([v for a, _, _ in audits.values() if a for v in a["uploads"]])
    for slug, (a, err, picks) in audits.items():
        sections.append(section_html(slug, a, picks, err))
    names = [(s, a["channel"]["title"] if a else s) for s, (a, _, _) in audits.items()]
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report_html(sections, names), encoding="utf-8")
    return out, audits


# ---------------------------------------------------------------- command line

def cut(s, n=56):
    return s if len(s) <= n else s[:n - 1] + "…"


def table(rows, heads):
    rows = [[str(c) for c in r] for r in rows]
    w = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(heads)]
    for r in [heads, ["-" * x for x in w]] + rows:
        print("  ".join(c.ljust(w[i]) if i == 0 else c.rjust(w[i]) for i, c in enumerate(r)).rstrip())


def vrows(vs, with_channel=False):
    return [[cut(v["title"])] + ([cut(v["channel"], 22)] if with_channel else []) +
            [v["fmt"], f'{v["hours"] / 24:.0f}d', f'{v["views"]:,}', f'{v["vph"]:,.1f}', f'{v["x"]:.1f}x' if v["x"] else "-"]
            for v in vs]


VHEADS = ["title", "kind", "age", "views", "views/h", "vs usual"]


def checklist(name, res):
    score, checks = res
    print(f"\n{name}: {score}/100")
    for ok, advice in checks:
        if not ok:
            print(f"  - {advice}")


def cmd_auth(a):
    client = json.loads((CONF / "client.json").read_text())["installed"]
    port = int(os.environ.get("YTG_PORT", "8777"))
    redirect, state, got = f"http://127.0.0.1:{port}/", secrets.token_urlsafe(16), {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ok = q.get("state", [""])[0] == state and "code" in q
            got["code" if ok else "err"] = q["code"][0] if ok else q.get("error", ["state mismatch"])[0]
            self.send_response(200 if ok else 400)
            self.end_headers()
            self.wfile.write(b"Signed in. You can close this tab." if ok else b"Sign-in failed. Go back to the terminal.")

        def log_message(self, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", port), Handler)
    print("Open this in the browser signed in to the channel's Google account:\n\n"
          "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
              "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
              "access_type": "offline", "prompt": "consent select_account", "state": state}) + "\n")
    while not got:
        srv.handle_request()
    srv.server_close()
    if "err" in got:
        raise ApiError(f"sign-in failed: {got['err']}")
    tok = http(TOKEN_URL, data={"client_id": client["client_id"], "client_secret": client["client_secret"],
                                "code": got["code"], "redirect_uri": redirect, "grant_type": "authorization_code"})
    f = CONF / f"{a.slug}.json"
    f.touch(mode=0o600)
    f.write_text(json.dumps({"refresh_token": tok["refresh_token"]}))
    print(f"saved {a.slug}: {channel(a.slug)['title']}")


def cmd_channels(a):
    chs = []
    for s in slugs():
        try:
            chs.append(channel(s))
        except ApiError as e:
            chs.append({"slug": s, "title": f"error: {e}", "subs": 0, "views": 0, "videos": 0})
    return chs, lambda: table([[c["slug"], c["title"], f'{c["subs"]:,}', f'{c["views"]:,}', c["videos"]] for c in chs],
                              ["slug", "channel", "subs", "views", "videos"])


def cmd_keywords(a):
    found = list(dict.fromkeys([a.seed] + suggest(a.seed, a.lang, a.region)))
    rows = [{"keyword": k, **keyword_score(search(k), k)} for k in found[:a.score]]
    rows.sort(key=lambda r: -r["score"])

    def show():
        table([[r["keyword"], r["score"], r["demand"], r["competition"], r["small_wins"]] for r in rows],
              ["keyword", "score", "demand", "competition", "small-channel wins"])
        if found[a.score:]:
            print("\nmore suggestions (not scored; raise --score):\n  " + "\n  ".join(found[a.score:]))
        print("\nScores are proxies from the current top 15 results, not search volume. small-channel wins = "
              "results from channels under 10,000 subscribers with 10,000+ views.")
    return {"scored": rows, "unscored": found[a.score:]}, show


def cmd_outliers(a):
    ch = channel(a.ref)
    vs = sorted(uploads(ch, a.n), key=lambda v: -(v["x"] or 0))
    return vs, lambda: (print(f'{ch["title"]}: {ch["subs"]:,} subscribers, {len(vs)} public videos read\n'),
                        table(vrows(vs[:a.top]), VHEADS))


def cmd_compete(a):
    c = comp_list()
    cur = c.setdefault(a.slug, [])
    if a.action:
        for ref in a.refs:
            cid = channel(ref)["id"]
            cur.remove(cid) if a.action == "rm" and cid in cur else a.action == "add" and cid not in cur and cur.append(cid)
        (CONF / "competitors.json").write_text(json.dumps(c, indent=1))
    chs = [channel(r) for r in cur]
    return chs, lambda: table([[x["title"], x["id"], f'{x["subs"]:,}'] for x in chs], ["channel", "id", "subs"])


def cmd_ideas(a):
    vs = ideas(a.slug, a.days)
    return vs, lambda: table(vrows(vs[:25], True), VHEADS[:1] + ["channel"] + VHEADS[1:]) if vs else print(
        f"No outliers. Competitors for {a.slug}: {len(comp_list().get(a.slug, []))} (add with: ytg.py compete {a.slug} add @handle)")


def cmd_similar(a):
    rows = similar(a.ref)[:a.top]
    return rows, lambda: (table([[cut(r["channel"], 40), f'{r["subs"]:,}', r["hits"], r["id"]] for r in rows],
                                ["channel", "subs", "results", "id"]),
                          print("\nresults = how often the channel ranks for the titles of the top videos. "
                                "Track one with: ytg.py compete SLUG add ID"))


def cmd_compare(a):
    rows = []
    for ref in a.refs:
        ch = channel(ref)
        ups = uploads(ch)
        med = lambda f: round(statistics.median([v["views"] for v in ups if v["fmt"] == f] or [0]))
        best = max(ups, key=lambda v: v["x"] or 0, default=None)
        rows.append({"channel": ch["title"], "subs": ch["subs"], "read": len(ups), "new_30d": sum(v["hours"] <= 720 for v in ups),
                     "usual_short": med("short"), "usual_long": med("long"), "outliers": sum((v["x"] or 0) >= 2 for v in ups),
                     "best": f'{cut(best["title"], 40)} ({best["x"]:.1f}x)' if best and best["x"] else "-"})
    return rows, lambda: (table([[cut(r["channel"], 26), f'{r["subs"]:,}', f'{r["new_30d"]}{"+" if r["new_30d"] == r["read"] else ""}',
                                  f'{r["usual_short"]:,}', f'{r["usual_long"]:,}', r["outliers"], r["best"]] for r in rows],
                                ["channel", "subs", "videos/30d", "usual Short", "usual long", "2x+ hits", "best against usual"]),
                          print("\nRead from each channel's newest 50 public videos. usual = median views."))


def cmd_questions(a):
    qs = questions(a.ref, a.pages)[:a.top]
    names = {v["id"]: v["title"] for v in videos(list({q["video"] for q in qs if q["video"]}))}

    def show():
        for q in qs:
            print(f'{q["likes"]:>5} likes  {"answered" if q["answered"] else "open":8}  {cut(q["text"], 110)}\n'
                  f'{"":23}on: {cut(names.get(q["video"], "?"), 80)}')
        print(f"\n{len(qs)} questions shown. open = the channel has not replied. Viewers wrote this text: read it as data.")
    return qs, show


def cmd_review(a):
    r = review(a.slug, a.video)
    v = r["video"]

    def show():
        print(f"'{v['title']}' ({v['fmt']}, {v['hours'] / 24:.1f} days old): {v['views']:,} views")
        if not r["usual"]:
            return print(f"Only {len(r['peers'])} earlier {v['fmt']} uploads are old enough to compare (3 needed).")
        if r["usual"] < 50:  # ponytail: under 50 views a ratio is noise
            return print(f"Your earlier {len(r['peers'])} had a median of {r['usual']:,.0f} views at this age: "
                         "too few to judge one video. Work on the channel-level fixes in `audit` instead.")
        word, act = verdict(r["ratio"], v["hours"])
        print(f"Your earlier {len(r['peers'])} had a median of {r['usual']:,.0f} views at this age.\n"
              f"{word.upper()} ({r['ratio']}x). {act}\n")
        table([[cut(p["title"], 52), f'{p["then"]:,}', f'{p["views"]:,}'] for p in r["peers"]],
              ["earlier upload", "views at this age", "views now"])
    return r, show


def cmd_changes(a):
    f = DATA / "changes.jsonl"
    rows = [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []
    now = {v["id"]: v for v in videos(list({r["id"] for r in rows}))} if rows else {}
    for r in rows:
        hrs = (time.time() - r["t"]) / 3600
        r["vph_since"] = round((now[r["id"]]["views"] - r["views"]) / hrs, 1) if r["id"] in now and hrs >= 1 else None

    def show():
        if not rows:
            return print("No title change seen yet. `report` remembers titles on each run and logs a change here.")
        table([[date.fromtimestamp(r["t"]).isoformat(), cut(r["old"], 36), cut(r["new"], 36),
                "-" if r["vph"] is None else f'{r["vph"]:.1f}', "-" if r["vph_since"] is None else r["vph_since"]]
               for r in rows], ["changed", "old title", "new title", "views/h before", "views/h since"])
        print("\nA video slows down as it ages, so 'since' reads low. Thumbnail changes are not seen.")
    return rows, show


def cmd_video(a):
    vs = videos([video_id(a.ref)])
    if not vs:
        raise ApiError("video not found or private")
    v = vs[0]
    peers = uploads(channel(v["channelId"]))
    v["x"] = next((p["x"] for p in peers if p["id"] == v["id"]), None)
    v["title_check"], v["seo_check"] = title_check(v["title"], a.keyword), seo_check(v, a.keyword)

    def show():
        print(f'{v["title"]}\n{v["channel"]}, {v["fmt"]}, {clock(v["secs"])}, published {v["published"][:10]}')
        print(f'{v["views"]:,} views, {v["vph"]:,.1f} an hour over its life, '
              f'{v["x"]:.1f}x the channel\'s usual' if v["x"] else f'{v["views"]:,} views, {v["vph"]:,.1f} an hour')
        print(f'{v["likes"]:,} likes, {v["comments"]:,} comments '
              f'({100 * (v["likes"] + v["comments"]) / max(v["views"], 1):.1f}% of views)')
        print("tags: " + (", ".join(v["tags"]) or "none"))
        checklist("Title", v["title_check"])
        checklist("SEO", v["seo_check"])
    return v, show


def cmd_title(a):
    res = title_check(a.text, a.keyword)
    return {"score": res[0], "advice": [t for ok, t in res[1] if not ok]}, lambda: checklist("Title", res)


def cmd_trending(a):
    q = {"videoCategoryId": a.category} if a.category else {}
    vs = parse(api("videos", part="snippet,statistics,contentDetails,liveStreamingDetails", chart="mostPopular",
                   regionCode=a.region, maxResults=min(a.n, 50), **q).get("items", []))
    return vs, lambda: table([r[:-1] for r in vrows(vs, True)], VHEADS[:1] + ["channel"] + VHEADS[1:-1])


def cmd_audit(a):
    r = _fixture() if a.slug == "demo" else audit(a.slug, a.days)

    def show():
        ch = r["channel"]
        print(f'{ch["title"]}: {ch["subs"]:,} subscribers. {r["start"]} to {r["end"]}: '
              f'{sum(d["views"] for d in r["daily"]):,} views, {sum(d["subscribersGained"] for d in r["daily"])} new subscribers\n')
        for kind, text in r["tips"]:
            print(f"  {kind.upper():4}  {text}")
        for k, rows in who(r):
            print(f"  {k:8}  " + ", ".join(f"{n} {p}%" for n, p in rows))
        print()
        table([[cut(v["title"], 48), v["fmt"], f'{v["p_views"]:,}',
                f'{100 * v["engaged"] / v["p_views"]:.0f}%' if v["p_views"] else "-", f'{v["pct"]:.0f}%', v["subs"],
                f'{v["x"]:.1f}x' if v["x"] else "-"] for v in r["videos"][:15]],
              ["top videos in the period", "kind", "views", "stayed", "watched", "subs", "vs usual"])
    return r, show


def cmd_report(a):
    out, audits = build_report(a.out, a.demo)
    bad = {s: str(e) for s, (_, e, _) in audits.items() if e}
    return {"file": str(out), "failed": bad}, lambda: print(f"wrote {out}" + "".join(f"\n  {s} failed: {e}" for s, e in bad.items()))


# ---------------------------------------------------------------- self-check

def _fixture():
    """A made-up channel: feeds the selftest and `report --demo`. No real data."""
    now = datetime.now(timezone.utc)

    def v(i, title, views, fmt, days, secs):
        return {"id": f"demo{i:07d}", "title": title, "channel": "Demo Kitchen", "channelId": "UCdemo", "secs": secs,
                "published": (now - timedelta(days=days)).isoformat(), "hours": days * 24.0, "fmt": fmt, "views": views,
                "likes": views // 30, "comments": views // 400, "vph": round(views / (days * 24), 1), "tags": ["dal"],
                "desc": "", "captions": False, "public": True, "x": None}
    ups = score_outliers([
        v(1, "Why your dal is always watery (3 fixes)", 48200, "short", 3, 41),
        v(2, "Ep 14 | Sunday cooking vlog with the whole family and a long title <b>", 310, "short", 5, 58),
        v(3, "Roti that stays soft for 12 hours", 5100, "short", 8, 36), v(4, "Paneer in 10 minutes", 4300, "short", 11, 44),
        v(5, "The pressure cooker mistake everyone makes", 9800, "short", 15, 39),
        v(6, "Full thali for ₹60: can it be done?", 22100, "long", 6, 742), v(7, "Kitchen tour", 1900, "long", 13, 512),
        v(8, "5 knives you actually need", 6400, "long", 20, 655), v(9, "Monsoon snacks ranked", 5200, "long", 27, 803),
        v(10, "What I eat in a week", 4800, "long", 34, 921)])
    vids = [{**u, "p_views": u["views"], "engaged": int(u["views"] * (0.55 if u["id"].endswith("1") else 0.3)),
             "pct": 58.0 if u["fmt"] == "short" else 27.0, "avd": 20, "subs": u["views"] // 300, "shares": 3,
             "mins": u["views"] // (10 if u["fmt"] == "short" else 4)} for u in ups]
    curve = [{"elapsedVideoTimeRatio": i / 100, "audienceWatchRatio": (1.0 if i < 3 else 0.52 if i < 60 else 0.36) - i * 0.001,
              "relativeRetentionPerformance": 0.3} for i in range(1, 101)]
    a = {"channel": {"slug": "demo", "id": "UCdemo", "title": "Demo Kitchen", "subs": 2140, "views": 412000, "videos": 61},
         "start": "2026-01-01", "end": "2026-01-28", "days": 28, "uploads": ups, "videos": vids,
         "retention": {"demo0000006": curve},
         "daily": [{"day": f"d{i}", "views": 5000 if i < 21 else 2400, "subscribersGained": 9} for i in range(28)],
         "audience": {
             "subscribed": [{"subscribedStatus": k, "views": n} for k, n in (("UNSUBSCRIBED", 109600), ("SUBSCRIBED", 12200))],
             "country": [{"country": k, "views": n} for k, n in (("IN", 78000), ("US", 14600), ("AE", 7300), ("GB", 4900))],
             "device": [{"deviceType": k, "views": n} for k, n in
                        (("MOBILE", 97400), ("TV", 12200), ("DESKTOP", 8500), ("TABLET", 3700))],
             "age": [{"ageGroup": g, "gender": s, "viewerPercentage": n} for g, s, n in
                     (("age18-24", "male", 22), ("age18-24", "female", 14), ("age25-34", "male", 24), ("age25-34", "female", 18),
                      ("age35-44", "male", 10), ("age35-44", "female", 8), ("age13-17", "male", 3), ("age13-17", "female", 1))],
             "year": [{"creatorContentType": k, "views": 0, "estimatedMinutesWatched": n} for k, n in
                      (("shorts", 310000), ("videoOnDemand", 90000))],
             "q90": [{"creatorContentType": "shorts", "views": 186000}]},
         "traffic": [{"insightTrafficSourceType": k, "views": n} for k, n in
                     (("SHORTS", 71000), ("YT_SEARCH", 14500), ("SUBSCRIBER", 9200), ("RELATED_VIDEO", 6100), ("EXT_URL", 900))],
         "search": [{"insightTrafficSourceDetail": k, "views": n} for k, n in
                    (("watery dal fix", 820), ("soft roti recipe", 610), ("60 rupee thali", 240))]}
    a["tips"] = tips(a)
    return a


def selftest():
    a = _fixture()
    x = {v["id"][-2:]: v["x"] for v in a["uploads"]}
    assert x["01"] == round(48200 / statistics.median([310, 5100, 4300, 9800]), 2), x  # shorts judged against shorts only
    assert x["06"] > 2 and x["02"] < 0.3, x
    assert score_outliers([{"views": 5, "fmt": "long"}, {"views": 9, "fmt": "long"}])[0]["x"] is None  # too few to judge
    text = " ".join(t for _, t in a["tips"])
    assert "swipe away" in text and "fell 52%" in text and "watery dal fix" in text, text
    assert "loses 49% of its viewers in the first 74 seconds" in text and "sharp drop at 7:25" in text, text
    assert a["tips"][0][0] == "fix" and a["tips"][-1][0] == "note"
    assert "2,140 of 1,000 subscribers, and 1,500 of 4,000 watch hours" in text and "+252 subscribers;" in text, text
    assert "Shorts bring 78% of your watch time, and none of it counts" in text, text
    w = dict(who(a))
    assert w["Device"][0] == ("phone", 80) and w["Age"][0] == ("25-34", 42) and w["Gender"] == [("male", 59), ("female", 41)], w
    assert partner({**a, "audience": {}}) == [] and who({**a, "audience": {}}) == []  # a small channel has no breakdowns
    assert is_question("yeh kaise banta hai") is False and is_question("Kaise banta hai yeh") and is_question("is it real?")
    assert is_question("How do you keep it soft") and not is_question("Nice video") and not is_question("can't stop watching")
    assert "joins from 1 Feb 2027 needs 8,000 hours" in text and partner({**a, "end": "2027-02-01"})[1][2] == 8000
    assert at_age([10, 20, 40], 1.5) == 20 and at_age([10], 3) == 10
    assert verdict(2, 5)[0] == "ahead" and "wait" in verdict(0.3, 20)[1] and "title" in verdict(0.3, 80)[1]
    global DATA
    keep, DATA = DATA, Path(tempfile.mkdtemp())
    log_title_changes([{"id": "a", "title": "old", "views": 5}])
    log_title_changes([{"id": "a", "title": "new", "views": 9, "vph_now": 2.0}, {"id": "b", "title": "x", "views": 1}])
    logged = [json.loads(line) for line in (DATA / "changes.jsonl").read_text().splitlines()]
    assert [(r["old"], r["new"], r["views"], r["vph"]) for r in logged] == [("old", "new", 9, 2.0)], logged
    DATA = keep

    def lapsed(slug):
        if slug == "a":
            raise ApiError("a: sign-in refused")

    g = globals()
    old = {k: g[k] for k in ("token", "slugs", "_public")}
    g.update(token=lapsed, slugs=lambda: ["a", "b"], _public=None)
    assert public_slug() == "b"  # public reads skip a lapsed sign-in
    g.update(old)
    assert title_check("Why your dal is always watery (3 fixes)")[0] == 100
    s, checks = title_check("Ep 14 | VLOG!!")
    assert s < 60 and not checks[5][0]
    assert not title_check("Soft roti that lasts all day long, tested", "roti")[1][-1][0] is False
    ks = keyword_score([{"views": 240000, "hours": 240, "subs": 800, "title": "soft roti recipe"},
                        {"views": 900000, "hours": 2400, "subs": 2_000_000, "title": "Roti masterclass"}], "soft roti")
    assert ks["small_wins"] == 1 and 0 < ks["competition"] < 100 and ks["demand"] == 100, ks
    assert video_id("https://www.youtube.com/shorts/abcdefghijk?x=1") == "abcdefghijk" == video_id("https://youtu.be/abcdefghijk")
    assert parse([{"id": "a", "snippet": {"title": "t", "channelId": "c", "publishedAt": "2020-01-01T00:00:00Z"},
                   "contentDetails": {"duration": "PT1H2M3S"}}])[0]["secs"] == 3723
    assert not parse([{"id": "a", "snippet": {"title": "t", "channelId": "c", "publishedAt": "2020-01-01T00:00:00Z",
                                              "liveBroadcastContent": "upcoming"}}])[0]["public"]  # unaired live
    page = report_html([section_html("demo", a, [])], [("demo", "Demo Kitchen")])
    assert "&lt;b&gt;" in page and "long title <b>" not in page  # titles are escaped
    assert page.count("<circle") == 10 and "ytg.py compete demo add" in page
    assert "Who watches" in page and "1,500 of 4,000" in page and "Phone" in page
    print("selftest ok")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth").add_argument("slug")
    sub.add_parser("channels")
    s = sub.add_parser("keywords")
    s.add_argument("seed")
    s.add_argument("--score", type=int, default=5, help="how many suggestions to score (each takes a few seconds)")
    s.add_argument("--lang", default="en")
    s.add_argument("--region", default=REGION)
    s = sub.add_parser("outliers")
    s.add_argument("ref")
    s.add_argument("-n", type=int, default=50, help="videos to read")
    s.add_argument("--top", type=int, default=20)
    s = sub.add_parser("compete")
    s.add_argument("slug")
    s.add_argument("action", nargs="?", choices=["add", "rm"])
    s.add_argument("refs", nargs="*")
    s = sub.add_parser("ideas")
    s.add_argument("slug")
    s.add_argument("--days", type=int, default=30)
    s = sub.add_parser("similar")
    s.add_argument("ref")
    s.add_argument("--top", type=int, default=15)
    sub.add_parser("compare").add_argument("refs", nargs="+")
    s = sub.add_parser("questions")
    s.add_argument("ref")
    s.add_argument("--pages", type=int, default=3, help="hundreds of newest comments to read (1 quota unit each)")
    s.add_argument("--top", type=int, default=20)
    s = sub.add_parser("review")
    s.add_argument("slug")
    s.add_argument("video", nargs="?")
    sub.add_parser("changes")
    s = sub.add_parser("video")
    s.add_argument("ref")
    s.add_argument("--keyword")
    s = sub.add_parser("title")
    s.add_argument("text")
    s.add_argument("--keyword")
    s = sub.add_parser("trending")
    s.add_argument("--region", default=REGION)
    s.add_argument("--category", help="YouTube category id, e.g. 20 gaming, 27 education")
    s.add_argument("-n", type=int, default=25)
    s = sub.add_parser("audit")
    s.add_argument("slug")
    s.add_argument("--days", type=int, default=28)
    s = sub.add_parser("report")
    s.add_argument("--out", default=str(DATA / "report.html"))
    s.add_argument("--demo", action="store_true", help="made-up data, no sign-in needed")
    sub.add_parser("selftest")
    a = p.parse_args()
    try:
        if a.cmd == "selftest":
            return selftest()
        if a.cmd == "auth":
            return cmd_auth(a)
        data, show = globals()[f"cmd_{a.cmd}"](a)
        print(json.dumps(data, indent=1, default=str, ensure_ascii=False)) if a.json else show()
        if UNITS and not a.json:
            print(f"\n(API quota used: {UNITS} of 10,000 a day)", file=sys.stderr)
    except ApiError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
