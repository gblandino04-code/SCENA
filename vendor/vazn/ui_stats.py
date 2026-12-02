"""Complete multi-sport Statistics panel & Manual Mapping Override dialog for VAZN."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
import tkinter as tk
import customtkinter as ctk


PERIOD_LABELS: Dict[str, str] = {
    "full": "Totale",
    "1H": "1° Tempo",
    "2H": "2° Tempo",
    "ET": "Supplementari",
    "Q1": "Q1",
    "Q2": "Q2",
    "Q3": "Q3",
    "Q4": "Q4",
    "OT": "OT",
    "P1": "1° Periodo",
    "P2": "2° Periodo",
    "P3": "3° Periodo",
    "set1": "Set 1",
    "set2": "Set 2",
    "set3": "Set 3",
    "set4": "Set 4",
    "set5": "Set 5",
    "race": "Gara",
    "weather": "Meteo",
}


def parse_numeric_stat(val: Any) -> Optional[float]:
    """Extract numeric magnitude from strings like '62%', '14 (88%)', '1.45', etc."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s or s in ("-", "N/A", "null", "None"):
        return None
    m = re.search(r"-?\d+(?:[.,]\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "."))
    except ValueError:
        return None


def compute_bar_ratios(home_val: Any, away_val: Any) -> Tuple[float, float, bool]:
    """Return (home_ratio, away_ratio, is_numeric) in [0, 1]. Never fabricates ratios for text rows."""
    h_num = parse_numeric_stat(home_val)
    a_num = parse_numeric_stat(away_val)
    if h_num is None or a_num is None:
        return 0.5, 0.5, False
    h_pos = max(0.0, h_num)
    a_pos = max(0.0, a_num)
    total = h_pos + a_pos
    if total <= 0.0:
        return 0.5, 0.5, True
    return h_pos / total, a_pos / total, True


def sanitize_stats_groups(groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Strip rows/groups whose fields are entirely missing (strictly zero fake zeros)."""
    cleaned: List[Dict[str, Any]] = []
    for grp in groups or []:
        title = str(grp.get("title") or "Statistiche")
        rows_out = []
        for row in grp.get("rows") or []:
            h = row.get("home")
            a = row.get("away")
            h_empty = h is None or str(h).strip() == ""
            a_empty = a is None or str(a).strip() == ""
            if h_empty and a_empty:
                continue
            rows_out.append({
                "label": str(row.get("label") or ""),
                "home": "-" if h_empty else str(h),
                "away": "-" if a_empty else str(a),
                "unit": str(row.get("unit") or ""),
            })
        if rows_out:
            cleaned.append({"title": title, "rows": rows_out})
    return cleaned


def sort_table_rows(
    rows: List[Dict[str, Any]],
    sort_key: str,
    descending: bool = True,
) -> List[Dict[str, Any]]:
    """Sort box-score / lineup / leaderboard dicts numerically when possible, else lexicographically."""
    def _key_fn(r: Dict[str, Any]):
        v = r.get(sort_key)
        num = parse_numeric_stat(v)
        if num is not None:
            return (1, num, str(v or ""))
        return (0, 0.0, str(v or "").lower())

    return sorted(list(rows), key=_key_fn, reverse=descending)


def extract_stats_periods(payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Normalize payload stats into {period_key: stats_dict} supporting list and dict schemas."""
    by_period: Dict[str, Dict[str, Any]] = {}
    multi = payload.get("stats_by_period") or payload.get("statsByPeriod")
    if isinstance(multi, dict):
        for pkey, st in multi.items():
            if isinstance(st, dict) and st.get("groups"):
                by_period[str(pkey)] = st
    single = payload.get("stats")
    if isinstance(single, list):
        for st in single:
            if isinstance(st, dict) and st.get("groups"):
                pk = str(st.get("period") or "full")
                by_period.setdefault(pk, st)
    elif isinstance(single, dict) and single.get("groups"):
        pk = str(single.get("period") or "full")
        by_period.setdefault(pk, single)
    return by_period


def build_tabular_sections(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract tabular datasets (lineups w/ ratings, box scores, F1 standings, cricket scorecards)."""
    sections: List[Dict[str, Any]] = []
    match_info = payload.get("match") or {}
    home_lbl = str(match_info.get("home") or "Casa")
    away_lbl = str(match_info.get("away") or "Ospite")

    lineups = payload.get("lineups") or {}
    for tbl_src in (payload.get("tables"), lineups.get("tables")):
        if isinstance(tbl_src, list):
            for tbl in tbl_src:
                if isinstance(tbl, dict) and tbl.get("rows") and tbl.get("columns"):
                    sections.append(tbl)
    for side_key, side_title in [("home", f"Formazione & Valutazioni — {home_lbl}"), ("away", f"Formazione & Valutazioni — {away_lbl}")]:
        players = lineups.get(side_key) or []
        if not players:
            continue
        rows = []
        for p in players:
            if not isinstance(p, dict):
                continue
            name = p.get("name") or p.get("player_name") or ""
            if not name:
                continue
            row = {
                "#": p.get("number") or p.get("shirtNumber") or "",
                "Giocatore": name,
                "Ruolo": p.get("position") or p.get("pos") or "",
                "Voto": p.get("rating") if p.get("rating") not in (None, "", 0) else "",
                "Min": p.get("minutes") if p.get("minutes") not in (None, "") else "",
            }
            if p.get("points") is not None:
                row["PTS"] = p.get("points")
            if p.get("rebounds") is not None:
                row["REB"] = p.get("rebounds")
            if p.get("assists") is not None:
                row["AST"] = p.get("assists")
            rows.append(row)
        if rows:
            cols = [c for c in ["#", "Giocatore", "Ruolo", "Voto", "Min", "PTS", "REB", "AST"] if any(r.get(c, "") != "" for r in rows)]
            sections.append({"title": side_title, "columns": cols, "rows": rows})

    return sections


class SortableStatsTable(ctk.CTkFrame):
    """Lightweight sortable data table for player ratings, box scores, and race standings."""

    def __init__(self, master: Any, title: str, columns: List[str], rows: List[Dict[str, Any]], **kwargs: Any) -> None:
        super().__init__(
            master,
            fg_color="#121024",
            corner_radius=12,
            border_width=1,
            border_color="#18162A",
            **kwargs,
        )
        self.columns = list(columns)
        self.rows = list(rows)
        self._sort_col = ""
        self._sort_desc = True

        ctk.CTkLabel(
            self, text=title, font=("Inter", 12, "bold"), text_color="#FFFFFF", anchor="w"
        ).pack(fill="x", padx=10, pady=(8, 4))

        self.grid_wrap = ctk.CTkFrame(self, fg_color="transparent")
        self.grid_wrap.pack(fill="x", padx=8, pady=(0, 8))
        self._render_rows()

    def _on_header_click(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = True
        self.rows = sort_table_rows(self.rows, col, descending=self._sort_desc)
        self._render_rows()

    def _render_rows(self) -> None:
        for w in self.grid_wrap.winfo_children():
            w.destroy()
        for ci, col in enumerate(self.columns):
            arrow = (" ▼" if self._sort_desc else " ▲") if self._sort_col == col else ""
            btn = ctk.CTkButton(
                self.grid_wrap,
                text=f"{col}{arrow}",
                height=24,
                fg_color="#19172A",
                hover_color="#1B192C",
                text_color="#FFFFFF",
                font=("Inter", 10, "bold"),
                corner_radius=7,
                command=lambda c=col: self._on_header_click(c),
            )
            btn.grid(row=0, column=ci, sticky="ew", padx=2, pady=(0, 3))
            self.grid_wrap.grid_columnconfigure(ci, weight=2 if col in ("Giocatore", "Pilota", "Team") else 1)

        for ri, row in enumerate(self.rows[:30], start=1):
            bg = "#0A0820" if ri % 2 else "#121024"
            for ci, col in enumerate(self.columns):
                val = row.get(col, "")
                txt = "-" if val in (None, "") else str(val)
                lbl = ctk.CTkLabel(
                    self.grid_wrap,
                    text=txt,
                    fg_color=bg,
                    text_color="#EDEBF8",
                    font=("Inter", 10),
                    anchor="w" if ci <= 1 else "center",
                    padx=6,
                    pady=3,
                )
                lbl.grid(row=ri, column=ci, sticky="ew", padx=2, pady=1)


class CompleteStatsPanel(ctk.CTkFrame):
    """Full sport-aware Statistics view replacing the basic Match Center stats tab."""

    MAX_CONTENT_WIDTH = 580

    def __init__(
        self,
        master: Any,
        on_refresh: Optional[Callable[[], None]] = None,
        on_open_mapping: Optional[Callable[[], None]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, fg_color="transparent", **kwargs)
        self.on_refresh = on_refresh
        self.on_open_mapping = on_open_mapping
        self._payload: Dict[str, Any] = {}
        self._selected_period: str = "full"
        self._cur_col_width: int = 0
        self._last_periods_sig: Any = None
        self._last_body_sig: Any = None

        # Adatta automaticamente alla larghezza disponibile, centrando solo su schermi larghi (>600px)
        self.content_col = ctk.CTkFrame(self, fg_color="transparent")
        self.content_col.pack(fill="x", expand=True, padx=4, pady=2)
        self.bind("<Configure>", self._on_container_resize)
        if master is not None:
            try:
                master.bind("<Configure>", self._on_container_resize, add="+")
            except Exception:
                pass

        # Header meta row: provider attribution + timestamp + actions
        self.meta_bar = ctk.CTkFrame(
            self.content_col,
            fg_color="#121024",
            corner_radius=12,
            border_width=1,
            border_color="#18162A",
        )
        self.meta_bar.pack(fill="x", padx=2, pady=(4, 4))
        meta = self.meta_bar

        self.lbl_attribution = ctk.CTkLabel(
            meta,
            text="Fonte: in attesa dati...",
            font=("Inter", 11),
            text_color="#CFCBEA",
            anchor="w",
            wraplength=200,
        )
        self.lbl_attribution.pack(side="left", fill="x", expand=True, padx=(8, 4), pady=6)

        self.btn_map = ctk.CTkButton(
            meta,
            text="Mapping",
            width=76,
            height=26,
            corner_radius=8,
            fg_color="#19172A",
            hover_color="#1B192C",
            text_color="#EDEBF8",
            border_width=1,
            border_color="#18162A",
            font=("Inter", 10, "bold"),
            command=lambda: self.on_open_mapping() if self.on_open_mapping else None,
        )
        self.btn_map.pack(side="right", padx=(3, 6), pady=6)

        self.btn_refresh = ctk.CTkButton(
            meta,
            text="Aggiorna",
            width=76,
            height=26,
            corner_radius=8,
            fg_color="#6A3DF0",
            hover_color="#7B4FF8",
            text_color="#FFFFFF",
            border_width=0,
            font=("Inter", 10, "bold"),
            command=lambda: self.on_refresh() if self.on_refresh else None,
        )
        self.btn_refresh.pack(side="right", padx=3, pady=6)

        # Period tabs bar (nascosta quando vuota per evitare altezza default 200px di CTkFrame)
        self.period_bar = ctk.CTkFrame(self.content_col, fg_color="transparent", height=28)

        # Body container (centrato e compatto)
        self.body = ctk.CTkFrame(self.content_col, fg_color="transparent", height=0)
        self.body.pack(fill="both", expand=True, padx=0, pady=2)

    def _on_container_resize(self, event: Any = None) -> None:
        ev_widget = getattr(event, "widget", None) if event is not None else None
        if ev_widget is not None:
            try:
                if (
                    ev_widget not in (self, self.master)
                    or not self.winfo_exists()
                    or not self.winfo_ismapped()
                ):
                    return
            except Exception:
                return
        try:
            avail = int(getattr(event, "width", 0) or 0)
            if avail <= 40:
                avail = int(self.winfo_width() or 0)
            if avail <= 40 and self.master is not None:
                avail = int(self.master.winfo_width() or 0)
        except Exception:
            avail = 0
        if avail <= 40:
            return
        if avail > self.MAX_CONTENT_WIDTH + 24:
            target = self.MAX_CONTENT_WIDTH
            if self._cur_col_width != target:
                self._cur_col_width = target
                self.content_col.pack_forget()
                self.content_col.configure(width=target)
                self.content_col.pack(anchor="n", padx=8, pady=2)
        else:
            if self._cur_col_width != 0:
                self._cur_col_width = 0
                self.content_col.pack_forget()
                self.content_col.pack(fill="x", expand=True, padx=4, pady=2)

    def render_payload(self, payload: Optional[Dict[str, Any]]) -> None:
        self._payload = dict(payload or {})
        meta = self._payload.get("providerMeta") or {}
        sources = meta.get("sources") or []
        provider = (
            self._payload.get("provider")
            or meta.get("primarySource")
            or (", ".join(sources) if sources else "-")
        )
        updated_at = self._payload.get("updatedAt") or self._payload.get("updated_at") or meta.get("updatedAtUtc")
        if isinstance(updated_at, (int, float)) and updated_at > 0:
            ts_str = datetime.fromtimestamp(updated_at).strftime("%H:%M:%S")
        elif isinstance(updated_at, str) and updated_at:
            ts_str = updated_at[11:19] if "T" in updated_at and len(updated_at) >= 19 else updated_at
        else:
            ts_str = datetime.now().strftime("%H:%M:%S")

        status = self._payload.get("status") or ("no_data" if provider == "none" else "ok")
        if status == "no_data":
            self.lbl_attribution.configure(text=f"Fonte: {provider} • Nessun dato live")
        else:
            self.lbl_attribution.configure(text=f"Fonte: {provider} • Aggiornato alle {ts_str}")

        periods_map = extract_stats_periods(self._payload)
        if self._selected_period not in periods_map and periods_map:
            self._selected_period = next(iter(periods_map.keys()))

        self._render_period_tabs(list(periods_map.keys()))
        self._render_body(periods_map)

    def _render_period_tabs(self, period_keys: List[str]) -> None:
        sig = (tuple(period_keys), self._selected_period)
        if sig == self._last_periods_sig:
            return
        self._last_periods_sig = sig
        for w in self.period_bar.winfo_children():
            w.destroy()
        if len(period_keys) <= 1 and (not period_keys or period_keys[0] == "full"):
            self.period_bar.pack_forget()
            return
        if not self.period_bar.winfo_manager():
            self.period_bar.pack(fill="x", padx=2, pady=(0, 6), before=self.body)
        for pk in period_keys:
            active = pk == self._selected_period
            label = PERIOD_LABELS.get(pk, pk)
            btn = ctk.CTkButton(
                self.period_bar,
                text=label,
                height=26,
                width=82,
                corner_radius=8,
                fg_color="#6A3DF0" if active else "#19172A",
                hover_color="#7B4FF8" if active else "#1B192C",
                text_color="#FFFFFF" if active else "#EDEBF8",
                border_width=1,
                border_color="#A78BFA" if active else "#18162A",
                font=("Inter", 10, "bold" if active else "normal"),
                command=lambda p=pk: self._select_period(p),
            )
            btn.pack(side="left", padx=(0, 5))

    def _select_period(self, period_key: str) -> None:
        self._selected_period = period_key
        periods_map = extract_stats_periods(self._payload)
        self._render_period_tabs(list(periods_map.keys()))
        self._render_body(periods_map)

    def _render_body(self, periods_map: Dict[str, Dict[str, Any]]) -> None:
        err_msg = self._payload.get("error") or (self._payload.get("providerMeta") or {}).get("emptyReason")
        msg = self._payload.get("message")
        match_info = self._payload.get("match") or {}
        home_name = str(match_info.get("home") or "Casa")
        away_name = str(match_info.get("away") or "Ospite")

        cur_stats = periods_map.get(self._selected_period) or {}
        groups = sanitize_stats_groups(cur_stats.get("groups") or [])
        tables = build_tabular_sections(self._payload)

        body_sig = (
            self._selected_period,
            str(err_msg or ""),
            str(msg or ""),
            home_name,
            away_name,
            json.dumps(groups, sort_keys=True, default=str),
            json.dumps(tables, sort_keys=True, default=str),
        )
        if body_sig == self._last_body_sig and self.body.winfo_children():
            return
        self._last_body_sig = body_sig

        old_body = self.body
        target = ctk.CTkFrame(self.content_col, fg_color="transparent", height=0)

        if not groups and not tables:
            info_txt = err_msg or msg or "Nessuna statistica disponibile per questa partita."
            card = ctk.CTkFrame(
                target,
                fg_color="#121024",
                corner_radius=12,
                border_width=1,
                border_color="#18162A",
            )
            card.pack(fill="x", padx=2, pady=12)
            ctk.CTkLabel(
                card,
                text=info_txt,
                font=("Inter", 12),
                text_color="#EF2B3B" if err_msg else "#CFCBEA",
                wraplength=480,
                justify="center",
            ).pack(padx=16, pady=20)
        else:
            if groups:
                hdr = ctk.CTkFrame(
                    target,
                    fg_color="#19172A",
                    corner_radius=12,
                    border_width=1,
                    border_color="#18162A",
                )
                hdr.pack(fill="x", padx=2, pady=(0, 6))
                hdr.grid_columnconfigure(0, weight=1, uniform="teamhdr")
                hdr.grid_columnconfigure(1, weight=0)
                hdr.grid_columnconfigure(2, weight=1, uniform="teamhdr")
                ctk.CTkLabel(
                    hdr, text=home_name, font=("Inter", 12, "bold"), text_color="#1FA2F3",
                    anchor="w", wraplength=150, justify="left",
                ).grid(row=0, column=0, sticky="w", padx=(10, 4), pady=8)
                ctk.CTkLabel(
                    hdr, text="VS", font=("Inter", 10, "bold"), text_color="#8A87A8", anchor="center"
                ).grid(row=0, column=1, padx=4, pady=8)
                ctk.CTkLabel(
                    hdr, text=away_name, font=("Inter", 12, "bold"), text_color="#A78BFA",
                    anchor="e", wraplength=150, justify="right",
                ).grid(row=0, column=2, sticky="e", padx=(4, 10), pady=8)

            for grp in groups:
                card = ctk.CTkFrame(
                    target,
                    fg_color="#121024",
                    corner_radius=12,
                    border_width=1,
                    border_color="#18162A",
                )
                card.pack(fill="x", padx=2, pady=5)
                ctk.CTkLabel(
                    card,
                    text=grp["title"],
                    font=("Inter", 11, "bold"),
                    text_color="#FFFFFF",
                    anchor="w",
                ).pack(fill="x", padx=12, pady=(8, 4))

                for row in grp["rows"]:
                    self._render_stat_row(card, row)
                ctk.CTkFrame(card, fg_color="transparent", height=4).pack()

            for tbl in tables:
                SortableStatsTable(
                    target,
                    title=str(tbl.get("title") or "Dettaglio"),
                    columns=list(tbl["columns"]),
                    rows=list(tbl["rows"]),
                ).pack(fill="x", padx=2, pady=6)

        self.body = target
        target.pack(fill="both", expand=True, padx=0, pady=2)
        if old_body is not None and old_body.winfo_exists():
            try:
                old_body.pack_forget()
                old_body.destroy()
            except Exception:
                pass

    def _render_stat_row(self, parent: Any, row: Dict[str, Any]) -> None:
        """Single-tk.Canvas stat row (1 HWND instead of nested CTk frames/labels)."""
        unit = f" {row['unit']}" if row.get("unit") else ""
        h_txt = f"{row['home']}{unit}" if row["home"] != "-" else "-"
        a_txt = f"{row['away']}{unit}" if row["away"] != "-" else "-"

        hr, ar, is_num = compute_bar_ratios(row["home"], row["away"])
        h_num = parse_numeric_stat(row["home"])
        a_num = parse_numeric_stat(row["away"])
        h_lead = bool(h_num is not None and a_num is not None and h_num > a_num)
        a_lead = bool(h_num is not None and a_num is not None and a_num > h_num)
        is_zero_pair = bool(h_num == 0 and a_num == 0)

        row_h = 34 if is_num else 24
        bg_hex = "#121024"
        try:
            p_fg = parent.cget("fg_color")
            if isinstance(p_fg, (tuple, list)):
                p_fg = p_fg[-1]
            if isinstance(p_fg, str) and p_fg.startswith("#"):
                bg_hex = p_fg
        except Exception:
            pass

        cnv = tk.Canvas(
            parent,
            height=row_h,
            bg=bg_hex,
            highlightthickness=0,
            bd=0,
        )
        cnv.pack(fill="x", padx=10, pady=3)

        h_col = "#1FA2F3" if h_lead else "#FFFFFF"
        a_col = "#A78BFA" if a_lead else "#FFFFFF"
        lbl_txt = str(row.get("label") or "")

        def _redraw(ev=None):
            try:
                if not cnv.winfo_exists():
                    return
                w = max(120, int((ev.width if ev is not None else cnv.winfo_width()) or 0))
                cnv.delete("all")
                cnv.create_text(
                    2, 10, text=h_txt, fill=h_col,
                    font=("Inter", 10, "bold"), anchor="w",
                )
                cnv.create_text(
                    w // 2, 10, text=lbl_txt, fill="#CFCBEA",
                    font=("Inter", 10), anchor="center",
                )
                cnv.create_text(
                    w - 2, 10, text=a_txt, fill=a_col,
                    font=("Inter", 10, "bold"), anchor="e",
                )
                if is_num:
                    by0, by1 = 23, 29
                    cnv.create_rectangle(0, by0, w, by1, fill="#19172A", outline="")
                    if is_zero_pair:
                        mid = w // 2
                        cnv.create_rectangle(max(0, mid - 1), by0, min(w, mid + 1), by1, fill="#2A2742", outline="")
                    else:
                        split_x = max(2, min(w - 2, int(round(w * hr))))
                        if hr > 0:
                            cnv.create_rectangle(0, by0, max(0, split_x - 1), by1, fill="#1FA2F3", outline="")
                        if hr < 1:
                            cnv.create_rectangle(min(w, split_x + 1), by0, w, by1, fill="#8B5CF6", outline="")
            except Exception:
                pass

        cnv.bind("<Configure>", _redraw)
        cnv.after(10, _redraw)


class MappingOverrideDialog(ctk.CTkToplevel):
    """Admin dialog for viewing and manually overriding stream -> provider match ID mappings."""

    def __init__(
        self,
        master: Any,
        match_key: str,
        match_title: str,
        providers: List[str],
        current_mapping: Optional[Dict[str, Any]],
        on_save: Callable[[str, str], None],
    ) -> None:
        super().__init__(master)
        self.title("Mapping Provider — Admin Override")
        self.geometry("430x270")
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.configure(fg_color="#0A0820")

        ctk.CTkLabel(
            self, text=f"Partita: {match_title}", font=("Inter", 13, "bold"), text_color="#FFFFFF"
        ).pack(anchor="w", padx=16, pady=(14, 2))
        ctk.CTkLabel(
            self, text=f"Match Key: {match_key}", font=("Inter", 10), text_color="#CFCBEA"
        ).pack(anchor="w", padx=16, pady=(0, 10))

        cur_txt = "Automatico (fuzzy / cache)"
        cur_prov = ""
        cur_pid = ""
        if current_mapping:
            cur_prov = str(current_mapping.get("provider_name") or current_mapping.get("provider") or "")
            cur_pid = str(current_mapping.get("provider_match_id") or "")
            is_man = bool(current_mapping.get("manual_override") or current_mapping.get("manual"))
            cur_txt = f"{cur_prov} -> {cur_pid} ({'MANUALE' if is_man else 'AUTO'})"
        ctk.CTkLabel(
            self, text=f"Attuale: {cur_txt}", font=("Inter", 11), text_color="#CFCBEA"
        ).pack(anchor="w", padx=16, pady=(0, 10))

        row1 = ctk.CTkFrame(self, fg_color="transparent")
        row1.pack(fill="x", padx=16, pady=4)
        ctk.CTkLabel(row1, text="Provider:", width=110, anchor="w", text_color="#FFFFFF").pack(side="left")
        self.opt_prov = ctk.CTkOptionMenu(
            row1,
            values=providers or ["fctv33", "api_football", "sofascore", "espn", "openf1", "nhl_api", "mlb_statsapi"],
            corner_radius=9,
            fg_color="#19172A",
            button_color="#23203A",
            button_hover_color="#6A3DF0",
            dropdown_fg_color="#15132A",
            dropdown_hover_color="#1B192C",
            dropdown_text_color="#FFFFFF",
            text_color="#FFFFFF",
        )
        if cur_prov:
            self.opt_prov.set(cur_prov)
        self.opt_prov.pack(side="left", fill="x", expand=True)

        row2 = ctk.CTkFrame(self, fg_color="transparent")
        row2.pack(fill="x", padx=16, pady=6)
        ctk.CTkLabel(row2, text="Provider ID:", width=110, anchor="w", text_color="#FFFFFF").pack(side="left")
        self.ent_id = ctk.CTkEntry(
            row2,
            placeholder_text="es. 1234567",
            corner_radius=8,
            fg_color="#121024",
            border_color="#18162A",
            text_color="#FFFFFF",
        )
        if cur_pid:
            self.ent_id.insert(0, cur_pid)
        self.ent_id.pack(side="left", fill="x", expand=True)

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=16)

        def _submit() -> None:
            on_save(self.opt_prov.get(), self.ent_id.get().strip())
            self.destroy()

        ctk.CTkButton(
            btns,
            text="Annulla",
            corner_radius=8,
            fg_color="#19172A",
            hover_color="#1B192C",
            text_color="#EDEBF8",
            border_width=1,
            border_color="#18162A",
            command=self.destroy,
        ).pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            btns,
            text="Salva Override",
            corner_radius=8,
            fg_color="#6A3DF0",
            hover_color="#7B4FF8",
            text_color="#FFFFFF",
            border_width=0,
            command=_submit,
        ).pack(side="right")
