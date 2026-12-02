"""Banner real-time Hype Train / Treno del Tesoro / Golden Kappa in cima alla chat (GQL + Hermes WS)."""

import base64
import datetime
import json
import os
import socket
import ssl
import struct
import threading
import time
import tkinter as tk
from io import BytesIO

import customtkinter as ctk
import requests

from . import _state
from .anim import animate_border_pop
from .theme import THEME, _install_chat_emoji_support, _render_unicode_rich_image

_HERMES_HOST = "hermes.twitch.tv"
_HERMES_PATH = "/v1?clientId=kimne78kx3ncx6brgo4mv6wki5h1ko"
_GQL_URL = "https://gql.twitch.tv/gql"
_DEFAULT_CID = "kimne78kx3ncx6brgo4mv6wki5h1ko"

_HYPE_GQL_QUERY = """
query ($login: String!) {
  channel(name: $login) {
    id
    name
    pinnedChatMessages(first: 5) {
      edges {
        node {
          id
          type
          startsAt
          endsAt
          updatedAt
          pinnedBy {
            id
            login
            displayName
          }
          pinnedMessage {
            id
            sender {
              id
              login
              displayName
              chatColor
            }
            content {
              text
              fragments {
                text
                content {
                  __typename
                  ... on Emote {
                    id
                    token
                  }
                }
              }
            }
          }
        }
      }
    }
    hypeTrain {
      execution {
        id
        isGoldenKappaTrain
        isTreasureTrain
        startedAt
        expiresAt
        updatedAt
        progress {
          level {
            value
            goal
            rewards { id type }
          }
          goal
          total
          remainingSeconds
          progression
        }
        config { difficulty isEnabled }
        allTimeHigh {
          level { value }
          total
        }
        conductors {
          source
          user {
            id
            login
            displayName
            profileImageURL(width: 70)
          }
        }
      }
    }
  }
}
"""

_HYPE_ICON_CACHE = {}
_HYPE_IMG_CACHE = {}
_HYPE_IMG_LOCK = threading.Lock()


def _parse_iso_ts(iso_str):
    if not iso_str:
        return 0.0
    try:
        parser = getattr(getattr(_state.core, "AdStripperHLSServer", None), "_parse_iso_utc_ts", None)
        if callable(parser):
            ts = parser(iso_str)
            if ts:
                return float(ts)
    except Exception:
        pass
    try:
        s = str(iso_str).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        # Python 3.12 handles fractional seconds up to 6+ digits in fromisoformat via truncation if >6
        if "." in s:
            head, tail = s.split(".", 1)
            tz = ""
            for sep in ("+", "-"):
                if sep in tail:
                    frac, rest = tail.split(sep, 1)
                    tz = sep + rest
                    tail = frac
                    break
            s = f"{head}.{tail[:6]}{tz}"
        return datetime.datetime.fromisoformat(s).timestamp()
    except Exception:
        return 0.0


def _fmt_mmss(sec):
    s = max(0, int(sec or 0))
    m, r = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}:{m:02d}:{r:02d}"
    return f"{m:02d}:{r:02d}"


def _fmt_num(n):
    try:
        return f"{int(n or 0):,}".replace(",", ".")
    except Exception:
        return "0"


def _hype_kind_from_exec(ex):
    if not isinstance(ex, dict):
        return "normal"
    if ex.get("isTreasureTrain"):
        return "treasure"
    if ex.get("isGoldenKappaTrain"):
        return "golden"
    return "normal"


def _hype_palette(kind):
    if kind == "treasure":
        return {
            "badge_txt": "Treno del Tesoro",
            "bg": ("#FFFBEB", "#19150E"),
            "border": ("#F59E0B", "#855812"),
            "flash": "#FBBF24",
            "stripe": "#D97706",
            "badge_bg": "#B45309",
            "badge_fg": "#FFFFFF",
            "lvl_bg": ("#FEF3C7", "#2B200E"),
            "lvl_fg": ("#92400E", "#FDE68A"),
            "track_hex": ("#FDE68A", "#261D10"),
            "fill_hex": "#F59E0B",
            "timer_fg": ("#B45309", "#FBBF24"),
            "sub_fg": ("#78350F", "#E5C17B"),
        }
    if kind == "golden":
        return {
            "badge_txt": "Golden Kappa",
            "bg": ("#FEFCE8", "#19170D"),
            "border": ("#EAB308", "#856B12"),
            "flash": "#FACC15",
            "stripe": "#CA8A04",
            "badge_bg": "#A16207",
            "badge_fg": "#FFFFFF",
            "lvl_bg": ("#FEF9C3", "#2B260E"),
            "lvl_fg": ("#854D0E", "#FEF08A"),
            "track_hex": ("#FEF08A", "#26220F"),
            "fill_hex": "#EAB308",
            "timer_fg": ("#A16207", "#FACC15"),
            "sub_fg": ("#713F12", "#E5D27B"),
        }
    return {
        "badge_txt": "Hype Train",
        "bg": THEME["bg_streamer_card"],
        "border": ("#C4B5FD", "#343B52"),
        "flash": "#7E67DB",
        "stripe": THEME["accent"],
        "badge_bg": THEME["accent"],
        "badge_fg": "#FFFFFF",
        "lvl_bg": ("#EDE9FE", "#222638"),
        "lvl_fg": ("#5B21B6", "#D4CEFA"),
        "track_hex": ("#E2E6EE", "#222838"),
        "fill_hex": "#7E67DB",
        "timer_fg": ("#5B21B6", "#B8ACF6"),
        "sub_fg": THEME["text_dim"],
    }


