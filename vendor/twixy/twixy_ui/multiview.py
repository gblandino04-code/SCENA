"""Selettore MultiLive a 4 slot e gestione griglia video/chat multi-canale."""

import tkinter as tk

import customtkinter as ctk

from . import _state
from .anim import animate_border_pop, frozen_redraw
from .canvas_cards import (
    _draw_rounded_pill,
    _scroll_parent_bg_hex,
)
from .cards_follow import (
    USE_CANVAS_CARDS,
    _get_canvas_tkfont,
    _get_card_bg_photo,
    _truncate_text_tk,
)
from .player_dvr import _kill_child_mpv_processes
from .theme import THEME, _format_viewers_compact

def _get_multiview_live_candidates(self):
    pool = []
    seen = set()
    for src in (getattr(self, "fav_data", None) or [], getattr(self, "followed_data", None) or []):
        for it in src:
            if not isinstance(it, dict) or not it.get("is_live"):
                continue
            lg = str(it.get("login") or "").strip().lower()
            if not lg or lg in seen:
                continue
            seen.add(lg)
            pool.append(dict(it))
    pool.sort(key=lambda x: int(x.get("viewers") or 0), reverse=True)
    return pool

def _show_multiview_sidebar_menu(self):
    try:
        shell = getattr(self, "sidebar_card_shell", None)
        with frozen_redraw(getattr(self, "left_sidebar", None)):
            for w_name in ("left_mid_section", "saved_vods_sidebar_card"):
                w = getattr(self, w_name, None)
                if w is not None and w.winfo_exists() and w.winfo_manager():
                    w.pack_forget()
            panel = getattr(self, "_mv_sidebar_panel", None)
            if panel is None or not panel.winfo_exists():
                panel = ctk.CTkFrame(
                    self.sidebar_card_shell, fg_color="transparent", corner_radius=0
                )
                self._mv_sidebar_panel = panel
            self._render_multiview_sidebar_menu()
            if not panel.winfo_manager():
                panel.pack(side="top", fill="both", expand=True, padx=8, pady=(2, 8))
        if shell is not None and shell.winfo_exists():
            animate_border_pop(shell, flash_color=THEME["border_hover"], rest_color=THEME["border_glow"], duration_ms=220)
        self.after_idle(self._refresh_wallpaper_surfaces)
    except Exception:
        pass

def _hide_multiview_sidebar_menu(self):
    try:
        with frozen_redraw(getattr(self, "left_sidebar", None)):
            panel = getattr(self, "_mv_sidebar_panel", None)
            if panel is not None and panel.winfo_exists() and panel.winfo_manager():
                panel.pack_forget()
            mid = getattr(self, "left_mid_section", None)
            if mid is not None and mid.winfo_exists() and not mid.winfo_manager():
                mid.pack(side="top", fill="both", expand=True, pady=(0, 4))
            try:
                from .saved_vods import refresh_saved_vods_ui
                refresh_saved_vods_ui(self)
            except Exception:
                pass
        self.after_idle(self._refresh_wallpaper_surfaces)
    except Exception:
        pass

def _toggle_staged_multiview_channel(self, channel_login, info_dict=None):
    ch = str(channel_login or "").strip().lower()
    if not ch:
        return
    staged = list(getattr(self, "_mv_staged_channels", None) or [])
    idx = next((i for i, x in enumerate(staged) if x.get("login") == ch), None)
    if idx is not None:
        staged.pop(idx)
    else:
        if len(staged) >= 4:
            self._mv_sidebar_notice = "Hai già selezionato 4 streamer. Rimuovine uno per cambiarlo."
            self._render_multiview_sidebar_menu()
            return
        item = dict(info_dict) if isinstance(info_dict, dict) else {}
        item["login"] = ch
        item.setdefault("display_name", item.get("display_name") or ch)
        item.setdefault("game", item.get("game") or "Live")
        staged.append(item)
    self._mv_sidebar_notice = ""
    self._mv_staged_channels = staged
    self._render_multiview_sidebar_menu()

