"""Flat-vector human characters drawn with cairo.

draw_person(ctx, x, y, scale, look, expr, pose, t, talk=0.0, prop=None)
  (x, y)  feet position
  look    a dict from CAST (skin, hair style/colour, clothes)
  expr    calm | happy | worried | scared | shocked | determined | sleep
  pose    stand | sit | scared | grip | point | wave
  talk    0..1 mouth opening (from the voice track) for lip-sync
  prop    None | "paddle" | "paddle_broken"
"""
import math
import cairocffi as cairo

OUT = (0.13, 0.10, 0.10)
LW = 4.5


def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def shade(c, k=0.78):
    return tuple(max(0, v * k) for v in c)


def tint(c, k=0.25):
    return tuple(v + (1 - v) * k for v in c)


CAST = {
    "jade": {
        "skin": "#f2c79a", "hair": "#1d1a22", "hair_style": "ponytail",
        "top": "#ffc23a", "top_style": "raincoat", "pants": "#2f3e5c", "shoes": "#f4f4f4",
        "eyes": "#5a3b22", "voice": "af_bella",
    },
    "marco": {
        "skin": "#9a6440", "hair": "#2b1a12", "hair_style": "curly",
        "top": "#21a99a", "top_style": "hoodie", "pants": "#4a4a52", "shoes": "#e8553e",
        "eyes": "#3a2414", "voice": "am_michael",
    },
}

POSES = {  # (shoulder angle deg from straight down, elbow bend deg) for left, right arm
    "stand": ((10, 8), (10, 8)),
    "sit": ((4, 25), (4, 25)),
    "scared": ((150, -115), (150, -115)),
    "grip": ((55, 60), (55, 60)),
    "point": ((15, 10), (105, 0)),
    "wave": ((10, 8), (160, -30)),
}


def path_stroke_fill(ctx, color, outline=True):
    ctx.set_source_rgb(*color)
    if outline:
        ctx.fill_preserve()
        ctx.set_source_rgb(*OUT)
        ctx.set_line_width(LW)
        ctx.stroke()
    else:
        ctx.fill()


