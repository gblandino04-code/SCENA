"""Local HTTP + SSE backend service for VAZN sports data & admin mapping overrides."""

from __future__ import annotations

import json
import queue
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional

from sports_data.registry import ProviderRegistry


class _DaemonThreadingServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class LocalSportsBackendServer:
    """Server-side polling + SSE push + REST API for sports data, mappings, and flags."""

    def __init__(
        self,
        registry: ProviderRegistry,
        host: str = "127.0.0.1",
        port: int = 0,
        config_saver: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.registry = registry
        self.host = host
        self.config_saver = config_saver
        self._lock = threading.Lock()
        self._subscriptions: Dict[int, Dict[str, Any]] = {}
        self._sse_clients: Dict[int, List[queue.Queue]] = {}
        self._last_hashes: Dict[int, str] = {}
        self._running = False
        self.server: Optional[_DaemonThreadingServer] = None
        self.port = port
        self._poll_thread: Optional[threading.Thread] = None

    def start(self) -> int:
        if self._running and self.server is not None:
            return self.port

        backend = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send_json(self, code: int, payload: Any) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _read_json_body(self) -> Dict[str, Any]:
                ln = int(self.headers.get("Content-Length") or 0)
                if ln <= 0:
                    return {}
                raw = self.rfile.read(ln)
                return json.loads(raw.decode("utf-8"))

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/") or "/"
                qs = urllib.parse.parse_qs(parsed.query)

                if path == "/api/v1/health":
                    self._send_json(200, {"ok": True, "health": backend.registry.health_status()})
                    return

                if path == "/api/v1/admin/mappings":
                    self._send_json(200, {"mappings": backend.registry.mapping_store.list_all()})
                    return

                if path == "/api/v1/admin/config":
                    self._send_json(200, {"providers": backend.registry.config.get("providers") or {}})
                    return

                if path.startswith("/api/v1/match/") and path.endswith("/snapshot"):
                    parts = path.split("/")
                    try:
                        mid = int(parts[4])
                    except Exception:
                        self._send_json(400, {"error": "Invalid match id"})
                        return
                    ref = backend.get_match_ref(mid) or {
                        "match_id": mid,
                        "sport_type": int((qs.get("sport_type") or [1])[0]),
                    }
                    force = (qs.get("force") or ["0"])[0] == "1"
                    snap = backend.registry.fetch_match_snapshot(ref, force=force)
                    self._send_json(200, snap)
                    return

                if path.startswith("/sse/match/"):
                    try:
                        mid = int(path.rsplit("/", 1)[-1])
                    except Exception:
                        self._send_json(400, {"error": "Invalid match id"})
                        return

                    if not backend.get_match_ref(mid) and "sport_type" in qs:
                        backend.subscribe_match({
                            "match_id": mid,
                            "sport_type": int(qs["sport_type"][0]),
                        })

                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()

                    q: queue.Queue = backend.add_sse_client(mid)
                    try:
                        ref = backend.get_match_ref(mid)
                        if ref:
                            initial = backend.registry.fetch_match_snapshot(ref, force=False)
                            msg = f"event: snapshot\ndata: {json.dumps(initial, ensure_ascii=False)}\n\n".encode("utf-8")
                            self.wfile.write(msg)
                            self.wfile.flush()
                        while backend._running:
                            try:
                                event_name, payload = q.get(timeout=12.0)
                                frame = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                                self.wfile.write(frame)
                                self.wfile.flush()
                            except queue.Empty:
                                self.wfile.write(b": heartbeat\n\n")
                                self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        pass
                    finally:
                        backend.remove_sse_client(mid, q)
                    return

                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/")
                try:
                    body = self._read_json_body()
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                    return

                if path == "/api/v1/match/subscribe":
                    mid = body.get("match_id")
                    if not mid:
                        self._send_json(400, {"error": "match_id required"})
                        return
                    backend.subscribe_match(body)
                    self._send_json(200, {"ok": True, "match_id": mid})
                    return

                if path == "/api/v1/admin/mappings":
                    app_mid = body.get("match_id")
                    pname = body.get("provider_name")
                    pmid = body.get("provider_match_id")
                    if not app_mid or not pname or not pmid:
                        self._send_json(400, {"error": "match_id, provider_name, provider_match_id required"})
                        return
                    rec = backend.registry.mapping_store.set_mapping(
                        app_mid, pname, pmid, confidence=1.0, manual_override=True, note=body.get("note", "")
                    )
                    backend.registry.cache.invalidate_prefix(f"snap:{app_mid}")
                    self._send_json(200, {"ok": True, "mapping": rec})
                    return

                if path == "/api/v1/admin/config":
                    cfg = dict(backend.registry.config)
                    prov_cfg = dict(cfg.get("providers") or {})
                    if "allow_unofficial" in body:
                        prov_cfg["allow_unofficial"] = bool(body["allow_unofficial"])
                    if isinstance(body.get("enabled"), dict):
                        en = dict(prov_cfg.get("enabled") or {})
                        for k, v in body["enabled"].items():
                            en[str(k)] = bool(v)
                        prov_cfg["enabled"] = en
                    cfg["providers"] = prov_cfg
                    backend.registry.apply_config(cfg)
                    if backend.config_saver:
                        backend.config_saver(cfg)
                    self._send_json(200, {"ok": True, "health": backend.registry.health_status()})
                    return

                self._send_json(404, {"error": "Not found"})

            def do_DELETE(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/")
                if path == "/api/v1/admin/mappings":
                    qs = urllib.parse.parse_qs(parsed.query)
                    mid = (qs.get("match_id") or [None])[0]
                    pname = (qs.get("provider_name") or [None])[0]
                    if not mid:
                        self._send_json(400, {"error": "match_id required"})
                        return
                    removed = backend.registry.mapping_store.delete_mapping(mid, pname)
                    backend.registry.cache.invalidate_prefix(f"snap:{mid}")
                    self._send_json(200, {"ok": removed})
                    return
                self._send_json(404, {"error": "Not found"})

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = _DaemonThreadingServer((self.host, self.port), Handler)
        self.port = self.server.server_address[1]
        self._running = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()
        return self.port

    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def subscribe_match(self, match_ref: Dict[str, Any]) -> None:
        mid = int(match_ref["match_id"])
        with self._lock:
            self._subscriptions[mid] = dict(match_ref)

    def get_match_ref(self, match_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            ref = self._subscriptions.get(int(match_id))
            return dict(ref) if ref else None

    def add_sse_client(self, match_id: int) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=32)
        with self._lock:
            self._sse_clients.setdefault(int(match_id), []).append(q)
        return q

    def remove_sse_client(self, match_id: int, q: queue.Queue) -> None:
        with self._lock:
            lst = self._sse_clients.get(int(match_id)) or []
            if q in lst:
                lst.remove(q)

    def _broadcast_sse(self, match_id: int, event_name: str, payload: Any) -> None:
        with self._lock:
            clients = list(self._sse_clients.get(int(match_id)) or [])
        for q in clients:
            try:
                q.put_nowait((event_name, payload))
            except queue.Full:
                pass

    def _poll_loop(self) -> None:
        last_polled: Dict[int, float] = {}
        while self._running:
            time.sleep(1.0)
            with self._lock:
                items = [(mid, dict(ref)) for mid, ref in self._subscriptions.items() if self._sse_clients.get(mid)]
            now = time.time()
            for mid, ref in items:
                if ref.get("is_finished") and mid in self._last_hashes:
                    continue
                interval = float(ref.get("poll_interval_sec") or (8.0 if ref.get("is_live") else 15.0))
                if (now - last_polled.get(mid, 0.0)) < interval:
                    continue
                last_polled[mid] = now
                try:
                    snap = self.registry.fetch_match_snapshot(ref, force=True)
                    digest = json.dumps(
                        {"events": snap["events"], "stats": snap["stats"], "lineups": snap["lineups"]},
                        sort_keys=True,
                        ensure_ascii=False,
                    )
                    if digest != self._last_hashes.get(mid):
                        self._last_hashes[mid] = digest
                        self._broadcast_sse(mid, "snapshot", snap)
                except Exception:
                    pass

    def shutdown(self) -> None:
        self._running = False
        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            self.server = None
