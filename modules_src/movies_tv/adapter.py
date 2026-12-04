"""Entry point del modulo SCENA Film & Serie TV (StreamingCommunity)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from streaming_community import (  # type: ignore
    DomainUnreachableError,
    StreamNotFoundError,
    StreamingCommunityClient,
)


class MoviesTvModuleAdapter(StreamingCommunityClient):
    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.DomainUnreachableError = DomainUnreachableError
        self.StreamNotFoundError = StreamNotFoundError

    def health(self) -> dict:
        return {"ok": True, "engine": f"StreamingCommunity ({self.domain})"}

    def home(self) -> dict:
        return self.get_home()

    def details(self, media_id: str, slug: str = "", season: int | None = None) -> dict:
        return self.get_title_detail(int(media_id), slug, season_number=season)

    def resolve(self, media_id: str, extra: dict | None = None) -> dict:
        ex = extra or {}
        ep_id = int(ex["episodeId"]) if ex.get("episodeId") else None
        return self.extract_stream(int(media_id.split(":")[0]), episode_id=ep_id)



    def get_archive(self, *args: Any, **kwargs: Any) -> Any:
        parent_fn = getattr(super(), "get_archive", None)
        if callable(parent_fn):
            return parent_fn(*args, **kwargs)
        return {"items": [], "has_more": False}


def create_adapter(ctx: Any) -> MoviesTvModuleAdapter:
    return MoviesTvModuleAdapter(ctx)