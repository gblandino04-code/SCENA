"""Sistema di telemetria e diagnostica continuità Live centrato sull'utente.

Registra per ogni sessione Live:
- Canale, spettatori (iniziali/min/max/attuali), durata della live (`da Xh Ym Zs`);
- Verifica matematica di continuità al centesimo di secondo:
  `tempo_visione_atteso_senza_pause == tempo_riprodotto_fluido + tempo_perso_in_blocchi`
  (es. 30m 50.00s di visione senza pausa -> 30m 50.00s effettivamente riprodotti = 0 blocchi, 100.00%);
- Diagnosi automatica della causa radice di ogni eventuale blocco o anomalia:
  1) CONNESSIONE_PACKET_LOSS_O_BANDA (download segmenti lenti, throughput < bitrate, retry hedged TCP t2, HTTP 502, timeout playlist);
  2) TWITCH_AD_POD_O_CAMBIO_CDN (stitched-ad lato server IVS, failover tra proxy o bridge CloudFront Live-Edge);
  3) BUFFER_PLAYER_UNDERRUN (segmenti già pronti in RAM ma cache interna MPV/VLC scesa a 0s);
  4) LOGICA_WATCHDOG_O_MOTORE (riavvio soft watchdog, switch motore/qualità/Turbo, freeze decoder).
"""

import atexit
import datetime
import json
import os
import queue
import sys
import threading
import time
import urllib.parse

from . import _state

_DIAG_LOCK = threading.RLock()
_LOG_QUEUE = queue.SimpleQueue()
_WRITER_STARTED = False
_ACTIVE_SESSION = None
_PROXY_NET_STATS = {
    "seg_ok_count": 0,
    "seg_fail_count": 0,
    "seg_ram_hits": 0,
    "seg_hedged_t2_count": 0,
    "seg_slow_count": 0,
    "last_seg_kb": 0,
    "last_seg_dl_ms": 0.0,
    "last_seg_mbps": 0.0,
    "last_seg_err": "",
    "last_seg_err_mono": 0.0,
    "last_slow_mono": 0.0,
    "last_hedged_mono": 0.0,
    "mbps_samples": [],
    "playlist_ok_count": 0,
    "playlist_err_count": 0,
    "last_playlist_err": "",
    "last_playlist_err_mono": 0.0,
    "ad_pods_seen": 0,
    "last_ad_mono": 0.0,
    "source_switches": 0,
    "last_switch_mono": 0.0,
    "last_switch_desc": "",
    "active_host": "",
    "is_cf_live": False,
    "tail_end_pdt_ts": 0.0,
    "tail_end_pdt_mono": 0.0,
}
_LAST_APPLIED_PROFILE = None  # {"profile": dict, "channel": str, "mono": float}
_PROFILE_INHERIT_MAX_AGE_SEC = 20.0

_WORKSPACE_MIRROR_ROOT = r"d:\Progetti\Twixy Complete - Copia"
_MAX_LOG_BYTES = 8 * 1024 * 1024  # 8 MB per file con rotazione automatica .1


def _sanitize_url_host(url):
    s = str(url or "").strip()
    if not s:
        return ""
    try:
        p = urllib.parse.urlparse(s)
        host = p.netloc or ""
        path_segs = [seg for seg in (p.path or "").split("/") if seg]
        short_p = "/".join(path_segs[:2]) if path_segs else ""
        return f"{host}/{short_p}" if (host and short_p) else (host or short_p)
    except Exception:
        return ""


