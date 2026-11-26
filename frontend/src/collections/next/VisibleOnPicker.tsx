import type { ThemeMode } from "../../brandTypes";
import { BrandCheckbox } from "../../BrandCheckbox";
import type { CollectionVisibleOn } from "../../types/api";
import { getCollectionTheme } from "../collectionTheme";

const OPTIONS = [
  { key: "library" as const, label: "Library Recommended" },
  { key: "home" as const, label: "Home" },
  { key: "shared" as const, label: "Shared users' Home" },
];

export function visibleOnSummary(value: CollectionVisibleOn | null | undefined): string {
  const on = OPTIONS.filter((opt) => value?.[opt.key]).map((opt) => opt.label);
  return on.length ? `On create: ${on.join(", ")}` : "On create: Collections tab only";
}

export function VisibleOnPicker(props: {
  themeMode: ThemeMode;
  accentHex: string;
  value: CollectionVisibleOn | null | undefined;
  onChange: (next: CollectionVisibleOn) => void;
  /** Set editors create one Plex collection per child. */
  isSet?: boolean;
  /** True when editing a saved recipe whose collection may already exist in Plex. */
  existing?: boolean;
  /** Hide hub checkboxes; show Ordering guidance only (saved recipes). */
  readOnly?: boolean;
}) {
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);
  const current = {
    library: Boolean(props.value?.library),
    home: Boolean(props.value?.home),
    shared: Boolean(props.value?.shared),
  };
  const readOnly = Boolean(props.readOnly);
  return (
    <div className="flex flex-col gap-3">
      {readOnly ? (
        <>
          <p className={`text-[13px] ${theme.muted}`}>
            Saved for reference: {visibleOnSummary(props.value)}. Plex only reads these flags when the collection is
            first created (or seasonal re-create).
          </p>
          <div
            className={`rounded-lg border px-3 py-2.5 text-[12px] leading-relaxed ${
              isLight ? "border-amber-200 bg-amber-50 text-amber-900" : "border-amber-500/30 bg-amber-500/10 text-amber-100"
            }`}
          >
            <p>
              Saving this recipe does not move it on Recommended, Home, or Shared Home. Change placement and row order
              under <strong className="font-semibold">Collections → Ordering</strong>.
            </p>
          </div>
        </>
      ) : (
        <>
          <p className={`text-[13px] ${theme.muted}`}>
            Where Plex shows {props.isSet ? "each new child collection" : "this collection"} when Placeholdarr
            creates it. With all off, it still appears in the library&apos;s Collections tab.
          </p>
          <div className="flex flex-col gap-2">
            {OPTIONS.map((opt) => (
              <label key={opt.key} className={`flex items-center gap-2 text-[13px] cursor-pointer ${theme.label}`}>
                <BrandCheckbox
                  checked={current[opt.key]}
                  size="sm"
                  accentHex={props.accentHex}
                  ariaLabel={opt.label}
                  onChange={(next) => props.onChange({ ...current, [opt.key]: next })}
                />
                <span>{opt.label}</span>
              </label>
            ))}
          </div>
        </>
      )}
      {readOnly ? (
        <p className={`text-[12px] ${isLight ? "text-amber-800" : "text-amber-200"}`}>Requires Plex Pass.</p>
      ) : (
        <div
          className={`rounded-lg border px-3 py-2.5 text-[12px] leading-relaxed ${
            isLight ? "border-slate-200 bg-slate-50 text-slate-600" : "border-[#424753]/50 bg-[#0f1419]/70 text-slate-400"
          }`}
        >
          <p>
            Applied only when Placeholdarr creates the collection in Plex: first sync
            {props.isSet ? ", a new child," : ""} or a seasonal re-create. Saving and syncing never change it afterward.
          </p>
          <p className="mt-1.5">
            To move it later or change hub order, save first, then use{" "}
            <strong className="font-semibold">Collections → Ordering</strong>.
          </p>
          {props.existing ? (
            <p className={`mt-1.5 ${isLight ? "text-amber-800" : "text-amber-300"}`}>
              {props.isSet
                ? "Children that already exist in Plex keep their current placement."
                : "If this collection already exists in Plex, these choices will not move it."}
            </p>
          ) : null}
          <p className={`mt-1.5 ${isLight ? "text-amber-800" : "text-amber-200"}`}>Requires Plex Pass.</p>
        </div>
      )}
    </div>
  );
}
