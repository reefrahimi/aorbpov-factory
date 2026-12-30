"""Render one part of a series to a 1080x1920 MP4 with voiceover and sound.

Usage:
  python render/render.py series/aorbpov/01-the-raft.json --part 1 [--branch A|B] [--out out/x.mp4]

Everything is drawn with cairo and voiced with Kokoro (free, open-source). Scenes come
from the series JSON: the chosen branch's "opening" scenes, then the shared "main"
scenes, then a choice card unless the part is the finale. Each scene lasts at least
as long as its voice line.
"""
import argparse, json, math, random, subprocess, sys, tempfile
from pathlib import Path
import cairocffi as cairo
import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import person as P  # noqa: E402
import audio as A  # noqa: E402

W, H, FPS = 1080, 1920, 30
FONT = "Poppins"
CHOICE_MIN = 4.5
# Per-channel look, set from the series file's "theme" (A or B POV uses the defaults).
THEME = {}


def THEME_WEIGHT():
    return cairo.FONT_WEIGHT_NORMAL if THEME.get("font_weight") == "normal" else cairo.FONT_WEIGHT_BOLD


def ACCENT():
    return rgb(THEME["accent"]) if THEME.get("accent") else (1, 0.86, 0.2)


# ---------- helpers ----------
def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def mixc(c0, c1, k):
    return tuple(a + (b - a) * k for a, b in zip(c0, c1))


def vgrad(y0, y1, c0, c1):
    g = cairo.LinearGradient(0, y0, 0, y1)
    g.add_color_stop_rgb(0, *(rgb(c0) if isinstance(c0, str) else c0))
    g.add_color_stop_rgb(1, *(rgb(c1) if isinstance(c1, str) else c1))
    return g


def ease_out(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def rounded(ctx, x, y, w, h, r):
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    ctx.close_path()


def font(ctx, size):
    ctx.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, THEME_WEIGHT())
    ctx.set_font_size(size)


def wrap(ctx, text, maxw):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if ctx.text_extents(t)[4] > maxw and cur:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines


def outlined_text(ctx, text, cx, y, fill, stroke=(0, 0, 0), sw=14):
    adv = ctx.text_extents(text)[4]
    ctx.new_path()
    ctx.move_to(cx - adv / 2, y)
    ctx.text_path(text)
    ctx.set_source_rgb(*stroke)
    ctx.set_line_width(sw)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.stroke_preserve()
    ctx.set_source_rgb(*fill)
    ctx.fill()


def soft_circle(ctx, x, y, r, color, alpha):
    g = cairo.RadialGradient(x, y, 0, x, y, r)
    g.add_color_stop_rgba(0, *color, alpha)
    g.add_color_stop_rgba(1, *color, 0)
    ctx.set_source(g)
    ctx.new_path()
    ctx.arc(x, y, r, 0, 2 * math.pi)
    ctx.fill()


def pine(ctx, x, y, h, color):
    w = h * 0.42
    ctx.set_source_rgb(*color)
    ctx.new_path()
    for k in range(3):
        top = y - h + k * h * 0.26
        base = y - h * 0.18 + k * h * 0.06 - (2 - k) * h * 0.22
        ww = w * (0.55 + k * 0.25)
        ctx.move_to(x, top)
        ctx.line_to(x + ww, base)
        ctx.line_to(x - ww, base)
        ctx.close_path()
    ctx.fill()
    ctx.rectangle(x - h * 0.04, y - h * 0.2, h * 0.08, h * 0.2)
    ctx.fill()


# ---------- cast ----------
def draw_cast(ctx, sc, spots, t, talk):
    order = sorted(spots.items(), key=lambda kv: kv[1][1])  # farther (higher) first
    seats = sc.get("_seat", {})
    for i, (name, (x, y, s)) in enumerate(order):
        real = seats.get(name, name)
        c = sc.get("cast", {}).get(real, sc.get("cast", {}).get(name, {}))
        P.draw_person(ctx, x, y, s, P.CAST[real], c.get("expr", "calm"), c.get("pose", "stand"),
                      t, talk.get(real, talk.get(name, 0.0)), c.get("prop"), seed=1.7 * (i + 1))


# ---------- sets ----------
CLOUDS = [(random.Random(i).uniform(0, W), random.Random(i + 50).uniform(80, 520),
           random.Random(i + 90).uniform(90, 170)) for i in range(7)]


def sky(ctx, horizon, t, top="#5fb7f0", bottom="#d9f1ff", sun=(840, 300)):
    ctx.set_source(vgrad(0, horizon, top, bottom))
    ctx.rectangle(0, 0, W, horizon)
    ctx.fill()
    soft_circle(ctx, *sun, 420, (1, 0.97, 0.85), 0.55)
    soft_circle(ctx, *sun, 90, (1, 1, 0.95), 0.95)
    for (x, y, r) in CLOUDS:
        xx = (x + t * 12) % (W + 400) - 200
        if y + r * 0.4 > horizon:
            continue
        for dx, dy, k in ((0, 0, 1), (-r * 0.6, r * 0.15, 0.7), (r * 0.6, r * 0.12, 0.75), (r * 0.2, -r * 0.25, 0.7)):
            ctx.save()
            ctx.translate(xx + dx, y + dy)
            ctx.scale(1.6, 1)
            soft_circle(ctx, 0, 0, r * k * 0.75, (1, 1, 1), 0.85)
            ctx.restore()


def mountains(ctx, base, layers):
    for k, (col, amp, freq, off, height) in enumerate(layers):
        ctx.set_source_rgb(*rgb(col))
        ctx.new_path()
        ctx.move_to(-700, base)
        for x in range(-700, W + 730, 30):
            y = base - height - amp * (0.6 * math.sin(x / freq + off) + 0.4 * math.sin(x / (freq * 0.37) + off * 2))
            ctx.line_to(x, y)
        ctx.line_to(W + 700, base)
        ctx.close_path()
        ctx.fill()


def treeline(ctx, base, color, h, seed):
    rnd = random.Random(seed)
    x = -20
    while x < W + 20:
        hh = h * rnd.uniform(0.7, 1.2)
        pine(ctx, x, base + 4, hh, color)
        x += hh * rnd.uniform(0.28, 0.45)


def bank_x(y, edge, side):
    """x of the river edge at height y (perspective)."""
    k = (y - edge) / (H - edge)
    return (360 - 520 * k) if side < 0 else (W - 360 + 520 * k)


# ---------- first-person camera helpers ----------
def world(ctx, cam, depth):
    """Shift a world layer for the camera. Head turns (yaw) move every layer the same;
    the body bobbing on the water gives parallax: nearer layers (depth -> 1) move more."""
    ctx.translate(-cam["yaw"], cam["bob"] * depth)


def birds(ctx, t, horizon, scared, seed=4):
    rnd = random.Random(seed)
    n = 9
    speed = 60 + 260 * scared
    for i in range(n):
        x0, y0 = rnd.uniform(-400, W), rnd.uniform(140, horizon - 260)
        x = (x0 + t * speed * rnd.uniform(0.8, 1.2)) % (W + 600) - 300
        y = y0 - scared * t * 25 % 200 + math.sin(t * 2 + i) * 10
        s = rnd.uniform(0.6, 1.1)
        flap = math.sin(t * (9 + 8 * scared) + i * 1.3)
        ctx.set_source_rgba(0.15, 0.18, 0.22, 0.85)
        ctx.set_line_width(4 * s)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.new_path()
        ctx.move_to(x - 22 * s, y - 10 * s * flap)
        ctx.curve_to(x - 12 * s, y - 14 * s * flap, x - 4 * s, y - 2 * s, x, y)
        ctx.curve_to(x + 4 * s, y - 2 * s, x + 12 * s, y - 14 * s * flap, x + 22 * s, y - 10 * s * flap)
        ctx.stroke()


def sway_pine(ctx, x, y, h, color, t, ph):
    ctx.save()
    ctx.translate(x, y)
    ctx.rotate(math.sin(t * 1.6 + ph) * 0.025)
    pine(ctx, 0, 0, h, color)
    ctx.restore()


def lens_glare(ctx, cam, t):
    sx = 860 - cam["yaw"]
    a = 0.5 + 0.1 * math.sin(t * 1.3)
    soft_circle(ctx, sx, 260, 260, (1, 0.95, 0.8), 0.35 * a)
    for k, (f, r, al) in enumerate(((0.45, 70, 0.10), (0.8, 40, 0.12), (1.25, 110, 0.06))):
        x = sx + (W / 2 - sx) * f * 2
        y = 260 + (H * 0.45 - 260) * f * 2
        soft_circle(ctx, x, y, r, (0.9, 0.95, 1), al * a)


def your_hands(ctx, cam, t, grip_y=1625, color_skin="#d9a37a", sleeve="#34405c", scared=0.0):
    jit = math.sin(t * 25) * 3 * scared
    for side in (-1, 1):
        hx = W / 2 + side * 330 - cam["yaw"] * 0.06 + jit * side
        hy = grip_y + math.sin(t * 2.1 + side) * 6
        # forearm from the bottom corner
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_source_rgb(0.13, 0.1, 0.1)
        ctx.set_line_width(150)
        ctx.new_path()
        ctx.move_to(W / 2 + side * 520, H + 120)
        ctx.line_to(hx + side * 30, hy + 60)
        ctx.stroke()
        ctx.set_source_rgb(*rgb(sleeve))
        ctx.set_line_width(140)
        ctx.new_path()
        ctx.move_to(W / 2 + side * 520, H + 120)
        ctx.line_to(hx + side * 30, hy + 70)
        ctx.stroke()
        # hand gripping the log
        skin = rgb(color_skin)
        ctx.set_source_rgb(0.13, 0.1, 0.1)
        rounded(ctx, hx - 78, hy - 40, 156, 120, 50)
        ctx.fill()
        ctx.set_source_rgb(*skin)
        rounded(ctx, hx - 74, hy - 36, 148, 112, 46)
        ctx.fill()
        for k in range(4):
            fx = hx - 60 + k * 38
            ctx.set_source_rgb(*mixc(skin, (0, 0, 0), 0.18))
            ctx.set_line_width(3)
            ctx.new_path()
            ctx.move_to(fx + 18, hy - 30)
            ctx.line_to(fx + 18, hy + 6)
            ctx.stroke()
        ctx.set_source_rgba(1, 1, 1, 0.18)
        ctx.new_path()
        ctx.arc(hx - 20, hy - 12, 22, 0, 2 * math.pi)
        ctx.fill()


def raft_pov(ctx, far_y=1480):
    """The raft seen from where you sit at its back edge: logs run away from you."""
    vx, vy = W / 2, 780
    near_y = H + 60
    nlogs = 8
    near_half, far_half = 900, 430
    for i in range(nlogs):
        a0 = -1 + 2 * i / nlogs
        a1 = -1 + 2 * (i + 1) / nlogs
        pts = [(W / 2 + a0 * near_half, near_y), (W / 2 + a1 * near_half, near_y),
               (W / 2 + a1 * far_half, far_y), (W / 2 + a0 * far_half, far_y)]
        g = cairo.LinearGradient(pts[0][0], 0, pts[1][0], 0)
        g.add_color_stop_rgb(0, *rgb("#5e3818"))
        g.add_color_stop_rgb(0.4, *rgb("#b27a40"))
        g.add_color_stop_rgb(1, *rgb("#4f2e12"))
        ctx.set_source(g)
        ctx.new_path()
        ctx.move_to(*pts[0])
        for p in pts[1:]:
            ctx.line_to(*p)
        ctx.close_path()
        ctx.fill_preserve()
        ctx.set_source_rgb(0.2, 0.12, 0.06)
        ctx.set_line_width(4)
        ctx.stroke()
        # rounded log ends at the far edge
        ex = (pts[2][0] + pts[3][0]) / 2
        ctx.set_source_rgb(*rgb("#d4a56a"))
        ctx.save()
        ctx.translate(ex, far_y)
        ctx.scale(abs(pts[2][0] - pts[3][0]) / 2, 14)
        ctx.new_path()
        ctx.arc(0, 0, 1, 0, 2 * math.pi)
        ctx.restore()
        ctx.fill()
    # rope bindings across the logs
    for k in (0.25, 0.7):
        y = far_y + (near_y - far_y) * k
        half = far_half + (near_half - far_half) * k
        ctx.set_source_rgb(*rgb("#e0c58f"))
        ctx.set_line_width(10 + 16 * k)
        ctx.new_path()
        ctx.move_to(W / 2 - half, y)
        ctx.line_to(W / 2 + half, y)
        ctx.stroke()


def eyelids(ctx, openness):
    """Black lids closing in from top and bottom, curved like an eye."""
    if openness >= 0.999:
        return
    gap = openness * H * 0.62
    ctx.set_source_rgb(0, 0, 0)
    ctx.new_path()
    ctx.move_to(-50, -50)
    ctx.line_to(W + 50, -50)
    ctx.line_to(W + 50, H / 2 - gap * 0.55)
    ctx.curve_to(W * 0.7, H / 2 - gap * 1.25, W * 0.3, H / 2 - gap * 1.25, -50, H / 2 - gap * 0.55)
    ctx.close_path()
    ctx.fill()
    ctx.new_path()
    ctx.move_to(-50, H + 50)
    ctx.line_to(W + 50, H + 50)
    ctx.line_to(W + 50, H / 2 + gap * 0.55)
    ctx.curve_to(W * 0.7, H / 2 + gap * 1.25, W * 0.3, H / 2 + gap * 1.25, -50, H / 2 + gap * 0.55)
    ctx.close_path()
    ctx.fill()
    ctx.set_source_rgba(0, 0, 0, 0.5 * (1 - openness))
    ctx.paint()


