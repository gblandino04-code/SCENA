"""Server HTTP locale per servire alla TV (DLNA) lo stream di SCENA.

Isolato dal relay legacy di CastManager (usato da Chromecast/Firestick, non toccato):
- ascolta SOLO sull'IP locale scelto nella sottorete della TV
- GET/HEAD, Range, Accept-Ranges, contentFeatures.dlna.org / transferMode.dlna.org
- live: niente Content-Length (chunked); Content-Length del sito originale mai inoltrato quando si riscrive
- modalita': proxy HLS (playlist riscritta), media progressivo, TS continuo (concatenazione segmenti)
"""

from __future__ import annotations

import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Iterator, List, Optional, Tuple

import requests

from .provider import CastError

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_DLNA_FLAGS = "01700000000000000000000000000000"


def _log(msg: str) -> None:
    try:
        from ..cast_manager import cast_log

        cast_log(msg)
    except Exception:
        pass


def dlna_op(seekable: bool, live: bool) -> str:
    return "01" if (seekable and not live) else "00"


def content_features(seekable: bool, live: bool) -> str:
    return f"DLNA.ORG_OP={dlna_op(seekable, live)};DLNA.ORG_CI=0;DLNA.ORG_FLAGS={_DLNA_FLAGS}"


def protocol_info(mime: str, seekable: bool, live: bool) -> str:
    return f"http-get:*:{mime}:{content_features(seekable, live)}"


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def resolve_upstream(raw_url: str, st: Dict[str, Any]) -> Tuple[str, Dict[str, str]]:
    """Se l'URL e' il proxy locale di SCENA (127.0.0.1) estrae l'URL reale e gli header."""
    u = str(raw_url or "").strip()
    hdrs = {"User-Agent": _UA}
    if st.get("referer"):
        hdrs["Referer"] = str(st["referer"])
    if st.get("origin"):
        hdrs["Origin"] = str(st["origin"])
    pu = urllib.parse.urlsplit(u)
    if pu.hostname in ("127.0.0.1", "localhost"):
        qs = urllib.parse.parse_qs(pu.query)
        if pu.path in ("/api/v1/proxy/hls", "/api/v1/proxy/media") and qs.get("url"):
            if qs.get("referer") and qs["referer"][0]:
                hdrs["Referer"] = qs["referer"][0]
            if qs.get("origin") and qs["origin"][0]:
                hdrs["Origin"] = qs["origin"][0]
            return qs["url"][0], hdrs
    return u, hdrs


# ---------------------------------------------------------------------------
# Parsing HLS e TS continuo
# ---------------------------------------------------------------------------
def parse_hls(text: str, base: str) -> Dict[str, Any]:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    out: Dict[str, Any] = {"master": False, "variants": [], "segments": [], "seq": 0, "end": False, "target": 6.0,
                           "map": False, "key": ""}
    if any(ln.startswith("#EXT-X-STREAM-INF") for ln in lines):
        out["master"] = True
        bw = 0
        for ln in lines:
            if ln.startswith("#EXT-X-STREAM-INF"):
                m = re.search(r"BANDWIDTH=(\d+)", ln)
                bw = int(m.group(1)) if m else 0
            elif not ln.startswith("#"):
                out["variants"].append((bw, urllib.parse.urljoin(base, ln)))
                bw = 0
        return out
    dur = 0.0
    for ln in lines:
        if ln.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                out["seq"] = int(ln.split(":", 1)[1])
            except Exception:
                pass
        elif ln.startswith("#EXT-X-TARGETDURATION:"):
            try:
                out["target"] = float(ln.split(":", 1)[1])
            except Exception:
                pass
        elif ln.startswith("#EXT-X-ENDLIST"):
            out["end"] = True
        elif ln.startswith("#EXT-X-MAP"):
            out["map"] = True
        elif ln.startswith("#EXT-X-KEY"):
            m = re.search(r"METHOD=([A-Z0-9-]+)", ln)
            if m and m.group(1) != "NONE":
                out["key"] = m.group(1)
        elif ln.startswith("#EXTINF:"):
            try:
                dur = float(ln.split(":", 1)[1].split(",", 1)[0])
            except Exception:
                dur = 0.0
        elif not ln.startswith("#"):
            out["segments"].append((urllib.parse.urljoin(base, ln), dur))
    return out


