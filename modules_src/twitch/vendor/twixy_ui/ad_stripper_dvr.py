"""Proxy HLS anti-ad locale, resilienza HTTP, re-basing timestamp MPEG-TS e poller DVR."""

import threading as _dvr_pf_th
import urllib.parse as _dvr_pf_up

try:
    from . import _state
except ImportError:
    _state = getattr(_scena_load_local_rel('__init__'), '_state')
def _parse_quality_height(q_name):
    import re
    s = str(q_name or "").strip().lower()
    if not s:
        return 0
    if "source" in s or "chunked" in s or "best" in s:
        return 2000
    if "audio" in s or s == "stream":
        return 1
    m = re.search(r"(\d{3,4})p", s)
    if m:
        return int(m.group(1))
    m2 = re.search(r"\b(1440|1080|936|900|864|720|540|480|360|160)\b", s)
    return int(m2.group(1)) if m2 else 0

_URL_META_LOCK = _dvr_pf_th.Lock()
_URL_CHANNEL_MAP = {}  # stream_url -> {"channel": str, "quality": str, "engine": TwixyEngine}
_CF_LIVE_CACHE = {}    # channel -> {"ts_mono": float, "stream_id": str, "created_ts": float, "quals": dict}
_URL_AD_DIAG_MAP = {}  # stream_url -> {"mono": float, "media_sequence": int|None, "ad_segs": int, "ad_dur_sec": float, "tail_is_ad": bool, "ad_pending_no_segs": bool}

# --- CloudFront Live-Edge: bridge, pre-warm e polling adattivo ---
_CF_PREWARM_LOCK = _dvr_pf_th.Lock()
_CF_PREWARM_INFLIGHT = set()   # canali con risoluzione CloudFront in volo
_CF_PREWARM_NEG = {}           # channel -> monotonic prima del quale NON ritentare (nessuno stream CF trovato)
_CF_PREWARM_NEG_SEC = 20.0
_CF_CACHE_STALE_MAX_SEC = 6 * 3600.0   # la risoluzione CF resta valida per tutta la diretta; se e' vecchia/finita il bridge la rinfresca
_CF_BRIDGE_RETRY_SEC = 6.0             # minimo tra due tentativi di bridge sullo stesso slot
_CF_QUIET_FRACTION = 0.72              # dopo un NUOVO segmento il manifest non cambia per ~72% della durata del segmento
_CF_FAST_POLL_SEC = 0.45               # polling veloce finche' il nuovo segmento non compare (la finestra NON si chiude mai)
_CF_STUCK_POLL_SEC = 1.0               # se la coda non avanza da > 3 segmenti: non martellare


def _get_url_ad_diag(url):
    if not url:
        return {}
    with _URL_META_LOCK:
        ent = _URL_AD_DIAG_MAP.get(str(url))
        return dict(ent) if isinstance(ent, dict) else {}


def _is_cloudfront_dvr_live_url(url):
    u = str(url or "").strip().lower()
    return bool(u and "/index-dvr.m3u8" in u)


def _is_slot_cloudfront_live(self_srv, slot_id="main"):
    try:
        with self_srv._lock:
            sl = self_srv.slots.get(str(slot_id or "main"))
            if not sl or sl.get("is_vod"):
                return False
            if sl.get("_is_cf_live"):
                return True
            act = str(sl.get("active_url") or sl.get("primary_url") or "")
        return _is_cloudfront_dvr_live_url(act)
    except Exception:
        return False


def _pop_slot_soft_reopen(self_srv, slot_id="main"):
    try:
        with self_srv._lock:
            sl = self_srv.slots.get(str(slot_id or "main"))
            if sl and sl.get("_need_soft_reopen"):
                sl["_need_soft_reopen"] = False
                return True
    except Exception:
        pass
    return False


def get_live_reopen_source(app, quality=None, quality_change=False):
    """UNICA fonte di verità per RIAPRIRE una live già in corso (soft-recover, cambio motore, cambio qualità,
    cambio Turbo, ritorno al live-edge dal DVR, crash del player).

    La fonte è `active_url` dello slot "main" di AdStripperHLSServer, che il proxy aggiorna ad ogni failover
    e ad ogni bridge CloudFront Live-Edge. `app.current_qualities` / `app._live_primary_stream_url` sono solo
    fallback (slot assente, VOD, archivio/DVR o slot di un altro canale).

    Restituisce `(url, backup_url, source_tag)` con source_tag in:
    "slot_cloudfront" | "slot_active" | "app_state" | "app_state_quality".
    """
    q = str(quality or "")
    if not q:
        q = str(getattr(app, "_cached_quality_str", "") or "")
        if not q and getattr(app, "quality_var", None) is not None:
            import threading as _th_q
            if _th_q.current_thread() is _th_q.main_thread():
                try:
                    q = str(app.quality_var.get() or "")
                except Exception:
                    q = ""
    cur_quals = getattr(app, "current_qualities", None) or {}
    b_map = getattr(app, "current_backup_qualities", None) or {}
    fb_url = (cur_quals.get(q) if q else None) or (getattr(app, "_live_primary_stream_url", "") or None)
    fb_bk = (
        (b_map.get(q) if q else None)
        or getattr(app, "_live_primary_backup_url", None)
        or (next(iter(b_map.values()), None) if b_map else None)
    )
    srv = getattr(getattr(app, "engine", None), "ad_stripper", None)
    if (
        srv is None
        or getattr(app, "is_playing_vod", False)
        or getattr(app, "_live_archive_active", False)
        or getattr(app, "_live_dvr_active", False)
    ):
        return fb_url, fb_bk, "app_state"
    try:
        with srv._lock:
            sl = srv.slots.get("main")
            if not isinstance(sl, dict) or sl.get("is_vod"):
                return fb_url, fb_bk, "app_state"
            act = str(sl.get("active_url") or sl.get("primary_url") or "")
            sl_ch = str(sl.get("channel") or "").strip().lower()
            bks = [u for u in (sl.get("backup_urls") or []) if u]
    except Exception:
        return fb_url, fb_bk, "app_state"
    app_ch = str(getattr(app, "current_channel", "") or "").strip().lower()
    if not act.startswith("http") or "127.0.0.1" in act or (sl_ch and app_ch and sl_ch != app_ch):
        return fb_url, fb_bk, "app_state"

    if _is_cloudfront_dvr_live_url(act):
        url = act
        if q:
            with _URL_META_LOCK:
                cached = _CF_LIVE_CACHE.get(sl_ch or app_ch) or {}
                cf_q = dict(cached.get("quals") or {})
            pick = _pick_best_quality_url(cf_q, q) if cf_q else None
            if pick:
                url = pick
        bk = next((u for u in bks if not _is_cloudfront_dvr_live_url(u)), None) or fb_bk
        return url, bk, "slot_cloudfront"

    # Stream live 2s: su cambio qualità serve l'URL della NUOVA qualità (dalla mappa app),
    # altrimenti si riapre esattamente la sorgente che il proxy sta servendo pulita adesso.
    if quality_change and fb_url:
        return fb_url, fb_bk, "app_state_quality"
    return act, (bks[0] if bks else fb_bk), "slot_active"


def _register_live_quals_meta(self_eng, channel, quals_map, backups_map=None, created_ts=0.0):
    ch = str(channel or "").strip().lower()
    if not ch:
        return
    with _URL_META_LOCK:
        if len(_URL_CHANNEL_MAP) > 320:
            for _k in list(_URL_CHANNEL_MAP.keys())[:160]:
                _URL_CHANNEL_MAP.pop(_k, None)
        for m in (quals_map, backups_map):
            if isinstance(m, dict):
                for q_lbl, u in m.items():
                    if u:
                        _URL_CHANNEL_MAP[str(u)] = {
                            "channel": ch,
                            "quality": str(q_lbl or ""),
                            "engine": self_eng,
                            "created_ts": float(created_ts or 0.0),
                        }


def _infer_slot_channel_and_engine(self_srv, slot):
    if not isinstance(slot, dict):
        return "", "", None
    ch = str(slot.get("channel") or "").strip().lower()
    pref_q = str(slot.get("preferred_q") or "").strip()
    eng = slot.get("engine_ref")
    urls_try = [slot.get("active_url"), slot.get("primary_url")] + list(slot.get("backup_urls") or [])
    with _URL_META_LOCK:
        for u in urls_try:
            if not u:
                continue
            meta = _URL_CHANNEL_MAP.get(str(u))
            if isinstance(meta, dict):
                if not ch:
                    ch = str(meta.get("channel") or "").strip().lower()
                if not pref_q:
                    pref_q = str(meta.get("quality") or "").strip()
                if eng is None:
                    eng = meta.get("engine")
                if ch and eng is not None:
                    break
    if not ch:
        import re as _re_ch
        for u in urls_try:
            s_u = str(u or "")
            m1 = _re_ch.search(r"/live/([a-z0-9_]{2,30})(?:\?|$|/)", s_u, _re_ch.I)
            if m1:
                ch = m1.group(1).lower()
                break
            m2 = _re_ch.search(r"/hls/([a-z0-9_]{2,30})\.m3u8", s_u, _re_ch.I)
            if m2:
                ch = m2.group(1).lower()
                break
    return ch, pref_q, eng


def _parse_iso_utc_safe(iso_str):
    if not iso_str:
        return 0.0
    try:
        fn = getattr(getattr(_state, "core", None), "AdStripperHLSServer", None)
        if fn is not None and hasattr(fn, "_parse_iso_utc_ts"):
            val = fn._parse_iso_utc_ts(iso_str)
            if val:
                return float(val)
    except Exception:
        pass
    try:
        from datetime import datetime, timezone
        s = str(iso_str).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return float(dt.timestamp())
    except Exception:
        return 0.0


def _resolve_ongoing_cloudfront_live_quals(self_eng, channel, force_refresh=False):
    """Risolve lo stream CloudFront Live-Edge 1080p60 (`index-dvr.m3u8` attivo senza `#EXT-X-ENDLIST`):
    ~2.5s dalla diretta reale, 179 Mbps su AWS CloudFront, 0% pre-roll e 0% mid-roll per l'intera live."""
    import time
    import urllib.parse
    from concurrent.futures import ThreadPoolExecutor

    ch = str(channel or "").strip().lower()
    if not ch or self_eng is None:
        return {}, 0.0
    now_m = time.monotonic()
    if not force_refresh:
        with _URL_META_LOCK:
            cached = _CF_LIVE_CACHE.get(ch)
            if isinstance(cached, dict) and (now_m - float(cached.get("ts_mono") or 0.0)) < 240.0:
                q_c = cached.get("quals") or {}
                if q_c:
                    return dict(q_c), float(cached.get("created_ts") or 0.0)

    try:
        q_gql = {
            "query": """
            query GetLiveCloudFrontEdge($login: String!) {
              user(login: $login) {
                stream { id createdAt }
                videos(first: 1, type: ARCHIVE, sort: TIME) {
                  edges {
                    node {
                      id
                      createdAt
                      seekPreviewsURL
                      broadcastType
                    }
                  }
                }
              }
            }
            """,
            "variables": {"login": ch},
        }
        data = self_eng.gql_post(q_gql, use_auth=False)
        u = ((data or {}).get("data") or {}).get("user") or {}
        st = u.get("stream")
        edges = ((u.get("videos") or {}).get("edges") or [])
        if not st or not edges or not edges[0].get("node"):
            return {}, 0.0
        node = edges[0]["node"]
        if str(node.get("broadcastType") or "ARCHIVE").upper() != "ARCHIVE":
            return {}, 0.0
        seek_url = str(node.get("seekPreviewsURL") or "").strip()
        if not seek_url:
            return {}, 0.0
        st_id = str(st.get("id") or "").strip()
        st_ts = _parse_iso_utc_safe(st.get("createdAt"))
        vd_ts = _parse_iso_utc_safe(node.get("createdAt"))
        id_matches = bool(st_id and f"_{st_id}_" in seek_url)
        ts_matches = bool(st_ts > 0 and vd_ts > 0 and abs(vd_ts - st_ts) <= 900.0)
        if not (id_matches or ts_matches):
            return {}, 0.0

        parsed = urllib.parse.urlparse(seek_url)
        path_parts = [p for p in (parsed.path or "").split("/") if p]
        if not parsed.scheme or not parsed.netloc or not path_parts:
            return {}, 0.0
        base_cf = f"{parsed.scheme}://{parsed.netloc}/{path_parts[0]}"
        chunked_url = f"{base_cf}/chunked/index-dvr.m3u8"

        r_src = self_eng.session.get(chunked_url, headers={"Cache-Control": "no-cache"}, timeout=(2.0, 3.4))
        txt_src = r_src.text or ""
        if r_src.status_code != 200 or "#EXTM3U" not in txt_src or "#EXTINF:" not in txt_src or "#EXT-X-ENDLIST" in txt_src:
            return {}, 0.0

        extra_candidates = [
            ("720p60", "720p60"),
            ("720p30", "720p30"),
            ("480p30", "480p30"),
            ("360p30", "360p30"),
            ("160p30", "160p30"),
            ("Audio Only", "audio_only"),
        ]

        def _probe_cf_q(item):
            lbl, folder = item
            u_q = f"{base_cf}/{folder}/index-dvr.m3u8"
            try:
                rh = self_eng.session.head(u_q, timeout=(1.5, 2.0))
                if rh.status_code == 200:
                    return lbl, u_q
            except Exception:
                pass
            return None

        found = {"1080p60 (Source)": chunked_url}
        with ThreadPoolExecutor(max_workers=6) as ex:
            for res_q in ex.map(_probe_cf_q, extra_candidates):
                if res_q:
                    found[res_q[0]] = res_q[1]

        norm_found = _normalize_quals_map(found)
        created_base = vd_ts if vd_ts > 0 else st_ts
        with _URL_META_LOCK:
            _CF_LIVE_CACHE[ch] = {
                "ts_mono": time.monotonic(),
                "stream_id": st_id,
                "created_ts": created_base,
                "quals": dict(norm_found),
            }
        _register_live_quals_meta(self_eng, ch, norm_found, created_ts=created_base)
        return norm_found, created_base
    except Exception:
        return {}, 0.0


def _cf_peek_cached_quals(channel, max_age=_CF_CACHE_STALE_MAX_SEC):
    """Legge la risoluzione CloudFront in cache SENZA rete e SENZA il TTL da 240s di `_resolve_...`."""
    import time
    ch = str(channel or "").strip().lower()
    if not ch:
        return {}, 0.0
    with _URL_META_LOCK:
        cached = _CF_LIVE_CACHE.get(ch)
        if isinstance(cached, dict):
            q_c = cached.get("quals") or {}
            if q_c and (time.monotonic() - float(cached.get("ts_mono") or 0.0)) <= float(max_age):
                return dict(q_c), float(cached.get("created_ts") or 0.0)
    return {}, 0.0


def _cf_prewarm_async(self_eng, channel, reason="open"):
    """Pre-scalda in background la risoluzione CloudFront Live-Edge all'apertura di un canale, cosi' il bridge
    (mid-roll/pre-roll IVS) trova l'URL gia' in RAM a 0ms invece di spendere 1-3s di GQL+HEAD mentre l'ad e' in corso."""
    import time
    ch = str(channel or "").strip().lower()
    if not ch or self_eng is None:
        return False
    now_m = time.monotonic()
    with _CF_PREWARM_LOCK:
        if ch in _CF_PREWARM_INFLIGHT:
            return False
        if now_m < float(_CF_PREWARM_NEG.get(ch) or 0.0):
            return False
        q_ok, _cts = _cf_peek_cached_quals(ch, max_age=200.0)
        if q_ok:
            return False
        _CF_PREWARM_INFLIGHT.add(ch)

    def _run():
        t0 = time.monotonic()
        ok = False
        try:
            q_res, _c = _resolve_ongoing_cloudfront_live_quals(self_eng, ch, force_refresh=False)
            ok = bool(q_res)
        except Exception:
            ok = False
        finally:
            with _CF_PREWARM_LOCK:
                _CF_PREWARM_INFLIGHT.discard(ch)
                if not ok:
                    _CF_PREWARM_NEG[ch] = time.monotonic() + _CF_PREWARM_NEG_SEC
                else:
                    _CF_PREWARM_NEG.pop(ch, None)
        try:
            from .live_diagnostics import live_diag_record_proxy_note
            live_diag_record_proxy_note(
                "CF_PREWARM",
                f"{reason}: {'CloudFront pronto' if ok else 'nessuno stream CloudFront disponibile'} in {(time.monotonic() - t0) * 1000.0:.0f}ms",
                ok=bool(ok),
                resolve_ms=round((time.monotonic() - t0) * 1000.0, 1),
            )
        except Exception:
            pass

    try:
        _dvr_pf_th.Thread(target=_run, daemon=True, name="twixy_cf_prewarm").start()
        return True
    except Exception:
        with _CF_PREWARM_LOCK:
            _CF_PREWARM_INFLIGHT.discard(ch)
        return False


def _cf_in_quiet_window(slot, now_m):
    """True se il manifest CloudFront NON puo' essere cambiato (appena visto un NUOVO segmento: il prossimo arriva ~1 durata dopo).
    La finestra vale solo dopo una TRANSIZIONE osservata di coda (fase nota). Scade da sola a ~72% del segmento e dopo
    il polling resta veloce FINCHE' il nuovo segmento non compare: nessun buco se CloudFront pubblica in ritardo."""
    if not isinstance(slot, dict):
        return False
    t_ph = float(slot.get("_cf_phase_mono") or 0.0)
    if t_ph <= 0.0:
        return False
    dur = max(2.0, float(slot.get("_cf_seg_dur") or 10.0))
    return (float(now_m) - t_ph) < (_CF_QUIET_FRACTION * dur)


