"""Costruzione UI principale, bagliore diffuso su Blue Navy, barra controlli, info bar e chat sidebar."""

import queue
import sys
import threading
import time
import tkinter as tk
import customtkinter as ctk

from . import _state
from .anim import (
    _win_toplevel_hwnd,
    animate_border_pop,
    animate_layered_slide_in,
    animate_layered_slide_out,
    animate_offset,
    animate_toplevel_pop_in,
    animate_toplevel_pop_out,
    cancel_widget_anim,
    ease_in_cubic,
    ease_out_back,
    ease_out_cubic,
    ease_out_quart,
    frozen_redraw,
    prehide_new_toplevels,
    settle_layout,
)
from .theme import (
    REF_METRICS,
    THEME,
    _build_compass_icon,
    _build_gamepad_icon,
    _build_info_question_icon,
    _build_ring_avatar_ctk,
    _build_star_vod_icon,
    _confirm_external_link,
    _format_viewers_compact,
    _install_chat_emoji_support,
    _needs_rich_unicode_image,
    _render_unicode_rich_image,
    apply_win_titlebar_color,
    clear_theme_render_caches,
)

def _maximize_window_early(self):
    try:
        self.state("zoomed")
    except Exception:
        try:
            self.attributes("-zoomed", True)
        except Exception:
            pass


def _keep_splash_above(self, child=None):
    """Mantiene lo splash sempre in cima allo z-order sopra ogni frame creato durante il boot."""
    sc = getattr(self, "_splash_canvas", None)
    if sc is None or getattr(self, "_splash_dismissed", False):
        return
    try:
        if not sc.winfo_exists():
            return
    except Exception:
        return
    if child is not None:
        try:
            tk.Misc.lower(child, sc)
        except Exception:
            pass
    try:
        tk.Misc.lift(sc)
    except Exception:
        pass


def _redesigned_render_splash_frame(self):
    """Evita il rendering 1460x860 prima del layout reale e ridisegni ridondanti a parita' di dimensione."""
    if getattr(self, "_splash_suppress_render", False):
        return
    sc = getattr(self, "_splash_canvas", None)
    if sc is None or getattr(self, "_splash_dismissed", False):
        return
    try:
        if not sc.winfo_exists():
            return
        cw = int(sc.winfo_width() or 0)
        ch = int(sc.winfo_height() or 0)
    except Exception:
        return
    if cw <= 20 or ch <= 20:
        return
    if getattr(self, "_splash_last_size", (0, 0)) == (cw, ch) and getattr(sc, "_bg_photo", None) is not None:
        try:
            if hasattr(self, "_draw_splash_progress_fill"):
                self._draw_splash_progress_fill()
        except Exception:
            pass
        return
    res = _state.orig._orig_render_splash_frame(self)
    self._splash_last_size = (cw, ch)
    return res


def _redesigned_build_splash_overlay(self, *args, **kwargs):
    self._splash_start_mono = time.monotonic()
    self._splash_start_ts = time.time()
    self._splash_closing_scheduled = False
    self._twixy_cosmic_cache = None
    hid_alpha = False
    try:
        self.attributes("-alpha", 0.0)
        hid_alpha = True
    except Exception:
        pass
    apply_geom = getattr(self, "_twixy_apply_startup_geometry", None)
    if callable(apply_geom):
        try:
            apply_geom()
        except Exception:
            _maximize_window_early(self)
    else:
        _maximize_window_early(self)
    try:
        self.update()
    except Exception:
        try:
            self.update_idletasks()
        except Exception:
            pass
    self._splash_suppress_render = True
    try:
        res = _state.orig._orig_build_splash_overlay(self, *args, **kwargs)
    finally:
        self._splash_suppress_render = False
    try:
        sc = getattr(self, "_splash_canvas", None)
        if sc is not None and sc.winfo_exists():
            # Forza sfondo Obsidian Slate (#0D0F14) e geometria effettiva a schermo intero MENTRE e' invisibile (alpha=0)
            try:
                sc.configure(bg="#05020C", highlightthickness=0, bd=0)
            except Exception:
                pass
            self.update_idletasks()
            _keep_splash_above(self)
            if hasattr(self, "_render_splash_frame"):
                self._render_splash_frame()
            self.update_idletasks()
    except Exception:
        pass
    if hid_alpha:
        try:
            apply_win_titlebar_color(self, hex_caption="#05020C")
            self.attributes("-alpha", 1.0)
        except Exception:
            pass
    else:
        apply_win_titlebar_color(self, hex_caption="#05020C")
    return res


def _redesigned_build_enterprise_ui(self):
    # Chiamata sincrona di compatibilità (esegue tutti gli step in sequenza)
    for step_fn in _get_enterprise_ui_build_steps(self):
        step_fn()
    _keep_splash_above(self)


def _redesigned_startup_phase_build_ui(self, init_theme):
    """Costruisce la UI in micro-fasi asincrone dietro lo splash così il main thread Windows/Tkinter
    non si blocca mai per 2-3s (niente cursore di loading / 'Non risponde' e splash fluido da subito)."""
    if not getattr(self, "app_running", True):
        return

    steps = []

    def _step_icons():
        if hasattr(self, "_build_ui_icons"):
            self._build_ui_icons()
        self._splash_target = max(float(getattr(self, "_splash_target", 0.0) or 0.0), 0.14)
        _keep_splash_above(self)

    steps.append(_step_icons)

    ui_steps = _get_enterprise_ui_build_steps(self)
    n_ui = max(1, len(ui_steps))
    for idx, fn in enumerate(ui_steps):
        target_p = 0.16 + 0.32 * ((idx + 1) / float(n_ui))
        def _mk(f=fn, tp=target_p):
            def _run():
                f()
                self._splash_target = max(float(getattr(self, "_splash_target", 0.0) or 0.0), tp)
                _keep_splash_above(self)
            return _run
        steps.append(_mk())

    def _step_huds_and_workers():
        try:
            self._build_fullscreen_hud()
            self._build_pip_hud()
            self._build_vod_hover_hud()
            self._bind_shortcuts()
            if hasattr(self, "_keep_splash_on_top"):
                self._keep_splash_on_top()
        except Exception:
            pass
        _keep_splash_above(self)
        if getattr(self, "_splash_dismissed", False):
            try:
                _state.core._set_win_titlebar_theme(self, init_theme)
            except Exception:
                pass
        else:
            apply_win_titlebar_color(self, hex_caption="#05020C")
        self._splash_ui_ready = True
        self._splash_target = max(float(getattr(self, "_splash_target", 0.0) or 0.0), 0.52)

        # Avvia worker periodici e inizializzazione engine/canali solo dopo la costruzione dei widget UI
        threading.Thread(target=self._background_player_telemetry_worker, daemon=True).start()
        threading.Thread(target=self._background_drops_and_points_worker, daemon=True).start()
        self.after(120, self._flush_chat_queue)
        self.after(350, self.update_playback_telemetry_ui)
        self.after(25, self._poll_mouse_and_pip_interaction)
        self.after(150, self._register_active_hwnd_file)
        self.bind(
            "<Configure>",
            lambda _e: self._reposition_emote_picker() if getattr(self, "_emote_picker_win", None) else None,
            add="+",
        )
        threading.Thread(target=self._startup_bg_init_worker, daemon=True).start()

    steps.append(_step_huds_and_workers)

    def _pump(i=0):
        if not getattr(self, "app_running", True):
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        if i >= len(steps):
            return
        try:
            steps[i]()
        except Exception:
            import traceback
            traceback.print_exc()
        if i + 1 < len(steps):
            try:
                self.after(20, lambda nxt=i + 1: _pump(nxt))
            except Exception:
                pass

    self.after(25, lambda: _pump(0))