def _get_hype_kind_icon(kind, size=(18, 18)):
    key = (kind, size)
    if key in _HYPE_ICON_CACHE:
        return _HYPE_ICON_CACHE[key]
    try:
        from PIL import Image, ImageDraw

        w, h = size
        sc = 4
        iw, ih = w * sc, h * sc
        im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)

        if kind == "treasure":
            # Forziere oro (tesoro)
            d.rounded_rectangle((6, 18, iw - 7, ih - 10), radius=8, fill=(217, 119, 6, 255), outline=(253, 224, 71, 255), width=3)
            d.rounded_rectangle((5, 14, iw - 6, 36), radius=7, fill=(251, 191, 36, 255), outline=(254, 240, 138, 255), width=3)
            d.rectangle((iw // 2 - 5, 29, iw // 2 + 5, 43), fill=(254, 249, 195, 255))
            d.ellipse((iw // 2 - 3, 33, iw // 2 + 3, 39), fill=(120, 53, 15, 255))
        elif kind == "golden":
            # Corona / stella d'oro
            pts = [
                (8, ih - 12), (8, 24), (iw * 0.30, 38),
                (iw * 0.50, 14), (iw * 0.70, 38), (iw - 9, 24), (iw - 9, ih - 12)
            ]
            d.polygon(pts, fill=(250, 204, 21, 255), outline=(254, 249, 195, 255))
        else:
            # Saetta Hype viola-magenta
            pts = [
                (iw * 0.56, 6), (iw * 0.22, ih * 0.54), (iw * 0.48, ih * 0.54),
                (iw * 0.40, ih - 6), (iw * 0.78, ih * 0.44), (iw * 0.52, ih * 0.44),
            ]
            d.polygon(pts, fill=(192, 132, 252, 255), outline=(243, 232, 255, 255))

        out = im.resize((w, h), Image.Resampling.LANCZOS)
        ctk_im = ctk.CTkImage(light_image=out, dark_image=out, size=(w, h))
        _HYPE_ICON_CACHE[key] = ctk_im
        return ctk_im
    except Exception:
        return None


def _load_hype_image_async(app, url, size, circle, apply_cb):
    if not url:
        return
    cache_key = (url, size, bool(circle))
    with _HYPE_IMG_LOCK:
        cached = _HYPE_IMG_CACHE.get(cache_key)
    if cached is not None:
        try:
            apply_cb(cached)
        except Exception:
            pass
        return

    def _worker():
        try:
            from PIL import Image, ImageDraw
            r = requests.get(url, timeout=6)
            if r.status_code != 200 or not r.content:
                return
            im = Image.open(BytesIO(r.content)).convert("RGBA")
            im = im.resize(size, Image.Resampling.LANCZOS)
            if circle:
                mask = Image.new("L", size, 0)
                ImageDraw.Draw(mask).ellipse((0, 0, size[0] - 1, size[1] - 1), fill=255)
                im.putalpha(mask)
            with _HYPE_IMG_LOCK:
                if len(_HYPE_IMG_CACHE) > 250:
                    _HYPE_IMG_CACHE.clear()
                _HYPE_IMG_CACHE[cache_key] = im

            def _ui():
                try:
                    ctk_im = ctk.CTkImage(light_image=im, dark_image=im, size=size)
                    apply_cb(ctk_im)
                except Exception:
                    pass

            if getattr(app, "app_running", True):
                app.after(0, _ui)
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def fetch_channel_hype_and_pins(channel_login, engine=None):
    """Recupera Hype Train + Messaggi Fissati via GQL Twitch (`(ch_id, exec_or_none, pinned_list)`)."""
    login = str(channel_login or "").strip().lower()
    if not login:
        return "", None, []
    payload = {"query": _HYPE_GQL_QUERY, "variables": {"login": login}}
    res = None
    try:
        if engine is not None and hasattr(engine, "gql_post"):
            cid = getattr(_state.core, "GQL_CLIENT_ID", _DEFAULT_CID) or _DEFAULT_CID
            res = engine.gql_post(payload, use_auth=False, custom_client_id=cid)
        else:
            r = requests.post(
                _GQL_URL,
                headers={"Client-ID": _DEFAULT_CID, "Content-Type": "application/json"},
                json=payload,
                timeout=8,
            )
            res = r.json() if r.status_code == 200 else {}
    except Exception:
        res = None
    if not isinstance(res, dict):
        return "", None, []
    ch = (res.get("data") or {}).get("channel") or {}
    ch_id = str(ch.get("id") or "").strip()
    ht = ch.get("hypeTrain") or {}
    ex = ht.get("execution")
    exec_dict = ex if (isinstance(ex, dict) and ex.get("id")) else None

    pins_out = []
    edges = ((ch.get("pinnedChatMessages") or {}).get("edges")) or []
    now_t = time.time()
    for ed in edges:
        if not isinstance(ed, dict):
            continue
        nd = ed.get("node")
        if not isinstance(nd, dict) or not nd.get("id"):
            continue
        ends_ts = _parse_iso_ts(nd.get("endsAt"))
        if ends_ts > 0 and ends_ts <= now_t:
            continue
        pm = nd.get("pinnedMessage") or {}
        content = pm.get("content") or {}
        text = str(content.get("text") or "").strip()
        if not text:
            frags = content.get("fragments") or []
            text = "".join(str((f or {}).get("text") or "") for f in frags).strip()
        if not text:
            continue
        sender = pm.get("sender") or {}
        pby = nd.get("pinnedBy") or {}
        frags_out = []
        for fr in (content.get("fragments") or []):
            if not isinstance(fr, dict):
                continue
            ft = str(fr.get("text") or "")
            fc = fr.get("content") or {}
            em_id = ""
            if isinstance(fc, dict) and fc.get("__typename") == "Emote" and fc.get("id"):
                em_id = str(fc.get("id")).strip()
            frags_out.append({"text": ft, "emote_id": em_id})
        pins_out.append({
            "id": str(nd.get("id") or ""),
            "type": str(nd.get("type") or "MOD"),
            "text": text,
            "fragments": frags_out,
            "sender_name": str(sender.get("displayName") or sender.get("login") or "Utente"),
            "sender_color": str(sender.get("chatColor") or "").strip(),
            "pinned_by": str(pby.get("displayName") or pby.get("login") or "").strip(),
            "starts_at": nd.get("startsAt"),
            "ends_at": nd.get("endsAt"),
        })
    return ch_id, exec_dict, pins_out


def fetch_channel_hype_train(channel_login, engine=None):
    """Recupera stato Hype Train via GQL pubblico Twitch (ritorna (channel_id, execution_dict_or_none))."""
    ch_id, ex, _ = fetch_channel_hype_and_pins(channel_login, engine=engine)
    return ch_id, ex


def _build_pinned_chat_banner(app, panel):
    """Crea `app.pinned_banner` in cima alla chat per mostrare i messaggi fissati (con navigazione multipla)."""
    bg_pal = THEME["bg_streamer_card"]
    bd_pal = THEME["border_hover"]
    banner = ctk.CTkFrame(
        panel,
        fg_color=bg_pal,
        corner_radius=10,
        border_width=1,
        border_color=bd_pal,
    )
    app.pinned_banner = banner

    stripe = ctk.CTkFrame(banner, fg_color=THEME["accent"], height=2, corner_radius=0)
    stripe.pack(fill="x", side="top")

    hdr = ctk.CTkFrame(banner, fg_color="transparent")
    hdr.pack(fill="x", padx=8, pady=(5, 2))

    badge_lbl = ctk.CTkLabel(
        hdr,
        text="📌 Fissato",
        fg_color=THEME["accent"],
        text_color="#FFFFFF",
        corner_radius=5,
        padx=6,
        height=18,
        font=ctk.CTkFont("Segoe UI Semibold", 10),
    )
    badge_lbl.pack(side="left", padx=(0, 5))

    author_lbl = ctk.CTkLabel(
        hdr,
        text="",
        anchor="w",
        font=ctk.CTkFont("Segoe UI Semibold", 11),
        text_color=THEME["text_main"],
        fg_color="transparent",
    )
    author_lbl.pack(side="left", fill="x", expand=True)

    close_btn = ctk.CTkButton(
        hdr,
        text="×",
        width=20,
        height=20,
        corner_radius=6,
        fg_color="transparent",
        hover_color=("#FECACA", "#471D28"),
        text_color=THEME["text_dim"],
        font=ctk.CTkFont("Segoe UI", 13, "bold"),
        command=lambda: _dismiss_current_pinned_banner(app),
    )
    close_btn.pack(side="right", padx=(2, 0))

    cycle_btn = ctk.CTkButton(
        hdr,
        text="1/1 ▸",
        width=42,
        height=19,
        corner_radius=5,
        fg_color=THEME["bg_btn_sec"],
        hover_color=THEME["bg_btn_sec_alt"],
        border_width=0,
        text_color=THEME["text_dim"],
        font=ctk.CTkFont("Segoe UI Semibold", 9),
        command=lambda: _cycle_pinned_message(app),
    )

    body = ctk.CTkFrame(banner, fg_color="transparent")
    body.pack(fill="x", padx=8, pady=(0, 6))

    msg_box = tk.Text(
        body,
        height=2,
        bd=0,
        highlightthickness=0,
        padx=0,
        pady=0,
        wrap="word",
        cursor="arrow",
        font=("Segoe UI", 10),
        bg=_state.tk_color(bg_pal),
        fg=_state.tk_color(THEME["text_main"]),
        selectbackground=_state.tk_color(("#DDD6FE", "#2E2952")),
        relief="flat",
        exportselection=False,
    )
    _install_chat_emoji_support(msg_box)
    msg_box.configure(state="disabled")
    msg_box.pack(fill="x", anchor="w")

    mod_lbl = ctk.CTkLabel(
        body,
        text="",
        anchor="w",
        font=ctk.CTkFont("Segoe UI", 9),
        text_color=THEME["text_dim"],
        fg_color="transparent",
    )

    app._pinned_ui = {
        "banner": banner,
        "hdr": hdr,
        "badge_lbl": badge_lbl,
        "author_lbl": author_lbl,
        "close_btn": close_btn,
        "cycle_btn": cycle_btn,
        "switch_btn": None,
        "body": body,
        "msg_box": msg_box,
        "mod_lbl": mod_lbl,
        "msg_img": None,
        "msg_emote_imgs": [],
        "msg_raw_text": "",
        "msg_frags": [],
        "msg_sig": None,
        "render_seq": 0,
    }
    body.bind("<Configure>", lambda _e, a=app: _fit_pinned_msg_height(a), add="+")
    app._pinned_dismissed_ids = set()
    app._pinned_active_msg = None
    app._pinned_raw_list = []
    app._pinned_cycle_idx = 0
    app._pinned_last_msg_id = ""
    return banner


def _build_hype_train_banner(app, panel):
    """Crea il widget `app.hype_banner` (non impaccato finché non parte un treno)."""
    pal = _hype_palette("normal")
    banner = ctk.CTkFrame(
        panel,
        fg_color=pal["bg"],
        corner_radius=10,
        border_width=1,
        border_color=pal["border"],
    )
    app.hype_banner = banner

    stripe = ctk.CTkFrame(banner, fg_color=pal["stripe"], height=3, corner_radius=0)
    stripe.pack(fill="x", side="top")

    # Riga 1: Icona + Badge tipo + LVL + Countdown + Comprimi + Chiudi
    hdr = ctk.CTkFrame(banner, fg_color="transparent")
    hdr.pack(fill="x", padx=8, pady=(5, 3))

    icon_lbl = ctk.CTkLabel(hdr, text="", width=18, height=18, fg_color="transparent")
    icon_lbl.pack(side="left", padx=(0, 5))

    badge_lbl = ctk.CTkLabel(
        hdr, text="TRENO DELL'HYPE",
        fg_color=pal["badge_bg"], text_color=pal["badge_fg"],
        corner_radius=6, padx=6, height=19,
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
    )
    badge_lbl.pack(side="left", padx=(0, 4))

    lvl_lbl = ctk.CTkLabel(
        hdr, text="LVL 1",
        fg_color=pal["lvl_bg"], text_color=pal["lvl_fg"],
        corner_radius=6, padx=6, height=19,
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
    )
    lvl_lbl.pack(side="left", padx=(0, 4))

    # Mini % in modalità compressa
    mini_pct_lbl = ctk.CTkLabel(
        hdr, text="", font=ctk.CTkFont("Segoe UI", 10, "bold"),
        text_color=pal["timer_fg"], fg_color="transparent",
    )

    close_btn = ctk.CTkButton(
        hdr, text="×", width=20, height=20, corner_radius=6,
        fg_color="transparent", hover_color=("#FECACA", "#591D2D"),
        text_color=THEME["text_dim"], font=ctk.CTkFont("Segoe UI", 13, "bold"),
        command=lambda: _dismiss_current_hype_banner(app),
    )
    close_btn.pack(side="right", padx=(2, 0))

    collapse_btn = ctk.CTkButton(
        hdr, text="▴", width=20, height=20, corner_radius=6,
        fg_color="transparent", hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_dim"], font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=lambda: _toggle_hype_collapsed(app),
    )
    collapse_btn.pack(side="right", padx=(2, 0))

    switch_btn = ctk.CTkButton(
        hdr, text="⇄ Pin", width=52, height=20, corner_radius=6,
        fg_color=("#EDE9FE", "#2E2559"), hover_color=("#DDD6FE", "#3F327A"),
        border_width=1, border_color=("#A78BFA", "#7C3AED"),
        text_color=("#5B21B6", "#DDD6FE"),
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        command=lambda: _switch_chat_top_banner(app, "pinned"),
    )

    timer_lbl = ctk.CTkLabel(
        hdr, text="00:00",
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        text_color=pal["timer_fg"], fg_color="transparent",
    )
    timer_lbl.pack(side="right", padx=(4, 4))

    # Corpo espandibile (barra + punteggio + conduttore/premi)
    body = ctk.CTkFrame(banner, fg_color="transparent")
    body.pack(fill="x", padx=8, pady=(0, 6))

    bar_row = ctk.CTkFrame(body, fg_color="transparent")
    bar_row.pack(fill="x", pady=(1, 3))

    bar_cnv = tk.Canvas(
        bar_row, height=8, highlightthickness=0, bd=0,
        bg=_state.tk_color(pal["bg"]),
    )
    bar_cnv.pack(side="left", fill="x", expand=True, padx=(0, 6), pady=2)

    pct_lbl = ctk.CTkLabel(
        bar_row, text="0%", width=34, anchor="e",
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        text_color=pal["timer_fg"], fg_color="transparent",
    )
    pct_lbl.pack(side="right")

    meta_row = ctk.CTkFrame(body, fg_color="transparent")
    meta_row.pack(fill="x")

    cond_avatar_lbl = ctk.CTkLabel(meta_row, text="", width=16, height=16, fg_color="transparent")
    cond_txt_lbl = ctk.CTkLabel(
        meta_row, text="", anchor="w",
        font=ctk.CTkFont("Segoe UI", 10),
        text_color=THEME["text_main"], fg_color="transparent",
    )
    cond_txt_lbl.pack(side="left", fill="x", expand=True)

    pts_lbl = ctk.CTkLabel(
        meta_row, text="", anchor="e",
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        text_color=pal["sub_fg"], fg_color="transparent",
    )
    pts_lbl.pack(side="right")

    foot_row = ctk.CTkFrame(body, fg_color="transparent")
    promo_lbl = ctk.CTkLabel(
        foot_row, text="", anchor="w",
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        text_color=pal["sub_fg"], fg_color="transparent",
    )
    promo_lbl.pack(side="left")

    rewards_row = ctk.CTkFrame(foot_row, fg_color="transparent")
    rewards_row.pack(side="right")

    ui_refs = {
        "banner": banner,
        "stripe": stripe,
        "icon_lbl": icon_lbl,
        "badge_lbl": badge_lbl,
        "lvl_lbl": lvl_lbl,
        "mini_pct_lbl": mini_pct_lbl,
        "timer_lbl": timer_lbl,
        "collapse_btn": collapse_btn,
        "switch_btn": switch_btn,
        "body": body,
        "bar_cnv": bar_cnv,
        "pct_lbl": pct_lbl,
        "cond_avatar_lbl": cond_avatar_lbl,
        "cond_txt_lbl": cond_txt_lbl,
        "pts_lbl": pts_lbl,
        "foot_row": foot_row,
        "promo_lbl": promo_lbl,
        "rewards_row": rewards_row,
        "pct": 0.0,
        "pal": pal,
        "reward_imgs": [],
        "cond_img": None,
        "last_avatar_url": "",
        "last_rewards_sig": None,
    }
    bar_cnv.bind("<Configure>", lambda _e, r=ui_refs: _redraw_hype_bar(r), add="+")
    app._hype_ui = ui_refs
    app._hype_dismissed_ids = set()
    app._hype_collapsed = False
    app._hype_active_exec = None
    app._hype_raw_exec = None
    app._hype_last_exec_id = ""
    app._hype_expires_ts = 0.0
    app._hype_has_valid_exec = False
    app._hype_last_switch_id = ""
    app._chat_top_mode = "auto"
    _build_pinned_chat_banner(app, panel)
    return banner


def _redraw_hype_bar(refs):
    cnv = refs.get("bar_cnv")
    if cnv is None or not cnv.winfo_exists():
        return
    try:
        w = int(cnv.winfo_width() or 0)
        h = int(cnv.winfo_height() or 0)
        if w < 12 or h < 4:
            return
        pal = refs.get("pal") or _hype_palette("normal")
        bg_hex = _state.tk_color(pal["bg"])
        trk_hex = _state.tk_color(pal["track_hex"])
        fill_hex = pal["fill_hex"]
        cnv.configure(bg=bg_hex)
        cnv.delete("all")
        r = max(2, h // 2)
        # Track arrotondato
        cnv.create_oval(0, 0, h, h, fill=trk_hex, outline="")
        cnv.create_oval(w - h, 0, w, h, fill=trk_hex, outline="")
        cnv.create_rectangle(r, 0, max(r, w - r), h, fill=trk_hex, outline="")
        pct = max(0.0, min(1.0, float(refs.get("pct") or 0.0)))
        fw = int(round(w * pct))
        if fw > 0:
            fw = max(min(w, h), fw)
            cnv.create_oval(0, 0, h, h, fill=fill_hex, outline="")
            if fw > h:
                cnv.create_oval(fw - h, 0, fw, h, fill=fill_hex, outline="")
                cnv.create_rectangle(r, 0, fw - r, h, fill=fill_hex, outline="")
    except Exception:
        pass


def _pack_chat_top_widget(app, widget, order_after=None):
    if widget is None or not widget.winfo_exists():
        return
    if widget.winfo_manager():
        return
    before_target = getattr(app, "chat_box", None)
    order = ("hype_banner", "pinned_banner", "mv_chat_switcher", "poll_banner", "bet_banner", "chat_box")
    start_i = 0
    for idx_o, nm in enumerate(order):
        if getattr(app, nm, None) is widget:
            start_i = idx_o + 1
            break
    for cand_name in order[start_i:]:
        cand = getattr(app, cand_name, None)
        if cand is not None and cand is not widget and cand.winfo_exists() and cand.winfo_manager():
            before_target = cand
            break
    if before_target is not None and before_target.winfo_exists():
        widget.pack(fill="x", padx=8, pady=(2, 4), before=before_target)
    else:
        widget.pack(fill="x", padx=8, pady=(2, 4))


def _pack_hype_banner(app):
    _pack_chat_top_widget(app, getattr(app, "hype_banner", None))


def _unpack_widget(widget):
    if widget is not None and widget.winfo_exists() and widget.winfo_manager():
        try:
            widget.pack_forget()
        except Exception:
            pass


def _active_raw_pins(app):
    now_t = time.time()
    out = []
    for pm in (getattr(app, "_pinned_raw_list", None) or []):
        if not isinstance(pm, dict) or not pm.get("id"):
            continue
        ends_ts = _parse_iso_ts(pm.get("ends_at"))
        if ends_ts > 0 and ends_ts <= now_t:
            continue
        out.append(pm)
    return out


def _has_unexpired_raw_hype(app):
    ex = getattr(app, "_hype_raw_exec", None)
    if not isinstance(ex, dict) or not ex.get("id"):
        return False
    prog = ex.get("progress") or {}
    rem_s = int(prog.get("remainingSeconds") or 0)
    exp_ts = _parse_iso_ts(ex.get("expiresAt"))
    raw_saved_exp = float(getattr(app, "_hype_raw_expires_ts", 0.0) or 0.0)
    now_t = time.time()
    return bool(raw_saved_exp > now_t or exp_ts > now_t or rem_s > 0)


def _sync_chat_top_restore_btn(app):
    """Mostra/nasconde il pulsante in alto nella chat (`chat_top_restore_btn`) quando uno o più banner attivi sono chiusi."""
    btn = getattr(app, "chat_top_restore_btn", None)
    if btn is None:
        return
    try:
        if not btn.winfo_exists():
            return
    except Exception:
        return

    hidden_kinds = []

    # 1) Messaggi fissati chiusi
    raw_pins = _active_raw_pins(app)
    pin_dis = getattr(app, "_pinned_dismissed_ids", None) or set()
    if raw_pins and any(str(p.get("id")) in pin_dis for p in raw_pins):
        hidden_kinds.append(("pin", "📌 Pin", "Messaggio fissato"))

    # 2) Hype / Treasure / Golden Train chiuso
    raw_ex = getattr(app, "_hype_raw_exec", None)
    hype_dis = getattr(app, "_hype_dismissed_ids", None) or set()
    if _has_unexpired_raw_hype(app) and isinstance(raw_ex, dict) and str(raw_ex.get("id") or "") in hype_dis:
        hidden_kinds.append(("hype", "⚡ Treno", "Hype / Treasure Train"))

    # 3) Sondaggio chiuso
    ctx = getattr(app, "current_live_context", None) or {}
    poll = ctx.get("active_poll")
    poll_dis = getattr(app, "_poll_dismissed_ids", None) or set()
    if isinstance(poll, dict) and poll.get("id") and poll.get("status") in ("ACTIVE", "COMPLETED"):
        pk = f"{poll.get('id')}:{poll.get('status')}"
        if pk in poll_dis or str(poll.get("id")) in poll_dis:
            hidden_kinds.append(("poll", "📊 Sondaggio", "Sondaggio"))

    # 4) Pronostico / Bet chiuso
    pred = ctx.get("active_prediction")
    pred_dis = getattr(app, "_pred_dismissed_ids", None) or set()
    if isinstance(pred, dict) and pred.get("id") and pred.get("status") in ("ACTIVE", "LOCKED", "RESOLVE_PENDING", "RESOLVED"):
        ek = f"{pred.get('id')}:{pred.get('status')}"
        if ek in pred_dis or str(pred.get("id")) in pred_dis:
            hidden_kinds.append(("pred", "🔮 Bet", "Pronostico (Bet)"))

    try:
        if not hidden_kinds:
            if btn.winfo_manager():
                btn.pack_forget()
            return
        if len(hidden_kinds) == 1:
            lbl_txt = hidden_kinds[0][1]
            btn_w = max(68, len(lbl_txt) * 7 + 18)
        else:
            lbl_txt = f"📌 Info ({len(hidden_kinds)})"
            btn_w = 84
        btn.configure(text=lbl_txt, width=btn_w)
        tip_names = ", ".join(x[2] for x in hidden_kinds)
        if hasattr(app, "_bind_tooltip"):
            app._bind_tooltip(btn, f"Mostra nuovamente in alto: {tip_names}")
        if not btn.winfo_manager():
            btn.pack(side="right", padx=(0, 6))
    except Exception:
        pass


def restore_all_chat_top_banners(app):
    """Ripristina istantaneamente tutti i banner attivi sopra la chat (Pin, Treni, Sondaggi, Bet)."""
    if app is None:
        return
    app._pinned_dismissed_ids = set()
    app._hype_dismissed_ids = set()
    app._poll_dismissed_ids = set()
    app._pred_dismissed_ids = set()
    if getattr(app, "_hype_collapsed", False):
        _toggle_hype_collapsed(app)

    raw_pins = _active_raw_pins(app)
    if raw_pins:
        _apply_pinned_messages_ui(app, raw_pins)
    if _has_unexpired_raw_hype(app):
        _apply_hype_execution_ui(app, getattr(app, "_hype_raw_exec", None))
    try:
        if hasattr(app, "_update_points_and_poll_ui"):
            app._update_points_and_poll_ui()
    except Exception:
        pass
    _sync_chat_top_restore_btn(app)


def _reconcile_top_chat_banners(app):
    """Mostra indipendentemente `hype_banner` e `pinned_banner` quando attivi (senza nascondersi a vicenda)."""
    hype_w = getattr(app, "hype_banner", None)
    pin_w = getattr(app, "pinned_banner", None)
    has_hype = bool(getattr(app, "_hype_has_valid_exec", False) and hype_w is not None and hype_w.winfo_exists())
    has_pin = bool(getattr(app, "_pinned_active_msg", None) and pin_w is not None and pin_w.winfo_exists())

    hype_refs = getattr(app, "_hype_ui", None) or {}
    hype_sw = hype_refs.get("switch_btn")
    if hype_sw is not None and hype_sw.winfo_exists() and hype_sw.winfo_manager():
        try:
            hype_sw.pack_forget()
        except Exception:
            pass

    if has_hype:
        _pack_chat_top_widget(app, hype_w)
        if hype_refs:
            app.after_idle(lambda r=hype_refs: _redraw_hype_bar(r))
    else:
        _unpack_widget(hype_w)

    if has_pin:
        _pack_chat_top_widget(app, pin_w)
    else:
        _unpack_widget(pin_w)

    _sync_chat_top_restore_btn(app)


def _switch_chat_top_banner(app, target_mode):
    app._chat_top_mode = "pinned" if str(target_mode) == "pinned" else "hype"
    _reconcile_top_chat_banners(app)


def _hide_hype_banner(app):
    job = getattr(app, "_hype_countdown_job", None)
    if job is not None:
        try:
            app.after_cancel(job)
        except Exception:
            pass
        app._hype_countdown_job = None
    app._hype_active_exec = None
    app._hype_has_valid_exec = False
    app._hype_expires_ts = 0.0
    _unpack_widget(getattr(app, "hype_banner", None))
    _reconcile_top_chat_banners(app)


def _hide_pinned_banner(app):
    app._pinned_active_msg = None
    _unpack_widget(getattr(app, "pinned_banner", None))
    _reconcile_top_chat_banners(app)


def _dismiss_current_hype_banner(app):
    ex = getattr(app, "_hype_active_exec", None) or getattr(app, "_hype_raw_exec", None)
    if isinstance(ex, dict) and ex.get("id"):
        ds = getattr(app, "_hype_dismissed_ids", None)
        if ds is None:
            ds = set()
            app._hype_dismissed_ids = ds
        ds.add(str(ex["id"]))
    _hide_hype_banner(app)


def _dismiss_current_pinned_banner(app):
    raw_pins = _active_raw_pins(app)
    ds = getattr(app, "_pinned_dismissed_ids", None)
    if ds is None:
        ds = set()
        app._pinned_dismissed_ids = ds
    pm = getattr(app, "_pinned_active_msg", None)
    if isinstance(pm, dict) and pm.get("id"):
        ds.add(str(pm["id"]))
    for p in raw_pins:
        if p.get("id"):
            ds.add(str(p["id"]))
    _hide_pinned_banner(app)


def _cycle_pinned_message(app):
    raw_pins = _active_raw_pins(app)
    dismissed = getattr(app, "_pinned_dismissed_ids", None) or set()
    vis = [p for p in raw_pins if str(p.get("id")) not in dismissed]
    if len(vis) <= 1:
        return
    app._pinned_cycle_idx = (int(getattr(app, "_pinned_cycle_idx", 0) or 0) + 1) % len(vis)
    _apply_pinned_messages_ui(app, raw_pins)


def _dismiss_current_poll_banner(app):
    ctx = getattr(app, "current_live_context", None) or {}
    poll = ctx.get("active_poll")
    if isinstance(poll, dict) and poll.get("id"):
        ds = getattr(app, "_poll_dismissed_ids", None)
        if ds is None:
            ds = set()
            app._poll_dismissed_ids = ds
        ds.add(f"{poll.get('id')}:{poll.get('status')}")
    _unpack_widget(getattr(app, "poll_banner", None))
    _sync_chat_top_restore_btn(app)


def _dismiss_current_pred_banner(app):
    ctx = getattr(app, "current_live_context", None) or {}
    pred = ctx.get("active_prediction")
    if isinstance(pred, dict) and pred.get("id"):
        ds = getattr(app, "_pred_dismissed_ids", None)
        if ds is None:
            ds = set()
            app._pred_dismissed_ids = ds
        ds.add(f"{pred.get('id')}:{pred.get('status')}")
    _unpack_widget(getattr(app, "bet_banner", None))
    _sync_chat_top_restore_btn(app)


def reset_channel_poll_pred_state(app):
    """Pulisce sondaggi/bet residui quando si cambia canale o si passa a un VOD."""
    if app is None:
        return
    app._poll_dismissed_ids = set()
    app._pred_dismissed_ids = set()
    app._last_poll_render_sig = None
    app._last_pred_render_sig = None
    ctx = getattr(app, "current_live_context", None)
    if isinstance(ctx, dict):
        ctx["active_poll"] = None
        ctx["active_prediction"] = None
    _unpack_widget(getattr(app, "poll_banner", None))
    _unpack_widget(getattr(app, "bet_banner", None))
    _sync_chat_top_restore_btn(app)


_PIN_EMOTE_PIL_CACHE = {}


def _fit_pinned_msg_height(app):
    """Adatta l'altezza (1..6 righe) di `msg_box` alle displaylines wrappate correnti."""
    refs = getattr(app, "_pinned_ui", None)
    if not refs:
        return
    box = refs.get("msg_box")
    if box is None or not box.winfo_exists():
        return
    try:
        cnt = box.count("1.0", "end-1c", "displaylines")
        lines = int(cnt[0]) if isinstance(cnt, (tuple, list)) and cnt else int(cnt or 1)
    except Exception:
        lines = 2
    lines = max(1, min(6, lines))
    try:
        if int(box.cget("height")) != lines:
            box.configure(height=lines)
    except Exception:
        pass


def _load_pin_emote_tk(app, url, on_ready):
    """Scarica/recupera un'emote 20x20 (Twitch o 7TV/BTTV) come ImageTk.PhotoImage."""
    try:
        from PIL import Image, ImageTk
    except Exception:
        return
    cached = _PIN_EMOTE_PIL_CACHE.get(url)
    if cached is not None:
        try:
            on_ready(ImageTk.PhotoImage(cached))
        except Exception:
            pass
        return

    def _w():
        try:
            r = requests.get(url, timeout=6)
            if r.status_code != 200 or not r.content:
                return
            im = Image.open(BytesIO(r.content)).convert("RGBA")
            im.thumbnail((20, 20), Image.Resampling.LANCZOS)
            if len(_PIN_EMOTE_PIL_CACHE) > 250:
                _PIN_EMOTE_PIL_CACHE.clear()
            _PIN_EMOTE_PIL_CACHE[url] = im
            if getattr(app, "app_running", True):
                app.after(0, lambda: on_ready(ImageTk.PhotoImage(im)))
        except Exception:
            pass

    threading.Thread(target=_w, daemon=True).start()


def _refresh_pinned_msg_label(app):
    """Renderizza il messaggio fissato in `msg_box` con emoji Unicode a colori + emote Twitch/7TV/BTTV."""
    refs = getattr(app, "_pinned_ui", None)
    if not refs:
        return
    box = refs.get("msg_box")
    if box is None or not box.winfo_exists():
        return
    raw_txt = str(refs.get("msg_raw_text") or "")
    frags = list(refs.get("msg_frags") or [])
    if not frags and raw_txt:
        frags = [{"text": raw_txt, "emote_id": ""}]

    sig = (raw_txt, tuple((f.get("text", ""), f.get("emote_id", "")) for f in frags))
    if sig == refs.get("msg_sig"):
        _fit_pinned_msg_height(app)
        return
    refs["msg_sig"] = sig
    seq = int(refs.get("render_seq", 0)) + 1
    refs["render_seq"] = seq
    refs["msg_emote_imgs"] = []

    bg_hex = _state.tk_color(THEME["bg_streamer_card"])
    fg_hex = _state.tk_color(THEME["text_main"])
    emote_mgr = getattr(app, "emote_mgr", None)

    try:
        box.configure(state="normal", bg=bg_hex, fg=fg_hex)
        box.delete("1.0", "end")

        pending_loads = []  # (mark_name, url, fallback_text)

        def _insert_emote_or_text(tok_txt, em_id=""):
            url = ""
            if em_id:
                url = f"https://static-cdn.jtvnw.net/emoticons/v2/{em_id}/default/dark/1.0"
            elif emote_mgr is not None:
                try:
                    info = emote_mgr.get_emote_info(tok_txt)
                    if isinstance(info, dict) and info.get("url"):
                        url = str(info["url"])
                except Exception:
                    info = None
            if url:
                # Prova subito PhotoImage già in cache emote_mgr o _PIN_EMOTE_PIL_CACHE
                if emote_mgr is not None and not em_id:
                    try:
                        ph = emote_mgr.get_emote_photo(tok_txt, size=20)
                        if ph is not None:
                            refs["msg_emote_imgs"].append(ph)
                            box.image_create("end", image=ph, padx=1)
                            return
                    except Exception:
                        pass
                mk = f"pin_em_{seq}_{len(pending_loads)}"
                box.mark_set(mk, "end-1c")
                box.mark_gravity(mk, "left")
                box.insert("end", tok_txt)
                mk_end = f"{mk}_end"
                box.mark_set(mk_end, "end-1c")
                box.mark_gravity(mk_end, "right")
                pending_loads.append((mk, mk_end, url, tok_txt))
                return
            box.insert("end", tok_txt)

        import re
        for fr in frags:
            ft = str(fr.get("text") or "")
            em_id = str(fr.get("emote_id") or "").strip()
            if em_id:
                _insert_emote_or_text(ft, em_id=em_id)
                continue
            # Spezza mantenendo spazi/parole per intercettare eventuali emote 7TV/BTTV/Twitch
            for part in re.split(r"(\s+)", ft):
                if not part:
                    continue
                if part.isspace():
                    box.insert("end", part)
                else:
                    _insert_emote_or_text(part, em_id="")

        box.configure(state="disabled")
        _fit_pinned_msg_height(app)
        app.after_idle(lambda a=app: _fit_pinned_msg_height(a))

        for mk, mk_end, url, _ft in pending_loads:
            def _apply_ph(ph, m1=mk, m2=mk_end, cur_seq=seq):
                if cur_seq != refs.get("render_seq") or not box.winfo_exists():
                    return
                try:
                    refs["msg_emote_imgs"].append(ph)
                    box.configure(state="normal")
                    box.delete(m1, m2)
                    box.image_create(m1, image=ph, padx=1)
                    box.configure(state="disabled")
                    _fit_pinned_msg_height(app)
                except Exception:
                    pass

            _load_pin_emote_tk(app, url, _apply_ph)
    except Exception:
        pass


def _apply_pinned_messages_ui(app, pins_list):
    """Aggiorna `pinned_banner` in cima alla chat (con supporto a più messaggi fissati e ripristino dall'alto)."""
    app._pinned_raw_list = list(pins_list or [])
    pin_w = getattr(app, "pinned_banner", None)
    refs = getattr(app, "_pinned_ui", None)
    if pin_w is None or not pin_w.winfo_exists() or not refs:
        return

    dismissed = getattr(app, "_pinned_dismissed_ids", None) or set()
    visible_pins = [
        pm for pm in (pins_list or [])
        if isinstance(pm, dict) and pm.get("id") and str(pm["id"]) not in dismissed
    ]

    if not visible_pins:
        _hide_pinned_banner(app)
        return

    idx = int(getattr(app, "_pinned_cycle_idx", 0) or 0) % len(visible_pins)
    app._pinned_cycle_idx = idx
    chosen = visible_pins[idx]

    cyc_btn = refs.get("cycle_btn")
    if cyc_btn is not None and cyc_btn.winfo_exists():
        try:
            if len(visible_pins) > 1:
                cyc_btn.configure(text=f"{idx + 1}/{len(visible_pins)} ▸")
                if not cyc_btn.winfo_manager():
                    cyc_btn.pack(side="right", padx=(2, 2), before=refs["close_btn"])
            elif cyc_btn.winfo_manager():
                cyc_btn.pack_forget()
        except Exception:
            pass

    pid = str(chosen["id"])
    was_active = bool(getattr(app, "_pinned_active_msg", None))
    is_new = (pid != getattr(app, "_pinned_last_msg_id", ""))
    app._pinned_last_msg_id = pid
    app._pinned_active_msg = chosen

    p_type = str(chosen.get("type") or "MOD").upper()
    refs["badge_lbl"].configure(text="💎 Hype Pin" if "HYPE" in p_type or "PAID" in p_type else "📌 Fissato")

    sender = str(chosen.get("sender_name") or "Utente")
    pby = str(chosen.get("pinned_by") or "").strip()
    scolor = str(chosen.get("sender_color") or "").strip()
    if not (scolor.startswith("#") and len(scolor) in (4, 7)):
        scolor = None
    refs["author_lbl"].configure(
        text=sender,
        text_color=(scolor if scolor else THEME["text_main"]),
    )
    refs["msg_raw_text"] = str(chosen.get("text") or "")
    refs["msg_frags"] = list(chosen.get("fragments") or [])
    refs["msg_sig"] = None
    _refresh_pinned_msg_label(app)
    mod_lbl = refs["mod_lbl"]
    if pby and pby.lower() != sender.lower():
        mod_lbl.configure(text=f"Fissato da {pby}")
        if not mod_lbl.winfo_manager():
            mod_lbl.pack(fill="x", anchor="w", pady=(2, 0))
    elif mod_lbl.winfo_manager():
        mod_lbl.pack_forget()

    _reconcile_top_chat_banners(app)
    if (not was_active or is_new) and pin_w.winfo_manager():
        try:
            animate_border_pop(pin_w, flash_color="#7E67DB", rest_color=THEME["border_hover"], duration_ms=220)
        except Exception:
            pass


def _toggle_hype_collapsed(app):
    collapsed = not bool(getattr(app, "_hype_collapsed", False))
    app._hype_collapsed = collapsed
    refs = getattr(app, "_hype_ui", None)
    if not refs:
        return
    try:
        body = refs["body"]
        cbtn = refs["collapse_btn"]
        mini = refs["mini_pct_lbl"]
        if collapsed:
            if body.winfo_manager():
                body.pack_forget()
            cbtn.configure(text="▾")
            if not mini.winfo_manager():
                mini.pack(side="left", padx=(2, 0))
        else:
            if mini.winfo_manager():
                mini.pack_forget()
            if not body.winfo_manager():
                body.pack(fill="x", padx=8, pady=(0, 6))
            cbtn.configure(text="▴")
            app.after_idle(lambda r=refs: _redraw_hype_bar(r))
    except Exception:
        pass


def _schedule_hype_countdown(app):
    job = getattr(app, "_hype_countdown_job", None)
    if job is not None:
        try:
            app.after_cancel(job)
        except Exception:
            pass
        app._hype_countdown_job = None

    def _tick():
        app._hype_countdown_job = None
        if not getattr(app, "app_running", True):
            return
        ex = getattr(app, "_hype_active_exec", None)
        if not ex:
            return
        rem = max(0, int(round(float(getattr(app, "_hype_expires_ts", 0.0) or 0.0) - time.time())))
        refs = getattr(app, "_hype_ui", None)
        if refs and refs["timer_lbl"].winfo_exists():
            refs["timer_lbl"].configure(text=_fmt_mmss(rem))
        if rem <= 0:
            # Conferma fine treno via GQL invece di nascondere a vuoto se appena esteso
            seq = int(getattr(app, "_hype_watch_seq", 0) or 0)
            ch = str(getattr(app, "_hype_watch_channel", "") or "")
            if ch:
                threading.Thread(
                    target=lambda: _refresh_hype_once(app, ch, seq),
                    daemon=True,
                ).start()
            return
        app._hype_countdown_job = app.after(1000, _tick)

    app._hype_countdown_job = app.after(1000, _tick)


def _apply_hype_execution_ui(app, ex):
    """Aggiorna e mostra/nasconde `hype_banner` sul main thread in base a `execution`."""
    if not hasattr(app, "hype_banner") or not app.hype_banner.winfo_exists():
        return
    if not ex or not isinstance(ex, dict) or not ex.get("id"):
        app._hype_raw_exec = None
        app._hype_raw_expires_ts = 0.0
        _hide_hype_banner(app)
        return

    prog = ex.get("progress") or {}
    rem_s = int(prog.get("remainingSeconds") or 0)
    exp_ts = _parse_iso_ts(ex.get("expiresAt"))
    now_t = time.time()
    if rem_s > 0:
        calc_exp = now_t + rem_s
    elif exp_ts > now_t:
        calc_exp = exp_ts
        rem_s = int(round(exp_ts - now_t))
    else:
        app._hype_raw_exec = None
        app._hype_raw_expires_ts = 0.0
        _hide_hype_banner(app)
        return

    app._hype_raw_exec = ex
    app._hype_raw_expires_ts = calc_exp

    ex_id = str(ex["id"])
    if ex_id in (getattr(app, "_hype_dismissed_ids", None) or set()):
        _hide_hype_banner(app)
        return

    lvl_obj = prog.get("level") or {}
    lvl = max(1, int(lvl_obj.get("value") or 1))
    goal = max(1, int(prog.get("goal") or lvl_obj.get("goal") or 1))
    cur_prog = max(0, int(prog.get("progression") or 0))
    pct = max(0.0, min(1.0, cur_prog / float(goal)))
    pct_int = int(round(pct * 100))
    app._hype_expires_ts = calc_exp

    kind = _hype_kind_from_exec(ex)
    pal = _hype_palette(kind)
    refs = app._hype_ui
    refs["pal"] = pal
    refs["pct"] = pct

    is_new = (ex_id != getattr(app, "_hype_last_exec_id", ""))
    app._hype_last_exec_id = ex_id
    app._hype_active_exec = ex
    app._hype_has_valid_exec = True
    if ex_id != getattr(app, "_hype_last_switch_id", ""):
        app._hype_last_switch_id = ex_id
        app._chat_top_mode = "hype"

    banner = refs["banner"]
    banner.configure(fg_color=pal["bg"], border_color=pal["border"])
    refs["stripe"].configure(fg_color=pal["stripe"])
    ico = _get_hype_kind_icon(kind, (18, 18))
    refs["icon_lbl"].configure(image=ico, text="" if ico else "⚡")
    refs["badge_lbl"].configure(text=pal["badge_txt"], fg_color=pal["badge_bg"], text_color=pal["badge_fg"])
    refs["lvl_lbl"].configure(text=f"LVL {lvl}", fg_color=pal["lvl_bg"], text_color=pal["lvl_fg"])
    refs["timer_lbl"].configure(text=_fmt_mmss(rem_s), text_color=pal["timer_fg"])
    refs["pct_lbl"].configure(text=f"{pct_int}%", text_color=pal["timer_fg"])
    refs["mini_pct_lbl"].configure(text=f"• {pct_int}%", text_color=pal["timer_fg"])
    refs["pts_lbl"].configure(text=f"{_fmt_num(cur_prog)} / {_fmt_num(goal)}", text_color=pal["sub_fg"])

    # Conduttore principale
    conds = ex.get("conductors") or []
    top_c = conds[0] if (isinstance(conds, list) and conds) else None
    if isinstance(top_c, dict) and isinstance(top_c.get("user"), dict):
        u = top_c["user"]
        cname = str(u.get("displayName") or u.get("login") or "").strip()
        src = str(top_c.get("source") or "").upper()
        src_lbl = "Sub" if "SUB" in src else ("Bits" if "BIT" in src else "")
        c_txt = f"Conduttore: {cname}" + (f" ({src_lbl})" if src_lbl else "")
        refs["cond_txt_lbl"].configure(text=c_txt)
        av_url = str(u.get("profileImageURL") or "").strip()
        av_lbl = refs["cond_avatar_lbl"]
        if av_url:
            if not av_lbl.winfo_manager():
                av_lbl.pack(side="left", padx=(0, 5), before=refs["cond_txt_lbl"])
            if av_url != refs.get("last_avatar_url"):
                refs["last_avatar_url"] = av_url
                _load_hype_image_async(
                    app, av_url, (16, 16), True,
                    lambda img, lb=av_lbl, r=refs: (r.__setitem__("cond_img", img), lb.configure(image=img)) if lb.winfo_exists() else None,
                )
        elif av_lbl.winfo_manager():
            av_lbl.pack_forget()
    else:
        refs["cond_txt_lbl"].configure(text=f"Totale treno: {_fmt_num(prog.get('total') or 0)}")
        if refs["cond_avatar_lbl"].winfo_manager():
            refs["cond_avatar_lbl"].pack_forget()

    # Riga inferiore: info Treno del Tesoro / Record + emote premio
    ath = ex.get("allTimeHigh") or {}
    ath_lvl = int(((ath.get("level") or {}).get("value")) or 0)
    promo_txt = ""
    if kind == "treasure":
        if lvl >= 5:
            promo_txt = "Sconto -35% su 5+ Sub Regalo sbloccato!"
            refs["promo_lbl"].configure(text=promo_txt, text_color=("#059669", "#34D399"))
        else:
            promo_txt = f"Livello 5: sblocca -35% Sub Regalo (Record Lvl {ath_lvl})" if ath_lvl > 0 else "Livello 5: sblocca -35% su 5+ Sub Regalo"
            refs["promo_lbl"].configure(text=promo_txt, text_color=pal["sub_fg"])
    elif ath_lvl > 0:
        promo_txt = f"Record canale: LVL {ath_lvl}"
        refs["promo_lbl"].configure(text=promo_txt, text_color=pal["sub_fg"])
    else:
        refs["promo_lbl"].configure(text="")

    rewards = [rw for rw in (lvl_obj.get("rewards") or []) if isinstance(rw, dict) and rw.get("id") and str(rw.get("type") or "").upper() == "EMOTE"]
    rew_ids = tuple(str(rw["id"]) for rw in rewards[:4])
    if rew_ids != refs.get("last_rewards_sig"):
        refs["last_rewards_sig"] = rew_ids
        rw_row = refs["rewards_row"]
        for ch_w in rw_row.winfo_children():
            ch_w.destroy()
        refs["reward_imgs"] = []
        for eid in rew_ids:
            em_lbl = tk.Label(rw_row, bg=_state.tk_color(pal["bg"]), bd=0, highlightthickness=0)
            em_lbl.pack(side="left", padx=(2, 0))
            url = f"https://static-cdn.jtvnw.net/emoticons/v2/{eid}/default/dark/1.0"
            _load_hype_image_async(
                app, url, (18, 18), False,
                lambda img, lb=em_lbl, r=refs: (r["reward_imgs"].append(img), lb.configure(image=img)) if lb.winfo_exists() else None,
            )
    else:
        for ch_w in refs["rewards_row"].winfo_children():
            try:
                ch_w.configure(bg=_state.tk_color(pal["bg"]))
            except Exception:
                pass

    if promo_txt or rew_ids:
        if not refs["foot_row"].winfo_manager():
            refs["foot_row"].pack(fill="x", pady=(3, 0))
    elif refs["foot_row"].winfo_manager():
        refs["foot_row"].pack_forget()

    was_visible = bool(banner.winfo_manager())
    _reconcile_top_chat_banners(app)
    _redraw_hype_bar(refs)
    _schedule_hype_countdown(app)
    if (not was_visible or is_new) and banner.winfo_exists() and banner.winfo_manager():
        try:
            animate_border_pop(banner, flash_color=pal["flash"], rest_color=pal["border"], duration_ms=260)
        except Exception:
            pass


def _refresh_hype_once(app, channel_login, seq):
    if seq != int(getattr(app, "_hype_watch_seq", 0) or 0) or not getattr(app, "app_running", True):
        return ""
    ch_id, ex, pins = fetch_channel_hype_and_pins(channel_login, engine=getattr(app, "engine", None))
    if seq != int(getattr(app, "_hype_watch_seq", 0) or 0) or not getattr(app, "app_running", True):
        return ch_id

    def _ui():
        if seq != int(getattr(app, "_hype_watch_seq", 0) or 0) or not getattr(app, "app_running", True):
            return
        _apply_pinned_messages_ui(app, pins)
        _apply_hype_execution_ui(app, ex)

    try:
        app.after(0, _ui)
    except Exception:
        pass
    return ch_id


def _ws_connect_hermes():
    ctx = ssl.create_default_context()
    raw = socket.create_connection((_HERMES_HOST, 443), timeout=8)
    sock = ctx.wrap_socket(raw, server_hostname=_HERMES_HOST)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    req = (
        f"GET {_HERMES_PATH} HTTP/1.1\r\n"
        f"Host: {_HERMES_HOST}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"Origin: https://www.twitch.tv\r\n"
        f"User-Agent: Mozilla/5.0\r\n\r\n"
    )
    sock.sendall(req.encode("ascii"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError("Hermes handshake closed")
        buf += chunk
    if b"101" not in buf.split(b"\r\n", 1)[0]:
        raise RuntimeError("Hermes upgrade failed")
    return sock


def _ws_send_frame(sock, opcode, data_bytes):
    mask = os.urandom(4)
    hdr = bytearray([0x80 | (opcode & 0x0F)])
    n = len(data_bytes)
    if n < 126:
        hdr.append(0x80 | n)
    elif n < 65536:
        hdr.append(0x80 | 126)
        hdr.extend(struct.pack("!H", n))
    else:
        hdr.append(0x80 | 127)
        hdr.extend(struct.pack("!Q", n))
    hdr.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data_bytes))
    sock.sendall(bytes(hdr) + masked)


def _ws_recv_frame(sock):
    def _recvn(k):
        out = bytearray()
        while len(out) < k:
            ch = sock.recv(k - len(out))
            if not ch:
                raise EOFError("Hermes EOF")
            out.extend(ch)
        return bytes(out)

    b1, b2 = _recvn(2)
    opcode = b1 & 0x0F
    ln = b2 & 0x7F
    if ln == 126:
        ln = struct.unpack("!H", _recvn(2))[0]
    elif ln == 127:
        ln = struct.unpack("!Q", _recvn(8))[0]
    if b2 & 0x80:
        _recvn(4)
    payload = _recvn(ln) if ln > 0 else b""
    return opcode, payload


def _hype_hermes_worker(app, channel_login, seq):
    # 1) Query iniziale GQL per avere subito channel_id + stato attuale
    ch_id = _refresh_hype_once(app, channel_login, seq)
    if seq != int(getattr(app, "_hype_watch_seq", 0) or 0) or not ch_id:
        return

    last_poll = time.monotonic()
    while seq == int(getattr(app, "_hype_watch_seq", 0) or 0) and getattr(app, "app_running", True):
        sock = None
        try:
            sock = _ws_connect_hermes()
            app._hype_ws_sock = sock
            sock.settimeout(5.0)
            now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            for idx, topic in enumerate((
                f"hype-train-events-v1.{ch_id}",
                f"hype-train-events-v2.{ch_id}",
                f"pinned-chat-messages-v1.{ch_id}",
                f"polls.{ch_id}",
                f"predictions-channel-v1.{ch_id}",
            )):
                sub_msg = {
                    "type": "subscribe",
                    "id": f"twixy-ht-{seq}-{idx}",
                    "subscribe": {
                        "id": f"ht-sub-{seq}-{idx}",
                        "type": "pubsub",
                        "pubsub": {"topic": topic},
                    },
                    "timestamp": now_iso,
                }
                _ws_send_frame(sock, 0x1, json.dumps(sub_msg).encode("utf-8"))

            while seq == int(getattr(app, "_hype_watch_seq", 0) or 0) and getattr(app, "app_running", True):
                try:
                    op, data = _ws_recv_frame(sock)
                except socket.timeout:
                    # Backup poll gentile: 5s se treno attivo, 14s se fermo
                    interval = 5.0 if getattr(app, "_hype_active_exec", None) else 14.0
                    if (time.monotonic() - last_poll) >= interval:
                        last_poll = time.monotonic()
                        _refresh_hype_once(app, channel_login, seq)
                    continue

                if op == 0x8:  # Close
                    break
                if op == 0x9:  # Ping -> Pong
                    _ws_send_frame(sock, 0xA, data)
                    continue
                if op == 0x1:
                    txt = data.decode("utf-8", errors="ignore")
                    if "polls." in txt or "predictions-channel-v1" in txt:
                        _trigger_poll_pred_refresh_async(app, channel_login, seq)
                    if "hype-train-events" in txt or "pinned-chat-messages" in txt or '"notification"' in txt:
                        last_poll = time.monotonic()
                        _refresh_hype_once(app, channel_login, seq)
        except Exception:
            if seq != int(getattr(app, "_hype_watch_seq", 0) or 0) or not getattr(app, "app_running", True):
                break
            # Fallback polling se Hermes momentaneamente non raggiungibile
            time.sleep(4.0)
            if seq == int(getattr(app, "_hype_watch_seq", 0) or 0) and getattr(app, "app_running", True):
                last_poll = time.monotonic()
                _refresh_hype_once(app, channel_login, seq)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
                if getattr(app, "_hype_ws_sock", None) is sock:
                    app._hype_ws_sock = None


def stop_hype_train_watcher(app):
    """Ferma il watcher Hermes/GQL e nasconde i banner Hype Train e Messaggi Fissati."""
    if app is None:
        return
    app._hype_watch_seq = int(getattr(app, "_hype_watch_seq", 0) or 0) + 1
    app._hype_watch_channel = ""
    app._hype_last_switch_id = ""
    app._hype_last_exec_id = ""
    app._hype_raw_exec = None
    app._hype_raw_expires_ts = 0.0
    app._hype_dismissed_ids = set()
    app._chat_top_mode = "auto"
    app._pinned_last_msg_id = ""
    app._pinned_raw_list = []
    app._pinned_cycle_idx = 0
    app._pinned_dismissed_ids = set()
    sock = getattr(app, "_hype_ws_sock", None)
    app._hype_ws_sock = None
    if sock is not None:
        try:
            sock.close()
        except Exception:
            pass
    try:
        _hide_pinned_banner(app)
        _hide_hype_banner(app)
        _sync_chat_top_restore_btn(app)
    except Exception:
        pass


_COMBINED_POLL_PRED_QUERY = """
query GetChannelPollsAndPredictions($login: String!) {
  user(login: $login) {
    channel {
      activePoll {
        id
        title
        status
        endedAt
        totalVoters
        remainingDurationMilliseconds
        choices {
          id
          title
          totalVoters
        }
      }
      polls(first: 1) {
        edges {
          node {
            id
            title
            status
            endedAt
            totalVoters
            remainingDurationMilliseconds
            choices {
              id
              title
              totalVoters
            }
          }
        }
      }
      activePredictionEvents {
        id
        title
        status
        predictionWindowSeconds
        createdAt
        lockedAt
        endedAt
        winningOutcome { id title }
        outcomes {
          id
          title
          color
          totalUsers
          totalPoints
        }
      }
      resolvedPredictionEvents(first: 1) {
        edges {
          node {
            id
            title
            status
            endedAt
            winningOutcome { id title }
            outcomes {
              id
              title
              color
              totalUsers
              totalPoints
            }
          }
        }
      }
    }
  }
}
"""


def fetch_channel_polls_and_predictions_fast(self_eng, channel_login):
    """Singola query GQL combinata per Sondaggi e Pronostici (Bet), con filtro temporale `<= 45s` sui conclusi."""
    login = str(channel_login or "").strip().lower()
    if not login:
        return {"active_poll": None, "active_prediction": None}
    active_poll = None
    active_prediction = None
    now_t = time.time()
    try:
        q = {"query": _COMBINED_POLL_PRED_QUERY, "variables": {"login": login}}
        if hasattr(self_eng, "_gql_query_channel_fallback"):
            res = self_eng._gql_query_channel_fallback(q)
        else:
            res = self_eng.gql_post(q, use_auth=False, custom_client_id=_DEFAULT_CID)
        ch = (((res or {}).get("data") or {}).get("user") or {}).get("channel") or {}

        ap = ch.get("activePoll")
        if isinstance(ap, dict) and ap.get("id") and ap.get("status") in ("ACTIVE", "COMPLETED"):
            if ap.get("status") == "COMPLETED":
                end_ts = _parse_iso_ts(ap.get("endedAt"))
                if end_ts <= 0 or (now_t - end_ts) <= 45.0:
                    active_poll = ap
            else:
                active_poll = ap

        if active_poll is None:
            p_edges = ((ch.get("polls") or {}).get("edges")) or []
            if p_edges and isinstance(p_edges[0], dict):
                cand_p = p_edges[0].get("node") or {}
                if cand_p.get("id"):
                    st_p = str(cand_p.get("status") or "")
                    if st_p == "ACTIVE":
                        active_poll = cand_p
                    elif st_p == "COMPLETED":
                        end_ts = _parse_iso_ts(cand_p.get("endedAt"))
                        if end_ts > 0 and -5.0 <= (now_t - end_ts) <= 45.0:
                            active_poll = cand_p

        act_preds = ch.get("activePredictionEvents") or []
        if isinstance(act_preds, list) and act_preds:
            p0 = act_preds[0]
            if isinstance(p0, dict) and p0.get("id"):
                active_prediction = p0

        if active_prediction is None:
            r_edges = ((ch.get("resolvedPredictionEvents") or {}).get("edges")) or []
            if r_edges and isinstance(r_edges[0], dict):
                cand_ev = r_edges[0].get("node") or {}
                end_ts = _parse_iso_ts(cand_ev.get("endedAt"))
                if cand_ev.get("id") and end_ts > 0 and -5.0 <= (now_t - end_ts) <= 45.0:
                    active_prediction = cand_ev
    except Exception:
        try:
            orig_fn = getattr(_state.orig, "_orig_fetch_polls_preds", None)
            if callable(orig_fn):
                return orig_fn(self_eng, login)
        except Exception:
            pass
    return {"active_poll": active_poll, "active_prediction": active_prediction}


def _trigger_poll_pred_refresh_async(app, channel_login, seq):
    def _w():
        if seq != int(getattr(app, "_hype_watch_seq", 0) or 0) or not getattr(app, "app_running", True):
            return
        eng = getattr(app, "engine", None)
        if eng is None or not hasattr(eng, "fetch_channel_polls_and_predictions"):
            return
        try:
            pp = eng.fetch_channel_polls_and_predictions(channel_login)
            if not isinstance(pp, dict):
                return
            ctx = getattr(app, "current_live_context", None)
            if not isinstance(ctx, dict):
                ctx = {}
                app.current_live_context = ctx
            ctx["active_poll"] = pp.get("active_poll")
            ctx["active_prediction"] = pp.get("active_prediction")
            if hasattr(app, "_safe_ui"):
                app._safe_ui(app._update_points_and_poll_ui)
            else:
                app.after(0, app._update_points_and_poll_ui)
        except Exception:
            pass

    threading.Thread(target=_w, daemon=True).start()


def _redesigned_update_points_and_poll_ui(self):
    """Avvolge `_orig_update_points_and_poll_ui` rispettando la chiusura (`×`) di Sondaggi/Bet e aggiornando il tasto Mostra."""
    orig_fn = getattr(_state.orig, "_orig_update_points_and_poll_ui", None)
    if callable(orig_fn):
        orig_fn(self)

    ctx = getattr(self, "current_live_context", None) or {}

    poll = ctx.get("active_poll")
    poll_dis = getattr(self, "_poll_dismissed_ids", None) or set()
    if isinstance(poll, dict) and poll.get("id"):
        pk = f"{poll.get('id')}:{poll.get('status')}"
        if pk in poll_dis or str(poll.get("id")) in poll_dis:
            _unpack_widget(getattr(self, "poll_banner", None))

    pred = ctx.get("active_prediction")
    pred_dis = getattr(self, "_pred_dismissed_ids", None) or set()
    if isinstance(pred, dict) and pred.get("id"):
        ek = f"{pred.get('id')}:{pred.get('status')}"
        if ek in pred_dis or str(pred.get("id")) in pred_dis:
            _unpack_widget(getattr(self, "bet_banner", None))

    _sync_chat_top_restore_btn(self)


def start_hype_train_watcher(app, channel_login):
    """Avvia monitoraggio real-time Hype/Treasure Train per `channel_login`."""
    if app is None or getattr(app, "is_gaming_mode", False):
        return
    ch = str(channel_login or "").strip().lower()
    stop_hype_train_watcher(app)
    if not ch:
        return
    seq = int(getattr(app, "_hype_watch_seq", 0) or 0)
    app._hype_watch_channel = ch
    threading.Thread(
        target=_hype_hermes_worker,
        args=(app, ch, seq),
        daemon=True,
        name=f"twixy_hype_{ch}",
    ).start()
