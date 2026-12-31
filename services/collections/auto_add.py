"""Collections recipe Auto Add to Arr with prune (Phase AA).

Optional per-recipe: on sync, add missing titles from the recipe cut to Arr
(unmonitored, no search), tagged as Placeholdarr-owned. When a title leaves the
cut, after grace prune either removes the gated Arr row or applies Never.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Optional

from core.logger import logger

DEFAULT_PRUNE_DAYS = 7
MIN_PRUNE_DAYS = 1
MAX_PRUNE_DAYS = 90
PRUNE_MODES = ("remove", "never")
MAX_BATCH = 100
# Truncated-fetch guard: only judge a cut as "truncated" once the last trusted cut had this many
# titles, and accept a real shrink after this many consecutive held runs.
MIN_TRUNCATION_BASELINE = 3
MAX_UNTRUSTED_STREAK = 3


class AutoAddConfigError(ValueError):
    """Recipe auto-add settings are not valid."""


def _clamp_prune_days(raw: Any) -> int:
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = DEFAULT_PRUNE_DAYS
    return max(MIN_PRUNE_DAYS, min(MAX_PRUNE_DAYS, days))


def _prune_mode(raw: Any) -> str:
    mode = str(raw or "remove").strip().lower()
    return mode if mode in PRUNE_MODES else "remove"


def _normalize_target(raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    try:
        profile = int(raw.get("quality_profile_id") or 0)
    except (TypeError, ValueError):
        profile = 0
    key = str(raw.get("arr_instance_key") or "").strip()
    root = str(raw.get("root_folder_path") or "").strip()
    if not key and profile < 1 and not root:
        return None
    return {
        "arr_instance_key": key,
        "quality_profile_id": profile if profile > 0 else 0,
        "root_folder_path": root,
    }


def _target_complete(target: dict[str, Any]) -> bool:
    return bool(
        target.get("arr_instance_key")
        and int(target.get("quality_profile_id") or 0) > 0
        and target.get("root_folder_path")
    )


def normalize_block(raw: Any) -> Optional[dict[str, Any]]:
    """Normalize ``definition.auto_add``. ``None`` when the recipe has no block."""
    if not isinstance(raw, dict):
        return None
    targets: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    raw_targets = raw.get("targets")
    if isinstance(raw_targets, list):
        for item in raw_targets:
            target = _normalize_target(item)
            if not target:
                continue
            key = target["arr_instance_key"]
            if key and key in seen_keys:
                continue
            if key:
                seen_keys.add(key)
            targets.append(target)
    # Legacy single-target fields → one targets[] entry.
    if not targets:
        legacy = _normalize_target(raw)
        if legacy and (legacy["arr_instance_key"] or legacy["quality_profile_id"] or legacy["root_folder_path"]):
            targets = [legacy]
    block: dict[str, Any] = {
        "enabled": bool(raw.get("enabled")),
        "targets": targets,
        "prune_days": _clamp_prune_days(raw.get("prune_days", DEFAULT_PRUNE_DAYS)),
        "prune_mode": _prune_mode(raw.get("prune_mode")),
    }
    # Keep first target mirrored for older readers.
    if targets:
        block["arr_instance_key"] = targets[0]["arr_instance_key"]
        block["quality_profile_id"] = targets[0]["quality_profile_id"]
        block["root_folder_path"] = targets[0]["root_folder_path"]
    else:
        block["arr_instance_key"] = ""
        block["quality_profile_id"] = 0
        block["root_folder_path"] = ""
    tag = str(raw.get("arr_tag") or "").strip()
    if tag:
        block["arr_tag"] = tag
    return block


def block_from_definition(definition: Any) -> Optional[dict[str, Any]]:
    if not isinstance(definition, dict):
        return None
    return normalize_block(definition.get("auto_add"))


def auto_add_enabled(definition: Any) -> bool:
    block = block_from_definition(definition)
    return bool(block and block["enabled"])


def default_tag(recipe_id: int) -> str:
    return f"placeholdarr-auto-{int(recipe_id)}"


def validate_enabled_block(block: dict[str, Any], *, section_type: str) -> None:
    if section_type not in ("movie", "show"):
        raise AutoAddConfigError("Auto Add to Arr needs a movie or TV library.")
    targets = [t for t in (block.get("targets") or []) if isinstance(t, dict)]
    complete = [t for t in targets if _target_complete(t)]
    if not complete:
        arr_name = "Radarr" if section_type == "movie" else "Sonarr"
        raise AutoAddConfigError(
            f"Auto Add to Arr needs at least one {arr_name} instance, quality profile, and root folder."
        )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(raw: Any) -> Optional[datetime]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    text = str(raw).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def ownership_tag(block: dict[str, Any], recipe_id: int) -> str:
    from services.source_of_truth import arr_api

    raw = str(block.get("arr_tag") or "").strip() or default_tag(recipe_id)
    return arr_api.normalize_arr_tag_label(raw) or default_tag(recipe_id)


def _other_recipes_active_state(
    session_scope: Any,
    *,
    exclude_recipe_id: int,
    section_type: str,
    now: Optional[datetime] = None,
    stale_after: Optional[timedelta] = None,
) -> tuple[set[str], list[str]]:
    """Return ``(active_keys, stale_sibling_names)`` for other enabled Auto Add recipes.

    ``active_keys`` is the union of active cut keys across all other enabled Auto Add
    recipes of the same media type. ``stale_sibling_names`` lists enabled Auto Add
    siblings (whose seasonal window is active) that have never run or have not run
    within ``stale_after``; callers hold destructive prune execution while a sibling's
    cut is unknown or stale so a fast recipe cannot prune titles out from under a
    slower sibling.
    """
    from services.postgres.models import CollectionRecipe

    active: set[str] = set()
    stale_siblings: list[str] = []
    check_now = now or _utcnow()
    try:
        from services.collections.engine import window_is_active
    except Exception:
        window_is_active = None
    try:
        with session_scope() as session:
            rows = (
                session.query(CollectionRecipe)
                .filter(
                    CollectionRecipe.enabled.is_(True),  # noqa: E712
                    CollectionRecipe.plex_section_type == section_type,
                    CollectionRecipe.id != int(exclude_recipe_id),
                )
                .all()
            )
            for recipe in rows:
                defn = recipe.definition if isinstance(recipe.definition, dict) else {}
                if not auto_add_enabled(defn):
                    continue
                label = str(getattr(recipe, "name", "") or f"#{getattr(recipe, 'id', '?')}")
                summary = recipe.last_run_summary if isinstance(recipe.last_run_summary, dict) else {}
                aa = summary.get("auto_add") if isinstance(summary.get("auto_add"), dict) else {}

                # Off-season and paused siblings do not run, so they are never "stale", but the
                # titles they last held stay protected so a running sibling cannot prune them.
                dormant = False
                active_window = getattr(recipe, "active_window", None)
                if callable(window_is_active) and isinstance(active_window, dict):
                    if not window_is_active(active_window):
                        dormant = True
                if aa.get("skipped") == "paused":
                    dormant = True
                if aa.get("skipped") == "disabled":
                    continue

                if not dormant and stale_after is not None:
                    last_run = getattr(recipe, "last_run_at", None)
                    if isinstance(last_run, str):
                        last_run = _parse_ts(last_run)
                    elif isinstance(last_run, datetime) and last_run.tzinfo is None:
                        last_run = last_run.replace(tzinfo=timezone.utc)
                    # A sibling that ran recently but wrote no Auto Add block has an unknown cut.
                    if last_run is None or (check_now - last_run) > stale_after or not aa:
                        stale_siblings.append(label)
                if not aa:
                    continue
                raw_cut = aa.get("active_cut")
                if isinstance(raw_cut, list):
                    for key in raw_cut:
                        text = str(key or "").strip()
                        if text:
                            active.add(text)
                raw_members = aa.get("members")
                if isinstance(raw_members, dict):
                    for key, meta in raw_members.items():
                        if isinstance(meta, dict) and not meta.get("missing_since"):
                            active.update(_entry_alias_keys(key, meta))
    except Exception as exc:
        logger.warning(
            f"Collections auto-add: failed reading other recipes' active cuts: {exc}",
            extra={"emoji_type": "warning"},
        )
        # Unknown sibling state: fail closed so prune is held rather than running unprotected.
        stale_siblings.append("(sibling recipes unreadable)")
    return active, stale_siblings


def _other_recipes_active_keys(
    session_scope: Any,
    *,
    exclude_recipe_id: int,
    section_type: str,
) -> set[str]:
    """Union of active cut keys across all other enabled Auto Add recipes of the same media type."""
    active, _ = _other_recipes_active_state(
        session_scope,
        exclude_recipe_id=exclude_recipe_id,
        section_type=section_type,
    )
    return active


def run_job(
    *,
    recipe_id: int,
    definition: dict[str, Any],
    section_type: str,
    missing_items: list[dict[str, Any]],
    cut_keys: list[str],
    previous_summary: Optional[dict[str, Any]],
    paused: bool = False,
    skip_prune: bool = False,
    other_active_keys: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Add missing titles and prune Placeholdarr-owned Arr rows that left all cuts.

    ``cut_keys`` are identity keys for the current recipe candidate cut.
    ``missing_items`` are titles in that cut not yet in the catalog (to add).
    Ledger persists on ``last_run_summary.auto_add``.
    """
    block = block_from_definition(definition)
    if not block or not block["enabled"]:
        return {"skipped": "disabled"}
    prev_block: dict[str, Any] = {}
    if isinstance(previous_summary, dict) and isinstance(previous_summary.get("auto_add"), dict):
        prev_block = dict(previous_summary["auto_add"])
    if paused:
        out_paused: dict[str, Any] = {"skipped": "paused"}
        if isinstance(prev_block.get("members"), dict):
            out_paused["members"] = dict(prev_block["members"])
        if isinstance(prev_block.get("active_cut"), list):
            out_paused["active_cut"] = list(prev_block["active_cut"])
        if prev_block.get("cut_count"):
            out_paused["cut_count"] = int(prev_block["cut_count"])
        if prev_block.get("tag"):
            out_paused["tag"] = prev_block["tag"]
        return out_paused

    validate_enabled_block(block, section_type=section_type)

    from core.config import settings
    from services.postgres.db import session_scope
    from services.postgres.models import Movie, Series
    from services.source_of_truth import arr_api
    from services.source_of_truth import placeholder_policy

    arr_type = "radarr" if section_type == "movie" else "sonarr"
    targets = [t for t in (block.get("targets") or []) if _target_complete(t)]
    tag_label = ownership_tag(block, recipe_id)

    resolved: list[dict[str, Any]] = []
    for target in targets:
        instance_key = target["arr_instance_key"]
        instance = settings.resolve_arr_instance(arr_type, instance_key=instance_key)
        if not instance:
            raise AutoAddConfigError(f"Unknown {arr_type} instance {instance_key!r}")
        url = str(instance.get("url") or "")
        api_key = str(instance.get("api_key") or "")
        tag_id = arr_api.ensure_arr_tag(url=url, api_key=api_key, label=tag_label)
        if tag_id is None:
            raise AutoAddConfigError(f"Could not create or find Arr tag {tag_label!r} on {instance_key}")
        resolved.append(
            {
                "arr_instance_key": instance_key,
                "quality_profile_id": int(target["quality_profile_id"]),
                "root_folder_path": str(target["root_folder_path"]),
                "url": url,
                "api_key": api_key,
                "tag_id": int(tag_id),
            }
        )

    cut_set = {str(k) for k in cut_keys if k}
    prev = dict(prev_block.get("members") or {})

    # Fetch-safety guard: a sharply truncated TMDB fetch must not start or advance prune.
    # The baseline is the last TRUSTED cut size; untrusted runs preserve it (they do not zero it),
    # so a second consecutive truncated fetch is still held. A list that really did shrink is
    # accepted after MAX_UNTRUSTED_STREAK held runs in a row so prune cannot be blocked forever.
    prev_cut_count = int(prev_block.get("cut_count") or 0)
    prev_streak = int(prev_block.get("untrusted_streak") or 0) if prev_block.get("fetch_untrusted") else 0
    looks_truncated = prev_cut_count >= MIN_TRUNCATION_BASELINE and len(cut_set) < max(1, prev_cut_count // 2)
    fetch_untrusted = looks_truncated and prev_streak < MAX_UNTRUSTED_STREAK
    untrusted_streak = prev_streak + 1 if fetch_untrusted else 0

    now = _utcnow()
    prune_days = int(block["prune_days"])
    prune_mode = block["prune_mode"]
    grace = timedelta(days=prune_days)

    stale_siblings: list[str] = []
    if other_active_keys is None:
        other_active, stale_siblings = _other_recipes_active_state(
            session_scope,
            exclude_recipe_id=recipe_id,
            section_type=section_type,
            now=now,
            stale_after=timedelta(days=max(1, prune_days)),
        )
    else:
        other_active = {str(k) for k in other_active_keys if k}
    protected_keys = cut_set | other_active

    # Hold the prune clock (not just the prune call) while the cut is untrusted, the caller asked
    # to skip prune, or a sibling recipe's cut is unknown/stale. Otherwise ``missing_since`` keeps
    # aging during the hold and prune fires the moment the hold lifts.
    hold_prune = fetch_untrusted or bool(skip_prune) or bool(stale_siblings)

    members: dict[str, dict[str, Any]] = {}
    protected_by_other = 0
    for key, meta in prev.items():
        if not isinstance(meta, dict):
            continue
        entry = dict(meta)
        # Ledger keys are "id" or "id@instance". Title stays protected if on ANY active cut.
        base = key.split("@", 1)[0]
        aliases = _entry_alias_keys(key, entry)
        if aliases & protected_keys:
            if not (aliases & cut_set) and (aliases & other_active):
                protected_by_other += 1
            entry.pop("missing_since", None)
            entry.setdefault("since", _iso(now))
            members[key] = entry
        elif hold_prune:
            # Preserve existing ledger state untouched on a truncated fetch or paused child.
            members[key] = entry
        else:
            if not entry.get("missing_since"):
                entry["missing_since"] = _iso(now)
            members[key] = entry

    to_add = list(missing_items or [])[:MAX_BATCH]
    add_items = [
        SimpleNamespace(
            title=row.get("title"),
            year=row.get("year"),
            tmdb_id=row.get("tmdb_id"),
            tvdb_id=row.get("tvdb_id"),
            imdb_id=row.get("imdb_id"),
        )
        for row in to_add
    ]
    added = 0
    add_errors = 0
    for dest in resolved:
        if not add_items:
            break
        results = arr_api.add_missing_titles(
            media_type=section_type,
            url=dest["url"],
            api_key=dest["api_key"],
            items=add_items,
            quality_profile_id=dest["quality_profile_id"],
            root_folder_path=dest["root_folder_path"],
            monitored=False,
            search=False,
            tag_ids=[dest["tag_id"]],
            instance_key=dest["arr_instance_key"],
        )
        for row, item in zip(results, to_add):
            status = str((row or {}).get("status") or "")
            if status in ("ok", "skipped"):
                if status == "ok":
                    added += 1
                base = _item_key(item, section_type)
                if base:
                    ledger_key = f"{base}@{dest['arr_instance_key']}"
                    members[ledger_key] = {
                        "since": _iso(now),
                        "instance_key": dest["arr_instance_key"],
                        "tmdb_id": item.get("tmdb_id"),
                        "tvdb_id": item.get("tvdb_id"),
                        "imdb_id": item.get("imdb_id"),
                        "title": item.get("title"),
                    }
                    cut_set.add(base)
                    protected_keys.add(base)
            elif status == "error":
                add_errors += 1

    dest_by_key = {d["arr_instance_key"]: d for d in resolved}
    restored = _restore_pruned_members(
        section_type=section_type,
        cut_set=cut_set,
        dest_by_key=dest_by_key,
        members=members,
        now=now,
        placeholder_policy=placeholder_policy,
        arr_api=arr_api,
        Movie=Movie,
        Series=Series,
        session_scope=session_scope,
    )

    pruned = 0
    soft_never = 0
    prune_skipped = 0

    if stale_siblings:
        logger.info(
            f"Collections auto-add: holding prune for recipe={recipe_id} because sibling Auto Add "
            f"recipe(s) have not run recently: {', '.join(stale_siblings)}",
            extra={"emoji_type": "info"},
        )

    if not hold_prune:
        for key, entry in list(members.items()):
            if _entry_alias_keys(key, entry) & protected_keys:
                continue
            missing_since = _parse_ts(entry.get("missing_since"))
            if missing_since is None:
                continue
            if now - missing_since < grace:
                continue
            instance_key = str(entry.get("instance_key") or "")
            if not instance_key and "@" in key:
                instance_key = key.split("@", 1)[1]
            dest = dest_by_key.get(instance_key) or (resolved[0] if len(resolved) == 1 else None)
            if dest is None:
                prune_skipped += 1
                continue
            ok, action = _prune_one(
                section_type=section_type,
                instance_key=dest["arr_instance_key"],
                url=dest["url"],
                api_key=dest["api_key"],
                tag_id=dest["tag_id"],
                entry=entry,
                prune_mode=prune_mode,
                placeholder_policy=placeholder_policy,
                arr_api=arr_api,
                Movie=Movie,
                Series=Series,
                session_scope=session_scope,
            )
            if action == "removed":
                pruned += 1
                members.pop(key, None)
            elif action == "never":
                soft_never += 1
                members.pop(key, None)
            else:
                prune_skipped += 1
                if not ok:
                    logger.info(
                        f"Collections auto-add: skip prune key={key} recipe={recipe_id}",
                        extra={"emoji_type": "info"},
                    )

    prev_active = list(prev_block.get("active_cut") or []) if isinstance(prev_block.get("active_cut"), list) else []
    if fetch_untrusted and prev_active:
        active_cut = prev_active
    elif skip_prune and prev_active:
        active_cut = sorted(set(prev_active) | cut_set)
    else:
        active_cut = sorted(cut_set)
    summary = {
        "added": added,
        "add_errors": add_errors,
        "restored": restored,
        "pruned": pruned,
        "soft_never": soft_never,
        "prune_skipped": prune_skipped,
        "protected_by_other_recipes": protected_by_other,
        "fetch_untrusted": fetch_untrusted,
        "members": members,
        "active_cut": active_cut,
        "tag": tag_label,
        "prune_mode": prune_mode,
        "cut_count": prev_cut_count if fetch_untrusted else len(cut_set),
        "untrusted_streak": untrusted_streak,
        "targets": len(resolved),
    }
    if stale_siblings:
        summary["prune_held_stale_siblings"] = stale_siblings
    logger.info(
        f"Collections: recipe {recipe_id} auto-add "
        f"(added={added}, restored={restored}, pruned={pruned}, never={soft_never}, "
        f"protected={protected_by_other}, untrusted={fetch_untrusted}, members={len(members)})",
        extra={"emoji_type": "info"},
    )
    return summary


def _entry_alias_keys(key: str, entry: dict[str, Any]) -> set[str]:
    """Every identity key a ledger entry can be matched by.

    Ledger keys use one id (movies: tmdb first; shows: tvdb first) while a recipe cut may
    carry a different id for the same title (engine keys are tmdb first). Matching on all
    stored ids keeps a title that is still on a list from looking "missing".
    """
    out: set[str] = set()
    base = str(key or "").split("@", 1)[0].strip()
    if base:
        out.add(base)
    for field, prefix in (("tmdb_id", "tmdb"), ("tvdb_id", "tvdb")):
        try:
            value = int(entry.get(field) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            out.add(f"{prefix}:{value}")
    imdb = str(entry.get("imdb_id") or "").strip()
    if imdb:
        out.add(f"imdb:{imdb}")
    return out


def _item_key(item: dict[str, Any], section_type: str) -> Optional[str]:
    if section_type == "movie":
        tid = item.get("tmdb_id")
        if tid:
            return f"tmdb:{int(tid)}"
        imdb = str(item.get("imdb_id") or "").strip()
        return f"imdb:{imdb}" if imdb else None
    tvdb = item.get("tvdb_id")
    if tvdb:
        return f"tvdb:{int(tvdb)}"
    tid = item.get("tmdb_id")
    if tid:
        return f"tmdb:{int(tid)}"
    imdb = str(item.get("imdb_id") or "").strip()
    return f"imdb:{imdb}" if imdb else None


def _prune_one(
    *,
    section_type: str,
    instance_key: str,
    url: str,
    api_key: str,
    tag_id: int,
    entry: dict[str, Any],
    prune_mode: str,
    placeholder_policy: Any,
    arr_api: Any,
    Movie: Any,
    Series: Any,
    session_scope: Any,
) -> tuple[bool, str]:
    """Return (ok, action) where action is removed|never|skipped."""
    arr_id = 0
    row_id = 0
    with session_scope() as session:
        row = _find_row(session, Movie, Series, section_type, instance_key, entry)
        if row is None:
            return True, "removed"  # already gone from our catalog
        # Real column names: Movie.radarr_monitored / Movie.has_file,
        # Series.sonarr_monitored / Series.has_files / Series.episode_files.
        monitored_attr = "radarr_monitored" if section_type == "movie" else "sonarr_monitored"
        if bool(getattr(row, monitored_attr, False)):
            return False, "skipped"
        if section_type == "show":
            has_file = bool(getattr(row, "has_files", False)) or int(getattr(row, "episode_files", 0) or 0) > 0
        else:
            has_file = bool(getattr(row, "has_file", False))
        if has_file:
            return False, "skipped"
        if bool(getattr(row, "block_placeholder", False)):
            if prune_mode == "remove":
                # Already Never; leave alone for remove mode.
                return False, "skipped"
            # Never overwrite a user's manual or Arr-tag Never with source="auto_add";
            # otherwise a later re-entry would undo their explicit Never choice.
            existing_src = str(getattr(row, "placeholder_policy_source", None) or "").strip().lower()
            if existing_src in ("manual", "tag"):
                return False, "skipped"

        arr_id = int(getattr(row, "radarrid" if section_type == "movie" else "sonarrid", 0) or 0)
        if arr_id < 1:
            return False, "skipped"

        # Must still carry our ownership tag when we can read Arr tags from payload.
        if not _row_has_tag(row, tag_id):
            return False, "skipped"

        row_id = int(getattr(row, "id", 0) or 0)
        if prune_mode == "never":
            placeholder_policy.apply_placeholder_policy(row, policy="never", source="auto_add")
            session.add(row)
            session.commit()
            never_row_id = row_id
        else:
            never_row_id = 0

    if prune_mode == "never":
        if never_row_id:
            _materialize_policy_change(section_type, never_row_id, policy="never")
        return True, "never"

    # Arr HTTP outside the DB session.
    deleted = (
        arr_api.delete_radarr_movie(arr_id, url=url, api_key=api_key, delete_files=False)
        if section_type == "movie"
        else arr_api.delete_sonarr_series(arr_id, url=url, api_key=api_key, delete_files=False)
    )
    if not deleted:
        return False, "skipped"
    if row_id:
        with session_scope() as session:
            model = Movie if section_type == "movie" else Series
            row = session.query(model).filter(model.id == row_id).first()
            if row is not None:
                row.is_deleted = True
                session.add(row)
                session.commit()
    return True, "removed"


def _find_row(session, Movie, Series, section_type: str, instance_key: str, entry: dict[str, Any]):
    if section_type == "movie":
        q = session.query(Movie).filter(
            Movie.instance_key == instance_key,
            Movie.is_deleted.is_(False),  # noqa: E712
        )
        tid = entry.get("tmdb_id")
        if tid:
            return q.filter(Movie.tmdbid == int(tid)).first()
        imdb = str(entry.get("imdb_id") or "").strip()
        if imdb:
            return q.filter(Movie.imdbid == imdb).first()
        return None
    q = session.query(Series).filter(
        Series.instance_key == instance_key,
        Series.is_deleted.is_(False),  # noqa: E712
    )
    tvdb = entry.get("tvdb_id")
    if tvdb:
        return q.filter(Series.tvdbid == int(tvdb)).first()
    tid = entry.get("tmdb_id")
    if tid:
        return q.filter(Series.sonarr_tmdbid == int(tid)).first()
    imdb = str(entry.get("imdb_id") or "").strip()
    if imdb:
        return q.filter(Series.imdbid == imdb).first()
    return None


def _row_keys(row: Any, section_type: str) -> list[str]:
    keys: list[str] = []
    if section_type == "movie":
        tid = getattr(row, "tmdbid", None)
        if tid:
            keys.append(f"tmdb:{int(tid)}")
        imdb = str(getattr(row, "imdbid", None) or "").strip()
        if imdb:
            keys.append(f"imdb:{imdb}")
        return keys
    tvdb = getattr(row, "tvdbid", None)
    if tvdb:
        keys.append(f"tvdb:{int(tvdb)}")
    tid = getattr(row, "sonarr_tmdbid", None)
    if tid:
        keys.append(f"tmdb:{int(tid)}")
    imdb = str(getattr(row, "imdbid", None) or "").strip()
    if imdb:
        keys.append(f"imdb:{imdb}")
    return keys


def _row_tag_ids(row: Any) -> Optional[list[int]]:
    """Return Arr tag IDs from payload or direct tag attribute, or None if unavailable."""
    raw = getattr(row, "tags", None) or getattr(row, "arr_tags", None) or getattr(row, "radarr_tags", None)
    if raw is None:
        for payload_attr in ("radarr_payload_raw", "sonarr_payload_raw"):
            payload = getattr(row, payload_attr, None)
            if isinstance(payload, dict) and isinstance(payload.get("tags"), list):
                raw = payload.get("tags")
                break
    if not isinstance(raw, list):
        return None
    out: list[int] = []
    for item in raw:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            continue
    return out


def _row_has_tag(row: Any, tag_id: int) -> bool:
    """Best-effort: accept if tags unknown (legacy) or tag id present."""
    tag_ids = _row_tag_ids(row)
    if tag_ids is None:
        return True
    return int(tag_id) in tag_ids


def _materialize_policy_change(section_type: str, row_id: int, *, policy: str) -> None:
    """Best-effort immediate placeholder create/delete after an Auto Add policy flip."""
    if not row_id:
        return
    try:
        if policy == "never":
            from services.source_of_truth.placeholder_policy import (
                apply_movie_placeholder_policy_fast,
                apply_series_gate_fast,
            )

            if section_type == "movie":
                apply_movie_placeholder_policy_fast(int(row_id))
            else:
                apply_series_gate_fast(int(row_id), policy="never")
            return

        # Restored to auto: run determination + materialization so placeholders return promptly.
        from services.source_of_truth.determiner import run_determination_for_entities
        from services.source_of_truth.materializer import run_materialization_for_entities

        if section_type == "movie":
            run_determination_for_entities(movie_ids=[int(row_id)], episode_ids=[])
            run_materialization_for_entities(
                movie_ids=[int(row_id)],
                episode_ids=[],
                observation_source=f"auto_add_restore_movie:{row_id}",
            )
        else:
            from services.postgres.db import session_scope
            from services.postgres.models import Episode, Season

            with session_scope() as ep_session:
                episode_ids = [
                    int(r[0])
                    for r in ep_session.query(Episode.id)
                    .join(Season, Episode.season_id == Season.id)
                    .filter(Season.series_id == int(row_id), Episode.is_deleted == False)  # noqa: E712
                    .all()
                    if r[0] is not None
                ]
            if episode_ids:
                run_determination_for_entities(movie_ids=[], episode_ids=episode_ids)
                run_materialization_for_entities(
                    movie_ids=[],
                    episode_ids=episode_ids,
                    observation_source=f"auto_add_restore_series:{row_id}",
                )
    except Exception as exc:
        logger.warning(
            f"Collections auto-add: policy follow-up failed section={section_type} id={row_id} policy={policy}: {exc}",
            extra={"emoji_type": "warning"},
        )


def _restore_pruned_members(
    *,
    section_type: str,
    cut_set: set[str],
    dest_by_key: dict[str, dict[str, Any]],
    members: dict[str, dict[str, Any]],
    now: datetime,
    placeholder_policy: Any,
    arr_api: Any,
    Movie: Any,
    Series: Any,
    session_scope: Any,
) -> int:
    """Restore titles previously set to Never by Auto Add prune when they re-enter an active cut.

    Only rows with ``block_placeholder=True`` AND ``placeholder_policy_source == "auto_add"``
    are eligible. Manual UI Never (``source="manual"``) and Arr Never tags (``source="tag"``)
    are never overridden.
    """
    if not cut_set or not dest_by_key:
        return 0

    model = Movie if section_type == "movie" else Series
    target_instances = list(dest_by_key.keys())
    restored_followups: list[tuple[int, int, str, list[int] | None]] = []

    with session_scope() as session:
        rows = (
            session.query(model)
            .filter(
                model.instance_key.in_(target_instances),
                model.is_deleted.is_(False),  # noqa: E712
                model.block_placeholder.is_(True),  # noqa: E712
                model.placeholder_policy_source == "auto_add",
            )
            .all()
        )
        for row in rows:
            keys = _row_keys(row, section_type)
            matched_key = next((k for k in keys if k in cut_set), None)
            if not matched_key:
                continue
            inst = str(getattr(row, "instance_key", "") or "")
            dest = dest_by_key.get(inst)
            if not dest:
                continue
            placeholder_policy.apply_placeholder_policy(row, policy="auto", source="auto_add")
            session.add(row)
            ledger_key = f"{matched_key}@{inst}"
            members[ledger_key] = {
                "since": _iso(now),
                "instance_key": inst,
                "tmdb_id": getattr(row, "tmdbid" if section_type == "movie" else "sonarr_tmdbid", None),
                "tvdb_id": None if section_type == "movie" else getattr(row, "tvdbid", None),
                "imdb_id": getattr(row, "imdbid", None),
                "title": getattr(row, "title", None),
            }
            row_id = int(getattr(row, "id", 0) or 0)
            arr_id = int(getattr(row, "radarrid" if section_type == "movie" else "sonarrid", 0) or 0)
            existing_tags = _row_tag_ids(row)
            restored_followups.append((row_id, arr_id, inst, existing_tags))
        if restored_followups:
            session.commit()

    # Best-effort post-commit work outside the DB session: ensure ownership tag on cross-recipe
    # re-entry and trigger immediate placeholder re-materialization.
    for row_id, arr_id, inst, existing_tags in restored_followups:
        dest = dest_by_key.get(inst)
        if dest and arr_id > 0 and existing_tags is not None and int(dest["tag_id"]) not in existing_tags:
            next_tags = sorted(set(existing_tags) | {int(dest["tag_id"])})
            try:
                if section_type == "movie" and hasattr(arr_api, "set_radarr_movie_tags"):
                    arr_api.set_radarr_movie_tags(arr_id, next_tags, url=dest["url"], api_key=dest["api_key"])
                elif section_type == "show" and hasattr(arr_api, "set_sonarr_series_tags"):
                    arr_api.set_sonarr_series_tags(arr_id, next_tags, url=dest["url"], api_key=dest["api_key"])
            except Exception:
                pass
        if row_id:
            _materialize_policy_change(section_type, row_id, policy="auto")

    return len(restored_followups)


def preview_lineup(
    definition: dict[str, Any],
    *,
    section_type: str,
    section_ids: Optional[list[int]] = None,
    recipe_id: Optional[int] = None,
) -> dict[str, Any]:
    """Ranked top-N lineup for the editor when Auto Add is on.

    Dry-runs the real determination resolver so every title in the catalog shows
    its honest state (``in_library``, ``in_plex``, ``queued``, ``outside_lookahead``,
    ``suppressed``, or ``never``), while titles not yet in Arr show ``pending``.
    """
    from services.collections.engine import (
        MISSING_FROM_ARR_CAP,
        MAX_COLLECTION_ITEMS,
        RecipeValidationError,
        _candidate_cut,
        _candidate_in_catalog,
        _candidate_poster_url,
        _catalog_id_sets,
        _gather_source_candidates,
        _load_catalog_rows,
        _candidate_id_sets,
        _media_type_for_section,
        _tmdb_genre_map,
        tmdb_genre_ids_from_filters,
        validate_definition,
    )
    from services.collections.membership import (
        classify_catalog_rows_for_preview,
        definition_ignores_lookahead,
    )
    from services.postgres.db import session_scope

    try:
        normalized = validate_definition(definition, section_type=section_type)
    except RecipeValidationError as exc:
        return {"placeholders_notice": str(exc), "lineup_mode": "auto_add"}

    limit = normalized.get("limit")
    if not limit or int(limit) < 1:
        return {
            "placeholders_notice": "Set Max items (the top N) to see what Auto Add will send.",
            "lineup_mode": "auto_add",
        }

    ignore_lookahead = definition_ignores_lookahead(normalized)
    media_type = _media_type_for_section(section_type)
    genre_map = _tmdb_genre_map(media_type)
    candidates = _gather_source_candidates(
        normalized["sources"],
        media_type,
        tmdb_genre_ids=tmdb_genre_ids_from_filters(normalized["filters"]),
        ignore_lookahead=ignore_lookahead,
    )
    if candidates is None:
        return {
            "placeholders_notice": "Add a list source to see what Auto Add will send.",
            "lineup_mode": "auto_add",
        }

    cap = min(int(limit), MAX_COLLECTION_ITEMS, MISSING_FROM_ARR_CAP, MAX_BATCH)
    cut = _candidate_cut(
        candidates,
        section_type,
        filters=normalized["filters"],
        pins=normalized["pins"],
        genre_map=genre_map,
        cap=cap,
        sort=normalized["sort"],
        sort_provider=normalized.get("sort_provider"),
    )
    if not cut:
        return {
            "lineup": [],
            "lineup_summary": {
                "arr": 0,
                "in_library": 0,
                "in_plex": 0,
                "queued": 0,
                "outside_lookahead": 0,
                "suppressed": 0,
                "never": 0,
                "sourced": 0,
                "pending": 0,
                "leaving": 0,
                "skipped": 0,
            },
            "outside_lookahead_count": 0,
            "lineup_mode": "auto_add",
        }

    id_sets = _candidate_id_sets(cut)
    rows = _load_catalog_rows(section_type, id_sets)
    catalog_ids = _catalog_id_sets(rows, section_type)
    with session_scope() as session:
        state_map = classify_catalog_rows_for_preview(
            session,
            section_type,
            rows,
            ignore_lookahead=ignore_lookahead,
            exclude_recipe_id=recipe_id,
            cut_identities=cut,
        )

    # Which of the selected Plex libraries hold each title, so the editor can dim titles that
    # a focused library lacks. Left as None (unknown) when Plex cannot be read.
    libraries_by_rank: dict[int, list[int]] = {}
    if section_ids:
        from services.media_servers import plex_collections

        groups: list[list[str]] = []
        for candidate in cut:
            keys: list[str] = []
            tid = candidate.get("tmdb_id")
            vid = candidate.get("tvdb_id")
            if section_type != "movie" and vid:
                keys.append(f"tvdb:{int(vid)}")
            if tid:
                keys.append(f"tmdb:{int(tid)}")
            groups.append(keys or ["tmdb:0"])
        try:
            for sid in section_ids:
                mask = plex_collections.membership_mask(int(sid), section_type, groups)
                for index, present in enumerate(mask):
                    libraries_by_rank.setdefault(index, [])
                    if present:
                        libraries_by_rank[index].append(int(sid))
        except plex_collections.PlexCollectionsError:
            libraries_by_rank = {}

    lineup: list[dict[str, Any]] = []
    summary = {
        "arr": 0,
        "in_library": 0,
        "in_plex": 0,
        "queued": 0,
        "outside_lookahead": 0,
        "suppressed": 0,
        "never": 0,
        "sourced": 0,
        "pending": 0,
        "leaving": 0,
        "skipped": 0,
    }
    for rank, candidate in enumerate(cut, start=1):
        in_catalog = _candidate_in_catalog(candidate, catalog_ids)
        if not in_catalog:
            state = "pending"
        else:
            state = None
            tid = candidate.get("tmdb_id")
            vid = candidate.get("tvdb_id")
            imdb = candidate.get("imdb_id")
            if tid and f"tmdb:{int(tid)}" in state_map:
                state = state_map[f"tmdb:{int(tid)}"]
            elif vid and f"tvdb:{int(vid)}" in state_map:
                state = state_map[f"tvdb:{int(vid)}"]
            elif imdb and f"imdb:{str(imdb).strip()}" in state_map:
                state = state_map[f"imdb:{str(imdb).strip()}"]
            if state is None:
                state = "in_plex"
            if state in ("in_library", "in_plex"):
                summary["arr"] = summary.get("arr", 0) + 1
        summary[state] = summary.get(state, 0) + 1
        lineup.append(
            {
                "rank": rank,
                "tmdb_id": candidate.get("tmdb_id"),
                "title": candidate.get("title") or "Untitled",
                "year": candidate.get("year"),
                "poster": _candidate_poster_url(candidate),
                "state": state,
                "reason": None,
                "in_libraries": libraries_by_rank.get(rank - 1) if libraries_by_rank else None,
            }
        )
    return {
        "lineup": lineup,
        "lineup_summary": summary,
        "outside_lookahead_count": int(summary.get("outside_lookahead") or 0),
        "lineup_mode": "auto_add",
    }
