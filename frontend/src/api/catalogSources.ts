import { fetchJson } from "./client";

export type CatalogPreviewItem = {
  /** Null when dropped off this list (no current rank). */
  rank: number | null;
  last_rank?: number | null;
  tmdb_id: number | null;
  canonical_id?: string;
  title: string | null;
  year: number | null;
  poster_url: string | null;
  not_stubbed_reason?: string | null;
  /** arr | sourced | none */
  asset?: string;
  asset_reason?: string | null;
  /** active | leaving (leaving = dropped off this list) */
  lifecycle?: string;
  leaving_since?: string | null;
  prune_hint?: string | null;
  /** @deprecated Prefer asset + lifecycle. */
  stub_state: string;
  missing_since?: string | null;
};

export type CatalogSourceRow = {
  id: number;
  name: string;
  source_type: string;
  media_type: string;
  enabled: boolean;
  cap_n: number;
  config: Record<string, unknown>;
  /** Stored Plex ratingKeys for optional linked collection. */
  plex_collection_keys?: Record<string, Record<string, string>> | null;
  last_run_at: string | null;
  last_run_summary: Record<string, unknown> | null;
  created_at: string | null;
  updated_at: string | null;
  /** Active memberships sample for list-row filmstrip. */
  preview_items?: CatalogPreviewItem[];
  /** Dropped-off (prune queue) sample for the same strip. */
  preview_dropped_off?: CatalogPreviewItem[];
  preview_active_total?: number;
  preview_dropped_off_total?: number;
  preview_source?: "membership" | "none" | "tmdb";
};

export type CatalogSourceTotals = {
  members: number;
  on_lists_now?: number;
  covered_by_arr: number;
  not_stubbed: number;
  sourced_stubs: number;
  /** Stub-survival Leaving soon (not per-list dropped-off). */
  leaving: number;
  leaving_soon?: number;
  dropped_off_memberships?: number;
  dismissed: number;
};

export type CatalogLocaleOption = { value: string; label: string };

export type CatalogSourceReadiness = {
  enabled: boolean;
  ready: boolean;
  missing: string[];
  has_dest: boolean;
  has_radarr_target: boolean;
  lists_with_arr_target?: number;
  source_count: number;
  run_available: boolean;
  run_note: string;
  sync_running?: boolean;
  suggested_dest?: { dest_folder: string; plex_section_id: number };
  region_options?: CatalogLocaleOption[];
  language_options?: CatalogLocaleOption[];
};

export type CatalogSourceTypeOption = { value: string; label: string };

export function getCatalogSourcesMeta() {
  return fetchJson<{
    source_types: CatalogSourceTypeOption[];
    media_types: CatalogSourceTypeOption[];
    readiness: CatalogSourceReadiness;
    totals: CatalogSourceTotals;
    suggested_dest?: { dest_folder: string; plex_section_id: number };
    region_options?: CatalogLocaleOption[];
    language_options?: CatalogLocaleOption[];
  }>("/api/catalog-sources/meta");
}

export function listCatalogSources() {
  return fetchJson<{ sources: CatalogSourceRow[]; totals: CatalogSourceTotals }>("/api/catalog-sources");
}

export function createCatalogSource(body: {
  name: string;
  source_type: string;
  media_type?: string;
  enabled?: boolean;
  cap_n?: number;
  config?: Record<string, unknown>;
}) {
  return fetchJson<{ source: CatalogSourceRow }>("/api/catalog-sources", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function updateCatalogSource(
  id: number,
  body: Partial<{
    name: string;
    source_type: string;
    media_type: string;
    enabled: boolean;
    cap_n: number;
    config: Record<string, unknown>;
  }>,
) {
  return fetchJson<{ source: CatalogSourceRow }>(`/api/catalog-sources/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteCatalogSource(id: number) {
  return fetchJson<{
    ok: boolean;
    deleted_id: number;
    name: string;
    memberships_removed: number;
    sourced_stubs_removed: number;
    note?: string;
  }>(`/api/catalog-sources/${id}`, { method: "DELETE" });
}

export function removeAllCatalogSourcedStubs(confirm: boolean) {
  return fetchJson<{
    ok: boolean;
    needs_confirm?: boolean;
    sourced_stubs?: number;
    removed?: number;
    message?: string;
  }>(`/api/catalog-sources/remove-all-stubs?confirm=${confirm ? "true" : "false"}`, {
    method: "POST",
  });
}

export type CatalogMemberRow = {
  id: number;
  rank: number;
  canonical_id: string;
  tmdb_id: number | null;
  title: string | null;
  year: number | null;
  poster_url: string | null;
  not_stubbed_reason: string | null;
  missing_since: string | null;
  stub_state: string;
};

export function runCatalogSourcesSync(sourceId?: number) {
  return fetchJson<{ ok: boolean; started?: boolean; message?: string; source_id?: number | null }>(
    "/api/catalog-sources/run",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(sourceId != null ? { source_id: sourceId } : {}),
    },
  );
}

export function getCatalogSourceMembers(sourceId: number, limit = 200) {
  return fetchJson<{
    source: CatalogSourceRow;
    members: CatalogMemberRow[];
    count: number;
  }>(`/api/catalog-sources/${sourceId}/members?limit=${limit}`);
}

export function dismissCatalogTitle(canonicalId: string, mediaType = "movie") {
  return fetchJson<{ ok: boolean; dismissed?: boolean }>("/api/catalog-sources/dismiss", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ media_type: mediaType, canonical_id: canonicalId }),
  });
}

export function undoDismissCatalogTitle(canonicalId: string, mediaType = "movie") {
  return fetchJson<{ ok: boolean; undone?: boolean }>("/api/catalog-sources/dismiss/undo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ media_type: mediaType, canonical_id: canonicalId }),
  });
}

export type CatalogAddResult = {
  ok: boolean;
  status?: string;
  error?: string | null;
  tmdb_id?: number;
  instance_key?: string | null;
  source_id?: number | null;
  source_name?: string | null;
  monitored?: boolean;
  search?: boolean;
  trigger?: string;
  warnings?: string[];
  sticky?: {
    status: string;
    error?: string | null;
    expires_at?: string | null;
  };
};

/** Keep: add sourced title to list Radarr (default unmonitored, no search). */
export function addCatalogTitleToArr(body: {
  tmdb_id: number;
  monitored?: boolean;
  search?: boolean;
  clear_sticky?: boolean;
  title?: string | null;
  year?: number | null;
}) {
  return fetchJson<CatalogAddResult>("/api/catalog-sources/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      tmdb_id: body.tmdb_id,
      monitored: body.monitored ?? false,
      search: body.search ?? false,
      clear_sticky: body.clear_sticky ?? false,
      title: body.title ?? null,
      year: body.year ?? null,
    }),
  });
}

export function previewCatalogSource(body: {
  source_type: string;
  media_type?: string;
  cap_n?: number;
  config?: Record<string, unknown>;
  source_id?: number | null;
  limit?: number;
}) {
  return fetchJson<{
    ok: boolean;
    error?: string | null;
    items: CatalogPreviewItem[];
    count: number;
    cap_n?: number;
    source?: string;
    source_id?: number | null;
  }>("/api/catalog-sources/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
