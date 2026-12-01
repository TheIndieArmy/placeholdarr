import { useState } from "react";
import {
  addCatalogTitleToArr,
  dismissCatalogTitle,
  undoDismissCatalogTitle,
} from "../../api/catalogSources";
import type { CatalogAddSticky, LibraryCatalogMembership } from "../../types/api";
import { ConfirmModal } from "../../ConfirmModal";

const btnClass =
  "rounded-lg border border-[#424753]/60 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-white/80 hover:text-white disabled:cursor-not-allowed disabled:opacity-50";

export function CatalogMembershipChips(props: {
  memberships?: LibraryCatalogMembership[] | null;
  badge?: string | null;
  leavingSoon?: boolean;
  isLight?: boolean;
}) {
  const chips = props.memberships || [];
  if (!chips.length && !props.badge && !props.leavingSoon) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {props.leavingSoon ? (
        <span
          className={`rounded-md border px-2.5 py-1 text-[12px] ${
            props.isLight
              ? "border-amber-300 bg-amber-50 text-amber-900"
              : "border-amber-400/40 bg-amber-500/10 text-amber-100"
          }`}
          title="Sourced stub will be removed after prune"
        >
          Leaving soon
        </span>
      ) : null}
      {chips.length
        ? chips.map((c) => {
            const dropped = c.lifecycle === "leaving";
            const label = dropped
              ? `Dropped off ${c.source_name}`
              : c.rank != null
                ? `${c.source_name} #${c.rank}`
                : c.source_name;
            const tip = dropped
              ? [
                  c.last_rank != null ? `Was #${c.last_rank}` : null,
                  c.prune_hint || null,
                ]
                  .filter(Boolean)
                  .join(" · ")
              : c.not_stubbed_reason
                ? c.not_stubbed_reason.replace(/_/g, " ")
                : undefined;
            return (
              <span
                key={`${c.source_id}-${c.lifecycle || "active"}-${c.rank ?? c.last_rank ?? "x"}`}
                title={tip}
                className={`rounded-md border px-2.5 py-1 text-[12px] ${
                  dropped
                    ? props.isLight
                      ? "border-amber-200 bg-amber-50/80 text-amber-800 opacity-80"
                      : "border-amber-400/30 bg-amber-500/5 text-amber-200/90 opacity-80"
                    : props.isLight
                      ? "border-slate-200 bg-slate-50 text-slate-700"
                      : "border-[#424753]/50 bg-[#1e2430] text-slate-300"
                }`}
              >
                {label}
                {!dropped && c.not_stubbed_reason ? (
                  <span className="text-slate-500"> · {c.not_stubbed_reason.replace(/_/g, " ")}</span>
                ) : null}
              </span>
            );
          })
        : props.badge ? (
            <span
              className={`rounded-md border px-2.5 py-1 text-[12px] ${
                props.isLight
                  ? "border-slate-200 bg-slate-50 text-slate-700"
                  : "border-sky-500/30 bg-sky-500/10 text-sky-200"
              }`}
            >
              {props.badge}
            </span>
          ) : null}
    </div>
  );
}

export function CatalogSourcedActions(props: {
  tmdbId: number;
  title: string;
  year?: number | null;
  isCatalogSourced: boolean;
  hasMemberships: boolean;
  sticky?: CatalogAddSticky | null;
  accentHex: string;
  themeMode: "light" | "dark";
  isLight?: boolean;
  onChanged?: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [hideOpen, setHideOpen] = useState(false);
  const [hiddenCanonical, setHiddenCanonical] = useState<string | null>(null);

  const stickyFailed = props.sticky?.status === "failed";
  const stickyInFlight = props.sticky?.status === "in_flight";
  const showKeep = props.isCatalogSourced;
  const showHide = props.isCatalogSourced || props.hasMemberships;

  if (!showKeep && !showHide && !stickyFailed) return null;

  const runKeep = async (retry: boolean) => {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const res = await addCatalogTitleToArr({
        tmdb_id: props.tmdbId,
        monitored: false,
        search: false,
        clear_sticky: retry,
        title: props.title,
        year: props.year ?? null,
      });
      if (!res.ok) {
        setErr(res.error || res.status || "Keep failed");
        return;
      }
      setMsg(
        res.status === "already_in_arr"
          ? "Already in Radarr. Sourced placeholder will retire."
          : "Added to Radarr (unmonitored). Sourced placeholder retires after Radarr sync.",
      );
      props.onChanged?.();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Keep failed");
    } finally {
      setBusy(false);
    }
  };

  const runHide = async () => {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      await dismissCatalogTitle(String(props.tmdbId), "movie");
      setHiddenCanonical(String(props.tmdbId));
      setHideOpen(false);
      setMsg("Hidden from catalog sources.");
      props.onChanged?.();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Hide failed");
    } finally {
      setBusy(false);
    }
  };

  const runUndoHide = async () => {
    if (!hiddenCanonical) return;
    setBusy(true);
    setErr(null);
    try {
      await undoDismissCatalogTitle(hiddenCanonical, "movie");
      setHiddenCanonical(null);
      setMsg("Restored to catalog sources. Run sync to recreate the placeholder.");
      props.onChanged?.();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Undo failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className={`rounded-xl border p-4 space-y-3 ${
        props.isLight ? "bg-white border-[#d7e2f0]" : "bg-[#171c22] border-[#424753]/40"
      }`}
    >
      <div className="text-[13px] font-headline uppercase tracking-widest text-slate-500">
        Catalog sources
      </div>

      {stickyFailed ? (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-[13px] text-red-200">
          <div className="font-medium">Add to Radarr failed</div>
          <p className="mt-0.5 text-red-200/80">{props.sticky?.error || "Previous Keep or play add failed."}</p>
          <button
            type="button"
            className={`${btnClass} mt-2 border-red-400/40`}
            disabled={busy}
            onClick={() => void runKeep(true)}
          >
            Retry Keep
          </button>
        </div>
      ) : null}

      {stickyInFlight ? (
        <p className="text-[13px] text-amber-200/90">Add to Radarr is in progress…</p>
      ) : null}

      <div className="flex flex-wrap gap-2">
        {showKeep ? (
          <button
            type="button"
            className={btnClass}
            style={props.accentHex ? { borderColor: `${props.accentHex}66` } : undefined}
            disabled={busy || stickyInFlight}
            onClick={() => void runKeep(false)}
          >
            Keep (add to Radarr)
          </button>
        ) : null}
        {showHide && !hiddenCanonical ? (
          <button
            type="button"
            className={btnClass}
            disabled={busy}
            title="Hide this title from all catalog lists and remove its sourced placeholder. Not the same as Arr Never."
            onClick={() => setHideOpen(true)}
          >
            Hide from sources
          </button>
        ) : null}
        {hiddenCanonical ? (
          <button type="button" className={btnClass} disabled={busy} onClick={() => void runUndoHide()}>
            Undo hide
          </button>
        ) : null}
      </div>

      {msg ? <p className="text-[13px] text-slate-300">{msg}</p> : null}
      {err ? <p className="text-[13px] text-red-300">{err}</p> : null}

      {hideOpen ? (
        <ConfirmModal
          title="Hide from sources?"
          message={`Hide ${props.title} from all catalog lists and remove its sourced placeholder. This is not Arr Never (Never only applies to Radarr titles). You can undo from this page.`}
          confirmLabel="Hide"
          cancelLabel="Cancel"
          accentHex={props.accentHex}
          themeMode={props.themeMode}
          error={err}
          onCancel={() => setHideOpen(false)}
          onConfirm={() => void runHide()}
        />
      ) : null}
    </div>
  );
}