def set_river(ctx, sc, t):
    cam = sc["_cam"]
    dist = sc.get("dist", 0.2)
    horizon = 860
    edge = horizon + 25 + dist * 420
    speed = 0.06 + 0.35 * dist
    # sky, glare, birds (far: no parallax from bobbing)
    ctx.save()
    world(ctx, cam, 0.02)
    ctx.translate(-0.0, 0)
    ctx.save()
    ctx.translate(-W * 0.7, 0)
    ctx.scale(2.4, 1)
    sky(ctx, horizon + 60, t * 2.2, sun=(560, 300))
    ctx.restore()
    birds(ctx, t, horizon, min(1, dist * 1.6))
    mountains(ctx, horizon, [("#9fc6d8", 90, 160, 0.3, 190), ("#7fb3a0", 70, 120, 1.7, 115),
                             ("#5f9f7c", 50, 90, 2.9, 55)])
    ctx.restore()
    ctx.save()
    world(ctx, cam, 0.08)
    for k, x in enumerate(range(-400, W + 400, 34)):
        h = 70 + 40 * abs(math.sin(k * 1.7))
        sway_pine(ctx, x, horizon + 10, h, rgb("#3f7d5a"), t, k)
    # valley below the falls and the drop itself
    ctx.set_source(vgrad(horizon, edge, "#4f7f73", "#6f9c90"))
    ctx.rectangle(-400, horizon + 8, W + 800, edge - horizon)
    ctx.fill()
    for k, x in enumerate(range(-400, W + 400, 26)):
        sway_pine(ctx, x, edge - 4, 26 + 30 * dist + 10 * abs(math.sin(k)), rgb("#3e6b5f"), t, k)
    soft_circle(ctx, W / 2, edge - 10, 620, (1, 1, 1), 0.3 + 0.5 * dist)
    ctx.set_line_width(14)
    for k, col in enumerate([(1, .3, .3), (1, .65, .2), (1, .95, .3), (.4, .9, .4), (.3, .6, 1), (.6, .4, 1)]):
        ctx.set_source_rgba(*col, 0.14 + 0.14 * dist)
        ctx.new_path()
        ctx.arc(W / 2 + 160, edge + 80, 360 - k * 14, math.pi * 1.12, math.pi * 1.6)
        ctx.stroke()
    ctx.restore()

    # river surface and banks (mid/near: more parallax)
    ctx.save()
    world(ctx, cam, 0.35)
    ctx.set_source(vgrad(edge, H, mixc(rgb("#7fd0ea"), (1, 1, 1), 0.3), "#1561a5"))
    ctx.rectangle(-400, edge, W + 800, H - edge + 200)
    ctx.fill()
    # lip of the falls
    ctx.set_source_rgba(1, 1, 1, 0.95)
    ctx.new_path()
    ctx.move_to(-400, edge + 6)
    for x in range(-400, W + 440, 40):
        ctx.line_to(x, edge + 3 * math.sin(x / 50 + t * 7))
    ctx.line_to(W + 400, edge + 16)
    ctx.line_to(-400, edge + 16)
    ctx.close_path()
    ctx.fill()
    rnd = random.Random(11)
    for i in range(22):
        bx, ph = rnd.uniform(-200, W + 200), rnd.uniform(0, 1)
        p = (t * 0.3 + ph) % 1
        soft_circle(ctx, bx + math.sin(t + i) * 25, edge - p * (180 + 260 * dist), 70 + 110 * p,
                    (1, 1, 1), (0.25 + 0.6 * dist) * (1 - p))
    # animated wave bands rolling toward the edge
    for k in range(14):
        u = 1 - ((k / 14) + t * speed * 0.8) % 1
        y = edge + (H - edge) * u * u
        amp = 4 + 16 * u
        ctx.set_source_rgba(1, 1, 1, 0.05 + 0.12 * u)
        ctx.set_line_width(3 + 10 * u)
        ctx.new_path()
        for x in range(-400, W + 440, 30):
            yy = y + amp * math.sin(x / (60 + 90 * u) + t * 3 + k)
            if x == -400:
                ctx.move_to(x, yy)
            else:
                ctx.line_to(x, yy)
        ctx.stroke()
    # foam streaks
    rnd = random.Random(3)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    for i in range(80):
        u0, xr = rnd.uniform(0, 1), rnd.uniform(-1.3, 1.3)
        u = 1 - ((1 - u0) + t * speed) % 1
        y = edge + (H - edge) * u * u
        x = W / 2 + xr * (330 + 700 * u)
        ln = 14 + 100 * u * u
        ctx.set_source_rgba(1, 1, 1, 0.25 + 0.45 * u)
        ctx.set_line_width(2 + 7 * u)
        ctx.new_path()
        ctx.move_to(x - ln / 2, y)
        ctx.line_to(x + ln / 2, y)
        ctx.stroke()
    # drifting debris: leaves and sticks overtaking the raft toward the edge
    rnd = random.Random(8)
    for i in range(10):
        u0, xr = rnd.uniform(0, 1), rnd.uniform(-1.1, 1.1)
        u = 1 - ((1 - u0) + t * speed * 1.3) % 1
        y = edge + (H - edge) * u * u
        x = W / 2 + xr * (300 + 650 * u)
        s = 0.4 + 1.4 * u
        ctx.save()
        ctx.translate(x, y)
        ctx.rotate(t * rnd.uniform(-1, 1) + i)
        if i % 3 == 0:
            ctx.set_source_rgb(*rgb("#7a5230"))
            rounded(ctx, -30 * s, -5 * s, 60 * s, 10 * s, 5 * s)
        else:
            ctx.set_source_rgb(*rgb("#e0a03a" if i % 2 else "#9bbf4a"))
            ctx.scale(s, s * 0.6)
            ctx.new_path()
            ctx.arc(0, 0, 14, 0, 2 * math.pi)
        ctx.fill()
        ctx.restore()
    # sparkles
    for i in range(30):
        r2 = random.Random(100 + i)
        x, y = r2.uniform(-200, W + 200), r2.uniform(edge + 40, H - 300)
        a = max(0, math.sin(t * r2.uniform(2, 5) + i)) ** 6
        if a > 0.05:
            ctx.set_source_rgba(1, 1, 1, a)
            ctx.new_path()
            ctx.move_to(x, y - 10)
            ctx.line_to(x + 3, y)
            ctx.line_to(x, y + 10)
            ctx.line_to(x - 3, y)
            ctx.close_path()
            ctx.fill()
    # banks rushing past on both sides
    for side in (-1, 1):
        def bx(y):
            k = (y - edge) / (H - edge)
            return W / 2 + side * (330 + 760 * k)
        ctx.set_source(vgrad(edge, H, "#5d9c58", "#2f5c30"))
        ctx.new_path()
        ctx.move_to(bx(edge), edge)
        ctx.line_to(W / 2 + side * 1500, edge)
        ctx.line_to(W / 2 + side * 1500, H + 200)
        ctx.line_to(bx(H + 200), H + 200)
        ctx.close_path()
        ctx.fill()
        rnd = random.Random(20 + side)
        items = []
        for i in range(12):
            u = (rnd.uniform(0, 1) + t * speed * 0.9) % 1
            y = edge + (H - edge) * u * u
            items.append((y, u, rnd.uniform(30, 220), rnd.random() < 0.3, i))
        for y, u, off, is_rock, i in sorted(items):
            x = bx(y) + side * off * (0.3 + u * 1.3)
            if is_rock:
                ctx.set_source_rgb(*rgb("#7c8088"))
                ctx.save()
                ctx.translate(bx(y) - side * 8, y)
                ctx.scale(1, 0.55)
                ctx.new_path()
                ctx.arc(0, 0, 16 + 90 * u * u, math.pi, 2 * math.pi)
                ctx.fill()
                ctx.restore()
                for j in range(3):
                    p = (t * 2 + j / 3) % 1
                    soft_circle(ctx, bx(y) - side * 8, y - p * 30 * u, 10 + 30 * u, (1, 1, 1), 0.5 * (1 - p))
            else:
                sway_pine(ctx, x, y, 60 + 640 * u * u, mixc(rgb("#2f6b45"), rgb("#9fc6b0"), 0.6 * (1 - u)),
                          t, i)
    ctx.restore()

    # the raft and your friends move with you: only head turns shift them
    talk = sc["_talk"]
    if sc.get("raft", True):
        ctx.save()
        ctx.translate(-cam["yaw"], 0)
        for i in range(14):
            p = (t * 1.4 + i / 14) % 1
            soft_circle(ctx, W / 2 - 470 + i * 72, 1480 - p * 18, 34, (1, 1, 1), 0.55 * (1 - p))
        raft_pov(ctx)
        draw_cast(ctx, sc, {"jade": (185, 2000, 1.68), "marco": (895, 1990, 1.72)}, t, talk)
        ctx.restore()
        your_hands(ctx, cam, t, scared=min(1, (sc.get("shake") or 0) * 1.2))
    else:
        # swimming: your eyes are just above the water line
        wl = 1210 + cam["bob"] * 1.6
        ctx.save()
        ctx.translate(-cam["yaw"], 0)
        bobj = math.sin(t * 2.6) * 10
        bobm = math.sin(t * 2.3 + 1.2) * 10
        draw_cast(ctx, sc, {"jade": (200, wl + 530 + bobj, 1.32), "marco": (880, wl + 545 + bobm, 1.36)}, t, talk)
        ctx.restore()
        swim_water(ctx, wl, t, cam, [(200 - cam["yaw"], wl + 4 + bobj * 0.3), (880 - cam["yaw"], wl + 4 + bobm * 0.3)])
        swim_arms(ctx, wl, t)
    lens_glare(ctx, cam, t)
    # spray hitting the lens near the edge
    if dist > 0.4:
        rnd = random.Random(int(t * 10))
        for i in range(int(40 * dist)):
            soft_circle(ctx, rnd.uniform(0, W), rnd.uniform(0, H), rnd.uniform(8, 30), (1, 1, 1), 0.4 * dist)


def pov_foreground(ctx, sc, t, cols):
    """The surface you're holding on to, close to the lens, plus your hands."""
    ctx.set_source(vgrad(1580, H, cols[0], cols[1]))
    ctx.new_path()
    ctx.move_to(-100, 1700)
    ctx.curve_to(250, 1600, 830, 1600, W + 100, 1700)
    ctx.line_to(W + 100, H + 100)
    ctx.line_to(-100, H + 100)
    ctx.close_path()
    ctx.fill()
    your_hands(ctx, sc.get("_cam", {"yaw": 0, "bob": 0}), t, grip_y=1665,
               scared=min(1, (sc.get("shake") or 0) * 1.2))


def swim_water(ctx, wl, t, cam, necks):
    """Water seen from just above the surface: bodies show faintly through it."""
    def surface(dy=0, amp=1.0):
        ctx.new_path()
        ctx.move_to(-60, wl + dy)
        for x in range(-60, W + 100, 30):
            ctx.line_to(x, wl + dy + amp * (14 * math.sin(x / 85 + t * 4.5) + 7 * math.sin(x / 31 - t * 6.5)))
    surface()
    ctx.line_to(W + 60, H + 60)
    ctx.line_to(-60, H + 60)
    ctx.close_path()
    g = cairo.LinearGradient(0, wl, 0, H)
    g.add_color_stop_rgba(0, 0.16, 0.55, 0.78, 0.62)
    g.add_color_stop_rgba(0.35, 0.08, 0.38, 0.62, 0.84)
    g.add_color_stop_rgba(1, 0.03, 0.18, 0.38, 0.96)
    ctx.set_source(g)
    ctx.fill()
    # caustic light ribbons under the surface
    ctx.save()
    ctx.set_line_width(5)
    for k in range(9):
        y0 = wl + 60 + k * 70
        ctx.set_source_rgba(0.7, 0.95, 1, 0.10 - k * 0.008)
        ctx.new_path()
        for x in range(-40, W + 80, 40):
            y = y0 + 16 * math.sin(x / 70 + t * 2.2 + k * 1.7) + 8 * math.sin(x / 23 - t * 3 + k)
            if x == -40:
                ctx.move_to(x, y)
            else:
                ctx.line_to(x, y)
        ctx.stroke()
    ctx.restore()
    # bubbles drifting up from your friends
    for j, (nx, ny) in enumerate(necks):
        for i in range(7):
            p = (t * 0.7 + i / 7 + j * 0.3) % 1
            bx = nx + math.sin(t * 3 + i * 2 + j) * 40 + (i - 3) * 14
            by = ny + 380 - p * 360
            ctx.set_source_rgba(1, 1, 1, 0.55 * (1 - p))
            ctx.set_line_width(3)
            ctx.new_path()
            ctx.arc(bx, by, 6 + 6 * (1 - p), 0, 2 * math.pi)
            ctx.stroke()
    # bright surface line, ripples around each friend
    ctx.set_source_rgba(1, 1, 1, 0.85)
    ctx.set_line_width(5)
    surface()
    ctx.stroke()
    ctx.set_source_rgba(1, 1, 1, 0.35)
    ctx.set_line_width(3)
    surface(dy=26, amp=0.6)
    ctx.stroke()
    for (nx, ny) in necks:
        for i in range(3):
            p = (t * 0.8 + i / 3) % 1
            ctx.set_source_rgba(1, 1, 1, 0.7 * (1 - p))
            ctx.set_line_width(4)
            ctx.save()
            ctx.translate(nx, ny)
            ctx.scale(1, 0.22)
            ctx.new_path()
            ctx.arc(0, 0, 90 + 180 * p, 0, 2 * math.pi)
            ctx.restore()
            ctx.stroke()
    # foam flecks on the surface
    rnd = random.Random(31)
    for i in range(26):
        x = (rnd.uniform(0, W) + t * rnd.uniform(-30, 30)) % (W + 100) - 50
        y = wl + rnd.uniform(-8, 40)
        a = 0.3 + 0.4 * abs(math.sin(t * 2 + i))
        soft_circle(ctx, x, y, rnd.uniform(8, 20), (1, 1, 1), a)


def swim_arms(ctx, wl, t, skin="#d9a37a", sleeve="#34405c"):
    """Your own arms doing a breaststroke in front of the camera."""
    for side in (-1, 1):
        ph = (t * 0.9 + (0.5 if side > 0 else 0)) % 1
        reach = math.sin(ph * math.pi)  # 0 = pulled back, 1 = fully reached
        sx, sy = W / 2 + side * 560, H + 160
        hx = W / 2 + side * (120 + 300 * (1 - reach))
        hy = wl + 140 - 170 * reach
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_source_rgb(0.13, 0.1, 0.1)
        ctx.set_line_width(150)
        ctx.new_path()
        ctx.move_to(sx, sy)
        ctx.line_to(hx, hy + 70)
        ctx.stroke()
        ctx.set_source_rgb(*rgb(sleeve))
        ctx.set_line_width(138)
        ctx.new_path()
        ctx.move_to(sx, sy)
        ctx.line_to(hx, hy + 70)
        ctx.stroke()
        ctx.save()
        ctx.translate(hx, hy)
        ctx.rotate(side * (0.5 - 0.4 * reach))
        ctx.set_source_rgb(0.13, 0.1, 0.1)
        rounded(ctx, -66, -52, 132, 118, 52)
        ctx.fill()
        ctx.set_source_rgb(*rgb(skin))
        rounded(ctx, -62, -48, 124, 110, 48)
        ctx.fill()
        ctx.restore()
        # splash where the hand breaks the surface
        if hy < wl + 30:
            for i in range(5):
                p = (t * 3 + i / 5) % 1
                soft_circle(ctx, hx + (i - 2) * 30, wl - p * 70, 18 + 10 * p, (1, 1, 1), 0.8 * (1 - p))
    # the part of your arms under the surface takes the water's tint
    ctx.save()
    ctx.rectangle(0, wl + 30, W, H)
    ctx.clip()
    ctx.set_source_rgba(0.08, 0.38, 0.62, 0.38)
    ctx.paint()
    ctx.restore()


def set_rock(ctx, sc, t):
    horizon, edge = 760, 1120
    ctx.save()
    ctx.translate(-W * 0.5, 0)
    ctx.scale(2.0, 1)
    sky(ctx, horizon, t * 2.2, top="#6aa9d6", bottom="#e3f2fb", sun=(560, 300))
    ctx.restore()
    birds(ctx, t, horizon, 0.9, seed=7)
    mountains(ctx, horizon, [("#a3c4d3", 80, 150, 1.1, 160), ("#78ab95", 60, 110, 2.3, 80)])
    for k, x in enumerate(range(-400, W + 400, 34)):
        sway_pine(ctx, x, horizon + 8, 60 + 40 * abs(math.sin(k * 1.3)), rgb("#4f8a66"), t, k)
    ctx.set_source(vgrad(horizon, edge, "#4f7f73", "#6f9c90"))
    ctx.rectangle(-400, horizon + 6, W + 800, edge - horizon)
    ctx.fill()
    for k, x in enumerate(range(-400, W + 400, 26)):
        sway_pine(ctx, x, edge - 4, 40 + 14 * abs(math.sin(k)), rgb("#3e6b5f"), t, k)
    if sc.get("rope"):
        ctx.set_source_rgb(*rgb("#5a3a1e"))
        ctx.set_line_width(30)
        ctx.new_path()
        ctx.move_to(-20, 140)
        ctx.line_to(470, 230)
        ctx.stroke()
        ctx.move_to(W + 20, 140)
        ctx.line_to(760, 270)
        ctx.stroke()
        sway = math.sin(t * 1.8) * 30
        ctx.set_source_rgb(*rgb("#d1ab72"))
        ctx.set_line_width(14)
        ctx.move_to(460, 230)
        ctx.curve_to(470 + sway, 600, 430 + sway * 1.5, 900, 420 + sway * 2, 1250)
        ctx.stroke()
    ctx.set_source(vgrad(edge, H, "#5fb8e6", "#1561a5"))
    ctx.rectangle(-400, edge, W + 800, H - edge + 200)
    ctx.fill()
    ctx.set_source_rgba(1, 1, 1, 0.95)
    ctx.new_path()
    ctx.move_to(-400, edge + 8)
    for x in range(-400, W + 440, 40):
        ctx.line_to(x, edge + 3 * math.sin(x / 50 + t * 7))
    ctx.line_to(W + 400, edge + 16)
    ctx.line_to(-400, edge + 16)
    ctx.close_path()
    ctx.fill()
    # rainbow in the spray
    ctx.set_line_width(14)
    for k, col in enumerate([(1, .3, .3), (1, .65, .2), (1, .95, .3), (.4, .9, .4), (.3, .6, 1), (.6, .4, 1)]):
        ctx.set_source_rgba(*col, 0.22)
        ctx.new_path()
        ctx.arc(W / 2 + 200, edge + 90, 380 - k * 14, math.pi * 1.12, math.pi * 1.62)
        ctx.stroke()
    # wave bands rushing to the drop
    for k in range(12):
        u = 1 - ((k / 12) + t * 0.5) % 1
        y = edge + (H - edge) * u * u
        ctx.set_source_rgba(1, 1, 1, 0.06 + 0.14 * u)
        ctx.set_line_width(3 + 10 * u)
        ctx.new_path()
        for x in range(-400, W + 440, 30):
            yy = y + (4 + 16 * u) * math.sin(x / (60 + 90 * u) + t * 4 + k)
            if x == -400:
                ctx.move_to(x, yy)
            else:
                ctx.line_to(x, yy)
        ctx.stroke()
    rnd = random.Random(11)
    for i in range(16):
        bx, ph = rnd.uniform(60, W - 60), rnd.uniform(0, 1)
        p = (t * 0.3 + ph) % 1
        soft_circle(ctx, bx, edge - p * 360, 80 + 100 * p, (1, 1, 1), 0.8 * (1 - p))
    rnd = random.Random(3)
    for i in range(50):
        u0, xr = rnd.uniform(0, 1), rnd.uniform(0, W)
        u = 1 - ((1 - u0) + t * 0.45) % 1
        y = edge + (H - edge) * u * u
        ctx.set_source_rgba(1, 1, 1, 0.3 + 0.5 * u)
        ctx.set_line_width(2 + 6 * u)
        ctx.new_path()
        ctx.move_to(xr - 50 * u, y)
        ctx.line_to(xr + 50 * u, y)
        ctx.stroke()
    g = cairo.LinearGradient(160, 0, 920, 0)
    g.add_color_stop_rgb(0, *rgb("#5d636e"))
    g.add_color_stop_rgb(0.4, *rgb("#8e95a1"))
    g.add_color_stop_rgb(1, *rgb("#4b505a"))
    ctx.set_source(g)
    ctx.new_path()
    ctx.move_to(150, 1820)
    ctx.curve_to(130, 1520, 330, 1400, 540, 1410)
    ctx.curve_to(760, 1400, 950, 1520, 930, 1820)
    ctx.close_path()
    ctx.fill()
    # cracks, moss and a wet sheen on the rock
    ctx.set_source_rgba(0.2, 0.22, 0.26, 0.6)
    ctx.set_line_width(5)
    for (x0, y0, x1, y1) in ((330, 1470, 390, 1600), (390, 1600, 360, 1700), (700, 1460, 660, 1580), (660, 1580, 720, 1690)):
        ctx.new_path()
        ctx.move_to(x0, y0)
        ctx.line_to(x1, y1)
        ctx.stroke()
    for (mx, my, mr) in ((260, 1540, 50), (820, 1520, 40), (560, 1420, 36)):
        ctx.set_source_rgba(0.35, 0.55, 0.3, 0.75)
        ctx.save()
        ctx.translate(mx, my)
        ctx.scale(1.6, 0.6)
        ctx.new_path()
        ctx.arc(0, 0, mr, 0, 2 * math.pi)
        ctx.restore()
        ctx.fill()
    soft_circle(ctx, 470, 1450, 120, (1, 1, 1), 0.22)
    # water slamming into the rock
    for i in range(16):
        p = (t * 1.6 + i / 16) % 1
        x = 160 + i * 52
        soft_circle(ctx, x + math.sin(i) * 20, 1790 - math.sin(p * math.pi) * 160, 24 + p * 26, (1, 1, 1), 0.85 * (1 - p))
    draw_cast(ctx, sc, {"jade": (150, 1760, 1.45), "marco": (930, 1750, 1.5)}, t, sc["_talk"])
    pov_foreground(ctx, sc, t, ("#6d737e", "#454a53"))
    rnd = random.Random(int(t * 10))
    for i in range(22):
        soft_circle(ctx, rnd.uniform(0, W), rnd.uniform(0, H), rnd.uniform(8, 26), (1, 1, 1), 0.3)


