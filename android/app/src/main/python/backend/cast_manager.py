"""Motore Trasmetti (Cast) globale per SCENA.

Supporta trasmissione LAN di QUALSIASI contenuto in riproduzione:
- YouTube (MP4, HLS, Split video+audio, Embed)
- Twitch (Live e VOD HLS)
- Sport (VAZN HLS / MP4)
- Anime (AnimeUnion HLS / MP4)
- Film & Serie TV (StreamingCommunity HLS)

Protocolli supportati:
1. Google Chromecast / Google TV / Android TV Cast built-in (mDNS _googlecast._tcp + CastV2 TLS :8009)
2. Smart TV DLNA / UPnP AVTransport (Samsung, LG, Sony, Philips, Hisense, AirScreen, ecc.)
3. Amazon Fire TV Stick / Android TV via ADB Wi-Fi (VLC, Kodi, MX, Nova, Amazon Silk)
4. Kodi JSON-RPC (:8080)
5. URL LAN diretto (/cast/<sid>/player) apribile da qualsiasi browser Smart TV, tablet o VLC in rete locale.

Un server HTTP relay LAN dedicato (0.0.0.0:porta casuale) espone SOLO lo stream in trasmissione
senza mai esporre le API SCENA né il token segreto locale.
"""

from __future__ import annotations

import html
import json
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from .config import DATA_DIR, ensure_vendor_paths, load_local_config, save_local_config


def _rewrite_m3u8_lan(
    m3u8_text: str,
    source_url: str,
    mk_proxy_fn: Callable[[str, bool], str],
) -> str:
    """Riscrive tutte le URI (playlist, segmenti, chiavi AES, init map) di un M3U8 verso il relay LAN."""
    def _wrap(raw_uri: str, force_playlist: bool = False) -> str:
        abs_u = urllib.parse.urljoin(source_url, raw_uri.strip())
        low = abs_u.split("?", 1)[0].lower()
        is_pl = force_playlist or low.endswith(".m3u8") or low.endswith(".m3u")
        return mk_proxy_fn(abs_u, is_pl)

    out_lines: List[str] = []
    variant_next = False
    for line in (m3u8_text or "").splitlines():
        st = line.strip()
        if not st:
            out_lines.append(line)
            continue
        if st.startswith("#"):
            variant_next = variant_next or st.startswith("#EXT-X-STREAM-INF")
            is_media_pl = st.startswith(("#EXT-X-MEDIA:", "#EXT-X-I-FRAME-STREAM-INF:"))
            rewritten = re.sub(
                r'URI="([^"]+)"',
                lambda m: f'URI="{_wrap(m.group(1), force_playlist=is_media_pl)}"',
                line,
            )
            out_lines.append(rewritten)
        else:
            out_lines.append(_wrap(st, force_playlist=variant_next or "/playlist/" in st.split("?", 1)[0]))
            variant_next = False
    return "\n".join(out_lines) + "\n"

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------------
# Diagnostica Trasmetti (solo log: nessuna modifica al comportamento)
# ---------------------------------------------------------------------
_CAST_LOG: List[str] = []
_CAST_LOG_LOCK = threading.Lock()
_CAST_LOG_MAX = 400
_RX_SECRET_QS = re.compile(r"(?i)([?&](?:token|access_token|key|sig|signature|auth|session|sid_token|hdnts|hdntl|policy|expires)=)[^&\s\"']+")
_RX_BEARER = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+")


def _cast_mask(text: Any) -> str:
    s = str(text or "")
    s = _RX_SECRET_QS.sub(r"\1<MASK>", s)
    s = _RX_BEARER.sub(r"\1<MASK>", s)
    s = re.sub(r"(?i)(cookie|authorization|x-scena-token)\s*[:=]\s*[^\r\n]+", r"\1: <MASK>", s)
    return s


def cast_log(msg: str) -> None:
    try:
        line = f"[{time.strftime('%H:%M:%S')}] {_cast_mask(msg)}"
        with _CAST_LOG_LOCK:
            _CAST_LOG.append(line[:1500])
            if len(_CAST_LOG) > _CAST_LOG_MAX:
                del _CAST_LOG[: len(_CAST_LOG) - _CAST_LOG_MAX]
            path = DATA_DIR / "cast_log.txt"
            fresh = not path.exists() or path.stat().st_size > 500_000
            with open(path, "w" if fresh else "a", encoding="utf-8") as fh:
                fh.write(line[:1500] + "\n")
    except Exception:
        pass


def get_cast_log() -> List[str]:
    with _CAST_LOG_LOCK:
        return list(_CAST_LOG)


def clear_cast_log() -> None:
    with _CAST_LOG_LOCK:
        _CAST_LOG.clear()


def _list_local_ipv4() -> List[Dict[str, str]]:
    """Elenco best-effort delle interfacce IPv4 locali (nome, IP) solo per diagnostica."""
    out: List[Dict[str, str]] = []
    try:
        import fcntl  # type: ignore

        for _idx, name in socket.if_nameindex():
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                packed = struct.pack("256s", name.encode("utf-8")[:15])
                res = fcntl.ioctl(s.fileno(), 0x8915, packed)  # SIOCGIFADDR
                out.append({"iface": name, "ip": socket.inet_ntoa(res[20:24])})
            except Exception:
                out.append({"iface": name, "ip": ""})
            finally:
                s.close()
        return out
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            out.append({"iface": "host", "ip": info[4][0]})
    except Exception:
        pass
    return out


class _DaemonLanServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _detect_lan_ip(target_ip: str = "") -> str:
    """Rileva l'IP LAN privato del PC raggiungibile dalla rete domestica."""
    probes = [target_ip] if target_ip else []
    probes.extend(["192.168.1.1", "192.168.0.1", "10.0.0.1", "8.8.8.8"])
    for host in probes:
        if not host:
            continue
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((host, 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            continue
        finally:
            try:
                s.close()
            except Exception:
                pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def _build_scena_cast_player_html(
    stream_url: str,
    title: str,
    source_label: str,
    stream_type: str = "hls",
    is_live: bool = False,
    audio_url: str = "",
    embed_url: str = "",
) -> str:
    safe_title = html.escape(str(title or "SCENA TV"))
    safe_source = html.escape(str(source_label or "SCENA"))
    js_url = json.dumps(str(stream_url or ""))
    js_audio = json.dumps(str(audio_url or ""))
    js_embed = json.dumps(str(embed_url or ""))
    js_type = json.dumps(str(stream_type or "hls").lower())
    badge_text = "LIVE" if is_live else safe_source.upper()

    return f"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_title} — SCENA Cast</title>
<style>
  html, body {{
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: #000; color: #f5f5f5; font-family: system-ui, -apple-system, sans-serif;
    overflow: hidden;
  }}
  #wrap {{ position: relative; width: 100vw; height: 100vh; background: #000; }}
  video, iframe {{ width: 100%; height: 100%; border: 0; object-fit: contain; background: #000; }}
  #hud {{
    position: absolute; top: 18px; left: 22px; right: 22px;
    display: flex; justify-content: space-between; align-items: center; gap: 12px;
    padding: 10px 16px; border-radius: 8px;
    background: rgba(18, 18, 22, 0.82); border: 1px solid rgba(255,255,255,0.14);
    transition: opacity 0.35s ease; pointer-events: none; z-index: 5;
  }}
  #hud.hidden {{ opacity: 0; }}
  #badge {{
    padding: 3px 8px; border-radius: 4px;
    background: {'#d32f2f' if is_live else '#673ab7'};
    color: #fff; font-weight: 700; font-size: 12px; letter-spacing: 0.04em;
  }}
  #playbtn {{
    position: absolute; inset: 0; margin: auto; width: 240px; height: 64px;
    border-radius: 10px; border: 2px solid #9575cd; background: rgba(20,20,26,0.92);
    color: #fff; font-size: 18px; font-weight: 700; cursor: pointer; display: none; z-index: 6;
  }}
</style>
<script src="https://cdn.jsdelivr.net/npm/hls.js@1.5.17/dist/hls.min.js"></script>
</head>
<body>
<div id="wrap">
  <video id="v" autoplay playsinline controls></video>
  <audio id="a" style="display:none"></audio>
  <iframe id="emb" style="display:none" allow="autoplay; fullscreen; encrypted-media" allowfullscreen></iframe>
  <div id="hud">
    <span><strong>SCENA</strong> &bull; {safe_title}</span>
    <span id="badge">{badge_text}</span>
  </div>
  <button id="playbtn" onclick="startPlay()">&#9654; Avvia Riproduzione</button>
