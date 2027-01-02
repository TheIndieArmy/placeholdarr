import { fetchJson, postJson } from "./client";

export type MediaServerLibraryOption = {
  server_type: string;
  section_id: string;
  section_type: "movie" | "show";
  title: string;
  item_count?: number;
};

export function getMediaServerLibraries(
  server: "jellyfin" | "emby",
  opts?: {
    refresh?: boolean;
    url?: string;
    credential?: string;
    credentialKey?: string;
  },
): Promise<{ libraries: MediaServerLibraryOption[] }> {
  const url = String(opts?.url || "").trim();
  const credential = String(opts?.credential || "").trim();
  if (url || credential || opts?.credentialKey) {
    return postJson("/api/settings/media-server-libraries", {
      server,
      url: url || undefined,
      credential: credential || undefined,
      credential_key: opts?.credentialKey,
    });
  }
  const qs = new URLSearchParams({ server });
  if (opts?.refresh) qs.set("refresh", "1");
  return fetchJson(`/api/settings/media-server-libraries?${qs.toString()}`);
}