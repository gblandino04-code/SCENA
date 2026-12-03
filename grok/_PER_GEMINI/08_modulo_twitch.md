# 08_modulo_twitch.md

## FILE: modules_src/twitch/adapter.py
```python
"""Entry point del modulo SCENA Twitch (esporta adapter + chat manager con fix libvlc headless)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from twitch_adapter import TwitchAdapter, TwitchAdapterError, TwitchOfflineError  # type: ignore
from twitch_chat import TwitchChatManager  # type: ignore


class TwitchModuleBundle:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.adapter = TwitchAdapter()
        self.chat = TwitchChatManager()
        self.TwitchAdapterError = TwitchAdapterError
        self.TwitchOfflineError = TwitchOfflineError

    def health(self) -> dict:
        return self.adapter.health()

    def home(self, **kwargs: Any) -> dict:
        return self.adapter.get_home(**kwargs)

    def search(self, query: str, **kwargs: Any) -> dict:
        return self.adapter.search(query)

    def resolve(self, media_id: str, extra: dict | None = None) -> dict:
        ex = extra or {}
        if ex.get("vodId"):
            return self.adapter.extract_vod_stream(str(ex["vodId"]), channel=media_id)
        return self.adapter.extract_live_stream(media_id)

    def shutdown(self) -> None:
        self.chat.shutdown()
        self.adapter.shutdown()


def create_adapter(ctx: Any) -> TwitchModuleBundle:
    return TwitchModuleBundle(ctx)
```

## FILE: modules_src/twitch/manifest.json
```json
{
  "id": "twitch",
  "name": "Twitch",
  "description": "Live, VOD, Categorie, Chat IRC con emote 7TV/BTTV/FFZ, Clip Studio e stream HLS ad alta qualità.",
  "icon": "icon.png",
  "category": "live",
  "version": "1.0.0",
  "min_core": "0.1.0",
  "watchparty_protocol": 1,
  "ui_page": "twitch",
  "entry": {
    "backend": "adapter.py"
  },
  "permissions": ["network", "proxy_hls", "local_storage", "watch_party"],
  "dependencies": ["requests", "urllib3", "pycryptodomex"],
  "files": {},
  "changelog": "Modulo Twitch con fix libvlc.dll headless (nessun VLC richiesto) e profilo qualità stile Twixy."
}
```

