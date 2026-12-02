"""Gaming Mode a bassissimo consumo RAM:
- Trasforma l'intera finestra Twixy nella sola Live/VOD con 3 controlli in basso a destra
  (Disattiva Gaming Mode, PiP, Schermo Intero).
- Mantiene 100% invariati motore video (MPV/VLC), proxy, qualità e stream corrente senza interruzioni.
- Disattiva chat (IRC + VOD replay), drop mining (TDM + PubSub + Spade), Hype Train, menu e tutti i
  controlli/check periodici in background, liberando cache grafiche/emote e comprimendo il working set RAM.
"""

import gc
import sys
import customtkinter as ctk

from .theme import THEME, _build_gamepad_icon

GAMING_MODE_TIP_OFF = (
    "Gaming Mode — Riduce al minimo l'uso di RAM: disattiva chat, drop mining, menu e controlli in background "
    "finché non la disattivi. Qualità, proxy e impostazioni video restano invariate."
)
GAMING_MODE_TIP_ON = (
    "Disattiva Gaming Mode — Ripristina chat, drop mining, menu e l'interfaccia completa."
)


def _strip_btn_text(btn):
    orig_cfg = btn.configure

    def _cfg(require_redraw=False, **kw):
        kw.pop("text", None)
        return orig_cfg(require_redraw=require_redraw, **kw)

    btn.configure = _cfg
    return btn


def _ensure_gaming_mode_bar(app):
    """Crea (una sola volta) la barra minimale in basso con soli 3 tasti a destra: Gaming Mode, PiP, Fullscreen."""
    bar = getattr(app, "_gaming_bar", None)
    if bar is not None:
        try:
            if bar.winfo_exists():
                return bar
        except Exception:
            pass

    cs = getattr(app, "center_stage", None)
    if cs is None or not cs.winfo_exists():
        return None

    bar = ctk.CTkFrame(cs, fg_color="#0A0C10", height=40, corner_radius=0, border_width=0)
    bar.pack_propagate(False)
    app._gaming_bar = bar

    if not getattr(app, "_icon_gamepad_white", None):
        app._icon_gamepad_white = _build_gamepad_icon(size=(20, 15), force_white=True)

    # 3 soli controlli in basso a destra: [Gaming Mode ✕] [PiP] [Fullscreen]
    fs_btn = ctk.CTkButton(
        bar,
        text="",
        image=getattr(app, "_icon_fullscreen", None),
        width=36,
        height=30,
        corner_radius=8,
        fg_color=THEME["bg_btn_sec"],
        hover_color=THEME["bg_btn_sec_alt"],
        text_color="#FFFFFF",
        border_width=0,
        command=app.toggle_fullscreen,
    )
    app._bind_tooltip(fs_btn, "Schermo Intero")
    _strip_btn_text(fs_btn)
    fs_btn.pack(side="right", padx=(3, 10), pady=5)
    app._gaming_fs_btn = fs_btn

    pip_btn = ctk.CTkButton(
        bar,
        text="",
        image=getattr(app, "_icon_pip", None),
        width=36,
        height=30,
        corner_radius=8,
        fg_color=THEME["bg_btn_sec"],
        hover_color=THEME["bg_btn_sec_alt"],
        text_color="#FFFFFF",
        border_width=0,
        command=app.toggle_pip_mode,
    )
    app._bind_tooltip(pip_btn, "Picture-in-Picture (PiP)")
    _strip_btn_text(pip_btn)
    pip_btn.pack(side="right", padx=(3, 2), pady=5)
    app._gaming_pip_btn = pip_btn

    exit_btn = ctk.CTkButton(
        bar,
        text="Gaming Mode  ✕",
        image=app._icon_gamepad_white,
        compound="left",
        width=136,
        height=30,
        corner_radius=8,
        fg_color=THEME["accent"],
        hover_color=THEME["accent_hover"],
        text_color="#FFFFFF",
        border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11),
        command=lambda: toggle_gaming_mode(app),
    )
    app._bind_tooltip(exit_btn, GAMING_MODE_TIP_ON)
    exit_btn.pack(side="right", padx=(6, 4), pady=5)
    app._gaming_exit_btn = exit_btn

    return bar


