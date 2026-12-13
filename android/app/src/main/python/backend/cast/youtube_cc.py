"""YouTube su Chromecast tramite l'app ufficiale (protocollo Lounge, non documentato da Google)."""

from __future__ import annotations

import re
import time
from typing import Any, Dict

import requests

_APP_ID = "233637DE"
_NS_MDX = "urn:x-cast:com.google.youtube.mdx"
_BIND = "https://www.youtube.com/api/lounge/bc/bind"
_SENDER = "sender-scena-yt"


def video_id(media: Dict[str, Any]) -> str:
    if str(media.get("source") or "") != "youtube":
        return ""
    mid = str(media.get("media_id") or "")
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", mid):
        return mid
    m = re.search(r"(?:embed/|[?&]v=)([A-Za-z0-9_-]{11})", str(media.get("embed_url") or ""))
    return m.group(1) if m else ""


def _play(screen_id: str, vid: str) -> None:
    head = {"Origin": "https://www.youtube.com/"}
    r = requests.post("https://www.youtube.com/api/lounge/pairing/get_lounge_token_batch",
                      data={"screen_ids": screen_id}, headers=head, timeout=10)
    r.raise_for_status()
    head["X-YouTube-LoungeId-Token"] = r.json()["screens"][0]["loungeToken"]
    r = requests.post(_BIND, params={"RID": 0, "VER": 8, "CVER": 1}, headers=head, timeout=10, data={
        "device": "REMOTE_CONTROL", "id": "a" * 26, "name": "SCENA", "mdx-version": 3,
        "pairing_type": "cast", "app": "android-phone-13.14.55"})
    r.raise_for_status()
    sid = re.search(r'\["c","([^"]+)"', r.text)
    gsid = re.search(r'\["S","([^"]+)"', r.text)
    if not sid or not gsid:
        raise RuntimeError("YouTube non ha aperto la sessione di controllo.")
    requests.post(_BIND, headers=head, timeout=10,
                  params={"SID": sid.group(1), "gsessionid": gsid.group(1), "RID": 1, "VER": 8, "CVER": 1},
                  data={"count": 1, "req0__sc": "setPlaylist", "req0_videoId": vid, "req0_currentTime": 0,
                        "req0_currentIndex": -1, "req0_listId": "", "req0_audioOnly": "false"}).raise_for_status()


def launch(ip: str, port: int, vid: str) -> Dict[str, str]:
    from .. import cast_manager as cm

    sock = cm._castv2_connect_tls(ip, port, timeout=6.0)

    def send(dest: str, ns: str, payload: Dict[str, Any]) -> None:
        sock.sendall(cm._castv2_encode_msg(_SENDER, dest, ns, payload))

    try:
        send("receiver-0", cm._CAST_NS_CONN, {"type": "CONNECT", "origin": {}})
        send("receiver-0", cm._CAST_NS_RECEIVER, {"type": "LAUNCH", "appId": _APP_ID, "requestId": 1})
        transport = session = ""
        end = time.time() + 20.0
        while time.time() < end:
            sock.settimeout(max(0.5, end - time.time()))
            pl = cm._castv2_read_msg(sock).get("payload") or {}
            if pl.get("type") == "PING":
                send("receiver-0", cm._CAST_NS_HEARTBEAT, {"type": "PONG"})
            elif pl.get("type") == "LAUNCH_ERROR":
                raise RuntimeError("Il Chromecast non ha aperto l'app YouTube.")
            elif pl.get("type") == "RECEIVER_STATUS" and not transport:
                for app in (pl.get("status") or {}).get("applications") or []:
                    if app.get("appId") == _APP_ID and app.get("transportId"):
                        transport, session = app["transportId"], app.get("sessionId") or app["transportId"]
                        send(transport, cm._CAST_NS_CONN, {"type": "CONNECT", "origin": {}})
                        send(transport, _NS_MDX, {"type": "getMdxSessionStatus"})
            elif pl.get("type") == "mdxSessionStatus":
                screen = (pl.get("data") or {}).get("screenId")
                if screen:
                    _play(screen, vid)
                    return {"transport_id": transport, "session_id": session}
        raise RuntimeError("L'app YouTube sul Chromecast non risponde.")
    finally:
        sock.close()
