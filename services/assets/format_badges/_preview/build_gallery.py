#!/usr/bin/env python3
"""Download multi-source badge samples and build a self-contained gallery HTML."""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCES_DIR = ROOT / "sources"
MANIFEST_PATH = ROOT / "manifest.json"
STYLE_PICKS_DIR = ROOT / "style-picks"
STYLE_PICKS = [
    (
        "01-placeholdarr-rail.png",
        "1. Placeholdarr Rail",
        "Slate panel, ice border, amber foot rule. Matches app chrome (#0F172A, #34DAFF, #FBBF24).",
    ),
    (
        "02-nature-canopy.png",
        "2. Nature Canopy",
        "Deep forest field, moss spine, bark border, heavy sans caps.",
    ),
    (
        "03-forge-ember.png",
        "3. Forge Ember",
        "Charcoal plate, ember edge, condensed caps. Warm / industrial theme.",
    ),
]

# Hero sample per family: (dir_name, url, label, source_name, blurb)
CATALOG: dict[str, list[tuple[str, str, str, str, str]]] = {
    "resolution": [
        (
            "kometa-defaults",
            "https://raw.githubusercontent.com/Kometa-Team/Kometa/master/defaults/overlays/images/resolution/4k.png",
            "4k.png",
            "Kometa defaults",
            "Horizontal chips; full ladder under <code>defaults/overlays/images/resolution/</code>.",
        ),
        (
            "jmxd-media-info",
            "https://raw.githubusercontent.com/jmxd/Kometa/main/overlays/images/media_info/resolution/Ultra-HD.png",
            "Ultra-HD.png",
            "jmxd / media_info",
            "Custom 2024 pack; combined layout lines. <a href=\"https://github.com/jmxd/Kometa\">jmxd/Kometa</a>.",
        ),
        (
            "fatpancake-pmm",
            "https://raw.githubusercontent.com/FatPancake-14/plex-meta-manager/main/config/overlays/4K/4K_v04.png",
            "4K_v04.png",
            "FatPancake PMM",
            "Corner badge from a public PMM config repo.",
        ),
    ],
    "hdr": [
        (
            "kometa-defaults",
            "https://raw.githubusercontent.com/Kometa-Team/Kometa/master/defaults/overlays/images/resolution/dv.png",
            "dv.png",
            "Kometa defaults",
            "Standalone <code>dv</code>, <code>hdr</code>, <code>plus</code> in resolution folder.",
        ),
        (
            "jmxd-media-info",
            "https://raw.githubusercontent.com/jmxd/Kometa/main/overlays/images/media_info/codec/HDR.png",
            "HDR.png",
            "jmxd / media_info",
            "Matches the media_info gradient strip aesthetic.",
        ),
        (
            "pmm-community-gitea",
            "https://gitea.sickgaming.net/CopyBot/Kometa-Community-Configs/raw/commit/a85db6c4b951a6e9998b800b868495157f85a2f5/PMM/overlays/images/HDR.png",
            "HDR.png",
            "PMM Community (mirror)",
            "Classic Magic815-style PMM set (GitHub raw 404; Gitea mirror).",
        ),
    ],
    "audio": [
        (
            "kometa-standard",
            "https://raw.githubusercontent.com/Kometa-Team/Kometa/master/defaults/overlays/images/audio_codec/standard/truehd_atmos.png",
            "truehd_atmos.png",
            "Kometa standard",
            "<code>audio_codec/standard/</code> tall brand logos.",
        ),
        (
            "jmxd-media-info",
            "https://raw.githubusercontent.com/jmxd/Kometa/main/overlays/images/media_info/codec/DV-TrueHD-Atmos.png",
            "DV-TrueHD-Atmos.png",
            "jmxd / media_info",
            "Single wide combined strip (DV + TrueHD Atmos).",
        ),
        (
            "pmm-community-gitea",
            "https://gitea.sickgaming.net/CopyBot/Kometa-Community-Configs/raw/commit/a85db6c4b951a6e9998b800b868495157f85a2f5/PMM/overlays/images/Dolby-Atmos.png",
            "Dolby-Atmos.png",
            "PMM Community (mirror)",
            "Legacy PMM Dolby Atmos corner badge.",
        ),
    ],
    "edition": [
        (
            "kometa-defaults",
            "https://raw.githubusercontent.com/Kometa-Team/Kometa/master/defaults/overlays/images/edition/imax.png",
            "imax.png",
            "Kometa defaults",
            "<code>defaults/overlays/images/edition/</code> text plates.",
        ),
        (
            "jmxd-media-info",
            "https://raw.githubusercontent.com/jmxd/Kometa/main/overlays/images/media_info/edition/IMAX.png",
            "IMAX.png",
            "jmxd / media_info",
            "Edition line art aligned with media_info overlays.",
        ),
        (
            "kometa-defaults-alt",
            "https://raw.githubusercontent.com/Kometa-Team/Kometa/master/defaults/overlays/images/edition/criterion.png",
            "criterion.png",
            "Kometa defaults (Criterion)",
            "Same pack; wider logo-style glyph for layout stress.",
        ),
    ],
}

