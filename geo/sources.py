"""Collectors. Each yields plain dicts from an official API; none logs in as a user.

A collector with no key configured is skipped and reported, never faked.
"""
import hashlib
import hmac
import html
import re
from datetime import datetime, timedelta, timezone

from . import config
from .config import env
from .db import now
from .http import ApiError, QuotaExhausted, request

# Cheap filter before spending AI calls: keep things that read like a question, a problem
# or a recommendation, in English or Hinglish. The AI makes the real relevance decision.
LOOKS_USEFUL = re.compile(
    r"\?|\b(how|what|which|why|when|can|should|does|is it|suggest|recommend|advice|help|please|pls|plz|"
    r"hair ?fall|hair ?loss|falling|thinning|bald\w*|dandruff|regrow\w*|side ?effects?|worked|working|"
    r"used|using|tried|kya|kaise|kaun\w*|konsa|kitn\w*|kab|batao|bataye\w*|bataiye|baal|jhad\w*|jhar\w*|"
    r"ganja\w*|lagana|lagaye\w*|use kar\w*)\b|क्या|कैसे|कौन|बाल|झड़", re.I)


def clean(text):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def worth_reading(text):
    return 15 <= len(text) and not re.search(r"https?://|wa\.me|whatsapp", text, re.I) \
        and bool(LOOKS_USEFUL.search(text))


def hash_author(source, author):
    secret = env("ADMIN_TOKEN", "local").encode()
    return hmac.new(secret, f"{source}:{author}".encode(), hashlib.sha256).hexdigest()[:24]


def _signal(source, external_id, thread_id, thread_title, url, text, author, posted_at):
    return dict(source=source, external_id=external_id, thread_id=thread_id,
                thread_title=clean(thread_title)[:300], url=url, text=clean(text)[:1500],
                author_hash=hash_author(source, author), posted_at=posted_at)


def _from_epoch(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).replace(tzinfo=None)


def youtube():
    """Comments under recent Indian hair-care videos. About 900 of 10,000 free daily units."""
    key = {"key": env("YOUTUBE_API_KEY")}
    api = "https://www.googleapis.com/youtube/v3/"
    since = (now() - timedelta(days=365)).isoformat() + "Z"
    videos = {}
    for query in config.YOUTUBE_SEARCHES:
        found = request("GET", api + "search", params={
            "part": "snippet", "type": "video", "q": query, "regionCode": "IN",
            "publishedAfter": since, "maxResults": config.YOUTUBE_VIDEOS_PER_SEARCH, **key})
        for item in found.get("items", []):
            videos[item["id"]["videoId"]] = item["snippet"]["title"]
    for video_id, title in videos.items():
        try:
            page = request("GET", api + "commentThreads", params={
                "part": "snippet", "videoId": video_id, "order": "time", "maxResults": 100,
                "textFormat": "plainText", **key})
        except QuotaExhausted:
            raise
        except ApiError:
            continue  # comments are switched off on this video
        for item in page.get("items", []):
            c = item["snippet"]["topLevelComment"]["snippet"]
            if worth_reading(clean(c["textDisplay"])):
                yield _signal(
                    "youtube", item["id"], video_id, title,
                    f"https://www.youtube.com/watch?v={video_id}&lc={item['id']}", c["textDisplay"],
                    (c.get("authorChannelId") or {}).get("value", item["id"]),
                    datetime.fromisoformat(c["publishedAt"].replace("Z", "")).replace(microsecond=0))


def reddit():
    """Official Data API, app-only OAuth. Reddit has to approve the app first."""
    agent = {"User-Agent": env("REDDIT_USER_AGENT", "geo-visibility-engine/1.0")}
    token = request("POST", "https://www.reddit.com/api/v1/access_token", headers=agent,
                    auth=(env("REDDIT_CLIENT_ID"), env("REDDIT_CLIENT_SECRET")),
                    data={"grant_type": "client_credentials"})["access_token"]
    headers = {**agent, "Authorization": f"Bearer {token}"}
    for sub in config.REDDIT_SUBS:
        for query in config.REDDIT_SEARCHES:
            try:
                page = request("GET", f"https://oauth.reddit.com/r/{sub}/search", headers=headers,
                               params={"q": query, "restrict_sr": 1, "sort": "new", "t": "year",
                                       "limit": 100, "raw_json": 1})
            except QuotaExhausted:
                raise
            except ApiError:
                break  # private, banned or renamed subreddit
            for child in page["data"]["children"]:
                p = child["data"]
                text = f"{p['title']}. {p.get('selftext', '')}"
                if p.get("author") in (None, "[deleted]", "AutoModerator") or p.get("stickied"):
                    continue
                yield _signal("reddit", p["id"], p["id"], p["title"],
                              "https://www.reddit.com" + p["permalink"], text, p["author"],
                              _from_epoch(p["created_utc"]))


def stackexchange():
    """Open API. Few and mostly older questions, but well phrased and openly licensed."""
    key = {"key": env("STACKEXCHANGE_KEY")} if env("STACKEXCHANGE_KEY") else {}
    for site in config.STACKEXCHANGE_SITES:
        for query in config.STACKEXCHANGE_SEARCHES:
            page = request("GET", "https://api.stackexchange.com/2.3/search/advanced", params={
                "site": site, "title": query, "pagesize": 50, "sort": "creation",
                "order": "desc", "filter": "withbody", **key})
            for q in page.get("items", []):
                yield _signal("stackexchange", f"{site}-{q['question_id']}", f"{site}-{q['question_id']}",
                              q["title"], q["link"], f"{clean(q['title'])}. {q.get('body', '')}",
                              q.get("owner", {}).get("user_id", q["question_id"]),
                              _from_epoch(q["creation_date"]))


# name -> (collector, environment variables it cannot run without)
SOURCES = {
    "youtube": (youtube, ["YOUTUBE_API_KEY"]),
    "reddit": (reddit, ["REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET"]),
    "stackexchange": (stackexchange, []),
}


def missing_keys(name):
    return [k for k in SOURCES[name][1] if not env(k)]


def pilgrim_products():
    """Pilgrim's public hair-care catalogue: {handle: {title, url, price, about}}.
    Products whose very name is a medical claim ("Hair Regrowth Kit") are left out of content."""
    products = request("GET", config.PILGRIM_PRODUCTS_URL)["products"]
    return {p["handle"]: {
        "title": p["title"], "url": f"https://discoverpilgrim.com/products/{p['handle']}",
        "price": p["variants"][0]["price"],
        "about": clean(p["body_html"]).split("Marketed in India by")[0][:1200],
    } for p in products if "regrow" not in p["title"].lower()}
