"""Entry point del modulo SCENA Twitch (esporta adapter + chat manager con fix libvlc headless)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from twitch_adapter import TwitchAdapter, TwitchAdapterError, TwitchOfflineError  # type: ignore
from twitch_chat import TwitchChatManager  # type: ignore


class TwitchModuleBundle:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.adapter = TwitchAdapter()
        self.chat = TwitchChatManager()
        try:
            self.adapter.ensure_mpv_background()
        except Exception:
            pass
        self.TwitchAdapterError = TwitchAdapterError
        self.TwitchOfflineError = TwitchOfflineError

    def health(self) -> dict:
        return self.adapter.health()

    def home(self, **kwargs: Any) -> dict:
        return self.adapter.get_home(**kwargs)

    def search(self, query: str, **kwargs: Any) -> dict:
        return self.adapter.search(query)

    def resolve(self, media_id: str, extra: dict | None = None) -> dict:
        ex = extra or {}
        if ex.get("vodId"):
            return self.adapter.extract_vod_stream(str(ex["vodId"]), channel=media_id)
        return self.adapter.extract_live_stream(media_id)

    def shutdown(self) -> None:
        self.chat.shutdown()
        self.adapter.shutdown()


def create_adapter(ctx: Any) -> TwitchModuleBundle:
    return TwitchModuleBundle(ctx)