def _apply_gaming_mode_layout(app):
    """Rende l'intera finestra Twixy il solo video live/VOD + la barra minimale in basso a destra."""
    try:
        if getattr(app, "_center_scene", "video") != "video" and hasattr(app, "_set_center_stage_scene"):
            app._set_center_stage_scene("video")
    except Exception:
        pass

    for attr in ("header", "left_sidebar", "right_sidebar", "info_bar", "deck"):
        w = getattr(app, attr, None)
        if w is not None:
            try:
                if w.winfo_exists() and w.winfo_manager():
                    w.pack_forget()
            except Exception:
                pass

    cs = getattr(app, "center_stage", None)
    if cs is not None:
        try:
            if cs.winfo_exists():
                cs.pack_configure(padx=0, pady=0)
        except Exception:
            pass

    vs = getattr(app, "video_stage", None)
    bar = _ensure_gaming_mode_bar(app)

    if vs is not None:
        try:
            if vs.winfo_exists():
                vs.configure(corner_radius=0, border_width=0, fg_color="#000000")
                if vs.winfo_manager():
                    vs.pack_forget()
        except Exception:
            pass

    if bar is not None:
        try:
            if bar.winfo_exists():
                if bar.winfo_manager():
                    bar.pack_forget()
                bar.pack(side="bottom", fill="x", padx=0, pady=0)
        except Exception:
            pass

    if vs is not None:
        try:
            if vs.winfo_exists():
                vs.pack(side="top", fill="both", expand=True, padx=0, pady=0)
        except Exception:
            pass

    try:
        app._last_video_canvas_sig = None
        app._layout_video_canvas(force=True)
        app.after(40, lambda: app._layout_video_canvas(force=True))
    except Exception:
        pass


