"""Post the next Short for one channel.

  python post/run.py --channel aorbpov            # real run (GitHub Actions)
  python post/run.py --channel aorbpov --dry-run  # render only, no API calls

Each run: count A/B votes on the last Short, render the next part with the winning
branch, upload it, and save progress in state/<channel>.json. When a series ends, the
next file in series/<channel>/ (alphabetical) starts on the following run.
"""
import argparse, json, os, random, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "render"))
sys.path.insert(0, str(ROOT / "post"))
import render as R  # noqa: E402


def load_state(channel):
    p = ROOT / "state" / f"{channel}.json"
    if p.exists():
        return p, json.loads(p.read_text())
    return p, {"series": None, "next_part": 1, "last_video_id": None, "done": [], "log": []}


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
    a = ap.parse_args()

    state_path, st = load_state(a.channel)
    if not st["series"]:
        st["series"] = pick_series(a.channel, st)
        st["next_part"] = 1
        if not st["series"]:
            print(f"[{a.channel}] No unposted series left. Add a new file to series/{a.channel}/.")
            return
    series_path = ROOT / "series" / a.channel / st["series"]
    series = json.loads(series_path.read_text())
    n = st["next_part"]
    part = next(p for p in series["parts"] if p["part"] == n)

    token = None if a.dry_run else __import__("youtube").access_token(a.channel)
    branch, top_voter = None, ""
    if "opening" in part:
        if a.branch or a.dry_run:
            branch = a.branch or "A"
        else:
            import youtube
            votes, top_voter = youtube.tally_votes(token, st["last_video_id"])
            if votes["A"] == votes["B"]:
                branch = random.choice("AB")
            else:
                branch = "A" if votes["A"] > votes["B"] else "B"
            print(f"[{a.channel}] votes {votes} -> {branch}")
    prev = next((p for p in series["parts"] if p["part"] == n - 1), None)
    winner_text = prev["choice"][branch] if (prev and branch) else ""

    out = ROOT / "out" / f"{a.channel}-{series_path.stem}-p{n}{branch or ''}.mp4"
    out.parent.mkdir(exist_ok=True)
    R.render(str(series_path), n, branch, str(out))

    def fill(s):
        return s.replace("{winner_text}", winner_text.lower()).replace("{winner}", branch or "")
    title = fill(part["title"])
    desc = fill(part["description"])
    if top_voter:
        desc += f"\n\nTop vote last part: {top_voter} (thanks!)"
    print(f"[{a.channel}] {title}")

    if a.dry_run:
        print(f"[{a.channel}] dry run: rendered {out}, nothing uploaded, state unchanged")
        return

    import youtube
    video = youtube.upload(token, str(out), title, desc,
                           tags=series.get("tags", ["animation", "pov", "storytime"]),
                           privacy=a.privacy)
    print(f"[{a.channel}] uploaded https://youtube.com/shorts/{video['id']}")
    st["log"].append({"series": st["series"], "part": n, "branch": branch, "video": video["id"]})
    st["last_video_id"] = video["id"]
    if part.get("final"):
        st["done"].append(st["series"])
        st["series"], st["next_part"] = None, 1
    else:
        st["next_part"] = n + 1
    state_path.write_text(json.dumps(st, indent=2))


if __name__ == "__main__":
    main()
