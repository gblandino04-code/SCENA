"""Server HTTP locale SCENA su 127.0.0.1 con porta effimera casuale e autenticazione a token segreto."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import queue
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .account_sync import AccountSyncError, AccountSyncManager
from .manga_service import MangaService, build_injected_tracker_script, load_manga_sites_registry
from .bookmarks import BookmarkManager
from .cast_manager import CastManager
from .config import (
    CONFIG_SCHEMA_VERSION,
    CORE_VERSION,
    DATA_DIR,
    DEFAULT_WP_LINK_BASE_URL,
    PROJECT_ROOT,
    SETTINGS_SCHEMA,
    WATCHPARTY_PROTOCOL,
    api_error,
    apply_settings_patch,
    assert_python_312,
    ensure_vendor_paths,
    get_public_settings_schema,
    load_local_config,
    reset_settings_section,
    save_local_config,
)
from .hls_utils import rewrite_m3u8_for_proxy
from .module_manager import ModuleError, ModuleManager, compare_semver
from .skip_segments import get_skip_segments
from .watch_history import WatchHistoryManager
from .watch_party import ScenaWatchPartySession, parse_custom_broker
from .youtube_service import YouTubeMobileService


def _public_custom_broker(raw: Any) -> Dict[str, Any]:
    try:
        prof = parse_custom_broker(raw)
    except Exception:
        prof = None
    if not prof:
        return {"host": "", "port": 8883, "username": "", "has_password": False}
    ep = (prof.get("endpoints") or (("tls", 8883, ""),))[0]
    return {
        "host": str(prof.get("host") or ""),
        "port": int(ep[1] or 8883),
        "username": str(prof.get("username") or ""),
        "has_password": bool(prof.get("password")),
    }


def _trim_live_m3u8_tail(m3u8_text: str, keep_segments: int = 3) -> str:
    """Taglia una playlist HLS live (senza ENDLIST) agli ultimi N segmenti per latenza stile Twixy."""
    if not m3u8_text or "#EXT-X-ENDLIST" in m3u8_text or "#EXT-X-STREAM-INF" in m3u8_text:
        return m3u8_text
    lines = m3u8_text.splitlines()
    header: List[str] = []
    segments: List[List[str]] = []
    pending_tags: List[str] = []
    media_seq = 0
    has_media_seq = False
    in_segments = False

    for ln in lines:
        s = ln.strip()
        if not in_segments:
            if s.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                has_media_seq = True
                try:
                    media_seq = int(s.split(":", 1)[1].strip())
                except Exception:
                    media_seq = 0
                header.append(ln)
                continue
            if s.startswith(("#EXTINF:", "#EXT-X-PROGRAM-DATE-TIME:", "#EXT-X-DISCONTINUITY", "#EXT-X-DATERANGE:")):
                in_segments = True
                pending_tags.append(ln)
            elif s and not s.startswith("#"):
                in_segments = True
                segments.append([ln])
            else:
                header.append(ln)
        else:
            if s.startswith("#"):
                pending_tags.append(ln)
            elif s:
                pending_tags.append(ln)
                segments.append(pending_tags)
                pending_tags = []

    if len(segments) <= keep_segments:
        return m3u8_text

    drop = len(segments) - keep_segments
    kept = segments[-keep_segments:]
    new_seq = media_seq + drop
    out_header: List[str] = []
    for h in header:
        if h.strip().startswith("#EXT-X-MEDIA-SEQUENCE:"):
            out_header.append(f"#EXT-X-MEDIA-SEQUENCE:{new_seq}")
        else:
            out_header.append(h)
    if not has_media_seq:
        out_header.append(f"#EXT-X-MEDIA-SEQUENCE:{new_seq}")

    out: List[str] = list(out_header)
    for seg in kept:
        out.extend(seg)
    if pending_tags:
        out.extend(pending_tags)
    return "\n".join(out) + "\n"


class _DaemonHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True



_SC_EXTRA_CACHE: Dict[int, Tuple[float, List[Dict[str, Any]], List[Dict[str, str]]]] = {}


def _search_yt_trailer_fallback(title: str, year: str = "", is_tv: bool = False) -> List[Dict[str, str]]:
    clean = str(title or "").strip()
    if not clean:
        return []
    kind_it = "serie tv" if is_tv else "film"
    queries = [
        f"{clean} {year} trailer italiano".strip(),
        f"{clean} {kind_it} official trailer".strip(),
    ]
    found: List[Dict[str, str]] = []
    seen = set()
    for q in queries:
        if len(found) >= 2:
            break
        try:
            r = requests.get(
                f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}",
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
                    "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
                },
                timeout=4.5,
            )
            if r.status_code != 200 or not r.text:
                continue
            vr_matches = re.findall(
                r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})".*?"title":\{"runs":\[\{"text":"([^"]{1,160})"',
                r.text,
            )
            for vid, vtitle in vr_matches:
                if vid in seen:
                    continue
                t_low = vtitle.lower()
                if "trailer" in t_low or "teaser" in t_low or clean.lower()[:5] in t_low:
                    seen.add(vid)
                    clean_vt = vtitle.encode("utf-8").decode("unicode_escape", errors="ignore")
                    found.append({"youtube_id": vid, "name": clean_vt or "Trailer"})
                    if len(found) >= 2:
                        break
            if not found:
                for vid in re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', r.text):
                    if vid not in seen:
                        seen.add(vid)
                        found.append({"youtube_id": vid, "name": "Trailer"})
                        if len(found) >= 2:
                            break
        except Exception:
            continue
    return found


def _enrich_sc_title_detail(sc_client: Any, title_id: int, slug: str, res: Dict[str, Any]) -> Dict[str, Any]:
    """Garantisce correlati e trailer anche se il modulo movies_tv installato e una versione precedente."""
    if not isinstance(res, dict) or not isinstance(res.get("title"), dict):
        return res
    title_obj = res["title"]
    has_rel = isinstance(title_obj.get("related"), list) and len(title_obj["related"]) > 0
    has_tr = isinstance(title_obj.get("trailers"), list) and len(title_obj["trailers"]) > 0
    if has_rel and has_tr:
        return res

    now_m = time.monotonic()
    cached = _SC_EXTRA_CACHE.get(int(title_id))
    if cached and (now_m - cached[0]) < 600.0:
        if not has_rel and cached[1]:
            title_obj["related"] = cached[1]
            has_rel = True
        if not has_tr and cached[2]:
            title_obj["trailers"] = cached[2]
            has_tr = True
        if has_rel and has_tr:
            return res

    media_type = str(title_obj.get("type") or "movie")

    if not has_rel:
        related: List[Dict[str, Any]] = []
        seen_ids = {int(title_id)}
        if callable(getattr(sc_client, "get_archive", None)):
            genres = title_obj.get("genres") or []
            first_genre = str(genres[0]).strip() if genres else ""
            genre_arg = first_genre
            if first_genre and callable(getattr(sc_client, "get_filters", None)):
                try:
                    flts = sc_client.get_filters(force=False)
                    for g in flts.get("genres") or []:
                        if str(g.get("name") or "").strip().lower() == first_genre.lower():
                            genre_arg = str(g.get("id") or first_genre)
                            break
                except Exception:
                    pass
            for g_try in ([genre_arg, ""] if genre_arg else [""]):
                try:
                    arch = sc_client.get_archive(media_type=media_type, genre=g_try, limit=20)
                    for it in arch.get("titles") or []:
                        rid = int(it.get("id") or 0)
                        if rid and rid not in seen_ids:
                            seen_ids.add(rid)
                            related.append(it)
                            if len(related) >= 18:
                                break
                    if related:
                        break
                except Exception:
                    continue
        if not related and callable(getattr(sc_client, "get_home", None)):
            try:
                hm = sc_client.get_home()
                for sl in hm.get("sliders") or []:
                    for it in sl.get("titles") or []:
                        rid = int(it.get("id") or 0)
                        if rid and rid not in seen_ids and str(it.get("type") or "") == media_type:
                            seen_ids.add(rid)
                            related.append(it)
                            if len(related) >= 18:
                                break
                    if len(related) >= 18:
                        break
            except Exception:
                pass
        if related:
            title_obj["related"] = related

    if not has_tr:
        rel_year = ""
        m_yr = re.search(r"(\d{4})", str(title_obj.get("release_date") or title_obj.get("last_air_date") or ""))
        if m_yr:
            rel_year = m_yr.group(1)
        tr_list = _search_yt_trailer_fallback(
            str(title_obj.get("name") or slug.replace("-", " ")),
            year=rel_year,
            is_tv=(media_type == "tv"),
        )
        if tr_list:
            title_obj["trailers"] = tr_list

    _SC_EXTRA_CACHE[int(title_id)] = (
        now_m,
        list(title_obj.get("related") or []),
        list(title_obj.get("trailers") or []),
    )
    return res


_TW_COVER_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_TW_COVER_LOCK = threading.Lock()
_TW_COVER_TTL_SEC = 120.0
_TW_PUBLIC_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
_TW_PLACEHOLDER_RE = re.compile(r"404_preview|404_processing|/_404/|ttv-static/404", re.I)


def _tw_valid_img(url: Any) -> str:
    """Scarta le immagini segnaposto di Twitch (riquadro grigio con la telecamera, VOD in elaborazione)."""
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return ""
    if _TW_PLACEHOLDER_RE.search(u):
        return ""
    return u


def _tw_gql_call(adapter: Any, query: str) -> Dict[str, Any]:
    gql_fn = getattr(adapter, "_gql", None) if adapter is not None else None
    if callable(gql_fn):
        try:
            res = gql_fn(query, use_auth=False)
        except TypeError:
            res = gql_fn(query)
        return res if isinstance(res, dict) else {}
    resp = requests.post(
        "https://gql.twitch.tv/gql",
        json={"query": query},
        headers={"Client-Id": _TW_PUBLIC_CLIENT_ID},
        timeout=8,
    )
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, dict) else {}


def _twitch_covers_lookup(adapter: Any, raw_items: Any) -> Dict[str, Any]:
    """Copertine aggiornate per le card Twitch della Home e avatar dei canali per i Bookmark.

    Per ogni voce {key, login, vod_id}:
      1. VOD noto con miniatura reale (personalizzata dal creator o automatica);
      2. canale in live → anteprima attuale (con cache-buster a 5 minuti);
      3. canale offline → miniatura dell'ultima trasmissione (il VOD della live appena finita);
      4. immagine offline del canale.
    Restituisce sempre anche avatar_url, così il frontend può mostrare la foto profilo
    al posto del riquadro grigio generico o delle iniziali.
    """
    items: List[Dict[str, str]] = []
    for raw in (raw_items or [])[:40]:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("key") or "").strip()
        login = re.sub(r"[^a-z0-9_]", "", str(raw.get("login") or "").strip().lower())
        vod_id = re.sub(r"[^0-9]", "", str(raw.get("vod_id") or ""))
        if not key or (not login and not vod_id):
            continue
        items.append({"key": key, "login": login, "vod_id": vod_id})
    if not items:
        return {"ok": True, "covers": {}}

    now = time.time()
    bucket = int(now // 300)
    logins = sorted({it["login"] for it in items if it["login"]})
    vod_ids = sorted({it["vod_id"] for it in items if it["vod_id"]})

    user_info: Dict[str, Dict[str, Any]] = {}
    vod_info: Dict[str, Dict[str, Any]] = {}
    missing_users: List[str] = []
    missing_vods: List[str] = []
    with _TW_COVER_LOCK:
        for lg in logins:
            hit = _TW_COVER_CACHE.get(f"u:{lg}")
            if hit and now - hit[0] < _TW_COVER_TTL_SEC:
                user_info[lg] = hit[1]
            else:
                missing_users.append(lg)
        for vid in vod_ids:
            hit = _TW_COVER_CACHE.get(f"v:{vid}")
            if hit and now - hit[0] < _TW_COVER_TTL_SEC:
                vod_info[vid] = hit[1]
            else:
                missing_vods.append(vid)

    def _build_query(full: bool, ulist: List[str], vlist: List[str]) -> str:
        parts: List[str] = []
        for i, lg in enumerate(ulist):
            extra = (
                " offlineImageURL videos(first: 1, type: ARCHIVE, sort: TIME) {"
                " edges { node { id previewThumbnailURL(width: 640, height: 360) } } }"
                if full
                else ""
            )
            parts.append(
                f'u{i}: user(login: "{lg}") {{ id login displayName profileImageURL(width: 150)'
                f" stream {{ id previewImageURL(width: 640, height: 360) }}{extra} }}"
            )
        for i, vid in enumerate(vlist):
            parts.append(
                f'v{i}: video(id: "{vid}") {{ id previewThumbnailURL(width: 640, height: 360)'
                f" owner {{ login displayName profileImageURL(width: 150) }} }}"
            )
        return "query { " + " ".join(parts) + " }"

    if missing_users or missing_vods:
        for start in range(0, max(len(missing_users), len(missing_vods)), 20):
            ulist = missing_users[start : start + 20]
            vlist = missing_vods[start : start + 20]
            if not ulist and not vlist:
                continue
            data: Dict[str, Any] = {}
            for full in (True, False):
                try:
                    resp = _tw_gql_call(adapter, _build_query(full, ulist, vlist))
                    d = resp.get("data") if isinstance(resp, dict) else None
                    if isinstance(d, dict) and d:
                        data = d
                        break
                except Exception:
                    continue
            stamp = time.time()
            for i, lg in enumerate(ulist):
                node = data.get(f"u{i}")
                if not isinstance(node, dict):
                    continue
                stream = node.get("stream") if isinstance(node.get("stream"), dict) else None
                last_vod = ""
                edges = ((node.get("videos") or {}).get("edges") or []) if isinstance(node.get("videos"), dict) else []
                if edges and isinstance(edges[0], dict):
                    last_vod = _tw_valid_img((edges[0].get("node") or {}).get("previewThumbnailURL"))
                info = {
                    "login": str(node.get("login") or lg).lower(),
                    "display_name": str(node.get("displayName") or lg),
                    "avatar_url": _tw_valid_img(node.get("profileImageURL")),
                    "is_live": bool(stream),
                    "live_preview": _tw_valid_img((stream or {}).get("previewImageURL")),
                    "last_vod_thumb": last_vod,
                    "offline_image": _tw_valid_img(node.get("offlineImageURL")),
                }
                user_info[lg] = info
                with _TW_COVER_LOCK:
                    _TW_COVER_CACHE[f"u:{lg}"] = (stamp, info)
            for i, vid in enumerate(vlist):
                node = data.get(f"v{i}")
                if not isinstance(node, dict):
                    continue
                owner = node.get("owner") if isinstance(node.get("owner"), dict) else {}
                info = {
                    "thumb": _tw_valid_img(node.get("previewThumbnailURL")),
                    "owner_login": str(owner.get("login") or "").lower(),
                    "owner_display": str(owner.get("displayName") or ""),
                    "owner_avatar": _tw_valid_img(owner.get("profileImageURL")),
                }
                vod_info[vid] = info
                with _TW_COVER_LOCK:
                    _TW_COVER_CACHE[f"v:{vid}"] = (stamp, info)
        with _TW_COVER_LOCK:
            if len(_TW_COVER_CACHE) > 600:
                for k in sorted(_TW_COVER_CACHE, key=lambda k: _TW_COVER_CACHE[k][0])[:300]:
                    _TW_COVER_CACHE.pop(k, None)

    covers: Dict[str, Dict[str, Any]] = {}
    for it in items:
        u = user_info.get(it["login"]) if it["login"] else None
        v = vod_info.get(it["vod_id"]) if it["vod_id"] else None
        cover, kind = "", ""
        if v and v.get("thumb"):
            cover, kind = v["thumb"], "vod"
        elif u and u.get("is_live") and u.get("live_preview"):
            sep = "&" if "?" in u["live_preview"] else "?"
            cover, kind = f'{u["live_preview"]}{sep}t={bucket}', "live"
        elif u and u.get("last_vod_thumb"):
            cover, kind = u["last_vod_thumb"], "vod"
        elif u and u.get("offline_image"):
            cover, kind = u["offline_image"], "offline"
        covers[it["key"]] = {
            "cover_url": cover,
            "kind": kind,
            "is_live": bool(u and u.get("is_live")),
            "avatar_url": (u or {}).get("avatar_url") or (v or {}).get("owner_avatar") or "",
            "login": (u or {}).get("login") or (v or {}).get("owner_login") or it["login"],
            "display_name": (u or {}).get("display_name") or (v or {}).get("owner_display") or "",
        }
    return {"ok": True, "covers": covers}


class ScenaBackendServer:
    """Backend autenticato su 127.0.0.1:0 condiviso tra Electron e i motori locali."""

    def __init__(self, secret_token: str, host: str = "127.0.0.1", port: int = 0) -> None:
        if not secret_token or len(secret_token) < 16:
            raise ValueError("SCENA_BACKEND_TOKEN obbligatorio (minimo 16 caratteri).")
        self.python_version = assert_python_312()
        ensure_vendor_paths()

        self.secret_token = secret_token
        self.host = host
        self.port = port
        self.media_port: int = 0
        self.server: Optional[_DaemonHTTPServer] = None
        self.media_server: Optional[_DaemonHTTPServer] = None
        self._sse_lock = threading.Lock()
        self._wp_sse_clients: List["queue.Queue[Dict[str, Any]]"] = []
        self._img_lock = threading.Lock()
        self._img_cache: Dict[str, Tuple[bytes, str]] = {}
        self._img_neg_cache: Dict[str, float] = {}
        self._img_disk_dir = DATA_DIR / "sport_http_logos"
        self._proxy_tls = threading.local()

        self.module_manager = ModuleManager()
        self._yt_Core = YouTubeMobileService()
        self._yt_override_ver = ""
        self._yt_override_svc: Optional[Any] = None
        self._yt_active_desc = ""
        self.watch_history = WatchHistoryManager()
        self.bookmarks = BookmarkManager(
            lambda: self.module_manager.get_adapter("movies_tv"),
            lambda: self.module_manager.get_adapter("anime"),
            twitch_client=lambda: self.module_manager.get_adapter("twitch"),
        )
        self.manga_service = MangaService()
        self.account_sync = AccountSyncManager(self.bookmarks, manga_service=self.manga_service)
        self.manga_service.set_sync_listener(lambda: self.account_sync._schedule_debounced_sync())
        self.bookmarks.set_sync_listener(
            lambda op, item: (
                self.account_sync.enqueue_bookmark_tombstone(item)
                if op == "delete"
                else self.account_sync.enqueue_bookmark_upsert(item)
            )
        )
        self.wp_session = ScenaWatchPartySession(on_event=self._broadcast_wp_event)
        self.cast_manager = CastManager(self.base_url, self.secret_token)
        self._catalog_stop_ev = threading.Event()
        self._catalog_thread: Optional[threading.Thread] = None
        _ = self.youtube_mobile

    def _log_youtube_impl(self, source: str, version: str, path_str: str) -> None:
        desc = f"{source}:{version}:{path_str}"
        if self._yt_active_desc != desc:
            self._yt_active_desc = desc
            print(f"[SCENA][YouTube] active={source} version={version} path={path_str}", file=sys.stderr, flush=True)

    @property
    def youtube_mobile(self) -> Any:
        """Usa youtube_service.py dallo zip Store solo se la sua versione è >= Core, altrimenti il Core."""
        core_ver = str(getattr(self._yt_Core, "SERVICE_VERSION", "") or "1.0.13").strip()
        core_path = str(Path(__file__).with_name("youtube_service.py"))
        try:
            ydir = self.module_manager.get_active_dir("youtube")
            ymf = self.module_manager.get_manifest("youtube")
            yver = str((ymf or {}).get("version") or "").strip()
            override_file = (ydir / "youtube_service.py") if ydir else None
            if (
                ydir
                and yver
                and override_file is not None
                and override_file.is_file()
                and compare_semver(yver, core_ver) >= 0
            ):
                if self._yt_override_ver != yver or self._yt_override_svc is None:
                    import importlib.util
                    spec = importlib.util.spec_from_file_location(
                        f"scena_yt_mod_{yver.replace('.', '_')}",
                        str(override_file),
                    )
                    if spec and spec.loader:
                        mod = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(mod)
                        cls = getattr(mod, "YouTubeMobileService", None)
                        if callable(cls):
                            self._yt_override_svc = cls()
                            self._yt_override_ver = yver
                if self._yt_override_svc is not None:
                    eff_ver = str(getattr(self._yt_override_svc, "SERVICE_VERSION", "") or yver)
                    self._log_youtube_impl("store", eff_ver, str(override_file))
                    return self._yt_override_svc
            else:
                self._yt_override_svc = None
                self._yt_override_ver = ""
        except Exception as exc:
            print(f"[SCENA][YouTube] store override check failed, fallback to core: {exc}", file=sys.stderr, flush=True)
            self._yt_override_svc = None
            self._yt_override_ver = ""
        self._log_youtube_impl("core", core_ver, core_path)
        return self._yt_Core

    def check_github_core_update(self, platform: str = "", current_version: str = "") -> Dict[str, Any]:
        """Controlla su GitHub Releases se esiste una nuova versione SCENA per Android (.apk) o iOS (.ipa)."""
        plat = str(platform or os.environ.get("SCENA_MOBILE") or "").strip().lower()
        cur_raw = str(current_version or CORE_VERSION or "2.3.1").strip().lstrip("v")
        cur = cur_raw if re.match(r"^\d+\.\d+\.\d+", cur_raw) else str(CORE_VERSION or "2.3.1").lstrip("v")
        try:
            r = requests.get(
                "https://api.github.com/repos/gblandino04-code/SCENA/releases/latest",
                headers={"User-Agent": f"SCENA/{cur}", "Accept": "application/vnd.github+json"},
                timeout=10.0,
            )
            if r.status_code != 200:
                return {"ok": True, "status": "idle", "currentVersion": cur, "message": f"GitHub HTTP {r.status_code}"}
            rel = r.json()
            tag = str(rel.get("tag_name") or "").strip().lstrip("v")
            if not re.match(r"^\d+\.\d+\.\d+$", tag) or compare_semver(tag, cur) <= 0:
                return {
                    "ok": True,
                    "status": "up-to-date",
                    "currentVersion": cur,
                    "availableVersion": tag or cur,
                    "message": f"SCENA è già aggiornata (v{cur}).",
                }
            assets = rel.get("assets") or []
            dl_url = str(rel.get("html_url") or "https://github.com/gblandino04-code/SCENA/releases/latest")
            asset_name = ""
            asset_size = 0
            want_ext = ".ipa" if plat == "ios" else (".apk" if plat == "android" else "")
            if want_ext:
                for a in assets:
                    name = str((a or {}).get("name") or "")
                    if name.lower().endswith(want_ext) and a.get("browser_download_url"):
                        dl_url = str(a["browser_download_url"])
                        asset_name = name
                        asset_size = int((a or {}).get("size") or 0)
                        break
            return {
                "ok": True,
                "status": "available",
                "currentVersion": cur,
                "availableVersion": tag,
                "releaseName": str(rel.get("name") or f"v{tag}"),
                "releaseDate": str(rel.get("published_at") or ""),
                "releaseNotes": str(rel.get("body") or "").strip()[:2000],
                "downloadUrl": dl_url,
                "assetName": asset_name,
                "assetSize": asset_size,
                "message": f"Nuova versione v{tag} disponibile su GitHub Releases.",
            }
        except Exception as exc:
            return {"ok": True, "status": "error", "currentVersion": cur, "message": str(exc)}

    @property
    def sc_client(self) -> Any:
        ad = self.module_manager.get_adapter("movies_tv")
        if ad is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Film & Serie TV dallo Store.")
        return ad

    @property
    def au_client(self) -> Any:
        ad = self.module_manager.get_adapter("anime")
        if ad is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Anime dallo Store.")
        return ad

    @property
    def twitch_adapter(self) -> Any:
        b = self.module_manager.get_adapter("twitch")
        if b is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Twitch dallo Store.")
        return getattr(b, "adapter", b)

    @property
    def twitch_chat(self) -> Any:
        b = self.module_manager.get_adapter("twitch")
        if b is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Twitch dallo Store.")
        return b.chat

    @property
    def sport_adapter(self) -> Any:
        ad = self.module_manager.get_adapter("sport")
        if ad is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Sport dallo Store.")
        return ad

    def _safe_sc_domain(self) -> str:
        ad = self.module_manager.get_adapter("movies_tv")
        if ad is not None:
            return str(getattr(ad, "domain", "") or "")
        return str(load_local_config().get("streaming_community_domain") or "")

    def _safe_source_health(self, mod_id: str, fallback_name: str) -> Dict[str, Any]:
        if not self.module_manager.is_installed(mod_id):
            return {"ok": False, "engine": f"{fallback_name} (non installato)", "installed": False}
        ad = self.module_manager.get_adapter(mod_id)
        if ad is not None and callable(getattr(ad, "health", None)):
            try:
                res = ad.health()
                if isinstance(res, dict):
                    return {**res, "installed": True}
            except Exception as exc:
                return {"ok": False, "engine": fallback_name, "error": str(exc), "installed": True}
        return {"ok": True, "engine": fallback_name, "installed": True}

    def _start_catalog_poller(self) -> None:
        if self._catalog_thread and self._catalog_thread.is_alive():
            return
        self._catalog_stop_ev.clear()

        def _loop() -> None:
            while not self._catalog_stop_ev.is_set():
                try:
                    self.module_manager.fetch_catalog(force=True)
                except Exception:
                    pass
                self._catalog_stop_ev.wait(timeout=21600.0)

        self._catalog_thread = threading.Thread(target=_loop, daemon=True)
        self._catalog_thread.start()

    def _get_proxy_http(self) -> requests.Session:
        """Restituisce una Session thread-local dedicata (evita corruzione pool urllib3 tra thread concorrenti)."""
        sess = getattr(self._proxy_tls, "session", None)
        if sess is None:
            sess = requests.Session()
            try:
                retry_cfg = Retry(
                    total=2,
                    connect=2,
                    read=1,
                    backoff_factor=0.15,
                    status_forcelist=(502, 503, 504),
                    allowed_methods=frozenset(["GET", "HEAD"]),
                    raise_on_status=False,
                )
                adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=retry_cfg)
            except Exception:
                adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
            sess.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            })
            self._proxy_tls.session = sess
        return sess

    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def media_base_url(self) -> str:
        p = self.media_port or self.port
        return f"http://{self.host}:{p}"

    def _broadcast_wp_event(self, evt: Dict[str, Any]) -> None:
        payload = {
            "event": evt,
            "state": self.wp_session.get_state(),
        }
        with self._sse_lock:
            dead: List[queue.Queue] = []
            for q in self._wp_sse_clients:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                try:
                    self._wp_sse_clients.remove(q)
                except ValueError:
                    pass

    def _add_wp_sse_client(self) -> "queue.Queue[Dict[str, Any]]":
        q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=64)
        with self._sse_lock:
            self._wp_sse_clients.append(q)
        return q

    def _remove_wp_sse_client(self, q: "queue.Queue[Dict[str, Any]]") -> None:
        with self._sse_lock:
            try:
                self._wp_sse_clients.remove(q)
            except ValueError:
                pass

    def _verify_token(self, headers: Any, qs: Dict[str, Any]) -> bool:
        hdr_tok = str(headers.get("X-Scena-Token") or "").strip()
        qs_tok = str((qs.get("token") or [""])[0]).strip()
        cand = hdr_tok or qs_tok
        return bool(cand) and hmac.compare_digest(cand, self.secret_token)

    def _build_hls_proxy_url(self, upstream_url: str, referer: str = "", origin: str = "", live_edge: bool = False) -> str:
        params = {
            "url": upstream_url,
            "referer": referer,
            "origin": origin,
            "token": self.secret_token,
        }
        if live_edge:
            params["live_edge"] = "1"
        return f"{self.media_base_url()}/api/v1/proxy/hls?" + urllib.parse.urlencode(params)

    def _build_media_proxy_url(self, upstream_url: str, referer: str = "", origin: str = "") -> str:
        return f"{self.media_base_url()}/api/v1/proxy/media?" + urllib.parse.urlencode({
            "url": upstream_url,
            "referer": referer,
            "origin": origin,
            "token": self.secret_token,
        })

    def _build_image_proxy_url(self, raw_url: str, referer: str = "") -> str:
        val = str(raw_url or "").strip()
        if not val or val.startswith("data:"):
            return val
        if val.startswith("clean:"):
            rel = val[len("clean:") :].lstrip("/")
            if not rel:
                return ""
            return f"{self.media_base_url()}/api/v1/sport/logo?" + urllib.parse.urlencode({
                "rel": rel,
                "token": self.secret_token,
            })
        if "/api/v1/proxy/image?" in val or "/api/v1/sport/logo?" in val:
            return val
        normalized = self.sport_adapter.normalize_logo_url(val)
        if not normalized.startswith(("http://", "https://")):
            return ""
        return f"{self.media_base_url()}/api/v1/proxy/image?" + urllib.parse.urlencode({
            "url": normalized,
            "referer": referer or f"{self.sport_adapter.get_site_origin()}/",
            "token": self.secret_token,
        })

    def _wrap_sport_match_images(self, match_obj: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(match_obj)
        ref = f"{self.sport_adapter.get_site_origin()}/"
        for field in ("home_logo", "away_logo", "league_logo", "country_flag", "home_flag", "away_flag"):
            if out.get(field):
                out[field] = self._build_image_proxy_url(str(out[field]), referer=ref)
        return out

    def _serialize_settings(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"config_schema_version": int(cfg.get("config_schema_version") or CONFIG_SCHEMA_VERSION)}
        for key, spec in SETTINGS_SCHEMA.items():
            if spec.get("scope") == "secret" or str(spec.get("section", "")).endswith("_internal"):
                continue
            out[key] = cfg.get(key, spec["default"])
        out["streaming_community_domain"] = self._safe_sc_domain()
        out["watch_party_custom_broker"] = _public_custom_broker(cfg.get("watch_party_custom_broker"))
        out["history_enabled"] = self.watch_history.get_enabled_map()
        return out

    def _start_sport_prewarm(self) -> None:
        cfg = load_local_config()
        if not bool(cfg.get("sport_prewarm_on_startup", True)):
            return
        if not self.module_manager.is_installed("sport"):
            return

        def _worker() -> None:
            time.sleep(1.0)
            try:
                ad = self.module_manager.get_adapter("sport")
                if ad is not None and callable(getattr(ad, "prewarm", None)):
                    ad.prewarm()
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True, name="scena-sport-prewarm").start()

    def _get_sport_cache_status(self) -> Dict[str, Any]:
        stats = {
            "logos_lookup_bytes": 0,
            "logos_lookup_entries": 0,
            "logos_http_bytes": 0,
            "logos_http_files": 0,
            "logos_total_bytes": 0,
            "data_bytes": 0,
            "data_matches": 0,
            "updated_at": 0,
            "live_updated_at": 0,
        }
        try:
            ad = self.module_manager.get_adapter("sport")
            if ad is not None and callable(getattr(ad, "get_cache_stats", None)):
                stats.update(ad.get_cache_stats())
        except Exception:
            pass
        try:
            if self._img_disk_dir.is_dir():
                files = [f for f in self._img_disk_dir.iterdir() if f.is_file() and not f.name.endswith(".meta")]
                stats["logos_http_files"] = len(files)
                stats["logos_http_bytes"] = sum(f.stat().st_size for f in files)
        except Exception:
            pass
        stats["logos_total_bytes"] = int(stats.get("logos_lookup_bytes", 0)) + int(stats.get("logos_http_bytes", 0))
        return {"ok": True, **stats}

    def _clear_sport_cache(self, target: str = "all") -> Dict[str, Any]:
        tgt = str(target or "all").strip().lower()
        try:
            ad = self.module_manager.get_adapter("sport")
            if ad is not None and callable(getattr(ad, "clear_cache", None)):
                ad.clear_cache(tgt)
        except Exception:
            pass
        if tgt in ("all", "logos"):
            with self._img_lock:
                self._img_cache.clear()
                self._img_neg_cache.clear()
            try:
                if self._img_disk_dir.is_dir():
                    for f in self._img_disk_dir.iterdir():
                        if f.is_file():
                            f.unlink(missing_ok=True)
            except Exception:
                pass
        return self._get_sport_cache_status()

    def start(self) -> int:
        app = self
        self.bookmarks.start_background_checker()
        self.manga_service.start_background_checker()
        self.account_sync.start_background_poller()
        self._start_catalog_poller()
        self._start_sport_prewarm()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 25.0

            def _cors_headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Scena-Token, Range")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
                self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Range, Accept-Ranges")

            def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self._cors_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> Dict[str, Any]:
                ln = int(self.headers.get("Content-Length") or 0)
                if ln <= 0:
                    return {}
                return json.loads(self.rfile.read(ln).decode("utf-8"))

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self._cors_headers()
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/") or "/"
                qs = urllib.parse.parse_qs(parsed.query)

                if not app._verify_token(self.headers, qs):
                    self._send_json(401, api_error("UNAUTHORIZED", "Token backend mancante o non valido.", retryable=False))
                    return

                try:
                    if path == "/api/v1/health":
                        self._send_json(200, {
                            "ok": True,
                            "python": app.python_version,
                            "sc_domain": app._safe_sc_domain(),
                            "sources": {
                                "streaming_community": app._safe_source_health("movies_tv", "StreamingCommunity"),
                                "anime_union": app._safe_source_health("anime", "AnimeUnion"),
                                "twitch": app._safe_source_health("twitch", "Twitch"),
                                "sport": app._safe_source_health("sport", "Sport"),
                            },
                        })
                        return

                    # --- Sport Cache ---
                    if path == "/api/v1/sport/cache/clear":
                        tgt = str(body.get("target") or "all").strip().lower()
                        self._send_json(200, app._clear_sport_cache(tgt))
                        return

                    # --- Settings ---
                    if path == "/api/v1/settings":
                        cfg = load_local_config()
                        self._send_json(200, {
                            "ok": True,
                            "settings": app._serialize_settings(cfg),
                            "schema": get_public_settings_schema(),
                            "sources": {
                                "youtube": app._safe_source_health("youtube", "YouTube"),
                                "twitch": app._safe_source_health("twitch", "Twitch"),
                                "sport": app._safe_source_health("sport", "Sport"),
                                "anime": app._safe_source_health("anime", "AnimeUnion"),
                                "movies_tv": app._safe_source_health("movies_tv", "StreamingCommunity"),
                            },
                        })
                        return

                    # --- StreamingCommunity ---
                    if path == "/api/v1/sc/domain":
                        force = (qs.get("force") or ["0"])[0] == "1"
                        dom, cands = app.sc_client.resolve_domain_from_telegram(force=force)
                        self._send_json(200, {"ok": True, "domain": dom, "candidates": cands})
                        return

                    if path == "/api/v1/sc/home":
                        self._send_json(200, app.sc_client.get_home())
                        return

                    if path == "/api/v1/sc/filters":
                        force = (qs.get("force") or ["0"])[0] == "1"
                        self._send_json(200, app.sc_client.get_filters(force=force))
                        return

                    if path == "/api/v1/sc/archive":
                        self._send_json(
                            200,
                            app.sc_client.get_archive(
                                query=(qs.get("q") or [""])[0],
                                media_type=(qs.get("type") or [""])[0],
                                genre=(qs.get("genre") or [""])[0],
                                country=(qs.get("country") or [""])[0],
                                year=(qs.get("year") or [""])[0],
                                score=(qs.get("score") or [""])[0],
                                service=(qs.get("service") or [""])[0],
                                sort=(qs.get("sort") or [""])[0],
                                page=int((qs.get("page") or ["1"])[0]),
                                limit=int((qs.get("limit") or ["24"])[0]),
                            ),
                        )
                        return

                    if path == "/api/v1/sc/search":
                        q = (qs.get("q") or [""])[0]
                        self._send_json(200, app.sc_client.search(q))
                        return

                    if path == "/api/v1/sc/upcoming":
                        self._send_json(200, app.sc_client.get_upcoming())
                        return

                    if path == "/api/v1/sc/title":
                        tid = int((qs.get("title_id") or ["0"])[0])
                        slug = (qs.get("slug") or [""])[0]
                        season_raw = (qs.get("season") or [""])[0]
                        season_num = int(season_raw) if season_raw else None
                        detail_res = app.sc_client.get_title_detail(tid, slug, season_number=season_num)
                        detail_res = _enrich_sc_title_detail(app.sc_client, tid, slug, detail_res)
                        self._send_json(200, detail_res)
                        return

                    if path == "/api/v1/sc/stream":
                        tid = int((qs.get("title_id") or ["0"])[0])
                        ep_raw = (qs.get("episode_id") or [""])[0]
                        ep_id = int(ep_raw) if ep_raw else None
                        info = app.sc_client.extract_stream(tid, episode_id=ep_id)
                        info["playback_url"] = app._build_hls_proxy_url(
                            info["master_url"],
                            referer=info["referer"],
                            origin=info["origin"],
                        )
                        self._send_json(200, info)
                        return

                    # --- AnimeUnion ---
                    if path == "/api/v1/anime/home":
                        page = int((qs.get("page") or ["1"])[0])
                        self._send_json(200, app.au_client.get_home(page=page))
                        return

                    if path == "/api/v1/anime/search":
                        q = (qs.get("q") or [""])[0]
                        self._send_json(200, app.au_client.search(q))
                        return

                    if path == "/api/v1/anime/genres":
                        self._send_json(200, app.au_client.get_genres())
                        return

                    if path == "/api/v1/anime/filters":
                        force = (qs.get("force") or ["0"])[0] == "1"
                        self._send_json(200, app.au_client.get_filters(force=force))
                        return

                    if path == "/api/v1/anime/archive":
                        self._send_json(
                            200,
                            app.au_client.get_archive(
                                query=(qs.get("q") or [""])[0],
                                status=(qs.get("status") or [""])[0],
                                genre=(qs.get("genre") or [""])[0],
                                studio=(qs.get("studio") or [""])[0],
                                letter=(qs.get("letter") or [""])[0],
                                fmt=(qs.get("format") or [""])[0],
                                season=(qs.get("season") or [""])[0],
                                year=(qs.get("year") or [""])[0],
                                lang=(qs.get("lang") or [""])[0],
                                sort=(qs.get("sort") or [""])[0],
                                page=int((qs.get("page") or ["1"])[0]),
                            ),
                        )
                        return

                    if path == "/api/v1/anime/calendar":
                        wo_raw = (qs.get("week_offset") or ["0"])[0]
                        try:
                            wo = int(wo_raw)
                        except ValueError:
                            wo = 0
                        self._send_json(200, app.au_client.get_calendar(week_offset=wo))
                        return

                    if path == "/api/v1/anime/detail":
                        slug = (qs.get("slug") or [""])[0]
                        self._send_json(200, app.au_client.get_detail(slug))
                        return

                    if path == "/api/v1/anime/episodes":
                        slug = (qs.get("slug") or [""])[0]
                        self._send_json(200, app.au_client.get_episodes(slug))
                        return

                    if path == "/api/v1/anime/stream":
                        slug = (qs.get("slug") or [""])[0]
                        ep_num = int((qs.get("episode") or ["1"])[0])
                        lang = (qs.get("lang") or ["SUB_ITA"])[0]
                        info = app.au_client.extract_episode_stream(slug, ep_num, preferred_lang=lang)
                        if info["stream_type"] == "hls":
                            info["playback_url"] = app._build_hls_proxy_url(info["video_url"], referer=info["referer"])
                        else:
                            info["playback_url"] = app._build_media_proxy_url(info["video_url"], referer=info["referer"])
                        self._send_json(200, info)
                        return

                    # --- Twitch (Twixy + OAuth + Seguiti + Preferiti + Categorie) ---
                    if path == "/api/v1/twitch/auth/status":
                        self._send_json(200, app.twitch_adapter.get_auth_status())
                        return

                    if path == "/api/v1/twitch/adblock/status":
                        self._send_json(200, app.twitch_adapter.get_adblock_diagnostics())
                        return

                    if path == "/api/v1/twitch/followed":
                        self._send_json(200, app.twitch_adapter.get_followed_streams())
                        return

                    if path == "/api/v1/twitch/favorites":
                        self._send_json(200, app.twitch_adapter.get_favorites())
                        return

                    if path == "/api/v1/twitch/categories":
                        q = (qs.get("q") or [""])[0]
                        lim = int((qs.get("limit") or ["60"])[0])
                        self._send_json(200, app.twitch_adapter.get_categories(query=q, limit=lim))
                        return

                    if path == "/api/v1/twitch/home":
                        cat = (qs.get("category") or [""])[0]
                        lim = int((qs.get("limit") or ["36"])[0])
                        self._send_json(200, app.twitch_adapter.get_home(category=cat, limit=lim))
                        return

                    if path == "/api/v1/twitch/search":
                        q = (qs.get("q") or [""])[0]
                        self._send_json(200, app.twitch_adapter.search(q))
                        return

                    if path == "/api/v1/twitch/vods":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_adapter.get_channel_vods(ch))
                        return

                    if path == "/api/v1/twitch/stream":
                        ch = (qs.get("channel") or [""])[0]
                        qual = (qs.get("quality") or [""])[0]
                        info = app.twitch_adapter.extract_live_stream(ch, preferred_quality=qual)
                        up_url = str(info.get("upstream_url") or "")
                        ts_ms = int(time.time() * 1000)
                        cb = f"&_ch={urllib.parse.quote(ch)}&_ts={ts_ms}"
                        if up_url.startswith(("http://127.0.0.1:", "http://localhost:")):
                            sep = "&" if "?" in up_url else "?"
                            info["playback_url"] = f"{up_url}{sep}_ch={urllib.parse.quote(ch)}&_ts={ts_ms}"
                        else:
                            info["playback_url"] = app._build_hls_proxy_url(
                                up_url,
                                referer=info.get("referer", ""),
                                origin=info.get("origin", ""),
                                live_edge=True,
                            ) + cb
                        if info.get("backup_upstream_url"):
                            info["backup_playback_url"] = app._build_hls_proxy_url(
                                info["backup_upstream_url"],
                                referer=info.get("referer", ""),
                                origin=info.get("origin", ""),
                                live_edge=True,
                            ) + cb
                        self._send_json(200, info)
                        return

                    if path == "/api/v1/twitch/vod-stream":
                        vid = (qs.get("vod_id") or [""])[0]
                        ch = (qs.get("channel") or [""])[0]
                        qual = (qs.get("quality") or [""])[0]
                        info = app.twitch_adapter.extract_vod_stream(vid, channel=ch, preferred_quality=qual)
                        info["playback_url"] = app._build_hls_proxy_url(
                            info["upstream_url"],
                            referer=info.get("referer", ""),
                            origin=info.get("origin", ""),
                        )
                        self._send_json(200, info)
                        return

                    if path == "/api/v1/twitch/settings":
                        self._send_json(200, app.twitch_adapter.get_twixy_settings())
                        return

                    if path == "/api/v1/twitch/emotes":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_chat.get_emotes(ch))
                        return

                    if path == "/api/v1/twitch/live-extras":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_chat.get_live_extras(ch))
                        return

                    if path == "/api/v1/twitch/points":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_adapter.get_channel_points(ch))
                        return

                    if path == "/api/v1/twitch/clip/status":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_adapter.get_clip_buffer_status(ch))
                        return

                    if path == "/api/v1/twitch/chat/events":
                        ch = (qs.get("channel") or [""])[0].strip().lower()
                        if not ch:
                            self._send_json(400, api_error("BAD_REQUEST", "Canale Twitch mancante.", retryable=False))
                            return
                        sess = app.twitch_chat.get_or_start_session(ch)
                        self.close_connection = True
                        try:
                            self.connection.settimeout(None)
                        except Exception:
                            pass
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "keep-alive")
                        self.end_headers()
                        q_sub = sess.add_subscriber()
                        try:
                            init_payload = {
                                "type": "init",
                                "status": sess.get_status(),
                                "history": sess.get_history(),
                            }
                            self.wfile.write(
                                ("event: chat\ndata: " + json.dumps(init_payload, ensure_ascii=False) + "\n\n").encode("utf-8")
                            )
                            self.wfile.flush()
                            while True:
                                try:
                                    frame_obj = q_sub.get(timeout=15.0)
                                    self.wfile.write(
                                        ("event: chat\ndata: " + json.dumps(frame_obj, ensure_ascii=False) + "\n\n").encode("utf-8")
                                    )
                                    self.wfile.flush()
                                except queue.Empty:
                                    self.wfile.write(b": heartbeat\n\n")
                                    self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                            pass
                        finally:
                            sess.remove_subscriber(q_sub)
                        return

                    # --- Account & Cloud Sync (Fase 2) ---
                    if path == "/api/v1/account/status":
                        self._send_json(200, app.account_sync.get_status())
                        return

                    # --- App Manga (Fase 3) ---
                    if path == "/api/v1/manga/overview":
                        self._send_json(200, app.manga_service.get_overview())
                        return

                    if path == "/api/v1/manga/resume":
                        u = (qs.get("url") or [""])[0]
                        self._send_json(200, app.manga_service.get_resume_position(u))
                        return

                    if path == "/api/v1/manga/page-status":
                        u = (qs.get("url") or [""])[0]
                        t = (qs.get("title") or [""])[0]
                        self._send_json(200, app.manga_service.get_page_status(u, t))
                        return

                    if path == "/api/v1/manga/metadata/search":
                        q = (qs.get("q") or [""])[0]
                        self._send_json(200, app.manga_service.search_canonical_metadata(q))
                        return

                    if path == "/api/v1/manga/tracker-script":
                        u = (qs.get("url") or [""])[0]
                        resume_pos = app.manga_service.get_resume_position(u) if u else {"img_index": 0}
                        sites = load_manga_sites_registry()
                        allowed_hosts = [h for s in sites for h in (s.get("hosts") or [])]
                        script_js = build_injected_tracker_script(
                            resume_img_index=int(resume_pos.get("img_index") or 0),
                            resume_scroll_ratio=float(resume_pos.get("scroll_ratio") or 0.0),
                            resume_page_num=int(resume_pos.get("page_num") or 0),
                            resume_reading_mode=str(resume_pos.get("reading_mode") or ""),
                            allowed_hosts=allowed_hosts,
                        )
                        self._send_json(200, {
                            "ok": True,
                            "script": script_js,
                            "resume_img_index": int(resume_pos.get("img_index") or 0),
                            "allowed_hosts": allowed_hosts,
                        })
                        return

                    # --- Sport (VAZN + logos_clean.zip + ITALIA + match details) ---
                    if path == "/api/v1/sport/cache/status":
                        self._send_json(200, app._get_sport_cache_status())
                        return

                    if path == "/api/v1/sport/logo":
                        rel = (qs.get("rel") or [""])[0].replace("\\", "/").lstrip("/")
                        logo_res = app.sport_adapter.read_logo_bytes(rel) if rel else None
                        if not logo_res:
                            self.send_response(404)
                            self._cors_headers()
                            self.send_header("Cache-Control", "public, max-age=1800")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        img_bytes, ct = logo_res
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", ct)
                        self.send_header("Content-Length", str(len(img_bytes)))
                        self.send_header("Cache-Control", "public, max-age=604800, immutable")
                        self.end_headers()
                        self.wfile.write(img_bytes)
                        return

                    if path == "/api/v1/sport/matches":
                        st_raw = (qs.get("sport_type") or [""])[0]
                        st_id = int(st_raw) if st_raw.isdigit() else None
                        q = (qs.get("q") or [""])[0]
                        live_only = (qs.get("live_only") or ["0"])[0] == "1"
                        italy_only = (qs.get("italy_only") or ["0"])[0] == "1"
                        force = (qs.get("force") or ["0"])[0] == "1"
                        live_refresh = (qs.get("live_refresh") or ["0"])[0] == "1"
                        payload = app.sport_adapter.get_matches(
                            sport_type=st_id,
                            query=q,
                            live_only=live_only,
                            italy_only=italy_only,
                            force=force,
                            live_refresh=live_refresh,
                        )
                        payload["matches"] = [app._wrap_sport_match_images(m) for m in payload.get("matches") or []]
                        self._send_json(200, payload)
                        return

                    if path == "/api/v1/sport/match-details":
                        mid = int((qs.get("match_id") or ["0"])[0])
                        st_id = int((qs.get("sport_type") or ["1"])[0])
                        det = app.sport_adapter.get_match_details(mid, sport_type=st_id)
                        if isinstance(det.get("match"), dict):
                            det["match"] = app._wrap_sport_match_images(det["match"])
                        self._send_json(200, det)
                        return

                    if path == "/api/v1/sport/stream":
                        mid = int((qs.get("match_id") or ["0"])[0])
                        st_id = int((qs.get("sport_type") or ["1"])[0])
                        sidx = int((qs.get("stream_index") or ["0"])[0])
                        info = app.sport_adapter.extract_match_stream(mid, sport_type=st_id, stream_index=sidx)
                        if isinstance(info.get("match"), dict):
                            info["match"] = app._wrap_sport_match_images(info["match"])
                        cb = f"&_m={mid}&_s={sidx}&_ts={int(time.time() * 1000)}"
                        if info["stream_type"] == "hls":
                            info["playback_url"] = app._build_hls_proxy_url(
                                info["upstream_url"],
                                referer=info.get("referer", ""),
                                origin=info.get("origin", ""),
                            ) + cb
                        else:
                            info["playback_url"] = app._build_media_proxy_url(
                                info["upstream_url"],
                                referer=info.get("referer", ""),
                            ) + cb
                        self._send_json(200, info)
                        return

                    # --- Bookmarks ---
                    if path == "/api/v1/bookmarks":
                        force_tw = str((qs.get("force_twitch") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
                        self._send_json(200, app.bookmarks.list_all(force_twitch=force_tw))
                        return

                    # --- Proxy Immagini ---
                    if path == "/api/v1/proxy/image":
                        raw_target = (qs.get("url") or [""])[0]
                        target_url = app.sport_adapter.normalize_logo_url(raw_target)
                        ref = (qs.get("referer") or [""])[0]
                        if not target_url.startswith(("http://", "https://")):
                            self.send_response(400)
                            self._cors_headers()
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return

                        cache_key = hashlib.sha256(target_url.encode("utf-8")).hexdigest()
                        now_img = time.time()
                        with app._img_lock:
                            cached = app._img_cache.get(cache_key)
                            neg_ts = app._img_neg_cache.get(cache_key, 0.0)
                        if cached is not None:
                            img_bytes, ct = cached
                            self.send_response(200)
                            self._cors_headers()
                            self.send_header("Content-Type", ct)
                            self.send_header("Content-Length", str(len(img_bytes)))
                            self.send_header("Cache-Control", "public, max-age=604800")
                            self.end_headers()
                            self.wfile.write(img_bytes)
                            return
                        if neg_ts > 0 and (now_img - neg_ts) < 1800.0:
                            self.send_response(404)
                            self._cors_headers()
                            self.send_header("Cache-Control", "public, max-age=1800")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return

                        # Disk cache lookup
                        disk_bin = app._img_disk_dir / f"{cache_key}.bin"
                        disk_meta = app._img_disk_dir / f"{cache_key}.meta"
                        if disk_bin.is_file():
                            try:
                                img_bytes = disk_bin.read_bytes()
                                ct = disk_meta.read_text(encoding="utf-8").strip() if disk_meta.is_file() else "image/png"
                                if img_bytes:
                                    with app._img_lock:
                                        if len(app._img_cache) >= 600:
                                            app._img_cache.pop(next(iter(app._img_cache)))
                                        app._img_cache[cache_key] = (img_bytes, ct)
                                    self.send_response(200)
                                    self._cors_headers()
                                    self.send_header("Content-Type", ct)
                                    self.send_header("Content-Length", str(len(img_bytes)))
                                    self.send_header("Cache-Control", "public, max-age=604800")
                                    self.end_headers()
                                    self.wfile.write(img_bytes)
                                    return
                            except Exception:
                                pass

                        u_parts = urllib.parse.urlsplit(target_url)
                        hdrs = {
                            "Accept": "image/avif,image/webp,image/png,image/svg+xml,image/*,*/*;q=0.8",
                            "Referer": ref or f"{u_parts.scheme}://{u_parts.netloc}/",
                        }
                        try:
                            up = app._get_proxy_http().get(target_url, headers=hdrs, timeout=(3.5, 7.0))
                        except Exception:
                            up = None
                        if up is None or up.status_code != 200 or not up.content:
                            with app._img_lock:
                                if len(app._img_neg_cache) >= 2000:
                                    app._img_neg_cache.pop(next(iter(app._img_neg_cache)))
                                app._img_neg_cache[cache_key] = now_img
                            self.send_response(404)
                            self._cors_headers()
                            self.send_header("Cache-Control", "public, max-age=1800")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return

                        ct = str(up.headers.get("Content-Type") or "image/png").split(";")[0].strip()
                        if not ct.startswith("image/"):
                            ct = "image/svg+xml" if target_url.lower().endswith(".svg") else "image/png"
                        img_bytes = up.content
                        with app._img_lock:
                            if len(app._img_cache) >= 600:
                                app._img_cache.pop(next(iter(app._img_cache)))
                            app._img_cache[cache_key] = (img_bytes, ct)
                        try:
                            app._img_disk_dir.mkdir(parents=True, exist_ok=True)
                            disk_bin.write_bytes(img_bytes)
                            disk_meta.write_text(ct, encoding="utf-8")
                        except Exception:
                            pass

                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", ct)
                        self.send_header("Content-Length", str(len(img_bytes)))
                        self.send_header("Cache-Control", "public, max-age=604800")
                        self.end_headers()
                        self.wfile.write(img_bytes)
                        return

                    # --- Proxy HLS ---
                    if path == "/api/v1/proxy/hls":
                        target_url = (qs.get("url") or [""])[0]
                        ref = (qs.get("referer") or [""])[0]
                        orig = (qs.get("origin") or [""])[0]
                        live_edge = (qs.get("live_edge") or ["0"])[0] == "1"
                        if not target_url.startswith(("http://", "https://")):
                            self._send_json(400, api_error("BAD_URL", "URL proxy non valido.", retryable=False))
                            return
                        hdrs: Dict[str, str] = {}
                        if ref:
                            hdrs["Referer"] = ref
                        if orig:
                            hdrs["Origin"] = orig
                        up = app._get_proxy_http().get(target_url, headers=hdrs, timeout=(4.0, 12.0), stream=True)
                        try:
                            ct = str(up.headers.get("Content-Type") or "application/octet-stream")
                            target_path = urllib.parse.urlsplit(target_url).path.lower()
                            is_m3u8 = (
                                "mpegurl" in ct.lower()
                                or target_path.endswith(".m3u8")
                                or "/playlist/" in target_path
                            )
                            if is_m3u8 and up.status_code == 200:
                                text = up.text
                                if "#EXTM3U" in text:
                                    is_local_adstripper = "127.0.0.1" in target_url or "localhost" in target_url
                                    if live_edge and not is_local_adstripper:
                                        text = _trim_live_m3u8_tail(text, keep_segments=8)
                                    rewritten = rewrite_m3u8_for_proxy(
                                        text, target_url, app.media_base_url(), app.secret_token, ref, orig
                                    ).encode("utf-8")
                                    self.send_response(up.status_code)
                                    self._cors_headers()
                                    self.send_header("Content-Type", "application/vnd.apple.mpegurl; charset=utf-8")
                                    self.send_header("Content-Length", str(len(rewritten)))
                                    self.send_header("Cache-Control", "no-store")
                                    self.end_headers()
                                    try:
                                        self.wfile.write(rewritten)
                                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                                        self.close_connection = True
                                    return
                            cl = up.headers.get("Content-Length")
                            self.send_response(up.status_code)
                            self._cors_headers()
                            self.send_header("Content-Type", ct)
                            if cl:
                                self.send_header("Content-Length", cl)
                                self.send_header("Cache-Control", "no-store")
                                self.end_headers()
                                try:
                                    for chunk in up.iter_content(chunk_size=65536):
                                        if chunk:
                                            self.wfile.write(chunk)
                                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                                    self.close_connection = True
                            else:
                                data = up.content
                                self.send_header("Content-Length", str(len(data)))
                                self.send_header("Cache-Control", "no-store")
                                self.end_headers()
                                try:
                                    self.wfile.write(data)
                                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                                    self.close_connection = True
                        finally:
                            up.close()
                        return

                    # --- Proxy MP4/Media ---
                    if path == "/api/v1/proxy/media":
                        target_url = (qs.get("url") or [""])[0]
                        ref = (qs.get("referer") or [""])[0]
                        orig = (qs.get("origin") or [""])[0]
                        if not target_url.startswith(("http://", "https://")):
                            self._send_json(400, api_error("BAD_URL", "URL media non valido.", retryable=False))
                            return
                        hdrs = {}
                        if ref:
                            hdrs["Referer"] = ref
                        if orig:
                            hdrs["Origin"] = orig
                        if self.headers.get("Range"):
                            hdrs["Range"] = self.headers["Range"]
                        self.close_connection = True
                        up = app._get_proxy_http().get(target_url, headers=hdrs, timeout=(4.5, 16.0), stream=True)
                        self.send_response(up.status_code)
                        self._cors_headers()
                        self.send_header("Connection", "close")
                        for h_name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                            if up.headers.get(h_name):
                                self.send_header(h_name, up.headers[h_name])
                        if not up.headers.get("Accept-Ranges"):
                            self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                        try:
                            for chunk in up.iter_content(chunk_size=65536):
                                if chunk:
                                    self.wfile.write(chunk)
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                            pass
                        finally:
                            up.close()
                        return

                    # --- Bridge YouTube Embed ---
                    if path == "/api/v1/youtube/embed":
                        raw_vid = (qs.get("v") or [""])[0].strip()
                        if not raw_vid or len(raw_vid) > 32 or not all(c.isalnum() or c in "-_" for c in raw_vid):
                            self._send_json(400, api_error("BAD_REQUEST", "ID video YouTube non valido.", retryable=False))
                            return
                        autoplay = 0 if (qs.get("paused") or ["0"])[0] == "1" else (1 if (qs.get("autoplay") or ["1"])[0] != "0" else 0)
                        try:
                            start_sec = max(0, int(float((qs.get("start") or ["0"])[0] or 0)))
                        except Exception:
                            start_sec = 0
                        vid_json = json.dumps(raw_vid)
                        html_page = f"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8" />
<meta name="referrer" content="strict-origin-when-cross-origin" />
<style>
  html, body, #yt-root {{
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: #000; overflow: hidden;
  }}
  body.hide-cursor, body.hide-cursor * {{ cursor: none !important; }}
  #yt-root iframe {{ width: 100%; height: 100%; border: 0; display: block; }}
</style>
</head>
<body>
<div id="yt-root"></div>
<script>
(function() {{
  var videoId = {vid_json};
  var autoplay = {autoplay};
  var startSec = {start_sec};
  var player = null;
  var ready = false;
  var pendingCmd = null;
  var cursorTimer = null;

  var lastActivityAt = 0;
  function bumpCursor() {{
    document.body.classList.remove('hide-cursor');
    var now = Date.now();
    if (now - lastActivityAt > 300) {{
      lastActivityAt = now;
      postToParent({{ type: 'activity' }});
    }}
    if (cursorTimer) clearTimeout(cursorTimer);
    cursorTimer = setTimeout(function() {{
      document.body.classList.add('hide-cursor');
    }}, 2000);
  }}
  window.addEventListener('mousemove', bumpCursor, {{ passive: true }});
  window.addEventListener('mousedown', bumpCursor, {{ passive: true }});
  bumpCursor();

  function postToParent(payload) {{
    try {{
      window.parent.postMessage(Object.assign({{ scenaYt: true }}, payload), '*');
    }} catch (e) {{}}
  }}

  function emitState(extra) {{
    if (!player || !ready) return;
    try {{
      var cur = Number(player.getCurrentTime ? player.getCurrentTime() : 0) || 0;
      var dur = Number(player.getDuration ? player.getDuration() : 0) || 0;
      var st = Number(player.getPlayerState ? player.getPlayerState() : -1);
      postToParent(Object.assign({{ type: 'state', currentTime: cur, duration: dur, playerState: st }}, extra || {{}}));
    }} catch (e) {{}}
  }}

  function applyCommand(msg) {{
    if (!msg || !msg.cmd) return;
    if (!ready || !player) {{
      pendingCmd = msg;
      return;
    }}
    try {{
      if (typeof msg.sec === 'number' && isFinite(msg.sec) && msg.sec >= 0) {{
        var cur = Number(player.getCurrentTime ? player.getCurrentTime() : 0) || 0;
        var thr = typeof msg.threshold === 'number' ? msg.threshold : 0.45;
        if (msg.forceSeek || Math.abs(cur - msg.sec) > thr) {{
          player.seekTo(msg.sec, true);
        }}
      }}
      if (msg.cmd === 'pause' || msg.paused === true) {{
        player.pauseVideo();
      }} else if (msg.cmd === 'play' || msg.paused === false) {{
        player.playVideo();
      }}
    }} catch (e) {{}}
  }}

  window.addEventListener('message', function(ev) {{
    var data = ev.data;
    if (typeof data === 'string') {{
      try {{ data = JSON.parse(data); }} catch (e) {{ return; }}
    }}
    if (!data || typeof data !== 'object' || !data.scenaYt) return;
    applyCommand(data);
  }});

  window.onYouTubeIframeAPIReady = function() {{
    player = new YT.Player('yt-root', {{
      videoId: videoId,
      host: 'https://www.youtube-nocookie.com',
      playerVars: {{
        autoplay: autoplay,
        rel: 0,
        enablejsapi: 1,
        playsinline: 1,
        origin: window.location.origin,
        start: startSec > 0 ? startSec : undefined
      }},
      events: {{
        onReady: function() {{
          ready = true;
          postToParent({{ type: 'ready' }});
          if (pendingCmd) {{
            var cmd = pendingCmd;
            pendingCmd = null;
            applyCommand(cmd);
          }} else if (autoplay === 0) {{
            try {{ player.pauseVideo(); }} catch (e) {{}}
          }}
          emitState();
          setInterval(function() {{ emitState(); }}, 250);
        }},
        onStateChange: function(ev) {{
          emitState({{ playerState: ev.data }});
        }}
      }}
    }});
  }};

  var tag = document.createElement('script');
  tag.src = 'https://www.youtube.com/iframe_api';
  document.head.appendChild(tag);
}})();
</script>
</body>
</html>
""".encode("utf-8")
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(html_page)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(html_page)
                        return

                    # --- WatchParty State & SSE ---
                    if path == "/api/v1/watchparty/state":
                        self._send_json(200, app.wp_session.get_state())
                        return

                    if path == "/api/v1/watchparty/events":
                        self.close_connection = True
                        try:
                            self.connection.settimeout(None)
                        except Exception:
                            pass
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "keep-alive")
                        self.end_headers()
                        q = app._add_wp_sse_client()
                        try:
                            init_frame = (
                                "event: state\ndata: "
                                + json.dumps({"event": {"event": "init"}, "state": app.wp_session.get_state()}, ensure_ascii=False)
                                + "\n\n"
                            ).encode("utf-8")
                            self.wfile.write(init_frame)
                            self.wfile.flush()
                            while True:
                                try:
                                    payload = q.get(timeout=15.0)
                                    frame = (
                                        "event: wp\ndata: "
                                        + json.dumps(payload, ensure_ascii=False)
                                        + "\n\n"
                                    ).encode("utf-8")
                                    self.wfile.write(frame)
                                    self.wfile.flush()
                                except queue.Empty:
                                    self.wfile.write(b": heartbeat\n\n")
                                    self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                            pass
                        finally:
                            app._remove_wp_sse_client(q)
                        return

                    # --- Store & Moduli (GET) ---
                    if path == "/api/v1/store/overview":
                        refresh = (qs.get("refresh") or ["0"])[0] == "1"
                        mark_seen = (qs.get("mark_seen") or ["0"])[0] == "1"
                        self._send_json(200, app.module_manager.get_store_overview(refresh=refresh, mark_seen=mark_seen))
                        return

                    if path == "/api/v1/store/icon":
                        mid = (qs.get("id") or [""])[0].strip()
                        mdir = app.module_manager.get_active_dir(mid) if mid else None
                        mf = app.module_manager.get_manifest(mid) if mid else None
                        icon_rel = str((mf or {}).get("icon") or "icon.png")
                        candidates = []
                        if mid and re.match(r"^[a-z0-9_]+$", mid):
                            candidates.append((PROJECT_ROOT / "public" / "icons" / f"{mid}.png").resolve())
                            candidates.append((PROJECT_ROOT / "modules_src" / mid / icon_rel).resolve())
                        if mdir:
                            cand_mod = (mdir / icon_rel).resolve()
                            try:
                                cand_mod.relative_to(mdir.resolve())
                                candidates.append(cand_mod)
                            except Exception:
                                pass
                        for icon_fp in candidates:
                            if icon_fp and icon_fp.is_file():
                                try:
                                    data = icon_fp.read_bytes()
                                    self.send_response(200)
                                    self._cors_headers()
                                    self.send_header("Content-Type", "image/png")
                                    self.send_header("Content-Length", str(len(data)))
                                    self.send_header("Cache-Control", "no-cache")
                                    self.end_headers()
                                    self.wfile.write(data)
                                    return
                                except Exception:
                                    pass
                        self.send_response(404)
                        self._cors_headers()
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return

                    if path.startswith("/api/v1/modules/"):
                        parts = [p for p in path[len("/api/v1/modules/") :].split("/") if p]
                        if len(parts) == 2:
                            mod_id, action = parts[0], parts[1]
                            adapter = app.module_manager.get_adapter(mod_id)
                            if adapter is None:
                                self._send_json(
                                    404,
                                    api_error("MODULE_NOT_INSTALLED", f"Modulo '{mod_id}' non installato.", retryable=False),
                                )
                                return
                            if action == "home" and callable(getattr(adapter, "home", None)):
                                self._send_json(200, adapter.home())
                                return
                            if action == "search" and callable(getattr(adapter, "search", None)):
                                q = (qs.get("q") or [""])[0]
                                self._send_json(200, adapter.search(q))
                                return
                            if action == "details" and callable(getattr(adapter, "details", None)):
                                item_id = (qs.get("id") or [""])[0]
                                self._send_json(200, adapter.details(item_id))
                                return
                            if action == "resolve" and callable(getattr(adapter, "resolve", None)):
                                item_id = (qs.get("id") or [""])[0]
                                self._send_json(200, adapter.resolve(item_id, {}))
                                return

                    # --- Skip Segments (SponsorBlock / AniSkip / IntroDB) ---
                    if path == "/api/v1/skip-segments":
                        src = (qs.get("source") or [""])[0].strip().lower()
                        mid = (qs.get("media_id") or [""])[0].strip()
                        ttl = (qs.get("title") or [""])[0].strip()
                        s_raw = (qs.get("season") or [""])[0].strip()
                        e_raw = (qs.get("episode") or [""])[0].strip()
                        d_raw = (qs.get("duration") or ["0"])[0].strip()
                        s_num = int(s_raw) if s_raw.isdigit() else None
                        e_num = int(e_raw) if e_raw.isdigit() else None
                        try:
                            dur_f = float(d_raw or 0)
                        except ValueError:
                            dur_f = 0.0
                        self._send_json(
                            200,
                            get_skip_segments(
                                source=src,
                                media_id=mid,
                                title=ttl,
                                season=s_num,
                                episode=e_num,
                                duration=dur_f,
                            ),
                        )
                        return

                    # --- Cronologia & Global Cast ---
                    if path == "/api/v1/history":
                        src = (qs.get("source") or [""])[0].strip().lower()
                        limit = int((qs.get("limit") or ["250"])[0] or 250)
                        self._send_json(200, app.watch_history.list_items(source=src, limit=limit))
                        return

                    if path == "/api/v1/cast/status":
                        self._send_json(200, app.cast_manager.get_status())
                        return

                    if path == "/api/v1/cast/providers":
                        self._send_json(200, app.cast_manager.providers.describe_all())
                        return
                    if path == "/api/v1/cast/diagnostics":
                        from .cast_manager import get_cast_log
                        from .cast import netutil as _cast_net

                        _reg = app.cast_manager.providers
                        try:
                            _ifaces = _cast_net.get_interfaces()
                        except Exception:
                            _ifaces = []
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "logs": get_cast_log(),
                                "interfaces": _ifaces,
                                "network_pref": _cast_net.network_pref(),
                                "dlna_state": _reg.dlna.get_state(),
                            },
                        )
                        return
                    if path == "/api/v1/cast/devices":
                        _prov = (qs.get("provider") or [""])[0]
                        self._send_json(200, app.cast_manager.discover_devices(provider=_prov))
                        return

                    if path == "/api/v1/core-update/check":
                        plat = (qs.get("platform") or [""])[0]
                        cur_v = (qs.get("current") or [""])[0]
                        self._send_json(200, app.check_github_core_update(platform=plat, current_version=cur_v))
                        return

                    # --- YouTube Mobile / Fallback API (GET) ---
                    if path == "/api/v1/youtube/recommended-home":
                        tab = (qs.get("tab") or ["videos"])[0]
                        cont = (qs.get("continuation") or [""])[0]
                        self._send_json(200, app.youtube_mobile.get_recommended_home(tab=tab, continuation=cont))
                        return
                    if path == "/api/v1/youtube/home":
                        tab = (qs.get("tab") or ["videos"])[0]
                        self._send_json(200, app.youtube_mobile.get_home(tab=tab))
                        return
                    if path == "/api/v1/youtube/search":
                        q = (qs.get("q") or [""])[0]
                        tab = (qs.get("tab") or ["videos"])[0]
                        self._send_json(200, app.youtube_mobile.search(q, tab=tab))
                        return
                    if path == "/api/v1/youtube/channel":
                        cid = (qs.get("id") or [""])[0]
                        tab = (qs.get("tab") or ["videos"])[0]
                        self._send_json(200, app.youtube_mobile.get_channel(cid, tab=tab))
                        return
                    if path == "/api/v1/youtube/subscriptions/feed":
                        tab = (qs.get("tab") or ["videos"])[0]
                        force = (qs.get("force") or ["0"])[0] == "1"
                        self._send_json(200, app.youtube_mobile.get_subscriptions_feed(tab=tab, force=force))
                        return
                    if path == "/api/v1/youtube/state":
                        self._send_json(200, app.youtube_mobile.get_state())
                        return
                    if path == "/api/v1/youtube/auth/status":
                        self._send_json(200, app.youtube_mobile.get_auth_status())
                        return
                    if path == "/api/v1/youtube/diagnostics":
                        self._send_json(200, app.youtube_mobile.get_diagnostic_logs())
                        return
                    if path == "/api/v1/youtube/stream":
                        vid = (qs.get("v") or [""])[0]
                        res = app.youtube_mobile.get_stream(vid)
                        m_base = app.media_base_url()
                        tok = urllib.parse.quote(app.secret_token, safe="")
                        stype = str(res.get("stream_type") or "")
                        if stype == "hls" and str(res.get("playback_url") or "").startswith("http"):
                            u_enc = urllib.parse.quote(str(res["playback_url"]), safe="")
                            res["playback_url"] = f"{m_base}/api/v1/proxy/hls?url={u_enc}&token={tok}"
                        elif stype in ("mp4", "split"):
                            if str(res.get("playback_url") or "").startswith("http"):
                                u_enc = urllib.parse.quote(str(res["playback_url"]), safe="")
                                res["playback_url"] = f"{m_base}/api/v1/proxy/media?url={u_enc}&token={tok}"
                            if str(res.get("audio_url") or "").startswith("http"):
                                a_enc = urllib.parse.quote(str(res["audio_url"]), safe="")
                                res["audio_url"] = f"{m_base}/api/v1/proxy/media?url={a_enc}&token={tok}"
                            proxied_q = []
                            for q_item in (res.get("qualities") or []):
                                q_copy = dict(q_item)
                                if str(q_copy.get("url") or "").startswith("http"):
                                    q_enc = urllib.parse.quote(str(q_copy["url"]), safe="")
                                    q_copy["url"] = f"{m_base}/api/v1/proxy/media?url={q_enc}&token={tok}"
                                proxied_q.append(q_copy)
                            res["qualities"] = proxied_q
                        self._send_json(200, res)
                        return
                    if path == "/api/v1/youtube/engagement":
                        vid = (qs.get("v") or [""])[0]
                        self._send_json(200, app.youtube_mobile.get_video_engagement(vid))
                        return
                    if path == "/api/v1/youtube/comments":
                        vid = (qs.get("v") or [""])[0]
                        self._send_json(200, app.youtube_mobile.get_comments(vid))
                        return
                    if path == "/api/v1/youtube/comments/replies":
                        vid = (qs.get("v") or [""])[0]
                        cid = (qs.get("comment_id") or [""])[0]
                        cont = (qs.get("continuation") or [""])[0]
                        self._send_json(200, app.youtube_mobile.get_comment_replies(vid, cid, continuation=cont))
                        return

                    self._send_json(404, api_error("NOT_FOUND", f"Endpoint sconosciuto: {path}", retryable=False))
                except ModuleError as exc:
                    status_code = 404 if exc.code == "MODULE_NOT_INSTALLED" else 400
                    self._send_json(status_code, api_error(exc.code, exc.message, retryable=False))
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    self.close_connection = True
                except Exception as exc:
                    ename = type(exc).__name__
                    if ename == "DomainUnreachableError":
                        self._send_json(
                            503,
                            api_error(
                                "DOMAIN_UNREACHABLE",
                                str(exc),
                                retryable=True,
                                details={"domain": getattr(exc, "domain", "") or app._safe_sc_domain()},
                            ),
                        )
                    elif ename == "TwitchOfflineError":
                        self._send_json(
                            404,
                            api_error("CHANNEL_OFFLINE", str(exc), retryable=True, details={"channel": getattr(exc, "channel", "")}),
                        )
                    elif ename == "SportOfflineError":
                        self._send_json(404, api_error("CHANNEL_OFFLINE", str(exc), retryable=True))
                    elif ename == "StreamNotFoundError":
                        self._send_json(404, api_error("STREAM_NOT_FOUND", str(exc), retryable=True))
                    elif ename == "AnimeUnionError":
                        self._send_json(502, api_error("ANIMEUNION_ERROR", str(exc), retryable=True))
                    elif ename in ("TwitchAdapterError", "SportAdapterError"):
                        self._send_json(502, api_error("SOURCE_UNAVAILABLE", str(exc), retryable=True))
                    else:
                        self._send_json(500, api_error("INTERNAL_ERROR", str(exc), retryable=True))

            def do_POST(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/")
                qs = urllib.parse.parse_qs(parsed.query)
                if not app._verify_token(self.headers, qs):
                    self._send_json(401, api_error("UNAUTHORIZED", "Token backend mancante o non valido.", retryable=False))
                    return
                try:
                    body = self._read_json()

                    # --- Twitch OAuth & Favorites ---
                    if path == "/api/v1/twitch/auth/device":
                        self._send_json(200, app.twitch_adapter.start_device_auth())
                        return

                    if path == "/api/v1/twitch/auth/poll":
                        res = app.twitch_adapter.poll_device_auth(str(body.get("device_code") or ""))
                        if res.get("status") == "authorized":
                            app.twitch_chat.reconnect_all_for_auth_change()
                        self._send_json(200, res)
                        return

                    if path == "/api/v1/twitch/auth/token":
                        res = app.twitch_adapter.login_with_token(str(body.get("token") or ""))
                        app.twitch_chat.reconnect_all_for_auth_change()
                        self._send_json(200, res)
                        return

                    if path == "/api/v1/twitch/auth/logout":
                        res = app.twitch_adapter.logout()
                        app.twitch_chat.reconnect_all_for_auth_change()
                        self._send_json(200, res)
                        return

                    if path == "/api/v1/twitch/covers":
                        tw_ad = None
                        try:
                            tw_ad = app.twitch_adapter
                        except Exception:
                            tw_ad = None
                        self._send_json(200, _twitch_covers_lookup(tw_ad, body.get("items") or []))
                        return

                    if path == "/api/v1/twitch/favorites/toggle":
                        self._send_json(200, app.twitch_adapter.toggle_favorite(str(body.get("channel") or "")))
                        return

                    if path == "/api/v1/twitch/settings":
                        self._send_json(200, app.twitch_adapter.update_twixy_settings(body))
                        return

                    if path == "/api/v1/twitch/chat/send":
                        ch = str(body.get("channel") or "")
                        txt = str(body.get("text") or "")
                        self._send_json(200, app.twitch_chat.send_message(ch, txt))
                        return

                    if path == "/api/v1/twitch/clip":
                        ch = str(body.get("channel") or "")
                        title = str(body.get("title") or "")
                        dur = int(body.get("duration_sec") or 30)
                        self._send_json(200, app.twitch_adapter.create_clip(ch, title=title, duration_sec=dur))
                        return

                    if path == "/api/v1/twitch/mpv/launch":
                        ch = str(body.get("channel") or "")
                        qual = str(body.get("quality") or "")
                        self._send_json(
                            200,
                            app.twitch_adapter.launch_mpv_live(
                                ch,
                                preferred_quality=qual,
                                parent_hwnd=int(body.get("parent_hwnd") or 0),
                                x=int(body.get("x") or 0),
                                y=int(body.get("y") or 0),
                                width=int(body.get("width") or 0),
                                height=int(body.get("height") or 0),
                                volume=int(body.get("volume") if body.get("volume") is not None else 100),
                                muted=bool(body.get("muted", False)),
                                stream_url=str(body.get("stream_url") or ""),
                                display_name=str(body.get("display_name") or ""),
                                paused=bool(body.get("paused", False)),
                            ),
                        )
                        return

                    if path == "/api/v1/twitch/mpv/bounds":
                        self._send_json(
                            200,
                            app.twitch_adapter.set_mpv_bounds(
                                x=int(body.get("x") or 0),
                                y=int(body.get("y") or 0),
                                width=int(body.get("width") or 0),
                                height=int(body.get("height") or 0),
                                visible=bool(body.get("visible", True)),
                            ),
                        )
                        return

                    if path == "/api/v1/twitch/mpv/pip":
                        self._send_json(
                            200,
                            app.twitch_adapter.set_mpv_pip(
                                enabled=bool(body.get("enabled", False)),
                                width=int(body.get("width") or 448),
                                height=int(body.get("height") or 252),
                                title=str(body.get("title") or ""),
                            ),
                        )
                        return

                    if path == "/api/v1/twitch/mpv/command":
                        self._send_json(
                            200,
                            app.twitch_adapter.mpv_command(
                                action=str(body.get("action") or ""),
                                value=body.get("value"),
                            ),
                        )
                        return

                    if path == "/api/v1/twitch/mpv/stop":
                        self._send_json(200, app.twitch_adapter.stop_mpv())
                        return

                    if path == "/api/v1/twitch/points/claim":
                        cid = str(body.get("channel_id") or "")
                        cl_id = str(body.get("claim_id") or "")
                        self._send_json(200, app.twitch_adapter.claim_channel_points_bonus(cid, cl_id))
                        return

                    if path == "/api/v1/twitch/points/redeem":
                        self._send_json(
                            200,
                            app.twitch_adapter.redeem_channel_reward(
                                channel_id=str(body.get("channel_id") or ""),
                                reward_id=str(body.get("reward_id") or ""),
                                title=str(body.get("title") or ""),
                                cost=int(body.get("cost") or 0),
                                text_input=str(body.get("text_input") or ""),
                            ),
                        )
                        return

                    # --- Sport Cache ---
                    if path == "/api/v1/sport/cache/clear":
                        tgt = str(body.get("target") or "all").strip().lower()
                        self._send_json(200, app._clear_sport_cache(tgt))
                        return

                    # --- Settings ---
                    if path == "/api/v1/settings/reset-section":
                        section_id = str(body.get("section") or "").strip().lower()
                        cfg = load_local_config()
                        reset_keys = reset_settings_section(cfg, section_id)
                        save_local_config(cfg)
                        cfg = load_local_config()
                        if any(SETTINGS_SCHEMA.get(k, {}).get("scope") == "user_pref" for k in reset_keys):
                            app.account_sync.enqueue_preferences_push()
                        if section_id == "twitch":
                            try:
                                tw_b = app.module_manager.get_adapter("twitch")
                                tw_ad = getattr(tw_b, "adapter", tw_b) if tw_b is not None else None
                                if tw_ad is not None and callable(getattr(tw_ad, "apply_runtime_mpv_settings", None)):
                                    tw_ad.apply_runtime_mpv_settings(cfg)
                            except Exception:
                                pass
                        self._send_json(200, {
                            "ok": True,
                            "section": section_id,
                            "reset_keys": reset_keys,
                            "settings": app._serialize_settings(cfg),
                            "schema": get_public_settings_schema(),
                        })
                        return

                    if path == "/api/v1/settings":
                        cfg = load_local_config()
                        apply_settings_patch(cfg, body)
                        if "watch_party_custom_broker" in body:
                            raw_cb = body["watch_party_custom_broker"]
                            if isinstance(raw_cb, dict):
                                prev = parse_custom_broker(cfg.get("watch_party_custom_broker")) if cfg.get("watch_party_custom_broker") else None
                                host = str(raw_cb.get("host") or "").strip()
                                if not host:
                                    cfg["watch_party_custom_broker"] = ""
                                else:
                                    new_pw = str(raw_cb.get("password") or "")
                                    if raw_cb.get("clear_password"):
                                        pw_final = ""
                                    elif new_pw:
                                        pw_final = new_pw
                                    else:
                                        pw_final = str((prev or {}).get("password") or "")
                                    cfg["watch_party_custom_broker"] = {
                                        "host": host,
                                        "port": int(raw_cb.get("port") or 8883),
                                        "mode": "tls",
                                        "username": str(raw_cb.get("username") or "").strip(),
                                        "password": pw_final,
                                    }
                            else:
                                cfg["watch_party_custom_broker"] = str(raw_cb or "").strip()
                        if "history_enabled" in body and isinstance(body["history_enabled"], dict):
                            cur_he = dict(app.watch_history.get_enabled_map())
                            for k, v in body["history_enabled"].items():
                                cur_he[str(k).strip().lower()] = bool(v)
                            cfg["history_enabled"] = cur_he
                        save_local_config(cfg)
                        if "streaming_community_override" in body:
                            sc_ad = app.module_manager.get_adapter("movies_tv")
                            if sc_ad is not None and callable(getattr(sc_ad, "set_domain_override", None)):
                                sc_ad.set_domain_override(str(body["streaming_community_override"] or ""))
                            else:
                                cfg["streaming_community_override"] = str(body["streaming_community_override"] or "").strip()
                                save_local_config(cfg)
                        cfg = load_local_config()
                        if any(SETTINGS_SCHEMA.get(k, {}).get("scope") == "user_pref" for k in body.keys()):
                            app.account_sync.enqueue_preferences_push()
                        if any(k.startswith("twitch_") for k in body.keys()):
                            try:
                                tw_b = app.module_manager.get_adapter("twitch")
                                tw_ad = getattr(tw_b, "adapter", tw_b) if tw_b is not None else None
                                if tw_ad is not None and callable(getattr(tw_ad, "apply_runtime_mpv_settings", None)):
                                    tw_ad.apply_runtime_mpv_settings(cfg)
                            except Exception:
                                pass
                        self._send_json(200, {
                            "ok": True,
                            "settings": app._serialize_settings(cfg),
                            "schema": get_public_settings_schema(),
                        })
                        return

                    # --- Cronologia visualizzazioni ---
                    if path == "/api/v1/history/record":
                        self._send_json(200, app.watch_history.record(body))
                        return

                    if path == "/api/v1/history/clear":
                        _clr_src = str(body.get("source") or "").strip().lower()
                        if _clr_src in ("", "manga"):
                            try:
                                app.manga_service.clear_history()
                            except Exception:
                                pass
                        self._send_json(200, app.watch_history.clear(str(body.get("source") or "")))
                        return

                    # --- Bookmarks ---
                    if path == "/api/v1/bookmarks":
                        self._send_json(200, app.bookmarks.upsert(body))
                        return

                    if path == "/api/v1/bookmarks/check":
                        self._send_json(200, app.bookmarks.check_releases())
                        return

                    if path == "/api/v1/bookmarks/simulate-release":
                        self._send_json(
                            200,
                            app.bookmarks.simulate_new_episode(
                                bm_id=str(body.get("id") or ""),
                                delta=int(body.get("delta") if body.get("delta") is not None else 1),
                            ),
                        )
                        return

                    if path == "/api/v1/bookmarks/mark-seen":
                        self._send_json(200, app.bookmarks.mark_seen(str(body.get("id") or "")))
                        return

                    if path == "/api/v1/bookmarks/remove":
                        self._send_json(200, app.bookmarks.remove(str(body.get("id") or "")))
                        return

                    if path == "/api/v1/bookmarks/pin":
                        raw_pinned = body.get("pinned")
                        pinned_val = None if raw_pinned is None else bool(raw_pinned)
                        self._send_json(200, app.bookmarks.toggle_pin(str(body.get("id") or ""), pinned=pinned_val))
                        return

                    if path == "/api/v1/bookmarks/reorder":
                        self._send_json(
                            200,
                            app.bookmarks.reorder_pinned(str(body.get("id") or ""), str(body.get("direction") or "")),
                        )
                        return

                    if path == "/api/v1/bookmarks/watched":
                        raw_season = body.get("season")
                        season_val = int(raw_season) if raw_season is not None and str(raw_season).strip() != "" else None
                        self._send_json(
                            200,
                            app.bookmarks.update_watched(
                                str(body.get("id") or ""),
                                delta=int(body.get("delta") if body.get("delta") is not None else 1),
                                mark_all=bool(body.get("mark_all", False)),
                                reset=bool(body.get("reset", False)),
                                season=season_val,
                            ),
                        )
                        return

                    if path == "/api/v1/bookmarks/progress":
                        raw_s = body.get("season_number")
                        raw_e = body.get("episode_number")
                        raw_eid = body.get("episode_id")
                        s_val = int(raw_s) if raw_s is not None and str(raw_s).strip() != "" else None
                        e_val = int(raw_e) if raw_e is not None and str(raw_e).strip() != "" else None
                        eid_val = int(raw_eid) if raw_eid is not None and str(raw_eid).strip() != "" else None
                        self._send_json(
                            200,
                            app.bookmarks.update_progress(
                                str(body.get("id") or ""),
                                progress_sec=int(body.get("progress_sec") or 0),
                                duration_sec=int(body.get("duration_sec") or 0),
                                season_number=s_val,
                                episode_number=e_val,
                                episode_id=eid_val,
                                completed=bool(body.get("completed", False)),
                                force=bool(body.get("force", False)),
                            ),
                        )
                        return

                    if path == "/api/v1/bookmarks/watched-state":
                        self._send_json(
                            200,
                            app.bookmarks.set_watched_state(
                                str(body.get("id") or ""),
                                watched_state=str(body.get("watched_state") or "in_progress"),
                            ),
                        )
                        return

                    # --- Account & Cloud Sync (Fase 2 — POST) ---
                    if path.startswith("/api/v1/account/"):
                        try:
                            if path == "/api/v1/account/register":
                                self._send_json(
                                    200,
                                    app.account_sync.register(
                                        str(body.get("email") or ""),
                                        str(body.get("password") or ""),
                                    ),
                                )
                                return
                            if path == "/api/v1/account/login":
                                self._send_json(
                                    200,
                                    app.account_sync.login(
                                        str(body.get("email") or ""),
                                        str(body.get("password") or ""),
                                    ),
                                )
                                return
                            if path == "/api/v1/account/recovery/request":
                                self._send_json(
                                    200,
                                    app.account_sync.request_password_recovery_otp(str(body.get("email") or "")),
                                )
                                return
                            if path == "/api/v1/account/recovery/confirm":
                                self._send_json(
                                    200,
                                    app.account_sync.confirm_password_recovery_otp(
                                        str(body.get("email") or ""),
                                        str(body.get("otp_code") or ""),
                                        str(body.get("new_password") or ""),
                                    ),
                                )
                                return
                            if path == "/api/v1/account/password/change":
                                self._send_json(
                                    200,
                                    app.account_sync.change_password(str(body.get("new_password") or "")),
                                )
                                return
                            if path == "/api/v1/account/logout":
                                self._send_json(
                                    200,
                                    app.account_sync.logout(global_all_devices=bool(body.get("all_devices", False))),
                                )
                                return
                            if path == "/api/v1/account/delete":
                                self._send_json(
                                    200,
                                    app.account_sync.delete_account(str(body.get("confirm_phrase") or "")),
                                )
                                return
                            if path == "/api/v1/account/sync/now":
                                if "wifi" in body:
                                    app.account_sync.set_network_hint(wifi=bool(body.get("wifi", True)))
                                self._send_json(200, app.account_sync.sync_now(manual=bool(body.get("manual", True))))
                                return
                            if path == "/api/v1/account/sync/restore-backup":
                                self._send_json(200, app.account_sync.restore_from_local_backup())
                                return
                            if path == "/api/v1/account/sync/reset":
                                self._send_json(200, app.account_sync.reset_sync_state())
                                return
                        except AccountSyncError as exc:
                            self._send_json(400, api_error(exc.code, exc.message, retryable=exc.retryable))
                            return

                    # --- App Manga (Fase 3) ---
                    if path.startswith("/api/v1/manga/"):
                        try:
                            if path == "/api/v1/manga/event":
                                self._send_json(
                                    200,
                                    app.manga_service.record_reader_event(
                                        url=str(body.get("url") or ""),
                                        title=str(body.get("title") or ""),
                                        cover_url=str(body.get("cover_url") or ""),
                                        img_index=int(body.get("img_index") or 0),
                                        total_imgs=int(body.get("total_imgs") or 0),
                                        ratio=float(body.get("ratio") or 0.0),
                                        dwell_sec=int(body.get("dwell_sec") or 0),
                                        chapter_text_override=str(body.get("chapter_text") or ""),
                                        scroll_ratio=float(body.get("scroll_ratio") or 0.0),
                                        page_num=int(body.get("page_num") or 0),
                                        total_pages=int(body.get("total_pages") or 0),
                                        reading_mode=str(body.get("reading_mode") or ""),
                                        reason=str(body.get("reason") or "tick"),
                                    ),
                                )
                                return
                            if path == "/api/v1/manga/library":
                                self._send_json(
                                    200,
                                    app.manga_service.track_series(
                                        url=str(body.get("url") or ""),
                                        series_id=str(body.get("series_id") or ""),
                                        title=str(body.get("title") or ""),
                                        status=str(body.get("status") or "reading"),
                                        tracked=bool(body.get("tracked", True)),
                                    ),
                                )
                                return
                            if path == "/api/v1/manga/bookmark":
                                self._send_json(
                                    200,
                                    app.manga_service.save_chapter_bookmark(
                                        url=str(body.get("url") or ""),
                                        title=str(body.get("title") or ""),
                                        chapter_text=str(body.get("chapter_text") or ""),
                                        img_index=int(body.get("img_index") or 0),
                                        scroll_ratio=float(body.get("scroll_ratio") or 0.0),
                                        page_num=int(body.get("page_num") or 0),
                                        total_pages=int(body.get("total_pages") or 0),
                                        reading_mode=str(body.get("reading_mode") or ""),
                                    ),
                                )
                                return
                            if path == "/api/v1/manga/history/clear":
                                res_mh = app.manga_service.clear_history()
                                try:
                                    app.watch_history.clear("manga")
                                except Exception:
                                    pass
                                self._send_json(200, res_mh)
                                return
                            if path == "/api/v1/manga/history/delete":
                                self._send_json(200, app.manga_service.remove_history_item(str(body.get("url") or "")))
                                return
                            if path == "/api/v1/manga/bookmark/delete":
                                self._send_json(
                                    200,
                                    app.manga_service.remove_chapter_bookmark(str(body.get("id") or ""))
                                    if body.get("id")
                                    else app.manga_service.remove_bookmark_by_url(str(body.get("url") or "")),
                                )
                                return
                            if path == "/api/v1/manga/ingest-feed":
                                self._send_json(200, app.manga_service.ingest_feed_html(str(body.get("source") or "mangaunion"), str(body.get("html") or "")))
                                return
                            if path == "/api/v1/manga/series/progress":
                                self._send_json(
                                    200,
                                    app.manga_service.set_series_progress(str(body.get("series_id") or ""), body.get("chapter")),
                                )
                                return
                            if path == "/api/v1/manga/series/mark-read":
                                self._send_json(200, app.manga_service.mark_series_as_read(str(body.get("series_id") or "")))
                                return
                            if path == "/api/v1/manga/series/confirm-mu":
                                self._send_json(
                                    200,
                                    app.manga_service.confirm_mangaupdates_match(
                                        series_id=str(body.get("series_id") or ""),
                                        mu_id=str(body.get("mu_id") or ""),
                                        title=str(body.get("title") or ""),
                                        cover_url=str(body.get("cover_url") or ""),
                                    ),
                                )
                                return
                            if path == "/api/v1/manga/check-releases":
                                self._send_json(200, app.manga_service.check_new_chapters(str(body.get("series_id") or ""), scope=str(body.get("scope") or "all"), mangaunion_html=str(body.get("mangaunion_html") or "")))
                                return
                            if path == "/api/v1/manga/series/status":
                                self._send_json(
                                    200,
                                    app.manga_service.set_series_status(
                                        series_id=str(body.get("series_id") or ""),
                                        publication_status=body.get("publication_status"),
                                        preferred_lang=body.get("preferred_lang"),
                                        notify_enabled=body.get("notify_enabled"),
                                    ),
                                )
                                return
                            if path == "/api/v1/manga/link":
                                self._send_json(
                                    200,
                                    app.manga_service.link_site_series_to_canonical(
                                        str(body.get("site_series_id") or ""),
                                        body.get("canonical") if isinstance(body.get("canonical"), dict) else {},
                                    ),
                                )
                                return
                        except ValueError as exc:
                            self._send_json(400, api_error("MANGA_INVALID_REQUEST", str(exc), retryable=False))
                            return

                    # --- WatchParty ---
                    if path == "/api/v1/watchparty/create":
                        st = app.wp_session.create_room(
                            nickname=str(body.get("nickname") or "Leader"),
                            room_mode=str(body.get("room_mode") or "open"),
                        )
                        self._send_json(200, st)
                        return

                    if path == "/api/v1/watchparty/knock/approve":
                        st = app.wp_session.approve_knock(str(body.get("knock_id") or ""))
                        self._send_json(200, st)
                        return

                    if path == "/api/v1/watchparty/knock/reject":
                        st = app.wp_session.reject_knock(str(body.get("knock_id") or ""))
                        self._send_json(200, st)
                        return

                    if path == "/api/v1/watchparty/short-code/regenerate":
                        st = app.wp_session.regenerate_short_code()
                        self._send_json(200, st)
                        return
                    if path == "/api/v1/watchparty/join":
                        st = app.wp_session.join_room(
                            invite_or_code=str(body.get("invite") or ""),
                            nickname=str(body.get("nickname") or "Peer"),
                        )
                        self._send_json(200, st)
                        return
                    if path == "/api/v1/watchparty/leave":
                        app.wp_session.leave()
                        self._send_json(200, app.wp_session.get_state())
                        return
                    if path == "/api/v1/watchparty/reconnect":
                        st = app.wp_session.reconnect()
                        self._send_json(200, st)
                        return
                    if path == "/api/v1/watchparty/req-sync":
                        app.wp_session.request_sync()
                        self._send_json(200, app.wp_session.get_state())
                        return
                    if path == "/api/v1/watchparty/media":
                        src_id = str(body.get("source") or "").strip().lower()
                        mf = app.module_manager.get_manifest(src_id) if src_id else None
                        mod_ver = str(body.get("module_version") or (mf or {}).get("version") or "").strip()
                        raw_proto = body.get("watchparty_protocol")
                        if raw_proto is None:
                            raw_proto = (mf or {}).get("watchparty_protocol", WATCHPARTY_PROTOCOL)
                        app.wp_session.send_media(
                            source=src_id,
                            media_id=str(body.get("media_id") or ""),
                            title=str(body.get("title") or ""),
                            pos_ms=int(body.get("pos_ms") or 0),
                            paused=bool(body.get("paused", False)),
                            extra=body.get("extra"),
                            module_version=mod_ver,
                            watchparty_protocol=int(raw_proto or WATCHPARTY_PROTOCOL),
                        )
                        self._send_json(200, app.wp_session.get_state())
                        return
                    if path == "/api/v1/watchparty/control":
                        app.wp_session.send_playback_control(
                            action=str(body.get("action") or "sync"),
                            pos_ms=int(body.get("pos_ms") or 0),
                            paused=bool(body.get("paused", False)),
                        )
                        self._send_json(200, app.wp_session.get_state())
                        return
                    if path == "/api/v1/watchparty/chat":
                        txt = str(body.get("text") or "").strip()
                        if txt and not app.wp_session.send_chat(txt):
                            self._send_json(
                                429,
                                api_error("CHAT_RATE_LIMIT", "Stai scrivendo troppo in fretta", retryable=True),
                            )
                            return
                        self._send_json(200, app.wp_session.get_state())
                        return

                    # --- Store & Moduli (POST) ---
                    if path == "/api/v1/store/install":
                        mid = str(body.get("module_id") or "").strip()
                        res = app.module_manager.install_from_catalog(mid)
                        self._send_json(200, {**res, "overview": app.module_manager.get_store_overview()})
                        return
                    if path == "/api/v1/store/update-all":
                        ov = app.module_manager.get_store_overview(refresh=True)
                        updated: List[str] = []
                        failed: List[Dict[str, str]] = []
                        for upd in ov.get("updates") or []:
                            if not upd.get("core_compatible"):
                                failed.append({"id": upd["id"], "error": upd.get("core_requirement_message", "Core non compatibile")})
                                continue
                            try:
                                app.module_manager.install_from_catalog(upd["id"])
                                updated.append(upd["id"])
                            except Exception as exc:
                                failed.append({"id": upd["id"], "error": str(exc)})
                        self._send_json(200, {
                            "ok": True,
                            "updated": updated,
                            "failed": failed,
                            "overview": app.module_manager.get_store_overview(),
                        })
                        return
                    if path == "/api/v1/store/uninstall":
                        mid = str(body.get("module_id") or "").strip()
                        res = app.module_manager.uninstall_module(mid)
                        self._send_json(200, {**res, "overview": app.module_manager.get_store_overview()})
                        return
                    if path == "/api/v1/store/install-zip":
                        zp = Path(str(body.get("zip_path") or "").strip())
                        sig_b64 = str(body.get("sig_b64") or "").strip()
                        if not sig_b64:
                            sig_fp = Path(str(zp) + ".sig")
                            if sig_fp.is_file():
                                sig_b64 = sig_fp.read_text(encoding="utf-8").strip()
                        res = app.module_manager.install_from_zip(zp, sig_b64=sig_b64, require_signature=True)
                        self._send_json(200, {**res, "overview": app.module_manager.get_store_overview()})
                        return

                    # --- Global Cast (POST) ---
                    if path == "/api/v1/cast/prepare":
                        self._send_json(200, app.cast_manager.prepare_stream(body.get("media") or body))
                        return
                    if path == "/api/v1/cast/start":
                        self._send_json(
                            200,
                            app.cast_manager.start_cast(body.get("device") or {}, body.get("media") or {}),
                        )
                        return
                    if path == "/api/v1/cast/stop":
                        self._send_json(200, app.cast_manager.stop_cast())
                        return
                    if path == "/api/v1/cast/control":
                        action = str(body.get("action") or "").strip().lower()
                        pos_val = body.get("position_sec")
                        pos_sec = float(pos_val) if pos_val is not None else None
                        if hasattr(app.cast_manager, "control_cast"):
                            _val = body.get("value")
                            res = app.cast_manager.control_cast(
                                action=action,
                                position_sec=pos_sec,
                                value=float(_val) if _val is not None else None,
                            )
                            self._send_json(200, res if isinstance(res, dict) else {"ok": True})
                            return
                        handled = False
                        try:
                            cc = getattr(app.cast_manager, "_active_chromecast", None) or getattr(app.cast_manager, "active_chromecast", None)
                            mc = getattr(cc, "media_controller", None) if cc is not None else None
                            if mc is not None:
                                if action == "pause":
                                    mc.pause()
                                    handled = True
                                elif action == "play":
                                    mc.play()
                                    handled = True
                                elif action == "seek" and pos_sec is not None:
                                    mc.seek(max(0.0, pos_sec))
                                    handled = True
                        except Exception:
                            pass
                        if not handled:
                            try:
                                sess = getattr(app.cast_manager, "_session", None) or {}
                                kind = str(sess.get("device_kind") or sess.get("kind") or "").lower()
                                ip = str(sess.get("device_ip") or sess.get("ip") or "")
                                if ("fire" in kind or "adb" in kind) and ip:
                                    import subprocess
                                    kc = "KEYCODE_MEDIA_PAUSE" if action == "pause" else ("KEYCODE_MEDIA_PLAY" if action == "play" else "")
                                    if kc:
                                        subprocess.run(["adb", "-s", f"{ip}:5555", "shell", "input", "keyevent", kc], timeout=3, check=False)
                                        handled = True
                            except Exception:
                                pass
                        self._send_json(200, {"ok": True, "handled": handled, "action": action})
                        return
                    if path == "/api/v1/cast/dlna/manual":
                        _dl = app.cast_manager.providers.dlna
                        _dev = _dl.add_manual(str(body.get("ip") or ""), str(body.get("name") or ""))
                        self._send_json(200, {"ok": True, "device": _dev, "devices": _dl._saved_manual()})
                        return
                    if path == "/api/v1/cast/dlna/test":
                        self._send_json(200, app.cast_manager.providers.dlna.test_device(str(body.get("ip") or "")))
                        return
                    if path == "/api/v1/cast/diagnostics/clear":
                        from .cast_manager import clear_cast_log

                        clear_cast_log()
                        self._send_json(200, {"ok": True})
                        return
                    if path == "/api/v1/cast/manual":
                        self._send_json(
                            200,
                            app.cast_manager.add_manual_device(
                                name=str(body.get("name") or ""),
                                ip=str(body.get("ip") or ""),
                                port=int(body.get("port") or 5555),
                            ),
                        )
                        return

                    # --- YouTube Mobile / Fallback API (POST) ---
                    if path == "/api/v1/youtube/auth/device/start":
                        self._send_json(200, app.youtube_mobile.start_device_auth())
                        return
                    if path == "/api/v1/youtube/auth/device/poll":
                        self._send_json(200, app.youtube_mobile.poll_device_auth())
                        return
                    if path == "/api/v1/youtube/auth/token":
                        try:
                            self._send_json(200, app.youtube_mobile.login_with_token(str(body.get("raw_input") or "")))
                        except ValueError as exc:
                            self._send_json(400, api_error("YOUTUBE_INVALID_CREDENTIALS", str(exc), retryable=False))
                        return
                    if path == "/api/v1/youtube/auth/test":
                        self._send_json(200, app.youtube_mobile.test_connection())
                        return
                    if path == "/api/v1/youtube/diagnostics/clear":
                        self._send_json(200, app.youtube_mobile.clear_diagnostic_logs())
                        return
                    if path == "/api/v1/youtube/auth/logout":
                        self._send_json(200, app.youtube_mobile.logout())
                        return
                    if path == "/api/v1/youtube/subscriptions/sync":
                        self._send_json(200, app.youtube_mobile.sync_account_subscriptions())
                        return
                    if path == "/api/v1/youtube/subscriptions/toggle":
                        self._send_json(200, app.youtube_mobile.toggle_subscription(body.get("channel") or {}))
                        return
                    if path == "/api/v1/youtube/playlists/create":
                        self._send_json(200, app.youtube_mobile.create_playlist(str(body.get("name") or "")))
                        return
                    if path == "/api/v1/youtube/playlists/delete":
                        self._send_json(200, app.youtube_mobile.delete_playlist(str(body.get("id") or "")))
                        return
                    if path == "/api/v1/youtube/playlists/toggle-video":
                        self._send_json(
                            200,
                            app.youtube_mobile.toggle_playlist_video(
                                str(body.get("playlist_id") or ""),
                                body.get("video") or {},
                            ),
                        )
                        return
                    if path == "/api/v1/youtube/history/clear":
                        self._send_json(200, app.youtube_mobile.clear_history(str(body.get("video_id") or "")))
                        return
                    if path == "/api/v1/youtube/settings":
                        self._send_json(200, app.youtube_mobile.update_settings(body.get("patch") or body or {}))
                        return
                    if path == "/api/v1/youtube/rate":
                        self._send_json(
                            200,
                            app.youtube_mobile.rate_video(
                                str(body.get("video_id") or ""),
                                str(body.get("rating") or "none"),
                            ),
                        )
                        return
                    if path == "/api/v1/youtube/comments/post":
                        self._send_json(
                            200,
                            app.youtube_mobile.post_comment(
                                str(body.get("video_id") or ""),
                                str(body.get("text") or ""),
                            ),
                        )
                        return
                    if path == "/api/v1/youtube/playback":
                        self._send_json(
                            200,
                            app.youtube_mobile.report_playback(
                                str(body.get("video_id") or ""),
                                int(body.get("pos_sec") or 0),
                            ),
                        )
                        return

                    self._send_json(404, api_error("NOT_FOUND", f"Endpoint sconosciuto: {path}", retryable=False))
                except ModuleError as exc:
                    status_code = 404 if exc.code == "MODULE_NOT_INSTALLED" else 400
                    self._send_json(status_code, api_error(exc.code, exc.message, retryable=False))
                except Exception as exc:
                    ename = type(exc).__name__
                    code = "TWITCH_ERROR" if ename == "TwitchAdapterError" else "BAD_REQUEST"
                    self._send_json(400, api_error(code, str(exc), retryable=True))

            def do_DELETE(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/")
                qs = urllib.parse.parse_qs(parsed.query)
                if not app._verify_token(self.headers, qs):
                    self._send_json(401, api_error("UNAUTHORIZED", "Token backend mancante o non valido.", retryable=False))
                    return
                try:
                    if path.startswith("/api/v1/bookmarks/"):
                        bm_id = urllib.parse.unquote(path[len("/api/v1/bookmarks/") :])
                        self._send_json(200, app.bookmarks.remove(bm_id))
                        return
                    if path.startswith("/api/v1/history/"):
                        hid = urllib.parse.unquote(path[len("/api/v1/history/") :])
                        self._send_json(200, app.watch_history.remove(hid))
                        return
                    if path.startswith("/api/v1/cast/dlna/manual/"):
                        _ip = urllib.parse.unquote(path[len("/api/v1/cast/dlna/manual/") :])
                        _dl = app.cast_manager.providers.dlna
                        self._send_json(200, {"ok": True, "devices": _dl.remove_manual(_ip)})
                        return
                    if path.startswith("/api/v1/cast/manual/"):
                        ip_val = urllib.parse.unquote(path[len("/api/v1/cast/manual/") :])
                        self._send_json(200, app.cast_manager.remove_manual_device(ip_val))
                        return

                    self._send_json(404, api_error("NOT_FOUND", f"Endpoint sconosciuto: {path}", retryable=False))
                except Exception as exc:
                    self._send_json(400, api_error("BAD_REQUEST", str(exc), retryable=True))

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = _DaemonHTTPServer((self.host, self.port), Handler)
        self.port = int(self.server.server_address[1])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

        # Porta dedicata al proxy HLS/Media/Immagini: isola il pool di 6 connessioni HTTP/1.1 di Chromium da API e SSE
        self.media_server = _DaemonHTTPServer((self.host, 0), Handler)
        self.media_port = int(self.media_server.server_address[1])
        threading.Thread(target=self.media_server.serve_forever, daemon=True).start()
        return self.port

    def shutdown(self) -> None:
        self._catalog_stop_ev.set()
        self.cast_manager.shutdown()
        self.bookmarks.stop()
        self.wp_session.leave()
        tw = self.module_manager.get_adapter("twitch")
        if tw is not None and callable(getattr(tw, "shutdown", None)):
            try:
                tw.shutdown()
            except Exception:
                pass
        sp = self.module_manager.get_adapter("sport")
        if sp is not None and callable(getattr(sp, "close", None)):
            try:
                sp.close()
            except Exception:
                pass
        for srv_attr in ("media_server", "server"):
            srv_obj = getattr(self, srv_attr, None)
            if srv_obj is not None:
                try:
                    srv_obj.shutdown()
                    srv_obj.server_close()
                except Exception:
                    pass
                setattr(self, srv_attr, None)


def main() -> None:
    token = os.environ.get("SCENA_BACKEND_TOKEN", "").strip()
    srv = ScenaBackendServer(secret_token=token, host="127.0.0.1", port=0)
    port = srv.start()
    print(
        json.dumps({
            "ok": True,
            "host": "127.0.0.1",
            "port": port,
            "media_port": srv.media_port,
            "python": srv.python_version,
        }),
        flush=True,
    )
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()


if __name__ == "__main__":
    main()