def set_cave(ctx, sc, t):
    ctx.set_source(vgrad(0, H, "#1c2633", "#0a0d13"))
    ctx.paint()
    if sc.get("glow"):
        pulse = 0.75 + 0.25 * math.sin(t * 3)
        soft_circle(ctx, W / 2, 780, 620, (0.35, 1, 0.6), 0.7 * pulse)
        ctx.set_source_rgb(0.02, 0.04, 0.04)
        ctx.new_path()
        ctx.arc(W / 2, 840, 150, math.pi, 2 * math.pi)
        ctx.line_to(W / 2 + 150, 980)
        ctx.line_to(W / 2 - 150, 980)
        ctx.close_path()
        ctx.fill()
        for i in range(20):
            r2 = random.Random(i)
            soft_circle(ctx, r2.uniform(300, 780), r2.uniform(600, 1000) - (t * 20 % 80), 8,
                        (0.6, 1, 0.7), 0.8 * abs(math.sin(t * 2 + i)))
    rnd = random.Random(5)
    for side in (0, 1):
        x0 = 0 if side == 0 else W - 250
        g = cairo.LinearGradient(x0, 0, x0 + 250, 0)
        a0, a1 = (0.5, 0.2) if side == 0 else (0.2, 0.5)
        g.add_color_stop_rgba(0, 0.75, 0.88, 1, a0)
        g.add_color_stop_rgba(1, 0.75, 0.88, 1, a1)
        ctx.set_source(g)
        ctx.rectangle(x0, 0, 250, H)
        ctx.fill()
        ctx.set_line_width(5)
        for i in range(34):
            x = x0 + rnd.uniform(5, 245)
            y = (rnd.uniform(0, H) + t * 1500) % (H + 200) - 200
            ctx.set_source_rgba(1, 1, 1, 0.55)
            ctx.new_path()
            ctx.move_to(x, y)
            ctx.line_to(x, y + 180)
            ctx.stroke()
    ctx.set_source(vgrad(1480, H, "#4a403a", "#211c19"))
    ctx.new_path()
    ctx.move_to(0, 1520)
    ctx.curve_to(300, 1460, 780, 1470, W, 1530)
    ctx.line_to(W, H)
    ctx.line_to(0, H)
    ctx.close_path()
    ctx.fill()
    draw_cast(ctx, sc, {"jade": (150, 1860, 1.5), "marco": (930, 1850, 1.55)}, t, sc["_talk"])
    pov_foreground(ctx, sc, t, ("#4a403a", "#1e1a17"))


def set_bank(ctx, sc, t):
    sky(ctx, 1150, t, top="#ff9a5a", bottom="#ffe3a8", sun=(760, 520))
    mountains(ctx, 1000, [("#c98e78", 70, 140, 0.8, 120), ("#8d7f86", 50, 100, 2.0, 60)])
    ctx.set_source_rgb(*rgb("#4f8a5a"))
    ctx.rectangle(0, 990, W, 360)
    ctx.fill()
    ctx.set_source_rgb(*rgb("#4aa3d8"))
    ctx.rectangle(150, 1010, 260, 70)
    ctx.fill()
    g = cairo.LinearGradient(200, 0, 360, 0)
    g.add_color_stop_rgb(0, 0.7, 0.86, 0.97)
    g.add_color_stop_rgb(0.5, 0.95, 0.98, 1)
    g.add_color_stop_rgb(1, 0.66, 0.82, 0.95)
    ctx.set_source(g)
    ctx.rectangle(200, 1075, 160, 190)
    ctx.fill()
    ctx.set_line_width(4)
    for i in range(14):
        r2 = random.Random(i)
        x = r2.uniform(205, 355)
        y = 1075 + (r2.uniform(0, 190) + t * 260) % 190
        ctx.set_source_rgba(1, 1, 1, 0.8)
        ctx.new_path()
        ctx.move_to(x, y)
        ctx.line_to(x, min(1265, y + 40))
        ctx.stroke()
    for i in range(6):
        p = (t * 0.3 + i / 6) % 1
        soft_circle(ctx, 280 + math.sin(i) * 60, 1250 - p * 120, 70, (1, 1, 1), 0.6 * (1 - p))
    treeline(ctx, 1000, rgb("#3c6e4a"), 70, 9)
    ctx.set_source(vgrad(1300, H, "#7fcf6e", "#4f9a48"))
    ctx.new_path()
    ctx.move_to(0, 1320)
    ctx.curve_to(300, 1270, 700, 1280, W, 1310)
    ctx.line_to(W, H)
    ctx.line_to(0, H)
    ctx.close_path()
    ctx.fill()
    draw_cast(ctx, sc, {"jade": (150, 1980, 1.6), "marco": (930, 1970, 1.65)}, t, sc["_talk"])


# ---------- Take the Deal? night sets ----------
# All first-person: you sit (or stand) facing the Dealer, your friend close on your right.
# Near layers get extra parallax from the head turn so the room feels deep.

def _near(ctx, sc, k):
    ctx.translate(-sc.get("_cam", {"yaw": 0})["yaw"] * k, 0)


def _lap_hands(ctx, sc, t, y=1720, jeans="#2c3550", skin="#c98d63", sleeve="#3a3a48"):
    """Your knees and hands resting on them (seated POV)."""
    for side in (-1, 1):
        cx = W / 2 + side * 250
        ctx.set_source(vgrad(y - 60, H, mixc(rgb(jeans), (1, 1, 1), 0.08), rgb(jeans)))
        ctx.new_path()
        ctx.save()
        ctx.translate(cx, y + 220)
        ctx.scale(260, 260)
        ctx.arc(0, 0, 1, math.pi, 2 * math.pi)
        ctx.restore()
        ctx.line_to(cx + 260, H + 10)
        ctx.line_to(cx - 260, H + 10)
        ctx.close_path()
        ctx.fill()
    your_hands(ctx, sc.get("_cam", {"yaw": 0}), t, grip_y=y + 40, color_skin=skin, sleeve=sleeve,
               scared=min(1, (sc.get("shake") or 0) * 1.2))


def _flicker(sc, t):
    if not sc.get("flicker"):
        return 0.0
    r = random.Random(int(t * 12))
    return 0.55 if r.random() < 0.18 else 0.0


def neon_text(ctx, text, x, y, size, color, t, ph=0.0, font_face="Anton"):
    on = 0.75 + 0.25 * math.sin(t * 9 + ph) * (1 if math.sin(t * 1.7 + ph) > 0.85 else 0.1)
    ctx.select_font_face(font_face, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    e = ctx.text_extents(text)
    for wdt, a in ((26, 0.10), (14, 0.22), (6, 0.5)):
        ctx.new_path()
        ctx.move_to(x - e[4] / 2, y)
        ctx.text_path(text)
        ctx.set_source_rgba(*color, a * on)
        ctx.set_line_width(wdt)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.stroke()
    ctx.new_path()
    ctx.move_to(x - e[4] / 2, y)
    ctx.text_path(text)
    ctx.set_source_rgba(*mixc(color, (1, 1, 1), 0.6), on)
    ctx.fill()


def city_skyline(ctx, base, t, seed, col, win_col, scale=1.0, drift=0.0):
    r = random.Random(seed)
    x = -200 + drift
    while x < W + 200:
        w = r.uniform(90, 190) * scale
        h = r.uniform(180, 620) * scale
        ctx.set_source_rgb(*col)
        ctx.rectangle(x, base - h, w, h + 400)
        ctx.fill()
        if r.random() < 0.3:
            ctx.rectangle(x + w * 0.4, base - h - 60 * scale, 6, 60 * scale)
            ctx.fill()
            blink = 0.5 + 0.5 * math.sin(t * 3 + x)
            soft_circle(ctx, x + w * 0.4 + 3, base - h - 60 * scale, 16, (1, 0.25, 0.3), 0.8 * blink)
        for wy in range(int(base - h + 20 * scale), int(base - 10), int(34 * scale)):
            for wx in range(int(x + 12 * scale), int(x + w - 14 * scale), int(28 * scale)):
                if r.random() < 0.34:
                    ctx.set_source_rgba(*win_col, r.uniform(0.45, 0.95))
                    ctx.rectangle(wx, wy, 12 * scale, 16 * scale)
                    ctx.fill()
        x += w + r.uniform(4, 24) * scale


def set_subway(ctx, sc, t):
    sway = math.sin(t * 1.9) * 6 + math.sin(t * 7.3) * 1.5
    ctx.translate(sway, 0)
    dim = _flicker(sc, t)
    # ceiling + light strip
    ctx.set_source(vgrad(0, 470, "#2a2d38", "#3c4150"))
    ctx.rectangle(-300, -100, W + 600, 580)
    ctx.fill()
    for k in range(3):
        y = 120 + k * 120
        ww = 360 + k * 220
        ctx.set_source_rgba(0.95, 0.98, 1, 0.85 - k * 0.15)
        rounded(ctx, W / 2 - ww / 2, y, ww, 26 + k * 8, 12)
        ctx.fill()
        soft_circle(ctx, W / 2, y + 12, ww * 0.6, (0.8, 0.9, 1), 0.12)
    # ad panels
    ads = [("#e8475f", "#ffd34d"), ("#3a7bd5", "#9fe3ff"), ("#7d4fd8", "#ff8fd1"), ("#1fa37a", "#e9ff7a")]
    for k in range(5):
        x = -160 + k * 300
        c0, c1 = ads[k % 4]
        ctx.set_source_rgb(*rgb(c0))
        rounded(ctx, x, 440, 270, 120, 10)
        ctx.fill()
        ctx.set_source_rgba(*rgb(c1), 0.9)
        ctx.new_path()
        ctx.arc(x + 70, 500, 34, 0, 2 * math.pi)
        ctx.fill()
        for j in range(3):
            rounded(ctx, x + 125, 470 + j * 26, 120 - j * 30, 12, 6)
            ctx.fill()
    # wall
    ctx.set_source(vgrad(560, 1250, "#c9ccd4", "#9da2ad"))
    ctx.rectangle(-300, 560, W + 600, 700)
    ctx.fill()
    # windows: dark tunnel with lights rushing past
    for k in range(3):
        x = -120 + k * 440
        rounded(ctx, x, 600, 380, 330, 28)
        ctx.set_source_rgb(0.03, 0.03, 0.06)
        ctx.fill_preserve()
        ctx.save()
        ctx.clip()
        for j in range(4):
            lx = ((x + 520) - ((t * 1900 + j * 470 + k * 210) % 1400))
            ly = 660 + j * 70 + (k * 13) % 40
            g = cairo.LinearGradient(lx, 0, lx + 260, 0)
            g.add_color_stop_rgba(0, 1, 0.85, 0.55, 0)
            g.add_color_stop_rgba(1, 1, 0.85, 0.55, 0.85)
            ctx.set_source(g)
            ctx.rectangle(lx, ly, 260, 8)
            ctx.fill()
        # your reflection: a faint silhouette
        ctx.set_source_rgba(0.6, 0.7, 0.9, 0.06)
        ctx.new_path()
        ctx.arc(x + 190, 820, 70, 0, 2 * math.pi)
        ctx.fill()
        ctx.restore()
        ctx.set_source_rgb(0.55, 0.57, 0.63)
        ctx.set_line_width(10)
        rounded(ctx, x, 600, 380, 330, 28)
        ctx.stroke()
    # opposite bench
    ctx.set_source(vgrad(1060, 1330, "#e0662f", "#b8471a"))
    rounded(ctx, -200, 1060, W + 400, 270, 30)
    ctx.fill()
    for k in range(9):
        ctx.set_source_rgba(0, 0, 0, 0.18)
        ctx.rectangle(-140 + k * 170, 1070, 5, 250)
        ctx.fill()
    ctx.set_source(vgrad(1310, 1410, "#c4531f", "#8a3210"))
    rounded(ctx, -200, 1310, W + 400, 90, 20)
    ctx.fill()
    # floor
    ctx.set_source(vgrad(1400, H, "#5a5e68", "#2d3038"))
    ctx.rectangle(-300, 1400, W + 600, 700)
    ctx.fill()
    rr = random.Random(5)
    ctx.set_source_rgba(1, 1, 1, 0.07)
    for _ in range(160):
        ctx.rectangle(rr.uniform(-200, W + 200), rr.uniform(1420, H), 4, 3)
        ctx.fill()
    if "dealer" in sc.get("cast", {}):
        draw_cast(ctx, sc, {"dealer": (470, 1530, 1.45)}, t, sc.get("_talk", {}))
    # poles (near)
    ctx.save()
    _near(ctx, sc, 0.18)
    for px in (90, 990):
        g = cairo.LinearGradient(px - 18, 0, px + 18, 0)
        g.add_color_stop_rgb(0, 0.55, 0.57, 0.62)
        g.add_color_stop_rgb(0.4, 0.97, 0.98, 1)
        g.add_color_stop_rgb(1, 0.45, 0.47, 0.52)
        ctx.set_source(g)
        ctx.rectangle(px - 18, -100, 36, H + 200)
        ctx.fill()
    ctx.restore()
    ctx.save()
    _near(ctx, sc, 0.28)
    if "nia" in sc.get("cast", {}):
        draw_cast(ctx, sc, {"nia": (930, 2010, 1.9)}, t, sc.get("_talk", {}))
    _lap_hands(ctx, sc, t)
    ctx.restore()
    if dim:
        ctx.set_source_rgba(0, 0, 0.02, dim)
        ctx.paint()


def set_diner(ctx, sc, t):
    # window wall
    ctx.set_source(vgrad(-100, 980, "#0b0f24", "#1b1436"))
    ctx.rectangle(-300, -100, W + 600, 1100)
    ctx.fill()
    city_skyline(ctx, 930, t, 11, (0.09, 0.08, 0.2), (1, 0.82, 0.5), 0.9)
    ctx.set_source_rgba(0.05, 0.04, 0.12, 0.55)
    ctx.rectangle(-300, 700, W + 600, 300)
    ctx.fill()
    # street reflections
    for k in range(6):
        x = (k * 230 - t * 80) % (W + 400) - 200
        ctx.set_source_rgba(1, 0.3, 0.6, 0.12)
        ctx.rectangle(x, 880, 40, 110)
        ctx.fill()
    neon_text(ctx, "OPEN 24 HRS", 850, 960, 64, (1, 0.25, 0.65), t)
    # rain on the glass
    rr = random.Random(int(t * 24))
    ctx.set_source_rgba(0.8, 0.85, 1, 0.22)
    ctx.set_line_width(2.5)
    for _ in range(70):
        x, y = rr.uniform(-200, W + 200), rr.uniform(-100, 1000)
        ctx.move_to(x, y)
        ctx.line_to(x - 8, y + 40)
    ctx.stroke()
    # window frame
    ctx.set_source_rgb(0.75, 0.77, 0.82)
    for x in (-120, 540, 1200):
        ctx.rectangle(x - 10, -100, 20, 1100)
        ctx.fill()
    ctx.rectangle(-300, 990, W + 600, 22)
    ctx.fill()
    # pendant lamp
    ctx.set_source_rgb(0.1, 0.1, 0.12)
    ctx.rectangle(W / 2 - 3, -100, 6, 260)
    ctx.fill()
    soft_circle(ctx, W / 2, 230, 420, (1, 0.85, 0.55), 0.22)
    ctx.set_source(vgrad(160, 240, "#e8b04a", "#a8701a"))
    ctx.new_path()
    ctx.move_to(W / 2 - 90, 240)
    ctx.line_to(W / 2 - 40, 160)
    ctx.line_to(W / 2 + 40, 160)
    ctx.line_to(W / 2 + 90, 240)
    ctx.close_path()
    ctx.fill()
    # booth back behind the Dealer
    ctx.set_source(vgrad(1010, 1460, "#b8262f", "#7c141c"))
    rounded(ctx, -200, 1010, W + 400, 470, 40)
    ctx.fill()
    for k in range(8):
        ctx.set_source_rgba(0, 0, 0, 0.22)
        rounded(ctx, -120 + k * 180, 1040, 8, 400, 4)
        ctx.fill()
    if "dealer" in sc.get("cast", {}):
        draw_cast(ctx, sc, {"dealer": (470, 1700, 1.38)}, t, sc.get("_talk", {}))
    # table (near)
    ctx.save()
    _near(ctx, sc, 0.12)
    ctx.set_source(vgrad(1430, 1760, "#7fd1c8", "#4aa39a"))
    ctx.new_path()
    ctx.move_to(-200, 1450)
    ctx.line_to(W + 200, 1450)
    ctx.line_to(W + 300, 1780)
    ctx.line_to(-300, 1780)
    ctx.close_path()
    ctx.fill()
    ctx.set_source(vgrad(1440, 1462, "#f2f4f8", "#9aa0aa"))
    ctx.rectangle(-200, 1438, W + 400, 22)
    ctx.fill()
    ctx.set_source(vgrad(1760, H, "#c8ccd4", "#6c7078"))
    ctx.rectangle(-300, 1770, W + 600, 300)
    ctx.fill()
    item = sc.get("table_item")
    if item == "contract":
        P.contract(ctx, W / 2 - 20, 1660, -0.08)
    elif item in ("briefcase", "briefcase_open"):
        P.briefcase(ctx, W / 2 - 40, 1560, item == "briefcase_open", t, 0.95)
    # mugs + napkins
    for mx, my in ((190, 1560), (850, 1590)):
        ctx.set_source_rgb(0.95, 0.95, 0.93)
        rounded(ctx, mx - 44, my - 60, 88, 90, 14)
        ctx.fill()
        ctx.set_source_rgb(0.25, 0.14, 0.08)
        ctx.save()
        ctx.translate(mx, my - 58)
        ctx.scale(40, 10)
        ctx.new_path()
        ctx.arc(0, 0, 1, 0, 2 * math.pi)
        ctx.restore()
        ctx.fill()
        ph = (t * 0.5 + mx) % 1
        ctx.set_source_rgba(1, 1, 1, 0.25 * (1 - ph))
        ctx.set_line_width(5)
        ctx.new_path()
        ctx.move_to(mx, my - 70 - ph * 60)
        ctx.curve_to(mx + 14, my - 90 - ph * 60, mx - 14, my - 110 - ph * 60, mx, my - 130 - ph * 60)
        ctx.stroke()
    ctx.restore()
    ctx.save()
    _near(ctx, sc, 0.28)
    if "nia" in sc.get("cast", {}):
        draw_cast(ctx, sc, {"nia": (940, 2040, 1.85)}, t, sc.get("_talk", {}))
    your_hands(ctx, sc.get("_cam", {"yaw": 0}), t, grip_y=1800, color_skin="#c98d63", sleeve="#3a3a48",
               scared=min(1, (sc.get("shake") or 0) * 1.2))
    ctx.restore()


def set_apartment(ctx, sc, t):
    ctx.set_source(vgrad(-100, 1500, "#1a1f3d", "#11142a"))
    ctx.rectangle(-300, -100, W + 600, 1700)
    ctx.fill()
    # window with the city
    ctx.save()
    rounded(ctx, 60, 330, 520, 640, 18)
    ctx.clip()
    ctx.set_source(vgrad(330, 970, "#0d1030", "#3a2252"))
    ctx.paint()
    soft_circle(ctx, 420, 440, 120, (1, 0.95, 0.8), 0.25)
    ctx.set_source_rgb(0.98, 0.95, 0.85)
    ctx.new_path()
    ctx.arc(420, 440, 46, 0, 2 * math.pi)
    ctx.fill()
    city_skyline(ctx, 990, t, 21, (0.08, 0.07, 0.18), (1, 0.8, 0.45), 0.75)
    ctx.restore()
    ctx.set_source_rgb(0.32, 0.3, 0.38)
    ctx.set_line_width(16)
    rounded(ctx, 60, 330, 520, 640, 18)
    ctx.stroke()
    ctx.rectangle(312, 330, 16, 640)
    ctx.fill()
    # door on the right
    open_ = sc.get("door_open")
    ctx.set_source_rgb(0.08, 0.08, 0.12)
    ctx.rectangle(700, 380, 330, 1060)
    ctx.fill()
    if open_:
        ctx.set_source(vgrad(380, 1440, "#ffe2a8", "#c99a52"))
        ctx.rectangle(712, 392, 306, 1048)
        ctx.fill()
        soft_circle(ctx, 865, 900, 520, (1, 0.85, 0.55), 0.25)
        ctx.set_source_rgb(0.36, 0.25, 0.2)
        ctx.new_path()
        ctx.move_to(712, 392)
        ctx.line_to(640, 430)
        ctx.line_to(640, 1400)
        ctx.line_to(712, 1440)
        ctx.close_path()
        ctx.fill()
    else:
        ctx.set_source(vgrad(380, 1440, "#4a3328", "#2e1f18"))
        ctx.rectangle(712, 392, 306, 1048)
        ctx.fill()
        ctx.set_source_rgb(0.85, 0.7, 0.3)
        ctx.new_path()
        ctx.arc(745, 930, 14, 0, 2 * math.pi)
        ctx.fill()
    # lamp glow and floor
    soft_circle(ctx, 120, 1150, 380, (1, 0.75, 0.4), 0.28)
    ctx.set_source(vgrad(1440, H, "#3a2c2a", "#1c1414"))
    ctx.rectangle(-300, 1440, W + 600, 700)
    ctx.fill()
    if "nia" in sc.get("cast", {}):
        draw_cast(ctx, sc, {"nia": (850, 1960, 1.6)}, t, sc.get("_talk", {}))
    # bed / table edge with the briefcase
    ctx.save()
    _near(ctx, sc, 0.15)
    ctx.set_source(vgrad(1560, H, "#5b6aa8", "#323d70"))
    rounded(ctx, -200, 1560, 820, 600, 40)
    ctx.fill()
    if sc.get("table_item") in ("briefcase", "briefcase_open"):
        P.briefcase(ctx, 300, 1640, sc["table_item"] == "briefcase_open", t, 1.05)
    ctx.restore()
    if sc.get("phone_call"):
        _phone_call(ctx, sc, t)


def _phone_call(ctx, sc, t):
    """Your hand holding a ringing phone, close to the lens."""
    name = sc["phone_call"]
    ring = math.sin(t * 30) * 6 if (t % 1.2) < 0.5 else 0
    ctx.save()
    _near(ctx, sc, 0.3)
    ctx.translate(760 + ring, 1520)
    ctx.rotate(-0.12)
    ctx.set_source_rgb(0.13, 0.1, 0.1)
    rounded(ctx, -180, -330, 360, 700, 50)
    ctx.fill()
    ctx.set_source(vgrad(-310, 350, "#2b3a6e", "#121833"))
    rounded(ctx, -166, -316, 332, 672, 40)
    ctx.fill()
    ctx.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, THEME_WEIGHT())
    ctx.set_font_size(30)
    ctx.set_source_rgba(1, 1, 1, 0.7)
    e = ctx.text_extents("incoming call")
    ctx.move_to(-e[4] / 2, -210)
    ctx.show_text("incoming call")
    ctx.set_font_size(76)
    ctx.set_source_rgb(1, 1, 1)
    e = ctx.text_extents(name)
    ctx.move_to(-e[4] / 2, -120)
    ctx.show_text(name)
    pulse = (t * 1.4) % 1
    for bx, col in ((-90, (0.9, 0.25, 0.3)), (90, (0.25, 0.8, 0.4))):
        soft_circle(ctx, bx, 220, 70 + 40 * pulse, col, 0.35 * (1 - pulse))
        ctx.set_source_rgb(*col)
        ctx.new_path()
        ctx.arc(bx, 220, 48, 0, 2 * math.pi)
        ctx.fill()
    # thumb + fingers
    ctx.set_source_rgb(*rgb("#c98d63"))
    rounded(ctx, 120, 60, 110, 230, 50)
    ctx.fill()
    rounded(ctx, -240, 40, 120, 300, 55)
    ctx.fill()
    ctx.restore()
    ctx.set_source_rgb(*rgb("#3a3a48"))
    ctx.new_path()
    ctx.move_to(560, H + 50)
    ctx.line_to(700, 1800)
    ctx.line_to(900, 1830)
    ctx.line_to(980, H + 50)
    ctx.close_path()
    ctx.fill()