def rrect(ctx, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    ctx.close_path()


def limb(ctx, x0, y0, x1, y1, w, color):
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(x0, y0)
    ctx.line_to(x1, y1)
    ctx.set_source_rgb(*OUT)
    ctx.set_line_width(w + LW * 2)
    ctx.stroke()
    ctx.move_to(x0, y0)
    ctx.line_to(x1, y1)
    ctx.set_source_rgb(*color)
    ctx.set_line_width(w)
    ctx.stroke()


def arm(ctx, side, sx, sy, a_sh, a_el, sleeve, skin, wob):
    """side -1 = character's right (screen left), +1 = screen right."""
    a1 = math.radians(a_sh + wob) * side
    ex = sx + math.sin(a1) * 84
    ey = sy + math.cos(a1) * 84
    a2 = a1 + math.radians(a_el) * side
    hx = ex + math.sin(a2) * 78
    hy = ey + math.cos(a2) * 78
    limb(ctx, sx, sy, ex, ey, 40, sleeve)
    limb(ctx, ex, ey, hx, hy, 36, sleeve)
    # cuff + hand
    ctx.arc(hx, hy, 19, 0, 2 * math.pi)
    path_stroke_fill(ctx, skin)
    return hx, hy


def legs(ctx, look, pose):
    pants, shoes = rgb(look["pants"]), rgb(look["shoes"])
    if pose == "sit":
        for s in (-1, 1):
            rrect(ctx, s * 52 - 36, -44, 72, 40, 18)
            path_stroke_fill(ctx, shoes)
            rrect(ctx, s * 46 - 40, -150, 80, 120, 34)
            path_stroke_fill(ctx, pants)
            ctx.new_path()
            ctx.arc(s * 46, -128, 30, 0, 2 * math.pi)
            ctx.set_source_rgb(*tint(pants, 0.12))
            ctx.fill()
        return
    for s in (-1, 1):
        rrect(ctx, s * 36 - 30, -238, 60, 214, 26)
        path_stroke_fill(ctx, pants)
        ctx.save()
        rrect(ctx, s * 36 - 30, -238, 60, 214, 26)
        ctx.clip()
        ctx.set_source_rgb(*shade(pants))
        ctx.rectangle(s * 36 + 8, -238, 30, 220)
        ctx.fill()
        ctx.restore()
        rrect(ctx, s * 40 - 38 + s * 6, -40, 76, 42, 18)
        path_stroke_fill(ctx, shoes)
        ctx.set_source_rgb(*shade(shoes, 0.8))
        ctx.rectangle(s * 40 - 36 + s * 6, -12, 72, 8)
        ctx.fill()


def torso(ctx, look, top_y):
    top = rgb(look["top"])
    ctx.move_to(-80, top_y + 30)
    ctx.curve_to(-82, top_y + 6, -60, top_y, -40, top_y)
    ctx.line_to(40, top_y)
    ctx.curve_to(60, top_y, 82, top_y + 6, 80, top_y + 30)
    ctx.line_to(86, top_y + 200)
    ctx.curve_to(86, top_y + 214, 76, top_y + 218, 64, top_y + 218)
    ctx.line_to(-64, top_y + 218)
    ctx.curve_to(-76, top_y + 218, -86, top_y + 214, -86, top_y + 200)
    ctx.close_path()
    path_stroke_fill(ctx, top)
    ctx.save()
    ctx.move_to(-80, top_y + 30)
    ctx.line_to(80, top_y + 30)
    ctx.line_to(86, top_y + 218)
    ctx.line_to(-86, top_y + 218)
    ctx.close_path()
    ctx.clip()
    ctx.set_source_rgb(*shade(top))
    ctx.rectangle(34, top_y, 60, 230)
    ctx.fill()
    ctx.restore()
    ctx.set_source_rgb(*OUT)
    ctx.set_line_width(3)
    if look["top_style"] == "raincoat":
        ctx.move_to(0, top_y + 18)
        ctx.line_to(0, top_y + 214)
        ctx.stroke()
        for i in range(3):
            ctx.arc(-14, top_y + 60 + i * 50, 5, 0, 2 * math.pi)
            ctx.fill()
        # collar
        ctx.move_to(-38, top_y)
        ctx.line_to(0, top_y + 34)
        ctx.line_to(38, top_y)
        ctx.set_line_width(LW)
        ctx.stroke()
    else:
        # hoodie pocket + strings
        rrect(ctx, -52, top_y + 120, 104, 58, 14)
        ctx.set_source_rgb(*shade(top, 0.88))
        ctx.fill_preserve()
        ctx.set_source_rgb(*OUT)
        ctx.stroke()
        for s in (-1, 1):
            ctx.move_to(s * 14, top_y + 14)
            ctx.line_to(s * 16, top_y + 70)
            ctx.set_source_rgb(0.95, 0.95, 0.95)
            ctx.set_line_width(5)
            ctx.stroke()


def head_shape(ctx, cx, cy):
    ctx.move_to(cx - 74, cy - 20)
    ctx.curve_to(cx - 76, cy - 110, cx + 76, cy - 110, cx + 74, cy - 20)
    ctx.curve_to(cx + 72, cy + 40, cx + 40, cy + 82, cx, cy + 86)
    ctx.curve_to(cx - 40, cy + 82, cx - 72, cy + 40, cx - 74, cy - 20)
    ctx.close_path()


def hair_back(ctx, look, cx, cy, t):
    hair = rgb(look["hair"])
    if look["hair_style"] == "ponytail":
        sw = math.sin(t * 3.1) * 8
        ctx.move_to(cx + 50, cy - 70)
        ctx.curve_to(cx + 150 + sw, cy - 80, cx + 140 + sw, cy + 40, cx + 110 + sw * 1.5, cy + 110)
        ctx.curve_to(cx + 100, cy + 50, cx + 90, cy - 10, cx + 40, cy - 30)
        ctx.close_path()
        path_stroke_fill(ctx, hair)
        ctx.new_path()
        ctx.arc(cx + 0, cy - 12, 84, math.pi * 0.95, math.pi * 2.05)
        path_stroke_fill(ctx, hair, outline=False)
    else:
        ctx.new_path()
        ctx.arc(cx, cy - 22, 86, math.pi * 0.9, math.pi * 2.1)
        path_stroke_fill(ctx, hair)


def hair_front(ctx, look, cx, cy):
    hair = rgb(look["hair"])
    if look["hair_style"] == "ponytail":
        ctx.move_to(cx - 78, cy - 10)
        ctx.curve_to(cx - 82, cy - 120, cx + 70, cy - 130, cx + 80, cy - 30)
        ctx.curve_to(cx + 40, cy - 70, cx - 10, cy - 60, cx - 30, cy - 80)
        ctx.curve_to(cx - 40, cy - 50, cx - 60, cy - 40, cx - 78, cy - 10)
        ctx.close_path()
        path_stroke_fill(ctx, hair)
        ctx.set_source_rgba(1, 1, 1, 0.18)
        ctx.set_line_width(7)
        ctx.arc(cx - 6, cy - 40, 62, math.pi * 1.2, math.pi * 1.55)
        ctx.stroke()
    else:
        blobs = [(-62, -46, 28), (-40, -78, 32), (-6, -92, 34), (30, -86, 32), (60, -58, 30),
                 (72, -24, 22), (-74, -14, 20), (12, -66, 26), (-24, -58, 24)]
        for dx, dy, r in blobs:
            ctx.new_path()
            ctx.arc(cx + dx, cy + dy, r, 0, 2 * math.pi)
            path_stroke_fill(ctx, hair)
        for dx, dy, r in blobs:
            ctx.new_path()
            ctx.arc(cx + dx, cy + dy, r - LW, 0, 2 * math.pi)
            ctx.set_source_rgb(*hair)
            ctx.fill()
        ctx.set_source_rgba(1, 1, 1, 0.14)
        for dx, dy, r in blobs[:5]:
            ctx.new_path()
            ctx.arc(cx + dx - 6, cy + dy - 8, r * 0.35, 0, 2 * math.pi)
            ctx.fill()


BROWS = {  # (inner y offset, outer y offset, raise)
    "calm": (0, 0, 0), "happy": (-4, 2, -8), "worried": (-14, 6, -6), "scared": (-16, 4, -14),
    "shocked": (-6, -6, -20), "determined": (10, -8, 2), "sleep": (2, 2, 4),
}


def face(ctx, look, expr, cx, cy, t, talk, seed):
    skin = rgb(look["skin"])
    eye_c = rgb(look["eyes"])
    blink = ((t + seed) % 4.1) < 0.11 or expr == "sleep"
    wide = expr in ("scared", "shocked")
    ex_y = cy - 6
    for s in (-1, 1):
        ex = cx + s * 32
        if blink:
            ctx.set_source_rgb(*OUT)
            ctx.set_line_width(5)
            ctx.new_path()
            ctx.arc(ex, ex_y - 4, 15, 0.2 * math.pi, 0.8 * math.pi)
            ctx.stroke()
        else:
            ew, eh = (21, 20) if wide else (19, 15)
            ctx.save()
            ctx.translate(ex, ex_y)
            ctx.scale(ew, eh)
            ctx.new_path()
            ctx.arc(0, 0, 1, 0, 2 * math.pi)
            ctx.restore()
            ctx.set_source_rgb(1, 1, 1)
            ctx.fill_preserve()
            ctx.save()
            ctx.clip()
            look_x = math.sin(t * 0.7 + seed) * 3
            ir = 8 if wide else 11
            ctx.set_source_rgb(*eye_c)
            ctx.arc(ex + look_x, ex_y + 1, ir, 0, 2 * math.pi)
            ctx.fill()
            ctx.set_source_rgb(0.05, 0.04, 0.04)
            ctx.arc(ex + look_x, ex_y + 1, ir * 0.5, 0, 2 * math.pi)
            ctx.fill()
            ctx.set_source_rgb(1, 1, 1)
            ctx.arc(ex + look_x + 3, ex_y - 3, 3.2, 0, 2 * math.pi)
            ctx.fill()
            # upper lid
            ctx.set_source_rgb(*shade(skin, 0.85))
            if expr in ("determined",):
                ctx.rectangle(ex - 25, ex_y - 25, 50, 15)
                ctx.fill()
            ctx.restore()
            ctx.set_source_rgb(*OUT)
            ctx.set_line_width(4)
            ctx.save()
            ctx.translate(ex, ex_y)
            ctx.scale(ew, eh)
            ctx.new_path()
            ctx.arc(0, 0, 1, math.pi * 1.05, math.pi * 1.95)
            ctx.restore()
            ctx.stroke()
        # brow
        inner, outer, rise = BROWS.get(expr, BROWS["calm"])
        by = ex_y - 30 + rise
        ctx.set_source_rgb(*rgb(look["hair"]))
        ctx.set_line_width(8)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.new_path()
        ctx.move_to(cx + s * 16, by + inner)
        ctx.line_to(cx + s * 48, by + outer)
        ctx.stroke()
    # nose
    ctx.set_source_rgb(*shade(skin, 0.72))
    ctx.set_line_width(4)
    ctx.new_path()
    ctx.move_to(cx + 2, cy + 6)
    ctx.curve_to(cx + 10, cy + 22, cx + 6, cy + 28, cx - 4, cy + 28)
    ctx.stroke()
    # blush
    ctx.set_source_rgba(0.95, 0.4, 0.4, 0.25)
    for s in (-1, 1):
        ctx.new_path()
        ctx.arc(cx + s * 44, cy + 22, 13, 0, 2 * math.pi)
        ctx.fill()
    mouth(ctx, expr, cx, cy + 46, t, talk)


def mouth(ctx, expr, mx, my, t, talk):
    open_amt = talk
    if expr == "scared":
        open_amt = max(open_amt, 0.55 + 0.1 * math.sin(t * 20))
    if expr == "shocked":
        open_amt = max(open_amt, 0.85)
    if open_amt > 0.08:
        w = 22 if expr in ("scared", "shocked") else 26
        h = 6 + 24 * open_amt
        ctx.new_path()
        ctx.save()
        ctx.translate(mx, my)
        ctx.scale(w, h)
        ctx.arc(0, 0, 1, 0, 2 * math.pi)
        ctx.restore()
        ctx.set_source_rgb(0.35, 0.08, 0.1)
        ctx.fill_preserve()
        ctx.save()
        ctx.clip()
        ctx.set_source_rgb(1, 1, 1)
        ctx.rectangle(mx - w, my - h, 2 * w, h * 0.45)
        ctx.fill()
        ctx.set_source_rgb(0.85, 0.35, 0.38)
        ctx.arc(mx, my + h * 0.9, w * 0.7, 0, 2 * math.pi)
        ctx.fill()
        ctx.restore()
        ctx.save()
        ctx.translate(mx, my)
        ctx.scale(w, h)
        ctx.new_path()
        ctx.arc(0, 0, 1, 0, 2 * math.pi)
        ctx.restore()
        ctx.set_source_rgb(*OUT)
        ctx.set_line_width(4)
        ctx.stroke()
        return
    ctx.set_source_rgb(*OUT)
    ctx.set_line_width(5)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.new_path()
    if expr == "happy":
        ctx.arc(mx, my - 14, 22, 0.2 * math.pi, 0.8 * math.pi)
    elif expr in ("worried",):
        ctx.arc(mx, my + 14, 16, 1.25 * math.pi, 1.75 * math.pi)
    elif expr == "determined":
        ctx.move_to(mx - 16, my + 2)
        ctx.line_to(mx + 16, my - 2)
    elif expr == "sleep":
        ctx.arc(mx, my - 2, 8, 0.1 * math.pi, 0.9 * math.pi)
    else:
        ctx.move_to(mx - 14, my)
        ctx.curve_to(mx - 4, my + 5, mx + 4, my + 5, mx + 14, my)
    ctx.stroke()


def paddle(ctx, hx, hy, hx2, hy2, broken, t):
    ang = math.atan2(hy2 - hy, hx2 - hx)
    mx, my = (hx + hx2) / 2, (hy + hy2) / 2
    ctx.save()
    ctx.translate(mx, my)
    ctx.rotate(ang + 0.9)
    length = 150 if broken else 330
    ctx.set_source_rgb(*OUT)
    ctx.set_line_width(22)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(0, -170)
    ctx.line_to(0, -170 + length)
    ctx.stroke()
    ctx.set_source_rgb(0.72, 0.5, 0.28)
    ctx.set_line_width(13)
    ctx.move_to(0, -170)
    ctx.line_to(0, -170 + length)
    ctx.stroke()
    if broken:
        ctx.set_source_rgb(0.95, 0.85, 0.6)
        ctx.move_to(-8, -170 + length)
        for i in range(5):
            ctx.line_to(-8 + i * 4, -170 + length + (12 if i % 2 else 0))
        ctx.fill()
    else:
        rrect(ctx, -30, 120, 60, 110, 26)
        path_stroke_fill(ctx, (0.62, 0.42, 0.22))
    ctx.restore()


def draw_person(ctx, x, y, s, look, expr="calm", pose="stand", t=0.0, talk=0.0, prop=None, seed=0.0):
    ctx.save()
    ctx.translate(x, y)
    ctx.scale(s, s)
    # contact shadow
    ctx.save()
    ctx.scale(1, 0.22)
    g = cairo.RadialGradient(0, 0, 0, 0, 0, 130)
    g.add_color_stop_rgba(0, 0, 0, 0, 0.35)
    g.add_color_stop_rgba(1, 0, 0, 0, 0)
    ctx.set_source(g)
    ctx.arc(0, 0, 130, 0, 2 * math.pi)
    ctx.fill()
    ctx.restore()

    breathe = math.sin(t * 2.2 + seed) * 3
    jitter = math.sin(t * 23 + seed) * 2.5 if expr in ("scared", "shocked") else 0
    if pose == "sit":
        ctx.save()
        ctx.translate(0, 0)
        legs_later = True
        top_y = -330 + breathe
        ctx.restore()
    else:
        legs_later = False
        legs(ctx, look, pose)
        top_y = -438 + breathe
    ctx.translate(jitter, 0)
    skin = rgb(look["skin"])
    sleeve = rgb(look["top"])
    (la, le), (ra, re_) = POSES.get(pose, POSES["stand"])
    wob = math.sin(t * 2 + seed) * 3
    if pose == "scared":
        wob = math.sin(t * 16 + seed) * 4
    # back-arm (screen left) drawn first, so raised hands sit beside the face
    hand_l = arm(ctx, -1, -72, top_y + 26, la, le, sleeve, skin, wob)
    torso(ctx, look, top_y)
    # neck
    rrect(ctx, -22, top_y - 34, 44, 44, 14)
    path_stroke_fill(ctx, shade(skin, 0.9))
    # hood behind head for hoodie
    if look["top_style"] == "hoodie":
        rrect(ctx, -70, top_y - 26, 140, 44, 22)
        path_stroke_fill(ctx, shade(sleeve, 0.9))
    hcx, hcy = 0, top_y - 108
    tilt = 0.12 if expr == "sleep" else math.sin(t * 1.3 + seed) * 0.03
    ctx.save()
    ctx.translate(hcx, hcy + 40)
    ctx.rotate(tilt)
    ctx.translate(-hcx, -(hcy + 40))
    hair_back(ctx, look, hcx, hcy, t + seed)
    # ears
    for sx in (-1, 1):
        ctx.new_path()
        ctx.arc(hcx + sx * 74, hcy + 6, 15, 0, 2 * math.pi)
        path_stroke_fill(ctx, skin)
    head_shape(ctx, hcx, hcy)
    path_stroke_fill(ctx, skin)
    ctx.save()
    head_shape(ctx, hcx, hcy)
    ctx.clip()
    ctx.set_source_rgb(*shade(skin, 0.88))
    ctx.new_path()
    ctx.arc(hcx + 150, hcy + 10, 112, 0, 2 * math.pi)
    ctx.fill()
    ctx.restore()
    face(ctx, look, expr, hcx, hcy, t, talk, seed)
    hair_front(ctx, look, hcx, hcy)
    ctx.restore()
    hand_r = arm(ctx, 1, 72, top_y + 26, ra, re_, sleeve, skin, -wob)
    if legs_later:
        legs(ctx, look, "sit")
    if prop in ("paddle", "paddle_broken"):
        paddle(ctx, hand_l[0], hand_l[1], hand_r[0], hand_r[1], prop == "paddle_broken", t)
    if expr == "sleep":
        ctx.select_font_face("Poppins", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        for i in range(3):
            p = (t * 0.5 + i / 3 + seed) % 1
            ctx.set_font_size(34 + i * 6)
            ctx.set_source_rgba(1, 1, 1, 1 - p)
            ctx.move_to(70 + p * 50, top_y - 200 - p * 110)
            ctx.show_text("z")
    if expr in ("scared", "shocked"):
        p = (t * 1.4 + seed) % 1
        ctx.set_source_rgba(0.65, 0.88, 1, 1 - p)
        sx_, sy_ = hcx + 70, hcy - 60 + p * 50
        ctx.new_path()
        ctx.move_to(sx_, sy_ - 18)
        ctx.curve_to(sx_ + 13, sy_, sx_ + 10, sy_ + 12, sx_, sy_ + 12)
        ctx.curve_to(sx_ - 10, sy_ + 12, sx_ - 13, sy_, sx_, sy_ - 18)
        ctx.fill()
    ctx.restore()
