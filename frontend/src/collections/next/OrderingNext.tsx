import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import {
  applyCollectionHubs,
  getCollectionHubs,
  getCollectionPlexSections,
  type CollectionHubPromoteCandidate,
  type CollectionHubRow,
} from "../../api/collections";
import { FG_ON_ACCENT_TEXT_CLASS, accentFilledStyle } from "../../brandAccentUi";
import type { ThemeMode } from "../../brandTypes";
import type { PlexSectionOption } from "../../types/api";
import { getCollectionTheme } from "../collectionTheme";
import { StickyActionBar } from "./StickyActionBar";
import { HubRowPreview } from "./HubRowPreview";

type VisKey = "library" | "home" | "shared";

type DraftHub = CollectionHubRow & {
  library: boolean;
  home: boolean;
  shared: boolean;
  removed: boolean;
  /** Not yet on Plex Recommended rows; apply will promote then place. */
  pending?: boolean;
};

type SectionDraft = {
  original: DraftHub[];
  draft: DraftHub[];
  candidates: CollectionHubPromoteCandidate[];
  loading: boolean;
  loadError: string | null;
  loaded: boolean;
};

type AddSlot = { sectionId: number; insertBefore: number };

const VIS_PILLS: { key: VisKey; label: string; hint: string }[] = [
  { key: "library", label: "Recommended", hint: "Library Recommended tab" },
  { key: "home", label: "Home", hint: "Your Plex Home" },
  { key: "shared", label: "Shared", hint: "Shared users' Home" },
];

const EMPTY_SECTION: SectionDraft = {
  original: [],
  draft: [],
  candidates: [],
  loading: false,
  loadError: null,
  loaded: false,
};

function toDraft(hub: CollectionHubRow): DraftHub {
  return {
    ...hub,
    library: Boolean(hub.promoted_to_recommended),
    home: Boolean(hub.promoted_to_home),
    shared: Boolean(hub.promoted_to_shared),
    removed: false,
    pending: false,
  };
}

function pendingDraftFromCandidate(c: CollectionHubPromoteCandidate): DraftHub {
  return {
    identifier: `pending:${c.rating_key}`,
    title: c.title,
    rating_key: c.rating_key,
    promoted_to_recommended: true,
    promoted_to_home: false,
    promoted_to_shared: false,
    deletable: true,
    placeholdarr_owned: Boolean(c.placeholdarr_owned),
    recipe_id: c.recipe_id ?? null,
    recipe_name: c.recipe_name ?? null,
    library: true,
    home: false,
    shared: false,
    removed: false,
    pending: true,
  };
}

function reorderToInsertBefore<T>(list: T[], from: number, insertBefore: number): T[] {
  if (from < 0 || from >= list.length) return list;
  let target = Math.max(0, Math.min(insertBefore, list.length));
  const next = [...list];
  const [item] = next.splice(from, 1);
  if (from < target) target -= 1;
  next.splice(target, 0, item);
  return next;
}

function sectionPending(state: SectionDraft) {
  const originalById = new Map(state.original.map((row) => [row.identifier, row]));
  const keptDraft = state.draft.filter((d) => !d.removed);
  const existingDraft = keptDraft.filter((d) => !d.pending);
  const keptOriginal = state.original.filter((o) =>
    existingDraft.some((d) => d.identifier === o.identifier),
  );
  const moved = new Set<string>();
  // Compare existing hubs in their draft order (pending rows excluded) to originals still kept.
  existingDraft.forEach((row, index) => {
    if (keptOriginal[index]?.identifier !== row.identifier) moved.add(row.identifier);
  });
  const visibility = new Set<string>();
  for (const row of existingDraft) {
    const before = originalById.get(row.identifier);
    if (before && (before.library !== row.library || before.home !== row.home || before.shared !== row.shared)) {
      visibility.add(row.identifier);
    }
  }
  const removed = state.draft.filter((d) => d.removed && !d.pending).map((d) => d.identifier);
  const add = keptDraft.filter((d) => d.pending).length;
  return {
    moved,
    visibility,
    removed,
    add,
    dirty: moved.size > 0 || visibility.size > 0 || removed.length > 0 || add > 0,
  };
}

