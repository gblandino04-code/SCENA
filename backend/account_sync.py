"""Account Globale SCENA & Cloud Sync (Supabase Free: Auth + Postgres + RLS).

Caratteristiche:
- Solo SUPABASE_URL + SUPABASE_ANON_KEY (guardia esplicita che blocca qualsiasi chiave service_role!).
- Registrazione, Login, Password Recovery con codice OTP numerico via email (risposta identica anti-enumerazione),
  Cambio password, Logout locale, Logout globale da tutti i dispositivi (scope=global nativo Supabase Auth),
  Eliminazione account (RPC delete_my_account con ON DELETE CASCADE), Modalità ospite sempre disponibile.
- Rilevamento chiaro progetto Supabase Free in pausa per inattività (>7 giorni).
- Sync Bookmarks & Preferenze Tipo B:
  * ID canonico per tipo (es. twitch:<user_id_or_login>, anime:<slug>, movies_tv:<id>, youtube:<id>, sport:<id>)
  * updated_at dal clock del server Postgres + tombstone deleted_at
  * Conflitti: LWW per metadati, max() monotòno per progressi (progress_sec, watched_episodes, watched_by_season, episode_progress)
  * Merge bidirezionale al primo login con backup automatico bookmarks.before_cloud_merge.json e ripristino in 1 click
  * Outbox offline persistente su disco + push con debounce + pull incrementale
  * Sanitizzazione rigorosa: MAI sincronizzati token, cookie, credenziali o percorsi locali.
"""

from __future__ import annotations

import base64
import copy
import datetime
import json
import os
import platform
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from .config import (
    DATA_DIR,
    apply_settings_patch,
    extract_syncable_user_preferences,
    load_local_config,
    save_local_config,
)
from .secure_token_store import SecureTokenStore

_FORBIDDEN_SECRET_KEY_PATTERNS = re.compile(
    r"(?:token|cookie|secret|password|passwd|sapisid|psid|oauth|credential|api_key|apikey|file_path|download_dir|local_path)",
    re.I,
)

ANTI_ENUMERATION_RECOVERY_MSG = (
    "Se l'indirizzo email è associato a un account SCENA, riceverai a breve un codice numerico a 6–8 cifre. "
    "Controlla anche la cartella Spam o Promozioni."
)


class AccountSyncError(RuntimeError):
    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def load_build_supabase_defaults() -> Tuple[str, str]:
    """Carica SUPABASE_URL e SUPABASE_ANON_KEY predefiniti dal file di config di build (backend/build_defaults.json).
    Applica sempre la guardia anti-service_role anche sui valori predefiniti."""
    cfg_path = Path(__file__).resolve().parent / "build_defaults.json"
    if not cfg_path.is_file():
        return "", ""
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return "", ""
        url = str(raw.get("supabase_url") or "").strip().rstrip("/")
        anon_key = str(raw.get("supabase_anon_key") or "").strip()
        assert_not_service_role_key(anon_key)
        return url, anon_key
    except AccountSyncError:
        raise
    except Exception:
        return "", ""


def assert_not_service_role_key(api_key: str) -> None:
    """Impedisce tassativamente l'uso accidentale di una chiave service_role o secret nell'app client."""
    k = str(api_key or "").strip()
    if not k:
        return
    if k.startswith("sb_secret_"):
        raise AccountSyncError(
            "FORBIDDEN_SERVICE_ROLE",
            "Chiave segreta/service_role rilevata! Usa esclusivamente la chiave anon / publishable pubblica di Supabase.",
        )
    parts = k.split(".")
    if len(parts) == 3:
        try:
            pad = "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(parts[1] + pad).decode("utf-8"))
            if isinstance(payload, dict) and str(payload.get("role") or "").lower() == "service_role":
                raise AccountSyncError(
                    "FORBIDDEN_SERVICE_ROLE",
                    "La chiave service_role NON deve mai essere inserita nell'app: usa solo la chiave anon / publishable.",
                )
        except AccountSyncError:
            raise
        except Exception:
            pass


def parse_iso_ts(iso_val: Any) -> float:
    s = str(iso_val or "").strip()
    if not s:
        return 0.0
    if isinstance(iso_val, (int, float)):
        return float(iso_val)
    try:
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def format_utc_iso(ts: Optional[float] = None) -> str:
    dt = (
        datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
        if ts is not None
        else datetime.datetime.now(datetime.timezone.utc)
    )
    return dt.isoformat().replace("+00:00", "Z")


def compute_canonical_bookmark_id(item: Dict[str, Any]) -> str:
    """Calcola l'ID canonico cross-device per tipo di bookmark."""
    src = str(item.get("source") or "").strip().lower()
    extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
    media_id = str(item.get("media_id") or "").strip()
    slug = str(item.get("slug") or "").strip()

    if src == "twitch":
        vod_id = str(extra.get("vodId") or "").strip()
        if vod_id:
            return f"twitch:vod:{vod_id}"
        uid = str(extra.get("twitch_user_id") or item.get("twitch_user_id") or "").strip()
        if uid.isdigit():
            return f"twitch:uid:{uid}"
        lg = str(extra.get("twitch_login") or media_id or slug).strip().lower()
        return f"twitch:{lg}"
    if src == "anime":
        base_slug = (slug or media_id.split(":")[0]).strip().lower()
        return f"anime:{base_slug}"
    if src == "movies_tv":
        base_id = media_id.split(":")[0].strip().lower()
        return f"movies_tv:{base_id}"
    if src in ("sport", "youtube"):
        return f"{src}:{media_id}"
    raw_id = str(item.get("id") or f"{src}:{media_id}").strip()
    return raw_id


