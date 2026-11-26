import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ThemeMode } from "../brandTypes";
import { FG_ON_ACCENT_TEXT_CLASS, accentFilledStyle } from "../brandAccentUi";
import { getCollectionTheme } from "./collectionTheme";

function mergeUniqueSorted(...lists: (string[] | undefined)[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const list of lists) {
    for (const raw of list || []) {
      const item = String(raw).trim();
      if (!item) continue;
      const key = item.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(item);
    }
  }
  return out.sort((a, b) => a.localeCompare(b, undefined, { sensitivity: "base" }));
}

export { mergeUniqueSorted };

export function CollectionValueMultiSelect(props: {
  themeMode: ThemeMode;
  accentHex: string;
  options: string[];
  selected: string[];
  onChange: (next: string[]) => void;
  hint?: string;
  searchPlaceholder?: string;
  addLabel?: string;
  emptyOptionsMessage?: string;
  /** Common values shown as one-click chips while unselected. */
  suggestions?: string[];
  /** When false, drop the indented layout used under set category pickers. */
  inset?: boolean;
  /** When false, hide Select all / Clear all. */
  bulkActions?: boolean;
  /** When false, typed values that are not in options cannot be added. */
  allowCustom?: boolean;
  /** Short badge on selected chips and in the add dropdown (e.g. Both / Library / Auto-add). */
  valueBadge?: (value: string) => string | null;
}) {
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);
  const addButtonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const [panelRect, setPanelRect] = useState<{ top: number; left: number; width: number } | null>(null);

  const syncPanelPosition = useCallback(() => {
    const btn = addButtonRef.current;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    setPanelRect({
      top: rect.bottom + 4,
      left: rect.left,
      width: Math.max(rect.width, 256),
    });
  }, []);

  useEffect(() => {
    if (!open) {
      setPanelRect(null);
      return;
    }
    syncPanelPosition();
    const onDoc = (e: MouseEvent) => {
      const target = e.target as Node;
      if (panelRef.current?.contains(target)) return;
      if (addButtonRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onReposition = () => syncPanelPosition();
    document.addEventListener("mousedown", onDoc);
    window.addEventListener("scroll", onReposition, true);
    window.addEventListener("resize", onReposition);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      window.removeEventListener("scroll", onReposition, true);
      window.removeEventListener("resize", onReposition);
    };
  }, [open, syncPanelPosition]);

  const selectedLower = useMemo(() => new Set(props.selected.map((s) => s.toLowerCase())), [props.selected]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return props.options.filter((o) => {
      if (selectedLower.has(o.toLowerCase())) return false;
      if (!q) return true;
      return o.toLowerCase().includes(q);
    });
  }, [props.options, query, selectedLower]);

  const add = (value: string) => {
    const trimmed = String(value || "").trim();
    if (!trimmed || selectedLower.has(trimmed.toLowerCase())) return;
    props.onChange([...props.selected, trimmed]);
    setQuery("");
  };

  const commitSearchQuery = () => {
    const q = query.trim();
    if (!q) return;
    if (filtered.length) {
      add(filtered[0]);
      return;
    }
    if (props.allowCustom === false) return;
    add(q);
  };

  const pendingSuggestions = useMemo(
    () => (props.suggestions ?? []).filter((s) => !selectedLower.has(s.toLowerCase())),
    [props.suggestions, selectedLower],
  );

  const remove = (value: string) => {
    props.onChange(props.selected.filter((v) => v.toLowerCase() !== value.toLowerCase()));
  };

  const fieldClass = `w-full rounded-md border px-2.5 py-1.5 text-[13px] outline-none focus:ring-1 focus:ring-[var(--brand-accent-3)] ${
    isLight ? "border-slate-200 bg-white text-slate-900" : "border-[#424753] bg-[#0d1118] text-slate-100"
  }`;

  const badgeClass = (badge: string) => {
    const base = "rounded px-1 py-px text-[10px] font-headline uppercase tracking-wide shrink-0";
    if (badge === "Both") {
      return `${base} ${isLight ? "bg-emerald-100 text-emerald-900" : "bg-emerald-950/80 text-emerald-200"}`;
    }
    if (badge === "Auto-add") {
      return `${base} ${isLight ? "bg-sky-100 text-sky-900" : "bg-sky-950/80 text-sky-200"}`;
    }
    return `${base} ${isLight ? "bg-slate-200/80 text-slate-600" : "bg-[#2a3140] text-slate-400"}`;
  };

  return (
    <div
      ref={rootRef}
      className={`flex flex-col gap-2 max-w-xl ${props.inset === false ? "" : "mt-3 pl-8"}`}
    >
      {props.hint ? <p className={`text-[12px] ${theme.muted}`}>{props.hint}</p> : null}
      {props.selected.length ? (
        <div className="flex flex-wrap gap-1.5">
          {props.selected.map((val) => (
            <span
              key={val}
              className={`inline-flex items-center gap-1 rounded-md pl-2.5 pr-1 py-1 text-[12px] border border-transparent ${FG_ON_ACCENT_TEXT_CLASS}`}
              style={accentFilledStyle(props.accentHex)}
            >
              <span className="max-w-[14rem] truncate">{val}</span>
              {props.valueBadge?.(val) ? (
                <span className={badgeClass(props.valueBadge(val)!)}>{props.valueBadge(val)}</span>
              ) : null}
              <button
                type="button"
                className="rounded p-0.5 opacity-90 hover:opacity-100"
                aria-label={`Remove ${val}`}
                onClick={() => remove(val)}
              >
                <span className="material-symbols-outlined" style={{ fontSize: 14 }}>
                  close
                </span>
              </button>
            </span>
          ))}
        </div>
      ) : (
        <p className={`text-[12px] ${theme.muted}`}>Nothing selected yet. Use Add to pick from the list.</p>
      )}
      {pendingSuggestions.length ? (
        <div className="flex flex-wrap gap-1.5">
          {pendingSuggestions.map((val) => (
            <button
              key={val}
              type="button"
              onClick={() => add(val)}
              className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-[12px] ${theme.chipInactive}`}
            >
              <span className="material-symbols-outlined" style={{ fontSize: 14 }}>
                add
              </span>
              {val}
              {props.valueBadge?.(val) ? (
                <span className={badgeClass(props.valueBadge(val)!)}>{props.valueBadge(val)}</span>
              ) : null}
            </button>
          ))}
        </div>
      ) : null}

      <div className="relative">
        <button
          ref={addButtonRef}
          type="button"
          onClick={() => {
            setOpen((v) => {
              const next = !v;
              if (next) {
                requestAnimationFrame(() => syncPanelPosition());
              }
              return next;
            });
          }}
          className={`inline-flex items-center gap-1 rounded-lg border px-3 py-1.5 text-[13px] ${
            isLight
              ? "border-slate-200 text-slate-700 hover:bg-slate-50"
              : "border-[#424753]/80 text-slate-200 hover:bg-[#1e2430]"
          }`}
        >
          <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
            add
          </span>
          {props.addLabel || "Add"}
        </button>
        {open && panelRect ? (
          <div
            ref={panelRef}
            className={`fixed z-[90] max-w-md rounded-lg border p-2 shadow-lg shadow-black/40 ${
              isLight ? "border-slate-200 bg-white" : "border-[#424753] bg-[#12161f]"
            }`}
            style={{
              top: panelRect.top,
              left: panelRect.left,
              width: panelRect.width,
            }}
          >
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitSearchQuery();
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  setOpen(false);
                }
              }}
              placeholder={props.searchPlaceholder || "Search…"}
              className={fieldClass}
              autoFocus
            />
            <ul className={`mt-2 max-h-52 overflow-y-auto text-[13px] ${isLight ? "text-slate-800" : "text-slate-200"}`}>
              {filtered.length ? (
                filtered.map((opt) => (
                  <li key={opt}>
                    <button
                      type="button"
                      className={`flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left ${
                        isLight ? "hover:bg-slate-100" : "hover:bg-[#1e2430]"
                      }`}
                      onClick={() => add(opt)}
                    >
                      <span className="truncate">{opt}</span>
                      {props.valueBadge?.(opt) ? (
                        <span className={badgeClass(props.valueBadge(opt)!)}>{props.valueBadge(opt)}</span>
                      ) : null}
                    </button>
                  </li>
                ))
              ) : (
                <li className={`px-2 py-2 text-[12px] ${theme.muted}`}>
                  {props.options.length
                    ? "No matches. Try a different search."
                    : props.emptyOptionsMessage || "No options loaded yet."}
                </li>
              )}
            </ul>
          </div>
        ) : null}
      </div>

      {props.bulkActions === false ? null : (
      <div className="flex flex-wrap gap-3">
        <button
          type="button"
          className={`text-[12px] underline ${theme.muted}`}
          onClick={() => props.onChange([...props.options])}
          disabled={!props.options.length}
        >
          Select all
        </button>
        <button type="button" className={`text-[12px] underline ${theme.muted}`} onClick={() => props.onChange([])}>
          Clear all
        </button>
      </div>
      )}
    </div>
  );
}