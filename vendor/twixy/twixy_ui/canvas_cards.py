"""
Single-tk.Canvas card & grid renderers (1 HWND per card/grid instead of nested CTk widgets).

Eliminates Win32 child-HWND ghosting/tearing and synchronous ALLCHILDREN redraw spikes
across Categories grid, Search results (channels / videos / clips), VOD explorer grid,
Emote Picker grid, and attaches clean throttled scrolling to in-app / dialog lists.
"""

import threading
import time
import tkinter as tk
import webbrowser

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

from . import _state
from . import anim as _anim
from .cards_follow import (
    USE_CANVAS_CARDS,
    _ctk_to_tk_photo,
    _get_canvas_tkfont,
    _get_card_bg_photo,
    _rounded_rect_poly,
    _truncate_text_tk,
)
from .theme import THEME, _apply_theme_constants


_PIL_CORNER_CACHE = {}


def _round_pil_corners(pil_img, radius):
    """Applies antialiased rounded corners to an RGBA PIL image."""
    if pil_img is None or radius <= 0:
        return pil_img
    w, h = pil_img.size
    if w <= 2 or h <= 2:
        return pil_img
    r = max(1, min(int(radius), w // 2, h // 2))
    key = (w, h, r)
    mask = _PIL_CORNER_CACHE.get(key)
    if mask is None:
        if len(_PIL_CORNER_CACHE) >= 128:
            _PIL_CORNER_CACHE.clear()
        s = 2
        m = Image.new("L", (w * s, h * s), 0)
        d = ImageDraw.Draw(m)
        d.rounded_rectangle([0, 0, w * s - 1, h * s - 1], radius=r * s, fill=255)
        mask = m.resize((w, h), Image.LANCZOS)
        _PIL_CORNER_CACHE[key] = mask
    out = pil_img.convert("RGBA")
    out.putalpha(mask)
    return out


def _cover_pil_to_photo(pil_img, target_w, target_h, corner_radius=10):
    """Crops/resizes a PIL image to exact (target_w, target_h) with optional rounded corners."""
    if pil_img is None or target_w <= 2 or target_h <= 2:
        return None
    tw = max(4, int(target_w))
    th = max(4, int(target_h))
    sw, sh = pil_img.size
    if sw <= 0 or sh <= 0:
        return None
    if (sw, sh) != (tw, th):
        scale = max(tw / float(sw), th / float(sh))
        nw = max(tw, int(round(sw * scale)))
        nh = max(th, int(round(sh * scale)))
        resized = pil_img.resize((nw, nh), Image.LANCZOS) if (nw, nh) != (sw, sh) else pil_img
        left = max(0, (nw - tw) // 2)
        top = max(0, (nh - th) // 2)
        cropped = resized.crop((left, top, left + tw, top + th))
    else:
        cropped = pil_img
    if corner_radius > 0:
        cropped = _round_pil_corners(cropped, corner_radius)
    return ImageTk.PhotoImage(cropped)


def _draw_rounded_pill(cnv, x0, y0, x1, y1, radius, fill_hex, outline_hex="", width=0, tags=()):
    """Draws a smooth vector rounded rectangle polygon on `cnv`."""
    pts = _rounded_rect_poly(float(x0), float(y0), float(x1), float(y1), float(radius))
    return cnv.create_polygon(
        pts,
        smooth=True,
        splinesteps=12,
        fill=fill_hex,
        outline=outline_hex if (outline_hex and width > 0) else fill_hex,
        width=width,
        tags=tags,
    )


def _attach_canvas_region_tooltip(cnv, region_fn, text, parent_win=None):
    """Shows a lightweight animated tooltip when hovering inside `region_fn()` on `cnv`."""
    clean = str(text or "").strip()
    if not clean:
        return
    state = {"after_id": None, "tip": None, "inside": False}

    def _cancel_timer():
        aid = state.get("after_id")
        state["after_id"] = None
        if aid:
            try:
                cnv.after_cancel(aid)
            except Exception:
                pass

    def _hide(_e=None):
        _cancel_timer()
        state["inside"] = False
        tip = state.get("tip")
        state["tip"] = None
        if tip is not None:
            if parent_win is not None:
                from .layout import _destroy_tooltip_now
                _destroy_tooltip_now(parent_win, tip)
            else:
                try:
                    if tip.winfo_exists():
                        tip.destroy()
                except Exception:
                    pass

    def _show():
        state["after_id"] = None
        try:
            if not cnv.winfo_exists() or not cnv.winfo_viewable() or not state["inside"]:
                return
            if parent_win is not None:
                from .player_hud import _is_app_or_hud_foreground
                from .layout import _dismiss_all_tooltips, _is_pointer_inside_widget, _register_tooltip_win
                if not _is_app_or_hud_foreground(parent_win):
                    state["inside"] = False
                    return
                if not _is_pointer_inside_widget(cnv, margin=6, region_fn=region_fn):
                    state["inside"] = False
                    return
                _dismiss_all_tooltips(parent_win)
            bbox = region_fn()
            if not bbox:
                return
            x0, y0, x1, y1 = bbox
            tw = tk.Toplevel(parent_win or cnv)
            tw.overrideredirect(True)
            tw.attributes("-topmost", True)
            bg_c = _state.tk_color(THEME["bg_card_hover"])
            bd_c = _state.tk_color(THEME["border_glow"])
            fg_c = _state.tk_color(THEME["text_main"])
            tw.configure(bg=bd_c)
            inn = tk.Frame(tw, bg=bg_c, padx=10, pady=6)
            inn.pack(fill="both", expand=True, padx=1, pady=1)
            tk.Label(
                inn,
                text=clean,
                bg=bg_c,
                fg=fg_c,
                font=("Segoe UI", 10),
                wraplength=340,
                justify="left",
            ).pack()
            tw.update_idletasks()
            tw_w = tw.winfo_reqwidth()
            tw_h = tw.winfo_reqheight()
            scr_w = tw.winfo_screenwidth()
            rx = cnv.winfo_rootx() + int((x0 + x1) // 2) - tw_w // 2
            rx = max(8, min(rx, scr_w - tw_w - 8))
            ry = cnv.winfo_rooty() + int(y0) - tw_h - 6
            if ry < 8:
                ry = cnv.winfo_rooty() + int(y1) + 6
            tw.geometry(f"+{rx}+{ry}")
            try:
                import sys as _sys
                if _sys.platform.startswith("win"):
                    import ctypes
                    u32 = ctypes.windll.user32
                    hwnd = int(u32.GetParent(int(tw.winfo_id())) or tw.winfo_id())
                    st = u32.GetWindowLongW(hwnd, -20)
                    u32.SetWindowLongW(hwnd, -20, st | 0x00000020 | 0x08000000)
            except Exception:
                pass
            state["tip"] = tw
            if parent_win is not None:
                from .layout import _register_tooltip_win
                _register_tooltip_win(parent_win, tw, cnv, region_fn)
            _anim.animate_toplevel_pop_in(tw, start_dy=-14, duration_ms=155)
        except Exception:
            pass

    def _on_motion(e):
        bbox = region_fn()
        hit = bool(bbox and bbox[0] <= e.x <= bbox[2] and bbox[1] <= e.y <= bbox[3])
        if hit and not state["inside"]:
            state["inside"] = True
            _cancel_timer()
            state["after_id"] = cnv.after(420, _show)
        elif not hit and state["inside"]:
            _hide()

    cnv.bind("<Motion>", _on_motion, add="+")
    cnv.bind("<Leave>", _hide, add="+")
    cnv.bind("<Button-1>", _hide, add="+")
    cnv.bind("<Destroy>", _hide, add="+")


class _CanvasCoverProxy:
    """Adapter exposing CTkLabel interface (`winfo_exists`, `configure`) to `_load_cached_thumb_async`."""

    def __init__(self, cnv, on_image):
        self._cnv = cnv
        self._on_image = on_image
        self._twixy_img = None

    def winfo_exists(self):
        try:
            return bool(self._cnv.winfo_exists())
        except Exception:
            return False

    def configure(self, **kw):
        img = kw.get("image")
        if img is not None:
            self._twixy_img = img
            try:
                self._on_image(img)
            except Exception:
                pass


class _FollowBtnProxy:
    """Adapter for `_handle_follow_click` and `_update_follow_btn_visual` on a canvas pill."""

    def __init__(self, cnv, state_dict, on_update):
        self._cnv = cnv
        self._state = state_dict
        self._on_update = on_update

    def winfo_exists(self):
        try:
            return bool(self._cnv.winfo_exists())
        except Exception:
            return False

    def configure(self, **kw):
        changed = False
        for k in ("text", "fg_color", "hover_color", "text_color", "border_color"):
            if k in kw and self._state.get(k) != kw[k]:
                self._state[k] = kw[k]
                changed = True
        if changed:
            try:
                self._on_update()
            except Exception:
                pass


class _DotsProxy:
    """Anchor proxy matching winfo_rootx/rooty/width/height for `_open_card_context_menu`."""

    def __init__(self, cnv, get_rect_fn):
        self._cnv = cnv
        self._get_rect = get_rect_fn

    def winfo_exists(self):
        try:
            return bool(self._cnv.winfo_exists())
        except Exception:
            return False

    def winfo_rootx(self):
        x0, _y0, _x1, _y1 = self._get_rect()
        return int(self._cnv.winfo_rootx() + x0)

    def winfo_rooty(self):
        _x0, y0, _x1, _y1 = self._get_rect()
        return int(self._cnv.winfo_rooty() + y0)

    def winfo_width(self):
        x0, _y0, x1, _y1 = self._get_rect()
        return max(20, int(x1 - x0))

    def winfo_height(self):
        _x0, y0, _x1, y1 = self._get_rect()
        return max(20, int(y1 - y0))


def _card_palette():
    """Returns resolved hex palette dict and core pairs safely using THEME and xtra_gui_core."""
    tk_c = _state.tk_color
    core = _state.core
    c_input = getattr(core, "C_BG_INPUT", THEME["bg_btn_sec"])
    c_sidebar = getattr(core, "C_BG_SIDEBAR", THEME["bg_shell"])
    c_gold = getattr(core, "C_GOLD", "#FBBF24")
    c_text_main = getattr(core, "C_TEXT_MAIN", THEME["text_main"])
    return {
        "bg_card": tk_c(THEME["bg_card"]),
        "bg_card_hover": tk_c(THEME["bg_card_hover"]),
        "bg_input": tk_c(c_input),
        "c_input": c_input,
        "c_sidebar": c_sidebar,
        "c_text_main": c_text_main,
        "c_gold": c_gold,
        "bd_idle": tk_c(THEME["border_glow"]),
        "bd_hover": tk_c(THEME["border_hover"]),
        "txt_main": tk_c(THEME["text_main"]),
        "txt_dim": tk_c(THEME["text_dim"]),
        "live": tk_c(THEME["live_red"]),
        "accent": tk_c(THEME["accent"]),
        "accent_hover": tk_c(THEME["accent_hover"]),
        "gold": tk_c(c_gold),
    }


def _to_hex_color(widget, color_val, fallback="#070C1B"):
    """Resolves any Tk/CTk color (tuple, named color like 'gray17', or hex) to '#RRGGBB'."""
    tk_c = _state.tk_color
    try:
        col = tk_c(color_val) if color_val is not None else ""
    except Exception:
        col = str(color_val or "")
    if isinstance(col, str) and col.startswith("#") and len(col) == 7:
        return col
    if widget is not None and col and col != "transparent":
        try:
            r, g, b = widget.winfo_rgb(col)
            return f"#{r >> 8:02x}{g >> 8:02x}{b >> 8:02x}"
        except Exception:
            pass
    fb = tk_c(fallback) if not (isinstance(fallback, str) and fallback.startswith("#") and len(fallback) == 7) else fallback
    return fb if (isinstance(fb, str) and fb.startswith("#") and len(fb) == 7) else "#070C1B"


def _scroll_parent_bg_hex(parent_widget):
    """Returns exact '#RRGGBB' background color of a CTkScrollableFrame or ancestor."""
    cur = parent_widget
    while cur is not None:
        try:
            if hasattr(cur, "cget"):
                try:
                    fg = cur.cget("fg_color")
                    if fg and fg != "transparent":
                        return _to_hex_color(parent_widget, fg, THEME["bg_shell"])
                except Exception:
                    pass
                try:
                    bg = cur.cget("bg")
                    if bg and bg != "transparent":
                        return _to_hex_color(parent_widget, bg, THEME["bg_shell"])
                except Exception:
                    pass
        except Exception:
            pass
        cur = getattr(cur, "master", None)
    return _to_hex_color(parent_widget, THEME["bg_shell"], "#0A1229")


def _safe_render_rich_photo(app, text, font_size, bold, color_pair, max_width):
    """Renderizza titoli con emoji/simboli Unicode a colori tramite `theme._render_unicode_rich_image`."""
    if not text:
        return None
    try:
        from .theme import _needs_rich_unicode_image, _render_unicode_rich_image
        if not _needs_rich_unicode_image(text):
            return None
        col_hex = _state.tk_color(color_pair) if isinstance(color_pair, (tuple, list)) else str(color_pair or "#E2E8F0")
        ctk_img = _render_unicode_rich_image(
            text, font_size=font_size, color=col_hex, max_width=max_width, wrap=False
        )
        if ctk_img is None:
            return None
        return _ctk_to_tk_photo(ctk_img)
    except Exception:
        return None


# =========================================================================
# 1) CATEGORIES GRID CARD (1 tk.Canvas = 1 Win32 HWND)
# =========================================================================

def _redesigned_create_single_cat_grid_card(self, cat, row_idx, col_idx):
    """Single-Canvas replacement for `_create_single_cat_grid_card` (1 HWND per category card)."""
    if not USE_CANVAS_CARDS:
        orig_fn = getattr(_state.orig, "_orig_create_single_cat_grid_card", None)
        if orig_fn is not None:
            return orig_fn(self, cat, row_idx, col_idx)

    pal = _card_palette()
    parent = self.cat_grid_scroll
    outer_hex = _scroll_parent_bg_hex(parent)
    bg_hex = pal["bg_card"]
    inp_hex = pal["bg_input"]
    bd_idle = pal["bd_idle"]
    bd_hover = pal["bd_hover"]
    txt_main = pal["txt_main"]
    txt_dim = pal["txt_dim"]
    live_hex = pal["live"]

    f_name = _get_canvas_tkfont("cat_name_13_b", "Segoe UI", 13, "bold")
    f_dot = _get_canvas_tkfont("cat_dot_10_b", "Segoe UI", 10, "bold")
    f_view = _get_canvas_tkfont("cat_view_11", "Segoe UI", 11, "normal")

    c_disp = str(cat.get("display_name") or cat.get("name") or "")
    name_txt = (c_disp[:20] + "…") if len(c_disp) > 21 else c_disp
    v_txt = f"{self._fmt_compact_viewers(cat.get('viewers'))} spettatori"
    cat_key = cat.get("name") or c_disp

    card_h = 258
    cnv = tk.Canvas(
        parent,
        width=172,
        height=card_h,
        bg=outer_hex,
        bd=0,
        highlightthickness=0,
        cursor="hand2",
    )
    cnv.grid(row=row_idx, column=col_idx, padx=6, pady=6, sticky="nsew")

    cnv._cover_pil = None
    cnv._img_refs = {}
    state = {"w": 172, "h": card_h, "hover": False}

    def _draw_all():
        try:
            if not cnv.winfo_exists():
                return
        except Exception:
            return
        w = max(140, int(state["w"]))
        h = max(230, int(state["h"]))
        cnv.delete("all")
        cnv._img_refs.clear()

        bd_now = bd_hover if state["hover"] else bd_idle
        bg_photo = _get_card_bg_photo(w, h, outer_hex, bg_hex, bd_now, radius=14)
        cnv._img_refs["bg"] = bg_photo
        cnv.create_image(0, 0, anchor="nw", image=bg_photo)

        box_w = max(80, w - 16)
        box_h = 192
        _draw_rounded_pill(cnv, 8, 8, 8 + box_w, 8 + box_h, 10, inp_hex)

        if cnv._cover_pil is not None:
            art_w = min(148, box_w)
            art_photo = _cover_pil_to_photo(cnv._cover_pil, art_w, box_h, corner_radius=10)
            if art_photo is not None:
                cnv._img_refs["art"] = art_photo
                cnv.create_image(w // 2, 8 + box_h // 2, anchor="center", image=art_photo)

        nm_fit = _truncate_text_tk(f_name, name_txt, max(40, w - 20))
        cnv.create_text(10, 208, anchor="nw", text=nm_fit, fill=txt_main, font=f_name)

        cnv.create_text(10, 234, anchor="nw", text="●", fill=live_hex, font=f_dot)
        vw_fit = _truncate_text_tk(f_view, v_txt, max(40, w - 34))
        cnv.create_text(24, 233, anchor="nw", text=vw_fit, fill=txt_dim, font=f_view)

    def _on_cfg(e):
        nw, nh = int(e.width), int(e.height)
        if nw > 20 and nh > 20 and (nw != state["w"] or nh != state["h"]):
            state["w"] = nw
            state["h"] = nh
            _draw_all()

    def _on_cover(c_img):
        try:
            pil = getattr(c_img, "_light_image", None)
            if pil is not None:
                cnv._cover_pil = pil
                _draw_all()
        except Exception:
            pass

    cnv.bind("<Configure>", _on_cfg, add="+")
    cnv.bind("<Enter>", lambda _e: (state.update(hover=True), _draw_all()), add="+")
    cnv.bind("<Leave>", lambda _e: (state.update(hover=False), _draw_all()), add="+")
    cnv.bind("<Button-1>", lambda _e, cn=cat_key: self._open_category_streams(cn), add="+")

    _draw_all()
    if cat.get("avatar_url"):
        proxy = _CanvasCoverProxy(cnv, _on_cover)
        self._load_cached_thumb_async(
            proxy,
            cat["avatar_url"],
            size=(148, 192),
            circle=False,
            cover=True,
            corner_radius=10,
            guard_win=self,
        )


# =========================================================================
# 2) CENTRAL MEDIA CARD — VOD EXPLORER & SEARCH VIDEOS/CLIPS (1 HWND)
# =========================================================================

def _redesigned_create_central_media_card(self, parent, row_idx, col_idx, entry, kind):
    """Single-Canvas replacement for `_create_central_media_card` (1 HWND per VOD/Clip card)."""
    if not USE_CANVAS_CARDS:
        orig_fn = getattr(_state.orig, "_orig_create_central_media_card", None)
        if orig_fn is not None:
            return orig_fn(self, parent, row_idx, col_idx, entry, kind)

    pal = _card_palette()
    outer_hex = _scroll_parent_bg_hex(parent)
    bg_hex = pal["bg_card"]
    inp_hex = pal["bg_input"]
    bd_idle = pal["bd_idle"]
    bd_hover = pal["bd_hover"]
    txt_main = pal["txt_main"]
    txt_dim = pal["txt_dim"]
    accent_hex = pal["accent"]
    accent_hover = pal["accent_hover"]
    gold_hex = pal["gold"]
    c_text_pair = pal["c_text_main"]

    f_ph = _get_canvas_tkfont("med_ph_14_b", "Segoe UI", 14, "bold")
    f_badge = _get_canvas_tkfont("med_bdg_10_b", "Segoe UI", 10, "bold")
    f_title = _get_canvas_tkfont("med_ttl_12_b", "Segoe UI", 12, "bold")
    f_meta = _get_canvas_tkfont("med_meta_11", "Segoe UI", 11, "normal")
    f_vw = _get_canvas_tkfont("med_vw_10_b", "Segoe UI", 10, "bold")
    f_btn = _get_canvas_tkfont("med_btn_11_b", "Segoe UI", 11, "bold")

    dur = int(entry.get("duration") or 0)
    if kind == "vod":
        hrs, rem = divmod(dur, 3600)
        mins, _ = divmod(rem, 60)
        dur_str = f" {hrs}h {mins:02d}m "
    else:
        dur_str = f" {dur}s "

    raw_title = str(entry.get("title") or "Senza titolo")
    title_clip = raw_title[:64]
    sub_txt = f"{entry.get('display_name') or entry.get('channel') or ''} • {entry.get('game') or 'Twitch'}"[:34]
    vw_txt = f"{self._fmt_compact_viewers(entry.get('views'))} visualizz."
    saved_ent = None
    saved_pos_s = 0
    if kind == "vod":
        try:
            from .saved_vods import find_saved_vod_for_entry, _fmt_hms
            saved_ent = find_saved_vod_for_entry(self, entry)
            if isinstance(saved_ent, dict):
                saved_pos_s = int(max(0, saved_ent.get("position_sec") or 0))
        except Exception:
            saved_ent = None
            saved_pos_s = 0
    if kind == "vod" and saved_ent is not None and saved_pos_s >= 5:
        from .saved_vods import _fmt_hms
        btn_txt = f"▶  Riprendi da {_fmt_hms(saved_pos_s)}"
    else:
        btn_txt = "▶  Riproduci VOD" if kind == "vod" else "▶  Apri Clip su Twitch"

    rich_photo = _safe_render_rich_photo(self, title_clip, font_size=12, bold=True, color_pair=c_text_pair, max_width=320)

    card_h = 258
    cnv = tk.Canvas(
        parent,
        width=356,
        height=card_h,
        bg=outer_hex,
        bd=0,
        highlightthickness=0,
        cursor="hand2",
    )
    cnv.grid(row=row_idx, column=col_idx, padx=8, pady=8, sticky="nsew")

    cnv._cover_pil = None
    cnv._img_refs = {}
    state = {
        "w": 356,
        "h": card_h,
        "hover": False,
        "hover_btn": False,
        "hover_share": False,
        "copied_until": 0.0,
        "btn_rect": (10, 218, 258, 248),
        "share_rect": (264, 218, 346, 248),
        "title_rect": (10, 150, 346, 186),
    }

    def _draw_all():
        try:
            if not cnv.winfo_exists():
                return
        except Exception:
            return
        w = max(220, int(state["w"]))
        h = max(240, int(state["h"]))
        cnv.delete("all")
        cnv._img_refs.clear()

        bd_now = bd_hover if state["hover"] else bd_idle
        bg_photo = _get_card_bg_photo(w, h, outer_hex, bg_hex, bd_now, radius=14)
        cnv._img_refs["bg"] = bg_photo
        cnv.create_image(0, 0, anchor="nw", image=bg_photo)

        box_w = max(120, w - 16)
        box_h = 136
        _draw_rounded_pill(cnv, 8, 8, 8 + box_w, 8 + box_h, 10, inp_hex)

        if cnv._cover_pil is not None:
            thumb_photo = _cover_pil_to_photo(cnv._cover_pil, box_w, box_h, corner_radius=10)
            if thumb_photo is not None:
                cnv._img_refs["thumb"] = thumb_photo
                cnv.create_image(8 + box_w // 2, 8 + box_h // 2, anchor="center", image=thumb_photo)
        else:
            ph = "🎬 VOD" if kind == "vod" else "✂ CLIP"
            cnv.create_text(8 + box_w // 2, 8 + box_h // 2, anchor="center", text=ph, fill=txt_dim, font=f_ph)

        # Badge durata in alto a sinistra
        dw = max(44, f_badge.measure(dur_str) + 12)
        _draw_rounded_pill(cnv, 16, 16, 16 + dw, 37, 6, "#140e24")
        cnv.create_text(16 + dw // 2, 26, anchor="center", text=dur_str, fill="#ffffff", font=f_badge)

        # Badge SUB-ONLY e/o Banner VOD Salvato in alto a destra
        right_edge = w - 16
        if entry.get("sub_only"):
            st = " SUB-ONLY "
            sw = max(62, f_badge.measure(st) + 10)
            sx1 = right_edge
            sx0 = sx1 - sw
            _draw_rounded_pill(cnv, sx0, 16, sx1, 37, 6, "#3b2706")
            cnv.create_text((sx0 + sx1) // 2, 26, anchor="center", text=st, fill=gold_hex, font=f_badge)
            right_edge = sx0 - 6

        if kind == "vod" and saved_ent is not None:
            # Simbolo banner/bookmark dorato identico al tasto Salva per riconoscere subito i VOD salvati
            if saved_pos_s >= 5:
                from .saved_vods import _fmt_hms
                bm_txt = _fmt_hms(saved_pos_s)
            else:
                bm_txt = "Salvato"
            bm_tw = f_badge.measure(bm_txt)
            pill_w = 24 + bm_tw + 10
            bx1_p = right_edge
            bx0_p = max(16 + dw + 6, bx1_p - pill_w)
            _draw_rounded_pill(cnv, bx0_p - 1, 15, bx1_p + 1, 38, 7, "#FACC15")
            _draw_rounded_pill(cnv, bx0_p, 16, bx1_p, 37, 6, "#181134")
            # Icona banner bookmark dorata (ribbon con tacca inferiore)
            rx0, ry0 = bx0_p + 7, 20
            rx1, ry1 = rx0 + 10, 33
            rmid = (rx0 + rx1) / 2.0
            cnv.create_polygon(
                rx0, ry0, rx1, ry0, rx1, ry1, rmid, ry1 - 4, rx0, ry1,
                fill="#FACC15", outline="#FFF3B0", width=1,
            )
            cnv.create_text(rx1 + 6, 26, anchor="w", text=bm_txt, fill="#FDE68A", font=f_badge)

        # Barra di avanzamento viola in fondo alla miniatura se il VOD salvato ha un minutaggio
        if kind == "vod" and saved_ent is not None and saved_pos_s >= 5 and dur > 0:
            pct_v = min(1.0, max(0.02, saved_pos_s / float(dur)))
            bar_y0 = 8 + box_h - 4
            bar_y1 = 8 + box_h
            cnv.create_rectangle(10, bar_y0, 8 + box_w - 2, bar_y1, fill="#2A2850", outline="")
            fill_x1 = 10 + int(round((box_w - 4) * pct_v))
            cnv.create_rectangle(10, bar_y0, max(14, fill_x1), bar_y1, fill="#9B7BFF", outline="")

        # Titolo (immagine Unicode rich con fallback testuale)
        ty = 152
        if rich_photo is not None:
            cnv._img_refs["title"] = rich_photo
            cnv.create_image(10, ty, anchor="nw", image=rich_photo)
            th = min(36, rich_photo.height())
            state["title_rect"] = (10, ty, w - 10, ty + max(20, th))
        else:
            t_fit = _truncate_text_tk(f_title, title_clip, max(60, w - 20))
            cnv.create_text(10, ty + 2, anchor="nw", text=t_fit, fill=txt_main, font=f_title)
            state["title_rect"] = (10, ty, w - 10, ty + 24)

        # Meta row: canale • gioco  |  visualizzazioni
        my = 194
        vw_w = f_vw.measure(vw_txt) + 12
        sub_fit = _truncate_text_tk(f_meta, sub_txt, max(60, w - 20 - vw_w))
        cnv.create_text(10, my, anchor="nw", text=sub_fit, fill=txt_dim, font=f_meta)
        cnv.create_text(w - 10, my, anchor="ne", text=vw_txt, fill=txt_dim, font=f_vw)

        # Pulsante CTA inferiore minimale + tasto Condividi per i VOD (link Twitch diretto)
        cta_idle = _to_hex_color(cnv, THEME["bg_btn_sec_alt"], "#222838")
        if kind == "vod" and str(entry.get("id") or "").strip():
            share_w = 82
            bx0, by0, bx1, by1 = 10, h - 38, max(110, w - 10 - share_w - 6), h - 8
            sx0, sy0, sx1, sy1 = bx1 + 6, by0, w - 10, by1
            state["btn_rect"] = (bx0, by0, bx1, by1)
            state["share_rect"] = (sx0, sy0, sx1, sy1)
            _draw_rounded_pill(
                cnv, bx0, by0, bx1, by1, 8,
                accent_hex if state["hover_btn"] else cta_idle,
            )
            cnv.create_text(
                (bx0 + bx1) // 2, (by0 + by1) // 2, anchor="center", text=btn_txt,
                fill="#ffffff" if state["hover_btn"] else txt_main, font=f_btn,
            )
            is_copied = time.monotonic() < float(state.get("copied_until") or 0.0)
            share_bg = "#10B981" if is_copied else (accent_hex if state["hover_share"] else cta_idle)
            share_fg = "#ffffff" if (is_copied or state["hover_share"]) else txt_main
            share_lbl = "✓ Copiato" if is_copied else "Condividi"
            _draw_rounded_pill(cnv, sx0, sy0, sx1, sy1, 8, share_bg)
            cnv.create_text(
                (sx0 + sx1) // 2, (sy0 + sy1) // 2, anchor="center", text=share_lbl,
                fill=share_fg, font=f_btn,
            )
        else:
            bx0, by0, bx1, by1 = 10, h - 38, w - 10, h - 8
            state["btn_rect"] = (bx0, by0, bx1, by1)
            state["share_rect"] = (0, 0, 0, 0)
            _draw_rounded_pill(
                cnv, bx0, by0, bx1, by1, 8,
                accent_hex if state["hover_btn"] else cta_idle,
            )
            cnv.create_text(
                (bx0 + bx1) // 2, (by0 + by1) // 2, anchor="center", text=btn_txt,
                fill="#ffffff" if state["hover_btn"] else txt_main, font=f_btn,
            )

    def _copy_vod_link():
        vid = str(entry.get("id") or "").strip()
        url = str(entry.get("url") or "").strip()
        if not url and vid:
            url = f"https://www.twitch.tv/videos/{vid}"
        if not url:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(url)
            state["copied_until"] = time.monotonic() + 1.6
            _draw_all()
            self.after(1650, _draw_all)
        except Exception:
            pass

    def _launch(e=None):
        if e is not None and kind == "vod":
            sx0, sy0, sx1, sy1 = state["share_rect"]
            if sx1 > sx0 and sx0 <= e.x <= sx1 and sy0 <= e.y <= sy1:
                _copy_vod_link()
                return
        if kind == "vod":
            self.start_vod_stream(entry)
        else:
            url = entry.get("url") or ""
            if url:
                from .theme import _confirm_external_link
                _confirm_external_link(self, url, lambda u=url: webbrowser.open(u))

    def _on_cfg(e):
        nw, nh = int(e.width), int(e.height)
        if nw > 20 and nh > 20 and (nw != state["w"] or nh != state["h"]):
            state["w"] = nw
            state["h"] = nh
            _draw_all()

    def _on_motion(e):
        bx0, by0, bx1, by1 = state["btn_rect"]
        sx0, sy0, sx1, sy1 = state["share_rect"]
        in_btn = bx0 <= e.x <= bx1 and by0 <= e.y <= by1
        in_sh = sx1 > sx0 and sx0 <= e.x <= sx1 and sy0 <= e.y <= sy1
        if in_btn != state["hover_btn"] or in_sh != state["hover_share"] or not state["hover"]:
            state["hover"] = True
            state["hover_btn"] = in_btn
            state["hover_share"] = in_sh
            _draw_all()

    def _on_leave(_e):
        if state["hover"] or state["hover_btn"] or state["hover_share"]:
            state["hover"] = False
            state["hover_btn"] = False
            state["hover_share"] = False
            _draw_all()

    def _on_cover(c_img):
        try:
            pil = getattr(c_img, "_light_image", None)
            if pil is not None:
                cnv._cover_pil = pil
                _draw_all()
        except Exception:
            pass

    cnv.bind("<Configure>", _on_cfg, add="+")
    cnv.bind("<Enter>", lambda _e: (state.update(hover=True), _draw_all()), add="+")
    cnv.bind("<Motion>", _on_motion, add="+")
    cnv.bind("<Leave>", _on_leave, add="+")
    cnv.bind("<Button-1>", _launch, add="+")
    _attach_canvas_region_tooltip(cnv, lambda: state["title_rect"], entry.get("title") or "", parent_win=self)

    _draw_all()
    t_url = entry.get("thumb_url") or ""
    if t_url and "404_processing" not in str(t_url):
        proxy = _CanvasCoverProxy(cnv, _on_cover)
        self._load_cached_thumb_async(
            proxy,
            t_url,
            size=(340, 136),
            circle=False,
            cover=True,
            corner_radius=10,
            guard_win=self,
        )


# =========================================================================
# 3) CENTRAL CHANNEL CARD — SEARCH CHANNELS (1 tk.Canvas = 1 Win32 HWND)
# =========================================================================

def _redesigned_create_central_channel_card(self, parent, row_idx, col_idx, ch, fav_set):
    """Single-Canvas replacement for `_create_central_channel_card` (1 HWND per search channel card)."""
    if not USE_CANVAS_CARDS:
        orig_fn = getattr(_state.orig, "_orig_create_central_channel_card", None)
        if orig_fn is not None:
            return orig_fn(self, parent, row_idx, col_idx, ch, fav_set)

    tk_c = _state.tk_color
    pal = _card_palette()
    outer_hex = _scroll_parent_bg_hex(parent)
    bg_hex = pal["bg_card"]
    bg_hover = pal["bg_card_hover"]
    inp_hex = pal["bg_input"]
    bd_idle = pal["bd_idle"]
    bd_hover = pal["bd_hover"]
    txt_main = pal["txt_main"]
    txt_dim = pal["txt_dim"]
    live_hex = pal["live"]
    accent_hex = pal["accent"]
    accent_hover = pal["accent_hover"]
    c_text_pair = pal["c_text_main"]

    f_ph = _get_canvas_tkfont("sc_ph_16_b", "Segoe UI", 16, "bold")
    f_badge = _get_canvas_tkfont("sc_bdg_10_b", "Segoe UI", 10, "bold")
    f_name = _get_canvas_tkfont("sc_nm_14_b", "Segoe UI", 14, "bold")
    f_game = _get_canvas_tkfont("sc_gm_11_b", "Segoe UI", 11, "bold")
    f_stat = _get_canvas_tkfont("sc_st_11", "Segoe UI", 11, "normal")
    f_title = _get_canvas_tkfont("sc_ttl_11", "Segoe UI", 11, "normal")
    f_tag = _get_canvas_tkfont("sc_tag_10", "Segoe UI", 10, "normal")
    f_btn = _get_canvas_tkfont("sc_btn_11_b", "Segoe UI", 11, "bold")

    login_name = ch["login"]
    disp_name = str(ch.get("display_name") or login_name)
    is_live = bool(ch.get("is_live"))
    has_vods = bool(ch.get("has_vods", True))
    is_fol = bool(ch.get("is_followed"))

    verified_txt = " ✓" if ch.get("is_partner") else ""
    nm_txt = f"{disp_name[:22]}{verified_txt}"
    game_txt = ((ch.get("game") or "").strip() or ("Live" if is_live else "Canale Twitch"))[:30]
    if is_live:
        stat_txt = f"● {self._fmt_compact_viewers(ch.get('viewers'))} spettatori"
        stat_col = live_hex
    else:
        fc = int(ch.get("followers_count") or 0)
        stat_txt = f"{self._fmt_compact_viewers(fc)} follower" if fc > 0 else "Offline"
        stat_col = txt_dim

    raw_title = str(ch.get("title") or "").strip()
    rich_photo = (
        _safe_render_rich_photo(self, raw_title[:68], font_size=11, bold=False, color_pair=c_text_pair, max_width=320)
        if raw_title
        else None
    )

    tags = [str(t).strip() for t in (ch.get("tags") or []) if str(t).strip()][:3]
    pills = [f" {tg[:15]} " for tg in tags]
    if not pills and has_vods:
        pills = [" VOD Disponibili "]

    # Stato visuale pulsante follow aggiornato anche da _update_follow_btn_visual
    follow_state = {
        "text": "✓ Seguito" if is_fol else "♥ Segui",
        "fg_color": ("#DDD6FE", "#261b47") if is_fol else accent_hex,
        "hover_color": ("#C4B5FD", "#33245e") if is_fol else accent_hover,
        "text_color": ("#5b21b6", "#e9d5ff") if is_fol else "#ffffff",
        "border_color": THEME["border_hover"] if is_fol else accent_hex,
    }

    card_h = 278 if raw_title else 252
    cnv = tk.Canvas(
        parent,
        width=356,
        height=card_h,
        bg=outer_hex,
        bd=0,
        highlightthickness=0,
        cursor="hand2",
    )
    cnv.grid(row=row_idx, column=col_idx, padx=8, pady=8, sticky="nsew")

    cnv._cover_pil = None
    cnv._av_photo = _ctk_to_tk_photo(self._get_circle_initial_ctk_img(disp_name, is_live, size=42))
    cnv._img_refs = {}

    state = {
        "w": 356,
        "h": card_h,
        "hover": False,
        "hover_dots": False,
        "hover_follow": False,
        "dots_rect": (314, 16, 340, 42),
        "follow_rect": (262, 158, 346, 188),
        "title_rect": (10, 212, 346, 240) if raw_title else None,
    }

    def _draw_all():
        try:
            if not cnv.winfo_exists():
                return
        except Exception:
            return
        w = max(230, int(state["w"]))
        h = max(235, int(state["h"]))
        cnv.delete("all")
        cnv._img_refs.clear()

        bd_now = bd_hover if state["hover"] else bd_idle
        bg_photo = _get_card_bg_photo(w, h, outer_hex, bg_hex, bd_now, radius=14)
        cnv._img_refs["bg"] = bg_photo
        cnv.create_image(0, 0, anchor="nw", image=bg_photo)

        # Preview box top
        box_w = max(120, w - 16)
        box_h = 136
        _draw_rounded_pill(cnv, 8, 8, 8 + box_w, 8 + box_h, 10, inp_hex)
        if cnv._cover_pil is not None:
            prev_photo = _cover_pil_to_photo(cnv._cover_pil, box_w, box_h, corner_radius=10)
            if prev_photo is not None:
                cnv._img_refs["prev"] = prev_photo
                cnv.create_image(8 + box_w // 2, 8 + box_h // 2, anchor="center", image=prev_photo)
        else:
            cnv.create_text(8 + box_w // 2, 8 + box_h // 2, anchor="center", text=disp_name, fill=txt_dim, font=f_ph)

        # Badge LIVE / OFFLINE
        b_txt = " ● LIVE " if is_live else " OFFLINE "
        b_bg = live_hex if is_live else tk_c(("#E2E8F0", "#2a233d"))
        b_fg = "#ffffff" if is_live else txt_dim
        bw = max(56, f_badge.measure(b_txt) + 12)
        _draw_rounded_pill(cnv, 16, 16, 16 + bw, 38, 6, b_bg)
        cnv.create_text(16 + bw // 2, 27, anchor="center", text=b_txt, fill=b_fg, font=f_badge)

        # Pulsante ⋮ in alto a destra
        dx1 = w - 16
        dx0 = dx1 - 26
        state["dots_rect"] = (dx0, 16, dx1, 42)
        d_bg = bg_hover if state["hover_dots"] else tk_c(("#E9EDF5", "#171126"))
        _draw_rounded_pill(cnv, dx0, 16, dx1, 42, 7, d_bg, outline_hex=bd_idle, width=1)
        dcx = (dx0 + dx1) // 2
        for dy in (23, 29, 35):
            cnv.create_oval(dcx - 1.5, dy - 1.5, dcx + 1.5, dy + 1.5, fill=txt_main, outline="")

        # Avatar cerchio 42x42 + anello viola acceso quando in live
        if cnv._av_photo is not None:
            cnv._img_refs["av"] = cnv._av_photo
            cnv.create_image(10, 155, anchor="nw", image=cnv._av_photo)
        if is_live:
            cnv.create_oval(9, 154, 53, 198, outline=accent_hex, width=2)

        # Pulsante Segui / Seguito a destra
        fx1 = w - 10
        fx0 = fx1 - 84
        fy0, fy1 = 160, 190
        state["follow_rect"] = (fx0, fy0, fx1, fy1)
        f_fg = tk_c(follow_state["hover_color"] if state["hover_follow"] else follow_state["fg_color"])
        f_bd = tk_c(follow_state["border_color"])
        f_tc = tk_c(follow_state["text_color"])
        _draw_rounded_pill(cnv, fx0, fy0, fx1, fy1, 9, f_fg, outline_hex=f_bd, width=1)
        cnv.create_text((fx0 + fx1) // 2, (fy0 + fy1) // 2, anchor="center", text=follow_state["text"], fill=f_tc, font=f_btn)

        # Colonna testo centrale (nome, gioco, viewer/follower)
        tx = 62
        avail_txt = max(50, fx0 - tx - 8)
        cnv.create_text(tx, 150, anchor="nw", text=_truncate_text_tk(f_name, nm_txt, avail_txt), fill=txt_main, font=f_name)
        cnv.create_text(tx, 171, anchor="nw", text=_truncate_text_tk(f_game, game_txt, avail_txt), fill=tk_c(THEME["text_purple"]), font=f_game)
        cnv.create_text(tx, 190, anchor="nw", text=_truncate_text_tk(f_stat, stat_txt, avail_txt), fill=stat_col, font=f_stat)

        # Titolo opzionale
        tag_y = 216
        if raw_title:
            if rich_photo is not None:
                cnv._img_refs["title"] = rich_photo
                cnv.create_image(10, 212, anchor="nw", image=rich_photo)
                th = min(30, rich_photo.height())
                state["title_rect"] = (10, 212, w - 10, 212 + max(18, th))
                tag_y = 212 + max(22, th) + 6
            else:
                t_fit = _truncate_text_tk(f_title, raw_title[:68], max(60, w - 20))
                cnv.create_text(10, 214, anchor="nw", text=t_fit, fill=txt_main, font=f_title)
                state["title_rect"] = (10, 212, w - 10, 236)
                tag_y = 244

        # Tag pills in basso
        px = 10
        tag_y = min(tag_y, h - 28)
        for p_txt in pills:
            pw = max(36, f_tag.measure(p_txt) + 10)
            if px + pw > w - 10:
                break
            _draw_rounded_pill(cnv, px, tag_y, px + pw, tag_y + 20, 8, inp_hex)
            cnv.create_text(px + pw // 2, tag_y + 10, anchor="center", text=p_txt, fill=txt_dim, font=f_tag)
            px += pw + 6

    follow_proxy = _FollowBtnProxy(cnv, follow_state, _draw_all)
    dots_proxy = _DotsProxy(cnv, lambda: state["dots_rect"])

    def _open_card():
        if is_live:
            self.start_live_stream(login_name, ch)
        elif has_vods:
            self.fetch_vods_for_channel(login_name)
        else:
            self.start_live_stream(login_name, ch)

    def _on_click(e):
        if time.monotonic() < float(getattr(self, "_sidebar_toggle_guard_until", 0.0) or 0.0):
            return
        dx0, dy0, dx1, dy1 = state["dots_rect"]
        if dx0 <= e.x <= dx1 and dy0 <= e.y <= dy1:
            favs = {str(f).lower() for f in self.config_data.get("favorites", [])}
            self._open_card_context_menu(dots_proxy, ch, login_name.lower() in favs)
            return
        fx0, fy0, fx1, fy1 = state["follow_rect"]
        if fx0 <= e.x <= fx1 and fy0 <= e.y <= fy1:
            self._handle_follow_click(ch, follow_proxy)
            return
        _open_card()

    def _on_motion(e):
        dx0, dy0, dx1, dy1 = state["dots_rect"]
        fx0, fy0, fx1, fy1 = state["follow_rect"]
        in_d = dx0 <= e.x <= dx1 and dy0 <= e.y <= dy1
        in_f = fx0 <= e.x <= fx1 and fy0 <= e.y <= fy1
        if in_d != state["hover_dots"] or in_f != state["hover_follow"] or not state["hover"]:
            state["hover"] = True
            state["hover_dots"] = in_d
            state["hover_follow"] = in_f
            _draw_all()

    def _on_leave(_e):
        if state["hover"] or state["hover_dots"] or state["hover_follow"]:
            state["hover"] = False
            state["hover_dots"] = False
            state["hover_follow"] = False
            _draw_all()

    def _on_cfg(e):
        nw, nh = int(e.width), int(e.height)
        if nw > 20 and nh > 20 and (nw != state["w"] or nh != state["h"]):
            state["w"] = nw
            state["h"] = nh
            _draw_all()

    def _on_prev(c_img):
        try:
            pil = getattr(c_img, "_light_image", None)
            if pil is not None:
                cnv._cover_pil = pil
                _draw_all()
        except Exception:
            pass

    def _on_av(c_img):
        try:
            ph = _ctk_to_tk_photo(c_img)
            if ph is not None:
                cnv._av_photo = ph
                _draw_all()
        except Exception:
            pass

    cnv.bind("<Configure>", _on_cfg, add="+")
    cnv.bind("<Enter>", lambda _e: (state.update(hover=True), _draw_all()), add="+")
    cnv.bind("<Motion>", _on_motion, add="+")
    cnv.bind("<Leave>", _on_leave, add="+")
    cnv.bind("<Button-1>", _on_click, add="+")
    if raw_title:
        _attach_canvas_region_tooltip(cnv, lambda: state["title_rect"], raw_title, parent_win=self)

    _draw_all()
    prev_url = ch.get("preview_url") or ch.get("banner_url") or ""
    if prev_url:
        self._load_cached_thumb_async(
            _CanvasCoverProxy(cnv, _on_prev),
            prev_url,
            size=(340, 136),
            circle=False,
            cover=True,
            corner_radius=10,
            guard_win=self,
        )
    if ch.get("avatar_url"):
        self._load_cached_thumb_async(
            _CanvasCoverProxy(cnv, _on_av),
            ch["avatar_url"],
            size=(42, 42),
            circle=True,
            guard_win=self,
        )


# =========================================================================
# 4) EMOTE PICKER — SINGLE-CANVAS GRID (1 HWND FOR UP TO 96+ EMOTES)
# =========================================================================

def _canvas_open_emote_picker(self):
    """Single-Canvas grid replacement for `open_emote_picker` (1 HWND instead of ~96 buttons)."""
    if not USE_CANVAS_CARDS:
        orig_fn = getattr(_state.orig, "_orig_open_emote_picker_raw", None)
        if orig_fn is not None:
            return orig_fn(self)

    if self._emote_picker_win is not None:
        try:
            if self._emote_picker_win.winfo_exists():
                self.close_emote_picker()
                return
        except Exception:
            self._emote_picker_win = None

    pal = _card_palette()
    pop = ctk.CTkFrame(
        self,
        fg_color=pal["c_sidebar"],
        corner_radius=12,
        border_width=1,
        border_color=THEME["border_hover"],
    )
    self._emote_picker_win = pop
    pop.bind("<Escape>", lambda _e: self.close_emote_picker())
    pop.bind("<Destroy>", lambda e: setattr(self, "_emote_picker_win", None) if e.widget is pop else None)

    search_var = tk.StringVar()
    search_entry = ctk.CTkEntry(
        pop,
        textvariable=search_var,
        placeholder_text="🔍 Cerca emote (7TV, BTTV, FFZ, Twitch)...",
        fg_color=pal["c_input"],
        border_color=THEME["border"],
        text_color=THEME["text_main"],
        height=30,
        corner_radius=8,
    )
    search_entry.pack(fill="x", padx=8, pady=(8, 5))

    source_var = tk.StringVar(value="Tutte")
    src_seg = ctk.CTkSegmentedButton(
        pop,
        values=["Tutte", "Canale", "7TV", "BTTV", "FFZ", "Twitch"],
        variable=source_var,
        fg_color=pal["c_input"],
        selected_color=THEME["accent"],
        selected_hover_color=THEME["accent_hover"],
        unselected_color=pal["c_input"],
        unselected_hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_main"],
        font=ctk.CTkFont("Segoe UI", 9, "bold"),
        height=26,
    )
    src_seg.pack(fill="x", padx=8, pady=(0, 5))
    self._tracked_seg_bars.append(src_seg)
    self._style_segmented_tabs(src_seg)

    scroll = ctk.CTkScrollableFrame(pop, fg_color=THEME["bg_card"], corner_radius=8)
    scroll.pack(fill="both", expand=True, padx=8, pady=(0, 8))
    self._emote_picker_scroll = scroll
    _on_wheel = self._install_clean_scroll(scroll, extra_widgets=(pop,))

    if self._empty_emote_px is None:
        self._empty_emote_px = tk.PhotoImage(width=1, height=1)

    card_bg_hex = pal["bg_card"]
    cell_bg_hex = pal["bg_input"]
    cell_hover_hex = pal["accent"]
    txt_dim = pal["txt_dim"]
    f_em = _get_canvas_tkfont("emote_lbl_8", "Segoe UI", 8, "normal")

    def _insert_emote(name):
        cur = self.chat_entry.get()
        spacer = " " if (cur and not cur.endswith(" ")) else ""
        self.chat_entry.insert(tk.END, f"{spacer}{name} ")
        self.chat_entry.focus_set()

    def _rebuild_grid(*_):
        if not pop.winfo_exists():
            return
        for w in scroll.winfo_children():
            w.destroy()

        flt = search_var.get().strip().lower()
        src_flt = source_var.get()
        pool = self.emote_mgr.channel_emotes if src_flt == "Canale" else self.emote_mgr.emote_catalog
        items = []
        for k, info in pool.items():
            if flt and flt not in k.lower():
                continue
            if src_flt not in ("Tutte", "Canale") and info.get("source") != src_flt:
                continue
            items.append((k, info.get("url", ""), info.get("source", "")))

        items = items[:96]
        if not items:
            lbl_empty = ctk.CTkLabel(scroll, text="Nessuna emote trovata per questo filtro.", text_color=THEME["text_dim"])
            lbl_empty.pack(pady=30)
            lbl_empty.bind("<MouseWheel>", _on_wheel, add="+")
            return

        cols = 4
        cell_h = 54
        gap = 4
        rows = (len(items) + cols - 1) // cols
        tot_h = max(120, rows * (cell_h + gap) + gap)

        grid_cnv = tk.Canvas(
            scroll,
            width=300,
            height=tot_h,
            bg=card_bg_hex,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        grid_cnv.pack(fill="x", expand=True)
        grid_cnv._img_refs = {}
        grid_cnv._cell_rects = []
        state = {"w": 300, "hover_idx": -1}

        def _render_cells():
            try:
                if not grid_cnv.winfo_exists():
                    return
            except Exception:
                return
            w = max(200, int(state["w"]))
            cell_w = max(48, (w - gap * (cols + 1)) // cols)
            grid_cnv.delete("all")
            grid_cnv._img_refs.clear()
            rects = []
            for idx, (name, url, _src) in enumerate(items):
                r_idx, c_idx = divmod(idx, cols)
                x0 = gap + c_idx * (cell_w + gap)
                y0 = gap + r_idx * (cell_h + gap)
                x1 = x0 + cell_w
                y1 = y0 + cell_h
                rects.append((x0, y0, x1, y1, name))
                is_hv = idx == state["hover_idx"]
                _draw_rounded_pill(grid_cnv, x0, y0, x1, y1, 8, cell_hover_hex if is_hv else cell_bg_hex, tags=(f"cbg_{idx}",))

                ck = f"name:{name}:{url}"
                photo = self.emote_mgr.get_emote_photo(ck, url, target_height=24)
                use_photo = photo if photo else self._empty_emote_px
                grid_cnv._img_refs[idx] = use_photo
                img_id = grid_cnv.create_image((x0 + x1) // 2, y0 + 20, anchor="center", image=use_photo)
                grid_cnv.create_text(
                    (x0 + x1) // 2,
                    y0 + 42,
                    anchor="center",
                    text=_truncate_text_tk(f_em, name[:9], cell_w - 6),
                    fill="#ffffff" if is_hv else txt_dim,
                    font=f_em,
                    tags=(f"ctxt_{idx}",),
                )
                if not photo:
                    def _on_img(_k, new_photo, iid=img_id, cid=idx):
                        try:
                            if pop.winfo_exists() and grid_cnv.winfo_exists() and new_photo is not None:
                                grid_cnv._img_refs[cid] = new_photo
                                grid_cnv.itemconfigure(iid, image=new_photo)
                        except Exception:
                            pass
                    self.emote_mgr.get_emote_photo(ck, url, target_height=24, on_loaded=_on_img)
            grid_cnv._cell_rects = rects

        def _hit_idx(x, y):
            for idx, (x0, y0, x1, y1, _nm) in enumerate(grid_cnv._cell_rects):
                if x0 <= x <= x1 and y0 <= y <= y1:
                    return idx
            return -1

        def _set_hover(new_idx):
            old_idx = state["hover_idx"]
            if new_idx == old_idx:
                return
            state["hover_idx"] = new_idx
            try:
                if old_idx >= 0:
                    grid_cnv.itemconfigure(f"cbg_{old_idx}", fill=cell_bg_hex, outline=cell_bg_hex)
                    grid_cnv.itemconfigure(f"ctxt_{old_idx}", fill=txt_dim)
                if new_idx >= 0:
                    grid_cnv.itemconfigure(f"cbg_{new_idx}", fill=cell_hover_hex, outline=cell_hover_hex)
                    grid_cnv.itemconfigure(f"ctxt_{new_idx}", fill="#ffffff")
            except Exception:
                pass

        def _on_cfg(e):
            nw = int(e.width)
            if nw > 40 and nw != state["w"]:
                state["w"] = nw
                _render_cells()

        def _on_click(e):
            idx = _hit_idx(e.x, e.y)
            if 0 <= idx < len(items):
                _insert_emote(items[idx][0])

        grid_cnv.bind("<Configure>", _on_cfg, add="+")
        grid_cnv.bind("<Motion>", lambda e: _set_hover(_hit_idx(e.x, e.y)), add="+")
        grid_cnv.bind("<Leave>", lambda _e: _set_hover(-1), add="+")
        grid_cnv.bind("<Button-1>", _on_click, add="+")
        grid_cnv.bind("<MouseWheel>", _on_wheel, add="+")
        grid_cnv.bind("<Button-4>", _on_wheel, add="+")
        grid_cnv.bind("<Button-5>", _on_wheel, add="+")
        _anim.settle_layout(scroll)
        try:
            real_w = int(grid_cnv.winfo_width() or 0)
            if real_w > 40:
                state["w"] = real_w
        except Exception:
            pass
        _render_cells()

    src_seg.configure(command=lambda _v: (self._style_segmented_tabs(src_seg), _rebuild_grid()))
    search_var.trace_add("write", _rebuild_grid)
    self.emote_mgr.load_channel_assets(
        self.current_channel or "",
        (self.current_live_context or {}).get("channel_id", ""),
        oauth_token=self.engine.oauth_token,
        auth_client_id=self.engine.auth_client_id,
        on_updated=_rebuild_grid,
    )
    _rebuild_grid()
    self._reposition_emote_picker()
    search_entry.focus_set()


# =========================================================================
# 5) CLEAN-SCROLL SUBTREE INSTALLER FOR IN-APP DRAWER, POINTS, ADD-MULTIVIEW
# =========================================================================

def _install_clean_scroll_in_tree(app, root_w):
    """Attaches `_install_clean_scroll` to any unpatched CTkScrollableFrame inside `root_w`."""
    if root_w is None:
        return
    try:
        if not root_w.winfo_exists():
            return
    except Exception:
        return
    installer = getattr(app, "_install_clean_scroll", None)
    if not callable(installer):
        return
    stack = [root_w]
    visited = set()
    while stack:
        cur = stack.pop()
        cid = id(cur)
        if cid in visited:
            continue
        visited.add(cid)
        try:
            if hasattr(cur, "_parent_canvas") and not getattr(cur, "_twixy_clean_scroll_installed", False):
                cur._twixy_clean_scroll_installed = True
                installer(cur)
        except Exception:
            pass
        try:
            for ch in cur.winfo_children():
                stack.append(ch)
        except Exception:
            pass


def _redesigned_switch_inapp_tab(self, tab_name):
    """Costruisce il tab in modo atomico (frozen_redraw + settle_layout) e aggancia clean scroll."""
    orig_fn = getattr(_state.orig, "_orig_switch_inapp_tab", None)
    self._inapp_active_tab = tab_name
    drawer = getattr(self, "inapp_drawer", None) or getattr(self, "_inapp_body", None)
    with _anim.frozen_redraw(drawer):
        res = orig_fn(self, tab_name) if orig_fn is not None else None
        try:
            if getattr(self, "_inapp_body", None) is not None:
                _install_clean_scroll_in_tree(self, self._inapp_body)
        except Exception:
            pass
    try:
        from .layout import _sync_top_right_btn_states
        _sync_top_right_btn_states(self)
    except Exception:
        pass
    return res


def _canvas_open_channel_points_dialog(self):
    """Calls core channel-points dialog builder and attaches clean scroll to its scroll area."""
    orig_fn = getattr(_state.orig, "_orig_open_channel_points_dialog_raw", None)
    res = orig_fn(self) if orig_fn is not None else None
    try:
        if getattr(self, "_points_dlg", None) is not None:
            _install_clean_scroll_in_tree(self, self._points_dlg)
    except Exception:
        pass
    return res

