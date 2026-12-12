from __future__ import annotations

def _scena_tw_ensure_vendor_paths():
    import os, sys
    here = os.path.dirname(os.path.abspath(__file__))
    for rel in ("", "vendor", os.path.join("vendor", "twixy_ui")):
        cand = os.path.abspath(os.path.join(here, rel)) if rel else here
        if os.path.isdir(cand) and cand not in sys.path:
            sys.path.insert(0, cand)

try:
    from backend.config import (  # type: ignore
        PROJECT_ROOT,
        RESOURCES_DIR,
        ensure_vendor_paths,
        load_local_config,
        save_local_config,
    )
except Exception:
    import json as _json, os as _os
    PROJECT_ROOT = _os.path.dirname(_os.path.abspath(__file__))
    RESOURCES_DIR = PROJECT_ROOT
    ensure_vendor_paths = _scena_tw_ensure_vendor_paths

    def load_local_config():
        cfg_p = _os.path.join(PROJECT_ROOT, "config.local.json")
        if _os.path.isfile(cfg_p):
            try:
                with open(cfg_p, "r", encoding="utf-8") as _f:
                    return _json.load(_f)
            except Exception:
                return {}
        return {}

    def save_local_config(data):
        cfg_p = _os.path.join(PROJECT_ROOT, "config.local.json")
        with open(cfg_p, "w", encoding="utf-8") as _f:
            _json.dump(data or {}, _f, indent=2, ensure_ascii=False)

"""Adapter SCENA per Twitch (TwixyEngine + GQL + OAuth Device Flow)."""


import datetime
import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

def _scena_load_local_rel(rel_module: str):
    import importlib.util, os, sys
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    parts = [p for p in rel_module.split(".") if p]
    if not parts or parts == ["__init__"]:
        cands = [os.path.join(here, "__init__.py")]
        mod_name = "_scena_tw_" + os.path.basename(here) + "_init"
    else:
        rel_py = os.path.join(*parts) + ".py"
        rel_pkg = os.path.join(*parts, "__init__.py")
        cands = [
            os.path.join(here, rel_py),
            os.path.join(here, rel_pkg),
            os.path.join(here, "vendor", "twixy_ui", rel_py),
            os.path.join(here, "vendor", "twixy_ui", rel_pkg),
            os.path.join(here, "vendor", rel_py),
            os.path.join(here, "vendor", rel_pkg),
        ]
        # Ricerca ricorsiva fino a 3 livelli sotto 'here' se non trovato nei percorsi noti
        for root_d, dirs, files in os.walk(here):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            depth = len(os.path.relpath(root_d, here).split(os.sep))
            if depth <= 3:
                cands.append(os.path.join(root_d, rel_py))
                cands.append(os.path.join(root_d, rel_pkg))
        mod_name = "_scena_tw_" + "_".join(parts)

    if mod_name in sys.modules:
        return sys.modules[mod_name]

    for cand in cands:
        if cand and os.path.isfile(cand):
            cand_dir = os.path.dirname(os.path.abspath(cand))
            if cand_dir not in sys.path:
                sys.path.insert(0, cand_dir)
            spec = importlib.util.spec_from_file_location(mod_name, cand)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
                return mod

    return __import__(".".join(parts), fromlist=["*"])
TWITCH_GQL_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
TWITCH_TV_CLIENT_ID = "ue6666qo983tsx6so1t0vnawi233wa"
TWITCH_ANDROID_CLIENT_ID = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"
TWITCH_DEVICE_CLIENT_ID = TWITCH_TV_CLIENT_ID
TWITCH_OAUTH_URL = "https://id.twitch.tv/oauth2"
TWITCH_GQL_URL = "https://gql.twitch.tv/gql"