def _trim_ram_caches(app):
    """Libera cache di immagini/emote/wallpaper non necessarie in Gaming Mode e riduce il working set RAM."""
    # 1. Wallpaper glow PhotoImage (fino a ~20 MB di bitmap RGBA full-window)
    for box_key in ("header", "left_sidebar", "right_sidebar", "center_stage"):
        box = getattr(app, box_key, None)
        if box is None:
            continue
        lbl = getattr(box, "_bg_wp_lbl", None)
        if lbl is not None:
            try:
                if lbl.winfo_exists():
                    lbl.configure(image="")
                lbl._wp_photo = None
            except Exception:
                pass
    try:
        app._last_wp_sig = None
    except Exception:
        pass

    # 2. Cache emote animate & badge (uno dei maggiori consumatori di RAM)
    em = getattr(app, "emote_mgr", None)
    if em is not None:
        try:
            if hasattr(em, "clear_pending_callbacks"):
                em.clear_pending_callbacks()
        except Exception:
            pass
        try:
            lk = getattr(em, "_lock", None)
            if lk is not None:
                with lk:
                    pc = getattr(em, "photo_cache", None)
                    if isinstance(pc, dict):
                        pc.clear()
                    ak = getattr(em, "_animated_keys", None)
                    if hasattr(ak, "clear"):
                        ak.clear()
                    ld = getattr(em, "_loading", None)
                    if hasattr(ld, "clear"):
                        ld.clear()
            else:
                pc = getattr(em, "photo_cache", None)
                if isinstance(pc, dict):
                    pc.clear()
        except Exception:
            pass
        for q_attr in ("_decoded_queue", "_ui_notify_queue"):
            q_obj = getattr(em, q_attr, None)
            if q_obj is not None:
                try:
                    while not q_obj.empty():
                        q_obj.get_nowait()
                except Exception:
                    pass

    # 3. Cache PIL thumbnail / avatar / emoji / hype train
    try:
        t_lk = getattr(app, "_thumb_cache_lock", None)
        t_cache = getattr(app, "_thumb_pil_cache", None)
        if isinstance(t_cache, dict):
            if t_lk is not None:
                with t_lk:
                    t_cache.clear()
            else:
                t_cache.clear()
    except Exception:
        pass
    try:
        av_pil = getattr(app, "_redesign_avatar_pil_cache", None)
        if isinstance(av_pil, dict):
            av_pil.clear()
    except Exception:
        pass
    try:
        from . import theme as _thm
        _thm._RICH_TEXT_IMG_CACHE.clear()
        _thm._GLYPH_W_CACHE.clear()
    except Exception:
        pass
    try:
        from . import hype_train as _ht
        _ht._HYPE_IMG_CACHE.clear()
        _ht._HYPE_ICON_CACHE.clear()
    except Exception:
        pass

    # 4. Garbage collection + trim del working set del solo processo Twixy (non tocca mpv.exe)
    try:
        gc.collect()
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            h_proc = k32.GetCurrentProcess()
            try:
                ctypes.windll.psapi.EmptyWorkingSet(h_proc)
            except Exception:
                k32.SetProcessWorkingSetSize(h_proc, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
        except Exception:
            pass


def _suspend_non_video_subsystems(app):
    """Disattiva chat, drop mining, Hype Train, menu e controlli in background preservando il video."""
    # Salva subito l'eventuale posizione VOD prima di entrare in Gaming Mode
    try:
        from .saved_vods import save_current_media_progress, close_saved_vods_overlay
        save_current_media_progress(app, force=True)
        close_saved_vods_overlay(app)
    except Exception:
        pass

    # Chiude ogni menu/drawer/bubble/popover aperto
    for fn_call in (
        lambda: app.close_inapp_menu(restore_chat=False) if hasattr(app, "close_inapp_menu") else None,
        lambda: app._close_account_bubble() if hasattr(app, "_close_account_bubble") else None,
        lambda: app.close_emote_picker() if hasattr(app, "close_emote_picker") else None,
        lambda: app._close_sidebar_popover() if hasattr(app, "_close_sidebar_popover") else None,
        lambda: app.close_clip_studio(restore_stage=False) if getattr(app, "_clip_studio_open", False) and hasattr(app, "close_clip_studio") else None,
        lambda: app._hide_vod_hover_hud() if hasattr(app, "_hide_vod_hover_hud") else None,
        lambda: app._hide_behind_live_tooltip() if hasattr(app, "_hide_behind_live_tooltip") else None,
        lambda: app.close_info_sheet(immediate=True) if hasattr(app, "close_info_sheet") else None,
        lambda: app._dismiss_all_tooltips() if hasattr(app, "_dismiss_all_tooltips") else None,
    ):
        try:
            fn_call()
        except Exception:
            pass

    # Ferma Hype Train / Messaggi fissati (Hermes WS + GQL poller)
    try:
        from .hype_train import stop_hype_train_watcher
        stop_hype_train_watcher(app)
    except Exception:
        pass

    # Ferma chat LIVE (IRC/WSS) + chat VOD replay + svuota buffer chat
    try:
        app._vod_chat_session_id = int(getattr(app, "_vod_chat_session_id", 0) or 0) + 1
    except Exception:
        pass
    try:
        from .cards_follow import _stop_live_irc_and_drain_queue
        _stop_live_irc_and_drain_queue(app)
    except Exception:
        pass
    try:
        ch_obj = getattr(app, "chat", None)
        if ch_obj is not None and hasattr(ch_obj, "disconnect"):
            ch_obj.disconnect()
    except Exception:
        pass
    try:
        if hasattr(app, "clear_chat"):
            app.clear_chat()
    except Exception:
        pass

    # Rallenta drasticamente il tick di EmoteAndBadgeManager mentre la chat è spenta
    em = getattr(app, "emote_mgr", None)
    if em is not None:
        try:
            if not hasattr(app, "_gm_saved_emote_tick_ms") or app._gm_saved_emote_tick_ms is None:
                app._gm_saved_emote_tick_ms = int(getattr(em, "tick_interval_ms", 40) or 40)
            em.tick_interval_ms = 2500
        except Exception:
            pass

    # Sospende Twitch Drops Miner (chiude PubSub WS + ferma watch/state/maintenance loops)
    miner = getattr(app, "tdm_miner", None)
    if miner is not None and hasattr(miner, "suspend"):
        try:
            miner.suspend()
        except Exception:
            pass

    # Libera cache RAM e trimma working set
    _trim_ram_caches(app)


def _resume_non_video_subsystems(app):
    """Ripristina chat, drop mining, Hype Train, wallpaper e interfaccia completa."""
    # Ripristina cadenza normale di EmoteAndBadgeManager
    em = getattr(app, "emote_mgr", None)
    if em is not None:
        try:
            prev_ms = getattr(app, "_gm_saved_emote_tick_ms", None)
            if prev_ms is not None:
                em.tick_interval_ms = int(prev_ms)
            app._gm_saved_emote_tick_ms = None
        except Exception:
            pass

    # Ripristina Twitch Drops Miner
    miner = getattr(app, "tdm_miner", None)
    if miner is not None and hasattr(miner, "resume"):
        try:
            miner.resume()
        except Exception:
            pass

    # Riconnette chat coerente col contenuto attualmente in riproduzione (Live o VOD)
    ch = str(getattr(app, "current_channel", "") or "").strip()
    is_vod = bool(getattr(app, "is_playing_vod", False))
    if is_vod:
        vid = str(getattr(app, "current_vod_id", "") or "").strip()
        if vid and hasattr(app, "_start_vod_chat_replay"):
            try:
                app.after(120, lambda v=vid, c=ch: app._start_vod_chat_replay(v, c) if not getattr(app, "is_gaming_mode", False) else None)
            except Exception:
                pass
    elif ch:
        try:
            ch_obj = getattr(app, "chat", None)
            cfg = getattr(app, "config_data", None) or {}
            if ch_obj is not None and hasattr(ch_obj, "connect_channel"):
                ch_obj.connect_channel(
                    ch,
                    username=cfg.get("username"),
                    oauth_token=cfg.get("oauth_token"),
                )
        except Exception:
            pass
        try:
            from .hype_train import start_hype_train_watcher
            start_hype_train_watcher(app, ch)
        except Exception:
            pass

    # Risincronizza info bar e wallpaper
    try:
        if hasattr(app, "_sync_info_bar_from_state"):
            app._sync_info_bar_from_state()
    except Exception:
        pass
    try:
        if hasattr(app, "_refresh_wallpaper_surfaces"):
            app.after(60, app._refresh_wallpaper_surfaces)
    except Exception:
        pass


def _ensure_main_window_visible(app):
    try:
        if not app.winfo_exists():
            return
        try:
            app.attributes("-alpha", 1.0)
        except Exception:
            pass
        try:
            if str(app.state()) in ("withdrawn", "iconic"):
                app.deiconify()
        except Exception:
            pass
        if not getattr(app, "is_pip", False) and not getattr(app, "is_fullscreen", False):
            try:
                from .anim import ensure_window_not_topmost
                ensure_window_not_topmost(app, force=True)
            except Exception:
                pass
            apply_geom = getattr(app, "_twixy_apply_startup_geometry", None)
            if callable(apply_geom):
                try:
                    apply_geom()
                except Exception:
                    pass
        if sys.platform.startswith("win"):
            try:
                import ctypes
                from .anim import _win_toplevel_hwnd
                u32 = ctypes.windll.user32
                rh = int(_win_toplevel_hwnd(app) or app.winfo_id() or 0)
                if rh:
                    if not u32.IsWindowVisible(rh):
                        u32.ShowWindow(rh, 5)
                    u32.SetWindowPos(rh, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
                    u32.RedrawWindow(rh, None, None, 0x0581)
            except Exception:
                pass
        try:
            app.lift()
            app.focus_set()
        except Exception:
            pass
    except Exception:
        pass


def enter_gaming_mode(app):
    if getattr(app, "is_gaming_mode", False):
        return False

    if getattr(app, "is_multiview", False) and hasattr(app, "_exit_multiview_mode"):
        try:
            app._exit_multiview_mode(preserve_focused=True)
        except Exception:
            pass

    app._gm_saved_ui = {
        "is_theater": bool(getattr(app, "is_theater", False)),
        "chat_visible": bool(getattr(app, "chat_visible", True)),
    }
    app.is_gaming_mode = True
    try:
        app.focus_set()
    except Exception:
        pass
    _suspend_non_video_subsystems(app)

    def _apply():
        if not getattr(app, "is_pip", False) and not getattr(app, "is_fullscreen", False):
            _apply_gaming_mode_layout(app)
        elif getattr(app, "_fs_overlay_active", False):
            _apply_gaming_mode_layout(app)

    try:
        from .player_dvr import _atomic_window_transition
        _atomic_window_transition(app, _apply)
    except Exception:
        _apply()

    _ensure_main_window_visible(app)

    try:
        app.after(250, lambda: _trim_ram_caches(app) if getattr(app, "is_gaming_mode", False) else None)
    except Exception:
        pass
    return True


def exit_gaming_mode(app):
    if not getattr(app, "is_gaming_mode", False):
        return False

    try:
        from .saved_vods import save_current_media_progress
        save_current_media_progress(app, force=True)
    except Exception:
        pass

    app.is_gaming_mode = False
    saved = getattr(app, "_gm_saved_ui", None) or {}
    was_theater = bool(saved.get("is_theater", getattr(app, "is_theater", False)))
    was_chat = bool(saved.get("chat_visible", getattr(app, "chat_visible", True)))
    app.is_theater = was_theater
    app.chat_visible = was_chat

    try:
        app.focus_set()
    except Exception:
        pass

    def _restore():
        bar = getattr(app, "_gaming_bar", None)
        if bar is not None:
            try:
                if bar.winfo_exists() and bar.winfo_manager():
                    bar.pack_forget()
            except Exception:
                pass

        vs = getattr(app, "video_stage", None)
        if vs is not None:
            try:
                if vs.winfo_exists():
                    vs.configure(corner_radius=12, border_width=1, border_color=THEME["border"], fg_color="#07080B")
            except Exception:
                pass

        if getattr(app, "is_pip", False):
            return

        hdr = getattr(app, "header", None)
        ws = getattr(app, "workspace", None)
        if hdr is not None and ws is not None:
            try:
                if hdr.winfo_exists() and not hdr.winfo_manager():
                    hdr.pack(side="top", fill="x", before=ws)
            except Exception:
                pass

        cs = getattr(app, "center_stage", None)
        lsb = getattr(app, "left_sidebar", None)
        if not was_theater and lsb is not None and cs is not None:
            try:
                if lsb.winfo_exists() and not lsb.winfo_manager():
                    lsb.pack(side="left", fill="y", before=cs)
            except Exception:
                pass

        rsb = getattr(app, "right_sidebar", None)
        if was_chat and rsb is not None and cs is not None:
            try:
                if rsb.winfo_exists() and not rsb.winfo_manager():
                    rsb.pack(side="right", fill="y", before=cs)
            except Exception:
                pass

        if hasattr(app, "_restore_stage_layout"):
            app._restore_stage_layout()
        if hasattr(app, "_update_deck_toggle_styles"):
            try:
                app._update_deck_toggle_styles()
            except Exception:
                pass

    try:
        from .player_dvr import _atomic_window_transition
        _atomic_window_transition(app, _restore)
    except Exception:
        _restore()

    _ensure_main_window_visible(app)
    try:
        app.after(80, lambda: _ensure_main_window_visible(app) if not getattr(app, "is_gaming_mode", False) else None)
    except Exception:
        pass
    _resume_non_video_subsystems(app)
    return True


def toggle_gaming_mode(app):
    """Attiva o disattiva la modalità Gaming Mode."""
    if getattr(app, "is_gaming_mode", False):
        return exit_gaming_mode(app)
    return enter_gaming_mode(app)
