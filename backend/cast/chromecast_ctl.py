"""Stato e comandi per una riproduzione Chromecast gia' avviata (CastV2, Default Media Receiver)."""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

from .provider import CastError

_SENDER = "sender-scena-ctl"


class _Link:
    def __init__(self, ip: str, port: int, transport_id: str) -> None:
        from .. import cast_manager as cm

        self.cm, self.tid = cm, transport_id
        try:
            self.sock = cm._castv2_connect_tls(ip, port, timeout=3.0)
            self.send("receiver-0", cm._CAST_NS_CONN, {"type": "CONNECT", "origin": {}})
            self.send(transport_id, cm._CAST_NS_CONN, {"type": "CONNECT", "origin": {}})
        except Exception as exc:
            raise CastError(f"Chromecast non raggiungibile: {exc}", code="CC_UNREACHABLE")

    def send(self, dest: str, ns: str, payload: Dict[str, Any]) -> None:
        self.sock.sendall(self.cm._castv2_encode_msg(_SENDER, dest, ns, payload))

    def request(self, dest: str, ns: str, payload: Dict[str, Any], want: str) -> Dict[str, Any]:
        rid = int(time.time() * 1000) % 1000000 + 100
        end = time.time() + 3.0
        try:
            self.send(dest, ns, {**payload, "requestId": rid})
            while time.time() < end:
                self.sock.settimeout(max(0.3, end - time.time()))
                pl = self.cm._castv2_read_msg(self.sock).get("payload") or {}
                if pl.get("type") == "PING":
                    self.send("receiver-0", self.cm._CAST_NS_HEARTBEAT, {"type": "PONG"})
                elif pl.get("requestId") == rid and str(pl.get("type", "")).startswith("INVALID"):
                    raise CastError("Il Chromecast ha rifiutato il comando.", code="CC_REJECTED")
                elif pl.get("type") == want and pl.get("requestId") == rid:
                    return pl
        except CastError:
            raise
        except Exception as exc:
            raise CastError(f"Il Chromecast non risponde: {exc}", code="CC_TIMEOUT")
        raise CastError("Il Chromecast non risponde.", code="CC_TIMEOUT")

    def media(self) -> Dict[str, Any]:
        items = self.request(self.tid, self.cm._CAST_NS_MEDIA, {"type": "GET_STATUS"}, "MEDIA_STATUS").get("status")
        return items[0] if items else {}

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def read_status(ip: str, port: int, transport_id: str) -> Dict[str, Any]:
    link = _Link(ip, port, transport_id)
    try:
        status = link.request("receiver-0", link.cm._CAST_NS_RECEIVER, {"type": "GET_STATUS"}, "RECEIVER_STATUS").get("status") or {}
        vol = status.get("volume") or {}
        running = any(a.get("transportId") == transport_id for a in (status.get("applications") or []))
        m = link.media() if running else {}
        return {
            "app_running": running,
            "volume": int(round(float(vol.get("level") or 0) * 100)),
            "muted": bool(vol.get("muted")),
            "player_state": str(m.get("playerState") or ""),
            "idle_reason": str(m.get("idleReason") or ""),
            "position": float(m.get("currentTime") or 0),
            "duration": float((m.get("media") or {}).get("duration") or 0),
        }
    finally:
        link.close()


def send_command(ip: str, port: int, transport_id: str, action: str, value: Optional[float] = None) -> None:
    link = _Link(ip, port, transport_id)
    try:
        if action in ("volume", "mute", "unmute"):
            vol: Dict[str, Any] = (
                {"level": max(0.0, min(1.0, float(value or 0) / 100.0))} if action == "volume" else {"muted": action == "mute"}
            )
            link.request("receiver-0", link.cm._CAST_NS_RECEIVER, {"type": "SET_VOLUME", "volume": vol}, "RECEIVER_STATUS")
            return
        mid = link.media().get("mediaSessionId")
        if mid is None:
            raise CastError("Il Chromecast non sta riproducendo nulla.", code="CC_NO_MEDIA")
        cmd: Dict[str, Any] = {"type": action.upper(), "mediaSessionId": mid}
        if action == "seek":
            cmd["currentTime"] = max(0.0, float(value or 0))
        link.request(transport_id, link.cm._CAST_NS_MEDIA, cmd, "MEDIA_STATUS")
    finally:
        link.close()
