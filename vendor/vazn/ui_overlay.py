"""Translucent borderless Live Stats Overlay HUD tracking the native video HWND on Windows."""

from __future__ import annotations

import ctypes
import sys
from typing import Any, Dict, List, Optional, Tuple
import tkinter as tk

from sync_engine import SyncedMoment
from ui_timeline import format_clock_label, moment_visual_spec


CORNER_POSITIONS = ("top-left", "top-right", "bottom-left", "bottom-right")


def _apply_noactivate_win32(win: tk.Toplevel) -> None:
    if not sys.platform.startswith("win"):
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        GWL_EXSTYLE = -20
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        cur = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, cur | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


def compute_overlay_geometry(
    target_x: int,
    target_y: int,
    target_w: int,
    target_h: int,
    overlay_w: int,
    overlay_h: int,
    corner: str = "top-right",
    margin: int = 14,
) -> Tuple[int, int]:
    """Compute screen (x, y) placement anchored inside a video widget's corner."""
    if corner == "top-left":
        return target_x + margin, target_y + margin
    if corner == "bottom-left":
        return target_x + margin, max(target_y + margin, target_y + target_h - overlay_h - margin)
    if corner == "bottom-right":
        return max(target_x + margin, target_x + target_w - overlay_w - margin), max(
            target_y + margin, target_y + target_h - overlay_h - margin
        )
    # Default: top-right
    return max(target_x + margin, target_x + target_w - overlay_w - margin), target_y + margin


def _find_stat_pair(groups: List[Dict[str, Any]], keywords: Tuple[str, ...]) -> Optional[Tuple[str, str, str]]:
    for grp in groups or []:
        for row in grp.get("rows") or []:
            lbl = str(row.get("label") or "").lower()
            if any(k in lbl for k in keywords):
                h, a = row.get("home"), row.get("away")
                if h is None and a is None:
                    continue
                unit = str(row.get("unit") or "")
                h_s = f"{h}{unit}" if h not in (None, "") else "-"
                a_s = f"{a}{unit}" if a not in (None, "") else "-"
                return str(row.get("label") or ""), h_s, a_s
    return None


def extract_overlay_metrics(
    payload: Optional[Dict[str, Any]],
    visible_moments: List[SyncedMoment],
) -> Dict[str, Any]:
    """Build compact, spoiler-safe real HUD metrics without inventing missing telemetry."""
    data = payload or {}
    match_info = data.get("match") or {}
    sport_id = int(match_info.get("sport") or data.get("sportType") or data.get("sport") or 0)
    home = str(match_info.get("home") or "Casa")[:16]
    away = str(match_info.get("away") or "Ospite")[:16]

    stats_obj = data.get("stats") or {}
    if isinstance(stats_obj, list):
        stats_obj = next((s for s in stats_obj if isinstance(s, dict) and s.get("groups")), {})
    groups = stats_obj.get("groups") or []
    lineups_obj = data.get("lineups") or {}
    meta = data.get("providerMeta") or {}

    lines: List[Tuple[str, str]] = []
    if sport_id == 7:
        # F1 Motorsport: real car_data telemetry ONLY when provided by OpenF1
        f1_tel = data.get("f1_telemetry") or lineups_obj.get("f1_telemetry") or {}
        if f1_tel.get("driver"):
            drv = str(f1_tel["driver"])
            spd = f1_tel.get("speed_kmh")
            gear = f1_tel.get("n_gear")
            drs = f1_tel.get("drs_active")
            tel_parts = []
            if spd is not None:
                tel_parts.append(f"{spd} km/h")
            if gear is not None:
                tel_parts.append(f"G{gear}")
            if drs is not None:
                tel_parts.append("DRS ON" if drs else "DRS OFF")
            if tel_parts:
                lines.append((f"F1 {drv}", " • ".join(tel_parts)))
        for kw, title in [(("leader", "pos 1", "classifica"), "Leader"), (("meteo", "track", "air", "temp"), "Meteo")]:
            pair = _find_stat_pair(groups, kw)
            if pair:
                lines.append((title, f"{pair[1]} | {pair[2]}" if pair[2] != "-" else pair[1]))
    elif sport_id == 1:
        for kw, short in [
            (("possess",), "Possesso"),
            (("tiri in porta", "shots on", "on goal", "target"), "Tiri in porta"),
            (("tiri totali", "total shots", "shots"), "Tiri totali"),
            (("xg", "expected"), "xG"),
        ]:
            pair = _find_stat_pair(groups, kw)
            if pair and len(lines) < 3:
                lines.append((short, f"{pair[1]}  vs  {pair[2]}"))
    else:
        for grp in groups:
            for row in grp.get("rows") or []:
                if len(lines) >= 3:
                    break
                h, a = row.get("home"), row.get("away")
                if h in (None, "") and a in (None, ""):
                    continue
                unit = str(row.get("unit") or "")
                h_s = f"{h}{unit}" if h not in (None, "") else "-"
                a_s = f"{a}{unit}" if a not in (None, "") else "-"
                lines.append((str(row.get("label") or "")[:18], f"{h_s}  |  {a_s}"))

    latest_event_text = ""
    latest_imp = 0
    latest_eid = ""
    non_voided = [m for m in visible_moments if not m.voided]
    if non_voided:
        # Last event strictly before or at current player position
        non_voided.sort(key=lambda m: (m.video_time_sec if m.video_time_sec is not None else -1.0))
        last_m = non_voided[-1]
        ev = last_m.event or {}
        icon, _c, _h = moment_visual_spec(last_m)
        clk_lbl = format_clock_label(ev)
        player = ev.get("player") or ""
        desc = ev.get("description") or ev.get("type") or ""
        parts = [p for p in [icon, clk_lbl, player, desc] if p]
        latest_event_text = " ".join(parts)[:68]
        latest_imp = int(ev.get("importance") or 1)
        latest_eid = str(ev.get("id") or "")

    return {
        "title": f"{home} vs {away}" if away and away != "-" else home,
        "provider": data.get("provider") or meta.get("primarySource") or "",
        "lines": lines,
        "latest_event": latest_event_text,
        "latest_importance": latest_imp,
        "latest_event_id": latest_eid,
    }


