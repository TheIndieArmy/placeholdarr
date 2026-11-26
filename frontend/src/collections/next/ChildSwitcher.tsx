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
  const index = Math.max(
    0,
    props.rows.findIndex((r) => r.title === props.selectedTitle),
  );
  const step = (delta: number) => {
    const next = props.rows[(index + delta + props.rows.length) % props.rows.length];
    if (next) props.onSelect(next.title);
  };
  return (
    <div className="flex min-w-0 items-center gap-2">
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
        triggerClassName="min-w-[12rem] max-w-[18rem]"
        value={props.rows[index]?.title ?? ""}
        options={props.rows.map((r) => ({
          value: r.title,
          label: r.title,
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
        {index + 1} of {props.rows.length}
      </span>
    </div>
  );
}
