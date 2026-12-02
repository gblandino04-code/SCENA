"""Single-Screen Compact VAZN Home View (Zero vertical scrollbar across desktop resolutions).

Adapts cleanly to window height (`compact` profile for <= 940px tall windows like 1520x880,
1536x864, 1366x768, 1100x680; `large` profile for 1920x1080) so Hero (with live right-side
PiP when a match is active), 4 Quick Cards, 6 Upcoming Events, Categorie Preferite, and
Da non perdere! ALL fit on one screen without scrolling.
"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Set

import customtkinter as ctk
from PIL import ImageTk

from match_ranking import is_italian_match, select_featured_dont_miss_match
from ui_theme_tokens import (
    R_MD,
    R_SM,
    R_XL,
    TOK_ACCENT,
    TOK_ACCENT_SOFT,
    TOK_BG_APP,
    TOK_CHEVRON,
    TOK_COMP_TEXT,
    TOK_LIVE,
    TOK_PRIMARY,
    TOK_STROKE,
    TOK_SURFACE,
    TOK_SURFACE_BADGE,
    TOK_SURFACE_HOVER,
    TOK_SURFACE_PILL,
    TOK_TEXT_0,
    TOK_TEXT_2,
    TOK_TEXT_3,
    TOK_TEXT_4,
    get_missing_crest_tk,
    get_sport_png_tk,
    get_ui_icon_tk,
    px_font,
    render_app_bg_slice,
    render_gradient_box,
    render_hero_banner,
    render_live_card_thumb,
    render_vertical_accent_bar,
)

_IT_WEEKDAYS = ("Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom")
_IT_MONTHS = ("gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic")


def _format_day_label(match_date_ms: int) -> str:
    if not match_date_ms:
        return "Oggi"
    try:
        dt = datetime.fromtimestamp(match_date_ms / 1000.0)
        today = datetime.now().date()
        delta = (dt.date() - today).days
        if delta == 0:
            return "Oggi"
        if delta == 1:
            return "Domani"
        return f"{_IT_WEEKDAYS[dt.weekday()]} {dt.day} {_IT_MONTHS[dt.month - 1]}"
    except Exception:
        return "Oggi"


def _rrect_pts(x0: float, y0: float, x1: float, y1: float, r: float):
    r = max(2.0, min(float(r), (x1 - x0) / 2.0, (y1 - y0) / 2.0))
    return (
        x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
        x1, y1 - r, x1, y1, x1 - r, y1,
        x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
    )


def _truncate_px(font_obj: tkfont.Font, text: str, max_px: int) -> str:
    s = str(text or "")
    if not s or max_px <= 16:
        return ""
    if font_obj.measure(s) <= max_px:
        return s
    ell = "…"
    ew = font_obj.measure(ell)
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font_obj.measure(s[:mid]) + ew <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip() + ell if lo > 0 else ""


_PROFILES: Dict[str, Dict[str, int]] = {
    "compact": {
        "top_glow": 8,
        "hero_h": 148,
        "hero_title_y": 20,
        "hero_title_px": 34,
        "hero_sub_y": 60,
        "hero_sub_px": 17,
        "hero_cta_y": 94,
        "hero_cta_w": 162,
        "hero_cta_h": 40,
        "pip_w": 208,
        "pip_h": 128,
        "pip_pad_r": 14,
        "pip_vid_h": 88,
        "pip_btn_h": 26,
        "gap1": 10,
        "qc_h": 60,
        "qc_gap": 16,
        "qc_ico": 26,
        "qc_px": 15,
        "gap2": 10,
        "hdr_h": 32,
        "hdr_gap": 6,
        "hdr_px": 20,
        "row_h": 48,
        "row_gap": 6,
        "crest_sz": 32,
        "avv_w": 90,
        "avv_h": 32,
        "right_w": 336,
        "right_gap": 24,
        "cat_h": 192,
        "cat_hdr_pad": 10,
        "cat_row_h": 34,
        "cat_row_gap": 4,
        "cat_ico": 22,
        "live_gap": 10,
        "live_h": 154,
        "live_thumb_w": 296,
        "live_thumb_h": 66,
        "bot_pad": 8,
    },
    "large": {
        "top_glow": 16,
        "hero_h": 188,
        "hero_title_y": 30,
        "hero_title_px": 40,
        "hero_sub_y": 78,
        "hero_sub_px": 20,
        "hero_cta_y": 122,
        "hero_cta_w": 178,
        "hero_cta_h": 46,
        "pip_w": 262,
        "pip_h": 162,
        "pip_pad_r": 18,
        "pip_vid_h": 116,
        "pip_btn_h": 30,
        "gap1": 16,
        "qc_h": 76,
        "qc_gap": 22,
        "qc_ico": 32,
        "qc_px": 17,
        "gap2": 16,
        "hdr_h": 40,
        "hdr_gap": 8,
        "hdr_px": 23,
        "row_h": 56,
        "row_gap": 8,
        "crest_sz": 36,
        "avv_w": 98,
        "avv_h": 36,
        "right_w": 372,
        "right_gap": 34,
        "cat_h": 236,
        "cat_hdr_pad": 14,
        "cat_row_h": 40,
        "cat_row_gap": 5,
        "cat_ico": 26,
        "live_gap": 14,
        "live_h": 174,
        "live_thumb_w": 328,
        "live_thumb_h": 76,
        "bot_pad": 14,
    },
}


class VaznHomeView(tk.Frame):
    """Single-screen VAZN Home view (no vertical scrollbar needed)."""

    def __init__(
        self,
        master: Any,
        on_navigate: Callable[[str], None],
        on_select_sport: Callable[[int], None],
        on_open_match: Callable[[Dict[str, Any]], None],
        on_toggle_remind: Callable[[Dict[str, Any]], bool],
        on_edit_favorites: Callable[[], None],
        request_badge_photo: Callable[..., Any],
        get_reminded_ids: Callable[[], Set[Any]],
        upcoming_filter: str = "italy",
        on_change_upcoming_filter: Optional[Callable[[str], None]] = None,
        is_favorite_fn: Optional[Callable[[Dict[str, Any]], bool]] = None,
        on_return_to_match: Optional[Callable[[], None]] = None,
        on_close_match: Optional[Callable[[], None]] = None,
        on_profile_rebuilt: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.on_navigate = on_navigate
        self.on_select_sport = on_select_sport
        self.on_open_match = on_open_match
        self.on_toggle_remind = on_toggle_remind
        self.on_edit_favorites = on_edit_favorites
        self.request_badge_photo = request_badge_photo
        self.get_reminded_ids = get_reminded_ids
        self.on_change_upcoming_filter = on_change_upcoming_filter
        self.is_favorite_fn = is_favorite_fn
        self.on_return_to_match = on_return_to_match
        self.on_close_match = on_close_match
        self.on_profile_rebuilt = on_profile_rebuilt

        self._profile_name: str = "compact"
        self._m: Dict[str, int] = dict(_PROFILES["compact"])
        self._upcoming_filter: str = "italy" if str(upcoming_filter).lower() == "italy" else "all"
        self._all_catalog_cache: List[Dict[str, Any]] = []
        self._upcoming_matches: List[Dict[str, Any]] = []
        self._live_match: Optional[Dict[str, Any]] = None
        self._active_pip_match: Optional[Dict[str, Any]] = None
        self._sport_counts: Dict[int, int] = {1: 0, 2: 0, 3: 0, 90: 0}
        self._right_col_visible: bool = True
        self._up_sw_btns: Dict[str, ctk.CTkButton] = {}

        self._hero_last_w: int = 0
        self._hero_img_ref: Optional[ImageTk.PhotoImage] = None
        self._cta_img_norm: Optional[ImageTk.PhotoImage] = None
        self._cta_img_hov: Optional[ImageTk.PhotoImage] = None
        self._live_thumb_ref: Optional[ImageTk.PhotoImage] = None
        self._avvisa_img_norm: Optional[ImageTk.PhotoImage] = None
        self._avvisa_img_hov: Optional[ImageTk.PhotoImage] = None
        self._cat_count_lbls: Dict[int, tk.Label] = {}
        self._row_canvases: List[tk.Canvas] = []
        self._quick_canvases: List[tk.Canvas] = []
        self._live_card_built_mid: Any = None
        self._last_render_sig: Any = None

        self._build_sections()

    def _rebuild_for_profile(self, prof_name: str) -> None:
        if prof_name == self._profile_name:
            return
        self._profile_name = prof_name
        self._m = dict(_PROFILES[prof_name])
        for w in self.winfo_children():
            w.destroy()
        self._hero_last_w = 0
        self._cat_count_lbls = {}
        self._row_canvases = []
        self._quick_canvases = []
        self._live_card_built_mid = None
        self._last_render_sig = None
        self._build_sections()
        if not self._right_col_visible:
            self.right_col.pack_forget()
        for sid, val in self._sport_counts.items():
            lbl = self._cat_count_lbls.get(sid)
            if lbl and lbl.winfo_exists():
                lbl.configure(text=str(val))
        self._render_upcoming_rows()
        self._render_live_now_card(force=True)
        self.set_active_match_pip(self._active_pip_match)
        if callable(self.on_profile_rebuilt):
            try:
                self.on_profile_rebuilt()
            except Exception:
                pass

    def _redraw_top_glow(self, w: int = 0) -> None:
        w = int(w or self.top_glow_cnv.winfo_width() or 0)
        if w < 100:
            return
        gh = self._m["top_glow"]
        self.top_glow_cnv.delete("all")
        self._top_glow_ref = ImageTk.PhotoImage(render_app_bg_slice(w, gh, y_offset=84, gaming_mode=False))
        self.top_glow_cnv.create_image(0, 0, image=self._top_glow_ref, anchor="nw")

    # ------------------------------------------------------------------
    # BUILD SINGLE-SCREEN STRUCTURE
    # ------------------------------------------------------------------
    def _build_sections(self) -> None:
        m = self._m
        # Seamless radial purple glow continuation between TopBar and Hero
        self.top_glow_cnv = tk.Canvas(self, height=m["top_glow"], bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.top_glow_cnv.pack(fill="x", pady=0)
        self.top_glow_cnv.bind("<Configure>", lambda e: self._redraw_top_glow(int(e.width or 0)))

        # 1. HERO (with optional right-side live PiP strictly inside Hero borders)
        self.hero_cnv = tk.Canvas(self, height=m["hero_h"], bg=TOK_BG_APP, bd=0, highlightthickness=0)
        self.hero_cnv.pack(fill="x", padx=36, pady=0)
        self.hero_cnv.bind("<Configure>", lambda e: self._redraw_hero(int(e.width or 0)))
        self._build_hero_pip()

        # 2. QUICK CARDS (4 equal columns: Live, Top Matches, Categorie, Preferiti)
        self.quick_wrap = tk.Frame(self, bg=TOK_BG_APP, height=m["qc_h"])
        self.quick_wrap.pack(fill="x", padx=36, pady=(m["gap1"], 0))
        self.quick_wrap.pack_propagate(False)
        for c in range(7):
            if c % 2 == 0:
                self.quick_wrap.grid_columnconfigure(c, weight=1, uniform="qcards")
            else:
                self.quick_wrap.grid_columnconfigure(c, weight=0, minsize=m["qc_gap"])
        self.quick_wrap.grid_rowconfigure(0, weight=1)

        quick_specs = (
            ("live", "Live", "monitor", True),
            ("events", "Top Matches", "calendar-dots", False),
            ("categories", "Categorie", "squares-four", False),
            ("favorites", "Preferiti", "heart", False),
        )
        self._quick_canvases = []
        for idx, (route, label, ico_name, is_primary) in enumerate(quick_specs):
            qc = tk.Canvas(self.quick_wrap, height=m["qc_h"], bg=TOK_BG_APP, bd=0, highlightthickness=0, cursor="hand2")
            qc.grid(row=0, column=idx * 2, sticky="nsew")
            self._wire_quick_card(qc, route, label, ico_name, is_primary)
            self._quick_canvases.append(qc)

        # 3. TWO-COLUMN GRID BELOW QUICK CARDS
        self.cols_wrap = tk.Frame(self, bg=TOK_BG_APP)
        self.cols_wrap.pack(fill="both", expand=True, padx=36, pady=(m["gap2"], m["bot_pad"]))

        self.left_col = tk.Frame(self.cols_wrap, bg=TOK_BG_APP)
        self.left_col.pack(side="left", fill="both", expand=True)

        total_rh = m["cat_h"] + m["live_gap"] + m["live_h"]
        self.right_col = tk.Frame(self.cols_wrap, bg=TOK_BG_APP, width=m["right_w"], height=total_rh)
        self.right_col.pack(side="right", anchor="n", padx=(m["right_gap"], 0))
        self.right_col.pack_propagate(False)

        self._build_upcoming_section()
        self._build_right_column()

    # ------------------------------------------------------------------
    # HERO BANNER
    # ------------------------------------------------------------------
    def _redraw_hero(self, w: int = 0) -> None:
        w = int(w or self.hero_cnv.winfo_width() or 0)
        if w < 200 or w == self._hero_last_w:
            return
        self._hero_last_w = w
        m = self._m
        h = m["hero_h"]
        cnv = self.hero_cnv
        cnv.delete("all")

        hero_pil = render_hero_banner(w, h, gaming_mode=False)
        self._hero_img_ref = ImageTk.PhotoImage(hero_pil)
        cnv.create_image(0, 0, image=self._hero_img_ref, anchor="nw")

        cnv.create_text(32, m["hero_title_y"], text="Bentornato!", font=px_font(m["hero_title_px"], "bold"), fill=TOK_TEXT_0, anchor="nw")
        cnv.create_text(32, m["hero_sub_y"], text="Che cosa vuoi guardare oggi?", font=px_font(m["hero_sub_px"], "normal"), fill=TOK_TEXT_2, anchor="nw")

        bx0, by0, bw, bh = 32, m["hero_cta_y"], m["hero_cta_w"], m["hero_cta_h"]
        self._cta_img_norm = ImageTk.PhotoImage(
            render_gradient_box(bw, bh, radius=R_MD, border_rgba=(255, 255, 255, 36), brightness=1.0)
        )
        self._cta_img_hov = ImageTk.PhotoImage(
            render_gradient_box(bw, bh, radius=R_MD, border_rgba=(255, 255, 255, 58), brightness=1.10)
        )
        btn_bg_id = cnv.create_image(bx0, by0, image=self._cta_img_norm, anchor="nw", tags="hero_cta")
        play_ph = get_ui_icon_tk("play", "#FFFFFF", 18)
        if play_ph is not None:
            cnv._play_ref = play_ph
            cnv.create_image(bx0 + 22 + 9, by0 + bh // 2, image=play_ph, anchor="center", tags="hero_cta")
        cnv.create_text(
            bx0 + 22 + 18 + 12,
            by0 + bh // 2,
            text="Esplora Ora",
            font=px_font(15, "bold"),
            fill=TOK_TEXT_0,
            anchor="w",
            tags="hero_cta",
        )

        cnv.tag_bind("hero_cta", "<Enter>", lambda _e: (cnv.configure(cursor="hand2"), cnv.itemconfigure(btn_bg_id, image=self._cta_img_hov)))
        cnv.tag_bind("hero_cta", "<Leave>", lambda _e: (cnv.configure(cursor=""), cnv.itemconfigure(btn_bg_id, image=self._cta_img_norm)))
        cnv.tag_bind("hero_cta", "<Button-1>", lambda _e: self.on_navigate("live"))

    def _build_hero_pip(self) -> None:
        """Right-side live PiP card inside Hero banner borders (hidden unless a match is open)."""
        m = self._m
        pip_w = m["pip_w"]
        pip_h = m["pip_h"]
        vid_h = m["pip_vid_h"]
        btn_h = m["pip_btn_h"]
        is_cmp = self._profile_name == "compact"

        self.hero_pip_frame = tk.Frame(
            self.hero_cnv,
            width=pip_w,
            height=pip_h,
            bg="#100C28",
            highlightbackground="#7C5CFF",
            highlightthickness=1,
            bd=0,
        )
        self.hero_pip_frame.pack_propagate(False)

        # Video container slot (receives the live video_canvas via place(in_=...))
        self.hero_pip_video_slot = tk.Frame(
            self.hero_pip_frame,
            height=vid_h,
            bg="#060412",
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        self.hero_pip_video_slot.pack(side="top", fill="x", padx=5, pady=(5, 4))
        self.hero_pip_video_slot.pack_propagate(False)

        # Fallback preview shown inside slot when stream is loading / countdown
        self._hero_pip_badge_lbl = tk.Label(
            self.hero_pip_video_slot,
            text="● LIVE",
            font=px_font(10, "bold"),
            fg="#FFFFFF",
            bg=TOK_LIVE,
            padx=6,
            pady=1,
            cursor="hand2",
        )
        self._hero_pip_badge_lbl.place(x=6, y=6, anchor="nw")

        self._hero_pip_title_lbl = tk.Label(
            self.hero_pip_video_slot,
            text="",
            font=px_font(11 if is_cmp else 12, "bold"),
            fg=TOK_TEXT_0,
            bg="#060412",
            wraplength=pip_w - 22,
            justify="center",
            cursor="hand2",
        )
        self._hero_pip_title_lbl.place(relx=0.5, rely=0.56, anchor="center")

        self._hero_pip_sub_lbl = tk.Label(
            self.hero_pip_video_slot,
            text="",
            font=px_font(10, "normal"),
            fg=TOK_TEXT_3,
            bg="#060412",
            cursor="hand2",
        )
        self._hero_pip_sub_lbl.place(relx=0.5, rely=0.84, anchor="center")

        for w in (self.hero_pip_video_slot, self._hero_pip_badge_lbl, self._hero_pip_title_lbl, self._hero_pip_sub_lbl):
            w.bind("<Button-1>", lambda _e: self._invoke_return_to_match())

        # Bottom controls row inside Hero PiP card: "Torna alla partita" (+ compact close X)
        btn_row = tk.Frame(self.hero_pip_frame, bg="#100C28", height=btn_h)
        btn_row.pack(side="bottom", fill="x", padx=5, pady=(0, 5))
        btn_row.pack_propagate(False)

        self.hero_pip_return_btn = ctk.CTkButton(
            btn_row,
            text="Torna alla partita",
            height=btn_h,
            corner_radius=7,
            fg_color=TOK_PRIMARY,
            hover_color="#7B4FF8",
            text_color="#FFFFFF",
            font=ctk.CTkFont("Inter", 11 if is_cmp else 12, "bold"),
            command=self._invoke_return_to_match,
        )
        self.hero_pip_return_btn.pack(side="left", fill="both", expand=True)

        if callable(self.on_close_match):
            self.hero_pip_close_btn = ctk.CTkButton(
                btn_row,
                text="✕",
                width=btn_h,
                height=btn_h,
                corner_radius=7,
                fg_color="#1B1733",
                hover_color=TOK_LIVE,
                text_color=TOK_TEXT_2,
                font=ctk.CTkFont("Inter", 11, "bold"),
                command=self.on_close_match,
            )
            self.hero_pip_close_btn.pack(side="right", padx=(4, 0))

    def _invoke_return_to_match(self) -> None:
        if callable(self.on_return_to_match):
            self.on_return_to_match()

    def set_active_match_pip(self, match: Optional[Dict[str, Any]]) -> None:
        """Show/hide the right-side Hero PiP strictly inside Hero borders."""
        self._active_pip_match = match
        if not hasattr(self, "hero_pip_frame") or not self.hero_pip_frame.winfo_exists():
            return
        if not match:
            self.hero_pip_frame.place_forget()
            return

        h_name = str((match.get("home") or {}).get("name") or match.get("event_title") or "").strip()
        a_name = str((match.get("away") or {}).get("name") or "").strip()
        is_live = bool(match.get("is_live"))
        if a_name:
            if is_live:
                sc = f"{match.get('home_score', 0)} - {match.get('away_score', 0)}"
                title = f"{h_name} {sc} {a_name}"
            else:
                title = f"{h_name} vs {a_name}"
        else:
            title = h_name
        league = str(match.get("league_name") or match.get("sport_name") or "").strip()

        self._hero_pip_title_lbl.configure(text=title)
        self._hero_pip_sub_lbl.configure(text=league[:28])
        if is_live:
            self._hero_pip_badge_lbl.configure(text="● LIVE", bg=TOK_LIVE)
        else:
            tstr = str(match.get("time_str") or "IN ATTESA")
            self._hero_pip_badge_lbl.configure(text=f"⏱ {tstr}", bg=TOK_PRIMARY)

        m = self._m
        self.hero_pip_frame.place(
            relx=1.0,
            x=-m["pip_pad_r"],
            rely=0.5,
            anchor="e",
            width=m["pip_w"],
            height=m["pip_h"],
        )
        self.hero_pip_frame.lift()

    # ------------------------------------------------------------------
    # QUICK CARDS (Live, Top Matches, Categorie, Preferiti)
    # ------------------------------------------------------------------
    def _wire_quick_card(self, cnv: tk.Canvas, route: str, label: str, ico_name: str, is_primary: bool) -> None:
        m = self._m
        st = {"w": 0, "hov": False, "grad_norm": None, "grad_hov": None}

        def _draw(w: int = 0) -> None:
            w = int(w or cnv.winfo_width() or 0)
            if w < 100:
                return
            st["w"] = w
            h = m["qc_h"]
            ico_sz = m["qc_ico"]
            cnv.delete("all")
            if is_primary:
                pad_s = 6 if h <= 72 else 8
                cnv.create_polygon(*_rrect_pts(1, 1, w - 2, h - 2, R_XL), smooth=True, splinesteps=20, fill=TOK_SURFACE, outline=TOK_STROKE, width=1)
                iw, ih = max(60, w - pad_s * 2), h - pad_s * 2
                st["grad_norm"] = ImageTk.PhotoImage(
                    render_gradient_box(iw, ih, radius=R_MD, border_rgba=(124, 92, 255, 90), brightness=1.0)
                )
                st["grad_hov"] = ImageTk.PhotoImage(
                    render_gradient_box(iw, ih, radius=R_MD, border_rgba=(167, 139, 250, 140), brightness=1.10)
                )
                cnv.create_image(pad_s, pad_s, image=st["grad_hov"] if st["hov"] else st["grad_norm"], anchor="nw")
                pad_l, pad_r = 20 + pad_s, 22 + pad_s
                chev_col = "#FFFFFF"
            else:
                bg_c = TOK_SURFACE_HOVER if st["hov"] else TOK_SURFACE
                cnv.create_polygon(*_rrect_pts(1, 1, w - 2, h - 2, R_XL), smooth=True, splinesteps=20, fill=bg_c, outline=TOK_STROKE, width=1)
                pad_l, pad_r = 20, 22
                chev_col = "#CFCBEA"

            ico_ph = get_ui_icon_tk(ico_name, "#FFFFFF", ico_sz)
            if ico_ph is not None:
                cnv._ico_ref = ico_ph
                cnv.create_image(pad_l + ico_sz // 2, h // 2, image=ico_ph, anchor="center")
            cnv.create_text(pad_l + ico_sz + 18, h // 2, text=label, font=px_font(m["qc_px"], "bold"), fill=TOK_TEXT_0, anchor="w")

            chev_ph = get_ui_icon_tk("caret-right", chev_col, 16)
            if chev_ph is not None:
                cnv._chev_ref = chev_ph
                cnv.create_image(w - pad_r - 8, h // 2, image=chev_ph, anchor="center")

        cnv.bind("<Configure>", lambda e: _draw(int(e.width or 0)))
        cnv.bind("<Enter>", lambda _e: (st.__setitem__("hov", True), _draw(st["w"])))
        cnv.bind("<Leave>", lambda _e: (st.__setitem__("hov", False), _draw(st["w"])))
        cnv.bind("<Button-1>", lambda _e, r=route: self.on_navigate(r))

    # ------------------------------------------------------------------
    # LEFT COLUMN: "Eventi in arrivo" (5 upcoming rows)
    # ------------------------------------------------------------------
    def _build_upcoming_section(self) -> None:
        m = self._m
        hdr = tk.Frame(self.left_col, bg=TOK_BG_APP, height=m["hdr_h"])
        hdr.pack(fill="x", pady=(0, m["hdr_gap"]))
        hdr.pack_propagate(False)

        bar_h = 24 if self._profile_name == "compact" else 30
        bar_cnv = tk.Canvas(hdr, width=5, height=bar_h, bg=TOK_BG_APP, bd=0, highlightthickness=0)
        bar_cnv.place(x=0, rely=0.5, anchor="w")
        self._accent_bar_ref = ImageTk.PhotoImage(render_vertical_accent_bar(5, bar_h, 3))
        bar_cnv.create_image(0, 0, image=self._accent_bar_ref, anchor="nw")

        tk.Label(
            hdr,
            text="Eventi in arrivo",
            font=px_font(m["hdr_px"], "bold"),
            fg=TOK_TEXT_0,
            bg=TOK_BG_APP,
            anchor="w",
        ).place(x=20, rely=0.5, anchor="w")

        # Right side of "Eventi in arrivo": switch [ Tutti | Italia ] + "Vedi tutti ->"
        right_hdr = tk.Frame(hdr, bg=TOK_BG_APP)
        right_hdr.place(relx=1.0, x=-18, rely=0.5, anchor="e")

        sw_box = ctk.CTkFrame(
            right_hdr,
            fg_color=TOK_SURFACE,
            border_width=1,
            border_color=TOK_STROKE,
            corner_radius=10,
            height=30,
        )
        sw_box.pack(side="left", padx=(0, 16))
        self._up_sw_btns = {}
        for mode_k, mode_lbl in (("all", "Tutti"), ("italy", "Italia")):
            is_act = self._upcoming_filter == mode_k
            btn = ctk.CTkButton(
                sw_box,
                text=mode_lbl,
                width=56,
                height=24,
                corner_radius=7,
                fg_color=TOK_PRIMARY if is_act else "transparent",
                hover_color="#7B4FF8" if is_act else TOK_SURFACE_HOVER,
                text_color="#FFFFFF" if is_act else TOK_TEXT_2,
                font=ctk.CTkFont("Inter", 12, "bold"),
                command=lambda mk=mode_k: self.set_upcoming_filter(mk, notify=True),
            )
            btn.pack(side="left", padx=3, pady=3)
            self._up_sw_btns[mode_k] = btn

        see_all = tk.Frame(right_hdr, bg=TOK_BG_APP, cursor="hand2")
        see_all.pack(side="left")
        sa_lbl = tk.Label(see_all, text="Vedi tutti", font=px_font(14, "normal"), fg=TOK_TEXT_2, bg=TOK_BG_APP, cursor="hand2")
        sa_lbl.pack(side="left", padx=(0, 6))
        arr_ph = get_ui_icon_tk("arrow-right", "#CFCBEA", 16)
        sa_ico = tk.Label(see_all, image=arr_ph, bg=TOK_BG_APP, cursor="hand2")
        sa_ico._ref = arr_ph
        sa_ico.pack(side="left")
        for w in (see_all, sa_lbl, sa_ico):
            w.bind("<Button-1>", lambda _e: self.on_navigate("events"))

        self.rows_wrap = tk.Frame(self.left_col, bg=TOK_BG_APP)
        self.rows_wrap.pack(fill="both", expand=True)

        self._avvisa_img_norm = ImageTk.PhotoImage(render_gradient_box(m["avv_w"], m["avv_h"], radius=R_SM, brightness=1.0))
        self._avvisa_img_hov = ImageTk.PhotoImage(render_gradient_box(m["avv_w"], m["avv_h"], radius=R_SM, brightness=1.10))

    def set_upcoming_filter(self, mode: str, notify: bool = False) -> None:
        val = "italy" if str(mode).lower() == "italy" else "all"
        self._upcoming_filter = val
        for mk, btn in self._up_sw_btns.items():
            act = mk == val
            try:
                btn.configure(
                    fg_color=TOK_PRIMARY if act else "transparent",
                    hover_color="#7B4FF8" if act else TOK_SURFACE_HOVER,
                    text_color="#FFFFFF" if act else TOK_TEXT_2,
                )
            except Exception:
                pass
        if notify and callable(self.on_change_upcoming_filter):
            self.on_change_upcoming_filter(val)
        self._last_render_sig = None
        self.update_data(self._all_catalog_cache, self._sport_counts)

    def _render_upcoming_rows(self) -> None:
        for w in self.rows_wrap.winfo_children():
            w.destroy()
        self._row_canvases = []

        if not self._upcoming_matches:
            empty = tk.Frame(self.rows_wrap, bg=TOK_SURFACE, highlightbackground=TOK_STROKE, highlightthickness=1)
            empty.pack(fill="x", pady=4)
            empty_msg = (
                "Nessun evento italiano in arrivo al momento."
                if self._upcoming_filter == "italy"
                else "Nessun evento in arrivo disponibile al momento."
            )
            tk.Label(
                empty,
                text=empty_msg,
                font=px_font(14, "normal"),
                fg=TOK_TEXT_3,
                bg=TOK_SURFACE,
                pady=22,
            ).pack()
            return

        rgap = self._m["row_gap"]
        for idx, m_item in enumerate(self._upcoming_matches[:6]):
            cnv = self._create_home_event_row(m_item)
            cnv.pack(fill="x", pady=(0 if idx == 0 else rgap, 0))
            self._row_canvases.append(cnv)

    def _create_home_event_row(self, m: Dict[str, Any]) -> tk.Canvas:
        mid = m["match_id"]
        pm = self._m
        h = pm["row_h"]
        crest_sz = pm["crest_sz"]
        cnv = tk.Canvas(self.rows_wrap, height=h, bg=TOK_BG_APP, bd=0, highlightthickness=0, cursor="hand2")

        time_str = str(m.get("time_str") or "--:--").strip()
        day_str = _format_day_label(int(m.get("match_date_ms") or 0))
        sport_type_id = int(m.get("sport_type") or 90)
        league_str = str(m.get("league_name") or m.get("country_name") or m.get("sport_name") or "").strip()
        home_name = str((m.get("home") or {}).get("name") or m.get("event_title") or "").strip()
        away_name = str((m.get("away") or {}).get("name") or "").strip()
        sport_name = str(m.get("sport_name") or "Sport")

        is_cmp = self._profile_name == "compact"
        f_time = tkfont.Font(font=px_font(14 if is_cmp else 16, "bold"))
        f_day = tkfont.Font(font=px_font(12 if is_cmp else 14, "normal"))
        f_comp = tkfont.Font(font=px_font(12 if is_cmp else 13, "normal"))
        f_team = tkfont.Font(font=px_font(14 if is_cmp else 16, "bold"))
        f_vs = tkfont.Font(font=px_font(12 if is_cmp else 13, "bold"))
        f_btn = tkfont.Font(font=px_font(13 if is_cmp else 14, "bold"))

        st: Dict[str, Any] = {
            "w": 0,
            "hov": False,
            "btn_hov": False,
            "btn_rect": (0, 0, 0, 0),
            "home_ph": None,
            "away_ph": None,
        }

        def _on_h(ph):
            st["home_ph"] = ph
            cnv._h_ref = ph
            if cnv.winfo_exists() and st["w"] > 200:
                _draw(st["w"])

        def _on_a(ph):
            st["away_ph"] = ph
            cnv._a_ref = ph
            if cnv.winfo_exists() and st["w"] > 200:
                _draw(st["w"])

        st["home_ph"] = self.request_badge_photo(m.get("home"), sport_name=sport_name, on_ready=_on_h, size=(crest_sz, crest_sz))
        cnv._h_ref = st["home_ph"]
        if away_name:
            st["away_ph"] = self.request_badge_photo(m.get("away"), sport_name=sport_name, on_ready=_on_a, size=(crest_sz, crest_sz))
            cnv._a_ref = st["away_ph"]

        def _draw(w: int = 0) -> None:
            w = int(w or cnv.winfo_width() or 0)
            if w < 260:
                return
            st["w"] = w
            cnv.delete("all")
            mid_y = h // 2
            reminded = mid in self.get_reminded_ids()

            bg_c = TOK_SURFACE_HOVER if st["hov"] else TOK_SURFACE
            cnv.create_polygon(*_rrect_pts(1, 1, w - 2, h - 2, R_MD), smooth=True, splinesteps=20, fill=bg_c, outline=TOK_STROKE, width=1)

            # Column 1: Orario
            x_time = 20
            dy_t = 9 if is_cmp else 10
            cnv.create_text(x_time, mid_y - dy_t, text=time_str, font=f_time, fill=TOK_TEXT_0, anchor="w")
            cnv.create_text(x_time, mid_y + dy_t, text=day_str, font=f_day, fill=TOK_TEXT_3, anchor="w")

            # Column 2: Competizione (PNG dedicato della categoria sport)
            time_col_w = 70 if is_cmp else 84
            comp_w = 175 if is_cmp else 220
            x_comp = x_time + time_col_w + 12
            sp_ph = get_sport_png_tk(sport_type_id, 20 if is_cmp else 22)
            if sp_ph is not None:
                cnv._sp_ref = sp_ph
                cnv.create_image(x_comp + 10, mid_y, image=sp_ph, anchor="center")
            cnv.create_text(
                x_comp + 28,
                mid_y,
                text=_truncate_px(f_comp, league_str, comp_w - 30),
                font=f_comp,
                fill=TOK_COMP_TEXT,
                anchor="w",
            )

            # Column 5: Chevron
            x_chev_c = w - 14 - 8
            chev_ph = get_ui_icon_tk("caret-right", TOK_CHEVRON, 16)
            if chev_ph is not None:
                cnv._ch_ref = chev_ph
                cnv.create_image(x_chev_c, mid_y, image=chev_ph, anchor="center")

            # Column 4: Button Avvisa / Avvisato
            bw, bh = pm["avv_w"], pm["avv_h"]
            bx1 = w - 14 - 16 - 12
            bx0 = bx1 - bw
            by0 = mid_y - bh // 2
            by1 = by0 + bh
            st["btn_rect"] = (bx0, by0, bx1, by1)
            if reminded:
                cnv.create_polygon(*_rrect_pts(bx0, by0, bx1, by1, R_SM), smooth=True, splinesteps=20, fill=TOK_SURFACE_HOVER, outline=TOK_STROKE, width=1)
                bf_ph = get_ui_icon_tk("bell-fill", TOK_ACCENT_SOFT, 15)
                if bf_ph is not None:
                    cnv._bell_ref = bf_ph
                    cnv.create_image(bx0 + 13, mid_y, image=bf_ph, anchor="center")
                cnv.create_text(bx0 + 25, mid_y, text="Avvisato", font=px_font(12, "bold"), fill=TOK_ACCENT_SOFT, anchor="w")
            else:
                av_img = self._avvisa_img_hov if st["btn_hov"] else self._avvisa_img_norm
                cnv.create_image(bx0, by0, image=av_img, anchor="nw")
                bs_ph = get_ui_icon_tk("bell-simple", "#FFFFFF", 15)
                if bs_ph is not None:
                    cnv._bell_ref = bs_ph
                    cnv.create_image(bx0 + 16, mid_y, image=bs_ph, anchor="center")
                cnv.create_text(bx0 + 30, mid_y, text="Avvisa", font=f_btn, fill=TOK_TEXT_0, anchor="w")

            # Column 3: Match centered
            m_left = x_comp + comp_w + 12
            m_right = bx0 - 12
            cx = (m_left + m_right) // 2
            miss_ph = get_missing_crest_tk()
            cnv._miss_ref = miss_ph
            half_c = crest_sz // 2
            gap_vs = 14 if is_cmp else 18
            gap_nm = 12 if is_cmp else 14

            if away_name:
                cnv.create_polygon(*_rrect_pts(cx - 20, mid_y - 14, cx + 20, mid_y + 14, R_SM), smooth=True, splinesteps=16, fill=TOK_SURFACE_PILL, outline="")
                cnv.create_text(cx, mid_y, text="VS", font=f_vs, fill=TOK_TEXT_4, anchor="center")

                hc_x = cx - 20 - gap_vs - half_c
                cnv.create_image(hc_x, mid_y, image=st["home_ph"] or miss_ph, anchor="center")
                h_txt_x = hc_x - half_c - gap_nm
                cnv.create_text(h_txt_x, mid_y, text=_truncate_px(f_team, home_name, max(36, h_txt_x - m_left)), font=f_team, fill=TOK_TEXT_0, anchor="e")

                ac_x = cx + 20 + gap_vs + half_c
                cnv.create_image(ac_x, mid_y, image=st["away_ph"] or miss_ph, anchor="center")
                a_txt_x = ac_x + half_c + gap_nm
                cnv.create_text(a_txt_x, mid_y, text=_truncate_px(f_team, away_name, max(36, m_right - a_txt_x)), font=f_team, fill=TOK_TEXT_0, anchor="w")
            else:
                avail_e = max(80, m_right - m_left - 50)
                disp_e = _truncate_px(f_team, home_name, avail_e)
                cnv.create_image(cx - f_team.measure(disp_e) // 2 - 24, mid_y, image=st["home_ph"] or miss_ph, anchor="center")
                cnv.create_text(cx + 14, mid_y, text=disp_e, font=f_team, fill=TOK_TEXT_0, anchor="center")

        def _on_click(e):
            x0, y0, x1, y1 = st["btn_rect"]
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self.on_toggle_remind(m)
                _draw(st["w"])
            else:
                self.on_open_match(m)

        def _on_motion(e):
            x0, y0, x1, y1 = st["btn_rect"]
            bhov = (x0 <= e.x <= x1 and y0 <= e.y <= y1)
            if bhov != st["btn_hov"]:
                st["btn_hov"] = bhov
                _draw(st["w"])

        cnv.bind("<Configure>", lambda e: _draw(int(e.width or 0)))
        cnv.bind("<Enter>", lambda _e: (st.__setitem__("hov", True), _draw(st["w"])))
        cnv.bind("<Motion>", _on_motion)
        cnv.bind("<Leave>", lambda _e: (st.__setitem__("hov", False), st.__setitem__("btn_hov", False), _draw(st["w"])))
        cnv.bind("<Button-1>", _on_click)
        return cnv

    # ------------------------------------------------------------------
    # RIGHT COLUMN: Categorie Preferite + In Live Ora
    # ------------------------------------------------------------------
    def _build_right_column(self) -> None:
        m = self._m
        is_cmp = self._profile_name == "compact"
        px_in = 18 if is_cmp else 22

        cat_card = ctk.CTkFrame(
            self.right_col,
            fg_color=TOK_SURFACE,
            border_width=1,
            border_color=TOK_STROKE,
            corner_radius=R_XL,
            width=m["right_w"],
            height=m["cat_h"],
        )
        cat_card.pack(fill="x", pady=(0, m["live_gap"]))
        cat_card.pack_propagate(False)

        c_hdr = tk.Frame(cat_card, bg=TOK_SURFACE, height=26)
        c_hdr.pack(fill="x", padx=px_in, pady=(m["cat_hdr_pad"], 8 if is_cmp else 12))
        c_hdr.pack_propagate(False)

        st_ph = get_ui_icon_tk("star-fill", TOK_ACCENT, 20)
        st_lbl = tk.Label(c_hdr, image=st_ph, bg=TOK_SURFACE)
        st_lbl._ref = st_ph
        st_lbl.pack(side="left", padx=(0, 8))

        tk.Label(c_hdr, text="Categorie Preferite", font=px_font(16 if is_cmp else 18, "bold"), fg=TOK_TEXT_0, bg=TOK_SURFACE).pack(side="left")

        mod_lbl = tk.Label(c_hdr, text="Modifica", font=px_font(13 if is_cmp else 14, "bold"), fg=TOK_ACCENT_SOFT, bg=TOK_SURFACE, cursor="hand2")
        mod_lbl.pack(side="right")
        mod_lbl.bind("<Button-1>", lambda _e: self.on_edit_favorites())

        cats = (
            (1, "Calcio"),
            (2, "Basket"),
            (3, "Tennis"),
            (90, "Altri"),
        )
        for idx, (sid, sname) in enumerate(cats):
            row_f = ctk.CTkFrame(cat_card, fg_color=TOK_SURFACE, corner_radius=R_MD, height=m["cat_row_h"])
            row_f.pack(fill="x", padx=px_in, pady=(0 if idx == 0 else m["cat_row_gap"], 0))
            row_f.pack_propagate(False)

            ic_ph = get_sport_png_tk(sid, m["cat_ico"])
            ic_l = tk.Label(row_f, image=ic_ph, bg=TOK_SURFACE, cursor="hand2")
            ic_l._ref = ic_ph
            ic_l.pack(side="left", padx=(10, 16))

            nm_l = tk.Label(row_f, text=sname, font=px_font(14 if is_cmp else 16, "normal"), fg=TOK_TEXT_0, bg=TOK_SURFACE, cursor="hand2")
            nm_l.pack(side="left")

            cnt_box = ctk.CTkFrame(row_f, fg_color=TOK_SURFACE_BADGE, corner_radius=8, width=44, height=24)
            cnt_box.pack(side="right", padx=(0, 10))
            cnt_box.pack_propagate(False)
            cnt_l = tk.Label(cnt_box, text="0", font=px_font(13, "normal"), fg=TOK_TEXT_2, bg=TOK_SURFACE_BADGE, cursor="hand2")
            cnt_l.pack(expand=True)
            self._cat_count_lbls[sid] = cnt_l

            def _enter(_e, rf=row_f, il=ic_l, nl=nm_l):
                rf.configure(fg_color=TOK_SURFACE_HOVER)
                il.configure(bg=TOK_SURFACE_HOVER)
                nl.configure(bg=TOK_SURFACE_HOVER)

            def _leave(_e, rf=row_f, il=ic_l, nl=nm_l):
                rf.configure(fg_color=TOK_SURFACE)
                il.configure(bg=TOK_SURFACE)
                nl.configure(bg=TOK_SURFACE)

            for w in (row_f, ic_l, nm_l, cnt_box, cnt_l):
                w.bind("<Enter>", _enter)
                w.bind("<Leave>", _leave)
                w.bind("<Button-1>", lambda _e, s=sid: self.on_select_sport(s))

        self.live_card = ctk.CTkFrame(
            self.right_col,
            fg_color=TOK_SURFACE,
            border_width=1,
            border_color=TOK_STROKE,
            corner_radius=R_XL,
            width=m["right_w"],
            height=m["live_h"],
        )
        self.live_card.pack_propagate(False)
        self.dont_miss_card = self.live_card

    def _render_live_now_card(self, force: bool = False) -> None:
        m = self._m
        is_cmp = self._profile_name == "compact"
        px_in = 18 if is_cmp else 22
        lm = self._live_match
        if lm is None:
            if self.live_card.winfo_manager():
                self.live_card.pack_forget()
            self.right_col.configure(height=m["cat_h"])
            self._live_card_built_mid = None
            return

        self.right_col.configure(height=m["cat_h"] + m["live_gap"] + m["live_h"])
        mid = lm.get("match_id")
        is_fav_pick = False
        if callable(self.is_favorite_fn):
            try:
                is_fav_pick = bool(self.is_favorite_fn(lm))
            except Exception:
                is_fav_pick = False
        card_sig = (mid, bool(lm.get("is_live")), is_fav_pick)
        if not force and card_sig == self._live_card_built_mid and self.live_card.winfo_manager():
            return
        self._live_card_built_mid = card_sig

        for w in self.live_card.winfo_children():
            w.destroy()

        if not self.live_card.winfo_manager():
            self.live_card.pack(fill="x")

        lhdr = tk.Frame(self.live_card, bg=TOK_SURFACE, height=24)
        lhdr.pack(fill="x", padx=px_in, pady=(11 if is_cmp else 13, 7))
        lhdr.pack_propagate(False)

        dot_c = tk.Canvas(lhdr, width=14, height=14, bg=TOK_SURFACE, bd=0, highlightthickness=0)
        dot_c.pack(side="left", padx=(0, 6))
        dot_c.create_oval(0, 0, 14, 14, fill="#382275", outline="")
        dot_c.create_oval(2, 2, 12, 12, fill=TOK_ACCENT, outline="")

        tk.Label(
            lhdr,
            text="Da non perdere!",
            font=px_font(15 if is_cmp else 17, "bold"),
            fg=TOK_TEXT_0,
            bg=TOK_SURFACE,
        ).pack(side="left")

        vt_wrap = tk.Frame(lhdr, bg=TOK_SURFACE, cursor="hand2")
        vt_wrap.pack(side="right")
        vt_l = tk.Label(vt_wrap, text="Vedi tutto", font=px_font(12 if is_cmp else 13, "bold"), fg=TOK_ACCENT_SOFT, bg=TOK_SURFACE, cursor="hand2")
        vt_l.pack(side="left", padx=(0, 4))
        vt_arr = get_ui_icon_tk("arrow-right", TOK_ACCENT_SOFT, 14)
        vt_i = tk.Label(vt_wrap, image=vt_arr, bg=TOK_SURFACE, cursor="hand2")
        vt_i._ref = vt_arr
        vt_i.pack(side="left")
        for w in (vt_wrap, vt_l, vt_i):
            w.bind("<Button-1>", lambda _e: self.on_navigate("events"))

        tw, th = m["live_thumb_w"], m["live_thumb_h"]
        th_cnv = tk.Canvas(self.live_card, width=tw, height=th, bg=TOK_SURFACE, bd=0, highlightthickness=0, cursor="hand2")
        th_cnv.pack(padx=px_in)
        self._live_thumb_ref = ImageTk.PhotoImage(render_live_card_thumb(tw, th, gaming_mode=False, show_icon=False))

        is_live = bool(lm.get("is_live"))
        sport_name = str(lm.get("sport_name") or "Sport")
        comp = str(lm.get("league_name") or lm.get("country_name") or sport_name).strip()
        h_n = str((lm.get("home") or {}).get("name") or lm.get("event_title") or "").strip()
        a_n = str((lm.get("away") or {}).get("name") or "").strip()
        title = f"{h_n} vs {a_n}" if a_n else h_n

        crest_sz = 34 if is_cmp else 38
        st_th = {"h_ph": None, "a_ph": None}

        def _draw_thumb():
            if not th_cnv.winfo_exists():
                return
            th_cnv.delete("all")
            th_cnv.create_image(0, 0, image=self._live_thumb_ref, anchor="nw")
            cy = th // 2 + 4
            miss = get_missing_crest_tk()
            th_cnv._miss_ref = miss
            if a_n:
                cx = tw // 2
                th_cnv.create_image(cx - 46, cy, image=st_th["h_ph"] or miss, anchor="center")
                th_cnv.create_polygon(*_rrect_pts(cx - 20, cy - 12, cx + 20, cy + 12, 7), smooth=True, splinesteps=14, fill="#140E2C", outline="#3E2B7A", width=1)
                th_cnv.create_text(
                    cx,
                    cy,
                    text=(f"{lm.get('home_score', 0)} - {lm.get('away_score', 0)}" if is_live else "VS"),
                    font=px_font(11 if is_cmp else 12, "bold"),
                    fill=TOK_TEXT_0,
                    anchor="center",
                )
                th_cnv.create_image(cx + 46, cy, image=st_th["a_ph"] or miss, anchor="center")
            else:
                th_cnv.create_image(tw // 2, cy, image=st_th["h_ph"] or miss, anchor="center")

            if is_fav_pick:
                fw = 74
                th_cnv.create_polygon(*_rrect_pts(8, 7, 8 + fw, 25, 6), smooth=True, splinesteps=14, fill="#2A1B58", outline="#8B5CF6", width=1)
                th_cnv.create_text(8 + fw // 2, 16, text="★ Preferito", font=px_font(10, "bold"), fill="#E9D5FF", anchor="center")

            if is_live:
                bw_l = 52
                th_cnv.create_polygon(*_rrect_pts(tw - 10 - bw_l, 7, tw - 10, 26, 6), smooth=True, splinesteps=14, fill=TOK_LIVE, outline="")
                th_cnv.create_oval(tw - 10 - bw_l + 8, 13, tw - 10 - bw_l + 14, 19, fill="#FFFFFF", outline="")
                th_cnv.create_text(tw - 10 - bw_l + 18, 16, text="LIVE", font=px_font(10, "bold"), fill="#FFFFFF", anchor="w")
            else:
                day_lbl = _format_day_label(int(lm.get("match_date_ms") or 0))
                t_lbl = str(lm.get("time_str") or "").strip()
                badge_txt = f"{day_lbl} {t_lbl}".strip() or "In arrivo"
                bw_u = max(72, min(116, len(badge_txt) * 7 + 14))
                th_cnv.create_polygon(*_rrect_pts(tw - 8 - bw_u, 7, tw - 8, 26, 6), smooth=True, splinesteps=14, fill=TOK_PRIMARY, outline="")
                th_cnv.create_text(tw - 8 - bw_u // 2, 16, text=badge_txt, font=px_font(10, "bold"), fill="#FFFFFF", anchor="center")

        def _on_h(ph):
            st_th["h_ph"] = ph
            th_cnv._h_ref = ph
            _draw_thumb()

        def _on_a(ph):
            st_th["a_ph"] = ph
            th_cnv._a_ref = ph
            _draw_thumb()

        st_th["h_ph"] = self.request_badge_photo(lm.get("home"), sport_name=sport_name, on_ready=_on_h, size=(crest_sz, crest_sz))
        th_cnv._h_ref = st_th["h_ph"]
        if a_n:
            st_th["a_ph"] = self.request_badge_photo(lm.get("away"), sport_name=sport_name, on_ready=_on_a, size=(crest_sz, crest_sz))
            th_cnv._a_ref = st_th["a_ph"]
        _draw_thumb()
        th_cnv.bind("<Button-1>", lambda _e, match=lm: self.on_open_match(match))

        info_f = tk.Frame(self.live_card, bg=TOK_SURFACE, cursor="hand2")
        info_f.pack(fill="x", padx=px_in, pady=(5, 0))
        c_l = tk.Label(info_f, text=comp, font=px_font(11 if is_cmp else 12, "normal"), fg=TOK_TEXT_4, bg=TOK_SURFACE, anchor="w", cursor="hand2")
        c_l.pack(fill="x")
        t_l = tk.Label(info_f, text=title, font=px_font(13 if is_cmp else 14, "bold"), fg=TOK_TEXT_0, bg=TOK_SURFACE, anchor="w", cursor="hand2")
        t_l.pack(fill="x", pady=(1, 0))

        for w in (info_f, c_l, t_l):
            w.bind("<Button-1>", lambda _e, match=lm: self.on_open_match(match))

    # ------------------------------------------------------------------
    # RESPONSIVE SINGLE-SCREEN FIT & REAL DATA BINDING
    # ------------------------------------------------------------------
    def update_responsive(self, win_width: int, win_height: int = 880) -> None:
        want_prof = "large" if int(win_height or 0) >= 960 else "compact"
        if want_prof != self._profile_name:
            self._rebuild_for_profile(want_prof)

        show_right = int(win_width or 0) >= 1240
        if show_right != self._right_col_visible:
            self._right_col_visible = show_right
            if show_right:
                self.right_col.pack(side="right", anchor="n", padx=(self._m["right_gap"], 0))
            else:
                self.right_col.pack_forget()

    def update_data(self, all_catalog: List[Dict[str, Any]], sport_counts: Optional[Dict[int, int]] = None) -> None:
        """Bind 6 upcoming matches (respecting Tutti/Italia switch), real sport counts, and 'Da non perdere!' match."""
        self._all_catalog_cache = list(all_catalog or [])
        cnt_1 = cnt_2 = cnt_3 = cnt_other = 0
        if all_catalog:
            for m in all_catalog:
                if m.get("is_finished"):
                    continue
                st = int(m.get("sport_type") or 0)
                if st == 1:
                    cnt_1 += 1
                elif st == 2:
                    cnt_2 += 1
                elif st == 3:
                    cnt_3 += 1
                else:
                    cnt_other += 1
        elif sport_counts:
            cnt_1 = int(sport_counts.get(1, 0))
            cnt_2 = int(sport_counts.get(2, 0))
            cnt_3 = int(sport_counts.get(3, 0))
            cnt_other = sum(int(v) for k, v in sport_counts.items() if k not in (0, 1, 2, 3))

        self._sport_counts = {1: cnt_1, 2: cnt_2, 3: cnt_3, 90: cnt_other}
        for sid, val in self._sport_counts.items():
            lbl = self._cat_count_lbls.get(sid)
            if lbl and lbl.winfo_exists():
                lbl.configure(text=str(val))

        upcoming = [
            m for m in (all_catalog or [])
            if (not m.get("is_live")) and (not m.get("is_finished"))
        ]
        if self._upcoming_filter == "italy":
            upcoming = [m for m in upcoming if is_italian_match(m)]
        upcoming.sort(key=lambda m: (int(m.get("match_date_ms") or 0), int(m.get("match_id") or 0)))
        top6 = upcoming[:6]

        featured = select_featured_dont_miss_match(
            all_catalog or [],
            is_favorite_fn=self.is_favorite_fn,
        )

        sig = (
            self._upcoming_filter,
            tuple((m["match_id"], m.get("time_str"), m["match_id"] in self.get_reminded_ids()) for m in top6),
            featured["match_id"] if featured else None,
            bool(featured.get("is_live")) if featured else False,
        )
        self._upcoming_matches = top6
        self._live_match = featured
        if sig != self._last_render_sig:
            self._last_render_sig = sig
            self._render_upcoming_rows()
        self._render_live_now_card()