def _fetch_sliding_cloudfront_m3u8(self_srv, cf_url, slot=None, keep_count=3):
    """Trasforma `index-dvr.m3u8` (EVENT) di CloudFront in una playlist Live HLS RFC-8216 a finestra scorrevole
    (ultimi 3 segmenti, sequenza monotona, PDT sintetico coerente, 0 ads, compatibile al 100% con MPV e LibVLC)."""
    import math
    import time
    import urllib.parse
    from datetime import datetime, timezone

    now_m = time.monotonic()
    if isinstance(slot, dict):
        c_u = str(slot.get("_cf_cached_url") or "")
        c_t = str(slot.get("_cf_cached_m3u8") or "")
        c_m = float(slot.get("_cf_cached_mono") or 0.0)
        if c_u == str(cf_url) and c_t:
            # Polling ADATTIVO: l'index-dvr.m3u8 cresce con la durata della live (migliaia di segmenti su maratone da 8-10h),
            # quindi dentro la finestra "quieta" dopo un nuovo segmento NON si scarica nulla; fuori finestra si campiona
            # ogni 0.45s finche' il nuovo segmento non compare (con CF in ritardo la finestra non si chiude mai).
            seg_dur_c = max(2.0, float(slot.get("_cf_seg_dur") or 10.0))
            floor_iv = _CF_FAST_POLL_SEC
            if (now_m - float(slot.get("_cf_tail_changed_mono") or c_m)) > (3.0 * seg_dur_c):
                floor_iv = _CF_STUCK_POLL_SEC
            if _cf_in_quiet_window(slot, now_m) or (now_m - c_m) < floor_iv:
                return c_t, int(slot.get("_cf_cached_cnt") or 3), False

    req_headers = {"Cache-Control": "no-cache"}
    if isinstance(slot, dict) and str(slot.get("_cf_cached_url") or "") == str(cf_url) and slot.get("_cf_cached_m3u8") and slot.get("_cf_etag"):
        # GET condizionale: il fast-poll attorno al confine del segmento costa ~0 (304 senza corpo) invece di riscaricare
        # un index-dvr.m3u8 da centinaia di KB su maratone da 8-10h.
        req_headers["If-None-Match"] = str(slot.get("_cf_etag"))
    r = self_srv.http.get(cf_url, headers=req_headers, timeout=(2.0, 4.2))
    if r.status_code == 304 and isinstance(slot, dict) and slot.get("_cf_cached_m3u8"):
        slot["_cf_cached_mono"] = time.monotonic()
        return str(slot.get("_cf_cached_m3u8")), int(slot.get("_cf_cached_cnt") or 3), False
    if r.status_code != 200:
        return "", 0, False
    try:
        if isinstance(slot, dict):
            slot["_cf_etag"] = str((getattr(r, "headers", None) or {}).get("ETag") or "")
    except Exception:
        pass
    raw_txt = r.text or ""
    if "#EXTM3U" not in raw_txt or "#EXT-X-ENDLIST" in raw_txt:
        return "", 0, False

    created_ts = 0.0
    if isinstance(slot, dict):
        created_ts = float(slot.get("_cf_created_ts") or 0.0)
    if created_ts <= 0.0:
        with _URL_META_LOCK:
            meta = _URL_CHANNEL_MAP.get(str(cf_url))
            if isinstance(meta, dict):
                created_ts = float(meta.get("created_ts") or 0.0)

    tdtg_ts = 0.0
    base_media_seq = 0
    target_dur = 12
    map_uri = ""
    segs = []  # (dur_float, inf_line, abs_seg_url, cum_start_sec)
    cum_sec = 0.0
    cur_dur = 10.0

    for ln in raw_txt.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith("#EXT-X-TARGETDURATION:"):
            try:
                target_dur = max(10, int(math.ceil(float(s.split(":", 1)[1].strip()))))
            except Exception:
                target_dur = 12
        elif s.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                base_media_seq = int(s.split(":", 1)[1].strip())
            except Exception:
                base_media_seq = 0
        elif s.startswith("#ID3-EQUIV-TDTG:"):
            tdtg_ts = _parse_iso_utc_safe(s.split(":", 1)[1].strip())
        elif s.startswith("#EXT-X-MAP:"):
            import re as _re_m
            m_u = _re_m.search(r'URI="([^"]+)"', s)
            if m_u:
                map_uri = urllib.parse.urljoin(cf_url, m_u.group(1))
        elif s.startswith("#EXTINF:"):
            try:
                cur_dur = max(0.5, float(s[len("#EXTINF:") :].split(",", 1)[0].strip()))
            except Exception:
                cur_dur = 10.0
        elif not s.startswith("#"):
            abs_u = urllib.parse.urljoin(cf_url, s)
            segs.append((cur_dur, f"#EXTINF:{cur_dur:.3f},live", abs_u, cum_sec))
            cum_sec += cur_dur

    if not segs:
        return "", 0, False

    if created_ts <= 0.0 and tdtg_ts > 0.0:
        created_ts = tdtg_ts - cum_sec
        if isinstance(slot, dict) and created_ts > 0.0:
            slot["_cf_created_ts"] = created_ts

    k = max(3, int(keep_count or 3))
    tail = segs[-k:]
    dropped = max(0, len(segs) - len(tail))
    eff_seq = base_media_seq + dropped
    max_tail_dur = max((it[0] for it in tail), default=10.0)
    eff_td = max(target_dur, int(math.ceil(max_tail_dur)))

    out = [
        "#EXTM3U",
        "#EXT-X-VERSION:6" if map_uri else "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{eff_td}",
        f"#EXT-X-MEDIA-SEQUENCE:{eff_seq}",
    ]
    if map_uri:
        out.append(f'#EXT-X-MAP:URI="{map_uri}"')

    for dur_f, inf_ln, seg_u, start_off in tail:
        if created_ts > 0.0:
            pdt_iso = datetime.fromtimestamp(created_ts + start_off, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            out.append(f"#EXT-X-PROGRAM-DATE-TIME:{pdt_iso}")
        out.append(inf_ln)
        out.append(seg_u)

    m3u8_out = "\n".join(out) + "\n"
    if isinstance(slot, dict):
        now_c = time.monotonic()
        tail_u = str(tail[-1][2])
        prev_state = slot.get("_cf_tail_state")
        if not (isinstance(prev_state, tuple) and prev_state[0] == str(cf_url) and prev_state[1] == tail_u):
            # Coda cambiata: se prima c'era una coda DELLO STESSO stream e' una vera transizione (fase nota)
            if isinstance(prev_state, tuple) and prev_state[0] == str(cf_url):
                slot["_cf_phase_mono"] = now_c
            else:
                slot["_cf_phase_mono"] = 0.0
            slot["_cf_tail_state"] = (str(cf_url), tail_u)
            slot["_cf_tail_changed_mono"] = now_c
        slot["_cf_seg_dur"] = float(tail[-1][0])
        slot["_cf_cached_url"] = str(cf_url)
        slot["_cf_cached_m3u8"] = m3u8_out
        slot["_cf_cached_mono"] = now_c
        slot["_cf_cached_cnt"] = len(tail)
    return m3u8_out, len(tail), False

def _install_resilient_dns_cache():
    """Installa una cache DNS thread-safe + fallback DoH HTTPS su IP (1.1.1.1 / 8.8.8.8) per azzerare
    gli errori `getaddrinfo failed` (Errno 11001) e gli stalli UDP di 2-5s dovuti a packet loss."""
    import json as _j_dns
    import socket as _sock
    import ssl as _ssl
    import time as _t_dns
    import urllib.parse as _up_dns
    import urllib.request as _ur_dns

    if getattr(_state, "_resilient_dns_installed", False):
        return
    _state._resilient_dns_installed = True
    _orig_gai = _sock.getaddrinfo
    _dns_lock = _dvr_pf_th.Lock()
    _dns_cache = {}  # key -> (expire_mono, res_list)

    def _doh_lookup_ipv4(hostname):
        ssl_ctx = _ssl.create_default_context()
        ssl_ctx.check_hostname = False
        endpoints = (
            (f"https://1.1.1.1/dns-query?name={_up_dns.quote(hostname)}&type=A", "cloudflare-dns.com"),
            (f"https://8.8.8.8/resolve?name={_up_dns.quote(hostname)}&type=A", "dns.google"),
        )
        for url_doh, host_hdr in endpoints:
            try:
                req = _ur_dns.Request(
                    url_doh,
                    headers={"Accept": "application/dns-json", "Host": host_hdr, "User-Agent": "Mozilla/5.0"},
                )
                with _ur_dns.urlopen(req, timeout=2.2, context=ssl_ctx) as resp:
                    data = _j_dns.loads(resp.read().decode("utf-8", errors="ignore"))
                ips = [
                    str(ans.get("data") or "").strip()
                    for ans in (data.get("Answer") or [])
                    if int(ans.get("type") or 0) == 1 and ans.get("data")
                ]
                if ips:
                    return ips
            except Exception:
                pass
        return []

    def _resilient_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        h_str = str(host or "").strip() if isinstance(host, str) else ""
        if not h_str or h_str in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or h_str.replace(".", "").isdigit():
            return _orig_gai(host, port, family, type, proto, flags)
        key = (h_str.lower(), port, family, type, proto, flags)
        now_m = _t_dns.monotonic()
        stale_res = None
        with _dns_lock:
            ent = _dns_cache.get(key)
            if ent is not None:
                exp_m, cached_val = ent
                if now_m < exp_m and cached_val:
                    return list(cached_val)
                stale_res = cached_val
        last_exc = None
        for attempt in range(2):
            try:
                res = _orig_gai(host, port, family, type, proto, flags)
                if res:
                    with _dns_lock:
                        if len(_dns_cache) > 512:
                            _dns_cache.clear()
                        _dns_cache[key] = (_t_dns.monotonic() + 600.0, list(res))
                    return res
            except _sock.gaierror as exc:
                last_exc = exc
                if attempt == 0:
                    _t_dns.sleep(0.04)
        if stale_res:
            return list(stale_res)
        if family in (0, _sock.AF_INET):
            ips = _doh_lookup_ipv4(h_str)
            out_doh = []
            for ip in ips[:3]:
                try:
                    out_doh.extend(_orig_gai(ip, port, _sock.AF_INET, type, proto, flags))
                except Exception:
                    pass
            if out_doh:
                with _dns_lock:
                    _dns_cache[key] = (_t_dns.monotonic() + 600.0, list(out_doh))
                return out_doh
        if last_exc is not None:
            raise last_exc
        return _orig_gai(host, port, family, type, proto, flags)

    _sock.getaddrinfo = _resilient_getaddrinfo


_install_resilient_dns_cache()


def _patch_http_resilience(session_obj):
    _install_resilient_dns_cache()
    if session_obj is None:
        return
    try:
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        retry_cfg = Retry(
            total=4,
            connect=4,
            read=4,
            status=3,
            backoff_factor=0.12,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset(["GET", "HEAD", "POST"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(pool_connections=32, pool_maxsize=64, max_retries=retry_cfg)
        session_obj.mount("https://", adapter)
        session_obj.mount("http://", adapter)
    except Exception:
        pass

def _trim_live_tail_preserve_map(m3u8_text, keep_count):
    """Taglia la playlist HLS agli ultimi `keep_count` segmenti preservando SEMPRE
    `#EXT-X-MAP:` e `#EXT-X-KEY:` (critico per stream fMP4 `.mp4` su Twitch, altrimenti
    FFmpeg/MPV fallisce con `avformat_open_input() failed` e resta su schermo nero)."""
    keep_n = max(1, int(keep_count or 4))
    if not m3u8_text or "#EXTM3U" not in str(m3u8_text):
        return m3u8_text
    lines = str(m3u8_text).splitlines()
    header = []
    segs = []  # (tags_list, seg_uri, active_map, active_key)
    cur_tags = []
    in_segs = False
    active_map = ""
    active_key = ""
    for ln in lines:
        st = ln.strip()
        if not st:
            continue
        if st.startswith("#EXT-X-MAP:"):
            active_map = ln
            in_segs = True
            cur_tags.append(ln)
        elif st.startswith("#EXT-X-KEY:"):
            active_key = ln
            in_segs = True
            cur_tags.append(ln)
        elif st.startswith("#EXT-X-PROGRAM-DATE-TIME:") or st.startswith("#EXTINF:") or st.startswith("#EXT-X-DISCONTINUITY"):
            in_segs = True
            cur_tags.append(ln)
        elif st.startswith("#"):
            if in_segs:
                cur_tags.append(ln)
            else:
                header.append(ln)
        else:
            in_segs = True
            cur_tags.append(ln)
            segs.append((cur_tags, st, active_map, active_key))
            cur_tags = []
    if len(segs) <= keep_n:
        return m3u8_text
    dropped = len(segs) - keep_n
    keep = list(segs[-keep_n:])
    # Re-inietta #EXT-X-MAP / #EXT-X-KEY attivi sul primo segmento mantenuto se sono stati tagliati con i segmenti precedenti
    first_tags, first_uri, first_map, first_key = keep[0]
    prefix_tags = []
    if first_key and not any(t.strip().startswith("#EXT-X-KEY:") for t in first_tags):
        prefix_tags.append(first_key)
    if first_map and not any(t.strip().startswith("#EXT-X-MAP:") for t in first_tags):
        prefix_tags.append(first_map)
    if prefix_tags:
        keep[0] = (prefix_tags + list(first_tags), first_uri, first_map, first_key)
    new_header = []
    for hln in header:
        hst = hln.strip()
        if hst.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                raw_seq = int(hst.split(":", 1)[1].strip())
                new_header.append(f"#EXT-X-MEDIA-SEQUENCE:{raw_seq + dropped}")
            except Exception:
                new_header.append(hln)
        else:
            new_header.append(hln)
    out = list(new_header)
    for t_list, _, _, _ in keep:
        out.extend(t_list)
    if cur_tags:
        out.extend(cur_tags)
    return "\n".join(out)


def _xtra_trim_live_tail_segments(m3u8_text, keep_count):
    # Xtra-style: mantieni almeno 6 segmenti HLS (~12s) in modalità standard preservando sempre #EXT-X-MAP (fMP4)
    return _trim_live_tail_preserve_map(m3u8_text, max(6, int(keep_count or 6)))

def _redesigned_ad_parse_segs(raw_text, base_url=""):
    try:
        segs = _state.orig._orig_ad_parse_segs(raw_text, base_url=base_url)
    except TypeError:
        segs = _state.orig._orig_ad_parse_segs(raw_text)
    try:
        disc_flags = []
        pending_disc = False
        for ln in str(raw_text or "").splitlines():
            s = ln.strip()
            if not s:
                continue
            if s.startswith("#EXT-X-DISCONTINUITY") and not s.startswith("#EXT-X-DISCONTINUITY-SEQUENCE"):
                pending_disc = True
            elif not s.startswith("#"):
                disc_flags.append(pending_disc)
                pending_disc = False
        if len(disc_flags) == len(segs):
            for ent, df in zip(segs, disc_flags):
                if isinstance(ent, dict):
                    ent["disc"] = bool(df)
    except Exception:
        pass
    return segs

def _redesigned_ad_set_live_delay_ms(self_srv, ms):
    if getattr(self_srv, "_turbo_zero_delay", False):
        return _state.orig._orig_ad_set_live_delay_ms(self_srv, max(150, int(ms or 150)))
    return _state.orig._orig_ad_set_live_delay_ms(self_srv, max(1000, int(ms or 1000)))

def _xtra_absolutize_and_filter_m3u8(raw_text, base_url, prefetch_limit=1):
    # Traccia URL ancora in #EXT-X-TWITCH-PREFETCH (non finalizzati su CDN) per non sporcare il buffer DVR
    try:
        pf_found = set()
        fin_found = set()
        expect_fin = False
        for _ln in (raw_text or "").splitlines():
            _s = _ln.strip()
            if not _s:
                continue
            if _s.startswith("#EXT-X-TWITCH-PREFETCH:"):
                _u = _s.split(":", 1)[1].strip()
                if _u:
                    pf_found.add(_dvr_pf_up.urljoin(base_url, _u) if base_url else _u)
            elif _s.startswith("#EXTINF:"):
                expect_fin = True
            elif not _s.startswith("#"):
                if expect_fin or ".ts" in _s.lower() or ".m4s" in _s.lower() or ".mp4" in _s.lower():
                    fin_found.add(_dvr_pf_up.urljoin(base_url, _s) if base_url else _s)
                expect_fin = False
        with _state.DVR_PREFETCH_LOCK:
            _state.DVR_ACTIVE_PREFETCH_URLS.difference_update(fin_found)
            for _pu in pf_found:
                if _pu not in fin_found:
                    _state.DVR_ACTIVE_PREFETCH_URLS.add(_pu)
            if len(_state.DVR_ACTIVE_PREFETCH_URLS) > 300:
                while len(_state.DVR_ACTIVE_PREFETCH_URLS) > 200:
                    _state.DVR_ACTIVE_PREFETCH_URLS.pop()
    except Exception:
        pass

    # Pre-filtra anche i titoli ad esatti e marcatori stitched-ad (Amazon / Adform / DCM / Twitch ad breaks)
    import re as _re_ad
    import time as _t_ad
    cleaned_lines = []
    skip_next_uri = False
    in_ad_daterange = False
    had_xtra_ad = False
    raw_media_seq = None
    ad_segs_cnt = 0
    ad_segs_dur = 0.0
    ad_daterange_dur = 0.0
    total_raw_segs = 0
    pending_seg_dur = 2.0
    pending_seg_is_ad = False
    last_seg_was_ad = False
    last_raw_abs_uri = ""
    raw_lines = (raw_text or "").splitlines()
    for ln in raw_lines:
        s = ln.strip()
        s_low = s.lower()
        if s.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                raw_media_seq = int(s.split(":", 1)[1].strip())
            except Exception:
                pass
        if s.startswith("#EXT-X-DATERANGE:"):
            if (
                "twitch-stitched-ad" in s_low
                or "stitched-ad" in s_low
                or "x-tv-twitch-ad-" in s_low
                or 'class="twitch-ad' in s_low
            ):
                had_xtra_ad = True
                in_ad_daterange = True
                m_dur = _re_ad.search(r'(?:PLANNED-)?DURATION=([0-9]+(?:\.[0-9]+)?)', s, _re_ad.I)
                if m_dur:
                    try:
                        ad_daterange_dur = max(ad_daterange_dur, float(m_dur.group(1)))
                    except Exception:
                        pass
                continue
            elif "twitch-live" in s_low or "class=\"twitch-stream" in s_low:
                in_ad_daterange = False
        if s and not s.startswith("#") and not s_low.startswith("http://127.0.0.1"):
            total_raw_segs += 1
            last_raw_abs_uri = _dvr_pf_up.urljoin(base_url, s) if base_url else s
            last_seg_was_ad = bool(pending_seg_is_ad)
            pending_seg_is_ad = False
        if skip_next_uri:
            if not s or s.startswith("#"):
                if s.startswith("#EXTINF:") or s.startswith("#EXT-X-MAP:") or s.startswith("#EXT-X-KEY:"):
                    skip_next_uri = False
                else:
                    continue
            else:
                skip_next_uri = False
                continue
        if s.startswith("#EXTINF:") and "," in s:
            try:
                pending_seg_dur = max(0.0, float(s[len("#EXTINF:"):].split(",", 1)[0].strip()))
            except Exception:
                pending_seg_dur = 2.0
            title_raw = s.split(",", 1)[1].strip().lower()
            title_prefix = title_raw.split("|", 1)[0].strip()
            if (
                title_prefix in ("amazon", "adform", "dcm", "ad", "preroll", "midroll")
                or "amazon" in title_prefix
                or "stitched-ad" in title_raw
                or "|ad|" in title_raw
                or (in_ad_daterange and title_prefix != "live")
            ):
                # Rimuovi anche PDT/DISCONTINUITY appesi immediatamente prima del segmento ad scartato
                while cleaned_lines:
                    prev_s = cleaned_lines[-1].strip()
                    if prev_s.startswith("#EXT-X-PROGRAM-DATE-TIME:") or prev_s == "#EXT-X-DISCONTINUITY":
                        cleaned_lines.pop()
                    else:
                        break
                ad_segs_cnt += 1
                ad_segs_dur += pending_seg_dur
                pending_seg_is_ad = True
                skip_next_uri = True
                had_xtra_ad = True
                continue
            elif title_prefix == "live":
                in_ad_daterange = False
                pending_seg_is_ad = False
        cleaned_lines.append(ln)
    t_lvl = int(getattr(_state, "ACTIVE_TURBO_LEVEL", 0) or 0)
    eff_pf_limit = 2 if t_lvl >= 2 else (1 if t_lvl == 1 else 0)
    filtered_text, clean_count, had_ads = _state.orig._orig_abs_filter_m3u8(
        "\n".join(cleaned_lines), base_url, prefetch_limit=eff_pf_limit
    )
    any_ads = bool(had_ads or had_xtra_ad)
    if base_url:
        extra_stripped = max(0, total_raw_segs - int(clean_count or 0) - ad_segs_cnt)
        tot_ad_segs = ad_segs_cnt + extra_stripped
        tot_ad_dur = round(max(ad_segs_dur + extra_stripped * 2.0, ad_daterange_dur), 2) if any_ads else 0.0
        tail_ad = bool(
            last_seg_was_ad
            or (any_ads and last_raw_abs_uri and last_raw_abs_uri not in str(filtered_text or ""))
        )
        # Ad-pod ANNUNCIATO ma senza ancora segmenti ad (EXT-X-DATERANGE stitched-ad a fine manifest, nessun segmento "live"
        # dopo): il contenuto pulito sta per finire -> e' gia' una coda ad. Senza questo il bridge scattava solo a ad finita.
        ad_pending_no_segs = bool(had_xtra_ad and in_ad_daterange and ad_segs_cnt == 0)
        if had_xtra_ad and in_ad_daterange:
            tail_ad = True
        with _URL_META_LOCK:
            if len(_URL_AD_DIAG_MAP) > 128:
                for _ka in list(_URL_AD_DIAG_MAP.keys())[:64]:
                    _URL_AD_DIAG_MAP.pop(_ka, None)
            _URL_AD_DIAG_MAP[str(base_url)] = {
                "mono": _t_ad.monotonic(),
                "media_sequence": raw_media_seq,
                "ad_segs": int(tot_ad_segs),
                "ad_dur_sec": tot_ad_dur,
                "tail_is_ad": tail_ad,
                "ad_pending_no_segs": ad_pending_no_segs,
            }
    # Evita doppi tag #EXT-X-DISCONTINUITY consecutivi che causano desync A/V in VLC/MPV
    dedup = []
    prev_disc = False
    for ln in (filtered_text or "").splitlines():
        st = ln.strip()
        if st == "#EXT-X-DISCONTINUITY":
            if prev_disc:
                continue
            prev_disc = True
        elif st.startswith("#EXTINF:") or (st and not st.startswith("#")):
            prev_disc = False
        dedup.append(ln)
    return "\n".join(dedup), clean_count, any_ads


def _quality_sort_key(name):
    import re as _re
    s = str(name or "").strip().lower()
    if not s or "audio" in s or s == "stream":
        return (0, 0)
    is_src = 1 if ("source" in s or "chunked" in s or "best" in s) else 0
    m = _re.search(r"(\d{3,4})p(\d{2,3})?", s)
    if m:
        return (int(m.group(1)), int(m.group(2) or 30) + is_src)
    if is_src:
        return (2000, 60)
    return (1, 0)


def _normalize_quals_map(q_map):
    """Rimuove eventuale voce 'Stream' audio-only spuria e ordina strettamente dalla qualità massima alla minima."""
    if not isinstance(q_map, dict) or not q_map:
        return {}
    cleaned = {k: v for k, v in q_map.items() if k and v}
    if "Stream" in cleaned and len(cleaned) > 1:
        cleaned.pop("Stream", None)
    ordered = sorted(cleaned.items(), key=lambda kv: _quality_sort_key(kv[0]), reverse=True)
    return dict(ordered)


def _xtra_fetch_via_stream_proxy(self_eng, channel):
    # Parallel race su eu/eu2.luminous.dev (timeout 2.6s), poi as.luminous.dev, poi fallback core
    import queue
    import threading

    qs = "allow_source=true&allow_audio_only=true&fast_bread=true&supported_codecs=h264"
    win_q = queue.Queue()
    stop_ev = threading.Event()

    def _probe_host(host):
        if stop_ev.is_set():
            return
        try:
            r = self_eng.session.get(f"https://{host}/live/{channel}?{qs}", timeout=3.8)
            if not stop_ev.is_set() and r.status_code == 200 and "#EXTM3U" in (r.text or ""):
                quals = _normalize_quals_map(self_eng.parse_m3u8_variants(r.text))
                if quals:
                    win_q.put((quals, "🛡️ 0 Ads • Proxy"))
                    stop_ev.set()
        except Exception:
            pass

    threads = [threading.Thread(target=_probe_host, args=(h,), daemon=True) for h in ("eu.luminous.dev", "eu2.luminous.dev")]
    for t in threads:
        t.start()

    try:
        return win_q.get(timeout=4.0)
    except queue.Empty:
        stop_ev.set()

    try:
        r = self_eng.session.get(f"https://as.luminous.dev/live/{channel}?{qs}", timeout=3.8)
        if r.status_code == 200 and "#EXTM3U" in (r.text or ""):
            quals = _normalize_quals_map(self_eng.parse_m3u8_variants(r.text))
            if quals:
                return quals, "🛡️ 0 Ads • Proxy"
    except Exception:
        pass
    quals, lbl = _state.orig._orig_fetch_xtra_proxy(self_eng, channel)
    return (_normalize_quals_map(quals) or None), lbl

def _xtra_fetch_via_gql_usher(self_eng, channel, player_types=("embed", "popout", "site"), anonymous=True):
    # Logica Xtra PlayerRepository.kt + VideoSwap + Console PS4: supporta sia stringhe ("popout"/"embed"/"site")
    # sia tuple esplicite (platform, playerType) es. ("ps4", "site") che restituisce 1080p60 con 0 pre-roll ad a t=0s!
    import random, uuid, urllib.parse
    gql_query = """
    query StreamPlaybackAccessToken($login: String!, $platform: String!, $playerType: String!) {
      streamPlaybackAccessToken(channelName: $login, params: {platform: $platform, playerBackend: "mediaplayer", playerType: $playerType}) {
        value
        signature
      }
    }
    """
    pairs = []
    for pt in (player_types or ("embed", "popout", "site")):
        if isinstance(pt, (tuple, list)) and len(pt) >= 2:
            p_plat = str(pt[0]).strip().lower()
            p_type = str(pt[1]).strip().lower()
            if p_plat and p_type:
                pairs.append((p_plat, p_type))
            continue
        pt_l = str(pt).strip().lower()
        if pt_l in ("autoplay", "frontpage"):
            continue
        if pt_l in ("embed", "popout", "site"):
            pairs.append(("web", pt_l))
        else:
            pairs.append(("web", "embed"))
    if not pairs:
        pairs = [("web", "embed"), ("web", "popout"), ("web", "site")]
    for plat, ptype in pairs:
        try:
            dev_id = uuid.uuid4().hex
            headers = {
                "Client-ID": getattr(_state.core, "GQL_CLIENT_ID", "kimne78kx3ncx6brgo4mv6wki5h1ko"),
                "X-Device-Id": dev_id,
                "Content-Type": "application/json",
            }
            if not anonymous and getattr(self_eng, "oauth_token", None):
                headers["Authorization"] = f"OAuth {self_eng.oauth_token}"
            r_gql = self_eng.session.post(
                "https://gql.twitch.tv/gql",
                headers=headers,
                json={
                    "query": gql_query,
                    "variables": {"login": channel, "platform": plat, "playerType": ptype},
                },
                timeout=4.5,
            )
            tok = ((r_gql.json() or {}).get("data") or {}).get("streamPlaybackAccessToken") or {}
            sig = tok.get("signature")
            val = tok.get("value")
            if not sig or not val:
                continue
            q_params = {
                "allow_source": "true",
                "allow_audio_only": "true",
                "fast_bread": "true",
                "include_unavailable": "true",
                "p": str(random.randint(100000, 9999999)),
                "platform": plat,
                "sig": sig,
                "supported_codecs": "h264",
                "token": val,
            }
            if getattr(self_eng, "_turbo_zero_delay", False):
                q_params["low_latency"] = "true"
            params = urllib.parse.urlencode(q_params)
            usher_url = f"https://usher.ttvnw.net/api/channel/hls/{channel}.m3u8?{params}"
            r_u = self_eng.session.get(usher_url, timeout=5.0)
            if r_u.status_code == 200 and "#EXTM3U" in (r_u.text or ""):
                quals = _normalize_quals_map(self_eng.parse_m3u8_variants(r_u.text))
                if quals:
                    return quals, f"🛡️ 0 Ads • Xtra ({plat}/{ptype})"
        except Exception:
            pass
    quals, lbl = _state.orig._orig_fetch_xtra_gql(self_eng, channel, player_types=("embed", "popout", "site"), anonymous=anonymous)
    return (_normalize_quals_map(quals) or None), lbl


def _pick_best_quality_url(q_map, preferred_q, strict_highres=False):
    """Sceglie l'URL della qualita' richiesta; se la chiave non combacia ('1080p60' vs '1080p60 (Source)')
    prende la stessa risoluzione/fps, altrimenti la piu' alta disponibile. Mai downgrade a 480p/360p in ad-break."""
    import re as _re
    if not isinstance(q_map, dict) or not q_map:
        return None
    if preferred_q in q_map and q_map[preferred_q]:
        return q_map[preferred_q]

    def _hf(name):
        s = str(name or "").lower()
        if "audio" in s or s == "stream":
            return (0, 0)
        m = _re.search(r"(\d{3,4})p(\d{2,3})?", s)
        if m:
            return (int(m.group(1)), int(m.group(2) or 30))
        if "source" in s or "chunked" in s or "best" in s:
            return (2000, 60)
        return (1, 0)

    want = _hf(preferred_q)
    ranked = sorted(((k, _hf(k)) for k, v in q_map.items() if v), key=lambda kv: kv[1], reverse=True)
    if not ranked:
        return None
    min_floor_h = 900 if want[0] >= 900 else (720 if want[0] >= 720 else 0)
    if want[0] > 1:
        for k, hf in ranked:
            if hf == want:
                return q_map[k]
        for k, hf in ranked:
            if hf[0] == want[0]:
                return q_map[k]
        for k, hf in ranked:
            if hf[0] <= want[0] and hf[0] > 1:
                if strict_highres and min_floor_h > 0 and hf[0] < min_floor_h:
                    continue
                return q_map[k]
        if strict_highres and min_floor_h > 0 and ranked[0][1][0] < min_floor_h:
            return None
    return q_map[ranked[0][0]]


def _xtra_refresh_slot_urls(self_eng, channel, preferred_q=None):
    """Refresh rapido anti-ad ad alta risoluzione: PS4 1080p60 (0 pre-roll a t=0s) + Proxy Luminous + web/popout in parallelo."""
    import threading
    ch = (channel or "").strip().lower()
    if not ch:
        return None, []
    box = {}

    def _get_ps4():
        try:
            q_map, _ = _xtra_fetch_via_gql_usher(self_eng, ch, player_types=(("ps4", "site"), ("ps4", "embed")), anonymous=True)
            box["ps4"] = _pick_best_quality_url(q_map, preferred_q, strict_highres=True)
        except Exception:
            box["ps4"] = None

    def _get_proxy():
        try:
            p_quals, _ = self_eng._fetch_via_xtra_stream_proxy(ch)
            box["proxy"] = _pick_best_quality_url(p_quals, preferred_q, strict_highres=True)
        except Exception:
            box["proxy"] = None

    t1 = threading.Thread(target=_get_ps4, daemon=True)
    t2 = threading.Thread(target=_get_proxy, daemon=True)
    t1.start()
    t2.start()
    t1.join(timeout=2.4)
    t2.join(timeout=2.0)

    candidates = []
    for key in ("ps4", "proxy"):
        u = box.get(key)
        if u and u not in candidates:
            candidates.append(u)
    if len(candidates) < 2:
        for pt in ("popout", "embed"):
            try:
                q_map, _ = self_eng._fetch_via_xtra_gql_usher(ch, (pt,), anonymous=True)
            except Exception:
                q_map = None
            u = _pick_best_quality_url(q_map, preferred_q, strict_highres=True)
            if u and u not in candidates:
                candidates.append(u)
            if len(candidates) >= 3:
                break
    if not candidates:
        return None, []
    return candidates[0], candidates[1:]


def _filter_highres_backups(primary_quals, backup_sources):
    """Costruisce una mappa di backup rigorosamente alla stessa fascia di qualità massima (zero drop a 480p/360p/audio)."""
    if not isinstance(primary_quals, dict) or not primary_quals:
        return {}
    top_h = max((_parse_quality_height(k) for k in primary_quals), default=0)
    min_h = 900 if top_h >= 900 else (720 if top_h >= 720 else 0)
    merged = {}
    seen_urls = set()
    for tag, q_map in backup_sources:
        if not isinstance(q_map, dict) or not q_map:
            continue
        norm_map = _normalize_quals_map(q_map)
        src_top = max((_parse_quality_height(k) for k in norm_map), default=0)
        # Zero quality loss in ad-break: scarta sorgenti degradate (es. 480p/360p) quando il primary e' HD/FHD
        if min_h > 0 and src_top < min_h:
            continue
        eff_min = min_h
        for k, v in norm_map.items():
            if not v or v in seen_urls:
                continue
            kh = _parse_quality_height(k)
            if kh <= 1:
                continue
            if eff_min > 0 and kh < eff_min:
                continue
            seen_urls.add(v)
            key_out = k if k not in merged else f"{k} ({tag})"
            merged[key_out] = v
    return merged


def _playlist_is_clean_live(self_eng, q_map):
    """Verifica rapida (~150ms) che la playlist primaria top-quality non sia bloccata da pre-roll stitched-ad."""
    if not isinstance(q_map, dict) or not q_map:
        return False
    top_url = next(iter(q_map.values()), None)
    if not top_url:
        return False
    try:
        r = self_eng.session.get(top_url, timeout=2.2)
        if r.status_code != 200 or "#EXTM3U" not in (r.text or ""):
            return False
        _filt, clean_cnt, had_ads = _xtra_absolutize_and_filter_m3u8(r.text, top_url, prefetch_limit=1)
        return (clean_cnt >= 3) and (not had_ads)
    except Exception:
        return False


def _xtra_get_live_stream_qualities(self_eng, channel, mode="proxy_first"):
    """Fetch parallelo ultra-rapido per tutte e 3 le modalità anti-ad (0 ads, 1080p60, backup sempre alla massima qualità)."""
    import threading

    _patch_http_resilience(getattr(self_eng, "session", None))
    ch = str(channel or "").strip().lower()
    if not ch:
        raise RuntimeError("Canale non valido.")

    mode_l = str(mode or "proxy_first").strip().lower()
    res_box = {}

    def _run_proxy():
        try:
            q, b = _xtra_fetch_via_stream_proxy(self_eng, ch)
            res_box["proxy"] = (_normalize_quals_map(q), b)
        except Exception:
            res_box["proxy"] = ({}, None)

    def _run_popout():
        try:
            q, b = _xtra_fetch_via_gql_usher(self_eng, ch, player_types=("popout", "embed"), anonymous=True)
            res_box["popout"] = (_normalize_quals_map(q), b)
        except Exception:
            res_box["popout"] = ({}, None)

    def _run_embed():
        try:
            q, b = _xtra_fetch_via_gql_usher(self_eng, ch, player_types=("embed", "popout"), anonymous=True)
            res_box["embed"] = (_normalize_quals_map(q), b)
        except Exception:
            res_box["embed"] = ({}, None)

    def _run_ps4():
        try:
            q, b = _xtra_fetch_via_gql_usher(self_eng, ch, player_types=(("ps4", "site"), ("ps4", "embed")), anonymous=True)
            res_box["ps4"] = (_normalize_quals_map(q), b)
        except Exception:
            res_box["ps4"] = ({}, None)

    # Avvia primary e backup IN PARALLELO (incluso ps4/site 1080p60 0-pre-roll) per cambio live istantaneo (~0.6-1.8s)
    if mode_l == "proxy_first":
        t1 = threading.Thread(target=_run_proxy, daemon=True)
        t2 = threading.Thread(target=_run_ps4, daemon=True)
        t3 = threading.Thread(target=_run_popout, daemon=True)
        t1.start()
        t2.start()
        t3.start()
        t1.join(timeout=2.6)
        t2.join(timeout=2.0)
        t3.join(timeout=1.4)
        candidates = [
            ("Proxy Luminous", res_box.get("proxy", ({}, None)), "🛡️ 0 Ads • Proxy"),
            ("Xtra PS4", res_box.get("ps4", ({}, None)), "🛡️ 0 Ads • Xtra (ps4/site)"),
            ("Xtra Popout", res_box.get("popout", ({}, None)), "🛡️ 0 Ads • Xtra (web/popout)"),
        ]
    elif mode_l == "direct_embed":
        # Preferisce popout (1080p60) con PS4 + Proxy Luminous pronti in parallelo se Twitch inietta pre-roll
        t1 = threading.Thread(target=_run_popout, daemon=True)
        t2 = threading.Thread(target=_run_ps4, daemon=True)
        t3 = threading.Thread(target=_run_proxy, daemon=True)
        t1.start()
        t2.start()
        t3.start()
        t1.join(timeout=2.6)
        t2.join(timeout=2.0)
        t3.join(timeout=1.4)
        candidates = [
            ("Xtra Embed", res_box.get("popout", ({}, None)), "🛡️ 0 Ads • Xtra (web/popout)"),
            ("Xtra PS4", res_box.get("ps4", ({}, None)), "🛡️ 0 Ads • Xtra (ps4/site)"),
            ("Proxy Luminous", res_box.get("proxy", ({}, None)), "🛡️ 0 Ads • Proxy"),
        ]
    else:  # xtra_direct (Direct Usher)
        t1 = threading.Thread(target=_run_popout, daemon=True)
        t2 = threading.Thread(target=_run_ps4, daemon=True)
        t3 = threading.Thread(target=_run_proxy, daemon=True)
        t4 = threading.Thread(target=_run_embed, daemon=True)
        t1.start()
        t2.start()
        t3.start()
        t4.start()
        t1.join(timeout=2.6)
        t2.join(timeout=2.0)
        t3.join(timeout=1.4)
        t4.join(timeout=1.0)
        candidates = [
            ("Xtra Usher", res_box.get("popout", ({}, None)), "🛡️ 0 Ads • Xtra (web/popout)"),
            ("Xtra PS4", res_box.get("ps4", ({}, None)), "🛡️ 0 Ads • Xtra (ps4/site)"),
            ("Proxy Luminous", res_box.get("proxy", ({}, None)), "🛡️ 0 Ads • Proxy"),
            ("Xtra Embed", res_box.get("embed", ({}, None)), "🛡️ 0 Ads • Xtra (web/embed)"),
        ]

    valid = [(tag, q, (b or def_b)) for tag, (q, b), def_b in candidates if q]
    if not valid:
        quals, backups, badge = _state.orig._orig_get_live_qualities(self_eng, ch, mode=mode)
        quals = _normalize_quals_map(quals)
        if not quals:
            raise RuntimeError(f"Il canale '{ch}' è attualmente Offline o non disponibile.")
        return quals, _filter_highres_backups(quals, [("Backup", backups)]), badge

    # Pre-flight anti-pre-roll e qualita' massima: promuovi la prima sorgente 100% pulita (0 ads) alla risoluzione massima (1080p60)
    max_top_h = max((max((_parse_quality_height(k) for k in q), default=0) for _, q, _ in valid), default=0)
    min_pref_h = 900 if max_top_h >= 900 else max_top_h

    def _is_top_res(q_map):
        return max((_parse_quality_height(k) for k in q_map), default=0) >= min_pref_h

    chosen_idx = 0
    found_clean = bool(_is_top_res(valid[0][1]) and _playlist_is_clean_live(self_eng, valid[0][1]))
    if not found_clean:
        for idx in range(len(valid)):
            if _is_top_res(valid[idx][1]) and _playlist_is_clean_live(self_eng, valid[idx][1]):
                chosen_idx = idx
                found_clean = True
                break
        # Prima di scendere di risoluzione, prova Account autenticato (Sub/Turbo) e CloudFront Live-Edge 1080p60
        if not found_clean and getattr(self_eng, "oauth_token", None):
            try:
                q_auth, b_auth = _xtra_fetch_via_gql_usher(self_eng, ch, player_types=("site", "popout"), anonymous=False)
                q_auth = _normalize_quals_map(q_auth)
                if q_auth and _is_top_res(q_auth) and _playlist_is_clean_live(self_eng, q_auth):
                    valid.insert(0, ("Twitch Auth", q_auth, b_auth or "🛡️ 0 Ads • Account"))
                    chosen_idx = 0
                    found_clean = True
            except Exception:
                pass
        if not found_clean:
            cf_quals, cf_created_ts = _resolve_ongoing_cloudfront_live_quals(self_eng, ch)
            if cf_quals and _is_top_res(cf_quals):
                valid.insert(0, ("CloudFront Live", cf_quals, "🛡️ 0 Ads • CloudFront Live"))
                chosen_idx = 0
                found_clean = True
        if not found_clean:
            for idx in range(1, len(valid)):
                if _is_top_res(valid[idx][1]) and _playlist_is_clean_live(self_eng, valid[idx][1]):
                    chosen_idx = idx
                    found_clean = True
                    break

    _, quals, badge = valid[chosen_idx]
    backup_sources = [(tag, q) for i, (tag, q, _) in enumerate(valid) if i != chosen_idx]
    backups = _filter_highres_backups(quals, backup_sources)
    _register_live_quals_meta(self_eng, ch, quals, backups)
    return quals, backups, badge

def _read_ts_pts_sec(lp):
    import os
    try:
        if not lp or not os.path.isfile(lp):
            return None
        with open(lp, "rb") as fp:
            buf = fp.read(65536)
        n = len(buf)
        off = 0
        # Trova il primo sync byte 0x47 allineato a 188 byte
        while off + 188 <= n:
            if buf[off] == 0x47 and (off + 188 >= n or buf[off + 188] == 0x47):
                break
            off += 1
        best_video = None
        best_av = None
        while off + 188 <= n:
            if buf[off] != 0x47:
                off += 1
                continue
            if (buf[off + 1] & 0x40) != 0:  # payload_unit_start_indicator
                afc = (buf[off + 3] & 0x30) >> 4
                pos = off + 4
                if afc in (2, 3) and pos < off + 188:
                    pos += 1 + buf[pos]
                if afc in (1, 3) and pos + 14 <= off + 188:
                    if buf[pos] == 0 and buf[pos + 1] == 0 and buf[pos + 2] == 1:
                        sid = buf[pos + 3]
                        if 0xC0 <= sid <= 0xEF and ((buf[pos + 7] & 0xC0) >> 6) >= 2:
                            b0, b1, b2, b3, b4 = buf[pos + 9 : pos + 14]
                            pts = (
                                (((b0 >> 1) & 0x07) << 30)
                                | (b1 << 22)
                                | (((b2 >> 1) & 0x7F) << 15)
                                | (b3 << 7)
                                | ((b4 >> 1) & 0x7F)
                            )
                            pts_s = pts / 90000.0
                            if best_av is None or pts_s < best_av:
                                best_av = pts_s
                            if 0xE0 <= sid <= 0xEF and (best_video is None or pts_s < best_video):
                                best_video = pts_s
            off += 188
            if best_video is not None:
                break
        return best_video if best_video is not None else best_av
    except Exception:
        return None

def _rebase_ts_timestamps_in_place(src_path, tmp_path, delta_sec):
    try:
        delta_90k = int(round(float(delta_sec) * 90000.0))
        if delta_90k == 0:
            return False
        with open(src_path, "rb") as fp:
            buf = bytearray(fp.read())
        n = len(buf)
        off = 0
        while off + 188 <= n:
            if buf[off] == 0x47 and (off + 188 >= n or buf[off + 188] == 0x47):
                break
            off += 1
        if off + 188 > n or buf[off] != 0x47:
            return False
        shifted_cnt = 0
        skip_sids = (0xBC, 0xBE, 0xBF, 0xF0, 0xF1, 0xFF, 0xF2, 0xF8)

        def _shift_ts5(idx):
            b0, b1, b2, b3, b4 = buf[idx], buf[idx + 1], buf[idx + 2], buf[idx + 3], buf[idx + 4]
            if not ((b0 & 0x01) and (b2 & 0x01) and (b4 & 0x01)):
                return False
            val = ((b0 & 0x0E) << 29) | (b1 << 22) | ((b2 & 0xFE) << 14) | (b3 << 7) | (b4 >> 1)
            nv = (val + delta_90k) & 0x1FFFFFFFF
            buf[idx] = (b0 & 0xF0) | ((nv >> 29) & 0x0E) | 0x01
            buf[idx + 1] = (nv >> 22) & 0xFF
            buf[idx + 2] = ((nv >> 14) & 0xFE) | 0x01
            buf[idx + 3] = (nv >> 7) & 0xFF
            buf[idx + 4] = ((nv << 1) & 0xFE) | 0x01
            return True

        while off + 188 <= n:
            if buf[off] != 0x47:
                off += 1
                continue
            afc = (buf[off + 3] >> 4) & 0x03
            pos = off + 4
            if afc in (2, 3) and pos < off + 188:
                af_len = buf[pos]
                if af_len >= 7 and pos + 1 + af_len <= off + 188 and (buf[pos + 1] & 0x10):
                    pcr_base = (
                        (buf[pos + 2] << 25)
                        | (buf[pos + 3] << 17)
                        | (buf[pos + 4] << 9)
                        | (buf[pos + 5] << 1)
                        | (buf[pos + 6] >> 7)
                    )
                    new_pcr = (pcr_base + delta_90k) & 0x1FFFFFFFF
                    buf[pos + 2] = (new_pcr >> 25) & 0xFF
                    buf[pos + 3] = (new_pcr >> 17) & 0xFF
                    buf[pos + 4] = (new_pcr >> 9) & 0xFF
                    buf[pos + 5] = (new_pcr >> 1) & 0xFF
                    buf[pos + 6] = ((new_pcr & 0x01) << 7) | (buf[pos + 6] & 0x7F)
                    shifted_cnt += 1
                pos += 1 + af_len
            if (buf[off + 1] & 0x40) != 0 and afc in (1, 3) and pos + 9 <= off + 188:
                if buf[pos] == 0 and buf[pos + 1] == 0 and buf[pos + 2] == 1:
                    sid = buf[pos + 3]
                    if sid not in skip_sids:
                        pts_dts_flags = (buf[pos + 7] >> 6) & 0x03
                        if pts_dts_flags in (2, 3) and pos + 14 <= off + 188:
                            if _shift_ts5(pos + 9):
                                shifted_cnt += 1
                        if pts_dts_flags == 3 and pos + 19 <= off + 188:
                            if _shift_ts5(pos + 14):
                                shifted_cnt += 1
            off += 188
        if shifted_cnt <= 0:
            return False
        with open(tmp_path, "wb") as fp:
            fp.write(buf)
        return True
    except Exception:
        return False

def _align_dvr_ts_segments(self_srv, slot_id="main"):
    import os, shutil, subprocess, threading, time
    with self_srv._lock:
        sl = self_srv.slots.get(str(slot_id))
        if not sl or sl.get("is_vod"):
            return
        pts_lock = sl.setdefault("_pts_align_lock", threading.Lock())
    with pts_lock:
        with self_srv._lock:
            sl = self_srv.slots.get(str(slot_id))
            if not sl or sl.get("is_vod"):
                return
            ep_snap = int(sl.get("live_epoch") or 0)
            buf_snap = list(sl.get("live_segments") or [])
            cur_exp = sl.get("_live_dvr_exp_pts", None)
            cur_shift = float(sl.get("_live_dvr_pts_shift") or 0.0)
        ff_bin = shutil.which("ffmpeg")
        dirty = False
        for s in buf_snap:
            if s.get("dl_dead"):
                continue
            if s.get("pts_aligned"):
                if cur_exp is None:
                    ap = s.get("aligned_pts")
                    if ap is None:
                        ap = _read_ts_pts_sec(s.get("local_path") or "")
                    if ap is not None:
                        cur_exp = float(ap) + float(s.get("duration") or 2.0)
                continue
            lp = s.get("local_path") or ""
            if not (lp and os.path.isfile(lp) and os.path.getsize(lp) > 0):
                break
            mlp = s.get("map_local_path") or ""
            if mlp and (not os.path.isfile(mlp) or os.path.getsize(mlp) <= 0):
                break
            if str(s.get("ext") or ".ts") != ".ts" or mlp:
                s["pts_aligned"] = True
                s["dl_done"] = True
                cur_exp = None
                cur_shift = 0.0
                dirty = True
                continue
            raw_pts = s.get("raw_pts")
            if raw_pts is None:
                raw_pts = _read_ts_pts_sec(lp)
                s["raw_pts"] = raw_pts
            dur = float(s.get("duration") or 2.0)
            if raw_pts is None:
                s["pts_aligned"] = True
                s["dl_done"] = True
                if cur_exp is not None:
                    cur_exp += dur
                dirty = True
                continue
            if cur_exp is None:
                cur_shift = 0.0
                cur_exp = raw_pts + dur
                s["aligned_pts"] = raw_pts
                s["disc"] = False
                s["discontinuity"] = False
                s["pts_aligned"] = True
                s["dl_done"] = True
                dirty = True
                continue
            shifted_pts = raw_pts + cur_shift
            if abs(shifted_pts - cur_exp) > 1.25:
                cur_shift = cur_exp - raw_pts
            if abs(cur_shift) > 0.8:
                tmp_lp = f"{lp}.pts_{ep_snap}.ts"
                try:
                    # Prima prova riscrittura binaria TS in-place: mantiene identici PAT/PMT e PID 0x100/0x101 (evita stalli LibVLC)
                    rebased = _rebase_ts_timestamps_in_place(lp, tmp_lp, cur_shift)
                    if not rebased and ff_bin:
                        subprocess.run(
                            [
                                ff_bin, "-y", "-v", "error", "-copyts", "-i", lp,
                                "-c", "copy", "-output_ts_offset", f"{cur_shift:.6f}",
                                "-mpegts_copyts", "1", tmp_lp,
                            ],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True,
                        )
                        rebased = True
                    if rebased and os.path.isfile(tmp_lp) and os.path.getsize(tmp_lp) > 0:
                        os.replace(tmp_lp, lp)
                        ap = _read_ts_pts_sec(lp)
                        aligned_pts = ap if ap is not None else (raw_pts + cur_shift)
                        s["aligned_pts"] = aligned_pts
                        cur_exp = aligned_pts + dur
                        s["disc"] = False
                        s["discontinuity"] = False
                    else:
                        raise RuntimeError("ts_rebase_unavailable")
                except Exception:
                    try:
                        if os.path.isfile(tmp_lp):
                            os.remove(tmp_lp)
                    except Exception:
                        pass
                    s["disc"] = True
                    cur_exp = raw_pts + dur
            else:
                if abs(cur_shift) <= 0.8:
                    cur_shift = 0.0
                s["aligned_pts"] = raw_pts
                cur_exp = raw_pts + dur
                if abs(shifted_pts - (cur_exp - dur)) <= 1.25:
                    s["disc"] = False
                    s["discontinuity"] = False
            s["pts_aligned"] = True
            s["dl_done"] = True
            dirty = True
        if dirty:
            with self_srv._lock:
                sl2 = self_srv.slots.get(str(slot_id))
                if sl2 and not sl2.get("is_vod") and int(sl2.get("live_epoch") or 0) == ep_snap:
                    sl2["_live_dvr_exp_pts"] = cur_exp
                    sl2["_live_dvr_pts_shift"] = cur_shift

def _dvr_seg_bname(u):
    import urllib.parse
    try:
        b = urllib.parse.urlparse(str(u or "")).path.rsplit("/", 1)[-1]
    except Exception:
        b = ""
    if b and b not in ("index.ts", "seg.ts", "chunk.ts", "index.m4s", "seg.m4s", "init.mp4"):
        return b
    return ""

def _redesigned_ad_dl_file(self_srv, url, dst_path, *args, **kwargs):
    import os, threading
    key = os.path.abspath(str(dst_path or ""))
    with self_srv._lock:
        locks = getattr(self_srv, "_file_dl_locks", None)
        if locks is None:
            locks = {}
            self_srv._file_dl_locks = locks
        if len(locks) > 400:
            locks.clear()
        flk = locks.get(key)
        if flk is None:
            flk = threading.RLock()
            locks[key] = flk
    with flk:
        if os.path.isfile(dst_path) and os.path.getsize(dst_path) > 0:
            ok = True
        else:
            ok = _state.orig._orig_ad_dl_file(self_srv, url, dst_path, *args, **kwargs)
            if not ok or not os.path.isfile(dst_path) or os.path.getsize(dst_path) <= 0:
                try:
                    ok = _state.orig._orig_ad_dl_file(self_srv, url, dst_path, timeout=(2.0, 3.5))
                except Exception:
                    ok = False
    # NOTA: NON eseguire _align_dvr_ts_segments ad ogni singolo segmento durante la diretta normale!
    # Riscrivere file .ts da 2MB in Python ogni 2s saturava il GIL causando micro-blocchi e cali frame su MPV e VLC.
    # L'allineamento PTS viene eseguito solo on-demand quando l'utente entra realmente in /live_dvr/.
    return ok

def _redesigned_ad_init(self_srv, *args, **kwargs):
    from collections import OrderedDict
    _state.orig._orig_ad_init(self_srv, *args, **kwargs)
    self_srv.MAX_LIVE_BUFFER_SEC = 1800.0
    _patch_http_resilience(getattr(self_srv, "http", None))
    self_srv._ram_seg_lock = _dvr_pf_th.Lock()
    self_srv._ram_seg_cache = OrderedDict()
    self_srv._ram_seg_bytes = 0
    self_srv._ram_seg_inflight = {}
    try:
        from concurrent.futures import ThreadPoolExecutor
        old_ex = getattr(self_srv, "_clip_dl_executor", None)
        self_srv._clip_dl_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="twixy_clip_buf")
        if old_ex is not None and old_ex is not self_srv._clip_dl_executor:
            old_ex.shutdown(wait=False)
        old_ram_ex = getattr(self_srv, "_ram_seg_executor", None)
        self_srv._ram_seg_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="twixy_ram_seg")
        if old_ram_ex is not None and old_ram_ex is not self_srv._ram_seg_executor:
            old_ram_ex.shutdown(wait=False)
    except Exception:
        pass


def _ensure_ram_seg_structs(self_srv):
    from collections import OrderedDict
    from concurrent.futures import ThreadPoolExecutor
    if not hasattr(self_srv, "_ram_seg_lock"):
        with self_srv._lock:
            if not hasattr(self_srv, "_ram_seg_lock"):
                self_srv._ram_seg_lock = _dvr_pf_th.Lock()
                self_srv._ram_seg_cache = OrderedDict()
                self_srv._ram_seg_bytes = 0
                self_srv._ram_seg_inflight = {}
                self_srv._ram_seg_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="twixy_ram_seg")


def _store_ram_seg_locked(self_srv, u_key, data_bytes, content_type):
    max_bytes = 96 * 1024 * 1024
    old_ent = self_srv._ram_seg_cache.pop(u_key, None)
    if old_ent is not None:
        self_srv._ram_seg_bytes = max(0, int(getattr(self_srv, "_ram_seg_bytes", 0) or 0) - len(old_ent[0]))
    self_srv._ram_seg_cache[u_key] = (data_bytes, content_type)
    self_srv._ram_seg_bytes = int(getattr(self_srv, "_ram_seg_bytes", 0) or 0) + len(data_bytes)
    while len(self_srv._ram_seg_cache) > 28 or (len(self_srv._ram_seg_cache) > 4 and self_srv._ram_seg_bytes > max_bytes):
        _, popped = self_srv._ram_seg_cache.popitem(last=False)
        self_srv._ram_seg_bytes = max(0, self_srv._ram_seg_bytes - len(popped[0]))


def _fetch_live_seg_hedged(self_srv, seg_url):
    """Scarica un segmento HLS in RAM con speculative retry PROGRESS-AWARE:
    - se la 1ª connessione non riceve i primi 32 KB entro 1.45s (packet loss / TCP SYN-RTO) o si blocca >2.2s a metà,
      apre una 2ª connessione parallela e chiude subito la perdente;
    - se invece sta già scaricando regolarmente segmenti grandi ad alto bitrate (es. 2-8 MB 1080p60 su Tumblurr GTA VI),
      NON duplica il download evitando auto-congestione sulla rete dell'utente e concede fino a 11s per completare."""
    import queue
    import time
    import requests

    if not seg_url or not str(seg_url).startswith("http"):
        return None
    _ensure_ram_seg_structs(self_srv)
    u_key = str(seg_url)
    wait_ev = None
    with self_srv._ram_seg_lock:
        hit = self_srv._ram_seg_cache.get(u_key)
        if hit is not None:
            self_srv._ram_seg_cache.move_to_end(u_key)
            try:
                from .live_diagnostics import record_proxy_segment_event
                record_proxy_segment_event(u_key, size_bytes=len(hit[0]), elapsed_ms=0.0, from_ram=True, ok=True)
            except Exception:
                pass
            return hit[0]
        inflight = self_srv._ram_seg_inflight.get(u_key)
        if inflight is not None:
            wait_ev = inflight
        else:
            my_ev = _dvr_pf_th.Event()
            self_srv._ram_seg_inflight[u_key] = my_ev

    if wait_ev is not None:
        wait_ev.wait(timeout=11.5)
        with self_srv._ram_seg_lock:
            hit2 = self_srv._ram_seg_cache.get(u_key)
            if hit2 is not None:
                return hit2[0]
        try:
            r_fb = self_srv.http.get(u_key, timeout=(2.2, 7.5))
            if r_fb.status_code == 200 and r_fb.content and len(r_fb.content) >= 188:
                ct_fb = r_fb.headers.get("Content-Type", "video/mp2t")
                with self_srv._ram_seg_lock:
                    _store_ram_seg_locked(self_srv, u_key, r_fb.content, ct_fb)
                return r_fb.content
        except Exception:
            pass
        return None

    win_q = queue.Queue()
    done_ev = _dvr_pf_th.Event()
    first_bytes_ev = _dvr_pf_th.Event()
    prog_state = {"last_mono": time.monotonic(), "bytes": 0, "failed": False}

    def _worker(fresh_conn=False):
        if done_ev.is_set():
            return
        resp = None
        try:
            hdrs = {"User-Agent": "Mozilla/5.0"}
            if fresh_conn:
                hdrs["Connection"] = "close"
                resp = requests.get(u_key, headers=hdrs, stream=True, timeout=(2.0, 5.5))
            else:
                resp = self_srv.http.get(u_key, headers=hdrs, stream=True, timeout=(2.0, 6.0))
            if resp.status_code != 200:
                if not fresh_conn:
                    prog_state["failed"] = True
                    first_bytes_ev.set()
                return
            ct = resp.headers.get("Content-Type") or ("video/iso.segment" if ".m4s" in u_key or ".mp4" in u_key else "video/mp2t")
            chunks = []
            tot = 0
            for ch_bytes in resp.iter_content(chunk_size=65536):
                if done_ev.is_set():
                    return
                if not ch_bytes:
                    continue
                chunks.append(ch_bytes)
                tot += len(ch_bytes)
                if not fresh_conn:
                    prog_state["bytes"] = tot
                    prog_state["last_mono"] = time.monotonic()
                    if tot >= 32768 and not first_bytes_ev.is_set():
                        first_bytes_ev.set()
            if tot >= 188 and not done_ev.is_set():
                body = b"".join(chunks)
                done_ev.set()
                first_bytes_ev.set()
                win_q.put((body, ct))
            elif not fresh_conn:
                prog_state["failed"] = True
                first_bytes_ev.set()
        except Exception:
            if not fresh_conn:
                prog_state["failed"] = True
                first_bytes_ev.set()
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass

    data_out = None
    ct_out = "video/mp2t"
    t2_started = False
    dl_t0 = time.perf_counter()
    try:
        t1 = _dvr_pf_th.Thread(target=_worker, args=(False,), daemon=True)
        t1.start()
        first_bytes_ev.wait(timeout=1.45)
        if not win_q.empty():
            data_out, ct_out = win_q.get_nowait()
        else:
            if prog_state["failed"] or prog_state["bytes"] < 32768:
                t2_started = True
                t2 = _dvr_pf_th.Thread(target=_worker, args=(True,), daemon=True)
                t2.start()
            deadline_m = time.monotonic() + 10.5
            while time.monotonic() < deadline_m and data_out is None:
                try:
                    data_out, ct_out = win_q.get(timeout=0.45)
                    break
                except queue.Empty:
                    if not t2_started and (prog_state["failed"] or (time.monotonic() - prog_state["last_mono"]) >= 2.1):
                        t2_started = True
                        t2 = _dvr_pf_th.Thread(target=_worker, args=(True,), daemon=True)
                        t2.start()
                    if prog_state["failed"] and t2_started and not t1.is_alive() and not locals().get("t2", t1).is_alive():
                        break
            done_ev.set()

        if data_out is None:
            try:
                r3 = requests.get(u_key, headers={"User-Agent": "Mozilla/5.0", "Connection": "close"}, timeout=(2.2, 7.5))
                if r3.status_code == 200 and r3.content and len(r3.content) >= 188:
                    data_out = r3.content
                    ct_out = r3.headers.get("Content-Type") or "video/mp2t"
            except Exception:
                pass
        if data_out is not None:
            with self_srv._ram_seg_lock:
                _store_ram_seg_locked(self_srv, u_key, data_out, ct_out)
            try:
                from .live_diagnostics import record_proxy_segment_event
                record_proxy_segment_event(
                    u_key, size_bytes=len(data_out),
                    elapsed_ms=(time.perf_counter() - dl_t0) * 1000.0,
                    hedged_t2=t2_started, from_ram=False, ok=True,
                )
            except Exception:
                pass
        else:
            try:
                from .live_diagnostics import record_proxy_segment_event
                record_proxy_segment_event(
                    u_key, size_bytes=0,
                    elapsed_ms=(time.perf_counter() - dl_t0) * 1000.0,
                    hedged_t2=t2_started, from_ram=False, ok=False,
                    err_reason="HTTP_502_timeout_or_error",
                )
            except Exception:
                pass
    finally:
        done_ev.set()
        with self_srv._ram_seg_lock:
            ev_pop = self_srv._ram_seg_inflight.pop(u_key, None)
            if ev_pop is not None:
                ev_pop.set()
    return data_out


def _rewrite_and_prefetch_live_m3u8(self_srv, slot_id, m3u8_text):
    """Riscrive i segmenti live finalizzati su `http://127.0.0.1:<port>/live_seg/<slot>?u=...` e avvia il
    pre-fetch parallelo in RAM degli ultimi 4 segmenti (~8s) così MPV e VLC non subiscono MAI blocchi da packet loss!
    I chunk in tempo reale `#EXT-X-TWITCH-PREFETCH` restano diretti per non aggiungere latenza a Turbo 2."""
    import re
    import urllib.parse

    if not m3u8_text or "#EXTM3U" not in str(m3u8_text):
        return m3u8_text
    _ensure_ram_seg_structs(self_srv)
    base_local = f"http://127.0.0.1:{self_srv.port}/live_seg/{slot_id}?u="
    with _state.DVR_PREFETCH_LOCK:
        pf_snap = set(_state.DVR_ACTIVE_PREFETCH_URLS)

    out_lines = []
    prefetch_targets = []
    for ln in str(m3u8_text).splitlines():
        st = ln.strip()
        if not st:
            continue
        if st.startswith("#EXT-X-MAP:"):
            def _rw_map(m):
                u_m = m.group(1)
                if "127.0.0.1:" in u_m or not u_m.startswith("http"):
                    return m.group(0)
                prefetch_targets.append(u_m)
                return f'URI="{base_local}{urllib.parse.quote(u_m, safe="")}"'
            out_lines.append(re.sub(r'URI="([^"]+)"', _rw_map, ln))
            continue
        if st.startswith("#"):
            out_lines.append(ln)
            continue
        if "127.0.0.1:" in st or not st.startswith("http") or (pf_snap and st in pf_snap):
            out_lines.append(ln)
            continue
        prefetch_targets.append(st)
        out_lines.append(f"{base_local}{urllib.parse.quote(st, safe='')}")

    if prefetch_targets:
        # Pre-carica subito in parallelo gli ultimi 4 segmenti finalizzati + eventuali init map
        to_warm = []
        with self_srv._ram_seg_lock:
            for u_w in prefetch_targets[-5:]:
                if u_w not in self_srv._ram_seg_cache and u_w not in self_srv._ram_seg_inflight and u_w not in to_warm:
                    to_warm.append(u_w)
        ex_ram = getattr(self_srv, "_ram_seg_executor", None)
        if ex_ram is not None:
            for u_w in to_warm:
                try:
                    ex_ram.submit(_fetch_live_seg_hedged, self_srv, u_w)
                except Exception:
                    pass
    return "\n".join(out_lines)

def _redesigned_ad_set_slot_paused(self_srv, slot_id="main", paused=False):
    if str(slot_id) == "main":
        with self_srv._lock:
            sl = self_srv.slots.get("main")
            if sl and not sl.get("is_vod"):
                sl["paused"] = False
                return
    return _state.orig._orig_ad_set_paused(self_srv, slot_id=slot_id, paused=paused)

def _is_dvr_seg_ready(s, require_aligned=False):
    import os
    mlp = s.get("map_local_path") or ""
    if mlp and (not os.path.isfile(mlp) or os.path.getsize(mlp) <= 0):
        return False
    lp = s.get("local_path") or ""
    if lp and os.path.isfile(lp) and os.path.getsize(lp) > 0:
        s["dl_done"] = True
        if require_aligned and str(s.get("ext") or ".ts") == ".ts" and not mlp and not s.get("pts_aligned"):
            return False
        return True
    return False

def _get_contiguous_ready_dvr_segs(segs, require_aligned=False):
    import time
    now_m = time.monotonic()
    ready = []
    pending_disc = False
    for s in segs:
        if s.get("dl_dead"):
            pending_disc = True
            continue
        if _is_dvr_seg_ready(s, require_aligned=require_aligned):
            if pending_disc:
                if s.get("pts_aligned") and s.get("aligned_pts") is not None:
                    ready.append(s)
                else:
                    sc = dict(s)
                    sc["disc"] = True
                    ready.append(sc)
                pending_disc = False
            else:
                ready.append(s)
        else:
            ing_m = float(s.get("ingested_mono") or now_m)
            if (now_m - ing_m) > 6.5 and int(s.get("dl_attempts") or 0) >= 3:
                s["dl_dead"] = True
                pending_disc = True
                continue
            break
    return ready

def _redesigned_get_live_dvr_stats(self_srv, slot_id="main"):
    with self_srv._lock:
        sl = self_srv.slots.get(str(slot_id))
        if not sl or sl.get("is_vod"):
            return {"buf_ms": 0, "pruned_ms": 0, "seed_ms": 0, "last_ingest_mono": 0.0, "seg_count": 0}
        buf = list(sl.get("live_segments") or [])
        ready = _get_contiguous_ready_dvr_segs(buf)
        eff = ready if ready else [x for x in buf if not x.get("dl_dead")]
        buf_ms = int(round(sum(float(x.get("duration") or 2.0) for x in eff) * 1000.0))
        pruned_ms = int(round(float(sl.get("live_dvr_pruned_sec") or 0.0) * 1000.0))
        seed_ms = int(sl.get("live_dvr_seed_ms") or buf_ms)
        last_mono = float(sl.get("live_dvr_last_ingest_mono") or 0.0)
        return {
            "buf_ms": buf_ms,
            "pruned_ms": pruned_ms,
            "seed_ms": seed_ms,
            "last_ingest_mono": last_mono,
            "seg_count": len(eff),
        }

def _build_live_dvr_playlist(self_srv, slot_id="main"):
    import math, os
    try:
        _align_dvr_ts_segments(self_srv, slot_id)
    except Exception:
        pass
    with self_srv._lock:
        sl = self_srv.slots.get(str(slot_id))
        if not sl or sl.get("is_vod"):
            return ""
        raw_segs = list(sl.get("live_segments") or [])
        if not raw_segs:
            return ""
        ready_segs = _get_contiguous_ready_dvr_segs(raw_segs, require_aligned=True)
        segs = ready_segs if ready_segs else [x for x in raw_segs if not x.get("dl_dead")]
        if not segs:
            return ""
        epoch = int(sl.get("live_epoch") or 0)
        pruned_sec = float(sl.get("live_dvr_pruned_sec") or 0.0)
        prev_td = int(sl.get("live_dvr_target_dur") or 2)
        max_dur = max((float(s.get("duration") or 2.0) for s in segs), default=2.0)
        target_dur = max(prev_td, int(math.ceil(max_dur)))
        sl["live_dvr_target_dur"] = target_dur
    base = f"http://127.0.0.1:{self_srv.port}"
    media_seq = int(segs[0].get("seq") or 1)
    has_fmp4 = any(bool(s.get("map_local_path")) or str(s.get("ext") or "").lower() in (".mp4", ".m4s") for s in segs)
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:6" if has_fmp4 else "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{target_dur}",
        f"#EXT-X-MEDIA-SEQUENCE:{media_seq}",
    ]
    if pruned_sec <= 0.0:
        lines.append("#EXT-X-PLAYLIST-TYPE:EVENT")
    last_map = None
    for s in segs:
        if s.get("disc") or s.get("discontinuity"):
            lines.append("#EXT-X-DISCONTINUITY")
        mlp = s.get("map_local_path") or ""
        if mlp:
            mb = os.path.basename(mlp)
            if mb != last_map:
                last_map = mb
                lines.append(f'#EXT-X-MAP:URI="{base}/live_dvr/{slot_id}/map_{mb}?ep={epoch}"')
        dur = float(s.get("duration") or 2.0)
        seq = int(s.get("seq") or 0)
        ext = str(s.get("ext") or ".ts")
        lines.append(f"#EXTINF:{dur:.3f},")
        lines.append(f"{base}/live_dvr/{slot_id}/seg_{seq:06d}{ext}?ep={epoch}")
    return "\n".join(lines) + "\n"