export function OrderingNext(props: {
  accent: { hex: string; icon: string };
  themeMode: ThemeMode;
  onOpenPlexSettings?: () => void;
  /** Return to the Collections list (recipes). */
  onBack?: () => void;
  onOpenRecipes?: () => void;
}) {
  const accentHex = props.accent.hex;
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);

  const [sections, setSections] = useState<PlexSectionOption[]>([]);
  const [sectionsError, setSectionsError] = useState<string | null>(null);
  const [sectionsLoaded, setSectionsLoaded] = useState(false);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());
  const [bySection, setBySection] = useState<Record<number, SectionDraft>>({});
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [applyOk, setApplyOk] = useState<string | null>(null);
  const [addSlot, setAddSlot] = useState<AddSlot | null>(null);
  const [addQuery, setAddQuery] = useState("");
  const [dragSectionId, setDragSectionId] = useState<number | null>(null);
  const [dragFrom, setDragFrom] = useState<number | null>(null);
  const [insertBefore, setInsertBefore] = useState<number | null>(null);
  const dragSectionRef = useRef<number | null>(null);
  const dragFromRef = useRef<number | null>(null);
  const insertBeforeRef = useRef<number | null>(null);
  const addSlotRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    getCollectionPlexSections()
      .then((payload) => {
        setSections(payload.sections);
        setSectionsError(null);
      })
      .catch((err) => {
        setSections([]);
        setSectionsError(err instanceof Error ? err.message : "Plex libraries unavailable");
      })
      .finally(() => setSectionsLoaded(true));
  }, []);

  const patchSection = useCallback((sectionId: number, patch: Partial<SectionDraft> | ((prev: SectionDraft) => SectionDraft)) => {
    setBySection((prev) => {
      const current = prev[sectionId] ?? EMPTY_SECTION;
      const next = typeof patch === "function" ? patch(current) : { ...current, ...patch };
      return { ...prev, [sectionId]: next };
    });
  }, []);

  const loadSection = useCallback(
    async (sectionId: number, { force = false }: { force?: boolean } = {}) => {
      let shouldSkip = false;
      setBySection((prev) => {
        const current = prev[sectionId] ?? EMPTY_SECTION;
        if (!force && current.loaded && !current.loadError) {
          shouldSkip = true;
          return prev;
        }
        return { ...prev, [sectionId]: { ...current, loading: true, loadError: null } };
      });
      if (shouldSkip) return;
      try {
        const snap = await getCollectionHubs(sectionId);
        const rows = (snap.hubs || []).map(toDraft);
        patchSection(sectionId, {
          original: rows,
          draft: rows,
          candidates: snap.promote_candidates || [],
          loading: false,
          loadError: null,
          loaded: true,
        });
        setAddSlot((prev) => (prev?.sectionId === sectionId ? null : prev));
      } catch (err) {
        patchSection(sectionId, {
          original: [],
          draft: [],
          candidates: [],
          loading: false,
          loadError: err instanceof Error ? err.message : "Failed to load hubs from Plex",
          loaded: true,
        });
      }
    },
    [patchSection],
  );

  const toggleExpanded = (sectionId: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(sectionId)) next.delete(sectionId);
      else next.add(sectionId);
      return next;
    });
    setApplyOk(null);
  };

  useEffect(() => {
    for (const id of expandedIds) {
      void loadSection(id);
    }
  }, [expandedIds, loadSection]);

  useEffect(() => {
    if (addSlot == null) return;
    const onDown = (event: MouseEvent) => {
      if (!addSlotRef.current?.contains(event.target as Node)) {
        setAddSlot(null);
        setAddQuery("");
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [addSlot]);

  const queueAddAt = (sectionId: number, insertBeforeIndex: number, c: CollectionHubPromoteCandidate) => {
    patchSection(sectionId, (prev) => {
      const already = prev.draft.some(
        (d) => !d.removed && (d.rating_key === c.rating_key || d.identifier === `pending:${c.rating_key}`),
      );
      if (already) return prev;
      const next = [...prev.draft];
      const at = Math.max(0, Math.min(insertBeforeIndex, next.length));
      next.splice(at, 0, pendingDraftFromCandidate(c));
      return { ...prev, draft: next };
    });
    setAddSlot(null);
    setAddQuery("");
    setApplyOk(null);
  };

  const dirtySections = useMemo(() => {
    const ids: number[] = [];
    for (const [key, state] of Object.entries(bySection)) {
      if (sectionPending(state).dirty) ids.push(Number(key));
    }
    return ids;
  }, [bySection]);

  const dirty = dirtySections.length > 0;

  const pendingSummary = useMemo(() => {
    let moved = 0;
    let visibility = 0;
    let add = 0;
    let removed = 0;
    for (const id of dirtySections) {
      const p = sectionPending(bySection[id] ?? EMPTY_SECTION);
      moved += p.moved.size;
      visibility += p.visibility.size;
      add += p.add;
      removed += p.removed.length;
    }
    return [
      moved ? `${moved} moved` : null,
      visibility ? `${visibility} visibility` : null,
      add ? `${add} to add` : null,
      removed ? `${removed} to remove` : null,
    ].filter(Boolean);
  }, [bySection, dirtySections]);

  const finishDrag = () => {
    dragSectionRef.current = null;
    dragFromRef.current = null;
    insertBeforeRef.current = null;
    setDragSectionId(null);
    setDragFrom(null);
    setInsertBefore(null);
  };

  const setInsertSlot = (slot: number) => {
    insertBeforeRef.current = slot;
    setInsertBefore((prev) => (prev === slot ? prev : slot));
  };

  const onDragStart = (sectionId: number, index: number, event: DragEvent) => {
    dragSectionRef.current = sectionId;
    dragFromRef.current = index;
    setDragSectionId(sectionId);
    setDragFrom(index);
    setInsertSlot(index);
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", `${sectionId}:${index}`);
    const row = (event.currentTarget as HTMLElement).closest("li");
    if (row instanceof HTMLElement) {
      try {
        event.dataTransfer.setDragImage(row, 28, Math.min(24, row.offsetHeight / 2));
      } catch {
        /* browser may reject custom drag images */
      }
    }
  };

  const onDragOverRow = (sectionId: number, index: number, event: DragEvent) => {
    if (dragSectionRef.current != null && dragSectionRef.current !== sectionId) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
    setInsertSlot(event.clientY < rect.top + rect.height / 2 ? index : index + 1);
  };

  const onDrop = (sectionId: number, event: DragEvent) => {
    event.preventDefault();
    const from = dragFromRef.current;
    const slot = insertBeforeRef.current;
    const dragSid = dragSectionRef.current;
    finishDrag();
    if (dragSid !== sectionId || from == null || slot == null || slot === from || slot === from + 1) return;
    patchSection(sectionId, (prev) => ({
      ...prev,
      draft: reorderToInsertBefore(prev.draft, from, slot),
    }));
    setApplyOk(null);
  };

  const move = (sectionId: number, index: number, delta: -1 | 1) => {
    const state = bySection[sectionId] ?? EMPTY_SECTION;
    const target = index + delta;
    if (target < 0 || target >= state.draft.length) return;
    patchSection(sectionId, (prev) => ({
      ...prev,
      draft: reorderToInsertBefore(prev.draft, index, delta > 0 ? target + 1 : target),
    }));
    setApplyOk(null);
  };

  const toggleVis = (sectionId: number, identifier: string, key: VisKey) => {
    patchSection(sectionId, (prev) => ({
      ...prev,
      draft: prev.draft.map((row) => (row.identifier === identifier ? { ...row, [key]: !row[key] } : row)),
    }));
    setApplyOk(null);
  };

  const setRemoved = (sectionId: number, identifier: string, removed: boolean) => {
    patchSection(sectionId, (prev) => ({
      ...prev,
      draft: prev.draft.map((row) => (row.identifier === identifier ? { ...row, removed } : row)),
    }));
    setApplyOk(null);
  };

  const discard = () => {
    setBySection((prev) => {
      const next = { ...prev };
      for (const id of dirtySections) {
        const state = next[id];
        if (!state) continue;
        next[id] = { ...state, draft: state.original };
      }
      return next;
    });
    setAddSlot(null);
    setAddQuery("");
    setApplyError(null);
    setApplyOk(null);
  };

  const handleApply = async () => {
    if (!dirtySections.length) return;
    setApplying(true);
    setApplyError(null);
    setApplyOk(null);
    const errors: string[] = [];
    try {
      for (const sectionId of dirtySections) {
        const state = bySection[sectionId] ?? EMPTY_SECTION;
        const pending = sectionPending(state);
        const kept = state.draft.filter((row) => !row.removed);
        const promoteKeys = kept.filter((row) => row.pending && row.rating_key).map((row) => String(row.rating_key));
        try {
          const result = await applyCollectionHubs({
            plex_section_id: sectionId,
            ordered_identifiers: kept.map((r) => (r.pending && r.rating_key ? String(r.rating_key) : r.identifier)),
            visibility: kept.map((row) =>
              row.pending
                ? {
                    rating_key: row.rating_key ? String(row.rating_key) : undefined,
                    library: row.library,
                    home: row.home,
                    shared: row.shared,
                  }
                : {
                    identifier: row.identifier,
                    library: row.library,
                    home: row.home,
                    shared: row.shared,
                  },
            ),
            promote_rating_keys: promoteKeys,
            demote_identifiers: pending.removed,
          });
          if (result.hubs) {
            const rows = result.hubs.map(toDraft);
            patchSection(sectionId, {
              original: rows,
              draft: rows,
              candidates: result.promote_candidates ?? state.candidates,
              loaded: true,
              loadError: null,
              loading: false,
            });
          } else {
            await loadSection(sectionId, { force: true });
          }
          if (result.errors?.length) errors.push(...result.errors);
          else if (!result.ok) errors.push(result.reorder?.error || `Apply failed for library ${sectionId}`);
        } catch (err) {
          errors.push(err instanceof Error ? err.message : `Apply failed for library ${sectionId}`);
        }
      }
      if (errors.length) setApplyError(errors.join("; "));
      else setApplyOk("Applied to Plex. Collection sync never changes this order or visibility.");
    } finally {
      setApplying(false);
    }
  };

  const backControl = props.onBack ? (
    <button
      type="button"
      onClick={props.onBack}
      className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-[14px] font-headline uppercase tracking-wider transition-colors ${
        isLight
          ? "border-slate-200 text-slate-700 hover:bg-slate-50"
          : "border-[#424753]/60 text-slate-200 hover:bg-[#1e2430]"
      }`}
      title="Back to Collections"
    >
      <span className="material-symbols-outlined leading-none" style={{ fontSize: 18 }}>
        arrow_back
      </span>
      Back to Collections
    </button>
  ) : null;

  if (sectionsLoaded && !sections.length) {
    return (
      <div className="w-full min-w-[max(100%,40rem)]">
        {backControl ? <div className="mb-4">{backControl}</div> : null}
        <div className={`${theme.blockCard} p-12 text-center`}>
          <p className={`text-[18px] font-headline ${isLight ? "text-slate-900" : "text-white"}`}>Plex required</p>
          <p className={`mt-2 text-[14px] ${theme.muted}`}>
            Connect Plex under Settings → Media Integrations. Admin Plex Pass is required for hub management.
          </p>
          {props.onOpenPlexSettings ? (
            <button
              type="button"
              onClick={props.onOpenPlexSettings}
              className={`mt-5 rounded-lg px-4 py-2 text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS}`}
              style={accentFilledStyle(accentHex)}
            >
              Connect Plex
            </button>
          ) : null}
          {sectionsError ? <p className={`mt-4 text-[12px] ${theme.muted}`}>{sectionsError}</p> : null}
        </div>
      </div>
    );
  }

  return (
    <div className="w-full min-w-[max(100%,40rem)] pb-24">
      <div className="mb-1 flex items-center gap-2">
        <div className="h-2 w-2 rounded-full bg-green-500" />
        <span className={`text-[12px] font-headline uppercase tracking-widest ${theme.iconMuted}`}>
          Where collections appear in Plex
        </span>
      </div>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
        <h1 className={`text-[32px] font-black tracking-tight font-headline ${isLight ? "text-slate-900" : "text-white"}`}>
          Ordering
        </h1>
        {backControl}
      </div>
      <p className={`mb-2 max-w-2xl text-[14px] leading-relaxed ${theme.muted}`}>
        Expand a library to manage its Recommended rows and Home / Shared visibility. Changes stay pending until you
        apply them, and collection sync never overwrites them.
      </p>
      <p className={`mb-5 max-w-2xl text-[13px] leading-relaxed ${theme.muted}`}>
        <span className={`font-medium ${isLight ? "text-amber-800" : "text-amber-200"}`}>
          Plex Pass required to use this feature.
        </span>{" "}
        Without it, collections still appear under each library&apos;s Collections tab.
      </p>

      {applyError ? <p className={`mb-3 text-[13px] ${isLight ? "text-red-700" : "text-red-300"}`}>{applyError}</p> : null}
      {applyOk ? <p className={`mb-3 text-[13px] ${isLight ? "text-emerald-700" : "text-emerald-300"}`}>{applyOk}</p> : null}

      <div className={`${theme.blockCard} overflow-visible divide-y ${isLight ? "divide-slate-200/80" : "divide-[#424753]/20"}`}>
        {sections.map((section) => {
          const expanded = expandedIds.has(section.id);
          const state = bySection[section.id] ?? EMPTY_SECTION;
          const pending = sectionPending(state);
          const queuedKeys = new Set(
            state.draft.filter((d) => !d.removed && d.rating_key).map((d) => String(d.rating_key)),
          );
          const slotOpen = addSlot?.sectionId === section.id;
          const slotIndex = slotOpen ? addSlot.insertBefore : -1;
          const addMatches = (() => {
            if (!slotOpen) return [];
            const q = addQuery.trim().toLowerCase();
            return state.candidates
              .filter((c) => !queuedKeys.has(c.rating_key))
              .filter((c) => !q || c.title.toLowerCase().includes(q))
              .slice(0, 30);
          })();

          const renderAddSlot = (insertBeforeIndex: number) => {
            const open = slotOpen && slotIndex === insertBeforeIndex;
            const canAdd = state.candidates.some((c) => !queuedKeys.has(c.rating_key));
            const hideLine = open || dragSectionId === section.id;
            return (
              <div
                key={`slot-${section.id}-${insertBeforeIndex}`}
                ref={open ? addSlotRef : undefined}
                className={`group/slot relative px-3 ${open ? "z-30" : "z-0"}`}
                style={{ ["--slot-accent" as string]: accentHex }}
              >
                <div
                  className={`relative flex items-center justify-center ${
                    open ? "min-h-[2.75rem] py-2" : "h-7"
                  }`}
                >
                  {!hideLine ? (
                    <>
                      <div
                        className={`pointer-events-none absolute inset-x-8 top-1/2 h-px -translate-y-1/2 transition-opacity group-hover/slot:opacity-0 ${
                          isLight ? "bg-slate-200/70" : "bg-[#424753]/40"
                        }`}
                      />
                      <div
                        className="pointer-events-none absolute inset-x-8 top-1/2 h-px -translate-y-1/2 opacity-0 transition-opacity group-hover/slot:opacity-100"
                        style={{ backgroundColor: accentHex }}
                      />
                    </>
                  ) : null}
                  {open ? (
                    <div className="relative z-20 w-full max-w-md">
                      <div className="relative">
                        <span
                          className={`material-symbols-outlined pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 ${theme.iconMuted}`}
                          style={{ fontSize: 18 }}
                        >
                          add
                        </span>
                        <input
                          autoFocus
                          className={`${theme.field} w-full pl-8`}
                          placeholder={
                            canAdd ? "Search collections to add…" : "No collections left to add"
                          }
                          disabled={!canAdd || state.loading}
                          value={addQuery}
                          onChange={(e) => setAddQuery(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Escape") {
                              setAddSlot(null);
                              setAddQuery("");
                            }
                          }}
                        />
                      </div>
                      {addMatches.length ? (
                        <div
                          className={`${theme.dropdown} absolute inset-x-0 top-full z-40 mt-1 max-h-64 overflow-y-auto`}
                        >
                          {addMatches.map((c) => (
                            <button
                              key={c.rating_key}
                              type="button"
                              onClick={() => queueAddAt(section.id, insertBeforeIndex, c)}
                              className={`${theme.dropdownItem} items-center gap-2 px-3 py-2`}
                            >
                              <span className="min-w-0 flex-1 truncate text-[13px]">{c.title}</span>
                              {c.placeholdarr_owned ? (
                                <span className="shrink-0 text-[11px]" style={{ color: accentHex }}>
                                  {c.recipe_name ?? "Placeholdarr"}
                                </span>
                              ) : null}
                            </button>
                          ))}
                        </div>
                      ) : canAdd && addQuery.trim() ? (
                        <p className={`mt-1 px-1 text-[12px] ${theme.muted}`}>No matching collections</p>
                      ) : null}
                    </div>
                  ) : (
                    <button
                      type="button"
                      disabled={state.loading || !canAdd}
                      onClick={() => {
                        setAddSlot({ sectionId: section.id, insertBefore: insertBeforeIndex });
                        setAddQuery("");
                      }}
                      className={`relative z-10 h-5 w-5 shrink-0 rounded-full border p-0 transition-colors disabled:pointer-events-none disabled:opacity-30 group-hover/slot:border-[color:var(--slot-accent)] group-hover/slot:bg-[color:var(--slot-accent)] group-hover/slot:text-white ${
                        isLight
                          ? "border-slate-300 bg-white text-slate-500"
                          : "border-[#5a6578] bg-[#151a21] text-slate-400"
                      }`}
                      title={canAdd ? "Add a collection row here" : "No collections left to add"}
                      aria-label="Add a collection row here"
                    >
                      <span
                        aria-hidden
                        className="pointer-events-none absolute left-1/2 top-1/2 block h-[9px] w-[9px] -translate-x-1/2 -translate-y-1/2"
                      >
                        <span className="absolute left-0 right-0 top-1/2 h-[1.5px] -translate-y-1/2 rounded-full bg-current" />
                        <span className="absolute top-0 bottom-0 left-1/2 w-[1.5px] -translate-x-1/2 rounded-full bg-current" />
                      </span>
                    </button>
                  )}
                </div>
              </div>
            );
          };

          return (
            <div key={section.id} className="min-w-0">
              <div
                className={`flex w-full items-center gap-2 px-4 py-3 transition-colors ${
                  expanded ? (isLight ? "bg-slate-50/80" : "bg-[#171c22]/60") : ""
                } ${isLight ? "hover:bg-slate-50" : "hover:bg-[#1a2029]/80"}`}
              >
                <button
                  type="button"
                  onClick={() => toggleExpanded(section.id)}
                  className="flex min-w-0 flex-1 items-center gap-3 text-left"
                  aria-expanded={expanded}
                >
                  <span className="material-symbols-outlined shrink-0 text-slate-400" style={{ fontSize: 22 }} aria-hidden>
                    {section.type === "show" ? "tv" : "movie"}
                  </span>
                  <span className={`min-w-0 flex-1 truncate text-[16px] font-medium ${isLight ? "text-slate-900" : "text-white"}`}>
                    {section.title}
                  </span>
                  {pending.dirty ? (
                    <span
                      className="h-2 w-2 shrink-0 rounded-full"
                      style={{ backgroundColor: accentHex }}
                      title="Pending changes"
                    />
                  ) : null}
                  {state.loaded && !state.loading ? (
                    <span className={`shrink-0 text-[12px] ${theme.muted}`}>
                      {state.draft.filter((d) => !d.removed).length} rows
                    </span>
                  ) : null}
                  <span className={`material-symbols-outlined shrink-0 ${theme.iconMuted}`} style={{ fontSize: 22 }}>
                    {expanded ? "expand_less" : "expand_more"}
                  </span>
                </button>
                {expanded ? (
                  <button
                    type="button"
                    disabled={state.loading}
                    onClick={() => void loadSection(section.id, { force: true })}
                    className={`shrink-0 rounded p-1 disabled:opacity-40 ${theme.iconAction}`}
                    title="Reload from Plex (drops pending changes for this library)"
                    aria-label="Reload library rows"
                  >
                    <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                      refresh
                    </span>
                  </button>
                ) : null}
              </div>

              {expanded ? (
                <div className={`${isLight ? "bg-white/40" : "bg-[#0f1419]/35"}`}>
                  {state.loadError ? (
                    <p className={`px-4 py-3 text-[13px] ${isLight ? "text-amber-800" : "text-amber-200"}`}>
                      {state.loadError}
                    </p>
                  ) : null}

                  {state.loading && !state.loaded ? (
                    <p className={`px-4 py-6 text-[14px] ${theme.muted}`}>Loading rows from Plex…</p>
                  ) : (
                    <div
                      onDragOver={(e) => {
                        e.preventDefault();
                        e.dataTransfer.dropEffect = "move";
                      }}
                      onDrop={(e) => onDrop(section.id, e)}
                    >
                      {!state.draft.length ? (
                        <p className={`px-4 pt-4 text-[14px] ${theme.muted}`}>
                          No collection rows on this library yet. Add one below, or create a collection from Recipes.
                        </p>
                      ) : null}
                      {renderAddSlot(0)}
                      <ul>
                        {state.draft.map((row, index) => {
                          const position = state.draft.slice(0, index + 1).filter((d) => !d.removed).length;
                          const isDragging = dragSectionId === section.id && dragFrom === index;
                          const noop =
                            dragSectionId === section.id &&
                            dragFrom != null &&
                            (insertBefore === dragFrom || insertBefore === dragFrom + 1);
                          const showTop =
                            dragSectionId === section.id && dragFrom != null && insertBefore === index && !noop;
                          const showBottom =
                            dragSectionId === section.id &&
                            dragFrom != null &&
                            index === state.draft.length - 1 &&
                            insertBefore === state.draft.length &&
                            !noop;
                          const changed =
                            row.pending ||
                            pending.moved.has(row.identifier) ||
                            pending.visibility.has(row.identifier);
                          return (
                            <li key={row.identifier} className="min-w-0">
                              <div
                                onDragOver={(e) => onDragOverRow(section.id, index, e)}
                                onDrop={(e) => onDrop(section.id, e)}
                                onDragEnd={finishDrag}
                                className={`relative flex items-stretch gap-2 px-3 py-1.5 ${
                                  isDragging ? "opacity-40" : ""
                                } ${row.removed ? "opacity-50" : ""}`}
                              >
                                {showTop ? (
                                  <div
                                    className="pointer-events-none absolute left-3 right-3 top-0 h-0.5 -translate-y-1/2 rounded-full"
                                    style={{ backgroundColor: accentHex }}
                                  />
                                ) : null}
                                {showBottom ? (
                                  <div
                                    className="pointer-events-none absolute bottom-0 left-3 right-3 h-0.5 translate-y-1/2 rounded-full"
                                    style={{ backgroundColor: accentHex }}
                                  />
                                ) : null}
                                <span
                                  className="w-1 shrink-0 self-stretch rounded-full"
                                  style={{ backgroundColor: changed ? accentHex : "transparent" }}
                                  title={changed ? "Changed" : undefined}
                                />
                                <button
                                  type="button"
                                  draggable={!row.removed}
                                  disabled={row.removed}
                                  aria-label={`Reorder ${row.title || "row"}`}
                                  title="Drag to reorder"
                                  onDragStart={(e) => onDragStart(section.id, index, e)}
                                  onDragEnd={finishDrag}
                                  className={`relative flex h-7 w-6 shrink-0 items-center justify-center self-center rounded p-0 text-slate-400 hover:text-slate-200 active:cursor-grabbing cursor-grab ${
                                    isLight ? "hover:bg-slate-100" : "hover:bg-[#1e2430]"
                                  }`}
                                >
                                  <svg
                                    width="10"
                                    height="16"
                                    viewBox="0 0 10 16"
                                    aria-hidden
                                    className="pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2"
                                  >
                                    {[0, 1, 2].map((rowIdx) =>
                                      [0, 1].map((colIdx) => (
                                        <circle
                                          key={`${rowIdx}-${colIdx}`}
                                          cx={2.5 + colIdx * 5}
                                          cy={2.5 + rowIdx * 5.5}
                                          r="1.35"
                                          fill="currentColor"
                                        />
                                      )),
                                    )}
                                  </svg>
                                </button>
                                <span
                                  className={`w-5 shrink-0 self-center text-right font-mono text-[12px] ${theme.muted}`}
                                >
                                  {row.removed ? "" : position}
                                </span>

                                <div className="flex w-[13.5rem] shrink-0 flex-col justify-center gap-1 sm:w-[15rem]">
                                  <div className="min-w-0">
                                    <div
                                      className={`truncate text-[14px] font-medium leading-tight ${
                                        isLight ? "text-slate-900" : "text-white"
                                      } ${row.removed ? "line-through" : ""}`}
                                    >
                                      {row.title || row.identifier}
                                    </div>
                                    <div className={`mt-0.5 truncate text-[11px] leading-tight ${theme.muted}`}>
                                      {row.pending
                                        ? "Will be added to Recommended"
                                        : row.placeholdarr_owned
                                          ? props.onOpenRecipes
                                            ? (
                                                <button
                                                  type="button"
                                                  className="underline-offset-2 hover:underline"
                                                  onClick={props.onOpenRecipes}
                                                >
                                                  Placeholdarr{row.recipe_name ? ` · ${row.recipe_name}` : ""}
                                                </button>
                                              )
                                            : `Placeholdarr${row.recipe_name ? ` · ${row.recipe_name}` : ""}`
                                          : "Plex collection"}
                                      {row.removed ? " · will be removed from rows" : ""}
                                    </div>
                                  </div>
                                  {!row.removed ? (
                                    <div className="flex flex-wrap items-center gap-1">
                                      {VIS_PILLS.map((pill) => {
                                        const on = row[pill.key];
                                        return (
                                          <button
                                            key={pill.key}
                                            type="button"
                                            aria-pressed={on}
                                            title={pill.hint}
                                            onClick={() => toggleVis(section.id, row.identifier, pill.key)}
                                            className={`rounded-full border px-2 py-0.5 text-[10px] font-medium leading-none transition-colors ${
                                              on ? "border-transparent" : theme.chipInactive
                                            }`}
                                            style={
                                              on ? { backgroundColor: `${accentHex}26`, color: accentHex } : undefined
                                            }
                                          >
                                            {pill.label}
                                          </button>
                                        );
                                      })}
                                    </div>
                                  ) : null}
                                </div>

                                {!row.removed && !row.pending ? (
                                  <HubRowPreview
                                    themeMode={props.themeMode}
                                    accentHex={accentHex}
                                    sectionId={section.id}
                                    ratingKey={row.rating_key}
                                    identifier={row.identifier}
                                    inline
                                  />
                                ) : (
                                  <div className="min-w-0 flex-1" />
                                )}

                                {!row.removed ? (
                                  <div className="flex shrink-0 flex-col items-center justify-center gap-0.5">
                                    <button
                                      type="button"
                                      disabled={index === 0}
                                      onClick={() => move(section.id, index, -1)}
                                      className={`material-symbols-outlined rounded p-0.5 disabled:opacity-25 ${theme.iconAction}`}
                                      style={{ fontSize: 16 }}
                                      aria-label="Move up"
                                      title="Move up"
                                    >
                                      arrow_upward
                                    </button>
                                    <button
                                      type="button"
                                      disabled={index === state.draft.length - 1}
                                      onClick={() => move(section.id, index, 1)}
                                      className={`material-symbols-outlined rounded p-0.5 disabled:opacity-25 ${theme.iconAction}`}
                                      style={{ fontSize: 16 }}
                                      aria-label="Move down"
                                      title="Move down"
                                    >
                                      arrow_downward
                                    </button>
                                    <button
                                      type="button"
                                      disabled={!row.deletable && !row.pending}
                                      onClick={() => {
                                        if (row.pending) {
                                          patchSection(section.id, (prev) => ({
                                            ...prev,
                                            draft: prev.draft.filter((d) => d.identifier !== row.identifier),
                                          }));
                                          setApplyOk(null);
                                        } else {
                                          setRemoved(section.id, row.identifier, true);
                                        }
                                      }}
                                      className="material-symbols-outlined rounded p-0.5 text-red-400 disabled:opacity-25 hover:text-red-300"
                                      style={{ fontSize: 16 }}
                                      aria-label={row.pending ? "Cancel add" : "Remove from rows"}
                                      title={
                                        row.pending
                                          ? "Cancel add"
                                          : row.deletable
                                            ? "Remove from Plex rows"
                                            : "This row cannot be removed"
                                      }
                                    >
                                      close
                                    </button>
                                  </div>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => setRemoved(section.id, row.identifier, false)}
                                    className={`${theme.cancelButton} shrink-0 self-center`}
                                  >
                                    Undo
                                  </button>
                                )}
                              </div>
                              {renderAddSlot(index + 1)}
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  )}

                  <p className={`border-t px-4 py-2.5 text-[11px] ${theme.divider} ${theme.muted}`}>
                    Sources need to be pinned to the apps sidebar for selected recommendations to display on the Home
                    screen.
                  </p>
                </div>
              ) : null}
            </div>
          );
        })}
      </div>

      {dirty || applying ? (
        <div className="fixed inset-x-0 bottom-0 z-40 border-t border-[#424753]/40 bg-[#0f1419]/95 px-4 py-3 backdrop-blur-sm lg:left-64">
          <div className="mx-auto flex max-w-[90rem] items-center justify-end gap-3">
            <StickyActionBar
              accentHex={accentHex}
              hint={`Pending: ${pendingSummary.join(" · ")}`}
              primaryLabel="Apply to Plex"
              primaryBusyLabel="Applying…"
              primaryLoading={applying}
              onPrimary={() => void handleApply()}
              onCancel={discard}
              cancelLabel="Discard"
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}
