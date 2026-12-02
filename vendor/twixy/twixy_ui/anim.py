"""Motore ad alta frequenza (target ~180Hz via DWM Layered GPU) per menu, drawer e modali Twixy."""

import atexit
import contextlib
import math
import re
import sys
import time

ANIM_FRAME_MS = 4
_HIGHRES_TIMER_ACTIVE = False
_SWP_POS_FLAGS = 0x0001 | 0x0004 | 0x0010  # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000


def _init_win32_ctypes_signatures():
    """Configura argtypes/restype 64-bit per tutte le chiamate user32/gdi32 ed evitare troncamenti HWND/HRGN."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        import ctypes.wintypes as wt

        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        u32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u32.SetWindowPos.restype = wt.BOOL
        u32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, ctypes.c_ubyte, wt.DWORD]
        u32.SetLayeredWindowAttributes.restype = wt.BOOL
        u32.SetWindowRgn.argtypes = [wt.HWND, wt.HRGN, wt.BOOL]
        u32.SetWindowRgn.restype = ctypes.c_int
        u32.RedrawWindow.argtypes = [wt.HWND, ctypes.c_void_p, wt.HRGN, ctypes.c_uint]
        u32.RedrawWindow.restype = wt.BOOL
        u32.SendMessageW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
        u32.SendMessageW.restype = ctypes.c_ssize_t
        g32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        g32.CreateRectRgn.restype = wt.HRGN
        g32.DeleteObject.argtypes = [wt.HGDIOBJ]
        g32.DeleteObject.restype = wt.BOOL
    except Exception:
        pass


_init_win32_ctypes_signatures()


def ensure_high_res_timer():
    """Abilita risoluzione timer Windows a 1ms (timeBeginPeriod) per animazioni 180Hz."""
    global _HIGHRES_TIMER_ACTIVE
    if _HIGHRES_TIMER_ACTIVE or not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        winmm = ctypes.windll.winmm
        if winmm.timeBeginPeriod(1) == 0:
            _HIGHRES_TIMER_ACTIVE = True

            def _cleanup():
                global _HIGHRES_TIMER_ACTIVE
                if _HIGHRES_TIMER_ACTIVE:
                    _HIGHRES_TIMER_ACTIVE = False
                    try:
                        winmm.timeEndPeriod(1)
                    except Exception:
                        pass

            atexit.register(_cleanup)
    except Exception:
        pass


def ease_out_cubic(t):
    t = max(0.0, min(1.0, float(t)))
    u = 1.0 - t
    return 1.0 - u * u * u


def ease_out_quart(t):
    t = max(0.0, min(1.0, float(t)))
    u = 1.0 - t
    return 1.0 - u * u * u * u


def ease_in_cubic(t):
    t = max(0.0, min(1.0, float(t)))
    return t * t * t


def ease_out_back(t, overshoot=1.45):
    t = max(0.0, min(1.0, float(t)))
    u = t - 1.0
    return 1.0 + (overshoot + 1.0) * (u * u * u) + overshoot * (u * u)


def cancel_widget_anim(widget):
    if widget is None:
        return
    try:
        seq = int(getattr(widget, "_twixy_anim_seq", 0) or 0) + 1
        widget._twixy_anim_seq = seq
    except Exception:
        pass
    job = getattr(widget, "_twixy_anim_job", None)
    if job is not None:
        try:
            widget.after_cancel(job)
        except Exception:
            pass
        try:
            widget._twixy_anim_job = None
        except Exception:
            pass
    ghost = getattr(widget, "_twixy_ghost_win", None)
    if ghost is not None:
        try:
            widget._twixy_ghost_win = None
            if ghost.winfo_exists():
                ghost.destroy()
        except Exception:
            pass


def _parse_toplevel_xy(win):
    try:
        geom = str(win.geometry() or "")
        m = re.search(r"\+(-?\d+)\+(-?\d+)$", geom)
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    try:
        return int(win.winfo_x() or 0), int(win.winfo_y() or 0)
    except Exception:
        return 0, 0


def settle_layout(widget):
    """Forza il calcolo completo del layout (incluse CTkScrollableFrame interne) prima del redraw."""
    if widget is None:
        return
    try:
        if not widget.winfo_exists():
            return
    except Exception:
        return
    try:
        widget.update_idletasks()
    except Exception:
        pass
    synced = False
    stack = [widget]
    visited = set()
    while stack:
        cur = stack.pop()
        cid = id(cur)
        if cid in visited:
            continue
        visited.add(cid)
        try:
            pc = getattr(cur, "_parent_canvas", None)
            wid = getattr(cur, "_create_window_id", None)
            if pc is not None and wid is not None and pc.winfo_exists():
                ori = getattr(cur, "_orientation", "vertical")
                if ori == "horizontal":
                    ch = int(pc.winfo_height() or 0)
                    if ch > 20:
                        pc.itemconfigure(wid, height=ch)
                        synced = True
                else:
                    cw = int(pc.winfo_width() or 0)
                    if cw > 20:
                        pc.itemconfigure(wid, width=cw)
                        synced = True
        except Exception:
            pass
        try:
            for ch_w in cur.winfo_children():
                stack.append(ch_w)
        except Exception:
            pass
    if synced:
        try:
            if widget.winfo_exists():
                widget.update_idletasks()
        except Exception:
            pass


@contextlib.contextmanager
def prehide_new_toplevels():
    """Nasconde subito (withdraw + alpha=0) qualsiasi nuovo Toplevel prima che CTkToplevel lo mappi."""
    import tkinter as _tk
    import customtkinter as _ctk

    orig_tk_init = _tk.Toplevel.__init__
    orig_ctk_init = _ctk.CTkToplevel.__init__

    def _hide_early(win):
        try:
            win.withdraw()
        except Exception:
            pass
        try:
            win.attributes("-alpha", 0.0)
        except Exception:
            pass

    def _wrapped_tk_init(self_w, *args, **kwargs):
        orig_tk_init(self_w, *args, **kwargs)
        _hide_early(self_w)

    def _wrapped_ctk_init(self_w, *args, **kwargs):
        # Evita che _windows_set_titlebar_color scheduli deiconify dopo 5ms se non serve
        orig_ctk_init(self_w, *args, **kwargs)
        _hide_early(self_w)

    _tk.Toplevel.__init__ = _wrapped_tk_init
    _ctk.CTkToplevel.__init__ = _wrapped_ctk_init
    try:
        yield
    finally:
        _tk.Toplevel.__init__ = orig_tk_init
        _ctk.CTkToplevel.__init__ = orig_ctk_init


def _win_toplevel_hwnd(win):
    """Restituisce l'HWND Win32 esterno reale di un Toplevel/CTkToplevel."""
    if not sys.platform.startswith("win"):
        return 0
    try:
        import ctypes
        wid = int(win.winfo_id() or 0)
        if not wid:
            return 0
        # Per overrideredirect winfo_id può essere già l'HWND top-level, altrimenti GetParent dà il frame esterno
        u32 = ctypes.windll.user32
        parent = int(u32.GetParent(wid) or 0)
        return parent if (parent and (u32.GetWindowLongW(wid, -16) & 0x40000000)) else wid
    except Exception:
        return 0


