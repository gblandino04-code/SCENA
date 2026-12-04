"""Configurazione locale (git-ignored), pin Python 3.12 e caricamento isolato di vendor/."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

IS_FROZEN = bool(getattr(sys, "frozen", False))
if IS_FROZEN:
    _EXE_DIR = Path(sys.executable).resolve().parent
    PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", _EXE_DIR))
else:
    _EXE_DIR = Path(__file__).resolve().parent.parent
    PROJECT_ROOT = _EXE_DIR

_env_res = os.environ.get("SCENA_RESOURCES_DIR", "").strip()
if _env_res:
    RESOURCES_DIR = Path(_env_res)
elif IS_FROZEN:
    # In Electron packaged: resources/backend/scena_backend/scena_backend.exe -> resources/
    RESOURCES_DIR = _EXE_DIR.parent.parent if _EXE_DIR.parent.name.lower() == "backend" else _EXE_DIR.parent
else:
    RESOURCES_DIR = PROJECT_ROOT

VENDOR_DIR = (RESOURCES_DIR / "vendor") if (RESOURCES_DIR / "vendor").is_dir() else (PROJECT_ROOT / "vendor")
VENDOR_TWIXY_DIR = VENDOR_DIR / "twixy"
VENDOR_VAZN_DIR = VENDOR_DIR / "vazn"

_env_data = os.environ.get("SCENA_DATA_DIR", "").strip()
if _env_data:
    DATA_DIR = Path(_env_data)
elif IS_FROZEN:
    DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "SCENA" / "data"
else:
    DATA_DIR = PROJECT_ROOT / "data"

_env_cfg = os.environ.get("SCENA_CONFIG_PATH", "").strip()
if _env_cfg:
    LOCAL_CONFIG_PATH = Path(_env_cfg)
elif IS_FROZEN:
    LOCAL_CONFIG_PATH = DATA_DIR.parent / "config.local.json"
else:
    LOCAL_CONFIG_PATH = PROJECT_ROOT / "config.local.json"

_env_mods = os.environ.get("SCENA_MODULES_DIR", "").strip()
if _env_mods:
    MODULES_DIR = Path(_env_mods)
elif IS_FROZEN:
    MODULES_DIR = DATA_DIR.parent / "modules"
else:
    MODULES_DIR = DATA_DIR / "modules"

CORE_VERSION = os.environ.get("SCENA_CORE_VERSION", "").strip() or "0.1.5"
WATCHPARTY_PROTOCOL = 1
DEFAULT_CATALOG_URL = "https://github.com/gblandino04-code/SCENA/releases/latest/download/index.json"
DEFAULT_WP_LINK_BASE_URL = "https://gblandino04-code.github.io/SCENA/join.html"

DEFAULT_HISTORY_ENABLED: Dict[str, bool] = {
    "youtube": True,
    "twitch": True,
    "anime": True,
    "movies_tv": True,
    "sport": True,
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "theme": "dark",
    "player_exit_behavior": "mini_player",
    "download_dir": "",
    "streaming_community_domain": "streamingcommunityz.racing",
    "streaming_community_override": "",
    "streaming_community_domain_checked_at": 0,
    "watch_party_nickname": "Utente",
    "watch_party_custom_broker": "",
    "watch_party_link_base_url": DEFAULT_WP_LINK_BASE_URL,
    "store_catalog_url": "",
    "store_channel": "stable",
    "store_seen_apps": [],
    "history_enabled": dict(DEFAULT_HISTORY_ENABLED),
    "twitch_oauth_token": "",
    "twitch_refresh_token": "",
    "twitch_client_id": "",
    "twitch_username": "",
    "twitch_display_name": "",
    "twitch_user_id": "",
    "twitch_avatar_url": "",
    "twitch_favorites": [],
    "twitch_stream_mode": "direct_embed",
    "twitch_stream_mode_user_set": False,
    "twitch_default_quality": "",
    "twitch_ad_stripper_enabled": True,
    "twitch_chat_show_timestamps": False,
    "twitch_chat_show_badges": True,
    "twitch_chat_enable_third_party_emotes": True,
    "twitch_chat_font_size": 13,
    "bookmarks_check_interval_min": 15,
}


def assert_python_312() -> str:
    """Verifica che il runtime sia Python 3.12 (richiesto da vendor/twixy/xtra_gui_core.pyc)."""
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError(
            f"SCENA richiede Python 3.12 (trovato {sys.version_info.major}.{sys.version_info.minor}). "
            "Il modulo vendor/twixy/xtra_gui_core.pyc è compilato per Python 3.12."
        )
    return f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"


def ensure_vendor_paths() -> None:
    """Aggiunge esclusivamente vendor/twixy e vendor/vazn interni al progetto SCENA."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    for p in (VENDOR_TWIXY_DIR, VENDOR_VAZN_DIR):
        sp = str(p)
        if p.is_dir() and sp not in sys.path:
            sys.path.insert(0, sp)


def load_local_config() -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if LOCAL_CONFIG_PATH.is_file():
        try:
            raw = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    if cfg.get("player_exit_behavior") not in ("mini_player", "system_pip", "stop"):
        cfg["player_exit_behavior"] = "mini_player"
    if not isinstance(cfg.get("twitch_favorites"), list):
        cfg["twitch_favorites"] = []
    raw_he = cfg.get("history_enabled")
    merged_he = dict(DEFAULT_HISTORY_ENABLED)
    if isinstance(raw_he, dict):
        for k, v in raw_he.items():
            merged_he[str(k).strip().lower()] = bool(v)
    cfg["history_enabled"] = merged_he
    if not cfg.get("twitch_stream_mode_user_set") and cfg.get("twitch_stream_mode") == "proxy_first":
        cfg["twitch_stream_mode"] = "direct_embed"
    return cfg


def save_local_config(cfg: Dict[str, Any]) -> None:
    merged = dict(DEFAULT_CONFIG)
    merged.update(cfg or {})
    LOCAL_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = LOCAL_CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, LOCAL_CONFIG_PATH)


def api_error(error_code: str, message: str, retryable: bool = True, details: Any = None) -> Dict[str, Any]:
    """Formato di errore uniforme per servizi di terzi (mai schermata vuota in UI)."""
    out: Dict[str, Any] = {
        "ok": False,
        "error_code": str(error_code),
        "message": str(message),
        "retryable": bool(retryable),
    }
    if details is not None:
        out["details"] = details
    return out