"""Stato e comandi per Firestick / Android TV: Kodi (JSON-RPC) oppure ADB (media session + tasti)."""

from __future__ import annotations

import re
import shlex
from typing import Any, Dict, Optional

import requests

from .provider import CastError, NotSupported

# Player che accettano la posizione di partenza nell'intent: e' l'unico seek assoluto possibile via ADB.
_SEEK_EXTRA = {"org.videolan.vlc": "--el position", "com.mxtech.videoplayer.ad": "--ei position", "com.mxtech.videoplayer.pro": "--ei position"}
_KEYS = {"play": 126, "pause": 127, "mute": 164, "unmute": 164}


def capabilities(sess: Dict[str, Any]) -> Dict[str, bool]:
    kodi = sess.get("mode") == "kodi"
    return {
        "supportsPlay": True, "supportsPause": True, "supportsStop": True, "supportsState": True,
        "supportsSeek": kodi or sess.get("package") in _SEEK_EXTRA,
        "supportsVolume": kodi, "supportsMute": True,
    }


def _rpc(sess: Dict[str, Any], method: str, params: Optional[Dict[str, Any]] = None) -> Any:
    try:
        r = requests.post(
            f"http://{sess['ip']}:{sess.get('port') or 8080}/jsonrpc",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            timeout=3.0,
        )
        r.raise_for_status()
        return r.json().get("result")
    except Exception as exc:
        raise CastError(f"Kodi non risponde: {exc}", code="FS_UNREACHABLE")


def _adb(sess: Dict[str, Any], key_path: str, command: str) -> str:
    from .. import firestick_cast as fs

    try:
        with fs.AdbWifiClient(sess["ip"], int(sess.get("port") or 5555), key_path=key_path) as adb:
            adb.connect(timeout=3.0, auth_prompt_timeout=3.0)
            return adb.shell(command, timeout=5.0)
    except Exception as exc:
        raise CastError(f"Firestick non raggiungibile: {exc}", code="FS_UNREACHABLE")


def _hms(t: Dict[str, Any]) -> float:
    return t.get("hours", 0) * 3600 + t.get("minutes", 0) * 60 + t.get("seconds", 0)


def parse_media_session(dump: str, package: str) -> Dict[str, Any]:
    """Estrae stato e posizione da `cat /proc/uptime; dumpsys media_session` per il package del player."""
    if not package or f"package={package}" not in dump:
        return {}
    block = dump.split(f"package={package}", 1)[1].split("package=", 1)[0]
    m = re.search(r"PlaybackState \{state=(?:[A-Z_]+\()?(\d+)\)?, position=(\d+).*?updated=(\d+)", block)
    if not m:
        return {}
    code, pos, updated = int(m.group(1)), int(m.group(2)) / 1000.0, int(m.group(3)) / 1000.0
    status = {3: "playing", 2: "paused", 6: "loading", 8: "loading"}.get(code, "")
    up = re.match(r"\s*([\d.]+)", dump)
    if status == "playing" and up and updated:
        pos += max(0.0, float(up.group(1)) - updated)
    return {"status": status, "position_sec": pos} if status else {}


def read_state(sess: Dict[str, Any], key_path: str) -> Dict[str, Any]:
    if sess.get("mode") == "kodi":
        players = _rpc(sess, "Player.GetActivePlayers") or []
        if not players:
            return {"status": "idle" if sess.get("ever_played") else "loading"}
        p = _rpc(sess, "Player.GetProperties", {"playerid": players[0]["playerid"], "properties": ["speed", "time", "totaltime"]})
        app = _rpc(sess, "Application.GetProperties", {"properties": ["volume", "muted"]}) or {}
        sess["ever_played"] = True
        return {
            "status": "paused" if p.get("speed") == 0 else "playing",
            "position_sec": _hms(p.get("time") or {}),
            "duration_sec": _hms(p.get("totaltime") or {}),
            "volume": app.get("volume"),
        }
    dump = _adb(sess, key_path, "cat /proc/uptime; dumpsys media_session")
    # Senza media session (es. browser Silk) lo stato e' solo quello dell'ultimo comando inviato.
    return parse_media_session(dump, str(sess.get("package") or "")) or {"status": sess.get("assumed") or "playing"}


def send_command(sess: Dict[str, Any], key_path: str, action: str, value: Optional[float] = None) -> None:
    if sess.get("mode") == "kodi":
        if action in ("volume", "mute", "unmute"):
            if action == "volume":
                _rpc(sess, "Application.SetVolume", {"volume": int(value or 0)})
            else:
                _rpc(sess, "Application.SetMute", {"mute": action == "mute"})
            return
        players = _rpc(sess, "Player.GetActivePlayers") or []
        if not players:
            raise CastError("Kodi non sta riproducendo nulla.", code="FS_NO_MEDIA")
        pid = players[0]["playerid"]
        if action == "seek":
            s = int(value or 0)
            t = {"hours": s // 3600, "minutes": s % 3600 // 60, "seconds": s % 60, "milliseconds": 0}
            _rpc(sess, "Player.Seek", {"playerid": pid, "value": {"time": t}})
        else:
            _rpc(sess, "Player.PlayPause", {"playerid": pid, "play": action == "play"})
        return
    if action == "seek":
        pkg = str(sess.get("package") or "")
        if pkg not in _SEEK_EXTRA:
            raise NotSupported("Questo player non permette di saltare nel tempo da SCENA.")
        _adb(sess, key_path, f"am start -a android.intent.action.VIEW -d {shlex.quote(sess['stream_url'])} "
                             f"-p {pkg} {_SEEK_EXTRA[pkg]} {int(float(value or 0) * 1000)}")
    elif action in _KEYS:
        _adb(sess, key_path, f"input keyevent {_KEYS[action]}")
    else:
        raise NotSupported()
    if action in ("play", "pause", "seek"):
        sess["assumed"] = "paused" if action == "pause" else "playing"
