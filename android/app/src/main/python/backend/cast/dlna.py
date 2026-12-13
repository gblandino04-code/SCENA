"""DlnaProvider: trasmissione verso smart TV UPnP AV / DLNA (Samsung, LG, Sony, ...)."""

from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

from ..config import DATA_DIR, load_local_config, save_local_config
from . import netutil
from .dlna_relay import DlnaRelay, protocol_info, resolve_upstream
from .dlna_upnp import (
    AVT,
    RCS,
    DlnaError,
    fetch_description,
    format_hms,
    parse_hms,
    probe_unicast,
    soap_call,
    ssdp_search,
)
from .provider import Capabilities, CastError, CastProvider, NotSupported, make_state

HLS_MIMES = ("application/vnd.apple.mpegurl", "application/x-mpegurl")
TS_MIMES = ("video/mpeg", "video/mp2t")
MP4_MIMES = ("video/mp4",)


def _log(msg: str) -> None:
    try:
        from ..cast_manager import cast_log

        cast_log(msg)
    except Exception:
        pass


def _android_hook(name: str, *args: Any) -> None:
    try:
        from java import jclass  # type: ignore

        getattr(jclass("com.scena.app.ScenaBackendService"), name)(*args)
    except Exception:
        pass


def build_didl(title: str, url: str, mime: str, seekable: bool, live: bool) -> str:
    return (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
        'xmlns:dlna="urn:schemas-dlna-org:metadata-1-0/">'
        '<item id="0" parentID="0" restricted="1">'
        f"<dc:title>{escape(title or 'SCENA')}</dc:title>"
        "<upnp:class>object.item.videoItem</upnp:class>"
        f'<res protocolInfo="{escape(protocol_info(mime, seekable, live), {chr(34): "&quot;"})}">{escape(url)}</res>'
        "</item></DIDL-Lite>"
    )