def _launch_staged_multiview(self):
    staged = list(getattr(self, "_mv_staged_channels", None) or [])
    if len(staged) < 2:
        self._mv_sidebar_notice = f"Seleziona almeno 2 streamer ({len(staged)}/4)."
        self._render_multiview_sidebar_menu()
        return
    try:
        self._stream_request_id = int(getattr(self, "_stream_request_id", 0) or 0) + 1
        for t in list(getattr(self, "multi_tiles", None) or []):
            try:
                self._destroy_tile_resources(t)
            except Exception:
                pass
        if getattr(self, "multi_tiles", None) is not None:
            self.multi_tiles.clear()
        _kill_child_mpv_processes(self)

        for item in staged[:4]:
            ch = item["login"]
            tile = self._create_multi_tile(ch, stream_info=item)
            self._load_tile_stream_async(tile)

        self._relayout_multiview_grid()
        if self.multi_tiles:
            self._focus_multiview_tile(0)
        self._update_multiview_header_badge()
        self._refresh_multiview_chat_switcher()
        self._mv_sidebar_notice = ""
        self._render_multiview_sidebar_menu()
    except Exception:
        pass

def _render_multiview_sidebar_menu(self):
    panel = getattr(self, "_mv_sidebar_panel", None)
    if panel is None or not panel.winfo_exists():
        return
    with frozen_redraw(getattr(self, "sidebar_card_shell", panel)):
        _render_multiview_sidebar_menu_body(self, panel)


