"""Generate app_icon.ico (Mexican tricolor + tilted PRESS badge) and
flag_header.png (tricolor with left-to-right alpha fade composited on #111827)."""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = os.path.dirname(os.path.abspath(__file__))
GREEN, WHITE, RED = (0, 104, 71), (255, 255, 255), (206, 17, 38)
GOLD = (212, 175, 55)
NAVY = (31, 58, 95)
DARK = (17, 24, 39)  # #111827


def draw_coat_of_arms(px):
    """Stylized Escudo Nacional (Mexican coat of arms) drawn at 4x supersample,
    then downscaled with LANCZOS. Returns a transparent RGBA image px x px:
    bronze eagle in side profile with outstretched feathered wings perched on
    nopal cactus pads over a blue/stone islet, green-gold serpent in beak/talon,
    and a green-and-gold oak/laurel wreath framing the bottom half."""
    import math
    S = px * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = S / 2.0
    u = S / 100.0
    BROWN = (96, 54, 24, 255); BROWN_D = (70, 38, 16, 255); BROWN_L = (132, 86, 42, 255)
    GOLD2 = (212, 175, 55, 255); GREEN2 = (0, 104, 71, 255); GREEN_D = (0, 74, 50, 255)
    BLUE = (86, 138, 186, 255); STONE = (146, 134, 116, 255)
    SERP = (34, 128, 66, 255); SERP_G = (224, 204, 96, 255)

    # --- wreath: bottom-half arc, green left / gold right, with leaf ticks ---
    wx0, wy0, wx1, wy1 = c - 47 * u, c - 38 * u, c + 47 * u, c + 54 * u
    d.arc((wx0, wy0, wx1, wy1), 8, 90, fill=GREEN2, width=int(3 * u))
    d.arc((wx0, wy0, wx1, wy1), 90, 172, fill=GOLD2, width=int(3 * u))
    for i in range(9):
        ang = math.radians(12 + 156 * i / 8.0)
        lx = c + 46 * u * math.cos(ang)
        ly = (wy0 + wy1) / 2 + 46 * u * math.sin(ang)
        col = GREEN2 if ang > math.pi / 2 else GOLD2
        d.ellipse((lx - 3.6 * u, ly - 1.7 * u, lx + 3.6 * u, ly + 1.7 * u), fill=col)

    # --- islet: stone base with blue water line ---
    d.ellipse((c - 27 * u, c + 16 * u, c + 27 * u, c + 33 * u), fill=STONE)
    d.ellipse((c - 27 * u, c + 16 * u, c + 27 * u, c + 26 * u), fill=(168, 156, 136, 255))
    d.arc((c - 31 * u, c + 24 * u, c + 31 * u, c + 42 * u), 0, 180, fill=BLUE, width=int(2.4 * u))

    # --- nopal cactus pads ---
    for dx, dy, rx, ry in [(0, 10, 8, 6), (-8, 4, 6, 5), (8, 3, 6, 5), (-4, -2, 5, 4), (4, -5, 5, 4)]:
        d.ellipse((c + (dx - rx) * u, c + (dy - ry) * u, c + (dx + rx) * u, c + (dy + ry) * u),
                  fill=GREEN2, outline=GREEN_D, width=int(1.2 * u))

    # --- eagle: outstretched layered wings with feather lines ---
    for side in (-1, 1):
        for k, col in enumerate((BROWN_D, BROWN, BROWN_L)):
            r = (50 - k * 11) * u
            if side < 0:
                d.arc((c - r, c - 30 * u - k * 4 * u, c + 4 * u, c + 4 * u), 178, 282,
                      fill=col, width=int(5.5 * u))
            else:
                d.arc((c - 4 * u, c - 30 * u - k * 4 * u, c + r, c + 4 * u), 258, 362,
                      fill=col, width=int(5.5 * u))
        for i in range(6):
            ang = math.radians((185 + i * 17) if side < 0 else (355 - i * 17))
            r = 49 * u
            x0 = c + side * 3 * u + r * math.cos(ang)
            y0 = c - 13 * u + r * math.sin(ang) * 0.82
            d.line((x0, y0, x0 + side * 7 * u, y0 - 4 * u), fill=BROWN_D, width=int(1.4 * u))
    # body + tail
    d.ellipse((c - 7 * u, c - 16 * u, c + 7 * u, c + 12 * u), fill=BROWN)
    for i in range(5):
        dx = (i - 2) * 3.4 * u
        d.line((c + dx * 0.4, c + 10 * u, c + dx, c + 22 * u), fill=BROWN_D, width=int(1.6 * u))
    # head in side profile (facing left) + beak + eye + crest
    d.ellipse((c - 12 * u, c - 26 * u, c - 2 * u, c - 16 * u), fill=BROWN)
    d.polygon([(c - 12 * u, c - 23 * u), (c - 19 * u, c - 20 * u), (c - 12 * u, c - 18 * u)], fill=GOLD2)
    d.ellipse((c - 9.5 * u, c - 24 * u, c - 7.5 * u, c - 22 * u), fill=(20, 20, 20, 255))
    d.line((c - 6 * u, c - 26 * u, c - 1 * u, c - 29 * u), fill=BROWN_D, width=int(1.4 * u))
    # serpent: green curve from beak down to the talon, gold head
    pts = []
    for i in range(12):
        t = i / 11.0
        pts.append((c - 18 * u + 27 * u * t + 3 * u * math.sin(t * 9), c - 19 * u + 31 * u * t))
    d.line(pts, fill=SERP, width=int(2.6 * u), joint="curve")
    d.ellipse((c - 20.5 * u, c - 23 * u, c - 15.5 * u, c - 18 * u), fill=SERP_G)
    d.line((c - 2 * u, c + 8 * u, c - 6 * u, c - 2 * u), fill=GOLD2, width=int(1.6 * u))

    return img.resize((px, px), Image.LANCZOS)