def ensure_window_not_topmost(win, force=False):
    """Rimuove definitivamente WS_EX_TOPMOST (sia lato Tk che Win32 HWND_NOTOPMOST) così le altre app
    cliccate dalla Taskbar si aprono sempre SOPRA Twixy."""
    if win is None:
        return
    try:
        if not win.winfo_exists():
            return
        win.attributes("-topmost", False)
    except Exception:
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes
            hwnd = int(_win_toplevel_hwnd(win) or win.winfo_id() or 0)
            if hwnd:
                u32 = ctypes.windll.user32
                ex = int(u32.GetWindowLongW(hwnd, _GWL_EXSTYLE) or 0)
                if force or (ex & 0x00000008):  # WS_EX_TOPMOST
                    hwnd_notopmost = ctypes.c_void_p(-2 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1)).value
                    u32.SetWindowPos(hwnd, hwnd_notopmost, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        except Exception:
            pass


def _enable_win_layered(hwnd, click_through=False):
    if not hwnd or not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        u32 = ctypes.windll.user32
        ex = u32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        add = _WS_EX_LAYERED | (_WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW if click_through else 0)
        u32.SetWindowLongW(hwnd, _GWL_EXSTYLE, ex | add)
    except Exception:
        pass


def capture_widget_snapshot(widget):
    """Cattura i pixel renderizzati di `widget` via Win32 PrintWindow (funziona anche offscreen)."""
    if not sys.platform.startswith("win") or widget is None:
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt
        from PIL import Image

        if not widget.winfo_exists():
            return None
        w = int(widget.winfo_width() or 0)
        h = int(widget.winfo_height() or 0)
        hwnd = int(widget.winfo_id() or 0)
        if w <= 8 or h <= 8 or not hwnd:
            return None

        u32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        # Forza il paint di tutti i child sul widget offscreen prima di PrintWindow
        try:
            u32.RedrawWindow(hwnd, None, None, 0x0185)
        except Exception:
            pass

        class _BMIH(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
            ]

        hdc_win = u32.GetDC(hwnd)
        if not hdc_win:
            return None
        hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
        old = gdi32.SelectObject(hdc_mem, hbmp)
        ok = u32.PrintWindow(hwnd, hdc_mem, 0)
        if not ok:
            gdi32.SelectObject(hdc_mem, old)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(hdc_mem)
            u32.ReleaseDC(hwnd, hdc_win)
            return None

        bmi = _BMIH()
        bmi.biSize = ctypes.sizeof(_BMIH)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        u32.ReleaseDC(hwnd, hdc_win)

        im = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)
        im.putalpha(255)
        return im
    except Exception:
        return None


def animate_layered_ghost_in(widget, target_sx, target_sy, start_dx=0, start_dy=0, duration_ms=220, start_alpha=0.15, on_finish_place=None):
    """Scorrimento + fade GPU a ~180Hz tramite Toplevel Layered ghost prima dello swap sul widget reale."""
    if widget is None:
        if on_finish_place:
            on_finish_place()
        return False
    ensure_high_res_timer()
    cancel_widget_anim(widget)
    seq = int(getattr(widget, "_twixy_anim_seq", 0) or 0)

    im = capture_widget_snapshot(widget)
    if im is None:
        if on_finish_place:
            on_finish_place()
        return False

    try:
        import ctypes
        import tkinter as _tk
        from PIL import ImageTk

        top = widget.winfo_toplevel()
        ghost = _tk.Toplevel(top)
        ghost.withdraw()
        ghost.overrideredirect(True)
        try:
            r0, g0, b0 = im.getpixel((0, 0))[:3]
            ghost_bg = f"#{r0:02x}{g0:02x}{b0:02x}"
        except Exception:
            ghost_bg = "#070C1B"
        ghost.configure(bg=ghost_bg)
        try:
            ghost.transient(top)
        except Exception:
            pass
        photo = ImageTk.PhotoImage(im)
        lbl = _tk.Label(ghost, image=photo, bg=ghost_bg, bd=0, highlightthickness=0)
        lbl.pack()
        lbl._twixy_photo = photo
        w, h = im.size
        sx0 = int(round(target_sx + start_dx))
        sy0 = int(round(target_sy + start_dy))
        ghost.geometry(f"{w}x{h}+{sx0}+{sy0}")
        ghost.update_idletasks()
        ghw = _win_toplevel_hwnd(ghost)
        _enable_win_layered(ghw, click_through=True)
        u32 = ctypes.windll.user32
        a0 = max(1, min(255, int(round(start_alpha * 255))))
        # Dipinge il bitmap del Label mentre la finestra è ad alpha=0, poi parte senza flash bianco!
        u32.SetLayeredWindowAttributes(ghw, 0, 0, 2)
        ghost.deiconify()
        ghost.update()
        u32.SetLayeredWindowAttributes(ghw, 0, a0, 2)
        widget._twixy_ghost_win = ghost
    except Exception:
        if on_finish_place:
            on_finish_place()
        return False

    dur = max(0.04, float(duration_ms) / 1000.0)
    t0 = time.perf_counter()
    prev_pos = (sx0, sy0)
    prev_a = a0

    def _finish():
        try:
            if on_finish_place is not None:
                on_finish_place()
            if widget.winfo_exists():
                widget.update_idletasks()
                if sys.platform.startswith("win"):
                    try:
                        whw = int(widget.winfo_id() or 0)
                        if whw:
                            ctypes.windll.user32.RedrawWindow(whw, None, None, 0x0185)
                    except Exception:
                        pass
        except Exception:
            pass

        def _drop_ghost():
            try:
                if getattr(widget, "_twixy_ghost_win", None) is ghost:
                    widget._twixy_ghost_win = None
                if ghost.winfo_exists():
                    try:
                        ctypes.windll.user32.SetLayeredWindowAttributes(ghw, 0, 0, 2)
                        ghost.withdraw()
                    except Exception:
                        pass
                    ghost.destroy()
            except Exception:
                pass

        try:
            widget.after(16, _drop_ghost)
        except Exception:
            _drop_ghost()

    def _step():
        nonlocal prev_pos, prev_a
        try:
            if not widget.winfo_exists() or getattr(widget, "_twixy_anim_seq", 0) != seq or not ghost.winfo_exists():
                if ghost.winfo_exists():
                    ghost.destroy()
                return
            p = min(1.0, (time.perf_counter() - t0) / dur)
            e = ease_out_quart(p) if p < 1.0 else 1.0
            cur_x = int(round(target_sx + start_dx * (1.0 - e)))
            cur_y = int(round(target_sy + start_dy * (1.0 - e)))
            cur_a = max(1, min(255, int(round(a0 + (255 - a0) * ease_out_cubic(p)))))
            if cur_a != prev_a or p >= 1.0:
                prev_a = cur_a
                u32.SetLayeredWindowAttributes(ghw, 0, cur_a, 2)
            if (cur_x, cur_y) != prev_pos or p >= 1.0:
                prev_pos = (cur_x, cur_y)
                u32.SetWindowPos(ghw, 0, cur_x, cur_y, 0, 0, _SWP_POS_FLAGS)
            if p >= 1.0:
                widget._twixy_anim_job = None
                _finish()
                return
            widget._twixy_anim_job = widget.after(ANIM_FRAME_MS, _step)
        except Exception:
            _finish()

    try:
        widget._twixy_anim_job = widget.after(ANIM_FRAME_MS, _step)
    except Exception:
        _finish()
    return True


