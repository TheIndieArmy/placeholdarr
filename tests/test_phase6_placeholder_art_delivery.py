"""Phase 6: placeholder poster delivery router (sidecar vs API)."""

from __future__ import annotations

from unittest.mock import patch

from services.placeholder_art_delivery import (
    DeliveryMode,
    delivery_mode_for_server,
    ordered_placeholder_delivery_targets,
    placeholder_delivery_targets,
    PlaceholderDeliveryTarget,
    sidecar_refresh_needed,
)


def test_delivery_mode_plex_cs_sidecar_released_api():
    assert delivery_mode_for_server(server_type="plex", coming_soon=True) == "sidecar"
    assert delivery_mode_for_server(server_type="plex", coming_soon=False) == "api"
    assert delivery_mode_for_server(server_type="jellyfin", coming_soon=True) == "api"
    assert delivery_mode_for_server(server_type="emby", coming_soon=False) == "api"


def test_ordered_targets_sidecar_before_api():
    targets = [
        PlaceholderDeliveryTarget("jellyfin", "jf-1", "api", True),
        PlaceholderDeliveryTarget("plex", "1", "sidecar", True),
        PlaceholderDeliveryTarget("emby", "em-1", "api", True),
    ]
    ordered = ordered_placeholder_delivery_targets(targets)
    assert [t.server_type for t in ordered] == ["plex", "jellyfin", "emby"]
    assert ordered[0].delivery == "sidecar"


def test_post_compose_delivery_does_not_strip_before_upload():
    """Regression: strip after compose removes JPEG before API read."""
    from unittest.mock import MagicMock

    from services.placeholder_art_delivery import post_compose_delivery_for_movie

    movie = MagicMock()
    movie.id = 1
    with (
        patch("services.placeholder_art_delivery.strip_composited_sidecar_for_released") as strip,
        patch("services.placeholder_art_delivery.deliver_placeholder_movie_poster", return_value={"ok": True}),
        patch(
            "services.placeholder_poster_art._movie_or_episode_banner_state",
            return_value=(None, False, None),
        ),
    ):
        post_compose_delivery_for_movie(MagicMock(), movie=movie, folder="/tmp/x", recipe_id=1)
    strip.assert_not_called()


def test_sidecar_refresh_only_for_coming_soon():
    assert sidecar_refresh_needed(True) is True
    assert sidecar_refresh_needed(False) is False


@patch("services.placeholder_art_delivery._server_enabled", return_value=True)
@patch("services.library_destinations.placeholder_library_for_folder")
def test_placeholder_delivery_targets_modes(mock_lib, _enabled):
    from services import placeholder_art_delivery as mod

    mock_lib.side_effect = lambda folder, st: {"plex": 1, "jellyfin": "jf", "emby": "em"}.get(st)

    cs = mod.placeholder_delivery_targets("/placeholdarr/movies/x", coming_soon=True)
    assert len(cs) == 3
    by_st = {t.server_type: t.delivery for t in cs}
    assert by_st["plex"] == "sidecar"
    assert by_st["jellyfin"] == "api"
    assert by_st["emby"] == "api"

    rel = mod.placeholder_delivery_targets("/placeholdarr/movies/x", coming_soon=False)
    assert all(t.delivery == "api" for t in rel)