## FILE: modules_src/twitch/twitch_adapter.py
```python
"""Adapter SCENA per Twitch (TwixyEngine + GQL + OAuth Device Flow)."""

from __future__ import annotations

import datetime
import inspect
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from backend.config import PROJECT_ROOT, RESOURCES_DIR, ensure_vendor_paths, load_local_config, save_local_config
from backend.headless_stubs import install_headless_stubs

MODULE_DIR = Path(__file__).resolve().parent
MODULE_VENDOR_DIR = MODULE_DIR / "vendor"


def _ensure_twitch_vendor() -> None:
    install_headless_stubs()
    if MODULE_VENDOR_DIR.is_dir() and str(MODULE_VENDOR_DIR) not in sys.path:
        sys.path.insert(0, str(MODULE_VENDOR_DIR))
    ensure_vendor_paths()

TWITCH_GQL_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
TWITCH_TV_CLIENT_ID = "ue6666qo983tsx6so1t0vnawi233wa"
TWITCH_ANDROID_CLIENT_ID = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"
TWITCH_DEVICE_CLIENT_ID = TWITCH_TV_CLIENT_ID
TWITCH_OAUTH_URL = "https://id.twitch.tv/oauth2"
TWITCH_GQL_URL = "https://gql.twitch.tv/gql"

_CLIENT_PROFILES: Dict[str, Dict[str, str]] = {
    "kimne78kx3ncx6brgo4mv6wki5h1ko": {
        "origin": "https://www.twitch.tv",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
    "ue6666qo983tsx6so1t0vnawi233wa": {
        "origin": "https://android.tv.twitch.tv",
        "ua": "Mozilla/5.0 (Linux; Android 7.1; Smart Box C1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
    "kd1unb4b3q4t58fwlpcbzcbnm76a8fp": {
        "origin": "https://www.twitch.tv",
        "ua": "Dalvik/2.1.0 (Linux; U; Android 16; SM-S911B Build/TP1A.220624.014) tv.twitch.android.app/31.8.0/3108006",
    },
    "r8s4dac0uhzifbpu9sjdiwzctle17ff": {
        "origin": "https://m.twitch.tv",
        "ua": "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    },
}


class TwitchOfflineError(RuntimeError):
    def __init__(self, message: str, channel: str = "") -> None:
        super().__init__(message)
        self.channel = channel


class TwitchAdapterError(RuntimeError):
    pass


class TwitchAdapter:
    """Espone catalogo live, categorie, seguiti, preferiti, OAuth, VOD e flussi HLS ad-free."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: Any = None
        self._ad_server: Any = None
        self._active_live_channel: str = ""
        self._active_live_primary_url: str = ""
        self._active_live_slot_id: str = "main"
        self._device_client_id: str = TWITCH_DEVICE_CLIENT_ID
        self._http = requests.Session()
        _retry = Retry(
            total=3,
            connect=3,
            read=2,
            backoff_factor=0.15,
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset(["GET", "HEAD", "POST"]),
            raise_on_status=False,
        )
        _adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=_retry)
        self._http.mount("http://", _adapter)
        self._http.mount("https://", _adapter)
        self._http.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        })

    def _validate_oauth_token(self, token: str) -> Dict[str, Any]:
        """Valida il token tramite id.twitch.tv/oauth2/validate e restituisce client_id, login, user_id, scopes."""
        tok = str(token or "").strip()
        if not tok:
            return {}
        try:
            r = self._http.get(
                f"{TWITCH_OAUTH_URL}/validate",
                headers={"Authorization": f"OAuth {tok}"},
                timeout=8,
            )
            if r.status_code == 200 and r.content:
                data = r.json()
                if isinstance(data, dict) and data.get("login"):
                    return data
        except Exception:
            pass
        return {}

    @staticmethod
    def _mount_resilient_pool(sess: Any) -> None:
        if sess is None or not hasattr(sess, "mount"):
            return
        try:
            retry_cfg = Retry(
                total=3,
                connect=3,
                read=2,
                backoff_factor=0.15,
                status_forcelist=(502, 503, 504),
                allowed_methods=frozenset(["GET", "HEAD", "POST"]),
                raise_on_status=False,
            )
            adapter = HTTPAdapter(pool_connections=24, pool_maxsize=48, max_retries=retry_cfg)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
        except Exception:
            pass

    def _ensure_engine(self) -> Any:
        with self._lock:
            if self._engine is None:
                _ensure_twitch_vendor()
                import xtra_gui_core  # type: ignore

                self._engine = xtra_gui_core.TwixyEngine()
                self._mount_resilient_pool(getattr(self._engine, "session", None))
            cfg = load_local_config()
            tok = str(cfg.get("twitch_oauth_token") or "").strip()
            cid = str(cfg.get("twitch_client_id") or "").strip()
            uid = str(cfg.get("twitch_user_id") or "").strip()
            uname = str(cfg.get("twitch_username") or "").strip().lower()
            if hasattr(self._engine, "oauth_token"):
                self._engine.oauth_token = tok
            if cid and hasattr(self._engine, "auth_client_id"):
                self._engine.auth_client_id = cid
            if uid and hasattr(self._engine, "user_id"):
                self._engine.user_id = uid
            if uname:
                setattr(self._engine, "_user_login", uname)
            if not getattr(self._engine, "device_id", ""):
                setattr(self._engine, "device_id", uuid.uuid4().hex)
            return self._engine

    def _ensure_ad_server(self) -> Any:
        with self._lock:
            if self._ad_server is None:
                _ensure_twitch_vendor()
                import xtra_gui_core  # type: ignore

                self._ad_server = xtra_gui_core.AdStripperHLSServer()
                self._mount_resilient_pool(getattr(self._ad_server, "http", None))
                # Allinea il proxy AdStripper ai parametri Turbo Low-Latency + buffer 30m di Twixy Claude
                try:
                    self._ad_server.MAX_LIVE_BUFFER_SEC = 1800.0
                    self._ad_server._turbo_zero_delay = True
                    self._ad_server._turbo_zero_delay_level = 1
                    if hasattr(self._ad_server, "set_live_delay_ms"):
                        self._ad_server.set_live_delay_ms(150)
                except Exception:
                    pass
            return self._ad_server

    def _gql(
        self,
        query: str,
        variables: Optional[Dict[str, Any]] = None,
        use_auth: bool = False,
        client_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        cid = str(client_id or TWITCH_GQL_CLIENT_ID).strip() or TWITCH_GQL_CLIENT_ID
        prof = _CLIENT_PROFILES.get(cid, _CLIENT_PROFILES[TWITCH_GQL_CLIENT_ID])
        headers: Dict[str, str] = {
            "Client-Id": cid,
            "Content-Type": "application/json",
            "User-Agent": prof["ua"],
            "Origin": prof["origin"],
            "Referer": prof["origin"] + "/",
        }
        if use_auth and token:
            headers["Authorization"] = f"OAuth {token}"

        payload: Dict[str, Any] = {"query": query}
        if variables is not None:
            payload["variables"] = variables

        r = self._http.post(TWITCH_GQL_URL, json=payload, headers=headers, timeout=10)
        if r.status_code != 200:
            raise TwitchAdapterError(f"Twitch GQL HTTP {r.status_code}")
        return r.json() if r.content else {}

    @staticmethod
    def _serialize_stream(raw: Dict[str, Any]) -> Dict[str, Any]:
        login = str(raw.get("login") or raw.get("channel") or "").strip().lower()
        thumb = str(raw.get("thumbnail_url") or raw.get("thumb_url") or "").strip()
        is_live = bool(raw.get("is_live", False))
        if not thumb and login and is_live:
            thumb = f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{login}-640x360.jpg"
        return {
            "source": "twitch",
            "login": login,
            "display_name": str(raw.get("display_name") or login),
            "title": str(raw.get("title") or ""),
            "game": str(raw.get("game") or ""),
            "viewers": int(raw.get("viewers") or 0),
            "is_live": is_live,
            "has_vods": bool(raw.get("has_vods", True)),
            "avatar_url": str(raw.get("avatar_url") or ""),
            "thumbnail_url": thumb,
            "tags": list(raw.get("tags") or [])[:4],
        }

    @staticmethod
    def _serialize_category(raw: Dict[str, Any]) -> Dict[str, Any]:
        name = str(raw.get("name") or raw.get("displayName") or "").strip()
        display_name = str(raw.get("display_name") or raw.get("displayName") or name).strip()
        box = str(raw.get("box_art_url") or raw.get("boxArtURL") or raw.get("avatar_url") or "").strip()
        box = box.replace("{width}", "285").replace("{height}", "380")
        if not box and name:
            box = f"https://static-cdn.jtvnw.net/ttv-boxart/{urllib.parse.quote(name)}-285x380.jpg"
        return {
            "id": str(raw.get("id") or name),
            "name": name,
            "display_name": display_name,
            "box_art_url": box,
            "viewers": int(raw.get("viewers") or raw.get("viewersCount") or 0),
        }

    def health(self) -> Dict[str, Any]:
        try:
            self._ensure_engine()
            return {"ok": True, "engine": "TwixyEngine"}
        except Exception as exc:
            return {"ok": False, "engine": "TwixyEngine", "error": str(exc)}

    # --- OAuth Authentication ---

    def get_auth_status(self) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            return {"ok": True, "authenticated": False, "user": None, "scopes": []}

        val = self._validate_oauth_token(token)
        val_cid = str(val.get("client_id") or cfg.get("twitch_client_id") or "").strip()
        scopes = [str(s) for s in (val.get("scopes") or [])]

        try:
            res = self._gql(
                "query { currentUser { id login displayName profileImageURL(width: 70) } }",
                use_auth=True,
                client_id=val_cid or TWITCH_GQL_CLIENT_ID,
            )
            cu = ((res or {}).get("data") or {}).get("currentUser")
            if not (isinstance(cu, dict) and cu.get("login")) and val_cid and val_cid != TWITCH_GQL_CLIENT_ID:
                res = self._gql(
                    "query { currentUser { id login displayName profileImageURL(width: 70) } }",
                    use_auth=True,
                    client_id=TWITCH_GQL_CLIENT_ID,
                )
                cu = ((res or {}).get("data") or {}).get("currentUser")
            if isinstance(cu, dict) and cu.get("login"):
                login = str(cu["login"]).strip().lower()
                display = str(cu.get("displayName") or login).strip()
                avatar = str(cu.get("profileImageURL") or "").strip()
                uid = str(cu.get("id") or val.get("user_id") or "").strip()
                if (
                    cfg.get("twitch_username") != login
                    or cfg.get("twitch_display_name") != display
                    or cfg.get("twitch_avatar_url") != avatar
                    or (val_cid and cfg.get("twitch_client_id") != val_cid)
                ):
                    cfg["twitch_username"] = login
                    cfg["twitch_display_name"] = display
                    cfg["twitch_avatar_url"] = avatar
                    cfg["twitch_user_id"] = uid
                    if val_cid:
                        cfg["twitch_client_id"] = val_cid
                    save_local_config(cfg)
                return {
                    "ok": True,
                    "authenticated": True,
                    "scopes": scopes,
                    "can_chat": (not scopes) or ("chat:edit" in scopes),
                    "user": {
                        "id": uid,
                        "login": login,
                        "display_name": display,
                        "avatar_url": avatar,
                    },
                }
        except Exception:
            pass

        if val.get("login"):
            login = str(val["login"]).strip().lower()
            uid = str(val.get("user_id") or "").strip()
            cfg["twitch_username"] = login
            cfg["twitch_display_name"] = cfg.get("twitch_display_name") or login
            cfg["twitch_user_id"] = uid
            if val_cid:
                cfg["twitch_client_id"] = val_cid
            save_local_config(cfg)
            return {
                "ok": True,
                "authenticated": True,
                "scopes": scopes,
                "can_chat": (not scopes) or ("chat:edit" in scopes),
                "user": {
                    "id": uid,
                    "login": login,
                    "display_name": str(cfg.get("twitch_display_name") or login),
                    "avatar_url": str(cfg.get("twitch_avatar_url") or ""),
                },
            }

        if cfg.get("twitch_username"):
            return {
                "ok": True,
                "authenticated": True,
                "scopes": scopes,
                "can_chat": True,
                "user": {
                    "id": str(cfg.get("twitch_user_id") or ""),
                    "login": str(cfg.get("twitch_username") or ""),
                    "display_name": str(cfg.get("twitch_display_name") or cfg.get("twitch_username") or ""),
                    "avatar_url": str(cfg.get("twitch_avatar_url") or ""),
                },
            }
        return {"ok": True, "authenticated": False, "user": None, "scopes": []}

    def start_device_auth(self) -> Dict[str, Any]:
        # Usa prima i client ID first-party Android TV / Android con scopes vuoto (come Twixy/Xtra/TDM):
        # concedono accesso completo a GQL (followedLiveUsers, currentUser, Drops) + IRC chat.
        attempts = [
            (TWITCH_TV_CLIENT_ID, ""),
            (TWITCH_ANDROID_CLIENT_ID, ""),
            (TWITCH_TV_CLIENT_ID, "user:read:follows chat:read chat:edit"),
            (TWITCH_GQL_CLIENT_ID, ""),
        ]
        last_err = ""
        for cid, sc in attempts:
            try:
                form_data: Dict[str, str] = {"client_id": cid}
                if sc:
                    form_data["scopes"] = sc
                prof = _CLIENT_PROFILES.get(cid, _CLIENT_PROFILES[TWITCH_GQL_CLIENT_ID])
                r = self._http.post(
                    f"{TWITCH_OAUTH_URL}/device",
                    data=form_data,
                    headers={"User-Agent": prof["ua"]},
                    timeout=10,
                )
                if r.status_code == 200:
                    data = r.json()
                    self._device_client_id = cid
                    return {
                        "ok": True,
                        "device_code": str(data.get("device_code") or ""),
                        "user_code": str(data.get("user_code") or ""),
                        "verification_uri": str(data.get("verification_uri") or "https://www.twitch.tv/activate"),
                        "expires_in": int(data.get("expires_in") or 1800),
                        "interval": int(data.get("interval") or 5),
                    }
                last_err = f"HTTP {r.status_code}: {r.text[:160]}"
            except Exception as exc:
                last_err = str(exc)
        raise TwitchAdapterError(f"Impossibile avviare il login Twitch: {last_err}")

    def poll_device_auth(self, device_code: str) -> Dict[str, Any]:
        dc = str(device_code or "").strip()
        if not dc:
            raise TwitchAdapterError("device_code mancante.")
        try:
            cid = self._device_client_id or TWITCH_DEVICE_CLIENT_ID
            r = self._http.post(
                f"{TWITCH_OAUTH_URL}/token",
                data={
                    "client_id": cid,
                    "device_code": dc,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
                timeout=10,
            )
            data = r.json() if r.content else {}
            if r.status_code != 200:
                err_msg = str(data.get("message") or "authorization_pending")
                if "expired" in err_msg.lower() or "denied" in err_msg.lower():
                    return {"ok": True, "status": "expired", "message": err_msg}
                return {"ok": True, "status": "pending", "message": err_msg}

            access_token = str(data.get("access_token") or "").strip()
            refresh_token = str(data.get("refresh_token") or "").strip()
            if not access_token:
                return {"ok": True, "status": "pending", "message": "Token non ancora disponibile"}

            cfg = load_local_config()
            cfg["twitch_client_id"] = cid
            save_local_config(cfg)
            return self.login_with_token(access_token, refresh_token=refresh_token)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore verifica autorizzazione Twitch: {exc}") from exc

    def login_with_token(self, raw_token: str, refresh_token: str = "") -> Dict[str, Any]:
        token = str(raw_token or "").strip()
        if token.lower().startswith("oauth:"):
            token = token[6:].strip()
        elif token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise TwitchAdapterError("Token OAuth Twitch non valido.")

        cfg = load_local_config()
        cfg["twitch_oauth_token"] = token
        if refresh_token:
            cfg["twitch_refresh_token"] = refresh_token
        save_local_config(cfg)

        status = self.get_auth_status()
        if not status.get("authenticated"):
            cfg["twitch_oauth_token"] = ""
            cfg["twitch_refresh_token"] = ""
            save_local_config(cfg)
            raise TwitchAdapterError("Token OAuth Twitch scaduto o non valido.")

        try:
            self._ensure_engine()
        except Exception:
            pass

        return {
            "ok": True,
            "status": "authorized",
            "authenticated": True,
            "user": status.get("user"),
        }

    def logout(self) -> Dict[str, Any]:
        cfg = load_local_config()
        cfg["twitch_oauth_token"] = ""
        cfg["twitch_refresh_token"] = ""
        cfg["twitch_client_id"] = ""
        cfg["twitch_username"] = ""
        cfg["twitch_display_name"] = ""
        cfg["twitch_user_id"] = ""
        cfg["twitch_avatar_url"] = ""
        save_local_config(cfg)
        if self._engine is not None and hasattr(self._engine, "oauth_token"):
            self._engine.oauth_token = ""
        return {"ok": True, "authenticated": False, "user": None, "scopes": []}

    # --- Followed, Favorites, Twixy Settings & Categories ---

    def _extract_stream_list(self, raw: Any) -> Optional[List[Dict[str, Any]]]:
        if isinstance(raw, tuple) and raw:
            for part in raw:
                found = self._extract_stream_list(part)
                if found is not None:
                    return found
            return None
        if isinstance(raw, dict):
            for k in ("live", "streams", "channels", "followed", "items", "data"):
                if isinstance(raw.get(k), list):
                    raw = raw[k]
                    break
            else:
                return None
        if not isinstance(raw, list):
            return None
        out: List[Dict[str, Any]] = []
        for x in raw:
            if isinstance(x, dict) and (x.get("login") or x.get("channel") or x.get("user_login")):
                if not x.get("login") and x.get("user_login"):
                    x = {**x, "login": x["user_login"]}
                out.append(self._serialize_stream(x))
        return out

    def _followed_via_twixy_engine(self, token: str, token_cid: str, user_id: str, username: str) -> Optional[List[Dict[str, Any]]]:
        eng = self._ensure_engine()
        if hasattr(eng, "oauth_token"):
            eng.oauth_token = token
        if token_cid and hasattr(eng, "auth_client_id"):
            eng.auth_client_id = token_cid
        if user_id and hasattr(eng, "user_id"):
            eng.user_id = user_id
        if username:
            setattr(eng, "_user_login", username)

        # Scopri dinamicamente il metodo reale di TwixyEngine che carica i seguiti
        candidates: List[str] = []
        for name in dir(eng):
            low = name.lower()
            if "follow" not in low or name.startswith("__"):
                continue
            if any(skip in low for skip in ("toggle", "unfollow", "is_", "check", "set_", "button", "state")):
                continue
            if callable(getattr(eng, name, None)):
                candidates.append(name)

        # Ordina dando priorità ai metodi fetch_/get_ live
        candidates.sort(key=lambda n: (0 if ("live" in n.lower() or n.lower().startswith(("fetch_", "get_"))) else 1, n))

        for meth_name in candidates:
            fn = getattr(eng, meth_name, None)
            if not callable(fn):
                continue
            try:
                sig = inspect.signature(fn)
                req_params = [
                    p for p in sig.parameters.values()
                    if p.default is inspect.Parameter.empty and p.kind in (
                        inspect.Parameter.POSITIONAL_ONLY,
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    )
                ]
                if len(req_params) > 0:
                    continue
                res = fn()
                parsed = self._extract_stream_list(res)
                if parsed is not None:
                    return parsed
            except Exception:
                continue
        return None

    def _followed_via_helix(self, token: str, user_id: str, client_id: str) -> List[Dict[str, Any]]:
        headers = {
            "Client-Id": client_id or TWITCH_GQL_CLIENT_ID,
            "Authorization": f"Bearer {token}",
        }
        r = self._http.get(
            "https://api.twitch.tv/helix/streams/followed",
            params={"user_id": user_id, "first": 100},
            headers=headers,
            timeout=10,
        )
        if r.status_code != 200:
            raise TwitchAdapterError(f"Helix HTTP {r.status_code}: {r.text[:160]}")
        out: List[Dict[str, Any]] = []
        for it in (r.json() or {}).get("data") or []:
            if not isinstance(it, dict) or it.get("type") not in (None, "", "live"):
                continue
            thumb = str(it.get("thumbnail_url") or "").replace("{width}", "640").replace("{height}", "360")
            out.append(self._serialize_stream({
                "login": it.get("user_login"),
                "display_name": it.get("user_name"),
                "thumbnail_url": thumb,
                "title": it.get("title"),
                "viewers": it.get("viewer_count"),
                "game": it.get("game_name") or "",
                "is_live": True,
                "tags": it.get("tags") or [],
            }))
        return out

    def _followed_via_gql_live_edges(self, client_id: str = "") -> List[Dict[str, Any]]:
        q = """
        query ($first: Int!, $after: Cursor) {
          currentUser {
            id
            login
            displayName
            followedLiveUsers(first: $first, after: $after) {
              pageInfo { hasNextPage }
              edges {
                cursor
                node {
                  id
                  login
                  displayName
                  profileImageURL(width: 70)
                  stream {
                    id
                    title
                    viewersCount
                    createdAt
                    game { name displayName }
                  }
                }
              }
            }
          }
        }
        """
        out: List[Dict[str, Any]] = []
        seen: set = set()
        after: Optional[str] = None
        for _ in range(3):
            res = self._gql(
                q,
                variables={"first": 30, "after": after},
                use_auth=True,
                client_id=client_id or TWITCH_GQL_CLIENT_ID,
            )
            if (res or {}).get("errors"):
                raise TwitchAdapterError(f"GQL followedLiveUsers: {str(res['errors'])[:140]}")
            cu = ((res or {}).get("data") or {}).get("currentUser")
            if not isinstance(cu, dict):
                raise TwitchAdapterError("GQL: currentUser nullo")
            flu = cu.get("followedLiveUsers") or {}
            edges = flu.get("edges") or []
            for ed in edges:
                nd = (ed or {}).get("node") or {}
                lg = str(nd.get("login") or "").strip().lower()
                st = nd.get("stream")
                if not lg or lg in seen or not isinstance(st, dict):
                    continue
                seen.add(lg)
                gm = st.get("game") or {}
                out.append(self._serialize_stream({
                    "login": lg,
                    "display_name": nd.get("displayName") or lg,
                    "avatar_url": nd.get("profileImageURL") or "",
                    "title": st.get("title") or "",
                    "viewers": st.get("viewersCount") or 0,
                    "game": gm.get("displayName") or gm.get("name") or "",
                    "is_live": True,
                }))
            if not (flu.get("pageInfo") or {}).get("hasNextPage") or not edges:
                break
            after = edges[-1].get("cursor")
            if not after:
                break
        return out

    def _followed_via_gql_user_follows(self, username: str, client_id: str = "") -> List[Dict[str, Any]]:
        """Interroga i canali seguiti tramite GQL `user(login) { follows(...) }` (funziona anche senza scope Helix!)."""
        q = """
        query ($login: String!, $cursor: Cursor) {
          user(login: $login) {
            follows(first: 100, after: $cursor) {
              pageInfo { hasNextPage }
              edges {
                cursor
                node {
                  login
                  displayName
                  profileImageURL(width: 70)
                  stream {
                    id
                    title
                    viewersCount
                    previewImageURL(width: 640, height: 360)
                    game { name displayName }
                  }
                }
              }
            }
          }
        }
        """
        out: List[Dict[str, Any]] = []
        seen: set = set()
        cursor: Optional[str] = None
        for _ in range(3):
            res = self._gql(
                q,
                variables={"login": username, "cursor": cursor},
                use_auth=True,
                client_id=client_id or TWITCH_GQL_CLIENT_ID,
            )
            if (res or {}).get("errors"):
                raise TwitchAdapterError(f"GQL follows: {str(res['errors'])[:140]}")
            user_obj = ((res or {}).get("data") or {}).get("user")
            if not isinstance(user_obj, dict):
                raise TwitchAdapterError("GQL: utente non trovato")
            follows = user_obj.get("follows") or {}
            edges = follows.get("edges") or []
            for ed in edges:
                nd = (ed or {}).get("node") or {}
                lg = str(nd.get("login") or "").strip().lower()
                if not lg or lg in seen:
                    continue
                seen.add(lg)
                st = nd.get("stream")
                is_live = isinstance(st, dict) and bool(st.get("id") or st.get("title") or st.get("viewersCount") is not None)
                gm = (st.get("game") or {}) if isinstance(st, dict) else {}
                out.append(self._serialize_stream({
                    "login": lg,
                    "display_name": nd.get("displayName") or lg,
                    "avatar_url": nd.get("profileImageURL") or "",
                    "thumbnail_url": st.get("previewImageURL") if isinstance(st, dict) else "",
                    "title": st.get("title") if isinstance(st, dict) else "",
                    "viewers": st.get("viewersCount") if isinstance(st, dict) else 0,
                    "game": gm.get("displayName") or gm.get("name") or "",
                    "is_live": is_live,
                }))
            has_next = bool((follows.get("pageInfo") or {}).get("hasNextPage"))
            if not has_next or not edges:
                break
            cursor = edges[-1].get("cursor")
            if not cursor:
                break
        return out

    def get_followed_streams(self) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            return {"ok": True, "authenticated": False, "streams": []}

        val = self._validate_oauth_token(token)
        token_cid = str(val.get("client_id") or cfg.get("twitch_client_id") or "").strip()
        scopes = [str(s) for s in (val.get("scopes") or [])]
        user_id = str(val.get("user_id") or cfg.get("twitch_user_id") or "").strip()
        username = str(val.get("login") or cfg.get("twitch_username") or "").strip().lower()
        if not user_id or not username:
            try:
                self.get_auth_status()
                cfg = load_local_config()
                user_id = user_id or str(cfg.get("twitch_user_id") or "").strip()
                username = username or str(cfg.get("twitch_username") or "").strip().lower()
            except Exception:
                pass

        errors: List[str] = []
        streams: Optional[List[Dict[str, Any]]] = None

        # Ordine Client-ID: PRIMA il client_id reale del token (fondamentale per Twitch GQL!)
        ordered_cids = list(dict.fromkeys([
            c for c in (token_cid, TWITCH_TV_CLIENT_ID, TWITCH_ANDROID_CLIENT_ID, TWITCH_GQL_CLIENT_ID) if c
        ]))

        # 1) TwixyEngine nativo (usa lo stesso identico metodo di Twixy!)
        try:
            eng_res = self._followed_via_twixy_engine(token, token_cid, user_id, username)
            if eng_res is not None:
                streams = eng_res
        except Exception as exc:
            errors.append(f"Twixy: {exc}")

        # 2) GQL currentUser.followedLiveUsers (first: 30 paginato) col Client-ID abbinato al token
        if streams is None:
            for cid in ordered_cids:
                try:
                    streams = self._followed_via_gql_live_edges(client_id=cid)
                    break
                except Exception as exc:
                    errors.append(f"GQL live({cid[:6]}): {exc}")

        # 3) Helix /helix/streams/followed col Client-ID reale del token
        if streams is None and user_id:
            try:
                streams = self._followed_via_helix(token, user_id, token_cid or TWITCH_TV_CLIENT_ID)
            except Exception as exc:
                errors.append(f"Helix: {exc}")

        # 4) Fallback GQL user(login) { follows(...) }
        if streams is None and username:
            for cid in ordered_cids[:2]:
                try:
                    streams = self._followed_via_gql_user_follows(username, client_id=cid)
                    break
                except Exception as exc:
                    errors.append(f"GQL follows({cid[:6]}): {exc}")

        if streams is None:
            hint = ""
            if token_cid == TWITCH_GQL_CLIENT_ID and "user:read:follows" not in scopes:
                hint = " Il token salvato non ha i permessi per i seguiti: clicca «Riconnetti Twitch» per rifare l'accesso."
            raise TwitchAdapterError(
                "Errore caricamento canali seguiti." + hint + " [" + (" | ".join(errors[:3]) or "sconosciuto") + "]"
            )
        streams.sort(key=lambda s: (not s["is_live"], -s["viewers"], s["login"]))
        return {"ok": True, "authenticated": True, "streams": streams}

    def get_twixy_settings(self) -> Dict[str, Any]:
        cfg = load_local_config()
        return {
            "ok": True,
            "settings": {
                "stream_mode": str(cfg.get("twitch_stream_mode") or "direct_embed"),
                "default_quality": str(cfg.get("twitch_default_quality") or ""),
                "ad_stripper_enabled": bool(cfg.get("twitch_ad_stripper_enabled", True)),
                "chat_show_timestamps": bool(cfg.get("twitch_chat_show_timestamps", False)),
                "chat_show_badges": bool(cfg.get("twitch_chat_show_badges", True)),
                "chat_enable_third_party_emotes": bool(cfg.get("twitch_chat_enable_third_party_emotes", True)),
                "chat_font_size": int(cfg.get("twitch_chat_font_size") or 13),
            },
        }

    def update_twixy_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        cfg = load_local_config()
        if "stream_mode" in patch and patch["stream_mode"] in ("proxy_first", "direct_embed", "xtra_direct"):
            cfg["twitch_stream_mode"] = patch["stream_mode"]
            cfg["twitch_stream_mode_user_set"] = True
        if "default_quality" in patch:
            cfg["twitch_default_quality"] = str(patch["default_quality"] or "")[:24]
        if "ad_stripper_enabled" in patch:
            cfg["twitch_ad_stripper_enabled"] = bool(patch["ad_stripper_enabled"])
        if "chat_show_timestamps" in patch:
            cfg["twitch_chat_show_timestamps"] = bool(patch["chat_show_timestamps"])
        if "chat_show_badges" in patch:
            cfg["twitch_chat_show_badges"] = bool(patch["chat_show_badges"])
        if "chat_enable_third_party_emotes" in patch:
            cfg["twitch_chat_enable_third_party_emotes"] = bool(patch["chat_enable_third_party_emotes"])
        if "chat_font_size" in patch:
            cfg["twitch_chat_font_size"] = max(11, min(18, int(patch["chat_font_size"] or 13)))
        save_local_config(cfg)
        return self.get_twixy_settings()

    def get_favorites(self) -> Dict[str, Any]:
        cfg = load_local_config()
        favs = [str(x).strip().lower() for x in (cfg.get("twitch_favorites") or []) if str(x).strip()]
        favs = list(dict.fromkeys(favs))
        if not favs:
            return {"ok": True, "favorites": [], "streams": []}

        status_by_login: Dict[str, Dict[str, Any]] = {}
        try:
            eng = self._ensure_engine()
            rows = eng.get_channels_status(favs) or []
            for r in rows:
                if isinstance(r, dict):
                    ser = self._serialize_stream(r)
                    if ser["login"]:
                        status_by_login[ser["login"]] = ser
        except Exception:
            pass

        streams: List[Dict[str, Any]] = []
        for login in favs:
            if login in status_by_login:
                streams.append(status_by_login[login])
            else:
                streams.append(self._serialize_stream({
                    "login": login,
                    "display_name": login,
                    "is_live": False,
                    "viewers": 0,
                }))

        streams.sort(key=lambda s: (not s["is_live"], -s["viewers"], s["login"]))
        return {"ok": True, "favorites": favs, "streams": streams}

    def toggle_favorite(self, channel: str) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale mancante.")
        cfg = load_local_config()
        favs = [str(x).strip().lower() for x in (cfg.get("twitch_favorites") or []) if str(x).strip()]
        favs = list(dict.fromkeys(favs))
        if ch in favs:
            favs.remove(ch)
            is_fav = False
        else:
            favs.insert(0, ch)
            is_fav = True
        cfg["twitch_favorites"] = favs
        save_local_config(cfg)
        return {"ok": True, "channel": ch, "is_favorite": is_fav, "favorites": favs}

    def get_categories(self, query: str = "", limit: int = 60) -> Dict[str, Any]:
        q = str(query or "").strip()
        lim = max(12, min(80, int(limit or 60)))
        seen: Dict[str, Dict[str, Any]] = {}

        def _add_cat(raw: Any) -> None:
            if not isinstance(raw, dict):
                return
            ser = self._serialize_category(raw)
            key = ser["name"].lower()
            if not key:
                return
            prev = seen.get(key)
            if prev is None or ser["viewers"] > prev["viewers"]:
                seen[key] = ser

        if q:
            try:
                res1 = self._gql(
                    """
                    query ($q: String!) {
                      searchFor(userQuery: $q, platform: "web") {
                        games {
                          items {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"q": q},
                    use_auth=False,
                )
                items = (((res1 or {}).get("data") or {}).get("searchFor") or {}).get("games") or {}
                for it in items.get("items") or []:
                    _add_cat(it)
            except Exception:
                pass

            try:
                res2 = self._gql(
                    """
                    query ($q: String!, $first: Int!) {
                      searchCategories(query: $q, first: $first) {
                        edges {
                          node {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"q": q, "first": 40},
                    use_auth=False,
                )
                edges = (((res2 or {}).get("data") or {}).get("searchCategories") or {}).get("edges") or []
                for ed in edges:
                    _add_cat((ed or {}).get("node"))
            except Exception:
                pass
        else:
            try:
                res_top = self._gql(
                    """
                    query ($first: Int!) {
                      gameTop(first: $first) {
                        edges {
                          node {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"first": lim},
                    use_auth=False,
                )
                edges = (((res_top or {}).get("data") or {}).get("gameTop") or {}).get("edges") or []
                for ed in edges:
                    _add_cat((ed or {}).get("node"))
            except Exception:
                pass

            if len(seen) < 20:
                try:
                    eng = self._ensure_engine()
                    for c in eng.fetch_top_categories(limit=lim) or []:
                        _add_cat(c)
                except Exception:
                    pass

        categories = sorted(seen.values(), key=lambda c: (-c["viewers"], c["display_name"].lower()))
        return {"ok": True, "query": q, "categories": categories[:lim]}

    def get_home(self, category: str = "", limit: int = 36) -> Dict[str, Any]:
        try:
            eng = self._ensure_engine()
            cats_res = self.get_categories(limit=60)
            categories = cats_res.get("categories") or []

            target_cat = str(category or "").strip()
            if not target_cat:
                target_cat = categories[0]["name"] if categories else "Just Chatting"

            raw_streams = eng.fetch_category_streams(target_cat, limit=max(12, min(60, int(limit or 36)))) or []
            streams = [self._serialize_stream(s) for s in raw_streams if isinstance(s, dict)]
            streams.sort(key=lambda s: s["viewers"], reverse=True)
            return {
                "ok": True,
                "active_category": target_cat,
                "categories": categories,
                "streams": streams,
            }
        except Exception as exc:
            raise TwitchAdapterError(f"Errore caricamento Twitch: {exc}") from exc

    def search(self, query: str) -> Dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            return {"ok": True, "query": "", "streams": []}
        try:
            eng = self._ensure_engine()
            raw = eng.search_channels(q, limit=30) or []
            streams = [self._serialize_stream(s) for s in raw if isinstance(s, dict)]
            streams.sort(key=lambda s: (not s["is_live"], -s["viewers"]))
            return {"ok": True, "query": q, "streams": streams}
        except Exception as exc:
            raise TwitchAdapterError(f"Errore ricerca Twitch: {exc}") from exc

    def get_channel_vods(self, channel: str, limit: int = 24) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")
        try:
            eng = self._ensure_engine()
            raw_vods = eng.get_channel_vods(ch, limit=int(limit)) or []
            vods = [
                {
                    "id": str(v.get("id") or ""),
                    "channel": ch,
                    "display_name": str(v.get("display_name") or ch),
                    "title": str(v.get("title") or "VOD Twitch"),
                    "duration": int(v.get("duration") or 0),
                    "views": int(v.get("views") or 0),
                    "created_at": str(v.get("created_at") or ""),
                    "game": str(v.get("game") or ""),
                    "thumbnail_url": str(v.get("thumb_url") or ""),
                    "avatar_url": str(v.get("avatar_url") or ""),
                    "sub_only": bool(v.get("sub_only")),
                }
                for v in raw_vods
                if isinstance(v, dict) and v.get("id")
            ]
            return {"ok": True, "channel": ch, "vods": vods}
        except Exception as exc:
            raise TwitchAdapterError(f"Impossibile recuperare i VOD di {ch}: {exc}") from exc

    def extract_live_stream(self, channel: str, preferred_quality: str = "") -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")
        cfg = load_local_config()
        stream_mode = str(cfg.get("twitch_stream_mode") or "direct_embed")
        ad_stripper_on = bool(cfg.get("twitch_ad_stripper_enabled", True))
        if not preferred_quality:
            preferred_quality = str(cfg.get("twitch_default_quality") or "")
        try:
            eng = self._ensure_engine()
            res = eng.get_live_stream_qualities(ch, mode=stream_mode)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore connessione Twitch per {ch}: {exc}") from exc

        primary_map: Dict[str, str] = {}
        backup_map: Dict[str, str] = {}
        mode_label = ""
        if isinstance(res, tuple):
            if len(res) >= 1 and isinstance(res[0], dict):
                primary_map = res[0]
            if len(res) >= 2 and isinstance(res[1], dict):
                backup_map = res[1]
            if len(res) >= 3:
                mode_label = str(res[2] or "")
        elif isinstance(res, dict):
            primary_map = res

        if not primary_map:
            raise TwitchOfflineError(f"Il canale {ch} è attualmente offline.", channel=ch)

        qualities = [
            k for k in primary_map.keys()
            if "audio" not in k.lower() and "video only" not in k.lower()
        ]
        if not qualities:
            qualities = list(primary_map.keys())
        chosen_q = preferred_quality if preferred_quality in primary_map else qualities[0]
        primary_url = str(primary_map[chosen_q])

        def _q_height(label: str) -> int:
            low = str(label or "").lower()
            if "audio" in low or "video only" in low:
                return 0
            m = re.search(r"(\d{3,4})p", low)
            if m:
                return int(m.group(1))
            if "source" in low or "chunked" in low or "best" in low:
                return 1080
            return 0

        def _same_tier_backups(bmap: Dict[str, str], target_q: str, skip_url: str) -> List[str]:
            if not bmap:
                return []
            target_h = _q_height(target_q)
            min_h = 900 if target_h >= 900 else (720 if target_h >= 720 else target_h)
            out: List[str] = []
            exact = str(bmap.get(target_q) or "")
            if exact and exact != skip_url:
                out.append(exact)
            ranked = sorted(bmap.items(), key=lambda kv: _q_height(kv[0]), reverse=True)
            for k, u in ranked:
                if not u or u == skip_url or u in out:
                    continue
                kh = _q_height(k)
                if kh <= 0:
                    continue
                if min_h > 0 and kh < min_h:
                    continue
                out.append(str(u))
                if len(out) >= 4:
                    break
            return out

        extra_backups = _same_tier_backups(backup_map, chosen_q, primary_url)
        backup_url = extra_backups[0] if extra_backups else ""

        upstream_url = primary_url
        slot_id = "main"
        if ad_stripper_on:
            try:
                ad_srv = self._ensure_ad_server()

                def _refresh_cb() -> tuple:
                    try:
                        if hasattr(eng, "refresh_slot_urls"):
                            return eng.refresh_slot_urls(ch, chosen_q)
                        r_new = eng.get_live_stream_qualities(ch, mode=stream_mode)
                        pm = r_new[0] if isinstance(r_new, tuple) and r_new and isinstance(r_new[0], dict) else {}
                        bm = r_new[1] if isinstance(r_new, tuple) and len(r_new) >= 2 and isinstance(r_new[1], dict) else {}
                        np = pm.get(chosen_q) or (next(iter(pm.values()), None) if pm else None)
                        nb = _same_tier_backups(bm, chosen_q, str(np or ""))
                        return np, nb
                    except Exception:
                        return None, []

                try:
                    local_ad_free = ad_srv.set_target_stream(
                        primary_url,
                        backup_url=backup_url or (extra_backups[0] if extra_backups else None),
                        backup_urls=extra_backups,
                        is_vod=False,
                        slot_id=slot_id,
                        refresh_cb=_refresh_cb,
                    )
                except TypeError:
                    local_ad_free = ad_srv.set_target_stream(
                        primary_url,
                        backup_url=backup_url,
                        is_vod=False,
                        slot_id=slot_id,
                    )
                if isinstance(local_ad_free, str) and local_ad_free.startswith("http"):
                    upstream_url = local_ad_free
            except Exception:
                upstream_url = primary_url

        with self._lock:
            self._active_live_channel = ch
            self._active_live_primary_url = primary_url
            self._active_live_slot_id = slot_id

        status_info: Dict[str, Any] = {}
        try:
            st_list = eng.get_channels_status([ch]) or []
            if st_list and isinstance(st_list[0], dict):
                status_info = self._serialize_stream(st_list[0])
        except Exception:
            pass

        return {
            "ok": True,
            "source": "twitch",
            "channel": ch,
            "display_name": status_info.get("display_name") or ch,
            "title": status_info.get("title") or f"{ch} — Live su Twitch",
            "game": status_info.get("game") or "",
            "viewers": status_info.get("viewers") or 0,
            "avatar_url": status_info.get("avatar_url") or "",
            "stream_type": "hls",
            "is_live": True,
            "quality": chosen_q,
            "qualities": qualities,
            "mode_label": mode_label,
            "upstream_url": upstream_url,
            "backup_upstream_url": primary_url if upstream_url != primary_url else backup_url,
            "referer": "https://www.twitch.tv/",
            "origin": "https://www.twitch.tv",
        }

    def extract_vod_stream(self, vod_id: str, channel: str = "", preferred_quality: str = "") -> Dict[str, Any]:
        vid = str(vod_id or "").strip()
        if not vid:
            raise TwitchAdapterError("ID VOD Twitch mancante.")
        try:
            eng = self._ensure_engine()
            vod_info = {"id": vid, "channel": str(channel or "").strip().lower()}
            res = eng.get_vod_qualities(vod_info)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore estrazione VOD {vid}: {exc}") from exc

        qual_map: Dict[str, str] = {}
        if isinstance(res, tuple) and res and isinstance(res[0], dict):
            qual_map = res[0]
        elif isinstance(res, dict):
            qual_map = res

        if not qual_map:
            raise TwitchAdapterError(f"Flusso VOD {vid} non disponibile (potrebbe essere riservato agli abbonati).")

        qualities = [k for k in qual_map.keys() if "audio" not in k.lower()] or list(qual_map.keys())
        chosen_q = preferred_quality if preferred_quality in qual_map else qualities[0]
        return {
            "ok": True,
            "source": "twitch",
            "vod_id": vid,
            "channel": str(channel or "").strip().lower(),
            "stream_type": "hls",
            "is_live": False,
            "quality": chosen_q,
            "qualities": qualities,
            "upstream_url": str(qual_map[chosen_q]),
            "referer": "https://www.twitch.tv/",
            "origin": "https://www.twitch.tv",
        }

    @staticmethod
    def _find_ffmpeg_bin() -> str:
        found = shutil.which("ffmpeg")
        if found:
            return found
        candidates = [
            MODULE_DIR / "bin" / "ffmpeg.exe",
            RESOURCES_DIR / "bin" / "ffmpeg.exe",
            RESOURCES_DIR / "ffmpeg.exe",
            PROJECT_ROOT / "build_assets" / "bin" / "ffmpeg.exe",
            PROJECT_ROOT / "vendor" / "twixy" / "ffmpeg.exe",
            PROJECT_ROOT / "vendor" / "ffmpeg" / "ffmpeg.exe",
            PROJECT_ROOT.parent / "Twixy Claude" / "ffmpeg.exe",
            PROJECT_ROOT.parent / "Twixy Complete" / "ffmpeg.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
        ]
        for cand in candidates:
            try:
                if cand.is_file():
                    return str(cand)
            except Exception:
                continue
        return ""

    @staticmethod
    def _clips_output_dir() -> Path:
        home = Path.home()
        videos_dir = home / "Videos"
        base = videos_dir if videos_dir.is_dir() else home
        out_dir = base / "SCENA Clips"
        out_dir.mkdir(parents=True, exist_ok=True)
        return out_dir

    def _get_buffered_live_segments(self, channel: str) -> List[Dict[str, Any]]:
        ch = str(channel or "").strip().lower()
        ad_srv = self._ad_server
        if ad_srv is None:
            return []
        try:
            lock = getattr(ad_srv, "_lock", None)
            slots = getattr(ad_srv, "slots", None)
            if not isinstance(slots, dict):
                return []
            if lock is not None:
                with lock:
                    sl = slots.get("main") or slots.get(f"scena_{ch}")
                    segs = list((sl or {}).get("live_segments") or [])
            else:
                sl = slots.get("main") or slots.get(f"scena_{ch}")
                segs = list((sl or {}).get("live_segments") or [])
            if self._active_live_channel and ch and self._active_live_channel != ch and slots.get(f"scena_{ch}") is None:
                return []
            return [dict(s) for s in segs if isinstance(s, dict)]
        except Exception:
            return []

    def get_clip_buffer_status(self, channel: str) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        segs = self._get_buffered_live_segments(ch)
        total_sec = sum(float(s.get("duration") or 2.0) for s in segs)
        return {
            "ok": True,
            "channel": ch,
            "buffered_sec": round(total_sec, 1),
            "segments_count": len(segs),
            "has_ffmpeg": bool(self._find_ffmpeg_bin()),
            "clips_dir": str(self._clips_output_dir()),
        }

    def _fetch_live_segments_direct(self, channel: str) -> List[Dict[str, Any]]:
        """Fallback se il buffer locale AdStripper è ancora vuoto: legge i segmenti correnti dalla playlist live."""
        ch = str(channel or "").strip().lower()
        pl_url = ""
        with self._lock:
            if self._active_live_channel == ch and self._active_live_primary_url:
                pl_url = self._active_live_primary_url
        if not pl_url:
            eng = self._ensure_engine()
            cfg = load_local_config()
            mode = str(cfg.get("twitch_stream_mode") or "direct_embed")
            res = eng.get_live_stream_qualities(ch, mode=mode)
            qmap = res[0] if isinstance(res, tuple) and res and isinstance(res[0], dict) else (res if isinstance(res, dict) else {})
            if qmap:
                pl_url = str(next(iter(qmap.values())))
        if not pl_url:
            return []

        r = self._http.get(pl_url, timeout=10)
        if r.status_code != 200 or "#EXTM3U" not in r.text:
            return []

        base_url = r.url or pl_url
        segs: List[Dict[str, Any]] = []
        cur_dur = 2.0
        cur_map = ""
        for raw_ln in r.text.splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            if ln.startswith("#EXT-X-MAP:"):
                m = re.search(r'URI="([^"]+)"', ln)
                if m:
                    cur_map = urllib.parse.urljoin(base_url, m.group(1))
            elif ln.startswith("#EXTINF:"):
                try:
                    cur_dur = float(ln.split(":", 1)[1].split(",", 1)[0].strip())
                except Exception:
                    cur_dur = 2.0
            elif not ln.startswith("#"):
                seg_u = urllib.parse.urljoin(base_url, ln)
                ext = ".m4s" if ".m4s" in seg_u.lower() or ".mp4" in seg_u.lower() else ".ts"
                segs.append({
                    "url": seg_u,
                    "duration": cur_dur,
                    "ext": ext,
                    "map_url": cur_map,
                    "local_path": "",
                    "map_local_path": "",
                })
                cur_dur = 2.0
        return segs

    def create_clip(self, channel: str, title: str = "", duration_sec: int = 30) -> Dict[str, Any]:
        """Sistema Clip Studio locale identico a Twixy Claude: ritaglia dal buffer HLS live ed esporta .mp4 (o .ts) su PC."""
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")

        target_sec = max(5.0, min(180.0, float(duration_sec or 30)))

        # 1) Recupera i segmenti dal buffer locale continuo di AdStripperHLSServer (come Twixy Claude)
        segs = self._get_buffered_live_segments(ch)
        if not segs and self._ad_server is not None:
            try:
                self._ad_server.fetch_and_strip_ads("main", from_poller=True)
                time.sleep(0.25)
                segs = self._get_buffered_live_segments(ch)
            except Exception:
                pass
        if not segs:
            segs = self._fetch_live_segments_direct(ch)
        if not segs:
            raise TwitchAdapterError(
                f"Buffer live non ancora disponibile per {ch}. Attendi qualche secondo di riproduzione e riprova."
            )

        # 2) Seleziona gli ultimi N segmenti che coprono target_sec
        selected: List[Dict[str, Any]] = []
        acc = 0.0
        for ent in reversed(segs):
            selected.append(ent)
            acc += max(0.5, float(ent.get("duration") or 2.0))
            if acc >= target_sec:
                break
        selected.reverse()

        # 3) Assicura che ogni segmento esista localmente su disco
        tmp_dir = Path(tempfile.mkdtemp(prefix="scena_clip_"))
        local_files: List[Path] = []
        init_map_path: Optional[Path] = None
        is_fmp4 = False

        try:
            for idx, ent in enumerate(selected):
                lp_raw = str(ent.get("local_path") or "").strip()
                ext_raw = str(ent.get("ext") or "").strip().lower()
                seg_url = str(ent.get("url") or "").strip()
                if not ext_raw:
                    ext_raw = ".m4s" if (".m4s" in seg_url.lower() or ".mp4" in seg_url.lower()) else ".ts"
                if ext_raw in (".m4s", ".mp4", "m4s", "mp4"):
                    is_fmp4 = True
                if not ext_raw.startswith("."):
                    ext_raw = "." + ext_raw

                # Eventuale init segment fMP4 (#EXT-X-MAP)
                if init_map_path is None:
                    mlp = str(ent.get("map_local_path") or "").strip()
                    if mlp and os.path.isfile(mlp) and os.path.getsize(mlp) > 0:
                        init_map_path = Path(mlp)
                    elif ent.get("map_url"):
                        try:
                            rm = self._http.get(str(ent["map_url"]), timeout=6)
                            if rm.status_code == 200 and rm.content:
                                mp_dst = tmp_dir / "init.mp4"
                                mp_dst.write_bytes(rm.content)
                                init_map_path = mp_dst
                                is_fmp4 = True
                        except Exception:
                            pass

                if lp_raw and os.path.isfile(lp_raw) and os.path.getsize(lp_raw) > 0:
                    local_files.append(Path(lp_raw))
                    continue

                if seg_url:
                    try:
                        rs = self._http.get(seg_url, timeout=8)
                        if rs.status_code == 200 and rs.content:
                            dst = tmp_dir / f"seg_{idx:04d}{ext_raw}"
                            dst.write_bytes(rs.content)
                            local_files.append(dst)
                    except Exception:
                        continue

            if not local_files:
                raise TwitchAdapterError(
                    f"Nessun segmento video pronto per la clip su {ch}. Riprova tra 2-3 secondi."
                )

            # 4) Costruisci nome file in ~/Videos/SCENA Clips/
            out_dir = self._clips_output_dir()
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_title = re.sub(r"[^a-zA-Z0-9_\- ]+", "", str(title or "").strip()).strip().replace(" ", "_")[:36]
            base_name = f"{ch}_{safe_title}_{stamp}" if safe_title else f"{ch}_{stamp}_{int(round(acc))}s"

            ffmpeg_bin = self._find_ffmpeg_bin()
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            out_path: Optional[Path] = None

            if ffmpeg_bin:
                mp4_target = out_dir / f"{base_name}.mp4"
                if is_fmp4 and init_map_path and init_map_path.is_file():
                    raw_fmp4 = tmp_dir / "combined.mp4"
                    with raw_fmp4.open("wb") as wf:
                        wf.write(init_map_path.read_bytes())
                        for lf in local_files:
                            wf.write(lf.read_bytes())
                    cmd = [
                        ffmpeg_bin, "-y", "-v", "error",
                        "-i", str(raw_fmp4),
                        "-c", "copy", "-movflags", "+faststart",
                        str(mp4_target),
                    ]
                    proc = subprocess.run(cmd, capture_output=True, timeout=45, creationflags=creationflags)
                    if proc.returncode == 0 and mp4_target.is_file() and mp4_target.stat().st_size > 0:
                        out_path = mp4_target
                else:
                    concat_txt = tmp_dir / "concat.txt"
                    lines = []
                    for lf in local_files:
                        escaped = lf.resolve().as_posix().replace("'", "'\\''")
                        lines.append(f"file '{escaped}'")
                    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")

                    for extra_flags in (
                        ["-c", "copy", "-movflags", "+faststart"],
                        ["-fflags", "+genpts", "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart"],
                    ):
                        cmd = [
                            ffmpeg_bin, "-y", "-v", "error",
                            "-f", "concat", "-safe", "0",
                            "-i", str(concat_txt),
                            *extra_flags,
                            str(mp4_target),
                        ]
                        proc = subprocess.run(cmd, capture_output=True, timeout=45, creationflags=creationflags)
                        if proc.returncode == 0 and mp4_target.is_file() and mp4_target.stat().st_size > 0:
                            out_path = mp4_target
                            break

            # Fallback senza FFmpeg (o se remux fallisce): salva direttamente stream concatenato .ts / .mp4
            if out_path is None:
                ext_out = ".mp4" if (is_fmp4 and init_map_path) else ".ts"
                fb_target = out_dir / f"{base_name}{ext_out}"
                with fb_target.open("wb") as wf:
                    if is_fmp4 and init_map_path and init_map_path.is_file():
                        wf.write(init_map_path.read_bytes())
                    for lf in local_files:
                        wf.write(lf.read_bytes())
                out_path = fb_target

            size_bytes = out_path.stat().st_size if out_path.is_file() else 0
            total_buffered = sum(float(s.get("duration") or 2.0) for s in segs)
            return {
                "ok": True,
                "mode": "local",
                "channel": ch,
                "display_name": ch,
                "slug": out_path.stem,
                "clip_url": str(out_path),
                "edit_url": str(out_path.parent),
                "file_path": str(out_path),
                "file_name": out_path.name,
                "folder_path": str(out_path.parent),
                "duration_sec": round(acc, 1),
                "buffered_sec": round(total_buffered, 1),
                "size_bytes": int(size_bytes),
                "used_ffmpeg": bool(ffmpeg_bin and out_path.suffix.lower() == ".mp4"),
                "title": str(title or "").strip() or f"Clip {ch} ({int(round(acc))}s)",
            }
        finally:
            try:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass

    def shutdown(self) -> None:
        if self._ad_server is not None:
            try:
                self._ad_server.shutdown()
            except Exception:
                pass
            self._ad_server = None
```