EXTRA_DOWNLOADS = [
    (
        "kometa-defaults",
        "resolution",
        "https://raw.githubusercontent.com/Kometa-Team/Kometa/master/defaults/overlays/images/resolution/1080p.png",
        "1080p.png",
    ),
    (
        "kometa-compact",
        "audio",
        "https://raw.githubusercontent.com/Kometa-Team/Kometa/master/defaults/overlays/images/audio_codec/compact/truehd_atmos.png",
        "truehd_atmos.png",
    ),
    (
        "kometa-defaults",
        "hdr",
        "https://raw.githubusercontent.com/Kometa-Team/Kometa/master/defaults/overlays/images/resolution/hdr.png",
        "hdr10.png",
    ),
]


def _download(url: str, dest: Path) -> None:
    if dest.is_file() and dest.stat().st_size > 0:
        print(f"SKIP (cached) {dest.relative_to(ROOT)}")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Placeholdarr-Phase10a-preview/1.0"})
    last_err: Exception | None = None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                dest.write_bytes(resp.read())
            time.sleep(0.35)
            return
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in {429, 503} and attempt < 4:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
    if last_err:
        raise last_err


def _data_uri(path: Path) -> str:
    raw = path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:image/png;base64,{b64}"


def main() -> None:
    manifest: dict = {"families": {}}
    for family, entries in CATALOG.items():
        manifest["families"][family] = []
        for source_id, url, filename, source_name, blurb in entries:
            rel = Path(family) / source_id / filename
            dest = SOURCES_DIR / rel
            print(f"GET {url}")
            _download(url, dest)
            manifest["families"][family].append(
                {
                    "source_id": source_id,
                    "source_name": source_name,
                    "blurb": blurb,
                    "file": str(rel).replace("\\", "/"),
                    "url": url,
                }
            )

    for source_id, family, url, filename in EXTRA_DOWNLOADS:
        dest = SOURCES_DIR / family / source_id / filename
        print(f"GET (extra) {url}")
        _download(url, dest)

    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    _write_embedded_html(manifest)
    print(f"Wrote {ROOT / 'gallery.embedded.html'}")


def _style_picks_html() -> str:
    parts = [
        '<h2 id="placeholdarr-styles">Placeholdarr typographic styles (pick 1, 2, or 3)</h2>',
        '<p>Default bundle direction: typed labels only. Regenerate sheets: '
        "<code>python3 services/assets/format_badges/_preview/generate_style_samples.py</code></p>",
        '<div class="row style-row">',
    ]
    for filename, title, blurb in STYLE_PICKS:
        path = STYLE_PICKS_DIR / filename
        if not path.is_file():
            parts.append(
                f'<div class="card"><h3>{title}</h3><p>Missing <code>{filename}</code>. Run generate_style_samples.py</p></div>'
            )
            continue
        src = _data_uri(path)
        parts.append(
            f"""
    <div class="card style-card">
      <h3>{title}</h3>
      <p>{blurb}</p>
      <div class="checker style-sheet"><img src="{src}" alt="{filename}" /></div>
      <p class="meta"><code>style-picks/{filename}</code></p>
    </div>"""
        )
    parts.append("</div>")
    return "".join(parts)


