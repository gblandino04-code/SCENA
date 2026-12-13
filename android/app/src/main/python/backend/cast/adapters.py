"""Adapter sottili Chromecast / Firestick sopra il motore esistente (`CastManager`).

NON cambiano la logica di trasmissione: delegano a `CastManager.start_cast / stop_cast / _discover_legacy`.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from . import chromecast_ctl, firestick_ctl
from .provider import Capabilities, CastError, CastProvider, NotSupported, make_state

_ACTIONS = ("play", "pause", "seek", "volume", "mute", "unmute")
_FULL = Capabilities(supportsPlay=True, supportsPause=True, supportsSeek=True, supportsVolume=True,
                     supportsMute=True, supportsStop=True, supportsState=True)


class _LegacyProvider(CastProvider):
    capabilities = _FULL

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        self._cache: tuple = (None, 0.0, None)  # (sessione, istante, stato)
        self._fails = 0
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

    def control(self, action: str, value: Optional[float] = None) -> Dict[str, Any]:
        sess = self._session()
        if not sess or (self.id == "chromecast" and not sess.get("transport_id")):
            return {"ok": True, "handled": False, "action": action}
        if action not in _ACTIONS:
            raise NotSupported(f"Azione sconosciuta: {action}")
        self._send(sess, action, value)
        self._cache = (None, 0.0, None)
        return {"ok": True, "handled": True, "action": action}

    def get_state(self) -> Dict[str, Any]:
        sess = self._session()
        if not sess:
            return make_state("idle")
        if self._cache[0] is sess and time.time() - self._cache[1] < 1.5:
            return self._cache[2]
        try:
            state = self._read(sess)
            self._fails = 0
        except CastError as exc:
            self._fails += 1
            state = make_state("error", str(exc)) if self._fails >= 3 else make_state("loading")
        self._cache = (sess, time.time(), state)
        return state

    def current_device(self) -> Optional[Dict[str, Any]]:
        return self._dev


class ChromecastProvider(_LegacyProvider):
    id = "chromecast"
    name = "Chromecast"
    subtitle = "Chromecast e Google TV"
    START_GRACE_SEC = 15.0

    def _match(self, device: Dict[str, Any]) -> bool:
        return str(device.get("kind") or "") == "chromecast"

    def _send(self, sess: Dict[str, Any], action: str, value: Optional[float]) -> None:
        chromecast_ctl.send_command(str(sess["ip"]), int(sess["port"]), str(sess["transport_id"]), action, value)

    def _read(self, sess: Dict[str, Any]) -> Dict[str, Any]:
        st = chromecast_ctl.read_status(str(sess["ip"]), int(sess["port"]), str(sess["transport_id"]))
        extra = {"position_sec": st["position"], "duration_sec": st["duration"], "volume": st["volume"], "muted": st["muted"]}
        ps, reason = st["player_state"], st["idle_reason"]
        if ps in ("PLAYING", "PAUSED"):
            sess["ever_played"] = True
            return make_state(ps.lower(), "", **extra)
        if not st["app_running"]:
            return make_state("idle", "Il Chromecast ha chiuso la riproduzione.")
        if ps == "IDLE" and reason in ("FINISHED", "CANCELLED", "INTERRUPTED"):
            return make_state("idle", "Riproduzione terminata sul Chromecast.")
        waiting = time.time() - float(sess.get("started_at") or 0) < self.START_GRACE_SEC
        if sess.get("mode") == "youtube" and reason != "ERROR":
            # l'app YouTube non sempre pubblica lo stato media: finche' e' aperta si considera attiva
            return make_state("loading" if waiting or ps == "BUFFERING" else "playing", "")
        if reason != "ERROR" and (waiting or (ps == "BUFFERING" and sess.get("ever_played"))):
            return make_state("loading", "", **extra)
        from ..cast_manager import cast_log

        cast_log(f"Chromecast stato={ps} motivo={reason}")
        return make_state("error", self._engine.explain_failure(str(sess.get("ip") or "")), **extra)


class FirestickProvider(_LegacyProvider):
    id = "firestick"
    name = "Firestick"
    subtitle = "Fire TV, Android TV e Kodi"

    def _send(self, sess: Dict[str, Any], action: str, value: Optional[float]) -> None:
        firestick_ctl.send_command(sess, self._engine._adb_key_path, action, value)

    def _read(self, sess: Dict[str, Any]) -> Dict[str, Any]:
        st = dict(firestick_ctl.read_state(sess, self._engine._adb_key_path))
        return make_state(st.pop("status"), "", **st)

    def _match(self, device: Dict[str, Any]) -> bool:
        return str(device.get("kind") or "") not in ("chromecast", "dlna")