</div>
<script>
const STREAM_URL = {js_url};
const AUDIO_URL = {js_audio};
const EMBED_URL = {js_embed};
const STREAM_TYPE = {js_type};
const video = document.getElementById('v');
const audio = document.getElementById('a');
const emb = document.getElementById('emb');
const hud = document.getElementById('hud');
const btn = document.getElementById('playbtn');
let hideTimer = null;

function flashHud() {{
  hud.classList.remove('hidden');
  clearTimeout(hideTimer);
  hideTimer = setTimeout(() => hud.classList.add('hidden'), 4500);
}}

function tryAutoPlay() {{
  const p = video.play();
  if (STREAM_TYPE === 'split' && AUDIO_URL) {{
    video.muted = true;
    audio.currentTime = video.currentTime || 0;
    audio.play().catch(() => {{}});
  }}
  if (p && typeof p.catch === 'function') {{
    p.then(() => {{ btn.style.display = 'none'; flashHud(); }})
     .catch(() => {{ btn.style.display = 'block'; }});
  }}
}}

function startPlay() {{
  btn.style.display = 'none';
  if (STREAM_TYPE === 'embed' && EMBED_URL) {{
    video.style.display = 'none';
    emb.style.display = 'block';
    emb.src = EMBED_URL;
    flashHud();
    return;
  }}
  if (STREAM_TYPE === 'hls' && window.Hls && Hls.isSupported()) {{
    if (window._hls) {{ try {{ window._hls.destroy(); }} catch (e) {{}} }}
    const hls = new Hls({{ lowLatencyMode: {'true' if is_live else 'false'}, backBufferLength: 60 }});
    window._hls = hls;
    hls.loadSource(STREAM_URL);
    hls.attachMedia(video);
    hls.on(Hls.Events.MANIFEST_PARSED, () => tryAutoPlay());
    hls.on(Hls.Events.ERROR, (ev, data) => {{
      if (data && data.fatal) {{
        setTimeout(() => hls.startLoad(), 1500);
      }}
    }});
  }} else {{
    video.src = STREAM_URL;
    if (STREAM_TYPE === 'split' && AUDIO_URL) {{
      audio.src = AUDIO_URL;
      video.addEventListener('pause', () => audio.pause());
      video.addEventListener('play', () => {{ audio.currentTime = video.currentTime || 0; audio.play().catch(() => {{}}); }});
      video.addEventListener('seeked', () => {{ audio.currentTime = video.currentTime || 0; }});
    }}
    tryAutoPlay();
  }}
}}

