from types import SimpleNamespace

from services.source_of_truth import calendar_phase


def test_episode_calendar_paths_resolve_season_and_series_models(monkeypatch):
    """Regression: Season/Series were not imported, so every chunk with an episode failed to plan."""
    from services.collections import membership
    from services.source_of_truth import placeholder_policy

    season = SimpleNamespace(id=7, series_id=9)
    series = SimpleNamespace(id=9)
    episode = SimpleNamespace(id=5, season_id=7, air_date=None, has_file=False, force_placeholder=False)
    placeholder = SimpleNamespace(movie_id=None, episode_id=5)

    class _Session:
        def get(self, model, _id):
            if model is calendar_phase.Episode:
                return episode
            if model is calendar_phase.Season:
                return season
            if model is calendar_phase.Series:
                return series
            return None

    exempt = SimpleNamespace(
        is_series_exempt=lambda s: True,
        next_unaired_episode_ids_for_series=lambda session, ids, now_date=None: {5},
    )
    monkeypatch.setattr(placeholder_policy, "episode_effectively_pinned", lambda session, ep: False)
    monkeypatch.setattr(membership, "load_lookahead_exempt_sets", lambda session: exempt)

    assert calendar_phase._placeholder_force_pinned(_Session(), placeholder) is True
    decision = calendar_phase.compute_calendar_decision_for_episode(episode, session=_Session())
    assert decision is not None