## FILE: modules_src/twitch/twitch_chat.py
```python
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
```

## FILE: src/modules/twitch/components/TwitchChatPanel.module.css
```css
.panel {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 340px;
  min-width: 300px;
  max-height: 680px;
  height: 100%;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  overflow: hidden;
}

.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-subtle-color);
  background-color: var(--side-nav-color);
}

.headerLeft {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.headerActions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--warning-color);
  flex-shrink: 0;
}

.dotOn {
  background-color: var(--success-color);
}

.title {
  font-size: 13px;
  font-weight: 600;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.banner {
  margin: 6px 8px 0;
  padding: 7px 9px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.bannerHype {
  border-color: var(--accent-fg);
}

.bannerTreasure {
  border-color: #f59e0b;
}

.bannerGolden {
  border-color: #eab308;
}

.bannerHeader {
  display: flex;
  align-items: center;
  gap: 6px;
}

.bannerBadge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border-radius: 4px;
  background-color: var(--primary-color);
  color: var(--primary-color-text);
  font-size: 10px;
  font-weight: 600;
  white-space: nowrap;
}

.lvlPill {
  padding: 2px 6px;
  border-radius: 4px;
  background-color: var(--side-nav-active-color);
  color: var(--accent-fg);
  font-size: 10px;
  font-weight: 700;
}

.timerText {
  font-size: 11px;
  font-weight: 600;
  color: var(--accent-fg);
}

.bannerBtns {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 2px;
}

.bannerBody {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.progressRow {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--secondary-text-color);
}

.progressTrack {
  flex: 1;
  height: 6px;
  border-radius: 3px;
  background-color: var(--border-subtle-color);
  overflow: hidden;
}

.progressFill {
  height: 100%;
  background-color: var(--accent-fg);
  border-radius: 3px;
  transition: width 250ms ease;
}

.hypeMeta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 11px;
  color: var(--secondary-text-color);
}

.conductorRow,
.rewardRow {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.miniAvatar {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  object-fit: cover;
}

.pinSender {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pinText {
  font-size: 12px;
  color: var(--primary-text-color);
  line-height: 1.4;
  word-break: break-word;
}

.pollTitle {
  font-size: 12px;
  font-weight: 600;
  color: var(--primary-text-color);
}

.pollChoices {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.pollChoice {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.pollChoiceTop {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: var(--secondary-text-color);
}

.predWinner {
  color: var(--success-color);
}

.dimNote {
  font-size: 11px;
  color: var(--tertiary-text-color);
}

.messages {
  flex: 1;
  min-height: 280px;
  overflow-y: auto;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  line-height: 1.45;
}

.msgRow {
  word-break: break-word;
}

.msgSystem {
  padding: 4px 6px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  border-left: 2px solid var(--accent-fg);
  font-size: 12px;
}

.msgFirst {
  padding: 3px 6px;
  border-radius: 4px;
  border-left: 2px solid var(--warning-color);
}

.replyHint {
  font-size: 11px;
  color: var(--tertiary-text-color);
  margin-bottom: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.msgLine {
  display: block;
}

.ts {
  font-size: 11px;
  color: var(--tertiary-text-color);
  margin-right: 5px;
  font-variant-numeric: tabular-nums;
}

.badges {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-right: 4px;
  vertical-align: middle;
}

.badgeImg {
  width: 16px;
  height: 16px;
  vertical-align: -3px;
}

.user {
  font-weight: 600;
  color: var(--accent-fg);
}

.colon {
  color: var(--tertiary-text-color);
}

.msgText {
  color: var(--primary-text-color);
}

.actionText {
  font-style: italic;
  color: var(--secondary-text-color);
}

.emoteImg {
  height: 22px;
  width: auto;
  vertical-align: middle;
  margin: 0 2px;
}

.resumeScrollBtn {
  align-self: center;
  margin: 0 8px 6px;
  padding: 4px 10px;
  border-radius: 12px;
  border: 1px solid var(--accent-fg);
  background-color: var(--side-nav-color);
  color: var(--primary-text-color);
  font-size: 11px;
}

.pickerPopover {
  position: absolute;
  left: 8px;
  right: 8px;
  bottom: 54px;
  max-height: 260px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  background-color: var(--side-nav-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  box-shadow: 0 4px 14px var(--primary-shadow-color);
  z-index: 20;
}

.pickerTabs {
  display: flex;
  align-items: center;
  gap: 4px;
}

.pickerTabBtn {
  flex: 1;
  height: 26px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 11px;
  font-weight: 500;
}

.pickerTabBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.pickerSearch {
  height: 28px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.pickerGrid {
  flex: 1;
  overflow-y: auto;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(36px, 1fr));
  gap: 4px;
}

.emotePickBtn,
.emojiBtn {
  height: 34px;
  border-radius: 4px;
  border: 1px solid transparent;
  background: transparent;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
}

.emotePickBtn:hover,
.emojiBtn:hover {
  background-color: var(--side-nav-hover-color);
  border-color: var(--accent-fg);
}

.emotePickImg {
  max-width: 28px;
  max-height: 28px;
  object-fit: contain;
}

.composer {
  padding: 8px;
  border-top: 1px solid var(--border-subtle-color);
  background-color: var(--side-nav-color);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.composerRow {
  display: flex;
  align-items: center;
  gap: 6px;
}

.chatInput {
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 13px;
}

.chatInput:focus {
  outline: none;
  border-color: var(--accent-fg);
}

.sendErr {
  font-size: 11px;
  color: var(--destructive-color);
}

.iconBtn {
  width: 26px;
  height: 26px;
  border-radius: 4px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--secondary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.iconBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.iconBtnActive {
  border-color: var(--accent-fg);
  color: var(--accent-fg);
}

.tinyBtn {
  height: 22px;
  padding: 0 6px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 10px;
}
```

