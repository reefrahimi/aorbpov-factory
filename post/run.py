"""Post the next Short for one channel.

  python post/run.py --channel aorbpov            # real run (GitHub Actions)
  python post/run.py --channel aorbpov --dry-run  # render only, no API calls

Each run: count A/B votes on the last Short, render the next part with the winning
branch, upload it, and save progress in state/<channel>.json. When a series ends, the
next file in series/<channel>/ (alphabetical) starts on the following run.
"""
import argparse, datetime, json, os, random, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "render"))
sys.path.insert(0, str(ROOT / "post"))
import render as R  # noqa: E402
import meta  # noqa: E402


def load_state(channel):
    p = ROOT / "state" / f"{channel}.json"
    if p.exists():
        return p, json.loads(p.read_text())
    return p, {"series": None, "next_part": 1, "last_video_id": None, "done": [], "log": [], "playlists": {}}


def pick_series(channel, state):
    folder = ROOT / "series" / channel
    for f in sorted(folder.glob("*.json")):
        if f.name not in state["done"]:
            return f.name
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--branch", choices=["A", "B"], help="force a branch (dry runs)")
    ap.add_argument("--privacy", default=os.environ.get("YT_PRIVACY", "public"))
    ap.add_argument("--once-per-day", action="store_true",
                    help="skip if a part was already posted today (Pacific time); used by the backup schedules")
    a = ap.parse_args()

    state_path, st = load_state(a.channel)
    today = (datetime.datetime.utcnow() - datetime.timedelta(hours=8)).date().isoformat()
    if a.once_per_day and (datetime.datetime.utcnow() - datetime.timedelta(hours=8)).hour < 9:
        print(f"[{a.channel}] before 9 AM Pacific, not posting yet")
        return
    if a.once_per_day and st.get("last_post_date") == today:
        print(f"[{a.channel}] already posted today ({today}); nothing to do")
        return
    if not st["series"]:
        st["series"] = pick_series(a.channel, st)
        st["next_part"] = 1
        if not st["series"]:
            print(f"[{a.channel}] No unposted series left. Add a new file to series/{a.channel}/.")
            return
    series_path = ROOT / "series" / a.channel / st["series"]
    series = json.loads(series_path.read_text())
    n = st["next_part"]
    part = next((p for p in series["parts"] if p["part"] == n), None)
    if part is None:
        print(f"[{a.channel}] {st['series']} has no episode {n} yet. Add more episodes to keep posting.")
        return

    token = None if a.dry_run else __import__("youtube").access_token(a.channel)
    me = None if a.dry_run else __import__("youtube").own_channel_id(token)
    branch, top_voter, votes = None, "", None
    if "opening" in part:
        if a.branch or a.dry_run:
            branch = a.branch or "A"
        else:
            import youtube
            votes, top_voter = youtube.tally_votes(token, st["last_video_id"], exclude_channel=me)
            if votes["A"] == votes["B"]:
                branch = random.choice("AB")
            else:
                branch = "A" if votes["A"] > votes["B"] else "B"
            print(f"[{a.channel}] votes {votes} -> {branch}")
    prev = next((p for p in series["parts"] if p["part"] == n - 1), None)
    winner_text = prev["choice"][branch] if (prev and branch) else ""

    out = ROOT / "out" / f"{a.channel}-{series_path.stem}-p{n}{branch or ''}.mp4"
    out.parent.mkdir(exist_ok=True)
    R.render(str(series_path), n, branch, str(out),
             extra={"shoutout": top_voter, "votes": votes} if votes else None)

    def fill(s):
        return s.replace("{winner_text}", winner_text.lower()).replace("{winner}", branch or "")
    st.setdefault("playlists", {})
    playlist_id = st["playlists"].get(st["series"])
    prev_links = [(e["part"], f"https://youtube.com/shorts/{e['video']}")
                  for e in st["log"] if e["series"] == st["series"]]
    playlist_url = f"https://www.youtube.com/playlist?list={playlist_id}" if playlist_id else None
    title = meta.title(series, part, fill)
    desc = meta.description(series, part, fill, a.channel, prev_links, playlist_url, votes, branch)
    if top_voter:
        desc = desc.replace("\nFollow @", f"\nTop vote last part: {top_voter}. Thanks!\nFollow @", 1)
    print(f"[{a.channel}] {title}")
    print(desc)

    if a.dry_run:
        print(f"[{a.channel}] dry run: rendered {out}, nothing uploaded, state unchanged")
        return

    import youtube
    video = youtube.upload(token, str(out), title, desc, tags=meta.tags(series), privacy=a.privacy)
    print(f"[{a.channel}] uploaded https://youtube.com/shorts/{video['id']}")
    # Extras that help discovery; a failure here never undoes the upload.
    try:
        youtube.post_comment(token, video["id"], meta.vote_comment(part, series))
    except Exception as e:
        print(f"[{a.channel}] vote comment skipped: {e}")
    try:
        playlist_id = youtube.ensure_playlist(
            token, playlist_id, f"{series['title']}: full series | A or B POV",
            f"Every part of {series['title']} in order. You vote, the story follows.", a.privacy)
        st["playlists"][st["series"]] = playlist_id  # saved even if the add below fails
        youtube.add_to_playlist(token, playlist_id, video["id"])
    except Exception as e:
        print(f"[{a.channel}] playlist skipped: {e}")
    st["log"].append({"series": st["series"], "part": n, "branch": branch, "video": video["id"],
                      "votes_in": votes, "title": title, "experiment": part.get("experiment")})
    # Snapshot every past video's numbers so trends can be tracked from the repo alone.
    try:
        ids = [e["video"] for e in st["log"]]
        stats = youtube.video_stats(token, ids)
        sp = state_path.with_name(f"{a.channel}-stats.json")
        hist = json.loads(sp.read_text()) if sp.exists() else []
        hist.append({"taken": datetime.datetime.utcnow().isoformat(timespec="minutes") + "Z",
                     "videos": [dict(e, **stats.get(e["video"], {})) for e in st["log"]]})
        sp.write_text(json.dumps(hist[-400:], indent=1))
    except Exception as e:
        print(f"[{a.channel}] stats snapshot skipped: {e}")
    st["last_video_id"] = video["id"]
    st["last_post_date"] = (datetime.datetime.utcnow() - datetime.timedelta(hours=8)).date().isoformat()
    if part.get("final"):
        st["done"].append(st["series"])
        st["series"], st["next_part"] = None, 1
    else:
        st["next_part"] = n + 1
    state_path.write_text(json.dumps(st, indent=2))


if __name__ == "__main__":
    main()
