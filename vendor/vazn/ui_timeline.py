"""Interactive Moments Timeline & Seekbar widget for VAZN."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple
import tkinter as tk
import customtkinter as ctk

from sync_engine import SyncedMoment


# Semantic icon + color mapping per normalized event type
EVENT_VISUALS: Dict[str, Tuple[str, str]] = {
    "goal": ("⚽", "#22c55e"),
    "penalty_goal": ("⚽", "#16a34a"),
    "own_goal": ("🔴", "#ef4444"),
    "missed_penalty": ("❌", "#f87171"),
    "yellow_card": ("🟨", "#eab308"),
    "red_card": ("🟥", "#dc2626"),
    "second_yellow": ("🟨🟥", "#ef4444"),
    "substitution": ("🔄", "#38bdf8"),
    "var": ("📺", "#a855f7"),
    "chance": ("🎯", "#fb923c"),
    "foul": ("⚠️", "#f59e0b"),
    "period_start": ("▶️", "#94a3b8"),
    "period_end": ("⏹️", "#94a3b8"),
    "half_time": ("⏸️", "#94a3b8"),
    "three_pointer": ("🏀", "#22c55e"),
    "timeout": ("⏱️", "#38bdf8"),
    "technical_foul": ("🟨", "#ef4444"),
    "lead_change": ("🔀", "#f97316"),
    "break_point": ("🎾", "#22c55e"),
    "set_won": ("🏆", "#38bdf8"),
    "tiebreak": ("⚡", "#a855f7"),
    "medical_timeout": ("🩺", "#f87171"),
    "home_run": ("⚾", "#22c55e"),
    "run": ("🏃", "#4ade80"),
    "pitcher_change": ("🔄", "#38bdf8"),
    "wicket": ("🏏", "#ef4444"),
    "boundary_4": ("4️⃣", "#38bdf8"),
    "boundary_6": ("6️⃣", "#22c55e"),
    "milestone_50_100": ("🏅", "#a855f7"),
    "drs_review": ("📺", "#a855f7"),
    "pit_stop": ("🛞", "#38bdf8"),
    "safety_car": ("🚨", "#f97316"),
    "flag": ("🏁", "#ef4444"),
    "overtake": ("⚡", "#22c55e"),
    "fast_lap": ("⏱️", "#a855f7"),
    "penalty": ("⚠️", "#ef4444"),
    "dnf": ("💥", "#dc2626"),
    "try": ("🏉", "#22c55e"),
    "conversion": ("🎯", "#4ade80"),
    "touchdown": ("🏈", "#22c55e"),
    "field_goal": ("🥅", "#4ade80"),
    "turnover": ("🔄", "#ef4444"),
    "sack": ("💥", "#f97316"),
    "powerplay": ("⚡", "#38bdf8"),
    "shootout": ("🥅", "#a855f7"),
    "two_min": ("⏱️", "#f59e0b"),
    "knockdown": ("🥊", "#ef4444"),
    "takedown": ("🤼", "#38bdf8"),
    "finish": ("🏆", "#22c55e"),
    "180": ("🎯", "#22c55e"),
    "high_checkout": ("🔥", "#a855f7"),
    "nine_darter": ("💎", "#22c55e"),
    "birdie": ("🐦", "#22c55e"),
    "eagle": ("🦅", "#38bdf8"),
    "bogey": ("⚠️", "#f87171"),
    "hole_in_one": ("⛳", "#a855f7"),
    "other": ("📌", "#cbd5e1"),
}

FILTER_CATEGORIES: Dict[str, Optional[set]] = {
    "Tutti": None,
    "Gol/Punti": {
        "goal", "penalty_goal", "own_goal", "missed_penalty", "three_pointer",
        "home_run", "run", "boundary_4", "boundary_6", "try", "conversion",
        "touchdown", "field_goal", "180", "high_checkout", "nine_darter",
        "birdie", "eagle", "hole_in_one", "finish", "set_won", "break_point",
    },
    "Cartellini/Falli": {
        "yellow_card", "red_card", "second_yellow", "foul", "technical_foul",
        "penalty", "two_min", "wicket", "turnover", "sack", "dnf", "flag", "safety_car",
    },
    "Sost./Box/Pit": {
        "substitution", "pitcher_change", "pit_stop", "timeout", "medical_timeout",
        "powerplay", "overtake", "fast_lap", "knockdown", "takedown",
    },
    "VAR/Review/Fasi": {
        "var", "drs_review", "period_start", "period_end", "half_time", "tiebreak", "shootout",
    },
}


def moment_visual_spec(moment: SyncedMoment) -> Tuple[str, str, int]:
    """Return (icon, hex_color, marker_height_px) for a SyncedMoment."""
    ev = moment.event or {}
    ev_type = str(ev.get("type") or "other")
    icon, color = EVENT_VISUALS.get(ev_type, EVENT_VISUALS["other"])
    imp = int(ev.get("importance") or 1)
    imp = max(1, min(3, imp))
    height_map = {1: 12, 2: 18, 3: 24}
    h = height_map[imp]
    if moment.voided:
        return ("🚫", "#64748b", 12)
    if not moment.in_dvr_buffer:
        return (icon, "#475569", h)
    return (icon, color, h)


def format_clock_label(ev: Dict[str, Any]) -> str:
    clk = ev.get("matchClock") or {}
    minute = clk.get("minute")
    added = clk.get("added")
    period = clk.get("period") or ""
    if minute is not None:
        if added:
            return f"{minute}+{added}'"
        return f"{minute}'"
    return str(period)


def get_accessible_label(moment: SyncedMoment) -> str:
    ev = moment.event or {}
    clk_str = format_clock_label(ev)
    player = ev.get("player") or ""
    desc = ev.get("description") or ev.get("type") or "Evento"
    parts = [p for p in [clk_str, player, desc] if p]
    label = " - ".join(parts)
    if moment.voided:
        label += " (Annullato dal VAR)"
    elif not moment.in_dvr_buffer:
        label += " (Non disponibile nel buffer)"
    return label


def filter_moments(
    moments: List[SyncedMoment],
    type_category: str = "Tutti",
    team_filter: str = "all",
    show_out_of_buffer: bool = False,
) -> List[SyncedMoment]:
    """Filter moments by event category, team side ('all'|'home'|'away'), and buffer state."""
    allowed_types = FILTER_CATEGORIES.get(type_category)
    out: List[SyncedMoment] = []
    for m in moments:
        ev = m.event or {}
        if allowed_types is not None and ev.get("type") not in allowed_types:
            continue
        if team_filter in ("home", "away"):
            ev_team = ev.get("team")
            if ev_team and ev_team != team_filter:
                continue
            if not ev_team:
                continue
        if not show_out_of_buffer and not m.in_dvr_buffer:
            continue
        out.append(m)
    return out


@dataclass
class MomentCluster:
    x_px: float
    x_frac: float
    moments: List[SyncedMoment]
    max_importance: int
    primary_color: str
    primary_icon: str
    any_in_buffer: bool
    has_only_voided: bool


def cluster_moments(
    moments: List[SyncedMoment],
    total_duration_sec: float,
    track_width_px: float,
    min_gap_px: float = 16.0,
) -> List[MomentCluster]:
    """Group temporally adjacent SyncedMoments within min_gap_px into expandable clusters."""
    dur = max(1.0, float(total_duration_sec))
    width = max(40.0, float(track_width_px))

    placed: List[Tuple[float, float, SyncedMoment]] = []
    for m in moments:
        if not m.in_dvr_buffer or m.video_time_sec is None or float(m.video_time_sec) < -2.0:
            continue
        clamped = max(0.0, min(dur, float(m.video_time_sec)))
        frac = clamped / dur
        x_px = frac * width
        placed.append((x_px, frac, m))

    placed.sort(key=lambda item: item[0])
    if not placed:
        return []

    raw_groups: List[List[Tuple[float, float, SyncedMoment]]] = [[placed[0]]]
    for item in placed[1:]:
        last_group = raw_groups[-1]
        if abs(item[0] - last_group[-1][0]) <= min_gap_px:
            last_group.append(item)
        else:
            raw_groups.append([item])

    clusters: List[MomentCluster] = []
    for grp in raw_groups:
        grp_moments = [it[2] for it in grp]
        # Highest importance non-voided item picks primary visual
        ranked = sorted(
            grp_moments,
            key=lambda mm: (
                0 if mm.voided else 1,
                1 if mm.in_dvr_buffer else 0,
                int((mm.event or {}).get("importance") or 1),
            ),
            reverse=True,
        )
        lead = ranked[0]
        icon, color, _ = moment_visual_spec(lead)
        max_imp = max(int((mm.event or {}).get("importance") or 1) for mm in grp_moments)
        avg_x = sum(it[0] for it in grp) / len(grp)
        avg_frac = sum(it[1] for it in grp) / len(grp)
        clusters.append(
            MomentCluster(
                x_px=avg_x,
                x_frac=avg_frac,
                moments=grp_moments,
                max_importance=max(1, min(3, max_imp)),
                primary_color=color,
                primary_icon=icon,
                any_in_buffer=any(mm.in_dvr_buffer and not mm.voided for mm in grp_moments),
                has_only_voided=all(mm.voided for mm in grp_moments),
            )
        )
    return clusters


class MomentsTimelineBar(ctk.CTkFrame):
    """Touch-friendly DVR seekbar with Moments Timeline markers, clusters, filters & sync slider."""

    def __init__(
        self,
        master: Any,
        on_seek: Optional[Callable[[float], None]] = None,
        on_jump_live: Optional[Callable[[], None]] = None,
        on_offset_change: Optional[Callable[[float], None]] = None,
        on_anchor_set: Optional[Callable[[str], None]] = None,
        on_antisp_change: Optional[Callable[[bool], None]] = None,
        on_moment_click: Optional[Callable[[SyncedMoment], None]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            master,
            fg_color="#11132B",
            corner_radius=12,
            border_width=1,
            border_color="#292747",
            **kwargs,
        )
        self.on_seek = on_seek
        self.on_jump_live = on_jump_live
        self.on_offset_change = on_offset_change
        self.on_anchor_set = on_anchor_set
        self.on_antisp_change = on_antisp_change
        self.on_moment_click = on_moment_click

        self._all_moments: List[SyncedMoment] = []
        self._clusters: List[MomentCluster] = []
        self._current_sec: float = 0.0
        self._duration_sec: float = 60.0
        self._is_dragging: bool = False
        self._focused_idx: int = -1
        self._hover_cluster_idx: int = -1

        self._type_filter = "Tutti"
        self._team_filter = "all"
        self._home_name = "Casa"
        self._away_name = "Ospite"
        self._anti_spoiler = True
        self._offset_sec = 0.0

        self._tooltip_win: Optional[tk.Toplevel] = None
        self._cluster_popup: Optional[tk.Toplevel] = None

        self._build_ui()

    def _build_ui(self) -> None:
        # Top control strip: time, Live button, filters, Sync slider, Anchor
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=8, pady=(6, 2))

        self.lbl_time = ctk.CTkLabel(
            top, text="DVR 00:00 / 00:00", font=("Segoe UI", 11, "bold"), text_color="#F4F2FF"
        )
        self.lbl_time.pack(side="left", padx=(0, 8))

        self.btn_live = ctk.CTkButton(
            top,
            text="🔴 DIRETTA",
            width=82,
            height=26,
            corner_radius=8,
            fg_color="#7838FF",
            hover_color="#963FFF",
            text_color="#FFFFFF",
            border_width=1,
            border_color="#B58AFF",
            font=("Segoe UI", 10, "bold"),
            command=self._handle_live_click,
        )
        self.btn_live.pack(side="left", padx=(0, 8))

        self.opt_type = ctk.CTkOptionMenu(
            top,
            values=list(FILTER_CATEGORIES.keys()),
            width=118,
            height=26,
            corner_radius=8,
            fg_color="#1B1D3A",
            button_color="#29264C",
            button_hover_color="#3A3569",
            dropdown_fg_color="#14162D",
            dropdown_hover_color="#29264C",
            dropdown_text_color="#F4F2FF",
            text_color="#F4F2FF",
            font=("Segoe UI", 11),
            command=self._on_type_filter_changed,
        )
        self.opt_type.set("Tutti")
        self.opt_type.pack(side="left", padx=(0, 6))

        self.opt_team = ctk.CTkOptionMenu(
            top,
            values=["Tutte le squadre", "Casa", "Ospite"],
            width=130,
            height=26,
            corner_radius=8,
            fg_color="#1B1D3A",
            button_color="#29264C",
            button_hover_color="#3A3569",
            dropdown_fg_color="#14162D",
            dropdown_hover_color="#29264C",
            dropdown_text_color="#F4F2FF",
            text_color="#F4F2FF",
            font=("Segoe UI", 11),
            command=self._on_team_filter_changed,
        )
        self.opt_team.set("Tutte le squadre")
        self.opt_team.pack(side="left", padx=(0, 8))

        # Right side controls: Anti-spoiler + Anchor + Sync slider
        self.var_antisp = tk.BooleanVar(value=True)
        self.chk_antisp = ctk.CTkCheckBox(
            top,
            text="No Spoiler",
            variable=self.var_antisp,
            width=80,
            checkbox_width=16,
            checkbox_height=16,
            corner_radius=6,
            fg_color="#7838FF",
            hover_color="#963FFF",
            border_color="#6E35E8",
            text_color="#F4F2FF",
            font=("Segoe UI", 11),
            command=self._on_antisp_toggled,
        )
        self.chk_antisp.pack(side="right", padx=(6, 0))

        self.btn_anchor = ctk.CTkButton(
            top,
            text="⚓ Ancora",
            width=74,
            height=26,
            corner_radius=8,
            fg_color="#1B1D3A",
            hover_color="#29264C",
            text_color="#F4F2FF",
            border_width=1,
            border_color="#292747",
            font=("Segoe UI", 10),
            command=self._open_anchor_menu,
        )
        self.btn_anchor.pack(side="right", padx=(6, 0))

        self.lbl_sync = ctk.CTkLabel(
            top, text="Sincronizza: +0s", font=("Segoe UI", 10), text_color="#A4A3BC", width=95
        )
        self.lbl_sync.pack(side="right", padx=(4, 4))

        self.slider_sync = ctk.CTkSlider(
            top,
            from_=-120,
            to=120,
            number_of_steps=240,
            width=120,
            height=16,
            fg_color="#29264C",
            progress_color="#963FFF",
            button_color="#7838FF",
            button_hover_color="#B58AFF",
            command=self._on_slider_moved,
        )
        self.slider_sync.set(0)
        self.slider_sync.pack(side="right", padx=(2, 2))

        # Canvas Seekbar + Moments (>=44px height for mobile/touch target accessibility)
        self.canvas = tk.Canvas(
            self,
            height=46,
            bg="#0E1024",
            highlightthickness=1,
            highlightbackground="#292747",
            takefocus=1,
            cursor="hand2",
        )
        self.canvas.pack(fill="x", padx=8, pady=(2, 6))

        self.canvas.bind("<Configure>", lambda _e: self._redraw())
        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Motion>", self._on_canvas_motion)
        self.canvas.bind("<Leave>", lambda _e: self._hide_tooltip())
        self.canvas.bind("<Left>", lambda _e: self._step_focus(-1))
        self.canvas.bind("<Right>", lambda _e: self._step_focus(1))
        self.canvas.bind("<Return>", lambda _e: self._activate_focused())
        self.canvas.bind("<space>", lambda _e: self._activate_focused())

    def set_teams(self, home_name: str, away_name: str) -> None:
        self._home_name = (home_name or "Casa")[:18]
        self._away_name = (away_name or "Ospite")[:18]
        vals = ["Tutte le squadre", self._home_name, self._away_name]
        self.opt_team.configure(values=vals)
        if self._team_filter == "all":
            self.opt_team.set("Tutte le squadre")
        elif self._team_filter == "home":
            self.opt_team.set(self._home_name)
        else:
            self.opt_team.set(self._away_name)

    def set_sync_offset(self, offset_sec: float) -> None:
        self._offset_sec = max(-120.0, min(120.0, float(offset_sec)))
        self.slider_sync.set(self._offset_sec)
        sign = "+" if self._offset_sec >= 0 else ""
        self.lbl_sync.configure(text=f"Sincronizza: {sign}{int(round(self._offset_sec))}s")

    def _format_time_label(self, cur_sec: float, dur_sec: float, lag_sec: float, is_live: bool = False) -> str:
        if is_live or lag_sec <= 0.5:
            return f"DVR {self._fmt_mmss(dur_sec)} / {self._fmt_mmss(dur_sec)} • LIVE"
        return f"DVR {self._fmt_mmss(cur_sec)} / {self._fmt_mmss(dur_sec)} (-{self._fmt_mmss(lag_sec)})"

    def update_state(
        self,
        moments: List[SyncedMoment],
        current_sec: float,
        duration_sec: float,
        fixed_lag_sec: Optional[float] = None,
        is_live: Optional[bool] = None,
    ) -> None:
        self._all_moments = list(moments or [])
        self._duration_sec = max(1.0, float(duration_sec or 1.0))
        if self._is_dragging:
            self._redraw()
            return

        live_mode = bool(is_live) if is_live is not None else (fixed_lag_sec is not None and fixed_lag_sec <= 0.5)
        if live_mode:
            self._current_sec = self._duration_sec
            lag = 0.0
        else:
            self._current_sec = max(0.0, min(self._duration_sec, float(current_sec or 0.0)))
            lag = max(0.0, float(fixed_lag_sec)) if fixed_lag_sec is not None else max(0.0, self._duration_sec - self._current_sec)

        self.lbl_time.configure(text=self._format_time_label(self._current_sec, self._duration_sec, lag, is_live=live_mode))
        if live_mode or lag <= 0.5:
            self.btn_live.configure(text="🔴 IN DIRETTA", fg_color="#dc2626")
        else:
            self.btn_live.configure(text="🔴 VAI LIVE", fg_color="#991b1b")
        self._redraw()

    @staticmethod
    def _fmt_mmss(sec: float) -> str:
        s = max(0, int(round(sec)))
        m, ss = divmod(s, 60)
        h, mm = divmod(m, 60)
        return f"{h:d}:{mm:02d}:{ss:02d}" if h else f"{mm:02d}:{ss:02d}"

    def _on_type_filter_changed(self, choice: str) -> None:
        self._type_filter = choice
        self._focused_idx = -1
        self._redraw()

    def _on_team_filter_changed(self, choice: str) -> None:
        if choice == self._home_name or choice == "Casa":
            self._team_filter = "home"
        elif choice == self._away_name or choice == "Ospite":
            self._team_filter = "away"
        else:
            self._team_filter = "all"
        self._focused_idx = -1
        self._redraw()

    def _on_antisp_toggled(self) -> None:
        self._anti_spoiler = bool(self.var_antisp.get())
        if self.on_antisp_change:
            self.on_antisp_change(self._anti_spoiler)

    def _on_slider_moved(self, val: float) -> None:
        self._offset_sec = float(val)
        sign = "+" if self._offset_sec >= 0 else ""
        self.lbl_sync.configure(text=f"Sincronizza: {sign}{int(round(self._offset_sec))}s")
        if self.on_offset_change:
            self.on_offset_change(self._offset_sec)

    def _handle_live_click(self) -> None:
        if self.on_jump_live:
            self.on_jump_live()

    def _open_anchor_menu(self) -> None:
        menu = tk.Menu(self, tearoff=0, bg="#1e293b", fg="#f8fafc", activebackground="#ef4444")
        for period, label in [
            ("1H", "Calcio d'inizio / Inizio 1° Tempo (ora video)"),
            ("2H", "Inizio 2° Tempo (ora video)"),
            ("Q1", "Inizio Q1 / P1 / Set 1 (ora video)"),
            ("Q2", "Inizio Q2 / P2 / Set 2 (ora video)"),
            ("Q3", "Inizio Q3 / P3 / Set 3 (ora video)"),
        ]:
            menu.add_command(
                label=label,
                command=lambda p=period: self.on_anchor_set(p) if self.on_anchor_set else None,
            )
        bx = self.btn_anchor.winfo_rootx()
        by = self.btn_anchor.winfo_rooty() + self.btn_anchor.winfo_height()
        menu.tk_popup(bx, by)

    def _track_bounds(self) -> Tuple[float, float, float]:
        w = max(80.0, float(self.canvas.winfo_width() or 600))
        pad = 14.0
        return pad, w - pad, max(40.0, w - 2 * pad)

    def _redraw(self) -> None:
        self.canvas.delete("all")
        x0, x1, tw = self._track_bounds()
        cy = 32.0

        # Background seekbar track
        self.canvas.create_line(x0, cy, x1, cy, width=6, fill="#29264C", capstyle="round")

        # Progress fill (violet glow halo + bright core)
        frac = max(0.0, min(1.0, self._current_sec / max(1.0, self._duration_sec)))
        px = x0 + frac * tw
        if px > x0 + 1:
            self.canvas.create_line(x0, cy, px, cy, width=10, fill="#3D1F8A", capstyle="round")
        self.canvas.create_line(x0, cy, px, cy, width=5, fill="#963FFF", capstyle="round")

        filtered = filter_moments(
            self._all_moments,
            type_category=self._type_filter,
            team_filter=self._team_filter,
            show_out_of_buffer=False,
        )
        self._clusters = cluster_moments(filtered, self._duration_sec, tw, min_gap_px=16.0)

        # Draw markers above the seekbar track
        for idx, cl in enumerate(self._clusters):
            mx = x0 + cl.x_frac * tw
            lead = cl.moments[0]
            _icon, color, mh = moment_visual_spec(lead)
            if len(cl.moments) > 1:
                color = cl.primary_color
                mh = {1: 14, 2: 19, 3: 24}[cl.max_importance]

            is_focused = (idx == self._focused_idx)
            is_hover = (idx == self._hover_cluster_idx)
            y_top = cy - 4 - mh
            y_bot = cy - 4

            # Marker stem (thicker & brighter on hover/focus)
            stem_w = 5 if (is_focused or is_hover) else 3
            self.canvas.create_line(mx, y_bot, mx, y_top, width=stem_w, fill=color, capstyle="round")

            if is_focused:
                self.canvas.create_oval(
                    mx - 8, y_top - 8, mx + 8, y_top + 8, outline="#B58AFF", width=2
                )

            if len(cl.moments) > 1:
                # Expandable cluster badge
                badge_r = 9
                self.canvas.create_oval(
                    mx - badge_r, y_top - badge_r, mx + badge_r, y_top + badge_r,
                    fill="#1B1D3A", outline=color, width=2,
                )
                self.canvas.create_text(
                    mx, y_top, text=f"+{len(cl.moments)}", fill="#F4F2FF", font=("Segoe UI", 8, "bold")
                )
            else:
                self.canvas.create_text(
                    mx, y_top - 4, text=cl.primary_icon, fill="#F4F2FF", font=("Segoe UI", 9)
                )

        # Playhead knob with soft violet glow ring
        self.canvas.create_oval(px - 9, cy - 9, px + 9, cy + 9, fill="", outline="#7838FF", width=2)
        self.canvas.create_oval(px - 6, cy - 6, px + 6, cy + 6, fill="#963FFF", outline="#F4F2FF", width=1.5)

    def _hit_cluster_index(self, x: float) -> int:
        x0, _x1, tw = self._track_bounds()
        best_idx = -1
        best_dist = 13.0  # >=26px touch diameter
        for idx, cl in enumerate(self._clusters):
            mx = x0 + cl.x_frac * tw
            d = abs(x - mx)
            if d <= best_dist:
                best_dist = d
                best_idx = idx
        return best_idx

    def _x_to_sec(self, x: float) -> float:
        x0, x1, tw = self._track_bounds()
        frac = max(0.0, min(1.0, (x - x0) / max(1.0, tw)))
        return frac * self._duration_sec

    def _on_canvas_motion(self, event: tk.Event) -> None:
        if self._is_dragging:
            return
        # Markers occupy upper band or close proximity above seek line
        idx = self._hit_cluster_index(event.x) if event.y <= 34 else -1
        if idx != self._hover_cluster_idx:
            self._hover_cluster_idx = idx
            self._redraw()
        if idx >= 0:
            self._show_tooltip_for_cluster(self._clusters[idx], event.x_root, event.y_root)
        else:
            self._hide_tooltip()

    def _on_canvas_click(self, event: tk.Event) -> None:
        self.canvas.focus_set()
        self._close_cluster_popup()
        if event.y <= 31:
            idx = self._hit_cluster_index(event.x)
            if idx >= 0:
                self._focused_idx = idx
                self._activate_cluster(self._clusters[idx], event.x_root, event.y_root)
                self._redraw()
                return
        self._is_dragging = True
        self._current_sec = self._x_to_sec(event.x)
        drag_lag = max(0.0, round(self._duration_sec - self._current_sec))
        self.lbl_time.configure(
            text=self._format_time_label(self._current_sec, self._duration_sec, drag_lag, is_live=(drag_lag <= 2.5))
        )
        self._redraw()

    def _on_canvas_drag(self, event: tk.Event) -> None:
        if not self._is_dragging:
            return
        self._current_sec = self._x_to_sec(event.x)
        drag_lag = max(0.0, round(self._duration_sec - self._current_sec))
        self.lbl_time.configure(
            text=self._format_time_label(self._current_sec, self._duration_sec, drag_lag, is_live=(drag_lag <= 2.5))
        )
        self._redraw()

    def _on_canvas_release(self, event: tk.Event) -> None:
        if not self._is_dragging:
            return
        self._is_dragging = False
        target = self._x_to_sec(event.x)
        self._current_sec = target
        self._redraw()
        if self.on_seek:
            self.on_seek(target)

    def _step_focus(self, delta: int) -> None:
        if not self._clusters:
            return
        if self._focused_idx < 0:
            self._focused_idx = 0 if delta > 0 else len(self._clusters) - 1
        else:
            self._focused_idx = (self._focused_idx + delta) % len(self._clusters)
        cl = self._clusters[self._focused_idx]
        x0, _x1, tw = self._track_bounds()
        mx = x0 + cl.x_frac * tw
        rx = self.canvas.winfo_rootx() + int(mx)
        ry = self.canvas.winfo_rooty()
        self._show_tooltip_for_cluster(cl, rx, ry)
        self._redraw()

    def _activate_focused(self) -> None:
        if 0 <= self._focused_idx < len(self._clusters):
            cl = self._clusters[self._focused_idx]
            x0, _x1, tw = self._track_bounds()
            mx = x0 + cl.x_frac * tw
            self._activate_cluster(cl, self.canvas.winfo_rootx() + int(mx), self.canvas.winfo_rooty())

    def _activate_cluster(self, cl: MomentCluster, rx: int, ry: int) -> None:
        if len(cl.moments) == 1:
            m = cl.moments[0]
            if self.on_moment_click:
                self.on_moment_click(m)
            return
        self._open_cluster_popup(cl, rx, ry)

    def _show_tooltip_for_cluster(self, cl: MomentCluster, rx: int, ry: int) -> None:
        self._hide_tooltip()
        lines = [get_accessible_label(m) for m in cl.moments[:4]]
        if len(cl.moments) > 4:
            lines.append(f"... e altri {len(cl.moments) - 4} eventi (clicca per espandere)")
        txt = "\n".join(lines)

        win = tk.Toplevel(self)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#14162D", highlightbackground="#7838FF", highlightthickness=1)
        lbl = tk.Label(
            win,
            text=txt,
            justify="left",
            bg="#14162D",
            fg="#F4F2FF",
            padx=8,
            pady=5,
            bd=0,
            font=("Segoe UI", 9),
        )
        lbl.pack()
        win.update_idletasks()
        win.geometry(f"+{max(0, rx - 60)}+{max(0, ry - win.winfo_reqheight() - 10)}")
        self._tooltip_win = win

    def _hide_tooltip(self) -> None:
        if self._tooltip_win is not None:
            try:
                self._tooltip_win.destroy()
            except Exception:
                pass
            self._tooltip_win = None

    def _open_cluster_popup(self, cl: MomentCluster, rx: int, ry: int) -> None:
        self._close_cluster_popup()
        self._hide_tooltip()
        win = tk.Toplevel(self)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#14162D", highlightbackground="#7838FF", highlightthickness=1)

        hdr = tk.Frame(win, bg="#1B1D3A")
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text=f"Eventi vicini ({len(cl.moments)})",
            bg="#1B1D3A",
            fg="#F4F2FF",
            font=("Segoe UI", 9, "bold"),
            padx=8,
            pady=4,
        ).pack(side="left")
        tk.Button(
            hdr,
            text="✕",
            bg="#1B1D3A",
            fg="#A4A3BC",
            activebackground="#29264C",
            activeforeground="#F4F2FF",
            bd=0,
            command=self._close_cluster_popup,
        ).pack(side="right", padx=4)

        for m in cl.moments:
            icon, _c, _h = moment_visual_spec(m)
            text = f"{icon} {get_accessible_label(m)}"
            enabled = m.in_dvr_buffer and not m.voided
            btn = tk.Button(
                win,
                text=text,
                anchor="w",
                bg="#14162D",
                fg="#F4F2FF" if enabled else "#6C6A88",
                activebackground="#29264C",
                activeforeground="#FFFFFF",
                bd=0,
                padx=8,
                pady=4,
                font=("Segoe UI", 9),
                command=lambda mm=m: (self._close_cluster_popup(), self.on_moment_click and self.on_moment_click(mm)),
            )
            btn.pack(fill="x")

        win.update_idletasks()
        win.geometry(f"+{max(0, rx - 80)}+{max(0, ry - win.winfo_reqheight() - 12)}")
        win.bind("<Escape>", lambda _e: self._close_cluster_popup())
        self._cluster_popup = win

    def _close_cluster_popup(self) -> None:
        if self._cluster_popup is not None:
            try:
                self._cluster_popup.destroy()
            except Exception:
                pass
            self._cluster_popup = None

    def destroy(self) -> None:
        self._hide_tooltip()
        self._close_cluster_popup()
        super().destroy()
