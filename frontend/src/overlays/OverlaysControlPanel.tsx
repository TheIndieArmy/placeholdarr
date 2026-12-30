import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { ThemeMode } from "../brandTypes";
import { FG_ON_ACCENT_TEXT_CLASS, accentFilledStyle } from "../brandAccentUi";
import { BrandCheckbox } from "../BrandCheckbox";
import { getCollectionTheme } from "../collections/collectionTheme";
import {
  attachLibraries,
  createOverlayRecipe,
  detachOverlayLibrary,
  exportOverlays,
  getAttachableLibraries,
  getOverlayRecipes,
  importOverlays,
  revertOverlayRecipe,
  runOverlayRecipe,
  updateOverlayRecipe,
  type AttachableLibrary,
  type OverlayRecipe,
} from "../api/overlayRecipes";
import { ToggleSwitch } from "../ToggleSwitch";

const cardSelectedClass =
  "border-[var(--brand-accent)] bg-[#0b111b]/90 ring-1 ring-[var(--brand-accent)]/45 shadow-lg shadow-black/25";
const cardIdleClass =
  "border-[#424753]/50 bg-[#0b111b]/45 hover:border-[#424753]/75 hover:bg-[#0b111b]/65";

function laneLabel(lane: string): string {
  return lane === "real" ? "Real files" : "Placeholders";
}

function typeLabel(recipe: OverlayRecipe): string {
  const media =
    recipe.media_type === "episode" ? "Episode thumbs" : recipe.media_type === "tv" ? "TV" : "Movies";
  const variant = recipe.variant === "coming_soon" ? "Coming soon" : "Released";
  return `${media} · ${variant}`;
}

function formatLastRun(recipe: OverlayRecipe): string {
  if (!recipe.last_run_at) return "Never run";
  try {
    const date = new Date(recipe.last_run_at);
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  } catch {
    return recipe.last_run_at;
  }
}

const OVERLAYS_ROW_GRID =
  "grid grid-cols-[2.25rem_minmax(0,1fr)_minmax(0,11rem)_minmax(0,8.5rem)_2.75rem_7.5rem] items-start gap-x-4";

