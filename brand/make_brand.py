"""Channel banners (2560x1440, text inside YouTube's 1546x423 safe area) and avatars (800x800)."""
import math, random, sys
from pathlib import Path
import cairocffi as cairo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "render"))
import person as P  # noqa: E402

BW, BH = 2560, 1440
SAFE = (507, 508, 1546, 423)  # x, y, w, h visible on every device


def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def grad(y0, y1, c0, c1):
    g = cairo.LinearGradient(0, y0, 0, y1)
    g.add_color_stop_rgb(0, *rgb(c0))
    g.add_color_stop_rgb(1, *rgb(c1))
    return g


def soft(ctx, x, y, r, col, a):
    g = cairo.RadialGradient(x, y, 0, x, y, r)
    g.add_color_stop_rgba(0, *col, a)
    g.add_color_stop_rgba(1, *col, 0)
    ctx.set_source(g)
    ctx.new_path()
    ctx.arc(x, y, r, 0, 2 * math.pi)
    ctx.fill()


def text(ctx, s, cx, y, size, fill, stroke=(0, 0, 0), sw=0, weight=cairo.FONT_WEIGHT_BOLD):
    ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, weight)
    ctx.set_font_size(size)
    w = ctx.text_extents(s)[4]
    ctx.new_path()
    ctx.move_to(cx - w / 2, y)
    ctx.text_path(s)
    if sw:
        ctx.set_source_rgb(*stroke)
        ctx.set_line_width(sw)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.stroke_preserve()
    ctx.set_source_rgb(*fill)
    ctx.fill()


def pill(ctx, s, cx, y, size, bg, fg):
    ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(size)
    w = ctx.text_extents(s)[4]
    pad, h = size * 0.7, size * 1.6
    x0 = cx - w / 2 - pad
    r = h / 2
    ctx.new_path()
    ctx.arc(x0 + r, y - size * 1.1 + r, r, math.pi / 2, 1.5 * math.pi)
    ctx.arc(x0 + w + 2 * pad - r, y - size * 1.1 + r, r, -math.pi / 2, math.pi / 2)
    ctx.close_path()
    ctx.set_source_rgb(*bg)
    ctx.fill()
    ctx.set_source_rgb(*fg)
    ctx.move_to(cx - w / 2, y)
    ctx.show_text(s)


def pine(ctx, x, y, h, col):
    ctx.set_source_rgb(*col)
    w = h * 0.42
    for k in range(3):
        top = y - h + k * h * 0.26
        base = y - h * 0.18 + k * h * 0.06 - (2 - k) * h * 0.22
        ww = w * (0.55 + k * 0.25)
        ctx.new_path()
        ctx.move_to(x, top)
        ctx.line_to(x + ww, base)
        ctx.line_to(x - ww, base)
        ctx.close_path()
        ctx.fill()


# ---------- A or B POV ----------
def letter_tile(c, x, y, size, letter, col0, col1):
    r = size * 0.22
    c.set_source_rgba(0, 0, 0, 0.3)
    c.new_path()
    c.arc(x + r + 8, y + r + 14, r, math.pi, 1.5 * math.pi)
    c.arc(x + size - r + 8, y + r + 14, r, 1.5 * math.pi, 2 * math.pi)
    c.arc(x + size - r + 8, y + size - r + 14, r, 0, 0.5 * math.pi)
    c.arc(x + r + 8, y + size - r + 14, r, 0.5 * math.pi, math.pi)
    c.close_path()
    c.fill()
    g = cairo.LinearGradient(x, y, x + size, y + size)
    g.add_color_stop_rgb(0, *rgb(col0))
    g.add_color_stop_rgb(1, *rgb(col1))
    c.set_source(g)
    c.new_path()
    c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.arc(x + size - r, y + r, r, 1.5 * math.pi, 2 * math.pi)
    c.arc(x + size - r, y + size - r, r, 0, 0.5 * math.pi)
    c.arc(x + r, y + size - r, r, 0.5 * math.pi, math.pi)
    c.close_path()
    c.fill_preserve()
    c.set_source_rgb(1, 1, 1)
    c.set_line_width(size * 0.04)
    c.stroke()
    c.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    c.set_font_size(size * 0.72)
    e = c.text_extents(letter)
    c.move_to(x + size / 2 - e[4] / 2 - e[0] / 2, y + size / 2 + e[3] / 2 - size * 0.03)
    c.show_text(letter)


