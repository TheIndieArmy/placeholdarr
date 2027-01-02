import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { ThemeMode } from "../brandTypes";
import { FG_ON_ACCENT_TEXT_CLASS, accentFilledStyle } from "../brandAccentUi";
import { BrandCheckbox } from "../BrandCheckbox";
import { ConfirmModal } from "../ConfirmModal";
import { getCollectionTheme } from "../collections/collectionTheme";
import {
  createOverlayRecipe,
  deleteOverlayRecipe,
  exportOverlays,
  getAttachableLibraries,
  getOverlayRecipes,
  importOverlays,
  overlayLibraryKey,
  revertOverlayRecipe,
  runOverlayRecipe,
  setOverlayLibraries,
  updateOverlayRecipe,
  type AttachableLibrary,
  type OverlayLibraryAttachment,
  type OverlayRecipe,
} from "../api/overlayRecipes";
import {
  overlayRecipeDeleteConfirmMessage,
  overlayRecipeRevertConfirmMessage,
} from "./overlayRecipeRevertMessage";
import { ToggleSwitch } from "../ToggleSwitch";
import { fetchJson, getCsrfToken } from "../api/client";
import CopyRecipeLayoutModal from "../settings/CopyRecipeLayoutModal";
import plexIcon from "../assets/services/plex.svg";
import jellyfinIcon from "../assets/services/jellyfin.svg";
import embyIcon from "../assets/services/emby.svg";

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
  "grid grid-cols-[2.25rem_minmax(0,1fr)_minmax(0,10rem)_minmax(0,8.5rem)_2.75rem_7.5rem] items-start gap-x-4";

function overlayAppliesToLabels(recipe: OverlayRecipe): string[] {
  const media =
    recipe.media_type === "episode" ? "Episode thumbs" : recipe.media_type === "tv" ? "TV" : "Movies";
  const timing = recipe.variant === "coming_soon" ? "Coming soon" : "Released";
  return [laneLabel(recipe.lane), media, timing];
}

const LIBRARY_SERVER_SORT_ORDER = ["plex", "emby", "jellyfin"] as const;

const MEDIA_SERVER_GROUPS: { id: string; label: string }[] = [
  { id: "plex", label: "Plex" },
  { id: "emby", label: "Emby" },
  { id: "jellyfin", label: "Jellyfin" },
];

function libraryServerRank(serverType: string): number {
  const st = String(serverType || "plex")
    .trim()
    .toLowerCase();
  const idx = LIBRARY_SERVER_SORT_ORDER.indexOf(st as (typeof LIBRARY_SERVER_SORT_ORDER)[number]);
  return idx === -1 ? LIBRARY_SERVER_SORT_ORDER.length : idx;
}

function sortLibrariesByServerAndName<T extends { server_type: string }>(
  items: T[],
  nameOf: (item: T) => string,
): T[] {
  return [...items].sort((a, b) => {
    const byServer = libraryServerRank(a.server_type) - libraryServerRank(b.server_type);
    if (byServer !== 0) return byServer;
    return nameOf(a).localeCompare(nameOf(b), undefined, { sensitivity: "base" });
  });
}

const MEDIA_SERVER_CHIP: Record<
  string,
  { icon: string; chipClass: string; wellClass: string }
> = {
  plex: {
    icon: plexIcon,
    chipClass: "border-amber-400/50 bg-amber-500/12",
    wellClass: "bg-[#1e2430] ring-1 ring-amber-400/35",
  },
  jellyfin: {
    icon: jellyfinIcon,
    chipClass: "border-cyan-400/50 bg-cyan-500/12",
    wellClass: "bg-[#1e2430] ring-1 ring-cyan-400/40",
  },
  emby: {
    icon: embyIcon,
    chipClass: "border-green-400/50 bg-green-500/12",
    wellClass: "bg-[#1e2430] ring-1 ring-green-400/40",
  },
};

