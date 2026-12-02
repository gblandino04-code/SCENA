"""Centro Squadre & Giocatori UI panel for VAZN (Transfermarkt.it Pro + Multi-Sport).

Features:
- Sport selector + Entity filter (Tutti / Squadre / Giocatori) + instant search
- Football powered by Transfermarkt.it:
  * Club profiles: HD crest, squad market value, stadium, average age, foreigners,
    national players, full squad with EVERY player's portrait photo & market value
    (each player clickable!), match history & calendar, home/away record, standings
  * Player profiles: HD portrait, clickable current club, current & peak market value,
    complete biographical/contract table, full transfer history, market value timeline
- All other sports (Basketball, Tennis, F1, NFL, NHL, MLB, Rugby, Volleyball, etc.)
  powered by ESPN + TheSportsDB.
"""

from __future__ import annotations

import io
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

import customtkinter as ctk
import requests
from PIL import Image

from team_hub_service import HUB_SPORTS, TeamHubService, USER_AGENT

# VAZN Dark Purple Tokens (consistent with ui_theme_tokens.py)
H_BG_ROOT = ("#ECEEF3", "#07051A")
H_BG_CARD = ("#FFFFFF", "#121024")
H_BG_CARD_ALT = ("#F3F5FA", "#19172A")
H_BG_HOVER = ("#EDF2FF", "#1B192C")
H_BG_INPUT = ("#E2E6F0", "#121024")
H_BORDER = ("#CBD5E1", "#18162A")
H_ACCENT = "#6A3DF0"
H_ACCENT_HOV = "#7B4FF8"
H_ACCENT_LIGHT = "#A78BFA"
H_MV_BG = ("#DBEAFE", "#171D46")
H_MV_FG = ("#1D4ED8", "#A78BFA")
H_TEXT_MAIN = ("#0F172A", "#FFFFFF")
H_TEXT_SUB = ("#334155", "#CFCBEA")
H_TEXT_DIM = ("#64748B", "#8A87A8")
H_WIN = "#22C55E"
H_WIN_BG = ("#DCFCE7", "#12261F")
H_DRAW = "#F59E0B"
H_DRAW_BG = ("#FEF3C7", "#292014")
H_LOSS = "#EF2B3B"
H_LOSS_BG = ("#FEE2E2", "#2C101B")

_QUICK_PICKS_BY_SPORT: Dict[str, List[Tuple[str, str, str]]] = {
    "all": [
        ("AS Roma", "soccer", "team"),
        ("Inter", "soccer", "team"),
        ("Juventus", "soccer", "team"),
        ("PSG", "soccer", "team"),
        ("Paulo Dybala", "soccer", "player"),
        ("Lautaro Martínez", "soccer", "player"),
        ("Kylian Mbappé", "soccer", "player"),
        ("Lakers", "basketball", "team"),
        ("Jannik Sinner", "tennis", "player"),
    ],
    "soccer": [
        ("AS Roma", "soccer", "team"),
        ("Inter", "soccer", "team"),
        ("Juventus", "soccer", "team"),
        ("AC Milan", "soccer", "team"),
        ("Napoli", "soccer", "team"),
        ("PSG", "soccer", "team"),
        ("Paulo Dybala", "soccer", "player"),
        ("Lautaro Martínez", "soccer", "player"),
        ("Kylian Mbappé", "soccer", "player"),
        ("Lamine Yamal", "soccer", "player"),
    ],
    "basketball": [
        ("Lakers", "basketball", "team"),
        ("Boston Celtics", "basketball", "team"),
        ("Golden State Warriors", "basketball", "team"),
        ("Chicago Bulls", "basketball", "team"),
        ("Milwaukee Bucks", "basketball", "team"),
    ],
    "tennis": [
        ("Jannik Sinner", "tennis", "player"),
        ("Carlos Alcaraz", "tennis", "player"),
        ("Novak Djokovic", "tennis", "player"),
        ("Lorenzo Musetti", "tennis", "player"),
    ],
    "football": [
        ("Kansas City Chiefs", "football", "team"),
        ("San Francisco 49ers", "football", "team"),
        ("Buffalo Bills", "football", "team"),
    ],
    "hockey": [
        ("Toronto Maple Leafs", "hockey", "team"),
        ("Edmonton Oilers", "hockey", "team"),
        ("New York Rangers", "hockey", "team"),
    ],
    "baseball": [
        ("New York Yankees", "baseball", "team"),
        ("Los Angeles Dodgers", "baseball", "team"),
    ],
    "motorsport": [
        ("Scuderia Ferrari", "motorsport", "team"),
        ("Red Bull Racing", "motorsport", "team"),
        ("Mercedes", "motorsport", "team"),
        ("McLaren", "motorsport", "team"),
    ],
    "rugby": [("Italy", "rugby", "team"), ("France", "rugby", "team"), ("Ireland", "rugby", "team")],
    "volleyball": [("Perugia", "volleyball", "team"), ("Trentino Volley", "volleyball", "team"), ("Lube Civitanova", "volleyball", "team")],
    "handball": [("Barcelona", "handball", "team"), ("THW Kiel", "handball", "team")],
    "cricket": [("India", "cricket", "team"), ("Australia", "cricket", "team")],
    "mma": [("Islam Makhachev", "mma", "player"), ("Ilia Topuria", "mma", "player")],
}

_IMG_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="vazn_tm_img")


