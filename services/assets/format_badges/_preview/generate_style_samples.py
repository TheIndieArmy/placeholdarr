#!/usr/bin/env python3
"""Generate three typographic badge style sample sheets for Phase 10a pick."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent / "style-picks"
FONT_SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"
FONT_COND = "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf"
FONT_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
FONT_SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

SAMPLES = [
    ("4K UHD", "resolution"),
    ("HDR10+", "hdr"),
    ("TRUEHD · ATMOS", "audio"),
    ("IMAX", "edition"),
]


def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def _text_size(draw: ImageDraw.ImageDraw, text: str, font) -> tuple[int, int]:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def render_rail(label: str) -> Image.Image:
    """Placeholdarr dark slate + amber rail + ice cyan edge."""
    font_main = _font(FONT_SANS, 26)
    pad_x, pad_y = 18, 12
    tmp = Image.new("RGBA", (400, 80), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    tw, th = _text_size(d, label, font_main)
    w, h = tw + pad_x * 2, th + pad_y * 2 + 6
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    plate = (15, 23, 42, 235)
    border = (52, 218, 255, 180)
    amber = (251, 191, 36, 255)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=6, fill=plate, outline=border, width=2)
    draw.rectangle((4, h - 5, w - 5, h - 2), fill=amber)
    draw.text((pad_x, pad_y - 2), label, fill=(226, 232, 240, 255), font=font_main)
    return im


def render_nature(label: str) -> Image.Image:
    """Forest canopy: heavy type, moss stripe, bark edge."""
    font_main = _font(FONT_SANS, 32)
    stripe_w = 8
    pad_x, pad_y = 18, 10
    display = label.upper()
    tmp = Image.new("RGBA", (480, 90), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    tw, th = _text_size(d, display, font_main)
    w, h = stripe_w + tw + pad_x * 2 + 4, th + pad_y * 2 + 4
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    canopy = (14, 36, 26, 252)
    bark = (58, 42, 28, 255)
    moss = (107, 142, 58, 255)
    fern = (134, 168, 84, 255)
    fog = (236, 244, 232, 255)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=4, fill=canopy, outline=bark, width=3)
    draw.rectangle((0, 0, stripe_w, h - 1), fill=moss)
    draw.rectangle((stripe_w, 0, stripe_w + 3, h - 1), fill=fern)
    draw.line((stripe_w + 6, h - 5, w - 8, h - 5), fill=(moss[0], moss[1], moss[2], 140), width=2)
    draw.text((stripe_w + pad_x, pad_y - 2), display, fill=fog, font=font_main, stroke_width=1, stroke_fill=(8, 20, 12, 200))
    return im


def render_forge(label: str) -> Image.Image:
    """Ember / kiln — clipped corner, warm stack."""
    font_main = _font(FONT_COND, 30)
    pad_x, pad_y = 16, 10
    tmp = Image.new("RGBA", (420, 90), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    tw, th = _text_size(d, label.upper(), font_main)
    w, h = tw + pad_x * 2 + 8, th + pad_y * 2
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    coal = (28, 20, 16, 250)
    ember = (249, 115, 22, 255)
    ash = (254, 243, 199, 255)
    draw.polygon([(0, 0), (w - 14, 0), (w, 14), (w, h), (0, h)], fill=coal)
    draw.line([(0, 0), (w - 14, 0), (w, 14)], fill=ember, width=3)
    draw.rectangle((0, h - 4, w, h), fill=ember)
    draw.text((pad_x, pad_y), label.upper(), fill=ash, font=font_main)
    return im


STYLES = [
    ("01-placeholdarr-rail", "Placeholdarr Rail", "Slate panel, ice border, amber foot rule", render_rail),
    ("02-nature-canopy", "Nature Canopy", "Forest plate, moss spine, heavy sans caps", render_nature),
    ("03-forge-ember", "Forge Ember", "Charcoal plate, ember edge, condensed caps", render_forge),
]


def _sheet(style_id: str, title: str, subtitle: str, render_fn) -> None:
    row_h = 72
    sheet_w = 520
    sheet_h = 40 + len(SAMPLES) * row_h
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (12, 12, 14, 255))
    draw = ImageDraw.Draw(sheet)
    title_font = _font(FONT_SANS, 18)
    sub_font = _font(FONT_MONO, 11)
    draw.text((16, 12), title, fill=(240, 240, 245, 255), font=title_font)
    draw.text((16, 34), subtitle, fill=(140, 140, 150, 255), font=sub_font)
    y = 56
    for label, family in SAMPLES:
        badge = render_fn(label)
        sheet.paste(badge, (16, y), badge)
        draw.text((sheet_w - 120, y + 20), family, fill=(100, 100, 110, 255), font=sub_font)
        y += row_h
    out = ROOT / f"{style_id}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    print(f"wrote {out}")


def main() -> None:
    for sid, title, subtitle, fn in STYLES:
        _sheet(sid, title, subtitle, fn)
    for label, family in SAMPLES:
        for sid, _t, _s, fn in STYLES:
            badge = fn(label)
            (ROOT / sid / family / f"sample.png").parent.mkdir(parents=True, exist_ok=True)
            badge.save(ROOT / sid / family / f"{family}_hero.png")


if __name__ == "__main__":
    main()