class LiveStatsOverlay:
    """Translucent corner HUD tracking the live video canvas without taking keyboard focus."""

    def __init__(self, master: tk.Misc, target_widget: tk.Widget) -> None:
        self.master = master
        self.target_widget = target_widget
        self.enabled: bool = False
        self.corner: str = "top-right"
        self.auto_hide_sec: float = 0.0  # 0 = always visible when enabled; >0 fades out until important event
        self._last_event_id: str = ""
        self._hide_after_id: Optional[str] = None
        self._temp_hidden: bool = False

        self.win: Optional[tk.Toplevel] = None
        self._lbl_title: Optional[tk.Label] = None
        self._rows_frame: Optional[tk.Frame] = None
        self._lbl_event: Optional[tk.Label] = None
        self._last_metrics: Dict[str, Any] = {}

        self._bind_target_events()

    def _bind_target_events(self) -> None:
        try:
            self.target_widget.bind("<Configure>", lambda _e: self.reposition(), add="+")
            self.target_widget.bind("<Unmap>", lambda _e: self._withdraw(), add="+")
            self.target_widget.bind("<Map>", lambda _e: self.reposition() if self.enabled else None, add="+")
        except Exception:
            pass

    def _ensure_window(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            return
        win = tk.Toplevel(self.master)
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.transient(self.master)
        except Exception:
            pass
        win.attributes("-alpha", 0.86)
        win.attributes("-topmost", True)
        win.configure(bg="#191C25", highlightbackground="#363B49", highlightthickness=1)

        pad = tk.Frame(win, bg="#191C25", padx=10, pady=7)
        pad.pack(fill="both", expand=True)

        self._lbl_title = tk.Label(
            pad,
            text="Live Stats",
            bg="#191C25",
            fg="#C5A7FF",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self._lbl_title.pack(fill="x", pady=(0, 3))

        self._rows_frame = tk.Frame(pad, bg="#191C25")
        self._rows_frame.pack(fill="x")

        self._lbl_event = tk.Label(
            pad,
            text="",
            bg="#222631",
            fg="#F5F5F7",
            font=("Segoe UI", 8, "bold"),
            anchor="w",
            padx=6,
            pady=3,
            wraplength=245,
            justify="left",
        )

        self.win = win
        win.update_idletasks()
        _apply_noactivate_win32(win)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._temp_hidden = False
        self._cancel_hide_timer()
        if not self.enabled:
            self._withdraw()
            return
        self._ensure_window()
        self._render_metrics(self._last_metrics)
        self.reposition()
        self._schedule_auto_hide()

    def set_corner(self, corner: str) -> None:
        if corner in CORNER_POSITIONS:
            self.corner = corner
            self.reposition()

    def set_auto_hide_seconds(self, seconds: float) -> None:
        self.auto_hide_sec = max(0.0, float(seconds))
        self._temp_hidden = False
        self._cancel_hide_timer()
        if self.enabled and self.auto_hide_sec > 0:
            self._schedule_auto_hide()

    def update_hud(self, payload: Optional[Dict[str, Any]], visible_moments: List[SyncedMoment]) -> None:
        metrics = extract_overlay_metrics(payload, visible_moments)
        self._last_metrics = metrics
        new_eid = metrics.get("latest_event_id") or ""
        new_imp = int(metrics.get("latest_importance") or 0)

        # Wake up auto-hidden overlay on high-importance synced events (goals, red cards, F1 SC, etc.)
        if self.enabled and new_eid and new_eid != self._last_event_id:
            self._last_event_id = new_eid
            if new_imp >= 2 and self._temp_hidden:
                self._temp_hidden = False
                self._schedule_auto_hide()

        if not self.enabled:
            return
        self._ensure_window()
        self._render_metrics(metrics)
        if not self._temp_hidden:
            self.reposition()

    def _render_metrics(self, metrics: Dict[str, Any]) -> None:
        if not self.win or not self.win.winfo_exists():
            return
        title = metrics.get("title") or "Live Stats"
        prov = metrics.get("provider") or ""
        hdr = f"{title}  ({prov})" if prov else title
        if self._lbl_title:
            self._lbl_title.configure(text=hdr)

        if self._rows_frame:
            for w in self._rows_frame.winfo_children():
                w.destroy()
            lines = metrics.get("lines") or []
            if not lines:
                tk.Label(
                    self._rows_frame,
                    text="In attesa statistiche live...",
                    bg="#191C25",
                    fg="#C0C3CE",
                    font=("Segoe UI", 8),
                    anchor="w",
                ).pack(fill="x")
            else:
                for label, val in lines[:4]:
                    r = tk.Frame(self._rows_frame, bg="#191C25")
                    r.pack(fill="x", pady=1)
                    tk.Label(r, text=label, bg="#191C25", fg="#C0C3CE", font=("Segoe UI", 8), anchor="w").pack(side="left")
                    tk.Label(r, text=val, bg="#191C25", fg="#F5F5F7", font=("Segoe UI", 8, "bold"), anchor="e").pack(side="right")

        ev_txt = metrics.get("latest_event") or ""
        if self._lbl_event:
            if ev_txt:
                self._lbl_event.configure(text=ev_txt)
                self._lbl_event.pack(fill="x", pady=(4, 0))
            else:
                self._lbl_event.pack_forget()

    def reposition(self) -> None:
        if not self.enabled or self._temp_hidden:
            return
        if not self.win or not self.win.winfo_exists():
            return
        try:
            if not self.target_widget.winfo_viewable():
                self._withdraw()
                return
            tx = self.target_widget.winfo_rootx()
            ty = self.target_widget.winfo_rooty()
            tw = self.target_widget.winfo_width()
            th = self.target_widget.winfo_height()
            if tw < 120 or th < 80:
                self._withdraw()
                return
            self.win.update_idletasks()
            ow = max(210, self.win.winfo_reqwidth())
            oh = max(56, self.win.winfo_reqheight())
            x, y = compute_overlay_geometry(tx, ty, tw, th, ow, oh, corner=self.corner)
            self.win.geometry(f"{ow}x{oh}+{x}+{y}")
            self.win.deiconify()
        except Exception:
            pass

    def _schedule_auto_hide(self) -> None:
        self._cancel_hide_timer()
        if self.enabled and self.auto_hide_sec > 0 and self.master:
            try:
                self._hide_after_id = self.master.after(int(self.auto_hide_sec * 1000), self._do_auto_hide)
            except Exception:
                self._hide_after_id = None

    def _cancel_hide_timer(self) -> None:
        if self._hide_after_id and self.master:
            try:
                self.master.after_cancel(self._hide_after_id)
            except Exception:
                pass
            self._hide_after_id = None

    def _do_auto_hide(self) -> None:
        self._hide_after_id = None
        if self.enabled and self.auto_hide_sec > 0:
            self._temp_hidden = True
            self._withdraw()

    def _withdraw(self) -> None:
        if self.win and self.win.winfo_exists():
            try:
                self.win.withdraw()
            except Exception:
                pass

    def destroy(self) -> None:
        self._cancel_hide_timer()
        if self.win and self.win.winfo_exists():
            try:
                self.win.destroy()
            except Exception:
                pass
        self.win = None
