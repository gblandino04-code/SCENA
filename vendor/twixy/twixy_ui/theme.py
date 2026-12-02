"""Design token (Blue Navy + glow viola scuro) e renderer tipografico Unicode/Emoji per Twixy."""


import os
import sys
import tkinter as tk
import customtkinter as ctk

from .anim import animate_toplevel_pop_in, animate_toplevel_pop_out


# =====================================================================
# DESIGN TOKENS — Deep Obsidian Violet (Cohesive with Hero Banner, crisp 1px hairlines)
# =====================================================================
THEME = {
    "bg_page": ("#F5F6F8", "#0D0B14"),
    "bg_stage": ("#EAECEF", "#0F0D19"),
    "bg_header": ("#FFFFFF", "#110F1B"),
    "bg_shell": ("#EFF1F5", "#12101C"),
    "bg_card": ("#FFFFFF", "#141220"),
    "bg_card_hover": ("#EAEEF4", "#1D1A2E"),
    "bg_streamer_card": ("#F8F9FB", "#171525"),
    "bg_streamer_card_hover": ("#EEF1F6", "#211E34"),
    "bg_chat": ("#FFFFFF", "#12101C"),
    "bg_tag": ("#ECEFF5", "#221F33"),
    "bg_btn_sec": ("#ECEFF5", "#1C192B"),
    "bg_btn_sec_alt": ("#E1E6EF", "#26233B"),
    "border": ("#E2E6EE", "#242136"),
    "border_glow": ("#DCE1EB", "#292540"),
    "border_hover": ("#C3CBD8", "#4B3B8C"),
    "accent": "#9147FF",
    "accent_hover": "#A366FF",
    "live_red": "#EB343D",
    "text_main": ("#111827", "#F2F1FA"),
    "text_dim": ("#64748B", "#9492AE"),
    "text_purple": ("#5B21B6", "#B49BFF"),
}

REF_METRICS = {
    "viewport_w": 1920,
    "viewport_h": 1080,
    "header_h": 52,
    "sidebar_w": 248,
    "sidebar_collapsed_w": 62,
    "sidebar_inner_w": 236,
    "chat_w": 334,
    "chat_right_margin": 12,
    "video_chat_gap": 10,
    "info_bar_h": 96,
    "controls_h": 48,
}


def _apply_theme_constants(core):
    """Aggiorna le costanti colore globali di xtra_gui_core al nuovo tema."""
    core.C_BG_ROOT = THEME["bg_page"]
    core.C_BG_HEADER = THEME["bg_header"]
    core.C_BG_SIDEBAR = THEME["bg_page"]
    core.C_BG_STREAMER_LIST = THEME["bg_card"]
    core.C_BG_CARD = THEME["bg_card"]
    core.C_BG_CARD_HOVER = THEME["bg_card_hover"]
    core.C_BG_INPUT = THEME["bg_btn_sec"]
    core.C_CHAT_BG = THEME["bg_chat"]
    core.C_BORDER = THEME["border"]
    core.C_GLOW_PURPLE_BORDER = THEME["border"]
    core.C_GLOW_PURPLE_BORDER_HOVER = THEME["border_hover"]
    core.C_GLOW_PURPLE = THEME["border_glow"]
    core.C_ACCENT = THEME["accent"]
    core.C_ACCENT_HOVER = THEME["accent_hover"]
    core.C_LIVE = THEME["live_red"]
    core.C_TEXT_MAIN = THEME["text_main"]
    core.C_TEXT_DIM = THEME["text_dim"]


_WIN32_BLANK_SMALL_HICON = None


def _get_win32_blank_small_hicon():
    """Crea una sola volta una HICON 16x16 100% trasparente per nascondere l'icona piccola nella titlebar Windows 11
    mantenendo intatta ICON_BIG (256x256) su Taskbar e Alt+Tab."""
    global _WIN32_BLANK_SMALL_HICON
    if _WIN32_BLANK_SMALL_HICON:
        return _WIN32_BLANK_SMALL_HICON
    try:
        import ctypes
        import ctypes.wintypes as _wt
        u32 = ctypes.windll.user32
        and_bits = (ctypes.c_ubyte * (16 * 4))(*([0xFF] * (16 * 4)))
        xor_bits = (ctypes.c_ubyte * (16 * 16 * 4))(*([0x00] * (16 * 16 * 4)))
        u32.CreateIcon.argtypes = [
            _wt.HINSTANCE, ctypes.c_int, ctypes.c_int,
            ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_void_p, ctypes.c_void_p,
        ]
        u32.CreateIcon.restype = _wt.HICON
        h = u32.CreateIcon(0, 16, 16, 1, 32, and_bits, xor_bits)
        if h:
            _WIN32_BLANK_SMALL_HICON = h
            return h
    except Exception:
        pass
    return 0


