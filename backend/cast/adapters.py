"""Adapter sottili Chromecast / Firestick sopra il motore esistente (`CastManager`).

NON cambiano la logica di trasmissione: delegano a `CastManager.start_cast / stop_cast / _discover_legacy`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .provider import Capabilities, CastProvider, make_state


class _LegacyProvider(CastProvider):
    # Chromecast e Firestick non hanno controlli remoti: solo avvio e stop (come prima).
    capabilities = Capabilities(supportsStop=True)

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        self._dev: Optional[Dict[str, Any]] = None

    def _match(self, device: Dict[str, Any]) -> bool:  # pragma: no cover - sovrascritto
        return False

    def discover_devices(self, timeout: float = 2.5) -> List[Dict[str, Any]]:
        res = self._engine._discover_legacy(timeout)
        return [d for d in (res.get("devices") or []) if self._match(d)]

    def connect(self, device: Dict[str, Any]) -> None:
        self._dev = dict(device or {})

    def load(self, media: Dict[str, Any]) -> Dict[str, Any]:
        return self._engine.start_cast(self._dev or {}, media)

    def _session(self) -> Optional[Dict[str, Any]]:
        sess = getattr(self._engine, "_active_session", None)
        if isinstance(sess, dict) and str(sess.get("kind") or "") == self.id:
            return sess
        return None

    def stop(self) -> None:
        if self._session() is not None:
            self._engine.stop_cast()

    def get_state(self) -> Dict[str, Any]:
        sess = self._session()
        if sess and sess.get("active"):
            return make_state("playing", "", device_name=str(sess.get("device_name") or ""))
        return make_state("idle")

    def current_device(self) -> Optional[Dict[str, Any]]:
        return self._dev


class ChromecastProvider(_LegacyProvider):
    id = "chromecast"
    name = "Chromecast"
    subtitle = "Chromecast e Google TV"

    def _match(self, device: Dict[str, Any]) -> bool:
        return str(device.get("kind") or "") == "chromecast"


class FirestickProvider(_LegacyProvider):
    id = "firestick"
    name = "Firestick"
    subtitle = "Fire TV, Android TV e Kodi"

    def _match(self, device: Dict[str, Any]) -> bool:
        return str(device.get("kind") or "") not in ("chromecast", "dlna")