def _dvr_parse_pdt_ts(tags):
    import datetime
    for t in reversed(tags or ()):
        if str(t).startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            raw = str(t).split(":", 1)[1].strip()
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            try:
                return datetime.datetime.fromisoformat(raw).timestamp()
            except Exception:
                return None
    return None

def _dvr_extract_map_tag(tags):
    for t in reversed(tags or ()):
        if str(t).startswith("#EXT-X-MAP:"):
            return str(t)
    return ""

def _redesigned_ad_ingest_live(self_srv, slot_id, clean_m3u8):
    import time
    prev_segs = []
    was_empty = False
    cur_src = ""
    prev_src = ""
    last_map_tag = ""
    last_pdt_ts = 0.0
    is_main_live = False
    with self_srv._lock:
        sl = self_srv.slots.get(slot_id)
        if str(slot_id) == "main" and sl and not sl.get("is_vod"):
            is_main_live = True
            sl["paused"] = False
            buf_cur = sl.get("live_segments") or []
            was_empty = len(buf_cur) == 0
            prev_segs = [(int(x.get("seq") or 0), float(x.get("duration") or 2.0)) for x in buf_cur]
            cur_src = str(sl.get("active_url") or "")
            prev_src = str(sl.get("_live_dvr_last_src") or "")
            last_map_tag = str(sl.get("_live_dvr_last_map_tag") or "")
            last_pdt_ts = float(sl.get("_live_dvr_last_pdt") or 0.0)
    newest_map_seen = last_map_tag
    newest_pdt_seen = last_pdt_ts
    if is_main_live and clean_m3u8:
        with _state.DVR_PREFETCH_LOCK:
            pf_snap = set(_state.DVR_ACTIVE_PREFETCH_URLS)
        header = []
        blocks = []
        cur_tags = []
        in_segs = False
        running_map_tag = last_map_tag
        for _ln in str(clean_m3u8).splitlines():
            _st = _ln.strip()
            if not _st:
                continue
            if not in_segs and _st.startswith("#") and not (
                _st.startswith("#EXTINF:") or _st.startswith("#EXT-X-DISCONTINUITY")
                or _st.startswith("#EXT-X-KEY:") or _st.startswith("#EXT-X-MAP:")
                or _st.startswith("#EXT-X-PROGRAM-DATE-TIME:")
            ):
                header.append(_st)
                continue
            in_segs = True
            if _st.startswith("#"):
                if _st.startswith("#EXT-X-DISCONTINUITY") and not _st.startswith("#EXT-X-DISCONTINUITY-SEQUENCE"):
                    continue
                if _st.startswith("#EXT-X-MAP:"):
                    running_map_tag = _st
                    newest_map_seen = _st
                cur_tags.append(_st)
            else:
                if not (pf_snap and _st in pf_snap):
                    pdt_val = _dvr_parse_pdt_ts(cur_tags)
                    if pdt_val is not None and pdt_val > newest_pdt_seen:
                        newest_pdt_seen = pdt_val
                    blocks.append((cur_tags, _st, running_map_tag, pdt_val))
                cur_tags = []

        if blocks:
            if was_empty:
                if len(blocks) > 8:
                    dropped = blocks[:-8]
                    kept = blocks[-8:]
                    with self_srv._lock:
                        sl = self_srv.slots.get(slot_id)
                        if sl and not sl.get("is_vod"):
                            seen_k = sl.setdefault("live_seen_keys", set())
                            seen_b = sl.setdefault("live_seen_bnames", set())
                            for _tg, _u, _mt, _pt in dropped:
                                seen_k.add(_u)
                                _bn = _dvr_seg_bname(_u)
                                if _bn:
                                    seen_b.add(_bn)
                    first_mt = kept[0][2]
                    if first_mt and not _dvr_extract_map_tag(kept[0][0]):
                        kept[0] = ([first_mt] + list(kept[0][0]), kept[0][1], kept[0][2], kept[0][3])
                    out_lines = list(header)
                    for _tg, _u, _mt, _pt in kept:
                        out_lines.extend(_tg)
                        out_lines.append(_u)
                    clean_m3u8 = "\n".join(out_lines) + "\n"
                else:
                    first_mt = blocks[0][2]
                    if first_mt and not _dvr_extract_map_tag(blocks[0][0]):
                        blocks[0] = ([first_mt] + list(blocks[0][0]), blocks[0][1], blocks[0][2], blocks[0][3])
                    out_lines = list(header)
                    for _tg, _u, _mt, _pt in blocks:
                        out_lines.extend(_tg)
                        out_lines.append(_u)
                    clean_m3u8 = "\n".join(out_lines) + "\n"
            else:
                # Ancora cronologica: non accodare mai segmenti vecchi che precedono un segmento già visto/ingestito
                with self_srv._lock:
                    sl = self_srv.slots.get(slot_id)
                    if sl and not sl.get("is_vod"):
                        seen_k = sl.setdefault("live_seen_keys", set())
                        seen_b = sl.setdefault("live_seen_bnames", set())
                        for _x in (sl.get("live_segments") or []):
                            _xu = str(_x.get("url") or "")
                            if _xu:
                                seen_k.add(_xu)
                                _xbn = _dvr_seg_bname(_xu)
                                if _xbn:
                                    seen_b.add(_xbn)
                        if len(seen_b) > 1500:
                            seen_b.clear()
                            for _x in (sl.get("live_segments") or []):
                                _xbn = _dvr_seg_bname(_x.get("url") or "")
                                if _xbn:
                                    seen_b.add(_xbn)
                        anchor_idx = -1
                        for _idx, (_tg, _u, _mt, _pt) in enumerate(blocks):
                            _bn = _dvr_seg_bname(_u)
                            if _u in seen_k or (_bn and _bn in seen_b):
                                anchor_idx = _idx
                        if anchor_idx >= 0:
                            for _tg, _u, _mt, _pt in blocks[: anchor_idx + 1]:
                                seen_k.add(_u)
                                _bn = _dvr_seg_bname(_u)
                                if _bn:
                                    seen_b.add(_bn)
                            blocks = blocks[anchor_idx + 1 :]
                        if blocks and last_pdt_ts > 0.0:
                            # Failover CDN (primary <-> backup) anche quando anchor_idx ha agganciato segmenti pre-ad su primary:
                            # deduplica tramite EXT-X-PROGRAM-DATE-TIME tutti i blocchi gia' coperti dall'altra CDN.
                            pdt_vals = [_pt for _tg, _u, _mt, _pt in blocks if _pt is not None]
                            pdt_ok = bool(pdt_vals) and (
                                (max(pdt_vals) - min(pdt_vals)) >= 0.4
                                or bool(sl.get("_live_dvr_pdt_advancing"))
                            )
                            if pdt_ok:
                                pdt_anchor = -1
                                for _idx, (_tg, _u, _mt, _pt) in enumerate(blocks):
                                    if _pt is not None and _pt <= last_pdt_ts + 0.5:
                                        pdt_anchor = _idx
                                if pdt_anchor >= 0:
                                    for _tg, _u, _mt, _pt in blocks[: pdt_anchor + 1]:
                                        seen_k.add(_u)
                                        _bn = _dvr_seg_bname(_u)
                                        if _bn:
                                            seen_b.add(_bn)
                                    blocks = blocks[pdt_anchor + 1 :]
                        if not blocks:
                            sl["live_dvr_last_ingest_mono"] = time.monotonic()
                            sl["_live_dvr_last_src"] = cur_src
                            if newest_map_seen:
                                sl["_live_dvr_last_map_tag"] = newest_map_seen
                            return
                        if last_pdt_ts > 0.0 and newest_pdt_seen > last_pdt_ts + 0.4:
                            sl["_live_dvr_pdt_advancing"] = True
                        elif len(set(_pt for _tg, _u, _mt, _pt in blocks if _pt is not None)) >= 2:
                            sl["_live_dvr_pdt_advancing"] = True
                        first_mt = blocks[0][2]
                        if first_mt and not _dvr_extract_map_tag(blocks[0][0]):
                            blocks[0] = ([first_mt] + list(blocks[0][0]), blocks[0][1], blocks[0][2], blocks[0][3])
                        out_lines = list(header)
                        for _tg, _u, _mt, _pt in blocks:
                            out_lines.extend(_tg)
                            out_lines.append(_u)
                        clean_m3u8 = "\n".join(out_lines) + "\n"

    res = _state.orig._orig_ad_ingest_live(self_srv, slot_id, clean_m3u8)
    if is_main_live:
        now_ing = time.monotonic()
        with self_srv._lock:
            sl = self_srv.slots.get(slot_id)
            if sl and not sl.get("is_vod"):
                if newest_map_seen:
                    sl["_live_dvr_last_map_tag"] = newest_map_seen
                if newest_pdt_seen > 0.0:
                    sl["_live_dvr_last_pdt"] = newest_pdt_seen
                buf_now = sl.get("live_segments") or []
                seen_b = sl.setdefault("live_seen_bnames", set())
                if buf_now:
                    for ent in buf_now:
                        if "ingested_mono" not in ent:
                            ent["ingested_mono"] = now_ing
                            ent.setdefault("dl_attempts", 1)
                        _ebn = _dvr_seg_bname(ent.get("url") or "")
                        if _ebn:
                            seen_b.add(_ebn)
                    sl["live_dvr_last_ingest_mono"] = now_ing
                    first_seq = int(buf_now[0].get("seq") or 0)
                    if was_empty or not sl.get("live_dvr_seed_ms"):
                        sl["live_dvr_seed_ms"] = int(round(sum(float(x.get("duration") or 2.0) for x in buf_now) * 1000.0))
                    if prev_segs:
                        pruned_add = sum(d for sq, d in prev_segs if sq < first_seq)
                        if pruned_add > 0:
                            sl["live_dvr_pruned_sec"] = float(sl.get("live_dvr_pruned_sec") or 0.0) + pruned_add
                        prev_last_seq = prev_segs[-1][0]
                        if prev_src and cur_src and cur_src != prev_src:
                            for ent in buf_now:
                                if int(ent.get("seq") or 0) > prev_last_seq:
                                    ent["discontinuity"] = True
                                    break
                    sl["_live_dvr_last_src"] = cur_src
    return res