def apply_win_titlebar_color(win, hex_caption="#110F1B", hex_border="#242136", hex_text="#F2F1FA"):
    """Forza il colore nativo della title bar DWM Windows 11 al colore dell'header."""
    if not sys.platform.startswith("win") or win is None:
        return
    try:
        import ctypes
        u32 = ctypes.windll.user32
        dwm = ctypes.windll.dwmapi
        wid = int(win.winfo_id() or 0)
        if not wid:
            return
        parent = int(u32.GetParent(wid) or 0)
        hwnd = parent if parent else int(u32.GetAncestor(wid, 2) or wid)
        if not hwnd:
            return

        def _hex_to_colorref(hx):
            h = str(hx or "#110F1B").lstrip("#")
            if len(h) != 6:
                h = "110F1B"
            r = int(h[0:2], 16)
            g = int(h[2:4], 16)
            b = int(h[4:6], 16)
            return ctypes.c_uint((b << 16) | (g << 8) | r)

        is_light = str(ctk.get_appearance_mode()).strip().lower() == "light"
        dark_val = ctypes.c_int(0 if is_light else 1)
        if dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val)) != 0:
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark_val), ctypes.sizeof(dark_val))

        cap_col = _hex_to_colorref("#FFFFFF" if is_light else hex_caption)
        brd_col = _hex_to_colorref("#E2E6EE" if is_light else hex_border)
        # Nasconde l'icona piccola in alto a sinistra nella titlebar Windows 10/11 usando una HICON 16x16 100% trasparente
        # su WM_SETICON(ICON_SMALL): a differenza di ICON_SMALL=0 (che fa fallback su ICON_BIG in Win11), resta invisibile
        # nella titlebar mentre ICON_BIG mantiene il logo Twixy nitido su Taskbar e Alt+Tab!
        try:
            import ctypes.wintypes as _wt
            WM_SETICON = 0x0080
            ICON_SMALL = 0
            blank_h = _get_win32_blank_small_hicon()
            if blank_h:
                u32.SendMessageW.argtypes = [_wt.HWND, ctypes.c_uint, _wt.WPARAM, _wt.LPARAM]
                u32.SendMessageW.restype = ctypes.c_ssize_t
                u32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, blank_h)
                u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0037)
        except Exception:
            pass
        try:
            class _WTA_OPTIONS(ctypes.Structure):
                _fields_ = [("dwFlags", ctypes.c_uint32), ("dwMask", ctypes.c_uint32)]

            opts = _WTA_OPTIONS(0x00000001 | 0x00000002, 0x00000001 | 0x00000002)
            ctypes.windll.uxtheme.SetWindowThemeAttribute(
                hwnd, 1, ctypes.byref(opts), ctypes.sizeof(opts)
            )
        except Exception:
            pass
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_col), ctypes.sizeof(cap_col))
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(brd_col), ctypes.sizeof(brd_col))
        # Come ulteriore sicurezza su Windows 11, allinea il colore testo caption allo sfondo della titlebar
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(cap_col), ctypes.sizeof(cap_col))
    except Exception:
        pass


def _redesigned_set_win_titlebar_theme(win, mode="Dark"):
    """Override globale di `core._set_win_titlebar_theme`: mantiene il pennello anti-flash e allinea la title bar."""
    from . import _state
    orig_fn = getattr(_state.orig, "_orig_set_win_titlebar_theme", None)
    if callable(orig_fn):
        try:
            orig_fn(win, mode)
        except Exception:
            pass
    apply_win_titlebar_color(win)


def _redesigned_windows_set_titlebar_color(self, color_mode, *args, **kwargs):
    from . import _state
    orig_m = getattr(_state.orig, "_orig_windows_set_titlebar_color", None)
    res = None
    if callable(orig_m):
        try:
            res = orig_m(self, color_mode, *args, **kwargs)
        except Exception:
            pass
    apply_win_titlebar_color(self)
    try:
        self.after(20, lambda w=self: apply_win_titlebar_color(w) if w.winfo_exists() else None)
    except Exception:
        pass
    return res