def animate_layered_ghost_out(widget, end_dx=0, end_dy=0, duration_ms=150, on_hide_real=None, on_done=None):
    """Cattura il widget aperto, lo nasconde subito e fa scorrere via il ghost GPU a ~180Hz."""
    if widget is None:
        if on_hide_real:
            on_hide_real()
        if on_done:
            on_done()
        return False
    ensure_high_res_timer()
    cancel_widget_anim(widget)
    seq = int(getattr(widget, "_twixy_anim_seq", 0) or 0)

    try:
        sx = int(widget.winfo_rootx() or 0)
        sy = int(widget.winfo_rooty() or 0)
    except Exception:
        sx, sy = 0, 0
    im = capture_widget_snapshot(widget)
    if on_hide_real is not None:
        try:
            on_hide_real()
        except Exception:
            pass
    if im is None:
        if on_done:
            on_done()
        return False

    try:
        import ctypes
        import tkinter as _tk
        from PIL import ImageTk

        top = widget.winfo_toplevel()
        ghost = _tk.Toplevel(top)
        ghost.withdraw()
        ghost.overrideredirect(True)
        try:
            r0, g0, b0 = im.getpixel((0, 0))[:3]
            ghost_bg = f"#{r0:02x}{g0:02x}{b0:02x}"
        except Exception:
            ghost_bg = "#070C1B"
        ghost.configure(bg=ghost_bg)
        try:
            ghost.transient(top)
        except Exception:
            pass
        photo = ImageTk.PhotoImage(im)
        lbl = _tk.Label(ghost, image=photo, bg=ghost_bg, bd=0, highlightthickness=0)
        lbl.pack()
        lbl._twixy_photo = photo
        w, h = im.size
        ghost.geometry(f"{w}x{h}+{sx}+{sy}")
        ghost.update_idletasks()
        ghw = _win_toplevel_hwnd(ghost)
        _enable_win_layered(ghw, click_through=True)
        u32 = ctypes.windll.user32
        u32.SetLayeredWindowAttributes(ghw, 0, 0, 2)
        ghost.deiconify()
        ghost.update()
        u32.SetLayeredWindowAttributes(ghw, 0, 255, 2)
        widget._twixy_ghost_win = ghost
    except Exception:
        if on_done:
            on_done()
        return False

    dur = max(0.03, float(duration_ms) / 1000.0)
    t0 = time.perf_counter()
    prev_pos = (sx, sy)
    prev_a = 255

    def _finish():
        try:
            if getattr(widget, "_twixy_ghost_win", None) is ghost:
                widget._twixy_ghost_win = None
            if ghost.winfo_exists():
                ghost.destroy()
        except Exception:
            pass
        if on_done is not None:
            try:
                on_done()
            except Exception:
                pass

    def _step():
        nonlocal prev_pos, prev_a
        try:
            if getattr(widget, "_twixy_anim_seq", 0) != seq or not ghost.winfo_exists():
                _finish()
                return
            p = min(1.0, (time.perf_counter() - t0) / dur)
            e = ease_in_cubic(p)
            cur_x = int(round(sx + end_dx * e))
            cur_y = int(round(sy + end_dy * e))
            cur_a = max(0, int(round(255 * (1.0 - e))))
            if cur_a != prev_a or p >= 1.0:
                prev_a = cur_a
                u32.SetLayeredWindowAttributes(ghw, 0, cur_a, 2)
            if (cur_x, cur_y) != prev_pos or p >= 1.0:
                prev_pos = (cur_x, cur_y)
                u32.SetWindowPos(ghw, 0, cur_x, cur_y, 0, 0, _SWP_POS_FLAGS)
            if p >= 1.0:
                widget._twixy_anim_job = None
                _finish()
                return
            widget._twixy_anim_job = widget.after(ANIM_FRAME_MS, _step)
        except Exception:
            _finish()

    try:
        widget._twixy_anim_job = widget.after(ANIM_FRAME_MS, _step)
    except Exception:
        _finish()
    return True


