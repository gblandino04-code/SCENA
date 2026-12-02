"""Gestione persistente dei VOD salvati / da riprendere, widget sidebar e overlay centrale per Twixy."""

import io
import json
import os
import threading
import time
import tkinter as tk

import customtkinter as ctk
import requests
from PIL import Image, ImageDraw, ImageTk

from . import _state
from .theme import THEME

# Design token allineati al tema principale Twixy (Blue Navy + glow viola, Light & Dark)
SV_BG_CARD = THEME["bg_card"]
SV_BG_ROW = THEME["bg_streamer_card"]
SV_BG_ROW_HOVER = THEME["bg_streamer_card_hover"]
SV_BORDER_CARD = THEME["border_glow"]
SV_BORDER_ROW = THEME["border"]
SV_BORDER_ROW_HOVER = THEME["border_hover"]
SV_TEXT_PRIMARY = THEME["text_main"]
SV_TEXT_SECONDARY = THEME["text_dim"]
SV_TEXT_TIME = THEME["text_purple"]
SV_ACCENT = THEME["accent"]
SV_ACCENT_LIGHT = "#8B5CF6"
SV_TRACK = THEME["bg_btn_sec_alt"]
SV_DANGER = THEME["live_red"]
SV_DANGER_HOVER = "#EF4444"
SV_SUCCESS = "#16A34A"
SV_SUCCESS_HOVER = "#22C55E"
SV_FOOTER_BG = THEME["bg_btn_sec"]
SV_FOOTER_HOVER = THEME["bg_card_hover"]
SV_FOOTER_BORDER = THEME["border"]
SV_BOOKMARK_ACTIVE = "#FACC15"

_THUMB_CACHE = {}
_THUMB_INFLIGHT = set()
_THUMB_WAITERS = {}
_ICON_CACHE = {}
_CATEGORY_ART_URL_CACHE = {}
_CATEGORY_ART_INFLIGHT = set()
_CATEGORY_ART_WAITERS = {}
_DURATION_SYNC_INFLIGHT = set()


def _fmt_hms(sec):
    s = max(0, int(sec or 0))
    h, rem = divmod(s, 3600)
    m, secs = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{secs:02d}"


def _trunc(text, max_chars):
    s = str(text or "").strip()
    if len(s) <= max_chars:
        return s
    return s[: max(1, max_chars - 1)].rstrip() + "…"


def _saved_vods_path():
    base_dir = getattr(_state.core, "APP_DIR", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, "twixy_saved_vods.json")


def clear_saved_vods_icon_cache():
    _ICON_CACHE.clear()


