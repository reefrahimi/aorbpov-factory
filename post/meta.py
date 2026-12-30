"""Titles, descriptions, tags and the vote comment for each Short.

Built from the series file so every part gets the same proven structure:
hook line -> the two options -> call to vote -> catch-up links -> playlist -> hashtags.
YouTube shows the first three hashtags above the title, so the strongest go first.
"""

BASE_HASHTAGS = ["#shorts", "#pov", "#animation", "#whatwouldyoudo", "#storytime", "#wouldyourather"]
BASE_TAGS = ["pov", "pov animation", "what would you do", "would you rather", "choose your own adventure",
             "interactive story", "animated story", "storytime", "you decide", "a or b", "shorts"]


MAX_HASHTAGS = 30  # YouTube ignores every hashtag on a video with more than 60


def title(series, part, fill):
    t = fill(part["title"]).replace("#shorts", "").strip()
    if len(t) + 8 <= 100:
        t += " #shorts"
    return t[:100]


def description(series, part, fill, channel, prev_links, playlist_url, votes=None, winner=None):
    n = part["part"]
    lines = []
    if part.get("hook_line"):
        lines.append(fill(part["hook_line"]))
    elif part.get("choice"):
        lines.append("What would YOU do? Comment A or B 👇")
    if winner and votes and sum(votes.values()):
        pct = round(100 * votes[winner] / sum(votes.values()))
        lines.append(f"Last part, {pct}% of you voted {winner}. Here's what happened.")
    solo = series.get("format") == "standalone"
    if part.get("choice"):
        lines += ["", f"🅰️ {part['choice']['A']}", f"🅱️ {part['choice']['B']}", "",
                  "Most votes wins. Tomorrow's episode opens with what happened." if solo else
                  f"Most votes decides Part {n + 1}. It drops tomorrow."]
    elif part.get("final"):
        lines += ["", "That's the finale. Thanks for steering this one.",
                  series.get("next_teaser", "A new series starts tomorrow.")]
    if prev_links and not solo:  # links in Shorts descriptions aren't clickable, so name the way in instead
        lines += ["", f"Missed Part 1? It's in the \"{series['title']}\" playlist on our channel."]
    lines += ["", f"Follow @{channel} so you don't miss the next part.", ""] if not solo else \
        ["", f"New dilemma every day. Follow @{channel} 🔔", ""]
    tags = series.get("hashtags", []) + part.get("hashtags", [])
    seen, ordered = set(), []
    for h in tags + BASE_HASHTAGS:
        if h.lower() not in seen:
            seen.add(h.lower())
            ordered.append(h)
    lines.append(" ".join(ordered[:MAX_HASHTAGS]))  # well under YouTube's limit; past 60 it ignores them all
    return "\n".join(lines)[:5000]


def tags(series):
    out, seen, total = [], set(), 0
    for t in series.get("tags", []) + BASE_TAGS:
        if t.lower() in seen or total + len(t) > 450:
            continue
        seen.add(t.lower())
        out.append(t)
        total += len(t)
    return out


def vote_comment(part, series=None):
    n = part["part"]
    if series and series.get("format") == "standalone" and part.get("choice"):
        return (f"👇 VOTE HERE: comment A or B. Tomorrow's episode shows what happens.\n"
                f"🅰️ {part['choice']['A']}\n🅱️ {part['choice']['B']}")
    if part.get("final"):
        return "🎬 Series over! Which choice was the hardest? Next series starts tomorrow, follow so you don't miss Part 1."
    return (f"👇 VOTE HERE: comment A or B. One vote each, and the winning choice happens in Part {n + 1} tomorrow.\n"
            f"🅰️ {part['choice']['A']}\n🅱️ {part['choice']['B']}")