def draw_flag(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=255)
    band = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bd = ImageDraw.Draw(band)
    bd.rectangle((0, 0, size // 3, size), fill=GREEN + (255,))
    bd.rectangle((size // 3, 0, 2 * size // 3, size), fill=WHITE + (255,))
    bd.rectangle((2 * size // 3, 0, size, size), fill=RED + (255,))
    img.paste(band, (0, 0), mask)
    cx = cy = size // 2
    e = int(size * 0.44)
    img.alpha_composite(draw_coat_of_arms(e), (cx - e // 2, cy - e // 2))
    return img


def draw_badge(size):
    bw, bh = int(size * 0.62), int(size * 0.24)
    b = Image.new("RGBA", (bw + 40, bh + 40), (0, 0, 0, 0))
    bd = ImageDraw.Draw(b)
    bd.rounded_rectangle((0, 0, bw, bh), radius=bh // 3, fill=NAVY + (255,),
                         outline=(255, 255, 255, 255), width=max(3, size // 48))
    try:
        font = ImageFont.truetype("arialbd.ttf", int(bh * 0.62))
    except Exception:
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", int(bh * 0.62))
        except Exception:
            font = ImageFont.load_default()
    text = "PRESS"
    tb = bd.textbbox((0, 0), text, font=font)
    bd.text(((bw - (tb[2] - tb[0])) / 2 - tb[0], (bh - (tb[3] - tb[1])) / 2 - tb[1]),
            text, font=font, fill=(255, 255, 255, 255))
    b = b.rotate(-14, expand=True, resample=Image.BICUBIC)
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    layer.alpha_composite(b, (size - b.width - size // 20, size - b.height - size // 20))
    return layer


def make_icon():
    base = draw_flag(256)
    base.alpha_composite(draw_badge(256))
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((0, 0, 255, 255), radius=51, outline=(0, 0, 0, 60), width=2)
    path = os.path.join(OUT, "app_icon.ico")
    base.save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return path


def make_header_flag():
    W, H = 520, 64
    flag = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(flag)
    d.rectangle((0, 0, W // 3, H), fill=GREEN + (255,))
    d.rectangle((W // 3, 0, 2 * W // 3, H), fill=WHITE + (255,))
    d.rectangle((2 * W // 3, 0, W, H), fill=RED + (255,))
    cx = W // 2
    e = int(H * 0.88)
    flag.alpha_composite(draw_coat_of_arms(e), (cx - e // 2, H // 2 - e // 2))
    # alpha gradient: fully transparent at left edge -> 155 at far right
    # (applied after compositing the emblem, so the emblem fades with the flag)
    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    for x in range(W):
        md.line((x, 0, x, H), fill=int(155 * (x / (W - 1)) ** 1.2))
    flag.putalpha(mask)
    bg = Image.new("RGBA", (W, H), DARK + (255,))
    bg.alpha_composite(flag)
    path = os.path.join(OUT, "flag_header.png")
    bg.convert("RGB").save(path)
    return path


def make_theme():
    """Derive a burgundy CTk theme from the built-in blue theme so focus
    highlights, checkboxes and switches match the app accent everywhere."""
    import glob
    import json
    import customtkinter as ctk
    candidates = glob.glob(os.path.join(os.path.dirname(ctk.__file__), "assets", "themes", "*.json"))
    blue = [p for p in candidates if os.path.basename(p).startswith("blue")]
    src = blue[0] if blue else candidates[0]
    theme = json.load(open(src, encoding="utf-8"))
    swaps = {"#3B8ED0": "#881337", "#1F6AA5": "#6B0F2B", "#2563EB": "#881337",
             "#1D4ED8": "#6B0F2B", "#1E40AF": "#6B0F2B", "#3a7ebf": "#881337",
             "#36719F": "#6B0F2B", "#144870": "#4A0B20",
             "#27577D": "#6B0F2B", "#203A4F": "#4A0B20"}

    def walk(o):
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        if isinstance(o, str) and o.upper() in {k.upper() for k in swaps}:
            for k, v in swaps.items():
                if o.upper() == k.upper():
                    return v
        return o

    theme = walk(theme)
    # Burgundy focus highlights on text inputs (CTk defaults these to gray).
    for key in ("CTkEntry", "CTkTextbox", "CTkComboBox"):
        if key in theme and "border_color" in theme[key]:
            theme[key]["border_color"] = ["#979DA2", "#881337"]
    if "CTkComboBox" in theme:
        theme["CTkComboBox"]["button_color"] = ["#881337", "#6B0F2B"]
        theme["CTkComboBox"]["button_hover_color"] = ["#6B0F2B", "#4A0B20"]

    # ---- Dark-side remap: slate palette so set_appearance_mode("dark") matches ----
    # Maps blue.json's dark grays to the app's dark slate palette, and brightens
    # the crimson accent for dark surfaces. Applied to index 1 of [light, dark].
    DARK_GRAY = {
        "#1D1E1E": "#0F172A", "#343638": "#0F172A", "#F9F9FA": "#0F172A",   # input backgrounds
        "#1E1E1E": "#0B1120", "#2B2B2B": "#1E293B", "#2A2D2E": "#1E293B",
        "#4A4D50": "#1E293B",                                            # surfaces
        "#565B5E": "#334155", "#3E454A": "#334155", "#6E7174": "#334155",  # borders
        "#7A848D": "#475569", "#949A9F": "#475569", "#939BA2": "#475569",
        "#AAB0B5": "#64748B",                                            # disabled fills
        "#DCE4EE": "#F8FAFC", "#D5D9DE": "#E2E8F0",                      # text / checkmark
        # crimson accent brightened for dark mode
        "#881337": "#9F1239", "#6B0F2B": "#881337", "#4A0B20": "#6B0F2B",
    }

    def darkify(v):
        if isinstance(v, str):
            for k, val in DARK_GRAY.items():
                if v.upper() == k.upper():
                    return val
        return v

    def walk_dark(o):
        if isinstance(o, dict):
            return {k: walk_dark(v) for k, v in o.items()}
        if isinstance(o, list):
            if len(o) == 2:
                return [o[0], darkify(o[1])]
            return [walk_dark(v) for v in o]
        return o

    theme = walk_dark(theme)
    path = os.path.join(OUT, "theme_burgundy.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(theme, fh, indent=2)
    return path


if __name__ == "__main__":
    print(make_icon())
    print(make_theme())
    # NOTE: the header flag is no longer generated here - the app renders it at
    # runtime from the real mexico_flag_source.jpg (bundled via --add-data).
