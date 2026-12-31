"""Server-agnostic types for real-library poster API overlays (Plex, Jellyfin, Emby)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


EntityType = Literal["movie", "series", "season", "episode"]
ServerType = Literal["plex", "jellyfin", "emby"]


@dataclass
class NormalizedStreamInfo:
    width: int = 0
    height: int = 0
    video_dynamic_range: str = ""
    audio_codec: str = ""
    audio_profile: str = ""
    audio_channels: float = 0.0
    edition: str = ""

    def as_media_info_dict(self) -> dict[str, Any]:
        return {
            "width": self.width or None,
            "height": self.height or None,
            "videoDynamicRange": self.video_dynamic_range,
            "audioCodec": self.audio_codec,
            "audioProfile": self.audio_profile,
            "audioChannels": self.audio_channels if self.audio_channels else None,
        }


@dataclass
class ServerLibraryItem:
    server_type: ServerType
    section_id: int | str
    item_id: str
    entity_type: EntityType
    title: str
    year: int | None = None
    provider_ids: dict[str, int | str] = field(default_factory=dict)
    thumb_token: str = ""
    poster_locked: bool = False
    poster_fetch_url: str = ""
    certification: str = ""
    genres: list[str] = field(default_factory=list)
    runtime_minutes: int | None = None
    series_status: str = ""
    premiere_date: str = ""
    ratings: dict[str, float] = field(default_factory=dict)
    stream_info: NormalizedStreamInfo | None = None
    season_number: int | None = None
    episode_number: int | None = None

    def tmdb_id(self) -> int | None:
        raw = self.provider_ids.get("tmdb")
        try:
            pid = int(raw)
        except (TypeError, ValueError):
            return None
        return pid if pid > 0 else None

    def tvdb_id(self) -> int | None:
        raw = self.provider_ids.get("tvdb")
        try:
            pid = int(raw)
        except (TypeError, ValueError):
            return None
        return pid if pid > 0 else None


class RealArtServerAdapter(Protocol):
    def fetch_library_item(self, section_id: int, item_id: str, *, entity_type: EntityType) -> ServerLibraryItem | None:
        ...

    def list_season_items(self, series_item_id: str) -> list[ServerLibraryItem]:
        ...

    def list_episode_items(self, series_item_id: str) -> list[ServerLibraryItem]:
        ...

    def upload_poster_jpeg(self, item_id: str, jpeg_bytes: bytes) -> bool:
        ...

    def upload_episode_thumb_jpeg(self, item_id: str, jpeg_bytes: bytes) -> bool:
        ...

    def unlock_poster(self, item_id: str) -> bool:
        ...

    def fetch_thumb_token(self, item_id: str) -> str | None:
        ...