def _get_enterprise_ui_build_steps(self):
    """Restituisce la lista ordinata di micro-step per costruire la UI senza mai congelare il message loop."""

    def _step_header():
        try:
            cfg = getattr(self, "config_data", None)
            if isinstance(cfg, dict) and not cfg.get("stream_mode_auto_opt_v1"):
                cfg["stream_mode"] = "Xtra Direct (Embed No-Ad)"
                cfg["stream_mode_auto_opt_v1"] = True
                if hasattr(self, "mode_var"):
                    self.mode_var.set("Xtra Direct (Embed No-Ad)")
                if hasattr(self, "save_config"):
                    self.save_config()
        except Exception:
            pass
        self._star_vod_icon = _build_star_vod_icon((12, 12))
        self._compass_cat_icon = _build_compass_icon((28, 28))
        if hasattr(self, "engine"):
            self.engine._active_app_ref = self
            try:
                cfg_t = getattr(self, "config_data", None) or {}
                if "turbo_zero_delay_level" in cfg_t:
                    turbo_lvl = max(0, min(2, int(cfg_t.get("turbo_zero_delay_level") or 0)))
                else:
                    turbo_lvl = 1 if bool(cfg_t.get("turbo_zero_delay", False)) else 0
                turbo_init = turbo_lvl >= 1
                _state.ACTIVE_TURBO_LEVEL = turbo_lvl
                self.engine._turbo_zero_delay = turbo_init
                self.engine._turbo_zero_delay_level = turbo_lvl
                ad_s = getattr(self.engine, "ad_stripper", None)
                if ad_s is not None:
                    ad_s._turbo_zero_delay = turbo_init
                    ad_s._turbo_zero_delay_level = turbo_lvl
                    if turbo_init and hasattr(ad_s, "set_live_delay_ms"):
                        ad_s.set_live_delay_ms(150)
            except Exception:
                pass
        self.configure(fg_color=THEME["bg_page"])
        if getattr(self, "_splash_dismissed", False):
            apply_win_titlebar_color(self)
        else:
            apply_win_titlebar_color(self, hex_caption="#05020C")

        # =====================================================================
        # 1. TOP BAR FISSA A TUTTA LARGHEZZA (h = 52px)
        #    Resta UNMAPPED durante la costruzione dietro lo splash (zero flash del menu!)
        # =====================================================================
        self.header = ctk.CTkFrame(
            self, fg_color=THEME["bg_header"], height=52, corner_radius=0, border_width=0
        )
        self.header.pack_propagate(False)

        self.header_glow_line = ctk.CTkFrame(
            self.header, fg_color=THEME["border"], height=1, corner_radius=0
        )
        self.header_glow_line.place(relx=0.0, rely=1.0, relwidth=1.0, anchor="sw")

        nav_left = ctk.CTkFrame(self.header, fg_color="transparent", height=44)
        nav_left.pack(side="left", padx=(16, 8), pady=4)
        self._brand_frame = nav_left

        logo_btn = ctk.CTkLabel(
            nav_left,
            text="" if self.logo_ctk_image else "Twixy",
            image=self.logo_ctk_image,
            font=ctk.CTkFont("Segoe UI", 16, "bold"),
            text_color=THEME["accent"],
            fg_color="transparent",
            cursor="hand2",
        )
        logo_btn.pack(side="left", padx=(0, 7))
        logo_btn.bind("<Button-1>", lambda _e: self._set_center_stage_scene("home"), add="+")
        self._bind_tooltip(logo_btn, "Torna alla Home di Twixy")

        self._brand_wordmark_img = _build_twixy_brand_wordmark(height_px=26)
        brand_wordmark_lbl = ctk.CTkLabel(
            nav_left,
            text="" if self._brand_wordmark_img is not None else "Twixy",
            image=self._brand_wordmark_img,
            font=ctk.CTkFont("Segoe UI", 19, "bold"),
            text_color=THEME["text_main"],
            fg_color="transparent",
            cursor="hand2",
        )
        brand_wordmark_lbl.pack(side="left", padx=(0, 18))
        brand_wordmark_lbl.bind("<Button-1>", lambda _e: self._set_center_stage_scene("home"), add="+")
        self._bind_tooltip(brand_wordmark_lbl, "Torna alla Home di Twixy")
        self._brand_wordmark_lbl = brand_wordmark_lbl

        self._top_nav_btns = {}

        def _on_top_nav_home():
            if getattr(self, "is_multiview", False) and hasattr(self, "_exit_multiview_mode"):
                try:
                    self._exit_multiview_mode()
                except Exception:
                    pass
            self._set_center_stage_scene("home")

        def _on_top_nav_browse():
            if getattr(self, "is_multiview", False) and hasattr(self, "_exit_multiview_mode"):
                try:
                    self._exit_multiview_mode()
                except Exception:
                    pass
            self._open_categories_mode(filter_tag="Tutte", initial_tab="Tutto")

        def _on_top_nav_multilive():
            self.toggle_multiview_mode()

        for nav_key, nav_label, nav_cmd in (
            ("home", "Home", _on_top_nav_home),
            ("categories", "Sfoglia", _on_top_nav_browse),
            ("multiview", "MultiLive", _on_top_nav_multilive),
        ):
            nb = ctk.CTkButton(
                nav_left,
                text=nav_label,
                width=10,
                height=34,
                corner_radius=8,
                fg_color="transparent",
                hover_color=THEME["bg_btn_sec"],
                text_color=THEME["text_dim"],
                font=ctk.CTkFont("Segoe UI Semibold", 14),
                command=nav_cmd,
            )
            nb.pack(side="left", padx=(0, 4))
            self._top_nav_btns[nav_key] = nb

        self._top_more_btn = None

        self._top_live_return_btn = ctk.CTkButton(
            nav_left,
            text="",
            height=28,
            width=10,
            corner_radius=14,
            fg_color=("#EDE9FE", "#271E45"),
            hover_color=THEME["accent"],
            text_color=("#5B21B6", "#E9D5FF"),
            border_width=1,
            border_color=THEME["border_hover"],
            font=ctk.CTkFont("Segoe UI Semibold", 11),
            command=lambda: self._set_center_stage_scene("video"),
        )

        search_box = ctk.CTkFrame(
            self.header, width=440, height=34, corner_radius=7,
            fg_color=THEME["bg_streamer_card"], border_width=1, border_color=THEME["border"],
        )
        search_box.place(relx=0.5, rely=0.5, anchor="center")
        search_box.pack_propagate(False)
        self._search_box = search_box

        self.search_entry = ctk.CTkEntry(
            search_box, placeholder_text="Cerca canali e categorie...",
            fg_color="transparent", border_width=0, height=28,
            font=ctk.CTkFont("Segoe UI", 12), text_color=THEME["text_main"],
            placeholder_text_color=THEME["text_dim"],
        )
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(11, 6))
        self.search_entry.bind("<Return>", lambda _e: self.perform_streamer_search())
        self.search_entry.bind("<FocusIn>", lambda _e: search_box.configure(border_color=THEME["accent"]), add="+")
        self.search_entry.bind("<FocusOut>", lambda _e: search_box.configure(border_color=THEME["border"]), add="+")

        search_sep = ctk.CTkFrame(search_box, fg_color=THEME["border"], width=1, height=20, corner_radius=0)
        search_sep.pack(side="left", fill="y", pady=5)

        search_go_btn = ctk.CTkButton(
            search_box, text="", image=self._icon_search, width=36, height=32, corner_radius=6,
            fg_color="transparent", hover_color=THEME["bg_btn_sec_alt"],
            command=self.perform_streamer_search,
        )
        search_go_btn.pack(side="right", padx=(1, 1))
        self._bind_tooltip(search_go_btn, "Cerca canali e categorie")

        self.mode_var = ctk.StringVar(value=self.config_data.get("stream_mode", "Proxy Luminous (1080p60 No-Ad)"))
        self.engine_var = ctk.StringVar(value=self.config_data.get("player_engine", "VLC (LibVLC)"))
        self._cached_mode_str = str(self.config_data.get("stream_mode", "Proxy Luminous (1080p60 No-Ad)") or "")
        self._cached_engine_str = str(self.config_data.get("player_engine", "VLC (LibVLC)") or "")
        try:
            self._diag_last_mode_val = str(self.mode_var.get())
            self._cached_mode_str = self._diag_last_mode_val
            self._cached_engine_str = str(self.engine_var.get() or self._cached_engine_str)

            def _diag_on_mode_var_write(*_a):
                try:
                    new_v = str(self.mode_var.get())
                    self._cached_mode_str = new_v
                    old_v = str(getattr(self, "_diag_last_mode_val", "") or "")
                    if new_v == old_v:
                        return
                    self._diag_last_mode_val = new_v
                    if getattr(self, "current_channel", "") and not getattr(self, "is_playing_vod", False):
                        from .live_diagnostics import live_diag_record_action
                        live_diag_record_action(self, "PROXY_SWITCH", f"Modalità anti-ad: {old_v} -> {new_v}", grace_sec=0.0)
                except Exception:
                    pass

            def _sync_cached_engine_var(*_a):
                try:
                    self._cached_engine_str = str(self.engine_var.get() or "")
                except Exception:
                    pass

            self.mode_var.trace_add("write", _diag_on_mode_var_write)
            self.engine_var.trace_add("write", _sync_cached_engine_var)
        except Exception:
            pass

    def _step_header_right():
        nav_right = ctk.CTkFrame(self.header, fg_color="transparent", height=42)
        nav_right.pack(side="right", padx=(8, 12), pady=4)
        self._nav_right = nav_right

        self.account_pill = ctk.CTkFrame(
            nav_right, height=34, corner_radius=17,
            fg_color=THEME["bg_streamer_card"], border_width=1, border_color=THEME["border"], cursor="hand2"
        )
        self.account_pill.pack(side="right", padx=(6, 0))

        self.account_dot_lbl = ctk.CTkLabel(
            self.account_pill, text="", image=self._icon_user_accent, width=26, height=26, fg_color="transparent", cursor="hand2"
        )
        self.account_dot_lbl.pack(side="left", padx=(5, 6), pady=3)

        self.account_name_lbl = ctk.CTkLabel(
            self.account_pill, text="Accedi", font=ctk.CTkFont("Segoe UI Semibold", 12),
            text_color=THEME["text_main"], fg_color="transparent", cursor="hand2"
        )
        self.account_name_lbl.pack(side="left", padx=(0, 4))

        self._notif_dot_compat_stub = ctk.CTkFrame(self.header, width=1, height=1, fg_color="transparent")
        self.account_notif_dot = ctk.CTkLabel(
            self._notif_dot_compat_stub, text="", font=ctk.CTkFont("Segoe UI", 10, "bold"),
            fg_color=THEME["live_red"], text_color="#FFFFFF", corner_radius=8,
            width=18, height=18
        )

        self.account_arrow_lbl = ctk.CTkLabel(
            self.account_pill, text="", image=self._icon_chev_down, fg_color="transparent", cursor="hand2"
        )
        self.account_arrow_lbl.pack(side="right", padx=(2, 9))

        for w in (self.account_pill, self.account_dot_lbl, self.account_name_lbl, self.account_arrow_lbl):
            w.bind("<Button-1>", lambda _e: self.toggle_account_menu(), add="+")
            w.bind("<Enter>", lambda _e: self.account_pill.configure(border_color=THEME["border_hover"], fg_color=THEME["bg_streamer_card_hover"]), add="+")
            w.bind("<Leave>", lambda _e: self.account_pill.configure(border_color=THEME["border"], fg_color=THEME["bg_streamer_card"]), add="+")

        _tr_icons = _build_top_right_violet_icons(size=(22, 22))
        self._icon_top_notif = _tr_icons.get("bell") or getattr(self, "_icon_bell", None)
        self._icon_top_drops = _tr_icons.get("gift") or getattr(self, "_icon_gift", None)
        self._icon_top_settings = _tr_icons.get("gear") or getattr(self, "_icon_settings", None)
        self._icon_info_q = _tr_icons.get("info") or _build_info_question_icon(size=(22, 22), force_white=False)
        self._icon_info_q_white = _tr_icons.get("info_white") or _build_info_question_icon(size=(22, 22), force_white=True)
        _tr_hover = ("#EDE9FE", "#261B44")

        self._top_settings_btn = ctk.CTkButton(
            nav_right, text="", image=self._icon_top_settings,
            width=40, height=40, corner_radius=10,
            fg_color="transparent", hover_color=_tr_hover,
            text_color=THEME["accent"], border_width=0,
            command=lambda: _toggle_inapp_menu_tab(self, "Impostazioni"),
        )
        self._top_settings_btn.pack(side="right", padx=3)
        self._bind_tooltip(self._top_settings_btn, "Impostazioni Twixy")
        self._top_wp_btn = None

        drops_wrap = ctk.CTkFrame(nav_right, fg_color="transparent", width=42, height=40)
        drops_wrap.pack(side="right", padx=3)
        drops_wrap.pack_propagate(False)
        self._top_drops_btn = ctk.CTkButton(
            drops_wrap, text="", image=self._icon_top_drops,
            width=40, height=40, corner_radius=10,
            fg_color="transparent", hover_color=_tr_hover,
            text_color=THEME["accent"], border_width=0,
            command=lambda: _toggle_inapp_menu_tab(self, "Drop"),
        )
        self._top_drops_btn.place(relx=0.5, rely=0.5, anchor="center")
        self._top_drops_dot = ctk.CTkFrame(
            drops_wrap, width=10, height=10, corner_radius=5,
            fg_color="#22C55E", border_width=1, border_color=THEME["bg_header"],
        )
        self._bind_tooltip(self._top_drops_btn, "Twitch Drops & Miner automatico")

        notif_wrap = ctk.CTkFrame(nav_right, fg_color="transparent", width=42, height=40)
        notif_wrap.pack(side="right", padx=3)
        notif_wrap.pack_propagate(False)
        self._top_notif_btn = ctk.CTkButton(
            notif_wrap, text="", image=self._icon_top_notif,
            width=40, height=40, corner_radius=10,
            fg_color="transparent", hover_color=_tr_hover,
            text_color=THEME["accent"], border_width=0,
            command=lambda: _toggle_inapp_menu_tab(self, "Notifiche"),
        )
        self._top_notif_btn.place(relx=0.5, rely=0.5, anchor="center")
        self._top_notif_badge = ctk.CTkLabel(
            notif_wrap, text="", width=17, height=17, corner_radius=9,
            fg_color=THEME["live_red"], text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 9, "bold"),
        )
        self._bind_tooltip(self._top_notif_btn, "Notifiche Twitch")

        self.info_help_btn = ctk.CTkButton(
            nav_right, text="", image=self._icon_info_q,
            width=40, height=40, corner_radius=10,
            fg_color="transparent", hover_color=_tr_hover,
            text_color=THEME["accent"], border_width=0,
            command=self.toggle_info_sheet,
        )
        self.info_help_btn.pack(side="right", padx=3)
        self._bind_tooltip(self.info_help_btn, "Guida e informazioni Twixy")

        self.login_btn = self.account_name_lbl
        self._update_login_badge()

    def _step_left_sidebar():
        # Resta UNMAPPED durante i micro-step così Windows non ridisegna 300 widget dietro lo splash
        self.workspace = ctk.CTkFrame(self, fg_color=THEME["bg_page"], corner_radius=0)

        self._sidebar_collapsed = False
        self.left_sidebar = ctk.CTkFrame(
            self.workspace, fg_color=THEME["bg_shell"], width=248, corner_radius=0, border_width=0
        )
        self.left_sidebar.pack(side="left", fill="y")
        self.left_sidebar.pack_propagate(False)

        self._sidebar_right_sep = ctk.CTkFrame(
            self.left_sidebar, fg_color=THEME["border"], width=1, corner_radius=0
        )
        self._sidebar_right_sep.pack(side="right", fill="y")

        self.sidebar_card_shell = ctk.CTkFrame(
            self.left_sidebar, fg_color=THEME["bg_shell"], corner_radius=0, border_width=0
        )
        self.sidebar_card_shell.pack(side="left", fill="both", expand=True)

        self._sb_top_hdr = ctk.CTkFrame(self.sidebar_card_shell, fg_color="transparent", height=38)
        self._sb_top_hdr.pack(side="top", fill="x", padx=(12, 8), pady=(10, 2))
        self._sb_top_hdr.pack_propagate(False)

        self._sb_for_you_lbl = ctk.CTkLabel(
            self._sb_top_hdr, text="Per te",
            font=ctk.CTkFont("Segoe UI", 16, "bold"),
            text_color=THEME["text_main"], fg_color="transparent",
        )
        self._sb_for_you_lbl.pack(side="left")

        self._icon_sb_collapse = _build_sidebar_collapse_icon(expand=False, size=(16, 16))
        self._icon_sb_expand = _build_sidebar_collapse_icon(expand=True, size=(16, 16))
        self._sb_collapse_btn = ctk.CTkButton(
            self._sb_top_hdr,
            text="" if self._icon_sb_collapse is not None else "←",
            image=self._icon_sb_collapse,
            width=30, height=28, corner_radius=7,
            fg_color="transparent", hover_color=THEME["bg_btn_sec"],
            text_color=THEME["text_dim"], font=ctk.CTkFont("Segoe UI", 14, "bold"),
            command=lambda: _toggle_sidebar_collapse(self),
        )
        self._sb_collapse_btn.pack(side="right")
        self._bind_tooltip(self._sb_collapse_btn, "Comprimi barra laterale")

        default_nav = "Seguiti" if bool(self.config_data.get("oauth_token")) else "Preferiti"
        self.nav_var = ctk.StringVar(value=default_nav)
        self._nav_tab_btns = {}

        self.side_toolbar = ctk.CTkFrame(self.sidebar_card_shell, fg_color="transparent", height=32)
        self.side_toolbar.pack(side="top", fill="x", padx=(10, 8), pady=(0, 4))
        self.side_toolbar.pack_propagate(False)

        self.side_title_icon_lbl = ctk.CTkLabel(
            self.side_toolbar, text="", width=1, fg_color="transparent"
        )

        self.side_title_lbl = ctk.CTkLabel(
            self.side_toolbar,
            text="Canali che segui" if default_nav == "Seguiti" else "Preferiti",
            font=ctk.CTkFont("Segoe UI Semibold", 13),
            text_color=THEME["text_dim"], fg_color="transparent", cursor="hand2",
        )
        self.side_title_lbl.pack(side="left", padx=(2, 4))
        self.side_title_lbl.bind(
            "<Button-1>",
            lambda _e: self._on_nav_tab_click("Preferiti" if self.nav_var.get() == "Seguiti" else "Seguiti"),
            add="+",
        )
        self._bind_tooltip(self.side_title_lbl, "Clicca per alternare tra Seguiti e Preferiti")

        self.nav_bar = ctk.CTkFrame(
            self.sidebar_card_shell, height=30, corner_radius=8,
            fg_color=THEME["bg_page"], border_width=1, border_color=THEME["border"]
        )
        self.nav_bar.pack(side="top", fill="x", padx=(10, 10), pady=(0, 6))
        self.nav_bar.pack_propagate(False)

        for tab_lbl, tab_ico in [("Seguiti", self._icon_user), ("Preferiti", self._icon_star_nav)]:
            tb = ctk.CTkButton(
                self.nav_bar, text=f" {tab_lbl}", image=tab_ico, compound="left",
                width=80, height=22, corner_radius=6, fg_color="transparent",
                hover_color=THEME["bg_streamer_card"], text_color=THEME["text_dim"],
                font=ctk.CTkFont("Segoe UI Semibold", 11),
                command=lambda t=tab_lbl: self._on_nav_tab_click(t),
            )
            tb.pack(side="left", fill="both", expand=True, padx=2, pady=3)
            self._nav_tab_btns[tab_lbl] = tb

        self.hide_cat_btn = ctk.CTkButton(
            self.side_toolbar, text="Nascondi", height=24, corner_radius=6,
            fg_color="transparent", hover_color=THEME["bg_btn_sec"],
            text_color=THEME["text_dim"], font=ctk.CTkFont("Segoe UI", 11),
            command=lambda: self._close_categories_mode(restore_list=False),
        )

        self.sort_btn = ctk.CTkButton(
            self.side_toolbar, text="", image=self._icon_sort,
            width=26, height=26, corner_radius=6,
            fg_color="transparent", hover_color=THEME["bg_btn_sec"],
            text_color=THEME["text_dim"], border_width=0,
            command=self._open_sort_menu,
        )
        self.sort_btn.pack(side="right", padx=(1, 0))
        self._bind_tooltip(self.sort_btn, "Ordina canali")

        self._refresh_list_btn = ctk.CTkButton(
            self.side_toolbar, text="", image=self._icon_refresh,
            width=26, height=26, corner_radius=6,
            fg_color="transparent", hover_color=THEME["bg_btn_sec"],
            text_color=THEME["text_dim"], border_width=0,
            command=self.refresh_all_lists,
        )
        self._refresh_list_btn.pack(side="right", padx=1)
        self._bind_tooltip(self._refresh_list_btn, "Aggiorna canali live")

        self.add_fav_btn = ctk.CTkButton(
            self.side_toolbar, text="", image=self._icon_plus,
            width=26, height=26, corner_radius=6,
            fg_color="transparent", hover_color=THEME["bg_btn_sec"],
            text_color=THEME["text_dim"], border_width=0,
            command=self.prompt_add_favorite,
        )
        self.add_fav_btn.pack(side="right", padx=1)
        self._bind_tooltip(self.add_fav_btn, "Aggiungi ai Preferiti")

        self._sb_compat_hidden = ctk.CTkFrame(self.sidebar_card_shell, fg_color="transparent", width=1, height=1)
        self.multiview_btn = ctk.CTkButton(self._sb_compat_hidden, text="MultiLive", command=self.toggle_multiview_mode)
        self._nav_tab_btns["MultiLive"] = self.multiview_btn
        self.cat_bottom_bar = ctk.CTkFrame(self._sb_compat_hidden, fg_color="transparent", width=1, height=1)
        self.cat_top_line = None
        self.cat_show_more_btn = ctk.CTkButton(self.cat_bottom_bar, text="", width=1, height=1, command=self._toggle_categories_mode)
        self._cat_quick_slots = []
        self._cat_marquee_items = []
        self._cat_explore_tile = None

        self._refresh_nav_tab_styles()

    def _step_left_sidebar_body():
        self._saved_vods_collapsed = True
        self._sidebar_visible_limit = 25
        from .saved_vods import build_saved_vods_sidebar_card
        build_saved_vods_sidebar_card(self)

        self.left_mid_section = ctk.CTkFrame(self.sidebar_card_shell, fg_color="transparent", corner_radius=0)
        self.left_mid_section.pack(side="top", fill="both", expand=True, pady=(0, 4))

        self.sidebar_body = ctk.CTkFrame(self.left_mid_section, fg_color="transparent", corner_radius=0)
        self.sidebar_body.pack(fill="both", expand=True, padx=2, pady=(0, 2))

        self.cards_scroll = ctk.CTkScrollableFrame(
            self.sidebar_body,
            fg_color=THEME["bg_shell"],
            corner_radius=0,
            scrollbar_button_color=THEME["border"],
            scrollbar_button_hover_color=THEME["border_hover"],
        )
        try:
            sb_s = getattr(self.cards_scroll, "_scrollbar", None)
            if sb_s is not None:
                sb_s.configure(width=7)
        except Exception:
            pass
        self.cards_scroll.pack(fill="both", expand=True)
        self._install_clean_scroll(self.cards_scroll, guard_fn=lambda: not self.sidebar_locked)

        self.sidebar_lock_frame = ctk.CTkFrame(self.sidebar_body, fg_color=THEME["bg_shell"], corner_radius=0)
        self.sidebar_lock_lbl = ctk.CTkLabel(
            self.sidebar_lock_frame, text="⏳ Caricamento...",
            font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=_state.core.C_GOLD
        )
        self.sidebar_lock_lbl.place(relx=0.5, rely=0.45, anchor="center")

        def _on_wheel_dispatch(ev):
            try:
                if getattr(self, "_center_scene", "") == "home":
                    w_u = self.winfo_containing(ev.x_root, ev.y_root)
                    hf = getattr(self, "home_frame", None)
                    vs_pip = getattr(self, "video_stage", None) if getattr(self, "_home_hero_pip_active", False) else None
                    bar_pip = getattr(self, "_home_pip_bar", None) if getattr(self, "_home_hero_pip_active", False) else None
                    shift_held = bool(int(getattr(ev, "state", 0) or 0) & 0x0001)
                    if w_u is not None and hf is not None:
                        cur = w_u
                        while cur is not None:
                            if shift_held:
                                h_fn = getattr(cur, "_twixy_h_carousel_wheel", None)
                                if callable(h_fn):
                                    return h_fn(ev)
                            if cur is hf or (vs_pip is not None and cur is vs_pip) or (bar_pip is not None and cur is bar_pip):
                                fn = getattr(self, "_home_wheel_handler", None)
                                if callable(fn):
                                    fn(ev)
                                    return "break"
                                break
                            cur = getattr(cur, "master", None)
            except Exception:
                pass
            return self._on_global_mousewheel(ev)

        self.bind_all("<MouseWheel>", _on_wheel_dispatch, add="+")
        self.bind_all("<Button-1>", self._on_root_click_bubble, add="+")
        self.bind("<Unmap>", lambda e: self._dismiss_all_tooltips() if getattr(e, "widget", None) is self else None, add="+")
        self.bind("<Deactivate>", lambda _e: self._dismiss_all_tooltips(), add="+")
        self.bind(
            "<FocusOut>",
            lambda e: self.after(70, lambda: _check_focus_dismiss_tooltips(self)) if getattr(e, "widget", None) is self else None,
            add="+",
        )

        self.fav_data = []
        self.followed_data = []
        self.search_data = []
        self.vods_data = []
        self.vods_channel_name = ""

    def _step_right_chat_wp():
        self.right_sidebar = ctk.CTkFrame(
            self.workspace, fg_color=THEME["bg_stage"], width=344, corner_radius=0, border_width=0
        )
        self.right_sidebar.pack(side="right", fill="y")
        self.right_sidebar.pack_propagate(False)
        panel = ctk.CTkFrame(
            self.right_sidebar, fg_color=THEME["bg_chat"], corner_radius=12,
            border_width=1, border_color=THEME["border"]
        )
        panel.pack(fill="both", expand=True, padx=(4, 12), pady=(10, 12))
        self.chat_panel_inner = panel
        self.chat_shell = panel
        from .watch_party import build_watch_party_sidebar_ui
        build_watch_party_sidebar_ui(self, panel)
        self._wp_sidebar_prebuilt = True

    def _step_right_chat():
        self._build_chat_sidebar()

    def _step_drawer_and_info():
        self._build_inapp_menu_drawer()
        self.workspace.bind(
            "<Configure>",
            lambda e: self._position_inapp_drawer()
            if getattr(e, "widget", None) is self.workspace and getattr(self, "_inapp_menu_open", False)
            else None,
            add="+",
        )

        self.center_stage = ctk.CTkFrame(self.workspace, fg_color=THEME["bg_stage"], corner_radius=0)
        self.center_stage.pack(side="left", fill="both", expand=True, padx=0)

        self.info_bar = ctk.CTkFrame(
            self.center_stage, fg_color=THEME["bg_card"], height=94, corner_radius=12,
            border_width=1, border_color=THEME["border"]
        )
        self.info_bar.pack(side="bottom", fill="x", pady=(6, 12))
        self.info_bar.pack_propagate(False)
        self._build_info_bar_widgets()

    def _step_controls():
        self.deck = ctk.CTkFrame(
            self.center_stage, fg_color=THEME["bg_card"], height=82, corner_radius=12,
            border_width=1, border_color=THEME["border"]
        )
        self.deck.pack(side="bottom", fill="x", pady=(6, 2))
        self.deck.pack_propagate(False)
        self._build_single_row_controls()

    def _step_video_and_home():
        self.video_stage = ctk.CTkFrame(
            self.center_stage, fg_color="#07080B", corner_radius=12,
            border_width=1, border_color=THEME["border"]
        )
        self.video_stage.pack(side="top", fill="both", expand=True, pady=(10, 2))

        def _sched_video_layout(_e=None):
            job = getattr(self, "_video_layout_job", None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                self._video_layout_job = None
            self._layout_video_canvas()

        def _on_video_dblclick(_e=None):
            if getattr(self, "_home_hero_pip_active", False):
                self._set_center_stage_scene("video")
            else:
                self.toggle_fullscreen()

        self.video_stage.bind("<Configure>", _sched_video_layout, add="+")
        self.video_stage.bind("<Double-Button-1>", _on_video_dblclick, add="+")

        self.video_canvas = tk.Canvas(self.video_stage, bg="#07080B", highlightthickness=0, bd=0)
        self.video_canvas.place(anchor="nw", x=0, y=0, width=640, height=360)
        self.video_canvas.bind("<Double-Button-1>", _on_video_dblclick)
        self.video_canvas.bind("<Configure>", self._on_video_canvas_configure)

        from .home_view import build_home_dashboard
        build_home_dashboard(self)

    def _step_containers():
        self._build_multiview_container()
        self._build_categories_explorer_container()
        self._build_search_results_container()
        self._build_vods_explorer_container()
        self._update_deck_toggle_styles()

    def _step_pack_shells():
        # NON impacchettare qui con frozen_redraw(self) durante lo splash:
        # header e workspace vengono impacchettati atomicamente sotto il blur-curtain al dismiss dello splash
        # (così ZERO spike da 480ms durante il flip 3D e ZERO card/menu visibili prima della transizione!).
        if getattr(self, "_splash_dismissed", False):
            try:
                if not self.header.winfo_manager():
                    self.header.pack(side="top", fill="x")
            except Exception:
                pass
            try:
                if not self.workspace.winfo_manager():
                    self.workspace.pack(side="top", fill="both", expand=True)
            except Exception:
                pass

    def _step_finalize():
        self._sync_header_user_avatar = lambda url: _sync_header_user_avatar(self, url)
        self._sync_header_drops_indicator = lambda: _sync_header_drops_indicator(self)
        self._sync_header_notif_badge = lambda: _sync_header_notif_badge(self)
        self._sync_header_active_stream_pill = lambda: _sync_header_active_stream_pill(self)
        self._sync_top_nav_styles = lambda: _sync_top_nav_styles(self)
        self._toggle_sidebar_collapse = lambda: _toggle_sidebar_collapse(self)

        self._set_center_stage_scene("home")
        self.after(250, lambda: (_sync_header_notif_badge(self), _sync_header_drops_indicator(self)))
        self.after(4500, lambda: _periodic_header_sync(self))

        self.bind("<Configure>", self._on_redesign_resize, add="+")
        self.after(120, self._refresh_wallpaper_surfaces)
        _install_win32_maximize_guard(self)
        self._card_viewer_labels = {}
        self.after(30000, self._refresh_viewers_30s)

        _keep_splash_above(self)

        try:
            from .cloud_sync import start_cloud_sync_loop
            start_cloud_sync_loop(self)
        except Exception:
            pass

    return [
        _step_header,
        _step_header_right,
        _step_left_sidebar,
        _step_left_sidebar_body,
        _step_right_chat_wp,
        _step_right_chat,
        _step_drawer_and_info,
        _step_controls,
        _step_video_and_home,
        _step_containers,
        _step_pack_shells,
        _step_finalize,
    ]


def _redesigned_build_enterprise_ui_body(self):
    for step_fn in _get_enterprise_ui_build_steps(self):
        step_fn()

def _ensure_wp_worker(self):
    if getattr(self, "_wp_worker_started", False):
        return
    self._wp_worker_lock = threading.Lock()
    self._wp_worker_event = threading.Event()
    self._wp_active_job = None
    self._wp_queued_job = None
    self._wp_in_flight = False
    self._wp_result_queue = queue.Queue()
    self._wp_drain_job = None
    self._wp_worker_started = True

    def _wp_worker_loop():
        from PIL import Image, ImageDraw, ImageFilter

        while getattr(self, "app_running", True):
            self._wp_worker_event.wait(timeout=1.0)
            self._wp_worker_event.clear()
            while getattr(self, "app_running", True):
                with self._wp_worker_lock:
                    job = self._wp_active_job
                    self._wp_active_job = None
                    if job is None:
                        job = self._wp_queued_job
                        self._wp_queued_job = None
                    if job is None:
                        self._wp_in_flight = False
                        break
                seq, is_dark, specs = job
                rendered = []
                aborted = False
                for box_key, bw, bh, base_rgb, base_hex, rects in specs:
                    if seq != getattr(self, "_wp_render_seq", 0) or not getattr(self, "app_running", True):
                        aborted = True
                        break
                    base_img = Image.new("RGBA", (bw, bh), base_rgb + (255,))
                    if is_dark and rects:
                        # Rendering del glow a mezza scala per ridurre il carico CPU mantenendo lo stesso raggio visivo
                        gs = 2
                        gw = max(2, (bw + gs - 1) // gs)
                        gh = max(2, (bh + gs - 1) // gs)
                        glow = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
                        draw = ImageDraw.Draw(glow)
                        for cx, cy, cw, ch, cr in rects:
                            draw.rounded_rectangle(
                                [(cx - 3) // gs, (cy - 3) // gs, (cx + cw + 2) // gs, (cy + ch + 2) // gs],
                                radius=max(2, (cr + 4) // gs),
                                outline=(88, 38, 172, 150),
                                width=max(2, 14 // gs),
                            )
                            draw.rounded_rectangle(
                                [(cx - 1) // gs, (cy - 1) // gs, (cx + cw) // gs, (cy + ch) // gs],
                                radius=max(2, (cr + 1) // gs),
                                outline=(118, 58, 214, 165),
                                width=max(1, 5 // gs),
                            )
                        glow = glow.filter(ImageFilter.GaussianBlur(radius=15.0 / gs))
                        glow = glow.resize((bw, bh), Image.Resampling.BILINEAR)
                        base_img = Image.alpha_composite(base_img, glow)
                    rendered.append((box_key, bw, bh, base_hex, base_img.convert("RGB")))
                if not aborted and seq == getattr(self, "_wp_render_seq", 0):
                    self._wp_result_queue.put((seq, rendered))
                with self._wp_worker_lock:
                    if self._wp_queued_job is not None:
                        self._wp_active_job = self._wp_queued_job
                        self._wp_queued_job = None
                    else:
                        self._wp_in_flight = False
                        break

    threading.Thread(target=_wp_worker_loop, daemon=True, name="twixy_wp_glow").start()


def _schedule_wp_drain(self):
    if getattr(self, "_wp_drain_job", None) is not None:
        return
    try:
        self._wp_drain_job = self.after(16, lambda: _drain_wp_queue(self))
    except Exception:
        self._wp_drain_job = None


def _drain_wp_queue(self):
    self._wp_drain_job = None
    if not getattr(self, "app_running", True):
        return
    latest = None
    q = getattr(self, "_wp_result_queue", None)
    if q is not None:
        while True:
            try:
                latest = q.get_nowait()
            except queue.Empty:
                break
    if latest is not None:
        seq, rendered = latest
        _apply_wallpaper_results(self, seq, rendered)
    with self._wp_worker_lock:
        busy = bool(self._wp_in_flight or self._wp_queued_job is not None)
    if busy or (q is not None and not q.empty()):
        _schedule_wp_drain(self)


def _apply_wallpaper_results(self, seq, rendered):
    try:
        if seq != getattr(self, "_wp_render_seq", 0) or not getattr(self, "app_running", True):
            return
        if getattr(self, "is_fullscreen", False) or getattr(self, "is_pip", False) or getattr(self, "is_gaming_mode", False):
            return
        if not self.winfo_exists():
            return
        from PIL import ImageTk

        hdr_line = getattr(self, "header_glow_line", None)
        for box_key, bw, bh, base_hex, rgb_img in rendered:
            box = getattr(self, box_key, None)
            if box is None or not box.winfo_exists() or not box.winfo_viewable():
                continue
            lbl = getattr(box, "_bg_wp_lbl", None)
            if lbl is None or not lbl.winfo_exists():
                lbl = tk.Label(box, bg=base_hex, bd=0, highlightthickness=0)
                box._bg_wp_lbl = lbl
            photo = ImageTk.PhotoImage(rgb_img)
            lbl._wp_photo = photo
            lbl.configure(bg=base_hex, image=photo)
            lbl.place(x=0, y=0, width=bw, height=bh)
            lbl.lower()

        if hdr_line is not None and hdr_line.winfo_exists():
            hdr_line.lift()
    except Exception:
        pass


def _refresh_wallpaper_surfaces(self, *_args):
    """Superficie opaca pulita e minimale (nessun alone viola artificiale dietro i widget, 0 MB extra in RAM)."""
    try:
        self._wp_refresh_job = None
        if not self.winfo_exists():
            return
        vc = getattr(self, "video_canvas", None)
        if vc is not None and vc.winfo_exists():
            vc.delete("twixy_wp")
        for box_key in ("header", "left_sidebar", "right_sidebar", "center_stage"):
            box = getattr(self, box_key, None)
            if box is None or not box.winfo_exists():
                continue
            lbl = getattr(box, "_bg_wp_lbl", None)
            if lbl is not None:
                try:
                    lbl._wp_photo = None
                    if lbl.winfo_exists():
                        lbl.place_forget()
                        lbl.destroy()
                except Exception:
                    pass
                box._bg_wp_lbl = None
    except Exception:
        pass


def _sync_top_nav_styles(self):
    """Evidenzia la voce attiva nella Top Bar (Home / Seguiti / Sfoglia / MultiLive)."""
    btns = getattr(self, "_top_nav_btns", None) or {}
    scene = "multiview" if getattr(self, "is_multiview", False) else getattr(self, "_center_scene", "home")
    active_fg = ("#EDE9FE", "#231B3D")
    for key, btn in btns.items():
        try:
            if not btn.winfo_exists():
                continue
            is_act = (key == scene)
            btn.configure(
                fg_color=active_fg if is_act else "transparent",
                text_color=THEME["accent"] if is_act else THEME["text_dim"],
            )
        except Exception:
            pass


def _sync_header_active_stream_pill(self):
    """Mostra il pill '● {canale}' nella Top Bar quando si naviga su Home/Sfoglia con una live o VOD attivo."""
    btn = getattr(self, "_top_live_return_btn", None)
    if btn is None:
        return
    try:
        if not btn.winfo_exists():
            return
        scene = getattr(self, "_center_scene", "home")
        cur_ch = str(getattr(self, "current_channel", "") or "").strip()
        playing = bool(
            cur_ch and (
                (getattr(self, "mpv_proc", None) is not None and self.mpv_proc.poll() is None)
                or getattr(self, "is_playing_vod", False)
                or (getattr(self, "vlc_player", None) is not None and getattr(self, "_play_url_seq", 0) > 0)
            )
        )
        if playing and scene != "video" and not getattr(self, "is_multiview", False):
            short_c = cur_ch if len(cur_ch) <= 14 else (cur_ch[:13] + "…")
            btn.configure(text=f"● {short_c}")
            if not btn.winfo_manager():
                btn.pack(side="left", padx=(6, 2))
        else:
            if btn.winfo_manager():
                btn.pack_forget()
    except Exception:
        pass


def _sync_header_user_avatar(self, avatar_url):
    """Carica e mostra l'avatar circolare reale dell'utente Twitch nella Top Bar."""
    url = str(avatar_url or "").strip()
    lbl = getattr(self, "account_dot_lbl", None)
    if not url or lbl is None:
        return
    try:
        if not lbl.winfo_exists():
            return
        if getattr(self, "_header_avatar_loaded_url", "") == url:
            return
        from .home_view import _fetch_pil_async, _make_circle_avatar_ctk

        def _apply(pil_im):
            try:
                if lbl.winfo_exists():
                    ph = _make_circle_avatar_ctk(pil_im, 26, live_ring=False)
                    self._header_avatar_photo = ph
                    self._header_avatar_loaded_url = url
                    lbl.configure(image=ph, text="")
            except Exception:
                pass

        cached = _fetch_pil_async(self, url, _apply, ttl_sec=1800.0)
        if cached is not None:
            _apply(cached)
    except Exception:
        pass


_TOP_RIGHT_VIOLET_ICONS_CACHE = {}


def _build_twixy_brand_wordmark(height_px=26):
    """Renderizza il wordmark 'Twixy' in stile bold premium (4x supersampled, gradiente cristallo viola +
    sottile neon glow in Dark, indaco-viola nitido in Light) da affiancare al logo in alto a sinistra."""
    try:
        import os
        from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

        s = 4
        win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        fnt = None
        f_sz = int(round(height_px * 0.84 * s))
        for fn in ("seguibl.ttf", "segoeuib.ttf", "arialbd.ttf"):
            fp = os.path.join(win_fonts, fn)
            if os.path.isfile(fp):
                try:
                    fnt = ImageFont.truetype(fp, f_sz)
                    break
                except Exception:
                    pass
        if fnt is None:
            return None

        letters = list("Twixy")
        tracking = -int(round(1.4 * s))
        dummy = Image.new("L", (1, 1), 0)
        dd = ImageDraw.Draw(dummy)
        advs = []
        min_y, max_y = 9999, -9999
        for ch in letters:
            bb = dd.textbbox((0, 0), ch, font=fnt)
            advs.append((ch, bb))
            min_y = min(min_y, bb[1])
            max_y = max(max_y, bb[3])
        total_w = sum((bb[2] - bb[0]) for _, bb in advs) + tracking * (len(advs) - 1)
        pad_x = 8 * s
        pad_y = 6 * s
        iw = max(40, total_w + pad_x * 2)
        ih = max(32, (max_y - min_y) + pad_y * 2)

        # Maschera testo nitida a 4x con tracking stretto stile brand moderno
        mask = Image.new("L", (iw, ih), 0)
        md = ImageDraw.Draw(mask)
        cur_x = pad_x
        base_y = pad_y - min_y
        for idx, (ch, bb) in enumerate(advs):
            md.text((cur_x - bb[0], base_y), ch, font=fnt, fill=255)
            cur_x += (bb[2] - bb[0]) + tracking

        def _make_grad_wordmark(top_left_rgb, mid_rgb, bot_right_rgb, glow_rgba=None):
            # Gradiente diagonale fluido sul wordmark
            gw, gh = max(16, iw // 4), max(16, ih // 4)
            g_im = Image.new("RGB", (gw, gh))
            gpx = g_im.load()
            for y in range(gh):
                ty = y / float(max(1, gh - 1))
                for x in range(gw):
                    tx = x / float(max(1, gw - 1))
                    t = min(1.0, max(0.0, tx * 0.58 + ty * 0.42))
                    if t < 0.52:
                        u = t / 0.52
                        c = tuple(int(top_left_rgb[k] + (mid_rgb[k] - top_left_rgb[k]) * u) for k in range(3))
                    else:
                        u = (t - 0.52) / 0.48
                        c = tuple(int(mid_rgb[k] + (bot_right_rgb[k] - mid_rgb[k]) * u) for k in range(3))
                    gpx[x, y] = c
            grad = g_im.resize((iw, ih), Image.Resampling.BILINEAR).convert("RGBA")
            grad.putalpha(mask)

            out = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
            if glow_rgba is not None:
                ga = mask.filter(ImageFilter.GaussianBlur(radius=3.2 * s))
                ga = ga.point(lambda p: min(255, int(p * (glow_rgba[3] / 255.0))))
                glow = Image.new("RGBA", (iw, ih), glow_rgba[:3] + (255,))
                glow.putalpha(ga)
                out.alpha_composite(glow)
            out.alpha_composite(grad)
            out_w = max(20, int(round(iw / float(s))))
            out_h = max(16, int(round(ih / float(s))))
            return out.resize((out_w, out_h), Image.Resampling.LANCZOS)

        dark_im = _make_grad_wordmark(
            (255, 255, 255), (235, 212, 255), (168, 85, 247), glow_rgba=(147, 51, 234, 125)
        )
        light_im = _make_grad_wordmark(
            (24, 18, 56), (91, 33, 182), (147, 51, 234), glow_rgba=None
        )
        return ctk.CTkImage(light_image=light_im, dark_image=dark_im, size=dark_im.size)
    except Exception:
        return None


def _build_top_right_violet_icons(size=(22, 22)):
    """Costruisce icone vettoriali 4x supersampled viola nitide (Notifiche, Drop, Impostazioni) per la Top Bar."""
    cached = _TOP_RIGHT_VIOLET_ICONS_CACHE.get(size)
    if cached is not None:
        return cached
    out = {}
    try:
        from PIL import Image, ImageDraw
        import math

        w, h = size
        s = 4
        iw, ih = w * s, h * s
        cx, cy = iw / 2.0, ih / 2.0

        def _make_pair(draw_fn):
            def _one(rgb):
                im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
                d = ImageDraw.Draw(im)
                draw_fn(d, rgb)
                return im.resize((w, h), Image.Resampling.LANCZOS)
            return ctk.CTkImage(
                light_image=_one((124, 58, 237, 255)),
                dark_image=_one((169, 112, 255, 255)),
                size=(w, h),
            )

        def _draw_bell(d, col):
            lw = max(3, int(s * 1.45))
            # Campana piena morbida con battacchio nitido
            d.ellipse((int(iw * 0.43), int(ih * 0.08), int(iw * 0.57), int(ih * 0.22)), fill=col)
            d.pieslice((int(iw * 0.21), int(ih * 0.16), int(iw * 0.79), int(ih * 0.74)), 180, 360, fill=col)
            d.rectangle((int(iw * 0.21), int(ih * 0.43), int(iw * 0.79), int(ih * 0.68)), fill=col)
            d.rounded_rectangle((int(iw * 0.13), int(ih * 0.65), int(iw * 0.87), int(ih * 0.77)), radius=int(s * 1.5), fill=col)
            d.pieslice((int(iw * 0.37), int(ih * 0.72), int(iw * 0.63), int(ih * 0.93)), 0, 180, fill=col)

        def _draw_gift(d, col):
            lw = max(3, int(s * 1.45))
            # Fiocco superiore
            d.ellipse((int(iw * 0.22), int(ih * 0.11), int(iw * 0.50), int(ih * 0.31)), outline=col, width=lw)
            d.ellipse((int(iw * 0.50), int(ih * 0.11), int(iw * 0.78), int(ih * 0.31)), outline=col, width=lw)
            # Coperchio
            d.rounded_rectangle((int(iw * 0.12), int(ih * 0.30), int(iw * 0.88), int(ih * 0.47)), radius=int(s * 1.2), fill=col)
            # Corpo scatola
            d.rounded_rectangle((int(iw * 0.17), int(ih * 0.51), int(iw * 0.83), int(ih * 0.89)), radius=int(s * 1.5), outline=col, width=lw)
            # Nastro centrale verticale
            d.rectangle((int(iw * 0.45), int(ih * 0.30), int(iw * 0.55), int(ih * 0.89)), fill=col)

        def _draw_gear(d, col):
            r_outer = iw * 0.42
            r_mid = iw * 0.31
            r_hole = iw * 0.14
            for i in range(8):
                ang = math.radians(i * 45)
                tx = cx + r_outer * 0.86 * math.cos(ang)
                ty = cy + r_outer * 0.86 * math.sin(ang)
                tr = iw * 0.105
                d.ellipse((tx - tr, ty - tr, tx + tr, ty + tr), fill=col)
            d.ellipse((cx - r_mid, cy - r_mid, cx + r_mid, cy + r_mid), fill=col)
            d.ellipse((cx - r_hole, cy - r_hole, cx + r_hole, cy + r_hole), fill=(0, 0, 0, 0))

        def _draw_info(d, col):
            lw = max(3, int(s * 1.5))
            pad = int(iw * 0.11)
            d.ellipse((pad, pad, iw - pad, ih - pad), outline=col, width=lw)
            # Punto interrogativo vettoriale pulito
            d.arc((int(iw * 0.34), int(ih * 0.25), int(iw * 0.66), int(ih * 0.54)), 200, 45, fill=col, width=lw)
            d.line([(int(iw * 0.58), int(ih * 0.49)), (int(iw * 0.50), int(ih * 0.57)), (int(iw * 0.50), int(ih * 0.64))], fill=col, width=lw)
            dr = max(3, int(s * 1.05))
            d.ellipse((int(iw * 0.50) - dr, int(ih * 0.74) - dr, int(iw * 0.50) + dr, int(ih * 0.74) + dr), fill=col)

        out["bell"] = _make_pair(_draw_bell)
        out["gift"] = _make_pair(_draw_gift)
        out["gear"] = _make_pair(_draw_gear)
        out["info"] = _make_pair(_draw_info)
        im_w = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
        _draw_info(ImageDraw.Draw(im_w), (255, 255, 255, 255))
        im_w_s = im_w.resize((w, h), Image.Resampling.LANCZOS)
        out["info_white"] = ctk.CTkImage(light_image=im_w_s, dark_image=im_w_s, size=(w, h))
        _TOP_RIGHT_VIOLET_ICONS_CACHE[size] = out
    except Exception:
        pass
    return out


def _sync_top_right_btn_states(self):
    """Evidenzia il pulsante Top Bar attivo (Notifiche / Drop / Impostazioni) quando il drawer è aperto su quel tab."""
    is_open = bool(getattr(self, "_inapp_menu_open", False))
    active_tab = str(getattr(self, "_inapp_active_tab", "") or "") if is_open else ""
    mapping = [
        ("Notifiche", getattr(self, "_top_notif_btn", None)),
        ("Drop", getattr(self, "_top_drops_btn", None)),
        ("Impostazioni", getattr(self, "_top_settings_btn", None)),
    ]
    for tab_k, btn in mapping:
        if btn is None:
            continue
        try:
            if not btn.winfo_exists():
                continue
            on = is_open and (active_tab == tab_k)
            btn.configure(
                fg_color=("#EDE9FE", "#2B1E4E") if on else "transparent",
                border_width=1 if on else 0,
                border_color=THEME["accent"] if on else THEME["border"],
            )
        except Exception:
            pass


def _toggle_inapp_menu_tab(self, tab):
    """Apre il menu laterale su `tab`, oppure lo chiude se si riclicca lo stesso pulsante già aperto."""
    win = getattr(self, "_inapp_drawer_win", None)
    is_open = bool(getattr(self, "_inapp_menu_open", False))
    if win is not None:
        try:
            if win.winfo_exists() and (str(win.state()) == "withdrawn" or bool(getattr(win, "_twixy_closing", False))):
                is_open = False
        except Exception:
            pass
    cur_tab = str(getattr(self, "_inapp_active_tab", "") or "")
    if is_open and cur_tab == str(tab):
        self.close_inapp_menu()
        return
    self.open_inapp_menu(tab=tab)


def _sync_header_drops_indicator(self):
    """Aggiorna il pallino verde e il tooltip del pulsante Drops nella Top Bar."""
    dot = getattr(self, "_top_drops_dot", None)
    btn = getattr(self, "_top_drops_btn", None)
    if dot is None or btn is None:
        return
    try:
        if not dot.winfo_exists() or not btn.winfo_exists():
            return
        miner = getattr(self, "_tdm_miner", None)
        wch = getattr(miner, "watching_channel", None) if miner is not None else None
        mining = bool(wch is not None and getattr(miner, "settings", {}).get("auto_mine_enabled", True))
        if mining:
            dot.place(relx=1.0, rely=0.0, anchor="ne", x=-2, y=2)
            dot.lift()
            drop = getattr(miner, "_active_drop", None)
            pct_s = f" ({int(round(drop.progress * 100))}%)" if (drop and getattr(drop, "required_minutes", 0)) else ""
            self._bind_tooltip(btn, f"Twitch Drops • Minando {wch.name}{pct_s}")
        else:
            dot.place_forget()
            self._bind_tooltip(btn, "Twitch Drops & Miner automatico")
    except Exception:
        pass


def _sync_header_notif_badge(self):
    """Mostra il badge numerico rosso reale sulla campanella notifiche solo se ci sono notifiche non lette."""
    badge = getattr(self, "_top_notif_badge", None)
    if badge is None:
        return
    try:
        if not badge.winfo_exists():
            return
        unseen = int(getattr(self, "unread_notif_count", 0) or 0) + int(getattr(self, "remote_unseen_notif", 0) or 0)
        if unseen > 0:
            badge.configure(text=str(min(99, unseen)))
            badge.place(relx=1.0, rely=0.0, anchor="ne", x=-1, y=1)
            badge.lift()
        else:
            badge.place_forget()
    except Exception:
        pass


def _periodic_header_sync(self):
    if not getattr(self, "app_running", True):
        return
    try:
        if not self.winfo_exists():
            return
        _sync_header_notif_badge(self)
        _sync_header_drops_indicator(self)
        _sync_header_active_stream_pill(self)
        self.after(5000, lambda: _periodic_header_sync(self))
    except Exception:
        pass


def _open_header_more_menu(self):
    """Popup strumenti rapidi Twixy dal pulsante ⋮ nella Top Bar."""
    self._close_sidebar_popover()
    btn = getattr(self, "_top_more_btn", None)
    if btn is None or not btn.winfo_exists():
        return
    pop = tk.Toplevel(self)
    pop.withdraw()
    pop.overrideredirect(True)
    pop._deactivate_windows_window_header_manipulation = True
    try:
        pop.transient(self)
    except Exception:
        pass
    is_dark = str(ctk.get_appearance_mode()).strip().lower() != "light"
    bg_c = "#161424" if is_dark else "#FFFFFF"
    bd_c = "#2D2945" if is_dark else "#CBD5E1"
    pop.configure(bg=bd_c)
    self._sidebar_popover = pop

    frame = ctk.CTkFrame(pop, fg_color=bg_c, corner_radius=10, border_width=1, border_color=bd_c)
    frame.pack(fill="both", expand=True, padx=1, pady=1)

    t_lvl = int(getattr(_state, "ACTIVE_TURBO_LEVEL", 0) or 0)
    turbo_lbl = f"⚡ Turbo 0-Delay: {'Off' if t_lvl == 0 else f'Lv.{t_lvl}'} (cambia)"

    def _run_and_close(fn):
        self._close_sidebar_popover()
        try:
            fn()
        except Exception:
            pass

    def _cycle_turbo():
        nxt = (int(getattr(_state, "ACTIVE_TURBO_LEVEL", 0) or 0) + 1) % 3
        if hasattr(self, "_apply_turbo_zero_delay_state"):
            self._apply_turbo_zero_delay_state(nxt, restart_live=False)
        from .home_view import schedule_home_refresh
        schedule_home_refresh(self, delay_ms=60)

    from .saved_vods import open_saved_vods_overlay
    from .watch_party import toggle_watch_party_panel

    entries = [
        ("🕒  VOD salvati", lambda: open_saved_vods_overlay(self)),
        ("🎉  Watch-Party E2E", lambda: toggle_watch_party_panel(self)),
        ("🎮  Modalità Gaming", lambda: self.toggle_gaming_mode() if hasattr(self, "toggle_gaming_mode") else None),
        (turbo_lbl, _cycle_turbo),
        ("❓  Guida & Info Twixy", lambda: self.toggle_info_sheet()),
    ]
    for txt, cmd in entries:
        ctk.CTkButton(
            frame, text=txt, anchor="w", height=32, width=220, corner_radius=7,
            fg_color="transparent", hover_color=THEME["bg_card_hover"],
            text_color=THEME["text_main"], font=ctk.CTkFont("Segoe UI Semibold", 12),
            command=lambda f=cmd: _run_and_close(f),
        ).pack(fill="x", padx=6, pady=2)

    pop.update_idletasks()
    px = int(btn.winfo_rootx() or 0)
    py = int(btn.winfo_rooty() or 0) + int(btn.winfo_height() or 32) + 6
    pw = max(236, pop.winfo_reqwidth())
    ph = max(160, pop.winfo_reqheight())
    pop.geometry(f"{pw}x{ph}+{px}+{py}")
    animate_toplevel_pop_in(pop, start_dy=-10, duration_ms=140, start_alpha=0.1)


def _build_sidebar_collapse_icon(expand=False, size=(16, 16)):
    """Icona nitida vettoriale per comprimere/espandere la sidebar (barra verticale + freccia)."""
    try:
        from PIL import Image, ImageDraw
        w, h = size
        s = 4
        iw, ih = w * s, h * s

        def _render(col):
            im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            sw = max(4, int(s * 1.45))
            cy = ih // 2
            if expand:
                # Barra verticale a sinistra + freccia verso destra
                bx = int(iw * 0.16)
                d.line([(bx, int(ih * 0.20)), (bx, int(ih * 0.80))], fill=col, width=sw)
                d.line([(int(iw * 0.36), cy), (int(iw * 0.84), cy)], fill=col, width=sw)
                d.line([(int(iw * 0.62), int(ih * 0.26)), (int(iw * 0.84), cy), (int(iw * 0.62), int(ih * 0.74))], fill=col, width=sw, joint="curve")
            else:
                # Barra verticale a sinistra + freccia verso sinistra (come nella reference)
                bx = int(iw * 0.16)
                d.line([(bx, int(ih * 0.20)), (bx, int(ih * 0.80))], fill=col, width=sw)
                d.line([(int(iw * 0.36), cy), (int(iw * 0.84), cy)], fill=col, width=sw)
                d.line([(int(iw * 0.58), int(ih * 0.26)), (int(iw * 0.36), cy), (int(iw * 0.58), int(ih * 0.74))], fill=col, width=sw, joint="curve")
            return im.resize((w, h), Image.Resampling.LANCZOS)

        return ctk.CTkImage(light_image=_render((71, 85, 105, 255)), dark_image=_render((166, 164, 194, 255)), size=size)
    except Exception:
        return None


def _toggle_sidebar_collapse(self):
    """Comprime/espande la sidebar sinistra (248px <-> 62px) con resize atomico calcolato e scudo anti-click fantasma."""
    now = time.monotonic()
    if getattr(self, "_sidebar_toggle_busy", False) or now < float(getattr(self, "_sidebar_toggle_cooldown_until", 0.0) or 0.0):
        # Estendi lo scudo click anche se l'utente spamma il pulsante: mai aprire streamer a random!
        self._sidebar_toggle_guard_until = now + 0.42
        return
    sb = getattr(self, "left_sidebar", None)
    if sb is None or not sb.winfo_exists():
        return
    self._sidebar_toggle_busy = True
    self._sidebar_toggle_guard_until = now + 0.45
    collapsed = not bool(getattr(self, "_sidebar_collapsed", False))
    self._sidebar_collapsed = collapsed
    target_w = int(REF_METRICS.get("sidebar_collapsed_w", 62)) if collapsed else int(REF_METRICS.get("sidebar_w", 248))
    ws_freeze = getattr(self, "workspace", None) or self

    try:
        with frozen_redraw(ws_freeze):
            sb.configure(width=target_w)
            fy = getattr(self, "_sb_for_you_lbl", None)
            cbtn = getattr(self, "_sb_collapse_btn", None)
            stbar = getattr(self, "side_toolbar", None)
            nbar = getattr(self, "nav_bar", None)
            if collapsed:
                if fy is not None and fy.winfo_manager():
                    fy.pack_forget()
                if cbtn is not None:
                    ico_e = getattr(self, "_icon_sb_expand", None)
                    cbtn.configure(text="" if ico_e is not None else "→", image=ico_e)
                    cbtn.pack_forget()
                    cbtn.pack(side="top", anchor="center")
                    self._bind_tooltip(cbtn, "Espandi barra laterale")
                if stbar is not None and stbar.winfo_manager():
                    stbar.pack_forget()
                if nbar is not None and nbar.winfo_manager():
                    nbar.pack_forget()
                lock_lbl = getattr(self, "sidebar_lock_lbl", None)
                if lock_lbl is not None and lock_lbl.winfo_exists():
                    lock_lbl.configure(text="⏳")
            else:
                if cbtn is not None:
                    ico_c = getattr(self, "_icon_sb_collapse", None)
                    cbtn.configure(text="" if ico_c is not None else "←", image=ico_c)
                    cbtn.pack_forget()
                    cbtn.pack(side="right")
                    self._bind_tooltip(cbtn, "Comprimi barra laterale")
                if fy is not None and not fy.winfo_manager():
                    fy.pack(side="left")
                if stbar is not None and not stbar.winfo_manager():
                    stbar.pack(side="top", fill="x", padx=(10, 8), pady=(0, 4), after=self._sb_top_hdr)
                if nbar is not None and not nbar.winfo_manager():
                    nbar.pack(side="top", fill="x", padx=(10, 10), pady=(0, 6), after=stbar)
                lock_lbl = getattr(self, "sidebar_lock_lbl", None)
                if lock_lbl is not None and lock_lbl.winfo_exists():
                    lock_lbl.configure(text="⏳ Caricamento...")

            # Calcola subito le nuove dimensioni finali di center_stage / home / sfoglia prima di sbloccare il paint!
            try:
                self.update_idletasks()
            except Exception:
                pass

            # Ri-renderizza la lista canali nella modalità compatta/espansa (senza wipe animato che creerebbe ritardi)
            if not getattr(self, "sidebar_locked", False) and hasattr(self, "_render_channel_cards_locked"):
                cur_tab = self.nav_var.get() if hasattr(self, "nav_var") else "Seguiti"
                if cur_tab == "Seguiti":
                    self._render_channel_cards_locked(list(getattr(self, "followed_data", None) or []), is_fav_tab=False, animate=False)
                else:
                    self._render_channel_cards_locked(list(getattr(self, "fav_data", None) or []), is_fav_tab=True, animate=False)

            cur_scene = getattr(self, "_center_scene", "")
            if cur_scene == "home":
                from .home_view import refresh_home_dashboard, sync_home_hero_pip
                # Cancella eventuali resize_job/refresh_job pendenti e ricalcola subito l'intera dashboard alla nuova larghezza esatta
                st_h = getattr(self, "_home_state", None)
                if isinstance(st_h, dict):
                    for jk in ("resize_job", "refresh_job"):
                        if st_h.get(jk) is not None:
                            try:
                                self.after_cancel(st_h[jk])
                            except Exception:
                                pass
                            st_h[jk] = None
                refresh_home_dashboard(self, force=False)
                if getattr(self, "_home_hero_pip_active", False):
                    sync_home_hero_pip(self)
            elif cur_scene == "categories":
                try:
                    self._render_categories_grid()
                except Exception:
                    pass
            elif cur_scene == "video":
                try:
                    self._last_video_canvas_sig = None
                    self._layout_video_canvas(force=True)
                except Exception:
                    pass
            try:
                self.update_idletasks()
            except Exception:
                pass
    except Exception:
        pass
    finally:
        end_now = time.monotonic()
        self._sidebar_toggle_guard_until = end_now + 0.42
        self._sidebar_toggle_cooldown_until = end_now + 0.14
        self._sidebar_toggle_busy = False


def _redesigned_refresh_nav_tab_styles(self):
    """Segmented control pulito per Seguiti / Preferiti nella sidebar + sync Top Bar."""
    cur = self.nav_var.get() if hasattr(self, "nav_var") else "Seguiti"
    btns = getattr(self, "_nav_tab_btns", None) or {}
    active_bg = ("#FFFFFF", "#231E38")
    active_hov = ("#F8FAFC", "#2B2545")
    idle_hov = ("#EAEFF6", "#1A1728")
    for name, btn in btns.items():
        try:
            if not btn.winfo_exists():
                continue
            if name in ("Multi-Live", "MultiLive"):
                continue
            is_sel = (name == cur) and not bool(getattr(self, "is_multiview", False))
            btn.configure(
                fg_color=active_bg if is_sel else "transparent",
                hover_color=active_hov if is_sel else idle_hov,
                text_color=THEME["text_main"] if is_sel else THEME["text_dim"],
            )
        except Exception:
            pass
    try:
        stl = getattr(self, "side_title_lbl", None)
        if stl is not None and stl.winfo_exists():
            stl.configure(text="Canali che segui" if cur == "Seguiti" else "Preferiti")
    except Exception:
        pass
    _sync_top_nav_styles(self)

def _apply_redesign_panel_widths(self):
    self._panel_resize_job = None
    try:
        if not self.winfo_exists():
            return
        w = int(self.winfo_width() or 0)
        if w < 600:
            return
        collapsed = bool(getattr(self, "_sidebar_collapsed", False))
        sb_w = int(REF_METRICS.get("sidebar_collapsed_w", 62)) if collapsed else int(REF_METRICS.get("sidebar_w", 248))
        scale = max(0.75, min(1.04, w / float(REF_METRICS["viewport_w"])))
        ch_w = max(260, min(355, int(round((REF_METRICS["chat_w"] + REF_METRICS["chat_right_margin"]) * scale))))
        if getattr(self, "left_sidebar", None) and self.left_sidebar.winfo_exists():
            if abs(int(self.left_sidebar.cget("width")) - sb_w) >= 2:
                self.left_sidebar.configure(width=sb_w)
        if getattr(self, "right_sidebar", None) and self.right_sidebar.winfo_exists():
            if abs(int(self.right_sidebar.cget("width")) - ch_w) >= 2:
                self.right_sidebar.configure(width=ch_w)
        # Adatta la larghezza della barra di ricerca nella Top Bar per evitare sovrapposizioni su schermi stretti
        sbox = getattr(self, "_search_box", None)
        if sbox is not None and sbox.winfo_exists():
            sw = max(210, min(460, w - 720))
            if abs(int(sbox.cget("width")) - sw) >= 6:
                sbox.configure(width=sw)
    except Exception:
        pass

def _on_redesign_resize(self, e=None):
    if e is not None and getattr(e, "widget", None) is not self:
        return
    try:
        w = int(self.winfo_width() or 0)
        h = int(self.winfo_height() or 0)
    except Exception:
        return
    if w < 200 or h < 150:
        return
    cur_sz = (w, h)
    mg_state = getattr(self, "_win32_max_wndproc_state", None)
    is_mg_frozen = isinstance(mg_state, dict) and bool(mg_state.get("frozen"))
    if cur_sz == getattr(self, "_last_redesign_win_size", None) and not is_mg_frozen:
        return
    self._last_redesign_win_size = cur_sz
    self._last_root_resize_ts = time.monotonic()
    # Applica subito la larghezza delle sidebar nello stesso passaggio di layout della finestra
    _apply_redesign_panel_widths(self)
    if is_mg_frozen:
        sched = getattr(self, "_win32_max_schedule_unfreeze", None)
        if callable(sched):
            sched(22)
        return
    if is_mg_frozen:
        sched = getattr(self, "_win32_max_schedule_unfreeze", None)
        if callable(sched):
            sched(22)
        return
    try:
        job = getattr(self, "_wp_refresh_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._wp_refresh_job = self.after(45, self._refresh_wallpaper_surfaces)
    except Exception:
        pass


def _install_win32_maximize_guard(self):
    """Motore Win32 di resize fluido ad alta frequenza (144-240Hz) e maximize/restore atomico.

    - Trascinamento bordi (`WM_SIZING` -> `WM_EXITSIZEMOVE`): cattura uno snapshot HBITMAP del client (~1ms),
      congela il client Tk (`WM_SETREDRAW(0)`) e trattiene `WM_SIZE` durante il drag: Windows ridisegna
      l'anteprima scalata in pura GDI `StretchBlt(COLORONCOLOR)` (~0.6ms/frame, 0 lag, 0 ridisegni asincroni).
      Al rilascio del bordo invia un singolo `WM_SIZE` a Tk, ricalcola il layout in modo sincrono e sblocca
      tutto in un singolo frame atomico (`RedrawWindow`).
    - Ingrandisci / Ripristina (`SC_MAXIMIZE` / `SC_RESTORE` / Aero Snap): stessa cattura HBITMAP +
      settle sincrono + sblocco in un frame atomico (zero scritte/pulsanti doppi, zero flash nero).
    """
    if not sys.platform.startswith("win") or getattr(self, "_win32_max_guard_installed", False):
        return
    try:
        import ctypes
        import ctypes.wintypes as wt

        outer_hwnd = int(_win_toplevel_hwnd(self) or 0)
        inner_hwnd = int(self.winfo_id() or 0)
        if not outer_hwnd or not inner_hwnd or outer_hwnd == inner_hwnd:
            return
        self._win32_max_guard_installed = True

        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        GWLP_WNDPROC = -4
        WM_SIZE = 0x0005
        WM_ACTIVATE = 0x0006
        WM_SETREDRAW = 0x000B
        WM_PAINT = 0x000F
        WM_ERASEBKGND = 0x0014
        WM_WINDOWPOSCHANGING = 0x0046
        WM_WINDOWPOSCHANGED = 0x0047
        WM_NCDESTROY = 0x0082
        WM_NCCALCSIZE = 0x0083
        WM_SYSCOMMAND = 0x0112
        WM_TIMER = 0x0113
        WM_SIZING = 0x0214
        WM_ENTERSIZEMOVE = 0x0231
        WM_EXITSIZEMOVE = 0x0232
        SC_MAXIMIZE = 0xF030
        SC_RESTORE = 0xF120
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        HWND_NOTOPMOST = ctypes.c_void_p(-2 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1)).value
        WS_EX_TOPMOST = 0x00000008
        WVR_REDRAW = 0x0300
        SRCCOPY = 0x00CC0020
        COLORONCOLOR = 3
        RDW_ATOMIC = 0x0585   # RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_FRAME | RDW_UPDATENOW
        SAFETY_TIMER_ID = 0x7711

        class _PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wt.HDC),
                ("fErase", wt.BOOL),
                ("rcPaint", wt.RECT),
                ("fRestore", wt.BOOL),
                ("fIncUpdate", wt.BOOL),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        class _WINDOWPOS(ctypes.Structure):
            _fields_ = [
                ("hwnd", wt.HWND),
                ("hwndInsertAfter", wt.HWND),
                ("x", ctypes.c_int),
                ("y", ctypes.c_int),
                ("cx", ctypes.c_int),
                ("cy", ctypes.c_int),
                ("flags", ctypes.c_uint),
            ]

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM)
        set_wl = u32.SetWindowLongPtrW if is_64 else u32.SetWindowLongW
        set_wl.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
        set_wl.restype = ctypes.c_void_p
        call_wp = u32.CallWindowProcW
        call_wp.argtypes = [ctypes.c_void_p, wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
        call_wp.restype = ctypes.c_ssize_t
        u32.GetDC.argtypes = [wt.HWND]
        u32.GetDC.restype = wt.HDC
        u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        u32.ReleaseDC.restype = ctypes.c_int
        u32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u32.GetClientRect.restype = wt.BOOL
        u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u32.GetWindowRect.restype = wt.BOOL
        u32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
        u32.ClientToScreen.restype = wt.BOOL
        u32.GetForegroundWindow.argtypes = []
        u32.GetForegroundWindow.restype = wt.HWND
        u32.GetSystemMetrics.argtypes = [ctypes.c_int]
        u32.GetSystemMetrics.restype = ctypes.c_int
        u32.PrintWindow.argtypes = [wt.HWND, wt.HDC, ctypes.c_uint]
        u32.PrintWindow.restype = wt.BOOL
        u32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(_PAINTSTRUCT)]
        u32.BeginPaint.restype = wt.HDC
        u32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(_PAINTSTRUCT)]
        u32.EndPaint.restype = wt.BOOL
        u32.InvalidateRect.argtypes = [wt.HWND, ctypes.c_void_p, wt.BOOL]
        u32.InvalidateRect.restype = wt.BOOL
        u32.UpdateWindow.argtypes = [wt.HWND]
        u32.UpdateWindow.restype = wt.BOOL
        u32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
        u32.FillRect.restype = ctypes.c_int
        u32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, ctypes.c_uint, ctypes.c_void_p]
        u32.SetTimer.restype = ctypes.c_size_t
        u32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
        u32.KillTimer.restype = wt.BOOL
        g32.CreateCompatibleDC.argtypes = [wt.HDC]
        g32.CreateCompatibleDC.restype = wt.HDC
        g32.DeleteDC.argtypes = [wt.HDC]
        g32.DeleteDC.restype = wt.BOOL
        g32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
        g32.CreateCompatibleBitmap.restype = wt.HBITMAP
        g32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        g32.SelectObject.restype = wt.HGDIOBJ
        g32.CreateSolidBrush.argtypes = [wt.COLORREF]
        g32.CreateSolidBrush.restype = wt.HBRUSH
        g32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
        g32.BitBlt.restype = wt.BOOL
        g32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
        g32.SetStretchBltMode.restype = ctypes.c_int
        g32.StretchBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.DWORD]
        g32.StretchBlt.restype = wt.BOOL

        def _compute_bg_colorref():
            try:
                hx = str(_state.tk_color(THEME["bg_page"]) or "#0A0B10").lstrip("#")
                if len(hx) == 6:
                    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
                    return (b << 16) | (g << 8) | r
            except Exception:
                pass
            return 0x100B0A

        state = {
            "outer_hwnd": outer_hwnd,
            "inner_hwnd": inner_hwnd,
            "frozen": False,
            "drag_resizing": False,
            "in_sizemove": False,
            "bg_colorref": _compute_bg_colorref(),
            "unfreeze_job": None,
            "last_size_type": None,
            "last_wh": None,
            "prev_proc": 0,
            "snap_dc": 0,
            "snap_bmp": 0,
            "snap_old": 0,
            "snap_w": 0,
            "snap_h": 0,
        }

        def _release_snapshot():
            dc = state["snap_dc"]
            bmp = state["snap_bmp"]
            old = state["snap_old"]
            state["snap_dc"] = 0
            state["snap_bmp"] = 0
            state["snap_old"] = 0
            state["snap_w"] = 0
            state["snap_h"] = 0
            if dc:
                if old:
                    g32.SelectObject(dc, old)
                g32.DeleteDC(dc)
            if bmp:
                g32.DeleteObject(bmp)

        def _capture_client_snapshot(hwnd):
            """Cattura pura Win32 GDI del client corrente (~1ms via BitBlt se interamente a schermo, fallback PrintWindow)."""
            _release_snapshot()
            rc = wt.RECT()
            if not u32.GetClientRect(hwnd, ctypes.byref(rc)):
                return False
            cw = int(rc.right - rc.left)
            ch = int(rc.bottom - rc.top)
            if cw < 32 or ch < 32:
                return False
            hdc_win = u32.GetDC(hwnd)
            hdc_scr = u32.GetDC(0)
            ref_dc = hdc_scr or hdc_win
            if not ref_dc:
                return False
            hdc_mem = g32.CreateCompatibleDC(ref_dc)
            hbmp = g32.CreateCompatibleBitmap(ref_dc, cw, ch)
            if not hdc_mem or not hbmp:
                if hdc_mem:
                    g32.DeleteDC(hdc_mem)
                if hbmp:
                    g32.DeleteObject(hbmp)
                if hdc_scr:
                    u32.ReleaseDC(0, hdc_scr)
                if hdc_win:
                    u32.ReleaseDC(hwnd, hdc_win)
                return False
            old = g32.SelectObject(hdc_mem, hbmp)
            ok = False
            pt = wt.POINT(0, 0)
            if hdc_scr and u32.ClientToScreen(hwnd, ctypes.byref(pt)):
                sx, sy = int(pt.x), int(pt.y)
                ok = bool(g32.BitBlt(hdc_mem, 0, 0, cw, ch, hdc_scr, sx, sy, SRCCOPY))
            if not ok and hdc_win:
                ok = bool(g32.BitBlt(hdc_mem, 0, 0, cw, ch, hdc_win, 0, 0, SRCCOPY))
            if hdc_scr:
                u32.ReleaseDC(0, hdc_scr)
            if hdc_win:
                u32.ReleaseDC(hwnd, hdc_win)
            if not ok:
                g32.SelectObject(hdc_mem, old)
                g32.DeleteDC(hdc_mem)
                g32.DeleteObject(hbmp)
                return False
            state["snap_dc"] = hdc_mem
            state["snap_bmp"] = hbmp
            state["snap_old"] = old
            state["snap_w"] = cw
            state["snap_h"] = ch
            return True

        def _paint_snapshot_to_dc(hwnd, hdc):
            rc = wt.RECT()
            if not u32.GetClientRect(hwnd, ctypes.byref(rc)):
                return
            cw = int(rc.right - rc.left)
            ch = int(rc.bottom - rc.top)
            if cw <= 0 or ch <= 0:
                return
            sdc = state["snap_dc"]
            sw = state["snap_w"]
            sh = state["snap_h"]
            if sdc and sw > 0 and sh > 0:
                g32.SetStretchBltMode(hdc, COLORONCOLOR)
                g32.StretchBlt(hdc, 0, 0, cw, ch, sdc, 0, 0, sw, sh, SRCCOPY)
            else:
                br = g32.CreateSolidBrush(state["bg_colorref"])
                if br:
                    u32.FillRect(hdc, ctypes.byref(rc), br)
                    g32.DeleteObject(br)

        def _finish_freeze():
            state["unfreeze_job"] = None
            state["bg_colorref"] = _compute_bg_colorref()
            try:
                u32.KillTimer(outer_hwnd, SAFETY_TIMER_ID)
            except Exception:
                pass
            if state["drag_resizing"]:
                return
            if not state["frozen"]:
                self._resize_freeze_active = False
                _release_snapshot()
                return
            try:
                if self.winfo_exists():
                    try:
                        if hasattr(self, "_hide_vod_hover_hud"):
                            self._hide_vod_hover_hud()
                        if hasattr(self, "_dismiss_all_tooltips"):
                            self._dismiss_all_tooltips()
                    except Exception:
                        pass
                    try:
                        self.update_idletasks()
                    except Exception:
                        pass
                    try:
                        _apply_redesign_panel_widths(self)
                    except Exception:
                        pass
                    try:
                        wp_job = getattr(self, "_wp_refresh_job", None)
                        if wp_job is not None:
                            self.after_cancel(wp_job)
                            self._wp_refresh_job = None
                    except Exception:
                        pass
                    if getattr(self, "_center_scene", "") == "home":
                        try:
                            from .home_view import refresh_home_dashboard
                            hst = getattr(self, "_home_state", None)
                            if isinstance(hst, dict) and hst.get("resize_job") is not None:
                                try:
                                    self.after_cancel(hst["resize_job"])
                                except Exception:
                                    pass
                                hst["resize_job"] = None
                            sc = getattr(self, "_home_scroll_cnv", None)
                            wid = getattr(self, "_home_win_id", None)
                            if sc is not None and wid is not None and sc.winfo_exists():
                                sw = max(320, int(sc.winfo_width() or 0))
                                sc.itemconfigure(wid, width=sw)
                            refresh_home_dashboard(self, force=False)
                        except Exception:
                            pass
                    elif getattr(self, "_center_scene", "") == "video":
                        try:
                            self._layout_video_canvas(force=True)
                        except Exception:
                            pass
                    try:
                        self._refresh_wallpaper_surfaces()
                    except Exception:
                        pass
                    try:
                        settle_layout(self)
                    except Exception:
                        try:
                            self.update_idletasks()
                        except Exception:
                            pass
            finally:
                state["frozen"] = False
                self._resize_freeze_active = False
                _release_snapshot()
                try:
                    u32.SendMessageW(inner_hwnd, WM_SETREDRAW, 1, 0)
                except Exception:
                    pass
                try:
                    u32.RedrawWindow(outer_hwnd, None, None, RDW_ATOMIC)
                except Exception:
                    pass

        def _schedule_unfreeze(delay_ms=18):
            if state["drag_resizing"]:
                return
            self._resize_freeze_active = bool(state["frozen"])
            if state["unfreeze_job"] is not None:
                try:
                    self.after_cancel(state["unfreeze_job"])
                except Exception:
                    pass
            try:
                state["unfreeze_job"] = self.after(delay_ms, _finish_freeze)
            except Exception:
                _finish_freeze()

        def _wndproc(hwnd, msg, wParam, lParam):
            # ATTENZIONE: MAI chiamare metodi Tkinter/Tcl qui dentro (WndProc gira dentro DispatchMessageW)!
            prev = state["prev_proc"]
            if msg == WM_NCDESTROY:
                try:
                    u32.KillTimer(hwnd, SAFETY_TIMER_ID)
                except Exception:
                    pass
                _release_snapshot()
                try:
                    if prev:
                        set_wl(hwnd, GWLP_WNDPROC, prev)
                except Exception:
                    pass
                return call_wp(prev, hwnd, msg, wParam, lParam) if prev else 0

            if msg == WM_TIMER and int(wParam) == SAFETY_TIMER_ID:
                u32.KillTimer(hwnd, SAFETY_TIMER_ID)
                if state["frozen"] and not state["drag_resizing"]:
                    state["frozen"] = False
                    self._resize_freeze_active = False
                    _release_snapshot()
                    u32.SendMessageW(inner_hwnd, WM_SETREDRAW, 1, 0)
                    u32.RedrawWindow(hwnd, None, None, RDW_ATOMIC)
                return 0

            if msg == WM_ACTIVATE:
                # Quando un'altra app prende il focus (WA_INACTIVE) e Twixy NON e' in PiP:
                # se per qualsiasi motivo WS_EX_TOPMOST e' rimasto agganciato, rimuovilo subito con HWND_NOTOPMOST
                # cosi' l'app cliccata dalla Taskbar va sempre in primo piano!
                if (int(wParam) & 0xFFFF) == 0 and not getattr(self, "is_pip", False):
                    ex_cur = int(u32.GetWindowLongW(hwnd, -20) or 0)
                    if ex_cur & WS_EX_TOPMOST:
                        u32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
                        other_hwnd = int(lParam or 0)
                        if other_hwnd and other_hwnd != hwnd:
                            u32.SetWindowPos(hwnd, other_hwnd, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
                return call_wp(prev, hwnd, msg, wParam, lParam)

            if msg == WM_ENTERSIZEMOVE:
                state["in_sizemove"] = True
                return call_wp(prev, hwnd, msg, wParam, lParam)

            if msg == WM_SIZING:
                if not state["drag_resizing"] and not getattr(self, "is_pip", False):
                    _capture_client_snapshot(hwnd)
                    state["drag_resizing"] = True
                    state["frozen"] = True
                    self._resize_freeze_active = True
                    u32.KillTimer(hwnd, SAFETY_TIMER_ID)
                    u32.SendMessageW(inner_hwnd, WM_SETREDRAW, 0, 0)
                    u32.InvalidateRect(hwnd, None, False)
                return call_wp(prev, hwnd, msg, wParam, lParam)

            if msg == WM_EXITSIZEMOVE:
                state["in_sizemove"] = False
                res = call_wp(prev, hwnd, msg, wParam, lParam)
                if state["drag_resizing"]:
                    state["drag_resizing"] = False
                    rc_c = wt.RECT()
                    rc_w = wt.RECT()
                    fw, fh = 0, 0
                    if u32.GetClientRect(hwnd, ctypes.byref(rc_c)) and u32.GetWindowRect(hwnd, ctypes.byref(rc_w)):
                        fw = int(rc_c.right - rc_c.left)
                        fh = int(rc_c.bottom - rc_c.top)
                        wx, wy = int(rc_w.left), int(rc_w.top)
                        ww = int(rc_w.right - rc_w.left)
                        wh = int(rc_w.bottom - rc_w.top)
                    if fw > 0 and fh > 0 and (fw != state["snap_w"] or fh != state["snap_h"]):
                        state["last_wh"] = (ww, wh)
                        # Invia UN SOLO WM_WINDOWPOSCHANGED finale a Tk mentre lo snapshot resta visibile -> 1 solo settle atomico!
                        wpos = _WINDOWPOS(hwnd=hwnd, hwndInsertAfter=0, x=wx, y=wy, cx=ww, cy=wh, flags=SWP_NOZORDER | SWP_NOACTIVATE)
                        call_wp(prev, hwnd, WM_WINDOWPOSCHANGED, 0, ctypes.addressof(wpos))
                        u32.SetTimer(hwnd, SAFETY_TIMER_ID, 120, None)
                    else:
                        # Rilasciato senza cambiare dimensione: ripristina immediatamente senza toccare Tk
                        state["frozen"] = False
                        self._resize_freeze_active = False
                        _release_snapshot()
                        u32.SendMessageW(inner_hwnd, WM_SETREDRAW, 1, 0)
                        u32.RedrawWindow(hwnd, None, None, RDW_ATOMIC)
                return res

            if msg == WM_SYSCOMMAND:
                cmd = int(wParam) & 0xFFF0
                if cmd in (SC_MAXIMIZE, SC_RESTORE):
                    if not state["frozen"] and not getattr(self, "is_pip", False):
                        _capture_client_snapshot(hwnd)
                        state["frozen"] = True
                        self._resize_freeze_active = True
                        u32.SendMessageW(inner_hwnd, WM_SETREDRAW, 0, 0)
                        u32.SetTimer(hwnd, SAFETY_TIMER_ID, 120, None)
                return call_wp(prev, hwnd, msg, wParam, lParam)

            if msg == WM_WINDOWPOSCHANGING:
                if lParam and not getattr(self, "is_pip", False):
                    wp = _WINDOWPOS.from_address(int(lParam))
                    if not (wp.flags & SWP_NOSIZE) and wp.cx > 80 and wp.cy > 80:
                        prev_wh = state["last_wh"]
                        if prev_wh is None:
                            rc_cur = wt.RECT()
                            if u32.GetWindowRect(hwnd, ctypes.byref(rc_cur)):
                                prev_wh = (int(rc_cur.right - rc_cur.left), int(rc_cur.bottom - rc_cur.top))
                                state["last_wh"] = prev_wh
                        if prev_wh is not None and (abs(int(wp.cx) - prev_wh[0]) >= 2 or abs(int(wp.cy) - prev_wh[1]) >= 2):
                            if state["in_sizemove"]:
                                if not state["drag_resizing"]:
                                    _capture_client_snapshot(hwnd)
                                    state["drag_resizing"] = True
                                    state["frozen"] = True
                                    self._resize_freeze_active = True
                                    u32.KillTimer(hwnd, SAFETY_TIMER_ID)
                                    u32.SendMessageW(inner_hwnd, WM_SETREDRAW, 0, 0)
                            elif not state["frozen"] and (abs(int(wp.cx) - prev_wh[0]) >= 8 or abs(int(wp.cy) - prev_wh[1]) >= 8):
                                _capture_client_snapshot(hwnd)
                                state["frozen"] = True
                                self._resize_freeze_active = True
                                u32.SendMessageW(inner_hwnd, WM_SETREDRAW, 0, 0)
                                u32.SetTimer(hwnd, SAFETY_TIMER_ID, 120, None)
                return call_wp(prev, hwnd, msg, wParam, lParam)

            if msg == WM_WINDOWPOSCHANGED:
                if state["drag_resizing"]:
                    # Tk gestisce il resize dentro WM_WINDOWPOSCHANGED: trattenendolo durante il drag
                    # Tk/CTk fa ZERO lavoro e la finestra scala in pura GDI StretchBlt (~0.6ms, 144-240Hz)!
                    u32.InvalidateRect(hwnd, None, False)
                    u32.UpdateWindow(hwnd)
                    return 0
                if lParam:
                    wp = _WINDOWPOS.from_address(int(lParam))
                    if not (wp.flags & SWP_NOSIZE) and wp.cx > 80 and wp.cy > 80:
                        state["last_wh"] = (int(wp.cx), int(wp.cy))
                return call_wp(prev, hwnd, msg, wParam, lParam)

            if msg == WM_NCCALCSIZE:
                res = call_wp(prev, hwnd, msg, wParam, lParam)
                if wParam and (state["frozen"] or state["drag_resizing"]):
                    return res | WVR_REDRAW
                return res

            if msg == WM_ERASEBKGND:
                if state["frozen"] or state["drag_resizing"]:
                    if state["snap_dc"]:
                        return 1
                    rc = wt.RECT()
                    if u32.GetClientRect(hwnd, ctypes.byref(rc)):
                        br = g32.CreateSolidBrush(state["bg_colorref"])
                        if br:
                            u32.FillRect(wt.HDC(wParam), ctypes.byref(rc), br)
                            g32.DeleteObject(br)
                            return 1
                return call_wp(prev, hwnd, msg, wParam, lParam)

            if msg == WM_PAINT:
                if state["frozen"] or state["drag_resizing"]:
                    ps = _PAINTSTRUCT()
                    hdc = u32.BeginPaint(hwnd, ctypes.byref(ps))
                    if hdc:
                        _paint_snapshot_to_dc(hwnd, hdc)
                        u32.EndPaint(hwnd, ctypes.byref(ps))
                    return 0
                return call_wp(prev, hwnd, msg, wParam, lParam)

            if msg == WM_SIZE:
                if state["drag_resizing"]:
                    u32.InvalidateRect(hwnd, None, False)
                    u32.UpdateWindow(hwnd)
                    return 0
                return call_wp(prev, hwnd, msg, wParam, lParam)

            return call_wp(prev, hwnd, msg, wParam, lParam)

        cb = WNDPROC(_wndproc)
        cb_ptr = ctypes.cast(cb, ctypes.c_void_p).value
        prev_proc = set_wl(outer_hwnd, GWLP_WNDPROC, cb_ptr)
        if prev_proc:
            state["prev_proc"] = prev_proc
            self._win32_max_wndproc_cb = cb
            self._win32_max_wndproc_state = state
            self._win32_max_schedule_unfreeze = _schedule_unfreeze
    except Exception:
        pass


def _strip_text_configure(btn):
    """Impedisce a xtra_gui_core di rimettere testo lungo sui bottoni solo-icona."""
    orig_cfg = btn.configure

    def _cfg(require_redraw=False, **kw):
        kw.pop("text", None)
        return orig_cfg(require_redraw=require_redraw, **kw)

    btn.configure = _cfg
    return btn

def _build_single_row_controls(self):
    """Barra controlli player su DUE righe.

    Riga 1: badge LIVE/INDIETRO, indietro 10s, pausa, avanti 30s, timeline, timer, volume.
    Riga 2: chat, teatro, multilive, PiP, clip (a sinistra) e qualita', schermo intero (a destra).
    """
    wrap = ctk.CTkFrame(self.deck, fg_color="transparent")
    wrap.pack(fill="both", expand=True, padx=10, pady=6)
    top = ctk.CTkFrame(wrap, fg_color="transparent")
    top.pack(side="top", fill="x")
    bottom = ctk.CTkFrame(wrap, fg_color="transparent")
    bottom.pack(side="top", fill="x", pady=(4, 0))
    self.deck_ctrl_row = top
    self.deck_ctrl_row2 = bottom

    def _icon_btn(parent, icon, cmd, tip, w=32, fg=None, bd=None):
        b = ctk.CTkButton(
            parent, text="", image=icon, width=w, height=30, corner_radius=8,
            fg_color=fg or THEME["bg_card"], hover_color=THEME["bg_btn_sec_alt"], text_color=THEME["text_main"],
            border_width=0, border_color=bd or THEME["border"], command=cmd,
        )
        self._bind_tooltip(b, tip)
        return _strip_text_configure(b)

    # ------------------------------------------------------------------ RIGA 1
    # Badge LIVE / INDIETRO / VOD compatto e pulito
    self.badge_live_lbl = ctk.CTkLabel(
        top, text="LIVE", fg_color=THEME["live_red"], text_color="#FFFFFF",
        width=56, height=24, corner_radius=6, anchor="center", font=ctk.CTkFont("Segoe UI Semibold", 10)
    )
    self.badge_live_lbl.pack(side="left", padx=(0, 6))
    self.badge_live_lbl.bind("<Button-1>", lambda _e: self._on_live_badge_click())
    self.badge_live_lbl.bind("<Enter>", lambda e: self._show_behind_live_tooltip(e))
    self.badge_live_lbl.bind("<Motion>", lambda e: self._show_behind_live_tooltip(e))
    self.badge_live_lbl.bind("<Leave>", lambda _e: self._hide_behind_live_tooltip())

    self._hidden_viewers_holder = getattr(self, "_hidden_viewers_holder", None)
    self.viewers_pill = ctk.CTkLabel(
        top, text=" 0", image=self._icon_user_accent, compound="left",
        fg_color=THEME["bg_btn_sec"], text_color=THEME["text_main"],
        width=54, height=24, corner_radius=6, font=ctk.CTkFont("Segoe UI Semibold", 10)
    )

    self.seek_back_btn = _icon_btn(top, self._icon_skip_back, lambda: self.seek_relative(-10), "Indietro 10s", w=30)
    self.play_btn = _icon_btn(
        top, self._icon_pause, self.toggle_pause, "Pausa / Riprendi", w=32,
        fg=THEME["bg_btn_sec"],
    )
    self.seek_fwd_btn = _icon_btn(top, self._icon_skip_fwd, lambda: self.seek_relative(30), "Avanti 30s", w=30)
    self.open_live_vod_btn = ctk.CTkButton(
        top, text="Apri VOD", width=76, height=28, corner_radius=7,
        fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_btn_sec_alt"], text_color=THEME["text_main"],
        border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11),
        command=self._open_current_live_vod,
    )
    self._bind_tooltip(self.open_live_vod_btn, "Apri il VOD di questa live dall'inizio")
    self.play_btn.pack(side="left", padx=(0, 4))
    self.open_live_vod_btn.pack(side="left", padx=(0, 8))

    # Volume pulito senza bordo esterno ridondante
    vol_box = ctk.CTkFrame(
        top, fg_color="transparent", corner_radius=8, height=28, border_width=0
    )
    vol_box.pack(side="right", padx=(2, 0))
    self.deck_vol_box = vol_box
    self.vol_slider = ctk.CTkSlider(
        vol_box, from_=0, to=100, width=84, height=13,
        fg_color=THEME["bg_btn_sec_alt"], progress_color=THEME["text_main"],
        button_color=THEME["text_main"], button_hover_color=THEME["accent"],
        command=self.on_volume_change
    )
    self.vol_pct_lbl = ctk.CTkLabel(
        vol_box, text=f" {self.config_data.get('volume', 80)}%",
        image=self._icon_volume, compound="left", width=30,
        font=ctk.CTkFont("Segoe UI", 10), text_color=THEME["text_dim"]
    )
    self.vol_pct_lbl.pack(side="left", padx=(4, 2), pady=2)
    self.vol_slider.set(self.config_data.get("volume", 80))
    self.vol_slider.pack(side="left", padx=(0, 4), pady=2)

    self.time_lbl = ctk.CTkLabel(
        top, text="00:00:00", width=92, anchor="center",
        font=ctk.CTkFont("Segoe UI", 11), text_color=THEME["text_dim"]
    )
    self.time_lbl.pack(side="right", padx=(4, 4))

    self.seek_slider = ctk.CTkSlider(
        top, from_=0, to=1000, number_of_steps=1000, height=14,
        fg_color=("#CBD5E1", "#202634"), progress_color=THEME["accent"],
        button_color=("#111827", "#ECEEF4"), button_hover_color=("#6E56CF", "#FFFFFF"),
        command=self.on_seek_drag
    )
    self.seek_slider.set(0)
    self.seek_slider.pack(side="left", fill="x", expand=True, padx=(0, 4))
    self.seek_slider.bind("<ButtonPress-1>", self._on_seek_press)
    self.seek_slider.bind("<ButtonRelease-1>", self.on_seek_release)

    # ------------------------------------------------------------------ RIGA 2 (flat ghost controls)
    self.deck_chat_btn = _icon_btn(bottom, self._icon_chat, self.toggle_chat, "Mostra / Nascondi Chat", w=36)
    self.deck_theater_btn = _icon_btn(bottom, self._icon_theater, self.toggle_theater_mode, "Modalità Teatro", w=36)
    self.deck_multiview_btn = _icon_btn(
        bottom, self._icon_multiview_idle, self.toggle_multiview_mode, "MultiLive (fino a 4 live)", w=36
    )
    self.deck_pip_btn = _icon_btn(bottom, self._icon_pip, self.toggle_pip_mode, "Picture-in-Picture (PiP)", w=36)

    self.clip_btn = ctk.CTkButton(
        bottom, text="Clip", image=self._icon_clip, compound="left",
        width=68, height=30, corner_radius=8,
        fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_btn_sec_alt"], text_color=THEME["text_main"],
        border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11), command=self.open_clip_dialog
    )
    self._bind_tooltip(self.clip_btn, "Crea Clip (ultimi 30s o fino a 2+ minuti)")

    from .watch_party import _build_watch_party_icon
    self._icon_watch_party = _build_watch_party_icon(size=(17, 14), force_white=False)
    self._icon_watch_party_white = _build_watch_party_icon(size=(17, 14), force_white=True)
    self.watch_party_btn = ctk.CTkButton(
        bottom,
        text="Watch Party",
        image=self._icon_watch_party,
        compound="left",
        width=108,
        height=30,
        corner_radius=8,
        fg_color=THEME["bg_btn_sec"],
        hover_color=THEME["bg_btn_sec_alt"],
        text_color=THEME["text_main"],
        border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11),
        command=self.toggle_watch_party,
    )
    self._bind_tooltip(
        self.watch_party_btn,
        "Watch Party — Guarda insieme a un amico (stanza condivisa con codice, pausa condivisa e chat privata)",
    )

    self.quality_var = ctk.StringVar(value="1080p60 (Source)")
    self._cached_quality_str = "1080p60 (Source)"
    try:
        def _sync_cached_quality_var(*_a):
            try:
                self._cached_quality_str = str(self.quality_var.get() or "")
            except Exception:
                pass

        self.quality_var.trace_add("write", _sync_cached_quality_var)
    except Exception:
        pass
    self.quality_menu = ctk.CTkOptionMenu(
        bottom, variable=self.quality_var, width=132, height=30, corner_radius=8,
        fg_color=THEME["bg_btn_sec"], button_color=THEME["bg_btn_sec"],
        button_hover_color=THEME["bg_btn_sec_alt"], text_color=THEME["text_main"],
        dropdown_fg_color=THEME["bg_card"], dropdown_hover_color=THEME["bg_card_hover"],
        font=ctk.CTkFont("Segoe UI Semibold", 11), dynamic_resizing=False,
        values=["1080p60 (Source)"], command=self.on_quality_changed
    )
    self._bind_tooltip(self.quality_menu, "Qualità stream")

    self.deck_fs_btn = _icon_btn(bottom, self._icon_fullscreen, self.toggle_fullscreen, "Schermo Intero", w=36)

    self.deck_chat_btn.pack(side="left", padx=(0, 4))
    self.deck_theater_btn.pack(side="left", padx=(0, 4))
    self.deck_multiview_btn.pack(side="left", padx=(0, 4))
    self.deck_pip_btn.pack(side="left", padx=(0, 6))
    self.clip_btn.pack(side="left", padx=(0, 6))
    self.watch_party_btn.pack(side="left", padx=(0, 6))

    from .saved_vods import _build_bookmark_icon, toggle_save_current_vod
    from .gaming_mode import GAMING_MODE_TIP_OFF
    self._icon_bookmark_idle = _build_bookmark_icon(active=False)
    self._icon_gamepad = _build_gamepad_icon(size=(18, 14), force_white=False)
    self._icon_gamepad_white = _build_gamepad_icon(size=(18, 14), force_white=True)

    self.gaming_mode_btn = ctk.CTkButton(
        bottom,
        text="Gaming",
        image=self._icon_gamepad,
        compound="left",
        width=92,
        height=30,
        corner_radius=8,
        fg_color=THEME["bg_btn_sec"],
        hover_color=THEME["bg_btn_sec_alt"],
        text_color=THEME["text_main"],
        border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11),
        command=self.toggle_gaming_mode,
    )
    self._bind_tooltip(self.gaming_mode_btn, GAMING_MODE_TIP_OFF)

    self.save_vod_btn = _icon_btn(
        bottom, self._icon_bookmark_idle, lambda: toggle_save_current_vod(self),
        "Salva live / VOD in 'VOD Salvati' (da riprendere)", w=36
    )

    self._icon_share_vod = _build_share_vod_icon(size=(15, 15))
    self._icon_share_check = _build_share_check_icon(size=(15, 15))
    self._share_vod_copied_active = False
    self._share_vod_restore_job = None
    self.share_vod_btn = _icon_btn(
        bottom, self._icon_share_vod, lambda: _share_current_vod_link(self),
        lambda: (
            "Testo copiato."
            if getattr(self, "_share_vod_copied_active", False)
            else ("Condividi Vod" if getattr(self, "is_playing_vod", False) else "Condividi Live")
        ),
        w=36,
    )

    self.deck_fs_btn.pack(side="right", padx=(2, 0))
    self.quality_menu.pack(side="right", padx=(6, 0))
    self.gaming_mode_btn.pack(side="right", padx=(6, 0))
    self.save_vod_btn.pack(side="right", padx=(6, 0))
    self.share_vod_btn.pack(side="right", padx=(6, 0))

    # Pulizia vecchi placeholder per compatibilita'
    for _i in range(1, 7):
        setattr(self, f"deck_sp{_i}", None)

    # Contenitore nascosto per widget richiesti dal core ma non mostrati (badge Ads/Proxy, Drops, meta)
    self._hidden_ctrl_holder = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
    self.shield_badge = ctk.CTkLabel(
        self._hidden_ctrl_holder, text=" 0 Ads • Ready", image=self._icon_shield, compound="left",
        fg_color=("#D1FAE5", "#132A20"), text_color=_state.core.C_GREEN,
        corner_radius=8, font=ctk.CTkFont("Segoe UI", 11, "bold"), padx=8, pady=4
    )
    self.shield_badge.pack(side="left")
    self.drops_live_badge = ctk.CTkButton(
        self._hidden_ctrl_holder, text=" Drops Attivi", image=self._icon_gift, compound="left",
        height=26, corner_radius=8, fg_color=("#E0F2FE", "#102A43"),
        text_color=("#0369A1", "#38BDF8"), border_width=1, border_color=_state.core.C_CYAN,
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=lambda: self.open_drops_dialog(highlight_active=True)
    )
    self.stream_meta_lbl = ctk.CTkLabel(self._hidden_ctrl_holder, text="", font=ctk.CTkFont("Segoe UI", 11))
    self._player_menu_visible = False

def _compute_inapp_drawer_rect(self):
    ws = getattr(self, "workspace", None)
    drawer = getattr(self, "inapp_drawer", None)
    if ws is None or drawer is None or not ws.winfo_exists() or not drawer.winfo_exists():
        return None
    ws_w = int(ws.winfo_width() or 0)
    ws_h = int(ws.winfo_height() or 0)
    if ws_w < 200 or ws_h < 150:
        return None
    sc = float(drawer._get_widget_scaling()) if hasattr(drawer, "_get_widget_scaling") else 1.0
    sc = max(0.5, sc)
    drawer._twixy_drawer_sc = sc
    ws_w_dp = int(round(ws_w / sc))
    ws_h_dp = int(round(ws_h / sc))
    max_dw_dp = 680 if getattr(self, "_inapp_active_tab", "") == "Drop" else 540
    dw_dp = min(max_dw_dp, max(360 if max_dw_dp > 540 else 260, ws_w_dp - 24))
    dw_dp = min(dw_dp, max(220, ws_w_dp - 12))
    dw = int(round(dw_dp * sc))
    dh = ws_h
    tx = int(ws.winfo_rootx() or 0) + ws_w - dw
    ty = int(ws.winfo_rooty() or 0)
    return (tx, ty, dw, dh, dw_dp, ws_h_dp)


def _sync_inapp_drawer_size(self, dw_dp, ws_h_dp):
    drawer = getattr(self, "inapp_drawer", None)
    if drawer is None or not drawer.winfo_exists():
        return
    if not getattr(drawer, "_twixy_prop_locked", False):
        drawer._twixy_prop_locked = True
        try:
            drawer.pack_propagate(False)
            drawer.grid_propagate(False)
        except Exception:
            pass
    target_dp = (dw_dp, ws_h_dp)
    if getattr(drawer, "_twixy_drawer_size_dp", None) != target_dp:
        drawer._twixy_drawer_size_dp = target_dp
        drawer.configure(width=dw_dp, height=ws_h_dp)


def _position_inapp_drawer(self, offset_x=0):
    try:
        rect = _compute_inapp_drawer_rect(self)
        if not rect:
            return
        tx, ty, dw, dh, dw_dp, ws_h_dp = rect
        _sync_inapp_drawer_size(self, dw_dp, ws_h_dp)
        win = getattr(self, "_inapp_drawer_win", None)
        if win is not None and win.winfo_exists():
            win._twixy_slide_rect = (tx, ty, dw, dh)
            try:
                win.configure(bg=_state.tk_color(_state.core.C_BG_SIDEBAR))
            except Exception:
                pass
            if getattr(self, "_inapp_drawer_animating", False):
                return
            win.geometry(f"{dw}x{dh}+{tx + int(round(offset_x))}+{ty}")
            if getattr(self, "_inapp_menu_open", False):
                win._twixy_closing = False
                if str(win.state()) == "withdrawn":
                    win.deiconify()
                tk.Misc.lift(win)
                if sys.platform.startswith("win"):
                    try:
                        import ctypes
                        whw = _win_toplevel_hwnd(win)
                        if whw:
                            u32 = ctypes.windll.user32
                            u32.SetWindowRgn(whw, 0, True)
                            u32.SetLayeredWindowAttributes(whw, 0, 255, 2)
                            u32.SetWindowPos(whw, 0, tx + int(round(offset_x)), ty, dw, dh, 0x0004 | 0x0010)
                    except Exception:
                        pass
                else:
                    try:
                        win.attributes("-alpha", 1.0)
                    except Exception:
                        pass
            return
        drawer = getattr(self, "inapp_drawer", None)
        if drawer is None or not drawer.winfo_exists():
            return
        sc = float(getattr(drawer, "_twixy_drawer_sc", 1.0) or 1.0)
        x_dp = int(round(offset_x / sc))
        if drawer.winfo_manager() == "place":
            drawer.place_configure(relx=1.0, rely=0.0, anchor="ne", x=x_dp)
        else:
            drawer.place(relx=1.0, rely=0.0, anchor="ne", x=x_dp)
        drawer.lift()
    except Exception:
        pass


def _slide_inapp_drawer(self, offset_x=0):
    """Compatibilita': aggiorna X del drawer se non ospitato in Layered Toplevel."""
    try:
        win = getattr(self, "_inapp_drawer_win", None)
        if win is not None and win.winfo_exists():
            rect = getattr(win, "_twixy_slide_rect", None)
            if rect:
                tx, ty, dw, dh = rect
                win.geometry(f"{dw}x{dh}+{tx + int(round(offset_x))}+{ty}")
            return
        drawer = getattr(self, "inapp_drawer", None)
        if drawer is None or not drawer.winfo_exists():
            return
        sc = float(getattr(drawer, "_twixy_drawer_sc", 1.0) or 1.0)
        drawer.place_configure(x=int(round(offset_x / sc)))
    except Exception:
        pass


def _flush_inapp_deferred_ui(self):
    pending = list(getattr(self, "_inapp_anim_deferred_fns", None) or [])
    self._inapp_anim_deferred_fns = []
    for fn in pending:
        try:
            fn()
        except Exception:
            pass


def _find_widget_with_text(root, needle):
    try:
        for w in root.winfo_children():
            try:
                if hasattr(w, "cget"):
                    for opt in ("text", "values"):
                        try:
                            val = w.cget(opt)
                            if needle in str(val):
                                return w
                        except Exception:
                            pass
            except Exception:
                pass
            found = _find_widget_with_text(w, needle)
            if found is not None:
                return found
    except Exception:
        pass
    return None


def _sync_settings_delay_widgets(self, delay_ms):
    """Aggiorna subito slider ed etichetta 'Buffer / Delay Live' se la tab Impostazioni e' aperta."""
    try:
        body = getattr(self, "_inapp_body", None)
        if body is None or not body.winfo_exists():
            return
        title_lbl = _find_widget_with_text(body, "Buffer / Delay Live")
        if title_lbl is None or not title_lbl.winfo_exists():
            return
        row_hdr = title_lbl.master
        box = row_hdr.master if row_hdr is not None else None
        if box is None or not box.winfo_exists():
            return
        d_val = max(150, min(1500, int(delay_ms or 1500)))
        # Aggiorna lo slider (invocando anche il suo command se presente cosi' l'etichetta si aggiorna col formato nativo)
        slider_w = None
        for ch in box.winfo_children():
            for sub in ch.winfo_children():
                if isinstance(sub, ctk.CTkSlider):
                    slider_w = sub
                    break
            if slider_w is not None:
                break
        if slider_w is not None and slider_w.winfo_exists():
            # Aggiorna solo visivamente lo slider: NON invocare _command (che lancerebbe un _play_url parallelo in gara con start_live_stream!)
            slider_w.set(float(d_val))
        # Aggiorna l'etichetta destra di 'Buffer / Delay Live' col formato nativo
        if row_hdr is not None and row_hdr.winfo_exists():
            for sib in row_hdr.winfo_children():
                if sib is not title_lbl and isinstance(sib, ctk.CTkLabel):
                    if d_val <= 150:
                        txt = f"{d_val} ms (Minimo Estremo)"
                    elif d_val >= 1500:
                        txt = f"{d_val} ms (Default • Stabile)"
                    elif d_val >= 900:
                        txt = f"{d_val} ms (Ridotto)"
                    elif d_val >= 500:
                        txt = f"{d_val} ms (Basso)"
                    else:
                        txt = f"{d_val} ms (Minimo Estremo)"
                    try:
                        sib.configure(text=txt)
                    except Exception:
                        pass
                    break
    except Exception:
        pass


def _apply_turbo_zero_delay_state(self, level_or_enabled, restart_live=False):
    if isinstance(level_or_enabled, bool):
        lvl = 1 if level_or_enabled else 0
    else:
        try:
            lvl = max(0, min(2, int(level_or_enabled or 0)))
        except Exception:
            lvl = 0
    en = lvl >= 1
    cfg = getattr(self, "config_data", None)
    if not isinstance(cfg, dict):
        cfg = {}
        self.config_data = cfg

    if "turbo_zero_delay_level" in cfg:
        prev_lvl = max(0, min(2, int(cfg.get("turbo_zero_delay_level") or 0)))
    else:
        prev_lvl = 1 if bool(cfg.get("turbo_zero_delay", False)) else 0

    if lvl == prev_lvl and restart_live and getattr(self, "_turbo_restart_job", None) is None:
        return

    prev_en = prev_lvl >= 1
    cfg["turbo_zero_delay"] = en
    cfg["turbo_zero_delay_level"] = lvl
    self._turbo_speed_boosted = False
    self._turbo_switch_seq = int(getattr(self, "_turbo_switch_seq", 0) or 0) + 1
    cur_seq = self._turbo_switch_seq
    self._turbo_switch_guard_until = time.monotonic() + 4.5

    for attr_job in ("_turbo_restart_job", "_turbo_play_job"):
        old_j = getattr(self, attr_job, None)
        if old_j is not None:
            try:
                self.after_cancel(old_j)
            except Exception:
                pass
            setattr(self, attr_job, None)

    if en:
        if not prev_en:
            cfg.setdefault("_turbo_prev_engine", str(cfg.get("player_engine") or "VLC (LibVLC)"))
            cfg.setdefault("_turbo_prev_mode", str(cfg.get("stream_mode") or "Xtra Direct (Embed No-Ad)"))
            try:
                cur_delay = int(cfg.get("live_delay_ms", 1500) or 1500)
            except Exception:
                cur_delay = 1500
            cfg.setdefault("_turbo_prev_delay_ms", max(150, min(1500, cur_delay)))
        best_engine = "MPV (GPU Engine)"
        try:
            find_mpv = getattr(_state.core, "find_mpv_executable", None)
            if callable(find_mpv) and not find_mpv(cfg.get("mpv_custom_dir", "")):
                best_engine = str(cfg.get("player_engine") or "VLC (LibVLC)")
        except Exception:
            pass
        best_mode = "Xtra Direct (Embed No-Ad)"
        cfg["player_engine"] = best_engine
        cfg["stream_mode"] = best_mode
        try:
            if getattr(self, "engine_var", None) is not None:
                self.engine_var.set(best_engine)
        except Exception:
            pass
        try:
            if getattr(self, "mode_var", None) is not None:
                self.mode_var.set(best_mode)
        except Exception:
            pass
        _sync_settings_delay_widgets(self, 150 if lvl >= 2 else 600)
    else:
        prev_eng = cfg.pop("_turbo_prev_engine", None)
        prev_mode = cfg.pop("_turbo_prev_mode", None)
        prev_delay = cfg.pop("_turbo_prev_delay_ms", None)
        if prev_eng:
            cfg["player_engine"] = prev_eng
            try:
                if getattr(self, "engine_var", None) is not None:
                    self.engine_var.set(prev_eng)
            except Exception:
                pass
        if prev_mode:
            cfg["stream_mode"] = prev_mode
            try:
                if getattr(self, "mode_var", None) is not None:
                    self.mode_var.set(prev_mode)
            except Exception:
                pass
        if prev_delay is not None:
            try:
                restored_delay = max(150, min(1500, int(prev_delay)))
            except Exception:
                restored_delay = 1500
            cfg["live_delay_ms"] = restored_delay
        elif int(cfg.get("live_delay_ms", 1500) or 1500) <= 600:
            cfg["live_delay_ms"] = 1500
        restored_ui_delay = int(cfg.get("live_delay_ms", 1500) or 1500)
        _sync_settings_delay_widgets(self, restored_ui_delay)

    _state.ACTIVE_TURBO_LEVEL = lvl
    eng = getattr(self, "engine", None)
    if eng is not None:
        eng._turbo_zero_delay = en
        eng._turbo_zero_delay_level = lvl
        ad_s = getattr(eng, "ad_stripper", None)
        if ad_s is not None:
            ad_s._turbo_zero_delay = en
            ad_s._turbo_zero_delay_level = lvl
            try:
                target_delay = (150 if lvl >= 2 else 600) if en else int(self._get_live_delay_ms())
                ad_s.set_live_delay_ms(target_delay)
            except Exception:
                pass

    try:
        if hasattr(self, "save_config"):
            self.save_config()
    except Exception:
        pass

    # Aggiorna subito la targhetta Turbo nella Home Dashboard (senza flash, solo hero_sig)
    try:
        from .home_view import refresh_home_dashboard
        refresh_home_dashboard(self, force=False)
    except Exception:
        pass

    def _diag_turbo_event(with_restart):
        # Un solo evento per cambio di livello; la grazia di transizione si apre SOLO se il player viene riavviato.
        if lvl == prev_lvl:
            return
        try:
            from .live_diagnostics import live_diag_record_action
            live_diag_record_action(
                self, "TURBO_SWITCH",
                f"Turbo {prev_lvl} -> {lvl}" + (" (riavvio live)" if with_restart else " (senza riavvio)"),
                grace_sec=(None if with_restart else 0.0),
            )
        except Exception:
            pass

    if (
        not restart_live
        or not getattr(self, "current_channel", "")
        or getattr(self, "is_playing_vod", False)
        or getattr(self, "is_multiview", False)
    ):
        _diag_turbo_event(False)
        return

    def _run_debounced_restart(seq=cur_seq):
        self._turbo_restart_job = None
        if seq != int(getattr(self, "_turbo_switch_seq", 0) or 0) or not getattr(self, "app_running", True):
            return
        if not getattr(self, "current_channel", "") or getattr(self, "is_playing_vod", False) or getattr(self, "is_multiview", False):
            return

        self._turbo_switch_guard_until = time.monotonic() + 5.0
        _diag_turbo_event(True)
        ch_now = self.current_channel
        inf_now = dict(getattr(self, "current_stream_info", None) or {})
        reuse_url = ""
        reuse_bk = None
        try:
            # Unica fonte di verità per la riapertura (slot proxy -> CloudFront se il bridge è attivo)
            from .ad_stripper_dvr import get_live_reopen_source
            reuse_url, reuse_bk, _src_tag = get_live_reopen_source(self)
            reuse_url = str(reuse_url or "")
            ad_cur = getattr(getattr(self, "engine", None), "ad_stripper", None)
            if ad_cur is not None:
                with ad_cur._lock:
                    sl_act = ad_cur.slots.get("main") or {}
                    if isinstance(sl_act, dict) and not sl_act.get("is_vod"):
                        sl_act["ad_cooldowns"] = {}
                        sl_act["last_clean_ts"] = 0.0
                        sl_act["last_clean_cache"] = ""
                        sl_act["last_fetch_ts"] = 0.0
                        sl_act["_mono_max_pdt"] = 0.0
                        sl_act["_mono_first_pdt"] = 0.0
                        sl_act["_mono_active_url"] = ""
                        sl_act["_mono_last_res"] = ""
                        sl_act["_mono_last_seq"] = 0
                        sl_act["_mono_seq_offset"] = 0
                        sl_act["_mono_last_tail"] = ""
            q_sel = str(self.quality_var.get() or "") if getattr(self, "quality_var", None) else ""
            cur_qs = getattr(self, "current_qualities", None) or {}
            if not reuse_url and q_sel and q_sel in cur_qs and cur_qs[q_sel]:
                reuse_url = cur_qs[q_sel]
            elif not reuse_url and getattr(self, "_live_primary_stream_url", ""):
                reuse_url = str(self._live_primary_stream_url)
            b_map = getattr(self, "current_backup_qualities", None) or {}
            if not reuse_bk and b_map:
                reuse_bk = b_map.get(q_sel) or next(iter(b_map.values()), None)
        except Exception:
            reuse_url = str(getattr(self, "_live_primary_stream_url", "") or "")

        self._stream_request_id = int(getattr(self, "_stream_request_id", 0) or 0) + 1
        new_rid = self._stream_request_id
        self._mpv_live_prog_t = -1
        self._mpv_live_prog_mono = time.monotonic()
        self._mpv_live_start_mono = time.monotonic()
        self._mpv_preroll_wait_mono = 0.0
        self._turbo_speed_boosted = False

        try:
            self._stop_all_engines()
        except Exception:
            pass
        try:
            from .player_hud import _silence_inactive_engine
            _silence_inactive_engine(self, (getattr(self, "config_data", None) or {}).get("player_engine", ""))
        except Exception:
            pass

        def _launch_after_stop(u=reuse_url, b=reuse_bk, rid=new_rid, s=seq, c=ch_now, inf=inf_now):
            self._turbo_play_job = None
            if s != int(getattr(self, "_turbo_switch_seq", 0) or 0) or int(getattr(self, "_stream_request_id", 0) or 0) != rid:
                return
            if not getattr(self, "app_running", True):
                return
            try:
                from .player_dvr import _kill_child_mpv_processes
                _kill_child_mpv_processes(self)
            except Exception:
                pass
            self._turbo_switch_guard_until = time.monotonic() + 4.5
            if u:
                self._play_url(u, start_time_ms=0, backup_url=b, req_id=rid)
            else:
                self.start_live_stream(c, inf)

        try:
            self._turbo_play_job = self.after(120, _launch_after_stop)
        except Exception:
            _launch_after_stop()

    try:
        self._turbo_restart_job = self.after(380, _run_debounced_restart)
    except Exception:
        _run_debounced_restart()


def _redesigned_render_inapp_notif_tab(self, seq=None):
    """Renderizza la scheda Notifiche & Drop con cache istantanea, paint atomico (frozen_redraw) e scroll fluido."""
    body = getattr(self, "_inapp_body", None)
    if body is None or not body.winfo_exists():
        return
    tab_seq = int(seq if seq is not None else getattr(self, "_inapp_tab_seq", 0))

    # Azzera badge non lette aprendo la scheda
    try:
        self.unread_notif_count = 0
        self.remote_unseen_notif = 0
        if hasattr(self, "_update_notif_badge_ui"):
            self._update_notif_badge_ui()
        _sync_header_notif_badge(self)
        if hasattr(self, "_refresh_inapp_tab_styles"):
            self._refresh_inapp_tab_styles()
    except Exception:
        pass

    cache = getattr(self, "_inapp_notif_cache", None)
    if not isinstance(cache, dict):
        cache = {"loaded": False, "notifs": [], "unlocked_drops": [], "error": ""}
        self._inapp_notif_cache = cache

    state = {
        "loaded": bool(cache.get("loaded", False)),
        "notifs": list(cache.get("notifs") or []),
        "unlocked_drops": list(cache.get("unlocked_drops") or []),
        "error": str(cache.get("error") or ""),
        "visible_limit": 24,
        "last_sig": None,
    }

    # --- Header card compatta ---
    hdr = ctk.CTkFrame(
        body, fg_color=THEME["bg_card"], corner_radius=12,
        border_width=1, border_color=THEME["border"],
    )
    hdr.pack(fill="x", padx=12, pady=(10, 6))
    hdr_row = ctk.CTkFrame(hdr, fg_color="transparent")
    hdr_row.pack(fill="x", padx=12, pady=10)

    ico_bell = getattr(self, "_icon_top_notif", None) or getattr(self, "_icon_bell", None)
    ctk.CTkLabel(
        hdr_row, text="  Notifiche & Drop", image=ico_bell, compound="left",
        font=ctk.CTkFont("Segoe UI", 14, "bold"), text_color=THEME["text_main"],
        fg_color="transparent",
    ).pack(side="left")

    count_badge = ctk.CTkLabel(
        hdr_row, text="0", height=20, corner_radius=10,
        fg_color=THEME["bg_tag"], text_color=THEME["text_purple"],
        font=ctk.CTkFont("Segoe UI", 10, "bold"), padx=8,
    )
    count_badge.pack(side="left", padx=(8, 0))

    refresh_btn = ctk.CTkButton(
        hdr_row, text="Aggiorna", image=getattr(self, "_icon_refresh", None), compound="left",
        width=92, height=28, corner_radius=8,
        fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_main"], border_width=1, border_color=THEME["border"],
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
    )
    refresh_btn.pack(side="right")

    # --- Barra filtri (Tutte / Drop / Twitch / Twixy) ---
    subtab_map = {
        "🔔 Tutte": "Tutte",
        "🎁 Drop Sbloccati": "Drop",
        "🔴 Twitch": "Twitch",
        "⚡ Sessione Twixy": "Twixy",
    }
    raw_cur = str(getattr(self, "_inapp_notif_subtab", "Tutte") or "Tutte")
    cur_flt = subtab_map.get(raw_cur, raw_cur if raw_cur in ("Tutte", "Drop", "Twitch", "Twixy") else "Tutte")
    flt_var = ctk.StringVar(value=cur_flt)

    flt_bar = ctk.CTkFrame(
        body, fg_color=THEME["bg_card"], corner_radius=10,
        border_width=1, border_color=THEME["border"], height=36,
    )
    flt_bar.pack(fill="x", padx=12, pady=(0, 8))
    flt_bar.pack_propagate(False)
    flt_btns = {}

    # --- Lista scrollabile smooth ---
    scroll = ctk.CTkScrollableFrame(
        body, fg_color="transparent", corner_radius=10,
        scrollbar_button_color=THEME["border_hover"],
        scrollbar_button_hover_color=THEME["accent"],
    )
    scroll.pack(fill="both", expand=True, padx=8, pady=(0, 8))
    if hasattr(self, "_install_clean_scroll"):
        try:
            self._install_clean_scroll(scroll)
        except Exception:
            pass

    def _sync_flt_styles():
        sel = flt_var.get()
        for k, b in flt_btns.items():
            try:
                on = (k == sel)
                b.configure(
                    fg_color=THEME["accent"] if on else "transparent",
                    hover_color=THEME["accent_hover"] if on else THEME["bg_card_hover"],
                    text_color="#FFFFFF" if on else THEME["text_dim"],
                )
            except Exception:
                pass

    def _clip(s, n=130):
        t = " ".join(str(s or "").split())
        return t if len(t) <= n else (t[: n - 1].rstrip() + "…")

    def _build_entries():
        sel = flt_var.get()
        out_items = []
        if sel in ("Tutte", "Twixy"):
            for ln in list(getattr(self, "local_notifications", None) or []):
                if isinstance(ln, dict):
                    out_items.append(("local", ln))
        if sel in ("Tutte", "Drop"):
            for dr in state["unlocked_drops"]:
                if isinstance(dr, dict):
                    out_items.append(("drop", dr))
        if sel in ("Tutte", "Twitch"):
            for tn in state["notifs"]:
                if isinstance(tn, dict):
                    out_items.append(("twitch", tn))
        return out_items

    def _render(force=False):
        if tab_seq != int(getattr(self, "_inapp_tab_seq", 0)) or not scroll.winfo_exists():
            return
        entries = _build_entries()
        vis = entries[: int(state["visible_limit"])]
        sig = (
            state["loaded"],
            flt_var.get(),
            state["error"],
            len(entries),
            len(vis),
            tuple(
                (
                    k,
                    str(d.get("body") or d.get("message") or d.get("name") or "")[:48],
                    str(d.get("created_at") or d.get("awarded_at") or ""),
                    bool(d.get("is_read", True)) if k == "twitch" else bool(d.get("unread", False)),
                )
                for k, d in vis[:16]
            ),
        )
        if not force and state["last_sig"] == sig:
            return
        state["last_sig"] = sig

        try:
            count_badge.configure(text=str(len(entries)))
        except Exception:
            pass

        freeze_target = getattr(self, "_inapp_drawer_win", None) or body
        with frozen_redraw(freeze_target):
            for ch in list(scroll.winfo_children()):
                try:
                    ch.destroy()
                except Exception:
                    pass

            if not entries:
                if not state["loaded"]:
                    msg = "Caricamento notifiche e Drop sbloccati..."
                    col = THEME["text_purple"]
                elif not getattr(getattr(self, "engine", None), "oauth_token", ""):
                    msg = "Effettua il Login per vedere le notifiche Twitch e i Drop sbloccati."
                    col = THEME["text_dim"]
                else:
                    msg = state["error"] or "Nessuna notifica o Drop in questa sezione."
                    col = THEME["text_dim"]
                empty_card = ctk.CTkFrame(
                    scroll, fg_color=THEME["bg_card"], corner_radius=12,
                    border_width=1, border_color=THEME["border"],
                )
                empty_card.pack(fill="x", padx=4, pady=12)
                ctk.CTkLabel(
                    empty_card, text=msg, font=ctk.CTkFont("Segoe UI", 12),
                    text_color=col, wraplength=310, justify="center",
                ).pack(padx=16, pady=24)
                return

            for kind, d in vis:
                is_unread = (not bool(d.get("is_read", True))) if kind == "twitch" else bool(d.get("unread", False))
                card = ctk.CTkFrame(
                    scroll,
                    fg_color=("#FFFFFF", "#171426") if not is_unread else ("#F5F2FF", "#1E1834"),
                    corner_radius=11,
                    border_width=1,
                    border_color=THEME["accent"] if is_unread else THEME["border"],
                )
                card.pack(fill="x", padx=4, pady=(0, 6))

                row = ctk.CTkFrame(card, fg_color="transparent")
                row.pack(fill="x", padx=10, pady=8)

                if is_unread:
                    ctk.CTkFrame(row, fg_color=THEME["accent"], width=3, height=34, corner_radius=2).pack(
                        side="left", padx=(0, 8), fill="y"
                    )

                # Miniatura / icona fissa 38x38 (nessun reflow al caricamento async)
                th_box = ctk.CTkFrame(
                    row, width=38, height=38, corner_radius=9,
                    fg_color=THEME["bg_tag"], border_width=1, border_color=THEME["border"],
                )
                th_box.pack(side="left", padx=(0, 10))
                th_box.pack_propagate(False)

                fallback_ico = "🎁" if kind == "drop" else ("⚡" if kind == "local" else "🔔")
                if kind == "local":
                    lk = str(d.get("kind") or "")
                    fallback_ico = "🎁" if lk == "drop_claimed" else ("🎲" if lk == "emote_unlock" else "⚡")
                th_lbl = ctk.CTkLabel(
                    th_box, text=fallback_ico, font=ctk.CTkFont("Segoe UI Emoji", 15),
                    text_color=THEME["text_purple"], fg_color="transparent",
                )
                th_lbl.pack(expand=True)

                img_u = str(d.get("image_url") or d.get("thumbnail_url") or "").strip()
                if img_u and hasattr(self, "_load_cached_thumb_async"):
                    try:
                        self._load_cached_thumb_async(th_lbl, img_u, size=(34, 34), circle=(kind == "twitch"), guard_win=scroll)
                    except Exception:
                        pass

                # Azione rapida a destra (guarda live o apri link)
                ch_login = str(d.get("channel_login") or d.get("channel") or "").strip()
                url_ext = str(d.get("url") or "").strip()
                if ch_login:
                    def _go_ch(lg=ch_login):
                        try:
                            if getattr(self, "is_multiview", False) and hasattr(self, "add_channel_to_multiview"):
                                self.add_channel_to_multiview(lg)
                            else:
                                self.start_live_stream(lg)
                        except Exception:
                            pass

                    ctk.CTkButton(
                        row, text="▶", width=30, height=28, corner_radius=8,
                        fg_color=THEME["accent"], hover_color=THEME["accent_hover"],
                        text_color="#FFFFFF", font=ctk.CTkFont("Segoe UI", 11, "bold"),
                        command=_go_ch,
                    ).pack(side="right", padx=(6, 0))
                elif url_ext:
                    def _open_u(u=url_ext):
                        try:
                            import webbrowser
                            _confirm_external_link(self, u, lambda url=u: webbrowser.open(url))
                        except Exception:
                            pass

                    ctk.CTkButton(
                        row, text="↗", width=30, height=28, corner_radius=8,
                        fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_card_hover"],
                        text_color=THEME["text_main"], font=ctk.CTkFont("Segoe UI", 12, "bold"),
                        command=_open_u,
                    ).pack(side="right", padx=(6, 0))

                # Testo principale + metadati
                txt_col = ctk.CTkFrame(row, fg_color="transparent")
                txt_col.pack(side="left", fill="both", expand=True)

                if kind == "drop":
                    qty = int(d.get("total_count", 1) or 1)
                    title_s = f"DROP: {_clip(d.get('name') or 'Ricompensa', 72)}" + (f" ×{qty}" if qty > 1 else "")
                    sub_s = f"{d.get('game_name') or 'Twitch Drops'} • {str(d.get('awarded_at') or '')[:10]}".strip(" •")
                elif kind == "local":
                    title_s = _clip(d.get("message") or "Notifica Twixy", 110)
                    ts_s = str(d.get("created_at") or "").replace("T", " ")[:16]
                    sub_s = f"Twixy Live • {ts_s}".strip(" •")
                else:
                    raw_body = str(d.get("body") or f"Notifica {d.get('type') or ''}").replace("**", "")
                    title_s = _clip(raw_body, 120)
                    ts_s = str(d.get("created_at") or "").replace("T", " ")[:16]
                    sub_s = (f"#{ch_login} • {ts_s}" if ch_login else ts_s).strip(" •")

                ctk.CTkLabel(
                    txt_col, text=title_s,
                    font=ctk.CTkFont("Segoe UI Semibold" if is_unread else "Segoe UI", 11),
                    text_color=THEME["text_main"], anchor="w", justify="left", wraplength=230,
                ).pack(fill="x", anchor="w")

                if sub_s:
                    ctk.CTkLabel(
                        txt_col, text=sub_s,
                        font=ctk.CTkFont("Segoe UI", 10),
                        text_color=THEME["text_purple"] if kind == "drop" else THEME["text_dim"],
                        anchor="w",
                    ).pack(fill="x", anchor="w", pady=(2, 0))

            if len(entries) > len(vis):
                rem = len(entries) - len(vis)
                ctk.CTkButton(
                    scroll, text=f"Mostra altre {min(24, rem)} notifiche", height=32, corner_radius=9,
                    fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_card_hover"],
                    text_color=THEME["text_main"], border_width=1, border_color=THEME["border"],
                    font=ctk.CTkFont("Segoe UI Semibold", 11),
                    command=lambda: (state.__setitem__("visible_limit", state["visible_limit"] + 24), _render(force=True)),
                ).pack(fill="x", padx=4, pady=(4, 6))

    for tab_k in ("Tutte", "Drop", "Twitch", "Twixy"):
        b = ctk.CTkButton(
            flt_bar, text=tab_k, height=26, corner_radius=7,
            fg_color="transparent", hover_color=THEME["bg_card_hover"],
            text_color=THEME["text_dim"], font=ctk.CTkFont("Segoe UI Semibold", 11),
            command=lambda k=tab_k: (
                flt_var.set(k),
                setattr(self, "_inapp_notif_subtab", k),
                _sync_flt_styles(),
                _render(force=True),
            ),
        )
        b.pack(side="left", fill="both", expand=True, padx=3, pady=4)
        flt_btns[tab_k] = b

    def _reload_notifs(show_loading=False):
        if show_loading:
            state["loaded"] = False
            state["last_sig"] = None
            _render(force=True)

        def _worker():
            res = {}
            try:
                if hasattr(self, "engine") and getattr(self.engine, "oauth_token", ""):
                    res = self.engine.fetch_notifications(limit=35) or {}
            except Exception as e:
                res = {"error": str(e)}

            def _apply():
                state["notifs"] = list(res.get("notifications") or [])
                state["unlocked_drops"] = list(res.get("unlocked_drops") or [])
                state["error"] = str(res.get("error") or "")
                state["loaded"] = True
                cache["notifs"] = list(state["notifs"])
                cache["unlocked_drops"] = list(state["unlocked_drops"])
                cache["error"] = state["error"]
                cache["loaded"] = True
                if tab_seq == int(getattr(self, "_inapp_tab_seq", 0)) and scroll.winfo_exists():
                    _render(force=False)

            if hasattr(self, "_safe_ui"):
                self._safe_ui(_apply)
            else:
                try:
                    self.after(0, _apply)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    refresh_btn.configure(command=lambda: _reload_notifs(show_loading=False))
    _sync_flt_styles()
    # Render immediato (istantaneo se in cache, senza scatti!) + aggiornamento silenzioso in background
    _render(force=True)
    _reload_notifs(show_loading=False)


def _redesigned_render_inapp_settings_tab(self, *args, **kwargs):
    res = _state.orig._orig_render_inapp_settings_tab(self, *args, **kwargs)
    try:
        body = getattr(self, "_inapp_body", None)
        if body is None or not body.winfo_exists():
            return res
        proxy_menu = _find_widget_with_text(body, "Proxy Luminous (1080p60 No-Ad)")
        section_parent = None
        if proxy_menu is not None and proxy_menu.winfo_exists():
            row_parent = proxy_menu.master
            section_parent = row_parent.master if row_parent is not None else None
            desc_txt = (
                "• Xtra Direct (Embed No-Ad) [Consigliato]: usa il player Embed/Popout anonimo diretto da Twitch (avvio più rapido, 1080p60, zero stalli).\n"
                "• Proxy Luminous (1080p60 No-Ad): usa i proxy europei Luminous con failover automatico su Embed se il proxy rallenta (>6,5s).\n"
                "• Xtra Direct Usher (Android): stream diretto dai server Twitch senza proxy esterni, ad filtrate dall'Ad-Stripper."
            )
            if section_parent is not None and section_parent.winfo_exists():
                lbl = ctk.CTkLabel(
                    section_parent,
                    text=desc_txt,
                    font=ctk.CTkFont("Segoe UI", 10),
                    text_color=THEME["text_dim"],
                    justify="left",
                    anchor="w",
                    wraplength=405,
                )
                try:
                    lbl.pack(fill="x", padx=12, pady=(2, 8), after=row_parent)
                except Exception:
                    lbl.pack(fill="x", padx=12, pady=(2, 8))

        # Card dedicata "Turbo 0 Delay" (Off / Livello 1 / Livello 2 Estremo) dentro Motore Video & Connessione Anti-Ad
        turbo_host = section_parent if (section_parent is not None and section_parent.winfo_exists()) else body
        turbo_card = ctk.CTkFrame(
            turbo_host,
            fg_color=THEME["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=THEME["border_glow"],
        )
        turbo_card.pack(fill="x", padx=10, pady=(4, 10))

        cfg_cur = getattr(self, "config_data", None) or {}
        if "turbo_zero_delay_level" in cfg_cur:
            cur_lvl = max(0, min(2, int(cfg_cur.get("turbo_zero_delay_level") or 0)))
        else:
            cur_lvl = 1 if bool(cfg_cur.get("turbo_zero_delay", False)) else 0

        lvl_to_lbl = {0: "Off", 1: "⚡ Livello 1", 2: "🔥 Livello 2"}
        lbl_to_lvl = {v: k for k, v in lvl_to_lbl.items()}

        top_row = ctk.CTkFrame(turbo_card, fg_color="transparent")
        top_row.pack(fill="x", padx=10, pady=(8, 4))

        ctk.CTkLabel(
            top_row,
            text="⚡ Turbo 0 Delay",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=THEME["text_main"],
            anchor="w",
        ).pack(side="left")

        turbo_seg_var = ctk.StringVar(value=lvl_to_lbl.get(cur_lvl, "Off"))
        self._turbo_zero_delay_var = turbo_seg_var

        def _on_turbo_seg(val):
            _apply_turbo_zero_delay_state(self, lbl_to_lvl.get(str(val), 0), restart_live=True)

        seg = ctk.CTkSegmentedButton(
            top_row,
            values=["Off", "⚡ Livello 1", "🔥 Livello 2"],
            variable=turbo_seg_var,
            height=28,
            fg_color=THEME["bg_btn_sec"],
            selected_color=THEME["accent"],
            selected_hover_color=THEME["accent_hover"],
            unselected_color=THEME["bg_btn_sec"],
            unselected_hover_color=THEME["bg_card_hover"],
            text_color=THEME["text_main"],
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=_on_turbo_seg,
        )
        seg.pack(side="right")

        ctk.CTkLabel(
            turbo_card,
            text=(
                "• Off: massima stabilità 1080p60 (solo segmenti finalizzati, buffer ampio, zero artefatti su MPV e VLC).\n"
                "• Livello 1: bassa latenza bilanciata (~2s, 1 prefetch LL-HLS, GPU zero-copy, catch-up dolce 1,04x).\n"
                "• Livello 2: latenza minima (~1,2s, 2 prefetch LL-HLS, coda 3 segmenti, catch-up 1,05x anti-freeze)."
            ),
            font=ctk.CTkFont("Segoe UI", 10),
            text_color=THEME["text_dim"],
            justify="left",
            anchor="w",
            wraplength=390,
        ).pack(fill="x", padx=10, pady=(0, 3))

        ctk.CTkLabel(
            turbo_card,
            text=(
                "⚠ Attenzione: con Turbo 0 Delay attivo (soprattutto Livello 2) potrebbero occasionalmente spuntare pubblicità (ads) "
                "o micro-scatti se la rete ha packet loss. Su 'Off' tutto resta invariato come prima."
            ),
            font=ctk.CTkFont("Segoe UI", 10),
            text_color=("#B45309", "#FBBF24"),
            justify="left",
            anchor="w",
            wraplength=390,
        ).pack(fill="x", padx=10, pady=(0, 8))

        # Card Auto-salvataggio VOD Salvati
        vod_as_card = ctk.CTkFrame(
            turbo_host,
            fg_color=THEME["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=THEME["border"],
        )
        vod_as_card.pack(fill="x", padx=10, pady=(0, 10))
        vod_as_row = ctk.CTkFrame(vod_as_card, fg_color="transparent")
        vod_as_row.pack(fill="x", padx=10, pady=(8, 4))
        ctk.CTkLabel(
            vod_as_row,
            text="🕒  Auto-salvataggio VOD Salvati",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            text_color=THEME["text_main"],
            anchor="w",
        ).pack(side="left")

        vod_as_var = ctk.BooleanVar(value=bool(cfg_cur.get("auto_save_vods", True)))

        def _on_toggle_auto_save_vods():
            val = bool(vod_as_var.get())
            self.config_data["auto_save_vods"] = val
            if hasattr(self, "save_config"):
                self.save_config()

        ctk.CTkSwitch(
            vod_as_row,
            text="",
            variable=vod_as_var,
            width=44,
            progress_color=THEME["accent"],
            button_color="#FFFFFF",
            button_hover_color="#EDE9FE",
            fg_color=THEME["bg_btn_sec"],
            command=_on_toggle_auto_save_vods,
        ).pack(side="right")

        ctk.CTkLabel(
            vod_as_card,
            text=(
                "Salva automaticamente un VOD in 'VOD da recuperare' quando lo guardi e poi lo chiudi. "
                "Se disattivato, verranno salvati solo i VOD aggiunti manualmente con il segnalibro."
            ),
            font=ctk.CTkFont("Segoe UI", 10),
            text_color=THEME["text_dim"],
            justify="left",
            anchor="w",
            wraplength=390,
        ).pack(fill="x", padx=10, pady=(0, 8))

        # Card Broker MQTT personalizzato per Watch-Party (Fase 4)
        wp_broker_card = ctk.CTkFrame(
            turbo_host,
            fg_color=THEME["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=THEME["border"],
        )
        wp_broker_card.pack(fill="x", padx=10, pady=(0, 10))
        ctk.CTkLabel(
            wp_broker_card,
            text="🎉 Watch-Party • Broker MQTT Personalizzato (Opzionale)",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=THEME["text_main"],
            anchor="w",
        ).pack(fill="x", padx=10, pady=(8, 2))
        wp_br_row = ctk.CTkFrame(wp_broker_card, fg_color="transparent")
        wp_br_row.pack(fill="x", padx=10, pady=(2, 8))
        wp_br_ent = ctk.CTkEntry(
            wp_br_row,
            placeholder_text="Default: multi-broker pubblico (es. wss://host:8084/mqtt)",
            height=28,
            corner_radius=8,
            fg_color=THEME["bg_btn_sec"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text_main"],
            font=ctk.CTkFont("Segoe UI", 11),
        )
        cur_custom_br = str(cfg_cur.get("watch_party_custom_broker") or "").strip()
        if cur_custom_br:
            wp_br_ent.insert(0, cur_custom_br)
        wp_br_ent.pack(side="left", fill="x", expand=True, padx=(0, 6))

        def _save_custom_broker(_e=None):
            val = str(wp_br_ent.get() or "").strip()
            self.config_data["watch_party_custom_broker"] = val
            if hasattr(self, "save_config"):
                self.save_config()

        wp_br_ent.bind("<FocusOut>", _save_custom_broker)
        wp_br_ent.bind("<Return>", _save_custom_broker)
        ctk.CTkButton(
            wp_br_row,
            text="Salva",
            width=56,
            height=28,
            corner_radius=8,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=_save_custom_broker,
        ).pack(side="right")
    except Exception:
        pass
    return res


def _redesigned_drain_ui_call_queue(self):
    if not getattr(self, "app_running", False):
        return
    animating = bool(getattr(self, "_inapp_drawer_animating", False))
    for _ in range(32):
        try:
            fn = self._ui_call_queue.get_nowait()
        except queue.Empty:
            break
        qname = str(getattr(fn, "__qualname__", "") or "")
        if animating and ("_render_inapp_" in qname or "_pump_batch" in qname):
            buf = getattr(self, "_inapp_anim_deferred_fns", None)
            if buf is None:
                buf = []
                self._inapp_anim_deferred_fns = buf
            buf.append(fn)
            continue
        try:
            fn()
        except Exception:
            pass
    if getattr(self, "app_running", False):
        self.after(40, self._drain_ui_call_queue)


def _redesigned_open_inapp_menu(self, tab="Account", drops_highlight=False, notif_subtab=None, vlc_pending_url=None, vlc_pending_time=0):
    self._close_account_bubble()
    if getattr(self, "is_pip", False):
        self.toggle_pip_mode()
    if notif_subtab:
        self._inapp_notif_subtab = notif_subtab
    if drops_highlight:
        self._inapp_drops_highlight = True
    if vlc_pending_url is not None:
        self._inapp_vlc_pending = (vlc_pending_url, int(vlc_pending_time or 0))
    win = getattr(self, "_inapp_drawer_win", None)
    drawer = getattr(self, "inapp_drawer", None)
    if win is not None and win.winfo_exists():
        cancel_widget_anim(win)
        was_open = bool(getattr(self, "_inapp_menu_open", False)) and str(win.state()) != "withdrawn" and not bool(getattr(win, "_twixy_closing", False))
        win._twixy_closing = False
    else:
        if drawer is not None:
            cancel_widget_anim(drawer)
        was_open = bool(getattr(self, "_inapp_menu_open", False))

    if not was_open:
        self._inapp_menu_open = True
        self._inapp_active_tab = tab
        if hasattr(self, "account_arrow_lbl") and self.account_arrow_lbl.winfo_exists():
            self.account_arrow_lbl.configure(image=self._icon_chev_up, text="")
        if win is not None and win.winfo_exists():
            rect = _compute_inapp_drawer_rect(self)
            if rect:
                tx, ty, dw, dh, dw_dp, ws_h_dp = rect
                _sync_inapp_drawer_size(self, dw_dp, ws_h_dp)
                try:
                    win.configure(bg=_state.tk_color(_state.core.C_BG_SIDEBAR))
                except Exception:
                    pass
                self._inapp_drawer_animating = True
                self._inapp_anim_deferred_fns = []
                # Mantiene il Toplevel hidden mentre costruisce il tab senza stalli al frame 1.
                try:
                    win.withdraw()
                except Exception:
                    pass
                try:
                    self._switch_inapp_tab(tab)
                except Exception:
                    self._inapp_drawer_animating = False
                    raise

                def _on_slide_done():
                    self._inapp_drawer_animating = False
                    if getattr(self, "_inapp_menu_open", False):
                        _position_inapp_drawer(self, offset_x=0)
                    _flush_inapp_deferred_ui(self)

                _sync_top_right_btn_states(self)
                animate_layered_slide_in(
                    win,
                    tx,
                    ty,
                    dw,
                    dh,
                    start_dx=min(dw, 300),
                    duration_ms=225,
                    start_alpha=0.14,
                    clip_right=True,
                    on_done=_on_slide_done,
                )
                return
        self._inapp_drawer_animating = False
        self._switch_inapp_tab(tab)
        self._position_inapp_drawer()
        _sync_top_right_btn_states(self)
    else:
        self._inapp_active_tab = tab
        target = win if (win is not None and win.winfo_exists()) else drawer
        with frozen_redraw(target):
            _position_inapp_drawer(self, offset_x=0)
            self._switch_inapp_tab(tab)
            settle_layout(target)
        _sync_top_right_btn_states(self)


def _redesigned_close_inapp_menu(self, restore_chat=True):
    self._close_account_bubble()
    if not getattr(self, "_inapp_menu_open", False):
        _sync_top_right_btn_states(self)
        return
    self._inapp_menu_open = False
    self._inapp_drawer_animating = False
    self._inapp_anim_deferred_fns = []
    self._inapp_tab_seq += 1
    self._drops_dialog_open = False
    self._drops_realtime_cb = None
    _sync_top_right_btn_states(self)
    if hasattr(self, "account_arrow_lbl") and self.account_arrow_lbl.winfo_exists():
        self.account_arrow_lbl.configure(image=self._icon_chev_down, text="")

    def _finish_close():
        self._inapp_drawer_animating = False
        if getattr(self, "_inapp_menu_open", False):
            return
        win = getattr(self, "_inapp_drawer_win", None)
        if win is not None and win.winfo_exists():
            win._twixy_closing = False
            try:
                win.withdraw()
            except Exception:
                pass
            if sys.platform.startswith("win"):
                try:
                    import ctypes
                    whw = _win_toplevel_hwnd(win)
                    if whw:
                        ctypes.windll.user32.SetWindowRgn(whw, 0, False)
                        ctypes.windll.user32.SetLayeredWindowAttributes(whw, 0, 255, 2)
                except Exception:
                    pass
        else:
            try:
                self.inapp_drawer.place_forget()
                self.inapp_drawer.pack_forget()
            except Exception:
                pass
        cur_sc = str(getattr(self, "_center_scene", "") or "")
        has_active_media = (
            bool(str(getattr(self, "current_channel", "") or "").strip())
            or bool(getattr(self, "is_playing_vod", False))
            or bool(getattr(self, "is_multiview", False))
        )
        if (
            restore_chat
            and cur_sc in ("video", "multiview")
            and has_active_media
            and getattr(self, "chat_visible", True)
            and not getattr(self, "is_pip", False)
            and not getattr(self, "is_gaming_mode", False)
        ):
            try:
                if getattr(self, "right_sidebar", None) and not self.right_sidebar.winfo_manager():
                    self.right_sidebar.pack(side="right", fill="y", before=self.center_stage)
            except Exception:
                pass
        elif cur_sc not in ("video", "multiview"):
            try:
                rs_hide = getattr(self, "right_sidebar", None)
                if rs_hide is not None and rs_hide.winfo_exists() and rs_hide.winfo_manager():
                    rs_hide.pack_forget()
            except Exception:
                pass

    win = getattr(self, "_inapp_drawer_win", None)
    if win is not None and win.winfo_exists():
        rect = getattr(win, "_twixy_slide_rect", None) or _compute_inapp_drawer_rect(self)
        dw = int(rect[2]) if rect else 300
        self._inapp_drawer_animating = True
        animate_layered_slide_out(
            win,
            end_dx=min(dw, 300),
            duration_ms=150,
            clip_right=True,
            on_done=_finish_close,
        )
        return

    drawer = getattr(self, "inapp_drawer", None)
    if drawer is not None and drawer.winfo_exists():
        animate_offset(
            drawer,
            lambda dx, _dy: _slide_inapp_drawer(self, offset_x=dx),
            start_dx=0,
            end_dx=160,
            duration_ms=145,
            ease_fn=ease_in_cubic,
            on_done=_finish_close,
        )
    else:
        _finish_close()


def _force_paint_widget(widget):
    """Forza il repaint sincrono di un solo popup widget senza ridisegnare la finestra video sottostante."""
    if widget is None:
        return
    try:
        if not widget.winfo_exists():
            return
        tk.Misc.lift(widget)
        widget.update_idletasks()
        if sys.platform.startswith("win"):
            import ctypes
            whw = int(widget.winfo_id() or 0)
            if whw:
                ctypes.windll.user32.RedrawWindow(whw, None, None, 0x0185)
    except Exception:
        pass


def _redesigned_open_account_bubble(self):
    self._close_account_bubble()
    old_closing = getattr(self, "_account_bubble_closing", None)
    self._account_bubble_closing = None
    if old_closing is not None:
        cancel_widget_anim(old_closing)
        try:
            if old_closing.winfo_exists():
                old_closing.destroy()
        except Exception:
            pass

    self.update_idletasks()
    core = _state.core
    is_logged = bool(self.config_data.get("oauth_token"))
    is_light = str(ctk.get_appearance_mode()).strip().lower() == "light"

    # Menu essenziale: da loggato -> "Impostazioni profilo" (browser) + "Logout"; da sloggato -> solo "Login"
    bw, bh = (232, 108) if is_logged else (196, 62)
    pad = 12
    tip_h = 10
    cw, ch = bw + pad * 2, bh + pad * 2 + tip_h

    host_bg = _state.tk_color(core.C_BG_HEADER)
    bubble_win = tk.Toplevel(self)
    bubble_win.withdraw()
    bubble_win.overrideredirect(True)
    bubble_win.configure(bg=host_bg)
    bubble_win._deactivate_windows_window_header_manipulation = True
    try:
        bubble_win.transient(self)
    except Exception:
        pass

    bubble_cnv = tk.Canvas(
        bubble_win, width=cw, height=ch, bg=host_bg,
        highlightthickness=0, bd=0,
    )
    bubble_cnv.pack(fill="both", expand=True)
    self._account_bubble = bubble_win

    from PIL import Image, ImageDraw, ImageFilter, ImageTk

    s = 2
    im = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    bx0, by0 = pad * s, (pad + tip_h) * s
    bx1, by1 = (cw - pad) * s, (ch - pad) * s
    rad = 14 * s
    tip_cx = (cw - pad - 34) * s

    sh_mask = Image.new("L", (cw * s, ch * s), 0)
    sd = ImageDraw.Draw(sh_mask)
    sd.rounded_rectangle((bx0, by0 + 4, bx1, by1 + 4), radius=rad, fill=255)
    sd.polygon([(tip_cx - 16, by0 + 6), (tip_cx, by0 - tip_h * s + 2), (tip_cx + 16, by0 + 6)], fill=255)
    sh_blur = sh_mask.filter(ImageFilter.GaussianBlur(radius=9.5))
    sh_alpha = sh_blur.point(lambda p: int(p * (0.28 if is_light else 0.56)))
    sh_rgba = Image.new("RGBA", (cw * s, ch * s), (15, 23, 42, 255) if is_light else (0, 0, 0, 255))
    sh_rgba.putalpha(sh_alpha)
    im = Image.alpha_composite(im, sh_rgba)

    fill_rgb = (255, 255, 255, 252) if is_light else (24, 24, 32, 252)
    bdr_rgb = (203, 213, 225, 255) if is_light else (58, 58, 78, 255)
    fg_im = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg_im)
    fd.rounded_rectangle((bx0, by0, bx1, by1), radius=rad, fill=fill_rgb, outline=bdr_rgb, width=2)
    fd.polygon([(tip_cx - 14, by0 + 2), (tip_cx, by0 - tip_h * s), (tip_cx + 14, by0 + 2)], fill=fill_rgb, outline=bdr_rgb)
    fd.line((tip_cx - 13, by0 + 1, tip_cx + 13, by0 + 1), fill=fill_rgb, width=4)
    im = Image.alpha_composite(im, fg_im)
    im_1x = im.resize((cw, ch), getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC))
    tk_photo = ImageTk.PhotoImage(im_1x)
    self._account_bubble_shadow_imgs = [tk_photo]
    bubble_cnv.create_image(0, 0, anchor="nw", image=tk_photo)

    inner_bg = "#ffffff" if is_light else "#181820"
    body = ctk.CTkFrame(bubble_cnv, fg_color=inner_bg, corner_radius=12, width=bw - 14, height=bh - 14)
    body.pack_propagate(False)
    bubble_cnv.create_window(pad + 7, pad + tip_h + 7, anchor="nw", window=body, width=bw - 14, height=bh - 14)

    if is_logged:
        def _open_twitch_profile_settings():
            self._close_account_bubble()
            try:
                import webbrowser
                url = "https://www.twitch.tv/settings/profile"
                _confirm_external_link(self, url, lambda u=url: webbrowser.open(u))
            except Exception:
                pass

        def _do_logout():
            self._close_account_bubble()
            try:
                self._header_avatar_loaded_url = ""
                self._header_avatar_photo = None
                dot_l = getattr(self, "account_dot_lbl", None)
                if dot_l is not None and dot_l.winfo_exists():
                    dot_l.configure(image=self._icon_user_accent, text="")
            except Exception:
                pass
            self.logout_account()
            try:
                from .home_view import schedule_home_refresh
                schedule_home_refresh(self, delay_ms=80)
            except Exception:
                pass

        ctk.CTkButton(
            body,
            text="  Impostazioni profilo",
            image=self._icon_settings,
            compound="left",
            anchor="w",
            height=36,
            corner_radius=8,
            fg_color="transparent",
            hover_color=core.C_BG_CARD_HOVER,
            text_color=core.C_TEXT_MAIN,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=_open_twitch_profile_settings,
        ).pack(fill="x", padx=5, pady=(6, 4))

        ctk.CTkFrame(body, fg_color=core.C_BORDER, height=1).pack(fill="x", padx=8, pady=(0, 4))

        ctk.CTkButton(
            body,
            text="  Logout",
            image=self._icon_logout,
            compound="left",
            anchor="w",
            height=36,
            corner_radius=8,
            fg_color="transparent",
            hover_color=("#FEE2E2", "#3B1721"),
            text_color=("#DC2626", "#F87171"),
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=_do_logout,
        ).pack(fill="x", padx=5, pady=(0, 6))
    else:
        def _do_login():
            self._close_account_bubble()
            if hasattr(self, "open_login_dialog"):
                self.open_login_dialog()
            else:
                self.open_inapp_menu(tab="Account")

        ctk.CTkButton(
            body,
            text="  Login",
            image=self._icon_user_accent,
            compound="left",
            anchor="center",
            height=36,
            corner_radius=8,
            fg_color=core.C_ACCENT,
            hover_color=core.C_ACCENT_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=_do_login,
        ).pack(fill="x", padx=6, pady=6)

    try:
        px = int(self.account_pill.winfo_rootx() or 0)
        pw = int(self.account_pill.winfo_width() or 0)
        py = int(self.account_pill.winfo_rooty() or 0) + int(self.account_pill.winfo_height() or 0) - 4
        wx0 = int(self.winfo_rootx() or 0)
        wy0 = int(self.winfo_rooty() or 0)
        ww = int(self.winfo_width() or 1200)
        bx = max(wx0 + 12, min(wx0 + ww - cw - 6, px + pw - (cw - pad - 34)))
        by = max(wy0 + 48, py)
    except Exception:
        wx0 = int(self.winfo_rootx() or 0)
        wy0 = int(self.winfo_rooty() or 0)
        ww = int(self.winfo_width() or 1200)
        bx = max(wx0 + 12, wx0 + ww - cw - 8)
        by = wy0 + 54

    self._account_bubble_open = True
    if hasattr(self, "account_arrow_lbl") and self.account_arrow_lbl.winfo_exists():
        self.account_arrow_lbl.configure(image=self._icon_chev_up, text="")

    bubble_win.geometry(f"{cw}x{ch}+{bx}+{by}")
    animate_toplevel_pop_in(bubble_win, start_dy=-18, duration_ms=185, start_alpha=0.08)


def _redesigned_close_account_bubble(self):
    self._account_bubble_open = False
    b = getattr(self, "_account_bubble", None)
    self._account_bubble = None
    imgs = list(getattr(self, "_account_bubble_shadow_imgs", None) or [])
    self._account_bubble_shadow_imgs = []
    if hasattr(self, "account_arrow_lbl") and self.account_arrow_lbl.winfo_exists():
        try:
            self.account_arrow_lbl.configure(
                image=self._icon_chev_up if getattr(self, "_inapp_menu_open", False) else self._icon_chev_down,
                text="",
            )
        except Exception:
            pass
    if b is not None:
        try:
            if b.winfo_exists():
                self._account_bubble_closing = b
                b._keep_imgs = imgs

                def _destroy_b(win=b):
                    if getattr(self, "_account_bubble_closing", None) is win:
                        self._account_bubble_closing = None
                    try:
                        win._keep_imgs = None
                        if win.winfo_exists():
                            win.destroy()
                    except Exception:
                        pass

                if isinstance(b, tk.Toplevel):
                    animate_toplevel_pop_out(b, end_dy=-16, duration_ms=125, on_done=_destroy_b)
                else:
                    tx, ty = getattr(b, "_twixy_target_xy", None) or (
                        int(round(float(b.place_info().get("x") or 0))),
                        int(round(float(b.place_info().get("y") or 0))),
                    )
                    animate_offset(
                        b,
                        lambda _dx, dy, cnv=b, x0=tx, y0=ty: cnv.place_configure(x=x0, y=y0 + dy) if cnv.winfo_exists() else None,
                        start_dy=0,
                        end_dy=-18,
                        duration_ms=125,
                        ease_fn=ease_in_cubic,
                        on_done=_destroy_b,
                    )
        except Exception:
            pass


def _redesigned_on_root_click_bubble(self, event):
    w = getattr(event, "widget", None)

    isw = getattr(self, "_info_sheet_win", None)
    if isw is not None and getattr(self, "_info_sheet_open", False):
        try:
            if isw.winfo_exists():
                ibtn = getattr(self, "info_help_btn", None)
                inside_sheet = self._is_widget_descendant(w, isw)
                inside_ibtn = ibtn is not None and self._is_widget_descendant(w, ibtn)
                if not inside_sheet and not inside_ibtn:
                    self.close_info_sheet()
        except Exception:
            self._info_sheet_win = None
            self._info_sheet_open = False

    ep = getattr(self, "_emote_picker_win", None)
    if ep is not None:
        try:
            if ep.winfo_exists():
                emote_btn = getattr(self, "emote_btn", None)
                emote_wrap = getattr(emote_btn, "_shadow_wrap", emote_btn) if emote_btn is not None else None
                inside_picker = self._is_widget_descendant(w, ep)
                inside_btn = (emote_wrap is not None and self._is_widget_descendant(w, emote_wrap))
                if not inside_picker and not inside_btn:
                    self.close_emote_picker()
        except Exception:
            self._emote_picker_win = None

    if not getattr(self, "_account_bubble_open", False):
        return
    b = getattr(self, "_account_bubble", None)
    if b is not None and self._is_widget_descendant(w, b):
        return
    pill = getattr(self, "account_pill", None)
    if pill is not None and self._is_widget_descendant(w, pill):
        return
    self._close_account_bubble()


def _redesigned_open_emote_picker(self):
    old_closing = getattr(self, "_emote_picker_closing_win", None)
    self._emote_picker_closing_win = None
    if old_closing is not None:
        cancel_widget_anim(old_closing)
        try:
            if old_closing.winfo_exists():
                old_closing.destroy()
        except Exception:
            pass
    px_dp, py_dp, sc, pop = 0, 0, 1.0, None
    with frozen_redraw(self, redraw_on_exit=False):
        res = _state.orig._orig_open_emote_picker(self)
        pop = getattr(self, "_emote_picker_win", None)
        if pop is not None:
            try:
                if pop.winfo_exists():
                    settle_layout(pop)
                    sc = float(pop._get_widget_scaling()) if hasattr(pop, "_get_widget_scaling") else 1.0
                    sc = max(0.5, sc)
                    px_dp = int(round(int(pop.winfo_x() or 0) / sc))
                    py_dp = int(round(int(pop.winfo_y() or 0) / sc))
                    pop._twixy_target_dp = (px_dp, py_dp)
                    pop.place_configure(x=px_dp, y=py_dp + int(round(32 / sc)))
            except Exception:
                pop = None
    if pop is not None:
        _force_paint_widget(pop)
        try:
            if pop.winfo_exists():
                animate_offset(
                    pop,
                    lambda _dx, dy, w=pop, x0=px_dp, y0=py_dp, s=sc: w.place_configure(x=x0, y=y0 + int(round(dy / s))) if w.winfo_exists() else None,
                    start_dy=32,
                    end_dy=0,
                    duration_ms=205,
                    ease_fn=ease_out_quart,
                )
        except Exception:
            pass
    return res


def _redesigned_close_emote_picker(self):
    pop = getattr(self, "_emote_picker_win", None)
    self._emote_picker_win = None
    self._emote_picker_scroll = None
    if pop is not None:
        try:
            if pop.winfo_exists():
                self._emote_picker_closing_win = pop
                sc = float(pop._get_widget_scaling()) if hasattr(pop, "_get_widget_scaling") else 1.0
                sc = max(0.5, sc)
                px_dp, py_dp = getattr(pop, "_twixy_target_dp", None) or (
                    int(round(int(pop.winfo_x() or 0) / sc)),
                    int(round(int(pop.winfo_y() or 0) / sc)),
                )

                def _done(w=pop):
                    if getattr(self, "_emote_picker_closing_win", None) is w:
                        self._emote_picker_closing_win = None
                    try:
                        if w.winfo_exists():
                            w.place_forget()
                            w.destroy()
                    except Exception:
                        pass

                animate_offset(
                    pop,
                    lambda _dx, dy, w=pop, x0=px_dp, y0=py_dp, s=sc: w.place_configure(x=x0, y=y0 + int(round(dy / s))) if w.winfo_exists() else None,
                    start_dy=0,
                    end_dy=28,
                    duration_ms=130,
                    ease_fn=ease_in_cubic,
                    on_done=_done,
                )
        except Exception:
            pass


def _redesigned_close_sidebar_popover(self):
    pop = getattr(self, "_sidebar_popover_win", None)
    self._sidebar_popover_win = None
    if pop is not None:
        animate_toplevel_pop_out(pop, end_dy=-18, duration_ms=135)


def _redesigned_open_sort_menu(self):
    with prehide_new_toplevels():
        res = _state.orig._orig_open_sort_menu(self)
    pop = getattr(self, "_sidebar_popover_win", None)
    if pop is not None:
        animate_toplevel_pop_in(pop, start_dy=-22, duration_ms=205)
    return res


def _redesigned_open_tags_popover(self, anchor_widget, all_tags):
    with prehide_new_toplevels():
        res = _state.orig._orig_open_tags_popover(self, anchor_widget, all_tags)
    pop = getattr(self, "_sidebar_popover_win", None)
    if pop is not None:
        animate_toplevel_pop_in(pop, start_dy=-20, duration_ms=205)
    return res


def _redesigned_open_card_context_menu(self, *args, **kwargs):
    if len(args) >= 2 and isinstance(args[1], dict) and hasattr(self, "_open_redesign_card_dots_menu"):
        return self._open_redesign_card_dots_menu(args[0], args[1])
    with prehide_new_toplevels():
        res = _state.orig._orig_open_card_context_menu(self, *args, **kwargs)
    pop = getattr(self, "_sidebar_popover_win", None)
    if pop is not None:
        animate_toplevel_pop_in(pop, start_dy=-20, duration_ms=205)
    return res


def _redesigned_open_channel_points_dialog(self):
    old_dlg = getattr(self, "_points_dlg", None)
    already_open = bool(old_dlg is not None and old_dlg.winfo_exists())
    with prehide_new_toplevels():
        res = _state.orig._orig_open_channel_points_dialog(self)
    dlg = getattr(self, "_points_dlg", None)
    if not already_open and dlg is not None:
        try:
            if dlg.winfo_exists():
                def _close_pts(_e=None, w=dlg):
                    animate_toplevel_pop_out(w, end_dy=-20, duration_ms=140)
                dlg.protocol("WM_DELETE_WINDOW", _close_pts)
                dlg.bind("<Escape>", _close_pts)
                animate_toplevel_pop_in(dlg, start_dy=-26, duration_ms=225)
        except Exception:
            pass
    return res


def _redesigned_show_unlocked_emote_dialog(self, emote_token, emote_url="", parent_win=None):
    before_children = set(self.winfo_children())
    with prehide_new_toplevels():
        res = _state.orig._orig_show_unlocked_emote_dialog(self, emote_token, emote_url=emote_url, parent_win=parent_win)
    try:
        for ch in self.winfo_children():
            if ch not in before_children and isinstance(ch, ctk.CTkToplevel) and ch.winfo_exists():
                def _close_u(_e=None, w=ch):
                    animate_toplevel_pop_out(w, end_dy=-16, duration_ms=110)
                ch.protocol("WM_DELETE_WINDOW", _close_u)
                animate_toplevel_pop_in(ch, start_dy=-20, duration_ms=160)
                break
    except Exception:
        pass
    return res


@staticmethod
def _redesigned_build_shadow_toolkit():
    """Elimina il ritardo doppio 90+160ms sui _SmoothShadowBtn/_SmoothShadowShell appena creati."""
    shell_cls, btn_cls = _state.orig._orig_build_shadow_toolkit()
    if not getattr(btn_cls, "_twixy_sync_patched", False):
        btn_cls._twixy_sync_patched = True

        def _instant_btn_on_configure(w, event):
            sz = (int(getattr(event, "width", 0) or 0), int(getattr(event, "height", 0) or 0))
            if sz[0] <= 8 or sz[1] <= 8 or sz == getattr(w, "_last_cfg_size", None):
                return
            job = getattr(w, "_cfg_redraw_job", None)
            if job is not None:
                try:
                    w.after_cancel(job)
                except Exception:
                    pass
                w._cfg_redraw_job = None
            w._last_cfg_size = sz
            w._last_redraw_ts = time.monotonic()
            w._redraw(sz[0], sz[1])

        btn_cls._on_configure = _instant_btn_on_configure

    if not getattr(shell_cls, "_twixy_sync_patched", False):
        shell_cls._twixy_sync_patched = True

        def _fast_shell_on_configure(w, event):
            sz = (int(getattr(event, "width", 0) or 0), int(getattr(event, "height", 0) or 0))
            if sz[0] <= 8 or sz[1] <= 8 or sz == getattr(w, "_last_cfg_size", None):
                return
            first_time = getattr(w, "_last_cfg_size", None) is None
            w._last_cfg_size = sz
            job = getattr(w, "_cfg_redraw_job", None)
            if job is not None:
                try:
                    w.after_cancel(job)
                except Exception:
                    pass
                w._cfg_redraw_job = None
            try:
                top = w.winfo_toplevel()
                in_drag = (time.monotonic() - float(getattr(top, "_last_root_resize_ts", 0.0) or 0.0)) <= 0.14
            except Exception:
                in_drag = False
            if first_time or not in_drag or (sz[0] * sz[1]) <= 60000:
                w._last_redraw_ts = time.monotonic()
                w._redraw(sz[0], sz[1])
                return

            def _deferred(target=w, ww=sz[0], hh=sz[1]):
                target._cfg_redraw_job = None
                target._last_redraw_ts = time.monotonic()
                target._redraw(ww, hh)

            try:
                w._cfg_redraw_job = w.after(16, _deferred)
            except Exception:
                w._redraw(sz[0], sz[1])

        shell_cls._on_configure = _fast_shell_on_configure
    return shell_cls, btn_cls


def _sync_cat_explore_tile(self, is_open=False):
    tile = getattr(self, "_cat_explore_tile", None)
    if not tile:
        return
    tile["is_open"] = bool(is_open)
    card = tile.get("card")
    icon_lbl = tile.get("icon_lbl")
    txt_lbl = tile.get("txt_lbl")
    try:
        if card is not None and card.winfo_exists():
            if is_open:
                card.configure(fg_color=("#FEE2E2", "#2A1820"), border_color=("#F87171", "#8C333B"))
            else:
                card.configure(fg_color=THEME["bg_streamer_card"], border_color=THEME["border"])
        if icon_lbl is not None and icon_lbl.winfo_exists():
            if is_open:
                icon_lbl.configure(
                    image=None,
                    text="✕",
                    text_color=("#B91C1C", "#F87171"),
                )
            else:
                compass = getattr(self, "_compass_cat_icon", None)
                icon_lbl.configure(
                    image=compass,
                    text="" if compass is not None else "+",
                    text_color=THEME["text_main"],
                )
        if txt_lbl is not None and txt_lbl.winfo_exists():
            if is_open:
                txt_lbl.configure(text="Chiudi", text_color=("#B91C1C", "#F87171"))
            else:
                txt_lbl.configure(text="Esplora", text_color=THEME["text_dim"])
    except Exception:
        pass


def _ensure_vods_archive_exit_button(self):
    """Assicura un tasto ben visibile per uscire dall'Archivio VOD nella testata di `vods_frame`."""
    try:
        vf = getattr(self, "vods_frame", None)
        if vf is None or not vf.winfo_exists():
            return
        hdr = None
        sm = getattr(self, "vods_sort_menu", None)
        if sm is not None and sm.winfo_exists():
            hdr = sm.master
        elif getattr(self, "vods_title_lbl", None) is not None and self.vods_title_lbl.winfo_exists():
            hdr = self.vods_title_lbl.master.master
        if hdr is None or not hdr.winfo_exists():
            return
        # Nascondi l'eventuale vecchio bottone '← Player' poco visibile E la barra di ricerca VOD in `vods_frame`
        for ch in list(hdr.winfo_children()):
            if ch is getattr(self, "_vods_exit_btn", None) or ch is sm:
                continue
            try:
                if isinstance(ch, ctk.CTkEntry):
                    if ch.winfo_manager():
                        ch.pack_forget()
                        ch.grid_forget()
                    continue
                is_old_back = False
                if hasattr(ch, "cget"):
                    try:
                        if "Player" in str(ch.cget("text") or ""):
                            is_old_back = True
                    except Exception:
                        pass
                if not is_old_back and hasattr(ch, "winfo_children"):
                    for sub in ch.winfo_children():
                        try:
                            if isinstance(sub, ctk.CTkEntry):
                                if sub.winfo_manager():
                                    sub.pack_forget()
                                    sub.grid_forget()
                            elif "Player" in str(sub.cget("text") or ""):
                                is_old_back = True
                                break
                        except Exception:
                            pass
                if is_old_back and ch.winfo_manager():
                    ch.pack_forget()
            except Exception:
                pass
        # Nascondi anche eventuali barre di ricerca dirette dentro `vods_frame`
        for s_attr in ("vods_search_entry", "vod_search_entry"):
            se = getattr(self, s_attr, None)
            if se is not None:
                try:
                    if se.winfo_exists() and se.winfo_manager():
                        se.pack_forget()
                        se.grid_forget()
                except Exception:
                    pass
        btn = getattr(self, "_vods_exit_btn", None)
        if btn is None or not btn.winfo_exists():
            def _exit_archive():
                try:
                    self._set_center_stage_scene("video")
                    self._layout_video_canvas(force=True)
                except Exception:
                    pass

            btn = ctk.CTkButton(
                hdr,
                text="✕  Esci dall'Archivio",
                width=148,
                height=32,
                corner_radius=9,
                fg_color="#C0392B",
                hover_color="#D94638",
                text_color="#FFFFFF",
                font=ctk.CTkFont("Segoe UI", 12, "bold"),
                command=_exit_archive,
            )
            self._vods_exit_btn = btn
        if not btn.winfo_manager():
            if sm is not None and sm.winfo_exists() and sm.winfo_manager():
                btn.pack(side="right", padx=(8, 0), before=sm)
            else:
                btn.pack(side="right", padx=(8, 0))
    except Exception:
        pass


def _redesigned_set_center_stage_scene(self, scene_name):
    from .home_view import hide_home_hero_pip, is_player_active_for_home_pip, refresh_home_dashboard, sync_home_hero_pip
    try:
        from .saved_vods import close_saved_vods_overlay
        close_saved_vods_overlay(self, restore_pip=False)
    except Exception:
        pass
    hf = getattr(self, "home_frame", None)
    rs = getattr(self, "right_sidebar", None)
    cs = getattr(self, "center_stage", None)
    # Se qualcuno esce da Categorie/Ricerca/VOD verso "video" ma non c'è alcuno stream/VOD attivo, torna su "home"!
    if scene_name == "video" and not str(getattr(self, "current_channel", "") or "").strip() and not getattr(self, "is_playing_vod", False):
        scene_name = "home"
    if scene_name == "home":
        want_pip = is_player_active_for_home_pip(self)
        ws_freeze = getattr(self, "workspace", None) or cs
        with frozen_redraw(ws_freeze):
            try:
                if getattr(self, "workspace", None) and self.workspace.winfo_exists():
                    self.workspace.configure(fg_color=THEME["bg_page"])
                if cs is not None and cs.winfo_exists():
                    cs.configure(fg_color=THEME["bg_page"])
            except Exception:
                pass
            if getattr(self, "is_multiview", False) and hasattr(self, "_exit_multiview_mode"):
                try:
                    self._exit_multiview_mode()
                except Exception:
                    pass
            self._center_scene = "home"
            self._categories_mode = False
            for w_attr in ("multiview_frame", "categories_frame", "search_frame", "vods_frame", "deck", "info_bar"):
                w_obj = getattr(self, w_attr, None)
                if w_obj is not None:
                    try:
                        if w_obj.winfo_exists() and w_obj.winfo_manager():
                            w_obj.pack_forget()
                    except Exception:
                        pass
            vs = getattr(self, "video_stage", None)
            if vs is not None and vs.winfo_exists():
                try:
                    if vs.winfo_manager() == "pack":
                        vs.pack_forget()
                    if not want_pip and vs.winfo_manager() == "place":
                        vs.place_forget()
                except Exception:
                    pass
            if not want_pip:
                hide_home_hero_pip(self, restore_pack=False)
            if rs is not None:
                try:
                    if rs.winfo_exists() and rs.winfo_manager():
                        rs.pack_forget()
                except Exception:
                    pass
            if cs is not None and cs.winfo_exists():
                try:
                    cs.pack_configure(padx=0, pady=0)
                except Exception:
                    pass
            if hf is not None and hf.winfo_exists():
                if not hf.winfo_manager():
                    hf.pack(side="top", fill="both", expand=True)
            # Calcola subito la larghezza finale reale di scroll_cnv mentre workspace è congelato:
            # così <Configure> NON innesca un secondo refresh ritardato e ZERO flash!
            try:
                self.update_idletasks()
            except Exception:
                pass
            # Aggiorna solo sezioni con firme cambiate dentro lo stesso frozen_redraw (ZERO flash!)
            refresh_home_dashboard(self, force=False)
            if want_pip:
                sync_home_hero_pip(self)
        _sync_cat_explore_tile(self, is_open=False)
        _sync_top_nav_styles(self)
        _sync_header_active_stream_pill(self)
        if want_pip:
            self.after(35, lambda: sync_home_hero_pip(self))
        return None

    # Uscita dalla scena Home: smonta il Mini-PiP Hero, nascondi home_frame e ripristina controlli/chat
    ws_freeze = getattr(self, "workspace", None) or cs
    with frozen_redraw(ws_freeze):
        hide_home_hero_pip(self, restore_pack=False)
        if hf is not None:
            try:
                if hf.winfo_exists() and hf.winfo_manager():
                    hf.pack_forget()
            except Exception:
                pass
        if cs is not None and cs.winfo_exists():
            try:
                stage_col = THEME["bg_stage"] if scene_name in ("video", "multiview") else THEME["bg_page"]
                cs.configure(fg_color=stage_col)
                if getattr(self, "workspace", None) and self.workspace.winfo_exists():
                    self.workspace.configure(fg_color=stage_col)
                if rs is not None and rs.winfo_exists():
                    rs.configure(fg_color=stage_col)
                cs.pack_configure(padx=(6, 10), pady=0)
            except Exception:
                pass
        if scene_name in ("video", "multiview"):
            if rs is not None and rs.winfo_exists() and bool(getattr(self, "chat_visible", True)):
                if not rs.winfo_manager() and not getattr(self, "is_gaming_mode", False):
                    try:
                        rs.pack(side="right", fill="y", before=cs)
                    except Exception:
                        rs.pack(side="right", fill="y")
            ib = getattr(self, "info_bar", None)
            dk = getattr(self, "deck", None)
            if ib is not None and ib.winfo_exists() and not ib.winfo_manager():
                ib.pack(side="bottom", fill="x", pady=(6, 12))
            if dk is not None and dk.winfo_exists() and not dk.winfo_manager():
                dk.pack(side="bottom", fill="x", pady=(6, 2))
        else:
            # Sfoglia / Ricerca / Archivio VOD: lascia spazio pieno senza deck/info_bar/chat se nessun video è a schermo
            for w_attr in ("deck", "info_bar"):
                w_obj = getattr(self, w_attr, None)
                if w_obj is not None:
                    try:
                        if w_obj.winfo_exists() and w_obj.winfo_manager():
                            w_obj.pack_forget()
                    except Exception:
                        pass
            if rs is not None:
                try:
                    if rs.winfo_exists() and rs.winfo_manager():
                        rs.pack_forget()
                except Exception:
                    pass
        res = _state.orig._orig_set_center_stage_scene(self, scene_name)
        # Se deck/info_bar erano nascosti (es. Categorie/Ricerca/VOD a piena pagina), _orig usa before=deck e puo'
        # saltare il pack: garantisci sempre che il frame della scena richiesta sia packato a pieno schermo!
        scene_attr_map = {
            "categories": "categories_frame",
            "search": "search_frame",
            "vods": "vods_frame",
            "video": "video_stage",
            "multiview": "multiview_frame",
        }
        tgt_w = getattr(self, scene_attr_map.get(scene_name, ""), None)
        if tgt_w is not None and tgt_w.winfo_exists() and not tgt_w.winfo_manager():
            tgt_w.pack(side="top", fill="both", expand=True, pady=(8, 8) if scene_name in ("categories", "search", "vods") else (10, 2))
    _sync_cat_explore_tile(self, is_open=(scene_name == "categories"))
    _sync_top_nav_styles(self)
    _sync_header_active_stream_pill(self)
    if scene_name == "search":
        try:
            self.after(25, self._on_search_frame_configure)
        except Exception:
            pass
    elif scene_name == "vods":
        _ensure_vods_archive_exit_button(self)
    return res


def _redesigned_render_categories_grid(self):
    with frozen_redraw(getattr(self, "categories_frame", None) or getattr(self, "cat_grid_scroll", None)):
        return _state.orig._orig_render_categories_grid(self)


def _redesigned_render_search_grid(self):
    with frozen_redraw(getattr(self, "search_frame", None) or getattr(self, "search_grid_scroll", None)):
        res = _state.orig._orig_render_search_grid(self)
        sc = getattr(self, "search_grid_scroll", None)
        if sc is not None and sc.winfo_exists():
            cols = max(1, int(getattr(self, "_search_grid_cols", 2) or 2))
            for c_i in range(cols, 6):
                try:
                    sc.grid_columnconfigure(c_i, weight=0, uniform="", minsize=0)
                except Exception:
                    pass
        return res


def _redesigned_render_vods_grid(self):
    _ensure_vods_archive_exit_button(self)
    with frozen_redraw(getattr(self, "vods_frame", None) or getattr(self, "vods_grid_scroll", None)):
        return _state.orig._orig_render_vods_grid(self)


def _redesigned_render_channel_cards_locked(self, *args, **kwargs):
    try:
        if int(getattr(self, "_sidebar_visible_limit", 0) or 0) < 25:
            self._sidebar_visible_limit = 25
    except Exception:
        self._sidebar_visible_limit = 25
    with frozen_redraw(getattr(self, "sidebar_card_shell", None) or getattr(self, "cards_scroll", None)):
        res = _state.orig._orig_render_channel_cards_locked(self, *args, **kwargs)
    try:
        from .home_view import schedule_home_refresh
        schedule_home_refresh(self, delay_ms=140)
    except Exception:
        pass
    return res


def _redesigned_render_vod_cards_locked(self, *args, **kwargs):
    with frozen_redraw(getattr(self, "sidebar_card_shell", None) or getattr(self, "cards_scroll", None)):
        return _state.orig._orig_render_vod_cards_locked(self, *args, **kwargs)


def _redesigned_build_inapp_menu_drawer(self):
    old_win = getattr(self, "_inapp_drawer_win", None)
    if old_win is not None:
        try:
            cancel_widget_anim(old_win)
            if old_win.winfo_exists():
                old_win.destroy()
        except Exception:
            pass
        self._inapp_drawer_win = None

    win = tk.Toplevel(self)
    win.withdraw()
    win.overrideredirect(True)
    win.configure(bg=_state.tk_color(_state.core.C_BG_SIDEBAR))
    win._deactivate_windows_window_header_manipulation = True
    try:
        win.transient(self)
    except Exception:
        pass
    self._inapp_drawer_win = win

    orig_ws = getattr(self, "workspace", None)
    self.workspace = win
    try:
        res = _state.orig._orig_build_inapp_menu_drawer(self)
    finally:
        self.workspace = orig_ws

    drawer = getattr(self, "inapp_drawer", None)
    if drawer is not None and drawer.winfo_exists():
        try:
            drawer.pack_propagate(False)
            drawer.grid_propagate(False)
            drawer.pack(fill="both", expand=True)
        except Exception:
            pass
    # Rimuove anche la tab "Raid" dalla barra tab del drawer (non più usata)
    raid_btn = getattr(self, "_inapp_tab_btns", {}).pop("Raid", None)
    if raid_btn is not None:
        try:
            raid_btn.pack_forget()
            raid_btn.destroy()
        except Exception:
            pass

    if not getattr(self, "_inapp_win_sync_bound", False):
        self._inapp_win_sync_bound = True

        def _on_root_cfg(e):
            if getattr(e, "widget", None) is self and getattr(self, "_inapp_menu_open", False):
                if not getattr(self, "_inapp_drawer_animating", False):
                    _position_inapp_drawer(self, offset_x=0)

        def _on_root_unmap(e):
            if getattr(e, "widget", None) is self:
                w_dr = getattr(self, "_inapp_drawer_win", None)
                if w_dr is not None and w_dr.winfo_exists():
                    try:
                        w_dr.withdraw()
                    except Exception:
                        pass

        def _on_root_map(e):
            if getattr(e, "widget", None) is self and getattr(self, "_inapp_menu_open", False):
                self.after_idle(lambda: _position_inapp_drawer(self, offset_x=0) if getattr(self, "_inapp_menu_open", False) else None)

        self.bind("<Configure>", _on_root_cfg, add="+")
        self.bind("<Unmap>", _on_root_unmap, add="+")
        self.bind("<Map>", _on_root_map, add="+")

    settle_layout(win)
    return res


def _redesigned_open_clip_dialog(self):
    was_open = bool(getattr(self, "_clip_studio_open", False))
    with frozen_redraw(getattr(self, "center_stage", None)):
        res = _state.orig._orig_open_clip_dialog(self)
    fr = getattr(self, "clip_studio_frame", None)
    if not was_open and fr is not None:
        try:
            if fr.winfo_exists():
                animate_border_pop(fr, flash_color=THEME["border_hover"], rest_color=THEME["border_glow"], duration_ms=220)
        except Exception:
            pass
    return res


def _is_pointer_inside_widget(widget, margin=6, region_fn=None):
    try:
        if widget is None or not widget.winfo_exists() or not widget.winfo_viewable():
            return False
        mx, my = widget.winfo_pointerxy()
        rx = int(widget.winfo_rootx())
        ry = int(widget.winfo_rooty())
        if callable(region_fn):
            bbox = region_fn()
            if not bbox:
                return False
            x0, y0, x1, y1 = bbox
            return (rx + x0 - margin) <= mx <= (rx + x1 + margin) and (ry + y0 - margin) <= my <= (ry + y1 + margin)
        rw = int(widget.winfo_width())
        rh = int(widget.winfo_height())
        if rw <= 2 or rh <= 2:
            return False
        return (rx - margin) <= mx <= (rx + rw + margin) and (ry - margin) <= my <= (ry + rh + margin)
    except Exception:
        return False


def _destroy_tooltip_now(app, tw):
    if tw is None:
        return
    try:
        reg = getattr(app, "_active_tooltips", None)
        if isinstance(reg, dict):
            reg.pop(tw, None)
    except Exception:
        pass
    cancel_widget_anim(tw)
    try:
        if tw.winfo_exists():
            tw.destroy()
    except Exception:
        pass


def _dismiss_all_tooltips(self):
    jobs = getattr(self, "_tooltip_pending_jobs", None)
    if isinstance(jobs, set):
        for jid in list(jobs):
            try:
                self.after_cancel(jid)
            except Exception:
                pass
        jobs.clear()
    reg = getattr(self, "_active_tooltips", None)
    if isinstance(reg, dict):
        for tw in list(reg.keys()):
            _destroy_tooltip_now(self, tw)
        reg.clear()
    if hasattr(self, "_hide_behind_live_tooltip"):
        try:
            self._hide_behind_live_tooltip()
        except Exception:
            pass


def _check_focus_dismiss_tooltips(app):
    try:
        from .player_hud import _is_app_or_hud_foreground
        if not _is_app_or_hud_foreground(app):
            _dismiss_all_tooltips(app)
    except Exception:
        pass


def _ensure_tooltip_watchdog(app):
    if getattr(app, "_tooltip_watchdog_job", None) is not None:
        return

    def _tick():
        app._tooltip_watchdog_job = None
        if not getattr(app, "app_running", True):
            _dismiss_all_tooltips(app)
            return
        reg = getattr(app, "_active_tooltips", None)
        if not isinstance(reg, dict) or not reg:
            return
        try:
            from .player_hud import _is_app_or_hud_foreground
            in_fg = _is_app_or_hud_foreground(app)
        except Exception:
            in_fg = True
        if not in_fg:
            _dismiss_all_tooltips(app)
            return
        for tw, (src_w, region_fn) in list(reg.items()):
            alive = False
            try:
                alive = bool(tw.winfo_exists())
            except Exception:
                alive = False
            if not alive:
                reg.pop(tw, None)
                continue
            if not _is_pointer_inside_widget(src_w, margin=8, region_fn=region_fn):
                _destroy_tooltip_now(app, tw)
        if reg:
            try:
                app._tooltip_watchdog_job = app.after(220, _tick)
            except Exception:
                app._tooltip_watchdog_job = None

    try:
        app._tooltip_watchdog_job = app.after(220, _tick)
    except Exception:
        app._tooltip_watchdog_job = None


def _register_tooltip_win(app, tw, src_widget, region_fn=None):
    reg = getattr(app, "_active_tooltips", None)
    if not isinstance(reg, dict):
        reg = {}
        app._active_tooltips = reg
    reg[tw] = (src_widget, region_fn)
    _ensure_tooltip_watchdog(app)


def _redesigned_bind_tooltip(self, widget, text):
    if widget is None:
        return
    widget._tooltip_text = text if callable(text) else str(text or "")
    if getattr(widget, "_tooltip_bound", False):
        return
    widget._tooltip_bound = True
    tip_win = {"w": None, "lbl": None, "txt": "", "hide_job": None}

    def _resolve_txt():
        raw = getattr(widget, "_tooltip_text", "")
        if callable(raw):
            try:
                raw = raw()
            except Exception:
                raw = ""
        return str(raw or "").strip()

    def _cancel_hide():
        hj = tip_win["hide_job"]
        tip_win["hide_job"] = None
        if hj is not None:
            try:
                self.after_cancel(hj)
            except Exception:
                pass

    def _hide_immediate(_e=None):
        _cancel_hide()
        tw = tip_win["w"]
        tip_win["w"] = None
        tip_win["lbl"] = None
        tip_win["txt"] = ""
        if tw is not None:
            _destroy_tooltip_now(self, tw)

    def _hide_now():
        tip_win["hide_job"] = None
        try:
            if widget.winfo_exists() and _is_pointer_inside_widget(widget, margin=2):
                return
        except Exception:
            pass
        tw = tip_win["w"]
        tip_win["w"] = None
        tip_win["lbl"] = None
        tip_win["txt"] = ""
        if tw is not None:
            def _done(win=tw):
                _destroy_tooltip_now(self, win)
            animate_toplevel_pop_out(tw, end_dy=8, duration_ms=80, on_done=_done)

    def _hide(_e=None):
        if tip_win["w"] is None:
            return
        _cancel_hide()
        try:
            # Breve check differito: evita falso Leave quando il cursore attraversa i sub-widget interni di CTkButton
            tip_win["hide_job"] = self.after(35, _hide_now)
        except Exception:
            _hide_now()

    def _place_tip(tw):
        tw.update_idletasks()
        tw_w = tw.winfo_reqwidth()
        tw_h = tw.winfo_reqheight()
        scr_w = self.winfo_screenwidth()
        x = widget.winfo_rootx() + (widget.winfo_width() // 2) - (tw_w // 2)
        x = max(8, min(x, scr_w - tw_w - 8))
        y = widget.winfo_rooty() - tw_h - 6
        if y < 8:
            y = widget.winfo_rooty() + widget.winfo_height() + 6
        tw.geometry(f"+{x}+{y}")

    def _show(_e=None):
        try:
            _cancel_hide()
            cur_txt = _resolve_txt()
            if not cur_txt or not widget.winfo_exists() or not widget.winfo_viewable():
                return
            # Se il tooltip è già visibile per questo widget, aggiorna il testo in-place senza ricrearlo!
            existing = tip_win["w"]
            if existing is not None:
                try:
                    if existing.winfo_exists():
                        if tip_win["txt"] == cur_txt:
                            return
                        lbl_ex = tip_win["lbl"]
                        if lbl_ex is not None and lbl_ex.winfo_exists():
                            lbl_ex.configure(text=cur_txt)
                            tip_win["txt"] = cur_txt
                            _place_tip(existing)
                            return
                except Exception:
                    pass
            from .player_hud import _is_app_or_hud_foreground
            if not _is_app_or_hud_foreground(self):
                return
            if not _is_pointer_inside_widget(widget, margin=6):
                return
            _dismiss_all_tooltips(self)
            tw = tk.Toplevel(self)
            tw.overrideredirect(True)
            tw.attributes("-topmost", True)
            tw.configure(bg=_state.tk_color(_state.core.C_BORDER))
            lbl = tk.Label(
                tw, text=cur_txt,
                bg=_state.tk_color(_state.core.C_BG_CARD),
                fg=_state.tk_color(_state.core.C_TEXT_MAIN),
                font=("Segoe UI", 9, "bold"), padx=8, pady=4, bd=0,
                wraplength=460, justify="left",
            )
            lbl.pack(padx=1, pady=1)
            _place_tip(tw)
            _make_win32_clickthrough(tw)
            tip_win["w"] = tw
            tip_win["lbl"] = lbl
            tip_win["txt"] = cur_txt
            _register_tooltip_win(self, tw, widget, None)
            animate_toplevel_pop_in(tw, start_dy=10, duration_ms=110, start_alpha=0.1)
        except Exception:
            pass

    def _refresh_if_hovered():
        try:
            if widget.winfo_exists() and _is_pointer_inside_widget(widget, margin=4):
                _show()
        except Exception:
            pass

    widget._refresh_tooltip_if_hovered = _refresh_if_hovered

    targets = [widget]
    inner_lbl = getattr(widget, "_label", None)
    if inner_lbl is not None and inner_lbl is not widget:
        targets.append(inner_lbl)
    for tgt in targets:
        try:
            tgt.bind("<Enter>", _show, add="+")
            tgt.bind("<Leave>", _hide, add="+")
            tgt.bind("<ButtonPress-1>", _hide_immediate, add="+")
            tgt.bind("<Destroy>", _hide_immediate, add="+")
        except Exception:
            pass


def _toggle_player_extra_menu(self, anchor_btn=None):
    """Menu ⋯ abolito: mantenuto come no-op per compatibilità."""
    return None

def _render_info_avatar_state(self):
    """Aggiorna avatar dell'info bar con anello viola (solo se lo streamer è LIVE) e cursore cliccabile in VOD."""
    lbl = getattr(self, "info_avatar_lbl", None)
    if lbl is None:
        return
    try:
        if not lbl.winfo_exists():
            return
    except Exception:
        return
    is_live = bool(getattr(self, "_info_streamer_is_live", False))
    is_vod = bool(getattr(self, "is_playing_vod", False))
    disp = str(getattr(self, "_info_streamer_disp", "") or getattr(self, "current_channel", "") or "T").strip()
    pil = getattr(self, "_info_avatar_pil", None)
    ring_c = THEME["accent"] if is_live else None
    img = _build_ring_avatar_ctk(pil, size=62, ring_color=ring_c, fallback_letter=disp[:1])
    if img is not None:
        self._info_avatar_img = img
        try:
            lbl.configure(image=img, cursor="hand2" if (is_vod and is_live) else "")
        except Exception:
            pass


def _info_avatar_click(self, _e=None):
    """Se siamo in un VOD e lo streamer è attualmente LIVE, cliccando sull'avatar apre subito la live."""
    try:
        if not getattr(self, "is_playing_vod", False):
            return
        if not getattr(self, "_info_streamer_is_live", False):
            return
        ch = str(getattr(self, "current_channel", "") or "").strip()
        if ch:
            self.start_live_stream(ch)
    except Exception:
        pass


def _info_open_vods_archive(self):
    """Apre l'Archivio VOD dello streamer corrente dal tasto nell'info bar."""
    ch = (getattr(self, "current_channel", "") or "").strip()
    if not ch:
        return
    try:
        from .saved_vods import close_saved_vods_overlay
        close_saved_vods_overlay(self)
    except Exception:
        pass
    try:
        if hasattr(self, "fetch_vods_for_channel"):
            self.fetch_vods_for_channel(ch)
    except Exception:
        pass


def _build_info_bar_widgets(self):
    left_wrap = ctk.CTkFrame(self.info_bar, fg_color="transparent")
    left_wrap.pack(side="left", fill="y", padx=(16, 14), pady=12)

    self._info_streamer_is_live = False
    self._info_streamer_disp = ""
    self._info_avatar_pil = None
    self._info_avatar_img = _build_ring_avatar_ctk(None, size=62, ring_color=None)
    self.info_avatar_lbl = ctk.CTkLabel(
        left_wrap, text="", image=self._info_avatar_img, width=62, height=62, fg_color="transparent"
    )
    self.info_avatar_lbl.pack_propagate(False)
    self.info_avatar_lbl.pack(anchor="center")

    def _avatar_hover_text():
        if bool(getattr(self, "is_playing_vod", False)) and bool(getattr(self, "_info_streamer_is_live", False)):
            nm = str(getattr(self, "_info_streamer_disp", "") or getattr(self, "current_channel", "") or "").strip()
            if nm:
                return f"{nm} è in Live! Aprire la live?"
        return ""

    self._attach_title_hover(self.info_avatar_lbl, _avatar_hover_text)
    for _av_w in (self.info_avatar_lbl,) + tuple(getattr(self.info_avatar_lbl, "winfo_children", lambda: [])()):
        try:
            _av_w.bind("<Button-1>", lambda e: _info_avatar_click(self, e), add="+")
            _av_w.bind("<Button-3>", lambda e: _info_open_streamer_context_menu(self, e), add="+")
        except Exception:
            pass

    right_wrap = ctk.CTkFrame(self.info_bar, fg_color="transparent")
    right_wrap.pack(side="right", fill="y", padx=(10, 16), pady=12)
    btn_row = ctk.CTkFrame(right_wrap, fg_color="transparent")
    btn_row.pack(anchor="center", expand=True)

    self.info_vods_btn = ctk.CTkButton(
        btn_row, text="Archivio VOD", width=98, height=32, corner_radius=8,
        fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_btn_sec_alt"],
        text_color=THEME["text_main"], border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11), command=self._info_open_vods_archive
    )
    self.info_vods_btn.pack(side="left", padx=(0, 6))

    self.info_fav_btn = ctk.CTkButton(
        btn_row, text=" Preferiti", width=92, height=32, corner_radius=8,
        fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_btn_sec_alt"],
        text_color=THEME["text_main"], border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11), command=self._info_toggle_fav
    )
    self.info_fav_btn.pack(side="left", padx=(0, 6))
    self._bind_tooltip(self.info_fav_btn, "Aggiungi o rimuovi dai Preferiti")
    self._sync_info_fav_btn_state = lambda: _sync_info_fav_btn_state(self)

    self.info_follow_btn = ctk.CTkButton(
        btn_row, text="Segui", width=78, height=32, corner_radius=8,
        fg_color=THEME["accent"], hover_color=THEME["accent_hover"], text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI Semibold", 11), command=self._info_toggle_follow
    )
    self.info_follow_btn.pack(side="left", padx=(0, 6))

    self.info_share_btn = ctk.CTkButton(
        btn_row, text="Condividi", width=80, height=32, corner_radius=8,
        fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_btn_sec_alt"],
        text_color=THEME["text_main"], border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11), command=self._info_share_channel
    )
    self.info_share_btn.pack(side="left")

    mid_wrap = ctk.CTkFrame(self.info_bar, fg_color="transparent")
    mid_wrap.pack(side="left", fill="both", expand=True, pady=10)

    name_row = ctk.CTkFrame(mid_wrap, fg_color="transparent")
    name_row.pack(fill="x", anchor="w")
    self.info_name_lbl = ctk.CTkLabel(
        name_row, text="Nessuno stream attivo", font=ctk.CTkFont("Segoe UI Semibold", 16),
        text_color=THEME["text_main"], anchor="w", cursor="hand2"
    )
    self.info_name_lbl.pack(side="left")
    self.info_verified_lbl = ctk.CTkLabel(
        name_row, text=" ✓", font=ctk.CTkFont("Segoe UI", 13, "bold"),
        text_color=THEME["accent"], fg_color="transparent", cursor="hand2"
    )
    self.info_verified_lbl.pack(side="left", padx=(3, 0))
    for _nm_parent in (self.info_name_lbl, self.info_verified_lbl):
        for _nm_w in (_nm_parent,) + tuple(getattr(_nm_parent, "winfo_children", lambda: [])()):
            try:
                _nm_w.bind("<Button-3>", lambda e: _info_open_streamer_context_menu(self, e), add="+")
            except Exception:
                pass

    self.info_title_lbl = ctk.CTkLabel(
        mid_wrap, text="Seleziona un canale dalla barra laterale",
        font=ctk.CTkFont("Segoe UI", 12), text_color=THEME["text_dim"], height=20, anchor="w", justify="left"
    )
    self.info_title_lbl.pack(fill="x", anchor="w", pady=(1, 4))
    self._attach_title_hover(self.info_title_lbl, lambda: getattr(self, "_info_full_title", ""))

    def _sched_refit_info_title(_e=None):
        job = getattr(self, "_info_title_fit_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        try:
            self._info_title_fit_job = self.after(24, self._refit_info_title)
        except Exception:
            self._refit_info_title()

    self.info_title_lbl.bind("<Configure>", _sched_refit_info_title, add="+")

    self.info_tags_row = ctk.CTkFrame(mid_wrap, fg_color="transparent", height=26)
    self.info_tags_row.pack(fill="x", anchor="w")

def _make_win32_clickthrough(win):
    """Rende una finestra tooltip Win32 completamente click-through così non intercetta mai i click."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        u32 = ctypes.windll.user32
        hwnd = int(u32.GetParent(int(win.winfo_id())) or win.winfo_id())
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_NOACTIVATE = 0x08000000
        style = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        u32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
    except Exception:
        pass


def _refit_info_title(self):
    """Renderizza il titolo con supporto completo a emoji/simboli Unicode e troncamento pulito (zero titoli doppi)."""
    try:
        self._info_title_fit_job = None
        full = getattr(self, "_info_full_title", "") or ""
        lbl = self.info_title_lbl
        if not lbl.winfo_exists():
            return
        raw_w = int(lbl.winfo_width() or 0)
        if raw_w <= 20:
            try:
                self._info_title_fit_job = self.after(25, self._refit_info_title)
            except Exception:
                pass
            avail = max(240, int(lbl.winfo_reqwidth() or 0) - 10, 420)
        else:
            avail = max(120, raw_w - 10)
        sig = (full, avail)
        if sig == getattr(self, "_last_info_title_sig", None):
            return
        self._last_info_title_sig = sig
        inner_tk = getattr(lbl, "_label", None)

        if _needs_rich_unicode_image(full):
            img = _render_unicode_rich_image(
                full, font_size=13, color=_state.tk_color(THEME["text_dim"]), max_width=avail, wrap=False
            )
            if img is not None:
                self._info_title_img = img
                if inner_tk is not None:
                    try:
                        inner_tk.configure(text="", image="")
                    except Exception:
                        pass
                lbl.configure(text="", image=img, compound="left")
                return

        self._info_title_img = None
        if inner_tk is not None:
            try:
                inner_tk.configure(image="")
            except Exception:
                pass
        lbl.configure(image=None)
        import tkinter.font as tkfont
        fnt = getattr(lbl, "_cached_tkfont", None)
        if fnt is None:
            fnt = tkfont.Font(font=lbl._label.cget("font"))
            lbl._cached_tkfont = fnt
        if fnt.measure(full) <= avail:
            txt = full
        else:
            lo, hi = 0, len(full)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if fnt.measure(full[:mid] + "…") <= avail:
                    lo = mid
                else:
                    hi = mid - 1
            txt = full[:lo].rstrip() + "…"
        if lbl.cget("text") != txt:
            lbl.configure(text=txt)
    except Exception:
        pass

def _attach_title_hover(self, widget, text_fn):
    state = {"tip": None, "job": None, "img": None}

    def _cancel_job():
        jid = state["job"]
        state["job"] = None
        if jid is not None:
            try:
                self.after_cancel(jid)
            except Exception:
                pass
            jobs = getattr(self, "_tooltip_pending_jobs", None)
            if isinstance(jobs, set):
                jobs.discard(jid)

    def _hide_immediate(_e=None):
        _cancel_job()
        tw = state["tip"]
        state["tip"] = None
        if tw is not None:
            _destroy_tooltip_now(self, tw)
        state["img"] = None

    def _hide(_e=None):
        _cancel_job()
        tw = state["tip"]
        state["tip"] = None
        if tw is not None:
            def _done(win=tw):
                _destroy_tooltip_now(self, win)
            animate_toplevel_pop_out(tw, end_dy=6, duration_ms=80, on_done=_done)
        state["img"] = None

    def _place(e, animate=False):
        if state["tip"] is not None:
            try:
                tw = state["tip"]
                if not tw.winfo_exists():
                    state["tip"] = None
                    return
                tw.update_idletasks()
                w = tw.winfo_reqwidth()
                h = tw.winfo_reqheight()
                scr_w = tw.winfo_screenwidth()
                scr_h = tw.winfo_screenheight()
                x = max(4, min(e.x_root - w // 2, scr_w - w - 4))
                y_above = e.y_root - h - 16
                if y_above >= 4:
                    y = y_above
                else:
                    y = min(scr_h - h - 4, e.y_root + 20)
                if animate:
                    tw.geometry(f"+{x}+{y}")
                    _make_win32_clickthrough(tw)
                    animate_toplevel_pop_in(tw, start_dy=10, duration_ms=110, start_alpha=0.1)
                elif getattr(tw, "_twixy_anim_job", None) is None:
                    tw.geometry(f"+{x}+{y}")
            except Exception:
                pass

    def _show(e):
        _cancel_job()
        try:
            if not widget.winfo_exists() or not widget.winfo_viewable():
                return
            from .player_hud import _is_app_or_hud_foreground
            if not _is_app_or_hud_foreground(self):
                return
            if not _is_pointer_inside_widget(widget, margin=6):
                return
        except Exception:
            return
        txt = (text_fn() or "").strip()
        if not txt:
            return
        _dismiss_all_tooltips(self)
        tw = ctk.CTkToplevel(self)
        tw.overrideredirect(True)
        tw.attributes("-topmost", True)
        tw.configure(fg_color=THEME["border"])
        box = ctk.CTkFrame(tw, fg_color=THEME["bg_card"], corner_radius=8)
        box.pack(padx=1, pady=1)
        if _needs_rich_unicode_image(txt):
            img = _render_unicode_rich_image(
                txt, font_size=12, color=_state.tk_color(THEME["text_main"]), max_width=440, wrap=True
            )
            if img is not None:
                state["img"] = img
                ctk.CTkLabel(box, text="", image=img, fg_color="transparent").pack(padx=10, pady=6)
            else:
                ctk.CTkLabel(
                    box, text=txt, font=ctk.CTkFont("Segoe UI", 12),
                    text_color=THEME["text_main"], wraplength=440, justify="left"
                ).pack(padx=10, pady=6)
        else:
            ctk.CTkLabel(
                box, text=txt, font=ctk.CTkFont("Segoe UI", 12),
                text_color=THEME["text_main"], wraplength=440, justify="left"
            ).pack(padx=10, pady=6)
        state["tip"] = tw
        _register_tooltip_win(self, tw, widget, None)
        _place(e, animate=True)

    def _enter(e):
        _hide_immediate()
        jid = self.after(380, lambda ev=e: _show(ev))
        state["job"] = jid
        jobs = getattr(self, "_tooltip_pending_jobs", None)
        if not isinstance(jobs, set):
            jobs = set()
            self._tooltip_pending_jobs = jobs
        jobs.add(jid)

    def _motion(e):
        _place(e)

    for w in (widget,) + tuple(getattr(widget, "winfo_children", lambda: [])()):
        w.bind("<Enter>", _enter, add="+")
        w.bind("<Leave>", _hide, add="+")
        w.bind("<Motion>", _motion, add="+")
        w.bind("<ButtonPress-1>", _hide_immediate, add="+")
        w.bind("<Destroy>", _hide_immediate, add="+")


_CAT_TOP5_FONT_CACHE = {}


def _get_cat_px_font(px_size):
    import tkinter.font as tkfont
    px = max(6, int(px_size))
    f = _CAT_TOP5_FONT_CACHE.get(px)
    if f is None:
        f = tkfont.Font(family="Segoe UI Semibold", size=-px, weight="bold")
        _CAT_TOP5_FONT_CACHE[px] = f
    return f


def recompute_top5_categories_uniform_font(self):
    """Ricalcola ogni volta la dimensione del font UNIFORME per tutte le Top 5 categorie in basso a sinistra:
    sceglie il font più grande possibile che permette anche al titolo categoria più lungo di entrare
    completamente nel proprio frame senza tagli orizzontali né tagli nella parte bassa (discendenti g/p/y/q)."""
    slots = list(getattr(self, "_cat_quick_slots", None) or [])[:5]
    if not slots:
        return
    try:
        sc = max(1.0, float(self._get_widget_scaling()))
    except Exception:
        sc = 1.0

    bg_hex = _state.tk_color(THEME["bg_streamer_card"])
    txt_hex = _state.tk_color(THEME["text_main"])

    canvases = []
    titles = []
    widths = []
    heights = []
    need_retry = False

    for sd in slots:
        cnv = sd.get("mq_canvas")
        if cnv is None or not cnv.winfo_exists():
            continue
        cw = int(cnv.winfo_width() or 0)
        ch = int(cnv.winfo_height() or 0)
        if cw <= 16 or ch <= 12:
            need_retry = True
            cw = max(cw, int(round(88 * sc)))
            ch = max(ch, int(round(28 * sc)))
        t_str = str(sd.get("disp_name") or "").strip()
        canvases.append((sd, cnv, cw, ch, t_str))
        widths.append(cw)
        heights.append(ch)
        if t_str:
            titles.append(t_str)

    if not canvases:
        return

    avail_w = max(36, min(widths) - 6)
    avail_h = max(16, min(heights) - 3)
    probe_cnv = canvases[0][1]

    max_px = min(avail_h - 2, max(15, int(round(14 * sc))))
    min_px = 6
    chosen_px = min_px
    use_wrap = True

    if titles:
        # 1) Se anche il titolo più lungo sta su 1 riga ad almeno ~10px*sc, preferisci 1 riga nitida;
        #    altrimenti trova il massimo font uniforme (su 1 o 2 righe centrate) che fa entrare TUTTI i 5 titoli senza taglio!
        best_single = 0
        for px in range(max_px, max(min_px, int(round(10 * sc))) - 1, -1):
            fnt = _get_cat_px_font(px)
            lh = int(fnt.metrics("ascent")) + int(fnt.metrics("descent"))
            if lh > avail_h:
                continue
            if all(fnt.measure(t) <= avail_w for t in titles):
                best_single = px
                break

        if best_single > 0:
            chosen_px = best_single
            use_wrap = False
        else:
            best_wrapped = min_px
            for px in range(max_px, min_px - 1, -1):
                fnt = _get_cat_px_font(px)
                fits_all = True
                for t in titles:
                    # Ogni singola parola deve entrare in larghezza senza mai spezzarsi o sbordare
                    words = [w for w in t.split() if w]
                    if any(fnt.measure(w) > avail_w for w in words):
                        fits_all = False
                        break
                    probe_cnv.delete("__fit_probe__")
                    iid_p = probe_cnv.create_text(
                        avail_w / 2.0, avail_h / 2.0,
                        text=t, font=fnt, width=avail_w, justify="center", anchor="center",
                        tags=("__fit_probe__",),
                    )
                    bb = probe_cnv.bbox(iid_p)
                    probe_cnv.delete("__fit_probe__")
                    if not bb:
                        continue
                    bw = bb[2] - bb[0]
                    bh = bb[3] - bb[1]
                    if bw > (avail_w + 2) or bh > avail_h:
                        fits_all = False
                        break
                if fits_all:
                    best_wrapped = px
                    break
            chosen_px = best_wrapped
            use_wrap = True

    uni_font = _get_cat_px_font(chosen_px)
    self._cat_top5_uniform_px = chosen_px

    for sd, cnv, cw, ch, t_str in canvases:
        try:
            # Disattiva eventuali vecchi timer marquee del core
            old_job = sd.get("_mq_job")
            if old_job is not None:
                try:
                    self.after_cancel(old_job)
                except Exception:
                    pass
                sd["_mq_job"] = None
            cnv.delete("all")
            if not t_str:
                continue
            item_w = (max(36, cw - 6)) if use_wrap else 0
            iid = cnv.create_text(
                cw / 2.0,
                ch / 2.0,
                text=t_str,
                font=uni_font,
                fill=txt_hex,
                width=item_w,
                justify="center",
                anchor="center",
            )
            bb = cnv.bbox(iid)
            if bb:
                # Centra esattamente il bounding-box reale (ascendenti + discendenti g/p/y/q) così non tocca MAI il bordo inferiore
                cur_mid_y = (bb[1] + bb[3]) / 2.0
                dy = (ch / 2.0) - cur_mid_y
                if abs(dy) >= 0.4:
                    cnv.move(iid, 0, dy)
        except Exception:
            pass

    if need_retry and getattr(self, "app_running", True):
        prev_r = getattr(self, "_cat_top5_retry_job", None)
        if prev_r is None:
            def _retry_fit():
                self._cat_top5_retry_job = None
                recompute_top5_categories_uniform_font(self)
            try:
                self._cat_top5_retry_job = self.after(55, _retry_fit)
            except Exception:
                self._cat_top5_retry_job = None


def _redesigned_setup_cat_slot(self, slot_dict):
    """Configura lo slot Top-5 categorie senza marquee scorrevole: ricalcola il font uniforme ad ogni resize/aggiornamento."""
    cnv = slot_dict.get("mq_canvas")
    if cnv is None:
        return
    slot_dict["_mq_job"] = None

    def _schedule_refit(ev=None):
        if ev is not None:
            sz = (int(getattr(ev, "width", 0) or 0), int(getattr(ev, "height", 0) or 0))
            if sz[0] > 16 and sz == slot_dict.get("_last_cfg_sz"):
                return
            if sz[0] > 16:
                slot_dict["_last_cfg_sz"] = sz
        pend = getattr(self, "_cat_top5_cfg_job", None)
        if pend is not None:
            try:
                self.after_cancel(pend)
            except Exception:
                pass
        def _run():
            self._cat_top5_cfg_job = None
            recompute_top5_categories_uniform_font(self)
        try:
            self._cat_top5_cfg_job = self.after(20, _run)
        except Exception:
            recompute_top5_categories_uniform_font(self)

    slot_dict["_mq_redraw"] = lambda: recompute_top5_categories_uniform_font(self)
    cnv.bind("<Configure>", _schedule_refit, add="+")


def _sync_cat_marquee_theme(self):
    bg_hex = _state.tk_color(THEME["bg_streamer_card"])
    txt_hex = _state.tk_color(THEME["text_main"])
    for slot in (getattr(self, "_cat_quick_slots", None) or []):
        try:
            card = slot.get("card")
            if card is not None and card.winfo_exists():
                card.configure(fg_color=THEME["bg_streamer_card"], border_color=THEME["border"])
            thumb = slot.get("thumb_lbl")
            if thumb is not None and thumb.winfo_exists():
                thumb.configure(fg_color=THEME["bg_btn_sec"])
            mq = slot.get("mq_canvas")
            if mq is not None and mq.winfo_exists():
                mq.configure(bg=bg_hex)
                for iid in mq.find_all():
                    if mq.type(iid) == "text":
                        mq.itemconfigure(iid, fill=txt_hex)
        except Exception:
            pass
    recompute_top5_categories_uniform_font(self)
    tile = getattr(self, "_cat_explore_tile", None)
    if tile:
        _sync_cat_explore_tile(self, is_open=bool(tile.get("is_open", False)))


def _create_theme_snapshot_curtain(self):
    """Cattura uno snapshot istantaneo (Win32 BitBlt ~4ms) dell'intera finestra + drawer e lo piazza sopra come tendina
    congelata: sotto la tendina tutti i ~300 widget CustomTkinter cambiano tema, poi la tendina sparisce in 1 solo frame!"""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt
        from PIL import Image, ImageTk

        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        root_hwnd = int(_win_toplevel_hwnd(self) or self.winfo_id() or 0)
        if not root_hwnd:
            return None
        crect = wt.RECT()
        if not u32.GetClientRect(root_hwnd, ctypes.byref(crect)):
            return None
        cw = int(crect.right - crect.left)
        ch = int(crect.bottom - crect.top)
        if cw < 100 or ch < 100:
            return None
        pt = wt.POINT(0, 0)
        if not u32.ClientToScreen(root_hwnd, ctypes.byref(pt)):
            return None
        cx, cy = int(pt.x), int(pt.y)

        hdc_scr = u32.GetDC(0)
        hdc_mem = g32.CreateCompatibleDC(hdc_scr)
        hbmp = g32.CreateCompatibleBitmap(hdc_scr, cw, ch)
        old = g32.SelectObject(hdc_mem, hbmp)
        SRCCOPY = 0x00CC0020
        g32.BitBlt(hdc_mem, 0, 0, cw, ch, hdc_scr, cx, cy, SRCCOPY)

        class _BMIH(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
            ]

        bmi = _BMIH()
        bmi.biSize = ctypes.sizeof(_BMIH)
        bmi.biWidth = cw
        bmi.biHeight = -ch
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        buf = ctypes.create_string_buffer(cw * ch * 4)
        g32.GetDIBits(hdc_mem, hbmp, 0, ch, buf, ctypes.byref(bmi), 0)
        g32.SelectObject(hdc_mem, old)
        g32.DeleteObject(hbmp)
        g32.DeleteDC(hdc_mem)
        u32.ReleaseDC(0, hdc_scr)

        pil_im = Image.frombuffer("RGBA", (cw, ch), buf, "raw", "BGRA", 0, 1).convert("RGB")
        curtain = tk.Toplevel(self)
        curtain.withdraw()
        curtain.overrideredirect(True)
        try:
            curtain.transient(self)
        except Exception:
            pass
        curtain._deactivate_windows_window_header_manipulation = True
        photo = ImageTk.PhotoImage(pil_im, master=curtain)
        lbl = tk.Label(curtain, image=photo, bd=0, highlightthickness=0)
        lbl._twixy_curtain_photo = photo
        lbl.pack(fill="both", expand=True)
        curtain.geometry(f"{cw}x{ch}+{cx}+{cy}")
        curtain.deiconify()
        curtain.lift()
        curtain.update()
        return curtain
    except Exception:
        return None


def _redesigned_apply_theme(self, mode):
    """Cambio tema 100% atomico in 1 singolo frame tramite tendina snapshot Win32 (zero onde/ridisegni graduali)."""
    if getattr(self, "_theme_switching", False):
        return None
    self._theme_switching = True
    _dismiss_all_tooltips(self)
    if hasattr(self, "_close_account_bubble"):
        try:
            self._close_account_bubble()
        except Exception:
            pass
    if hasattr(self, "close_emote_picker"):
        try:
            self.close_emote_picker()
        except Exception:
            pass

    curtain = None
    res = None
    try:
        try:
            self.update_idletasks()
        except Exception:
            pass
        # 1) Congela visivamente lo schermo corrente (finestra + drawer Impostazioni) con una tendina snapshot istantanea
        curtain = _create_theme_snapshot_curtain(self)

        win_dr = getattr(self, "_inapp_drawer_win", None)
        has_dr = bool(win_dr is not None and win_dr.winfo_exists() and getattr(self, "_inapp_menu_open", False))

        # 2) Esegui l'intero cambio tema dietro la tendina (invisibile all'utente)
        orig_fn = getattr(_state.orig, "_orig_apply_theme", None)
        if callable(orig_fn):
            res = orig_fn(self, mode)
        else:
            ctk.set_appearance_mode(mode)
            res = None

        try:
            from .cards_follow import _CARD_BG_CACHE
            _CARD_BG_CACHE.clear()
        except Exception:
            pass
        try:
            clear_theme_render_caches()
        except Exception:
            pass
        try:
            from .saved_vods import clear_saved_vods_icon_cache, refresh_saved_vods_ui, sync_save_vod_button
            clear_saved_vods_icon_cache()
            sync_save_vod_button(self)
            refresh_saved_vods_ui(self)
        except Exception:
            pass

        try:
            cb = getattr(self, "chat_box", None)
            if cb is not None and cb.winfo_exists():
                cb.configure(
                    bg=_state.tk_color(THEME["bg_chat"]),
                    fg=_state.tk_color(THEME["text_main"]),
                    insertbackground=_state.tk_color(THEME["text_main"]),
                )
        except Exception:
            pass

        _sync_cat_marquee_theme(self)

        try:
            sc = getattr(self, "cards_scroll", None)
            if sc is not None and sc.winfo_exists():
                sc.configure(fg_color=THEME["bg_shell"])
            if getattr(self, "is_multiview", False) and hasattr(self, "_render_multiview_sidebar_menu"):
                self._render_multiview_sidebar_menu()
            elif not getattr(self, "sidebar_locked", False) and hasattr(self, "_render_channel_cards_locked"):
                cur_tab = self.nav_var.get() if hasattr(self, "nav_var") else "Seguiti"
                if cur_tab == "Seguiti":
                    self._render_channel_cards_locked(list(getattr(self, "followed_data", None) or []), is_fav_tab=False, animate=False)
                else:
                    self._render_channel_cards_locked(list(getattr(self, "fav_data", None) or []), is_fav_tab=True, animate=False)
        except Exception:
            pass

        try:
            st_h = getattr(self, "_home_state", None)
            if isinstance(st_h, dict):
                for jk in ("refresh_job", "resize_job"):
                    if st_h.get(jk) is not None:
                        try:
                            self.after_cancel(st_h[jk])
                        except Exception:
                            pass
                        st_h[jk] = None
            scene = getattr(self, "_center_scene", "home")
            if scene == "home":
                from .home_view import refresh_home_dashboard, sync_home_hero_pip
                refresh_home_dashboard(self, force=True, theme_changed=True)
                if getattr(self, "_home_hero_pip_active", False):
                    sync_home_hero_pip(self)
            elif scene == "categories" and hasattr(self, "_render_categories_grid"):
                self._render_categories_grid()
            elif scene == "search" and hasattr(self, "_render_search_grid"):
                self._render_search_grid()
            elif scene == "vods" and hasattr(self, "_render_vods_grid"):
                self._render_vods_grid()
        except Exception:
            pass

        try:
            self._last_info_title_sig = None
            self._info_title_img = None
            self._refit_info_title()
            self._sync_info_bar_from_state()
        except Exception:
            pass

        try:
            from .hype_train import _apply_hype_execution_ui, _refresh_pinned_msg_label
            if getattr(self, "_hype_active_exec", None):
                _apply_hype_execution_ui(self, self._hype_active_exec)
            if getattr(self, "_pinned_active_msg", None):
                prefs = getattr(self, "_pinned_ui", None)
                if isinstance(prefs, dict):
                    prefs["msg_sig"] = None
                    _refresh_pinned_msg_label(self)
        except Exception:
            pass

        try:
            if win_dr is not None and win_dr.winfo_exists():
                win_dr.configure(bg=_state.tk_color(_state.core.C_BG_SIDEBAR))
            if has_dr and hasattr(self, "_switch_inapp_tab"):
                self._switch_inapp_tab(getattr(self, "_inapp_active_tab", "Account"))
        except Exception:
            pass

        try:
            from .info_sheet import refresh_info_sheet_theme
            refresh_info_sheet_theme(self)
        except Exception:
            pass

        try:
            from .watch_party import refresh_watch_party_theme
            refresh_watch_party_theme(self)
        except Exception:
            pass

        try:
            if hasattr(self, "_refresh_nav_tab_styles"):
                self._refresh_nav_tab_styles()
            if hasattr(self, "_update_deck_toggle_styles"):
                self._update_deck_toggle_styles()
            _sync_top_nav_styles(self)
            _sync_top_right_btn_states(self)
            av_ph = getattr(self, "_header_avatar_photo", None)
            dot_l = getattr(self, "account_dot_lbl", None)
            if av_ph is not None and dot_l is not None and dot_l.winfo_exists():
                dot_l.configure(image=av_ph, text="")
        except Exception:
            pass

        self._last_wp_sig = None
        self._refresh_wallpaper_surfaces()
        apply_win_titlebar_color(self)

        # 3) Forza il completamento al 100% del paint della finestra e del drawer PRIMA di togliere la tendina!
        try:
            self.update()
            if has_dr and win_dr is not None and win_dr.winfo_exists():
                win_dr.update()
                if curtain is not None and curtain.winfo_exists():
                    curtain.lift()
        except Exception:
            pass
    finally:
        # 4) Rimuovi la tendina in 1 solo istante: tutta la UI appare nel nuovo tema simultaneamente!
        if curtain is not None:
            try:
                if curtain.winfo_exists():
                    curtain.destroy()
            except Exception:
                pass
        self._theme_switching = False

    return res

def _sync_info_fav_btn_state(self):
    """Sincronizza aspetto e icona stella del tasto Preferiti nell'info bar dello streamer aperto."""
    btn = getattr(self, "info_fav_btn", None)
    if btn is None:
        return
    try:
        if not btn.winfo_exists():
            return
        ch_low = str(getattr(self, "current_channel", "") or "").strip().lower()
        favs = {str(f).strip().lower() for f in (self.config_data.get("favorites") or []) if str(f).strip()}
        is_fav = bool(ch_low and ch_low in favs)
        from .cards_follow import _build_ctx_menu_icon
        is_l = str(ctk.get_appearance_mode()).strip().lower() == "light"
        ico = _build_ctx_menu_icon(
            "star_filled" if is_fav else "star_outline",
            "#F59E0B" if (is_fav and is_l) else ("#FACC15" if is_fav else ("#64748B" if is_l else "#9492AE")),
            size=(14, 14),
        )
        if is_fav:
            btn.configure(
                text=" Preferito",
                image=ico,
                compound="left",
                fg_color=("#FEF3C7", "#2B2214"),
                hover_color=("#FDE68A", "#3B2E1A"),
                text_color=("#B45309", "#FACC15"),
                border_width=1,
                border_color=("#F59E0B", "#92400E"),
            )
            self._bind_tooltip(btn, "Rimuovi dai Preferiti")
        else:
            btn.configure(
                text=" Preferiti",
                image=ico,
                compound="left",
                fg_color=THEME["bg_btn_sec"],
                hover_color=THEME["bg_btn_sec_alt"],
                text_color=THEME["text_main"],
                border_width=0,
                border_color=THEME["border"],
            )
            self._bind_tooltip(btn, "Aggiungi ai Preferiti")
    except Exception:
        pass


def _info_toggle_fav(self):
    """Aggiunge o rimuove lo streamer aperto dai Preferiti, sincronizzando Home, Sidebar e menu."""
    ch = str(getattr(self, "current_channel", "") or "").strip()
    if not ch:
        return
    ch_low = ch.lower()
    item = dict(getattr(self, "current_stream_info", None) or {})
    item["login"] = ch_low
    item.setdefault("name", ch)
    item.setdefault("display_name", str(getattr(self, "_info_streamer_disp", "") or ch))
    item.setdefault("is_live", bool(getattr(self, "_info_streamer_is_live", False) or not getattr(self, "is_playing_vod", False)))
    try:
        from .home_view import _toggle_home_card_favorite
        _toggle_home_card_favorite(self, item)
    except Exception:
        try:
            favs = list(self.config_data.get("favorites") or [])
            cur_l = [str(f).strip().lower() for f in favs]
            if ch_low in cur_l:
                favs = [f for f in favs if str(f).strip().lower() != ch_low]
            else:
                favs.append(ch_low)
            self.config_data["favorites"] = favs
            if hasattr(self, "save_config"):
                self.save_config()
        except Exception:
            pass
    _sync_info_fav_btn_state(self)

def _info_toggle_follow(self):
    ch = (getattr(self, "current_channel", "") or "").strip()
    if not ch:
        return
    self._perform_follow_toggle(ch)

def _build_share_vod_icon(size=(15, 15)):
    """Icona vettoriale nitida 'Condividi' (3 nodi connessi) in stile nativo Twixy."""
    try:
        from PIL import Image, ImageDraw
        w, h = size
        s = 4
        iw, ih = w * s, h * s

        def _render(col):
            im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            # 3 nodi: sinistra centro, destra alto, destra basso
            p_l = (int(iw * 0.24), int(ih * 0.50))
            p_tr = (int(iw * 0.76), int(ih * 0.22))
            p_br = (int(iw * 0.76), int(ih * 0.78))
            lw = max(2, int(s * 1.6))
            d.line([p_l, p_tr], fill=col, width=lw)
            d.line([p_l, p_br], fill=col, width=lw)
            r = max(4, int(s * 2.15))
            for cx, cy in (p_l, p_tr, p_br):
                d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
            return im.resize((w, h), Image.Resampling.LANCZOS)

        return ctk.CTkImage(
            light_image=_render((30, 41, 59, 255)),
            dark_image=_render((226, 232, 240, 255)),
            size=(w, h),
        )
    except Exception:
        return None


def _build_share_check_icon(size=(15, 15)):
    """Icona spunta bianca nitida (V di conferma) per stato 'Testo copiato.' del tasto condividi."""
    try:
        from PIL import Image, ImageDraw
        w, h = size
        s = 4
        iw, ih = w * s, h * s
        im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        col = (255, 255, 255, 255)
        lw = max(3, int(s * 2.1))
        p1 = (int(iw * 0.18), int(ih * 0.53))
        p2 = (int(iw * 0.42), int(ih * 0.76))
        p3 = (int(iw * 0.84), int(ih * 0.25))
        d.line([p1, p2], fill=col, width=lw, joint="curve")
        d.line([p2, p3], fill=col, width=lw, joint="curve")
        r = lw // 2
        for cx, cy in (p1, p2, p3):
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
        final = im.resize((w, h), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=final, dark_image=final, size=(w, h))
    except Exception:
        return None


def _share_current_vod_link(app):
    """In Live copia il link della live; in VOD copia il link del VOD con conferma visiva pulita (3s)."""
    btn = getattr(app, "share_vod_btn", None)

    def _copy_and_flash(url):
        if not url:
            return
        try:
            app.clipboard_clear()
            app.clipboard_append(url)
            prev_job = getattr(app, "_share_vod_restore_job", None)
            if prev_job is not None:
                try:
                    app.after_cancel(prev_job)
                except Exception:
                    pass
                app._share_vod_restore_job = None

            app._share_vod_copied_active = True
            if btn is not None and btn.winfo_exists():
                chk_ico = getattr(app, "_icon_share_check", None) or _build_share_check_icon(size=(15, 15))
                app._icon_share_check = chk_ico
                btn.configure(
                    text="",
                    image=chk_ico,
                    fg_color="#10B981",
                    hover_color="#059669",
                )
                ref_fn = getattr(btn, "_refresh_tooltip_if_hovered", None)
                if callable(ref_fn):
                    app.after(20, ref_fn)

                def _restore():
                    app._share_vod_restore_job = None
                    app._share_vod_copied_active = False
                    try:
                        if btn.winfo_exists():
                            btn.configure(
                                text="",
                                image=getattr(app, "_icon_share_vod", None),
                                fg_color=THEME["bg_btn_sec"],
                                hover_color=THEME["bg_btn_sec_alt"],
                            )
                            rf = getattr(btn, "_refresh_tooltip_if_hovered", None)
                            if callable(rf):
                                rf()
                    except Exception:
                        pass

                app._share_vod_restore_job = app.after(3000, _restore)
        except Exception:
            pass

    if getattr(app, "is_playing_vod", False):
        vi = getattr(app, "_current_vod_info", None) or {}
        vid = str(getattr(app, "current_vod_id", "") or vi.get("id") or "").strip()
        url = str(vi.get("url") or "").strip() or (f"https://www.twitch.tv/videos/{vid}" if vid else "")
        if url:
            _copy_and_flash(url)
            return

    # In live copia direttamente il link della live su Twitch
    ch = str(getattr(app, "current_channel", "") or "").strip().lower()
    if ch:
        _copy_and_flash(f"https://www.twitch.tv/{ch}")


def _info_open_streamer_context_menu(self, event):
    """Apre sul frame info in basso (click destro su avatar o nome) lo stesso menu contestuale della sidebar."""
    ch = str(getattr(self, "current_channel", "") or "").strip().lower()
    if not ch or not hasattr(self, "_open_redesign_card_dots_menu"):
        return
    item = {"login": ch, "display_name": ch, "is_live": False}
    for pool in (
        getattr(self, "fav_data", None) or [],
        getattr(self, "followed_data", None) or [],
        getattr(self, "search_data", None) or [],
        getattr(self, "category_streams_data", None) or [],
    ):
        for it in pool:
            if isinstance(it, dict) and str(it.get("login") or "").strip().lower() == ch:
                item.update(it)
                break
        if item.get("id") or item.get("user_id") or item.get("is_live"):
            break
    cur_si = getattr(self, "current_stream_info", None)
    if isinstance(cur_si, dict):
        si_owner = str(cur_si.get("login") or cur_si.get("channel") or "").strip().lower()
        if not si_owner or si_owner == ch:
            for k, v in cur_si.items():
                if v not in (None, ""):
                    item[k] = v
    item["login"] = ch
    if not getattr(self, "is_playing_vod", False):
        item["is_live"] = True
    elif bool(getattr(self, "_info_streamer_is_live", False)):
        item["is_live"] = True
    try:
        self._open_redesign_card_dots_menu((int(event.x_root), int(event.y_root)), item)
    except Exception:
        pass


def _info_share_channel(self):
    url = ""
    if getattr(self, "is_playing_vod", False):
        vi = getattr(self, "_current_vod_info", None) or {}
        vid = str(getattr(self, "current_vod_id", "") or vi.get("id") or "").strip()
        url = str(vi.get("url") or "").strip() or (f"https://www.twitch.tv/videos/{vid}" if vid else "")
    if not url:
        ch = (getattr(self, "current_channel", "") or "").strip()
        if not ch:
            return
        url = f"https://www.twitch.tv/{ch}"
    try:
        self.clipboard_clear()
        self.clipboard_append(url)
        self.info_share_btn.configure(text="Copiato!")
        self.after(1600, lambda: self.info_share_btn.configure(text="Condividi"))
    except Exception:
        pass

def _apply_follow_btn_state(self, login_name):
    if not getattr(self, "info_follow_btn", None):
        return
    ch = (getattr(self, "current_channel", "") or "").strip().lower()
    if ch != str(login_name or "").strip().lower():
        return
    followed = self._is_channel_followed(ch)
    self.info_follow_btn.configure(
        text="Seguito ✓" if followed else "Segui",
        fg_color=THEME["bg_btn_sec_alt"] if followed else THEME["accent"],
        hover_color="#7F1D1D" if followed else THEME["accent_hover"],
    )

def _sync_info_bar_from_state(self):
    try:
        _sync_chat_vod_lock_state(self)
    except Exception:
        pass
    if getattr(self, "is_gaming_mode", False):
        return
    if not getattr(self, "info_name_lbl", None):
        return
    ch = (getattr(self, "current_channel", "") or "").strip()
    if not ch:
        return
    ch_low = ch.lower()
    info = {}
    for pool in (
        getattr(self, "fav_data", []),
        getattr(self, "followed_data", []),
        getattr(self, "search_data", []),
        getattr(self, "category_streams_data", []),
    ):
        for it in (pool or []):
            if str(it.get("login", "")).lower() == ch_low:
                info = it
                break
        if info:
            break
    stream_info = getattr(self, "current_stream_info", None)
    if isinstance(stream_info, dict):
        si_owner = str(stream_info.get("login") or stream_info.get("channel") or "").strip().lower()
        # Evita di mescolare titolo/gioco di una live o VOD precedente sul canale corrente
        if not si_owner or si_owner == ch_low:
            merged = dict(info)
            merged.update({k: v for k, v in stream_info.items() if v})
            info = merged

    is_vod = bool(getattr(self, "is_playing_vod", False))
    disp = str(info.get("display_name") or ch).strip()
    game = str(info.get("game") or "").strip()
    title = str(info.get("title") or "").strip()
    viewers = info.get("viewers") or 0
    tags = list(info.get("tags") or [])

    self.info_name_lbl.configure(text=disp)
    if game and title:
        g_low, t_low = game.lower(), title.lower()
        if t_low == g_low or t_low.startswith(g_low + " •") or t_low.startswith(g_low + "  •"):
            sub_parts = [title]
        elif g_low in ("live", "archivio vod") and title:
            sub_parts = [title]
        else:
            sub_parts = [game, title]
    else:
        sub_parts = [p for p in (game, title) if p]
    new_full = "  •  ".join(sub_parts) if sub_parts else f"twitch.tv/{ch}"
    if new_full != getattr(self, "_info_full_title", None):
        self._info_full_title = new_full
        self._last_info_title_sig = None
        self._info_title_img = None
        try:
            inner_tk = getattr(self.info_title_lbl, "_label", None)
            if inner_tk is not None:
                inner_tk.configure(image="", text="")
            self.info_title_lbl.configure(image=None, text="")
        except Exception:
            pass
    self._refit_info_title()

    if getattr(self, "viewers_pill", None):
        if viewers:
            self.viewers_pill.configure(text=f" {_format_viewers_compact(viewers)}")
        self.viewers_pill.pack_forget()

    if hasattr(self, "_update_live_badge_state"):
        self._update_live_badge_state()
    elif getattr(self, "badge_live_lbl", None):
        self.badge_live_lbl.configure(
            text="VOD" if is_vod else "LIVE",
            fg_color=THEME["accent"] if is_vod else THEME["live_red"],
            text_color="#FFFFFF",
        )

    if getattr(self, "chat_header_lbl", None):
        self.chat_header_lbl.configure(text="Chat")
    if getattr(self, "chat_channel_sub_lbl", None):
        self.chat_channel_sub_lbl.configure(text=f"  {ch}")

    # Stato Segui reale da Twitch (query GQL in background) + stato Preferiti sincronizzato
    _sync_info_fav_btn_state(self)
    self._apply_follow_btn_state(ch)
    self._refresh_follow_state_async(ch)

    for child in self.info_tags_row.winfo_children():
        child.destroy()
    for tg in tags[:5]:
        ctk.CTkLabel(
            self.info_tags_row, text=str(tg), height=22, corner_radius=6,
            fg_color=THEME["bg_tag"], text_color=THEME["text_dim"],
            font=ctk.CTkFont("Segoe UI", 11), padx=8
        ).pack(side="left", padx=(0, 5))

    # Stato LIVE + avatar con cerchio viola (solo se lo streamer è attualmente in live!)
    self._info_streamer_disp = disp
    local_is_live = (not is_vod) or bool(info.get("is_live"))
    prev_ch = str(getattr(self, "_info_avatar_ch", "") or "")
    if prev_ch != ch_low:
        self._info_avatar_ch = ch_low
        self._info_avatar_pil = None
        self._info_streamer_is_live = local_is_live
    elif not is_vod:
        self._info_streamer_is_live = True

    if not hasattr(self, "_redesign_avatar_cache"):
        self._redesign_avatar_cache = {}
    if not hasattr(self, "_redesign_avatar_pil_cache"):
        self._redesign_avatar_pil_cache = {}
    avatar_url = info.get("avatar_url") or self._redesign_avatar_cache.get(ch_low, "")
    if avatar_url:
        self._redesign_avatar_cache[ch_low] = avatar_url
        cached_pil = self._redesign_avatar_pil_cache.get(avatar_url)
        if cached_pil is not None:
            self._info_avatar_pil = cached_pil
    _render_info_avatar_state(self)

    def _download_avatar_pil_async(u_dl, channel_login=ch_low):
        if not u_dl:
            return
        if u_dl in self._redesign_avatar_pil_cache:
            def _apply_cached():
                if (getattr(self, "current_channel", "") or "").strip().lower() == channel_login:
                    self._info_avatar_pil = self._redesign_avatar_pil_cache[u_dl]
                    _render_info_avatar_state(self)
            self._safe_ui(_apply_cached) if hasattr(self, "_safe_ui") else self.after(0, _apply_cached)
            return
        import io as _io, threading as _th, requests as _req
        from PIL import Image as _PILImg
        def _dl_w():
            pil_out = None
            try:
                r_av = _req.get(u_dl, timeout=4.5)
                if r_av.status_code == 200 and r_av.content:
                    pil_out = _PILImg.open(_io.BytesIO(r_av.content)).convert("RGBA")
            except Exception:
                pil_out = None
            if pil_out is not None:
                self._redesign_avatar_pil_cache[u_dl] = pil_out
                def _apply_dl():
                    if (getattr(self, "current_channel", "") or "").strip().lower() == channel_login:
                        self._info_avatar_pil = pil_out
                        _render_info_avatar_state(self)
                if hasattr(self, "_safe_ui"):
                    self._safe_ui(_apply_dl)
                else:
                    try:
                        self.after(0, _apply_dl)
                    except Exception:
                        pass
        _th.Thread(target=_dl_w, daemon=True).start()

    if avatar_url and self._info_avatar_pil is None:
        _download_avatar_pil_async(avatar_url, ch_low)

    # Verifica asincrona stato LIVE reale (e avatar se mancante) su Twitch GQL (throttled per canale/modalità)
    now_chk = time.monotonic()
    chk_sig = (ch_low, bool(is_vod))
    last_chk = getattr(self, "_info_live_status_chk", None)
    need_gql = (not avatar_url) or (
        is_vod and (last_chk is None or last_chk[0] != chk_sig or (now_chk - float(last_chk[1])) >= 30.0)
    )
    if need_gql and hasattr(self, "engine") and ch:
        self._info_live_status_chk = (chk_sig, now_chk)
        def _fetch_live_and_av_bg(channel_login=ch_low, want_vod=is_vod):
            try:
                res = self.engine.gql_post(
                    {"query": f'query {{ user(login: "{channel_login}") {{ profileImageURL(width: 150) stream {{ id }} }} }}'},
                    use_auth=False,
                )
                u_obj = ((res or {}).get("data") or {}).get("user") or {}
                u_url = str(u_obj.get("profileImageURL") or "").strip()
                live_now = bool((u_obj.get("stream") or {}).get("id"))
                def _apply_gql():
                    if (getattr(self, "current_channel", "") or "").strip().lower() != channel_login:
                        return
                    if want_vod and bool(getattr(self, "is_playing_vod", False)):
                        self._info_streamer_is_live = live_now
                    elif not getattr(self, "is_playing_vod", False):
                        self._info_streamer_is_live = True
                    if u_url:
                        self._redesign_avatar_cache[channel_login] = u_url
                        if self._info_avatar_pil is None:
                            _download_avatar_pil_async(u_url, channel_login)
                    _render_info_avatar_state(self)
                if hasattr(self, "_safe_ui"):
                    self._safe_ui(_apply_gql)
                else:
                    try:
                        self.after(10, _apply_gql)
                    except Exception:
                        pass
            except Exception:
                pass
        import threading
        threading.Thread(target=_fetch_live_and_av_bg, daemon=True).start()

def _redesigned_build_chat_sidebar(self):
    if getattr(self, "_wp_sidebar_prebuilt", False) and getattr(self, "chat_panel_inner", None) is not None:
        panel = self.chat_panel_inner
        self._wp_sidebar_prebuilt = False
    else:
        panel = ctk.CTkFrame(
            self.right_sidebar, fg_color=THEME["bg_chat"], corner_radius=12,
            border_width=1, border_color=THEME["border"]
        )
        panel.pack(fill="both", expand=True, padx=(4, 12), pady=(10, 12))
        self.chat_panel_inner = panel
        self.chat_shell = panel

        from .watch_party import build_watch_party_sidebar_ui
        build_watch_party_sidebar_ui(self, panel)

    # Header minimale compatto su una riga + separatore sottile 1px
    chat_hdr = ctk.CTkFrame(panel, fg_color="transparent", height=40, corner_radius=0)
    chat_hdr.pack(fill="x", padx=12, pady=(8, 4))
    chat_hdr.pack_propagate(False)
    self.chat_hdr = chat_hdr

    hdr_top = ctk.CTkFrame(chat_hdr, fg_color="transparent")
    hdr_top.pack(fill="both", expand=True)
    self.chat_header_lbl = ctk.CTkLabel(
        hdr_top, text="Chat", font=ctk.CTkFont("Segoe UI Semibold", 14),
        text_color=THEME["text_main"], anchor="w"
    )
    self.chat_header_lbl.pack(side="left")

    self.chat_channel_sub_lbl = ctk.CTkLabel(
        hdr_top, text="",
        font=ctk.CTkFont("Segoe UI", 12), text_color=THEME["text_dim"], anchor="w"
    )
    self.chat_channel_sub_lbl.pack(side="left", padx=(4, 0))

    ctk.CTkButton(
        hdr_top, text="Pulisci", width=52, height=26, corner_radius=7,
        fg_color="transparent", hover_color=THEME["bg_btn_sec"],
        text_color=THEME["text_dim"], border_width=0,
        font=ctk.CTkFont("Segoe UI", 11), command=self.clear_chat
    ).pack(side="right")

    from .hype_train import (
        _build_hype_train_banner,
        _dismiss_current_poll_banner,
        _dismiss_current_pred_banner,
        restore_all_chat_top_banners,
    )

    self.chat_top_restore_btn = ctk.CTkButton(
        hdr_top,
        text="📌 Mostra",
        width=84,
        height=25,
        corner_radius=7,
        fg_color=("#EDE9FE", "#211E3A"),
        hover_color=THEME["accent"],
        text_color=("#5B21B6", "#C4B8F8"),
        border_width=1,
        border_color=("#C4B5FD", "#3C3468"),
        font=ctk.CTkFont("Segoe UI Semibold", 11),
        command=lambda: restore_all_chat_top_banners(self),
    )
    self._bind_tooltip(
        self.chat_top_restore_btn,
        "Mostra nuovamente in alto gli avvisi chiusi (Messaggi fissati, Sondaggi, Bet, Treni)",
    )

    ctk.CTkFrame(panel, fg_color=THEME["border"], height=1, corner_radius=0).pack(fill="x", padx=12, pady=(0, 2))

    # Banner Hype Train / Treno del Tesoro / Golden Kappa + Messaggi Fissati (in cima alla chat)
    _build_hype_train_banner(self, panel)

    # Multi-Live switcher & Poll/Bet banners (stile Minimal Obsidian Slate + chiudibili e ripristinabili dall'alto)
    self.mv_chat_switcher = ctk.CTkFrame(
        panel, fg_color=THEME["bg_card"], corner_radius=8, border_width=1, border_color=THEME["border"]
    )
    self.poll_banner = ctk.CTkFrame(
        panel, fg_color=THEME["bg_streamer_card"], corner_radius=10, border_width=1, border_color=THEME["border_hover"]
    )
    poll_hdr = ctk.CTkFrame(self.poll_banner, fg_color="transparent")
    poll_hdr.pack(fill="x", padx=8, pady=(6, 2))
    ctk.CTkButton(
        poll_hdr, text="×", width=20, height=20, corner_radius=6,
        fg_color="transparent", hover_color=("#FECACA", "#471D28"),
        text_color=THEME["text_dim"], font=ctk.CTkFont("Segoe UI", 13, "bold"),
        command=lambda: _dismiss_current_poll_banner(self),
    ).pack(side="right", padx=(4, 0), anchor="n")
    self.poll_title_lbl = ctk.CTkLabel(
        poll_hdr, text="📊 SONDAGGIO IN CORSO",
        font=ctk.CTkFont("Segoe UI Semibold", 11), text_color=("#B45309", "#FBBF24"),
        anchor="w", justify="left", wraplength=256,
    )
    self.poll_title_lbl.pack(side="left", fill="x", expand=True)
    self.poll_choices_lbl = ctk.CTkLabel(
        self.poll_banner, text="", font=ctk.CTkFont("Segoe UI", 10),
        text_color=THEME["text_main"], justify="left", anchor="w", wraplength=284,
    )
    self.poll_choices_lbl.pack(fill="x", padx=8, pady=(0, 5))
    self.poll_vote_row = ctk.CTkFrame(self.poll_banner, fg_color="transparent")

    self.bet_banner = ctk.CTkFrame(
        panel, fg_color=THEME["bg_streamer_card"], corner_radius=10, border_width=1, border_color=THEME["border_hover"]
    )
    bet_hdr = ctk.CTkFrame(self.bet_banner, fg_color="transparent")
    bet_hdr.pack(fill="x", padx=8, pady=(6, 2))
    ctk.CTkButton(
        bet_hdr, text="×", width=20, height=20, corner_radius=6,
        fg_color="transparent", hover_color=("#FECACA", "#471D28"),
        text_color=THEME["text_dim"], font=ctk.CTkFont("Segoe UI", 13, "bold"),
        command=lambda: _dismiss_current_pred_banner(self),
    ).pack(side="right", padx=(4, 0), anchor="n")
    self.bet_title_lbl = ctk.CTkLabel(
        bet_hdr, text="🔮 BET IN CORSO",
        font=ctk.CTkFont("Segoe UI Semibold", 11), text_color=("#4F46E5", "#93C5FD"),
        anchor="w", justify="left", wraplength=256,
    )
    self.bet_title_lbl.pack(side="left", fill="x", expand=True)
    self.bet_choices_lbl = ctk.CTkLabel(
        self.bet_banner, text="", font=ctk.CTkFont("Segoe UI", 10),
        text_color=THEME["text_main"], justify="left", anchor="w", wraplength=284,
    )
    self.bet_choices_lbl.pack(fill="x", padx=8, pady=(0, 5))
    self.bet_action_row = ctk.CTkFrame(self.bet_banner, fg_color="transparent")
    self._bet_stake_val = 50
    self._announced_poll_sig = None
    self._announced_pred_sig = None
    self._last_poll_render_sig = None
    self._last_pred_render_sig = None
    self._voted_poll_ids = set()
    self._bet_event_ids = set()
    self._poll_dismissed_ids = set()
    self._pred_dismissed_ids = set()

    self.points_bar = ctk.CTkFrame(panel, fg_color="transparent", height=32, corner_radius=0)
    self.points_bar.pack(fill="x", side="bottom", padx=10, pady=(0, 8))
    self.points_bar.pack_propagate(False)

    self.points_btn = ctk.CTkButton(
        self.points_bar, text=" Punti canale", image=self._icon_coins, compound="left",
        height=28, corner_radius=8, fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_btn_sec_alt"],
        text_color=THEME["text_dim"], border_width=0,
        font=ctk.CTkFont("Segoe UI Semibold", 11), command=self.open_channel_points_dialog
    )
    self.points_btn.pack(fill="x", expand=True)

    chat_bottom = ctk.CTkFrame(panel, fg_color="transparent", height=42, corner_radius=0)
    chat_bottom.pack(fill="x", side="bottom", padx=10, pady=(4, 4))
    chat_bottom.pack_propagate(False)
    self.chat_bottom = chat_bottom

    self.chat_entry = ctk.CTkEntry(
        chat_bottom, placeholder_text="Scrivi in chat...",
        fg_color=THEME["bg_btn_sec"], border_width=1, border_color=THEME["border"],
        text_color=THEME["text_main"], placeholder_text_color=THEME["text_dim"],
        height=34, corner_radius=9, font=ctk.CTkFont("Segoe UI", 12)
    )
    self.chat_entry.pack(side="left", fill="x", expand=True, padx=(0, 5), pady=4)
    self.chat_entry.bind("<Return>", lambda _e: None if getattr(self, "is_playing_vod", False) else self.send_chat())

    self.emote_btn = ctk.CTkButton(
        chat_bottom, text="", image=self._icon_emote, width=32, height=34, corner_radius=8,
        fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_btn_sec_alt"],
        text_color=THEME["text_main"], border_width=0,
        command=lambda: None if getattr(self, "is_playing_vod", False) else self.open_emote_picker()
    )
    self.emote_btn.pack(side="left", padx=(0, 5), pady=4)

    self.chat_send_btn = ctk.CTkButton(
        chat_bottom, text="Invia", width=58, height=34, corner_radius=9,
        fg_color=THEME["accent"], hover_color=THEME["accent_hover"], text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI Semibold", 12),
        command=lambda: None if getattr(self, "is_playing_vod", False) else self.send_chat()
    )
    self.chat_send_btn.pack(side="right", padx=(0, 0), pady=4)
    self._sync_chat_vod_lock_state = lambda: _sync_chat_vod_lock_state(self)

    # Box messaggi chat 13px con supporto completo emoji/simboli Unicode
    self.chat_box = tk.Text(
        panel, bg=_state.tk_color(THEME["bg_chat"]), fg=_state.tk_color(THEME["text_main"]), relief=tk.FLAT,
        font=("Segoe UI", 10), wrap=tk.WORD, state=tk.DISABLED, padx=12, pady=8,
        spacing1=2, spacing3=4, highlightthickness=0, bd=0, insertbackground=_state.tk_color(THEME["text_main"])
    )
    self.chat_box.pack(fill="both", expand=True, padx=4, pady=2)
    _install_chat_emoji_support(self.chat_box)
    _install_chat_scroll_lock(self, panel, self.chat_box)


def _sync_chat_vod_lock_state(self):
    """Blocca l'invio in chat mostrando 'Stai guardando un VOD.' durante i VOD e la riattiva sulle live."""
    is_vod = bool(getattr(self, "is_playing_vod", False))
    prev = getattr(self, "_chat_vod_locked_state", None)
    if prev is is_vod:
        return
    self._chat_vod_locked_state = is_vod
    ent = getattr(self, "chat_entry", None)
    ebtn = getattr(self, "emote_btn", None)
    sbtn = getattr(self, "chat_send_btn", None)
    pbtn = getattr(self, "points_btn", None)
    try:
        if is_vod:
            if hasattr(self, "close_emote_picker"):
                try:
                    self.close_emote_picker()
                except Exception:
                    pass
            if ent is not None and ent.winfo_exists():
                ent.configure(state="normal")
                ent.delete(0, "end")
                ent.insert(0, "Stai guardando un VOD.")
                ent.configure(
                    state="disabled",
                    text_color=THEME["text_dim"],
                    border_color=THEME["border"],
                )
            if ebtn is not None and ebtn.winfo_exists():
                ebtn.configure(state="disabled")
            if sbtn is not None and sbtn.winfo_exists():
                sbtn.configure(state="disabled", fg_color=THEME["bg_btn_sec"], text_color=THEME["text_dim"])
            if pbtn is not None and pbtn.winfo_exists():
                pbtn.configure(state="disabled")
        else:
            if ent is not None and ent.winfo_exists():
                ent.configure(
                    state="normal",
                    text_color=THEME["text_main"],
                    placeholder_text="Scrivi in chat...",
                    border_color=THEME["border"],
                )
                if str(ent.get() or "").strip() == "Stai guardando un VOD.":
                    ent.delete(0, "end")
            if ebtn is not None and ebtn.winfo_exists():
                ebtn.configure(state="normal")
            if sbtn is not None and sbtn.winfo_exists():
                sbtn.configure(state="normal", fg_color=THEME["accent"], text_color="#FFFFFF")
            if pbtn is not None and pbtn.winfo_exists():
                pbtn.configure(state="normal")
    except Exception:
        pass


def _install_chat_scroll_lock(app, panel, chat_box):
    """Blocca l'auto-scroll quando l'utente scorre in alto e mostra una freccia per tornare in fondo."""
    try:
        app._chat_user_scrolled_up = False
        orig_see = chat_box.see
        orig_delete = chat_box.delete
        AT_BOTTOM = 0.98
        check_job = {"id": None}

        btn = ctk.CTkButton(
            panel, text="↓", width=40, height=30, corner_radius=15,
            fg_color=("#EDE9FE", "#131C38"), hover_color=THEME["accent"],
            text_color=("#4C1D95", "#F3F6FF"), border_width=1, border_color=THEME["accent"],
            font=ctk.CTkFont("Segoe UI", 15, "bold"), cursor="hand2",
        )
        app._chat_scroll_btn = btn

        def _hide_btn():
            try:
                if btn.winfo_exists() and btn.winfo_manager():
                    btn.place_forget()
            except Exception:
                pass

        def _show_btn():
            try:
                if not btn.winfo_exists() or not chat_box.winfo_exists():
                    return
                if not btn.winfo_manager():
                    btn.place(in_=chat_box, relx=0.5, rely=1.0, y=-10, anchor="s")
                btn.lift()
            except Exception:
                pass

        def _real_lines():
            try:
                return int(str(chat_box.index("end-1c")).split(".")[0])
            except Exception:
                return 0

        def _is_at_bottom():
            try:
                if not chat_box.winfo_exists():
                    return True
                first, last = chat_box.yview()
                first, last = float(first), float(last)
                # Tutto il contenuto sta già nella finestra (nessuno scroll attivo) oppure siamo in fondo
                if (last - first) >= 0.995 or last >= AT_BOTTOM:
                    return True
                # Verifica geometrica reale sul viewport: se l'ultima riga (o penultima) è visibile, siamo in fondo
                if chat_box.dlineinfo("end-1c") is not None:
                    return True
                h = int(chat_box.winfo_height() or 0)
                if h > 10:
                    bot_line = int(str(chat_box.index(f"@0,{max(0, h - 2)}")).split(".")[0])
                    if bot_line >= max(1, _real_lines() - 1):
                        return True
                return False
            except Exception:
                return True

        def _scroll_to_bottom():
            app._chat_user_scrolled_up = False
            _hide_btn()
            try:
                tot = _real_lines()
                if tot > 300:
                    was_disabled = str(chat_box.cget("state")) == "disabled"
                    if was_disabled:
                        chat_box.configure(state="normal")
                    orig_delete("1.0", f"{tot - 250}.0")
                    if was_disabled:
                        chat_box.configure(state="disabled")
                    app.chat_line_count = 250
            except Exception:
                pass
            try:
                orig_see("end")
            except Exception:
                pass

        app._scroll_chat_to_bottom = _scroll_to_bottom
        btn.configure(command=_scroll_to_bottom)

        def _guarded_see(index, *a):
            if getattr(app, "_chat_user_scrolled_up", False):
                if _is_at_bottom():
                    app._chat_user_scrolled_up = False
                    _hide_btn()
                    return orig_see(index, *a)
                return None
            return orig_see(index, *a)

        def _guarded_delete(index1, index2=None):
            i1 = str(index1)
            i2 = str(index2) if index2 is not None else None
            if i1 == "1.0" and i2 in ("end", str(tk.END)):
                app._chat_user_scrolled_up = False
                _hide_btn()
            elif (
                i1 == "1.0" and i2 is not None and i2.endswith(".0")
                and getattr(app, "_chat_user_scrolled_up", False)
                and _real_lines() < 1200
            ):
                # Pruning in testa mentre l'utente legge: rimandato per non far saltare il testo
                return None
            if index2 is None:
                return orig_delete(index1)
            return orig_delete(index1, index2)

        chat_box.see = _guarded_see
        chat_box.delete = _guarded_delete

        def _check_pos():
            check_job["id"] = None
            try:
                if not chat_box.winfo_exists():
                    return
                if _is_at_bottom():
                    if getattr(app, "_chat_user_scrolled_up", False) or btn.winfo_manager():
                        _scroll_to_bottom()
                else:
                    app._chat_user_scrolled_up = True
                    _show_btn()
            except Exception:
                pass

        def _schedule_check_pos(delay_ms=20):
            try:
                if check_job["id"] is not None:
                    app.after_cancel(check_job["id"])
            except Exception:
                pass
            try:
                check_job["id"] = app.after(delay_ms, _check_pos)
            except Exception:
                check_job["id"] = None

        # Hook su yscrollcommand (mantenendo l'eventuale scrollbar esistente) così ogni cambio di posizione aggiorna la freccia
        prev_yscroll = chat_box.cget("yscrollcommand")

        def _on_yscroll(first, last):
            if prev_yscroll:
                try:
                    chat_box.tk.call(prev_yscroll, first, last)
                except Exception:
                    pass
            try:
                f_v, l_v = float(first), float(last)
                if (l_v - f_v) >= 0.995 or l_v >= AT_BOTTOM:
                    if getattr(app, "_chat_user_scrolled_up", False) or btn.winfo_manager():
                        app._chat_user_scrolled_up = False
                        _hide_btn()
            except Exception:
                pass
            _schedule_check_pos(25)

        chat_box.configure(yscrollcommand=_on_yscroll)

        def _on_user_scroll(_e=None):
            _schedule_check_pos(15)

        def _on_chat_wheel(ev):
            try:
                from .anim import smooth_scroll_text
                return smooth_scroll_text(chat_box, ev, step_px=105.0, on_scroll=lambda: _schedule_check_pos(15))
            except Exception:
                _schedule_check_pos(15)
                return None

        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            chat_box.bind(seq, _on_chat_wheel)

        for seq in (
            "<B1-Motion>", "<ButtonRelease-1>",
            "<KeyPress-Prior>", "<KeyPress-Next>", "<KeyPress-Up>", "<KeyPress-Down>",
            "<KeyPress-Home>", "<KeyPress-End>", "<Configure>",
        ):
            chat_box.bind(seq, _on_user_scroll, add="+")

        # Anche se il cursore passa sopra la freccia ↓, la rotellina continua a scrollare la chat in modo fluido
        btn.bind("<MouseWheel>", _on_chat_wheel, add="+")
        for sub_w in btn.winfo_children():
            sub_w.bind("<MouseWheel>", _on_chat_wheel, add="+")
    except Exception:
        pass
