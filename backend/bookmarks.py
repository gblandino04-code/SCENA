"""Gestione Bookmark SCENA + verifica automatica nuove uscite ogni 15 minuti."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import DATA_DIR, load_local_config

BOOKMARKS_PATH = DATA_DIR / "bookmarks.json"


class BookmarkManager:
    """Persistenza locale dei segnalibri e controllo periodico nuovi episodi / film in uscita."""

    def __init__(
        self,
        sc_client: Any,
        au_client: Any,
        on_update: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._sc_ref = sc_client
        self._au_ref = au_client
        self._on_update = on_update
        self._lock = threading.RLock()
        self._items: Dict[str, Dict[str, Any]] = {}
        self._last_check_ts: int = 0
        self._checking: bool = False
        self._stop_ev = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._load()

    @property
    def _sc(self) -> Any:
        return self._sc_ref() if callable(self._sc_ref) else self._sc_ref

    @property
    def _au(self) -> Any:
        return self._au_ref() if callable(self._au_ref) else self._au_ref

    def _load(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not BOOKMARKS_PATH.is_file():
            return
        try:
            raw = json.loads(BOOKMARKS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._last_check_ts = int(raw.get("last_check_ts") or 0)
                for it in raw.get("items") or []:
                    if isinstance(it, dict) and it.get("id"):
                        self._items[str(it["id"])] = it
        except Exception:
            pass

    def _save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "last_check_ts": self._last_check_ts,
            "items": list(self._items.values()),
        }
        tmp = BOOKMARKS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        for attempt in range(4):
            try:
                os.replace(tmp, BOOKMARKS_PATH)
                return
            except PermissionError:
                if attempt == 3:
                    BOOKMARKS_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                    try:
                        tmp.unlink(missing_ok=True)
                    except Exception:
                        pass
                    return
                time.sleep(0.06)

    def start_background_checker(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()

    def _loop(self) -> None:
        # Attesa breve all'avvio per non rallentare lo startup, poi ogni N minuti (default 15)
        if self._stop_ev.wait(timeout=30.0):
            return
        while not self._stop_ev.is_set():
            try:
                if self._items:
                    self.check_releases()
            except Exception:
                pass
            cfg = load_local_config()
            interval_min = max(5, int(cfg.get("bookmarks_check_interval_min") or 15))
            if self._stop_ev.wait(timeout=interval_min * 60.0):
                break

    @staticmethod
    def _ensure_episode_fields(item: Dict[str, Any]) -> Dict[str, Any]:
        """Garantisce watched_episodes e unseen_episodes coerenti anche su bookmark legacy."""
        known = max(0, int(item.get("known_episodes") or 0))
        if "watched_episodes" in item and item["watched_episodes"] is not None:
            watched = max(0, int(item.get("watched_episodes") or 0))
        else:
            if item.get("has_new_release") and known > 0:
                m = re.search(r"\+(\d+)", str(item.get("release_badge") or ""))
                diff = int(m.group(1)) if m else 1
                watched = max(0, known - diff)
            else:
                watched = known
        if known > 0 and watched > known:
            watched = known
        unseen = max(0, known - watched)
        item["known_episodes"] = known
        item["watched_episodes"] = watched
        item["unseen_episodes"] = unseen
        return item

    def list_all(self) -> Dict[str, Any]:
        with self._lock:
            items = [
                self._ensure_episode_fields(dict(x))
                for x in sorted(
                    self._items.values(),
                    key=lambda x: (
                        not bool(x.get("has_new_release")),
                        -int(x.get("updated_at") or x.get("created_at") or 0),
                    ),
                )
            ]
            new_count = sum(1 for x in items if x.get("has_new_release"))
            return {
                "ok": True,
                "items": items,
                "new_releases_count": new_count,
                "last_check_ts": self._last_check_ts,
                "checking": self._checking,
            }

    def upsert(self, data: Dict[str, Any]) -> Dict[str, Any]:
        source = str(data.get("source") or "").strip().lower()
        media_id = str(data.get("media_id") or "").strip()
        if not source or not media_id:
            raise ValueError("Campi source e media_id obbligatori per salvare un bookmark.")

        bm_id = str(data.get("id") or f"{source}:{media_id}")
        now = int(time.time())
        with self._lock:
            prev = self._items.get(bm_id) or {}
            category = str(data.get("category") or prev.get("category") or self._infer_category(source, data))
            known_ep_val = int(data.get("known_episodes") if data.get("known_episodes") is not None else prev.get("known_episodes", 0))
            is_episodic = category in ("tv", "anime") or source == "anime" or (source == "movies_tv" and known_ep_val > 0)
            if "watched_episodes" in data and data.get("watched_episodes") is not None:
                watched_ep_val = max(0, int(data.get("watched_episodes") or 0))
            elif "watched_episodes" in prev and prev.get("watched_episodes") is not None:
                watched_ep_val = max(0, int(prev.get("watched_episodes") or 0))
            elif is_episodic:
                # Nuovi bookmark Serie TV / Anime partono sempre da 0 episodi visti
                watched_ep_val = 0
            else:
                watched_ep_val = known_ep_val

            item: Dict[str, Any] = {
                "id": bm_id,
                "source": source,
                "media_id": media_id,
                "slug": str(data.get("slug") or prev.get("slug") or ""),
                "title": str(data.get("title") or prev.get("title") or "Contenuto salvato"),
                "category": category,
                "aspect": str(data.get("aspect") or prev.get("aspect") or ("2:3" if source in ("anime", "movies_tv") else "16:9")),
                "cover_url": str(data.get("cover_url") or prev.get("cover_url") or ""),
                "progress_label": str(data.get("progress_label") if data.get("progress_label") is not None else prev.get("progress_label", "")),
                "progress_sec": int(data.get("progress_sec") if data.get("progress_sec") is not None else prev.get("progress_sec", 0)),
                "duration_sec": int(data.get("duration_sec") if data.get("duration_sec") is not None else prev.get("duration_sec", 0)),
                "known_episodes": known_ep_val,
                "watched_episodes": watched_ep_val,
                "known_seasons": int(data.get("known_seasons") if data.get("known_seasons") is not None else prev.get("known_seasons", 0)),
                "track_releases": bool(
                    data.get("track_releases")
                    if "track_releases" in data
                    else prev.get("track_releases", category in ("tv", "upcoming_movie", "anime"))
                ),
                "is_upcoming": bool(data.get("is_upcoming") if "is_upcoming" in data else prev.get("is_upcoming", category == "upcoming_movie")),
                "has_new_release": bool(data.get("has_new_release") if "has_new_release" in data else prev.get("has_new_release", False)),
                "release_badge": str(data.get("release_badge") if "release_badge" in data else prev.get("release_badge", "")),
                "extra": dict(data.get("extra") or prev.get("extra") or {}),
                "created_at": int(prev.get("created_at") or now),
                "updated_at": now,
            }
            self._ensure_episode_fields(item)
            self._items[bm_id] = item
            self._save()
        return {"ok": True, "item": item}

    @staticmethod
    def _infer_category(source: str, data: Dict[str, Any]) -> str:
        if source == "anime":
            return "anime"
        if source == "movies_tv":
            if data.get("is_upcoming"):
                return "upcoming_movie"
            t = str((data.get("extra") or {}).get("type") or data.get("media_type") or "").lower()
            if t == "tv":
                return "tv"
            return "saved"
        return "saved"

    def remove(self, bm_id: str) -> Dict[str, Any]:
        target = str(bm_id or "").strip()
        with self._lock:
            removed = self._items.pop(target, None)
            if removed is None and target:
                # Fallback resiliente: controlla corrispondenza case-insensitive o per media_id/slug
                t_low = target.lower()
                match_key = None
                for k, v in self._items.items():
                    if k.lower() == t_low or str(v.get("id") or "").lower() == t_low:
                        match_key = k
                        break
                    src = str(v.get("source") or "").lower()
                    mid = str(v.get("media_id") or "").lower()
                    if src and mid and f"{src}:{mid}" == t_low:
                        match_key = k
                        break
                if match_key is not None:
                    removed = self._items.pop(match_key, None)
            if removed is not None:
                self._save()
        res = self.list_all()
        res["removed"] = removed is not None
        res["id"] = target
        return res

    def mark_seen(self, bm_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._items.get(str(bm_id))
            if item:
                self._ensure_episode_fields(item)
                item["watched_episodes"] = int(item.get("known_episodes") or 0)
                item["unseen_episodes"] = 0
                item["has_new_release"] = False
                item["release_badge"] = ""
                item["updated_at"] = int(time.time())
                self._save()
        return self.list_all()

    def update_watched(
        self,
        bm_id: str,
        delta: int = 1,
        mark_all: bool = False,
        reset: bool = False,
    ) -> Dict[str, Any]:
        """Aggiorna gli episodi visti (+1 / -1 / tutti visti / inizio=0) ricalcolando lo stato nuovi episodi."""
        target = str(bm_id or "").strip()
        with self._lock:
            item = self._items.get(target)
            if item is not None:
                self._ensure_episode_fields(item)
                known = int(item.get("known_episodes") or 0)
                cur_watched = int(item.get("watched_episodes") or 0)
                if reset:
                    new_watched = 0
                elif mark_all:
                    new_watched = known
                else:
                    new_watched = max(0, cur_watched + int(delta or 0))
                    if known > 0:
                        new_watched = min(known, new_watched)
                unseen = max(0, known - new_watched)
                item["watched_episodes"] = new_watched
                item["unseen_episodes"] = unseen
                if unseen == 0:
                    item["has_new_release"] = False
                    item["release_badge"] = ""
                else:
                    item["has_new_release"] = True
                    item["release_badge"] = "+1 nuovo ep." if unseen == 1 else f"+{unseen} nuovi ep."
                item["updated_at"] = int(time.time())
                self._save()
        return self.list_all()

    def check_releases(self) -> Dict[str, Any]:
        with self._lock:
            if self._checking:
                return self.list_all()
            self._checking = True
            snapshot = list(self._items.values())

        new_found = 0
        try:
            for item in snapshot:
                bm_id = item["id"]
                source = item.get("source")
                if not item.get("track_releases", item.get("category") in ("tv", "upcoming_movie", "anime")):
                    # Se known_episodes è ancora 0 su anime/serie, aggiorna comunque il conteggio episodi usciti
                    if not (source in ("anime", "movies_tv") and int(item.get("known_episodes") or 0) == 0):
                        continue
                try:
                    if source == "anime" and item.get("slug"):
                        if self._au is None:
                            continue
                        res = self._au.get_episodes(item["slug"])
                        eps_list = res.get("episodes") or []
                        ep_count = len(eps_list)
                        latest_num = max((int(e.get("number") or 0) for e in eps_list), default=ep_count)
                        known = int(item.get("known_episodes") or 0)
                        if known == 0 and ep_count > 0:
                            with self._lock:
                                if bm_id in self._items:
                                    cur = self._items[bm_id]
                                    cur["known_episodes"] = ep_count
                                    if item.get("is_upcoming"):
                                        new_found += 1
                                        cur["is_upcoming"] = False
                                        cur["watched_episodes"] = 0
                                        cur["unseen_episodes"] = ep_count
                                        cur["has_new_release"] = True
                                        cur["release_badge"] = f"+{ep_count} nuovo ep." if ep_count == 1 else f"+{ep_count} nuovi ep."
                                        cur["updated_at"] = int(time.time())
                                    elif "watched_episodes" not in cur or cur["watched_episodes"] is None:
                                        cur["watched_episodes"] = 0
                                        cur["unseen_episodes"] = ep_count
                        elif ep_count > known:
                            new_found += 1
                            with self._lock:
                                if bm_id in self._items:
                                    cur = self._items[bm_id]
                                    self._ensure_episode_fields(cur)
                                    prev_watched = int(cur.get("watched_episodes") or known)
                                    cur["known_episodes"] = ep_count
                                    cur["watched_episodes"] = prev_watched
                                    unseen = max(1, ep_count - prev_watched)
                                    cur["unseen_episodes"] = unseen
                                    cur["has_new_release"] = True
                                    cur["release_badge"] = "+1 nuovo ep." if unseen == 1 else f"+{unseen} nuovi ep."
                                    ex = dict(cur.get("extra") or {})
                                    ex["episodeNumber"] = latest_num
                                    cur["extra"] = ex
                                    cur["updated_at"] = int(time.time())
                    elif source == "movies_tv" and item.get("slug"):
                        if self._sc is None:
                            continue
                        tid = int(str(item["media_id"]).split(":")[0])
                        detail = self._sc.get_title_detail(tid, item["slug"])
                        title_obj = detail.get("title") or {}
                        if title_obj.get("type") == "tv":
                            seasons = title_obj.get("seasons") or []
                            total_eps = sum(int(s.get("episodes_count") or 0) for s in seasons)
                            known_eps = int(item.get("known_episodes") or 0)
                            known_seasons = int(item.get("known_seasons") or 0)
                            if (item.get("is_upcoming") or item.get("category") == "upcoming_movie") and total_eps > 0:
                                new_found += 1
                                with self._lock:
                                    if bm_id in self._items:
                                        cur = self._items[bm_id]
                                        cur["is_upcoming"] = False
                                        cur["category"] = "tv"
                                        cur["known_episodes"] = total_eps
                                        cur["watched_episodes"] = 0
                                        cur["unseen_episodes"] = total_eps
                                        cur["known_seasons"] = len(seasons)
                                        cur["has_new_release"] = True
                                        cur["release_badge"] = "+1 nuovo ep." if total_eps == 1 else f"+{total_eps} nuovi ep."
                                        cur["updated_at"] = int(time.time())
                            elif known_eps == 0 and total_eps > 0:
                                with self._lock:
                                    if bm_id in self._items:
                                        cur = self._items[bm_id]
                                        cur["known_episodes"] = total_eps
                                        cur["known_seasons"] = len(seasons)
                                        if "watched_episodes" not in cur or cur["watched_episodes"] is None:
                                            cur["watched_episodes"] = 0
                                            cur["unseen_episodes"] = total_eps
                            elif total_eps > known_eps or len(seasons) > known_seasons:
                                new_found += 1
                                with self._lock:
                                    if bm_id in self._items:
                                        cur = self._items[bm_id]
                                        self._ensure_episode_fields(cur)
                                        prev_watched = int(cur.get("watched_episodes") or known_eps)
                                        cur["known_episodes"] = total_eps
                                        cur["watched_episodes"] = prev_watched
                                        unseen = max(1, total_eps - prev_watched)
                                        cur["unseen_episodes"] = unseen
                                        cur["known_seasons"] = len(seasons)
                                        cur["has_new_release"] = True
                                        cur["release_badge"] = "+1 nuovo ep." if unseen == 1 else f"+{unseen} nuovi ep."
                                        cur["updated_at"] = int(time.time())
                        elif item.get("is_upcoming") or item.get("category") == "upcoming_movie":
                            # Film in uscita: verifica se lo stream è ora disponibile
                            try:
                                self._sc.extract_stream(tid)
                                new_found += 1
                                with self._lock:
                                    if bm_id in self._items:
                                        self._items[bm_id]["is_upcoming"] = False
                                        self._items[bm_id]["has_new_release"] = True
                                        self._items[bm_id]["release_badge"] = "Disponibile ora"
                                        self._items[bm_id]["updated_at"] = int(time.time())
                            except Exception:
                                pass
                except Exception:
                    continue
        finally:
            with self._lock:
                self._checking = False
                self._last_check_ts = int(time.time())
                self._save()
                result = self.list_all()
                result["new_found_in_run"] = new_found

        if callable(self._on_update):
            try:
                self._on_update(result)
            except Exception:
                pass
        return result
