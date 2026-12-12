"""Motore YouTube nativo in Python puro (Innertube API) per SCENA Mobile / Android (Chaquopy) e fallback senza Electron.

Espone le stesse strutture dati di modules_src/youtube/youtube_service.js (Home/Tendenze, Ricerca,
Canali, Iscrizioni, Playlist, Cronologia, Stream HLS/MP4/Embed, Commenti, Auth Cookie & OAuth Device Flow).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from backend.config import DATA_DIR, load_local_config

SERVICE_VERSION = "2.0.0"
_YT_API_BASE = "https://www.youtube.com/youtubei/v1"
_YT_ORIGIN = "https://www.youtube.com"
_WEB_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_IOS_UA = "com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)"
_ANDROID_VR_UA = "com.google.android.apps.youtube.vr.oculus/1.60.19 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip"
_TV_UA = "Mozilla/5.0 (ChromiumStylePlatform) Cobalt/Version"
_TVHTML5_CLIENT_VERSION = "7.20250219.14.00"

# Credenziali OAuth2 YouTube TV (Device Flow standard)
_YT_TV_CLIENT_ID = "861556708454-d6dlm3lh05idd8njs1ikk2macasuutae.apps.googleusercontent.com"
_YT_TV_CLIENT_SECRET = "SboVhoG9s0rNafixCSGGKXAT"
_YT_OAUTH_SCOPE = "http://gdata.youtube.com https://www.googleapis.com/auth/youtube-paid-content"

_MANDATORY_SESSION_COOKIES = ("SID", "__Secure-1PSID", "__Secure-3PSID")
_MANDATORY_SAPISID_COOKIES = ("SAPISID", "__Secure-1PAPISID", "__Secure-3PAPISID")


def sanitize_youtube_diagnostic_text(raw: Any) -> str:
    """Rimuove qualsiasi token, cookie, hash SAPISID o email prima di salvare nei log diagnostici."""
    s = str(raw or "")
    if not s:
        return ""
    s = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", r"\1<REDACTED>", s)
    s = re.sub(r"(?i)(SAPISID(?:1P|3P)?HASH\s+)[0-9A-Za-z_]+", r"\1<REDACTED>", s)
    s = re.sub(r"(?i)\b(ya29\.[A-Za-z0-9._\-]+|1//[A-Za-z0-9._\-]+)", "<REDACTED_TOKEN>", s)
    s = re.sub(
        r"(?i)\b(SID|HSID|SSID|APISID|SAPISID|LOGIN_INFO|__Secure-[0-9A-Za-z_\-]+)\s*=\s*[^;\s\"']+",
        r"\1=<REDACTED>",
        s,
    )
    s = re.sub(r"(?i)(\"(?:access_token|refresh_token|cookie)\"\s*:\s*\")[^\"]+(\")", r"\1<REDACTED>\2", s)
    s = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<EMAIL_REDACTED>", s)
    return s[:400]


def validate_youtube_cookie_string(raw_input: str) -> Tuple[bool, str, str, str]:
    """Estrae e valida i cookie obbligatori di sessione (SID o __Secure-1PSID/3PSID) + SAPISID."""
    s = str(raw_input or "").strip()
    if not s:
        return (False, "", "EMPTY_COOKIE", "Inserisci l'header Cookie copiato da youtube.com.")

    if s.startswith("{") and s.endswith("}"):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict) and isinstance(parsed.get("cookie"), str):
                s = parsed["cookie"].strip()
        except Exception:
            pass

    if (
        re.match(r"^curl\s", s, re.I)
        or re.search(r"\b-H\s+['\"^]*cookie:", s, re.I)
        or re.search(r"\b(?:-b|--cookie)\s", s, re.I)
        or re.search(r'"cookie"\s*:\s*"', s, re.I)
    ):
        cleaned_cmd = re.sub(r"\^\r?\n", " ", s)
        cleaned_cmd = re.sub(r"\^([&\"<>|^%])", r"\1", cleaned_cmd)
        for rx in (
            r"(?:-b|--cookie)\s+['\"]([^'\"]+)['\"]",
            r"-H\s+['\"]cookie:\s*([^'\"]+)['\"]",
            r'"cookie"\s*:\s*"([^"]+)"',
            r"cookie:\s*([^\r\n]+)",
        ):
            m_cmd = re.search(rx, cleaned_cmd, re.I)
            if m_cmd and m_cmd.group(1):
                s = m_cmd.group(1).strip()
                break

    s = re.sub(r"^cookie\s*:\s*", "", s, flags=re.I).strip().strip("'\"")
    s = re.sub(r"[\r\n]+", " ", s).strip()

    if not _extract_cookie_value(s, "SAPISID"):
        alias_val = _extract_cookie_value(s, "__Secure-3PAPISID") or _extract_cookie_value(s, "__Secure-1PAPISID")
        if alias_val:
            s = f"{s}; SAPISID={alias_val}"

    has_session_sid = any(bool(_extract_cookie_value(s, k)) for k in _MANDATORY_SESSION_COOKIES)
    if not has_session_sid:
        return (
            False,
            "",
            "MISSING_SID",
            "Cookie incompleto: manca SID (o __Secure-1PSID / __Secure-3PSID). Copia l'header Cookie dalla scheda Rete (F12), non da document.cookie.",
        )
    has_sapisid = any(bool(_extract_cookie_value(s, k)) for k in _MANDATORY_SAPISID_COOKIES)
    if not has_sapisid:
        return (
            False,
            "",
            "MISSING_SAPISID",
            "Cookie incompleto: manca SAPISID (o __Secure-1PAPISID / __Secure-3PAPISID) necessario per l'autenticazione Innertube.",
        )
    return (True, s, "OK", "Formato cookie completo.")

DEFAULT_YT_SETTINGS: Dict[str, Any] = {
    "region": "IT",
    "lang": "it",
    "defaultQuality": "1080p",
    "autoplay": True,
    "rememberHistory": True,
    "hideShorts": False,
    "hideLive": False,
    "hidePosts": False,
    "useEmbedFallback": True,
}

REGION_PROFILES: Dict[str, Dict[str, Any]] = {
    "IT": {
        "lang": "it",
        "shortsQuery": "shorts italia",
        "liveQuery": "diretta live italia",
        "trendingQueries": ["tendenze italia oggi", "video popolari italia"],
    },
    "US": {
        "lang": "en",
        "shortsQuery": "shorts trending",
        "liveQuery": "live stream now",
        "trendingQueries": ["trending today", "popular videos"],
    },
    "GB": {
        "lang": "en",
        "shortsQuery": "shorts uk",
        "liveQuery": "live stream uk",
        "trendingQueries": ["trending uk", "popular uk"],
    },
    "DE": {
        "lang": "de",
        "shortsQuery": "shorts deutsch",
        "liveQuery": "livestream deutsch",
        "trendingQueries": ["trends deutschland", "beliebte videos deutschland"],
    },
    "FR": {
        "lang": "fr",
        "shortsQuery": "shorts france",
        "liveQuery": "en direct france",
        "trendingQueries": ["tendances france", "vidÃ©os populaires france"],
    },
    "ES": {
        "lang": "es",
        "shortsQuery": "shorts espaÃ±a",
        "liveQuery": "en directo espaÃ±a",
        "trendingQueries": ["tendencias espaÃ±a", "videos populares espaÃ±a"],
    },
    "JP": {
        "lang": "ja",
        "shortsQuery": "shorts æ—¥æœ¬",
        "liveQuery": "ãƒ©ã‚¤ãƒ–é…ä¿¡ æ—¥æœ¬",
        "trendingQueries": ["æ€¥ä¸Šæ˜‡ æ—¥æœ¬", "äººæ°—å‹•ç”» æ—¥æœ¬"],
    },
}

HOME_DISCOVERY_POOLS: Dict[str, List[List[str]]] = {
    "IT": [
        ["documentari italia", "tecnologia recensioni italia"],
        ["gaming gameplay italia", "scienza curiositÃ  italia"],
        ["cinema serie tv recensioni italia", "podcast interviste italia"],
        ["sport calcio highlights italia", "motori auto italia"],
        ["musica nuova italia", "intrattenimento comedy italia"],
        ["informatica programmazione ai italia", "viaggi vlog cucina italia"],
        ["storia geopolitica italia", "esports tornei italia"],
        ["anime manga recensioni italia", "misteri crime italia"],
    ],
    "US": [
        ["science documentary", "tech reviews"],
        ["gaming highlights", "movie video essay"],
        ["interesting podcasts", "space astronomy"],
        ["sports highlights", "new music videos"],
        ["coding programming ai", "travel food vlog"],
        ["history documentary", "comedy sketches"],
    ],
    "GB": [
        ["science documentary uk", "tech reviews uk"],
        ["gaming uk", "football highlights uk"],
        ["cinema video essay", "interesting podcasts uk"],
    ],
    "DE": [
        ["dokumentation deutsch", "technik tests deutsch"],
        ["gaming deutsch", "wissenschaft deutsch"],
        ["podcast deutsch", "kino kritik deutsch"],
    ],
    "FR": [
        ["documentaire france", "tech tests france"],
        ["gaming france", "science vulgarisation france"],
        ["podcast france", "cinÃ©ma critique france"],
    ],
    "ES": [
        ["documentales espaÃ±ol", "tecnologÃ­a reviews espaÃ±ol"],
        ["gaming espaÃ±ol", "ciencia curiosidades espaÃ±ol"],
        ["podcast espaÃ±ol", "cine reseÃ±as espaÃ±ol"],
    ],
    "JP": [
        ["ç§‘å­¦ ãƒ‰ã‚­ãƒ¥ãƒ¡ãƒ³ã‚¿ãƒªãƒ¼", "ã‚¬ã‚¸ã‚§ãƒƒãƒˆ ãƒ¬ãƒ“ãƒ¥ãƒ¼"],
        ["ã‚²ãƒ¼ãƒ å®Ÿæ³ äººæ°—", "éŸ³æ¥½ æœ€æ–°"],
    ],
}


def _clean_text(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        if isinstance(raw.get("simpleText"), str):
            return raw["simpleText"].strip()
        if isinstance(raw.get("content"), str):
            return raw["content"].strip()
        runs = raw.get("runs")
        if isinstance(runs, list):
            return "".join(str(r.get("text") or "") for r in runs if isinstance(r, dict)).strip()
    return str(raw).strip()


def _pick_thumb(node: Any, video_id: str = "") -> str:
    thumbs: List[Any] = []
    if isinstance(node, dict):
        if isinstance(node.get("thumbnails"), list):
            thumbs = node["thumbnails"]
        elif isinstance(node.get("thumbnail"), dict) and isinstance(node["thumbnail"].get("thumbnails"), list):
            thumbs = node["thumbnail"]["thumbnails"]
        elif isinstance(node.get("image"), dict) and isinstance(node["image"].get("sources"), list):
            thumbs = node["image"]["sources"]
    elif isinstance(node, list):
        thumbs = node
    best = ""
    best_w = -1
    for t in thumbs:
        if not isinstance(t, dict):
            continue
        url = str(t.get("url") or "").strip()
        if not url:
            continue
        if url.startswith("//"):
            url = "https:" + url
        w = int(t.get("width") or 0)
        if w >= best_w:
            best_w = w
            best = url
    if best:
        return best
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg" if video_id else ""


def _parse_duration_sec(text: str) -> int:
    s = str(text or "").strip()
    if not s or ":" not in s:
        return 0
    parts = [p for p in s.split(":") if p.isdigit()]
    if not parts:
        return 0
    total = 0
    for p in parts:
        total = total * 60 + int(p)
    return total


def _format_duration(sec: int) -> str:
    sec = max(0, int(sec or 0))
    if sec <= 0:
        return ""
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _extract_cookie_value(cookie_str: str, name: str) -> str:
    m = re.search(rf"(?:^|;\s*){re.escape(name)}=([^;]+)", cookie_str or "")
    return m.group(1).strip() if m else ""


def _build_sapisidhash_headers(cookie_str: str, auth_user: str = "0") -> Dict[str, str]:
    if not cookie_str:
        return {}
    sapisid = _extract_cookie_value(cookie_str, "SAPISID") or _extract_cookie_value(cookie_str, "__Secure-3PAPISID")
    p1 = _extract_cookie_value(cookie_str, "__Secure-1PAPISID")
    p3 = _extract_cookie_value(cookie_str, "__Secure-3PAPISID")
    hdrs: Dict[str, str] = {
        "Cookie": cookie_str,
        "Origin": _YT_ORIGIN,
        "X-Origin": _YT_ORIGIN,
        "Referer": f"{_YT_ORIGIN}/",
        "X-Goog-AuthUser": str(auth_user or "0"),
    }
    if not sapisid and not p1 and not p3:
        return hdrs
    ts = str(int(time.time()))

    def _hash_part(scheme: str, val: str) -> str:
        if not val:
            return ""
        digest = hashlib.sha1(f"{ts} {val} {_YT_ORIGIN}".encode("utf-8")).hexdigest()
        return f"{scheme} {ts}_{digest}"

    parts = [p for p in (_hash_part("SAPISIDHASH", sapisid), _hash_part("SAPISID1PHASH", p1), _hash_part("SAPISID3PHASH", p3)) if p]
    if parts:
        hdrs["Authorization"] = " ".join(parts)
    return hdrs


def _walk_dicts(obj: Any):
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            yield cur
            for v in reversed(list(cur.values())):
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            for v in reversed(cur):
                if isinstance(v, (dict, list)):
                    stack.append(v)


def _extract_video_from_renderer(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    # 1) Standard videoRenderer / gridVideoRenderer / compactVideoRenderer / playlistVideoRenderer
    for key in ("videoRenderer", "gridVideoRenderer", "compactVideoRenderer", "playlistVideoRenderer", "reelItemRenderer"):
        vr = d.get(key)
        if not isinstance(vr, dict):
            continue
        vid = str(vr.get("videoId") or "").strip()
        if not re.match(r"^[A-Za-z0-9_-]{11}$", vid):
            continue
        title = _clean_text(vr.get("title") or vr.get("headline"))
        if not title:
            continue
        author = _clean_text(vr.get("ownerText") or vr.get("longBylineText") or vr.get("shortBylineText"))
        author_id = ""
        for by_key in ("ownerText", "longBylineText", "shortBylineText"):
            runs = (vr.get(by_key) or {}).get("runs") if isinstance(vr.get(by_key), dict) else None
            if isinstance(runs, list):
                for r in runs:
                    ep = (r.get("navigationEndpoint") or {}).get("browseEndpoint") if isinstance(r, dict) else None
                    if isinstance(ep, dict) and ep.get("browseId"):
                        author_id = str(ep["browseId"])
                        break
            if author_id:
                break
        dur_text = _clean_text(vr.get("lengthText"))
        dur_sec = _parse_duration_sec(dur_text)
        views_text = _clean_text(vr.get("shortViewCountText") or vr.get("viewCountText"))
        published_text = _clean_text(vr.get("publishedTimeText"))

        is_live = False
        badges = vr.get("badges") or []
        if isinstance(badges, list):
            for b in badges:
                txt = _clean_text(((b or {}).get("metadataBadgeRenderer") or {}).get("label")).lower()
                style = str(((b or {}).get("metadataBadgeRenderer") or {}).get("style") or "").upper()
                if "LIVE" in style or txt in ("live", "dal vivo"):
                    is_live = True
        for ov in (vr.get("thumbnailOverlays") or []):
            tso = (ov or {}).get("thumbnailOverlayTimeStatusRenderer")
            if isinstance(tso, dict):
                st = str(tso.get("style") or "").upper()
                if st == "LIVE":
                    is_live = True
                elif not dur_text and tso.get("text"):
                    dur_text = _clean_text(tso.get("text"))
                    dur_sec = _parse_duration_sec(dur_text)

        is_short = (key == "reelItemRenderer") or (
            isinstance((vr.get("navigationEndpoint") or {}).get("reelWatchEndpoint"), dict)
        )
        return {
            "source": "youtube",
            "id": vid,
            "title": title,
            "author": author,
            "author_id": author_id,
            "thumbnail_url": _pick_thumb(vr.get("thumbnail"), vid),
            "duration_sec": 0 if is_live else dur_sec,
            "duration_text": "LIVE" if is_live else dur_text,
            "views_text": views_text,
            "published_text": published_text,
            "is_live": is_live,
            "is_short": is_short,
        }

    # 2) Modern lockupViewModel / shortsLockupViewModel (YouTube 2025/2026 Home & Channel)
    lvm = d.get("lockupViewModel")
    if isinstance(lvm, dict) and lvm.get("contentType") != "LOCKUP_CONTENT_TYPE_PLAYLIST":
        tap_cmd = ((lvm.get("rendererContext") or {}).get("commandContext") or {}).get("onTap", {}).get("innertubeCommand") or {}
        raw_cid = str(lvm.get("contentId") or "").strip()
        vid = (
            (raw_cid if (raw_cid and not raw_cid.startswith(("PL", "UC"))) else "")
            or str((tap_cmd.get("watchEndpoint") or {}).get("videoId") or "").strip()
            or str((tap_cmd.get("reelWatchEndpoint") or {}).get("videoId") or "").strip()
        )
        if re.match(r"^[A-Za-z0-9_-]{6,20}$", vid):
            meta = (lvm.get("metadata") or {}).get("lockupMetadataViewModel") or {}
            title = _clean_text(meta.get("title"))
            if title:
                rows = (((meta.get("metadata") or {}).get("contentMetadataViewModel") or {}).get("metadataRows") or [])
                parts: List[str] = []
                for row in rows:
                    for part in (row.get("metadataParts") or []):
                        t = _clean_text(part.get("text"))
                        if t:
                            parts.append(t)
                author = parts[0] if len(parts) > 0 else ""
                views_text = parts[1] if len(parts) > 1 else ""
                published_text = parts[2] if len(parts) > 2 else ""
                author_id = ""
                try:
                    ep = (
                        (((meta.get("image") or {}).get("decoratedAvatarViewModel") or {}).get("rendererContext") or {})
                        .get("commandContext", {})
                        .get("onTap", {})
                        .get("innertubeCommand", {})
                        .get("browseEndpoint", {})
                    )
                    author_id = str(ep.get("browseId") or "")
                except Exception:
                    pass
                thumb_vm = (lvm.get("contentImage") or {}).get("thumbnailViewModel") or {}
                thumb_url = _pick_thumb(thumb_vm.get("image"), vid)
                dur_text = ""
                is_live = False
                badge_short = False
                for ov in (thumb_vm.get("overlays") or []):
                    for b in (((ov or {}).get("thumbnailBottomOverlayViewModel") or {}).get("badges") or []):
                        bvm = (b or {}).get("thumbnailBadgeViewModel") or {}
                        bt = _clean_text(bvm.get("text"))
                        bs = str(bvm.get("badgeStyle") or "").upper()
                        if re.match(r"^shorts?$", bt, re.I):
                            badge_short = True
                        if "LIVE" in bs or bt.upper() == "LIVE" or "DAL VIVO" in bt.upper():
                            is_live = True
                        elif bt and not dur_text:
                            dur_text = bt
                is_short = bool(
                    badge_short
                    or isinstance(tap_cmd.get("reelWatchEndpoint"), dict)
                    or "SHORT" in str(lvm.get("contentType") or "").upper()
                )
                return {
                    "source": "youtube",
                    "id": vid,
                    "title": title,
                    "author": author,
                    "author_id": author_id,
                    "thumbnail_url": thumb_url,
                    "duration_sec": 0 if (is_live or is_short) else _parse_duration_sec(dur_text),
                    "duration_text": "LIVE" if is_live else ("SHORT" if is_short else dur_text),
                    "views_text": views_text,
                    "published_text": published_text,
                    "is_live": is_live,
                    "is_short": is_short,
                }

    # 3) tileRenderer (formato YouTube TVHTML5 / OAuth FEwhat_to_watch & FEsubscriptions)
    tr = d.get("tileRenderer")
    if isinstance(tr, dict):
        on_sel = tr.get("onSelectCommand") or {}
        raw_tid = str(tr.get("contentId") or "").strip()
        vid = (
            str((on_sel.get("watchEndpoint") or {}).get("videoId") or "").strip()
            or str((on_sel.get("reelWatchEndpoint") or {}).get("videoId") or "").strip()
            or (raw_tid if re.match(r"^[A-Za-z0-9_-]{6,20}$", raw_tid) else "")
        )
        meta = (tr.get("metadata") or {}).get("tileMetadataRenderer") or {}
        title = _clean_text(meta.get("title"))
        if re.match(r"^[A-Za-z0-9_-]{6,20}$", vid) and title:
            parts: List[str] = []
            for ln in (meta.get("lines") or []):
                if not isinstance(ln, dict):
                    continue
                for item in ((ln.get("lineRenderer") or {}).get("items") or []):
                    if not isinstance(item, dict):
                        continue
                    txt = _clean_text((item.get("lineItemRenderer") or {}).get("text"))
                    if txt:
                        parts.append(txt)
            author = ""
            views_text = ""
            published_text = ""
            if parts and not re.search(r"visualizz|view|fa$|ago$", parts[0], re.I):
                author = parts[0]
            for p in parts:
                if re.search(r"visualizz|view|spettator|watching", p, re.I) and not views_text:
                    views_text = p
                elif re.search(r"fa$|ago$|giorn|settiman|mes|ann|or[ae]|minut|day|week|month|year|hour", p, re.I) and not published_text:
                    published_text = p
            hdr = (tr.get("header") or {}).get("tileHeaderRenderer") or {}
            dur_text = ""
            badge_short = False
            for ov in (hdr.get("thumbnailOverlays") or []):
                ts = (ov or {}).get("thumbnailOverlayTimeStatusRenderer")
                if not isinstance(ts, dict):
                    continue
                if str(ts.get("style") or "").upper() == "SHORTS":
                    badge_short = True
                dt = _clean_text(ts.get("text"))
                if dt:
                    dur_text = dt
                    if re.match(r"^shorts?$", dt, re.I):
                        badge_short = True
                    break
            is_live = bool(re.search(r"dal vivo|live", dur_text, re.I))
            is_short = bool(badge_short or isinstance(on_sel.get("reelWatchEndpoint"), dict))
            return {
                "source": "youtube",
                "id": vid,
                "title": title,
                "author": author,
                "author_id": "",
                "thumbnail_url": _pick_thumb(hdr.get("thumbnail"), vid),
                "duration_sec": 0 if (is_live or is_short) else _parse_duration_sec(dur_text),
                "duration_text": "LIVE" if is_live else ("SHORT" if is_short else dur_text),
                "views_text": views_text,
                "published_text": published_text,
                "is_live": is_live,
                "is_short": is_short,
            }

    slvm = d.get("shortsLockupViewModel")
    if isinstance(slvm, dict):
        on_tap = ((slvm.get("onTap") or {}).get("innertubeCommand") or {}).get("reelWatchEndpoint") or {}
        vid = str(on_tap.get("videoId") or "").strip()
        if re.match(r"^[A-Za-z0-9_-]{11}$", vid):
            ov = slvm.get("overlayMetadata") or {}
            title = _clean_text(ov.get("primaryText")) or str(slvm.get("accessibilityText") or "").strip()
            views_text = _clean_text(ov.get("secondaryText"))
            if title:
                return {
                    "source": "youtube",
                    "id": vid,
                    "title": title,
                    "author": "",
                    "author_id": "",
                    "thumbnail_url": _pick_thumb(slvm.get("thumbnail"), vid),
                    "duration_sec": 0,
                    "duration_text": "Shorts",
                    "views_text": views_text,
                    "published_text": "",
                    "is_live": False,
                    "is_short": True,
                }
    return None


def _extract_channel_from_renderer(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    cr = d.get("channelRenderer") or d.get("gridChannelRenderer")
    if not isinstance(cr, dict):
        return None
    cid = str(cr.get("channelId") or "").strip()
    if not cid:
        return None
    name = _clean_text(cr.get("title"))
    if not name:
        return None
    return {
        "id": cid,
        "name": name,
        "handle": _clean_text(cr.get("subscriberCountText")) if str(_clean_text(cr.get("subscriberCountText"))).startswith("@") else "",
        "avatar_url": _pick_thumb(cr.get("thumbnail")),
        "subscribers_text": _clean_text(cr.get("videoCountText") or cr.get("subscriberCountText")),
        "description": _clean_text(cr.get("descriptionSnippet")),
    }


def _extract_videos_and_continuation(payload: Any) -> Tuple[List[Dict[str, Any]], str]:
    seen = set()
    videos: List[Dict[str, Any]] = []
    continuation = ""
    for d in _walk_dicts(payload):
        if not continuation:
            cir = d.get("continuationItemRenderer")
            if isinstance(cir, dict):
                tok = ((cir.get("continuationEndpoint") or {}).get("continuationCommand") or {}).get("token")
                if tok:
                    continuation = str(tok)
            if not continuation:
                cont = d.get("continuationCommand")
                if isinstance(cont, dict) and cont.get("token"):
                    continuation = str(cont["token"])
            if not continuation:
                ncd = d.get("nextContinuationData")
                if isinstance(ncd, dict) and ncd.get("continuation"):
                    continuation = str(ncd["continuation"])
        v = _extract_video_from_renderer(d)
        if v and v["id"] not in seen:
            seen.add(v["id"])
            videos.append(v)
    return videos, continuation


def _extract_posts(payload: Any) -> List[Dict[str, Any]]:
    posts: List[Dict[str, Any]] = []
    seen = set()
    for d in _walk_dicts(payload):
        pr = d.get("backstagePostRenderer") or d.get("sharedPostRenderer")
        if not isinstance(pr, dict):
            continue
        pid = str(pr.get("postId") or "").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        img_url = ""
        att = pr.get("backstageAttachment") or {}
        if isinstance(att, dict):
            bir = att.get("backstageImageRenderer") or {}
            if isinstance(bir, dict):
                img_url = _pick_thumb(bir.get("image"))
        posts.append(
            {
                "id": pid,
                "author": _clean_text(pr.get("authorText")),
                "author_id": str(((pr.get("authorEndpoint") or {}).get("browseEndpoint") or {}).get("browseId") or ""),
                "avatar_url": _pick_thumb(pr.get("authorThumbnail")),
                "text": _clean_text(pr.get("contentText")),
                "published_text": _clean_text(pr.get("publishedTimeText")),
                "likes_text": _clean_text(pr.get("voteCount")),
                "image_url": img_url,
            }
        )
    return posts


class YouTubeMobileService:
    """Servizio YouTube Innertube completo lato Python per Android e runtime senza Electron."""

    SERVICE_VERSION = SERVICE_VERSION

    def __init__(self, store_path: Optional[Path] = None) -> None:
        self.store_path = Path(store_path or (DATA_DIR / "youtube_mobile_store.json"))
        self._lock = threading.RLock()
        self._device_flow: Optional[Dict[str, Any]] = None
        self._diag_logs: List[str] = []
        self._last_auth_error: str = ""
        self._auth_valid_state: Optional[bool] = None
        self._http = requests.Session()
        retry = Retry(
            total=2,
            connect=2,
            read=1,
            backoff_factor=0.2,
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset(["GET", "POST"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(pool_connections=12, pool_maxsize=24, max_retries=retry)
        self._http.mount("http://", adapter)
        self._http.mount("https://", adapter)
        self._store = self._load_store()
        if isinstance(self._store.get("device_flow"), dict) and self._store["device_flow"].get("device_code"):
            self._device_flow = dict(self._store["device_flow"])

    # --- Persistenza locale ---
    def _default_store(self) -> Dict[str, Any]:
        return {
            "subscriptions": [],
            "account_subscriptions": [],
            "playlists": [],
            "history": [],
            "settings": dict(DEFAULT_YT_SETTINGS),
            "device_flow": None,
            "auth": {
                "cookie": "",
                "oauth": None,
                "account_name": "",
                "account_handle": "",
                "account_avatar": "",
            },
        }

    def _load_store(self) -> Dict[str, Any]:
        base = self._default_store()
        if self.store_path.is_file():
            try:
                raw = json.loads(self.store_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k in ("subscriptions", "account_subscriptions", "playlists", "history"):
                        if isinstance(raw.get(k), list):
                            base[k] = raw[k]
                    if isinstance(raw.get("settings"), dict):
                        base["settings"].update(raw["settings"])
                    if isinstance(raw.get("auth"), dict):
                        base["auth"].update(raw["auth"])
                    if isinstance(raw.get("device_flow"), dict):
                        base["device_flow"] = raw["device_flow"]
            except Exception:
                pass
        return base

    def _save_store(self) -> None:
        with self._lock:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.store_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._store, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.store_path)
            if os.name != "nt":
                try:
                    os.chmod(self.store_path, 0o600)
                except Exception:
                    pass

    def _settings(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._store.get("settings") or DEFAULT_YT_SETTINGS)

    def _log_diag(self, message: str) -> None:
        try:
            if not bool(load_local_config().get("youtube_diagnostic_logs_enabled", False)):
                return
        except Exception:
            return
        clean = sanitize_youtube_diagnostic_text(message)
        if not clean:
            return
        ts = time.strftime("%H:%M:%S")
        with self._lock:
            self._diag_logs.append(f"[{ts}] {clean}")
            if len(self._diag_logs) > 100:
                del self._diag_logs[:-100]

    def get_diagnostic_logs(self) -> Dict[str, Any]:
        with self._lock:
            return {"ok": True, "logs": list(self._diag_logs)}

    def clear_diagnostic_logs(self) -> Dict[str, Any]:
        with self._lock:
            self._diag_logs.clear()
        return {"ok": True, "logs": []}

    def _active_auth_mode(self) -> str:
        with self._lock:
            auth = self._store.get("auth") or {}
            if str(auth.get("cookie") or "").strip():
                return "cookie"
            oauth = auth.get("oauth")
            if isinstance(oauth, dict) and oauth.get("access_token"):
                return "oauth"
            return "none"

    def _auth_headers(
        self,
        allow_cookie: bool = True,
        allow_oauth: bool = True,
        cookie_override: Optional[str] = None,
        oauth_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, str]:
        if cookie_override is not None:
            return _build_sapisidhash_headers(cookie_override) if (allow_cookie and cookie_override) else {}
        if oauth_override is not None:
            tok = str(oauth_override.get("access_token") or "").strip()
            return {"Authorization": f"Bearer {tok}"} if (allow_oauth and tok) else {}
        with self._lock:
            auth = dict(self._store.get("auth") or {})
        cookie = str(auth.get("cookie") or "").strip()
        if allow_cookie and cookie:
            return _build_sapisidhash_headers(cookie)
        oauth = auth.get("oauth")
        if allow_oauth and isinstance(oauth, dict) and oauth.get("access_token"):
            token = self._ensure_fresh_oauth_token(oauth)
            if token:
                return {"Authorization": f"Bearer {token}"}
        return {}

    def _get_tv_oauth_client_identity(self, force_refresh: bool = False) -> Tuple[str, str]:
        """Estrae dinamicamente (client_id, client_secret) da https://www.youtube.com/tv
        usando le stesse regex ufficiali di youtubei.js (Constants.OAUTH.REGEX)."""
        now = time.time()
        cached = getattr(self, "_tv_client_identity_cache", None)
        if not force_refresh and isinstance(cached, tuple) and len(cached) == 3:
            c_id, c_sec, c_ts = cached
            if c_id and c_sec and (now - float(c_ts)) < 21600:
                return c_id, c_sec

        tv_headers = {
            "User-Agent": _TV_UA,
            "Referer": "https://www.youtube.com/tv",
            "Accept-Language": "en-US",
        }
        try:
            r_tv = self._http.get("https://www.youtube.com/tv", headers=tv_headers, timeout=12.0)
            if r_tv.status_code == 200 and r_tv.text:
                html = r_tv.text
                script_urls: List[str] = []
                # 1) Regex esatta di youtubei.js Constants.OAUTH.REGEX.TV_SCRIPT + varianti ordine attributi
                for rx in (
                    r'<script\s+id="base-js"\s+src="([^"]+)"[^>]*></script>',
                    r'<script[^>]+id=["\']base-js["\'][^>]+src=["\']([^"\']+)["\']',
                    r'<script[^>]+src=["\']([^"\']+)["\'][^>]+id=["\']base-js["\']',
                    r'["\'](/s/tv/[^"\']+\.js[^"\']*)["\']',
                    r'["\'](https://www\.youtube\.com/s/tv/[^"\']+\.js[^"\']*)["\']',
                    r'src=["\']([^"\']*tv-player[^"\']*\.js[^"\']*)["\']',
                    r'src=["\']([^"\']*base\.js[^"\']*)["\']',
                ):
                    for m in re.finditer(rx, html, re.I):
                        u = m.group(1).strip().replace("\\/", "/")
                        if u.startswith("//"):
                            u = "https:" + u
                        elif u.startswith("/"):
                            u = "https://www.youtube.com" + u
                        if u.startswith("http") and u not in script_urls:
                            script_urls.append(u)

                for su in script_urls[:6]:
                    try:
                        r_js = self._http.get(su, headers=tv_headers, timeout=18.0)
                        if r_js.status_code != 200 or not r_js.text:
                            continue
                        js_txt = r_js.text
                        # 2) Regex esatta di youtubei.js Constants.OAUTH.REGEX.CLIENT_IDENTITY:
                        #    clientId:"(?<client_id>[^"]+)",[^"]*?:"(?<client_secret>[^"]+)"
                        for pat in (
                            r'clientId:"([^"]+)",[^"]*?:"([^"]+)"',
                            r"clientId:'([^']+)',[^']*?:'([^']+)'",
                            r'clientId\s*:\s*["\']([0-9]+-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com)["\']\s*,\s*[^:\s]+\s*:\s*["\']([A-Za-z0-9_-]{12,80})["\']',
                            r'["\']([0-9]{8,}-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com)["\']\s*,\s*["\']([A-Za-z0-9_-]{16,64})["\']',
                        ):
                            m_id = re.search(pat, js_txt)
                            if m_id:
                                g1, g2 = m_id.group(1).strip(), m_id.group(2).strip()
                                if ".apps.googleusercontent.com" in g1 or len(g1) > 20:
                                    c_id, c_sec = (g1, g2) if (".apps.googleusercontent.com" in g1 or len(g1) >= len(g2)) else (g2, g1)
                                    self._tv_client_identity_cache = (c_id, c_sec, now)
                                    self._log_diag("Identita OAuth2 YouTube TV estratta dinamicamente da youtube.com/tv.")
                                    return c_id, c_sec
                    except Exception:
                        continue
        except Exception as exc:
            self._log_diag(f"Estrazione dinamica OAuth TV non riuscita: {exc}")

        return _YT_TV_CLIENT_ID, _YT_TV_CLIENT_SECRET

    def _ensure_fresh_oauth_token(self, oauth: Dict[str, Any]) -> str:
        exp = float(oauth.get("expires_at") or 0)
        token = str(oauth.get("access_token") or "")
        refresh_token = str(oauth.get("refresh_token") or "")
        if token and (exp <= 0 or time.time() < exp - 90):
            return token
        if not refresh_token:
            with self._lock:
                self._auth_valid_state = False
                self._last_auth_error = "Token OAuth YouTube scaduto (nessun refresh_token). Riaccedi con codice dispositivo."
            self._log_diag("OAuth scaduto e nessun refresh_token disponibile.")
            return ""
        cid = str(oauth.get("client_id") or "").strip()
        csec = str(oauth.get("client_secret") or "").strip()
        if not cid or not csec:
            cid, csec = self._get_tv_oauth_client_identity()

        payload = {
            "client_id": cid,
            "client_secret": csec,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        for tok_url in ("https://www.youtube.com/o/oauth2/token", "https://oauth2.googleapis.com/token"):
            try:
                r = self._http.post(
                    tok_url,
                    json=payload,
                    headers={"Content-Type": "application/json", "User-Agent": _TV_UA},
                    timeout=10.0,
                )
                if r.status_code == 200:
                    data = r.json()
                    new_tok = str(data.get("access_token") or "")
                    if new_tok:
                        with self._lock:
                            cur = self._store.setdefault("auth", {}).setdefault("oauth", {})
                            cur["access_token"] = new_tok
                            cur["client_id"] = cid
                            cur["client_secret"] = csec
                            cur["expires_at"] = time.time() + int(data.get("expires_in") or 3600)
                            self._auth_valid_state = True
                            self._last_auth_error = ""
                        self._save_store()
                        return new_tok
                else:
                    self._log_diag(f"Refresh OAuth {tok_url} -> HTTP {r.status_code}")
            except Exception as exc:
                self._log_diag(f"Refresh OAuth errore rete {tok_url}: {exc}")
                continue
        with self._lock:
            self._auth_valid_state = False
            self._last_auth_error = "Sessione OAuth YouTube scaduta o revocata (refresh fallito): riaccedi per continuare."
        return ""

    def _is_authenticated(self) -> bool:
        with self._lock:
            auth = self._store.get("auth") or {}
            if str(auth.get("cookie") or "").strip():
                return True
            oauth = auth.get("oauth")
            return isinstance(oauth, dict) and bool(oauth.get("access_token"))

    def _web_context(self) -> Dict[str, Any]:
        st = self._settings()
        return {
            "client": {
                "clientName": "WEB",
                "clientVersion": "2.20260325.01.00",
                "hl": str(st.get("lang") or "it"),
                "gl": str(st.get("region") or "IT"),
                "utcOffsetMinutes": 60,
            }
        }

    def _innertube_post(
        self,
        endpoint: str,
        body: Dict[str, Any],
        *,
        client_kind: str = "WEB",
        use_auth: bool = True,
        timeout: float = 12.0,
        cookie_override: Optional[str] = None,
        oauth_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        st = self._settings()
        hl = str(st.get("lang") or "it")
        gl = str(st.get("region") or "IT")

        # Determina la modalitÃ  auth effettiva: un Bearer token OAuth emesso per TV (_YT_TV_CLIENT_ID)
        # NON deve MAI essere inviato con clientName="WEB" (causa HTTP 401 UNAUTHENTICATED), ma con "TVHTML5"!
        if cookie_override is not None:
            auth_mode = "cookie"
        elif oauth_override is not None:
            auth_mode = "oauth"
        else:
            auth_mode = self._active_auth_mode() if use_auth else "none"

        effective_kind = client_kind
        if use_auth and auth_mode == "oauth" and client_kind == "WEB":
            effective_kind = "TVHTML5"

        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Accept-Language": f"{hl}-{gl},{hl};q=0.9,en;q=0.8",
        }
        if effective_kind == "IOS":
            ctx = {
                "client": {
                    "clientName": "IOS",
                    "clientVersion": "20.10.4",
                    "deviceMake": "Apple",
                    "deviceModel": "iPhone16,2",
                    "osName": "iPhone",
                    "osVersion": "18.3.2.22D82",
                    "hl": hl,
                    "gl": gl,
                }
            }
            headers["User-Agent"] = _IOS_UA
            headers["X-YouTube-Client-Name"] = "5"
            headers["X-YouTube-Client-Version"] = "20.10.4"
        elif effective_kind == "ANDROID_VR":
            ctx = {
                "client": {
                    "clientName": "ANDROID_VR",
                    "clientVersion": "1.60.19",
                    "deviceMake": "Oculus",
                    "deviceModel": "Quest 3",
                    "osName": "Android",
                    "osVersion": "12L",
                    "androidSdkVersion": 32,
                    "hl": hl,
                    "gl": gl,
                }
            }
            headers["User-Agent"] = _ANDROID_VR_UA
            headers["X-YouTube-Client-Name"] = "28"
            headers["X-YouTube-Client-Version"] = "1.60.19"
        elif effective_kind == "TVHTML5":
            ctx = {
                "client": {
                    "clientName": "TVHTML5",
                    "clientVersion": _TVHTML5_CLIENT_VERSION,
                    "hl": hl,
                    "gl": gl,
                    "utcOffsetMinutes": 60,
                }
            }
            headers["User-Agent"] = _TV_UA
            headers["Origin"] = _YT_ORIGIN
            headers["X-YouTube-Client-Name"] = "7"
            headers["X-YouTube-Client-Version"] = _TVHTML5_CLIENT_VERSION
            headers["X-Goog-AuthUser"] = "0"
        elif effective_kind == "TV_EMBED":
            ctx = {
                "client": {
                    "clientName": "TVHTML5_SIMPLY_EMBEDDED_PLAYER",
                    "clientVersion": "2.0",
                    "hl": hl,
                    "gl": gl,
                },
                "thirdParty": {"embedUrl": "https://www.youtube.com/"},
            }
            headers["User-Agent"] = _TV_UA
            headers["Origin"] = _YT_ORIGIN
            headers["X-YouTube-Client-Name"] = "85"
            headers["X-YouTube-Client-Version"] = "2.0"
        else:
            ctx = self._web_context()
            headers["User-Agent"] = _WEB_UA
            headers["X-YouTube-Client-Name"] = "1"
            headers["X-YouTube-Client-Version"] = ctx["client"]["clientVersion"]

        if use_auth:
            headers.update(
                self._auth_headers(
                    allow_cookie=(effective_kind == "WEB"),
                    allow_oauth=(effective_kind in ("TVHTML5", "TV_EMBED")),
                    cookie_override=cookie_override,
                    oauth_override=oauth_override,
                )
            )

        payload = {"context": ctx, **body}
        url = f"{_YT_API_BASE}/{endpoint}?prettyPrint=false"
        resp = self._http.post(url, json=payload, headers=headers, timeout=timeout)
        self._log_diag(
            f"POST {endpoint} client={effective_kind} auth={auth_mode} -> HTTP {resp.status_code}"
        )
        if resp.status_code != 200:
            if resp.status_code in (401, 403) and use_auth:
                with self._lock:
                    self._auth_valid_state = False
                    self._last_auth_error = (
                        "Sessione OAuth YouTube scaduta o rifiutata: ricollega l'account tramite Device Flow."
                        if auth_mode == "oauth"
                        else "Cookie YouTube scaduto o non autorizzato: ricollega l'account."
                    )
                self._log_diag(f"AUTH_REJECTED endpoint={endpoint} status={resp.status_code} mode={auth_mode}")
                raise RuntimeError(self._last_auth_error)
            raise RuntimeError(f"YouTube Innertube {endpoint} HTTP {resp.status_code}")
        data = resp.json()
        return data if isinstance(data, dict) else {}

    # --- Stato & Auth ---
    def get_auth_status(self) -> Dict[str, Any]:
        with self._lock:
            auth = self._store.get("auth") or {}
            mode = self._active_auth_mode()
            is_auth = self._is_authenticated()
            valid_state = self._auth_valid_state
            status_label = "not_connected"
            if is_auth:
                status_label = "expired" if valid_state is False else "valid"
            return {
                "ok": True,
                "authenticated": is_auth and (valid_state is not False),
                "has_saved_credentials": is_auth,
                "auth_mode": mode,
                "credential_state": status_label,
                "last_error": self._last_auth_error,
                "account_name": str(auth.get("account_name") or ""),
                "account_handle": str(auth.get("account_handle") or ""),
                "account_avatar": str(auth.get("account_avatar") or ""),
            }

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            auth_st = self.get_auth_status()
            return {
                "ok": True,
                "subscriptions": list(self._store.get("subscriptions") or []),
                "account_subscriptions": list(self._store.get("account_subscriptions") or []),
                "playlists": list(self._store.get("playlists") or []),
                "history": list(self._store.get("history") or []),
                "settings": dict(self._store.get("settings") or DEFAULT_YT_SETTINGS),
                "auth": {
                    "authenticated": auth_st["authenticated"],
                    "account_name": auth_st["account_name"],
                    "account_handle": auth_st["account_handle"],
                    "account_avatar": auth_st["account_avatar"],
                },
            }

    @staticmethod
    def _extract_profile_and_logged_in(data: Dict[str, Any]) -> Tuple[bool, str, str, str]:
        logged_in_param: Optional[str] = None
        name = ""
        handle = ""
        avatar = ""
        for d in _walk_dicts(data):
            if d.get("key") == "logged_in" and d.get("value") in ("0", "1"):
                logged_in_param = str(d.get("value"))
            hdr = d.get("activeAccountHeaderRenderer") or d.get("accountItemRenderer")
            if isinstance(hdr, dict) and not name:
                name = _clean_text(hdr.get("accountName"))
                handle = _clean_text(hdr.get("channelHandle") or hdr.get("accountByline") or hdr.get("email"))
                avatar = _pick_thumb(hdr.get("accountPhoto"))
        is_logged_in = bool(name) or (logged_in_param == "1")
        if logged_in_param == "0" and not name:
            is_logged_in = False
        return (is_logged_in, name or "Account YouTube", handle, avatar)

    def _enrich_oauth_profile_from_google(self, access_token: str) -> Tuple[str, str, str]:
        tok = str(access_token or "").strip()
        if not tok:
            return ("", "", "")
        hdrs = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
        g_name = ""
        g_handle = ""
        g_avatar = ""
        try:
            rc = self._http.get(
                "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
                headers=hdrs,
                timeout=6.0,
            )
            if rc.status_code == 200:
                items = (rc.json() or {}).get("items") or []
                if items and isinstance(items[0], dict):
                    sn = items[0].get("snippet") or {}
                    g_name = str(sn.get("title") or "").strip()
                    g_handle = str(sn.get("customUrl") or "").strip()
                    thumbs = sn.get("thumbnails") or {}
                    g_avatar = str(
                        (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url") or ""
                    ).strip()
        except Exception:
            pass
        if not g_name or not g_avatar:
            try:
                ru = self._http.get(
                    "https://www.googleapis.com/oauth2/v3/userinfo",
                    headers=hdrs,
                    timeout=6.0,
                )
                if ru.status_code == 200:
                    uj = ru.json() or {}
                    if not g_name:
                        g_name = str(uj.get("name") or uj.get("given_name") or "").strip()
                    if not g_avatar:
                        g_avatar = str(uj.get("picture") or "").strip()
            except Exception:
                pass
        return (g_name, g_handle, g_avatar)

    def _verify_credentials_live(
        self,
        *,
        cookie_override: Optional[str] = None,
        oauth_override: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str, str, str, str]:
        is_oauth = oauth_override is not None or (cookie_override is None and self._active_auth_mode() == "oauth")
        if is_oauth:
            tok = str(
                (oauth_override or {}).get("access_token")
                or ((self._store.get("auth") or {}).get("oauth") or {}).get("access_token")
                or ""
            ).strip()
            last_err = ""
            # TVHTML5 OAuth: account/accounts_list e browse FEwhat_to_watch/FEsubscriptions sono i veri endpoint TV
            # (account/account_menu spesso risponde HTTP 400 su client TVHTML5 e non deve bloccare il login).
            endpoints = (
                ("account/accounts_list", {}),
                ("account/account_menu", {}),
                ("browse", {"browseId": "FEwhat_to_watch"}),
                ("browse", {"browseId": "FEsubscriptions"}),
            )
            for ep, body in endpoints:
                try:
                    data = self._innertube_post(
                        ep,
                        body,
                        client_kind="TVHTML5",
                        use_auth=True,
                        timeout=10.0,
                        oauth_override=oauth_override,
                    )
                    if not isinstance(data, dict) or "error" in data:
                        continue
                    if self._response_indicates_logged_out(data):
                        last_err = "Sessione OAuth YouTube disconnessa (logged_in=0)."
                        continue
                    ok_login, name, handle, avatar = self._extract_profile_and_logged_in(data)
                    if ok_login or ep in ("account/accounts_list", "browse"):
                        if name in ("", "Account YouTube") or not avatar:
                            g_name, g_handle, g_avatar = self._enrich_oauth_profile_from_google(tok)
                            if g_name and name in ("", "Account YouTube"):
                                name = g_name
                            if g_handle and not handle:
                                handle = g_handle
                            if g_avatar and not avatar:
                                avatar = g_avatar
                        return (True, name or "Account YouTube (TV)", handle, avatar, "")
                except Exception as exc:
                    last_err = str(exc)
                    if self._is_auth_failure(last_err):
                        return (False, "", "", "", last_err)
                    continue
            return (
                False,
                "",
                "",
                "",
                last_err or "Sessione YouTube non valida o scaduta (YouTube risulta disconnesso). Ricollega l'account.",
            )

        last_err = ""
        web_checks = (
            ("account/account_menu", {"deviceTheme": "DEVICE_THEME_SUPPORTED", "userInterfaceTheme": "USER_INTERFACE_THEME_DARK"}),
            ("browse", {"browseId": "FEwhat_to_watch"}),
        )
        for ep, body in web_checks:
            try:
                data = self._innertube_post(
                    ep,
                    body,
                    client_kind="WEB",
                    use_auth=True,
                    timeout=10.0,
                    cookie_override=cookie_override,
                )
                ok_login, name, handle, avatar = self._extract_profile_and_logged_in(data)
                if ok_login:
                    return (True, name, handle, avatar, "")
                if self._response_indicates_logged_out(data):
                    return (
                        False,
                        "",
                        "",
                        "",
                        "Sessione YouTube non valida o scaduta (YouTube risulta disconnesso). Ricollega l'account.",
                    )
            except Exception as exc:
                last_err = str(exc)
                if self._is_auth_failure(last_err):
                    return (False, "", "", "", last_err)
                continue
        return (
            False,
            "",
            "",
            "",
            last_err or "Sessione YouTube non valida o scaduta (YouTube risulta disconnesso). Ricollega l'account.",
        )

    def _fetch_account_profile(self) -> Tuple[str, str, str]:
        ok_login, name, handle, avatar, _err = self._verify_credentials_live()
        if ok_login:
            return (name, handle, avatar)
        return ("Account YouTube", "", "")

    def start_device_auth(self) -> Dict[str, Any]:
        cid, csec = self._get_tv_oauth_client_identity(force_refresh=False)
        device_id = str(uuid.uuid4())
        payload = {
            "client_id": cid,
            "scope": _YT_OAUTH_SCOPE,
            "device_id": device_id,
            "device_model": "ytlr::",
        }
        headers = {
            "Content-Type": "application/json",
            "User-Agent": _TV_UA,
        }
        endpoints = [
            ("https://www.youtube.com/o/oauth2/device/code", "https://www.youtube.com/o/oauth2/token"),
            ("https://oauth2.googleapis.com/device/code", "https://oauth2.googleapis.com/token"),
        ]
        last_status = 0
        last_detail = ""

        for retry_identity in (False, True):
            if retry_identity:
                cid, csec = self._get_tv_oauth_client_identity(force_refresh=True)
                payload["client_id"] = cid
            for code_url, token_url in endpoints:
                try:
                    r = self._http.post(code_url, json=payload, headers=headers, timeout=12.0)
                    last_status = r.status_code
                    if r.status_code == 200:
                        data = r.json()
                        if not data.get("user_code") or not data.get("device_code"):
                            last_detail = str(data.get("error_description") or data.get("error") or "risposta incompleta")
                            continue
                        flow = {
                            "device_code": str(data.get("device_code") or ""),
                            "user_code": str(data.get("user_code") or ""),
                            "verification_url": str(data.get("verification_url") or "https://www.google.com/device"),
                            "expires_at": time.time() + int(data.get("expires_in") or 1800),
                            "interval": int(data.get("interval") or 5),
                            "client_id": cid,
                            "client_secret": csec,
                            "token_url": token_url,
                        }
                        with self._lock:
                            self._device_flow = flow
                            self._store["device_flow"] = dict(flow)
                        self._save_store()
                        self._log_diag(f"Device Flow YouTube avviato via {code_url} (HTTP 200).")
                        return {
                            "ok": True,
                            "user_code": flow["user_code"],
                            "verification_url": flow["verification_url"],
                            "expires_in": int(data.get("expires_in") or 1800),
                            "interval": flow["interval"],
                        }
                    try:
                        err_j = r.json() if r.content else {}
                        last_detail = str(err_j.get("error_description") or err_j.get("error") or "")
                    except Exception:
                        last_detail = ""
                    self._log_diag(f"Device Flow {code_url} -> HTTP {r.status_code} ({last_detail})")
                except Exception as exc:
                    last_detail = str(exc)

        suffix = f" ({last_detail})" if last_detail else ""
        raise RuntimeError(f"Avvio login YouTube fallito (HTTP {last_status or 'ERR'}){suffix}")

    def poll_device_auth(self) -> Dict[str, Any]:
        with self._lock:
            flow = dict(self._device_flow) if self._device_flow else (
                dict(self._store["device_flow"]) if isinstance(self._store.get("device_flow"), dict) else None
            )
            if flow and self._device_flow is None:
                self._device_flow = dict(flow)
        if not flow or not flow.get("device_code"):
            return {"ok": True, "status": "idle", "authenticated": self._is_authenticated()}
        if time.time() > float(flow.get("expires_at") or 0):
            with self._lock:
                self._device_flow = None
                self._store["device_flow"] = None
            self._save_store()
            return {"ok": True, "status": "expired", "authenticated": False, "message": "Codice scaduto."}

        cid = str(flow.get("client_id") or _YT_TV_CLIENT_ID)
        csec = str(flow.get("client_secret") or _YT_TV_CLIENT_SECRET)
        tok_url = str(flow.get("token_url") or "https://oauth2.googleapis.com/token")
        payload = {
            "client_id": cid,
            "client_secret": csec,
            "code": flow["device_code"],
            "grant_type": "http://oauth.net/grant_type/device/1.0",
        }
        if "youtube.com/o/oauth2/token" in tok_url:
            r = self._http.post(
                tok_url,
                json=payload,
                headers={"Content-Type": "application/json", "User-Agent": _TV_UA},
                timeout=10.0,
            )
        else:
            r = self._http.post(tok_url, data=payload, timeout=10.0)

        data = r.json() if r.content else {}
        err = str(data.get("error") or "")
        if err == "slow_down":
            new_iv = int(flow.get("interval") or 5) + 5
            with self._lock:
                if self._device_flow:
                    self._device_flow["interval"] = new_iv
                if isinstance(self._store.get("device_flow"), dict):
                    self._store["device_flow"]["interval"] = new_iv
            self._save_store()
            return {"ok": True, "status": "pending", "authenticated": False, "interval": new_iv}
        if err == "authorization_pending":
            return {"ok": True, "status": "pending", "authenticated": False}
        if err:
            if err in ("expired_token", "access_denied"):
                with self._lock:
                    self._device_flow = None
                    self._store["device_flow"] = None
                self._save_store()
            return {
                "ok": True,
                "status": "expired" if err == "expired_token" else "error",
                "authenticated": False,
                "message": str(data.get("error_description") or err),
            }

        access_token = str(data.get("access_token") or "")
        if not access_token:
            return {"ok": True, "status": "pending", "authenticated": False}

        oauth_candidate = {
            "access_token": access_token,
            "refresh_token": str(data.get("refresh_token") or ""),
            "client_id": cid,
            "client_secret": csec,
            "expires_at": time.time() + int(data.get("expires_in") or 3600),
        }
        ok_live, name, handle, avatar, err_msg = self._verify_credentials_live(oauth_override=oauth_candidate)
        if not ok_live:
            self._log_diag(f"Device Flow OAuth rifiutato alla verifica TVHTML5: {err_msg}")
            return {"ok": True, "status": "error", "authenticated": False, "message": err_msg or "Token OAuth rifiutato da YouTube."}

        with self._lock:
            self._device_flow = None
            self._store["device_flow"] = None
            self._store["auth"]["cookie"] = ""
            self._store["auth"]["oauth"] = oauth_candidate
            self._store["auth"]["account_name"] = name
            self._store["auth"]["account_handle"] = handle
            self._store["auth"]["account_avatar"] = avatar
            self._auth_valid_state = True
            self._last_auth_error = ""
        self._save_store()
        self._log_diag("Device Flow OAuth completato e verificato con successo su client TVHTML5.")
        return {
            "ok": True,
            "status": "authorized",
            "authenticated": True,
            "account_name": name,
            "account_handle": handle,
            "account_avatar": avatar,
        }

    def login_with_token(self, raw_input: str) -> Dict[str, Any]:
        raw = str(raw_input or "").strip()
        oauth_candidate: Optional[Dict[str, Any]] = None
        if raw.startswith("{") and raw.endswith("}"):
            try:
                parsed_json = json.loads(raw)
                if isinstance(parsed_json, dict) and parsed_json.get("access_token"):
                    oauth_candidate = {
                        "access_token": str(parsed_json.get("access_token") or "").strip(),
                        "refresh_token": str(parsed_json.get("refresh_token") or "").strip(),
                        "client_id": str(parsed_json.get("client_id") or "").strip(),
                        "client_secret": str(parsed_json.get("client_secret") or "").strip(),
                        "expires_at": float(parsed_json.get("expires_at") or (time.time() + 3600)),
                    }
            except Exception:
                pass
        elif re.match(r"^ya29\.[A-Za-z0-9._\-]+$", raw):
            oauth_candidate = {"access_token": raw, "refresh_token": "", "expires_at": time.time() + 3600}

        if oauth_candidate is not None:
            ok_live, name, handle, avatar, live_err = self._verify_credentials_live(oauth_override=oauth_candidate)
            if not ok_live:
                msg = live_err or "Token OAuth YouTube rifiutato o scaduto."
                self._log_diag(f"Verifica live token OAuth manuale fallita: {msg}")
                raise ValueError(msg)
            with self._lock:
                self._store["auth"]["cookie"] = ""
                self._store["auth"]["oauth"] = oauth_candidate
                self._store["auth"]["account_name"] = name
                self._store["auth"]["account_handle"] = handle
                self._store["auth"]["account_avatar"] = avatar
                self._auth_valid_state = True
                self._last_auth_error = ""
            self._save_store()
            self._log_diag("Login manuale OAuth verificato con successo su TVHTML5.")
            return self.get_auth_status()

        is_valid_fmt, cleaned_cookie, err_code, human_msg = validate_youtube_cookie_string(raw)
        if not is_valid_fmt:
            self._log_diag(f"Validazione cookie fallita ({err_code}): {human_msg}")
            raise ValueError(human_msg)

        ok_live, name, handle, avatar, live_err = self._verify_credentials_live(cookie_override=cleaned_cookie)
        if not ok_live:
            msg = live_err or "Cookie rifiutato o sessione scaduta su YouTube. Nessuna credenziale Ã¨ stata salvata."
            self._log_diag(f"Verifica live cookie fallita: {msg}")
            raise ValueError(msg)

        with self._lock:
            self._store["auth"]["cookie"] = cleaned_cookie
            self._store["auth"]["oauth"] = None
            self._store["auth"]["account_name"] = name
            self._store["auth"]["account_handle"] = handle
            self._store["auth"]["account_avatar"] = avatar
            self._auth_valid_state = True
            self._last_auth_error = ""
        self._save_store()
        self._log_diag("Login Cookie verificato con successo (SID + SAPISID + X-Goog-AuthUser=0).")
        return self.get_auth_status()

    def test_connection(self) -> Dict[str, Any]:
        """Test diagnostico chiaro per l'utente (es. 'Cookie incompleto: manca SID' invece di 'HTTP 401')."""
        with self._lock:
            auth = dict(self._store.get("auth") or {})
        cookie = str(auth.get("cookie") or "").strip()
        oauth = auth.get("oauth") if isinstance(auth.get("oauth"), dict) else None

        if not cookie and not (oauth and oauth.get("access_token")):
            return {
                "ok": True,
                "valid": False,
                "auth_mode": "none",
                "error_code": "NOT_AUTHENTICATED",
                "message": "Nessun account YouTube collegato. Usa 'Accedi con Device Flow' per collegarlo.",
            }

        if cookie:
            ok_fmt, cleaned, code, fmt_msg = validate_youtube_cookie_string(cookie)
            if not ok_fmt:
                with self._lock:
                    self._auth_valid_state = False
                    self._last_auth_error = fmt_msg
                self._log_diag(f"Test connessione cookie fallito ({code}): {fmt_msg}")
                return {
                    "ok": True,
                    "valid": False,
                    "auth_mode": "cookie",
                    "error_code": code,
                    "message": fmt_msg,
                }
            ok_live, name, handle, avatar, live_err = self._verify_credentials_live(cookie_override=cleaned)
            with self._lock:
                self._auth_valid_state = ok_live
                self._last_auth_error = "" if ok_live else live_err
                if ok_live:
                    self._store["auth"]["account_name"] = name
                    self._store["auth"]["account_handle"] = handle
                    if avatar:
                        self._store["auth"]["account_avatar"] = avatar
            if ok_live:
                self._save_store()
            msg = (
                f"Connessione Cookie valida: collegato come {name}."
                if ok_live
                else (live_err or "Sessione Cookie scaduta su YouTube: ricollega l'account.")
            )
            self._log_diag(f"Test connessione cookie -> valid={ok_live}")
            return {
                "ok": True,
                "valid": ok_live,
                "auth_mode": "cookie",
                "error_code": "OK" if ok_live else "SESSION_EXPIRED",
                "account_name": name if ok_live else str(auth.get("account_name") or ""),
                "account_handle": handle if ok_live else str(auth.get("account_handle") or ""),
                "message": msg,
            }

        # ModalitÃ  OAuth Device Flow (TVHTML5)
        fresh_tok = self._ensure_fresh_oauth_token(oauth or {})
        if not fresh_tok:
            return {
                "ok": True,
                "valid": False,
                "auth_mode": "oauth",
                "error_code": "OAUTH_EXPIRED",
                "account_name": str(auth.get("account_name") or ""),
                "account_handle": str(auth.get("account_handle") or ""),
                "message": self._last_auth_error or "Token OAuth scaduto o revocato: premi 'Ricollega' per generare un nuovo codice.",
            }
        ok_live, name, handle, avatar, live_err = self._verify_credentials_live(
            oauth_override={**(oauth or {}), "access_token": fresh_tok}
        )
        with self._lock:
            self._auth_valid_state = ok_live
            self._last_auth_error = "" if ok_live else live_err
            if ok_live and name:
                self._store["auth"]["account_name"] = name
                if handle:
                    self._store["auth"]["account_handle"] = handle
                if avatar:
                    self._store["auth"]["account_avatar"] = avatar
        if ok_live:
            self._save_store()
        msg = (
            f"Connessione Device Flow (TVHTML5) valida: collegato come {name}."
            if ok_live
            else (live_err or "Token OAuth scaduto o revocato: premi 'Ricollega' per generare un nuovo codice.")
        )
        self._log_diag(f"Test connessione OAuth TVHTML5 -> valid={ok_live}")
        return {
            "ok": True,
            "valid": ok_live,
            "auth_mode": "oauth",
            "error_code": "OK" if ok_live else "OAUTH_INVALID",
            "account_name": name if ok_live else str(auth.get("account_name") or ""),
            "account_handle": handle if ok_live else str(auth.get("account_handle") or ""),
            "message": msg,
        }

    def logout(self) -> Dict[str, Any]:
        with self._lock:
            self._device_flow = None
            self._store["device_flow"] = None
            self._auth_valid_state = None
            self._last_auth_error = ""
            self._store["auth"] = {
                "cookie": "",
                "oauth": None,
                "account_name": "",
                "account_handle": "",
                "account_avatar": "",
            }
            self._store["account_subscriptions"] = []
        self._save_store()
        self._log_diag("Logout YouTube eseguito.")
        return self.get_auth_status()

    # --- Feed Home / Esplora / Ricerca / Canale / Iscrizioni ---
    def _filter_by_tab(self, videos: List[Dict[str, Any]], tab: str) -> List[Dict[str, Any]]:
        t = str(tab or "videos").strip().lower()
        if t == "shorts":
            return [v for v in videos if v.get("is_short")]
        if t == "live":
            return [v for v in videos if v.get("is_live")]
        return [v for v in videos if not v.get("is_short")]

    @staticmethod
    def _response_indicates_logged_out(data: Any) -> bool:
        if not isinstance(data, dict):
            return False
        logged_vals: List[str] = []
        has_account_hdr = False
        for d in _walk_dicts(data):
            if d.get("key") == "logged_in" and d.get("value") in ("0", "1"):
                logged_vals.append(str(d.get("value")))
            if isinstance(d.get("activeAccountHeaderRenderer") or d.get("accountItemRenderer"), dict):
                has_account_hdr = True
        if has_account_hdr or "1" in logged_vals:
            return False
        return "0" in logged_vals

    def _is_auth_failure(self, err_msg: str = "") -> bool:
        if self._auth_valid_state is False:
            return True
        low = str(err_msg or "").lower()
        return any(k in low for k in ("401", "403", "unauthenticated", "scadut", "rifiutata", "non autorizzato"))

    def _fetch_anon_visitor_data(self) -> str:
        cached = getattr(self, "_anon_visitor_cache", None)
        now = time.time()
        if isinstance(cached, tuple) and len(cached) == 2 and (now - float(cached[1])) < 1800 and cached[0]:
            return str(cached[0])
        st = self._settings()
        hl = str(st.get("lang") or "it")
        gl = str(st.get("region") or "IT")
        try:
            r = self._http.get(
                "https://www.youtube.com/",
                headers={
                    "User-Agent": _WEB_UA,
                    "Accept-Language": f"{hl}-{gl},{hl};q=0.9,en;q=0.8",
                },
                timeout=8.0,
                allow_redirects=True,
            )
            final_url = str(getattr(r, "url", "") or "")
            body = str(getattr(r, "text", "") or "")
            if "consent.youtube.com" in final_url or "consent.google.com" in final_url or (
                "consent.youtube.com" in body and "ytInitialData" not in body
            ):
                self._log_diag("Rilevato gate consenso UE su YouTube anonimo; uso discovery paginata senza iniettare SOCS fisso.")
                return ""
            m = re.search(r'"(?:VISITOR_DATA|visitorData)"\s*:\s*"([^"]+)"', body)
            if m and m.group(1):
                vd = m.group(1).strip()
                self._anon_visitor_cache = (vd, now)
                return vd
        except Exception as exc:
            self._log_diag(f"Fetch visitorData anonimo fallito: {exc}")
        return ""

    def _run_discovery_page(self, page_num: int, mode: str) -> Dict[str, Any]:
        st = self._settings()
        region = str(st.get("region") or "IT").upper()
        pool = HOME_DISCOVERY_POOLS.get(region) or HOME_DISCOVERY_POOLS["US"]
        idx = max(0, (page_num - 1) % len(pool))
        queries = pool[idx] if idx < len(pool) else pool[0]
        found: List[Dict[str, Any]] = []
        for base_q in queries:
            if len(found) >= 28:
                break
            q = f"{base_q} #shorts" if mode == "shorts" else (f"{base_q} live" if mode == "live" else base_q)
            body: Dict[str, Any] = {"query": q}
            if mode == "live":
                body["params"] = "EgJAAQ%3D%3D"
            elif mode == "videos":
                body["params"] = "EgIQAQ%3D%3D"
            try:
                data = self._innertube_post("search", body, client_kind="WEB", use_auth=False, timeout=10.0)
                batch, _ = _extract_videos_and_continuation(data)
                found.extend(batch)
            except Exception as exc:
                self._log_diag(f"Discovery search '{q}' fallita: {exc}")
                continue
        dedup: List[Dict[str, Any]] = []
        seen = set()
        for v in found:
            if mode == "videos" and v.get("is_short"):
                continue
            if v["id"] in seen:
                continue
            seen.add(v["id"])
            item = dict(v)
            if mode == "shorts":
                item["is_short"] = True
                item["duration_text"] = "SHORT"
            elif mode == "live":
                item["is_live"] = True
                item["duration_text"] = "LIVE"
            dedup.append(item)
        next_num = page_num + 1
        return {
            "ok": True,
            "tab": mode,
            "region": region,
            "videos": dedup[:36],
            "posts": [],
            "continuation": f"page:{next_num}" if next_num <= 15 else "",
            "has_more": next_num <= 15,
            "feed_state": "ok",
        }

    def get_recommended_home(self, tab: str = "videos", continuation: str = "") -> Dict[str, Any]:
        st = self._settings()
        t = str(tab or "videos").strip().lower()
        cont = str(continuation or "").strip()

        if cont.startswith("page:"):
            try:
                page_num = max(1, int(cont.split(":", 1)[1]))
            except Exception:
                page_num = 2
            return self._run_discovery_page(page_num, t)

        if cont:
            use_auth = self._is_authenticated()
            try:
                data = self._innertube_post("browse", {"continuation": cont}, client_kind="WEB", use_auth=use_auth)
                if use_auth and self._response_indicates_logged_out(data):
                    with self._lock:
                        self._auth_valid_state = False
                        self._last_auth_error = "Sessione YouTube scaduta (logged_in=0): riaccedi."
                    return {
                        "ok": False,
                        "error_code": "YOUTUBE_AUTH_EXPIRED",
                        "auth_required": True,
                        "retryable": False,
                        "tab": t,
                        "region": st.get("region", "IT"),
                        "videos": [],
                        "posts": [],
                        "continuation": "",
                        "has_more": False,
                        "message": self._last_auth_error,
                    }
                vids, next_cont = _extract_videos_and_continuation(data)
                filtered = self._filter_by_tab(vids, t)
                return {
                    "ok": True,
                    "tab": t,
                    "region": st.get("region", "IT"),
                    "videos": filtered,
                    "posts": [],
                    "continuation": next_cont or ("" if use_auth else "page:2"),
                    "has_more": bool(next_cont) if use_auth else True,
                    "feed_state": "ok",
                }
            except Exception as exc:
                if use_auth:
                    expired = self._is_auth_failure(str(exc))
                    return {
                        "ok": False,
                        "error_code": "YOUTUBE_AUTH_EXPIRED" if expired else "YOUTUBE_AUTH_HOME_FAILED",
                        "auth_required": True,
                        "retryable": not expired,
                        "tab": t,
                        "region": st.get("region", "IT"),
                        "videos": [],
                        "posts": [],
                        "continuation": "",
                        "has_more": False,
                        "message": str(exc),
                    }
                return self._run_discovery_page(2, t)

        # Se l'utente Ã¨ autenticato, carica ESCLUSIVAMENTE la Home personalizzata (FEwhat_to_watch):
        # NON fare MAI fallback silenzioso alla Home generica anonima!
        if self._is_authenticated():
            if self._auth_valid_state is False:
                return {
                    "ok": False,
                    "error_code": "YOUTUBE_AUTH_EXPIRED",
                    "auth_required": True,
                    "retryable": False,
                    "tab": t,
                    "region": st.get("region", "IT"),
                    "videos": [],
                    "posts": [],
                    "continuation": "",
                    "has_more": False,
                    "message": self._last_auth_error or "Sessione YouTube scaduta: riaccedi per continuare.",
                }
            last_err = ""
            got_payload: Optional[Dict[str, Any]] = None
            auth_expired = False
            for attempt in range(2):
                try:
                    data = self._innertube_post("browse", {"browseId": "FEwhat_to_watch"}, client_kind="WEB", use_auth=True)
                    if self._response_indicates_logged_out(data):
                        with self._lock:
                            self._auth_valid_state = False
                            self._last_auth_error = "Sessione YouTube scaduta (logged_in=0): riaccedi per continuare."
                        auth_expired = True
                        last_err = self._last_auth_error
                        break
                    got_payload = data
                    break
                except Exception as exc:
                    last_err = str(exc)
                    if self._is_auth_failure(last_err):
                        auth_expired = True
                        break
                    if attempt == 0:
                        time.sleep(0.35)

            if auth_expired:
                return {
                    "ok": False,
                    "error_code": "YOUTUBE_AUTH_EXPIRED",
                    "auth_required": True,
                    "retryable": False,
                    "tab": t,
                    "region": st.get("region", "IT"),
                    "videos": [],
                    "posts": [],
                    "continuation": "",
                    "has_more": False,
                    "message": last_err or "Sessione YouTube scaduta: riaccedi per continuare.",
                }

            if got_payload is not None:
                vids, next_cont = _extract_videos_and_continuation(got_payload)
                filtered = self._filter_by_tab(vids, t)
                return {
                    "ok": True,
                    "tab": t,
                    "region": st.get("region", "IT"),
                    "videos": filtered,
                    "posts": [],
                    "continuation": next_cont,
                    "has_more": bool(next_cont),
                    "feed_state": "empty" if len(vids) == 0 else "ok",
                }

            return {
                "ok": False,
                "error_code": "YOUTUBE_AUTH_HOME_FAILED",
                "auth_required": True,
                "retryable": True,
                "tab": t,
                "region": st.get("region", "IT"),
                "videos": [],
                "posts": [],
                "continuation": "",
                "has_more": False,
                "message": (
                    "Impossibile caricare la Home personalizzata del tuo account YouTube. "
                    "Riprova tra un attimo o ricollega l'account dalle Impostazioni."
                    + (f" ({last_err})" if last_err else "")
                ),
            }

        # Utente anonimo: prova get_home (FEwhat_to_watch con visitorData) + paginazione discovery sintetica
        home_res = self.get_home(t)
        vids = list(home_res.get("videos") or [])
        next_cont = str(home_res.get("continuation") or "")
        if len(vids) < 12:
            disc = self._run_discovery_page(1, t)
            seen = {v["id"] for v in vids if isinstance(v, dict) and v.get("id")}
            for dv in disc.get("videos") or []:
                if dv["id"] not in seen:
                    seen.add(dv["id"])
                    vids.append(dv)
            if not next_cont:
                next_cont = "page:2"
        return {
            "ok": True,
            "tab": t,
            "region": st.get("region", "IT"),
            "videos": vids[:36],
            "posts": [],
            "continuation": next_cont or "page:2",
            "has_more": True,
            "feed_state": "ok",
        }

    def get_home(self, tab: str = "videos") -> Dict[str, Any]:
        t = str(tab or "videos").strip().lower()
        st = self._settings()
        region = str(st.get("region") or "IT").upper()
        vids: List[Dict[str, Any]] = []
        next_cont = ""
        if t == "live":
            try:
                q = "diretta live italia" if region == "IT" else "live stream now"
                data = self._innertube_post("search", {"query": q, "params": "EgJAAQ%3D%3D"}, client_kind="WEB", use_auth=False)
                vids, next_cont = _extract_videos_and_continuation(data)
            except Exception as exc:
                self._log_diag(f"get_home(live) fallita: {exc}")
        elif t == "shorts":
            try:
                q = "#shorts italia" if region == "IT" else "#shorts trending"
                data = self._innertube_post("search", {"query": q}, client_kind="WEB", use_auth=False)
                vids, next_cont = _extract_videos_and_continuation(data)
            except Exception as exc:
                self._log_diag(f"get_home(shorts) fallita: {exc}")
        else:
            # FEwhat_to_watch anonimo con visitorData (FEtrending Ã¨ stato rimosso da YouTube)
            vd = self._fetch_anon_visitor_data()
            body: Dict[str, Any] = {"browseId": "FEwhat_to_watch"}
            if vd:
                body["context"] = {**self._web_context()}
                body["context"]["client"] = {**body["context"]["client"], "visitorData": vd}
            try:
                # Chiamata diretta se serve visitorData in context, altrimenti _innertube_post standard
                if vd:
                    ctx_web = self._web_context()
                    ctx_web["client"]["visitorData"] = vd
                    resp = self._http.post(
                        f"{_YT_API_BASE}/browse?prettyPrint=false",
                        json={"context": ctx_web, "browseId": "FEwhat_to_watch"},
                        headers={
                            "Content-Type": "application/json",
                            "User-Agent": _WEB_UA,
                            "X-YouTube-Client-Name": "1",
                            "X-YouTube-Client-Version": ctx_web["client"]["clientVersion"],
                            "X-Goog-Visitor-Id": vd,
                        },
                        timeout=12.0,
                    )
                    if resp.status_code == 200:
                        data = resp.json() if resp.content else {}
                        vids, next_cont = _extract_videos_and_continuation(data)
                else:
                    data = self._innertube_post("browse", {"browseId": "FEwhat_to_watch"}, client_kind="WEB", use_auth=False)
                    vids, next_cont = _extract_videos_and_continuation(data)
            except Exception as exc:
                self._log_diag(f"get_home FEwhat_to_watch anonimo fallito: {exc}")
            if not vids:
                disc = self._run_discovery_page(1, t)
                vids = disc.get("videos") or []
                next_cont = str(disc.get("continuation") or "page:2")
        filtered = self._filter_by_tab(vids, t)
        if not filtered and t in ("videos", "shorts", "live"):
            disc = self._run_discovery_page(1, t)
            filtered = disc.get("videos") or []
            if not next_cont:
                next_cont = str(disc.get("continuation") or "page:2")
        return {
            "ok": True,
            "tab": t,
            "videos": filtered,
            "posts": [],
            "continuation": next_cont,
            "has_more": bool(next_cont),
        }

    def search(self, query: str, tab: str = "videos") -> Dict[str, Any]:
        q = str(query or "").strip()
        t = str(tab or "videos").strip().lower()
        if not q:
            return {"ok": True, "query": "", "tab": t, "videos": [], "channels": [], "posts": []}
        params_map = {
            "videos": "EgIQAQ%3D%3D",
            "live": "EgJAAQ%3D%3D",
            "channels": "EgIQAg%3D%3D",
        }
        body: Dict[str, Any] = {"query": f"{q} #shorts" if t == "shorts" else q}
        if t in params_map:
            body["params"] = params_map[t]
        data = self._innertube_post("search", body, client_kind="WEB", use_auth=True)
        vids, _ = _extract_videos_and_continuation(data)
        channels: List[Dict[str, Any]] = []
        seen_ch = set()
        for d in _walk_dicts(data):
            ch = _extract_channel_from_renderer(d)
            if ch and ch["id"] not in seen_ch:
                seen_ch.add(ch["id"])
                channels.append(ch)
        if t == "shorts":
            shorts = [v for v in vids if v.get("is_short") or (0 < int(v.get("duration_sec") or 0) <= 65)]
            vids = shorts or vids
        return {
            "ok": True,
            "query": q,
            "tab": t,
            "videos": vids,
            "channels": channels,
            "posts": [],
        }

    def get_channel(self, channel_id: str, tab: str = "videos") -> Dict[str, Any]:
        cid = str(channel_id or "").strip()
        t = str(tab or "videos").strip().lower()
        tab_params = {
            "videos": "EgZ2aWRlb3PyBgQKAjoA",
            "shorts": "EgZzaG9ydHPyBgUKA5oBAA%3D%3D",
            "live": "EgdzdHJlYW1z8gYECgJ6AA%3D%3D",
            "posts": "EgVwb3N0c_IGBAoCSgA%3D",
        }
        body: Dict[str, Any] = {"browseId": cid}
        if t in tab_params:
            body["params"] = tab_params[t]
        data = self._innertube_post("browse", body, client_kind="WEB", use_auth=True)
        vids, _ = _extract_videos_and_continuation(data)
        posts = _extract_posts(data) if t == "posts" else []

        ch_info: Dict[str, Any] = {
            "id": cid,
            "name": cid,
            "handle": "",
            "avatar_url": "",
            "banner_url": "",
            "subscribers_text": "",
            "video_count_text": "",
            "description": "",
        }
        meta = (data.get("metadata") or {}).get("channelMetadataRenderer") or {}
        if isinstance(meta, dict):
            ch_info["name"] = str(meta.get("title") or ch_info["name"])
            ch_info["description"] = str(meta.get("description") or "")
            ch_info["avatar_url"] = _pick_thumb(meta.get("avatar"))
        header = data.get("header") or {}
        if isinstance(header, dict):
            c4 = header.get("c4TabbedHeaderRenderer") or {}
            if isinstance(c4, dict) and c4:
                ch_info["name"] = str(c4.get("title") or ch_info["name"])
                ch_info["avatar_url"] = _pick_thumb(c4.get("avatar")) or ch_info["avatar_url"]
                ch_info["banner_url"] = _pick_thumb(c4.get("banner"))
                ch_info["subscribers_text"] = _clean_text(c4.get("subscriberCountText"))
                ch_info["handle"] = _clean_text(c4.get("channelHandleText"))
            ph = (header.get("pageHeaderRenderer") or {}).get("content", {}).get("pageHeaderViewModel") or {}
            if isinstance(ph, dict) and ph:
                t_vm = ((ph.get("title") or {}).get("dynamicTextViewModel") or {}).get("text")
                if t_vm:
                    ch_info["name"] = _clean_text(t_vm) or ch_info["name"]
                b_vm = ((ph.get("banner") or {}).get("imageBannerViewModel") or {}).get("image")
                if b_vm:
                    ch_info["banner_url"] = _pick_thumb(b_vm) or ch_info["banner_url"]

        for v in vids:
            if not v.get("author"):
                v["author"] = ch_info["name"]
            if not v.get("author_id"):
                v["author_id"] = cid
        return {"ok": True, "tab": t, "channel": ch_info, "videos": vids, "posts": posts}

    def sync_account_subscriptions(self) -> Dict[str, Any]:
        if not self._is_authenticated():
            raise RuntimeError("Effettua prima il login YouTube per sincronizzare le iscrizioni.")
        data = self._innertube_post("browse", {"browseId": "FEchannels"}, client_kind="WEB", use_auth=True)
        found: List[Dict[str, Any]] = []
        seen = set()
        for d in _walk_dicts(data):
            ch = _extract_channel_from_renderer(d)
            if ch and ch["id"] not in seen:
                seen.add(ch["id"])
                found.append(ch)
        with self._lock:
            self._store["account_subscriptions"] = found
            # Merge con le iscrizioni locali senza duplicati
            local = list(self._store.get("subscriptions") or [])
            local_ids = {str(c.get("id") or "") for c in local}
            for c in found:
                if c["id"] not in local_ids:
                    local.append(c)
                    local_ids.add(c["id"])
            self._store["subscriptions"] = local
        self._save_store()
        return {"ok": True, "synced": len(found), "subscriptions": local}

    def get_subscriptions_feed(self, tab: str = "videos", force: bool = False) -> Dict[str, Any]:
        t = str(tab or "videos").strip().lower()
        vids: List[Dict[str, Any]] = []
        if self._is_authenticated():
            try:
                data = self._innertube_post("browse", {"browseId": "FEsubscriptions"}, client_kind="WEB", use_auth=True)
                vids, _ = _extract_videos_and_continuation(data)
            except Exception:
                vids = []
        with self._lock:
            subs = list(self._store.get("subscriptions") or [])
        if not vids and subs:
            # Fallback: ultimi video dei primi canali locali
            for ch in subs[:8]:
                cid = str(ch.get("id") or "").strip()
                if not cid:
                    continue
                try:
                    ch_res = self.get_channel(cid, t)
                    vids.extend((ch_res.get("videos") or [])[:6])
                except Exception:
                    continue
        return {
            "ok": True,
            "tab": t,
            "subscriptions_count": len(subs),
            "videos": self._filter_by_tab(vids, t),
            "posts": [],
        }

    # --- Stream video / audio ---
    def get_stream(self, video_id: str) -> Dict[str, Any]:
        vid = str(video_id or "").strip()
        if not re.match(r"^[A-Za-z0-9_-]{11}$", vid):
            raise ValueError("ID video YouTube non valido.")

        player_data: Dict[str, Any] = {}
        best_client = ""
        collected_hls = ""
        collected_prog: List[Dict[str, Any]] = []
        collected_adapt: List[Dict[str, Any]] = []

        for client_kind in ("IOS", "ANDROID_VR", "WEB"):
            try:
                cand = self._innertube_post(
                    "player",
                    {"videoId": vid, "contentCheckOk": True, "racyCheckOk": True},
                    client_kind=client_kind,
                    use_auth=(client_kind == "WEB"),
                    timeout=12.0,
                )
                status = str(((cand.get("playabilityStatus") or {}).get("status") or "")).upper()
                sd = cand.get("streamingData") or {}
                if not player_data or (not (player_data.get("videoDetails") or {}).get("title") and (cand.get("videoDetails") or {}).get("title")):
                    player_data = cand
                if status == "OK":
                    if sd.get("hlsManifestUrl") and not collected_hls:
                        collected_hls = str(sd["hlsManifestUrl"]).strip()
                        player_data = cand
                        best_client = client_kind
                        break
                    p_fmts = [f for f in (sd.get("formats") or []) if isinstance(f, dict) and f.get("url")]
                    a_fmts = [f for f in (sd.get("adaptiveFormats") or []) if isinstance(f, dict) and f.get("url")]
                    if p_fmts and not collected_prog:
                        collected_prog = p_fmts
                    if a_fmts and not collected_adapt:
                        collected_adapt = a_fmts
                    if collected_prog or collected_adapt:
                        if not best_client:
                            best_client = client_kind
                            player_data = cand
                    if collected_prog and collected_adapt:
                        break
            except Exception:
                continue

        vd = player_data.get("videoDetails") or {}
        ps = player_data.get("playabilityStatus") or {}
        title = str(vd.get("title") or vid)
        author = str(vd.get("author") or "")
        channel_id = str(vd.get("channelId") or "")
        description = str(vd.get("shortDescription") or "")
        duration_sec = int(vd.get("lengthSeconds") or 0)
        view_count = int(vd.get("viewCount") or 0)
        is_live = bool(vd.get("isLiveContent") and duration_sec == 0) or bool(vd.get("isLive"))
        thumb = _pick_thumb(vd.get("thumbnail"), vid)
        status_str = str(ps.get("status") or "").upper()
        reason = str(ps.get("reason") or "")
        age_restricted = "age" in reason.lower() or "confirm" in reason.lower()

        hls_url = collected_hls
        qualities: List[Dict[str, Any]] = []
        audio_url = ""

        # Miglior audio M4A/MP4 (massima compatibilitÃ  Android WebView) per eventuale split
        audio_cands = [f for f in collected_adapt if str(f.get("mimeType") or "").startswith("audio/")]
        audio_cands.sort(
            key=lambda f: (1 if "mp4" in str(f.get("mimeType") or "").lower() else 0, int(f.get("bitrate") or 0)),
            reverse=True,
        )
        if audio_cands:
            audio_url = str(audio_cands[0].get("url") or "")

        # Formati video adattivi (MP4 H.264/AV1 fino a 1080p)
        adapt_video = [
            f for f in collected_adapt
            if str(f.get("mimeType") or "").startswith("video/mp4") and int(f.get("height") or 0) > 0
        ]
        adapt_video.sort(key=lambda f: (int(f.get("height") or 0), int(f.get("fps") or 0), int(f.get("bitrate") or 0)), reverse=True)

        collected_prog.sort(key=lambda f: int(f.get("height") or 0), reverse=True)

        stream_type = "embed"
        playback_url = ""
        fallback_reason = ""

        if hls_url:
            stream_type = "hls"
            playback_url = hls_url
        elif adapt_video and audio_url:
            seen_lbl = set()
            for f in adapt_video:
                h = int(f.get("height") or 0)
                if h > 1080:
                    continue
                lbl = str(f.get("qualityLabel") or f"{h}p")
                if lbl in seen_lbl:
                    continue
                seen_lbl.add(lbl)
                qualities.append({"label": lbl, "url": str(f["url"]), "mime_type": str(f.get("mimeType") or "video/mp4")})
            if qualities:
                stream_type = "split"
                playback_url = qualities[0]["url"]
        if stream_type == "embed" and collected_prog:
            for f in collected_prog:
                h = int(f.get("height") or 0)
                label = str(f.get("qualityLabel") or (f"{h}p" if h else "MP4"))
                qualities.append({"label": label, "url": str(f["url"]), "mime_type": str(f.get("mimeType") or "video/mp4")})
            stream_type = "mp4"
            playback_url = qualities[0]["url"]
        if stream_type == "embed":
            playback_url = f"https://www.youtube-nocookie.com/embed/{vid}?autoplay=1&rel=0"
            fallback_reason = reason or (f"Stream diretto non disponibile ({status_str or best_client or 'embed'})")

        # Salva in cronologia locale
        self._record_history_item(
            {
                "source": "youtube",
                "id": vid,
                "title": title,
                "author": author,
                "author_id": channel_id,
                "thumbnail_url": thumb,
                "duration_sec": duration_sec,
                "duration_text": "LIVE" if is_live else _format_duration(duration_sec),
                "views_text": f"{view_count:,} visualizzazioni".replace(",", ".") if view_count else "",
                "published_text": "",
                "is_live": is_live,
                "watched_at": int(time.time()),
            }
        )

        return {
            "ok": True,
            "source": "youtube",
            "video_id": vid,
            "title": title,
            "author": author,
            "channel_id": channel_id,
            "description": description,
            "duration_sec": duration_sec,
            "view_count": view_count,
            "is_live": is_live,
            "thumbnail_url": thumb,
            "stream_type": stream_type,
            "fallback_reason": fallback_reason,
            "age_restricted": age_restricted,
            "requires_auth": age_restricted and not self._is_authenticated(),
            "playback_url": playback_url,
            "embed_url": f"https://www.youtube-nocookie.com/embed/{vid}?autoplay=1&rel=0",
            "audio_url": audio_url,
            "qualities": qualities,
        }

    def _record_history_item(self, item: Dict[str, Any]) -> None:
        with self._lock:
            if not self._store.get("settings", {}).get("rememberHistory", True):
                return
            hist = [h for h in (self._store.get("history") or []) if h.get("id") != item.get("id")]
            hist.insert(0, item)
            self._store["history"] = hist[:200]
        self._save_store()

    # --- Engagement & Commenti ---
    def get_video_engagement(self, video_id: str) -> Dict[str, Any]:
        vid = str(video_id or "").strip()
        like_text = ""
        rating = "none"
        try:
            data = self._innertube_post("next", {"videoId": vid}, client_kind="WEB", use_auth=True, timeout=10.0)
            for d in _walk_dicts(data):
                slb = d.get("segmentedLikeDislikeButtonViewModel")
                if isinstance(slb, dict):
                    like_vm = ((slb.get("likeButtonViewModel") or {}).get("likeButtonViewModel") or {}).get("toggleButtonViewModel", {}).get("toggleButtonViewModel", {})
                    toggled = bool(like_vm.get("isToggled"))
                    if toggled:
                        rating = "like"
                    def_btn = (like_vm.get("defaultButtonViewModel") or {}).get("buttonViewModel") or {}
                    if def_btn.get("title"):
                        like_text = str(def_btn["title"])
                    dis_vm = ((slb.get("dislikeButtonViewModel") or {}).get("dislikeButtonViewModel") or {}).get("toggleButtonViewModel", {}).get("toggleButtonViewModel", {})
                    if bool(dis_vm.get("isToggled")):
                        rating = "dislike"
                    break
        except Exception:
            pass
        return {
            "ok": True,
            "video_id": vid,
            "authenticated": self._is_authenticated(),
            "like_count_text": like_text,
            "rating": rating,
        }

    def rate_video(self, video_id: str, rating: str) -> Dict[str, Any]:
        if not self._is_authenticated():
            raise RuntimeError("Accedi al tuo account YouTube per mettere Mi piace / Non mi piace.")
        vid = str(video_id or "").strip()
        r = str(rating or "none").strip().lower()
        ep = {"like": "like/like", "dislike": "like/dislike", "none": "like/removelike"}.get(r, "like/removelike")
        self._innertube_post(ep, {"target": {"videoId": vid}}, client_kind="WEB", use_auth=True)
        return {"ok": True, "video_id": vid, "rating": r}

    def get_comments(self, video_id: str) -> Dict[str, Any]:
        vid = str(video_id or "").strip()
        comments: List[Dict[str, Any]] = []
        total_text = ""
        try:
            nxt = self._innertube_post("next", {"videoId": vid}, client_kind="WEB", use_auth=True, timeout=12.0)
            token = ""
            for d in _walk_dicts(nxt):
                sec_id = str(d.get("sectionIdentifier") or "")
                tgt_id = str(d.get("targetId") or "")
                if "comment" in sec_id.lower() or "comment" in tgt_id.lower():
                    for sub in _walk_dicts(d):
                        cc = sub.get("continuationCommand")
                        if isinstance(cc, dict) and cc.get("token"):
                            token = str(cc["token"])
                            break
                if token:
                    break
            if token:
                cdata = self._innertube_post("next", {"continuation": token}, client_kind="WEB", use_auth=True, timeout=12.0)
                comments, total_text = self._parse_comments_payload(cdata)
        except Exception:
            pass
        return {"ok": True, "video_id": vid, "total_text": total_text, "comments": comments}

    def _parse_comments_payload(self, cdata: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
        comments: List[Dict[str, Any]] = []
        total_text = ""
        # Mappa entityPayloads (modello YouTube 2024-2026)
        payloads_by_key: Dict[str, Dict[str, Any]] = {}
        for d in _walk_dicts(cdata):
            if not total_text:
                hdr = d.get("commentsHeaderRenderer")
                if isinstance(hdr, dict):
                    total_text = _clean_text(hdr.get("countText") or hdr.get("commentsCount"))
            muts = d.get("mutations")
            if isinstance(muts, list):
                for m in muts:
                    if not isinstance(m, dict):
                        continue
                    ek = str(m.get("entityKey") or "")
                    pl = m.get("payload") or {}
                    if ek and isinstance(pl, dict):
                        if "commentEntityPayload" in pl:
                            payloads_by_key[ek] = pl["commentEntityPayload"]

        seen = set()
        for ek, cep in payloads_by_key.items():
            props = cep.get("properties") or {}
            author_obj = cep.get("author") or {}
            toolbar = cep.get("toolbar") or {}
            cid = str(props.get("commentId") or ek).strip()
            if not cid or cid in seen:
                continue
            seen.add(cid)
            text = _clean_text(props.get("content"))
            if not text:
                continue
            comments.append(
                {
                    "id": cid,
                    "author": str(author_obj.get("displayName") or "Utente"),
                    "author_id": str(author_obj.get("channelId") or ""),
                    "avatar_url": str(author_obj.get("avatarThumbnailUrl") or ""),
                    "text": text,
                    "published_text": str(props.get("publishedTime") or ""),
                    "likes_text": str(toolbar.get("likeCountNotliked") or toolbar.get("likeCountLiked") or ""),
                    "reply_count": int(re.sub(r"[^\d]", "", str(toolbar.get("replyCount") or "0")) or 0),
                }
            )

        # Fallback legacy commentRenderer
        if not comments:
            for d in _walk_dicts(cdata):
                cr = d.get("commentRenderer")
                if not isinstance(cr, dict):
                    continue
                cid = str(cr.get("commentId") or "").strip()
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                comments.append(
                    {
                        "id": cid,
                        "author": _clean_text(cr.get("authorText")),
                        "author_id": str(((cr.get("authorEndpoint") or {}).get("browseEndpoint") or {}).get("browseId") or ""),
                        "avatar_url": _pick_thumb(cr.get("authorThumbnail")),
                        "text": _clean_text(cr.get("contentText")),
                        "published_text": _clean_text(cr.get("publishedTimeText")),
                        "likes_text": _clean_text(cr.get("voteCount")),
                        "reply_count": int(cr.get("replyCount") or 0),
                    }
                )
        return comments[:60], total_text

    def get_comment_replies(self, video_id: str, comment_id: str, continuation: str = "") -> Dict[str, Any]:
        if not continuation:
            return {"ok": True, "video_id": video_id, "comment_id": comment_id, "replies": [], "continuation": ""}
        cdata = self._innertube_post("next", {"continuation": continuation}, client_kind="WEB", use_auth=True, timeout=12.0)
        replies, _ = self._parse_comments_payload(cdata)
        return {"ok": True, "video_id": video_id, "comment_id": comment_id, "replies": replies, "continuation": ""}

    def post_comment(self, video_id: str, text: str) -> Dict[str, Any]:
        if not self._is_authenticated():
            raise RuntimeError("Accedi al tuo account YouTube per pubblicare un commento.")
        msg = str(text or "").strip()
        if not msg:
            raise ValueError("Il commento non puÃ² essere vuoto.")
        # Ottieni createCommentParams da /next
        nxt = self._innertube_post("next", {"videoId": video_id}, client_kind="WEB", use_auth=True, timeout=12.0)
        params = ""
        for d in _walk_dicts(nxt):
            ep = d.get("createCommentEndpoint")
            if isinstance(ep, dict) and ep.get("createCommentParams"):
                params = str(ep["createCommentParams"])
                break
        if not params:
            raise RuntimeError("Impossibile ottenere i parametri per commentare su questo video (usa login Cookie).")
        self._innertube_post(
            "comment/create_comment",
            {"commentText": msg, "createCommentParams": params},
            client_kind="WEB",
            use_auth=True,
        )
        auth = self.get_auth_status()
        return {
            "ok": True,
            "comment": {
                "id": f"local_{int(time.time()*1000)}",
                "author": auth.get("account_name") or "Tu",
                "author_id": "",
                "avatar_url": auth.get("account_avatar") or "",
                "text": msg,
                "published_text": "Adesso",
                "likes_text": "0",
                "is_own": True,
            },
        }

    # --- Azioni locali (Iscrizioni, Playlist, Cronologia, Impostazioni) ---
    def toggle_subscription(self, channel: Dict[str, Any]) -> Dict[str, Any]:
        cid = str((channel or {}).get("id") or "").strip()
        if not cid:
            raise ValueError("ID canale mancante.")
        with self._lock:
            subs = list(self._store.get("subscriptions") or [])
            exists = any(str(c.get("id") or "") == cid for c in subs)
            if exists:
                subs = [c for c in subs if str(c.get("id") or "") != cid]
                subscribed = False
            else:
                entry = {
                    "id": cid,
                    "name": str(channel.get("name") or cid),
                    "handle": str(channel.get("handle") or ""),
                    "avatar_url": str(channel.get("avatar_url") or ""),
                    "subscribers_text": str(channel.get("subscribers_text") or ""),
                    "added_at": int(time.time()),
                }
                subs.insert(0, entry)
                subscribed = True
            self._store["subscriptions"] = subs
        self._save_store()
        if self._is_authenticated():
            try:
                ep = "subscription/subscribe" if subscribed else "subscription/unsubscribe"
                self._innertube_post(ep, {"channelIds": [cid]}, client_kind="WEB", use_auth=True, timeout=8.0)
            except Exception:
                pass
        return {"ok": True, "subscribed": subscribed, "subscriptions": subs}

    def create_playlist(self, name: str) -> Dict[str, Any]:
        n = str(name or "").strip()
        if not n:
            raise ValueError("Nome playlist non valido.")
        pl = {"id": f"pl_{uuid.uuid4().hex[:10]}", "name": n[:80], "videos": [], "created_at": int(time.time())}
        with self._lock:
            pls = list(self._store.get("playlists") or [])
            pls.insert(0, pl)
            self._store["playlists"] = pls
        self._save_store()
        return {"ok": True, "playlist": pl, "playlists": pls}

    def delete_playlist(self, playlist_id: str) -> Dict[str, Any]:
        pid = str(playlist_id or "").strip()
        with self._lock:
            pls = [p for p in (self._store.get("playlists") or []) if str(p.get("id") or "") != pid]
            self._store["playlists"] = pls
        self._save_store()
        return {"ok": True, "playlists": pls}

    def toggle_playlist_video(self, playlist_id: str, video: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(playlist_id or "").strip()
        vid = str((video or {}).get("id") or "").strip()
        if not pid or not vid:
            raise ValueError("Playlist o video non valido.")
        added = False
        with self._lock:
            pls = list(self._store.get("playlists") or [])
            for p in pls:
                if str(p.get("id") or "") == pid:
                    vids = list(p.get("videos") or [])
                    if any(str(v.get("id") or "") == vid for v in vids):
                        vids = [v for v in vids if str(v.get("id") or "") != vid]
                        added = False
                    else:
                        vids.insert(0, dict(video))
                        added = True
                    p["videos"] = vids
                    break
            self._store["playlists"] = pls
        self._save_store()
        return {"ok": True, "added": added, "playlists": pls}

    def clear_history(self, video_id: str = "") -> Dict[str, Any]:
        vid = str(video_id or "").strip()
        with self._lock:
            if vid:
                hist = [h for h in (self._store.get("history") or []) if str(h.get("id") or "") != vid]
            else:
                hist = []
            self._store["history"] = hist
        self._save_store()
        return {"ok": True, "history": hist}

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            st = dict(self._store.get("settings") or DEFAULT_YT_SETTINGS)
            for k in DEFAULT_YT_SETTINGS:
                if k in (patch or {}):
                    st[k] = patch[k]
            self._store["settings"] = st
        self._save_store()
        return {"ok": True, "settings": st}

    def report_playback(self, video_id: str, pos_sec: int = 0) -> Dict[str, Any]:
        vid = str(video_id or "").strip()
        if vid and pos_sec > 0:
            with self._lock:
                for h in (self._store.get("history") or []):
                    if str(h.get("id") or "") == vid:
                        h["progress_sec"] = int(pos_sec)
                        h["watched_at"] = int(time.time())
                        break
            self._save_store()
        return {"ok": True, "reported": False}
