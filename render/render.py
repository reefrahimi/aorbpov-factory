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
    ctx.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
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
    for i, (name, (x, y, s)) in enumerate(order):
        c = sc.get("cast", {}).get(name, {})
        P.draw_person(ctx, x, y, s, P.CAST[name], c.get("expr", "calm"), c.get("pose", "stand"),
                      t, talk.get(name, 0.0), c.get("prop"), seed=1.7 * (i + 1))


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
        ctx.save()
        ctx.translate(-cam["yaw"], cam["bob"] * 0.6)
        draw_cast(ctx, sc, {"jade": (150, 1980, 1.4), "marco": (930, 2000, 1.45)}, t, talk)
        ctx.restore()
        wl = 1360 + cam["bob"] * 2.5
        ctx.set_source(vgrad(wl - 40, H, (0.2, 0.6, 0.85), (0.05, 0.25, 0.5)))
        ctx.new_path()
        ctx.move_to(-50, wl)
        for x in range(-50, W + 90, 40):
            ctx.line_to(x, wl + 22 * math.sin(x / 90 + t * 5) + 10 * math.sin(x / 33 - t * 7))
        ctx.line_to(W + 50, H + 50)
        ctx.line_to(-50, H + 50)
        ctx.close_path()
        ctx.fill()
        for i in range(16):
            p = (t * 1.8 + i / 16) % 1
            soft_circle(ctx, (i * 97 + t * 40) % W, wl - p * 80, 30, (1, 1, 1), 0.7 * (1 - p))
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


def set_rock(ctx, sc, t):
    horizon, edge = 760, 1120
    sky(ctx, horizon, t, top="#6aa9d6", bottom="#e3f2fb")
    mountains(ctx, horizon, [("#a3c4d3", 80, 150, 1.1, 160), ("#78ab95", 60, 110, 2.3, 80)])
    ctx.set_source(vgrad(horizon, edge, "#8ab99f", "#b4d4c3"))
    ctx.rectangle(0, horizon, W, edge - horizon)
    ctx.fill()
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
    ctx.rectangle(0, edge, W, H - edge)
    ctx.fill()
    ctx.set_source_rgba(1, 1, 1, 0.95)
    ctx.rectangle(0, edge - 4, W, 14)
    ctx.fill()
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
    for i in range(12):
        p = (t * 2 + i / 12) % 1
        soft_circle(ctx, 170 + i * 68, 1800 - p * 100, 30 + p * 20, (1, 1, 1), 0.8 * (1 - p))
    draw_cast(ctx, sc, {"jade": (150, 1760, 1.45), "marco": (930, 1750, 1.5)}, t, sc["_talk"])
    pov_foreground(ctx, sc, t, ("#6d737e", "#454a53"))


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


SETS = {"river": set_river, "rock": set_rock, "cave": set_cave, "bank": set_bank}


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


def draw_caption(ctx, words, times, lt):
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
    total = ctx.text_extents(line)[4]
    x = W / 2 - total / 2
    y = 790
    for j, w in enumerate(chunk):
        wi = chunk_start + j
        if wi > idx:
            break
        adv = ctx.text_extents(w + " ")[4]
        wcx = x + ctx.text_extents(w)[4] / 2
        ctx.save()
        if wi == idx:
            ctx.translate(wcx, y)
            ctx.scale(pop, pop)
            ctx.translate(-wcx, -y)
        color = (1, 0.86, 0.2) if wi == idx else (1, 1, 1)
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
    label = name.upper()
    font(ctx, 40)
    tw = ctx.text_extents(label)[4]
    col = P.rgb(P.CAST[name]["top"])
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
    blur_backdrop(ctx, surf)
    segs = sc["_segs"]
    # title pops in letter group by group
    a = ease_out(lt / 0.35)
    ctx.save()
    ctx.translate(W / 2, 455)
    ctx.scale(0.7 + 0.3 * a, 0.7 + 0.3 * a)
    ctx.translate(-W / 2, -455)
    font(ctx, 92)
    outlined_text(ctx, "WHAT DO YOU DO?", W / 2, 470, (1, 1, 1), sw=18)
    ctx.restore()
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
        msg = f"Most votes decides Part {part_no + 1}"
        e = ctx.text_extents(msg)
        ctx.move_to(W / 2 - e[4] / 2, 1730)
        ctx.show_text(msg)


