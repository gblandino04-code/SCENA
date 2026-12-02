"""Motore live chat IRC Twitch, emote (Twitch/7TV/BTTV/FFZ), Hype Train, Sondaggi, Pronostici e Messaggi Fissati.

Riutilizza il trasporto IRC resiliente (WSS :443 + TLS :6697) e le query GQL di `vendor/twixy/`.
"""

from __future__ import annotations

import datetime
import queue
import random
import re
import socket
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import requests

import sys
from pathlib import Path
from backend.config import ensure_vendor_paths, load_local_config
from backend.headless_stubs import install_headless_stubs

_MOD_VENDOR = Path(__file__).resolve().parent / "vendor"
install_headless_stubs()
if _MOD_VENDOR.is_dir() and str(_MOD_VENDOR) not in sys.path:
    sys.path.insert(0, str(_MOD_VENDOR))
ensure_vendor_paths()

TWITCH_GQL_URL = "https://gql.twitch.tv/gql"
TWITCH_GQL_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"

DEFAULT_TWITCH_GLOBALS: List[Tuple[str, str]] = [
    ("Kappa", "25"),
    ("LUL", "425618"),
    ("PogChamp", "305954156"),
    ("Keepo", "1902"),
    ("BibleThump", "86"),
    ("DansGame", "33"),
    ("Kreygasm", "41"),
    ("4Head", "354"),
    ("ResidentSleeper", "245"),
    ("WutFace", "28087"),
    ("FailFish", "360"),
    ("NotLikeThis", "58765"),
    ("SeemsGood", "64138"),
    ("VoHiYo", "81274"),
    ("HeyGuys", "30259"),
    ("BabyRage", "22639"),
    ("PJSalt", "36"),
    ("SwiftRage", "34"),
    ("SMOrc", "52"),
    ("TriHard", "120232"),
    ("CoolCat", "58127"),
    ("CurseLit", "114836"),
    ("StinkyCheese", "90076"),
    ("bleedPurple", "166266"),
    ("PopCorn", "115233"),
    ("OSFrog", "55338"),
    ("KonCha", "160400"),
    ("TehePelo", "160404"),
]

UNICODE_EMOJIS: List[str] = [
    "😂", "🔥", "❤️", "😍", "😭", "💀", "🤣", "👏", "🙌", "😎",
    "😱", "🤯", "🤩", "🥳", "👀", "💯", "✨", "⚡", "🏆", "👑",
    "🎮", "⚽", "🇮🇹", "🍿", "🫡", "🤝", "💪", "🙏", "😤", "🥶",
    "🤡", "🐐", "💎", "🚀", "🎉", "🫶", "😈", "👀", "🤔", "😴",
]

_HYPE_AND_PINS_GQL = """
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
          pinnedBy { id login displayName }
          pinnedMessage {
            id
            sender { id login displayName chatColor }
            content {
              text
              fragments {
                text
                content {
                  __typename
                  ... on Emote { id token }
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
        progress {
          level { value goal rewards { id type } }
          goal
          total
          remainingSeconds
          progression
        }
        allTimeHigh { level { value } total }
        conductors {
          source
          user { id login displayName profileImageURL(width: 70) }
        }
      }
    }
  }
}
"""

_POLLS_AND_PREDS_GQL = """
query GetChannelPollsAndPredictions($login: String!) {
  user(login: $login) {
    channel {
      activePoll {
        id title status endedAt totalVoters remainingDurationMilliseconds
        choices { id title totalVoters }
      }
      polls(first: 1) {
        edges {
          node {
            id title status endedAt totalVoters remainingDurationMilliseconds
            choices { id title totalVoters }
          }
        }
      }
      activePredictionEvents {
        id title status predictionWindowSeconds createdAt lockedAt endedAt
        winningOutcome { id title }
        outcomes { id title color totalUsers totalPoints }
      }
      resolvedPredictionEvents(first: 1) {
        edges {
          node {
            id title status endedAt
            winningOutcome { id title }
            outcomes { id title color totalUsers totalPoints }
          }
        }
      }
    }
  }
}
"""


def _parse_iso_ts(iso_str: Any) -> float:
    s = str(iso_str or "").strip()
    if not s:
        return 0.0
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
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


def _unescape_irc_tag(val: str) -> str:
    return (
        val.replace(r"\s", " ")
        .replace(r"\:", ";")
        .replace(r"\r", "\r")
        .replace(r"\n", "\n")
        .replace(r"\\", "\\")
    )


