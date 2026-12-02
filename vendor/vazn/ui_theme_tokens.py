"""VAZN Design Tokens, Local Inter Font Loader, Phosphor Icon Loader, and Pillow Compositors.

Single source of truth for the VAZN Home & App visual system:
  --bg-app: #07051A
  --bg-sidebar: #0A0820
  --surface: rgba(255,255,255,.045) -> #121024 over #07051A
  --surface-hover: rgba(255,255,255,.08) -> #1B192C over #07051A
  --stroke: rgba(255,255,255,.07) -> #18162A over #07051A
  --stroke-accent: rgba(167,139,250,.32) -> #3B2D62 over #07051A
  --primary: #6A3DF0 / --primary-deep: #5628D0
  --grad-primary: linear-gradient(90deg, #6C40F5 0%, #5A2DD8 100%)
  --accent: #8B5CF6 / --accent-soft: #A78BFA / --live: #EF2B3B
"""

from __future__ import annotations

import ctypes
import math
import os
import sys
from typing import Dict, Optional, Tuple

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageTk

if getattr(sys, "frozen", False):
    _APP_DIR = os.path.dirname(sys.executable)
    _BUNDLE_DIR = getattr(sys, "_MEIPASS", _APP_DIR)
else:
    _APP_DIR = os.path.dirname(os.path.abspath(__file__))
    _BUNDLE_DIR = _APP_DIR

# =====================================================================
# DESIGN TOKENS (exact values from VAZN specification)
# =====================================================================
TOK_BG_APP = "#07051A"
TOK_BG_SIDEBAR = "#0A0820"
TOK_BG_SIDEBAR_END = "#120A33"
TOK_SURFACE = "#121024"         # rgba(255,255,255,.045) composited over #07051A
TOK_SURFACE_SB = "#15132A"      # rgba(255,255,255,.045) composited over #0A0820
TOK_SURFACE_HOVER = "#1B192C"   # rgba(255,255,255,.08)  composited over #07051A
TOK_SURFACE_PILL = "#19172A"    # rgba(255,255,255,.07)  composited over #07051A
TOK_SURFACE_BADGE = "#1B192C"   # rgba(255,255,255,.08)
TOK_STROKE = "#18162A"          # rgba(255,255,255,.07)  over #07051A
TOK_STROKE_SB = "#1B1930"       # rgba(255,255,255,.07)  over #0A0820
TOK_STROKE_ACCENT = "#3B2D62"   # rgba(167,139,250,.32)  over #07051A
TOK_DIVIDER_SB = "#242138"      # rgba(255,255,255,.10)  over #0A0820

TOK_PRIMARY = "#6A3DF0"
TOK_PRIMARY_DEEP = "#5628D0"
TOK_GRAD_START = "#6C40F5"
TOK_GRAD_END = "#5A2DD8"
TOK_ACCENT = "#8B5CF6"
TOK_ACCENT_SOFT = "#A78BFA"
TOK_LIVE = "#EF2B3B"

TOK_TEXT_0 = "#FFFFFF"
TOK_TEXT_1 = "#EDEBF8"
TOK_TEXT_2 = "#CFCBEA"
TOK_TEXT_3 = "#A19EBE"
TOK_TEXT_4 = "#8A87A8"
TOK_ICON_INACTIVE = "#C9C6E0"
TOK_COMP_TEXT = "#A9A6C4"
TOK_CHEVRON = "#9F9CBB"
TOK_WIN_GLYPH = "#E6E3F5"
TOK_WIN_CLOSE_HOV = "#E81123"
TOK_SHIELD_BLUE = "#1FA2F3"

# Sport colors for "Categorie Preferite"
TOK_SPORT_CALCIO = "#E9E7F5"
TOK_SPORT_BASKET = "#F28C28"
TOK_SPORT_TENNIS = "#B5E61D"
TOK_SPORT_ALTRI = "#F5B301"

# Radii
R_SM = 10
R_MD = 12
R_LG = 14
R_XL = 18
R_HERO = 20
R_PILL = 999

# =====================================================================
# ASSET RESOLUTION & LOCAL INTER FONT LOADER
# =====================================================================
_INTER_LOADED = False
_FONT_FAMILY: Optional[str] = None