_CLIENT_PROFILES: Dict[str, Dict[str, str]] = {
    "kimne78kx3ncx6brgo4mv6wki5h1ko": {
        "origin": "https://www.twitch.tv",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
    "ue6666qo983tsx6so1t0vnawi233wa": {
        "origin": "https://android.tv.twitch.tv",
        "ua": "Mozilla/5.0 (Linux; Android 7.1; Smart Box C1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
    "kd1unb4b3q4t58fwlpcbzcbnm76a8fp": {
        "origin": "https://www.twitch.tv",
        "ua": "Dalvik/2.1.0 (Linux; U; Android 16; SM-S911B Build/TP1A.220624.014) tv.twitch.android.app/31.8.0/3108006",
    },
    "r8s4dac0uhzifbpu9sjdiwzctle17ff": {
        "origin": "https://m.twitch.tv",
        "ua": "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    },
}


class TwitchOfflineError(RuntimeError):
    def __init__(self, message: str, channel: str = "") -> None:
        super().__init__(message)
        self.channel = channel


class TwitchAdapterError(RuntimeError):
    pass


class _EmbeddedMpvHost:
    """Finestra Win32 per MPV integrato: WS_CHILD dentro Electron o WS_POPUP topmost in PiP con scroll-resize in scala."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hwnd: int = 0
        self._parent_hwnd: int = 0
        self._thread: Optional[threading.Thread] = None
        self._ready_ev = threading.Event()
        self._init_bounds = (0, 0, 1, 1, False)
        self._last_embedded_bounds = (0, 0, 640, 360, True)
        self._pip_mode: bool = False
        self._destroying: bool = False
        self._pip_width: int = 448
        self._pip_aspect: float = 16.0 / 9.0
        self._on_exit_pip_cb = None
        self._on_toggle_pause_cb = None
        self._on_stop_cb = None

    def ensure(self, parent_hwnd: int, x: int, y: int, width: int, height: int, visible: bool = True) -> int:
        if os.name != "nt" or int(parent_hwnd or 0) <= 0:
            return 0
        p_hwnd = int(parent_hwnd)
        with self._lock:
            self._last_embedded_bounds = (max(0, int(x)), max(0, int(y)), max(1, int(width)), max(1, int(height)), bool(visible))
            if self._hwnd and self._parent_hwnd == p_hwnd:
                if not self._pip_mode:
                    self._apply_bounds_locked(x, y, width, height, visible)
                return self._hwnd
            if self._hwnd and self._parent_hwnd != p_hwnd:
                self._destroy_locked()
            self._parent_hwnd = p_hwnd
            self._pip_mode = False
            self._destroying = False
            self._init_bounds = self._last_embedded_bounds
            self._ready_ev.clear()
            self._thread = threading.Thread(target=self._run_loop, args=(p_hwnd,), daemon=True, name="scena-mpv-hwnd")
            self._thread.start()
        self._ready_ev.wait(timeout=2.5)
        with self._lock:
            if self._hwnd and not self._pip_mode:
                self._apply_bounds_locked(x, y, width, height, visible)
            return self._hwnd

    def _run_loop(self, parent_hwnd: int) -> None:
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            gdi32 = ctypes.windll.gdi32

            WNDPROCTYPE = ctypes.WINFUNCTYPE(
                ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
            )
            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = ctypes.c_ssize_t

            def _wndproc(hwnd, msg, wparam, lparam):















                hwnd_p = ctypes.c_void_p(hwnd)















                drag_state = getattr(self, "_pip_drag_state", None)















                if drag_state is None:















                    drag_state = {"active": False, "fx": 0.5, "fy": 0.5, "last_down_mono": 0.0}















                    self._pip_drag_state = drag_state















                EnumChildProc_t = getattr(self, "_pip_enum_child_proc_t", None)















                if EnumChildProc_t is None:















                    EnumChildProc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)















                    self._pip_enum_child_proc_t = EnumChildProc_t
                def _sync_child_windows(cw, ch_h):















                    if cw <= 4 or ch_h <= 4:















                        return















                    try:















                        def _resize_ch(ch_hwnd, _lp):















                            user32.SetWindowPos(















                                ctypes.c_void_p(ch_hwnd),















                                None,















                                0,















                                0,















                                int(cw),















                                int(ch_h),















                                0x0004 | 0x0010 | 0x4000,  # SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS















                            )















                            return True















                        cb = EnumChildProc_t(_resize_ch)















                        user32.EnumChildWindows(hwnd_p, cb, 0)















                    except Exception:















                        pass
                def _exit_pip_now():















                    drag_state["active"] = False















                    try:















                        user32.ReleaseCapture()















                    except Exception:















                        pass















                    with self._lock:















                        self._apply_pip_locked(False, getattr(self, "_pip_width", 448))















                    cb_exit = getattr(self, "_on_exit_pip_cb", None)















                    if callable(cb_exit):















                        try:















                            threading.Thread(target=cb_exit, daemon=True).start()















                        except Exception:















                            pass
                if msg == 0x0083 and self._pip_mode:  # WM_NCCALCSIZE -> 100% borderless anche con WS_THICKFRAME















                    return 0















                if msg == 0x0084 and self._pip_mode:  # WM_NCHITTEST (bordi 10px resize nativo, interno HTCLIENT drag fluido)















                    rc = wintypes.RECT()















                    if user32.GetWindowRect(hwnd_p, ctypes.byref(rc)):















                        px = ctypes.c_short(lparam & 0xFFFF).value















                        py = ctypes.c_short((lparam >> 16) & 0xFFFF).value















                        b = 10















                        on_l = px < rc.left + b















                        on_r = px >= rc.right - b















                        on_t = py < rc.top + b















                        on_b = py >= rc.bottom - b















                        if on_t and on_l:















                            return 13  # HTTOPLEFT















                        if on_t and on_r:















                            return 14  # HTTOPRIGHT















                        if on_b and on_l:















                            return 16  # HTBOTTOMLEFT















                        if on_b and on_r:















                            return 17  # HTBOTTOMRIGHT















                        if on_l:















                            return 10  # HTLEFT















                        if on_r:















                            return 11  # HTRIGHT















                        if on_t:















                            return 12  # HTTOP















                        if on_b:















                            return 15  # HTBOTTOM















                        return 1  # HTCLIENT (drag non-bloccante compatibile con rotella)















                if msg == 0x0214 and self._pip_mode and lparam:  # WM_SIZING -> blocca aspect ratio 16:9 su tutti gli 8 lati















                    try:















                        rc = ctypes.cast(ctypes.c_void_p(lparam), ctypes.POINTER(wintypes.RECT)).contents















                        sw = int(user32.GetSystemMetrics(0) or 1920)















                        max_w = max(480, int(sw * 0.65))















                        min_w = 240















                        aspect = float(getattr(self, "_pip_aspect", 0.0) or 0.0)















                        if aspect <= 0.4:















                            aspect = 16.0 / 9.0















                        w = int(rc.right - rc.left)















                        h = int(rc.bottom - rc.top)















                        edge = int(wparam)















                        if edge in (1, 2):  # LEFT / RIGHT















                            nw = max(min_w, min(max_w, w))















                            nh = max(1, int(round(nw / aspect)))















                            if edge == 1:















                                rc.left = rc.right - nw















                            else:















                                rc.right = rc.left + nw















                            rc.bottom = rc.top + nh















                        elif edge in (3, 6):  # TOP / BOTTOM















                            nw = max(min_w, min(max_w, int(round(h * aspect))))















                            nh = max(1, int(round(nw / aspect)))















                            if edge == 3:















                                rc.top = rc.bottom - nh















                            else:















                                rc.bottom = rc.top + nh















                            rc.right = rc.left + nw















                        else:  # 4=TL, 5=TR, 7=BL, 8=BR















                            nw = max(min_w, min(max_w, int(round((w + h * aspect) * 0.5))))















                            nh = max(1, int(round(nw / aspect)))















                            if edge in (4, 7):















                                rc.left = rc.right - nw















                            else:















                                rc.right = rc.left + nw















                            if edge in (4, 5):















                                rc.top = rc.bottom - nh















                            else:















                                rc.bottom = rc.top + nh















                        return 1















                    except Exception:















                        pass















                if msg == 0x0005:  # WM_SIZE -> aggiorna subito il rettangolo del child HWND di MPV















                    cw = int(lparam & 0xFFFF)















                    ch_h = int((lparam >> 16) & 0xFFFF)















                    if cw > 10 and ch_h > 10:















                        if self._pip_mode:















                            self._pip_width = cw















                        _sync_child_windows(cw, ch_h)















                    return 0















                if msg == 0x0232 and self._pip_mode:  # WM_EXITSIZEMOVE -> sync finale rettangolo figlio MPV















                    crc = wintypes.RECT()















                    if user32.GetClientRect(hwnd_p, ctypes.byref(crc)):















                        cw = int(crc.right - crc.left)















                        ch_h = int(crc.bottom - crc.top)















                        if cw > 10 and ch_h > 10:















                            self._pip_width = cw















                            _sync_child_windows(cw, ch_h)















                    user32.InvalidateRect(hwnd_p, None, False)















                    user32.UpdateWindow(hwnd_p)















                    return 0















                if msg == 0x0201 and self._pip_mode:  # WM_LBUTTONDOWN -> drag fluido o doppio click per uscire















                    now_m = time.monotonic()















                    if (now_m - drag_state["last_down_mono"]) <= 0.30:















                        drag_state["last_down_mono"] = 0.0















                        _exit_pip_now()















                        return 0















                    drag_state["last_down_mono"] = now_m















                    rc = wintypes.RECT()















                    pt = wintypes.POINT()















                    if user32.GetWindowRect(hwnd_p, ctypes.byref(rc)) and user32.GetCursorPos(ctypes.byref(pt)):















                        rw = max(1, int(rc.right - rc.left))















                        rh = max(1, int(rc.bottom - rc.top))















                        drag_state["fx"] = min(1.0, max(0.0, (int(pt.x) - int(rc.left)) / float(rw)))















                        drag_state["fy"] = min(1.0, max(0.0, (int(pt.y) - int(rc.top)) / float(rh)))















                        drag_state["active"] = True















                        user32.SetCapture(hwnd_p)















                    return 0















                if msg == 0x0200 and self._pip_mode and drag_state["active"]:  # WM_MOUSEMOVE -> sposta con SWP_NOSIZE















                    if not (user32.GetKeyState(0x01) & 0x8000):















                        drag_state["active"] = False















                        user32.ReleaseCapture()















                        return 0















                    rc = wintypes.RECT()















                    pt = wintypes.POINT()















                    if user32.GetWindowRect(hwnd_p, ctypes.byref(rc)) and user32.GetCursorPos(ctypes.byref(pt)):















                        cur_w = max(1, int(rc.right - rc.left))















                        cur_h = max(1, int(rc.bottom - rc.top))















                        nx = int(round(int(pt.x) - drag_state["fx"] * cur_w))















                        ny = int(round(int(pt.y) - drag_state["fy"] * cur_h))















                        vx = int(user32.GetSystemMetrics(76) or 0)















                        vy = int(user32.GetSystemMetrics(77) or 0)















                        vw = int(user32.GetSystemMetrics(78) or user32.GetSystemMetrics(0) or 1920)















                        vh = int(user32.GetSystemMetrics(79) or user32.GetSystemMetrics(1) or 1080)















                        nx = max(vx, min(vx + vw - cur_w, nx))















                        ny = max(vy, min(vy + vh - cur_h, ny))















                        user32.SetWindowPos(















                            hwnd_p,















                            ctypes.c_void_p(-1),















                            nx,















                            ny,















                            0,















                            0,















                            0x0001 | 0x0010,  # SWP_NOSIZE | SWP_NOACTIVATE















                        )















                    return 0















                if msg in (0x0202, 0x0215) and drag_state["active"]:  # WM_LBUTTONUP / WM_CAPTURECHANGED















                    drag_state["active"] = False















                    if msg == 0x0202:















                        user32.ReleaseCapture()















                    return 0















                if msg == 0x020A and self._pip_mode:  # WM_MOUSEWHEEL -> scale PiP in aspect ratio















                    delta = ctypes.c_short((wparam >> 16) & 0xFFFF).value















                    step = 48 if delta > 0 else -48















                    with self._lock:















                        self._resize_pip_wheel_locked(step)















                    return 0















                if msg in (0x00A3, 0x0203, 0x00A5, 0x0205) and self._pip_mode:  # DblClick / RightClick -> exit PiP















                    _exit_pip_now()















                    return 0















                if msg == 0x0100 and wparam == 0x1B and self._pip_mode:  # ESC -> exit PiP















                    _exit_pip_now()















                    return 0















                if msg == 0x0010:  # WM_CLOSE















                    if self._pip_mode and not getattr(self, "_destroying", False):















                        with self._lock:















                            self._apply_pip_locked(False, 448, 252)















                        return 0















                    user32.DestroyWindow(hwnd_p)















                    return 0















                if msg == 0x0002:  # WM_DESTROY















                    user32.PostQuitMessage(0)















                    return 0















                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc_ref = WNDPROCTYPE(_wndproc)

            class WNDCLASSEXW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.UINT),
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROCTYPE),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HICON),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON),
                ]

            hinst = kernel32.GetModuleHandleW(None)
            cls_name = f"ScenaMpvHost_{os.getpid()}_{id(self)}"
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.style = 0x0003  # CS_HREDRAW | CS_VREDRAW
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.hbrBackground = gdi32.GetStockObject(4)  # BLACK_BRUSH
            wc.lpszClassName = cls_name
            user32.RegisterClassExW(ctypes.byref(wc))

            WS_CHILD = 0x40000000
            WS_CLIPSIBLINGS = 0x04000000
            WS_CLIPCHILDREN = 0x02000000
            WS_DISABLED = 0x08000000
            WS_VISIBLE = 0x10000000

            x, y, w, h, vis = self._init_bounds
            style = WS_CHILD | WS_CLIPSIBLINGS | WS_CLIPCHILDREN | WS_DISABLED | (WS_VISIBLE if vis else 0)
            user32.CreateWindowExW.restype = wintypes.HWND
            hwnd = user32.CreateWindowExW(
                0,
                cls_name,
                "SCENA PiP",
                style,
                x,
                y,
                w,
                h,
                wintypes.HWND(parent_hwnd),
                None,
                hinst,
                None,
            )
            with self._lock:
                self._hwnd = int(hwnd or 0)
            try:
                dwmapi = ctypes.windll.dwmapi
                dark = ctypes.c_int(1)
                dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 20, ctypes.byref(dark), ctypes.sizeof(dark))
            except Exception:
                pass
            self._ready_ev.set()
            if not hwnd:
                return

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            self._ready_ev.set()
        finally:
            with self._lock:
                self._hwnd = 0
                self._pip_mode = False

    def _apply_bounds_locked(self, x: int, y: int, width: int, height: int, visible: bool) -> None:
        if os.name != "nt" or not self._hwnd:
            return
        self._last_embedded_bounds = (int(x), int(y), max(1, int(width)), max(1, int(height)), bool(visible))
        if self._pip_mode:
            return
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            # Allinea il processo Python al DPI Per-Monitor V2 di Electron (evita doppio scaling fuori dal frame/PiP)
            if not getattr(self, "_dpi_aware_set", False):
                self._dpi_aware_set = True
                try:
                    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
                except Exception:
                    try:
                        ctypes.windll.shcore.SetProcessDpiAwareness(2)
                    except Exception:
                        pass
            HWND_TOP = 0
            SWP_NOACTIVATE = 0x0010
            SWP_NOZORDER = 0x0004
            SWP_SHOWWINDOW = 0x0040
            SWP_HIDEWINDOW = 0x0080
            SW_HIDE = 0
            SW_SHOWNA = 8
            w_px = max(1, int(width))
            h_px = max(1, int(height))

            EnumChildProc_t = getattr(self, "_bounds_enum_child_t", None)
            if EnumChildProc_t is None:
                EnumChildProc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
                self._bounds_enum_child_t = EnumChildProc_t

            if visible and w_px > 4 and h_px > 4:
                user32.SetWindowPos(
                    ctypes.c_void_p(self._hwnd),
                    ctypes.c_void_p(HWND_TOP),
                    int(x),
                    int(y),
                    w_px,
                    h_px,
                    SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )
                # Ridimensiona e mostra subito la finestra figlia di rendering MPV dentro self._hwnd
                def _sync_child_show(ch_hwnd, _lp):
                    user32.SetWindowPos(
                        ctypes.c_void_p(ch_hwnd),
                        None,
                        0,
                        0,
                        w_px,
                        h_px,
                        SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                    )
                    return True
                try:
                    user32.EnumChildWindows(ctypes.c_void_p(self._hwnd), EnumChildProc_t(_sync_child_show), 0)
                except Exception:
                    pass
                user32.ShowWindow(ctypes.c_void_p(self._hwnd), SW_SHOWNA)
                user32.InvalidateRect(ctypes.c_void_p(self._hwnd), None, True)
                user32.UpdateWindow(ctypes.c_void_p(self._hwnd))
            else:
                # Hide sincrono + spostamento fuori schermo: garantisce che i modali HTML restino sempre sopra
                def _sync_child_hide(ch_hwnd, _lp):
                    user32.ShowWindow(ctypes.c_void_p(ch_hwnd), SW_HIDE)
                    return True
                try:
                    user32.EnumChildWindows(ctypes.c_void_p(self._hwnd), EnumChildProc_t(_sync_child_hide), 0)
                except Exception:
                    pass
                user32.ShowWindow(ctypes.c_void_p(self._hwnd), SW_HIDE)
                user32.SetWindowPos(
                    ctypes.c_void_p(self._hwnd),
                    None,
                    -32000,
                    -32000,
                    1,
                    1,
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_HIDEWINDOW,
                )
        except Exception:
            pass

    def _resize_pip_wheel_locked(self, delta_w: int) -> None:















        if os.name != "nt" or not self._hwnd or not self._pip_mode:















            return















        try:















            import ctypes















            from ctypes import wintypes















            user32 = ctypes.windll.user32















            sw = int(user32.GetSystemMetrics(0) or 1920)















            sh = int(user32.GetSystemMetrics(1) or 1080)















            max_w = max(480, int(sw * 0.65))















            min_w = 240















            aspect = float(getattr(self, "_pip_aspect", 0.0) or 0.0)















            if aspect <= 0.4:















                aspect = 16.0 / 9.0















            cur_pip_w = int(getattr(self, "_pip_width", 448) or 448)















            new_w = max(min_w, min(max_w, int(cur_pip_w + delta_w)))















            new_h = max(int(round(min_w / aspect)), int(round(new_w / aspect)))















            rc = wintypes.RECT()















            hwnd_p = ctypes.c_void_p(self._hwnd)















            if user32.GetWindowRect(hwnd_p, ctypes.byref(rc)):















                old_w = max(1, int(rc.right - rc.left))















                old_h = max(1, int(rc.bottom - rc.top))















                if new_w == old_w and new_h == old_h:















                    self._pip_width = new_w















                    return















                pt = wintypes.POINT()















                if user32.GetCursorPos(ctypes.byref(pt)):















                    fx = min(1.0, max(0.0, (int(pt.x) - int(rc.left)) / float(old_w)))















                    fy = min(1.0, max(0.0, (int(pt.y) - int(rc.top)) / float(old_h)))















                    new_x = int(round(int(pt.x) - fx * new_w))















                    new_y = int(round(int(pt.y) - fy * new_h))















                else:















                    new_x = int(rc.left) + (old_w - new_w) // 2















                    new_y = int(rc.top) + (old_h - new_h) // 2
                vx = int(user32.GetSystemMetrics(76) or 0)















                vy = int(user32.GetSystemMetrics(77) or 0)















                vw = int(user32.GetSystemMetrics(78) or sw)















                vh = int(user32.GetSystemMetrics(79) or sh)















                new_x = max(vx + 4, min(vx + vw - new_w - 4, new_x))















                new_y = max(vy + 4, min(vy + vh - new_h - 4, new_y))















                self._pip_width = new_w
                user32.SetWindowPos(















                    hwnd_p,















                    ctypes.c_void_p(-1),  # HWND_TOPMOST















                    new_x,















                    new_y,















                    new_w,















                    new_h,















                    0x0010 | 0x0100,  # SWP_NOACTIVATE | SWP_NOCOPYBITS















                )















                try:















                    EnumChildProc_w = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)















                    def _resize_ch_w(ch_hwnd, _lp):















                        user32.SetWindowPos(















                            ctypes.c_void_p(ch_hwnd),















                            None,















                            0,















                            0,















                            int(new_w),















                            int(new_h),















                            0x0004 | 0x0010 | 0x4000,















                        )















                        return True















                    cb_w = EnumChildProc_w(_resize_ch_w)















                    user32.EnumChildWindows(hwnd_p, cb_w, 0)















                except Exception:















                    pass















                user32.InvalidateRect(hwnd_p, None, False)















                user32.UpdateWindow(hwnd_p)















        except Exception:















            pass

    def _apply_pip_locked(self, enabled: bool, width: int = 448, height: int = 252, title: str = "") -> bool:















        if os.name != "nt" or not self._hwnd:















            return False















        try:















            import ctypes















            from ctypes import wintypes















            user32 = ctypes.windll.user32















            GWL_STYLE = -16















            GWL_EXSTYLE = -20















            WS_CHILD = 0x40000000















            WS_POPUP = 0x80000000















            WS_THICKFRAME = 0x00040000















            WS_CLIPSIBLINGS = 0x04000000















            WS_CLIPCHILDREN = 0x02000000















            WS_DISABLED = 0x08000000















            WS_VISIBLE = 0x10000000















            WS_EX_TOPMOST = 0x00000008















            WS_EX_TOOLWINDOW = 0x00000080















            HWND_TOPMOST = -1















            HWND_NOTOPMOST = -2















            HWND_TOP = 0















            SWP_FRAMECHANGED = 0x0020















            SWP_NOACTIVATE = 0x0010















            SWP_SHOWWINDOW = 0x0040
            hwnd_p = ctypes.c_void_p(self._hwnd)















            if enabled:















                if title:















                    try:















                        user32.SetWindowTextW(hwnd_p, str(title))















                    except Exception:















                        pass















                self._pip_mode = True















                user32.SetParent(hwnd_p, None)















                pip_style = WS_POPUP | WS_THICKFRAME | WS_CLIPSIBLINGS | WS_CLIPCHILDREN | WS_VISIBLE















                user32.SetWindowLongW(hwnd_p, GWL_STYLE, ctypes.c_long(pip_style))















                user32.SetWindowLongW(hwnd_p, GWL_EXSTYLE, ctypes.c_long(WS_EX_TOPMOST | WS_EX_TOOLWINDOW))















                try:















                    dwmapi = ctypes.windll.dwmapi















                    corner = ctypes.c_int(2)















                    dwmapi.DwmSetWindowAttribute(hwnd_p, 33, ctypes.byref(corner), ctypes.sizeof(corner))















                except Exception:















                    pass















                sw = int(user32.GetSystemMetrics(0) or 1920)















                sh = int(user32.GetSystemMetrics(1) or 1080)















                aspect = float(getattr(self, "_pip_aspect", 0.0) or 0.0)















                if aspect <= 0.4:















                    aspect = 16.0 / 9.0















                pw = max(240, min(int(sw * 0.65), int(width or getattr(self, "_pip_width", 448) or 448)))















                ph = int(round(pw / aspect))















                self._pip_width = pw















                px = max(12, sw - pw - 20)















                py = max(12, sh - ph - 64)















                user32.SetWindowPos(















                    hwnd_p,















                    ctypes.c_void_p(HWND_TOPMOST),















                    px,















                    py,















                    pw,















                    ph,















                    SWP_FRAMECHANGED | SWP_SHOWWINDOW | SWP_NOACTIVATE,















                )















                try:















                    EnumChildProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)















                    def _prep_child(ch_hwnd, _lp):















                        ch_p = ctypes.c_void_p(ch_hwnd)















                        user32.EnableWindow(ch_p, False)















                        user32.SetWindowPos(ch_p, None, 0, 0, int(pw), int(ph), 0x0004 | 0x0010 | 0x4000)















                        return True















                    cb_p = EnumChildProc(_prep_child)















                    user32.EnumChildWindows(hwnd_p, cb_p, 0)















                except Exception:















                    pass















                user32.InvalidateRect(hwnd_p, None, False)















                user32.UpdateWindow(hwnd_p)















                return True















            else:















                self._pip_mode = False















                ds = getattr(self, "_pip_drag_state", None)















                if isinstance(ds, dict):















                    ds["active"] = False















                try:















                    user32.ReleaseCapture()















                except Exception:















                    pass















                child_style = WS_CHILD | WS_CLIPSIBLINGS | WS_CLIPCHILDREN | WS_DISABLED | WS_VISIBLE















                user32.SetWindowLongW(hwnd_p, GWL_EXSTYLE, ctypes.c_long(0))















                user32.SetWindowLongW(hwnd_p, GWL_STYLE, ctypes.c_long(child_style))















                if getattr(self, "_parent_hwnd", 0):















                    user32.SetParent(hwnd_p, ctypes.c_void_p(self._parent_hwnd))















                lx, ly, lw, lh, lvis = getattr(self, "_last_embedded_bounds", (0, 0, 854, 480, True))















                user32.SetWindowPos(















                    hwnd_p,















                    ctypes.c_void_p(HWND_NOTOPMOST),















                    lx,















                    ly,















                    max(1, lw),















                    max(1, lh),















                    SWP_FRAMECHANGED | SWP_NOACTIVATE,















                )















                user32.SetWindowPos(















                    hwnd_p,















                    ctypes.c_void_p(HWND_TOP),















                    lx,















                    ly,















                    max(1, lw),















                    max(1, lh),















                    SWP_NOACTIVATE,















                )















                self._apply_bounds_locked(lx, ly, lw, lh, lvis)















                try:















                    EnumChildProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)















                    def _restore_child(ch_hwnd, _lp):















                        user32.SetWindowPos(















                            ctypes.c_void_p(ch_hwnd),















                            None,















                            0,















                            0,















                            max(1, int(lw)),















                            max(1, int(lh)),















                            0x0004 | 0x0010 | 0x4000,















                        )















                        return True















                    cb_r = EnumChildProc(_restore_child)















                    user32.EnumChildWindows(hwnd_p, cb_r, 0)















                except Exception:















                    pass















                return False















        except Exception:















            return self._pip_mode

    def set_pip(self, enabled: bool, width: int = 448, height: int = 252, title: str = "", aspect: float = 0.0) -> bool:
        with self._lock:
            if float(aspect or 0.0) > 0.4:
                self._pip_aspect = float(aspect)
            return self._apply_pip_locked(enabled, width=width, height=height, title=title)

    def is_pip(self) -> bool:
        with self._lock:
            return bool(self._pip_mode)

    def set_bounds(self, x: int, y: int, width: int, height: int, visible: bool) -> None:
        with self._lock:
            self._apply_bounds_locked(x, y, width, height, visible)

    def _destroy_locked(self) -> None:
        if os.name != "nt" or not self._hwnd:
            return
        self._destroying = True
        self._pip_mode = False
        try:
            import ctypes
            user32 = ctypes.windll.user32
            WM_CLOSE = 0x0010
            user32.PostMessageW(ctypes.c_void_p(self._hwnd), WM_CLOSE, 0, 0)
        except Exception:
            pass
        self._hwnd = 0
        self._parent_hwnd = 0

    def destroy(self) -> None:
        with self._lock:
            self._destroy_locked()


class TwitchAdapter:
    """Espone catalogo live, categorie, seguiti, preferiti, OAuth, VOD e flussi HLS ad-free."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: Any = None
        self._ad_server: Any = None
        self._active_live_channel: str = ""
        self._active_live_primary_url: str = ""
        self._active_live_slot_id: str = "main"
        self._device_client_id: str = TWITCH_DEVICE_CLIENT_ID
        self._http = requests.Session()
        _retry = Retry(
            total=3,
            connect=3,
            read=2,
            backoff_factor=0.15,
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset(["GET", "HEAD", "POST"]),
            raise_on_status=False,
        )
        _adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=_retry)
        self._http.mount("http://", _adapter)
        self._http.mount("https://", _adapter)
        self._http.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        })

    def _validate_oauth_token(self, token: str) -> Dict[str, Any]:
        """Valida il token tramite id.twitch.tv/oauth2/validate e restituisce client_id, login, user_id, scopes."""
        tok = str(token or "").strip()
        if not tok:
            return {}
        try:
            r = self._http.get(
                f"{TWITCH_OAUTH_URL}/validate",
                headers={"Authorization": f"OAuth {tok}"},
                timeout=8,
            )
            if r.status_code == 200 and r.content:
                data = r.json()
                if isinstance(data, dict) and data.get("login"):
                    return data
        except Exception:
            pass
        return {}

    @staticmethod
    def _mount_resilient_pool(sess: Any) -> None:
        if sess is None or not hasattr(sess, "mount"):
            return
        try:
            retry_cfg = Retry(
                total=3,
                connect=3,
                read=2,
                backoff_factor=0.15,
                status_forcelist=(502, 503, 504),
                allowed_methods=frozenset(["GET", "HEAD", "POST"]),
                raise_on_status=False,
            )
            adapter = HTTPAdapter(pool_connections=24, pool_maxsize=48, max_retries=retry_cfg)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
        except Exception:
            pass

    @staticmethod
    def _apply_twixy_ad_stripper(core_mod: Any) -> None:
        try:
            from twixy_ui.ad_stripper_headless import apply_ad_stripper_headless  # type: ignore

            apply_ad_stripper_headless(core_mod)
        except Exception:
            pass

    def _ensure_engine(self) -> Any:
        with self._lock:
            if self._engine is None:
                ensure_vendor_paths()
                import xtra_gui_core  # type: ignore

                self._apply_twixy_ad_stripper(xtra_gui_core)
                self._engine = xtra_gui_core.TwixyEngine()
                self._mount_resilient_pool(getattr(self._engine, "session", None))
            cfg = load_local_config()
            tok = str(cfg.get("twitch_oauth_token") or "").strip()
            cid = str(cfg.get("twitch_client_id") or "").strip()
            uid = str(cfg.get("twitch_user_id") or "").strip()
            uname = str(cfg.get("twitch_username") or "").strip().lower()
            if hasattr(self._engine, "oauth_token"):
                self._engine.oauth_token = tok
            if cid and hasattr(self._engine, "auth_client_id"):
                self._engine.auth_client_id = cid
            if uid and hasattr(self._engine, "user_id"):
                self._engine.user_id = uid
            if uname:
                setattr(self._engine, "_user_login", uname)
            if not getattr(self._engine, "device_id", ""):
                setattr(self._engine, "device_id", uuid.uuid4().hex)
            return self._engine

    def _ensure_ad_server(self) -> Any:
        with self._lock:
            if self._ad_server is None:
                ensure_vendor_paths()
                import xtra_gui_core  # type: ignore

                self._apply_twixy_ad_stripper(xtra_gui_core)
                self._ad_server = xtra_gui_core.AdStripperHLSServer()
                self._mount_resilient_pool(getattr(self._ad_server, "http", None))
                # Allinea il proxy AdStripper ai parametri Turbo Low-Latency + buffer 30m di Twixy Claude
                try:
                    cfg = load_local_config()
                    turbo_lvl = max(0, min(2, int(cfg.get("twitch_turbo_level", 1))))
                    self._ad_server.MAX_LIVE_BUFFER_SEC = 1800.0
                    self._ad_server._turbo_zero_delay = turbo_lvl >= 1
                    self._ad_server._turbo_zero_delay_level = turbo_lvl
                    try:
                        from twixy_ui import _state as _tw_st  # type: ignore
                        _tw_st.ACTIVE_TURBO_LEVEL = turbo_lvl
                    except Exception:
                        pass
                    if self._engine is not None:
                        setattr(self._engine, "_turbo_zero_delay", turbo_lvl >= 1)
                    if hasattr(self._ad_server, "set_live_delay_ms"):
                        delay_ms = 150 if turbo_lvl >= 2 else (250 if turbo_lvl == 1 else 1000)
                        self._ad_server.set_live_delay_ms(delay_ms)
                except Exception:
                    pass
            return self._ad_server

    def _gql(
        self,
        query: str,
        variables: Optional[Dict[str, Any]] = None,
        use_auth: bool = False,
        client_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        cid = str(client_id or TWITCH_GQL_CLIENT_ID).strip() or TWITCH_GQL_CLIENT_ID
        prof = _CLIENT_PROFILES.get(cid, _CLIENT_PROFILES[TWITCH_GQL_CLIENT_ID])
        headers: Dict[str, str] = {
            "Client-Id": cid,
            "Content-Type": "application/json",
            "User-Agent": prof["ua"],
            "Origin": prof["origin"],
            "Referer": prof["origin"] + "/",
        }
        if use_auth and token:
            headers["Authorization"] = f"OAuth {token}"

        payload: Dict[str, Any] = {"query": query}
        if variables is not None:
            payload["variables"] = variables

        r = self._http.post(TWITCH_GQL_URL, json=payload, headers=headers, timeout=10)
        if r.status_code != 200:
            raise TwitchAdapterError(f"Twitch GQL HTTP {r.status_code}")
        return r.json() if r.content else {}

    @staticmethod
    def _serialize_stream(raw: Dict[str, Any]) -> Dict[str, Any]:
        login = str(raw.get("login") or raw.get("channel") or "").strip().lower()
        thumb = str(raw.get("thumbnail_url") or raw.get("thumb_url") or "").strip()
        is_live = bool(raw.get("is_live", False))
        if not thumb and login and is_live:
            thumb = f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{login}-640x360.jpg"
        return {
            "source": "twitch",
            "login": login,
            "display_name": str(raw.get("display_name") or login),
            "title": str(raw.get("title") or ""),
            "game": str(raw.get("game") or ""),
            "viewers": int(raw.get("viewers") or 0),
            "is_live": is_live,
            "has_vods": bool(raw.get("has_vods", True)),
            "avatar_url": str(raw.get("avatar_url") or ""),
            "thumbnail_url": thumb,
            "tags": list(raw.get("tags") or [])[:4],
        }

    @staticmethod
    def _serialize_category(raw: Dict[str, Any]) -> Dict[str, Any]:
        name = str(raw.get("name") or raw.get("displayName") or "").strip()
        display_name = str(raw.get("display_name") or raw.get("displayName") or name).strip()
        box = str(raw.get("box_art_url") or raw.get("boxArtURL") or raw.get("avatar_url") or "").strip()
        box = box.replace("{width}", "285").replace("{height}", "380")
        if not box and name:
            box = f"https://static-cdn.jtvnw.net/ttv-boxart/{urllib.parse.quote(name)}-285x380.jpg"
        return {
            "id": str(raw.get("id") or name),
            "name": name,
            "display_name": display_name,
            "box_art_url": box,
            "viewers": int(raw.get("viewers") or raw.get("viewersCount") or 0),
        }

    def health(self) -> Dict[str, Any]:
        try:
            self._ensure_engine()
            return {"ok": True, "engine": "TwixyEngine"}
        except Exception as exc:
            return {"ok": False, "engine": "TwixyEngine", "error": str(exc)}

    # --- OAuth Authentication ---

    def get_auth_status(self) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            return {"ok": True, "authenticated": False, "user": None, "scopes": []}

        val = self._validate_oauth_token(token)
        val_cid = str(val.get("client_id") or cfg.get("twitch_client_id") or "").strip()
        scopes = [str(s) for s in (val.get("scopes") or [])]

        try:
            res = self._gql(
                "query { currentUser { id login displayName profileImageURL(width: 70) } }",
                use_auth=True,
                client_id=val_cid or TWITCH_GQL_CLIENT_ID,
            )
            cu = ((res or {}).get("data") or {}).get("currentUser")
            if not (isinstance(cu, dict) and cu.get("login")) and val_cid and val_cid != TWITCH_GQL_CLIENT_ID:
                res = self._gql(
                    "query { currentUser { id login displayName profileImageURL(width: 70) } }",
                    use_auth=True,
                    client_id=TWITCH_GQL_CLIENT_ID,
                )
                cu = ((res or {}).get("data") or {}).get("currentUser")
            if isinstance(cu, dict) and cu.get("login"):
                login = str(cu["login"]).strip().lower()
                display = str(cu.get("displayName") or login).strip()
                avatar = str(cu.get("profileImageURL") or "").strip()
                uid = str(cu.get("id") or val.get("user_id") or "").strip()
                if (
                    cfg.get("twitch_username") != login
                    or cfg.get("twitch_display_name") != display
                    or cfg.get("twitch_avatar_url") != avatar
                    or (val_cid and cfg.get("twitch_client_id") != val_cid)
                ):
                    cfg["twitch_username"] = login
                    cfg["twitch_display_name"] = display
                    cfg["twitch_avatar_url"] = avatar
                    cfg["twitch_user_id"] = uid
                    if val_cid:
                        cfg["twitch_client_id"] = val_cid
                    save_local_config(cfg)
                return {
                    "ok": True,
                    "authenticated": True,
                    "scopes": scopes,
                    "can_chat": (not scopes) or ("chat:edit" in scopes),
                    "user": {
                        "id": uid,
                        "login": login,
                        "display_name": display,
                        "avatar_url": avatar,
                    },
                }
        except Exception:
            pass

        if val.get("login"):
            login = str(val["login"]).strip().lower()
            uid = str(val.get("user_id") or "").strip()
            cfg["twitch_username"] = login
            cfg["twitch_display_name"] = cfg.get("twitch_display_name") or login
            cfg["twitch_user_id"] = uid
            if val_cid:
                cfg["twitch_client_id"] = val_cid
            save_local_config(cfg)
            return {
                "ok": True,
                "authenticated": True,
                "scopes": scopes,
                "can_chat": (not scopes) or ("chat:edit" in scopes),
                "user": {
                    "id": uid,
                    "login": login,
                    "display_name": str(cfg.get("twitch_display_name") or login),
                    "avatar_url": str(cfg.get("twitch_avatar_url") or ""),
                },
            }

        if cfg.get("twitch_username"):
            return {
                "ok": True,
                "authenticated": True,
                "scopes": scopes,
                "can_chat": True,
                "user": {
                    "id": str(cfg.get("twitch_user_id") or ""),
                    "login": str(cfg.get("twitch_username") or ""),
                    "display_name": str(cfg.get("twitch_display_name") or cfg.get("twitch_username") or ""),
                    "avatar_url": str(cfg.get("twitch_avatar_url") or ""),
                },
            }
        return {"ok": True, "authenticated": False, "user": None, "scopes": []}

    def start_device_auth(self) -> Dict[str, Any]:
        # Usa prima i client ID first-party Android TV / Android con scopes vuoto (come Twixy/Xtra/TDM):
        # concedono accesso completo a GQL (followedLiveUsers, currentUser, Drops) + IRC chat.
        attempts = [
            (TWITCH_TV_CLIENT_ID, ""),
            (TWITCH_ANDROID_CLIENT_ID, ""),
            (TWITCH_TV_CLIENT_ID, "user:read:follows chat:read chat:edit"),
            (TWITCH_GQL_CLIENT_ID, ""),
        ]
        last_err = ""
        for cid, sc in attempts:
            try:
                form_data: Dict[str, str] = {"client_id": cid}
                if sc:
                    form_data["scopes"] = sc
                prof = _CLIENT_PROFILES.get(cid, _CLIENT_PROFILES[TWITCH_GQL_CLIENT_ID])
                r = self._http.post(
                    f"{TWITCH_OAUTH_URL}/device",
                    data=form_data,
                    headers={"User-Agent": prof["ua"]},
                    timeout=10,
                )
                if r.status_code == 200:
                    data = r.json()
                    self._device_client_id = cid
                    return {
                        "ok": True,
                        "device_code": str(data.get("device_code") or ""),
                        "user_code": str(data.get("user_code") or ""),
                        "verification_uri": str(data.get("verification_uri") or "https://www.twitch.tv/activate"),
                        "expires_in": int(data.get("expires_in") or 1800),
                        "interval": int(data.get("interval") or 5),
                    }
                last_err = f"HTTP {r.status_code}: {r.text[:160]}"
            except Exception as exc:
                last_err = str(exc)
        raise TwitchAdapterError(f"Impossibile avviare il login Twitch: {last_err}")

    def poll_device_auth(self, device_code: str) -> Dict[str, Any]:
        dc = str(device_code or "").strip()
        if not dc:
            raise TwitchAdapterError("device_code mancante.")
        try:
            cid = self._device_client_id or TWITCH_DEVICE_CLIENT_ID
            prof = _CLIENT_PROFILES.get(cid, _CLIENT_PROFILES[TWITCH_GQL_CLIENT_ID])
            r = self._http.post(
                f"{TWITCH_OAUTH_URL}/token",
                data={
                    "client_id": cid,
                    "device_code": dc,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
                headers={"User-Agent": prof["ua"]},
                timeout=10,
            )
            data = r.json() if r.content else {}
            if r.status_code != 200:
                err_msg = str(data.get("message") or "authorization_pending")
                if "expired" in err_msg.lower() or "denied" in err_msg.lower():
                    return {"ok": True, "status": "expired", "message": err_msg}
                return {"ok": True, "status": "pending", "message": err_msg}

            access_token = str(data.get("access_token") or "").strip()
            refresh_token = str(data.get("refresh_token") or "").strip()
            if not access_token:
                return {"ok": True, "status": "pending", "message": "Token non ancora disponibile"}

            return self.login_with_token(access_token, refresh_token=refresh_token, preferred_client_id=cid)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore verifica autorizzazione Twitch: {exc}") from exc

    @staticmethod
    def _extract_twitch_token(raw_input: str) -> str:
        s = str(raw_input or "").strip()
        if not s:
            return ""
        if s.startswith("{") and s.endswith("}"):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    for k in ("access_token", "auth-token", "auth_token", "token", "oauth_token"):
                        v = str(obj.get(k) or "").strip()
                        if v:
                            s = v
                            break
            except Exception:
                pass
        m_cookie = re.search(r"(?:^|[;,\s'\"])auth-token=([A-Za-z0-9]{15,64})\b", s, re.I)
        if m_cookie:
            return m_cookie.group(1).strip()
        m_auth = re.search(r"authorization\s*[:=]\s*['\"]?(?:oauth|bearer)\s+([A-Za-z0-9]{15,64})\b", s, re.I)
        if m_auth:
            return m_auth.group(1).strip()
        s = re.sub(r"^(?:oauth:|oauth\s+|bearer\s+)", "", s, flags=re.I).strip().strip("'\"")
        return s

    def login_with_token(
        self,
        raw_token: str,
        refresh_token: str = "",
        preferred_client_id: str = "",
    ) -> Dict[str, Any]:
        token = self._extract_twitch_token(raw_token)
        if not token or len(token) < 15 or any(ch.isspace() for ch in token):
            raise TwitchAdapterError("Token o cookie Twitch non valido: incolla il token OAuth oppure il cookie auth-token.")

        val = self._validate_oauth_token(token)
        val_cid = str(val.get("client_id") or "").strip()
        candidate_cids = list(
            dict.fromkeys(
                c
                for c in (
                    val_cid,
                    str(preferred_client_id or "").strip(),
                    TWITCH_GQL_CLIENT_ID,
                    TWITCH_TV_CLIENT_ID,
                    TWITCH_ANDROID_CLIENT_ID,
                )
                if c
            )
        )

        cu: Optional[Dict[str, Any]] = None
        working_cid = val_cid or str(preferred_client_id or "").strip() or TWITCH_GQL_CLIENT_ID
        for cid in candidate_cids:
            try:
                prof = _CLIENT_PROFILES.get(cid, _CLIENT_PROFILES[TWITCH_GQL_CLIENT_ID])
                r = self._http.post(
                    TWITCH_GQL_URL,
                    json={"query": "query { currentUser { id login displayName profileImageURL(width: 70) } }"},
                    headers={
                        "Client-Id": cid,
                        "Authorization": f"OAuth {token}",
                        "Content-Type": "application/json",
                        "User-Agent": prof["ua"],
                        "Origin": prof["origin"],
                        "Referer": prof["origin"] + "/",
                    },
                    timeout=10,
                )
                if r.status_code == 200 and r.content:
                    cand = ((r.json() or {}).get("data") or {}).get("currentUser")
                    if isinstance(cand, dict) and cand.get("login"):
                        cu = cand
                        working_cid = cid
                        break
            except Exception:
                continue

        if isinstance(cu, dict) and cu.get("login"):
            login = str(cu["login"]).strip().lower()
            display = str(cu.get("displayName") or login).strip()
            avatar = str(cu.get("profileImageURL") or "").strip()
            uid = str(cu.get("id") or val.get("user_id") or "").strip()
        elif val.get("login"):
            login = str(val["login"]).strip().lower()
            display = login
            avatar = ""
            uid = str(val.get("user_id") or "").strip()
        else:
            raise TwitchAdapterError("Token OAuth o cookie auth-token Twitch scaduto o non valido.")

        cfg = load_local_config()
        cfg["twitch_oauth_token"] = token
        cfg["twitch_refresh_token"] = str(refresh_token or "")
        cfg["twitch_client_id"] = working_cid
        cfg["twitch_username"] = login
        cfg["twitch_display_name"] = display
        cfg["twitch_user_id"] = uid
        cfg["twitch_avatar_url"] = avatar
        save_local_config(cfg)

        try:
            self._ensure_engine()
        except Exception:
            pass

        return {
            "ok": True,
            "status": "authorized",
            "authenticated": True,
            "user": {"id": uid, "login": login, "display_name": display, "avatar_url": avatar},
        }

    def logout(self) -> Dict[str, Any]:
        cfg = load_local_config()
        cfg["twitch_oauth_token"] = ""
        cfg["twitch_refresh_token"] = ""
        cfg["twitch_client_id"] = ""
        cfg["twitch_username"] = ""
        cfg["twitch_display_name"] = ""
        cfg["twitch_user_id"] = ""
        cfg["twitch_avatar_url"] = ""
        save_local_config(cfg)
        if self._engine is not None and hasattr(self._engine, "oauth_token"):
            self._engine.oauth_token = ""
        return {"ok": True, "authenticated": False, "user": None, "scopes": []}

    # --- Followed, Favorites, Twixy Settings & Categories ---

    def _extract_stream_list(self, raw: Any) -> Optional[List[Dict[str, Any]]]:
        if isinstance(raw, tuple) and raw:
            for part in raw:
                found = self._extract_stream_list(part)
                if found is not None:
                    return found
            return None
        if isinstance(raw, dict):
            for k in ("live", "streams", "channels", "followed", "items", "data"):
                if isinstance(raw.get(k), list):
                    raw = raw[k]
                    break
            else:
                return None
        if not isinstance(raw, list):
            return None
        out: List[Dict[str, Any]] = []
        for x in raw:
            if isinstance(x, dict) and (x.get("login") or x.get("channel") or x.get("user_login")):
                if not x.get("login") and x.get("user_login"):
                    x = {**x, "login": x["user_login"]}
                out.append(self._serialize_stream(x))
        return out

    def _followed_via_twixy_engine(self, token: str, token_cid: str, user_id: str, username: str) -> Optional[List[Dict[str, Any]]]:
        eng = self._ensure_engine()
        if hasattr(eng, "oauth_token"):
            eng.oauth_token = token
        if token_cid and hasattr(eng, "auth_client_id"):
            eng.auth_client_id = token_cid
        if user_id and hasattr(eng, "user_id"):
            eng.user_id = user_id
        if username:
            setattr(eng, "_user_login", username)

        # Scopri dinamicamente il metodo reale di TwixyEngine che carica i seguiti
        candidates: List[str] = []
        for name in dir(eng):
            low = name.lower()
            if "follow" not in low or name.startswith("__"):
                continue
            if any(skip in low for skip in ("toggle", "unfollow", "is_", "check", "set_", "button", "state")):
                continue
            if callable(getattr(eng, name, None)):
                candidates.append(name)

        # Ordina dando priorità ai metodi fetch_/get_ live
        candidates.sort(key=lambda n: (0 if ("live" in n.lower() or n.lower().startswith(("fetch_", "get_"))) else 1, n))

        for meth_name in candidates:
            fn = getattr(eng, meth_name, None)
            if not callable(fn):
                continue
            try:
                sig = inspect.signature(fn)
                req_params = [
                    p for p in sig.parameters.values()
                    if p.default is inspect.Parameter.empty and p.kind in (
                        inspect.Parameter.POSITIONAL_ONLY,
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    )
                ]
                if len(req_params) > 0:
                    continue
                res = fn()
                parsed = self._extract_stream_list(res)
                if parsed is not None:
                    return parsed
            except Exception:
                continue
        return None

    def _followed_via_helix(self, token: str, user_id: str, client_id: str) -> List[Dict[str, Any]]:
        headers = {
            "Client-Id": client_id or TWITCH_GQL_CLIENT_ID,
            "Authorization": f"Bearer {token}",
        }
        r = self._http.get(
            "https://api.twitch.tv/helix/streams/followed",
            params={"user_id": user_id, "first": 100},
            headers=headers,
            timeout=10,
        )
        if r.status_code != 200:
            raise TwitchAdapterError(f"Helix HTTP {r.status_code}: {r.text[:160]}")
        out: List[Dict[str, Any]] = []
        for it in (r.json() or {}).get("data") or []:
            if not isinstance(it, dict) or it.get("type") not in (None, "", "live"):
                continue
            thumb = str(it.get("thumbnail_url") or "").replace("{width}", "640").replace("{height}", "360")
            out.append(self._serialize_stream({
                "login": it.get("user_login"),
                "display_name": it.get("user_name"),
                "thumbnail_url": thumb,
                "title": it.get("title"),
                "viewers": it.get("viewer_count"),
                "game": it.get("game_name") or "",
                "is_live": True,
                "tags": it.get("tags") or [],
            }))
        return out

    def _followed_via_gql_live_edges(self, client_id: str = "") -> List[Dict[str, Any]]:
        q = """
        query ($first: Int!, $after: Cursor) {
          currentUser {
            id
            login
            displayName
            followedLiveUsers(first: $first, after: $after) {
              pageInfo { hasNextPage }
              edges {
                cursor
                node {
                  id
                  login
                  displayName
                  profileImageURL(width: 70)
                  stream {
                    id
                    title
                    viewersCount
                    createdAt
                    game { name displayName }
                  }
                }
              }
            }
          }
        }
        """
        out: List[Dict[str, Any]] = []
        seen: set = set()
        after: Optional[str] = None
        for _ in range(3):
            res = self._gql(
                q,
                variables={"first": 30, "after": after},
                use_auth=True,
                client_id=client_id or TWITCH_GQL_CLIENT_ID,
            )
            if (res or {}).get("errors"):
                raise TwitchAdapterError(f"GQL followedLiveUsers: {str(res['errors'])[:140]}")
            cu = ((res or {}).get("data") or {}).get("currentUser")
            if not isinstance(cu, dict):
                raise TwitchAdapterError("GQL: currentUser nullo")
            flu = cu.get("followedLiveUsers") or {}
            edges = flu.get("edges") or []
            for ed in edges:
                nd = (ed or {}).get("node") or {}
                lg = str(nd.get("login") or "").strip().lower()
                st = nd.get("stream")
                if not lg or lg in seen or not isinstance(st, dict):
                    continue
                seen.add(lg)
                gm = st.get("game") or {}
                out.append(self._serialize_stream({
                    "login": lg,
                    "display_name": nd.get("displayName") or lg,
                    "avatar_url": nd.get("profileImageURL") or "",
                    "title": st.get("title") or "",
                    "viewers": st.get("viewersCount") or 0,
                    "game": gm.get("displayName") or gm.get("name") or "",
                    "is_live": True,
                }))
            if not (flu.get("pageInfo") or {}).get("hasNextPage") or not edges:
                break
            after = edges[-1].get("cursor")
            if not after:
                break
        return out

    def _followed_via_gql_user_follows(self, username: str, client_id: str = "") -> List[Dict[str, Any]]:
        """Interroga i canali seguiti tramite GQL `user(login) { follows(...) }` (funziona anche senza scope Helix!)."""
        q = """
        query ($login: String!, $cursor: Cursor) {
          user(login: $login) {
            follows(first: 100, after: $cursor) {
              pageInfo { hasNextPage }
              edges {
                cursor
                node {
                  login
                  displayName
                  profileImageURL(width: 70)
                  stream {
                    id
                    title
                    viewersCount
                    previewImageURL(width: 640, height: 360)
                    game { name displayName }
                  }
                }
              }
            }
          }
        }
        """
        out: List[Dict[str, Any]] = []
        seen: set = set()
        cursor: Optional[str] = None
        for _ in range(3):
            res = self._gql(
                q,
                variables={"login": username, "cursor": cursor},
                use_auth=True,
                client_id=client_id or TWITCH_GQL_CLIENT_ID,
            )
            if (res or {}).get("errors"):
                raise TwitchAdapterError(f"GQL follows: {str(res['errors'])[:140]}")
            user_obj = ((res or {}).get("data") or {}).get("user")
            if not isinstance(user_obj, dict):
                raise TwitchAdapterError("GQL: utente non trovato")
            follows = user_obj.get("follows") or {}
            edges = follows.get("edges") or []
            for ed in edges:
                nd = (ed or {}).get("node") or {}
                lg = str(nd.get("login") or "").strip().lower()
                if not lg or lg in seen:
                    continue
                seen.add(lg)
                st = nd.get("stream")
                is_live = isinstance(st, dict) and bool(st.get("id") or st.get("title") or st.get("viewersCount") is not None)
                gm = (st.get("game") or {}) if isinstance(st, dict) else {}
                out.append(self._serialize_stream({
                    "login": lg,
                    "display_name": nd.get("displayName") or lg,
                    "avatar_url": nd.get("profileImageURL") or "",
                    "thumbnail_url": st.get("previewImageURL") if isinstance(st, dict) else "",
                    "title": st.get("title") if isinstance(st, dict) else "",
                    "viewers": st.get("viewersCount") if isinstance(st, dict) else 0,
                    "game": gm.get("displayName") or gm.get("name") or "",
                    "is_live": is_live,
                }))
            has_next = bool((follows.get("pageInfo") or {}).get("hasNextPage"))
            if not has_next or not edges:
                break
            cursor = edges[-1].get("cursor")
            if not cursor:
                break
        return out

    def get_followed_streams(self) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            return {"ok": True, "authenticated": False, "streams": []}

        val = self._validate_oauth_token(token)
        token_cid = str(val.get("client_id") or cfg.get("twitch_client_id") or "").strip()
        scopes = [str(s) for s in (val.get("scopes") or [])]
        user_id = str(val.get("user_id") or cfg.get("twitch_user_id") or "").strip()
        username = str(val.get("login") or cfg.get("twitch_username") or "").strip().lower()
        if not user_id or not username:
            try:
                self.get_auth_status()
                cfg = load_local_config()
                user_id = user_id or str(cfg.get("twitch_user_id") or "").strip()
                username = username or str(cfg.get("twitch_username") or "").strip().lower()
            except Exception:
                pass

        errors: List[str] = []
        streams: Optional[List[Dict[str, Any]]] = None

        # Ordine Client-ID: PRIMA il client_id reale del token (fondamentale per Twitch GQL!)
        ordered_cids = list(dict.fromkeys([
            c for c in (token_cid, TWITCH_TV_CLIENT_ID, TWITCH_ANDROID_CLIENT_ID, TWITCH_GQL_CLIENT_ID) if c
        ]))

        # 1) TwixyEngine nativo (usa lo stesso identico metodo di Twixy!)
        try:
            eng_res = self._followed_via_twixy_engine(token, token_cid, user_id, username)
            if eng_res is not None:
                streams = eng_res
        except Exception as exc:
            errors.append(f"Twixy: {exc}")

        # 2) GQL currentUser.followedLiveUsers (first: 30 paginato) col Client-ID abbinato al token
        if streams is None:
            for cid in ordered_cids:
                try:
                    streams = self._followed_via_gql_live_edges(client_id=cid)
                    break
                except Exception as exc:
                    errors.append(f"GQL live({cid[:6]}): {exc}")

        # 3) Helix /helix/streams/followed col Client-ID reale del token
        if streams is None and user_id:
            try:
                streams = self._followed_via_helix(token, user_id, token_cid or TWITCH_TV_CLIENT_ID)
            except Exception as exc:
                errors.append(f"Helix: {exc}")

        # 4) Fallback GQL user(login) { follows(...) }
        if streams is None and username:
            for cid in ordered_cids[:2]:
                try:
                    streams = self._followed_via_gql_user_follows(username, client_id=cid)
                    break
                except Exception as exc:
                    errors.append(f"GQL follows({cid[:6]}): {exc}")

        if streams is None:
            hint = ""
            if token_cid == TWITCH_GQL_CLIENT_ID and "user:read:follows" not in scopes:
                hint = " Il token salvato non ha i permessi per i seguiti: clicca «Riconnetti Twitch» per rifare l'accesso."
            raise TwitchAdapterError(
                "Errore caricamento canali seguiti." + hint + " [" + (" | ".join(errors[:3]) or "sconosciuto") + "]"
            )
        streams.sort(key=lambda s: (not s["is_live"], -s["viewers"], s["login"]))
        return {"ok": True, "authenticated": True, "streams": streams}

    def get_twixy_settings(self) -> Dict[str, Any]:
        cfg = load_local_config()
        turbo_lvl = max(0, min(2, int(cfg.get("twitch_turbo_level", 1))))
        engine = "mpv"
        return {
            "ok": True,
            "settings": {
                "stream_mode": str(cfg.get("twitch_stream_mode") or "direct_embed"),
                "default_quality": str(cfg.get("twitch_default_quality") or ""),
                "ad_stripper_enabled": bool(cfg.get("twitch_ad_stripper_enabled", True)),
                "turbo_level": turbo_lvl,
                "player_engine": engine,
                "chat_show_timestamps": bool(cfg.get("twitch_chat_show_timestamps", False)),
                "chat_show_badges": bool(cfg.get("twitch_chat_show_badges", True)),
                "chat_enable_third_party_emotes": bool(cfg.get("twitch_chat_enable_third_party_emotes", True)),
                "chat_font_size": int(cfg.get("twitch_chat_font_size") or 13),
            },
        }

    def update_twixy_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        cfg = load_local_config()
        if "stream_mode" in patch and patch["stream_mode"] in ("proxy_first", "direct_embed", "xtra_direct"):
            cfg["twitch_stream_mode"] = patch["stream_mode"]
            cfg["twitch_stream_mode_user_set"] = True
        if "default_quality" in patch:
            cfg["twitch_default_quality"] = str(patch["default_quality"] or "")[:24]
        if "ad_stripper_enabled" in patch:
            cfg["twitch_ad_stripper_enabled"] = bool(patch["ad_stripper_enabled"])
        if "turbo_level" in patch:
            lvl = max(0, min(2, int(patch["turbo_level"])))
            cfg["twitch_turbo_level"] = lvl
            if self._ad_server is not None:
                try:
                    self._ad_server._turbo_zero_delay = lvl >= 1
                    self._ad_server._turbo_zero_delay_level = lvl
                    try:
                        from twixy_ui import _state as _tw_st  # type: ignore
                        _tw_st.ACTIVE_TURBO_LEVEL = lvl
                    except Exception:
                        pass
                    if self._engine is not None:
                        setattr(self._engine, "_turbo_zero_delay", lvl >= 1)
                    if hasattr(self._ad_server, "set_live_delay_ms"):
                        delay_ms = 150 if lvl >= 2 else (250 if lvl == 1 else 1000)
                        self._ad_server.set_live_delay_ms(delay_ms)
                except Exception:
                    pass
        cfg["twitch_player_engine"] = "mpv"
        self.ensure_mpv_background()
        if "chat_show_timestamps" in patch:
            cfg["twitch_chat_show_timestamps"] = bool(patch["chat_show_timestamps"])
        if "chat_show_badges" in patch:
            cfg["twitch_chat_show_badges"] = bool(patch["chat_show_badges"])
        if "chat_enable_third_party_emotes" in patch:
            cfg["twitch_chat_enable_third_party_emotes"] = bool(patch["chat_enable_third_party_emotes"])
        if "chat_font_size" in patch:
            cfg["twitch_chat_font_size"] = max(11, min(18, int(patch["chat_font_size"] or 13)))
        save_local_config(cfg)
        return self.get_twixy_settings()

    def get_channels_bookmark_info(self, logins: List[Any]) -> Dict[str, Dict[str, Any]]:
        """Batch stato canali per Bookmark: primario self._gql (con user_id immutabile + started_at) e fallback automatico eng.get_channels_status().
        Non trasforma mai errori di rete o risposte vuote/corrotte in 'offline'."""
        targets: List[Dict[str, str]] = []
        seen_t = set()
        for raw in (logins or []):
            if isinstance(raw, dict):
                uid = str(raw.get("user_id") or "").strip()
                if not uid.isdigit():
                    uid = ""
                lg = str(raw.get("login") or "").strip().lower()
                key = str(raw.get("key") or (f"id:{uid}" if uid else lg)).strip()
            else:
                uid = ""
                lg = str(raw or "").strip().lower()
                key = lg
            if not uid and not lg:
                continue
            dedup_sig = (uid, lg, key)
            if dedup_sig in seen_t:
                continue
            seen_t.add(dedup_sig)
            targets.append({"key": key, "user_id": uid, "login": lg})

        if not targets:
            return {}

        out: Dict[str, Dict[str, Any]] = {}
        unresolved: List[Dict[str, str]] = []
        gql_error: Optional[Exception] = None

        def _store_entry(t: Dict[str, str], info: Dict[str, Any]) -> None:
            if t.get("key"):
                out[t["key"]] = info
            if t.get("login"):
                out[t["login"]] = info
            r_lg = str(info.get("login") or "").strip().lower()
            if r_lg:
                out[r_lg] = info
            r_uid = str(info.get("user_id") or "").strip()
            if r_uid:
                out[f"id:{r_uid}"] = info

        # 1) Percorso primario: Batch GQL a blocchi di 35 (supporta >100 canali senza limiti Helix/GQL)
        for idx in range(0, len(targets), 35):
            chunk = targets[idx : idx + 35]
            parts = []
            valid_chunk: List[Dict[str, str]] = []
            for t in chunk:
                j = len(valid_chunk)
                if t["user_id"]:
                    parts.append(
                        f'u{j}: user(id: "{t["user_id"]}") {{ '
                        f'id login displayName profileImageURL(width: 150) '
                        f'stream {{ id title viewersCount createdAt game {{ displayName }} }} }}'
                    )
                    valid_chunk.append(t)
                else:
                    safe_lg = re.sub(r'[^a-z0-9_]', "", t["login"])
                    if not safe_lg:
                        continue
                    parts.append(
                        f'u{j}: user(login: "{safe_lg}") {{ '
                        f'id login displayName profileImageURL(width: 150) '
                        f'stream {{ id title viewersCount createdAt game {{ displayName }} }} }}'
                    )
                    valid_chunk.append(t)
            if not parts:
                continue
            gql_q = "query { " + " ".join(parts) + " }"
            try:
                resp = self._gql(gql_q, use_auth=False)
                data = resp.get("data") if isinstance(resp, dict) else None
                has_gql_errors = bool(isinstance(resp, dict) and resp.get("errors"))
                if not isinstance(data, dict) or (not data and has_gql_errors):
                    gql_error = TwitchAdapterError("TWITCH_GQL_INVALID", "Risposta GQL vuota o con errori.")
                    unresolved.extend(valid_chunk)
                    continue
                for j, t in enumerate(valid_chunk):
                    alias = f"u{j}"
                    if alias not in data:
                        unresolved.append(t)
                        continue
                    u_node = data.get(alias)
                    if not isinstance(u_node, dict):
                        if t["login"] and (t["user_id"] or has_gql_errors):
                            unresolved.append(t)
                        continue
                    resolved_uid = str(u_node.get("id") or t["user_id"] or "").strip()
                    resolved_lg = str(u_node.get("login") or t["login"] or "").strip().lower()
                    if not resolved_lg and not resolved_uid:
                        unresolved.append(t)
                        continue
                    if "stream" not in u_node:
                        unresolved.append(t)
                        continue
                    st_raw = u_node.get("stream")
                    st_node = st_raw if isinstance(st_raw, dict) else None
                    game_node = st_node.get("game") if (st_node and isinstance(st_node.get("game"), dict)) else {}
                    info = {
                        "user_id": resolved_uid,
                        "login": resolved_lg,
                        "display_name": str(u_node.get("displayName") or resolved_lg).strip(),
                        "avatar_url": str(u_node.get("profileImageURL") or "").strip(),
                        "is_live": bool(st_node),
                        "viewers": int(st_node.get("viewersCount") or 0) if st_node else 0,
                        "stream_title": str(st_node.get("title") or "").strip() if st_node else "",
                        "category": str(game_node.get("displayName") or "").strip() if st_node else "",
                        "started_at": str(st_node.get("createdAt") or "").strip() if st_node else "",
                        "source_path": "gql",
                    }
                    _store_entry(t, info)
            except Exception as exc:
                gql_error = exc
                unresolved.extend(valid_chunk)

        # 2) Fallback automatico su eng.get_channels_status() per i canali non risolti da GQL
        fb_targets = [t for t in unresolved if t.get("login") and t["key"] not in out and t["login"] not in out]
        fb_error: Optional[Exception] = None
        if fb_targets:
            fb_logins = list(dict.fromkeys(t["login"] for t in fb_targets if t.get("login")))
            try:
                eng = self._ensure_engine()
                for idx in range(0, len(fb_logins), 50):
                    sub_lgs = fb_logins[idx : idx + 50]
                    rows = eng.get_channels_status(sub_lgs) or []
                    row_by_lg: Dict[str, Dict[str, Any]] = {}
                    for r in rows:
                        if isinstance(r, dict) and r.get("login"):
                            row_by_lg[str(r["login"]).strip().lower()] = r
                    for t in fb_targets:
                        r = row_by_lg.get(t["login"])
                        if not isinstance(r, dict) or "is_live" not in r:
                            continue
                        is_live = bool(r.get("is_live", False))
                        info = {
                            "user_id": t.get("user_id") or "",
                            "login": str(r.get("login") or t["login"]).strip().lower(),
                            "display_name": str(r.get("display_name") or t["login"]).strip(),
                            "avatar_url": str(r.get("avatar_url") or "").strip(),
                            "is_live": is_live,
                            "viewers": int(r.get("viewers") or 0) if is_live else 0,
                            "stream_title": str(r.get("title") or "").strip() if is_live else "",
                            "category": str(r.get("game") or "").strip() if is_live else "",
                            "started_at": "",
                            "source_path": "engine_fallback",
                        }
                        _store_entry(t, info)
            except Exception as exc:
                fb_error = exc

        if not out and (gql_error is not None or fb_error is not None):
            err = fb_error or gql_error
            raise TwitchAdapterError(
                "TWITCH_BOOKMARK_STATUS_FAILED",
                f"Impossibile verificare lo stato live Twitch: {err}",
            )
        return out

    def get_favorites(self) -> Dict[str, Any]:
        cfg = load_local_config()
        favs = [str(x).strip().lower() for x in (cfg.get("twitch_favorites") or []) if str(x).strip()]
        favs = list(dict.fromkeys(favs))
        if not favs:
            return {"ok": True, "favorites": [], "streams": []}

        status_by_login: Dict[str, Dict[str, Any]] = {}
        try:
            eng = self._ensure_engine()
            rows = eng.get_channels_status(favs) or []
            for r in rows:
                if isinstance(r, dict):
                    ser = self._serialize_stream(r)
                    if ser["login"]:
                        status_by_login[ser["login"]] = ser
        except Exception:
            pass

        streams: List[Dict[str, Any]] = []
        for login in favs:
            if login in status_by_login:
                streams.append(status_by_login[login])
            else:
                streams.append(self._serialize_stream({
                    "login": login,
                    "display_name": login,
                    "is_live": False,
                    "viewers": 0,
                }))

        streams.sort(key=lambda s: (not s["is_live"], -s["viewers"], s["login"]))
        return {"ok": True, "favorites": favs, "streams": streams}

    def toggle_favorite(self, channel: str) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale mancante.")
        cfg = load_local_config()
        favs = [str(x).strip().lower() for x in (cfg.get("twitch_favorites") or []) if str(x).strip()]
        favs = list(dict.fromkeys(favs))
        if ch in favs:
            favs.remove(ch)
            is_fav = False
        else:
            favs.insert(0, ch)
            is_fav = True
        cfg["twitch_favorites"] = favs
        save_local_config(cfg)
        return {"ok": True, "channel": ch, "is_favorite": is_fav, "favorites": favs}

    def get_categories(self, query: str = "", limit: int = 60) -> Dict[str, Any]:
        q = str(query or "").strip()
        lim = max(12, min(80, int(limit or 60)))
        seen: Dict[str, Dict[str, Any]] = {}

        def _add_cat(raw: Any) -> None:
            if not isinstance(raw, dict):
                return
            ser = self._serialize_category(raw)
            key = ser["name"].lower()
            if not key:
                return
            prev = seen.get(key)
            if prev is None or ser["viewers"] > prev["viewers"]:
                seen[key] = ser

        if q:
            try:
                res1 = self._gql(
                    """
                    query ($q: String!) {
                      searchFor(userQuery: $q, platform: "web") {
                        games {
                          items {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"q": q},
                    use_auth=False,
                )
                items = (((res1 or {}).get("data") or {}).get("searchFor") or {}).get("games") or {}
                for it in items.get("items") or []:
                    _add_cat(it)
            except Exception:
                pass

            try:
                res2 = self._gql(
                    """
                    query ($q: String!, $first: Int!) {
                      searchCategories(query: $q, first: $first) {
                        edges {
                          node {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"q": q, "first": 40},
                    use_auth=False,
                )
                edges = (((res2 or {}).get("data") or {}).get("searchCategories") or {}).get("edges") or []
                for ed in edges:
                    _add_cat((ed or {}).get("node"))
            except Exception:
                pass
        else:
            try:
                res_top = self._gql(
                    """
                    query ($first: Int!) {
                      gameTop(first: $first) {
                        edges {
                          node {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"first": lim},
                    use_auth=False,
                )
                edges = (((res_top or {}).get("data") or {}).get("gameTop") or {}).get("edges") or []
                for ed in edges:
                    _add_cat((ed or {}).get("node"))
            except Exception:
                pass

            if len(seen) < 20:
                try:
                    eng = self._ensure_engine()
                    for c in eng.fetch_top_categories(limit=lim) or []:
                        _add_cat(c)
                except Exception:
                    pass

        categories = sorted(seen.values(), key=lambda c: (-c["viewers"], c["display_name"].lower()))
        return {"ok": True, "query": q, "categories": categories[:lim]}

    def get_home(self, category: str = "", limit: int = 36) -> Dict[str, Any]:
        try:
            eng = self._ensure_engine()
            cats_res = self.get_categories(limit=60)
            categories = cats_res.get("categories") or []

            target_cat = str(category or "").strip()
            if not target_cat:
                target_cat = categories[0]["name"] if categories else "Just Chatting"

            raw_streams = eng.fetch_category_streams(target_cat, limit=max(12, min(60, int(limit or 36)))) or []
            streams = [self._serialize_stream(s) for s in raw_streams if isinstance(s, dict)]
            streams.sort(key=lambda s: s["viewers"], reverse=True)
            return {
                "ok": True,
                "active_category": target_cat,
                "categories": categories,
                "streams": streams,
            }
        except Exception as exc:
            raise TwitchAdapterError(f"Errore caricamento Twitch: {exc}") from exc

    def search(self, query: str) -> Dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            return {"ok": True, "query": "", "streams": []}
        try:
            eng = self._ensure_engine()
            raw = eng.search_channels(q, limit=30) or []
            streams = [self._serialize_stream(s) for s in raw if isinstance(s, dict)]
            streams.sort(key=lambda s: (not s["is_live"], -s["viewers"]))
            return {"ok": True, "query": q, "streams": streams}
        except Exception as exc:
            raise TwitchAdapterError(f"Errore ricerca Twitch: {exc}") from exc

    def get_channel_vods(self, channel: str, limit: int = 24) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")
        try:
            eng = self._ensure_engine()
            raw_vods = eng.get_channel_vods(ch, limit=int(limit)) or []
            vods = [
                {
                    "id": str(v.get("id") or ""),
                    "channel": ch,
                    "display_name": str(v.get("display_name") or ch),
                    "title": str(v.get("title") or "VOD Twitch"),
                    "duration": int(v.get("duration") or 0),
                    "views": int(v.get("views") or 0),
                    "created_at": str(v.get("created_at") or ""),
                    "game": str(v.get("game") or ""),
                    "thumbnail_url": str(v.get("thumb_url") or ""),
                    "avatar_url": str(v.get("avatar_url") or ""),
                    "sub_only": bool(v.get("sub_only")),
                }
                for v in raw_vods
                if isinstance(v, dict) and v.get("id")
            ]
            return {"ok": True, "channel": ch, "vods": vods}
        except Exception as exc:
            raise TwitchAdapterError(f"Impossibile recuperare i VOD di {ch}: {exc}") from exc

    def extract_live_stream(self, channel: str, preferred_quality: str = "") -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")
        cfg = load_local_config()
        stream_mode = str(cfg.get("twitch_stream_mode") or "direct_embed")
        ad_stripper_on = bool(cfg.get("twitch_ad_stripper_enabled", True))
        if not preferred_quality:
            preferred_quality = str(cfg.get("twitch_default_quality") or "")
        try:
            eng = self._ensure_engine()
            res = eng.get_live_stream_qualities(ch, mode=stream_mode)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore connessione Twitch per {ch}: {exc}") from exc

        primary_map: Dict[str, str] = {}
        backup_map: Dict[str, str] = {}
        mode_label = ""
        if isinstance(res, tuple):
            if len(res) >= 1 and isinstance(res[0], dict):
                primary_map = res[0]
            if len(res) >= 2 and isinstance(res[1], dict):
                backup_map = res[1]
            if len(res) >= 3:
                mode_label = str(res[2] or "")
        elif isinstance(res, dict):
            primary_map = res

        if not primary_map:
            raise TwitchOfflineError(f"Il canale {ch} è attualmente offline.", channel=ch)

        qualities = [
            k for k in primary_map.keys()
            if "audio" not in k.lower() and "video only" not in k.lower()
        ]
        if not qualities:
            qualities = list(primary_map.keys())
        chosen_q = self._match_preferred_quality(primary_map, qualities, preferred_quality)
        primary_url = str(primary_map[chosen_q])

        def _q_height(label: str) -> int:
            low = str(label or "").lower()
            if "audio" in low or "video only" in low:
                return 0
            m = re.search(r"(\d{3,4})p", low)
            if m:
                return int(m.group(1))
            if "source" in low or "chunked" in low or "best" in low:
                return 1080
            return 0

        def _same_tier_backups(bmap: Dict[str, str], target_q: str, skip_url: str) -> List[str]:
            if not bmap:
                return []
            target_h = _q_height(target_q)
            min_h = 900 if target_h >= 900 else (720 if target_h >= 720 else target_h)
            out: List[str] = []
            exact = str(bmap.get(target_q) or "")
            if exact and exact != skip_url:
                out.append(exact)
            ranked = sorted(bmap.items(), key=lambda kv: _q_height(kv[0]), reverse=True)
            for k, u in ranked:
                if not u or u == skip_url or u in out:
                    continue
                kh = _q_height(k)
                if kh <= 0:
                    continue
                if min_h > 0 and kh < min_h:
                    continue
                out.append(str(u))
                if len(out) >= 4:
                    break
            return out

        extra_backups = _same_tier_backups(backup_map, chosen_q, primary_url)
        backup_url = extra_backups[0] if extra_backups else ""

        upstream_url = primary_url
        slot_id = "main"
        if ad_stripper_on:
            try:
                ad_srv = self._ensure_ad_server()

                def _refresh_cb() -> tuple:
                    try:
                        if hasattr(eng, "refresh_slot_urls"):
                            return eng.refresh_slot_urls(ch, chosen_q)
                        r_new = eng.get_live_stream_qualities(ch, mode=stream_mode)
                        pm = r_new[0] if isinstance(r_new, tuple) and r_new and isinstance(r_new[0], dict) else {}
                        bm = r_new[1] if isinstance(r_new, tuple) and len(r_new) >= 2 and isinstance(r_new[1], dict) else {}
                        np = pm.get(chosen_q) or (next(iter(pm.values()), None) if pm else None)
                        nb = _same_tier_backups(bm, chosen_q, str(np or ""))
                        return np, nb
                    except Exception:
                        return None, []

                try:
                    local_ad_free = ad_srv.set_target_stream(
                        primary_url,
                        backup_url=backup_url or (extra_backups[0] if extra_backups else None),
                        backup_urls=extra_backups,
                        is_vod=False,
                        slot_id=slot_id,
                        refresh_cb=_refresh_cb,
                    )
                except TypeError:
                    local_ad_free = ad_srv.set_target_stream(
                        primary_url,
                        backup_url=backup_url,
                        is_vod=False,
                        slot_id=slot_id,
                    )
                if isinstance(local_ad_free, str) and local_ad_free.startswith("http"):
                    upstream_url = local_ad_free
            except Exception:
                upstream_url = primary_url

        with self._lock:
            self._active_live_channel = ch
            self._active_live_primary_url = primary_url
            self._active_live_slot_id = slot_id

        status_info: Dict[str, Any] = {}
        try:
            st_list = eng.get_channels_status([ch]) or []
            if st_list and isinstance(st_list[0], dict):
                status_info = self._serialize_stream(st_list[0])
        except Exception:
            pass

        tags_list: List[str] = list(status_info.get("tags") or [])
        is_verified = False
        started_at = ""
        try:
            gql_meta = self._gql(
                """
                query ScenaLiveMeta($login: String!) {
                  user(login: $login) {
                    displayName
                    profileImageURL(width: 150)
                    roles { isPartner }
                    stream {
                      title
                      viewersCount
                      createdAt
                      game { displayName }
                      freeformTags { name }
                    }
                  }
                }
                """,
                {"login": ch},
                use_auth=False,
            )
            u_node = (gql_meta.get("data") or {}).get("user") or {}
            if isinstance(u_node, dict):
                is_verified = bool((u_node.get("roles") or {}).get("isPartner"))
                if u_node.get("displayName") and not status_info.get("display_name"):
                    status_info["display_name"] = str(u_node["displayName"])
                if u_node.get("profileImageURL") and not status_info.get("avatar_url"):
                    status_info["avatar_url"] = str(u_node["profileImageURL"])
                st_node = u_node.get("stream") or {}
                if isinstance(st_node, dict):
                    started_at = str(st_node.get("createdAt") or "")
                    if st_node.get("title") and not status_info.get("title"):
                        status_info["title"] = str(st_node["title"])
                    g_name = str((st_node.get("game") or {}).get("displayName") or "")
                    if g_name and not status_info.get("game"):
                        status_info["game"] = g_name
                    raw_tags = st_node.get("freeformTags") or []
                    if isinstance(raw_tags, list) and raw_tags:
                        parsed_tags = [str(t.get("name") or "").strip() for t in raw_tags if isinstance(t, dict) and t.get("name")]
                        if parsed_tags:
                            tags_list = parsed_tags[:6]
        except Exception:
            pass

        return {
            "ok": True,
            "source": "twitch",
            "channel": ch,
            "display_name": status_info.get("display_name") or ch,
            "title": status_info.get("title") or f"{ch} — Live su Twitch",
            "game": status_info.get("game") or "",
            "viewers": status_info.get("viewers") or 0,
            "avatar_url": status_info.get("avatar_url") or "",
            "tags": tags_list[:6],
            "is_verified": is_verified,
            "started_at": started_at,
            "stream_type": "hls",
            "is_live": True,
            "quality": chosen_q,
            "qualities": qualities,
            "mode_label": mode_label,
            "upstream_url": upstream_url,
            "backup_upstream_url": primary_url if upstream_url != primary_url else backup_url,
            "referer": "https://www.twitch.tv/",
            "origin": "https://www.twitch.tv",
        }

    def extract_vod_stream(self, vod_id: str, channel: str = "", preferred_quality: str = "") -> Dict[str, Any]:
        vid = str(vod_id or "").strip()
        if not vid:
            raise TwitchAdapterError("ID VOD Twitch mancante.")
        try:
            eng = self._ensure_engine()
            vod_info = {"id": vid, "channel": str(channel or "").strip().lower()}
            res = eng.get_vod_qualities(vod_info)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore estrazione VOD {vid}: {exc}") from exc

        qual_map: Dict[str, str] = {}
        if isinstance(res, tuple) and res and isinstance(res[0], dict):
            qual_map = res[0]
        elif isinstance(res, dict):
            qual_map = res

        if not qual_map:
            raise TwitchAdapterError(f"Flusso VOD {vid} non disponibile (potrebbe essere riservato agli abbonati).")

        qualities = [k for k in qual_map.keys() if "audio" not in k.lower()] or list(qual_map.keys())
        chosen_q = preferred_quality if preferred_quality in qual_map else qualities[0]
        return {
            "ok": True,
            "source": "twitch",
            "vod_id": vid,
            "channel": str(channel or "").strip().lower(),
            "stream_type": "hls",
            "is_live": False,
            "quality": chosen_q,
            "qualities": qualities,
            "upstream_url": str(qual_map[chosen_q]),
            "referer": "https://www.twitch.tv/",
            "origin": "https://www.twitch.tv",
        }

    @staticmethod
    def _find_ffmpeg_bin() -> str:
        found = shutil.which("ffmpeg")
        if found:
            return found
        candidates = [
            RESOURCES_DIR / "bin" / "ffmpeg.exe",
            RESOURCES_DIR / "ffmpeg.exe",
            PROJECT_ROOT / "build_assets" / "bin" / "ffmpeg.exe",
            PROJECT_ROOT / "vendor" / "twixy" / "ffmpeg.exe",
            PROJECT_ROOT / "vendor" / "ffmpeg" / "ffmpeg.exe",
            PROJECT_ROOT.parent / "Twixy Claude" / "ffmpeg.exe",
            PROJECT_ROOT.parent / "Twixy Complete" / "ffmpeg.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
        ]
        for cand in candidates:
            try:
                if cand.is_file():
                    return str(cand)
            except Exception:
                continue
        return ""

    @staticmethod
    def _clips_output_dir() -> Path:
        home = Path.home()
        videos_dir = home / "Videos"
        base = videos_dir if videos_dir.is_dir() else home
        out_dir = base / "SCENA Clips"
        out_dir.mkdir(parents=True, exist_ok=True)
        return out_dir

    def _get_buffered_live_segments(self, channel: str) -> List[Dict[str, Any]]:
        ch = str(channel or "").strip().lower()
        ad_srv = self._ad_server
        if ad_srv is None:
            return []
        try:
            lock = getattr(ad_srv, "_lock", None)
            slots = getattr(ad_srv, "slots", None)
            if not isinstance(slots, dict):
                return []
            if lock is not None:
                with lock:
                    sl = slots.get("main") or slots.get(f"scena_{ch}")
                    segs = list((sl or {}).get("live_segments") or [])
            else:
                sl = slots.get("main") or slots.get(f"scena_{ch}")
                segs = list((sl or {}).get("live_segments") or [])
            if self._active_live_channel and ch and self._active_live_channel != ch and slots.get(f"scena_{ch}") is None:
                return []
            return [dict(s) for s in segs if isinstance(s, dict)]
        except Exception:
            return []

    def get_clip_buffer_status(self, channel: str) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        segs = self._get_buffered_live_segments(ch)
        total_sec = sum(float(s.get("duration") or 2.0) for s in segs)
        return {
            "ok": True,
            "channel": ch,
            "buffered_sec": round(total_sec, 1),
            "segments_count": len(segs),
            "has_ffmpeg": bool(self._find_ffmpeg_bin()),
            "clips_dir": str(self._clips_output_dir()),
        }

    def _fetch_live_segments_direct(self, channel: str) -> List[Dict[str, Any]]:
        """Fallback se il buffer locale AdStripper è ancora vuoto: legge i segmenti correnti dalla playlist live."""
        ch = str(channel or "").strip().lower()
        pl_url = ""
        with self._lock:
            if self._active_live_channel == ch and self._active_live_primary_url:
                pl_url = self._active_live_primary_url
        if not pl_url:
            eng = self._ensure_engine()
            cfg = load_local_config()
            mode = str(cfg.get("twitch_stream_mode") or "direct_embed")
            res = eng.get_live_stream_qualities(ch, mode=mode)
            qmap = res[0] if isinstance(res, tuple) and res and isinstance(res[0], dict) else (res if isinstance(res, dict) else {})
            if qmap:
                pl_url = str(next(iter(qmap.values())))
        if not pl_url:
            return []

        r = self._http.get(pl_url, timeout=10)
        if r.status_code != 200 or "#EXTM3U" not in r.text:
            return []

        base_url = r.url or pl_url
        segs: List[Dict[str, Any]] = []
        cur_dur = 2.0
        cur_map = ""
        for raw_ln in r.text.splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            if ln.startswith("#EXT-X-MAP:"):
                m = re.search(r'URI="([^"]+)"', ln)
                if m:
                    cur_map = urllib.parse.urljoin(base_url, m.group(1))
            elif ln.startswith("#EXTINF:"):
                try:
                    cur_dur = float(ln.split(":", 1)[1].split(",", 1)[0].strip())
                except Exception:
                    cur_dur = 2.0
            elif not ln.startswith("#"):
                seg_u = urllib.parse.urljoin(base_url, ln)
                ext = ".m4s" if ".m4s" in seg_u.lower() or ".mp4" in seg_u.lower() else ".ts"
                segs.append({
                    "url": seg_u,
                    "duration": cur_dur,
                    "ext": ext,
                    "map_url": cur_map,
                    "local_path": "",
                    "map_local_path": "",
                })
                cur_dur = 2.0
        return segs

    def create_clip(self, channel: str, title: str = "", duration_sec: int = 30) -> Dict[str, Any]:
        """Sistema Clip Studio locale identico a Twixy Claude: ritaglia dal buffer HLS live ed esporta .mp4 (o .ts) su PC."""
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")

        target_sec = max(5.0, min(180.0, float(duration_sec or 30)))

        # 1) Recupera i segmenti dal buffer locale continuo di AdStripperHLSServer (come Twixy Claude)
        segs = self._get_buffered_live_segments(ch)
        if not segs and self._ad_server is not None:
            try:
                self._ad_server.fetch_and_strip_ads("main", from_poller=True)
                time.sleep(0.25)
                segs = self._get_buffered_live_segments(ch)
            except Exception:
                pass
        if not segs:
            segs = self._fetch_live_segments_direct(ch)
        if not segs:
            raise TwitchAdapterError(
                f"Buffer live non ancora disponibile per {ch}. Attendi qualche secondo di riproduzione e riprova."
            )

        # 2) Seleziona gli ultimi N segmenti che coprono target_sec
        selected: List[Dict[str, Any]] = []
        acc = 0.0
        for ent in reversed(segs):
            selected.append(ent)
            acc += max(0.5, float(ent.get("duration") or 2.0))
            if acc >= target_sec:
                break
        selected.reverse()

        # 3) Assicura che ogni segmento esista localmente su disco
        tmp_dir = Path(tempfile.mkdtemp(prefix="scena_clip_"))
        local_files: List[Path] = []
        init_map_path: Optional[Path] = None
        is_fmp4 = False

        try:
            for idx, ent in enumerate(selected):
                lp_raw = str(ent.get("local_path") or "").strip()
                ext_raw = str(ent.get("ext") or "").strip().lower()
                seg_url = str(ent.get("url") or "").strip()
                if not ext_raw:
                    ext_raw = ".m4s" if (".m4s" in seg_url.lower() or ".mp4" in seg_url.lower()) else ".ts"
                if ext_raw in (".m4s", ".mp4", "m4s", "mp4"):
                    is_fmp4 = True
                if not ext_raw.startswith("."):
                    ext_raw = "." + ext_raw

                # Eventuale init segment fMP4 (#EXT-X-MAP)
                if init_map_path is None:
                    mlp = str(ent.get("map_local_path") or "").strip()
                    if mlp and os.path.isfile(mlp) and os.path.getsize(mlp) > 0:
                        init_map_path = Path(mlp)
                    elif ent.get("map_url"):
                        try:
                            rm = self._http.get(str(ent["map_url"]), timeout=6)
                            if rm.status_code == 200 and rm.content:
                                mp_dst = tmp_dir / "init.mp4"
                                mp_dst.write_bytes(rm.content)
                                init_map_path = mp_dst
                                is_fmp4 = True
                        except Exception:
                            pass

                if lp_raw and os.path.isfile(lp_raw) and os.path.getsize(lp_raw) > 0:
                    local_files.append(Path(lp_raw))
                    continue

                if seg_url:
                    try:
                        rs = self._http.get(seg_url, timeout=8)
                        if rs.status_code == 200 and rs.content:
                            dst = tmp_dir / f"seg_{idx:04d}{ext_raw}"
                            dst.write_bytes(rs.content)
                            local_files.append(dst)
                    except Exception:
                        continue

            if not local_files:
                raise TwitchAdapterError(
                    f"Nessun segmento video pronto per la clip su {ch}. Riprova tra 2-3 secondi."
                )

            # 4) Costruisci nome file in ~/Videos/SCENA Clips/
            out_dir = self._clips_output_dir()
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_title = re.sub(r"[^a-zA-Z0-9_\- ]+", "", str(title or "").strip()).strip().replace(" ", "_")[:36]
            base_name = f"{ch}_{safe_title}_{stamp}" if safe_title else f"{ch}_{stamp}_{int(round(acc))}s"

            ffmpeg_bin = self._find_ffmpeg_bin()
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            out_path: Optional[Path] = None

            if ffmpeg_bin:
                mp4_target = out_dir / f"{base_name}.mp4"
                if is_fmp4 and init_map_path and init_map_path.is_file():
                    raw_fmp4 = tmp_dir / "combined.mp4"
                    with raw_fmp4.open("wb") as wf:
                        wf.write(init_map_path.read_bytes())
                        for lf in local_files:
                            wf.write(lf.read_bytes())
                    cmd = [
                        ffmpeg_bin, "-y", "-v", "error",
                        "-i", str(raw_fmp4),
                        "-c", "copy", "-movflags", "+faststart",
                        str(mp4_target),
                    ]
                    proc = subprocess.run(cmd, capture_output=True, timeout=45, creationflags=creationflags)
                    if proc.returncode == 0 and mp4_target.is_file() and mp4_target.stat().st_size > 0:
                        out_path = mp4_target
                else:
                    concat_txt = tmp_dir / "concat.txt"
                    lines = []
                    for lf in local_files:
                        escaped = lf.resolve().as_posix().replace("'", "'\\''")
                        lines.append(f"file '{escaped}'")
                    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")

                    for extra_flags in (
                        ["-c", "copy", "-movflags", "+faststart"],
                        ["-fflags", "+genpts", "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart"],
                    ):
                        cmd = [
                            ffmpeg_bin, "-y", "-v", "error",
                            "-f", "concat", "-safe", "0",
                            "-i", str(concat_txt),
                            *extra_flags,
                            str(mp4_target),
                        ]
                        proc = subprocess.run(cmd, capture_output=True, timeout=45, creationflags=creationflags)
                        if proc.returncode == 0 and mp4_target.is_file() and mp4_target.stat().st_size > 0:
                            out_path = mp4_target
                            break

            # Fallback senza FFmpeg (o se remux fallisce): salva direttamente stream concatenato .ts / .mp4
            if out_path is None:
                ext_out = ".mp4" if (is_fmp4 and init_map_path) else ".ts"
                fb_target = out_dir / f"{base_name}{ext_out}"
                with fb_target.open("wb") as wf:
                    if is_fmp4 and init_map_path and init_map_path.is_file():
                        wf.write(init_map_path.read_bytes())
                    for lf in local_files:
                        wf.write(lf.read_bytes())
                out_path = fb_target

            size_bytes = out_path.stat().st_size if out_path.is_file() else 0
            total_buffered = sum(float(s.get("duration") or 2.0) for s in segs)
            return {
                "ok": True,
                "mode": "local",
                "channel": ch,
                "display_name": ch,
                "slug": out_path.stem,
                "clip_url": str(out_path),
                "edit_url": str(out_path.parent),
                "file_path": str(out_path),
                "file_name": out_path.name,
                "folder_path": str(out_path.parent),
                "duration_sec": round(acc, 1),
                "buffered_sec": round(total_buffered, 1),
                "size_bytes": int(size_bytes),
                "used_ffmpeg": bool(ffmpeg_bin and out_path.suffix.lower() == ".mp4"),
                "title": str(title or "").strip() or f"Clip {ch} ({int(round(acc))}s)",
            }
        finally:
            try:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass

    def get_channel_points(self, channel: str) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            return {
                "ok": True,
                "authenticated": False,
                "channel": ch,
                "channel_id": "",
                "balance": 0,
                "points_name": "Punti Canale",
                "claim_id": "",
                "rewards": [],
            }

        channel_id = ""
        balance = 0
        points_name = "Punti Canale"
        claim_id = ""
        rewards: List[Dict[str, Any]] = []

        try:
            data = self._gql(
                """
                query ScenaChannelPoints($login: String!) {
                  user(login: $login) {
                    id
                    channel {
                      self {
                        communityPoints {
                          balance
                          availableClaim { id }
                        }
                      }
                      communityPointsSettings {
                        name
                        isEnabled
                        customRewards {
                          id
                          title
                          prompt
                          cost
                          backgroundColor
                          isEnabled
                          isPaused
                          isInStock
                          isUserInputRequired
                          image { url }
                          defaultImage { url }
                        }
                      }
                    }
                  }
                }
                """,
                {"login": ch},
                use_auth=True,
            )
            u_node = (data.get("data") or {}).get("user") or {}
            if isinstance(u_node, dict):
                channel_id = str(u_node.get("id") or "")
                ch_node = u_node.get("channel") or {}
                cp_self = ((ch_node.get("self") or {}).get("communityPoints")) or {}
                if cp_self.get("balance") is not None:
                    balance = int(cp_self.get("balance") or 0)
                av_claim = cp_self.get("availableClaim") or {}
                if isinstance(av_claim, dict) and av_claim.get("id"):
                    claim_id = str(av_claim["id"])
                cp_set = ch_node.get("communityPointsSettings") or {}
                if cp_set.get("name"):
                    points_name = str(cp_set["name"])
                raw_rewards = cp_set.get("customRewards") or []
                if isinstance(raw_rewards, list):
                    for rw in raw_rewards:
                        if not isinstance(rw, dict) or not rw.get("id"):
                            continue
                        if not bool(rw.get("isEnabled", True)):
                            continue
                        img_obj = rw.get("image") or rw.get("defaultImage") or {}
                        rewards.append({
                            "id": str(rw["id"]),
                            "title": str(rw.get("title") or "Ricompensa"),
                            "prompt": str(rw.get("prompt") or ""),
                            "cost": int(rw.get("cost") or 0),
                            "background_color": str(rw.get("backgroundColor") or "#7c3aed"),
                            "is_paused": bool(rw.get("isPaused", False)),
                            "is_in_stock": bool(rw.get("isInStock", True)),
                            "is_user_input_required": bool(rw.get("isUserInputRequired", False)),
                            "image_url": str(img_obj.get("url") or "") if isinstance(img_obj, dict) else "",
                        })
                    rewards.sort(key=lambda r: (r["cost"], r["title"].lower()))
        except Exception:
            pass

        if balance == 0 and not claim_id:
            try:
                eng = self._ensure_engine()
                if hasattr(eng, "fetch_channel_live_context"):
                    ctx = eng.fetch_channel_live_context(ch) or {}
                    if isinstance(ctx, dict):
                        if not channel_id and ctx.get("channel_id"):
                            channel_id = str(ctx["channel_id"])
                        if ctx.get("points_balance") is not None:
                            balance = int(ctx.get("points_balance") or 0)
                        if ctx.get("claim_id"):
                            claim_id = str(ctx["claim_id"])
            except Exception:
                pass

        return {
            "ok": True,
            "authenticated": True,
            "channel": ch,
            "channel_id": channel_id,
            "balance": balance,
            "points_name": points_name,
            "claim_id": claim_id,
            "rewards": rewards,
        }

    def claim_channel_points_bonus(self, channel_id: str, claim_id: str) -> Dict[str, Any]:
        cid = str(channel_id or "").strip()
        cl_id = str(claim_id or "").strip()
        if not cid or not cl_id:
            raise TwitchAdapterError("Parametri bonus Punti Canale mancanti.")
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            raise TwitchAdapterError("Accedi con Twitch per riscattare il bonus punti.")
        try:
            eng = self._ensure_engine()
            if hasattr(eng, "claim_community_points_bonus"):
                if eng.claim_community_points_bonus(cid, cl_id):
                    return {"ok": True, "claimed": True, "bonus": 50}
        except Exception:
            pass

        headers = {
            "Client-ID": str(cfg.get("twitch_client_id") or TWITCH_GQL_CLIENT_ID),
            "Authorization": f"OAuth {token}",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        }
        payload = {
            "operationName": "ClaimCommunityPoints",
            "variables": {"input": {"channelID": cid, "claimID": cl_id}},
            "extensions": {
                "persistedQuery": {
                    "version": 1,
                    "sha256Hash": "46aaeebe02c99afdf4fc97c7c0cba964124bf6b0af229395f1f6d1feed05b3d0",
                }
            },
        }
        r = self._http.post(TWITCH_GQL_URL, json=payload, headers=headers, timeout=10)
        if r.status_code != 200:
            raise TwitchAdapterError(f"Errore riscatto bonus HTTP {r.status_code}")
        js = r.json() if r.content else {}
        errs = js.get("errors") or []
        if errs:
            raise TwitchAdapterError(str(errs[0].get("message") or "Bonus non riscattabile."))
        return {"ok": True, "claimed": True, "bonus": 50}

    def redeem_channel_reward(
        self,
        channel_id: str,
        reward_id: str,
        title: str = "",
        cost: int = 0,
        text_input: str = "",
    ) -> Dict[str, Any]:
        cid = str(channel_id or "").strip()
        rid = str(reward_id or "").strip()
        if not cid or not rid:
            raise TwitchAdapterError("Dati ricompensa mancanti.")
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            raise TwitchAdapterError("Accedi con Twitch per riscattare ricompense.")
        inp: Dict[str, Any] = {
            "channelID": cid,
            "rewardID": rid,
            "title": str(title or ""),
            "cost": int(cost or 0),
        }
        if str(text_input or "").strip():
            inp["textInput"] = str(text_input).strip()[:500]
        res = self._gql(
            """
            mutation ScenaRedeemCustomReward($input: RedeemCommunityPointsCustomRewardInput!) {
              redeemCommunityPointsCustomReward(input: $input) {
                redemption { id }
                error { code }
              }
            }
            """,
            {"input": inp},
            use_auth=True,
        )
        errs = res.get("errors") or []
        if errs:
            raise TwitchAdapterError(str(errs[0].get("message") or "Riscatto ricompensa rifiutato da Twitch."))
        out = (res.get("data") or {}).get("redeemCommunityPointsCustomReward") or {}
        err_obj = out.get("error") or {}
        if isinstance(err_obj, dict) and err_obj.get("code"):
            raise TwitchAdapterError(f"Riscatto non riuscito ({err_obj['code']}).")
        red = out.get("redemption") or {}
        return {
            "ok": True,
            "redeemed": True,
            "redemption_id": str(red.get("id") or "") if isinstance(red, dict) else "",
        }

    @staticmethod
    def _mpv_install_dir() -> Path:
        base = PROJECT_ROOT / "data" / "bin" / "mpv"
        base.mkdir(parents=True, exist_ok=True)
        return base

    @classmethod
    def _find_mpv_bin(cls) -> str:
        candidates = [
            PROJECT_ROOT / "vendor" / "mpv" / "mpv.exe",
            RESOURCES_DIR / "vendor" / "mpv" / "mpv.exe",
            PROJECT_ROOT / "data" / "bin" / "mpv" / "mpv.exe",
            PROJECT_ROOT / "data" / "bin" / "mpv.exe",
            RESOURCES_DIR / "bin" / "mpv.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "mpv.exe",
        ]
        for c in candidates:
            try:
                if c.is_file():
                    return str(c)
            except Exception:
                pass
        found = shutil.which("mpv") or shutil.which("mpv.exe")
        return str(found) if found else ""

    def ensure_mpv_binary(self) -> str:

        existing = self._find_mpv_bin()

        if existing:

            return existing

        if os.name != "nt":

            return ""

        dl_lock = getattr(self, "_mpv_dl_lock", None)

        if dl_lock is None:

            dl_lock = threading.Lock()

            self._mpv_dl_lock = dl_lock

        with dl_lock:

            existing = self._find_mpv_bin()

            if existing:

                return existing

            install_dir = self._mpv_install_dir()

            install_dir.mkdir(parents=True, exist_ok=True)

            dest_exe = install_dir / "mpv.exe"

            try:

                if dest_exe.is_file() and dest_exe.stat().st_size <= 1_000_000:

                    dest_exe.unlink()

            except Exception:

                pass



            asset_urls: List[Tuple[str, str]] = []

            try:

                rel = requests.get(

                    "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest",

                    headers={"Accept": "application/vnd.github+json", "User-Agent": "SCENA-Desktop/2.1"},

                    timeout=(8, 15),

                )

                if rel.status_code == 200:

                    assets = (rel.json() or {}).get("assets") or []

                    # Preferisci mpv-x86_64 standard (compatibile con tutte le CPU x64), poi v3

                    def _rank_asset(a: Dict[str, Any]) -> int:

                        nm = str(a.get("name") or "").lower()

                        if not nm.startswith("mpv-x86_64-") or "dev" in nm or "debug" in nm:

                            return 99

                        if nm.endswith(".zip") and "v3" not in nm:

                            return 0

                        if nm.endswith(".7z") and "v3" not in nm:

                            return 1

                        if nm.endswith(".zip"):

                            return 2

                        if nm.endswith(".7z"):

                            return 3

                        return 99



                    ranked = sorted(

                        (a for a in assets if isinstance(a, dict) and _rank_asset(a) < 99),

                        key=_rank_asset,

                    )

                    for a in ranked[:4]:

                        u = str(a.get("browser_download_url") or "").strip()

                        nm = str(a.get("name") or "").strip()

                        if u and nm:

                            asset_urls.append((nm, u))

            except Exception:

                pass



            # Fallback HTML senza API GitHub (aggira il rate-limit 403 su IP condivisi)

            if not asset_urls:

                try:

                    r_lat = requests.get(

                        "https://github.com/shinchiro/mpv-winbuild-cmake/releases/latest",

                        headers={"User-Agent": "SCENA-Desktop/2.1"},

                        allow_redirects=True,

                        timeout=(8, 15),

                    )

                    tag = str(r_lat.url or "").rstrip("/").split("/")[-1]

                    if tag and tag != "latest":

                        r_exp = requests.get(

                            f"https://github.com/shinchiro/mpv-winbuild-cmake/releases/expanded_assets/{tag}",

                            headers={"User-Agent": "SCENA-Desktop/2.1"},

                            timeout=(8, 15),

                        )

                        if r_exp.status_code == 200:

                            import re as _re_mpv

                            hrefs = _re_mpv.findall(

                                r'href="(/shinchiro/mpv-winbuild-cmake/releases/download/[^"]+/mpv-x86_64-[^"]+\.(?:7z|zip))"',

                                r_exp.text or "",

                                flags=_re_mpv.I,

                            )

                            hrefs = [h for h in hrefs if "dev" not in h.lower() and "debug" not in h.lower()]

                            hrefs.sort(key=lambda h: (1 if "v3" in h.lower() else 0, 0 if h.lower().endswith(".zip") else 1))

                            for h in hrefs[:4]:

                                asset_urls.append((h.rsplit("/", 1)[-1], f"https://github.com{h}"))

                except Exception:

                    pass



            if not asset_urls:

                return ""



            for asset_name, dl_url in asset_urls:

                tmp_dir = Path(tempfile.mkdtemp(prefix="scena_mpv_dl_"))

                try:

                    arch_path = tmp_dir / asset_name

                    with requests.get(

                        dl_url,

                        headers={"User-Agent": "SCENA-Desktop/2.1"},

                        stream=True,

                        timeout=(10, 45),

                    ) as resp:

                        if resp.status_code != 200:

                            continue

                        with open(arch_path, "wb") as fp:

                            for chunk in resp.iter_content(chunk_size=262144):

                                if chunk:

                                    fp.write(chunk)



                    if not arch_path.is_file() or arch_path.stat().st_size < 1_000_000:

                        continue



                    extract_dir = tmp_dir / "out"

                    extract_dir.mkdir(parents=True, exist_ok=True)

                    extracted = False



                    if asset_name.lower().endswith(".zip"):

                        import zipfile as _zf

                        with _zf.ZipFile(arch_path, "r") as zf:

                            zf.extractall(extract_dir)

                        extracted = True

                    else:

                        # Windows 10/11 include tar.exe (libarchive) che estrae nativamente anche .7z

                        tar_bin = shutil.which("tar") or r"C:\Windows\System32\tar.exe"

                        if tar_bin and Path(tar_bin).is_file():

                            r_tar = subprocess.run(

                                [tar_bin, "-xf", str(arch_path), "-C", str(extract_dir)],

                                capture_output=True,

                                timeout=120,

                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),

                            )

                            if r_tar.returncode == 0:

                                extracted = True

                        if not extracted:

                            seven_z = (

                                shutil.which("7z")

                                or shutil.which("7za")

                                or (r"C:\Program Files\7-Zip\7z.exe" if Path(r"C:\Program Files\7-Zip\7z.exe").is_file() else "")

                            )

                            if seven_z:

                                r_7z = subprocess.run(

                                    [seven_z, "x", "-y", f"-o{extract_dir}", str(arch_path)],

                                    capture_output=True,

                                    timeout=120,

                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),

                                )

                                if r_7z.returncode == 0:

                                    extracted = True



                    if not extracted:

                        continue



                    found_exe = next(

                        (p for p in extract_dir.rglob("mpv.exe") if p.is_file() and p.stat().st_size > 1_000_000),

                        None,

                    )

                    if found_exe is None:

                        continue



                    src_root = found_exe.parent

                    for item in src_root.iterdir():

                        dst = install_dir / item.name

                        if item.is_file():

                            shutil.copy2(item, dst)

                        elif item.is_dir() and item.name.lower() in ("mpv", "d3dcompiler"):

                            shutil.copytree(item, dst, dirs_exist_ok=True)



                    if dest_exe.is_file() and dest_exe.stat().st_size > 1_000_000:

                        return str(dest_exe)

                except Exception:

                    continue

                finally:

                    shutil.rmtree(tmp_dir, ignore_errors=True)



            return self._find_mpv_bin()

    def ensure_mpv_background(self) -> None:
        if self._find_mpv_bin():
            return
        if getattr(self, "_mpv_bg_started", False):
            return
        self._mpv_bg_started = True
        threading.Thread(target=self.ensure_mpv_binary, daemon=True, name="scena-mpv-auto-dl").start()

    def _get_mpv_host(self) -> _EmbeddedMpvHost:
        host = getattr(self, "_mpv_host", None)
        if host is None:
            host = _EmbeddedMpvHost()
            self._mpv_host = host
        return host

    def _get_mpv_ipc_lock(self) -> threading.Lock:
        lk = getattr(self, "_mpv_ipc_lock", None)
        if lk is None:
            lk = threading.Lock()
            self._mpv_ipc_lock = lk
        return lk

    def _send_mpv_ipc(self, command: List[Any]) -> bool:
        pipe = str(getattr(self, "_mpv_ipc_pipe", "") or "")
        if not pipe or os.name != "nt":
            return False
        payload = (json.dumps({"command": command}) + "\n").encode("utf-8")
        lk = self._get_mpv_ipc_lock()
        for _ in range(6):
            try:
                with lk:
                    with open(pipe, "r+b", buffering=0) as fp:
                        fp.write(payload)
                        fp.flush()
                return True
            except Exception:
                time.sleep(0.03)
        return False

    def _query_mpv_ipc(self, command: List[Any]) -> Any:
        pipe = str(getattr(self, "_mpv_ipc_pipe", "") or "")
        if not pipe or os.name != "nt":
            return None
        req_id = int(time.monotonic() * 1000) & 0x7FFFFFFF
        payload = (json.dumps({"command": command, "request_id": req_id}) + "\n").encode("utf-8")
        lk = self._get_mpv_ipc_lock()
        try:
            with lk:
                with open(pipe, "r+b", buffering=0) as fp:
                    fp.write(payload)
                    fp.flush()
                    buf = b""
                    for _ in range(12):
                        ch = fp.read(4096)
                        if not ch:
                            break
                        buf += ch
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            try:
                                obj = json.loads(line.decode("utf-8", errors="ignore"))
                            except Exception:
                                continue
                            if isinstance(obj, dict) and obj.get("request_id") == req_id:
                                return obj.get("data") if obj.get("error") == "success" else None
        except Exception:
            return None
        return None

    def _next_mpv_gen(self) -> int:
        with self._lock:
            gen = int(getattr(self, "_mpv_gen", 0) or 0) + 1
            self._mpv_gen = gen
            return gen

    def _is_mpv_gen_current(self, gen: int) -> bool:
        with self._lock:
            return int(getattr(self, "_mpv_gen", 0) or 0) == gen

    def _log_adblock(self, message: str, is_error: bool = False) -> None:
        logs = getattr(self, "_adblock_logs", None)
        if logs is None:
            logs = []
            self._adblock_logs = logs
        ts = time.strftime("%H:%M:%S")
        prefix = "ERR" if is_error else "INFO"
        entry = f"[{ts}] [{prefix}] {str(message or '').strip()[:260]}"
        logs.append(entry)
        if len(logs) > 80:
            del logs[:-80]
        if is_error:
            self._adblock_last_error = str(message or "").strip()[:260]
        elif not getattr(self, "_adblock_last_error", ""):
            self._adblock_last_error = ""

    def get_adblock_diagnostics(self) -> Dict[str, Any]:
        cfg = load_local_config()
        enabled = bool(cfg.get("twitch_ad_stripper_enabled", True))
        ad_srv = getattr(self, "_ad_server", None)
        last_err = str(getattr(self, "_adblock_last_error", "") or "")
        port = 0
        blocked = 0
        cf_live = False
        if enabled and ad_srv is None:
            try:
                ad_srv = self._ensure_ad_server()
                self._adblock_last_error = ""
                last_err = ""
                self._log_adblock(f"Proxy AdStripper attivo su 127.0.0.1:{getattr(ad_srv, 'port', 0)}")
            except Exception as exc:
                last_err = str(exc)
                self._log_adblock(f"Avvio proxy AdStripper fallito: {exc}", is_error=True)
        if ad_srv is not None:
            port = int(getattr(ad_srv, "port", 0) or 0)
            blocked = int(getattr(ad_srv, "ads_blocked_count", 0) or 0)
            try:
                if hasattr(ad_srv, "is_slot_cloudfront_live"):
                    cf_live = bool(ad_srv.is_slot_cloudfront_live("main"))
            except Exception:
                cf_live = False
        if not enabled:
            status = "disabled"
        elif last_err and port <= 0:
            status = "error"
        else:
            status = "active"
        return {
            "ok": True,
            "enabled": enabled,
            "status": status,
            "port": port,
            "ads_blocked_count": blocked,
            "active_channel": str(getattr(self, "_active_live_channel", "") or ""),
            "is_cloudfront_fallback": cf_live,
            "last_error": last_err,
            "logs": list(getattr(self, "_adblock_logs", None) or []),
        }

    @staticmethod
    def _match_preferred_quality(primary_map: Dict[str, str], qualities: List[str], preferred: str) -> str:
        if not qualities:
            return next(iter(primary_map.keys()), "")
        pref = str(preferred or "").strip()
        if not pref:
            return qualities[0]
        if pref in primary_map:
            return pref
        low = pref.lower()
        if low in ("source", "chunked", "best"):
            for q in qualities:
                ql = q.lower()
                if "source" in ql or "chunked" in ql or "1080p" in ql:
                    return q
            return qualities[0]
        m = re.search(r"(\d{3,4})p", low)
        if m:
            want_h = m.group(1) + "p"
            for q in qualities:
                if want_h in q.lower():
                    return q
        return qualities[0]

    def build_mpv_live_args(
        self,
        cfg: Dict[str, Any],
        mpv_bin: str,
        title: str,
        pipe_name: str,
        volume: int,
        muted: bool,
        paused: bool,
        stream_url: str,
        embedded: bool = False,
        child_hwnd: int = 0,
        is_cf_live: bool = False,
    ) -> List[str]:
        """Costruisce i flag MPV per i profili 'stable_anti_ad' e 'low_latency' (MAI --untimed, MAI retry su 404 locali)."""
        fit_mode = str(cfg.get("twitch_video_fit") or "fit").strip().lower()
        panscan_val = "1.0" if fit_mode == "fill" else "0.0"
        profile = str(cfg.get("twitch_playback_profile") or "stable_anti_ad").strip().lower()
        user_cache_secs = max(2, min(60, int(cfg.get("twitch_mpv_cache_secs", 12) or 12)))
        max_mb = max(8, min(256, int(cfg.get("twitch_mpv_demuxer_max_mb", 48) or 48)))

        is_local_proxy = ("127.0.0.1" in str(stream_url)) or ("localhost" in str(stream_url))
        # Correzione critica: sul proxy locale 127.0.0.1 un segmento rimosso/scaduto dà HTTP 404;
        # usare 4xx,5xx bloccava FFmpeg in loop di retry su un 404 che non esisterà mai.
        http_err_policy = "5xx" if is_local_proxy else "429,5xx"

        args = [
            mpv_bin,
            f"--force-media-title={title}",
            f"--input-ipc-server={pipe_name}",
            f"--volume={max(0, min(100, int(volume)))}",
            f"--mute={'yes' if muted else 'no'}",
            f"--pause={'yes' if paused else 'no'}",
            "--hwdec=d3d11va,auto-safe",
            "--vo=gpu",
            f"--panscan={panscan_val}",
            "--video-aspect-override=-1",
            "--vd-lavc-framedrop=none",
            "--vd-lavc-fast=yes",
            "--framedrop=no",
            "--cache=yes",
            "--cache-pause=yes",
            "--cache-pause-initial=no",
            "--hls-bitrate=max",
            "--video-sync=audio",
            "--autosync=30",
            "--audio-pitch-correction=yes",
            "--demuxer-lavf-probesize=524288",
            "--demuxer-lavf-analyzeduration=0.35",
        ]
        if embedded:
            args.extend([
                f"--wid={child_hwnd}",
                "--no-border",
                "--osc=no",
                "--osd-level=0",
                "--no-input-default-bindings",
                "--input-vo-keyboard=no",
                "--keep-open=no",
                "--force-window=yes",
            ])

        if is_cf_live:
            cache_secs = max(18, user_cache_secs)
            readahead = 12.0
            pause_wait = 0.60
            audio_buf = 0.12
            live_idx = -2
            eff_mb = max(96, max_mb)
        elif profile == "low_latency":
            cache_secs = 5 if user_cache_secs == 12 else min(user_cache_secs, 15)
            readahead = round(min(2.2, max(1.2, cache_secs * 0.4)), 2)
            pause_wait = 0.22
            audio_buf = 0.09
            live_idx = -1
            eff_mb = max_mb
        else:
            # Profilo predefinito: Stabile anti-ad
            cache_secs = user_cache_secs
            readahead = round(max(4.5, min(12.0, cache_secs * 0.5)), 2)
            pause_wait = 0.55
            audio_buf = 0.12
            live_idx = -3
            eff_mb = max(48, max_mb)

        args.extend([
            f"--demuxer-readahead-secs={readahead:.2f}",
            f"--demuxer-max-bytes={eff_mb}M",
            f"--cache-secs={cache_secs}",
            f"--cache-pause-wait={pause_wait:.2f}",
            f"--audio-buffer={audio_buf:.2f}",
            f"--demuxer-lavf-o=live_start_index={live_idx},http_persistent=1,tcp_nodelay=1,max_reload=2000,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error={http_err_policy},reconnect_delay_max=2,rw_timeout=6000000",
            f"--stream-lavf-o=tcp_nodelay=1,reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,reconnect_on_http_error={http_err_policy},reconnect_delay_max=2,rw_timeout=6000000",
            stream_url,
        ])
        return args

    def apply_runtime_mpv_settings(self, cfg: Optional[Dict[str, Any]] = None) -> None:
        """Applica a caldo su MPV e AdStripper le impostazioni modificate senza riavviare l'app."""
        active_cfg = cfg if isinstance(cfg, dict) else load_local_config()
        fit_mode = str(active_cfg.get("twitch_video_fit") or "fit").strip().lower()
        panscan_num = 1.0 if fit_mode == "fill" else 0.0
        self._send_mpv_ipc(["set_property", "panscan", panscan_num])
        if not bool(active_cfg.get("twitch_auto_speed_catchup", True)):
            self._send_mpv_ipc(["set_property", "speed", 1.0])
        profile = str(active_cfg.get("twitch_playback_profile") or "stable_anti_ad").strip().lower()
        turbo_lvl = 2 if profile == "low_latency" else 1
        ad_srv = getattr(self, "_ad_server", None)
        if ad_srv is not None:
            try:
                ad_srv._turbo_zero_delay = True
                ad_srv._turbo_zero_delay_level = turbo_lvl
                if hasattr(ad_srv, "set_live_delay_ms"):
                    ad_srv.set_live_delay_ms(120 if profile == "low_latency" else 550)
            except Exception:
                pass

    def launch_mpv_live(
        self,
        channel: str,
        preferred_quality: str = "",
        parent_hwnd: int = 0,
        x: int = 0,
        y: int = 0,
        width: int = 0,
        height: int = 0,
        volume: int = 100,
        muted: bool = False,
        stream_url: str = "",
        display_name: str = "",
        paused: bool = False,
    ) -> Dict[str, Any]:
        my_gen = self._next_mpv_gen()
        mpv_bin = self.ensure_mpv_binary()
        if not mpv_bin:
            raise TwitchAdapterError(
                "mpv.exe non trovato e download automatico fallito. Copia mpv.exe in vendor/mpv/."
            )
        if not self._is_mpv_gen_current(my_gen):
            return {"ok": True, "cancelled": True, "embedded": False, "channel": channel, "quality": "", "turbo_level": 1, "mpv_bin": mpv_bin}
        direct_url = str(stream_url or "").strip()
        if direct_url.startswith(("http://", "https://")):
            info = {
                "channel": str(channel or "").strip().lower(),
                "display_name": str(display_name or channel or "").strip(),
                "quality": str(preferred_quality or ""),
                "upstream_url": direct_url,
            }
        else:
            info = self.extract_live_stream(channel, preferred_quality=preferred_quality)
        if not self._is_mpv_gen_current(my_gen):
            return {"ok": True, "cancelled": True, "embedded": False, "channel": channel, "quality": "", "turbo_level": 1, "mpv_bin": mpv_bin}
        cfg = load_local_config()
        resolved_url = str(info.get("upstream_url") or "")
        if not resolved_url:
            raise TwitchAdapterError("Nessuno stream disponibile per MPV.")
        stream_url = resolved_url
        profile = str(cfg.get("twitch_playback_profile") or "stable_anti_ad").strip().lower()
        turbo_lvl = 2 if profile == "low_latency" else 1
        prof_label = "Bassa latenza" if profile == "low_latency" else "Stabile anti-ad"
        title = f"{info.get('display_name') or channel} — SCENA MPV ({prof_label})"
        is_cf_live = False
        try:
            ad_srv = getattr(self, "_ad_server", None)
            if ad_srv is not None and hasattr(ad_srv, "is_slot_cloudfront_live"):
                is_cf_live = bool(ad_srv.is_slot_cloudfront_live("main"))
        except Exception:
            is_cf_live = False
        child_hwnd = 0
        embedded = False
        if os.name == "nt" and int(parent_hwnd or 0) > 0:
            host = self._get_mpv_host()
            child_hwnd = host.ensure(int(parent_hwnd), x, y, max(1, width), max(1, height), visible=(width > 4 and height > 4))
            embedded = child_hwnd > 0
        try:
            ad_srv_pw = getattr(self, "_ad_server", None)
            if ad_srv_pw is not None:
                ad_srv_pw._turbo_zero_delay = True
                ad_srv_pw._turbo_zero_delay_level = turbo_lvl
                if hasattr(ad_srv_pw, "set_live_delay_ms"):
                    ad_srv_pw.set_live_delay_ms(120 if profile == "low_latency" else 550)
                try:
                    from twixy_ui import _state as _tw_st  # type: ignore
                    _tw_st.ACTIVE_TURBO_LEVEL = turbo_lvl
                except Exception:
                    pass
                if hasattr(ad_srv_pw, "prewarm_slot") and "127.0.0.1" in stream_url:
                    ad_srv_pw.prewarm_slot("main", timeout_sec=0.85)
                if hasattr(ad_srv_pw, "is_slot_cloudfront_live"):
                    is_cf_live = bool(ad_srv_pw.is_slot_cloudfront_live("main"))
        except Exception:
            pass
        pipe_name = rf"\\.\pipe\scena_mpv_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self._mpv_ipc_pipe = pipe_name
        self._mpv_last_url = stream_url
        self._mpv_volume = float(max(0, min(100, int(volume))))
        self._mpv_muted = bool(muted)
        self._mpv_paused = bool(paused)
        self._mpv_launch_ctx = {
            "channel": str(info.get("channel") or channel),
            "preferred_quality": str(info.get("quality") or preferred_quality or ""),
            "parent_hwnd": int(parent_hwnd or 0),
            "stream_url": stream_url,
            "display_name": str(info.get("display_name") or display_name or channel),
        }
        args = self.build_mpv_live_args(
            cfg=cfg,
            mpv_bin=mpv_bin,
            title=title,
            pipe_name=pipe_name,
            volume=volume,
            muted=muted,
            paused=paused,
            stream_url=stream_url,
            embedded=embedded,
            child_hwnd=child_hwnd,
            is_cf_live=is_cf_live,
        )
        self._log_adblock(
            f"Avvio MPV su {info.get('channel') or channel} · profilo={profile} · fit={cfg.get('twitch_video_fit', 'fit')} · proxy_locale={'127.0.0.1' in stream_url}"
        )
        if not self._is_mpv_gen_current(my_gen):
            host_c = getattr(self, "_mpv_host", None)
            if host_c is not None:
                host_c.set_bounds(0, 0, 1, 1, False)
            return {"ok": True, "cancelled": True, "embedded": False, "channel": channel, "quality": "", "turbo_level": turbo_lvl, "mpv_bin": mpv_bin}
        try:
            old_proc = getattr(self, "_mpv_proc", None)
            self._mpv_proc = None
            if old_proc is not None:
                try:
                    old_proc.terminate()
                    try:
                        old_proc.wait(timeout=0.8)
                    except Exception:
                        old_proc.kill()
                except Exception:
                    pass
            if not self._is_mpv_gen_current(my_gen):
                return {"ok": True, "cancelled": True, "embedded": False, "channel": channel, "quality": "", "turbo_level": turbo_lvl, "mpv_bin": mpv_bin}
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(args, creationflags=creationflags)
            if not self._is_mpv_gen_current(my_gen):
                try:
                    proc.terminate()
                except Exception:
                    pass
                host_c = getattr(self, "_mpv_host", None)
                if host_c is not None:
                    host_c.set_bounds(0, 0, 1, 1, False)
                return {"ok": True, "cancelled": True, "embedded": False, "channel": channel, "quality": "", "turbo_level": turbo_lvl, "mpv_bin": mpv_bin}
            self._mpv_proc = proc
            threading.Thread(
                target=self._mpv_watchdog_loop,
                args=(my_gen, proc, stream_url, turbo_lvl, is_cf_live),
                daemon=True,
                name=f"scena-mpv-wd-{my_gen}",
            ).start()
        except Exception as exc:
            self._log_adblock(f"Errore avvio MPV: {exc}", is_error=True)
            raise TwitchAdapterError(f"Avvio MPV fallito: {exc}") from exc
        return {
            "ok": True,
            "embedded": embedded,
            "channel": info.get("channel") or channel,
            "quality": info.get("quality") or "",
            "profile": profile,
            "video_fit": str(cfg.get("twitch_video_fit") or "fit"),
            "turbo_level": turbo_lvl,
            "mpv_bin": mpv_bin,
        }

    def _mpv_watchdog_loop(
        self,
        my_gen: int,
        proc: Any,
        stream_url: str,
        turbo_lvl: int,
        is_cf_live: bool,
    ) -> None:
        # 1) Appena MPV apre il named pipe, riallinea subito volume e mute desiderati dall'utente
        for _ in range(25):
            if not self._is_mpv_gen_current(my_gen) or proc.poll() is not None:
                return
            if self._send_mpv_ipc(["set_property", "volume", float(getattr(self, "_mpv_volume", 100.0))]):
                self._send_mpv_ipc(["set_property", "mute", bool(getattr(self, "_mpv_muted", False))])
                break
            time.sleep(0.08)

        last_pts = None
        last_pts_mono = time.monotonic()
        idle_since = 0.0
        last_reload_mono = 0.0
        speed_boosted = False
        crash_reopen_done = False

        while self._is_mpv_gen_current(my_gen):
            time.sleep(0.9)
            if not self._is_mpv_gen_current(my_gen):
                return

            # A) CloudFront soft-reopen automatico quando il proxy commuta su CF 10s durante un ad-pod
            try:
                ad_srv = getattr(self, "_ad_server", None)
                if ad_srv is not None and hasattr(ad_srv, "pop_slot_soft_reopen") and ad_srv.pop_slot_soft_reopen("main"):
                    ctx = dict(getattr(self, "_mpv_launch_ctx", None) or {})
                    host = getattr(self, "_mpv_host", None)
                    bx, by, bw, bh, _ = getattr(host, "_last_embedded_bounds", (0, 0, 854, 480, True)) if host else (0, 0, 854, 480, True)
                    if ctx.get("channel"):
                        self.launch_mpv_live(
                            channel=ctx["channel"],
                            preferred_quality=ctx.get("preferred_quality", ""),
                            parent_hwnd=int(ctx.get("parent_hwnd") or 0),
                            x=bx, y=by, width=bw, height=bh,
                            volume=int(getattr(self, "_mpv_volume", 100.0)),
                            muted=bool(getattr(self, "_mpv_muted", False)),
                            stream_url=ctx.get("stream_url", stream_url),
                            display_name=ctx.get("display_name", ctx["channel"]),
                            paused=bool(getattr(self, "_mpv_paused", False)),
                        )
                    return
            except Exception:
                pass

            # B) Auto-recovery se mpv.exe chiude inatteso (EOF/CDN drop) mentre la live e' attiva
            if proc.poll() is not None:
                if not crash_reopen_done and not bool(getattr(self, "_mpv_paused", False)):
                    crash_reopen_done = True
                    ctx = dict(getattr(self, "_mpv_launch_ctx", None) or {})
                    host = getattr(self, "_mpv_host", None)
                    bx, by, bw, bh, _ = getattr(host, "_last_embedded_bounds", (0, 0, 854, 480, True)) if host else (0, 0, 854, 480, True)
                    if ctx.get("channel"):
                        try:
                            self.launch_mpv_live(
                                channel=ctx["channel"],
                                preferred_quality=ctx.get("preferred_quality", ""),
                                parent_hwnd=int(ctx.get("parent_hwnd") or 0),
                                x=bx, y=by, width=bw, height=bh,
                                volume=int(getattr(self, "_mpv_volume", 100.0)),
                                muted=bool(getattr(self, "_mpv_muted", False)),
                                stream_url=ctx.get("stream_url", stream_url),
                                display_name=ctx.get("display_name", ctx["channel"]),
                                paused=False,
                            )
                        except Exception:
                            pass
                return

            if bool(getattr(self, "_mpv_paused", False)):
                last_pts_mono = time.monotonic()
                idle_since = 0.0
                continue

            now_m = time.monotonic()
            pts = self._query_mpv_ipc(["get_property", "playback-time"])
            core_idle = self._query_mpv_ipc(["get_property", "core-idle"])
            cache_dur = self._query_mpv_ipc(["get_property", "demuxer-cache-duration"])

            if isinstance(pts, (int, float)):
                if last_pts is None or abs(float(pts) - float(last_pts)) > 0.05:
                    last_pts = float(pts)
                    last_pts_mono = now_m

            if core_idle is True:
                if idle_since <= 0.0:
                    idle_since = now_m
            else:
                idle_since = 0.0

            # C) Anti-freeze: se il video resta fermo > 4.5s o core-idle > 4.2s, riaggancia il live edge in-place
            stalled = ((now_m - last_pts_mono) >= 4.8) or (idle_since > 0.0 and (now_m - idle_since) >= 4.2)
            if stalled and (now_m - last_reload_mono) >= 6.5 and stream_url:
                last_reload_mono = now_m
                last_pts_mono = now_m
                idle_since = 0.0
                self._send_mpv_ipc(["loadfile", stream_url, "replace"])
                continue

            # D) Catch-up automatico della velocità configurabile (con rispetto di twitch_auto_speed_catchup e twitch_max_catchup_speed)
            if (not is_cf_live) and isinstance(cache_dur, (int, float)):
                live_cfg = load_local_config()
                catchup_on = bool(live_cfg.get("twitch_auto_speed_catchup", True))
                prof_now = str(live_cfg.get("twitch_playback_profile") or "stable_anti_ad").strip().lower()
                max_spd = max(1.02, min(1.25, float(live_cfg.get("twitch_max_catchup_speed", 1.08) or 1.08)))
                cd = float(cache_dur)
                if not catchup_on:
                    if speed_boosted:
                        speed_boosted = False
                        self._send_mpv_ipc(["set_property", "speed", 1.0])
                else:
                    hi_thresh = 1.8 if prof_now == "low_latency" else 5.0
                    lo_thresh = 0.8 if prof_now == "low_latency" else 2.5
                    reload_cap = 7.5 if prof_now == "low_latency" else 15.0
                    if cd >= reload_cap and (now_m - last_reload_mono) >= 6.0:
                        last_reload_mono = now_m
                        speed_boosted = False
                        self._send_mpv_ipc(["set_property", "speed", 1.0])
                        # Salta direttamente al bordo live in cache invece di ricaricare da capo (evita salti indietro!)
                        seek_delta = max(1.0, cd - 0.8)
                        if not self._send_mpv_ipc(["seek", seek_delta, "relative"]):
                            if stream_url:
                                self._send_mpv_ipc(["loadfile", stream_url, "replace"])
                    elif cd > hi_thresh and not speed_boosted:
                        speed_boosted = True
                        self._send_mpv_ipc(["set_property", "speed", max_spd])
                    elif cd <= lo_thresh and speed_boosted:
                        speed_boosted = False
                        self._send_mpv_ipc(["set_property", "speed", 1.0])

    def mpv_command(self, action: str, value: Any = None) -> Dict[str, Any]:
        act = str(action or "").strip().lower()
        sent = False
        if act == "pause":
            self._mpv_paused = bool(value)
            sent = self._send_mpv_ipc(["set_property", "pause", bool(value)])
        elif act == "volume":
            v = max(0.0, min(100.0, float(value if value is not None else 100)))
            self._mpv_volume = v
            sent = self._send_mpv_ipc(["set_property", "volume", v])
        elif act == "mute":
            self._mpv_muted = bool(value)
            sent = self._send_mpv_ipc(["set_property", "mute", bool(value)])
        elif act == "video_fit":
            fit = str(value or "fit").strip().lower()
            sent = self._send_mpv_ipc(["set_property", "panscan", 1.0 if fit == "fill" else 0.0])
        elif act == "speed":
            spd = max(0.5, min(1.5, float(value if value is not None else 1.0)))
            sent = self._send_mpv_ipc(["set_property", "speed", spd])
        elif act == "reload":
            self._mpv_paused = False
            last_u = str(getattr(self, "_mpv_last_url", "") or "")
            if last_u:
                sent = self._send_mpv_ipc(["loadfile", last_u, "replace"])
        return {"ok": True, "sent": sent}

    def stop_mpv(self, destroy_host: bool = False) -> Dict[str, Any]:
        self._next_mpv_gen()
        proc = getattr(self, "_mpv_proc", None)
        self._mpv_proc = None
        self._mpv_ipc_pipe = ""
        if proc is not None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    proc.kill()
            except Exception:
                pass
        host = getattr(self, "_mpv_host", None)
        if host is not None:
            if destroy_host:
                host.destroy()
            else:
                if host.is_pip():
                    host.set_pip(False)
                host.set_bounds(0, 0, 1, 1, False)
        return {"ok": True, "stopped": True}

    def shutdown(self) -> None:
        self.stop_mpv(destroy_host=True)
        if self._ad_server is not None:
            try:
                self._ad_server.shutdown()
            except Exception:
                pass
            self._ad_server = None
