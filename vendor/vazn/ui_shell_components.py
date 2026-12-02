"""VAZN Frameless Shell Components: Sidebar (300px / 84px responsive), Custom 36px Titlebar,
Top Bar (Search pill + 4 circular 48x48 icon buttons), and Pure Sport Categories Hub (PNG per sport).
"""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from typing import Any, Callable, Dict, List, Optional, Tuple

import customtkinter as ctk
from PIL import ImageTk

from ui_theme_tokens import (
    R_LG,
    R_XL,
    TOK_ACCENT_SOFT,
    TOK_BG_APP,
    TOK_BG_SIDEBAR,
    TOK_ICON_INACTIVE,
    TOK_PRIMARY,
    TOK_STROKE,
    TOK_SURFACE,
    TOK_SURFACE_HOVER,
    TOK_TEXT_0,
    TOK_TEXT_1,
    TOK_TEXT_3,
    TOK_TEXT_4,
    TOK_WIN_CLOSE_HOV,
    TOK_WIN_GLYPH,
    get_sport_png_tk,
    get_ui_icon_tk,
    load_logo_icon_pil,
    load_logo_wordmark_pil,
    px_font,
    render_app_bg_slice,
    render_gradient_box,
    render_sidebar_bg,
    render_startup_splash_bg,
    render_vertical_accent_bar,
)


def _rrect_pts(x0: float, y0: float, x1: float, y1: float, r: float):
    r = max(2.0, min(float(r), (x1 - x0) / 2.0, (y1 - y0) / 2.0))
    return (
        x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
        x1, y1 - r, x1, y1, x1 - r, y1,
        x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
    )


# =====================================================================
# 1. WIN32 FRAMELESS HELPER (keeps taskbar icon, Alt-Tab, minimize, maximize)
# =====================================================================
class FramelessWindowController:
    """Manages frameless window dragging (top strip), Win32 taskbar presence,
    work-area maximize/restore, and minimize cleanly on Windows."""

    def __init__(self, root: tk.Misc) -> None:
        self.root = root
        self.is_maximized = False
        self._normal_geom = "1520x880+80+40"
        self._drag_origin: Optional[Tuple[int, int, int, int]] = None
        self._enabled = False

    def enable_frameless(self) -> None:
        if self._enabled:
            return
        self._enabled = True
        try:
            self.root.overrideredirect(True)
        except Exception:
            return
        if sys.platform.startswith("win"):
            self.root.after(20, self._apply_win32_appwindow)
            self.root.bind("<Map>", lambda _e: self.root.after(10, self._apply_win32_appwindow), add="+")

    def _get_hwnd(self) -> Optional[int]:
        if not sys.platform.startswith("win"):
            return None
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            return hwnd if hwnd else self.root.winfo_id()
        except Exception:
            return None

    def _apply_win32_appwindow(self) -> None:
        hwnd = self._get_hwnd()
        if not hwnd:
            return
        try:
            GWL_EXSTYLE = -20
            WS_EX_APPWINDOW = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            u32 = ctypes.windll.user32
            style = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            new_style = (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
            if new_style != style:
                u32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
                u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027)
        except Exception:
            pass

    def start_drag(self, event: Any) -> None:
        if self.is_maximized:
            return
        try:
            self._drag_origin = (
                int(event.x_root),
                int(event.y_root),
                int(self.root.winfo_x()),
                int(self.root.winfo_y()),
            )
        except Exception:
            self._drag_origin = None

    def on_drag(self, event: Any) -> None:
        if not self._drag_origin or self.is_maximized:
            return
        sx, sy, wx, wy = self._drag_origin
        nx = wx + (int(event.x_root) - sx)
        ny = wy + (int(event.y_root) - sy)
        try:
            self.root.geometry(f"+{nx}+{ny}")
        except Exception:
            pass

    def end_drag(self, _event: Any = None) -> None:
        self._drag_origin = None

    def minimize(self) -> None:
        if sys.platform.startswith("win"):
            hwnd = self._get_hwnd()
            if hwnd:
                try:
                    ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                    return
                except Exception:
                    pass
        try:
            self.root.iconify()
        except Exception:
            pass

    def toggle_maximize(self) -> bool:
        if self.is_maximized:
            self.is_maximized = False
            try:
                self.root.geometry(self._normal_geom)
            except Exception:
                pass
            return False
        try:
            self._normal_geom = self.root.geometry()
        except Exception:
            pass
        self.is_maximized = True
        wx, wy, ww, wh = 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if sys.platform.startswith("win"):
            try:
                class RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                rect = RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
                    wx, wy = rect.left, rect.top
                    ww, wh = rect.right - rect.left, rect.bottom - rect.top
            except Exception:
                pass
        try:
            self.root.geometry(f"{ww}x{wh}+{wx}+{wy}")
        except Exception:
            pass
        return True


