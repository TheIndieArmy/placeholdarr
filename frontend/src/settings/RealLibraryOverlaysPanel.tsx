import { useCallback, useEffect, useState } from "react";
import { fetchJson } from "../api/client";
import { FG_ON_ACCENT_TEXT_CLASS, accentFilledStyle } from "../brandAccentUi";
import { ConfirmModal } from "../ConfirmModal";
import { ToggleSwitch } from "../ToggleSwitch";
import { getCollectionTheme } from "../collections/collectionTheme";
import type { ThemeMode } from "../brandTypes";

type RealLibraryOption = {
  server_type: string;
  section_id: number | string;
  section_type: string;
  title: string;
  item_count: number;
  is_placeholder_section?: boolean;
};

type LibrarySelection = RealLibraryOption & {
  enabled: boolean;
  include_seasons: boolean;
};

type OverlayScope = "arr_catalog" | "full_library";

type RealArtSettings = {
  enabled: boolean;
  overwrite_manual: boolean;
  overlay_scope: OverlayScope;
  libraries: LibrarySelection[];
  available_libraries: RealLibraryOption[];
};

function libraryKey(lib: { server_type: string; section_id: number | string }): string {
  return `${lib.server_type}:${String(lib.section_id)}`;
}

function serverLabel(serverType: string): string {
  const s = String(serverType || "plex").toLowerCase();
  if (s === "jellyfin") return "Jellyfin";
  if (s === "emby") return "Emby";
  return "Plex";
}

function sectionTypeLabel(sectionType: string): string {
  return String(sectionType || "").toLowerCase() === "movie" ? "Movies" : "TV shows";
}

