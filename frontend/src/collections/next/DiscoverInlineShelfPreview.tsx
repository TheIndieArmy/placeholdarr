import { useEffect, useMemo } from "react";
import type { ThemeMode } from "../../brandTypes";
import type { CollectionAutoAddConfig } from "../../types/api";
import type { DiscoverPresetShelf, DiscoverShelfLayout } from "../../api/collections";
import { getCollectionTheme } from "../collectionTheme";
import { buildFilmstrip } from "./filmstrip";
import { FilmstripPoster } from "./PreviewDock";
import { ChildSwitcher } from "./ChildSwitcher";
import { PosterTitleFallback } from "../collectionPreviewPosters";
import { useDiscoverShelfPreview, useRecipePreview } from "./useRecipePreview";

const INLINE_LOADING_PLACEHOLDER_COUNT = 10;

/** Horizontal title row for one Discover shelf (TMDB row or one child of a set). */
export function DiscoverInlineShelfPreview(props: {
  themeMode: ThemeMode;
  accentHex: string;
  shelf: DiscoverPresetShelf;
  enabled: boolean;
  sectionType: "movie" | "show";
  sectionId: number | "";
  layout: DiscoverShelfLayout | undefined;
  setValues: string[] | undefined;
  /** Full picker pool for studio/network preview switcher. */
  pickerOptions?: string[];
  autoAdd: CollectionAutoAddConfig | null;
  autoAddReady: boolean;
  contents: Record<string, { include_library: boolean; library_limit: number | null }> | null;
  selectedChildTitle: string | null;
  onSelectChild: (title: string) => void;
  discoverLocaleKey?: string;
}) {
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);
  const isSet = props.shelf.kind === "collection_set";
  const shelfPreview = useDiscoverShelfPreview({
    shelfId: props.enabled ? props.shelf.shelf_id : null,
    isSet,
    sectionType: props.sectionType,
    sectionId: props.sectionId,
    layout: props.layout,
    setValues: props.setValues,
    autoAdd: props.autoAdd,
    autoAddReady: props.autoAddReady,
    contents: props.contents,
    discoverLocaleKey: props.discoverLocaleKey,
  });

  const childRows = useMemo(
    () => (isSet ? (shelfPreview.preview?.set_collections ?? []) : []),
    [isSet, shelfPreview.preview],
  );

  const switcherOptions = useMemo(() => {
    if (!isSet) return [];
    const fromPicker = props.pickerOptions?.length ? props.pickerOptions : [];
    if (fromPicker.length) return fromPicker;
    return childRows.map((r) => String(r.value ?? r.title).trim()).filter(Boolean);
  }, [childRows, isSet, props.pickerOptions]);

  const selectedValue = props.selectedChildTitle;

  const childFromShelfPreview = useMemo(() => {
    if (!selectedValue) return null;
    return (
      childRows.find(
        (r) =>
          r.title === selectedValue ||
          String(r.value ?? "").trim() === selectedValue,
      ) ?? null
    );
  }, [childRows, selectedValue]);

  const needsBrowsePreview = Boolean(
    isSet && props.enabled && selectedValue && props.sectionId !== "" && !childFromShelfPreview,
  );

  const browsePreview = useDiscoverShelfPreview({
    shelfId: needsBrowsePreview ? props.shelf.shelf_id : null,
    isSet: true,
    sectionType: props.sectionType,
    sectionId: props.sectionId,
    layout: props.layout,
    setValues:
      needsBrowsePreview && props.shelf.shelf_id && selectedValue
        ? { [props.shelf.shelf_id]: [selectedValue] }
        : undefined,
    autoAdd: props.autoAdd,
    autoAddReady: props.autoAddReady,
    contents: props.contents,
    discoverLocaleKey: props.discoverLocaleKey,
  });

  useEffect(() => {
    if (!isSet || !switcherOptions.length) return;
    if (!props.selectedChildTitle || !switcherOptions.includes(props.selectedChildTitle)) {
      props.onSelectChild(switcherOptions[0] ?? "");
    }
  }, [isSet, props.onSelectChild, props.selectedChildTitle, switcherOptions]);

  const childDefinition = useMemo(() => {
    if (childFromShelfPreview?.definition) return childFromShelfPreview.definition;
    const browsed = browsePreview.preview?.set_collections?.[0];
    return browsed?.definition ?? null;
  }, [browsePreview.preview, childFromShelfPreview]);

  const sectionIds = props.sectionId === "" ? [] : [Number(props.sectionId)];
  const childPreview = useRecipePreview(
    isSet && props.enabled ? childDefinition : null,
    sectionIds,
    props.sectionType,
    props.autoAdd,
  );

  const activePreview = isSet ? childPreview.preview : shelfPreview.preview;
  const loading = isSet
    ? shelfPreview.loading || childPreview.loading || (needsBrowsePreview && browsePreview.loading)
    : shelfPreview.loading;
  const error = shelfPreview.error || childPreview.error || browsePreview.error;

  const items = useMemo(
    () => buildFilmstrip(activePreview, props.autoAddReady),
    [activePreview, props.autoAddReady],
  );

  const refreshPosters = loading && items.length > 0;

  if (!props.enabled) return null;
  if (props.sectionId === "") {
    return (
      <p className={`text-[12px] ${theme.muted}`}>
        Pick a {props.sectionType === "movie" ? "movie" : "TV"} library above to load titles.
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      {isSet && switcherOptions.length > 1 ? (
        <ChildSwitcher
          themeMode={props.themeMode}
          rows={childRows}
          optionValues={props.pickerOptions}
          selectedTitle={props.selectedChildTitle}
          onSelect={props.onSelectChild}
        />
      ) : null}
      {!loading && items.length ? (
        <span className={`text-[11px] ${theme.muted}`}>
          {items.filter((i) => !i.ghost && !i.pendingOnList).length} in library
          {items.some((i) => i.ghost) ? ` · ${items.filter((i) => i.ghost).length} on next sync` : ""}
        </span>
      ) : null}
      {error ? <p className="text-[12px] text-red-400">{error}</p> : null}
      <div className={`flex gap-2 overflow-x-auto pb-1 ${refreshPosters ? "opacity-70" : ""}`}>
        {loading && !items.length ? (
          <>
            {Array.from({ length: INLINE_LOADING_PLACEHOLDER_COUNT }).map((_, i) => (
              <div
                key={i}
                className={`relative shrink-0 overflow-hidden rounded-md ${theme.posterFallback} animate-pulse`}
                style={{ width: 64, aspectRatio: "2 / 3" }}
              >
                <PosterTitleFallback title="···" className={theme.sampleFallback} />
              </div>
            ))}
          </>
        ) : items.length ? (
          items.map((item) => (
            <FilmstripPoster
              key={item.key}
              item={item}
              animate={refreshPosters}
              width={64}
              isLight={isLight}
            />
          ))
        ) : !loading ? (
          <span className={`text-[12px] ${theme.muted}`}>No titles yet.</span>
        ) : null}
      </div>
    </div>
  );
}