def river_backdrop(c):
    c.set_source(grad(0, 900, "#4fa9e6", "#d6efff"))
    c.paint()
    soft(c, 1900, 360, 700, (1, 0.96, 0.82), 0.6)
    for k, (col, amp, base) in enumerate((("#9fc6d8", 120, 760), ("#7fb3a0", 90, 830), ("#5f9f7c", 60, 900))):
        c.set_source_rgb(*rgb(col))
        c.new_path()
        c.move_to(0, BH)
        for x in range(0, BW + 40, 40):
            c.line_to(x, base - amp * (0.6 * math.sin(x / 260 + k) + 0.4 * math.sin(x / 97 + k * 2)))
        c.line_to(BW, BH)
        c.close_path()
        c.fill()
    for i, x in enumerate(range(-40, BW + 60, 46)):
        pine(c, x, 960, 110 + 50 * abs(math.sin(i * 1.7)), rgb("#3f7d5a"))
    c.set_source(grad(950, BH, "#5fc0ea", "#1561a5"))
    c.rectangle(0, 950, BW, BH - 950)
    c.fill()
    rnd = random.Random(2)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    for i in range(140):
        x, y = rnd.uniform(0, BW), rnd.uniform(970, BH)
        k = (y - 950) / (BH - 950)
        c.set_source_rgba(1, 1, 1, 0.25 + 0.4 * k)
        c.set_line_width(3 + 6 * k)
        c.new_path()
        c.move_to(x - 30 - 60 * k, y)
        c.line_to(x + 30 + 60 * k, y)
        c.stroke()
    for i in range(14):
        soft(c, BW / 2 + rnd.uniform(-500, 500), 940 - rnd.uniform(0, 160), 180, (1, 1, 1), 0.5)


def aorb_banner(path):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, BW, BH)
    c = cairo.Context(s)
    river_backdrop(c)
    # dark band behind the title for contrast
    g = cairo.LinearGradient(0, 480, 0, 960)
    g.add_color_stop_rgba(0, 0.03, 0.05, 0.12, 0)
    g.add_color_stop_rgba(0.5, 0.03, 0.05, 0.12, 0.35)
    g.add_color_stop_rgba(1, 0.03, 0.05, 0.12, 0)
    c.set_source(g)
    c.rectangle(0, 480, BW, 480)
    c.fill()
    size = 220
    cx, top = BW / 2, 560
    letter_tile(c, cx - 610, top, size, "A", "#ff5f6d", "#d92a4a")
    text(c, "or", cx - 285, top + 150, 120, (1, 1, 1), sw=20)
    letter_tile(c, cx - 180, top, size, "B", "#4f8dff", "#2a52d9")
    text(c, "POV", cx + 290, top + 165, 190, (1, 0.84, 0.2), sw=26)
    pill(c, "You decide what happens next", cx, 900, 44, (0.08, 0.08, 0.12), (1, 1, 1))
    s.write_to_png(str(path))


def aorb_avatar(path):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 800)
    c = cairo.Context(s)
    g = cairo.LinearGradient(0, 0, 800, 800)
    g.add_color_stop_rgb(0, *rgb("#ff5f6d"))
    g.add_color_stop_rgb(1, *rgb("#d92a4a"))
    c.set_source(g)
    c.paint()
    g = cairo.LinearGradient(0, 0, 800, 800)
    g.add_color_stop_rgb(0, *rgb("#4f8dff"))
    g.add_color_stop_rgb(1, *rgb("#2a52d9"))
    c.set_source(g)
    c.new_path()
    c.move_to(800, 0)
    c.line_to(800, 800)
    c.line_to(0, 800)
    c.close_path()
    c.fill()
    c.set_source_rgb(1, 1, 1)
    c.set_line_width(14)
    c.new_path()
    c.move_to(800, 0)
    c.line_to(0, 800)
    c.stroke()
    text(c, "A", 270, 380, 300, (1, 1, 1))
    text(c, "B", 540, 640, 300, (1, 1, 1))
    s.write_to_png(str(path))