def animate_toplevel_pop_in(win, start_dy=-24, duration_ms=220, start_alpha=0.05):
    """Pop di comparsa GPU a ~180Hz (SetWindowPos + SetLayeredWindowAttributes diretti su HWND)."""
    if win is None:
        return
    try:
        if not win.winfo_exists():
            return
    except Exception:
        return

    ensure_high_res_timer()
    cancel_widget_anim(win)
    win._twixy_closing = False
    seq = int(getattr(win, "_twixy_anim_seq", 0) or 0)

    try:
        win.withdraw()
    except Exception:
        pass
    settle_layout(win)

    tx, ty = _parse_toplevel_xy(win)
    win._twixy_pop_target_xy = (tx, ty)
    dur = max(0.04, float(duration_ms) / 1000.0)

    hwnd = _win_toplevel_hwnd(win)
    u32 = None
    if hwnd and sys.platform.startswith("win"):
        try:
            import ctypes
            u32 = ctypes.windll.user32
            _enable_win_layered(hwnd, click_through=False)
        except Exception:
            u32 = None

    prev_dy = int(start_dy)
    prev_a = max(1, min(255, int(round(start_alpha * 255))))
    try:
        # Posiziona e imposta alpha=0 mentre è ancora withdrawn; poi deiconify + update dipingono invisibilmente!
        win.geometry(f"+{tx}+{ty + prev_dy}")
        if u32 is not None and hwnd:
            u32.SetLayeredWindowAttributes(hwnd, 0, 0, 2)
        else:
            win.attributes("-alpha", 0.0)
        if str(win.state()) == "withdrawn":
            win.deiconify()
        win.update()
        if u32 is not None and hwnd:
            u32.SetLayeredWindowAttributes(hwnd, 0, prev_a, 2)
        else:
            win.attributes("-alpha", start_alpha)
    except Exception:
        pass

    t0 = time.perf_counter()

    def _step():
        nonlocal prev_dy, prev_a
        try:
            if not win.winfo_exists() or getattr(win, "_twixy_anim_seq", 0) != seq or getattr(win, "_twixy_closing", False):
                return
            p = min(1.0, (time.perf_counter() - t0) / dur)
            dy = int(round(start_dy * (1.0 - ease_out_quart(p)))) if p < 1.0 else 0
            a_byte = max(1, min(255, int(round((start_alpha + (1.0 - start_alpha) * ease_out_cubic(p)) * 255))))
            if u32 is not None and hwnd:
                if dy != prev_dy or p >= 1.0:
                    prev_dy = dy
                    u32.SetWindowPos(hwnd, 0, tx, ty + dy, 0, 0, _SWP_POS_FLAGS)
                if a_byte != prev_a or p >= 1.0:
                    prev_a = a_byte
                    u32.SetLayeredWindowAttributes(hwnd, 0, a_byte, 2)
                if p >= 1.0:
                    # Mantiene WS_EX_LAYERED con alpha 255 evitando il flash DWM causato da attributes('-alpha', 1.0)
                    win._twixy_anim_job = None
                    return
            else:
                if dy != prev_dy or p >= 1.0:
                    prev_dy = dy
                    win.geometry(f"+{tx}+{ty + dy}")
                if a_byte != prev_a or p >= 1.0:
                    prev_a = a_byte
                    win.attributes("-alpha", a_byte / 255.0)
                if p >= 1.0:
                    win._twixy_anim_job = None
                    return
            win._twixy_anim_job = win.after(ANIM_FRAME_MS, _step)
        except Exception:
            pass

    try:
        win._twixy_anim_job = win.after(ANIM_FRAME_MS, _step)
    except Exception:
        try:
            win.attributes("-alpha", 1.0)
            win.geometry(f"+{tx}+{ty}")
        except Exception:
            pass


def animate_toplevel_pop_out(win, end_dy=-20, duration_ms=145, on_done=None):
    """Pop di scomparsa GPU a ~180Hz seguito da destroy/callback."""
    if win is None:
        if on_done:
            on_done()
        return
    try:
        if not win.winfo_exists():
            if on_done:
                on_done()
            return
    except Exception:
        return

    if getattr(win, "_twixy_closing", False):
        return
    ensure_high_res_timer()
    cancel_widget_anim(win)
    win._twixy_closing = True
    seq = int(getattr(win, "_twixy_anim_seq", 0) or 0)

    tx, ty = _parse_toplevel_xy(win)
    try:
        start_alpha = float(win.attributes("-alpha"))
    except Exception:
        start_alpha = 1.0
    if start_alpha <= 0.05:
        start_alpha = 1.0

    hwnd = _win_toplevel_hwnd(win)
    u32 = None
    if hwnd and sys.platform.startswith("win"):
        try:
            import ctypes
            u32 = ctypes.windll.user32
            _enable_win_layered(hwnd, click_through=False)
        except Exception:
            u32 = None

    dur = max(0.03, float(duration_ms) / 1000.0)
    t0 = time.perf_counter()
    prev_dy = 0
    prev_a = max(1, min(255, int(round(start_alpha * 255))))

    def _finish():
        try:
            if on_done is not None:
                on_done()
            elif win.winfo_exists():
                win.destroy()
        except Exception:
            pass

    def _step():
        nonlocal prev_dy, prev_a
        try:
            if not win.winfo_exists() or getattr(win, "_twixy_anim_seq", 0) != seq:
                return
            p = min(1.0, (time.perf_counter() - t0) / dur)
            e = ease_in_cubic(p)
            dy = int(round(end_dy * e))
            a_byte = max(0, int(round(start_alpha * (1.0 - e) * 255)))
            if u32 is not None and hwnd:
                if dy != prev_dy or p >= 1.0:
                    prev_dy = dy
                    u32.SetWindowPos(hwnd, 0, tx, ty + dy, 0, 0, _SWP_POS_FLAGS)
                if a_byte != prev_a or p >= 1.0:
                    prev_a = a_byte
                    u32.SetLayeredWindowAttributes(hwnd, 0, a_byte, 2)
            else:
                if dy != prev_dy or p >= 1.0:
                    prev_dy = dy
                    win.geometry(f"+{tx}+{ty + dy}")
                if a_byte != prev_a or p >= 1.0:
                    prev_a = a_byte
                    win.attributes("-alpha", a_byte / 255.0)
            if p >= 1.0:
                win._twixy_anim_job = None
                _finish()
                return
            win._twixy_anim_job = win.after(ANIM_FRAME_MS, _step)
        except Exception:
            _finish()

    try:
        win._twixy_anim_job = win.after(ANIM_FRAME_MS, _step)
    except Exception:
        _finish()