function OptionCards<K extends string>(props: {
  legend: string;
  intro?: ReactNode;
  options: { key: K; label: string; summary: string; disabled?: boolean }[];
  selected: K;
  onSelect: (key: K) => void;
  columns?: 2 | 3;
}) {
  const grid =
    props.columns === 2 ? "grid grid-cols-1 sm:grid-cols-2 gap-3" : "grid grid-cols-1 sm:grid-cols-3 gap-3";
  return (
    <div className="block text-sm space-y-2">
      <span className="text-slate-300">{props.legend}</span>
      {props.intro ? <div className="text-[13px] leading-relaxed text-slate-400">{props.intro}</div> : null}
      <div className={grid}>
        {props.options.map((opt) => {
          const selected = props.selected === opt.key;
          const disabled = Boolean(opt.disabled);
          return (
            <button
              key={opt.key}
              type="button"
              disabled={disabled}
              onClick={() => props.onSelect(opt.key)}
              className={`flex h-full flex-col rounded-xl border px-4 py-4 text-left transition ${
                disabled
                  ? "cursor-not-allowed border-[#424753]/25 text-slate-600 opacity-55"
                  : selected
                    ? cardSelectedClass
                    : cardIdleClass
              }`}
            >
              <div className="text-[16px] font-headline font-semibold text-white">{opt.label}</div>
              <p className="mt-2 text-[13px] leading-snug text-slate-400">{opt.summary}</p>
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function OverlaysControlPanel(props: {
  accentHex: string;
  themeMode?: ThemeMode;
  onEditStudio: (recipeId: number) => void;
  onOpenPosterLanguageSettings?: () => void;
}) {
  const accentHex = props.accentHex;
  const [recipes, setRecipes] = useState<OverlayRecipe[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [ioMessage, setIoMessage] = useState<string | null>(null);
  const [ioBusy, setIoBusy] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [attachOptions, setAttachOptions] = useState<Record<number, AttachableLibrary[]>>({});
  const [newOpen, setNewOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newLane, setNewLane] = useState<"placeholder" | "real">("placeholder");
  const [newMedia, setNewMedia] = useState<"movie" | "tv" | "episode">("movie");
  const [newVariant, setNewVariant] = useState<"default" | "coming_soon">("default");
  const [laneFilter, setLaneFilter] = useState<"all" | "placeholder" | "real">("all");
  const importInputRef = useRef<HTMLInputElement | null>(null);

  const themeMode = props.themeMode ?? "dark";
  const isLight = themeMode === "light";
  const theme = getCollectionTheme(isLight);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRecipes(await getOverlayRecipes());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const toggleSelected = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const setSelected = (ids: number[], selected: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const id of ids) {
        if (selected) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  };

  const laneCounts = useMemo(() => {
    let placeholder = 0;
    let real = 0;
    for (const r of recipes) {
      if (r.lane === "real") real += 1;
      else placeholder += 1;
    }
    return { placeholder, real };
  }, [recipes]);

  const visibleRecipes = useMemo(() => {
    const filtered = recipes.filter((r) => laneFilter === "all" || r.lane === laneFilter);
    return [...filtered].sort((a, b) => a.name.localeCompare(b.name));
  }, [recipes, laneFilter]);

  const newNameReady = newName.trim().length > 0;
  const newNamePlaceholder =
    newLane === "real" || newVariant === "default" ? "e.g. Released placeholders" : "e.g. Future placeholders";

  const onToggle = async (recipe: OverlayRecipe, enabled: boolean) => {
    setBusyId(recipe.id);
    try {
      await updateOverlayRecipe(recipe, { enabled });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onRun = async (recipeId: number) => {
    setBusyId(recipeId);
    try {
      await runOverlayRecipe(recipeId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onRevert = async (recipeId: number) => {
    setBusyId(recipeId);
    try {
      await revertOverlayRecipe(recipeId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const loadAttachOptions = async (recipeId: number) => {
    setBusyId(recipeId);
    try {
      const libs = await getAttachableLibraries(recipeId);
      setAttachOptions((prev) => ({ ...prev, [recipeId]: libs }));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onAttach = async (recipeId: number, lib: AttachableLibrary) => {
    setBusyId(recipeId);
    try {
      await attachLibraries(recipeId, [lib]);
      await reload();
      setAttachOptions((prev) => {
        const next = { ...prev };
        delete next[recipeId];
        return next;
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onDetach = async (serverType: string, sectionId: string | number) => {
    setBusyId(-1);
    try {
      await detachOverlayLibrary(serverType, sectionId);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const createNew = async () => {
    const name = newName.trim();
    if (!name) {
      setError("Name is required.");
      return;
    }
    const variant = newLane === "real" ? "default" : newVariant;
    setBusyId(-2);
    try {
      const recipe = await createOverlayRecipe({
        name,
        lane: newLane,
        media_type: newMedia,
        variant,
        enabled: true,
        layout_json: { labels: [], grayscale: false },
        overlay_scope: newLane === "real" ? "full_library" : "arr_catalog",
      });
      setNewOpen(false);
      setNewName("");
      setNewLane("placeholder");
      setNewMedia("movie");
      setNewVariant("default");
      props.onEditStudio(recipe.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const handleExport = async (ids: number[]) => {
    if (!ids.length) {
      setError("Select at least one overlay to export.");
      return;
    }
    setIoBusy(true);
    setIoMessage(null);
    setError(null);
    try {
      const bundle = await exportOverlays(ids);
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const stamp = new Date().toISOString().slice(0, 10);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `placeholdarr-overlays-${stamp}.json`;
      anchor.click();
      URL.revokeObjectURL(url);
      const n = (bundle as { overlays?: unknown[] }).overlays?.length ?? ids.length;
      setIoMessage(`Exported ${n} overlay${n === 1 ? "" : "s"}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setIoBusy(false);
    }
  };

  const handleImportFile = async (file: File) => {
    setIoBusy(true);
    setIoMessage(null);
    setError(null);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as unknown;
      const result = await importOverlays(parsed);
      await reload();
      const parts = [`Imported ${result.created_count} new overlay${result.created_count === 1 ? "" : "s"}`];
      if (result.errors.length) {
        parts.push(`${result.errors.length} failed`);
        setError(result.errors.map((e) => `${e.name}: ${e.error}`).join(" · "));
      }
      setIoMessage(parts.join(" · "));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setIoBusy(false);
      if (importInputRef.current) importInputRef.current.value = "";
    }
  };

  const selectedCount = selectedIds.size;
  const selectionBusy = busyId !== null || ioBusy;

  const chip = (active: boolean) =>
    `rounded-full border px-3 py-1 text-[12px] font-headline uppercase tracking-wider transition-colors ${
      active
        ? isLight
          ? "border-slate-900 bg-slate-900 text-white"
          : "border-slate-200 bg-slate-200 text-slate-900"
        : theme.chipInactive
    }`;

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

  const bulkDisabled = selectedCount === 0 || selectionBusy;
  const selectionBarButton = (
    label: string,
    onClick: (() => void) | undefined,
    opts?: { requireSelection?: boolean },
  ) => {
    const needsSelection = opts?.requireSelection !== false;
    return (
      <button
        type="button"
        disabled={(needsSelection && bulkDisabled) || (!onClick) || selectionBusy}
        onClick={onClick}
        className={`rounded-lg border px-2.5 py-1 text-[11px] font-headline uppercase tracking-wider disabled:cursor-not-allowed disabled:opacity-40 ${
          isLight
            ? "border-slate-200 text-slate-700 hover:bg-slate-50"
            : "border-[#424753]/60 text-slate-200 hover:bg-[#1e2430]"
        }`}
      >
        {label}
      </button>
    );
  };

  const runBulkSelected = async () => {
    for (const id of selectedIds) {
      const recipe = recipes.find((r) => r.id === id);
      if (!recipe?.enabled || !(recipe.attachments?.length ?? 0)) continue;
      await onRun(id);
    }
  };

  const setBulkEnabled = async (enabled: boolean) => {
    for (const id of selectedIds) {
      const recipe = recipes.find((r) => r.id === id);
      if (recipe) await onToggle(recipe, enabled);
    }
  };

  const laneBadge = (recipe: OverlayRecipe) => {
    const isReal = recipe.lane === "real";
    const color = isReal
      ? isLight
        ? "border-violet-300 bg-violet-100 text-violet-900"
        : "border-violet-400/45 bg-violet-500/15 text-violet-200"
      : isLight
        ? "border-slate-300 bg-slate-100 text-slate-700"
        : "border-slate-400/40 bg-[#252b36] text-slate-200";
    return (
      <span
        className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-headline uppercase tracking-wider ${color}`}
      >
        {laneLabel(recipe.lane)}
      </span>
    );
  };

  if (loading) {
    return <p className={`text-[14px] ${theme.muted}`}>Loading overlays…</p>;
  }

  return (
    <div className="w-full min-w-[max(100%,52rem)]">
      <div className="mb-1 flex items-center gap-2">
        <div className="h-2 w-2 rounded-full bg-green-500" />
        <span className={`text-[12px] font-headline uppercase tracking-widest ${theme.iconMuted}`}>Poster layouts</span>
      </div>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1
          className={`text-[32px] font-black tracking-tight font-headline ${isLight ? "text-slate-900" : "text-white"}`}
        >
          Overlays
        </h1>
        <div className="flex flex-wrap items-center justify-end gap-2">
          <input
            ref={importInputRef}
            type="file"
            accept="application/json,.json"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void handleImportFile(f);
            }}
          />
          <button
            type="button"
            disabled={ioBusy}
            title="Import overlays from JSON (adds new rows only)"
            onClick={() => importInputRef.current?.click()}
            className={`flex items-center gap-1.5 rounded-lg border px-3 py-2 text-[14px] font-headline uppercase tracking-wider disabled:cursor-not-allowed disabled:opacity-40 ${
              isLight
                ? "border-slate-200 text-slate-700 hover:bg-slate-50"
                : "border-[#424753]/60 text-slate-200 hover:bg-[#1e2430]"
            }`}
          >
            <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
              upload
            </span>
            Import
          </button>
          <button
            type="button"
            className={`flex items-center gap-1.5 rounded-lg px-4 py-2 text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS}`}
            style={accentFilledStyle(accentHex)}
            onClick={() => setNewOpen(true)}
          >
            <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
              add
            </span>
            New overlay
          </button>
        </div>
      </div>

      <p className={`mb-5 max-w-3xl text-[14px] leading-relaxed ${theme.muted}`}>
        Saved layouts and which libraries they apply to. Edit designs in Studio, attach libraries here, then Run now.
        Enabled overlays follow the overlay sync schedule (Settings → Library sync).
        {props.onOpenPosterLanguageSettings ? (
          <>
            {" "}
            <button
              type="button"
              className="underline hover:opacity-90"
              onClick={props.onOpenPosterLanguageSettings}
            >
              Poster language
            </button>{" "}
            is under Settings.
          </>
        ) : null}
      </p>

      {error ? <p className="mb-3 text-[14px] text-red-400">{error}</p> : null}
      {ioMessage ? <p className={`mb-3 text-[14px] ${theme.muted}`}>{ioMessage}</p> : null}

      <div className="flex flex-col gap-5">
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={chip(laneFilter === "all")} onClick={() => setLaneFilter("all")}>
            All ({recipes.length})
          </button>
          <button
            type="button"
            className={chip(laneFilter === "placeholder")}
            onClick={() => setLaneFilter("placeholder")}
          >
            Placeholders ({laneCounts.placeholder})
          </button>
          <button type="button" className={chip(laneFilter === "real")} onClick={() => setLaneFilter("real")}>
            Real files ({laneCounts.real})
          </button>
        </div>

        <section className={`${theme.blockCard} overflow-hidden`}>
          <header className={`flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-4 py-3 ${theme.divider}`}>
            <BrandCheckbox
              checked={visibleRecipes.length > 0 && visibleRecipes.every((r) => selectedIds.has(r.id))}
              size="sm"
              accentHex={accentHex}
              ariaLabel="Select all overlays"
              onChange={() => {
                const ids = visibleRecipes.map((r) => r.id);
                const allSelected = ids.every((id) => selectedIds.has(id));
                setSelected(ids, !allSelected);
              }}
            />
            <span className={`text-[12px] font-headline uppercase tracking-widest ${theme.muted}`}>
              {visibleRecipes.length} overlay{visibleRecipes.length === 1 ? "" : "s"}
              {selectedCount > 0 ? (
                <span className={`ml-2 font-normal normal-case ${isLight ? "text-slate-600" : "text-slate-300"}`}>
                  · {selectedCount} selected
                </span>
              ) : null}
            </span>
            <div className="ml-auto flex flex-wrap items-center gap-1.5">
              {selectionBarButton("Export", () => void handleExport([...selectedIds]))}
              <button
                type="button"
                disabled={selectionBusy || recipes.length === 0}
                onClick={() => void handleExport(recipes.map((r) => r.id))}
                className={`rounded-lg border px-2.5 py-1 text-[11px] font-headline uppercase tracking-wider disabled:cursor-not-allowed disabled:opacity-40 ${
                  isLight
                    ? "border-slate-200 text-slate-700 hover:bg-slate-50"
                    : "border-[#424753]/60 text-slate-200 hover:bg-[#1e2430]"
                }`}
              >
                Export all
              </button>
              {selectionBarButton("Run now", () => void runBulkSelected())}
              {selectionBarButton("Turn on", () => void setBulkEnabled(true))}
              {selectionBarButton("Turn off", () => void setBulkEnabled(false))}
              <button
                type="button"
                disabled={bulkDisabled}
                onClick={() => setSelectedIds(new Set())}
                className={`px-1 text-[11px] uppercase tracking-wider underline disabled:cursor-not-allowed disabled:opacity-40 ${theme.muted}`}
              >
                Clear
              </button>
            </div>
          </header>
          <div className={`${OVERLAYS_ROW_GRID} px-4 py-2 text-[11px] font-headline uppercase tracking-widest ${theme.muted}`}>
            <span className="w-4" />
            <span>Overlay</span>
            <span>Libraries</span>
            <span>Last run</span>
            <span>On</span>
            <span className="w-[7.5rem]" />
          </div>
          <ul className={isLight ? "divide-y divide-slate-200/80" : "divide-y divide-[#424753]/15"}>
            {visibleRecipes.map((recipe) => {
              const attachments = recipe.attachments ?? [];
              const running = busyId === recipe.id;
              const rowBusy = busyId === recipe.id;
              const libNames = attachments
                .map((a) => `${a.library_title || a.section_id} (${a.server_type})`)
                .join(", ");
              return (
                <li
                  key={recipe.id}
                  className={`${OVERLAYS_ROW_GRID} px-4 py-3 ${isLight ? "hover:bg-[#f2f7ff]" : "hover:bg-[#1e2430]/40"}`}
                >
                  <BrandCheckbox
                    checked={selectedIds.has(recipe.id)}
                    size="sm"
                    accentHex={accentHex}
                    ariaLabel={`Select ${recipe.name}`}
                    onChange={() => toggleSelected(recipe.id)}
                  />
                  <button type="button" onClick={() => props.onEditStudio(recipe.id)} className="min-w-0 text-left">
                    <span className="flex min-w-0 items-center gap-2">
                      <span
                        className={`truncate text-[15px] ${isLight ? "text-slate-900 hover:text-sky-800" : "text-slate-100 hover:text-white"}`}
                      >
                        {recipe.name}
                      </span>
                      {laneBadge(recipe)}
                    </span>
                    <span className={`mt-0.5 block truncate text-[12px] ${theme.muted}`}>
                      {typeLabel(recipe)} · {recipe.profile_key}
                    </span>
                  </button>
                  <div className="min-w-0 space-y-1.5 pt-0.5">
                    {attachments.length === 0 ? (
                      <span className={`text-[12px] ${theme.muted}`}>None attached</span>
                    ) : (
                      <span
                        className={`block truncate text-[13px] ${isLight ? "text-slate-600" : "text-slate-400"}`}
                        title={libNames}
                      >
                        {libNames}
                      </span>
                    )}
                    <div className="flex flex-wrap items-center gap-1.5">
                      {attachments.map((att) => (
                        <span key={att.id} className={theme.pinTag}>
                          <span className={`max-w-[8rem] truncate ${theme.pinTitle}`}>
                            {att.library_title || att.section_id}
                          </span>
                          <button
                            type="button"
                            className={theme.iconAction}
                            title="Detach library"
                            disabled={busyId !== null}
                            onClick={() => void onDetach(att.server_type, att.section_id)}
                          >
                            <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                              close
                            </span>
                          </button>
                        </span>
                      ))}
                      <button
                        type="button"
                        disabled={rowBusy}
                        onClick={() => void loadAttachOptions(recipe.id)}
                        className={`rounded-md border border-dashed px-2 py-0.5 text-[11px] font-headline uppercase tracking-wider disabled:opacity-40 ${theme.chipInactive}`}
                      >
                        Attach
                      </button>
                    </div>
                    {attachOptions[recipe.id]?.length ? (
                      <select
                        className={`${theme.selectField} mt-1 max-w-full text-[12px]`}
                        defaultValue=""
                        onChange={(e) => {
                          const idx = Number(e.target.value);
                          const lib = attachOptions[recipe.id]?.[idx];
                          if (lib) void onAttach(recipe.id, lib);
                          e.target.value = "";
                        }}
                      >
                        <option value="" disabled>
                          Choose library
                        </option>
                        {attachOptions[recipe.id].map((lib, i) => (
                          <option key={`${lib.server_type}-${lib.section_id}`} value={String(i)}>
                            {(lib.title || lib.library_title || lib.section_id) + ` (${lib.server_type})`}
                          </option>
                        ))}
                      </select>
                    ) : null}
                  </div>
                  <div className={`min-w-0 pt-0.5 text-[13px] ${isLight ? "text-slate-600" : "text-slate-400"}`}>
                    {formatLastRun(recipe)}
                  </div>
                  <div className="flex pt-1">
                    <ToggleSwitch
                      checked={recipe.enabled}
                      onChange={(enabled) => void onToggle(recipe, enabled)}
                      disabled={rowBusy}
                      accentHex={accentHex}
                      size="sm"
                      ariaLabel={recipe.enabled ? "Disable overlay" : "Enable overlay"}
                    />
                  </div>
                  <div className="flex w-[7.5rem] items-center justify-end gap-1 pt-0.5">
                    <button
                      type="button"
                      disabled={running || rowBusy || !recipe.enabled || attachments.length === 0}
                      onClick={() => void onRun(recipe.id)}
                      className={iconButton("neutral")}
                      title={running ? "Running…" : "Run now"}
                      aria-label={running ? "Running" : "Run now"}
                    >
                      <span className={`material-symbols-outlined ${running ? "animate-spin" : ""}`} style={{ fontSize: 18 }}>
                        {running ? "progress_activity" : "play_arrow"}
                      </span>
                    </button>
                    <button
                      type="button"
                      disabled={rowBusy}
                      onClick={() => props.onEditStudio(recipe.id)}
                      className={iconButton("neutral")}
                      title="Edit in Studio"
                      aria-label="Edit in Studio"
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                        palette
                      </span>
                    </button>
                    {recipe.lane === "real" ? (
                      <button
                        type="button"
                        disabled={rowBusy || attachments.length === 0}
                        onClick={() => void onRevert(recipe.id)}
                        className={iconButton("neutral")}
                        title="Revert to server posters"
                        aria-label="Revert"
                      >
                        <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                          undo
                        </span>
                      </button>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
        {!visibleRecipes.length ? (
          <p className={`text-[14px] ${theme.muted}`}>No overlays match this filter.</p>
        ) : null}
      </div>

      <p className={`mt-4 text-[13px] ${theme.muted}`}>
        Run now applies the layout to attached libraries. Real file overlays upload via your media server API and do not
        change files on disk.
      </p>

      {newOpen ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4 py-8 overflow-y-auto">
          <div className="w-full max-w-2xl space-y-4 my-auto">
            <h3 className="text-lg font-headline uppercase tracking-widest text-white">New overlay</h3>
            <label className="block text-sm space-y-1">
              <span className="text-slate-300">Name</span>
              <input
                className="w-full rounded-lg border border-[#424753]/55 bg-[#0b111b] px-3 py-2 text-slate-100"
                value={newName}
                placeholder={newNamePlaceholder}
                onChange={(e) => setNewName(e.target.value)}
              />
            </label>
            <OptionCards
              legend="Where it applies"
              columns={2}
              selected={newLane}
              onSelect={(key) => {
                setNewLane(key);
                if (key === "real") setNewVariant("default");
              }}
              options={[
                {
                  key: "placeholder",
                  label: "Placeholders",
                  summary: "Creates art files in placeholder folders.",
                },
                {
                  key: "real",
                  label: "Real files",
                  summary: "Applies overlays on your media server via API. Does not change files on disk.",
                },
              ]}
            />
            <OptionCards
              legend="Media type"
              selected={newMedia}
              onSelect={setNewMedia}
              columns={3}
              options={[
                { key: "movie", label: "Movies", summary: "Movie posters in libraries and placeholder movie folders." },
                { key: "tv", label: "TV", summary: "Series posters in TV libraries and placeholder show folders." },
                {
                  key: "episode",
                  label: "Episode thumbs",
                  summary: "Landscape episode thumbnails in TV libraries and placeholder episode folders.",
                },
              ]}
            />
            <OptionCards
              legend="Timing"
              selected={newVariant}
              onSelect={setNewVariant}
              columns={2}
              options={[
                { key: "default", label: "Released", summary: "Art for titles that are out now." },
                {
                  key: "coming_soon",
                  label: "Coming soon",
                  summary:
                    newLane === "real"
                      ? "Placeholder folders only. Real file overlays support released titles."
                      : "Coming Soon art and countdown placeholders in your calendar window.",
                  disabled: newLane === "real",
                },
              ]}
            />
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" className="text-sm px-3 py-2 text-slate-400 hover:text-slate-200" onClick={() => setNewOpen(false)}>
                Cancel
              </button>
              <span
                className="inline-flex"
                title={!newNameReady ? "Enter a name for this overlay" : undefined}
              >
                <button
                  type="button"
                  disabled={busyId === -2 || !newNameReady}
                  className={`px-4 py-2 rounded-lg text-sm font-headline uppercase tracking-wider disabled:cursor-not-allowed disabled:opacity-45 ${FG_ON_ACCENT_TEXT_CLASS}`}
                  style={accentFilledStyle(accentHex)}
                  onClick={() => void createNew()}
                >
                  Create and open Studio
                </button>
              </span>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}