# ---------- Take the Deal? ----------
def cash_stack(c, x, y, s):
    for i in range(5):
        c.set_source_rgb(*rgb("#2f8f4e" if i % 2 else "#3aa85d"))
        c.rectangle(x, y - i * 18 * s, 180 * s, 16 * s)
        c.fill()
        c.set_source_rgb(*rgb("#d9f2c4"))
        c.rectangle(x + 70 * s, y - i * 18 * s, 40 * s, 16 * s)
        c.fill()


def vault(c, cx, cy, r, spin=0.3):
    g = cairo.RadialGradient(cx - r * 0.3, cy - r * 0.3, r * 0.1, cx, cy, r)
    g.add_color_stop_rgb(0, *rgb("#d9dde3"))
    g.add_color_stop_rgb(1, *rgb("#6b717c"))
    c.set_source(g)
    c.new_path()
    c.arc(cx, cy, r, 0, 2 * math.pi)
    c.fill()
    c.set_source_rgb(*rgb("#3b4049"))
    c.set_line_width(r * 0.06)
    c.new_path()
    c.arc(cx, cy, r * 0.82, 0, 2 * math.pi)
    c.stroke()
    for k in range(6):
        a = spin + k * math.pi / 3
        c.set_line_width(r * 0.08)
        c.set_line_cap(cairo.LINE_CAP_ROUND)
        c.new_path()
        c.move_to(cx + math.cos(a) * r * 0.18, cy + math.sin(a) * r * 0.18)
        c.line_to(cx + math.cos(a) * r * 0.55, cy + math.sin(a) * r * 0.55)
        c.stroke()
    c.set_source_rgb(*rgb("#ffcc3d"))
    c.new_path()
    c.arc(cx, cy, r * 0.17, 0, 2 * math.pi)
    c.fill()


def deal_banner(path):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, BW, BH)
    c = cairo.Context(s)
    c.set_source(grad(0, BH, "#141a33", "#05070f"))
    c.paint()
    soft(c, BW / 2, 720, 1100, (1, 0.78, 0.25), 0.18)
    rnd = random.Random(5)
    for i in range(40):
        soft(c, rnd.uniform(0, BW), rnd.uniform(0, BH), rnd.uniform(4, 14), (1, 0.85, 0.4), rnd.uniform(0.3, 0.9))
    vault(c, 330, 720, 250)
    for k, (x, y) in enumerate(((2120, 820), (2300, 860), (2200, 720), (2380, 750))):
        cash_stack(c, x, y, 1.1)
    # red door glow, a nod to the "what's behind it" twist
    c.set_source_rgb(*rgb("#c8323c"))
    c.rectangle(2440, 380, 120, 300)
    c.fill()
    soft(c, 2500, 530, 260, (1, 0.3, 0.3), 0.3)
    text(c, "TAKE THE DEAL?", BW / 2, 760, 160, (1, 0.84, 0.2), stroke=(0.05, 0.05, 0.1), sw=24)
    text(c, "One offer. Two choices. You vote.", BW / 2, 870, 58, (1, 1, 1))
    s.write_to_png(str(path))


def deal_avatar(path):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 800)
    c = cairo.Context(s)
    c.set_source(grad(0, 800, "#1a2142", "#05070f"))
    c.paint()
    soft(c, 400, 400, 420, (1, 0.78, 0.25), 0.3)
    vault(c, 400, 400, 270, spin=0.5)
    c.set_source_rgb(*rgb("#ffcc3d"))
    c.new_path()
    c.arc(400, 400, 120, 0, 2 * math.pi)
    c.fill()
    text(c, "?", 400, 470, 190, (0.1, 0.1, 0.15))
    s.write_to_png(str(path))


