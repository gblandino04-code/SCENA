"""Configurazione locale (git-ignored), schema versionato v2 (Tipo A Dispositivo vs Tipo B Preferenza Utente), pin Python 3.12 e caricamento isolato di vendor/."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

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

CORE_VERSION = os.environ.get("SCENA_CORE_VERSION", "").strip() or "3.0.3"
WATCHPARTY_PROTOCOL = 1
DEFAULT_CATALOG_URL = "https://github.com/gblandino04-code/SCENA/releases/latest/download/index.json"
DEFAULT_WP_LINK_BASE_URL = "https://gblandino04-code.github.io/SCENA/join.html"

CONFIG_SCHEMA_VERSION = 2

DEFAULT_HISTORY_ENABLED: Dict[str, bool] = {
    "youtube": True,
    "twitch": True,
    "anime": True,
    "movies_tv": True,
    "sport": True,
    "manga": True,
}

DEFAULT_MANGA_ENABLED_SITES: Dict[str, bool] = {
    "comix.li": True,
    "asurascans.com": True,
    "mangaunion.com": True,
}

# Schema unificato v2:
# - scope="device"    -> Tipo A: impostazione locale del dispositivo (MAI sincronizzata nel cloud)
# - scope="user_pref" -> Tipo B: preferenza dell'utente (sincronizzata nel cloud se loggato)
# - scope="secret"    -> Credenziali/token locali (MAI esposti in chiaro e MAI sincronizzati nel cloud)
SETTINGS_SCHEMA: Dict[str, Dict[str, Any]] = {
    # --- Aspetto & Player ---
    "theme": {
        "default": "dark",
        "type": "enum",
        "choices": ("dark", "black", "light"),
        "section": "appearance",
        "scope": "user_pref",
        "platform": "all",
    },
    "player_exit_behavior": {
        "default": "mini_player",
        "type": "enum",
        "choices": ("mini_player", "system_pip", "stop"),
        "section": "appearance",
        "scope": "device",
        "platform": "all",
    },
    # --- Cronologia & Download ---
    "download_dir": {
        "default": "",
        "type": "str",
        "max_len": 300,
        "section": "history_downloads",
        "scope": "device",
        "platform": "desktop",
    },
    "history_enabled": {
        "default": DEFAULT_HISTORY_ENABLED,
        "type": "bool_map",
        "section": "history_downloads",
        "scope": "device",
        "platform": "all",
    },
    # --- Sorgenti & Dominio ---
    "streaming_community_domain": {
        "default": "streamingcommunityz.racing",
        "type": "str",
        "max_len": 160,
        "section": "sources",
        "scope": "device",
        "platform": "all",
    },
    "streaming_community_override": {
        "default": "",
        "type": "str",
        "max_len": 160,
        "section": "sources",
        "scope": "device",
        "platform": "all",
    },
    "streaming_community_domain_checked_at": {
        "default": 0,
        "type": "int",
        "min": 0,
        "section": "sources",
        "scope": "device",
        "platform": "all",
    },
    # --- WatchParty & Store ---
    "watch_party_nickname": {
        "default": "Utente",
        "type": "str",
        "max_len": 32,
        "non_empty_fallback": "Utente",
        "section": "watchparty_store",
        "scope": "user_pref",
        "platform": "all",
    },
    "watch_party_custom_broker": {
        "default": "",
        "type": "raw",
        "section": "watchparty_store",
        "scope": "device",
        "platform": "all",
    },
    "watch_party_link_base_url": {
        "default": DEFAULT_WP_LINK_BASE_URL,
        "type": "str",
        "max_len": 240,
        "section": "watchparty_store",
        "scope": "device",
        "platform": "all",
    },
    "store_catalog_url": {
        "default": "",
        "type": "str",
        "max_len": 300,
        "section": "watchparty_store",
        "scope": "device",
        "platform": "all",
    },
    "store_channel": {
        "default": "stable",
        "type": "enum",
        "choices": ("stable", "beta"),
        "section": "watchparty_store",
        "scope": "device",
        "platform": "all",
    },
    "store_seen_apps": {
        "default": [],
        "type": "str_list",
        "section": "watchparty_store",
        "scope": "device",
        "platform": "all",
    },
    # --- Notifiche Episodi ---
    "notify_enabled": {
        "default": True,
        "type": "bool",
        "section": "notifications",
        "scope": "device",
        "platform": "all",
    },
    "notify_on_app_open": {
        "default": True,
        "type": "bool",
        "section": "notifications",
        "scope": "device",
        "platform": "all",
    },
    "notify_keep_background": {
        "default": True,
        "type": "bool",
        "section": "notifications",
        "scope": "device",
        "platform": "desktop",
    },
    "notify_sound": {
        "default": True,
        "type": "bool",
        "section": "notifications",
        "scope": "device",
        "platform": "all",
    },
    "notify_group_mode": {
        "default": "grouped",
        "type": "enum",
        "choices": ("grouped", "individual"),
        "section": "notifications",
        "scope": "device",
        "platform": "all",
    },
    "notify_max_series": {
        "default": 4,
        "type": "int",
        "min": 1,
        "max": 4,
        "section": "notifications",
        "scope": "device",
        "platform": "all",
    },
    "notify_show_counts": {
        "default": True,
        "type": "bool",
        "section": "notifications",
        "scope": "device",
        "platform": "all",
    },
    "notify_types": {
        "default": "all",
        "type": "enum",
        "choices": ("all", "anime", "tv"),
        "section": "notifications",
        "scope": "device",
        "platform": "all",
    },
    "notify_selected_ids": {
        "default": [],
        "type": "str_list",
        "max_items": 4,
        "section": "notifications",
        "scope": "device",
        "platform": "all",
    },
    # --- Sezione Bookmarks (Punto 1) ---
    "bookmarks_check_interval_min": {
        "default": 15,
        "type": "int",
        "min": 5,
        "max": 1440,
        "section": "bookmarks",
        "scope": "device",
        "platform": "all",
    },
    "bookmarks_twitch_v2": {
        "default": True,
        "type": "bool",
        "section": "bookmarks",
        "scope": "device",
        "platform": "all",
    },
    "bookmarks_twitch_refresh_sec": {
        "default": 60,
        "type": "int_enum",
        "choices": (30, 60, 300, 0),
        "section": "bookmarks",
        "scope": "device",
        "platform": "all",
    },
    "bookmarks_twitch_live_on_top": {
        "default": True,
        "type": "bool",
        "section": "bookmarks",
        "scope": "user_pref",
        "platform": "all",
    },
    "bookmarks_twitch_show_stale_badge": {
        "default": True,
        "type": "bool",
        "section": "bookmarks",
        "scope": "device",
        "platform": "all",
    },
    # --- Sezione Sport (Punto 2) ---
    "sport_default_filter": {
        "default": "italy",
        "type": "enum",
        "choices": ("all", "italy"),
        "section": "sport",
        "scope": "user_pref",
        "platform": "all",
    },
    "sport_auto_refresh": {
        "default": True,
        "type": "bool",
        "section": "sport",
        "scope": "device",
        "platform": "all",
    },
    "sport_live_refresh_sec": {
        "default": 30,
        "type": "int_enum",
        "choices": (15, 30, 60),
        "section": "sport",
        "scope": "device",
        "platform": "all",
    },
    "sport_prewarm_on_startup": {
        "default": True,
        "type": "bool",
        "section": "sport",
        "scope": "device",
        "platform": "all",
    },
    # --- Sezione Trasmissione (provider Chromecast / Firestick / TV DLNA) ---
    "cast_provider_chromecast_enabled": {"default": True, "type": "bool", "section": "cast", "scope": "device", "platform": "all"},
    "cast_provider_firestick_enabled": {"default": True, "type": "bool", "section": "cast", "scope": "device", "platform": "all"},
    "cast_provider_dlna_enabled": {"default": True, "type": "bool", "section": "cast", "scope": "device", "platform": "all"},
    "cast_quick_providers": {"default": ["chromecast", "firestick", "dlna"], "type": "str_list", "max_items": 3, "section": "cast", "scope": "device", "platform": "all"},
    "cast_default_provider": {"default": "last", "type": "enum", "choices": ("last", "chromecast", "firestick", "dlna"), "section": "cast", "scope": "device", "platform": "all"},
    "cast_last_provider": {"default": "", "type": "str", "max_len": 20, "section": "cast", "scope": "device", "platform": "all"},
    "cast_network_iface": {"default": "auto", "type": "enum", "choices": ("auto", "wifi", "hotspot"), "section": "cast", "scope": "device", "platform": "android"},
    "cast_dlna_port": {"default": 0, "type": "int", "min": 0, "max": 65535, "section": "cast", "scope": "device", "platform": "all"},
    "cast_dlna_flow_mode": {"default": "auto", "type": "enum", "choices": ("auto", "direct", "proxy", "ts"), "section": "cast", "scope": "device", "platform": "all"},
    "cast_dlna_start_timeout_sec": {"default": 8, "type": "int", "min": 3, "max": 30, "section": "cast", "scope": "device", "platform": "all"},
    "cast_search_timeout_sec": {"default": 3, "type": "int", "min": 2, "max": 10, "section": "cast", "scope": "device", "platform": "all"},
    "cast_dlna_unicast_search": {"default": True, "type": "bool", "section": "cast", "scope": "device", "platform": "all"},
    # --- Sezione Twitch / MPV (Punti 3 e 4c — tutti Tipo A / secret) ---
    "twitch_oauth_token": {"default": "", "type": "str", "section": "twitch_internal", "scope": "secret", "platform": "all"},
    "twitch_refresh_token": {"default": "", "type": "str", "section": "twitch_internal", "scope": "secret", "platform": "all"},
    "twitch_client_id": {"default": "", "type": "str", "section": "twitch_internal", "scope": "secret", "platform": "all"},
    "twitch_username": {"default": "", "type": "str", "section": "twitch_internal", "scope": "device", "platform": "all"},
    "twitch_display_name": {"default": "", "type": "str", "section": "twitch_internal", "scope": "device", "platform": "all"},
    "twitch_user_id": {"default": "", "type": "str", "section": "twitch_internal", "scope": "device", "platform": "all"},
    "twitch_avatar_url": {"default": "", "type": "str", "section": "twitch_internal", "scope": "device", "platform": "all"},
    "twitch_favorites": {"default": [], "type": "str_list", "section": "twitch_internal", "scope": "device", "platform": "all"},
    "twitch_stream_mode": {"default": "direct_embed", "type": "str", "section": "twitch_internal", "scope": "device", "platform": "all"},
    "twitch_stream_mode_user_set": {"default": False, "type": "bool", "section": "twitch_internal", "scope": "device", "platform": "all"},
    "twitch_video_fit": {
        "default": "fit",
        "type": "enum",
        "choices": ("fit", "fill"),
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_playback_profile": {
        "default": "stable_anti_ad",
        "type": "enum",
        "choices": ("low_latency", "stable_anti_ad"),
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_auto_speed_catchup": {
        "default": True,
        "type": "bool",
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_max_catchup_speed": {
        "default": 1.08,
        "type": "float",
        "min": 1.02,
        "max": 1.25,
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_default_quality": {
        "default": "",
        "type": "enum",
        "choices": ("", "source", "1080p", "720p", "480p"),
        "section": "twitch",
        "scope": "device",
        "platform": "all",
    },
    "twitch_ad_stripper_enabled": {
        "default": True,
        "type": "bool",
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_show_adblock_logs": {
        "default": False,
        "type": "bool",
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_mpv_cache_secs": {
        "default": 12,
        "type": "int",
        "min": 2,
        "max": 60,
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_mpv_demuxer_max_mb": {
        "default": 48,
        "type": "int",
        "min": 8,
        "max": 256,
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_overlay_controls_mode": {
        "default": True,
        "type": "bool",
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_controls_hide_delay_ms": {
        "default": 2500,
        "type": "int_enum",
        "choices": (1000, 2500, 5000, 0),
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_hide_cursor_on_idle": {
        "default": True,
        "type": "bool",
        "section": "twitch",
        "scope": "device",
        "platform": "desktop",
    },
    "twitch_chat_show_timestamps": {"default": False, "type": "bool", "section": "twitch", "scope": "device", "platform": "all"},
    "twitch_chat_show_badges": {"default": True, "type": "bool", "section": "twitch", "scope": "device", "platform": "all"},
    "twitch_chat_enable_third_party_emotes": {"default": True, "type": "bool", "section": "twitch", "scope": "device", "platform": "all"},
    "twitch_chat_font_size": {"default": 13, "type": "int", "min": 10, "max": 22, "section": "twitch", "scope": "device", "platform": "all"},
    # --- Sezione YouTube Android (Punto 5 — tutti Tipo A) ---
    "youtube_android_auth_method": {
        "default": "device_flow",
        "type": "enum",
        "choices": ("device_flow", "cookie_manual"),
        "section": "youtube",
        "scope": "device",
        "platform": "android",
    },
    "youtube_diagnostic_logs_enabled": {
        "default": False,
        "type": "bool",
        "section": "youtube",
        "scope": "device",
        "platform": "android",
    },
    # --- Sezione Account & Sync (Fase 2) ---
    "supabase_url": {
        "default": "",
        "type": "str",
        "max_len": 240,
        "section": "account_sync",
        "scope": "device",
        "platform": "all",
    },
    "supabase_anon_key": {
        "default": "",
        "type": "str",
        "max_len": 600,
        "section": "account_sync",
        "scope": "device",
        "platform": "all",
    },
    "sync_auto_enabled": {
        "default": True,
        "type": "bool",
        "section": "account_sync",
        "scope": "device",
        "platform": "all",
    },
    "sync_manga_progress": {
        "default": True,
        "type": "bool",
        "section": "account_sync",
        "scope": "user_pref",
        "platform": "all",
    },
    "sync_watch_history": {
        "default": False,
        "type": "bool",
        "section": "account_sync",
        "scope": "user_pref",
        "platform": "all",
    },
    "sync_wifi_only": {
        "default": False,
        "type": "bool",
        "section": "account_sync",
        "scope": "device",
        "platform": "android",
    },
    "sync_poll_interval_sec": {
        "default": 120,
        "type": "int",
        "min": 30,
        "max": 3600,
        "section": "account_sync",
        "scope": "device",
        "platform": "all",
    },
    # --- Sezione Manga (pre-registrata per Fase 3) ---
    "manga_enabled_sites": {
        "default": DEFAULT_MANGA_ENABLED_SITES,
        "type": "bool_map",
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_custom_sites": {
        "default": [],
        "type": "raw_list",
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_read_scroll_ratio": {
        "default": 0.85,
        "type": "float",
        "min": 0.5,
        "max": 1.0,
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_read_dwell_sec": {
        "default": 25,
        "type": "int",
        "min": 5,
        "max": 120,
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_history_delay_sec": {
        "default": 8,
        "type": "int",
        "min": 0,
        "max": 60,
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_auto_track_saved": {
        "default": True,
        "type": "bool",
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_adblock_enabled": {
        "default": True,
        "type": "bool",
        "section": "manga",
        "scope": "device",
        "platform": "all",
    },
    "manga_metadata_providers": {
        "default": ["anilist", "mangaupdates", "mangadex"],
        "type": "str_list",
        "max_items": 5,
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_notify_new_chapters": {
        "default": True,
        "type": "bool",
        "section": "manga",
        "scope": "device",
        "platform": "all",
    },
    "manga_default_check_mode": {
        "default": "auto",
        "type": "enum",
        "choices": ("auto", "it", "en", "all"),
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_check_on_startup": {
        "default": True,
        "type": "bool",
        "section": "manga",
        "scope": "device",
        "platform": "all",
    },
    "manga_count_decimal_chapters": {
        "default": True,
        "type": "bool",
        "section": "manga",
        "scope": "user_pref",
        "platform": "all",
    },
    "manga_notify_interval_min": {
        "default": 60,
        "type": "int",
        "min": 15,
        "max": 1440,
        "section": "manga",
        "scope": "device",
        "platform": "all",
    },
}


def _build_default_config() -> Dict[str, Any]:
    out: Dict[str, Any] = {"config_schema_version": CONFIG_SCHEMA_VERSION}
    for key, spec in SETTINGS_SCHEMA.items():
        out[key] = copy.deepcopy(spec["default"])
    return out


DEFAULT_CONFIG: Dict[str, Any] = _build_default_config()


def coerce_setting_value(key: str, val: Any, current: Any = None) -> Any:
    """Valida e normalizza il valore di una chiave secondo SETTINGS_SCHEMA."""
    spec = SETTINGS_SCHEMA.get(key)
    if spec is None:
        return val
    stype = spec["type"]
    default = copy.deepcopy(spec["default"])

    if stype == "bool":
        return bool(val)
    if stype == "int":
        try:
            iv = int(val)
        except Exception:
            iv = int(default)
        if "min" in spec:
            iv = max(int(spec["min"]), iv)
        if "max" in spec:
            iv = min(int(spec["max"]), iv)
        return iv
    if stype == "float":
        try:
            fv = float(val)
        except Exception:
            fv = float(default)
        if "min" in spec:
            fv = max(float(spec["min"]), fv)
        if "max" in spec:
            fv = min(float(spec["max"]), fv)
        return round(fv, 4)
    if stype == "str":
        sv = str(val or "").strip()
        if "max_len" in spec:
            sv = sv[: int(spec["max_len"])]
        if not sv and "non_empty_fallback" in spec:
            sv = str(spec["non_empty_fallback"])
        return sv
    if stype == "enum":
        sv = str(val if val is not None else "").strip()
        # Compatibilità legacy per twitch_default_quality (es. "1080p60" -> "1080p")
        if key == "twitch_default_quality":
            low = sv.lower()
            if low in ("auto", ""):
                return ""
            if low in ("source", "chunked", "best"):
                return "source"
            for q in ("1080p", "720p", "480p"):
                if low.startswith(q):
                    return q
        return sv if sv in spec["choices"] else default
    if stype == "int_enum":
        try:
            iv = int(val)
        except Exception:
            return default
        return iv if iv in spec["choices"] else default
    if stype == "bool_map":
        base = dict(current) if isinstance(current, dict) else dict(default)
        if isinstance(val, dict):
            for k, v in val.items():
                ck = str(k).strip().lower()
                if ck:
                    base[ck] = bool(v)
        return base
    if stype == "str_list":
        if not isinstance(val, list):
            return default
        items = list(dict.fromkeys(str(x).strip() for x in val if str(x).strip()))
        if "max_items" in spec:
            items = items[: int(spec["max_items"])]
        return items
    if stype == "raw_list":
        return list(val) if isinstance(val, list) else default
    return val


def migrate_and_validate_config(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Migra senza perdite una config esistente (v1 -> v2) applicando default e validazioni."""
    cfg = _build_default_config()
    if isinstance(raw, dict):
        # Preserva anche eventuali chiavi legacy/esterne non presenti in SETTINGS_SCHEMA
        for k, v in raw.items():
            if k == "config_schema_version":
                continue
            if k in SETTINGS_SCHEMA:
                cfg[k] = coerce_setting_value(k, v, current=cfg.get(k))
            else:
                cfg[k] = v
    cfg["config_schema_version"] = CONFIG_SCHEMA_VERSION
    if not cfg.get("twitch_stream_mode_user_set") and cfg.get("twitch_stream_mode") == "proxy_first":
        cfg["twitch_stream_mode"] = "direct_embed"
    return cfg


