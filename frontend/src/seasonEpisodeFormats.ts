/** Season / episode token format ids for Custom/Text layouts (mirrors API catalog). */

export type SeasonEpisodeFormatOption = { id: string; label: string; example: string };

export const SEASON_FORMAT_OPTIONS: SeasonEpisodeFormatOption[] = [
  { id: "long", label: "Long (Season N)", example: "Season 2" },
  { id: "name", label: "Name", example: "Parallel Lives" },
  { id: "number", label: "Number", example: "2" },
  { id: "short", label: "Short (S01)", example: "S02" },
];

export const EPISODE_FORMAT_OPTIONS: SeasonEpisodeFormatOption[] = [
  { id: "sxxeyy", label: "SxxEyy", example: "S05E14" },
  { id: "name", label: "Name", example: "Ozymandias" },
  { id: "number", label: "Number", example: "14" },
  { id: "short", label: "Short (E05)", example: "E14" },
];

const SEASON_SET = new Set(SEASON_FORMAT_OPTIONS.map((o) => o.id));
const EPISODE_SET = new Set(EPISODE_FORMAT_OPTIONS.map((o) => o.id));

export function normalizeSeasonFormat(fmt: string | null | undefined): string {
  const key = String(fmt || "long").trim().toLowerCase() || "long";
  return SEASON_SET.has(key) ? key : "long";
}

export function normalizeEpisodeFormat(fmt: string | null | undefined): string {
  const key = String(fmt || "sxxeyy").trim().toLowerCase() || "sxxeyy";
  return EPISODE_SET.has(key) ? key : "sxxeyy";
}

export function formatSeasonToken(
  tokenMap: Record<string, string>,
  fmt: string | null | undefined,
): string {
  const key = normalizeSeasonFormat(fmt);
  const sn = Number(tokenMap.SeasonNumber ?? "0");
  const name = String(tokenMap.SeasonName || "").trim();
  const show = String(tokenMap.Title || "").trim();
  if (key === "name") {
    if (name) return name;
    if (sn === 0) return "Specials";
    return String(sn);
  }
  if (key === "number") return String(Number.isFinite(sn) ? sn : 0);
  if (key === "short") return `S${String(Number.isFinite(sn) ? sn : 0).padStart(2, "0")}`;
  if (sn === 0) return "Specials";
  return `Season ${sn}`;
}

export function formatEpisodeToken(
  tokenMap: Record<string, string>,
  fmt: string | null | undefined,
): string {
  const key = normalizeEpisodeFormat(fmt);
  const sn = Number(tokenMap.SeasonNumber ?? "0");
  const en = Number(tokenMap.EpisodeNumber ?? "0");
  const name = String(tokenMap.EpisodeName || tokenMap.Episode || "").trim();
  if (key === "name") return name;
  if (key === "number") return en ? `Episode ${en}` : "";
  if (key === "short") return en ? `E${String(en).padStart(2, "0")}` : "";
  if (sn || en) return `S${String(sn).padStart(2, "0")}E${String(en).padStart(2, "0")}`;
  return "";
}

export const LAYOUT_SEASON_TOKENS = new Set(["Season"]);
export const LAYOUT_EPISODE_TOKENS = new Set(["SXXEYY", "Episode"]);