# ---------- main ----------
SWIVEL = {"jade": -290, "marco": 290}


def target_yaw(sc):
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


def render(series_path, part_no, branch, out):
    series = json.load(open(series_path))
    part = next(p for p in series["parts"] if p["part"] == part_no)
    scenes = build_scenes(part, branch)
    prev = next((p for p in series["parts"] if p["part"] == part_no - 1), None)
    winner_text = prev["choice"][branch] if (prev and branch and prev.get("choice")) else ""
    hook = part.get("hook", "").replace("{winner_text}", winner_text).replace("{winner}", branch or "").strip()
    heading = series.get("pov", "")
    if part_no == 1:
        hook = ""  # Part 1 opens on the heading alone
    narrator = series.get("narrator_voice", "af_heart")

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
                clip, words, times = A.speak(sc["say"], spk, mood)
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
    track = A.mix(total, scenes, starts, durs, vo_clips, choice_index)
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
        # ---- first-person camera ----
        dist = sc.get("dist", 0.5 if sc["set"] in ("rock",) else 0.2)
        look_now = target_yaw(sc)
        look_prev = target_yaw(scenes[i - 1]) if i > 0 else look_now
        yaw = look_prev + (look_now - look_prev) * ease_out(lt / 0.45)
        yaw += 18 * math.sin(t * 0.8) + 7 * math.sin(t * 2.3)
        bob = (8 + 22 * dist) * math.sin(t * (1.8 + 3 * dist))
        roll = 0.012 * math.sin(t * 0.9) + (0.008 + 0.03 * dist) * math.sin(t * (1.5 + 3 * dist))
        sh = sc.get("shake", 0) or 0
        if sh:
            yaw += rnd.uniform(-1, 1) * 18 * sh
            bob += rnd.uniform(-1, 1) * 14 * sh
            roll += rnd.uniform(-1, 1) * 0.012 * sh
        sc["_cam"] = {"yaw": yaw, "bob": bob}
        ctx.save()
        z = 1.08 + 0.05 * (1 - ease_out(lt / 0.3)) + 0.03 * (lt / durs[i])
        ctx.translate(W / 2, H / 2)
        ctx.rotate(roll)
        ctx.scale(z, z)
        ctx.translate(-W / 2, -H / 2)
        if sc["set"] != "river":
            ctx.translate(-yaw * 0.35, bob * 0.5)
        ctx.set_source_rgb(0, 0, 0)
        ctx.paint()
        SETS[sc["set"]](ctx, sc, t)
        ctx.restore()
        if sc.get("wake"):
            op = ease_out(lt / 0.9)
            if 1.15 < lt < 1.45:
                op = 1 - math.sin((lt - 1.15) / 0.3 * math.pi) * 0.9
            eyelids(ctx, op)
        # grade: colder and darker as danger rises
        danger = sc.get("dist", 0.6 if sc["set"] in ("rock", "cave") else 0.1)
        ctx.set_source_rgba(0.02, 0.06, 0.18, 0.22 * danger)
        ctx.paint()
        ctx.set_source_surface(vign, 0, 0)
        ctx.paint()
        if sc.get("sfx") == "snap" and lt < 0.12:
            ctx.set_source_rgba(1, 1, 1, 0.8 * (1 - lt / 0.12))
            ctx.paint()

        if sc.get("choice"):
            surf.flush()
            draw_choice(ctx, surf, sc, lt, durs[i], part_no)
        else:
            if spk != "narrator":
                speaker_tag(ctx, spk, lt)
            draw_caption(ctx, sc["_words"], sc["_times"], lt)
            if sc.get("endcard"):
                draw_pill(ctx, "FOLLOW for the next series", 1290, bg=(1, 0.86, 0.2), size=58)
        draw_pill(ctx, f"PART {part_no}" + (" (FINALE)" if part.get("final") else ""), 210,
                  bg=(0.07, 0.07, 0.1), fg=(1, 1, 1), size=42)
        if not sc.get("choice"):
            font(ctx, 62)
            for k, ln in enumerate(wrap(ctx, heading, W - 120)[:3]):
                outlined_text(ctx, ln, W / 2, 330 + k * 76, (1, 1, 1), sw=14)
            if hook and i == 0 and lt < 2.8:
                draw_pill(ctx, hook, 560, bg=(1, 0.86, 0.2), size=44)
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