document.addEventListener('keydown', (e) => {{
  flashHud();
  if (e.key === 'Enter' || e.key === ' ' || e.key === 'MediaPlayPause') {{
    if (video.paused) tryAutoPlay(); else video.pause();
  }} else if (e.key === 'ArrowRight') {{
    video.currentTime = Math.min(video.duration || 0, (video.currentTime || 0) + 10);
  }} else if (e.key === 'ArrowLeft') {{
    video.currentTime = Math.max(0, (video.currentTime || 0) - 10);
  }}
}});
video.addEventListener('playing', flashHud);
startPlay();
</script>
</body>
</html>
"""


def _dlna_soap_call(control_url: str, action: str, inner_xml: str, timeout: float = 5.0) -> None:
    service = "urn:schemas-upnp-org:service:AVTransport:1"
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        "<s:Body>"
        f'<u:{action} xmlns:u="{service}">{inner_xml}</u:{action}>'
        "</s:Body></s:Envelope>"
    )
    resp = requests.post(
        control_url,
        data=envelope.encode("utf-8"),
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{service}#{action}"',
        },
        timeout=timeout,
    )
    cast_log(
        f"SOAP {action} -> {control_url} HTTP {resp.status_code}\n  req: {inner_xml[:900]}\n  resp: {(resp.text or '')[:700]}"
    )
    resp.raise_for_status()


def _dlna_cast(control_url: str, media_url: str, title: str, mime_type: str) -> None:
    safe_uri = html.escape(media_url, quote=True)
    safe_title = html.escape(title or "SCENA", quote=True)
    didl = (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<item id="0" parentID="-1" restricted="1">'
        f"<dc:title>{safe_title}</dc:title>"
        "<upnp:class>object.item.videoItem</upnp:class>"
        f'<res protocolInfo="http-get:*:{mime_type}:*">{safe_uri}</res>'
        "</item></DIDL-Lite>"
    )
    meta_escaped = html.escape(didl, quote=True)
    try:
        _dlna_soap_call(control_url, "Stop", "<InstanceID>0</InstanceID>", timeout=2.5)
    except Exception:
        pass
    _dlna_soap_call(
        control_url,
        "SetAVTransportURI",
        f"<InstanceID>0</InstanceID><CurrentURI>{safe_uri}</CurrentURI>"
        f"<CurrentURIMetaData>{meta_escaped}</CurrentURIMetaData>",
        timeout=6.0,
    )
    _dlna_soap_call(
        control_url,
        "Play",
        "<InstanceID>0</InstanceID><Speed>1</Speed>",
        timeout=5.0,
    )


def _dlna_poll_transport_info(control_url: str, seconds: float = 20.0, every: float = 1.5) -> None:
    """Solo diagnostica: logga lo stato GetTransportInfo della TV per capire se passa davvero a PLAYING."""
    service = "urn:schemas-upnp-org:service:AVTransport:1"
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:GetTransportInfo xmlns:u="{service}"><InstanceID>0</InstanceID></u:GetTransportInfo>'
        "</s:Body></s:Envelope>"
    ).encode("utf-8")
    t_end = time.time() + seconds
    last = ""
    while time.time() < t_end:
        try:
            r = requests.post(
                control_url,
                data=envelope,
                headers={
                    "Content-Type": 'text/xml; charset="utf-8"',
                    "SOAPAction": f'"{service}#GetTransportInfo"',
                },
                timeout=3.0,
            )
            st = re.search(r"<CurrentTransportState>([^<]*)</CurrentTransportState>", r.text or "")
            ss = re.search(r"<CurrentTransportStatus>([^<]*)</CurrentTransportStatus>", r.text or "")
            cur = f"{st.group(1) if st else '?'}/{ss.group(1) if ss else '?'} (HTTP {r.status_code})"
            if cur != last:
                cast_log(f"DLNA GetTransportInfo: {cur}")
                last = cur
        except Exception as exc:
            cur = f"errore: {exc}"
            if cur != last:
                cast_log(f"DLNA GetTransportInfo {cur}")
                last = cur
        time.sleep(every)


def _dlna_stop(control_url: str) -> None:
    if not control_url:
        return
    try:
        _dlna_soap_call(control_url, "Stop", "<InstanceID>0</InstanceID>", timeout=3.0)
    except Exception:
        pass


# ---------------------------------------------------------------------
# Supporto nativo Google Chromecast / Google TV (mDNS + CastV2 TLS :8009)
# ---------------------------------------------------------------------
_CAST_DEFAULT_RECEIVER_APP_ID = "CC1AD845"
_CAST_NS_CONN = "urn:x-cast:com.google.cast.tp.connection"
_CAST_NS_HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
_CAST_NS_RECEIVER = "urn:x-cast:com.google.cast.receiver"
_CAST_NS_MEDIA = "urn:x-cast:com.google.cast.media"


def _pb_encode_varint(value: int) -> bytes:
    out = bytearray()
    n = int(value)
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_decode_varint(buf: bytes, pos: int) -> Tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 63:
            break
    return result, pos


def _pb_encode_string(field_num: int, text: str) -> bytes:
    raw = text.encode("utf-8")
    return _pb_encode_varint((field_num << 3) | 2) + _pb_encode_varint(len(raw)) + raw


def _castv2_encode_msg(
    source_id: str,
    destination_id: str,
    namespace: str,
    payload: Dict[str, Any],
) -> bytes:
    body = (
        b"\x08\x00"  # protocol_version = CASTV2_1_0 (0)
        + _pb_encode_string(2, source_id)
        + _pb_encode_string(3, destination_id)
        + _pb_encode_string(4, namespace)
        + b"\x28\x00"  # payload_type = STRING (0)
        + _pb_encode_string(6, json.dumps(payload, separators=(",", ":")))
    )
    return struct.pack(">I", len(body)) + body


def _castv2_decode_msg(buf: bytes) -> Dict[str, Any]:
    pos = 0
    end = len(buf)
    out: Dict[str, Any] = {
        "source_id": "",
        "destination_id": "",
        "namespace": "",
        "payload": {},
    }
    while pos < end:
        tag, pos = _pb_decode_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            _, pos = _pb_decode_varint(buf, pos)
        elif wire_type == 2:
            ln, pos = _pb_decode_varint(buf, pos)
            chunk = buf[pos : pos + ln]
            pos += ln
            if field_num == 2:
                out["source_id"] = chunk.decode("utf-8", errors="replace")
            elif field_num == 3:
                out["destination_id"] = chunk.decode("utf-8", errors="replace")
            elif field_num == 4:
                out["namespace"] = chunk.decode("utf-8", errors="replace")
            elif field_num == 6:
                txt = chunk.decode("utf-8", errors="replace")
                try:
                    parsed = json.loads(txt)
                    if isinstance(parsed, dict):
                        out["payload"] = parsed
                except Exception:
                    out["payload"] = {}
        elif wire_type == 1:
            pos += 8
        elif wire_type == 5:
            pos += 4
        else:
            break
    return out


def _castv2_recv_exact(sock: ssl.SSLSocket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Connessione CastV2 chiusa dal Chromecast.")
        buf.extend(chunk)
    return bytes(buf)


def _castv2_read_msg(sock: ssl.SSLSocket) -> Dict[str, Any]:
    hdr = _castv2_recv_exact(sock, 4)
    (length,) = struct.unpack(">I", hdr)
    if length <= 0 or length > 2 * 1024 * 1024:
        raise ConnectionError(f"Frame CastV2 non valido ({length} byte).")
    body = _castv2_recv_exact(sock, length)
    return _castv2_decode_msg(body)


def _castv2_connect_tls(ip: str, port: int = 8009, timeout: float = 5.0) -> ssl.SSLSocket:
    raw = socket.create_connection((ip, int(port or 8009)), timeout=timeout)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    tls_sock = ctx.wrap_socket(raw, server_hostname=ip)
    tls_sock.settimeout(timeout)
    return tls_sock


def _chromecast_cast(
    ip: str,
    port: int,
    stream_url: str,
    title: str,
    mime_type: str,
    is_live: bool = False,
    fmp4: bool = False,
) -> Dict[str, str]:
    """Lancia il Default Media Receiver (CC1AD845) sul Chromecast e carica lo stream LAN."""
    sender_id = "sender-scena-0"
    sock = _castv2_connect_tls(ip, port, timeout=6.0)
    try:
        sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_CONN, {"type": "CONNECT", "origin": {}}))
        sock.sendall(
            _castv2_encode_msg(
                sender_id,
                "receiver-0",
                _CAST_NS_RECEIVER,
                {"type": "LAUNCH", "appId": _CAST_DEFAULT_RECEIVER_APP_ID, "requestId": 1},
            )
        )

        transport_id = ""
        session_id = ""
        deadline = time.time() + 12.0
        while time.time() < deadline:
            sock.settimeout(max(0.5, deadline - time.time()))
            msg = _castv2_read_msg(sock)
            ns = msg.get("namespace") or ""
            pl = msg.get("payload") or {}
            mtype = str(pl.get("type") or "")

            if ns == _CAST_NS_HEARTBEAT and mtype == "PING":
                sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_HEARTBEAT, {"type": "PONG"}))
                continue

            if ns == _CAST_NS_RECEIVER and mtype == "LAUNCH_ERROR":
                raise RuntimeError(f"Chromecast non ha avviato il player: {pl.get('reason') or 'LAUNCH_ERROR'}")

            if ns == _CAST_NS_RECEIVER and mtype == "RECEIVER_STATUS":
                apps = ((pl.get("status") or {}).get("applications") or [])
                for app_info in apps:
                    if isinstance(app_info, dict) and app_info.get("appId") == _CAST_DEFAULT_RECEIVER_APP_ID:
                        transport_id = str(app_info.get("transportId") or "")
                        session_id = str(app_info.get("sessionId") or transport_id)
                        if transport_id:
                            break
                if transport_id:
                    break

        if not transport_id:
            raise RuntimeError(
                f"Timeout avvio Default Media Receiver sul Chromecast ({ip}:{port}). "
                "Verifica che Chromecast e PC siano sulla stessa rete Wi-Fi."
            )

        sock.sendall(_castv2_encode_msg(sender_id, transport_id, _CAST_NS_CONN, {"type": "CONNECT", "origin": {}}))
        load_payload: Dict[str, Any] = {
            "type": "LOAD",
            "requestId": 2,
            "autoplay": True,
            "currentTime": 0,
            "media": {
                "contentId": stream_url,
                "streamType": "LIVE" if is_live else "BUFFERED",
                "contentType": mime_type or "application/x-mpegurl",
                "metadata": {
                    "metadataType": 0,
                    "title": title or "SCENA",
                },
            },
        }
        if fmp4:
            load_payload["media"].update({"hlsSegmentFormat": "fmp4", "hlsVideoSegmentFormat": "fmp4"})
        sock.sendall(_castv2_encode_msg(sender_id, transport_id, _CAST_NS_MEDIA, load_payload))

        load_deadline = time.time() + 8.0
        while time.time() < load_deadline:
            try:
                sock.settimeout(max(0.4, load_deadline - time.time()))
                msg = _castv2_read_msg(sock)
            except socket.timeout:
                break
            ns = msg.get("namespace") or ""
            pl = msg.get("payload") or {}
            mtype = str(pl.get("type") or "")
            if ns == _CAST_NS_HEARTBEAT and mtype == "PING":
                sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_HEARTBEAT, {"type": "PONG"}))
                continue
            if ns == _CAST_NS_MEDIA and mtype in ("LOAD_FAILED", "INVALID_REQUEST", "LOAD_CANCELLED"):
                reason = pl.get("detailedErrorCode") or pl.get("reason") or mtype
                raise RuntimeError(
                    f"Chromecast non riesce a riprodurre lo stream ({reason}). "
                    "Verifica che Windows Firewall consenta connessioni sulla rete privata LAN."
                )
            if ns == _CAST_NS_MEDIA and mtype == "MEDIA_STATUS":
                statuses = pl.get("status") or []
                if isinstance(statuses, list) and statuses:
                    break

        return {"transport_id": transport_id, "session_id": session_id}
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _chromecast_stop(ip: str, port: int = 8009, session_id: str = "") -> None:
    if not ip:
        return
    sender_id = "sender-scena-stop"
    try:
        sock = _castv2_connect_tls(ip, port, timeout=3.5)
    except Exception:
        return
    try:
        sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_CONN, {"type": "CONNECT", "origin": {}}))
        sid = str(session_id or "").strip()
        if not sid:
            sock.sendall(
                _castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_RECEIVER, {"type": "GET_STATUS", "requestId": 10})
            )
            deadline = time.time() + 2.5
            while time.time() < deadline:
                try:
                    msg = _castv2_read_msg(sock)
                except Exception:
                    break
                pl = msg.get("payload") or {}
                if msg.get("namespace") == _CAST_NS_RECEIVER and pl.get("type") == "RECEIVER_STATUS":
                    for app_info in ((pl.get("status") or {}).get("applications") or []):
                        if isinstance(app_info, dict) and app_info.get("sessionId"):
                            sid = str(app_info["sessionId"])
                            break
                    break
        stop_pl: Dict[str, Any] = {"type": "STOP", "requestId": 11}
        if sid:
            stop_pl["sessionId"] = sid
        sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_RECEIVER, stop_pl))
        time.sleep(0.15)
    except Exception:
        pass
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _dns_read_name(pkt: bytes, offset: int) -> Tuple[str, int]:
    labels: List[str] = []
    pos = offset
    jumped = False
    end_pos = offset
    seen_ptrs: set[int] = set()
    while pos < len(pkt):
        length = pkt[pos]
        if length == 0:
            if not jumped:
                end_pos = pos + 1
            break
        if (length & 0xC0) == 0xC0:
            if pos + 1 >= len(pkt):
                break
            ptr = ((length & 0x3F) << 8) | pkt[pos + 1]
            if ptr in seen_ptrs or ptr >= len(pkt):
                break
            seen_ptrs.add(ptr)
            if not jumped:
                end_pos = pos + 2
                jumped = True
            pos = ptr
        else:
            pos += 1
            labels.append(pkt[pos : pos + length].decode("utf-8", errors="replace"))
            pos += length
            if not jumped:
                end_pos = pos
    return ".".join(labels), end_pos


def _build_mdns_ptr_query(service_name: str, unicast: bool = True) -> bytes:
    header = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0)
    qname = b"".join(
        bytes([len(part)]) + part.encode("ascii")
        for part in service_name.strip(".").split(".")
        if part
    ) + b"\x00"
    qclass = 0x8001 if unicast else 0x0001
    return header + qname + struct.pack(">HH", 12, qclass)


def _fetch_chromecast_eureka_info(ip: str, timeout: float = 0.7) -> Tuple[str, str]:
    """Interroga /setup/eureka_info (:8008 HTTP o :8443 HTTPS) per nome e modello del Chromecast."""
    for url, verify in (
        (f"http://{ip}:8008/setup/eureka_info?options=detail", True),
        (f"https://{ip}:8443/setup/eureka_info?options=detail", False),
    ):
        try:
            r = requests.get(url, timeout=timeout, verify=verify)
            if r.status_code == 200 and r.content:
                data = r.json()
                if isinstance(data, dict):
                    name = str(data.get("name") or "").strip()
                    detail = data.get("detail") if isinstance(data.get("detail"), dict) else {}
                    model = str(detail.get("model_name") or data.get("model_name") or "Chromecast").strip()
                    if name or model:
                        return name, model
        except Exception:
            continue
    return "", ""


def _discover_chromecasts_mdns(timeout: float = 1.4, lan_ip: str = "") -> List[Dict[str, Any]]:
    """Scopre dispositivi Chromecast / Google TV / Android TV Cast via mDNS (_googlecast._tcp.local.)."""
    services: Dict[str, Dict[str, Any]] = {}
    host_ips: Dict[str, str] = {}

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        if lan_ip and not lan_ip.startswith("127."):
            try:
                sock.bind((lan_ip, 0))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lan_ip))
            except Exception:
                pass
        sock.settimeout(0.25)
        for unicast in (True, False):
            try:
                sock.sendto(_build_mdns_ptr_query("_googlecast._tcp.local", unicast=unicast), ("224.0.0.251", 5353))
            except Exception:
                pass

        deadline = time.time() + max(0.6, min(2.5, float(timeout)))
        while time.time() < deadline:
            try:
                pkt, addr = sock.recvfrom(8192)
            except socket.timeout:
                continue
            except Exception:
                break
            if len(pkt) < 12:
                continue
            src_ip = addr[0]
            _, _, qdcount, ancount, nscount, arcount = struct.unpack(">HHHHHH", pkt[:12])
            pos = 12
            for _ in range(qdcount):
                _, pos = _dns_read_name(pkt, pos)
                pos += 4
            for _ in range(ancount + nscount + arcount):
                if pos >= len(pkt):
                    break
                rname, pos = _dns_read_name(pkt, pos)
                if pos + 10 > len(pkt):
                    break
                rtype, _rclass, _ttl, rdlen = struct.unpack(">HHIH", pkt[pos : pos + 10])
                pos += 10
                rdata_start = pos
                rdata_end = min(len(pkt), pos + rdlen)
                pos = rdata_end

                rname_low = rname.lower()
                if rtype == 1 and rdlen == 4:  # A record
                    ip_str = socket.inet_ntoa(pkt[rdata_start : rdata_start + 4])
                    host_ips[rname_low] = ip_str
                elif rtype == 12 and "_googlecast._tcp.local" in rname_low:  # PTR
                    target, _ = _dns_read_name(pkt, rdata_start)
                    t_low = target.lower()
                    ent = services.setdefault(t_low, {"fallback_ip": src_ip, "port": 8009, "txt": {}})
                    ent["fallback_ip"] = ent.get("fallback_ip") or src_ip
                elif rtype == 33 and "_googlecast._tcp.local" in rname_low and rdlen >= 6:  # SRV
                    _prio, _weight, srv_port = struct.unpack(">HHH", pkt[rdata_start : rdata_start + 6])
                    target_host, _ = _dns_read_name(pkt, rdata_start + 6)
                    ent = services.setdefault(rname_low, {"fallback_ip": src_ip, "port": 8009, "txt": {}})
                    ent["port"] = int(srv_port or 8009)
                    ent["host"] = target_host.lower()
                    ent["fallback_ip"] = src_ip
                elif rtype == 16 and "_googlecast._tcp.local" in rname_low:  # TXT
                    ent = services.setdefault(rname_low, {"fallback_ip": src_ip, "port": 8009, "txt": {}})
                    txt_map = ent.setdefault("txt", {})
                    tpos = rdata_start
                    while tpos < rdata_end:
                        tlen = pkt[tpos]
                        tpos += 1
                        if tlen == 0 or tpos + tlen > rdata_end:
                            break
                        kv = pkt[tpos : tpos + tlen].decode("utf-8", errors="replace")
                        tpos += tlen
                        if "=" in kv:
                            k, v = kv.split("=", 1)
                            txt_map[k] = v
    finally:
        try:
            sock.close()
        except Exception:
            pass

    results: List[Dict[str, Any]] = []
    seen_ips: set[str] = set()
    for srv_name, info in services.items():
        ip = host_ips.get(str(info.get("host") or "")) or str(info.get("fallback_ip") or "")
        if not ip or ip in seen_ips:
            continue
        seen_ips.add(ip)
        txt = info.get("txt") or {}
        fn = str(txt.get("fn") or "").strip()
        md = str(txt.get("md") or "").strip()
        ca_val = -1
        try:
            if "ca" in txt:
                ca_val = int(str(txt["ca"]))
        except Exception:
            ca_val = -1
        is_video = (ca_val < 0) or bool(ca_val & 1)
        if not fn:
            e_name, e_model = _fetch_chromecast_eureka_info(ip, timeout=0.6)
            fn = e_name or srv_name.split("._googlecast", 1)[0] or f"Chromecast ({ip})"
            if not md and e_model:
                md = e_model
        model_label = md or "Chromecast"
        if not is_video and "audio" not in model_label.lower():
            model_label = f"{model_label} (Audio)"
        results.append({
            "id": f"chromecast:{ip}",
            "name": fn,
            "model": f"{model_label} • Google Cast",
            "kind": "chromecast",
            "ip": ip,
            "port": int(info.get("port") or 8009),
            "control_url": "",
            "video_capable": is_video,
        })
    return results


_ACTIVE_MANAGER: Optional["CastManager"] = None


def _notify_android(method: str, *args: Any) -> None:
    """Lock e notifica del foreground service (no-op fuori da Android)."""
    try:
        from java import jclass  # type: ignore

        getattr(jclass("com.scena.app.ScenaBackendService"), method)(*args)
    except Exception:
        pass


def stop_active_cast() -> bool:
    """Chiamata dal Kotlin (pulsante 'Interrompi' della notifica): ferma la trasmissione in corso."""
    mgr = _ACTIVE_MANAGER
    if mgr is None:
        return False
    try:
        mgr.stop_cast()
        return True
    except Exception as exc:
        cast_log(f"stop_active_cast errore: {exc}")
        return False


def _hls_is_fmp4(url: str) -> bool:
    """Il Default Media Receiver presume segmenti TS: per fMP4 va dichiarato nel LOAD."""
    try:
        text = requests.get(url, timeout=8).text
        if "#EXT-X-STREAM-INF" in text:
            first = text.split("#EXT-X-STREAM-INF", 1)[1].splitlines()[1].strip()
            text = requests.get(urllib.parse.urljoin(url, first), timeout=8).text
        return "#EXT-X-MAP" in text
    except Exception:
        return False


class CastManager:
    """Gestore trasmissione globale SCENA (LAN relay + SSDP/DLNA + Fire TV Stick / Kodi)."""

    def __init__(self, local_backend_base_fn: Any, local_backend_token: str) -> None:
        global _ACTIVE_MANAGER
        _ACTIVE_MANAGER = self
        self._registry: Any = None
        self._streams: Dict[str, Dict[str, Any]] = {}
        self._relay_hits: Dict[str, float] = {}
        self._relay_last_error = ""
        self._local_backend_base_fn = local_backend_base_fn
        self._local_backend_token = local_backend_token
        self._lock = threading.Lock()
        self._relay_server: Optional[_DaemonLanServer] = None
        self._relay_port: int = 0
        self._active_stream: Optional[Dict[str, Any]] = None
        self._active_session: Optional[Dict[str, Any]] = None
        self._adb_key_path = str(DATA_DIR / "scena_adb_key.json")
        self._firestick_mod: Any = None

    @property
    def providers(self) -> Any:
        """Registro dei provider (Chromecast/Firestick = adapter sul motore esistente, DLNA = nuovo)."""
        if self._registry is None:
            from .cast.manager import ProviderRegistry

            registry = ProviderRegistry(self)
            with self._lock:
                if self._registry is None:
                    self._registry = registry
        return self._registry

    def _remember_last_provider(self, provider_id: str) -> None:
        try:
            self.providers.remember_last(provider_id)
        except Exception:
            pass

    def _ensure_firestick_mod(self) -> Any:
        if self._firestick_mod is None:
            try:
                from . import firestick_cast  # type: ignore
                self._firestick_mod = firestick_cast
            except Exception:
                ensure_vendor_paths()
                import firestick_cast  # type: ignore
                self._firestick_mod = firestick_cast
        return self._firestick_mod

    def _ensure_relay(self) -> int:
        with self._lock:
            if self._relay_server is not None and self._relay_port > 0:
                return self._relay_port

            mgr = self

            class RelayHandler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def _cors(self) -> None:
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Allow-Headers", "Range, Origin, Accept, Content-Type, Accept-Encoding")
                    self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
                    self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Range, Accept-Ranges")

                def do_OPTIONS(self) -> None:
                    self.send_response(204)
                    self._cors()
                    self.send_header("Content-Length", "0")
                    self.end_headers()

                def _get_stream_if_valid(self, sid: str) -> Optional[Dict[str, Any]]:
                    with mgr._lock:
                        return mgr._streams.get(sid)

                def _resolve_upstream(self, raw_url: str, st: Dict[str, Any]) -> tuple[str, Dict[str, str]]:
                    u = str(raw_url or "").strip()
                    hdrs = {"User-Agent": _BROWSER_UA}
                    if st.get("referer"):
                        hdrs["Referer"] = str(st["referer"])
                    if st.get("origin"):
                        hdrs["Origin"] = str(st["origin"])

                    # Se l'URL punta al backend locale SCENA (127.0.0.1), estrai l'URL upstream reale o inoltra con token locale
                    pu = urllib.parse.urlsplit(u)
                    if pu.hostname in ("127.0.0.1", "localhost"):
                        qs = urllib.parse.parse_qs(pu.query)
                        if pu.path in ("/api/v1/proxy/hls", "/api/v1/proxy/media") and qs.get("url"):
                            real_u = qs["url"][0]
                            if qs.get("referer") and qs["referer"][0]:
                                hdrs["Referer"] = qs["referer"][0]
                            if qs.get("origin") and qs["origin"][0]:
                                hdrs["Origin"] = qs["origin"][0]
                            return real_u, hdrs
                        # Altri proxy locali (es. Twixy / VAZN locale): mantieni locale
                        return u, {"User-Agent": _BROWSER_UA}
                    return u, hdrs

                def _proxy_binary(self, target_url: str, hdrs: Dict[str, str], head_only: bool = False) -> None:
                    req_hdrs = dict(hdrs)
                    req_hdrs["Accept-Encoding"] = "identity"
                    rng = self.headers.get("Range")
                    if rng:
                        req_hdrs["Range"] = rng
                    r = requests.get(target_url, headers=req_hdrs, stream=True, timeout=25)
                    cast_log(f"RELAY upstream {target_url[:200]} -> HTTP {r.status_code} CT={r.headers.get('Content-Type')} CL={r.headers.get('Content-Length')}")
                    try:
                        self.send_response(r.status_code)
                        self._cors()
                        ct = r.headers.get("Content-Type", "application/octet-stream")
                        ext = urllib.parse.urlsplit(target_url).path.lower().rsplit(".", 1)[-1]
                        if r.status_code < 300:
                            ct = {"ts": "video/mp2t", "m4s": "video/mp4", "mp4": "video/mp4",
                                  "aac": "audio/aac", "vtt": "text/vtt"}.get(ext, ct)
                        else:
                            mgr._relay_last_error = f"il sito di origine risponde HTTP {r.status_code}"
                        self.send_header("Content-Type", ct)
                        encoded = r.headers.get("Content-Encoding", "identity") != "identity"
                        if r.headers.get("Content-Length") and not encoded:
                            self.send_header("Content-Length", r.headers["Content-Length"])
                        else:
                            # senza lunghezza la TV capisce la fine solo dalla chiusura
                            self.send_header("Connection", "close")
                            self.close_connection = True
                        if r.headers.get("Content-Range"):
                            self.send_header("Content-Range", r.headers["Content-Range"])
                        self.send_header("Accept-Ranges", r.headers.get("Accept-Ranges", "bytes"))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        if not head_only:
                            for chunk in r.iter_content(chunk_size=65536):
                                if chunk:
                                    self.wfile.write(chunk)
                    finally:
                        r.close()

                def _handle_request(self, head_only: bool = False) -> None:
                    try:
                        cast_log(
                            f"RELAY {'HEAD' if head_only else 'GET'} {self.path[:240]} da {self.client_address[0]} "
                            f"Host={self.headers.get('Host')} Range={self.headers.get('Range')} "
                            f"UA={self.headers.get('User-Agent')} getcontentFeatures={self.headers.get('getcontentFeatures.dlna.org')}"
                        )
                    except Exception:
                        pass
                    mgr._relay_hits[self.client_address[0]] = time.time()
                    parsed = urllib.parse.urlsplit(self.path)
                    parts = [p for p in parsed.path.split("/") if p]
                    qs = urllib.parse.parse_qs(parsed.query)

                    if len(parts) < 3 or parts[0] != "cast":
                        self.send_response(404)
                        self._cors()
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return

                    sid = parts[1]
                    action = parts[2]
                    st = self._get_stream_if_valid(sid)
                    if not st:
                        self.send_response(404)
                        self._cors()
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return

                    host_hdr = self.headers.get("Host") or f"{_detect_lan_ip()}:{mgr._relay_port}"
                    base_lan = f"http://{host_hdr}/cast/{sid}"

                    try:
                        if action == "player":
                            st_type = str(st.get("stream_type") or "hls").lower()
                            stream_lan = (
                                f"{base_lan}/stream.m3u8"
                                if st_type == "hls"
                                else f"{base_lan}/media"
                            )
                            audio_lan = f"{base_lan}/audio" if st.get("audio_url") else ""
                            page = _build_scena_cast_player_html(
                                stream_url=stream_lan,
                                title=str(st.get("title") or "SCENA"),
                                source_label=str(st.get("source") or "SCENA"),
                                stream_type=st_type,
                                is_live=bool(st.get("is_live")),
                                audio_url=audio_lan,
                                embed_url=str(st.get("embed_url") or ""),
                            ).encode("utf-8")
                            self.send_response(200)
                            self._cors()
                            self.send_header("Content-Type", "text/html; charset=utf-8")
                            self.send_header("Content-Length", str(len(page)))
                            self.send_header("Cache-Control", "no-store")
                            self.end_headers()
                            if not head_only:
                                self.wfile.write(page)
                            return

                        if action in ("stream.m3u8", "hls"):
                            raw_u = (qs.get("url") or [st.get("playback_url") or ""])[0]
                            upstream_u, hdrs = self._resolve_upstream(raw_u, st)
                            if qs.get("referer"):
                                hdrs["Referer"] = qs["referer"][0]
                            if qs.get("origin"):
                                hdrs["Origin"] = qs["origin"][0]
                            r = requests.get(upstream_u, headers=hdrs, timeout=18)
                            r.raise_for_status()
                            ct = r.headers.get("Content-Type", "")
                            is_m3u8 = (
                                "mpegurl" in ct.lower()
                                or upstream_u.split("?")[0].lower().endswith(".m3u8")
                                or r.text.lstrip().startswith("#EXTM3U")
                            )
                            if is_m3u8:
                                ref = hdrs.get("Referer", "")
                                orig = hdrs.get("Origin", "")

                                def _mk_proxy(abs_url: str, is_playlist: bool) -> str:
                                    sub = "hls" if is_playlist else "seg"
                                    return f"{base_lan}/{sub}?" + urllib.parse.urlencode({
                                        "url": abs_url,
                                        "referer": ref,
                                        "origin": orig,
                                    })

                                rewritten = _rewrite_m3u8_lan(r.text, r.url or upstream_u, _mk_proxy).encode("utf-8")
                                self.send_response(200)
                                self._cors()
                                self.send_header("Content-Type", "application/vnd.apple.mpegurl; charset=utf-8")
                                self.send_header("Content-Length", str(len(rewritten)))
                                self.send_header("Cache-Control", "no-store")
                                self.end_headers()
                                if not head_only:
                                    self.wfile.write(rewritten)
                                return

                            body = r.content
                            self.send_response(200)
                            self._cors()
                            self.send_header("Content-Type", ct or "application/octet-stream")
                            self.send_header("Content-Length", str(len(body)))
                            self.end_headers()
                            if not head_only:
                                self.wfile.write(body)
                            return

                        if action == "seg":
                            raw_u = (qs.get("url") or [""])[0]
                            ref = (qs.get("referer") or [""])[0]
                            orig = (qs.get("origin") or [""])[0]
                            upstream_u, hdrs = self._resolve_upstream(raw_u, st)
                            if ref:
                                hdrs["Referer"] = ref
                            if orig:
                                hdrs["Origin"] = orig
                            self._proxy_binary(upstream_u, hdrs, head_only=head_only)
                            return

                        if action == "media":
                            raw_u = str(st.get("playback_url") or "")
                            upstream_u, hdrs = self._resolve_upstream(raw_u, st)
                            self._proxy_binary(upstream_u, hdrs, head_only=head_only)
                            return

                        if action == "audio":
                            raw_u = str(st.get("audio_url") or "")
                            upstream_u, hdrs = self._resolve_upstream(raw_u, st)
                            self._proxy_binary(upstream_u, hdrs, head_only=head_only)
                            return

                        self.send_response(404)
                        self._cors()
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        cast_log(f"RELAY connessione chiusa dal client ({self.client_address[0]}) su {parsed.path}")
                    except Exception as exc:
                        cast_log(f"RELAY errore 502 su {parsed.path}: {exc}")
                        mgr._relay_last_error = f"il PC non scarica il flusso ({exc.__class__.__name__})"
                        try:
                            self.send_response(502)
                            self._cors()
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                        except Exception:
                            pass

                def do_GET(self) -> None:
                    self._handle_request(head_only=False)

                def do_HEAD(self) -> None:
                    self._handle_request(head_only=True)

                def log_message(self, format: str, *args: Any) -> None:
                    pass

            srv = _DaemonLanServer(("0.0.0.0", 0), RelayHandler)
            self._relay_server = srv
            self._relay_port = int(srv.server_address[1])
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            return self._relay_port

    def _saved_manual_devices(self) -> List[Dict[str, Any]]:
        cfg = load_local_config()
        raw = cfg.get("cast_manual_devices")
        if isinstance(raw, list):
            return [d for d in raw if isinstance(d, dict) and d.get("ip")]
        return []

    def add_manual_device(self, name: str, ip: str, port: int = 5555) -> Dict[str, Any]:
        clean_ip = str(ip or "").strip()
        if not clean_ip:
            raise ValueError("Inserisci un indirizzo IP valido (es. 192.168.1.50).")
        clean_port = int(port or 5555)
        is_cc = clean_port == 8009
        kind = "chromecast" if is_cc else "firestick"
        if is_cc:
            model_txt = "Manuale (Chromecast)"
            default_name = f"Chromecast ({clean_ip})"
        elif clean_port == 8080:
            model_txt = "Manuale (Kodi)"
            default_name = f"Kodi ({clean_ip})"
        else:
            model_txt = "Manuale (ADB Wi-Fi)"
            default_name = f"TV / Firestick ({clean_ip})"
        clean_name = str(name or "").strip() or default_name
        cfg = load_local_config()
        devs = [d for d in self._saved_manual_devices() if d.get("ip") != clean_ip]
        entry = {
            "id": f"{kind}:{clean_ip}",
            "name": clean_name,
            "model": model_txt,
            "kind": kind,
            "ip": clean_ip,
            "port": clean_port,
            "control_url": "",
            "manual": True,
        }
        devs.insert(0, entry)
        cfg["cast_manual_devices"] = devs[:16]
        save_local_config(cfg)
        return {"ok": True, "device": entry, "devices": devs}

    def remove_manual_device(self, ip: str) -> Dict[str, Any]:
        clean_ip = str(ip or "").strip()
        cfg = load_local_config()
        devs = [d for d in self._saved_manual_devices() if d.get("ip") != clean_ip]
        cfg["cast_manual_devices"] = devs
        save_local_config(cfg)
        return {"ok": True, "devices": devs}

    def discover_devices(self, timeout: float = 2.2, provider: str = "") -> Dict[str, Any]:
        """Scoperta dispositivi, opzionalmente per provider (chromecast | firestick | dlna).

        Chromecast e Firestick usano la scansione di sempre (`_discover_legacy`); le TV DLNA vengono
        dal nuovo provider (SSDP per interfaccia + IP manuali).
        """
        pid = str(provider or "").strip().lower()
        reg = self.providers
        if pid == "dlna":
            devs = reg.dlna.discover_devices() if reg.dlna.is_enabled() else []
            try:
                from .cast import netutil

                lan = str((netutil.choose_local_ip("") or {}).get("ip") or "")
            except Exception:
                lan = ""
            return {"ok": True, "provider": "dlna", "lan_ip": lan, "devices": devs, "active_session": self._active_session}
        res = self._discover_legacy(timeout)
        legacy = [d for d in (res.get("devices") or []) if str(d.get("kind") or "") != "dlna"]
        if pid in ("chromecast", "firestick"):
            prov = reg.get(pid)
            res["devices"] = [d for d in legacy if prov._match(d)] if prov.is_enabled() else []
            res["provider"] = pid
            return res
        out: List[Dict[str, Any]] = [
            d for d in legacy if reg.get("chromecast" if d.get("kind") == "chromecast" else "firestick").is_enabled()
        ]
        if reg.dlna.is_enabled():
            try:
                out.extend(reg.dlna.discover_devices())
            except Exception as exc:
                cast_log(f"DLNA discover errore: {exc}")
        res["devices"] = out
        return res

    def _discover_legacy(self, timeout: float = 2.2) -> Dict[str, Any]:
        """Scansiona la rete LAN cercando Chromecast, Smart TV DLNA, Fire TV Stick / Android TV (ADB :5555) e Kodi (:8080)."""
        fmod = None
        try:
            fmod = self._ensure_firestick_mod()
        except Exception:
            fmod = None
        lan_ip = _detect_lan_ip()
        cast_log(f"DISCOVER avvio: lan_ip(_detect_lan_ip)={lan_ip} interfacce={_list_local_ipv4()}")
        devices_by_id: Dict[str, Dict[str, Any]] = {}
        seen_ips: set[str] = set()
        chromecast_ips: set[str] = set()

        # 0) Discovery Chromecast / Google TV / Cast built-in via mDNS (_googlecast._tcp.local.) in parallelo
        cc_future_res: List[Dict[str, Any]] = []

        def _run_mdns() -> None:
            try:
                cc_future_res.extend(_discover_chromecasts_mdns(timeout=min(1.8, float(timeout)), lan_ip=lan_ip))
            except Exception:
                pass

        mdns_thread = threading.Thread(target=_run_mdns, daemon=True)
        mdns_thread.start()

        # 1) SSDP M-SEARCH (DLNA AVTransport + DIAL / Amazon Fire TV)
        locations: Dict[str, tuple[str, str]] = {}
        targets = (
            "urn:schemas-upnp-org:service:AVTransport:1",
            "urn:dial-multiscreen-org:service:dial:1",
            "ssdp:all",
        )
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            if lan_ip and not lan_ip.startswith("127."):
                try:
                    sock.bind((lan_ip, 0))
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lan_ip))
                except Exception:
                    pass
            sock.settimeout(0.35)
            for st in targets:
                msg = (
                    "M-SEARCH * HTTP/1.1\r\n"
                    "HOST: 239.255.255.250:1900\r\n"
                    'MAN: "ssdp:discover"\r\n'
                    "MX: 1\r\n"
                    f"ST: {st}\r\n\r\n"
                ).encode("ascii")
                try:
                    sock.sendto(msg, ("239.255.255.250", 1900))
                except Exception:
                    pass

            deadline = time.time() + max(0.8, min(3.5, float(timeout)))
            while time.time() < deadline:
                try:
                    data, addr = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except Exception:
                    break
                text = data.decode("utf-8", errors="replace")
                loc = ""
                for line in text.splitlines():
                    if line.lower().startswith("location:"):
                        loc = line.split(":", 1)[1].strip()
                        break
                if loc and loc not in locations:
                    locations[loc] = (addr[0], text)
                    cast_log(f"SSDP risposta da {addr[0]} LOCATION={loc}")
        finally:
            try:
                sock.close()
            except Exception:
                pass
        if not locations:
            cast_log("SSDP: nessuna risposta (multicast probabilmente non uscito dall'interfaccia giusta)")

        for loc, (src_ip, hdrs_txt) in list(locations.items())[:24]:
            try:
                r = requests.get(loc, timeout=1.2)
                if r.status_code != 200:
                    continue
                if fmod is not None:
                    dlna_dev, fire_dev = fmod.parse_ssdp_device_xml(r.text, loc, src_ip, hdrs_txt)
                    if dlna_dev:
                        devices_by_id[dlna_dev["id"]] = dlna_dev
                        if dlna_dev.get("ip"):
                            seen_ips.add(dlna_dev["ip"])
                    if fire_dev:
                        devices_by_id[fire_dev["id"]] = fire_dev
                        if fire_dev.get("ip"):
                            seen_ips.add(fire_dev["ip"])
                # DIAL di Chromecast / Google TV / Android TV Cast
                low_xml = (r.text + " " + hdrs_txt).lower()
                if ("chromecast" in low_xml or "eureka" in low_xml or "google cast" in low_xml) and src_ip:
                    can_cc = fmod.probe_tcp_port(src_ip, 8009, timeout=0.35) if fmod is not None else True
                    if src_ip not in chromecast_ips and can_cc:
                        e_name, e_model = _fetch_chromecast_eureka_info(src_ip, timeout=0.6)
                        devices_by_id[f"chromecast:{src_ip}"] = {
                            "id": f"chromecast:{src_ip}",
                            "name": e_name or f"Chromecast ({src_ip})",
                            "model": f"{e_model or 'Chromecast'} • Google Cast",
                            "kind": "chromecast",
                            "ip": src_ip,
                            "port": 8009,
                            "control_url": "",
                        }
                        chromecast_ips.add(src_ip)
                        seen_ips.add(src_ip)
            except Exception:
                continue

        mdns_thread.join(timeout=1.2)
        for cc in cc_future_res:
            devices_by_id[cc["id"]] = cc
            if cc.get("ip"):
                chromecast_ips.add(cc["ip"])
                seen_ips.add(cc["ip"])

        # 2) Dispositivi manuali salvati: SEMPRE inclusi in lista anche se spenti/in standby
        saved = self._saved_manual_devices()
        saved_fire: List[Dict[str, Any]] = []
        for d in saved:
            ip = str(d.get("ip") or "").strip()
            if not ip:
                continue
            port_val = int(d.get("port") or 5555)
            if str(d.get("kind") or "") == "chromecast" or port_val == 8009:
                devices_by_id[f"chromecast:{ip}"] = {
                    **d,
                    "id": f"chromecast:{ip}",
                    "kind": "chromecast",
                    "port": port_val or 8009,
                    "manual": True,
                }
                chromecast_ips.add(ip)
                seen_ips.add(ip)
            else:
                entry = {
                    **d,
                    "id": str(d.get("id") or f"firestick:{ip}"),
                    "kind": str(d.get("kind") or "firestick"),
                    "port": port_val,
                    "manual": True,
                }
                devices_by_id[entry["id"]] = entry
                seen_ips.add(ip)
                saved_fire.append(entry)

        # Fallback ARP su porta 8009 per Chromecast (utile se mDNS multicast è bloccato dal router)
        if fmod is not None:
            try:
                arp_ips = [ip for ip in fmod.arp_neighbor_ips(max_hosts=64) if ip not in chromecast_ips]
                if arp_ips:
                    def _probe_cc(cand_ip: str) -> Optional[Dict[str, Any]]:
                        if not fmod.probe_tcp_port(cand_ip, 8009, timeout=0.28):
                            return None
                        e_name, e_model = _fetch_chromecast_eureka_info(cand_ip, timeout=0.6)
                        return {
                            "id": f"chromecast:{cand_ip}",
                            "name": e_name or f"Chromecast ({cand_ip})",
                            "model": f"{e_model or 'Chromecast'} • Google Cast",
                            "kind": "chromecast",
                            "ip": cand_ip,
                            "port": 8009,
                            "control_url": "",
                        }

                    with ThreadPoolExecutor(max_workers=min(20, len(arp_ips))) as pool:
                        for item in pool.map(_probe_cc, arp_ips):
                            if item is not None:
                                devices_by_id[item["id"]] = item
                                chromecast_ips.add(item["ip"])
                                seen_ips.add(item["ip"])
            except Exception:
                pass

            try:
                fire_cands = fmod.scan_firestick_candidates(existing_ips=seen_ips, saved_devices=saved_fire, timeout=0.35)
                for d in fire_cands:
                    devices_by_id[d["id"]] = d
            except Exception:
                pass

        kind_order = {"chromecast": 0, "dlna": 1, "firestick": 2}
        devices = list(devices_by_id.values())
        devices.sort(key=lambda d: (kind_order.get(str(d.get("kind") or ""), 3), str(d.get("name") or "").lower()))
        return {
            "ok": True,
            "lan_ip": lan_ip,
            "devices": devices,
            "active_session": self._active_session,
        }

    def prepare_stream(self, media: Dict[str, Any], target_ip: str = "") -> Dict[str, Any]:
        """Prepara gli URL LAN del relay per il contenuto attualmente in riproduzione."""
        playback_url = str(media.get("playback_url") or "").strip()
        embed_url = str(media.get("embed_url") or "").strip()
        stream_type = str(media.get("stream_type") or "hls").lower()
        if not playback_url and not embed_url:
            raise ValueError("Nessun flusso media attivo da trasmettere.")

        port = self._ensure_relay()
        lan_ip = _detect_lan_ip(target_ip)
        key = (playback_url, str(media.get("audio_url") or ""), embed_url, stream_type,
               str(media.get("referer") or ""), str(media.get("origin") or ""))
        with self._lock:
            sid = next((k for k, v in self._streams.items() if v.get("key") == key), "") or secrets.token_urlsafe(8)
        st_obj = {
            "key": key,
            "sid": sid,
            "source": str(media.get("source") or "scena"),
            "title": str(media.get("title") or "SCENA"),
            "stream_type": stream_type,
            "playback_url": playback_url,
            "audio_url": str(media.get("audio_url") or ""),
            "embed_url": embed_url,
            "is_live": bool(media.get("is_live", False)),
            "referer": str(media.get("referer") or ""),
            "origin": str(media.get("origin") or ""),
            "created_at": time.time(),
        }
        with self._lock:
            self._active_stream = st_obj
            self._streams.pop(sid, None)
            self._streams[sid] = st_obj
            in_use = str((self._active_session or {}).get("stream_url") or "")
            for old in list(self._streams)[:-8]:
                if f"/cast/{old}/" not in in_use:
                    del self._streams[old]

        base = f"http://{lan_ip}:{port}/cast/{sid}"
        stream_lan_url = f"{base}/stream.m3u8" if stream_type == "hls" else f"{base}/media"
        player_page_url = f"{base}/player"
        return {
            "ok": True,
            "sid": sid,
            "lan_ip": lan_ip,
            "relay_port": port,
            "stream_url": stream_lan_url,
            "player_page_url": player_page_url,
            "stream_type": stream_type,
        }

    def start_cast(self, device: Dict[str, Any], media: Dict[str, Any]) -> Dict[str, Any]:
        """Trasmette il contenuto attivo al dispositivo selezionato (Chromecast, DLNA TV, Firestick/Android TV, Kodi)."""
        if not isinstance(device, dict):
            raise ValueError("Dispositivo di destinazione non valido.")
        kind = str(device.get("kind") or "firestick").lower()
        ip = str(device.get("ip") or "").strip()
        default_port = 8009 if kind == "chromecast" else (5555 if kind == "firestick" else 80)
        port = int(device.get("port") or default_port)
        name = str(device.get("name") or ip or "TV")
        ctrl_url = str(device.get("control_url") or "").strip()

        if kind == "dlna":
            return self._start_dlna(device, media)
        with self._lock:
            prev = self._active_session
        if isinstance(prev, dict) and prev.get("kind") == "dlna":
            self.stop_cast()

        from .cast import youtube_cc

        vid = youtube_cc.video_id(media)
        if kind == "chromecast" and vid:
            if not ip:
                raise ValueError("Indirizzo IP Chromecast mancante.")
            cast_log(f"START youtube su Chromecast video={vid} ip={ip}")
            try:
                res = youtube_cc.launch(ip, port, vid)
            except Exception as exc:
                cast_log(f"YouTube su Chromecast fallito: {exc}")
                _chromecast_stop(ip, port)
                raise
            session = {
                "active": True, "kind": "chromecast", "provider": "chromecast", "mode": "youtube",
                "device_name": name, "ip": ip, "port": port, **res, "started_at": time.time(),
                "player_label": "Chromecast (app YouTube)", "title": str(media.get("title") or "YouTube"),
                "source": "youtube", "stream_url": "", "player_page_url": "",
                "capabilities": self.providers.chromecast.capabilities.to_dict(),
            }
            with self._lock:
                self._active_session = session
            self._remember_last_provider("chromecast")
            _notify_android("castStarted", name)
            return {"ok": True, "session": session}

        prep = self.prepare_stream(media, target_ip=ip)
        stream_url = prep["stream_url"]
        player_page_url = prep["player_page_url"]
        st_type = prep["stream_type"]
        title = str(media.get("title") or "SCENA")
        mime = "application/x-mpegurl" if st_type == "hls" else "video/mp4"
        cast_log(
            f"START kind={kind} device={name} ip={ip} port={port} ctrl={ctrl_url} "
            f"lan_ip_scelto={prep.get('lan_ip')} stream_url={stream_url} mime={mime} "
            f"stream_type={st_type} is_live={media.get('is_live')} playback_url={str(media.get('playback_url') or '')[:200]}"
        )

        if kind == "chromecast":
            if not ip:
                raise ValueError("Indirizzo IP Chromecast mancante.")
            if st_type == "embed":
                raise ValueError(
                    "Questo video YouTube è in modalità Embed iframe e non può essere inviato via CastV2 diretto."
                )
            local = f"http://127.0.0.1:{prep['relay_port']}/cast/{prep['sid']}/stream.m3u8"
            fmp4 = st_type == "hls" and _hls_is_fmp4(local)
            self._relay_hits.pop(ip, None)
            self._relay_last_error = ""
            try:
                cc_res = _chromecast_cast(
                ip=ip,
                port=port,
                stream_url=stream_url,
                title=title,
                mime_type=mime,
                is_live=bool(media.get("is_live", False)),
                fmp4=fmp4,
                )
            except Exception as exc:
                cast_log(f"Chromecast avvio fallito: {exc}")
                _chromecast_stop(ip, port)  # non lasciare la TV ferma sul logo Cast
                raise RuntimeError(f"{exc} {self.explain_failure(ip)}") from exc
            session = {
                "active": True,
                "kind": "chromecast",
                "mode": "castv2",
                "device_name": name,
                "ip": ip,
                "port": port,
                "session_id": cc_res.get("session_id", ""),
                "transport_id": cc_res.get("transport_id", ""),
                "player_label": "Chromecast (Google Cast)",
                "title": title,
                "source": str(media.get("source") or ""),
                "stream_url": stream_url,
                "player_page_url": player_page_url,
            }
        elif kind == "dlna":
            if not ctrl_url:
                raise ValueError("URL di controllo DLNA mancante per questa Smart TV.")
            if st_type == "embed":
                raise ValueError(
                    "Questo video YouTube è in modalità Embed iframe e non è supportato da DLNA diretto. "
                    "Apri il link TV nel browser della Smart TV oppure usa una Firestick/Android TV."
                )
            _dlna_cast(ctrl_url, stream_url, title, mime)
            threading.Thread(target=_dlna_poll_transport_info, args=(ctrl_url,), daemon=True).start()
            session = {
                "active": True,
                "kind": "dlna",
                "mode": "dlna",
                "device_name": name,
                "ip": ip,
                "port": port,
                "control_url": ctrl_url,
                "player_label": "Smart TV (DLNA)",
                "title": title,
                "source": str(media.get("source") or ""),
                "stream_url": stream_url,
                "player_page_url": player_page_url,
            }
        else:
            fmod = self._ensure_firestick_mod()
            # Per YouTube split/embed su Firestick usa la pagina player Silk/Chrome che gestisce audio+video
            launch_stream = player_page_url if st_type in ("split", "embed") else stream_url
            res = fmod.cast_to_firestick(
                ip=ip,
                port=port,
                stream_url=launch_stream,
                player_page_url=player_page_url,
                content_type=mime,
                title=title,
                key_path=self._adb_key_path,
            )
            session = {
                "active": True,
                "kind": "firestick",
                "mode": res.get("mode", "adb"),
                "device_name": name,
                "ip": ip,
                "port": res.get("port", port),
                "package": res.get("package", ""),
                "player_label": res.get("label", "Fire TV"),
                "title": title,
                "source": str(media.get("source") or ""),
                "stream_url": stream_url,
                "player_page_url": player_page_url,
            }

        session.setdefault("provider", "chromecast" if kind == "chromecast" else "firestick")
        session["started_at"] = time.time()
        if kind == "chromecast":
            session["capabilities"] = self.providers.chromecast.capabilities.to_dict()
        else:
            from .cast.firestick_ctl import capabilities

            session["capabilities"] = capabilities(session)
        with self._lock:
            self._active_session = session
        self._remember_last_provider(session["provider"])
        _notify_android("castStarted", name)
        return {"ok": True, "session": session}

    def _start_dlna(self, device: Dict[str, Any], media: Dict[str, Any]) -> Dict[str, Any]:
        """TV DLNA: SOAP + relay sull'IP della sottorete della TV + verifica PLAYING."""
        dl = self.providers.dlna
        if not dl.is_enabled():
            raise ValueError("Il provider TV (DLNA) e' disattivato: abilitalo in Impostazioni > Trasmissione.")
        if str(media.get("stream_type") or "").lower() == "embed":
            raise ValueError(
                "Questo video YouTube è in modalità Embed iframe e non è supportato da DLNA diretto. "
                "Apri il link TV nel browser della Smart TV oppure usa una Firestick/Android TV."
            )
        with self._lock:
            prev = self._active_session
        if isinstance(prev, dict) and str(prev.get("kind") or "") != "dlna":
            try:
                self.stop_cast()
            except Exception:
                pass
        cast_log(f"START dlna device={device.get('name')} ip={device.get('ip')} ctrl={device.get('control_url')}")
        try:
            dl.connect(device)
            dl.load(media)
        except Exception:
            with self._lock:
                self._active_session = None
            raise
        session = dl.session_info(media)
        session["started_at"] = time.time()
        with self._lock:
            self._active_session = session
        self._remember_last_provider("dlna")
        return {"ok": True, "session": session, "state": dl.get_state()}

    def explain_failure(self, ip: str) -> str:
        if ip not in self._relay_hits:
            return ("La TV non ha mai contattato il PC: consenti SCENA nel firewall di Windows (reti private) "
                    "e controlla che PC e TV siano sulla stessa rete (senza VPN).")
        return f"La TV raggiunge il PC ma non riesce a riprodurre: {self._relay_last_error or 'formato non supportato'}."

    def control_cast(self, action: str, position_sec: Optional[float] = None, value: Optional[float] = None) -> Dict[str, Any]:
        """Controlli remoti sul provider della sessione attiva."""
        a = str(action or "").strip().lower()
        with self._lock:
            sess = self._active_session
        prov = self.providers.get(str(sess.get("kind") or "")) if isinstance(sess, dict) else None
        if prov is None:
            return {"ok": True, "handled": False, "action": a}
        from .cast.provider import NotSupported

        try:
            return prov.control(a, position_sec if a == "seek" else value)
        except NotSupported as exc:
            return {"ok": True, "handled": False, "action": a, "message": str(exc)}

    def stop_cast(self) -> Dict[str, Any]:
        with self._lock:
            sess = self._active_session
            self._active_session = None
        if isinstance(sess, dict):
            if sess.get("kind") == "chromecast":
                _chromecast_stop(
                    str(sess.get("ip") or ""),
                    int(sess.get("port") or 8009),
                    str(sess.get("session_id") or ""),
                )
            elif sess.get("kind") == "dlna":
                try:
                    self.providers.dlna.stop()
                except Exception as exc:
                    cast_log(f"DLNA stop errore: {exc}")
            else:
                try:
                    fmod = self._ensure_firestick_mod()
                    fmod.stop_firestick_cast(sess, key_path=self._adb_key_path)
                except Exception:
                    pass
        # TV DLNA ancora in caricamento (sessione non ancora registrata): va fermata comunque
        reg = self._registry
        if reg is not None and reg.dlna.get_state().get("status") not in ("idle", None):
            try:
                reg.dlna.stop()
            except Exception:
                pass
        _notify_android("castStopped")
        return {"ok": True, "session": None}

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            sess = self._active_session
            st = self._active_stream
        provider_state: Optional[Dict[str, Any]] = None
        reg = self._registry
        if isinstance(sess, dict):
            reg = self.providers
            provider_state = reg.get(str(sess.get("kind") or "")).get_state()
            if provider_state.get("status") == "idle":
                # la TV ha fermato la riproduzione: la sessione non e' piu' attiva
                with self._lock:
                    if self._active_session is sess:
                        self._active_session = None
                sess = None
                _notify_android("castStopped")
        return {
            "ok": True,
            "lan_ip": _detect_lan_ip(),
            "relay_port": self._relay_port,
            "session": sess,
            "prepared": bool(st),
            "provider_state": provider_state,
        }

    def shutdown(self) -> None:
        try:
            self.stop_cast()
        except Exception:
            pass
        if self._registry is not None:
            self._registry.shutdown()
        with self._lock:
            srv = self._relay_server
            self._relay_server = None
            self._relay_port = 0
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