def animate_layered_slide_in(
    win,
    tx,
    ty,
    w,
    h,
    start_dx=280,
    duration_ms=225,
    start_alpha=0.14,
    clip_right=True,
    on_done=None,
):
    """Scorrimento orizzontale GPU a ~180Hz con clipping SetWindowRgn + SetWindowPos + Layered alpha."""
    if win is None:
        if on_done:
            on_done()
        return
    try:
        if not win.winfo_exists():
            if on_done:
                on_done()
            return
    except Exception:
        return

    ensure_high_res_timer()
    cancel_widget_anim(win)
    win._twixy_closing = False
    seq = int(getattr(win, "_twixy_anim_seq", 0) or 0)
    win._twixy_slide_rect = (int(tx), int(ty), int(w), int(h))

    hwnd = _win_toplevel_hwnd(win)
    u32 = None
    gdi32 = None
    if hwnd and sys.platform.startswith("win"):
        try:
            import ctypes
            u32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            _enable_win_layered(hwnd, click_through=False)
        except Exception:
            u32 = None
            gdi32 = None

    def _apply_clip(dx):
        if not clip_right or u32 is None or gdi32 is None or not hwnd:
            return
        try:
            if dx > 0:
                rgn = gdi32.CreateRectRgn(0, 0, max(1, int(w) - int(dx)), int(h))
                if rgn and not u32.SetWindowRgn(hwnd, rgn, False):
                    gdi32.DeleteObject(rgn)
            else:
                u32.SetWindowRgn(hwnd, 0, False)
        except Exception:
            pass

    dx0 = max(0, min(int(w), int(round(start_dx))))
    a0 = max(1, min(255, int(round(start_alpha * 255))))
    dur = max(0.04, float(duration_ms) / 1000.0)

    try:
        # Mantiene alpha=0 mentre completa layout/WM_PAINT offscreen prima di far partire t0.
        if u32 is not None and hwnd:
            u32.SetWindowRgn(hwnd, 0, False)
            u32.SetLayeredWindowAttributes(hwnd, 0, 0, 2)
        else:
            win.attributes("-alpha", 0.0)
        settle_layout(win)
        win.geometry(f"{int(w)}x{int(h)}+{int(tx)}+{int(ty)}")
        if str(win.state()) == "withdrawn":
            win.deiconify()
        win.update()
        _apply_clip(dx0)
        if u32 is not None and hwnd:
            u32.SetWindowPos(hwnd, 0, int(tx) + dx0, int(ty), 0, 0, _SWP_POS_FLAGS)
            u32.SetLayeredWindowAttributes(hwnd, 0, a0, 2)
        else:
            win.geometry(f"{int(w)}x{int(h)}+{int(tx) + dx0}+{int(ty)}")
            win.attributes("-alpha", start_alpha)
    except Exception:
        pass

    t0 = time.perf_counter()
    prev_dx = dx0
    prev_a = a0

    def _finish():
        try:
            if win.winfo_exists():
                if u32 is not None and hwnd:
                    u32.SetWindowRgn(hwnd, 0, False)
                    u32.SetWindowPos(hwnd, 0, int(tx), int(ty), 0, 0, _SWP_POS_FLAGS)
                    u32.SetLayeredWindowAttributes(hwnd, 0, 255, 2)
                else:
                    win.geometry(f"{int(w)}x{int(h)}+{int(tx)}+{int(ty)}")
                    win.attributes("-alpha", 1.0)
        except Exception:
            pass
        if on_done is not None:
            try:
                on_done()
            except Exception:
                pass

    def _step():
        nonlocal prev_dx, prev_a
        try:
            if not win.winfo_exists() or getattr(win, "_twixy_anim_seq", 0) != seq or getattr(win, "_twixy_closing", False):
                return
            p = min(1.0, (time.perf_counter() - t0) / dur)
            dx = int(round(dx0 * (1.0 - ease_out_quart(p)))) if p < 1.0 else 0
            a_byte = max(1, min(255, int(round(a0 + (255 - a0) * ease_out_cubic(p))))) if p < 1.0 else 255
            if u32 is not None and hwnd:
                if dx != prev_dx or p >= 1.0:
                    prev_dx = dx
                    _apply_clip(dx)
                    u32.SetWindowPos(hwnd, 0, int(tx) + dx, int(ty), 0, 0, _SWP_POS_FLAGS)
                if a_byte != prev_a or p >= 1.0:
                    prev_a = a_byte
                    u32.SetLayeredWindowAttributes(hwnd, 0, a_byte, 2)
            else:
                if dx != prev_dx or p >= 1.0:
                    prev_dx = dx
                    win.geometry(f"{int(w)}x{int(h)}+{int(tx) + dx}+{int(ty)}")
                if a_byte != prev_a or p >= 1.0:
                    prev_a = a_byte
                    win.attributes("-alpha", a_byte / 255.0)
            if p >= 1.0:
                win._twixy_anim_job = None
                _finish()
                return
            win._twixy_anim_job = win.after(ANIM_FRAME_MS, _step)
        except Exception:
            _finish()

    try:
        win._twixy_anim_job = win.after(ANIM_FRAME_MS, _step)
    except Exception:
        _finish()


def animate_layered_slide_out(win, end_dx=280, duration_ms=150, clip_right=True, on_done=None):
    """Scorrimento orizzontale GPU di chiusura a ~180Hz seguito da withdraw/callback."""
    if win is None:
        if on_done:
            on_done()
        return
    try:
        if not win.winfo_exists():
            if on_done:
                on_done()
            return
    except Exception:
        return

    if getattr(win, "_twixy_closing", False):
        return
    ensure_high_res_timer()
    cancel_widget_anim(win)
    win._twixy_closing = True
    seq = int(getattr(win, "_twixy_anim_seq", 0) or 0)

    rect = getattr(win, "_twixy_slide_rect", None)
    if rect and len(rect) == 4:
        tx, ty, w, h = rect
    else:
        tx, ty = _parse_toplevel_xy(win)
        w = int(win.winfo_width() or 0)
        h = int(win.winfo_height() or 0)
    dx_max = max(0, min(int(w), int(round(end_dx))))

    hwnd = _win_toplevel_hwnd(win)
    u32 = None
    gdi32 = None
    if hwnd and sys.platform.startswith("win"):
        try:
            import ctypes
            u32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            _enable_win_layered(hwnd, click_through=False)
        except Exception:
            u32 = None
            gdi32 = None

    def _apply_clip(dx):
        if not clip_right or u32 is None or gdi32 is None or not hwnd:
            return
        try:
            if dx > 0:
                rgn = gdi32.CreateRectRgn(0, 0, max(1, int(w) - int(dx)), int(h))
                if rgn and not u32.SetWindowRgn(hwnd, rgn, False):
                    gdi32.DeleteObject(rgn)
            else:
                u32.SetWindowRgn(hwnd, 0, False)
        except Exception:
            pass

    dur = max(0.03, float(duration_ms) / 1000.0)
    t0 = time.perf_counter()
    prev_dx = 0
    prev_a = 255

    def _finish():
        try:
            if win.winfo_exists():
                if u32 is not None and hwnd:
                    u32.SetWindowRgn(hwnd, 0, False)
                    u32.SetLayeredWindowAttributes(hwnd, 0, 0, 2)
                win.withdraw()
        except Exception:
            pass
        if on_done is not None:
            try:
                on_done()
            except Exception:
                pass

    def _step():
        nonlocal prev_dx, prev_a
        try:
            if not win.winfo_exists() or getattr(win, "_twixy_anim_seq", 0) != seq:
                return
            p = min(1.0, (time.perf_counter() - t0) / dur)
            e = ease_in_cubic(p) if p < 1.0 else 1.0
            dx = int(round(dx_max * e))
            a_byte = max(0, int(round(255 * (1.0 - e))))
            if u32 is not None and hwnd:
                if dx != prev_dx or p >= 1.0:
                    prev_dx = dx
                    _apply_clip(dx)
                    u32.SetWindowPos(hwnd, 0, int(tx) + dx, int(ty), 0, 0, _SWP_POS_FLAGS)
                if a_byte != prev_a or p >= 1.0:
                    prev_a = a_byte
                    u32.SetLayeredWindowAttributes(hwnd, 0, a_byte, 2)
            else:
                if dx != prev_dx or p >= 1.0:
                    prev_dx = dx
                    win.geometry(f"{int(w)}x{int(h)}+{int(tx) + dx}+{int(ty)}")
                if a_byte != prev_a or p >= 1.0:
                    prev_a = a_byte
                    win.attributes("-alpha", a_byte / 255.0)
            if p >= 1.0:
                win._twixy_anim_job = None
                _finish()
                return
            win._twixy_anim_job = win.after(ANIM_FRAME_MS, _step)
        except Exception:
            _finish()

    try:
        win._twixy_anim_job = win.after(ANIM_FRAME_MS, _step)
    except Exception:
        _finish()


