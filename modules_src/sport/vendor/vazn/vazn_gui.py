import os
import io
import re
import sys
import json
import math
import time
import base64
import codecs
import hashlib
import ctypes
from ctypes import wintypes
import random
import shutil
import unicodedata
import urllib.parse
import ssl
import socket
import struct
import queue
import threading
import subprocess
import webbrowser
import xml.etree.ElementTree as ET
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import messagebox, filedialog
from dvr_store import DvrSegmentStore
from sports_data.registry import ProviderRegistry
from backend_server import LocalSportsBackendServer
from ui_timeline import format_clock_label
from ui_stats import CompleteStatsPanel, MappingOverrideDialog
from ui_team_hub import TeamHubPanel
from ui_overlay import LiveStatsOverlay, CORNER_POSITIONS
from ui_theme_tokens import (
    TOK_ACCENT,
    TOK_ACCENT_SOFT,
    TOK_BG_APP,
    TOK_BG_SIDEBAR,
    TOK_LIVE,
    TOK_PRIMARY,
    TOK_PRIMARY_DEEP,
    TOK_STROKE,
    TOK_STROKE_ACCENT,
    TOK_SURFACE,
    TOK_SURFACE_HOVER,
    TOK_TEXT_0,
    TOK_TEXT_1,
    TOK_TEXT_2,
    TOK_TEXT_3,
    TOK_TEXT_4,
    get_font_family,
    get_missing_crest_tk,
    get_ui_icon_ctk,
    get_ui_icon_tk,
    px_font,
    render_vertical_accent_bar,
)
from ui_home_view import VaznHomeView
from match_ranking import compute_match_importance_score, is_italian_match
from ui_shell_components import (
    FramelessWindowController,
    VaznCategoriesHub,
    VaznSidebar,
    VaznStartupSplash,
    VaznTitlebarStrip,
    VaznTopBar,
)
from firestick_cast import (
    FirestickError,
    build_cast_player_html,
    cast_to_firestick,
    default_adb_key_path,
    parse_ssdp_device_xml,
    probe_kodi_rpc,
    probe_tcp_port,
    scan_firestick_candidates,
    stop_firestick_cast,
)

# =====================================================================
# 0. PRE-CONFIGURAZIONE WINDOWS APPID / DPI / VLC & PERCORSI — VAZN
# =====================================================================
APP_NAME = "VAZN"
APP_USER_MODEL_ID = "PeppeZ.VAZN.Desktop"

if sys.platform.startswith("win"):
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = APP_DIR

PARENT_DIR = os.path.dirname(APP_DIR)
CONFIG_FILE = os.path.join(APP_DIR, "vazn_config.json")


def _resolve_asset(filename):
    for d in (APP_DIR, BUNDLE_DIR, PARENT_DIR):
        p = os.path.join(d, filename)
        if os.path.isfile(p):
            return p
    return os.path.join(APP_DIR, filename)


LOGO_PNG_PATH = _resolve_asset("logo.png")
LOGO_ICO_PATH = _resolve_asset("logo.ico")

VENDOR_VLC_DIRS = [
    os.path.join(APP_DIR, "vendor", "vlc"),
    os.path.join(BUNDLE_DIR, "vendor", "vlc"),
    os.path.join(APP_DIR, "vlc_portable"),
    os.path.join(PARENT_DIR, "vendor", "vlc"),
    os.path.join(PARENT_DIR, "vlc_portable"),
]

VENDOR_MPV_DIRS = [
    os.path.join(APP_DIR, "vendor", "mpv"),
    os.path.join(BUNDLE_DIR, "vendor", "mpv"),
    os.path.join(PARENT_DIR, "vendor", "mpv"),
]


def find_vlc_directory(custom_dir=None):
    is_py64 = sys.maxsize > 2**32
    candidates = []
    if custom_dir:
        candidates.append(custom_dir)

    for base in VENDOR_VLC_DIRS:
        if os.path.isdir(base):
            candidates.append(base)
            try:
                for sub in os.listdir(base):
                    sub_p = os.path.join(base, sub)
                    if os.path.isdir(sub_p):
                        candidates.append(sub_p)
            except Exception:
                pass

    candidates.extend([
        r"C:\Program Files\VideoLAN\VLC",
        r"C:\Program Files (x86)\VideoLAN\VLC",
    ])
    for d in candidates:
        if d and os.path.isfile(os.path.join(d, "libvlc.dll")):
            if is_py64 and "(x86)" in d:
                continue
            return d
    return None


def pre_configure_vlc_environment():
    vlc_dir = find_vlc_directory()
    if vlc_dir and os.path.isdir(vlc_dir):
        dll_path = os.path.join(vlc_dir, "libvlc.dll")
        plugins_path = os.path.join(vlc_dir, "plugins")
        os.environ["PYTHON_VLC_MODULE_PATH"] = vlc_dir
        os.environ["PYTHON_VLC_LIB_PATH"] = dll_path
        if os.path.isdir(plugins_path):
            os.environ["VLC_PLUGIN_PATH"] = plugins_path
        os.environ["PATH"] = vlc_dir + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(vlc_dir)
            except Exception:
                pass


pre_configure_vlc_environment()


def _ensure_packages():
    required = [
        ("requests", "requests"),
        ("vlc", "python-vlc"),
        ("customtkinter", "customtkinter"),
        ("PIL", "pillow"),
        ("Cryptodome", "pycryptodomex"),
    ]
    for mod_name, pip_name in required:
        try:
            __import__(mod_name)
        except ImportError:
            try:
                subprocess.check_call([sys.executable, "-m", "pip", "install", pip_name])
            except Exception:
                pass


if not getattr(sys, "frozen", False):
    _ensure_packages()

import requests
from requests.adapters import HTTPAdapter
import vlc
import customtkinter as ctk
from PIL import Image, ImageTk, ImageDraw


_CANVAS_TKFONTS = {}


def _get_canvas_tkfont(family, px_size, weight="normal"):
    ck = (family, int(px_size), weight)
    f = _CANVAS_TKFONTS.get(ck)
    if f is None:
        import tkinter.font as tkfont
        f = tkfont.Font(family=family, size=-max(8, int(px_size)), weight=weight)
        _CANVAS_TKFONTS[ck] = f
    return f


def _truncate_text_tk(fnt, text, avail_px):
    if not text or avail_px <= 16:
        return text or ""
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


def _install_smooth_scrolling():
    """Abilita scroll fluido a 60 FPS pulito senza artefatti Win32 su tutti i CTkScrollableFrame."""
    if getattr(ctk.CTkScrollableFrame, "_vazn_smooth_patched", False):
        return
    ctk.CTkScrollableFrame._vazn_smooth_patched = True
    orig_init = ctk.CTkScrollableFrame.__init__

    def _patched_init(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        try:
            self._parent_canvas.configure(yscrollincrement=1, xscrollincrement=1)
        except Exception:
            pass
        self._vazn_scroll_state = {
            "y": {"active": False, "cur": 0.0, "target": 0.0, "after_id": None},
            "x": {"active": False, "cur": 0.0, "target": 0.0, "after_id": None},
        }

    def _smooth_mouse_wheel(self, event):
        if not self._check_if_valid_scroll(event.widget):
            return
        canvas = getattr(self, "_parent_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return

        horiz = bool(getattr(self, "_shift_pressed", False))
        if not horiz and getattr(self, "_orientation", "vertical") == "horizontal" and canvas.yview() == (0.0, 1.0):
            horiz = True

        axis = "x" if horiz else "y"
        view = canvas.xview() if horiz else canvas.yview()
        if view == (0.0, 1.0):
            return

        bbox = canvas.bbox("all")
        if not bbox:
            return
        total = max(1.0, float((bbox[2] - bbox[0]) if horiz else (bbox[3] - bbox[1])))
        viewport = max(1.0, float(canvas.winfo_width() if horiz else canvas.winfo_height()))
        max_pos = max(0.0, total - viewport)
        if max_pos <= 0.0:
            return

        if sys.platform.startswith("win"):
            step_px = -(float(event.delta) / 120.0) * 110.0
        elif sys.platform == "darwin":
            step_px = -float(event.delta) * 18.0
        else:
            step_px = -90.0 if getattr(event, "num", 5) == 4 else 90.0

        state_map = getattr(self, "_vazn_scroll_state", None)
        if state_map is None:
            state_map = {
                "y": {"active": False, "cur": 0.0, "target": 0.0, "after_id": None},
                "x": {"active": False, "cur": 0.0, "target": 0.0, "after_id": None},
            }
            self._vazn_scroll_state = state_map
        st = state_map[axis]

        if not st["active"]:
            st["cur"] = float(view[0]) * total
            st["target"] = st["cur"]
        elif (st["target"] - st["cur"]) * step_px < 0:
            # Cambio direzione immediato e reattivo
            st["target"] = st["cur"]

        st["target"] = max(0.0, min(max_pos, st["target"] + step_px))
        if st["active"]:
            return

        st["active"] = True
        moveto = canvas.xview_moveto if horiz else canvas.yview_moveto

        def _tick():
            st["after_id"] = None
            try:
                if not canvas.winfo_exists():
                    st["active"] = False
                    return
                cur_bbox = canvas.bbox("all")
                if not cur_bbox:
                    st["active"] = False
                    return
                cur_total = max(1.0, float((cur_bbox[2] - cur_bbox[0]) if horiz else (cur_bbox[3] - cur_bbox[1])))
                cur_vp = max(1.0, float(canvas.winfo_width() if horiz else canvas.winfo_height()))
                cur_max = max(0.0, cur_total - cur_vp)
                st["target"] = max(0.0, min(cur_max, st["target"]))
                diff = st["target"] - st["cur"]
                if abs(diff) <= 0.8:
                    st["cur"] = st["target"]
                    moveto(max(0.0, min(1.0, round(st["cur"]) / cur_total)))
                    st["active"] = False
                    return
                st["cur"] += diff * 0.36
                moveto(max(0.0, min(1.0, round(st["cur"]) / cur_total)))
                st["after_id"] = canvas.after(16, _tick)
            except Exception:
                st["active"] = False

        _tick()

    ctk.CTkScrollableFrame.__init__ = _patched_init
    ctk.CTkScrollableFrame._mouse_wheel_all = _smooth_mouse_wheel


_install_smooth_scrolling()

try:
    from Cryptodome.Cipher import AES
except ImportError:
    from Crypto.Cipher import AES


# =====================================================================
# COSTANTI, PALETTE FCTV33 PRO & TABELLE SPORT / LINGUE / REGIONI
# =====================================================================
API_BASE_URLS = [
    "https://apis-data-defra10.tcpwe138stya.ru",
    "https://apis-data10.tcpwe138stya.ru",
]
ASSET_CDN = "https://statics1.tcpwe138stya.ru"
DEFAULT_SITE_ORIGIN = "https://fctv33.live"
DEFAULT_RB_REFERER = "https://teagan01bp.mvksstick9uq6cprotection.cfd/"
DEFAULT_RB_ORIGIN = "https://teagan01bp.mvksstick9uq6cprotection.cfd"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

AES_KEY = b"a7981cc9eb2f4d19dcfea57b101ecd89"
AES_IV = b"8017d3a8f1400d2f"


def _lanczos_resample():
    resampling = getattr(Image, "Resampling", None)
    return resampling.LANCZOS if resampling is not None else Image.LANCZOS


def prepare_square_logo_image(pil_img, trim_alpha=True, pad_ratio=0.06, min_canvas=512):
    """Centra il logo su un canvas RGBA quadrato nitido preservando le proporzioni."""
    img = pil_img.convert("RGBA")
    if trim_alpha:
        alpha = img.getchannel("A")
        bbox = alpha.getbbox()
        if bbox:
            img = img.crop(bbox)
    w, h = img.size
    max_dim = max(w, h, 1)
    target_dim = max(min_canvas, max_dim)
    inner_max = max(1, int(round(target_dim * (1.0 - 2.0 * pad_ratio))))
    scale = inner_max / float(max_dim)
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    resized = img.resize((nw, nh), _lanczos_resample())
    canvas = Image.new("RGBA", (target_dim, target_dim), (0, 0, 0, 0))
    canvas.paste(resized, ((target_dim - nw) // 2, (target_dim - nh) // 2), resized)
    return canvas


def ensure_hq_logo_ico():
    """Genera/aggiorna logo.ico multi-risoluzione ad alta qualità da logo.png."""
    ico_out = LOGO_ICO_PATH if os.path.isfile(LOGO_ICO_PATH) else os.path.join(APP_DIR, "logo.ico")
    need_regen = not os.path.isfile(ico_out)
    if os.path.isfile(LOGO_PNG_PATH) and os.path.isfile(ico_out):
        try:
            if os.path.getmtime(LOGO_PNG_PATH) > os.path.getmtime(ico_out) or os.path.getsize(ico_out) < 10000:
                need_regen = True
        except Exception:
            pass
    if os.path.isfile(LOGO_PNG_PATH) and need_regen:
        try:
            sq = prepare_square_logo_image(Image.open(LOGO_PNG_PATH), trim_alpha=True, pad_ratio=0.05, min_canvas=512)
            sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (40, 40), (32, 32), (24, 24), (20, 20), (16, 16)]
            target_write = os.path.join(APP_DIR, "logo.ico")
            sq.save(target_write, format="ICO", sizes=sizes)
            return target_write
        except Exception:
            pass
    return ico_out if os.path.isfile(ico_out) else None

VLC_PORTABLE_URLS = [
    "https://ftp.fau.de/videolan/vlc/3.0.21/win64/vlc-3.0.21-win64.zip",
    "https://mirror.init7.net/videolan/vlc/3.0.21/win64/vlc-3.0.21-win64.zip",
    "https://download.videolan.org/pub/videolan/vlc/3.0.21/win64/vlc-3.0.21-win64.zip",
]

# Palette VAZN Dark Purple (unica fonte allineata ai design token CSS)
C_BG_ROOT = ("#ECEEF3", "#07051A")
C_BG_SIDEBAR = ("#F3F5FA", "#0A0820")
C_BG_SIDEBAR_BOX = ("#E9EDF7", "#121024")
C_BG_SIDEBAR_SUB = ("#DFE5F2", "#1B192C")
C_BORDER_SIDEBAR_BOX = ("#CBD5E1", "#18162A")
C_BG_HEADER = ("#E9ECF4", "#07051A")
C_BG_SURFACE = ("#F7F8FC", "#121024")
C_BG_SEC = ("#EFF2F8", "#19172A")
C_BG_CARD = ("#FFFFFF", "#121024")
C_BG_CARD_HOVER = ("#EDF2FF", "#1B192C")
C_BG_CARD_SEL = ("#EEF2FF", "#231B45")
C_BG_CARD_LIVE = ("#F2FCF6", "#121024")
C_BG_CARD_WAIT = ("#F8FAFD", "#121024")
C_BG_INPUT = ("#E2E6F0", "#121024")
C_BG_DROPDOWN = ("#FFFFFF", "#15132A")
C_GROUP_HDR = ("#E4E9F5", "#07051A")
C_SHADOW_OUTER = ("#D5DCEB", "#050412")
C_SHADOW_INNER = ("#B8C3D9", "#03020B")
C_BORDER = ("#CBD5E1", "#18162A")
C_BORDER_SEC = ("#DCE3EE", "#18162A")
C_BORDER_HOVER = ("#7C4DFF", "#8B5CF6")
C_BORDER_GLOW = ("#6D3BF2", "#A78BFA")
C_ACCENT = "#6A3DF0"
C_ACCENT_HOVER = "#7B4FF8"
C_ACCENT_SEL = "#5628D0"
C_ACCENT_ALT = "#8B5CF6"
C_ACCENT_LIGHT = "#A78BFA"
C_ON_ACCENT = "#FFFFFF"
C_LIVE = ("#DC2626", "#EF2B3B")
C_LIVE_DARK = ("#B91C1C", "#DC2626")
C_LIVE_BG = ("#FEE2E2", "#2C1224")
C_WAIT = ("#64748B", "#A19EBE")
C_WAIT_BG = ("#E2E8F0", "#19172A")
C_RED = "#EF2B3B"
C_BLUE = "#1FA2F3"
C_ODDS_BG = ("#E2E8F0", "#19172A")
C_VIDEO_LETTERBOX = ("#DFE3EC", "#050410")
C_TEXT_MAIN = ("#0F172A", "#FFFFFF")
C_TEXT_SUB = ("#334155", "#CFCBEA")
C_TEXT_DIM = ("#64748B", "#8A87A8")


def _tk_color(c):
    if isinstance(c, (tuple, list)) and len(c) == 2:
        try:
            return c[0] if ctk.get_appearance_mode().lower() == "light" else c[1]
        except Exception:
            return c[1]
    return c


def _hex_to_rgb(hx):
    s = str(hx or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) >= 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except Exception:
            pass
    return (29, 32, 41)


_BADGE_CACHE_DIR = os.path.join(APP_DIR, ".sports_cache", "badges")
_BADGE_EXECUTOR = None

_COUNTRY_ISO2_MAP = {
    "italia": "it", "italy": "it", "ita": "it",
    "spagna": "es", "spain": "es", "esp": "es",
    "francia": "fr", "france": "fr", "fra": "fr",
    "germania": "de", "germany": "de", "ger": "de", "deu": "de",
    "inghilterra": "gb-eng", "england": "gb-eng", "regno unito": "gb", "united kingdom": "gb", "uk": "gb", "gbr": "gb",
    "scozia": "gb-sct", "scotland": "gb-sct", "galles": "gb-wls", "wales": "gb-wls",
    "portogallo": "pt", "portugal": "pt", "por": "pt",
    "olanda": "nl", "paesi bassi": "nl", "netherlands": "nl", "ned": "nl",
    "belgio": "be", "belgium": "be", "bel": "be",
    "svizzera": "ch", "switzerland": "ch", "sui": "ch",
    "austria": "at", "aut": "at",
    "polonia": "pl", "poland": "pl", "pol": "pl",
    "croazia": "hr", "croatia": "hr", "cro": "hr",
    "serbia": "rs", "srb": "rs",
    "grecia": "gr", "greece": "gr", "gre": "gr",
    "turchia": "tr", "turkey": "tr", "turkiye": "tr", "tur": "tr",
    "russia": "ru", "rus": "ru",
    "ucraina": "ua", "ukraine": "ua", "ukr": "ua",
    "svezia": "se", "sweden": "se", "swe": "se",
    "norvegia": "no", "norway": "no", "nor": "no",
    "danimarca": "dk", "denmark": "dk", "den": "dk",
    "finlandia": "fi", "finland": "fi", "fin": "fi",
    "repubblica ceca": "cz", "czech republic": "cz", "czechia": "cz", "cze": "cz",
    "slovacchia": "sk", "slovakia": "sk", "svk": "sk",
    "ungheria": "hu", "hungary": "hu", "hun": "hu",
    "romania": "ro", "rou": "ro",
    "bulgaria": "bg", "bul": "bg",
    "irlanda": "ie", "ireland": "ie", "irl": "ie",
    "stati uniti": "us", "united states": "us", "usa": "us",
    "canada": "ca", "can": "ca",
    "messico": "mx", "mexico": "mx", "mex": "mx",
    "brasile": "br", "brazil": "br", "bra": "br",
    "argentina": "ar", "arg": "ar",
    "cile": "cl", "chile": "cl", "chi": "cl",
    "colombia": "co", "col": "co",
    "uruguay": "uy", "uru": "uy",
    "peru": "pe", "perù": "pe",
    "ecuador": "ec", "ecu": "ec",
    "paraguay": "py", "par": "py",
    "venezuela": "ve", "ven": "ve",
    "australia": "au", "aus": "au",
    "nuova zelanda": "nz", "new zealand": "nz", "nzl": "nz",
    "giappone": "jp", "japan": "jp", "jpn": "jp",
    "corea del sud": "kr", "south korea": "kr", "korea": "kr", "kor": "kr",
    "cina": "cn", "china": "cn", "chn": "cn",
    "india": "in", "ind": "in",
    "kazakistan": "kz", "kazakhstan": "kz", "kaz": "kz",
    "marocco": "ma", "morocco": "ma", "mar": "ma",
    "egitto": "eg", "egypt": "eg", "egy": "eg",
    "nigeria": "ng", "nga": "ng",
    "senegal": "sn", "sen": "sn",
    "tunisia": "tn", "tun": "tn",
    "algeria": "dz", "alg": "dz",
    "sudafrica": "za", "south africa": "za", "rsa": "za",
    "arabia saudita": "sa", "saudi arabia": "sa", "saudi": "sa", "ksa": "sa",
    "israele": "il", "israel": "il", "israeli": "il", "isr": "il",
    "albania": "al", "albanian": "al", "alb": "al",
    "italian": "it", "spanish": "es", "french": "fr", "german": "de",
    "english": "gb-eng", "british": "gb", "scottish": "gb-sct", "welsh": "gb-wls",
    "portuguese": "pt", "dutch": "nl", "belgian": "be", "swiss": "ch",
    "austrian": "at", "polish": "pl", "croatian": "hr", "serbian": "rs",
    "greek": "gr", "turkish": "tr", "russian": "ru", "ukrainian": "ua",
    "swedish": "se", "norwegian": "no", "danish": "dk", "finnish": "fi",
    "czech": "cz", "slovak": "sk", "hungarian": "hu", "romanian": "ro",
    "bulgarian": "bg", "irish": "ie", "american": "us", "canadian": "ca",
    "mexican": "mx", "brazilian": "br", "argentine": "ar", "argentinian": "ar",
    "chilean": "cl", "colombian": "co", "uruguayan": "uy", "peruvian": "pe",
    "ecuadorian": "ec", "paraguayan": "py", "venezuelan": "ve", "australian": "au",
    "japanese": "jp", "korean": "kr", "chinese": "cn", "indian": "in",
    "kazakh": "kz", "moroccan": "ma", "egyptian": "eg", "nigerian": "ng",
    "senegalese": "sn", "tunisian": "tn", "algerian": "dz", "south african": "za",
    "bosnia": "ba", "bosnia and herzegovina": "ba", "bosnian": "ba", "bih": "ba",
    "montenegro": "me", "montenegrin": "me", "mne": "me",
    "kosovo": "xk", "kosovar": "xk", "kos": "xk",
    "macedonia": "mk", "north macedonia": "mk", "macedonian": "mk", "mkd": "mk",
    "slovenia": "si", "slovenian": "si", "slo": "si",
    "estonia": "ee", "estonian": "ee", "est": "ee",
    "latvia": "lv", "latvian": "lv", "lat": "lv",
    "lithuania": "lt", "lithuanian": "lt", "ltu": "lt",
    "iceland": "is", "icelandic": "is", "isl": "is",
    "cyprus": "cy", "cypriot": "cy", "cyp": "cy",
    "malta": "mt", "maltese": "mt", "mlt": "mt",
    "luxembourg": "lu", "luxembourgish": "lu", "lux": "lu",
    "georgia": "ge", "georgian": "ge", "geo": "ge",
    "armenia": "am", "armenian": "am", "arm": "am",
    "azerbaijan": "az", "azerbaijani": "az", "aze": "az",
    "belarus": "by", "belarusian": "by", "blr": "by",
    "moldova": "md", "moldovan": "md", "mda": "md",
    "qatar": "qa", "qatari": "qa", "qat": "qa",
    "uae": "ae", "united arab emirates": "ae", "emirati": "ae",
    "iran": "ir", "iranian": "ir", "iraq": "iq", "iraqi": "iq",
    "jordan": "jo", "jordanian": "jo", "thailand": "th", "thai": "th",
    "vietnam": "vn", "vietnamese": "vn", "indonesia": "id", "indonesian": "id",
    "malaysia": "my", "malaysian": "my", "singapore": "sg", "pakistan": "pk",
    "ghana": "gh", "ghanaian": "gh", "cameroon": "cm", "cameroonian": "cm",
    "ivory coast": "ci", "cote d ivoire": "ci", "kenya": "ke",
    "costa rica": "cr", "panama": "pa", "honduras": "hn", "jamaica": "jm",
    "bolivia": "bo", "bolivian": "bo", "northern ireland": "gb-nir",
}


import importlib.util

_LOCAL_LOGOS_ENGINE = None
_LOCAL_LOGOS_DIR = None
_LOCAL_PACK_DATA = None
_LOCAL_LOGOS_LOCK = threading.Lock()
_LOCAL_LOOKUP_CACHE = {}


def _get_local_logos_engine():
    """Carica logos_clean/logo_lookup.py (classe Logos) una sola volta (thread-safe)."""
    global _LOCAL_LOGOS_ENGINE, _LOCAL_LOGOS_DIR
    if _LOCAL_LOGOS_ENGINE is not None:
        return (_LOCAL_LOGOS_ENGINE if _LOCAL_LOGOS_ENGINE is not False else None), (_LOCAL_LOGOS_DIR or "")

    with _LOCAL_LOGOS_LOCK:
        if _LOCAL_LOGOS_ENGINE is not None:
            return (_LOCAL_LOGOS_ENGINE if _LOCAL_LOGOS_ENGINE is not False else None), (_LOCAL_LOGOS_DIR or "")

        dir_candidates = [
            os.path.join(APP_DIR, "logos_clean"),
            os.path.join(BUNDLE_DIR, "logos_clean"),
            os.path.join(PARENT_DIR, "logos_clean"),
            os.path.join(os.path.expanduser("~"), "Desktop", "logos_clean"),
            os.path.join(os.path.expanduser("~"), "Desktop", "loghi", "logos_clean"),
        ]
        for d in dir_candidates:
            mod_path = os.path.join(d, "logo_lookup.py")
            if os.path.isfile(mod_path):
                try:
                    spec = importlib.util.spec_from_file_location("vazn_logo_lookup", mod_path)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    eng = mod.Logos(d)
                    _LOCAL_LOGOS_DIR = d
                    _LOCAL_LOGOS_ENGINE = eng
                    return _LOCAL_LOGOS_ENGINE, _LOCAL_LOGOS_DIR
                except Exception:
                    pass

        _LOCAL_LOGOS_DIR = ""
        _LOCAL_LOGOS_ENGINE = False
        return None, ""


def _get_local_logos_pack():
    """Mantiene compatibilità con _resolve_country_iso2() leggendo logos_clean/index.json."""
    global _LOCAL_PACK_DATA
    if _LOCAL_PACK_DATA is not None:
        return _LOCAL_PACK_DATA, (_LOCAL_LOGOS_DIR or "")
    _, base_dir = _get_local_logos_engine()
    if base_dir:
        idx_p = os.path.join(base_dir, "index.json")
        if os.path.isfile(idx_p):
            try:
                with open(idx_p, encoding="utf-8") as f:
                    _LOCAL_PACK_DATA = json.load(f)
                return _LOCAL_PACK_DATA, base_dir
            except Exception:
                pass
    _LOCAL_PACK_DATA = {"teams": {}, "flags": {}, "athletes": {}}
    return _LOCAL_PACK_DATA, ""


def _pack_norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _sport_name_to_pack_slug(sport_name):
    sn = _pack_norm(sport_name)
    if any(k in sn for k in ("calcio", "soccer", "football")) and "usa" not in sn and "american" not in sn:
        return "soccer"
    if "basket" in sn or "nba" in sn:
        return "basketball"
    if "usa" in sn or "nfl" in sn or "american" in sn:
        return "american-football"
    if "hockey" in sn or "nhl" in sn:
        return "hockey"
    if "baseball" in sn or "mlb" in sn:
        return "baseball"
    if "rugby" in sn:
        return "rugby"
    if "tennis" in sn:
        return "tennis"
    if "cricket" in sn:
        return "cricket"
    if "motor" in sn or "f1" in sn or "moto" in sn:
        return "motorsport"
    if "volley" in sn or "pallavol" in sn:
        return "volleyball"
    if "pallaman" in sn or "handball" in sn:
        return "handball"
    return None


def _resolve_lookup_result(res, base_dir):
    if not res:
        return None
    p = str(res)
    if os.path.isfile(p):
        return p
    if base_dir:
        cand = os.path.join(base_dir, p.replace("/", os.sep))
        if os.path.isfile(cand):
            return cand
    return None


_TEAM_SEARCH_ALIASES = {
    "psg": ("paris saint germain", "paris sg"),
    "paris sg": ("paris saint germain", "psg"),
    "paris saint germain": ("psg", "paris sg"),
    "roma": ("as roma",),
    "as roma": ("roma",),
    "inter": ("inter milan", "internazionale", "fc internazionale"),
    "internazionale": ("inter", "inter milan"),
    "milan": ("ac milan",),
    "ac milan": ("milan",),
    "juve": ("juventus",),
    "juventus": ("juve",),
    "napoli": ("ssc napoli",),
    "lazio": ("ss lazio",),
    "barca": ("barcelona", "fc barcelona"),
    "barcelona": ("barca", "fc barcelona"),
    "real": ("real madrid",),
    "real madrid": ("real madrid cf",),
    "man utd": ("manchester united", "man united"),
    "man united": ("manchester united", "man utd"),
    "man city": ("manchester city",),
    "spurs": ("tottenham hotspur", "tottenham"),
    "bayern": ("bayern munich", "bayern monaco", "fc bayern munich"),
    "bayern monaco": ("bayern munich", "bayern"),
    "atletico": ("atletico madrid",),
    "lakers": ("los angeles lakers", "la lakers"),
    "celtics": ("boston celtics",),
    "warriors": ("golden state warriors",),
    "bulls": ("chicago bulls",),
    "knicks": ("new york knicks",),
    "heat": ("miami heat",),
    "nets": ("brooklyn nets",),
    "clippers": ("la clippers", "los angeles clippers"),
    "sixers": ("philadelphia 76ers",),
    "mavs": ("dallas mavericks",),
    "nuggets": ("denver nuggets",),
    "bucks": ("milwaukee bucks",),
    "suns": ("phoenix suns",),
    "thunder": ("oklahoma city thunder",),
    "olanda": ("netherlands", "holland"),
    "paesi bassi": ("netherlands",),
    "irlanda": ("republic of ireland", "ireland"),
    "bosnia": ("bosnia and herzegovina",),
    "costa d avorio": ("ivory coast",),
    "marsiglia": ("olympique marseille", "marseille"),
    "lione": ("olympique lyonnais", "lyon"),
    "lipsia": ("rb leipzig",),
    "stella rossa": ("crvena zvezda",),
    "fundacion cb canarias": ("cb canarias", "lenovo tenerife"),
    "illes balears palma futsal": ("palma futsal",),
    "vina albali valdepenas": ("vina albali valdepenas",),
}

_LOCAL_SPORT_TEAM_INDEX = {}


def _get_sport_team_map(eng, sport_slug):
    if not sport_slug or not hasattr(eng, "ix"):
        return {}
    cached = _LOCAL_SPORT_TEAM_INDEX.get(sport_slug)
    if cached is not None:
        return cached
    prefix = f"{sport_slug}:"
    teams_ix = (eng.ix or {}).get("teams") or {}
    smap = {}
    for k, rel in teams_ix.items():
        if k.startswith(prefix):
            smap[k[len(prefix):]] = rel
    _LOCAL_SPORT_TEAM_INDEX[sport_slug] = smap
    return smap


def _team_name_candidates(raw):
    q = str(raw or "").strip()
    if not q:
        return []
    out = [q]
    # Rimuovi parentesi es. "(W)", "(F)", "(U21)", "(SRL)"
    cleaned = re.sub(r"\([^)]*\)", " ", q).strip()
    if cleaned and cleaned not in out:
        out.append(cleaned)
    nk = _pack_norm(cleaned or q)
    if nk and nk not in out:
        out.append(nk)
    # Rimuovi suffissi giovanili / femminili / sigle club
    stripped = re.sub(r"\b(u\d{2}|women|femminile|fc|cf|ac|as|ss|ssc|sc|afc|cd|ud|sk|fk|bk|ca|cs|rc|cfc|srl|b)\b", " ", nk)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    if stripped and stripped not in out:
        out.append(stripped)
    for base in list(out):
        bn = _pack_norm(base)
        for al in _TEAM_SEARCH_ALIASES.get(bn, ()):
            if al not in out:
                out.append(al)
    return out


def _local_pack_lookup(section, *names, sport_name="", allow_fuzzy=True):
    """Interroga Logos.team / Logos.athlete / Logos.flag con cache O(1), alias & sport-scoping (mai bloccante su main thread con allow_fuzzy=False)."""
    eng, base_dir = _get_local_logos_engine()
    if eng is None:
        return None

    sport_slug = _sport_name_to_pack_slug(sport_name) if section == "teams" else None
    clean_names = tuple(str(n or "").strip() for n in names if str(n or "").strip())
    if not clean_names:
        return None

    ckey = (section, sport_slug, clean_names, bool(allow_fuzzy))
    cached = _LOCAL_LOOKUP_CACHE.get(ckey)
    if cached is not None:
        return cached or None
    if not allow_fuzzy:
        # Se esiste gia' in cache il risultato completo (fuzzy=True), riusalo subito!
        cached_full = _LOCAL_LOOKUP_CACHE.get((section, sport_slug, clean_names, True))
        if cached_full is not None:
            return cached_full or None

    # Costruisci candidati unici una sola volta (evita decine di lookup ridondanti!)
    uniq_cands = []
    seen_cands = set()
    for raw in clean_names:
        c_list = _team_name_candidates(raw) if section == "teams" else [raw]
        for c in c_list:
            cn = _pack_norm(c)
            if cn and cn not in seen_cands:
                seen_cands.add(cn)
                uniq_cands.append((c, cn))

    # 1) Match esatto / alias / suffisso univoco NELLO STESSO SPORT
    if section == "teams" and sport_slug:
        smap = _get_sport_team_map(eng, sport_slug)
        if smap:
            for _raw_c, cn in uniq_cands:
                rel = smap.get(cn)
                if rel:
                    abs_p = _resolve_lookup_result(rel, base_dir)
                    if abs_p:
                        _LOCAL_LOOKUP_CACHE[ckey] = abs_p
                        return abs_p
                if len(cn) >= 4 and " " not in cn:
                    suffix_hits = [r for k, r in smap.items() if k.endswith(" " + cn)]
                    if len(suffix_hits) == 1:
                        abs_p = _resolve_lookup_result(suffix_hits[0], base_dir)
                        if abs_p:
                            _LOCAL_LOOKUP_CACHE[ckey] = abs_p
                            return abs_p

    # 2) Passaggio veloce ESATTO (O(1) dict, zero difflib) su tutti i candidati
    for q, _cn in uniq_cands:
        try:
            res = None
            if section == "teams":
                if sport_slug:
                    res = eng.team(q, sport=sport_slug, fuzzy=False)
                if not res:
                    res = eng.team(q, fuzzy=False)
            elif section == "athletes":
                res = eng.athlete(q, fuzzy=False)
            elif section == "flags":
                res = eng.flag(q, fuzzy=False)
            abs_p = _resolve_lookup_result(res, base_dir)
            if abs_p:
                _LOCAL_LOOKUP_CACHE[ckey] = abs_p
                return abs_p
        except TypeError:
            # Compatibilita' con eventuale vecchio logo_lookup senza argomento fuzzy
            pass
        except Exception:
            continue

    # 3) Passaggio fuzzy (solo in background thread con allow_fuzzy=True, e max sui primi 2 candidati!)
    if allow_fuzzy:
        for q, _cn in uniq_cands[:2]:
            try:
                res = None
                if section == "teams":
                    res = eng.team(q, sport=sport_slug, fuzzy=True) if sport_slug else eng.team(q, fuzzy=True)
                elif section == "athletes":
                    res = eng.athlete(q, fuzzy=True)
                elif section == "flags":
                    res = eng.flag(q, fuzzy=True)
                abs_p = _resolve_lookup_result(res, base_dir)
                if abs_p:
                    _LOCAL_LOOKUP_CACHE[ckey] = abs_p
                    return abs_p
            except Exception:
                continue

    if len(_LOCAL_LOOKUP_CACHE) > 8000:
        _LOCAL_LOOKUP_CACHE.clear()
    _LOCAL_LOOKUP_CACHE[ckey] = ""
    return None


def _local_pack_athlete_nationality(*names):
    pack, _ = _get_local_logos_pack()
    sec = pack.get("athletes") or {}
    for raw in names:
        nk = _pack_norm(raw)
        if nk:
            nat = sec.get(nk + "|nationality")
            if nat:
                return str(nat)
    return ""

def _resolve_country_iso2(country_names):
    pack, _ = _get_local_logos_pack()
    flags_map = pack.get("flags") or {}
    for raw in (country_names or ()):
        s = str(raw or "").strip().lower()
        if not s:
            continue
        if s in _COUNTRY_ISO2_MAP:
            return _COUNTRY_ISO2_MAP[s]
        if len(s) == 2 and s.isalpha():
            return s
        nk = _pack_norm(s)
        if nk in _COUNTRY_ISO2_MAP:
            return _COUNTRY_ISO2_MAP[nk]
        # Prova la prima parola / prime due parole (es. "Albanian Division 1" -> "albanian" -> "al")
        words = nk.split()
        if len(words) >= 2:
            w2 = f"{words[0]} {words[1]}"
            if w2 in _COUNTRY_ISO2_MAP:
                return _COUNTRY_ISO2_MAP[w2]
        if words and words[0] in _COUNTRY_ISO2_MAP:
            return _COUNTRY_ISO2_MAP[words[0]]
        # Controlla se presente direttamente nella mappa bandiere del pack locale
        relp = flags_map.get(nk)
        if relp and "/_by_code/" in relp:
            return os.path.splitext(os.path.basename(relp))[0]
    return ""


_SPORT_ICON_FILES = {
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
_SPORT_CTK_CACHE = {}
_SPORT_TK_CACHE = {}


def _sport_icon_path(sport_id=None, sport_name=""):
    fn = _SPORT_ICON_FILES.get(sport_id)
    if not fn:
        sn = str(sport_name or "").lower()
        if "calcio" in sn or "foot" in sn or "socc" in sn:
            fn = "calcio.png"
        elif "basket" in sn:
            fn = "basket.png"
        elif "tennis" in sn:
            fn = "tennis.png"
        elif "motor" in sn or "f1" in sn or "moto" in sn:
            fn = "motorsport.png"
        elif "aussie" in sn:
            fn = "aussie_rules.png"
        elif "rugby" in sn:
            fn = "rugby.png"
        elif "nfl" in sn or "usa" in sn:
            fn = "football_usa.png"
        elif "cricket" in sn:
            fn = "cricket.png"
        elif "hockey" in sn:
            fn = "hockey.png"
        elif "badminton" in sn:
            fn = "badminton.png"
        elif "baseball" in sn:
            fn = "baseball.png"
        elif "volley" in sn or "pallavol" in sn:
            fn = "pallavolo.png"
        elif "box" in sn or "mma" in sn or "ufc" in sn or "combatt" in sn:
            fn = "combattimento.png"
        elif "cicl" in sn:
            fn = "ciclismo.png"
        elif "pallaman" in sn or "handball" in sn:
            fn = "pallamano.png"
        elif "golf" in sn:
            fn = "golf.png"
        elif "dart" in sn or "frecc" in sn:
            fn = "freccette.png"
        elif "atlet" in sn:
            fn = "atletica.png"
        else:
            fn = "altri.png"
    p = _resolve_asset(os.path.join("assets", "sports", fn))
    return p if os.path.isfile(p) else None


def _get_sport_ctk_icon(sport_id=None, sport_name="", size=(20, 20)):
    p = _sport_icon_path(sport_id, sport_name)
    if not p:
        return None
    key = (p, size)
    if key not in _SPORT_CTK_CACHE:
        try:
            im = Image.open(p).convert("RGBA")
            _SPORT_CTK_CACHE[key] = ctk.CTkImage(light_image=im, dark_image=im, size=size)
        except Exception:
            _SPORT_CTK_CACHE[key] = None
    return _SPORT_CTK_CACHE[key]


def _get_sport_tk_photo(sport_id=None, sport_name="", size=(42, 42)):
    p = _sport_icon_path(sport_id, sport_name)
    if not p:
        return None
    key = (p, size)
    if key not in _SPORT_TK_CACHE:
        try:
            im = Image.open(p).convert("RGBA").resize(size, _lanczos_resample())
            _SPORT_TK_CACHE[key] = ImageTk.PhotoImage(im)
        except Exception:
            _SPORT_TK_CACHE[key] = None
    return _SPORT_TK_CACHE[key]


def _badge_disk_path(cache_key):
    h = hashlib.md5(cache_key.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return os.path.join(_BADGE_CACHE_DIR, f"{h}.png")


def _pil_to_badge_png(raw_bytes, size=(32, 32), is_flag=False):
    im = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
    if is_flag:
        tw, th = size
        im = im.resize((tw, th), _lanczos_resample())
        mask = Image.new("L", (tw * 2, th * 2), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, tw * 2 - 1, th * 2 - 1], radius=8, fill=255)
        im.putalpha(mask.resize((tw, th), _lanczos_resample()))
        return im
    tw, th = size
    im.thumbnail((tw, th), _lanczos_resample())
    canvas = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    canvas.paste(im, ((tw - im.width) // 2, (th - im.height) // 2), im)
    return canvas


def _get_badge_executor():
    global _BADGE_EXECUTOR
    if _BADGE_EXECUTOR is None:
        from concurrent.futures import ThreadPoolExecutor
        _BADGE_EXECUTOR = ThreadPoolExecutor(max_workers=6, thread_name_prefix="vazn_badge")
    return _BADGE_EXECUTOR


def _lerp_hex(c1, c2, t):
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    u = max(0.0, min(1.0, float(t)))
    r = int(round(r1 + (r2 - r1) * u))
    g = int(round(g1 + (g2 - g1) * u))
    b = int(round(b1 + (b2 - b1) * u))
    return f"#{r:02x}{g:02x}{b:02x}"


_DEFAULT_PALETTE = {
    "C_BG_ROOT": C_BG_ROOT,
    "C_BG_SIDEBAR": C_BG_SIDEBAR,
    "C_BG_SIDEBAR_BOX": C_BG_SIDEBAR_BOX,
    "C_BG_SIDEBAR_SUB": C_BG_SIDEBAR_SUB,
    "C_BORDER_SIDEBAR_BOX": C_BORDER_SIDEBAR_BOX,
    "C_BG_HEADER": C_BG_HEADER,
    "C_BG_SURFACE": C_BG_SURFACE,
    "C_BG_SEC": C_BG_SEC,
    "C_BG_CARD": C_BG_CARD,
    "C_BG_CARD_HOVER": C_BG_CARD_HOVER,
    "C_BG_CARD_SEL": C_BG_CARD_SEL,
    "C_BG_CARD_LIVE": C_BG_CARD_LIVE,
    "C_BG_CARD_WAIT": C_BG_CARD_WAIT,
    "C_BG_INPUT": C_BG_INPUT,
    "C_BG_DROPDOWN": C_BG_DROPDOWN,
    "C_GROUP_HDR": C_GROUP_HDR,
    "C_SHADOW_OUTER": C_SHADOW_OUTER,
    "C_SHADOW_INNER": C_SHADOW_INNER,
    "C_BORDER": C_BORDER,
    "C_BORDER_SEC": C_BORDER_SEC,
    "C_BORDER_HOVER": C_BORDER_HOVER,
    "C_BORDER_GLOW": C_BORDER_GLOW,
    "C_ACCENT": C_ACCENT,
    "C_ACCENT_HOVER": C_ACCENT_HOVER,
    "C_ACCENT_SEL": C_ACCENT_SEL,
    "C_ACCENT_ALT": C_ACCENT_ALT,
    "C_ACCENT_LIGHT": C_ACCENT_LIGHT,
    "C_ON_ACCENT": C_ON_ACCENT,
    "C_LIVE": C_LIVE,
    "C_LIVE_DARK": C_LIVE_DARK,
    "C_LIVE_BG": C_LIVE_BG,
    "C_WAIT": C_WAIT,
    "C_WAIT_BG": C_WAIT_BG,
    "C_ODDS_BG": C_ODDS_BG,
    "C_VIDEO_LETTERBOX": C_VIDEO_LETTERBOX,
    "C_TEXT_MAIN": C_TEXT_MAIN,
    "C_TEXT_SUB": C_TEXT_SUB,
    "C_TEXT_DIM": C_TEXT_DIM,
}

_CUSTOM_THEME_CATEGORIES = (
    ("bg_root", "Sfondo Principale", "Sfondo app, area lista partite e area video", "C_BG_ROOT"),
    ("bg_sidebar", "Sidebar Sinistra", "Sfondo barra laterale categorie e filtri", "C_BG_SIDEBAR"),
    ("bg_sidebar_box", "Riquadri Interni Sidebar", "Sfondo dei box sport, brand e filtri nella sidebar", "C_BG_SIDEBAR_BOX"),
    ("bg_sidebar_sub", "Sotto-Riquadri Sidebar", "Sfondo dei sotto-box interni nella sidebar (es. Tipo)", "C_BG_SIDEBAR_SUB"),
    ("border_sidebar_box", "Bordi Riquadri Sidebar", "Colore bordo dei riquadri interni nella sidebar", "C_BORDER_SIDEBAR_BOX"),
    ("bg_header", "Barra Superiore (Top Bar)", "Sfondo barra ricerca e controlli in alto", "C_BG_HEADER"),
    ("bg_player_bar", "Player Bar Inferiore", "Sfondo barra fissa Pausa / Volume / Schermo Intero", "C_BG_SURFACE"),
    ("bg_card", "Card Partite & Menu", "Sfondo delle schede partita e dei riquadri", "C_BG_CARD"),
    ("bg_chip", "Chip Sport, Pillole VS & Inattivi", "Sfondo pillole inattive, chip sport e pillola VS", "C_BG_SEC"),
    ("bg_input", "Barra Ricerca & Input", "Sfondo barra di ricerca e menu a tendina", "C_BG_INPUT"),
    ("accent", "Pulsanti & Colore Accento", "Bottoni Guarda Ora, tab attive, slider e barra Hero", "C_ACCENT"),
    ("on_accent", "Testo sui Pulsanti Accento", "Colore scritte sopra i pulsanti viola/accento", "C_ON_ACCENT"),
    ("text_main", "Scritte Principali", "Nomi squadre, titoli e testi principali", "C_TEXT_MAIN"),
    ("text_sub", "Scritte Secondarie", "Competizioni, orari, etichette e testi attenuati", "C_TEXT_SUB"),
    ("border", "Bordi & Separatori", "Linee di bordo di card, sidebar, bottoni e player bar", "C_BORDER"),
    ("border_hover", "Bordo Hover Card", "Colore bordo evidenziato al passaggio del mouse", "C_BORDER_HOVER"),
    ("live", "Pallino & Badge LIVE", "Colore stato LIVE, pallino e punteggi in diretta", "C_LIVE"),
    ("wait", "Badge IN ATTESA / Prossimi", "Colore stato eventi futuri / in programma", "C_WAIT"),
)


def _normalize_hex_color(val):
    s = str(val or "").strip()
    if not s:
        return None
    if not s.startswith("#"):
        s = "#" + s
    if re.fullmatch(r"#[0-9a-fA-F]{6}", s):
        return s.upper()
    return None


def _apply_custom_palette_globals(custom_map):
    """Aggiorna le costanti globali C_* partendo da _DEFAULT_PALETTE + override utente."""
    g = globals()
    for k, v in _DEFAULT_PALETTE.items():
        g[k] = v
    if not isinstance(custom_map, dict) or not custom_map:
        return

    def _get(key):
        return _normalize_hex_color(custom_map.get(key))

    c = _get("bg_root")
    if c:
        g["C_BG_ROOT"] = (c, c)
        g["C_VIDEO_LETTERBOX"] = (_lerp_hex(c, "#000000", 0.22), _lerp_hex(c, "#000000", 0.22))
    c = _get("bg_sidebar")
    if c:
        g["C_BG_SIDEBAR"] = (c, c)
        if not _get("bg_sidebar_box"):
            bx = _lerp_hex(c, "#FFFFFF", 0.06)
            g["C_BG_SIDEBAR_BOX"] = (bx, bx)
        if not _get("bg_sidebar_sub"):
            sb = _lerp_hex(c, "#FFFFFF", 0.11)
            g["C_BG_SIDEBAR_SUB"] = (sb, sb)
    c = _get("bg_sidebar_box")
    if c:
        g["C_BG_SIDEBAR_BOX"] = (c, c)
    c = _get("bg_sidebar_sub")
    if c:
        g["C_BG_SIDEBAR_SUB"] = (c, c)
    c = _get("border_sidebar_box")
    if c:
        g["C_BORDER_SIDEBAR_BOX"] = (c, c)
    c = _get("bg_player_bar")
    if c:
        g["C_BG_SURFACE"] = (c, c)
    c = _get("bg_header")
    if c:
        g["C_BG_HEADER"] = (c, c)
        g["C_GROUP_HDR"] = (_lerp_hex(c, "#FFFFFF", 0.05), _lerp_hex(c, "#FFFFFF", 0.05))
    c = _get("bg_chip")
    if c:
        g["C_BG_SEC"] = (c, c)
        g["C_ODDS_BG"] = (c, c)
    c = _get("border_hover")
    if c:
        g["C_BORDER_HOVER"] = (c, c)
    c = _get("bg_card")
    if c:
        hov = _lerp_hex(c, "#FFFFFF", 0.10)
        sel = _lerp_hex(c, "#FFFFFF", 0.06)
        g["C_BG_CARD"] = (c, c)
        g["C_BG_CARD_LIVE"] = (c, c)
        g["C_BG_CARD_WAIT"] = (c, c)
        g["C_BG_CARD_HOVER"] = (hov, hov)
        g["C_BG_CARD_SEL"] = (sel, sel)
    c = _get("bg_input")
    if c:
        g["C_BG_INPUT"] = (c, c)
        g["C_BG_DROPDOWN"] = (_lerp_hex(c, "#FFFFFF", 0.06), _lerp_hex(c, "#FFFFFF", 0.06))
        g["C_ODDS_BG"] = (_lerp_hex(c, "#000000", 0.12), _lerp_hex(c, "#000000", 0.12))
    c = _get("accent")
    if c:
        hov = _lerp_hex(c, "#FFFFFF", 0.16)
        sel = _lerp_hex(c, "#000000", 0.15)
        lt = _lerp_hex(c, "#FFFFFF", 0.42)
        g["C_ACCENT"] = c
        g["C_ACCENT_HOVER"] = hov
        g["C_ACCENT_SEL"] = sel
        g["C_ACCENT_ALT"] = lt
        g["C_ACCENT_LIGHT"] = lt
        g["C_BORDER_HOVER"] = (c, c)
        g["C_BORDER_GLOW"] = (c, sel)
    c = _get("on_accent")
    if c:
        g["C_ON_ACCENT"] = c
    c = _get("text_main")
    if c:
        g["C_TEXT_MAIN"] = (c, c)
    c = _get("text_sub")
    if c:
        dim = _lerp_hex(c, _tk_color(g["C_BG_ROOT"]), 0.30)
        g["C_TEXT_SUB"] = (c, c)
        g["C_TEXT_DIM"] = (dim, dim)
    c = _get("border")
    if c:
        sec = _lerp_hex(c, _tk_color(g["C_BG_ROOT"]), 0.25)
        g["C_BORDER"] = (c, c)
        g["C_BORDER_SEC"] = (sec, sec)
    c = _get("live")
    if c:
        dk = _lerp_hex(c, "#000000", 0.22)
        bg_l = _lerp_hex(c, _tk_color(g["C_BG_ROOT"]), 0.78)
        g["C_LIVE"] = (c, c)
        g["C_LIVE_DARK"] = (dk, dk)
        g["C_LIVE_BG"] = (bg_l, bg_l)
    c = _get("wait")
    if c:
        bg_w = _lerp_hex(c, _tk_color(g["C_BG_ROOT"]), 0.75)
        g["C_WAIT"] = (c, c)
        g["C_WAIT_BG"] = (bg_w, bg_w)


def _format_live_badge_text(minute_str=""):
    ms = str(minute_str or "").strip()
    if not ms:
        return "● LIVE"
    # Evita duplicazioni tipo "LIVE Live" o "LIVE LIVE 64'"
    cleaned = re.sub(r"\blive\b", "", ms, flags=re.IGNORECASE).strip(" •-|:")
    if not cleaned:
        return "● LIVE"
    return f"● LIVE {cleaned}"


def _format_wait_badge_text(match):
    try:
        ms = int(match.get("match_date_ms") or 0)
        if ms > 0:
            diff_min = int((ms / 1000.0 - time.time()) // 60)
            if 0 <= diff_min < 60:
                return f"⏱ Tra {max(1, diff_min)}m"
            if 60 <= diff_min <= 180:
                return f"⏱ Tra {diff_min // 60}h{diff_min % 60:02d}"
    except Exception:
        pass
    return "⏱ ATTESA"


def _set_win_titlebar_theme(win, mode="Dark"):
    if not sys.platform.startswith("win") or win is None:
        return
    try:
        hwnd = get_root_hwnd(win)
        if not hwnd:
            return
        is_light = str(mode).lower().startswith("l") or "bianco" in str(mode).lower()
        val = ctypes.c_int(0 if is_light else 1)
        res = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        if res != 0:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass

VK_LBUTTON = 0x01
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001

if sys.platform.startswith("win"):
    user32 = ctypes.windll.user32
    GetAsyncKeyState = user32.GetAsyncKeyState
    SetWindowPos = user32.SetWindowPos

# Sport Categories (PBSportType)
SPORTS_PRIMARY = [
    (0, "Tutti", "🌐"),
    (1, "Calcio", "⚽"),
    (2, "Basket", "🏀"),
    (3, "Tennis", "🎾"),
]

SPORTS_MORE = [
    (7, "Motorsport", "🏎️"),
    (8, "Rugby", "🏉"),
    (9, "Football USA", "🏈"),
    (10, "Aussie Rules", "🏉"),
    (6, "Cricket", "🏏"),
    (11, "Hockey", "🏒"),
    (12, "Badminton", "🏸"),
    (4, "Baseball", "⚾"),
    (13, "Pallavolo", "🏐"),
    (14, "Combattimento", "🥊"),
    (15, "Ciclismo", "🚴"),
    (16, "Pallamano", "🤾"),
    (17, "Golf", "⛳"),
    (18, "Freccette", "🎯"),
    (19, "Atletica", "🏃"),
    (90, "Altri (Sci, Padel, Ippica, Scacchi...)", "🏅"),
]

ALL_SPORTS_MAP = {sid: (name, ico) for sid, name, ico in (SPORTS_PRIMARY + SPORTS_MORE)}

LANGUAGES_LIST = [
    ("Italiano", 8, "it"),
    ("English", 0, "en"),
    ("Español", 4, "es"),
    ("Français", 6, "fr"),
    ("Deutsch", 7, "de"),
    ("Português", 5, "pt"),
    ("Português (BR)", 43, "br"),
    ("Nederlands", 21, "nl"),
    ("Polski", 16, "pl"),
    ("Română", 17, "ro"),
    ("Türkçe", 24, "tr"),
    ("Pусский", 9, "ru"),
    ("日本語", 10, "ja"),
    ("한국어", 23, "ko"),
    ("简体中文", 1, "zh"),
    ("العربية", 36, "ar"),
]

SITE_REGION_MAP = {
    6: "VP",
    5: "Europa",
    2: "Global",
    3: "Asia",
    2001: "Global",
}

EVENT_TYPE_LABELS = {
    1: "Gol",
    101: "Gol",
    2: "Cartellino Giallo",
    106: "Cartellino Giallo",
    3: "Cartellino Rosso",
    107: "Cartellino Rosso",
    4: "Sostituzione",
    105: "Sostituzione",
    5: "Rigore Sbagliato",
    103: "Rigore Sbagliato",
    6: "Gol su Rigore",
    102: "Gol su Rigore",
    7: "Autogol",
    104: "Autogol",
    8: "Secondo Giallo (Espulsione)",
    108: "Secondo Giallo (Espulsione)",
    9: "Controllo VAR",
    109: "Controllo VAR",
    10001: "Calcio d'inizio",
    10002: "Fine Tempi Regolamentari",
    10003: "Intervallo",
    10004: "Inizio 2° Tempo",
    10005: "Fine Partita",
}

EVENT_TYPE_CANONICAL = {
    1: "goal", 101: "goal",
    2: "yellow_card", 106: "yellow_card",
    3: "red_card", 107: "red_card",
    4: "substitution", 105: "substitution",
    5: "penalty_missed", 103: "penalty_missed",
    6: "penalty_goal", 102: "penalty_goal",
    7: "own_goal", 104: "own_goal",
    8: "second_yellow", 108: "second_yellow",
    9: "var", 109: "var",
    10001: "period_start",
    10002: "period_end",
    10003: "halftime",
    10004: "period_start",
    10005: "period_end",
}

SPORT_EVENT_LABELS = {
    "goal": "Gol",
    "penalty_goal": "Gol su Rigore",
    "own_goal": "Autogol",
    "penalty_missed": "Rigore Sbagliato",
    "yellow_card": "Cartellino Giallo",
    "red_card": "Cartellino Rosso",
    "second_yellow": "Secondo Giallo (Espulsione)",
    "substitution": "Sostituzione",
    "var": "Controllo VAR",
    "injury": "Infortunio",
    "period_start": "Inizio Periodo",
    "period_end": "Fine Periodo",
    "halftime": "Intervallo",
    "kickoff": "Calcio d'inizio",
    "fulltime": "Fine Partita",
    "score_3pt": "Tripla (3 Punti)",
    "score_2pt": "Canestro (2 Punti)",
    "free_throw": "Tiro Libero",
    "foul": "Fallo",
    "timeout": "Timeout",
    "home_run": "Home Run",
    "strikeout": "Strikeout",
    "hit": "Battuta Valida",
    "run": "Punto Segnato",
    "pit_stop": "Pit Stop",
    "safety_car": "Safety Car",
    "red_flag": "Bandiera Rossa",
    "yellow_flag": "Bandiera Gialla",
    "green_flag": "Bandiera Verde",
    "checkered_flag": "Bandiera a Scacchi",
    "set_won": "Set Vinto",
    "break": "Break",
    "tiebreak": "Tiebreak",
    "set_point": "Set Point",
    "wicket": "Wicket",
    "boundary_4": "Boundary (4 Punti)",
    "boundary_6": "Boundary (6 Punti)",
    "180": "180 Punti!",
    "checkout": "Checkout",
    "penalty": "Penalità",
    "shot": "Tiro",
    "other": "Azione di gioco",
}


def _resolve_event_icon_name(ev_type="", label="", subtype=""):
    et = str(ev_type or "").strip().lower()
    st = str(subtype or "").strip().lower()
    lb = str(label or "").strip().lower()
    if et in ("penalty_goal",) or "rigore segnato" in lb or "gol su rigore" in lb:
        return "penalty_goal"
    if et in ("own_goal",) or "autogol" in lb:
        return "own_goal"
    if et in ("penalty_missed",) or "rigore sbagliato" in lb:
        return "penalty_missed"
    if et in ("second_yellow",) or "secondo giallo" in lb:
        return "second_yellow"
    if et in ("yellow_card",) or "giallo" in lb:
        return "yellow_card"
    if et in ("red_card",) or "rosso" in lb or "espuls" in lb:
        return "red_card"
    if et in ("substitution",) or "sostituz" in lb:
        return "substitution"
    if et in ("var",) or "var" in lb:
        return "var"
    if et in ("injury",) or "infortun" in lb:
        return "injury"
    if et in ("period_start", "period_end", "halftime") or any(k in lb for k in ("inizio", "fine", "intervallo", "kickoff")):
        return "whistle"
    if et in ("score_2pt", "score_3pt", "free_throw") or any(k in lb for k in ("tripla", "canestro", "tiro libero", "3pt", "2pt")):
        return "basketball"
    if et in ("timeout",) or "timeout" in lb:
        return "timeout"
    if et in ("home_run", "strikeout", "hit", "run") or any(k in lb for k in ("home run", "strikeout", "inning", "battuta")):
        return "baseball"
    if et in ("pit_stop",) or "pit" in lb:
        return "f1_pit"
    if et in ("safety_car", "yellow_flag") or "safety car" in lb or "bandiera gialla" in lb:
        return "flag_yellow"
    if et in ("red_flag",) or "bandiera rossa" in lb:
        return "flag_red"
    if et in ("green_flag",) or "bandiera verde" in lb:
        return "flag_green"
    if et in ("checkered_flag",) or "scacchi" in lb:
        return "flag_checkered"
    if et in ("set_won", "break", "tiebreak", "set_point") or any(k in lb for k in ("set vinto", "tiebreak", "break", "ace")):
        return "tennis"
    if et in ("wicket", "boundary_4", "boundary_6") or any(k in lb for k in ("wicket", "boundary")):
        return "cricket"
    if et in ("180", "checkout") or any(k in lb for k in ("180", "checkout")):
        return "darts"
    if "hockey" in st or "puck" in lb or "power play" in lb:
        return "hockey"
    if et == "goal" or "gol" in lb or "rete" in lb:
        return "goal"
    return "generic_event"

STAT_TYPE_LABELS = {
    100: "Possesso Palla (%)",
    101: "Attacchi",
    102: "Attacchi Pericolosi",
    103: "Calci d'Angolo",
    104: "Tiri Totali",
    105: "Tiri in Porta",
    106: "Tiri Fuori",
    107: "Tiri Fuori / Respinti",
    108: "Cartellini Rossi",
    109: "Cartellini Gialli",
    110: "Parate",
    111: "Falli",
    112: "Fuorigioco",
    155: "Punteggio / Azioni",
}

LIVE_FOOTBALL_STATUSES = {
    2, 3, 4, 5, 6, 7, 10,
    100, 101, 102, 103, 104, 105, 106, 107,
    200, 201, 202, 203, 204, 211, 212, 213, 214,
    300, 400, 600, 700, 800, 900, 1000, 1100,
    1200, 1300, 1400, 1500, 1600, 1700, 1800, 1900, 9000,
}
FINISHED_STATUSES = {8, 9, 10, 11, 12, 108, 109, 110, 199, 10000, 10001, 10002, 10101, 10102, 10103, 10404}
DELETED_STATUS = 10404


# =====================================================================
# WIN32 & ENGINE HELPERS
# =====================================================================
def get_root_hwnd(root_window):
    if not sys.platform.startswith("win"):
        return None
    root_window.update_idletasks()
    hwnd = user32.GetParent(root_window.winfo_id())
    return hwnd if hwnd else root_window.winfo_id()


def apply_win32_taskbar_icon(hwnd, ico_path):
    """Imposta HICON Big/Small ad alta risoluzione via Win32 LoadImageW + WM_SETICON."""
    if not sys.platform.startswith("win") or not hwnd or not ico_path or not os.path.isfile(ico_path):
        return
    try:
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010
        LR_DEFAULTSIZE = 0x00000040
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        SM_CXICON = 11
        SM_CYICON = 12
        SM_CXSMICON = 49
        SM_CYSMICON = 50

        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.SendMessageW.restype = ctypes.c_ssize_t

        big_w = max(48, int(user32.GetSystemMetrics(SM_CXICON) or 48))
        big_h = max(48, int(user32.GetSystemMetrics(SM_CYICON) or 48))
        sm_w = max(20, int(user32.GetSystemMetrics(SM_CXSMICON) or 20))
        sm_h = max(20, int(user32.GetSystemMetrics(SM_CYSMICON) or 20))

        load_big = max(big_w, big_h, 128)
        h_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, load_big, load_big, LR_LOADFROMFILE)
        if not h_big:
            h_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        h_small = user32.LoadImageW(None, ico_path, IMAGE_ICON, sm_w, sm_h, LR_LOADFROMFILE)
        if not h_small:
            h_small = h_big

        if h_big:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_big)
        if h_small:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_small)
    except Exception:
        pass


def apply_windows_enterprise_integration(root_window):
    if not sys.platform.startswith("win"):
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass
    try:
        hwnd = get_root_hwnd(root_window)
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        value = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(value), ctypes.sizeof(value)
        )
        SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
    except Exception:
        pass


def bind_vlc_runtime(vlc_dir):
    if not vlc_dir or not os.path.isdir(vlc_dir):
        return None
    dll_path = os.path.join(vlc_dir, "libvlc.dll")
    plugins_path = os.path.join(vlc_dir, "plugins")
    if not os.path.isfile(dll_path):
        return None

    os.environ["PYTHON_VLC_MODULE_PATH"] = vlc_dir
    os.environ["PYTHON_VLC_LIB_PATH"] = dll_path
    if os.path.isdir(plugins_path):
        os.environ["VLC_PLUGIN_PATH"] = plugins_path
    os.environ["PATH"] = vlc_dir + os.pathsep + os.environ.get("PATH", "")

    if hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(vlc_dir)
        except Exception:
            pass

    try:
        return vlc.Instance(
            "--no-video-title-show",
            "--network-caching=1800",
            "--live-caching=1800",
            "--drop-late-frames",
            "--skip-frames",
            "--no-mouse-events",
            "--no-keyboard-events",
            "--quiet",
        )
    except Exception:
        return None


def find_mpv_executable(custom_dir=None):
    candidates = []
    if custom_dir:
        candidates.append(os.path.join(custom_dir, "mpv.exe"))
    for d in VENDOR_MPV_DIRS:
        if os.path.isdir(d):
            candidates.append(os.path.join(d, "mpv.exe"))
            try:
                for sub in os.listdir(d):
                    sub_p = os.path.join(d, sub)
                    if os.path.isdir(sub_p):
                        candidates.append(os.path.join(sub_p, "mpv.exe"))
            except Exception:
                pass
    which_mpv = shutil.which("mpv")
    if which_mpv:
        candidates.append(which_mpv)
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


# =====================================================================
# DECODIFICATORE PROTOBUF PURO + ROT47 + AES-256-CBC SIGNING
# =====================================================================
def rot47(s):
    if not s:
        return ""
    out = []
    for ch in s:
        o = ord(ch)
        if 33 <= o <= 126:
            out.append(chr(33 + ((o + 14) % 94)))
        else:
            out.append(ch)
    return "".join(out)


def en_cbc_str(val):
    if not isinstance(val, str):
        val = json.dumps(val, separators=(",", ":"))
    raw = val.encode("utf-8")
    pad_len = 16 - (len(raw) % 16)
    padded = raw + bytes([pad_len] * pad_len)
    cipher = AES.new(AES_KEY, AES.MODE_CBC, iv=AES_IV)
    return cipher.encrypt(padded).hex()


def _read_varint(buf, pos):
    res = 0
    shift = 0
    n = len(buf)
    while pos < n:
        b = buf[pos]
        pos += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, pos
        shift += 7
    return res, pos


def pb_decode(buf):
    """Decodifica un messaggio Protobuf wire-format in {field_num: [(wire_type, val), ...]}."""
    fields = {}
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        fnum = tag >> 3
        wt = tag & 0x07
        if fnum == 0:
            break
        if wt == 0:
            val, pos = _read_varint(buf, pos)
        elif wt == 1:
            val = buf[pos:pos + 8]
            pos += 8
        elif wt == 2:
            length, pos = _read_varint(buf, pos)
            val = buf[pos:pos + length]
            pos += length
        elif wt == 5:
            val = buf[pos:pos + 4]
            pos += 4
        else:
            break
        fields.setdefault(fnum, []).append((wt, val))
    return fields


def pb_int(fields, num, default=0, signed=False):
    items = fields.get(num)
    if not items:
        return default
    wt, val = items[-1]
    if wt != 0:
        return default
    if signed and val >= (1 << 63):
        return val - (1 << 64)
    return val


def pb_bool(fields, num, default=False):
    items = fields.get(num)
    if not items:
        return default
    return bool(items[-1][1])


def pb_str(fields, num, default=""):
    items = fields.get(num)
    if not items:
        return default
    wt, val = items[-1]
    if wt == 2 and isinstance(val, (bytes, bytearray)):
        return val.decode("utf-8", errors="ignore")
    return default


def pb_bytes(fields, num, default=b""):
    items = fields.get(num)
    if not items:
        return default
    wt, val = items[-1]
    return bytes(val) if wt == 2 else default


def pb_msg(fields, num):
    raw = pb_bytes(fields, num, b"")
    return pb_decode(raw) if raw else {}


def pb_repeated_msg(fields, num):
    out = []
    for wt, val in fields.get(num, []):
        if wt == 2 and val:
            out.append(pb_decode(val))
    return out


def pb_repeated_str(fields, num):
    out = []
    for wt, val in fields.get(num, []):
        if wt == 2:
            out.append(val.decode("utf-8", errors="ignore"))
    return out


def pb_map_int_str(fields, num):
    out = {}
    for entry in pb_repeated_msg(fields, num):
        k = pb_int(entry, 1, 0, signed=True)
        v = pb_str(entry, 2, "")
        out[k] = v
    return out


def pb_map_str_str(fields, num):
    out = {}
    for entry in pb_repeated_msg(fields, num):
        k = pb_str(entry, 1, "")
        v = pb_str(entry, 2, "")
        if k:
            out[k] = v
    return out


def _norm_text(s):
    """Normalizza testi multi-lingua (rimuove accenti e punteggiatura superflua)."""
    if not s:
        return ""
    txt = unicodedata.normalize("NFKD", str(s))
    txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
    txt = re.sub(r"[^a-zA-Z0-9\u0400-\u04ff\u0600-\u06ff\u4e00-\u9fff]+", " ", txt.lower())
    return " ".join(txt.split())


NATION_ALIASES = {
    "italy": ["italia", "ita"],
    "italia": ["italy", "ita"],
    "england": ["inghilterra", "uk", "great britain"],
    "inghilterra": ["england"],
    "spain": ["spagna", "espana"],
    "spagna": ["spain", "espana"],
    "france": ["francia"],
    "francia": ["france"],
    "germany": ["germania", "deutschland"],
    "germania": ["germany", "deutschland"],
    "portugal": ["portogallo"],
    "portogallo": ["portugal"],
    "netherlands": ["olanda", "paesi bassi", "holland"],
    "olanda": ["netherlands", "paesi bassi"],
    "paesi bassi": ["netherlands", "olanda"],
    "belgium": ["belgio", "belgique"],
    "belgio": ["belgium"],
    "switzerland": ["svizzera", "suisse", "schweiz"],
    "svizzera": ["switzerland"],
    "brazil": ["brasile", "brasil"],
    "brasile": ["brazil", "brasil"],
    "martinique": ["martinica"],
    "martinica": ["martinique"],
    "curacao": ["curacao"],
    "usa": ["united states", "stati uniti"],
    "united states": ["usa", "stati uniti"],
    "stati uniti": ["usa", "united states"],
    "mexico": ["messico"],
    "messico": ["mexico"],
    "croatia": ["croazia", "hrvatska"],
    "croazia": ["croatia"],
    "poland": ["polonia", "polska"],
    "polonia": ["poland"],
    "sweden": ["svezia"],
    "svezia": ["sweden"],
    "norway": ["norvegia"],
    "norvegia": ["norway"],
    "denmark": ["danimarca"],
    "danimarca": ["denmark"],
    "scotland": ["scozia"],
    "scozia": ["scotland"],
    "wales": ["galles"],
    "galles": ["wales"],
    "ireland": ["irlanda"],
    "irlanda": ["ireland"],
    "greece": ["grecia"],
    "grecia": ["greece"],
    "turkey": ["turchia", "turkiye"],
    "turchia": ["turkey", "turkiye"],
    "ukraine": ["ucraina"],
    "ucraina": ["ukraine"],
    "japan": ["giappone"],
    "giappone": ["japan"],
    "south korea": ["corea del sud", "korea republic"],
    "corea del sud": ["south korea", "korea republic"],
    "morocco": ["marocco"],
    "marocco": ["morocco"],
    "egypt": ["egitto"],
    "egitto": ["egypt"],
    "ivory coast": ["costa d avorio", "cote d ivoire"],
    "costa d avorio": ["ivory coast", "cote d ivoire"],
    "south africa": ["sudafrica"],
    "sudafrica": ["south africa"],
    "chile": ["cile"],
    "cile": ["chile"],
}


def expand_term_variants(term):
    n = _norm_text(term)
    if not n:
        return []
    out = [n]
    for alias in NATION_ALIASES.get(n, ()):
        na = _norm_text(alias)
        if na and na not in out:
            out.append(na)
    for alias in _TEAM_SEARCH_ALIASES.get(n, ()):
        na = _norm_text(alias)
        if na and na not in out:
            out.append(na)
    return out


def term_matches_hay(term_variants, hay_norm):
    if not hay_norm:
        return False
    for tv in term_variants:
        if not tv:
            continue
        if len(tv) <= 3:
            if re.search(rf"(?<!\w){re.escape(tv)}(?!\w)", hay_norm):
                return True
        elif tv in hay_norm:
            return True
    return False


def pick_localized_name(name_map, lang_id=8):
    if not name_map:
        return ""
    for key in (lang_id, 0, 8, 4, 6, 7):
        if key in name_map and name_map[key]:
            return name_map[key]
    for v in name_map.values():
        if v:
            return v
    return ""


def decode_fctv_url(enc_str):
    """Decodifica URL stream offuscati con ROT47 (+ eventuale prefisso 8 char)."""
    if not enc_str:
        return ""
    raw = str(enc_str).strip()
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw
    dec = rot47(raw).strip()
    if dec.startswith("http://") or dec.startswith("https://"):
        return dec
    if len(dec) > 8 and (dec[8:].startswith("http://") or dec[8:].startswith("https://")):
        return dec[8:]
    idxs = [i for i in (dec.find("https://"), dec.find("http://")) if i >= 0]
    if idxs:
        return dec[min(idxs):]
    return dec[8:] if len(dec) > 8 else dec


def _build_cdn_url(domain_or_url, token_prefix, base_path):
    u = decode_fctv_url(domain_or_url).strip()
    if not u or not u.startswith("http"):
        return ""
    pu = urllib.parse.urlsplit(u)
    path_part = pu.path or ""
    if not path_part or path_part == "/":
        tp = "" if (not token_prefix or base_path.startswith("/token-")) else token_prefix
        return f"{pu.scheme}://{pu.netloc}{tp}{base_path}"
    full_path = path_part + (f"?{pu.query}" if pu.query else "")
    tp = "" if (not token_prefix or full_path.startswith("/token-")) else token_prefix
    return f"{pu.scheme}://{pu.netloc}{tp}{full_path}"


def merge_http_headers(base_headers, extra_headers=None):
    """Unisce header HTTP evitando duplicati case-insensitive (es. Referer/referer)."""
    merged = {}
    key_map = {}
    for src in (base_headers or {}, extra_headers or {}):
        for k, v in src.items():
            if not k or v is None:
                continue
            val = str(v).strip()
            if not val:
                continue
            lk = str(k).strip().lower()
            if lk in key_map:
                merged.pop(key_map[lk], None)
            canon = "Referer" if lk == "referer" else ("Origin" if lk == "origin" else ("User-Agent" if lk == "user-agent" else str(k).strip()))
            key_map[lk] = canon
            merged[canon] = val
    return merged


# =====================================================================
# PROXY STREAM LOCALE ANTI-CORS/REFERER (HLS + FLV/TS + AUTO FAILOVER)
# =====================================================================
class _DaemonThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class VaznHLSProxy:
    def __init__(self, dvr_window_minutes=30.0, dvr_max_gb=2.0):
        self.candidates = []
        self.custom_headers = {}
        self.mode = "hls"
        self.csl_salt = "00"
        self.continent = "EU"
        self.country_code = "IT"
        self.session = requests.Session()
        self.session.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=32))
        self.session.mount("http://", HTTPAdapter(pool_connections=16, pool_maxsize=32))
        self.dvr = DvrSegmentStore(window_minutes=dvr_window_minutes, max_gb=dvr_max_gb)
        self.server = None
        self.port = 0
        self.active_index = 0
        self._start_server()

    def set_geo(self, continent, country_code):
        if continent:
            self.continent = str(continent).strip().upper()[:4]
        if country_code:
            self.country_code = str(country_code).strip().upper()[:4]

    @staticmethod
    def _decode_ctu_param(raw_val):
        if not raw_val:
            return ""
        s = urllib.parse.unquote(str(raw_val).strip())
        if len(s) <= 8:
            return ""
        body = codecs.decode(s[8:], "rot_13")
        pad = (-len(body)) % 4
        if pad:
            body += "=" * pad
        return base64.b64decode(body).decode("utf-8", errors="replace")

    def _resolve_ctu_candidates(self, seg_url):
        try:
            pu = urllib.parse.urlsplit(seg_url)
            qs = urllib.parse.parse_qs(pu.query, keep_blank_values=True)
            ctump_raw = (qs.get("_ctump") or [""])[0]
            ctuph_raw = (qs.get("_ctuph") or [""])[0]
            if not ctump_raw or not ctuph_raw:
                return [seg_url]
            ctump_dec = self._decode_ctu_param(ctump_raw)
            ctuph_dec = self._decode_ctu_param(ctuph_raw)
            if not ctump_dec or not ctuph_dec or not ctuph_dec.startswith("/"):
                return [seg_url]

            entries = []
            for item in ctump_dec.split(","):
                item = item.strip()
                if ":" not in item or "@" not in item:
                    continue
                ccode, rest = item.split(":", 1)
                _ctype, domain = rest.split("@", 1)
                ccode = ccode.strip().upper()
                domain = domain.strip()
                if domain:
                    entries.append((ccode, domain))
            if not entries:
                return [seg_url]

            exact_cc = f"{self.continent}-{self.country_code}"

            def _rank(item):
                cc = item[0]
                if cc == exact_cc:
                    return 0
                if cc == self.continent:
                    return 1
                if cc == "WW":
                    return 2
                return 3

            entries.sort(key=_rank)
            seen_doms = set()
            out = []
            for _cc, dom in entries:
                if dom in seen_doms:
                    continue
                seen_doms.add(dom)
                raw_ctu = f"https://{dom}{ctuph_dec}"
                cu = urllib.parse.urlsplit(raw_ctu)
                fname = cu.path.rsplit("/", 1)[-1]
                q_items = urllib.parse.parse_qsl(cu.query, keep_blank_values=True)
                ver = next((v for k, v in q_items if k == "_ver"), "")
                s2_sig = hashlib.md5(f"{fname},{ver},{self.csl_salt}".encode("utf-8")).hexdigest()
                q_items = [(k, v) for k, v in q_items if k != "_s2"]
                q_items.append(("_s2", s2_sig))
                signed_ctu = urllib.parse.urlunsplit((
                    cu.scheme, cu.netloc, cu.path, urllib.parse.urlencode(q_items), ""
                ))
                out.append(signed_ctu)
            out.append(seg_url)
            return out
        except Exception:
            return [seg_url]

    def _start_server(self):
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _safe_write(self, data):
                try:
                    self.wfile.write(data)
                    return True
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
                    return False

            def _send_cors_headers(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "*")

            def _req_base_url(self):
                host_hdr = (self.headers.get("Host") or "").strip()
                if host_hdr:
                    return f"http://{host_hdr}"
                return f"http://127.0.0.1:{proxy.port}"

            def do_OPTIONS(self):
                self.send_response(204)
                self._send_cors_headers()
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                base_host = self._req_base_url()
                if parsed.path == "/live.m3u8":
                    try:
                        m3u8_txt = proxy.fetch_master_or_media(base_host_url=base_host)
                        data = m3u8_txt.encode("utf-8")
                        self.send_response(200)
                        self._send_cors_headers()
                        self.send_header("Content-Type", "application/vnd.apple.mpegurl; charset=utf-8")
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        self._safe_write(data)
                    except Exception:
                        try:
                            self.send_error(502, "Stream unavailable")
                        except Exception:
                            pass
                elif parsed.path == "/sub.m3u8":
                    qs = urllib.parse.parse_qs(parsed.query)
                    target = qs.get("u", [""])[0]
                    if not target:
                        self.send_error(400, "Missing url")
                        return
                    try:
                        m3u8_txt = proxy.fetch_and_rewrite(target, base_host_url=base_host)
                        data = m3u8_txt.encode("utf-8")
                        self.send_response(200)
                        self._send_cors_headers()
                        self.send_header("Content-Type", "application/vnd.apple.mpegurl; charset=utf-8")
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        self._safe_write(data)
                    except Exception:
                        try:
                            self.send_error(502, "Sub playlist unavailable")
                        except Exception:
                            pass
                elif parsed.path == "/seg":
                    qs = urllib.parse.parse_qs(parsed.query)
                    target = qs.get("u", [""])[0]
                    if not target:
                        self.send_error(400, "Missing seg url")
                        return
                    seg_cands = proxy._resolve_ctu_candidates(target)
                    last_seg_err = None
                    for seg_u in seg_cands:
                        try:
                            r = proxy.session.get(seg_u, headers=proxy.req_headers(), timeout=(4, 10))
                            if r.status_code != 200 or not r.content:
                                last_seg_err = f"HTTP {r.status_code}"
                                continue
                            ctype = (r.headers.get("Content-Type") or "video/mp2t")
                            low_c = ctype.lower()
                            if "text/html" in low_c:
                                head_s = r.content[:64].lstrip().lower()
                                if head_s.startswith((b"<!doctype", b"<html", b"<head")):
                                    last_seg_err = "HTML block"
                                    continue
                            content = r.content
                            self.send_response(200)
                            self._send_cors_headers()
                            self.send_header("Content-Type", ctype if "video/" in low_c or "octet-stream" in low_c else "video/mp2t")
                            self.send_header("Content-Length", str(len(content)))
                            self.end_headers()
                            self._safe_write(content)
                            return
                        except Exception as e:
                            last_seg_err = e
                    try:
                        self.send_error(502, f"Segment failed: {last_seg_err}")
                    except Exception:
                        pass
                elif parsed.path == "/dvr":
                    qs = urllib.parse.parse_qs(parsed.query)
                    target = qs.get("u", [""])[0]
                    try:
                        sid = int(qs.get("s", ["0"])[0])
                        seq = int(qs.get("seq", ["0"])[0])
                    except Exception:
                        sid, seq = 0, 0
                    content = proxy.dvr.read_cached_segment(sid, seq) if sid and seq else None
                    ctype = "video/mp2t"
                    if content is None:
                        if not target:
                            self.send_error(400, "Missing dvr segment url")
                            return
                        seg_cands = proxy._resolve_ctu_candidates(target)
                        last_seg_err = None
                        for seg_u in seg_cands:
                            try:
                                r = proxy.session.get(seg_u, headers=proxy.req_headers(), timeout=(4, 10))
                                if r.status_code != 200 or not r.content:
                                    last_seg_err = f"HTTP {r.status_code}"
                                    continue
                                raw_ct = (r.headers.get("Content-Type") or "video/mp2t")
                                low_c = raw_ct.lower()
                                if "text/html" in low_c:
                                    head_s = r.content[:64].lstrip().lower()
                                    if head_s.startswith((b"<!doctype", b"<html", b"<head")):
                                        last_seg_err = "HTML block"
                                        continue
                                content = r.content
                                ctype = raw_ct if "video/" in low_c or "octet-stream" in low_c else "video/mp2t"
                                if sid and seq:
                                    proxy.dvr.store_segment_bytes(sid, seq, content)
                                break
                            except Exception as e:
                                last_seg_err = e
                        if content is None:
                            try:
                                self.send_error(502, f"DVR segment failed: {last_seg_err}")
                            except Exception:
                                pass
                            return
                    total_len = len(content)
                    range_hdr = self.headers.get("Range")
                    if range_hdr and range_hdr.lower().startswith("bytes="):
                        try:
                            spec = range_hdr.split("=", 1)[1].split(",", 1)[0].strip()
                            start_s, end_s = spec.split("-", 1)
                            start = int(start_s) if start_s else 0
                            end = int(end_s) if end_s else total_len - 1
                            end = min(end, total_len - 1)
                            if 0 <= start <= end < total_len:
                                chunk = content[start:end + 1]
                                self.send_response(206)
                                self._send_cors_headers()
                                self.send_header("Accept-Ranges", "bytes")
                                self.send_header("Content-Range", f"bytes {start}-{end}/{total_len}")
                                self.send_header("Content-Type", ctype)
                                self.send_header("Content-Length", str(len(chunk)))
                                self.end_headers()
                                self._safe_write(chunk)
                                return
                        except Exception:
                            pass
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(total_len))
                    self.end_headers()
                    self._safe_write(content)
                elif parsed.path == "/dvr/status":
                    payload = json.dumps(proxy.dvr.get_status(), ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self._safe_write(payload)
                elif parsed.path == "/stream":
                    if not proxy.candidates:
                        self.send_error(404, "No active stream")
                        return
                    last_err = None
                    for offset in range(len(proxy.candidates)):
                        idx = (proxy.active_index + offset) % len(proxy.candidates)
                        target = proxy.candidates[idx]
                        r = None
                        try:
                            r = proxy.session.get(target, headers=proxy.req_headers(), stream=True, timeout=(5, 15))
                            r.raise_for_status()
                            ctype = r.headers.get("Content-Type", "application/octet-stream")
                            if "text/html" in ctype.lower():
                                raise ValueError("HTML block response")
                            proxy.active_index = idx
                            self.send_response(200)
                            self._send_cors_headers()
                            self.send_header("Content-Type", ctype)
                            self.send_header("Cache-Control", "no-cache")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            self.close_connection = True
                            for chunk in r.iter_content(chunk_size=32768):
                                if not chunk:
                                    continue
                                if not self._safe_write(chunk):
                                    break
                            return
                        except Exception as e:
                            last_err = e
                        finally:
                            if r is not None:
                                try:
                                    r.close()
                                except Exception:
                                    pass
                    try:
                        self.send_error(502, f"Live stream unavailable: {last_err}")
                    except Exception:
                        pass
                elif parsed.path == "/cast-player":
                    qs = urllib.parse.parse_qs(parsed.query)
                    kind = (qs.get("kind", ["hls"])[0] or "hls").strip().lower()
                    title = (qs.get("title", ["VAZN Live"])[0] or "VAZN Live").strip()
                    is_hls = kind != "ts"
                    stream_u = f"{base_host}/live.m3u8" if is_hls else f"{base_host}/live.ts"
                    html_bytes = build_cast_player_html(stream_u, title=title, is_hls=is_hls).encode("utf-8")
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html_bytes)))
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self._safe_write(html_bytes)
                else:
                    self.send_error(404)

            def log_message(self, format, *args):
                pass

        self.server = _DaemonThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def get_local_lan_ip(peer_ip=None):
        target = peer_ip or "8.8.8.8"
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            pass
        finally:
            try:
                s.close()
            except Exception:
                pass
        return "127.0.0.1"

    def make_lan_url(self, local_url, peer_ip=None):
        lan_ip = self.get_local_lan_ip(peer_ip)
        if not local_url:
            return local_url
        return local_url.replace("127.0.0.1", lan_ip).replace("localhost", lan_ip)

    def req_headers(self):
        return merge_http_headers({"User-Agent": USER_AGENT, "Accept": "*/*"}, self.custom_headers)

    def _rewrite_playlist_text(self, text, base_url, base_host_url=None):
        if "#EXTM3U" not in text:
            raise ValueError("Not an M3U8 playlist")
        host_base = (base_host_url or f"http://127.0.0.1:{self.port}").rstrip("/")
        is_master = "#EXT-X-STREAM-INF" in text or "#EXT-X-MEDIA:" in text
        if not is_master:
            return self.dvr.ingest_media_playlist(text, base_url, host_base)
        out = []
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("#"):
                if 'URI="' in s:
                    def _rep(m):
                        abs_u = urllib.parse.urljoin(base_url, m.group(1))
                        clean_path = abs_u.split("?", 1)[0].lower()
                        if clean_path.endswith(".m3u8"):
                            return f'URI="{host_base}/sub.m3u8?u={urllib.parse.quote(abs_u, safe="")}"'
                        return f'URI="{host_base}/seg?u={urllib.parse.quote(abs_u, safe="")}"'
                    s = re.sub(r'URI="([^"]+)"', _rep, s)
                out.append(s)
            else:
                abs_u = urllib.parse.urljoin(base_url, s)
                out.append(f"{host_base}/sub.m3u8?u={urllib.parse.quote(abs_u, safe='')}")
        return "\n".join(out) + "\n"

    def prepare_stream(self, candidate_urls, headers=None):
        """Valida i CDN candidati rilevando HLS vs FLV/TS e prepara URL locale."""
        self.candidates = [u for u in candidate_urls if u]
        self.custom_headers = dict(headers or {})
        self.active_index = 0
        self.dvr.reset_session()
        if not self.candidates:
            raise RuntimeError("Nessun URL stream candidato disponibile")

        req_hdrs = self.req_headers()
        last_err = None
        for idx, cand in enumerate(self.candidates):
            r = None
            try:
                r = self.session.get(cand, headers=req_hdrs, stream=True, timeout=(4, 7))
                r.raise_for_status()
                ctype = (r.headers.get("Content-Type") or "").lower()
                peek = b""
                for chunk in r.iter_content(chunk_size=4096):
                    if chunk:
                        peek += chunk
                        if len(peek) >= 2048:
                            break
                if not peek and not ("mpegurl" in ctype or "video/" in ctype):
                    raise ValueError("Risposta vuota dal server CDN")

                head_txt = peek[:1024].decode("utf-8", errors="ignore").lstrip()
                low_head = head_txt.lower()
                is_m3u8_body = "#EXTM3U" in head_txt
                if (not is_m3u8_body) and ("text/html" in ctype or low_head.startswith("<!doctype") or low_head.startswith("<html")):
                    raise ValueError("Il CDN ha restituito una pagina di blocco HTML")
                if low_head.startswith("{") and ("\"error\"" in low_head or "\"code\"" in low_head):
                    raise ValueError("Il CDN ha restituito un errore JSON")

                self.active_index = idx
                is_hls = (
                    is_m3u8_body
                    or "mpegurl" in ctype
                    or urllib.parse.urlsplit(cand).path.lower().endswith(".m3u8")
                )
                if is_hls:
                    self.mode = "hls"
                    rnd = random.randint(1000, 999999)
                    return f"http://127.0.0.1:{self.port}/live.m3u8?r={rnd}", "hls"

                self.mode = "passthrough"
                rnd = random.randint(1000, 999999)
                return f"http://127.0.0.1:{self.port}/stream?r={rnd}", "passthrough"
            except Exception as e:
                last_err = e
            finally:
                if r is not None:
                    try:
                        r.close()
                    except Exception:
                        pass

        raise RuntimeError(f"Nessun server CDN raggiungibile ({last_err})")

    def set_stream(self, candidate_urls, headers=None):
        self.candidates = [u for u in candidate_urls if u]
        self.custom_headers = dict(headers or {})
        self.active_index = 0
        self.mode = "hls"
        return f"http://127.0.0.1:{self.port}/live.m3u8?r={random.randint(1000, 999999)}"

    def fetch_and_rewrite(self, url, base_host_url=None):
        r = self.session.get(url, headers=self.req_headers(), timeout=(4, 8))
        r.raise_for_status()
        return self._rewrite_playlist_text(r.text, url, base_host_url=base_host_url)

    def fetch_master_or_media(self, base_host_url=None):
        last_err = None
        if not self.candidates:
            raise RuntimeError("Nessun URL stream disponibile")
        for offset in range(len(self.candidates)):
            idx = (self.active_index + offset) % len(self.candidates)
            try:
                res = self.fetch_and_rewrite(self.candidates[idx], base_host_url=base_host_url)
                self.active_index = idx
                return res
            except Exception as e:
                last_err = e
        raise last_err or RuntimeError("Nessun URL stream disponibile")

    def shutdown(self):
        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            self.server = None
        try:
            self.dvr.shutdown()
        except Exception:
            pass
        try:
            self.session.close()
        except Exception:
            pass


# =====================================================================
# CAST / CHROMECAST & DLNA DISCOVERY + STREAMING LAN (ZERO DIPENDENZE)
# =====================================================================
def _encode_varint(val):
    out = bytearray()
    v = int(val)
    while v > 0x7F:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v & 0x7F)
    return bytes(out)


def _decode_varint(buf, idx):
    shift = 0
    val = 0
    while idx < len(buf):
        b = buf[idx]
        idx += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, idx
        shift += 7
    raise ValueError("Truncated varint")


def _encode_cast_msg(source_id, destination_id, namespace, payload_json_str):
    def _str_field(fnum, text):
        b = text.encode("utf-8")
        return bytes([(fnum << 3) | 2]) + _encode_varint(len(b)) + b

    body = (
        b"\x08\x00"  # protocol_version = 0 (CASTV2_1_0)
        + _str_field(2, source_id)
        + _str_field(3, destination_id)
        + _str_field(4, namespace)
        + b"\x28\x00"  # payload_type = 0 (STRING)
        + _str_field(6, payload_json_str)
    )
    return struct.pack("!I", len(body)) + body


def _decode_cast_msg(frame_bytes):
    idx = 0
    res = {"source_id": "", "destination_id": "", "namespace": "", "payload": ""}
    while idx < len(frame_bytes):
        tag, idx = _decode_varint(frame_bytes, idx)
        fnum = tag >> 3
        wtype = tag & 0x07
        if wtype == 0:
            _val, idx = _decode_varint(frame_bytes, idx)
        elif wtype == 2:
            ln, idx = _decode_varint(frame_bytes, idx)
            chunk = frame_bytes[idx: idx + ln]
            idx += ln
            if fnum == 2:
                res["source_id"] = chunk.decode("utf-8", errors="replace")
            elif fnum == 3:
                res["destination_id"] = chunk.decode("utf-8", errors="replace")
            elif fnum == 4:
                res["namespace"] = chunk.decode("utf-8", errors="replace")
            elif fnum == 6:
                res["payload"] = chunk.decode("utf-8", errors="replace")
        else:
            break
    return res


class _CastV2Session:
    """Sessione CASTV2 TLS verso Chromecast / Google TV sulla porta 8009."""

    def __init__(self, ip, port=8009):
        self.ip = ip
        self.port = int(port or 8009)
        self.sock = None
        self.transport_id = None
        self.session_id = None
        self._req_id = 0
        self._lock = threading.Lock()
        self._running = False
        self._rx_thread = None
        self._ready_evt = threading.Event()
        self._load_evt = threading.Event()
        self._last_err = None

    def _next_req_id(self):
        self._req_id += 1
        return self._req_id

    def _send(self, dest, ns, payload_dict):
        raw = _encode_cast_msg("sender-0", dest, ns, json.dumps(payload_dict, separators=(",", ":")))
        with self._lock:
            if not self.sock:
                raise ConnectionError("Socket Chromecast chiuso")
            self.sock.sendall(raw)

    def _read_exact(self, n):
        buf = bytearray()
        while len(buf) < n and self._running:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf) if len(buf) == n else None

    def _rx_loop(self):
        try:
            while self._running and self.sock:
                hdr = self._read_exact(4)
                if not hdr:
                    break
                length = struct.unpack("!I", hdr)[0]
                if length <= 0 or length > 1048576:
                    break
                body = self._read_exact(length)
                if not body:
                    break
                msg = _decode_cast_msg(body)
                ns = msg["namespace"]
                if not msg["payload"]:
                    continue
                try:
                    data = json.loads(msg["payload"])
                except Exception:
                    continue
                mtype = data.get("type", "")
                if ns == "urn:x-cast:com.google.cast.tp.heartbeat" and mtype == "PING":
                    try:
                        self._send("receiver-0", ns, {"type": "PONG"})
                    except Exception:
                        pass
                elif ns == "urn:x-cast:com.google.cast.receiver" and mtype == "RECEIVER_STATUS":
                    apps = (data.get("status") or {}).get("applications") or []
                    for app_info in apps:
                        if app_info.get("appId") == "CC1AD845" and app_info.get("transportId"):
                            self.transport_id = app_info["transportId"]
                            self.session_id = app_info.get("sessionId")
                            self._ready_evt.set()
                            break
                elif ns == "urn:x-cast:com.google.cast.media":
                    if mtype == "MEDIA_STATUS":
                        self._load_evt.set()
                    elif mtype == "LOAD_FAILED":
                        self._last_err = data.get("detailedErrorCode") or "LOAD_FAILED"
                        self._load_evt.set()
        except Exception as e:
            self._last_err = str(e)
        finally:
            self._running = False
            self._ready_evt.set()
            self._load_evt.set()

    def cast_media(self, media_url, content_type, title, subtitle="VAZN Sports Live"):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        raw_sock = socket.create_connection((self.ip, self.port), timeout=6)
        self.sock = ctx.wrap_socket(raw_sock, server_hostname=self.ip)
        self.sock.settimeout(None)
        self._running = True
        self._rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
        self._rx_thread.start()

        self._send("receiver-0", "urn:x-cast:com.google.cast.tp.connection", {"type": "CONNECT"})
        self._send(
            "receiver-0",
            "urn:x-cast:com.google.cast.receiver",
            {"type": "LAUNCH", "appId": "CC1AD845", "requestId": self._next_req_id()},
        )
        if not self._ready_evt.wait(timeout=8.0) or not self.transport_id:
            raise RuntimeError(self._last_err or "Timeout avvio app Media Receiver su Chromecast")

        self._send(self.transport_id, "urn:x-cast:com.google.cast.tp.connection", {"type": "CONNECT"})
        self._last_err = None
        self._load_evt.clear()
        self._send(
            self.transport_id,
            "urn:x-cast:com.google.cast.media",
            {
                "type": "LOAD",
                "requestId": self._next_req_id(),
                "autoplay": True,
                "media": {
                    "contentId": media_url,
                    "streamType": "LIVE",
                    "contentType": content_type,
                    "metadata": {
                        "metadataType": 0,
                        "title": title,
                        "subtitle": subtitle,
                    },
                },
            },
        )
        self._load_evt.wait(timeout=6.0)
        if self._last_err:
            raise RuntimeError(f"Chromecast ha rifiutato lo stream ({self._last_err})")

    def stop(self):
        try:
            if self.sock and self._running and self.session_id:
                self._send(
                    "receiver-0",
                    "urn:x-cast:com.google.cast.receiver",
                    {"type": "STOP", "sessionId": self.session_id, "requestId": self._next_req_id()},
                )
        except Exception:
            pass
        self._running = False
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None


class VaznCastManager:
    """Scopre dispositivi Chromecast (mDNS), Firestick (DIAL / WhisperPlay / ADB) e Smart TV DLNA (SSDP)."""

    def __init__(self, saved_devices_getter=None, adb_key_path=None):
        self._active_session = None
        self._active_firestick = None
        self._active_device = None
        self._saved_devices_getter = saved_devices_getter
        self._adb_key_path = adb_key_path or default_adb_key_path()

    @staticmethod
    def _read_dns_name(pkt, offset):
        labels = []
        jumped = False
        orig_next = offset
        seen = set()
        while offset < len(pkt):
            if offset in seen:
                break
            seen.add(offset)
            ln = pkt[offset]
            if ln == 0:
                if not jumped:
                    orig_next = offset + 1
                break
            if (ln & 0xC0) == 0xC0:
                if offset + 1 >= len(pkt):
                    break
                ptr = ((ln & 0x3F) << 8) | pkt[offset + 1]
                if not jumped:
                    orig_next = offset + 2
                offset = ptr
                jumped = True
            else:
                offset += 1
                labels.append(pkt[offset: offset + ln].decode("utf-8", errors="replace"))
                offset += ln
        return ".".join(labels), orig_next

    @classmethod
    def _discover_mdns_chromecasts(cls, timeout=1.4):
        devices = {}
        # Query PTR per _googlecast._tcp.local. e _amzn-wplay._tcp.local. (Fire TV WhisperPlay)
        def _ptr_query(parts):
            qn = b"".join(bytes([len(p)]) + p.encode("ascii") for p in parts) + b"\x00"
            return b"\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00" + qn + b"\x00\x0c\x00\x01"

        queries = (
            _ptr_query(("_googlecast", "_tcp", "local")),
            _ptr_query(("_amzn-wplay", "_tcp", "local")),
        )

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.settimeout(0.25)
            try:
                for q in queries:
                    sock.sendto(q, ("224.0.0.251", 5353))
            except Exception:
                return []

            srv_by_inst = {}
            txt_by_inst = {}
            a_by_host = {}
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    pkt, addr = sock.recvfrom(8192)
                except socket.timeout:
                    continue
                except Exception:
                    break
                if len(pkt) < 12:
                    continue
                qdcount, ancount, nscount, arcount = struct.unpack("!HHHH", pkt[4:12])
                pos = 12
                try:
                    for _ in range(qdcount):
                        _, pos = cls._read_dns_name(pkt, pos)
                        pos += 4
                    total_rr = ancount + nscount + arcount
                    for _ in range(total_rr):
                        if pos >= len(pkt):
                            break
                        rname, pos = cls._read_dns_name(pkt, pos)
                        if pos + 10 > len(pkt):
                            break
                        rtype, _rclass, _ttl, rdlen = struct.unpack("!HHIH", pkt[pos: pos + 10])
                        pos += 10
                        rdata_end = pos + rdlen
                        if rdata_end > len(pkt):
                            break
                        if rtype == 33 and rdlen >= 6:  # SRV
                            _prio, _wt, port = struct.unpack("!HHH", pkt[pos: pos + 6])
                            target, _ = cls._read_dns_name(pkt, pos + 6)
                            srv_by_inst[rname] = (target.lower(), port, addr[0])
                        elif rtype == 16:  # TXT
                            tpos = pos
                            kv = {}
                            while tpos < rdata_end:
                                tlen = pkt[tpos]
                                tpos += 1
                                item = pkt[tpos: tpos + tlen].decode("utf-8", errors="replace")
                                tpos += tlen
                                if "=" in item:
                                    k, v = item.split("=", 1)
                                    kv[k] = v
                            txt_by_inst[rname] = kv
                        elif rtype == 1 and rdlen == 4:  # A
                            a_by_host[rname.lower()] = socket.inet_ntoa(pkt[pos: pos + 4])
                        pos = rdata_end
                except Exception:
                    continue

            for inst, (target, port, fallback_ip) in srv_by_inst.items():
                low_inst = inst.lower()
                if "_googlecast._tcp" in low_inst:
                    ip = a_by_host.get(target, fallback_ip)
                    txt = txt_by_inst.get(inst, {})
                    name = txt.get("fn") or inst.split("._googlecast")[0]
                    model = txt.get("md") or "Chromecast"
                    dev_id = txt.get("id") or f"{ip}:{port}"
                    devices[f"cc:{ip}:{port}"] = {
                        "id": dev_id,
                        "name": name,
                        "model": model,
                        "kind": "chromecast",
                        "ip": ip,
                        "port": int(port or 8009),
                        "control_url": "",
                    }
                elif "_amzn-wplay._tcp" in low_inst:
                    ip = a_by_host.get(target, fallback_ip)
                    txt = txt_by_inst.get(inst, {})
                    raw_name = txt.get("n") or txt.get("fn") or inst.split("._amzn-wplay")[0]
                    if raw_name.startswith("dp_") or len(raw_name) > 28:
                        raw_name = "Fire TV Stick"
                    devices[f"fs:{ip}"] = {
                        "id": f"firestick:{ip}",
                        "name": raw_name,
                        "model": "Amazon Fire TV",
                        "kind": "firestick",
                        "ip": ip,
                        "port": 5555,
                        "control_url": "",
                    }
        finally:
            try:
                sock.close()
            except Exception:
                pass
        return list(devices.values())

    @staticmethod
    def _discover_ssdp_devices(timeout=1.1):
        dlna_devices = {}
        fire_devices = {}
        targets = (
            "urn:schemas-upnp-org:device:MediaRenderer:1",
            "urn:schemas-upnp-org:service:AVTransport:1",
            "urn:dial-multiscreen-org:service:dial:1",
        )
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        locations = []
        try:
            sock.settimeout(0.25)
            try:
                for st in targets:
                    req = (
                        "M-SEARCH * HTTP/1.1\r\n"
                        "HOST: 239.255.255.250:1900\r\n"
                        "MAN: \"ssdp:discover\"\r\n"
                        "MX: 1\r\n"
                        f"ST: {st}\r\n\r\n"
                    ).encode("ascii")
                    sock.sendto(req, ("239.255.255.250", 1900))
            except Exception:
                return [], []
            deadline = time.time() + timeout
            seen_locs = set()
            while time.time() < deadline:
                try:
                    data, addr = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except Exception:
                    break
                text = data.decode("utf-8", errors="replace")
                m = re.search(r"(?im)^LOCATION:\s*(\S+)", text)
                if m:
                    loc = m.group(1).strip()
                    if loc not in seen_locs:
                        seen_locs.add(loc)
                        locations.append((loc, addr[0], text))
        finally:
            try:
                sock.close()
            except Exception:
                pass

        for loc, fallback_ip, hdr_txt in locations[:14]:
            try:
                r = requests.get(loc, timeout=1.2)
                if r.status_code != 200:
                    continue
                dlna_dev, fire_dev = parse_ssdp_device_xml(r.text, loc, fallback_ip, headers_text=hdr_txt)
                if dlna_dev:
                    dlna_devices[dlna_dev["ip"]] = dlna_dev
                if fire_dev:
                    fire_devices[fire_dev["ip"]] = fire_dev
            except Exception:
                continue
        return list(dlna_devices.values()), list(fire_devices.values())

    def discover_devices(self):
        mdns = self._discover_mdns_chromecasts(timeout=1.4)
        dlna, ssdp_fire = self._discover_ssdp_devices(timeout=1.0)
        cc = [d for d in mdns if d["kind"] == "chromecast"]
        mdns_fire = [d for d in mdns if d["kind"] == "firestick"]
        cc_ips = {d["ip"] for d in cc}

        saved = []
        if callable(self._saved_devices_getter):
            try:
                saved = list(self._saved_devices_getter() or [])
            except Exception:
                saved = []

        # Deduplica Firestick (mDNS + SSDP DIAL + ARP/saved porte 5555/8080)
        fire_by_ip = {}
        for d in ssdp_fire + mdns_fire:
            if d["ip"] not in cc_ips:
                fire_by_ip[d["ip"]] = dict(d)
        extra_scan = scan_firestick_candidates(
            existing_ips=cc_ips,
            saved_devices=saved + list(fire_by_ip.values()),
            timeout=0.35,
        )
        for d in extra_scan:
            ip = d["ip"]
            if ip in fire_by_ip:
                prev = fire_by_ip[ip]
                merged = dict(prev)
                merged["adb_ready"] = bool(d.get("adb_ready"))
                merged["kodi_ready"] = bool(d.get("kodi_ready"))
                merged["manual"] = bool(d.get("manual"))
                if d.get("port"):
                    merged["port"] = d["port"]
                if d.get("adb_ready"):
                    merged["model"] = f"{prev.get('model', 'Fire TV Stick')} • ADB Wi-Fi"
                elif d.get("kodi_ready"):
                    merged["model"] = f"{prev.get('model', 'Fire TV Stick')} • Kodi"
                else:
                    merged["model"] = f"{prev.get('model', 'Fire TV Stick')} • Attiva Debug ADB"
                fire_by_ip[ip] = merged
            else:
                fire_by_ip[ip] = d

        out = list(cc)
        out.extend(fire_by_ip.values())
        for d in dlna:
            if d["ip"] not in cc_ips:
                out.append(d)

        kind_order = {"chromecast": 0, "firestick": 1, "dlna": 2}
        out.sort(key=lambda d: (kind_order.get(d["kind"], 3), (d.get("name") or "").lower()))
        return out

    def start_cast(self, device, media_url, content_type, title):
        self.stop_cast()
        if device["kind"] == "chromecast":
            sess = _CastV2Session(device["ip"], device.get("port", 8009))
            sess.cast_media(media_url, content_type, title)
            self._active_session = sess
            self._active_device = device
        elif device["kind"] == "firestick":
            pu = urllib.parse.urlsplit(media_url)
            kind_q = "ts" if "video/mp2t" in (content_type or "") else "hls"
            player_page_url = (
                f"{pu.scheme}://{pu.netloc}/cast-player"
                f"?kind={kind_q}&title={urllib.parse.quote(title or 'VAZN Live')}"
            )
            fs_sess = cast_to_firestick(
                device["ip"],
                port=device.get("port", 5555),
                stream_url=media_url,
                player_page_url=player_page_url,
                content_type=content_type,
                title=title,
                key_path=self._adb_key_path,
            )
            self._active_firestick = fs_sess
            self._active_device = device
        else:
            ctrl = device["control_url"]
            esc_url = (
                media_url.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
            )
            set_body = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                "<s:Body><u:SetAVTransportURI xmlns:u=\"urn:schemas-upnp-org:service:AVTransport:1\">"
                "<InstanceID>0</InstanceID>"
                f"<CurrentURI>{esc_url}</CurrentURI>"
                "<CurrentURIMetaData></CurrentURIMetaData>"
                "</u:SetAVTransportURI></s:Body></s:Envelope>"
            )
            r = requests.post(
                ctrl,
                data=set_body.encode("utf-8"),
                headers={
                    "Content-Type": 'text/xml; charset="utf-8"',
                    "SOAPAction": '"urn:schemas-upnp-org:service:AVTransport:1#SetAVTransportURI"',
                },
                timeout=5,
            )
            r.raise_for_status()
            play_body = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                "<s:Body><u:Play xmlns:u=\"urn:schemas-upnp-org:service:AVTransport:1\">"
                "<InstanceID>0</InstanceID><Speed>1</Speed>"
                "</u:Play></s:Body></s:Envelope>"
            )
            r2 = requests.post(
                ctrl,
                data=play_body.encode("utf-8"),
                headers={
                    "Content-Type": 'text/xml; charset="utf-8"',
                    "SOAPAction": '"urn:schemas-upnp-org:service:AVTransport:1#Play"',
                },
                timeout=5,
            )
            r2.raise_for_status()
            self._active_session = None
            self._active_device = device

    def stop_cast(self):
        sess = self._active_session
        fs_sess = self._active_firestick
        dev = self._active_device
        self._active_session = None
        self._active_firestick = None
        self._active_device = None
        if sess is not None:
            try:
                sess.stop()
            except Exception:
                pass
        elif fs_sess is not None:
            try:
                stop_firestick_cast(fs_sess, key_path=self._adb_key_path)
            except Exception:
                pass
        elif dev and dev.get("kind") == "dlna" and dev.get("control_url"):
            try:
                stop_body = (
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                    's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                    "<s:Body><u:Stop xmlns:u=\"urn:schemas-upnp-org:service:AVTransport:1\">"
                    "<InstanceID>0</InstanceID>"
                    "</u:Stop></s:Body></s:Envelope>"
                )
                requests.post(
                    dev["control_url"],
                    data=stop_body.encode("utf-8"),
                    headers={
                        "Content-Type": 'text/xml; charset="utf-8"',
                        "SOAPAction": '"urn:schemas-upnp-org:service:AVTransport:1#Stop"',
                    },
                    timeout=2,
                )
            except Exception:
                pass


# =====================================================================
# MOTORE DATI FCTV33 (PROTOBUF + SIGNING + STREAM + MATCH CENTER)
# =====================================================================
class RateLimitError(ConnectionError):
    """Segnala HTTP 429 / rate-limit Cloudflare senza innescare retry a cascata."""


class FctvEngine:
    def __init__(self):
        self.session = requests.Session()
        self.session.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=32))
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
        })
        self.site_origins = list(dict.fromkeys([
            "https://fctv33.live",
            "https://www.fctv33go.mom",
            DEFAULT_SITE_ORIGIN,
        ]))
        self.extra_api_bases = []
        self._bases_discovered = False
        self.api_base = API_BASE_URLS[0]
        self.bs_maps = {}
        self.bs_ts = {}
        self.params_ts = 0
        self.player_domains = [
            "https://www.fctv33go.mom/",
            "https://jack09eo.mpaver6fuiwild.my/",
            "https://nadia81bc.mp77g69ainei3gx2voxygen.ru/",
        ]
        self.rb_headers = {
            "Referer": DEFAULT_RB_REFERER,
            "Origin": DEFAULT_RB_ORIGIN,
        }
        self.country_code = "IT"
        self.continent = "EU"
        self._geo_loaded = False
        self._state_lock = threading.Lock()
        self._bs_lock = threading.Lock()
        self._discover_lock = threading.Lock()
        self._catalog_lock = threading.Lock()
        self._catalog_cache = {}
        self.hls_proxy = VaznHLSProxy()

    @staticmethod
    def _looks_like_html(raw_bytes):
        if not raw_bytes:
            return False
        head = raw_bytes.lstrip()[:32].lower()
        return head.startswith((b"<!doctype", b"<html", b"<head", b"<body", b"<script", b"<?xml"))

    def _discover_api_bases_from_site(self):
        with self._discover_lock:
            if self._bases_discovered:
                return
            found = []
            for origin in list(self.site_origins):
                try:
                    r = self.session.get(
                        f"{origin}/watch/",
                        headers={"Referer": f"{origin}/"},
                        timeout=5,
                        allow_redirects=True,
                    )
                    if r.status_code == 200 and r.text:
                        final_origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(r.url))
                        if final_origin.startswith("http") and final_origin not in self.site_origins:
                            self.site_origins.insert(0, final_origin)
                        for m in re.findall(r"https://apis-data[a-z0-9-]*\.[a-z0-9.-]+", r.text, flags=re.IGNORECASE):
                            u = m.rstrip("/")
                            if u not in found and u not in API_BASE_URLS:
                                found.append(u)
                        if not found:
                            scripts = re.findall(r'<script[^>]+src=["\']([^"\']+\.js[^"\']*)["\']', r.text, flags=re.IGNORECASE)
                            for s_url in scripts[:4]:
                                full_js = urllib.parse.urljoin(r.url, s_url)
                                try:
                                    r_js = self.session.get(full_js, headers={"Referer": r.url}, timeout=4)
                                    if r_js.status_code == 200 and r_js.text:
                                        for m in re.findall(r"https://apis-data[a-z0-9-]*\.[a-z0-9.-]+", r_js.text, flags=re.IGNORECASE):
                                            u = m.rstrip("/")
                                            if u not in found and u not in API_BASE_URLS:
                                                found.append(u)
                                except Exception:
                                    continue
                    if found:
                        break
                except Exception:
                    continue
            if found:
                self.extra_api_bases = found
            self._bases_discovered = True

    def _ordered_api_bases(self):
        bases = [self.api_base] + list(API_BASE_URLS) + list(self.extra_api_bases)
        return list(dict.fromkeys([b for b in bases if b]))

    def _raw_get(self, path, params=None, timeout=10):
        header_variants = [
            None,
            {"Referer": f"{self.site_origins[0]}/", "Origin": self.site_origins[0]},
        ]
        last_err = None
        rate_limited_bases = set()
        for attempt in range(2):
            ordered_bases = [b for b in self._ordered_api_bases() if b not in rate_limited_bases]
            if not ordered_bases:
                break
            for hdrs in header_variants:
                for base in ordered_bases:
                    if base in rate_limited_bases:
                        continue
                    try:
                        url = f"{base}{path}"
                        r = self.session.get(url, params=params, headers=hdrs, timeout=timeout)
                        if r.status_code == 200 and r.content and not self._looks_like_html(r.content):
                            self.api_base = base
                            return r
                        if r.status_code == 429:
                            rate_limited_bases.add(base)
                            last_err = f"HTTP 429 ({base})"
                            continue
                        if r.status_code == 200 and self._looks_like_html(r.content):
                            last_err = "WAF/HTML response"
                        elif r.status_code == 200 and not r.content:
                            # Risposta vuota legittima (es. schedule vuoto): non martellare con retry
                            if "/api/match/schedule" in path:
                                self.api_base = base
                                return r
                            last_err = "Empty 200 response"
                        else:
                            last_err = f"HTTP {r.status_code}"
                    except Exception as e:
                        last_err = e
                        continue
                if len(rate_limited_bases) >= len(ordered_bases):
                    break
            if len(rate_limited_bases) >= len(ordered_bases):
                break
            if attempt == 0 and not self._bases_discovered:
                self._discover_api_bases_from_site()
            else:
                break
        if rate_limited_bases and len(rate_limited_bases) >= len(self._ordered_api_bases()):
            raise RateLimitError(f"Rate limit HTTP 429 su {path} ({last_err})")
        raise ConnectionError(f"Impossibile contattare {path} ({last_err})")

    def _decode_pb_response(self, raw_bytes):
        if not raw_bytes:
            return 0, "", {}
        stripped = raw_bytes.lstrip()
        if stripped.startswith((b"{", b"[")):
            try:
                obj = json.loads(stripped.decode("utf-8", errors="replace"))
                if isinstance(obj, dict):
                    c = obj.get("code", -1)
                    try:
                        c = int(c)
                    except Exception:
                        c = -1
                    m = str(obj.get("message") or obj.get("msg") or obj.get("error") or "Risposta JSON inattesa")
                    return (c if c != 0 else -1), m, {}
            except Exception:
                pass
            return -1, "Risposta testuale inattesa dal server", {}
        resp = pb_decode(raw_bytes)
        if not resp:
            return -1, "Risposta binaria non valida dal server", {}
        code = pb_int(resp, 2, 0, signed=True)
        msg = pb_str(resp, 3, "")
        data = pb_bytes(resp, 10, b"")
        return code, msg, pb_decode(data) if data else {}

    def ensure_user_info(self):
        if self._geo_loaded:
            return
        with self._state_lock:
            if self._geo_loaded:
                return
            for base in (*self.site_origins, self.api_base, *API_BASE_URLS):
                try:
                    r = self.session.get(f"{base}/api-cf/user/info", timeout=4)
                    if r.status_code == 200:
                        txt = r.text.strip()
                        if txt.startswith("{"):
                            info = json.loads(txt)
                            data = info.get("data") if isinstance(info.get("data"), dict) else info
                            cc = (data.get("country") or data.get("countryCode") or "").strip().upper()
                            ct = (data.get("continent") or "").strip().upper()
                            if cc:
                                self.country_code = cc[:4]
                            if ct:
                                self.continent = ct[:4]
                            self.hls_proxy.set_geo(self.continent, self.country_code)
                            self._geo_loaded = True
                            return
                except Exception:
                    continue
            self.hls_proxy.set_geo(self.continent, self.country_code)
            self._geo_loaded = True

    def _parse_params_json(self, p_json):
        if not isinstance(p_json, dict):
            return
        raw_dom = p_json.get("g_player_domains")
        if isinstance(raw_dom, str):
            s_dom = raw_dom.strip()
            try:
                dec = json.loads(s_dom if s_dom.startswith("{") else rot47(s_dom))
                foth = dec.get("foth") or []
                if isinstance(foth, list) and foth:
                    self.player_domains = [str(u) for u in foth if u]
            except Exception:
                pass
        elif isinstance(raw_dom, dict) and raw_dom.get("foth"):
            self.player_domains = [str(u) for u in raw_dom["foth"] if u]

        raw_csl = p_json.get("common:cdnSmartLink")
        if raw_csl:
            try:
                csl_obj = raw_csl if isinstance(raw_csl, dict) else json.loads(
                    raw_csl.strip() if raw_csl.strip().startswith("{") else rot47(raw_csl.strip())
                )
                salt_val = (csl_obj.get("auth") or {}).get("salt")
                if salt_val is not None:
                    self.hls_proxy.csl_salt = str(salt_val)
            except Exception:
                pass

        for cfg_key in ("common:p2p:v3", "common:p2pconfig", "p2pConfig", "rbHeaders"):
            raw_cfg = p_json.get(cfg_key)
            if not raw_cfg:
                continue
            parsed_cfg = None
            if isinstance(raw_cfg, dict):
                parsed_cfg = raw_cfg
            elif isinstance(raw_cfg, str):
                s = raw_cfg.strip()
                if s.startswith("{"):
                    try:
                        parsed_cfg = json.loads(s)
                    except Exception:
                        parsed_cfg = None
                if parsed_cfg is None:
                    try:
                        dec_s = rot47(s)
                        if dec_s.strip().startswith("{"):
                            parsed_cfg = json.loads(dec_s)
                    except Exception:
                        parsed_cfg = None
            if isinstance(parsed_cfg, dict):
                rb_hdrs = parsed_cfg if cfg_key == "rbHeaders" else parsed_cfg.get("rbHeaders")
                if isinstance(rb_hdrs, dict) and rb_hdrs:
                    self.rb_headers = merge_http_headers(self.rb_headers, rb_hdrs)

    def ensure_params_and_bs(self, sport_type=0, force=False, force_sport=False):
        st = int(sport_type or 0)
        now = time.time()
        need_params = force or (now - self.params_ts >= 300)
        need_base = force or (0 not in self.bs_maps) or (now - self.bs_ts.get(0, 0) >= 300)
        need_st = force_sport and (st != 0) and (force or (st not in self.bs_maps) or (now - self.bs_ts.get(st, 0) >= 300))
        if not need_params and not need_base and not need_st:
            return

        with self._state_lock:
            now = time.time()
            need_params = force or (now - self.params_ts >= 300)
            if need_params:
                try:
                    r_p = self._raw_get("/api/common/params", timeout=8)
                    raw_txt = (r_p.text or "").strip()
                    p_obj = json.loads(raw_txt if raw_txt.startswith("{") else rot47(raw_txt))
                    self._parse_params_json(p_obj)
                    self.params_ts = now
                except Exception:
                    pass

            with self._bs_lock:
                cur_ts = time.time()
                need_base = force or (0 not in self.bs_maps) or (cur_ts - self.bs_ts.get(0, 0) >= 300)
                need_st = force_sport and (st != 0) and (force or (st not in self.bs_maps) or (cur_ts - self.bs_ts.get(st, 0) >= 300))
                if not need_base and not need_st:
                    return

                def _fetch_bs_map(target_st, codes_str):
                    r_bs = self._raw_get(
                        "/api/common/bs",
                        params={"code": codes_str, "sportType": target_st, "stream": "true"},
                        timeout=8,
                    )
                    _, _, bs_pb = self._decode_pb_response(r_bs.content)
                    return pb_map_int_str(bs_pb, 1) or {}

                if need_base:
                    try:
                        base_kv = _fetch_bs_map(0, "100,101,102,103,104,105,106,107,190,200")
                        if base_kv:
                            self.bs_maps[0] = base_kv
                            self.bs_ts[0] = cur_ts
                    except Exception:
                        pass

                if need_st:
                    try:
                        st_kv = _fetch_bs_map(st, "100,101,102,103,104,105,106,107,190,200")
                        if st_kv:
                            self.bs_maps[st] = st_kv
                            self.bs_ts[st] = cur_ts
                    except Exception:
                        pass

    def _build_signed_request(self, code_id, api_path, params, salt="", bool_stream=True):
        # Ordine esatto a0() di FCTV33: chiavi NON nella whitelist vengono PRIMA, poi whitelist in ordine
        order = ["matchId", "leagueId", "seasonId", "sportType", "language", "stream"]
        non_none = [(k, v) for k, v in params.items() if v is not None]
        sorted_items = sorted(
            non_none,
            key=lambda kv: (1, order.index(kv[0])) if kv[0] in order else (0, 0),
        )

        sign_obj = {}
        query_params = {}
        for k, v in sorted_items:
            if k == "stream":
                is_true = v is True or str(v).strip().lower() == "true"
                s_str = "true" if is_true else "false"
                sign_obj[k] = bool(is_true) if bool_stream else s_str
                query_params[k] = s_str
            else:
                sign_obj[k] = v
                query_params[k] = v

        md5_6 = hashlib.md5(
            json.dumps(sign_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:6]
        signed_path = f"/sfver{md5_6}{salt}{api_path}" if salt else api_path
        return signed_path, query_params

    def _signed_get(self, code_id, api_path, params, retry_on_err=True):
        st = int(params.get("sportType", 0) or 0)
        self.ensure_params_and_bs(sport_type=st)

        salt_st = self.bs_maps.get(st, {}).get(code_id, "")
        salt_0 = self.bs_maps.get(0, {}).get(code_id, "")
        salts = list(dict.fromkeys([s for s in (salt_st, salt_0) if s]))
        if not salts:
            salts = [""]

        last_code = 0
        last_msg = ""
        last_err = None
        bool_modes = (True, False) if "stream" in params else (True,)

        for salt in salts:
            for bmode in bool_modes:
                signed_path, query_params = self._build_signed_request(
                    code_id, api_path, params, salt=salt, bool_stream=bmode
                )
                try:
                    r = self._raw_get(signed_path, params=query_params, timeout=12)
                    code, msg, data_pb = self._decode_pb_response(r.content)
                    if code == 0 or data_pb:
                        return data_pb
                    last_code = code
                    last_msg = msg
                except RateLimitError:
                    raise
                except Exception as e:
                    last_err = e

        if retry_on_err:
            self.ensure_params_and_bs(sport_type=st, force=True, force_sport=(st != 0))
            return self._signed_get(code_id, api_path, params, retry_on_err=False)

        if last_err is not None and not last_msg and last_code == 0:
            raise last_err
        raise RuntimeError(last_msg or f"Errore server FCTV33 (code {last_code})")

    def get_sport_counts(self):
        pb = {}
        try:
            try:
                minute_str = str(int(time.time() // 60))
                ts_md5 = hashlib.md5(minute_str.encode("utf-8")).hexdigest()
                r = self._raw_get(f"/sfver{ts_md5}/api/match/count", timeout=8)
                code, _, decoded = self._decode_pb_response(r.content)
                if code == 0 and decoded:
                    pb = decoded
            except Exception:
                pb = {}
            if not pb:
                try:
                    pb = self._signed_get(190, "/api/match/count", {})
                except Exception:
                    r = self._raw_get("/api/match/count", timeout=8)
                    _, _, pb = self._decode_pb_response(r.content)
            counts = {}
            for item in pb_repeated_msg(pb, 1):
                st = pb_int(item, 1, 0)
                cnt = pb_int(item, 2, 0)
                counts[st] = cnt
            return counts
        except Exception:
            return {}

    def _collect_all_names(self, name_map, *extras):
        seen = set()
        out = []
        for v in (name_map or {}).values():
            s = str(v).strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        for ex in extras:
            if not ex:
                continue
            if isinstance(ex, (list, tuple, set)):
                for item in ex:
                    s = str(item).strip()
                    if s and s not in seen:
                        seen.add(s)
                        out.append(s)
            else:
                s = str(ex).strip()
                if s and s not in seen:
                    seen.add(s)
                    out.append(s)
        return out

    def _parse_contender(self, c_pb, lang_id):
        c_name = pb_str(c_pb, 2, "").strip()
        t_pb = pb_msg(c_pb, 10)
        p_pb = pb_msg(c_pb, 20)
        if t_pb:
            t_map = pb_map_int_str(t_pb, 3)
            t_name = pick_localized_name(t_map, lang_id) or c_name
            t_logo = pb_str(t_pb, 4, "")
            t_country = pb_msg(t_pb, 80)
            tc_map = pb_map_int_str(t_country, 3) if t_country else {}
            c_name_loc = pick_localized_name(tc_map, lang_id) if tc_map else ""
            return {
                "id": pb_int(t_pb, 1, 0),
                "name": t_name,
                "logo": t_logo,
                "country": c_name_loc,
                "all_names": self._collect_all_names(t_map, c_name, t_name),
                "country_all_names": self._collect_all_names(tc_map, c_name_loc),
                "has_entity": True,
            }
        if p_pb:
            p_map = pb_map_int_str(p_pb, 3)
            p_name = pick_localized_name(p_map, lang_id) or c_name
            return {
                "id": pb_int(p_pb, 1, 0),
                "name": p_name,
                "logo": pb_str(p_pb, 4, ""),
                "country": "",
                "all_names": self._collect_all_names(p_map, c_name, p_name),
                "country_all_names": [],
                "has_entity": True,
            }
        return {
            "id": 0,
            "name": c_name,
            "logo": "",
            "country": "",
            "all_names": [c_name] if c_name else [],
            "country_all_names": [],
            "has_entity": False,
        }

    def _parse_team(self, t_pb, entity_contenders, fallback_contenders, idx, lang_id):
        tid = 0
        name = ""
        logo = ""
        country = ""
        all_names = []
        country_all_names = []

        if t_pb:
            t_map = pb_map_int_str(t_pb, 3)
            tid = pb_int(t_pb, 1, 0)
            name = pick_localized_name(t_map, lang_id)
            logo = pb_str(t_pb, 4, "")
            t_country = pb_msg(t_pb, 80)
            tc_map = pb_map_int_str(t_country, 3) if t_country else {}
            country = pick_localized_name(tc_map, lang_id) if tc_map else ""
            all_names = self._collect_all_names(t_map, name)
            country_all_names = self._collect_all_names(tc_map, country)

        if idx < len(entity_contenders):
            c = entity_contenders[idx]
            if not name:
                name = c["name"]
            if not tid:
                tid = c["id"]
            if not logo:
                logo = c["logo"]
            if not country:
                country = c.get("country", "")
            all_names = self._collect_all_names({}, all_names, c.get("all_names", []))
            country_all_names = self._collect_all_names({}, country_all_names, c.get("country_all_names", []))

        if not name and fallback_contenders:
            raw_title = (fallback_contenders[0].get("name") or "").strip()
            parts = re.split(r"\s+(?:vs?\.?|-)\s+", raw_title, maxsplit=1, flags=re.IGNORECASE)
            if len(parts) == 2 and idx < 2:
                name = parts[idx].strip()
                all_names = self._collect_all_names({}, all_names, name)

        return {
            "id": tid,
            "name": name or "",
            "logo": logo,
            "country": country,
            "all_names": all_names,
            "country_all_names": country_all_names,
        }

    def _parse_stream(self, s_pb):
        site_type = pb_int(s_pb, 9, 2)
        region = SITE_REGION_MAP.get(site_type, "Altri")
        name = pb_str(s_pb, 3, "") or pb_str(s_pb, 10, "") or f"Host #{pb_int(s_pb, 1, 0)}"
        rec = pb_bool(s_pb, 7, False)
        return {
            "stream_id": pb_int(s_pb, 1, 0),
            "sport_type": pb_int(s_pb, 2, 1),
            "name": name,
            "full_name": pb_str(s_pb, 10, name),
            "url_enc": pb_str(s_pb, 4, ""),
            "status": pb_int(s_pb, 5, 1),
            "recommend": rec,
            "priority": pb_int(s_pb, 8, 999),
            "site_type": site_type,
            "region": region,
            "url_cdn_type": pb_int(s_pb, 11, 0),
            "backup_enc": pb_repeated_str(s_pb, 12),
            "headers": pb_map_str_str(s_pb, 20),
            "extra": pb_str(s_pb, 21, ""),
            "original_url": self._extract_original_stream_url(s_pb),
            "interrupt_count": pb_int(s_pb, 30, 0),
            "match_id": pb_int(s_pb, 50, 0),
            "page_url": pb_str(s_pb, 120, ""),
        }

    def _extract_original_stream_url(self, s_pb):
        orig_pb = pb_msg(s_pb, 100)
        if not orig_pb:
            return ""
        for _fnum, items in orig_pb.items():
            for wt, val in items:
                if wt == 2 and isinstance(val, (bytes, bytearray)):
                    txt = val.decode("utf-8", errors="ignore").strip()
                    if len(txt) >= 12 and "\x00" not in txt:
                        dec = decode_fctv_url(txt)
                        if dec.startswith("http"):
                            return dec
        return ""

    def _parse_matches_and_meta(self, data_pb, lang_id, from_live_endpoint=False):
        streams_by_match = {}
        for s_pb in pb_repeated_msg(data_pb, 2):
            st = self._parse_stream(s_pb)
            streams_by_match.setdefault(st["match_id"], []).append(st)

        odds_by_match = {}
        for o_pb in pb_repeated_msg(data_pb, 3):
            mid = pb_int(o_pb, 20, 0)
            vals = pb_repeated_str(o_pb, 5)
            if mid and vals:
                odds_by_match[mid] = vals

        matches = []
        for m_pb in pb_repeated_msg(data_pb, 1):
            mid = pb_int(m_pb, 1, 0)
            st_type = pb_int(m_pb, 2, 1)
            m_date_ms = pb_int(m_pb, 3, 0)
            status = pb_int(m_pb, 4, 0)
            if status == DELETED_STATUS:
                continue

            league_pb = pb_msg(m_pb, 10)
            league_id = pb_int(league_pb, 1, 0)
            league_map = pb_map_int_str(league_pb, 3)
            league_name = pick_localized_name(league_map, lang_id) or "Altro Torneo"
            league_logo = pb_str(league_pb, 4, "")
            league_all_names = self._collect_all_names(league_map, league_name)

            country_pb = pb_msg(league_pb, 80)
            country_map = pb_map_int_str(country_pb, 3) if country_pb else {}
            country_name = pick_localized_name(country_map, lang_id) or "Internazionale"
            country_logo = pb_str(country_pb, 4, "")
            country_all_names = self._collect_all_names(country_map, country_name)

            contenders = [self._parse_contender(c, lang_id) for c in pb_repeated_msg(m_pb, 30)]
            entity_contenders = [c for c in contenders if c.get("has_entity")]
            home = self._parse_team(pb_msg(m_pb, 20), entity_contenders, contenders, 0, lang_id)
            away = self._parse_team(pb_msg(m_pb, 21), entity_contenders, contenders, 1, lang_id)
            event_title = pb_str(m_pb, 19, "")
            if not event_title and not home["name"] and contenders:
                event_title = contenders[0].get("name", "")

            h_score = pb_int(m_pb, 22, 0, signed=True)
            a_score = pb_int(m_pb, 23, 0, signed=True)

            ftb_extra = pb_msg(m_pb, 150)
            min_str = pb_str(ftb_extra, 1, "")
            min_num = pb_int(ftb_extra, 2, 0, signed=True)
            first_start_ms = pb_int(ftb_extra, 3, 0)
            second_start_ms = pb_int(ftb_extra, 4, 0)
            has_data_pb = pb_msg(ftb_extra, 30)
            has_data = {
                "teamStats": pb_bool(has_data_pb, 10),
                "lineup": pb_bool(has_data_pb, 11),
                "odds": pb_bool(has_data_pb, 12),
                "analysis": pb_bool(has_data_pb, 13),
                "standing": pb_bool(has_data_pb, 14),
                "trend": pb_bool(has_data_pb, 20),
                "overviewStats": pb_bool(has_data_pb, 21),
                "event": pb_bool(has_data_pb, 22),
            }

            now_ms = int(time.time() * 1000)
            diff_ms = (m_date_ms - now_ms) if m_date_ms > 0 else 0
            has_live_period = (
                (status in LIVE_FOOTBALL_STATUSES)
                or (first_start_ms > 0)
                or (second_start_ms > 0)
                or (min_num > 0)
                or bool((min_str or "").strip())
            )
            is_stale_past = (
                (status in (0, 1))
                and (not has_live_period)
                and (m_date_ms > 0)
                and (diff_ms < -4 * 3600 * 1000)
            )
            is_finished = (status in FINISHED_STATUSES) or is_stale_past
            is_live = (not is_finished) and (
                has_live_period
                or (from_live_endpoint and status not in (0, 1))
                or (
                    from_live_endpoint
                    and status == 0
                    and st_type not in (1, 2)
                    and (m_date_ms > 0 and diff_ms <= 0)
                )
            )

            minute_display = ""
            if min_str:
                minute_display = min_str
            elif min_num > 0:
                minute_display = f"{min_num}'"
            elif second_start_ms > 0 and is_live:
                elapsed = max(46, int((time.time() * 1000 - second_start_ms) / 60000) + 46)
                minute_display = f"{min(elapsed, 95)}'"
            elif first_start_ms > 0 and is_live:
                elapsed = max(1, int((time.time() * 1000 - first_start_ms) / 60000) + 1)
                minute_display = f"{min(elapsed, 48)}'"

            try:
                dt = datetime.fromtimestamp(m_date_ms / 1000.0)
                time_display = dt.strftime("%H:%M")
                date_display = dt.strftime("%d/%m %H:%M")
            except Exception:
                time_display = "--:--"
                date_display = "--/--"

            m_streams = streams_by_match.get(mid, [])
            m_streams.sort(key=lambda x: (not x["recommend"], x.get("status", 1) != 1, x.get("interrupt_count", 0), x["priority"], x["stream_id"]))

            sport_label, sport_ico = ALL_SPORTS_MAP.get(st_type, ("Sport", "🏅"))
            search_tokens = self._collect_all_names(
                {},
                home.get("all_names", []),
                away.get("all_names", []),
                home.get("country_all_names", []),
                away.get("country_all_names", []),
                league_all_names,
                country_all_names,
                sport_label,
                event_title,
                [c.get("name", "") for c in contenders],
            )
            search_blob = _norm_text(" | ".join(search_tokens))

            matches.append({
                "match_id": mid,
                "sport_type": st_type,
                "sport_name": sport_label,
                "sport_icon": sport_ico,
                "match_date_ms": m_date_ms,
                "time_str": time_display,
                "date_str": date_display,
                "status": status,
                "is_live": is_live,
                "is_finished": is_finished,
                "minute_str": minute_display,
                "league_id": league_id,
                "league_name": league_name,
                "league_all_names": league_all_names,
                "league_logo": league_logo,
                "country_name": country_name,
                "country_all_names": country_all_names,
                "country_logo": country_logo,
                "home": home,
                "away": away,
                "event_title": event_title,
                "search_blob": search_blob,
                "home_score": h_score,
                "away_score": a_score,
                "streams": m_streams,
                "odds": odds_by_match.get(mid, []),
                "hot": pb_bool(m_pb, 80),
                "has_stream": pb_bool(m_pb, 90) or bool(m_streams),
                "has_data": has_data,
            })

        return matches

    def fetch_live_matches(self, sport_type=0, lang_id=8):
        pb = self._signed_get(
            100,
            "/api/match/live",
            {"sportType": int(sport_type), "language": int(lang_id), "stream": True},
        )
        return self._parse_matches_and_meta(pb, lang_id, from_live_endpoint=True)

    def fetch_schedule_matches(self, sport_type=0, lang_id=8):
        start_day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        start_ms = int(start_day.timestamp() * 1000)
        try:
            pb = self._signed_get(
                101,
                "/api/match/schedule",
                {"matchDateStart": start_ms, "sportType": int(sport_type), "language": int(lang_id), "stream": True},
                retry_on_err=False,
            )
            res = self._parse_matches_and_meta(pb, lang_id, from_live_endpoint=False)
            if res:
                return res
        except RateLimitError:
            raise
        except Exception:
            pass
        return []

    def fetch_all_catalog_matches(self, lang_id=8, include_schedule=True, force=False):
        """Recupera catalogo multi-sport completo aggirando il cap di 50 match su sportType=0."""
        cache_key = (int(lang_id), bool(include_schedule))
        now = time.time()
        if not force:
            with self._catalog_lock:
                cached = self._catalog_cache.get(cache_key)
                if cached and (now - cached[0] < 20):
                    return cached[1], list(cached[2])

        self.ensure_params_and_bs(0)
        counts = self.get_sport_counts()
        live_sports = [1, 2, 3, 0, 90]
        for sid, cnt in counts.items():
            if cnt and sid not in live_sports:
                live_sports.append(sid)
        if not counts:
            for sid in (4, 6, 7, 8, 9, 11, 13, 14):
                if sid not in live_sports:
                    live_sports.append(sid)

        sched_sports = [0, 1] if include_schedule else []

        by_id = {}

        def _merge_list(items):
            for m in items:
                mid = m["match_id"]
                prev = by_id.get(mid)
                if not prev:
                    by_id[mid] = m
                else:
                    # Preserva stato live e stream migliori tra Live e Schedule
                    if m["is_live"] and not prev["is_live"]:
                        if not m["streams"] and prev["streams"]:
                            m["streams"] = prev["streams"]
                            m["has_stream"] = m["has_stream"] or prev["has_stream"]
                        by_id[mid] = m
                    elif len(m["streams"]) > len(prev["streams"]) and m["is_live"] == prev["is_live"]:
                        by_id[mid] = m

        ok_calls = 0
        errors = []
        rate_limited = False

        for idx, sid in enumerate(live_sports):
            if idx > 0:
                time.sleep(0.12)
            try:
                res = self.fetch_live_matches(sid, lang_id)
                ok_calls += 1
                if res:
                    _merge_list(res)
            except RateLimitError as e:
                errors.append(e)
                rate_limited = True
                break
            except Exception as e:
                errors.append(e)

        if include_schedule and not rate_limited:
            for sid in sched_sports:
                time.sleep(0.15)
                try:
                    res = self.fetch_schedule_matches(sid, lang_id)
                    ok_calls += 1
                    if res:
                        _merge_list(res)
                except RateLimitError as e:
                    errors.append(e)
                    break
                except Exception as e:
                    errors.append(e)

        if ok_calls == 0 and not by_id and errors:
            raise errors[0]

        merged = list(by_id.values())
        merged.sort(key=lambda m: (not m["is_live"], m["is_finished"], m["match_date_ms"], m["match_id"]))
        if merged or not errors:
            with self._catalog_lock:
                self._catalog_cache[cache_key] = (time.time(), counts, list(merged))
        return counts, merged

    def fetch_match_detail(self, match_id, sport_type=1, lang_id=8):
        pb = self._signed_get(
            102,
            "/api/match/detail",
            {"matchId": int(match_id), "sportType": int(sport_type or 1), "language": int(lang_id)},
        )
        match_pb = pb_msg(pb, 1)
        streams = [self._parse_stream(s) for s in pb_repeated_msg(pb, 2)]
        streams.sort(key=lambda x: (not x["recommend"], x.get("status", 1) != 1, x.get("interrupt_count", 0), x["priority"], x["stream_id"]))
        parsed_matches = self._parse_matches_and_meta({1: [(2, pb_bytes(pb, 1))] if match_pb else []}, lang_id)
        return parsed_matches[0] if parsed_matches else None, streams

    def fetch_stream_playback_urls(self, match_id, sport_type, stream_obj):
        st_id = int(sport_type or stream_obj.get("sport_type") or 1)
        self.ensure_params_and_bs(sport_type=st_id)
        self.ensure_user_info()

        params = {
            "matchId": int(match_id),
            "sportType": st_id,
            "streamId": int(stream_obj["stream_id"]),
            "siteType": int(stream_obj.get("site_type") or 2001),
            "digit": "foth",
            "continent": self.continent or "EU",
            "country": self.country_code or "IT",
        }
        r = self._raw_get("/api/stream/detail", params=params, timeout=12)
        rb_session = ""
        for hk, hv in r.headers.items():
            if hk.lower() == "rb-session":
                rb_session = hv.strip()
                break

        code, msg, pb = self._decode_pb_response(r.content)
        st_pb = pb_msg(pb, 2)
        parsed = self._parse_stream(st_pb) if st_pb else stream_obj

        raw_enc = parsed.get("url_enc") or stream_obj.get("url_enc") or ""
        dec_primary = decode_fctv_url(raw_enc)
        if not dec_primary or not dec_primary.startswith("http"):
            dec_primary = parsed.get("original_url") or stream_obj.get("original_url") or ""

        page_url = parsed.get("page_url") or stream_obj.get("page_url") or ""
        if not dec_primary or not dec_primary.startswith("http"):
            raise ValueError(msg or "URL flusso non disponibile per questo host.")

        u_parts = urllib.parse.urlsplit(dec_primary)
        base_path = (u_parts.path or "/") + (f"?{u_parts.query}" if u_parts.query else "")

        token_prefix = ""
        if rb_session:
            token_hex = en_cbc_str(rb_session)
            token_prefix = f"/token-{urllib.parse.quote(token_hex, safe='')}a"

        candidate_urls = []

        def _add_candidate(u):
            if u and u.startswith("http") and u not in candidate_urls:
                candidate_urls.append(u)

        if token_prefix and not base_path.startswith("/token-"):
            _add_candidate(f"{u_parts.scheme}://{u_parts.netloc}{token_prefix}{base_path}")
        else:
            _add_candidate(dec_primary)

        for b_enc in (parsed.get("backup_enc") or []):
            _add_candidate(_build_cdn_url(b_enc, token_prefix, base_path))

        if token_prefix:
            _add_candidate(dec_primary)

        ref_base = merge_http_headers(
            self.rb_headers,
            {"Referer": self.player_domains[0]} if self.player_domains and not self.rb_headers.get("Referer") else {},
        )
        headers = merge_http_headers(ref_base, parsed.get("headers") or {})

        proxy_url, stream_kind = self.hls_proxy.prepare_stream(candidate_urls, headers=headers)
        return proxy_url, candidate_urls[0], candidate_urls, headers, page_url, stream_kind

    def fetch_match_events(self, match_id, sport_type=1, lang_id=8):
        pb = self._signed_get(103, "/api/match/event", {"matchId": int(match_id), "sportType": int(sport_type), "language": int(lang_id)})
        out = []
        for ev in pb_repeated_msg(pb, 1):
            etype = pb_int(ev, 3, 0)
            minute = pb_str(ev, 4, "")
            score = pb_str(ev, 5, "")
            desc = pb_str(ev, 6, "").strip()
            side = pb_int(ev, 7, 0)
            p10 = pb_msg(ev, 10)
            p11 = pb_msg(ev, 11)
            p20 = pb_msg(ev, 20)
            p30 = pb_msg(ev, 30)
            p31 = pb_msg(ev, 31)
            n10 = pick_localized_name(pb_map_int_str(p10, 3), lang_id) if p10 else ""
            n11 = pick_localized_name(pb_map_int_str(p11, 3), lang_id) if p11 else ""
            n20 = pick_localized_name(pb_map_int_str(p20, 3), lang_id) if p20 else ""
            n30 = pick_localized_name(pb_map_int_str(p30, 3), lang_id) if p30 else ""
            n31 = pick_localized_name(pb_map_int_str(p31, 3), lang_id) if p31 else ""

            ev_type = EVENT_TYPE_CANONICAL.get(etype, "other")
            label = EVENT_TYPE_LABELS.get(etype) or (desc if desc else "Azione di gioco")
            if etype in (4, 105):
                in_p = n31 or n10
                out_p = n30 or n20
                if in_p and out_p:
                    player_txt = f"Entra: {in_p}  •  Esce: {out_p}"
                elif in_p:
                    player_txt = f"Entra: {in_p}"
                elif out_p:
                    player_txt = f"Esce: {out_p}"
                else:
                    player_txt = desc
            elif etype in (1, 6, 7, 101, 102, 104):
                main_p = n10 or n20 or n30
                assist_p = n11 or (n20 if (n10 and n20 and n20 != n10) else (n30 if (n10 and n30 and n30 != n10) else ""))
                player_txt = f"{main_p} (Assist: {assist_p})" if (main_p and assist_p) else (main_p or desc)
            else:
                player_txt = n10 or n20 or n30 or n31 or desc

            out.append({
                "etype": etype,
                "ev_type": ev_type,
                "label": label,
                "desc": desc,
                "minute": minute,
                "score": score,
                "side": "Casa" if side == 1 else ("Ospiti" if side == 2 else ""),
                "player": player_txt,
            })
        return out

    def fetch_match_stats(self, match_id, sport_type=1, lang_id=8):
        pb = self._signed_get(104, "/api/match/statistic", {"matchId": int(match_id), "sportType": int(sport_type), "language": int(lang_id)})
        out = []
        for st in pb_repeated_msg(pb, 1):
            stype = pb_int(st, 3, 0)
            hv = pb_int(st, 10, 0, signed=True)
            av = pb_int(st, 11, 0, signed=True)
            out.append({
                "label": STAT_TYPE_LABELS.get(stype, f"Stat #{stype}"),
                "home": hv,
                "away": av,
            })
        return out

    def fetch_match_lineups(self, match_id, sport_type=1, lang_id=8):
        pb = self._signed_get(106, "/api/match/lineup", {"matchId": int(match_id), "sportType": int(sport_type), "language": int(lang_id)})

        def _parse_side(items):
            lst = []
            for ln in items:
                p_pb = pb_msg(ln, 1)
                pname = pick_localized_name(pb_map_int_str(p_pb, 3), lang_id) if p_pb else "Giocatore"
                num = pb_str(ln, 5, "")
                app = pb_int(ln, 4, 1)
                lst.append({"name": pname, "number": num, "starter": app != 2})
            return lst

        return _parse_side(pb_repeated_msg(pb, 1)), _parse_side(pb_repeated_msg(pb, 2))

    def fetch_match_analysis(self, match_id, sport_type=1, lang_id=8):
        pb = self._signed_get(107, "/api/match/analysis", {"matchId": int(match_id), "sportType": int(sport_type), "language": int(lang_id)})

        def _parse_hist(fnum):
            items = []
            for raw_wt, raw_b in pb.get(fnum, []):
                if raw_wt == 2:
                    ms = self._parse_matches_and_meta({1: [(2, raw_b)]}, lang_id)
                    if ms:
                        items.append(ms[0])
            return items[:6]

        return _parse_hist(1), _parse_hist(2), _parse_hist(3)


# =====================================================================
# INTERFACCIA GRAFICA VAZN — FCTV33 PRO + SQUADRE/NAZIONI + PIP TWIXY
# =====================================================================
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


class VaznDesktopApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self._main_tid = threading.get_ident()
        self._ui_queue = queue.SimpleQueue()
        self.app_running = True
        self.config_data = self.load_config()
        get_font_family()
        init_theme = "Light" if str(self.config_data.get("theme", "Dark")).lower().startswith("l") else "Dark"
        ctk.set_appearance_mode(init_theme)
        _apply_custom_palette_globals(self.config_data.get("custom_theme") or {})

        self.title("VAZN")
        self.geometry("1520x880")
        self.minsize(1100, 680)
        self.configure(fg_color=C_BG_ROOT)
        self.attributes("-topmost", False)

        self._reminded_match_ids = set(self.config_data.get("reminded_match_ids") or [])
        self._reminded_match_meta = {}
        self._notified_match_ids = set()
        self._toast_frame = None
        self._toast_after_id = None
        self._active_route = "home"
        self._last_browse_route = "home"
        self._last_resp_size = (0, 0)
        self._win_ctrl = FramelessWindowController(self)
        self._window_max_locked = False
        self._fixed_workarea_geom = None
        if os.environ.get("VAZN_NATIVE_TITLEBAR") != "1":
            self._win_ctrl.enable_frameless()

        apply_windows_enterprise_integration(self)
        _set_win_titlebar_theme(self, init_theme)
        self._load_app_icon()

        # 1. Crea PRIMA il workspace radice cosi' sta SEMPRE sotto lo splash nello z-order di Tk (zero flash del menu!)
        self.workspace = tk.Frame(self, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.workspace.pack(side="top", fill="both", expand=True)

        # Mostra SUBITO lo splash HD minimale SOPRA self.workspace mentre UI + dati caricano in parallelo
        self._startup_splash_done = False
        self._ui_ready = False
        self._startup_prefetch_result = None
        self.startup_splash = VaznStartupSplash(
            self,
            win_ctrl=self._win_ctrl,
            on_close=self.on_close,
        )
        self.startup_splash.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        self.startup_splash.lift()
        try:
            self.update()
        except Exception:
            pass

        self.engine = FctvEngine()
        self.current_lang_id = int(self.config_data.get("lang_id", 8))

        # Avvia IN PARALLELO pre-caricamento indice loghi + fetch catalogo mentre _build_ui costruisce i widget!
        threading.Thread(target=_get_local_logos_engine, daemon=True).start()
        if os.environ.get("VAZN_SKIP_STARTUP_FETCH") != "1":
            self._start_parallel_startup_prefetch(self.current_lang_id)

        dvr_cfg = self.config_data.get("dvr") or {}
        self.engine.hls_proxy.dvr.configure(
            window_minutes=float(dvr_cfg.get("window_minutes", 30.0)),
            max_gb=float(dvr_cfg.get("max_gb", 2.0)),
        )
        sports_cache_dir = os.path.join(APP_DIR, ".sports_cache")
        self.provider_registry = ProviderRegistry(
            cache_dir=sports_cache_dir, fctv_engine=self.engine, config=self.config_data
        )
        self.sports_backend = LocalSportsBackendServer(
            self.provider_registry, config_saver=self._on_backend_config_saved
        )
        self.sports_backend.start()
        self._latest_snapshot = None
        self._sse_stop_event = None
        self._sse_thread = None
        self._mpv_cached_time_pos = 0.0
        self._mpv_last_probe_ts = 0.0
        self._complete_stats_panel = None

        # Stato applicazione & stream
        self.app_running = True
        self.current_sport_type = 0
        self.current_status_filter = "Tutte"  # Tutte | Live | In Attesa | ⭐ Preferiti | Host
        self.current_host_filter = "Tutti gli Host"
        self._host_bulk_probing = False
        self.current_lang_id = int(self.config_data.get("lang_id", 8))
        self.sidebar_mode = "Partite"  # Partite | Preferiti
        self.all_matches = []
        self.catalog_matches = []
        self._catalog_synced_ts = 0
        self._catalog_syncing = False
        self.last_fetch_error = ""
        self._search_after_id = None
        self._render_job_id = 0
        self._render_after_id = None
        self._match_visible_limit = 40
        self._match_page_size = 40
        self._last_match_render_sig = None
        self._sidebar_locked = False
        self._card_widgets_by_id = {}
        self._selected_card_mid = None
        self._hover_card_mid = None
        self._hover_leave_aid = None
        self._hover_anim_after = {}
        self._settings_win = None
        _ff = get_font_family()
        self._f_ui_9_b = ctk.CTkFont(_ff, 10, "bold")
        self._f_ui_10_b = ctk.CTkFont(_ff, 11, "bold")
        self._f_ui_11_b = ctk.CTkFont(_ff, 12, "bold")
        self._f_ui_12_b = ctk.CTkFont(_ff, 13, "bold")
        self._f_ui_13_b = ctk.CTkFont(_ff, 14, "bold")
        self._f_con_10_b = ctk.CTkFont("Consolas", 11, "bold")
        self._f_con_11_b = ctk.CTkFont("Consolas", 12, "bold")
        self._f_con_12_b = ctk.CTkFont("Consolas", 13, "bold")
        self._build_ui_icons()
        self.sport_counts = {}
        self.current_match = None
        self.current_streams = []
        self.current_stream_idx = 0
        self.current_host_page_url = ""
        self._failed_host_indices = set()
        self._stream_request_id = 0
        self._mc_request_id = 0
        self._playback_lock = threading.Lock()
        self._countdown_job_id = 0
        self._countdown_after_id = None
        self._countdown_target_ms = 0
        self._countdown_last_probe_ts = 0.0
        self._countdown_probe_inflight = False
        self._countdown_probe_backoff_until = 0.0
        self._vlc_ev_attached = False

        self.is_fullscreen = False
        self.is_theater = False
        self.is_pip = False
        self.is_paused = False
        self.video_aspect_ratio = 16.0 / 9.0
        self.saved_normal_geometry = "1520x880"

        # PiP Frameless + Mouse Wheel Resize (stile Twixy)
        self._pip_drag_mode = None
        self._pip_start_mouse = (0, 0)
        self._pip_start_rect = (0, 0, 480, 270)
        self._was_lbutton_down = False
        self._pip_wheel_lock = threading.Lock()
        self._pip_wheel_delta = 0
        self._pip_wheel_capture_active = False
        self._pip_hook_active = False
        self._pip_hook_tid = None
        self._pip_hook_proc = None
        self._last_mouse_pos = (0, 0)
        self._last_mouse_move_ts = time.time()
        self.fs_hud_visible = False
        self.pip_hud_visible = False

        # Cache loghi squadre/nazioni
        self._logo_cache = {}
        self._logo_loading = set()
        self._logo_executor = ThreadPoolExecutor(max_workers=6)

        # Timer countdown live per match in attesa & cache/tooltip host pre-avvio
        self._waiting_timer_labels = []
        self._host_detail_cache = {}
        self._host_probe_inflight = set()
        self._host_tooltip_win = None
        self._host_tooltip_after = None
        self._host_tooltip_mid = None

        # Chromecast, Firestick Wi-Fi & Smart TV DLNA
        self.cast_manager = VaznCastManager(
            saved_devices_getter=lambda: list(self.config_data.get("saved_cast_devices") or []),
            adb_key_path=os.path.join(APP_DIR, "vazn_adb_key.json"),
        )
        self.cast_devices = []
        self._cast_scanning = False
        self._active_cast_device = None
        self._cast_picker_win = None
        self._active_cast_proxy_url = ""
        self._active_cast_direct_url = ""
        self._active_cast_kind = "hls"

        # Motori Video (VLC 64-bit / MPV GPU) — inizializzati in background cosi' non bloccano mai lo splash
        self.vlc_instance = None
        self.vlc_player = None
        self.mpv_exe = None
        self.mpv_proc = None
        self.mpv_ipc_pipe = rf"\\.\pipe\vazn_mpv_{os.getpid()}"
        threading.Thread(target=self._init_video_engines, daemon=True).start()

        self._build_ui()
        self._build_fullscreen_hud()
        self._build_pip_hud()
        self._bind_shortcuts()

        # Mantiene lo splash in primo piano sopra i widget appena costruiti (zero flash)
        if self.startup_splash is not None and not self._startup_splash_done:
            try:
                self.startup_splash.lift()
            except Exception:
                pass
        self._ui_ready = True

        self.bind("<Configure>", self._on_root_configure, add="+")
        self.after(20, self._drain_ui_queue)
        self.after(60, self._sync_responsive_layout)
        self.after(100, lambda: self.attributes("-topmost", False))
        self.after(140, self._apply_window_and_taskbar_icons)
        if os.environ.get("VAZN_SKIP_STARTUP_FETCH") != "1":
            if self._startup_prefetch_result is not None:
                self.after(0, self._consume_startup_prefetch)
            self.after(12000, self._finish_startup_splash)
        elif os.environ.get("VAZN_KEEP_SPLASH") != "1":
            self.after(50, self._finish_startup_splash)
        self.after(60, self._poll_mouse_and_pip_interaction)
        self.after(1000, self._tick_waiting_timers)
        self.after(1200, self._scan_cast_devices_async)
        self.after(20000, self._cast_discovery_loop)
        self.after(60000, self._auto_refresh_loop)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _get_workarea_geometry(self):
        """Restituisce (w, h, x, y) dell'area utile dello schermo (esclusa taskbar)."""
        if sys.platform.startswith("win"):
            try:
                rect = wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                    wa_x = int(rect.left)
                    wa_y = int(rect.top)
                    wa_w = max(1060, int(rect.right - rect.left))
                    wa_h = max(640, int(rect.bottom - rect.top))
                    # Compensa i bordi/barra del titolo della finestra non-zoomed
                    try:
                        hwnd = get_root_hwnd(self)
                        w_r = wintypes.RECT()
                        c_r = wintypes.RECT()
                        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(w_r)) and ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(c_r)):
                            nc_w = max(0, (w_r.right - w_r.left) - (c_r.right - c_r.left))
                            nc_h = max(0, (w_r.bottom - w_r.top) - (c_r.bottom - c_r.top))
                            return max(1060, wa_w - nc_w), max(640, wa_h - nc_h), wa_x, wa_y
                    except Exception:
                        pass
                    return max(1060, wa_w - 16), max(640, wa_h - 38), wa_x, wa_y
            except Exception:
                pass
        return max(1060, self.winfo_screenwidth() - 16), max(640, self.winfo_screenheight() - 72), 0, 0

    def _lock_maximized_window(self, locked=True):
        """Compat no-op nella nuova shell frameless ridimensionabile (min 1100x680)."""
        self._window_max_locked = False

    def _apply_window_and_taskbar_icons(self):
        if not getattr(self, "app_running", True):
            return
        ico_path = getattr(self, "app_ico_path", None)
        if ico_path and os.path.isfile(ico_path):
            try:
                self.iconbitmap(ico_path)
            except Exception:
                pass
        wm_icons = getattr(self, "_wm_icons", None)
        if wm_icons:
            try:
                self.wm_iconphoto(True, *wm_icons)
            except Exception:
                pass
        if ico_path and sys.platform.startswith("win"):
            apply_win32_taskbar_icon(get_root_hwnd(self), ico_path)

    @staticmethod
    def _make_logo_with_violet_glow(sq_img, out_size=128):
        """Compone un alone radiale viola diffuso (#7838FF -> #963FFF) dietro al logo VAZN."""
        from PIL import ImageFilter
        canvas = Image.new("RGBA", (out_size, out_size), (0, 0, 0, 0))
        cx = cy = out_size // 2
        glow = Image.new("RGBA", (out_size, out_size), (0, 0, 0, 0))
        px = glow.load()
        max_r = out_size * 0.48
        for y in range(out_size):
            dy = y - cy
            for x in range(out_size):
                dx = x - cx
                dist = (dx * dx + dy * dy) ** 0.5
                if dist < max_r:
                    t = 1.0 - (dist / max_r)
                    alpha = int(95 * (t ** 2.3))
                    r = int(133 + 20 * t)
                    g = int(71 + 24 * t)
                    b = 245 + int(10 * t)
                    px[x, y] = (r, g, b, alpha)
        glow = glow.filter(ImageFilter.GaussianBlur(radius=max(4, out_size // 16)))
        canvas.alpha_composite(glow)
        logo_sz = int(out_size * 0.72)
        resized = sq_img.convert("RGBA").resize((logo_sz, logo_sz), _lanczos_resample())
        off = (out_size - logo_sz) // 2
        canvas.alpha_composite(resized, (off, off))
        return canvas

    def _load_app_icon(self):
        self.logo_ctk_image = None
        self._wm_icons = []
        self.app_ico_path = ensure_hq_logo_ico()

        img_src = LOGO_PNG_PATH if os.path.isfile(LOGO_PNG_PATH) else (self.app_ico_path or LOGO_ICO_PATH)
        if img_src and os.path.isfile(img_src):
            try:
                raw_img = Image.open(img_src)
                sq_img = prepare_square_logo_image(raw_img, trim_alpha=True, pad_ratio=0.05, min_canvas=512)
                self._wm_icons = [
                    ImageTk.PhotoImage(sq_img.resize((sz, sz), _lanczos_resample()))
                    for sz in (256, 64, 48, 32, 16)
                ]
                glow_logo = self._make_logo_with_violet_glow(sq_img, out_size=128)
                self.logo_ctk_image = ctk.CTkImage(light_image=glow_logo, dark_image=glow_logo, size=(42, 42))
            except Exception:
                pass

        self._apply_window_and_taskbar_icons()

    def _attach_vlc_events(self):
        if not self.vlc_player or self._vlc_ev_attached:
            return
        try:
            evm = self.vlc_player.event_manager()
            evm.event_attach(
                vlc.EventType.MediaPlayerEncounteredError,
                lambda _evt: self.after(0, lambda r=self._stream_request_id: self._handle_vlc_playback_error(r)),
            )
            self._vlc_ev_attached = True
        except Exception:
            pass

    def _post_ui(self, fn):
        """Accoda in modo 100% thread-safe una callback per il main thread Tk (evita deadlock Tcl)."""
        if getattr(self, "app_running", True):
            self._ui_queue.put(fn)

    def after(self, ms, func=None, *args):
        """Rende self.after() sicuro anche quando chiamato da thread secondari su Windows."""
        if func is not None and threading.get_ident() != getattr(self, "_main_tid", threading.get_ident()):
            cb = (lambda f=func, a=args: f(*a)) if args else func
            try:
                delay_ms = int(ms or 0)
            except Exception:
                delay_ms = 0
            if delay_ms <= 0:
                self._post_ui(cb)
            else:
                t = threading.Timer(max(0.001, delay_ms / 1000.0), lambda: self._post_ui(cb))
                t.daemon = True
                t.start()
            return None
        return super().after(ms, func, *args)

    def _drain_ui_queue(self):
        """Esegue sul main thread fino a 16 callback per tick senza mai congelare la GUI."""
        if not getattr(self, "app_running", True):
            return
        processed = 0
        while processed < 16:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                pass
            processed += 1
        if getattr(self, "app_running", True):
            delay = 8 if not self._ui_queue.empty() else 20
            super().after(delay, self._drain_ui_queue)

    def _init_video_engines(self):
        try:
            vlc_dir = find_vlc_directory(self.config_data.get("vlc_custom_dir"))
            if vlc_dir:
                inst = bind_vlc_runtime(vlc_dir)
                if inst:
                    player = inst.media_player_new()
                    self.vlc_instance = inst
                    self.vlc_player = player
                    self._attach_vlc_events()
                    self.config_data["vlc_custom_dir"] = vlc_dir

            self.mpv_exe = find_mpv_executable(self.config_data.get("mpv_custom_dir"))
            if getattr(self, "app_running", True):
                self.after(0, self.save_config)
        except Exception:
            pass

    def load_config(self):
        default_cfg = {
            "favorite_teams": ["Inter", "Juventus", "Milan", "Napoli", "Real Madrid", "Sinner"],
            "favorite_nations": ["Italy", "Italia", "England", "Spain", "Europe"],
            "favorite_match_ids": [],
            "lang_id": 8,
            "player_engine": "VLC (LibVLC)",
            "volume": 85,
            "vlc_custom_dir": "",
            "mpv_custom_dir": "",
            "theme": "Dark",
            "reminded_match_ids": [],
            "home_upcoming_filter": "italy",
            "sort_mode": "Importanza",
            "proxy_enabled": True,
            "dvr": {
                "window_minutes": 30,
                "max_gb": 2.0,
                "preroll_sec": 12,
                "sync_offsets": {},
            },
            "overlay": {
                "enabled": False,
                "corner": "top-right",
                "auto_hide_sec": 0,
            },
            "providers": {
                "allow_unofficial": True,
                "enabled": {"fctv33": True, "api_football": True, "sofascore": True},
            },
        }
        if os.path.isfile(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    default_cfg.update(loaded)
            except Exception:
                pass
        return default_cfg

    def save_config(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.config_data, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _build_ui_icons(self):
        """Genera icone vettoriali nitide 2x supersampled (Light/Dark auto-adattive stile Twixy)."""
        _rs = _lanczos_resample()

        def _vec(sz, light_col, dark_col, draw_fn):
            def _render(col):
                s = sz * 2
                im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
                d = ImageDraw.Draw(im)
                draw_fn(d, s, col)
                return im.resize((sz, sz), _rs)

            return ctk.CTkImage(light_image=_render(light_col), dark_image=_render(dark_col), size=(sz, sz))

        def _draw_gear(d, s, c):
            cx = cy = s // 2
            for k in range(8):
                ang = k * (math.pi / 4.0)
                x1, y1 = cx + int(round(math.cos(ang) * 9)), cy + int(round(math.sin(ang) * 9))
                x2, y2 = cx + int(round(math.cos(ang) * 14)), cy + int(round(math.sin(ang) * 14))
                d.line((x1, y1, x2, y2), fill=c, width=4)
            d.ellipse((cx - 10, cy - 10, cx + 10, cy + 10), outline=c, width=3)
            d.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), outline=c, width=3)

        def _draw_refresh(d, s, c):
            d.arc((4, 4, s - 4, s - 4), start=35, end=315, fill=c, width=3)
            d.polygon([(s - 4, 9), (s - 12, 6), (s - 7, 15)], fill=c)

        def _draw_fs(d, s, c):
            p, a, w = 4, 9, 4
            d.line((p, p + a, p, p, p + a, p), fill=c, width=w)
            d.line((s - p - a, p, s - p, p, s - p, p + a), fill=c, width=w)
            d.line((p, s - p - a, p, s - p, p + a, s - p), fill=c, width=w)
            d.line((s - p - a, s - p, s - p, s - p, s - p, s - p - a), fill=c, width=w)

        def _draw_pip(d, s, c):
            d.rounded_rectangle((3, 5, s - 3, s - 5), radius=3, outline=c, width=3)
            d.rounded_rectangle((s // 2 - 1, s // 2 - 1, s - 6, s - 8), radius=2, fill=c)

        def _draw_theater(d, s, c):
            d.rounded_rectangle((3, 7, s - 3, s - 7), radius=3, outline=c, width=3)
            d.line((9, s - 3, s - 9, s - 3), fill=c, width=3)

        def _draw_pause(d, s, c):
            d.rounded_rectangle((8, 6, 13, s - 6), radius=2, fill=c)
            d.rounded_rectangle((s - 13, 6, s - 8, s - 6), radius=2, fill=c)

        def _draw_play(d, s, c):
            d.polygon([(9, 6), (s - 6, s // 2), (9, s - 6)], fill=c)

        def _draw_vol(d, s, c):
            d.polygon([(4, 12), (10, 12), (17, 6), (17, s - 6), (10, s - 12), (4, s - 12)], fill=c)
            d.arc((16, 9, 24, s - 9), start=300, end=60, fill=c, width=3)
            d.arc((18, 5, 29, s - 5), start=305, end=55, fill=c, width=3)

        def _draw_chev_down(d, s, c):
            d.line((6, 10, s // 2, s - 9, s - 6, 10), fill=c, width=4)

        def _draw_expand(d, s, c):
            p, a, w = 4, 8, 3
            d.line((p + a, p, p, p, p, p + a), fill=c, width=w)
            d.line((s - p - a, s - p, s - p, s - p, s - p, s - p - a), fill=c, width=w)

        def _draw_close_x(d, s, c):
            d.line((7, 7, s - 7, s - 7), fill=c, width=4)
            d.line((s - 7, 7, 7, s - 7), fill=c, width=4)

        self._icon_settings = _vec(16, "#0f172a", "#ffffff", _draw_gear)
        self._icon_refresh = _vec(15, "#090d16", "#090d16", _draw_refresh)
        self._icon_fullscreen = _vec(15, "#090d16", "#090d16", _draw_fs)
        self._icon_fullscreen_white = _vec(15, "#ffffff", "#ffffff", _draw_fs)
        self._icon_pip = _vec(15, "#0f172a", "#ffffff", _draw_pip)
        self._icon_theater = _vec(15, "#0f172a", "#ffffff", _draw_theater)
        self._icon_pause = _vec(14, "#0f172a", "#ffffff", _draw_pause)
        self._icon_play = _vec(14, "#0f172a", "#ffffff", _draw_play)
        self._icon_volume = _vec(15, "#0f172a", "#c8cdcd", _draw_vol)
        self._icon_chev_down = _vec(14, "#0f172a", "#ffffff", _draw_chev_down)
        self._icon_expand = _vec(14, "#090d16", "#090d16", _draw_expand)
        self._icon_close_x = _vec(13, "#64748b", "#a2aaa5", _draw_close_x)

    def apply_theme(self, mode):
        target_mode = "Light" if str(mode).lower().startswith("l") or "bianco" in str(mode).lower() else "Dark"
        self.config_data["theme"] = target_mode
        self.save_config()

        self._deactivate_windows_window_header_manipulation = True
        for w in self.winfo_children():
            if isinstance(w, ctk.CTkToplevel):
                w._deactivate_windows_window_header_manipulation = True

        _hwnd = 0
        if sys.platform.startswith("win"):
            try:
                if self.winfo_ismapped():
                    _hwnd = int(self.winfo_id())
                    ctypes.windll.user32.SendMessageW(_hwnd, 0x000B, 0, 0)
            except Exception:
                _hwnd = 0

        try:
            if ctk.get_appearance_mode().lower() != target_mode.lower():
                ctk.set_appearance_mode(target_mode)
            try:
                self.configure(fg_color=C_BG_ROOT)
                tk.Tk.configure(self, bg=_tk_color(C_BG_ROOT))
            except Exception:
                pass
            for attr, col in (
                ("countdown_overlay", C_BG_SURFACE),
                ("fs_hud", C_BG_HEADER),
                ("pip_hud", C_BG_HEADER),
            ):
                w = getattr(self, attr, None)
                if w is not None:
                    try:
                        w.configure(bg=_tk_color(col))
                    except Exception:
                        pass
            try:
                _set_win_titlebar_theme(self, target_mode)
                if self._settings_win is not None and self._settings_win.winfo_exists():
                    _set_win_titlebar_theme(self._settings_win, target_mode)
            except Exception:
                pass
            if getattr(self, "current_sport_type", None) is not None:
                for sid, btn in getattr(self, "sport_btns", {}).items():
                    active = (sid == self.current_sport_type)
                    try:
                        btn.configure(
                            fg_color=C_ACCENT if active else C_BG_SEC,
                            text_color=C_ON_ACCENT if active else C_TEXT_MAIN,
                        )
                    except Exception:
                        pass
            self._last_match_render_sig = None
            self._render_match_list(reset_scroll=False)
        finally:
            if _hwnd and sys.platform.startswith("win"):
                try:
                    ctypes.windll.user32.SendMessageW(_hwnd, 0x000B, 1, 0)
                    ctypes.windll.user32.RedrawWindow(_hwnd, None, None, 0x0085)
                except Exception:
                    pass

    def _apply_custom_theme_to_live_ui(self, old_snapshot):
        """Ricolora in tempo reale tutti i widget CTk esistenti mappando la vecchia palette sulla nuova."""
        g = globals()
        color_map = {}
        for k in _DEFAULT_PALETTE:
            old_v = old_snapshot.get(k)
            new_v = g.get(k)
            if old_v == new_v:
                continue
            if isinstance(old_v, (tuple, list)):
                color_map[tuple(str(x).lower() for x in old_v)] = new_v
                for x in old_v:
                    color_map[str(x).lower()] = new_v
            elif isinstance(old_v, str):
                color_map[old_v.lower()] = new_v

        def _remap(val):
            if val is None or val == "transparent":
                return None
            if isinstance(val, (tuple, list)):
                k = tuple(str(x).lower() for x in val)
                if k in color_map:
                    return color_map[k]
                if len(val) == 2 and str(val[1]).lower() in color_map:
                    return color_map[str(val[1]).lower()]
                return None
            if isinstance(val, str):
                return color_map.get(val.lower())
            return None

        props = (
            "fg_color", "text_color", "border_color", "hover_color",
            "button_color", "button_hover_color", "selected_color", "selected_hover_color",
            "dropdown_fg_color", "dropdown_hover_color", "progress_color",
        )
        stack = [self]
        visited = set()
        while stack:
            w = stack.pop()
            wid = id(w)
            if wid in visited:
                continue
            visited.add(wid)
            try:
                if not w.winfo_exists():
                    continue
            except Exception:
                continue
            if isinstance(w, (ctk.CTkBaseClass, ctk.CTk, ctk.CTkToplevel)):
                upd = {}
                for p in props:
                    try:
                        cur = w.cget(p)
                    except Exception:
                        continue
                    nv = _remap(cur)
                    if nv is not None and nv != cur:
                        upd[p] = nv
                if upd:
                    try:
                        w.configure(**upd)
                    except Exception:
                        pass
            try:
                for ch in w.winfo_children():
                    stack.append(ch)
            except Exception:
                pass

        try:
            self.configure(fg_color=C_BG_ROOT)
            tk.Tk.configure(self, bg=_tk_color(C_BG_ROOT))
        except Exception:
            pass
        self._last_match_render_sig = None
        self._last_mc_events_sig = None
        self._render_match_list(reset_scroll=False)

    def open_custom_theme_editor(self):
        """Apre il menu per personalizzare manualmente tutti i colori del tema divisi per categoria."""
        from tkinter import colorchooser

        existing = getattr(self, "_custom_theme_win", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.lift()
                    existing.focus_force()
                    return
            except Exception:
                pass

        dlg = ctk.CTkToplevel(self)
        self._custom_theme_win = dlg
        dlg.title("VAZN — Personalizza Tema")
        dlg.geometry("560x640")
        dlg.minsize(500, 520)
        dlg.configure(fg_color=C_BG_SIDEBAR)
        dlg.transient(self._settings_win if (self._settings_win and self._settings_win.winfo_exists()) else self)
        _set_win_titlebar_theme(dlg, self.config_data.get("theme", "Dark"))
        dlg.after(80, dlg.lift)

        ctk.CTkLabel(
            dlg, text="🎨 Personalizza Colori Tema", font=ctk.CTkFont("Segoe UI", 17, "bold"), text_color=C_ACCENT
        ).pack(pady=(14, 2))
        ctk.CTkLabel(
            dlg, text="Scegli il colore per ogni categoria: pulsanti, sfondi, scritte, bordi e badge.",
            font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_DIM
        ).pack(pady=(0, 10))

        scroll = ctk.CTkScrollableFrame(dlg, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=14, pady=(0, 10))

        working = dict(self.config_data.get("custom_theme") or {})
        row_controls = {}

        def _default_hex_for(const_name):
            return _tk_color(_DEFAULT_PALETTE[const_name]).upper()

        for key, title, desc, const_name in _CUSTOM_THEME_CATEGORIES:
            cur_hex = _normalize_hex_color(working.get(key)) or _default_hex_for(const_name)
            row = ctk.CTkFrame(scroll, fg_color=C_BG_CARD, corner_radius=10, border_width=1, border_color=C_BORDER)
            row.pack(fill="x", pady=4)

            left = ctk.CTkFrame(row, fg_color="transparent")
            left.pack(side="left", fill="both", expand=True, padx=12, pady=8)
            ctk.CTkLabel(left, text=title, font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=C_TEXT_MAIN, anchor="w").pack(fill="x")
            ctk.CTkLabel(left, text=desc, font=ctk.CTkFont("Segoe UI", 10), text_color=C_TEXT_DIM, anchor="w").pack(fill="x")

            right = ctk.CTkFrame(row, fg_color="transparent")
            right.pack(side="right", padx=10, pady=8)

            hex_var = ctk.StringVar(value=cur_hex)
            swatch = ctk.CTkButton(
                right, text="", width=36, height=28, corner_radius=7,
                fg_color=cur_hex, hover_color=cur_hex, border_width=1, border_color=C_BORDER,
            )
            swatch.pack(side="left", padx=(0, 6))

            entry = ctk.CTkEntry(
                right, textvariable=hex_var, width=82, height=28, corner_radius=7,
                fg_color=C_BG_INPUT, border_color=C_BORDER, text_color=C_TEXT_MAIN,
                font=ctk.CTkFont("Consolas", 11, "bold"),
            )
            entry.pack(side="left", padx=(0, 6))

            def _sync_hex(k=key, hv=hex_var, sw=swatch):
                hx = _normalize_hex_color(hv.get())
                if hx:
                    working[k] = hx
                    sw.configure(fg_color=hx, hover_color=hx)

            def _pick(k=key, hv=hex_var, sw=swatch, t=title):
                init_c = _normalize_hex_color(hv.get()) or "#8547F5"
                res = colorchooser.askcolor(color=init_c, title=f"Colore — {t}", parent=dlg)
                if res and res[1]:
                    hx = str(res[1]).upper()
                    hv.set(hx)
                    working[k] = hx
                    sw.configure(fg_color=hx, hover_color=hx)

            def _reset_one(k=key, cn=const_name, hv=hex_var, sw=swatch):
                working.pop(k, None)
                dh = _default_hex_for(cn)
                hv.set(dh)
                sw.configure(fg_color=dh, hover_color=dh)

            swatch.configure(command=_pick)
            entry.bind("<FocusOut>", lambda _e, fn=_sync_hex: fn())
            entry.bind("<Return>", lambda _e, fn=_sync_hex: fn())

            ctk.CTkButton(
                right, text="↺", width=28, height=28, corner_radius=7,
                fg_color=C_BG_INPUT, hover_color=C_BG_CARD_HOVER, text_color=C_TEXT_SUB,
                font=ctk.CTkFont("Segoe UI", 12, "bold"), command=_reset_one,
            ).pack(side="left")

            row_controls[key] = (hex_var, swatch, const_name)

        bar = ctk.CTkFrame(dlg, fg_color="transparent")
        bar.pack(fill="x", padx=14, pady=(2, 14))

        def _apply_and_save():
            for k, (hv, sw, cn) in row_controls.items():
                hx = _normalize_hex_color(hv.get())
                if hx and hx != _default_hex_for(cn):
                    working[k] = hx
                    sw.configure(fg_color=hx, hover_color=hx)
                elif hx == _default_hex_for(cn):
                    working.pop(k, None)
            old_snap = {k: globals().get(k) for k in _DEFAULT_PALETTE}
            self.config_data["custom_theme"] = dict(working)
            self.save_config()
            _apply_custom_palette_globals(working)
            self._apply_custom_theme_to_live_ui(old_snap)

        def _reset_all():
            working.clear()
            for k, (hv, sw, cn) in row_controls.items():
                dh = _default_hex_for(cn)
                hv.set(dh)
                sw.configure(fg_color=dh, hover_color=dh)
            old_snap = {k: globals().get(k) for k in _DEFAULT_PALETTE}
            self.config_data["custom_theme"] = {}
            self.save_config()
            _apply_custom_palette_globals({})
            self._apply_custom_theme_to_live_ui(old_snap)

        ctk.CTkButton(
            bar, text="↺ Ripristina Predefiniti", height=34, corner_radius=8,
            fg_color=C_BG_CARD, hover_color=C_BG_CARD_HOVER, text_color=C_TEXT_MAIN,
            border_width=1, border_color=C_BORDER,
            font=ctk.CTkFont("Segoe UI", 11, "bold"), command=_reset_all,
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))

        ctk.CTkButton(
            bar, text="✓ Applica & Salva Tema", height=34, corner_radius=8,
            fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER, text_color=C_ON_ACCENT,
            font=ctk.CTkFont("Segoe UI", 11, "bold"), command=_apply_and_save,
        ).pack(side="right", fill="x", expand=True, padx=(6, 0))

    def _clear_app_cache(self):
        cnt = len(self._logo_cache)
        self._logo_cache.clear()
        self._logo_loading.clear()
        self._host_detail_cache.clear()
        self._host_probe_inflight.clear()
        try:
            with self.engine._catalog_lock:
                self.engine._catalog_cache.clear()
        except Exception:
            pass
        self._catalog_synced_ts = 0
        self._last_match_render_sig = None
        return cnt

    def open_settings_dialog(self):
        if self._settings_win is not None:
            try:
                if self._settings_win.winfo_exists():
                    self._settings_win.lift()
                    self._settings_win.focus_force()
                    return
            except Exception:
                pass

        dlg = ctk.CTkToplevel(self)
        self._settings_win = dlg
        dlg.title("VAZN — Impostazioni & Prestazioni")
        dlg.geometry("500x540")
        dlg.minsize(460, 480)
        dlg.configure(fg_color=C_BG_SIDEBAR)
        dlg.transient(self)
        _set_win_titlebar_theme(dlg, self.config_data.get("theme", "Dark"))
        dlg.after(80, dlg.lift)

        ctk.CTkLabel(
            dlg, text="⚙ Impostazioni VAZN", font=ctk.CTkFont("Segoe UI", 17, "bold"), text_color=C_ACCENT
        ).pack(pady=(16, 4))
        ctk.CTkLabel(
            dlg, text="Tema, motore video, proxy anti-blocco e gestione cache",
            font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_DIM
        ).pack(pady=(0, 12))

        scroll = ctk.CTkScrollableFrame(dlg, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=16, pady=(0, 14))

        # 1. Aspetto (Tema Scuro / Bianco stile Twixy)
        sec_theme = ctk.CTkFrame(scroll, fg_color=C_BG_CARD, corner_radius=12, border_width=1, border_color=C_BORDER)
        sec_theme.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(sec_theme, text="🎨 Aspetto & Tema", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=C_TEXT_MAIN).pack(anchor="w", padx=14, pady=(10, 6))

        cur_th = "Tema Bianco" if str(self.config_data.get("theme", "Dark")).lower().startswith("l") else "Tema Scuro"
        th_var = ctk.StringVar(value=cur_th)
        th_seg = ctk.CTkSegmentedButton(
            sec_theme, values=["Tema Scuro", "Tema Bianco"], variable=th_var, height=32,
            fg_color=C_BG_INPUT, selected_color=C_ACCENT, selected_hover_color=C_ACCENT_HOVER,
            text_color=C_TEXT_MAIN, font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=lambda val: self.apply_theme("Light" if "Bianco" in val else "Dark"),
        )
        th_seg.pack(fill="x", padx=14, pady=(0, 8))

        ctk.CTkButton(
            sec_theme, text="🎨 Personalizza Colori Tema...", height=32, corner_radius=8,
            fg_color=C_BG_INPUT, hover_color=C_ACCENT, text_color=C_TEXT_MAIN,
            border_width=1, border_color=C_BORDER,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self.open_custom_theme_editor,
        ).pack(fill="x", padx=14, pady=(0, 12))

        # 2. Motore Video & Percorsi
        sec_eng = ctk.CTkFrame(scroll, fg_color=C_BG_CARD, corner_radius=12, border_width=1, border_color=C_BORDER)
        sec_eng.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(sec_eng, text="🎬 Motore Video & Streaming", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=C_TEXT_MAIN).pack(anchor="w", padx=14, pady=(10, 6))

        ctk.CTkOptionMenu(
            sec_eng, variable=self.engine_var, height=32, corner_radius=8,
            fg_color=C_BG_INPUT, button_color=C_ACCENT, button_hover_color=C_ACCENT_HOVER,
            text_color=C_TEXT_MAIN, font=ctk.CTkFont("Segoe UI", 11, "bold"),
            values=["VLC (LibVLC)", "MPV (GPU Engine)"],
            command=self.on_engine_changed,
        ).pack(fill="x", padx=14, pady=(0, 8))

        def _toggle_proxy():
            self.config_data["proxy_enabled"] = bool(self.proxy_mode_var.get())
            self.save_config()

        ctk.CTkSwitch(
            sec_eng, text="Proxy Anti-Blocco HLS integrato", variable=self.proxy_mode_var,
            progress_color=C_LIVE, button_color="#ffffff",
            font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=C_TEXT_MAIN,
            command=_toggle_proxy,
        ).pack(anchor="w", padx=14, pady=(2, 10))

        # Percorsi custom VLC / MPV
        vlc_row = ctk.CTkFrame(sec_eng, fg_color="transparent")
        vlc_row.pack(fill="x", padx=14, pady=(0, 6))
        vlc_ent = ctk.CTkEntry(vlc_row, placeholder_text="Cartella VLC (opzionale)", fg_color=C_BG_INPUT, border_color=C_BORDER, height=30)
        vlc_ent.insert(0, self.config_data.get("vlc_custom_dir", ""))
        vlc_ent.pack(side="left", fill="x", expand=True, padx=(0, 6))

        def _browse_vlc():
            p = filedialog.askdirectory(title="Seleziona cartella VLC (contiene libvlc.dll)")
            if p:
                vlc_ent.delete(0, tk.END)
                vlc_ent.insert(0, p)
                self.config_data["vlc_custom_dir"] = p
                self._init_video_engines()

        ctk.CTkButton(vlc_row, text="Sfoglia VLC", width=92, height=30, fg_color=C_BG_INPUT, hover_color=C_ACCENT, text_color=C_TEXT_MAIN, command=_browse_vlc).pack(side="right")

        mpv_row = ctk.CTkFrame(sec_eng, fg_color="transparent")
        mpv_row.pack(fill="x", padx=14, pady=(0, 12))
        mpv_ent = ctk.CTkEntry(mpv_row, placeholder_text="Percorso MPV (mpv.exe, opzionale)", fg_color=C_BG_INPUT, border_color=C_BORDER, height=30)
        mpv_ent.insert(0, self.config_data.get("mpv_custom_dir", ""))
        mpv_ent.pack(side="left", fill="x", expand=True, padx=(0, 6))

        def _browse_mpv():
            p = filedialog.askopenfilename(title="Seleziona eseguibile mpv.exe", filetypes=[("MPV", "mpv.exe"), ("Tutti", "*.*")])
            if p:
                mpv_ent.delete(0, tk.END)
                mpv_ent.insert(0, p)
                self.config_data["mpv_custom_dir"] = p
                self._init_video_engines()

        ctk.CTkButton(mpv_row, text="Sfoglia MPV", width=92, height=30, fg_color=C_BG_INPUT, hover_color=C_ACCENT, text_color=C_TEXT_MAIN, command=_browse_mpv).pack(side="right")

        # 3. Cache & Manutenzione
        sec_cache = ctk.CTkFrame(scroll, fg_color=C_BG_CARD, corner_radius=12, border_width=1, border_color=C_BORDER)
        sec_cache.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(sec_cache, text="⚡ Cache & Prestazioni", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=C_TEXT_MAIN).pack(anchor="w", padx=14, pady=(10, 4))

        cache_info = ctk.CTkLabel(
            sec_cache,
            text=f"Loghi in memoria: {len(self._logo_cache)}   •   Catalogo in memoria: {len(self.catalog_matches)} eventi",
            font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_DIM,
        )
        cache_info.pack(anchor="w", padx=14, pady=(0, 8))

        def _do_clear():
            cleared = self._clear_app_cache()
            cache_info.configure(text=f"✔ Cache svuotata ({cleared} loghi rimossi)! Aggiornamento lista...", text_color=C_LIVE)
            self.refresh_matches()

        ctk.CTkButton(
            sec_cache, text="🧹 Svuota Cache & Ricarica Eventi", height=32, corner_radius=8,
            fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER, text_color=C_ON_ACCENT,
            font=ctk.CTkFont("Segoe UI", 11, "bold"), command=_do_clear,
        ).pack(fill="x", padx=14, pady=(0, 12))

        # 4. DVR, Live Stats Overlay & Provider Sportivi
        sec_sports = ctk.CTkFrame(scroll, fg_color=C_BG_CARD, corner_radius=12, border_width=1, border_color=C_BORDER)
        sec_sports.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            sec_sports, text="📊 Statistiche Live, Overlay HUD & DVR",
            font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=C_TEXT_MAIN,
        ).pack(anchor="w", padx=14, pady=(10, 6))

        prov_cfg = dict(self.config_data.get("providers") or {})
        unoff_var = tk.BooleanVar(value=bool(prov_cfg.get("allow_unofficial", True)))

        def _toggle_unoff():
            val = bool(unoff_var.get())
            self.config_data.setdefault("providers", {})["allow_unofficial"] = val
            self.save_config()
            self._push_backend_config()

        ctk.CTkSwitch(
            sec_sports,
            text="Consenti provider non ufficiali (Sofascore / ESPN)",
            variable=unoff_var,
            progress_color=C_LIVE,
            button_color="#ffffff",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=C_TEXT_MAIN,
            command=_toggle_unoff,
        ).pack(anchor="w", padx=14, pady=(2, 8))

        ov_cfg = dict(self.config_data.get("overlay") or {})
        ov_var = tk.BooleanVar(value=bool(ov_cfg.get("enabled", False)))

        def _toggle_ov():
            val = bool(ov_var.get())
            if val != self.live_overlay.enabled:
                self.toggle_live_overlay()

        ctk.CTkSwitch(
            sec_sports,
            text="Live Stats Overlay sopra il video",
            variable=ov_var,
            progress_color=C_ACCENT,
            button_color="#ffffff",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=C_TEXT_MAIN,
            command=_toggle_ov,
        ).pack(anchor="w", padx=14, pady=(0, 8))

        ov_pos_row = ctk.CTkFrame(sec_sports, fg_color="transparent")
        ov_pos_row.pack(fill="x", padx=14, pady=(0, 6))
        ctk.CTkLabel(ov_pos_row, text="Angolo Overlay:", font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_SUB).pack(side="left")

        def _on_corner_pick(val):
            self.config_data.setdefault("overlay", {})["corner"] = val
            self.live_overlay.set_corner(val)
            self.save_config()

        corner_menu = ctk.CTkOptionMenu(
            ov_pos_row,
            values=list(CORNER_POSITIONS),
            width=140,
            height=28,
            fg_color=C_BG_INPUT,
            button_color=C_ACCENT,
            text_color=C_TEXT_MAIN,
            command=_on_corner_pick,
        )
        corner_menu.set(str(ov_cfg.get("corner", "top-right")))
        corner_menu.pack(side="right")

    # =================================================================
    # COSTRUZIONE GUI VAZN (PIXEL-FAITHFUL DARK PURPLE SHELL + HOME)
    # =================================================================
    def _build_ui(self):
        ff = get_font_family()
        self._sidebar_collapsed = False
        self._sidebar_animating = False
        self._sidebar_cur_w = 300

        # Hidden / shared state variables for filters & compatibility
        self.search_var = tk.StringVar()
        self.panel_mode_var = ctk.StringVar(value="📺 Tutte le Partite")
        self.status_var = ctk.StringVar(value="Tutte")
        self.engine_var = ctk.StringVar(value=self.config_data.get("player_engine", "VLC (LibVLC)"))
        cur_lang_name = next((n for n, lid, _ in LANGUAGES_LIST if lid == self.current_lang_id), "Italiano")
        self.lang_var = ctk.StringVar(value=cur_lang_name)
        self._comp_filter_var = ctk.StringVar(value="Tutte le competizioni")
        self._team_filter_var = ctk.StringVar(value="Tutte le squadre")
        self.sort_var = ctk.StringVar(value=self.config_data.get("sort_mode", "Importanza"))
        self.sport_btns = {}
        self._sport_pill_btns = {}
        self._tipo_pill_btns = {}
        self._hero_tab_btns = {}

        # 1. WORKSPACE RADICE (#07051A) — gia' creato prima dello splash per evitare qualsiasi flash del menu
        if not hasattr(self, "workspace") or not self.workspace.winfo_exists():
            self.workspace = tk.Frame(self, bg=TOK_BG_APP, bd=0, highlightthickness=0)
            self.workspace.pack(side="top", fill="both", expand=True)

        # 1A. SIDEBAR FISSA 300px (responsive 84px < 1100px, 6 sezioni inclusa Statistiche, NO Gaming Mode)
        self.nav_sidebar = VaznSidebar(
            self.workspace,
            on_navigate=self._navigate_route,
            win_ctrl=self._win_ctrl,
        )
        self.nav_sidebar.pack(side="left", fill="y")

        # 2. COLONNA DESTRA MAIN (Titlebar 36px + Main Area + Conditional Player Bar)
        self.right_shell = tk.Frame(self.workspace, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.right_shell.pack(side="right", fill="both", expand=True)

        # 2A. STRISCIA DRAGGABLE 36px + 3 CONTROLLI FINESTRA CUSTOM 48x32
        self.titlebar_strip = VaznTitlebarStrip(
            self.right_shell,
            win_ctrl=self._win_ctrl,
            on_close=self.on_close,
        )
        self.titlebar_strip.pack(side="top", fill="x")
        self.header = self.titlebar_strip  # compat alias

        # 2B. AREA PRINCIPALE
        self.main_area = tk.Frame(self.right_shell, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.main_area.pack(side="top", fill="both", expand=True)

        def _toggle_quick_theme():
            cur = str(self.config_data.get("theme", "Dark")).lower()
            self.apply_theme("Dark" if cur.startswith("l") else "Light")

        # --- VISTA 1: HOME SINGOLA SCHERMATA (compattata, ZERO scrollbar verticale!) ---
        self.home_container = tk.Frame(self.main_area, bg=TOK_BG_APP, bd=0, highlightthickness=0)

        self.home_top_bar = VaznTopBar(
            self.home_container,
            search_var=self.search_var,
            on_search_typed=self._on_search_changed,
            on_search_enter=self._apply_search_query,
            on_clear_search=self._clear_search,
            on_toggle_theme=_toggle_quick_theme,
            on_refresh=self.refresh_matches,
            on_favorites=lambda: self._navigate_route("favorites"),
            on_settings=self.open_settings_dialog,
        )
        self.home_top_bar.pack(side="top", fill="x")

        self.home_view = VaznHomeView(
            self.home_container,
            on_navigate=self._navigate_route,
            on_select_sport=self._open_sport_from_home,
            on_open_match=self.select_and_play_match,
            on_toggle_remind=self._toggle_match_reminder,
            on_edit_favorites=self.open_favorites_manager,
            request_badge_photo=self._request_badge_photo,
            get_reminded_ids=lambda: self._reminded_match_ids,
            upcoming_filter=self.config_data.get("home_upcoming_filter", "italy"),
            on_change_upcoming_filter=self._on_home_upcoming_filter_changed,
            is_favorite_fn=lambda m: self._is_match_favorite(m)[0],
            on_return_to_match=self._show_player_view,
            on_close_match=self.close_current_match,
            on_profile_rebuilt=self._sync_video_canvas_host,
        )
        self.home_view.pack(side="top", fill="both", expand=True)
        self.search_entry = self.home_top_bar.search_entry

        # --- VISTA 2: INNER ROUTES (Live, Categorie, Top Matches, Preferiti, Statistiche, Player) ---
        self.inner_container = tk.Frame(self.main_area, bg=TOK_BG_APP, bd=0, highlightthickness=0)

        self.inner_top_bar = VaznTopBar(
            self.inner_container,
            search_var=self.search_var,
            on_search_typed=self._on_search_changed,
            on_search_enter=self._apply_search_query,
            on_clear_search=self._clear_search,
            on_toggle_theme=_toggle_quick_theme,
            on_refresh=self.refresh_matches,
            on_favorites=lambda: self._navigate_route("favorites"),
            on_settings=self.open_settings_dialog,
        )
        self.inner_top_bar.pack(side="top", fill="x")

        # Banner compatto "Torna al Player" (visibile solo se c'è un match in riproduzione mentre si sfogliano le viste)
        self.return_player_bar = ctk.CTkFrame(
            self.inner_container,
            fg_color=TOK_SURFACE,
            border_width=1,
            border_color=TOK_STROKE_ACCENT,
            corner_radius=12,
            height=44,
        )
        self.return_player_bar.pack_propagate(False)
        self._return_player_lbl = ctk.CTkLabel(
            self.return_player_bar,
            text="Riproduzione in corso",
            font=ctk.CTkFont(ff, 13, "bold"),
            text_color=TOK_TEXT_0,
            anchor="w",
        )
        self._return_player_lbl.pack(side="left", padx=16, fill="x", expand=True)
        self.return_close_btn = ctk.CTkButton(
            self.return_player_bar,
            text="Chiudi",
            width=76,
            height=30,
            corner_radius=9,
            fg_color="#19172A",
            hover_color=TOK_LIVE,
            text_color=TOK_TEXT_0,
            border_width=1,
            border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 12, "bold"),
            command=self.close_current_match,
        )
        self.return_close_btn.pack(side="right", padx=(4, 10), pady=6)
        self.return_player_btn = ctk.CTkButton(
            self.return_player_bar,
            text="Torna alla partita",
            image=get_ui_icon_ctk("play", "#FFFFFF", 14),
            compound="left",
            width=158,
            height=30,
            corner_radius=9,
            fg_color=TOK_PRIMARY,
            hover_color="#7B4FF8",
            text_color="#FFFFFF",
            font=ctk.CTkFont(ff, 12, "bold"),
            command=self._show_player_view,
        )
        self.return_player_btn.pack(side="right", padx=(6, 4), pady=6)
        self.header_back_btn = None  # gestito direttamente nella scoreboard_bar del player

        self.inner_stack = tk.Frame(self.inner_container, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.inner_stack.pack(side="top", fill="both", expand=True)

        # --- 2B-1. PANNELLO LISTA EVENTI / LIVE / PREFERITI (con filtri avanzati spostati qui) ---
        self.matches_panel = ctk.CTkFrame(self.inner_stack, fg_color=C_BG_ROOT, corner_radius=0, border_width=0)

        view_hdr = tk.Frame(self.matches_panel, bg=TOK_BG_APP, height=56)
        view_hdr.pack(fill="x", padx=36, pady=(18, 8))
        view_hdr.pack_propagate(False)

        hero_accent_cnv = tk.Canvas(view_hdr, width=5, height=32, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        hero_accent_cnv.pack(side="left", padx=(0, 16), pady=12)
        self._list_bar_ref = ImageTk.PhotoImage(render_vertical_accent_bar(5, 32, 3))
        hero_accent_cnv.create_image(0, 0, image=self._list_bar_ref, anchor="nw")

        self._list_title_lbl = tk.Label(
            view_hdr,
            text="Top Matches — Calcio",
            font=px_font(24, "bold"),
            fg=TOK_TEXT_0,
            bg=TOK_BG_APP,
            anchor="w",
        )
        self._list_title_lbl.pack(side="left")

        self.match_count_lbl = tk.Label(
            view_hdr,
            text="0 eventi",
            font=px_font(14, "normal"),
            fg=TOK_TEXT_3,
            bg=TOK_BG_APP,
        )
        self.match_count_lbl.pack(side="right", padx=(0, 8))

        # Barra filtri avanzati compatta (spostata dalla vecchia sidebar qui, stile token VAZN)
        flt_bar = ctk.CTkFrame(
            self.matches_panel,
            fg_color=TOK_SURFACE,
            border_width=1,
            border_color=TOK_STROKE,
            corner_radius=14,
            height=52,
        )
        flt_bar.pack(fill="x", padx=36, pady=(0, 10))
        flt_bar.pack_propagate(False)

        def _set_tipo(val):
            self.panel_mode_var.set("📺 Tutte le Partite")
            self.status_var.set(val)
            self._sync_tipo_pills(val)
            self._on_status_filter_changed(val)

        # Stato: Tutti / Live / Prossimi / Italia
        tipo_wrap = ctk.CTkFrame(flt_bar, fg_color="transparent")
        tipo_wrap.pack(side="left", padx=(8, 4), pady=9)
        for lbl_t, val_t in (("Tutti", "Tutte"), ("Live", "Live"), ("Prossimi", "In Attesa"), ("Italia", "Italia")):
            b = ctk.CTkButton(
                tipo_wrap,
                text=lbl_t,
                width=58,
                height=32,
                corner_radius=9,
                fg_color=TOK_PRIMARY if val_t == "Tutte" else "#19172A",
                hover_color="#7B4FF8" if val_t == "Tutte" else TOK_SURFACE_HOVER,
                text_color="#FFFFFF" if val_t == "Tutte" else TOK_TEXT_2,
                border_width=0,
                font=ctk.CTkFont(ff, 11, "bold"),
                command=lambda v=val_t: _set_tipo(v),
            )
            b.pack(side="left", padx=2)
            self._tipo_pill_btns[val_t] = b

        ctk.CTkFrame(flt_bar, fg_color=TOK_STROKE, width=1, height=24).pack(side="left", padx=4, pady=14)

        # Sport rapidi inline con PNG dedicati (Tutti, Calcio, Basket, Tennis, Altri)
        sp_wrap = ctk.CTkFrame(flt_bar, fg_color="transparent")
        sp_wrap.pack(side="left", padx=2, pady=9)
        for sid, sname, _sico in SPORTS_PRIMARY:
            lbl_s = "Tutti" if sid == 0 else sname
            sp_img = _get_sport_ctk_icon(sid, sname, size=(16, 16)) if sid != 0 else None
            sb = ctk.CTkButton(
                sp_wrap,
                text=lbl_s,
                image=sp_img,
                compound="left",
                width=0,
                height=32,
                corner_radius=9,
                fg_color=TOK_PRIMARY if sid == 0 else "transparent",
                hover_color="#7B4FF8" if sid == 0 else TOK_SURFACE_HOVER,
                text_color="#FFFFFF" if sid == 0 else TOK_TEXT_2,
                border_width=0,
                font=ctk.CTkFont(ff, 11, "bold" if sid == 0 else "normal"),
                command=lambda s=sid: self.select_sport(s),
            )
            sb.pack(side="left", padx=1)
            self.sport_btns[sid] = sb

        more_sp_img = _get_sport_ctk_icon(90, "Altri Sport", size=(16, 16))
        self.more_sports_btn = ctk.CTkButton(
            sp_wrap,
            text="Altri",
            image=more_sp_img,
            compound="left",
            width=58,
            height=32,
            corner_radius=9,
            fg_color="transparent",
            hover_color=TOK_SURFACE_HOVER,
            text_color=TOK_TEXT_2,
            border_width=0,
            font=ctk.CTkFont(ff, 11),
            command=self.open_more_sports_sheet,
        )
        self.more_sports_btn.pack(side="left", padx=1)

        def _reset_inline_filters():
            self.search_var.set("")
            self.panel_mode_var.set("📺 Tutte le Partite")
            self.status_var.set("Tutte")
            self.current_status_filter = "Tutte"
            self._comp_filter_var.set("Tutte le competizioni")
            self._team_filter_var.set("Tutte le squadre")
            default_sort = "Importanza" if self._active_route == "events" else "Live prima"
            default_sport = 1 if self._active_route == "events" else 0
            self.sort_var.set(default_sort)
            self._sync_tipo_pills("Tutte")
            self._on_sort_changed(default_sort)
            self.select_sport(default_sport)

        # Destra barra filtri: Reset + Ordina + Squadra + Competizione
        ctk.CTkButton(
            flt_bar,
            text="Reset",
            width=50,
            height=32,
            corner_radius=9,
            fg_color="#19172A",
            hover_color=TOK_PRIMARY,
            text_color=TOK_TEXT_2,
            font=ctk.CTkFont(ff, 11, "bold"),
            command=_reset_inline_filters,
        ).pack(side="right", padx=(2, 8), pady=10)

        self.sort_menu = ctk.CTkOptionMenu(
            flt_bar,
            variable=self.sort_var,
            width=114,
            height=32,
            corner_radius=9,
            fg_color="#19172A",
            button_color="#23203A",
            button_hover_color=TOK_PRIMARY,
            dropdown_fg_color="#15132A",
            dropdown_hover_color=TOK_SURFACE_HOVER,
            text_color=TOK_TEXT_1,
            font=ctk.CTkFont(ff, 11),
            values=["Importanza", "Live prima", "Orario", "Preferiti prima", "Campionato"],
            command=self._on_sort_changed,
        )
        self.sort_menu.pack(side="right", padx=2, pady=10)

        self._team_filter_menu = ctk.CTkOptionMenu(
            flt_bar,
            variable=self._team_filter_var,
            width=130,
            height=32,
            corner_radius=9,
            fg_color="#19172A",
            button_color="#23203A",
            button_hover_color=TOK_PRIMARY,
            dropdown_fg_color="#15132A",
            dropdown_hover_color=TOK_SURFACE_HOVER,
            text_color=TOK_TEXT_1,
            font=ctk.CTkFont(ff, 11),
            values=["Tutte le squadre"],
            command=lambda v: self.search_var.set("" if v == "Tutte le squadre" else v),
        )
        self._team_filter_menu.pack(side="right", padx=2, pady=10)

        self._comp_filter_menu = ctk.CTkOptionMenu(
            flt_bar,
            variable=self._comp_filter_var,
            width=144,
            height=32,
            corner_radius=9,
            fg_color="#19172A",
            button_color="#23203A",
            button_hover_color=TOK_PRIMARY,
            dropdown_fg_color="#15132A",
            dropdown_hover_color=TOK_SURFACE_HOVER,
            text_color=TOK_TEXT_1,
            font=ctk.CTkFont(ff, 11),
            values=["Tutte le competizioni"],
            command=lambda v: self.search_var.set("" if v == "Tutte le competizioni" else v),
        )
        self._comp_filter_menu.pack(side="right", padx=2, pady=10)

        # Sottocategoria filtri Host (mostrata solo quando Host è attivo)
        self.host_subbar = ctk.CTkFrame(
            self.matches_panel, fg_color=TOK_SURFACE, height=40, corner_radius=10, border_width=1, border_color=TOK_STROKE
        )
        self.host_subbar_scroll = ctk.CTkScrollableFrame(self.host_subbar, orientation="horizontal", height=30, fg_color="transparent")
        self.host_subbar_scroll.pack(fill="both", expand=True, padx=6, pady=4)
        self.mp_sort_bar = ctk.CTkFrame(self.matches_panel, fg_color="transparent", height=1)
        self.legend_live_lbl = ctk.CTkLabel(self.mp_sort_bar, text="")
        self.legend_wait_lbl = ctk.CTkLabel(self.mp_sort_bar, text="")

        self.mp_list_wrap = ctk.CTkFrame(self.matches_panel, fg_color=C_BG_ROOT, corner_radius=0)
        self.mp_list_wrap.pack(fill="both", expand=True)

        self._scroll_buf_a = ctk.CTkScrollableFrame(self.mp_list_wrap, fg_color=C_BG_ROOT)
        self._scroll_buf_b = ctk.CTkScrollableFrame(self.mp_list_wrap, fg_color=C_BG_ROOT)
        self.matches_scroll = self._scroll_buf_a
        self.matches_scroll.pack(fill="both", expand=True, padx=0, pady=0)

        self.sidebar_lock_frame = ctk.CTkFrame(self.mp_list_wrap, fg_color=C_BG_ROOT, corner_radius=0)
        self.sidebar_lock_lbl = ctk.CTkLabel(
            self.sidebar_lock_frame, text="Preparazione lista eventi...",
            font=ctk.CTkFont(ff, 13, "bold"), text_color=C_ACCENT_LIGHT,
        )
        self.sidebar_lock_lbl.place(relx=0.5, rely=0.45, anchor="center")

        # --- 2B-2 & 2B-2b. CATEGORIE e STATISTICHE: creati lazy al primo accesso (zero ritardo all'avvio!) ---
        self.categories_hub = None
        self.team_hub_panel = None

        # --- 2B-3. STAGE PLAYER (full-width in inner_stack quando si apre una partita) ---
        self.player_stage = ctk.CTkFrame(self.inner_stack, fg_color=C_VIDEO_LETTERBOX, corner_radius=0)

        # Barra Scoreboard Partita Selezionata
        self.scoreboard_bar = ctk.CTkFrame(
            self.player_stage, fg_color=TOK_SURFACE, height=54, corner_radius=0, border_width=1, border_color=TOK_STROKE
        )
        self.scoreboard_bar.pack(side="top", fill="x")
        self.scoreboard_bar.pack_propagate(False)

        ctk.CTkButton(
            self.scoreboard_bar,
            text="Indietro",
            width=84,
            height=32,
            corner_radius=9,
            fg_color="#19172A",
            hover_color=TOK_PRIMARY,
            text_color=TOK_TEXT_0,
            border_width=1,
            border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 12, "bold"),
            command=lambda: self._navigate_route(self._last_browse_route or "home"),
        ).pack(side="left", padx=(14, 8), pady=11)

        self.sb_title_lbl = ctk.CTkLabel(
            self.scoreboard_bar,
            text="Seleziona una partita per avviare lo streaming HD",
            font=ctk.CTkFont(ff, 13, "bold"), text_color=C_TEXT_MAIN, anchor="w"
        )
        self.sb_title_lbl.pack(side="left", padx=8, fill="x", expand=True)

        self.close_match_btn = ctk.CTkButton(
            self.scoreboard_bar, text="Chiudi Partita", width=116, height=32, corner_radius=9,
            fg_color="#19172A", hover_color=TOK_LIVE, text_color=C_TEXT_MAIN,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 11, "bold"),
            state="disabled", command=self.close_current_match
        )
        self.close_match_btn.pack(side="right", padx=(4, 14))

        self.sb_badge_lbl = ctk.CTkLabel(
            self.scoreboard_bar, text=" STANDBY ", fg_color="#19172A", text_color=C_TEXT_SUB,
            corner_radius=10, font=ctk.CTkFont(ff, 10, "bold"), padx=10, pady=3
        )
        self.sb_badge_lbl.pack(side="right", padx=(8, 6))

        self.cast_btn = ctk.CTkButton(
            self.scoreboard_bar, text="Trasmetti", width=106, height=32, corner_radius=9,
            fg_color="#19172A", hover_color=TOK_SURFACE_HOVER, text_color=C_TEXT_MAIN,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 11, "bold"), command=self.open_cast_picker
        )

        # Barra Selezione Host / Server / Regioni
        self.host_bar = ctk.CTkFrame(
            self.player_stage, fg_color=TOK_BG_APP, height=46, corner_radius=0, border_width=1, border_color=TOK_STROKE
        )
        self.host_bar.pack(side="top", fill="x")
        self.host_bar.pack_propagate(False)

        ctk.CTkLabel(
            self.host_bar, text="Host / Linea:", font=ctk.CTkFont(ff, 11, "bold"), text_color=C_TEXT_SUB
        ).pack(side="left", padx=(14, 6))

        self.host_var = tk.StringVar(value="Nessun host")
        self.host_menu = ctk.CTkOptionMenu(
            self.host_bar, variable=self.host_var, width=220, height=30, corner_radius=9,
            fg_color="#15132A", button_color="#23203A", button_hover_color=TOK_PRIMARY,
            dropdown_fg_color="#15132A", dropdown_hover_color=TOK_SURFACE_HOVER,
            dropdown_text_color=C_TEXT_MAIN, text_color=C_TEXT_MAIN,
            font=ctk.CTkFont(ff, 11, "bold"),
            values=["Nessun host"], command=self.on_host_selected
        )
        self.host_menu.pack(side="left", padx=4)

        ctk.CTkButton(
            self.host_bar, text="Host Succ.", width=96, height=28, corner_radius=8,
            fg_color=TOK_SURFACE, hover_color=TOK_SURFACE_HOVER, text_color=C_TEXT_MAIN,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 11, "bold"),
            command=self.switch_next_host
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            self.host_bar, text="Ricarica", width=86, height=28, corner_radius=8,
            fg_color=TOK_SURFACE, hover_color=TOK_SURFACE_HOVER, text_color=C_TEXT_MAIN,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 11, "bold"),
            command=self.reload_current_stream
        ).pack(side="left", padx=4)

        self.open_page_btn = ctk.CTkButton(
            self.host_bar, text="Apri Web", width=86, height=28, corner_radius=8,
            fg_color=TOK_SURFACE, hover_color=TOK_SURFACE_HOVER, text_color=C_TEXT_MAIN,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 11, "bold"),
            state="disabled", command=self.open_current_host_in_browser
        )
        self.open_page_btn.pack(side="left", padx=4)

        self.proxy_mode_var = ctk.BooleanVar(value=bool(self.config_data.get("proxy_enabled", True)))
        ctk.CTkCheckBox(
            self.host_bar, text="Proxy Anti-Blocco", variable=self.proxy_mode_var,
            checkbox_width=18, checkbox_height=18, fg_color=TOK_PRIMARY, text_color=C_TEXT_MAIN,
            font=ctk.CTkFont(ff, 11, "bold"),
            command=lambda: (self.config_data.__setitem__("proxy_enabled", bool(self.proxy_mode_var.get())), self.save_config())
        ).pack(side="right", padx=14)

        # Area Video + Countdown + Live Stats Overlay
        self.video_container = ctk.CTkFrame(self.player_stage, fg_color="#000000", corner_radius=0)
        self.video_container.pack(side="top", fill="both", expand=True)

        # video_canvas e' figlio di main_area cosi' place(in_=...) puo' spostare lo STESSO HWND
        # senza interruzione fra player_stage (video_container) e Home Hero PiP (hero_pip_video_slot)!
        self.video_canvas = tk.Frame(self.main_area, bg="#000000", highlightthickness=0, bd=0)
        self.video_canvas.bind("<Double-Button-1>", self._on_video_canvas_double_click)
        self.video_canvas.bind("<Button-1>", self._on_video_canvas_click)
        self.video_canvas.bind("<Configure>", self._on_video_canvas_configure)

        self.countdown_overlay = tk.Frame(self.video_container, bg=TOK_BG_APP, highlightthickness=0, bd=0)
        self._cd_card = ctk.CTkFrame(
            self.countdown_overlay, fg_color=TOK_SURFACE, corner_radius=16,
            border_width=1, border_color=TOK_STROKE_ACCENT
        )
        self._cd_card.place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(
            self._cd_card, text="LA PARTITA STA PER INIZIARE",
            font=ctk.CTkFont(ff, 11, "bold"), text_color=TOK_ACCENT_SOFT
        ).pack(padx=34, pady=(20, 4))

        self.cd_match_lbl = ctk.CTkLabel(
            self._cd_card, text="", font=ctk.CTkFont(ff, 16, "bold"),
            text_color=TOK_TEXT_0, wraplength=440
        )
        self.cd_match_lbl.pack(padx=34, pady=(0, 2))

        self.cd_kickoff_lbl = ctk.CTkLabel(
            self._cd_card, text="", font=ctk.CTkFont(ff, 12), text_color=TOK_TEXT_2
        )
        self.cd_kickoff_lbl.pack(padx=34, pady=(0, 10))

        self.cd_timer_lbl = ctk.CTkLabel(
            self._cd_card, text="00:00:00",
            font=ctk.CTkFont("Consolas", 42, "bold"), text_color=TOK_ACCENT
        )
        self.cd_timer_lbl.pack(padx=34, pady=(2, 8))

        self.cd_info_lbl = ctk.CTkLabel(
            self._cd_card,
            text="Lo streaming partirà automaticamente allo scadere del timer.",
            font=ctk.CTkFont(ff, 11), text_color=TOK_TEXT_4, wraplength=420
        )
        self.cd_info_lbl.pack(padx=34, pady=(0, 14))

        cd_btns = ctk.CTkFrame(self._cd_card, fg_color="transparent")
        cd_btns.pack(pady=(0, 20))
        ctk.CTkButton(
            cd_btns, text="Controlla Ora", width=130, height=34, corner_radius=10,
            fg_color=TOK_PRIMARY, hover_color="#7B4FF8", text_color="#FFFFFF",
            font=ctk.CTkFont(ff, 12, "bold"),
            command=self._retry_countdown_match_now
        ).pack(side="left", padx=6)
        ctk.CTkButton(
            cd_btns, text="Chiudi Partita", width=124, height=34, corner_radius=10,
            fg_color=TOK_SURFACE_HOVER, hover_color=TOK_LIVE, text_color=TOK_TEXT_0,
            font=ctk.CTkFont(ff, 12, "bold"),
            command=self.close_current_match
        ).pack(side="left", padx=6)

        # Live Stats Overlay HUD sopra video HWND
        ov_cfg = self.config_data.get("overlay") or {}
        self.live_overlay = LiveStatsOverlay(self, self.video_canvas)
        self.live_overlay.set_corner(str(ov_cfg.get("corner", "top-right")))
        self.live_overlay.set_auto_hide_seconds(float(ov_cfg.get("auto_hide_sec", 0)))
        if ov_cfg.get("enabled"):
            self.after(300, lambda: self.live_overlay.set_enabled(True))

        # Barra Player Inferiore: compare SOLO durante la riproduzione (NOT packed at startup!)
        self._deck_sep = ctk.CTkFrame(self.right_shell, fg_color=TOK_STROKE, height=1, corner_radius=0)
        self.deck = ctk.CTkFrame(self.right_shell, fg_color=TOK_SURFACE, height=68, corner_radius=0, border_width=0)
        self.deck.pack_propagate(False)

        self.play_btn = ctk.CTkButton(
            self.deck, text="  Pausa", image=self._icon_pause, compound="left",
            width=116, height=40, corner_radius=12,
            fg_color="#19172A", hover_color=TOK_SURFACE_HOVER, text_color=TOK_TEXT_0,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 13, "bold"),
            command=self.toggle_pause
        )
        self.play_btn.pack(side="left", padx=(24, 14), pady=14)

        self.stream_status_lbl = ctk.CTkLabel(
            self.deck, text="Pronto",
            font=ctk.CTkFont(ff, 13), text_color=TOK_TEXT_2, anchor="w"
        )
        self.stream_status_lbl.pack(side="left", fill="x", expand=True, padx=8)

        self.deck_close_btn = ctk.CTkButton(
            self.deck, text="Chiudi",
            width=84, height=40, corner_radius=12,
            fg_color="#19172A", hover_color=TOK_LIVE, text_color=TOK_TEXT_0,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 12, "bold"), command=self.close_current_match
        )
        self.deck_close_btn.pack(side="right", padx=(6, 20), pady=14)

        ctk.CTkButton(
            self.deck, text="  Schermo Intero (F11)", image=self._icon_fullscreen, compound="left",
            width=184, height=40, corner_radius=12,
            fg_color=TOK_PRIMARY, hover_color="#7B4FF8", text_color="#FFFFFF",
            border_width=0,
            font=ctk.CTkFont(ff, 12, "bold"), command=self.toggle_fullscreen
        ).pack(side="right", padx=5, pady=14)

        ctk.CTkButton(
            self.deck, text="  PIP", image=self._icon_pip, compound="left",
            width=82, height=40, corner_radius=12,
            fg_color="#19172A", hover_color=TOK_SURFACE_HOVER, text_color=TOK_TEXT_0,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 12, "bold"),
            command=self.toggle_pip_mode
        ).pack(side="right", padx=5, pady=14)

        ctk.CTkButton(
            self.deck, text="  Teatro", image=self._icon_theater, compound="left",
            width=96, height=40, corner_radius=12,
            fg_color="#19172A", hover_color=TOK_SURFACE_HOVER, text_color=TOK_TEXT_0,
            border_width=1, border_color=TOK_STROKE,
            font=ctk.CTkFont(ff, 12, "bold"),
            command=self.toggle_theater_mode
        ).pack(side="right", padx=5, pady=14)

        self.vol_pct_lbl = ctk.CTkLabel(
            self.deck, text=f"{self.config_data.get('volume', 85)}%",
            font=ctk.CTkFont(ff, 12), text_color=TOK_TEXT_2, width=40
        )
        self.vol_pct_lbl.pack(side="right", padx=(4, 10))
        self.vol_slider = ctk.CTkSlider(
            self.deck, from_=0, to=100, width=116, height=14,
            fg_color=TOK_STROKE, progress_color=TOK_PRIMARY, button_color=TOK_TEXT_0,
            button_hover_color=TOK_ACCENT_SOFT,
            command=self.on_volume_change
        )
        self.vol_slider.set(self.config_data.get("volume", 85))
        self.vol_slider.pack(side="right", padx=4)
        ctk.CTkLabel(self.deck, text="", image=self._icon_volume, width=20).pack(side="right", padx=(6, 2))

        # Barra Tab Match Center sotto il player
        self.match_center = ctk.CTkFrame(
            self.player_stage, fg_color=TOK_BG_APP, height=44, corner_radius=0, border_width=1, border_color=TOK_STROKE
        )
        self.match_center.pack(side="bottom", fill="x")
        self.match_center.pack_propagate(False)

        self.mc_tab_var = ctk.StringVar(value="📋 Eventi")
        self.mc_tab_btns = {}
        self._mc_overlay_open = False
        mc_tabs_wrap = ctk.CTkFrame(self.match_center, fg_color="transparent")
        mc_tabs_wrap.pack(side="left", padx=12, pady=6)
        for tab_key, tab_lbl in (
            ("📋 Eventi", "Eventi"),
            ("📊 Statistiche", "Statistiche"),
            ("👕 Formazioni", "Formazioni"),
            ("🔁 H2H & Forma", "H2H & Forma"),
            ("🎲 Quote 1X2", "Quote 1X2"),
        ):
            tbtn = ctk.CTkButton(
                mc_tabs_wrap,
                text=tab_lbl,
                height=30,
                width=0,
                corner_radius=9,
                fg_color=TOK_SURFACE,
                hover_color=TOK_SURFACE_HOVER,
                text_color=TOK_TEXT_1,
                border_width=1,
                border_color=TOK_STROKE,
                font=ctk.CTkFont(ff, 11, "bold"),
                command=lambda tn=tab_key: self._open_match_center_tab(tn),
            )
            tbtn.pack(side="left", padx=(0, 6))
            self.mc_tab_btns[tab_key] = tbtn

        # Overlay Match Center
        self.mc_overlay = ctk.CTkFrame(
            self.main_area,
            fg_color=TOK_SURFACE,
            corner_radius=14,
            border_width=1,
            border_color=TOK_STROKE_ACCENT,
        )
        mc_ov_hdr = ctk.CTkFrame(self.mc_overlay, fg_color=TOK_BG_SIDEBAR, height=46, corner_radius=12)
        mc_ov_hdr.pack(fill="x", padx=2, pady=(2, 0))
        mc_ov_hdr.pack_propagate(False)

        self.mc_overlay_title = ctk.CTkLabel(
            mc_ov_hdr, text="Eventi", font=ctk.CTkFont(ff, 13, "bold"), text_color=TOK_ACCENT_SOFT, anchor="w"
        )
        self.mc_overlay_title.pack(side="left", padx=14)

        self.mc_close_btn = ctk.CTkButton(
            mc_ov_hdr,
            text="Chiudi",
            width=76,
            height=28,
            corner_radius=8,
            fg_color=TOK_LIVE,
            hover_color="#B91C1C",
            text_color="#FFFFFF",
            font=ctk.CTkFont(ff, 11, "bold"),
            command=self.close_match_center_overlay,
        )
        self.mc_close_btn.pack(side="right", padx=10, pady=9)

        self.mc_scroll = ctk.CTkScrollableFrame(self.mc_overlay, fg_color=TOK_SURFACE)
        self.mc_scroll.pack(fill="both", expand=True, padx=4, pady=4)
        ctk.CTkLabel(
            self.mc_scroll,
            text="I dettagli live della partita (Eventi, Statistiche, Formazioni, H2H e Quote) appariranno qui.",
            font=ctk.CTkFont(ff, 11), text_color=TOK_TEXT_4, wraplength=380
        ).pack(pady=40)

        # Avvio sulla schermata HOME pixel-fedele
        self.home_container.pack(fill="both", expand=True)

    def _start_parallel_startup_prefetch(self, lang_id: int):
        """Avvio in 2 fasi (zero attese lunghe sullo splash):
        Fase 1 (~1.5s): counts + live(0) + schedule(0,1) -> mostra subito la Home completa!
        Fase 2 (silenziosa in background): completa il catalogo di tutti gli sport secondari."""
        def _worker():
            phase1_ok = False
            try:
                self.engine.ensure_params_and_bs(0)
                counts = self.engine.get_sport_counts()
                by_id = {}
                for fn, sid in (
                    (self.engine.fetch_live_matches, 0),
                    (self.engine.fetch_schedule_matches, 0),
                    (self.engine.fetch_schedule_matches, 1),
                ):
                    try:
                        for m in (fn(sid, lang_id) or []):
                            mid = m["match_id"]
                            prev = by_id.get(mid)
                            if not prev or (m["is_live"] and not prev["is_live"]):
                                by_id[mid] = m
                    except Exception:
                        pass
                fast_catalog = list(by_id.values())
                fast_catalog.sort(key=lambda m: (not m["is_live"], m["is_finished"], m["match_date_ms"], m["match_id"]))
                if fast_catalog or counts:
                    phase1_ok = True
                    self._startup_prefetch_result = ("ok", counts, fast_catalog)
                    if getattr(self, "_ui_ready", False) and getattr(self, "app_running", True):
                        self.after(0, self._consume_startup_prefetch)
            except Exception:
                pass

            # Fase 2: arricchisci silenziosamente con il catalogo completo di tutti gli sport
            if not getattr(self, "app_running", True):
                return
            try:
                counts_full, catalog_full = self.engine.fetch_all_catalog_matches(
                    lang_id=lang_id, include_schedule=True, force=True
                )
                catalog_full.sort(key=lambda m: (not m["is_live"], m["is_finished"], m["match_date_ms"], m["match_id"]))
                self._startup_prefetch_result = ("ok", counts_full, catalog_full)
            except Exception as exc:
                if not phase1_ok:
                    self._startup_prefetch_result = ("err", str(exc), None)
                else:
                    return
            if getattr(self, "_ui_ready", False) and getattr(self, "app_running", True):
                self.after(0, self._consume_startup_prefetch)

        threading.Thread(target=_worker, daemon=True).start()

    def _consume_startup_prefetch(self):
        res = self._startup_prefetch_result
        if res is None or not getattr(self, "app_running", True):
            return
        self._startup_prefetch_result = None
        kind, p1, p2 = res
        if kind == "ok":
            self.last_fetch_error = ""
            self.sport_counts = p1 or {}
            self.catalog_matches = list(p2 or [])
            self._catalog_synced_ts = time.time()
            self.all_matches = list(self.catalog_matches)
            self._update_sport_rail_counts()
            self._sync_home_and_categories()
            self._last_match_render_sig = None
            if self._active_route in ("live", "events", "favorites"):
                self._render_match_list(reset_scroll=True)
            if not getattr(self, "_startup_splash_done", True):
                sp = getattr(self, "startup_splash", None)
                if sp is not None:
                    sp.set_status("Preparazione Home...")
                self.after(80, self._finish_startup_splash)
        else:
            self._on_fetch_error(p1, silent=False)

    def _finish_startup_splash(self):
        if getattr(self, "_startup_splash_done", False):
            return
        self._startup_splash_done = True
        sp = getattr(self, "startup_splash", None)
        if sp is not None:
            try:
                sp.dismiss()
            except Exception:
                pass
            self.startup_splash = None

    # -----------------------------------------------------------------
    # SHELL NAVIGATION, PLAYER BAR, REMINDERS & SINGLE-SCREEN RESPONSIVE
    # -----------------------------------------------------------------
    def _on_root_configure(self, event=None):
        if event is not None and event.widget is not self:
            return
        self._sync_responsive_layout()

    def _sync_responsive_layout(self):
        try:
            w = int(self.winfo_width() or 0)
            h = int(self.winfo_height() or 0)
            if w < 200 or h < 200 or (w, h) == getattr(self, "_last_resp_size", (0, 0)):
                return
            self._last_resp_size = (w, h)
            if hasattr(self, "home_view"):
                self.home_view.update_responsive(w, h)
            if hasattr(self, "nav_sidebar"):
                self.nav_sidebar.set_compact_mode(w < 1100)
        except Exception:
            pass

    def _on_video_canvas_click(self, _event=None):
        """Se il video e' nel PiP della Home, un click riporta subito alla partita a schermo pieno."""
        if self.current_match is not None and self._active_route == "home" and not self.is_pip and not self.is_fullscreen:
            self._show_player_view()

    def _on_video_canvas_double_click(self, _event=None):
        if self.current_match is not None and self._active_route == "home" and not self.is_pip and not self.is_fullscreen:
            self._show_player_view()
        else:
            self.toggle_fullscreen()

    def _sync_video_canvas_host(self):
        """Posiziona lo STESSO HWND video_canvas dentro video_container (Player/PIP/Fullscreen)
        oppure nel box PiP a destra del banner Hero in Home, senza mai interrompere lo streaming."""
        if not hasattr(self, "video_canvas"):
            return
        try:
            has_match = self.current_match is not None
            cd_visible = bool(hasattr(self, "countdown_overlay") and self.countdown_overlay.winfo_manager())

            # Aggiorna il box PiP nel banner Hero della Home
            if hasattr(self, "home_view"):
                if has_match and self._active_route == "home" and not self.is_pip and not self.is_fullscreen:
                    self.home_view.set_active_match_pip(self.current_match)
                else:
                    self.home_view.set_active_match_pip(None)

            # Decide dove collocare fisicamente il video_canvas (Win32 HWND live)
            if self.is_pip or self.is_fullscreen or (self._active_route == "player" and not cd_visible):
                self.video_canvas.place(in_=self.video_container, relx=0, rely=0, relwidth=1, relheight=1)
                tk.Misc.lift(self.video_canvas)
                if getattr(self, "_hud_paused_for_home_pip", False):
                    self._hud_paused_for_home_pip = False
                    if self.config_data.get("overlay", {}).get("enabled"):
                        try:
                            self.live_overlay.set_enabled(True)
                        except Exception:
                            pass
            elif (
                has_match
                and self._active_route == "home"
                and not cd_visible
                and hasattr(self, "home_view")
                and hasattr(self.home_view, "hero_pip_video_slot")
                and self.home_view.hero_pip_video_slot.winfo_exists()
            ):
                # Nasconde temporaneamente l'HUD stats full-size mentre il video e' nel piccolo PiP Hero
                if getattr(self, "live_overlay", None) is not None and getattr(self.live_overlay, "enabled", False):
                    self._hud_paused_for_home_pip = True
                    try:
                        self.live_overlay.set_enabled(False)
                    except Exception:
                        pass
                slot = self.home_view.hero_pip_video_slot
                self.video_canvas.place(in_=slot, relx=0, rely=0, relwidth=1, relheight=1)
                tk.Misc.lift(self.video_canvas)
            else:
                self.video_canvas.place_forget()
        except Exception:
            pass

    def _sync_player_bar_visibility(self):
        """La barra player compare SOLO durante la riproduzione attiva (mai a riposo)."""
        show = (self.current_match is not None) and (not self.is_fullscreen) and (not self.is_pip)
        try:
            if show:
                if not self.deck.winfo_manager():
                    self.deck.pack(side="bottom", fill="x")
                if not self._deck_sep.winfo_manager():
                    self._deck_sep.pack(side="bottom", fill="x", before=self.deck)
            else:
                if self._deck_sep.winfo_manager():
                    self._deck_sep.pack_forget()
                if self.deck.winfo_manager():
                    self.deck.pack_forget()
        except Exception:
            pass

        try:
            show_ret = (self.current_match is not None) and (self._active_route != "player") and (self._active_route != "home")
            if show_ret:
                cm = self.current_match
                h = (cm.get("home") or {}).get("name") or cm.get("event_title") or ""
                a = (cm.get("away") or {}).get("name") or ""
                lbl = f"In riproduzione: {h} vs {a}" if a else f"In riproduzione: {h}"
                self._return_player_lbl.configure(text=lbl)
                if not self.return_player_bar.winfo_manager():
                    self.return_player_bar.pack(side="top", fill="x", padx=36, pady=(10, 0), before=self.inner_stack)
            else:
                if self.return_player_bar.winfo_manager():
                    self.return_player_bar.pack_forget()
        except Exception:
            pass

        self._sync_video_canvas_host()

    def _filter_all_matches_for_sport(self, sport_id: int) -> None:
        """Popola subito self.all_matches filtrando self.catalog_matches per lo sport scelto (zero ritardi)."""
        if not self.catalog_matches:
            return
        if sport_id == 0:
            self.all_matches = list(self.catalog_matches)
        elif sport_id == 90:
            self.all_matches = [m for m in self.catalog_matches if int(m.get("sport_type") or 0) not in (1, 2, 3)]
        else:
            self.all_matches = [m for m in self.catalog_matches if int(m.get("sport_type") or 0) == sport_id]

    def _sync_sport_buttons_visual(self, sport_id: int) -> None:
        for sid, btn in self.sport_btns.items():
            active = (sid == sport_id)
            try:
                btn.configure(
                    fg_color=C_ACCENT if active else "transparent",
                    hover_color=C_ACCENT_HOVER if active else C_BG_SEC,
                    text_color=C_ON_ACCENT if active else C_TEXT_MAIN,
                )
            except Exception:
                pass
        more_active = sport_id not in self.sport_btns
        if hasattr(self, "more_sports_btn"):
            try:
                self.more_sports_btn.configure(
                    fg_color=C_ACCENT if more_active else "transparent",
                    hover_color=C_ACCENT_HOVER if more_active else C_BG_SEC,
                    text_color=C_ON_ACCENT if more_active else C_TEXT_MAIN,
                )
            except Exception:
                pass

    def _format_list_section_title(self, route: str, sport_id: int) -> str:
        sname_map = {sid: nm for sid, nm, _ in SPORTS_PRIMARY}
        sname_map.update({sid: ("Altri Sport" if sid == 90 else nm) for sid, nm, _ in SPORTS_MORE})
        sname = sname_map.get(sport_id, "")
        if route == "live":
            return "In Live Ora" if sport_id == 0 else f"In Live Ora — {sname}"
        if route == "favorites":
            return "Preferiti"
        return "Top Matches" if sport_id == 0 else f"Top Matches — {sname}"

    def _open_sport_from_home(self, sport_id):
        self._navigate_route("events", preset_sport=int(sport_id))

    def _navigate_route(self, route: str, preset_sport: int = None):
        route = str(route or "home")
        if route == "team_hub":
            route = "stats"
        self._active_route = route
        if route in ("home", "live", "categories", "events", "favorites", "stats"):
            self._last_browse_route = route

        sb_route = route if route != "player" else self._last_browse_route
        if hasattr(self, "nav_sidebar"):
            self.nav_sidebar.set_active_route(sb_route)

        if route == "home":
            self.inner_container.pack_forget()
            if not self.home_container.winfo_manager():
                self.home_container.pack(fill="both", expand=True)
            self._sync_home_and_categories()
            self._sync_player_bar_visibility()
            return

        self.home_container.pack_forget()
        if not self.inner_container.winfo_manager():
            self.inner_container.pack(fill="both", expand=True)

        self.matches_panel.pack_forget()
        if getattr(self, "categories_hub", None) is not None:
            self.categories_hub.pack_forget()
        if getattr(self, "team_hub_panel", None) is not None:
            self.team_hub_panel.pack_forget()
        self.player_stage.pack_forget()

        if route == "player":
            self.player_stage.pack(fill="both", expand=True)
        elif route == "categories":
            hub = self._ensure_categories_hub()
            hub.pack(fill="both", expand=True)
            hub.update_counts(self.catalog_matches or self.all_matches)
        elif route == "stats":
            th = self._ensure_team_hub()
            th.pack(fill="both", expand=True)
            self.after(40, th.focus_search)
        elif route == "live":
            self.panel_mode_var.set("📺 Tutte le Partite")
            self.current_sport_type = 0 if preset_sport is None else int(preset_sport)
            self._sync_sport_buttons_visual(self.current_sport_type)
            self._filter_all_matches_for_sport(self.current_sport_type)
            self.current_status_filter = "Live"
            self.status_var.set("Live")
            self._sync_tipo_pills("Live")
            self._list_title_lbl.configure(text=self._format_list_section_title("live", self.current_sport_type))
            self.matches_panel.pack(fill="both", expand=True)
            self._on_status_filter_changed("Live")
        elif route == "favorites":
            self.panel_mode_var.set("⭐ Squadre & Nazioni")
            self.current_status_filter = "⭐ Preferiti"
            self.status_var.set("⭐ Preferiti")
            self._list_title_lbl.configure(text="Preferiti")
            self.matches_panel.pack(fill="both", expand=True)
            self._on_status_filter_changed("⭐ Preferiti")
        else:  # "events" -> Top Matches (preimpostato Calcio + ordine di Importanza)
            self.panel_mode_var.set("📺 Tutte le Partite")
            self.current_status_filter = "Tutte"
            self.status_var.set("Tutte")
            self._sync_tipo_pills("Tutte")
            target_sport = 1 if preset_sport is None else int(preset_sport)
            self.current_sport_type = target_sport
            self._sync_sport_buttons_visual(target_sport)
            self.sort_var.set("Importanza")
            self.config_data["sort_mode"] = "Importanza"
            self._filter_all_matches_for_sport(target_sport)
            self._list_title_lbl.configure(text=self._format_list_section_title("events", target_sport))
            self.matches_panel.pack(fill="both", expand=True)
            self._last_match_render_sig = None
            self._sync_host_subbar_visibility()
            self._render_match_list(reset_scroll=True)
            if not self.catalog_matches:
                self.refresh_matches(silent=False)

        self._sync_player_bar_visibility()

    def _on_home_upcoming_filter_changed(self, mode: str):
        val = "italy" if str(mode).lower() == "italy" else "all"
        self.config_data["home_upcoming_filter"] = val
        self.save_config()

    def _ensure_categories_hub(self):
        if getattr(self, "categories_hub", None) is None:
            self.categories_hub = VaznCategoriesHub(
                self.inner_stack,
                sports_list=SPORTS_PRIMARY[1:] + SPORTS_MORE,
                on_select_sport=self._open_sport_from_home,
            )
        return self.categories_hub

    def _ensure_team_hub(self):
        if getattr(self, "team_hub_panel", None) is None:
            self.team_hub_panel = TeamHubPanel(
                self.inner_stack,
                local_logo_resolver=_local_pack_lookup,
                on_back_to_matches=None,
            )
        return self.team_hub_panel

    def _sync_home_and_categories(self):
        pool = self.catalog_matches or self.all_matches or []
        try:
            if hasattr(self, "home_view"):
                self.home_view.update_data(pool, self.sport_counts)
            if getattr(self, "categories_hub", None) is not None:
                self.categories_hub.update_counts(pool)
        except Exception:
            pass

    def _toggle_match_reminder(self, m) -> bool:
        mid = m["match_id"]
        h = (m.get("home") or {}).get("name") or m.get("event_title") or ""
        a = (m.get("away") or {}).get("name") or ""
        title = f"{h} vs {a}" if a else h
        tstr = str(m.get("time_str") or "")
        if mid in self._reminded_match_ids:
            self._reminded_match_ids.discard(mid)
            self._reminded_match_meta.pop(mid, None)
            self._notified_match_ids.discard(mid)
            active = False
            self._show_toast("Avviso rimosso", f"{title}")
        else:
            self._reminded_match_ids.add(mid)
            self._reminded_match_meta[mid] = m
            active = True
            self._show_toast("Avviso programmato", f"{title} ({tstr})" if tstr else title)
        self.config_data["reminded_match_ids"] = sorted(self._reminded_match_ids)
        self.save_config()
        self._sync_home_and_categories()
        return active

    def _dismiss_toast(self):
        if self._toast_after_id is not None:
            try:
                self.after_cancel(self._toast_after_id)
            except Exception:
                pass
            self._toast_after_id = None
        if self._toast_frame is not None:
            try:
                self._toast_frame.destroy()
            except Exception:
                pass
            self._toast_frame = None

    def _show_toast(self, title: str, subtitle: str = "", action_text: str = "", action_cmd=None, duration_ms: int = 4200):
        self._dismiss_toast()
        ff = get_font_family()
        try:
            tf = ctk.CTkFrame(
                self.right_shell,
                fg_color="#16132E",
                border_width=1,
                border_color=TOK_ACCENT_SOFT,
                corner_radius=14,
            )
            self._toast_frame = tf
            body = ctk.CTkFrame(tf, fg_color="transparent")
            body.pack(side="left", padx=(16, 12), pady=12)
            ctk.CTkLabel(body, text=title, font=ctk.CTkFont(ff, 13, "bold"), text_color=TOK_TEXT_0, anchor="w").pack(fill="x")
            if subtitle:
                ctk.CTkLabel(body, text=subtitle, font=ctk.CTkFont(ff, 11), text_color=TOK_TEXT_2, anchor="w").pack(fill="x", pady=(2, 0))
            if action_text and callable(action_cmd):
                ctk.CTkButton(
                    tf, text=action_text, width=96, height=32, corner_radius=9,
                    fg_color=TOK_PRIMARY, hover_color="#7B4FF8", text_color="#FFFFFF",
                    font=ctk.CTkFont(ff, 11, "bold"),
                    command=lambda: (self._dismiss_toast(), action_cmd()),
                ).pack(side="left", padx=(0, 8), pady=12)
            ctk.CTkButton(
                tf, text="", image=get_ui_icon_ctk("x-close", "#CFCBEA", 12), width=26, height=26, corner_radius=8,
                fg_color="transparent", hover_color=TOK_SURFACE_HOVER, command=self._dismiss_toast,
            ).pack(side="right", padx=(0, 10), pady=10)
            tf.place(relx=1.0, rely=1.0, x=-24, y=-24, anchor="se")
            tf.lift()
            self._toast_after_id = self.after(duration_ms, self._dismiss_toast)
        except Exception:
            pass

    def _build_fullscreen_hud(self):
        self.fs_hud = tk.Toplevel()
        self.fs_hud.withdraw()
        self.fs_hud.overrideredirect(True)
        self.fs_hud.configure(bg=_tk_color(C_BG_HEADER))

        inner = ctk.CTkFrame(self.fs_hud, fg_color=C_BG_HEADER, corner_radius=12, border_width=1, border_color=C_BORDER)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        self.fs_play_btn = ctk.CTkButton(
            inner, text=" Pausa", image=self._icon_pause, compound="left",
            width=86, height=32, corner_radius=8,
            fg_color=C_BG_CARD, hover_color=C_ACCENT, text_color=C_TEXT_MAIN,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self.toggle_pause
        )
        self.fs_play_btn.pack(side="left", padx=(12, 6), pady=8)

        self.fs_vol_slider = ctk.CTkSlider(
            inner, from_=0, to=100, width=110, height=14,
            fg_color=C_BG_INPUT, progress_color=C_LIVE, button_color=("#0f172a", "#ffffff"),
            command=self.on_volume_change
        )
        self.fs_vol_slider.set(self.config_data.get("volume", 85))
        self.fs_vol_slider.pack(side="left", padx=8)

        ctk.CTkButton(
            inner, text="⏭ Host Successivo", width=130, height=32, corner_radius=8,
            fg_color=C_BG_CARD, hover_color=C_ACCENT, text_color=C_TEXT_MAIN,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self.switch_next_host
        ).pack(side="left", padx=6)

        ctk.CTkButton(
            inner, text=" Esci (ESC)", image=self._icon_fullscreen_white, compound="left",
            width=110, height=32, corner_radius=8,
            fg_color=C_RED, hover_color="#c0392b", text_color="#ffffff",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self.exit_fullscreen
        ).pack(side="right", padx=(6, 12), pady=8)

    def _build_pip_hud(self):
        self.pip_hud = tk.Toplevel()
        self.pip_hud.withdraw()
        self.pip_hud.overrideredirect(True)
        self.pip_hud.configure(bg=_tk_color(C_BG_HEADER))

        p_inner = ctk.CTkFrame(self.pip_hud, fg_color=C_BG_HEADER, corner_radius=8, border_width=1, border_color=C_ACCENT)
        p_inner.pack(fill="both", expand=True, padx=1, pady=1)

        ctk.CTkButton(
            p_inner, text=" Espandi", image=self._icon_expand, compound="left",
            width=84, height=24, corner_radius=6,
            fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER, text_color=C_ON_ACCENT,
            font=ctk.CTkFont("Segoe UI", 10, "bold"), command=self.toggle_pip_mode
        ).pack(side="left", padx=6, pady=4)

        self.pip_play_btn = ctk.CTkButton(
            p_inner, text="", image=self._icon_pause, width=30, height=24, corner_radius=6,
            fg_color=C_BG_CARD, hover_color=C_BG_CARD_HOVER, text_color=C_TEXT_MAIN,
            command=self.toggle_pause
        )
        self.pip_play_btn.pack(side="left", padx=2)

        self.pip_vol_slider = ctk.CTkSlider(
            p_inner, from_=0, to=100, width=85, height=12,
            fg_color=C_BG_INPUT, progress_color=C_LIVE, button_color=("#0f172a", "#ffffff"),
            command=self.on_volume_change
        )
        self.pip_vol_slider.set(self.config_data.get("volume", 85))
        self.pip_vol_slider.pack(side="right", padx=6)

    def _bind_shortcuts(self):
        self.bind("<F11>", lambda e: self.toggle_fullscreen())
        self.bind("<Escape>", lambda e: self.exit_fullscreen())
        self.bind_all("<MouseWheel>", self._on_pip_tk_mouse_wheel, add="+")
        self.bind_all("<Button-4>", self._on_pip_tk_mouse_wheel, add="+")
        self.bind_all("<Button-5>", self._on_pip_tk_mouse_wheel, add="+")

    # =================================================================
    # PIP FRAMELESS IDENTICA A TWIXY (ZERO BARRA WINDOWS + ROTELLA MOUSE)
    # =================================================================
    def _get_video_aspect_ratio(self):
        if self.vlc_player:
            try:
                vw, vh = self.vlc_player.video_get_size(0)
                if vw > 0 and vh > 0:
                    self.video_aspect_ratio = float(vw) / float(vh)
            except Exception:
                pass
        return self.video_aspect_ratio

    def _force_pip_zero_black_bars(self, width, height):
        if width <= 10 or height <= 10:
            return
        if self.vlc_player:
            try:
                g = math.gcd(int(width), int(height))
                rw = max(1, int(width) // g)
                rh = max(1, int(height) // g)
                self.vlc_player.video_set_scale(0)
                self.vlc_player.video_set_aspect_ratio(None)
                self.vlc_player.video_set_crop_geometry(f"{rw}:{rh}")
            except Exception:
                pass
        if self.mpv_proc:
            self._send_mpv_ipc(["set_property", "keepaspect", True])
            self._send_mpv_ipc(["set_property", "panscan", 1.0])

    def _on_video_canvas_configure(self, event):
        if self.is_pip and event.width > 10 and event.height > 10:
            self._force_pip_zero_black_bars(event.width, event.height)

    def _detect_pip_hit_zone(self, mx, my, wx, wy, ww, wh):
        margin = 12
        on_left = wx <= mx <= wx + margin
        on_right = wx + ww - margin <= mx <= wx + ww
        on_top = wy <= my <= wy + margin
        on_bottom = wy + wh - margin <= my <= wy + wh
        if on_top and on_left:
            return "nw", "size_nw_se"
        if on_bottom and on_right:
            return "se", "size_nw_se"
        if on_top and on_right:
            return "ne", "size_ne_sw"
        if on_bottom and on_left:
            return "sw", "size_ne_sw"
        if on_left:
            return "w", "size_we"
        if on_right:
            return "e", "size_we"
        if on_top:
            return "n", "size_ns"
        if on_bottom:
            return "s", "size_ns"
        return "move", "fleur"

    def _start_pip_wheel_hook(self):
        if not sys.platform.startswith("win") or self._pip_hook_active:
            return

        def _hook_thread():
            try:
                WH_MOUSE_LL = 14
                WM_MOUSEWHEEL = 0x020A
                LRESULT = ctypes.c_ssize_t

                class MSLLHOOKSTRUCT(ctypes.Structure):
                    _fields_ = [
                        ("pt", wintypes.POINT),
                        ("mouseData", wintypes.DWORD),
                        ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t),
                    ]

                HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
                user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
                user32.SetWindowsHookExW.restype = ctypes.c_void_p
                user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
                user32.CallNextHookEx.restype = LRESULT
                user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
                user32.UnhookWindowsHookEx.restype = wintypes.BOOL
                user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
                user32.GetMessageW.restype = wintypes.BOOL

                def _low_level_mouse_proc(nCode, wParam, lParam):
                    if nCode >= 0 and wParam == WM_MOUSEWHEEL and self._pip_wheel_capture_active:
                        try:
                            ms = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                            delta = ctypes.c_short((ms.mouseData >> 16) & 0xFFFF).value
                            if delta != 0:
                                with self._pip_wheel_lock:
                                    self._pip_wheel_delta += delta
                        except Exception:
                            pass
                    return user32.CallNextHookEx(None, nCode, wParam, lParam)

                proc = HOOKPROC(_low_level_mouse_proc)
                hhook = user32.SetWindowsHookExW(WH_MOUSE_LL, proc, None, 0)
                if not hhook:
                    return

                self._pip_hook_proc = proc
                self._pip_hook_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                self._pip_hook_active = True

                msg = wintypes.MSG()
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))

                user32.UnhookWindowsHookEx(hhook)
            except Exception:
                pass
            finally:
                self._pip_hook_active = False
                self._pip_hook_tid = None
                self._pip_hook_proc = None

        threading.Thread(target=_hook_thread, daemon=True).start()

    def _stop_pip_wheel_hook(self):
        self._pip_wheel_capture_active = False
        with self._pip_wheel_lock:
            self._pip_wheel_delta = 0
        if sys.platform.startswith("win") and self._pip_hook_tid:
            try:
                user32.PostThreadMessageW(self._pip_hook_tid, 0x0012, 0, 0)
            except Exception:
                pass

    def _on_pip_tk_mouse_wheel(self, event):
        if not self.is_pip or self._pip_hook_active:
            return
        delta = getattr(event, "delta", 0)
        if not delta:
            num = getattr(event, "num", 0)
            delta = 120 if num == 4 else (-120 if num == 5 else 0)
        if delta:
            with self._pip_wheel_lock:
                self._pip_wheel_delta += delta

    def _resize_pip_by_wheel(self, wheel_delta, mx, my, curr_x, curr_y, curr_w, curr_h):
        ar = self._get_video_aspect_ratio()
        steps = wheel_delta / 120.0
        min_w = 240
        max_w = max(480, int(self.winfo_screenwidth() * 0.85))
        new_w = int(round(curr_w * (1.08 ** steps)))
        if new_w == curr_w:
            new_w = curr_w + (16 if wheel_delta > 0 else -16)
        new_w = max(min_w, min(max_w, new_w))
        new_h = max(135, int(round(new_w / ar)))

        rel_x = min(1.0, max(0.0, (mx - curr_x) / max(1, curr_w)))
        rel_y = min(1.0, max(0.0, (my - curr_y) / max(1, curr_h)))
        new_x = int(round(mx - rel_x * new_w))
        new_y = int(round(my - rel_y * new_h))

        self.geometry(f"{new_w}x{new_h}+{new_x}+{new_y}")
        self._force_pip_zero_black_bars(new_w, new_h)

        if self._pip_drag_mode:
            self._pip_start_mouse = (mx, my)
            self._pip_start_rect = (new_x, new_y, new_w, new_h)

    def _poll_mouse_and_pip_interaction(self):
        if not self.app_running:
            return
        try:
            mx, my = self.winfo_pointerxy()
            now = time.time()

            if (mx, my) != self._last_mouse_pos:
                self._last_mouse_pos = (mx, my)
                self._last_mouse_move_ts = now
                if self.is_fullscreen:
                    self._show_fullscreen_hud()

            if self.is_fullscreen and self.fs_hud_visible:
                hx, hy = self.fs_hud.winfo_rootx(), self.fs_hud.winfo_rooty()
                hw, hh = self.fs_hud.winfo_width(), self.fs_hud.winfo_height()
                hovering = (hx <= mx <= hx + hw) and (hy <= my <= hy + hh)
                if not hovering and (now - self._last_mouse_move_ts > 2.4):
                    self._hide_fullscreen_hud()

            if self.is_pip:
                wx, wy = self.winfo_rootx(), self.winfo_rooty()
                ww, wh = self.winfo_width(), self.winfo_height()
                inside_pip = (wx <= mx <= wx + ww) and (wy <= my <= wy + wh)

                over_pip_hud = False
                if self.pip_hud_visible:
                    px, py = self.pip_hud.winfo_rootx(), self.pip_hud.winfo_rooty()
                    pw, ph = self.pip_hud.winfo_width(), self.pip_hud.winfo_height()
                    over_pip_hud = (px <= mx <= px + pw) and (py <= my <= py + ph)

                lbutton_down = bool(GetAsyncKeyState(VK_LBUTTON) & 0x8000) if sys.platform.startswith("win") else False
                curr_x, curr_y, curr_w, curr_h = wx, wy, ww, wh

                if lbutton_down:
                    if not self._was_lbutton_down:
                        if inside_pip and not over_pip_hud:
                            zone, _ = self._detect_pip_hit_zone(mx, my, wx, wy, ww, wh)
                            self._pip_drag_mode = zone
                            self._pip_start_mouse = (mx, my)
                            self._pip_start_rect = (wx, wy, ww, wh)
                            self._get_video_aspect_ratio()
                    elif self._pip_drag_mode:
                        dx = mx - self._pip_start_mouse[0]
                        dy = my - self._pip_start_mouse[1]
                        sx, sy, sw_orig, sh_orig = self._pip_start_rect
                        ar = self.video_aspect_ratio

                        if self._pip_drag_mode == "move":
                            curr_x, curr_y, curr_w, curr_h = sx + dx, sy + dy, sw_orig, sh_orig
                            self.geometry(f"{curr_w}x{curr_h}+{curr_x}+{curr_y}")
                        else:
                            if self._pip_drag_mode in ("e", "se", "ne"):
                                new_w = max(240, sw_orig + dx)
                            elif self._pip_drag_mode in ("w", "sw", "nw"):
                                new_w = max(240, sw_orig - dx)
                            elif self._pip_drag_mode == "s":
                                new_w = max(240, int(round(max(135, sh_orig + dy) * ar)))
                            elif self._pip_drag_mode == "n":
                                new_w = max(240, int(round(max(135, sh_orig - dy) * ar)))
                            else:
                                new_w = sw_orig

                            new_h = max(135, int(round(new_w / ar)))
                            new_x = sx + (sw_orig - new_w) if "w" in self._pip_drag_mode else sx
                            new_y = sy + (sh_orig - new_h) if "n" in self._pip_drag_mode else sy
                            curr_x, curr_y, curr_w, curr_h = new_x, new_y, new_w, new_h
                            self.geometry(f"{new_w}x{new_h}+{new_x}+{new_y}")
                            self._force_pip_zero_black_bars(new_w, new_h)
                else:
                    self._pip_drag_mode = None
                    if inside_pip and not over_pip_hud:
                        _, cur_name = self._detect_pip_hit_zone(mx, my, wx, wy, ww, wh)
                        self.video_canvas.configure(cursor=cur_name)
                    else:
                        self.video_canvas.configure(cursor="")

                self._was_lbutton_down = lbutton_down
                self._pip_wheel_capture_active = bool(self._pip_drag_mode) or (inside_pip and not over_pip_hud)

                with self._pip_wheel_lock:
                    wheel_delta = self._pip_wheel_delta
                    self._pip_wheel_delta = 0

                if wheel_delta and self._pip_wheel_capture_active:
                    self._resize_pip_by_wheel(wheel_delta, mx, my, curr_x, curr_y, curr_w, curr_h)

                if (inside_pip or over_pip_hud) and not self._pip_drag_mode and (now - self._last_mouse_move_ts <= 2.2):
                    self._show_pip_hud(wx, wy, ww, wh)
                else:
                    self._hide_pip_hud()
            else:
                self._pip_drag_mode = None
                self._was_lbutton_down = False
                self._pip_wheel_capture_active = False
                with self._pip_wheel_lock:
                    self._pip_wheel_delta = 0
                self._hide_pip_hud()
        except Exception:
            pass

        self.after(25, self._poll_mouse_and_pip_interaction)

    def _show_fullscreen_hud(self):
        if not self.is_fullscreen:
            return
        hud_w, hud_h = 560, 52
        vx, vy = self.video_canvas.winfo_rootx(), self.video_canvas.winfo_rooty()
        vw, vh = self.video_canvas.winfo_width(), self.video_canvas.winfo_height()
        x = vx + max(10, (vw - hud_w) // 2)
        y = vy + vh - hud_h - 26
        self.fs_hud.geometry(f"{hud_w}x{hud_h}+{x}+{y}")
        if not self.fs_hud_visible:
            self.fs_hud.attributes("-topmost", True)
            self.fs_hud.deiconify()
            self.fs_hud.lift()
            self.fs_hud_visible = True

    def _hide_fullscreen_hud(self):
        if self.fs_hud_visible:
            self.fs_hud.attributes("-topmost", False)
            self.fs_hud.withdraw()
            self.fs_hud_visible = False

    def _show_pip_hud(self, vx, vy, vw, vh):
        pw = min(max(210, vw - 16), 260)
        ph = 34
        px = vx + (vw - pw) // 2
        py = vy + vh - ph - 8
        self.pip_hud.geometry(f"{pw}x{ph}+{px}+{py}")
        if not self.pip_hud_visible:
            self.pip_hud.attributes("-topmost", True)
            self.pip_hud.deiconify()
            self.pip_hud.lift()
            self.pip_hud_visible = True

    def _hide_pip_hud(self):
        if self.pip_hud_visible:
            self.pip_hud.attributes("-topmost", False)
            self.pip_hud.withdraw()
            self.pip_hud_visible = False

    def toggle_pip_mode(self):
        if self.is_fullscreen:
            self.exit_fullscreen()

        self.is_pip = not self.is_pip
        if self.is_pip:
            if self._active_route != "player":
                self._navigate_route("player")
            self.saved_normal_geometry = self.geometry()

            self.titlebar_strip.pack_forget()
            self.inner_top_bar.pack_forget()
            self.nav_sidebar.pack_forget()
            self.close_match_center_overlay()
            self.matches_panel.pack_forget()
            self.scoreboard_bar.pack_forget()
            self.host_bar.pack_forget()
            self._sync_player_bar_visibility()
            self.match_center.pack_forget()

            ar = self._get_video_aspect_ratio()
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            w = max(360, min(520, int(sw * 0.27)))
            h = max(202, int(round(w / ar)))
            x = sw - w - 28
            y = sh - h - 72

            self.minsize(200, 112)
            self.overrideredirect(True)
            self.attributes("-topmost", True)
            self.geometry(f"{w}x{h}+{x}+{y}")
            self.update_idletasks()
            if sys.platform.startswith("win"):
                try:
                    SetWindowPos(get_root_hwnd(self), -1, x, y, w, h, 0x0040)
                except Exception:
                    pass
            self._force_pip_zero_black_bars(w, h)
            self._start_pip_wheel_hook()
        else:
            self._stop_pip_wheel_hook()
            self._hide_pip_hud()
            self.video_canvas.configure(cursor="")
            self.attributes("-topmost", False)
            self.minsize(1100, 680)
            if os.environ.get("VAZN_NATIVE_TITLEBAR") == "1":
                self.overrideredirect(False)
            else:
                self._win_ctrl._enabled = False
                self._win_ctrl.enable_frameless()

            if self.vlc_player:
                try:
                    self.vlc_player.video_set_aspect_ratio(None)
                    self.vlc_player.video_set_crop_geometry(None)
                except Exception:
                    pass
            if self.mpv_proc:
                self._send_mpv_ipc(["set_property", "panscan", 0.0])
                self._send_mpv_ipc(["set_property", "keepaspect", True])

            self.geometry(self.saved_normal_geometry)
            apply_windows_enterprise_integration(self)
            self._apply_window_and_taskbar_icons()
            self.after(60, self._apply_window_and_taskbar_icons)

            if not self.is_theater:
                self.nav_sidebar.pack(side="left", fill="y", before=self.right_shell)
            self.titlebar_strip.pack(side="top", fill="x", before=self.main_area)
            if not self.inner_top_bar.winfo_manager():
                self.inner_top_bar.pack(side="top", fill="x", before=self.inner_stack)
            self.scoreboard_bar.pack(side="top", fill="x", before=self.video_container)
            self.host_bar.pack(side="top", fill="x", before=self.video_container)
            self.match_center.pack(side="bottom", fill="x")
            self._sync_player_bar_visibility()

    def toggle_theater_mode(self):
        if self.is_pip:
            self.toggle_pip_mode()
        self.is_theater = not self.is_theater
        if self.is_theater:
            self.close_match_center_overlay()
            self.nav_sidebar.pack_forget()
        else:
            self.nav_sidebar.pack(side="left", fill="y", before=self.right_shell)

    def toggle_fullscreen(self):
        if self.is_pip:
            self.toggle_pip_mode()
        self.is_fullscreen = not self.is_fullscreen
        if self.is_fullscreen:
            self.titlebar_strip.pack_forget()
            self.inner_top_bar.pack_forget()
            self.close_match_center_overlay()
            self.nav_sidebar.pack_forget()
            self.scoreboard_bar.pack_forget()
            self.host_bar.pack_forget()
            self._sync_player_bar_visibility()
            self.match_center.pack_forget()
            self.attributes("-fullscreen", True)
            self._show_fullscreen_hud()
        else:
            self.exit_fullscreen()

    def exit_fullscreen(self):
        if not self.is_fullscreen:
            return
        self.is_fullscreen = False
        self._hide_fullscreen_hud()
        self.attributes("-fullscreen", False)
        if not self.is_theater:
            self.nav_sidebar.pack(side="left", fill="y", before=self.right_shell)
        self.titlebar_strip.pack(side="top", fill="x", before=self.main_area)
        if not self.inner_top_bar.winfo_manager():
            self.inner_top_bar.pack(side="top", fill="x", before=self.inner_stack)
        self.scoreboard_bar.pack(side="top", fill="x", before=self.video_container)
        self.host_bar.pack(side="top", fill="x", before=self.video_container)
        self.match_center.pack(side="bottom", fill="x")
        self._sync_player_bar_visibility()

    # =================================================================
    # CARICAMENTO LIVE, FILTRI SPORT, SQUADRE & NAZIONI PREFERITE
    # =================================================================
    def _sync_tipo_pills(self, active_val):
        for val_t, btn in getattr(self, "_tipo_pill_btns", {}).items():
            act = (val_t == active_val)
            try:
                btn.configure(
                    fg_color=C_ACCENT if act else C_BG_SEC,
                    hover_color=C_ACCENT_HOVER if act else C_BG_CARD_HOVER,
                    text_color=C_ON_ACCENT if act else C_TEXT_SUB,
                )
            except Exception:
                pass
        for t_lbl, (tb, t_val) in getattr(self, "_hero_tab_btns", {}).items():
            act = (t_val == active_val) and not ("Inizio" in t_lbl and active_val == "Live")
            try:
                tb.configure(
                    fg_color=C_ACCENT if act else C_BG_CARD,
                    hover_color=C_ACCENT_HOVER if act else C_BG_SEC,
                    text_color=C_ON_ACCENT if act else C_TEXT_SUB,
                    border_width=0 if act else 1,
                )
            except Exception:
                pass

    def select_sport(self, sport_id):
        sport_id = int(sport_id)
        self.current_sport_type = sport_id
        self._match_visible_limit = self._match_page_size
        self._last_match_render_sig = None
        self._sync_sport_buttons_visual(sport_id)
        if hasattr(self, "_list_title_lbl"):
            try:
                self._list_title_lbl.configure(text=self._format_list_section_title(self._active_route, sport_id))
            except Exception:
                pass
        if self.panel_mode_var.get() == "⭐ Squadre & Nazioni":
            self.panel_mode_var.set("📺 Tutte le Partite")
        if self.catalog_matches:
            self._filter_all_matches_for_sport(sport_id)
            self._render_match_list(reset_scroll=True)
            if sport_id not in (0, 1, 2, 3):
                self.refresh_matches(silent=True)
        else:
            self.refresh_matches()

    def open_more_sports_sheet(self):
        dlg = ctk.CTkToplevel(self)
        dlg.title("VAZN — Tutti gli Sport")
        dlg.geometry("420x500")
        dlg.configure(fg_color=C_BG_SIDEBAR)
        dlg.transient(self)
        _set_win_titlebar_theme(dlg, self.config_data.get("theme", "Dark"))
        dlg.after(80, dlg.lift)

        ctk.CTkLabel(
            dlg, text="🏆 Seleziona Sport", font=ctk.CTkFont("Segoe UI", 16, "bold"), text_color=C_ACCENT
        ).pack(pady=(14, 8))

        scroll = ctk.CTkScrollableFrame(dlg, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        for sid, sname, sico in SPORTS_MORE:
            cnt = self.sport_counts.get(sid, 0)
            s_img = _get_sport_ctk_icon(sid, sname, size=(20, 20))
            lbl = (f"  {sname}   ({cnt} live)" if cnt else f"  {sname}") if s_img else (f"{sico}  {sname}   ({cnt} live)" if cnt else f"{sico}  {sname}")
            row = ctk.CTkButton(
                scroll,
                text=lbl,
                image=s_img,
                compound="left",
                height=40, corner_radius=10, anchor="w",
                fg_color=C_ACCENT if self.current_sport_type == sid else C_BG_CARD,
                text_color=C_ON_ACCENT if self.current_sport_type == sid else C_TEXT_MAIN,
                hover_color=C_ACCENT_HOVER,
                font=ctk.CTkFont("Segoe UI", 12, "bold"),
                command=lambda s=sid: (dlg.destroy(), self.select_sport(s))
            )
            row.pack(fill="x", pady=3)

    def _on_search_changed(self, *_args):
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except Exception:
                pass
        self._search_after_id = self.after(140, self._apply_search_query)

    def _clear_search(self):
        self.search_var.set("")
        self._match_visible_limit = self._match_page_size
        active_tb = self.home_top_bar if self._active_route == "home" else self.inner_top_bar
        if active_tb is not None and hasattr(active_tb, "search_entry"):
            try:
                active_tb.search_entry.focus_set()
            except Exception:
                pass
        self._render_match_list(reset_scroll=True)

    def _apply_search_query(self):
        self._search_after_id = None
        self._match_visible_limit = self._match_page_size
        q = self.search_var.get().strip()
        if q and self._active_route in ("home", "categories", "stats", "team_hub", "player"):
            self._navigate_route("events", preset_sport=0)
            try:
                self.inner_top_bar.search_entry.focus_set()
                self.inner_top_bar.search_entry.icursor("end")
            except Exception:
                pass
        if len(q) >= 2 and (not self.catalog_matches or (time.time() - self._catalog_synced_ts) > 45):
            self._sync_catalog_async(silent=True)
        self._render_match_list(reset_scroll=True)

    def _on_panel_mode_changed(self, _val=None):
        self._match_visible_limit = self._match_page_size
        self._sync_host_subbar_visibility()
        if self.panel_mode_var.get() == "⭐ Squadre & Nazioni":
            if not self.catalog_matches:
                self._sync_catalog_async(force=True, silent=False)
            elif (time.time() - self._catalog_synced_ts) > 45:
                self._sync_catalog_async(silent=True)
        self._render_match_list(reset_scroll=True)

    def _lock_sidebar(self, text="⏳ Preparazione lista eventi..."):
        self._sidebar_locked = True
        try:
            self.sidebar_lock_lbl.configure(text=text)
            self.sidebar_lock_frame.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.sidebar_lock_frame.lift()
        except Exception:
            pass

    def _unlock_sidebar(self):
        self._sidebar_locked = False
        try:
            self.sidebar_lock_frame.place_forget()
        except Exception:
            pass

    def _stabilize_matches_scroll(self, reset_top=True, restore_y=None, _from_idle=False):
        if getattr(self, "_in_scroll_stabilize", False):
            return
        if not _from_idle:
            prev_id = getattr(self, "_scroll_stabilize_after_id", None)
            if prev_id is not None:
                try:
                    self.after_cancel(prev_id)
                except Exception:
                    pass
                self._scroll_stabilize_after_id = None
            if self.app_running:
                try:
                    self._scroll_stabilize_after_id = self.after(
                        16,
                        lambda rt=reset_top, ry=restore_y: self._stabilize_matches_scroll(
                            reset_top=rt, restore_y=ry, _from_idle=True
                        ),
                    )
                except Exception:
                    pass
            return
        self._in_scroll_stabilize = True
        try:
            canvas = self.matches_scroll._parent_canvas
            bbox = canvas.bbox("all")
            if bbox:
                cw = max(int(canvas.winfo_width() or 0), bbox[2], 10)
                ch = max(int(canvas.winfo_height() or 0), bbox[3], 10)
                canvas.configure(scrollregion=(0, 0, cw, ch))
            else:
                canvas.configure(scrollregion=(0, 0, max(int(canvas.winfo_width() or 0), 480), 10))
            if reset_top:
                canvas.yview_moveto(0.0)
            elif restore_y is not None:
                canvas.yview_moveto(max(0.0, min(1.0, float(restore_y))))
        except Exception:
            pass
        finally:
            self._in_scroll_stabilize = False

    def _on_sort_changed(self, chosen_sort):
        self.config_data["sort_mode"] = chosen_sort
        self.save_config()
        self._match_visible_limit = self._match_page_size
        self._last_match_render_sig = None
        self._render_match_list(reset_scroll=True)

    def _sync_catalog_async(self, force=False, silent=True):
        if self._catalog_syncing:
            return
        self._catalog_syncing = True
        if not silent:
            self.last_fetch_error = ""
            self.match_count_lbl.configure(text="⏳ Sync...")
        lang_id = self.current_lang_id

        def _worker():
            try:
                counts, catalog = self.engine.fetch_all_catalog_matches(
                    lang_id=lang_id, include_schedule=True, force=force
                )

                def _apply():
                    self._catalog_syncing = False
                    if not self.app_running:
                        return
                    self.last_fetch_error = ""
                    self.sport_counts = counts or self.sport_counts
                    self.catalog_matches = catalog
                    self._catalog_synced_ts = time.time()
                    self._update_sport_rail_counts()
                    self._sync_home_and_categories()
                    self._render_match_list(reset_scroll=False, skip_if_unchanged=True)

                self.after(0, _apply)
            except Exception as e:
                def _fail(err=str(e)):
                    self._catalog_syncing = False
                    self._on_fetch_error(err, silent=silent)

                if self.app_running:
                    self.after(0, _fail)
                else:
                    self._catalog_syncing = False

        threading.Thread(target=_worker, daemon=True).start()

    def _on_fetch_error(self, err_msg, silent=False):
        if not self.app_running:
            return
        self._unlock_sidebar()
        if not getattr(self, "_startup_splash_done", True):
            self.after(120, self._finish_startup_splash)
        if not silent or (not self.all_matches and not self.catalog_matches):
            self.last_fetch_error = str(err_msg or "Errore sconosciuto")
            self.match_count_lbl.configure(text="⚠ Errore")
            if not self.all_matches and not self.catalog_matches:
                self._render_match_list(reset_scroll=True)

    def _update_sport_rail_counts(self):
        counts = self.sport_counts or {}
        for sid, sname, _sico in SPORTS_PRIMARY:
            c = counts.get(sid)
            base_lbl = "Tutti" if sid == 0 else sname
            lbl = f"{base_lbl} ({c})" if (c is not None and sid != 0) else base_lbl
            if sid in self.sport_btns:
                try:
                    self.sport_btns[sid].configure(text=lbl)
                except Exception:
                    pass
        if hasattr(self, "more_sports_btn"):
            more_cnt = sum(int(counts.get(sid, 0) or 0) for sid, _, _ in SPORTS_MORE)
            try:
                self.more_sports_btn.configure(text=f"Altri ({more_cnt})" if more_cnt else "Altri")
            except Exception:
                pass

    _HOST_IMPORTANCE_ORDER = (
        "DAZN", "Sky", "Prime Video", "Eurosport", "ESPN", "Fubo",
        "beIN", "TNT", "Canal+", "Movistar", "Fox", "Eleven Sports",
        "Sport TV", "Arena Sport", "Viaplay", "SuperSport", "Sport"
    )

    _HOST_REGEX_RULES = (
        (re.compile(r"dazn|(?<![a-z])dz\d*\b"), "DAZN"),
        (re.compile(r"\bsky\b|sky\s*sport"), "Sky"),
        (re.compile(r"prime\s*video|\bprime\b|\bamazon\b"), "Prime Video"),
        (re.compile(r"eurosport|euro\s*sport"), "Eurosport"),
        (re.compile(r"\bespn\b|espn\d*"), "ESPN"),
        (re.compile(r"\bfubo\b"), "Fubo"),
        (re.compile(r"bein|\bbe\s*[12]\b"), "beIN"),
        (re.compile(r"\btnt\b|\bbt\s*sport"), "TNT"),
        (re.compile(r"canal\s*\+|\bcanal\b|(?:^|[^a-z])c\+(?:\s|$)|\bcal\s+(?:fr|de|es|it|en|uk|\d)"), "Canal+"),
        (re.compile(r"movistar|(?:^|[^a-z])m\+(?:\s|$)"), "Movistar"),
        (re.compile(r"\bfox\b"), "Fox"),
        (re.compile(r"eleven"), "Eleven Sports"),
        (re.compile(r"sport\s*tv"), "Sport TV"),
        (re.compile(r"sportitalia"), "Sportitalia"),
        (re.compile(r"arena\s*sport"), "Arena Sport"),
        (re.compile(r"supersport|super\s*sport"), "SuperSport"),
        (re.compile(r"viaplay"), "Viaplay"),
        (re.compile(r"ziggo"), "Ziggo Sport"),
        (re.compile(r"setanta"), "Setanta"),
        (re.compile(r"polsat"), "Polsat Sport"),
        (re.compile(r"laliga|la\s*liga\s*tv"), "LaLiga TV"),
        (re.compile(r"peacock"), "Peacock"),
        (re.compile(r"paramount"), "Paramount+"),
        (re.compile(r"f1\s*tv"), "F1 TV"),
        (re.compile(r"cosmote"), "Cosmote Sport"),
        (re.compile(r"nova\s*sport"), "Nova Sport"),
        (re.compile(r"diema"), "Diema Sport"),
        (re.compile(r"magenta"), "Magenta Sport"),
        (re.compile(r"\btsn\b"), "TSN"),
        (re.compile(r"\brai\b"), "Rai"),
        (re.compile(r"mediaset|canale\s*5|italia\s*1"), "Mediaset"),
    )

    @classmethod
    def _extract_host_brand(cls, stream_obj):
        raw = (stream_obj.get("full_name") or stream_obj.get("name") or "").strip()
        if not raw or re.match(r"^host\s*#?\d+$", raw, re.I):
            return ""
        low = raw.lower()
        for rx, label in cls._HOST_REGEX_RULES:
            if rx.search(low):
                return label
        cleaned = re.sub(r"^\s*(?:\[[a-z]{2,4}\]|\([a-z]{2,4}\)|[a-z]{2}\s*[-:|])\s*", "", raw, flags=re.I)
        cleaned = re.sub(r"\s*(?:\[[a-z0-9]{2,4}\]|\([a-z0-9]{2,4}\))\s*$", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s+(?:fhd|uhd|4k|hd|sd|it|en|de|es|fr|pt|pl|tr|ar|uk|us)\b.*$", "", cleaned, flags=re.I)
        cleaned = re.sub(r"[\s\-_#]+\d+$", "", cleaned).strip(" -:|_")
        return cleaned if len(cleaned) >= 2 else raw

    def _match_has_host_filter(self, m, host_filter):
        if not m.get("has_stream") and not m.get("streams") and not self._host_detail_cache.get(m["match_id"]):
            return False
        if not host_filter or host_filter == "Tutti gli Host":
            return True
        mid = m["match_id"]
        streams = self._host_detail_cache.get(mid)
        if streams is None:
            streams = m.get("streams") or []
        hf_low = host_filter.lower()
        for s in streams:
            brand = self._extract_host_brand(s)
            if brand and brand.lower() == hf_low:
                return True
            raw = (s.get("full_name") or s.get("name") or "").lower()
            if hf_low in raw:
                return True
        return False

    def _compute_host_filter_groups(self):
        pool = [m for m in (self.all_matches or self.catalog_matches) if not m.get("is_finished") and (m.get("has_stream") or m.get("streams"))]
        counts = {}
        for m in pool:
            mid = m["match_id"]
            streams = self._host_detail_cache.get(mid)
            if streams is None:
                streams = m.get("streams") or []
            seen_brands = set()
            for s in streams:
                b = self._extract_host_brand(s)
                if b:
                    seen_brands.add(b)
            for b in seen_brands:
                counts[b] = counts.get(b, 0) + 1

        imp_map = {name.lower(): idx for idx, name in enumerate(self._HOST_IMPORTANCE_ORDER)}
        items = sorted(
            counts.items(),
            key=lambda kv: (
                0 if kv[0].lower() == "dazn" else 1,
                -kv[1],
                imp_map.get(kv[0].lower(), 999),
                kv[0].lower(),
            ),
        )
        if not any(k.lower() == "dazn" for k, _ in items):
            items.insert(0, ("DAZN", 0))
        return len(pool), items

    def _select_host_chip(self, host_name):
        self.current_host_filter = host_name
        self._match_visible_limit = self._match_page_size
        self._last_match_render_sig = None
        self._rebuild_host_subbar_chips()
        self._render_match_list(reset_scroll=True)

    def _rebuild_host_subbar_chips(self):
        if not hasattr(self, "host_subbar_scroll"):
            return
        for w in self.host_subbar_scroll.winfo_children():
            w.destroy()

        total_with_stream, host_items = self._compute_host_filter_groups()
        chips = [("Tutti gli Host", total_with_stream)] + host_items
        for name, cnt in chips:
            is_sel = (self.current_host_filter == name)
            txt = f"{name} ({cnt})" if (cnt > 0 or name == "DAZN") else name
            ctk.CTkButton(
                self.host_subbar_scroll, text=txt, height=24, width=10, corner_radius=12,
                fg_color=C_ACCENT if is_sel else C_BG_CARD,
                hover_color=C_ACCENT_HOVER if is_sel else C_BG_CARD_HOVER,
                text_color=C_ON_ACCENT if is_sel else C_TEXT_MAIN,
                border_width=1, border_color=C_ACCENT if is_sel else C_BORDER,
                font=self._f_ui_10_b,
                command=lambda n=name: self._select_host_chip(n),
            ).pack(side="left", padx=3, pady=2)

        if self._host_bulk_probing:
            ctk.CTkLabel(
                self.host_subbar_scroll, text="⏳ Scansione host...",
                font=self._f_ui_9_b, text_color=C_ACCENT
            ).pack(side="left", padx=(6, 4))

    def _probe_all_stream_hosts_async(self):
        if self._host_bulk_probing:
            return
        pool = list(self.all_matches or self.catalog_matches or [])
        targets = [
            m for m in pool
            if (not m.get("is_finished"))
            and m.get("has_stream")
            and (m["match_id"] not in self._host_detail_cache)
            and (m["match_id"] not in self._host_probe_inflight)
        ]
        if not targets:
            self._rebuild_host_subbar_chips()
            return

        # Priorità alle partite LIVE (con stream attivi)
        targets.sort(key=lambda m: (0 if m.get("is_live") else 1, -len(m.get("streams") or [])))

        self._host_bulk_probing = True
        self._rebuild_host_subbar_chips()
        lang_id = self.current_lang_id

        def _worker():
            batch = {}
            consecutive_429 = 0
            try:
                for idx, m in enumerate(targets[:60]):
                    if not self.app_running or self.current_status_filter != "Host":
                        break
                    mid = m["match_id"]
                    self._host_probe_inflight.add(mid)
                    try:
                        for attempt in range(2):
                            try:
                                _dm, detail_streams = self.engine.fetch_match_detail(mid, m.get("sport_type", 1), lang_id)
                                streams = list(detail_streams or [])
                                streams.sort(
                                    key=lambda x: (
                                        not x.get("recommend"),
                                        x.get("status", 1) != 1,
                                        x.get("interrupt_count", 0),
                                        x.get("priority", 0),
                                        x.get("stream_id", 0),
                                    )
                                )
                                if streams:
                                    batch[mid] = streams
                                consecutive_429 = 0
                                break
                            except RateLimitError:
                                consecutive_429 += 1
                                time.sleep(2.5 * (attempt + 1))
                            except Exception:
                                break
                        if consecutive_429 >= 3:
                            break
                        time.sleep(0.55)
                    finally:
                        self._host_probe_inflight.discard(mid)

                    if len(batch) >= 3 and self.app_running:
                        snap = dict(batch)
                        batch.clear()

                        def _flush(s=snap):
                            if not self.app_running:
                                return
                            self._host_detail_cache.update(s)
                            if self.current_status_filter == "Host":
                                self._rebuild_host_subbar_chips()
                                self._render_match_list(reset_scroll=False, skip_if_unchanged=True)

                        self.after(0, _flush)
            finally:
                def _finish(rem=dict(batch)):
                    self._host_bulk_probing = False
                    if not self.app_running:
                        return
                    if rem:
                        self._host_detail_cache.update(rem)
                    if self.current_status_filter == "Host":
                        self._rebuild_host_subbar_chips()
                        self._render_match_list(reset_scroll=False, skip_if_unchanged=True)

                if self.app_running:
                    self.after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()

    def _sync_host_subbar_visibility(self):
        if not hasattr(self, "host_subbar"):
            return
        show = (self.current_status_filter == "Host") and (self.panel_mode_var.get() != "⭐ Squadre & Nazioni")
        if show:
            self._rebuild_host_subbar_chips()
            if not self.host_subbar.winfo_manager():
                self.host_subbar.pack(fill="x", before=self.mp_sort_bar)
                self.host_subbar.pack_propagate(False)
        else:
            if self.host_subbar.winfo_manager():
                self.host_subbar.pack_forget()

    def _on_status_filter_changed(self, val):
        if val in ("Finita", "Terminate"):
            val = "Tutte"
            self.status_var.set("Tutte")
        self.current_status_filter = val
        self._match_visible_limit = self._match_page_size
        self._last_match_render_sig = None
        self._sync_host_subbar_visibility()
        if val == "Host":
            if not self.all_matches:
                self.refresh_matches()
            else:
                self._probe_all_stream_hosts_async()
                self._render_match_list(reset_scroll=True)
        elif val in ("In Attesa", "Programma", "Tutte"):
            if not self.all_matches:
                self.refresh_matches()
            else:
                self._render_match_list(reset_scroll=True)
        elif val == "⭐ Preferiti":
            if not self.catalog_matches:
                self._sync_catalog_async(force=True, silent=False)
            elif (time.time() - self._catalog_synced_ts) > 45:
                self._sync_catalog_async(silent=True)
            self._render_match_list(reset_scroll=True)
        else:
            self._render_match_list(reset_scroll=True)

    @staticmethod
    def _format_timer_compact(target_ms, now_ms=None):
        if not target_ms:
            return ""
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        rem_sec = max(0, int((target_ms - now_ms) // 1000))
        days, rem = divmod(rem_sec, 86400)
        hours, rem = divmod(rem, 3600)
        mins, secs = divmod(rem, 60)
        if days > 0:
            return f"{days}g {hours:02d}h {mins:02d}m"
        return f"{hours:02d}:{mins:02d}:{secs:02d}"

    def _tick_waiting_timers(self):
        if not self.app_running:
            return
        now_ms = int(time.time() * 1000)
        alive = []
        for lbl, target_ms in list(self._waiting_timer_labels):
            try:
                txt = f"⏱ {self._format_timer_compact(target_ms, now_ms)}"
                if callable(lbl):
                    if lbl(txt):
                        alive.append((lbl, target_ms))
                    continue
                if not lbl.winfo_exists():
                    continue
                if lbl.cget("text") != txt:
                    lbl.configure(text=txt)
                alive.append((lbl, target_ms))
            except Exception:
                pass
        self._waiting_timer_labels = alive

        try:
            cm = self.current_match
            if cm and (not cm.get("is_live")) and (not cm.get("is_finished")) and cm.get("match_date_ms", 0) > 0:
                if hasattr(self, "sb_badge_lbl") and self.sb_badge_lbl.winfo_exists():
                    badge_txt = f" IN ATTESA • {self._format_timer_compact(cm['match_date_ms'], now_ms)} "
                    if self.sb_badge_lbl.cget("text") != badge_txt:
                        self.sb_badge_lbl.configure(text=badge_txt)
        except Exception:
            pass

        # Notifica per eventi con promemoria "Avvisato" appena iniziati
        if getattr(self, "_reminded_match_ids", None):
            pool_by_id = {m["match_id"]: m for m in (self.catalog_matches or self.all_matches or [])}
            for mid in list(self._reminded_match_ids):
                if mid in self._notified_match_ids:
                    continue
                m = pool_by_id.get(mid) or self._reminded_match_meta.get(mid)
                if not m:
                    continue
                md_ms = int(m.get("match_date_ms") or 0)
                if m.get("is_live") or (md_ms > 0 and now_ms >= md_ms):
                    self._notified_match_ids.add(mid)
                    h = (m.get("home") or {}).get("name") or m.get("event_title") or ""
                    a = (m.get("away") or {}).get("name") or ""
                    ttl = f"{h} vs {a}" if a else h
                    self._show_toast(
                        "Evento iniziato!",
                        ttl,
                        action_text="Guarda Ora",
                        action_cmd=lambda match=m: self.select_and_play_match(match),
                        duration_ms=9000,
                    )

        self.after(1000, self._tick_waiting_timers)

    def _get_host_pill_state(self, m):
        mid = m["match_id"]
        cached = self._host_detail_cache.get(mid)
        streams = cached if cached is not None else (m.get("streams") or [])
        n_hosts = len(streams)
        if n_hosts > 0:
            label = f"📺 {n_hosts} Host"
            fg = _tk_color(C_LIVE) if m.get("is_live") else _tk_color(C_ACCENT)
            bd = fg
        elif m.get("has_stream"):
            label = "📺 Stream"
            fg = _tk_color(C_ACCENT)
            bd = fg
        else:
            label = "📺 0 Host"
            fg = _tk_color(C_TEXT_DIM)
            bd = _tk_color(C_BORDER)
        return label, fg, bd, streams, (cached is not None)

    def _build_host_tooltip_text(self, m):
        mid = m["match_id"]
        cached = self._host_detail_cache.get(mid)
        streams = cached if cached is not None else (m.get("streams") or [])
        is_probing = (mid in self._host_probe_inflight)
        if cached is None and is_probing and not streams:
            return "⏳ Verifica host disponibili dal server..."
        if not streams:
            if cached is None and m.get("has_stream"):
                return "📡 Stream segnalato • verifica host in corso..." if is_probing else "📡 Stream segnalato"
            return "❌ Nessun host disponibile al momento"

        lines = [f"📺 Host disponibili ({len(streams)}):"]
        for i, s in enumerate(streams[:10]):
            name = (s.get("full_name") or s.get("name") or f"Host #{i + 1}").strip()
            reg = (s.get("region") or "").strip()
            tags = []
            if reg and reg.lower() not in name.lower():
                tags.append(reg)
            if s.get("recommend"):
                tags.append("★")
            suffix = f" ({', '.join(tags)})" if tags else ""
            lines.append(f"  • {name}{suffix}")
        if len(streams) > 10:
            lines.append(f"  + altri {len(streams) - 10} host")
        if cached is None and is_probing:
            lines.append("⏳ Aggiornamento nomi host...")
        return "\n".join(lines)

    def _hide_host_tooltip(self):
        if getattr(self, "_host_tooltip_after", None) is not None:
            try:
                self.after_cancel(self._host_tooltip_after)
            except Exception:
                pass
            self._host_tooltip_after = None
        win = getattr(self, "_host_tooltip_win", None)
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
            self._host_tooltip_win = None
        self._host_tooltip_mid = None

    def _cancel_host_tooltip(self):
        if getattr(self, "_host_tooltip_after", None) is not None:
            try:
                self.after_cancel(self._host_tooltip_after)
            except Exception:
                pass
            self._host_tooltip_after = None
        self._host_tooltip_after = self.after(90, self._hide_host_tooltip)

    def _schedule_host_tooltip(self, widget, m):
        mid = m["match_id"]
        if getattr(self, "_host_tooltip_after", None) is not None:
            try:
                self.after_cancel(self._host_tooltip_after)
            except Exception:
                pass
            self._host_tooltip_after = None
        self._host_tooltip_after = self.after(140, lambda w=widget, match=m, cid=mid: self._show_host_tooltip(w, match, cid))

    def _show_host_tooltip(self, widget, m, mid):
        self._host_tooltip_after = None
        if not self.app_running:
            return
        try:
            if not widget.winfo_exists():
                return
        except Exception:
            return

        if mid not in self._host_detail_cache and mid not in self._host_probe_inflight:
            self._host_probe_inflight.add(mid)

            def _probe():
                streams = []
                try:
                    _dm, detail_streams = self.engine.fetch_match_detail(
                        mid, m.get("sport_type", 1), self.current_lang_id
                    )
                    streams = list(detail_streams or [])
                    streams.sort(
                        key=lambda x: (
                            not x.get("recommend"),
                            x.get("status", 1) != 1,
                            x.get("interrupt_count", 0),
                            x.get("priority", 0),
                            x.get("stream_id", 0),
                        )
                    )
                except Exception:
                    streams = list(m.get("streams") or [])

                def _done():
                    self._host_probe_inflight.discard(mid)
                    self._host_detail_cache[mid] = streams
                    try:
                        entry = self._card_widgets_by_id.get(mid)
                        if entry:
                            lbl_txt, fg_col, bd_col, _st, _ok = self._get_host_pill_state(m)
                            if callable(entry.get("update_host_pill")):
                                entry["update_host_pill"](lbl_txt, fg_col, bd_col)
                            elif entry.get("host_pill") and entry["host_pill"].winfo_exists():
                                entry["host_pill"].configure(
                                    text=lbl_txt, fg=fg_col,
                                    highlightbackground=bd_col, highlightcolor=bd_col,
                                )
                    except Exception:
                        pass
                    if self._host_tooltip_mid == mid and self._host_tooltip_win is not None:
                        try:
                            if self._host_tooltip_win.winfo_exists():
                                self._show_host_tooltip(widget, m, mid)
                        except Exception:
                            pass

                if self.app_running:
                    self.after(0, _done)

            threading.Thread(target=_probe, daemon=True).start()

        text = self._build_host_tooltip_text(m)
        if self._host_tooltip_win is not None and self._host_tooltip_mid == mid:
            try:
                if self._host_tooltip_win.winfo_exists():
                    lbl = getattr(self._host_tooltip_win, "_tip_lbl", None)
                    if lbl is not None and lbl.winfo_exists():
                        lbl.configure(text=text)
                        return
            except Exception:
                pass

        self._hide_host_tooltip()
        try:
            wx = widget.winfo_rootx() + 6
            wy = widget.winfo_rooty() + widget.winfo_height() + 4
        except Exception:
            return

        tip = tk.Toplevel(self)
        tip.withdraw()
        tip.overrideredirect(True)
        try:
            tip.attributes("-topmost", True)
        except Exception:
            pass
        bg_c = _tk_color(C_BG_CARD)
        bd_c = _tk_color(C_ACCENT)
        fg_c = _tk_color(C_TEXT_MAIN)
        frame = tk.Frame(tip, bg=bg_c, highlightbackground=bd_c, highlightcolor=bd_c, highlightthickness=1, bd=0)
        frame.pack(fill="both", expand=True)
        lbl = tk.Label(
            frame, text=text, font=self._f_ui_9_b, fg=fg_c, bg=bg_c,
            justify="left", anchor="w", padx=9, pady=6
        )
        lbl.pack()
        tip._tip_lbl = lbl
        tip.geometry(f"+{wx}+{wy}")
        tip.deiconify()
        self._host_tooltip_win = tip
        self._host_tooltip_mid = mid

    def on_language_changed(self, chosen_name):
        lid = next((i for n, i, _ in LANGUAGES_LIST if n == chosen_name), 8)
        self.current_lang_id = lid
        self.config_data["lang_id"] = lid
        self.save_config()
        self._last_match_render_sig = None
        self.refresh_matches()

    def _auto_refresh_loop(self):
        if not self.app_running:
            return
        if self.state() != "iconic":
            self.refresh_matches(silent=True)
        self.after(60000, self._auto_refresh_loop)

    def refresh_matches(self, silent=False):
        if not silent:
            self.last_fetch_error = ""
            self.match_count_lbl.configure(text="⏳ Sync...")
            self._lock_sidebar("⏳ Aggiornamento eventi...")

        self._refresh_req_id = getattr(self, "_refresh_req_id", 0) + 1
        req_id = self._refresh_req_id
        sport_id = self.current_sport_type
        lang_id = self.current_lang_id

        def _worker():
            try:
                counts, catalog = self.engine.fetch_all_catalog_matches(
                    lang_id=lang_id, include_schedule=True, force=(not silent)
                )
                extra = []
                if sport_id not in (0, 1, 2, 3) and (sport_id == 90 or sport_id not in counts):
                    try:
                        extra.extend(self.engine.fetch_live_matches(sport_type=sport_id, lang_id=lang_id))
                    except Exception:
                        pass
                    try:
                        extra.extend(self.engine.fetch_schedule_matches(sport_type=sport_id, lang_id=lang_id))
                    except Exception:
                        pass

                by_id_all = {m["match_id"]: m for m in catalog}
                for em in extra:
                    prev = by_id_all.get(em["match_id"])
                    if not prev or (em["is_live"] and not prev["is_live"]):
                        by_id_all[em["match_id"]] = em

                full_catalog = list(by_id_all.values())
                full_catalog.sort(key=lambda m: (not m["is_live"], m["is_finished"], m["match_date_ms"], m["match_id"]))

                if sport_id == 0:
                    matches = list(full_catalog)
                elif sport_id == 90:
                    extra_ids = {em["match_id"] for em in extra}
                    matches = [m for m in full_catalog if m["sport_type"] not in (1, 2, 3) or m["match_id"] in extra_ids]
                else:
                    matches = [m for m in full_catalog if m["sport_type"] == sport_id]

                def _apply():
                    if not self.app_running or req_id != getattr(self, "_refresh_req_id", req_id):
                        return
                    self.last_fetch_error = ""
                    self.sport_counts = counts
                    self.catalog_matches = full_catalog
                    self._catalog_synced_ts = time.time()
                    for mid in [k for k, v in self._host_detail_cache.items() if not v]:
                        self._host_detail_cache.pop(mid, None)
                    self.all_matches = matches
                    self._update_sport_rail_counts()
                    self._sync_home_and_categories()
                    if self._active_route in ("live", "events", "favorites"):
                        self._render_match_list(reset_scroll=(not silent), skip_if_unchanged=silent)
                    else:
                        self._last_match_render_sig = None
                    if not getattr(self, "_startup_splash_done", True):
                        sp = getattr(self, "startup_splash", None)
                        if sp is not None:
                            sp.set_status("Preparazione Home...")
                        try:
                            self.update_idletasks()
                        except Exception:
                            pass
                        self.after(80, self._finish_startup_splash)

                self.after(0, _apply)
            except Exception as e:
                if self.app_running:
                    self.after(0, lambda err=str(e), is_sil=silent: self._on_fetch_error(err, silent=is_sil))

        threading.Thread(target=_worker, daemon=True).start()

    def _is_match_favorite(self, m):
        fav_teams = [t.strip() for t in self.config_data.get("favorite_teams", []) if t.strip()]
        fav_nations = [n.strip() for n in self.config_data.get("favorite_nations", []) if n.strip()]
        fav_mids = set(self.config_data.get("favorite_match_ids", []))

        if m["match_id"] in fav_mids:
            return True, "Partita ★"

        home = m.get("home") or {}
        away = m.get("away") or {}

        team_hay = _norm_text(" | ".join([
            home.get("name", ""), *home.get("all_names", []),
            away.get("name", ""), *away.get("all_names", []),
            m.get("event_title", ""),
        ]))
        nation_hay = _norm_text(" | ".join([
            m.get("country_name", ""), *m.get("country_all_names", []),
            m.get("league_name", ""), *m.get("league_all_names", []),
            home.get("country", ""), *home.get("country_all_names", []),
            away.get("country", ""), *away.get("country_all_names", []),
            home.get("name", ""), *home.get("all_names", []),
            away.get("name", ""), *away.get("all_names", []),
        ]))

        for ft in fav_teams:
            if term_matches_hay(expand_term_variants(ft), team_hay):
                return True, f"Squadra ★ ({ft})"
        for fn in fav_nations:
            if term_matches_hay(expand_term_variants(fn), nation_hay):
                return True, f"Nazione ★ ({fn})"
        return False, ""

    def _match_hits_query(self, m, q_norm, q_variants):
        if not q_norm:
            return True
        home = m.get("home") or {}
        away = m.get("away") or {}
        parts = [
            m.get("search_blob") or "",
            home.get("name", ""), *home.get("all_names", []),
            away.get("name", ""), *away.get("all_names", []),
            m.get("league_name", ""), *m.get("league_all_names", []),
            m.get("country_name", ""), *m.get("country_all_names", []),
            m.get("sport_name", ""), m.get("event_title", ""),
        ]
        hay = _norm_text(" ".join(str(p) for p in parts if p))
        if term_matches_hay(q_variants, hay):
            return True
        tokens = [t for t in q_norm.split() if t]
        return bool(tokens) and all(t in hay for t in tokens)

    def _cancel_all_card_hovers(self):
        if getattr(self, "_hover_leave_aid", None) is not None:
            try:
                self.after_cancel(self._hover_leave_aid)
            except Exception:
                pass
            self._hover_leave_aid = None
        for aid in list(getattr(self, "_hover_anim_after", {}).values()):
            try:
                self.after_cancel(aid)
            except Exception:
                pass
        self._hover_anim_after = {}
        self._hover_card_mid = None

    def _create_group_header(self, country, league, s_ico, has_odds, fav_nations_set):
        """Single-tk.Canvas group header (1 HWND instead of 4 nested widgets)."""
        hdr_bg = _tk_color(C_GROUP_HDR)
        bd_col = _tk_color(C_BORDER)
        sub_col = _tk_color(C_TEXT_SUB)
        dim_col = _tk_color(C_TEXT_DIM)
        acc_col = _tk_color(C_ACCENT)
        hov_bg = _tk_color(C_BG_CARD_HOVER)
        is_nat_fav = _norm_text(country) in fav_nations_set

        f_hdr = _get_canvas_tkfont("Segoe UI", 11, "bold")
        f_odds = _get_canvas_tkfont("Consolas", 10, "bold")
        f_star = _get_canvas_tkfont("Segoe UI", 12, "bold")
        title_full = f"{s_ico} {country}: {league}"

        cnv = tk.Canvas(
            self.matches_scroll,
            height=28,
            bg=hdr_bg,
            highlightthickness=0,
            bd=0,
        )
        cnv.pack(fill="x", padx=6, pady=(10, 3))

        st = {"w": 0, "star_rect": (0, 0, 0, 0), "star_hov": False}

        def _draw(w):
            if w <= 20:
                return
            cnv.delete("all")
            h = 28
            # Minimal borderless league header
            cnv.create_rectangle(0, 0, w, h, fill=hdr_bg, outline="")
            sx1 = w - 4
            sx0 = sx1 - 24
            st["star_rect"] = (sx0, 2, sx1, h - 2)
            if st["star_hov"]:
                cnv.create_rectangle(sx0, 3, sx1, h - 3, fill=hov_bg, outline="")
            cnv.create_text(
                (sx0 + sx1) // 2, h // 2,
                text="★" if is_nat_fav else "☆",
                font=f_star,
                fill=acc_col if (is_nat_fav or st["star_hov"]) else dim_col,
                anchor="center",
            )
            right_used = 32
            if has_odds:
                ox = sx0 - 10
                cnv.create_text(ox, h // 2, text="1    X    2", font=f_odds, fill=dim_col, anchor="e")
                right_used += 82
            avail = max(40, w - 16 - right_used)
            cnv.create_text(
                8, h // 2,
                text=_truncate_text_tk(f_hdr, title_full, avail),
                font=f_hdr, fill=sub_col, anchor="w",
            )

        def _in_star(x, y):
            x0, y0, x1, y1 = st["star_rect"]
            return x0 <= x <= x1 and y0 <= y <= y1

        def _on_cfg(e):
            nw = int(e.width or 0)
            if nw > 20 and nw != st["w"]:
                st["w"] = nw
                _draw(nw)

        def _on_motion(e):
            hov = _in_star(e.x, e.y)
            if hov != st["star_hov"]:
                st["star_hov"] = hov
                cnv.configure(cursor="hand2" if hov else "")
                if st["w"] > 20:
                    _draw(st["w"])

        def _on_leave(_e):
            if st["star_hov"]:
                st["star_hov"] = False
                cnv.configure(cursor="")
                if st["w"] > 20:
                    _draw(st["w"])

        def _on_click(e):
            if _in_star(e.x, e.y):
                self.toggle_favorite_nation(country)

        cnv.bind("<Configure>", _on_cfg, add="+")
        cnv.bind("<Motion>", _on_motion, add="+")
        cnv.bind("<Leave>", _on_leave, add="+")
        cnv.bind("<Button-1>", _on_click, add="+")

    def _build_group_ops(self, items_list, max_cards=None, fav_nations_set=None):
        if fav_nations_set is None:
            fav_nations_set = {_norm_text(n) for n in self.config_data.get("favorite_nations", []) if n.strip()}
        groups = {}
        for m, is_fav, fav_reason in items_list:
            gkey = (m["country_name"], m["league_name"], m["sport_icon"])
            groups.setdefault(gkey, []).append((m, is_fav, fav_reason))

        ops = []
        rendered = 0
        for (country, league, s_ico), items in groups.items():
            if max_cards is not None and rendered >= max_cards:
                break
            has_odds = any(m["odds"] for m, _, _ in items)
            ops.append(("hdr", country, league, s_ico, has_odds, fav_nations_set))
            for m, is_fav, fav_reason in items:
                if max_cards is not None and rendered >= max_cards:
                    break
                ops.append(("card", m, is_fav, fav_reason))
                rendered += 1
        return ops, rendered

    def _render_match_groups(self, items_list, max_cards=None, fav_nations_set=None):
        # Nel design target VALZN ogni card mostra gia' la competizione: lista pulita senza header di gruppo intermedi
        rendered = 0
        for m, is_fav, fav_reason in items_list:
            if max_cards is not None and rendered >= max_cards:
                break
            self._create_match_card(m, is_fav, fav_reason)
            rendered += 1
        try:
            comps = sorted({str(m.get("league_name") or "").strip() for m, _, _ in items_list if m.get("league_name")})[:40]
            teams = sorted({
                t for m, _, _ in items_list
                for t in (str((m.get("home") or {}).get("name") or "").strip(), str((m.get("away") or {}).get("name") or "").strip())
                if t
            })[:60]
            if hasattr(self, "_comp_filter_menu") and comps:
                self._comp_filter_menu.configure(values=["Tutte le competizioni"] + comps)
            if hasattr(self, "_team_filter_menu") and teams:
                self._team_filter_menu.configure(values=["Tutte le squadre"] + teams)
        except Exception:
            pass
        return rendered

    def _animate_card_hover(self, mid, hovering):
        meta = self._card_widgets_by_id.get(mid)
        if not meta:
            return
        card = meta["card"]
        try:
            if not card.winfo_exists():
                return
        except Exception:
            return

        old_aid = self._hover_anim_after.pop(mid, None)
        if old_aid is not None:
            try:
                self.after_cancel(old_aid)
            except Exception:
                pass

        is_sel = (self._selected_card_mid == mid)
        start_bg = meta.get("cur_bg") or meta["base_bg"]
        target_bg = _tk_color(C_BG_CARD_SEL) if is_sel else (meta["hover_bg"] if hovering else meta["base_bg"])
        target_border = _tk_color(C_ACCENT) if is_sel else (meta["hover_border"] if hovering else meta["base_border"])
        play_col = _tk_color(C_ACCENT_SEL if is_sel else (C_ACCENT if hovering else C_BG_SEC))

        if meta.get("is_canvas") and callable(meta.get("set_visual")):
            meta["cur_bg"] = target_bg
            try:
                meta["set_visual"](target_bg, target_border, play_col)
            except Exception:
                pass
            return

        try:
            card.configure(highlightbackground=target_border, highlightcolor=target_border)
            if meta.get("play_btn") and meta["play_btn"].winfo_exists():
                meta["play_btn"].configure(bg=play_col)
        except Exception:
            pass

        if start_bg == target_bg:
            return

        steps = (0.35, 0.7, 1.0)

        def _step(idx=0):
            self._hover_anim_after.pop(mid, None)
            m_now = self._card_widgets_by_id.get(mid)
            if not m_now:
                return
            c_now = m_now["card"]
            try:
                if not c_now.winfo_exists():
                    return
                col = _lerp_hex(start_bg, target_bg, steps[idx])
                m_now["cur_bg"] = col
                c_now.configure(bg=col)
                for w in m_now["bg_widgets"]:
                    w.configure(bg=col)
                if idx + 1 < len(steps):
                    self._hover_anim_after[mid] = self.after(16, lambda i=idx + 1: _step(i))
            except Exception:
                pass

        _step(0)

    def _on_card_enter(self, mid):
        if self._hover_leave_aid is not None:
            try:
                self.after_cancel(self._hover_leave_aid)
            except Exception:
                pass
            self._hover_leave_aid = None
        if self._hover_card_mid == mid:
            return
        prev = self._hover_card_mid
        self._hover_card_mid = mid
        if prev is not None and prev != mid:
            self._animate_card_hover(prev, False)
        self._animate_card_hover(mid, True)

    def _on_card_leave(self, mid):
        if self._hover_leave_aid is not None:
            try:
                self.after_cancel(self._hover_leave_aid)
            except Exception:
                pass

        def _check_out():
            self._hover_leave_aid = None
            meta = self._card_widgets_by_id.get(mid)
            if not meta:
                return
            card = meta["card"]
            try:
                if not card.winfo_exists():
                    return
                px, py = self.winfo_pointerx(), self.winfo_pointery()
                under = self.winfo_containing(px, py)
                w = under
                while w is not None:
                    if w == card:
                        return
                    w = getattr(w, "master", None)
            except Exception:
                pass
            if self._hover_card_mid == mid:
                self._hover_card_mid = None
            self._animate_card_hover(mid, False)

        self._hover_leave_aid = self.after(18, _check_out)

    def _highlight_selected_card(self, new_mid):
        old_mid = self._selected_card_mid
        self._selected_card_mid = new_mid
        for mid, is_sel in ((old_mid, False), (new_mid, True)):
            if mid is None or mid not in self._card_widgets_by_id:
                continue
            meta = self._card_widgets_by_id[mid]
            card = meta["card"]
            try:
                if not card.winfo_exists():
                    continue
                new_bg = _tk_color(C_BG_CARD_SEL) if is_sel else meta["base_bg"]
                new_border = _tk_color(C_ACCENT) if is_sel else meta["base_border"]
                meta["cur_bg"] = new_bg
                if meta.get("is_canvas") and callable(meta.get("set_visual")):
                    play_col = _tk_color(C_ACCENT_SEL if is_sel else C_BG_SEC)
                    meta["set_visual"](new_bg, new_border, play_col)
                else:
                    card.configure(bg=new_bg, highlightbackground=new_border, highlightcolor=new_border)
                    for w in meta["bg_widgets"]:
                        w.configure(bg=new_bg)
            except Exception:
                pass

    def _show_more_matches(self):
        try:
            saved_y = self.matches_scroll._parent_canvas.yview()[0]
        except Exception:
            saved_y = None
        self._match_visible_limit += self._match_page_size
        self._render_match_list(reset_scroll=False, restore_y=saved_y)

    def _render_match_list(self, reset_scroll=True, restore_y=None, skip_if_unchanged=False):
        self._render_job_id += 1
        if self._render_after_id is not None:
            try:
                self.after_cancel(self._render_after_id)
            except Exception:
                pass
            self._render_after_id = None

        q_raw = self.search_var.get().strip()
        q_norm = _norm_text(q_raw)
        q_variants = expand_term_variants(q_raw)
        st_filter = self.current_status_filter
        if st_filter in ("Finita", "Terminate"):
            st_filter = "Tutte"
            self.current_status_filter = "Tutte"
            try:
                self.status_var.set("Tutte")
            except Exception:
                pass
        only_fav_tab = (self.panel_mode_var.get() == "⭐ Squadre & Nazioni") or (st_filter == "⭐ Preferiti")

        source_pool = (self.catalog_matches or self.all_matches) if only_fav_tab else self.all_matches
        now_ms = int(time.time() * 1000)
        live_soon_ms = 15 * 60 * 1000

        filtered = []
        seen_ids = set()
        for m in source_pool:
            # Non mostrare mai partite finite in nessuna vista
            if m.get("is_finished"):
                continue

            if not only_fav_tab:
                if st_filter == "Live":
                    dm_ms = int(m.get("match_date_ms") or 0)
                    starting_within_15m = (not m["is_live"]) and dm_ms > 0 and (0 <= (dm_ms - now_ms) <= live_soon_ms)
                    if not (m["is_live"] or starting_within_15m):
                        continue
                elif st_filter in ("In Attesa", "Programma") and m["is_live"]:
                    continue
                elif st_filter == "Italia" and not is_italian_match(m):
                    continue
                elif st_filter == "Host" and not self._match_has_host_filter(m, self.current_host_filter):
                    continue

            is_fav, fav_reason = self._is_match_favorite(m)
            if only_fav_tab and not is_fav:
                continue

            if q_norm and not self._match_hits_query(m, q_norm, q_variants):
                continue

            filtered.append((m, is_fav, fav_reason))
            seen_ids.add(m["match_id"])

        sort_mode = self.config_data.get("sort_mode", "Importanza")
        if sort_mode == "Importanza":
            filtered.sort(
                key=lambda item: (
                    -compute_match_importance_score(
                        item[0], cached_streams=self._host_detail_cache.get(item[0]["match_id"])
                    ),
                    not item[0]["is_live"],
                    item[0]["match_date_ms"],
                    item[0]["match_id"],
                )
            )
        elif sort_mode == "Orario":
            filtered.sort(key=lambda item: (item[0]["is_finished"], item[0]["match_date_ms"], item[0]["match_id"]))
        elif sort_mode == "Preferiti prima":
            filtered.sort(key=lambda item: (not item[1], not item[0]["is_live"], item[0]["is_finished"], item[0]["match_date_ms"]))
        elif sort_mode == "Campionato":
            filtered.sort(key=lambda item: (item[0]["country_name"], item[0]["league_name"], not item[0]["is_live"], item[0]["match_date_ms"]))
        else:
            filtered.sort(key=lambda item: (not item[0]["is_live"], item[0]["is_finished"], item[0]["match_date_ms"], item[0]["match_id"]))

        extra_hits = []
        if q_norm and len(q_norm) >= 2 and not only_fav_tab and self.catalog_matches:
            for m in self.catalog_matches:
                if m["match_id"] in seen_ids or m.get("is_finished"):
                    continue
                if st_filter == "Italia" and not is_italian_match(m):
                    continue
                if st_filter == "Host" and not self._match_has_host_filter(m, self.current_host_filter):
                    continue
                if self._match_hits_query(m, q_norm, q_variants):
                    is_fav, fav_reason = self._is_match_favorite(m)
                    extra_hits.append((m, is_fav, fav_reason))
                    seen_ids.add(m["match_id"])
                    if len(extra_hits) >= 40:
                        break

        visible_cap = max(self._match_page_size, int(getattr(self, "_match_visible_limit", self._match_page_size)))
        render_cap = None if only_fav_tab else (max(visible_cap, 60) if q_norm else visible_cap)

        cap_slice = filtered[:render_cap] if render_cap is not None else filtered
        render_sig = (
            st_filter,
            self.current_host_filter if st_filter == "Host" else "",
            only_fav_tab,
            q_norm,
            sort_mode,
            self.current_sport_type,
            len(filtered),
            len(extra_hits),
            tuple((m["match_id"], bool(m.get("is_live")), str(m.get("home_score", "")), str(m.get("away_score", "")), str(m.get("minute_str", "")), is_f) for m, is_f, _ in cap_slice),
            tuple((m["match_id"], bool(m.get("is_live")), str(m.get("home_score", "")), str(m.get("away_score", ""))) for m, _, _ in extra_hits),
        )
        if skip_if_unchanged and render_sig == getattr(self, "_last_match_render_sig", None):
            self._unlock_sidebar()
            return

        struct_sig = (
            st_filter,
            self.current_host_filter if st_filter == "Host" else "",
            only_fav_tab,
            q_norm,
            sort_mode,
            self.current_sport_type,
            len(filtered),
            len(extra_hits),
            tuple((m["match_id"], bool(m.get("is_live")), bool(m.get("is_finished")), is_f) for m, is_f, _ in cap_slice),
            tuple((m["match_id"], bool(m.get("is_live")), bool(m.get("is_finished"))) for m, _, _ in extra_hits),
        )
        if (
            skip_if_unchanged
            and struct_sig == getattr(self, "_last_match_struct_sig", None)
            and self._card_widgets_by_id
            and all(m["match_id"] in self._card_widgets_by_id for m, _, _ in cap_slice)
        ):
            self._last_match_render_sig = render_sig
            for m, _, _ in list(cap_slice) + list(extra_hits):
                meta = self._card_widgets_by_id.get(m["match_id"])
                if not meta:
                    continue
                try:
                    if callable(meta.get("update_live")):
                        meta["update_live"](
                            str(m["home_score"]) if (m.get("is_live") or m.get("is_finished")) else "-",
                            str(m["away_score"]) if (m.get("is_live") or m.get("is_finished")) else "-",
                            _format_live_badge_text(m.get("minute_str", "")) if m.get("is_live") else "",
                        )
                    else:
                        if meta.get("hs_lbl") and meta["hs_lbl"].winfo_exists():
                            meta["hs_lbl"].configure(text=str(m["home_score"]) if (m.get("is_live") or m.get("is_finished")) else "-")
                        if meta.get("as_lbl") and meta["as_lbl"].winfo_exists():
                            meta["as_lbl"].configure(text=str(m["away_score"]) if (m.get("is_live") or m.get("is_finished")) else "-")
                        if meta.get("l_pill") and meta["l_pill"].winfo_exists() and m.get("is_live"):
                            meta["l_pill"].configure(text=f" {_format_live_badge_text(m.get('minute_str', ''))} ")
                except Exception:
                    pass
            self._unlock_sidebar()
            return

        self._last_match_render_sig = render_sig
        self._last_match_struct_sig = struct_sig

        if restore_y is None and not reset_scroll:
            try:
                restore_y = self.matches_scroll._parent_canvas.yview()[0]
            except Exception:
                restore_y = 0.0

        self._cancel_all_card_hovers()
        self._hide_host_tooltip()
        self._waiting_timer_labels = []
        self._card_widgets_by_id = {}
        self._selected_card_mid = self.current_match["match_id"] if self.current_match else None

        old_scroll = self.matches_scroll
        if hasattr(self, "_scroll_buf_a") and hasattr(self, "_scroll_buf_b"):
            target_scroll = self._scroll_buf_b if old_scroll is self._scroll_buf_a else self._scroll_buf_a
            self.matches_scroll = target_scroll
        else:
            target_scroll = old_scroll

        for w in self.matches_scroll.winfo_children():
            w.destroy()
        if reset_scroll:
            try:
                c = self.matches_scroll._parent_canvas
                c.yview_moveto(0.0)
                c.configure(scrollregion=(0, 0, max(int(c.winfo_width() or 0), 480), 10))
            except Exception:
                pass

        if self.panel_mode_var.get() == "⭐ Squadre & Nazioni":
            self._render_favorites_banner()

        total_found = len(filtered) + len(extra_hits)
        if self.all_matches or self.catalog_matches:
            self.last_fetch_error = ""

        if not filtered and not extra_hits:
            if self.last_fetch_error and not self.all_matches and not self.catalog_matches:
                self.match_count_lbl.configure(text="⚠ Errore")
                err_box = ctk.CTkFrame(
                    self.matches_scroll, fg_color=C_BG_CARD, corner_radius=10,
                    border_width=1, border_color=C_RED
                )
                err_box.pack(fill="x", padx=14, pady=28)
                ctk.CTkLabel(
                    err_box, text="⚠ Impossibile caricare gli eventi da FCTV33",
                    font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=C_RED
                ).pack(pady=(14, 6), padx=14)
                ctk.CTkLabel(
                    err_box, text=str(self.last_fetch_error)[:260],
                    font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_SUB,
                    justify="center", wraplength=420
                ).pack(pady=(0, 12), padx=14)
                ctk.CTkButton(
                    err_box, text=" Riprova", image=self._icon_refresh, compound="left",
                    width=130, height=32, corner_radius=8,
                    fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER, text_color=C_ON_ACCENT,
                    font=ctk.CTkFont("Segoe UI", 11, "bold"), command=self.refresh_matches
                ).pack(pady=(0, 14))
                self._commit_matches_scroll_swap(old_scroll, reset_top=True)
                self._unlock_sidebar()
                return

            self.match_count_lbl.configure(text="0 eventi")
            avail_all = len(self.all_matches or self.catalog_matches)
            if only_fav_tab and self._catalog_syncing:
                msg = "⏳ Sincronizzazione catalogo multi-sport in corso per i Preferiti..."
            elif q_norm:
                msg = f"Nessuna partita trovata per '{q_raw}' nei tornei Live / In Attesa di oggi."
            elif only_fav_tab:
                msg = (
                    "Nessuna partita trovata per le tue Squadre/Nazioni Preferite al momento.\n"
                    "Aggiungile dal pulsante '★ Preferiti' o clicca la stellina ☆ su qualsiasi partita!"
                )
            elif st_filter != "Tutte" and avail_all > 0:
                msg = (
                    f"Nessun evento in '{st_filter}' al momento.\n"
                    f"Ci sono {avail_all} eventi disponibili nella vista 'Tutte'."
                )
            else:
                msg = "Nessun evento disponibile dal server in questo momento."
            ctk.CTkLabel(
                self.matches_scroll, text=msg,
                font=ctk.CTkFont("Segoe UI", 12), text_color=C_TEXT_DIM, justify="center", wraplength=440
            ).pack(pady=(36, 12), padx=16)
            if not only_fav_tab and st_filter != "Tutte" and avail_all > 0:
                ctk.CTkButton(
                    self.matches_scroll, text=f"📺 Mostra Tutte ({avail_all})", width=190, height=32, corner_radius=8,
                    fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER, text_color=C_ON_ACCENT,
                    font=ctk.CTkFont("Segoe UI", 11, "bold"),
                    command=lambda: (self.status_var.set("Tutte"), self._on_status_filter_changed("Tutte"))
                ).pack(pady=(0, 8))
            if (q_norm or self.current_sport_type != 0) and self.catalog_matches:
                def _reset_all_filters():
                    self.search_var.set("")
                    self.status_var.set("Tutte")
                    self.current_status_filter = "Tutte"
                    self.select_sport(0)
                ctk.CTkButton(
                    self.matches_scroll, text="🧹 Mostra Tutti gli Sport", width=190, height=30, corner_radius=8,
                    fg_color=C_BG_CARD, hover_color=C_BG_CARD_HOVER, text_color=C_TEXT_MAIN,
                    font=ctk.CTkFont("Segoe UI", 11, "bold"), command=_reset_all_filters
                ).pack(pady=(0, 8))
            if not (only_fav_tab and self._catalog_syncing):
                ctk.CTkButton(
                    self.matches_scroll, text=" Aggiorna Lista", image=self._icon_refresh, compound="left",
                    width=150, height=30, corner_radius=8,
                    fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER, text_color=C_ON_ACCENT,
                    font=ctk.CTkFont("Segoe UI", 11, "bold"), command=self.refresh_matches
                ).pack(pady=(0, 20))
            self._commit_matches_scroll_swap(old_scroll, reset_top=True)
            self._unlock_sidebar()
            return

        self.match_count_lbl.configure(text=f"{total_found} eventi")

        fav_nations_set = {_norm_text(n) for n in self.config_data.get("favorite_nations", []) if n.strip()}

        # Costruzione sincrona in singolo pass (zero crescita continua / glitch della scrollbar!)
        rendered = 0
        if filtered:
            rendered = self._render_match_groups(filtered, max_cards=render_cap, fav_nations_set=fav_nations_set)

        remaining = len(filtered) - rendered
        if render_cap is not None and remaining > 0:
            next_step = min(self._match_page_size, remaining)
            ctk.CTkButton(
                self.matches_scroll,
                text=f"Mostra altri {next_step} ({remaining} rimanenti)",
                image=self._icon_chev_down, compound="right",
                height=36, corner_radius=10,
                fg_color=C_BG_CARD, hover_color=C_BG_CARD_HOVER,
                text_color=C_TEXT_MAIN, border_width=1, border_color=C_BORDER,
                font=self._f_ui_11_b, command=self._show_more_matches,
            ).pack(fill="x", padx=8, pady=(10, 12))

        if extra_hits:
            sep = ctk.CTkFrame(self.matches_scroll, fg_color=C_GROUP_HDR, corner_radius=6, height=28, border_width=1, border_color=C_BORDER)
            sep.pack(fill="x", padx=6, pady=(14, 4))
            sep.pack_propagate(False)
            ctk.CTkLabel(
                sep, text=f"🔎 Altri risultati nel catalogo oggi ({len(extra_hits)} in Attesa / Altri Sport)",
                font=self._f_ui_11_b, text_color=C_ACCENT, anchor="w"
            ).pack(side="left", padx=8)
            self._render_match_groups(extra_hits, max_cards=None, fav_nations_set=fav_nations_set)

        self._commit_matches_scroll_swap(old_scroll, reset_top=reset_scroll, restore_y=restore_y)
        self._unlock_sidebar()

    def _commit_matches_scroll_swap(self, old_scroll, reset_top=True, restore_y=None):
        self._stabilize_matches_scroll(reset_top=reset_top, restore_y=restore_y)
        new_scroll = self.matches_scroll
        if old_scroll is not None and new_scroll is not old_scroll:
            try:
                new_scroll.pack(fill="both", expand=True, padx=4, pady=4)
                old_scroll.pack_forget()
                self.after(30, lambda os=old_scroll: self._clear_offscreen_scroll(os))
            except Exception:
                pass

    @staticmethod
    def _clear_offscreen_scroll(scroll_w):
        try:
            if scroll_w.winfo_exists() and not scroll_w.winfo_manager():
                for w in scroll_w.winfo_children():
                    w.destroy()
        except Exception:
            pass

    def _render_favorites_banner(self):
        box = ctk.CTkFrame(self.matches_scroll, fg_color=C_BG_CARD, corner_radius=8, border_width=1, border_color=C_ACCENT)
        box.pack(fill="x", padx=6, pady=(4, 6))

        top = ctk.CTkFrame(box, fg_color="transparent")
        top.pack(fill="x", padx=10, pady=(8, 4))
        ctk.CTkLabel(top, text="⭐ Preferiti (Tutti gli Sport)", font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=C_ACCENT).pack(side="left")
        ctk.CTkButton(
            top, text="⚙ Gestisci Squadre & Nazioni", width=175, height=24, corner_radius=6,
            fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER, text_color=C_ON_ACCENT,
            font=ctk.CTkFont("Segoe UI", 10, "bold"), command=self.open_favorites_manager
        ).pack(side="right")

        teams_txt = ", ".join(self.config_data.get("favorite_teams", [])) or "Nessuna"
        nations_txt = ", ".join(self.config_data.get("favorite_nations", [])) or "Nessuna"
        ctk.CTkLabel(
            box,
            text=f"🛡 Squadre: {teams_txt}\n🏳 Nazioni: {nations_txt}",
            font=ctk.CTkFont("Segoe UI", 10), text_color=C_TEXT_SUB, anchor="w", justify="left", wraplength=460
        ).pack(fill="x", padx=10, pady=(0, 8))

    def _request_country_flag_photo(self, iso2, on_ready=None):
        """Ritorna subito la bandiera nazionale PNG (22x16 arrotondata) da cache RAM/disco o la scarica da FlagCDN."""
        code = str(iso2 or "").strip().lower()
        if not code:
            return None
        cache_key = f"cflag22:{code}"
        cached = self._logo_cache.get(cache_key)
        if cached is not None:
            return cached if cached is not False else None

        disk_p = _badge_disk_path(cache_key)
        if os.path.isfile(disk_p):
            try:
                ph = ImageTk.PhotoImage(Image.open(disk_p).convert("RGBA"))
                self._logo_cache[cache_key] = ph
                return ph
            except Exception:
                pass

        if not hasattr(self, "_logo_waiters"):
            self._logo_waiters = {}
        if on_ready is not None:
            self._logo_waiters.setdefault(cache_key, []).append(on_ready)
        if cache_key in self._logo_loading:
            return None
        self._logo_loading.add(cache_key)

        def _fetch_fl():
            img_pil = None
            try:
                r = requests.get(f"https://flagcdn.com/w40/{code}.png", headers={"User-Agent": USER_AGENT}, timeout=4.5)
                if r.status_code == 200 and r.content and len(r.content) > 60:
                    img_pil = _pil_to_badge_png(r.content, size=(22, 16), is_flag=True)
                    os.makedirs(_BADGE_CACHE_DIR, exist_ok=True)
                    img_pil.save(disk_p, format="PNG", optimize=True)
            except Exception:
                pass

            def _apply():
                self._logo_loading.discard(cache_key)
                cbs = self._logo_waiters.pop(cache_key, [])
                if img_pil is not None:
                    try:
                        ph = ImageTk.PhotoImage(img_pil)
                        self._logo_cache[cache_key] = ph
                        for cb in cbs:
                            try:
                                cb(ph)
                            except Exception:
                                pass
                        return
                    except Exception:
                        pass
                self._logo_cache[cache_key] = False

            if self.app_running:
                self.after(0, _apply)

        try:
            _get_badge_executor().submit(_fetch_fl)
        except Exception:
            self._logo_loading.discard(cache_key)
        return None

    def _request_flag_photo(self, iso2, size=(22, 15), on_ready=None):
        """Carica subito la bandiera dal pack locale logos/flags/_by_code o da FlagCDN in background."""
        code = str(iso2 or "").strip().lower()
        if not code:
            return None
        cache_key = f"flag:{code}:{size[0]}x{size[1]}"
        cached = self._logo_cache.get(cache_key)
        if cached is not None:
            return cached if cached is not False else None

        # 1) Pack locale logos/flags/_by_code/<code>.png (istantaneo, zero rete)
        local_p = _local_pack_lookup("flags", code)
        if local_p:
            try:
                with open(local_p, "rb") as f:
                    im = _pil_to_badge_png(f.read(), size=size, is_flag=True)
                ph = ImageTk.PhotoImage(im)
                self._logo_cache[cache_key] = ph
                return ph
            except Exception:
                pass

        # 2) Cache disco .sports_cache/badges
        disk_p = _badge_disk_path(cache_key)
        if os.path.isfile(disk_p):
            try:
                im = Image.open(disk_p).convert("RGBA")
                ph = ImageTk.PhotoImage(im)
                self._logo_cache[cache_key] = ph
                return ph
            except Exception:
                pass

        if not hasattr(self, "_logo_waiters"):
            self._logo_waiters = {}
        if on_ready is not None:
            self._logo_waiters.setdefault(cache_key, []).append(on_ready)
        if cache_key in self._logo_loading:
            return None
        self._logo_loading.add(cache_key)

        def _fetch_flag():
            img_pil = None
            try:
                r = requests.get(f"https://flagcdn.com/w80/{code}.png", headers={"User-Agent": USER_AGENT}, timeout=4.5)
                if r.status_code == 200 and r.content and len(r.content) > 100:
                    img_pil = _pil_to_badge_png(r.content, size=size, is_flag=True)
                    try:
                        os.makedirs(_BADGE_CACHE_DIR, exist_ok=True)
                        img_pil.save(disk_p, format="PNG", optimize=True)
                    except Exception:
                        pass
            except Exception:
                pass

            def _apply():
                self._logo_loading.discard(cache_key)
                cbs = self._logo_waiters.pop(cache_key, [])
                if img_pil is not None:
                    try:
                        ph = ImageTk.PhotoImage(img_pil)
                        self._logo_cache[cache_key] = ph
                        for cb in cbs:
                            try:
                                cb(ph)
                            except Exception:
                                pass
                        return
                    except Exception:
                        pass
                self._logo_cache[cache_key] = False

            if self.app_running:
                self.after(0, _apply)

        try:
            _get_badge_executor().submit(_fetch_flag)
        except Exception:
            self._logo_loading.discard(cache_key)
        return None

    def _request_badge_photo(self, team_dict, sport_name="", on_ready=None, size=(36, 36), sync_local_decode=True):
        """Ritorna subito PhotoImage da cache RAM o pack locale (solo lookup O(1) sul main thread, mai difflib bloccante!)."""
        if not isinstance(team_dict, dict):
            return None
        t_name = str(team_dict.get("name") or "").strip()
        all_names = [n for n in (team_dict.get("all_names") or []) if n]
        # Preferisci il nome in caratteri latini per le ricerche ESPN / TheSportsDB
        search_name = t_name
        if not re.search(r"[A-Za-z]{2,}", search_name):
            for cand in all_names:
                if re.search(r"[A-Za-z]{2,}", str(cand)):
                    search_name = str(cand).strip()
                    break
        c_names = [team_dict.get("country", "")] + list(team_dict.get("country_all_names") or [])
        s_low = str(sport_name or "").lower()
        is_individual = any(k in s_low for k in ("tennis", "box", "mma", "ufc", "golf", "dart", "snooker", "f1", "moto", "cicl", "ping", "table"))
        iso2 = _resolve_country_iso2(c_names)
        sz_tag = "" if tuple(size) == (36, 36) else f":{size[0]}x{size[1]}"
        cache_key = f"v4:{'ath:' + search_name.lower() if is_individual else sport_name.lower() + ':' + search_name.lower()}{sz_tag}"
        if not search_name and not iso2:
            return None

        cached = self._logo_cache.get(cache_key)
        if cached is not None:
            return cached if cached is not False else None

        cand_names = [t_name, search_name] + all_names

        # 0) Controllo istantaneo O(1) (allow_fuzzy=False -> ZERO difflib sul main thread!)
        if sync_local_decode:
            local_p = _local_pack_lookup(
                "athletes" if is_individual else "teams",
                *cand_names,
                sport_name=sport_name,
                allow_fuzzy=False,
            )
            if not local_p and not is_individual:
                local_p = _local_pack_lookup("athletes", *cand_names, allow_fuzzy=False)
            if local_p:
                try:
                    with open(local_p, "rb") as f:
                        im = _pil_to_badge_png(f.read(), size=size, is_flag=False)
                    ph = ImageTk.PhotoImage(im)
                    self._logo_cache[cache_key] = ph
                    return ph
                except Exception:
                    pass

        disk_p = _badge_disk_path(cache_key)
        if sync_local_decode and os.path.isfile(disk_p):
            try:
                im = Image.open(disk_p).convert("RGBA")
                ph = ImageTk.PhotoImage(im)
                self._logo_cache[cache_key] = ph
                return ph
            except Exception:
                pass

        if not hasattr(self, "_logo_waiters"):
            self._logo_waiters = {}
        if on_ready is not None:
            self._logo_waiters.setdefault(cache_key, []).append(on_ready)
        if cache_key in self._logo_loading:
            return None
        self._logo_loading.add(cache_key)

        def _fetch():
            img_pil = None

            # 0A) Controllo pack locale (esatto + fuzzy) e cache disco in background (zero blocco UI!)
            try:
                local_bg = _local_pack_lookup(
                    "athletes" if is_individual else "teams",
                    *cand_names,
                    sport_name=sport_name,
                    allow_fuzzy=True,
                )
                if not local_bg and not is_individual:
                    local_bg = _local_pack_lookup("athletes", *cand_names, allow_fuzzy=True)
                if local_bg:
                    with open(local_bg, "rb") as f:
                        img_pil = _pil_to_badge_png(f.read(), size=size, is_flag=False)
            except Exception:
                img_pil = None

            if img_pil is None and os.path.isfile(disk_p):
                try:
                    img_pil = Image.open(disk_p).convert("RGBA")
                except Exception:
                    img_pil = None

            sess = None
            if img_pil is None:
                sess = requests.Session()
                sess.headers.update({"User-Agent": USER_AGENT})

            # 1) Se atleta individuale con nazione nota -> bandiera diretta FlagCDN
            if img_pil is None and is_individual and iso2:
                try:
                    r = sess.get(f"https://flagcdn.com/w80/{iso2}.png", timeout=4.5)
                    if r.status_code == 200 and r.content and len(r.content) > 100:
                        img_pil = _pil_to_badge_png(r.content, size=(34, 24), is_flag=True)
                except Exception:
                    pass

            # 2) ESPN Search API (type=player per atleti -> flag, type=team per squadre -> logo)
            if img_pil is None and search_name:
                try:
                    if is_individual:
                        r = sess.get(
                            "https://site.api.espn.com/apis/common/v3/search",
                            params={"query": search_name, "limit": 2, "type": "player"},
                            timeout=4.5,
                        )
                        if r.status_code == 200:
                            for it in (r.json() or {}).get("items") or []:
                                fl = it.get("flag") or {}
                                href = str(fl.get("href") or "").strip()
                                if href:
                                    r2 = sess.get(href, timeout=4.5)
                                    if r2.status_code == 200 and r2.content and len(r2.content) > 100:
                                        img_pil = _pil_to_badge_png(r2.content, size=(34, 24), is_flag=True)
                                        break
                    else:
                        r = sess.get(
                            "https://site.api.espn.com/apis/common/v3/search",
                            params={"query": search_name, "limit": 3, "type": "team"},
                            timeout=4.5,
                        )
                        if r.status_code == 200:
                            for it in (r.json() or {}).get("items") or []:
                                logos = it.get("logos") or []
                                href = str((logos[0] or {}).get("href") or "").strip() if logos else ""
                                if href:
                                    r2 = sess.get(href, timeout=4.5)
                                    if r2.status_code == 200 and r2.content and len(r2.content) > 100:
                                        img_pil = _pil_to_badge_png(r2.content, size=size, is_flag=False)
                                        break
                except Exception:
                    pass

            # 3) Fallback TheSportsDB (key 123 pubblica): player per atleti (nazionalita' -> FlagCDN), team per squadre
            if img_pil is None and search_name:
                try:
                    if is_individual:
                        r = sess.get(
                            "https://www.thesportsdb.com/api/v1/json/123/searchplayers.php",
                            params={"p": search_name},
                            timeout=4.5,
                        )
                        if r.status_code == 200:
                            plrs = (r.json() or {}).get("player") or []
                            if plrs:
                                nat = str(plrs[0].get("strNationality") or "").strip()
                                nat_iso = _resolve_country_iso2([nat])
                                if nat_iso:
                                    r2 = sess.get(f"https://flagcdn.com/w80/{nat_iso}.png", timeout=4.5)
                                    if r2.status_code == 200 and r2.content and len(r2.content) > 100:
                                        img_pil = _pil_to_badge_png(r2.content, size=(34, 24), is_flag=True)
                    else:
                        r = sess.get(
                            "https://www.thesportsdb.com/api/v1/json/123/searchteams.php",
                            params={"t": search_name},
                            timeout=4.5,
                        )
                        if r.status_code == 200:
                            teams = (r.json() or {}).get("teams") or []
                            if teams:
                                b_url = teams[0].get("strBadge") or teams[0].get("strTeamBadge") or ""
                                if b_url:
                                    r2 = sess.get(f"{b_url}/tiny", timeout=4.5)
                                    if r2.status_code != 200 or not r2.content:
                                        r2 = sess.get(b_url, timeout=4.5)
                                    if r2.status_code == 200 and r2.content and len(r2.content) > 100:
                                        img_pil = _pil_to_badge_png(r2.content, size=size, is_flag=False)
                except Exception:
                    pass

            # 4) Fallback finale bandiera nazionale se la squadra è una nazionale
            if img_pil is None and iso2:
                try:
                    r = sess.get(f"https://flagcdn.com/w80/{iso2}.png", timeout=4.5)
                    if r.status_code == 200 and r.content and len(r.content) > 100:
                        img_pil = _pil_to_badge_png(r.content, size=(34, 24), is_flag=True)
                except Exception:
                    pass

            if img_pil is not None:
                try:
                    os.makedirs(_BADGE_CACHE_DIR, exist_ok=True)
                    img_pil.save(disk_p, format="PNG", optimize=True)
                except Exception:
                    pass

            def _apply():
                self._logo_loading.discard(cache_key)
                cbs = self._logo_waiters.pop(cache_key, [])
                if img_pil is not None:
                    try:
                        ph = ImageTk.PhotoImage(img_pil)
                        self._logo_cache[cache_key] = ph
                        for cb in cbs:
                            try:
                                cb(ph)
                            except Exception:
                                pass
                        return
                    except Exception:
                        pass
                self._logo_cache[cache_key] = False

            if self.app_running:
                self.after(0, _apply)

        try:
            _get_badge_executor().submit(_fetch)
        except Exception:
            self._logo_loading.discard(cache_key)
        return None

    def _create_match_card(self, m, is_fav, fav_reason):
        """Pixel-faithful VALZN 1-Canvas Match Card (1 Win32 HWND, zero scroll artifacts)."""
        mid = m["match_id"]
        is_selected = bool(self.current_match and self.current_match["match_id"] == mid)
        is_live = bool(m.get("is_live"))
        is_fin = bool(m.get("is_finished"))
        is_wait = (not is_live) and (not is_fin)

        base_bg = _tk_color(C_BG_CARD)
        card_bg = _tk_color(C_BG_CARD_SEL) if is_selected else base_bg
        hover_bg = _tk_color(C_BG_CARD_HOVER)

        live_dot_col = _tk_color(C_LIVE)
        acc_col = _tk_color(C_ACCENT)
        acc_hov = _tk_color(C_ACCENT_HOVER)
        dim_col = _tk_color(C_TEXT_DIM)
        main_col = _tk_color(C_TEXT_MAIN)
        sub_col = _tk_color(C_TEXT_SUB)
        elev2 = _tk_color(C_BG_SEC)
        on_acc = _tk_color(C_ON_ACCENT)
        root_bg = _tk_color(C_BG_ROOT)

        border_col = acc_col if is_selected else _tk_color(C_BORDER)
        hover_border = _tk_color(C_BORDER_HOVER)
        play_bg_init = acc_col if (is_live or is_selected) else base_bg

        ff = get_font_family()
        f_live = _get_canvas_tkfont(ff, 11, "bold")
        f_time = _get_canvas_tkfont(ff, 15, "bold")
        f_time_sm = _get_canvas_tkfont(ff, 11, "normal")
        f_league = _get_canvas_tkfont(ff, 13, "normal")
        f_league_sm = _get_canvas_tkfont(ff, 11, "normal")
        f_team = _get_canvas_tkfont(ff, 15, "bold")
        f_vs = _get_canvas_tkfont(ff, 13, "bold")
        f_chip = _get_canvas_tkfont(ff, 11, "bold")
        f_cta = _get_canvas_tkfont(ff, 13, "bold")

        card_h = 76
        cnv = tk.Canvas(
            self.matches_scroll,
            height=card_h,
            bg=root_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        cnv.pack(fill="x", padx=36, pady=5)

        sport_icon = str(m.get("sport_icon") or "🏆")
        sport_name = str(m.get("sport_name") or "Sport")
        league_name = str(m.get("league_name") or m.get("country_name") or "").strip()
        home_name = str((m.get("home") or {}).get("name") or m.get("event_title") or "").strip()
        away_name = str((m.get("away") or {}).get("name") or "").strip()
        score_h = str(m["home_score"]) if (is_live or is_fin) else ""
        score_a = str(m["away_score"]) if (is_live or is_fin) else ""
        live_badge_txt = _format_live_badge_text(m.get("minute_str", "")) if is_live else ""
        has_timer = bool(is_wait and int(m.get("match_date_ms") or 0) > 0)
        timer_txt = f"⏱ {m['time_str']}" if is_wait else m["time_str"]

        # Indicatore laterale discreto (Streaming Pro: nessun rettangolone rosso/verde)
        if is_live:
            accent_bar_col = "#22C55E"
        elif is_selected:
            accent_bar_col = acc_col
        else:
            accent_bar_col = _tk_color(C_BORDER)

        def _rrect_pts(x0, y0, x1, y1, r):
            r = max(2, min(r, int((x1 - x0) // 2), int((y1 - y0) // 2)))
            return (
                x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
                x1, y1 - r, x1, y1, x1 - r, y1,
                x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
            )

        def _create_rrect(x0, y0, x1, y1, r=10, **kw):
            return cnv.create_polygon(*_rrect_pts(x0, y0, x1, y1, r), smooth=True, splinesteps=20, **kw)

        def _initials(name):
            parts = [p for p in str(name or "").split() if p]
            if not parts:
                return "?"
            if len(parts) == 1:
                return parts[0][:2].upper()
            return (parts[0][0] + parts[-1][0]).upper()

        st = {
            "w": 0,
            "bg": card_bg,
            "border": border_col,
            "play_bg": play_bg_init,
            "score_h": score_h,
            "score_a": score_a,
            "live_badge": live_badge_txt,
            "timer_txt": timer_txt,
            "cta_rect": (0, 0, 0, 0),
            "dots_rect": (0, 0, 0, 0),
            "id_bg": None,
            "id_cta_bg": None,
            "id_vs_txt": None,
            "id_live_txt": None,
            "id_timer": None,
            "home_ph": None,
            "away_ph": None,
            "home_flag_ph": None,
            "away_flag_ph": None,
            "sport_big_ph": _get_sport_tk_photo(m.get("sport_type"), sport_name, size=(72, 72)),
            "sport_sm_ph": _get_sport_tk_photo(m.get("sport_type"), sport_name, size=(18, 18)),
        }
        cnv._sport_big_ref = st["sport_big_ph"]
        cnv._sport_sm_ref = st["sport_sm_ph"]

        def _on_home_ph(ph):
            st["home_ph"] = ph
            cnv._home_ph_ref = ph
            if cnv.winfo_exists() and st["w"] > 260:
                _draw(st["w"])

        def _on_away_ph(ph):
            st["away_ph"] = ph
            cnv._away_ph_ref = ph
            if cnv.winfo_exists() and st["w"] > 260:
                _draw(st["w"])

        def _on_hflag_ph(ph):
            st["home_flag_ph"] = ph
            cnv._hflag_ph_ref = ph
            if cnv.winfo_exists() and st["w"] > 260:
                _draw(st["w"])

        def _on_aflag_ph(ph):
            st["away_flag_ph"] = ph
            cnv._aflag_ph_ref = ph
            if cnv.winfo_exists() and st["w"] > 260:
                _draw(st["w"])

        st["home_ph"] = self._request_badge_photo(m.get("home"), sport_name=sport_name, on_ready=_on_home_ph, sync_local_decode=False)
        cnv._home_ph_ref = st["home_ph"]
        if away_name:
            st["away_ph"] = self._request_badge_photo(m.get("away"), sport_name=sport_name, on_ready=_on_away_ph, sync_local_decode=False)
            cnv._away_ph_ref = st["away_ph"]

        # Bandiera 32x22 sempre presente per entrambe le squadre:
        # 1) Nazionale -> bandiera del Paese (dal nome squadra / country)
        # 2) Club -> bandiera del Paese del club o del campionato nazionale
        # 3) Fallback -> bandiera ONU/Internazionale ("un") così nessuna squadra resta senza bandiera
        h_dict = m.get("home") or {}
        a_dict = m.get("away") or {}
        h_nat = _local_pack_athlete_nationality(home_name, *(h_dict.get("all_names") or []))
        a_nat = _local_pack_athlete_nationality(away_name, *(a_dict.get("all_names") or [])) if away_name else ""
        league_iso = _resolve_country_iso2(
            [m.get("country_name", ""), league_name] + list(m.get("country_all_names") or [])
        )

        h_iso = _resolve_country_iso2(
            [home_name, h_dict.get("country", ""), h_nat]
            + list(h_dict.get("all_names") or [])
            + list(h_dict.get("country_all_names") or [])
        ) or league_iso or "un"

        st["home_flag_ph"] = self._request_flag_photo(h_iso, size=(32, 22), on_ready=_on_hflag_ph)
        cnv._hflag_ph_ref = st["home_flag_ph"]

        if away_name:
            a_iso = _resolve_country_iso2(
                [away_name, a_dict.get("country", ""), a_nat]
                + list(a_dict.get("all_names") or [])
                + list(a_dict.get("country_all_names") or [])
            ) or league_iso or "un"
            st["away_flag_ph"] = self._request_flag_photo(a_iso, size=(32, 22), on_ready=_on_aflag_ph)
            cnv._aflag_ph_ref = st["away_flag_ph"]

        def _draw(w):
            if w <= 260:
                return
            cnv.delete("all")
            h = card_h
            mid_y = h // 2

            # 1. Card arrotondata pulita (Streaming Pro)
            st["id_bg"] = _create_rrect(1, 1, w - 2, h - 2, r=14, fill=st["bg"], outline=st["border"], width=1)

            # 2. Barra verticale discreta stato (3px arrotondata)
            _create_rrect(8, 16, 12, h - 16, r=2, fill=accent_bar_col, outline="")

            # 3. Colonna sinistra: stato LIVE/orario + competizione (compatta e pulita)
            ix = 24
            info_w = 196
            if is_live:
                l_txt = st["live_badge"] or "LIVE"
                lw = max(58, f_live.measure(l_txt) + 28)
                _create_rrect(ix, 16, ix + lw, 38, r=10, fill=_tk_color(C_LIVE_BG), outline="#22C55E", width=1)
                cnv.create_oval(ix + 8, 23, ix + 15, 30, fill="#22C55E", outline="")
                st["id_live_txt"] = cnv.create_text(ix + 20, 27, text=l_txt, font=f_live, fill="#4ADE80", anchor="w")
                if m.get("time_str"):
                    cnv.create_text(ix + lw + 8, 27, text=m["time_str"], font=f_league_sm, fill=dim_col, anchor="w")
            else:
                cnv.create_text(ix, 26, text=m["time_str"], font=f_time, fill=main_col, anchor="w")
                tw_time = f_time.measure(m["time_str"])
                if is_wait and st["timer_txt"]:
                    st["id_timer"] = cnv.create_text(
                        ix + tw_time + 8, 27, text=st["timer_txt"],
                        font=f_time_sm, fill=dim_col, anchor="w",
                    )

            # Riga inferiore sinistra: icona sport 15x15 + competizione
            lg_x = ix
            if st["sport_sm_ph"] is not None:
                cnv.create_image(ix + 8, 56, image=st["sport_sm_ph"], anchor="center")
                lg_x = ix + 22
            cnv.create_text(
                lg_x, 56,
                text=_truncate_text_tk(f_league, league_name or sport_name, info_w - (lg_x - ix)),
                font=f_league, fill=sub_col, anchor="w",
            )

            # 4. Controlli Destri (da destra verso sinistra): ⋯, CTA arrotondato, Host pill
            _pre_rctrl = set(cnv.find_all())
            rx = w - 14

            # Menu preferiti (icona star / caret Phosphor, mai emoji)
            dx0, dx1 = rx - 28, rx
            dy0, dy1 = mid_y - 14, mid_y + 14
            st["dots_rect"] = (dx0, dy0, dx1, dy1)
            star_ic = get_ui_icon_tk("star-fill" if is_fav else "star", TOK_ACCENT if is_fav else dim_col, 16)
            if star_ic is not None:
                cnv._star_ref = star_ic
                cnv.create_image((dx0 + dx1) // 2, mid_y, image=star_ic, anchor="center")
            rx = dx0 - 8

            # Pulsante CTA arrotondato (108 x 38, r=10, stile VAZN)
            cta_w = 108
            cx0, cx1 = rx - cta_w, rx
            cy0, cy1 = mid_y - 19, mid_y + 19
            st["cta_rect"] = (cx0, cy0, cx1, cy1)
            reminded = mid in getattr(self, "_reminded_match_ids", set())
            if is_live or not is_wait:
                st["id_cta_bg"] = _create_rrect(cx0, cy0, cx1, cy1, r=10, fill=acc_col, outline=acc_hov, width=1)
                p_ic = get_ui_icon_tk("play", "#FFFFFF", 15)
                if p_ic is not None:
                    cnv._cta_ic_ref = p_ic
                    cnv.create_image(cx0 + 20, mid_y, image=p_ic, anchor="center")
                cnv.create_text(cx0 + 34, mid_y, text="Guarda", font=f_cta, fill=on_acc, anchor="w")
            elif reminded:
                st["id_cta_bg"] = _create_rrect(cx0, cy0, cx1, cy1, r=10, fill=hover_bg, outline=border_col, width=1)
                b_ic = get_ui_icon_tk("bell-fill", TOK_ACCENT_SOFT, 15)
                if b_ic is not None:
                    cnv._cta_ic_ref = b_ic
                    cnv.create_image(cx0 + 16, mid_y, image=b_ic, anchor="center")
                cnv.create_text(cx0 + 30, mid_y, text="Avvisato", font=f_cta, fill=TOK_ACCENT_SOFT, anchor="w")
            else:
                st["id_cta_bg"] = _create_rrect(cx0, cy0, cx1, cy1, r=10, fill=acc_col, outline="", width=0)
                b_ic = get_ui_icon_tk("bell-simple", "#FFFFFF", 15)
                if b_ic is not None:
                    cnv._cta_ic_ref = b_ic
                    cnv.create_image(cx0 + 20, mid_y, image=b_ic, anchor="center")
                cnv.create_text(cx0 + 36, mid_y, text="Avvisa", font=f_cta, fill=on_acc, anchor="w")
            rx = cx0 - 10

            # Pillola Host arrotondata
            cached_streams = self._host_detail_cache.get(mid)
            if cached_streams is not None:
                sc = len(cached_streams)
            else:
                sc = len(m.get("streams") or [])
            has_any_host = sc > 0 or bool(m.get("has_stream"))
            host_txt = f"{sc} host" if sc > 0 else ("Host disp." if has_any_host else "0 host")
            host_w = max(58, f_chip.measure(host_txt) + 18)
            hx0, hx1 = rx - host_w, rx
            _create_rrect(
                hx0, mid_y - 13, hx1, mid_y + 13, r=10,
                fill=_tk_color(C_LIVE_BG) if has_any_host else elev2,
                outline="",
            )
            cnv.create_text(
                (hx0 + hx1) // 2, mid_y,
                text=host_txt,
                font=f_chip,
                fill="#4ADE80" if has_any_host else dim_col,
                anchor="center",
            )
            right_lim = hx0 - 16
            for _it in cnv.find_all():
                if _it not in _pre_rctrl:
                    cnv.addtag_withtag("rctrl", _it)

            # 5. Matchup Centrale: Nome Casa + Logo Squadra Casa (36x36)  [Punteggio / VS]  Logo Squadra Ospite (36x36) + Nome Ospite
            _pre_cctrl = set(cnv.find_all())
            left_lim = ix + info_w + 14
            center_x = (left_lim + right_lim) // 2
            if away_name:
                vs_lbl = f"{st['score_h']} - {st['score_a']}" if (is_live or is_fin) else "VS"
                vs_w = max(52, f_vs.measure(vs_lbl) + 22)
                _create_rrect(
                    center_x - vs_w // 2, mid_y - 15,
                    center_x + vs_w // 2, mid_y + 15,
                    r=9,
                    fill=elev2,
                    outline="#22C55E" if is_live else border_col,
                    width=1,
                )
                st["id_vs_txt"] = cnv.create_text(
                    center_x, mid_y, text=vs_lbl, font=f_vs,
                    fill=main_col if is_live else dim_col, anchor="center",
                )

                # Casa: Logo squadra PNG prioritario, fallback tessera blu #1FA2F3 (mai cerchi vuoti)
                miss_sh = get_missing_crest_tk()
                cnv._miss_sh_ref = miss_sh
                hb_cx = center_x - vs_w // 2 - 28
                cnv.create_image(hb_cx, mid_y, image=st["home_ph"] or st["home_flag_ph"] or miss_sh, anchor="center")
                avail_l = max(50, (hb_cx - 26) - left_lim)
                h_disp = _truncate_text_tk(f_team, home_name, avail_l)
                cnv.create_text(
                    hb_cx - 26, mid_y,
                    text=h_disp,
                    font=f_team, fill=main_col, anchor="e",
                )

                # Ospite: Logo squadra PNG prioritario, fallback tessera blu #1FA2F3 (mai cerchi vuoti)
                ab_cx = center_x + vs_w // 2 + 28
                cnv.create_image(ab_cx, mid_y, image=st["away_ph"] or st["away_flag_ph"] or miss_sh, anchor="center")
                avail_r = max(50, right_lim - (ab_cx + 26))
                a_disp = _truncate_text_tk(f_team, away_name, avail_r)
                cnv.create_text(
                    ab_cx + 26, mid_y,
                    text=a_disp,
                    font=f_team, fill=main_col, anchor="w",
                )
            else:
                avail_e = max(80, right_lim - left_lim - 52)
                e_disp = _truncate_text_tk(f_team, home_name, avail_e)
                tw_e = f_team.measure(e_disp)
                ev_img = st["home_ph"] or st["home_flag_ph"]
                if ev_img is not None:
                    cnv.create_image(center_x - tw_e // 2 - 24, mid_y, image=ev_img, anchor="center")
                cnv.create_text(
                    center_x + (12 if ev_img is not None else 0), mid_y,
                    text=e_disp,
                    font=f_team, fill=main_col, anchor="center",
                )
            for _it in cnv.find_all():
                if _it not in _pre_cctrl:
                    cnv.addtag_withtag("cctrl", _it)

        def _set_visual(new_bg, new_border, new_play_bg):
            st["bg"] = new_bg
            st["border"] = new_border
            st["play_bg"] = new_play_bg
            if not cnv.winfo_exists():
                return
            if st["id_bg"] is not None:
                cnv.itemconfigure(st["id_bg"], fill=new_bg, outline=new_border)

        def _update_live(sh, sa, lbadge):
            st["score_h"] = sh
            st["score_a"] = sa
            if lbadge:
                st["live_badge"] = lbadge
                if cnv.winfo_exists() and st.get("id_live_txt") is not None:
                    cnv.itemconfigure(st["id_live_txt"], text=lbadge)
            if cnv.winfo_exists() and st["id_vs_txt"] is not None and (is_live or is_fin):
                cnv.itemconfigure(st["id_vs_txt"], text=f"{sh} - {sa}")

        def _update_timer(txt):
            if not cnv.winfo_exists():
                return False
            st["timer_txt"] = txt
            if st["id_timer"] is not None:
                cnv.itemconfigure(st["id_timer"], text=txt)
            return True

        if has_timer:
            self._waiting_timer_labels.append((_update_timer, int(m["match_date_ms"])))

        def _in_rect(x, y, rect):
            x0, y0, x1, y1 = rect
            return x0 <= x <= x1 and y0 <= y <= y1

        def _on_cfg(e):
            nw = int(e.width or 0)
            if nw > 260 and nw != st["w"]:
                if getattr(self, "_sidebar_animating", False) and st["w"] > 260 and st["id_bg"] is not None:
                    dx = nw - st["w"]
                    try:
                        cnv.coords(st["id_bg"], *_rrect_pts(1, 1, nw - 2, card_h - 2, 14))
                        cnv.move("rctrl", dx, 0)
                        acc = st.get("cctrl_acc", 0.0) + dx * 0.5
                        step_c = int(round(acc))
                        st["cctrl_acc"] = acc - step_c
                        if step_c:
                            cnv.move("cctrl", step_c, 0)
                        x0, y0, x1, y1 = st["dots_rect"]
                        st["dots_rect"] = (x0 + dx, y0, x1 + dx, y1)
                        cx0, cy0, cx1, cy1 = st["cta_rect"]
                        st["cta_rect"] = (cx0 + dx, cy0, cx1 + dx, cy1)
                        st["w"] = nw
                        return
                    except Exception:
                        pass
                st["w"] = nw
                st["cctrl_acc"] = 0.0
                _draw(nw)

        def _on_click(e):
            if _in_rect(e.x, e.y, st["dots_rect"]):
                self.toggle_favorite_match_or_team(m)
            elif is_wait and _in_rect(e.x, e.y, st["cta_rect"]):
                self._toggle_match_reminder(m)
                _draw(st["w"])
            else:
                self.select_and_play_match(m)

        cnv.bind("<Configure>", _on_cfg, add="+")
        cnv.bind("<Enter>", lambda _e, cid=mid: self._on_card_enter(cid), add="+")
        cnv.bind("<Leave>", lambda _e, cid=mid: self._on_card_leave(cid), add="+")
        cnv.bind("<Button-1>", _on_click, add="+")

        self._card_widgets_by_id[mid] = {
            "card": cnv,
            "is_canvas": True,
            "set_visual": _set_visual,
            "redraw": lambda: _draw(st["w"]) if (cnv.winfo_exists() and st["w"] > 260) else None,
            "update_host_pill": None,
            "update_live": _update_live,
            "play_btn": None,
            "host_pill": None,
            "l_pill": None,
            "hs_lbl": None,
            "as_lbl": None,
            "bg_widgets": (),
            "base_bg": base_bg,
            "cur_bg": card_bg,
            "hover_bg": hover_bg,
            "base_border": border_col,
            "hover_border": hover_border,
        }

    # =================================================================
    # GESTIONE SQUADRE & NAZIONI PREFERITE (TUTTI GLI SPORT)
    # =================================================================
    def _toggle_config_fav_item(self, cfg_key, val_name):
        clean = (val_name or "").strip()
        if not clean:
            return False
        cur = list(self.config_data.get(cfg_key, []))
        norm_target = _norm_text(clean)
        exists = any(_norm_text(x) == norm_target for x in cur)
        if exists:
            cur = [x for x in cur if _norm_text(x) != norm_target]
            added = False
        else:
            cur.append(clean)
            added = True
        self.config_data[cfg_key] = cur
        self.save_config()
        if added:
            if not self.catalog_matches:
                self._sync_catalog_async(force=True, silent=False)
            elif (time.time() - self._catalog_synced_ts) > 60:
                self._sync_catalog_async(silent=True)
        self._render_match_list()
        return added

    def toggle_favorite_nation(self, nation_name):
        self._toggle_config_fav_item("favorite_nations", nation_name)

    def toggle_favorite_match_or_team(self, m):
        h_name = (m.get("home") or {}).get("name", "").strip()
        a_name = (m.get("away") or {}).get("name", "").strip()
        country = (m.get("country_name") or "").strip()
        mid = m["match_id"]

        fav_teams_norm = {_norm_text(t) for t in self.config_data.get("favorite_teams", []) if t.strip()}
        fav_nations_norm = {_norm_text(n) for n in self.config_data.get("favorite_nations", []) if n.strip()}
        fav_mids = list(self.config_data.get("favorite_match_ids", []))

        def _toggle_match_id():
            mids = list(self.config_data.get("favorite_match_ids", []))
            if mid in mids:
                mids.remove(mid)
            else:
                mids.append(mid)
            self.config_data["favorite_match_ids"] = mids
            self.save_config()
            self._render_match_list()

        menu = tk.Menu(
            self, tearoff=0,
            bg=_tk_color(C_BG_CARD), fg=_tk_color(C_TEXT_MAIN),
            activebackground=C_ACCENT, activeforeground=C_ON_ACCENT,
            font=("Segoe UI", 10, "bold"), bd=1, relief="flat",
        )
        added_any = False
        if h_name:
            mark = "✓ " if _norm_text(h_name) in fav_teams_norm else "☆ "
            menu.add_command(
                label=f"{mark}Squadra Casa: {h_name}",
                command=lambda n=h_name: self._toggle_config_fav_item("favorite_teams", n),
            )
            added_any = True
        if a_name and _norm_text(a_name) != _norm_text(h_name):
            mark = "✓ " if _norm_text(a_name) in fav_teams_norm else "☆ "
            menu.add_command(
                label=f"{mark}Squadra Ospite: {a_name}",
                command=lambda n=a_name: self._toggle_config_fav_item("favorite_teams", n),
            )
            added_any = True

        generic_regions = {
            "internazionale", "international", "world", "europe", "europa",
            "north america", "nord america", "south america", "sud america",
            "asia", "africa", "oceania",
        }
        c_norm = _norm_text(country)
        if country and c_norm not in generic_regions:
            mark = "✓ " if c_norm in fav_nations_norm else "☆ "
            menu.add_command(
                label=f"{mark}Nazione / Campionato: {country}",
                command=lambda n=country: self._toggle_config_fav_item("favorite_nations", n),
            )
            added_any = True
        else:
            for nm in (h_name, a_name):
                if nm:
                    mark = "✓ " if _norm_text(nm) in fav_nations_norm else "☆ "
                    menu.add_command(
                        label=f"{mark}Nazione: {nm}",
                        command=lambda n=nm: self._toggle_config_fav_item("favorite_nations", n),
                    )
                    added_any = True

        if added_any:
            menu.add_separator()
        mark_m = "✓ " if mid in fav_mids else "☆ "
        menu.add_command(label=f"{mark_m}Solo questa partita", command=_toggle_match_id)

        try:
            menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        except Exception:
            _toggle_match_id()

    def open_favorites_manager(self):
        dlg = ctk.CTkToplevel(self)
        dlg.title("VAZN — Gestione Squadre & Nazioni Preferite (Tutti gli Sport)")
        dlg.geometry("580x540")
        dlg.configure(fg_color=C_BG_SIDEBAR)
        dlg.transient(self)
        dlg.after(80, dlg.lift)

        ctk.CTkLabel(
            dlg, text="⭐ Squadre & Nazioni Preferite (Multi-Sport)",
            font=ctk.CTkFont("Segoe UI", 16, "bold"), text_color=C_ACCENT
        ).pack(pady=(14, 4))
        ctk.CTkLabel(
            dlg,
            text="Tutte le partite LIVE e in programma delle tue squadre o nazioni preferite\nverranno raggruppate automaticamente in '⭐ Squadre & Nazioni' e '⭐ Preferiti'.",
            font=ctk.CTkFont("Segoe UI", 10), text_color=C_TEXT_DIM, justify="center"
        ).pack(pady=(0, 10))

        cols = ctk.CTkFrame(dlg, fg_color="transparent")
        cols.pack(fill="both", expand=True, padx=14, pady=6)

        def _build_column(parent, title, cfg_key, placeholder):
            panel = ctk.CTkFrame(parent, fg_color=C_BG_CARD, corner_radius=10, border_width=1, border_color=C_BORDER)
            panel.pack(side="left", fill="both", expand=True, padx=6)

            ctk.CTkLabel(panel, text=title, font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=C_TEXT_MAIN).pack(pady=(10, 6))

            add_row = ctk.CTkFrame(panel, fg_color="transparent")
            add_row.pack(fill="x", padx=10, pady=(0, 8))
            ent = ctk.CTkEntry(add_row, placeholder_text=placeholder, fg_color=C_BG_INPUT, border_color=C_BORDER, height=30)
            ent.pack(side="left", fill="x", expand=True, padx=(0, 4))

            scroll = ctk.CTkScrollableFrame(panel, fg_color=C_BG_SURFACE, corner_radius=8)
            scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))

            def _refresh_items():
                for w in scroll.winfo_children():
                    w.destroy()
                vals = list(self.config_data.get(cfg_key, []))
                if not vals:
                    ctk.CTkLabel(scroll, text="Lista vuota.", text_color=C_TEXT_DIM).pack(pady=24)
                    return
                for v in vals:
                    r = ctk.CTkFrame(scroll, fg_color=C_BG_CARD, corner_radius=6)
                    r.pack(fill="x", pady=3, padx=2)
                    ctk.CTkLabel(r, text=v, font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=C_TEXT_MAIN).pack(side="left", padx=8, pady=4)
                    ctk.CTkButton(
                        r, text="✕", width=26, height=22, fg_color=C_BG_INPUT, hover_color=C_RED,
                        command=lambda item=v: _remove_item(item)
                    ).pack(side="right", padx=4, pady=3)

            def _add_item():
                txt = ent.get().strip()
                if not txt:
                    return
                cur = list(self.config_data.get(cfg_key, []))
                if _norm_text(txt) not in [_norm_text(x) for x in cur]:
                    cur.append(txt)
                    self.config_data[cfg_key] = cur
                    self.save_config()
                    if not self.catalog_matches:
                        self._sync_catalog_async(force=True, silent=False)
                    elif (time.time() - self._catalog_synced_ts) > 45:
                        self._sync_catalog_async(silent=True)
                    self._render_match_list()
                ent.delete(0, tk.END)
                _refresh_items()

            def _remove_item(item):
                self.config_data[cfg_key] = [x for x in self.config_data.get(cfg_key, []) if x != item]
                self.save_config()
                self._render_match_list()
                _refresh_items()

            ent.bind("<Return>", lambda _e: _add_item())
            ctk.CTkButton(
                add_row, text="＋", width=34, height=30, fg_color=C_ACCENT, hover_color=C_ACCENT_HOVER,
                text_color=C_ON_ACCENT, font=ctk.CTkFont("Segoe UI", 13, "bold"), command=_add_item
            ).pack(side="right")

            _refresh_items()

        _build_column(cols, "🛡 Squadre Preferite", "favorite_teams", "Es. Inter, Milan, Aruba...")
        _build_column(cols, "🏳 Nazioni Preferite", "favorite_nations", "Es. Italy, Aruba, Spain...")

    # =================================================================
    # SELEZIONE PARTITA, HOST MULTIPLI & RIPRODUZIONE VIDEO
    # =================================================================
    def _format_host_label(self, st):
        rec_tag = "👍 " if st["recommend"] else ""
        rec_sfx = " (Consigliato)" if st["recommend"] else ""
        return f"{rec_tag}[{st['region']}] {st['name']}{rec_sfx}"

    def _build_unique_host_labels(self, streams):
        labels = []
        counts = {}
        mapping = {}
        for i, st in enumerate(streams):
            base = self._format_host_label(st)
            counts[base] = counts.get(base, 0) + 1
            lbl = base if counts[base] == 1 else f"{base} #{counts[base]}"
            labels.append(lbl)
            mapping[lbl] = i
        return labels, mapping

    def _update_open_page_btn(self, page_url):
        self.current_host_page_url = (page_url or "").strip()
        if hasattr(self, "open_page_btn"):
            if self.current_host_page_url.startswith("http"):
                self.open_page_btn.configure(state="normal")
            else:
                self.open_page_btn.configure(state="disabled")

    def open_current_host_in_browser(self):
        url = self.current_host_page_url
        if not url and self.current_match:
            url = f"{DEFAULT_SITE_ORIGIN}/watch/"
        if url and url.startswith("http"):
            try:
                webbrowser.open(url)
            except Exception as e:
                messagebox.showerror("Errore Browser", f"Impossibile aprire il link:\n{e}")

    def _stop_engines_async(self):
        def _w():
            with self._playback_lock:
                self._stop_all_engines()

        threading.Thread(target=_w, daemon=True).start()

    def _cancel_countdown_timer(self, hide=True):
        self._countdown_job_id += 1
        self._countdown_target_ms = 0
        self._countdown_last_probe_ts = 0.0
        self._countdown_probe_inflight = False
        if self._countdown_after_id is not None:
            try:
                self.after_cancel(self._countdown_after_id)
            except Exception:
                pass
            self._countdown_after_id = None
        if hide and hasattr(self, "countdown_overlay"):
            try:
                self.countdown_overlay.place_forget()
            except Exception:
                pass
            self._sync_video_canvas_host()

    @staticmethod
    def _format_countdown_str(rem_seconds):
        rem_seconds = max(0, int(rem_seconds))
        days, rem = divmod(rem_seconds, 86400)
        hours, rem = divmod(rem, 3600)
        mins, secs = divmod(rem, 60)
        if days > 0:
            return f"{days}g {hours:02d}:{mins:02d}:{secs:02d}"
        return f"{hours:02d}:{mins:02d}:{secs:02d}"

    @staticmethod
    def _merge_and_sort_streams(detail_streams, fallback_streams):
        merged = []
        seen_keys = set()
        for s in list(detail_streams or []) + list(fallback_streams or []):
            k = (s.get("stream_id", 0), s.get("site_type", 0))
            if k not in seen_keys:
                seen_keys.add(k)
                merged.append(s)
        merged.sort(
            key=lambda x: (not x["recommend"], x.get("status", 1) != 1, x.get("interrupt_count", 0), x["priority"], x["stream_id"])
        )
        return merged

    def _activate_match_streams(self, active_match, merged_streams, req_id):
        if req_id != self._stream_request_id or not self.app_running:
            return
        self._cancel_countdown_timer(hide=True)
        self.current_match = active_match
        self._host_detail_cache[active_match["match_id"]] = list(merged_streams)
        self.current_streams = merged_streams
        self.current_stream_idx = 0

        first_page_url = next((s.get("page_url", "") for s in merged_streams if s.get("page_url")), "")
        labels, mapping = self._build_unique_host_labels(merged_streams)
        self._host_labels_list = labels
        self._host_label_to_idx = mapping

        self._sync_cast_button()
        self._scan_cast_devices_async()
        if active_match.get("is_live"):
            self.sb_badge_lbl.configure(
                text=f" {_format_live_badge_text(active_match.get('minute_str', ''))} ",
                fg_color=C_LIVE, text_color="#ffffff",
            )
        else:
            self.sb_badge_lbl.configure(
                text=f" ▶ HOST PRONTO • {active_match.get('time_str') or active_match.get('date_str', '')} ",
                fg_color=C_LIVE, text_color="#ffffff",
            )
        if first_page_url:
            self._update_open_page_btn(first_page_url)
        self.host_menu.configure(values=labels)
        self.host_var.set(labels[0])
        self._play_host_by_index(0, req_id=req_id, auto_failover=True)

    def _probe_countdown_hosts_async(self, job_id, match):
        if self._countdown_probe_inflight or not self.app_running or job_id != self._countdown_job_id:
            return
        self._countdown_probe_inflight = True
        self._countdown_last_probe_ts = time.time()
        lang_id = self.current_lang_id

        def _worker():
            detail_m = None
            detail_streams = []
            rate_limited = False
            try:
                detail_m, detail_streams = self.engine.fetch_match_detail(
                    match["match_id"], match["sport_type"], lang_id
                )
            except RateLimitError:
                rate_limited = True
            except Exception:
                pass

            def _apply():
                self._countdown_probe_inflight = False
                if not self.app_running or job_id != self._countdown_job_id:
                    return
                if not self.current_match or self.current_match.get("match_id") != match.get("match_id"):
                    return
                if rate_limited:
                    self._countdown_probe_backoff_until = time.time() + 30.0
                    return

                active_match = detail_m or self.current_match
                merged_streams = self._merge_and_sort_streams(detail_streams, active_match.get("streams"))
                if merged_streams:
                    self._stream_request_id += 1
                    self._activate_match_streams(active_match, merged_streams, req_id=self._stream_request_id)
                    return

                self.current_match = active_match
                new_target_ms = int(active_match.get("match_date_ms") or 0)
                if new_target_ms > 0 and self._countdown_target_ms != new_target_ms:
                    self._countdown_target_ms = new_target_ms
                now_lbl = datetime.now().strftime("%H:%M:%S")
                self.cd_info_lbl.configure(
                    text=f"🔍 Controllo automatico host attivo (ultimo check: {now_lbl} — in attesa host)",
                    text_color=C_TEXT_DIM,
                )

            if self.app_running:
                self.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def _show_match_countdown(self, match, target_ms, info_msg=None, retry_attempt=0):
        self._cancel_countdown_timer(hide=False)
        job_id = self._countdown_job_id
        self._countdown_target_ms = target_ms
        self._countdown_last_probe_ts = time.time()
        self._countdown_probe_inflight = False
        self._stop_engines_async()

        h_name = match["home"]["name"]
        a_name = match["away"]["name"]
        match_txt = (
            f"{match['sport_icon']}  {h_name}  vs  {a_name}"
            if h_name else f"{match['sport_icon']}  {match['event_title']}"
        )
        kickoff_time = match.get("time_str") or ""
        kickoff_date = match.get("date_str") or ""
        if kickoff_time and kickoff_date:
            kickoff_txt = f"Inizio previsto: {kickoff_date} • ore {kickoff_time}   ({match.get('league_name', '')})"
        elif kickoff_time:
            kickoff_txt = f"Inizio previsto alle {kickoff_time}   ({match.get('league_name', '')})"
        else:
            kickoff_txt = match.get("league_name", "")

        self.cd_match_lbl.configure(text=match_txt)
        self.cd_kickoff_lbl.configure(text=kickoff_txt)
        if info_msg:
            self.cd_info_lbl.configure(text=info_msg, text_color=C_ACCENT)
        else:
            self.cd_info_lbl.configure(
                text="Lo streaming partirà appena l'host va online (controllo automatico attivo).",
                text_color=C_TEXT_DIM,
            )

        self.host_menu.configure(values=["In attesa dell'inizio..."])
        self.host_var.set("In attesa dell'inizio...")
        self._update_open_page_btn("")

        self.countdown_overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.countdown_overlay.lift()
        self._sync_video_canvas_host()

        now_ms = int(time.time() * 1000)
        if target_ms <= now_ms and retry_attempt >= 0:
            self.cd_timer_lbl.configure(text="00:00:00")
            self.stream_status_lbl.configure(
                text=info_msg or "⏳ Partita in avvio — ricerca automatica stream...",
                text_color=C_ACCENT,
            )
            self._countdown_after_id = self.after(
                6000, lambda j=job_id, m=match, ra=retry_attempt: self._auto_start_after_countdown(m, j, retry_attempt=ra)
            )
            return

        self.stream_status_lbl.configure(
            text=f"⏱ Partita non ancora iniziata — controllo host automatico (inizio {kickoff_time or kickoff_date})",
            text_color=C_ACCENT,
        )
        self._tick_countdown(job_id, match, target_ms)

    def _tick_countdown(self, job_id, match, target_ms):
        if not self.app_running or job_id != self._countdown_job_id:
            return
        if not self.current_match or self.current_match.get("match_id") != match.get("match_id"):
            self._cancel_countdown_timer(hide=True)
            return

        active_target_ms = self._countdown_target_ms or target_ms
        now_ms = int(time.time() * 1000)
        rem_ms = active_target_ms - now_ms
        if rem_ms <= 0:
            self.cd_timer_lbl.configure(text="00:00:00")
            self.cd_info_lbl.configure(text="⏳ Timer scaduto! Avvio automatico della partita...", text_color=C_ACCENT)
            self.stream_status_lbl.configure(text="⏳ Timer scaduto — avvio automatico stream...", text_color=C_ACCENT)
            self._countdown_after_id = None
            self._auto_start_after_countdown(match, job_id, retry_attempt=0)
            return

        rem_s = (rem_ms + 999) // 1000
        self.cd_timer_lbl.configure(text=self._format_countdown_str(rem_s))

        now_ts = time.time()
        poll_interval = 8.0 if rem_ms <= 15 * 60 * 1000 else 25.0
        if (
            not self._countdown_probe_inflight
            and now_ts >= self._countdown_probe_backoff_until
            and (now_ts - self._countdown_last_probe_ts) >= poll_interval
        ):
            self._probe_countdown_hosts_async(job_id, self.current_match)

        self._countdown_after_id = self.after(
            1000, lambda j=job_id, m=match, t=active_target_ms: self._tick_countdown(j, m, t)
        )

    def _auto_start_after_countdown(self, match, job_id, retry_attempt=0):
        if not self.app_running or job_id != self._countdown_job_id:
            return
        if not self.current_match or self.current_match.get("match_id") != match.get("match_id"):
            return
        self.select_and_play_match(self.current_match, _retry_attempt=retry_attempt + 1)

    def _retry_countdown_match_now(self):
        if self.current_match:
            self.select_and_play_match(self.current_match, _retry_attempt=0)

    def _set_team_hub_btn_active(self, active):
        if hasattr(self, "team_hub_btn"):
            try:
                self.team_hub_btn.configure(
                    fg_color=C_ACCENT if active else "transparent",
                    hover_color=C_ACCENT_HOVER if active else C_BG_SIDEBAR_SUB,
                    text_color=C_ON_ACCENT if active else C_ACCENT_LIGHT,
                    border_width=0 if active else 1,
                )
            except Exception:
                pass

    def _show_team_hub_view(self):
        self._navigate_route("team_hub")

    def _show_browse_view(self):
        target = self._last_browse_route if self._last_browse_route in ("live", "events", "favorites") else "events"
        self._navigate_route(target)

    def _show_player_view(self):
        self._navigate_route("player")

    def close_current_match(self):
        self.current_match = None
        self._last_browse_route = "home"
        if hasattr(self, "home_view"):
            try:
                self.home_view.set_active_match_pip(None)
            except Exception:
                pass
        self._sync_player_bar_visibility()
        self._navigate_route("home")
        self._stream_request_id += 1
        self._mc_request_id += 1
        self.close_match_center_overlay()
        self._cancel_countdown_timer(hide=True)
        self._stop_match_sse()
        self._latest_snapshot = None
        self._complete_stats_panel = None
        self._last_mc_events_sig = None
        self._mpv_cached_time_pos = 0.0
        self.live_overlay.update_hud(None, [])

        self.current_match = None
        self.current_streams = []
        self.current_stream_idx = 0
        self._active_cast_proxy_url = ""
        self._active_cast_direct_url = ""
        self._active_cast_kind = "hls"
        self._stop_casting(silent=True)
        self._sync_cast_button()
        self._failed_host_indices = set()
        self._host_label_to_idx = {}
        self._host_labels_list = []
        self._update_open_page_btn("")

        self._stop_engines_async()
        self.is_paused = False
        self._sync_pause_buttons()

        self.sb_title_lbl.configure(text="Seleziona una partita per avviare lo streaming HD")
        self.sb_badge_lbl.configure(text=" STANDBY ", fg_color=C_BG_CARD, text_color=C_TEXT_DIM)
        self.close_match_btn.configure(state="disabled")
        self.host_menu.configure(values=["Nessun host"])
        self.host_var.set("Nessun host")
        self.stream_status_lbl.configure(text="In attesa di selezione partita...", text_color=C_TEXT_DIM)
        self._highlight_selected_card(None)

        for w in self.mc_scroll.winfo_children():
            w.destroy()
        ctk.CTkLabel(
            self.mc_scroll,
            text="I dettagli live della partita (Eventi, Statistiche, Formazioni, H2H e Quote) appariranno qui.",
            font=ctk.CTkFont(get_font_family(), 11), text_color=C_TEXT_DIM
        ).pack(pady=40)

    def select_and_play_match(self, match, _retry_attempt=0):
        self.current_match = match
        self._show_player_view()
        self._sync_player_bar_visibility()
        self._stream_request_id += 1
        req_id = self._stream_request_id
        self._failed_host_indices = set()
        self._host_label_to_idx = {}
        self._host_labels_list = []
        self._update_open_page_btn("")
        self.close_match_btn.configure(state="normal")
        if _retry_attempt == 0:
            self._cancel_countdown_timer(hide=True)

        h_name = match["home"]["name"]
        a_name = match["away"]["name"]
        score_str = f"{match['home_score']} - {match['away_score']}" if (match["is_live"] or match["is_finished"]) else "VS"
        title_txt = (
            f"{match['sport_icon']}  {h_name}  {score_str}  {a_name}   •   {match['country_name']}: {match['league_name']}"
            if h_name else f"{match['sport_icon']}  {match['event_title']}   •   {match['league_name']}"
        )
        self.sb_title_lbl.configure(text=title_txt)
        if match["is_live"]:
            self.sb_badge_lbl.configure(
                text=f" {_format_live_badge_text(match.get('minute_str', ''))} ",
                fg_color=C_LIVE, text_color="#ffffff",
            )
        elif match.get("is_finished"):
            self.sb_badge_lbl.configure(
                text=f" FINITA • {match['date_str']} ",
                fg_color=C_BG_CARD, text_color=C_TEXT_DIM,
            )
        else:
            rem_s = self._format_timer_compact(match.get("match_date_ms", 0))
            badge_txt = f" ⏱ IN ATTESA • {rem_s} " if rem_s else f" ⏱ IN ATTESA • {match['date_str']} "
            self.sb_badge_lbl.configure(
                text=badge_txt,
                fg_color=C_ACCENT, text_color=C_ON_ACCENT,
            )

        self.stream_status_lbl.configure(text="⏳ Recupero lista host stream dal server...", text_color=C_ACCENT)
        self._highlight_selected_card(match["match_id"])
        if _retry_attempt == 0:
            self._mpv_cached_time_pos = 0.0
            self._latest_snapshot = None
            self._start_match_sse(match)
            if self._mc_overlay_open:
                self.load_match_center_tab()

        def _worker():
            detail_m = None
            detail_streams = []
            detail_err = None
            try:
                detail_m, detail_streams = self.engine.fetch_match_detail(
                    match["match_id"], match["sport_type"], self.current_lang_id
                )
            except Exception as e:
                detail_err = e

            if req_id != self._stream_request_id or not self.app_running:
                return

            active_match = detail_m or match
            self.current_match = active_match

            merged_streams = self._merge_and_sort_streams(detail_streams, match.get("streams"))
            if merged_streams:
                self._host_detail_cache[match["match_id"]] = list(merged_streams)
            else:
                self._host_detail_cache.pop(match["match_id"], None)
            self.current_streams = merged_streams
            self.current_stream_idx = 0

            if not merged_streams:
                target_ms = int(active_match.get("match_date_ms") or match.get("match_date_ms") or 0)
                now_ms = int(time.time() * 1000)
                is_finished = bool(active_match.get("is_finished"))
                if not is_finished and target_ms > now_ms:
                    self.after(0, lambda am=active_match, tms=target_ms: (
                        req_id == self._stream_request_id and self._show_match_countdown(am, tms)
                    ))
                    return
                if not is_finished and target_ms > 0 and 0 < _retry_attempt <= 25:
                    info = f"⏳ Calcio d'inizio raggiunto! Attesa stream dal server (tentativo {_retry_attempt}/25)..."
                    self.after(0, lambda am=active_match, tms=target_ms, msg=info, ra=_retry_attempt: (
                        req_id == self._stream_request_id and self._show_match_countdown(am, tms, info_msg=msg, retry_attempt=ra)
                    ))
                    return

                fallback_msg = (
                    f"⚠ Host non disponibile ({detail_err})" if detail_err
                    else "⚠ Nessun host live disponibile per questo evento."
                )
                self.after(0, lambda msg=fallback_msg: (
                    self._cancel_countdown_timer(hide=True),
                    self._sync_cast_button(),
                    self.host_menu.configure(values=["Nessun host disponibile"]),
                    self.host_var.set("Nessun host disponibile"),
                    self.stream_status_lbl.configure(text=msg, text_color=C_RED),
                ))
                return

            self.after(0, lambda am=active_match, ms=merged_streams: (
                self._activate_match_streams(am, ms, req_id=req_id)
            ))

        threading.Thread(target=_worker, daemon=True).start()

    def on_host_selected(self, chosen_label):
        idx = self._host_label_to_idx.get(chosen_label)
        if idx is None:
            for i, st in enumerate(self.current_streams):
                if self._format_host_label(st) == chosen_label:
                    idx = i
                    break
        if idx is not None:
            self._stream_request_id += 1
            self._play_host_by_index(idx, req_id=self._stream_request_id, auto_failover=False)

    def switch_next_host(self):
        if not self.current_streams:
            return
        next_idx = (self.current_stream_idx + 1) % len(self.current_streams)
        if getattr(self, "_host_labels_list", None) and next_idx < len(self._host_labels_list):
            self.host_var.set(self._host_labels_list[next_idx])
        else:
            self.host_var.set(self._format_host_label(self.current_streams[next_idx]))
        self._stream_request_id += 1
        self._play_host_by_index(next_idx, req_id=self._stream_request_id, auto_failover=True)

    def reload_current_stream(self):
        if self.current_match and self.current_streams:
            self._failed_host_indices.discard(self.current_stream_idx)
            self._stream_request_id += 1
            self._play_host_by_index(self.current_stream_idx, req_id=self._stream_request_id, auto_failover=False)

    def _handle_vlc_playback_error(self, req_id):
        if not self.app_running or req_id != self._stream_request_id or not self.current_streams:
            return
        self._failed_host_indices.add(self.current_stream_idx)
        next_idx = next(
            (i for i in range(len(self.current_streams)) if i not in self._failed_host_indices),
            None,
        )
        if next_idx is not None:
            next_st = self.current_streams[next_idx]
            self._stream_request_id += 1
            new_req = self._stream_request_id
            self.stream_status_lbl.configure(
                text=f"↻ Errore player su questo host, provo '{next_st['name']}'...",
                text_color=C_ACCENT,
            )
            self._play_host_by_index(next_idx, req_id=new_req, auto_failover=True)
        else:
            self.stream_status_lbl.configure(
                text="⚠ Flusso interrotto o incompatibile su tutti gli host disponibili.",
                text_color=C_RED,
            )

    def _play_host_by_index(self, idx, req_id, auto_failover=True):
        streams = list(self.current_streams or [])
        match = self.current_match
        if idx < 0 or idx >= len(streams) or not match:
            return
        self._mpv_cached_time_pos = 0.0

        if auto_failover:
            order = [idx] + [i for i in range(len(streams)) if i != idx and i not in self._failed_host_indices]
        else:
            order = [idx]

        def _worker():
            last_err = None
            last_page_url = self.current_host_page_url
            for pos, cur_idx in enumerate(order):
                if req_id != self._stream_request_id or not self.app_running:
                    return
                st_obj = streams[cur_idx]
                if st_obj.get("page_url"):
                    last_page_url = st_obj["page_url"]

                lbl_text = (
                    self._host_labels_list[cur_idx]
                    if getattr(self, "_host_labels_list", None) and cur_idx < len(self._host_labels_list)
                    else self._format_host_label(st_obj)
                )

                def _set_connecting(ci=cur_idx, lt=lbl_text, s=st_obj, is_retry=(pos > 0)):
                    if req_id != self._stream_request_id or not self.app_running:
                        return
                    self.current_stream_idx = ci
                    self.host_var.set(lt)
                    prefix = "↻ Failover su" if is_retry else "⏳ Connessione a"
                    self.stream_status_lbl.configure(text=f"{prefix} '{s['name']}' [{s['region']}]...", text_color=C_ACCENT)

                self.after(0, _set_connecting)

                try:
                    proxy_url, direct_url, _cands, hdrs, page_url, stream_kind = self.engine.fetch_stream_playback_urls(
                        match["match_id"], match["sport_type"], st_obj
                    )
                    if req_id != self._stream_request_id or not self.app_running:
                        return
                    if page_url:
                        last_page_url = page_url

                    final_url = proxy_url if self.proxy_mode_var.get() else direct_url
                    kind_tag = "HLS" if stream_kind == "hls" else "Direct"

                    def _launch(ci=cur_idx, u=final_url, pu_proxy=proxy_url, pu_direct=direct_url, sk=stream_kind, s=st_obj, h=hdrs, pu=last_page_url, kt=kind_tag):
                        if req_id != self._stream_request_id or not self.app_running:
                            return
                        self._cancel_countdown_timer(hide=True)
                        self.current_stream_idx = ci
                        self._active_cast_proxy_url = pu_proxy or ""
                        self._active_cast_direct_url = pu_direct or ""
                        self._active_cast_kind = sk or "hls"
                        self._sync_cast_button()
                        self._update_open_page_btn(pu)
                        self.stream_status_lbl.configure(
                            text=f"🔴 LIVE su {s['name']} [{s['region']}] ({kt})",
                            text_color=C_LIVE,
                        )
                        self._start_video_playback(u, req_id=req_id, headers=h)

                    self.after(0, _launch)
                    return
                except Exception as e:
                    last_err = e
                    self._failed_host_indices.add(cur_idx)
                    if pos + 1 < len(order) and req_id == self._stream_request_id and self.app_running:
                        nxt = streams[order[pos + 1]]
                        self.after(0, lambda s=st_obj, ns=nxt: (
                            req_id == self._stream_request_id and self.stream_status_lbl.configure(
                                text=f"↻ '{s['name']}' offline, provo '{ns['name']}'...",
                                text_color=C_ACCENT,
                            )
                        ))

            if req_id == self._stream_request_id and self.app_running:
                def _fail_ui(pu=last_page_url, err=str(last_err or "Host non raggiungibile")):
                    if req_id != self._stream_request_id or not self.app_running:
                        return
                    if pu:
                        self._update_open_page_btn(pu)
                        self.stream_status_lbl.configure(
                            text=f"⚠ Stream non disponibile ({err}) — prova 🌐 Apri Web",
                            text_color=C_RED,
                        )
                    else:
                        self.stream_status_lbl.configure(text=f"⚠ Errore stream: {err}", text_color=C_RED)

                self.after(0, _fail_ui)

        threading.Thread(target=_worker, daemon=True).start()

    def _stop_all_engines(self):
        if self.vlc_player:
            try:
                self.vlc_player.stop()
            except Exception:
                pass
        if self.mpv_proc:
            try:
                self.mpv_proc.terminate()
                self.mpv_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self.mpv_proc.kill()
                except Exception:
                    pass
            self.mpv_proc = None

    def _send_mpv_ipc(self, command_list):
        if not self.mpv_proc or self.mpv_proc.poll() is not None:
            return

        def _w():
            try:
                payload = (json.dumps({"command": command_list}) + "\n").encode("utf-8")
                with open(self.mpv_ipc_pipe, "r+b", buffering=0) as pipe:
                    pipe.write(payload)
            except Exception:
                pass

        threading.Thread(target=_w, daemon=True).start()

    def _start_video_playback(self, stream_url, req_id, headers=None):
        chosen_engine = self.engine_var.get()
        hwnd = self.video_canvas.winfo_id()
        vol_val = int(self.vol_slider.get())
        is_pip_now = self.is_pip
        cw = max(16, self.video_canvas.winfo_width())
        ch = max(9, self.video_canvas.winfo_height())
        hdrs = dict(headers or {})
        is_local_proxy = stream_url.startswith("http://127.0.0.1:")

        def _worker():
            with self._playback_lock:
                if req_id != self._stream_request_id or not self.app_running:
                    return
                self._stop_all_engines()
                if req_id != self._stream_request_id or not self.app_running:
                    return

                if "MPV" in chosen_engine:
                    if not self.mpv_exe:
                        self.mpv_exe = find_mpv_executable(self.config_data.get("mpv_custom_dir"))
                    if self.mpv_exe and os.path.isfile(self.mpv_exe):
                        args = [
                            self.mpv_exe,
                            f"--wid={hwnd}",
                            "--hwdec=auto-safe",
                            "--keepaspect=yes",
                            f"--volume={vol_val}",
                            "--keep-open=yes",
                            "--osc=no",
                            "--input-default-bindings=no",
                            f"--input-ipc-server={self.mpv_ipc_pipe}",
                        ]
                        if not is_local_proxy:
                            ref = hdrs.get("Referer") or DEFAULT_RB_REFERER
                            ua = hdrs.get("User-Agent") or USER_AGENT
                            args.append(f"--referrer={ref}")
                            args.append(f"--user-agent={ua}")
                            if hdrs.get("Origin"):
                                args.append(f"--http-header-fields=Origin: {hdrs['Origin']}")
                        args.append(stream_url)
                        flags = subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0
                        self.mpv_proc = subprocess.Popen(args, creationflags=flags)
                        self.is_paused = False
                        self.after(0, self._sync_pause_buttons)
                        return

                if not self.vlc_player:
                    self._init_video_engines()

                if self.vlc_player:
                    self._attach_vlc_events()
                    vlc_opts = []
                    if not is_local_proxy:
                        ref = hdrs.get("Referer") or DEFAULT_RB_REFERER
                        ua = hdrs.get("User-Agent") or USER_AGENT
                        vlc_opts.append(f":http-referrer={ref}")
                        vlc_opts.append(f":http-user-agent={ua}")
                    media = self.vlc_instance.media_new(stream_url, *vlc_opts)
                    self.vlc_player.set_media(media)
                    if sys.platform.startswith("win"):
                        self.vlc_player.set_hwnd(hwnd)
                    elif sys.platform.startswith("linux"):
                        self.vlc_player.set_xwindow(hwnd)
                    elif sys.platform == "darwin":
                        self.vlc_player.set_nsobject(hwnd)

                    if is_pip_now:
                        self._force_pip_zero_black_bars(cw, ch)
                    else:
                        self.vlc_player.video_set_aspect_ratio(None)
                        self.vlc_player.video_set_crop_geometry(None)

                    self.vlc_player.play()
                    self.vlc_player.audio_set_volume(vol_val)
                    self.is_paused = False
                    self.after(0, self._sync_pause_buttons)
                else:
                    self.after(0, lambda: messagebox.showwarning(
                        "VLC non trovato",
                        "LibVLC 64-bit non trovato. Avvia crea_installer.bat o installa VLC 64-bit."
                    ))

        threading.Thread(target=_worker, daemon=True).start()

    def on_engine_changed(self, chosen_engine):
        self.config_data["player_engine"] = chosen_engine
        self.save_config()
        self.reload_current_stream()

    def _sync_pause_buttons(self):
        ico = self._icon_play if self.is_paused else self._icon_pause
        txt = " Riprendi" if self.is_paused else " Pausa"
        self.play_btn.configure(text=txt, image=ico)
        self.fs_play_btn.configure(text=txt, image=ico)
        self.pip_play_btn.configure(text="", image=ico)

    def toggle_pause(self):
        self.is_paused = not self.is_paused
        self._sync_pause_buttons()
        if "MPV" in self.engine_var.get() and self.mpv_proc:
            self._send_mpv_ipc(["set_property", "pause", self.is_paused])
        elif self.vlc_player:
            threading.Thread(target=self.vlc_player.pause, daemon=True).start()

    def on_volume_change(self, val):
        v = int(float(val))
        self.config_data["volume"] = v
        self.vol_pct_lbl.configure(text=f"🔊 {v}%")
        self.vol_slider.set(v)
        self.fs_vol_slider.set(v)
        self.pip_vol_slider.set(v)
        if "MPV" in self.engine_var.get() and self.mpv_proc:
            self._send_mpv_ipc(["set_property", "volume", v])
        elif self.vlc_player:
            threading.Thread(target=lambda: self.vlc_player.audio_set_volume(v), daemon=True).start()

    # =================================================================
    # MATCH CENTER LIVE (EVENTI, STATISTICHE, FORMAZIONI, H2H, QUOTE)
    # =================================================================
    def _sync_mc_tab_buttons(self):
        if not hasattr(self, "mc_tab_btns"):
            return
        active_tab = self.mc_tab_var.get() if self._mc_overlay_open else ""
        for tn, btn in self.mc_tab_btns.items():
            is_act = (tn == active_tab)
            btn.configure(
                fg_color=C_ACCENT_SEL if is_act else C_BG_SEC,
                hover_color=C_ACCENT if is_act else C_BG_CARD_HOVER,
                text_color=C_ON_ACCENT if is_act else C_TEXT_MAIN,
                border_width=1,
                border_color=C_ACCENT_LIGHT if is_act else C_BORDER,
            )

    def _open_match_center_tab(self, tab_name):
        self.mc_tab_var.set(tab_name)
        self._mc_overlay_open = True
        self._sync_mc_tab_buttons()
        if hasattr(self, "mc_overlay_title"):
            clean_title = re.sub(r"^[^\w]+", "", str(tab_name)).strip() or str(tab_name)
            self.mc_overlay_title.configure(text=clean_title)
        if hasattr(self, "mc_overlay"):
            self.mc_overlay.configure(width=460)
            self.mc_overlay.place(in_=self.main_area, x=0, y=0, width=460, relheight=1.0)
            self.mc_overlay.lift()
        self.load_match_center_tab()

    def close_match_center_overlay(self):
        self._mc_overlay_open = False
        if hasattr(self, "mc_overlay"):
            try:
                self.mc_overlay.place_forget()
            except Exception:
                pass
        self._sync_mc_tab_buttons()

    def load_match_center_tab(self):
        self._mc_request_id += 1
        mc_req = self._mc_request_id
        self._last_mc_events_sig = None

        for w in self.mc_scroll.winfo_children():
            w.destroy()

        match = self.current_match
        if not match:
            ctk.CTkLabel(
                self.mc_scroll,
                text="Seleziona una partita per vedere eventi, statistiche, formazioni, H2H e quote.",
                font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_DIM, wraplength=360,
            ).pack(pady=40)
            return

        tab = self.mc_tab_var.get()
        if tab == "📊 Statistiche":
            self._mount_complete_stats_panel(force_fetch=(self._latest_snapshot is None))
            return

        if tab == "🎲 Quote 1X2":
            odds = match.get("odds") or []
            if not odds:
                ctk.CTkLabel(self.mc_scroll, text="Nessuna quota disponibile per questo evento.", text_color=C_TEXT_DIM).pack(pady=30)
                return
            row = ctk.CTkFrame(self.mc_scroll, fg_color=C_BG_CARD, corner_radius=8)
            row.pack(fill="x", padx=12, pady=12)
            for lbl, val in zip(["1 (Casa)", "X (Pareggio)", "2 (Ospiti)"], odds[:3]):
                box = ctk.CTkFrame(row, fg_color=C_ODDS_BG, corner_radius=6)
                box.pack(side="left", fill="x", expand=True, padx=8, pady=10)
                ctk.CTkLabel(box, text=lbl, font=ctk.CTkFont("Segoe UI", 10), text_color=C_TEXT_DIM).pack(pady=(6, 0))
                ctk.CTkLabel(box, text=val, font=ctk.CTkFont("Consolas", 16, "bold"), text_color=C_ACCENT).pack(pady=(0, 6))
            return

        ctk.CTkLabel(self.mc_scroll, text="⏳ Caricamento dati partita...", text_color=C_ACCENT).pack(pady=28)
        mid, st_type, lang_id = match["match_id"], match["sport_type"], self.current_lang_id

        def _worker():
            try:
                if tab == "📋 Eventi":
                    data = self.engine.fetch_match_events(mid, st_type, lang_id)
                elif tab == "📊 Statistiche":
                    data = self.engine.fetch_match_stats(mid, st_type, lang_id)
                elif tab == "👕 Formazioni":
                    data = self.engine.fetch_match_lineups(mid, st_type, lang_id)
                else:
                    data = self.engine.fetch_match_analysis(mid, st_type, lang_id)

                def _render():
                    if not self.app_running or mc_req != self._mc_request_id or not self.current_match or self.current_match["match_id"] != mid:
                        return
                    for w in self.mc_scroll.winfo_children():
                        w.destroy()

                    if tab == "📋 Eventi":
                        rows_to_show = list(data or [])
                        if not rows_to_show and self._latest_snapshot:
                            for nev in (self._latest_snapshot.get("events") or []):
                                rows_to_show.append(self._format_snapshot_event_row(nev))
                        self._render_mc_events_list(rows_to_show)

                    elif tab == "📊 Statistiche":
                        if not data:
                            ctk.CTkLabel(self.mc_scroll, text="Statistiche non ancora disponibili.", text_color=C_TEXT_DIM).pack(pady=24)
                            return
                        for st in data:
                            r = ctk.CTkFrame(self.mc_scroll, fg_color=C_BG_CARD, corner_radius=6)
                            r.pack(fill="x", padx=6, pady=3)
                            ctk.CTkLabel(r, text=str(st["home"]), width=46, font=ctk.CTkFont("Consolas", 11, "bold"), text_color=C_LIVE).pack(side="left", padx=8, pady=4)
                            ctk.CTkLabel(r, text=st["label"], font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_MAIN).pack(side="left", fill="x", expand=True)
                            ctk.CTkLabel(r, text=str(st["away"]), width=46, font=ctk.CTkFont("Consolas", 11, "bold"), text_color=C_BLUE).pack(side="right", padx=8)

                    elif tab == "👕 Formazioni":
                        hl, al = data
                        if not hl and not al:
                            ctk.CTkLabel(self.mc_scroll, text="Formazioni non disponibili per questa partita.", text_color=C_TEXT_DIM).pack(pady=24)
                            return
                        cols = ctk.CTkFrame(self.mc_scroll, fg_color="transparent")
                        cols.pack(fill="x", padx=6)
                        h_lbl = match["home"]["name"] or "Casa"
                        a_lbl = match["away"]["name"] or "Ospiti"
                        for side_name, lst, col in [(h_lbl, hl, C_LIVE), (a_lbl, al, C_BLUE)]:
                            box = ctk.CTkFrame(cols, fg_color=C_BG_CARD, corner_radius=6)
                            box.pack(side="left", fill="both", expand=True, padx=4, pady=4)
                            ctk.CTkLabel(box, text=side_name, font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=col).pack(pady=4)
                            for pl in lst[:16]:
                                tag = "★ " if pl["starter"] else "↳ "
                                ctk.CTkLabel(box, text=f"{tag}#{pl['number']} {pl['name']}", font=ctk.CTkFont("Segoe UI", 10), text_color=C_TEXT_SUB, anchor="w").pack(fill="x", padx=8, pady=1)

                    else:
                        h2h, h_lat, a_lat = data
                        h_lbl = match["home"]["name"] or "Casa"
                        a_lbl = match["away"]["name"] or "Ospiti"
                        if not h2h and not h_lat and not a_lat:
                            ctk.CTkLabel(self.mc_scroll, text="Nessun dato H2H o forma recente disponibile.", text_color=C_TEXT_DIM).pack(pady=24)
                            return
                        for sec_lbl, lst in [
                            (f"⚔️ Precedenti {h_lbl} vs {a_lbl}", h2h),
                            (f"🏠 Ultime 6 partite {h_lbl}", h_lat),
                            (f"✈ Ultime 6 partite {a_lbl}", a_lat),
                        ]:
                            if not lst:
                                continue
                            ctk.CTkLabel(self.mc_scroll, text=sec_lbl, font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=C_ACCENT, anchor="w").pack(fill="x", padx=8, pady=(8, 2))
                            for hm in lst:
                                ms_ts = hm.get("match_date_ms") or 0
                                if ms_ts > 0:
                                    try:
                                        dt_txt = datetime.fromtimestamp(ms_ts / 1000.0).strftime("%d/%m/%Y")
                                    except Exception:
                                        dt_txt = hm.get("date_str") or ""
                                else:
                                    dt_txt = hm.get("date_str") or ""
                                r = ctk.CTkFrame(self.mc_scroll, fg_color=C_BG_CARD, corner_radius=6)
                                r.pack(fill="x", padx=6, pady=2)
                                ctk.CTkLabel(r, text=dt_txt, width=82, font=ctk.CTkFont("Consolas", 10), text_color=C_TEXT_DIM, anchor="w").pack(side="left", padx=(8, 4), pady=4)
                                ctk.CTkLabel(
                                    r,
                                    text=f"{hm['home']['name'] or hm['event_title']}  {hm['home_score']} - {hm['away_score']}  {hm['away']['name']}",
                                    font=ctk.CTkFont("Segoe UI", 10, "bold"),
                                    text_color=C_TEXT_MAIN,
                                    anchor="w",
                                    justify="left",
                                    wraplength=310,
                                ).pack(side="left", fill="x", expand=True, padx=(2, 8), pady=4)

                self.after(0, _render)
            except Exception:
                def _show_err():
                    if not self.app_running or mc_req != self._mc_request_id:
                        return
                    for w in self.mc_scroll.winfo_children():
                        w.destroy()
                    ctk.CTkLabel(self.mc_scroll, text="Dati non disponibili per questo evento.", text_color=C_TEXT_DIM).pack(pady=24)

                if self.app_running:
                    self.after(0, _show_err)

        threading.Thread(target=_worker, daemon=True).start()

    # =================================================================
    # TRASMISSIONE CHROMECAST / SMART TV SULLA STESSA RETE LAN
    # =================================================================
    def _sync_cast_button(self):
        if not hasattr(self, "cast_btn"):
            return
        has_host_match = bool(self.current_match and self.current_streams)
        if has_host_match:
            if self._active_cast_device:
                dname = str(self._active_cast_device.get("name") or "TV")
                if len(dname) > 14:
                    dname = dname[:13] + "…"
                self.cast_btn.configure(
                    text=f"📺 Cast: {dname}",
                    fg_color=C_LIVE, hover_color=C_LIVE_DARK, text_color="#ffffff",
                )
            else:
                cnt = len(self.cast_devices)
                txt = f"📺 Trasmetti ({cnt})" if cnt > 0 else "📺 Trasmetti"
                self.cast_btn.configure(
                    text=txt,
                    fg_color=C_BG_CARD_HOVER, hover_color=C_BLUE, text_color=C_TEXT_MAIN,
                )
            if not self.cast_btn.winfo_manager():
                self.cast_btn.pack(side="right", padx=(6, 4), before=self.sb_badge_lbl)
        else:
            if self.cast_btn.winfo_manager():
                self.cast_btn.pack_forget()

    def _scan_cast_devices_async(self, on_done=None):
        if self._cast_scanning:
            return
        self._cast_scanning = True

        def _worker():
            found = []
            try:
                found = self.cast_manager.discover_devices()
            except Exception:
                found = []

            def _apply():
                self._cast_scanning = False
                if not self.app_running:
                    return
                self.cast_devices = found
                self._sync_cast_button()
                if callable(on_done):
                    try:
                        on_done(found)
                    except Exception:
                        pass

            if self.app_running:
                self.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def _cast_discovery_loop(self):
        if not self.app_running:
            return
        if self.current_match and self.current_streams:
            self._scan_cast_devices_async()
        self.after(20000, self._cast_discovery_loop)

    def _stop_casting(self, silent=False):
        was_active = bool(self._active_cast_device)
        self._active_cast_device = None
        try:
            self.cast_manager.stop_cast()
        except Exception:
            pass
        if hasattr(self, "cast_btn"):
            self._sync_cast_button()
        if was_active and not silent and hasattr(self, "stream_status_lbl"):
            self.stream_status_lbl.configure(text="⏹ Trasmissione TV interrotta.", text_color=C_TEXT_SUB)

    def _cast_to_device(self, device):
        if not self.current_match or not self.current_streams:
            return
        local_url = self._active_cast_proxy_url or self._active_cast_direct_url
        if not local_url:
            messagebox.showwarning("Trasmissione non pronta", "Attendi l'avvio dello stream prima di trasmettere.", parent=self)
            return
        cast_url = (
            self.engine.hls_proxy.make_lan_url(local_url, peer_ip=device["ip"])
            if ("127.0.0.1" in local_url or "localhost" in local_url)
            else local_url
        )
        ctype = "application/x-mpegurl" if self._active_cast_kind == "hls" else "video/mp2t"
        m = self.current_match
        title = m.get("event_title") or f"{m['home']['name']} vs {m['away']['name']}"
        dev_name = device.get("name") or "Dispositivo"

        if self._cast_picker_win is not None:
            try:
                if self._cast_picker_win.winfo_exists():
                    self._cast_picker_win.destroy()
            except Exception:
                pass
            self._cast_picker_win = None

        self.stream_status_lbl.configure(text=f"📺 Connessione a '{dev_name}'...", text_color=C_ACCENT)

        def _worker():
            err = None
            try:
                self.cast_manager.start_cast(device, cast_url, ctype, title)
            except Exception as e:
                err = e

            def _done():
                if not self.app_running:
                    return
                if err:
                    self._active_cast_device = None
                    self._sync_cast_button()
                    short_err = str(err).splitlines()[0]
                    self.stream_status_lbl.configure(text=f"⚠ Errore Cast su {dev_name}: {short_err}", text_color=C_RED)
                    if isinstance(err, FirestickError):
                        messagebox.showwarning("Trasmissione Firestick Wi-Fi", str(err), parent=self)
                else:
                    self._active_cast_device = device
                    self._sync_cast_button()
                    self.stream_status_lbl.configure(
                        text=f"📺 In trasmissione su {dev_name} ({device['ip']})",
                        text_color=C_LIVE,
                    )

            if self.app_running:
                self.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def open_cast_picker(self):
        if self._cast_picker_win is not None:
            try:
                if self._cast_picker_win.winfo_exists():
                    self._cast_picker_win.lift()
                    self._cast_picker_win.focus_force()
                    return
            except Exception:
                pass

        win = ctk.CTkToplevel(self)
        self._cast_picker_win = win
        win.title("Trasmetti su TV / Firestick / Chromecast")
        win.geometry("430x460")
        win.minsize(370, 340)
        win.configure(fg_color=C_BG_SIDEBAR)
        win.transient(self)
        _set_win_titlebar_theme(win, self.config_data.get("theme", "Dark"))
        try:
            bx = self.cast_btn.winfo_rootx() - 250
            by = self.cast_btn.winfo_rooty() + self.cast_btn.winfo_height() + 6
            win.geometry(f"430x460+{max(20, bx)}+{max(20, by)}")
        except Exception:
            pass
        win.after(60, win.lift)

        ctk.CTkLabel(
            win, text="📺 Trasmetti su TV / Firestick",
            font=ctk.CTkFont("Segoe UI", 15, "bold"), text_color=C_ACCENT
        ).pack(pady=(14, 2))
        ctk.CTkLabel(
            win, text="Chromecast, Fire TV Stick (Wi-Fi) e Smart TV DLNA nella stessa rete",
            font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_DIM
        ).pack(pady=(0, 8))

        # Barra aggiunta manuale IP Firestick (utile se il router blocca mDNS/SSDP)
        add_bar = ctk.CTkFrame(win, fg_color=C_BG_SURFACE, corner_radius=8, border_width=1, border_color=C_BORDER)
        add_bar.pack(fill="x", padx=14, pady=(0, 8))
        ent_fs_ip = ctk.CTkEntry(
            add_bar,
            placeholder_text="IP Firestick (es. 192.168.1.50)",
            height=28,
            font=ctk.CTkFont("Segoe UI", 11),
        )
        ent_fs_ip.pack(side="left", fill="x", expand=True, padx=(8, 6), pady=6)

        list_frame = ctk.CTkScrollableFrame(win, fg_color=C_BG_SURFACE, corner_radius=10, border_width=1, border_color=C_BORDER)
        list_frame.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        def _remove_saved_ip(ip_val):
            saved = list(self.config_data.get("saved_cast_devices") or [])
            self.config_data["saved_cast_devices"] = [d for d in saved if str(d.get("ip") or "") != str(ip_val)]
            self.save_config()
            self._scan_cast_devices_async(on_done=_render_devices)

        def _render_devices(devs):
            if not win.winfo_exists():
                return
            for w in list_frame.winfo_children():
                w.destroy()
            if not devs:
                ctk.CTkLabel(
                    list_frame,
                    text=(
                        "Nessun dispositivo rilevato automaticamente.\n"
                        "• Firestick Lite: inserisci il suo IP qui sopra (Impostazioni ->\n"
                        "  La mia Fire TV -> Informazioni -> Rete) e attiva Debug ADB.\n"
                        "• Oppure installa sulla Firestick VLC / Amazon Silk / AirScreen."
                    ),
                    font=ctk.CTkFont("Segoe UI", 11), text_color=C_TEXT_DIM, justify="center"
                ).pack(pady=24, padx=10)
                return
            for dev in devs:
                is_cur = bool(self._active_cast_device and self._active_cast_device.get("id") == dev.get("id"))
                kind = dev.get("kind")
                icon = "📺" if kind == "chromecast" else ("🔥" if kind == "firestick" else "🖥")
                row = ctk.CTkFrame(
                    list_frame, fg_color=C_BG_CARD_SEL if is_cur else C_BG_CARD,
                    corner_radius=8, border_width=1, border_color=C_LIVE if is_cur else C_BORDER
                )
                row.pack(fill="x", padx=6, pady=4)
                btn = ctk.CTkButton(
                    row,
                    text=f"{icon}  {dev['name']}\n      {dev['model']} • {dev['ip']}",
                    anchor="w", height=46, corner_radius=8,
                    fg_color="transparent", hover_color=C_BG_CARD_HOVER,
                    text_color=C_TEXT_MAIN, font=ctk.CTkFont("Segoe UI", 11, "bold"),
                    command=lambda d=dev: self._cast_to_device(d)
                )
                btn.pack(side="left", fill="x", expand=True, padx=(4, 2), pady=3)
                if dev.get("manual"):
                    ctk.CTkButton(
                        row, text="✕", width=26, height=28, corner_radius=6,
                        fg_color="transparent", hover_color=C_RED, text_color=C_TEXT_DIM,
                        command=lambda ip_v=dev["ip"]: _remove_saved_ip(ip_v),
                    ).pack(side="right", padx=(0, 6))

        def _add_manual_firestick():
            ip_val = ent_fs_ip.get().strip()
            if not re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", ip_val):
                messagebox.showwarning("IP non valido", "Inserisci un indirizzo IPv4 valido (es. 192.168.1.50).", parent=win)
                return
            saved = [d for d in (self.config_data.get("saved_cast_devices") or []) if str(d.get("ip") or "") != ip_val]
            saved.append({"ip": ip_val, "name": "Fire TV Stick", "kind": "firestick", "port": 5555})
            self.config_data["saved_cast_devices"] = saved
            self.save_config()
            ent_fs_ip.delete(0, "end")
            self._scan_cast_devices_async(on_done=_render_devices)

        ctk.CTkButton(
            add_bar, text="+ Firestick", width=86, height=28, corner_radius=6,
            fg_color=C_ACCENT, hover_color=C_RED, text_color=C_ON_ACCENT,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=_add_manual_firestick,
        ).pack(side="right", padx=(0, 8), pady=6)
        ent_fs_ip.bind("<Return>", lambda _e: _add_manual_firestick())

        _render_devices(self.cast_devices)

        ctk.CTkLabel(
            win,
            text="Tip Firestick: attiva Debug ADB in Opzioni sviluppatori (7 click su Informazioni).\nPlayer consigliato su Firestick: VLC o Amazon Silk (gia incluso).",
            font=ctk.CTkFont("Segoe UI", 10), text_color=C_TEXT_DIM, justify="center"
        ).pack(padx=14, pady=(0, 6))

        footer = ctk.CTkFrame(win, fg_color="transparent")
        footer.pack(fill="x", padx=14, pady=(0, 12))

        ctk.CTkButton(
            footer, text="🔄 Aggiorna", width=110, height=30, corner_radius=7,
            fg_color=C_BG_CARD_HOVER, hover_color=C_ACCENT, text_color=C_TEXT_MAIN,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=lambda: self._scan_cast_devices_async(on_done=_render_devices)
        ).pack(side="left")

        if self._active_cast_device:
            ctk.CTkButton(
                footer, text="⏹ Interrompi Cast", width=136, height=30, corner_radius=7,
                fg_color=C_RED, hover_color="#b71c1c", text_color="#ffffff",
                font=ctk.CTkFont("Segoe UI", 11, "bold"),
                command=lambda: (self._stop_casting(), win.destroy())
            ).pack(side="right")

    # =================================================================
    # BACKEND SSE, COMPLETE STATS, MOMENTS TIMELINE & OVERLAY HUD
    # =================================================================
    def _on_backend_config_saved(self, cfg):
        if isinstance(cfg, dict) and "providers" in cfg:
            self.config_data["providers"] = cfg["providers"]
            self.after(0, self.save_config)

    def _push_backend_config(self):
        def _w():
            try:
                requests.post(
                    f"{self.sports_backend.base_url()}/api/v1/admin/config",
                    json=self.config_data.get("providers") or {},
                    timeout=3,
                )
            except Exception:
                pass
        threading.Thread(target=_w, daemon=True).start()

    def toggle_live_overlay(self):
        new_val = not self.live_overlay.enabled
        self.live_overlay.set_enabled(new_val)
        self.config_data.setdefault("overlay", {})["enabled"] = new_val
        self.save_config()

    def _build_match_ref(self, match):
        if not match:
            return None
        return {
            "match_id": match.get("match_id"),
            "sport_type": match.get("sport_type"),
            "match_date_ms": match.get("match_date_ms"),
            "league_name": match.get("league_name"),
            "event_title": match.get("event_title"),
            "home": match.get("home") or {},
            "away": match.get("away") or {},
            "is_live": bool(match.get("is_live")),
            "is_finished": bool(match.get("is_finished")),
            "status_str": match.get("status_str") or "",
        }

    def _start_match_sse(self, match):
        self._stop_match_sse()
        ref = self._build_match_ref(match)
        if not ref:
            return
        stop_ev = threading.Event()
        self._sse_stop_event = stop_ev
        mid = ref["match_id"]
        base_u = self.sports_backend.base_url()

        def _worker():
            try:
                requests.post(f"{base_u}/api/v1/match/subscribe", json=ref, timeout=4)
            except Exception:
                pass
            while not stop_ev.is_set() and self.app_running:
                try:
                    with requests.get(f"{base_u}/sse/match/{mid}", stream=True, timeout=(4, 25)) as resp:
                        ev_name = "message"
                        data_lines = []
                        for raw_ln in resp.iter_lines(decode_unicode=True):
                            if stop_ev.is_set() or not self.app_running:
                                break
                            if raw_ln is None:
                                continue
                            ln = raw_ln.strip()
                            if not ln:
                                if data_lines:
                                    raw_json = "\n".join(data_lines)
                                    data_lines.clear()
                                    if ev_name in ("snapshot", "update"):
                                        try:
                                            payload = json.loads(raw_json)
                                            self.after(0, lambda p=payload, m_id=mid: self._on_backend_snapshot(p, m_id))
                                        except Exception:
                                            pass
                                ev_name = "message"
                            elif ln.startswith("event:"):
                                ev_name = ln.split(":", 1)[1].strip()
                            elif ln.startswith("data:"):
                                data_lines.append(ln.split(":", 1)[1].strip())
                except Exception:
                    pass
                if stop_ev.wait(2.0):
                    break

        t = threading.Thread(target=_worker, daemon=True)
        self._sse_thread = t
        t.start()

    def _stop_match_sse(self):
        if self._sse_stop_event is not None:
            self._sse_stop_event.set()
            self._sse_stop_event = None

    def _on_backend_snapshot(self, payload, match_id=None):
        if not self.app_running or not self.current_match:
            return
        if match_id is not None and str(self.current_match.get("match_id")) != str(match_id):
            return
        self._latest_snapshot = payload
        raw_events = (payload or {}).get("events") or []
        if self.mc_tab_var.get() == "📊 Statistiche" and self._complete_stats_panel is not None:
            try:
                if self._complete_stats_panel.winfo_exists():
                    self._complete_stats_panel.render_payload(payload)
            except Exception:
                pass
        try:
            self.live_overlay.update_hud(payload, [])
        except Exception:
            pass
        if self.mc_tab_var.get() == "📋 Eventi" and raw_events and self.current_match and int(self.current_match.get("sport_type", 1) or 1) != 1:
            rows_norm = [self._format_snapshot_event_row(nev) for nev in raw_events]
            self._render_mc_events_list(rows_norm)

    def _format_snapshot_event_row(self, nev):
        clk_str = format_clock_label(nev)
        ev_type = str(nev.get("type") or "").strip().lower()
        subtype = str(nev.get("subtype") or "").strip().lower()
        raw_d = nev.get("raw") if isinstance(nev.get("raw"), dict) else {}

        # Tipologia esplicita in italiano
        label = SPORT_EVENT_LABELS.get(ev_type) or SPORT_EVENT_LABELS.get(subtype)
        desc_txt = str(nev.get("description") or "").strip()
        # Evita etichette opache come "Evento #123"
        if re.match(r"^evento\s*#\d+$", desc_txt, re.I):
            desc_txt = ""
        if not label:
            label = desc_txt or "Azione di gioco"

        player_txt = str(nev.get("player") or "").strip()
        if ev_type == "substitution" and raw_d:
            sub_in = str(raw_d.get("sub_in") or "").strip()
            sub_out = str(raw_d.get("sub_out") or "").strip()
            if sub_in and sub_out:
                player_txt = f"Entra: {sub_in}  •  Esce: {sub_out}"
            elif sub_in:
                player_txt = f"Entra: {sub_in}"
            elif sub_out:
                player_txt = f"Esce: {sub_out}"
        elif ev_type in ("goal", "penalty_goal", "own_goal") and raw_d.get("assist"):
            assist_p = str(raw_d.get("assist") or "").strip()
            if player_txt and assist_p and assist_p.lower() not in player_txt.lower():
                player_txt = f"{player_txt} (Assist: {assist_p})"

        score_txt = str(raw_d.get("score") or nev.get("score") or "").strip()
        return {
            "id": nev.get("id"),
            "ev_type": ev_type,
            "subtype": subtype,
            "minute": clk_str.rstrip("'"),
            "side": "Casa" if nev.get("team") == "home" else ("Ospiti" if nev.get("team") == "away" else ""),
            "label": label,
            "desc": desc_txt if (desc_txt and desc_txt.lower() != label.lower() and desc_txt.lower() not in player_txt.lower()) else "",
            "player": player_txt,
            "score": score_txt,
        }

    def _get_event_png_icon(self, ev_type="", label="", subtype="", size=22):
        icon_name = _resolve_event_icon_name(ev_type=ev_type, label=label, subtype=subtype)
        cache = getattr(self, "_event_icon_cache", None)
        if cache is None:
            cache = {}
            self._event_icon_cache = cache
        key = (icon_name, size)
        if key in cache:
            return cache[key]
        path = _resolve_asset(os.path.join("assets", "events", f"{icon_name}.png"))
        if not os.path.isfile(path):
            path = _resolve_asset(os.path.join("assets", "events", "generic_event.png"))
        if not os.path.isfile(path):
            cache[key] = None
            return None
        try:
            pil_img = Image.open(path).convert("RGBA")
            c_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(size, size))
            cache[key] = c_img
            return c_img
        except Exception:
            cache[key] = None
            return None

    def _get_event_tk_icon(self, ev_type="", label="", subtype="", size=22):
        icon_name = _resolve_event_icon_name(ev_type=ev_type, label=label, subtype=subtype)
        cache = getattr(self, "_event_tk_icon_cache", None)
        if cache is None:
            cache = {}
            self._event_tk_icon_cache = cache
        key = (icon_name, size)
        if key in cache:
            return cache[key]
        path = _resolve_asset(os.path.join("assets", "events", f"{icon_name}.png"))
        if not os.path.isfile(path):
            path = _resolve_asset(os.path.join("assets", "events", "generic_event.png"))
        if not os.path.isfile(path):
            cache[key] = None
            return None
        try:
            pil_img = Image.open(path).convert("RGBA").resize((size, size), Image.LANCZOS)
            photo = ImageTk.PhotoImage(pil_img)
            cache[key] = photo
            return photo
        except Exception:
            cache[key] = None
            return None

    def _render_mc_events_list(self, rows):
        ev_sig = tuple(
            (str(ev.get("ev_type") or ""), str(ev.get("subtype") or ""), str(ev.get("minute") or ""),
             str(ev.get("side") or ""), str(ev.get("label") or ""),
             str(ev.get("desc") or ""), str(ev.get("player") or ""), str(ev.get("score") or ""))
            for ev in (rows or [])
        )
        if ev_sig == getattr(self, "_last_mc_events_sig", None) and self.mc_scroll.winfo_children():
            return
        self._last_mc_events_sig = ev_sig

        old_children = list(self.mc_scroll.winfo_children())
        inner = ctk.CTkFrame(self.mc_scroll, fg_color="transparent")

        if not rows:
            ctk.CTkLabel(inner, text="Nessun evento registrato finora.", text_color=C_TEXT_DIM).pack(pady=24)
        else:
            surf_bg = _tk_color(C_BG_SURFACE)
            card_bg = _tk_color(C_BG_CARD)
            inp_bg = _tk_color(C_BG_INPUT)
            bd_col = _tk_color(C_BORDER)
            live_col = _tk_color(C_LIVE)
            acc_l = _tk_color(C_ACCENT_LIGHT)
            dim_col = _tk_color(C_TEXT_DIM)
            main_col = _tk_color(C_TEXT_MAIN)
            sub_col = _tk_color(C_TEXT_SUB)

            f_min = _get_canvas_tkfont("Consolas", 11, "bold")
            f_side = _get_canvas_tkfont("Segoe UI", 9, "bold")
            f_score = _get_canvas_tkfont("Consolas", 12, "bold")
            f_act = _get_canvas_tkfont("Segoe UI", 11, "bold")
            f_plr = _get_canvas_tkfont("Segoe UI", 11, "normal")

            for ev in rows:
                m_raw = str(ev.get("minute") or "").strip().rstrip("'")
                m_lbl = f"{m_raw}'" if m_raw else "-"
                side = str(ev.get("side") or "")
                side_col = live_col if side == "Casa" else (acc_l if side == "Ospiti" else dim_col)
                score_txt = str(ev.get("score") or "").strip()

                lbl_txt = str(ev.get("label") or "Azione di gioco").strip()
                desc_txt = str(ev.get("desc") or "").strip()
                if re.match(r"^evento\s*#\d+$", lbl_txt, re.I):
                    lbl_txt = desc_txt if (desc_txt and not re.match(r"^evento\s*#\d+$", desc_txt, re.I)) else "Azione di gioco"
                if re.match(r"^evento\s*#\d+$", desc_txt, re.I):
                    desc_txt = ""
                player_txt = str(ev.get("player") or "").strip()

                if desc_txt and desc_txt.lower() not in lbl_txt.lower() and desc_txt.lower() not in player_txt.lower():
                    action_line = f"{lbl_txt} • {desc_txt}"
                else:
                    action_line = lbl_txt

                act_col = main_col
                low_act = action_line.lower()
                if any(k in low_act for k in ("gol", "rigore segnato", "home run", "tripla", "canestro", "set vinto", "checkout", "180", "bandiera verde")):
                    act_col = live_col
                elif any(k in low_act for k in ("rosso", "espuls", "sbagliato", "bandiera rossa", "fallo", "penalit", "wicket")):
                    act_col = "#FF6B8B"
                elif any(k in low_act for k in ("giallo", "safety car", "bandiera gialla")):
                    act_col = "#FACC15"
                elif any(k in low_act for k in ("var", "sostituz", "pit stop", "tiebreak", "break")):
                    act_col = acc_l

                ev_photo = self._get_event_tk_icon(
                    ev_type=ev.get("ev_type", ""),
                    label=lbl_txt,
                    subtype=ev.get("subtype", ""),
                    size=22,
                )

                row_h = 52 if player_txt else 44
                rcnv = tk.Canvas(inner, height=row_h, bg=surf_bg, highlightthickness=0, bd=0)
                rcnv.pack(fill="x", padx=6, pady=3)
                rcnv._ev_photo_ref = ev_photo

                def _draw_ev(e=None, c=rcnv, rh=row_h, ml=m_lbl, sd=side, sc=side_col,
                             sc_txt=score_txt, ph=ev_photo, al=action_line, ac=act_col, pt=player_txt):
                    try:
                        if not c.winfo_exists():
                            return
                        w = max(180, int((e.width if e is not None else c.winfo_width()) or 0))
                        c.delete("all")
                        c.create_rectangle(0, 0, w - 1, rh - 1, fill=card_bg, outline=bd_col, width=1)
                        # Minute + side box
                        c.create_rectangle(8, 6, 74, rh - 6, fill=inp_bg, outline="")
                        if sd:
                            c.create_text(41, 17, text=ml, font=f_min, fill=live_col, anchor="center")
                            c.create_text(41, rh - 15, text=sd, font=f_side, fill=sc, anchor="center")
                        else:
                            c.create_text(41, rh // 2, text=ml, font=f_min, fill=live_col, anchor="center")

                        x_cur = 82
                        if ph is not None:
                            c.create_rectangle(x_cur, (rh - 34) // 2, x_cur + 34, (rh + 34) // 2, fill=inp_bg, outline="")
                            c.create_image(x_cur + 17, rh // 2, image=ph, anchor="center")
                            x_cur += 42

                        right_lim = w - 10
                        if sc_txt:
                            sw = max(40, f_score.measure(sc_txt) + 16)
                            sx0 = w - 10 - sw
                            c.create_rectangle(sx0, (rh - 24) // 2, w - 10, (rh + 24) // 2, fill=inp_bg, outline="")
                            c.create_text((sx0 + w - 10) // 2, rh // 2, text=sc_txt, font=f_score, fill=acc_l, anchor="center")
                            right_lim = sx0 - 8

                        avail = max(40, right_lim - x_cur)
                        if pt:
                            c.create_text(x_cur, 16, text=_truncate_text_tk(f_act, al, avail), font=f_act, fill=ac, anchor="w")
                            c.create_text(x_cur, rh - 15, text=_truncate_text_tk(f_plr, pt, avail), font=f_plr, fill=sub_col, anchor="w")
                        else:
                            c.create_text(x_cur, rh // 2, text=_truncate_text_tk(f_act, al, avail), font=f_act, fill=ac, anchor="w")
                    except Exception:
                        pass

                rcnv.bind("<Configure>", _draw_ev, add="+")
                rcnv.after(10, _draw_ev)

        try:
            inner.update_idletasks()
        except Exception:
            pass
        inner.pack(fill="both", expand=True)
        for w in old_children:
            try:
                w.destroy()
            except Exception:
                pass

    def _mount_complete_stats_panel(self, force_fetch=False):
        for w in self.mc_scroll.winfo_children():
            w.destroy()
        panel = CompleteStatsPanel(
            self.mc_scroll,
            on_refresh=self._force_refresh_backend_snapshot,
            on_open_mapping=self._open_mapping_override_dialog,
        )
        panel.pack(fill="both", expand=True)
        self._complete_stats_panel = panel
        if self._latest_snapshot is not None:
            panel.render_payload(self._latest_snapshot)
        if force_fetch or self._latest_snapshot is None:
            self._force_refresh_backend_snapshot()

    def _force_refresh_backend_snapshot(self):
        match = self.current_match
        if not match:
            return
        mid = match["match_id"]
        st_type = match["sport_type"]
        base_u = self.sports_backend.base_url()

        def _w():
            try:
                ref = self._build_match_ref(match)
                if ref:
                    requests.post(f"{base_u}/api/v1/match/subscribe", json=ref, timeout=3)
                r = requests.get(f"{base_u}/api/v1/match/{mid}/snapshot?sport_type={st_type}&force=1", timeout=8)
                if r.status_code == 200:
                    payload = r.json()
                    self.after(0, lambda p=payload, m_id=mid: self._on_backend_snapshot(p, m_id))
            except Exception:
                pass
        threading.Thread(target=_w, daemon=True).start()

    def _open_mapping_override_dialog(self):
        match = self.current_match
        if not match:
            return
        mid = str(match["match_id"])
        title = match.get("event_title") or f"{match['home']['name']} vs {match['away']['name']}"
        all_maps = self.provider_registry.mapping_store.list_all()
        cur_entries = all_maps.get(mid) or {}
        cur_mapping = None
        if cur_entries:
            pname, pdata = next(iter(cur_entries.items()))
            cur_mapping = {"provider_name": pname, **pdata}
        providers = sorted(self.provider_registry.providers.keys())

        def _save_override(provider_name, provider_match_id):
            if not provider_match_id:
                try:
                    requests.delete(
                        f"{self.sports_backend.base_url()}/api/v1/admin/mappings",
                        params={"match_id": mid, "provider_name": provider_name},
                        timeout=3,
                    )
                except Exception:
                    pass
                self._force_refresh_backend_snapshot()
                return
            try:
                requests.post(
                    f"{self.sports_backend.base_url()}/api/v1/admin/mappings",
                    json={"match_id": mid, "provider_name": provider_name, "provider_match_id": provider_match_id},
                    timeout=3,
                )
            except Exception:
                pass
            self._force_refresh_backend_snapshot()

        MappingOverrideDialog(self, mid, title, providers, cur_mapping, on_save=_save_override)

    def _query_mpv_time_pos_async(self):
        now = time.time()
        if (now - self._mpv_last_probe_ts) < 0.45:
            return
        self._mpv_last_probe_ts = now
        if not self.mpv_proc or self.mpv_proc.poll() is not None:
            return

        def _w():
            try:
                payload = json.dumps({"command": ["get_property", "time-pos"]}).encode("utf-8") + b"\n"
                with open(self.mpv_ipc_pipe, "r+b", buffering=0) as pipe:
                    pipe.write(payload)
                    line = pipe.readline()
                    if line:
                        obj = json.loads(line.decode("utf-8", errors="ignore"))
                        if isinstance(obj.get("data"), (int, float)):
                            self._mpv_cached_time_pos = float(obj["data"])
            except Exception:
                pass
        threading.Thread(target=_w, daemon=True).start()

    def on_close(self):
        self.app_running = False
        self._stop_match_sse()
        self._stop_casting(silent=True)
        self._hide_host_tooltip()
        self._cancel_countdown_timer(hide=False)
        self._stop_pip_wheel_hook()
        self._stop_all_engines()
        try:
            self.live_overlay.destroy()
        except Exception:
            pass
        try:
            self.sports_backend.shutdown()
        except Exception:
            pass
        try:
            self.engine.hls_proxy.shutdown()
        except Exception:
            pass
        try:
            self._logo_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        try:
            global _BADGE_EXECUTOR
            if _BADGE_EXECUTOR is not None:
                _BADGE_EXECUTOR.shutdown(wait=False, cancel_futures=True)
                _BADGE_EXECUTOR = None
        except Exception:
            pass
        self.save_config()
        self.destroy()


if __name__ == "__main__":
    app = VaznDesktopApp()
    app.mainloop()