def sanitize_extra_dict(extra: Any) -> Dict[str, Any]:
    if not isinstance(extra, dict):
        return {}
    clean: Dict[str, Any] = {}
    for k, v in extra.items():
        ks = str(k)
        if _FORBIDDEN_SECRET_KEY_PATTERNS.search(ks):
            continue
        if isinstance(v, dict):
            clean[ks] = sanitize_extra_dict(v)
        elif isinstance(v, (str, int, float, bool)) or v is None:
            if isinstance(v, str) and (
                v.startswith("ya29.")
                or "SAPISID=" in v
                or "__Secure-1PSID=" in v
                or re.match(r"^[A-Za-z]:\\", v)
            ):
                continue
            clean[ks] = v
        elif isinstance(v, list):
            clean[ks] = [x for x in v if isinstance(x, (str, int, float, bool, dict))]
    return clean


def merge_bookmark_records(local_it: Dict[str, Any], remote_row: Dict[str, Any], local_ts: float, remote_ts: float) -> Dict[str, Any]:
    """Unisce record locale e remoto: LWW per i metadati, max() monotòno per tutti i progressi."""
    remote_wins_meta = remote_ts >= local_ts
    winner_extra = sanitize_extra_dict(remote_row.get("extra") if remote_wins_meta else local_it.get("extra"))
    loser_extra = sanitize_extra_dict(local_it.get("extra") if remote_wins_meta else remote_row.get("extra"))
    merged_extra = {**loser_extra, **winner_extra}

    # max() per watched_by_season
    wbs: Dict[str, int] = {}
    for src_wbs in (local_it.get("watched_by_season"), remote_row.get("watched_by_season")):
        if isinstance(src_wbs, dict):
            for sk, sv in src_wbs.items():
                try:
                    k_norm = str(int(sk))
                    wbs[k_norm] = max(wbs.get(k_norm, 0), max(0, int(sv or 0)))
                except Exception:
                    pass

    # max() per episode_progress
    ep_prog: Dict[str, Dict[str, Any]] = {}
    for src_ep in (local_it.get("episode_progress"), remote_row.get("episode_progress")):
        if isinstance(src_ep, dict):
            for ek, ev in src_ep.items():
                if not isinstance(ev, dict):
                    continue
                prev = ep_prog.get(str(ek))
                p_sec = max(int((prev or {}).get("progress_sec") or 0), max(0, int(ev.get("progress_sec") or 0)))
                d_sec = max(int((prev or {}).get("duration_sec") or 0), max(0, int(ev.get("duration_sec") or 0)))
                comp = bool((prev or {}).get("completed", False) or ev.get("completed", False))
                u_at = max(int((prev or {}).get("updated_at") or 0), int(ev.get("updated_at") or 0))
                ep_prog[str(ek)] = {
                    "progress_sec": p_sec,
                    "duration_sec": d_sec,
                    "completed": comp,
                    "updated_at": u_at,
                }

    max_prog_sec = max(int(local_it.get("progress_sec") or 0), int(remote_row.get("progress_sec") or 0))
    max_dur_sec = max(int(local_it.get("duration_sec") or 0), int(remote_row.get("duration_sec") or 0))
    max_watched_eps = max(int(local_it.get("watched_episodes") or 0), int(remote_row.get("watched_episodes") or 0))
    max_known_eps = max(int(local_it.get("known_episodes") or 0), int(remote_row.get("known_episodes") or 0))
    max_known_seasons = max(int(local_it.get("known_seasons") or 0), int(remote_row.get("known_seasons") or 0))

    meta_src = remote_row if remote_wins_meta else local_it
    fallback_src = local_it if remote_wins_meta else remote_row
    local_id = str(local_it.get("id") or f"{meta_src.get('source')}:{meta_src.get('media_id')}")

    merged = dict(local_it)
    merged.update({
        "id": local_id,
        "source": str(meta_src.get("source") or fallback_src.get("source") or ""),
        "media_id": str(meta_src.get("media_id") or fallback_src.get("media_id") or ""),
        "slug": str(meta_src.get("slug") or fallback_src.get("slug") or ""),
        "title": str(meta_src.get("title") or fallback_src.get("title") or ""),
        "category": str(meta_src.get("category") or fallback_src.get("category") or "saved"),
        "aspect": str(meta_src.get("aspect") or fallback_src.get("aspect") or "16:9"),
        "cover_url": str(meta_src.get("cover_url") or fallback_src.get("cover_url") or ""),
        "pinned": bool(meta_src.get("pinned", False)),
        "pin_order": int(meta_src.get("pin_order") or 0),
        "track_releases": bool(meta_src.get("track_releases", False)),
        "is_upcoming": bool(meta_src.get("is_upcoming", False)),
        "series_status": str(meta_src.get("series_status") or fallback_src.get("series_status") or "unknown"),
        "watched_state": str(meta_src.get("watched_state") or "in_progress"),
        "completed_at": meta_src.get("completed_at"),
        "progress_label": str(meta_src.get("progress_label") or fallback_src.get("progress_label") or ""),
        "progress_sec": max_prog_sec,
        "duration_sec": max_dur_sec,
        "watched_episodes": max_watched_eps,
        "known_episodes": max_known_eps,
        "tracked_season": max(1, int(meta_src.get("tracked_season") or fallback_src.get("tracked_season") or 1)),
        "known_seasons": max_known_seasons,
        "seasons_info": meta_src.get("seasons_info") or fallback_src.get("seasons_info") or [],
        "watched_by_season": wbs,
        "episode_progress": ep_prog,
        "current_episode": meta_src.get("current_episode") or fallback_src.get("current_episode"),
        "extra": merged_extra,
        "created_at": min(
            int(local_it.get("created_at") or int(time.time())),
            int(remote_row.get("client_created_at") or local_it.get("created_at") or int(time.time())),
        ),
        "updated_at": int(max(local_ts, remote_ts) or int(time.time())),
    })
    return merged