export function RealLibraryOverlaysPanel(props: { accentHex: string; theme?: ThemeMode }) {
  const isLight = props.theme === "light";
  const theme = getCollectionTheme(isLight);
  const [data, setData] = useState<RealArtSettings | null>(null);
  const [savedSnapshot, setSavedSnapshot] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [applyingKey, setApplyingKey] = useState<string | null>(null);
  const [applyingAll, setApplyingAll] = useState(false);
  const [revertingKey, setRevertingKey] = useState<string | null>(null);
  const [revertConfirmLib, setRevertConfirmLib] = useState<LibrarySelection | null>(null);

  function settingsFingerprint(settings: RealArtSettings): string {
    const libs = settings.libraries
      .filter((row) => row.enabled)
      .map((row) => ({
        server_type: row.server_type,
        section_id: row.section_id,
        include_seasons: row.include_seasons,
      }))
      .sort((a, b) => libraryKey(a).localeCompare(libraryKey(b)));
    return JSON.stringify({
      enabled: settings.enabled,
      overwrite_manual: settings.overwrite_manual,
      overlay_scope: settings.overlay_scope || "arr_catalog",
      libraries: libs,
    });
  }

  const load = useCallback(async () => {
    const res = await fetchJson<RealArtSettings>("/api/settings/real-art");
    const saved = new Map(
      (res.libraries || []).map((row) => [libraryKey(row as RealLibraryOption), row as LibrarySelection]),
    );
    const merged: LibrarySelection[] = (res.available_libraries || []).map((lib) => {
      const hit = saved.get(libraryKey(lib));
      return {
        ...lib,
        enabled: saved.has(libraryKey(lib)),
        include_seasons: Boolean(hit?.include_seasons),
      };
    });
    const next: RealArtSettings = {
      ...res,
      overlay_scope: res.overlay_scope === "full_library" ? "full_library" : "arr_catalog",
      libraries: merged,
    };
    setData(next);
    setSavedSnapshot(settingsFingerprint(next));
  }, []);

  useEffect(() => {
    load().catch((exc) => setError(String(exc)));
  }, [load]);

  const save = async () => {
    if (!data) return;
    setSaving(true);
    setError(null);
    setStatus(null);
    try {
      const libraries = data.libraries
        .filter((row) => row.enabled)
        .map((row) => ({
          server_type: row.server_type || "plex",
          section_id: row.section_id,
          section_type: row.section_type,
          title: row.title,
          enabled: true,
          include_seasons: row.include_seasons,
        }));
      await fetchJson("/api/settings/real-art", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: data.enabled,
          overwrite_manual: data.overwrite_manual,
          overlay_scope: data.overlay_scope,
          libraries,
        }),
      });
      setStatus("Saved. Enabled libraries use these settings on the next Apply now.");
      await load();
    } catch (exc) {
      setError(String(exc));
    } finally {
      setSaving(false);
    }
  };

  const runRefresh = async (lib?: LibrarySelection) => {
    setStatus(null);
    setError(null);
    if (lib) setApplyingKey(libraryKey(lib));
    else setApplyingAll(true);
    window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
    try {
      const out = await fetchJson<{
        ok?: boolean;
        target_count?: number;
        reason?: string;
        task_run_id?: number;
        async_collect?: boolean;
      }>("/api/settings/real-art/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          apply_scope: "now",
          section_id: lib ? lib.section_id : null,
          server_type: lib ? lib.server_type || "plex" : null,
        }),
      });
      window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
      if (out.async_collect || out.task_run_id) {
        setStatus("Scan queued. Watch the sidebar pill or Activity → Tasks for progress.");
      } else if (out.target_count) {
        setStatus(`Queued ${out.target_count} item(s). Watch Activity → Tasks for progress.`);
      } else {
        setStatus(out.reason ? `No work: ${out.reason}` : "Refresh finished (no changes needed).");
      }
    } catch (exc) {
      setError(String(exc));
    } finally {
      setApplyingKey(null);
      setApplyingAll(false);
    }
  };

  const runRevert = async (lib: LibrarySelection) => {
    setRevertingKey(libraryKey(lib));
    setError(null);
    setStatus(null);
    window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
    try {
      const out = await fetchJson<{ ok?: boolean; task_run_id?: number; target_count?: number }>(
        "/api/settings/real-art/revert",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ section_id: lib.section_id, server_type: lib.server_type || "plex" }),
        },
      );
      window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
      setStatus(
        out.task_run_id
          ? `Revert queued for ${out.target_count ?? "this"} item(s). Watch the sidebar pill or Activity → Tasks.`
          : "Revert queued.",
      );
    } catch (exc) {
      setError(String(exc));
    } finally {
      setRevertingKey(null);
    }
  };

  if (!data) {
    return <p className={theme.muted}>Loading real library overlay settings…</p>;
  }

  const dirty = settingsFingerprint(data) !== savedSnapshot;

  const outlineBtn =
    "rounded-lg border px-2.5 py-1 text-[11px] font-headline uppercase tracking-wider disabled:cursor-not-allowed disabled:opacity-40";
  const outlineNeutral = isLight
    ? `${outlineBtn} border-slate-200 text-slate-700 hover:bg-slate-50`
    : `${outlineBtn} border-[#424753]/60 text-slate-200 hover:bg-[#1e2430]`;
  const iconButton = (variant: "neutral" | "danger") =>
    `inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border transition disabled:cursor-not-allowed disabled:opacity-40 ${
      variant === "danger"
        ? isLight
          ? "border-red-300/50 text-red-600 hover:bg-red-50"
          : "border-red-400/25 text-red-300 hover:bg-red-500/10"
        : isLight
          ? "border-slate-200 text-slate-600 hover:border-slate-300 hover:text-slate-900"
          : "border-white/10 text-slate-300 hover:border-white/25 hover:text-white"
    }`;

  const libraryRowGrid =
    "grid grid-cols-[2.75rem_minmax(0,1fr)_auto] items-start gap-x-3 gap-y-2";

  const themeMode: ThemeMode = props.theme === "light" ? "light" : "dark";

  return (
    <div className="flex flex-col gap-5">
      {revertConfirmLib ? (
        <ConfirmModal
          title="Remove overlays?"
          message={`Remove Placeholdarr overlays from "${revertConfirmLib.title || `Section ${revertConfirmLib.section_id}`}" on ${serverLabel(revertConfirmLib.server_type)} and restore each title's previous poster where a backup exists?`}
          confirmLabel="Remove overlays"
          cancelLabel="Cancel"
          accentHex={props.accentHex}
          themeMode={themeMode}
          onCancel={() => setRevertConfirmLib(null)}
          onConfirm={() => {
            const lib = revertConfirmLib;
            setRevertConfirmLib(null);
            void runRevert(lib);
          }}
        />
      ) : null}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={saving}
            onClick={() => void save()}
            className={`px-4 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS} disabled:opacity-50`}
            style={accentFilledStyle(props.accentHex)}
          >
            {saving ? "Saving…" : "Save libraries"}
          </button>
          {data.enabled && !dirty ? (
            <button
              type="button"
              disabled={applyingAll}
              className={outlineNeutral}
              onClick={() => void runRefresh()}
            >
              {applyingAll ? "Queueing…" : "Apply all enabled"}
            </button>
          ) : null}
        </div>
        {status ? <span className="text-[13px] text-emerald-400">{status}</span> : null}
        {error ? <span className="text-[13px] text-red-400">{error}</span> : null}
      </div>

      <p className={`text-[13px] ${theme.muted}`}>
        Master toggle, scope, overwrite, and library list are stored together. They do not touch Plex until you save.
        Layout designer <strong>Apply now</strong> only uploads when the saved master toggle is on and at least one
        library is saved as enabled.
      </p>
      {dirty ? (
        <p className="text-[13px] text-amber-200/90">Unsaved changes. Save before Apply now or saving layouts.</p>
      ) : null}

      <label className="flex items-center justify-between gap-3">
        <span className={theme.label}>Enable overlays on real media libraries</span>
        <ToggleSwitch
          checked={data.enabled}
          onChange={(on) => setData({ ...data, enabled: on })}
          accentHex={props.accentHex}
          ariaLabel="Enable real library overlays"
        />
      </label>

      <div className="flex flex-col gap-2">
        <div className={theme.sectionLabel}>Library scope</div>
        <p className={`text-[13px] ${theme.muted}`}>
          Applies to Plex, Jellyfin, and Emby libraries you enable below. Arr catalog mode still requires episode or movie
          files for season overlays.
        </p>
        <label className="flex items-start gap-2 text-[13px] cursor-pointer">
          <input
            type="radio"
            name="real_overlay_scope"
            checked={data.overlay_scope !== "full_library"}
            onChange={() => setData({ ...data, overlay_scope: "arr_catalog" })}
          />
          <span>
            <span className={theme.label}>Arr catalog only</span>
            <span className={`block text-[12px] ${theme.muted}`}>
              Radarr/Sonarr titles with media on disk, matched in the library by TMDB/TVDB.
            </span>
          </span>
        </label>
        <label className="flex items-start gap-2 text-[13px] cursor-pointer">
          <input
            type="radio"
            name="real_overlay_scope"
            checked={data.overlay_scope === "full_library"}
            onChange={() => setData({ ...data, overlay_scope: "full_library" })}
          />
          <span>
            <span className={theme.label}>Entire library</span>
            <span className={`block text-[12px] ${theme.muted}`}>
              Every movie or show in the selected library section. Arr-backed titles use catalog art and Arr media-info;
              other titles use clean TMDB art (when available), server stream badges, and cached metadata. Skips posters
              already locked on the server when overwrite manual is off.
            </span>
          </span>
        </label>
      </div>

      <label className="flex items-center justify-between gap-3">
        <span className="flex max-w-[85%] flex-col gap-0.5">
          <span className={theme.label}>Overwrite manually changed posters</span>
          <span className={theme.muted}>
            When off, skips items whose poster changed on the server after Placeholdarr last uploaded.
          </span>
        </span>
        <ToggleSwitch
          checked={data.overwrite_manual}
          onChange={(on) => setData({ ...data, overwrite_manual: on })}
          accentHex={props.accentHex}
          ariaLabel="Overwrite manual poster changes"
        />
      </label>

      {data.libraries.length === 0 ? (
        <p className={theme.muted}>Connect Plex, Jellyfin, or Emby to see movie and TV libraries here.</p>
      ) : (
        <section className={`${theme.blockCard} overflow-hidden`}>
          <header className={`border-b px-4 py-3 ${theme.divider}`}>
            <span className={`text-[12px] font-headline uppercase tracking-widest ${theme.muted}`}>
              {data.libraries.length} librar{data.libraries.length === 1 ? "y" : "ies"}
            </span>
          </header>
          <div
            className={`${libraryRowGrid} px-4 py-2 text-[11px] font-headline uppercase tracking-widest ${theme.muted}`}
          >
            <span>On</span>
            <span>Library</span>
            <span className="text-right">Actions</span>
          </div>
          <ul className={isLight ? "divide-y divide-slate-200/80" : "divide-y divide-[#424753]/15"}>
            {data.libraries.map((lib) => {
              const key = libraryKey(lib);
              const libActive = Boolean(data.enabled && lib.enabled);
              const applying = applyingKey === key;
              const reverting = revertingKey === key;
              return (
                <li
                  key={key}
                  className={`${libraryRowGrid} px-4 py-3 ${
                    isLight ? "hover:bg-[#f2f7ff]" : "hover:bg-[#1e2430]/40"
                  }`}
                >
                  <div className="flex pt-0.5">
                    <ToggleSwitch
                      checked={lib.enabled}
                      disabled={!data.enabled}
                      onChange={(on) =>
                        setData({
                          ...data,
                          libraries: data.libraries.map((row) =>
                            libraryKey(row) === key ? { ...row, enabled: on } : row,
                          ),
                        })
                      }
                      accentHex={props.accentHex}
                      size="sm"
                      ariaLabel={`Enable overlays on ${lib.title}`}
                    />
                  </div>
                  <div className="min-w-0">
                    <p
                      className={`text-[15px] font-medium truncate ${
                        isLight ? "text-slate-900" : "text-slate-100"
                      }`}
                    >
                      {lib.title || `Section ${lib.section_id}`}
                    </p>
                    <p className={`mt-0.5 text-[12px] ${theme.muted}`}>
                      {serverLabel(lib.server_type)} · {sectionTypeLabel(lib.section_type)}
                      {lib.item_count > 0 ? ` · ~${lib.item_count} items` : ""}
                      {lib.is_placeholder_section ? " · placeholder section" : ""}
                    </p>
                    {lib.section_type === "show" && lib.enabled && data.enabled ? (
                      <label className="mt-2 flex max-w-xs items-center justify-between gap-3">
                        <span className={`text-[12px] ${theme.label}`}>Season posters</span>
                        <ToggleSwitch
                          checked={lib.include_seasons}
                          onChange={(on) =>
                            setData({
                              ...data,
                              libraries: data.libraries.map((row) =>
                                libraryKey(row) === key ? { ...row, include_seasons: on } : row,
                              ),
                            })
                          }
                          accentHex={props.accentHex}
                          size="sm"
                          ariaLabel={`Season overlays for ${lib.title}`}
                        />
                      </label>
                    ) : null}
                  </div>
                  <div className="flex items-center justify-end gap-1 pt-0.5">
                    {libActive ? (
                      <>
                        <button
                          type="button"
                          disabled={applying}
                          onClick={() => void runRefresh(lib)}
                          className={iconButton("neutral")}
                          title={applying ? "Queueing…" : "Apply now"}
                          aria-label={applying ? "Queueing" : "Apply now"}
                        >
                          <span
                            className={`material-symbols-outlined ${applying ? "animate-spin" : ""}`}
                            style={{ fontSize: 18 }}
                          >
                            {applying ? "progress_activity" : "play_arrow"}
                          </span>
                        </button>
                        <button
                          type="button"
                          disabled={reverting}
                          onClick={() => setRevertConfirmLib(lib)}
                          className={iconButton("danger")}
                          title={reverting ? "Queueing…" : "Remove overlays"}
                          aria-label={reverting ? "Queueing" : "Remove overlays"}
                        >
                          <span
                            className={`material-symbols-outlined ${reverting ? "animate-spin" : ""}`}
                            style={{ fontSize: 18 }}
                          >
                            {reverting ? "progress_activity" : "undo"}
                          </span>
                        </button>
                      </>
                    ) : (
                      <span className={`px-1 text-[11px] ${theme.muted}`}>—</span>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}
    </div>
  );
}