def _build_bookmark_icon(active=False, size=(16, 18)):
    key = ("bm", bool(active), size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    w, h = size
    s = 4

    def _render(is_light):
        img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        dr = ImageDraw.Draw(img)
        pad_x = int(w * s * 0.16)
        pad_y = int(h * s * 0.08)
        x0, y0 = pad_x, pad_y
        x1, y1 = w * s - pad_x, h * s - pad_y
        mid_x = (x0 + x1) // 2
        notch_y = int(y1 - (y1 - y0) * 0.28)
        pts = [(x0, y0), (x1, y0), (x1, y1), (mid_x, notch_y), (x0, y1)]
        if active:
            if is_light:
                dr.polygon(pts, fill="#D97706", outline="#92400E")
                dr.line(pts + [pts[0]], fill="#92400E", width=max(2, int(s * 0.65)))
            else:
                dr.polygon(pts, fill=SV_BOOKMARK_ACTIVE, outline="#FFFFFF")
                dr.line(pts + [pts[0]], fill="#FFF3B0", width=max(2, s // 2))
        else:
            stroke_c = "#1E293B" if is_light else "#E2E8F0"
            dr.line(pts + [pts[0]], fill=stroke_c, width=max(3, int(s * 0.95)), joint="curve")
        return img.resize((w, h), Image.Resampling.LANCZOS)

    ctk_img = ctk.CTkImage(light_image=_render(True), dark_image=_render(False), size=size)
    _ICON_CACHE[key] = ctk_img
    return ctk_img


def _build_clock_icon(size=(15, 15)):
    key = ("clock", size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    w, h = size
    s = 4

    def _render(stroke_c):
        img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        dr = ImageDraw.Draw(img)
        pad = 4
        dr.ellipse((pad, pad, w * s - pad, h * s - pad), outline=stroke_c, width=6)
        cx, cy = (w * s) // 2, (h * s) // 2
        dr.line([(cx, cy), (cx, cy - int(h * s * 0.24))], fill=stroke_c, width=6)
        dr.line([(cx, cy), (cx + int(w * s * 0.20), cy + int(h * s * 0.10))], fill=stroke_c, width=6)
        return img.resize((w, h), Image.Resampling.LANCZOS)

    ctk_img = ctk.CTkImage(light_image=_render("#5B21B6"), dark_image=_render(SV_ACCENT_LIGHT), size=size)
    _ICON_CACHE[key] = ctk_img
    return ctk_img


def _build_moon_icon(size=(10, 10)):
    key = ("moon", size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    w, h = size
    s = 4
    img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    dr.ellipse((4, 4, w * s - 4, h * s - 4), fill="#FFFFFF")
    dr.ellipse((int(w * s * 0.36), 1, w * s + 2, int(h * s * 0.78)), fill=(0, 0, 0, 0))
    out = img.resize((w, h), Image.Resampling.LANCZOS)
    ctk_img = ctk.CTkImage(light_image=out, dark_image=out, size=size)
    _ICON_CACHE[key] = ctk_img
    return ctk_img


def _make_rounded_thumb(pil_img, size=(40, 48), radius=6):
    """Cover-crop centrato (preserva proporzioni senza stirare) + angoli arrotondati + bordo sottile."""
    w, h = size
    src_rgba = pil_img.convert("RGBA")
    sw, sh = src_rgba.size
    if sw > 0 and sh > 0 and (sw, sh) != (w, h):
        scale = max(w / float(sw), h / float(sh))
        nw = max(w, int(round(sw * scale)))
        nh = max(h, int(round(sh * scale)))
        resized = src_rgba.resize((nw, nh), Image.Resampling.LANCZOS)
        left = max(0, (nw - w) // 2)
        top = max(0, (nh - h) // 2)
        src = resized.crop((left, top, left + w, top + h))
    else:
        src = src_rgba.resize((w, h), Image.Resampling.LANCZOS)
    mask = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), radius=radius * 2, fill=255)
    mask = mask.resize((w, h), Image.Resampling.LANCZOS)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(src, (0, 0), mask)
    ImageDraw.Draw(out).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, outline=(255, 255, 255, 32), width=1)
    return ctk.CTkImage(light_image=out, dark_image=out, size=size)


def _make_placeholder_thumb(label_text, size=(40, 48), radius=6):
    key = ("ph", str(label_text or "")[:16], size)
    if key in _THUMB_CACHE:
        return _THUMB_CACHE[key]
    w, h = size
    img = Image.new("RGBA", (w, h), (28, 22, 74, 255))
    dr = ImageDraw.Draw(img)
    for y in range(h):
        t = y / float(max(1, h - 1))
        r = int(42 + (109 - 42) * t * 0.45)
        g = int(28 + (74 - 28) * t * 0.35)
        b = int(104 + (255 - 104) * t * 0.45)
        dr.line([(0, y), (w, y)], fill=(r, g, b, 255))
    lbl_clean = str(label_text or "").strip()
    if lbl_clean.lower() in ("live", "live registrata", "archivio vod", "vod salvato"):
        lbl_clean = "VOD"
    short = _trunc(lbl_clean or "VOD", 5 if w <= 46 else 10)
    try:
        dr.text((w // 2, h // 2), short, fill="#FFFFFF", anchor="mm")
    except Exception:
        dr.text((4, h // 2 - 5), short, fill="#FFFFFF")
    ctk_img = _make_rounded_thumb(img, size=size, radius=radius)
    _THUMB_CACHE[key] = ctk_img
    return ctk_img


def _lookup_local_category_art(app, game_name):
    """Cerca subito la box-art della categoria nei pool locali già caricati (Home / categorie / live)."""
    g_low = str(game_name or "").strip().lower()
    if not g_low:
        return ""
    if g_low in _CATEGORY_ART_URL_CACHE:
        return _CATEGORY_ART_URL_CACHE[g_low]
    for pool_attr in ("_home_cats_cache", "categories_data", "top_categories_data", "all_categories_data"):
        for cat in (getattr(app, pool_attr, None) or []):
            if not isinstance(cat, dict):
                continue
            cname = str(cat.get("name") or cat.get("displayName") or cat.get("display_name") or "").strip().lower()
            if cname == g_low:
                art = str(cat.get("box_art_url") or cat.get("boxArtURL") or cat.get("avatar_url") or "").strip()
                if art:
                    _CATEGORY_ART_URL_CACHE[g_low] = art
                    return art
    return ""


def _resolve_category_art_url_async(app, game_name, entry_key=None, on_url_ready=None):
    """Risolve la copertina della categoria Twitch tramite GQL (boxArtURL) con cache persistente in memoria."""
    g_clean = str(game_name or "").strip()
    g_low = g_clean.lower()
    if not g_clean or g_low in ("vod", "archivio vod", "live registrata", "live", "vod salvato"):
        if callable(on_url_ready):
            on_url_ready("")
        return

    cached = _lookup_local_category_art(app, g_clean)
    if cached:
        if callable(on_url_ready):
            on_url_ready(cached)
        return
    if g_low in _CATEGORY_ART_URL_CACHE:
        if callable(on_url_ready):
            on_url_ready(_CATEGORY_ART_URL_CACHE[g_low])
        return

    if callable(on_url_ready):
        _CATEGORY_ART_WAITERS.setdefault(g_low, []).append((entry_key, on_url_ready))

    if g_low in _CATEGORY_ART_INFLIGHT:
        return
    _CATEGORY_ART_INFLIGHT.add(g_low)

    def _worker():
        art_url = ""
        try:
            eng = getattr(app, "engine", None)
            if eng is not None and hasattr(eng, "gql_post"):
                q = {
                    "query": "query($name: String!) { game(name: $name) { name boxArtURL(width: 160, height: 214) } }",
                    "variables": {"name": g_clean},
                }
                res = eng.gql_post(q, use_auth=False)
                art_url = str((((res or {}).get("data") or {}).get("game") or {}).get("boxArtURL") or "").strip()
        except Exception:
            art_url = ""

        def _done():
            _CATEGORY_ART_INFLIGHT.discard(g_low)
            _CATEGORY_ART_URL_CACHE[g_low] = art_url
            waiters = _CATEGORY_ART_WAITERS.pop(g_low, [])
            if art_url:
                try:
                    data = load_saved_vods(app)
                    changed = False
                    for ent in data.values():
                        if isinstance(ent, dict) and str(ent.get("game") or "").strip().lower() == g_low:
                            if ent.get("category_art_url") != art_url:
                                ent["category_art_url"] = art_url
                                changed = True
                    if changed:
                        persist_saved_vods(app)
                except Exception:
                    pass
            for _ek, cb in waiters:
                try:
                    cb(art_url)
                except Exception:
                    pass

        if getattr(app, "app_running", True):
            try:
                if hasattr(app, "_safe_ui"):
                    app._safe_ui(_done)
                else:
                    app.after(0, _done)
            except Exception:
                _CATEGORY_ART_INFLIGHT.discard(g_low)
                _CATEGORY_ART_WAITERS.pop(g_low, None)

    threading.Thread(target=_worker, daemon=True).start()


def _request_thumb(app, raw_url, fallback_label, size=(40, 48), on_ready=None):
    url = str(raw_url or "").strip()
    if not url:
        return _make_placeholder_thumb(fallback_label, size=size)
    url = (
        url.replace("%{width}", str(size[0] * 3))
        .replace("%{height}", str(size[1] * 3))
        .replace("{width}", str(size[0] * 3))
        .replace("{height}", str(size[1] * 3))
    )
    key = (url, size)
    if key in _THUMB_CACHE:
        return _THUMB_CACHE[key]
    if callable(on_ready):
        _THUMB_WAITERS.setdefault(key, []).append(on_ready)
    if key not in _THUMB_INFLIGHT:
        _THUMB_INFLIGHT.add(key)

        def _dl():
            ctk_img = None
            try:
                sess = getattr(getattr(app, "engine", None), "session", None)
                r = sess.get(url, timeout=4.5) if sess is not None else requests.get(url, timeout=4.5)
                if r.status_code == 200 and r.content:
                    pil = Image.open(io.BytesIO(r.content))
                    ctk_img = _make_rounded_thumb(pil, size=size)
            except Exception:
                ctk_img = None

            def _done():
                _THUMB_INFLIGHT.discard(key)
                waiters = _THUMB_WAITERS.pop(key, [])
                if ctk_img is not None:
                    _THUMB_CACHE[key] = ctk_img
                    for cb in waiters:
                        try:
                            cb(ctk_img)
                        except Exception:
                            pass

            if getattr(app, "app_running", True):
                try:
                    if hasattr(app, "_safe_ui"):
                        app._safe_ui(_done)
                    else:
                        app.after(0, _done)
                except Exception:
                    _THUMB_INFLIGHT.discard(key)
                    _THUMB_WAITERS.pop(key, None)

        threading.Thread(target=_dl, daemon=True).start()
    return _make_placeholder_thumb(fallback_label, size=size)


def _request_category_thumb(app, entry, size=(40, 48), on_ready=None):
    """Restituisce subito copertina categoria / thumbnail VOD / avatar, risolvendo via Twitch GQL se mancanti."""
    game_s = str(entry.get("game") or "").strip()
    g_low = game_s.lower()
    is_generic_game = (not game_s) or g_low in ("vod", "archivio vod", "live registrata", "live", "vod salvato")
    disp_name = str(entry.get("display_name") or entry.get("channel") or "VOD").strip()
    fallback_lbl = disp_name if is_generic_game else game_s
    fallback_url = str(entry.get("thumbnail_url") or "").strip()
    avatar_url = str(entry.get("avatar_url") or "").strip()
    art_url = str(entry.get("category_art_url") or "").strip() or ("" if is_generic_game else _lookup_local_category_art(app, game_s))

    # 1) Se abbiamo già la copertina categoria, usala subito
    if art_url:
        return _request_thumb(app, art_url, fallback_lbl, size=size, on_ready=on_ready)

    # 2) Se il gioco è generico ("Live registrata" / "VOD"), usa subito thumbnail VOD o avatar dello streamer!
    if is_generic_game:
        direct_u = fallback_url or avatar_url
        if direct_u:
            return _request_thumb(app, direct_u, fallback_lbl, size=size, on_ready=on_ready)
        # Altrimenti risolvi metadati (game boxArtURL / thumbnail / avatar) da Twitch GQL in background
        vid = str(entry.get("vod_id") or "").strip()
        ch = str(entry.get("channel") or "").strip().lower()
        ek = entry.get("key")
        if vid or ch:
            def _fetch_meta():
                resolved_u = ""
                resolved_game = ""
                try:
                    eng = getattr(app, "engine", None)
                    if eng is not None and hasattr(eng, "gql_post"):
                        if vid:
                            q = {
                                "query": "query($id: ID!){ video(id: $id){ game{ name boxArtURL(width: 160, height: 214) } previewThumbnailURL(width: 320, height: 180) owner{ profileImageURL(width: 150) } } }",
                                "variables": {"id": vid},
                            }
                            rj = eng.gql_post(q, use_auth=False)
                            vo = ((rj or {}).get("data") or {}).get("video") or {}
                            go = vo.get("game") or {}
                            resolved_game = str(go.get("name") or "").strip()
                            resolved_u = str(go.get("boxArtURL") or vo.get("previewThumbnailURL") or ((vo.get("owner") or {}).get("profileImageURL")) or "").strip()
                        if not resolved_u and ch:
                            q2 = {
                                "query": "query($login: String!){ user(login: $login){ profileImageURL(width: 150) stream{ game{ name boxArtURL(width: 160, height: 214) } } } }",
                                "variables": {"login": ch},
                            }
                            rj2 = eng.gql_post(q2, use_auth=False)
                            uo = ((rj2 or {}).get("data") or {}).get("user") or {}
                            sgo = ((uo.get("stream") or {}).get("game") or {})
                            if not resolved_game:
                                resolved_game = str(sgo.get("name") or "").strip()
                            resolved_u = str(sgo.get("boxArtURL") or uo.get("profileImageURL") or "").strip()
                except Exception:
                    resolved_u = ""

                def _apply_meta():
                    if not resolved_u:
                        return
                    try:
                        data = load_saved_vods(app)
                        ent = data.get(ek) if ek else None
                        if isinstance(ent, dict):
                            if resolved_game and is_generic_game:
                                ent["game"] = resolved_game
                            ent["category_art_url"] = resolved_u
                            persist_saved_vods(app)
                    except Exception:
                        pass
                    im = _request_thumb(app, resolved_u, fallback_lbl, size=size, on_ready=on_ready)
                    if callable(on_ready) and im is not None:
                        try:
                            on_ready(im)
                        except Exception:
                            pass

                if getattr(app, "app_running", True):
                    try:
                        if hasattr(app, "_safe_ui"):
                            app._safe_ui(_apply_meta)
                        else:
                            app.after(0, _apply_meta)
                    except Exception:
                        pass

            threading.Thread(target=_fetch_meta, daemon=True).start()
        return _make_placeholder_thumb(fallback_lbl, size=size)

    # 3) Gioco specifico noto: risolvi boxArtURL GQL (fallback thumbnail VOD -> avatar)
    def _on_art_url(resolved_url):
        target_u = resolved_url or fallback_url or avatar_url
        if not target_u:
            return
        im = _request_thumb(app, target_u, fallback_lbl, size=size, on_ready=on_ready)
        norm_u = (
            target_u.replace("%{width}", str(size[0] * 3))
            .replace("%{height}", str(size[1] * 3))
            .replace("{width}", str(size[0] * 3))
            .replace("{height}", str(size[1] * 3))
        )
        if im is not None and (norm_u, size) in _THUMB_CACHE and callable(on_ready):
            try:
                app.after(0, lambda image=im: on_ready(image))
            except Exception:
                pass

    _resolve_category_art_url_async(app, game_s, entry_key=entry.get("key"), on_url_ready=_on_art_url)
    # Mostra subito thumbnail/avatar se disponibile invece del testo placeholder mentre carica boxArtURL
    if fallback_url or avatar_url:
        return _request_thumb(app, fallback_url or avatar_url, fallback_lbl, size=size, on_ready=on_ready)
    return _make_placeholder_thumb(fallback_lbl, size=size)


# =====================================================================
# STORE PERSISTENTE (twixy_saved_vods.json)
# =====================================================================
def load_saved_vods(app):
    if hasattr(app, "_saved_vods_map") and isinstance(app._saved_vods_map, dict):
        return app._saved_vods_map
    path = _saved_vods_path()
    data = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and item.get("key"):
                        data[str(item["key"])] = item
            elif isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, dict):
                        v.setdefault("key", str(k))
                        data[str(k)] = v
        except Exception:
            data = {}
    app._saved_vods_map = data
    return data


def persist_saved_vods(app, trigger_sync=True):
    data = load_saved_vods(app)
    items = sorted(data.values(), key=lambda x: float(x.get("updated_at", 0.0)), reverse=True)
    # Limita a max 60 voci recenti
    if len(items) > 60:
        items = items[:60]
        app._saved_vods_map = {str(it["key"]): it for it in items}
    path = _saved_vods_path()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    if trigger_sync:
        try:
            from .cloud_sync import schedule_cloud_sync
            schedule_cloud_sync(app, immediate=False)
        except Exception:
            pass


def list_saved_vods(app):
    data = load_saved_vods(app)
    items = [v for v in data.values() if isinstance(v, dict)]
    items.sort(key=lambda x: float(x.get("updated_at", 0.0)), reverse=True)
    return items


def get_saved_vod_entry(app, key):
    if not key:
        return None
    data = load_saved_vods(app)
    k = str(key).strip()
    if k in data:
        return data[k]
    k_num = k.lstrip("vV")
    if k_num and k_num in data:
        return data[k_num]
    for ent in data.values():
        if isinstance(ent, dict):
            ev = str(ent.get("vod_id") or "").strip().lstrip("vV")
            if ev and ev == k_num:
                return ent
    return None


def find_saved_vod_for_entry(app, vod_info):
    """Trova il record salvato corrispondente a un VOD (da Archivio VOD, Apri il VOD o VOD Salvati),
    gestendo id, vod_id, prefisso 'v' e voci salvate da live ancora senza vod_id."""
    if not isinstance(vod_info, dict):
        return None
    vid = str(vod_info.get("id") or vod_info.get("vod_id") or "").strip()
    if vid:
        hit = get_saved_vod_entry(app, vid)
        if isinstance(hit, dict):
            return hit
    ch = str(vod_info.get("channel") or vod_info.get("login") or getattr(app, "vods_channel_name", "") or "").strip().lower()
    if not ch:
        return None
    data = load_saved_vods(app)
    # Match voce salvata da live non ancora risolta (live:<ch>) sul VOD piu' recente o stessa data
    live_ent = data.get(f"live:{ch}")
    if isinstance(live_ent, dict):
        v_raw_date = str(vod_info.get("created_at") or vod_info.get("published_at") or "").strip()
        v_ts = _parse_iso_ts_safe(v_raw_date)
        l_ts = float(live_ent.get("live_started_at") or live_ent.get("vod_created_at") or live_ent.get("updated_at") or 0.0)
        if v_ts > 1000000000.0 and l_ts > 1000000000.0 and abs(v_ts - l_ts) <= 86400.0:
            return live_ent
        if len(v_raw_date) == 10 and l_ts > 1000000000.0:
            try:
                import datetime as _dt
                l_day = _dt.datetime.fromtimestamp(l_ts, tz=_dt.timezone.utc).strftime("%Y-%m-%d")
                if l_day == v_raw_date:
                    return live_ent
            except Exception:
                pass
    return None


def _norm_vod_key(key):
    s = str(key or "").strip()
    if s.startswith("live:"):
        return s.lower()
    return s.lstrip("vV")


def _mark_vod_unsaved_session(app, *keys):
    unsaved = getattr(app, "_unsaved_vod_keys", None)
    if not isinstance(unsaved, set):
        unsaved = set()
        app._unsaved_vod_keys = unsaved
    for k in keys:
        nk = _norm_vod_key(k)
        if nk:
            unsaved.add(nk)


def _clear_vod_unsaved_session(app, *keys):
    unsaved = getattr(app, "_unsaved_vod_keys", None)
    if not isinstance(unsaved, set):
        return
    for k in keys:
        nk = _norm_vod_key(k)
        if nk:
            unsaved.discard(nk)


def _find_active_saved_entry(app):
    data = load_saved_vods(app)
    is_vod = bool(getattr(app, "is_playing_vod", False))
    key = _current_media_key(app)
    if key:
        if key in data and isinstance(data[key], dict):
            return key, data[key]
        ent = get_saved_vod_entry(app, key)
        if isinstance(ent, dict):
            return str(ent.get("key") or key), ent
    if is_vod:
        vi = getattr(app, "_current_vod_info", None)
        if not isinstance(vi, dict) or not vi:
            vi = {
                "id": str(getattr(app, "current_vod_id", "") or "").strip(),
                "channel": str(getattr(app, "current_channel", "") or "").strip().lower(),
            }
        ent = find_saved_vod_for_entry(app, vi)
        if isinstance(ent, dict):
            return str(ent.get("key") or ""), ent
    else:
        ch = str(getattr(app, "current_channel", "") or "").strip().lower()
        if ch:
            matched = _find_matching_saved_live_entry(app, ch)
            if matched and matched in data and isinstance(data[matched], dict):
                if not matched.startswith("live:"):
                    app._saved_live_vod_id = matched
                    app._saved_live_vod_channel = ch
                return matched, data[matched]
    return "", None


def remove_saved_vod(app, key):
    data = load_saved_vods(app)
    k = str(key or "")
    ent = data.pop(k, None)
    if ent is not None:
        _mark_vod_unsaved_session(app, k, ent.get("vod_id"))
        persist_saved_vods(app, trigger_sync=False)
        try:
            from .cloud_sync import record_deleted_vod, schedule_cloud_sync
            record_deleted_vod(app, k, ent.get("vod_id"))
            schedule_cloud_sync(app, immediate=True)
        except Exception:
            pass
    sync_save_vod_button(app)
    refresh_saved_vods_ui(app)


def _current_media_key(app):
    if getattr(app, "is_playing_vod", False):
        vi = getattr(app, "_current_vod_info", None) or {}
        vid = str(vi.get("id") or getattr(app, "current_vod_id", "") or "").strip()
        if vid:
            return vid
    ch = str(getattr(app, "current_channel", "") or "").strip().lower()
    if ch:
        # Se abbiamo già risolto il vod_id dell'archivio live salvato per questo canale, usiamo quello
        live_vid = str(getattr(app, "_saved_live_vod_id", "") or "").strip()
        if live_vid and getattr(app, "_saved_live_vod_channel", "") == ch:
            return live_vid
        return f"live:{ch}"
    return ""


def _read_current_playback_seconds(app):
    if getattr(app, "is_playing_vod", False):
        try:
            from .player_dvr import _vod_norm_curr_ms
            curr_sec = int(max(0, _vod_norm_curr_ms(app) // 1000))
        except Exception:
            curr_sec = int(max(0, int(getattr(app, "_bg_curr_ms", 0) or 0) // 1000))
        try:
            tot_sec = int(max(0, app._get_effective_vod_total_seconds() or 0))
        except Exception:
            tot_sec = int(max(0, getattr(app, "current_vod_duration_sec", 0) or getattr(app, "_redesign_vod_duration_sec", 0) or 0))
        return curr_sec, tot_sec

    # Live stream: tempo dall'inizio della live (o DVR)
    try:
        curr_ms, _p_tot, disp_tot_ms, *_rest = app._get_live_dvr_timing()
        c_s = int(max(0, curr_ms // 1000))
        t_s = int(max(c_s, disp_tot_ms // 1000))
        if t_s > 0:
            return c_s, t_s
    except Exception:
        pass
    started = float(getattr(app, "_live_started_at", 0.0) or 0.0)
    if started > 1000000000.0:
        el = int(max(0, time.time() - started))
        return el, el
    return 0, 0


def _parse_iso_ts_safe(raw):
    s = str(raw or "").strip()
    if not s:
        return 0.0
    try:
        fn = getattr(getattr(_state.core, "AdStripperHLSServer", None), "_parse_iso_utc_ts", None)
        if callable(fn):
            val = fn(s)
            if val and float(val) > 1000000000.0:
                return float(val)
    except Exception:
        pass
    try:
        import datetime as _dt
        val = _dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
        return float(val) if val > 1000000000.0 else 0.0
    except Exception:
        return 0.0


def _find_matching_saved_live_entry(app, channel_login):
    """Trova subito localmente se la live corrente di `channel_login` corrisponde a un VOD già salvato."""
    ch = str(channel_login or "").strip().lower()
    if not ch:
        return ""
    data = load_saved_vods(app)
    live_vid = str(getattr(app, "_saved_live_vod_id", "") or "").strip()
    if live_vid and getattr(app, "_saved_live_vod_channel", "") == ch:
        ent = data.get(live_vid)
        if isinstance(ent, dict) and ent.get("bookmarked"):
            return live_vid
    lk = f"live:{ch}"
    ent_l = data.get(lk)
    if isinstance(ent_l, dict) and ent_l.get("bookmarked"):
        return lk
    live_ts = float(getattr(app, "_live_started_at", 0.0) or 0.0)
    if live_ts > 1000000000.0:
        for k, ent in data.items():
            if not isinstance(ent, dict) or not ent.get("bookmarked"):
                continue
            if str(ent.get("channel") or "").strip().lower() != ch:
                continue
            for ts_field in ("live_started_at", "vod_created_at"):
                ets = float(ent.get(ts_field) or 0.0)
                if ets > 1000000000.0 and abs(ets - live_ts) <= 900.0:
                    return str(k)
    return ""


def sync_live_saved_vod_recognition(app, channel_login, req_id=None):
    """Riconosce subito (e via VOD ID in background) se la live appena aperta ha già il VOD salvato."""
    ch = str(channel_login or "").strip().lower()
    if not ch or getattr(app, "is_playing_vod", False):
        return
    matched_local = _find_matching_saved_live_entry(app, ch)
    if matched_local:
        if not matched_local.startswith("live:"):
            app._saved_live_vod_id = matched_local
            app._saved_live_vod_channel = ch
        sync_save_vod_button(app)
        return

    # Controlla se esistono voci salvate/bookmarked per questo canale prima di interrogare Twitch
    data = load_saved_vods(app)
    chan_saved = [
        (str(k), ent)
        for k, ent in data.items()
        if isinstance(ent, dict) and ent.get("bookmarked") and str(ent.get("channel") or "").strip().lower() == ch
    ]
    if not chan_saved:
        sync_save_vod_button(app)
        return

    rid = int(req_id if req_id is not None else (getattr(app, "_stream_request_id", 0) or 0))
    if getattr(app, "_saved_live_match_inflight", None) == (ch, rid):
        return
    app._saved_live_match_inflight = (ch, rid)

    def _worker():
        matched_vid = ""
        vod_created_ts = 0.0
        try:
            eng = getattr(app, "engine", None)
            if eng is not None and hasattr(eng, "get_channel_vods"):
                vods = eng.get_channel_vods(ch) or []
                if isinstance(vods, list) and vods and isinstance(vods[0], dict):
                    top_v = vods[0]
                    vid = str(top_v.get("id") or "").strip()
                    vod_created_ts = _parse_iso_ts_safe(top_v.get("created_at") or top_v.get("published_at") or "")
                    live_ts_now = float(getattr(app, "_live_started_at", 0.0) or 0.0)
                    # Verifica che il VOD piu' recente appartenga davvero alla live corrente (non a una live vecchia)
                    ts_ok = True
                    if live_ts_now > 1000000000.0 and vod_created_ts > 1000000000.0:
                        ts_ok = abs(vod_created_ts - live_ts_now) <= 1200.0
                    if vid and ts_ok:
                        for k_s, ent_s in chan_saved:
                            if k_s == vid or str(ent_s.get("vod_id") or "").strip() == vid:
                                matched_vid = k_s
                                break
        except Exception:
            matched_vid = ""

        def _apply():
            if not getattr(app, "app_running", True):
                return
            if getattr(app, "is_playing_vod", False):
                return
            if int(getattr(app, "_stream_request_id", 0) or 0) != rid:
                return
            if str(getattr(app, "current_channel", "") or "").strip().lower() != ch:
                return
            if matched_vid:
                app._saved_live_vod_id = matched_vid
                app._saved_live_vod_channel = ch
                try:
                    d_now = load_saved_vods(app)
                    ent_m = d_now.get(matched_vid)
                    if isinstance(ent_m, dict):
                        changed = False
                        lts = float(getattr(app, "_live_started_at", 0.0) or 0.0)
                        if lts > 1000000000.0 and not ent_m.get("live_started_at"):
                            ent_m["live_started_at"] = lts
                            changed = True
                        if vod_created_ts > 1000000000.0 and not ent_m.get("vod_created_at"):
                            ent_m["vod_created_at"] = vod_created_ts
                            changed = True
                        if changed:
                            persist_saved_vods(app)
                except Exception:
                    pass
                sync_save_vod_button(app)

        if hasattr(app, "_safe_ui"):
            app._safe_ui(_apply)
        else:
            try:
                app.after(0, _apply)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()


def is_current_media_bookmarked(app):
    _k, ent = _find_active_saved_entry(app)
    if not isinstance(ent, dict):
        return False
    if getattr(app, "is_playing_vod", False):
        return True
    return bool(ent.get("bookmarked"))

def save_current_media_progress(app, force=False, set_bookmarked=None):
    is_vod = bool(getattr(app, "is_playing_vod", False))
    ch = str(getattr(app, "current_channel", "") or "").strip()
    if not ch and not is_vod:
        return False

    now = time.time()
    if not force and set_bookmarked is None:
        last_ts = float(getattr(app, "_saved_vods_last_save_ts", 0.0) or 0.0)
        if (now - last_ts) < 4.5:
            return False

    key = _current_media_key(app)
    if not key:
        return False
    if is_vod and set_bookmarked is None:
        unsaved = getattr(app, "_unsaved_vod_keys", None) or set()
        if _norm_vod_key(key) in unsaved:
            return False

    data = load_saved_vods(app)
    existing = data.get(key)
    cur_bookmarked = bool(existing.get("bookmarked")) if existing else False
    if set_bookmarked is not None:
        cur_bookmarked = bool(set_bookmarked)

    curr_sec, tot_sec = _read_current_playback_seconds(app)

    if is_vod and set_bookmarked is None:
        if int(getattr(app, "_vod_resume_target_sec", 0) or 0) >= 1:
            return False
        age_open = time.monotonic() - float(getattr(app, "_vod_started_at", 0.0) or 0.0)
        if existing is not None and age_open < 25.0 and not getattr(app, "_vod_user_seeked", False):
            ex_pos = int(existing.get("position_sec") or 0)
            if ex_pos >= 10 and curr_sec < 5:
                return False
            if ex_pos >= 10 and tot_sec > 120 and ex_pos < (tot_sec - 60) and curr_sec >= (tot_sec - 15):
                return False

    if not is_vod and not cur_bookmarked:
        return False

    # Rispetta l'impostazione utente "auto_save_vods": se disattivata, salva i VOD SOLO se aggiunti manualmente col segnalibro!
    if is_vod and set_bookmarked is None and not cur_bookmarked:
        cfg_sv = getattr(app, "config_data", None) or {}
        if not bool(cfg_sv.get("auto_save_vods", True)):
            return False

    if is_vod and not cur_bookmarked and curr_sec < 5:
        return False

    if is_vod and not cur_bookmarked and tot_sec > 90 and curr_sec >= (tot_sec - 15):
        if key in data:
            data.pop(key, None)
            persist_saved_vods(app)
            refresh_saved_vods_ui(app)
        return False

    info = getattr(app, "current_stream_info", None) or {}
    vi = getattr(app, "_current_vod_info", None) or {}
    vod_id = str(vi.get("id") or getattr(app, "current_vod_id", "") or "").strip() if is_vod else (
        "" if key.startswith("live:") else key
    )
    disp_name = str(vi.get("display_name") or info.get("display_name") or ch or "Streamer").strip()
    game = str(vi.get("game") or info.get("game") or ("Live registrata" if not is_vod else "VOD")).strip()
    title = str(vi.get("title") or info.get("title") or "").strip()
    thumb = str(
        vi.get("thumbnail_url")
        or vi.get("thumbnail")
        or info.get("thumbnail_url")
        or info.get("preview_url")
        or (existing or {}).get("thumbnail_url")
        or ""
    ).strip()
    avatar = str(vi.get("avatar_url") or info.get("avatar_url") or (existing or {}).get("avatar_url") or "").strip()

    cat_art = str(
        vi.get("category_art_url")
        or info.get("category_art_url")
        or (existing or {}).get("category_art_url")
        or _lookup_local_category_art(app, game)
        or ""
    ).strip()

    prev_keys = [str(it.get("key")) for it in list_saved_vods(app)[:2]]
    was_existing = existing is not None
    meta_changed = (
        not was_existing
        or existing.get("game") != game
        or existing.get("title") != title
        or existing.get("display_name") != disp_name
        or (cat_art and existing.get("category_art_url") != cat_art)
    )

    preserve_vod_pos = (
        (not is_vod)
        and (set_bookmarked is None)
        and (existing is not None)
        and (existing.get("is_live_saved") is False)
        and int(existing.get("position_sec") or 0) > 0
    )
    saved_pos_sec = int(existing.get("position_sec") or 0) if preserve_vod_pos else int(max(0, curr_sec))
    live_ts_val = float(getattr(app, "_live_started_at", 0.0) or 0.0) if not is_vod else 0.0
    vod_created_val = _parse_iso_ts_safe(vi.get("created_at") or vi.get("published_at") or "") if is_vod else 0.0

    entry = dict(existing or {})
    if is_vod and tot_sec > 0:
        final_dur_sec = int(max(tot_sec, saved_pos_sec))
    else:
        final_dur_sec = int(max(tot_sec, saved_pos_sec, entry.get("duration_sec", 0) or 0))
    entry.update({
        "key": key,
        "vod_id": vod_id or entry.get("vod_id", ""),
        "channel": (ch or entry.get("channel", "")).lower(),
        "display_name": disp_name,
        "game": game,
        "title": title,
        "thumbnail_url": thumb,
        "category_art_url": cat_art,
        "avatar_url": avatar,
        "position_sec": saved_pos_sec,
        "duration_sec": final_dur_sec,
        "bookmarked": bool(cur_bookmarked),
        "is_live_saved": False if preserve_vod_pos else (not is_vod),
        "updated_at": now,
    })
    if live_ts_val > 1000000000.0:
        entry["live_started_at"] = live_ts_val
    if vod_created_val > 1000000000.0:
        entry["vod_created_at"] = vod_created_val
    data[key] = entry
    app._saved_vods_last_save_ts = now
    persist_saved_vods(app)
    new_keys = [str(it.get("key")) for it in list_saved_vods(app)[:2]]
    if not meta_changed and prev_keys == new_keys and not force and set_bookmarked is None:
        update_active_saved_vod_progress_ui(app, curr_sec=entry["position_sec"], total_sec=entry["duration_sec"])
    else:
        refresh_saved_vods_ui(app)
    sync_save_vod_button(app)
    return True

def update_active_saved_vod_progress_ui(app, curr_sec=None, total_sec=None):
    """Aggiorna in tempo reale (senza flicker) tempo e barra di avanzamento del VOD attivo nella sidebar e nell'overlay."""
    try:
        # Mai sovrascrivere entry['position_sec'] in memoria mentre e' attiva la ripresa al minutaggio salvato
        # (copre sia il caso curr_sec=0 sia il caso curr_sec=fine su VOD di live in corso!)
        if getattr(app, "is_playing_vod", False) and int(getattr(app, "_vod_resume_target_sec", 0) or 0) >= 1:
            return
        key = _current_media_key(app)
        if not key:
            return
        data = load_saved_vods(app)
        entry = data.get(key)
        if not isinstance(entry, dict):
            return
        if curr_sec is None or total_sec is None:
            c_read, t_read = _read_current_playback_seconds(app)
            if curr_sec is None:
                curr_sec = c_read
            if total_sec is None:
                total_sec = t_read
        pos_s = int(max(0, curr_sec or 0))
        dur_s = int(max(total_sec or 0, pos_s, int(entry.get("duration_sec") or 0)))
        entry["position_sec"] = pos_s
        entry["duration_sec"] = dur_s

        sig = (key, pos_s, dur_s)
        if getattr(app, "_saved_vod_last_live_ui_sig", None) == sig:
            return
        app._saved_vod_last_live_ui_sig = sig

        dur_lbl = _fmt_hms(dur_s) if dur_s > 0 else "--:--:--"
        time_txt = f"{_fmt_hms(pos_s)} / {dur_lbl}"
        pct = min(1.0, max(0.0, (pos_s / float(dur_s)) if dur_s > 0 else 0.0))

        buckets = getattr(app, "_saved_vod_row_refs", None)
        if not isinstance(buckets, dict):
            return
        for scope in ("sidebar", "overlay"):
            ref = (buckets.get(scope) or {}).get(key)
            if not isinstance(ref, dict):
                continue
            t_lbl = ref.get("t_lbl")
            pb = ref.get("pb")
            draw_fn = ref.get("draw_fn")
            if t_lbl is not None and t_lbl.winfo_exists():
                if t_lbl.cget("text") != time_txt:
                    t_lbl.configure(text=time_txt)
            if pb is not None and pb.winfo_exists() and callable(draw_fn):
                ref["ratio"] = pct
                draw_fn(None, pb, pct)
    except Exception:
        pass


def _resolve_live_vod_metadata_async(app, channel_login, live_key):
    """Recupera in background l'archivio VOD della live salvata per ottenere vod_id, thumbnail e durata reali."""
    ch = str(channel_login or "").strip().lower()
    if not ch:
        return

    def _worker():
        vod_entry = None
        try:
            eng = getattr(app, "engine", None)
            if eng is not None and hasattr(eng, "get_channel_vods"):
                vods = eng.get_channel_vods(ch) or []
                if isinstance(vods, list) and vods:
                    vod_entry = dict(vods[0])
        except Exception:
            vod_entry = None

        if not vod_entry or not vod_entry.get("id"):
            return

        def _apply():
            if not getattr(app, "app_running", True):
                return
            vid = str(vod_entry["id"]).strip()
            data = load_saved_vods(app)
            old = data.pop(live_key, None) or data.get(vid)
            if old is None:
                return
            old["key"] = vid
            old["vod_id"] = vid
            if vod_entry.get("thumbnail_url") or vod_entry.get("thumbnail"):
                old["thumbnail_url"] = str(vod_entry.get("thumbnail_url") or vod_entry.get("thumbnail"))
            if vod_entry.get("duration"):
                old["duration_sec"] = max(int(vod_entry.get("duration") or 0), int(old.get("position_sec") or 0))
            if vod_entry.get("title") and not old.get("title"):
                old["title"] = str(vod_entry.get("title"))
            if vod_entry.get("game") and (not old.get("game") or old.get("game") == "Live registrata"):
                old["game"] = str(vod_entry.get("game"))
            v_cts = _parse_iso_ts_safe(vod_entry.get("created_at") or vod_entry.get("published_at") or "")
            if v_cts > 1000000000.0:
                old["vod_created_at"] = v_cts
            lts_cur = float(getattr(app, "_live_started_at", 0.0) or 0.0)
            if lts_cur > 1000000000.0 and not old.get("live_started_at"):
                old["live_started_at"] = lts_cur
            data[vid] = old
            if str(getattr(app, "current_channel", "") or "").strip().lower() == ch and not getattr(app, "is_playing_vod", False):
                app._saved_live_vod_id = vid
                app._saved_live_vod_channel = ch
            persist_saved_vods(app)
            sync_save_vod_button(app)
            refresh_saved_vods_ui(app)

        app._safe_ui(_apply)

    threading.Thread(target=_worker, daemon=True).start()


def toggle_save_current_vod(app):
    key = _current_media_key(app)
    matched_key, ent = _find_active_saved_entry(app)
    if not key and not matched_key:
        return
    data = load_saved_vods(app)
    if is_current_media_bookmarked(app):
        ch = str(getattr(app, "current_channel", "") or "").strip().lower()
        vid_ent = ent.get("vod_id") if isinstance(ent, dict) else ""
        if matched_key:
            data.pop(matched_key, None)
        if key:
            data.pop(key, None)
        if ch:
            data.pop(f"live:{ch}", None)
        if getattr(app, "_saved_live_vod_channel", "") == ch:
            app._saved_live_vod_id = ""
        _mark_vod_unsaved_session(app, key, matched_key, vid_ent)
        persist_saved_vods(app, trigger_sync=False)
        try:
            from .cloud_sync import record_deleted_vod, schedule_cloud_sync
            record_deleted_vod(app, key, matched_key, vid_ent, f"live:{ch}" if ch else "")
            schedule_cloud_sync(app, immediate=True)
        except Exception:
            pass
        sync_save_vod_button(app)
        refresh_saved_vods_ui(app)
    else:
        _clear_vod_unsaved_session(app, key, matched_key)
        try:
            from .cloud_sync import clear_deleted_vod
            clear_deleted_vod(app, key, matched_key)
        except Exception:
            pass
        save_current_media_progress(app, force=True, set_bookmarked=True)
        try:
            from .cloud_sync import schedule_cloud_sync
            schedule_cloud_sync(app, immediate=True)
        except Exception:
            pass
        sync_save_vod_button(app)
        if not getattr(app, "is_playing_vod", False) and key.startswith("live:"):
            ch = str(getattr(app, "current_channel", "") or "").strip().lower()
            _resolve_live_vod_metadata_async(app, ch, key)

def sync_save_vod_button(app):
    btn = getattr(app, "save_vod_btn", None)
    if btn is None:
        return
    try:
        if not btn.winfo_exists():
            return
        active = is_current_media_bookmarked(app)
        ico = _build_bookmark_icon(active=active)
        btn.configure(
            image=ico,
            fg_color=("#FEF3C7", "#231B54") if active else THEME["bg_btn_sec"],
            border_color=("#D97706", SV_BOOKMARK_ACTIVE) if active else THEME["border"],
        )
        btn._bm_icon_ref = ico
    except Exception:
        pass


def resume_saved_vod_entry(app, entry):
    """Avvia il VOD salvato riprendendo dal minutaggio salvato (chiude eventuale overlay)."""
    close_saved_vods_overlay(app)
    if not isinstance(entry, dict):
        return
    pos_sec = int(max(0, entry.get("position_sec") or 0))
    vid = str(entry.get("vod_id") or "").strip()
    ch = str(entry.get("channel") or "").strip()
    if vid:
        vod_info = {
            "id": vid,
            "channel": ch,
            "display_name": entry.get("display_name") or ch,
            "title": entry.get("title") or "VOD",
            "game": entry.get("game") or "Archivio VOD",
            "duration": int(entry.get("duration_sec") or 0),
            "thumbnail_url": entry.get("thumbnail_url") or "",
            "avatar_url": entry.get("avatar_url") or "",
            "_resume_sec": pos_sec,
        }
        app.start_vod_stream(vod_info)
        return

    # Voce salvata da live senza ancora vod_id: risolvi in background l'ultimo VOD del canale
    if ch:
        def _worker():
            found = None
            try:
                eng = getattr(app, "engine", None)
                if eng is not None and hasattr(eng, "get_channel_vods"):
                    vods = eng.get_channel_vods(ch) or []
                    if isinstance(vods, list) and vods:
                        found = dict(vods[0])
            except Exception:
                found = None

            def _go():
                if not getattr(app, "app_running", True):
                    return
                if found and found.get("id"):
                    found.setdefault("channel", ch)
                    found.setdefault("display_name", entry.get("display_name") or ch)
                    found["_resume_sec"] = pos_sec
                    app.start_vod_stream(found)
                else:
                    # Fallback: apri la live se l'archivio non è ancora disponibile
                    app.start_live_stream(ch)

            app._safe_ui(_go)

        threading.Thread(target=_worker, daemon=True).start()


# =====================================================================
# WIDGET SIDEBAR "VOD Salvati" (MAX 2 RIGHE VISIBILI, COMPRIMIBILE)
# =====================================================================
def _build_vod_row_widget(app, parent, entry, compact=True, scope="sidebar"):
    """Card VOD salvato in stile nativo Twixy (sidebar compatta o card ricca nell'overlay)."""
    if not compact:
        return _build_overlay_vod_card(app, parent, entry, scope=scope)

    row = ctk.CTkFrame(
        parent,
        fg_color=SV_BG_ROW,
        corner_radius=10,
        border_width=1,
        border_color=SV_BORDER_ROW,
        height=58,
    )
    row.pack(fill="x", padx=0, pady=3)
    row.pack_propagate(False)

    def _on_enter(_e=None):
        try:
            row.configure(fg_color=SV_BG_ROW_HOVER, border_color=SV_BORDER_ROW_HOVER)
        except Exception:
            pass

    def _on_leave(_e=None):
        try:
            row.configure(fg_color=SV_BG_ROW, border_color=SV_BORDER_ROW)
        except Exception:
            pass

    # 1. Copertina categoria / VOD a sinistra
    thumb_sz = (40, 48)
    thumb_lbl = ctk.CTkLabel(row, text="", width=thumb_sz[0], height=thumb_sz[1], cursor="hand2")
    thumb_lbl.pack(side="left", padx=(6, 8), pady=4)

    def _apply_thumb(im, lbl=thumb_lbl):
        try:
            if lbl.winfo_exists():
                lbl._thumb_ref = im
                lbl.configure(image=im)
        except Exception:
            pass

    ph = _request_category_thumb(app, entry, size=thumb_sz, on_ready=_apply_thumb)
    thumb_lbl.configure(image=ph)
    thumb_lbl._thumb_ref = ph
    thumb_lbl.bind("<Button-1>", lambda _e, ent=entry: resume_saved_vod_entry(app, ent))

    # 3. Colonna Azioni a destra (Rimuovi discreto + Riprendi accent)
    act_col = ctk.CTkFrame(row, fg_color="transparent", width=26)
    act_col.pack(side="right", padx=(6, 6), pady=4)
    act_col.pack_propagate(False)

    rm_btn = ctk.CTkButton(
        act_col, text="✕", width=22, height=22, corner_radius=6,
        fg_color=THEME["bg_btn_sec"], hover_color=SV_DANGER, text_color=SV_TEXT_SECONDARY,
        border_width=1, border_color=SV_BORDER_ROW,
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        command=lambda k=entry.get("key"): remove_saved_vod(app, k),
    )
    rm_btn.pack(side="top", pady=(0, 4))
    if hasattr(app, "_bind_tooltip"):
        app._bind_tooltip(rm_btn, "Rimuovi dai salvati")

    play_btn = ctk.CTkButton(
        act_col, text="▶", width=22, height=22, corner_radius=6,
        fg_color=SV_ACCENT, hover_color=THEME["accent_hover"], text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        command=lambda ent=entry: resume_saved_vod_entry(app, ent),
    )
    play_btn.pack(side="top")
    if hasattr(app, "_bind_tooltip"):
        app._bind_tooltip(play_btn, "Riprendi")

    # 2. Colonna Info centrale
    info_col = ctk.CTkFrame(row, fg_color="transparent")
    info_col.pack(side="left", fill="both", expand=True, pady=4)

    name_txt = _trunc(entry.get("display_name") or entry.get("channel") or "Streamer", 18)
    game_s = str(entry.get("game") or "").strip()
    title_s = str(entry.get("title") or "").strip()
    if game_s and title_s and game_s.lower() != title_s.lower():
        sub_raw = f"{game_s} • {title_s}"
    else:
        sub_raw = game_s or title_s or "VOD salvato"
    sub_txt = _trunc(sub_raw, 26)

    pos_s = int(max(0, entry.get("position_sec") or 0))
    dur_s = int(max(0, entry.get("duration_sec") or 0))
    dur_lbl = _fmt_hms(dur_s) if dur_s > 0 else "--:--:--"
    time_txt = f"{_fmt_hms(pos_s)} / {dur_lbl}"
    pct = min(1.0, max(0.0, (pos_s / float(dur_s)) if dur_s > 0 else 0.0))

    n_lbl = ctk.CTkLabel(
        info_col, text=name_txt, anchor="w",
        font=ctk.CTkFont("Segoe UI", 12, "bold"),
        text_color=SV_TEXT_PRIMARY, height=15, cursor="hand2",
    )
    n_lbl.pack(fill="x", anchor="w")

    s_lbl = ctk.CTkLabel(
        info_col, text=sub_txt, anchor="w",
        font=ctk.CTkFont("Segoe UI", 9),
        text_color=SV_TEXT_SECONDARY, height=12, cursor="hand2",
    )
    s_lbl.pack(fill="x", anchor="w")

    t_lbl = ctk.CTkLabel(
        info_col, text=time_txt, anchor="w",
        font=ctk.CTkFont("Consolas", 9, "bold"),
        text_color=SV_TEXT_TIME, height=12, cursor="hand2",
    )
    t_lbl.pack(fill="x", anchor="w")

    pb_h = 3
    pb = tk.Canvas(info_col, height=pb_h, bg=_state.tk_color(SV_TRACK), bd=0, highlightthickness=0)
    pb.pack(fill="x", pady=(3, 0))

    row_ref = {"t_lbl": t_lbl, "pb": pb, "ratio": pct}

    def _draw_pb(ev=None, cnv=pb, ratio=None, h_px=pb_h, ref=row_ref):
        r_use = ref["ratio"] if ratio is None else float(ratio)
        w_px = int((ev.width if ev is not None else cnv.winfo_width()) or 120)
        cnv.delete("all")
        cnv.configure(bg=_state.tk_color(SV_TRACK))
        fill_w = int(round(w_px * max(0.0, min(1.0, r_use))))
        if fill_w > 0:
            mid_w = max(1, int(fill_w * 0.65))
            cnv.create_rectangle(0, 0, mid_w, h_px, fill=SV_ACCENT, outline="")
            if fill_w > mid_w:
                cnv.create_rectangle(mid_w, 0, fill_w, h_px, fill=SV_ACCENT_LIGHT, outline="")

    row_ref["draw_fn"] = _draw_pb
    ent_key = str(entry.get("key") or "")
    if ent_key:
        if not isinstance(getattr(app, "_saved_vod_row_refs", None), dict):
            app._saved_vod_row_refs = {"sidebar": {}, "overlay": {}}
        app._saved_vod_row_refs.setdefault(scope, {})[ent_key] = row_ref

    pb.bind("<Configure>", _draw_pb)
    pb.after(20, _draw_pb)

    for w_click in (row, info_col, n_lbl, s_lbl, t_lbl):
        w_click.bind("<Enter>", _on_enter, add="+")
        w_click.bind("<Leave>", _on_leave, add="+")
        w_click.bind("<Button-1>", lambda _e, ent=entry: resume_saved_vod_entry(app, ent), add="+")


def _build_overlay_vod_card(app, parent, entry, scope="overlay"):
    """Card ampia e moderna per il menu 'Mostra tutti i VOD', perfettamente coerente col tema Twixy."""
    card = ctk.CTkFrame(
        parent,
        fg_color=SV_BG_ROW,
        corner_radius=12,
        border_width=1,
        border_color=SV_BORDER_ROW,
        height=94,
    )
    card.pack(fill="x", padx=6, pady=5)
    card.pack_propagate(False)

    def _on_enter(_e=None):
        try:
            card.configure(fg_color=SV_BG_ROW_HOVER, border_color=SV_BORDER_ROW_HOVER)
        except Exception:
            pass

    def _on_leave(_e=None):
        try:
            card.configure(fg_color=SV_BG_ROW, border_color=SV_BORDER_ROW)
        except Exception:
            pass

    # 1. Copertina a sinistra (60x76)
    thumb_sz = (60, 76)
    thumb_lbl = ctk.CTkLabel(card, text="", width=thumb_sz[0], height=thumb_sz[1], cursor="hand2")
    thumb_lbl.pack(side="left", padx=(10, 12), pady=8)

    def _apply_thumb(im, lbl=thumb_lbl):
        try:
            if lbl.winfo_exists():
                lbl._thumb_ref = im
                lbl.configure(image=im)
        except Exception:
            pass

    ph = _request_category_thumb(app, entry, size=thumb_sz, on_ready=_apply_thumb)
    thumb_lbl.configure(image=ph)
    thumb_lbl._thumb_ref = ph
    thumb_lbl.bind("<Button-1>", lambda _e, ent=entry: resume_saved_vod_entry(app, ent))

    # 3. Azioni a destra: tasto primario "▶ Riprendi" + cestino/rimuovi secondario
    act_box = ctk.CTkFrame(card, fg_color="transparent")
    act_box.pack(side="right", padx=(10, 12), pady=12)

    play_btn = ctk.CTkButton(
        act_box, text="▶  Riprendi", width=106, height=34, corner_radius=9,
        fg_color=SV_ACCENT, hover_color=THEME["accent_hover"], text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI", 12, "bold"),
        command=lambda ent=entry: resume_saved_vod_entry(app, ent),
    )
    play_btn.pack(side="left", padx=(0, 6))

    rm_btn = ctk.CTkButton(
        act_box, text="✕", width=34, height=34, corner_radius=9,
        fg_color=THEME["bg_btn_sec"], hover_color=SV_DANGER, text_color=SV_TEXT_PRIMARY,
        border_width=1, border_color=SV_BORDER_ROW,
        font=ctk.CTkFont("Segoe UI", 12, "bold"),
        command=lambda k=entry.get("key"): remove_saved_vod(app, k),
    )
    rm_btn.pack(side="left")
    if hasattr(app, "_bind_tooltip"):
        app._bind_tooltip(rm_btn, "Rimuovi dai VOD salvati")

    # 2. Colonna Info centrale
    info_col = ctk.CTkFrame(card, fg_color="transparent")
    info_col.pack(side="left", fill="both", expand=True, pady=8)

    top_meta = ctk.CTkFrame(info_col, fg_color="transparent", height=22)
    top_meta.pack(fill="x", anchor="w")
    top_meta.pack_propagate(False)

    disp_name = _trunc(entry.get("display_name") or entry.get("channel") or "Streamer", 30)
    n_lbl = ctk.CTkLabel(
        top_meta, text=disp_name, anchor="w",
        font=ctk.CTkFont("Segoe UI", 14, "bold"),
        text_color=SV_TEXT_PRIMARY, cursor="hand2",
    )
    n_lbl.pack(side="left")

    game_s = str(entry.get("game") or "").strip()
    if game_s:
        g_pill = ctk.CTkLabel(
            top_meta, text=_trunc(game_s, 26), height=20, corner_radius=8,
            fg_color=THEME["bg_tag"], text_color=THEME["text_purple"],
            font=ctk.CTkFont("Segoe UI", 10, "bold"), padx=8,
        )
        g_pill.pack(side="left", padx=(8, 0))

    if entry.get("bookmarked"):
        bm_ico = _build_bookmark_icon(active=True, size=(11, 13))
        bm_pill = ctk.CTkLabel(
            top_meta, text=" Salvato", image=bm_ico, compound="left",
            height=20, corner_radius=8,
            fg_color=("#FEF3C7", "#1C1638"), text_color=("#92400E", "#FDE68A"),
            font=ctk.CTkFont("Segoe UI", 10, "bold"), padx=7,
        )
        bm_pill._bm_ref = bm_ico
        bm_pill.pack(side="left", padx=(6, 0))

    title_s = str(entry.get("title") or "").strip() or (game_s or "VOD salvato")
    s_lbl = ctk.CTkLabel(
        info_col, text=_trunc(title_s, 72), anchor="w",
        font=ctk.CTkFont("Segoe UI", 11),
        text_color=SV_TEXT_SECONDARY, height=18, cursor="hand2",
    )
    s_lbl.pack(fill="x", anchor="w", pady=(2, 2))

    pos_s = int(max(0, entry.get("position_sec") or 0))
    dur_s = int(max(0, entry.get("duration_sec") or 0))
    dur_lbl = _fmt_hms(dur_s) if dur_s > 0 else "--:--:--"
    time_txt = f"{_fmt_hms(pos_s)} / {dur_lbl}"
    pct = min(1.0, max(0.0, (pos_s / float(dur_s)) if dur_s > 0 else 0.0))

    time_row = ctk.CTkFrame(info_col, fg_color="transparent", height=16)
    time_row.pack(fill="x", anchor="w")
    time_row.pack_propagate(False)

    t_lbl = ctk.CTkLabel(
        time_row, text=time_txt, anchor="w",
        font=ctk.CTkFont("Consolas", 11, "bold"),
        text_color=SV_TEXT_PRIMARY, cursor="hand2",
    )
    t_lbl.pack(side="left")

    pct_lbl = ctk.CTkLabel(
        time_row, text=f"{int(round(pct * 100))}%" if dur_s > 0 else "", anchor="e",
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        text_color=THEME["text_purple"],
    )
    pct_lbl.pack(side="right")

    pb_h = 5
    pb = tk.Canvas(info_col, height=pb_h, bg=_state.tk_color(SV_TRACK), bd=0, highlightthickness=0)
    pb.pack(fill="x", pady=(4, 0))

    row_ref = {"t_lbl": t_lbl, "pb": pb, "ratio": pct}

    def _draw_pb(ev=None, cnv=pb, ratio=None, h_px=pb_h, ref=row_ref):
        r_use = ref["ratio"] if ratio is None else float(ratio)
        w_px = int((ev.width if ev is not None else cnv.winfo_width()) or 160)
        cnv.delete("all")
        cnv.configure(bg=_state.tk_color(SV_TRACK))
        fill_w = int(round(w_px * max(0.0, min(1.0, r_use))))
        if fill_w > 0:
            mid_w = max(1, int(fill_w * 0.65))
            cnv.create_rectangle(0, 0, mid_w, h_px, fill=SV_ACCENT, outline="")
            if fill_w > mid_w:
                cnv.create_rectangle(mid_w, 0, fill_w, h_px, fill=SV_ACCENT_LIGHT, outline="")

    row_ref["draw_fn"] = _draw_pb
    ent_key = str(entry.get("key") or "")
    if ent_key:
        if not isinstance(getattr(app, "_saved_vod_row_refs", None), dict):
            app._saved_vod_row_refs = {"sidebar": {}, "overlay": {}}
        app._saved_vod_row_refs.setdefault(scope, {})[ent_key] = row_ref

    pb.bind("<Configure>", _draw_pb)
    pb.after(20, _draw_pb)

    for w_click in (card, info_col, top_meta, n_lbl, s_lbl, time_row, t_lbl):
        w_click.bind("<Enter>", _on_enter, add="+")
        w_click.bind("<Leave>", _on_leave, add="+")
        w_click.bind("<Button-1>", lambda _e, ent=entry: resume_saved_vod_entry(app, ent), add="+")


def toggle_saved_vods_sidebar_collapsed(app):
    """Chiude/apre la lista dei VOD salvati nel frame a sinistra lasciando sempre visibile il pulsantino per riaprirla."""
    cur = bool(getattr(app, "_saved_vods_collapsed", False))
    new_val = not cur
    app._saved_vods_collapsed = new_val
    try:
        if isinstance(getattr(app, "config_data", None), dict):
            app.config_data["saved_vods_collapsed"] = new_val
            if hasattr(app, "save_config"):
                app.save_config()
    except Exception:
        pass
    refresh_saved_vods_ui(app)


def build_saved_vods_sidebar_card(app):
    """Mantiene gli stub compatibili per il core senza mostrare la sezione VOD Salvati nella sidebar sinistra
    (già presente nella Home Dashboard e nell'overlay 'Mostra tutti')."""
    app._saved_vods_collapsed = True
    parent_host = getattr(app, "_sb_compat_hidden", None) or getattr(app, "sidebar_card_shell", None) or app.left_sidebar
    card = ctk.CTkFrame(parent_host, fg_color="transparent", width=1, height=1)
    app.saved_vods_sidebar_card = card
    app._saved_vods_inner = card
    app._saved_vods_hdr = card
    app.saved_vods_count_lbl = ctk.CTkLabel(card, text="0")
    app.saved_vods_collapse_btn = ctk.CTkButton(card, text="+", width=1, height=1)
    app.saved_vods_sidebar_list = ctk.CTkFrame(card, fg_color="transparent", width=1, height=1)
    app.saved_vods_footer_btn = ctk.CTkButton(card, text="", width=1, height=1)
    try:
        app.after(1200, lambda: _sync_saved_vods_real_durations_async(app))
    except Exception:
        pass
    return card


def refresh_saved_vods_ui(app):
    """Aggiorna overlay VOD Salvati, Archivio VOD e Home Dashboard (nessuna card nella sidebar sinistra)."""
    card = getattr(app, "saved_vods_sidebar_card", None)
    if card is not None:
        try:
            if card.winfo_exists() and card.winfo_manager():
                card.pack_forget()
        except Exception:
            pass

    items = list_saved_vods(app)
    if not items:
        close_saved_vods_overlay(app)

    # Se l'overlay centrale è aperto, aggiorna anche quello
    ov = getattr(app, "_saved_vods_overlay", None)
    if ov is not None and ov.winfo_exists() and ov.winfo_manager():
        _render_saved_vods_overlay_list(app)
    # Se l'utente e' nell'Archivio VOD, aggiorna i banner bookmark sulle card
    if getattr(app, "_center_scene", "") == "vods" and hasattr(app, "_render_vods_grid"):
        try:
            app._render_vods_grid()
        except Exception:
            pass
    try:
        from .home_view import schedule_home_refresh
        schedule_home_refresh(app, delay_ms=140)
    except Exception:
        pass


# =====================================================================
# OVERLAY CENTRALE "MOSTRA TUTTI I VOD" (STILE & TEMA NATIVO TWIXY)
# =====================================================================
def _render_saved_vods_overlay_list(app):
    sc = getattr(app, "_saved_vods_overlay_scroll", None)
    hdr_lbl = getattr(app, "_saved_vods_overlay_title", None)
    sub_lbl = getattr(app, "_saved_vods_overlay_sub", None)
    if sc is None or not sc.winfo_exists():
        return
    for w in sc.winfo_children():
        w.destroy()
    if not isinstance(getattr(app, "_saved_vod_row_refs", None), dict):
        app._saved_vod_row_refs = {"sidebar": {}, "overlay": {}}
    app._saved_vod_row_refs["overlay"] = {}

    all_items = list_saved_vods(app)
    q_var = getattr(app, "_saved_vods_search_var", None)
    q_low = str(q_var.get() if q_var is not None else "").strip().lower()
    if q_low:
        items = [
            it for it in all_items
            if q_low in str(it.get("display_name") or "").lower()
            or q_low in str(it.get("channel") or "").lower()
            or q_low in str(it.get("game") or "").lower()
            or q_low in str(it.get("title") or "").lower()
        ]
    else:
        items = all_items

    if hdr_lbl is not None and hdr_lbl.winfo_exists():
        hdr_lbl.configure(text="VOD Salvati")
    if sub_lbl is not None and sub_lbl.winfo_exists():
        n_tot = len(all_items)
        if q_low:
            sub_lbl.configure(text=f"{len(items)} trovati su {n_tot} salvati • Riprendi dal minutaggio esatto")
        else:
            sub_lbl.configure(text=f"{n_tot} {'VOD salvato' if n_tot == 1 else 'VOD salvati'} • Riprendi dal minutaggio esatto")

    if not items:
        msg = "Nessun VOD corrisponde alla ricerca." if q_low else "Nessun VOD salvato o in sospeso."
        ctk.CTkLabel(
            sc, text=msg,
            font=ctk.CTkFont("Segoe UI", 13), text_color=SV_TEXT_SECONDARY,
        ).pack(pady=48)
        return
    for entry in items:
        _build_overlay_vod_card(app, sc, entry, scope="overlay")


def _sync_saved_vods_real_durations_async(app):
    """Riallinea via Twitch GQL la durata reale dei VOD salvati (corregge subito durate sballate di live in corso)."""
    eng = getattr(app, "engine", None)
    if eng is None or not hasattr(eng, "gql_post"):
        return
    items = list_saved_vods(app)[:12]
    targets = []
    for ent in items:
        vid = str(ent.get("vod_id") or "").strip()
        if vid and vid.isdigit() and vid not in _DURATION_SYNC_INFLIGHT:
            targets.append((str(ent.get("key") or ""), vid))
            _DURATION_SYNC_INFLIGHT.add(vid)
    if not targets:
        return

    def _worker():
        updates = {}
        try:
            for key, vid in targets:
                try:
                    res = eng.gql_post(
                        {
                            "query": "query($id: ID!) { video(id: $id) { id lengthSeconds createdAt game { name boxArtURL(width: 160, height: 214) } } }",
                            "variables": {"id": vid},
                        },
                        use_auth=False,
                    )
                    v = ((res or {}).get("data") or {}).get("video") or {}
                    if isinstance(v, dict) and v.get("id"):
                        real_len = int(v.get("lengthSeconds") or 0)
                        g = v.get("game") or {}
                        updates[key] = (
                            real_len,
                            str(g.get("name") or "").strip(),
                            str(g.get("boxArtURL") or "").strip(),
                        )
                except Exception:
                    pass
        finally:
            for _k, vid in targets:
                _DURATION_SYNC_INFLIGHT.discard(vid)

        if not updates:
            return

        def _apply():
            data = load_saved_vods(app)
            changed = False
            for k, (real_len, g_name, g_art) in updates.items():
                ent = data.get(k)
                if not isinstance(ent, dict):
                    continue
                pos_s = int(ent.get("position_sec") or 0)
                if real_len > 0:
                    new_dur = max(real_len, pos_s)
                    if int(ent.get("duration_sec") or 0) != new_dur:
                        ent["duration_sec"] = new_dur
                        changed = True
                if g_name and not ent.get("game"):
                    ent["game"] = g_name
                    changed = True
                if g_art and ent.get("category_art_url") != g_art:
                    ent["category_art_url"] = g_art
                    changed = True
            if changed:
                persist_saved_vods(app, trigger_sync=False)
                refresh_saved_vods_ui(app)

        if getattr(app, "app_running", True):
            try:
                if hasattr(app, "_safe_ui"):
                    app._safe_ui(_apply)
                else:
                    app.after(0, _apply)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()


def open_saved_vods_overlay(app):
    """Apre l'intera GUI dei VOD salvati / da recuperare sopra `center_stage` (funziona sia da Home che da Player!)."""
    try:
        if hasattr(app, "_hide_vod_hover_hud"):
            app._hide_vod_hover_hud()
    except Exception:
        pass
    host = getattr(app, "center_stage", None) or getattr(app, "video_stage", None)
    if host is None or not host.winfo_exists():
        return
    ov = getattr(app, "_saved_vods_overlay", None)
    if ov is not None:
        try:
            if not ov.winfo_exists() or ov.master is not host:
                if ov.winfo_exists():
                    ov.destroy()
                ov = None
                app._saved_vods_overlay = None
        except Exception:
            ov = None
            app._saved_vods_overlay = None
    if ov is None:
        ov = ctk.CTkFrame(
            host,
            fg_color=THEME["bg_page"],
            corner_radius=14,
            border_width=1,
            border_color=THEME["border_glow"],
        )
        app._saved_vods_overlay = ov

        # Header moderno coerente con Archivio VOD / Categorie / Header Twixy
        top = ctk.CTkFrame(
            ov,
            fg_color=THEME["bg_card"],
            height=64,
            corner_radius=14,
            border_width=1,
            border_color=THEME["border_glow"],
        )
        top.pack(fill="x", padx=12, pady=(12, 8))
        top.pack_propagate(False)

        left_blk = ctk.CTkFrame(top, fg_color="transparent")
        left_blk.pack(side="left", fill="y", padx=(12, 8), pady=10)

        ico_box = ctk.CTkFrame(
            left_blk, width=38, height=38, corner_radius=10,
            fg_color=THEME["bg_tag"], border_width=1, border_color=THEME["border"],
        )
        ico_box.pack(side="left", padx=(0, 10))
        ico_box.pack_propagate(False)
        clk = _build_clock_icon((18, 18))
        ico_lbl = ctk.CTkLabel(ico_box, text="", image=clk)
        ico_lbl._clk_ref = clk
        ico_lbl.pack(expand=True)

        txt_blk = ctk.CTkFrame(left_blk, fg_color="transparent")
        txt_blk.pack(side="left", fill="y")

        app._saved_vods_overlay_title = ctk.CTkLabel(
            txt_blk, text="VOD Salvati",
            font=ctk.CTkFont("Segoe UI", 16, "bold"), text_color=SV_TEXT_PRIMARY, anchor="w", height=22,
        )
        app._saved_vods_overlay_title.pack(anchor="w")

        app._saved_vods_overlay_sub = ctk.CTkLabel(
            txt_blk, text="Riprendi dal minutaggio esatto",
            font=ctk.CTkFont("Segoe UI", 11), text_color=SV_TEXT_SECONDARY, anchor="w", height=16,
        )
        app._saved_vods_overlay_sub.pack(anchor="w")

        # Controlli a destra: solo tasto Chiudi (nessuna barra di ricerca VOD)
        ctk.CTkButton(
            top, text="✕  Chiudi", width=96, height=34, corner_radius=10,
            fg_color=SV_DANGER, hover_color=SV_DANGER_HOVER, text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=lambda: close_saved_vods_overlay(app),
        ).pack(side="right", padx=(8, 12))
        app._saved_vods_search_var = None

        # Contenitore lista scrollabile in stile card Twixy
        list_shell = ctk.CTkFrame(
            ov,
            fg_color=THEME["bg_card"],
            corner_radius=14,
            border_width=1,
            border_color=THEME["border"],
        )
        list_shell.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        app._saved_vods_overlay_scroll = ctk.CTkScrollableFrame(
            list_shell, fg_color="transparent", corner_radius=10,
        )
        app._saved_vods_overlay_scroll.pack(fill="both", expand=True, padx=6, pady=6)

    _render_saved_vods_overlay_list(app)
    _sync_saved_vods_real_durations_async(app)
    app._saved_vods_overlay_open = True
    # Se il Mini-PiP Hero era in primo piano sulla Home, nascondilo finché l'overlay VOD è aperto
    try:
        vs = getattr(app, "video_stage", None)
        pb = getattr(app, "_home_pip_bar", None)
        app._home_pip_last_geom = None
        if vs is not None and vs.winfo_exists() and vs.winfo_manager() == "place":
            vs.place_forget()
        if pb is not None and pb.winfo_exists() and pb.winfo_manager():
            pb.place_forget()
    except Exception:
        pass
    ov.place(relx=0.0, rely=0.0, relwidth=1.0, relheight=1.0)
    ov.lift()
    try:
        if hasattr(app, "_hide_vod_hover_hud"):
            app._hide_vod_hover_hud()
    except Exception:
        pass


def close_saved_vods_overlay(app, restore_pip=True):
    app._saved_vods_overlay_open = False
    ov = getattr(app, "_saved_vods_overlay", None)
    if ov is not None:
        try:
            if ov.winfo_exists() and ov.winfo_manager():
                ov.place_forget()
        except Exception:
            pass
    if restore_pip and getattr(app, "_center_scene", "") == "home":
        try:
            from .home_view import is_player_active_for_home_pip, sync_home_hero_pip
            if is_player_active_for_home_pip(app):
                app._home_pip_last_geom = None
                sync_home_hero_pip(app)
        except Exception:
            pass


hide_saved_vods_overlay = close_saved_vods_overlay