def resolve_vazn_asset(*rel_parts: str) -> str:
    for base in (_APP_DIR, _BUNDLE_DIR, os.path.dirname(_APP_DIR)):
        p = os.path.join(base, *rel_parts)
        if os.path.isfile(p):
            return p
    return os.path.join(_APP_DIR, *rel_parts)


def get_font_family() -> str:
    """Load bundled Inter TTF privately on Windows (no CDN) and return active font family."""
    global _INTER_LOADED, _FONT_FAMILY
    if _FONT_FAMILY is not None:
        return _FONT_FAMILY
    if not _INTER_LOADED and sys.platform.startswith("win"):
        _INTER_LOADED = True
        ttf_path = resolve_vazn_asset("assets", "fonts", "Inter.ttf")
        if os.path.isfile(ttf_path):
            try:
                # FR_PRIVATE = 0x10
                res = ctypes.windll.gdi32.AddFontResourceExW(ttf_path, 0x10, 0)
                if res > 0:
                    _FONT_FAMILY = "Inter"
                    return _FONT_FAMILY
            except Exception:
                pass
    _FONT_FAMILY = "Segoe UI Variable Text"
    return _FONT_FAMILY


def px_font(px: int, weight: str = "normal") -> Tuple[str, int, str]:
    """Return Tkinter pixel-exact font tuple (negative size = exact CSS px on Tk)."""
    fam = get_font_family()
    w = "bold" if weight in ("bold", "600", "700", "semibold") else "normal"
    return (fam, -int(abs(px)), w)


# =====================================================================
# PHOSPHOR PNG ICON CACHE
# =====================================================================
_TK_ICON_CACHE: Dict[Tuple[str, str, int], ImageTk.PhotoImage] = {}
_CTK_ICON_CACHE: Dict[Tuple[str, str, int], ctk.CTkImage] = {}
_PIL_ICON_CACHE: Dict[Tuple[str, str, int], Image.Image] = {}


def _hex_rgb(hx: str) -> Tuple[int, int, int]:
    s = str(hx or "#FFFFFF").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def get_ui_icon_pil(name: str, color_hex: str = "#FFFFFF", size: int = 24) -> Optional[Image.Image]:
    key = (name, color_hex.lstrip("#").lower(), int(size))
    if key in _PIL_ICON_CACHE:
        return _PIL_ICON_CACHE[key]
    p = resolve_vazn_asset("assets", "ui_icons", f"{name}_{key[1]}.png")
    if not os.path.isfile(p):
        # Fallback: recolor white icon if exact hex variant wasn't pre-generated
        p_white = resolve_vazn_asset("assets", "ui_icons", f"{name}_ffffff.png")
        if not os.path.isfile(p_white):
            return None
        try:
            src = Image.open(p_white).convert("RGBA")
            r, g, b = _hex_rgb(color_hex)
            alpha = src.getchannel("A")
            colored = Image.new("RGBA", src.size, (r, g, b, 255))
            colored.putalpha(alpha)
            im = colored.resize((size, size), Image.Resampling.LANCZOS)
            _PIL_ICON_CACHE[key] = im
            return im
        except Exception:
            return None
    try:
        im = Image.open(p).convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        _PIL_ICON_CACHE[key] = im
        return im
    except Exception:
        return None


def get_ui_icon_tk(name: str, color_hex: str = "#FFFFFF", size: int = 24) -> Optional[ImageTk.PhotoImage]:
    key = (name, color_hex.lstrip("#").lower(), int(size))
    if key in _TK_ICON_CACHE:
        return _TK_ICON_CACHE[key]
    im = get_ui_icon_pil(name, color_hex, size)
    if im is None:
        return None
    ph = ImageTk.PhotoImage(im)
    _TK_ICON_CACHE[key] = ph
    return ph


def get_ui_icon_ctk(name: str, color_hex: str = "#FFFFFF", size: int = 24) -> Optional[ctk.CTkImage]:
    key = (name, color_hex.lstrip("#").lower(), int(size))
    if key in _CTK_ICON_CACHE:
        return _CTK_ICON_CACHE[key]
    im = get_ui_icon_pil(name, color_hex, size)
    if im is None:
        return None
    ci = ctk.CTkImage(light_image=im, dark_image=im, size=(size, size))
    _CTK_ICON_CACHE[key] = ci
    return ci


