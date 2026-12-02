"""Schede streamer, menu azioni, stato follow/unfollow GQL, apertura live e chat replay VOD."""

import time
import tkinter as tk
import customtkinter as ctk

from . import _state
from .anim import animate_toplevel_pop_in
from .hype_train import reset_channel_poll_pred_state, start_hype_train_watcher, stop_hype_train_watcher
from .theme import (
    THEME,
    _confirm_external_link,
    _format_viewers_compact,
    _needs_rich_unicode_image,
    _render_unicode_rich_image,
)

USE_CANVAS_CARDS = True
_CARD_BG_CACHE = {}
_CARD_CANVAS_FONTS = {}
_SMOOTH_RING_CACHE = {}


def _get_smooth_ring_photo(diameter_px, color_hex, stroke_px=2.0):
    """Anello circolare 4x supersampled anti-aliased (PIL -> PhotoImage), zero scalettatura/pixelatura."""
    d_px = max(16, int(round(diameter_px)))
    st_key = round(float(stroke_px), 1)
    key = (d_px, str(color_hex), st_key)
    cached = _SMOOTH_RING_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        from PIL import Image, ImageDraw, ImageTk
        s = 4
        iw = d_px * s
        c_hex = str(color_hex or "#9147FF").lstrip("#")
        rgb = (int(c_hex[0:2], 16), int(c_hex[2:4], 16), int(c_hex[4:6], 16), 255)
        im = Image.new("RGBA", (iw, iw), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        lw = max(4, int(round(st_key * s)))
        pad = 2
        dr.ellipse((pad, pad, iw - pad - 1, iw - pad - 1), outline=rgb, width=lw)
        small = im.resize((d_px, d_px), Image.Resampling.LANCZOS)
        ph = ImageTk.PhotoImage(small)
        _SMOOTH_RING_CACHE[key] = ph
        return ph
    except Exception:
        return None


def _parse_started_at_ts(sa_raw):
    s = str(sa_raw or "").strip()
    if not s:
        return 0.0
    try:
        parser = getattr(getattr(_state.core, "AdStripperHLSServer", None), "_parse_iso_utc_ts", None)
        if callable(parser):
            ts = parser(s)
            if ts and float(ts) > 1000000000.0:
                return float(ts)
    except Exception:
        pass
    try:
        import datetime as _dt
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        ts = _dt.datetime.fromisoformat(s).timestamp()
        return float(ts) if ts > 1000000000.0 else 0.0
    except Exception:
        return 0.0


def _format_stream_uptime(started_ts):
    """Formatta da quanto tempo il canale è in live (es. 'da 2h 18m', 'da 42m')."""
    if not started_ts or float(started_ts) <= 1000000000.0:
        return ""
    import time as _tm
    elapsed = max(0, int(_tm.time() - float(started_ts)))
    mins_tot = max(1, elapsed // 60)
    hrs, mins = divmod(mins_tot, 60)
    if hrs > 0:
        return f"da {hrs}h {mins:02d}m"
    return f"da {mins}m"


def _redesigned_gql_post_with_uptime(self_eng, payload, *args, **kwargs):
    """Inietta `createdAt`, `previewImageURL`, `roles { isPartner }` e `profileImageURL` su currentUser nelle query GQL."""
    if isinstance(payload, dict) and isinstance(payload.get("query"), str):
        q = payload["query"]
        q2 = q
        import re as _re
        if "stream" in q2 and "viewersCount" in q2 and "createdAt" not in q2:
            q2 = _re.sub(
                r"(stream\s*\{\s*(?:id\s+)?title\s+viewersCount)",
                r"\1\n                  createdAt\n                  previewImageURL(width: 440, height: 248)",
                q2,
            )
        if "profileImageURL(width: 70)" in q2 and "roles" not in q2:
            q2 = q2.replace(
                "profileImageURL(width: 70)",
                "profileImageURL(width: 70)\n                      roles { isPartner }",
            )
        if "followedLiveUsers" in q2 and "currentUser" in q2:
            q2 = _re.sub(
                r"(currentUser\s*\{\s*id\s+login\s+displayName)(?!\s+profileImageURL)",
                r"\1\n                profileImageURL(width: 70)",
                q2,
                count=1,
            )
        if q2 != q:
            payload = dict(payload)
            payload["query"] = q2
    orig_fn = getattr(_state.orig, "_orig_gql_post", None)
    res = orig_fn(self_eng, payload, *args, **kwargs)
    try:
        cu = ((res or {}).get("data") or {}).get("currentUser") if isinstance(res, dict) else None
        if isinstance(cu, dict) and cu.get("profileImageURL"):
            self_eng._current_user_avatar_url = str(cu["profileImageURL"]).strip()
            app_ref = getattr(self_eng, "_active_app_ref", None)
            if app_ref is not None and hasattr(app_ref, "_sync_header_user_avatar"):
                app_ref._safe_ui(lambda a=app_ref, u=self_eng._current_user_avatar_url: a._sync_header_user_avatar(u))
    except Exception:
        pass
    return res


def _redesigned_node_to_channel_card(node, force_live=False):
    """Arricchisce il dizionario scheda canale con `started_at`, `is_verified` e `thumbnail_url`."""
    orig_fn = getattr(_state.orig, "_orig_node_to_channel_card", None)
    card = orig_fn(node, force_live=force_live) if callable(orig_fn) else {}
    if isinstance(card, dict) and isinstance(node, dict):
        st = node.get("stream")
        if isinstance(st, dict):
            if st.get("createdAt"):
                card["started_at"] = str(st["createdAt"])
            if st.get("previewImageURL"):
                card["thumbnail_url"] = str(st["previewImageURL"])
        roles = node.get("roles")
        if isinstance(roles, dict):
            card["is_verified"] = bool(roles.get("isPartner"))
    return card


def _get_card_fonts(self):
    fonts = getattr(self, "_card_fonts_cache", None)
    if fonts is None:
        fonts = {
            "dots": ctk.CTkFont("Segoe UI", 18, "bold"),
            "dot": ctk.CTkFont("Segoe UI", 10, "bold"),
            "viewers": ctk.CTkFont("Segoe UI", 14, "bold"),
            "name": ctk.CTkFont("Segoe UI", 14, "bold"),
            "status": ctk.CTkFont("Segoe UI", 12),
            "title": ctk.CTkFont("Segoe UI", 11),
            "vod": ctk.CTkFont("Segoe UI", 11, "bold"),
            "tag": ctk.CTkFont("Segoe UI", 10, "bold"),
        }
        self._card_fonts_cache = fonts
    return fonts


def _get_canvas_tkfont(key, family, px_size, weight="normal"):
    ck = (key, family, int(px_size), weight)
    f = _CARD_CANVAS_FONTS.get(ck)
    if f is None:
        import tkinter.font as tkfont
        f = tkfont.Font(family=family, size=-max(8, int(px_size)), weight=weight)
        _CARD_CANVAS_FONTS[ck] = f
    return f


def _truncate_text_tk(fnt, text, avail_px):
    if not text or avail_px <= 16:
        return text
    if fnt.measure(text) <= avail_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fnt.measure(text[:mid] + "…") <= avail_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def _ctk_to_tk_photo(ctk_img, sc=1.0):
    if ctk_img is None:
        return None
    try:
        mode = str(ctk.get_appearance_mode()).lower()
        mode = "light" if mode == "light" else "dark"
        return ctk_img.create_scaled_photo_image(sc, mode)
    except Exception:
        try:
            from PIL import ImageTk
            pil = getattr(ctk_img, "_dark_image", None) or getattr(ctk_img, "_light_image", None)
            if pil is not None:
                return ImageTk.PhotoImage(pil)
        except Exception:
            pass
    return None


def _get_card_bg_photo(w, h, outer_hex, fill_hex, border_hex, radius=14):
    w = max(40, int(w))
    h = max(40, int(h))
    key = (w, h, outer_hex, fill_hex, border_hex, int(radius))
    cached = _CARD_BG_CACHE.get(key)
    if cached is not None:
        return cached
    from PIL import Image, ImageDraw, ImageTk

    def _hex_rgba(hx):
        s = str(hx or "#000000").lstrip("#")
        if len(s) != 6:
            return (7, 13, 30, 255)
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)

    S = 2
    im = Image.new("RGBA", (w * S, h * S), _hex_rgba(outer_hex))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle(
        [0, 0, w * S - 1, h * S - 1],
        radius=int(radius) * S,
        fill=_hex_rgba(fill_hex),
        outline=_hex_rgba(border_hex),
        width=S,
    )
    im = im.resize((w, h), Image.Resampling.LANCZOS).convert("RGB")
    photo = ImageTk.PhotoImage(im)
    if len(_CARD_BG_CACHE) >= 64:
        for old_k in list(_CARD_BG_CACHE.keys())[:24]:
            _CARD_BG_CACHE.pop(old_k, None)
    _CARD_BG_CACHE[key] = photo
    return photo


def _rounded_rect_poly(x0, y0, x1, y1, r):
    r = max(2, min(int(r), max(2, (x1 - x0) // 2), max(2, (y1 - y0) // 2)))
    return [
        x0 + r, y0, x0 + r, y0, x1 - r, y0, x1 - r, y0, x1, y0,
        x1, y0 + r, x1, y0 + r, x1, y1 - r, x1, y1 - r, x1, y1,
        x1 - r, y1, x1 - r, y1, x0 + r, y1, x0 + r, y1, x0, y1,
        x0, y1 - r, x0, y1 - r, x0, y0 + r, x0, y0 + r, x0, y0,
    ]


def _schedule_style_more_btn(self):
    try:
        job = getattr(self, "_style_cards_btn_job", None)
        if job is not None:
            self.after_cancel(job)
    except Exception:
        pass
    try:
        def _style_more_btn():
            self._style_cards_btn_job = None
            sc = getattr(self, "cards_scroll", None)
            if sc is None or not sc.winfo_exists():
                return
            collapsed = bool(getattr(self, "_sidebar_collapsed", False))
            root_container = getattr(sc, "_scrollable_frame", sc)
            stack = [root_container]
            while stack:
                cur = stack.pop()
                for w in cur.winfo_children():
                    if isinstance(w, ctk.CTkButton):
                        try:
                            txt = str(w.cget("text") or "")
                            if "Mostra altri" in txt or "Mostra meno" in txt or "Mostra di più" in txt or txt.strip() == "⋯":
                                if collapsed:
                                    w.configure(
                                        text="⋯",
                                        width=40,
                                        height=28,
                                        corner_radius=8,
                                        fg_color=THEME["bg_btn_sec"],
                                        hover_color=THEME["bg_btn_sec_alt"],
                                        text_color=THEME["text_purple"],
                                        border_width=0,
                                        font=ctk.CTkFont("Segoe UI", 14, "bold"),
                                    )
                                else:
                                    clean_t = txt.replace("Mostra altri", "Mostra di più").replace("▼", "").replace("▲", "").strip()
                                    w.configure(
                                        text=clean_t,
                                        height=30,
                                        corner_radius=7,
                                        fg_color="transparent",
                                        hover_color=THEME["bg_streamer_card_hover"],
                                        text_color=THEME["text_purple"],
                                        border_width=0,
                                        anchor="w",
                                        font=ctk.CTkFont("Segoe UI Semibold", 13),
                                    )
                        except Exception:
                            pass
                    elif not isinstance(w, tk.Canvas) and hasattr(w, "winfo_children"):
                        stack.append(w)
        self._style_cards_btn_job = self.after(140, _style_more_btn)
    except Exception:
        pass


def _redesigned_create_single_channel_card_canvas(self, item, is_fav_tab, fav_set):
    is_live = bool(item.get("is_live", False))
    login_name = str(item.get("login", "") or "").strip().lower()
    disp_name = str(item.get("display_name") or login_name)
    game = str(item.get("game") or ("Just Chatting" if is_live else "Offline")).strip()
    viewers = item.get("viewers") or 0
    avatar_url = str(item.get("avatar_url") or "")
    full_title = str(item.get("title") or "").strip()
    started_raw = str(item.get("started_at") or item.get("created_at") or item.get("createdAt") or "").strip()
    started_ts = _parse_started_at_ts(started_raw) if is_live else 0.0
    collapsed = bool(getattr(self, "_sidebar_collapsed", False))

    # Mostra terza riga compatta solo se questo canale e' attivamente minato dal TDM Drops Miner
    miner = getattr(self, "_tdm_miner", None)
    wch_m = getattr(miner, "watching_channel", None) if miner is not None else None
    is_mining_ch = bool(
        is_live and wch_m is not None
        and str(getattr(wch_m, "login", "") or "").strip().lower() == login_name
    )

    try:
        sc = float(self.cards_scroll._get_widget_scaling())
    except Exception:
        sc = 1.0
    sc = max(0.75, sc)

    def _s(v):
        return max(1, int(round(v * sc)))

    outer_hex = _state.tk_color(THEME["bg_shell"])
    hov_hex = _state.tk_color(THEME["bg_streamer_card_hover"])
    active_hex = _state.tk_color(("#EDE9FE", "#231B3D"))
    text_main_hex = _state.tk_color(THEME["text_main"])
    text_sub_hex = _state.tk_color(THEME["text_dim"])
    text_purple_hex = _state.tk_color(THEME["text_purple"])
    live_red_hex = _state.tk_color(THEME["live_red"])
    offline_ring_hex = _state.tk_color(("#CBD5E1", "#2A2740"))
    accent_hex = _state.tk_color(THEME["accent"])

    cur_ch = str(getattr(self, "current_channel", "") or "").strip().lower()
    is_active_ch = bool(cur_ch and cur_ch == login_name and not getattr(self, "is_playing_vod", False))

    if collapsed:
        row_h = _s(46)
        av_dp = 34
        av_sz = _s(av_dp)
        cnv = tk.Canvas(
            self.cards_scroll,
            width=_s(50), height=row_h,
            bg=outer_hex, highlightthickness=0, bd=0, relief="flat", cursor="hand2",
        )
        cnv.pack(fill="x", padx=_s(3), pady=(0, _s(2)))

        state = {
            "w": _s(50),
            "hovered": False,
            "av_ctk": self._get_circle_initial_ctk_img(disp_name, is_live, size=av_dp) if hasattr(self, "_get_circle_initial_ctk_img") else None,
            "av_photo": None,
            "viewers_txt": _format_viewers_compact(viewers),
            "last_draw_w": 0,
        }

        hov_poly = cnv.create_polygon([0, 0, 1, 0, 1, 1], fill="", outline="", smooth=True)
        ring_diam = av_sz + max(6, _s(6))
        ring_ph = _get_smooth_ring_photo(ring_diam, accent_hex if is_live else offline_ring_hex, stroke_px=2.2 if is_live else 1.2)
        state["ring_photo"] = ring_ph
        av_ring_id = cnv.create_image(0, 0, anchor="center", image=ring_ph) if ring_ph is not None else cnv.create_oval(
            0, 0, 1, 1, outline=accent_hex if is_live else offline_ring_hex, width=max(2, _s(2.0 if is_live else 1.2)), fill="",
        )
        av_img_id = cnv.create_image(0, 0, anchor="center")

        def _layout_collapsed(force=False):
            if not cnv.winfo_exists():
                return
            w = max(_s(42), int(cnv.winfo_width() or state["w"]))
            state["w"] = w
            if not force and state["last_draw_w"] == w:
                return
            state["last_draw_w"] = w
            cx, cy = w // 2, row_h // 2
            cnv.coords(hov_poly, *_rounded_rect_poly(_s(4), _s(2), w - _s(4), row_h - _s(2), _s(10)))
            cnv.itemconfigure(hov_poly, fill=active_hex if is_active_ch else (hov_hex if state["hovered"] else ""))
            ph = _ctk_to_tk_photo(state["av_ctk"], sc)
            if ph is not None:
                state["av_photo"] = ph
                cnv.itemconfigure(av_img_id, image=ph)
            cnv.coords(av_img_id, cx, cy)
            if state["ring_photo"] is not None:
                cnv.coords(av_ring_id, cx, cy)
            else:
                r_av = av_sz // 2 + _s(1.5)
                cnv.coords(av_ring_id, cx - r_av, cy - r_av, cx + r_av, cy + r_av)

        class _ColAvProxy:
            def winfo_exists(self): return bool(cnv.winfo_exists())
            def configure(self, **kw):
                if "image" in kw and kw["image"] is not None and cnv.winfo_exists():
                    state["av_ctk"] = kw["image"]
                    ph = _ctk_to_tk_photo(kw["image"], sc)
                    if ph is not None:
                        state["av_photo"] = ph
                        cnv.itemconfigure(av_img_id, image=ph)

        if avatar_url and hasattr(self, "_load_cached_thumb_async"):
            self._load_cached_thumb_async(_ColAvProxy(), avatar_url, size=(av_dp, av_dp), circle=True, guard_win=self)

        def _on_col_click(_e=None):
            if time.monotonic() < float(getattr(self, "_sidebar_toggle_guard_until", 0.0) or 0.0):
                return
            if is_live:
                self.start_live_stream(login_name, item)
            else:
                self.fetch_vods_for_channel(login_name)

        cnv.bind("<Configure>", lambda _e=None: _layout_collapsed(force=False), add="+")
        cnv.bind("<Enter>", lambda _e=None: (state.__setitem__("hovered", True), cnv.itemconfigure(hov_poly, fill=active_hex if is_active_ch else hov_hex)), add="+")
        cnv.bind("<Leave>", lambda _e=None: (state.__setitem__("hovered", False), cnv.itemconfigure(hov_poly, fill=active_hex if is_active_ch else "")), add="+")
        cnv.bind("<Button-1>", _on_col_click, add="+")
        cnv.bind("<Button-3>", lambda ev: self._open_redesign_card_dots_menu((ev.x_root, ev.y_root), item), add="+")

        tip_parts = [disp_name]
        if is_live:
            tip_parts.append(f"{game} • {state['viewers_txt']}")
        else:
            tip_parts.append("Offline")
        if full_title:
            tip_parts.append(full_title)
        self._attach_title_hover(cnv, lambda t="\n".join(tip_parts): t)
        _layout_collapsed(force=True)
        _schedule_style_more_btn(self)
        return

    # --- EXPANDED COMPACT ROW (~48px 2-line, ~66px 3-line if Drops mining) ---
    row_h = _s(66 if is_mining_ch else 48)
    av_dp = 32
    av_sz = _s(av_dp)
    pad_x = _s(10)

    f_name = _get_canvas_tkfont("sb_name_v3", "Segoe UI Semibold", _s(13), "bold")
    f_cat = _get_canvas_tkfont("sb_cat_v3", "Segoe UI", _s(12), "normal")
    f_vw = _get_canvas_tkfont("sb_vw_v3", "Segoe UI Semibold", _s(12), "normal")
    f_sub3 = _get_canvas_tkfont("sb_sub3_v3", "Segoe UI Semibold", _s(11), "bold")

    try:
        init_w = max(_s(200), int(self.cards_scroll.winfo_width() or _s(232)) - _s(8))
    except Exception:
        init_w = _s(226)

    cnv = tk.Canvas(
        self.cards_scroll,
        width=init_w, height=row_h,
        bg=outer_hex, highlightthickness=0, bd=0, relief="flat", cursor="hand2",
    )
    cnv.pack(fill="x", padx=_s(2), pady=(0, _s(1)))

    state = {
        "w": init_w,
        "hovered": False,
        "av_ctk": self._get_circle_initial_ctk_img(disp_name, is_live, size=av_dp) if hasattr(self, "_get_circle_initial_ctk_img") else None,
        "av_photo": None,
        "viewers_txt": _format_viewers_compact(viewers),
        "started_ts": started_ts,
        "last_draw_w": 0,
        "got_first_cfg": False,
        "cfg_job": None,
    }

    hov_poly = cnv.create_polygon([0, 0, 1, 0, 1, 1], fill="", outline="", smooth=True)
    av_ring_id = cnv.create_oval(
        0, 0, 1, 1,
        outline=accent_hex if is_live else offline_ring_hex,
        width=max(2, _s(1.8 if is_live else 1.2)),
        fill="",
    )
    av_img_id = cnv.create_image(0, 0, anchor="nw")

    name_txt_id = cnv.create_text(0, 0, text=disp_name, font=f_name, fill=text_main_hex if is_live else text_sub_hex, anchor="w")
    cat_txt_id = cnv.create_text(0, 0, text=game, font=f_cat, fill=text_sub_hex, anchor="w")
    sub3_txt_id = cnv.create_text(0, 0, text="🎁 Mining Drop", font=f_sub3, fill=text_purple_hex, anchor="w") if is_mining_ch else None

    vw_dot_id = cnv.create_oval(0, 0, 1, 1, fill=live_red_hex, outline="") if is_live else None
    vw_txt_id = cnv.create_text(0, 0, text=state["viewers_txt"], font=f_vw, fill=text_main_hex, anchor="e") if is_live else None
    off_txt_id = cnv.create_text(0, 0, text="Offline", font=f_cat, fill=text_sub_hex, anchor="e") if not is_live else None

    def _sync_hover_fill():
        if not cnv.winfo_exists():
            return
        fill_c = active_hex if is_active_ch else (hov_hex if state["hovered"] else "")
        cnv.itemconfigure(hov_poly, fill=fill_c)

    def _layout_card(force=False):
        if not cnv.winfo_exists():
            return
        w = max(_s(170), int(cnv.winfo_width() or state["w"]))
        state["w"] = w
        if not force and state["last_draw_w"] == w:
            return
        state["last_draw_w"] = w

        cnv.coords(hov_poly, *_rounded_rect_poly(_s(4), _s(1), w - _s(4), row_h - _s(1), _s(8)))
        _sync_hover_fill()

        ax0 = pad_x
        ay0 = _s(8)
        av_ph = _ctk_to_tk_photo(state["av_ctk"], sc)
        if av_ph is not None:
            state["av_photo"] = av_ph
            cnv.itemconfigure(av_img_id, image=av_ph)
        cnv.coords(av_img_id, ax0, ay0)
        rp = _s(1.5)
        cnv.coords(av_ring_id, ax0 - rp, ay0 - rp, ax0 + av_sz + rp, ay0 + av_sz + rp)

        info_x0 = ax0 + av_sz + _s(9)
        right_x = w - pad_x
        y1 = _s(16)
        y2 = _s(33)

        if is_live and vw_txt_id is not None and vw_dot_id is not None:
            v_str = state["viewers_txt"]
            cnv.itemconfigure(vw_txt_id, text=v_str)
            cnv.coords(vw_txt_id, right_x, y1)
            vw_w = f_vw.measure(v_str)
            dot_r = _s(3)
            dot_cx = right_x - vw_w - _s(7)
            cnv.coords(vw_dot_id, dot_cx - dot_r, y1 - dot_r, dot_cx + dot_r, y1 + dot_r)
            top_right_bound = dot_cx - dot_r - _s(6)
        else:
            if off_txt_id is not None:
                cnv.coords(off_txt_id, right_x, y1)
                top_right_bound = right_x - f_cat.measure("Offline") - _s(6)
            else:
                top_right_bound = right_x - _s(6)

        avail_name = max(_s(36), top_right_bound - info_x0)
        avail_cat = max(_s(46), right_x - info_x0)
        cnv.itemconfigure(name_txt_id, text=_truncate_text_tk(f_name, disp_name, avail_name))
        cnv.coords(name_txt_id, info_x0, y1)
        cnv.itemconfigure(cat_txt_id, text=_truncate_text_tk(f_cat, game, avail_cat))
        cnv.coords(cat_txt_id, info_x0, y2)

        if sub3_txt_id is not None:
            cnv.coords(sub3_txt_id, info_x0, _s(52))

    class _AvatarProxy:
        def winfo_exists(self):
            return bool(cnv.winfo_exists())

        def configure(self, **kw):
            if "image" in kw and kw["image"] is not None:
                state["av_ctk"] = kw["image"]
                ph = _ctk_to_tk_photo(kw["image"], sc)
                if ph is not None and cnv.winfo_exists():
                    state["av_photo"] = ph
                    cnv.itemconfigure(av_img_id, image=ph)

    class _ViewerProxy:
        def winfo_exists(self):
            return bool(cnv.winfo_exists())

        def configure(self, **kw):
            if "text" in kw and is_live and vw_txt_id is not None:
                state["viewers_txt"] = str(kw["text"])
                if cnv.winfo_exists():
                    _layout_card(force=True)

    if is_live:
        if not hasattr(self, "_card_viewer_labels"):
            self._card_viewer_labels = {}
        self._card_viewer_labels[login_name] = _ViewerProxy()

    if avatar_url and hasattr(self, "_load_cached_thumb_async"):
        self._load_cached_thumb_async(_AvatarProxy(), avatar_url, size=(av_dp, av_dp), circle=True, guard_win=self)

    def _on_enter(_ev):
        state["hovered"] = True
        _sync_hover_fill()

    def _on_leave(_ev):
        state["hovered"] = False
        _sync_hover_fill()

    def _on_left_click(_ev):
        if time.monotonic() < float(getattr(self, "_sidebar_toggle_guard_until", 0.0) or 0.0):
            return
        if is_live:
            self.start_live_stream(login_name, item)
        else:
            self.fetch_vods_for_channel(login_name)

    def _on_cfg(ev):
        nw = int(getattr(ev, "width", 0) or 0)
        if nw <= 20 or nw == state["last_draw_w"]:
            return
        state["w"] = nw
        if state["last_draw_w"] == 0 or not state["got_first_cfg"]:
            state["got_first_cfg"] = True
            _layout_card(force=False)
            return
        if state["cfg_job"] is not None:
            try:
                cnv.after_cancel(state["cfg_job"])
            except Exception:
                pass
        try:
            state["cfg_job"] = cnv.after(16, lambda: _layout_card(force=False))
        except Exception:
            _layout_card(force=False)

    cnv.bind("<Configure>", _on_cfg, add="+")
    cnv.bind("<Enter>", _on_enter, add="+")
    cnv.bind("<Leave>", _on_leave, add="+")
    cnv.bind("<Button-1>", _on_left_click, add="+")
    cnv.bind("<Button-3>", lambda ev: self._open_redesign_card_dots_menu((ev.x_root, ev.y_root), item), add="+")

    up_s = _format_stream_uptime(started_ts) if is_live else ""
    hover_lines = [full_title] if full_title else [game]
    if up_s:
        hover_lines.append(f"In diretta {up_s}")
    self._attach_title_hover(cnv, lambda t="\n".join(hover_lines): t)

    _layout_card(force=True)
    _schedule_style_more_btn(self)


def _redesigned_create_single_channel_card(self, item, is_fav_tab, fav_set):
    if USE_CANVAS_CARDS:
        return _redesigned_create_single_channel_card_canvas(self, item, is_fav_tab, fav_set)
    return _redesigned_create_single_channel_card_legacy(self, item, is_fav_tab, fav_set)


def _redesigned_create_single_channel_card_legacy(self, item, is_fav_tab, fav_set):
    fonts = _get_card_fonts(self)
    is_live = bool(item.get("is_live", False))
    has_vods = bool(item.get("has_vods", False))
    login_name = str(item.get("login", "") or "").strip().lower()
    disp_name = str(item.get("display_name") or login_name)
    is_fav = login_name in fav_set
    tags = list(item.get("tags") or [])
    game = str(item.get("game") or ("Just Chatting" if is_live else "Offline"))
    viewers = item.get("viewers") or 0
    avatar_url = str(item.get("avatar_url") or "")

    card = ctk.CTkFrame(
        self.cards_scroll, fg_color=THEME["bg_streamer_card"], corner_radius=14,
        border_width=1, border_color=THEME["border"], cursor="hand2"
    )
    card.pack(fill="x", padx=6, pady=(0, 12))

    inner = ctk.CTkFrame(card, fg_color="transparent")
    inner.pack(fill="x", padx=10, pady=10)

    # Riga superiore: stella 16px, avatar 45px, nome 15px + game 13px viola chiaro, spettatori 16px + pallino rosso
    top_row = ctk.CTkFrame(inner, fg_color="transparent")
    top_row.pack(fill="x")

    star_btn = ctk.CTkButton(
        top_row, text="", image=self._icon_star_filled if is_fav else self._icon_star_outline,
        width=22, height=22, corner_radius=6, fg_color="transparent",
        hover_color=THEME["bg_card_hover"],
    )
    def _on_star_classic(l=login_name, b=star_btn):
        self.toggle_favorite_instant(l, b)
        try:
            lg_low = l.strip().lower()
            now_fav = lg_low in {str(f).strip().lower() for f in self.config_data.get("favorites", [])}
            cur_fd = list(getattr(self, "fav_data", []) or [])
            if now_fav:
                if not any(str(x.get("login", "")).strip().lower() == lg_low for x in cur_fd):
                    cur_fd.append(dict(item))
            else:
                cur_fd = [x for x in cur_fd if str(x.get("login", "")).strip().lower() != lg_low]
            self.fav_data = cur_fd
            if hasattr(self, "nav_var") and self.nav_var.get() == "Preferiti":
                if not now_fav:
                    try:
                        if card.winfo_exists():
                            card.destroy()
                    except Exception:
                        pass
                    if not cur_fd and hasattr(self, "_render_channel_cards_locked"):
                        self.after_idle(lambda: self._render_channel_cards_locked([], is_fav_tab=True))
                elif hasattr(self, "_render_channel_cards_locked"):
                    self.after_idle(lambda data=cur_fd: self._render_channel_cards_locked(data, is_fav_tab=True))
        except Exception:
            pass

    star_btn.configure(command=_on_star_classic)
    star_btn.pack(side="left", padx=(0, 6))

    av_lbl = ctk.CTkLabel(
        top_row, text="", width=45, height=45, fg_color="transparent", cursor="hand2"
    )
    av_lbl.pack_propagate(False)
    if hasattr(self, "_get_circle_initial_ctk_img"):
        av_lbl.configure(image=self._get_circle_initial_ctk_img(disp_name, is_live, size=45))
    av_lbl.pack(side="left", padx=(0, 10))
    if avatar_url and hasattr(self, "_load_cached_thumb_async"):
        self._load_cached_thumb_async(av_lbl, avatar_url, size=(45, 45), circle=True, guard_win=self)

    # Tre puntini (⋮) più grandi in alto a destra con Condividi / VOD / Segui-Smetti di seguire
    dots_btn = ctk.CTkButton(
        top_row, text="⋮", width=30, height=30, corner_radius=8,
        fg_color="transparent", hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_dim"], font=fonts["dots"],
    )
    dots_btn.configure(command=lambda b=dots_btn, it=item: self._open_redesign_card_dots_menu(b, it))
    dots_btn.pack(side="right", anchor="ne", padx=(4, 0))

    if is_live:
        vw_wrap = ctk.CTkFrame(top_row, fg_color="transparent")
        vw_wrap.pack(side="right", anchor="ne", padx=(6, 0))
        ctk.CTkLabel(
            vw_wrap, text="●", font=fonts["dot"],
            text_color=THEME["live_red"], fg_color="transparent"
        ).pack(side="left", padx=(0, 4))
        vw_lbl = ctk.CTkLabel(
            vw_wrap, text=_format_viewers_compact(viewers),
            font=fonts["viewers"],
            text_color=THEME["text_main"], fg_color="transparent"
        )
        vw_lbl.pack(side="left")
        if not hasattr(self, "_card_viewer_labels"):
            self._card_viewer_labels = {}
        self._card_viewer_labels[login_name] = vw_lbl

    info_col = ctk.CTkFrame(top_row, fg_color="transparent")
    info_col.pack(side="left", fill="x", expand=True, padx=(0, 10))

    name_lbl = ctk.CTkLabel(
        info_col, text=disp_name, font=fonts["name"],
        text_color=THEME["text_main"], anchor="w"
    )
    name_lbl.pack(fill="x", anchor="w")

    def _fit_card_name_now(lbl=name_lbl, col=info_col, full_n=disp_name):
        try:
            if not lbl.winfo_exists() or not col.winfo_exists():
                return
            avail = max(40, int(col.winfo_width() or 0) - 10)
            if avail == getattr(lbl, "_last_fit_w", None):
                return
            lbl._last_fit_w = avail
            import tkinter.font as tkfont
            tkf_cache = getattr(self, "_card_tkfont_cache", None)
            if tkf_cache is None:
                tkf_cache = {}
                self._card_tkfont_cache = tkf_cache
            fnt = tkf_cache.get("name")
            if fnt is None:
                fnt = tkfont.Font(font=lbl._label.cget("font"))
                tkf_cache["name"] = fnt
            if fnt.measure(full_n) <= avail:
                t = full_n
            else:
                lo, hi = 0, len(full_n)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if fnt.measure(full_n[:mid] + "…") <= avail:
                        lo = mid
                    else:
                        hi = mid - 1
                t = full_n[:lo].rstrip() + "…"
            if lbl.cget("text") != t:
                lbl.configure(text=t)
        except Exception:
            pass

    def _fit_card_name(_e=None, lbl=name_lbl):
        if getattr(lbl, "_last_fit_w", None) is None:
            _fit_card_name_now()
            return
        job = getattr(lbl, "_fit_job", None)
        if job is not None:
            try:
                lbl.after_cancel(job)
            except Exception:
                pass
        try:
            lbl._fit_job = lbl.after(24, _fit_card_name_now)
        except Exception:
            _fit_card_name_now()

    info_col.bind("<Configure>", _fit_card_name, add="+")

    status_txt = game if is_live else f"Offline • {game}"
    status_lbl = ctk.CTkLabel(
        info_col, text=status_txt, font=fonts["status"],
        text_color=THEME["text_purple"], anchor="w"
    )
    status_lbl.pack(fill="x", anchor="w")

    # Hover sul nome/gioco: mostra il titolo completo della live sopra il cursore
    full_title = str(item.get("title") or "").strip()
    hover_txt = full_title if full_title else status_txt
    self._attach_title_hover(info_col, lambda t=hover_txt: t)

    # Riga titolo live nella scheda (troncato con … + supporto emoji/Unicode + tooltip completo su hover)
    if is_live and full_title:
        title_lbl = ctk.CTkLabel(
            inner, text=full_title, font=fonts["title"],
            text_color=THEME["text_dim"], height=18, anchor="w", justify="left"
        )
        title_lbl.pack(fill="x", anchor="w", pady=(6, 0))
        self._attach_title_hover(title_lbl, lambda t=full_title: t)

        def _fit_card_title_now(lbl=title_lbl, full_t=full_title):
            try:
                if not lbl.winfo_exists():
                    return
                avail = max(120, int(lbl.winfo_width() or 0) - 8)
                if avail == getattr(lbl, "_last_fit_w", None):
                    return
                lbl._last_fit_w = avail
                inner_tk = getattr(lbl, "_label", None)
                if _needs_rich_unicode_image(full_t):
                    img = _render_unicode_rich_image(
                        full_t, font_size=11, color=_state.tk_color(THEME["text_dim"]), max_width=avail, wrap=False
                    )
                    if img is not None:
                        lbl._rich_img = img
                        if inner_tk is not None:
                            try:
                                inner_tk.configure(text="", image="")
                            except Exception:
                                pass
                        lbl.configure(text="", image=img, compound="left")
                        return
                if getattr(lbl, "_rich_img", None) is not None:
                    lbl._rich_img = None
                    if inner_tk is not None:
                        try:
                            inner_tk.configure(image="")
                        except Exception:
                            pass
                    lbl.configure(image=None)
                import tkinter.font as tkfont
                tkf_cache = getattr(self, "_card_tkfont_cache", None)
                if tkf_cache is None:
                    tkf_cache = {}
                    self._card_tkfont_cache = tkf_cache
                fnt = tkf_cache.get("title")
                if fnt is None:
                    fnt = tkfont.Font(font=lbl._label.cget("font"))
                    tkf_cache["title"] = fnt
                if fnt.measure(full_t) <= avail:
                    t = full_t
                else:
                    lo, hi = 0, len(full_t)
                    while lo < hi:
                        mid = (lo + hi + 1) // 2
                        if fnt.measure(full_t[:mid] + "…") <= avail:
                            lo = mid
                        else:
                            hi = mid - 1
                    t = full_t[:lo].rstrip() + "…"
                if lbl.cget("text") != t:
                    lbl.configure(text=t)
            except Exception:
                pass

        def _fit_card_title(_e=None, lbl=title_lbl):
            if getattr(lbl, "_last_fit_w", None) is None:
                _fit_card_title_now()
                return
            job = getattr(lbl, "_fit_job", None)
            if job is not None:
                try:
                    lbl.after_cancel(job)
                except Exception:
                    pass
            try:
                lbl._fit_job = lbl.after(24, _fit_card_title_now)
            except Exception:
                _fit_card_title_now()

        title_lbl.bind("<Configure>", _fit_card_title, add="+")

    # Riga inferiore: tag in maiuscolo (#221D32) + bottone VOD 55x26 con STELLA
    bot_row = ctk.CTkFrame(inner, fg_color="transparent")
    bot_row.pack(fill="x", pady=(8, 0))

    if has_vods or not is_live:
        vod_btn = ctk.CTkButton(
            bot_row, text=" VOD", image=self._star_vod_icon, compound="left",
            width=55, height=26, corner_radius=8,
            fg_color=THEME["accent"], hover_color=THEME["accent_hover"], text_color="#FFFFFF",
            font=fonts["vod"],
            command=lambda l=login_name: self.fetch_vods_for_channel(l)
        )
        vod_btn.pack(side="right", padx=(6, 0))

    for tg in tags[:2]:
        ctk.CTkLabel(
            bot_row, text=str(tg).upper(), height=24, corner_radius=12,
            fg_color=THEME["bg_tag"], text_color=THEME["text_purple"],
            font=fonts["tag"], padx=9
        ).pack(side="left", padx=(0, 6))

    def _open_stream(_e=None):
        if time.monotonic() < float(getattr(self, "_sidebar_toggle_guard_until", 0.0) or 0.0):
            return
        if is_live:
            self.start_live_stream(login_name)
        else:
            self.fetch_vods_for_channel(login_name)

    def _bind_card_recursive(w):
        if w in (star_btn, dots_btn):
            return
        w.bind("<Button-1>", _open_stream, add="+")
        w.bind("<Button-3>", lambda _e, b=dots_btn, it=item: self._open_redesign_card_dots_menu(b, it), add="+")
        w.bind("<Enter>", lambda _e: card.configure(fg_color=THEME["bg_streamer_card_hover"], border_color=THEME["border_hover"]), add="+")
        w.bind("<Leave>", lambda _e: card.configure(fg_color=THEME["bg_streamer_card"], border_color=THEME["border"]), add="+")
        for ch in w.winfo_children():
            _bind_card_recursive(ch)

    _bind_card_recursive(card)
    try:
        job = getattr(self, "_style_cards_btn_job", None)
        if job is not None:
            self.after_cancel(job)
    except Exception:
        pass
    try:
        def _style_more_btn():
            self._style_cards_btn_job = None
            sc = getattr(self, "cards_scroll", None)
            if sc is None or not sc.winfo_exists():
                return
            root_container = getattr(sc, "_scrollable_frame", sc)
            stack = [root_container]
            while stack:
                cur = stack.pop()
                for w in cur.winfo_children():
                    if isinstance(w, ctk.CTkButton):
                        try:
                            txt = str(w.cget("text") or "")
                            if "Mostra altri" in txt or "Mostra meno" in txt:
                                w.configure(
                                    fg_color=THEME["bg_streamer_card"],
                                    hover_color=THEME["bg_streamer_card_hover"],
                                    border_color=THEME["border"],
                                )
                        except Exception:
                            pass
                    elif isinstance(w, ctk.CTkFrame):
                        stack.append(w)
        self._style_cards_btn_job = self.after(50, _style_more_btn)
    except Exception:
        pass

def _is_channel_followed(self, login_name):
    lg = str(login_name or "").strip().lower()
    cache = getattr(self, "_follow_state_cache", None) or {}
    if lg in cache:
        return bool(cache[lg])
    for it in (getattr(self, "followed_data", None) or []):
        if str(it.get("login", "")).strip().lower() == lg:
            return True
    return False

def _refresh_follow_state_async(self, login_name, callback=None):
    """Legge da Twitch (GQL autenticato) se l'utente segue il canale."""
    lg = str(login_name or "").strip().lower()
    if not lg or not hasattr(self, "engine") or not getattr(self.engine, "oauth_token", ""):
        return

    def _worker():
        try:
            res = self.engine.gql_post(
                {"query": f'query {{ user(login: "{lg}") {{ id self {{ follower {{ followedAt }} }} }} }}'},
                use_auth=True,
                custom_client_id=getattr(self.engine, "auth_client_id", "") or getattr(_state.core, "GQL_CLIENT_ID", ""),
            )
            u = (((res or {}).get("data") or {}).get("user") or {})
            if not u:
                return
            followed = bool(((u.get("self") or {}).get("follower") or {}).get("followedAt"))
            if not hasattr(self, "_follow_state_cache"):
                self._follow_state_cache = {}
            if not hasattr(self, "_user_id_cache"):
                self._user_id_cache = {}
            self._follow_state_cache[lg] = followed
            self._user_id_cache[lg] = str(u.get("id") or "")

            def _apply():
                self._apply_follow_btn_state(lg)
                if callback:
                    try:
                        callback(followed)
                    except Exception:
                        pass
            self.after(0, _apply)
        except Exception:
            pass

    import threading
    threading.Thread(target=_worker, daemon=True).start()

def _perform_follow_toggle(self, login_name, target_uid=""):
    lg = str(login_name or "").strip().lower()
    if not lg:
        return
    currently_followed = self._is_channel_followed(lg)
    should_follow = not currently_followed
    is_current = (getattr(self, "current_channel", "") or "").strip().lower() == lg
    if is_current and getattr(self, "info_follow_btn", None):
        self.info_follow_btn.configure(text="…")

    def _worker():
        uid = str(target_uid or (getattr(self, "_user_id_cache", {}) or {}).get(lg, "") or "").strip()
        if not uid and hasattr(self, "engine"):
            try:
                res = self.engine.gql_post(
                    {"query": f'query {{ user(login: "{lg}") {{ id }} }}'},
                    use_auth=False,
                )
                uid = str((((res or {}).get("data") or {}).get("user") or {}).get("id") or "")
            except Exception:
                uid = ""
        ok, status, ch_url = (False, "no_auth", f"https://www.twitch.tv/{lg}")
        if hasattr(self, "engine") and hasattr(self.engine, "toggle_follow_user"):
            try:
                ok, status, ch_url = self.engine.toggle_follow_user(uid, lg, should_follow=should_follow)
            except Exception as e:
                ok, status = False, str(e)

        def _finish():
            if ok:
                if not hasattr(self, "_follow_state_cache"):
                    self._follow_state_cache = {}
                self._follow_state_cache[lg] = should_follow
                self._apply_follow_btn_state(lg)
                try:
                    self.refresh_followed()
                except Exception:
                    pass
                return
            # Twitch blocca Follow/Unfollow da app esterne (IntegrityCheckFailed):
            # chiediamo conferma con modale a tema Twixy prima di aprire il browser.
            if is_current and getattr(self, "info_follow_btn", None):
                self._apply_follow_btn_state(lg)

            def _open_and_poll():
                try:
                    import webbrowser
                    webbrowser.open(ch_url)
                except Exception:
                    pass

                def _poll(n=0):
                    if n >= 18:
                        return
                    def _cb(now_followed):
                        if now_followed == should_follow:
                            try:
                                self.refresh_followed()
                            except Exception:
                                pass
                        else:
                            self.after(5000, lambda: _poll(n + 1))
                    self._refresh_follow_state_async(lg, callback=_cb)
                self.after(5000, _poll)

            _confirm_external_link(self, ch_url, _open_and_poll)

        self.after(10, _finish)

    import threading
    threading.Thread(target=_worker, daemon=True).start()

_CTX_MENU_ICON_CACHE = {}


def _build_ctx_menu_icon(kind, color_hex, size=(15, 15)):
    """Icona vettoriale PIL 4x supersampled nitida per il menu tasto destro streamer."""
    key = (kind, color_hex, size)
    cached = _CTX_MENU_ICON_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        from PIL import Image, ImageDraw
        import math

        w, h = size
        s = 4
        iw, ih = w * s, h * s
        c_hex = str(color_hex or "#A970FF").lstrip("#")
        rgb = (int(c_hex[0:2], 16), int(c_hex[2:4], 16), int(c_hex[4:6], 16), 255)
        im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        cx, cy = iw / 2.0, ih / 2.0

        if kind in ("star_filled", "star_outline"):
            pts = []
            r_out = iw * 0.44
            r_in = iw * 0.20
            for i in range(10):
                ang = math.radians(-90 + i * 36)
                rr = r_out if i % 2 == 0 else r_in
                pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
            if kind == "star_filled":
                d.polygon(pts, fill=rgb)
            else:
                d.polygon(pts, outline=rgb, width=max(2, int(s * 1.15)))
        elif kind == "multilive":
            pad = int(iw * 0.12)
            gap = int(iw * 0.10)
            mid = iw // 2
            r = max(2, int(s * 1.1))
            d.rounded_rectangle((pad, pad, mid - gap // 2, mid - gap // 2), radius=r, fill=rgb)
            d.rounded_rectangle((mid + gap // 2, pad, iw - pad, mid - gap // 2), radius=r, fill=rgb)
            d.rounded_rectangle((pad, mid + gap // 2, mid - gap // 2, ih - pad), radius=r, fill=rgb)
            d.rounded_rectangle((mid + gap // 2, mid + gap // 2, iw - pad, ih - pad), radius=r, fill=rgb)
        elif kind == "vod":
            pad = int(iw * 0.10)
            d.ellipse((pad, pad, iw - pad, ih - pad), outline=rgb, width=max(2, int(s * 1.15)))
            d.polygon(
                [(int(iw * 0.41), int(ih * 0.30)), (int(iw * 0.41), int(ih * 0.70)), (int(iw * 0.72), int(ih * 0.50))],
                fill=rgb,
            )
        elif kind == "share":
            lw = max(2, int(s * 1.25))
            d.rounded_rectangle((int(iw * 0.12), int(ih * 0.42), int(iw * 0.58), int(ih * 0.74)), radius=int(iw * 0.16), outline=rgb, width=lw)
            d.rounded_rectangle((int(iw * 0.42), int(ih * 0.26), int(iw * 0.88), int(ih * 0.58)), radius=int(iw * 0.16), outline=rgb, width=lw)
        elif kind in ("heart_follow", "heart_unfollow"):
            r = iw * 0.21
            d.ellipse((cx - r * 1.85, cy - r * 1.35, cx + r * 0.15, cy + r * 0.65), fill=rgb)
            d.ellipse((cx - r * 0.15, cy - r * 1.35, cx + r * 1.85, cy + r * 0.65), fill=rgb)
            d.polygon([(cx - r * 1.75, cy - r * 0.10), (cx + r * 1.75, cy - r * 0.10), (cx, cy + r * 2.05)], fill=rgb)
            if kind == "heart_unfollow":
                d.line([(int(iw * 0.16), int(ih * 0.16)), (int(iw * 0.84), int(ih * 0.84))], fill=(21, 18, 38, 255), width=max(4, int(s * 2.0)))
                d.line([(int(iw * 0.16), int(ih * 0.16)), (int(iw * 0.84), int(ih * 0.84))], fill=rgb, width=max(2, int(s * 1.0)))

        out = im.resize((w, h), Image.Resampling.LANCZOS)
        ctk_img = ctk.CTkImage(light_image=out, dark_image=out, size=(w, h))
        _CTX_MENU_ICON_CACHE[key] = ctk_img
        return ctk_img
    except Exception:
        return None


def _open_redesign_card_dots_menu(self, anchor_widget, item):
    if hasattr(self, "_close_sidebar_popover"):
        self._close_sidebar_popover()

    is_light = str(ctk.get_appearance_mode()).strip().lower() == "light"
    menu_bg = "#FFFFFF" if is_light else "#161326"
    menu_bdr = "#D5CBEF" if is_light else "#3B2D60"
    hdr_bg = "#F7F4FF" if is_light else "#1D1833"
    sep_col = "#E7E2F6" if is_light else "#2B2246"
    row_hov = "#F1ECFF" if is_light else "#261E42"
    danger_hov = "#FEE2E2" if is_light else "#311623"
    txt_main = "#18181B" if is_light else "#F4F2FF"
    txt_accent = "#7C3AED" if is_light else "#C4B5FD"
    txt_danger = "#DC2626" if is_light else "#F87171"

    pop = ctk.CTkToplevel(self)
    pop._deactivate_windows_window_header_manipulation = True
    self._sidebar_popover_win = pop
    pop.overrideredirect(True)
    pop.attributes("-topmost", True)
    pop.configure(fg_color=menu_bdr)

    box = ctk.CTkFrame(
        pop, fg_color=menu_bg, corner_radius=12,
        border_width=1, border_color=menu_bdr,
    )
    box.pack(fill="both", expand=True)

    login_name = str(item.get("login") or item.get("name") or "").strip().lower()
    disp_name = str(item.get("display_name") or item.get("name") or login_name or "Canale").strip()
    if len(disp_name) > 20:
        disp_name = disp_name[:19].rstrip() + "…"
    target_uid = str(item.get("id") or item.get("user_id") or "").strip()
    is_live = bool(item.get("is_live", False))
    is_followed = self._is_channel_followed(login_name)
    fav_set = {str(f).strip().lower() for f in (self.config_data.get("favorites") or []) if str(f).strip()}
    is_fav = login_name in fav_set

    # Header compatto con nome canale + badge LIVE / Offline
    hdr = ctk.CTkFrame(box, fg_color=hdr_bg, corner_radius=10, height=34)
    hdr.pack(fill="x", padx=6, pady=(6, 4))
    hdr.pack_propagate(False)
    ctk.CTkLabel(
        hdr, text=disp_name, font=ctk.CTkFont("Segoe UI", 12, "bold"),
        text_color=txt_main, fg_color="transparent", anchor="w",
    ).pack(side="left", padx=(10, 6), fill="x", expand=True)
    ctk.CTkLabel(
        hdr,
        text="LIVE" if is_live else "OFFLINE",
        font=ctk.CTkFont("Segoe UI", 9, "bold"),
        fg_color="#EB0400" if is_live else ("#E5E7EB", "#262238"),
        text_color="#FFFFFF" if is_live else ("#6B7280", "#9A93B5"),
        corner_radius=5, width=42 if is_live else 52, height=18,
    ).pack(side="right", padx=(0, 8))

    def _act(fn):
        if hasattr(self, "_close_sidebar_popover"):
            self._close_sidebar_popover()
        self.after(15, fn)

    def _toggle_fav():
        try:
            from .home_view import _toggle_home_card_favorite
            _toggle_home_card_favorite(self, item)
        except Exception:
            try:
                favs = list(self.config_data.get("favorites") or [])
                cur_l = [str(f).strip().lower() for f in favs]
                if login_name in cur_l:
                    favs = [f for f in favs if str(f).strip().lower() != login_name]
                elif login_name:
                    favs.append(login_name)
                self.config_data["favorites"] = favs
                if hasattr(self, "save_config"):
                    self.save_config()
            except Exception:
                pass

    def _share():
        try:
            self.clipboard_clear()
            self.clipboard_append(f"https://www.twitch.tv/{login_name}")
        except Exception:
            pass

    primary_actions = [
        (
            "Rimuovi dai Preferiti" if is_fav else "Aggiungi ai Preferiti",
            _toggle_fav,
            txt_main,
            row_hov,
            _build_ctx_menu_icon("star_filled" if is_fav else "star_outline", "#F59E0B" if is_fav else "#FACC15"),
        ),
    ]
    if is_live:
        primary_actions.append((
            "Aggiungi a Multi-Live",
            lambda l=login_name, it=item: self.add_channel_to_multiview(l, stream_info=it),
            txt_main,
            row_hov,
            _build_ctx_menu_icon("multilive", "#A970FF" if not is_light else "#7C3AED"),
        ))
    primary_actions.extend([
        (
            "Guarda VOD",
            lambda l=login_name: self.fetch_vods_for_channel(l),
            txt_main,
            row_hov,
            _build_ctx_menu_icon("vod", "#A78BFA" if not is_light else "#7C3AED"),
        ),
        (
            "Copia link canale",
            _share,
            txt_main,
            row_hov,
            _build_ctx_menu_icon("share", "#A1A1AA" if not is_light else "#6B7280"),
        ),
    ])

    for lbl, fn, col, hov, ico in primary_actions:
        ctk.CTkButton(
            box, text=f"  {lbl}", image=ico, compound="left",
            height=34, corner_radius=8, anchor="w",
            fg_color="transparent", hover_color=hov,
            text_color=col, font=ctk.CTkFont("Segoe UI Semibold", 12),
            command=lambda f=fn: _act(f),
        ).pack(fill="x", padx=6, pady=1)

    ctk.CTkFrame(box, fg_color=sep_col, height=1, corner_radius=0).pack(fill="x", padx=10, pady=(5, 4))

    follow_lbl = "Smetti di seguire" if is_followed else "Segui canale"
    follow_ico = _build_ctx_menu_icon(
        "heart_unfollow" if is_followed else "heart_follow",
        "#F87171" if is_followed else ("#A970FF" if not is_light else "#7C3AED"),
    )
    ctk.CTkButton(
        box, text=f"  {follow_lbl}", image=follow_ico, compound="left",
        height=34, corner_radius=8, anchor="w",
        fg_color="transparent",
        hover_color=danger_hov if is_followed else row_hov,
        text_color=txt_danger if is_followed else txt_accent,
        font=ctk.CTkFont("Segoe UI", 12, "bold"),
        command=lambda l=login_name, u=target_uid: _act(lambda: self._perform_follow_toggle(l, u)),
    ).pack(fill="x", padx=6, pady=(0, 6))

    try:
        self.update_idletasks()
        pop.update_idletasks()
        w = max(218, box.winfo_reqwidth() + 14)
        h = box.winfo_reqheight() + 4
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        if isinstance(anchor_widget, (tuple, list)) and len(anchor_widget) >= 2:
            cx, cy = int(anchor_widget[0]), int(anchor_widget[1])
            rx = max(8, min(cx + 4, sw - w - 8))
            ry = max(8, min(cy + 4, sh - h - 8))
        else:
            rx = max(8, min(anchor_widget.winfo_rootx() + anchor_widget.winfo_width() - w, sw - w - 8))
            ry = max(8, min(anchor_widget.winfo_rooty() + anchor_widget.winfo_height() + 4, sh - h - 8))
        pop.geometry(f"{w}x{h}+{rx}+{ry}")
    except Exception:
        pop.geometry("224x220")

    pop.bind("<Escape>", lambda _e: self._close_sidebar_popover())
    pop.bind("<FocusOut>", lambda _e: self.after(120, self._check_sidebar_popover_focus))
    animate_toplevel_pop_in(pop, start_dy=-14, duration_ms=140)
    pop.after(25, pop.focus_force)

def _stop_live_irc_and_drain_queue(self):
    """Ferma la connessione IRC live attiva e svuota la chat_queue da messaggi residui di altri canali/VOD."""
    for attr in ("irc_chat", "chat_client", "irc"):
        obj = getattr(self, attr, None)
        if obj is not None:
            try:
                if hasattr(obj, "stop"):
                    obj.stop()
                elif hasattr(obj, "disconnect"):
                    obj.disconnect()
                else:
                    obj.running = False
                    if getattr(obj, "sock", None) is not None:
                        obj.sock.close()
            except Exception:
                pass
    try:
        self.irc_running = False
    except Exception:
        pass
    q = getattr(self, "chat_queue", None)
    if q is not None:
        try:
            while not q.empty():
                q.get_nowait()
        except Exception:
            pass


def _start_vod_chat_replay(self, vod_id, channel_name=""):
    import collections, threading, time
    import requests as _req
    from .player_dvr import _vod_norm_curr_ms
    self._vod_chat_session_id = int(getattr(self, "_vod_chat_session_id", 0) or 0) + 1
    self._vod_chat_seek_seq = int(getattr(self, "_vod_chat_seek_seq", 0) or 0)
    session_id = self._vod_chat_session_id
    if not vod_id or getattr(self, "is_gaming_mode", False):
        return

    try:
        _stop_live_irc_and_drain_queue(self)
        self.clear_chat()
        if getattr(self, "chat_channel_sub_lbl", None) and self.chat_channel_sub_lbl.winfo_exists():
            ch_txt = (channel_name or getattr(self, "current_channel", "") or "VOD").upper()
            self.chat_channel_sub_lbl.configure(text=f"  VOD • {ch_txt}")
    except Exception:
        pass

    def _parse_edge(edge):
        node = (edge or {}).get("node") or {}
        cid = str(node.get("id") or "")
        offset = int(node.get("contentOffsetSeconds") or 0)
        comm = node.get("commenter") or {}
        user = str(comm.get("displayName") or comm.get("login") or "Utente")
        msg_obj = node.get("message") or {}
        color = msg_obj.get("userColor") or "#9147FF"
        badges_list = msg_obj.get("userBadges") or []
        badges_tag = ",".join(
            f"{b.get('setID')}/{b.get('version')}"
            for b in badges_list
            if isinstance(b, dict) and b.get("setID") and b.get("version") is not None
        )
        frags = msg_obj.get("fragments") or []
        parts = []
        emote_map = {}
        pos = 0
        for frag in frags:
            if not isinstance(frag, dict):
                continue
            txt = str(frag.get("text") or "")
            em = frag.get("emote")
            if isinstance(em, dict) and em.get("emoteID") and txt:
                eid = str(em["emoteID"])
                emote_map.setdefault(eid, []).append(f"{pos}-{pos + len(txt) - 1}")
            parts.append(txt)
            pos += len(txt)
        msg_text = "".join(parts).strip()
        emotes_tag = "/".join(f"{eid}:{','.join(rngs)}" for eid, rngs in emote_map.items())
        return cid, offset, user, msg_text, color, emotes_tag, badges_tag

    def _worker():
        # Sessione HTTP dedicata al thread VOD chat: zero conflitti SSL/pool con il thread principale
        # Usa paginazione per contentOffsetSeconds (immune a IntegrityCheckFailed che Twitch ora applica ai cursor!)
        chat_sess = _req.Session()
        client_id = str(getattr(_state.core, "GQL_CLIENT_ID", "kimne78kx3ncx6brgo4mv6wki5h1ko") or "kimne78kx3ncx6brgo4mv6wki5h1ko")
        gql_headers = {
            "Client-ID": client_id,
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }

        def _fetch_by_offset(offset_sec):
            req_off = int(max(0, offset_sec or 0))
            payload = {
                "operationName": "VideoCommentsByOffsetOrCursor",
                "variables": {
                    "videoID": str(vod_id),
                    "contentOffsetSeconds": req_off,
                },
                "extensions": {
                    "persistedQuery": {
                        "version": 1,
                        "sha256Hash": "b70a3591ff0f4e0313d126c6a1502d79a1c02baebb288227c582044aa76adf6a",
                    }
                },
            }
            try:
                r = chat_sess.post("https://gql.twitch.tv/gql", json=payload, headers=gql_headers, timeout=6.5)
                if r.status_code != 200:
                    return False, [], False, req_off
                res = r.json()
            except Exception:
                return False, [], False, req_off
            if not isinstance(res, dict):
                return False, [], False, req_off
            video_obj = (res.get("data") or {}).get("video")
            if not isinstance(video_obj, dict):
                return False, [], False, req_off
            cmts = video_obj.get("comments")
            if not isinstance(cmts, dict):
                return False, [], False, req_off
            edges = cmts.get("edges") or []
            page_info = cmts.get("pageInfo") or {}
            has_next_p = bool(page_info.get("hasNextPage"))
            parsed = []
            max_raw_off = req_off
            for e in edges:
                node = (e or {}).get("node") or {}
                raw_o = int(node.get("contentOffsetSeconds") or 0)
                if raw_o > max_raw_off:
                    max_raw_off = raw_o
                item = _parse_edge(e)
                if item[0] and item[3]:
                    parsed.append(item)
            return True, parsed, has_next_p, max_raw_off

        buffer = []
        emitted_ids = set()
        emitted_order = collections.deque()
        buffered_ids = set()
        has_next = True
        next_fetch_off = 0
        max_raw_seen = -1
        last_seek_seq = -1
        last_curr_sec = 0
        need_reset = True
        last_fetch_err_mono = 0.0
        last_empty_poll_mono = 0.0

        def _mark_emitted(cid):
            emitted_ids.add(cid)
            emitted_order.append(cid)
            while len(emitted_order) > 1600:
                old = emitted_order.popleft()
                emitted_ids.discard(old)

        def _drain_queue():
            q = getattr(self, "chat_queue", None)
            if q is not None:
                try:
                    while not q.empty():
                        q.get_nowait()
                except Exception:
                    pass

        try:
            while getattr(self, "app_running", True) and getattr(self, "is_playing_vod", False):
                if getattr(self, "_vod_chat_session_id", 0) != session_id:
                    return
                try:
                    now_m = time.monotonic()
                    resume_tgt = int(getattr(self, "_vod_resume_target_sec", 0) or 0)
                    curr_sec = resume_tgt if resume_tgt >= 1 else int(max(0, _vod_norm_curr_ms(self) // 1000))
                    seek_seq = int(getattr(self, "_vod_chat_seek_seq", 0) or 0)
                    paused_now = bool(getattr(self, "is_paused", False))

                    # Rileva qualsiasi seek (slider, -10s/+30s, tastiera, resume) o salto indietro (>2s) / avanti (>15s)
                    jumped_back = curr_sec < (last_curr_sec - 2)
                    jumped_fwd = (not paused_now) and (curr_sec > (last_curr_sec + 15))
                    if seek_seq != last_seek_seq or jumped_back or jumped_fwd:
                        last_seek_seq = seek_seq
                        need_reset = True

                    if need_reset:
                        # Breve debounce per seek multipli ravvicinati e stabilizzazione del target
                        time.sleep(0.14)
                        if getattr(self, "_vod_chat_session_id", 0) != session_id:
                            return
                        seek_seq = int(getattr(self, "_vod_chat_seek_seq", 0) or 0)
                        last_seek_seq = seek_seq
                        resume_tgt = int(getattr(self, "_vod_resume_target_sec", 0) or 0)
                        curr_sec = resume_tgt if resume_tgt >= 1 else int(max(0, _vod_norm_curr_ms(self) // 1000))

                        need_reset = False
                        emitted_ids.clear()
                        emitted_order.clear()
                        buffered_ids.clear()
                        buffer.clear()
                        _drain_queue()
                        try:
                            if hasattr(self, "_safe_ui"):
                                self._safe_ui(self.clear_chat)
                            else:
                                self.after(0, self.clear_chat)
                        except Exception:
                            pass

                        start_off = max(0, curr_sec)
                        ok, fetched, f_has_next, raw_max = _fetch_by_offset(start_off)
                        if getattr(self, "_vod_chat_session_id", 0) != session_id:
                            return
                        if int(getattr(self, "_vod_chat_seek_seq", 0) or 0) != seek_seq:
                            need_reset = True
                            continue
                        if not ok:
                            need_reset = True
                            time.sleep(1.2)
                            continue

                        buffer = [item for item in fetched if item[1] >= max(0, start_off - 2)]
                        buffer.sort(key=lambda it: it[1])
                        buffered_ids = {item[0] for item in buffer}
                        has_next = bool(f_has_next or len(fetched) >= 20)
                        max_raw_seen = max(raw_max, buffer[-1][1] if buffer else start_off)
                        next_fetch_off = max(start_off + 1, max_raw_seen + 1)
                        last_curr_sec = curr_sec
                        last_empty_poll_mono = time.monotonic()
                        time.sleep(0.15)
                        continue

                    # In pausa sul VOD: ferma completamente lo scorrimento della chat fino al Play
                    if paused_now:
                        time.sleep(0.25)
                        continue

                    last_curr_sec = curr_sec
                    for cid, off, usr, txt, col, em_tag, bd_tag in buffer:
                        if off <= curr_sec and cid not in emitted_ids:
                            _mark_emitted(cid)
                            self.chat_queue.put((usr, txt, col, em_tag, bd_tag))

                    # Rimuovi dal buffer i messaggi molto vecchi gia' emessi
                    if len(buffer) > 400:
                        buffer = [it for it in buffer if (it[0] not in emitted_ids) or it[1] >= (curr_sec - 15)]
                        if len(buffer) > 500:
                            buffer = buffer[-350:]
                        buffered_ids = {it[0] for it in buffer}

                    max_buf_off = max(max_raw_seen, buffer[-1][1] if buffer else -1)

                    # Se il buffer e' rimasto indietro (>15s dietro curr_sec), ri-ancora direttamente a curr_sec!
                    if max_buf_off >= 0 and curr_sec > max_buf_off + 15:
                        next_fetch_off = max(next_fetch_off, curr_sec)
                        has_next = True

                    # Pre-carica tramite contentOffsetSeconds (fino a 3 pagine/tick sui canali super attivi!)
                    need_more = (max_buf_off < 0) or (curr_sec >= max_buf_off - 22)
                    can_poll_empty = (not has_next) and ((now_m - last_empty_poll_mono) >= 3.5)
                    if (need_more and has_next and (now_m - last_fetch_err_mono) >= 1.2) or (need_more and can_poll_empty):
                        req_target = max(curr_sec, next_fetch_off) if has_next else max(curr_sec, max_buf_off + 1)
                        for _page_i in range(3):
                            if getattr(self, "_vod_chat_session_id", 0) != session_id:
                                return
                            if int(getattr(self, "_vod_chat_seek_seq", 0) or 0) != seek_seq:
                                need_reset = True
                                break
                            ok, more, n_has_next, raw_max = _fetch_by_offset(req_target)
                            if not ok:
                                last_fetch_err_mono = time.monotonic()
                                break
                            added = 0
                            for item in more:
                                if item[0] not in buffered_ids and item[0] not in emitted_ids:
                                    if item[1] >= max(0, curr_sec - 4):
                                        buffered_ids.add(item[0])
                                        buffer.append(item)
                                        added += 1
                            if added:
                                buffer.sort(key=lambda it: it[1])
                            if raw_max > max_raw_seen:
                                max_raw_seen = raw_max
                            if more or n_has_next:
                                has_next = bool(n_has_next or len(more) >= 20)
                                req_target = max(req_target + 1, raw_max + 1)
                                next_fetch_off = req_target
                            else:
                                # Fine temporanea (es. VOD di live in corso): riprova tra 3.5s man mano che arrivano nuovi messaggi
                                has_next = False
                                next_fetch_off = max(curr_sec, max_raw_seen + 1)
                                last_empty_poll_mono = time.monotonic()
                                break
                            cur_max = max(max_raw_seen, buffer[-1][1] if buffer else -1)
                            if cur_max >= curr_sec + 18:
                                break
                except Exception:
                    pass
                time.sleep(0.30)
        finally:
            try:
                chat_sess.close()
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()

def _resolve_channel_started_at(app, channel_name, stream_info=None):
    """Estrae il timestamp UTC `started_at` da stream_info o dai pool locali se già noto."""
    sa_raw = ""
    if isinstance(stream_info, dict):
        sa_raw = str(stream_info.get("started_at") or stream_info.get("created_at") or "").strip()
    if not sa_raw:
        ch_low = str(channel_name or "").strip().lower()
        for pool in (
            getattr(app, "fav_data", None) or [],
            getattr(app, "followed_data", None) or [],
            getattr(app, "search_data", None) or [],
            getattr(app, "category_streams_data", None) or [],
        ):
            for it in pool:
                if isinstance(it, dict) and str(it.get("login") or "").strip().lower() == ch_low:
                    sa_raw = str(it.get("started_at") or it.get("created_at") or "").strip()
                    if sa_raw:
                        break
            if sa_raw:
                break
    if not sa_raw:
        return 0.0
    try:
        ts = _state.core.AdStripperHLSServer._parse_iso_utc_ts(sa_raw)
        if ts and float(ts) > 1000000000.0:
            return float(ts)
    except Exception:
        pass
    try:
        import datetime as _dt
        ts = _dt.datetime.fromisoformat(sa_raw.replace("Z", "+00:00")).timestamp()
        return float(ts) if ts > 1000000000.0 else 0.0
    except Exception:
        return 0.0


def _redesigned_start_live_stream(self, channel_name, *args, **kwargs):
    try:
        from .watch_party import wp_check_can_change_media
        if not wp_check_can_change_media(self):
            return None
    except Exception:
        pass
    # Chiudi subito eventuali overlay/popover così il cambio live è immediato al primo click
    try:
        from .saved_vods import hide_saved_vods_overlay
        hide_saved_vods_overlay(self)
    except Exception:
        pass
    for _close_fn in ("_close_sidebar_popover", "_close_account_bubble"):
        try:
            fn = getattr(self, _close_fn, None)
            if callable(fn):
                fn()
        except Exception:
            pass
    self._vod_chat_session_id = int(getattr(self, "_vod_chat_session_id", 0) or 0) + 1
    self._diag_switching_to_vod = False
    _stop_live_irc_and_drain_queue(self)
    from .saved_vods import save_current_media_progress, sync_live_saved_vod_recognition, sync_save_vod_button
    save_current_media_progress(self, force=True)
    # Silenzia subito l'audio del canale precedente (non bloccante sul thread UI) per feedback istantaneo al 1° click
    try:
        import time as _t_sw
        self._turbo_switch_guard_until = max(
            float(getattr(self, "_turbo_switch_guard_until", 0.0) or 0.0),
            _t_sw.monotonic() + 3.5,
        )
        vp = getattr(self, "vlc_player", None)
        if vp is not None:
            vp.audio_set_mute(True)
            vp.audio_set_volume(0)
        mpv_p = getattr(self, "mpv_proc", None)
        if mpv_p is not None:
            from .player_dvr import _kill_proc_hard
            _kill_proc_hard(mpv_p)
            self.mpv_proc = None
    except Exception:
        pass
    self._saved_live_vod_id = ""
    self._saved_live_vod_channel = ""
    self._mpv_preroll_wait_mono = 0.0
    self._vod_resume_target_sec = 0
    self._redesign_vod_duration_sec = 0
    self._live_dvr_reset_state()
    self._live_archive_unavailable = False
    s_info_arg = args[0] if args else kwargs.get("stream_info")
    if isinstance(s_info_arg, dict) and not s_info_arg.get("login"):
        s_info_arg = dict(s_info_arg)
        s_info_arg["login"] = str(channel_name or "").strip().lower()
        if args:
            args = (s_info_arg,) + args[1:]
        else:
            kwargs["stream_info"] = s_info_arg
    # Assicurati che `video_stage` e `video_canvas` siano già mappati e con dimensioni reali PRIMA di avviare MPV/VLC
    # (evita schermo nero quando un ospite Watch-Party o un click dalla Home avvia la live con video_stage nascosto!)
    try:
        if getattr(self, "_center_scene", "") != "video":
            self.current_channel = str(channel_name or "").strip()
            self._set_center_stage_scene("video")
            self.update_idletasks()
            self._last_video_canvas_sig = None
            self._layout_video_canvas(force=True)
    except Exception:
        pass
    res = _state.orig._orig_start_live_stream(self, channel_name, *args, **kwargs)
    try:
        if getattr(self, "_center_scene", "") != "video":
            self._set_center_stage_scene("video")
            self.update_idletasks()
            self._last_video_canvas_sig = None
            self._layout_video_canvas(force=True)
        if hasattr(self, "_sync_header_active_stream_pill"):
            self._sync_header_active_stream_pill()
    except Exception:
        pass
    req_id = int(getattr(self, "_stream_request_id", 0) or 0)
    # Ripristina subito il badge LIVE (evita che resti BUFFERING o altro durante il cambio canale)
    try:
        self._update_live_badge_state()
    except Exception:
        pass
    # Scollega eventuale vecchio media VLC in background senza bloccare il thread Tk (mai interrompere un _play_url già partito)
    try:
        vp_bg = getattr(self, "vlc_player", None)
        if vp_bg is not None:
            import threading as _th_stop
            pseq0 = int(getattr(self, "_play_url_seq", 0) or 0)
            def _bg_stop_old(vp=vp_bg, rid=req_id, ps0=pseq0):
                lk = getattr(self, "_playback_lock", None)
                try:
                    if lk is not None:
                        with lk:
                            if int(getattr(self, "_stream_request_id", 0) or 0) == rid and int(getattr(self, "_play_url_seq", 0) or 0) == ps0:
                                vp.audio_set_mute(True)
                                vp.stop()
                                vp.set_media(None)
                    else:
                        if int(getattr(self, "_stream_request_id", 0) or 0) == rid and int(getattr(self, "_play_url_seq", 0) or 0) == ps0:
                            vp.audio_set_mute(True)
                            vp.stop()
                            vp.set_media(None)
                except Exception:
                    pass
            _th_stop.Thread(target=_bg_stop_old, daemon=True).start()
    except Exception:
        pass
    try:
        self._cached_quality_str = str(self.quality_var.get() or "") if getattr(self, "quality_var", None) else ""
    except Exception:
        self._cached_quality_str = ""
    # Se _orig_start_live_stream ha lasciato _live_started_at vuoto, recuperalo subito dai pool locali
    sa_cur = float(getattr(self, "_live_started_at", 0.0) or 0.0)
    if sa_cur <= 0.0:
        sa_pool = _resolve_channel_started_at(self, channel_name, s_info_arg)
        if sa_pool > 0.0:
            self._live_started_at = sa_pool
            self._live_started_at_known = True
        else:
            self._live_started_at_known = False
    else:
        self._live_started_at_known = True
    try:
        self._sync_info_bar_from_state()
        self._sync_live_time_widgets()
        if hasattr(self, "_sync_chat_vod_lock_state"):
            self._sync_chat_vod_lock_state()
        sync_live_saved_vod_recognition(self, channel_name, req_id=req_id)
    except Exception:
        pass
    self.after(60, lambda rid=req_id: self._sync_info_bar_from_state() if int(getattr(self, "_stream_request_id", 0) or 0) == rid else None)
    self.after(120, lambda: self._set_vod_seek_controls_visible(True))
    reset_channel_poll_pred_state(self)
    start_hype_train_watcher(self, channel_name)
    try:
        from .live_diagnostics import live_diag_on_session_start
        live_diag_on_session_start(self, channel_name, getattr(self, "current_stream_info", None) or s_info_arg)
    except Exception:
        pass
    try:
        from .watch_party import wp_notify_local_live_start
        wp_notify_local_live_start(self, channel_name, getattr(self, "current_stream_info", None) or s_info_arg)
    except Exception:
        pass

    if not getattr(self, "_live_started_at_known", False):
        ch_low = str(channel_name or "").strip().lower()
        def _fast_fetch_started_at(ch=ch_low, rid=req_id):
            try:
                eng = getattr(self, "engine", None)
                if not eng or not ch:
                    return
                res_q = eng.gql_post(
                    {"query": f'query {{ user(login: "{ch}") {{ stream {{ createdAt }} }} }}'},
                    use_auth=False,
                )
                ca = ((((res_q or {}).get("data") or {}).get("user") or {}).get("stream") or {}).get("createdAt") or ""
                if not ca:
                    return
                if int(getattr(self, "_stream_request_id", 0) or 0) != rid or getattr(self, "is_playing_vod", False):
                    return
                ts = None
                try:
                    ts = _state.core.AdStripperHLSServer._parse_iso_utc_ts(ca)
                except Exception:
                    pass
                if not ts:
                    import datetime as _dt
                    ts = _dt.datetime.fromisoformat(str(ca).replace("Z", "+00:00")).timestamp()
                if ts and float(ts) > 1000000000.0:
                    def _apply_ts(val=float(ts), r=rid):
                        if int(getattr(self, "_stream_request_id", 0) or 0) != r or getattr(self, "is_playing_vod", False):
                            return
                        if not getattr(self, "_live_started_at_known", False) or float(getattr(self, "_live_started_at", 0.0) or 0.0) <= 0.0:
                            self._live_started_at = val
                            self._live_started_at_known = True
                            self._sync_live_time_widgets()
                            try:
                                sync_live_saved_vod_recognition(self, ch, req_id=r)
                            except Exception:
                                pass
                    self._safe_ui(_apply_ts)
            except Exception:
                pass
        import threading
        threading.Thread(target=_fast_fetch_started_at, daemon=True).start()

    arch_sid = int(getattr(self, "_live_archive_session_id", 0) or 0)
    def _prefetch_archive():
        import time, threading
        time.sleep(0.8)
        if getattr(self, "_live_archive_session_id", 0) != arch_sid or getattr(self, "is_playing_vod", False):
            return
        self._fetch_live_archive_sync(channel_name, arch_sid)
    import threading
    threading.Thread(target=_prefetch_archive, daemon=True).start()
    return res

def _fetch_live_archive_sync(self, channel_name, arch_sid=None):
    import time
    if arch_sid is None:
        arch_sid = int(getattr(self, "_live_archive_session_id", 0) or 0)
    if getattr(self, "_live_archive_fetching", False):
        started = float(getattr(self, "_live_archive_fetch_started", 0.0) or 0.0)
        if (time.monotonic() - started) < 25.0:
            return getattr(self, "_live_archive_url", None)
    self._live_archive_fetching = True
    self._live_archive_fetch_started = time.monotonic()
    arch_url = None
    created_iso = None
    hard_fail = False
    try:
        eng = getattr(self, "engine", None)
        if eng is None or not hasattr(eng, "get_live_archive_vod_playlist"):
            hard_fail = True
        else:
            cur_q = str(getattr(self, "_cached_quality_str", "") or "")
            if not cur_q and getattr(self, "quality_var", None) is not None:
                import threading as _th_q
                if _th_q.current_thread() is _th_q.main_thread():
                    try:
                        cur_q = str(self.quality_var.get() or "")
                    except Exception:
                        cur_q = ""
            arch_url, created_iso = eng.get_live_archive_vod_playlist(channel_name, preferred_quality=cur_q)
    except Exception:
        hard_fail = True
    finally:
        self._live_archive_fetching = False
    if getattr(self, "_live_archive_session_id", 0) != arch_sid or getattr(self, "is_playing_vod", False):
        return None
    if arch_url:
        self._live_archive_url = arch_url
        self._live_archive_unavailable = False
        if created_iso:
            try:
                ts = _state.core.AdStripperHLSServer._parse_iso_utc_ts(created_iso)
                if ts:
                    self._live_archive_created_ts = float(ts)
                    if not getattr(self, "_live_started_at_known", False) and float(ts) > 1000000000.0:
                        def _apply_arch_ts(val=float(ts), sid=arch_sid):
                            if getattr(self, "_live_archive_session_id", 0) != sid or getattr(self, "is_playing_vod", False):
                                return
                            if not getattr(self, "_live_started_at_known", False):
                                self._live_started_at = val
                                self._live_started_at_known = True
                                self._sync_live_time_widgets()
                        self._safe_ui(_apply_arch_ts)
            except Exception:
                pass
        if getattr(self, "_live_archive_pending_ms", None) is not None:
            def _go_archive(sid=arch_sid):
                # Rilegge l'attesa nel thread UI: se nel frattempo l'utente ha cambiato idea non forzare l'archivio
                pend = getattr(self, "_live_archive_pending_ms", None)
                if pend is None or getattr(self, "_live_archive_session_id", 0) != sid:
                    return
                self._enter_live_archive_at(int(pend))
            self._safe_ui(_go_archive)
        return arch_url
    # Nessun archivio (o errore di rete): una richiesta in attesa non deve restare appesa, ripiega sul DVR locale
    if not hard_fail:
        self._live_archive_unavailable = True
    if getattr(self, "_live_archive_pending_ms", None) is not None:
        def _fallback_dvr(sid=arch_sid):
            if getattr(self, "_live_archive_pending_ms", None) is None or getattr(self, "_live_archive_session_id", 0) != sid:
                return
            self._fallback_seek_earliest_local_dvr()
        self._safe_ui(_fallback_dvr)
    return None

def _redesigned_start_vod_stream(self, vod_info, *args, **kwargs):
    import time
    try:
        from .watch_party import wp_check_can_change_media
        if not wp_check_can_change_media(self):
            return None
    except Exception:
        pass
    from .saved_vods import find_saved_vod_for_entry, save_current_media_progress, sync_save_vod_button
    save_current_media_progress(self, force=True)
    reset_channel_poll_pred_state(self)
    stop_hype_train_watcher(self)
    # Prima di chiudere la sessione: il tick diagnostico (thread telemetria) non deve riaprirne una sul vecchio canale
    # nei pochi ms in cui `is_playing_vod` non e' ancora True (causa del riepilogo fantasma da 0.55s).
    self._diag_switching_to_vod = True
    try:
        from .live_diagnostics import live_diag_on_session_end
        live_diag_on_session_end(reason="switched_to_vod")
    except Exception:
        pass
    # Silenzia e ferma subito il vecchio motore cosi' il suo time-pos precedente non inquina mai la ripresa del nuovo VOD!
    try:
        vp = getattr(self, "vlc_player", None)
        if vp is not None:
            vp.audio_set_mute(True)
            vp.audio_set_volume(0)
            vp.stop()
        mpv_p = getattr(self, "mpv_proc", None)
        if mpv_p is not None:
            from .player_dvr import _kill_proc_hard
            _kill_proc_hard(mpv_p)
            self.mpv_proc = None
    except Exception:
        pass
    self._live_archive_active = False
    self._live_archive_pending_ms = None
    self._live_archive_url = None
    self._live_started_at_known = False
    self._vod_user_seeked = False
    self._current_vod_info = dict(vod_info) if isinstance(vod_info, dict) else {}
    # Azzera sempre la durata del vecchio VOD prima di aprire il nuovo (evita di ereditare 10h da un VOD precedente!)
    self.current_vod_duration_sec = 0
    self._redesign_vod_duration_sec = 0
    self._bg_total_ms = 0
    total_sec = int(max(0, (vod_info.get("duration") if isinstance(vod_info, dict) else 0) or 0))
    saved_entry = find_saved_vod_for_entry(self, vod_info) if isinstance(vod_info, dict) else None
    explicit_res = int(vod_info.get("_resume_sec") or 0) if isinstance(vod_info, dict) else 0
    saved_res = int(saved_entry.get("position_sec") or 0) if isinstance(saved_entry, dict) else 0
    wp_force = bool(getattr(self, "_wp_applying_remote", False) or (isinstance(vod_info, dict) and vod_info.get("_wp_force_resume")))
    if wp_force:
        # In Watch-Party l'ospite deve SEMPRE partire esattamente dal minutaggio del Leader (mai da un vecchio bookmark locale!)
        resume_sec = int(max(0, explicit_res))
        is_saved_bookmarked = False
        is_live_saved = False
    else:
        resume_sec = int(max(explicit_res, saved_res))
        is_saved_bookmarked = bool(saved_entry and saved_entry.get("bookmarked"))
        is_live_saved = bool(saved_entry and saved_entry.get("is_live_saved"))
    # Non azzerare MAI il minutaggio salvato se il VOD e' salvato col bookmark o era una live in corso
    # (su una live salvata position_sec == duration_sec; azzera solo su cronologia automatica finita!)
    if (not wp_force) and (not is_saved_bookmarked) and (not is_live_saved) and explicit_res <= 0 and total_sec > 90 and resume_sec >= (total_sec - 15):
        resume_sec = 0
    min_resume_thr = 1 if (wp_force or is_saved_bookmarked or explicit_res > 0) else 5
    self._vod_resume_target_sec = resume_sec if resume_sec >= min_resume_thr else 0
    self._vod_force_zero_pending = (self._vod_resume_target_sec <= 0)
    self._vod_started_at = time.monotonic()
    self._vod_play_started_mono = 0.0
    self._vod_last_real_player_ms = -1
    self._vod_last_real_player_mono = 0.0
    self._vod_resume_attempts = 0
    self._vod_resume_last_try_mono = 0.0
    self._redesign_vod_duration_sec = total_sec
    # Mappa `video_stage` prima di avviare il player VOD così MPV/VLC hanno sempre un HWND visibile (niente schermo nero!)
    try:
        if getattr(self, "_center_scene", "") != "video":
            self.is_playing_vod = True
            self._set_center_stage_scene("video")
            self.update_idletasks()
            self._last_video_canvas_sig = None
            self._layout_video_canvas(force=True)
    except Exception:
        pass
    res = _state.orig._orig_start_vod_stream(self, vod_info, *args, **kwargs)
    try:
        if getattr(self, "_center_scene", "") != "video":
            self._set_center_stage_scene("video")
            self.update_idletasks()
            self._last_video_canvas_sig = None
            self._layout_video_canvas(force=True)
        if hasattr(self, "_sync_header_active_stream_pill"):
            self._sync_header_active_stream_pill()
    except Exception:
        pass
    req_id = int(getattr(self, "_stream_request_id", 0) or 0)
    try:
        from .player_dvr import _vod_set_anchor
        init_pos_ms = int(getattr(self, "_vod_resume_target_sec", 0) or 0) * 1000
        if init_pos_ms >= 1000:
            self._bg_curr_ms = init_pos_ms
            self._vod_pos_offset_ms = 0
            _vod_set_anchor(self, init_pos_ms)
            self._vod_seek_lock_until = time.monotonic() + 6.0
        elif wp_force:
            self._vod_seek_lock_until = time.monotonic() + 5.0
    except Exception:
        pass
    try:
        ch = ""
        vod_id = ""
        if isinstance(vod_info, dict):
            ch = str(vod_info.get("channel") or getattr(self, "vods_channel_name", "") or "").strip()
            vod_id = str(vod_info.get("id") or "").strip()
            if ch:
                self.current_channel = ch
            self.current_vod_id = vod_id
            self.current_stream_info = {
                "login": ch.lower() if ch else "",
                "channel": ch,
                "display_name": vod_info.get("display_name") or ch,
                "title": vod_info.get("title") or "VOD",
                "game": vod_info.get("game") or "Archivio VOD",
                "avatar_url": vod_info.get("avatar_url") or "",
                "thumbnail_url": vod_info.get("thumbnail_url") or vod_info.get("thumbnail") or "",
            }
        total_sec = int(max(0, total_sec, getattr(self, "current_vod_duration_sec", 0) or 0))
        self._redesign_vod_duration_sec = total_sec
        init_pos = int(getattr(self, "_vod_resume_target_sec", 0) or 0)
        if getattr(self, "seek_slider", None) and self.seek_slider.winfo_exists():
            self.seek_slider.configure(state="normal")
            self.seek_slider.set(int(round(init_pos * 1000.0 / float(total_sec))) if (total_sec > 0 and init_pos > 0) else 0)
        tot_lbl = _state.core.format_seconds_hms(total_sec) if total_sec > 0 else "--:--:--"
        cur_lbl = _state.core.format_seconds_hms(init_pos) if init_pos > 0 else "00:00:00"
        if getattr(self, "time_lbl", None) and self.time_lbl.winfo_exists():
            self.time_lbl.configure(text=f"{cur_lbl} / {tot_lbl}")
        if vod_id:
            self.after(150, lambda vid=vod_id, cname=ch: self._start_vod_chat_replay(vid, cname))
    except Exception:
        pass
    try:
        self._sync_info_bar_from_state()
        if hasattr(self, "_sync_chat_vod_lock_state"):
            self._sync_chat_vod_lock_state()
        sync_save_vod_button(self)
    except Exception:
        pass
    try:
        from .watch_party import wp_notify_local_vod_start
        wp_notify_local_vod_start(self, vod_info)
    except Exception:
        pass
    self.after(60, lambda rid=req_id: (self._sync_info_bar_from_state(), sync_save_vod_button(self)) if int(getattr(self, "_stream_request_id", 0) or 0) == rid else None)
    return res
