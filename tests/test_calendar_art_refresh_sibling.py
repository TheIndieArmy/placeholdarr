"""Calendar Coming Soon art enqueues inline on the parent sync task run."""

from __future__ import annotations

import pytest

from services.source_of_truth import placeholder_art_reconciler as reconciler


class _StubSession:
    def close(self):
        return None

    def query(self, *_args, **_kwargs):
        return _EmptyQuery()


class _EmptyQuery:
    def filter(self, *_args, **_kwargs):
        return self

    def all(self):
        return []


@pytest.fixture
def stub_session(monkeypatch):
    sess = _StubSession()
    monkeypatch.setattr(reconciler, "get_session", lambda: sess)
    return sess


def test_calendar_enqueue_uses_targeted_candidates_without_rescoping(stub_session, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("must not re-scope when candidate_placeholder_ids is supplied")

    monkeypatch.setattr(reconciler, "collect_placeholder_ids_for_art_scope", boom)
    monkeypatch.setattr(reconciler, "collect_coming_soon_placeholder_ids", boom)
    monkeypatch.setattr(
        reconciler,
        "determine_art_refresh_ids",
        lambda _s, ids, **_kwargs: [11, 22] if sorted(ids) == [11, 22, 33] else [],
    )
    monkeypatch.setattr("services.task_run_phases._load_summary", lambda _tid: {})

    seed_calls: list[dict] = []
    begin_calls: list[dict] = []
    publish_calls: list[int] = []
    enqueue_payloads: list[dict] = []

    monkeypatch.setattr(
        "services.task_live_progress.seed_art_refresh_live_phases",
        lambda tid, **kwargs: seed_calls.append({"task_run_id": int(tid), **kwargs}) or None,
    )
    monkeypatch.setattr(
        "services.task_run_phases.begin_art_backfill_phase",
        lambda tid, **kwargs: begin_calls.append({"task_run_id": int(tid), **kwargs}),
    )
    monkeypatch.setattr(
        "services.task_live_progress.publish_art_refresh_live",
        lambda tid, **_kwargs: publish_calls.append(int(tid)) or None,
    )

    def fake_enqueue_overlays(
        ids,
        *,
        session=None,
        source="",
        skip_determination=False,
        payload_extras=None,
        merge_into_pending=True,
    ):
        enqueue_payloads.append(
            {
                "ids": list(ids),
                "source": source,
                "merge_into_pending": bool(merge_into_pending),
                "payload_extras": dict(payload_extras or {}),
                "skip_determination": bool(skip_determination),
            }
        )
        return {
            "ok": True,
            "enqueued": True,
            "placeholder_count": len(ids),
            "unmatched_count": 0,
            "recipes": [{"recipe_id": 14, "ok": True, "jobs_created": 1, "placeholder_count": len(ids)}],
        }

    monkeypatch.setattr(
        "services.placeholder_overlay_recipe.enqueue_placeholder_overlays_for_ids",
        fake_enqueue_overlays,
    )

    out = reconciler.enqueue_art_refresh_for_calendar_coming_soon(
        candidate_placeholder_ids=[11, 22],
        status_changed_placeholder_ids=[33],
        source="calendar_sync:manual",
        task_run_id=100,
    )

    assert out.get("enqueued") is True
    assert out.get("candidates") == 3
    assert enqueue_payloads
    extras = enqueue_payloads[0]["payload_extras"]
    assert extras[reconciler.FULL_SYNC_TASK_RUN_ID_KEY] == 100
    assert extras[reconciler.ART_BACKFILL_TASK_RUN_ID_KEY] == 100
    assert extras[reconciler.ART_BACKFILL_REFRESH_ON_COMPLETION_KEY] is False
    assert extras.get("job_priority") is not None
    assert seed_calls and seed_calls[0]["task_run_id"] == 100
    assert seed_calls[0]["skip_determination"] is True
    assert begin_calls and begin_calls[0]["task_run_id"] == 100
    assert begin_calls[0]["batch_count"] == 1
    assert begin_calls[0]["placeholder_count"] == 2
    assert publish_calls == [100]


def test_calendar_enqueue_empty_targeted_candidates_returns_no_candidates(stub_session, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("must not re-scope when candidate_placeholder_ids is empty list")

    monkeypatch.setattr(reconciler, "collect_placeholder_ids_for_art_scope", boom)
    monkeypatch.setattr(reconciler, "collect_coming_soon_placeholder_ids", boom)

    out = reconciler.enqueue_art_refresh_for_calendar_coming_soon(
        candidate_placeholder_ids=[],
        status_changed_placeholder_ids=[],
        source="calendar_sync:manual",
        task_run_id=100,
    )

    assert out.get("ok") is True
    assert out.get("enqueued") is False
    assert out.get("reason") == "no_candidates"


def test_calendar_enqueue_skips_art_phase_when_all_unmatched(stub_session, monkeypatch):
    """Unattached slots produce 0 batches and must not leave art_backfill WORKING."""
    monkeypatch.setattr(
        reconciler,
        "determine_art_refresh_ids",
        lambda *_args, **_kwargs: [1, 2],
    )
    monkeypatch.setattr("services.task_run_phases._load_summary", lambda _tid: {})
    begin_calls: list[dict] = []
    seed_calls: list[dict] = []
    monkeypatch.setattr(
        "services.task_run_phases.begin_art_backfill_phase",
        lambda tid, **kwargs: begin_calls.append({"task_run_id": int(tid), **kwargs}),
    )
    monkeypatch.setattr(
        "services.task_live_progress.seed_art_refresh_live_phases",
        lambda tid, **kwargs: seed_calls.append({"task_run_id": int(tid), **kwargs}) or None,
    )
    monkeypatch.setattr(
        "services.task_live_progress.publish_art_refresh_live",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "services.placeholder_overlay_recipe.enqueue_placeholder_overlays_for_ids",
        lambda ids, **_kwargs: {
            "ok": True,
            "enqueued": False,
            "placeholder_count": len(ids),
            "unmatched_count": len(ids),
            "recipes": [],
        },
    )

    out = reconciler.enqueue_art_refresh_for_calendar_coming_soon(
        candidate_placeholder_ids=[1, 2, 3],
        source="calendar_sync:scheduled",
        task_run_id=898,
    )

    assert out.get("enqueued") is False
    assert out.get("batch_count") == 0
    assert out.get("reason") == "no_attached_recipes"
    assert begin_calls == []
    assert seed_calls == []


def test_full_sync_enqueue_keeps_parent_task_run(stub_session, monkeypatch):
    monkeypatch.setattr(
        reconciler,
        "determine_art_refresh_ids",
        lambda *_args, **_kwargs: [7],
    )
    monkeypatch.setattr("services.task_run_phases._load_summary", lambda _tid: {})
    monkeypatch.setattr(
        "services.task_live_progress.seed_art_refresh_live_phases",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "services.task_run_phases.begin_art_backfill_phase",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "services.task_live_progress.publish_art_refresh_live",
        lambda *_args, **_kwargs: None,
    )

    captured: list[dict] = []

    def fake_enqueue_overlays(ids, *, payload_extras=None, **_kwargs):
        captured.append(dict(payload_extras or {}))
        return {
            "ok": True,
            "enqueued": True,
            "placeholder_count": len(ids),
            "unmatched_count": 0,
            "recipes": [{"recipe_id": 14, "ok": True, "jobs_created": 1, "placeholder_count": len(ids)}],
        }

    monkeypatch.setattr(
        "services.placeholder_overlay_recipe.enqueue_placeholder_overlays_for_ids",
        fake_enqueue_overlays,
    )

    reconciler.enqueue_art_refresh_for_calendar_coming_soon(
        candidate_placeholder_ids=[7],
        source="full_sync:manual",
        task_run_id=200,
    )

    assert captured and captured[0][reconciler.FULL_SYNC_TASK_RUN_ID_KEY] == 200


def test_try_complete_linked_routes_art_refresh(monkeypatch):
    from services import task_run_phases as phases

    monkeypatch.setattr(phases, "_task_run_key", lambda _tid: "art_refresh")
    called: list[int] = []

    def fake_complete(tid, **kwargs):
        called.append(int(tid))
        return True

    monkeypatch.setattr(phases, "try_complete_art_refresh_task_run", fake_complete)
    assert phases.try_complete_linked_task_run(501) is True
    assert called == [501]