def set_rooftop(ctx, sc, t):
    ctx.set_source(vgrad(-100, 1300, "#090b22", "#3b1e4f"))
    ctx.rectangle(-300, -100, W + 600, 1500)
    ctx.fill()
    rr = random.Random(3)
    for _ in range(90):
        x, y = rr.uniform(-200, W + 200), rr.uniform(-100, 700)
        a = 0.3 + 0.5 * abs(math.sin(t * rr.uniform(0.5, 2) + x))
        ctx.set_source_rgba(1, 1, 1, a)
        ctx.new_path()
        ctx.arc(x, y, rr.uniform(1.2, 3), 0, 2 * math.pi)
        ctx.fill()
    soft_circle(ctx, 820, 470, 260, (1, 0.9, 0.75), 0.18)
    ctx.set_source_rgb(0.98, 0.94, 0.84)
    ctx.new_path()
    ctx.arc(820, 470, 110, 0, 2 * math.pi)
    ctx.fill()
    ctx.save()
    ctx.translate(sc.get("_cam", {"yaw": 0})["yaw"] * 0.15, 0)
    city_skyline(ctx, 1260, t, 31, (0.13, 0.1, 0.25), (0.95, 0.7, 0.9), 0.6)
    ctx.restore()
    city_skyline(ctx, 1380, t, 41, (0.07, 0.06, 0.15), (1, 0.82, 0.45), 1.0)
    neon_text(ctx, "HOTEL", 170, 980, 90, (0.3, 0.9, 1), t, 1.3)
    # water tower
    ctx.set_source_rgb(0.12, 0.09, 0.12)
    rounded(ctx, 90, 1020, 220, 220, 20)
    ctx.fill()
    ctx.new_path()
    ctx.move_to(70, 1030)
    ctx.line_to(200, 950)
    ctx.line_to(330, 1030)
    ctx.close_path()
    ctx.fill()
    for lx in (110, 290):
        ctx.rectangle(lx, 1230, 12, 200)
        ctx.fill()
    # roof floor
    ctx.set_source(vgrad(1400, H, "#3a3646", "#17151e"))
    ctx.rectangle(-300, 1400, W + 600, 700)
    ctx.fill()
    if "dealer" in sc.get("cast", {}):
        draw_cast(ctx, sc, {"dealer": (440, 1760, 1.32)}, t, sc.get("_talk", {}))
    ctx.save()
    _near(ctx, sc, 0.28)
    if "nia" in sc.get("cast", {}):
        draw_cast(ctx, sc, {"nia": (950, 2160, 1.85)}, t, sc.get("_talk", {}))
    # parapet you're standing near
    ctx.set_source(vgrad(1760, H, "#6b6476", "#3a3542"))
    ctx.rectangle(-300, 1800, W + 600, 300)
    ctx.fill()
    ctx.set_source_rgb(0.78, 0.74, 0.82)
    ctx.rectangle(-300, 1790, W + 600, 22)
    ctx.fill()
    your_hands(ctx, sc.get("_cam", {"yaw": 0}), t, grip_y=1790, color_skin="#c98d63", sleeve="#3a3a48",
               scared=min(1, (sc.get("shake") or 0) * 1.2))
    ctx.restore()
    # wind streaks
    for k in range(6):
        x = (t * 700 + k * 260) % (W + 600) - 300
        y = 600 + (k * 211) % 900
        ctx.set_source_rgba(1, 1, 1, 0.06)
        ctx.set_line_width(3)
        ctx.new_path()
        ctx.move_to(x, y)
        ctx.line_to(x + 160, y - 10)
        ctx.stroke()


# ---------- A or B POV series 2: The Elevator ----------
# You stand facing the doors, Maya on your left, Dez on your right. Sets draw well past the
# frame (y -600..H+600) so the camera can look up at the ceiling or down at the floor.

def _cast(ctx, sc, spots, t, talk):
    present = set(sc.get("cast", {})) | {k for k, v in sc.get("_seat", {}).items() if v in sc.get("cast", {})}
    draw_cast(ctx, sc, {k: v for k, v in spots.items() if k in present}, t, talk)


def _floor_text(sc, lt_frac):
    if "floor_to" in sc:
        a, b = sc.get("floor_from", sc["floor_to"]), sc["floor_to"]
        if isinstance(a, int) and isinstance(b, int):
            v = round(a + (b - a) * min(1, lt_frac * 1.15))
            return "L" if v == 1 else (f"B{-v + 0}" if v <= 0 else str(v))
        return str(b)
    return str(sc.get("floor", ""))


def led_display(ctx, x, y, text, arrow, t, w=300, h=120):
    ctx.set_source_rgb(0.05, 0.05, 0.06)
    rounded(ctx, x - w / 2, y - h / 2, w, h, 16)
    ctx.fill()
    ctx.set_source_rgb(0.55, 0.56, 0.6)
    ctx.set_line_width(6)
    rounded(ctx, x - w / 2, y - h / 2, w, h, 16)
    ctx.stroke()
    red = (1, 0.2, 0.15)
    soft_circle(ctx, x, y, w * 0.55, red, 0.12)
    ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(84 if len(text) < 4 else 68)
    e = ctx.text_extents(text)
    ctx.set_source_rgb(*red)
    ctx.move_to(x + 30 - e[4] / 2 - e[0], y + e[3] / 2 - 4)
    ctx.show_text(text)
    if arrow and (t * 2) % 1 < 0.7:
        ax, ay = x - w / 2 + 50, y
        ctx.new_path()
        if arrow == "up":
            ctx.move_to(ax - 22, ay + 14)
            ctx.line_to(ax + 22, ay + 14)
            ctx.line_to(ax, ay - 20)
        else:
            ctx.move_to(ax - 22, ay - 14)
            ctx.line_to(ax + 22, ay - 14)
            ctx.line_to(ax, ay + 20)
        ctx.close_path()
        ctx.fill()


def _light_level(sc, t):
    mode = sc.get("lights", "on")
    if mode == "flicker":
        r = random.Random(int(t * 14))
        return "on" if r.random() > 0.3 else "emergency"
    return mode


def _behind(ctx, kind, x, y, w, h, t):
    """What you see through open elevator doors."""
    ctx.save()
    ctx.rectangle(x, y, w, h)
    ctx.clip()
    if kind == "dark_office":
        ctx.set_source_rgb(0.04, 0.05, 0.08)
        ctx.paint()
        for k in range(4):
            ctx.set_source_rgba(0.2, 0.22, 0.3, 0.6)
            ctx.rectangle(x + 30 + k * 140, y + h * 0.55, 110, 70)
            ctx.fill()
        bx = x + w * (0.5 + 0.35 * math.sin(t * 1.3))
        soft_circle(ctx, bx, y + h * 0.45, 120, (1, 0.95, 0.7), 0.35)
        ctx.set_source_rgba(0.2, 1, 0.4, 0.85)
        rounded(ctx, x + w * 0.5 - 60, y + 40, 120, 40, 6)
        ctx.fill()
    elif kind == "retro_office":
        ctx.set_source(vgrad(y, y + h, "#c9b98f", "#8f7f5a"))
        ctx.paint()
        for k in range(3):
            ctx.set_source_rgb(0.55, 0.5, 0.42)
            ctx.rectangle(x + 20 + k * 180, y + h * 0.5, 150, h * 0.5)
            ctx.fill()
            ctx.set_source_rgb(0.85, 0.82, 0.7)
            rounded(ctx, x + 50 + k * 180, y + h * 0.42, 90, 70, 8)
            ctx.fill()
            ctx.set_source_rgba(0.2, 0.9, 0.4, 0.8)
            ctx.rectangle(x + 62 + k * 180, y + h * 0.42 + 12, 66, 44)
            ctx.fill()
        soft_circle(ctx, x + w / 2, y + 60, 300, (1, 1, 0.85), 0.25 + 0.1 * math.sin(t * 20))
    elif kind == "basement":
        ctx.set_source(vgrad(y, y + h, "#4a4a48", "#262624"))
        ctx.paint()
        ctx.set_source_rgba(0, 0, 0, 0.25)
        for k in range(8):
            ctx.rectangle(x, y + k * 130, w, 4)
            ctx.fill()
        soft_circle(ctx, x + w / 2, y + 120, 200, (1, 0.85, 0.5), 0.4)
        ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(150)
        ctx.set_source_rgba(0.85, 0.15, 0.12, 0.85)
        ctx.set_font_size(120)
        ctx.move_to(x + w / 2 - 230, y + h * 0.5)
        ctx.show_text("13.5")
        ax, ay = x + w / 2 + 170, y + h * 0.5 - 44
        ctx.new_path()
        ctx.move_to(ax - 70, ay - 18)
        ctx.line_to(ax + 10, ay - 18)
        ctx.line_to(ax + 10, ay - 50)
        ctx.line_to(ax + 70, ay)
        ctx.line_to(ax + 10, ay + 50)
        ctx.line_to(ax + 10, ay + 18)
        ctx.line_to(ax - 70, ay + 18)
        ctx.close_path()
        ctx.fill()
    elif kind == "lobby":
        ctx.set_source(vgrad(y, y + h, "#e9e2d4", "#b7ab95"))
        ctx.paint()
        soft_circle(ctx, x + w / 2, y + 100, 400, (1, 0.95, 0.8), 0.4)
    else:  # shaft wall
        ctx.set_source(vgrad(y, y + h, "#2a2a2c", "#111113"))
        ctx.paint()
    ctx.restore()


