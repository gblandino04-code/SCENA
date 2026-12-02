"""Sincronizzazione cloud Zero-Config dei VOD salvati di Twixy PC (Cloudflare Workers + D1)."""

import json
import os
import threading
import time
import requests

from . import _state

DEFAULT_SYNC_URL = "https://twixy-sync.twixy-sync.workers.dev"

_SYNC_LOCK = threading.Lock()
_SYNC_INFLIGHT = False


def _tombstones_path():
    base_dir = getattr(_state.core, "APP_DIR", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, "twixy_sync_tombstones.json")


def _load_tombstones(app):
    cached = getattr(app, "_sync_tombstones", None)
    if isinstance(cached, dict):
        return cached
    path = _tombstones_path()
    data = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    data[str(k)] = float(v or 0.0)
        except Exception:
            data = {}
    app._sync_tombstones = data
    return data


def _persist_tombstones(app):
    data = _load_tombstones(app)
    cutoff = time.time() - (30 * 24 * 3600)
    cleaned = {k: v for k, v in data.items() if float(v or 0.0) >= cutoff}
    app._sync_tombstones = cleaned
    path = _tombstones_path()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cleaned, f)
        os.replace(tmp, path)
    except Exception:
        pass


def record_deleted_vod(app, *keys):
    tombs = _load_tombstones(app)
    now = time.time()
    changed = False
    for k in keys:
        ks = str(k or "").strip()
        if ks:
            tombs[ks] = now
            changed = True
    if changed:
        _persist_tombstones(app)


def clear_deleted_vod(app, *keys):
    tombs = _load_tombstones(app)
    changed = False
    for k in keys:
        ks = str(k or "").strip()
        if ks and ks in tombs:
            tombs.pop(ks, None)
            changed = True
    if changed:
        _persist_tombstones(app)


def _get_sync_endpoint(app):
    cfg = getattr(app, "config_data", None) or {}
    raw = str(cfg.get("cloud_sync_url") or DEFAULT_SYNC_URL or "").strip().rstrip("/")
    if not raw or "TUO-SOTTODOMINIO" in raw:
        return ""
    return raw


def _get_twitch_token(app):
    eng = getattr(app, "engine", None)
    tok = str(getattr(eng, "oauth_token", "") or "").strip()
    if not tok:
        cfg = getattr(app, "config_data", None) or {}
        tok = str(cfg.get("oauth_token") or "").strip()
    return tok.replace("oauth:", "").strip()


def _build_local_payload(app):
    from .saved_vods import load_saved_vods

    local_map = load_saved_vods(app)
    tombs = _load_tombstones(app)
    items = []
    for k, ent in list(local_map.items()):
        if not isinstance(ent, dict):
            continue
        it = dict(ent)
        it["key"] = str(it.get("key") or k)
        it["deleted"] = False
        it["updated_at"] = float(it.get("updated_at") or time.time())
        items.append(it)
    for tk_key, ts in list(tombs.items()):
        if tk_key not in local_map:
            items.append({
                "key": str(tk_key),
                "vod_id": "" if str(tk_key).startswith("live:") else str(tk_key),
                "deleted": True,
                "updated_at": float(ts or time.time()),
            })
    return items


def _apply_remote_items(app, remote_items):
    from .saved_vods import load_saved_vods, persist_saved_vods, refresh_saved_vods_ui, sync_save_vod_button

    if not isinstance(remote_items, list):
        return
    local_map = load_saved_vods(app)
    tombs = _load_tombstones(app)
    changed = False
    tombs_changed = False

    for rem in remote_items:
        if not isinstance(rem, dict):
            continue
        key = str(rem.get("key") or "").strip()
        if not key:
            continue
        rem_ts = float(rem.get("updated_at") or 0.0)
        rem_del = bool(rem.get("deleted", False))
        loc = local_map.get(key)
        loc_ts = float(loc.get("updated_at") or 0.0) if isinstance(loc, dict) else 0.0
        tomb_ts = float(tombs.get(key) or 0.0)

        if rem_del:
            if rem_ts >= loc_ts and key in local_map:
                local_map.pop(key, None)
                changed = True
            if rem_ts > tomb_ts:
                tombs[key] = rem_ts
                tombs_changed = True
        else:
            if tomb_ts > rem_ts:
                continue
            if loc is None or rem_ts > loc_ts + 0.01:
                clean = {k: v for k, v in rem.items() if k != "deleted"}
                clean["key"] = key
                local_map[key] = clean
                if key in tombs:
                    tombs.pop(key, None)
                    tombs_changed = True
                changed = True

    if tombs_changed:
        _persist_tombstones(app)
    if changed:
        persist_saved_vods(app, trigger_sync=False)
        try:
            refresh_saved_vods_ui(app)
            sync_save_vod_button(app)
        except Exception:
            pass


def sync_saved_vods_now(app, timeout=6.0):
    global _SYNC_INFLIGHT
    base_url = _get_sync_endpoint(app)
    token = _get_twitch_token(app)
    if not base_url or not token:
        return False
    with _SYNC_LOCK:
        if _SYNC_INFLIGHT:
            return False
        _SYNC_INFLIGHT = True
    try:
        items = _build_local_payload(app)
        r = requests.post(
            f"{base_url}/v1/vods/sync",
            headers={
                "Authorization": f"OAuth {token}",
                "Content-Type": "application/json",
            },
            json={"items": items},
            timeout=timeout,
        )
        if r.status_code != 200:
            return False
        data = r.json() or {}
        rem_items = data.get("items")
        if isinstance(rem_items, list):
            if getattr(app, "app_running", True):
                if hasattr(app, "_safe_ui"):
                    app._safe_ui(lambda ri=rem_items: _apply_remote_items(app, ri))
                else:
                    app.after(0, lambda ri=rem_items: _apply_remote_items(app, ri))
        return True
    except Exception:
        return False
    finally:
        with _SYNC_LOCK:
            _SYNC_INFLIGHT = False


def schedule_cloud_sync(app, immediate=False):
    if getattr(app, "is_gaming_mode", False) and not immediate:
        return
    if not _get_sync_endpoint(app) or not _get_twitch_token(app):
        return
    now = time.monotonic()
    last_push = float(getattr(app, "_cloud_sync_last_push_mono", 0.0) or 0.0)
    if not immediate and (now - last_push) < 12.0:
        return
    app._cloud_sync_last_push_mono = now
    threading.Thread(target=lambda: sync_saved_vods_now(app, timeout=6.0), daemon=True, name="twixy_cloud_sync").start()


def flush_cloud_sync_on_close(app):
    base_url = _get_sync_endpoint(app)
    token = _get_twitch_token(app)
    if not base_url or not token:
        return
    try:
        items = _build_local_payload(app)
        requests.post(
            f"{base_url}/v1/vods/sync",
            headers={
                "Authorization": f"OAuth {token}",
                "Content-Type": "application/json",
            },
            json={"items": items},
            timeout=2.2,
        )
    except Exception:
        pass


def start_cloud_sync_loop(app):
    if getattr(app, "_cloud_sync_loop_started", False):
        return
    app._cloud_sync_loop_started = True

    def _worker():
        time.sleep(2.5)
        while getattr(app, "app_running", True):
            if not getattr(app, "is_gaming_mode", False):
                sync_saved_vods_now(app, timeout=6.0)
            for _ in range(45):
                if not getattr(app, "app_running", True):
                    return
                time.sleep(1.0)

    threading.Thread(target=_worker, daemon=True, name="twixy_cloud_sync_loop").start()