def _fmt_hms_precise(sec):
    s = max(0.0, float(sec or 0.0))
    hrs = int(s // 3600)
    rem = s - hrs * 3600
    mins = int(rem // 60)
    secs = rem - mins * 60
    if hrs > 0:
        return f"{hrs}h {mins:02d}m {secs:05.2f}s"
    return f"{mins:02d}m {secs:05.2f}s"


def _fmt_uptime_human(sec):
    if not sec or sec <= 0:
        return "n/d"
    tot = int(max(0, round(float(sec))))
    h, rem = divmod(tot, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m:02d}m {s:02d}s"
    return f"{m}m {s:02d}s"


def _now_iso_local():
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def get_live_diagnostics_log_dirs():
    """Restituisce le cartelle `logs/` in cui scrivere i log diagnostici:
    1) Cartella di configurazione attiva dell'istanza Twixy;
    2) `%APPDATA%\\Twixy\\logs` (per installazioni Windows);
    3) `d:\\Progetti\\Twixy Complete - Copia\\logs` se presente sulla macchina, per ispezione immediata."""
    dirs = []
    try:
        cfg_file = getattr(_state.core, "CONFIG_FILE", "") if _state.core is not None else ""
        if cfg_file:
            d0 = os.path.join(os.path.dirname(os.path.abspath(cfg_file)), "logs")
            dirs.append(d0)
    except Exception:
        pass
    try:
        appdata = os.environ.get("APPDATA") or ""
        if appdata and os.path.isdir(appdata):
            d_app = os.path.join(appdata, "Twixy", "logs")
            if os.path.normcase(d_app) not in {os.path.normcase(x) for x in dirs}:
                dirs.append(d_app)
    except Exception:
        pass
    try:
        if os.path.isdir(_WORKSPACE_MIRROR_ROOT):
            d_ws = os.path.join(_WORKSPACE_MIRROR_ROOT, "logs")
            if os.path.normcase(d_ws) not in {os.path.normcase(x) for x in dirs}:
                dirs.append(d_ws)
    except Exception:
        pass
    if not dirs:
        dirs.append(os.path.join(os.getcwd(), "logs"))
    return dirs


def _rotate_if_needed(filepath):
    try:
        if os.path.isfile(filepath) and os.path.getsize(filepath) >= _MAX_LOG_BYTES:
            bak = filepath + ".1"
            if os.path.isfile(bak):
                try:
                    os.remove(bak)
                except OSError:
                    pass
            os.replace(filepath, bak)
    except Exception:
        pass


def _write_record_sync(text_line, json_obj):
    json_line = json.dumps(json_obj, ensure_ascii=False)
    for d in get_live_diagnostics_log_dirs():
        try:
            os.makedirs(d, exist_ok=True)
            txt_p = os.path.join(d, "live_diagnostics.log")
            jsl_p = os.path.join(d, "live_diagnostics.jsonl")
            _rotate_if_needed(txt_p)
            _rotate_if_needed(jsl_p)
            if text_line:
                with open(txt_p, "a", encoding="utf-8") as ft:
                    ft.write(text_line.rstrip("\n") + "\n")
            with open(jsl_p, "a", encoding="utf-8") as fj:
                fj.write(json_line + "\n")
        except Exception:
            pass


def _ensure_writer_thread():
    global _WRITER_STARTED
    if _WRITER_STARTED:
        return
    with _DIAG_LOCK:
        if _WRITER_STARTED:
            return
        _WRITER_STARTED = True

        def _loop():
            while True:
                item = _LOG_QUEUE.get()
                if item is None:
                    break
                txt_ln, js_obj = item
                _write_record_sync(txt_ln, js_obj)

        t = threading.Thread(target=_loop, daemon=True, name="twixy_live_diag_writer")
        t.start()
        atexit.register(_on_process_exit)


def _fmt_int_it(val):
    try:
        return f"{int(val or 0):,}".replace(",", ".")
    except Exception:
        return "0"


def _emit_log(text_line, json_obj, sync=False):
    _ensure_writer_thread()
    if sync:
        while True:
            try:
                prev_txt, prev_js = _LOG_QUEUE.get_nowait()
            except queue.Empty:
                break
            if prev_js is not None:
                _write_record_sync(prev_txt, prev_js)
        _write_record_sync(text_line, json_obj)
    else:
        _LOG_QUEUE.put((text_line, json_obj))


def _reset_proxy_net_stats():
    _PROXY_NET_STATS.update({
        "seg_ok_count": 0,
        "seg_fail_count": 0,
        "seg_ram_hits": 0,
        "seg_hedged_t2_count": 0,
        "seg_slow_count": 0,
        "last_seg_kb": 0,
        "last_seg_dl_ms": 0.0,
        "last_seg_mbps": 0.0,
        "last_seg_err": "",
        "last_seg_err_mono": 0.0,
        "last_slow_mono": 0.0,
        "last_hedged_mono": 0.0,
        "mbps_samples": [],
        "playlist_ok_count": 0,
        "playlist_err_count": 0,
        "last_playlist_err": "",
        "last_playlist_err_mono": 0.0,
        "ad_pods_seen": 0,
        "last_ad_mono": 0.0,
        "source_switches": 0,
        "last_switch_mono": 0.0,
        "last_switch_desc": "",
        "active_host": "",
        "is_cf_live": False,
        "tail_end_pdt_ts": 0.0,
        "tail_end_pdt_mono": 0.0,
    })


def record_proxy_segment_event(url, size_bytes=0, elapsed_ms=0.0, hedged_t2=False, from_ram=False, ok=True, err_reason=""):
    """Chiamato da `ad_stripper_dvr.py` ad ogni download/servizio di segmento live per tracciare rete e packet loss."""
    now_m = time.monotonic()
    with _DIAG_LOCK:
        sess = _ACTIVE_SESSION
        if from_ram and ok:
            _PROXY_NET_STATS["seg_ram_hits"] += 1
            return
        if ok and size_bytes > 0:
            kb = int(round(size_bytes / 1024.0))
            dl_s = max(0.001, float(elapsed_ms) / 1000.0)
            mbps = round((size_bytes * 8.0) / (dl_s * 1_000_000.0), 2)
            _PROXY_NET_STATS["seg_ok_count"] += 1
            _PROXY_NET_STATS["last_seg_kb"] = kb
            _PROXY_NET_STATS["last_seg_dl_ms"] = round(float(elapsed_ms), 1)
            _PROXY_NET_STATS["last_seg_mbps"] = mbps
            samples = _PROXY_NET_STATS["mbps_samples"]
            samples.append(mbps)
            if len(samples) > 40:
                del samples[:-40]
            if hedged_t2:
                _PROXY_NET_STATS["seg_hedged_t2_count"] += 1
                _PROXY_NET_STATS["last_hedged_mono"] = now_m
            is_slow = float(elapsed_ms) >= 2200.0 and mbps < 12.0
            if is_slow:
                _PROXY_NET_STATS["seg_slow_count"] += 1
                _PROXY_NET_STATS["last_slow_mono"] = now_m
            if sess is not None and (hedged_t2 or is_slow):
                host = _sanitize_url_host(url)
                ts_s = _now_hms()
                tag = "HEDGED_PACKET_LOSS_RETRY" if hedged_t2 else "SLOW_SEGMENT_DOWNLOAD"
                msg = (
                    f"[{ts_s}] [NET_DIAG] ch={sess['channel']} | {tag} | seg={kb}KB in {elapsed_ms:.0f}ms "
                    f"({mbps:.1f} Mbps) | cdn={host}"
                )
                _emit_log(msg, {
                    "ts": _now_iso_local(),
                    "type": "NET_SEGMENT_DIAG",
                    "session_id": sess["session_id"],
                    "channel": sess["channel"],
                    "subtype": tag,
                    "seg_kb": kb,
                    "elapsed_ms": round(float(elapsed_ms), 1),
                    "mbps": mbps,
                    "hedged_t2": bool(hedged_t2),
                    "cdn": host,
                })
        elif not ok:
            _PROXY_NET_STATS["seg_fail_count"] += 1
            _PROXY_NET_STATS["last_seg_err"] = str(err_reason or "segment_fetch_failed")
            _PROXY_NET_STATS["last_seg_err_mono"] = now_m
            if hedged_t2:
                _PROXY_NET_STATS["seg_hedged_t2_count"] += 1
                _PROXY_NET_STATS["last_hedged_mono"] = now_m
            if sess is not None:
                host = _sanitize_url_host(url)
                msg = (
                    f"[{_now_hms()}] [NET_ERR] ch={sess['channel']} | SEGMENT_FETCH_FAILED ({err_reason or 'HTTP/Timeout'}) "
                    f"dopo {elapsed_ms:.0f}ms | cdn={host}"
                )
                _emit_log(msg, {
                    "ts": _now_iso_local(),
                    "type": "NET_SEGMENT_ERR",
                    "session_id": sess["session_id"],
                    "channel": sess["channel"],
                    "elapsed_ms": round(float(elapsed_ms), 1),
                    "hedged_t2": bool(hedged_t2),
                    "error": str(err_reason or "segment_fetch_failed"),
                    "cdn": host,
                })


def record_proxy_playlist_pdt(slot_id, tail_end_pdt_ts, is_cf_live=False):
    """Aggiorna il timestamp UTC (`#EXT-X-PROGRAM-DATE-TIME` + durata) della fine dell'ultimo segmento servito,
    per stimare `latency_sec` reale del player rispetto all'orologio."""
    if str(slot_id or "main") != "main":
        return
    try:
        ts_f = float(tail_end_pdt_ts or 0.0)
    except Exception:
        ts_f = 0.0
    if ts_f <= 1_000_000_000.0:
        return
    now_m = time.monotonic()
    with _DIAG_LOCK:
        _PROXY_NET_STATS["tail_end_pdt_ts"] = ts_f
        _PROXY_NET_STATS["tail_end_pdt_mono"] = now_m
        _PROXY_NET_STATS["is_cf_live"] = bool(is_cf_live)


def record_proxy_playlist_event(slot_id, active_url="", clean_count=0, had_ads=False, is_cf_live=False, switched_from="", bridge_cf=False, net_err="", ad_meta=None):
    """Traccia aggiornamenti manifest HLS, rilevamento ad-pod IVS, cambi sorgente e bridge CloudFront."""
    if str(slot_id or "main") != "main":
        return
    now_m = time.monotonic()
    host = _sanitize_url_host(active_url)
    with _DIAG_LOCK:
        sess = _ACTIVE_SESSION
        if host:
            _PROXY_NET_STATS["active_host"] = host
        _PROXY_NET_STATS["is_cf_live"] = bool(is_cf_live)
        if net_err:
            _PROXY_NET_STATS["playlist_err_count"] += 1
            _PROXY_NET_STATS["last_playlist_err"] = str(net_err)
            _PROXY_NET_STATS["last_playlist_err_mono"] = now_m
            if sess is not None:
                _emit_log(
                    f"[{_now_hms()}] [PLAYLIST_ERR] ch={sess['channel']} | {net_err} | cdn={host}",
                    {
                        "ts": _now_iso_local(),
                        "type": "PLAYLIST_ERR",
                        "session_id": sess["session_id"],
                        "channel": sess["channel"],
                        "error": str(net_err),
                        "cdn": host,
                    },
                )
            return

        _PROXY_NET_STATS["playlist_ok_count"] += 1
        if had_ads:
            meta_a = ad_meta if isinstance(ad_meta, dict) else {}
            m_seq = meta_a.get("media_sequence")
            ad_segs = int(meta_a.get("ad_segs") or 0)
            ad_dur = float(meta_a.get("ad_dur_sec") or 0.0)
            tail_ad = meta_a.get("tail_is_ad")
            pend_ad = meta_a.get("ad_pending_no_segs")
            if (now_m - float(_PROXY_NET_STATS["last_ad_mono"] or 0.0)) >= 4.0:
                _PROXY_NET_STATS["ad_pods_seen"] += 1
                if sess is not None:
                    seq_str = f", seq={m_seq}" if m_seq is not None else ""
                    dur_str = f", ad_segs={ad_segs} ({ad_dur:.1f}s)" if (ad_segs or ad_dur > 0) else ""
                    tail_str = f", tail_is_ad={tail_ad}" if tail_ad is not None else ""
                    if pend_ad:
                        tail_str += ", ad_annunciato_senza_segmenti=True"
                    _emit_log(
                        f"[{_now_hms()}] [AD_SHIELD] ch={sess['channel']} | Rilevato stitched-ad su {host} "
                        f"(clean_segs={clean_count}{seq_str}{dur_str}{tail_str})",
                        {
                            "ts": _now_iso_local(),
                            "type": "AD_DETECTED",
                            "session_id": sess["session_id"],
                            "channel": sess["channel"],
                            "clean_count": int(clean_count),
                            "media_sequence": m_seq,
                            "ad_segs": ad_segs,
                            "ad_dur_sec": round(ad_dur, 2),
                            "tail_is_ad": tail_ad,
                            "ad_pending_no_segs": pend_ad,
                            "cdn": host,
                        },
                    )
            _PROXY_NET_STATS["last_ad_mono"] = now_m

        if bridge_cf or (switched_from and switched_from != active_url):
            prev_h = _sanitize_url_host(switched_from)
            desc = f"{prev_h or 'init'} -> {host} ({'CloudFront Live-Edge' if is_cf_live else 'Live 2s'})"
            _PROXY_NET_STATS["source_switches"] += 1
            _PROXY_NET_STATS["last_switch_mono"] = now_m
            _PROXY_NET_STATS["last_switch_desc"] = desc
            if sess is not None:
                _emit_log(
                    f"[{_now_hms()}] [SOURCE_SWITCH] ch={sess['channel']} | {desc}",
                    {
                        "ts": _now_iso_local(),
                        "type": "SOURCE_SWITCH",
                        "session_id": sess["session_id"],
                        "channel": sess["channel"],
                        "from_cdn": prev_h,
                        "to_cdn": host,
                        "is_cf_live": bool(is_cf_live),
                        "bridge_cf": bool(bridge_cf),
                    },
                )


def _now_hms():
    return time.strftime("%H:%M:%S")


def _extract_live_meta(app, channel_hint="", stream_info=None):
    ch = str(channel_hint or getattr(app, "current_channel", "") or "").strip().lower()
    info = {}
    for pool in (
        getattr(app, "fav_data", None) or [],
        getattr(app, "followed_data", None) or [],
        getattr(app, "search_data", None) or [],
        getattr(app, "category_streams_data", None) or [],
    ):
        for it in pool:
            if isinstance(it, dict) and str(it.get("login") or "").strip().lower() == ch:
                info.update(it)
                break
        if info:
            break
    cur_si = stream_info if isinstance(stream_info, dict) else getattr(app, "current_stream_info", None)
    if isinstance(cur_si, dict):
        owner = str(cur_si.get("login") or cur_si.get("channel") or "").strip().lower()
        if not owner or owner == ch:
            for k, v in cur_si.items():
                if v not in (None, ""):
                    info[k] = v
    viewers = 0
    try:
        viewers = int(info.get("viewers") or 0)
    except Exception:
        viewers = 0
    started_ts = float(getattr(app, "_live_started_at", 0.0) or 0.0)
    uptime_sec = max(0.0, time.time() - started_ts) if started_ts > 1_000_000_000.0 else 0.0
    cfg = getattr(app, "config_data", None) or {}
    is_main = threading.current_thread() is threading.main_thread()

    def _safe_read_var(cached_attr, var_attr, fallback=""):
        val = str(getattr(app, cached_attr, "") or "").strip()
        if not val and is_main:
            var_obj = getattr(app, var_attr, None)
            if var_obj is not None:
                try:
                    val = str(var_obj.get() or "").strip()
                except Exception:
                    val = ""
        return val or str(fallback or "")

    # Mai chiamare Tk StringVar.get() da thread secondari (es. telemetry worker sotto _DIAG_LOCK):
    # su Windows/Tcl 8.6 provoca un deadlock AB-BA con il thread principale Tk durante channel_switch!
    eng_name = _safe_read_var("_cached_engine_str", "engine_var", cfg.get("player_engine", "VLC"))
    mode_name = _safe_read_var("_cached_mode_str", "mode_var", cfg.get("stream_mode", ""))
    qual_name = _safe_read_var("_cached_quality_str", "quality_var", "")
    turbo_lvl = int(cfg.get("turbo_zero_delay_level", 1 if cfg.get("turbo_zero_delay") else 0) or 0)
    return {
        "channel": ch,
        "display_name": str(info.get("display_name") or ch),
        "game": str(info.get("game") or ""),
        "title": str(info.get("title") or ""),
        "viewers": viewers,
        "started_ts": started_ts,
        "uptime_sec": uptime_sec,
        "engine": "MPV" if "MPV" in eng_name.upper() else "VLC",
        "turbo_level": turbo_lvl,
        "stream_mode": mode_name,
        "quality": qual_name or "Auto/Source",
    }


def _classify_stall_root_cause(now_m, player_diag):
    """Determina se un blocco dipende dalla connessione dell'utente, da un ad-pod/switch CDN di Twitch,
    da underrun del buffer player o da logica interna/watchdog."""
    seg_err_age = now_m - float(_PROXY_NET_STATS.get("last_seg_err_mono") or 0.0)
    pl_err_age = now_m - float(_PROXY_NET_STATS.get("last_playlist_err_mono") or 0.0)
    slow_age = now_m - float(_PROXY_NET_STATS.get("last_slow_mono") or 0.0)
    hedged_age = now_m - float(_PROXY_NET_STATS.get("last_hedged_mono") or 0.0)
    ad_age = now_m - float(_PROXY_NET_STATS.get("last_ad_mono") or 0.0)
    sw_age = now_m - float(_PROXY_NET_STATS.get("last_switch_mono") or 0.0)
    last_mbps = float(_PROXY_NET_STATS.get("last_seg_mbps") or 0.0)
    last_dl_ms = float(_PROXY_NET_STATS.get("last_seg_dl_ms") or 0.0)
    last_kb = int(_PROXY_NET_STATS.get("last_seg_kb") or 0)

    if seg_err_age <= 8.0:
        return (
            "CONNESSIONE_PACKET_LOSS_O_BANDA",
            f"Errore download segmento ({_PROXY_NET_STATS.get('last_seg_err')}) {seg_err_age:.1f}s fa",
        )
    if pl_err_age <= 8.0:
        return (
            "CONNESSIONE_PACKET_LOSS_O_BANDA",
            f"Timeout/errore playlist upstream ({_PROXY_NET_STATS.get('last_playlist_err')}) {pl_err_age:.1f}s fa",
        )
    if slow_age <= 9.0 or (hedged_age <= 7.0 and last_mbps < 9.5):
        return (
            "CONNESSIONE_PACKET_LOSS_O_BANDA",
            f"Rete lenta/packet-loss: ultimo seg {last_kb}KB in {last_dl_ms:.0f}ms ({last_mbps:.1f} Mbps, hedged_t2={_PROXY_NET_STATS['seg_hedged_t2_count']})",
        )
    if sw_age <= 8.0 or ad_age <= 8.0:
        return (
            "TWITCH_AD_POD_O_CAMBIO_CDN",
            f"Transizione anti-ad/sorgente ({_PROXY_NET_STATS.get('last_switch_desc') or 'ad-pod rilevato'})",
        )
    cache_s = player_diag.get("cache_sec")
    cache_txt = "n/d" if cache_s is None else f"{float(cache_s):.1f}s"
    paused_cache = player_diag.get("paused_for_cache")
    if paused_cache or (cache_s is not None and float(cache_s) < 0.35):
        if hedged_age <= 10.0:
            return (
                "CONNESSIONE_PACKET_LOSS_O_BANDA",
                f"Buffer svuotato per jitter/packet-loss TCP (retry hedged attivato {hedged_age:.1f}s fa, ultimo={last_mbps:.1f} Mbps)",
            )
        return (
            "BUFFER_PLAYER_UNDERRUN",
            f"Buffer interno {player_diag.get('engine')} esaurito (cache={cache_txt}) mentre rete proxy era a {last_mbps:.1f} Mbps",
        )
    if not player_diag.get("player_alive", True) or player_diag.get("eof_reached"):
        return (
            "LOGICA_WATCHDOG_O_EOF",
            f"Player in EOF/riavvio (alive={player_diag.get('player_alive')}, eof={player_diag.get('eof_reached')})",
        )
    if cache_s is None:
        # Cache non letta via IPC: non si puo' dedurre un guasto del decoder da un dato mancante
        return (
            "CAUSA_INDETERMINATA_CACHE_ND",
            f"Nessun avanzamento frame, cache non leggibile (n/d) e rete={last_mbps:.1f} Mbps: dato insufficiente per classificare",
        )
    return (
        "LOGICA_O_DECODER_PLAYER",
        f"Nessun avanzamento frame con cache={cache_txt} e rete={last_mbps:.1f} Mbps (possibile stallo demuxer/decoder)",
    )


def live_diag_on_session_start(app, channel_name, stream_info=None):
    """Inizializza una nuova sessione di monitoraggio Live quando l'utente apre un canale in diretta."""
    global _ACTIVE_SESSION
    ch = str(channel_name or "").strip().lower()
    if not ch:
        return
    now_m = time.monotonic()
    now_t = time.time()
    with _DIAG_LOCK:
        if _ACTIVE_SESSION is not None:
            _finalize_session_locked(reason="channel_switch", sync=False)
        _reset_proxy_net_stats()
        meta = _extract_live_meta(app, channel_hint=ch, stream_info=stream_info)
        sid = f"{time.strftime('%Y%m%d_%H%M%S')}_{ch}"
        v0 = int(meta["viewers"] or 0)
        _ACTIVE_SESSION = {
            "session_id": sid,
            "channel": ch,
            "display_name": meta["display_name"],
            "game": meta["game"],
            "title": meta["title"],
            "started_wall_ts": now_t,
            "started_mono": now_m,
            "last_tick_mono": now_m,
            "last_hb_jsonl_mono": now_m,
            "last_hb_txt_mono": now_m,
            "stream_started_ts": float(meta["started_ts"] or 0.0),
            "initial_uptime_sec": float(meta["uptime_sec"] or 0.0),
            "viewers_init": v0,
            "viewers_min": v0 if v0 > 0 else 0,
            "viewers_max": v0,
            "viewers_curr": v0,
            "engine": meta["engine"],
            "turbo_level": meta["turbo_level"],
            "stream_mode": meta["stream_mode"],
            "quality": meta["quality"],
            "first_frame_seen": False,
            "first_frame_mono": 0.0,
            "startup_load_sec": 0.0,
            "startup_slow_logged": False,
            "user_paused_sec": 0.0,
            "timeshift_dvr_sec": 0.0,
            "expected_unpaused_sec": 0.0,
            "fluid_play_sec": 0.0,
            "stall_total_sec": 0.0,
            "transition_sec": 0.0,
            "pending_transition_sec": 0.0,
            "media_clock_delta_sec": 0.0,
            "last_progress_mono": now_m,
            "mpv_last_t_ms": -1,
            "vlc_last_t_ms": -1,
            "vlc_last_disp_pics": -1,
            "vlc_last_dec_vid": -1,
            "vlc_last_demux_bytes": -1,
            "applied_profile": _inherit_profile_for_channel(ch, now_m),
            "cache_min_sec": None,
            "cache_max_sec": None,
            "profile_cache_min_sec": None,
            "latency_samples": [],
            "active_stall": None,
            "last_closed_stall": None,
            "transition_grace_until": 0.0,
            "stalls": [],
            "events": [],
        }
        up_str = _fmt_uptime_human(meta["uptime_sec"])
        prof_init = _ACTIVE_SESSION["applied_profile"]
        prof_txt = f" | Profilo={_format_profile_brief(prof_init)}" if prof_init else ""
        txt = (
            f"\n================================================================================\n"
            f"[{_now_hms()}] [LIVE_START] Canale: {meta['display_name']} ({ch}) | Spettatori: {_fmt_int_it(v0)} | "
            f"In live da: {up_str} | Gioco: {meta['game'] or 'n/d'}\n"
            f"           Config: Motore={meta['engine']} | Turbo={meta['turbo_level']} | "
            f"Qualità={meta['quality']} | Anti-Ad={meta['stream_mode']}{prof_txt}\n"
            f"================================================================================"
        )
        _emit_log(txt, {
            "ts": _now_iso_local(),
            "type": "LIVE_START",
            "session_id": sid,
            "channel": ch,
            "display_name": meta["display_name"],
            "viewers": v0,
            "stream_uptime_sec": round(float(meta["uptime_sec"] or 0.0), 1),
            "stream_uptime_hms": up_str,
            "game": meta["game"],
            "title": meta["title"],
            "engine": meta["engine"],
            "turbo_level": meta["turbo_level"],
            "quality": meta["quality"],
            "stream_mode": meta["stream_mode"],
            "applied_profile": prof_init,
        })


def _inherit_profile_for_channel(channel, now_m):
    """Un profilo registrato PRIMA dell'avvio sessione vale solo se e' dello stesso canale ed e' recente.
    Evita che un canale nuovo erediti il profilo (es. cloudfront_10s_T2) del canale precedente."""
    lp = _LAST_APPLIED_PROFILE
    if not isinstance(lp, dict):
        return None
    if str(lp.get("channel") or "") != str(channel or ""):
        return None
    if (float(now_m) - float(lp.get("mono") or 0.0)) > _PROFILE_INHERIT_MAX_AGE_SEC:
        return None
    prof = lp.get("profile")
    return dict(prof) if isinstance(prof, dict) else None


def _format_profile_brief(prof):
    if not isinstance(prof, dict):
        return "n/d"
    if prof.get("engine") == "MPV":
        return (
            f"{prof.get('profile')} (readahead={prof.get('readahead_sec')}s, "
            f"cache_secs={prof.get('cache_secs')}s, lsi={prof.get('live_start_index')})"
        )
    return (
        f"{prof.get('profile')} (net_caching={prof.get('network_caching_ms')}ms, "
        f"jitter={prof.get('clock_jitter_ms')}ms)"
    )


def live_diag_record_player_profile(app, profile_dict):
    """Registra i parametri buffer/latenza realmente applicati a MPV o LibVLC a ogni apertura o riapertura."""
    global _LAST_APPLIED_PROFILE
    if not isinstance(profile_dict, dict):
        return
    clean_p = dict(profile_dict)
    cur_ch = str(getattr(app, "current_channel", "") or "").strip().lower()
    with _DIAG_LOCK:
        _LAST_APPLIED_PROFILE = {"profile": clean_p, "channel": cur_ch, "mono": time.monotonic()}
        sess = _ACTIVE_SESSION
        if sess is None:
            return
        prev_p = sess.get("applied_profile")
        sess["applied_profile"] = clean_p
        sess["profile_cache_min_sec"] = None
        if prev_p == clean_p and sess.get("_profile_logged_once"):
            return
        sess["_profile_logged_once"] = True
        _emit_log(
            f"[{_now_hms()}] [PLAYER_PROFILE] ch={sess['channel']} | {_format_profile_brief(clean_p)}",
            {
                "ts": _now_iso_local(),
                "type": "PLAYER_PROFILE",
                "session_id": sess["session_id"],
                "channel": sess["channel"],
                "applied_profile": clean_p,
                "expected_unpaused_sec": round(float(sess["expected_unpaused_sec"]), 2),
            },
        )


_GRACE_ACTIONS = ("ENGINE_SWITCH", "QUALITY_SWITCH", "TURBO_SWITCH")
_GRACE_DEFAULT_SEC = 2.5


def live_diag_record_action(app, action_type, detail="", grace_sec=None):
    """Registra azioni esplicite o di sistema (SOFT_RECOVER, ENGINE_SWITCH, QUALITY_SWITCH, TURBO_SWITCH, PROXY_SWITCH).

    La finestra di transizione (`transition_grace_until`) si apre SOLO per le azioni che riaprono davvero il player
    (motore, qualita', Turbo). MAI per PROXY_SWITCH: non riapre la live e va applicato alla prossima apertura canale.
    `grace_sec` permette di forzare/azzerare la finestra (0 = nessuna grazia).
    """
    now_m = time.monotonic()
    with _DIAG_LOCK:
        sess = _ACTIVE_SESSION
        if sess is None:
            return
        meta = _extract_live_meta(app, channel_hint=sess["channel"])
        sess["engine"] = meta["engine"]
        sess["turbo_level"] = meta["turbo_level"]
        sess["quality"] = meta["quality"]
        sess["stream_mode"] = meta["stream_mode"]
        if grace_sec is None:
            grace_eff = _GRACE_DEFAULT_SEC if action_type in _GRACE_ACTIONS else 0.0
        else:
            grace_eff = max(0.0, float(grace_sec))
        if grace_eff > 0.0:
            sess["transition_grace_until"] = max(float(sess.get("transition_grace_until") or 0.0), now_m + grace_eff)
        ev = {
            "ts": _now_iso_local(),
            "watch_sec": round(float(sess["expected_unpaused_sec"]), 2),
            "action": str(action_type),
            "detail": str(detail or ""),
        }
        sess["events"].append(ev)
        if len(sess["events"]) > 120:
            del sess["events"][:-120]
        _emit_log(
            f"[{_now_hms()}] [EVENT:{action_type}] ch={sess['channel']} | t_visione={_fmt_hms_precise(sess['expected_unpaused_sec'])} | {detail}",
            {
                "ts": ev["ts"],
                "type": "LIVE_EVENT",
                "session_id": sess["session_id"],
                "channel": sess["channel"],
                "action": str(action_type),
                "detail": str(detail or ""),
                "expected_unpaused_sec": ev["watch_sec"],
            },
        )


def live_diag_record_proxy_note(kind, detail="", **extra):
    """Nota diagnostica del proxy (BRIDGE_TRIGGER, BRIDGE_OK, BRIDGE_FAIL, CF_PREWARM, ...), visibile nel .jsonl
    cosi' la sessione di test successiva dice SE e PERCHE' il bridge e' scattato (e con quanto anticipo)."""
    with _DIAG_LOCK:
        sess = _ACTIVE_SESSION
        if sess is None:
            return
        rec = {
            "ts": _now_iso_local(),
            "type": "PROXY_NOTE",
            "session_id": sess["session_id"],
            "channel": sess["channel"],
            "kind": str(kind),
            "detail": str(detail or ""),
            "expected_unpaused_sec": round(float(sess["expected_unpaused_sec"]), 2),
        }
        for k, v in extra.items():
            rec[str(k)] = v
        _emit_log(
            f"[{_now_hms()}] [PROXY_NOTE:{kind}] ch={sess['channel']} | t_visione={_fmt_hms_precise(sess['expected_unpaused_sec'])} | {detail}",
            rec,
        )


def _query_vlc_media_stats(vp):
    if vp is None:
        return None
    try:
        vlc_mod = getattr(_state.core, "vlc", None)
        if vlc_mod is None or not hasattr(vlc_mod, "MediaStats"):
            return None
        media = vp.get_media()
        if media is None:
            return None
        st = vlc_mod.MediaStats()
        if media.get_stats(st):
            return {
                "displayed_pictures": int(getattr(st, "displayed_pictures", 0) or 0),
                "decoded_video": int(getattr(st, "decoded_video", 0) or 0),
                "lost_pictures": int(getattr(st, "lost_pictures", 0) or 0),
                "demux_read_bytes": int(getattr(st, "demux_read_bytes", 0) or 0),
                "demux_corrupted": int(getattr(st, "demux_corrupted", 0) or 0),
                "demux_discontinuity": int(getattr(st, "demux_discontinuity", 0) or 0),
                "input_bitrate_mbps": round(float(getattr(st, "input_bitrate", 0.0) or 0.0) * 8.0, 2),
            }
    except Exception:
        pass
    return None


_STALL_MERGE_WINDOW_SEC = 1.6


def _close_active_stall_locked(sess, cur_ch, why=""):
    """Chiude e REGISTRA lo stallo aperto (mai scartarlo: `sum(duration_sec)` deve restare == `stall_total_sec`)."""
    st_open = sess.get("active_stall")
    if st_open is None:
        return
    open_dur = max(0.1, float(st_open.pop("accum_sec", 0.0) or 0.0))
    st_open["duration_sec"] = round(open_dur, 2)
    sess["stalls"].append(st_open)
    sess["active_stall"] = None
    _emit_log(
        f"[{_now_hms()}] [STALL_RECOVERED] ch={cur_ch} | Blocco #{st_open['num']} chiuso ({why}) dopo {open_dur:.2f}s | "
        f"Causa={st_open['cause']}: {st_open['detail']}",
        {
            "ts": _now_iso_local(),
            "type": "STALL_RECOVERED",
            "session_id": sess["session_id"],
            "channel": cur_ch,
            "stall_num": st_open["num"],
            "duration_sec": st_open["duration_sec"],
            "at_watch_sec": st_open["at_watch_sec"],
            "cause": st_open["cause"],
            "detail": st_open["detail"],
            "closed_by": str(why or ""),
        },
    )


def live_diag_tick(app, is_mpv=False, mpv_t_pos=None):
    """Campionamento continuo (~0.45s) chiamato dal telemetry worker durante la visione Live."""
    if (
        getattr(app, "is_playing_vod", False)
        or getattr(app, "_diag_switching_to_vod", False)
        or not getattr(app, "current_channel", "")
    ):
        with _DIAG_LOCK:
            if _ACTIVE_SESSION is not None:
                _finalize_session_locked(reason="switched_to_vod_or_closed", sync=False)
        return

    cur_ch = str(getattr(app, "current_channel", "") or "").strip().lower()
    now_m = time.monotonic()

    # Raccogli metriche player fuori dal lock diagnostico
    player_diag = {"engine": "MPV" if is_mpv else "VLC", "player_alive": False, "cache_sec": None, "paused_for_cache": False, "eof_reached": False}
    mpv_t_ms = None
    vlc_t_ms = None
    vlc_stats = None
    vlc_playing = False

    if is_mpv:
        proc = getattr(app, "mpv_proc", None)
        alive = bool(proc is not None and proc.poll() is None)
        player_diag["player_alive"] = alive
        if alive:
            if mpv_t_pos is not None and float(mpv_t_pos) >= 0:
                mpv_t_ms = int(round(float(mpv_t_pos) * 1000.0))
            try:
                # Letture leggere IPC (solo quando serve o ogni ~1.8s per zero overhead)
                last_ipc = float(getattr(app, "_diag_last_mpv_ipc_mono", 0.0) or 0.0)
                if (now_m - last_ipc) >= 1.8 or mpv_t_ms == getattr(app, "_diag_prev_mpv_tms", -999):
                    app._diag_last_mpv_ipc_mono = now_m
                    c_d = app._query_mpv_ipc_property("demuxer-cache-duration")
                    p_c = app._query_mpv_ipc_property("paused-for-cache")
                    eof_r = app._query_mpv_ipc_property("eof-reached")
                    app._diag_cached_mpv_extra = (
                        round(float(c_d), 2) if c_d is not None else None,
                        bool(p_c),
                        bool(eof_r),
                    )
                extra_m = getattr(app, "_diag_cached_mpv_extra", (None, False, False))
                player_diag["cache_sec"] = extra_m[0]
                player_diag["paused_for_cache"] = extra_m[1]
                player_diag["eof_reached"] = extra_m[2]
                app._diag_prev_mpv_tms = mpv_t_ms
            except Exception:
                pass
    else:
        vp = getattr(app, "vlc_player", None)
        if vp is not None:
            try:
                vlc_playing = bool(vp.is_playing())
                player_diag["player_alive"] = vlc_playing
                vlc_t_ms = int(vp.get_time() or 0)
                vlc_stats = _query_vlc_media_stats(vp)
            except Exception:
                pass

    with _DIAG_LOCK:
        sess = _ACTIVE_SESSION
        if sess is None or sess["channel"] != cur_ch:
            live_diag_on_session_start(app, cur_ch)
            sess = _ACTIVE_SESSION
            if sess is None:
                return

        dt = now_m - float(sess["last_tick_mono"])
        sess["last_tick_mono"] = now_m
        if dt <= 0.0:
            return
        if dt > 6.0:
            # Sospensione PC o blocco lungo del processo
            live_diag_record_action(app, "SYSTEM_GAP", f"Intervallo anomalo thread telemetria di {dt:.2f}s")
            dt = min(dt, 6.0)

        # Aggiorna metadati live dinamici (spettatori e started_at se arrivato in async)
        meta = _extract_live_meta(app, channel_hint=cur_ch)
        v_now = int(meta["viewers"] or 0)
        if v_now > 0:
            sess["viewers_curr"] = v_now
            sess["viewers_max"] = max(int(sess["viewers_max"] or 0), v_now)
            if int(sess["viewers_min"] or 0) <= 0 or v_now < int(sess["viewers_min"]):
                sess["viewers_min"] = v_now
        if meta["started_ts"] > 1_000_000_000.0 and sess["stream_started_ts"] <= 0.0:
            sess["stream_started_ts"] = float(meta["started_ts"])
        cur_uptime = (
            max(0.0, time.time() - float(sess["stream_started_ts"]))
            if sess["stream_started_ts"] > 1_000_000_000.0
            else float(meta["uptime_sec"] or 0.0)
        )
        sess["engine"] = meta["engine"]
        sess["turbo_level"] = meta["turbo_level"]
        sess["quality"] = meta["quality"]
        sess["stream_mode"] = meta["stream_mode"]

        # Aggiorna estremi di cache_sec (per verificare il margine minimo reale su T0/T1/T2)
        cur_cache = player_diag.get("cache_sec")
        if cur_cache is not None and sess["first_frame_seen"] and not player_diag.get("paused_for_cache"):
            c_val = float(cur_cache)
            if c_val >= 0.0:
                sess["cache_min_sec"] = c_val if sess["cache_min_sec"] is None else min(float(sess["cache_min_sec"]), c_val)
                sess["cache_max_sec"] = c_val if sess["cache_max_sec"] is None else max(float(sess["cache_max_sec"]), c_val)
                sess["profile_cache_min_sec"] = (
                    c_val if sess["profile_cache_min_sec"] is None else min(float(sess["profile_cache_min_sec"]), c_val)
                )

        # Stima latenza reale rispetto all'orologio da #EXT-X-PROGRAM-DATE-TIME + buffer player
        latency_sec = None
        latency_mode = None
        tail_pdt_ts = float(_PROXY_NET_STATS.get("tail_end_pdt_ts") or 0.0)
        tail_pdt_mono = float(_PROXY_NET_STATS.get("tail_end_pdt_mono") or 0.0)
        if tail_pdt_ts > 1_000_000_000.0 and (now_m - tail_pdt_mono) <= 28.0:
            now_utc = time.time()
            if is_mpv and cur_cache is not None:
                # Invariante sul confine segmento: displayed_pdt = tail_end_pdt_ts - cache_sec
                est_lat = (now_utc - tail_pdt_ts) + float(cur_cache)
                if 0.2 <= est_lat <= 180.0:
                    latency_sec = round(est_lat, 2)
                    latency_mode = "pdt+mpv_cache"
            elif not is_mpv:
                age_fetch = max(0.0, now_m - tail_pdt_mono)
                cdn_lag_at_fetch = max(0.0, (now_utc - age_fetch) - tail_pdt_ts)
                prof_cur = sess.get("applied_profile") or {}
                vlc_cache_s = float(prof_cur.get("network_caching_ms") or 3600) / 1000.0
                est_lat = cdn_lag_at_fetch + vlc_cache_s
                if 0.2 <= est_lat <= 180.0:
                    latency_sec = round(est_lat, 2)
                    latency_mode = "pdt+vlc_caching"
        if latency_sec is not None and sess["first_frame_seen"]:
            lat_s = sess["latency_samples"]
            lat_s.append(latency_sec)
            if len(lat_s) > 60:
                del lat_s[:-60]

        # 1) Utente in PAUSA volontaria o in modalità Rewind DVR/Archivio: non contare come attesa live continua
        if getattr(app, "is_paused", False):
            sess["user_paused_sec"] += dt
            sess["last_progress_mono"] = now_m
            if sess["active_stall"] is not None:
                _close_active_stall_locked(sess, cur_ch, why="pausa utente")
            sess["last_closed_stall"] = None
            return

        if getattr(app, "_live_dvr_active", False) or getattr(app, "_live_archive_active", False):
            sess["timeshift_dvr_sec"] += dt
            sess["last_progress_mono"] = now_m
            return

        # 2) Verifica avanzamento reale dei fotogrammi / clock multimediale
        frame_advanced_now = False
        media_step_sec = 0.0

        if is_mpv:
            prev_t = int(sess["mpv_last_t_ms"])
            if mpv_t_ms is not None and mpv_t_ms >= 0:
                if prev_t < 0:
                    frame_advanced_now = True
                else:
                    diff_ms = mpv_t_ms - prev_t
                    if abs(diff_ms) >= 70:
                        frame_advanced_now = not player_diag["paused_for_cache"] and not player_diag["eof_reached"]
                        if 0 < diff_ms <= int(dt * 2200 + 800):
                            media_step_sec = diff_ms / 1000.0
                sess["mpv_last_t_ms"] = mpv_t_ms
        else:
            if vlc_playing:
                if vlc_stats is not None:
                    dp = vlc_stats["displayed_pictures"]
                    dv = vlc_stats["decoded_video"]
                    prev_dp = int(sess["vlc_last_disp_pics"])
                    prev_dv = int(sess["vlc_last_dec_vid"])
                    if prev_dp < 0:
                        if dp > 0 or dv > 0:
                            frame_advanced_now = True
                    elif dp > prev_dp or dv > prev_dv:
                        frame_advanced_now = True
                        # Stima secondaria da frame renderizzati o get_time()
                        if vlc_t_ms is not None and int(sess["vlc_last_t_ms"]) >= 0:
                            d_vt = vlc_t_ms - int(sess["vlc_last_t_ms"])
                            if 0 < d_vt <= int(dt * 2200 + 800):
                                media_step_sec = d_vt / 1000.0
                    sess["vlc_last_disp_pics"] = dp
                    sess["vlc_last_dec_vid"] = dv
                    sess["vlc_last_demux_bytes"] = vlc_stats["demux_read_bytes"]
                elif vlc_t_ms is not None and vlc_t_ms > 0:
                    prev_vt = int(sess["vlc_last_t_ms"])
                    if prev_vt < 0 or abs(vlc_t_ms - prev_vt) >= 80:
                        frame_advanced_now = True
                if vlc_t_ms is not None:
                    sess["vlc_last_t_ms"] = vlc_t_ms

        if frame_advanced_now:
            sess["last_progress_mono"] = now_m
            if media_step_sec > 0.0:
                sess["media_clock_delta_sec"] += media_step_sec
            elif sess["first_frame_seen"]:
                sess["media_clock_delta_sec"] += dt

        # 3) Fase di avvio iniziale prima del 1° fotogramma
        if not sess["first_frame_seen"]:
            if frame_advanced_now:
                sess["first_frame_seen"] = True
                sess["first_frame_mono"] = now_m
                sess["startup_load_sec"] = max(0.0, now_m - float(sess["started_mono"]))
                _emit_log(
                    f"[{_now_hms()}] [FIRST_FRAME] ch={cur_ch} | Primo frame in {sess['startup_load_sec']:.2f}s | "
                    f"Spettatori={_fmt_int_it(sess['viewers_curr'])} | Live da={_fmt_uptime_human(cur_uptime)} | "
                    f"CDN={_PROXY_NET_STATS.get('active_host') or 'n/d'} ({'CloudFront Live' if _PROXY_NET_STATS.get('is_cf_live') else 'Live 2s'})",
                    {
                        "ts": _now_iso_local(),
                        "type": "FIRST_FRAME",
                        "session_id": sess["session_id"],
                        "channel": cur_ch,
                        "startup_sec": round(sess["startup_load_sec"], 3),
                        "viewers": sess["viewers_curr"],
                        "stream_uptime_sec": round(cur_uptime, 1),
                        "cdn": _PROXY_NET_STATS.get("active_host") or "",
                        "is_cf_live": bool(_PROXY_NET_STATS.get("is_cf_live")),
                    },
                )
            else:
                wait_start = now_m - float(sess["started_mono"])
                if wait_start >= 6.0 and not sess["startup_slow_logged"]:
                    sess["startup_slow_logged"] = True
                    c_code, c_det = _classify_stall_root_cause(now_m, player_diag)
                    _emit_log(
                        f"[{_now_hms()}] [STARTUP_SLOW] ch={cur_ch} | Attesa 1° frame {wait_start:.1f}s | Causa={c_code}: {c_det}",
                        {
                            "ts": _now_iso_local(),
                            "type": "STARTUP_SLOW",
                            "session_id": sess["session_id"],
                            "channel": cur_ch,
                            "wait_sec": round(wait_start, 2),
                            "cause": c_code,
                            "detail": c_det,
                        },
                    )
            return

        # 4) CONTABILITÀ MATEMATICA DI CONTINUITÀ POST-PRIMO-FRAME
        # Identità esatta senza sconti sulle durate dei blocchi:
        #   expected_unpaused_sec == fluid_play_sec + stall_total_sec + transition_sec
        #   sum(st["duration_sec"]) == stall_total_sec
        # Durante la finestra di grazia di un cambio manuale (motore/qualità/Turbo):
        # - se i frame sono fermi, il tempo va in `transition_sec` (MAI spacciato per `fluid_play_sec`!);
        # - se il freeze sfora la grazia e diventa uno stallo reale, TUTTO il tempo da `last_progress_mono`
        #   (inclusa la grazia!) viene riclassificato in `stall_total_sec` senza alcun taglio al ribasso.
        sess["expected_unpaused_sec"] += dt
        in_grace = now_m < float(sess.get("transition_grace_until") or 0.0)
        since_prog = now_m - float(sess["last_progress_mono"])
        stall_threshold = 1.15

        if in_grace and sess["active_stall"] is None:
            if frame_advanced_now:
                sess["fluid_play_sec"] += dt
                sess["pending_transition_sec"] = 0.0
            else:
                sess["transition_sec"] += dt
                sess["pending_transition_sec"] += dt
        else:
            is_stalled = (
                since_prog >= stall_threshold
                or bool(player_diag.get("paused_for_cache"))
                or bool(player_diag.get("eof_reached"))
                or not bool(player_diag.get("player_alive"))
            )

            if not is_stalled:
                sess["pending_transition_sec"] = 0.0
                if sess["active_stall"] is not None:
                    st_done = sess["active_stall"]
                    sess["active_stall"] = None
                    # Metà del tick di recupero appartiene alla coda dello stallo, metà alla ripresa fluida
                    rec_stall_dt = dt * 0.5
                    sess["stall_total_sec"] += rec_stall_dt
                    sess["fluid_play_sec"] += (dt - rec_stall_dt)
                    dur_st = max(0.1, float(st_done.pop("accum_sec", 0.0)) + rec_stall_dt)
                    st_done["duration_sec"] = round(dur_st, 2)
                    sess["stalls"].append(st_done)
                    sess["last_closed_stall"] = {
                        "st": st_done,
                        "mono": now_m,
                        "fluid_credit": float(dt - rec_stall_dt),
                    }
                    _emit_log(
                        f"[{_now_hms()}] [STALL_RECOVERED] ch={cur_ch} | Blocco #{st_done['num']} risolto dopo {dur_st:.2f}s | "
                        f"Causa={st_done['cause']}: {st_done['detail']}",
                        {
                            "ts": _now_iso_local(),
                            "type": "STALL_RECOVERED",
                            "session_id": sess["session_id"],
                            "channel": cur_ch,
                            "stall_num": st_done["num"],
                            "duration_sec": st_done["duration_sec"],
                            "at_watch_sec": st_done["at_watch_sec"],
                            "cause": st_done["cause"],
                            "detail": st_done["detail"],
                        },
                    )
                else:
                    sess["fluid_play_sec"] += dt
                    lc_cr = sess.get("last_closed_stall")
                    if isinstance(lc_cr, dict):
                        if (now_m - float(lc_cr["mono"])) > _STALL_MERGE_WINDOW_SEC:
                            sess["last_closed_stall"] = None
                        else:
                            lc_cr["fluid_credit"] = float(lc_cr.get("fluid_credit") or 0.0) + dt
            else:
                if sess["active_stall"] is None:
                    # Riclassifica l'INTERO intervallo da `last_progress_mono` (grazia + pre-soglia, senza cap!)
                    freeze_before_tick = max(0.0, since_prog - dt)
                    from_trans = min(
                        float(sess["transition_sec"]),
                        float(sess["pending_transition_sec"]),
                        freeze_before_tick,
                    )
                    sess["transition_sec"] = max(0.0, float(sess["transition_sec"]) - from_trans)
                    sess["pending_transition_sec"] = 0.0
                    rem_before = max(0.0, freeze_before_tick - from_trans)
                    from_fluid = min(float(sess["fluid_play_sec"]), rem_before)
                    sess["fluid_play_sec"] = max(0.0, float(sess["fluid_play_sec"]) - from_fluid)
                    retro_all = from_trans + from_fluid
                    init_stall_sec = retro_all + dt
                    sess["stall_total_sec"] += init_stall_sec
                    c_code, c_det = _classify_stall_root_cause(now_m, player_diag)
                    lc = sess.get("last_closed_stall")
                    sess["last_closed_stall"] = None
                    merged_prev = None
                    if (
                        isinstance(lc, dict)
                        and sess["stalls"]
                        and sess["stalls"][-1] is lc.get("st")
                        and (now_m - float(lc.get("mono") or 0.0)) <= _STALL_MERGE_WINDOW_SEC
                    ):
                        # Rimbalzo di stato player: UN solo blocco reale spezzato in due. Il tempo fluido credito nel
                        # frattempo (al netto di quanto ha gia' riclassificato il retro-calcolo) torna allo stallo.
                        extra = max(0.0, min(float(lc.get("fluid_credit") or 0.0) - from_fluid, float(sess["fluid_play_sec"])))
                        sess["fluid_play_sec"] -= extra
                        sess["stall_total_sec"] += extra
                        merged_prev = sess["stalls"].pop()
                        init_stall_sec = float(merged_prev.pop("duration_sec", 0.0)) + extra + init_stall_sec
                    if merged_prev is not None:
                        st_obj = merged_prev
                        st_obj["accum_sec"] = init_stall_sec
                        st_obj["merged_flaps"] = int(st_obj.get("merged_flaps") or 0) + 1
                        sess["active_stall"] = st_obj
                        _emit_log(
                            f"[{_now_hms()}] [STALL_MERGED] ch={cur_ch} | Blocco #{st_obj['num']} riaperto: rimbalzo stato player entro {_STALL_MERGE_WINDOW_SEC:.1f}s",
                            {
                                "ts": _now_iso_local(),
                                "type": "STALL_MERGED",
                                "session_id": sess["session_id"],
                                "channel": cur_ch,
                                "stall_num": st_obj["num"],
                                "merged_flaps": st_obj["merged_flaps"],
                            },
                        )
                        st_num = st_obj["num"]
                    else:
                        st_num = len(sess["stalls"]) + 1
                        stall_origin_mono = now_m - init_stall_sec
                        st_obj = {
                            "num": st_num,
                            "start_mono": stall_origin_mono,
                            "accum_sec": init_stall_sec,
                            "at_watch_sec": round(max(0.0, float(sess["expected_unpaused_sec"]) - init_stall_sec), 2),
                            "cause": c_code,
                            "detail": c_det,
                            "engine": sess["engine"],
                            "turbo_level": sess["turbo_level"],
                            "cdn": _PROXY_NET_STATS.get("active_host") or "",
                        }
                        sess["active_stall"] = st_obj
                    if merged_prev is None:
                        _emit_log(
                            f"[{_now_hms()}] [STALL_START] ch={cur_ch} | Blocco #{st_num} a t_visione={_fmt_hms_precise(st_obj['at_watch_sec'])} | "
                            f"Spettatori={_fmt_int_it(sess['viewers_curr'])} | Live da={_fmt_uptime_human(cur_uptime)} | "
                            f"Causa={c_code}: {c_det}",
                            {
                                "ts": _now_iso_local(),
                                "type": "STALL_START",
                                "session_id": sess["session_id"],
                                "channel": cur_ch,
                                "stall_num": st_num,
                                "at_watch_sec": st_obj["at_watch_sec"],
                                "viewers": sess["viewers_curr"],
                                "stream_uptime_sec": round(cur_uptime, 1),
                                "cause": c_code,
                                "detail": c_det,
                                "cache_sec": player_diag.get("cache_sec"),
                                "cdn": st_obj["cdn"],
                            },
                        )
                else:
                    sess["stall_total_sec"] += dt
                    sess["active_stall"]["accum_sec"] = float(sess["active_stall"].get("accum_sec") or 0.0) + dt

        # 5) Heartbeat periodico di continuità (ogni 20s in .jsonl, ogni 60s in .log leggibile)
        need_js = (now_m - float(sess["last_hb_jsonl_mono"])) >= 20.0
        need_tx = (now_m - float(sess["last_hb_txt_mono"])) >= 60.0
        if need_js or need_tx:
            if need_js:
                sess["last_hb_jsonl_mono"] = now_m
            if need_tx:
                sess["last_hb_txt_mono"] = now_m
            exp_s = float(sess["expected_unpaused_sec"])
            flu_s = float(sess["fluid_play_sec"])
            stl_s = float(sess["stall_total_sec"])
            trn_s = float(sess["transition_sec"])
            pct = 100.0 if exp_s <= 0.01 else min(100.0, max(0.0, (flu_s / exp_s) * 100.0))
            samples = _PROXY_NET_STATS["mbps_samples"]
            avg_mbps = round(sum(samples) / len(samples), 1) if samples else 0.0
            n_stalls = len(sess["stalls"]) + (1 if sess["active_stall"] is not None else 0)
            c_min = round(float(sess["profile_cache_min_sec"]), 2) if sess["profile_cache_min_sec"] is not None else None
            hb_txt = ""
            if need_tx:
                lat_txt = f" | Latenza~={latency_sec:.1f}s" if latency_sec is not None else ""
                c_txt = (
                    f" | Cache={cur_cache:.1f}s (min={c_min:.1f}s)"
                    if (cur_cache is not None and c_min is not None)
                    else (f" | Cache={cur_cache:.1f}s" if cur_cache is not None else "")
                )
                trn_txt = f", Transiz={trn_s:.2f}s" if trn_s >= 0.05 else ""
                hb_txt = (
                    f"[{_now_hms()}] [CHECKPOINT] ch={cur_ch} | Spettatori={_fmt_int_it(sess['viewers_curr'])} | "
                    f"Live da={_fmt_uptime_human(cur_uptime)} | Atteso={_fmt_hms_precise(exp_s)} | "
                    f"Riprodotto fluido={_fmt_hms_precise(flu_s)} ({pct:.2f}%) | "
                    f"Blocchi={n_stalls} ({stl_s:.2f}s{trn_txt}) | {sess['engine']} T{sess['turbo_level']} {sess['quality']}"
                    f"{c_txt}{lat_txt} | "
                    f"Rete finestra40={avg_mbps:.1f}Mbps (hedged={_PROXY_NET_STATS['seg_hedged_t2_count']}, 502={_PROXY_NET_STATS['seg_fail_count']}) | "
                    f"CDN={_PROXY_NET_STATS.get('active_host') or 'n/d'}"
                )
            _emit_log(hb_txt, {
                "ts": _now_iso_local(),
                "type": "HEARTBEAT",
                "session_id": sess["session_id"],
                "channel": cur_ch,
                "viewers": sess["viewers_curr"],
                "stream_uptime_sec": round(cur_uptime, 1),
                "stream_uptime_hms": _fmt_uptime_human(cur_uptime),
                "expected_unpaused_sec": round(exp_s, 2),
                "fluid_play_sec": round(flu_s, 2),
                "stall_total_sec": round(stl_s, 2),
                "transition_sec": round(trn_s, 2),
                "continuity_pct": round(pct, 2),
                "stall_count": n_stalls,
                "user_paused_sec": round(float(sess["user_paused_sec"]), 2),
                "engine": sess["engine"],
                "turbo_level": sess["turbo_level"],
                "quality": sess["quality"],
                "stream_mode": sess["stream_mode"],
                "applied_profile": sess.get("applied_profile"),
                "cache_sec": cur_cache,
                "cache_min_sec": c_min,
                "latency_sec": latency_sec,
                "latency_est_mode": latency_mode,
                "avg_seg_mbps": avg_mbps,
                "last_seg_mbps": _PROXY_NET_STATS["last_seg_mbps"],
                "hedged_t2_count": _PROXY_NET_STATS["seg_hedged_t2_count"],
                "seg_fail_count": _PROXY_NET_STATS["seg_fail_count"],
                "ad_pods_seen": _PROXY_NET_STATS["ad_pods_seen"],
                "source_switches": _PROXY_NET_STATS["source_switches"],
                "cdn": _PROXY_NET_STATS.get("active_host") or "",
                "is_cf_live": bool(_PROXY_NET_STATS.get("is_cf_live")),
            })


def _finalize_session_locked(reason="session_end", sync=False):
    global _ACTIVE_SESSION
    sess = _ACTIVE_SESSION
    if sess is None:
        return
    _ACTIVE_SESSION = None
    now_m = time.monotonic()
    # Filtro micro-sessioni: <1.0s e MAI un primo frame = switch immediato verso VOD/chiusura (riepilogo fasullo).
    # I veri fallimenti di avvio (>=1.0s senza primo frame) restano e finiscono come AVVIO_NON_COMPLETATO.
    if (not sess["first_frame_seen"]) and (now_m - float(sess["started_mono"])) < 1.0:
        return
    if sess["active_stall"] is not None:
        st_open = sess["active_stall"]
        open_dur = max(0.1, float(st_open.pop("accum_sec", now_m - float(st_open["start_mono"]))))
        st_open["duration_sec"] = round(open_dur, 2)
        sess["stalls"].append(st_open)
        sess["active_stall"] = None

    wall_tot = max(0.0, now_m - float(sess["started_mono"]))
    exp_s = float(sess["expected_unpaused_sec"])
    flu_s = float(sess["fluid_play_sec"])
    stl_s = float(sess["stall_total_sec"])
    trn_s = float(sess["transition_sec"])
    if not sess["first_frame_seen"]:
        pct = 0.0  # mai un frame: non e' "100% continuo", e' un avvio fallito
    else:
        pct = 100.0 if exp_s <= 0.01 else min(100.0, max(0.0, (flu_s / exp_s) * 100.0))
    lat_list = sess.get("latency_samples") or []
    avg_lat = round(sum(lat_list) / len(lat_list), 2) if lat_list else None
    c_min_all = round(float(sess["cache_min_sec"]), 2) if sess.get("cache_min_sec") is not None else None
    c_max_all = round(float(sess["cache_max_sec"]), 2) if sess.get("cache_max_sec") is not None else None
    end_uptime = (
        max(0.0, time.time() - float(sess["stream_started_ts"]))
        if sess["stream_started_ts"] > 1_000_000_000.0
        else float(sess["initial_uptime_sec"]) + wall_tot
    )
    samples = _PROXY_NET_STATS["mbps_samples"]
    avg_mbps = round(sum(samples) / len(samples), 1) if samples else 0.0
    n_stalls = len(sess["stalls"])

    if not sess["first_frame_seen"]:
        verdict = f"AVVIO_NON_COMPLETATO (nessun primo frame in {wall_tot:.2f}s)"
    elif n_stalls == 0 and stl_s < 0.25:
        verdict = "CONTINUITA_PERFETTA_ZERO_BLOCCHI (100% del tempo senza pausa riprodotto senza interruzioni)"
    else:
        causes = {}
        for st in sess["stalls"]:
            c = st.get("cause") or "ALTRO"
            causes[c] = causes.get(c, 0.0) + float(st.get("duration_sec") or 0.0)
        main_cause = max(causes.items(), key=lambda kv: kv[1])[0] if causes else "ALTRO"
        verdict = f"{n_stalls} blocchi ({stl_s:.2f}s totali) — Causa prevalente: {main_cause}"

    stalls_lines = ""
    for st in sess["stalls"][:15]:
        stalls_lines += (
            f"\n             • Blocco #{st['num']} @ {_fmt_hms_precise(st['at_watch_sec'])}: "
            f"{st.get('duration_sec', 0):.2f}s -> {st['cause']} ({st['detail']})"
        )

    trn_sum_txt = f" | Transizioni switch={trn_s:.2f}s" if trn_s >= 0.05 else ""
    lat_sum_txt = f" | Latenza media~={avg_lat:.2f}s" if avg_lat is not None else ""
    cache_sum_txt = f" | Cache min/max={c_min_all:.2f}s/{c_max_all:.2f}s" if (c_min_all is not None and c_max_all is not None) else ""
    summary_txt = (
        f"[{_now_hms()}] [LIVE_SUMMARY] Canale: {sess['display_name']} ({sess['channel']}) | Motivo fine: {reason}\n"
        f"           Spettatori: iniz={_fmt_int_it(sess['viewers_init'])} | min={_fmt_int_it(sess['viewers_min'])} | max={_fmt_int_it(sess['viewers_max'])} | ultimo={_fmt_int_it(sess['viewers_curr'])}\n"
        f"           Durata Live Streamer: da {_fmt_uptime_human(sess['initial_uptime_sec'])} -> {_fmt_uptime_human(end_uptime)}\n"
        f"           Avvio 1° frame: {sess['startup_load_sec']:.2f}s | Pausa utente: {_fmt_hms_precise(sess['user_paused_sec'])}{lat_sum_txt}{cache_sum_txt}\n"
        f"           CONTINUITA': Visione attesa={_fmt_hms_precise(exp_s)} | Riprodotto fluido={_fmt_hms_precise(flu_s)} ({pct:.2f}%) | Perso in blocchi={stl_s:.2f}s ({n_stalls} episodi){trn_sum_txt}\n"
        f"           Rete & Scudo: Velocità finestra40={avg_mbps:.1f} Mbps | Retry packet-loss hedged={_PROXY_NET_STATS['seg_hedged_t2_count']} | "
        f"Err 502={_PROXY_NET_STATS['seg_fail_count']} | Ad-pod schermati={_PROXY_NET_STATS['ad_pods_seen']} | Switch CDN={_PROXY_NET_STATS['source_switches']}\n"
        f"           DIAGNOSI: {verdict}{stalls_lines}\n"
        f"--------------------------------------------------------------------------------"
    )

    _emit_log(
        summary_txt,
        {
            "ts": _now_iso_local(),
            "type": "LIVE_SUMMARY",
            "session_id": sess["session_id"],
            "channel": sess["channel"],
            "display_name": sess["display_name"],
            "reason": reason,
            "viewers": {
                "init": sess["viewers_init"],
                "min": sess["viewers_min"],
                "max": sess["viewers_max"],
                "last": sess["viewers_curr"],
            },
            "stream_uptime_start_sec": round(float(sess["initial_uptime_sec"]), 1),
            "stream_uptime_end_sec": round(end_uptime, 1),
            "wall_session_sec": round(wall_tot, 2),
            "startup_load_sec": round(float(sess["startup_load_sec"]), 2),
            "user_paused_sec": round(float(sess["user_paused_sec"]), 2),
            "timeshift_dvr_sec": round(float(sess["timeshift_dvr_sec"]), 2),
            "accounting": {
                # Auto-verifica contabile: entrambi devono essere ~0 (tolleranza arrotondamenti).
                "identity_error_sec": round(exp_s - (flu_s + stl_s + trn_s), 3),
                "stall_sum_error_sec": round(sum(float(x.get("duration_sec") or 0.0) for x in sess["stalls"]) - stl_s, 3),
            },
            "expected_unpaused_sec": round(exp_s, 2),
            "fluid_play_sec": round(flu_s, 2),
            "stall_total_sec": round(stl_s, 2),
            "transition_sec": round(trn_s, 2),
            "continuity_pct": round(pct, 2),
            "stall_count": n_stalls,
            "applied_profile": sess.get("applied_profile"),
            "cache_min_sec": c_min_all,
            "cache_max_sec": c_max_all,
            "avg_latency_sec": avg_lat,
            "stalls": sess["stalls"],
            "events": sess["events"],
            "net_summary": {
                "avg_seg_mbps": avg_mbps,
                "seg_ok_count": _PROXY_NET_STATS["seg_ok_count"],
                "seg_ram_hits": _PROXY_NET_STATS["seg_ram_hits"],
                "hedged_t2_count": _PROXY_NET_STATS["seg_hedged_t2_count"],
                "seg_slow_count": _PROXY_NET_STATS["seg_slow_count"],
                "seg_fail_count": _PROXY_NET_STATS["seg_fail_count"],
                "playlist_err_count": _PROXY_NET_STATS["playlist_err_count"],
                "ad_pods_seen": _PROXY_NET_STATS["ad_pods_seen"],
                "source_switches": _PROXY_NET_STATS["source_switches"],
                "last_cdn": _PROXY_NET_STATS.get("active_host") or "",
                "is_cf_live": bool(_PROXY_NET_STATS.get("is_cf_live")),
            },
            "verdict": verdict,
        },
        sync=sync,
    )


def live_diag_on_session_end(reason="stopped", sync=False):
    with _DIAG_LOCK:
        _finalize_session_locked(reason=reason, sync=sync)


def _on_process_exit():
    try:
        live_diag_on_session_end(reason="app_exit", sync=True)
    except Exception:
        pass
