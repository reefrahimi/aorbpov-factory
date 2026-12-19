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


def own_channel_id(token):
    r = requests.get(f"{API}/channels", params={"part": "id", "mine": "true"},
                     headers={"Authorization": f"Bearer {token}"}, timeout=30)
    r.raise_for_status()
    items = r.json().get("items", [])
    return items[0]["id"] if items else None


def post_comment(token, video_id, text):
    """Top-level comment from the channel itself (the API can't pin it)."""
    r = requests.post(f"{API}/commentThreads", params={"part": "snippet"},
                      headers={"Authorization": f"Bearer {token}"},
                      json={"snippet": {"videoId": video_id,
                                        "topLevelComment": {"snippet": {"textOriginal": text}}}},
                      timeout=30)
    r.raise_for_status()
    return r.json()["id"]


def find_playlist(token, title):
    """Reuse a playlist with this exact title if the channel already has one."""
    page = None
    for _ in range(5):
        params = {"part": "snippet", "mine": "true", "maxResults": 50}
        if page:
            params["pageToken"] = page
        r = requests.get(f"{API}/playlists", params=params,
                         headers={"Authorization": f"Bearer {token}"}, timeout=30)
        r.raise_for_status()
        data = r.json()
        for it in data.get("items", []):
            if it["snippet"]["title"] == title[:150]:
                return it["id"]
        page = data.get("nextPageToken")
        if not page:
            return None
    return None


def ensure_playlist(token, playlist_id, title, description, privacy):
    if playlist_id:
        return playlist_id
    found = find_playlist(token, title)
    if found:
        return found
    r = requests.post(f"{API}/playlists", params={"part": "snippet,status"},
                      headers={"Authorization": f"Bearer {token}"},
                      json={"snippet": {"title": title[:150], "description": description[:5000]},
                            "status": {"privacyStatus": privacy}}, timeout=30)
    r.raise_for_status()
    return r.json()["id"]


def add_to_playlist(token, playlist_id, video_id, tries=6):
    """New playlists and fresh uploads can answer 409 for a little while: wait and retry."""
    for attempt in range(tries):
        r = requests.post(f"{API}/playlistItems", params={"part": "snippet"},
                          headers={"Authorization": f"Bearer {token}"},
                          json={"snippet": {"playlistId": playlist_id,
                                            "resourceId": {"kind": "youtube#video", "videoId": video_id}}},
                          timeout=30)
        if r.status_code in (409, 500, 503) and attempt < tries - 1:
            time.sleep(10 * (attempt + 1))
            continue
        r.raise_for_status()
        return


def tally_votes(token, video_id, max_pages=10, exclude_channel=None):
    """Count one vote per commenter: the first A/B their top-level comment starts with.
    The channel's own comments (its vote prompt) are never counted."""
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
            if exclude_channel and author == exclude_channel:
                continue
            text = c.get("textDisplay", "").replace("\U0001F170", "A").replace("\U0001F171", "B")
            m = VOTE.match(text)
            if m and author not in seen:
                seen.add(author)
                votes[m.group(1).upper()] += 1
                if c.get("likeCount", 0) >= top[0]:
                    top = (c.get("likeCount", 0), c.get("authorDisplayName", ""))
        page = data.get("nextPageToken")
        if not page:
            break
    return votes, top[1]


def video_stats(token, ids):
    """Public numbers for up to 50 videos: views, likes, comments, and when each went up."""
    out = {}
    for k in range(0, len(ids), 50):
        r = requests.get(f"{API}/videos", params={"part": "statistics,snippet,contentDetails",
                                                  "id": ",".join(ids[k:k + 50])},
                         headers={"Authorization": f"Bearer {token}"}, timeout=30)
        r.raise_for_status()
        for it in r.json().get("items", []):
            st = it.get("statistics", {})
            out[it["id"]] = {"views": int(st.get("viewCount", 0)), "likes": int(st.get("likeCount", 0)),
                             "comments": int(st.get("commentCount", 0)),
                             "published": it["snippet"].get("publishedAt"),
                             "duration": it.get("contentDetails", {}).get("duration")}
    return out


def new_votes(token, video_id, exclude_channel=None, max_pages=5):
    """Top-level A/B votes on a video: [(comment_id, letter)] newest first."""
    out, page = [], None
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
            author = c.get("authorChannelId", {}).get("value")
            if exclude_channel and author == exclude_channel:
                continue
            text = c.get("textDisplay", "").replace("\U0001F170", "A").replace("\U0001F171", "B")
            m = VOTE.match(text)
            if m:
                out.append((item["id"], m.group(1).upper()))
        page = data.get("nextPageToken")
        if not page:
            break
    return out


def reply(token, parent_id, text):
    r = requests.post(f"{API}/comments", params={"part": "snippet"},
                      headers={"Authorization": f"Bearer {token}"},
                      json={"snippet": {"parentId": parent_id, "textOriginal": text}}, timeout=30)
    r.raise_for_status()