def _render_multiview_sidebar_menu_body(self, panel):
    for child in list(panel.winfo_children()):
        child.destroy()

    staged = list(getattr(self, "_mv_staged_channels", None) or [])
    staged_logins = [x["login"] for x in staged]
    n_sel = len(staged)

    # Header compatto
    hdr = ctk.CTkFrame(panel, fg_color="transparent")
    hdr.pack(fill="x", padx=2, pady=(4, 6))
    ctk.CTkLabel(
        hdr, text="Seleziona 2-4 Live", font=ctk.CTkFont("Segoe UI", 15, "bold"),
        text_color=THEME["text_main"]
    ).pack(side="left")
    badge_col = ("#DCFCE7", "#166534") if n_sel >= 2 else THEME["bg_btn_sec"]
    badge_txt_col = ("#166534", "#4ADE80") if n_sel >= 2 else THEME["text_purple"]
    ctk.CTkLabel(
        hdr, text=f" {n_sel}/4 ", fg_color=badge_col, text_color=badge_txt_col,
        corner_radius=8, height=24, font=ctk.CTkFont("Segoe UI", 11, "bold")
    ).pack(side="left", padx=(8, 0))
    if n_sel > 0:
        ctk.CTkButton(
            hdr, text="Svuota", width=56, height=24, corner_radius=7,
            fg_color="transparent", hover_color=THEME["bg_card_hover"],
            text_color="#F87171", font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=lambda: (setattr(self, "_mv_staged_channels", []), self._render_multiview_sidebar_menu())
        ).pack(side="right")

    # 4 Slot selezionati (chip 2x2)
    slots_box = ctk.CTkFrame(
        panel, fg_color=THEME["bg_btn_sec"], corner_radius=12,
        border_width=1, border_color=THEME["border"]
    )
    slots_box.pack(fill="x", padx=2, pady=(0, 8))
    slots_box.grid_columnconfigure(0, weight=1, uniform="mvslot")
    slots_box.grid_columnconfigure(1, weight=1, uniform="mvslot")
    for i in range(4):
        r_i, c_i = divmod(i, 2)
        if i < len(staged):
            it = staged[i]
            name = str(it.get("display_name") or it["login"])
            if len(name) > 13:
                name = name[:12] + "…"
            chip = ctk.CTkButton(
                slots_box, text=f"#{i+1} {name}  ✕", height=28, corner_radius=8,
                fg_color=THEME["accent"], hover_color="#DC2626", text_color="#FFFFFF",
                font=ctk.CTkFont("Segoe UI", 11, "bold"), anchor="w",
                command=lambda lg=it["login"]: self._toggle_staged_multiview_channel(lg)
            )
        else:
            chip = ctk.CTkButton(
                slots_box, text=f"#{i+1} Vuoto", height=28, corner_radius=8,
                fg_color=THEME["bg_card"], hover_color=THEME["bg_card"], text_color=THEME["text_dim"],
                font=ctk.CTkFont("Segoe UI", 11), state="disabled", anchor="w"
            )
        chip.grid(row=r_i, column=c_i, sticky="ew", padx=5, pady=4)

    # Input manuale canale Twitch
    inp_row = ctk.CTkFrame(panel, fg_color="transparent")
    inp_row.pack(fill="x", padx=2, pady=(0, 6))
    mv_entry = ctk.CTkEntry(
        inp_row, placeholder_text="Scrivi canale Twitch...", height=32, corner_radius=10,
        fg_color=THEME["bg_page"], border_color=THEME["border"], border_width=1,
        text_color=THEME["text_main"], placeholder_text_color=THEME["text_dim"],
        font=ctk.CTkFont("Segoe UI", 12)
    )
    mv_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))

    def _add_manual(_e=None):
        raw = mv_entry.get().strip().lower().lstrip("@")
        if raw:
            mv_entry.delete(0, "end")
            pool_match = next((x for x in self._get_multiview_live_candidates() if x["login"] == raw), None)
            self._toggle_staged_multiview_channel(raw, pool_match)

    mv_entry.bind("<Return>", _add_manual)
    ctk.CTkButton(
        inp_row, text="+", width=34, height=32, corner_radius=10,
        fg_color=THEME["accent"], hover_color=THEME["accent_hover"], text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI", 15, "bold"), command=_add_manual
    ).pack(side="right")

    # Bottom CTA: Avvia MultiLive (da 2 a 4 selezionati) + Fine Multilive
    cta_box = ctk.CTkFrame(panel, fg_color="transparent")
    cta_box.pack(side="bottom", fill="x", padx=2, pady=(6, 0))

    notice = getattr(self, "_mv_sidebar_notice", "")
    if notice:
        ctk.CTkLabel(
            cta_box, text=notice, text_color="#FBBF24",
            font=ctk.CTkFont("Segoe UI", 11, "bold"), wraplength=310
        ).pack(fill="x", pady=(0, 4))

    ready = (n_sel >= 2)
    ctk.CTkButton(
        cta_box,
        text=f"Avvia MultiLive ({n_sel}/4)" if ready else f"Seleziona almeno 2 Live ({n_sel}/4)",
        height=36, corner_radius=10,
        fg_color=THEME["accent"] if ready else THEME["bg_btn_sec"],
        hover_color=THEME["accent_hover"] if ready else THEME["bg_btn_sec_alt"],
        text_color="#FFFFFF" if ready else THEME["text_dim"],
        font=ctk.CTkFont("Segoe UI", 12, "bold"),
        command=self._launch_staged_multiview,
    ).pack(fill="x", pady=(0, 6))

    ctk.CTkButton(
        cta_box, text="Fine Multilive", height=32, corner_radius=10,
        fg_color=("#FEE2E2", "#3B1D2A"), hover_color="#DC2626", text_color=("#B91C1C", "#FCA5A5"),
        border_width=1, border_color="#EF4444",
        font=ctk.CTkFont("Segoe UI", 12, "bold"),
        command=lambda: self._exit_multiview_mode(preserve_focused=False),
    ).pack(fill="x")

    # Lista scrollabile degli streamer Live (Preferiti + Seguiti)
    sc = ctk.CTkScrollableFrame(
        panel, fg_color="transparent", corner_radius=8,
        scrollbar_button_color=THEME["bg_btn_sec_alt"],
        scrollbar_button_hover_color=THEME["accent"]
    )
    sc.pack(fill="both", expand=True, padx=0, pady=(2, 2))
    if hasattr(self, "_install_clean_scroll"):
        self._install_clean_scroll(sc)

    candidates = self._get_multiview_live_candidates()
    if not candidates:
        ctk.CTkLabel(
            sc, text="Nessuna live trovata in Preferiti o Seguiti.\nScrivi almeno 2 nomi canale qui sopra.",
            text_color=THEME["text_dim"], font=ctk.CTkFont("Segoe UI", 12), justify="center"
        ).pack(pady=24)
    else:
        f_chk_plus = _get_canvas_tkfont("mv_chk_12_b", "Segoe UI", 12, "bold")
        f_chk_num = _get_canvas_tkfont("mv_chk_11_b", "Segoe UI", 11, "bold")
        f_top = _get_canvas_tkfont("mv_top_12_b", "Segoe UI", 12, "bold")
        f_sub = _get_canvas_tkfont("mv_sub_10", "Segoe UI", 10, "normal")
        tk_c = _state.tk_color
        outer_hex = _scroll_parent_bg_hex(sc)
        txt_main_hex = tk_c(THEME["text_main"])
        txt_dim_hex = tk_c(THEME["text_dim"])
        acc_hover_hex = tk_c(THEME["accent_hover"])

        for item in candidates:
            lg = item["login"]
            is_sel = lg in staged_logins
            sel_num = (staged_logins.index(lg) + 1) if is_sel else None
            dname = str(item.get("display_name") or lg)
            if len(dname) > 18:
                dname = dname[:17] + "…"
            game = str(item.get("game") or "Live")
            if len(game) > 22:
                game = game[:21] + "…"
            viewers_txt = _format_viewers_compact(item.get("viewers") or 0)

            row_base_bg = ("#DDD6FE", "#121E45") if is_sel else THEME["bg_btn_sec"]
            row_hover_bg = ("#C4B5FD", "#1B2B61") if is_sel else THEME["bg_card_hover"]
            row_base_bd = THEME["accent"] if is_sel else THEME["border"]
            row_hover_bd = THEME["accent_hover"] if is_sel else THEME["accent"]

            chk_base_bg = THEME["accent"] if is_sel else THEME["bg_card"]
            chk_hover_bg = THEME["accent_hover"] if is_sel else THEME["accent"]
            chk_base_fg = "#FFFFFF" if is_sel else THEME["text_dim"]
            chk_base_bd = THEME["accent"] if is_sel else THEME["border"]

            if USE_CANVAS_CARDS:
                r_bg = tk_c(row_base_bg)
                rh_bg = tk_c(row_hover_bg)
                r_bd = tk_c(row_base_bd)
                rh_bd = tk_c(row_hover_bd)
                c_bg = tk_c(chk_base_bg)
                ch_bg = tk_c(chk_hover_bg)
                c_fg = tk_c(chk_base_fg)
                c_bd = tk_c(chk_base_bd)

                rc = tk.Canvas(
                    sc, width=230, height=52, bg=outer_hex,
                    bd=0, highlightthickness=0, cursor="hand2",
                )
                rc.pack(fill="x", padx=2, pady=3)
                rc._img_refs = {}
                rst = {"w": 230, "h": 52, "hover": False, "hover_chk": False, "chk_rect": (8, 12, 38, 40)}

                def _draw_mv_row(
                    cnv=rc, st=rst,
                    dn=dname, sub=f"{game} • {viewers_txt}",
                    pill_txt=f"#{sel_num}" if is_sel else "+",
                    sel=is_sel,
                    rb=r_bg, rhb=rh_bg, rbd=r_bd, rhbd=rh_bd,
                    cb=c_bg, chb=ch_bg, cfg=c_fg, cbd=c_bd,
                ):
                    try:
                        if not cnv.winfo_exists():
                            return
                    except Exception:
                        return
                    w = max(140, int(st["w"]))
                    h = max(48, int(st["h"]))
                    cnv.delete("all")
                    cnv._img_refs.clear()

                    bg_ph = _get_card_bg_photo(
                        w, h, outer_hex,
                        rhb if st["hover"] else rb,
                        rhbd if st["hover"] else rbd,
                        radius=10,
                    )
                    cnv._img_refs["bg"] = bg_ph
                    cnv.create_image(0, 0, anchor="nw", image=bg_ph)

                    cy0 = (h - 28) // 2
                    cx0, cy1, cx1 = 8, cy0 + 28, 38
                    st["chk_rect"] = (cx0, cy0, cx1, cy1)
                    _draw_rounded_pill(
                        cnv, cx0, cy0, cx1, cy1, 8,
                        chb if st["hover_chk"] else cb,
                        outline_hex=acc_hover_hex if st["hover_chk"] else cbd,
                        width=1,
                    )
                    cnv.create_text(
                        (cx0 + cx1) // 2, (cy0 + cy1) // 2,
                        anchor="center", text=pill_txt,
                        fill="#FFFFFF" if st["hover_chk"] else cfg,
                        font=f_chk_num if sel else f_chk_plus,
                    )

                    tx = 46
                    avail = max(40, w - tx - 10)
                    cnv.create_text(
                        tx, 9, anchor="nw",
                        text=_truncate_text_tk(f_top, dn, avail),
                        fill=txt_main_hex, font=f_top,
                    )
                    cnv.create_text(
                        tx, 28, anchor="nw",
                        text=_truncate_text_tk(f_sub, sub, avail),
                        fill=txt_dim_hex, font=f_sub,
                    )

                def _on_mv_cfg(e, st=rst, draw=_draw_mv_row):
                    nw, nh = int(e.width), int(e.height)
                    if nw > 20 and nh > 20 and (nw != st["w"] or nh != st["h"]):
                        st["w"] = nw
                        st["h"] = nh
                        draw()

                def _on_mv_motion(e, st=rst, draw=_draw_mv_row):
                    cx0, cy0, cx1, cy1 = st["chk_rect"]
                    in_c = cx0 <= e.x <= cx1 and cy0 <= e.y <= cy1
                    if not st["hover"] or in_c != st["hover_chk"]:
                        st["hover"] = True
                        st["hover_chk"] = in_c
                        draw()

                def _on_mv_leave(_e, st=rst, draw=_draw_mv_row):
                    if st["hover"] or st["hover_chk"]:
                        st["hover"] = False
                        st["hover_chk"] = False
                        draw()

                rc.bind("<Configure>", _on_mv_cfg, add="+")
                rc.bind("<Enter>", lambda _e, st=rst, draw=_draw_mv_row: (st.update(hover=True), draw()), add="+")
                rc.bind("<Motion>", _on_mv_motion, add="+")
                rc.bind("<Leave>", _on_mv_leave, add="+")
                rc.bind("<Button-1>", lambda _e, c=lg, it=item: self._toggle_staged_multiview_channel(c, it), add="+")
                _draw_mv_row()
                continue

            row_card = ctk.CTkFrame(
                sc, fg_color=row_base_bg,
                corner_radius=10, height=52,
                border_width=1, border_color=row_base_bd,
                cursor="hand2"
            )
            row_card.pack(fill="x", padx=2, pady=3)
            row_card.pack_propagate(False)

            chk_btn = ctk.CTkButton(
                row_card,
                text=f"#{sel_num}" if is_sel else "+",
                width=30, height=28, corner_radius=8,
                fg_color=chk_base_bg,
                hover_color=chk_hover_bg,
                text_color=chk_base_fg,
                border_width=1, border_color=chk_base_bd,
                font=ctk.CTkFont("Segoe UI", 12 if not is_sel else 11, "bold"),
                cursor="hand2",
                command=lambda c=lg, it=item: self._toggle_staged_multiview_channel(c, it)
            )
            chk_btn.pack(side="left", padx=(8, 8))

            txt_col = ctk.CTkFrame(row_card, fg_color="transparent", cursor="hand2")
            txt_col.pack(side="left", fill="both", expand=True, pady=6)
            lbl_top = ctk.CTkLabel(
                txt_col, text=f"{dname}", anchor="w",
                font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=THEME["text_main"],
                cursor="hand2"
            )
            lbl_top.pack(fill="x")
            lbl_sub = ctk.CTkLabel(
                txt_col, text=f"{game} • {viewers_txt}", anchor="w",
                font=ctk.CTkFont("Segoe UI", 10), text_color=THEME["text_dim"],
                cursor="hand2"
            )
            lbl_sub.pack(fill="x")

            cb = lambda _e=None, c=lg, it=item: self._toggle_staged_multiview_channel(c, it)

            def _ptr_in(widget):
                try:
                    if not widget.winfo_exists():
                        return False
                    px, py = widget.winfo_pointerxy()
                    wx, wy = widget.winfo_rootx(), widget.winfo_rooty()
                    return wx <= px < wx + widget.winfo_width() and wy <= py < wy + widget.winfo_height()
                except Exception:
                    return False

            def _apply_row_hover(
                hovered,
                rc=row_card,
                rb_bg=row_base_bg, rh_bg=row_hover_bg,
                rb_bd=row_base_bd, rh_bd=row_hover_bd,
            ):
                try:
                    if not rc.winfo_exists():
                        return
                    rc.configure(
                        fg_color=rh_bg if hovered else rb_bg,
                        border_color=rh_bd if hovered else rb_bd,
                    )
                except Exception:
                    pass

            def _apply_plus_hover(
                hovered,
                btn=chk_btn,
                cb_bg=chk_base_bg, ch_bg=chk_hover_bg,
                cb_fg=chk_base_fg, cb_bd=chk_base_bd,
            ):
                try:
                    if not btn.winfo_exists():
                        return
                    btn.configure(
                        fg_color=ch_bg if hovered else cb_bg,
                        text_color="#FFFFFF" if hovered else cb_fg,
                        border_color=THEME["accent_hover"] if hovered else cb_bd,
                    )
                except Exception:
                    pass

            def _on_row_enter(_e=None, apply_r=_apply_row_hover):
                apply_r(True)

            def _on_row_leave(_e=None, rc=row_card, btn=chk_btn, apply_r=_apply_row_hover, apply_p=_apply_plus_hover):
                if not _ptr_in(btn):
                    apply_p(False)
                if not _ptr_in(rc):
                    apply_r(False)

            def _on_plus_enter(_e=None, apply_r=_apply_row_hover, apply_p=_apply_plus_hover):
                apply_r(True)
                apply_p(True)

            def _on_plus_leave(_e=None, rc=row_card, btn=chk_btn, apply_r=_apply_row_hover, apply_p=_apply_plus_hover):
                if not _ptr_in(btn):
                    apply_p(False)
                if not _ptr_in(rc):
                    apply_r(False)

            for w in (row_card, txt_col, lbl_top, lbl_sub):
                w.bind("<Button-1>", cb, add="+")
                w.bind("<Enter>", _on_row_enter, add="+")
                w.bind("<Leave>", _on_row_leave, add="+")
            chk_btn.bind("<Enter>", _on_plus_enter, add="+")
            chk_btn.bind("<Leave>", _on_plus_leave, add="+")