class AccountSyncManager:
    """Gestore Account Supabase + Outbox Offline + Sync Bidirezionale."""

    def __init__(
        self,
        bookmark_manager: Any,
        data_dir: Optional[Path] = None,
        http_session: Optional[requests.Session] = None,
        manga_service: Optional[Any] = None,
    ) -> None:
        self._bm = bookmark_manager
        self._manga = manga_service
        self._dir = Path(data_dir) if data_dir is not None else DATA_DIR
        self._lock = threading.RLock()
        self._token_store = SecureTokenStore(storage_dir=self._dir)
        self._http = http_session or requests.Session()
        self._outbox_path = self._dir / "sync_outbox.json"
        self._state_path = self._dir / "sync_state.json"
        self._backup_path = self._dir / "bookmarks.before_cloud_merge.json"
        self._device_label = f"{platform.system()} · {platform.node() or 'SCENA'}"[:48]
        self._wifi_connected = True
        self._debounce_timer: Optional[threading.Timer] = None
        self._poll_stop = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self._syncing = False

        self._outbox: Dict[str, Dict[str, Any]] = self._load_json(self._outbox_path, default={})
        self._state: Dict[str, Any] = self._load_json(
            self._state_path,
            default={
                "merged_user_ids": [],
                "last_sync_cursor": "",
                "last_sync_ts": 0,
                "last_error": "",
                "paused_project": False,
            },
        )

    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        if path.is_file():
            try:
                val = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(val, type(default)):
                    return val
            except Exception:
                pass
        return copy.deepcopy(default)

    def _save_outbox_locked(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._outbox_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._outbox, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._outbox_path)

    def _save_state_locked(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._state, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._state_path)

    def _supabase_endpoints(self) -> Tuple[str, str]:
        cfg = load_local_config()
        def_url, def_key = load_build_supabase_defaults()
        url = str(os.environ.get("SCENA_SUPABASE_URL") or cfg.get("supabase_url") or def_url or "").strip().rstrip("/")
        anon_key = str(os.environ.get("SCENA_SUPABASE_ANON_KEY") or cfg.get("supabase_anon_key") or def_key or "").strip()
        assert_not_service_role_key(anon_key)
        return url, anon_key

    def is_configured(self) -> bool:
        url, key = self._supabase_endpoints()
        return bool(url.startswith(("https://", "http://")) and key)

    def set_network_hint(self, wifi: bool = True) -> None:
        self._wifi_connected = bool(wifi)

    def _classify_supabase_exception(self, exc: Exception) -> AccountSyncError:
        msg = str(exc)
        low = msg.lower()
        if any(k in low for k in ("paused", "540", "521", "name or service not known", "nodename nor servname")):
            with self._lock:
                self._state["paused_project"] = True
                self._state["last_error"] = (
                    "Il progetto Supabase Free sembra in pausa per inattività (>7 giorni). "
                    "Riattivalo dalla dashboard Supabase con 'Restore project'."
                )
                self._save_state_locked()
            return AccountSyncError("SUPABASE_PROJECT_PAUSED", self._state["last_error"], retryable=True)
        return AccountSyncError("SYNC_NETWORK_ERROR", f"Connessione cloud non disponibile (modalità offline attiva): {msg}", retryable=True)

    def _check_paused_http(self, resp: requests.Response) -> None:
        txt_low = (resp.text or "")[:500].lower()
        if resp.status_code in (521, 540) or "project is paused" in txt_low or "tenant or user not found" in txt_low:
            err_msg = (
                "Il progetto Supabase Free risulta in pausa per inattività (>7 giorni senza richieste). "
                "Apri la dashboard Supabase e premi 'Restore project' per riattivarlo."
            )
            with self._lock:
                self._state["paused_project"] = True
                self._state["last_error"] = err_msg
                self._save_state_locked()
            raise AccountSyncError("SUPABASE_PROJECT_PAUSED", err_msg, retryable=True)

    def _auth_request(
        self,
        method: str,
        subpath: str,
        *,
        payload: Optional[Dict[str, Any]] = None,
        bearer: Optional[str] = None,
        timeout: float = 12.0,
    ) -> requests.Response:
        base_url, anon_key = self._supabase_endpoints()
        if not base_url or not anon_key:
            raise AccountSyncError(
                "SUPABASE_NOT_CONFIGURED",
                "Configura SUPABASE_URL e SUPABASE_ANON_KEY nelle Impostazioni → Account e Sync per attivare il cloud.",
            )
        headers: Dict[str, str] = {
            "apikey": anon_key,
            "Content-Type": "application/json",
        }
        headers["Authorization"] = f"Bearer {bearer or anon_key}"
        try:
            resp = self._http.request(method, f"{base_url}{subpath}", json=payload, headers=headers, timeout=timeout)
        except Exception as exc:
            raise self._classify_supabase_exception(exc) from exc
        self._check_paused_http(resp)
        with self._lock:
            if self._state.get("paused_project"):
                self._state["paused_project"] = False
                self._save_state_locked()
        return resp

    def _ensure_valid_access_token(self) -> Tuple[str, str, str]:
        """Restituisce (access_token, user_id, email), eseguendo refresh automatico del token se prossimo a scadenza."""
        sess = self._token_store.load_session()
        if not isinstance(sess, dict) or not sess.get("access_token"):
            raise AccountSyncError("NOT_AUTHENTICATED", "Effettua l'accesso all'account SCENA.")
        exp = float(sess.get("expires_at") or 0)
        access_tok = str(sess.get("access_token") or "")
        refresh_tok = str(sess.get("refresh_token") or "")
        uid = str(sess.get("user_id") or "")
        email = str(sess.get("email") or "")

        if exp > 0 and time.time() >= (exp - 60) and refresh_tok:
            resp = self._auth_request(
                "POST",
                "/auth/v1/token?grant_type=refresh_token",
                payload={"refresh_token": refresh_tok},
            )
            if resp.status_code == 200:
                data = resp.json()
                new_sess = self._extract_session_dict(data, fallback_email=email)
                self._token_store.save_session(new_sess)
                return new_sess["access_token"], new_sess["user_id"], new_sess["email"]
            if resp.status_code in (400, 401):
                self._token_store.clear_session()
                raise AccountSyncError("SESSION_EXPIRED", "Sessione account scaduta: effettua nuovamente l'accesso.")
        return access_tok, uid, email

    @staticmethod
    def _extract_session_dict(data: Dict[str, Any], fallback_email: str = "") -> Dict[str, Any]:
        user = data.get("user") if isinstance(data.get("user"), dict) else {}
        exp_in = int(data.get("expires_in") or 3600)
        exp_at = float(data.get("expires_at") or (time.time() + exp_in))
        return {
            "access_token": str(data.get("access_token") or ""),
            "refresh_token": str(data.get("refresh_token") or ""),
            "expires_at": exp_at,
            "user_id": str(user.get("id") or data.get("user_id") or ""),
            "email": str(user.get("email") or fallback_email or "").strip().lower(),
        }

    # =========================================================================
    # 1. Autenticazione Account SCENA
    # =========================================================================
    def get_status(self) -> Dict[str, Any]:
        configured = False
        config_error = ""
        try:
            configured = self.is_configured()
        except AccountSyncError as exc:
            config_error = exc.message
        sess = self._token_store.load_session()
        logged_in = bool(isinstance(sess, dict) and sess.get("access_token") and sess.get("user_id"))
        with self._lock:
            outbox_count = len(self._outbox)
            last_sync_ts = int(self._state.get("last_sync_ts") or 0)
            last_err = config_error or str(self._state.get("last_error") or "")
            paused_proj = bool(self._state.get("paused_project", False))
        return {
            "ok": True,
            "configured": configured,
            "guest_mode": not logged_in,
            "authenticated": logged_in,
            "email": str((sess or {}).get("email") or "") if logged_in else "",
            "user_id": str((sess or {}).get("user_id") or "") if logged_in else "",
            "device_label": self._device_label,
            "token_storage": self._token_store.backend_name,
            "pending_outbox_count": outbox_count,
            "last_sync_ts": last_sync_ts,
            "last_error": last_err,
            "paused_project": paused_proj,
            "has_local_backup": self._backup_path.is_file(),
            "syncing": self._syncing,
        }

    def register(self, email: str, password: str) -> Dict[str, Any]:
        clean_email = str(email or "").strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean_email):
            raise AccountSyncError("INVALID_EMAIL", "Inserisci un indirizzo email valido.")
        if len(str(password or "")) < 8:
            raise AccountSyncError("WEAK_PASSWORD", "La password deve contenere almeno 8 caratteri.")

        resp = self._auth_request("POST", "/auth/v1/signup", payload={"email": clean_email, "password": password})
        data = resp.json() if resp.content else {}
        if resp.status_code not in (200, 201):
            msg = str(data.get("msg") or data.get("error_description") or data.get("message") or "Registrazione non riuscita.")
            raise AccountSyncError("SIGNUP_FAILED", msg)

        if data.get("access_token"):
            sess = self._extract_session_dict(data, fallback_email=clean_email)
            self._token_store.save_session(sess)
            self._run_first_login_merge_if_needed(sess["user_id"])
            return {
                **self.get_status(),
                "confirmation_required": False,
                "message": "Account creato e sincronizzato.",
            }
        return {
            **self.get_status(),
            "confirmation_required": True,
            "message": "Account registrato! Inserisci il codice ricevuto via email o conferma il link (controlla anche la cartella Spam).",
        }

    def login(self, email: str, password: str) -> Dict[str, Any]:
        clean_email = str(email or "").strip().lower()
        if not clean_email or not password:
            raise AccountSyncError("MISSING_CREDENTIALS", "Inserisci email e password.")
        resp = self._auth_request(
            "POST",
            "/auth/v1/token?grant_type=password",
            payload={"email": clean_email, "password": password},
        )
        data = resp.json() if resp.content else {}
        if resp.status_code != 200 or not data.get("access_token"):
            raise AccountSyncError("INVALID_LOGIN", "Email o password non corretti.")
        sess = self._extract_session_dict(data, fallback_email=clean_email)
        self._token_store.save_session(sess)
        self._run_first_login_merge_if_needed(sess["user_id"])
        return self.get_status()

    def request_password_recovery_otp(self, email: str) -> Dict[str, Any]:
        """Richiede l'invio del codice OTP numerico di recupero password via Supabase Auth (SMTP Gmail).
        ANTI-ENUMERAZIONE: restituisce SEMPRE lo stesso identico messaggio per email esistenti e inesistenti."""
        clean_email = str(email or "").strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean_email):
            raise AccountSyncError("INVALID_EMAIL", "Inserisci un indirizzo email valido.")
        try:
            self._auth_request("POST", "/auth/v1/recover", payload={"email": clean_email})
        except AccountSyncError as exc:
            if exc.code in ("SUPABASE_NOT_CONFIGURED", "SUPABASE_PROJECT_PAUSED", "FORBIDDEN_SERVICE_ROLE"):
                raise
            # Per qualsiasi altro errore Auth non rivelare mai se l'email esiste
        return {
            "ok": True,
            "message": ANTI_ENUMERATION_RECOVERY_MSG,
        }

    def confirm_password_recovery_otp(self, email: str, otp_code: str, new_password: str) -> Dict[str, Any]:
        clean_email = str(email or "").strip().lower()
        clean_code = re.sub(r"\s+", "", str(otp_code or ""))
        if not clean_email or not clean_code:
            raise AccountSyncError("MISSING_OTP", "Inserisci email e codice numerico ricevuto via email.")
        if len(str(new_password or "")) < 8:
            raise AccountSyncError("WEAK_PASSWORD", "La nuova password deve contenere almeno 8 caratteri.")

        resp = self._auth_request(
            "POST",
            "/auth/v1/verify",
            payload={"type": "recovery", "email": clean_email, "token": clean_code},
        )
        data = resp.json() if resp.content else {}
        if resp.status_code != 200 or not data.get("access_token"):
            raise AccountSyncError("INVALID_OTP", "Codice non valido o scaduto. Richiedi un nuovo codice (controlla anche Spam).")

        sess = self._extract_session_dict(data, fallback_email=clean_email)
        pw_resp = self._auth_request(
            "PUT",
            "/auth/v1/user",
            payload={"password": new_password},
            bearer=sess["access_token"],
        )
        if pw_resp.status_code != 200:
            pw_data = pw_resp.json() if pw_resp.content else {}
            raise AccountSyncError(
                "PASSWORD_UPDATE_FAILED",
                str(pw_data.get("msg") or pw_data.get("message") or "Impossibile aggiornare la password."),
            )
        self._token_store.save_session(sess)
        self._run_first_login_merge_if_needed(sess["user_id"])
        return {
            **self.get_status(),
            "message": "Password aggiornata con successo.",
        }

    def change_password(self, new_password: str) -> Dict[str, Any]:
        if len(str(new_password or "")) < 8:
            raise AccountSyncError("WEAK_PASSWORD", "La nuova password deve contenere almeno 8 caratteri.")
        token, _uid, _email = self._ensure_valid_access_token()
        resp = self._auth_request("PUT", "/auth/v1/user", payload={"password": new_password}, bearer=token)
        if resp.status_code != 200:
            data = resp.json() if resp.content else {}
            raise AccountSyncError(
                "PASSWORD_UPDATE_FAILED",
                str(data.get("msg") or data.get("message") or "Impossibile cambiare la password."),
            )
        return {"ok": True, "message": "Password aggiornata con successo."}

    def logout(self, global_all_devices: bool = False) -> Dict[str, Any]:
        sess = self._token_store.load_session()
        if isinstance(sess, dict) and sess.get("access_token") and self.is_configured():
            scope = "global" if global_all_devices else "local"
            try:
                self._auth_request("POST", f"/auth/v1/logout?scope={scope}", bearer=str(sess["access_token"]))
            except Exception:
                pass
        self._token_store.clear_session()
        return self.get_status()

    def delete_account(self, confirm_phrase: str) -> Dict[str, Any]:
        if str(confirm_phrase or "").strip().upper() != "ELIMINA":
            raise AccountSyncError("CONFIRMATION_REQUIRED", "Scrivi ELIMINA per confermare la cancellazione definitiva dell'account.")
        token, uid, _email = self._ensure_valid_access_token()
        resp = self._auth_request("POST", "/rest/v1/rpc/delete_my_account", payload={}, bearer=token)
        if resp.status_code not in (200, 204):
            data = resp.json() if resp.content else {}
            raise AccountSyncError(
                "DELETE_ACCOUNT_FAILED",
                str(data.get("message") or "Impossibile eliminare l'account sul server."),
            )
        self._token_store.clear_session()
        with self._lock:
            self._outbox.clear()
            self._save_outbox_locked()
            merged_ids = [x for x in (self._state.get("merged_user_ids") or []) if x != uid]
            self._state["merged_user_ids"] = merged_ids
            self._state["last_sync_cursor"] = ""
            self._state["last_error"] = ""
            self._save_state_locked()
        return {
            **self.get_status(),
            "deleted": True,
            "message": "Account cloud eliminato definitivamente (cascade su tutti i dati cloud). I tuoi dati locali restano disponibili in modalità ospite.",
        }

    # =========================================================================
    # 2. Outbox Offline, Backup Pre-Merge & Sync Bidirezionale
    # =========================================================================
    def _create_pre_merge_local_backup(self) -> None:
        with self._bm._lock:
            items_copy = copy.deepcopy(list(self._bm._items.values()))
        payload = {
            "backup_created_at": int(time.time()),
            "items": items_copy,
        }
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._backup_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._backup_path)

    def restore_from_local_backup(self) -> Dict[str, Any]:
        if not self._backup_path.is_file():
            raise AccountSyncError("NO_LOCAL_BACKUP", "Nessun file bookmarks.before_cloud_merge.json trovato su questo dispositivo.")
        raw = json.loads(self._backup_path.read_text(encoding="utf-8"))
        items = raw.get("items") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            raise AccountSyncError("CORRUPT_BACKUP", "Il file di backup locale non è valido.")
        now = int(time.time())
        with self._bm._lock:
            self._bm._items.clear()
            for it in items:
                if isinstance(it, dict) and it.get("id"):
                    restored = dict(it)
                    restored["updated_at"] = now
                    self._bm._items[str(restored["id"])] = restored
            self._bm._save()
        # Accoda i bookmark ripristinati per allineare anche il cloud se loggato
        for it in items:
            if isinstance(it, dict) and it.get("id"):
                self.enqueue_bookmark_upsert(it, trigger_push=False)
        self._schedule_debounced_sync()
        return {
            "ok": True,
            "restored_count": len(items),
            "status": self.get_status(),
        }

    def reset_sync_state(self) -> Dict[str, Any]:
        with self._lock:
            self._outbox.clear()
            self._save_outbox_locked()
            self._state["last_sync_cursor"] = ""
            self._state["last_sync_ts"] = 0
            self._state["last_error"] = ""
            self._save_state_locked()
        return self.get_status()

    def _bookmark_to_cloud_row(self, user_id: str, item: Dict[str, Any], deleted_at: Optional[str] = None) -> Dict[str, Any]:
        cid = compute_canonical_bookmark_id(item)
        return {
            "user_id": user_id,
            "canonical_id": cid,
            "source": str(item.get("source") or ""),
            "media_id": str(item.get("media_id") or ""),
            "slug": str(item.get("slug") or ""),
            "title": str(item.get("title") or ""),
            "category": str(item.get("category") or "saved"),
            "aspect": str(item.get("aspect") or "16:9"),
            "cover_url": str(item.get("cover_url") or ""),
            "pinned": bool(item.get("pinned", False)),
            "pin_order": int(item.get("pin_order") or 0),
            "track_releases": bool(item.get("track_releases", False)),
            "is_upcoming": bool(item.get("is_upcoming", False)),
            "series_status": str(item.get("series_status") or "unknown"),
            "watched_state": str(item.get("watched_state") or "in_progress"),
            "completed_at": item.get("completed_at"),
            "progress_label": str(item.get("progress_label") or ""),
            "progress_sec": max(0, int(item.get("progress_sec") or 0)),
            "duration_sec": max(0, int(item.get("duration_sec") or 0)),
            "watched_episodes": max(0, int(item.get("watched_episodes") or 0)),
            "known_episodes": max(0, int(item.get("known_episodes") or 0)),
            "tracked_season": max(1, int(item.get("tracked_season") or 1)),
            "known_seasons": max(0, int(item.get("known_seasons") or 0)),
            "seasons_info": item.get("seasons_info") if isinstance(item.get("seasons_info"), list) else [],
            "watched_by_season": item.get("watched_by_season") if isinstance(item.get("watched_by_season"), dict) else {},
            "episode_progress": item.get("episode_progress") if isinstance(item.get("episode_progress"), dict) else {},
            "current_episode": item.get("current_episode") if isinstance(item.get("current_episode"), dict) else None,
            "extra": sanitize_extra_dict(item.get("extra")),
            "client_created_at": int(item.get("created_at") or int(time.time())),
            "deleted_at": deleted_at,
        }

    def enqueue_bookmark_upsert(self, item: Dict[str, Any], trigger_push: bool = True) -> None:
        if not isinstance(item, dict):
            return
        cid = compute_canonical_bookmark_id(item)
        snap = copy.deepcopy(item)
        snap["extra"] = sanitize_extra_dict(snap.get("extra"))
        with self._lock:
            self._outbox[cid] = {
                "op": "upsert",
                "canonical_id": cid,
                "item": snap,
                "queued_at": time.time(),
            }
            self._save_outbox_locked()
        if trigger_push:
            self._schedule_debounced_sync()

    def enqueue_bookmark_tombstone(self, item: Dict[str, Any], trigger_push: bool = True) -> None:
        if not isinstance(item, dict):
            return
        cid = compute_canonical_bookmark_id(item)
        snap = copy.deepcopy(item)
        snap["extra"] = sanitize_extra_dict(snap.get("extra"))
        with self._lock:
            self._outbox[cid] = {
                "op": "delete",
                "canonical_id": cid,
                "item": snap,
                "deleted_at": format_utc_iso(),
                "queued_at": time.time(),
            }
            self._save_outbox_locked()
        if trigger_push:
            self._schedule_debounced_sync()

    def enqueue_preferences_push(self) -> None:
        with self._lock:
            self._outbox["__user_prefs__"] = {
                "op": "prefs",
                "queued_at": time.time(),
            }
            self._save_outbox_locked()
        self._schedule_debounced_sync()

    def _schedule_debounced_sync(self, delay_sec: float = 1.5) -> None:
        cfg = load_local_config()
        if not bool(cfg.get("sync_auto_enabled", True)):
            return
        if not self.is_configured():
            return
        sess = self._token_store.load_session()
        if not isinstance(sess, dict) or not sess.get("access_token"):
            return
        with self._lock:
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
            t = threading.Timer(delay_sec, self._safe_bg_sync)
            t.daemon = True
            self._debounce_timer = t
            t.start()

    def _safe_bg_sync(self) -> None:
        try:
            self.sync_now(manual=False)
        except Exception:
            pass

    def _run_first_login_merge_if_needed(self, user_id: str) -> None:
        if not user_id:
            return
        with self._lock:
            merged_users = list(self._state.get("merged_user_ids") or [])
            already_merged = user_id in merged_users
        if not already_merged:
            # 1) Backup locale obbligatorio PRIMA del primo merge cloud
            self._create_pre_merge_local_backup()
            # 2) Accoda tutti i bookmark locali esistenti per il merge bidirezionale iniziale
            with self._bm._lock:
                local_all = [dict(x) for x in self._bm._items.values()]
            for it in local_all:
                self.enqueue_bookmark_upsert(it, trigger_push=False)
            self.enqueue_preferences_push()
            with self._lock:
                merged_users.append(user_id)
                self._state["merged_user_ids"] = list(dict.fromkeys(merged_users))
                self._state["last_sync_cursor"] = ""
                self._save_state_locked()
        try:
            self.sync_now(manual=True)
        except Exception:
            pass

    def sync_now(self, manual: bool = True) -> Dict[str, Any]:
        cfg = load_local_config()
        if not manual and bool(cfg.get("sync_wifi_only", False)) and not self._wifi_connected:
            return {**self.get_status(), "skipped_reason": "wifi_only"}

        token, uid, _email = self._ensure_valid_access_token()
        base_url, anon_key = self._supabase_endpoints()
        headers = {
            "apikey": anon_key,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        self._syncing = True
        try:
            # 1) PULL incrementale dal server (updated_at > last_sync_cursor) PRIMA del push per risolvere LWW + max() senza sovrascritture cieche
            with self._lock:
                cursor = str(self._state.get("last_sync_cursor") or "").strip()
            qs_parts = [f"user_id=eq.{urllib.parse.quote(uid)}", "order=updated_at.asc"]
            if cursor:
                qs_parts.append(f"updated_at=gt.{urllib.parse.quote(cursor)}")
            pull_url = f"{base_url}/rest/v1/bookmarks?{'&'.join(qs_parts)}"
            try:
                r_pull = self._http.get(pull_url, headers=headers, timeout=14.0)
            except Exception as exc:
                raise self._classify_supabase_exception(exc) from exc
            self._check_paused_http(r_pull)
            if r_pull.status_code != 200:
                raise AccountSyncError("PULL_FAILED", f"Errore pull bookmarks (HTTP {r_pull.status_code})", retryable=True)

            remote_rows = r_pull.json() if r_pull.content else []
            max_cursor = cursor

            # Mappa locale indicizzata per canonical_id
            with self._bm._lock:
                local_by_cid: Dict[str, Tuple[str, Dict[str, Any]]] = {}
                for bm_id, bm_obj in self._bm._items.items():
                    local_by_cid[compute_canonical_bookmark_id(bm_obj)] = (bm_id, dict(bm_obj))

                local_changed = False
                for r_row in (remote_rows if isinstance(remote_rows, list) else []):
                    if not isinstance(r_row, dict) or not r_row.get("canonical_id"):
                        continue
                    cid = str(r_row["canonical_id"])
                    srv_upd_iso = str(r_row.get("updated_at") or "")
                    if srv_upd_iso and srv_upd_iso > max_cursor:
                        max_cursor = srv_upd_iso
                    r_ts = parse_iso_ts(srv_upd_iso)
                    r_del_iso = r_row.get("deleted_at")
                    r_del_ts = parse_iso_ts(r_del_iso) if r_del_iso else 0.0

                    # Controlla se c'è una modifica locale in coda outbox più recente
                    with self._lock:
                        queued = self._outbox.get(cid)
                    loc_pair = local_by_cid.get(cid)

                    if r_del_iso:
                        # Tombstone remoto: elimina localmente se non c'è un upsert locale più recente del tombstone
                        loc_ts = float(loc_pair[1].get("updated_at") or 0) if loc_pair else 0.0
                        if loc_pair and r_del_ts >= loc_ts:
                            self._bm._items.pop(loc_pair[0], None)
                            local_by_cid.pop(cid, None)
                            local_changed = True
                            with self._lock:
                                if queued and float(queued.get("queued_at") or 0) <= r_del_ts:
                                    self._outbox.pop(cid, None)
                        continue

                    if loc_pair is not None:
                        loc_id, loc_it = loc_pair
                        # Se il locale ha un tombstone in outbox più recente del remoto, lascia che il push lo cancelli
                        if queued and queued.get("op") == "delete" and float(queued.get("queued_at") or 0) > r_ts:
                            continue
                        loc_ts = float(loc_it.get("updated_at") or 0)
                        merged_it = merge_bookmark_records(loc_it, r_row, loc_ts, r_ts)
                        self._bm._items[loc_id] = merged_it
                        local_by_cid[cid] = (loc_id, merged_it)
                        local_changed = True
                        # Se in outbox c'era un upsert, aggiorna l'item in outbox col record fuso (così max() sale anche sul cloud!)
                        if queued and queued.get("op") == "upsert":
                            with self._lock:
                                self._outbox[cid]["item"] = copy.deepcopy(merged_it)
                    else:
                        if queued and queued.get("op") == "delete" and float(queued.get("queued_at") or 0) >= r_ts:
                            continue
                        new_id = f"{r_row.get('source')}:{r_row.get('media_id')}"
                        seeded = merge_bookmark_records({"id": new_id, "created_at": int(r_row.get("client_created_at") or int(r_ts or time.time()))}, r_row, 0.0, r_ts)
                        self._bm._items[new_id] = seeded
                        local_by_cid[cid] = (new_id, seeded)
                        local_changed = True

                if local_changed:
                    self._bm._save()

            # 2) PUSH batch outbox (upserts + tombstones) verso Supabase PostgREST
            with self._lock:
                pending_entries = dict(self._outbox)

            bm_rows_to_push: List[Dict[str, Any]] = []
            pushed_cids: List[str] = []
            want_prefs_push = False

            for key, entry in pending_entries.items():
                if key == "__user_prefs__":
                    want_prefs_push = True
                    continue
                op = entry.get("op")
                it = entry.get("item")
                if not isinstance(it, dict):
                    pushed_cids.append(key)
                    continue
                del_at = str(entry.get("deleted_at") or format_utc_iso()) if op == "delete" else None
                bm_rows_to_push.append(self._bookmark_to_cloud_row(uid, it, deleted_at=del_at))
                pushed_cids.append(key)

            if bm_rows_to_push:
                push_headers = {**headers, "Prefer": "resolution=merge-duplicates,return=representation"}
                r_push = self._http.post(
                    f"{base_url}/rest/v1/bookmarks?on_conflict=user_id,canonical_id",
                    json=bm_rows_to_push,
                    headers=push_headers,
                    timeout=15.0,
                )
                self._check_paused_http(r_push)
                if r_push.status_code not in (200, 201):
                    raise AccountSyncError("PUSH_FAILED", f"Errore push bookmarks (HTTP {r_push.status_code})", retryable=True)
                returned_rows = r_push.json() if r_push.content else []
                for rr in (returned_rows if isinstance(returned_rows, list) else []):
                    if isinstance(rr, dict) and str(rr.get("updated_at") or "") > max_cursor:
                        max_cursor = str(rr["updated_at"])
                with self._lock:
                    for cid in pushed_cids:
                        self._outbox.pop(cid, None)
                    self._save_outbox_locked()

            # 3) Sync Preferenze Utente (SOLO Tipo B — mai token/cookie/credenziali/path!)
            self._sync_user_preferences(base_url, headers, uid, push_local=want_prefs_push)
            if want_prefs_push:
                with self._lock:
                    self._outbox.pop("__user_prefs__", None)
                    self._save_outbox_locked()

            # 4) Sync Manga (Fase 3) se abilitato (`sync_manga_progress`)
            if self._manga is not None and bool(cfg.get("sync_manga_progress", True)):
                try:
                    self._sync_manga_tables(base_url, headers, uid)
                except Exception:
                    pass

            now_int = int(time.time())
            with self._lock:
                if max_cursor:
                    self._state["last_sync_cursor"] = max_cursor
                self._state["last_sync_ts"] = now_int
                self._state["last_error"] = ""
                self._state["paused_project"] = False
                self._save_state_locked()

            return self.get_status()
        except AccountSyncError as exc:
            with self._lock:
                self._state["last_error"] = exc.message
                self._save_state_locked()
            raise
        except Exception as exc:
            err = self._classify_supabase_exception(exc)
            with self._lock:
                self._state["last_error"] = err.message
                self._save_state_locked()
            raise err from exc
        finally:
            self._syncing = False

    def _sync_user_preferences(self, base_url: str, headers: Dict[str, str], uid: str, push_local: bool) -> None:
        cfg = load_local_config()
        local_prefs = extract_syncable_user_preferences(cfg)
        r_get = self._http.get(
            f"{base_url}/rest/v1/user_preferences?user_id=eq.{urllib.parse.quote(uid)}&limit=1",
            headers=headers,
            timeout=10.0,
        )
        remote_rows = r_get.json() if (r_get.status_code == 200 and r_get.content) else []
        remote_prefs = (remote_rows[0].get("prefs") if (isinstance(remote_rows, list) and remote_rows and isinstance(remote_rows[0], dict)) else None)

        if push_local or not isinstance(remote_prefs, dict):
            merged_prefs = {**(remote_prefs if isinstance(remote_prefs, dict) else {}), **local_prefs}
            self._http.post(
                f"{base_url}/rest/v1/user_preferences?on_conflict=user_id",
                json=[{"user_id": uid, "prefs": merged_prefs}],
                headers={**headers, "Prefer": "resolution=merge-duplicates"},
                timeout=10.0,
            )
        elif isinstance(remote_prefs, dict) and remote_prefs:
            # Applica in locale SOLO chiavi Tipo B validate dallo schema!
            safe_patch = {k: v for k, v in remote_prefs.items() if k in local_prefs}
            if safe_patch:
                apply_settings_patch(cfg, safe_patch)
                save_local_config(cfg)

    def _sync_manga_tables(self, base_url: str, headers: Dict[str, str], uid: str) -> None:
        if self._manga is None:
            return
        # Pull tabelle Manga dell'utente (RLS auth.uid() = user_id su manga_library e manga_progress)
        r_lib = self._http.get(f"{base_url}/rest/v1/manga_library?user_id=eq.{urllib.parse.quote(uid)}", headers=headers, timeout=10.0)
        r_prog = self._http.get(f"{base_url}/rest/v1/manga_progress?user_id=eq.{urllib.parse.quote(uid)}", headers=headers, timeout=10.0)
        r_ser = self._http.get(f"{base_url}/rest/v1/manga_series", headers=headers, timeout=10.0)
        r_ss = self._http.get(f"{base_url}/rest/v1/manga_site_series", headers=headers, timeout=10.0)

        rem_lib = r_lib.json() if (r_lib.status_code == 200 and r_lib.content) else []
        rem_prog = r_prog.json() if (r_prog.status_code == 200 and r_prog.content) else []
        rem_ser = r_ser.json() if (r_ser.status_code == 200 and r_ser.content) else []
        rem_ss = r_ss.json() if (r_ss.status_code == 200 and r_ss.content) else []

        self._manga.merge_remote_sync(
            remote_series=rem_ser if isinstance(rem_ser, list) else [],
            remote_site_series=rem_ss if isinstance(rem_ss, list) else [],
            remote_library=rem_lib if isinstance(rem_lib, list) else [],
            remote_progress=rem_prog if isinstance(rem_prog, list) else [],
        )

        # Push stato fuso (upsert con merge-duplicates)
        exp = self._manga.export_sync_payload()
        upsert_hdrs = {**headers, "Prefer": "resolution=merge-duplicates"}
        if exp["series"]:
            rows_s = [
                {
                    "id": str(s["id"]),
                    "title": str(s.get("title") or ""),
                    "type": str(s.get("type") or "manga"),
                    "cover_url": str(s.get("cover_url") or ""),
                    "mu_id": s.get("mu_id"),
                    "al_id": s.get("al_id"),
                    "md_id": s.get("md_id"),
                }
                for s in exp["series"]
            ]
            self._http.post(f"{base_url}/rest/v1/manga_series?on_conflict=id", json=rows_s, headers=upsert_hdrs, timeout=12.0)
        if exp["site_series"]:
            rows_ss = [
                {
                    "id": str(ss["id"]),
                    "series_id": str(ss["series_id"]),
                    "site_id": str(ss.get("site_id") or ""),
                    "slug": str(ss.get("slug") or ""),
                    "url": str(ss.get("url") or ""),
                }
                for ss in exp["site_series"]
            ]
            self._http.post(f"{base_url}/rest/v1/manga_site_series?on_conflict=id", json=rows_ss, headers=upsert_hdrs, timeout=12.0)
        if exp["library"]:
            rows_l = [
                {
                    "user_id": uid,
                    "series_id": str(lb["series_id"]),
                    "status": str(lb.get("status") or "reading"),
                    "deleted_at": lb.get("deleted_at"),
                }
                for lb in exp["library"]
            ]
            self._http.post(f"{base_url}/rest/v1/manga_library?on_conflict=user_id,series_id", json=rows_l, headers=upsert_hdrs, timeout=12.0)
        if exp["progress"]:
            rows_p = [
                {
                    "user_id": uid,
                    "series_id": str(pr["series_id"]),
                    "site_series_id": str(pr.get("site_series_id") or ""),
                    "chapter_text": str(pr.get("chapter_text") or ""),
                    "chapter_num": float(pr.get("chapter_num") or 0.0),
                    "img_index": int(pr.get("img_index") or 0),
                    "ratio": float(pr.get("ratio") or 0.0),
                    "read_at": str(pr.get("read_at") or format_utc_iso()),
                    "deleted_at": pr.get("deleted_at"),
                }
                for pr in exp["progress"]
            ]
            self._http.post(f"{base_url}/rest/v1/manga_progress?on_conflict=user_id,series_id", json=rows_p, headers=upsert_hdrs, timeout=12.0)

    def start_background_poller(self) -> None:
        if self._poll_thread and self._poll_thread.is_alive():
            return
        self._poll_stop.clear()

        def _loop() -> None:
            time.sleep(3.0)
            while not self._poll_stop.is_set():
                cfg = load_local_config()
                interval = max(30, min(3600, int(cfg.get("sync_poll_interval_sec", 120) or 120)))
                if bool(cfg.get("sync_auto_enabled", True)) and self.is_configured():
                    sess = self._token_store.load_session()
                    if isinstance(sess, dict) and sess.get("access_token"):
                        try:
                            self.sync_now(manual=False)
                        except Exception:
                            pass
                self._poll_stop.wait(timeout=float(interval))

        self._poll_thread = threading.Thread(target=_loop, daemon=True, name="scena-cloud-sync-poller")
        self._poll_thread.start()
