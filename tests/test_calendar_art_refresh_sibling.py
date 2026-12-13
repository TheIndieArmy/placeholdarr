"""Calendar Coming Soon art enqueues onto a sibling art_refresh task run."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from services.source_of_truth import placeholder_art_reconciler as reconciler


class _StubSession:
    def close(self):
        return None


@pytest.fixture
def stub_session(monkeypatch):
    sess = _StubSession()
    monkeypatch.setattr(reconciler, "get_session", lambda: sess)
    return sess


def test_calendar_enqueue_spawns_sibling_and_links_jobs(stub_session, monkeypatch):
    monkeypatch.setattr(
        reconciler,
        "collect_placeholder_ids_for_art_scope",
        lambda _session, _scope: [11, 22, 33],
    )
    monkeypatch.setattr(
        reconciler,
        "determine_art_refresh_ids",
        lambda *_args, **_kwargs: [11, 22],
    )
    monkeypatch.setattr(
        "services.task_run_phases._task_run_key",
        lambda tid: "calendar_sync" if int(tid) == 100 else "art_refresh",
    )

    ensure_calls: list[dict] = []

    def fake_ensure(**kwargs):
        ensure_calls.append(dict(kwargs))
        return 501, False

    monkeypatch.setattr(
        "services.task_run_phases.ensure_art_refresh_follow_up_task_run",
        fake_ensure,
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

    def fake_enqueue(ids, *, session=None, merge_into_pending=False, payload_extras=None, skip_determination=False):
        enqueue_payloads.append(
            {
                "ids": list(ids),
                "merge_into_pending": bool(merge_into_pending),
                "payload_extras": dict(payload_extras or {}),
                "skip_determination": bool(skip_determination),
            }
        )
        return {"ok": True, "jobs_created": 1, "placeholder_count": len(ids)}

    monkeypatch.setattr(reconciler, "enqueue_placeholder_art_refresh", fake_enqueue)

    out = reconciler.enqueue_art_refresh_for_calendar_coming_soon(
        source="calendar_sync:manual",
        task_run_id=100,
    )

    assert out.get("enqueued") is True
    assert out.get("art_refresh_task_run_id") == 501
    assert out.get("art_refresh_task_reused") is False
    assert ensure_calls and ensure_calls[0]["parent_task_run_id"] == 100
    assert enqueue_payloads
    extras = enqueue_payloads[0]["payload_extras"]
    assert extras[reconciler.FULL_SYNC_TASK_RUN_ID_KEY] == 501
    assert extras[reconciler.ART_BACKFILL_TASK_RUN_ID_KEY] == 501
    assert extras[reconciler.ART_BACKFILL_REFRESH_ON_COMPLETION_KEY] is False
    assert seed_calls and seed_calls[0]["task_run_id"] == 501
    assert seed_calls[0]["skip_determination"] is True
    assert begin_calls and begin_calls[0]["task_run_id"] == 501
    assert publish_calls == [501]


def test_full_sync_enqueue_keeps_parent_task_run(stub_session, monkeypatch):
    monkeypatch.setattr(
        reconciler,
        "collect_placeholder_ids_for_art_scope",
        lambda _session, _scope: [7],
    )
    monkeypatch.setattr(
        reconciler,
        "determine_art_refresh_ids",
        lambda *_args, **_kwargs: [7],
    )
    monkeypatch.setattr("services.task_run_phases._task_run_key", lambda tid: "full_sync")

    def boom(**_kwargs):
        raise AssertionError("full_sync must not spawn an art_refresh sibling")

    monkeypatch.setattr(
        "services.task_run_phases.ensure_art_refresh_follow_up_task_run",
        boom,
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

    def fake_enqueue(ids, *, session=None, merge_into_pending=False, payload_extras=None, skip_determination=False):
        captured.append(dict(payload_extras or {}))
        return {"ok": True, "jobs_created": 1, "placeholder_count": len(ids)}

    monkeypatch.setattr(reconciler, "enqueue_placeholder_art_refresh", fake_enqueue)

    out = reconciler.enqueue_art_refresh_for_calendar_coming_soon(
        source="full_sync:manual",
        task_run_id=200,
    )

    assert out.get("art_refresh_task_run_id") == 200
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
