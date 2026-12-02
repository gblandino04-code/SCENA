"""Entry point del modulo SCENA Sport (VAZN + logos_clean.zip thread-safe)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from sport_adapter import SportAdapter, SportAdapterError, SportOfflineError  # type: ignore


class SportModuleAdapter(SportAdapter):
    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.SportAdapterError = SportAdapterError
        self.SportOfflineError = SportOfflineError

    def home(self, **kwargs: Any) -> dict:
        return self.get_matches(**kwargs)

    def search(self, query: str) -> dict:
        return self.get_matches(query=query)

    def details(self, media_id: str, sport_type: int = 1) -> dict:
        return self.get_match_details(int(media_id), sport_type=sport_type)

    def resolve(self, media_id: str, extra: dict | None = None) -> dict:
        ex = extra or {}
        st = int(ex.get("sportType") or 1)
        idx = int(ex.get("sportStreamIndex") or 0)
        return self.extract_stream(int(media_id), sport_type=st, stream_index=idx)


def create_adapter(ctx: Any) -> SportModuleAdapter:
    return SportModuleAdapter(ctx)