# =====================================================================
# 2. CUSTOM 36px TITLEBAR CONTROLS (3 buttons 48x32, top=2, right margin=20)
# =====================================================================
class VaznTitlebarStrip(tk.Canvas):
    """Compact 36px draggable top strip with 3 custom 48x32 window controls."""

    HEIGHT = 36

    def __init__(
        self,
        master: Any,
        win_ctrl: FramelessWindowController,
        on_close: Callable[[], None],
    ) -> None:
        super().__init__(master, height=self.HEIGHT, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.win_ctrl = win_ctrl
        self.on_close = on_close
        self._cur_w = 0
        self._bg_ref: Optional[ImageTk.PhotoImage] = None
        self._hov: Optional[str] = None
        self._rects: Dict[str, Tuple[int, int, int, int]] = {}

        self.bind("<Configure>", lambda e: self.redraw(int(e.width or 0)))
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", lambda e: self.win_ctrl.end_drag(e))
        self.bind("<Double-Button-1>", self._on_dbl)

    def _hit(self, x: int, y: int) -> Optional[str]:
        for k, (x0, y0, x1, y1) in self._rects.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return k
        return None

    def _on_motion(self, e: Any) -> None:
        h = self._hit(e.x, e.y)
        if h != self._hov:
            self._hov = h
            self.configure(cursor="hand2" if h else "")
            self.redraw(self._cur_w)

    def _on_leave(self, _e: Any) -> None:
        if self._hov is not None:
            self._hov = None
            self.configure(cursor="")
            self.redraw(self._cur_w)

    def _on_press(self, e: Any) -> None:
        h = self._hit(e.x, e.y)
        if h == "min":
            self.win_ctrl.minimize()
        elif h == "max":
            self.win_ctrl.toggle_maximize()
            self.redraw(self._cur_w)
        elif h == "close":
            self.on_close()
        else:
            self.win_ctrl.start_drag(e)

    def _on_drag(self, e: Any) -> None:
        if self._hit(e.x, e.y) is None:
            self.win_ctrl.on_drag(e)

    def _on_dbl(self, e: Any) -> None:
        if self._hit(e.x, e.y) is None:
            self.win_ctrl.toggle_maximize()
            self.redraw(self._cur_w)

    def redraw(self, w: int = 0) -> None:
        w = int(w or self.winfo_width() or 0)
        if w < 180:
            return
        self._cur_w = w
        self.delete("all")

        self._bg_ref = ImageTk.PhotoImage(render_app_bg_slice(w, self.HEIGHT, y_offset=0, gaming_mode=False))
        self.create_image(0, 0, image=self._bg_ref, anchor="nw")

        x_close_r = w - 20
        r_close = (x_close_r - 48, 2, x_close_r, 34)
        r_max = (x_close_r - 96, 2, x_close_r - 48, 34)
        r_min = (x_close_r - 144, 2, x_close_r - 96, 34)
        self._rects = {"min": r_min, "max": r_max, "close": r_close}

        for key, (x0, y0, x1, y1) in self._rects.items():
            cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
            is_hov = self._hov == key
            if is_hov:
                fill_c = TOK_WIN_CLOSE_HOV if key == "close" else TOK_SURFACE_HOVER
                self.create_rectangle(x0, y0, x1, y1, fill=fill_c, outline="")
            gcol = "#FFFFFF" if (is_hov and key == "close") else TOK_WIN_GLYPH
            if key == "min":
                self.create_line(cx - 5, cy, cx + 5, cy, fill=gcol, width=1.2)
            elif key == "max":
                if self.win_ctrl.is_maximized:
                    self.create_rectangle(cx - 5, cy - 3, cx + 3, cy + 5, outline=gcol, width=1.2)
                    self.create_line(cx - 3, cy - 5, cx + 5, cy - 5, fill=gcol, width=1.2)
                    self.create_line(cx + 5, cy - 5, cx + 5, cy + 3, fill=gcol, width=1.2)
                else:
                    self.create_rectangle(cx - 5, cy - 5, cx + 5, cy + 5, outline=gcol, width=1.2)
            elif key == "close":
                self.create_line(cx - 5, cy - 5, cx + 5, cy + 5, fill=gcol, width=1.2)
                self.create_line(cx + 5, cy - 5, cx - 5, cy + 5, fill=gcol, width=1.2)


# =====================================================================
# 3. FIXED SIDEBAR (300px, responsive 84px < 1100px, 6 clean nav routes, NO Gaming Mode)
# =====================================================================
class VaznSidebar(tk.Canvas):
    """Full-height Canvas Sidebar: Logo + 6 routes (Home, Live, Categorie, Top Matches, Preferiti, Statistiche)."""

    NAV_ITEMS: Tuple[Tuple[str, str, str], ...] = (
        ("home", "Home", "house-fill"),
        ("live", "Live", "broadcast"),
        ("categories", "Categorie", "squares-four-fill"),
        ("events", "Top Matches", "trophy-fill"),
        ("favorites", "Preferiti", "heart-fill"),
        ("stats", "Statistiche", "chart-bar-fill"),
    )

    def __init__(
        self,
        master: Any,
        on_navigate: Callable[[str], None],
        win_ctrl: Optional[FramelessWindowController] = None,
    ) -> None:
        super().__init__(master, width=300, bg=TOK_BG_SIDEBAR, bd=0, highlightthickness=0)
        self.on_navigate = on_navigate
        self.win_ctrl = win_ctrl
        self.active_route = "home"
        self.compact_mode = False

        self._cur_w = 300
        self._cur_h = 880
        self._hov_key: Optional[str] = None
        self._hit_rects: List[Tuple[str, Tuple[int, int, int, int]]] = []
        self._bg_ref: Optional[ImageTk.PhotoImage] = None
        self._active_pill_ref: Optional[ImageTk.PhotoImage] = None

        ic_pil = load_logo_icon_pil(54)
        wm_pil = load_logo_wordmark_pil(74)
        ic_sm_pil = load_logo_icon_pil(42)
        self._logo_icon_ref = ImageTk.PhotoImage(ic_pil) if ic_pil else None
        self._logo_word_ref = ImageTk.PhotoImage(wm_pil) if wm_pil else None
        self._logo_icon_sm_ref = ImageTk.PhotoImage(ic_sm_pil) if ic_sm_pil else None

        self.bind("<Configure>", lambda e: self.redraw(int(e.width or 0), int(e.height or 0)))
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", lambda e: self.win_ctrl.end_drag(e) if self.win_ctrl else None)

    def set_active_route(self, route: str) -> None:
        if route != self.active_route:
            self.active_route = route
            self.redraw(self._cur_w, self._cur_h)

    def set_compact_mode(self, compact: bool) -> None:
        val = bool(compact)
        if val != self.compact_mode:
            self.compact_mode = val
            new_w = 84 if val else 300
            self.configure(width=new_w)
            self.redraw(new_w, self._cur_h)

    def _hit(self, x: int, y: int) -> Optional[str]:
        for key, (x0, y0, x1, y1) in self._hit_rects:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return key
        return None

    def _on_motion(self, e: Any) -> None:
        hk = self._hit(e.x, e.y)
        if hk != self._hov_key:
            self._hov_key = hk
            self.configure(cursor="hand2" if hk else "")
            self.redraw(self._cur_w, self._cur_h)

    def _on_leave(self, _e: Any) -> None:
        if self._hov_key is not None:
            self._hov_key = None
            self.configure(cursor="")
            self.redraw(self._cur_w, self._cur_h)

    def _on_click(self, e: Any) -> None:
        hk = self._hit(e.x, e.y)
        if hk == "logo":
            self.on_navigate("home")
        elif hk and hk.startswith("nav:"):
            self.on_navigate(hk.split(":", 1)[1])
        elif e.y <= 40 and self.win_ctrl is not None:
            self.win_ctrl.start_drag(e)

    def _on_drag(self, e: Any) -> None:
        if self.win_ctrl is not None and self._hit(e.x, e.y) is None:
            self.win_ctrl.on_drag(e)

    def redraw(self, w: int = 0, h: int = 0) -> None:
        w = int(w or self.winfo_width() or (84 if self.compact_mode else 300))
        h = int(h or self.winfo_height() or 880)
        if w < 60 or h < 200:
            return
        self._cur_w, self._cur_h = w, h
        self.delete("all")
        self._hit_rects = []

        # 1. Gradient background + bottom-left purple radial glow + 1px right stroke (cached by size)
        if getattr(self, "_bg_cache_size", None) != (w, h) or self._bg_ref is None:
            self._bg_cache_size = (w, h)
            self._bg_ref = ImageTk.PhotoImage(render_sidebar_bg(w, h, gaming_mode=False))
        self.create_image(0, 0, image=self._bg_ref, anchor="nw")

        nav_top = 132
        item_h = 54
        step = 60

        if self.compact_mode:
            if self._logo_icon_sm_ref is not None:
                self.create_image(w // 2, 62, image=self._logo_icon_sm_ref, anchor="center")
                self._hit_rects.append(("logo", (14, 34, w - 14, 90)))
            for idx, (route, _lbl, ico_name) in enumerate(self.NAV_ITEMS):
                y0 = nav_top + idx * step
                y1 = y0 + item_h
                x0, x1 = 14, w - 14
                act = self.active_route == route
                hov = self._hov_key == f"nav:{route}"
                if act:
                    self._active_pill_ref = ImageTk.PhotoImage(render_gradient_box(x1 - x0, item_h, radius=R_LG))
                    self.create_image(x0, y0, image=self._active_pill_ref, anchor="nw")
                elif hov:
                    self.create_polygon(*_rrect_pts(x0, y0, x1, y1, R_LG), smooth=True, splinesteps=18, fill=TOK_SURFACE_HOVER, outline="")
                ic_ph = get_ui_icon_tk(ico_name, "#FFFFFF" if act else TOK_ICON_INACTIVE, 24)
                if ic_ph is not None:
                    setattr(self, f"_nav_ic_{route}", ic_ph)
                    self.create_image(w // 2, y0 + item_h // 2, image=ic_ph, anchor="center")
                self._hit_rects.append((f"nav:{route}", (x0, y0, x1, y1)))
            return

        # 2. Branding logo
        if self._logo_icon_ref is not None:
            self.create_image(36, 62, image=self._logo_icon_ref, anchor="w")
        if self._logo_word_ref is not None:
            self.create_image(110, 62, image=self._logo_word_ref, anchor="w")
        self._hit_rects.append(("logo", (28, 34, 210, 92)))

        # 3. Navigation: 6 items (Home, Live, Categorie, Top Matches, Preferiti, Statistiche)
        for idx, (route, lbl, ico_name) in enumerate(self.NAV_ITEMS):
            x0, x1 = 28, 272
            y0 = nav_top + idx * step
            y1 = y0 + item_h
            act = self.active_route == route
            hov = self._hov_key == f"nav:{route}"
            if act:
                self.create_polygon(*_rrect_pts(x0 + 4, y0 + 5, x1 - 4, y1 + 5, R_LG), smooth=True, splinesteps=18, fill="#1E1148", outline="")
                self._active_pill_ref = ImageTk.PhotoImage(render_gradient_box(x1 - x0, item_h, radius=R_LG))
                self.create_image(x0, y0, image=self._active_pill_ref, anchor="nw")
            elif hov:
                self.create_polygon(*_rrect_pts(x0, y0, x1, y1, R_LG), smooth=True, splinesteps=18, fill=TOK_SURFACE_HOVER, outline="")

            ic_ph = get_ui_icon_tk(ico_name, "#FFFFFF" if act else TOK_ICON_INACTIVE, 26)
            if ic_ph is not None:
                setattr(self, f"_nav_ic_{route}", ic_ph)
                self.create_image(x0 + 18 + 13, y0 + item_h // 2, image=ic_ph, anchor="center")
            self.create_text(
                x0 + 18 + 26 + 24,
                y0 + item_h // 2,
                text=lbl,
                font=px_font(16, "bold" if act else "normal"),
                fill=TOK_TEXT_0 if act else TOK_TEXT_1,
                anchor="w",
            )
            self._hit_rects.append((f"nav:{route}", (x0, y0, x1, y1)))


# =====================================================================
# 4. TOP BAR (height=48: Search Pill 770x48 r=24 + 4 Circular 48x48 Buttons)
# =====================================================================
class VaznTopBar(tk.Canvas):
    """Compact 48px Canvas Top bar with seamless top-right purple glow behind search pill + 4 circular 48x48 buttons."""

    HEIGHT = 48
    _PLACEHOLDER = "Cerca squadre, campionati, nazioni, tornei o sport..."

    def __init__(
        self,
        master: Any,
        search_var: tk.StringVar,
        on_search_typed: Callable[[], None],
        on_search_enter: Callable[[], None],
        on_clear_search: Callable[[], None],
        on_toggle_theme: Callable[[], None],
        on_refresh: Callable[[], None],
        on_favorites: Callable[[], None],
        on_settings: Callable[[], None],
    ) -> None:
        super().__init__(master, bg=TOK_BG_APP, height=self.HEIGHT, bd=0, highlightthickness=0)
        self.search_var = search_var
        self.on_search_typed = on_search_typed
        self.on_search_enter = on_search_enter
        self.on_clear_search = on_clear_search
        self._syncing = False
        self._focused = False
        self._placeholder_active = True
        self._cur_w = 0
        self._bg_ref: Optional[ImageTk.PhotoImage] = None
        self._hov_key: Optional[str] = None
        self._btn_rects: Dict[str, Tuple[int, int, int, int]] = {}
        self._clear_rect: Optional[Tuple[int, int, int, int]] = None
        self._search_rect: Tuple[int, int, int, int] = (36, 0, 806, self.HEIGHT)

        self._btn_cmds: Dict[str, Callable[[], None]] = {
            "sun": on_toggle_theme,
            "arrow-clockwise": on_refresh,
            "star": on_favorites,
            "gear-six": on_settings,
        }
        self._btn_icons = {k: get_ui_icon_tk(k, "#FFFFFF", 21) for k in self._btn_cmds}
        self._mg_icon = get_ui_icon_tk("magnifying-glass", "#CFCBEA", 20)
        self._x_icon = get_ui_icon_tk("x-close", TOK_TEXT_3, 13)

        self.search_entry = tk.Entry(
            self,
            bg=TOK_SURFACE,
            fg=TOK_TEXT_4,
            insertbackground=TOK_TEXT_0,
            selectbackground=TOK_PRIMARY,
            selectforeground="#FFFFFF",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=px_font(14, "normal"),
        )
        self.search_entry.insert(0, self._PLACEHOLDER)
        self._entry_win_id = self.create_window(104, self.HEIGHT // 2, window=self.search_entry, anchor="w", width=650, height=30)

        def _get_real_text() -> str:
            if self._placeholder_active:
                return ""
            try:
                return self.search_entry.get()
            except Exception:
                return ""

        def _show_placeholder() -> None:
            self._placeholder_active = True
            try:
                self.search_entry.delete(0, "end")
                self.search_entry.insert(0, self._PLACEHOLDER)
                self.search_entry.configure(fg=TOK_TEXT_4)
            except Exception:
                pass

        def _hide_placeholder() -> None:
            if self._placeholder_active:
                self._placeholder_active = False
                try:
                    self.search_entry.delete(0, "end")
                    self.search_entry.configure(fg=TOK_TEXT_0)
                except Exception:
                    pass

        def _on_focus_in(_e=None) -> None:
            self._focused = True
            _hide_placeholder()
            self.redraw(self._cur_w)

        def _on_focus_out(_e=None) -> None:
            self._focused = False
            if not _get_real_text():
                _show_placeholder()
            self.redraw(self._cur_w)

        def _on_typed(_e=None) -> None:
            if self._syncing or self._placeholder_active:
                return
            cur = _get_real_text()
            if cur != self.search_var.get():
                self._syncing = True
                try:
                    self.search_var.set(cur)
                finally:
                    self._syncing = False
                self.redraw(self._cur_w)
                self.on_search_typed()
            else:
                self.redraw(self._cur_w)

        def _on_var_changed(*_args) -> None:
            if self._syncing:
                return
            want = self.search_var.get()
            self._syncing = True
            try:
                if want:
                    self._placeholder_active = False
                    self.search_entry.configure(fg=TOK_TEXT_0)
                    if self.search_entry.get() != want:
                        self.search_entry.delete(0, "end")
                        self.search_entry.insert(0, want)
                else:
                    if self._focused:
                        self._placeholder_active = False
                        self.search_entry.delete(0, "end")
                        self.search_entry.configure(fg=TOK_TEXT_0)
                    else:
                        _show_placeholder()
            except Exception:
                pass
            finally:
                self._syncing = False
            self.redraw(self._cur_w)

        self.search_entry.bind("<FocusIn>", _on_focus_in)
        self.search_entry.bind("<FocusOut>", _on_focus_out)
        self.search_entry.bind("<KeyRelease>", _on_typed)
        self.search_entry.bind("<Return>", lambda _e: (_on_typed(), self.on_search_enter()))
        self.search_entry.bind("<<Paste>>", lambda _e: self.after(10, _on_typed))
        self.search_var.trace_add("write", _on_var_changed)

        self.bind("<Configure>", lambda e: self.redraw(int(e.width or 0)))
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _hit(self, x: int, y: int) -> Optional[str]:
        if self._clear_rect is not None:
            x0, y0, x1, y1 = self._clear_rect
            if x0 <= x <= x1 and y0 <= y <= y1:
                return "clear"
        for k, (x0, y0, x1, y1) in self._btn_rects.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return k
        sx0, sy0, sx1, sy1 = self._search_rect
        if sx0 <= x <= sx1 and sy0 <= y <= sy1:
            return "search"
        return None

    def _on_motion(self, e: Any) -> None:
        h = self._hit(e.x, e.y)
        if h != self._hov_key:
            self._hov_key = h
            if h == "search":
                self.configure(cursor="xterm")
            elif h is not None:
                self.configure(cursor="hand2")
            else:
                self.configure(cursor="")
            self.redraw(self._cur_w)

    def _on_leave(self, _e: Any) -> None:
        if self._hov_key is not None:
            self._hov_key = None
            self.configure(cursor="")
            self.redraw(self._cur_w)

    def _on_click(self, e: Any) -> None:
        h = self._hit(e.x, e.y)
        if h == "clear":
            self.on_clear_search()
        elif h == "search":
            self.search_entry.focus_set()
        elif h in self._btn_cmds:
            self._btn_cmds[h]()

    def redraw(self, w: int = 0) -> None:
        w = int(w or self.winfo_width() or 0)
        if w < 300:
            return
        self._cur_w = w
        h = self.HEIGHT
        mid_y = h // 2
        self.delete("bg_layer")
        self.delete("ui_layer")

        self._bg_ref = ImageTk.PhotoImage(render_app_bg_slice(w, h, y_offset=VaznTitlebarStrip.HEIGHT, gaming_mode=False))
        self.create_image(0, 0, image=self._bg_ref, anchor="nw", tags="bg_layer")

        # Search pill (h=48, r=24, width up to 770)
        sw = max(240, min(770, w - 350))
        sx0, sy0, sx1, sy1 = 36, 1, 36 + sw, h - 1
        self._search_rect = (sx0, sy0, sx1, sy1)
        s_outline = TOK_ACCENT_SOFT if self._focused else TOK_STROKE
        s_ow = 2 if self._focused else 1
        self.create_polygon(*_rrect_pts(sx0, sy0, sx1, sy1, 23), smooth=True, splinesteps=24, fill=TOK_SURFACE, outline=s_outline, width=s_ow, tags="ui_layer")

        if self._mg_icon is not None:
            self.create_image(36 + 24 + 10, mid_y, image=self._mg_icon, anchor="center", tags="ui_layer")

        has_text = bool(self.search_var.get())
        right_pad = 40 if has_text else 20
        ew = max(100, (sx1 - right_pad) - 104)
        self.coords(self._entry_win_id, 104, mid_y)
        self.itemconfigure(self._entry_win_id, width=ew)
        self.tag_raise(self._entry_win_id)

        if has_text and self._x_icon is not None:
            cx = sx1 - 22
            self._clear_rect = (cx - 13, mid_y - 13, cx + 13, mid_y + 13)
            if self._hov_key == "clear":
                self.create_oval(cx - 11, mid_y - 11, cx + 11, mid_y + 11, fill=TOK_SURFACE_HOVER, outline="", tags="ui_layer")
            self.create_image(cx, mid_y, image=self._x_icon, anchor="center", tags="ui_layer")
        else:
            self._clear_rect = None

        # 4 circular 48x48 buttons, gap=18, right edge at w - 36
        order = ("sun", "arrow-clockwise", "star", "gear-six")
        self._btn_rects = {}
        bsz = 48
        gap = 18
        right_edge = w - 36
        start_x = right_edge - (4 * bsz + 3 * gap)
        for idx, key in enumerate(order):
            bx0 = start_x + idx * (bsz + gap)
            bx1 = bx0 + bsz
            self._btn_rects[key] = (bx0, 0, bx1, h)
            fill_c = TOK_SURFACE_HOVER if self._hov_key == key else TOK_SURFACE
            self.create_oval(bx0 + 1, 1, bx1 - 1, h - 1, fill=fill_c, outline=TOK_STROKE, width=1, tags="ui_layer")
            ic = self._btn_icons.get(key)
            if ic is not None:
                self.create_image(bx0 + bsz // 2, mid_y, image=ic, anchor="center", tags="ui_layer")


# =====================================================================
# 5. PURE SPORT CATEGORIES HUB (every single sport has its own crisp PNG!)
# =====================================================================
class VaznCategoriesHub(tk.Frame):
    """Clean Sport Categories grid — every sport uses its dedicated PNG from assets/sports/."""

    def __init__(
        self,
        master: Any,
        sports_list: List[Tuple[int, str, str]],
        on_select_sport: Callable[[int], None],
    ) -> None:
        super().__init__(master, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.sports_list = sports_list
        self.on_select_sport = on_select_sport
        self._count_lbls: Dict[int, tk.Label] = {}

        hdr = tk.Frame(self, bg=TOK_BG_APP, height=52)
        hdr.pack(fill="x", padx=36, pady=(16, 10))
        hdr.pack_propagate(False)

        bar = tk.Canvas(hdr, width=5, height=30, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        bar.pack(side="left", padx=(0, 14), pady=11)
        self._cat_bar_ref = ImageTk.PhotoImage(render_vertical_accent_bar(5, 30, 3))
        bar.create_image(0, 0, image=self._cat_bar_ref, anchor="nw")

        tk.Label(hdr, text="Categorie", font=px_font(22, "bold"), fg=TOK_TEXT_0, bg=TOK_BG_APP).pack(side="left")

        self.sports_scroll = ctk.CTkScrollableFrame(self, fg_color=TOK_BG_APP, corner_radius=0)
        self.sports_scroll.pack(fill="both", expand=True, padx=28, pady=(0, 14))
        self._build_sports_grid()

    def _build_sports_grid(self) -> None:
        grid = tk.Frame(self.sports_scroll, bg=TOK_BG_APP)
        grid.pack(fill="x", padx=8, pady=4)
        cols = 4
        for i in range(cols):
            grid.grid_columnconfigure(i, weight=1, uniform="catgrid")

        for idx, (sid, sname, _legacy) in enumerate(self.sports_list):
            disp_name = "Altri Sport" if sid == 90 else sname
            card = ctk.CTkFrame(
                grid, fg_color=TOK_SURFACE, border_width=1, border_color=TOK_STROKE, corner_radius=R_XL, height=92
            )
            card.grid(row=idx // cols, column=idx % cols, sticky="ew", padx=8, pady=7)
            card.pack_propagate(False)

            ph = get_sport_png_tk(sid, 36)
            il = tk.Label(card, image=ph, bg=TOK_SURFACE, cursor="hand2")
            il._ref = ph
            il.pack(side="left", padx=(20, 16))

            mid = tk.Frame(card, bg=TOK_SURFACE, cursor="hand2")
            mid.pack(side="left", fill="both", expand=True, pady=18)
            nl = tk.Label(mid, text=disp_name, font=px_font(15, "bold"), fg=TOK_TEXT_0, bg=TOK_SURFACE, anchor="w", cursor="hand2")
            nl.pack(fill="x")
            cl = tk.Label(mid, text="0 eventi", font=px_font(12, "normal"), fg=TOK_TEXT_3, bg=TOK_SURFACE, anchor="w", cursor="hand2")
            cl.pack(fill="x", pady=(3, 0))
            self._count_lbls[sid] = cl

            ch_ph = get_ui_icon_tk("caret-right", "#CFCBEA", 16)
            chl = tk.Label(card, image=ch_ph, bg=TOK_SURFACE, cursor="hand2")
            chl._ref = ch_ph
            chl.pack(side="right", padx=(0, 18))

            def _enter(_e, c=card, ws=(il, mid, nl, cl, chl)):
                c.configure(fg_color=TOK_SURFACE_HOVER, border_color=TOK_ACCENT_SOFT)
                for w in ws:
                    w.configure(bg=TOK_SURFACE_HOVER)

            def _leave(_e, c=card, ws=(il, mid, nl, cl, chl)):
                c.configure(fg_color=TOK_SURFACE, border_color=TOK_STROKE)
                for w in ws:
                    w.configure(bg=TOK_SURFACE)

            for w in (card, il, mid, nl, cl, chl):
                w.bind("<Enter>", _enter)
                w.bind("<Leave>", _leave)
                w.bind("<Button-1>", lambda _e, s=sid: self.on_select_sport(s))

    def update_counts(self, all_catalog: List[Dict[str, Any]]) -> None:
        counts: Dict[int, int] = {}
        other = 0
        for m in (all_catalog or []):
            if m.get("is_finished"):
                continue
            st = int(m.get("sport_type") or 0)
            counts[st] = counts.get(st, 0) + 1
            if st not in (1, 2, 3):
                other += 1
        counts[0] = sum(counts.values())
        counts[90] = other
        for sid, lbl in self._count_lbls.items():
            if lbl.winfo_exists():
                n = counts.get(sid, 0)
                lbl.configure(text=f"{n} eventi")


# =====================================================================
# 6. MINIMAL HERO-SHADED STARTUP LOADING SPLASH
# =====================================================================
class VaznStartupSplash(tk.Frame):
    """Minimal full-window startup loading screen matching #07051A theme + Hero purple waves.

    Covers the window immediately at startup and dismisses cleanly once Home has rendered
    'Eventi in arrivo', 'Da non perdere!', and sport counts.
    """

    def __init__(
        self,
        master: Any,
        win_ctrl: Optional[FramelessWindowController] = None,
        on_close: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self._win_ctrl = win_ctrl
        self._on_close = on_close
        self._dismissed = False
        self._anim_after_id: Optional[str] = None
        self._anim_phase: float = 0.0
        self._status_text: str = "Caricamento eventi..."
        self._last_size: Tuple[int, int] = (0, 0)
        self._bg_ref: Optional[ImageTk.PhotoImage] = None
        self._ico_ref: Optional[ImageTk.PhotoImage] = None
        self._wm_ref: Optional[ImageTk.PhotoImage] = None
        self._bar_track_id: Optional[int] = None
        self._bar_fill_id: Optional[int] = None
        self._status_id: Optional[int] = None
        self._hov_btn: Optional[str] = None
        self._btn_rects: Dict[str, Tuple[int, int, int, int]] = {}

        self._cnv = tk.Canvas(self, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self._cnv.pack(fill="both", expand=True)
        self._cnv.bind("<Configure>", self._on_configure)
        self._cnv.bind("<Motion>", self._on_motion)
        self._cnv.bind("<Leave>", self._on_leave)
        self._cnv.bind("<ButtonPress-1>", self._on_press)
        self._cnv.bind("<B1-Motion>", self._on_drag)

        ico_pil = load_logo_icon_pil(64)
        wm_pil = load_logo_wordmark_pil(112)
        if ico_pil is not None:
            self._ico_ref = ImageTk.PhotoImage(ico_pil)
        if wm_pil is not None:
            self._wm_ref = ImageTk.PhotoImage(wm_pil)

        self._tick_anim()

    def set_status(self, text: str) -> None:
        self._status_text = str(text or "")
        if self._dismissed or not self._cnv.winfo_exists():
            return
        if self._status_id is not None:
            try:
                self._cnv.itemconfigure(self._status_id, text=self._status_text)
            except Exception:
                pass

    def _on_configure(self, event=None) -> None:
        if self._dismissed:
            return
        w = int(getattr(event, "width", 0) or self._cnv.winfo_width() or 0)
        h = int(getattr(event, "height", 0) or self._cnv.winfo_height() or 0)
        if w < 200 or h < 160 or (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        self._redraw(w, h)

    def _redraw(self, w: int, h: int) -> None:
        if self._dismissed or not self._cnv.winfo_exists():
            return
        cnv = self._cnv
        cnv.delete("all")
        self._bg_ref = ImageTk.PhotoImage(render_startup_splash_bg(w, h))
        cnv.create_image(0, 0, image=self._bg_ref, anchor="nw")

        # Minimal top-right window controls (minimize & close) so user stays in control
        self._btn_rects = {
            "min": (w - 116, 4, w - 68, 40),
            "close": (w - 68, 4, w - 20, 40),
        }
        self._draw_win_controls()

        cx = w // 2
        cy = h // 2 - 14

        # Centered VAZN brand lockup (icon + wordmark)
        if self._ico_ref is not None and self._wm_ref is not None:
            iw = self._ico_ref.width()
            ww = self._wm_ref.width()
            gap = 18
            total_w = iw + gap + ww
            x0 = cx - total_w // 2
            cnv.create_image(x0 + iw // 2, cy - 26, image=self._ico_ref, anchor="center")
            cnv.create_image(x0 + iw + gap + ww // 2, cy - 26, image=self._wm_ref, anchor="center")
        else:
            cnv.create_text(cx, cy - 26, text="VAZN", font=px_font(38, "bold"), fill=TOK_TEXT_0, anchor="center")

        # Slim indeterminate loading bar (236 x 4 px)
        bar_w, bar_h = 236, 4
        bx0 = cx - bar_w // 2
        by0 = cy + 28
        self._bar_geom = (bx0, by0, bar_w, bar_h)
        self._bar_track_id = cnv.create_polygon(
            *_rrect_pts(bx0, by0, bx0 + bar_w, by0 + bar_h, 2),
            smooth=True,
            splinesteps=12,
            fill="#1B1638",
            outline="",
        )
        self._bar_fill_id = cnv.create_polygon(
            *_rrect_pts(bx0, by0, bx0 + 68, by0 + bar_h, 2),
            smooth=True,
            splinesteps=12,
            fill="#8B5CF6",
            outline="",
        )

        # Ultra-minimal subtle status label
        self._status_id = cnv.create_text(
            cx,
            by0 + 24,
            text=self._status_text,
            font=px_font(13, "normal"),
            fill=TOK_TEXT_3,
            anchor="center",
        )
        self._update_bar_position()

    def _draw_win_controls(self) -> None:
        cnv = self._cnv
        cnv.delete("splash_wctrl")
        for key, (x0, y0, x1, y1) in self._btn_rects.items():
            hov = (self._hov_btn == key)
            if hov:
                bg = TOK_WIN_CLOSE_HOV if key == "close" else "#231E3E"
                cnv.create_rectangle(x0, y0, x1, y1, fill=bg, outline="", tags="splash_wctrl")
            cx = (x0 + x1) // 2
            cy = (y0 + y1) // 2
            fg = "#FFFFFF" if (hov and key == "close") else TOK_WIN_GLYPH
            if key == "min":
                cnv.create_line(cx - 5, cy, cx + 5, cy, fill=fg, width=1.2, tags="splash_wctrl")
            elif key == "close":
                cnv.create_line(cx - 5, cy - 5, cx + 5, cy + 5, fill=fg, width=1.2, tags="splash_wctrl")
                cnv.create_line(cx + 5, cy - 5, cx - 5, cy + 5, fill=fg, width=1.2, tags="splash_wctrl")

    def _hit_btn(self, x: int, y: int) -> Optional[str]:
        for k, (x0, y0, x1, y1) in self._btn_rects.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return k
        return None

    def _on_motion(self, event) -> None:
        if self._dismissed:
            return
        k = self._hit_btn(event.x, event.y)
        if k != self._hov_btn:
            self._hov_btn = k
            self._draw_win_controls()

    def _on_leave(self, _event) -> None:
        if self._dismissed:
            return
        if self._hov_btn is not None:
            self._hov_btn = None
            self._draw_win_controls()

    def _on_press(self, event) -> None:
        if self._dismissed:
            return
        k = self._hit_btn(event.x, event.y)
        if k == "close":
            if callable(self._on_close):
                self._on_close()
            return
        if k == "min":
            if self._win_ctrl is not None:
                self._win_ctrl.minimize()
            return
        if event.y <= 56 and self._win_ctrl is not None:
            self._win_ctrl.start_drag(event)

    def _on_drag(self, event) -> None:
        if self._dismissed or self._win_ctrl is None:
            return
        if event.y <= 90:
            self._win_ctrl.do_drag(event)

    def _update_bar_position(self) -> None:
        if self._dismissed or self._bar_fill_id is None or not hasattr(self, "_bar_geom"):
            return
        import math
        bx0, by0, bar_w, bar_h = self._bar_geom
        # Smooth sinusoidal sweep back-and-forth across the track
        t = 0.5 - 0.5 * math.cos(self._anim_phase)
        seg_w = 78
        sx0 = bx0 + int(round((bar_w - seg_w) * t))
        sx1 = sx0 + seg_w
        try:
            self._cnv.coords(self._bar_fill_id, *_rrect_pts(sx0, by0, sx1, by0 + bar_h, 2))
        except Exception:
            pass

    def _tick_anim(self) -> None:
        if self._dismissed or not self.winfo_exists():
            return
        self._anim_phase = (self._anim_phase + 0.14) % 6.2831853
        self._update_bar_position()
        self._anim_after_id = self.after(32, self._tick_anim)

    def dismiss(self) -> None:
        if self._dismissed:
            return
        self._dismissed = True
        if self._anim_after_id is not None:
            try:
                self.after_cancel(self._anim_after_id)
            except Exception:
                pass
            self._anim_after_id = None
        try:
            self.place_forget()
            self.destroy()
        except Exception:
            pass