## FILE: src/modules/twitch/components/TwitchChatPanel.tsx
```tsx
import { type FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  ChevronDown,
  ChevronUp,
  Flame,
  Pin,
  Send,
  Settings,
  Smile,
  Sparkles,
  X,
} from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  ITwitchChatMessage,
  ITwitchEmoteCatalog,
  ITwitchLiveExtras,
  ITwixySettings,
} from '@/shared/types/scena.types';
import styles from './TwitchChatPanel.module.css';

interface ITwitchChatPanelProps {
  channel: string;
  onOpenSettings?: () => void;
}

function fmtMmSs(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
}

function fmtTime(ts: number): string {
  try {
    const d = new Date(ts * 1000);
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  } catch {
    return '';
  }
}

export function TwitchChatPanel({ channel, onOpenSettings }: ITwitchChatPanelProps) {
  const cleanChannel = channel.trim().toLowerCase();
  const [messages, setMessages] = useState<ITwitchChatMessage[]>([]);
  const [connected, setConnected] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [input, setInput] = useState('');
  const [sendErr, setSendErr] = useState('');
  const [sending, setSending] = useState(false);

  const [extras, setExtras] = useState<ITwitchLiveExtras | null>(null);
  const [hypeCollapsed, setHypeCollapsed] = useState(false);
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(() => new Set());
  const [pinIndex, setPinIndex] = useState(0);
  const [hypeRemSec, setHypeRemSec] = useState(0);

  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerTab, setPickerTab] = useState<'channel' | 'global' | 'emoji'>('channel');
  const [pickerSearch, setPickerSearch] = useState('');
  const [emoteCatalog, setEmoteCatalog] = useState<ITwitchEmoteCatalog | null>(null);
  const [twixySettings, setTwixySettings] = useState<ITwixySettings | null>(null);

  const [autoScroll, setAutoScroll] = useState(true);
  const listRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  // Carica impostazioni Twixy e catalogo emote
  useEffect(() => {
    if (!cleanChannel) return;
    let alive = true;
    scenaClient.getTwixySettings().then((r) => {
      if (alive) setTwixySettings(r.settings);
    }).catch(() => {});
    scenaClient.getTwitchEmotes(cleanChannel).then((r) => {
      if (alive) setEmoteCatalog(r);
    }).catch(() => {});
    return () => {
      alive = false;
    };
  }, [cleanChannel]);

  // Connessione SSE IRC chat live
  useEffect(() => {
    if (!cleanChannel) return;
    setMessages([]);
    setConnected(false);
    setSendErr('');
    const unsub = scenaClient.subscribeTwitchChat(cleanChannel, (frame) => {
      if (frame.type === 'init') {
        setMessages(frame.history || []);
        if (frame.status) {
          setConnected(Boolean(frame.status.connected));
          setAuthenticated(Boolean(frame.status.authenticated));
        }
      } else if (frame.type === 'status' && frame.data) {
        setConnected(Boolean(frame.data.connected));
        setAuthenticated(Boolean(frame.data.authenticated));
      } else if (frame.type === 'message' && frame.data) {
        setMessages((prev) => {
          const next = [...prev, frame.data as ITwitchChatMessage];
          return next.length > 180 ? next.slice(-140) : next;
        });
      }
    });
    return unsub;
  }, [cleanChannel]);

  // Polling Hype Train, Sondaggi, Pronostici e Messaggi Fissati ogni 10s
  useEffect(() => {
    if (!cleanChannel) return;
    let alive = true;
    const load = () => {
      scenaClient
        .getTwitchLiveExtras(cleanChannel)
        .then((res) => {
          if (!alive) return;
          setExtras(res);
          setHypeRemSec(res.hype_train?.remaining_seconds || 0);
        })
        .catch(() => {});
    };
    load();
    const timer = window.setInterval(load, 10_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [cleanChannel]);

  // Countdown 1s per Hype Train
  useEffect(() => {
    if (hypeRemSec <= 0) return;
    const t = window.setInterval(() => {
      setHypeRemSec((s) => (s > 0 ? s - 1 : 0));
    }, 1000);
    return () => window.clearInterval(t);
  }, [hypeRemSec > 0]);

  // Auto-scroll chat
  useEffect(() => {
    if (!autoScroll || !listRef.current) return;
    listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [messages, autoScroll]);

  const handleScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    setAutoScroll(atBottom);
  };

  const handleSend = async (e: FormEvent) => {
    e.preventDefault();
    const txt = input.trim();
    if (!txt || sending) return;
    setSendErr('');
    setSending(true);
    try {
      await scenaClient.sendTwitchChatMessage(cleanChannel, txt);
      setInput('');
      setPickerOpen(false);
    } catch (err) {
      setSendErr(err instanceof Error ? err.message : 'Impossibile inviare il messaggio.');
    } finally {
      setSending(false);
    }
  };

  const insertToken = (tok: string) => {
    setInput((prev) => {
      const sep = prev && !prev.endsWith(' ') ? ' ' : '';
      return `${prev}${sep}${tok} `;
    });
    inputRef.current?.focus();
  };

  const dismiss = (id: string) => {
    setDismissedIds((prev) => {
      const next = new Set(prev);
      next.add(id);
      return next;
    });
  };

  const restoreAllBanners = () => setDismissedIds(new Set());

  const hype = extras?.hype_train && hypeRemSec > 0 && !dismissedIds.has(`hype:${extras.hype_train.id}`)
    ? extras.hype_train
    : null;

  const visiblePins = (extras?.pinned_messages || []).filter((p) => !dismissedIds.has(`pin:${p.id}`));
  const activePin = visiblePins.length > 0 ? visiblePins[pinIndex % visiblePins.length] : null;

  const poll = extras?.active_poll && !dismissedIds.has(`poll:${extras.active_poll.id}`)
    ? extras.active_poll
    : null;

  const pred = extras?.active_prediction && !dismissedIds.has(`pred:${extras.active_prediction.id}`)
    ? extras.active_prediction
    : null;

  const hasDismissedActive =
    (extras?.hype_train && hypeRemSec > 0 && dismissedIds.has(`hype:${extras.hype_train.id}`)) ||
    (extras?.pinned_messages || []).some((p) => dismissedIds.has(`pin:${p.id}`)) ||
    (extras?.active_poll && dismissedIds.has(`poll:${extras.active_poll.id}`)) ||
    (extras?.active_prediction && dismissedIds.has(`pred:${extras.active_prediction.id}`));

  const filteredPickerEmotes = useMemo(() => {
    const q = pickerSearch.trim().toLowerCase();
    const list =
      pickerTab === 'channel'
        ? emoteCatalog?.channel_emotes || []
        : emoteCatalog?.global_emotes || [];
    if (!q) return list;
    return list.filter((e) => e.name.toLowerCase().includes(q));
  }, [emoteCatalog, pickerTab, pickerSearch]);

  const showBadges = twixySettings?.chat_show_badges ?? true;
  const showTs = twixySettings?.chat_show_timestamps ?? false;
  const fontSize = twixySettings?.chat_font_size ?? 13;

  return (
    <aside className={styles.panel} aria-label={`Chat live di ${cleanChannel}`}>
      <header className={styles.header}>
        <div className={styles.headerLeft}>
          <span className={`${styles.dot} ${connected ? styles.dotOn : ''}`} />
          <strong className={styles.title}>Chat · #{cleanChannel}</strong>
        </div>
        <div className={styles.headerActions}>
          {hasDismissedActive ? (
            <button type="button" className={styles.tinyBtn} onClick={restoreAllBanners} title="Mostra banner nascosti">
              Mostra banner
            </button>
          ) : null}
          {onOpenSettings ? (
            <button type="button" className={styles.iconBtn} onClick={onOpenSettings} title="Impostazioni Twixy">
              <Settings size={14} />
            </button>
          ) : null}
        </div>
      </header>

      {/* Banner Hype Train / Treno del Tesoro / Golden Kappa */}
      {hype ? (
        <div
          className={`${styles.banner} ${
            hype.kind === 'treasure'
              ? styles.bannerTreasure
              : hype.kind === 'golden'
                ? styles.bannerGolden
                : styles.bannerHype
          }`}
        >
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Flame size={12} />
              {hype.kind === 'treasure'
                ? 'Treno del Tesoro'
                : hype.kind === 'golden'
                  ? 'Golden Kappa'
                  : 'Hype Train'}
            </span>
            <span className={styles.lvlPill}>LVL {hype.level}</span>
            <span className={`${styles.timerText} tabular-nums`}>{fmtMmSs(hypeRemSec)}</span>
            <div className={styles.bannerBtns}>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => setHypeCollapsed((v) => !v)}
                aria-label={hypeCollapsed ? 'Espandi treno' : 'Comprimi treno'}
              >
                {hypeCollapsed ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
              </button>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => dismiss(`hype:${hype.id}`)}
                aria-label="Chiudi banner treno"
              >
                <X size={13} />
              </button>
            </div>
          </div>
          {!hypeCollapsed ? (
            <div className={styles.bannerBody}>
              <div className={styles.progressRow}>
                <div className={styles.progressTrack}>
                  <div className={styles.progressFill} style={{ width: `${hype.pct}%` }} />
                </div>
                <span className="tabular-nums">{hype.pct}%</span>
              </div>
              <div className={styles.hypeMeta}>
                {hype.conductor ? (
                  <span className={styles.conductorRow}>
                    {hype.conductor.avatar_url ? (
                      <img className={styles.miniAvatar} src={hype.conductor.avatar_url} alt="" />
                    ) : null}
                    Conduttore: <strong>{hype.conductor.name}</strong>
                  </span>
                ) : (
                  <span>Totale: {hype.total}</span>
                )}
                {hype.reward_emote_urls.length > 0 ? (
                  <span className={styles.rewardRow}>
                    {hype.reward_emote_urls.map((u) => (
                      <img key={u} className={styles.emoteImg} src={u} alt="Premio" />
                    ))}
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Banner Messaggio Fissato */}
      {activePin ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Pin size={11} />
              Fissato
            </span>
            <strong
              className={styles.pinSender}
              style={activePin.sender_color ? { color: activePin.sender_color } : undefined}
            >
              {activePin.sender_name}
            </strong>
            <div className={styles.bannerBtns}>
              {visiblePins.length > 1 ? (
                <button
                  type="button"
                  className={styles.tinyBtn}
                  onClick={() => setPinIndex((i) => i + 1)}
                >
                  {(pinIndex % visiblePins.length) + 1}/{visiblePins.length}
                </button>
              ) : null}
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => dismiss(`pin:${activePin.id}`)}
                aria-label="Chiudi messaggio fissato"
              >
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pinText}>
            {activePin.fragments.length > 0
              ? activePin.fragments.map((f, i) =>
                  f.emote_url ? (
                    <img key={i} className={styles.emoteImg} src={f.emote_url} alt={f.text} title={f.text} />
                  ) : (
                    <span key={i}>{f.text}</span>
                  )
                )
              : activePin.text}
          </p>
          {activePin.pinned_by ? <span className={styles.dimNote}>Fissato da {activePin.pinned_by}</span> : null}
        </div>
      ) : null}

      {/* Banner Sondaggio */}
      {poll ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <BarChart3 size={11} />
              {poll.status === 'COMPLETED' ? 'Sondaggio concluso' : 'Sondaggio'}
            </span>
            <span className={`${styles.dimNote} tabular-nums`}>{poll.total_voters} voti</span>
            <div className={styles.bannerBtns}>
              <button type="button" className={styles.iconBtn} onClick={() => dismiss(`poll:${poll.id}`)}>
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pollTitle}>{poll.title}</p>
          <div className={styles.pollChoices}>
            {poll.choices.map((c) => (
              <div key={c.id} className={styles.pollChoice}>
                <div className={styles.pollChoiceTop}>
                  <span>{c.title}</span>
                  <span className="tabular-nums">{c.pct}%</span>
                </div>
                <div className={styles.progressTrack}>
                  <div className={styles.progressFill} style={{ width: `${c.pct}%` }} />
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* Banner Pronostico (Bet) */}
      {pred ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Sparkles size={11} />
              Pronostico
            </span>
            <span className={styles.dimNote}>{pred.status}</span>
            <div className={styles.bannerBtns}>
              <button type="button" className={styles.iconBtn} onClick={() => dismiss(`pred:${pred.id}`)}>
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pollTitle}>{pred.title}</p>
          <div className={styles.pollChoices}>
            {pred.outcomes.map((o) => {
              const won = pred.winning_outcome_id && pred.winning_outcome_id === o.id;
              return (
                <div key={o.id} className={`${styles.pollChoice} ${won ? styles.predWinner : ''}`}>
                  <div className={styles.pollChoiceTop}>
                    <span>{won ? `🏆 ${o.title}` : o.title}</span>
                    <span className="tabular-nums">{o.pct}%</span>
                  </div>
                  <div className={styles.progressTrack}>
                    <div
                      className={styles.progressFill}
                      style={{
                        width: `${o.pct}%`,
                        backgroundColor: o.color === 'PINK' ? '#ec4899' : '#3b82f6',
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}

      {/* Feed Messaggi Chat */}
      <div
        ref={listRef}
        className={styles.messages}
        style={{ fontSize: `${fontSize}px` }}
        onScroll={handleScroll}
      >
        {messages.map((m) => (
          <div
            key={m.id}
            className={`${styles.msgRow} ${m.is_system ? styles.msgSystem : ''} ${m.is_first_msg ? styles.msgFirst : ''}`}
          >
            {m.reply_to_user ? (
              <div className={styles.replyHint}>↳ In risposta a @{m.reply_to_user}: {m.reply_to_text}</div>
            ) : null}
            <div className={styles.msgLine}>
              {showTs ? <span className={styles.ts}>{fmtTime(m.ts)}</span> : null}
              {showBadges && m.badges?.length > 0 ? (
                <span className={styles.badges}>
                  {m.badges.map((b, i) => (
                    <img key={`${b.id}-${i}`} className={styles.badgeImg} src={b.url} alt={b.title} title={b.title} />
                  ))}
                </span>
              ) : null}
              <strong className={styles.user} style={m.color ? { color: m.color } : undefined}>
                {m.user}
              </strong>
              <span className={styles.colon}>{m.is_action ? ' ' : ': '}</span>
              <span className={m.is_action ? styles.actionText : styles.msgText}>
                {(m.segments || []).map((seg, idx) =>
                  seg.type === 'emote' && seg.url ? (
                    <img
                      key={idx}
                      className={styles.emoteImg}
                      src={seg.url}
                      alt={seg.text}
                      title={`${seg.text} (${seg.source || 'Emote'})`}
                      loading="lazy"
                    />
                  ) : (
                    <span key={idx}>{seg.text}</span>
                  )
                )}
              </span>
            </div>
          </div>
        ))}
      </div>

      {!autoScroll ? (
        <button
          type="button"
          className={styles.resumeScrollBtn}
          onClick={() => {
            setAutoScroll(true);
            if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
          }}
        >
          Riprendi scorrimento chat ↓
        </button>
      ) : null}

      {/* Popover Emote & Emoji Picker */}
      {pickerOpen ? (
        <div className={styles.pickerPopover}>
          <div className={styles.pickerTabs}>
            {(['channel', 'global', 'emoji'] as const).map((t) => (
              <button
                key={t}
                type="button"
                className={`${styles.pickerTabBtn} ${pickerTab === t ? styles.pickerTabBtnActive : ''}`}
                onClick={() => setPickerTab(t)}
              >
                {t === 'channel'
                  ? `Canale (${emoteCatalog?.channel_emotes.length || 0})`
                  : t === 'global'
                    ? 'Globali'
                    : 'Emoji'}
              </button>
            ))}
            <button type="button" className={styles.iconBtn} onClick={() => setPickerOpen(false)}>
              <X size={13} />
            </button>
          </div>
          {pickerTab !== 'emoji' ? (
            <input
              type="search"
              className={styles.pickerSearch}
              value={pickerSearch}
              onChange={(e) => setPickerSearch(e.target.value)}
              placeholder="Filtra emote (7TV, BTTV, FFZ, Twitch)…"
            />
          ) : null}
          <div className={styles.pickerGrid}>
            {pickerTab === 'emoji' ? (
              (emoteCatalog?.emojis || []).map((em, i) => (
                <button
                  key={`${em}-${i}`}
                  type="button"
                  className={styles.emojiBtn}
                  onClick={() => insertToken(em)}
                >
                  {em}
                </button>
              ))
            ) : filteredPickerEmotes.length === 0 ? (
              <span className={styles.dimNote}>Nessuna emote trovata.</span>
            ) : (
              filteredPickerEmotes.slice(0, 120).map((em) => (
                <button
                  key={`${em.source}-${em.name}`}
                  type="button"
                  className={styles.emotePickBtn}
                  onClick={() => insertToken(em.name)}
                  title={`${em.name} (${em.source})`}
                >
                  <img className={styles.emotePickImg} src={em.url} alt={em.name} loading="lazy" />
                </button>
              ))
            )}
          </div>
        </div>
      ) : null}

      {/* Composer invio messaggi */}
      <form className={styles.composer} onSubmit={handleSend}>
        {sendErr ? <p className={styles.sendErr}>{sendErr}</p> : null}
        <div className={styles.composerRow}>
          <button
            type="button"
            className={`${styles.iconBtn} ${pickerOpen ? styles.iconBtnActive : ''}`}
            onClick={() => setPickerOpen((v) => !v)}
            title="Emote & Emoji (Twitch, 7TV, BTTV, FFZ)"
            aria-label="Apri selettore emote ed emoji"
          >
            <Smile size={16} />
          </button>
          <input
            ref={inputRef}
            type="text"
            className={styles.chatInput}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              authenticated
                ? `Invia un messaggio su #${cleanChannel}…`
                : 'Accedi con Twitch per scrivere in chat…'
            }
            maxLength={500}
            disabled={sending}
          />
          <button
            type="submit"
            className="sc-btn-primary"
            style={{ height: 32, padding: '0 10px' }}
            disabled={sending || !input.trim()}
            aria-label="Invia messaggio"
          >
            <Send size={13} />
          </button>
        </div>
      </form>
    </aside>
  );
}
```

## FILE: src/modules/twitch/components/TwixySettingsModal.tsx
```tsx
import { useEffect, useState } from 'react';
import { Save, X } from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { ITwixySettings } from '@/shared/types/scena.types';