def animate_offset(widget, apply_fn, start_dx=0, start_dy=0, end_dx=0, end_dy=0, duration_ms=215, ease_fn=None, on_done=None):
    """Anima progressivamente un offset (dx, dy) con callback `apply_fn(dx, dy)` fino a ~180Hz."""
    if widget is None:
        if on_done:
            on_done()
        return
    try:
        if not widget.winfo_exists():
            if on_done:
                on_done()
            return
    except Exception:
        return

    ensure_high_res_timer()
    cancel_widget_anim(widget)
    seq = int(getattr(widget, "_twixy_anim_seq", 0) or 0)
    efn = ease_fn or ease_out_back
    dur = max(0.03, float(duration_ms) / 1000.0)
    t0 = time.perf_counter()

    prev_xy = (int(round(start_dx)), int(round(start_dy)))
    try:
        apply_fn(prev_xy[0], prev_xy[1])
    except Exception:
        pass

    def _step():
        nonlocal prev_xy
        try:
            if not widget.winfo_exists() or getattr(widget, "_twixy_anim_seq", 0) != seq:
                return
            p = min(1.0, (time.perf_counter() - t0) / dur)
            e = efn(p) if p < 1.0 else 1.0
            dx = int(round(start_dx + (end_dx - start_dx) * e))
            dy = int(round(start_dy + (end_dy - start_dy) * e))
            cur_xy = (dx, dy)
            if cur_xy != prev_xy or p >= 1.0:
                prev_xy = cur_xy
                apply_fn(dx, dy)
            if p >= 1.0:
                widget._twixy_anim_job = None
                if on_done:
                    on_done()
                return
            widget._twixy_anim_job = widget.after(ANIM_FRAME_MS, _step)
        except Exception:
            if on_done:
                try:
                    on_done()
                except Exception:
                    pass

    try:
        widget._twixy_anim_job = widget.after(ANIM_FRAME_MS, _step)
    except Exception:
        try:
            apply_fn(int(round(end_dx)), int(round(end_dy)))
        except Exception:
            pass
        if on_done:
            on_done()


def animate_pack_slide_in(widget, pack_kw, start_dx=0, start_dy=24, duration_ms=150):
    """Anima un pannello pack() con un pop tramite place temporaneo e ripristina pack() al termine."""
    if widget is None:
        return
    try:
        if not widget.winfo_exists():
            return
        widget.update_idletasks()
        wx = int(widget.winfo_x() or 0)
        wy = int(widget.winfo_y() or 0)
        ww = int(widget.winfo_width() or 0)
        wh = int(widget.winfo_height() or 0)
        if ww <= 16 or wh <= 16:
            return
        sc = float(widget._get_widget_scaling()) if hasattr(widget, "_get_widget_scaling") else 1.0
        sc = max(0.5, sc)
        widget.configure(width=int(round(ww / sc)), height=int(round(wh / sc)))

        def _apply(dx, dy):
            if widget.winfo_exists():
                widget.place(x=int(round((wx + dx) / sc)), y=int(round((wy + dy) / sc)))
                widget.lift()

        def _restore():
            try:
                if widget.winfo_exists():
                    widget.place_forget()
                    widget.pack(**pack_kw)
            except Exception:
                pass

        animate_offset(
            widget, _apply,
            start_dx=start_dx, start_dy=start_dy, end_dx=0, end_dy=0,
            duration_ms=duration_ms, ease_fn=ease_out_back, on_done=_restore,
        )
    except Exception:
        pass


@contextlib.contextmanager
def frozen_redraw(widget, redraw_on_exit=True):
    """Congela il ridisegno GDI su Windows (nidificabile e ancestor-aware) per rendere atomici gli swap complessi."""
    hwnd = 0
    is_outer = False
    ancestor_frozen = False
    try:
        if widget is not None and sys.platform.startswith("win") and widget.winfo_exists() and widget.winfo_ismapped():
            # Se un contenitore genitore è già congelato, non sbloccare/ridisegnare il figlio prematuramente!
            cur = getattr(widget, "master", None)
            while cur is not None:
                if int(getattr(cur, "_twixy_freeze_depth", 0) or 0) > 0:
                    ancestor_frozen = True
                    break
                cur = getattr(cur, "master", None)
            if not ancestor_frozen:
                depth = int(getattr(widget, "_twixy_freeze_depth", 0) or 0)
                widget._twixy_freeze_depth = depth + 1
                if depth == 0:
                    is_outer = True
                    hwnd = int(widget.winfo_id() or 0)
                    if hwnd:
                        import ctypes
                        ctypes.windll.user32.SendMessageW(hwnd, 0x000B, 0, 0)
    except Exception:
        hwnd = 0
    try:
        yield
    finally:
        if not ancestor_frozen and widget is not None and sys.platform.startswith("win"):
            try:
                depth = int(getattr(widget, "_twixy_freeze_depth", 0) or 0)
                if depth > 0:
                    widget._twixy_freeze_depth = depth - 1
            except Exception:
                pass
        if is_outer and hwnd:
            try:
                import ctypes
                if widget.winfo_exists():
                    settle_layout(widget)
                u32 = ctypes.windll.user32
                u32.SendMessageW(hwnd, 0x000B, 1, 0)
                if redraw_on_exit:
                    u32.RedrawWindow(hwnd, None, None, 0x0181)
            except Exception:
                pass