def _redesigned_ad_poller_loop(self_srv):
    import os, time
    while not self_srv._closed:
        time.sleep(0.4)
        if self_srv._closed:
            return
        now = time.time()
        now_m = time.monotonic()
        due_slots = []
        retry_jobs = []
        with self_srv._lock:
            for sid, sl in self_srv.slots.items():
                if sl.get("is_vod") or not sl.get("primary_url"):
                    continue
                last_fetch = float(sl.get("last_fetch_ts") or 0.0)
                if sid == "main":
                    # Se /live_dvr/ non è aperto, aggiorna ogni 1.6s così il prefetcher RAM scarica i segmenti in anticipo contro il packet loss!
                    dvr_poll_ts = float(sl.get("last_dvr_poll_ts") or 0.0)
                    dvr_open = dvr_poll_ts > 0.0 and (now - dvr_poll_ts) <= 15.0
                    poll_iv = 0.9 if dvr_open else 1.6
                    if sl.get("_is_cf_live"):
                        # CloudFront: il polling adattivo serve dalla cache dentro la finestra quieta e campiona a 0.45s fuori
                        poll_iv = _CF_FAST_POLL_SEC
                    if (now - last_fetch) >= poll_iv:
                        due_slots.append(sid)
                    for ent in (sl.get("live_segments") or []):
                        if ent.get("dl_dead"):
                            continue
                        if _is_dvr_seg_ready(ent, require_aligned=False):
                            continue
                        lp_e = str(ent.get("local_path") or "")
                        if lp_e and os.path.isfile(lp_e) and os.path.getsize(lp_e) > 0:
                            ent["dl_done"] = True
                            continue
                        ing_m = float(ent.get("ingested_mono") or now_m)
                        last_r = float(ent.get("last_retry_mono") or ing_m)
                        att = int(ent.get("dl_attempts") or 1)
                        if (now_m - last_r) >= 1.5:
                            if att >= 4:
                                ent["dl_dead"] = True
                            else:
                                ent["dl_attempts"] = att + 1
                                ent["last_retry_mono"] = now_m
                                retry_jobs.append((str(ent.get("url") or ""), lp_e, ent))
                else:
                    lp = float(sl.get("last_poll_ts") or 0.0)
                    if not sl.get("paused") and lp > 0.0 and (now - lp) <= 30.0 and (now - last_fetch) >= 1.6:
                        due_slots.append(sid)
        for u_r, lp_r, ent_r in retry_jobs:
            if u_r and lp_r:
                def _dl_retry(u_d=u_r, dst=lp_r, item=ent_r):
                    ok = _is_dvr_seg_ready(item, require_aligned=False) or self_srv._download_url_to_file(u_d, dst, timeout=(2.2, 4.0))
                    if ok:
                        item["dl_done"] = True
                try:
                    self_srv._clip_dl_executor.submit(_dl_retry)
                except Exception:
                    pass
        for sid in due_slots:
            try:
                self_srv.fetch_and_strip_ads(sid, from_poller=True)
            except Exception:
                pass

