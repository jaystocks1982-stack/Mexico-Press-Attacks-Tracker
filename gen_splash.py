"""Generate assets/splash.png - the native PyInstaller splash screen image.

640x360 dark slate card with a burgundy accent bar, the app icon, the app
title/subtitle and the copyright line. The image is embedded into the exe via
PyInstaller's --splash option (see build_exe.bat) and shown at process launch
while the bootloader unpacks; app.py drives it through pyi_splash.update_text().

Regenerate with:  python gen_splash.py
"""

import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "assets", "splash.png")

W, H = 640, 360
BG = (0x16, 0x1B, 0x22)        # #161B22 dark slate
ACCENT = (0x8B, 0x1E, 0x3F)    # #8B1E3F burgundy
TITLE_C = (0xF8, 0xFA, 0xFC)   # near-white
SUB_C = (0x9C, 0xA3, 0xAF)     # gray-400
COPY_C = (0x6B, 0x72, 0x80)    # gray-500

FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")


def _font(name, size):
    return ImageFont.truetype(os.path.join(FONT_DIR, name), size)


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # subtle burgundy accent bar on the left edge
    d.rectangle((0, 0, 12, H), fill=ACCENT)

    # app icon, centered near the top
    icon = Image.open(os.path.join(HERE, "app_icon.ico")).convert("RGBA")
    icon = icon.resize((96, 96), Image.LANCZOS)
    img.paste(icon, ((W - 96) // 2, 36), icon)

    title_f = _font("segoeuib.ttf", 30)
    sub_f = _font("segoeui.ttf", 15)
    copy_f = _font("segoeui.ttf", 11)

    def center(text, font, y, fill):
        bb = d.textbbox((0, 0), text, font=font)
        d.text(((W - (bb[2] - bb[0])) // 2 - bb[0], y), text, font=font, fill=fill)

    center("Mexico Press Attacks Tracker", title_f, 152, TITLE_C)
    d.rectangle((W // 2 - 110, 196, W // 2 + 110, 200), fill=ACCENT)  # title underline
    center("Investigative Press Freedom Documentation", sub_f, 212, SUB_C)
    center("\u00a9 2026 Jan-Albert Hootsen", copy_f, H - 30, COPY_C)

    img.save(OUT, "PNG")
    print("wrote", OUT, img.size)


if __name__ == "__main__":
    main()