function LibraryAttachmentChip(props: { att: OverlayLibraryAttachment; isLight: boolean }) {
  const server = String(props.att.server_type || "plex").toLowerCase();
  const vis =
    MEDIA_SERVER_CHIP[server] ??
    ({
      icon: plexIcon,
      chipClass: props.isLight ? "border-slate-300 bg-slate-100" : "border-[#424753]/50 bg-[#11161d]",
      wellClass: props.isLight ? "bg-white ring-1 ring-slate-200" : "bg-[#1e2430] ring-1 ring-[#424753]/50",
    } as const);
  const title = props.att.library_title || props.att.section_id;
  return (
    <span
      className={`inline-flex max-w-full items-center gap-1.5 rounded-lg border py-0.5 pl-0.5 pr-2.5 ${vis.chipClass}`}
      title={`${title} (${server})`}
    >
      <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md ${vis.wellClass}`}>
        <img src={vis.icon} alt="" className="h-4 w-4 object-contain" draggable={false} />
      </span>
      <span
        className={`truncate text-[13px] font-medium ${props.isLight ? "text-slate-800" : "text-slate-100"}`}
      >
        {title}
      </span>
    </span>
  );
}

function libraryDisplayName(lib: AttachableLibrary): string {
  return (lib.title || lib.library_title || String(lib.section_id)).trim();
}

function attachmentDisplayName(att: OverlayLibraryAttachment): string {
  return String(att.library_title || att.section_id).trim();
}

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
  const [libraryModal, setLibraryModal] = useState<{
    recipe: OverlayRecipe;
    options: AttachableLibrary[];
    selected: Set<string>;
    loading: boolean;
    saving: boolean;
    saveError: string | null;
  } | null>(null);
  const [librariesRunPrompt, setLibrariesRunPrompt] = useState<{ recipeId: number; name: string } | null>(null);
  const [revertConfirm, setRevertConfirm] = useState<OverlayRecipe | null>(null);
  const [revertConfirmError, setRevertConfirmError] = useState<string | null>(null);
  const [revertDisableRecipe, setRevertDisableRecipe] = useState(false);
  const [reverting, setReverting] = useState(false);
  const [deleteConfirm, setDeleteConfirm] = useState<OverlayRecipe | null>(null);
  const [deleteConfirmError, setDeleteConfirmError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [newOpen, setNewOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newLane, setNewLane] = useState<"placeholder" | "real">("placeholder");
  const [newMedia, setNewMedia] = useState<"movie" | "tv" | "episode">("movie");
  const [newVariant, setNewVariant] = useState<"default" | "coming_soon">("default");
  const [laneFilter, setLaneFilter] = useState<"all" | "placeholder" | "real">("all");
  const importInputRef = useRef<HTMLInputElement | null>(null);
  const [previewModal, setPreviewModal] = useState<{
    recipe: OverlayRecipe;
    loading: boolean;
    error: string | null;
    imageUrl: string | null;
  } | null>(null);
  const previewUrlRef = useRef<string | null>(null);
  const [copyRecipe, setCopyRecipe] = useState<OverlayRecipe | null>(null);
  const [layoutCatalog, setLayoutCatalog] = useState<{
    allowed_tokens?: Record<string, string[]>;
    tokens?: Array<{ name: string; label: string }>;
  } | null>(null);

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

  useEffect(() => {
    return () => {
      if (previewUrlRef.current) {
        URL.revokeObjectURL(previewUrlRef.current);
        previewUrlRef.current = null;
      }
    };
  }, []);

  const closePreviewModal = useCallback(() => {
    if (previewUrlRef.current) {
      URL.revokeObjectURL(previewUrlRef.current);
      previewUrlRef.current = null;
    }
    setPreviewModal(null);
  }, []);

  const openPreviewBake = useCallback(async (recipe: OverlayRecipe) => {
    if (previewUrlRef.current) {
      URL.revokeObjectURL(previewUrlRef.current);
      previewUrlRef.current = null;
    }
    setPreviewModal({ recipe, loading: true, error: null, imageUrl: null });
    try {
      const raw = recipe.layout_json && typeof recipe.layout_json === "object" ? recipe.layout_json : {};
      const labels = Array.isArray((raw as { labels?: unknown[] }).labels) ? (raw as { labels: unknown[] }).labels : [];
      const grayscale = Boolean((raw as { grayscale?: boolean }).grayscale);
      const kind = recipe.media_type === "episode" ? "episode" : recipe.media_type === "tv" ? "series" : "movie";
      const csrf = getCsrfToken();
      const res = await fetch("/api/settings/poster-overlay-preview", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          Accept: "image/jpeg",
          "Content-Type": "application/json",
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
        body: JSON.stringify({
          kind,
          grayscale,
          profile_key: recipe.profile_key,
          labels,
          dim_base: false,
        }),
      });
      if (!res.ok) {
        throw new Error(`Preview failed (${res.status})`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      previewUrlRef.current = url;
      setPreviewModal({ recipe, loading: false, error: null, imageUrl: url });
    } catch (e) {
      setPreviewModal({
        recipe,
        loading: false,
        error: e instanceof Error ? e.message : String(e),
        imageUrl: null,
      });
    }
  }, []);

  const openCopyModal = useCallback(
    async (recipe: OverlayRecipe) => {
      setCopyRecipe(recipe);
      if (!layoutCatalog) {
        try {
          const data = await fetchJson<{
            allowed_tokens?: Record<string, string[]>;
            tokens?: Array<{ name: string; label: string }>;
          }>("/api/settings/poster-layouts");
          setLayoutCatalog({
            allowed_tokens: data?.allowed_tokens,
            tokens: data?.tokens,
          });
        } catch {
          // Non-fatal: modal still works without token filtering metadata.
        }
      }
    },
    [layoutCatalog],
  );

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
    setIoMessage(null);
    setError(null);
    window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
    try {
      const out = await runOverlayRecipe(recipeId);
      window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
      const taskRunId = out.task_run_id ?? out.summary?.task_run_id;
      if (taskRunId) {
        setIoMessage("Run queued. Watch the sidebar pill or Activity → Tasks for progress.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const confirmDelete = async () => {
    if (!deleteConfirm) return;
    const recipeId = deleteConfirm.id;
    const recipeName = deleteConfirm.name;
    const hadLibraries = (deleteConfirm.attachments ?? []).length > 0;
    setDeleting(true);
    setBusyId(recipeId);
    setIoMessage(null);
    setError(null);
    setDeleteConfirmError(null);
    window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
    try {
      const out = await deleteOverlayRecipe(recipeId);
      window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
      setDeleteConfirm(null);
      if (out.task_run_id && hadLibraries) {
        setIoMessage(
          `Removed "${recipeName}". Revert queued for ${out.target_count ?? "attached"} item(s). Watch the sidebar pill or Activity → Tasks.`,
        );
      } else {
        setIoMessage(`Removed "${recipeName}".`);
      }
      setSelectedIds((prev) => {
        const next = new Set(prev);
        next.delete(recipeId);
        return next;
      });
      await reload();
    } catch (e) {
      setDeleteConfirmError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleting(false);
      setBusyId(null);
    }
  };

  const confirmRevert = async () => {
    if (!revertConfirm) return;
    const recipeId = revertConfirm.id;
    setReverting(true);
    setBusyId(recipeId);
    setIoMessage(null);
    setError(null);
    setRevertConfirmError(null);
    window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
    try {
      const out = await revertOverlayRecipe(recipeId, { disable_recipe: revertDisableRecipe });
      window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
      setRevertConfirm(null);
      setRevertConfirmError(null);
      setRevertDisableRecipe(false);
      if (out.recipe_disabled) {
        await reload();
      }
      if (out.task_run_id) {
        setIoMessage(
          out.enqueued
            ? `Revert queued for ${out.target_count ?? "attached"} item(s). Watch the sidebar pill or Activity → Tasks.`
            : "Revert finished (nothing to remove).",
        );
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setRevertConfirmError(msg);
    } finally {
      setReverting(false);
      setBusyId(null);
    }
  };

  const refreshRecipesQuiet = useCallback(async () => {
    try {
      setRecipes(await getOverlayRecipes());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const openLibrariesModal = async (recipe: OverlayRecipe) => {
    setLibraryModal({
      recipe,
      options: [],
      selected: new Set(),
      loading: true,
      saving: false,
      saveError: null,
    });
    setError(null);
    try {
      const fetched = await getAttachableLibraries(recipe.id);
      const byKey = new Map(fetched.map((lib) => [overlayLibraryKey(lib), lib]));
      for (const att of recipe.attachments ?? []) {
        const key = overlayLibraryKey(att);
        if (!byKey.has(key)) {
          byKey.set(key, {
            server_type: att.server_type,
            section_id: att.section_id,
            section_type: att.section_type,
            library_title: att.library_title ?? undefined,
            title: att.library_title ?? undefined,
          });
        }
      }
      const options = sortLibrariesByServerAndName([...byKey.values()], libraryDisplayName);
      const selected = new Set((recipe.attachments ?? []).map(overlayLibraryKey));
      setLibraryModal({ recipe, options, selected, loading: false, saving: false, saveError: null });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setLibraryModal(null);
    }
  };

  const toggleLibraryModalSelection = (key: string) => {
    setLibraryModal((prev) => {
      if (!prev) return prev;
      const next = new Set(prev.selected);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return { ...prev, selected: next };
    });
  };

  const saveLibrariesModal = async () => {
    if (!libraryModal) return;
    setLibraryModal((prev) => (prev ? { ...prev, saving: true, saveError: null } : prev));
    try {
      const chosen = libraryModal.options.filter((lib) => libraryModal.selected.has(overlayLibraryKey(lib)));
      await setOverlayLibraries(libraryModal.recipe, chosen);
      const name = libraryModal.recipe.name;
      const recipeId = libraryModal.recipe.id;
      setLibraryModal(null);
      await refreshRecipesQuiet();
      setLibrariesRunPrompt({ recipeId, name });
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      setLibraryModal((prev) => (prev ? { ...prev, saving: false, saveError: message } : prev));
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

  if (loading) {
    return <p className={`text-[14px] ${theme.muted}`}>Loading overlays…</p>;
  }

  return (
    <div className="w-full min-w-[max(100%,52rem)]">
      <div className="mb-1 flex items-center gap-2">
        <div className="h-2 w-2 rounded-full bg-green-500" />
        <span className={`text-[12px] font-headline uppercase tracking-widest ${theme.iconMuted}`}>Poster layouts</span>
      </div>
      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1 max-w-3xl">
          <h1
            className={`text-[32px] font-black tracking-tight font-headline ${isLight ? "text-slate-900" : "text-white"}`}
          >
            Overlays
          </h1>
          <p className={`mt-1.5 text-[13px] leading-relaxed ${theme.muted}`}>
            Saved layouts and which libraries they apply to. Edit designs in Studio, attach libraries here, then Run now.
            Enabled overlays follow the overlay sync schedule (Settings → Library sync).
          </p>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-2 sm:ml-4">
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
              className={`flex items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS}`}
              style={accentFilledStyle(accentHex)}
              onClick={() => setNewOpen(true)}
            >
              <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                add
              </span>
              New overlay
            </button>
          </div>
          {props.onOpenPosterLanguageSettings ? (
            <button
              type="button"
              className={`flex items-center justify-center gap-1.5 rounded-lg border px-4 py-2 text-[14px] font-headline uppercase tracking-wider ${
                isLight
                  ? "border-slate-200 text-slate-700 hover:bg-slate-50"
                  : "border-[#424753]/60 text-slate-200 hover:bg-[#1e2430]"
              }`}
              onClick={props.onOpenPosterLanguageSettings}
            >
              <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                translate
              </span>
              Poster language
            </button>
          ) : null}
        </div>
      </div>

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
            <span>Applies to</span>
            <span>Last run</span>
            <span>On</span>
            <span className="w-[7.5rem]" />
          </div>
          <ul className={isLight ? "divide-y divide-slate-200/80" : "divide-y divide-[#424753]/15"}>
            {visibleRecipes.map((recipe) => {
              const attachments = sortLibrariesByServerAndName(
                recipe.attachments ?? [],
                attachmentDisplayName,
              );
              const running = busyId === recipe.id;
              const rowBusy = busyId === recipe.id;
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
                  <div className="min-w-0 space-y-2">
                    <button type="button" onClick={() => props.onEditStudio(recipe.id)} className="min-w-0 text-left">
                      <span
                        className={`block truncate text-[15px] ${isLight ? "text-slate-900 hover:text-sky-800" : "text-slate-100 hover:text-white"}`}
                      >
                        {recipe.name}
                      </span>
                      <span className={`mt-0.5 block truncate text-[11px] font-mono ${theme.muted}`} title={recipe.profile_key}>
                        {recipe.profile_key}
                      </span>
                    </button>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {attachments.length === 0 ? (
                        <span className={`text-[13px] ${isLight ? "text-slate-600" : "text-slate-300"}`}>
                          No libraries attached
                        </span>
                      ) : (
                        attachments.map((att) => (
                          <LibraryAttachmentChip key={att.id} att={att} isLight={isLight} />
                        ))
                      )}
                      <button
                        type="button"
                        disabled={rowBusy}
                        onClick={() => void openLibrariesModal(recipe)}
                        className={`rounded-md border border-dashed px-2 py-1 text-[11px] font-headline uppercase tracking-wider disabled:opacity-40 ${theme.chipInactive}`}
                      >
                        {attachments.length === 0 ? "Attach libraries" : "Manage libraries"}
                      </button>
                    </div>
                  </div>
                  <div className="flex min-w-0 flex-col items-start gap-1 pt-0.5">
                    {overlayAppliesToLabels(recipe).map((label) => (
                      <span
                        key={label}
                        className="rounded-full px-2 py-0.5 text-[11px] font-medium leading-snug"
                        style={{ backgroundColor: `${accentHex}26`, color: accentHex }}
                      >
                        {label}
                      </span>
                    ))}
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
                  <div className="grid w-full max-w-[10.5rem] grid-cols-3 justify-items-end gap-x-1 gap-y-1 pt-0.5">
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
                      onClick={() => void openPreviewBake(recipe)}
                      className={iconButton("neutral")}
                      title="Preview bake"
                      aria-label="Preview bake"
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                        visibility
                      </span>
                    </button>
                    <button
                      type="button"
                      disabled={rowBusy || attachments.length === 0}
                      onClick={() => {
                        setRevertDisableRecipe(false);
                        setRevertConfirm(recipe);
                      }}
                      className={iconButton("danger")}
                      title="Revert overlays for this recipe"
                      aria-label="Revert"
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                        undo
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
                    <button
                      type="button"
                      disabled={rowBusy}
                      onClick={() => void openCopyModal(recipe)}
                      className={iconButton("neutral")}
                      title="Copy layout to another recipe"
                      aria-label="Copy layout"
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                        content_copy
                      </span>
                    </button>
                    <button
                      type="button"
                      disabled={rowBusy}
                      onClick={() => {
                        setDeleteConfirmError(null);
                        setDeleteConfirm(recipe);
                      }}
                      className={iconButton("danger")}
                      title="Remove overlay recipe"
                      aria-label="Remove"
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                        delete
                      </span>
                    </button>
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

      {deleteConfirm ? (
        <ConfirmModal
          title="Remove overlay?"
          message={overlayRecipeDeleteConfirmMessage(deleteConfirm)}
          error={deleteConfirmError}
          confirmLabel={deleting ? "Removing…" : "Remove"}
          cancelLabel="Cancel"
          accentHex={accentHex}
          themeMode={themeMode}
          onCancel={() => {
            if (deleting) return;
            setDeleteConfirm(null);
            setDeleteConfirmError(null);
          }}
          onConfirm={() => {
            if (deleting) return;
            void confirmDelete();
          }}
        />
      ) : null}

      {revertConfirm ? (
        <ConfirmModal
          title="Revert overlays?"
          message={overlayRecipeRevertConfirmMessage(revertConfirm)}
          error={revertConfirmError}
          confirmLabel={reverting ? "Reverting…" : "Revert"}
          cancelLabel="Cancel"
          accentHex={accentHex}
          themeMode={themeMode}
          onCancel={() => {
            if (reverting) return;
            setRevertConfirm(null);
            setRevertConfirmError(null);
            setRevertDisableRecipe(false);
          }}
          onConfirm={() => {
            if (reverting) return;
            void confirmRevert();
          }}
        >
          <label className={`mt-3 flex cursor-pointer items-start gap-2 text-[14px] ${theme.muted}`}>
            <input
              type="checkbox"
              className="mt-0.5"
              checked={revertDisableRecipe}
              disabled={reverting}
              onChange={(e) => setRevertDisableRecipe(e.target.checked)}
            />
            <span>Also disable this overlay so scheduled syncs do not re-apply it</span>
          </label>
        </ConfirmModal>
      ) : null}

      {librariesRunPrompt ? (
        <ConfirmModal
          title="Libraries saved"
          message={`"${librariesRunPrompt.name}" is linked to your selected libraries. Run it now, or wait for the overlay sync schedule.`}
          accentHex={accentHex}
          themeMode={themeMode}
          cancelLabel="Wait"
          confirmLabel="Run now"
          onCancel={() => setLibrariesRunPrompt(null)}
          onConfirm={() => {
            const id = librariesRunPrompt.recipeId;
            setLibrariesRunPrompt(null);
            void onRun(id);
          }}
        />
      ) : null}

      {libraryModal ? (
        <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/70 backdrop-blur-sm px-4 py-8 overflow-y-auto">
          <div className={`w-full max-w-lg ${theme.blockCard} my-auto overflow-hidden`}>
            <div className={`border-b px-5 py-4 ${theme.divider}`}>
              <h3 className={`text-[18px] font-bold font-headline ${isLight ? "text-slate-900" : "text-white"}`}>
                Libraries for {libraryModal.recipe.name}
              </h3>
              <p className={`mt-1 text-[14px] leading-relaxed ${theme.muted}`}>
                Choose which libraries use this overlay. Changes apply when you save.
              </p>
              {libraryModal.recipe.lane === "real" &&
              libraryModal.recipe.media_type === "episode" &&
              libraryModal.selected.size > 0 ? (
                <p className="mt-3 text-[13px] leading-relaxed text-amber-200/90 border border-amber-500/35 rounded-lg px-3 py-2">
                  Real episode overlays upload one landscape thumb per episode in each selected TV library. The first
                  run can take a long time when a library has many episodes.
                </p>
              ) : null}
            </div>
            <div className="max-h-[min(28rem,60vh)] overflow-y-auto px-5 py-4 space-y-4">
              {libraryModal.loading ? (
                <p className={`text-[14px] ${theme.muted}`}>Loading libraries…</p>
              ) : libraryModal.options.length === 0 ? (
                <p className={`text-[14px] ${theme.muted}`}>No matching libraries are configured for this overlay.</p>
              ) : (
                MEDIA_SERVER_GROUPS.map((group) => {
                  const libs = libraryModal.options.filter(
                    (lib) => String(lib.server_type).toLowerCase() === group.id,
                  );
                  if (!libs.length) return null;
                  return (
                    <div key={group.id} className="space-y-2">
                      <p className={theme.sectionLabel}>{group.label}</p>
                      <ul className="space-y-2">
                        {libs.map((lib) => {
                          const key = overlayLibraryKey(lib);
                          return (
                            <li key={key}>
                              <label
                                className={`flex cursor-pointer items-start gap-2.5 rounded-lg border px-3 py-2 ${
                                  isLight ? "border-slate-200/80" : "border-[#424753]/40"
                                }`}
                              >
                                <BrandCheckbox
                                  checked={libraryModal.selected.has(key)}
                                  size="sm"
                                  accentHex={accentHex}
                                  themeMode={themeMode}
                                  align="start"
                                  ariaLabel={`Attach ${libraryDisplayName(lib)}`}
                                  onChange={() => toggleLibraryModalSelection(key)}
                                />
                                <span className="min-w-0 pt-0.5">
                                  <span
                                    className={`block text-[14px] ${isLight ? "text-slate-900" : "text-slate-100"}`}
                                  >
                                    {libraryDisplayName(lib)}
                                  </span>
                                  <span className={`text-[12px] capitalize ${theme.muted}`}>{lib.section_type}</span>
                                </span>
                              </label>
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  );
                })
              )}
            </div>
            <div className={`border-t px-5 py-4 space-y-3 ${theme.divider}`}>
              {libraryModal.saveError ? (
                <p className="text-[14px] leading-snug text-red-400" role="alert">
                  {libraryModal.saveError}
                </p>
              ) : null}
              <div className="flex flex-wrap justify-end gap-3">
              <button
                type="button"
                disabled={libraryModal.saving}
                onClick={() => setLibraryModal(null)}
                className={theme.cancelButton}
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={libraryModal.loading || libraryModal.saving}
                className={`px-4 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider disabled:opacity-45 ${FG_ON_ACCENT_TEXT_CLASS}`}
                style={accentFilledStyle(accentHex)}
                onClick={() => void saveLibrariesModal()}
              >
                {libraryModal.saving ? "Saving…" : "Save libraries"}
              </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}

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

      {previewModal ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4"
          onClick={(e) => {
            if (e.target === e.currentTarget && !previewModal.loading) closePreviewModal();
          }}
        >
          <div className="flex max-h-[92vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-[#424753]/40 bg-[#171c22]">
            <div className="shrink-0 border-b border-[#424753]/30 px-5 py-4 flex items-center justify-between gap-3">
              <div>
                <h3 className="text-[18px] font-bold text-white font-headline">
                  Preview bake · {previewModal.recipe.name}
                </h3>
                <p className="ui-field-description mt-0.5">
                  {laneLabel(previewModal.recipe.lane)} · {typeLabel(previewModal.recipe)}
                </p>
              </div>
              <button
                type="button"
                onClick={closePreviewModal}
                className="text-sm px-3 py-1.5 rounded-lg border border-white/15 text-slate-300 hover:text-white hover:bg-white/5"
              >
                Close
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
              {previewModal.loading ? (
                <div className="flex min-h-[16rem] items-center justify-center text-[13px] text-slate-400">
                  Building preview…
                </div>
              ) : previewModal.error ? (
                <p className="text-[13px] text-red-400">{previewModal.error}</p>
              ) : previewModal.imageUrl ? (
                <div className="flex flex-col items-center justify-center gap-5 sm:flex-row sm:flex-wrap sm:items-end sm:justify-center sm:gap-5">
                  <div className="flex flex-col items-center gap-2 min-w-0">
                    <img
                      src={previewModal.imageUrl}
                      alt="Preview bake large"
                      className={`h-auto max-h-[70vh] rounded-lg border border-[#424753]/40 ${
                        previewModal.recipe.media_type === "episode"
                          ? "w-full max-w-[28rem] aspect-video object-contain"
                          : "w-auto max-w-[min(100%,28rem)] aspect-[2/3] object-contain"
                      }`}
                    />
                    <span className="text-[11px] font-headline uppercase tracking-wider text-slate-500">Large</span>
                  </div>
                  <div className="flex shrink-0 flex-col items-center gap-4">
                    <div className="flex flex-col items-center gap-2">
                      <img
                        src={previewModal.imageUrl}
                        alt="Preview bake small"
                        width={199}
                        height={previewModal.recipe.media_type === "episode" ? 112 : 307}
                        className={`h-auto rounded-lg border border-[#424753]/40 ${
                          previewModal.recipe.media_type === "episode"
                            ? "w-[199px] aspect-video object-contain"
                            : "w-[199px] aspect-[2/3] object-contain"
                        }`}
                      />
                      <span className="text-[11px] font-headline uppercase tracking-wider text-slate-500">Small</span>
                    </div>
                    <div className="flex flex-col items-center gap-2">
                      <img
                        src={previewModal.imageUrl}
                        alt="Preview bake medium"
                        width={280}
                        height={previewModal.recipe.media_type === "episode" ? 158 : 420}
                        className={`h-auto rounded-lg border border-[#424753]/40 ${
                          previewModal.recipe.media_type === "episode"
                            ? "w-[280px] aspect-video object-contain"
                            : "w-[280px] aspect-[2/3] object-contain"
                        }`}
                      />
                      <span className="text-[11px] font-headline uppercase tracking-wider text-slate-500">Medium</span>
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {copyRecipe ? (
        <CopyRecipeLayoutModal
          open={true}
          onClose={() => setCopyRecipe(null)}
          accentHex={accentHex}
          themeMode={themeMode}
          currentRecipeId={copyRecipe.id}
          currentRecipeName={copyRecipe.name}
          sourceLabelCount={
            copyRecipe.layout_json &&
            typeof copyRecipe.layout_json === "object" &&
            Array.isArray((copyRecipe.layout_json as { labels?: unknown[] }).labels)
              ? (copyRecipe.layout_json as { labels: unknown[] }).labels.length
              : 0
          }
          evaluateCopy={(destProfileKey) => {
            const raw = copyRecipe.layout_json && typeof copyRecipe.layout_json === "object" ? copyRecipe.layout_json : {};
            const sourceLabels = Array.isArray((raw as { labels?: Array<Record<string, unknown>> }).labels)
              ? (raw as { labels: Array<Record<string, unknown>> }).labels
              : [];
            const grayscale = Boolean((raw as { grayscale?: boolean }).grayscale);
            const allowed = new Set(layoutCatalog?.allowed_tokens?.[destProfileKey] || []);
            const tokenMeta = layoutCatalog?.tokens || [];
            const droppedNames: string[] = [];
            const kept: Array<Record<string, unknown>> = [];
            for (const label of sourceLabels) {
              const rawTok = String(label?.token || "");
              const tok = rawTok === "Banner" ? "FillRectangle" : rawTok;
              if (allowed.size === 0 || allowed.has(tok)) {
                kept.push(JSON.parse(JSON.stringify(label)));
              } else {
                const display =
                  tok === "FillRectangle"
                    ? "Fill rectangle"
                    : tok === "Custom"
                      ? tokenMeta.find((t) => t.name === tok)?.label || "Text"
                      : tokenMeta.find((t) => t.name === tok)?.label || tok;
                droppedNames.push(display);
              }
            }
            return {
              profile: { labels: kept, grayscale },
              droppedNames,
            };
          }}
          onCopied={(message) => {
            setIoMessage(message);
            void reload();
          }}
        />
      ) : null}
    </div>
  );
}