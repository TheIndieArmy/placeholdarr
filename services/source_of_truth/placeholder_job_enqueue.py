"""Shared batched Job enqueue for placeholder-scoped worker tasks."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from core.config import settings
from core.logger import logger

from services.postgres.models import Job


def job_batch_size() -> int:
    return max(1, int(getattr(settings, "STATUS_JOB_BATCH_SIZE", 100) or 100))


def job_debounce_seconds() -> float:
    return max(0.0, float(getattr(settings, "STATUS_JOB_DEBOUNCE_SECONDS", 0.5) or 0.5))


def normalize_placeholder_ids(placeholder_ids: list[int] | tuple[int, ...] | None) -> list[int]:
    seen: set[int] = set()
    normalized: list[int] = []
    for value in placeholder_ids or []:
        if value is None:
            continue
        pid = int(value)
        if pid in seen:
            continue
        seen.add(pid)
        normalized.append(pid)
    return normalized


def job_placeholder_ids(job: Job) -> list[int]:
    payload = job.payload if isinstance(job.payload, dict) else {}
    return normalize_placeholder_ids(payload.get("placeholder_ids") or [])


def set_job_placeholder_ids(job: Job, placeholder_ids: list[int]) -> None:
    payload = dict(job.payload or {}) if isinstance(job.payload, dict) else {}
    payload["placeholder_ids"] = placeholder_ids
    job.payload = payload


def _placeholder_player_merge_flag(placeholder_ids: list[int], by_id: dict[int, bool] | None) -> bool:
    if not by_id:
        return True
    return any(bool(by_id.get(int(pid), True)) for pid in placeholder_ids)


def _job_player_metadata_refresh(job: Job) -> bool:
    payload = job.payload if isinstance(job.payload, dict) else {}
    return bool(payload.get("player_metadata_refresh", True))


def enqueue_batched_placeholder_job(
    job_type: str,
    placeholder_ids: list[int],
    session,
    *,
    player_metadata_refresh_by_id: dict[int, bool] | None = None,
    merge_into_pending: bool = True,
    payload_extras: dict[str, Any] | None = None,
    include_player_metadata_refresh: bool = False,
    batch_size: int | None = None,
) -> dict:
    """Enqueue one or more batched jobs for ``placeholder_ids``."""
    ids_remaining = normalize_placeholder_ids(placeholder_ids)
    if not ids_remaining:
        return {"ok": False, "reason": "no_placeholder_ids"}

    try:
        batch_size = max(1, int(batch_size)) if batch_size is not None else job_batch_size()
    except Exception:
        batch_size = job_batch_size()
    debounce_seconds = job_debounce_seconds()
    now = datetime.now(timezone.utc)
    run_after = now if debounce_seconds <= 0 else now + timedelta(seconds=debounce_seconds)

    touched_job_ids: list[int] = []
    created_jobs = 0
    updated_jobs = 0

    pending_jobs: list[Job] = []
    if merge_into_pending:
        pending_jobs = (
            session.query(Job)
            .filter(Job.job_type == job_type, Job.status == "PENDING")
            .order_by(Job.run_after.asc().nullsfirst(), Job.id.asc())
            .with_for_update(skip_locked=True)
            .all()
        )

    for job in pending_jobs:
        if not ids_remaining:
            break
        existing_ids = job_placeholder_ids(job)
        existing_set = set(existing_ids)
        job_modified = False
        payload = dict(job.payload or {}) if isinstance(job.payload, dict) else {}

        # 1. Deduplicate: if any requested pid is already in this pending job, mark it as covered
        already_in_job = [pid for pid in ids_remaining if pid in existing_set]
        if already_in_job:
            ids_remaining = [pid for pid in ids_remaining if pid not in existing_set]
            if include_player_metadata_refresh:
                needed = _placeholder_player_merge_flag(already_in_job, player_metadata_refresh_by_id)
                if needed and not _job_player_metadata_refresh(job):
                    payload["player_metadata_refresh"] = True
                    job_modified = True

        # 2. Add remaining pids to this job if it has capacity
        capacity = batch_size - len(existing_ids)
        if capacity > 0 and ids_remaining:
            additions: list[int] = []
            for pid in ids_remaining:
                additions.append(pid)
                existing_set.add(pid)
                if len(additions) >= capacity:
                    break

            if additions:
                payload["placeholder_ids"] = existing_ids + additions
                if include_player_metadata_refresh:
                    merged_flag = _job_player_metadata_refresh(job) or _placeholder_player_merge_flag(
                        additions, player_metadata_refresh_by_id
                    )
                    payload["player_metadata_refresh"] = merged_flag
                job_modified = True
                added_set = set(additions)
                ids_remaining = [pid for pid in ids_remaining if pid not in added_set]

        if job_modified:
            if payload_extras:
                extras_merge = dict(payload_extras)
                extras_merge.pop("batch_index_base", None)
                payload.update(extras_merge)
            job.payload = payload
            job.updated_at = now
            session.add(job)
            touched_job_ids.append(int(job.id))
            updated_jobs += 1
        elif already_in_job and int(job.id) not in touched_job_ids:
            touched_job_ids.append(int(job.id))

    from services.source_of_truth.job_priority import default_priority_for

    job_priority = default_priority_for(job_type)
    if isinstance(payload_extras, dict) and payload_extras.get("job_priority") is not None:
        try:
            job_priority = int(payload_extras.get("job_priority"))
        except Exception:
            pass
    stamp_batches = bool(
        isinstance(payload_extras, dict)
        and (payload_extras.get("art_backfill_run_id") or payload_extras.get("nfo_backfill_run_id"))
    )
    try:
        batch_index_base = (
            max(0, int(payload_extras.get("batch_index_base") or 0))
            if isinstance(payload_extras, dict)
            else 0
        )
    except Exception:
        batch_index_base = 0
    planned_new_batches = 0
    if stamp_batches and ids_remaining:
        planned_new_batches = (len(ids_remaining) + batch_size - 1) // batch_size
    created_job_ids: list[int] = []
    while ids_remaining:
        chunk = ids_remaining[:batch_size]
        ids_remaining = ids_remaining[batch_size:]
        extras_for_payload = dict(payload_extras or {})
        extras_for_payload.pop("batch_index_base", None)
        extras_for_payload.pop("job_priority", None)
        payload: dict[str, Any] = {"placeholder_ids": chunk, **extras_for_payload}
        if include_player_metadata_refresh:
            payload["player_metadata_refresh"] = _placeholder_player_merge_flag(
                chunk, player_metadata_refresh_by_id
            )
        if stamp_batches:
            created_jobs += 1
            payload["batch_index"] = int(batch_index_base + created_jobs)
            payload["batch_total"] = int(batch_index_base + (planned_new_batches or created_jobs))
        job = Job(
            job_type=job_type,
            payload=payload,
            status="PENDING",
            run_after=run_after,
            priority=job_priority,
        )
        session.add(job)
        session.flush()
        touched_job_ids.append(int(job.id))
        created_job_ids.append(int(job.id))
        if not stamp_batches:
            created_jobs += 1

    if stamp_batches and created_job_ids:
        total = len(created_job_ids)
        for index, job_id in enumerate(created_job_ids, start=1):
            job = session.query(Job).filter(Job.id == int(job_id)).first()
            if not job:
                continue
            payload = dict(job.payload or {}) if isinstance(job.payload, dict) else {}
            payload["batch_index"] = int(batch_index_base + index)
            payload["batch_total"] = int(batch_index_base + total)
            job.payload = payload
            session.add(job)

    session.commit()

    logger.debug(
        f"Queued {job_type} placeholders={len(normalize_placeholder_ids(placeholder_ids))} "
        f"jobs_touched={len(touched_job_ids)} jobs_created={created_jobs} jobs_updated={updated_jobs} "
        f"batch_size={batch_size} debounce_seconds={debounce_seconds:.3f}",
        extra={"emoji_type": "processing"},
    )

    return {
        "ok": True,
        "job_id": touched_job_ids[0] if touched_job_ids else None,
        "job_ids": touched_job_ids,
        "jobs_created": created_jobs,
        "jobs_updated": updated_jobs,
        "placeholder_count": len(normalize_placeholder_ids(placeholder_ids)),
    }
