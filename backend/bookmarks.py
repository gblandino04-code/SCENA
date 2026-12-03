"""Gestione Bookmark SCENA + PIN + verifica automatica nuove uscite (solo serie/anime in corso)."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .config import DATA_DIR, load_local_config

BOOKMARKS_PATH = DATA_DIR / "bookmarks.json"

_COMPLETED_STATUS_MARKERS = (
    "finished",
    "completed",
    "ended",
    "canceled",
    "cancelled",
    "finito",
    "completato",
    "terminat",
    "conclus",
    "cancellat",
)

_ONGOING_STATUS_MARKERS = (
    "releasing",
    "ongoing",
    "airing",
    "returning",
    "in production",
    "in corso",
    "in produzione",
    "rinnovat",
    "on air",
    "hiatus",
    "in pausa",
)

_UPCOMING_STATUS_MARKERS = (
    "not_yet_released",
    "not yet released",
    "upcoming",
    "announced",
    "planned",
    "in arrivo",
    "in uscita",
)


def classify_series_status(raw_status: Any, is_upcoming: bool = False) -> str:
    """Classifica lo stato di una serie TV o anime in: ongoing | completed | upcoming | unknown."""
    s = str(raw_status or "").strip().lower()
    if s:
        if any(m in s for m in _COMPLETED_STATUS_MARKERS):
            return "completed"
        if any(m in s for m in _ONGOING_STATUS_MARKERS):
            return "ongoing"
        if any(m in s for m in _UPCOMING_STATUS_MARKERS):
            return "upcoming"
    if is_upcoming:
        return "upcoming"
    return "unknown"


class BookmarkManager:
    """Persistenza locale dei segnalibri, PIN e controllo periodico nuovi episodi / film in uscita."""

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
    def _normalize_seasons_info(raw_seasons: Any) -> List[Dict[str, int]]:
        if not isinstance(raw_seasons, list):
            return []
        out: List[Dict[str, int]] = []
        seen = set()
        for idx, s in enumerate(raw_seasons):
            if not isinstance(s, dict):
                continue
            num = int(s.get("number") or (idx + 1))
            if num < 1 or num in seen:
                continue
            seen.add(num)
            ep_cnt = max(0, int(s.get("episodes_count") or s.get("episodes") or 0))
            out.append({"number": num, "episodes_count": ep_cnt})
        out.sort(key=lambda x: x["number"])
        return out

    @staticmethod
    def _format_release_badge(unseen: int, tracked_season: int, known_seasons: int) -> str:
        if unseen <= 0:
            return ""
        ep_part = "+1 nuovo ep." if unseen == 1 else f"+{unseen} nuovi ep."
        if known_seasons > 1 or tracked_season > 1:
            return f"S{tracked_season} · {ep_part}"
        return ep_part

    @classmethod
    def _ensure_episode_fields(cls, item: Dict[str, Any]) -> Dict[str, Any]:
        """Garantisce campi stagione/episodi, pinned e stato notifica coerenti senza mai creare stagioni inesistenti."""
        extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
        seasons_info = cls._normalize_seasons_info(item.get("seasons_info"))
        item["seasons_info"] = seasons_info
        item["pinned"] = bool(item.get("pinned", False))

        raw_ts = item.get("tracked_season")
        if raw_ts is None:
            raw_ts = extra.get("seasonNumber") or 1
        tracked_season = max(1, int(raw_ts or 1))

        if seasons_info:
            valid_nums = [s["number"] for s in seasons_info]
            known_seasons = len(seasons_info)
            if tracked_season not in valid_nums:
                tracked_season = valid_nums[-1] if tracked_season > valid_nums[-1] else valid_nums[0]
        else:
            known_seasons = max(0, int(item.get("known_seasons") or 0))
            if known_seasons > 0 and tracked_season > known_seasons:
                tracked_season = known_seasons

        item["tracked_season"] = tracked_season
        item["known_seasons"] = known_seasons

        season_map = {s["number"]: s["episodes_count"] for s in seasons_info}
        if tracked_season in season_map:
            known = max(0, int(season_map[tracked_season]))
        else:
            known = max(0, int(item.get("known_episodes") or 0))

        raw_wbs = item.get("watched_by_season")
        watched_by_season: Dict[str, int] = {}
        if isinstance(raw_wbs, dict):
            for k, v in raw_wbs.items():
                try:
                    watched_by_season[str(int(k))] = max(0, int(v or 0))
                except Exception:
                    continue

        skey = str(tracked_season)
        if skey in watched_by_season:
            watched = watched_by_season[skey]
        elif "watched_episodes" in item and item["watched_episodes"] is not None:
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
        watched_by_season[skey] = watched
        unseen = max(0, known - watched)

        series_status = str(item.get("series_status") or "").strip().lower()
        if series_status not in ("ongoing", "completed", "upcoming", "unknown"):
            series_status = classify_series_status(extra.get("status"), bool(item.get("is_upcoming")))
        is_ongoing = series_status == "ongoing"
        notify_flag = bool(item.get("notify_new_release", False))
        if series_status == "completed" or (unseen == 0 and not item.get("has_new_release")):
            notify_flag = False

        item["watched_by_season"] = watched_by_season
        item["known_episodes"] = known
        item["watched_episodes"] = watched
        item["unseen_episodes"] = unseen
        item["series_status"] = series_status
        item["is_ongoing"] = is_ongoing
        item["notify_new_release"] = notify_flag
        return item

    def list_all(self) -> Dict[str, Any]:
        with self._lock:
            items = [
                self._ensure_episode_fields(dict(x))
                for x in sorted(
                    self._items.values(),
                    key=lambda x: (
                        not bool(x.get("pinned")),
                        not bool(x.get("notify_new_release")),
                        not bool(x.get("has_new_release")),
                        -int(x.get("updated_at") or x.get("created_at") or 0),
                    ),
                )
            ]
            new_count = sum(1 for x in items if x.get("notify_new_release"))
            return {
                "ok": True,
                "items": items,
                "new_releases_count": new_count,
                "notify_releases_count": new_count,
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
            known_ep_val = int(
                data.get("known_episodes") if data.get("known_episodes") is not None else prev.get("known_episodes", 0)
            )
            is_episodic = (
                category in ("tv", "anime")
                or source == "anime"
                or (source == "movies_tv" and known_ep_val > 0)
            )
            if "watched_episodes" in data and data.get("watched_episodes") is not None:
                watched_ep_val = max(0, int(data.get("watched_episodes") or 0))
            elif "watched_episodes" in prev and prev.get("watched_episodes") is not None:
                watched_ep_val = max(0, int(prev.get("watched_episodes") or 0))
            elif is_episodic:
                watched_ep_val = 0
            else:
                watched_ep_val = known_ep_val

            is_upcoming_val = bool(
                data.get("is_upcoming")
                if "is_upcoming" in data
                else prev.get("is_upcoming", category == "upcoming_movie")
            )
            raw_series_status = (
                data.get("series_status")
                or (data.get("extra") or {}).get("status")
                or prev.get("series_status")
            )
            series_status = classify_series_status(raw_series_status, is_upcoming_val)

            item: Dict[str, Any] = {
                "id": bm_id,
                "source": source,
                "media_id": media_id,
                "slug": str(data.get("slug") or prev.get("slug") or ""),
                "title": str(data.get("title") or prev.get("title") or "Contenuto salvato"),
                "category": category,
                "aspect": str(
                    data.get("aspect") or prev.get("aspect") or ("2:3" if source in ("anime", "movies_tv") else "16:9")
                ),
                "cover_url": str(data.get("cover_url") or prev.get("cover_url") or ""),
                "progress_label": str(
                    data.get("progress_label")
                    if data.get("progress_label") is not None
                    else prev.get("progress_label", "")
                ),
                "progress_sec": int(
                    data.get("progress_sec") if data.get("progress_sec") is not None else prev.get("progress_sec", 0)
                ),
                "duration_sec": int(
                    data.get("duration_sec") if data.get("duration_sec") is not None else prev.get("duration_sec", 0)
                ),
                "known_episodes": known_ep_val,
                "watched_episodes": watched_ep_val,
                "known_seasons": int(
                    data.get("known_seasons") if data.get("known_seasons") is not None else prev.get("known_seasons", 0)
                ),
                "tracked_season": int(
                    data.get("tracked_season")
                    if data.get("tracked_season") is not None
                    else (
                        (data.get("extra") or {}).get("seasonNumber")
                        if isinstance(data.get("extra"), dict) and (data.get("extra") or {}).get("seasonNumber")
                        else prev.get("tracked_season", 1)
                    )
                ),
                "seasons_info": self._normalize_seasons_info(
                    data.get("seasons_info") if "seasons_info" in data else prev.get("seasons_info")
                ),
                "watched_by_season": dict(
                    data.get("watched_by_season")
                    if isinstance(data.get("watched_by_season"), dict)
                    else (prev.get("watched_by_season") or {})
                ),
                "track_releases": bool(
                    data.get("track_releases")
                    if "track_releases" in data
                    else prev.get("track_releases", category in ("tv", "upcoming_movie", "anime"))
                ),
                "is_upcoming": is_upcoming_val,
                "series_status": series_status,
                "is_ongoing": series_status == "ongoing",
                "has_new_release": bool(
                    data.get("has_new_release") if "has_new_release" in data else prev.get("has_new_release", False)
                ),
                "notify_new_release": bool(
                    data.get("notify_new_release")
                    if "notify_new_release" in data
                    else prev.get("notify_new_release", False)
                ),
                "release_badge": str(
                    data.get("release_badge") if "release_badge" in data else prev.get("release_badge", "")
                ),
                "pinned": bool(data.get("pinned") if "pinned" in data else prev.get("pinned", False)),
                "extra": dict(data.get("extra") or prev.get("extra") or {}),
                "created_at": int(prev.get("created_at") or now),
                "updated_at": now,
            }
            self._ensure_episode_fields(item)
            self._items[bm_id] = item
            self._save()
        return {"ok": True, "item": item}

    def toggle_pin(self, bm_id: str, pinned: Optional[bool] = None) -> Dict[str, Any]:
        target = str(bm_id or "").strip()
        with self._lock:
            item = self._items.get(target)
            if item is not None:
                next_pin = (not bool(item.get("pinned", False))) if pinned is None else bool(pinned)
                item["pinned"] = next_pin
                item["updated_at"] = int(time.time())
                self._save()
        return self.list_all()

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
                known = int(item.get("known_episodes") or 0)
                skey = str(int(item.get("tracked_season") or 1))
                wbs = dict(item.get("watched_by_season") or {})
                wbs[skey] = known
                item["watched_by_season"] = wbs
                item["watched_episodes"] = known
                item["unseen_episodes"] = 0
                item["has_new_release"] = False
                item["notify_new_release"] = False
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
        season: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Aggiorna stagione tracciata e/o episodi visti senza mai creare stagioni inesistenti né triggerare notifiche."""
        target = str(bm_id or "").strip()
        need_sc_detail: Optional[Dict[str, Any]] = None
        with self._lock:
            item = self._items.get(target)
            if item is not None and season is not None:
                if (
                    item.get("source") == "movies_tv"
                    and item.get("slug")
                    and not item.get("seasons_info")
                    and self._sc is not None
                ):
                    need_sc_detail = {"media_id": item.get("media_id"), "slug": item.get("slug")}

        fetched_seasons: List[Dict[str, int]] = []
        fetched_status: str = ""
        if need_sc_detail is not None and self._sc is not None:
            try:
                tid = int(str(need_sc_detail["media_id"]).split(":")[0])
                detail = self._sc.get_title_detail(tid, need_sc_detail["slug"])
                title_obj = detail.get("title") or {}
                if title_obj.get("type") == "tv":
                    fetched_seasons = self._normalize_seasons_info(title_obj.get("seasons") or [])
                    fetched_status = str(title_obj.get("status") or "")
            except Exception:
                fetched_seasons = []

        with self._lock:
            item = self._items.get(target)
            if item is not None:
                if fetched_seasons:
                    item["seasons_info"] = fetched_seasons
                    item["known_seasons"] = len(fetched_seasons)
                if fetched_status:
                    st = classify_series_status(fetched_status, bool(item.get("is_upcoming")))
                    item["series_status"] = st
                    item["is_ongoing"] = st == "ongoing"
                self._ensure_episode_fields(item)

                if season is not None:
                    req_season = max(1, int(season))
                    seasons_info = item.get("seasons_info") or []
                    if seasons_info:
                        valid_nums = [s["number"] for s in seasons_info]
                        new_season = req_season if req_season in valid_nums else valid_nums[-1]
                        item["known_seasons"] = len(seasons_info)
                    else:
                        max_known = max(1, int(item.get("known_seasons") or 1))
                        new_season = min(req_season, max_known)

                    item["tracked_season"] = new_season
                    ex = dict(item.get("extra") or {})
                    ex["seasonNumber"] = new_season
                    item["extra"] = ex
                    season_map = {s["number"]: s["episodes_count"] for s in seasons_info}
                    known = int(season_map.get(new_season, 0)) if season_map else int(item.get("known_episodes") or 0)
                    wbs = dict(item.get("watched_by_season") or {})
                    new_watched = max(0, int(wbs.get(str(new_season), 0)))
                    if known > 0:
                        new_watched = min(known, new_watched)
                    wbs[str(new_season)] = new_watched
                    item["watched_by_season"] = wbs
                    item["known_episodes"] = known
                    item["watched_episodes"] = new_watched
                    unseen = max(0, known - new_watched)
                    item["unseen_episodes"] = unseen
                    if unseen == 0:
                        item["has_new_release"] = False
                        item["notify_new_release"] = False
                        item["release_badge"] = ""
                    else:
                        item["has_new_release"] = True
                        item["release_badge"] = self._format_release_badge(
                            unseen, new_season, int(item.get("known_seasons") or 0)
                        )
                    item["updated_at"] = int(time.time())
                    self._save()
                else:
                    tracked_season = max(1, int(item.get("tracked_season") or 1))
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
                    wbs = dict(item.get("watched_by_season") or {})
                    wbs[str(tracked_season)] = new_watched
                    unseen = max(0, known - new_watched)
                    item["watched_by_season"] = wbs
                    item["watched_episodes"] = new_watched
                    item["unseen_episodes"] = unseen
                    if unseen == 0:
                        item["has_new_release"] = False
                        item["notify_new_release"] = False
                        item["release_badge"] = ""
                    else:
                        item["has_new_release"] = True
                        item["release_badge"] = self._format_release_badge(
                            unseen, tracked_season, int(item.get("known_seasons") or 0)
                        )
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

                        # Verifica stato reale anime (In corso vs Completato) per evitare notifiche su serie finite
                        anime_status = str(item.get("series_status") or "unknown")
                        try:
                            det = self._au.get_detail(item["slug"])
                            an_obj = (det or {}).get("anime") or {}
                            raw_st = an_obj.get("status_raw") or an_obj.get("status") or ""
                            if raw_st:
                                anime_status = classify_series_status(raw_st, bool(item.get("is_upcoming")))
                        except Exception:
                            pass
                        is_completed = anime_status == "completed"
                        is_ongoing = anime_status == "ongoing"
                        known = int(item.get("known_episodes") or 0)

                        with self._lock:
                            cur = self._items.get(bm_id)
                            if cur is None:
                                continue
                            cur["series_status"] = anime_status
                            cur["is_ongoing"] = is_ongoing
                            if is_completed:
                                cur["notify_new_release"] = False

                            if known == 0 and ep_count > 0:
                                cur["known_episodes"] = ep_count
                                if item.get("is_upcoming"):
                                    new_found += 1
                                    cur["is_upcoming"] = False
                                    cur["watched_episodes"] = 0
                                    cur["unseen_episodes"] = ep_count
                                    cur["has_new_release"] = True
                                    cur["notify_new_release"] = not is_completed
                                    cur["release_badge"] = (
                                        "+1 nuovo ep." if ep_count == 1 else f"+{ep_count} nuovi ep."
                                    )
                                    cur["updated_at"] = int(time.time())
                                elif "watched_episodes" not in cur or cur["watched_episodes"] is None:
                                    cur["watched_episodes"] = 0
                                    cur["unseen_episodes"] = ep_count
                            elif ep_count > known:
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
                                # Notifica desktop SOLO se l'anime è in corso (mai per anime già finiti)
                                if not is_completed:
                                    new_found += 1
                                    cur["notify_new_release"] = True

                    elif source == "movies_tv" and item.get("slug"):
                        if self._sc is None:
                            continue
                        tid = int(str(item["media_id"]).split(":")[0])
                        detail = self._sc.get_title_detail(tid, item["slug"])
                        title_obj = detail.get("title") or {}
                        tv_status = classify_series_status(title_obj.get("status"), bool(item.get("is_upcoming")))
                        is_completed = tv_status == "completed"
                        is_ongoing = tv_status == "ongoing"

                        if title_obj.get("type") == "tv":
                            seasons_norm = self._normalize_seasons_info(title_obj.get("seasons") or [])
                            season_map = {s["number"]: s["episodes_count"] for s in seasons_norm}
                            total_eps = sum(s["episodes_count"] for s in seasons_norm)
                            valid_nums = [s["number"] for s in seasons_norm]
                            tracked_season = max(1, int(item.get("tracked_season") or 1))
                            if valid_nums and tracked_season not in valid_nums:
                                tracked_season = valid_nums[-1]
                            season_eps = season_map.get(tracked_season, total_eps)
                            prev_seasons_info = self._normalize_seasons_info(item.get("seasons_info"))
                            prev_season_map = {s["number"]: s["episodes_count"] for s in prev_seasons_info}
                            known_eps = prev_season_map.get(tracked_season, int(item.get("known_episodes") or 0))
                            known_seasons = len(prev_seasons_info) if prev_seasons_info else int(item.get("known_seasons") or 0)

                            with self._lock:
                                cur = self._items.get(bm_id)
                                if cur is None:
                                    continue
                                cur["series_status"] = tv_status
                                cur["is_ongoing"] = is_ongoing
                                if seasons_norm:
                                    cur["seasons_info"] = seasons_norm
                                    cur["known_seasons"] = len(seasons_norm)
                                cur["tracked_season"] = tracked_season
                                if is_completed:
                                    cur["notify_new_release"] = False

                                if (item.get("is_upcoming") or item.get("category") == "upcoming_movie") and season_eps > 0:
                                    cur["is_upcoming"] = False
                                    cur["category"] = "tv"
                                    cur["known_episodes"] = season_eps
                                    wbs = dict(cur.get("watched_by_season") or {})
                                    wbs[str(tracked_season)] = 0
                                    cur["watched_by_season"] = wbs
                                    cur["watched_episodes"] = 0
                                    cur["unseen_episodes"] = season_eps
                                    cur["has_new_release"] = True
                                    cur["release_badge"] = self._format_release_badge(
                                        season_eps, tracked_season, len(seasons_norm)
                                    )
                                    cur["updated_at"] = int(time.time())
                                    if not is_completed:
                                        new_found += 1
                                        cur["notify_new_release"] = True
                                elif known_eps == 0 and season_eps > 0:
                                    cur["known_episodes"] = season_eps
                                    wbs = dict(cur.get("watched_by_season") or {})
                                    if str(tracked_season) not in wbs:
                                        wbs[str(tracked_season)] = 0
                                    cur["watched_by_season"] = wbs
                                    cur["watched_episodes"] = wbs[str(tracked_season)]
                                    cur["unseen_episodes"] = max(0, season_eps - wbs[str(tracked_season)])
                                elif (known_eps > 0 and season_eps > known_eps) or (
                                    known_seasons > 0 and len(seasons_norm) > known_seasons
                                ):
                                    self._ensure_episode_fields(cur)
                                    wbs = dict(cur.get("watched_by_season") or {})
                                    prev_watched = int(
                                        wbs.get(str(tracked_season), cur.get("watched_episodes") or known_eps)
                                    )
                                    cur["known_episodes"] = season_eps
                                    cur["watched_episodes"] = (
                                        min(prev_watched, season_eps) if season_eps > 0 else prev_watched
                                    )
                                    wbs[str(tracked_season)] = cur["watched_episodes"]
                                    cur["watched_by_season"] = wbs
                                    unseen = max(0, season_eps - cur["watched_episodes"])
                                    cur["unseen_episodes"] = unseen
                                    cur["has_new_release"] = True
                                    if unseen > 0:
                                        cur["release_badge"] = self._format_release_badge(
                                            unseen, tracked_season, len(seasons_norm)
                                        )
                                    else:
                                        cur["release_badge"] = f"Stagione {len(seasons_norm)} disponibile!"
                                    cur["updated_at"] = int(time.time())
                                    # Notifica desktop SOLO se la serie è in corso (mai per serie finite)
                                    if not is_completed:
                                        new_found += 1
                                        cur["notify_new_release"] = True
                                elif seasons_norm and seasons_norm != prev_seasons_info:
                                    self._ensure_episode_fields(cur)

                        elif item.get("is_upcoming") or item.get("category") == "upcoming_movie":
                            try:
                                self._sc.extract_stream(tid)
                                new_found += 1
                                with self._lock:
                                    if bm_id in self._items:
                                        self._items[bm_id]["is_upcoming"] = False
                                        self._items[bm_id]["series_status"] = "completed"
                                        self._items[bm_id]["is_ongoing"] = False
                                        self._items[bm_id]["has_new_release"] = True
                                        self._items[bm_id]["notify_new_release"] = True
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