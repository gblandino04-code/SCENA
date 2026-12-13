"""Registro dei provider di trasmissione + preferenze del menu rapido."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..config import load_local_config, save_local_config
from .adapters import ChromecastProvider, FirestickProvider
from .dlna import DlnaProvider
from .provider import CastProvider

PROVIDER_ORDER = ("chromecast", "firestick", "dlna")


class ProviderRegistry:
    def __init__(self, engine: Any) -> None:
        self.chromecast = ChromecastProvider(engine)
        self.firestick = FirestickProvider(engine)
        self.dlna = DlnaProvider()
        self._by_id: Dict[str, CastProvider] = {p.id: p for p in (self.chromecast, self.firestick, self.dlna)}

    def get(self, provider_id: str) -> Optional[CastProvider]:
        return self._by_id.get(str(provider_id or "").strip().lower())

    def all(self) -> List[CastProvider]:
        return [self._by_id[i] for i in PROVIDER_ORDER]

    def quick_ids(self, cfg: Optional[Dict[str, Any]] = None) -> List[str]:
        cfg = cfg if cfg is not None else load_local_config()
        raw = cfg.get("cast_quick_providers")
        wanted = [str(x).lower() for x in raw] if isinstance(raw, list) else list(PROVIDER_ORDER)
        return [pid for pid in PROVIDER_ORDER if pid in wanted and self._by_id[pid].is_enabled()]

    def selected_id(self, cfg: Optional[Dict[str, Any]] = None) -> str:
        cfg = cfg if cfg is not None else load_local_config()
        quick = self.quick_ids(cfg)
        if not quick:
            return ""
        default = str(cfg.get("cast_default_provider") or "last").lower()
        if default != "last" and default in quick:
            return default
        last = str(cfg.get("cast_last_provider") or "").lower()
        return last if last in quick else quick[0]

    def describe_all(self) -> Dict[str, Any]:
        cfg = load_local_config()
        return {
            "ok": True,
            "providers": [p.describe() for p in self.all()],
            "quick": self.quick_ids(cfg),
            "selected": self.selected_id(cfg),
            "default": str(cfg.get("cast_default_provider") or "last"),
            "last": str(cfg.get("cast_last_provider") or ""),
            "manual_dlna": self.dlna._saved_manual(),
        }

    def remember_last(self, provider_id: str) -> None:
        pid = str(provider_id or "").lower()
        if pid not in self._by_id:
            return
        try:
            cfg = load_local_config()
            if cfg.get("cast_last_provider") != pid:
                cfg["cast_last_provider"] = pid
                save_local_config(cfg)
        except Exception:
            pass

    def shutdown(self) -> None:
        try:
            self.dlna.shutdown()
        except Exception:
            pass
