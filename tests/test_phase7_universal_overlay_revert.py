"""Phase 7: universal overlay recipe revert helpers."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services.overlay_recipes import (
    _overlay_recipe_task_trigger,
    _placeholder_api_entity_types,
    _real_revert_entity_types,
    recipe_profile_key,
)
from services.source_of_truth.placeholder_art_revert import _recipe_wants_coming_soon


def _recipe(**kwargs: object) -> SimpleNamespace:
    defaults = {
        "id": 1,
        "lane": "real",
        "media_type": "movie",
        "variant": "default",
        "layout_json": {},
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


class Phase7RevertHelpersTests(unittest.TestCase):
    def test_real_entity_types_movie(self) -> None:
        r = _recipe(lane="real", media_type="movie")
        self.assertEqual(_real_revert_entity_types(r), ("movie",))

    def test_real_entity_types_tv(self) -> None:
        r = _recipe(lane="real", media_type="tv")
        self.assertEqual(_real_revert_entity_types(r), ("series", "season"))

    def test_placeholder_api_entity_types(self) -> None:
        self.assertEqual(
            _placeholder_api_entity_types(_recipe(lane="placeholder", media_type="movie")),
            ("placeholder_movie",),
        )
        self.assertEqual(
            _placeholder_api_entity_types(_recipe(lane="placeholder", media_type="tv")),
            ("placeholder_series",),
        )
        self.assertIsNone(
            _placeholder_api_entity_types(_recipe(lane="placeholder", media_type="episode")),
        )

    def test_recipe_profile_key(self) -> None:
        r = _recipe(lane="placeholder", media_type="movie", variant="coming_soon")
        self.assertEqual(recipe_profile_key(r), "movie.placeholder.coming_soon")

    def test_variant_gate(self) -> None:
        self.assertFalse(_recipe_wants_coming_soon(_recipe(variant="default")))
        self.assertTrue(_recipe_wants_coming_soon(_recipe(variant="coming_soon")))

    def test_task_trigger_fits_scheduled_task_varchar16(self) -> None:
        for kind, rid in (("or_run", 15), ("or_rev", 15), ("or_run", 9_999_999_999)):
            trigger = _overlay_recipe_task_trigger(kind, rid)
            self.assertLessEqual(len(trigger), 16)
            self.assertIn(":", trigger)


class Phase7EnqueueRealArtRevertFilterTests(unittest.TestCase):
    @patch("services.source_of_truth.real_art_reconciler.get_session")
    def test_enqueue_passes_recipe_scoped_filters(self, mock_session: MagicMock) -> None:
        from services.source_of_truth.real_art_reconciler import enqueue_real_art_revert

        session = MagicMock()
        mock_session.return_value = session
        session.query.return_value.filter.return_value.filter.return_value.filter.return_value.all.return_value = []

        out = enqueue_real_art_revert(
            section_id=1,
            server_type="plex",
            recipe_id=9,
            profile_key="movie.real.default",
            entity_types=("movie",),
        )
        self.assertTrue(out.get("ok"))
        self.assertFalse(out.get("enqueued"))


class Phase7RemoveRecipeTests(unittest.TestCase):
    @patch("services.overlay_recipes.ensure_overlay_recipes_migrated")
    @patch("services.overlay_recipes.delete_recipe", return_value=True)
    @patch("services.overlay_recipes.revert_overlay_recipe")
    @patch("services.overlay_recipes._recipe_has_attachments")
    def test_remove_reverts_then_deletes(
        self,
        mock_has_att: MagicMock,
        mock_revert: MagicMock,
        mock_delete: MagicMock,
        _mock_migrate: MagicMock,
    ) -> None:
        from services.overlay_recipes import remove_overlay_recipe

        mock_has_att.return_value = True
        mock_revert.return_value = {"ok": True, "enqueued": True, "task_run_id": 42, "target_count": 3}
        out = remove_overlay_recipe(7, revert_overlays=True)
        self.assertTrue(out.get("ok"))
        self.assertTrue(out.get("deleted"))
        mock_revert.assert_called_once_with(7)
        mock_delete.assert_called_once_with(7)

    @patch("services.overlay_recipes.ensure_overlay_recipes_migrated")
    @patch("services.overlay_recipes.delete_recipe", return_value=True)
    @patch("services.overlay_recipes.revert_overlay_recipe")
    @patch("services.overlay_recipes._recipe_has_attachments", return_value=False)
    def test_remove_without_libraries_skips_revert(
        self,
        _mock_has: MagicMock,
        mock_revert: MagicMock,
        mock_delete: MagicMock,
        _mock_migrate: MagicMock,
    ) -> None:
        from services.overlay_recipes import remove_overlay_recipe

        out = remove_overlay_recipe(8)
        self.assertTrue(out.get("deleted"))
        mock_revert.assert_not_called()
        mock_delete.assert_called_once_with(8)


if __name__ == "__main__":
    unittest.main()