class DlnaProvider(CastProvider):
    id = "dlna"
    name = "TV (DLNA)"
    subtitle = "Samsung, LG, Sony e altre smart TV"
    capabilities = Capabilities(
        supportsPlay=True,
        supportsPause=True,
        supportsSeek=True,
        supportsVolume=True,
        supportsMute=True,
        supportsStop=True,
        supportsState=True,
    )

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._relay = DlnaRelay()
        self._dev: Optional[Dict[str, Any]] = None
        self._sid = ""
        self._gen = 0
        self._live = False
        self._state: Dict[str, Any] = make_state("idle")
        self._prefs_path = DATA_DIR / "cast_dlna_prefs.json"

    # ------------------------------------------------------------ config
    def _cfg(self) -> Dict[str, Any]:
        try:
            return load_local_config()
        except Exception:
            return {}

    def _flow_mode(self) -> str:
        m = str(self._cfg().get("cast_dlna_flow_mode") or "auto").lower()
        return m if m in ("auto", "direct", "proxy", "ts") else "auto"

    def _start_timeout(self) -> float:
        try:
            v = float(self._cfg().get("cast_dlna_start_timeout_sec") or 8)
        except Exception:
            v = 8.0
        return max(3.0, min(30.0, v))

    def _load_prefs(self) -> Dict[str, Any]:
        try:
            return json.loads(self._prefs_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _remember(self, dev: Dict[str, Any], mode: str, mime: str) -> None:
        try:
            prefs = self._load_prefs()
            prefs[str(dev.get("udn") or dev.get("ip"))] = {"mode": mode, "mime": mime}
            self._prefs_path.parent.mkdir(parents=True, exist_ok=True)
            self._prefs_path.write_text(json.dumps(prefs), encoding="utf-8")
        except Exception:
            pass

    # ------------------------------------------------------------ discovery
    MANUAL_KEY = "cast_dlna_manual_devices"  # separata: il motore Chromecast/Firestick non la vede

    def _saved_manual(self) -> List[Dict[str, Any]]:
        raw = self._cfg().get(self.MANUAL_KEY)
        if not isinstance(raw, list):
            return []
        return [d for d in raw if isinstance(d, dict) and d.get("ip")]

    def _search_timeout(self) -> float:
        try:
            v = float(self._cfg().get("cast_search_timeout_sec") or 3)
        except Exception:
            v = 3.0
        return max(2.0, min(10.0, v))

    def _to_device(self, desc: Dict[str, Any], manual: bool = False, via: str = "") -> Dict[str, Any]:
        ip = str(desc.get("ip") or "")
        label = " ".join(x for x in (desc.get("manufacturer"), desc.get("model")) if x)
        return {
            "id": f"dlna:{desc.get('udn') or ip}",
            "kind": "dlna",
            "name": desc.get("name") or f"TV ({ip})",
            "model": f"{label or 'Smart TV'} • DLNA",
            "ip": ip,
            "port": int(desc.get("port") or 80),
            "control_url": desc.get("control_url", ""),
            "rendering_control_url": desc.get("rendering_control_url", ""),
            "location": desc.get("location", ""),
            "udn": desc.get("udn", ""),
            "manual": manual,
            "via_iface": via,
        }

    def discover_devices(self, timeout: float = 0.0) -> List[Dict[str, Any]]:
        timeout = float(timeout or 0) or self._search_timeout()
        ifaces = netutil.get_interfaces()
        cands = netutil.candidate_interfaces(ifaces)
        _log(f"DLNA discover: interfacce={ifaces} candidate={[(c['name'], c['ip'], c['prefix']) for c in cands]}")
        by_key: Dict[str, Dict[str, Any]] = {}
        if cands:
            found = ssdp_search(cands, timeout=timeout)
            from concurrent.futures import ThreadPoolExecutor

            locs = list(found.keys())[:24]
            if locs:
                with ThreadPoolExecutor(max_workers=min(8, len(locs))) as pool:
                    for loc, desc in zip(locs, pool.map(lambda u: fetch_description(u, 2.5), locs)):
                        if desc:
                            dev = self._to_device(desc, via=found[loc].get("via_iface", ""))
                            by_key[dev["udn"] or dev["location"]] = dev
        else:
            _log("DLNA discover: nessuna interfaccia IPv4 privata non mobile (solo IP manuale possibile)")
        manual = self._saved_manual()
        if manual:
            from concurrent.futures import ThreadPoolExecutor

            unicast_search = bool(self._cfg().get("cast_dlna_unicast_search", True))

            def _probe(m: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
                ip = str(m["ip"])
                local = netutil.choose_local_ip(ip, ifaces) if unicast_search else None
                return m, probe_unicast(ip, local["ip"] if local else "", str(m.get("location") or ""))

            with ThreadPoolExecutor(max_workers=min(4, len(manual))) as pool:
                for m, desc in pool.map(_probe, manual):
                    ip = str(m["ip"])
                    if desc:
                        dev = self._to_device(desc, manual=True)
                        if str(m.get("name") or "").strip():
                            dev["name"] = str(m["name"]).strip()
                    else:
                        dev = {**m, "id": str(m.get("id") or f"dlna:{ip}"), "kind": "dlna", "manual": True, "unreachable": True}
                    by_key[dev.get("udn") or dev.get("location") or f"manual:{ip}"] = dev
        # dedup per IP+UDN (stessa TV vista via SSDP e manuale)
        seen_ip: Dict[str, Dict[str, Any]] = {}
        for dev in by_key.values():
            cur = seen_ip.get(str(dev.get("ip")))
            if cur is None or (cur.get("unreachable") and not dev.get("unreachable")):
                seen_ip[str(dev.get("ip"))] = dev
        devices = list(seen_ip.values())
        devices.sort(key=lambda d: str(d.get("name") or "").lower())
        _log(f"DLNA discover: {len(devices)} dispositivi: {[(d.get('name'), d.get('ip')) for d in devices]}")
        return devices

    def add_manual(self, ip: str, name: str = "") -> Dict[str, Any]:
        clean = str(ip or "").strip()
        if not clean:
            raise CastError("Inserisci l'indirizzo IP della TV (es. 192.168.43.20).", retryable=False)
        local = netutil.choose_local_ip(clean)
        desc = probe_unicast(clean, local["ip"] if local else "")
        if not desc:
            raise CastError(
                f"Nessuna risposta UPnP/DLNA da {clean}. Controlla che la TV sia accesa, sulla stessa rete "
                "(o hotspot) e che il controllo da dispositivi esterni sia abilitato.",
                code="DLNA_PROBE_FAILED",
            )
        dev = self._to_device(desc, manual=True)
        if name.strip():
            dev["name"] = name.strip()
        cfg = load_local_config()
        devs = [d for d in (cfg.get(self.MANUAL_KEY) or []) if isinstance(d, dict) and d.get("ip") != clean]
        devs.insert(0, dev)
        cfg[self.MANUAL_KEY] = devs[:16]
        save_local_config(cfg)
        return dev

    def remove_manual(self, ip: str) -> List[Dict[str, Any]]:
        clean = str(ip or "").strip()
        cfg = load_local_config()
        devs = [d for d in (cfg.get(self.MANUAL_KEY) or []) if isinstance(d, dict) and d.get("ip") != clean]
        cfg[self.MANUAL_KEY] = devs
        save_local_config(cfg)
        return devs

    def test_device(self, ip: str) -> Dict[str, Any]:
        """'Prova connessione' dalle impostazioni: sonda UPnP + stato del player della TV."""
        clean = str(ip or "").strip()
        if not clean:
            raise CastError("Indirizzo IP mancante.", retryable=False)
        local = netutil.choose_local_ip(clean)
        desc = probe_unicast(clean, local["ip"] if local else "")
        if not desc:
            raise CastError(
                f"Nessuna risposta UPnP/DLNA da {clean}. La TV e' accesa e sulla stessa rete (o hotspot)?",
                code="DLNA_PROBE_FAILED",
            )
        info: Dict[str, Any] = {
            "ok": True,
            "name": desc.get("name") or clean,
            "model": " ".join(x for x in (desc.get("manufacturer"), desc.get("model")) if x),
            "ip": clean,
            "local_ip": (local or {}).get("ip", ""),
            "has_volume": bool(desc.get("rendering_control_url")),
            "transport_state": "",
        }
        try:
            r = soap_call(str(desc["control_url"]), AVT, "GetTransportInfo", {"InstanceID": 0}, timeout=3.0)
            info["transport_state"] = r.get("CurrentTransportState", "")
        except CastError as exc:
            info["transport_error"] = str(exc)
        return info

    # ------------------------------------------------------------ connessione
    def connect(self, device: Dict[str, Any]) -> None:
        dev = dict(device or {})
        if not dev.get("control_url"):
            desc = None
            if dev.get("location"):
                desc = fetch_description(str(dev["location"]), 3.0)
            if not desc and dev.get("ip"):
                local = netutil.choose_local_ip(str(dev["ip"]))
                desc = probe_unicast(str(dev["ip"]), local["ip"] if local else "")
            if not desc:
                raise CastError("La TV non risponde: controlla che sia accesa e raggiungibile.", code="DLNA_UNREACHABLE")
            dev = {**dev, **self._to_device(desc, manual=bool(dev.get("manual")))}
        with self._lock:
            prev, active = self._dev, bool(self._sid)
        if active and prev and prev.get("control_url") != dev.get("control_url"):
            self._stop_current(quiet=True)
        with self._lock:
            self._dev = dev

    def current_device(self) -> Optional[Dict[str, Any]]:
        return self._dev

    def session_info(self, media: Dict[str, Any]) -> Dict[str, Any]:
        dev = self._dev or {}
        return {
            "active": True,
            "kind": "dlna",
            "mode": "dlna",
            "provider": "dlna",
            "device_id": str(dev.get("id") or ""),
            "device_name": str(dev.get("name") or dev.get("ip") or "TV"),
            "ip": str(dev.get("ip") or ""),
            "port": int(dev.get("port") or 80),
            "control_url": str(dev.get("control_url") or ""),
            "rendering_control_url": str(dev.get("rendering_control_url") or ""),
            "location": str(dev.get("location") or ""),
            "udn": str(dev.get("udn") or ""),
            "player_label": "Smart TV (DLNA)",
            "title": str(media.get("title") or "SCENA"),
            "source": str(media.get("source") or ""),
            "stream_url": "",
            "player_page_url": "",
            "capabilities": self.capabilities.to_dict(),
        }

    # ------------------------------------------------------------ load
    def _plan(self, is_hls: bool, upstream: str, dev: Dict[str, Any]) -> List[Tuple[str, str]]:
        """Sequenza (modalita', mime) da provare."""
        forced = self._flow_mode()
        loopback = (urllib.parse.urlsplit(upstream).hostname or "") in ("127.0.0.1", "localhost")
        if is_hls:
            order = ["direct", "proxy", "ts"]
        else:
            order = ["direct", "proxy"]
        if forced != "auto":
            order = [forced] if forced in order else ["proxy"]
        else:
            pref = self._load_prefs().get(str(dev.get("udn") or dev.get("ip")))
            if isinstance(pref, dict) and pref.get("mode") in order:
                order.remove(pref["mode"])
                order.insert(0, pref["mode"])
        plan: List[Tuple[str, str]] = []
        for mode in order:
            if mode == "direct" and loopback:
                continue
            if mode == "ts":
                mimes = TS_MIMES
            elif is_hls:
                mimes = HLS_MIMES
            else:
                mimes = MP4_MIMES
            for m in mimes:
                plan.append((mode, m))
        return plan

    def _set_state(self, status: str, message: str = "", **extra: Any) -> None:
        with self._lock:
            keep = {k: v for k, v in self._state.items() if k in ("device_name", "mode", "mime", "title")}
            keep.update(extra)
            self._state = make_state(status, message, **keep)

    def _url_for(self, mode: str, mime: str, upstream: str, is_hls: bool) -> str:
        if mode == "direct":
            return upstream
        if mode == "ts":
            return self._relay.url(self._sid, "stream.ts?" + urllib.parse.urlencode({"m": mime}))
        return self._relay.url(self._sid, "playlist.m3u8" if is_hls else "media")

    def _attempt(self, mode: str, mime: str, url: str, title: str, live: bool) -> None:
        dev = self._dev or {}
        ctl = str(dev["control_url"])
        seekable = (not live) and mode != "ts"
        didl = build_didl(title, url, mime, seekable, live)
        _log(f"DLNA tentativo: modalita'={mode} mime={mime} url={url} seekable={seekable}")
        try:
            soap_call(ctl, AVT, "Stop", {"InstanceID": 0}, timeout=2.5)
        except Exception:
            pass
        soap_call(ctl, AVT, "SetAVTransportURI", {"InstanceID": 0, "CurrentURI": url, "CurrentURIMetaData": didl}, timeout=7.0)
        soap_call(ctl, AVT, "Play", {"InstanceID": 0, "Speed": 1}, timeout=6.0)

    def _transport(self) -> Tuple[str, str]:
        r = soap_call(str(self._dev["control_url"]), AVT, "GetTransportInfo", {"InstanceID": 0}, timeout=3.0)
        return (r.get("CurrentTransportState", "").upper(), r.get("CurrentTransportStatus", "").upper())

    def _position(self) -> Tuple[float, float]:
        r = soap_call(str(self._dev["control_url"]), AVT, "GetPositionInfo", {"InstanceID": 0}, timeout=3.0)
        return (parse_hms(r.get("RelTime", "")), parse_hms(r.get("TrackDuration", "")))

    def _verify_playing(self, gen: int, timeout: float, live: bool) -> bool:
        """Play riuscito = GetTransportInfo PLAYING + posizione che avanza (live: PLAYING stabile 3s)."""
        end = time.time() + timeout
        playing_since = 0.0
        first_pos: Optional[float] = None
        while time.time() < end:
            if gen != self._gen:
                return False
            try:
                state, status = self._transport()
            except CastError:
                time.sleep(0.8)
                continue
            if status == "ERROR_OCCURRED":
                _log("DLNA verifica: TransportStatus=ERROR_OCCURRED")
                return False
            if state == "PLAYING":
                now = time.time()
                if not playing_since:
                    playing_since = now
                if live:
                    if now - playing_since >= 3.0:
                        _log("DLNA verifica: PLAYING stabile (live)")
                        return True
                else:
                    try:
                        pos, _dur = self._position()
                    except CastError:
                        pos = 0.0
                    if first_pos is None:
                        first_pos = pos
                    elif pos > first_pos + 0.5:
                        _log(f"DLNA verifica: PLAYING e posizione avanza ({first_pos:.1f}->{pos:.1f})")
                        return True
                    elif now - playing_since >= 6.0:
                        _log("DLNA verifica: PLAYING ma posizione ferma (considerato non riuscito)")
                        return False
            time.sleep(0.8)
        _log("DLNA verifica: timeout senza PLAYING")
        return False

    def load(self, media: Dict[str, Any]) -> Dict[str, Any]:
        dev = self._dev
        if not dev:
            raise CastError("Nessuna TV selezionata.", retryable=False)
        st_type = str(media.get("stream_type") or "hls").lower()
        if st_type == "embed":
            raise CastError(
                "Questo video è in modalità Embed e non è supportato dalla trasmissione DLNA.", retryable=False
            )
        if st_type == "split" and str(media.get("audio_url") or "").strip():
            raise CastError(
                "Questo video ha audio e video separati: la TV via DLNA lo riprodurrebbe senza audio. "
                "Scegli un'altra qualità oppure usa Firestick/Android TV.",
                retryable=False,
            )
        src = str(media.get("playback_url") or "").strip()
        if not src:
            raise CastError("Nessun flusso media attivo da trasmettere.", retryable=False)
        self._stop_current(quiet=True)
        local = netutil.choose_local_ip(str(dev.get("ip") or ""))
        if not local:
            raise CastError(
                "Il telefono non ha un'interfaccia di rete nella stessa rete della TV. Controlla che siano sullo "
                "stesso Wi-Fi o hotspot, oppure rimuovi e riaggiungi la TV per IP.",
                code="DLNA_NO_ROUTE",
            )
        upstream, _h = resolve_upstream(src, {})
        is_hls = st_type == "hls" or ".m3u8" in upstream.lower().split("?", 1)[0]
        live = bool(media.get("is_live"))
        title = str(media.get("title") or "SCENA")
        port = 0
        try:
            port = int(self._cfg().get("cast_dlna_port") or 0)
        except Exception:
            port = 0
        self._relay.ensure(local["ip"], port)
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._sid = secrets.token_urlsafe(8)
            self._live = live
        self._relay.register(
            self._sid,
            {
                "source_url": src,
                "referer": str(media.get("referer") or ""),
                "origin": str(media.get("origin") or ""),
                "is_live": live,
                "title": title,
            },
        )
        plan = self._plan(is_hls, upstream, dev)
        if not plan:
            raise CastError("Nessuna modalità di flusso disponibile per questo contenuto.", retryable=False)
        self._set_state("loading", "Invio alla TV…", device_name=str(dev.get("name") or ""), title=title)
        _android_hook("castStarted", str(dev.get("name") or "TV"))

        idx = 0
        last_err: Optional[Exception] = None
        while idx < len(plan):
            mode, mime = plan[idx]
            try:
                self._attempt(mode, mime, self._url_for(mode, mime, upstream, is_hls), title, live)
                self._set_state("loading", f"Avvio in corso ({mode})…", mode=mode, mime=mime)
                break
            except CastError as exc:
                last_err = exc
                _log(f"DLNA: {mode}/{mime} rifiutato dalla TV: {exc}")
                idx += 1
        if idx >= len(plan):
            msg = str(last_err) if last_err else "La TV ha rifiutato il contenuto."
            self._set_state("error", msg)
            self._release()
            raise last_err if isinstance(last_err, CastError) else CastError(msg)

        threading.Thread(
            target=self._finish_start, args=(gen, plan, idx, upstream, is_hls, title, live), daemon=True
        ).start()
        return self.get_state()

    def _finish_start(self, gen: int, plan: List[Tuple[str, str]], idx: int, upstream: str, is_hls: bool, title: str, live: bool) -> None:
        timeout = self._start_timeout()
        dev = self._dev or {}
        tried: List[str] = []
        while idx < len(plan) and gen == self._gen:
            mode, mime = plan[idx]
            tried.append(f"{mode}/{mime}")
            if self._verify_playing(gen, timeout, live):
                self._remember(dev, mode, mime)
                _log(f"DLNA: la TV accetta modalita'={mode} mime={mime}")
                self._set_state("playing", "", mode=mode, mime=mime)
                self._monitor(gen)
                return
            if gen != self._gen:
                return
            # fallback alla prossima modalità (se cambia solo il mime, riprova subito)
            idx += 1
            while idx < len(plan) and gen == self._gen:
                nmode, nmime = plan[idx]
                self._set_state("loading", f"Non parte in modalità {mode}: provo {nmode}…", mode=nmode, mime=nmime)
                try:
                    self._attempt(nmode, nmime, self._url_for(nmode, nmime, upstream, is_hls), title, live)
                    break
                except CastError as exc:
                    _log(f"DLNA: {nmode}/{nmime} rifiutato: {exc}")
                    idx += 1
        if gen == self._gen:
            self._set_state(
                "error",
                "La TV non riesce a riprodurre il flusso (provate: " + ", ".join(tried) + "). "
                "Controlla i log in Diagnostica trasmissione.",
            )
            self._stop_current(quiet=True, keep_state=True)

    def _monitor(self, gen: int) -> None:
        fails = 0
        while gen == self._gen:
            try:
                tstate, status = self._transport()
                pos, dur = self._position()
                vol = None
                try:
                    vol = self._get_volume()
                except Exception:
                    pass
                fails = 0
                mapped = {"PLAYING": "playing", "PAUSED_PLAYBACK": "paused", "TRANSITIONING": "loading"}.get(tstate)
                if mapped:
                    self._set_state(mapped, "", position_sec=pos, duration_sec=dur, volume=vol)
                elif tstate in ("STOPPED", "NO_MEDIA_PRESENT"):
                    _log(f"DLNA: la TV è passata a {tstate}")
                    self._set_state("idle", "La TV ha interrotto la riproduzione.")
                    self._stop_current(quiet=True, keep_state=True)
                    return
            except CastError as exc:
                fails += 1
                if fails >= 3:
                    self._set_state("error", f"TV non raggiungibile: {exc}")
                    self._stop_current(quiet=True, keep_state=True)
                    return
            time.sleep(2.0)

    # ------------------------------------------------------------ controlli
    def _ctl(self) -> str:
        if not self._dev:
            raise CastError("Nessuna TV collegata.", retryable=False)
        return str(self._dev["control_url"])

    def play(self) -> None:
        soap_call(self._ctl(), AVT, "Play", {"InstanceID": 0, "Speed": 1})

    def pause(self) -> None:
        soap_call(self._ctl(), AVT, "Pause", {"InstanceID": 0})

    def seek(self, position_sec: float) -> None:
        if self._live:
            raise NotSupported("Non si può cercare in una diretta.")
        soap_call(self._ctl(), AVT, "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": format_hms(position_sec)})

    def _rcs(self) -> str:
        url = str((self._dev or {}).get("rendering_control_url") or "")
        if not url:
            raise NotSupported("Questa TV non espone il controllo del volume.")
        return url

    def _get_volume(self) -> Optional[int]:
        r = soap_call(self._rcs(), RCS, "GetVolume", {"InstanceID": 0, "Channel": "Master"}, timeout=3.0)
        return int(r.get("CurrentVolume", "0") or 0)

    def set_volume(self, volume_pct: int) -> None:
        v = max(0, min(100, int(volume_pct)))
        soap_call(self._rcs(), RCS, "SetVolume", {"InstanceID": 0, "Channel": "Master", "DesiredVolume": v})

    def set_mute(self, muted: bool) -> None:
        soap_call(self._rcs(), RCS, "SetMute", {"InstanceID": 0, "Channel": "Master", "DesiredMute": 1 if muted else 0})

    def control(self, action: str, value: Optional[float] = None) -> Dict[str, Any]:
        a = str(action or "").lower()
        st = self.get_state()
        status = st.get("status")
        if a == "play":
            # Watch Party ripete 'play' ogni pochi secondi: su alcune TV un Play ripetuto riavvia il flusso.
            if status in ("playing", "loading"):
                return {"ok": True, "handled": True, "action": a, "skipped": True}
            self.play()
            self._set_state("playing", "", position_sec=st.get("position_sec"),
                            duration_sec=st.get("duration_sec"), volume=st.get("volume"))
        elif a == "pause":
            if status == "paused":
                return {"ok": True, "handled": True, "action": a, "skipped": True}
            self.pause()
            self._set_state("paused", "", position_sec=st.get("position_sec"),
                            duration_sec=st.get("duration_sec"), volume=st.get("volume"))
        elif a == "seek":
            if self._live:
                return {"ok": True, "handled": False, "action": a, "reason": "live"}
            target = float(value or 0)
            cur = st.get("position_sec")
            if isinstance(cur, (int, float)) and abs(float(cur) - target) < 2.5:
                return {"ok": True, "handled": True, "action": a, "skipped": True}
            self.seek(target)
        elif a == "volume":
            self.set_volume(int(value or 0))
        elif a in ("mute", "unmute"):
            self.set_mute(a == "mute")
        elif a == "stop":
            self.stop()
        else:
            raise NotSupported(f"Azione sconosciuta: {action}")
        return {"ok": True, "handled": True, "action": a}

    # ------------------------------------------------------------ stop / stato
    def _release(self) -> None:
        if self._sid:
            self._relay.unregister(self._sid)
        _android_hook("castStopped")

    def _stop_current(self, quiet: bool = False, keep_state: bool = False) -> None:
        with self._lock:
            self._gen += 1
            dev = self._dev
        if dev and dev.get("control_url"):
            try:
                soap_call(str(dev["control_url"]), AVT, "Stop", {"InstanceID": 0}, timeout=3.0)
            except Exception:
                if not quiet:
                    raise
        self._release()
        self._sid = ""
        if not keep_state:
            self._set_state("idle", "")

    def stop(self) -> None:
        self._stop_current(quiet=True)

    def disconnect(self) -> None:
        self.stop()
        self._dev = None

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def shutdown(self) -> None:
        try:
            self.stop()
        finally:
            self._relay.shutdown()