def set_elevator(ctx, sc, t):
    lt_frac = sc.get("_lt_frac", 0)
    light = _light_level(sc, t)
    # perspective box: doors wall is the inner rectangle
    ix0, iy0, ix1, iy1 = 130, 300, 950, 1700
    ox0, oy0, ox1, oy1 = -400, -700, W + 400, H + 700
    steel = ("#b9bec8", "#7e8490")
    # ceiling
    ctx.set_source(vgrad(oy0, iy0, "#3a3d46", "#5a5f6b"))
    ctx.new_path()
    for px, py in ((ox0, oy0), (ox1, oy0), (ix1, iy0), (ix0, iy0)):
        ctx.line_to(px, py)
    ctx.close_path()
    ctx.fill()
    # ceiling light panel + roof hatch
    ctx.set_source_rgba(1, 0.97, 0.9, 0.95 if light == "on" else 0.12)
    ctx.new_path()
    for px, py in ((60, -640), (1020, -640), (980, -520), (100, -520)):
        ctx.line_to(px, py)
    ctx.close_path()
    ctx.fill()
    hx0, hy0, hx1, hy1 = 360, -360, 720, -110
    if sc.get("hatch"):
        ctx.set_source_rgb(0.02, 0.02, 0.03)
        ctx.rectangle(hx0, hy0, hx1 - hx0, hy1 - hy0)
        ctx.fill()
        ctx.set_source_rgba(0.6, 0.6, 0.6, 0.5)
        ctx.set_line_width(5)
        for k in range(3):
            ctx.move_to(hx0 + 80 + k * 80, hy0)
            ctx.line_to(hx0 + 90 + k * 75, hy1)
        ctx.stroke()
    else:
        ctx.set_source_rgb(0.32, 0.34, 0.4)
        ctx.rectangle(hx0, hy0, hx1 - hx0, hy1 - hy0)
        ctx.fill()
        ctx.set_source_rgb(0.2, 0.21, 0.25)
        ctx.set_line_width(8)
        ctx.rectangle(hx0, hy0, hx1 - hx0, hy1 - hy0)
        ctx.stroke()
        ctx.set_source_rgb(0.95, 0.8, 0.15)
        for k in range(6):  # hazard stripes around the hatch
            ctx.rectangle(hx0 + k * 60, hy0 - 22, 30, 14)
            ctx.rectangle(hx0 + k * 60, hy1 + 8, 30, 14)
        ctx.fill()
        rounded(ctx, hx1 - 70, hy0 + 100, 40, 40, 6)
        ctx.fill()
        ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(44)
        ctx.move_to(hx0 + 40, hy0 + 80)
        ctx.show_text("EMERGENCY EXIT")
    # side walls (brushed steel)
    for side in (-1, 1):
        ctx.new_path()
        if side < 0:
            pts = ((ox0, oy0), (ix0, iy0), (ix0, iy1), (ox0, oy1))
            g = cairo.LinearGradient(ox0, 0, ix0, 0)
        else:
            pts = ((ox1, oy0), (ix1, iy0), (ix1, iy1), (ox1, oy1))
            g = cairo.LinearGradient(ox1, 0, ix1, 0)
        g.add_color_stop_rgb(0, *rgb(steel[1]))
        g.add_color_stop_rgb(1, *rgb(steel[0]))
        for px, py in pts:
            ctx.line_to(px, py)
        ctx.close_path()
        ctx.set_source(g)
        ctx.fill()
        # handrail
        ctx.set_source_rgb(0.9, 0.92, 0.95)
        ctx.set_line_width(16)
        x_in = ix0 if side < 0 else ix1
        x_out = ox0 if side < 0 else ox1
        ctx.move_to(x_in, 1180)
        ctx.line_to(x_out, 1500)
        ctx.stroke()
    # floor
    ctx.set_source(vgrad(iy1, oy1, "#2b2b30", "#151518"))
    ctx.new_path()
    for px, py in ((ix0, iy1), (ix1, iy1), (ox1, oy1), (ox0, oy1)):
        ctx.line_to(px, py)
    ctx.close_path()
    ctx.fill()
    # back wall + doors
    ctx.set_source(vgrad(iy0, iy1, "#c7ccd5", "#9097a3"))
    ctx.rectangle(ix0, iy0, ix1 - ix0, iy1 - iy0)
    ctx.fill()
    dx0, dy0, dx1, dy1 = 260, 560, 820, 1700
    op = sc.get("doors", 0) or 0
    gap = (dx1 - dx0) / 2 * op
    _behind(ctx, sc.get("behind", "shaft"), dx0, dy0, dx1 - dx0, dy1 - dy0, t)
    for side in (-1, 1):
        if side < 0:
            px0, px1 = dx0, (dx0 + dx1) / 2 - gap
        else:
            px0, px1 = (dx0 + dx1) / 2 + gap, dx1
        if px1 - px0 < 2:
            continue
        g = cairo.LinearGradient(px0, 0, px1, 0)
        g.add_color_stop_rgb(0, 0.72, 0.75, 0.8)
        g.add_color_stop_rgb(0.5, 0.9, 0.92, 0.95)
        g.add_color_stop_rgb(1, 0.68, 0.71, 0.77)
        ctx.set_source(g)
        ctx.rectangle(px0, dy0, px1 - px0, dy1 - dy0)
        ctx.fill()
        ctx.set_source_rgba(1, 1, 1, 0.12)
        for k in range(30):
            ctx.rectangle(px0, dy0 + k * 38, px1 - px0, 2)
            ctx.fill()
    ctx.set_source_rgb(0.35, 0.37, 0.42)
    ctx.set_line_width(14)
    ctx.rectangle(dx0, dy0, dx1 - dx0, dy1 - dy0)
    ctx.stroke()
    led_display(ctx, W / 2, 430, _floor_text(sc, lt_frac), sc.get("dir"), t)
    # button panel
    bx, by = 860, 760
    ctx.set_source_rgb(0.62, 0.65, 0.71)
    rounded(ctx, bx, by, 80, 520, 12)
    ctx.fill()
    lit = sc.get("lit", [])
    labels = ["14", "13.5", "13", "12", "L", "B"] if sc.get("show_hidden") or "13.5" in lit \
        else ["14", "13", "12", "10", "L", "B"]
    for k, lab in enumerate(labels):
        cy = by + 50 + k * 70
        on = lab in lit
        if on:
            soft_circle(ctx, bx + 40, cy, 46, (1, 0.8, 0.3) if lab != "13.5" else (1, 0.2, 0.2), 0.7)
        ctx.set_source_rgb(*((1, 0.85, 0.45) if on else (0.85, 0.86, 0.88)))
        ctx.new_path()
        ctx.arc(bx + 40, cy, 24, 0, 2 * math.pi)
        ctx.fill()
        ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(20 if len(lab) < 3 else 16)
        ctx.set_source_rgb(0.15, 0.15, 0.18)
        e = ctx.text_extents(lab)
        ctx.move_to(bx + 40 - e[4] / 2, cy + 7)
        ctx.show_text(lab)
    ctx.set_source_rgb(0.85, 0.15, 0.15) if "ALARM" not in lit or (t * 4) % 1 < 0.5 else ctx.set_source_rgb(1, 0.5, 0.4)
    ctx.new_path()
    ctx.arc(bx + 40, by + 470, 26, 0, 2 * math.pi)
    ctx.fill()
    # intercom grille
    ctx.set_source_rgb(0.3, 0.32, 0.36)
    for k in range(5):
        rounded(ctx, 170, 820 + k * 22, 70, 10, 5)
        ctx.fill()
    if sc.get("speaker") == "halden":
        soft_circle(ctx, 205, 865, 70, (0.2, 0.9, 0.85), 0.45 + 0.3 * math.sin(t * 12))
    # people
    _cast(ctx, sc, {"maya": (175, 2010, 1.72), "dez": (905, 2000, 1.74)}, t, sc.get("_talk", {}))
    if sc.get("your_phone"):
        _your_phone(ctx, sc, t)
    else:
        your_hands(ctx, sc.get("_cam", {"yaw": 0}), t, grip_y=1860,
                   scared=min(1, (sc.get("shake") or 0) * 1.2))
    # lighting
    if light == "emergency":
        ctx.set_source_rgba(0.12, 0.0, 0.02, 0.62)
        ctx.paint()
        pulse = 0.5 + 0.5 * math.sin(t * 4)
        soft_circle(ctx, W / 2, 40, 900, (1, 0.1, 0.08), 0.18 + 0.12 * pulse)
        soft_circle(ctx, (hx0 + hx1) / 2, (hy0 + hy1) / 2, 260, (1, 0.6, 0.4), 0.18)
    elif light == "off":
        ctx.set_source_rgba(0.0, 0.0, 0.02, 0.86)
        ctx.paint()


def _your_phone(ctx, sc, t):
    """Your own phone, held up in front of you."""
    msg = sc["your_phone"]
    yaw = sc.get("_cam", {"yaw": 0})["yaw"]
    ctx.save()
    ctx.translate(W / 2 + 60 + yaw * 0.25, 1560)
    ctx.rotate(0.05 + 0.01 * math.sin(t * 2))
    ctx.set_source_rgb(0.08, 0.08, 0.1)
    rounded(ctx, -170, -300, 340, 640, 46)
    ctx.fill()
    ctx.set_source(vgrad(-290, 330, "#1d2a4f", "#0d1226"))
    rounded(ctx, -156, -286, 312, 612, 36)
    ctx.fill()
    ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(74)
    ctx.set_source_rgb(1, 1, 1)
    e = ctx.text_extents("11:58")
    ctx.move_to(-e[4] / 2, -150)
    ctx.show_text("11:58")
    ctx.set_font_size(36)
    ctx.set_source_rgb(1, 0.45, 0.4)
    e = ctx.text_extents(msg)
    ctx.move_to(-e[4] / 2, -60)
    ctx.show_text(msg)
    ctx.set_source_rgb(*rgb("#d9a37a"))
    rounded(ctx, 120, 20, 100, 230, 46)
    ctx.fill()
    rounded(ctx, -230, 0, 110, 280, 50)
    ctx.fill()
    ctx.restore()
    ctx.set_source_rgb(*rgb("#34405c"))
    ctx.new_path()
    ctx.move_to(W / 2 - 140 + yaw * 0.25, H + 60)
    ctx.line_to(W / 2 - 60 + yaw * 0.25, 1840)
    ctx.line_to(W / 2 + 180 + yaw * 0.25, 1850)
    ctx.line_to(W / 2 + 260 + yaw * 0.25, H + 60)
    ctx.close_path()
    ctx.fill()


def _tunnel(ctx, cx, cy, t, n=14, far="#050506", near="#3a3a3e", labels=None, step=1):
    """Concentric rectangles shrinking toward (cx, cy): looking straight up or down a shaft."""
    for k in range(n, -1, -1):
        f = (k / n) ** 1.7
        hw = 60 + (W + 900) * f
        hh = 60 + (H + 1300) * f
        col = mixc(rgb(far), rgb(near), f)
        ctx.set_source_rgb(*col)
        ctx.rectangle(cx - hw / 2, cy - hh / 2, hw, hh)
        ctx.fill()
        if k % 3 == 1 and k > 1:
            ctx.set_source_rgba(0.95, 0.8, 0.4, 0.12 + 0.3 * f)
            ctx.set_line_width(2 + 6 * f)
            ctx.rectangle(cx - hw / 2, cy - hh / 2, hw, hh)
            ctx.stroke()
            for sgn in (-1, 1):  # a landing door on each side, light leaking under it
                dw, dh = hw * 0.12, hh * 0.18
                ctx.set_source_rgba(1, 0.9, 0.6, 0.18 + 0.4 * f)
                ctx.rectangle(cx + sgn * hw * 0.36 - dw / 2, cy - dh / 2, dw, dh)
                ctx.fill()
        if labels and k % 3 == 1 and k > 1:
            num = labels - (n - k) // 3 * step
            ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            ctx.set_font_size(18 + 90 * f)
            ctx.set_source_rgba(0.95, 0.85, 0.3, 0.25 + 0.6 * f)
            ctx.move_to(cx - hw / 2 + 20 * f + 6, cy)
            ctx.show_text(str(num))
    # cables to the vanishing point
    ctx.set_line_width(7)
    for dx in (-120, -40, 40, 120):
        ctx.set_source_rgba(0.55, 0.55, 0.58, 0.8)
        ctx.move_to(cx + dx * 0.05, cy)
        ctx.line_to(cx + dx * 4 + math.sin(t * 1.2 + dx) * 8, cy + (H + 700) * (1 if cy < H / 2 else -1))
        ctx.stroke()


def set_shaft(ctx, sc, t):
    view = sc.get("view", "door")
    if view == "up":
        _tunnel(ctx, W / 2 + 40, 420, t, far="#0c0c10", near="#6a6a72", labels=48, step=-1)
        soft_circle(ctx, W / 2 + 40, 420, 80, (1, 1, 0.9), 0.5)
        # ladder on the left wall
        ctx.set_source_rgba(0.75, 0.6, 0.2, 0.9)
        ctx.set_line_width(10)
        for k in range(12):
            f = (k / 12) ** 1.7
            y = 420 + (H + 200) * f
            x = W / 2 - 60 - (W - 50) * f
            ctx.move_to(x, y)
            ctx.line_to(x + 30 + 120 * f, y)
            ctx.stroke()
        # the car roof edge you're standing on
        ctx.set_source(vgrad(1780, H + 600, "#3c3f46", "#1e2024"))
        ctx.rectangle(-400, 1780, W + 800, 900)
        ctx.fill()
        soft_circle(ctx, W / 2, 1900, 260, (1, 0.95, 0.8), 0.35)
    elif view == "down":
        _tunnel(ctx, W / 2 - 30, 1250, t, far="#000000", near="#2c2c30", labels=45, step=1)
        # the car roof far below with the glowing hatch
        cx, cy = W / 2 - 30, 1250
        ctx.set_source_rgb(0.25, 0.26, 0.3)
        ctx.rectangle(cx - 230, cy - 170, 460, 340)
        ctx.fill()
        soft_circle(ctx, cx, cy, 160, (1, 0.95, 0.75), 0.6)
        ctx.set_source_rgb(1, 0.96, 0.85)
        ctx.rectangle(cx - 70, cy - 50, 140, 100)
        ctx.fill()
        if "maya" in sc.get("cast", {}):
            ctx.save()
            ctx.translate(cx, cy + 30)
            ctx.scale(0.42, 0.42)
            P.draw_person(ctx, 0, 300, 1.0, P.CAST["maya"], sc["cast"]["maya"].get("expr", "scared"), "wave",
                          t, sc.get("_talk", {}).get("maya", 0), None)
            ctx.restore()
        # your hands on the ladder, close
        for side in (-1, 1):
            ctx.set_source_rgba(0.75, 0.6, 0.2, 1)
            ctx.set_line_width(26)
            ctx.move_to(-400, 1700 + side * 140)
            ctx.line_to(W + 400, 1700 + side * 140)
            ctx.stroke()
        your_hands(ctx, sc.get("_cam", {"yaw": 0}), t, grip_y=1580, scared=0.6)
    else:  # facing the wall at a landing door
        ctx.set_source(vgrad(-700, H + 700, "#2b2b2e", "#141416"))
        ctx.rectangle(-400, -700, W + 800, H + 1400)
        ctx.fill()
        rr = random.Random(9)
        for _ in range(60):
            ctx.set_source_rgba(0, 0, 0, 0.25)
            ctx.rectangle(rr.uniform(-300, W + 300), rr.uniform(-600, H + 600), rr.uniform(20, 120), 3)
            ctx.fill()
        dx0, dy0, dx1, dy1 = 230, 300, 850, 1250
        op = sc.get("door_open", 0) or 0
        gap = (dx1 - dx0) / 2 * op
        _behind(ctx, "dark_office", dx0, dy0, dx1 - dx0, dy1 - dy0, t)
        for side in (-1, 1):
            px0, px1 = (dx0, (dx0 + dx1) / 2 - gap) if side < 0 else ((dx0 + dx1) / 2 + gap, dx1)
            ctx.set_source(vgrad(dy0, dy1, "#6d7079", "#43464e"))
            ctx.rectangle(px0, dy0, px1 - px0, dy1 - dy0)
            ctx.fill()
        if op:
            soft_circle(ctx, W / 2, (dy0 + dy1) / 2, 200 + 400 * op, (1, 0.95, 0.7), 0.15)
        ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(140)
        ctx.set_source_rgba(0.95, 0.85, 0.3, 0.85)
        ctx.move_to(dx0 - 10, dy0 - 40)
        ctx.show_text("46")
        # cables on the right, ladder rails
        ctx.set_line_width(8)
        for dx in (930, 990, 1050):
            ctx.set_source_rgba(0.6, 0.6, 0.62, 0.9)
            ctx.move_to(dx + math.sin(t + dx) * 6, -700)
            ctx.line_to(dx + math.sin(t * 1.1 + dx) * 6, H + 700)
            ctx.stroke()
        _cast(ctx, sc, {"dez": (930, 2060, 1.72), "maya": (140, 2080, 1.7)}, t, sc.get("_talk", {}))
        for k in range(4):
            ctx.set_source_rgb(0.75, 0.6, 0.2)
            ctx.set_line_width(24)
            ctx.move_to(-400, 1420 + k * 230)
            ctx.line_to(W + 400, 1420 + k * 230)
            ctx.stroke()
        your_hands(ctx, sc.get("_cam", {"yaw": 0}), t, grip_y=1660,
                   scared=min(1, (sc.get("shake") or 0) * 1.2))
    # dust in the air
    rr = random.Random(int(t * 6))
    for _ in range(26):
        ctx.set_source_rgba(1, 1, 0.9, 0.15)
        ctx.new_path()
        ctx.arc(rr.uniform(0, W), rr.uniform(0, H), rr.uniform(1, 3), 0, 2 * math.pi)
        ctx.fill()