def _redesigned_build_multiview_container(self):
    res = _state.orig._orig_build_multiview_container(self)
    try:
        # 1) Nella barra in alto: rimuovi "Torna a Singola" e trasforma "Aggiungi Live" -> "Fine Multilive"
        if getattr(self, "mv_bar", None) and self.mv_bar.winfo_exists():
            for child in list(self.mv_bar.winfo_children()):
                try:
                    txt = str(child.cget("text") or "")
                    if "singola" in txt.lower():
                        child.pack_forget()
                        child.destroy()
                except Exception:
                    pass
        if getattr(self, "mv_add_btn", None) and self.mv_add_btn.winfo_exists():
            self.mv_add_btn.configure(
                text="Fine Multilive",
                image=None,
                width=118,
                fg_color=("#FEE2E2", "#3B1D2A"),
                hover_color="#DC2626",
                text_color=("#B91C1C", "#FCA5A5"),
                border_width=1,
                border_color="#EF4444",
                command=lambda: self._exit_multiview_mode(preserve_focused=False),
            )
        # 2) Rimuovi il riquadro centrale "Aggiungi Live alla Griglia"
        if getattr(self, "mv_placeholder", None) and self.mv_placeholder.winfo_exists():
            for ch in list(self.mv_placeholder.winfo_children()):
                ch.destroy()
            self.mv_placeholder.configure(fg_color="transparent", border_width=0)
            ctk.CTkLabel(
                self.mv_placeholder,
                text="Seleziona da 2 a 4 streamer dal menu MultiLive a sinistra per avviare la griglia",
                font=ctk.CTkFont("Segoe UI", 14, "bold"),
                text_color=THEME["text_dim"],
            ).pack(expand=True)
    except Exception:
        pass
    return res

