"""Overlay recipes: migration seed, lane matching, and profile helpers."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from services.overlay_recipes import (
    MIGRATED_KEY,
    recipe_has_overlay_content,
    should_migrate_profile_to_overlay,
    _library_matches_recipe,
    profile_body_for_recipe,
    recipe_profile_key,
)
from services.postgres.models import OverlayRecipe


def test_recipe_profile_key_and_profile_body():
    row = OverlayRecipe(
        name="Test",
        lane="real",
        media_type="movie",
        variant="default",
        layout_json={"labels": ["A"], "grayscale": True},
    )
    assert recipe_profile_key(row) == "movie.real.default"
    body = profile_body_for_recipe(row)
    assert body.get("labels") == ["A"]
    assert body.get("grayscale") is True


def test_library_matches_recipe_lane_and_type():
    recipe = OverlayRecipe(
        name="Real movies",
        lane="real",
        media_type="movie",
        variant="default",
        layout_json={},
    )
    ok, _ = _library_matches_recipe(recipe, {"section_type": "movie", "is_placeholder_section": False})
    assert ok is True
    ok, err = _library_matches_recipe(
        recipe, {"section_type": "movie", "is_placeholder_section": True}
    )
    assert ok is False
    assert err


def test_should_migrate_selective_policy():
    assert should_migrate_profile_to_overlay(
        "movie.placeholder.default", {"labels": [], "grayscale": False}
    )
    assert should_migrate_profile_to_overlay(
        "movie.real.coming_soon", {"labels": ["X"], "grayscale": False}
    )
    assert should_migrate_profile_to_overlay(
        "movie.real.default", {"labels": [], "grayscale": True}
    )
    assert not should_migrate_profile_to_overlay(
        "movie.real.coming_soon", {"labels": [], "grayscale": False}
    )
    assert not should_migrate_profile_to_overlay(
        "episode.placeholder.default", {"labels": [], "grayscale": False}
    )


def test_recipe_has_overlay_content_episode():
    empty = OverlayRecipe(
        name="Ep",
        lane="placeholder",
        media_type="episode",
        variant="default",
        layout_json={"labels": [], "grayscale": False},
        legacy_profile_key="episode.placeholder.default",
    )
    assert recipe_has_overlay_content(empty) is False
    with_badge = OverlayRecipe(
        name="Ep",
        lane="placeholder",
        media_type="episode",
        variant="default",
        layout_json={"labels": [{"token": "Badge"}], "grayscale": False},
        legacy_profile_key="episode.placeholder.default",
    )
    assert recipe_has_overlay_content(with_badge) is True


@patch("services.overlay_recipes.get_layout_doc")
@patch("services.overlay_recipes._auto_attach_placeholder_libraries")
@patch("services.overlay_recipes._migrate_legacy_real_library_attachments")
@patch("services.overlay_recipes._flag_is_true")
def test_ensure_migration_sets_flag(mock_flag, mock_legacy, mock_attach, mock_doc):
    from services.overlay_recipes import ensure_overlay_recipes_migrated

    mock_doc.return_value = {"profiles": {"movie.placeholder.default": {"labels": [], "grayscale": False}}}
    mock_attach.return_value = None
    mock_legacy.return_value = None

    def flag_side_effect(_session, key):
        if key == MIGRATED_KEY:
            return False
        return False

    mock_flag.side_effect = flag_side_effect

    session = MagicMock()
    session.query.return_value.count.return_value = 0
    session.query.return_value.order_by.return_value = session.query.return_value
    session.query.return_value.filter.return_value = session.query.return_value
    session.query.return_value.all.return_value = []

    with patch("services.overlay_recipes.get_session", return_value=session):
        with patch("services.overlay_recipes.PROFILE_KEYS", ["movie.placeholder.default"]):
            with patch(
                "services.overlay_recipes.parse_profile_key",
                return_value=("movie", "placeholder", "default"),
            ):
                out = ensure_overlay_recipes_migrated()
    assert out.get("migrated") is True
    assert out.get("created") == 1
    mock_flag.assert_any_call(session, MIGRATED_KEY)