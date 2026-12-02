"""Entry point del modulo SCENA Anime (AnimeUnion)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from anime_union import AnimeUnionClient  # type: ignore


class AnimeModuleAdapter(AnimeUnionClient):
    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx

    def health(self) -> dict:
        return {"ok": True, "engine": f"AnimeUnion v{self.ctx.version}"}

    def home(self, page: int = 1) -> dict:
        return self.get_home(page=page)

    def details(self, media_id: str) -> dict:
        return self.get_detail(media_id)

    def resolve(self, media_id: str, extra: dict | None = None) -> dict:
        ex = extra or {}
        slug = str(ex.get("slug") or media_id.split(":")[0])
        ep = int(ex.get("episodeNumber") or (media_id.split(":")[1] if ":" in media_id else 1))
        lang = str(ex.get("lang") or "SUB_ITA")
        return self.extract_stream(slug, ep, lang)


def create_adapter(ctx: Any) -> AnimeModuleAdapter:
    return AnimeModuleAdapter(ctx)