def ts_concat(st: Dict[str, Any], stop: threading.Event) -> Iterator[bytes]:
    """Concatena i segmenti MPEG-TS di una playlist HLS in un unico flusso, senza ricodifica."""
    src, hdrs = resolve_upstream(str(st.get("source_url") or ""), st)
    r = requests.get(src, headers=hdrs, timeout=15)
    r.raise_for_status()
    info = parse_hls(r.text, r.url or src)
    media_url = r.url or src
    if info["master"]:
        if not info["variants"]:
            raise CastError("Playlist HLS senza varianti.")
        info_variants = sorted(info["variants"], key=lambda v: v[0], reverse=True)
        media_url = info_variants[0][1]
        _log(f"TS continuo: variante scelta {media_url[:160]} (bandwidth {info_variants[0][0]})")
    last_seq = -1
    first = True
    while not stop.is_set():
        pr = requests.get(media_url, headers=hdrs, timeout=15)
        pr.raise_for_status()
        pl = parse_hls(pr.text, pr.url or media_url)
        if pl["map"] or pl["key"]:
            raise CastError("Questo flusso usa segmenti fMP4 o cifrati: non concatenabili in TS continuo.")
        segs = list(enumerate(pl["segments"], start=pl["seq"]))
        if first and not pl["end"]:
            segs = segs[-3:]  # live: parti vicino al bordo
        for seq, (seg_url, _dur) in segs:
            if stop.is_set():
                return
            if seq <= last_seq:
                continue
            sr = requests.get(seg_url, headers=hdrs, stream=True, timeout=25)
            try:
                sr.raise_for_status()
                for chunk in sr.iter_content(chunk_size=65536):
                    if stop.is_set():
                        return
                    if chunk:
                        if first:
                            _log(f"TS continuo: primo segmento {seg_url[:140]} byte0=0x{chunk[0]:02x} (atteso 0x47)")
                            first = False
                        yield chunk
            finally:
                sr.close()
            last_seq = seq
        if pl["end"]:
            return
        stop.wait(max(1.0, float(pl["target"]) / 2.0))


