import { BrandSelect } from "../../BrandSelect";
import type { ThemeMode } from "../../brandTypes";
import type { CollectionPreviewSetRow } from "../../types/api";
import { getCollectionTheme } from "../collectionTheme";

/** Dock control to step through the collections a Collection Set will build. */
export function ChildSwitcher(props: {
  themeMode: ThemeMode;
  rows: CollectionPreviewSetRow[];
  selectedTitle: string | null;
  onSelect: (title: string) => void;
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

  const titles = props.rows.map((r) => r.title);
  const selectedTitle =
    props.selectedTitle && titles.includes(props.selectedTitle) ? props.selectedTitle : titles[0];
  const index = Math.max(0, titles.indexOf(selectedTitle));

  const step = (delta: number) => {
    const next = titles[(index + delta + titles.length) % titles.length];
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
        value={selectedTitle}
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
        {index + 1} of {titles.length}
      </span>
    </div>
  );
}
