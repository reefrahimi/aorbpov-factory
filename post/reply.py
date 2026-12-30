"""Reply to new A/B votes on the latest Short, so voters see their vote counted.

Runs from the hourly retry slots once the day's part is already up. Remembers which
comments it has answered in state/<channel>-replied.json, and caps replies per run
to stay far inside the YouTube API quota.
"""
import argparse, json, random, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "post"))
import youtube  # noqa: E402

LINES = {
    "A": ["Counted: A ✅ {nxt} drops tomorrow.", "A it is, if enough people agree 👀 {nxt} tomorrow.",
          "Vote counted for A. Tell a friend to back you up 😅"],
    "B": ["Counted: B ✅ {nxt} drops tomorrow.", "B it is, if enough people agree 👀 {nxt} tomorrow.",
          "Vote counted for B. Tell a friend to back you up 😅"],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", required=True)
    ap.add_argument("--max", type=int, default=8)  # replies cost 50 quota units each
    a = ap.parse_args()
    st = json.loads((ROOT / "state" / f"{a.channel}.json").read_text())
    vid = st.get("last_video_id")
    if not vid or not st.get("series"):
        print("nothing to reply to")
        return
    done_path = ROOT / "state" / f"{a.channel}-replied.json"
    done = set(json.loads(done_path.read_text())) if done_path.exists() else set()
    token = youtube.access_token(a.channel)
    me = youtube.own_channel_id(token)
    n = st.get("next_part", 2)
    try:
        solo = json.loads((ROOT / "series" / a.channel / st["series"]).read_text()).get("format") == "standalone"
    except Exception:
        solo = False
    nxt = "The result" if solo else f"Part {n}"
    sent = 0
    for cid, letter in youtube.new_votes(token, vid, exclude_channel=me):
        if cid in done or sent >= a.max:
            continue
        try:
            youtube.reply(token, cid, random.choice(LINES[letter]).format(nxt=nxt))
            done.add(cid)
            sent += 1
        except Exception as e:
            print(f"reply skipped: {e}")
            break
    done_path.write_text(json.dumps(sorted(done)[-3000:]))
    print(f"[{a.channel}] replied to {sent} new votes")


if __name__ == "__main__":
    main()