def _load_pil_image(
    local_path: Optional[str],
    url: Optional[str],
    size: Tuple[int, int],
    cover: bool = False,
) -> Optional[Image.Image]:
    raw_bytes = None
    if local_path and os.path.isfile(local_path):
        try:
            with open(local_path, "rb") as f:
                raw_bytes = f.read()
        except Exception:
            raw_bytes = None
    if raw_bytes is None and url:
        try:
            r = requests.get(
                url,
                headers={"User-Agent": USER_AGENT, "Referer": "https://www.transfermarkt.it/"},
                timeout=6.0,
            )
            if r.status_code == 200 and r.content and len(r.content) > 100:
                raw_bytes = r.content
        except Exception:
            raw_bytes = None
    if not raw_bytes:
        return None
    try:
        im = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
        if cover:
            tw, th = size
            scale = max(tw / max(1, im.width), th / max(1, im.height))
            nw, nh = max(1, int(round(im.width * scale))), max(1, int(round(im.height * scale)))
            im = im.resize((nw, nh), Image.Resampling.LANCZOS)
            lx = max(0, (nw - tw) // 2)
            ty = max(0, int((nh - th) * 0.18))  # Keep head/face centered near top
            return im.crop((lx, ty, lx + tw, ty + th))
        im.thumbnail(size, Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", size, (0, 0, 0, 0))
        ox = (size[0] - im.width) // 2
        oy = (size[1] - im.height) // 2
        canvas.paste(im, (ox, oy), im)
        return canvas
    except Exception:
        return None


class TeamHubPanel(ctk.CTkFrame):
    """Dedicated multi-sport & Transfermarkt.it Club/Player Hub panel."""

    def __init__(
        self,
        master: Any,
        local_logo_resolver: Optional[Callable[..., Optional[str]]] = None,
        on_back_to_matches: Optional[Callable[[], None]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, fg_color=H_BG_ROOT, corner_radius=0, **kwargs)
        self.service = TeamHubService(local_logo_resolver=local_logo_resolver)
        self.on_back_to_matches = on_back_to_matches

        self._sport_label_to_key = {lbl: key for key, lbl in HUB_SPORTS}
        self._sport_key_to_label = {key: lbl for key, lbl in HUB_SPORTS}
        self._selected_sport_key: str = "soccer"
        self._entity_filter: str = "all"  # "all" | "team" | "player"
        self._req_id: int = 0
        self._last_results: List[Dict[str, Any]] = []
        self._last_query: str = ""
        self._nav_stack: List[Tuple[str, Any]] = []
        self._current_item: Optional[Dict[str, Any]] = None
        self._current_profile: Optional[Dict[str, Any]] = None
        self._active_profile_tab: str = "overview"
        self._roster_filter_text: str = ""
        self._img_cache: Dict[str, ctk.CTkImage] = {}
        self._ent_filter_btns: Dict[str, ctk.CTkButton] = {}

        self._build_header()
        self._build_body_shell()
        self._render_home_state()

    # ------------------------------------------------------------------
    # HEADER & CONTROLS
    # ------------------------------------------------------------------
    def _build_header(self) -> None:
        top = ctk.CTkFrame(self, fg_color=H_BG_ROOT, corner_radius=0)
        top.pack(fill="x", padx=24, pady=(12, 8))

        title_row = ctk.CTkFrame(top, fg_color="transparent")
        title_row.pack(fill="x", pady=(0, 10))

        ctk.CTkFrame(title_row, fg_color=H_ACCENT, width=4, height=24, corner_radius=2).pack(side="left", padx=(0, 10), pady=2)

        ctk.CTkLabel(
            title_row,
            text="Statistiche — Centro Squadre e Informazioni",
            font=ctk.CTkFont("Inter", 20, "bold"),
            text_color=H_TEXT_MAIN,
            anchor="w",
        ).pack(side="left")

        ctk.CTkLabel(
            title_row,
            text="  •  Calcio via Transfermarkt.it (foto rosa, valori, trasferimenti) + Tutti gli altri Sport",
            font=ctk.CTkFont("Inter", 12),
            text_color=H_TEXT_DIM,
            anchor="w",
        ).pack(side="left", pady=(3, 0))

        if callable(self.on_back_to_matches):
            ctk.CTkButton(
                title_row,
                text="Top Matches",
                width=126,
                height=34,
                corner_radius=10,
                fg_color=H_BG_CARD,
                hover_color=H_BG_HOVER,
                text_color=H_TEXT_MAIN,
                border_width=1,
                border_color=H_BORDER,
                font=ctk.CTkFont("Inter", 12, "bold"),
                command=self.on_back_to_matches,
            ).pack(side="right")

        # Main search & filters bar
        ctrl = ctk.CTkFrame(
            top,
            fg_color=H_BG_CARD,
            corner_radius=14,
            border_width=1,
            border_color=H_BORDER,
        )
        ctrl.pack(fill="x", pady=(0, 8))

        self._sport_var = ctk.StringVar(value=self._sport_key_to_label["soccer"])
        self._sport_menu = ctk.CTkOptionMenu(
            ctrl,
            variable=self._sport_var,
            values=[lbl for _, lbl in HUB_SPORTS],
            width=168,
            height=38,
            corner_radius=10,
            fg_color=H_BG_INPUT,
            button_color=H_BG_CARD_ALT,
            button_hover_color=H_ACCENT,
            dropdown_fg_color=H_BG_CARD,
            dropdown_hover_color=H_BG_HOVER,
            text_color=H_TEXT_MAIN,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=self._on_sport_changed,
        )
        self._sport_menu.pack(side="left", padx=(10, 6), pady=10)

        # Entity filter pills: Tutti / Squadre / Giocatori
        ent_wrap = ctk.CTkFrame(ctrl, fg_color=H_BG_INPUT, corner_radius=10)
        ent_wrap.pack(side="left", padx=(0, 8), pady=10)
        for ek, elbl in (("all", "Tutti"), ("team", "Squadre"), ("player", "Giocatori")):
            b = ctk.CTkButton(
                ent_wrap,
                text=elbl,
                width=68 if ek != "all" else 52,
                height=32,
                corner_radius=8,
                fg_color=H_ACCENT if ek == "all" else "transparent",
                hover_color=H_ACCENT_HOV if ek == "all" else H_BG_HOVER,
                text_color="#FFFFFF" if ek == "all" else H_TEXT_SUB,
                font=ctk.CTkFont("Segoe UI", 11, "bold"),
                command=lambda k=ek: self._set_entity_filter(k),
            )
            b.pack(side="left", padx=2, pady=3)
            self._ent_filter_btns[ek] = b

        self._query_entry = ctk.CTkEntry(
            ctrl,
            placeholder_text="🔍  Cerca squadra o giocatore (es. Roma, PSG, Dybala, Mbappé, Lakers, Sinner)...",
            placeholder_text_color=H_TEXT_DIM,
            height=38,
            corner_radius=10,
            fg_color=H_BG_INPUT,
            border_width=1,
            border_color=H_BORDER,
            font=ctk.CTkFont("Segoe UI", 13),
            text_color=H_TEXT_MAIN,
        )
        self._query_entry.pack(side="left", fill="x", expand=True, padx=(0, 8), pady=10)
        self._query_entry.bind("<Return>", lambda _e: self.run_search())

        self._search_btn = ctk.CTkButton(
            ctrl,
            text="Cerca",
            width=92,
            height=38,
            corner_radius=10,
            fg_color=H_ACCENT,
            hover_color=H_ACCENT_HOV,
            text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=self.run_search,
        )
        self._search_btn.pack(side="right", padx=(0, 10), pady=10)

        # Quick picks bar
        self._quick_row = ctk.CTkFrame(top, fg_color="transparent")
        self._quick_row.pack(fill="x", pady=(0, 2))
        self._rebuild_quick_picks()

    def _set_entity_filter(self, key: str) -> None:
        self._entity_filter = key
        for ek, btn in self._ent_filter_btns.items():
            act = ek == key
            btn.configure(
                fg_color=H_ACCENT if act else "transparent",
                hover_color=H_ACCENT_HOV if act else H_BG_HOVER,
                text_color="#FFFFFF" if act else H_TEXT_SUB,
            )
        q = self._query_entry.get().strip()
        if len(q) >= 2:
            self.run_search()

    def _rebuild_quick_picks(self) -> None:
        for w in self._quick_row.winfo_children():
            w.destroy()
        picks = _QUICK_PICKS_BY_SPORT.get(self._selected_sport_key) or _QUICK_PICKS_BY_SPORT["all"]
        ctk.CTkLabel(
            self._quick_row,
            text="Rapidi:",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=H_TEXT_DIM,
        ).pack(side="left", padx=(2, 8))
        for label, sp_key, ent_k in picks[:9]:
            ico = "👤 " if ent_k == "player" else ""
            ctk.CTkButton(
                self._quick_row,
                text=f"{ico}{label}",
                height=26,
                width=0,
                corner_radius=13,
                fg_color=H_BG_CARD,
                hover_color=H_BG_HOVER,
                text_color=H_TEXT_SUB,
                border_width=1,
                border_color=H_BORDER,
                font=ctk.CTkFont("Segoe UI", 11),
                command=lambda q=label, sk=sp_key, ek=ent_k: self._quick_search_and_open(q, sk, ek),
            ).pack(side="left", padx=(0, 6))

    def _build_body_shell(self) -> None:
        self.scroll = ctk.CTkScrollableFrame(self, fg_color=H_BG_ROOT, corner_radius=0)
        self.scroll.pack(fill="both", expand=True, padx=16, pady=(0, 12))

    def _swap_scroll_content(self, builder: Callable[[ctk.CTkFrame], None]) -> None:
        old_children = list(self.scroll.winfo_children())
        inner = ctk.CTkFrame(self.scroll, fg_color="transparent")
        builder(inner)
        inner.pack(fill="both", expand=True, padx=8, pady=4)
        for w in old_children:
            try:
                w.destroy()
            except Exception:
                pass
        try:
            self.scroll._parent_canvas.yview_moveto(0.0)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # INTERACTIONS & ASYNC NAVIGATION
    # ------------------------------------------------------------------
    def focus_search(self) -> None:
        try:
            if hasattr(self._query_entry, "_entry"):
                self._query_entry._entry.focus_set()
            else:
                self._query_entry.focus_set()
        except Exception:
            pass

    def _on_sport_changed(self, chosen_label: str) -> None:
        self._selected_sport_key = self._sport_label_to_key.get(chosen_label, "all")
        self._rebuild_quick_picks()
        q = self._query_entry.get().strip()
        if len(q) >= 2:
            self.run_search()

    def _quick_search_and_open(self, query: str, sport_key: str, entity_filter: str = "all") -> None:
        self._selected_sport_key = sport_key
        self._sport_var.set(self._sport_key_to_label.get(sport_key, "Tutti gli Sport"))
        self._entity_filter = entity_filter
        for ek, btn in self._ent_filter_btns.items():
            act = ek == entity_filter
            btn.configure(
                fg_color=H_ACCENT if act else "transparent",
                hover_color=H_ACCENT_HOV if act else H_BG_HOVER,
                text_color="#FFFFFF" if act else H_TEXT_SUB,
            )
        self._rebuild_quick_picks()
        try:
            if hasattr(self._query_entry, "_deactivate_placeholder"):
                self._query_entry._deactivate_placeholder()
            self._query_entry.delete(0, "end")
            self._query_entry.insert(0, query)
        except Exception:
            pass
        self.run_search(auto_open_first=True)

    def run_search(self, auto_open_first: bool = False) -> None:
        q = self._query_entry.get().strip()
        if len(q) < 2:
            self._render_home_state(hint="Inserisci almeno 2 caratteri per cercare una squadra o un giocatore.")
            return

        self._req_id += 1
        req_id = self._req_id
        sp_key = self._selected_sport_key
        ef = self._entity_filter
        self._last_query = q
        src_hint = "Transfermarkt.it" if sp_key == "soccer" else self._sport_key_to_label.get(sp_key, "Tutti gli Sport")
        self._render_loading(f"Ricerca '{q}' su {src_hint}...")

        def _worker() -> None:
            results = self.service.search_entities(q, sport_key=sp_key, limit=20, entity_filter=ef)

            def _apply() -> None:
                if not self.winfo_exists() or req_id != self._req_id:
                    return
                self._last_results = results
                self._nav_stack = []
                if auto_open_first and results:
                    self.open_entity(results[0], push_history=False)
                else:
                    self._render_search_results(q, results)

            self.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def open_entity(self, item: Dict[str, Any], push_history: bool = True) -> None:
        if push_history and self._current_profile is not None:
            self._nav_stack.append(("profile", (self._current_item, self._current_profile, self._active_profile_tab)))
            if len(self._nav_stack) > 12:
                self._nav_stack.pop(0)

        self._req_id += 1
        req_id = self._req_id
        self._current_item = item
        self._active_profile_tab = "roster" if item.get("kind") == "tm_club" else "overview"
        self._roster_filter_text = ""
        self._render_loading(f"Caricamento scheda completa di {item.get('name', 'Scheda')}...")

        def _worker() -> None:
            profile = self.service.fetch_entity_profile(item)

            def _apply() -> None:
                if not self.winfo_exists() or req_id != self._req_id:
                    return
                self._current_profile = profile
                self._render_profile_view()

            self.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def _go_back(self) -> None:
        if self._nav_stack:
            kind, payload = self._nav_stack.pop()
            if kind == "profile":
                self._current_item, self._current_profile, self._active_profile_tab = payload
                self._render_profile_view()
                return
        if self._last_results:
            self._render_search_results(self._last_query or self._query_entry.get().strip(), self._last_results)
        else:
            self._render_home_state()

    # ------------------------------------------------------------------
    # IMAGE HELPER (pooled async loading with RAM cache)
    # ------------------------------------------------------------------
    def _bind_image_async(
        self,
        label_widget: ctk.CTkLabel,
        local_path: Optional[str],
        url: Optional[str],
        size: Tuple[int, int],
        fallback_text: str = "",
        cover: bool = False,
    ) -> None:
        cache_key = f"{local_path or ''}|{url or ''}|{size[0]}x{size[1]}|{int(cover)}"
        cached = self._img_cache.get(cache_key)
        if cached is not None:
            try:
                label_widget.configure(image=cached, text="")
            except Exception:
                pass
            return

        if local_path and os.path.isfile(local_path):
            im = _load_pil_image(local_path, None, size, cover=cover)
            if im is not None:
                cimg = ctk.CTkImage(light_image=im, dark_image=im, size=size)
                self._img_cache[cache_key] = cimg
                try:
                    label_widget.configure(image=cimg, text="")
                except Exception:
                    pass
                return

        if fallback_text:
            try:
                label_widget.configure(text=fallback_text)
            except Exception:
                pass

        if not url:
            return

        def _dl() -> None:
            im = _load_pil_image(None, url, size, cover=cover)
            if im is None:
                return

            def _set() -> None:
                if not self.winfo_exists():
                    return
                cimg = ctk.CTkImage(light_image=im, dark_image=im, size=size)
                self._img_cache[cache_key] = cimg
                try:
                    if label_widget.winfo_exists():
                        label_widget.configure(image=cimg, text="")
                except Exception:
                    pass

            try:
                self.after(0, _set)
            except Exception:
                pass

        try:
            _IMG_POOL.submit(_dl)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # VIEWS: HOME / LOADING / SEARCH RESULTS
    # ------------------------------------------------------------------
    def _render_home_state(self, hint: str = "") -> None:
        def _build(inner: ctk.CTkFrame) -> None:
            card = ctk.CTkFrame(inner, fg_color=H_BG_CARD, corner_radius=16, border_width=1, border_color=H_BORDER)
            card.pack(fill="x", pady=16)

            ctk.CTkLabel(
                card,
                text="Cerca Squadre e Giocatori come su Transfermarkt",
                font=ctk.CTkFont("Segoe UI", 18, "bold"),
                text_color=H_TEXT_MAIN,
            ).pack(pady=(24, 6), padx=20)

            ctk.CTkLabel(
                card,
                text=hint or (
                    "Nel Calcio puoi cercare sia Club (es. AS Roma, Inter, PSG) che singoli Giocatori (es. Dybala, Mbappé, Yamal) "
                    "con foto reali di tutta la rosa, valori di mercato, storico trasferimenti, partite e classifica da Transfermarkt.it. "
                    "Cambiando sport puoi esplorare anche Basket, Tennis, F1, Hockey, Baseball, NFL e tutti gli altri sport."
                ),
                font=ctk.CTkFont("Segoe UI", 12),
                text_color=H_TEXT_SUB,
                wraplength=720,
                justify="center",
            ).pack(pady=(0, 18), padx=24)

            feats = ctk.CTkFrame(card, fg_color="transparent")
            feats.pack(pady=(0, 22))
            for ico, title, sub in (
                ("👕", "Rosa con Foto", "Ritratto reale, ruolo, età e valore € di ogni giocatore"),
                ("👤", "Schede Giocatori", "Anagrafica completa, piede, scadenza e picco di mercato"),
                ("🔄", "Trasferimenti", "Storico completo cessioni, prestiti e costi Transfermarkt"),
                ("📅", "Partite & Classifica", "Bilancio casa/trasferta, risultati e calendario"),
            ):
                b = ctk.CTkFrame(feats, fg_color=H_BG_CARD_ALT, corner_radius=12, border_width=1, border_color=H_BORDER, width=192, height=94)
                b.pack(side="left", padx=6, pady=4)
                b.pack_propagate(False)
                ctk.CTkLabel(b, text=f"{ico}  {title}", font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=H_TEXT_MAIN).pack(pady=(14, 4), padx=8)
                ctk.CTkLabel(b, text=sub, font=ctk.CTkFont("Segoe UI", 10), text_color=H_TEXT_DIM, wraplength=170, justify="center").pack(padx=8)

        self._swap_scroll_content(_build)

    def _render_loading(self, text: str) -> None:
        def _build(inner: ctk.CTkFrame) -> None:
            box = ctk.CTkFrame(inner, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            box.pack(fill="x", pady=20)
            ctk.CTkLabel(
                box,
                text=f"⏳  {text}",
                font=ctk.CTkFont("Segoe UI", 13, "bold"),
                text_color=H_ACCENT_LIGHT,
            ).pack(pady=34, padx=20)

        self._swap_scroll_content(_build)

    def _render_search_results(self, query: str, results: List[Dict[str, Any]]) -> None:
        def _build(inner: ctk.CTkFrame) -> None:
            hdr = ctk.CTkFrame(inner, fg_color="transparent")
            hdr.pack(fill="x", pady=(4, 10))
            ctk.CTkLabel(
                hdr,
                text=f"Risultati per '{query}' ({len(results)})",
                font=ctk.CTkFont("Segoe UI", 14, "bold"),
                text_color=H_TEXT_MAIN,
            ).pack(side="left")

            if not results:
                empty = ctk.CTkFrame(inner, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
                empty.pack(fill="x", pady=10)
                ctk.CTkLabel(
                    empty,
                    text=f"Nessun risultato trovato per '{query}'.\nProva con un altro nome o cambia il filtro Squadre / Giocatori / Sport.",
                    font=ctk.CTkFont("Segoe UI", 12),
                    text_color=H_TEXT_SUB,
                    justify="center",
                ).pack(pady=28, padx=20)
                return

            for item in results:
                is_player = item.get("kind") in ("tm_player", "player")
                row = ctk.CTkFrame(inner, fg_color=H_BG_CARD, corner_radius=12, border_width=1, border_color=H_BORDER)
                row.pack(fill="x", pady=4)

                box_w, box_h = (48, 58) if is_player else (52, 52)
                img_sz = (44, 54) if is_player else (38, 38)
                ico_box = ctk.CTkFrame(row, fg_color=H_BG_CARD_ALT, corner_radius=10, width=box_w, height=box_h)
                ico_box.pack(side="left", padx=(12, 12), pady=8)
                ico_box.pack_propagate(False)
                ico_lbl = ctk.CTkLabel(ico_box, text="", font=ctk.CTkFont("Segoe UI", 14, "bold"), text_color=H_TEXT_SUB)
                ico_lbl.pack(expand=True)
                initials = "".join(p[0] for p in str(item.get("name") or "?").split()[:2]).upper()
                self._bind_image_async(
                    ico_lbl,
                    item.get("local_logo_path"),
                    item.get("logo_url"),
                    img_sz,
                    fallback_text=initials,
                    cover=is_player,
                )

                info = ctk.CTkFrame(row, fg_color="transparent")
                info.pack(side="left", fill="both", expand=True, pady=10)

                name_row = ctk.CTkFrame(info, fg_color="transparent")
                name_row.pack(fill="x")
                ctk.CTkLabel(
                    name_row,
                    text=item["name"],
                    font=ctk.CTkFont("Segoe UI", 14, "bold"),
                    text_color=H_TEXT_MAIN,
                    anchor="w",
                ).pack(side="left")

                kind_tag = "GIOCATORE" if is_player else "CLUB"
                tag_bg = H_MV_BG if is_player else H_BG_CARD_ALT
                tag_fg = H_MV_FG if is_player else H_ACCENT_LIGHT
                ctk.CTkLabel(
                    name_row,
                    text=kind_tag,
                    corner_radius=6,
                    fg_color=tag_bg,
                    text_color=tag_fg,
                    font=ctk.CTkFont("Segoe UI", 9, "bold"),
                    padx=7,
                    pady=1,
                ).pack(side="left", padx=8)

                sub_parts = [item.get("sport_label") or "Sport"]
                if item.get("league"):
                    sub_parts.append(item["league"])
                ctk.CTkLabel(
                    info,
                    text="  •  ".join(sub_parts),
                    font=ctk.CTkFont("Segoe UI", 11),
                    text_color=H_TEXT_SUB,
                    anchor="w",
                ).pack(fill="x", pady=(2, 0))

                ctk.CTkButton(
                    row,
                    text="Apri Scheda →",
                    width=118,
                    height=34,
                    corner_radius=10,
                    fg_color=H_ACCENT,
                    hover_color=H_ACCENT_HOV,
                    text_color="#FFFFFF",
                    font=ctk.CTkFont("Segoe UI", 11, "bold"),
                    command=lambda it=item: self.open_entity(it),
                ).pack(side="right", padx=(8, 14), pady=12)

                if item.get("market_value"):
                    ctk.CTkLabel(
                        row,
                        text=item["market_value"],
                        corner_radius=8,
                        fg_color=H_MV_BG,
                        text_color=H_MV_FG,
                        font=ctk.CTkFont("Consolas", 11, "bold"),
                        padx=10,
                        pady=5,
                    ).pack(side="right", padx=4)

        self._swap_scroll_content(_build)

    # ------------------------------------------------------------------
    # PROFILE VIEW ROUTER (Club vs Transfermarkt Player vs Multi-Sport Athlete)
    # ------------------------------------------------------------------
    def _set_profile_tab(self, tab_key: str) -> None:
        self._active_profile_tab = tab_key
        self._render_profile_view()

    def _render_profile_view(self) -> None:
        prof = self._current_profile
        if not prof:
            self._render_home_state()
            return
        if prof.get("kind") == "tm_player":
            self._render_tm_player_profile(prof)
        else:
            self._render_club_or_athlete_profile(prof)

    # ------------------------------------------------------------------
    # TRANSFERMARKT PLAYER PROFILE (HD Portrait + Info + Transfers + MV Timeline)
    # ------------------------------------------------------------------
    def _render_tm_player_profile(self, prof: Dict[str, Any]) -> None:
        if self._active_profile_tab not in ("overview", "transfers", "mv_history"):
            self._active_profile_tab = "overview"

        def _build(inner: ctk.CTkFrame) -> None:
            # Top nav
            nav = ctk.CTkFrame(inner, fg_color="transparent")
            nav.pack(fill="x", pady=(0, 8))
            if self._nav_stack or self._last_results:
                back_lbl = "←  Indietro" if self._nav_stack else "←  Torna ai risultati"
                ctk.CTkButton(
                    nav, text=back_lbl, width=150, height=30, corner_radius=8,
                    fg_color=H_BG_CARD, hover_color=H_BG_HOVER, text_color=H_TEXT_MAIN,
                    border_width=1, border_color=H_BORDER, font=ctk.CTkFont("Segoe UI", 11, "bold"),
                    command=self._go_back,
                ).pack(side="left")

            ctk.CTkLabel(nav, text="Fonte: Transfermarkt.it", font=ctk.CTkFont("Segoe UI", 11), text_color=H_TEXT_DIM).pack(side="right", padx=(8, 0))
            if self._current_item is not None:
                ctk.CTkButton(
                    nav, text="⟳ Aggiorna", width=92, height=30, corner_radius=8,
                    fg_color=H_BG_CARD, hover_color=H_ACCENT, text_color=H_TEXT_MAIN,
                    border_width=1, border_color=H_BORDER, font=ctk.CTkFont("Segoe UI", 11, "bold"),
                    command=lambda: (self.service.tm._cache.clear(), self.open_entity(self._current_item, push_history=False)),
                ).pack(side="right", padx=6)

            # HERO CARD (Transfermarkt style)
            hero = ctk.CTkFrame(inner, fg_color=H_BG_CARD, corner_radius=16, border_width=1, border_color=H_BORDER)
            hero.pack(fill="x", pady=(0, 12))

            p_wrap = ctk.CTkFrame(hero, fg_color=H_BG_CARD_ALT, corner_radius=14, width=112, height=144, border_width=1, border_color=H_BORDER)
            p_wrap.pack(side="left", padx=(16, 16), pady=16)
            p_wrap.pack_propagate(False)
            p_lbl = ctk.CTkLabel(p_wrap, text="", font=ctk.CTkFont("Segoe UI", 24, "bold"), text_color=H_TEXT_SUB)
            p_lbl.pack(expand=True)
            initials = "".join(p[0] for p in str(prof.get("name") or "?").split()[:2]).upper()
            self._bind_image_async(p_lbl, None, prof.get("logo_url"), (104, 136), fallback_text=initials, cover=True)

            mid = ctk.CTkFrame(hero, fg_color="transparent")
            mid.pack(side="left", fill="both", expand=True, pady=16)

            title_txt = f"#{prof['jersey']}  {prof['name']}" if prof.get("jersey") else prof["name"]
            ctk.CTkLabel(mid, text=title_txt, font=ctk.CTkFont("Segoe UI", 23, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(fill="x")

            # Clickable current club pill + position
            club_row = ctk.CTkFrame(mid, fg_color="transparent")
            club_row.pack(fill="x", pady=(4, 8))
            if prof.get("club_name"):
                if prof.get("club_id"):
                    c_item = {
                        "kind": "tm_club",
                        "source": "transfermarkt",
                        "name": prof["club_name"],
                        "tm_id": prof["club_id"],
                        "tm_slug": prof.get("club_slug") or "club",
                        "sport_label": "Calcio",
                        "logo_url": prof.get("club_crest") or "",
                    }
                    ctk.CTkButton(
                        club_row,
                        text=f"🛡  {prof['club_name']}  →",
                        height=30,
                        width=0,
                        corner_radius=8,
                        fg_color=H_BG_CARD_ALT,
                        hover_color=H_ACCENT,
                        text_color=H_ACCENT_LIGHT,
                        border_width=1,
                        border_color=H_BORDER,
                        font=ctk.CTkFont("Segoe UI", 12, "bold"),
                        command=lambda ci=c_item: self.open_entity(ci),
                    ).pack(side="left", padx=(0, 10))
                else:
                    ctk.CTkLabel(club_row, text=f"🛡  {prof['club_name']}", font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=H_ACCENT_LIGHT).pack(side="left", padx=(0, 10))

            if prof.get("position"):
                ctk.CTkLabel(
                    club_row, text=prof["position"], corner_radius=8,
                    fg_color=H_BG_CARD_ALT, text_color=H_TEXT_MAIN,
                    font=ctk.CTkFont("Segoe UI", 11, "bold"), padx=10, pady=4,
                ).pack(side="left")

            # Quick bio chips
            sub_bits = []
            for k_it in ("Nato il (Età)", "Altezza", "Piede", "Nazionalità", "Scadenza Contratto"):
                for kl, kv in prof.get("key_stats") or []:
                    if kl == k_it:
                        sub_bits.append(f"{kl}: {kv}")
            if sub_bits:
                ctk.CTkLabel(
                    mid,
                    text="   •   ".join(sub_bits[:4]),
                    font=ctk.CTkFont("Segoe UI", 11),
                    text_color=H_TEXT_SUB,
                    anchor="w",
                    wraplength=560,
                    justify="left",
                ).pack(fill="x", pady=(2, 0))

            # Right side: Current Market Value + Career Peak
            right = ctk.CTkFrame(hero, fg_color="transparent")
            right.pack(side="right", padx=16, pady=16)
            if prof.get("mv_current"):
                mv_box = ctk.CTkFrame(right, fg_color=H_MV_BG, corner_radius=12, border_width=1, border_color=H_MV_FG)
                mv_box.pack(anchor="e", pady=(0, 8))
                ctk.CTkLabel(mv_box, text="VALORE DI MERCATO", font=ctk.CTkFont("Segoe UI", 9, "bold"), text_color=H_MV_FG).pack(padx=14, pady=(8, 0))
                ctk.CTkLabel(mv_box, text=prof["mv_current"], font=ctk.CTkFont("Consolas", 18, "bold"), text_color=H_TEXT_MAIN).pack(padx=14, pady=(0, 2))
                if prof.get("mv_updated"):
                    ctk.CTkLabel(mv_box, text=prof["mv_updated"], font=ctk.CTkFont("Segoe UI", 9), text_color=H_TEXT_SUB).pack(padx=14, pady=(0, 8))
            if prof.get("mv_peak"):
                pk_txt = f"Picco: {prof['mv_peak']}" + (f" ({prof['mv_peak_date']})" if prof.get("mv_peak_date") else "")
                ctk.CTkLabel(right, text=pk_txt, font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=H_TEXT_SUB).pack(anchor="e")

            # Tabs
            tabs_row = ctk.CTkFrame(inner, fg_color="transparent")
            tabs_row.pack(fill="x", pady=(0, 12))
            n_tr = len(prof.get("transfers") or [])
            n_mv = len(prof.get("mv_history") or [])
            for tkey, tlbl in (
                ("overview", "👤  Profilo & Dati"),
                ("transfers", f"🔄  Trasferimenti ({n_tr})"),
                ("mv_history", f"📈  Storico Valore ({n_mv})"),
            ):
                active = self._active_profile_tab == tkey
                ctk.CTkButton(
                    tabs_row, text=tlbl, height=36, corner_radius=10,
                    fg_color=H_ACCENT if active else H_BG_CARD,
                    hover_color=H_ACCENT_HOV if active else H_BG_HOVER,
                    text_color="#FFFFFF" if active else H_TEXT_SUB,
                    border_width=0 if active else 1, border_color=H_BORDER,
                    font=ctk.CTkFont("Segoe UI", 12, "bold"),
                    command=lambda k=tkey: self._set_profile_tab(k),
                ).pack(side="left", padx=(0, 8))

            if self._active_profile_tab == "overview":
                self._build_tm_player_overview(inner, prof)
            elif self._active_profile_tab == "transfers":
                self._build_tm_player_transfers(inner, prof)
            else:
                self._build_tm_player_mv_history(inner, prof)

        self._swap_scroll_content(_build)

    def _build_tm_player_overview(self, parent: ctk.CTkFrame, prof: Dict[str, Any]) -> None:
        # Complete Transfermarkt info-table grid
        rows = prof.get("info_rows") or prof.get("key_stats") or []
        if rows:
            card = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            card.pack(fill="x", pady=(0, 12))
            ctk.CTkLabel(card, text="Dati Giocatore & Contratto", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_ACCENT_LIGHT, anchor="w").pack(fill="x", padx=14, pady=(12, 8))
            grid = ctk.CTkFrame(card, fg_color="transparent")
            grid.pack(fill="x", padx=12, pady=(0, 12))
            cols = 2
            for i in range(cols):
                grid.grid_columnconfigure(i, weight=1, uniform="pinfo")
            for idx, (k, v) in enumerate(rows):
                cell = ctk.CTkFrame(grid, fg_color=H_BG_CARD_ALT, corner_radius=9)
                cell.grid(row=idx // cols, column=idx % cols, sticky="ew", padx=4, pady=3)
                ctk.CTkLabel(cell, text=k, font=ctk.CTkFont("Segoe UI", 11), text_color=H_TEXT_DIM, anchor="w").pack(side="left", padx=12, pady=8)
                ctk.CTkLabel(cell, text=v, font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=H_TEXT_MAIN, anchor="e").pack(side="right", padx=12, pady=8)

        # Recent transfers preview
        trs = (prof.get("transfers") or [])[:4]
        if trs:
            sec = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            sec.pack(fill="x", pady=(0, 12))
            hdr = ctk.CTkFrame(sec, fg_color="transparent")
            hdr.pack(fill="x", padx=14, pady=(12, 6))
            ctk.CTkLabel(hdr, text="Ultimi Trasferimenti", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_TEXT_MAIN).pack(side="left")
            ctk.CTkButton(
                hdr, text="Vedi tutti →", width=92, height=26, corner_radius=8,
                fg_color=H_BG_CARD_ALT, hover_color=H_ACCENT, text_color=H_TEXT_SUB,
                font=ctk.CTkFont("Segoe UI", 10, "bold"), command=lambda: self._set_profile_tab("transfers"),
            ).pack(side="right")
            for tr in trs:
                self._render_transfer_row(sec, tr)
            ctk.CTkFrame(sec, fg_color="transparent", height=8).pack()

    def _render_transfer_row(self, parent: ctk.CTkFrame, tr: Dict[str, str]) -> None:
        row = ctk.CTkFrame(parent, fg_color=H_BG_CARD_ALT, corner_radius=10)
        row.pack(fill="x", padx=12, pady=3)
        ctk.CTkLabel(row, text=tr.get("season") or "-", width=54, font=ctk.CTkFont("Consolas", 11, "bold"), text_color=H_ACCENT_LIGHT, anchor="w").pack(side="left", padx=(10, 4), pady=8)
        ctk.CTkLabel(row, text=tr.get("date") or "-", width=92, font=ctk.CTkFont("Consolas", 11), text_color=H_TEXT_DIM, anchor="w").pack(side="left", padx=(0, 8))
        move_txt = f"{tr.get('from_club', '-')}   →   {tr.get('to_club', '-')}"
        ctk.CTkLabel(row, text=move_txt, font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(side="left", fill="x", expand=True)
        if tr.get("market_value") and tr["market_value"] != "-":
            ctk.CTkLabel(row, text=f"VdM: {tr['market_value']}", font=ctk.CTkFont("Segoe UI", 10), text_color=H_TEXT_DIM).pack(side="right", padx=(6, 10))
        ctk.CTkLabel(
            row, text=tr.get("fee") or "-", corner_radius=7,
            fg_color=H_MV_BG, text_color=H_MV_FG,
            font=ctk.CTkFont("Consolas", 11, "bold"), padx=10, pady=3,
        ).pack(side="right", padx=(6, 4))

    def _build_tm_player_transfers(self, parent: ctk.CTkFrame, prof: Dict[str, Any]) -> None:
        trs = prof.get("transfers") or []
        if not trs:
            ctk.CTkLabel(parent, text="Nessun trasferimento registrato.", font=ctk.CTkFont("Segoe UI", 12), text_color=H_TEXT_DIM).pack(pady=24)
            return
        card = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
        card.pack(fill="x", pady=(0, 12))
        hdr = ctk.CTkFrame(card, fg_color="transparent")
        hdr.pack(fill="x", padx=14, pady=(12, 8))
        ctk.CTkLabel(hdr, text=f"Storico Trasferimenti ({len(trs)})", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_TEXT_MAIN).pack(side="left")
        if prof.get("fee_sum"):
            ctk.CTkLabel(hdr, text=f"Totale trasferimenti: {prof['fee_sum']}", font=ctk.CTkFont("Consolas", 11, "bold"), text_color=H_MV_FG).pack(side="right")
        for tr in trs:
            self._render_transfer_row(card, tr)
        ctk.CTkFrame(card, fg_color="transparent", height=8).pack()

    def _build_tm_player_mv_history(self, parent: ctk.CTkFrame, prof: Dict[str, Any]) -> None:
        hist = prof.get("mv_history") or []
        if not hist:
            ctk.CTkLabel(parent, text="Storico valore di mercato non disponibile.", font=ctk.CTkFont("Segoe UI", 12), text_color=H_TEXT_DIM).pack(pady=24)
            return
        card = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
        card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(card, text="Andamento Valore di Mercato (Transfermarkt)", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_ACCENT_LIGHT, anchor="w").pack(fill="x", padx=14, pady=(12, 8))
        for pt in hist:
            r = ctk.CTkFrame(card, fg_color=H_BG_CARD_ALT, corner_radius=9)
            r.pack(fill="x", padx=12, pady=3)
            ctk.CTkLabel(r, text=pt.get("date") or "-", width=92, font=ctk.CTkFont("Consolas", 11), text_color=H_TEXT_DIM, anchor="w").pack(side="left", padx=(10, 6), pady=7)
            ctk.CTkLabel(r, text=pt.get("club") or "-", width=170, font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(side="left", padx=(0, 8))
            bar = ctk.CTkProgressBar(r, height=10, corner_radius=5, fg_color=H_BG_INPUT, progress_color=H_ACCENT)
            bar.set(float(pt.get("ratio") or 0.05))
            bar.pack(side="left", fill="x", expand=True, padx=(4, 12))
            age_s = f" ({pt['age']}a)" if pt.get("age") else ""
            ctk.CTkLabel(r, text=f"{pt.get('value', '-')}{age_s}", width=130, font=ctk.CTkFont("Consolas", 11, "bold"), text_color=H_MV_FG, anchor="e").pack(side="right", padx=10)
        ctk.CTkFrame(card, fg_color="transparent", height=8).pack()

    # ------------------------------------------------------------------
    # CLUB / MULTI-SPORT ATHLETE PROFILE
    # ------------------------------------------------------------------
    def _render_club_or_athlete_profile(self, prof: Dict[str, Any]) -> None:
        def _build(inner: ctk.CTkFrame) -> None:
            nav = ctk.CTkFrame(inner, fg_color="transparent")
            nav.pack(fill="x", pady=(0, 8))
            if self._nav_stack or self._last_results:
                back_lbl = "←  Indietro" if self._nav_stack else "←  Torna ai risultati"
                ctk.CTkButton(
                    nav, text=back_lbl, width=150, height=30, corner_radius=8,
                    fg_color=H_BG_CARD, hover_color=H_BG_HOVER, text_color=H_TEXT_MAIN,
                    border_width=1, border_color=H_BORDER, font=ctk.CTkFont("Segoe UI", 11, "bold"),
                    command=self._go_back,
                ).pack(side="left")

            src_txt = " • ".join(prof.get("sources") or ["ESPN"])
            ctk.CTkLabel(nav, text=f"Fonti live: {src_txt}", font=ctk.CTkFont("Segoe UI", 11), text_color=H_TEXT_DIM).pack(side="right", padx=(8, 0))

            if self._current_item is not None:
                def _refresh() -> None:
                    self.service._cache.clear()
                    self.service.tm._cache.clear()
                    self.open_entity(self._current_item, push_history=False)
                ctk.CTkButton(
                    nav, text="⟳ Aggiorna", width=92, height=30, corner_radius=8,
                    fg_color=H_BG_CARD, hover_color=H_ACCENT, text_color=H_TEXT_MAIN,
                    border_width=1, border_color=H_BORDER, font=ctk.CTkFont("Segoe UI", 11, "bold"),
                    command=_refresh,
                ).pack(side="right", padx=6)

            # HERO CARD
            hero = ctk.CTkFrame(inner, fg_color=H_BG_CARD, corner_radius=16, border_width=1, border_color=H_BORDER)
            hero.pack(fill="x", pady=(0, 12))

            crest_wrap = ctk.CTkFrame(hero, fg_color=H_BG_CARD_ALT, corner_radius=14, width=96, height=96, border_width=1, border_color=H_BORDER)
            crest_wrap.pack(side="left", padx=(16, 16), pady=16)
            crest_wrap.pack_propagate(False)
            crest_lbl = ctk.CTkLabel(crest_wrap, text="", font=ctk.CTkFont("Segoe UI", 22, "bold"), text_color=H_TEXT_SUB)
            crest_lbl.pack(expand=True)
            initials = "".join(p[0] for p in str(prof.get("name") or "?").split()[:2]).upper()
            self._bind_image_async(crest_lbl, prof.get("local_logo_path"), prof.get("logo_url"), (74, 74), fallback_text=initials)

            hero_mid = ctk.CTkFrame(hero, fg_color="transparent")
            hero_mid.pack(side="left", fill="both", expand=True, pady=14)

            ctk.CTkLabel(hero_mid, text=prof["name"], font=ctk.CTkFont("Segoe UI", 22, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(fill="x")

            meta_line = [prof.get("sport_label") or "Sport"]
            if prof.get("league"):
                meta_line.append(prof["league"])
            if prof.get("standing") and prof["standing"] != prof.get("league"):
                meta_line.append(prof["standing"])
            ctk.CTkLabel(hero_mid, text="  •  ".join(meta_line), font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=H_ACCENT_LIGHT, anchor="w").pack(fill="x", pady=(3, 4))

            sub_meta = []
            if prof.get("stadium"):
                cap = f" ({prof['capacity']} posti)" if prof.get("capacity") else ""
                sub_meta.append(f"🏟 {prof['stadium']}{cap}")
            if prof.get("founded"):
                sub_meta.append(f"📅 Fondata nel {prof['founded']}")
            if prof.get("country"):
                sub_meta.append(f"🌍 {prof['country']}")
            if sub_meta:
                ctk.CTkLabel(hero_mid, text="   •   ".join(sub_meta), font=ctk.CTkFont("Segoe UI", 11), text_color=H_TEXT_SUB, anchor="w").pack(fill="x")

            # Right side: Market Value / Season Record + Last 5 Form
            hero_right = ctk.CTkFrame(hero, fg_color="transparent")
            hero_right.pack(side="right", padx=16, pady=14)
            if prof.get("record_summary"):
                is_mv = prof.get("kind") == "tm_club"
                rec_box = ctk.CTkFrame(
                    hero_right,
                    fg_color=H_MV_BG if is_mv else H_BG_CARD_ALT,
                    corner_radius=12,
                    border_width=1,
                    border_color=H_MV_FG if is_mv else H_BORDER,
                )
                rec_box.pack(anchor="e", pady=(0, 8))
                cap_lbl = prof.get("record_caption") or ("VALORE ROSA" if is_mv else "BILANCIO STAGIONE")
                ctk.CTkLabel(rec_box, text=cap_lbl, font=ctk.CTkFont("Segoe UI", 9, "bold"), text_color=H_MV_FG if is_mv else H_TEXT_DIM).pack(padx=14, pady=(6, 0))
                ctk.CTkLabel(rec_box, text=prof["record_summary"], font=ctk.CTkFont("Consolas", 16, "bold"), text_color=H_TEXT_MAIN).pack(padx=14, pady=(0, 6))

            form = prof.get("form") or []
            if form:
                f_row = ctk.CTkFrame(hero_right, fg_color="transparent")
                f_row.pack(anchor="e")
                ctk.CTkLabel(f_row, text="Forma: ", font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=H_TEXT_DIM).pack(side="left", padx=(0, 4))
                for rc in form:
                    if rc == "W":
                        lbl_r, bg_r, fg_r = "V", H_WIN_BG, H_WIN
                    elif rc == "D":
                        lbl_r, bg_r, fg_r = "P", H_DRAW_BG, H_DRAW
                    else:
                        lbl_r, bg_r, fg_r = "S", H_LOSS_BG, H_LOSS
                    ctk.CTkLabel(
                        f_row, text=lbl_r, width=26, height=24, corner_radius=7,
                        fg_color=bg_r, text_color=fg_r, font=ctk.CTkFont("Consolas", 11, "bold")
                    ).pack(side="left", padx=2)

            # Tabs
            tabs_row = ctk.CTkFrame(inner, fg_color="transparent")
            tabs_row.pack(fill="x", pady=(0, 12))
            n_hist = len(prof.get("recent_matches") or []) + len(prof.get("upcoming_matches") or [])
            n_ros = len(prof.get("roster") or [])
            if prof.get("kind") == "player":
                tab_defs = [("overview", "📊  Profilo & Bio"), ("stats", "📈  Statistiche")]
            elif prof.get("kind") == "tm_club":
                tab_defs = [
                    ("roster", f"👕  Rosa Attuale ({n_ros})"),
                    ("overview", "📊  Panoramica & Classifica"),
                    ("matches", f"📅  Partite ({n_hist})"),
                    ("stats", "📈  Bilancio & Dati"),
                ]
            else:
                tab_defs = [
                    ("overview", "📊  Panoramica"),
                    ("roster", f"👕  Rosa Attuale ({n_ros})"),
                    ("matches", f"📅  Storico Partite ({n_hist})"),
                    ("stats", "📈  Statistiche"),
                ]

            for tkey, tlbl in tab_defs:
                active = self._active_profile_tab == tkey
                ctk.CTkButton(
                    tabs_row, text=tlbl, height=36, corner_radius=10,
                    fg_color=H_ACCENT if active else H_BG_CARD,
                    hover_color=H_ACCENT_HOV if active else H_BG_HOVER,
                    text_color="#FFFFFF" if active else H_TEXT_SUB,
                    border_width=0 if active else 1, border_color=H_BORDER,
                    font=ctk.CTkFont("Segoe UI", 12, "bold"),
                    command=lambda k=tkey: self._set_profile_tab(k),
                ).pack(side="left", padx=(0, 8))

            if self._active_profile_tab == "overview":
                self._build_tab_overview(inner, prof)
            elif self._active_profile_tab == "matches":
                self._build_tab_matches(inner, prof)
            elif self._active_profile_tab == "roster":
                self._build_tab_roster(inner, prof)
            else:
                self._build_tab_stats(inner, prof)

        self._swap_scroll_content(_build)

    # ------------------------------------------------------------------
    # CLUB TABS
    # ------------------------------------------------------------------
    def _open_tm_player_from_roster(self, pl: Dict[str, Any]) -> None:
        if not pl.get("tm_id"):
            return
        self.open_entity({
            "kind": "tm_player",
            "source": "transfermarkt",
            "name": pl["name"],
            "tm_id": pl["tm_id"],
            "tm_slug": pl.get("tm_slug") or "player",
            "sport_label": "Calcio",
            "logo_url": pl.get("headshot_url") or "",
        })

    def _build_tab_overview(self, parent: ctk.CTkFrame, prof: Dict[str, Any]) -> None:
        # 1. KPI Grid
        kpis = prof.get("key_stats") or []
        if kpis:
            grid_wrap = ctk.CTkFrame(parent, fg_color="transparent")
            grid_wrap.pack(fill="x", pady=(0, 12))
            cols = 4
            for i in range(cols):
                grid_wrap.grid_columnconfigure(i, weight=1, uniform="kpi")
            for idx, (lbl, val) in enumerate(kpis[:12]):
                box = ctk.CTkFrame(grid_wrap, fg_color=H_BG_CARD, corner_radius=12, border_width=1, border_color=H_BORDER)
                box.grid(row=idx // cols, column=idx % cols, sticky="ew", padx=4, pady=4)
                ctk.CTkLabel(box, text=lbl.upper(), font=ctk.CTkFont("Segoe UI", 9, "bold"), text_color=H_TEXT_DIM, anchor="w").pack(fill="x", padx=12, pady=(10, 2))
                ctk.CTkLabel(box, text=str(val), font=ctk.CTkFont("Segoe UI", 14, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(fill="x", padx=12, pady=(0, 10))

        # 2. Top 5 Players by Market Value (Transfermarkt with portrait photos!)
        top_p = prof.get("top_players") or []
        if top_p:
            sec_tp = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            sec_tp.pack(fill="x", pady=(0, 12))
            hdr = ctk.CTkFrame(sec_tp, fg_color="transparent")
            hdr.pack(fill="x", padx=14, pady=(12, 8))
            ctk.CTkLabel(hdr, text="Top Giocatori per Valore di Mercato", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_TEXT_MAIN).pack(side="left")
            ctk.CTkButton(
                hdr, text="Tutta la Rosa →", width=110, height=26, corner_radius=8,
                fg_color=H_BG_CARD_ALT, hover_color=H_ACCENT, text_color=H_TEXT_SUB,
                font=ctk.CTkFont("Segoe UI", 10, "bold"), command=lambda: self._set_profile_tab("roster"),
            ).pack(side="right")

            row_cards = ctk.CTkFrame(sec_tp, fg_color="transparent")
            row_cards.pack(fill="x", padx=10, pady=(0, 12))
            for i in range(len(top_p)):
                row_cards.grid_columnconfigure(i, weight=1, uniform="top5")
            for idx, pl in enumerate(top_p):
                pc = ctk.CTkFrame(row_cards, fg_color=H_BG_CARD_ALT, corner_radius=12, border_width=1, border_color=H_BORDER)
                pc.grid(row=0, column=idx, sticky="nsew", padx=4, pady=2)
                img_l = ctk.CTkLabel(pc, text="", width=58, height=74)
                img_l.pack(pady=(10, 4))
                self._bind_image_async(img_l, None, pl.get("headshot_url"), (58, 74), fallback_text="👤", cover=True)
                ctk.CTkLabel(pc, text=pl["name"], font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=H_TEXT_MAIN, wraplength=135).pack(padx=6)
                ctk.CTkLabel(pc, text=pl.get("position") or "", font=ctk.CTkFont("Segoe UI", 9), text_color=H_TEXT_DIM).pack(padx=6)
                ctk.CTkLabel(
                    pc, text=pl.get("market_value") or "-", corner_radius=6,
                    fg_color=H_MV_BG, text_color=H_MV_FG,
                    font=ctk.CTkFont("Consolas", 11, "bold"), padx=8, pady=2,
                ).pack(pady=(4, 6))
                if pl.get("tm_id"):
                    ctk.CTkButton(
                        pc, text="Profilo", height=24, width=76, corner_radius=7,
                        fg_color=H_ACCENT, hover_color=H_ACCENT_HOV, text_color="#FFFFFF",
                        font=ctk.CTkFont("Segoe UI", 10, "bold"),
                        command=lambda p=pl: self._open_tm_player_from_roster(p),
                    ).pack(pady=(0, 10))

        # 3. Standings table (Transfermarkt league table)
        standings = prof.get("standings") or []
        if standings:
            sec_st = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            sec_st.pack(fill="x", pady=(0, 12))
            ctk.CTkLabel(sec_st, text=f"Classifica {prof.get('league') or ''}", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(fill="x", padx=14, pady=(12, 6))
            th = ctk.CTkFrame(sec_st, fg_color="transparent")
            th.pack(fill="x", padx=14, pady=(0, 4))
            ctk.CTkLabel(th, text="#", width=34, font=ctk.CTkFont("Segoe UI", 10, "bold"), text_color=H_TEXT_DIM, anchor="w").pack(side="left")
            ctk.CTkLabel(th, text="Squadra", font=ctk.CTkFont("Segoe UI", 10, "bold"), text_color=H_TEXT_DIM, anchor="w").pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(th, text="G", width=44, font=ctk.CTkFont("Segoe UI", 10, "bold"), text_color=H_TEXT_DIM).pack(side="left")
            ctk.CTkLabel(th, text="DR", width=48, font=ctk.CTkFont("Segoe UI", 10, "bold"), text_color=H_TEXT_DIM).pack(side="left")
            ctk.CTkLabel(th, text="PT", width=48, font=ctk.CTkFont("Segoe UI", 10, "bold"), text_color=H_TEXT_DIM).pack(side="left")
            cur_low = str(prof.get("name") or "").lower()
            for sr in standings:
                is_me = sr["team"].lower() in cur_low or cur_low in sr["team"].lower()
                srow = ctk.CTkFrame(sec_st, fg_color=H_MV_BG if is_me else H_BG_CARD_ALT, corner_radius=8)
                srow.pack(fill="x", padx=12, pady=2)
                ctk.CTkLabel(srow, text=sr["pos"], width=34, font=ctk.CTkFont("Consolas", 11, "bold"), text_color=H_MV_FG if is_me else H_TEXT_DIM, anchor="w").pack(side="left", padx=(8, 0), pady=6)
                ctk.CTkLabel(srow, text=sr["team"], font=ctk.CTkFont("Segoe UI", 12, "bold" if is_me else "normal"), text_color=H_TEXT_MAIN, anchor="w").pack(side="left", fill="x", expand=True)
                ctk.CTkLabel(srow, text=sr["played"], width=44, font=ctk.CTkFont("Consolas", 11), text_color=H_TEXT_SUB).pack(side="left")
                ctk.CTkLabel(srow, text=sr["gd"], width=48, font=ctk.CTkFont("Consolas", 11), text_color=H_TEXT_SUB).pack(side="left")
                ctk.CTkLabel(srow, text=sr["pts"], width=48, font=ctk.CTkFont("Consolas", 12, "bold"), text_color=H_TEXT_MAIN).pack(side="left", padx=(0, 6))
            ctk.CTkFrame(sec_st, fg_color="transparent", height=8).pack()

        # 4. Recent 5 Matches Preview
        rec = (prof.get("recent_matches") or [])[:5]
        if rec:
            sec = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            sec.pack(fill="x", pady=(0, 12))
            hdr = ctk.CTkFrame(sec, fg_color="transparent")
            hdr.pack(fill="x", padx=14, pady=(12, 6))
            ctk.CTkLabel(hdr, text="Ultime Partite Giocate", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_TEXT_MAIN).pack(side="left")
            ctk.CTkButton(
                hdr, text="Vedi tutto →", width=96, height=26, corner_radius=8,
                fg_color=H_BG_CARD_ALT, hover_color=H_ACCENT, text_color=H_TEXT_SUB,
                font=ctk.CTkFont("Segoe UI", 10, "bold"), command=lambda: self._set_profile_tab("matches"),
            ).pack(side="right")
            for m in rec:
                self._render_match_row(sec, m, is_upcoming=False)
            ctk.CTkFrame(sec, fg_color="transparent", height=8).pack()

        # 5. Bio if present (non-TM sports)
        bio = str(prof.get("bio") or "").strip()
        if bio:
            bio_card = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            bio_card.pack(fill="x", pady=(0, 12))
            ctk.CTkLabel(bio_card, text="Informazioni & Storia", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(fill="x", padx=14, pady=(12, 6))
            ctk.CTkLabel(
                bio_card, text=bio[:1600] + ("..." if len(bio) > 1600 else ""),
                font=ctk.CTkFont("Segoe UI", 12), text_color=H_TEXT_SUB, anchor="w", justify="left", wraplength=820,
            ).pack(fill="x", padx=14, pady=(0, 14))

    def _render_match_row(self, parent: ctk.CTkFrame, m: Dict[str, Any], is_upcoming: bool = False) -> None:
        row = ctk.CTkFrame(parent, fg_color=H_BG_CARD_ALT, corner_radius=10)
        row.pack(fill="x", padx=12, pady=3)

        dt_txt = m.get("date") or "-"
        if is_upcoming and m.get("time"):
            dt_txt = f"{dt_txt}  {m['time']}"
        ctk.CTkLabel(row, text=dt_txt, width=124, font=ctk.CTkFont("Consolas", 11), text_color=H_TEXT_DIM, anchor="w").pack(side="left", padx=(10, 6), pady=8)

        comp_txt = str(m.get("competition") or "")
        if comp_txt:
            ctk.CTkLabel(row, text=comp_txt[:22], width=148, font=ctk.CTkFont("Segoe UI", 10), text_color=H_TEXT_DIM, anchor="w").pack(side="left", padx=(0, 8))

        if is_upcoming:
            mid_txt = f"{m.get('home', '')}   vs   {m.get('away', '')}"
            ctk.CTkLabel(row, text=mid_txt, font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(side="left", fill="x", expand=True, padx=4)
            ctk.CTkLabel(
                row, text="IN PROGRAMMA", corner_radius=7, fg_color=H_BG_INPUT, text_color=H_ACCENT_LIGHT,
                font=ctk.CTkFont("Segoe UI", 9, "bold"), padx=8, pady=3
            ).pack(side="right", padx=10)
        else:
            mid_txt = f"{m.get('home', '')}   {m.get('home_score', '-')} - {m.get('away_score', '-')}   {m.get('away', '')}"
            ctk.CTkLabel(row, text=mid_txt, font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(side="left", fill="x", expand=True, padx=4)
            if m.get("formation") and m["formation"] not in ("-", ""):
                ctk.CTkLabel(row, text=m["formation"], font=ctk.CTkFont("Consolas", 10), text_color=H_TEXT_DIM).pack(side="right", padx=(4, 6))
            rc = m.get("result") or ""
            if rc == "W":
                lbl_r, bg_r, fg_r = "VITTORIA", H_WIN_BG, H_WIN
            elif rc == "D":
                lbl_r, bg_r, fg_r = "PAREGGIO", H_DRAW_BG, H_DRAW
            elif rc == "L":
                lbl_r, bg_r, fg_r = "SCONFITTA", H_LOSS_BG, H_LOSS
            else:
                lbl_r, bg_r, fg_r = "FINITA", H_BG_INPUT, H_TEXT_DIM
            ctk.CTkLabel(
                row, text=lbl_r, width=78, corner_radius=7, fg_color=bg_r, text_color=fg_r,
                font=ctk.CTkFont("Segoe UI", 9, "bold"), pady=3
            ).pack(side="right", padx=10)

    def _build_tab_matches(self, parent: ctk.CTkFrame, prof: Dict[str, Any]) -> None:
        rec = prof.get("recent_matches") or []
        up = prof.get("upcoming_matches") or []
        if rec:
            sec = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            sec.pack(fill="x", pady=(0, 12))
            ctk.CTkLabel(sec, text=f"Storico Risultati ({len(rec)} partite)", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(fill="x", padx=14, pady=(12, 6))
            for m in rec:
                self._render_match_row(sec, m, is_upcoming=False)
            ctk.CTkFrame(sec, fg_color="transparent", height=8).pack()
        if up:
            sec2 = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            sec2.pack(fill="x", pady=(0, 12))
            ctk.CTkLabel(sec2, text=f"Prossime Partite in Programma ({len(up)})", font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_TEXT_MAIN, anchor="w").pack(fill="x", padx=14, pady=(12, 6))
            for m in up:
                self._render_match_row(sec2, m, is_upcoming=True)
            ctk.CTkFrame(sec2, fg_color="transparent", height=8).pack()
        if not rec and not up:
            ctk.CTkLabel(parent, text="Nessuno storico partite disponibile.", font=ctk.CTkFont("Segoe UI", 12), text_color=H_TEXT_DIM).pack(pady=28)

    def _build_tab_roster(self, parent: ctk.CTkFrame, prof: Dict[str, Any]) -> None:
        roster = prof.get("roster") or []
        if not roster:
            ctk.CTkLabel(parent, text="Rosa attuale non disponibile.", font=ctk.CTkFont("Segoe UI", 12), text_color=H_TEXT_DIM).pack(pady=28)
            return

        flt_row = ctk.CTkFrame(parent, fg_color="transparent")
        flt_row.pack(fill="x", pady=(0, 10))
        flt_entry = ctk.CTkEntry(
            flt_row,
            placeholder_text="🔎  Filtra giocatore per nome, ruolo, nazionalità o numero maglia...",
            placeholder_text_color=H_TEXT_DIM,
            height=34,
            corner_radius=10,
            fg_color=H_BG_CARD,
            border_width=1,
            border_color=H_BORDER,
            font=ctk.CTkFont("Segoe UI", 12),
            text_color=H_TEXT_MAIN,
        )
        flt_entry.pack(side="left", fill="x", expand=True)
        if self._roster_filter_text:
            flt_entry.insert(0, self._roster_filter_text)

        list_container = ctk.CTkFrame(parent, fg_color="transparent")
        list_container.pack(fill="both", expand=True)

        def _populate_roster(q_txt: str = "") -> None:
            qn = q_txt.strip().lower()
            for w in list_container.winfo_children():
                w.destroy()

            groups: Dict[str, List[Dict[str, Any]]] = {}
            for pl in roster:
                hay = f"{pl.get('name', '')} {pl.get('position', '')} {pl.get('position_group', '')} {pl.get('jersey', '')} {pl.get('nationality', '')}".lower()
                if qn and qn not in hay:
                    continue
                grp = pl.get("position_group") or "Giocatori"
                groups.setdefault(grp, []).append(pl)

            if not groups:
                ctk.CTkLabel(list_container, text="Nessun giocatore corrisponde al filtro.", font=ctk.CTkFont("Segoe UI", 12), text_color=H_TEXT_DIM).pack(pady=20)
                return

            for grp_name, players in groups.items():
                card = ctk.CTkFrame(list_container, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
                card.pack(fill="x", pady=(0, 10))
                ctk.CTkLabel(
                    card, text=f"{grp_name} ({len(players)})",
                    font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=H_ACCENT_LIGHT, anchor="w",
                ).pack(fill="x", padx=14, pady=(10, 6))

                for pl in players:
                    prow = ctk.CTkFrame(card, fg_color=H_BG_CARD_ALT, corner_radius=10)
                    prow.pack(fill="x", padx=12, pady=3)

                    # Jersey #
                    j_txt = f"#{pl['jersey']}" if pl.get("jersey") else "-"
                    ctk.CTkLabel(
                        prow, text=j_txt, width=38, corner_radius=7,
                        fg_color=H_BG_INPUT, text_color=H_ACCENT_LIGHT,
                        font=ctk.CTkFont("Consolas", 11, "bold"), pady=4,
                    ).pack(side="left", padx=(8, 8), pady=6)

                    # REAL PLAYER PORTRAIT PHOTO (40x52)
                    p_box = ctk.CTkFrame(prow, fg_color=H_BG_INPUT, corner_radius=8, width=42, height=54)
                    p_box.pack(side="left", padx=(0, 10), pady=6)
                    p_box.pack_propagate(False)
                    p_lbl = ctk.CTkLabel(p_box, text="", font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=H_TEXT_DIM)
                    p_lbl.pack(expand=True)
                    p_init = "".join(x[0] for x in str(pl.get("name") or "?").split()[:2]).upper()
                    self._bind_image_async(p_lbl, None, pl.get("headshot_url"), (40, 52), fallback_text=p_init, cover=True)

                    # Name + Position (2 crisp lines)
                    mid_info = ctk.CTkFrame(prow, fg_color="transparent")
                    mid_info.pack(side="left", fill="both", expand=True, pady=6)
                    ctk.CTkLabel(
                        mid_info, text=pl["name"], font=ctk.CTkFont("Segoe UI", 13, "bold"),
                        text_color=H_TEXT_MAIN, anchor="w",
                    ).pack(fill="x")
                    sub_bits = [pl.get("position") or ""]
                    if pl.get("birth_age"):
                        sub_bits.append(pl["birth_age"])
                    elif pl.get("age"):
                        sub_bits.append(f"{pl['age']} anni")
                    if pl.get("nationality"):
                        sub_bits.append(pl["nationality"])
                    ctk.CTkLabel(
                        mid_info, text="  •  ".join(b for b in sub_bits if b),
                        font=ctk.CTkFont("Segoe UI", 10), text_color=H_TEXT_SUB, anchor="w",
                    ).pack(fill="x")

                    # Right side: Profile button (if Transfermarkt player) + Market Value pill
                    if pl.get("tm_id"):
                        ctk.CTkButton(
                            prow, text="Profilo →", width=80, height=28, corner_radius=8,
                            fg_color=H_BG_CARD, hover_color=H_ACCENT, text_color=H_TEXT_MAIN,
                            border_width=1, border_color=H_BORDER,
                            font=ctk.CTkFont("Segoe UI", 10, "bold"),
                            command=lambda p=pl: self._open_tm_player_from_roster(p),
                        ).pack(side="right", padx=(6, 10))

                    if pl.get("market_value") and pl["market_value"] != "-":
                        ctk.CTkLabel(
                            prow, text=pl["market_value"], corner_radius=8,
                            fg_color=H_MV_BG, text_color=H_MV_FG,
                            font=ctk.CTkFont("Consolas", 11, "bold"), padx=10, pady=4,
                        ).pack(side="right", padx=4)

                ctk.CTkFrame(card, fg_color="transparent", height=6).pack()

        def _on_flt(_e: Any = None) -> None:
            self._roster_filter_text = flt_entry.get()
            _populate_roster(self._roster_filter_text)

        flt_entry.bind("<KeyRelease>", _on_flt)
        _populate_roster(self._roster_filter_text)

    def _build_tab_stats(self, parent: ctk.CTkFrame, prof: Dict[str, Any]) -> None:
        cats = prof.get("season_stats") or []
        if not cats:
            ctk.CTkLabel(parent, text="Statistiche stagionali dettagliate non disponibili.", font=ctk.CTkFont("Segoe UI", 12), text_color=H_TEXT_DIM).pack(pady=28)
            return

        for cname, rows in cats:
            card = ctk.CTkFrame(parent, fg_color=H_BG_CARD, corner_radius=14, border_width=1, border_color=H_BORDER)
            card.pack(fill="x", pady=(0, 12))
            ctk.CTkLabel(card, text=cname, font=ctk.CTkFont("Segoe UI", 13, "bold"), text_color=H_ACCENT_LIGHT, anchor="w").pack(fill="x", padx=14, pady=(12, 8))
            for slbl, sval in rows:
                r = ctk.CTkFrame(card, fg_color=H_BG_CARD_ALT, corner_radius=9)
                r.pack(fill="x", padx=12, pady=3)
                ctk.CTkLabel(r, text=slbl, font=ctk.CTkFont("Segoe UI", 11), text_color=H_TEXT_SUB, anchor="w").pack(side="left", padx=12, pady=8)
                ctk.CTkLabel(r, text=str(sval), font=ctk.CTkFont("Consolas", 11, "bold"), text_color=H_TEXT_MAIN, anchor="e").pack(side="right", padx=12, pady=8)
            ctk.CTkFrame(card, fg_color="transparent", height=8).pack()
