"""Minimal YouTube Data API v3 client: token refresh, resumable upload, comment votes.

Each channel needs three secrets (see README): YT_CLIENT_ID, YT_CLIENT_SECRET (shared by
all channels, from one Google Cloud project) and YT_REFRESH_TOKEN_<CHANNEL> (one per channel).
"""
import os, re, time, json
import requests

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
API = "https://www.googleapis.com/youtube/v3"


def access_token(channel):
    rt = os.environ.get(f"YT_REFRESH_TOKEN_{channel.upper()}")
    if not rt:
        raise SystemExit(f"Missing secret YT_REFRESH_TOKEN_{channel.upper()}")
    r = requests.post(TOKEN_URL, data={
        "client_id": os.environ["YT_CLIENT_ID"],
        "client_secret": os.environ["YT_CLIENT_SECRET"],
        "refresh_token": rt,
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def upload(token, path, title, description, tags=None, privacy="public"):
    meta = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags or [],
            "categoryId": "1",  # Film & Animation
        },
        "status": {
            "privacyStatus": privacy,
            # Must be False or comments (the votes) are switched off.
            "selfDeclaredMadeForKids": False,
            # Cartoon animation, nothing realistic: no altered/synthetic disclosure needed.
            "containsSyntheticMedia": False,
        },
    }
    size = os.path.getsize(path)
    init = requests.post(
        UPLOAD_URL,
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4",
                 "X-Upload-Content-Length": str(size)},
        data=json.dumps(meta), timeout=60)
    init.raise_for_status()
    loc = init.headers["Location"]
    for attempt in range(5):
        with open(path, "rb") as f:
            r = requests.put(loc, data=f, headers={"Authorization": f"Bearer {token}",
                                                   "Content-Type": "video/mp4"}, timeout=600)
        if r.status_code in (200, 201):
            return r.json()
        if r.status_code in (500, 502, 503, 504):
            time.sleep(2 ** attempt * 5)
            continue
        r.raise_for_status()
    raise SystemExit("Upload kept failing")


VOTE = re.compile(r"^\W*(?:option\s*)?([AB])\b", re.I)


def tally_votes(token, video_id, max_pages=10):
    """Count one vote per commenter: the first A/B their top-level comment starts with."""
    votes, seen, page = {"A": 0, "B": 0}, set(), None
    top = (0, "")
    for _ in range(max_pages):
        params = {"part": "snippet", "videoId": video_id, "maxResults": 100,
                  "textFormat": "plainText", "order": "time"}
        if page:
            params["pageToken"] = page
        r = requests.get(f"{API}/commentThreads", params=params,
                         headers={"Authorization": f"Bearer {token}"}, timeout=30)
        r.raise_for_status()
        data = r.json()
        for item in data.get("items", []):
            c = item["snippet"]["topLevelComment"]["snippet"]
            author = c.get("authorChannelId", {}).get("value") or c.get("authorDisplayName")
            m = VOTE.match(c.get("textDisplay", ""))
            if m and author not in seen:
                seen.add(author)
                votes[m.group(1).upper()] += 1
                if c.get("likeCount", 0) >= top[0]:
                    top = (c.get("likeCount", 0), c.get("authorDisplayName", ""))
        page = data.get("nextPageToken")
        if not page:
            break
    return votes, top[1]