def apply_settings_patch(cfg: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Applica un patch parziale alle impostazioni pubbliche (mai chiavi scope='secret')."""
    if not isinstance(patch, dict):
        return cfg
    for key, val in patch.items():
        spec = SETTINGS_SCHEMA.get(key)
        if spec is None or spec.get("scope") == "secret":
            continue
        if key == "watch_party_custom_broker":
            continue  # Gestito separatamente per preservare password esistente
        cfg[key] = coerce_setting_value(key, val, current=cfg.get(key))
    cfg["config_schema_version"] = CONFIG_SCHEMA_VERSION
    return cfg


def reset_settings_section(cfg: Dict[str, Any], section: str) -> List[str]:
    """Ripristina ai valori predefiniti solo le impostazioni pubbliche della sezione indicata."""
    sec = str(section or "").strip().lower()
    reset_keys: List[str] = []
    if not sec:
        return reset_keys
    for key, spec in SETTINGS_SCHEMA.items():
        if spec.get("section") == sec and spec.get("scope") != "secret":
            cfg[key] = copy.deepcopy(spec["default"])
            reset_keys.append(key)
    cfg["config_schema_version"] = CONFIG_SCHEMA_VERSION
    return reset_keys


def extract_syncable_user_preferences(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae ESCLUSIVAMENTE le preferenze utente (Tipo B / scope='user_pref') per il sync cloud.
    Esclude tassativamente token, cookie, credenziali, percorsi locali e impostazioni dispositivo (Tipo A)."""
    out: Dict[str, Any] = {}
    for key, spec in SETTINGS_SCHEMA.items():
        if spec.get("scope") == "user_pref":
            out[key] = copy.deepcopy(cfg.get(key, spec["default"]))
    # Migrazione automatica: rimuove siti legacy mangatime.org/.net dismessi
    _drop_legacy_mangatime = ("mangatime.org", "www.mangatime.org", "mangatime.net", "www.mangatime.net")
    if isinstance(out.get("manga_enabled_sites"), dict):
        for _dk in _drop_legacy_mangatime:
            out["manga_enabled_sites"].pop(_dk, None)
    if isinstance(out.get("manga_custom_sites"), list):
        out["manga_custom_sites"] = [
            _cs for _cs in out["manga_custom_sites"]
            if not (isinstance(_cs, dict) and any(_dk in str(_cs.get("domain") or _cs.get("url") or "").lower() for _dk in ("mangatime.org", "mangatime.net")))
        ]
    return out


def get_public_settings_schema() -> Dict[str, Dict[str, Any]]:
    """Metadati pubblici dello schema impostazioni (default, sezione, scope A/B, piattaforma)."""
    meta: Dict[str, Dict[str, Any]] = {}
    for key, spec in SETTINGS_SCHEMA.items():
        if spec.get("scope") == "secret" or str(spec.get("section", "")).endswith("_internal"):
            continue
        meta[key] = {
            "default": copy.deepcopy(spec["default"]),
            "section": spec["section"],
            "scope": spec["scope"],  # "device" (Tipo A) | "user_pref" (Tipo B)
            "tipo": "B" if spec["scope"] == "user_pref" else "A",
            "platform": spec.get("platform", "all"),
        }
    return meta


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
    raw: Optional[Dict[str, Any]] = None
    if LOCAL_CONFIG_PATH.is_file():
        try:
            loaded = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            raw = None
    return migrate_and_validate_config(raw)


def save_local_config(cfg: Dict[str, Any]) -> None:
    merged = migrate_and_validate_config(cfg or {})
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