interface ITwixySettingsModalProps {
  open: boolean;
  onClose: () => void;
}

const DEFAULT_TWIXY: ITwixySettings = {
  stream_mode: 'direct_embed',
  default_quality: '',
  ad_stripper_enabled: true,
  chat_show_timestamps: false,
  chat_show_badges: true,
  chat_enable_third_party_emotes: true,
  chat_font_size: 13,
};

export function TwixySettingsModal({ open, onClose }: ITwixySettingsModalProps) {
  const [form, setForm] = useState<ITwixySettings>(DEFAULT_TWIXY);
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState('');

  useEffect(() => {
    if (!open) return;
    setSavedNotice('');
    scenaClient
      .getTwixySettings()
      .then((res) => setForm(res.settings))
      .catch(() => {});
  }, [open]);

  if (!open) return null;

  const handleSave = async () => {
    setSaving(true);
    setSavedNotice('');
    try {
      const res = await scenaClient.updateTwixySettings(form);
      setForm(res.settings);
      setSavedNotice('Impostazioni Twixy salvate.');
      window.setTimeout(() => onClose(), 650);
    } catch (err) {
      setSavedNotice(err instanceof Error ? err.message : 'Errore salvataggio.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        backgroundColor: 'rgba(0,0,0,0.65)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 80,
        padding: 16,
      }}
      onClick={onClose}
      role="presentation"
    >
      <div
        className="ft-card"
        style={{ width: '100%', maxWidth: 480, display: 'flex', flexDirection: 'column', gap: 14 }}
        role="dialog"
        aria-modal="true"
        aria-label="Impostazioni Twixy"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <h2>Impostazioni Twixy</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Chiudi"
            style={{ background: 'transparent', border: 'none', color: 'var(--tertiary-text-color)' }}
          >
            <X size={16} />
          </button>
        </div>

        <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span style={{ fontSize: 12, color: 'var(--secondary-text-color)' }}>Modalità stream ad-free</span>
          <select
            value={form.stream_mode}
            onChange={(e) =>
              setForm((f) => ({ ...f, stream_mode: e.target.value as ITwixySettings['stream_mode'] }))
            }
            style={{
              height: 36,
              padding: '0 10px',
              borderRadius: 6,
              border: '1px solid var(--border-subtle-color)',
              backgroundColor: 'var(--search-bar-color)',
              color: 'var(--primary-text-color)',
            }}
          >
            <option value="direct_embed">Xtra Direct Embed (Consigliato)</option>
            <option value="proxy_first">Proxy Luminous (Ad-Free prioritario)</option>
            <option value="xtra_direct">Xtra Direct Usher</option>
          </select>
        </label>

        <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span style={{ fontSize: 12, color: 'var(--secondary-text-color)' }}>Qualità predefinita</span>
          <select
            value={form.default_quality}
            onChange={(e) => setForm((f) => ({ ...f, default_quality: e.target.value }))}
            style={{
              height: 36,
              padding: '0 10px',
              borderRadius: 6,
              border: '1px solid var(--border-subtle-color)',
              backgroundColor: 'var(--search-bar-color)',
              color: 'var(--primary-text-color)',
            }}
          >
            <option value="">Auto (Migliore disponibile)</option>
            <option value="1080p60">1080p60</option>
            <option value="1080p">1080p</option>
            <option value="720p60">720p60</option>
            <option value="720p">720p</option>
            <option value="480p">480p</option>
            <option value="360p">360p</option>
          </select>
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Filtro anti-pubblicità HLS locale (AdStripper)</span>
          <input
            type="checkbox"
            checked={form.ad_stripper_enabled}
            onChange={(e) => setForm((f) => ({ ...f, ad_stripper_enabled: e.target.checked }))}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Emote 7TV / BetterTTV / FrankerFaceZ in chat</span>
          <input
            type="checkbox"
            checked={form.chat_enable_third_party_emotes}
            onChange={(e) => setForm((f) => ({ ...f, chat_enable_third_party_emotes: e.target.checked }))}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Mostra badge ufficiali Twitch in chat</span>
          <input
            type="checkbox"
            checked={form.chat_show_badges}
            onChange={(e) => setForm((f) => ({ ...f, chat_show_badges: e.target.checked }))}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Mostra orario (timestamp) nei messaggi chat</span>
          <input
            type="checkbox"
            checked={form.chat_show_timestamps}
            onChange={(e) => setForm((f) => ({ ...f, chat_show_timestamps: e.target.checked }))}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Dimensione testo chat ({form.chat_font_size}px)</span>
          <input
            type="range"
            min={11}
            max={18}
            step={1}
            value={form.chat_font_size}
            onChange={(e) => setForm((f) => ({ ...f, chat_font_size: Number(e.target.value) }))}
            style={{ width: 140, accentColor: 'var(--accent-fg)' }}
          />
        </label>

        {savedNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{savedNotice}</p> : null}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="sc-btn-secondary" onClick={onClose}>
            Annulla
          </button>
          <button type="button" className="sc-btn-primary" onClick={handleSave} disabled={saving}>
            <Save size={14} />
            {saving ? 'Salvataggio…' : 'Salva'}
          </button>
        </div>
      </div>
    </div>
  );
}
```

## FILE: src/modules/twitch/hooks/twitchKeys.ts
```typescript
export const twitchKeys = {
  all: ['twitch'] as const,
  authStatus: () => [...twitchKeys.all, 'auth'] as const,
  followed: () => [...twitchKeys.all, 'followed'] as const,
  favorites: () => [...twitchKeys.all, 'favorites'] as const,
  categories: (query: string) => [...twitchKeys.all, 'categories', query] as const,
  home: (category: string) => [...twitchKeys.all, 'home', category] as const,
  search: (query: string) => [...twitchKeys.all, 'search', query] as const,
} as const;
```

## FILE: src/modules/twitch/hooks/useTwitch.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { twitchKeys } from './twitchKeys';

export function useTwitchAuthStatus() {
  return useQuery({
    queryKey: twitchKeys.authStatus(),
    queryFn: () => scenaClient.getTwitchAuthStatus(),
    staleTime: 60_000,
  });
}

export function useTwitchFollowed(enabled = true) {
  return useQuery({
    queryKey: twitchKeys.followed(),
    queryFn: () => scenaClient.getTwitchFollowed(),
    enabled,
    staleTime: 45_000,
  });
}

export function useTwitchFavorites(enabled = true) {
  return useQuery({
    queryKey: twitchKeys.favorites(),
    queryFn: () => scenaClient.getTwitchFavorites(),
    enabled,
    staleTime: 30_000,
  });
}

export function useTwitchCategories(query: string, enabled = true) {
  const q = query.trim();
  return useQuery({
    queryKey: twitchKeys.categories(q),
    queryFn: () => scenaClient.getTwitchCategories(q, 60),
    enabled,
    staleTime: 60_000,
  });
}

export function useTwitchHome(category: string, enabled = true) {
  return useQuery({
    queryKey: twitchKeys.home(category),
    queryFn: () => scenaClient.getTwitchHome(category, 36),
    enabled,
    staleTime: 45_000,
  });
}

export function useTwitchSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: twitchKeys.search(q),
    queryFn: () => scenaClient.searchTwitch(q),
    enabled: Boolean(q),
    staleTime: 45_000,
  });
}

export function useTwitchMutations() {
  const queryClient = useQueryClient();

  const toggleFavorite = useMutation({
    mutationFn: (channel: string) => scenaClient.toggleTwitchFavorite(channel),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.favorites() });
    },
  });

  const logout = useMutation({
    mutationFn: () => scenaClient.logoutTwitch(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
      queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
    },
  });

  const loginWithToken = useMutation({
    mutationFn: (token: string) => scenaClient.loginTwitchWithToken(token),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
      queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
    },
  });

  return { toggleFavorite, logout, loginWithToken };
}
```

