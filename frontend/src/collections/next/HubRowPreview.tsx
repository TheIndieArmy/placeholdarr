import { useEffect, useState } from "react";
import { getCollectionHubItems, type CollectionHubItem } from "../../api/collections";
import type { ThemeMode } from "../../brandTypes";
import { getCollectionTheme } from "../collectionTheme";
import { PosterTitleFallback } from "../collectionPreviewPosters";

/** First titles in a Plex collection / hub row (Ordering), dock-sized posters. */
export const HUB_ROW_PREVIEW_LIMIT = 20;
/** Same width as the collection preview dock filmstrip. */
export const HUB_ROW_POSTER_WIDTH = 64;
/** Compact inline strip beside the row title (Ordering accordion). */
export const HUB_ROW_POSTER_WIDTH_INLINE = 40;

function isCustomCollectionRow(ratingKey?: string | null, identifier?: string | null): boolean {
  if (ratingKey) return true;
  return String(identifier || "").startsWith("custom.collection.");
}

/** Lazy poster strip for one Ordering row (Placeholdarr or Plex-owned). */
export function HubRowPreview(props: {
  themeMode: ThemeMode;
  accentHex: string;
  sectionId: number;
  ratingKey?: string | null;
  identifier?: string | null;
  /** Side-by-side with title/actions; smaller posters, no footer. */
  inline?: boolean;
}) {
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);
  const inline = Boolean(props.inline);
  const posterWidth = inline ? HUB_ROW_POSTER_WIDTH_INLINE : HUB_ROW_POSTER_WIDTH;
  const isCollection = isCustomCollectionRow(props.ratingKey, props.identifier);
  const [items, setItems] = useState<CollectionHubItem[] | null>(null);
  const [total, setTotal] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!props.ratingKey && !props.identifier) {
      setItems([]);
      setTotal(0);
      setError("This row has no Plex hub id yet.");
      setNotice(null);
      return;
    }
    let cancelled = false;
    setItems(null);
    setError(null);
    setNotice(null);
    getCollectionHubItems(props.sectionId, {
      ratingKey: props.ratingKey,
      identifier: props.identifier,
      limit: HUB_ROW_PREVIEW_LIMIT,
    })
      .then((payload) => {
        if (cancelled) return;
        setItems(payload.items ?? []);
        setTotal(payload.total ?? payload.items?.length ?? 0);
        setNotice(payload.notice ?? null);
      })
      .catch((err) => {
        if (cancelled) return;
        setItems([]);
        setError(err instanceof Error ? err.message : "Could not load titles");
      });
    return () => {
      cancelled = true;
    };
  }, [props.sectionId, props.ratingKey, props.identifier]);

  const blankSlots = (count: number, pulsing = false) =>
    Array.from({ length: count }).map((_, i) => (
      <div
        key={`blank-${i}`}
        className={`shrink-0 rounded-md border border-[#424753]/40 ${pulsing ? "animate-pulse" : "opacity-55"}`}
        style={{
          width: posterWidth,
          aspectRatio: "2 / 3",
          background: isLight
            ? "linear-gradient(160deg, #e8ecf1 0%, #d5dbe3 45%, #c8d0da 100%)"
            : "linear-gradient(160deg, #2a313c 0%, #1e2430 48%, #151a22 100%)",
          boxShadow: isLight
            ? "inset 0 1px 0 rgba(255,255,255,0.55), inset 0 -1px 0 rgba(15,23,42,0.06)"
            : "inset 0 1px 0 rgba(255,255,255,0.06), inset 0 -1px 0 rgba(0,0,0,0.35)",
        }}
        aria-hidden
      />
    ));

  if (inline) {
    const stripClass = "flex min-w-0 flex-1 gap-1.5 overflow-x-auto py-0.5";
    if (error) {
      return (
        <div className={stripClass} title={error}>
          {blankSlots(4)}
        </div>
      );
    }
    if (items == null) {
      return <div className={stripClass}>{blankSlots(8, true)}</div>;
    }
    if (!items.length) {
      return (
        <div className={`${stripClass} items-center`} title={notice || "No titles in this row right now."}>
          {blankSlots(3)}
          <span className={`shrink-0 text-[11px] ${theme.muted}`}>{notice || "Empty"}</span>
        </div>
      );
    }
    return (
      <div
        className={stripClass}
        title={
          [
            total != null && total > items.length ? `First ${items.length} of ${total}` : null,
            !isCollection ? "Plex-managed row titles may not match exactly." : null,
          ]
            .filter(Boolean)
            .join(" ") || undefined
        }
      >
        {items.map((item, index) => (
          <div
            key={`${item.tmdb_id ?? ""}:${item.tvdb_id ?? ""}:${item.title}:${index}`}
            title={`${item.title}${item.year ? ` (${item.year})` : ""}`}
            className={`relative shrink-0 overflow-hidden rounded-md ${theme.posterFallback}`}
            style={{ width: posterWidth, aspectRatio: "2 / 3" }}
          >
            {item.poster ? (
              <img src={item.poster} alt="" className="h-full w-full object-cover" loading="lazy" />
            ) : (
              <PosterTitleFallback title={item.title} className={theme.sampleFallback} />
            )}
          </div>
        ))}
      </div>
    );
  }

  const blanksWithMessage = (message: string, tone: "muted" | "amber" = "muted") => (
    <div className="flex flex-wrap items-center gap-2 px-3 pb-3">
      <div className="flex gap-2">{blankSlots(3)}</div>
      <p
        className={`text-[12px] ${
          tone === "amber" ? (isLight ? "text-amber-800" : "text-amber-300") : theme.muted
        }`}
      >
        {message}
      </p>
    </div>
  );

  if (error) {
    return blanksWithMessage(error, "amber");
  }
  if (items == null) {
    return <div className="flex gap-2 overflow-hidden px-3 pb-3">{blankSlots(8, true)}</div>;
  }
  if (!items.length) {
    return blanksWithMessage(notice || "No titles in this row right now.");
  }

  return (
    <div className="px-3 pb-3">
      <div className="flex gap-2 overflow-x-auto pb-1">
        {items.map((item, index) => (
          <div
            key={`${item.tmdb_id ?? ""}:${item.tvdb_id ?? ""}:${item.title}:${index}`}
            title={`${item.title}${item.year ? ` (${item.year})` : ""}`}
            className={`relative shrink-0 overflow-hidden rounded-md ${theme.posterFallback}`}
            style={{ width: posterWidth, aspectRatio: "2 / 3" }}
          >
            {item.poster ? (
              <img src={item.poster} alt="" className="h-full w-full object-cover" loading="lazy" />
            ) : (
              <PosterTitleFallback title={item.title} className={theme.sampleFallback} />
            )}
          </div>
        ))}
      </div>
      <div className={`mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[11px] ${theme.muted}`}>
        {total != null && total > items.length ? (
          <span>
            First {items.length} of {total}
          </span>
        ) : null}
        {!isCollection ? <span>Plex-managed row titles may not match exactly.</span> : null}
      </div>
    </div>
  );
}
