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