def _format_viewers_compact(v):
    try:
        n = int(v or 0)
    except Exception:
        return "0"
    if n >= 1000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return f"{n:,}".replace(",", ".")


def _build_star_vod_icon(size=(12, 12)):
    """Icona stella bianca per il pulsante VOD (sostituisce l'icona play)."""
    try:
        from PIL import Image, ImageDraw
        w, h = size
        scale = 4
        iw, ih = w * scale, h * scale
        img = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        cx, cy = iw / 2.0, ih / 2.0
        r_out = iw * 0.44
        r_in = r_out * 0.44
        import math
        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * (math.pi / 5)
            r = r_out if i % 2 == 0 else r_in
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        draw.polygon(pts, fill=(255, 255, 255, 255))
        img = img.resize((w, h), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=img, dark_image=img, size=(w, h))
    except Exception:
        return None


def _build_compass_icon(size=(28, 28)):
    """Icona bussola 4x supersampled (tema chiaro/scuro) per il riquadro ESPLORA."""
    try:
        import math
        from PIL import Image, ImageDraw

        w, h = size
        scale = 4
        iw, ih = w * scale, h * scale
        cx, cy = iw / 2.0, ih / 2.0

        def _render(ring_rgba, north_rgba, south_rgba):
            im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            r_ring = iw * 0.42
            stroke = max(3, int(round(scale * 1.9)))
            d.ellipse(
                (cx - r_ring, cy - r_ring, cx + r_ring, cy + r_ring),
                outline=ring_rgba,
                width=stroke,
            )
            # Tacche cardinali N/E/S/O
            tick_out = r_ring - stroke * 0.45
            tick_in = r_ring - stroke * 1.65
            tick_w = max(2, int(round(scale * 1.2)))
            for ang in (0.0, math.pi / 2.0, math.pi, 3.0 * math.pi / 2.0):
                ca, sa = math.cos(ang), math.sin(ang)
                d.line(
                    (cx + tick_in * ca, cy + tick_in * sa, cx + tick_out * ca, cy + tick_out * sa),
                    fill=ring_rgba,
                    width=tick_w,
                )
            # Ago bussola inclinato a 45° (punta NE viola acceso, coda SO chiara)
            ang_ne = -math.pi / 4.0
            ang_p1 = ang_ne + math.pi / 2.0
            ang_p2 = ang_ne - math.pi / 2.0
            r_tip = r_ring * 0.72
            r_side = r_ring * 0.24
            tip_n = (cx + r_tip * math.cos(ang_ne), cy + r_tip * math.sin(ang_ne))
            tip_s = (cx - r_tip * math.cos(ang_ne), cy - r_tip * math.sin(ang_ne))
            side_1 = (cx + r_side * math.cos(ang_p1), cy + r_side * math.sin(ang_p1))
            side_2 = (cx + r_side * math.cos(ang_p2), cy + r_side * math.sin(ang_p2))
            d.polygon([tip_n, side_1, side_2], fill=north_rgba)
            d.polygon([tip_s, side_1, side_2], fill=south_rgba)
            r_dot = max(3, int(round(scale * 1.4)))
            d.ellipse((cx - r_dot, cy - r_dot, cx + r_dot, cy + r_dot), fill=ring_rgba)
            return im.resize((w, h), Image.Resampling.LANCZOS)

        im_light = _render((109, 40, 217, 255), (124, 58, 237, 255), (100, 116, 139, 255))
        im_dark = _render((216, 180, 254, 255), (168, 85, 247, 255), (243, 246, 255, 255))
        return ctk.CTkImage(light_image=im_light, dark_image=im_dark, size=(w, h))
    except Exception:
        return None