def animate_border_pop(widget, flash_color="#9255FF", rest_color="#362066", duration_ms=220):
    """Impulso visivo sul bordo di un pannello senza spostare o smontare i widget interni."""
    if widget is None:
        return
    try:
        if not widget.winfo_exists():
            return
    except Exception:
        return

    def _hex_to_rgb(c):
        if isinstance(c, (tuple, list)):
            c = c[-1]
        s = str(c or "").lstrip("#")
        if len(s) != 6:
            return (146, 85, 255)
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))

    c1 = _hex_to_rgb(flash_color)
    c0 = _hex_to_rgb(rest_color)
    seq = int(getattr(widget, "_twixy_bpop_seq", 0) or 0) + 1
    widget._twixy_bpop_seq = seq
    old_job = getattr(widget, "_twixy_bpop_job", None)
    if old_job is not None:
        try:
            widget.after_cancel(old_job)
        except Exception:
            pass

    ensure_high_res_timer()
    dur = max(0.05, float(duration_ms) / 1000.0)
    t0 = time.perf_counter()
    prev_hex = None

    def _step():
        nonlocal prev_hex
        try:
            if not widget.winfo_exists() or getattr(widget, "_twixy_bpop_seq", 0) != seq:
                return
            p = min(1.0, (time.perf_counter() - t0) / dur)
            e = ease_out_cubic(p)
            r = int(round(c1[0] + (c0[0] - c1[0]) * e))
            g = int(round(c1[1] + (c0[1] - c1[1]) * e))
            b = int(round(c1[2] + (c0[2] - c1[2]) * e))
            hx = f"#{r:02x}{g:02x}{b:02x}"
            if hx != prev_hex and p < 1.0:
                prev_hex = hx
                widget.configure(border_color=hx)
            if p >= 1.0:
                widget.configure(border_color=rest_color)
                widget._twixy_bpop_job = None
                return
            widget._twixy_bpop_job = widget.after(ANIM_FRAME_MS, _step)
        except Exception:
            pass

    try:
        widget.configure(border_color=flash_color)
        widget._twixy_bpop_job = widget.after(ANIM_FRAME_MS, _step)
    except Exception:
        pass


# =====================================================================
# 60-100FPS EXPONENTIAL-EASE SMOOTH SCROLL ENGINE (Canvas, CTkScrollableFrame, Text)
# =====================================================================
def _get_canvas_scroll_span(cnv, horizontal=False):
    """Returns `(total_px, view_px)` for a Tkinter Canvas along vertical or horizontal axis."""
    view_px = max(1, int((cnv.winfo_width() if horizontal else cnv.winfo_height()) or 0))
    total_px = 0.0
    try:
        sr = cnv.cget("scrollregion")
        if sr:
            parts = str(sr).split()
            if len(parts) >= 4:
                total_px = max(0.0, float(parts[2]) - float(parts[0])) if horizontal else max(0.0, float(parts[3]) - float(parts[1]))
    except Exception:
        total_px = 0.0
    if total_px <= 1.0:
        try:
            bb = cnv.bbox("all")
            if bb and len(bb) >= 4:
                total_px = max(0.0, float(bb[2]) - float(bb[0])) if horizontal else max(0.0, float(bb[3]) - float(bb[1]))
        except Exception:
            total_px = 0.0
    return total_px, float(view_px)


def smooth_scroll_canvas(cnv, event, *, step_px=125.0, on_scroll=None, horizontal=False):
    """Smooth inertial 60-100fps mousewheel scrolling on any Tkinter Canvas (no abrupt mechanical jumps)."""
    if cnv is None:
        return "break"
    try:
        if not cnv.winfo_exists():
            return "break"
    except Exception:
        return "break"

    delta_raw = getattr(event, "delta", 0)
    if delta_raw:
        notches = -float(delta_raw) / 120.0
    else:
        num = getattr(event, "num", 0)
        notches = -1.0 if num == 4 else (1.0 if num == 5 else 0.0)
    if abs(notches) < 1e-4:
        return "break"

    total_px, view_px = _get_canvas_scroll_span(cnv, horizontal=horizontal)
    if total_px <= view_px + 1.0:
        return "break"

    view_fn = cnv.xview if horizontal else cnv.yview
    moveto_fn = cnv.xview_moveto if horizontal else cnv.yview_moveto
    try:
        top_f, bot_f = view_fn()
    except Exception:
        return "break"

    vis_frac = max(0.0, min(1.0, float(bot_f) - float(top_f)))
    max_top = max(0.0, 1.0 - vis_frac)
    if max_top <= 1e-6:
        return "break"

    attr_key = "_twixy_smooth_scroll_x" if horizontal else "_twixy_smooth_scroll"
    st = getattr(cnv, attr_key, None)
    if not isinstance(st, dict):
        st = {"curr": float(top_f), "target": float(top_f), "job": None, "last_t": 0.0, "on_scroll": on_scroll}
        setattr(cnv, attr_key, st)
    else:
        if on_scroll is not None:
            st["on_scroll"] = on_scroll
        # If scrollbar was dragged manually since last animation frame, sync to real position
        if abs(float(top_f) - float(st.get("curr", top_f))) > 0.012:
            st["curr"] = float(top_f)
            st["target"] = float(top_f)

    delta_frac = (notches * float(step_px)) / float(total_px)
    new_target = max(0.0, min(max_top, float(st["target"]) + delta_frac))
    st["target"] = new_target

    if st.get("job") is not None:
        return "break"

    ensure_high_res_timer()
    st["last_t"] = time.perf_counter()

    def _tick():
        st["job"] = None
        try:
            if not cnv.winfo_exists():
                return
            tp, vp = _get_canvas_scroll_span(cnv, horizontal=horizontal)
            if tp <= vp + 1.0:
                return
            cur_top, cur_bot = view_fn()
            m_top = max(0.0, 1.0 - max(0.0, min(1.0, float(cur_bot) - float(cur_top))))
            tgt = max(0.0, min(m_top, float(st["target"])))
            st["target"] = tgt

            now_t = time.perf_counter()
            dt = max(0.004, min(0.045, now_t - float(st.get("last_t") or now_t)))
            st["last_t"] = now_t

            curr = float(st["curr"])
            diff = tgt - curr
            if abs(diff) * tp <= 0.55:
                st["curr"] = tgt
                moveto_fn(tgt)
                cb = st.get("on_scroll")
                if callable(cb):
                    try:
                        cb()
                    except Exception:
                        pass
                return

            # Smooth exponential ease-out (~80-100fps buttery deceleration)
            alpha = 1.0 - math.exp(-dt * 15.0)
            nxt = curr + diff * alpha
            nxt = max(0.0, min(m_top, nxt))
            st["curr"] = nxt
            moveto_fn(nxt)
            cb = st.get("on_scroll")
            if callable(cb):
                try:
                    cb()
                except Exception:
                    pass
            st["job"] = cnv.after(10, _tick)
        except Exception:
            st["job"] = None

    try:
        st["job"] = cnv.after(1, _tick)
    except Exception:
        st["job"] = None
    return "break"