def _rewrite_and_measure_vod_m3u8(raw_text, upstream_url):
    """Converte URL relativi in assoluti nel manifest VOD, rileva se la live è ancora in corso (EVENT senza ENDLIST)
    e calcola la durata reale aggiornata al secondo."""
    import re, urllib.parse
    lines = str(raw_text or "").splitlines()
    out = []
    has_endlist = False
    has_playlist_type = False
    twitch_tot = 0.0
    extinf_sum = 0.0
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if s == "#EXT-X-ENDLIST":
            has_endlist = True
            out.append("#EXT-X-ENDLIST")
            continue
        if s.startswith("#EXT-X-PLAYLIST-TYPE:"):
            has_playlist_type = True
            out.append(ln)
            continue
        if s.startswith("#EXT-X-TWITCH-TOTAL-SECS:"):
            try:
                twitch_tot = max(twitch_tot, float(s.split(":", 1)[1].strip()))
            except Exception:
                pass
            out.append(ln)
            continue
        if s.startswith("#EXTINF:"):
            try:
                dur_part = s[len("#EXTINF:") :].split(",", 1)[0].strip()
                extinf_sum += max(0.0, float(dur_part))
            except Exception:
                pass
            out.append(ln)
            continue
        if s.startswith("#EXT-X-MAP:") or s.startswith("#EXT-X-KEY:"):
            def _abs_uri_attr(m):
                rel_u = m.group(1)
                return f'URI="{urllib.parse.urljoin(upstream_url, rel_u)}"'
            out.append(re.sub(r'URI="([^"]+)"', _abs_uri_attr, ln))
            continue
        if s.startswith("#"):
            out.append(ln)
            continue
        out.append(urllib.parse.urljoin(upstream_url, s))

    is_ongoing = not has_endlist
    if is_ongoing and not has_playlist_type and out and out[0].strip() == "#EXTM3U":
        out.insert(1, "#EXT-X-PLAYLIST-TYPE:EVENT")
    total_sec = int(round(max(twitch_tot, extinf_sum)))
    return "\n".join(out) + "\n", total_sec, is_ongoing


