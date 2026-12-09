"""Gestore Cronologia Visualizzazioni SCENA (Twitch Live/VOD, Anime per episodio, Film & Serie TV per episodio, Sport).

Persistenza atomica locale in DATA_DIR/watch_history.json con controllo per singola app
tramite `history_enabled` in config.local.json.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import DATA_DIR, DEFAULT_HISTORY_ENABLED, load_local_config

HISTORY_PATH = DATA_DIR / "watch_history.json"
MAX_ITEMS_PER_SOURCE = 400


def _clean_str(val: Any, max_len: int = 240) -> str:
    return str(val or "").strip()[:max_len]


def _clean_opt_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        iv = int(val)
        return iv if iv >= 0 else None
    except (TypeError, ValueError):
        return None


def build_history_entry_id(data: Dict[str, Any]) -> str:
    source = _clean_str(data.get("source"), 32).lower()
    media_id = _clean_str(data.get("media_id"), 160)
    vod_id = _clean_str(data.get("vod_id"), 64)
    slug = _clean_str(data.get("slug"), 160)
    media_type = _clean_str(data.get("media_type"), 16).lower()
    season_num = _clean_opt_int(data.get("season_number"))
    ep_num = _clean_opt_int(data.get("episode_number"))
    ep_id = _clean_opt_int(data.get("episode_id"))

    if source == "twitch":
        if vod_id:
            return f"twitch:vod:{vod_id}"
        return f"twitch:live:{media_id.lower()}"

    if source == "anime":
        base = slug or media_id.split(":", 1)[0]
        if ep_num is not None:
            return f"anime:{base}:ep:{ep_num}"
        return f"anime:{media_id}"

    if source == "movies_tv":
        if media_type == "tv" or ep_id is not None or ep_num is not None:
            s_part = season_num if season_num is not None else 1
            if ep_num is not None:
                return f"movies_tv:tv:{media_id}:s{s_part}:e{ep_num}"
            if ep_id is not None:
                return f"movies_tv:tv:{media_id}:ep{ep_id}"
        return f"movies_tv:movie:{media_id}"

    if source == "manga":
        return f"manga:{media_id}"

    return f"{source}:{media_id}"


class WatchHistoryManager:
    """Archivio cronologia per-app persistente su disco, con toggle per singola app."""

    def __init__(self, history_path: Optional[Path] = None) -> None:
        self._path = history_path or HISTORY_PATH
        self._lock = threading.RLock()
        self._items: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for it in raw.get("items") or []:
                    if isinstance(it, dict) and it.get("id") and it.get("source"):
                        self._items[str(it["id"])] = it
        except Exception:
            pass

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"items": list(self._items.values())}
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        for attempt in range(4):
            try:
                os.replace(tmp, self._path)
                return
            except PermissionError:
                if attempt == 3:
                    self._path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                    tmp.unlink(missing_ok=True)
                    return
                time.sleep(0.05)

    @staticmethod
    def get_enabled_map() -> Dict[str, bool]:
        cfg = load_local_config()
        raw = cfg.get("history_enabled")
        merged = dict(DEFAULT_HISTORY_ENABLED)
        if isinstance(raw, dict):
            for k, v in raw.items():
                merged[str(k).strip().lower()] = bool(v)
        return merged

    def is_enabled(self, source: str) -> bool:
        src = str(source or "").strip().lower()
        return bool(self.get_enabled_map().get(src, True))

    def _counts_locked(self) -> Dict[str, int]:
        counts: Dict[str, int] = {k: 0 for k in DEFAULT_HISTORY_ENABLED}
        for it in self._items.values():
            src = str(it.get("source") or "").strip().lower()
            if src:
                counts[src] = counts.get(src, 0) + 1
        counts["total"] = len(self._items)
        return counts

    def _sizes_bytes_locked(self) -> Dict[str, int]:
        grouped: Dict[str, List[Dict[str, Any]]] = {k: [] for k in DEFAULT_HISTORY_ENABLED}
        for it in self._items.values():
            src = str(it.get("source") or "").strip().lower()
            if src:
                grouped.setdefault(src, []).append(it)
        sizes: Dict[str, int] = {}
        total_b = 0
        for src, lst in grouped.items():
            b = len(json.dumps(lst, ensure_ascii=False).encode("utf-8")) if lst else 0
            sizes[src] = b
            total_b += b
        sizes["total"] = total_b
        return sizes

    def list_items(self, source: str = "", limit: int = 250) -> Dict[str, Any]:
        src_filter = str(source or "").strip().lower()
        cap = max(1, min(1000, int(limit or 250)))
        with self._lock:
            vals = list(self._items.values())
            if src_filter:
                vals = [x for x in vals if str(x.get("source") or "").lower() == src_filter]
            vals.sort(key=lambda x: -int(x.get("watched_at") or 0))
            return {
                "ok": True,
                "items": [dict(x) for x in vals[:cap]],
                "counts": self._counts_locked(),
                "sizes_bytes": self._sizes_bytes_locked(),
                "history_enabled": self.get_enabled_map(),
            }

    def record(self, data: Dict[str, Any]) -> Dict[str, Any]:
        source = _clean_str(data.get("source"), 32).lower()
        media_id = _clean_str(data.get("media_id"), 160)
        if not source or not media_id:
            raise ValueError("Campi source e media_id obbligatori per la cronologia.")

        if not self.is_enabled(source):
            return {"ok": True, "recorded": False, "disabled": True}

        entry_id = _clean_str(data.get("id"), 200) or build_history_entry_id(data)
        now = int(time.time())
        vod_id = _clean_str(data.get("vod_id"), 64)
        media_type = _clean_str(data.get("media_type"), 16).lower()
        season_num = _clean_opt_int(data.get("season_number"))
        ep_id = _clean_opt_int(data.get("episode_id"))
        ep_num = _clean_opt_int(data.get("episode_number"))

        kind = _clean_str(data.get("kind"), 24).lower()
        if not kind:
            if source == "twitch":
                kind = "vod" if vod_id else "live"
            elif source == "anime":
                kind = "episode"
            elif source == "movies_tv":
                kind = "episode" if (media_type == "tv" or ep_id is not None or ep_num is not None) else "movie"
            else:
                kind = "video"

        with self._lock:
            prev = self._items.get(entry_id) or {}
            prog_in = _clean_opt_int(data.get("progress_sec"))
            dur_in = _clean_opt_int(data.get("duration_sec"))
            prev_prog = int(prev.get("progress_sec") or 0)
            prev_dur = int(prev.get("duration_sec") or 0)
            # Non azzerare progress_sec con 0 al primo mount se esiste già un progresso precedente
            if prog_in is None:
                progress_sec = prev_prog
            elif prog_in == 0 and prev_prog > 0 and not data.get("force_progress"):
                progress_sec = prev_prog
            else:
                progress_sec = prog_in
            duration_sec = dur_in if (dur_in is not None and dur_in > 0) else prev_dur

            extra_prev = prev.get("extra") if isinstance(prev.get("extra"), dict) else {}
            extra_in = data.get("extra") if isinstance(data.get("extra"), dict) else {}
            merged_extra = {**extra_prev, **extra_in}

            entry: Dict[str, Any] = {
                "id": entry_id,
                "source": source,
                "kind": kind,
                "media_id": media_id,
                "title": _clean_str(data.get("title"), 220) or str(prev.get("title") or media_id),
                "subtitle": _clean_str(data.get("subtitle"), 220) or str(prev.get("subtitle") or ""),
                "cover_url": _clean_str(data.get("cover_url"), 600) or str(prev.get("cover_url") or ""),
                "slug": _clean_str(data.get("slug"), 160) or str(prev.get("slug") or ""),
                "media_type": media_type or str(prev.get("media_type") or ""),
                "season_number": season_num if season_num is not None else prev.get("season_number"),
                "episode_id": ep_id if ep_id is not None else prev.get("episode_id"),
                "episode_number": ep_num if ep_num is not None else prev.get("episode_number"),
                "lang": _clean_str(data.get("lang"), 24) or str(prev.get("lang") or ""),
                "vod_id": vod_id or str(prev.get("vod_id") or ""),
                "channel": _clean_str(data.get("channel"), 80) or str(prev.get("channel") or (media_id if source == "twitch" else "")),
                "progress_sec": progress_sec,
                "duration_sec": duration_sec,
                "watched_at": now,
                "extra": merged_extra,
            }
            self._items[entry_id] = entry

            # Mantieni al massimo MAX_ITEMS_PER_SOURCE elementi per singola sorgente
            same_src = [
                (k, int(v.get("watched_at") or 0))
                for k, v in self._items.items()
                if str(v.get("source") or "").lower() == source
            ]
            if len(same_src) > MAX_ITEMS_PER_SOURCE:
                same_src.sort(key=lambda kv: kv[1], reverse=True)
                for old_k, _ in same_src[MAX_ITEMS_PER_SOURCE:]:
                    self._items.pop(old_k, None)

            self._save()
            return {"ok": True, "recorded": True, "item": dict(entry)}

    def remove(self, entry_id: str) -> Dict[str, Any]:
        eid = str(entry_id or "").strip()
        with self._lock:
            removed = self._items.pop(eid, None) is not None
            if removed:
                self._save()
            return {
                "ok": True,
                "removed": removed,
                "counts": self._counts_locked(),
            }

    def clear(self, source: str = "") -> Dict[str, Any]:
        src = str(source or "").strip().lower()
        with self._lock:
            if not src:
                cleared = len(self._items)
                self._items.clear()
            else:
                to_del = [k for k, v in self._items.items() if str(v.get("source") or "").lower() == src]
                cleared = len(to_del)
                for k in to_del:
                    self._items.pop(k, None)
            if cleared > 0:
                self._save()
            return {
                "ok": True,
                "cleared": cleared,
                "source": src or "all",
                "counts": self._counts_locked(),
            }