def _parse_irc_tags(tag_str: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not tag_str:
        return out
    for part in tag_str.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = _unescape_irc_tag(v)
        elif part:
            out[part] = ""
    return out


def _extract_7tv_url(em: Dict[str, Any]) -> str:
    data = em.get("data") or {}
    host = data.get("host") or {}
    base_u = str(host.get("url") or "").strip()
    if base_u.startswith("//"):
        base_u = "https:" + base_u
    if not base_u:
        eid = em.get("id")
        if eid:
            base_u = f"https://cdn.7tv.app/emote/{eid}"
        else:
            return ""
    files = host.get("files") or []
    avail = {str(f.get("name") or "") for f in files if isinstance(f, dict)}
    chosen = "1x.webp"
    for cand in ("1x.webp", "1x.gif", "1x.png", "2x.webp", "2x.gif", "2x.png"):
        if cand in avail:
            chosen = cand
            break
    return f"{base_u.rstrip('/')}/{chosen}"


class TwitchEmoteCatalog:
    """Catalogo thread-safe di emote (Twitch, 7TV, BTTV, FFZ) e badge globali + per canale."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._http = requests.Session()
        self._http.headers.update({"User-Agent": "SCENA/2.0"})

        self._globals_loaded = False
        self.global_emotes: Dict[str, Dict[str, str]] = {
            name: {
                "name": name,
                "url": f"https://static-cdn.jtvnw.net/emoticons/v2/{eid}/default/dark/1.0",
                "source": "Twitch",
            }
            for name, eid in DEFAULT_TWITCH_GLOBALS
        }
        self.global_badges: Dict[Tuple[str, str], Dict[str, str]] = {}
        self._channel_cache: Dict[str, Dict[str, Any]] = {}

    def ensure_globals_async(self) -> None:
        with self._lock:
            if self._globals_loaded:
                return
            self._globals_loaded = True
        threading.Thread(target=self._load_globals, daemon=True).start()

    def _load_globals(self) -> None:
        # 1) Twitch Global Badges via GQL
        try:
            q = {
                "query": """
                query GlobalBadges {
                  badges { setID version image1x: imageURL(size: NORMAL) title }
                }
                """
            }
            r = self._http.post(
                TWITCH_GQL_URL, json=q, headers={"Client-ID": TWITCH_GQL_CLIENT_ID}, timeout=8
            )
            if r.status_code == 200:
                badges = ((r.json().get("data") or {}).get("badges")) or []
                gb = {}
                for b in badges:
                    sid, ver, url = str(b.get("setID") or ""), str(b.get("version") or ""), str(b.get("image1x") or "")
                    if sid and ver and url:
                        gb[(sid, ver)] = {"url": url, "title": str(b.get("title") or sid)}
                if gb:
                    with self._lock:
                        self.global_badges.update(gb)
        except Exception:
            pass

        # 2) 7TV Global
        try:
            r = self._http.get("https://7tv.io/v3/emote-sets/global", timeout=6)
            if r.status_code == 200:
                items = {}
                for em in (r.json().get("emotes") or []):
                    name = str(em.get("name") or "")
                    url = _extract_7tv_url(em)
                    if name and url:
                        items[name] = {"name": name, "url": url, "source": "7TV"}
                if items:
                    with self._lock:
                        self.global_emotes.update(items)
        except Exception:
            pass

        # 3) BTTV Global
        try:
            r = self._http.get("https://api.betterttv.net/3/cached/emotes/global", timeout=6)
            if r.status_code == 200:
                items = {}
                for em in (r.json() or []):
                    code, eid = str(em.get("code") or ""), str(em.get("id") or "")
                    if code and eid:
                        items[code] = {
                            "name": code,
                            "url": f"https://cdn.betterttv.net/emote/{eid}/1x",
                            "source": "BTTV",
                        }
                if items:
                    with self._lock:
                        self.global_emotes.update(items)
        except Exception:
            pass

        # 4) FFZ Global
        try:
            r = self._http.get("https://api.frankerfacez.com/v1/set/global", timeout=6)
            if r.status_code == 200:
                sets = r.json().get("sets") or {}
                items = {}
                for sdata in sets.values():
                    for em in (sdata.get("emoticons") or []):
                        name = str(em.get("name") or "")
                        urls = em.get("urls") or {}
                        u = str(urls.get("1") or urls.get("2") or urls.get("4") or "")
                        if name and u:
                            if u.startswith("//"):
                                u = "https:" + u
                            items[name] = {"name": name, "url": u, "source": "FFZ"}
                if items:
                    with self._lock:
                        self.global_emotes.update(items)
        except Exception:
            pass

    def load_channel(self, channel_login: str, force: bool = False) -> Dict[str, Any]:
        self.ensure_globals_async()
        login = str(channel_login or "").strip().lower()
        if not login:
            return {"channel_id": "", "emotes": {}, "badges": {}}

        now = time.time()
        with self._lock:
            cached = self._channel_cache.get(login)
            if cached and not force and (now - cached.get("ts", 0)) < 600:
                return cached

        ch_id = ""
        ch_badges: Dict[Tuple[str, str], Dict[str, str]] = {}
        ch_emotes: Dict[str, Dict[str, str]] = {}

        # 1) Twitch GQL: channel_id + channel badges + subscriber emotes
        try:
            q = {
                "query": """
                query ChannelAssets($login: String!) {
                  user(login: $login) {
                    id
                    broadcastBadges { setID version image1x: imageURL(size: NORMAL) title }
                    subscriptionProducts {
                      emotes { id token }
                    }
                  }
                }
                """,
                "variables": {"login": login},
            }
            r = self._http.post(
                TWITCH_GQL_URL, json=q, headers={"Client-ID": TWITCH_GQL_CLIENT_ID}, timeout=8
            )
            if r.status_code == 200:
                u = ((r.json().get("data") or {}).get("user")) or {}
                ch_id = str(u.get("id") or "")
                for b in (u.get("broadcastBadges") or []):
                    sid, ver, url = str(b.get("setID") or ""), str(b.get("version") or ""), str(b.get("image1x") or "")
                    if sid and ver and url:
                        ch_badges[(sid, ver)] = {"url": url, "title": str(b.get("title") or sid)}
                for prod in (u.get("subscriptionProducts") or []):
                    for em in ((prod or {}).get("emotes") or []):
                        tok, eid = str(em.get("token") or ""), str(em.get("id") or "")
                        if tok and eid:
                            ch_emotes[tok] = {
                                "name": tok,
                                "url": f"https://static-cdn.jtvnw.net/emoticons/v2/{eid}/default/dark/1.0",
                                "source": "Twitch",
                            }
        except Exception:
            pass

        if ch_id:
            # 2) 7TV Channel Emotes
            try:
                r = self._http.get(f"https://7tv.io/v3/users/twitch/{ch_id}", timeout=6)
                if r.status_code == 200:
                    eset = r.json().get("emote_set") or {}
                    for em in (eset.get("emotes") or []):
                        name = str(em.get("name") or "")
                        url = _extract_7tv_url(em)
                        if name and url:
                            ch_emotes[name] = {"name": name, "url": url, "source": "7TV"}
            except Exception:
                pass

            # 3) BTTV Channel + Shared
            try:
                r = self._http.get(f"https://api.betterttv.net/3/cached/users/twitch/{ch_id}", timeout=6)
                if r.status_code == 200:
                    j = r.json() or {}
                    for em in (j.get("channelEmotes") or []) + (j.get("sharedEmotes") or []):
                        code, eid = str(em.get("code") or ""), str(em.get("id") or "")
                        if code and eid:
                            ch_emotes[code] = {
                                "name": code,
                                "url": f"https://cdn.betterttv.net/emote/{eid}/1x",
                                "source": "BTTV",
                            }
            except Exception:
                pass

            # 4) FFZ Channel
            try:
                r = self._http.get(f"https://api.frankerfacez.com/v1/room/id/{ch_id}", timeout=6)
                if r.status_code == 200:
                    sets = r.json().get("sets") or {}
                    for sdata in sets.values():
                        for em in (sdata.get("emoticons") or []):
                            name = str(em.get("name") or "")
                            urls = em.get("urls") or {}
                            u = str(urls.get("1") or urls.get("2") or urls.get("4") or "")
                            if name and u:
                                if u.startswith("//"):
                                    u = "https:" + u
                                ch_emotes[name] = {"name": name, "url": u, "source": "FFZ"}
            except Exception:
                pass

        entry = {"channel_id": ch_id, "emotes": ch_emotes, "badges": ch_badges, "ts": now}
        with self._lock:
            if len(self._channel_cache) > 25:
                oldest = min(self._channel_cache.items(), key=lambda kv: kv[1].get("ts", 0))[0]
                self._channel_cache.pop(oldest, None)
            self._channel_cache[login] = entry
        return entry

    def get_badge_info(self, channel_login: str, set_id: str, version: str) -> Optional[Dict[str, str]]:
        login = str(channel_login or "").strip().lower()
        key = (str(set_id), str(version))
        fallback = (str(set_id), "1")
        with self._lock:
            ch = self._channel_cache.get(login)
            if ch:
                res = ch["badges"].get(key) or ch["badges"].get(fallback)
                if res:
                    return res
            return self.global_badges.get(key) or self.global_badges.get(fallback)

    def get_emote_map(self, channel_login: str, include_third_party: bool = True) -> Dict[str, Dict[str, str]]:
        login = str(channel_login or "").strip().lower()
        with self._lock:
            out = dict(self.global_emotes)
            ch = self._channel_cache.get(login)
            if ch:
                out.update(ch["emotes"])
        if not include_third_party:
            return {k: v for k, v in out.items() if v.get("source") == "Twitch"}
        return out

    def get_picker_payload(self, channel_login: str) -> Dict[str, Any]:
        ch = self.load_channel(channel_login)
        with self._lock:
            globs = list(self.global_emotes.values())
        ch_list = list((ch.get("emotes") or {}).values())
        ch_list.sort(key=lambda x: (x.get("source", ""), x.get("name", "").lower()))
        globs.sort(key=lambda x: (0 if x.get("source") == "Twitch" else 1, x.get("name", "").lower()))
        return {
            "ok": True,
            "channel": str(channel_login or "").strip().lower(),
            "channel_emotes": ch_list[:220],
            "global_emotes": globs[:180],
            "emojis": UNICODE_EMOJIS,
        }


class _ChannelIRCSession:
    """Singola connessione IRC resiliente (WSS :443 / TLS :6697) verso un canale Twitch."""

    def __init__(self, channel: str, catalog: TwitchEmoteCatalog) -> None:
        self.channel = channel.strip().lower()
        self.catalog = catalog
        self._lock = threading.Lock()
        self._running = False
        self._connected = False
        self._authenticated = False
        self._username = ""
        self._adapter: Any = None
        self._raw_sock: Any = None
        self._thread: Optional[threading.Thread] = None
        self._messages: List[Dict[str, Any]] = []
        self._subscribers: List["queue.Queue[Dict[str, Any]]"] = []
        self.last_activity = time.time()

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._run, daemon=True, name=f"scena_irc_{self.channel}")
            self._thread.start()
        threading.Thread(target=self.catalog.load_channel, args=(self.channel,), daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._connected = False
            ad = self._adapter
            rs = self._raw_sock
            self._adapter = None
            self._raw_sock = None
        for s in (ad, rs):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass

    def add_subscriber(self) -> "queue.Queue[Dict[str, Any]]":
        q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=128)
        with self._lock:
            self._subscribers.append(q)
            self.last_activity = time.time()
        return q

    def remove_subscriber(self, q: "queue.Queue[Dict[str, Any]]") -> None:
        with self._lock:
            try:
                self._subscribers.remove(q)
            except ValueError:
                pass

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def get_history(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._messages)

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "channel": self.channel,
                "connected": self._connected,
                "authenticated": self._authenticated,
                "username": self._username,
            }

    def _broadcast(self, event_type: str, payload: Dict[str, Any]) -> None:
        frame = {"type": event_type, "data": payload}
        with self._lock:
            if event_type == "message":
                self._messages.append(payload)
                if len(self._messages) > 150:
                    self._messages = self._messages[-120:]
            dead: List[queue.Queue] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(frame)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                try:
                    self._subscribers.remove(q)
                except ValueError:
                    pass

    def _build_segments(self, text: str, irc_emotes_tag: str) -> List[Dict[str, Any]]:
        cfg = load_local_config()
        use_3p = bool(cfg.get("twitch_chat_enable_third_party_emotes", True))
        # 1) Posizioni emote native Twitch dal tag IRC `emotes=25:0-4,12-16/425618:6-8`
        native_spans: List[Tuple[int, int, str]] = []
        if irc_emotes_tag:
            for item in irc_emotes_tag.split("/"):
                if ":" not in item:
                    continue
                eid, spans = item.split(":", 1)
                for sp in spans.split(","):
                    if "-" not in sp:
                        continue
                    try:
                        s_i, e_i = sp.split("-", 1)
                        native_spans.append((int(s_i), int(e_i), eid))
                    except ValueError:
                        continue
        native_spans.sort(key=lambda x: x[0])

        emote_map = self.catalog.get_emote_map(self.channel, include_third_party=use_3p)
        segments: List[Dict[str, Any]] = []

        def _append_plain_with_3p(chunk: str) -> None:
            if not chunk:
                return
            for tok in re.split(r"(\s+)", chunk):
                if not tok:
                    continue
                if tok.isspace():
                    segments.append({"type": "text", "text": tok})
                else:
                    info = emote_map.get(tok)
                    if info:
                        segments.append({
                            "type": "emote",
                            "text": tok,
                            "url": info["url"],
                            "source": info.get("source", "7TV"),
                        })
                    else:
                        segments.append({"type": "text", "text": tok})

        cursor = 0
        for start_i, end_i, eid in native_spans:
            if start_i < cursor or end_i >= len(text):
                continue
            if start_i > cursor:
                _append_plain_with_3p(text[cursor:start_i])
            tok = text[start_i : end_i + 1]
            segments.append({
                "type": "emote",
                "text": tok,
                "url": f"https://static-cdn.jtvnw.net/emoticons/v2/{eid}/default/dark/1.0",
                "source": "Twitch",
            })
            cursor = end_i + 1
        if cursor < len(text):
            _append_plain_with_3p(text[cursor:])
        return segments

    def _parse_badges(self, badges_tag: str) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        if not badges_tag:
            return out
        for pair in badges_tag.split(","):
            if "/" not in pair:
                continue
            sid, ver = pair.split("/", 1)
            info = self.catalog.get_badge_info(self.channel, sid, ver)
            if info and info.get("url"):
                out.append({"id": sid, "version": ver, "url": info["url"], "title": info.get("title") or sid})
        return out

    def _handle_line(self, line: str) -> None:
        if line.startswith("PING"):
            ad = self._adapter
            if ad is not None:
                try:
                    ad.sendall(line.replace("PING", "PONG", 1).encode("utf-8") + b"\r\n")
                except Exception:
                    pass
            return

        tags: Dict[str, str] = {}
        rest = line
        if rest.startswith("@"):
            parts = rest.split(" ", 1)
            if len(parts) < 2:
                return
            tags = _parse_irc_tags(parts[0][1:])
            rest = parts[1]

        if " PRIVMSG #" in rest:
            prefix, after = rest.split(" PRIVMSG #", 1)
            if " :" not in after:
                return
            msg_ch, text = after.split(" :", 1)
            if msg_ch.strip().lower() != self.channel:
                return
            is_action = False
            if text.startswith("\x01ACTION ") and text.endswith("\x01"):
                text = text[8:-1]
                is_action = True
            login = prefix.lstrip(":").split("!", 1)[0].strip().lower()
            display = tags.get("display-name") or login or "Utente"
            color = tags.get("color") or ""
            msg = {
                "id": tags.get("id") or uuid.uuid4().hex[:12],
                "user": display,
                "login": login,
                "color": color,
                "text": text,
                "segments": self._build_segments(text, tags.get("emotes", "")),
                "badges": self._parse_badges(tags.get("badges", "")),
                "is_action": is_action,
                "is_first_msg": tags.get("first-msg") == "1",
                "is_mod": tags.get("mod") == "1",
                "is_sub": tags.get("subscriber") == "1",
                "reply_to_user": tags.get("reply-parent-display-name") or "",
                "reply_to_text": tags.get("reply-parent-msg-body") or "",
                "ts": time.time(),
                "is_system": False,
            }
            self._broadcast("message", msg)
            return

        if " USERNOTICE #" in rest:
            sys_msg = tags.get("system-msg") or ""
            after = rest.split(" USERNOTICE #", 1)[1]
            user_txt = after.split(" :", 1)[1] if " :" in after else ""
            combined = f"{sys_msg}{(' — ' + user_txt) if user_txt else ''}".strip()
            if combined:
                self._broadcast("message", {
                    "id": tags.get("id") or uuid.uuid4().hex[:12],
                    "user": tags.get("display-name") or "Twitch",
                    "login": tags.get("login") or "system",
                    "color": "#9575cd",
                    "text": combined,
                    "segments": self._build_segments(combined, tags.get("emotes", "")),
                    "badges": self._parse_badges(tags.get("badges", "")),
                    "is_action": False,
                    "is_first_msg": False,
                    "is_mod": False,
                    "is_sub": True,
                    "ts": time.time(),
                    "is_system": True,
                })
            return

        if " NOTICE #" in rest:
            after = rest.split(" NOTICE #", 1)[1]
            notice_txt = after.split(" :", 1)[1] if " :" in after else ""
            if notice_txt:
                self._broadcast("message", {
                    "id": uuid.uuid4().hex[:12],
                    "user": "Twitch",
                    "login": "twitch",
                    "color": "#ff9800",
                    "text": notice_txt,
                    "segments": [{"type": "text", "text": notice_txt}],
                    "badges": [],
                    "is_action": False,
                    "is_first_msg": False,
                    "is_mod": False,
                    "is_sub": False,
                    "ts": time.time(),
                    "is_system": True,
                })

    def send_message(self, text: str) -> Dict[str, Any]:
        clean = re.sub(r"[\r\n]+", " ", str(text or "")).strip()[:500]
        if not clean:
            raise ValueError("Messaggio vuoto.")

        cfg = load_local_config()
        tok = str(cfg.get("twitch_oauth_token") or "").strip()
        user = str(cfg.get("twitch_username") or "").strip().lower()
        display = str(cfg.get("twitch_display_name") or user or "Tu").strip()
        if not tok or not user:
            raise PermissionError("Effettua prima l'accesso con il tuo account Twitch per scrivere in chat.")

        with self._lock:
            ad = self._adapter
            is_auth = self._authenticated
        if not is_auth or ad is None:
            # Riconnetti con le credenziali autenticate
            self.stop()
            self.start()
            deadline = time.time() + 5.0
            while time.time() < deadline:
                with self._lock:
                    if self._connected and self._authenticated and self._adapter is not None:
                        ad = self._adapter
                        break
                time.sleep(0.15)
        if ad is None:
            raise RuntimeError("Connessione IRC chat Twitch non ancora pronta. Riprova tra un secondo.")

        ad.sendall(f"PRIVMSG #{self.channel} :{clean}\r\n".encode("utf-8"))
        # Echo immediato locale
        msg = {
            "id": uuid.uuid4().hex[:12],
            "user": display,
            "login": user,
            "color": "#9575cd",
            "text": clean,
            "segments": self._build_segments(clean, ""),
            "badges": [],
            "is_action": False,
            "is_first_msg": False,
            "is_mod": False,
            "is_sub": False,
            "ts": time.time(),
            "is_system": False,
            "is_self": True,
        }
        self._broadcast("message", msg)
        return msg

    def _run(self) -> None:
        from twixy_ui.irc_chat import _race_open_irc_socket, _ws_recv_frame, _ws_send_frame  # type: ignore

        failures = 0
        while self._running:
            raw_sock = None
            adapter = None
            try:
                raw_sock, adapter, is_wss = _race_open_irc_socket(timeout=8.0)
                if not self._running:
                    break
                raw_sock.settimeout(1.0)
                cfg = load_local_config()
                tok = str(cfg.get("twitch_oauth_token") or "").strip()
                user = str(cfg.get("twitch_username") or "").strip().lower()
                is_auth = bool(tok and user)
                nick = user if is_auth else f"justinfan{random.randint(10000, 99999)}"

                adapter.sendall(b"CAP REQ :twitch.tv/tags twitch.tv/commands twitch.tv/membership\r\n")
                if is_auth:
                    clean_tok = tok.replace("oauth:", "")
                    adapter.sendall(f"PASS oauth:{clean_tok}\r\n".encode("utf-8"))
                adapter.sendall(f"NICK {nick}\r\n".encode("utf-8"))
                adapter.sendall(f"JOIN #{self.channel}\r\n".encode("utf-8"))

                with self._lock:
                    self._raw_sock = raw_sock
                    self._adapter = adapter
                    self._connected = True
                    self._authenticated = is_auth
                    self._username = nick

                failures = 0
                self._broadcast("status", self.get_status())
                self._broadcast("message", {
                    "id": uuid.uuid4().hex[:12],
                    "user": "SCENA",
                    "login": "scena",
                    "color": "#4caf50",
                    "text": f"Connesso alla chat live di #{self.channel}" + (" (sola lettura — accedi con Twitch per scrivere)" if not is_auth else ""),
                    "segments": [{"type": "text", "text": f"Connesso alla chat live di #{self.channel}" + (" (sola lettura — accedi con Twitch per scrivere)" if not is_auth else "")}],
                    "badges": [],
                    "is_action": False,
                    "is_first_msg": False,
                    "is_mod": False,
                    "is_sub": False,
                    "ts": time.time(),
                    "is_system": True,
                })

                buf = ""
                while self._running:
                    try:
                        if is_wss:
                            op, payload = _ws_recv_frame(raw_sock)
                            if op == 0x8:
                                break
                            if op == 0x9:
                                _ws_send_frame(raw_sock, 0xA, payload)
                                continue
                            if op != 0x1:
                                continue
                            data = payload
                        else:
                            data = raw_sock.recv(4096)
                    except (socket.timeout, TimeoutError):
                        continue
                    if not data:
                        break
                    buf += data.decode("utf-8", errors="ignore")
                    while "\r\n" in buf:
                        line, buf = buf.split("\r\n", 1)
                        if line:
                            self._handle_line(line)
            except Exception:
                failures += 1
            finally:
                with self._lock:
                    self._connected = False
                    self._adapter = None
                    self._raw_sock = None
                for s in (adapter, raw_sock):
                    if s is not None:
                        try:
                            s.close()
                        except Exception:
                            pass
                if self._running:
                    self._broadcast("status", self.get_status())
                    time.sleep(min(6.0, 1.5 * max(1, failures)))


class TwitchChatManager:
    """Gestisce sessioni IRC per canale, emote picker e live extras (Hype Train, Sondaggi, Pronostici, Pin)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.catalog = TwitchEmoteCatalog()
        self.catalog.ensure_globals_async()
        self._sessions: Dict[str, _ChannelIRCSession] = {}
        self._http = requests.Session()
        self._http.headers.update({"User-Agent": "SCENA/2.0"})

    def get_or_start_session(self, channel: str) -> _ChannelIRCSession:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise ValueError("Canale Twitch mancante.")
        with self._lock:
            # Limita a max 3 sessioni IRC contemporanee per leggerezza
            if ch not in self._sessions and len(self._sessions) >= 3:
                idle = [k for k, v in self._sessions.items() if v.subscriber_count() == 0]
                target_rm = idle[0] if idle else min(self._sessions.items(), key=lambda kv: kv[1].last_activity)[0]
                old = self._sessions.pop(target_rm)
                old.stop()
            sess = self._sessions.get(ch)
            if sess is None:
                sess = _ChannelIRCSession(ch, self.catalog)
                self._sessions[ch] = sess
                sess.start()
            return sess

    def reconnect_all_for_auth_change(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        for s in sessions:
            s.stop()
            s.start()

    def send_message(self, channel: str, text: str) -> Dict[str, Any]:
        sess = self.get_or_start_session(channel)
        msg = sess.send_message(text)
        return {"ok": True, "message": msg}

    def get_emotes(self, channel: str) -> Dict[str, Any]:
        return self.catalog.get_picker_payload(channel)

    def get_live_extras(self, channel: str) -> Dict[str, Any]:
        """Recupera Hype Train / Treno del Tesoro / Golden Kappa, Messaggi Fissati, Sondaggi e Pronostici."""
        login = str(channel or "").strip().lower()
        if not login:
            return {"ok": True, "channel": "", "hype_train": None, "pinned_messages": [], "active_poll": None, "active_prediction": None}

        headers = {"Client-ID": TWITCH_GQL_CLIENT_ID, "Content-Type": "application/json"}
        now_t = time.time()

        hype_out: Optional[Dict[str, Any]] = None
        pins_out: List[Dict[str, Any]] = []
        poll_out: Optional[Dict[str, Any]] = None
        pred_out: Optional[Dict[str, Any]] = None

        # 1) Hype Train + Messaggi Fissati
        try:
            r1 = self._http.post(
                TWITCH_GQL_URL,
                json={"query": _HYPE_AND_PINS_GQL, "variables": {"login": login}},
                headers=headers,
                timeout=8,
            )
            if r1.status_code == 200:
                ch = ((r1.json().get("data") or {}).get("channel")) or {}
                ex = (ch.get("hypeTrain") or {}).get("execution")
                if isinstance(ex, dict) and ex.get("id"):
                    prog = ex.get("progress") or {}
                    rem_s = int(prog.get("remainingSeconds") or 0)
                    exp_ts = _parse_iso_ts(ex.get("expiresAt"))
                    if rem_s <= 0 and exp_ts > now_t:
                        rem_s = int(round(exp_ts - now_t))
                    if rem_s > 0:
                        lvl_obj = prog.get("level") or {}
                        lvl = max(1, int(lvl_obj.get("value") or 1))
                        goal = max(1, int(prog.get("goal") or lvl_obj.get("goal") or 1))
                        cur_prog = max(0, int(prog.get("progression") or 0))
                        pct = min(100, int(round((cur_prog / float(goal)) * 100)))
                        kind = "treasure" if ex.get("isTreasureTrain") else ("golden" if ex.get("isGoldenKappaTrain") else "normal")
                        conds = ex.get("conductors") or []
                        top_c = conds[0] if conds else None
                        cond_obj = None
                        if isinstance(top_c, dict) and isinstance(top_c.get("user"), dict):
                            u = top_c["user"]
                            cond_obj = {
                                "name": str(u.get("displayName") or u.get("login") or ""),
                                "avatar_url": str(u.get("profileImageURL") or ""),
                                "source": str(top_c.get("source") or ""),
                            }
                        rewards = [
                            f"https://static-cdn.jtvnw.net/emoticons/v2/{rw['id']}/default/dark/1.0"
                            for rw in (lvl_obj.get("rewards") or [])
                            if isinstance(rw, dict) and rw.get("id") and str(rw.get("type") or "").upper() == "EMOTE"
                        ][:4]
                        ath = ((ex.get("allTimeHigh") or {}).get("level") or {}).get("value") or 0
                        hype_out = {
                            "id": str(ex["id"]),
                            "kind": kind,
                            "level": lvl,
                            "progression": cur_prog,
                            "goal": goal,
                            "total": int(prog.get("total") or 0),
                            "pct": pct,
                            "remaining_seconds": rem_s,
                            "expires_at": ex.get("expiresAt"),
                            "all_time_high_level": int(ath),
                            "conductor": cond_obj,
                            "reward_emote_urls": rewards,
                        }

                for ed in ((ch.get("pinnedChatMessages") or {}).get("edges")) or []:
                    nd = (ed or {}).get("node")
                    if not isinstance(nd, dict) or not nd.get("id"):
                        continue
                    ends_ts = _parse_iso_ts(nd.get("endsAt"))
                    if ends_ts > 0 and ends_ts <= now_t:
                        continue
                    pm = nd.get("pinnedMessage") or {}
                    content = pm.get("content") or {}
                    frags_raw = content.get("fragments") or []
                    text = str(content.get("text") or "").strip() or "".join(str((f or {}).get("text") or "") for f in frags_raw).strip()
                    if not text:
                        continue
                    sender = pm.get("sender") or {}
                    pby = nd.get("pinnedBy") or {}
                    frags = []
                    for fr in frags_raw:
                        if not isinstance(fr, dict):
                            continue
                        fc = fr.get("content") or {}
                        em_id = str(fc.get("id") or "") if isinstance(fc, dict) and fc.get("__typename") == "Emote" else ""
                        frags.append({
                            "text": str(fr.get("text") or ""),
                            "emote_url": f"https://static-cdn.jtvnw.net/emoticons/v2/{em_id}/default/dark/1.0" if em_id else "",
                        })
                    pins_out.append({
                        "id": str(nd["id"]),
                        "type": str(nd.get("type") or "MOD"),
                        "sender_name": str(sender.get("displayName") or sender.get("login") or "Utente"),
                        "sender_color": str(sender.get("chatColor") or ""),
                        "pinned_by": str(pby.get("displayName") or pby.get("login") or ""),
                        "text": text,
                        "fragments": frags,
                    })
        except Exception:
            pass

        # 2) Sondaggi + Pronostici (Bet)
        try:
            r2 = self._http.post(
                TWITCH_GQL_URL,
                json={"query": _POLLS_AND_PREDS_GQL, "variables": {"login": login}},
                headers=headers,
                timeout=8,
            )
            if r2.status_code == 200:
                ch2 = (((r2.json().get("data") or {}).get("user") or {}).get("channel")) or {}
                cand_poll = ch2.get("activePoll")
                if not isinstance(cand_poll, dict) or not cand_poll.get("id"):
                    p_edges = ((ch2.get("polls") or {}).get("edges")) or []
                    if p_edges and isinstance(p_edges[0], dict):
                        cand_poll = p_edges[0].get("node")
                if isinstance(cand_poll, dict) and cand_poll.get("id"):
                    st_p = str(cand_poll.get("status") or "")
                    end_ts = _parse_iso_ts(cand_poll.get("endedAt"))
                    if st_p == "ACTIVE" or (st_p == "COMPLETED" and (end_ts <= 0 or (now_t - end_ts) <= 60.0)):
                        total_v = int(cand_poll.get("totalVoters") or 0)
                        choices = []
                        for c in (cand_poll.get("choices") or []):
                            if not isinstance(c, dict):
                                continue
                            cv = int(c.get("totalVoters") or 0)
                            choices.append({
                                "id": str(c.get("id") or ""),
                                "title": str(c.get("title") or ""),
                                "votes": cv,
                                "pct": int(round((cv / float(total_v)) * 100)) if total_v > 0 else 0,
                            })
                        poll_out = {
                            "id": str(cand_poll["id"]),
                            "title": str(cand_poll.get("title") or ""),
                            "status": st_p,
                            "total_voters": total_v,
                            "remaining_seconds": max(0, int((cand_poll.get("remainingDurationMilliseconds") or 0) // 1000)),
                            "choices": choices,
                        }

                cand_pred = None
                act_preds = ch2.get("activePredictionEvents") or []
                if isinstance(act_preds, list) and act_preds and isinstance(act_preds[0], dict):
                    cand_pred = act_preds[0]
                else:
                    r_edges = ((ch2.get("resolvedPredictionEvents") or {}).get("edges")) or []
                    if r_edges and isinstance(r_edges[0], dict):
                        node = r_edges[0].get("node") or {}
                        end_ts = _parse_iso_ts(node.get("endedAt"))
                        if node.get("id") and end_ts > 0 and (now_t - end_ts) <= 60.0:
                            cand_pred = node
                if isinstance(cand_pred, dict) and cand_pred.get("id"):
                    raw_outcomes = [o for o in (cand_pred.get("outcomes") or []) if isinstance(o, dict)]
                    tot_pts = sum(int(o.get("totalPoints") or 0) for o in raw_outcomes)
                    outcomes = []
                    for o in raw_outcomes:
                        pts = int(o.get("totalPoints") or 0)
                        outcomes.append({
                            "id": str(o.get("id") or ""),
                            "title": str(o.get("title") or ""),
                            "color": str(o.get("color") or "BLUE"),
                            "users": int(o.get("totalUsers") or 0),
                            "points": pts,
                            "pct": int(round((pts / float(tot_pts)) * 100)) if tot_pts > 0 else 0,
                        })
                    pred_out = {
                        "id": str(cand_pred["id"]),
                        "title": str(cand_pred.get("title") or ""),
                        "status": str(cand_pred.get("status") or ""),
                        "winning_outcome_id": str(((cand_pred.get("winningOutcome") or {}).get("id")) or ""),
                        "total_points": tot_pts,
                        "outcomes": outcomes,
                    }
        except Exception:
            pass

        return {
            "ok": True,
            "channel": login,
            "hype_train": hype_out,
            "pinned_messages": pins_out,
            "active_poll": poll_out,
            "active_prediction": pred_out,
        }

    def shutdown(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.stop()