# ---------- Choose Your Quest ----------
def castle(c, x, base, s, col):
    c.set_source_rgb(*col)
    c.rectangle(x - 160 * s, base - 220 * s, 320 * s, 220 * s)
    c.fill()
    for tx in (-170, 0, 170):
        c.rectangle(x + tx * s - 45 * s, base - 340 * s - (60 * s if tx == 0 else 0), 90 * s, 340 * s + (60 * s if tx == 0 else 0))
        c.fill()
        c.new_path()
        top = base - 340 * s - (60 * s if tx == 0 else 0)
        c.move_to(x + tx * s - 60 * s, top)
        c.line_to(x + tx * s, top - 110 * s)
        c.line_to(x + tx * s + 60 * s, top)
        c.close_path()
        c.fill()
    c.set_source_rgb(1, 0.82, 0.4)
    for wx, wy in ((-170, -260), (170, -260), (0, -330), (-60, -140), (60, -140)):
        c.rectangle(x + wx * s - 10 * s, base + wy * s, 20 * s, 34 * s)
        c.fill()


def sword(c, cx, cy, s, glow=True):
    if glow:
        soft(c, cx, cy, 300 * s, (0.6, 0.85, 1), 0.55)
    c.save()
    c.translate(cx, cy)
    c.rotate(-0.15)
    c.set_source_rgb(*rgb("#e8f1fb"))
    c.new_path()
    c.move_to(0, -300 * s)
    c.line_to(28 * s, -250 * s)
    c.line_to(28 * s, 120 * s)
    c.line_to(-28 * s, 120 * s)
    c.line_to(-28 * s, -250 * s)
    c.close_path()
    c.fill()
    c.set_source_rgb(*rgb("#9fb4c8"))
    c.rectangle(-4 * s, -250 * s, 8 * s, 360 * s)
    c.fill()
    c.set_source_rgb(*rgb("#d4a237"))
    c.rectangle(-110 * s, 120 * s, 220 * s, 34 * s)
    c.fill()
    c.set_source_rgb(*rgb("#5b3a22"))
    c.rectangle(-20 * s, 154 * s, 40 * s, 120 * s)
    c.fill()
    c.set_source_rgb(*rgb("#d4a237"))
    c.new_path()
    c.arc(0, 290 * s, 30 * s, 0, 2 * math.pi)
    c.fill()
    c.restore()


def quest_banner(path):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, BW, BH)
    c = cairo.Context(s)
    c.set_source(grad(0, BH, "#2a1b5e", "#f08a5d"))
    c.paint()
    rnd = random.Random(9)
    for i in range(90):
        soft(c, rnd.uniform(0, BW), rnd.uniform(0, 700), rnd.uniform(2, 6), (1, 1, 1), rnd.uniform(0.4, 1))
    soft(c, 2100, 420, 160, (1, 0.97, 0.85), 0.95)
    for k, (col, amp, base) in enumerate((("#4b3a7a", 150, 980), ("#3a2c63", 110, 1080), ("#2a1f4a", 70, 1200))):
        c.set_source_rgb(*rgb(col))
        c.new_path()
        c.move_to(0, BH)
        for x in range(0, BW + 40, 40):
            c.line_to(x, base - amp * abs(math.sin(x / 300 + k * 1.3)))
        c.line_to(BW, BH)
        c.close_path()
        c.fill()
    castle(c, 2330, 1000, 0.95, rgb("#1e1638"))
    sword(c, 300, 760, 1.2)
    text(c, "CHOOSE YOUR QUEST", BW / 2, 750, 124, (1, 0.9, 0.6), stroke=(0.1, 0.05, 0.2), sw=24)
    text(c, "Your comment decides the next part", BW / 2, 860, 52, (1, 1, 1))
    s.write_to_png(str(path))


def quest_avatar(path):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 800)
    c = cairo.Context(s)
    c.set_source(grad(0, 800, "#3a2785", "#e07a5a"))
    c.paint()
    sword(c, 400, 380, 1.15)
    s.write_to_png(str(path))


if __name__ == "__main__":
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    aorb_banner(out / "aorbpov_banner.png")
    aorb_avatar(out / "aorbpov_avatar.png")
    deal_banner(out / "takethedealpov_banner.png")
    deal_avatar(out / "takethedealpov_avatar.png")
    quest_banner(out / "chooseyourquest_banner.png")
    quest_avatar(out / "chooseyourquest_avatar.png")
    print("done")