# =====================================================================
# SPORT PNG ICON CACHE (assets/sports/*.png — every category sport has a PNG)
# =====================================================================
SPORT_PNG_FILES: Dict[int, str] = {
    0: "all.png",
    1: "calcio.png",
    2: "basket.png",
    3: "tennis.png",
    4: "baseball.png",
    6: "cricket.png",
    7: "motorsport.png",
    8: "rugby.png",
    9: "football_usa.png",
    10: "aussie_rules.png",
    11: "hockey.png",
    12: "badminton.png",
    13: "pallavolo.png",
    14: "combattimento.png",
    15: "ciclismo.png",
    16: "pallamano.png",
    17: "golf.png",
    18: "freccette.png",
    19: "atletica.png",
    90: "altri.png",
}
_SPORT_PNG_TK_CACHE: Dict[Tuple[int, int], ImageTk.PhotoImage] = {}


def get_sport_png_tk(sport_id: int, size: int = 34) -> Optional[ImageTk.PhotoImage]:
    """Return crisp LANCZOS-resized PhotoImage from assets/sports/*.png for any sport_id."""
    sid = int(sport_id or 0)
    sz = int(size)
    key = (sid, sz)
    if key in _SPORT_PNG_TK_CACHE:
        return _SPORT_PNG_TK_CACHE[key]
    fname = SPORT_PNG_FILES.get(sid, "altri.png")
    p = resolve_vazn_asset("assets", "sports", fname)
    if not os.path.isfile(p):
        p = resolve_vazn_asset("assets", "sports", "altri.png")
    if not os.path.isfile(p):
        return None
    try:
        im = Image.open(p).convert("RGBA")
        im.thumbnail((sz, sz), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
        canvas.paste(im, ((sz - im.width) // 2, (sz - im.height) // 2), im)
        ph = ImageTk.PhotoImage(canvas)
        _SPORT_PNG_TK_CACHE[key] = ph
        return ph
    except Exception:
        return None


# =====================================================================
# BRANDING LOGOS (PROPORTIONS STRICTLY PRESERVED)
# =====================================================================
def load_logo_icon_pil(target_width: int = 56) -> Optional[Image.Image]:
    p = resolve_vazn_asset("assets", "branding", "logo-icon.png")
    if not os.path.isfile(p):
        return None
    im = Image.open(p).convert("RGBA")
    ratio = target_width / max(1, im.width)
    th = max(1, int(round(im.height * ratio)))
    return im.resize((target_width, th), Image.Resampling.LANCZOS)


def load_logo_wordmark_pil(target_width: int = 76) -> Optional[Image.Image]:
    p = resolve_vazn_asset("assets", "branding", "logo-wordmark.png")
    if not os.path.isfile(p):
        return None
    im = Image.open(p).convert("RGBA")
    ratio = target_width / max(1, im.width)
    th = max(1, int(round(im.height * ratio)))
    return im.resize((target_width, th), Image.Resampling.LANCZOS)


# =====================================================================
# PIXEL-EXACT PILLOW COMPOSITORS (GRADIENTS, GLOWS, HERO, MISSING CREST)
# =====================================================================
def _make_radial_glow(
    w: int,
    h: int,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    rgb: Tuple[int, int, int],
    max_alpha: float,
) -> Image.Image:
    """Fast downsampled-then-upscaled smooth radial gradient (70% fadeout like CSS)."""
    sw = max(32, w // 4)
    sh = max(32, h // 4)
    sx_c = cx / max(1, w) * sw
    sy_c = cy / max(1, h) * sh
    srx = max(1.0, rx / max(1, w) * sw)
    sry = max(1.0, ry / max(1, h) * sh)
    glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    px = glow.load()
    r, g, b = rgb
    for y in range(sh):
        dy = (y - sy_c) / sry
        dy2 = dy * dy
        for x in range(sw):
            dx = (x - sx_c) / srx
            dist = math.sqrt(dx * dx + dy2)
            if dist < 0.75:
                t = 1.0 - (dist / 0.75)
                a = int(round(max_alpha * 255.0 * (t * t)))
                if a > 0:
                    px[x, y] = (r, g, b, a)
    return glow.resize((w, h), Image.Resampling.BICUBIC)


def render_sidebar_bg(w: int, h: int, gaming_mode: bool = False) -> Image.Image:
    """Sidebar background: linear-gradient(180deg,#0A0820 0%,#0A0820 55%,#120A33 100%) + bottom-left purple radial glow."""
    w, h = max(40, int(w)), max(100, int(h))
    base = Image.new("RGBA", (w, h), (*_hex_rgb(TOK_BG_SIDEBAR), 255))
    if not gaming_mode:
        # Vertical gradient from 55% to 100%
        c0 = _hex_rgb(TOK_BG_SIDEBAR)
        c1 = _hex_rgb(TOK_BG_SIDEBAR_END)
        strip = Image.new("RGBA", (1, h), (*c0, 255))
        spx = strip.load()
        y_start = int(h * 0.55)
        span = max(1, h - y_start)
        for y in range(y_start, h):
            t = (y - y_start) / float(span)
            spx[0, y] = (
                int(c0[0] + (c1[0] - c0[0]) * t),
                int(c0[1] + (c1[1] - c0[1]) * t),
                int(c0[2] + (c1[2] - c0[2]) * t),
                255,
            )
        base = strip.resize((w, h), Image.Resampling.NEAREST)
        glow = _make_radial_glow(w, h, 0.0, float(h), 420.0, 360.0, (98, 52, 230), 0.34)
        base = Image.alpha_composite(base, glow)
    # 1px right border rgba(255,255,255,.07)
    d = ImageDraw.Draw(base)
    d.line([(w - 1, 0), (w - 1, h)], fill=(*_hex_rgb(TOK_STROKE_SB), 255), width=1)
    return base


def render_app_bg_slice(
    w: int,
    h: int,
    y_offset: int = 0,
    total_glow_h: int = 300,
    gaming_mode: bool = False,
) -> Image.Image:
    """Render seamless vertical slice of app bg + radial-gradient(640px 300px at 100% 0%, rgba(124,58,237,.22), transparent 70%)."""
    w, h = max(100, int(w)), max(8, int(h))
    base = Image.new("RGBA", (w, h), (*_hex_rgb(TOK_BG_APP), 255))
    if not gaming_mode and y_offset < total_glow_h:
        full_h = max(total_glow_h, y_offset + h)
        glow = _make_radial_glow(w, full_h, float(w), 0.0, 640.0, 300.0, (124, 58, 237), 0.22)
        crop = glow.crop((0, y_offset, w, y_offset + h))
        base = Image.alpha_composite(base, crop)
    return base


def render_app_top_bg(w: int, h: int, gaming_mode: bool = False) -> Image.Image:
    """App background top strip with radial-gradient(640px 300px at 100% 0%, rgba(124,58,237,.22), transparent 70%)."""
    return render_app_bg_slice(w, h, y_offset=0, gaming_mode=gaming_mode)


def render_vertical_accent_bar(w: int = 5, h: int = 32, radius: int = 3) -> Image.Image:
    """Vertical 5x32 rounded pill bar with gradient var(--accent) -> var(--primary)."""
    aa = 2
    r1, g1, b1 = _hex_rgb(TOK_ACCENT)
    r2, g2, b2 = _hex_rgb(TOK_PRIMARY)
    col = Image.new("RGBA", (1, h * aa))
    px = col.load()
    for y in range(h * aa):
        t = y / max(1, h * aa - 1)
        px[0, y] = (
            int(round(r1 + (r2 - r1) * t)),
            int(round(g1 + (g2 - g1) * t)),
            int(round(b1 + (b2 - b1) * t)),
            255,
        )
    grad = col.resize((w * aa, h * aa), Image.Resampling.NEAREST)
    mask = Image.new("L", (w * aa, h * aa), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * aa - 1, h * aa - 1], radius=radius * aa, fill=255)
    out = Image.new("RGBA", (w * aa, h * aa), (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)
    return out.resize((w, h), Image.Resampling.LANCZOS)


def render_hero_banner(w: int, h: int = 224, gaming_mode: bool = False) -> Image.Image:
    """Hero card background (radius=20): banner.jpg cover (65% 45%) + radial glow + left dark scrim + accent border."""
    w, h = max(200, int(w)), max(120, int(h))
    banner_p = resolve_vazn_asset("assets", "branding", "banner.jpg")
    if os.path.isfile(banner_p):
        src = Image.open(banner_p).convert("RGBA")
        # CSS background-size: cover; background-position: 65% 45% (never stretch!)
        scale = max(w / max(1, src.width), h / max(1, src.height))
        nw = max(w, int(round(src.width * scale)))
        nh = max(h, int(round(src.height * scale)))
        resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
        ox = int(round((nw - w) * 0.65))
        oy = int(round((nh - h) * 0.45))
        bg = resized.crop((ox, oy, ox + w, oy + h))
    else:
        bg = Image.new("RGBA", (w, h), (*_hex_rgb("#140D33"), 255))

    if not gaming_mode:
        # 2) radial-gradient(520px 260px at 88% 85%, rgba(139,92,246,.45), transparent 70%)
        rad = _make_radial_glow(w, h, w * 0.88, h * 0.85, 520.0, 260.0, (139, 92, 246), 0.45)
        bg = Image.alpha_composite(bg, rad)

    # 1) linear-gradient(90deg, rgba(7,5,26,.88) 0%, rgba(7,5,26,.55) 38%, rgba(7,5,26,0) 70%)
    scrim_row = Image.new("RGBA", (w, 1), (7, 5, 26, 0))
    spx = scrim_row.load()
    x38 = int(w * 0.38)
    x70 = int(w * 0.70)
    for x in range(w):
        if x <= x38:
            t = x / max(1, x38)
            a = 0.88 + (0.55 - 0.88) * t
        elif x <= x70:
            t = (x - x38) / max(1, x70 - x38)
            a = 0.55 * (1.0 - t)
        else:
            a = 0.0
        spx[x, 0] = (7, 5, 26, int(round(a * 255)))
    scrim = scrim_row.resize((w, h), Image.Resampling.NEAREST)
    bg = Image.alpha_composite(bg, scrim)

    # Rounded mask (r=20) with 2x antialiased corners + 1px stroke-accent border
    scale_aa = 2
    mask = Image.new("L", (w * scale_aa, h * scale_aa), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, w * scale_aa - 1, h * scale_aa - 1], radius=R_HERO * scale_aa, fill=255)
    mask = mask.resize((w, h), Image.Resampling.LANCZOS)

    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(bg, (0, 0), mask)

    border_layer = Image.new("RGBA", (w * scale_aa, h * scale_aa), (0, 0, 0, 0))
    bd = ImageDraw.Draw(border_layer)
    bd.rounded_rectangle(
        [1, 1, w * scale_aa - 2, h * scale_aa - 2],
        radius=R_HERO * scale_aa,
        outline=(167, 139, 250, int(0.32 * 255)),
        width=scale_aa,
    )
    border_layer = border_layer.resize((w, h), Image.Resampling.LANCZOS)
    return Image.alpha_composite(out, border_layer)


def render_gradient_box(
    w: int,
    h: int,
    radius: int = 12,
    c1: str = TOK_GRAD_START,
    c2: str = TOK_GRAD_END,
    border_rgba: Optional[Tuple[int, int, int, int]] = None,
    brightness: float = 1.0,
) -> Image.Image:
    """Horizontal gradient rounded rectangle (antialiased) matching --grad-primary."""
    w, h = max(8, int(w)), max(8, int(h))
    r1, g1, b1 = _hex_rgb(c1)
    r2, g2, b2 = _hex_rgb(c2)
    row = Image.new("RGBA", (w, 1))
    px = row.load()
    for x in range(w):
        t = x / max(1, w - 1)
        r = min(255, int(round((r1 + (r2 - r1) * t) * brightness)))
        g = min(255, int(round((g1 + (g2 - g1) * t) * brightness)))
        b = min(255, int(round((b1 + (b2 - b1) * t) * brightness)))
        px[x, 0] = (r, g, b, 255)
    grad = row.resize((w, h), Image.Resampling.NEAREST)

    aa = 2
    mask = Image.new("L", (w * aa, h * aa), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * aa - 1, h * aa - 1], radius=radius * aa, fill=255)
    mask = mask.resize((w, h), Image.Resampling.LANCZOS)

    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)

    if border_rgba is not None:
        bl = Image.new("RGBA", (w * aa, h * aa), (0, 0, 0, 0))
        ImageDraw.Draw(bl).rounded_rectangle([1, 1, w * aa - 2, h * aa - 2], radius=radius * aa, outline=border_rgba, width=aa)
        out = Image.alpha_composite(out, bl.resize((w, h), Image.Resampling.LANCZOS))
    return out


_MISSING_CREST_TK: Optional[ImageTk.PhotoImage] = None


def get_missing_crest_tk() -> ImageTk.PhotoImage:
    """Missing crest spec: 40x30, radius 8, bg #1FA2F3, white shield icon centered (never empty circles)."""
    global _MISSING_CREST_TK
    if _MISSING_CREST_TK is not None:
        return _MISSING_CREST_TK
    w, h, aa = 40, 30, 2
    im = Image.new("RGBA", (w * aa, h * aa), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, w * aa - 1, h * aa - 1], radius=8 * aa, fill=(*_hex_rgb(TOK_SHIELD_BLUE), 255))
    im = im.resize((w, h), Image.Resampling.LANCZOS)
    sh = get_ui_icon_pil("shield", "#FFFFFF", 18)
    if sh is not None:
        im.paste(sh, ((w - 18) // 2, (h - 18) // 2), sh)
    _MISSING_CREST_TK = ImageTk.PhotoImage(im)
    return _MISSING_CREST_TK


def render_live_card_thumb(w: int = 324, h: int = 86, gaming_mode: bool = False, show_icon: bool = True) -> Image.Image:
    """Da non perdere! thumbnail: dark purple gradient + optional centered broadcast icon."""
    w, h = max(120, int(w)), max(60, int(h))
    bg = render_gradient_box(w, h, radius=12, c1="#1A1042", c2="#34177A")
    if not gaming_mode:
        rad = _make_radial_glow(w, h, w * 0.5, h * 0.5, w * 0.65, h * 0.9, (139, 92, 246), 0.35)
        aa = 2
        mask = Image.new("L", (w * aa, h * aa), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w * aa - 1, h * aa - 1], radius=12 * aa, fill=255)
        mask = mask.resize((w, h), Image.Resampling.LANCZOS)
        comp = Image.alpha_composite(bg, rad)
        bg = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        bg.paste(comp, (0, 0), mask)
    if show_icon:
        bc = get_ui_icon_pil("broadcast", "#FFFFFF", 30)
        if bc is not None:
            bg.paste(bc, ((w - 30) // 2, (h - 30) // 2), bc)
    return bg


_SPLASH_BG_SRC: Optional[Image.Image] = None
_SPLASH_BG_CACHE: Dict[Tuple[int, int], Image.Image] = {}


def render_startup_splash_bg(w: int, h: int) -> Image.Image:
    """Minimal HD startup loading background: native 2K splash_bg.png (cached in RAM for instant resize)."""
    global _SPLASH_BG_SRC
    w, h = max(320, int(w)), max(240, int(h))
    ckey = (w, h)
    cached = _SPLASH_BG_CACHE.get(ckey)
    if cached is not None:
        return cached
    if _SPLASH_BG_SRC is None:
        splash_p = resolve_vazn_asset("assets", "branding", "splash_bg.png")
        if os.path.isfile(splash_p):
            try:
                _SPLASH_BG_SRC = Image.open(splash_p).convert("RGB")
            except Exception:
                _SPLASH_BG_SRC = None
    if _SPLASH_BG_SRC is not None:
        try:
            src = _SPLASH_BG_SRC
            scale = max(w / max(1, src.width), h / max(1, src.height))
            nw = max(w, int(round(src.width * scale)))
            nh = max(h, int(round(src.height * scale)))
            resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
            ox = (nw - w) // 2
            oy = (nh - h) // 2
            out = resized.crop((ox, oy, ox + w, oy + h))
            if len(_SPLASH_BG_CACHE) > 4:
                _SPLASH_BG_CACHE.clear()
            _SPLASH_BG_CACHE[ckey] = out
            return out
        except Exception:
            pass

    # Fallback if splash_bg.png is absent
    base = Image.new("RGBA", (w, h), (*_hex_rgb(TOK_BG_APP), 255))
    glow_tr = _make_radial_glow(w, h, w * 0.86, h * 0.14, w * 0.42, h * 0.44, (124, 58, 237), 0.24)
    glow_bl = _make_radial_glow(w, h, w * 0.14, h * 0.88, w * 0.40, h * 0.42, (98, 52, 230), 0.22)
    out = Image.alpha_composite(base, glow_tr)
    out = Image.alpha_composite(out, glow_bl)
    return out.convert("RGB")
