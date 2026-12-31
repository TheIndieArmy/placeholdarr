"""Jellyfin/Emby real overlay adapter helpers."""

import base64

from services.media_servers.jf_emby_real_art_common import (
    build_provider_index,
    poster_locked_from_item,
    provider_keys_from_item,
    thumb_token_from_item,
    unique_items_by_id,
)


def test_provider_keys_from_jellyfin_item():
    item = {
        "Id": "abc",
        "ProviderIds": {"Tmdb": "550", "Tvdb": "81189", "Imdb": "tt0137523"},
    }
    keys = provider_keys_from_item(item)
    assert "tmdb:550" in keys
    assert "tvdb:81189" in keys
    assert "imdb:tt0137523" in keys


def test_thumb_token_and_locked_fields():
    item = {
        "ImageTags": {"Primary": "deadbeef"},
        "LockedFields": ["Image", "Name"],
    }
    assert thumb_token_from_item(item) == "deadbeef"
    assert poster_locked_from_item(item) is True


def test_emby_upload_sends_base64_body(monkeypatch):
    import services.media_servers.emby_real_art as emby_mod

    captured: dict = {}

    def fake_post(url, data=None, headers=None, timeout=None):
        captured["url"] = url
        captured["data"] = data
        captured["headers"] = headers

        class _Resp:
            status_code = 204

        return _Resp()

    monkeypatch.setattr(emby_mod, "_enabled", lambda: True)
    monkeypatch.setattr(emby_mod.settings, "EMBY_TOKEN", "tok", raising=False)
    monkeypatch.setattr(emby_mod.requests, "post", fake_post)
    payload = b"\xff\xd8jpeg"
    assert emby_mod.upload_emby_poster_jpeg("99", payload)
    assert captured["data"] == base64.b64encode(payload)


def test_build_provider_index_dedupes_by_item_id():
    items = [
        {"Id": "1", "Name": "A", "ProviderIds": {"Tmdb": "1"}, "ImageTags": {"Primary": "a"}},
        {"Id": "1", "Name": "A", "ProviderIds": {"Imdb": "tt1"}, "ImageTags": {"Primary": "a"}},
    ]
    index = build_provider_index(items)
    unique = unique_items_by_id(index)
    assert len(unique) == 1
    assert unique["1"]["guid_keys"] == ["tmdb:1", "imdb:tt1"]