def _build_gamepad_icon(size=(20, 15), force_white=False):
    """Icona PNG joypad/controller 4x supersampled (stile pill Gaming Mode, tema chiaro/scuro)."""
    try:
        from PIL import Image, ImageDraw

        w, h = size
        scale = 4
        iw, ih = w * scale, h * scale

        def _render(body_rgba, detail_rgba):
            im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            # Corpo principale arrotondato del joypad (spalla sinistra/destra + impugnature inclinate)
            # Ponte centrale
            d.rounded_rectangle(
                (iw * 0.22, ih * 0.14, iw * 0.78, ih * 0.68),
                radius=iw * 0.14,
                fill=body_rgba,
            )
            # Spalla + grip sinistro
            d.ellipse((iw * 0.09, ih * 0.14, iw * 0.43, ih * 0.66), fill=body_rgba)
            d.polygon(
                [
                    (iw * 0.10, ih * 0.36),
                    (iw * 0.36, ih * 0.44),
                    (iw * 0.28, ih * 0.88),
                    (iw * 0.05, ih * 0.80),
                ],
                fill=body_rgba,
            )
            d.ellipse((iw * 0.05, ih * 0.66, iw * 0.29, ih * 0.96), fill=body_rgba)
            # Spalla + grip destro
            d.ellipse((iw * 0.57, ih * 0.14, iw * 0.91, ih * 0.66), fill=body_rgba)
            d.polygon(
                [
                    (iw * 0.90, ih * 0.36),
                    (iw * 0.64, ih * 0.44),
                    (iw * 0.72, ih * 0.88),
                    (iw * 0.95, ih * 0.80),
                ],
                fill=body_rgba,
            )
            d.ellipse((iw * 0.71, ih * 0.66, iw * 0.95, ih * 0.96), fill=body_rgba)
            # Incavo inferiore curvo tra i due grip
            d.ellipse((iw * 0.31, ih * 0.57, iw * 0.69, ih * 1.04), fill=(0, 0, 0, 0))

            # Croce D-Pad a sinistra
            cx_l, cy_l = iw * 0.29, ih * 0.41
            arm_l = iw * 0.095
            arm_t = max(2.0, iw * 0.036)
            d.rounded_rectangle(
                (cx_l - arm_l, cy_l - arm_t, cx_l + arm_l, cy_l + arm_t),
                radius=arm_t * 0.6,
                fill=detail_rgba,
            )
            d.rounded_rectangle(
                (cx_l - arm_t, cy_l - arm_l, cx_l + arm_t, cy_l + arm_l),
                radius=arm_t * 0.6,
                fill=detail_rgba,
            )

            # Pulsanti azione a destra (4 pallini stile controller moderno)
            cx_r, cy_r = iw * 0.71, ih * 0.41
            off_r = iw * 0.068
            dot_r = max(2.0, iw * 0.036)
            for dx, dy in ((0, -off_r), (0, off_r), (-off_r, 0), (off_r, 0)):
                d.ellipse(
                    (cx_r + dx - dot_r, cy_r + dy - dot_r, cx_r + dx + dot_r, cy_r + dy + dot_r),
                    fill=detail_rgba,
                )

            return im.resize((w, h), Image.Resampling.LANCZOS)

        im_dark = _render((246, 248, 255, 255), (15, 20, 46, 255))
        if force_white:
            im_light = im_dark
        else:
            im_light = _render((24, 24, 34, 255), (236, 238, 243, 255))
        return ctk.CTkImage(light_image=im_light, dark_image=im_dark, size=(w, h))
    except Exception:
        return None


def _build_info_question_icon(size=(18, 18), force_white=False):
    try:
        from PIL import Image, ImageDraw, ImageFont

        w, h = size
        scale = 4
        iw, ih = w * scale, h * scale

        def _render(fg_rgba):
            im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            fnt = None
            for fname in ("segoeuib.ttf", "segoeui.ttf", "arialbd.ttf"):
                try:
                    fnt = ImageFont.truetype(os.path.join(r"C:\Windows\Fonts", fname), int(ih * 0.86))
                    break
                except Exception:
                    fnt = None
            if fnt is not None:
                d.text((iw / 2.0, ih / 2.0), "?", font=fnt, fill=fg_rgba, anchor="mm")
            else:
                d.arc((iw * 0.24, ih * 0.12, iw * 0.76, ih * 0.58), start=190, end=20, fill=fg_rgba, width=max(4, scale * 2))
                d.line((iw * 0.50, ih * 0.54, iw * 0.50, ih * 0.68), fill=fg_rgba, width=max(4, scale * 2))
                r_dot = max(3, int(scale * 1.3))
                d.ellipse((iw * 0.50 - r_dot, ih * 0.82 - r_dot, iw * 0.50 + r_dot, ih * 0.82 + r_dot), fill=fg_rgba)
            return im.resize((w, h), Image.Resampling.LANCZOS)

        im_dark = _render((243, 246, 255, 255))
        im_light = im_dark if force_white else _render((15, 23, 42, 255))
        return ctk.CTkImage(light_image=im_light, dark_image=im_dark, size=(w, h))
    except Exception:
        return None


