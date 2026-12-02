"""Twixy Home Dashboard — Hero Banner, Glass Live Cards (Seguiti & Preferiti), Categorie e VOD da recuperare."""

import concurrent.futures
import io
import math
import os
import threading
import time
import tkinter as tk

import customtkinter as ctk
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

from . import _state
from .cards_follow import (
    _ctk_to_tk_photo,
    _get_canvas_tkfont,
    _rounded_rect_poly,
    _truncate_text_tk,
)
from .theme import (
    THEME,
    _format_viewers_compact,
    _needs_rich_unicode_image,
    _render_unicode_rich_image,
)

_ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_HERO_BANNER_CANDIDATES = (
    os.path.join(_ASSETS_DIR, "hero_banner.png"),
    os.path.join(_ASSETS_DIR, "hero_banner.jpg"),
    os.path.join(_ASSETS_DIR, "hero_banner.jpeg"),
    os.path.join(_ASSETS_DIR, "hero_banner.webp"),
)
_HERO_BANNER_PATH = _HERO_BANNER_CANDIDATES[0]

_HERO_SRC_PIL = None
_HOME_IMG_LOCK = threading.Lock()
_HOME_PIL_CACHE = {}       # url -> (ts_mono, PIL.Image RGBA)
_HOME_PIL_INFLIGHT = set()
_HOME_PIL_WAITERS = {}     # url -> [cb(pil_img)]
_HOME_FETCH_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="twixy_home_img")
_HOME_ICON_CACHE = {}
_HOME_FONT_CACHE = {}

_DEFAULT_QUICK_CATEGORIES = [
    ("Just Chatting", "Quattro chiacchiere"),
    ("Grand Theft Auto V", "GTA V"),
    ("League of Legends", "League of Legends"),
    ("VALORANT", "VALORANT"),
    ("Counter-Strike", "Counter-Strike 2"),
    ("Minecraft", "Minecraft"),
    ("Music", "Musica"),
    ("Sports", "Sport"),
]


def _hex_to_rgb(hx, default=(13, 11, 20)):
    s = str(hx or "").strip().lstrip("#")
    if len(s) != 6:
        return default
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except Exception:
        return default


def _load_pil_font(size_px, bold=False, semibold=False):
    key = (int(size_px), bool(bold), bool(semibold))
    f = _HOME_FONT_CACHE.get(key)
    if f is not None:
        return f
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    candidates = []
    if bold:
        candidates = ["segoeuib.ttf", "seguisb.ttf", "arialbd.ttf", "segoeui.ttf"]
    elif semibold:
        candidates = ["seguisb.ttf", "segoeuib.ttf", "segoeui.ttf", "arial.ttf"]
    else:
        candidates = ["segoeui.ttf", "arial.ttf"]
    for fn in candidates:
        fp = os.path.join(win_fonts, fn)
        if os.path.isfile(fp):
            try:
                f = ImageFont.truetype(fp, int(size_px))
                _HOME_FONT_CACHE[key] = f
                return f
            except Exception:
                pass
    f = ImageFont.load_default()
    _HOME_FONT_CACHE[key] = f
    return f


def _get_hero_source_pil():
    global _HERO_SRC_PIL
    if _HERO_SRC_PIL is not None:
        return _HERO_SRC_PIL
    for path in _HERO_BANNER_CANDIDATES:
        try:
            if os.path.isfile(path):
                _HERO_SRC_PIL = Image.open(path).convert("RGBA")
                return _HERO_SRC_PIL
        except Exception:
            pass
    return None


def _fetch_pil_async(app, url, on_ready, ttl_sec=120.0, fallback_url=""):
    """Fetch & cache a PIL RGBA image off the UI thread; invokes `on_ready(pil_img)` on Tk thread."""
    u = str(url or "").strip()
    fb = str(fallback_url or "").strip()
    if not u or not u.startswith("http"):
        return None
    now_m = time.monotonic()
    with _HOME_IMG_LOCK:
        ent = _HOME_PIL_CACHE.get(u)
        if ent is not None and (now_m - ent[0]) <= ttl_sec:
            return ent[1]
        _HOME_PIL_WAITERS.setdefault(u, []).append(on_ready)
        if u in _HOME_PIL_INFLIGHT:
            return ent[1] if ent is not None else None
        _HOME_PIL_INFLIGHT.add(u)

    def _worker():
        img_out = None
        for cand in ([u, fb] if (fb and fb != u and fb.startswith("http")) else [u]):
            try:
                r = requests.get(cand, timeout=4.5, headers={"User-Agent": "Twixy/2.0"})
                if r.status_code == 200 and r.content:
                    img_out = Image.open(io.BytesIO(r.content)).convert("RGBA")
                    break
            except Exception:
                img_out = None

        def _deliver():
            with _HOME_IMG_LOCK:
                _HOME_PIL_INFLIGHT.discard(u)
                if img_out is not None:
                    if len(_HOME_PIL_CACHE) > 220:
                        oldest = sorted(_HOME_PIL_CACHE.items(), key=lambda kv: kv[1][0])[:80]
                        for ok, _ in oldest:
                            _HOME_PIL_CACHE.pop(ok, None)
                    _HOME_PIL_CACHE[u] = (time.monotonic(), img_out)
                cbs = _HOME_PIL_WAITERS.pop(u, [])
            if img_out is not None:
                for cb in cbs:
                    try:
                        cb(img_out)
                    except Exception:
                        pass

        if getattr(app, "app_running", True):
            try:
                if hasattr(app, "_safe_ui"):
                    app._safe_ui(_deliver)
                else:
                    app.after(0, _deliver)
            except Exception:
                with _HOME_IMG_LOCK:
                    _HOME_PIL_INFLIGHT.discard(u)
                    _HOME_PIL_WAITERS.pop(u, None)

    try:
        _HOME_FETCH_POOL.submit(_worker)
    except Exception:
        with _HOME_IMG_LOCK:
            _HOME_PIL_INFLIGHT.discard(u)
            _HOME_PIL_WAITERS.pop(u, None)
    return None