def _write_embedded_html(manifest: dict) -> None:
    family_titles = {
        "resolution": "Resolution",
        "hdr": "HDR",
        "audio": "Audio",
        "edition": "Edition",
    }
    cards_html: list[str] = []
    for family, entries in manifest["families"].items():
        cards_html.append(f'<h2>{family_titles[family]}</h2><div class="row">')
        for entry in entries:
            path = SOURCES_DIR / entry["file"]
            src = _data_uri(path)
            cards_html.append(
                f"""
    <div class="card">
      <h3>{entry["source_name"]}</h3>
      <p>{entry["blurb"]}</p>
      <div class="checker"><img src="{src}" alt="{entry["source_id"]}" /></div>
      <p class="meta"><code>{entry["file"]}</code></p>
    </div>"""
            )
        cards_html.append("</div>")

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Phase 10a format badge options (embedded)</title>
  <style>
    :root {{ font-family: system-ui, sans-serif; background: #1a1a1e; color: #eee; }}
    h1 {{ font-size: 1.25rem; font-weight: 600; }}
    h2 {{ margin-top: 2rem; font-size: 1.1rem; color: #aab; }}
    .row {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 1rem; max-width: 1200px; }}
    .card {{
      background: #25252c; border-radius: 8px; padding: 1rem;
      border: 1px solid #3a3a44;
    }}
    .card h3 {{ margin: 0 0 0.5rem; font-size: 0.95rem; }}
    .card p {{ margin: 0 0 0.75rem; font-size: 0.8rem; color: #99a; line-height: 1.4; }}
    .card p.meta {{ margin-top: 0.5rem; font-size: 0.72rem; }}
    .checker {{
      background-image:
        linear-gradient(45deg, #333 25%, transparent 25%),
        linear-gradient(-45deg, #333 25%, transparent 25%),
        linear-gradient(45deg, transparent 75%, #333 75%),
        linear-gradient(-45deg, transparent 75%, #333 75%);
      background-size: 16px 16px;
      background-position: 0 0, 0 8px, 8px -8px, -8px 0;
      min-height: 120px; display: flex; align-items: center; justify-content: center;
      padding: 12px; border-radius: 4px;
    }}
    .checker img {{ max-width: 100%; max-height: 160px; }}
    .style-row {{ align-items: start; }}
    .style-card .checker.style-sheet {{
      min-height: 0; padding: 8px; display: block; text-align: left;
    }}
    .style-card .checker.style-sheet img {{
      max-width: 100%; width: 100%; height: auto; max-height: none;
    }}
    code {{ font-size: 0.75rem; color: #bdb; }}
    a {{ color: #8cf; }}
    nav.toc {{ margin: 1rem 0; font-size: 0.9rem; }}
    nav.toc a {{ margin-right: 1rem; }}
  </style>
</head>
<body>
  <h1>Format badge preview (Phase 10a)</h1>
  <p>Self-contained preview (images inlined). Works in Cursor Simple Browser and normal browsers.</p>
  <nav class="toc">
    <a href="#placeholdarr-styles">Placeholdarr styles</a>
    <a href="#reference-sources">Third-party reference</a>
  </nav>
  {_style_picks_html()}
  <h2 id="reference-sources">Third-party reference (not default bundles)</h2>
  <p>Community overlay art for comparison only.</p>
  {"".join(cards_html)}
  <h2>More packs to evaluate</h2>
  <ul>
    <li><a href="https://github.com/jmxd/Kometa">jmxd/Kometa</a> media_info (designed combos, 132 PNGs)</li>
    <li><a href="https://github.com/Kometa-Team/Kometa/tree/master/defaults/overlays/images">Kometa-Team defaults</a></li>
    <li>PMM Community images (mirror): Kometa-Community-Configs <code>PMM/overlays/images/</code></li>
    <li><a href="https://github.com/FatPancake-14/plex-meta-manager/tree/main/config/overlays">FatPancake-14/plex-meta-manager</a> overlay folders</li>
    <li>Brand glyphs: <a href="https://simpleicons.org/">Simple Icons</a> (SVG; needs plate compositing, trademark care)</li>
  </ul>
</body>
</html>
"""
    (ROOT / "gallery.embedded.html").write_text(html, encoding="utf-8")

    stub = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Phase 10a format badge options</title>
  <meta http-equiv="refresh" content="0;url=gallery.embedded.html" />
</head>
<body>
  <p>Redirecting to <a href="gallery.embedded.html">gallery.embedded.html</a> (images are inlined for IDE/browser preview).</p>
</body>
</html>
"""
    (ROOT / "gallery.html").write_text(stub, encoding="utf-8")


if __name__ == "__main__":
    main()