def _build_ring_avatar_ctk(pil_or_none, size=78, ring_color="#8B46FF", fallback_letter="T"):
    """Crea un avatar circolare per l'Info Bar, con anello viola brillante se `ring_color` è valorizzato (streamer in LIVE)."""
    try:
        from PIL import Image, ImageDraw
        scale = 2
        sw, sh = size * scale, size * scale
        out = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        draw = ImageDraw.Draw(out)
        has_ring = bool(ring_color)
        if has_ring:
            # Anello esterno viola brillante (indica streamer attualmente LIVE)
            rc = str(ring_color).lstrip("#")
            rgb = tuple(int(rc[i:i + 2], 16) for i in (0, 2, 4)) + (255,)
            draw.ellipse((2, 2, sw - 3, sh - 3), outline=rgb, width=6)

        inner_pad = 10 if has_ring else 4
        inner_d = sw - inner_pad * 2
        if pil_or_none is not None:
            src = pil_or_none.convert("RGBA")
            w_s, h_s = src.size
            if w_s != h_s and w_s > 0 and h_s > 0:
                side = min(w_s, h_s)
                left = (w_s - side) // 2
                top = (h_s - side) // 2
                src = src.crop((left, top, left + side, top + side))
            im = src.resize((inner_d, inner_d), Image.Resampling.LANCZOS)
            mask = Image.new("L", (inner_d, inner_d), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, inner_d - 1, inner_d - 1), fill=255)
            out.paste(im, (inner_pad, inner_pad), mask)
        else:
            draw.ellipse((inner_pad, inner_pad, sw - inner_pad - 1, sh - inner_pad - 1), fill=(34, 29, 50, 255))
            if fallback_letter:
                try:
                    from PIL import ImageFont
                    fnt = ImageFont.truetype("segoeui.ttf", int(sw * 0.36))
                    draw.text((sw / 2.0, sh / 2.0), fallback_letter[:1].upper(), fill=(244, 244, 246, 255), font=fnt, anchor="mm")
                except Exception:
                    pass
        final_img = out.resize((size, size), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=final_img, dark_image=final_img, size=(size, size))
    except Exception:
        return None


_FONT_CACHE = {}
_MEASURE_DRAW = None
_GLYPH_W_CACHE = {}
_RICH_TEXT_IMG_CACHE = {}


def clear_theme_render_caches():
    _RICH_TEXT_IMG_CACHE.clear()
    _GLYPH_W_CACHE.clear()


def _get_measure_draw():
    global _MEASURE_DRAW
    if _MEASURE_DRAW is None:
        from PIL import Image, ImageDraw
        _MEASURE_DRAW = ImageDraw.Draw(Image.new("RGBA", (10, 10), (0, 0, 0, 0)))
    return _MEASURE_DRAW


def _get_pil_font(path, size):
    key = (path, size)
    if key not in _FONT_CACHE:
        try:
            from PIL import ImageFont
            _FONT_CACHE[key] = ImageFont.truetype(path, size)
        except Exception:
            _FONT_CACHE[key] = None
    return _FONT_CACHE[key]


def _is_emoji_or_symbol_cp(cp):
    return (
        0x2190 <= cp <= 0x2BFF
        or 0x1F000 <= cp <= 0x1FAFF
        or cp in (0x200D, 0xFE0F, 0xFE0E, 0x20E3)
    )


def _is_math_unicode_cp(cp):
    return 0x1D400 <= cp <= 0x1D7FF


def _needs_rich_unicode_image(text):
    """True solo se il testo contiene vere emoji, keycap, simboli tecnici/dingbat o math Unicode.
    Punteggiatura tipografica comune (• — – … ’ “ ” € ™ in 0x2000..0x218F) è renderizzata
    nativamente da Segoe UI senza bisogno di rasterizzare un'immagine."""
    for ch in str(text or ""):
        cp = ord(ch)
        if cp < 0x2000:
            continue
        if cp == 0x20E3 or cp >= 0x2190:
            return True
    return False


