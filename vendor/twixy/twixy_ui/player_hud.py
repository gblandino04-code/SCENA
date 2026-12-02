"""Overlay interattivi 104x104 LIVE/VOD, HUD fullscreen, telemetria MPV/VLC e tuning cache/delay."""

import os
import sys
import time

from . import _state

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

_HUD_ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_HUD_BTN_SIZES = {
    "rewind": (68, 72),
    "pause": (56, 68),
    "play": (58, 68),
    "forward": (68, 72),
}
_HUD_HIT_SQ = 78


def _build_custom_hud_icon_pair(path, target_w, target_h):
    """Converte un PNG RGBA in coppia (normal, hover) PhotoImage con chroma-key #010203 senza frange."""
    from PIL import Image, ImageEnhance, ImageTk

    if not os.path.isfile(path):
        return None
    src = Image.open(path).convert("RGBA")
    key_rgb = (1, 2, 3)

    def _fit_and_key(img_rgba, scale_fac=1.0, bright=1.0, sat=1.0):
        im = img_rgba
        if abs(bright - 1.0) > 0.01 or abs(sat - 1.0) > 0.01:
            r, g, b, a = im.split()
            rgb = Image.merge("RGB", (r, g, b))
            if abs(bright - 1.0) > 0.01:
                rgb = ImageEnhance.Brightness(rgb).enhance(bright)
            if abs(sat - 1.0) > 0.01:
                rgb = ImageEnhance.Color(rgb).enhance(sat)
            im = rgb.convert("RGBA")
            im.putalpha(a)
        sw, sh = im.size
        pad = 3
        max_w = max(16, int(round((target_w - pad * 2) * scale_fac)))
        max_h = max(16, int(round((target_h - pad * 2) * scale_fac)))
        sc = min(max_w / float(max(1, sw)), max_h / float(max(1, sh)))
        nw = max(12, min(target_w, int(round(sw * sc))))
        nh = max(12, min(target_h, int(round(sh * sc))))
        resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        canvas.paste(resized, ((target_w - nw) // 2, (target_h - nh) // 2), resized)

        px = canvas.load()
        out = Image.new("RGB", (target_w, target_h), key_rgb)
        opx = out.load()
        for yy in range(target_h):
            for xx in range(target_w):
                r, g, b, a = px[xx, yy]
                if a < 54:
                    opx[xx, yy] = key_rgb
                else:
                    # Miscela anti-frangia sul viola scurissimo del bordo 3D (mai sul key_rgb)
                    rr = (r * a + 18 * (255 - a)) // 255
                    gg = (g * a + 8 * (255 - a)) // 255
                    bb = (b * a + 42 * (255 - a)) // 255
                    if (rr, gg, bb) == key_rgb:
                        rr, gg, bb = (2, 3, 5)
                    opx[xx, yy] = (rr, gg, bb)
        return ImageTk.PhotoImage(out)

    img_norm = _fit_and_key(src, scale_fac=0.94, bright=1.0, sat=1.0)
    img_hov = _fit_and_key(src, scale_fac=1.0, bright=1.18, sat=1.10)
    return (img_norm, img_hov)


def _apply_custom_hud_icons(app_obj):
    """Sostituisce gli overlay on-screen (-10s, Pausa/Play, +30s) con le nuove icone 3D viola."""
    imgs = getattr(app_obj, "_vod_hud_imgs", None)
    if not isinstance(imgs, dict):
        return
    file_map = {
        "rewind": os.path.join(_HUD_ASSETS_DIR, "hud_rewind.png"),
        "pause": os.path.join(_HUD_ASSETS_DIR, "hud_pause.png"),
        "play": os.path.join(_HUD_ASSETS_DIR, "hud_play.png"),
        "forward": os.path.join(_HUD_ASSETS_DIR, "hud_forward.png"),
    }
    loaded_any = False
    for key, fpath in file_map.items():
        tw, th = _HUD_BTN_SIZES[key]
        try:
            pair = _build_custom_hud_icon_pair(fpath, tw, th)
            if pair is not None:
                imgs[key] = pair
                loaded_any = True
        except Exception:
            pass
    if not loaded_any:
        return

    # Aggiorna le label esistenti (sinistra = -10s, centro = pausa/play, destra = +30s)
    lbl_map = (
        ("_vod_hud_left_lbl", "rewind"),
        ("_vod_hud_center_lbl", "play" if getattr(app_obj, "is_paused", False) else "pause"),
        ("_vod_hud_right_lbl", "forward"),
    )
    for attr, key in lbl_map:
        lbl = getattr(app_obj, attr, None)
        pair = imgs.get(key)
        if lbl is not None and pair is not None:
            try:
                lbl._img_normal, lbl._img_hover = pair
                lbl.configure(image=pair[1] if getattr(lbl, "_is_hovered", False) else pair[0])
            except Exception:
                pass


def _patch_hud_transparency(app_obj):
    _apply_custom_hud_icons(app_obj)
    pairs = list(getattr(app_obj, "_vod_hud_pairs", None) or [])
    if not pairs:
        return
    norm_pairs = []
    norm_wins = []
    size_list = [_HUD_BTN_SIZES["rewind"], _HUD_BTN_SIZES["pause"], _HUD_BTN_SIZES["forward"]]
    for idx, pair in enumerate(pairs):
        win = None
        hit_win = None
        lbl = None
        iw, ih = size_list[idx] if idx < len(size_list) else (92, 96)
        if isinstance(pair, dict):
            win = pair.get("win")
            hit_win = pair.get("hit_win")
            lbl = pair.get("lbl")
        elif isinstance(pair, (tuple, list)) and len(pair) >= 4:
            hit_win = pair[0]
            win = pair[3]
            try:
                kids = win.winfo_children() if win is not None else []
                lbl = kids[0] if kids else None
            except Exception:
                lbl = None
        if win is None or hit_win is None:
            continue
        norm_pairs.append((hit_win, _HUD_HIT_SQ, _HUD_HIT_SQ, win, iw, ih))
        norm_wins.append((hit_win, _HUD_HIT_SQ, _HUD_HIT_SQ))
        norm_wins.append((win, iw, ih))

        def _set_hover(hovered, w=win, hw=hit_win, lb=lbl):
            try:
                hov = bool(hovered)
                hw._hud_hovered_state = hov
                if lb is not None:
                    lb._is_hovered = hov
                    if hov and getattr(lb, "_img_hover", None):
                        lb.configure(image=lb._img_hover)
                    elif not hov and getattr(lb, "_img_normal", None):
                        lb.configure(image=lb._img_normal)
                hw.attributes("-alpha", 0.08 if hov else 0.012)
                w.attributes("-alpha", 0.82 if hov else 0.50)
            except Exception:
                pass

        def _on_enter(_e=None, fn=_set_hover):
            fn(True)

        def _on_leave(_e=None, w=win, hw=hit_win, fn=_set_hover):
            try:
                px, py = w.winfo_pointerxy()
                for box in (w, hw):
                    rx, ry = box.winfo_rootx(), box.winfo_rooty()
                    bw, bh = box.winfo_width(), box.winfo_height()
                    if rx <= px <= (rx + bw) and ry <= py <= (ry + bh):
                        return
            except Exception:
                pass
            fn(False)

        try:
            hit_win._hud_set_hover = _set_hover
            _set_hover(bool(getattr(lbl, "_is_hovered", False)) if lbl is not None else False)
            for widget in (hit_win, win, lbl):
                if widget is not None:
                    widget.bind("<Enter>", _on_enter)
                    widget.bind("<Leave>", _on_leave)
        except Exception:
            pass
    if norm_pairs:
        app_obj._vod_hud_pairs = norm_pairs
        app_obj._vod_hud_wins = norm_wins
    app_obj._hud_alpha_patched = True

def _redesigned_build_vod_hover_hud(self):
    res = _state.orig._orig_build_vod_hover_hud(self)
    _patch_hud_transparency(self)
    return res

def _get_effective_video_screen_rect(self):
    """Restituisce (vx, vy, vw, vh) reali sullo schermo del video attivo:
    in Fullscreen Win32 overlay usa sempre _fs_host_rect / _fs_host_win (mai le vecchie coordinate windowed di video_canvas!)."""
    if getattr(self, "_fs_overlay_active", False):
        rect = getattr(self, "_fs_host_rect", None)
        if rect and len(rect) == 4 and int(rect[2]) > 200 and int(rect[3]) > 150:
            vx, vy, vw, vh = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
            if getattr(self, "_fs_chat_open", False):
                vw = max(320, vw - int(getattr(self, "_fs_chat_px_w", 0) or 0))
            return vx, vy, vw, vh
        fs_w = getattr(self, "_fs_host_win", None)
        if fs_w is not None:
            try:
                if fs_w.winfo_exists():
                    fw, fh = int(fs_w.winfo_width() or 0), int(fs_w.winfo_height() or 0)
                    if fw > 200 and fh > 150:
                        if getattr(self, "_fs_chat_open", False):
                            fw = max(320, fw - int(getattr(self, "_fs_chat_px_w", 0) or 0))
                        return int(fs_w.winfo_rootx()), int(fs_w.winfo_rooty()), fw, fh
            except Exception:
                pass
    vc = getattr(self, "video_canvas", None)
    if vc is None or not vc.winfo_exists():
        return None
    if getattr(self, "is_fullscreen", False) and sys.platform.startswith("win"):
        try:
            import ctypes, ctypes.wintypes as wt
            rc = wt.RECT()
            if ctypes.windll.user32.GetWindowRect(int(vc.winfo_id()), ctypes.byref(rc)):
                rw, rh = int(rc.right - rc.left), int(rc.bottom - rc.top)
                if rw > 200 and rh > 150:
                    return int(rc.left), int(rc.top), rw, rh
        except Exception:
            pass
    vx = int(vc.winfo_rootx())
    vy = int(vc.winfo_rooty())
    vw = int(vc.winfo_width())
    vh = int(vc.winfo_height())
    return (vx, vy, vw, vh) if (vw > 10 and vh > 10) else None


def _redesigned_show_vod_hover_hud(self, vx=None, vy=None, vw=None, vh=None):
    if not getattr(self, "_hud_alpha_patched", False):
        _patch_hud_transparency(self)
    # In Fullscreen (overlay Win32 SetParent o nativo) ignora sempre le coordinate windowed passate dal core
    # e usa il rettangolo reale dello schermo intero cosi' Indietro / Pausa / Avanti sono perfettamente centrati!
    if getattr(self, "_fs_overlay_active", False) or getattr(self, "is_fullscreen", False) or (
        vx is None or vy is None or vw is None or vh is None
    ):
        eff = _get_effective_video_screen_rect(self)
        if eff is None:
            return
        vx, vy, vw, vh = eff
    if not getattr(self, "_vod_hud_pairs", None):
        return
    try:
        self._set_vod_center_paused_ui(bool(getattr(self, "is_paused", False)))
    except Exception:
        pass
    was_vis = bool(getattr(self, "vod_hover_hud_visible", False))
    hit_sq = _HUD_HIT_SQ
    cy = vy + vh // 2
    cx_c = vx + vw // 2
    # Posizione bilanciata: più raccolti verso il centro ma ben distanziati dal tasto Pausa
    dx = max(hit_sq + 54, min(int(vw * 0.21), 240))
    lx_c = max(vx + hit_sq // 2 + 12, cx_c - dx)
    rx_c = min(vx + vw - hit_sq // 2 - 12, cx_c + dx)
    rw, rh = _HUD_BTN_SIZES["rewind"]
    pw, ph = _HUD_BTN_SIZES["pause"]
    fw, fh = _HUD_BTN_SIZES["forward"]
    centers = [(lx_c, cy, rw, rh), (cx_c, cy, pw, ph), (rx_c, cy, fw, fh)]
    is_fs = bool(getattr(self, "is_fullscreen", False))
    for idx, (px_c, py_c, iw, ih) in enumerate(centers):
        pairs = getattr(self, "_vod_hud_pairs", [])
        if idx >= len(pairs):
            break
        hit_win, hw, hh, win, _, _ = pairs[idx]
        try:
            hit_win.geometry(f"{hw}x{hh}+{px_c - hw // 2}+{py_c - hh // 2}")
            win.geometry(f"{iw}x{ih}+{px_c - iw // 2}+{py_c - ih // 2}")
            top_changed = getattr(hit_win, "_cur_topmost", None) != is_fs
            if not was_vis or top_changed:
                hit_win.attributes("-topmost", is_fs)
                win.attributes("-topmost", is_fs)
                hit_win._cur_topmost = is_fs
                if not was_vis:
                    fn_hov = getattr(hit_win, "_hud_set_hover", None)
                    if fn_hov is not None:
                        fn_hov(False)
                    hit_win.deiconify()
                    win.deiconify()
                hit_win.lift()
                win.lift()
                if sys.platform.startswith("win"):
                    import ctypes
                    u32 = ctypes.windll.user32
                    GA_ROOT = 2
                    hw_root = int(u32.GetAncestor(int(hit_win.winfo_id()), GA_ROOT) or hit_win.winfo_id())
                    w_root = int(u32.GetAncestor(int(win.winfo_id()), GA_ROOT) or win.winfo_id())
                    ptr_mask = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1
                    z_after = ctypes.c_void_p((-1 if is_fs else -2) & ptr_mask).value
                    u32.SetWindowPos(hw_root, z_after, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010)
                    u32.SetWindowPos(w_root, z_after, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010)
        except Exception:
            pass
    self.vod_hover_hud_visible = True
    return None


def _redesigned_hide_vod_hover_hud(self):
    if getattr(self, "_fs_manage_vod_hud", False):
        return None
    fn = getattr(_state.orig, "_orig_hide_vod_hover_hud", None)
    if callable(fn):
        return fn(self)
    self.vod_hover_hud_visible = False
    return None

def _is_saved_vods_overlay_open(app):
    """True se l'overlay centrale 'Mostra tutti i VOD' è aperto sopra il video."""
    try:
        ov = getattr(app, "_saved_vods_overlay", None)
        return bool(ov is not None and ov.winfo_exists() and ov.winfo_manager())
    except Exception:
        return False


def _is_app_or_hud_foreground(app):
    """True solo se Twixy (o un suo HUD/menu interno) ha il focus in primo piano e non è minimizzata."""
    try:
        if app.state() == "iconic":
            return False
    except Exception:
        pass
    if not sys.platform.startswith("win"):
        return True
    try:
        import ctypes
        user32 = ctypes.windll.user32
        GA_ROOT = 2
        fg_raw = user32.GetForegroundWindow()
        if not fg_raw:
            return False
        fg_hwnd = int(user32.GetAncestor(int(fg_raw), GA_ROOT) or fg_raw)
        main_hwnd = int(user32.GetAncestor(int(app.winfo_id()), GA_ROOT) or app.winfo_id())
        allowed = {main_hwnd}
        for attr in ("fs_hud", "pip_hud", "_inapp_drawer_win", "_fs_host_win", "_info_sheet_win"):
            w = getattr(app, attr, None)
            if w is not None:
                try:
                    if w.winfo_exists():
                        rh = int(user32.GetAncestor(int(w.winfo_id()), GA_ROOT) or w.winfo_id())
                        if rh:
                            allowed.add(rh)
                except Exception:
                    pass
        for item in (getattr(app, "_vod_hud_wins", None) or ()):
            try:
                hw = item[0] if isinstance(item, (tuple, list)) else item
                if hw and hw.winfo_exists():
                    rh = int(user32.GetAncestor(int(hw.winfo_id()), GA_ROOT) or hw.winfo_id())
                    if rh:
                        allowed.add(rh)
            except Exception:
                pass
        return fg_hwnd in allowed
    except Exception:
        return True


def _redesigned_is_vod_overlay_allowed(self, mx=None, my=None):
    try:
        if not getattr(self, "app_running", True):
            return False
        if getattr(self, "is_pip", False) or getattr(self, "is_multiview", False) or getattr(self, "is_gaming_mode", False):
            return False
        if getattr(self, "_center_scene", "video") != "video":
            return False
        if not getattr(self, "is_playing_vod", False):
            return False
        # Non mostrare mai gli overlay centrali (indietro/pausa/avanti) sopra 'Mostra tutti i VOD' o menu aperti
        if _is_saved_vods_overlay_open(self) or getattr(self, "_inapp_menu_open", False):
            return False
        if self.state() == "iconic":
            return False
        vc = getattr(self, "video_canvas", None)
        if vc is None or (not getattr(self, "_fs_overlay_active", False) and not vc.winfo_viewable()):
            return False
        if mx is not None and my is not None:
            sv_card = getattr(self, "saved_vods_sidebar_card", None)
            if _is_point_in_widget(sv_card, mx, my):
                return False
            sv_ov = getattr(self, "_saved_vods_overlay", None)
            if _is_point_in_widget(sv_ov, mx, my):
                return False
        if sys.platform.startswith("win"):
            import ctypes, ctypes.wintypes
            user32 = ctypes.windll.user32
            GA_ROOT = 2
            main_hwnd = int(user32.GetAncestor(int(self.winfo_id()), GA_ROOT) or self.winfo_id())
            allowed = {main_hwnd}
            for item in (getattr(self, "_vod_hud_wins", None) or []):
                try:
                    hw = item[0] if isinstance(item, (tuple, list)) else item
                    if hw and hw.winfo_exists():
                        rhw = int(user32.GetAncestor(int(hw.winfo_id()), GA_ROOT) or hw.winfo_id())
                        if rhw:
                            allowed.add(rhw)
                except Exception:
                    pass
            for _extra_attr in ("fs_hud", "_fs_host_win"):
                fs_h = getattr(self, _extra_attr, None)
                if fs_h is not None:
                    try:
                        if fs_h.winfo_exists():
                            rhw = int(user32.GetAncestor(int(fs_h.winfo_id()), GA_ROOT) or fs_h.winfo_id())
                            if rhw:
                                allowed.add(rhw)
                    except Exception:
                        pass
            fg_raw = user32.GetForegroundWindow()
            fg_hwnd = int(user32.GetAncestor(int(fg_raw), GA_ROOT) or fg_raw) if fg_raw else 0
            if fg_hwnd not in allowed:
                return False
            if mx is not None and my is not None:
                pt = ctypes.wintypes.POINT(int(mx), int(my))
                pt_w = int(user32.WindowFromPoint(pt) or 0)
                pt_root = int(user32.GetAncestor(pt_w, GA_ROOT) or pt_w) if pt_w else 0
                if pt_root not in allowed:
                    return False
        return True
    except Exception:
        return False

def _redesigned_build_fullscreen_hud(self):
    res = _state.orig._orig_build_fullscreen_hud(self)
    try:
        fs_h = getattr(self, "fs_hud", None)
        if fs_h is not None and fs_h.winfo_exists():
            fs_h.attributes("-alpha", 0.84)
        lbl = getattr(self, "fs_time_lbl", None)
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(width=148, anchor="center")
        sl = getattr(self, "fs_seek_slider", None)
        if sl is not None and sl.winfo_exists() and not getattr(sl, "_twixy_press_bound", False):
            sl._twixy_press_bound = True
            sl.bind("<ButtonPress-1>", self._on_seek_press)
    except Exception:
        pass
    return res

def _redesigned_show_fullscreen_hud(self):
    if not getattr(self, "is_fullscreen", False) or not _is_app_or_hud_foreground(self):
        try:
            if getattr(self, "fs_hud_visible", False) and hasattr(self, "_hide_fullscreen_hud"):
                self._hide_fullscreen_hud()
        except Exception:
            pass
        return
    fs_h = getattr(self, "fs_hud", None)
    if fs_h is None:
        return
    try:
        if not fs_h.winfo_exists():
            return
        # Imposta prima layout e geometria ESATTA (mai deiconify() alle vecchie coordinate windowed!)
        if getattr(self, "is_playing_vod", False):
            if hasattr(self, "fs_seek_row") and hasattr(self, "fs_ctrl_row"):
                if not self.fs_seek_row.winfo_manager():
                    self.fs_seek_row.pack(side="top", fill="x", before=self.fs_ctrl_row)
            hw, hh = 800, 88
        else:
            if hasattr(self, "fs_seek_row"):
                self.fs_seek_row.pack_forget()
            hw, hh = 780, 52

        if getattr(self, "_fs_overlay_active", False) and getattr(self, "_fs_host_rect", None):
            mx, my, mw, mh = self._fs_host_rect
            eff_mw = max(320, int(mw) - (int(getattr(self, "_fs_chat_px_w", 0) or 0) if getattr(self, "_fs_chat_open", False) else 0))
            hw = min(hw, max(300, eff_mw - 20))
            px = int(mx) + max(10, (eff_mw - hw) // 2)
            py = int(my) + max(10, int(mh) - hh - 28)
        else:
            target_stage = self.multiview_frame if getattr(self, "is_multiview", False) else self.video_stage
            vx, vy = int(target_stage.winfo_rootx()), int(target_stage.winfo_rooty())
            vw, vh = max(320, int(target_stage.winfo_width())), max(200, int(target_stage.winfo_height()))
            hw = min(hw, max(300, vw - 20))
            px = vx + max(10, (vw - hw) // 2)
            py = vy + max(10, vh - hh - 28)

        fs_h.geometry(f"{hw}x{hh}+{px}+{py}")
        if not getattr(self, "fs_hud_visible", False):
            fs_h.update_idletasks()
            fs_h.attributes("-topmost", True)
            fs_h.deiconify()
            fs_h.lift()
            self.fs_hud_visible = True
        else:
            fs_h.attributes("-topmost", True)
            fs_h.lift()
    except Exception:
        pass
    try:
        if not getattr(self, "is_playing_vod", False):
            self._sync_live_time_widgets()
    except Exception:
        pass
    return None

def _silence_inactive_engine(app, target_engine):
    """Silenzia e arresta immediatamente il motore INATTIVO così VLC e MPV non possono mai riprodurre audio insieme."""
    is_mpv = "MPV" in str(target_engine or "")
    if is_mpv:
        vp = getattr(app, "vlc_player", None)
        if vp is not None:
            try:
                vp.audio_set_mute(True)
            except Exception:
                pass
            try:
                vp.audio_set_volume(0)
            except Exception:
                pass
            try:
                vp.stop()
            except Exception:
                pass
            try:
                vp.set_media(None)
            except Exception:
                pass
    else:
        try:
            from .player_dvr import _kill_child_mpv_processes, _kill_proc_hard
            _kill_proc_hard(getattr(app, "mpv_proc", None))
            _kill_child_mpv_processes(app)
            app.mpv_proc = None
        except Exception:
            pass


def _recover_live_soft(self, ch, inf, force=False):
    """Recupero anti-stallo engine-aware: rispetta rigorosamente il motore attivo (mai avviare VLC se è attivo MPV!).

    `force=True` e' usato per le riaperture RICHIESTE dal proxy (bridge CloudFront, flag `_need_soft_reopen` gia' consumato):
    il limite di 2.5s tra due recover vale solo per i watchdog, altrimenti la richiesta andrebbe persa in silenzio e il
    player resterebbe sul profilo/flusso sbagliato."""
    try:
        if not getattr(self, "current_channel", "") or getattr(self, "is_playing_vod", False):
            return
        now_t = time.monotonic()
        soft_ts = float(getattr(self, "_soft_recover_ts", 0.0) or 0.0)
        if not force and (now_t - soft_ts) < 2.5:
            return
        self._soft_recover_ts = now_t

        try:
            eng_name = str(self.engine_var.get() or "")
        except Exception:
            eng_name = str((getattr(self, "config_data", None) or {}).get("player_engine", "VLC (LibVLC)"))
        is_mpv = "MPV" in eng_name
        # Unica fonte di verità: URL attivo dello slot proxy (CloudFront dopo un bridge), mai lo stato app vecchio
        from .ad_stripper_dvr import get_live_reopen_source
        primary_url, bk_url, src_tag = get_live_reopen_source(self)
        try:
            from .live_diagnostics import live_diag_record_action, _sanitize_url_host
            live_diag_record_action(
                self, "SOFT_RECOVER",
                f"Watchdog soft recover su {eng_name} | riapertura da {src_tag} -> {_sanitize_url_host(primary_url)}",
            )
        except Exception:
            pass
        _silence_inactive_engine(self, eng_name)

        if is_mpv:
            # Con MPV attivo: non toccare MAI vlc_player; riavvia pulito su MPV con nuovo req_id
            if primary_url:
                self._stream_request_id = int(getattr(self, "_stream_request_id", 0) or 0) + 1
                self._play_url(primary_url, start_time_ms=0, backup_url=bk_url, req_id=self._stream_request_id)
                return
            self.start_live_stream(ch, inf)
            return

        # Motore VLC attivo: riapri sempre dalla fonte unica (anche senza media corrente: dopo un bridge/stop il media e' None)
        if primary_url:
            self._stream_request_id = int(getattr(self, "_stream_request_id", 0) or 0) + 1
            self._play_url(primary_url, start_time_ms=0, backup_url=bk_url, req_id=self._stream_request_id)
            return
    except Exception:
        pass
    self.start_live_stream(ch, inf)


def _redesigned_on_engine_changed(self, chosen_engine):
    """Switch pulito e istantaneo tra MPV e VLC: invalida i worker precedenti, silenzia e uccide il vecchio motore."""
    try:
        self.config_data["player_engine"] = chosen_engine
        if hasattr(self, "engine_var") and self.engine_var.get() != chosen_engine:
            self.engine_var.set(chosen_engine)
        self.save_config()
    except Exception:
        pass

    # Invalida TUTTI i worker _playback_worker / volume-sync / seek in volo del vecchio motore
    self._stream_request_id = int(getattr(self, "_stream_request_id", 0) or 0) + 1
    new_req = self._stream_request_id
    try:
        from .live_diagnostics import live_diag_record_action
        live_diag_record_action(self, "ENGINE_SWITCH", f"Cambio motore -> {chosen_engine}")
    except Exception:
        pass

    if getattr(self, "is_multiview", False) and getattr(self, "multi_tiles", None):
        return _state.orig._orig_on_engine_changed(self, chosen_engine)

    # Arresta e silenzia IMMEDIATAMENTE qualsiasi motore attivo (zero duplicazione audio o vecchio audio in desync)
    try:
        self._stop_all_engines()
    except Exception:
        pass
    _silence_inactive_engine(self, chosen_engine)

    q = ""
    try:
        q = str(self.quality_var.get() or "")
    except Exception:
        q = ""
    if not getattr(self, "is_playing_vod", False):
        # Live: riapri dalla fonte unica (slot proxy) -> resta su CloudFront se il bridge è già attivo
        from .ad_stripper_dvr import get_live_reopen_source
        r_url, r_bk, _r_src = get_live_reopen_source(self, quality=q)
        if r_url:
            self._play_url(r_url, start_time_ms=0, backup_url=r_bk, req_id=new_req)
        return
    cur_quals = getattr(self, "current_qualities", None) or {}
    if q and q in cur_quals and cur_quals[q]:
        b_map = getattr(self, "current_backup_qualities", None) or {}
        b_url = b_map.get(q) or next(iter(b_map.values()), None)
        start_ms = max(0, int(getattr(self, "_bg_curr_ms", 0) or 0)) if getattr(self, "is_playing_vod", False) else 0
        self._play_url(cur_quals[q], start_time_ms=start_ms, backup_url=b_url, req_id=new_req)
    elif getattr(self, "_live_primary_stream_url", "") and not getattr(self, "is_playing_vod", False):
        self._play_url(
            self._live_primary_stream_url,
            start_time_ms=0,
            backup_url=getattr(self, "_live_primary_backup_url", None),
            req_id=new_req,
        )


def _redesigned_on_quality_changed(self, chosen_q):
    """Cambio qualità pulito: aggiorna req_id, filtra i backup alla stessa risoluzione e non duplica mai l'audio."""
    if getattr(self, "is_multiview", False) and getattr(self, "multi_tiles", None):
        return _state.orig._orig_on_quality_changed(self, chosen_q)
    cur_quals = getattr(self, "current_qualities", None) or {}
    if chosen_q not in cur_quals:
        return
    self._cached_quality_str = str(chosen_q or "")
    self._stream_request_id = int(getattr(self, "_stream_request_id", 0) or 0) + 1
    new_req = self._stream_request_id
    try:
        from .live_diagnostics import live_diag_record_action
        live_diag_record_action(self, "QUALITY_SWITCH", f"Cambio qualità -> {chosen_q}")
    except Exception:
        pass
    saved_ms = max(0, int(getattr(self, "_bg_curr_ms", 0) or 0)) if getattr(self, "is_playing_vod", False) else 0
    raw_bk = getattr(self, "current_backup_qualities", None) or {}
    sel_h = _parse_quality_height(chosen_q)
    b_url = raw_bk.get(chosen_q)
    if not b_url and raw_bk:
        if sel_h >= 720:
            min_h = 900 if sel_h >= 900 else sel_h
            hi_bk = [v for k, v in raw_bk.items() if v and _parse_quality_height(k) >= min_h]
            b_url = hi_bk[0] if hi_bk else next(iter(raw_bk.values()), None)
        else:
            b_url = next(iter(raw_bk.values()), None)
    play_u = cur_quals[chosen_q]
    if not getattr(self, "is_playing_vod", False):
        # Live su CloudFront Live-Edge: cambia qualità restando su CloudFront (fonte unica = slot proxy)
        from .ad_stripper_dvr import get_live_reopen_source
        r_url, r_bk, r_src = get_live_reopen_source(self, quality=chosen_q, quality_change=True)
        if r_url and r_src == "slot_cloudfront":
            play_u, b_url = r_url, (r_bk or b_url)
    self._play_url(play_u, start_time_ms=saved_ms, backup_url=b_url, req_id=new_req)

# CloudFront Live-Edge (segmenti da 10s, finestra da 3 segmenti): partenza SEMPRE 2 segmenti indietro, anche in Turbo.
# Con lsi=-1 l'unico cuscinetto era 1 segmento: un manifest scoperto in ritardo bastava a portare la cache a 0.
# NOTA: valore ipotizzato dall'analisi dei log, non misurato; si verifica con `cache_min_sec` nei heartbeat.
_CF_LIVE_START_INDEX = -2


def _url_is_cf_live(url):
    return "/index-dvr.m3u8" in str(url or "").lower()


def _cf_catchup_thresholds(turbo_lvl):
    """(hi, lo): soglie di `demuxer-cache-duration` (s) per il catch-up su CloudFront.
    Sopra `hi` si accelera, a `lo` o meno si torna a 1.0x. Con segmenti da 10s la cache ha un dente di sega da ~10s,
    quindi `lo` tiene un margine di ~8.5-10s sopra lo zero: la cache non deve MAI scendere verso 0.19s / 0.0s."""
    if int(turbo_lvl or 0) >= 2:
        return 12.5, 8.5
    return 14.0, 10.0


def _get_turbo_zero_delay_level(app):
    try:
        cfg = getattr(app, "config_data", None) or {}
        if "turbo_zero_delay_level" in cfg:
            lvl = int(cfg.get("turbo_zero_delay_level") or 0)
            return max(0, min(2, lvl))
        return 1 if bool(cfg.get("turbo_zero_delay", False)) else 0
    except Exception:
        return 0


def _is_turbo_zero_delay(app):
    return _get_turbo_zero_delay_level(app) >= 1


def _redesigned_get_live_delay_ms(self):
    lvl = _get_turbo_zero_delay_level(self)
    if lvl >= 2:
        return 150
    if lvl == 1:
        return 600
    try:
        return max(1000, int(_state.orig._orig_get_live_delay_ms(self) or 1000))
    except Exception:
        return 2500

def _redesigned_background_player_telemetry_worker(self):
    import time
    last_recover_ts = 0.0
    while getattr(self, "app_running", True):
        fast_dvr = (
            getattr(self, "_live_dvr_want_end_dist_ms", None) is not None
            or time.monotonic() <= float(getattr(self, "_live_dvr_verify_until", 0.0) or 0.0)
        )
        time.sleep(0.22 if fast_dvr else 0.45)
        try:
            eng_name = str((getattr(self, "config_data", None) or {}).get("player_engine", "VLC (LibVLC)"))
        except Exception:
            eng_name = "VLC (LibVLC)"
        if "MPV" in eng_name:
            proc = getattr(self, "mpv_proc", None)
            if proc is not None and proc.poll() is None:
                try:
                    self._bg_is_playing = True
                    if getattr(self, "current_channel", "") and not getattr(self, "is_multiview", False):
                        d_pos = self._query_mpv_ipc_property("duration")
                        tot_ing_m = 0
                        pruned_m = 0
                        if getattr(self, "_live_dvr_active", False):
                            srv_t = getattr(getattr(self, "engine", None), "ad_stripper", None)
                            if srv_t is not None and hasattr(srv_t, "get_live_dvr_stats"):
                                st_t = srv_t.get_live_dvr_stats("main")
                                pruned_m = int(st_t.get("pruned_ms") or 0)
                                tot_ing_m = pruned_m + int(st_t.get("buf_ms") or 0)
                        if d_pos is not None and float(d_pos) > 0:
                            d_ms = int(float(d_pos) * 1000)
                            prev_d = int(getattr(self, "_bg_total_ms", 0) or 0)
                            self._bg_total_ms = d_ms
                            if getattr(self, "_live_dvr_active", False):
                                if getattr(self, "_live_dvr_pts_diff_ms", None) is None and tot_ing_m > 0:
                                    self._live_dvr_pts_diff_ms = max(0, d_ms - tot_ing_m) if pruned_m == 0 else (d_ms - tot_ing_m)
                                if d_ms > prev_d + 200:
                                    self._live_dvr_end_seed_ms = d_ms
                                    self._live_dvr_end_mono = time.monotonic()
                        pdiff_m = int(getattr(self, "_live_dvr_pts_diff_ms", 0) or 0)
                        base_d_ms = max(int((d_pos or 0.0) * 1000), (tot_ing_m + pdiff_m) if tot_ing_m > 0 else 0)
                        w_seed_m = int(getattr(self, "_live_dvr_wall_seed_ms", 0) or 0)
                        w_mono_m = getattr(self, "_live_dvr_wall_mono", None)
                        if w_seed_m > 0 and w_mono_m is not None:
                            w_now_m = w_seed_m + int(max(0.0, time.monotonic() - float(w_mono_m)) * 1000.0)
                            real_d_sec = max(base_d_ms, min(base_d_ms + 2200, w_now_m)) / 1000.0
                        else:
                            real_d_sec = base_d_ms / 1000.0
                        t_pos = self._query_mpv_ipc_property("time-pos")
                        if getattr(self, "_live_dvr_active", False) and d_pos is not None and float(d_pos) > 0 and t_pos is not None:
                            want_dist_ms = getattr(self, "_live_dvr_want_end_dist_ms", None)
                            if want_dist_ms is not None:
                                dist_sec = float(want_dist_ms) / 1000.0
                                now_m = time.monotonic()
                                enter_m = float(getattr(self, "_live_dvr_enter_mono", now_m) or now_m)
                                desired_sec = max(0.0, real_d_sec - dist_sec)
                                # Attendi fino a 1.4s se MPV sta ancora caricando il manifest oltre la posizione desiderata (mai seekare vicino a EOF)
                                if float(d_pos) >= desired_sec + 1.5 or (now_m - enter_m) >= 1.4:
                                    safe_cap = max(0.0, float(d_pos) - 1.5)
                                    target_sec = max(0.0, min(safe_cap, desired_sec))
                                    self._send_mpv_ipc(["seek", target_sec, "absolute+exact"])
                                    self._live_dvr_want_end_dist_ms = None
                                    self._live_dvr_verify_dist_sec = dist_sec
                                    self._live_dvr_verify_until = now_m + 3.2
                                    self._live_seek_lock_until = now_m + 1.2
                                    self._bg_curr_ms = int(target_sec * 1000)
                            else:
                                v_dist = getattr(self, "_live_dvr_verify_dist_sec", None)
                                if v_dist is not None and time.monotonic() >= float(getattr(self, "_live_seek_lock_until", 0.0) or 0.0):
                                    now_v = time.monotonic()
                                    if now_v <= float(getattr(self, "_live_dvr_verify_until", 0.0) or 0.0):
                                        desired_sec = max(0.0, real_d_sec - float(v_dist))
                                        if float(d_pos) >= desired_sec + 1.5:
                                            cur_dist_m = real_d_sec - float(t_pos)
                                            if abs(cur_dist_m - float(v_dist)) > 0.8:
                                                target_sec = max(0.0, min(max(0.0, float(d_pos) - 1.5), desired_sec))
                                                self._send_mpv_ipc(["seek", target_sec, "absolute+exact"])
                                                self._live_seek_lock_until = now_v + 1.2
                                                self._bg_curr_ms = int(target_sec * 1000)
                                            self._live_dvr_verify_dist_sec = None
                                    else:
                                        self._live_dvr_verify_dist_sec = None
                        if not getattr(self, "seeking_drag", False):
                            t_ms_val = int(float(t_pos) * 1000) if (t_pos is not None and float(t_pos) >= 0) else None
                            arch_active = bool(getattr(self, "_live_archive_active", False))
                            arch_tgt = int(getattr(self, "_live_archive_target_ms", 0) or 0)
                            lock_until = float(getattr(self, "_live_seek_lock_until", 0.0) or 0.0)
                            now_p = time.monotonic()
                            if arch_active and t_ms_val is not None:
                                arrived = (abs(t_ms_val - arch_tgt) <= 3000) and (arch_tgt <= 10000 or t_ms_val > 1500)
                                past_lock = now_p >= lock_until and (arch_tgt <= 10000 or t_ms_val > 1500 or now_p >= (lock_until + 2.5))
                                if arrived or past_lock:
                                    self._bg_curr_ms = t_ms_val
                                    if arrived:
                                        self._live_seek_lock_until = 0.0
                            elif getattr(self, "is_playing_vod", False) and t_ms_val is not None:
                                vod_lock = float(getattr(self, "_vod_seek_lock_until", 0.0) or 0.0)
                                vod_anc = int(getattr(self, "_vod_anchor_ms", 0) or 0)
                                vod_arrived = abs(t_ms_val - vod_anc) <= 6000
                                if now_p >= vod_lock or vod_arrived:
                                    self._bg_curr_ms = t_ms_val
                                    if vod_arrived and vod_lock > now_p:
                                        self._vod_seek_lock_until = 0.0
                            elif now_p >= lock_until and t_ms_val is not None:
                                self._bg_curr_ms = t_ms_val
                            if getattr(self, "is_playing_vod", False) and t_ms_val is not None:
                                self._vod_last_real_player_ms = t_ms_val
                                self._vod_last_real_player_mono = now_p

                        try:
                            from .live_diagnostics import live_diag_tick
                            live_diag_tick(self, is_mpv=True, mpv_t_pos=t_pos)
                        except Exception:
                            pass

                        # Watchdog anti-stallo per MPV su live normale (non tocca anti-ad: usa _recover_live_soft solo su freeze/EOF reali)
                        if (
                            not getattr(self, "is_paused", False)
                            and not getattr(self, "is_playing_vod", False)
                            and not getattr(self, "is_multiview", False)
                            and not getattr(self, "_live_archive_active", False)
                            and not getattr(self, "_live_dvr_active", False)
                            and getattr(self, "current_channel", "")
                            and time.monotonic() >= float(getattr(self, "_turbo_switch_guard_until", 0.0) or 0.0)
                        ):
                            srv_live_m = getattr(getattr(self, "engine", None), "ad_stripper", None)
                            if srv_live_m is not None and hasattr(srv_live_m, "pop_slot_soft_reopen") and srv_live_m.pop_slot_soft_reopen("main"):
                                last_recover_ts = time.time()
                                self._mpv_live_prog_mono = time.monotonic()
                                self._mpv_live_start_mono = time.monotonic()
                                ch_sw = self.current_channel
                                inf_sw = dict(self.current_stream_info or {})
                                self._safe_ui(lambda c=ch_sw, inf=inf_sw: self._recover_live_soft(c, inf, force=True))
                                continue
                            is_cf_live_m = bool(
                                srv_live_m is not None
                                and hasattr(srv_live_m, "is_slot_cloudfront_live")
                                and srv_live_m.is_slot_cloudfront_live("main")
                            )
                            now_w = time.monotonic()
                            start_w = float(getattr(self, "_mpv_live_start_mono", 0.0) or 0.0)
                            if start_w <= 0.0:
                                self._mpv_live_start_mono = now_w
                                start_w = now_w
                            turbo_lvl = _get_turbo_zero_delay_level(self)
                            prev_w = int(getattr(self, "_mpv_live_prog_t", -1) or -1)
                            if t_pos is not None and float(t_pos) >= 0:
                                t_ms_w = int(float(t_pos) * 1000)
                                if prev_w < 0 or abs(t_ms_w - prev_w) >= 120:
                                    self._mpv_live_prog_t = t_ms_w
                                    self._mpv_live_prog_mono = now_w
                                    self._mpv_preroll_wait_mono = 0.0
                                elif (now_w - start_w) >= 7.0:
                                    stuck_sec = now_w - float(getattr(self, "_mpv_live_prog_mono", now_w) or now_w)
                                    eof_hit = False
                                    if stuck_sec >= 2.5:
                                        try:
                                            eof_hit = bool(self._query_mpv_ipc_property("eof-reached"))
                                        except Exception:
                                            eof_hit = False
                                    if eof_hit or stuck_sec >= 12.0:
                                        now_ts = time.time()
                                        cooldown_rec = 10.0 if eof_hit else 16.0
                                        if (now_ts - last_recover_ts) >= cooldown_rec:
                                            last_recover_ts = now_ts
                                            self._mpv_live_prog_mono = now_w
                                            self._mpv_live_start_mono = now_w
                                            ch_rec = self.current_channel
                                            inf_rec = dict(self.current_stream_info or {})
                                            self._safe_ui(lambda c=ch_rec, inf=inf_rec: self._recover_live_soft(c, inf))
                            elif prev_w < 0 and (now_w - start_w) >= 3.5:
                                # Se MPV non ha MAI mostrato un frame (prev_w < 0):
                                # 1) se MPV e' gia' andato in idle-active (fallito open/demuxer -> schermo nero), recupera subito!
                                # 2) altrimenti recupera dopo 9s (Turbo) o 10.5s (Turbo=0) su TUTTI i livelli Turbo.
                                idle_dead = False
                                try:
                                    idle_dead = bool(self._query_mpv_ipc_property("idle-active"))
                                except Exception:
                                    idle_dead = False
                                stall_wait_thr = 9.0 if turbo_lvl >= 1 else 10.5
                                if idle_dead or (now_w - start_w) >= stall_wait_thr:
                                    now_ts = time.time()
                                    cd_startup = 7.0 if idle_dead else 12.0
                                    if (now_ts - last_recover_ts) >= cd_startup:
                                        last_recover_ts = now_ts
                                        self._mpv_live_start_mono = now_w
                                        self._mpv_live_prog_mono = now_w
                                        ch_rec = self.current_channel
                                        inf_rec = dict(self.current_stream_info or {})
                                        self._safe_ui(lambda c=ch_rec, inf=inf_rec: self._recover_live_soft(c, inf))
                            # Solo in Turbo 0 Delay: micro catch-up sopra la durata di 1 segmento (>2.7s / >3.6s su 2s; su 10s CF: >12.5s T2 / >14.0s T1) così il buffer non scende MAI a 0 causando freeze!
                            if turbo_lvl >= 1:
                                check_iv = 0.7 if turbo_lvl >= 2 else 1.2
                                last_cu = float(getattr(self, "_turbo_catchup_mono", 0.0) or 0.0)
                                if (now_w - last_cu) >= check_iv:
                                    self._turbo_catchup_mono = now_w
                                    try:
                                        c_dur = self._query_mpv_ipc_property("demuxer-cache-duration")
                                        if c_dur is not None:
                                            c_dur_f = float(c_dur)
                                            cur_spd = bool(getattr(self, "_turbo_speed_boosted", False))
                                            if is_cf_live_m:
                                                hi_thr, lo_thr = _cf_catchup_thresholds(turbo_lvl)
                                            else:
                                                hi_thr = 5.5 if turbo_lvl >= 2 else 6.8
                                                lo_thr = 3.2 if turbo_lvl >= 2 else 4.2
                                            boost_val = 1.05 if turbo_lvl >= 2 else 1.04
                                            if c_dur_f > hi_thr and not cur_spd:
                                                self._send_mpv_ipc(["set_property", "speed", boost_val])
                                                self._turbo_speed_boosted = True
                                            elif c_dur_f <= lo_thr and cur_spd:
                                                self._send_mpv_ipc(["set_property", "speed", 1.0])
                                                self._turbo_speed_boosted = False
                                    except Exception:
                                        pass
                            elif getattr(self, "_turbo_speed_boosted", False):
                                try:
                                    self._send_mpv_ipc(["set_property", "speed", 1.0])
                                except Exception:
                                    pass
                                self._turbo_speed_boosted = False
                        elif (
                            getattr(self, "is_playing_vod", False)
                            and not getattr(self, "is_paused", False)
                            and not getattr(self, "seeking_drag", False)
                        ):
                            # Se si sta guardando il VOD di una live in corso e MPV tocca un falso EOF per transizione rete, riapri subito dal punto corrente
                            try:
                                srv_v = getattr(getattr(self, "engine", None), "ad_stripper", None)
                                vst = srv_v.get_vod_proxy_stats("main") if (srv_v and hasattr(srv_v, "get_vod_proxy_stats")) else None
                                if vst and vst.get("is_ongoing_event"):
                                    eof_v = bool(self._query_mpv_ipc_property("eof-reached"))
                                    now_ev = time.time()
                                    if eof_v and (now_ev - last_recover_ts) >= 6.0:
                                        last_recover_ts = now_ev
                                        from .player_dvr import _reopen_current_vod_at, _vod_norm_curr_ms
                                        resume_ev_ms = max(0, int(_vod_norm_curr_ms(self)))
                                        self._safe_ui(lambda ms=resume_ev_ms: _reopen_current_vod_at(self, ms))
                            except Exception:
                                pass
                except Exception:
                    pass
            elif (
                proc is not None
                and proc.poll() is not None
                and not getattr(self, "is_playing_vod", False)
                and not getattr(self, "is_multiview", False)
                and not getattr(self, "is_paused", False)
                and getattr(self, "current_channel", "")
                and time.monotonic() >= float(getattr(self, "_turbo_switch_guard_until", 0.0) or 0.0)
            ):
                if getattr(self, "_live_archive_active", False):
                    now = time.time()
                    if (now - last_recover_ts) >= 5.0:
                        last_recover_ts = now
                        self.mpv_proc = None
                        self._safe_ui(self._jump_to_live_edge)
                else:
                    try:
                        from .live_diagnostics import live_diag_tick
                        live_diag_tick(self, is_mpv=True, mpv_t_pos=None)
                    except Exception:
                        pass
                    now = time.time()
                    prev_w_dead = int(getattr(self, "_mpv_live_prog_t", -1) or -1)
                    if prev_w_dead < 0:
                        # MPV e' uscito prima del 1° frame (es. pre-roll ad 15s di Twitch su tumblurr che da' 0 segmenti puliti):
                        # RIUSA lo stesso token con _recover_live_soft (come cambiare VLC->MPV) invece di start_live_stream che azzera il timer pre-roll!
                        if float(getattr(self, "_mpv_preroll_wait_mono", 0.0) or 0.0) <= 0.0:
                            self._mpv_preroll_wait_mono = time.monotonic()
                        wait_el = time.monotonic() - float(self._mpv_preroll_wait_mono)
                        retry_cd = 3.5 if wait_el < 35.0 else 10.0
                        if (now - last_recover_ts) >= retry_cd:
                            last_recover_ts = now
                            ch_rec = self.current_channel
                            inf_rec = dict(self.current_stream_info or {})
                            self.mpv_proc = None
                            if wait_el < 35.0:
                                self._safe_ui(lambda c=ch_rec, inf=inf_rec: self._recover_live_soft(c, inf))
                            else:
                                self._mpv_preroll_wait_mono = 0.0
                                self._safe_ui(lambda c=ch_rec, inf=inf_rec: self.start_live_stream(c, inf))
                    elif (now - last_recover_ts) >= 10.0:
                        last_recover_ts = now
                        self._mpv_preroll_wait_mono = 0.0
                        ch_rec = self.current_channel
                        inf_rec = dict(self.current_stream_info or {})
                        self.mpv_proc = None
                        # MPV uscito dopo aver già riprodotto: riapri dalla fonte unica (slot proxy) senza rigenerare
                        # i token IVS (che riattiverebbero il pre-roll); _recover_live_soft ricade su start_live_stream se serve.
                        self._safe_ui(lambda c=ch_rec, inf=inf_rec: self._recover_live_soft(c, inf))
            continue

        vp = getattr(self, "vlc_player", None)
        if vp is not None:
            try:
                playing = bool(vp.is_playing())
                self._bg_is_playing = playing
                if getattr(self, "current_channel", "") and not getattr(self, "is_multiview", False):
                    v_len = int(vp.get_length() or 0)
                    tot_ing_v = 0
                    pruned_v = 0
                    if getattr(self, "_live_dvr_active", False):
                        srv_t = getattr(getattr(self, "engine", None), "ad_stripper", None)
                        if srv_t is not None and hasattr(srv_t, "get_live_dvr_stats"):
                            st_t = srv_t.get_live_dvr_stats("main")
                            pruned_v = int(st_t.get("pruned_ms") or 0)
                            tot_ing_v = pruned_v + int(st_t.get("buf_ms") or 0)
                    if v_len > 0:
                        prev_vl = int(getattr(self, "_bg_total_ms", 0) or 0)
                        self._bg_total_ms = v_len
                        if getattr(self, "_live_dvr_active", False):
                            if getattr(self, "_live_dvr_pts_diff_ms", None) is None and tot_ing_v > 0:
                                # Se pruned_v == 0, v_len < tot_ing_v è solo ritardo di refresh .m3u8 di VLC (non PTS offset negativo)
                                self._live_dvr_pts_diff_ms = max(0, v_len - tot_ing_v) if pruned_v == 0 else (v_len - tot_ing_v)
                            if v_len > prev_vl + 200:
                                self._live_dvr_end_seed_ms = v_len
                                self._live_dvr_end_mono = time.monotonic()
                    pdiff_v = int(getattr(self, "_live_dvr_pts_diff_ms", 0) or 0)
                    base_vlc_end_ms = max(v_len, (tot_ing_v + pdiff_v) if tot_ing_v > 0 else v_len)
                    w_seed_v = int(getattr(self, "_live_dvr_wall_seed_ms", 0) or 0)
                    w_mono_v = getattr(self, "_live_dvr_wall_mono", None)
                    if w_seed_v > 0 and w_mono_v is not None:
                        w_now_v = w_seed_v + int(max(0.0, time.monotonic() - float(w_mono_v)) * 1000.0)
                        real_vlc_end_ms = max(base_vlc_end_ms, min(base_vlc_end_ms + 2200, w_now_v))
                    else:
                        real_vlc_end_ms = base_vlc_end_ms
                    v_t = int(vp.get_time() or 0)
                    want_ms = getattr(self, "_live_archive_want_start_ms", None)
                    if getattr(self, "_live_archive_active", False) and want_ms is not None and playing and v_len > 0:
                        if want_ms > 4000 and v_t >= 0 and v_t < (want_ms - 4000):
                            now_w = time.monotonic()
                            last_set_w = float(getattr(self, "_live_archive_want_set_mono", 0.0) or 0.0)
                            tries_w = int(getattr(self, "_live_archive_want_tries", 0) or 0)
                            if tries_w >= 3:
                                self._live_archive_want_start_ms = None
                            elif (now_w - last_set_w) >= 1.2:
                                try:
                                    vp.set_time(int(want_ms))
                                    self._live_archive_want_set_mono = now_w
                                    self._live_archive_want_tries = tries_w + 1
                                    self._live_seek_lock_until = now_w + 1.5
                                except Exception:
                                    pass
                                if v_t > 1000:
                                    self._live_archive_want_start_ms = None
                        else:
                            self._live_archive_want_start_ms = None
                    want_dist_ms = getattr(self, "_live_dvr_want_end_dist_ms", None)
                    if getattr(self, "_live_dvr_active", False) and want_dist_ms is not None and playing and v_len > 0:
                        now_s = time.monotonic()
                        enter_v = float(getattr(self, "_live_dvr_enter_mono", now_s) or now_s)
                        desired_vlc_ms = max(0, real_vlc_end_ms - max(1500, int(want_dist_ms) - 900))
                        if v_len >= desired_vlc_ms + 1500 or (now_s - enter_v) >= 1.4:
                            target_vlc_ms = max(0, min(max(0, v_len - 1500), desired_vlc_ms))
                            try:
                                vp.set_time(int(target_vlc_ms))
                                self._live_seek_lock_until = now_s + 1.4
                            except Exception:
                                pass
                            self._live_dvr_clock_offset_ms = 0
                            self._live_dvr_prev_raw_t_ms = target_vlc_ms
                            self._live_dvr_curr_seed_ms = target_vlc_ms
                            self._live_dvr_curr_mono = now_s
                            self._live_dvr_verify_dist_sec = float(want_dist_ms) / 1000.0
                            self._live_dvr_verify_until = now_s + 6.0
                            self._live_dvr_verify_attempts = 0
                            self._live_dvr_jump_candidate = None
                            self._bg_curr_ms = target_vlc_ms
                            self._live_dvr_want_end_dist_ms = None
                    if not getattr(self, "seeking_drag", False) and getattr(self, "_live_archive_active", False) and v_t >= 0:
                        _arch_tgt_v = int(getattr(self, "_live_archive_target_ms", 0) or 0)
                        if (_arch_tgt_v <= 10000 or v_t > 1500) and abs(v_t - _arch_tgt_v) <= 3000:
                            self._live_seek_lock_until = 0.0
                    if not getattr(self, "seeking_drag", False) and time.monotonic() >= float(getattr(self, "_live_seek_lock_until", 0.0) or 0.0):
                        if getattr(self, "_live_dvr_active", False):
                            res_tgt = int(getattr(self, "_live_dvr_resume_target_ms", 0) or 0)
                            if res_tgt > 0:
                                now_r = time.monotonic()
                                if now_r <= float(getattr(self, "_live_dvr_resume_until", 0.0) or 0.0):
                                    if playing and v_t >= 0:
                                        if abs(v_t - res_tgt) > 1800 and v_len > res_tgt + 1200:
                                            nudge_r = 400 if v_t < res_tgt else 0
                                            res_set = min(max(0, v_len - 1200), res_tgt + nudge_r)
                                            try:
                                                vp.set_time(int(res_set))
                                                self._live_seek_lock_until = now_r + 0.9
                                            except Exception:
                                                pass
                                            self._live_dvr_clock_offset_ms = 0
                                            self._live_dvr_prev_raw_t_ms = res_set
                                            self._live_dvr_curr_seed_ms = res_set
                                            self._live_dvr_curr_mono = now_r
                                            self._bg_curr_ms = res_set
                                            self._live_dvr_resume_target_ms = 0
                                else:
                                    self._live_dvr_resume_target_ms = 0
                            v_dist = getattr(self, "_live_dvr_verify_dist_sec", None)
                            if v_dist is not None:
                                now_v = time.monotonic()
                                if now_v <= float(getattr(self, "_live_dvr_verify_until", 0.0) or 0.0):
                                    if playing and v_t > 0 and real_vlc_end_ms > 0:
                                        adj_chk = v_t + int(getattr(self, "_live_dvr_clock_offset_ms", 0) or 0)
                                        want_dist_i = int(round(float(v_dist) * 1000.0))
                                        desired_chk_ms = max(0, real_vlc_end_ms - want_dist_i)
                                        manifest_catching_up = (v_len < desired_chk_ms + 1500) and (real_vlc_end_ms > v_len + 1500)
                                        cur_dist_v = real_vlc_end_ms - adj_chk
                                        err_v = cur_dist_v - want_dist_i
                                        attempts_v = int(getattr(self, "_live_dvr_verify_attempts", 0) or 0)
                                        if manifest_catching_up:
                                            # LibVLC deve ancora ricaricare /live_dvr/main.m3u8 aggiornato: mantieni attiva la verifica
                                            self._live_dvr_verify_until = max(float(getattr(self, "_live_dvr_verify_until", 0.0) or 0.0), now_v + 3.5)
                                        if abs(err_v) > 750 and (not manifest_catching_up or err_v > 2500):
                                            nudge = 450 if err_v > 0 else 0
                                            uncapped_ms = max(0, adj_chk + err_v + nudge)
                                            cap_ms = max(0, v_len - 1500)
                                            corr_ms = min(cap_ms, uncapped_ms)
                                            clamped_v = corr_ms < uncapped_ms - 800
                                            try:
                                                vp.set_time(int(corr_ms))
                                                self._live_seek_lock_until = now_v + 1.1
                                            except Exception:
                                                pass
                                            self._live_dvr_prev_raw_t_ms = corr_ms
                                            self._live_dvr_curr_seed_ms = corr_ms
                                            self._live_dvr_curr_mono = now_v
                                            self._live_dvr_jump_candidate = None
                                            self._bg_curr_ms = corr_ms
                                            self._live_dvr_verify_attempts = attempts_v + 1
                                            if not clamped_v and not manifest_catching_up and self._live_dvr_verify_attempts >= 2:
                                                self._live_dvr_verify_dist_sec = None
                                        elif not manifest_catching_up:
                                            self._live_dvr_verify_dist_sec = None
                                else:
                                    self._live_dvr_verify_dist_sec = None
                            if v_t > 0:
                                prev_raw = int(getattr(self, "_live_dvr_prev_raw_t_ms", -1) or -1)
                                now_c = time.monotonic()
                                cur_off = int(getattr(self, "_live_dvr_clock_offset_ms", 0) or 0)
                                if cur_off > 0 and prev_raw > 0 and v_t > prev_raw + 6000:
                                    # L'eventuale offset era dovuto a un frame transitorio pre-seek: annulla subito
                                    self._live_dvr_clock_offset_ms = 0
                                if prev_raw > 12000 and v_t < (prev_raw - 10000):
                                    try:
                                        v_pos = float(vp.get_position() or 0.0)
                                    except Exception:
                                        v_pos = 0.0
                                    exp_behind = int(getattr(self, "_live_dvr_target_behind_ms", 10000) or 10000)
                                    cand = getattr(self, "_live_dvr_jump_candidate", None)
                                    if cand is None or (now_c - float(cand[0])) > 2.5:
                                        # Primo campione anomalo: attendi conferma al giro successivo per filtrare glitch transitori di LibVLC
                                        self._live_dvr_jump_candidate = (now_c, v_t)
                                        seed_c = int(getattr(self, "_live_dvr_curr_seed_ms", 0) or 0)
                                        if seed_c > 0:
                                            c_mono = float(getattr(self, "_live_dvr_curr_mono", None) or now_c)
                                            c_extra = 0 if getattr(self, "is_paused", False) else min(1500, int(max(0.0, now_c - c_mono) * 1000.0))
                                            self._bg_curr_ms = seed_c + c_extra
                                    elif (now_c - float(cand[0])) >= 0.45:
                                        self._live_dvr_jump_candidate = None
                                        if v_len > 30000 and v_pos < 0.25 and exp_behind < max(20000, v_len - 20000):
                                            re_target = max(0, v_len - exp_behind - 1500)
                                            try:
                                                vp.set_time(int(re_target))
                                                self._live_seek_lock_until = now_c + 1.5
                                            except Exception:
                                                pass
                                            self._live_dvr_clock_offset_ms = 0
                                            self._live_dvr_prev_raw_t_ms = re_target
                                            self._live_dvr_curr_seed_ms = re_target
                                            self._live_dvr_curr_mono = now_c
                                            self._bg_curr_ms = re_target
                                        elif v_t < 6000 and int(cand[1]) < 6000:
                                            self._live_dvr_clock_offset_ms = int(getattr(self, "_live_dvr_clock_offset_ms", 0) or 0) + (prev_raw - v_t)
                                            adj_t = v_t + int(self._live_dvr_clock_offset_ms)
                                            self._live_dvr_prev_raw_t_ms = v_t
                                            self._live_dvr_curr_seed_ms = adj_t
                                            self._live_dvr_curr_mono = now_c
                                            self._bg_curr_ms = adj_t
                                else:
                                    self._live_dvr_jump_candidate = None
                                    self._live_dvr_prev_raw_t_ms = v_t
                                    adj_t = v_t + int(getattr(self, "_live_dvr_clock_offset_ms", 0) or 0)
                                    seed_c = int(getattr(self, "_live_dvr_curr_seed_ms", 0) or 0)
                                    if seed_c <= 0 or adj_t > seed_c + 50 or adj_t < seed_c - 1200:
                                        self._live_dvr_curr_seed_ms = adj_t
                                        self._live_dvr_curr_mono = now_c
                                        self._bg_curr_ms = adj_t
                                    else:
                                        c_mono = float(getattr(self, "_live_dvr_curr_mono", None) or now_c)
                                        c_extra = 0 if getattr(self, "is_paused", False) else min(1300, int(max(0.0, now_c - c_mono) * 1000.0))
                                        self._bg_curr_ms = max(adj_t, seed_c + c_extra)
                                    # Watchdog anti-stallo silenzioso LibVLC: se v_t resta immobile >=4s mentre c'è buffer pronto avanti, sblocca
                                    if playing and not getattr(self, "is_paused", False):
                                        last_pt = int(getattr(self, "_live_dvr_vlc_prog_t", -1) or -1)
                                        if last_pt < 0 or abs(v_t - last_pt) >= 120:
                                            self._live_dvr_vlc_prog_t = v_t
                                            self._live_dvr_vlc_prog_mono = now_c
                                        elif (now_c - float(getattr(self, "_live_dvr_vlc_prog_mono", now_c) or now_c)) >= 4.0:
                                            last_un = float(getattr(self, "_live_dvr_vlc_unstick_ts", 0.0) or 0.0)
                                            if (now_c - last_un) >= 5.5 and real_vlc_end_ms >= adj_t + 4000 and v_len >= adj_t + 2500:
                                                self._live_dvr_vlc_unstick_ts = now_c
                                                self._live_dvr_vlc_prog_mono = now_c
                                                nudge_ms = min(max(0, v_len - 1500), v_t + 300)
                                                try:
                                                    vp.set_time(int(nudge_ms))
                                                    self._live_seek_lock_until = now_c + 1.2
                                                except Exception:
                                                    pass
                            elif playing:
                                now_c = time.monotonic()
                                seed_c = int(getattr(self, "_live_dvr_curr_seed_ms", 0) or 0)
                                if seed_c > 2000:
                                    c_mono = float(getattr(self, "_live_dvr_curr_mono", None) or now_c)
                                    c_extra = 0 if getattr(self, "is_paused", False) else min(2000, int(max(0.0, now_c - c_mono) * 1000.0))
                                    self._bg_curr_ms = seed_c + c_extra
                        elif v_t >= 0:
                            if getattr(self, "_live_archive_active", False) and int(getattr(self, "_live_archive_target_ms", 0) or 0) > 10000 and v_t <= 1500 and time.monotonic() < (float(getattr(self, "_live_seek_lock_until", 0.0) or 0.0) + 2.5):
                                pass
                            else:
                                self._bg_curr_ms = v_t
                            if getattr(self, "is_playing_vod", False):
                                self._vod_last_real_player_ms = int(v_t)
                                self._vod_last_real_player_mono = time.monotonic()
                    try:
                        from .live_diagnostics import live_diag_tick
                        live_diag_tick(self, is_mpv=False)
                    except Exception:
                        pass
                if (
                    not getattr(self, "is_paused", False)
                    and not getattr(self, "is_playing_vod", False)
                    and not getattr(self, "is_multiview", False)
                    and not getattr(self, "_live_archive_active", False)
                    and not getattr(self, "_live_dvr_active", False)
                    and getattr(self, "current_channel", "")
                ):
                    srv_live_v = getattr(getattr(self, "engine", None), "ad_stripper", None)
                    if srv_live_v is not None and hasattr(srv_live_v, "pop_slot_soft_reopen") and srv_live_v.pop_slot_soft_reopen("main"):
                        last_recover_ts = time.time()
                        ch_sw = self.current_channel
                        inf_sw = dict(self.current_stream_info or {})
                        self._safe_ui(lambda c=ch_sw, inf=inf_sw: self._recover_live_soft(c, inf, force=True))
                        continue
                if (
                    not playing
                    and not getattr(self, "is_paused", False)
                    and not getattr(self, "is_playing_vod", False)
                    and not getattr(self, "is_multiview", False)
                    and getattr(self, "current_channel", "")
                    and time.monotonic() >= float(getattr(self, "_turbo_switch_guard_until", 0.0) or 0.0)
                ):
                    st = vp.get_state()
                    vlc_mod = getattr(_state.core, "vlc", None)
                    if vlc_mod is not None and st in (vlc_mod.State.Ended, vlc_mod.State.Error):
                        if getattr(self, "_live_archive_active", False) and st == vlc_mod.State.Ended:
                            now = time.time()
                            if (now - last_recover_ts) >= 5.0:
                                last_recover_ts = now
                                self._safe_ui(self._jump_to_live_edge)
                        else:
                            now = time.time()
                            if (now - last_recover_ts) >= 10.0:
                                last_recover_ts = now
                                ch_rec = self.current_channel
                                inf_rec = dict(self.current_stream_info or {})
                                self._safe_ui(lambda c=ch_rec, inf=inf_rec: self._recover_live_soft(c, inf))
                elif (
                    not playing
                    and not getattr(self, "is_paused", False)
                    and getattr(self, "is_playing_vod", False)
                    and not getattr(self, "seeking_drag", False)
                ):
                    # Se VLC termina sul vecchio bordo di un VOD appartenente a una live ancora in corso, continua senza chiudersi!
                    st_v = vp.get_state()
                    vlc_mod_v = getattr(_state.core, "vlc", None)
                    srv_vv = getattr(getattr(self, "engine", None), "ad_stripper", None)
                    vst_vv = srv_vv.get_vod_proxy_stats("main") if (srv_vv and hasattr(srv_vv, "get_vod_proxy_stats")) else None
                    if vlc_mod_v is not None and st_v == vlc_mod_v.State.Ended and vst_vv and vst_vv.get("is_ongoing_event"):
                        now_vv = time.time()
                        if (now_vv - last_recover_ts) >= 6.0:
                            last_recover_ts = now_vv
                            from .player_dvr import _reopen_current_vod_at, _vod_norm_curr_ms
                            resume_vv_ms = max(0, int(_vod_norm_curr_ms(self)))
                            self._safe_ui(lambda ms=resume_vv_ms: _reopen_current_vod_at(self, ms))
            except Exception:
                pass

def _redesigned_play_url(self, stream_url, start_time_ms=0, backup_url=None, *args, **kwargs):
    self._play_url_seq = int(getattr(self, "_play_url_seq", 0) or 0) + 1
    # Assicura che ogni nuova riproduzione silenzi subito il motore inattivo (zero sovrapposizione audio VLC+MPV)
    try:
        eng_now = str(self.engine_var.get() or "") if getattr(self, "engine_var", None) else str((getattr(self, "config_data", None) or {}).get("player_engine", "VLC (LibVLC)"))
        _silence_inactive_engine(self, eng_now)
        # Assicura HWND realizzato prima che LibVLC chiami set_hwnd(winfo_id()) al primo avvio
        vc = getattr(self, "video_canvas", None)
        if vc is not None and vc.winfo_exists():
            vc.update_idletasks()
            if int(vc.winfo_width() or 0) <= 1 or int(vc.winfo_height() or 0) <= 1:
                try:
                    self._layout_video_canvas(force=True)
                    vc.update_idletasks()
                except Exception:
                    pass
    except Exception:
        pass
    if getattr(self, "is_playing_vod", False):
        self._last_vod_play_url = str(stream_url or "")
        self._vod_play_started_mono = time.monotonic()
        self._vod_last_real_player_ms = -1
        self._vod_last_real_player_mono = 0.0
        self._vod_resume_attempts = 0
        self._vod_resume_last_try_mono = 0.0
        try:
            eng_v = getattr(self, "engine", None)
            ad_v = getattr(eng_v, "ad_stripper", None) if eng_v is not None else None
            if ad_v is not None and eng_v is not None:
                v_inf = dict(getattr(self, "_current_vod_info", None) or getattr(self, "current_vod_info", None) or {})
                if not v_inf.get("id") and getattr(self, "current_vod_id", ""):
                    v_inf["id"] = str(self.current_vod_id)
                pref_qv = ""
                try:
                    pref_qv = str(self.quality_var.get() or "")
                except Exception:
                    pref_qv = ""
                def _vod_refresh_token(e=eng_v, vi=v_inf, pq=pref_qv):
                    if not vi.get("id"):
                        return None
                    q_map, _b = e.get_vod_qualities(vi)
                    if not isinstance(q_map, dict) or not q_map:
                        return None
                    from .ad_stripper_dvr import _pick_best_quality_url
                    return _pick_best_quality_url(q_map, pq) or next(iter(q_map.values()), None)
                ad_v._pending_vod_context = {"refresh_cb": _vod_refresh_token}
        except Exception:
            pass
        res_s = int(getattr(self, "_vod_resume_target_sec", 0) or 0)
        if int(start_time_ms or 0) <= 0 and res_s >= 1:
            start_time_ms = res_s * 1000
            self._bg_curr_ms = start_time_ms
            self._vod_pos_offset_ms = 0
            self._vod_seek_lock_until = time.monotonic() + 5.5
            try:
                from .player_dvr import _vod_set_anchor
                _vod_set_anchor(self, start_time_ms)
            except Exception:
                pass
    if (
        not getattr(self, "is_playing_vod", False)
        and not getattr(self, "_live_archive_active", False)
        and not getattr(self, "_live_dvr_active", False)
    ):
        self._live_primary_stream_url = stream_url
        self._live_primary_backup_url = backup_url
        self._open_target_is_cf = _url_is_cf_live(stream_url)
        self._live_edge_baseline_ms = None
        self._live_first_pos_mono = None
        self._live_head_seed_ms = None
        self._live_head_seed_mono = None
        self._live_tail_gap_ms = None
        self._live_dvr_wall_mono = None
        self._live_dvr_wall_seed_ms = 0
        self._live_pause_started_mono = None
        self._live_stall_prev_curr_ms = -1
        self._live_stall_frozen_since = None
        self._mpv_live_prog_t = -1
        self._mpv_live_prog_mono = time.monotonic()
        self._mpv_live_start_mono = time.monotonic()
        self._mpv_preroll_wait_mono = 0.0
        self._turbo_speed_boosted = False
        try:
            cur_q = str(self.quality_var.get() or "")
            sel_h = _parse_quality_height(cur_q)
            raw_bk = getattr(self, "current_backup_qualities", None)
            if isinstance(raw_bk, dict) and raw_bk and sel_h >= 720:
                min_h = 900 if sel_h >= 900 else sel_h
                filtered = {k: v for k, v in raw_bk.items() if _parse_quality_height(k) >= min_h}
                if not filtered:
                    top_bk = max((_parse_quality_height(k) for k in raw_bk), default=0)
                    filtered = {k: v for k, v in raw_bk.items() if _parse_quality_height(k) >= top_bk and top_bk >= 720}
                if filtered:
                    self.current_backup_qualities = filtered
                    if backup_url and backup_url not in filtered.values():
                        backup_url = next(iter(filtered.values()), None)
        except Exception:
            pass
    res = _state.orig._orig_play_url(self, stream_url, start_time_ms=start_time_ms, backup_url=backup_url, *args, **kwargs)
    if getattr(self, "_center_scene", "") == "home":
        try:
            from .home_view import schedule_home_refresh, sync_home_hero_pip
            self.after(60, lambda: (sync_home_hero_pip(self), schedule_home_refresh(self, delay_ms=40)))
        except Exception:
            pass
    return res

_BLANK_HCURSOR = None
_ORIG_CHILD_CURSORS = {}


def _get_win32_blank_hcursor():
    """Create once and cache a 1x1 transparent Win32 HCURSOR for embedded player windows."""
    global _BLANK_HCURSOR
    if _BLANK_HCURSOR is not None:
        return _BLANK_HCURSOR
    import ctypes
    import ctypes.wintypes
    import sys

    if not sys.platform.startswith("win"):
        return None
    try:
        and_mask = (ctypes.c_ubyte * 1)(0xFF)
        xor_mask = (ctypes.c_ubyte * 1)(0x00)
        u32 = ctypes.windll.user32
        u32.CreateCursor.argtypes = [ctypes.wintypes.HINSTANCE, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        u32.CreateCursor.restype = ctypes.wintypes.HCURSOR
        hcur = u32.CreateCursor(None, 0, 0, 1, 1, and_mask, xor_mask)
        if hcur:
            _BLANK_HCURSOR = hcur
            return hcur
    except Exception:
        pass
    return None


def _apply_win32_child_cursor(canvas_widget, hide):
    """Hide or restore the class cursor on same-PID child HWNDs inside `video_canvas` (LibVLC)."""
    import ctypes
    import ctypes.wintypes
    import os
    import sys

    if not sys.platform.startswith("win"):
        return
    try:
        root_hwnd = int(canvas_widget.winfo_id())
        if not root_hwnd:
            return
        user32 = ctypes.windll.user32
        user32.GetWindowThreadProcessId.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = ctypes.wintypes.DWORD
        user32.PostMessageW.argtypes = [ctypes.wintypes.HWND, ctypes.c_uint, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM]
        user32.PostMessageW.restype = ctypes.wintypes.BOOL
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        get_cls_ptr = user32.GetClassLongPtrW if is_64 else user32.GetClassLongW
        set_cls_ptr = user32.SetClassLongPtrW if is_64 else user32.SetClassLongW
        set_cls_ptr.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        set_cls_ptr.restype = ctypes.c_void_p
        get_cls_ptr.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        get_cls_ptr.restype = ctypes.c_void_p

        GCLP_HCURSOR = -12
        WM_SETCURSOR = 0x0020
        HTCLIENT = 1
        WM_MOUSEMOVE_LOW = 0x0200
        lparam = (WM_MOUSEMOVE_LOW << 16) | HTCLIENT

        cur_pid = os.getpid()
        targets = [root_hwnd]
        EnumChildProc = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

        def _cb(hwnd, _lp):
            targets.append(int(hwnd))
            return True

        cb_fn = EnumChildProc(_cb)
        user32.EnumChildWindows(root_hwnd, cb_fn, 0)

        blank_hcur = _get_win32_blank_hcursor() if hide else None
        if hide and not blank_hcur:
            return

        for hwnd in targets:
            pid = ctypes.wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) != cur_pid:
                continue
            if hide:
                if hwnd not in _ORIG_CHILD_CURSORS:
                    orig_cur = get_cls_ptr(hwnd, GCLP_HCURSOR)
                    _ORIG_CHILD_CURSORS[hwnd] = orig_cur
                set_cls_ptr(hwnd, GCLP_HCURSOR, blank_hcur)
            else:
                if hwnd in _ORIG_CHILD_CURSORS:
                    set_cls_ptr(hwnd, GCLP_HCURSOR, _ORIG_CHILD_CURSORS.pop(hwnd))
            user32.PostMessageW(hwnd, WM_SETCURSOR, hwnd, lparam)
    except Exception:
        pass


def _is_point_in_widget(widget, mx, my):
    """Return True if screen coordinate (mx, my) lies inside `widget`."""
    try:
        if widget is None or not widget.winfo_exists() or not widget.winfo_viewable():
            return False
        wx = widget.winfo_rootx()
        wy = widget.winfo_rooty()
        ww = widget.winfo_width()
        wh = widget.winfo_height()
        return ww > 2 and wh > 2 and wx <= mx <= (wx + ww) and wy <= my <= (wy + wh)
    except Exception:
        return False


def _is_app_window_foreground(app):
    """Return True if the Twixy root window currently has OS foreground focus."""
    import ctypes
    import ctypes.wintypes
    import sys

    if not sys.platform.startswith("win"):
        return True
    try:
        user32 = ctypes.windll.user32
        fg = user32.GetForegroundWindow()
        if not fg:
            return False
        app_root = user32.GetAncestor(int(app.winfo_id()), 2)  # GA_ROOT = 2
        if int(fg) == int(app_root):
            return True
        fs_w = getattr(app, "_fs_host_win", None)
        if fs_w is not None and fs_w.winfo_exists():
            fs_root = user32.GetAncestor(int(fs_w.winfo_id()), 2)
            if int(fg) == int(fs_root):
                return True
        return False
    except Exception:
        return True


def _set_video_cursor_hidden(app, hide):
    """Toggle `cursor='none'` on `video_canvas` and LibVLC child HWNDs, tracking state."""
    currently_hidden = bool(getattr(app, "_video_cursor_hidden", False))
    if bool(hide) == currently_hidden:
        return
    vc = getattr(app, "video_canvas", None)
    if vc is None or not vc.winfo_exists():
        app._video_cursor_hidden = False
        return
    try:
        vc.configure(cursor="none" if hide else "")
    except Exception:
        pass
    _apply_win32_child_cursor(vc, bool(hide))
    app._video_cursor_hidden = bool(hide)


def _poll_escape_exit_fullscreen(app):
    """Exit fullscreen on ESC press (edge-detected via GetAsyncKeyState so it also works when MPV/VLC has focus)."""
    import ctypes
    import ctypes.wintypes
    import sys

    if not sys.platform.startswith("win"):
        return
    try:
        down = bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
    except Exception:
        return
    was_down = bool(getattr(app, "_esc_was_down", False))
    app._esc_was_down = down
    if down and not was_down and getattr(app, "is_fullscreen", False) and _is_app_window_foreground(app):
        try:
            app.toggle_fullscreen()
        except Exception:
            pass


def _redesigned_poll_mouse_and_pip_interaction(self):
    """Wrap core mouse poll: nasconde HUD fullscreen quando un'altra app è in primo piano,
    nasconde gli overlay VOD sopra 'Mostra tutti i VOD' e gestisce auto-hide del cursore."""
    in_fg = _is_app_or_hud_foreground(self)
    if in_fg:
        if getattr(self, "_fs_last_demoted_fg", 0):
            self._fs_last_demoted_fg = 0
    elif getattr(self, "is_fullscreen", False):
        try:
            if getattr(self, "fs_hud_visible", False) and hasattr(self, "_hide_fullscreen_hud"):
                self._hide_fullscreen_hud()
            elif getattr(self, "fs_hud", None) is not None and self.fs_hud.winfo_exists() and self.fs_hud.winfo_viewable():
                self._hide_fullscreen_hud()
            fs_h = getattr(self, "fs_hud", None)
            if fs_h is not None and fs_h.winfo_exists():
                fs_h.attributes("-topmost", False)
        except Exception:
            pass
        try:
            if getattr(self, "vod_hover_hud_visible", False) and hasattr(self, "_hide_vod_hover_hud"):
                self._hide_vod_hover_hud()
        except Exception:
            pass
        if getattr(self, "_fs_overlay_active", False) and sys.platform.startswith("win"):
            try:
                import ctypes
                u32 = ctypes.windll.user32
                fg_raw = int(u32.GetForegroundWindow() or 0)
                fg_root = int(u32.GetAncestor(fg_raw, 2) or fg_raw) if fg_raw else 0
                if fg_root:
                    from .player_dvr import _demote_fs_overlay_behind
                    _demote_fs_overlay_behind(self, fg_root)
            except Exception:
                pass

    self._fs_manage_vod_hud = bool(getattr(self, "_fs_overlay_active", False))
    try:
        _state.orig._orig_poll_mouse_and_pip_interaction(self)
    finally:
        self._fs_manage_vod_hud = False
    if not getattr(self, "app_running", False):
        return

    # Ri-verifica post-core: se Twixy è in background in fullscreen, assicurati che fs_hud sia nascosto (mai sopra altre app)
    if getattr(self, "is_fullscreen", False) and not _is_app_or_hud_foreground(self):
        try:
            if getattr(self, "fs_hud_visible", False) or (
                getattr(self, "fs_hud", None) is not None and self.fs_hud.winfo_exists() and self.fs_hud.winfo_viewable()
            ):
                self._hide_fullscreen_hud()
        except Exception:
            pass
        try:
            if getattr(self, "vod_hover_hud_visible", False) and hasattr(self, "_hide_vod_hover_hud"):
                self._hide_vod_hover_hud()
        except Exception:
            pass
        _set_video_cursor_hidden(self, False)
        return

    # Se l'overlay 'Mostra tutti i VOD' è aperto, nascondi sempre gli overlay centrali indietro/pausa/avanti e mantieni cursore visibile
    if _is_saved_vods_overlay_open(self):
        try:
            if getattr(self, "vod_hover_hud_visible", False) and hasattr(self, "_hide_vod_hover_hud"):
                self._hide_vod_hover_hud()
        except Exception:
            pass
        _set_video_cursor_hidden(self, False)
        return

    try:
        _poll_escape_exit_fullscreen(self)
    except Exception:
        pass
    try:
        import time as _t

        vc = getattr(self, "video_canvas", None)
        if (
            vc is None
            or not vc.winfo_exists()
            or getattr(self, "_center_scene", "") != "video"
            or not getattr(self, "current_channel", "")
            or getattr(self, "is_pip", False)
            or getattr(self, "is_multiview", False)
            or getattr(self, "seeking_drag", False)
        ):
            _set_video_cursor_hidden(self, False)
            return

        mx, my = self.winfo_pointerxy()
        if getattr(self, "_fs_overlay_active", False) and getattr(self, "_fs_host_win", None) is not None:
            over_canvas = _is_point_in_widget(self._fs_host_win, mx, my)
            if over_canvas and getattr(self, "_fs_chat_open", False) and getattr(self, "_fs_host_rect", None):
                rx, _, rw, _ = self._fs_host_rect
                chat_px = int(getattr(self, "_fs_chat_px_w", 0) or 0)
                if mx >= (int(rx) + int(rw) - chat_px):
                    over_canvas = False
        else:
            over_canvas = _is_point_in_widget(vc, mx, my)
        last_ts = float(getattr(self, "_last_mouse_move_ts", 0.0) or 0.0)
        idle_sec = (_t.time() - last_ts) if last_ts > 0.0 else 0.0

        over_fs_hud = bool(getattr(self, "fs_hud_visible", False)) and _is_point_in_widget(
            getattr(self, "fs_hud", None), mx, my
        )
        over_vod_pill = False
        vod_vis = bool(getattr(self, "vod_hover_hud_visible", False))
        for pair in getattr(self, "_vod_hud_pairs", None) or ():
            w_ov = pair[0] if isinstance(pair, (tuple, list)) and pair else None
            w_ic = pair[3] if isinstance(pair, (tuple, list)) and len(pair) >= 4 else None
            inside = _is_point_in_widget(w_ov, mx, my) or _is_point_in_widget(w_ic, mx, my)
            if inside:
                over_vod_pill = True
            # Sync diretto dello stato hover ogni 25ms: impedisce ai tasti di restare bloccati grandi se il cursore esce veloce!
            if vod_vis and w_ov is not None:
                fn_h = getattr(w_ov, "_hud_set_hover", None)
                if callable(fn_h) and bool(getattr(w_ov, "_hud_hovered_state", False)) != inside:
                    fn_h(inside)

        # In Fullscreen Win32 overlay, il core controlla solo il vecchio rettangolo windowed di video_canvas (in alto a sinistra):
        # gestiamo qui il rettangolo completo di _fs_host_win (senza flicker withdraw/deiconify!) cosi' Indietro/Pausa/Avanti
        # compaiono perfettamente centrati su tutto lo schermo e si nascondono dopo 2.2s di inattivita'.
        if getattr(self, "_fs_overlay_active", False):
            if self._is_vod_overlay_allowed(mx, my) and ((over_canvas and idle_sec < 2.2) or over_vod_pill):
                self._show_vod_hover_hud()
            elif getattr(self, "vod_hover_hud_visible", False) and hasattr(self, "_hide_vod_hover_hud"):
                self._hide_vod_hover_hud()

        should_hide = (
            over_canvas
            and idle_sec >= 2.0
            and not over_fs_hud
            and not over_vod_pill
            and _is_app_window_foreground(self)
        )
        _set_video_cursor_hidden(self, should_hide)
    except Exception:
        pass


def _redesigned_get_mpv_delay_args(self, is_vod=False):
    args = list(_redesigned_get_mpv_delay_args_inner(self, is_vod=is_vod) or [])
    if not any(str(a).startswith("--cursor-autohide=") for a in args):
        args.extend(["--cursor-autohide=2000", "--cursor-autohide-fs-only=no"])
    return args


def _notify_diag_player_profile(app, profile_dict):
    try:
        from .live_diagnostics import live_diag_record_player_profile
        live_diag_record_player_profile(app, profile_dict)
    except Exception:
        pass


def _redesigned_get_mpv_delay_args_inner(self, is_vod=False):
    is_arch = bool(getattr(self, "_live_archive_active", False))
    is_dvr = bool(getattr(self, "_live_dvr_active", False))
    if not is_vod and not is_arch and not is_dvr:
        turbo_lvl = _get_turbo_zero_delay_level(self)
        srv_cf = getattr(getattr(self, "engine", None), "ad_stripper", None)
        is_cf_live = bool(srv_cf is not None and hasattr(srv_cf, "is_slot_cloudfront_live") and srv_cf.is_slot_cloudfront_live("main"))
        cf_source = "slot" if is_cf_live else ""
        if not is_cf_live and bool(getattr(self, "_open_target_is_cf", False)):
            # Lo slot puo' non essere ancora (o non piu') allineato: l'URL che si sta APRENDO e' CloudFront, quindi il profilo
            # DEVE essere CloudFront (un reopen con profilo 2s su segmenti da 10s causava cache 6s e stalli periodici).
            is_cf_live = True
            cf_source = "url_hint"
        if is_cf_live:
            # Stream CloudFront Live-Edge 1080p60 (segmenti da 10s, ~2.5s dalla diretta, 0% ads sempre):
            # buffer generoso (14s readahead / 128M) così non va mai in cache-pause tra due segmenti da 10s!
            lsi = _CF_LIVE_START_INDEX
            cu_hi, cu_lo = _cf_catchup_thresholds(turbo_lvl)
            _notify_diag_player_profile(self, {
                "engine": "MPV",
                "profile": f"cloudfront_10s_T{turbo_lvl}",
                "is_cf_live": True,
                "profile_source": cf_source,
                "turbo_level": turbo_lvl,
                "readahead_sec": 14.0,
                "cache_secs": 26.0,
                "live_start_index": lsi,
                "max_bytes": "128M",
                "catchup_hi": cu_hi if turbo_lvl >= 1 else None,
                "catchup_lo": cu_lo if turbo_lvl >= 1 else None,
            })
            return [
                "--hwdec=d3d11va,auto-safe",
                "--vd-lavc-framedrop=none",
                "--framedrop=no",
                "--demuxer-readahead-secs=14.00",
                "--demuxer-max-bytes=128M",
                "--cache=yes",
                "--cache-secs=26",
                "--cache-pause=yes",
                "--cache-pause-initial=no",
                "--cache-pause-wait=0.80",
                "--hls-bitrate=max",
                "--video-sync=audio",
                "--autosync=30",
                f"--demuxer-lavf-o=live_start_index={lsi},http_persistent=1,tcp_nodelay=1,max_reload=2000,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=9000000",
                "--stream-lavf-o=tcp_nodelay=1,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=9000000",
            ]
        if turbo_lvl >= 2:
            # Turbo Livello 2 (~1.2s): zero-copy D3D11VA, MAI --profile=low-latency, vd-lavc-framedrop=none + fast reconnect anti-packet-loss
            _notify_diag_player_profile(self, {
                "engine": "MPV",
                "profile": "live_2s_T2",
                "is_cf_live": False,
                "turbo_level": 2,
                "readahead_sec": 4.0,
                "cache_secs": 8.0,
                "live_start_index": -3,
                "max_bytes": "48M",
            })
            return [
                "--hwdec=d3d11va,auto-safe",
                "--vd-lavc-framedrop=none",
                "--framedrop=no",
                "--demuxer-readahead-secs=4.00",
                "--demuxer-max-bytes=48M",
                "--cache=yes",
                "--cache-secs=8.0",
                "--cache-pause=yes",
                "--cache-pause-initial=no",
                "--cache-pause-wait=0.80",
                "--hls-bitrate=max",
                "--audio-buffer=0.05",
                "--video-sync=audio",
                "--autosync=30",
                "--demuxer-lavf-o=live_start_index=-3,http_persistent=1,tcp_nodelay=1,max_reload=2000,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=6000000",
                "--stream-lavf-o=tcp_nodelay=1,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=6000000",
            ]
        if turbo_lvl == 1:
            # Turbo Livello 1 (~2.0s bilanciato): zero-copy D3D11VA, 0 frame corrotti, cuscinetto anti-packet-loss fluido
            _notify_diag_player_profile(self, {
                "engine": "MPV",
                "profile": "live_2s_T1",
                "is_cf_live": False,
                "turbo_level": 1,
                "readahead_sec": 5.0,
                "cache_secs": 10.0,
                "live_start_index": -3,
                "max_bytes": "56M",
            })
            return [
                "--hwdec=d3d11va,auto-safe",
                "--vd-lavc-framedrop=none",
                "--framedrop=no",
                "--demuxer-readahead-secs=5.00",
                "--demuxer-max-bytes=56M",
                "--cache=yes",
                "--cache-secs=10.0",
                "--cache-pause=yes",
                "--cache-pause-initial=no",
                "--cache-pause-wait=1.00",
                "--hls-bitrate=max",
                "--audio-buffer=0.06",
                "--video-sync=audio",
                "--autosync=30",
                "--demuxer-lavf-o=live_start_index=-3,http_persistent=1,tcp_nodelay=1,max_reload=2000,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=6000000",
                "--stream-lavf-o=tcp_nodelay=1,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=6000000",
            ]
        # Turbo Off (massima stabilita' anti-packet-loss e qualita' 1080p60): zero-copy D3D11VA, 10s readahead + RAM prefetcher locale
        _notify_diag_player_profile(self, {
            "engine": "MPV",
            "profile": "live_2s_T0",
            "is_cf_live": False,
            "turbo_level": 0,
            "readahead_sec": 10.0,
            "cache_secs": 24.0,
            "live_start_index": -4,
            "max_bytes": "128M",
        })
        return [
            "--hwdec=d3d11va,auto-safe",
            "--vd-lavc-framedrop=none",
            "--framedrop=no",
            "--demuxer-readahead-secs=10.00",
            "--demuxer-max-bytes=128M",
            "--cache=yes",
            "--cache-secs=24",
            "--cache-pause=yes",
            "--cache-pause-wait=1.2",
            "--hls-bitrate=max",
            "--video-sync=audio",
            "--autosync=30",
            "--demuxer-lavf-o=live_start_index=-4,http_persistent=1,tcp_nodelay=1,max_reload=2000,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=6000000",
            "--stream-lavf-o=tcp_nodelay=1,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=6000000",
        ]
    if is_vod or is_arch:
        # CRITICO per VOD di live in corso (#EXT-X-PLAYLIST-TYPE:EVENT senza #EXT-X-ENDLIST):
        # live_start_index=0 + max_reload=2000 impedisce a FFmpeg di trattarlo come live saltando alla fine all'apertura o dopo 30 min di pausa!
        vod_args = [
            "--hwdec=d3d11va,auto-safe",
            "--vd-lavc-framedrop=none",
            "--framedrop=no",
            "--demuxer-readahead-secs=24.00",
            "--demuxer-max-bytes=192M",
            "--demuxer-max-back-bytes=96M",
            "--cache=yes",
            "--cache-secs=40",
            "--cache-pause=yes",
            "--cache-pause-wait=1.0",
            "--hls-bitrate=max",
            "--video-sync=audio",
            "--autosync=30",
            "--demuxer-lavf-o=live_start_index=0,max_reload=2000,http_persistent=1,tcp_nodelay=1,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=8000000",
            "--stream-lavf-o=tcp_nodelay=1,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error=4xx,5xx,reconnect_delay_max=2,rw_timeout=8000000",
        ]
        if is_vod and not is_arch and int(getattr(self, "_vod_resume_target_sec", 0) or 0) <= 0:
            vod_args.append("--start=0")
        return vod_args
    dvr_args = [
        "--demuxer-readahead-secs=20.00",
        "--demuxer-max-bytes=256M",
        "--demuxer-max-back-bytes=256M",
        "--cache=yes",
        "--cache-secs=25",
        "--cache-pause=yes",
        "--cache-pause-wait=0.5",
        "--hls-bitrate=max",
        "--video-sync=audio",
        "--autosync=30",
    ]
    return dvr_args

def _resolve_valid_vlc_dir(vlc_dir):
    """Restituisce una cartella VLC valida che contiene SIA libvlc.dll SIA plugins/."""
    exe_dir = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    meipass = getattr(sys, "_MEIPASS", "") or ""
    cands = [
        vlc_dir or "",
        os.path.join(exe_dir, "vendor", "vlc"),
        os.path.join(meipass, "vendor", "vlc") if meipass else "",
        exe_dir,
        r"C:\Program Files\VideoLAN\VLC",
        r"C:\Program Files (x86)\VideoLAN\VLC",
    ]
    for c in cands:
        if c and os.path.isdir(c) and os.path.isfile(os.path.join(c, "libvlc.dll")) and os.path.isdir(os.path.join(c, "plugins")):
            return c
    return vlc_dir


def _redesigned_bind_vlc_runtime(vlc_dir):
    """Wrappa bind_vlc_runtime disattivando D3D11VA (avcodec-hw=none) che su LibVLC 3.0.x/RTX blocca i cambi risoluzione HLS di Twitch."""
    vlc_dir = _resolve_valid_vlc_dir(vlc_dir)
    if vlc_dir and os.path.isdir(os.path.join(vlc_dir, "plugins")):
        os.environ["VLC_PLUGIN_PATH"] = os.path.join(vlc_dir, "plugins")
        os.environ["PYTHON_VLC_MODULE_PATH"] = vlc_dir
        os.environ["PYTHON_VLC_LIB_PATH"] = os.path.join(vlc_dir, "libvlc.dll")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(vlc_dir)
            except Exception:
                pass
    orig_fn = getattr(_state.orig, "_orig_bind_vlc_runtime", None)
    inst = orig_fn(vlc_dir) if callable(orig_fn) else None
    if inst is None:
        return None
    vlc_mod = getattr(_state.core, "vlc", None)
    if vlc_mod is None:
        return inst
    vlc_args = [
        "--no-video-title-show",
        "--network-caching=3600",
        "--live-caching=3600",
        "--avcodec-hw=none",
        "--http-reconnect",
        "--no-mouse-events",
        "--no-keyboard-events",
        "--quiet",
    ]
    if sys.platform.startswith("win"):
        try:
            new_inst = vlc_mod.Instance(*(["--aout=directsound"] + vlc_args))
            if new_inst is not None:
                try:
                    inst.release()
                except Exception:
                    pass
                return new_inst
        except Exception:
            pass
    try:
        new_inst = vlc_mod.Instance(*vlc_args)
        if new_inst is not None:
            try:
                inst.release()
            except Exception:
                pass
            return new_inst
    except Exception:
        pass
    return inst


def _redesigned_apply_vlc_media_delay_opts(self, media, is_vod=False):
    if media is None:
        return
    try:
        # NOTA: NON aggiungere MAI :http-continuous! Su LibVLC 3.0.x Windows blocca gli stream HLS (.m3u8) in State.Opening (schermo nero).
        media.add_option(":avcodec-hw=none")
        media.add_option(":http-reconnect")
    except Exception:
        pass
    is_arch = bool(getattr(self, "_live_archive_active", False))
    is_dvr = bool(getattr(self, "_live_dvr_active", False))
    if not is_vod and not is_arch and not is_dvr:
        turbo_lvl = _get_turbo_zero_delay_level(self)
        srv_cf_v = getattr(getattr(self, "engine", None), "ad_stripper", None)
        is_cf_live_v = bool(srv_cf_v is not None and hasattr(srv_cf_v, "is_slot_cloudfront_live") and srv_cf_v.is_slot_cloudfront_live("main"))
        if not is_cf_live_v and bool(getattr(self, "_open_target_is_cf", False)):
            is_cf_live_v = True
        if turbo_lvl >= 1 and not is_cf_live_v:
            # Solo con Turbo 0 Delay attivo su VLC (segmenti 2s): cache sopra mezzo segmento HLS (~850-1200ms) per evitare underrun ogni 2s
            c_ms = 850 if turbo_lvl >= 2 else 1200
            j_ms = 350 if turbo_lvl >= 2 else 500
            _notify_diag_player_profile(self, {
                "engine": "VLC",
                "profile": f"live_2s_T{turbo_lvl}",
                "is_cf_live": False,
                "turbo_level": turbo_lvl,
                "network_caching_ms": c_ms,
                "live_caching_ms": c_ms,
                "clock_jitter_ms": j_ms,
            })
            for opt in (f":network-caching={c_ms}", f":live-caching={c_ms}", f":clock-jitter={j_ms}"):
                try:
                    media.add_option(opt)
                except Exception:
                    pass
            return
        if is_cf_live_v:
            # Su CloudFront Live-Edge 1080p60 (segmenti da 10s), mantieni almeno ~3.2s di network/live caching anche in Turbo
            c_cf_ms = 2800 if turbo_lvl >= 2 else (3200 if turbo_lvl == 1 else 4000)
            _notify_diag_player_profile(self, {
                "engine": "VLC",
                "profile": f"cloudfront_10s_T{turbo_lvl}",
                "is_cf_live": True,
                "turbo_level": turbo_lvl,
                "network_caching_ms": c_cf_ms,
                "live_caching_ms": c_cf_ms,
                "clock_jitter_ms": 1000,
            })
            for opt in (f":network-caching={c_cf_ms}", f":live-caching={c_cf_ms}", ":clock-jitter=1000"):
                try:
                    media.add_option(opt)
                except Exception:
                    pass
            return
        # Live VLC fluida, nitida e anti-packet-loss (~3.6s caching + prefetcher locale RAM -> zero blocchi)
        d_ms = 3600
        try:
            d_ms = max(3200, min(4800, int(self._get_live_delay_ms() or 3600)))
        except Exception:
            d_ms = 3600
        _notify_diag_player_profile(self, {
            "engine": "VLC",
            "profile": "live_2s_T0",
            "is_cf_live": False,
            "turbo_level": 0,
            "network_caching_ms": d_ms,
            "live_caching_ms": d_ms,
            "clock_jitter_ms": 1000,
        })
        for opt in (f":network-caching={d_ms}", f":live-caching={d_ms}", ":clock-jitter=1000"):
            try:
                media.add_option(opt)
            except Exception:
                pass
        return
    opts = (
        [":network-caching=3500", ":file-caching=2000", ":clock-jitter=1500", ":http-reconnect"]
        if (is_vod or is_arch) else
        [
            ":network-caching=2200",
            ":live-caching=2200",
            ":clock-jitter=1000",
            ":http-reconnect",
        ]
    )
    if is_vod and not is_arch:
        res_s_vlc = int(getattr(self, "_vod_resume_target_sec", 0) or 0)
        opts = list(opts) + [f":start-time={res_s_vlc}" if res_s_vlc >= 1 else ":start-time=0"]
    for opt in opts:
        try:
            media.add_option(opt)
        except Exception:
            pass