def _serve_vod_proxy_m3u8(self_srv, slot_id="main"):
    """Serve il manifest VOD locale per MPV/VLC:
    - se il VOD appartiene a una live in corso (EVENT senza #EXT-X-ENDLIST), si aggiorna continuamente senza mai chiudersi;
    - rinnova automaticamente il token Usher `nauth` prima della scadenza dei 20 min (o dopo 30+ min di pausa su 401/403)."""
    import time
    now_m = time.monotonic()
    with self_srv._lock:
        vmap = getattr(self_srv, "vod_slots", None) or {}
        vslot = vmap.get(str(slot_id))
        if not isinstance(vslot, dict) or not vslot.get("url"):
            return ""
        cached_txt = str(vslot.get("cached_m3u8") or "")
        cached_m = float(vslot.get("cached_mono") or 0.0)
        is_ongoing_prev = bool(vslot.get("is_ongoing_event", False))
        # Cache breve (3.5s su VOD live in corso, 20s su VOD concluso)
        ttl = 3.5 if (is_ongoing_prev or not cached_txt) else 20.0
        if cached_txt and (now_m - cached_m) < ttl:
            return cached_txt
        v_lock = vslot.setdefault("_fetch_lock", _dvr_pf_th.Lock())

    with v_lock:
        now_m = time.monotonic()
        with self_srv._lock:
            vslot = (getattr(self_srv, "vod_slots", None) or {}).get(str(slot_id))
            if not isinstance(vslot, dict) or not vslot.get("url"):
                return ""
            cached_txt = str(vslot.get("cached_m3u8") or "")
            cached_m = float(vslot.get("cached_mono") or 0.0)
            if cached_txt and (now_m - cached_m) < 2.5:
                return cached_txt
            upstream_url = str(vslot.get("url") or "")
            token_born = float(vslot.get("token_born_mono") or now_m)
            last_ref = float(vslot.get("last_refresh_mono") or 0.0)
            ref_cb = vslot.get("refresh_cb")

        # Rinnovo proattivo ogni 14 minuti (il token Twitch nauth dura ~20 min) cosi' un VOD live o in pausa non scade mai
        if callable(ref_cb) and (now_m - token_born) >= 840.0 and (now_m - last_ref) >= 30.0:
            try:
                fresh_u = ref_cb()
                if fresh_u and str(fresh_u).startswith("http"):
                    upstream_url = str(fresh_u)
                    with self_srv._lock:
                        if isinstance(vslot, dict):
                            vslot["url"] = upstream_url
                            vslot["token_born_mono"] = now_m
                            vslot["last_refresh_mono"] = now_m
            except Exception:
                pass

        raw_txt = ""
        status_code = 0
        try:
            resp = self_srv.http.get(upstream_url, headers={"Cache-Control": "no-cache"}, timeout=(3.0, 6.5))
            status_code = int(resp.status_code or 0)
            if status_code == 200 and "#EXTM3U" in (resp.text or ""):
                raw_txt = resp.text
        except Exception:
            raw_txt = ""

        # Se dopo una pausa lunga (es. 30 min) il token CloudFront/Usher è scaduto (401/403/404) o la connessione è fallita, rigeneralo subito
        if not raw_txt and callable(ref_cb) and (now_m - last_ref) >= 5.0:
            try:
                fresh_u = ref_cb()
                if fresh_u and str(fresh_u).startswith("http"):
                    upstream_url = str(fresh_u)
                    with self_srv._lock:
                        if isinstance(vslot, dict):
                            vslot["url"] = upstream_url
                            vslot["token_born_mono"] = time.monotonic()
                            vslot["last_refresh_mono"] = time.monotonic()
                    resp2 = self_srv.http.get(upstream_url, headers={"Cache-Control": "no-cache"}, timeout=(3.5, 7.0))
                    if resp2.status_code == 200 and "#EXTM3U" in (resp2.text or ""):
                        raw_txt = resp2.text
            except Exception:
                pass

        if not raw_txt:
            return cached_txt

        rewritten, total_sec, is_ongoing = _rewrite_and_measure_vod_m3u8(raw_txt, upstream_url)
        with self_srv._lock:
            vslot2 = (getattr(self_srv, "vod_slots", None) or {}).get(str(slot_id))
            if isinstance(vslot2, dict):
                vslot2["cached_m3u8"] = rewritten
                vslot2["cached_mono"] = time.monotonic()
                if total_sec > 0:
                    vslot2["live_total_sec"] = max(int(vslot2.get("live_total_sec") or 0), int(total_sec))
                vslot2["is_ongoing_event"] = bool(is_ongoing)
        return rewritten


def _redesigned_get_vod_proxy_stats(self_srv, slot_id="main"):
    with self_srv._lock:
        vslot = (getattr(self_srv, "vod_slots", None) or {}).get(str(slot_id))
        if not isinstance(vslot, dict):
            return {"live_total_sec": 0, "is_ongoing_event": False}
        return {
            "live_total_sec": int(vslot.get("live_total_sec") or 0),
            "is_ongoing_event": bool(vslot.get("is_ongoing_event", False)),
        }


def _redesigned_ad_start_server(self_srv):
    _state.orig._orig_ad_start_server(self_srv)
    srv = getattr(self_srv, "server", None)
    if srv is None:
        return
    handler_cls = getattr(srv, "RequestHandlerClass", None)
    if handler_cls is None or getattr(handler_cls, "_dvr_wrapped", False):
        return
    _orig_do_GET = handler_cls.do_GET

    def _dvr_do_GET(req_self):
        import os, re, shutil, time, urllib.parse
        try:
            parsed = urllib.parse.urlparse(req_self.path or "")
            path = parsed.path or ""
        except Exception:
            return _orig_do_GET(req_self)

        if path.startswith("/live_seg/"):
            try:
                req_self.connection.settimeout(20.0)
            except Exception:
                pass
            qs_seg = urllib.parse.parse_qs(parsed.query or "")
            raw_u = (qs_seg.get("u") or [""])[0]
            if not raw_u or not str(raw_u).startswith("http"):
                req_self._send_bytes(400, b"Missing segment URL", "text/plain")
                return
            seg_bytes = _fetch_live_seg_hedged(self_srv, raw_u)
            if not seg_bytes:
                req_self._send_bytes(502, b"Segment fetch failed", "text/plain")
                return
            ct_seg = "video/mp2t"
            with self_srv._ram_seg_lock:
                ent_ct = self_srv._ram_seg_cache.get(raw_u)
                if ent_ct and len(ent_ct) >= 2 and ent_ct[1]:
                    ct_seg = ent_ct[1]
            req_self._send_bytes(200, seg_bytes, ct_seg, cache_ctrl="max-age=30")
            return

        if path.startswith("/vod_proxy/") and path.endswith(".m3u8"):
            try:
                req_self.connection.settimeout(12.0)
            except Exception:
                pass
            parts_v = [p for p in path.split("/") if p]
            slot_v = (parts_v[1][:-len(".m3u8")] if len(parts_v) >= 2 else "main") or "main"
            vod_txt = _serve_vod_proxy_m3u8(self_srv, slot_v)
            if not vod_txt:
                req_self._send_bytes(502, b"VOD playlist unavailable", "text/plain")
                return
            req_self._send_bytes(
                200, vod_txt.encode("utf-8"),
                "application/vnd.apple.mpegurl", cache_ctrl="no-cache, no-store"
            )
            return

        if path.startswith("/live_dvr/"):
            try:
                req_self.connection.settimeout(12.0)
            except Exception:
                pass
            parts = [p for p in path.split("/") if p]
            if len(parts) == 2 and parts[1].endswith(".m3u8"):
                slot_id = parts[1][:-len(".m3u8")] or "main"
                with self_srv._lock:
                    sl = self_srv.slots.get(slot_id)
                    if sl is not None:
                        now_p = time.time()
                        sl["last_poll_ts"] = now_p
                        sl["last_dvr_poll_ts"] = now_p
                dvr_txt = _build_live_dvr_playlist(self_srv, slot_id)
                if not dvr_txt:
                    try:
                        self_srv.fetch_and_strip_ads(slot_id=slot_id, from_poller=False)
                        dvr_txt = _build_live_dvr_playlist(self_srv, slot_id)
                    except Exception:
                        pass
                if not dvr_txt:
                    req_self._send_bytes(503, b"warming", "text/plain")
                    return
                req_self._send_bytes(
                    200, dvr_txt.encode("utf-8"),
                    "application/vnd.apple.mpegurl", cache_ctrl="no-cache, no-store"
                )
                return
            if len(parts) < 3:
                req_self._send_bytes(404, b"Not found", "text/plain")
                return
            slot_id, fname = parts[1], parts[2]
            qs = urllib.parse.parse_qs(parsed.query or "")
            req_ep = None
            if qs.get("ep"):
                try:
                    req_ep = int(qs["ep"][0])
                except Exception:
                    req_ep = None
            src_url = ""
            lp = ""
            cur_ep = 0
            is_map = fname.startswith("map_")
            with self_srv._lock:
                sl = self_srv.slots.get(slot_id)
                if not sl:
                    sl = None
                else:
                    cur_ep = int(sl.get("live_epoch") or 0)
                    if is_map:
                        target_b = fname[4:]
                        for m_url, m_path in (sl.get("live_map_cache") or {}).items():
                            if os.path.basename(m_path) == target_b:
                                src_url = m_url
                                lp = m_path
                                break
                    else:
                        m_seq = re.match(r"^seg_(\d+)", fname)
                        if m_seq:
                            t_seq = int(m_seq.group(1))
                            for ent in (sl.get("live_segments") or []):
                                if int(ent.get("seq") or 0) == t_seq:
                                    src_url = str(ent.get("url") or "")
                                    lp = str(ent.get("local_path") or "")
                                    break
            if sl is None or (req_ep is not None and req_ep != cur_ep) or not (src_url or lp):
                req_self._send_bytes(404, b"Segment expired", "text/plain")
                return
            if src_url and lp and not (os.path.isfile(lp) and os.path.getsize(lp) > 0):
                ok = self_srv._download_url_to_file(src_url, lp, timeout=(2.5, 5.5))
                if not ok:
                    ok = self_srv._download_url_to_file(src_url, lp, timeout=(3.0, 6.0))
            if not lp or not os.path.isfile(lp) or os.path.getsize(lp) <= 0:
                req_self._send_bytes(502, b"Segment unavailable", "text/plain")
                return
            ctype = "video/iso.segment" if fname.endswith((".m4s", ".mp4")) else "video/mp2t"
            try:
                size = os.path.getsize(lp)
                req_self.send_response(200)
                req_self.send_header("Content-Type", ctype)
                req_self.send_header("Content-Length", str(size))
                req_self.send_header("Cache-Control", "max-age=30")
                req_self.end_headers()
                with open(lp, "rb") as fp:
                    shutil.copyfileobj(fp, req_self.wfile)
            except Exception:
                pass
            return

        return _orig_do_GET(req_self)

    _orig_end_headers = handler_cls.end_headers

    def _cors_end_headers(req_self):
        try:
            buf = getattr(req_self, "_headers_buffer", None) or []
            has_acao = any(
                b"access-control-allow-origin:" in h.lower()
                for h in buf
                if isinstance(h, (bytes, bytearray))
            )
            if not has_acao:
                req_self.send_header("Access-Control-Allow-Origin", "*")
                req_self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
                req_self.send_header("Access-Control-Allow-Headers", "*")
        except Exception:
            pass
        return _orig_end_headers(req_self)

    def _cors_do_OPTIONS(req_self):
        req_self.send_response(204)
        req_self.send_header("Access-Control-Allow-Origin", "*")
        req_self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        req_self.send_header("Access-Control-Allow-Headers", "*")
        req_self.send_header("Content-Length", "0")
        req_self.end_headers()

    handler_cls.end_headers = _cors_end_headers
    handler_cls.do_OPTIONS = _cors_do_OPTIONS
    handler_cls.do_GET = _dvr_do_GET
    handler_cls._dvr_wrapped = True

def _redesigned_set_target_stream(self_srv, primary_url, backup_url=None, is_vod=False, slot_id="main", backup_urls=None, refresh_cb=None):
    import random, time
    if "/live_dvr/" in str(primary_url or "") or "/vod_proxy/" in str(primary_url or ""):
        return str(primary_url)
    forced_archive = False
    if getattr(self_srv, "_force_next_is_vod", False):
        self_srv._force_next_is_vod = False
        forced_archive = True
        is_vod = True
        backup_url = None
        backup_urls = None
        refresh_cb = None
    vod_ctx = getattr(self_srv, "_pending_vod_context", None)
    self_srv._pending_vod_context = None
    if not is_vod:
        with self_srv._lock:
            vmap = getattr(self_srv, "vod_slots", None)
            if isinstance(vmap, dict):
                vmap.pop(str(slot_id or "main"), None)
            old = self_srv.slots.get(slot_id)
            if old:
                old["live_dvr_pruned_sec"] = 0.0
                old["live_dvr_seed_ms"] = 0
                old["live_dvr_last_ingest_mono"] = 0.0
                old["last_dvr_poll_ts"] = 0.0
                old["_live_dvr_last_src"] = ""
                old["_live_dvr_exp_pts"] = None
                old["_live_dvr_pts_shift"] = 0.0
                old["live_seen_bnames"] = set()
                old["_live_dvr_last_map_tag"] = ""
                old["_live_dvr_last_pdt"] = 0.0
                old["_live_dvr_pdt_advancing"] = False
                old["_mono_max_pdt"] = 0.0
                old["_mono_first_pdt"] = 0.0
                old["_mono_active_url"] = ""
                old["_mono_last_res"] = ""
                old["_mono_last_seq"] = 0
                old["_mono_last_end_seq"] = 0
                old["_mono_seq_offset"] = 0
                old["_mono_last_tail"] = ""
                old["_mono_drop_floor_pdt"] = 0.0
                old["_mono_last_segs"] = []
                old["_mono_bridge_segs"] = []
                old["_mono_bridge_src"] = ""
                old["_mono_disc_seq"] = 0
                old["_last_tail_seg_line"] = None
                old["_last_tail_advance_mono"] = 0.0
                old["_last_ad_refresh_ts"] = 0.0
                old["last_clean_ts"] = 0.0
                old["last_clean_cache"] = ""
                old["last_fetch_ts"] = 0.0
                old["active_url"] = ""
                old["last_served_url"] = ""
                old["live_dvr_segs"] = []
                old["_stream_gen"] = int(old.get("_stream_gen") or 0) + 1
            try:
                _ensure_ram_seg_structs(self_srv)
                with self_srv._ram_seg_lock:
                    self_srv._ram_seg_cache.clear()
                    self_srv._ram_seg_bytes = 0
            except Exception:
                pass
        if isinstance(backup_urls, (list, tuple)) and len(backup_urls) >= 5:
            backup_urls = list(backup_urls)[:4]
    out_url = _state.orig._orig_set_target_stream(
        self_srv, primary_url, backup_url=backup_url, is_vod=is_vod,
        slot_id=slot_id, backup_urls=backup_urls, refresh_cb=refresh_cb
    )
    if not is_vod:
        safe_live_s = "".join(ch for ch in str(slot_id or "main") if ch.isalnum() or ch in ("_", "-")) or "main"
        meta_u = None
        with _URL_META_LOCK:
            meta_u = _URL_CHANNEL_MAP.get(str(primary_url or ""))
        with self_srv._lock:
            sl_new = self_srv.slots.get(safe_live_s)
            if isinstance(sl_new, dict):
                sl_new["_stream_gen"] = int(sl_new.get("_stream_gen") or 0) + 1
                sl_new["last_clean_cache"] = ""
                sl_new["last_clean_ts"] = 0.0
                sl_new["active_url"] = str(primary_url or "")
                sl_new["last_served_url"] = ""
                sl_new["_is_cf_live"] = _is_cloudfront_dvr_live_url(primary_url)
                sl_new["_need_soft_reopen"] = False
                sl_new["_last_cf_bridge_try_mono"] = 0.0
                if isinstance(meta_u, dict):
                    sl_new["channel"] = str(meta_u.get("channel") or "")
                    sl_new["preferred_q"] = str(meta_u.get("quality") or "")
                    sl_new["engine_ref"] = meta_u.get("engine")
                    if float(meta_u.get("created_ts") or 0.0) > 0.0:
                        sl_new["_cf_created_ts"] = float(meta_u.get("created_ts") or 0.0)
    if not is_vod and isinstance(meta_u, dict) and not _is_cloudfront_dvr_live_url(primary_url):
        # Pre-warm: la risoluzione CloudFront del canale parte ORA in background (1 GQL + HEAD), non a ad gia' in corso.
        try:
            if safe_live_s == "main":
                _cf_prewarm_async(meta_u.get("engine"), meta_u.get("channel"), reason="apertura canale")
        except Exception:
            pass
    if is_vod and not forced_archive and str(primary_url or "").startswith("http") and "127.0.0.1" not in str(primary_url):
        safe_s = "".join(ch for ch in str(slot_id or "main") if ch.isalnum() or ch in ("_", "-")) or "main"
        with self_srv._lock:
            vmap = getattr(self_srv, "vod_slots", None)
            if vmap is None:
                vmap = {}
                self_srv.vod_slots = vmap
            vmap[safe_s] = {
                "url": str(primary_url),
                "refresh_cb": (vod_ctx or {}).get("refresh_cb") if isinstance(vod_ctx, dict) else None,
                "token_born_mono": time.monotonic(),
                "last_refresh_mono": 0.0,
                "cached_m3u8": "",
                "cached_mono": 0.0,
                "live_total_sec": 0,
                "is_ongoing_event": False,
            }
        return f"http://127.0.0.1:{self_srv.port}/vod_proxy/{safe_s}.m3u8?r={random.randint(1000, 9999)}"
    return out_url