def _redesigned_open_add_multiview_dialog(self):
    # Abolita la finestra mobile (CTkToplevel): usa sempre il menu MultiLive sovrapposto a sinistra
    if not getattr(self, "is_multiview", False):
        self._enter_multiview_mode()
    self._show_multiview_sidebar_menu()

def _redesigned_enter_multiview_mode(self, *args, **kwargs):
    if getattr(self, "is_pip", False):
        self.toggle_pip_mode()
    if getattr(self, "is_multiview", False):
        self._show_multiview_sidebar_menu()
        return
    try:
        self._stream_request_id = int(getattr(self, "_stream_request_id", 0) or 0) + 1
        self._stop_all_engines()
        try:
            self.engine.ad_stripper.set_target_stream("", [], is_vod=False, slot_id="main")
        except Exception:
            pass
        self.is_playing_vod = False
        self.is_paused = False
        self._set_vod_seek_controls_visible(False)
        self._update_drops_badge_ui(False)
        self._sync_play_pause_buttons()
    except Exception:
        pass
    self.is_multiview = True
    self._mv_controls_hidden = False
    self._mv_prev_nav_tab = self.nav_var.get() if hasattr(self, "nav_var") and self.nav_var.get() in ("Preferiti", "Seguiti") else "Preferiti"
    try:
        if hasattr(self, "nav_var"):
            self.nav_var.set("MultiLive")
    except Exception:
        pass
    with frozen_redraw(getattr(self, "workspace", self)):
        self._set_center_stage_scene("multiview")
        if not hasattr(self, "_mv_staged_channels") or self._mv_staged_channels is None:
            self._mv_staged_channels = []
        self._relayout_multiview_grid()
        self._update_multiview_header_badge()
        self._refresh_nav_tab_styles()
        self._show_multiview_sidebar_menu()