## FILE: src/modules/twitch/index.ts
```typescript
export { TwitchPage } from './pages/twitch-live';
export { TwitchChatPanel } from './components/TwitchChatPanel';
export { TwixySettingsModal } from './components/TwixySettingsModal';
export { twitchKeys } from './hooks/twitchKeys';
export { useTwitchHome, useTwitchSearch } from './hooks/useTwitch';
export { useTwitchUiStore } from './stores/twitch.store';
export type { ITwitchUiState } from './stores/twitch.store';
```

## FILE: src/modules/twitch/pages/twitch-live/index.ts
```typescript
export { TwitchPage } from './twitch-live';
```

## FILE: src/modules/twitch/pages/twitch-live/README.md
```markdown
# Page: `twitch-live`

- **Route:** `/twitch`
- **Deps:** `useTwitchHome`, `useTwitchSearch`, `useTwitchUiStore`, `useBookmarks`, `buildPlayerUrl`
```

## FILE: src/modules/twitch/pages/twitch-live/twitch-live.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  width: 100%;
}

.topHeader {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.titleAndTabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
}

.primaryTabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
}

.primaryTabBtn {
  height: 32px;
  padding: 0 12px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--secondary-text-color);
  font-size: 13px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: background-color 150ms ease, color 150ms ease;
}

.primaryTabBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.primaryTabBtnActive {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.primaryTabBtnActive:hover {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.tabCount {
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 9px;
  background-color: rgb(0 0 0 / 28%);
  font-variant-numeric: tabular-nums;
}

.authArea {
  display: flex;
  align-items: center;
  gap: 8px;
}

.userPill {
  height: 34px;
  padding: 0 6px 0 8px;
  border-radius: 6px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.userAvatar {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  object-fit: cover;
}

.userName {
  font-size: 13px;
  font-weight: 500;
  color: var(--primary-text-color);
}

.logoutBtn {
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.logoutBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--destructive-color);
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.catSearchBox {
  flex: 1;
  min-width: 260px;
  max-width: 480px;
  height: 36px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
}

.catSearchBox:focus-within {
  border-color: var(--accent-fg);
}

.catSearchIcon {
  color: var(--tertiary-text-color);
  flex-shrink: 0;
}

.catSearchInput {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: none;
  background: transparent;
  color: var(--primary-text-color);
  outline: none;
}

.clearCatBtn {
  width: 24px;
  height: 24px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.leftContext {
  display: flex;
  align-items: center;
  gap: 8px;
}

.contextHint {
  font-size: 13px;
  color: var(--tertiary-text-color);
}

.filterControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.filterPills {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.filterChip {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 500;
}

.filterChip:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.filterChipActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.sortSelect {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.categoriesGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 14px;
  justify-content: center;
}

.categoryCard {
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  text-align: left;
  transition: border-color 150ms ease;
}

.categoryCard:hover {
  border-color: var(--accent-fg);
}

.categoryArtWrap {
  position: relative;
  width: 100%;
  aspect-ratio: 3 / 4;
  border-radius: 4px;
  overflow: hidden;
  background-color: var(--search-bar-color);
}

.categoryArt {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.categoryFallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 8px;
  text-align: center;
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.categoryViewersBadge {
  position: absolute;
  left: 6px;
  bottom: 6px;
  padding: 2px 6px;
  border-radius: 4px;
  background-color: var(--secondary-card-bg-color);
  color: var(--on-media-text-color);
  font-size: 11px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.categoryTitle {
  font-size: 13px;
  font-weight: 600;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.streamsGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(275px, 1fr));
  gap: 14px;
  justify-content: center;
}

.streamCardWrap {
  position: relative;
  display: flex;
  flex-direction: column;
}

.streamCardWrap > article {
  flex: 1;
}

.favStarBtn {
  position: absolute;
  top: 16px;
  left: 16px;
  z-index: 3;
  width: 28px;
  height: 28px;
  border-radius: 5px;
  border: 1px solid rgb(255 255 255 / 18%);
  background-color: rgb(15 15 20 / 78%);
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.vodQuickBtn {
  position: absolute;
  top: 16px;
  left: 50px;
  z-index: 3;
  height: 28px;
  padding: 0 8px;
  border-radius: 5px;
  border: 1px solid rgb(255 255 255 / 18%);
  background-color: rgb(15 15 20 / 78%);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.vodQuickBtn:hover {
  border-color: var(--accent-fg);
  background-color: var(--primary-color);
}

.vodModalCard {
  width: 100%;
  max-width: 860px;
  max-height: 82vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.vodModalGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(235px, 1fr));
  gap: 12px;
}

.favStarBtn:hover {
  border-color: var(--accent-fg);
}

.favStarBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.authCallout {
  max-width: 520px;
  margin: 24px auto;
  padding: 28px 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 12px;
}

.calloutIcon {
  color: var(--accent-fg);
}

.authCallout p {
  font-size: 13px;
  color: var(--secondary-text-color);
}

.modalBackdrop {
  position: fixed;
  inset: 0;
  z-index: 25;
  background-color: rgb(0 0 0 / 65%);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
}

.authModal {
  width: 100%;
  max-width: 440px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.modalHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.closeModalBtn {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.closeModalBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.modalDesc {
  font-size: 13px;
  color: var(--secondary-text-color);
}

.deviceBox {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.codeDisplay {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
}

.deviceCodeText {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: 0.14em;
  color: var(--accent-fg);
  font-variant-numeric: tabular-nums;
}

.pollingHint {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.tokenForm {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 10px;
  border-top: 1px solid var(--border-subtle-color);
}

.tokenLabel {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.tokenRow {
  display: flex;
  gap: 8px;
}

.tokenInput {
  flex: 1;
  min-width: 0;
  height: 36px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
}

.authErrorText {
  font-size: 12px;
  color: var(--destructive-color);
}
```

## FILE: src/modules/twitch/pages/twitch-live/twitch-live.tsx
```tsx
import { useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Bookmark,
  Check,
  Clock,
  Copy,
  ExternalLink,
  Film,
  Heart,
  LogIn,
  LogOut,
  RefreshCw,
  Search,
  Settings,
  Star,
  Tv,
  Users,
  X,
} from 'lucide-react';
import { TwixySettingsModal } from '../../components/TwixySettingsModal';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { WatchHistorySection } from '@/shared/components/WatchHistorySection';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type {
  ITwitchCategory,
  ITwitchDeviceStart,
  ITwitchStreamCard,
  ITwitchVod,
  IWatchHistoryItem,
} from '@/shared/types/scena.types';
import { formatDuration, formatViewers } from '@/shared/utils/format';
import { twitchKeys } from '../../hooks/twitchKeys';
import {
  useTwitchAuthStatus,
  useTwitchCategories,
  useTwitchFavorites,
  useTwitchFollowed,
  useTwitchHome,
  useTwitchMutations,
  useTwitchSearch,
} from '../../hooks/useTwitch';
import { type TwitchPrimaryTab, useTwitchUiStore } from '../../stores/twitch.store';
import styles from './twitch-live.module.css';

const PRIMARY_TABS: Array<{ id: TwitchPrimaryTab; label: string }> = [
  { id: 'followed', label: 'Seguiti' },
  { id: 'favorites', label: 'Preferiti' },
  { id: 'categories', label: 'Categorie' },
  { id: 'saved_vods', label: 'VOD salvati' },
  { id: 'history', label: 'Cronologia' },
];

export function TwitchPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const primaryTab = useTwitchUiStore((s) => s.primaryTab);
  const selectedCategory = useTwitchUiStore((s) => s.selectedCategory);
  const categorySearch = useTwitchUiStore((s) => s.categorySearch);
  const statusFilter = useTwitchUiStore((s) => s.statusFilter);
  const sortBy = useTwitchUiStore((s) => s.sortBy);

  const setPrimaryTab = useTwitchUiStore((s) => s.setPrimaryTab);
  const setSelectedCategory = useTwitchUiStore((s) => s.setSelectedCategory);
  const setCategorySearch = useTwitchUiStore((s) => s.setCategorySearch);
  const setStatusFilter = useTwitchUiStore((s) => s.setStatusFilter);
  const setSortBy = useTwitchUiStore((s) => s.setSortBy);

  // Auth & Twixy settings modal state
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [twixySettingsOpen, setTwixySettingsOpen] = useState(false);
  const [vodModalChannel, setVodModalChannel] = useState<ITwitchStreamCard | null>(null);
  const [vodModalItems, setVodModalItems] = useState<ITwitchVod[]>([]);
  const [vodModalLoading, setVodModalLoading] = useState(false);
  const [vodModalError, setVodModalError] = useState('');
  const [deviceFlow, setDeviceFlow] = useState<ITwitchDeviceStart | null>(null);
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState('');
  const [copiedCode, setCopiedCode] = useState(false);
  const [manualToken, setManualToken] = useState('');

  const authQuery = useTwitchAuthStatus();
  const isAuthenticated = Boolean(authQuery.data?.authenticated);
  const authUser = authQuery.data?.user;

  const isGlobalChannelSearching = Boolean(committedSearch);
  const followedQuery = useTwitchFollowed(!isGlobalChannelSearching && primaryTab === 'followed');
  const favoritesQuery = useTwitchFavorites(true);
  const categoriesQuery = useTwitchCategories(
    categorySearch,
    !isGlobalChannelSearching && primaryTab === 'categories' && !selectedCategory
  );
  const categoryStreamsQuery = useTwitchHome(
    selectedCategory,
    !isGlobalChannelSearching && primaryTab === 'categories' && Boolean(selectedCategory)
  );
  const searchQuery = useTwitchSearch(committedSearch);

  const { toggleFavorite, logout, loginWithToken } = useTwitchMutations();
  const { data: bookmarksData } = useBookmarks();
  const { data: twitchHistoryData } = useWatchHistory('twitch');
  const { upsert, remove } = useBookmarkMutations();

  const savedBookmarkIds = useMemo(
    () => new Set((bookmarksData?.items || []).map((b) => b.id)),
    [bookmarksData?.items]
  );
  const savedTwitchVods = useMemo(
    () =>
      (bookmarksData?.items || []).filter(
        (b) => b.source === 'twitch' && Boolean(b.extra?.vodId)
      ),
    [bookmarksData?.items]
  );
  const favoriteLogins = useMemo(
    () => new Set((favoritesQuery.data?.favorites || []).map((f) => f.toLowerCase())),
    [favoritesQuery.data?.favorites]
  );

  // Device OAuth polling loop
  useEffect(() => {
    if (!authModalOpen || !deviceFlow?.device_code) return;
    const intervalMs = Math.max(4000, (deviceFlow.interval || 5) * 1000);
    const timer = window.setInterval(async () => {
      try {
        const res = await scenaClient.pollTwitchDeviceAuth(deviceFlow.device_code);
        if (res.status === 'authorized') {
          window.clearInterval(timer);
          setDeviceFlow(null);
          setAuthModalOpen(false);
          queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
          queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
        } else if (res.status === 'expired') {
          window.clearInterval(timer);
          setDeviceFlow(null);
          setAuthError('Codice scaduto. Avvia di nuovo la procedura di accesso.');
        }
      } catch {
        // Continua polling fino alla scadenza
      }
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [authModalOpen, deviceFlow, queryClient]);

  const handleOpenAuthModal = async () => {
    setAuthModalOpen(true);
    setAuthError('');
    setCopiedCode(false);
    setAuthLoading(true);
    try {
      const flow = await scenaClient.startTwitchDeviceAuth();
      setDeviceFlow(flow);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Impossibile avviare il login Twitch.');
    } finally {
      setAuthLoading(false);
    }
  };

  const handleCopyAndActivate = async () => {
    if (!deviceFlow) return;
    try {
      await window.scena?.copyText(deviceFlow.user_code);
      setCopiedCode(true);
      window.setTimeout(() => setCopiedCode(false), 2500);
    } catch {}
    const targetUri = deviceFlow.verification_uri || 'https://www.twitch.tv/activate';
    if (window.scena?.openExternal) {
      await window.scena.openExternal(targetUri);
    } else {
      window.open(targetUri, '_blank', 'noopener,noreferrer');
    }
  };

  const handleManualTokenSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const tok = manualToken.trim();
    if (!tok) return;
    setAuthError('');
    loginWithToken.mutate(tok, {
      onSuccess: () => {
        setManualToken('');
        setDeviceFlow(null);
        setAuthModalOpen(false);
      },
      onError: (err) => {
        setAuthError(err instanceof Error ? err.message : 'Token OAuth non valido.');
      },
    });
  };

  const handleOpenStream = (stream: ITwitchStreamCard) => {
    navigate(
      buildPlayerUrl({
        source: 'twitch',
        mediaId: stream.login,
        title: stream.title || stream.display_name,
        subtitle: `${stream.display_name}${stream.game ? ` · ${stream.game}` : ''}`,
        coverUrl: stream.thumbnail_url || stream.avatar_url,
      })
    );
  };

  const handleOpenChannelVods = (stream: ITwitchStreamCard) => {
    setVodModalChannel(stream);
    setVodModalItems([]);
    setVodModalError('');
    setVodModalLoading(true);
    scenaClient
      .getTwitchVods(stream.login)
      .then((res) => setVodModalItems(res.vods || []))
      .catch((err) => setVodModalError(err instanceof Error ? err.message : 'Impossibile caricare i VOD.'))
      .finally(() => setVodModalLoading(false));
  };

  const handleToggleBookmark = (stream: ITwitchStreamCard) => {
    const id = `twitch:${stream.login}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: stream.login,
        title: stream.display_name,
        aspect: '16:9',
        cover_url: stream.thumbnail_url || stream.avatar_url,
        category: 'saved',
      });
    }
  };

  const handleToggleVodBookmark = (vod: ITwitchVod, channelLogin: string) => {
    const id = `twitch:vod:${vod.id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: channelLogin,
        title: vod.title,
        aspect: '16:9',
        cover_url: vod.thumbnail_url,
        duration_sec: vod.duration,
        category: 'saved',
        extra: {
          vodId: vod.id,
          channel: channelLogin,
          displayName: vod.display_name,
          game: vod.game,
          createdAt: vod.created_at,
          subOnly: vod.sub_only,
          kind: 'vod',
        },
      });
    }
  };

  const handleToggleHistoryVodBookmark = (item: IWatchHistoryItem) => {
    if (!item.vod_id) return;
    const id = `twitch:vod:${item.vod_id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: item.media_id,
        title: item.title,
        aspect: '16:9',
        cover_url: item.cover_url,
        progress_sec: item.progress_sec,
        duration_sec: item.duration_sec,
        category: 'saved',
        extra: {
          vodId: item.vod_id,
          channel: item.channel || item.media_id,
          displayName: item.subtitle || item.media_id,
          kind: 'vod',
        },
      });
    }
  };

  const applyStreamFilters = (rawList: ITwitchStreamCard[]): ITwitchStreamCard[] => {
    let list = [...rawList];
    if (statusFilter === 'live') {
      list = list.filter((s) => s.is_live);
    }
    if (sortBy === 'name') {
      list.sort((a, b) => a.display_name.localeCompare(b.display_name, 'it'));
    } else {
      list.sort((a, b) => Number(b.is_live) - Number(a.is_live) || b.viewers - a.viewers);
    }
    return list;
  };

  const categoriesList: ITwitchCategory[] = useMemo(() => {
    const cats = [...(categoriesQuery.data?.categories || [])];
    if (sortBy === 'name') {
      cats.sort((a, b) => a.display_name.localeCompare(b.display_name, 'it'));
    } else {
      cats.sort((a, b) => b.viewers - a.viewers);
    }
    return cats;
  }, [categoriesQuery.data?.categories, sortBy]);

  const activeStreams: ITwitchStreamCard[] = useMemo(() => {
    if (isGlobalChannelSearching) {
      return applyStreamFilters(searchQuery.data?.streams || []);
    }
    if (primaryTab === 'followed') {
      return applyStreamFilters(followedQuery.data?.streams || []);
    }
    if (primaryTab === 'favorites') {
      return applyStreamFilters(favoritesQuery.data?.streams || []);
    }
    if (primaryTab === 'categories' && selectedCategory) {
      return applyStreamFilters(categoryStreamsQuery.data?.streams || []);
    }
    return [];
  }, [
    isGlobalChannelSearching,
    searchQuery.data?.streams,
    primaryTab,
    followedQuery.data?.streams,
    favoritesQuery.data?.streams,
    selectedCategory,
    categoryStreamsQuery.data?.streams,
    statusFilter,
    sortBy,
  ]);

  const renderStreamGrid = (streams: ITwitchStreamCard[]) => (
    <div className={styles.streamsGrid}>
      {streams.map((st) => {
        const isFav = favoriteLogins.has(st.login.toLowerCase());
        return (
          <div key={st.login} className={styles.streamCardWrap}>
            <button
              type="button"
              className={`${styles.favStarBtn} ${isFav ? styles.favStarBtnActive : ''}`}
              onClick={() => toggleFavorite.mutate(st.login)}
              title={isFav ? 'Rimuovi dai Preferiti Twitch' : 'Aggiungi ai Preferiti Twitch'}
              aria-label={isFav ? 'Rimuovi dai Preferiti Twitch' : 'Aggiungi ai Preferiti Twitch'}
            >
              <Star size={14} fill={isFav ? 'currentColor' : 'none'} />
            </button>
            <button
              type="button"
              className={styles.vodQuickBtn}
              onClick={() => handleOpenChannelVods(st)}
              title={`Guarda i VOD di ${st.display_name}`}
              aria-label={`Apri VOD di ${st.display_name}`}
            >
              <Film size={12} />
              VOD
            </button>
            <MediaCard
              title={st.title || st.display_name}
              subtitle={st.display_name}
              meta={`${st.game || 'Twitch'}${st.is_live ? ` · ${formatViewers(st.viewers)} spettatori` : ' · Offline'}`}
              thumbnailUrl={st.thumbnail_url || st.avatar_url}
              badgeText={st.is_live ? `LIVE · ${formatViewers(st.viewers)}` : 'OFFLINE'}
              isLive={st.is_live}
              isBookmarked={savedBookmarkIds.has(`twitch:${st.login}`)}
              onOpen={() => handleOpenStream(st)}
              onToggleBookmark={() => handleToggleBookmark(st)}
            />
          </div>
        );
      })}
    </div>
  );

  return (
    <div className={styles.page}>
      {/* Top Header Twitch: Tabs [Seguiti | Preferiti | Categorie] + Login OAuth */}
      <div className={styles.topHeader}>
        <div className={styles.titleAndTabs}>
          <h1>{isGlobalChannelSearching ? `Twitch · «${committedSearch}»` : 'Twitch'}</h1>

          {isGlobalChannelSearching ? (
            <button type="button" className="sc-btn-link" onClick={clearSearch}>
              Torna a Twitch
            </button>
          ) : (
            <div className={styles.primaryTabs} role="tablist" aria-label="Sezioni Twitch">
              {PRIMARY_TABS.map((tab) => {
                const count =
                  tab.id === 'followed' && followedQuery.data?.streams
                    ? followedQuery.data.streams.length
                    : tab.id === 'favorites' && favoritesQuery.data?.favorites
                      ? favoritesQuery.data.favorites.length
                      : tab.id === 'saved_vods'
                        ? savedTwitchVods.length
                        : tab.id === 'history'
                          ? twitchHistoryData?.items?.length || 0
                          : null;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={primaryTab === tab.id}
                    className={`${styles.primaryTabBtn} ${primaryTab === tab.id ? styles.primaryTabBtnActive : ''}`}
                    onClick={() => setPrimaryTab(tab.id)}
                  >
                    {tab.id === 'followed' ? <Heart size={14} /> : null}
                    {tab.id === 'favorites' ? <Star size={14} /> : null}
                    {tab.id === 'categories' ? <Tv size={14} /> : null}
                    {tab.id === 'saved_vods' ? <Bookmark size={14} /> : null}
                    {tab.id === 'history' ? <Clock size={14} /> : null}
                    <span>{tab.label}</span>
                    {count !== null && count > 0 ? <span className={styles.tabCount}>{count}</span> : null}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className={styles.authArea}>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => setTwixySettingsOpen(true)}
            title="Impostazioni Twixy (Proxy Ad-Free, Qualità, Chat & Emote)"
          >
            <Settings size={14} />
            Twixy
          </button>
          {isAuthenticated && authUser ? (
            <div className={styles.userPill}>
              {authUser.avatar_url ? (
                <img className={styles.userAvatar} src={authUser.avatar_url} alt={authUser.display_name} />
              ) : null}
              <span className={styles.userName}>{authUser.display_name || authUser.login}</span>
              <button
                type="button"
                className={styles.logoutBtn}
                onClick={() => logout.mutate()}
                title="Disconnetti account Twitch"
                aria-label="Disconnetti account Twitch"
              >
                <LogOut size={14} />
              </button>
            </div>
          ) : (
            <button type="button" className="sc-btn-primary" onClick={handleOpenAuthModal}>
              <LogIn size={15} />
              Accedi con Twitch
            </button>
          )}
        </div>
      </div>

      {/* Barra Filtri & Ricerca Categorie */}
      {!isGlobalChannelSearching && primaryTab !== 'saved_vods' && primaryTab !== 'history' ? (
        <div className={styles.toolbar}>
          {primaryTab === 'categories' && !selectedCategory ? (
            <div className={styles.catSearchBox}>
              <Search size={15} className={styles.catSearchIcon} />
              <input
                type="search"
                className={styles.catSearchInput}
                value={categorySearch}
                onChange={(e) => setCategorySearch(e.target.value)}
                placeholder="Cerca tra tutte le categorie live (es. Just Chatting, VALORANT, Minecraft, IRL…)"
                aria-label="Cerca categorie live Twitch"
              />
              {categorySearch ? (
                <button
                  type="button"
                  className={styles.clearCatBtn}
                  onClick={() => setCategorySearch('')}
                  aria-label="Pulisci ricerca categorie"
                >
                  <X size={14} />
                </button>
              ) : null}
            </div>
          ) : (
            <div className={styles.leftContext}>
              {primaryTab === 'categories' && selectedCategory ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => setSelectedCategory('')}
                >
                  <ArrowLeft size={14} />
                  Tutte le categorie · <strong>{selectedCategory}</strong>
                </button>
              ) : (
                <span className={styles.contextHint}>
                  {primaryTab === 'followed'
                    ? 'Canali che segui attualmente in diretta'
                    : 'I tuoi streamer preferiti salvati (live e offline)'}
                </span>
              )}
            </div>
          )}

          <div className={styles.filterControls}>
            {(primaryTab !== 'categories' || Boolean(selectedCategory)) ? (
              <div className={styles.filterPills}>
                <button
                  type="button"
                  className={`${styles.filterChip} ${statusFilter === 'all' ? styles.filterChipActive : ''}`}
                  onClick={() => setStatusFilter('all')}
                >
                  Tutti
                </button>
                <button
                  type="button"
                  className={`${styles.filterChip} ${statusFilter === 'live' ? styles.filterChipActive : ''}`}
                  onClick={() => setStatusFilter('live')}
                >
                  Solo Live
                </button>
              </div>
            ) : null}

            <select
              className={styles.sortSelect}
              aria-label="Ordina risultati"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as 'viewers' | 'name')}
            >
              <option value="viewers">Ordina: Spettatori ↓</option>
              <option value="name">Ordina: Nome A–Z</option>
            </select>

            <button
              type="button"
              className="sc-btn-secondary"
              onClick={() => {
                if (primaryTab === 'followed') followedQuery.refetch();
                else if (primaryTab === 'favorites') favoritesQuery.refetch();
                else if (selectedCategory) categoryStreamsQuery.refetch();
                else categoriesQuery.refetch();
              }}
              aria-label="Aggiorna Twitch"
            >
              <RefreshCw size={14} />
            </button>
          </div>
        </div>
      ) : null}

      {/* Contenuto Principale */}
      {isGlobalChannelSearching ? (
        searchQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : searchQuery.error ? (
          <ErrorCard
            variant="offline"
            title="Errore ricerca Twitch"
            detail={searchQuery.error instanceof Error ? searchQuery.error.message : 'Servizio non disponibile.'}
            primaryLabel="Riprova"
            onPrimary={() => searchQuery.refetch()}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessun canale trovato per «${committedSearch}»`}
            detail="Prova a cercare un altro streamer oppure esplora le categorie live."
            primaryLabel="Pulisci ricerca"
            onPrimary={clearSearch}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : primaryTab === 'followed' ? (
        !isAuthenticated && !authQuery.isLoading ? (
          <div className={`ft-card ${styles.authCallout}`}>
            <Users size={24} className={styles.calloutIcon} />
            <h2>Connetti il tuo account Twitch</h2>
            <p>
              Effettua il login con Twitch OAuth per visualizzare subito tutte le dirette dei canali che segui ordinate per spettatori.
            </p>
            <button type="button" className="sc-btn-primary" onClick={handleOpenAuthModal}>
              <LogIn size={15} />
              Accedi con Twitch
            </button>
          </div>
        ) : followedQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : followedQuery.error ? (
          <ErrorCard
            variant="offline"
            title="Impossibile caricare i canali seguiti"
            detail={followedQuery.error instanceof Error ? followedQuery.error.message : 'Errore Twitch.'}
            primaryLabel="Riprova"
            onPrimary={() => followedQuery.refetch()}
            secondaryLabel="Riconnetti Twitch"
            onSecondary={handleOpenAuthModal}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun canale seguito è in diretta ora"
            detail="Esplora le Categorie live per trovare nuovi stream oppure aggiungi canali ai tuoi Preferiti."
            primaryLabel="Vai alle Categorie"
            onPrimary={() => setPrimaryTab('categories')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : primaryTab === 'saved_vods' ? (
        savedTwitchVods.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun VOD salvato"
            detail="Apri i VOD di qualsiasi canale Twitch e clicca sull'icona segnalibro per salvarli qui e riprenderli quando vuoi."
            primaryLabel="Torna ai canali"
            onPrimary={() => setPrimaryTab('followed')}
          />
        ) : (
          <div className={styles.streamsGrid}>
            {savedTwitchVods.map((bm) => {
              const vodId = String(bm.extra?.vodId || '');
              const channel = String(bm.extra?.channel || bm.media_id || '');
              const displayName = String(bm.extra?.displayName || channel);
              const game = String(bm.extra?.game || '');
              return (
                <MediaCard
                  key={bm.id}
                  title={bm.title}
                  subtitle={game ? `${displayName} · ${game}` : displayName}
                  meta={
                    bm.progress_sec > 5
                      ? `Riprendi da ${formatDuration(bm.progress_sec)}${bm.duration_sec > 0 ? ` / ${formatDuration(bm.duration_sec)}` : ''}`
                      : String(bm.extra?.createdAt || 'VOD salvato')
                  }
                  thumbnailUrl={bm.cover_url}
                  badgeText={bm.duration_sec > 0 ? `VOD · ${formatDuration(bm.duration_sec)}` : 'VOD'}
                  isBookmarked
                  onToggleBookmark={() => remove.mutate(bm.id)}
                  onOpen={() =>
                    navigate(
                      buildPlayerUrl({
                        source: 'twitch',
                        mediaId: channel,
                        vodId,
                        title: bm.title,
                        subtitle: `${displayName} · VOD Twitch`,
                        coverUrl: bm.cover_url,
                        startPosSec: bm.progress_sec > 5 ? bm.progress_sec : undefined,
                      })
                    )
                  }
                />
              );
            })}
          </div>
        )
      ) : primaryTab === 'history' ? (
        <WatchHistorySection
          source="twitch"
          title="Cronologia Twitch (Live e VOD)"
          aspect="16:9"
          emptyDetail="Le dirette e i VOD Twitch che guarderai appariranno qui automaticamente."
          savedVodIds={savedBookmarkIds}
          onToggleSaveVod={handleToggleHistoryVodBookmark}
        />
      ) : primaryTab === 'favorites' ? (
        favoritesQuery.isLoading ? (
          <SkeletonGrid variant="video" count={8} />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun canale nei Preferiti Twitch"
            detail="Clicca sull'icona stella (★) su qualsiasi scheda streamer per aggiungerlo ai Preferiti e monitorarne lo stato live."
            primaryLabel="Esplora Categorie"
            onPrimary={() => setPrimaryTab('categories')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : selectedCategory ? (
        categoryStreamsQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : categoryStreamsQuery.error ? (
          <ErrorCard
            variant="offline"
            title={`Errore caricamento ${selectedCategory}`}
            detail={categoryStreamsQuery.error instanceof Error ? categoryStreamsQuery.error.message : 'Errore Twitch.'}
            primaryLabel="Riprova"
            onPrimary={() => categoryStreamsQuery.refetch()}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessuna live attiva in ${selectedCategory}`}
            detail="Torna all'elenco completo delle categorie ordinate per spettatori."
            primaryLabel="Tutte le categorie"
            onPrimary={() => setSelectedCategory('')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : categoriesQuery.isLoading ? (
        <SkeletonGrid variant="poster" count={16} />
      ) : categoriesQuery.error ? (
        <ErrorCard
          variant="offline"
          title="Impossibile caricare le categorie Twitch"
          detail={categoriesQuery.error instanceof Error ? categoriesQuery.error.message : 'Connessione assente.'}
          primaryLabel="Riprova"
          onPrimary={() => categoriesQuery.refetch()}
        />
      ) : categoriesList.length === 0 ? (
        <ErrorCard
          variant="empty"
          title={categorySearch ? `Nessuna categoria trovata per «${categorySearch}»` : 'Nessuna categoria disponibile'}
          detail="Prova con un altro termine di ricerca."
          primaryLabel="Mostra tutte le categorie"
          onPrimary={() => setCategorySearch('')}
        />
      ) : (
        <div className={styles.categoriesGrid}>
          {categoriesList.map((cat) => (
            <button
              key={cat.id || cat.name}
              type="button"
              className={styles.categoryCard}
              onClick={() => setSelectedCategory(cat.name)}
            >
              <div className={styles.categoryArtWrap}>
                {cat.box_art_url ? (
                  <img
                    className={styles.categoryArt}
                    src={cat.box_art_url}
                    alt={cat.display_name}
                    loading="lazy"
                    decoding="async"
                  />
                ) : (
                  <div className={styles.categoryFallback}>{cat.display_name}</div>
                )}
                {cat.viewers > 0 ? (
                  <span className={styles.categoryViewersBadge}>
                    {formatViewers(cat.viewers)} spettatori
                  </span>
                ) : null}
              </div>
              <span className={styles.categoryTitle} title={cat.display_name}>
                {cat.display_name}
              </span>
            </button>
          ))}
        </div>
      )}

      {/* Modale Login OAuth Twitch (Device Code Flow + Token diretto) */}
      {authModalOpen ? (
        <div className={styles.modalBackdrop} onClick={() => setAuthModalOpen(false)} role="presentation">
          <div
            className={`ft-card ${styles.authModal}`}
            role="dialog"
            aria-modal="true"
            aria-label="Accedi con Twitch"
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.modalHeader}>
              <h2>Accedi con Twitch</h2>
              <button
                type="button"
                className={styles.closeModalBtn}
                onClick={() => setAuthModalOpen(false)}
                aria-label="Chiudi"
              >
                <X size={16} />
              </button>
            </div>

            {authLoading ? (
              <p className={styles.modalDesc}>Generazione codice dispositivo Twitch in corso…</p>
            ) : deviceFlow ? (
              <div className={styles.deviceBox}>
                <p className={styles.modalDesc}>
                  1. Copia il codice qui sotto e inseriscilo su <strong>twitch.tv/activate</strong> per autorizzare SCENA:
                </p>

                <div className={styles.codeDisplay}>
                  <code className={styles.deviceCodeText}>{deviceFlow.user_code}</code>
                  <button type="button" className="sc-btn-secondary" onClick={handleCopyAndActivate}>
                    {copiedCode ? <Check size={14} /> : <Copy size={14} />}
                    {copiedCode ? 'Copiato!' : 'Copia'}
                  </button>
                </div>

                <button type="button" className="sc-btn-primary" onClick={handleCopyAndActivate}>
                  <ExternalLink size={15} />
                  Copia codice e apri Twitch Activate
                </button>

                <p className={styles.pollingHint}>
                  In attesa di conferma dal browser… L&apos;accesso si completerà automaticamente.
                </p>
              </div>
            ) : null}

            <form className={styles.tokenForm} onSubmit={handleManualTokenSubmit}>
              <label className={styles.tokenLabel} htmlFor="twitch-oauth-token-input">
                Oppure incolla direttamente un token OAuth Twitch:
              </label>
              <div className={styles.tokenRow}>
                <input
                  id="twitch-oauth-token-input"
                  type="password"
                  className={styles.tokenInput}
                  value={manualToken}
                  onChange={(e) => setManualToken(e.target.value)}
                  placeholder="Token OAuth Twitch…"
                />
                <button type="submit" className="sc-btn-secondary" disabled={loginWithToken.isPending}>
                  Connetti
                </button>
              </div>
            </form>

            {authError ? <p className={styles.authErrorText}>{authError}</p> : null}
          </div>
        </div>
      ) : null}
      {vodModalChannel ? (
        <div className={styles.modalBackdrop} onClick={() => setVodModalChannel(null)} role="presentation">
          <div
            className={`ft-card ${styles.vodModalCard}`}
            role="dialog"
            aria-modal="true"
            aria-label={`VOD di ${vodModalChannel.display_name}`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.modalHeader}>
              <h2>VOD di {vodModalChannel.display_name}</h2>
              <button
                type="button"
                className={styles.closeModalBtn}
                onClick={() => setVodModalChannel(null)}
                aria-label="Chiudi VOD"
              >
                <X size={16} />
              </button>
            </div>
            {vodModalLoading ? (
              <p className={styles.contextHint}>Caricamento VOD di {vodModalChannel.display_name}…</p>
            ) : vodModalError ? (
              <p className={styles.authErrorText}>{vodModalError}</p>
            ) : vodModalItems.length === 0 ? (
              <p className={styles.contextHint}>Nessun VOD pubblico trovato per questo canale.</p>
            ) : (
              <div className={styles.vodModalGrid}>
                {vodModalItems.map((vod) => (
                  <MediaCard
                    key={vod.id}
                    title={vod.title}
                    subtitle={vod.game || vod.display_name}
                    meta={`${vod.created_at}${vod.sub_only ? ' · Solo abbonati' : ''}`}
                    thumbnailUrl={vod.thumbnail_url}
                    badgeText={formatDuration(vod.duration)}
                    isBookmarked={savedBookmarkIds.has(`twitch:vod:${vod.id}`)}
                    onToggleBookmark={() => handleToggleVodBookmark(vod, vodModalChannel.login)}
                    onOpen={() => {
                      const ch = vodModalChannel.login;
                      setVodModalChannel(null);
                      navigate(
                        buildPlayerUrl({
                          source: 'twitch',
                          mediaId: ch,
                          vodId: vod.id,
                          title: vod.title,
                          subtitle: `${vod.display_name} · VOD Twitch`,
                          coverUrl: vod.thumbnail_url,
                        })
                      );
                    }}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}

      <TwixySettingsModal open={twixySettingsOpen} onClose={() => setTwixySettingsOpen(false)} />
    </div>
  );
}
```

## FILE: src/modules/twitch/README.md
```markdown
# Module: `twitch`

- **Owns:** Dirette Twitch per categoria e ricerca canali via adapter Twixy (`vendor/twixy`).
- **Routes:** `/twitch`
- **Data deps:** `/api/v1/twitch/home`, `/api/v1/twitch/search`
```

## FILE: src/modules/twitch/stores/twitch.store.ts
```typescript
import { create } from 'zustand';

export type TwitchPrimaryTab = 'followed' | 'favorites' | 'categories' | 'saved_vods' | 'history';
export type TwitchStatusFilter = 'all' | 'live';
export type TwitchSortBy = 'viewers' | 'name';

export interface ITwitchUiState {
  primaryTab: TwitchPrimaryTab;
  selectedCategory: string;
  categorySearch: string;
  statusFilter: TwitchStatusFilter;
  sortBy: TwitchSortBy;
  setPrimaryTab: (tab: TwitchPrimaryTab) => void;
  setSelectedCategory: (cat: string) => void;
  setCategorySearch: (q: string) => void;
  setStatusFilter: (f: TwitchStatusFilter) => void;
  setSortBy: (s: TwitchSortBy) => void;
  reset: () => void;
}

export const useTwitchUiStore = create<ITwitchUiState>()((set) => ({
  primaryTab: 'followed',
  selectedCategory: '',
  categorySearch: '',
  statusFilter: 'all',
  sortBy: 'viewers',
  setPrimaryTab: (primaryTab) => set({ primaryTab, selectedCategory: '' }),
  setSelectedCategory: (selectedCategory) => set({ selectedCategory }),
  setCategorySearch: (categorySearch) => set({ categorySearch }),
  setStatusFilter: (statusFilter) => set({ statusFilter }),
  setSortBy: (sortBy) => set({ sortBy }),
  reset: () =>
    set({
      primaryTab: 'followed',
      selectedCategory: '',
      categorySearch: '',
      statusFilter: 'all',
      sortBy: 'viewers',
    }),
}));
```