def _make_circle_avatar_pil(pil_img, size_px, initial_char="", live_ring=False):
    """Creates a crisp anti-aliased circular avatar PIL RGBA Image."""
    sz = max(14, int(size_px))
    s = 2
    sw = sz * s
    if pil_img is not None:
        pw, ph = pil_img.size
        side = min(pw, ph)
        left = max(0, (pw - side) // 2)
        top = max(0, (ph - side) // 2)
        cropped = pil_img.crop((left, top, left + side, top + side)).resize((sw, sw), Image.Resampling.LANCZOS)
    else:
        cropped = Image.new("RGBA", (sw, sw), (54, 42, 98, 255))
        dr = ImageDraw.Draw(cropped)
        ch = (str(initial_char or "?").strip()[:1] or "?").upper()
        fnt = _load_pil_font(int(sw * 0.44), bold=True)
        bb = dr.textbbox((0, 0), ch, font=fnt)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        dr.text(((sw - tw) // 2 - bb[0], (sw - th) // 2 - bb[1]), ch, font=fnt, fill=(240, 236, 255, 255))

    mask = Image.new("L", (sw, sw), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, sw - 1, sw - 1), fill=255)
    out = Image.new("RGBA", (sw, sw), (0, 0, 0, 0))
    out.paste(cropped, (0, 0), mask)
    if live_ring:
        ImageDraw.Draw(out).ellipse((1, 1, sw - 2, sw - 2), outline=(145, 71, 255, 255), width=4)
    else:
        ImageDraw.Draw(out).ellipse((1, 1, sw - 2, sw - 2), outline=(255, 255, 255, 42), width=2)
    return out.resize((sz, sz), Image.Resampling.LANCZOS)


def _make_circle_avatar_photo(pil_img, size_px, initial_char="", live_ring=False):
    """Creates a crisp anti-aliased circular avatar Tk PhotoImage."""
    return ImageTk.PhotoImage(_make_circle_avatar_pil(pil_img, size_px, initial_char=initial_char, live_ring=live_ring))


def _make_circle_avatar_ctk(pil_img, size_px, initial_char="", live_ring=False):
    """Creates a HiDPI CTkImage circular avatar for CTkLabel widgets."""
    sz = max(14, int(size_px))
    im = _make_circle_avatar_pil(pil_img, sz * 2, initial_char=initial_char, live_ring=live_ring)
    return ctk.CTkImage(light_image=im, dark_image=im, size=(sz, sz))


def _draw_vector_heart(draw_rgba, cx, cy, size_px, fill=(232, 121, 249, 255)):
    """Draws a smooth supersampled vector heart directly into a Pillow RGBA image."""
    s = 4
    w = int(size_px * s)
    h = int(size_px * s)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pts = []
    for i in range(64):
        t = (i / 64.0) * 2.0 * math.pi
        hx = 16.0 * (math.sin(t) ** 3)
        hy = -(13.0 * math.cos(t) - 5.0 * math.cos(2 * t) - 2.0 * math.cos(3 * t) - math.cos(4 * t))
        px = (hx / 36.0 + 0.5) * w
        py = (hy / 36.0 + 0.48) * h
        pts.append((px, py))
    d.polygon(pts, fill=fill)
    # Soft glossy highlight top-left lobe
    d.ellipse((int(w * 0.22), int(h * 0.24), int(w * 0.40), int(h * 0.40)), fill=(255, 230, 255, 115))
    small = im.resize((int(size_px), int(size_px)), Image.Resampling.LANCZOS)
    draw_rgba.alpha_composite(small, (int(cx - size_px // 2), int(cy - size_px // 2)))


def _get_section_icon(kind, size=(18, 18), color="#A855F7"):
    key = ("sec", kind, size, color)
    cached = _HOME_ICON_CACHE.get(key)
    if cached is not None:
        return cached
    w, h = size
    s = 4
    iw, ih = w * s, h * s
    im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    rgb = _hex_to_rgb(color, (168, 85, 247))
    fg = rgb + (255,)
    fg_soft = rgb + (185,)

    if kind == "followed":
        d.ellipse((iw * 0.14, ih * 0.14, iw * 0.48, ih * 0.48), fill=fg)
        d.chord((iw * 0.04, ih * 0.48, iw * 0.58, ih * 1.04), start=180, end=360, fill=fg)
        d.ellipse((iw * 0.54, ih * 0.20, iw * 0.84, ih * 0.50), fill=fg_soft)
        d.chord((iw * 0.44, ih * 0.52, iw * 0.96, ih * 1.04), start=180, end=360, fill=fg_soft)
    elif kind in ("star", "star_outline"):
        cx, cy = iw / 2.0, ih / 2.0
        r_out, r_in = iw * 0.44, iw * 0.20
        pts = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            r = r_out if i % 2 == 0 else r_in
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        if kind == "star":
            d.polygon(pts, fill=fg)
        else:
            d.line(pts + [pts[0]], fill=fg, width=max(4, int(s * 1.45)), joint="curve")
    elif kind == "grid":
        gap = iw * 0.10
        cell = (iw - gap * 3) / 2.0
        for r_i in range(2):
            for c_i in range(2):
                x0 = gap + c_i * (cell + gap)
                y0 = gap + r_i * (cell + gap)
                d.rounded_rectangle((x0, y0, x0 + cell, y0 + cell), radius=iw * 0.09, fill=fg if (r_i + c_i) % 2 == 0 else fg_soft)
    elif kind == "clock":
        pad = iw * 0.12
        d.arc((pad, pad, iw - pad, ih - pad), start=35, end=325, fill=fg, width=max(4, s * 2))
        d.polygon([(iw * 0.22, ih * 0.18), (iw * 0.44, ih * 0.14), (iw * 0.34, ih * 0.36)], fill=fg)
        cx, cy = iw * 0.52, ih * 0.52
        d.line([(cx, cy), (cx, cy - ih * 0.22)], fill=fg, width=max(4, int(s * 1.8)))
        d.line([(cx, cy), (cx + iw * 0.18, cy + ih * 0.10)], fill=fg, width=max(4, int(s * 1.8)))
    elif kind == "verified":
        d.ellipse((iw * 0.06, ih * 0.06, iw * 0.94, ih * 0.94), fill=fg)
        d.line(
            [(iw * 0.28, ih * 0.52), (iw * 0.44, ih * 0.68), (iw * 0.74, ih * 0.34)],
            fill=(255, 255, 255, 255), width=max(5, int(s * 2.2)), joint="curve",
        )
    elif kind == "eye":
        d.arc((iw * 0.06, ih * 0.18, iw * 0.94, ih * 0.82), start=200, end=340, fill=fg, width=max(3, int(s * 1.5)))
        d.arc((iw * 0.06, ih * 0.18, iw * 0.94, ih * 0.82), start=20, end=160, fill=fg, width=max(3, int(s * 1.5)))
        d.ellipse((iw * 0.36, ih * 0.36, iw * 0.64, ih * 0.64), fill=fg)
    elif kind == "play_circle":
        d.ellipse((2, 2, iw - 3, ih - 3), fill=fg)
        d.polygon([(iw * 0.40, ih * 0.30), (iw * 0.40, ih * 0.70), (iw * 0.72, ih * 0.50)], fill=(255, 255, 255, 255))

    small = im.resize((w, h), Image.Resampling.LANCZOS)
    if kind in ("verified", "eye", "star", "star_outline"):
        ph = ImageTk.PhotoImage(small)
        _HOME_ICON_CACHE[key] = ph
        return ph
    ctk_img = ctk.CTkImage(light_image=small, dark_image=small, size=(w, h))
    _HOME_ICON_CACHE[key] = ctk_img
    return ctk_img


def _render_hero_photo(width, height, username, is_dark, pip_active=False):
    """Composes the full-bleed hero banner with right-anchored 3D logo, left scrim, bottom fade, and crisp typography."""
    w = max(480, int(width))
    h = max(176, int(height))
    bg_rgb = (13, 11, 20) if is_dark else (245, 246, 248)
    base = Image.new("RGBA", (w, h), bg_rgb + (255,))

    src = _get_hero_source_pil()
    if src is not None:
        sw, sh = src.size
        # True uniform cover-scaling (stesso fattore X e Y -> ZERO stretching orizzontale su qualsiasi larghezza!)
        scale = max(w / float(max(1, sw)), h / float(max(1, sh)))
        nw = max(w, int(round(sw * scale)))
        nh = max(h, int(round(sh * scale)))
        scaled = src.resize((nw, nh), Image.Resampling.LANCZOS)
        # Centra verticalmente e ancora leggermente a destra così il logo 3D resta ben proporzionato a destra
        crop_x = max(0, (nw - w) // 2)
        crop_y = max(0, (nh - h) // 2)
        bg_crop = scaled.crop((crop_x, crop_y, crop_x + w, crop_y + h))
        base.paste(bg_crop, (0, 0))
    else:
        # Fallback atmospheric deep violet gradient if banner image missing
        dr_fb = ImageDraw.Draw(base)
        for y in range(h):
            t = y / float(max(1, h - 1))
            dr_fb.line([(0, y), (w, y)], fill=(int(24 + 28 * (1 - t)), int(14 + 12 * (1 - t)), int(52 + 44 * (1 - t)), 255))

    # 1) Left horizontal scrim for razor-sharp text legibility while leaving the right 3D logo bright
    scrim_w = int(w * 0.56)
    if scrim_w > 10:
        strip = Image.new("RGBA", (w, 1), (0, 0, 0, 0))
        px = strip.load()
        scrim_rgb = (13, 11, 20)
        for x in range(scrim_w):
            u = x / float(scrim_w)
            a = int(round(220 * ((1.0 - u) ** 1.65)))
            px[x, 0] = scrim_rgb + (a,)
        scrim = strip.resize((w, h), Image.Resampling.NEAREST)
        base = Image.alpha_composite(base, scrim)

    # 2) Subtle top dark vignette so header transition feels intentional
    top_strip = Image.new("RGBA", (1, 24), (0, 0, 0, 0))
    tpx = top_strip.load()
    for y in range(24):
        u = y / 23.0
        tpx[0, y] = (13, 11, 20, int(round(88 * (1.0 - u))))
    base.alpha_composite(top_strip.resize((w, 24), Image.Resampling.NEAREST), (0, 0))

    # 3) Bottom vertical dissolve into bg_page so "Seguiti" rests naturally on the fade
    fade_h = min(74, int(h * 0.36))
    fade_strip = Image.new("RGBA", (1, fade_h), (0, 0, 0, 0))
    fpx = fade_strip.load()
    for y in range(fade_h):
        u = y / float(max(1, fade_h - 1))
        a = int(round(255 * (u ** 1.75)))
        fpx[0, y] = bg_rgb + (a,)
    base.alpha_composite(fade_strip.resize((w, fade_h), Image.Resampling.NEAREST), (0, h - fade_h))

    # 4) Crisp Anti-Aliased Hero Typography (left-aligned at x=28, compact vertical rhythm)
    dr = ImageDraw.Draw(base)
    tx = 28
    clean_user = str(username or "").strip()
    if clean_user and clean_user.lower() not in ("accedi", "connesso", "ospite", "modalita ospite"):
        title_txt = f"Bentornato {clean_user}!"
    else:
        title_txt = "Bentornato su Twixy!"

    # Scale headline cleanly on narrower windows so it never collides with the 3D logo or right Mini-PiP
    max_title_w = max(240, min(int(w * 0.52), w - (336 if pip_active else 240)))
    title_sz = 38
    f_title = _load_pil_font(title_sz, bold=True)
    while title_sz > 24 and dr.textlength(title_txt, font=f_title) > max_title_w:
        title_sz -= 2
        f_title = _load_pil_font(title_sz, bold=True)

    f_sub = _load_pil_font(17 if w >= 980 else 15, semibold=False)
    sub_txt = "Pronto a tornare in live?"

    y1 = max(22, int(h * 0.14))
    y2 = y1 + title_sz + 8

    # Soft shadow + crisp white title
    dr.text((tx + 1, y1 + 2), title_txt, font=f_title, fill=(8, 6, 16, 165))
    dr.text((tx, y1), title_txt, font=f_title, fill=(255, 255, 255, 255))

    # Subtitle + glossy vector heart
    dr.text((tx + 1, y2 + 1), sub_txt, font=f_sub, fill=(8, 6, 16, 150))
    dr.text((tx, y2), sub_txt, font=f_sub, fill=(228, 224, 248, 245))
    sub_w = int(round(dr.textlength(sub_txt, font=f_sub)))
    _draw_vector_heart(base, tx + sub_w + 15, y2 + 11, size_px=16, fill=(216, 118, 255, 255))

    return ImageTk.PhotoImage(base.convert("RGB"))


def _compose_glass_live_card_bg(w, h, thumb_pil, is_dark, hovered=False, radius=12, glass_h=104):
    """Composes a full-card thumbnail with a real blurred frosted-glass bottom panel (`glass_h` px) and 1px border."""
    cw = max(120, int(w))
    ch = max(120, int(h))
    gh = min(ch - 30, max(60, int(glass_h)))
    gy = ch - gh
    rad = max(4, int(radius))

    # 1) Cover-fit base image (stream preview or rich fallback gradient)
    if thumb_pil is not None:
        sw, sh = thumb_pil.size
        scale = max(cw / float(max(1, sw)), ch / float(max(1, sh)))
        nw = max(cw, int(round(sw * scale)))
        nh = max(ch, int(round(sh * scale)))
        resized = thumb_pil.resize((nw, nh), Image.Resampling.LANCZOS)
        left = max(0, (nw - cw) // 2)
        top = max(0, (nh - ch) // 2)
        card = resized.crop((left, top, left + cw, top + ch)).convert("RGBA")
    else:
        card = Image.new("RGBA", (cw, ch), (24, 20, 40, 255))
        dr_fb = ImageDraw.Draw(card)
        for y in range(ch):
            t = y / float(max(1, ch - 1))
            r_c = int(42 - 18 * t) if is_dark else int(218 - 18 * t)
            g_c = int(28 - 12 * t) if is_dark else int(214 - 16 * t)
            b_c = int(76 - 26 * t) if is_dark else int(238 - 14 * t)
            dr_fb.line([(0, y), (cw, y)], fill=(r_c, g_c, b_c, 255))

    # Subtle top vignette so top badges (LIVE + viewers) are always ultra legible
    top_v = Image.new("RGBA", (1, 44), (0, 0, 0, 0))
    tvpx = top_v.load()
    for y in range(44):
        u = y / 43.0
        tvpx[0, y] = (10, 8, 18, int(round(115 * (1.0 - u))))
    card.alpha_composite(top_v.resize((cw, 44), Image.Resampling.NEAREST), (0, 0))

    # 2) Frosted-glass bottom panel (`y = gy..ch`)
    bottom_slice = card.crop((0, gy, cw, ch))
    blurred = bottom_slice.filter(ImageFilter.GaussianBlur(radius=11))
    tint_rgba = (16, 14, 27, 206) if is_dark else (248, 248, 253, 218)
    tint_layer = Image.new("RGBA", (cw, gh), tint_rgba)
    glass = Image.alpha_composite(blurred, tint_layer)
    # Subtle glass top highlight edge (1px)
    g_dr = ImageDraw.Draw(glass)
    sheen = (255, 255, 255, 34) if is_dark else (145, 71, 255, 42)
    g_dr.line([(0, 0), (cw - 1, 0)], fill=sheen, width=1)
    card.paste(glass, (0, gy))

    # 3) Rounded corners mask (2x supersampled anti-aliasing)
    s = 2
    mask = Image.new("L", (cw * s, ch * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw * s - 1, ch * s - 1), radius=rad * s, fill=255)
    mask = mask.resize((cw, ch), Image.Resampling.LANCZOS)

    outer_rgb = (13, 11, 20) if is_dark else (245, 246, 248)
    out = Image.new("RGBA", (cw, ch), outer_rgb + (255,))
    out.paste(card, (0, 0), mask)

    # 4) Crisp 1px outer border (violet accent on hover)
    bdr_im = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    bdr_col = (145, 71, 255, 235) if hovered else ((255, 255, 255, 30) if is_dark else (180, 188, 206, 210))
    ImageDraw.Draw(bdr_im).rounded_rectangle(
        (1, 1, cw * s - 2, ch * s - 2),
        radius=rad * s,
        outline=bdr_col,
        width=3 if hovered else 2,
    )
    out = Image.alpha_composite(out, bdr_im.resize((cw, ch), Image.Resampling.LANCZOS))
    return ImageTk.PhotoImage(out.convert("RGB"))


def _notify_home_star_updaters(app, login_low, is_fav):
    """Aggiorna sul posto tutte le stelline Preferiti già renderizzate per `login_low` senza flash."""
    try:
        if hasattr(app, "_sync_info_fav_btn_state"):
            app._sync_info_fav_btn_state()
    except Exception:
        pass
    reg = getattr(app, "_home_star_updaters", None)
    if not isinstance(reg, dict):
        return
    cbs = reg.get(login_low)
    if not cbs:
        return
    alive = []
    for fn in list(cbs):
        try:
            if fn(bool(is_fav)) is not False:
                alive.append(fn)
        except Exception:
            pass
    if alive:
        reg[login_low] = alive
    else:
        reg.pop(login_low, None)


def _toggle_home_card_favorite(app, item):
    """Aggiunge o rimuove subito uno streamer dai Preferiti, aggiornando sul posto la stellina e la lista Preferiti."""
    login_low = str((item or {}).get("login") or "").strip().lower()
    if not login_low:
        return False
    cfg = getattr(app, "config_data", None)
    if not isinstance(cfg, dict):
        cfg = {}
        app.config_data = cfg
    raw_favs = list(cfg.get("favorites") or [])
    fav_lows = [str(f).strip().lower() for f in raw_favs if str(f).strip()]
    was_fav = login_low in fav_lows

    if was_fav:
        cfg["favorites"] = [f for f in raw_favs if str(f).strip().lower() != login_low]
        is_now_fav = False
        cur_fd = list(getattr(app, "fav_data", None) or [])
        app.fav_data = [c for c in cur_fd if not (isinstance(c, dict) and str(c.get("login") or "").strip().lower() == login_low)]
    else:
        cfg["favorites"] = raw_favs + [login_low]
        is_now_fav = True
        cur_fd = list(getattr(app, "fav_data", None) or [])
        if not any(isinstance(c, dict) and str(c.get("login") or "").strip().lower() == login_low for c in cur_fd):
            new_entry = dict(item)
            new_entry["login"] = login_low
            cur_fd.append(new_entry)
            app.fav_data = cur_fd

    try:
        if hasattr(app, "save_config"):
            app.save_config()
    except Exception:
        pass
    try:
        from .cloud_sync import schedule_cloud_sync
        schedule_cloud_sync(app, immediate=False)
    except Exception:
        pass

    # Aggiorna subito sul posto tutte le stelline visibili (Seguiti, Preferiti, Sfoglia)
    _notify_home_star_updaters(app, login_low, is_now_fav)

    # Aggiorna subito la sezione Preferiti della Home (senza ricostruire Seguiti!)
    try:
        if getattr(app, "_center_scene", "") == "home":
            refresh_home_dashboard(app, force=False)
    except Exception:
        pass

    # Aggiorna la sidebar sinistra se attualmente mostra il tab Preferiti
    try:
        if hasattr(app, "nav_var") and app.nav_var.get() == "Preferiti" and not getattr(app, "is_multiview", False):
            if hasattr(app, "_render_channel_cards_locked"):
                app._render_channel_cards_locked(list(getattr(app, "fav_data", None) or []), is_fav_tab=True)
    except Exception:
        pass
    return is_now_fav


def _build_live_glass_card(app, parent, item, card_w, is_favorite_row=False, sc=1.0):
    """Creates a single 178px high-craft Glass Live Card with clickable in-place Favorite Star."""
    is_dark = str(ctk.get_appearance_mode()).strip().lower() != "light"
    cw = max(200, int(card_w))
    ch = 178
    glass_h = 96
    gy = ch - glass_h  # 82px preview visible on top

    login = str(item.get("login") or "").strip().lower()
    disp = str(item.get("display_name") or login or "Streamer").strip()
    is_live = bool(item.get("is_live", False))
    viewers = item.get("viewers") or 0
    title = str(item.get("title") or ("In diretta su Twitch" if is_live else "Offline • Apri archivio VOD")).strip()
    game = str(item.get("game") or ("Just Chatting" if is_live else "Offline")).strip()
    tags = [str(t).strip() for t in (item.get("tags") or []) if str(t).strip()]
    is_verified = bool(item.get("is_verified", False))
    avatar_url = str(item.get("avatar_url") or "").strip()
    thumb_url = str(item.get("thumbnail_url") or "").strip()
    if is_live and not thumb_url and login:
        thumb_url = f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{login}-440x248.jpg"
    elif not is_live and not thumb_url:
        thumb_url = avatar_url

    fav_set = {str(f).strip().lower() for f in ((getattr(app, "config_data", None) or {}).get("favorites") or []) if str(f).strip()}
    init_is_fav = bool(is_favorite_row or (login in fav_set))

    outer_hex = _state.tk_color(THEME["bg_page"])
    text_main = "#FFFFFF" if is_dark else "#111827"
    text_title = "#E6E5F5" if is_dark else "#1E293B"
    text_cat = "#A2A0BE" if is_dark else "#64748B"
    tag_bg = "#27243A" if is_dark else "#E5E7F2"
    tag_fg = "#CBC9E2" if is_dark else "#475569"
    kebab_fg = "#B5B3CE" if is_dark else "#475569"
    kebab_hov_bg = "#2D2944" if is_dark else "#DCE0EE"
    live_red = THEME["live_red"]

    f_badge = _get_canvas_tkfont("hc_badge", "Segoe UI", 10, "bold")
    f_vw = _get_canvas_tkfont("hc_vw", "Segoe UI Semibold", 11, "bold")
    f_name = _get_canvas_tkfont("hc_name", "Segoe UI", 13, "bold")
    f_title = _get_canvas_tkfont("hc_title", "Segoe UI Semibold", 11, "normal")
    f_cat = _get_canvas_tkfont("hc_cat", "Segoe UI", 11, "normal")
    f_tag = _get_canvas_tkfont("hc_tag", "Segoe UI", 10, "normal")

    cnv = tk.Canvas(
        parent, width=cw, height=ch, bg=outer_hex,
        highlightthickness=0, bd=0, relief="flat", cursor="hand2",
    )

    state = {
        "thumb_pil": None,
        "av_pil": None,
        "bg_idle": None,
        "bg_hov": None,
        "av_photo": None,
        "title_rich_photo": None,
        "hovered": False,
        "kebab_hov": False,
        "star_hov": False,
        "is_fav": init_is_fav,
        "star_box": (7, 6, 33, 32),
        "kebab_box": (cw - 34, ch - 32, cw - 8, ch - 6),
    }

    bg_id = cnv.create_image(0, 0, anchor="nw")

    # --- Top Preview Overlays (8px from edges): Stellina Preferiti cliccabile + badge LIVE/OFFLINE + Spettatori ---
    bx = 9
    by = 8
    star_pill_bg_idle = "#151324" if is_dark else "#FFFFFF"
    star_pill_bg_hov = "#2A2346" if is_dark else "#F1EEFF"
    star_pill_bd_idle = "#3B3459" if is_dark else "#CBD5E1"
    star_pill_bd_fav = "#D9A412" if is_dark else "#CA8A04"
    star_pill_bd_hov = "#9147FF"

    star_ph_filled = _get_section_icon("star", size=(12, 12), color="#FACC15")
    star_ph_outline = _get_section_icon("star_outline", size=(12, 12), color="#E2E0F5" if is_dark else "#475569")
    star_ph_hov = _get_section_icon("star_outline", size=(12, 12), color="#FACC15")

    state["star_box"] = (bx - 2, by - 2, bx + 23, by + 23)
    star_pill_id = _draw_pill(
        cnv, bx, by, bx + 21, by + 21, 6,
        star_pill_bg_idle,
        outline=star_pill_bd_fav if init_is_fav else star_pill_bd_idle,
    )
    star_img_id = cnv.create_image(
        bx + 10.5, by + 10.5,
        image=star_ph_filled if init_is_fav else star_ph_outline,
        anchor="center",
    )
    bx += 21 + 5

    if is_live:
        _draw_pill(cnv, bx, by, bx + 40, by + 19, 4, live_red)
        cnv.create_text(bx + 20, by + 9, text="LIVE", font=f_badge, fill="#FFFFFF", anchor="center")
        v_txt = _format_viewers_compact(viewers)
        vw_tw = f_vw.measure(v_txt)
        pill_w = vw_tw + 28
        px1 = cw - 9
        px0 = px1 - pill_w
        _draw_pill(cnv, px0, by, px1, by + 20, 10, "#12101F")
        eye_ph = _get_section_icon("eye", size=(12, 12), color="#F2F1FA")
        cnv.create_image(px0 + 12, by + 10, image=eye_ph, anchor="center")
        cnv.create_text(px1 - 8, by + 10, text=v_txt, font=f_vw, fill="#FFFFFF", anchor="e")
    else:
        _draw_pill(cnv, bx, by, bx + 54, by + 19, 4, "#242136")
        cnv.create_text(bx + 27, by + 9, text="OFFLINE", font=_get_canvas_tkfont("hc_off", "Segoe UI", 9, "bold"), fill="#B4B2CC", anchor="center")

    # --- Bottom Glass Info Panel (y = 68..160) ---
    av_sz = 36
    av_x = 10
    av_y = gy + 9
    av_id = cnv.create_image(av_x, av_y, anchor="nw")
    state["av_photo"] = _make_circle_avatar_photo(None, av_sz, initial_char=disp, live_ring=is_live)
    cnv.itemconfigure(av_id, image=state["av_photo"])

    col_x = av_x + av_sz + 9
    right_pad = 10
    avail_text_w = max(80, cw - col_x - right_pad)

    # Line 1: Channel name (13px Bold) + Verified badge (13px)
    name_max_w = avail_text_w - (17 if is_verified else 0)
    disp_trunc = _truncate_text_tk(f_name, disp, name_max_w)
    y_name = gy + 15
    cnv.create_text(col_x, y_name, text=disp_trunc, font=f_name, fill=text_main, anchor="w")
    if is_verified:
        nw_px = f_name.measure(disp_trunc)
        ver_ph = _get_section_icon("verified", size=(13, 13), color=THEME["accent"])
        cnv.create_image(col_x + nw_px + 10, y_name, image=ver_ph, anchor="center")

    # Line 2: Live title (single line, truncated with "…", emoji-aware)
    y_title = gy + 33
    if _needs_rich_unicode_image(title):
        r_img = _render_unicode_rich_image(title, font_size=11, color=text_title, max_width=avail_text_w, wrap=False)
        r_ph = _ctk_to_tk_photo(r_img, 1.0) if r_img is not None else None
        if r_ph is not None:
            state["title_rich_photo"] = r_ph
            cnv.create_image(col_x, y_title - 8, image=r_ph, anchor="nw")
        else:
            cnv.create_text(col_x, y_title, text=_truncate_text_tk(f_title, title, avail_text_w), font=f_title, fill=text_title, anchor="w")
    else:
        cnv.create_text(col_x, y_title, text=_truncate_text_tk(f_title, title, avail_text_w), font=f_title, fill=text_title, anchor="w")

    # Line 3: Category (regular 11px, secondary tone)
    y_cat = gy + 49
    cnv.create_text(col_x, y_cat, text=_truncate_text_tk(f_cat, game, avail_text_w), font=f_cat, fill=text_cat, anchor="w")

    # Line 4: Tag chips (h=19px, 10px, padx=7px, gap=5px; ONLY chips fitting strictly before cw - 34)
    tag_y0 = ch - 25
    tag_y1 = tag_y0 + 19
    tag_cy = (tag_y0 + tag_y1) // 2
    tx = col_x
    max_tag_right = cw - 36
    for tg in tags:
        tw = f_tag.measure(tg) + 14
        if tx + tw > max_tag_right:
            break
        _draw_pill(cnv, tx, tag_y0, tx + tw, tag_y1, 9, tag_bg)
        cnv.create_text(tx + tw // 2, tag_cy, text=tg, font=f_tag, fill=tag_fg, anchor="center")
        tx += tw + 5

    # Always-visible vertical Kebab (⋮) centered on tags row
    kx1 = cw - 7
    kx0 = kx1 - 26
    ky0 = tag_cy - 13
    ky1 = tag_cy + 13
    state["kebab_box"] = (kx0, ky0, kx1, ky1)
    kebab_bg_id = cnv.create_polygon(
        _rounded_rect_poly(kx0, ky0, kx1, ky1, 7),
        smooth=True, splinesteps=10, fill="", outline="",
    )
    kcx = (kx0 + kx1) // 2
    kdots = []
    for dy in (-4.5, 0, 4.5):
        kdots.append(cnv.create_oval(kcx - 1.4, tag_cy + dy - 1.4, kcx + 1.4, tag_cy + dy + 1.4, fill=kebab_fg, outline=""))

    def _sync_star_visual():
        if not cnv.winfo_exists():
            return False
        is_f = bool(state["is_fav"])
        hov_s = bool(state["star_hov"])
        cnv.itemconfigure(
            star_pill_id,
            fill=star_pill_bg_hov if hov_s else star_pill_bg_idle,
            outline=star_pill_bd_hov if hov_s else (star_pill_bd_fav if is_f else star_pill_bd_idle),
        )
        cnv.itemconfigure(
            star_img_id,
            image=star_ph_filled if is_f else (star_ph_hov if hov_s else star_ph_outline),
        )
        return True

    def _apply_external_fav(new_fav):
        if not cnv.winfo_exists():
            return False
        state["is_fav"] = bool(new_fav)
        return _sync_star_visual()

    if login:
        reg = getattr(app, "_home_star_updaters", None)
        if not isinstance(reg, dict):
            reg = {}
            app._home_star_updaters = reg
        reg.setdefault(login, []).append(_apply_external_fav)

    def _rebuild_bg():
        if not cnv.winfo_exists():
            return
        state["bg_idle"] = _compose_glass_live_card_bg(cw, ch, state["thumb_pil"], is_dark, hovered=False, radius=12, glass_h=glass_h)
        state["bg_hov"] = None
        cnv.itemconfigure(bg_id, image=state["bg_idle"])

    def _sync_hover():
        if not cnv.winfo_exists():
            return
        if state["hovered"]:
            if state["bg_hov"] is None:
                state["bg_hov"] = _compose_glass_live_card_bg(cw, ch, state["thumb_pil"], is_dark, hovered=True, radius=12, glass_h=glass_h)
            cnv.itemconfigure(bg_id, image=state["bg_hov"])
        else:
            cnv.itemconfigure(bg_id, image=state["bg_idle"])
        cnv.itemconfigure(kebab_bg_id, fill=kebab_hov_bg if state["kebab_hov"] else "")
        dot_c = "#FFFFFF" if state["kebab_hov"] else kebab_fg
        for did in kdots:
            cnv.itemconfigure(did, fill=dot_c)
        _sync_star_visual()

    _rebuild_bg()

    # Async fetch thumbnail & avatar
    if thumb_url:
        def _on_thumb(pil_im):
            if cnv.winfo_exists():
                state["thumb_pil"] = pil_im
                _rebuild_bg()
                if state["hovered"]:
                    _sync_hover()
        cached_t = _fetch_pil_async(app, thumb_url, _on_thumb, ttl_sec=90.0)
        if cached_t is not None:
            state["thumb_pil"] = cached_t
            _rebuild_bg()

    if avatar_url:
        def _on_av(pil_im):
            if cnv.winfo_exists():
                state["av_pil"] = pil_im
                state["av_photo"] = _make_circle_avatar_photo(pil_im, av_sz, initial_char=disp, live_ring=is_live)
                cnv.itemconfigure(av_id, image=state["av_photo"])
        cached_a = _fetch_pil_async(app, avatar_url, _on_av, ttl_sec=900.0)
        if cached_a is not None:
            _on_av(cached_a)

    def _in_kebab(x, y):
        x0, y0, x1, y1 = state["kebab_box"]
        return x0 <= x <= x1 and y0 <= y <= y1

    def _in_star(x, y):
        x0, y0, x1, y1 = state["star_box"]
        return x0 <= x <= x1 and y0 <= y <= y1

    def _on_enter(ev):
        state["hovered"] = True
        state["kebab_hov"] = _in_kebab(ev.x, ev.y)
        state["star_hov"] = _in_star(ev.x, ev.y)
        _sync_hover()

    def _on_motion(ev):
        kh = _in_kebab(ev.x, ev.y)
        sh = _in_star(ev.x, ev.y)
        if not state["hovered"] or kh != state["kebab_hov"] or sh != state["star_hov"]:
            state["hovered"] = True
            state["kebab_hov"] = kh
            state["star_hov"] = sh
            _sync_hover()

    def _on_leave(_ev):
        state["hovered"] = False
        state["kebab_hov"] = False
        state["star_hov"] = False
        _sync_hover()

    def _on_click(ev):
        if time.monotonic() < float(getattr(app, "_sidebar_toggle_guard_until", 0.0) or 0.0):
            return
        if _in_star(ev.x, ev.y):
            _toggle_home_card_favorite(app, item)
            return
        if _in_kebab(ev.x, ev.y):
            if hasattr(app, "_open_redesign_card_dots_menu"):
                app._open_redesign_card_dots_menu((ev.x_root, ev.y_root), item)
            return
        if is_live:
            app.start_live_stream(login, item)
        else:
            app.fetch_vods_for_channel(login)

    cnv.bind("<Enter>", _on_enter, add="+")
    cnv.bind("<Motion>", _on_motion, add="+")
    cnv.bind("<Leave>", _on_leave, add="+")
    cnv.bind("<Button-1>", _on_click, add="+")
    cnv.bind("<Button-3>", lambda ev: app._open_redesign_card_dots_menu((ev.x_root, ev.y_root), item) if hasattr(app, "_open_redesign_card_dots_menu") else None, add="+")
    cnv._twixy_star_box = state["star_box"]
    cnv._twixy_toggle_fav = lambda: _toggle_home_card_favorite(app, item)
    return cnv


def _draw_pill(cnv, x0, y0, x1, y1, r, fill, outline="", width=1):
    pts = _rounded_rect_poly(float(x0), float(y0), float(x1), float(y1), float(r))
    return cnv.create_polygon(
        pts, smooth=True, splinesteps=10,
        fill=fill,
        outline=outline if outline else fill,
        width=width if outline else 0,
    )


def _compose_rounded_thumb_ctk(pil_img, w, h, radius=8, progress_ratio=None, duration_txt=""):
    """Renders a HiDPI CTkImage 16:9 rounded thumbnail with optional duration pill and bottom progress bar."""
    cw, ch = max(20, int(w)), max(20, int(h))
    if pil_img is not None:
        sw, sh = pil_img.size
        scale = max(cw / float(max(1, sw)), ch / float(max(1, sh)))
        nw, nh = max(cw, int(round(sw * scale))), max(ch, int(round(sh * scale)))
        res = pil_img.resize((nw, nh), Image.Resampling.LANCZOS)
        left, top = max(0, (nw - cw) // 2), max(0, (nh - ch) // 2)
        base = res.crop((left, top, left + cw, top + ch)).convert("RGBA")
    else:
        base = Image.new("RGBA", (cw, ch), (28, 23, 46, 255))
        d = ImageDraw.Draw(base)
        for y in range(ch):
            t = y / float(max(1, ch - 1))
            d.line([(0, y), (cw, y)], fill=(int(48 - 18 * t), int(30 - 12 * t), int(84 - 28 * t), 255))

    dr = ImageDraw.Draw(base)
    if duration_txt:
        f_d = _load_pil_font(11, semibold=True)
        tw = int(round(dr.textlength(duration_txt, font=f_d)))
        pw, ph = tw + 10, 18
        px0, py0 = cw - pw - 6, 6
        dr.rounded_rectangle((px0, py0, px0 + pw, py0 + ph), radius=4, fill=(10, 9, 18, 210))
        dr.text((px0 + 5, py0 + 2), duration_txt, font=f_d, fill=(255, 255, 255, 255))

    if progress_ratio is not None and progress_ratio > 0.0:
        bar_h = 4
        dr.rectangle((0, ch - bar_h, cw, ch), fill=(0, 0, 0, 145))
        fill_w = max(4, min(cw, int(round(cw * max(0.0, min(1.0, float(progress_ratio)))))))
        dr.rectangle((0, ch - bar_h, fill_w, ch), fill=(145, 71, 255, 255))

    s = 2
    mask = Image.new("L", (cw * s, ch * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw * s - 1, ch * s - 1), radius=radius * s, fill=255)
    mask = mask.resize((cw, ch), Image.Resampling.LANCZOS)
    out = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    return ctk.CTkImage(light_image=out, dark_image=out, size=(cw, ch))


def is_player_active_for_home_pip(app):
    """True se c'e' una live o un VOD realmente attivo che puo' essere mostrato nel Mini-PiP bloccato del banner Home."""
    if getattr(app, "is_multiview", False) or getattr(app, "is_pip", False) or getattr(app, "is_fullscreen", False) or getattr(app, "is_gaming_mode", False):
        return False
    cur_ch = str(getattr(app, "current_channel", "") or "").strip()
    if not cur_ch:
        return False
    mp = getattr(app, "mpv_proc", None)
    if mp is not None:
        try:
            if mp.poll() is None:
                return True
        except Exception:
            pass
    vp = getattr(app, "vlc_player", None)
    if vp is not None and int(getattr(app, "_play_url_seq", 0) or 0) > 0:
        try:
            if vp.get_media() is not None:
                return True
        except Exception:
            return True
    return False


def _get_active_stream_display_name(app):
    s_info = getattr(app, "current_stream_info", None) or {}
    disp = str(s_info.get("display_name") or getattr(app, "current_channel", "") or "").strip()
    if not disp:
        return "Live"
    return disp if len(disp) <= 22 else (disp[:21].rstrip() + "…")


def _build_home_pip_play_icon(size=(11, 11)):
    """Triangolo Play bianco vettoriale nitido (evita il glifo squadrato Unicode ▶ di Segoe UI)."""
    key = ("home_pip_play", size)
    cached = _HOME_ICON_CACHE.get(key)
    if cached is not None:
        return cached
    w, h = size
    s = 4
    iw, ih = w * s, h * s
    im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.polygon(
        [(int(iw * 0.16), int(ih * 0.10)), (int(iw * 0.16), int(ih * 0.90)), (int(iw * 0.90), int(ih * 0.50))],
        fill=(255, 255, 255, 255),
    )
    small = im.resize((w, h), Image.Resampling.LANCZOS)
    img = ctk.CTkImage(light_image=small, dark_image=small, size=(w, h))
    _HOME_ICON_CACHE[key] = img
    return img


def _ensure_home_pip_bar(app):
    """Crea (una volta sola) la barra con il pulsante 'Torna a {Streamer}' + chiudi '✕' sotto il Mini-PiP nel banner."""
    bar = getattr(app, "_home_pip_bar", None)
    if bar is not None:
        try:
            if bar.winfo_exists():
                return bar
        except Exception:
            pass

    cs = getattr(app, "center_stage", None)
    if cs is None or not cs.winfo_exists():
        return None

    bar = ctk.CTkFrame(cs, fg_color=("#FFFFFF", "#151226"), height=30, corner_radius=8, border_width=1, border_color=THEME["border_hover"])
    bar.pack_propagate(False)

    def _return_to_player():
        try:
            from .saved_vods import close_saved_vods_overlay
            close_saved_vods_overlay(app, restore_pip=False)
        except Exception:
            pass
        try:
            app._set_center_stage_scene("video")
        except Exception:
            pass

    def _stop_pip_stream():
        try:
            hide_home_hero_pip(app, restore_pack=False)
            if hasattr(app, "_stop_all_engines"):
                app._stop_all_engines()
            app.current_channel = ""
            app.is_playing_vod = False
            app.current_vod_id = ""
            if hasattr(app, "_sync_header_active_stream_pill"):
                app._sync_header_active_stream_pill()
            refresh_home_dashboard(app, force=False)
        except Exception:
            pass

    play_ico = _build_home_pip_play_icon(size=(10, 10))
    ret_btn = ctk.CTkButton(
        bar,
        text=" Torna alla live",
        image=play_ico,
        compound="left",
        height=24,
        corner_radius=6,
        fg_color=THEME["accent"],
        hover_color=THEME["accent_hover"],
        text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=_return_to_player,
    )
    ret_btn.pack(side="left", fill="both", expand=True, padx=(3, 3), pady=3)

    stop_btn = ctk.CTkButton(
        bar,
        text="✕",
        width=24,
        height=24,
        corner_radius=6,
        fg_color=THEME["bg_btn_sec"],
        hover_color="#DC2626",
        text_color=THEME["text_dim"],
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=_stop_pip_stream,
    )
    stop_btn.pack(side="right", padx=(0, 3), pady=3)
    if hasattr(app, "_bind_tooltip"):
        app._bind_tooltip(stop_btn, "Chiudi la riproduzione in corso")

    app._home_pip_bar = bar
    app._home_pip_ret_btn = ret_btn
    app._home_pip_stop_btn = stop_btn
    return bar


def hide_home_hero_pip(app, restore_pack=False):
    """Nasconde il Mini-PiP bloccato nel banner Home e ripristina lo stile normale di video_stage."""
    was_active = bool(getattr(app, "_home_hero_pip_active", False))
    app._home_hero_pip_active = False
    app._home_pip_styled_vs = False
    app._home_pip_last_geom = None
    app._home_pip_last_size = None
    bar = getattr(app, "_home_pip_bar", None)
    if bar is not None:
        try:
            if bar.winfo_exists() and bar.winfo_manager():
                bar.place_forget()
        except Exception:
            pass
    vs = getattr(app, "video_stage", None)
    if vs is not None:
        try:
            if vs.winfo_exists():
                if vs.winfo_manager() == "place":
                    vs.place_forget()
                if was_active:
                    vs.configure(border_width=1, border_color=THEME["border"], corner_radius=12)
                if restore_pack and not vs.winfo_manager():
                    vs.pack(side="top", fill="both", expand=True, pady=(10, 2))
        except Exception:
            pass
    if was_active and restore_pack:
        try:
            app._last_video_canvas_sig = None
            app._layout_video_canvas(force=True)
        except Exception:
            pass


def sync_home_hero_pip(app):
    """Posiziona e blocca `video_stage` + il tasto 'Torna a {Streamer}' nella parte destra del banner Hero."""
    if getattr(app, "_center_scene", "") != "home" or not is_player_active_for_home_pip(app):
        hide_home_hero_pip(app, restore_pack=False)
        return False

    cs = getattr(app, "center_stage", None)
    vs = getattr(app, "video_stage", None)
    sc = getattr(app, "_home_scroll_cnv", None)
    if cs is None or vs is None or sc is None:
        return False
    try:
        if not (cs.winfo_exists() and vs.winfo_exists() and sc.winfo_exists()):
            return False
    except Exception:
        return False

    # Se l'overlay "VOD Salvati / da recuperare" è aperto sopra center_stage, NON mostrare né sollevare il Mini-PiP!
    ov_vod = getattr(app, "_saved_vods_overlay", None)
    ov_open = bool(getattr(app, "_saved_vods_overlay_open", False))
    if not ov_open and ov_vod is not None:
        try:
            ov_open = bool(ov_vod.winfo_exists() and ov_vod.winfo_manager())
        except Exception:
            ov_open = False
    if ov_open:
        app._home_pip_last_geom = None
        try:
            if vs.winfo_manager() == "place":
                vs.place_forget()
            bar_cur = getattr(app, "_home_pip_bar", None)
            if bar_cur is not None and bar_cur.winfo_exists() and bar_cur.winfo_manager():
                bar_cur.place_forget()
        except Exception:
            pass
        return False

    # Assicurati che dentro video_stage nel Mini-PiP ci sia SOLO video_canvas (nessun overlay/VOD residuo!)
    try:
        vc = getattr(app, "video_canvas", None)
        bg_cnv = getattr(vs, "_canvas", None)
        for ch_w in list(vs.winfo_children()):
            if ch_w is vc or ch_w is bg_cnv:
                continue
            mgr = ch_w.winfo_manager()
            if mgr == "place":
                ch_w.place_forget()
            elif mgr == "pack":
                ch_w.pack_forget()
            elif mgr == "grid":
                ch_w.grid_forget()
    except Exception:
        pass

    bar = _ensure_home_pip_bar(app)
    if bar is None:
        return False

    cw = int(sc.winfo_width() or 0)
    if cw < 520:
        cw = max(720, int(cs.winfo_width() or 1000) - 12)

    # Calcola l'offset verticale esatto del banner Hero in base allo scroll corrente
    scroll_y = 0
    try:
        sr = sc.cget("scrollregion")
        tot_h = 0.0
        if sr:
            parts = str(sr).split()
            if len(parts) >= 4:
                tot_h = max(0.0, float(parts[3]) - float(parts[1]))
        if tot_h <= 1.0:
            bb = sc.bbox("all")
            if bb and len(bb) >= 4:
                tot_h = max(0.0, float(bb[3]) - float(bb[1]))
        top_f = float((sc.yview() or (0.0, 1.0))[0])
        scroll_y = int(round(top_f * tot_h))
    except Exception:
        scroll_y = 0

    # Dimensioni Mini-PiP 16:9 (bloccato nella parte destra del banner 206px) + pulsante sotto (sempre dentro il banner!)
    # 10px top + 155px video + 5px gap + 30px bar = 200px <= 206px
    pip_w = 276 if cw >= 980 else max(216, int(cw * 0.30))
    pip_h = int(round(pip_w * 9.0 / 16.0))
    if pip_h > 155:
        pip_h = 155
        pip_w = int(round(pip_h * 16.0 / 9.0))
    bar_h = 30
    gap_y = 5

    pip_x = max(320, cw - pip_w - 26)
    pip_y = 10 - scroll_y
    bar_y = pip_y + pip_h + gap_y

    app._home_hero_pip_active = True

    # Aggiorna il testo del pulsante "Torna a {DisplayName}"
    disp_name = _get_active_stream_display_name(app)
    ret_btn = getattr(app, "_home_pip_ret_btn", None)
    if ret_btn is not None and ret_btn.winfo_exists():
        want_txt = f" Torna a {disp_name}"
        if getattr(app, "_home_pip_last_btn_txt", None) != want_txt:
            app._home_pip_last_btn_txt = want_txt
            ret_btn.configure(text=want_txt)

    # Se il banner Hero è completamente scrollato fuori dallo schermo in alto, nascondi il PiP senza interrompere il player
    if bar_y + bar_h <= 2:
        app._home_pip_last_geom = None
        try:
            if vs.winfo_manager():
                vs.place_forget()
            if bar.winfo_manager():
                bar.place_forget()
        except Exception:
            pass
        return True

    # Stile cornice viola nitida sul Mini-PiP bloccato
    try:
        if vs.winfo_manager() == "pack":
            vs.pack_forget()
        if getattr(app, "_home_pip_styled_vs", False) is not True:
            vs.configure(border_width=2, border_color=THEME["accent"], corner_radius=10)
            app._home_pip_styled_vs = True
    except Exception:
        pass

    # Fast-path durante lo scroll: se cambia solo Y (non larghezza/altezza), sposta solo X/Y senza resize né WM_SIZE!
    geom = (pip_x, pip_y, pip_w, pip_h, bar_y)
    need_mount = (vs.winfo_manager() != "place" or bar.winfo_manager() != "place")
    size_key = (pip_w, pip_h, bar_h)
    need_resize = need_mount or (getattr(app, "_home_pip_last_size", None) != size_key)
    if getattr(app, "_home_pip_last_geom", None) != geom or need_mount:
        app._home_pip_last_geom = geom
        try:
            if need_resize:
                app._home_pip_last_size = size_key
                scale = max(0.5, float(vs._get_widget_scaling()) if hasattr(vs, "_get_widget_scaling") else 1.0)
                vs.configure(width=int(round(pip_w / scale)), height=int(round(pip_h / scale)))
                tk.Frame.place(vs, anchor="nw", x=pip_x, y=pip_y, width=pip_w, height=pip_h)
                vs.lift()
                bar.configure(width=int(round(pip_w / scale)), height=int(round(bar_h / scale)))
                tk.Frame.place(bar, anchor="nw", x=pip_x, y=bar_y, width=pip_w, height=bar_h)
                bar.lift()
                vs.update_idletasks()
                app._last_video_canvas_sig = None
                app._layout_video_canvas(force=True)
            else:
                tk.Frame.place_configure(vs, x=pip_x, y=pip_y)
                tk.Frame.place_configure(bar, x=pip_x, y=bar_y)
        except Exception:
            pass
    return True


def build_home_dashboard(app):
    """Builds `app.home_frame` inside `app.center_stage` (full-bleed hero + Seguiti + Preferiti + Categorie + VOD)."""
    if getattr(app, "home_frame", None) is not None:
        try:
            if app.home_frame.winfo_exists():
                return app.home_frame
        except Exception:
            pass

    app._home_state = {
        "followed_offset": 0,
        "followed_expanded": False,
        "fav_offset": 0,
        "fav_expanded": False,
        "last_render_w": 0,
        "refresh_job": None,
        "resize_job": None,
        "hero_photo": None,
        "hero_img_id": None,
        "hero_w": 0,
        "hero_hits": [],
        "sigs": {},
    }

    home_frame = ctk.CTkFrame(app.center_stage, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    app.home_frame = home_frame

    bg_hex = _state.tk_color(THEME["bg_page"])
    scroll_cnv = tk.Canvas(home_frame, bg=bg_hex, highlightthickness=0, bd=0, relief="flat", yscrollincrement=1)
    scroll_cnv.pack(side="left", fill="both", expand=True)

    def _on_sb_yview(*args):
        try:
            scroll_cnv.yview(*args)
            if getattr(app, "_home_hero_pip_active", False):
                sync_home_hero_pip(app)
        except Exception:
            pass

    sb = ctk.CTkScrollbar(
        home_frame,
        orientation="vertical",
        command=_on_sb_yview,
        width=9,
        fg_color=THEME["bg_page"],
        button_color=THEME["border_hover"],
        button_hover_color=THEME["accent"],
    )
    sb.pack(side="right", fill="y", padx=(0, 2), pady=4)

    def _on_cnv_yscroll(first, last):
        try:
            sb.set(first, last)
            if getattr(app, "_home_hero_pip_active", False):
                sync_home_hero_pip(app)
        except Exception:
            pass

    scroll_cnv.configure(yscrollcommand=_on_cnv_yscroll)

    inner = ctk.CTkFrame(scroll_cnv, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    win_id = scroll_cnv.create_window((0, 0), window=inner, anchor="nw")

    app._home_scroll_cnv = scroll_cnv
    app._home_scrollbar = sb
    app._home_inner = inner
    app._home_win_id = win_id

    # --- Hero Canvas (Full-bleed top, h=206px compatto per far entrare tutta la dashboard senza scroll!) ---
    hero_cnv = tk.Canvas(inner, height=206, bg=bg_hex, highlightthickness=0, bd=0, relief="flat")
    hero_cnv.pack(side="top", fill="x")
    app._home_hero_cnv = hero_cnv

    def _hide_hero_tooltip():
        tw = getattr(app, "_home_hero_tip_win", None)
        app._home_hero_tip_win = None
        app._home_hero_tip_txt = ""
        if tw is not None:
            try:
                if tw.winfo_exists():
                    tw.destroy()
            except Exception:
                pass

    def _show_hero_tooltip(txt, rx, ry):
        if not txt:
            _hide_hero_tooltip()
            return
        cur_w = getattr(app, "_home_hero_tip_win", None)
        if cur_w is not None:
            try:
                if cur_w.winfo_exists() and getattr(app, "_home_hero_tip_txt", "") == txt:
                    cur_w.geometry(f"+{int(rx)}+{int(ry)}")
                    return
            except Exception:
                pass
        _hide_hero_tooltip()
        try:
            is_l = str(ctk.get_appearance_mode()).strip().lower() == "light"
            tw = tk.Toplevel(app)
            tw.withdraw()
            tw.overrideredirect(True)
            tw.attributes("-topmost", True)
            tw._deactivate_windows_window_header_manipulation = True
            bg_c = "#FFFFFF" if is_l else "#18142C"
            bd_c = "#C4B5FD" if is_l else "#4C3585"
            fg_c = "#1E1B4B" if is_l else "#F3F0FF"
            tw.configure(bg=bd_c)
            fr = tk.Frame(tw, bg=bg_c, padx=9, pady=5)
            fr.pack(padx=1, pady=1)
            tk.Label(fr, text=txt, bg=bg_c, fg=fg_c, font=("Segoe UI", 9, "bold")).pack()
            tw.update_idletasks()
            tw.geometry(f"+{int(rx)}+{int(ry)}")
            tw.deiconify()
            app._home_hero_tip_win = tw
            app._home_hero_tip_txt = txt
        except Exception:
            pass

    def _on_hero_click(ev):
        _hide_hero_tooltip()
        for entry in list(app._home_state.get("hero_hits") or []):
            x0, y0, x1, y1, fn = entry[:5]
            if x0 <= ev.x <= x1 and y0 <= ev.y <= y1:
                try:
                    fn()
                except Exception:
                    pass
                return

    def _on_hero_motion(ev):
        hit_entry = None
        for entry in (app._home_state.get("hero_hits") or []):
            x0, y0, x1, y1 = entry[:4]
            if x0 <= ev.x <= x1 and y0 <= ev.y <= y1:
                hit_entry = entry
                break
        try:
            hero_cnv.configure(cursor="hand2" if hit_entry is not None else "")
        except Exception:
            pass
        tip_txt = hit_entry[5] if (hit_entry is not None and len(hit_entry) >= 6 and hit_entry[5]) else ""
        if tip_txt:
            rx = int(hero_cnv.winfo_rootx() or 0) + int(hit_entry[0])
            ry = int(hero_cnv.winfo_rooty() or 0) + int(hit_entry[3]) + 6
            _show_hero_tooltip(tip_txt, rx, ry)
        else:
            _hide_hero_tooltip()

    hero_cnv.bind("<Button-1>", _on_hero_click, add="+")
    hero_cnv.bind("<Motion>", _on_hero_motion, add="+")
    hero_cnv.bind("<Leave>", lambda _e: _hide_hero_tooltip(), add="+")

    # Content body container with 26px horizontal padding & tight 12px vertical rhythm
    body = ctk.CTkFrame(inner, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    body.pack(side="top", fill="x", padx=26, pady=(0, 12))
    app._home_body = body

    app._home_sec_followed = ctk.CTkFrame(body, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    app._home_sec_followed.pack(side="top", fill="x", pady=(0, 12))

    app._home_sec_favs = ctk.CTkFrame(body, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    app._home_sec_favs.pack(side="top", fill="x", pady=(0, 12))

    app._home_sec_cats = ctk.CTkFrame(body, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    app._home_sec_cats.pack(side="top", fill="x", pady=(0, 12))

    app._home_sec_vods = ctk.CTkFrame(body, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    app._home_sec_vods.pack(side="top", fill="x", pady=(0, 4))

    def _sync_scrollregion(_e=None):
        try:
            if scroll_cnv.winfo_exists():
                scroll_cnv.configure(scrollregion=scroll_cnv.bbox("all"))
        except Exception:
            pass

    inner.bind("<Configure>", _sync_scrollregion, add="+")

    def _on_canvas_cfg(ev):
        nw = max(320, int(getattr(ev, "width", 0) or 0))
        try:
            scroll_cnv.itemconfigure(win_id, width=nw)
        except Exception:
            pass
        if getattr(app, "_home_hero_pip_active", False):
            sync_home_hero_pip(app)
        st = app._home_state
        mg_st = getattr(app, "_win32_max_wndproc_state", None)
        if getattr(app, "_resize_freeze_active", False) or (isinstance(mg_st, dict) and mg_st.get("frozen")):
            return
        if abs(nw - int(st.get("last_render_w") or 0)) >= 14:
            if st.get("resize_job") is not None:
                try:
                    app.after_cancel(st["resize_job"])
                except Exception:
                    pass
            st["resize_job"] = app.after(55, lambda: refresh_home_dashboard(app, force=False))

    scroll_cnv.bind("<Configure>", _on_canvas_cfg, add="+")

    # 60fps silky smooth scroll when pointer is anywhere over home_frame (syncs Hero Mini-PiP in lockstep!)
    def _on_home_wheel(ev):
        try:
            if getattr(app, "_center_scene", "") != "home" or not scroll_cnv.winfo_viewable():
                return
            from .anim import smooth_scroll_canvas
            return smooth_scroll_canvas(
                scroll_cnv, ev, step_px=130.0,
                on_scroll=lambda: sync_home_hero_pip(app) if getattr(app, "_home_hero_pip_active", False) else None,
            )
        except Exception:
            pass

    app._home_wheel_handler = _on_home_wheel
    return home_frame


def _render_hero_section(app, width_px):
    hero_cnv = getattr(app, "_home_hero_cnv", None)
    if hero_cnv is None or not hero_cnv.winfo_exists():
        return
    is_dark = str(ctk.get_appearance_mode()).strip().lower() != "light"
    bg_hex = _state.tk_color(THEME["bg_page"])
    w = max(500, int(width_px))
    h = 206
    hero_cnv.configure(bg=bg_hex, height=h)

    cfg = getattr(app, "config_data", None) or {}
    is_logged = bool(cfg.get("oauth_token"))
    uname = str(cfg.get("username") or "").strip() if is_logged else ""
    has_pip = is_player_active_for_home_pip(app)

    photo = _render_hero_photo(w, h, uname, is_dark, pip_active=has_pip)
    app._home_state["hero_photo"] = photo
    app._home_state["hero_w"] = w
    hero_cnv.delete("all")
    hero_cnv.create_image(0, 0, anchor="nw", image=photo)

    # Interactive subtle status pills bar right under "Pronto a tornare in live?"
    hits = []
    px = 28
    py = 122
    ph_h = 26
    f_pill = _get_canvas_tkfont("hero_pill", "Segoe UI Semibold", 11, "bold")
    pill_bg = "#1B182C" if is_dark else "#FFFFFF"
    pill_bdr = "#352F52" if is_dark else "#D7D9E8"
    pill_fg = "#E6E4F5" if is_dark else "#1E293B"
    max_pill_right = (w - 318) if has_pip else (w - 30)

    def _add_pill(label_txt, dot_col=None, on_click=None, accent_fill=False, tooltip=None):
        nonlocal px
        tw = f_pill.measure(label_txt)
        extra_l = 14 if dot_col else 0
        pw = tw + 22 + extra_l
        if px + pw > max_pill_right:
            return
        bg_c = THEME["accent"] if accent_fill else pill_bg
        bd_c = THEME["accent_hover"] if accent_fill else pill_bdr
        fg_c = "#FFFFFF" if accent_fill else pill_fg
        _draw_pill(hero_cnv, px, py, px + pw, py + ph_h, 14, bg_c, outline=bd_c)
        tx = px + 11
        if dot_col:
            hero_cnv.create_oval(tx, py + ph_h // 2 - 3.5, tx + 7, py + ph_h // 2 + 3.5, fill=dot_col, outline="")
            tx += 12
        hero_cnv.create_text(tx, py + ph_h // 2, text=label_txt, font=f_pill, fill=fg_c, anchor="w")
        if callable(on_click):
            hits.append((px, py, px + pw, py + ph_h, on_click, str(tooltip or "")))
        px += pw + 8

    live_followed = [c for c in (getattr(app, "followed_data", None) or []) if c.get("is_live")]
    if is_logged:
        cnt_f = len(live_followed)
        _add_pill(
            f"{cnt_f} seguiti in live" if cnt_f else "Nessun seguito in live",
            dot_col=THEME["live_red"] if cnt_f else "#64748B",
            on_click=lambda: app.refresh_all_lists() if hasattr(app, "refresh_all_lists") else None,
        )
    else:
        _add_pill(
            "Accedi con Twitch",
            dot_col=THEME["accent"],
            on_click=lambda: app.open_inapp_menu(tab="Account"),
            accent_fill=True,
        )

    # Se il Mini-PiP e' attivo nella parte destra del banner, il bottone dedicato "Torna a {canale}" e' gia' sotto al video
    has_pip = is_player_active_for_home_pip(app)
    if not has_pip:
        cur_ch = str(getattr(app, "current_channel", "") or "").strip()
        if cur_ch and getattr(app, "is_playing_vod", False):
            _add_pill(
                f"▶ Torna a {cur_ch}",
                on_click=lambda: app._set_center_stage_scene("video"),
                accent_fill=True,
            )

    # TDM Drops Miner status pill (1-click opens Drops tab!)
    miner = getattr(app, "_tdm_miner", None)
    if miner is not None and getattr(miner, "watching_channel", None) is not None:
        wch = miner.watching_channel
        drop = getattr(miner, "_active_drop", None)
        pct_s = f" • {int(round(drop.progress * 100))}%" if (drop and getattr(drop, "required_minutes", 0)) else ""
        _add_pill(
            f"Drops: {wch.name}{pct_s}",
            dot_col="#22C55E",
            on_click=lambda: app.open_inapp_menu(tab="Drop"),
        )
    elif is_logged:
        _add_pill(
            "Twitch Drops",
            dot_col="#A855F7",
            on_click=lambda: app.open_inapp_menu(tab="Drop"),
        )

    # Turbo 0-Delay status pill (sincronizzato live con Impostazioni + hover "Apri impostazioni per modificare...")
    t_lvl = int(getattr(_state, "ACTIVE_TURBO_LEVEL", 0) or 0)
    t_lbl = "Turbo: Off" if t_lvl == 0 else (f"Turbo: Lv.{t_lvl}")
    _add_pill(
        t_lbl,
        dot_col="#FACC15" if t_lvl >= 1 else "#64748B",
        on_click=lambda: app.open_inapp_menu(tab="Impostazioni"),
        tooltip="Apri impostazioni per modificare...",
    )

    app._home_state["hero_hits"] = hits


def _build_section_header(parent, icon_kind, title_text, count_val=None, action_text="Mostra tutti →", on_action=None, extra_btn=None):
    bg_hex = _state.tk_color(THEME["bg_page"])
    hdr = ctk.CTkFrame(parent, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    hdr.pack(side="top", fill="x", pady=(0, 6))

    ico = _get_section_icon(icon_kind, size=(17, 17), color="#A855F7")
    if isinstance(ico, ctk.CTkImage):
        ctk.CTkLabel(hdr, text="", image=ico, fg_color="transparent").pack(side="left", padx=(0, 7))
    elif ico is not None:
        il = tk.Label(hdr, image=ico, bg=bg_hex, bd=0)
        il._ico_ref = ico
        il.pack(side="left", padx=(0, 7))

    ctk.CTkLabel(
        hdr, text=title_text, font=ctk.CTkFont("Segoe UI", 15, "bold"),
        text_color=THEME["text_main"], fg_color="transparent",
    ).pack(side="left")

    if count_val is not None:
        ctk.CTkLabel(
            hdr, text=str(count_val),
            font=ctk.CTkFont("Segoe UI", 10, "bold"),
            text_color=("#5B21B6", "#DDD6FE"),
            fg_color=("#EDE9FE", "#2A2146"),
            corner_radius=9, width=24, height=18, padx=6,
        ).pack(side="left", padx=(8, 0))

    if callable(on_action) and action_text:
        act_lbl = ctk.CTkLabel(
            hdr, text=action_text,
            font=ctk.CTkFont("Segoe UI Semibold", 12),
            text_color=THEME["text_purple"], fg_color="transparent", cursor="hand2",
        )
        act_lbl.pack(side="right")
        act_lbl.bind("<Button-1>", lambda _e: on_action(), add="+")
        act_lbl.bind("<Enter>", lambda _e: act_lbl.configure(text_color=THEME["accent_hover"]), add="+")
        act_lbl.bind("<Leave>", lambda _e: act_lbl.configure(text_color=THEME["text_purple"]), add="+")

    if extra_btn is not None:
        eb_txt, eb_fn = extra_btn
        eb = ctk.CTkButton(
            hdr, text=eb_txt, height=24, width=82, corner_radius=7,
            fg_color=THEME["bg_btn_sec"], hover_color=THEME["bg_btn_sec_alt"],
            text_color=THEME["text_main"], font=ctk.CTkFont("Segoe UI Semibold", 11),
            command=eb_fn,
        )
        eb.pack(side="right", padx=(0, 12))
    return hdr


def _render_cards_carousel_section(app, container, items, avail_w, section_key, is_favorite_row=False):
    for ch in list(container.winfo_children()):
        try:
            ch.destroy()
        except Exception:
            pass

    bg_hex = _state.tk_color(THEME["bg_page"])
    st = app._home_state
    off_key = f"{section_key}_offset"
    exp_key = f"{section_key}_expanded"
    expanded = bool(st.get(exp_key, False))

    gap = 16
    # Fit 5 cards on standard desktop (>=1180px), gracefully 4 or 3 on smaller windows
    if avail_w >= 1160:
        cols = 5
    elif avail_w >= 900:
        cols = 4
    elif avail_w >= 660:
        cols = 3
    else:
        cols = 2
    card_w = max(210, int((avail_w - gap * (cols - 1)) // cols))

    def _toggle_expand():
        st[exp_key] = not bool(st.get(exp_key, False))
        st[off_key] = 0
        refresh_home_dashboard(app, force=True)

    icon_k = "star" if is_favorite_row else "followed"
    title_t = "Preferiti" if is_favorite_row else "Seguiti"
    act_t = "Mostra meno ↑" if expanded else ("Mostra tutti →" if len(items) > cols else "")
    extra_b = ("+ Aggiungi", app.prompt_add_favorite) if is_favorite_row else None
    _build_section_header(
        container,
        icon_k,
        title_t,
        count_val=len(items) if (not is_favorite_row or len(items) > 0) else None,
        action_text=act_t,
        on_action=_toggle_expand if act_t else None,
        extra_btn=extra_b,
    )

    if not items:
        is_logged = bool((getattr(app, "config_data", None) or {}).get("oauth_token"))
        empty_box = ctk.CTkFrame(
            container, fg_color=THEME["bg_card"], corner_radius=12,
            border_width=1, border_color=THEME["border"], height=72,
        )
        empty_box.pack(side="top", fill="x")
        empty_box.pack_propagate(False)
        if not is_favorite_row and not is_logged:
            msg = "Accedi con Twitch per vedere subito i tuoi canali seguiti in diretta."
            btn_t, btn_fn = "Accedi", lambda: app.open_inapp_menu(tab="Account")
        elif is_favorite_row:
            msg = "Nessun preferito salvato. Aggiungi i tuoi streamer preferiti per trovarli subito qui."
            btn_t, btn_fn = "+ Aggiungi Preferito", app.prompt_add_favorite
        else:
            msg = "Nessuno dei canali che segui è attualmente in diretta."
            btn_t, btn_fn = "Sfoglia Categorie", lambda: app._open_categories_mode(filter_tag="Tutte")
        ctk.CTkLabel(
            empty_box, text=msg, font=ctk.CTkFont("Segoe UI", 12),
            text_color=THEME["text_dim"], fg_color="transparent",
        ).pack(side="left", padx=18)
        ctk.CTkButton(
            empty_box, text=btn_t, height=30, corner_radius=8,
            fg_color=THEME["accent"], hover_color=THEME["accent_hover"],
            text_color="#FFFFFF", font=ctk.CTkFont("Segoe UI Semibold", 12),
            command=btn_fn,
        ).pack(side="right", padx=16)
        return

    if expanded:
        # Multi-row grid (5 per row)
        grid_wrap = ctk.CTkFrame(container, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
        grid_wrap.pack(side="top", fill="x")
        for idx, it in enumerate(items[:25]):
            r_i, c_i = divmod(idx, cols)
            card = _build_live_glass_card(app, grid_wrap, it, card_w, is_favorite_row=is_favorite_row)
            card.grid(row=r_i, column=c_i, padx=(0, gap if c_i < cols - 1 else 0), pady=(0, gap), sticky="w")
        return

    # Single-row smooth animated horizontal carousel (attivo automaticamente con >= 6 streamer o > cols)
    row_host = ctk.CTkFrame(container, fg_color=THEME["bg_page"], height=178, corner_radius=0, border_width=0)
    row_host.pack(side="top", fill="x")
    row_host.pack_propagate(False)

    carousel_items = items[:25]
    need_carousel = (len(carousel_items) >= 6) or (len(carousel_items) > cols)

    if not need_carousel:
        st[f"{section_key}_scroll_x"] = 0.0
        for idx, it in enumerate(carousel_items):
            card = _build_live_glass_card(app, row_host, it, card_w, is_favorite_row=is_favorite_row)
            card.pack(side="left", padx=(0, gap if idx < len(carousel_items) - 1 else 0))
        return

    slot_stride = card_w + gap
    total_w = len(carousel_items) * card_w + max(0, len(carousel_items) - 1) * gap
    view_w = max(card_w, int(avail_w))
    max_x = max(0.0, float(total_w - view_w))

    h_cnv = tk.Canvas(
        row_host,
        height=178,
        bg=bg_hex,
        highlightthickness=0,
        bd=0,
        relief="flat",
        xscrollincrement=1,
    )
    h_cnv.pack(side="left", fill="both", expand=True)

    track = tk.Frame(h_cnv, bg=bg_hex, bd=0, highlightthickness=0, height=178)
    h_cnv.create_window((0, 0), window=track, anchor="nw")

    for idx, it in enumerate(carousel_items):
        card = _build_live_glass_card(app, track, it, card_w, is_favorite_row=is_favorite_row)
        card.pack(side="left", padx=(0, gap if idx < len(carousel_items) - 1 else 0))

    h_cnv.configure(scrollregion=(0, 0, total_w, 178))

    scroll_key = f"{section_key}_scroll_x"
    init_x = max(0.0, min(max_x, float(st.get(scroll_key, 0.0) or 0.0)))
    st[scroll_key] = init_x
    if total_w > 0:
        h_cnv.xview_moveto(init_x / float(total_w))

    c_anim = {"curr": init_x, "target": init_x, "job": None, "last_t": 0.0, "max_x": max_x, "total_w": float(total_w)}

    lbtn = ctk.CTkButton(
        row_host, text="‹", width=36, height=36, corner_radius=18,
        fg_color=("#FFFFFF", "#1D1930"), hover_color=THEME["accent"],
        text_color=THEME["text_main"], border_width=1, border_color=THEME["border_hover"],
        font=ctk.CTkFont("Segoe UI", 20, "bold"),
    )
    rbtn = ctk.CTkButton(
        row_host, text="›", width=36, height=36, corner_radius=18,
        fg_color=("#FFFFFF", "#1D1930"), hover_color=THEME["accent"],
        text_color=THEME["text_main"], border_width=1, border_color=THEME["border_hover"],
        font=ctk.CTkFont("Segoe UI", 20, "bold"),
    )

    def _get_live_max_x():
        vw = int(h_cnv.winfo_width() or 0)
        if vw < 120:
            vw = view_w
        mx = max(0.0, float(total_w - vw))
        c_anim["max_x"] = mx
        return mx

    def _sync_chevrons():
        try:
            if not row_host.winfo_exists():
                return
            mx = _get_live_max_x()
            cur_x = float(c_anim["curr"])
            if cur_x > 3.0:
                if not lbtn.winfo_manager():
                    lbtn.place(relx=0.0, rely=0.5, anchor="w", x=4)
                lbtn.lift()
            else:
                if lbtn.winfo_manager():
                    lbtn.place_forget()
            if cur_x < mx - 3.0:
                if not rbtn.winfo_manager():
                    rbtn.place(relx=1.0, rely=0.5, anchor="e", x=-4)
                rbtn.lift()
            else:
                if rbtn.winfo_manager():
                    rbtn.place_forget()
        except Exception:
            pass

    def _slide_to(target_px):
        from .anim import ensure_high_res_timer
        mx = _get_live_max_x()
        c_anim["target"] = max(0.0, min(mx, float(target_px)))
        if c_anim["job"] is not None:
            return
        ensure_high_res_timer()
        c_anim["last_t"] = time.perf_counter()

        def _step():
            c_anim["job"] = None
            try:
                if not h_cnv.winfo_exists():
                    return
                mx_now = _get_live_max_x()
                tgt = max(0.0, min(mx_now, float(c_anim["target"])))
                c_anim["target"] = tgt
                now_t = time.perf_counter()
                dt = max(0.004, min(0.045, now_t - float(c_anim["last_t"] or now_t)))
                c_anim["last_t"] = now_t

                curr = float(c_anim["curr"])
                diff = tgt - curr
                if abs(diff) <= 0.65:
                    c_anim["curr"] = tgt
                    st[scroll_key] = tgt
                    if total_w > 0:
                        h_cnv.xview_moveto(tgt / float(total_w))
                    _sync_chevrons()
                    return

                # Decelerazione esponenziale morbida a ~90-100fps
                alpha = 1.0 - math.exp(-dt * 12.5)
                nxt = max(0.0, min(mx_now, curr + diff * alpha))
                c_anim["curr"] = nxt
                st[scroll_key] = nxt
                if total_w > 0:
                    h_cnv.xview_moveto(nxt / float(total_w))
                _sync_chevrons()
                c_anim["job"] = h_cnv.after(10, _step)
            except Exception:
                c_anim["job"] = None

        try:
            c_anim["job"] = h_cnv.after(1, _step)
        except Exception:
            c_anim["job"] = None

    # Passo di scorrimento morbido allineato alle card (~3 card per click su desktop da 5 colonne)
    page_step = max(1, cols - 2) * slot_stride

    def _prev():
        base = float(c_anim["target"])
        # Allinea al multiplo di card precedente
        snapped = math.floor((base - 4.0) / float(slot_stride)) * float(slot_stride)
        target = min(snapped, base - page_step) if (base - snapped) < slot_stride * 0.4 else max(0.0, base - page_step)
        target = round(max(0.0, target) / float(slot_stride)) * float(slot_stride)
        _slide_to(target)

    def _next():
        mx = _get_live_max_x()
        base = float(c_anim["target"])
        target = min(mx, base + page_step)
        if target < mx - slot_stride * 0.35:
            target = round(target / float(slot_stride)) * float(slot_stride)
        else:
            target = mx
        _slide_to(target)

    lbtn.configure(command=_prev)
    rbtn.configure(command=_next)

    # Supporto Shift+Rotellina direttamente sul carosello per scorrimento laterale fluido
    def _on_carousel_shift_wheel(ev):
        delta_raw = getattr(ev, "delta", 0)
        if delta_raw:
            notches = -float(delta_raw) / 120.0
        else:
            num = getattr(ev, "num", 0)
            notches = -1.0 if num == 4 else (1.0 if num == 5 else 0.0)
        if abs(notches) < 1e-4:
            return "break"
        _slide_to(float(c_anim["target"]) + notches * float(card_w * 0.85))
        return "break"

    row_host._twixy_h_carousel_wheel = _on_carousel_shift_wheel
    row_host._twixy_carousel_next = _next
    row_host._twixy_carousel_prev = _prev
    row_host._twixy_carousel_cnv = h_cnv
    row_host._twixy_carousel_state = c_anim

    h_cnv.bind("<Configure>", lambda _e: _sync_chevrons(), add="+")
    _sync_chevrons()


def _upgrade_category_art_url(raw_url):
    """Porta le copertine Twitch boxArtURL ad alta risoluzione (285x380) per card grandi e nitide."""
    u = str(raw_url or "").strip()
    if not u:
        return ""
    u = u.replace("%{width}", "285").replace("%{height}", "380").replace("{width}", "285").replace("{height}", "380")
    import re as _re
    u = _re.sub(r"-\d+x\d+(?=\.(?:jpg|jpeg|png|webp)(?:\?|$))", "-285x380", u, flags=_re.IGNORECASE)
    return u


def _wrap_cat_title_lines(dr, text, font, max_w, max_lines=2):
    """Spezza il nome categoria su 1-2 righe pulite (es. 'Just / Chatting', 'League of / Legends')."""
    words = str(text or "").strip().split()
    if not words:
        return [""]
    lines = []
    cur = words[0]
    for w_tok in words[1:]:
        cand = cur + " " + w_tok
        if dr.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            lines.append(cur)
            cur = w_tok
            if len(lines) >= max_lines - 1:
                break
    rest_idx = sum(len(ln.split()) for ln in lines)
    if rest_idx < len(words):
        rem = " ".join(words[rest_idx:])
        while len(rem) > 2 and dr.textlength(rem, font=font) > max_w:
            rem = rem[:-2].rstrip() + "…"
        lines.append(rem)
    return lines[:max_lines]


def _compose_category_artwork_tile(w, h, art_pil, title_txt, is_dark, hovered=False, radius=12):
    """Card categoria grande full-bleed con copertina ad alta risoluzione, sfumatura scura in basso e titolo bold bianco."""
    cw, ch = max(80, int(w)), max(64, int(h))
    rad = max(6, int(radius))

    if art_pil is not None:
        sw, sh = art_pil.size
        scale = max(cw / float(max(1, sw)), ch / float(max(1, sh)))
        nw, nh = max(cw, int(round(sw * scale))), max(ch, int(round(sh * scale)))
        resized = art_pil.resize((nw, nh), Image.Resampling.LANCZOS)
        left = max(0, (nw - cw) // 2)
        # Focus leggermente verso l'alto-centro così i loghi/personaggi delle box-art non vengono tagliati
        top = max(0, int((nh - ch) * 0.28))
        card = resized.crop((left, top, left + cw, top + ch)).convert("RGBA")
    else:
        card = Image.new("RGBA", (cw, ch), (28, 22, 52, 255))
        d_fb = ImageDraw.Draw(card)
        for y in range(ch):
            t = y / float(max(1, ch - 1))
            d_fb.line([(0, y), (cw, y)], fill=(int(64 - 36 * t), int(34 - 18 * t), int(124 - 62 * t), 255))

    # Sfumatura scura dal centro verso il basso + leggero angolo basso-sinistra per massima leggibilità del titolo bianco
    scrim_h = int(ch * 0.72)
    scrim_strip = Image.new("RGBA", (1, scrim_h), (0, 0, 0, 0))
    spx = scrim_strip.load()
    for y in range(scrim_h):
        u = y / float(max(1, scrim_h - 1))
        a = int(round(230 * (u ** 1.45)))
        spx[0, y] = (10, 8, 18, a)
    card.alpha_composite(scrim_strip.resize((cw, scrim_h), Image.Resampling.NEAREST), (0, ch - scrim_h))

    # Titolo categoria bold bianco in basso a sinistra (1-2 righe nitide)
    dr = ImageDraw.Draw(card)
    f_cat = _load_pil_font(13 if cw >= 135 else 12, bold=True)
    pad_x = 10
    lines = _wrap_cat_title_lines(dr, title_txt, f_cat, max(50, cw - pad_x * 2), max_lines=2)
    line_h = 16 if cw >= 135 else 14
    y_start = ch - 9 - len(lines) * line_h
    for li, ln in enumerate(lines):
        ly = y_start + li * line_h
        dr.text((pad_x + 1, ly + 1), ln, font=f_cat, fill=(0, 0, 0, 210))
        dr.text((pad_x, ly), ln, font=f_cat, fill=(255, 255, 255, 255))

    # Maschera angoli arrotondati supersampled 2x
    s = 2
    mask = Image.new("L", (cw * s, ch * s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw * s - 1, ch * s - 1), radius=rad * s, fill=255)
    mask = mask.resize((cw, ch), Image.Resampling.LANCZOS)

    outer_rgb = (13, 11, 20) if is_dark else (245, 246, 248)
    out = Image.new("RGBA", (cw, ch), outer_rgb + (255,))
    out.paste(card, (0, 0), mask)

    # Bordo 1px elegante (viola acceso in hover)
    bdr_im = Image.new("RGBA", (cw * s, ch * s), (0, 0, 0, 0))
    bdr_col = (145, 71, 255, 245) if hovered else ((255, 255, 255, 52) if is_dark else (148, 163, 184, 200))
    ImageDraw.Draw(bdr_im).rounded_rectangle(
        (1, 1, cw * s - 2, ch * s - 2),
        radius=rad * s,
        outline=bdr_col,
        width=4 if hovered else 2,
    )
    out = Image.alpha_composite(out, bdr_im.resize((cw, ch), Image.Resampling.LANCZOS))
    return ImageTk.PhotoImage(out.convert("RGB"))


def _render_categories_section(app, container, avail_w):
    for ch in list(container.winfo_children()):
        try:
            ch.destroy()
        except Exception:
            pass

    is_dark = str(ctk.get_appearance_mode()).strip().lower() != "light"
    bg_hex = _state.tk_color(THEME["bg_page"])
    _build_section_header(
        container, "grid", "Categorie",
        action_text="Mostra tutti →",
        on_action=lambda: app._open_categories_mode(filter_tag="Tutte", initial_tab="Categorie"),
    )

    raw_cats = list(getattr(app, "_categories_data", None) or [])
    if raw_cats:
        cats = [
            {
                "name": str(c.get("name") or c.get("display_name") or ""),
                "display_name": str(c.get("display_name") or c.get("name") or ""),
                "raw_url": str(c.get("avatar_url") or c.get("box_art_url") or ""),
                "avatar_url": _upgrade_category_art_url(c.get("avatar_url") or c.get("box_art_url") or ""),
            }
            for c in raw_cats[:8]
            if (c.get("name") or c.get("display_name"))
        ]
    else:
        cats = [{"name": n, "display_name": d, "raw_url": "", "avatar_url": ""} for n, d in _DEFAULT_QUICK_CATEGORIES]

    n_show = 8 if avail_w >= 1120 else (6 if avail_w >= 820 else 4)
    cats = cats[:n_show]
    gap = 12
    tile_h = 122
    tile_w = max(110, int((avail_w - gap * (max(1, len(cats)) - 1)) // max(1, len(cats))))

    row = ctk.CTkFrame(container, fg_color=THEME["bg_page"], height=tile_h, corner_radius=0, border_width=0)
    row.pack(side="top", fill="x")
    row.pack_propagate(False)

    for idx, cat in enumerate(cats):
        cname = cat["name"]
        dname = cat["display_name"]
        art_u = cat["avatar_url"]

        cnv = tk.Canvas(
            row, width=tile_w, height=tile_h, bg=bg_hex,
            highlightthickness=0, bd=0, relief="flat", cursor="hand2",
        )
        cnv.pack(side="left", padx=(0, gap if idx < len(cats) - 1 else 0))

        cst = {"pil": None, "ph_idle": None, "ph_hov": None, "hovered": False}
        img_id = cnv.create_image(0, 0, anchor="nw")

        def _draw_cat(st=cst, c=cnv, iid=img_id, tw=tile_w, th=tile_h, dn=dname):
            if not c.winfo_exists():
                return
            if st["hovered"]:
                if st["ph_hov"] is None:
                    st["ph_hov"] = _compose_category_artwork_tile(tw, th, st["pil"], dn, is_dark, hovered=True, radius=12)
                c.itemconfigure(iid, image=st["ph_hov"])
            else:
                if st["ph_idle"] is None:
                    st["ph_idle"] = _compose_category_artwork_tile(tw, th, st["pil"], dn, is_dark, hovered=False, radius=12)
                c.itemconfigure(iid, image=st["ph_idle"])

        _draw_cat()

        if art_u:
            def _on_cat_art(pil_im, st=cst, draw=_draw_cat):
                st["pil"] = pil_im
                st["ph_idle"] = None
                st["ph_hov"] = None
                draw()
            c_pil = _fetch_pil_async(app, art_u, _on_cat_art, ttl_sec=1800.0, fallback_url=cat.get("raw_url", ""))
            if c_pil is not None:
                _on_cat_art(c_pil)

        def _open_cat(cn=cname, dn=dname):
            if time.monotonic() < float(getattr(app, "_sidebar_toggle_guard_until", 0.0) or 0.0):
                return
            try:
                if hasattr(app, "_open_category_streams"):
                    app._open_category_streams(cn, dn)
                else:
                    app._open_categories_mode(filter_tag="Tutte")
            except Exception:
                try:
                    app._open_categories_mode(filter_tag="Tutte")
                except Exception:
                    pass

        cnv.bind("<Enter>", lambda _e, st=cst, draw=_draw_cat: (st.update(hovered=True), draw()), add="+")
        cnv.bind("<Leave>", lambda _e, st=cst, draw=_draw_cat: (st.update(hovered=False), draw()), add="+")
        cnv.bind("<Button-1>", lambda _e, fn=_open_cat: fn(), add="+")


def _render_vods_section(app, container, avail_w):
    for ch in list(container.winfo_children()):
        try:
            ch.destroy()
        except Exception:
            pass

    from .saved_vods import _fmt_hms, list_saved_vods, open_saved_vods_overlay, resume_saved_vod_entry

    bg_hex = _state.tk_color(THEME["bg_page"])
    entries = list_saved_vods(app) or []
    _build_section_header(
        container, "clock", "VOD da recuperare",
        count_val=len(entries) if entries else None,
        action_text="Mostra tutti →",
        on_action=lambda: open_saved_vods_overlay(app),
    )

    if not entries:
        empty_v = ctk.CTkFrame(
            container, fg_color=THEME["bg_card"], corner_radius=12,
            border_width=1, border_color=THEME["border"], height=58,
        )
        empty_v.pack(side="top", fill="x")
        empty_v.pack_propagate(False)
        ctk.CTkLabel(
            empty_v,
            text="Nessun VOD salvato. Premi l'icona segnalibro nel player per salvare un VOD e riprenderlo qui.",
            font=ctk.CTkFont("Segoe UI", 12),
            text_color=THEME["text_dim"], fg_color="transparent",
        ).pack(side="left", padx=16)
        return

    cols = 4 if avail_w >= 1220 else (3 if avail_w >= 920 else (2 if avail_w >= 600 else 1))
    gap = 12
    show_items = entries[:4]

    grid = ctk.CTkFrame(container, fg_color=THEME["bg_page"], corner_radius=0, border_width=0)
    grid.pack(side="top", fill="x")
    for c_i in range(cols):
        grid.grid_columnconfigure(c_i, weight=1, uniform="hvod")

    play_ico = _get_section_icon("play_circle", size=(30, 30), color=THEME["accent"])

    for idx, ent in enumerate(show_items):
        r_i, c_i = divmod(idx, cols)
        card = ctk.CTkFrame(
            grid, height=78, corner_radius=12,
            fg_color=THEME["bg_card"], border_width=1, border_color=THEME["border"],
            cursor="hand2",
        )
        card.grid(
            row=r_i, column=c_i,
            padx=(0 if c_i == 0 else gap // 2, 0 if c_i == cols - 1 else gap // 2),
            pady=(0, 6), sticky="ew",
        )
        card.pack_propagate(False)

        dur_s = int(ent.get("duration_sec") or 0)
        pos_s = int(ent.get("position_sec") or 0)
        ratio = (pos_s / float(dur_s)) if (dur_s > 0 and pos_s > 0) else 0.0
        dur_lbl = _fmt_hms(dur_s) if dur_s > 0 else _fmt_hms(pos_s)

        th_lbl = ctk.CTkLabel(card, text="", width=116, height=62, fg_color="transparent", cursor="hand2")
        th_lbl.pack(side="left", padx=(8, 10), pady=8)
        th_lbl.pack_propagate(False)
        ph_init = _compose_rounded_thumb_ctk(None, 116, 62, radius=7, progress_ratio=ratio, duration_txt=dur_lbl)
        th_lbl._ph_ref = ph_init
        th_lbl.configure(image=ph_init)

        thumb_u = str(ent.get("thumbnail_url") or ent.get("category_art_url") or "").strip()
        if thumb_u:
            thumb_u = (
                thumb_u.replace("%{width}", "320").replace("%{height}", "180")
                .replace("{width}", "320").replace("{height}", "180")
            )
            def _on_vth(pil_im, lbl=th_lbl, r_val=ratio, d_txt=dur_lbl):
                try:
                    if lbl.winfo_exists():
                        ph = _compose_rounded_thumb_ctk(pil_im, 116, 62, radius=7, progress_ratio=r_val, duration_txt=d_txt)
                        lbl._ph_ref = ph
                        lbl.configure(image=ph)
                except Exception:
                    pass
            c_vth = _fetch_pil_async(app, thumb_u, _on_vth, ttl_sec=900.0)
            if c_vth is not None:
                _on_vth(c_vth)

        play_lbl = ctk.CTkLabel(card, text="", image=play_ico, width=32, fg_color="transparent", cursor="hand2")
        play_lbl.pack(side="right", padx=(6, 12))

        meta = ctk.CTkFrame(card, fg_color="transparent", cursor="hand2")
        meta.pack(side="left", fill="both", expand=True, pady=(6, 4))

        v_title = str(ent.get("title") or "VOD salvato").strip()
        if len(v_title) > 46:
            v_title = v_title[:45].rstrip() + "…"
        t_rich = None
        if _needs_rich_unicode_image(v_title):
            t_rich = _render_unicode_rich_image(v_title, font_size=11, color=_state.tk_color(THEME["text_main"]), max_width=240, wrap=False)
        if t_rich is not None:
            t_lbl = ctk.CTkLabel(meta, text="", image=t_rich, fg_color="transparent", anchor="w", cursor="hand2")
            t_lbl._rich_ref = t_rich
        else:
            t_lbl = ctk.CTkLabel(
                meta, text=v_title, font=ctk.CTkFont("Segoe UI Semibold", 12),
                text_color=THEME["text_main"], fg_color="transparent", anchor="w", justify="left", cursor="hand2",
            )
        t_lbl.pack(fill="x", anchor="w")

        ch_row = ctk.CTkFrame(meta, fg_color="transparent", cursor="hand2")
        ch_row.pack(fill="x", pady=(3, 0))

        disp_c = str(ent.get("display_name") or ent.get("channel") or "Canale").strip()
        av_lbl = ctk.CTkLabel(ch_row, text="", width=18, height=18, fg_color="transparent", cursor="hand2")
        av_lbl.pack(side="left", padx=(0, 6))
        av_ph0 = _make_circle_avatar_ctk(None, 18, initial_char=disp_c)
        av_lbl._av_ref = av_ph0
        av_lbl.configure(image=av_ph0)

        av_u = str(ent.get("avatar_url") or "").strip()
        if av_u:
            def _on_vav(pil_im, lbl=av_lbl, dc=disp_c):
                try:
                    if lbl.winfo_exists():
                        ph = _make_circle_avatar_ctk(pil_im, 18, initial_char=dc)
                        lbl._av_ref = ph
                        lbl.configure(image=ph)
                except Exception:
                    pass
            c_vav = _fetch_pil_async(app, av_u, _on_vav, ttl_sec=900.0)
            if c_vav is not None:
                _on_vav(c_vav)

        ch_lbl = ctk.CTkLabel(
            ch_row, text=disp_c, font=ctk.CTkFont("Segoe UI", 11),
            text_color=THEME["text_dim"], fg_color="transparent", anchor="w", cursor="hand2",
        )
        ch_lbl.pack(side="left")

        if pos_s > 0:
            res_lbl = ctk.CTkLabel(
                meta, text=f"Riprendi da {_fmt_hms(pos_s)}",
                font=ctk.CTkFont("Segoe UI", 10),
                text_color=THEME["text_purple"], fg_color="transparent", anchor="w", cursor="hand2",
            )
            res_lbl.pack(fill="x", anchor="w", pady=(1, 0))
        else:
            res_lbl = None

        def _open_vod(e_obj=ent):
            if time.monotonic() < float(getattr(app, "_sidebar_toggle_guard_until", 0.0) or 0.0):
                return
            resume_saved_vod_entry(app, e_obj)

        def _hov_v(on, fr=card):
            try:
                fr.configure(
                    fg_color=THEME["bg_card_hover"] if on else THEME["bg_card"],
                    border_color=THEME["border_hover"] if on else THEME["border"],
                )
            except Exception:
                pass

        for wc in [w for w in (card, th_lbl, play_lbl, meta, t_lbl, ch_row, av_lbl, ch_lbl, res_lbl) if w is not None]:
            wc.bind("<Button-1>", lambda _e, fn=_open_vod: fn(), add="+")
            wc.bind("<Enter>", lambda _e, h=_hov_v: h(True), add="+")
            wc.bind("<Leave>", lambda _e, h=_hov_v: h(False), add="+")


def refresh_home_dashboard(app, force=False, theme_changed=False):
    """Aggiorna la Home Dashboard in modo incrementale (per-sezione con firme): 0 flash quando i dati non cambiano."""
    hf = getattr(app, "home_frame", None)
    if hf is None:
        return
    try:
        if not hf.winfo_exists():
            return
    except Exception:
        return
    if not force and not theme_changed and getattr(app, "_center_scene", "") != "home":
        return

    st = getattr(app, "_home_state", None)
    if st is None:
        return
    st["refresh_job"] = None
    st["resize_job"] = None
    sigs = st.setdefault("sigs", {})
    if theme_changed:
        sigs.clear()

    is_dark = str(ctk.get_appearance_mode()).strip().lower() != "light"
    bg_hex = _state.tk_color(THEME["bg_page"])
    scroll_cnv = getattr(app, "_home_scroll_cnv", None)
    inner = getattr(app, "_home_inner", None)
    body = getattr(app, "_home_body", None)
    if scroll_cnv is None or inner is None or body is None:
        return

    if theme_changed or sigs.get("_bg_theme") != is_dark:
        sigs["_bg_theme"] = is_dark
        try:
            hf.configure(fg_color=THEME["bg_page"])
            scroll_cnv.configure(bg=bg_hex)
            inner.configure(fg_color=THEME["bg_page"])
            body.configure(fg_color=THEME["bg_page"])
            for sec_k in ("_home_sec_followed", "_home_sec_favs", "_home_sec_cats", "_home_sec_vods"):
                sec = getattr(app, sec_k, None)
                if sec is not None and sec.winfo_exists():
                    sec.configure(fg_color=THEME["bg_page"])
            sb = getattr(app, "_home_scrollbar", None)
            if sb is not None and sb.winfo_exists():
                sb.configure(fg_color=THEME["bg_page"], button_color=THEME["border_hover"], button_hover_color=THEME["accent"])
        except Exception:
            pass

    cw = int(scroll_cnv.winfo_width() or 0)
    if cw < 320:
        try:
            ws = getattr(app, "workspace", None)
            lsb = getattr(app, "left_sidebar", None)
            if ws is not None and ws.winfo_exists() and int(ws.winfo_width() or 0) > 400:
                sb_w = int(lsb.winfo_width() or 248) if (lsb is not None and lsb.winfo_exists() and lsb.winfo_manager()) else 0
                cw = max(520, int(ws.winfo_width()) - sb_w - 13)
        except Exception:
            pass
    if cw < 320:
        cw = max(860, int(app.winfo_width() or 1280) - 260)
    st["last_render_w"] = cw
    try:
        scroll_cnv.itemconfigure(app._home_win_id, width=cw)
    except Exception:
        pass

    avail_w = max(460, cw - 52)  # 26px horizontal padding each side

    # Prepara snapshot dati + firme per aggiornare SOLO le sezioni realmente cambiate (ZERO flash!)
    cfg = getattr(app, "config_data", None) or {}
    is_logged = bool(cfg.get("oauth_token"))
    uname = str(cfg.get("username") or "").strip() if is_logged else ""
    followed_live = [c for c in (getattr(app, "followed_data", None) or []) if isinstance(c, dict) and c.get("is_live")]
    followed_live.sort(key=lambda x: int(x.get("viewers") or 0), reverse=True)

    fav_all = [c for c in (getattr(app, "fav_data", None) or []) if isinstance(c, dict)]
    fav_live = sorted([c for c in fav_all if c.get("is_live")], key=lambda x: int(x.get("viewers") or 0), reverse=True)
    fav_off = [c for c in fav_all if not c.get("is_live")]
    fav_ordered = fav_live + fav_off

    raw_cats = list(getattr(app, "_categories_data", None) or [])
    from .saved_vods import list_saved_vods
    vod_entries = list_saved_vods(app) or []

    miner = getattr(app, "_tdm_miner", None)
    wch_m = getattr(miner, "watching_channel", None) if miner is not None else None
    drop_m = getattr(miner, "_active_drop", None) if miner is not None else None
    drop_pct = int(round(drop_m.progress * 100)) if (drop_m and getattr(drop_m, "required_minutes", 0)) else -1
    mining_sig = (getattr(wch_m, "login", "") if wch_m else "", drop_pct)
    pip_active = is_player_active_for_home_pip(app)
    t_lvl = int(getattr(_state, "ACTIVE_TURBO_LEVEL", 0) or 0)

    hero_sig = (cw, is_dark, is_logged, uname, len(followed_live), pip_active, mining_sig, t_lvl)
    # Usa conteggio spettatori compatto (es. '12.4k') nella firma cosi' micro-oscillazioni (+5 spettatori) NON fanno flashare le card!
    fol_sig = (
        avail_w, is_dark, is_logged,
        bool(st.get("followed_expanded", False)), int(st.get("followed_offset", 0) or 0),
        len(followed_live),
        tuple((c.get("login"), _format_viewers_compact(c.get("viewers") or 0), c.get("title"), c.get("game"), tuple((c.get("tags") or ())[:3])) for c in followed_live[:25]),
    )
    fav_sig = (
        avail_w, is_dark,
        bool(st.get("fav_expanded", False)), int(st.get("fav_offset", 0) or 0),
        len(fav_ordered),
        tuple((c.get("login"), bool(c.get("is_live")), _format_viewers_compact(c.get("viewers") or 0), c.get("title"), c.get("game"), tuple((c.get("tags") or ())[:3])) for c in fav_ordered[:25]),
    )
    cat_sig = (avail_w, is_dark, tuple((c.get("name"), c.get("avatar_url")) for c in raw_cats[:8]))
    # Arrotonda position_sec a blocchi di 15s così il salvataggio periodico del player in background NON fa flashare i VOD!
    vod_sig = (
        avail_w, is_dark,
        tuple((e.get("key"), int(e.get("position_sec") or 0) // 15, int(e.get("duration_sec") or 0) // 30, e.get("title")) for e in vod_entries[:6]),
    )

    need_hero = force or sigs.get("hero") != hero_sig
    need_fol = force or sigs.get("followed") != fol_sig
    need_fav = force or sigs.get("favs") != fav_sig
    need_cat = force or sigs.get("cats") != cat_sig
    need_vod = force or sigs.get("vods") != vod_sig

    if not (need_hero or need_fol or need_fav or need_cat or need_vod):
        if getattr(app, "_center_scene", "") == "home":
            sync_home_hero_pip(app)
        return

    rc = st.setdefault("rebuild_counts", {"hero": 0, "followed": 0, "favs": 0, "cats": 0, "vods": 0})
    from .anim import frozen_redraw
    with frozen_redraw(scroll_cnv):
        if need_hero:
            _render_hero_section(app, cw)
            sigs["hero"] = hero_sig
            rc["hero"] = int(rc.get("hero", 0)) + 1
        if need_fol:
            _render_cards_carousel_section(app, app._home_sec_followed, followed_live, avail_w, "followed", is_favorite_row=False)
            sigs["followed"] = fol_sig
            rc["followed"] = int(rc.get("followed", 0)) + 1
        if need_fav:
            _render_cards_carousel_section(app, app._home_sec_favs, fav_ordered, avail_w, "fav", is_favorite_row=True)
            sigs["favs"] = fav_sig
            rc["favs"] = int(rc.get("favs", 0)) + 1
        if need_cat:
            _render_categories_section(app, app._home_sec_cats, avail_w)
            sigs["cats"] = cat_sig
            rc["cats"] = int(rc.get("cats", 0)) + 1
        if need_vod:
            _render_vods_section(app, app._home_sec_vods, avail_w)
            sigs["vods"] = vod_sig
            rc["vods"] = int(rc.get("vods", 0)) + 1

    try:
        inner.update_idletasks()
        scroll_cnv.configure(scrollregion=scroll_cnv.bbox("all"))
    except Exception:
        pass
    if getattr(app, "_center_scene", "") == "home":
        sync_home_hero_pip(app)


def schedule_home_refresh(app, delay_ms=110):
    """Debounced refresh of Home Dashboard when live lists, categories, saved VODs, or auth change."""
    st = getattr(app, "_home_state", None)
    if st is None:
        return
    if st.get("refresh_job") is not None:
        try:
            app.after_cancel(st["refresh_job"])
        except Exception:
            pass
    try:
        st["refresh_job"] = app.after(delay_ms, lambda: refresh_home_dashboard(app, force=False))
    except Exception:
        pass
