# Phase 10a format badge preview

## Viewing the gallery

**Recommended:** open **`http://<your-host>:8003/dev/format-badge-gallery`** in a normal browser or Cursor Simple Browser.

Do **not** rely on `file://` or Cursor **HtmlBrowserSnapshots** when the workspace is remote (SSH to Unraid): the preview path under `C:\Users\...\AppData\Roaming\Cursor\HtmlBrowserSnapshots\...` is on your PC, and the HTML snapshot is often missing (`ERR_FILE_NOT_FOUND`, error -6).

Fallback: [`gallery.embedded.html`](gallery.embedded.html) on disk (images inlined as base64). `gallery.html` redirects there.

Regenerate after changing sources or typographic style sheets:

```bash
python3 services/assets/format_badges/_preview/generate_style_samples.py
python3 services/assets/format_badges/_preview/build_gallery.py
```

The gallery HTML inlines **Placeholdarr style picks** (top) and third-party reference rows (below).

Downloads land in [`sources/`](sources/). Catalog metadata is in [`manifest.json`](manifest.json).

## Three options per family (current catalog)

These are **different upstream packs**, not three folders from Kometa only.

| Family | Option 1 | Option 2 | Option 3 |
|--------|----------|----------|----------|
| **Resolution** | Kometa defaults (`4k.png`) | [jmxd/Kometa](https://github.com/jmxd/Kometa) `Ultra-HD.png` | [FatPancake PMM](https://github.com/FatPancake-14/plex-meta-manager) `4K_v04.png` |
| **HDR** | Kometa `dv.png` | jmxd `HDR.png` | PMM Community `HDR.png` ([Gitea mirror](https://gitea.sickgaming.net/CopyBot/Kometa-Community-Configs)) |
| **Audio** | Kometa standard `truehd_atmos` | jmxd combined `DV-TrueHD-Atmos.png` | PMM `Dolby-Atmos.png` |
| **Edition** | Kometa `imax.png` | jmxd `IMAX.png` | Kometa `criterion.png` (width stress) |

Extra samples on disk: Kometa `1080p`, `hdr10`, compact `truehd_atmos` under `sources/`.

## Other packs worth a look

- **jmxd/Kometa** (`overlays/images/media_info/`): purpose-built resolution/HDR/audio/edition combos; high polish; TRaSH filename assumptions in upstream docs.
- **Kometa-Team/Kometa** (`defaults/overlays/images/`): maintained ladders for resolution, audio_codec, edition.
- **Kometa-Community-Configs** `PMM/overlays/images/`: classic PMM/Magic815-style; raw GitHub URLs often 404; mirrors exist on Gitea.
- **FatPancake-14/plex-meta-manager** and other public PMM repos: one-off corner badges, easy to cherry-pick.
- **Simple Icons** (SVG): Dolby, DTS, etc. for custom plates; check trademark/license before shipping.
- **Placeholdarr plates**: in-house text chips (see prior `c-placeholdarr-plate/` samples); no third-party license, not brand-accurate.

Review each upstream license before bundling a release. PMM/Kometa PNGs are community overlays; they are not always redistribution-friendly for a shipped product.

After you pick a column (or a mix), we copy the chosen tree into `format_badges/{resolution,hdr,audio,edition}/` and implement ladders in `media_info_tokens.py`.