def smooth_scroll_text(txt, event, *, step_px=105.0, on_scroll=None):
    """Smooth pixel-by-pixel inertial scrolling for Tk Text widgets (Chat, Watch-Party chat)."""
    if txt is None:
        return "break"
    try:
        if not txt.winfo_exists():
            return "break"
    except Exception:
        return "break"

    delta_raw = getattr(event, "delta", 0)
    if delta_raw:
        notches = -float(delta_raw) / 120.0
    else:
        num = getattr(event, "num", 0)
        notches = -1.0 if num == 4 else (1.0 if num == 5 else 0.0)
    if abs(notches) < 1e-4:
        return "break"

    st = getattr(txt, "_twixy_smooth_text_scroll", None)
    if not isinstance(st, dict):
        st = {"rem_px": 0.0, "frac_acc": 0.0, "job": None, "last_t": 0.0, "on_scroll": on_scroll}
        txt._twixy_smooth_text_scroll = st
    elif on_scroll is not None:
        st["on_scroll"] = on_scroll

    st["rem_px"] = float(st.get("rem_px", 0.0)) + notches * float(step_px)
    if st.get("job") is not None:
        return "break"

    ensure_high_res_timer()
    st["last_t"] = time.perf_counter()

    def _tick():
        st["job"] = None
        try:
            if not txt.winfo_exists():
                return
            rem = float(st.get("rem_px", 0.0))
            if abs(rem) < 0.6:
                st["rem_px"] = 0.0
                st["frac_acc"] = 0.0
                return
            now_t = time.perf_counter()
            dt = max(0.004, min(0.045, now_t - float(st.get("last_t") or now_t)))
            st["last_t"] = now_t

            alpha = 1.0 - math.exp(-dt * 16.0)
            step = rem * alpha
            if abs(rem) <= 2.2:
                step = rem
            st["rem_px"] = rem - step
            acc = float(st.get("frac_acc", 0.0)) + step
            px_int = int(round(acc))
            st["frac_acc"] = acc - px_int
            if px_int != 0:
                try:
                    txt.yview("scroll", px_int, "pixels")
                except Exception:
                    txt.yview_scroll(1 if px_int > 0 else -1, "units")
                cb = st.get("on_scroll")
                if callable(cb):
                    try:
                        cb()
                    except Exception:
                        pass
            if abs(st["rem_px"]) >= 0.6:
                st["job"] = txt.after(10, _tick)
            else:
                st["rem_px"] = 0.0
                st["frac_acc"] = 0.0
        except Exception:
            st["job"] = None
            st["rem_px"] = 0.0

    try:
        st["job"] = txt.after(1, _tick)
    except Exception:
        st["job"] = None
    return "break"


def install_global_ctk_smooth_scroll():
    """Patch globale su CTkScrollableFrame._mouse_wheel_all: ogni lista/menu/modale di Twixy scorre fluido a 60-100fps."""
    try:
        import customtkinter as _ctk
        cls = getattr(_ctk, "CTkScrollableFrame", None)
        if cls is None or getattr(cls, "_twixy_smooth_wheel_patched", False):
            return
        cls._twixy_smooth_wheel_patched = True

        def _smooth_mouse_wheel_all(self_sf, event):
            try:
                if not self_sf._check_if_valid_scroll(event.widget):
                    return
                cnv = getattr(self_sf, "_parent_canvas", None)
                if cnv is None or not cnv.winfo_exists():
                    return
                is_horiz = bool(getattr(self_sf, "_shift_pressed", False)) or (getattr(self_sf, "_orientation", "vertical") == "horizontal")
                if is_horiz:
                    if cnv.xview() != (0.0, 1.0):
                        try:
                            cnv.configure(xscrollincrement=1)
                        except Exception:
                            pass
                        return smooth_scroll_canvas(cnv, event, step_px=120.0, horizontal=True)
                else:
                    if cnv.yview() != (0.0, 1.0):
                        try:
                            cnv.configure(yscrollincrement=1)
                        except Exception:
                            pass
                        return smooth_scroll_canvas(cnv, event, step_px=125.0, horizontal=False)
            except Exception:
                pass

        cls._mouse_wheel_all = _smooth_mouse_wheel_all
    except Exception:
        pass


def _redesigned_install_clean_scroll(self, sf, guard_fn=None, extra_widgets=()):
    """Installa lo scroll inerziale 60-100fps su qualsiasi CTkScrollableFrame (Sidebar, Categorie, Ricerca, VOD, Drawer)."""
    from . import _state
    canvas = getattr(sf, "_parent_canvas", None)
    if canvas is None:
        orig_fn = getattr(_state.orig, "_orig_install_clean_scroll", None)
        if callable(orig_fn):
            return orig_fn(self, sf, guard_fn=guard_fn, extra_widgets=extra_widgets)
        return lambda _e: None

    # Disabilita completamente il handler meccanico built-in di CTkScrollableFrame per evitare doppio scroll!
    try:
        sf._check_if_valid_scroll = lambda _w=None: False
    except Exception:
        pass
    try:
        canvas.configure(yscrollincrement=1)
    except Exception:
        pass

    def _on_wheel(ev):
        try:
            if callable(guard_fn) and not guard_fn():
                return "break"
            if not canvas.winfo_exists() or not canvas.winfo_viewable():
                return None
            return smooth_scroll_canvas(canvas, ev, step_px=125.0)
        except Exception:
            return None

    sf._clean_wheel_fn = _on_wheel
    sf._clean_scroll_guard = guard_fn
    sf._clean_scroll_extras = tuple(extra_widgets or ())
    sf._twixy_clean_scroll_installed = True

    reg = getattr(self, "_clean_scroll_frames", None)
    if not isinstance(reg, list):
        reg = []
        self._clean_scroll_frames = reg
    if sf not in reg:
        reg.append(sf)
    return _on_wheel