def _redesigned_try_fetch_playlist(self_srv, url, timeout=(2.0, 3.0)):
    import time
    if _is_cloudfront_dvr_live_url(url):
        txt_cf, cnt_cf, ads_cf = _fetch_sliding_cloudfront_m3u8(self_srv, url, slot=None, keep_count=3)
        if not txt_cf:
            raise ValueError("CloudFront live playlist unavailable")
        try:
            st_map = getattr(self_srv, "_url_ad_state", None)
            if st_map is None:
                st_map = {}
                self_srv._url_ad_state = st_map
            st_map[str(url or "")] = (time.monotonic(), False, int(cnt_cf or 0), True)
        except Exception:
            pass
        return txt_cf, cnt_cf, ads_cf

    # Timeout reattivo (~2.0-3.2s): evita di bloccare GET /stream/main.m3u8 per 5.5s quando un proxy/CDN rallenta
    if isinstance(timeout, (tuple, list)) and len(timeout) == 2:
        timeout = (min(2.4, max(1.6, float(timeout[0]))), min(3.2, max(2.2, float(timeout[1]))))
    elif isinstance(timeout, (int, float)):
        timeout = min(3.2, max(2.2, float(timeout)))
    else:
        timeout = (2.0, 3.0)
    txt, cnt, had_ads = _state.orig._orig_try_fetch_playlist(self_srv, url, timeout=timeout)
    try:
        st_map = getattr(self_srv, "_url_ad_state", None)
        if st_map is None:
            st_map = {}
            self_srv._url_ad_state = st_map
        st_map[str(url or "")] = (time.monotonic(), bool(had_ads), int(cnt or 0), True)
        if len(st_map) > 64:
            for _k in list(st_map.keys())[:32]:
                st_map.pop(_k, None)
    except Exception:
        pass
    return txt, cnt, had_ads

def _parse_hls_pdt_ts(line_str):
    from datetime import datetime
    s = str(line_str or "").strip()
    if not s.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
        return 0.0
    raw = s.split(":", 1)[1].strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(raw).timestamp()
    except Exception:
        return 0.0


def _extract_tail_end_pdt_ts(m3u8_text):
    """Restituisce il timestamp UTC (epoch s) della FINE dell'ultimo segmento presente nel manifest HLS,
    calcolato da `#EXT-X-PROGRAM-DATE-TIME` + somma delle `#EXTINF` successive."""
    anchor_pdt = 0.0
    acc_dur = 0.0
    for ln in str(m3u8_text or "").splitlines():
        st = ln.strip()
        if st.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            ts = _parse_hls_pdt_ts(st)
            if ts > 0.0:
                anchor_pdt = ts
                acc_dur = 0.0
        elif st.startswith("#EXTINF:") and anchor_pdt > 0.0:
            try:
                d = max(0.0, float(st[len("#EXTINF:"):].split(",", 1)[0].strip()))
            except Exception:
                d = 2.0
            acc_dur += d
    return (anchor_pdt + acc_dur) if anchor_pdt > 0.0 else 0.0


def _enforce_monotonic_live_m3u8(m3u8_text, slot):
    """RFC-8216 monotonic HLS live timeline:
    - ZERO rollback su snapshot CDN vecchie (soglia stretta 0.15s + guardia end_seq);
    - ZERO freeze/reset FFmpeg su cambi sorgente/ad-break: calcola seq_offset con segno agganciato a prev_end_seq,
      mantiene fino a 2 segmenti ponte della sorgente precedente prima di #EXT-X-DISCONTINUITY e gestisce
      #EXT-X-DISCONTINUITY-SEQUENCE in modo continuo così MPV non resetta mai il demuxer."""
    if not m3u8_text or not isinstance(slot, dict) or slot.get("is_vod"):
        return m3u8_text
    lines = str(m3u8_text).splitlines()
    header = []
    segs = []  # list of (pdt_ts, [lines...], seg_url, active_map, active_key)
    cur_tags = []
    cur_pdt = 0.0
    in_segs = False
    active_map = ""
    active_key = ""
    for ln in lines:
        st = ln.strip()
        if not st:
            continue
        if st.startswith("#EXT-X-MAP:"):
            active_map = ln
            in_segs = True
            cur_tags.append(ln)
        elif st.startswith("#EXT-X-KEY:"):
            active_key = ln
            in_segs = True
            cur_tags.append(ln)
        elif st.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            in_segs = True
            cur_pdt = _parse_hls_pdt_ts(st)
            cur_tags.append(ln)
        elif st.startswith("#EXTINF:") or st.startswith("#EXT-X-DISCONTINUITY"):
            in_segs = True
            cur_tags.append(ln)
        elif st.startswith("#"):
            if in_segs:
                cur_tags.append(ln)
            else:
                header.append(ln)
        else:
            in_segs = True
            cur_tags.append(ln)
            segs.append((cur_pdt, cur_tags, st, active_map, active_key))
            cur_tags = []
            cur_pdt = 0.0

    if not segs:
        return m3u8_text

    valid_pdts = [p for p, _, _, _, _ in segs if p > 0.0]
    new_max_pdt = max(valid_pdts) if valid_pdts else 0.0
    prev_max_pdt = float(slot.get("_mono_max_pdt") or 0.0)
    cur_src = str(slot.get("active_url") or "")
    prev_src = str(slot.get("_mono_active_url") or "")
    prev_res = str(slot.get("_mono_last_res") or "")
    prev_seq = int(slot.get("_mono_last_seq") or 0)
    prev_end_seq = int(slot.get("_mono_last_end_seq") or 0)
    seq_offset = int(slot.get("_mono_seq_offset") or 0)
    prev_segs = list(slot.get("_mono_last_segs") or [])
    bridge_segs = list(slot.get("_mono_bridge_segs") or [])
    bridge_src = str(slot.get("_mono_bridge_src") or "")
    disc_seq = int(slot.get("_mono_disc_seq") or 0)

    switched_src = bool(prev_src and cur_src and cur_src != prev_src)

    # 1) Sulla stessa sorgente: respingi rigorosamente qualsiasi snapshot CDN piu' vecchia (>0.15s indietro)
    if (not switched_src) and valid_pdts and prev_max_pdt > 0.0 and new_max_pdt < (prev_max_pdt - 0.15) and prev_res:
        return prev_res

    raw_seq = None
    for hln in header:
        hst = hln.strip()
        if hst.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                raw_seq = int(hst.split(":", 1)[1].strip())
            except Exception:
                raw_seq = None
            break

    keep = list(segs)
    dropped = 0
    inject_disc = False
    active_bridge = []

    if switched_src:
        if prev_max_pdt > 0.0 and valid_pdts:
            fresh_keep = [item for item in keep if item[0] <= 0.0 or item[0] > (prev_max_pdt + 0.10)]
            if len(fresh_keep) >= 1:
                dropped = len(keep) - len(fresh_keep)
                keep = fresh_keep
                slot["_mono_drop_floor_pdt"] = prev_max_pdt + 0.10
            elif prev_res:
                return prev_res
        else:
            slot["_mono_drop_floor_pdt"] = 0.0

        inject_disc = True
        if raw_seq is not None and prev_end_seq > 0:
            # Offset CON SEGNO: il primo segmento nuovo della sorgente B prende esattamente seq == prev_end_seq!
            seq_offset = prev_end_seq - (raw_seq + dropped)
        elif raw_seq is not None and prev_seq > 0:
            seq_offset = (prev_seq + len(prev_segs)) - (raw_seq + dropped)
        else:
            seq_offset = 0
        slot["_mono_seq_offset"] = int(seq_offset)

        # Inietta #EXT-X-DISCONTINUITY sul primo segmento nuovo per reset pulito SPS/PPS/PTS
        if keep and not any(t.strip() == "#EXT-X-DISCONTINUITY" for t in keep[0][1]):
            keep[0] = (keep[0][0], ["#EXT-X-DISCONTINUITY"] + list(keep[0][1]), keep[0][2], keep[0][3], keep[0][4])

        # Mantieni fino a 2 segmenti ponte della vecchia sorgente (gia' in cache RAM) cosi' FFmpeg non vede gap di finestra
        if prev_segs and len(keep) < 4:
            need_b = min(2, len(prev_segs), 4 - len(keep))
            active_bridge = prev_segs[-need_b:]
            slot["_mono_bridge_segs"] = list(active_bridge)
            slot["_mono_bridge_src"] = cur_src
        else:
            if prev_segs:
                disc_seq += 1
                slot["_mono_disc_seq"] = disc_seq
            slot["_mono_bridge_segs"] = []
            slot["_mono_bridge_src"] = ""
    else:
        floor_pdt = float(slot.get("_mono_drop_floor_pdt") or 0.0)
        if floor_pdt > 0.0 and valid_pdts:
            fresh_same = [item for item in keep if item[0] <= 0.0 or item[0] > floor_pdt]
            if len(fresh_same) == len(keep):
                slot["_mono_drop_floor_pdt"] = 0.0
                if bridge_segs and bridge_src == cur_src:
                    disc_seq += 1
                    slot["_mono_disc_seq"] = disc_seq
                slot["_mono_bridge_segs"] = []
                slot["_mono_bridge_src"] = ""
            elif fresh_same:
                dropped = len(keep) - len(fresh_same)
                keep = fresh_same
                if bridge_segs and bridge_src == cur_src:
                    if len(keep) < 4:
                        need_b = min(len(bridge_segs), 4 - len(keep))
                        active_bridge = bridge_segs[-need_b:]
                        if keep and not any(t.strip() == "#EXT-X-DISCONTINUITY" for t in keep[0][1]):
                            keep[0] = (keep[0][0], ["#EXT-X-DISCONTINUITY"] + list(keep[0][1]), keep[0][2], keep[0][3], keep[0][4])
                            inject_disc = True
                    else:
                        disc_seq += 1
                        slot["_mono_disc_seq"] = disc_seq
                        slot["_mono_bridge_segs"] = []
                        slot["_mono_bridge_src"] = ""
            elif prev_res:
                return prev_res

    # Preserva SEMPRE #EXT-X-MAP e #EXT-X-KEY sul primo segmento nuovo (e sul primo ponte se presente)
    if keep and (dropped > 0 or inject_disc or active_bridge):
        k0_pdt, k0_tags, k0_uri, k0_map, k0_key = keep[0]
        k0_prefix = []
        if k0_key and not any(t.strip().startswith("#EXT-X-KEY:") for t in k0_tags):
            k0_prefix.append(k0_key)
        if k0_map and not any(t.strip().startswith("#EXT-X-MAP:") for t in k0_tags):
            k0_prefix.append(k0_map)
        if k0_prefix:
            keep[0] = (k0_pdt, k0_prefix + list(k0_tags), k0_uri, k0_map, k0_key)

    final_segs = list(active_bridge) + list(keep)
    if active_bridge:
        b0_pdt, b0_tags, b0_uri, b0_map, b0_key = final_segs[0]
        b0_prefix = []
        if b0_key and not any(t.strip().startswith("#EXT-X-KEY:") for t in b0_tags):
            b0_prefix.append(b0_key)
        if b0_map and not any(t.strip().startswith("#EXT-X-MAP:") for t in b0_tags):
            b0_prefix.append(b0_map)
        if b0_prefix:
            final_segs[0] = (b0_pdt, b0_prefix + list(b0_tags), b0_uri, b0_map, b0_key)

    # Calcolo sequenza esatta: il primo segmento di `keep` sta a (raw_seq + seq_offset + dropped)
    if raw_seq is not None:
        keep_start_seq = raw_seq + seq_offset + dropped
        target_seq = max(0, keep_start_seq - len(active_bridge))
    else:
        target_seq = prev_seq
    new_end_seq = target_seq + len(final_segs)

    # Mai regredire MEDIA-SEQUENCE o end_seq sulla stessa sorgente!
    if (not switched_src) and prev_res:
        if (prev_seq > 0 and target_seq < prev_seq) or (prev_end_seq > 0 and new_end_seq < prev_end_seq):
            return prev_res

    need_rebuild = (
        (dropped > 0)
        or inject_disc
        or bool(active_bridge)
        or (disc_seq > 0)
        or (raw_seq is not None and target_seq != raw_seq)
    )
    if need_rebuild:
        new_header = []
        seq_written = False
        dseq_written = False
        for hln in header:
            hst = hln.strip()
            if hst.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                new_header.append(f"#EXT-X-MEDIA-SEQUENCE:{target_seq}")
                seq_written = True
            elif hst.startswith("#EXT-X-DISCONTINUITY-SEQUENCE:"):
                new_header.append(f"#EXT-X-DISCONTINUITY-SEQUENCE:{disc_seq}")
                dseq_written = True
            else:
                new_header.append(hln)
        if not seq_written and target_seq > 0:
            new_header.append(f"#EXT-X-MEDIA-SEQUENCE:{target_seq}")
        if not dseq_written and disc_seq > 0:
            new_header.append(f"#EXT-X-DISCONTINUITY-SEQUENCE:{disc_seq}")
        rebuilt = list(new_header)
        for _, sl, _, _, _ in final_segs:
            rebuilt.extend(sl)
        out_text = "\n".join(rebuilt)
    else:
        out_text = m3u8_text

    final_pdts = [p for p, _, _, _, _ in final_segs if p > 0.0]
    if final_pdts:
        slot["_mono_first_pdt"] = final_pdts[0]
        slot["_mono_max_pdt"] = max(max(final_pdts), prev_max_pdt) if not switched_src else max(final_pdts)
    if target_seq > 0:
        slot["_mono_last_seq"] = target_seq
    if new_end_seq > 0:
        slot["_mono_last_end_seq"] = new_end_seq
    if final_segs:
        slot["_mono_last_tail"] = final_segs[-1][2]
        slot["_mono_last_segs"] = list(final_segs[-3:])
    slot["_mono_active_url"] = cur_src
    slot["_mono_last_res"] = out_text
    return out_text


def _m3u8_has_playable_segments(m3u8_text):
    for _ln in str(m3u8_text or "").splitlines():
        _s = _ln.strip()
        if _s and not _s.startswith("#"):
            return True
    return False


def _fetch_raw_unfiltered_m3u8(self_srv, raw_url, trim_n=3):
    import urllib.parse as _up_fb
    r_raw = self_srv.http.get(raw_url, timeout=(2.5, 4.0))
    if r_raw.status_code == 200 and "#EXTM3U" in (r_raw.text or ""):
        out_fb = []
        for _ln in r_raw.text.splitlines():
            _s = _ln.strip()
            if _s and not _s.startswith("#"):
                out_fb.append(_up_fb.urljoin(raw_url, _s))
            else:
                out_fb.append(_ln)
        txt = "\n".join(out_fb)
        if _m3u8_has_playable_segments(txt):
            return _trim_live_tail_preserve_map(txt, trim_n)
    return ""


