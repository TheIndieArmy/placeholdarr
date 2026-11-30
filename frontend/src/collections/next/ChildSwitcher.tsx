import { useMemo } from "react";
import { BrandSelect } from "../../BrandSelect";
import type { ThemeMode } from "../../brandTypes";
import type { CollectionPreviewResponse } from "../../types/api";
import { getCollectionTheme } from "../collectionTheme";

type ChildRow = NonNullable<CollectionPreviewResponse["set_collections"]>[number];

/** Dock control to step through the collections a set would build. */
export function ChildSwitcher(props: {
  themeMode: ThemeMode;
  rows: ChildRow[];
  selectedTitle: string | null;
  onSelect: (title: string) => void;
  /** Full picker list (studios, networks, etc.). When set, dropdown lists every option for preview, not only applied values. */
  optionValues?: string[];
  /** Shown in the picker when preview has no child collections yet (keeps dock height stable). */
  emptyPlaceholder?: string;
}) {
  const theme = getCollectionTheme(props.themeMode === "light");
  const iconMuted = `${theme.iconAction} opacity-40`;
  if (!props.rows.length) {
    const placeholder = props.emptyPlaceholder?.trim() || "No collections to preview yet";
    return (
      <div className="flex min-w-0 items-center gap-2">
        <button
          type="button"
          disabled
          className={`material-symbols-outlined shrink-0 rounded p-1 ${iconMuted}`}
          style={{ fontSize: 18 }}
          aria-hidden
          tabIndex={-1}
        >
          chevron_left
        </button>
        <div
          className="inline-flex min-w-[12rem] max-w-[18rem] cursor-not-allowed items-center justify-between gap-2 rounded-md border border-[#424753]/60 bg-[#141a24] px-2.5 py-1.5 text-[13px] text-slate-400 opacity-60"
          aria-hidden
        >
          <span className="min-w-0 truncate text-left">{placeholder}</span>
          <span className="material-symbols-outlined shrink-0 text-slate-500" style={{ fontSize: 18 }} aria-hidden>
            expand_more
          </span>
        </div>
        <button
          type="button"
          disabled
          className={`material-symbols-outlined shrink-0 rounded p-1 ${iconMuted}`}
          style={{ fontSize: 18 }}
          aria-hidden
          tabIndex={-1}
        >
          chevron_right
        </button>
        <span className={`shrink-0 text-[12px] ${theme.muted}`}>—</span>
      </div>
    );
  }
  const optionValues = useMemo(() => {
    const fromPicker = props.optionValues?.filter(Boolean) ?? [];
    if (fromPicker.length) return fromPicker;
    return props.rows.map((r) => String(r.value ?? r.title).trim()).filter(Boolean);
  }, [props.optionValues, props.rows]);

  const selectedValue =
    props.selectedTitle && optionValues.some((v) => v === props.selectedTitle)
      ? props.selectedTitle
      : optionValues[0] ?? props.selectedTitle ?? "";

  const index = Math.max(0, optionValues.findIndex((v) => v === selectedValue));

  const step = (delta: number) => {
    const next = optionValues[(index + delta + optionValues.length) % optionValues.length];
    if (next) props.onSelect(next);
  };
  return (
    <div className="grid w-full max-w-md grid-cols-[auto_minmax(0,1fr)_auto_auto] items-center gap-2">
      <button
        type="button"
        onClick={() => step(-1)}
        className={`material-symbols-outlined shrink-0 rounded p-1 ${theme.iconAction}`}
        style={{ fontSize: 18 }}
        aria-label="Previous collection"
        title="Previous collection"
      >
        chevron_left
      </button>
      <BrandSelect
        fullWidth
        triggerClassName="min-w-0"
        value={selectedValue}
        options={optionValues.map((value) => ({
          value,
          label: value,
        }))}
        onChange={props.onSelect}
        ariaLabel="Collection to preview"
      />
      <button
        type="button"
        onClick={() => step(1)}
        className={`material-symbols-outlined shrink-0 rounded p-1 ${theme.iconAction}`}
        style={{ fontSize: 18 }}
        aria-label="Next collection"
        title="Next collection"
      >
        chevron_right
      </button>
      <span className={`shrink-0 text-[12px] ${theme.muted}`}>
        {optionValues.length ? `${index + 1} of ${optionValues.length}` : "—"}
      </span>
    </div>
  );
}