def _screen(ctx, sc, x, y, w, h, t):
    ctx.set_source_rgb(0.15, 0.14, 0.12)
    rounded(ctx, x - 24, y - 24, w + 48, h + 48, 24)
    ctx.fill()
    ctx.set_source_rgb(0.02, 0.05, 0.06)
    rounded(ctx, x, y, w, h, 14)
    ctx.fill()
    mode = sc.get("screen")
    teal = (0.22, 0.9, 0.85)
    if mode == "face":
        talk = sc.get("_talk", {}).get("halden", 0)
        for sgn in (-1, 1):
            ex, ey = x + w / 2 + sgn * w * 0.2, y + h * 0.4
            soft_circle(ctx, ex, ey, 70, teal, 0.35)
            ctx.set_source_rgb(*teal)
            ctx.new_path()
            blink = (t % 3.7) < 0.12
            ctx.save()
            ctx.translate(ex, ey)
            ctx.scale(34, 4 if blink else 34)
            ctx.arc(0, 0, 1, 0, 2 * math.pi)
            ctx.restore()
            ctx.fill()
        ctx.set_line_width(6)
        ctx.new_path()
        for k in range(41):
            fx = x + w * 0.2 + w * 0.6 * k / 40
            amp = (8 + 70 * talk) * math.sin(k * 0.9 + t * 18) * math.sin(math.pi * k / 40)
            (ctx.move_to if k == 0 else ctx.line_to)(fx, y + h * 0.72 + amp)
        ctx.stroke()
    elif mode == "countdown":
        secs = max(0, sc.get("countdown", 180) - int(sc.get("_lt", 0)))
        txt = f"{secs // 60:02d}:{secs % 60:02d}"
        ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(h * 0.42)
        e = ctx.text_extents(txt)
        soft_circle(ctx, x + w / 2, y + h / 2, w * 0.4, (1, 0.2, 0.2), 0.25)
        ctx.set_source_rgb(1, 0.25, 0.22)
        ctx.move_to(x + w / 2 - e[4] / 2 - e[0], y + h / 2 + e[3] / 2)
        ctx.show_text(txt)
    elif mode == "cams":
        for k in range(4):
            cx, cy = x + 20 + (k % 2) * (w / 2), y + 20 + (k // 2) * (h / 2)
            ctx.set_source_rgb(0.3, 0.32, 0.34)
            ctx.rectangle(cx, cy, w / 2 - 40, h / 2 - 40)
            ctx.fill()
            ctx.set_source_rgb(0.9, 0.1, 0.1)
            ctx.new_path()
            ctx.arc(cx + 24, cy + 24, 9 if (t * 2) % 1 < 0.6 else 0.1, 0, 2 * math.pi)
            ctx.fill()
            ctx.set_source_rgba(0.1, 0.1, 0.12, 0.8)
            for j in range(3):  # three little silhouettes: you
                ctx.new_path()
                ctx.arc(cx + 70 + j * 60, cy + h / 4, 18, 0, 2 * math.pi)
                ctx.fill()
    # scanlines
    ctx.set_source_rgba(0, 0, 0, 0.25)
    for k in range(0, int(h), 8):
        ctx.rectangle(x, y + k, w, 3)
        ctx.fill()


def set_office(ctx, sc, t):
    retro = sc.get("era", "retro") == "retro"
    wall = ("#cdbf98", "#9c8c66") if retro else ("#3c4150", "#232733")
    ctx.set_source(vgrad(-700, 1250, *wall))
    ctx.rectangle(-400, -700, W + 800, 1950)
    ctx.fill()
    # ceiling tiles + flickering tubes
    ctx.set_source_rgb(*mixc(rgb(wall[0]), (1, 1, 1), 0.3))
    ctx.rectangle(-400, -700, W + 800, 640)
    ctx.fill()
    ctx.set_source_rgba(0, 0, 0, 0.12)
    for k in range(-6, 14):
        ctx.rectangle(k * 120, -700, 4, 640)
        ctx.fill()
    on = 1.0 if random.Random(int(t * 10)).random() > 0.12 else 0.3
    for x in (120, 620):
        ctx.set_source_rgba(1, 1, 0.92, (0.95 if retro else 0.3) * on)
        rounded(ctx, x, -150, 340, 40, 12)
        ctx.fill()
    if retro:
        # wall clock stopped at 11:58
        cx, cy = 180, 380
        ctx.set_source_rgb(0.97, 0.95, 0.9)
        ctx.new_path()
        ctx.arc(cx, cy, 80, 0, 2 * math.pi)
        ctx.fill()
        ctx.set_source_rgb(0.15, 0.15, 0.15)
        ctx.set_line_width(8)
        ctx.new_path()
        ctx.arc(cx, cy, 80, 0, 2 * math.pi)
        ctx.stroke()
        for ang, ln in ((math.radians(-1 * 360 / 12 * 0.03 - 1), 42), (math.radians(-12), 64)):
            ctx.move_to(cx, cy)
            ctx.line_to(cx + math.sin(ang) * ln, cy - math.cos(ang) * ln)
            ctx.stroke()
    _screen(ctx, sc, 360, 260, 520, 380, t)
    # cubicles + CRTs
    ctx.set_source(vgrad(1150, H + 700, "#5a5040" if retro else "#2a2e38", "#2c261c" if retro else "#14161c"))
    ctx.rectangle(-400, 1150, W + 800, 1300)
    ctx.fill()
    for k in range(5):
        x = -220 + k * 330
        ctx.set_source_rgb(*((0.6, 0.55, 0.45) if retro else (0.3, 0.32, 0.38)))
        ctx.rectangle(x, 900, 280, 300)
        ctx.fill()
        ctx.set_source_rgb(0.85, 0.82, 0.72) if retro else ctx.set_source_rgb(0.12, 0.13, 0.16)
        rounded(ctx, x + 70, 820, 140, 110, 10)
        ctx.fill()
        ctx.set_source_rgba(0.2, 0.9, 0.4, 0.8 if retro else 0.0)
        ctx.rectangle(x + 88, 836, 104, 72)
        ctx.fill()
    _cast(ctx, sc, {"maya": (190, 2010, 1.66), "dez": (900, 2000, 1.7)}, t, sc.get("_talk", {}))
    your_hands(ctx, sc.get("_cam", {"yaw": 0}), t, grip_y=1880, scared=min(1, (sc.get("shake") or 0) * 1.2))
    if not retro:
        ctx.set_source_rgba(0, 0, 0.03, 0.2 if sc.get("flashlight") else 0.5)
        ctx.paint()


def set_lobby(ctx, sc, t):
    ctx.set_source(vgrad(-700, 1300, "#2a2622", "#4a4136"))
    ctx.rectangle(-400, -700, W + 800, 2000)
    ctx.fill()
    # tall windows with the night city at the sides
    for x0 in (-380, 880):
        ctx.save()
        ctx.rectangle(x0, -300, 480, 1500)
        ctx.clip()
        ctx.set_source(vgrad(-300, 1200, "#0b0e26", "#2b1e48"))
        ctx.paint()
        city_skyline(ctx, 1200, t, 17 + x0, (0.08, 0.07, 0.18), (1, 0.82, 0.5), 0.8)
        ctx.restore()
    # marble back wall with the elevator you just left
    ctx.set_source(vgrad(-300, 1300, "#e6dfd0", "#b9ae98"))
    ctx.rectangle(100, -300, 880, 1600)
    ctx.fill()
    ctx.set_source_rgba(0.5, 0.45, 0.4, 0.25)
    ctx.set_line_width(3)
    for k in range(6):
        ctx.move_to(100 + k * 150, -300)
        ctx.curve_to(180 + k * 150, 300, 60 + k * 150, 800, 140 + k * 150, 1300)
        ctx.stroke()
    ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(64)
    ctx.set_source_rgb(0.65, 0.52, 0.25)
    e = ctx.text_extents("HALDEN TOWER")
    ctx.move_to(W / 2 - e[4] / 2, 120)
    ctx.show_text("HALDEN TOWER")
    op = sc.get("doors", 0.0)
    dx0, dy0, dx1, dy1 = 330, 540, 750, 1300
    gap = (dx1 - dx0) / 2 * op
    ctx.set_source(vgrad(dy0, dy1, "#fff4d8", "#e0c68e"))
    ctx.rectangle(dx0, dy0, dx1 - dx0, dy1 - dy0)
    ctx.fill()
    for side in (-1, 1):
        px0, px1 = (dx0, (dx0 + dx1) / 2 - gap) if side < 0 else ((dx0 + dx1) / 2 + gap, dx1)
        if px1 - px0 > 1:
            ctx.set_source(vgrad(dy0, dy1, "#c8a850", "#8e7230"))
            ctx.rectangle(px0, dy0, px1 - px0, dy1 - dy0)
            ctx.fill()
    led_display(ctx, W / 2, 440, _floor_text(sc, sc.get("_lt_frac", 0)), None, t, w=240, h=100)
    ctx.set_source(vgrad(1300, H + 700, "#d8d0c0", "#8a8276"))
    ctx.rectangle(-400, 1300, W + 800, 1400)
    ctx.fill()
    soft_circle(ctx, W / 2, 1500, 700, (1, 1, 1), 0.12)
    _cast(ctx, sc, {"maya": (200, 2010, 1.66), "dez": (890, 2000, 1.7)}, t, sc.get("_talk", {}))
    your_hands(ctx, sc.get("_cam", {"yaw": 0}), t, grip_y=1900, scared=0)


SETS = {"river": set_river, "rock": set_rock, "cave": set_cave, "bank": set_bank,
        "subway": set_subway, "diner": set_diner, "apartment": set_apartment, "rooftop": set_rooftop,
        "elevator": set_elevator, "shaft": set_shaft, "office": set_office, "lobby": set_lobby}


# ---------- overlays ----------
def make_vignette():
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    g = cairo.RadialGradient(W / 2, H * 0.48, H * 0.32, W / 2, H * 0.5, H * 0.75)
    g.add_color_stop_rgba(0, 0, 0, 0, 0)
    g.add_color_stop_rgba(1, 0, 0, 0, 0.55)
    c.set_source(g)
    c.paint()
    return s


def draw_caption(ctx, words, times, lt, emph=()):
    if not words:
        return
    idx = max([i for i, tt in enumerate(times) if tt <= lt] or [-1])
    if idx < 0:
        return
    chunk_start = (idx // 3) * 3
    chunk = words[chunk_start:chunk_start + 3]
    font(ctx, 82)
    pop = 1 + 0.14 * (1 - ease_out((lt - times[idx]) / 0.12))
    line = " ".join(chunk)
    total = ctx.text_extents(line)[4] + 16 * (len(chunk) - 1)
    x = W / 2 - total / 2
    y = 790
    for j, w in enumerate(chunk):
        wi = chunk_start + j
        if wi > idx:
            break
        adv = ctx.text_extents(w + " ")[4] + 16
        wcx = x + ctx.text_extents(w)[4] / 2
        ctx.save()
        if wi == idx:
            ctx.translate(wcx, y)
            ctx.scale(pop, pop)
            ctx.translate(-wcx, -y)
        hot = w.strip(".,!?\"'").lower() in emph
        color = (1, 0.33, 0.3) if hot else (ACCENT() if wi == idx else (1, 1, 1))
        outlined_text(ctx, w, wcx, y, color, sw=16)
        ctx.restore()
        x += adv


def draw_pill(ctx, text, y, bg=(1, 1, 1), fg=(0.07, 0.07, 0.1), size=54):
    font(ctx, size)
    tw = ctx.text_extents(text)[4]
    pad = 34
    ctx.set_source_rgb(*bg)
    rounded(ctx, W / 2 - tw / 2 - pad, y - size - 6, tw + pad * 2, size + 40, (size + 40) / 2)
    ctx.fill()
    ctx.set_source_rgb(*fg)
    ctx.move_to(W / 2 - tw / 2, y + 4)
    ctx.show_text(text)


def speaker_tag(ctx, name, lt):
    a = ease_out(lt / 0.2)
    label = THEME.get("names", {}).get(name, name).upper()
    font(ctx, 40)
    tw = ctx.text_extents(label)[4]
    col = P.rgb(P.CAST[name].get("tag", P.CAST[name]["top"]))
    ctx.set_source_rgba(*col, a)
    rounded(ctx, W / 2 - tw / 2 - 24, 642, tw + 48, 60, 30)
    ctx.fill()
    ctx.set_source_rgba(0.08, 0.08, 0.1, a)
    ctx.move_to(W / 2 - tw / 2, 686)
    ctx.show_text(label)


def blur_backdrop(ctx, surf):
    """Blur whatever is on the frame (scale down, scale back up) and darken it."""
    small = cairo.ImageSurface(cairo.FORMAT_ARGB32, W // 12, H // 12)
    sc = cairo.Context(small)
    sc.scale(1 / 12, 1 / 12)
    sc.set_source_surface(surf, 0, 0)
    sc.paint()
    small.flush()
    mid = cairo.ImageSurface(cairo.FORMAT_ARGB32, W // 3, H // 3)
    mc = cairo.Context(mid)
    mc.scale(4, 4)
    mc.set_source_surface(small, 0, 0)
    mc.get_source().set_filter(cairo.FILTER_BILINEAR)
    mc.paint()
    mid.flush()
    ctx.save()
    ctx.scale(3, 3)
    ctx.set_source_surface(mid, 0, 0)
    ctx.get_source().set_filter(cairo.FILTER_BILINEAR)
    ctx.paint()
    ctx.restore()
    g = cairo.LinearGradient(0, 0, 0, H)
    g.add_color_stop_rgba(0, 0.03, 0.03, 0.08, 0.55)
    g.add_color_stop_rgba(0.5, 0.03, 0.03, 0.08, 0.35)
    g.add_color_stop_rgba(1, 0.03, 0.03, 0.08, 0.75)
    ctx.set_source(g)
    ctx.paint()


CARD = {"A": ("#ff5f6d", "#d92a4a"), "B": ("#4f8dff", "#2a52d9")}


def choice_card(ctx, key, text, y, appear, focus, pulse):
    """appear 0..1 (slide in), focus: 1 = being read, 0 = neutral, -1 = dimmed."""
    side = -1 if key == "A" else 1
    x_off = side * (1 - ease_out(appear)) * W
    sc = 1 + 0.045 * max(0, focus) + 0.012 * pulse
    alpha = 0.55 if focus < 0 else 1.0
    x, w, h = 80, W - 160, 300
    cx, cy = W / 2, y + h / 2
    ctx.save()
    ctx.translate(x_off, 0)
    ctx.translate(cx, cy)
    ctx.scale(sc, sc)
    ctx.translate(-cx, -cy)
    ctx.push_group()
    # shadow
    ctx.set_source_rgba(0, 0, 0, 0.35)
    rounded(ctx, x + 6, y + 16, w, h, 48)
    ctx.fill()
    c0, c1 = CARD[key]
    g = cairo.LinearGradient(x, y, x + w, y + h)
    g.add_color_stop_rgb(0, *rgb(c0))
    g.add_color_stop_rgb(1, *rgb(c1))
    ctx.set_source(g)
    rounded(ctx, x, y, w, h, 48)
    ctx.fill()
    # gloss
    ctx.save()
    rounded(ctx, x, y, w, h, 48)
    ctx.clip()
    gg = cairo.LinearGradient(0, y, 0, y + h * 0.5)
    gg.add_color_stop_rgba(0, 1, 1, 1, 0.22)
    gg.add_color_stop_rgba(1, 1, 1, 1, 0)
    ctx.set_source(gg)
    ctx.rectangle(x, y, w, h * 0.5)
    ctx.fill()
    ctx.restore()
    if focus > 0:
        ctx.set_source_rgba(1, 1, 1, 0.95)
        ctx.set_line_width(8)
        rounded(ctx, x, y, w, h, 48)
        ctx.stroke()
    # letter badge
    bx, by = x + 110, y + h / 2
    ctx.set_source_rgb(1, 1, 1)
    ctx.new_path()
    ctx.arc(bx, by, 74, 0, 2 * math.pi)
    ctx.fill()
    ctx.set_source_rgb(*rgb(c1))
    font(ctx, 104)
    ext = ctx.text_extents(key)
    ctx.move_to(bx - ext[4] / 2 - ext[0] / 2, by + ext[3] / 2 - 4)
    ctx.show_text(key)
    # option text
    ctx.set_source_rgb(1, 1, 1)
    font(ctx, 60)
    lines = wrap(ctx, text, w - 290)[:3]
    lh = 72
    ty = y + h / 2 - (len(lines) - 1) * lh / 2 + 20
    for k, ln in enumerate(lines):
        ctx.move_to(x + 225, ty + k * lh)
        ctx.show_text(ln)
    ctx.pop_group_to_source()
    ctx.paint_with_alpha(alpha * min(1, appear * 2))
    ctx.restore()


def countdown_ring(ctx, cx, cy, frac, lt):
    r = 72
    ctx.set_source_rgb(0.08, 0.08, 0.12)
    ctx.new_path()
    ctx.arc(cx, cy, r + 14, 0, 2 * math.pi)
    ctx.fill()
    ctx.set_line_width(12)
    ctx.set_source_rgba(1, 1, 1, 0.18)
    ctx.new_path()
    ctx.arc(cx, cy, r, 0, 2 * math.pi)
    ctx.stroke()
    ctx.set_source_rgb(1, 0.86, 0.2)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.new_path()
    ctx.arc(cx, cy, r, -math.pi / 2, -math.pi / 2 + 2 * math.pi * max(0.001, 1 - frac))
    ctx.stroke()
    font(ctx, 52)
    ctx.set_source_rgb(1, 1, 1)
    e = ctx.text_extents("OR")
    ctx.move_to(cx - e[4] / 2, cy + e[3] / 2 - 2)
    ctx.show_text("OR")


def draw_choice(ctx, surf, sc, lt, dur, part_no):
    if THEME.get("choice_style") == "contract":
        return draw_contract(ctx, surf, sc, lt, dur, part_no)
    blur_backdrop(ctx, surf)
    segs = sc["_segs"]
    # title pops in letter group by group
    a = ease_out(lt / 0.35)
    ctx.save()
    ctx.translate(W / 2, 455)
    ctx.scale(0.7 + 0.3 * a, 0.7 + 0.3 * a)
    ctx.translate(-W / 2, -455)
    font(ctx, 92)
    stakes = sc.get("choice_stakes")
    outlined_text(ctx, sc.get("choice_title") or "WHAT DO YOU DO?", W / 2, 420 if stakes else 470, (1, 1, 1), sw=18)
    ctx.restore()
    if stakes:
        font(ctx, 40)
        for k, ln in enumerate(wrap(ctx, stakes, W - 200)[:2]):
            outlined_text(ctx, ln, W / 2, 500 + k * 48, (1, 0.45, 0.4), sw=10)
    reading = None
    for key in ("A", "B"):
        s0, s1 = segs[key]
        if s0 <= lt <= s1 + 0.2:
            reading = key
    after = lt > segs["B"][1] + 0.2
    pulse = math.sin(lt * 5) if after else 0
    for key, y in (("A", 600), ("B", 1050)):
        appear = (lt - (segs[key][0] - 0.45)) / 0.4
        focus = 1 if reading == key else (-1 if reading and reading != key else 0)
        choice_card(ctx, key, sc["choice"][key], y, appear, focus, pulse * (1 if key == "A" else -1))
    countdown_ring(ctx, W / 2, 975, min(1, lt / dur), lt)
    # call to action
    ca = ease_out((lt - segs["outro"][0] + 0.1) / 0.3)
    if ca > 0:
        ctx.save()
        ctx.translate(W / 2, 1530)
        ctx.scale(0.8 + 0.2 * ca, 0.8 + 0.2 * ca)
        ctx.translate(-W / 2, -1530)
        font(ctx, 76)
        outlined_text(ctx, "Comment A or B", W / 2, 1545, (1, 0.86, 0.2), sw=16)
        ctx.restore()
        bounce = abs(math.sin(lt * 5)) * 22
        ctx.set_source_rgba(1, 0.86, 0.2, ca)
        ctx.new_path()
        ctx.move_to(W / 2 - 36, 1595 + bounce)
        ctx.line_to(W / 2 + 36, 1595 + bounce)
        ctx.line_to(W / 2, 1640 + bounce)
        ctx.close_path()
        ctx.fill()
        font(ctx, 40)
        ctx.set_source_rgba(1, 1, 1, 0.85 * ca)
        msg = "Tomorrow: see what happens" if SOLO[0] else f"Most votes decides Part {part_no + 1}"
        e = ctx.text_extents(msg)
        ctx.move_to(W / 2 - e[4] / 2, 1730)
        ctx.show_text(msg)
        if THEME.get("deadline"):
            dl = THEME["deadline"]
            e = ctx.text_extents(dl)
            ctx.set_source_rgba(*ACCENT(), 0.95)
            ctx.move_to(W / 2 - e[4] / 2, 1790)
            ctx.show_text(dl)


def draw_contract(ctx, surf, sc, lt, dur, part_no):
    """Take the Deal? choice screen: a contract on the table, a pocket watch running down."""
    blur_backdrop(ctx, surf)
    segs = sc["_segs"]
    ink, paper, gold = (0.12, 0.1, 0.14), (0.96, 0.92, 0.82), ACCENT()
    a = ease_out(lt / 0.4)
    ctx.save()
    ctx.translate(0, (1 - a) * 500)
    ctx.translate(W / 2, 1020)
    ctx.rotate(-0.025)
    ctx.translate(-W / 2, -1020)
    ctx.set_source_rgba(0, 0, 0, 0.45)
    rounded(ctx, 104, 560, 880, 980, 18)
    ctx.fill()
    ctx.set_source_rgb(*paper)
    rounded(ctx, 90, 540, 880, 980, 18)
    ctx.fill()
    ctx.set_source_rgba(0.55, 0.42, 0.2, 0.35)
    ctx.set_line_width(4)
    rounded(ctx, 116, 566, 828, 928, 10)
    ctx.stroke()
    font(ctx, 78)
    ctx.set_source_rgb(*ink)
    ptitle = sc.get("paper_title") or "THE OFFER"
    e = ctx.text_extents(ptitle)
    ctx.move_to(W / 2 - e[4] / 2, 680)
    ctx.show_text(ptitle)
    ctx.set_source_rgba(*ink, 0.25)
    for k in range(3):
        rounded(ctx, 170, 712 + k * 26, 720 - k * 140, 10, 5)
        ctx.fill()
    reading = None
    for key in ("A", "B"):
        s0, s1 = segs[key]
        if s0 <= lt <= s1 + 0.2:
            reading = key
    after = lt > segs["B"][1] + 0.2
    for key, y in (("A", 820), ("B", 1080)):
        appear = ease_out((lt - (segs[key][0] - 0.45)) / 0.35)
        if appear <= 0:
            continue
        focus = reading == key or (after and math.sin(lt * 5) * (1 if key == "A" else -1) > 0.3)
        col = gold if key == "A" else (0.55, 0.57, 0.63)
        ctx.save()
        ctx.translate(0, (1 - appear) * 40)
        if focus:
            ctx.set_source_rgba(*col, 0.22)
            rounded(ctx, 130, y - 20, 800, 220, 22)
            ctx.fill()
        ctx.set_source_rgb(*col)
        ctx.new_path()
        ctx.arc(230, y + 90, 72, 0, 2 * math.pi)
        ctx.fill()
        ctx.set_source_rgba(*ink, 0.6)
        ctx.set_line_width(5)
        ctx.new_path()
        ctx.arc(230, y + 90, 60, 0, 2 * math.pi)
        ctx.stroke()
        font(ctx, 96)
        ctx.set_source_rgb(*ink)
        e = ctx.text_extents(key)
        ctx.move_to(230 - e[4] / 2 - e[0] / 2, y + 90 + e[3] / 2 - 2)
        ctx.show_text(key)
        font(ctx, 64)
        lines = wrap(ctx, sc["choice"][key].upper(), 600)[:3]
        lh = 70
        ty = y + 90 - (len(lines) - 1) * lh / 2 + 24
        for k, ln in enumerate(lines):
            ctx.move_to(330, ty + k * lh)
            ctx.show_text(ln)
        ctx.restore()
    # signature line, scribbled once the vote is called
    ctx.set_source_rgba(*ink, 0.8)
    ctx.set_line_width(4)
    ctx.move_to(200, 1420)
    ctx.line_to(880, 1420)
    ctx.stroke()
    font(ctx, 52)
    ctx.move_to(150, 1418)
    ctx.show_text("X")
    sg = max(0, min(1, (lt - segs["outro"][0]) / 1.0))
    if sg > 0:
        ctx.set_source_rgb(0.1, 0.2, 0.6)
        ctx.set_line_width(6)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.new_path()
        n = int(40 * sg)
        for k in range(n + 1):
            x = 230 + k * 14
            yy = 1395 + math.sin(k * 1.3) * 22 + math.sin(k * 0.4) * 10
            (ctx.move_to if k == 0 else ctx.line_to)(x, yy)
        ctx.stroke()
    ctx.restore()
    # pocket watch
    cx, cy, r = 880, 520, 92
    frac = min(1, lt / dur)
    ctx.set_source_rgb(*gold)
    ctx.set_line_width(6)
    ctx.new_path()
    ctx.arc(cx, cy - r - 34, 22, 0, 2 * math.pi)
    ctx.stroke()
    ctx.new_path()
    ctx.arc(cx, cy - r - 10, 16, 0, 2 * math.pi)
    ctx.fill()
    ctx.new_path()
    ctx.arc(cx, cy, r + 12, 0, 2 * math.pi)
    ctx.fill()
    ctx.set_source_rgb(0.97, 0.95, 0.9)
    ctx.new_path()
    ctx.arc(cx, cy, r, 0, 2 * math.pi)
    ctx.fill()
    ctx.set_source_rgba(0.85, 0.15, 0.2, 0.35)
    ctx.move_to(cx, cy)
    ctx.arc(cx, cy, r - 6, -math.pi / 2, -math.pi / 2 + 2 * math.pi * frac)
    ctx.close_path()
    ctx.fill()
    ctx.set_source_rgb(*ink)
    for k in range(12):
        an = k / 12 * 2 * math.pi
        ctx.new_path()
        ctx.move_to(cx + math.sin(an) * (r - 8), cy - math.cos(an) * (r - 8))
        ctx.line_to(cx + math.sin(an) * (r - 20), cy - math.cos(an) * (r - 20))
        ctx.set_line_width(4)
        ctx.stroke()
    an = 2 * math.pi * frac
    ctx.set_line_width(7)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.new_path()
    ctx.move_to(cx, cy)
    ctx.line_to(cx + math.sin(an) * (r - 22), cy - math.cos(an) * (r - 22))
    ctx.stroke()
    ctx.new_path()
    ctx.arc(cx, cy, 8, 0, 2 * math.pi)
    ctx.fill()
    # title + call to action
    font(ctx, 96)
    outlined_text(ctx, sc.get("choice_title") or "WHAT DO YOU DO?", W / 2 - 60, 440, (1, 1, 1), sw=16)
    ca = ease_out((lt - segs["outro"][0] + 0.1) / 0.3)
    if ca > 0:
        font(ctx, 84)
        outlined_text(ctx, "COMMENT A OR B", W / 2, 1660, gold, sw=16)
        font(ctx, 46)
        ctx.set_source_rgba(1, 1, 1, 0.9 * ca)
        msg = "Tomorrow: see what happens" if SOLO[0] else f"Most votes decides Part {part_no + 1}"
        e = ctx.text_extents(msg)
        ctx.move_to(W / 2 - e[4] / 2, 1750)
        ctx.show_text(msg)


def series_parts_recap(part):
    return bool(part.get("recap"))


def draw_ui2(ctx, series, part, part_no, t, total, sc, lt, heading, hook, i):
    """Story-style progress bar, a heading that collapses into a small series chip after the
    opening, and comment prompts that pop in mid-episode."""
    solo = series.get("format") == "standalone"
    n = 1 if solo else len(series["parts"])
    if solo:
        part_no = 1
    x0, gap, y = 40, 10, 64
    seg = (W - 2 * x0 - gap * (n - 1)) / n
    for k in range(n):
        x = x0 + k * (seg + gap)
        ctx.set_source_rgba(1, 1, 1, 0.3)
        rounded(ctx, x, y, seg, 9, 4.5)
        ctx.fill()
        fill = 1 if k + 1 < part_no else (min(1, t / total) if k + 1 == part_no else 0)
        if fill > 0:
            ctx.set_source_rgb(*ACCENT())
            rounded(ctx, x, y, max(9, seg * fill), 9, 4.5)
            ctx.fill()
    if sc.get("choice"):
        return
    head_a = 1 if t < 4.5 else max(0, 1 - (t - 4.5) / 0.5)
    chip_a = 1 - head_a
    if head_a > 0:
        draw_pill(ctx, (part.get("tag") or "A OR B?") if solo else
                  f"PART {part_no} OF {n}" + (" \u00b7 FINALE" if part.get("final") else ""), 190,
                  bg=(0.07, 0.07, 0.1), fg=(1, 1, 1), size=40)
        font(ctx, 62)
        ctx.push_group()
        for k, ln in enumerate(wrap(ctx, heading, W - 120)[:3]):
            outlined_text(ctx, ln, W / 2, 310 + k * 76, (1, 1, 1), sw=14)
        ctx.pop_group_to_source()
        ctx.paint_with_alpha(head_a)
        if hook and i == 0 and lt < 3.2:
            draw_pill(ctx, hook, 560, bg=ACCENT(), size=44)
    if chip_a > 0:
        label = (part.get("chip") or series["title"]).upper() if solo else \
            f"{series['title'].upper()}  \u00b7  PART {part_no}/{n}"
        font(ctx, 34)
        tw = ctx.text_extents(label)[4]
        ctx.set_source_rgba(0.07, 0.07, 0.1, 0.72 * chip_a)
        rounded(ctx, W / 2 - tw / 2 - 26, 108, tw + 52, 56, 28)
        ctx.fill()
        ctx.set_source_rgba(1, 1, 1, chip_a)
        ctx.move_to(W / 2 - tw / 2, 147)
        ctx.show_text(label)
    if sc.get("recap") and lt < sc.get("_dur", 99):
        draw_pill(ctx, "YESTERDAY'S VOTE" if solo else "PREVIOUSLY...", 650, bg=(0.07, 0.07, 0.1), fg=ACCENT(), size=40)
    first_story = (1 if series_parts_recap(part) else 0) + (1 if part.get("cold_open") else 0)
    if (part_no > 1 or solo) and EXTRA.get("shoutout") and i == first_story and 0.2 < lt < 4.2 and t > 4.0:
        a_ = min(1, (lt - 0.2) / 0.3, (4.2 - lt) / 0.3)
        ctx.push_group()
        draw_pill(ctx, f"SHOUT-OUT {EXTRA['shoutout']}", 560, bg=ACCENT(), size=40)
        v = EXTRA.get("votes") or {}
        tot = (v.get("A", 0) + v.get("B", 0))
        if tot:
            win = max(v, key=v.get)
            draw_pill(ctx, f"{round(100 * v[win] / tot)}% OF YOU CHOSE {win}", 640,
                      bg=(0.07, 0.07, 0.1), fg=(1, 1, 1), size=34)
        ctx.pop_group_to_source()
        ctx.paint_with_alpha(max(0, a_))
    rule = sc.get("text")
    if rule and lt > 0.3:
        a_ = ease_out((lt - 0.3) / 0.35)
        ctx.save()
        ctx.translate(0, (1 - a_) * -220)
        ctx.set_source_rgba(0.12, 0.12, 0.15, 0.94)
        rounded(ctx, 50, 190, W - 100, 150, 34)
        ctx.fill()
        ctx.set_source_rgb(0.25, 0.75, 0.45)
        rounded(ctx, 80, 220, 64, 64, 16)
        ctx.fill()
        ctx.set_source_rgb(1, 1, 1)
        ctx.set_line_width(5)
        rounded(ctx, 96, 238, 32, 26, 6)
        ctx.stroke()
        font(ctx, 30)
        ctx.set_source_rgba(1, 1, 1, 0.6)
        ctx.move_to(168, 242)
        ctx.show_text("UNKNOWN NUMBER  \u00b7  now")
        font(ctx, 40)
        ctx.set_source_rgb(1, 1, 1)
        ln = wrap(ctx, rule, W - 260)[:2]
        for k, l in enumerate(ln):
            ctx.move_to(168, 292 + k * 44)
            ctx.show_text(l)
        ctx.restore()
    elif chip_a > 0:
        # heart-rate meter: climbs as the danger does
        bpm = sc["_bpm_prev"] + (sc["_bpm"] - sc["_bpm_prev"]) * ease_out(lt / 1.5)
        beat = (t * bpm / 60) % 1
        pump = 1 + 0.18 * max(0, 1 - beat * 6)
        hx, hy = 92, 222
        ctx.save()
        ctx.set_source_rgba(0.07, 0.07, 0.1, 0.72 * chip_a)
        rounded(ctx, 44, 186, 250, 72, 36)
        ctx.fill()
        ctx.translate(hx, hy)
        ctx.scale(pump, pump)
        red = (1, 0.25, 0.3) if bpm > 120 else (1, 0.45, 0.5)
        ctx.set_source_rgba(*red, chip_a)
        ctx.new_path()
        ctx.move_to(0, 14)
        ctx.curve_to(-30, -6, -18, -30, 0, -14)
        ctx.curve_to(18, -30, 30, -6, 0, 14)
        ctx.close_path()
        ctx.fill()
        ctx.restore()
        font(ctx, 40)
        ctx.set_source_rgba(1, 1, 1, chip_a)
        ctx.move_to(132, 236)
        ctx.show_text(f"{int(bpm)}")
        font(ctx, 24)
        ctx.set_source_rgba(1, 1, 1, 0.7 * chip_a)
        ctx.move_to(212, 236)
        ctx.show_text("BPM")
    if sc.get("prompt") and lt > 0.4:
        a = ease_out((lt - 0.4) / 0.35)
        wob = math.sin(lt * 3) * 0.025
        ctx.save()
        ctx.translate(W / 2, 1230)
        ctx.rotate(-0.035 + wob)
        ctx.scale(0.6 + 0.4 * a, 0.6 + 0.4 * a)
        font(ctx, 50)
        q = sc["prompt"].upper()
        tw = ctx.text_extents(q)[4]
        bw = max(tw + 80, 420)
        ctx.set_source_rgba(0, 0, 0, 0.35)
        rounded(ctx, -bw / 2 + 8, -52 + 10, bw, 128, 30)
        ctx.fill()
        ctx.set_source_rgb(1, 1, 1)
        rounded(ctx, -bw / 2, -52, bw, 128, 30)
        ctx.fill()
        ctx.new_path()
        ctx.move_to(-30, 76)
        ctx.line_to(10, 76)
        ctx.line_to(-40, 110)
        ctx.close_path()
        ctx.fill()
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.move_to(-tw / 2, 40)
        ctx.show_text(q)
        font(ctx, 28)
        lab = "COMMENT BELOW"
        lw = ctx.text_extents(lab)[4]
        ctx.set_source_rgb(*ACCENT())
        rounded(ctx, -lw / 2 - 18, -88, lw + 36, 48, 24)
        ctx.fill()
        ctx.set_source_rgb(0.08, 0.08, 0.1)
        ctx.move_to(-lw / 2, -54)
        ctx.show_text(lab)
        ctx.restore()


# ---------- main ----------
SWIVEL = {"jade": -290, "marco": 290}
NIGHT_SETS = ("subway", "diner", "apartment", "rooftop")


def target_yaw(sc):
    sw = THEME.get("swivel", SWIVEL)
    if sc.get("choice"):
        return 0
    spk = sc.get("speaker", "narrator")
    if SOLO[0] and "look" not in sc:  # turn toward the spot this person fills in this set
        slot = next((k for k, v in sc.get("_seat", {}).items() if v == spk), spk)
        yaw = {"jade": -290, "marco": 290, "nia": 330, "dealer": -40, "maya": -290, "dez": 290}
        if slot in yaw and slot in sc.get("cast", {}) or spk in sc.get("cast", {}):
            return yaw.get(slot, sw.get(spk, 0))
    if spk in sw and "look" not in sc:
        return sw[spk]
    return (sc.get("look", 0) or 0) * 300


def _old_target_yaw(sc):
    """Turn your head toward whoever is talking; look ahead (or where the scene says) otherwise."""
    if sc.get("choice"):
        return 0
    spk = sc.get("speaker", "narrator")
    if spk in SWIVEL and "look" not in sc:
        return SWIVEL[spk]
    return (sc.get("look", 0) or 0) * 300


def build_scenes(part, branch):
    scenes = []
    if "opening" in part:
        if branch not in ("A", "B"):
            sys.exit("This part has branch openings: pass --branch A or --branch B")
        scenes += [dict(s) for s in part["opening"][branch]]
    scenes += [dict(s) for s in part["main"]]
    if part.get("choice"):
        last = dict(scenes[-1])
        last.update({"choice": part["choice"], "dur": CHOICE_MIN, "hook": False, "shake": 0, "sfx": None,
                     "choice_lines": part.get("choice_lines"), "say": "", "speaker": "narrator",
                     "choice_title": part.get("choice_title"), "paper_title": part.get("paper_title"),
                     "choice_stakes": part.get("choice_stakes"), "prompt": None, "drop": False,
                     "flashforward": False, "card": None, "blink": False, "zoom": 0, "dutch": 0,
                     "mood": "calm"})
        scenes.append(last)
    return scenes


def word_times(text, vo_len, start):
    words = text.split()
    if not words:
        return [], []
    weights = np.array([len(w) + 2 for w in words], dtype=float)
    cum = np.concatenate([[0], np.cumsum(weights)[:-1]]) / weights.sum()
    return words, list(start + cum * vo_len * 0.95)


EXTRA = {}
SOLO = [False]
# Sets were drawn for one cast; these let the recurring duo stand in the same spots.
SEATS = {"river": {"jade": "maya", "marco": "dez"}, "rock": {"jade": "maya", "marco": "dez"},
         "cave": {"jade": "maya", "marco": "dez"}, "bank": {"jade": "maya", "marco": "dez"},
         "subway": {"nia": "dez"}, "diner": {"nia": "dez"}, "apartment": {"nia": "maya"},
         "rooftop": {"nia": "dez"}}


def render(series_path, part_no, branch, out, extra=None):
    """extra: {"shoutout": "@name", "votes": {"A": n, "B": n}} from the last part's comments."""
    EXTRA.clear()
    EXTRA.update(extra or {})
    series = json.load(open(series_path))
    part = next(p for p in series["parts"] if p["part"] == part_no)
    scenes = build_scenes(part, branch)
    recap = (part.get("recap") or {}).get(branch or "", "")
    if recap and scenes:
        first = scenes[0]
        keep = {k: v for k, v in first.items() if k in ("set", "cast", "era", "floor", "lights", "view",
                                                       "behind", "doors", "screen", "countdown", "flashlight")}
        scenes.insert(0, dict(keep, say=recap, speaker="narrator", mood="tense", recap=True, dist=0.15))
    if part.get("cold_open") and scenes:
        scenes.insert(0, dict(part["cold_open"]))
    prev = next((p for p in series["parts"] if p["part"] == part_no - 1), None)
    winner_text = prev["choice"][branch] if (prev and branch and prev.get("choice")) else ""
    hook = part.get("hook", "").replace("{winner_text}", winner_text).replace("{winner}", branch or "").strip()
    heading = part.get("pov") or series.get("pov", "")
    SOLO[0] = series.get("format") == "standalone"
    if SOLO[0]:
        hook = ""
        for sc in scenes:
            seat = dict(SEATS.get(sc.get("set"), {}), **sc.get("seat", {}))
            sc["_seat"] = seat
            sc["cast"] = dict(sc.get("cast", {}))
            for slot, real in seat.items():
                if real in sc["cast"] and slot not in sc["cast"]:
                    sc["cast"][slot] = sc["cast"][real]
    if part_no == 1:
        hook = ""  # Part 1 opens on the heading alone
    THEME.clear()
    THEME.update(series.get("theme", {}))
    global FONT
    FONT = THEME.get("font", "Poppins")
    A.VOICES["narrator"] = [tuple(v) for v in THEME["voices"]["narrator"]] if "narrator" in THEME.get("voices", {}) \
        else [(series.get("narrator_voice", "af_heart"), 1.0)]
    for who, mixv in THEME.get("voices", {}).items():
        A.VOICES[who] = [tuple(v) for v in mixv]

    BPM = {"calm": 84, "tense": 108, "dramatic": 118, "panic": 142}
    for sc in scenes:
        b = BPM.get(sc.get("mood"), 96)
        b += 12 if sc.get("lights") in ("emergency", "flicker", "off") else 0
        b += 18 if sc.get("drop") else 0
        b += int((sc.get("shake") or 0) * 20)
        sc["_bpm"] = min(178, b)

    # voice lines decide the timing
    vo_clips, starts, durs, acc = [], [], [], 0.0
    choice_index = None
    TAIL = {"panic": 0.12, "tense": 0.25, "calm": 0.35, "dramatic": 0.55}
    for i, sc in enumerate(scenes):
        spk = sc.get("speaker", "narrator")
        mood = sc.get("mood") or ("panic" if (sc.get("shake") or 0) >= 0.6 else
                                  "tense" if sc.get("dist", 0.5) > 0.35 else "calm")
        lead = 0.25 if i == 0 else 0.08
        if sc.get("choice"):
            choice_index = i
            cl = sc.get("choice_lines") or {"intro": "So... what do you do?",
                                            "A": "Option A... " + sc["choice"]["A"] + ".",
                                            "B": "Or option B... " + sc["choice"]["B"] + ".",
                                            "outro": "Comment A, or B."}
            segs, t0, pieces = {}, lead, []
            for key, gap in (("intro", 0.3), ("A", 0.3), ("B", 0.35), ("outro", 0.0)):
                if not cl.get(key):
                    segs[key] = (t0, t0)
                    continue
                c, _, _ = A.speak(cl[key], "narrator", "tense")
                segs[key] = (t0, t0 + len(c) / A.SR)
                pieces += [c, np.zeros(int(gap * A.SR), np.float32)]
                t0 += len(c) / A.SR + gap
            clip = np.concatenate(pieces)
            sc["_segs"] = segs
            sc["_words"], sc["_times"], sc["_env"] = [], [], None
            d = max(CHOICE_MIN, lead + len(clip) / A.SR + 1.2)
        else:
            if sc.get("say"):
                sc["_emph"] = {w.strip("*.,!?\"'").lower() for w in sc["say"].split() if w.startswith("*") or w.rstrip(".,!?").endswith("*")}
                clip, words, times = A.speak(sc["say"].replace("*", ""), spk, mood)
            else:
                clip, words, times = np.zeros(1, np.float32), [], []
            sc["_words"], sc["_times"] = words, [lead + x for x in times]
            sc["_env"] = A.envelope(clip, FPS) if spk != "narrator" else None
            d = max(1.4 if sc.get("say") else sc.get("dur", 1.4), lead + len(clip) / A.SR + TAIL.get(mood, 0.25))
        sc["_vo_start"] = lead
        starts.append(acc)
        durs.append(d)
        vo_clips.append((acc + lead, clip))
        acc += d
    total = acc
    track = A.mix(total, scenes, starts, durs, vo_clips, choice_index,
                  tick=THEME.get("choice_style") == "contract")
    tmp_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    sf.write(tmp_wav, track, A.SR)

    nframes = int(total * FPS)
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", tmp_wav, "-map", "0:v", "-map", "1:a", "-t", f"{total:.2f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
           "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", out]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(surf)
    vign = make_vignette()
    rnd = random.Random(42)

    for f in range(nframes):
        t = f / FPS
        i = max(k for k, st in enumerate(starts) if st <= t + 1e-9)
        sc, lt = scenes[i], t - starts[i]
        talk = {}
        spk = sc.get("speaker", "narrator")
        if sc["_env"] is not None:
            k = int((lt - sc["_vo_start"]) * FPS)
            if 0 <= k < len(sc["_env"]):
                talk[spk] = float(sc["_env"][k])
        sc["_talk"] = talk
        sc["_lt"], sc["_lt_frac"] = lt, lt / durs[i]
        # ---- first-person camera ----
        dist = sc.get("dist", 0.5 if sc["set"] in ("rock",) else 0.2)
        look_now = target_yaw(sc)
        look_prev = target_yaw(scenes[i - 1]) if i > 0 else look_now
        yaw = look_prev + (look_now - look_prev) * ease_out(lt / 0.45)
        yaw += 18 * math.sin(t * 0.8) + 7 * math.sin(t * 2.3)
        bob = (8 + 22 * dist) * math.sin(t * (1.8 + 3 * dist))
        roll = 0.012 * math.sin(t * 0.9) + (0.008 + 0.03 * dist) * math.sin(t * (1.5 + 3 * dist))
        p_now = sc.get("pitch", 0) or 0
        p_prev = (scenes[i - 1].get("pitch", 0) or 0) if i > 0 and scenes[i - 1]["set"] == sc["set"] else p_now
        pitch = p_prev + (p_now - p_prev) * ease_out(lt / 0.6)
        roll += (sc.get("dutch", 0) or 0) * ease_out(lt / 0.5)
        if sc.get("drop") and lt < 1.5:
            k_ = 1 - lt / 1.5
            bob += 150 * k_ * math.sin(lt * 38)
            roll += 0.035 * k_ * math.sin(lt * 31)
        sh = sc.get("shake", 0) or 0
        if sh:
            yaw += rnd.uniform(-1, 1) * 18 * sh
            bob += rnd.uniform(-1, 1) * 14 * sh
            roll += rnd.uniform(-1, 1) * 0.012 * sh
        sc["_cam"] = {"yaw": yaw, "bob": bob}
        ctx.save()
        z = 1.08 + 0.05 * (1 - ease_out(lt / 0.3)) + 0.03 * (lt / durs[i])
        zf = min(1, lt / max(0.5, durs[i] * 0.8))
        z += (sc.get("zoom", 0) or 0) * zf * zf * (3 - 2 * zf)
        ctx.translate(W / 2, H / 2)
        ctx.rotate(roll)
        ctx.scale(z, z)
        ctx.translate(-W / 2, -H / 2)
        if sc["set"] != "river":
            ctx.translate(-yaw * 0.35, bob * 0.5 + pitch * 620)
        ctx.set_source_rgb(0, 0, 0)
        ctx.paint()
        SETS[sc["set"]](ctx, sc, t)
        ctx.restore()
        if sc.get("wake"):
            op = ease_out(lt / 0.9)
            if 1.15 < lt < 1.45:
                op = 1 - math.sin((lt - 1.15) / 0.3 * math.pi) * 0.9
            eyelids(ctx, op)
        if sc.get("flashlight"):
            fx = W / 2 + math.sin(t * 1.3) * 60 - yaw * 0.15
            fy = 1080 + math.sin(t * 1.7) * 40
            g = cairo.RadialGradient(fx, fy, 260, fx, fy, 900)
            g.add_color_stop_rgba(0, 0, 0, 0, 0)
            g.add_color_stop_rgba(1, 0, 0, 0.02, 0.85)
            ctx.set_source(g)
            ctx.paint()
            soft_circle(ctx, fx, fy, 260, (1, 0.97, 0.85), 0.10)
        if sc.get("blink") and lt < 0.7:
            eyelids(ctx, min(1, abs(lt - 0.3) / 0.3))
        # grade: colder and darker as danger rises
        danger = sc.get("dist", 0.6 if sc["set"] in ("rock", "cave") else 0.1)
        gr = THEME.get("grade", (0.02, 0.06, 0.18))
        ctx.set_source_rgba(*gr, 0.22 * danger)
        ctx.paint()
        ctx.set_source_surface(vign, 0, 0)
        ctx.paint()
        if sc.get("sfx") == "snap" and lt < 0.12:
            ctx.set_source_rgba(1, 1, 1, 0.8 * (1 - lt / 0.12))
            ctx.paint()

        if sc.get("flashforward"):
            ctx.set_source_rgba(0.35, 0.0, 0.05, 0.28)
            ctx.paint()
            rg = random.Random(f)
            for _ in range(6):
                yy = rg.uniform(0, H)
                ctx.set_source_rgba(1, 1, 1, 0.08)
                ctx.rectangle(0, yy, W, rg.uniform(2, 14))
                ctx.fill()
        if sc.get("card") and lt < 1.4:
            a_ = 1 if lt < 0.9 else 1 - (lt - 0.9) / 0.5
            ctx.set_source_rgba(0, 0, 0, a_)
            ctx.paint()
            font(ctx, 76)
            ctx.set_source_rgba(1, 1, 1, a_)
            e = ctx.text_extents(sc["card"])
            ctx.move_to(W / 2 - e[4] / 2, H / 2)
            ctx.show_text(sc["card"])
        if sc.get("choice"):
            surf.flush()
            draw_choice(ctx, surf, sc, lt, durs[i], part_no)
        else:
            if spk != "narrator":
                speaker_tag(ctx, spk, lt)
            draw_caption(ctx, sc["_words"], sc["_times"], lt, sc.get("_emph", ()))
            if sc.get("endcard"):
                draw_pill(ctx, THEME.get("endcard", "FOLLOW for the next series"), 1290, bg=ACCENT(), size=58)
        if THEME.get("ui") == 2:
            sc["_bpm_prev"] = scenes[i - 1]["_bpm"] if i > 0 else 80
            draw_ui2(ctx, series, part, part_no, t, total, sc, lt, heading, hook, i)
            surf.flush()
            ff.stdin.write(bytes(surf.get_data()))
            continue
        draw_pill(ctx, f"PART {part_no}" + (" (FINALE)" if part.get("final") else ""), 210,
                  bg=(0.07, 0.07, 0.1), fg=(1, 1, 1), size=42)
        if not sc.get("choice"):
            font(ctx, 62)
            for k, ln in enumerate(wrap(ctx, heading, W - 120)[:3]):
                outlined_text(ctx, ln, W / 2, 330 + k * 76, (1, 1, 1), sw=14)
            if hook and i == 0 and lt < 2.8:
                draw_pill(ctx, hook, 560, bg=ACCENT(), size=44)
        surf.flush()
        ff.stdin.write(bytes(surf.get_data()))
    ff.stdin.close()
    ff.wait()
    Path(tmp_wav).unlink(missing_ok=True)
    if ff.returncode:
        sys.exit("ffmpeg failed")
    return total


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("series")
    ap.add_argument("--part", type=int, required=True)
    ap.add_argument("--branch", choices=["A", "B"])
    ap.add_argument("--out")
    a = ap.parse_args()
    out = a.out or f"out/part{a.part}{a.branch or ''}.mp4"
    secs = render(a.series, a.part, a.branch, out)
    print(f"wrote {out} ({secs:.1f}s)")
