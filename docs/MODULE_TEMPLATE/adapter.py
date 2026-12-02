"""Template minimo di adapter backend per un modulo SCENA."""

from __future__ import annotations

from typing import Any, Dict, List


class DemoSourceAdapter:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def health(self) -> Dict[str, Any]:
        return {"ok": True, "engine": f"DemoSource v{self.ctx.version}"}

    def home(self, **kwargs: Any) -> Dict[str, Any]:
        return {
            "ok": True,
            "items": [
                {
                    "id": "demo-1",
                    "title": "Video di prova HLS",
                    "subtitle": "Demo Source",
                    "cover_url": "",
                }
            ],
        }

    def search(self, query: str, **kwargs: Any) -> Dict[str, Any]:
        items = [it for it in self.home()["items"] if query.lower() in it["title"].lower()]
        return {"ok": True, "query": query, "items": items}

    def details(self, media_id: str, **kwargs: Any) -> Dict[str, Any]:
        return {"ok": True, "id": media_id, "title": f"Dettaglio {media_id}", "description": ""}

    def resolve(self, media_id: str, extra: Dict[str, Any] | None = None) -> Dict[str, Any]:
        return {
            "ok": True,
            "source": self.ctx.module_id,
            "media_id": media_id,
            "stream_type": "hls",
            "playback_url": "",
            "is_live": False,
        }


def create_adapter(ctx: Any) -> DemoSourceAdapter:
    return DemoSourceAdapter(ctx)
