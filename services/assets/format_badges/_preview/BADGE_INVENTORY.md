# Format badge inventory (Phase 10a)

Arted layout tokens: **Resolution**, **HDR**, **Audio**, **Edition**. Each row is one **canonical asset key** (filename stem `.png`). Resolver picks at most one key per token per title.

Display text on bundled Placeholdarr badges should stay **typographic** (no Dolby double-D, etc.) unless the user supplies their own art via `*_custom.png`.

## Resolution (`format_badges/resolution/`)

| Key | Typical label on badge | Resolved when |
|-----|------------------------|---------------|
| `4k` | 4K / 4K UHD | Width ≥ 3840 or server/Arr says 4K/UHD |
| `1080p` | 1080P | 1920×1080 tier |
| `720p` | 720P | 1280×720 |
| `576p` | 576P | PAL SD HD border |
| `480p` | 480P | NTSC SD |
| `sd` | SD | Below HD thresholds |

## HDR (`format_badges/hdr/`)

| Key | Typical label | Resolved when |
|-----|----------------|---------------|
| `dv_hdr10plus` | DV + HDR10+ (combined strip) | DV with HDR10+ fallback profile |
| `dv_hdr10` | DV + HDR10 | DV with HDR10 fallback |
| `dv` | DOLBY VISION (text) / DV | Dolby Vision exclusive or primary |
| `hdr10plus` | HDR10+ | HDR10+ metadata |
| `hdr10` | HDR10 | HDR10 / HDR |
| `hlg` | HLG | Hybrid Log-Gamma |
| `hdr` | HDR | Generic HDR when ladder does not match above |

## Audio (`format_badges/audio/`)

| Key | Typical label | Resolved when |
|-----|----------------|---------------|
| `truehd_atmos` | TRUEHD ATMOS | TrueHD + Atmos |
| `dtsx` | DTS:X | DTS:X |
| `ddp_atmos` | DD+ ATMOS | E-AC-3 JOC / DDP Atmos |
| `atmos` | ATMOS | Atmos without tighter match |
| `truehd` | TRUEHD | TrueHD |
| `dts_hd_ma` | DTS-HD MA | DTS-HD Master Audio |
| `dts_hd_hra` | DTS-HD HRA | DTS-HD High Res |
| `dts_es` | DTS-ES | DTS-ES |
| `dts` | DTS | DTS core |
| `ddp` | DD+ / DDP | Dolby Digital Plus |
| `dd` | DD | Dolby Digital |
| `flac` | FLAC | FLAC |
| `pcm` | PCM | LPCM/PCM |
| `aac` | AAC | AAC |
| `opus` | OPUS | Opus |

## Edition (`format_badges/edition/`)

| Key | Typical label | Resolved when |
|-----|----------------|---------------|
| `imax` | IMAX | IMAX / IMAX Enhanced in filename or edition tags |
| `remastered` | REMASTERED | Remaster(ed) |
| `directors_cut` | DIRECTOR'S CUT | Director's Cut |
| `extended` | EXTENDED | Extended cut/edition |
| `unrated` | UNRATED | Unrated |
| `theatrical` | THEATRICAL | Theatrical |
| `criterion` | CRITERION | Criterion (filename/edition string) |

## Counts

| Family | Keys | + `_custom` override each |
|--------|------|---------------------------|
| Resolution | 6 | optional user PNG |
| HDR | 7 | optional user PNG |
| Audio | 15 | optional user PNG |
| Edition | 7 | optional user PNG |
| **Total** | **35** default slots | **35** optional overrides |

## User overrides (`*_custom.png`)

For every key `{key}.png` bundled by Placeholdarr, users may add `{key}_custom.png` in the same folder (same style pack). At bake time:

1. If `{key}_custom.png` exists, use it instead of `{key}.png`.
2. Studio preview uses the same rule so WYSIWYG.

Users source official marks, Kometa packs, or their own art; Placeholdarr ships only typographic defaults.

Pack layout (planned):

```text
format_badges/
  styles/
    placeholdarr-rail/   # or nature-canopy / forge-ember after pick
      resolution/
        4k.png
        4k_custom.png    # not shipped; user-created
      hdr/
      audio/
      edition/
```

Ship a single `CUSTOM.md` beside each family explaining `{key}_custom.png` naming; do not bundle blank placeholders unless we add a dotted “slot” template later.