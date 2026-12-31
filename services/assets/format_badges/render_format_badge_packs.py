#!/usr/bin/env python3
"""Render bundled typographic format badge packs (all canonical keys)."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from services.format_badge_keys import DISPLAY_BY_KEY, FORMAT_FAMILIES, KEYS_BY_FAMILY

PACKS_ROOT = Path(__file__).resolve().parent / "packs"

# Keep in sync with ``_SIZE_SCALE_MAX`` in services/poster_layouts.py (Studio chip scale).
# Badges are rasterized at this factor so ``ImageOps.contain`` at max scale stays sharp.
BADGE_RASTER_SCALE = 4


def _px(value: float) -> int:
    return max(1, int(round(float(value) * BADGE_RASTER_SCALE)))


FONT_SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"
FONT_COND = "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf"
FONT_SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

PACK_STYLES = {
    "placeholdarr-rail": {
        "display_name": "Placeholdarr Rail",
        "renderer": "rail",
    },
    "nature-canopy": {
        "display_name": "Nature Canopy",
        "renderer": "nature",
    },
    "forge-ember": {
        "display_name": "Forge Ember",
        "renderer": "forge",
    },
}


def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, _px(size))


def _text_size(draw: ImageDraw.ImageDraw, text: str, font) -> tuple[int, int]:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def render_rail(label: str) -> Image.Image:
    font_main = _font(FONT_SANS, 26)
    pad_x, pad_y = _px(18), _px(12)
    tmp = Image.new("RGBA", (_px(400), _px(80)), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    tw, th = _text_size(d, label, font_main)
    w, h = tw + pad_x * 2, th + pad_y * 2 + _px(6)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    r = _px(6)
    draw.rounded_rectangle(
        (0, 0, w - 1, h - 1),
        radius=r,
        fill=(15, 23, 42, 235),
        outline=(52, 218, 255, 180),
        width=_px(2),
    )
    draw.rectangle((_px(4), h - _px(5), w - _px(5), h - _px(2)), fill=(251, 191, 36, 255))
    draw.text((pad_x, pad_y - _px(2)), label, fill=(226, 232, 240, 255), font=font_main)
    return im


def render_nature(label: str) -> Image.Image:
    font_main = _font(FONT_SANS, 32)
    stripe_w = _px(8)
    pad_x, pad_y = _px(18), _px(10)
    display = label.upper()
    tmp = Image.new("RGBA", (_px(480), _px(90)), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    tw, th = _text_size(d, display, font_main)
    w, h = stripe_w + tw + pad_x * 2 + _px(4), th + pad_y * 2 + _px(4)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=_px(4), fill=(14, 36, 26, 252), outline=(58, 42, 28, 255), width=_px(3))
    draw.rectangle((0, 0, stripe_w, h - 1), fill=(107, 142, 58, 255))
    draw.rectangle((stripe_w, 0, stripe_w + _px(3), h - 1), fill=(134, 168, 84, 255))
    text_cx = stripe_w + (w - stripe_w) / 2.0
    draw.text(
        (text_cx, h / 2.0),
        display,
        fill=(236, 244, 232, 255),
        font=font_main,
        stroke_width=_px(1),
        stroke_fill=(8, 20, 12, 200),
        anchor="mm",
    )
    return im


def render_forge(label: str) -> Image.Image:
    font_main = _font(FONT_COND, 30)
    pad_x, pad_y = _px(16), _px(10)
    display = label.upper()
    tmp = Image.new("RGBA", (_px(420), _px(90)), (0, 0, 0, 0))
    d = ImageDraw.Draw(tmp)
    tw, th = _text_size(d, display, font_main)
    w, h = tw + pad_x * 2 + _px(8), th + pad_y * 2
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    cut = _px(14)
    draw.polygon([(0, 0), (w - cut, 0), (w, cut), (w, h), (0, h)], fill=(28, 20, 16, 250))
    draw.line([(0, 0), (w - cut, 0), (w, cut)], fill=(249, 115, 22, 255), width=_px(3))
    draw.rectangle((0, h - _px(4), w, h), fill=(249, 115, 22, 255))
    body_cy = (h - _px(4)) / 2.0
    draw.text((w / 2.0, body_cy), display, fill=(254, 243, 199, 255), font=font_main, anchor="mm")
    return im


_RENDERERS = {
    "rail": render_rail,
    "nature": render_nature,
    "forge": render_forge,
}


def main() -> None:
    for pack_id, meta in PACK_STYLES.items():
        render_fn = _RENDERERS[str(meta["renderer"])]
        pack_dir = PACKS_ROOT / pack_id
        pack_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "id": pack_id,
            "display_name": meta["display_name"],
            "version": 2,
            "typographic": True,
            "raster_scale": BADGE_RASTER_SCALE,
        }
        (pack_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        count = 0
        for family in FORMAT_FAMILIES:
            fam_dir = pack_dir / family
            fam_dir.mkdir(parents=True, exist_ok=True)
            for key in KEYS_BY_FAMILY[family]:
                label = DISPLAY_BY_KEY.get(key, key.upper())
                img = render_fn(label)
                img.save(fam_dir / f"{key}.png")
                count += 1
        print(f"{pack_id}: {count} PNGs @ raster_scale={BADGE_RASTER_SCALE}")


if __name__ == "__main__":
    main()