def _redesigned_add_channel_to_multiview(self, channel, stream_info=None):
    ch = str(channel or "").strip().lower()
    if not ch:
        return
    if not getattr(self, "is_multiview", False):
        self._enter_multiview_mode()
    staged = list(getattr(self, "_mv_staged_channels", None) or [])
    if not any(x.get("login") == ch for x in staged) and len(staged) < 4:
        item = dict(stream_info) if isinstance(stream_info, dict) else {}
        item["login"] = ch
        item.setdefault("display_name", item.get("display_name") or ch)
        item.setdefault("game", item.get("game") or "Live")
        staged.append(item)
        self._mv_staged_channels = staged
    self._show_multiview_sidebar_menu()

def _redesigned_exit_multiview_mode(self, preserve_focused=False):
    with frozen_redraw(getattr(self, "workspace", self)):
        had_tiles = bool(getattr(self, "multi_tiles", None))
        vs = getattr(self, "video_stage", None)
        orig_vs_pack = vs.pack if vs is not None else None
        if vs is not None:
            def _safe_vs_pack(*args, **kwargs):
                bef = kwargs.get("before")
                try:
                    if bef is not None and not bef.winfo_manager():
                        kwargs.pop("before", None)
                except Exception:
                    kwargs.pop("before", None)
                return orig_vs_pack(*args, **kwargs)
            vs.pack = _safe_vs_pack
        try:
            res = _state.orig._orig_exit_multiview_mode(self, preserve_focused=preserve_focused if had_tiles else False)
        finally:
            if vs is not None and orig_vs_pack is not None:
                vs.pack = orig_vs_pack
        self.is_multiview = False
        try:
            if getattr(self, "multiview_frame", None) and self.multiview_frame.winfo_exists():
                self.multiview_frame.pack_forget()
        except Exception:
            pass
        _kill_child_mpv_processes(self)
        # Ripristina SEMPRE la lista Seguiti / Preferiti nella sidebar dopo aver azzerato is_multiview!
        default_tab = "Seguiti" if bool((getattr(self, "config_data", None) or {}).get("oauth_token")) else "Preferiti"
        prev_tab = getattr(self, "_mv_prev_nav_tab", default_tab)
        if prev_tab not in ("Seguiti", "Preferiti"):
            prev_tab = default_tab
        try:
            if hasattr(self, "nav_var"):
                self.nav_var.set(prev_tab)
        except Exception:
            pass
        self._hide_multiview_sidebar_menu()
        # Se non c'è alcuno stream singolo attivo, torna pulito sulla Home invece di lasciare uno schermo nero!
        has_single = bool(preserve_focused and had_tiles and str(getattr(self, "current_channel", "") or "").strip())
        if not has_single:
            self.current_channel = ""
            self.is_playing_vod = False
            self._set_center_stage_scene("home")
        else:
            self._center_scene = "video"
            if getattr(self, "is_fullscreen", False) or getattr(self, "is_pip", False):
                self._video_only_layout()
            else:
                self._restore_stage_layout()
        # Assicura che le card Seguiti / Preferiti siano sempre popolate nella sidebar
        try:
            cs = getattr(self, "cards_scroll", None)
            if cs is not None and cs.winfo_exists() and not cs.winfo_children() and hasattr(self, "_render_channel_cards_locked"):
                if prev_tab == "Seguiti":
                    self._render_channel_cards_locked(list(getattr(self, "followed_data", None) or []), is_fav_tab=False)
                else:
                    self._render_channel_cards_locked(list(getattr(self, "fav_data", None) or []), is_fav_tab=True)
        except Exception:
            pass
        self._refresh_nav_tab_styles()
        try:
            self._update_deck_toggle_styles()
        except Exception:
            pass
        return res

def _redesigned_toggle_multiview_mode(self):
    if getattr(self, "is_multiview", False):
        self._exit_multiview_mode(preserve_focused=False)
    else:
        self._enter_multiview_mode()

def _redesigned_on_nav_tab_click(self, tab_name):
    if getattr(self, "is_multiview", False):
        self._exit_multiview_mode(preserve_focused=False)
    return _state.orig._orig_on_nav_tab_click(self, tab_name)