def _redesigned_fetch_and_strip_ads(self_srv, slot_id="main", from_poller=False):
    """Motore anti-ad e anti-stallo deterministico:
    1) Supporto nativo CloudFront Live-Edge 1080p60 (`index-dvr.m3u8` a finestra scorrevole di 3 segmenti, 0% pre-roll/mid-roll);
    2) Eliminazione totale del death-spiral Amazon IVS: MAI rigenerare i token (`refresh_cb`) mentre la playlist risponde HTTP 200
       durante un ad-pod (che azzerava all'infinito il timer pre-roll di 30s a MEDIA-SEQUENCE:0!);
    3) Bridge automatico su CloudFront Live-Edge anche a metà live se un mid-roll IVS colpisce tutti i proxy contemporaneamente."""
    import time

    turbo_lvl = (
        int(getattr(self_srv, "_turbo_zero_delay_level", 1 if getattr(self_srv, "_turbo_zero_delay", False) else 0) or 0)
        if str(slot_id) == "main"
        else 0
    )
    if str(slot_id) == "main":
        _state.ACTIVE_TURBO_LEVEL = turbo_lvl
    turbo_on = turbo_lvl >= 1

    with self_srv._lock:
        slot0 = self_srv.slots.get(slot_id)
        if not slot0:
            raise RuntimeError("Empty slot")
        if slot0.get("is_vod"):
            return _state.orig._orig_fetch_and_strip_ads(self_srv, slot_id=slot_id, from_poller=from_poller)
        fetch_lock = slot0.setdefault("fetch_lock", _dvr_pf_th.Lock())
        now_init = time.time()
        slot0["last_fetch_ts"] = now_init
        if not from_poller:
            slot0["last_poll_ts"] = now_init

    with fetch_lock:
        with self_srv._lock:
            slot = self_srv.slots.get(slot_id)
            if not slot:
                raise RuntimeError("Empty slot")
            now = time.time()
            is_cf_active = bool(slot.get("_is_cf_live") or _is_cloudfront_dvr_live_url(slot.get("active_url") or slot.get("primary_url")))
            cache_ttl = _CF_FAST_POLL_SEC if is_cf_active else (0.20 if turbo_lvl >= 2 else (0.45 if turbo_lvl == 1 else 0.90))
            # CloudFront: dentro la finestra "quieta" dopo un nuovo segmento il manifest non puo' cambiare -> cache; fuori
            # finestra si campiona ogni _CF_FAST_POLL_SEC finche' il nuovo segmento non compare (mai un buco).
            cf_quiet = bool(is_cf_active and _cf_in_quiet_window(slot, time.monotonic()))
            last_clean_cache = str(slot.get("last_clean_cache") or "")
            last_clean_ts = float(slot.get("last_clean_ts") or 0.0)
            if last_clean_cache and (((now - last_clean_ts) < cache_ttl) or cf_quiet) and _m3u8_has_playable_segments(last_clean_cache):
                return _rewrite_and_prefetch_live_m3u8(self_srv, slot_id, last_clean_cache)

            p_url = str(slot.get("primary_url") or "")
            b_urls = list(slot.get("backup_urls") or ([] if not slot.get("backup_url") else [slot["backup_url"]]))
            active_url = str(slot.get("active_url") or p_url)
            last_served_url = str(slot.get("last_served_url") or "")
            cooldowns = slot.setdefault("ad_cooldowns", {})
            refresh_cb = slot.get("refresh_cb")
            last_net_ref_ts = float(slot.get("_last_net_err_refresh_ts") or 0.0)
            slot_ch, slot_pref_q, slot_eng = _infer_slot_channel_and_engine(self_srv, slot)
            gen_at_start = int(slot.get("_stream_gen") or 0)

        def _record_ad_blocked():
            now_ad = time.time()
            with self_srv._lock:
                sl = self_srv.slots.get(slot_id)
                if sl is None:
                    return
                if (now_ad - float(sl.get("last_ad_count_ts") or 0.0)) >= 1.6:
                    sl["last_ad_count_ts"] = now_ad
                    self_srv.ads_blocked_count = int(getattr(self_srv, "ads_blocked_count", 0) or 0) + 1

        def _finalize_and_commit(raw_clean_txt, src_url, had_ads_flag=False, is_cf_stream=False):
            out_txt = raw_clean_txt
            if not is_cf_stream:
                if last_served_url and src_url and src_url != last_served_url:
                    out_txt = self_srv._inject_discontinuity_if_needed(out_txt)
                elif had_ads_flag:
                    out_txt = self_srv._inject_discontinuity_if_needed(out_txt)
            try:
                self_srv._ingest_live_playlist(slot_id, out_txt)
            except Exception:
                pass
            if not is_cf_stream and turbo_on:
                try:
                    out_txt = _trim_live_tail_preserve_map(out_txt, 5)
                except Exception:
                    pass
            with self_srv._lock:
                sl = self_srv.slots.get(slot_id)
                if sl is not None and not sl.get("is_vod"):
                    if int(sl.get("_stream_gen") or 0) != gen_at_start:
                        return ""
                    sl["active_url"] = src_url
                    sl["last_served_url"] = src_url
                    sl["_is_cf_live"] = bool(is_cf_stream)
                    out_txt = _enforce_monotonic_live_m3u8(out_txt, sl)
                    sl["last_clean_cache"] = out_txt
                    sl["last_clean_ts"] = time.time()
                    tail_ln = ""
                    for _ln in reversed(out_txt.splitlines()):
                        _s = _ln.strip()
                        if _s and not _s.startswith("#"):
                            tail_ln = _s
                            break
                    if tail_ln and tail_ln != sl.get("_last_tail_seg_line"):
                        sl["_last_tail_seg_line"] = tail_ln
                        sl["_last_tail_advance_mono"] = time.monotonic()
                    elif tail_ln and float(sl.get("_last_tail_advance_mono") or 0.0) <= 0.0:
                        sl["_last_tail_advance_mono"] = time.monotonic()
            try:
                from .live_diagnostics import record_proxy_playlist_pdt
                record_proxy_playlist_pdt(slot_id, _extract_tail_end_pdt_ts(out_txt), is_cf_live=is_cf_stream)
            except Exception:
                pass
            return _rewrite_and_prefetch_live_m3u8(self_srv, slot_id, out_txt)

        def _diag_playlist(act_u="", cnt=0, ads=False, cf=False, sw_from="", br_cf=False, err=""):
            try:
                from .live_diagnostics import record_proxy_playlist_event
                record_proxy_playlist_event(
                    slot_id, active_url=act_u, clean_count=cnt, had_ads=ads,
                    is_cf_live=cf, switched_from=sw_from, bridge_cf=br_cf, net_err=err,
                    ad_meta=(_get_url_ad_diag(act_u) if ads else None),
                )
            except Exception:
                pass

        def _diag_note(kind, detail, **extra):
            if str(slot_id) != "main":
                return
            try:
                from .live_diagnostics import live_diag_record_proxy_note
                live_diag_record_proxy_note(kind, detail, **extra)
            except Exception:
                pass

        def _attempt_cf_bridge(reason, why_detail=""):
            """Bridge su CloudFront Live-Edge. Ordine sicuro: PRIMA si scarica/valida il manifest CF, SOLO se ok si commuta lo slot
            (cosi' un CF assente/scaduto non lascia mai lo slot puntato a una sorgente morta). Usa la risoluzione in cache
            (pre-warm all'apertura): a 0ms. Se e' stantia o fallisce rinfresca UNA volta con force_refresh."""
            if not (slot_ch and slot_eng is not None):
                return None
            now_try = time.monotonic()
            with self_srv._lock:
                sl_chk = self_srv.slots.get(slot_id)
                if sl_chk is None or sl_chk.get("is_vod"):
                    return None
                if (now_try - float(sl_chk.get("_last_cf_bridge_try_mono") or 0.0)) < _CF_BRIDGE_RETRY_SEC:
                    return None
                sl_chk["_last_cf_bridge_try_mono"] = now_try
                prev_was_cf = bool(sl_chk.get("_is_cf_live")) or _is_cloudfront_dvr_live_url(sl_chk.get("active_url"))
            t_start = time.monotonic()
            cf_quals, cf_cts = _cf_peek_cached_quals(slot_ch)
            cache_hit = bool(cf_quals)
            _diag_note(
                "BRIDGE_TRIGGER",
                f"motivo={reason}{why_detail} | CloudFront in cache={'si' if cache_hit else 'no (risoluzione live)'}",
                reason=reason, cf_cached=cache_hit,
            )
            for attempt in (0, 1):
                if not cf_quals:
                    cf_quals, cf_cts = _resolve_ongoing_cloudfront_live_quals(slot_eng, slot_ch, force_refresh=(attempt == 1))
                cf_pick = _pick_best_quality_url(cf_quals, slot_pref_q) if cf_quals else None
                if not cf_pick:
                    break
                try:
                    with self_srv._lock:
                        sl_c = self_srv.slots.get(slot_id)
                        if sl_c is None or sl_c.get("is_vod"):
                            return None
                        if cf_cts > 0.0:
                            sl_c["_cf_created_ts"] = cf_cts
                    cf_txt_b, cf_cnt_b, _ = _fetch_sliding_cloudfront_m3u8(self_srv, cf_pick, slot=sl_c, keep_count=3)
                    if cf_txt_b and cf_cnt_b >= 1 and _m3u8_has_playable_segments(cf_txt_b):
                        with self_srv._lock:
                            sl_b = self_srv.slots.get(slot_id)
                            if sl_b is not None and not sl_b.get("is_vod"):
                                sl_b["primary_url"] = cf_pick
                                sl_b["active_url"] = cf_pick
                                sl_b["_is_cf_live"] = True
                                sl_b["_mono_last_seq"] = 0
                                sl_b["_mono_last_end_seq"] = 0
                                sl_b["_mono_seq_offset"] = 0
                                sl_b["_mono_last_res"] = ""
                                sl_b["_mono_last_segs"] = []
                                sl_b["_mono_bridge_segs"] = []
                                sl_b["_mono_bridge_src"] = ""
                                sl_b["_mono_disc_seq"] = 0
                                # Il player e' stato aperto col profilo buffer del flusso 2s: va riaperto per applicare il
                                # profilo CloudFront (anche in avvio/pre-roll, non solo dopo una riproduzione 2s).
                                if not prev_was_cf:
                                    sl_b["_need_soft_reopen"] = True
                        _diag_playlist(act_u=cf_pick, cnt=cf_cnt_b, ads=False, cf=True, sw_from=(last_served_url or active_url), br_cf=True)
                        _diag_note(
                            "BRIDGE_OK",
                            f"CloudFront attivo in {(time.monotonic() - t_start) * 1000.0:.0f}ms (tentativo {attempt + 1}) | riapertura player={'si' if not prev_was_cf else 'no'}",
                            bridge_ms=round((time.monotonic() - t_start) * 1000.0, 1), attempt=attempt + 1, reopen=bool(not prev_was_cf),
                        )
                        return _finalize_and_commit(cf_txt_b, cf_pick, False, is_cf_stream=True)
                except Exception:
                    pass
                cf_quals, cf_cts = {}, 0.0  # cache stantia o fetch fallito: un solo refresh forzato
            _diag_note("BRIDGE_FAIL", f"CloudFront non disponibile (motivo={reason})", reason=reason)
            return None

        # --- PERCORSO A: Stream attivo su CloudFront Live-Edge (`index-dvr.m3u8`) ---
        if _is_cloudfront_dvr_live_url(active_url):
            try:
                with self_srv._lock:
                    sl_cf_ref = self_srv.slots.get(slot_id)
                cf_txt, cf_cnt, _ = _fetch_sliding_cloudfront_m3u8(self_srv, active_url, slot=sl_cf_ref, keep_count=3)
                if cf_txt and cf_cnt >= 1 and _m3u8_has_playable_segments(cf_txt):
                    _diag_playlist(act_u=active_url, cnt=cf_cnt, ads=False, cf=True, sw_from=(last_served_url if last_served_url != active_url else ""))
                    return _finalize_and_commit(cf_txt, active_url, had_ads_flag=False, is_cf_stream=True)
            except Exception as exc_cf:
                _diag_playlist(act_u=active_url, cf=True, err=f"cf_fetch_err:{type(exc_cf).__name__}")
            # Se CloudFront ha terminato il VOD (#EXT-X-ENDLIST) o ha fallito, prova i backup live standard
            non_cf_pool = [u for u in ([p_url] + b_urls) if u and not _is_cloudfront_dvr_live_url(u)]
            if not non_cf_pool and last_clean_cache and _m3u8_has_playable_segments(last_clean_cache):
                return _rewrite_and_prefetch_live_m3u8(self_srv, slot_id, last_clean_cache)
            active_url = non_cf_pool[0] if non_cf_pool else ""

        # --- PERCORSO B: Stream Live 2s standard (Luminous / PS4 / Usher / IVS) ---
        best_url, best_text, best_count, best_had_ads = None, "", 0, False
        any_http_ok = False
        all_network_failed = True

        # 1) Prova la sorgente sticky attiva
        if active_url and not _is_cloudfront_dvr_live_url(active_url):
            try:
                f_txt, c_cnt, h_ads = self_srv._try_fetch_playlist(active_url, timeout=(1.8, 2.8))
                any_http_ok = True
                all_network_failed = False
                if h_ads:
                    _record_ad_blocked()
                    cooldowns[active_url] = time.time() + 12.0
                    _diag_playlist(act_u=active_url, cnt=c_cnt, ads=True, cf=False)
                if c_cnt >= 2 and not h_ads and _m3u8_has_playable_segments(f_txt):
                    _diag_playlist(act_u=active_url, cnt=c_cnt, ads=False, cf=False, sw_from=(last_served_url if last_served_url != active_url else ""))
                    return _finalize_and_commit(f_txt, active_url, False, is_cf_stream=False)
                best_url, best_text, best_count, best_had_ads = active_url, f_txt, c_cnt, h_ads
            except Exception as exc_act:
                _diag_playlist(act_u=active_url, cf=False, err=f"active_fetch_err:{type(exc_act).__name__}")

        # 2) Probe parallelo sulle sorgenti di backup (PS4 / Luminous / Popout / Embed / eventuale CF nei backup)
        all_pool = [u for u in ([p_url] + b_urls) if u and u != active_url]
        if all_pool:
            probe_res = {}
            probe_lock = _dvr_pf_th.Lock()

            def _probe_one(idx_p, u_cand):
                try:
                    t_c, cnt_c, ads_c = self_srv._try_fetch_playlist(u_cand, timeout=(1.8, 2.6))
                    with probe_lock:
                        probe_res[idx_p] = (u_cand, t_c, int(cnt_c or 0), bool(ads_c))
                except Exception:
                    pass

            threads_p = [
                _dvr_pf_th.Thread(target=_probe_one, args=(i_p, u_p), daemon=True)
                for i_p, u_p in enumerate(all_pool[:4])
            ]
            for tp in threads_p:
                tp.start()
            dl_p = time.monotonic() + 2.3
            for tp in threads_p:
                tp.join(timeout=max(0.02, dl_p - time.monotonic()))

            if probe_res:
                any_http_ok = True
                all_network_failed = False
                for idx_p in sorted(probe_res.keys()):
                    u_c, t_c, cnt_c, ads_c = probe_res[idx_p]
                    if ads_c:
                        _record_ad_blocked()
                        cooldowns[u_c] = time.time() + 12.0
                    if cnt_c >= 2 and not ads_c and _m3u8_has_playable_segments(t_c):
                        is_cf_cand = _is_cloudfront_dvr_live_url(u_c)
                        if is_cf_cand and last_served_url and not _is_cloudfront_dvr_live_url(last_served_url):
                            with self_srv._lock:
                                sl_sw = self_srv.slots.get(slot_id)
                                if sl_sw and not sl_sw.get("is_vod"):
                                    sl_sw["primary_url"] = u_c
                                    sl_sw["active_url"] = u_c
                                    sl_sw["_is_cf_live"] = True
                                    sl_sw["_mono_last_seq"] = 0
                                    sl_sw["_mono_last_end_seq"] = 0
                                    sl_sw["_mono_seq_offset"] = 0
                                    sl_sw["_mono_last_res"] = ""
                                    sl_sw["_mono_last_segs"] = []
                                    sl_sw["_mono_bridge_segs"] = []
                                    sl_sw["_mono_bridge_src"] = ""
                                    sl_sw["_mono_disc_seq"] = 0
                                    sl_sw["_need_soft_reopen"] = True
                        return _finalize_and_commit(t_c, u_c, False, is_cf_stream=is_cf_cand)
                    if cnt_c > best_count:
                        best_url, best_text, best_count, best_had_ads = u_c, t_c, cnt_c, ads_c

        # 3) Bridge su CloudFront Live-Edge appena il contenuto pulito sta per finire (NON a ad finita):
        #    (a) nessuna sorgente ha segmenti puliti, oppure
        #    (b) la miglior sorgente ha l'ad IN CODA (segmenti ad gia' presenti o DATERANGE stitched-ad annunciato).
        #    Con (b) il player ha ancora buffer pulito: il bridge costa solo la riapertura (~1-2s) invece dei 14-30s dell'ad-pod.
        need_cf_bridge = False
        bridge_reason = ""
        bridge_detail = ""
        if best_count == 0:
            need_cf_bridge, bridge_reason = True, "best_count_0"
        elif best_had_ads and best_url:
            meta_best = _get_url_ad_diag(best_url)
            if meta_best.get("tail_is_ad"):
                need_cf_bridge = True
                bridge_reason = "ad_annunciato_in_coda" if meta_best.get("ad_pending_no_segs") else "tail_is_ad"
                bridge_detail = (
                    f" | clean_segs={best_count} ad_segs={meta_best.get('ad_segs')} ad_dur={meta_best.get('ad_dur_sec')}s "
                    f"seq={meta_best.get('media_sequence')}"
                )
        if need_cf_bridge:
            br_res = _attempt_cf_bridge(bridge_reason, bridge_detail)
            if br_res is not None:
                return br_res

        # 4) ANTI-DEATH-SPIRAL: rigenera i token (`refresh_cb`) SOLO su veri errori HTTP/scadenza token (401/403/404/timeout),
        #    MAI quando le playlist rispondono HTTP 200 durante un ad-pod (altrimenti il pre-roll IVS da 30s riparte da 0s all'infinito!).
        if all_network_failed and not any_http_ok and callable(refresh_cb) and (time.time() - last_net_ref_ts) >= 18.0:
            with self_srv._lock:
                if slot_id in self_srv.slots:
                    self_srv.slots[slot_id]["_last_net_err_refresh_ts"] = time.time()
            try:
                ref_res = refresh_cb()
                new_p, new_bks = (ref_res[0], list(ref_res[1] or [])) if isinstance(ref_res, (list, tuple)) and len(ref_res) >= 2 else (None, [])
                if new_p:
                    with self_srv._lock:
                        sl_r = self_srv.slots.get(slot_id)
                        if sl_r and not sl_r.get("is_vod"):
                            sl_r["primary_url"] = new_p
                            sl_r["active_url"] = new_p
                            sl_r["backup_urls"] = new_bks[:4]
                    for f_u in ([new_p] + new_bks[:3]):
                        try:
                            t_f, c_f, a_f = self_srv._try_fetch_playlist(f_u, timeout=(2.0, 3.0))
                            if c_f >= 1 and not a_f and _m3u8_has_playable_segments(t_f):
                                return _finalize_and_commit(t_f, f_u, False, is_cf_stream=_is_cloudfront_dvr_live_url(f_u))
                            if c_f > best_count:
                                best_url, best_text, best_count, best_had_ads = f_u, t_f, c_f, a_f
                        except Exception:
                            pass
            except Exception:
                pass

        # Se ci sono segmenti live parziali insieme a fine/inizio ad-pod, servili puliti
        if best_count > 0 and best_text and _m3u8_has_playable_segments(best_text):
            return _finalize_and_commit(best_text, best_url or active_url, best_had_ads, is_cf_stream=False)

        # Se un canale senza VOD ha 0 segmenti puliti (in attesa che finisca il pre-roll IVS da 30s sullo STESSO token),
        # mantieni viva l'ultima cache pulita se presente senza resettare il token!
        if last_clean_cache and _m3u8_has_playable_segments(last_clean_cache):
            return _rewrite_and_prefetch_live_m3u8(self_srv, slot_id, last_clean_cache)

        raise RuntimeError("No clean segments available yet (warming IVS token)")


def _redesigned_prewarm_slot(self_srv, slot_id="main", timeout_sec=0.95):
    """Pre-riscalda playlist + ultimi 2 segmenti in RAM prima di avviare MPV (elimina i secondi di nero all'avvio/switch Turbo)."""
    import time
    t0 = time.monotonic()
    try:
        m3u8_txt = self_srv.fetch_and_strip_ads(slot_id=slot_id, from_poller=False)
        if not m3u8_txt or "#EXTM3U" not in str(m3u8_txt):
            return False
        _ensure_ram_seg_structs(self_srv)
        # Attendi brevemente che almeno l'ultimo segmento in coda sia gia' in RAM cache (max timeout_sec)
        import urllib.parse as _up_pw
        seg_urls = []
        for _ln in str(m3u8_txt).splitlines():
            _s = _ln.strip()
            if "/live_seg/" in _s and "u=" in _s:
                try:
                    _q = _up_pw.parse_qs(_up_pw.urlparse(_s).query)
                    _u = (_q.get("u") or [""])[0]
                    if _u:
                        seg_urls.append(_u)
                except Exception:
                    pass
        target_check = seg_urls[-2:] if len(seg_urls) >= 2 else seg_urls
        deadline = t0 + max(0.15, float(timeout_sec or 0.95))
        while target_check and time.monotonic() < deadline:
            with self_srv._ram_seg_lock:
                ready_cnt = sum(1 for u in target_check if u in self_srv._ram_seg_cache)
            if ready_cnt >= 1:
                return True
            time.sleep(0.04)
        return True
    except Exception:
        return False