def _render_unicode_rich_image(text, font_size=13, color="#9CA3AF", max_width=700, wrap=False):
    """Renderizza testo con fallback completo per qualsiasi emoji e simbolo Unicode (zero sovrapposizioni/glitch)."""
    try:
        import os
        from PIL import Image, ImageDraw

        txt = str(text or "")
        if not txt:
            return None

        c_hex = str(color or "#9CA3AF").lstrip("#")
        q_max_w = max(80, int(max_width) - (int(max_width) % 4))
        cache_key = (txt, int(font_size), c_hex, q_max_w, bool(wrap))
        cached = _RICH_TEXT_IMG_CACHE.get(cache_key)
        if cached is not None:
            return cached

        scale = 2
        px = max(10, int(round(font_size * scale)))
        f_dir = r"C:\Windows\Fonts"
        f_main = _get_pil_font(os.path.join(f_dir, "segoeui.ttf"), px)
        f_emoji = _get_pil_font(os.path.join(f_dir, "seguiemj.ttf"), px)
        f_sym = _get_pil_font(os.path.join(f_dir, "seguisym.ttf"), px)
        f_math = _get_pil_font(os.path.join(f_dir, "cambria.ttc"), px)

        # Fallback colore RGB
        if len(c_hex) == 6:
            rgb = (int(c_hex[0:2], 16), int(c_hex[2:4], 16), int(c_hex[4:6], 16), 255)
        else:
            rgb = (156, 163, 175, 255)

        def _pick_font(ch):
            cp = ord(ch)
            if _is_math_unicode_cp(cp) and f_math:
                return f_math, False
            if _is_emoji_or_symbol_cp(cp):
                if f_emoji and (cp >= 0x2600 or cp >= 0x1F000):
                    return f_emoji, True
                if f_sym:
                    return f_sym, False
                if f_emoji:
                    return f_emoji, True
            if cp > 0x2500 and f_sym:
                return f_sym, False
            return f_main or f_sym or f_emoji, False

        d_draw = _get_measure_draw()

        def _measure_w(s, fnt):
            if not s or not fnt:
                return 0
            gk = (s, id(fnt))
            w_cached = _GLYPH_W_CACHE.get(gk)
            if w_cached is not None:
                return w_cached
            try:
                adv = d_draw.textlength(s, font=fnt)
                w_val = max(1, int(round(adv)))
            except Exception:
                try:
                    bb = d_draw.textbbox((0, 0), s, font=fnt)
                    w_val = max(1, bb[2] - bb[0])
                except Exception:
                    w_val = max(1, len(s) * (px // 2))
            if len(_GLYPH_W_CACHE) > 2048:
                _GLYPH_W_CACHE.clear()
            _GLYPH_W_CACHE[gk] = w_val
            return w_val

        # Tokenizza gestendo sequenze keycap (es. 6️⃣ = '6' + \ufe0f + \u20e3) e ignorando VS/ZWJ isolati
        tokens = []
        i = 0
        n_txt = len(txt)
        while i < n_txt:
            ch = txt[i]
            if ch in "0123456789#*":
                if i + 2 < n_txt and txt[i + 1] == "\ufe0f" and txt[i + 2] == "\u20e3":
                    tokens.append(("keycap", ch))
                    i += 3
                    continue
                if i + 1 < n_txt and txt[i + 1] == "\u20e3":
                    tokens.append(("keycap", ch))
                    i += 2
                    continue
            if ord(ch) in (0xFE0F, 0xFE0E, 0x200D, 0x20E3):
                i += 1
                continue
            tokens.append(("char", ch))
            i += 1

        limit_w = max(80, int(q_max_w * scale))
        line_h = int(px * 1.45)

        lines = [[]]
        cur_w = 0
        ell_w = _measure_w("…", f_main) if f_main else 12
        keycap_w = int(px * 1.15)

        for kind, val in tokens:
            if kind == "char" and val == "\n":
                lines.append([])
                cur_w = 0
                continue
            if kind == "keycap":
                fnt, is_em, cw = f_main, False, keycap_w + 4
            else:
                fnt, is_em = _pick_font(val)
                cw = _measure_w(val, fnt) + (2 if is_em else 0)
            if not wrap:
                if cur_w + cw + ell_w > limit_w:
                    lines[-1].append(("char", "…", f_main, False, ell_w))
                    cur_w += ell_w
                    break
            else:
                if cur_w + cw > limit_w and lines[-1]:
                    lines.append([])
                    cur_w = 0
            lines[-1].append((kind, val, fnt, is_em, cw))
            cur_w += cw

        # Raggruppa caratteri contigui dello stesso font non-emoji in run unici per kerning/spazi perfetti
        grouped_lines = []
        for ln in lines:
            runs = []
            for kind, val, fnt, is_em, cw in ln:
                if (
                    kind == "char"
                    and not is_em
                    and runs
                    and runs[-1][0] == "char"
                    and not runs[-1][3]
                    and runs[-1][2] is fnt
                ):
                    new_txt = runs[-1][1] + val
                    runs[-1] = ("char", new_txt, fnt, False, _measure_w(new_txt, fnt))
                else:
                    runs.append((kind, val, fnt, is_em, cw))
            grouped_lines.append(runs)

        max_line_w = max((sum(item[4] for item in ln) for ln in grouped_lines), default=20)
        img_w = max(12, min(limit_w + 10, max_line_w + 10))
        img_h = max(line_h + 6, len(grouped_lines) * line_h + 6)
        em_dy = max(3, int(round(px * 0.16)))

        canvas = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        f_key = _get_pil_font(r"C:\Windows\Fonts\segoeuib.ttf", max(8, int(px * 0.78))) or f_main

        for row_i, ln in enumerate(grouped_lines):
            x = 2
            y = row_i * line_h + 2
            for kind, val, fnt, is_em, cw in ln:
                if kind == "keycap":
                    box_sz = int(px * 1.05)
                    by = y + max(0, (line_h - box_sz) // 2 - 2)
                    draw.rounded_rectangle(
                        (x, by, x + box_sz, by + box_sz),
                        radius=max(3, box_sz // 5),
                        fill=(59, 130, 246, 255),
                        outline=(147, 197, 253, 255),
                        width=2,
                    )
                    if f_key:
                        draw.text((x + box_sz / 2.0, by + box_sz / 2.0), val, font=f_key, fill=(255, 255, 255, 255), anchor="mm")
                    x += cw
                    continue
                if not fnt:
                    continue
                try:
                    if is_em:
                        draw.text((x, y + em_dy), val, font=fnt, fill=rgb, embedded_color=True)
                    else:
                        draw.text((x, y), val, font=fnt, fill=rgb)
                except Exception:
                    try:
                        draw.text((x, y + (em_dy if is_em else 0)), val, font=fnt, fill=rgb)
                    except Exception:
                        pass
                x += cw

        out_w = max(6, img_w // scale)
        out_h = max(10, img_h // scale)
        final = canvas.resize((out_w, out_h), Image.Resampling.LANCZOS)
        c_img = ctk.CTkImage(light_image=final, dark_image=final, size=(out_w, out_h))
        if len(_RICH_TEXT_IMG_CACHE) >= 256:
            for old_k in list(_RICH_TEXT_IMG_CACHE.keys())[:64]:
                _RICH_TEXT_IMG_CACHE.pop(old_k, None)
        _RICH_TEXT_IMG_CACHE[cache_key] = c_img
        return c_img
    except Exception:
        return None


def _install_chat_emoji_support(chat_box):
    """Wrappa chat_box.insert per rendere visibili qualsiasi emoji e simbolo Unicode in chat."""
    try:
        chat_box.tag_configure("_twixy_emoji", font=("Segoe UI Emoji", 10))
        chat_box.tag_configure("_twixy_math", font=("Cambria Math", 10))
        orig_insert = chat_box.insert

        def _rich_insert(index, chars, *args):
            if not isinstance(chars, str) or not any(ord(c) >= 0x2000 for c in chars):
                return orig_insert(index, chars, *args)
            base_tags = ()
            if args:
                t0 = args[0]
                base_tags = tuple(t0) if isinstance(t0, (list, tuple)) else (t0,)
            # Spezza in run testo normale vs emoji (incluse sequenze keycap 6️⃣) vs math Unicode
            runs = []
            buf = []
            cur_kind = None
            idx = 0
            n_ch = len(chars)
            while idx < n_ch:
                ch = chars[idx]
                if ch in "0123456789#*" and (
                    (idx + 2 < n_ch and chars[idx + 1] == "\ufe0f" and chars[idx + 2] == "\u20e3")
                    or (idx + 1 < n_ch and chars[idx + 1] == "\u20e3")
                ):
                    seq_len = 3 if (idx + 2 < n_ch and chars[idx + 1] == "\ufe0f") else 2
                    seg_k = chars[idx:idx + seq_len]
                    if cur_kind != "emoji" and buf:
                        runs.append((cur_kind, "".join(buf)))
                        buf = []
                    cur_kind = "emoji"
                    buf.append(seg_k)
                    idx += seq_len
                    continue
                cp = ord(ch)
                if _is_math_unicode_cp(cp):
                    kind = "math"
                elif _is_emoji_or_symbol_cp(cp):
                    kind = "emoji"
                else:
                    kind = "norm"
                if kind != cur_kind and buf:
                    runs.append((cur_kind, "".join(buf)))
                    buf = []
                cur_kind = kind
                buf.append(ch)
                idx += 1
            if buf:
                runs.append((cur_kind, "".join(buf)))

            for kind, seg in runs:
                if kind == "emoji":
                    orig_insert(index, seg, base_tags + ("_twixy_emoji",))
                elif kind == "math":
                    orig_insert(index, seg, base_tags + ("_twixy_math",))
                else:
                    orig_insert(index, seg, base_tags)

        chat_box.insert = _rich_insert
    except Exception:
        pass


def _confirm_external_link(app, url, on_confirm):
    """Finestra modale professionale a tema Twixy prima di aprire qualsiasi link esterno."""
    try:
        win = ctk.CTkToplevel(app)
        win.title("Conferma apertura browser")
        win.configure(fg_color=THEME["bg_page"])
        win.resizable(False, False)
        win.transient(app)
        win.grab_set()
        win.attributes("-topmost", True)

        card = ctk.CTkFrame(
            win, fg_color=THEME["bg_card"], corner_radius=14,
            border_width=1, border_color=THEME["border"]
        )
        card.pack(fill="both", expand=True, padx=14, pady=14)

        ctk.CTkLabel(
            card, text="Apertura collegamento esterno",
            font=ctk.CTkFont("Segoe UI", 15, "bold"), text_color=THEME["text_main"], anchor="w"
        ).pack(fill="x", padx=18, pady=(16, 6))

        msg = (
            f"Questa azione ti reindirizzerà al link:\n{url}\n"
            "per completare l'operazione nel browser.\n\nVuoi continuare?"
        )
        ctk.CTkLabel(
            card, text=msg, font=ctk.CTkFont("Segoe UI", 12),
            text_color=THEME["text_dim"], justify="left", anchor="w", wraplength=400
        ).pack(fill="x", padx=18, pady=(0, 14))

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=18, pady=(0, 16))

        def _do_confirm():
            try:
                win.grab_release()
            except Exception:
                pass
            animate_toplevel_pop_out(
                win, end_dy=-18, duration_ms=135,
                on_done=lambda: (win.destroy() if win.winfo_exists() else None, on_confirm() if on_confirm else None),
            )

        def _do_cancel():
            try:
                win.grab_release()
            except Exception:
                pass
            animate_toplevel_pop_out(win, end_dy=-18, duration_ms=135)

        ctk.CTkButton(
            btn_row, text="Conferma", width=110, height=34, corner_radius=10,
            fg_color=THEME["accent"], hover_color=THEME["accent_hover"], text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 12, "bold"), command=_do_confirm
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            btn_row, text="Annulla", width=96, height=34, corner_radius=10,
            fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_card_hover"],
            text_color=THEME["text_main"], border_width=1, border_color=THEME["border"],
            font=ctk.CTkFont("Segoe UI", 12, "bold"), command=_do_cancel
        ).pack(side="right")

        win.update_idletasks()
        w = max(440, win.winfo_reqwidth())
        h = max(185, win.winfo_reqheight())
        ax = app.winfo_rootx() + max(0, (app.winfo_width() - w) // 2)
        ay = app.winfo_rooty() + max(0, (app.winfo_height() - h) // 2)
        win.geometry(f"{w}x{h}+{ax}+{ay}")
        win.protocol("WM_DELETE_WINDOW", _do_cancel)
        win.bind("<Escape>", lambda _e: _do_cancel())
        animate_toplevel_pop_in(win, start_dy=-24, duration_ms=215)
        win.focus_force()
    except Exception:
        if on_confirm:
            on_confirm()