# ---------------------------------------------------------------------------
class DlnaRelay:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._server: Optional[_Server] = None
        self._ip = ""
        self._port = 0
        self._sessions: Dict[str, Dict[str, Any]] = {}

    @property
    def port(self) -> int:
        return self._port

    def register(self, sid: str, st: Dict[str, Any]) -> None:
        st.setdefault("stop", threading.Event())
        with self._lock:
            self._sessions[sid] = st

    def unregister(self, sid: str) -> None:
        with self._lock:
            st = self._sessions.pop(sid, None)
        if st and isinstance(st.get("stop"), threading.Event):
            st["stop"].set()

    def url(self, sid: str, path: str) -> str:
        return f"http://{self._ip}:{self._port}/dlna/{sid}/{path}"

    def ensure(self, local_ip: str, port: int = 0) -> int:
        with self._lock:
            if self._server is not None and self._ip == local_ip and (not port or port == self._port):
                return self._port
        self.shutdown_server()
        relay = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:
                pass

            # ------------- util risposta
            def _headers_common(self, mime: str, st: Dict[str, Any], seekable: bool) -> Dict[str, str]:
                live = bool(st.get("is_live"))
                return {
                    "Content-Type": mime,
                    "contentFeatures.dlna.org": content_features(seekable, live),
                    "transferMode.dlna.org": "Streaming",
                    "Accept-Ranges": "bytes" if (seekable and not live) else "none",
                    "Cache-Control": "no-store",
                    "Connection": "keep-alive",
                }

            def _start(self, status: int, headers: Dict[str, str], length: Optional[int], head: bool) -> bool:
                """Ritorna True se il body va inviato in chunked."""
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                chunked = False
                if length is not None:
                    self.send_header("Content-Length", str(length))
                elif not head:
                    self.send_header("Transfer-Encoding", "chunked")
                    chunked = True
                self.end_headers()
                try:
                    _log(f"RELAY risposta {status} {headers.get('Content-Type')} len={length if length is not None else 'chunked'} -> {self.client_address[0]}")
                except Exception:
                    pass
                return chunked

            def _write(self, data: bytes, chunked: bool) -> None:
                if chunked:
                    self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
                else:
                    self.wfile.write(data)

            def _end_chunked(self) -> None:
                self.wfile.write(b"0\r\n\r\n")

            def _simple(self, status: int, head: bool = False) -> None:
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            # ------------- dispatch
            def _handle(self, head: bool) -> None:
                try:
                    _log(
                        f"RELAY {'HEAD' if head else 'GET'} {self.path[:240]} da {self.client_address[0]} "
                        f"Range={self.headers.get('Range')} UA={self.headers.get('User-Agent')} "
                        f"getcontentFeatures={self.headers.get('getcontentFeatures.dlna.org')} "
                        f"TimeSeekRange={self.headers.get('TimeSeekRange.dlna.org')}"
                    )
                except Exception:
                    pass
                parsed = urllib.parse.urlsplit(self.path)
                parts = [p for p in parsed.path.split("/") if p]
                qs = urllib.parse.parse_qs(parsed.query)
                if len(parts) < 3 or parts[0] != "dlna":
                    return self._simple(404)
                with relay._lock:
                    st = relay._sessions.get(parts[1])
                if not st:
                    return self._simple(404)
                action = parts[2]
                base = f"http://{self.headers.get('Host') or (relay._ip + ':' + str(relay._port))}/dlna/{parts[1]}"
                try:
                    if action in ("playlist.m3u8", "hls"):
                        return self._hls(st, base, qs, head)
                    if action in ("seg", "media"):
                        return self._passthrough(st, qs, head, is_media=(action == "media"))
                    if action == "stream.ts":
                        return self._ts(st, qs, head)
                    return self._simple(404)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    _log(f"RELAY connessione chiusa dalla TV ({self.client_address[0]}) su {parsed.path}")
                except Exception as exc:
                    _log(f"RELAY errore su {parsed.path}: {exc}")
                    try:
                        self._simple(502)
                    except Exception:
                        pass

            def do_GET(self) -> None:
                self._handle(False)

            def do_HEAD(self) -> None:
                self._handle(True)

            # ------------- HLS riscritto (modalita' proxy)
            def _hls(self, st: Dict[str, Any], base: str, qs: Dict[str, List[str]], head: bool) -> None:
                from ..cast_manager import _rewrite_m3u8_lan

                raw = (qs.get("url") or [str(st.get("source_url") or "")])[0]
                upstream, hdrs = resolve_upstream(raw, st)
                if qs.get("referer") and qs["referer"][0]:
                    hdrs["Referer"] = qs["referer"][0]
                if qs.get("origin") and qs["origin"][0]:
                    hdrs["Origin"] = qs["origin"][0]
                r = requests.get(upstream, headers=hdrs, timeout=18)
                r.raise_for_status()
                if not r.text.lstrip().startswith("#EXTM3U"):
                    body = r.content  # contenuto non-playlist: nessun Content-Length originale, usiamo il nostro
                    self._start(200, self._headers_common(r.headers.get("Content-Type", "application/octet-stream"), st, False), len(body), head)
                    if not head:
                        self.wfile.write(body)
                    return

                def mk(abs_url: str, is_pl: bool) -> str:
                    sub = "hls" if is_pl else "seg"
                    return f"{base}/{sub}?" + urllib.parse.urlencode(
                        {"url": abs_url, "referer": hdrs.get("Referer", ""), "origin": hdrs.get("Origin", "")}
                    )

                body = _rewrite_m3u8_lan(r.text, r.url or upstream, mk).encode("utf-8")
                self._start(200, self._headers_common("application/vnd.apple.mpegurl", st, False), len(body), head)
                if not head:
                    self.wfile.write(body)

            # ------------- segmenti / media progressivo
            def _passthrough(self, st: Dict[str, Any], qs: Dict[str, List[str]], head: bool, is_media: bool) -> None:
                raw = (qs.get("url") or [str(st.get("source_url") or "")])[0] if not is_media else str(st.get("source_url") or "")
                upstream, hdrs = resolve_upstream(raw, st)
                if qs.get("referer") and qs["referer"][0]:
                    hdrs["Referer"] = qs["referer"][0]
                if qs.get("origin") and qs["origin"][0]:
                    hdrs["Origin"] = qs["origin"][0]
                live = bool(st.get("is_live"))
                rng = self.headers.get("Range")
                if rng and not live:
                    hdrs["Range"] = rng
                r = requests.get(upstream, headers=hdrs, stream=True, timeout=25)
                try:
                    ct = r.headers.get("Content-Type") or ("video/mp4" if is_media else "video/mp2t")
                    if is_media and not ct.lower().startswith("video/"):
                        ct = str(st.get("mime") or "video/mp4")
                    out = self._headers_common(ct, st, seekable=is_media)
                    length: Optional[int] = None
                    status = r.status_code
                    if status in (200, 206) and not live:
                        # contenuto non riscritto: il Content-Length originale e' valido
                        cl = r.headers.get("Content-Length")
                        length = int(cl) if cl and cl.isdigit() else None
                        if r.headers.get("Content-Range"):
                            out["Content-Range"] = r.headers["Content-Range"]
                    elif live and status == 206:
                        status = 200
                    chunked = self._start(status, out, length, head)
                    if head:
                        return
                    for chunk in r.iter_content(chunk_size=65536):
                        if chunk:
                            self._write(chunk, chunked)
                    if chunked:
                        self._end_chunked()
                finally:
                    r.close()

            # ------------- TS continuo
            def _ts(self, st: Dict[str, Any], qs: Dict[str, List[str]], head: bool) -> None:
                mime = (qs.get("m") or ["video/mp2t"])[0]
                out = self._headers_common(mime, st, seekable=False)
                if head:
                    self._start(200, out, None, True)
                    return
                chunked = self._start(200, out, None, False)
                for chunk in ts_concat(st, st["stop"]):
                    self._write(chunk, chunked)
                self._end_chunked()

        srv = _Server((local_ip, int(port or 0)), H)
        with self._lock:
            self._server = srv
            self._ip = local_ip
            self._port = int(srv.server_address[1])
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        _log(f"Relay DLNA in ascolto su {local_ip}:{self._port}")
        return self._port

    def shutdown_server(self) -> None:
        with self._lock:
            srv = self._server
            self._server = None
            self._port = 0
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass

    def shutdown(self) -> None:
        with self._lock:
            sids = list(self._sessions.keys())
        for sid in sids:
            self.unregister(sid)
        self.shutdown_server()
