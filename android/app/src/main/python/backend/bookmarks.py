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

COMPLETION_REMAINING_SEC = 420
COMPLETION_LONG_MIN_DURATION_SEC = 2400
COMPLETION_MEDIUM_MIN_DURATION_SEC = 1200
COMPLETION_MEDIUM_REMAINING_SEC = 240
COMPLETION_MIN_RATIO = 0.93


def is_media_completed(progress_sec: int, duration_sec: int) -> bool:
    prog = max(0, int(progress_sec or 0))
    dur = max(0, int(duration_sec or 0))
    if dur <= 0 or prog <= 0:
        return False
    if dur >= COMPLETION_LONG_MIN_DURATION_SEC and (dur - prog) <= COMPLETION_REMAINING_SEC:
        return True
    if dur >= COMPLETION_MEDIUM_MIN_DURATION_SEC and (dur - prog) <= COMPLETION_MEDIUM_REMAINING_SEC:
        return True
    if dur < COMPLETION_MEDIUM_MIN_DURATION_SEC:
        return (prog / dur) >= 0.95
    if (prog / dur) >= COMPLETION_MIN_RATIO:
        return True
    return False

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
        twitch_client: Any = None,
    ) -> None:
        self._sc_ref = sc_client
        self._au_ref = au_client
        self._tw_ref = twitch_client
        self._on_update = on_update
        self._sync_listener: Optional[Callable[[str, Dict[str, Any]], None]] = None
        self._lock = threading.RLock()
        self._items: Dict[str, Dict[str, Any]] = {}
        self._last_check_ts: int = 0
        self._checking: bool = False
        self._last_zero_backfill_ts: float = 0.0
        self._zero_backfill_running: bool = False
        self._twitch_status_cache: Dict[str, Dict[str, Any]] = {}
        self._twitch_status_ts: float = 0.0
        self._twitch_last_error: str = ""
        self._stop_ev = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._load()

    @property
    def _sc(self) -> Any:
        return self._sc_ref() if callable(self._sc_ref) else self._sc_ref

    @property
    def _au(self) -> Any:
        return self._au_ref() if callable(self._au_ref) else self._au_ref

    @property
    def _tw(self) -> Any:
        raw = self._tw_ref() if callable(self._tw_ref) else self._tw_ref
        return getattr(raw, "adapter", raw) if raw is not None else None

    def set_sync_listener(self, cb: Optional[Callable[[str, Dict[str, Any]], None]]) -> None:
        self._sync_listener = cb

    def _notify_sync(self, op: str, item: Optional[Dict[str, Any]]) -> None:
        cb = self._sync_listener
        if callable(cb) and isinstance(item, dict):
            try:
                cb(op, dict(item))
            except Exception:
                pass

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
        is_episodic_rec = (
            str(item.get("source") or "").lower() == "anime"
            or str(item.get("category") or "").lower() in ("tv", "anime")
            or str(extra.get("type") or "").lower() == "tv"
            or bool(seasons_info)
            or int(item.get("known_seasons") or 0) > 0
        )
        notify_flag = bool(item.get("notify_new_release", False))
        if is_episodic_rec and (known <= 0 or unseen <= 0):
            notify_flag = False
            if known <= 0:
                item["has_new_release"] = False
                item["release_badge"] = ""
        elif series_status == "completed" or (unseen == 0 and not item.get("has_new_release")):
            notify_flag = False

        raw_ws = str(item.get("watched_state") or "").strip().lower()
        watched_state = "watched" if raw_ws == "watched" else "in_progress"
        completed_at = item.get("completed_at")
        if watched_state == "watched":
            completed_at = int(completed_at or item.get("updated_at") or int(time.time()))
            if series_status == "completed":
                notify_flag = False
        else:
            completed_at = None

        raw_ep_prog = item.get("episode_progress")
        ep_prog: Dict[str, Dict[str, Any]] = {}
        if isinstance(raw_ep_prog, dict):
            for k, v in raw_ep_prog.items():
                if isinstance(v, dict):
                    ep_prog[str(k)] = {
                        "progress_sec": max(0, int(v.get("progress_sec") or 0)),
                        "duration_sec": max(0, int(v.get("duration_sec") or 0)),
                        "completed": bool(v.get("completed", False)),
                        "updated_at": int(v.get("updated_at") or 0),
                    }

        raw_cur_ep = item.get("current_episode")
        cur_ep: Optional[Dict[str, Any]] = None
        if isinstance(raw_cur_ep, dict):
            s_n = max(1, int(raw_cur_ep.get("season") or tracked_season or 1))
            e_n = max(1, int(raw_cur_ep.get("episode") or 1))
            e_id = raw_cur_ep.get("episode_id")
            cur_ep = {
                "season": s_n,
                "episode": e_n,
                "episode_id": int(e_id) if e_id is not None and str(e_id).strip() != "" else None,
            }
        elif extra.get("episodeNumber"):
            try:
                cur_ep = {
                    "season": max(1, int(extra.get("seasonNumber") or tracked_season or 1)),
                    "episode": max(1, int(extra.get("episodeNumber") or 1)),
                    "episode_id": int(extra["episodeId"]) if extra.get("episodeId") else None,
                }
            except Exception:
                cur_ep = None

        item["watched_by_season"] = watched_by_season
        item["known_episodes"] = known
        item["watched_episodes"] = watched
        item["unseen_episodes"] = unseen
        item["series_status"] = series_status
        item["is_ongoing"] = is_ongoing
        item["notify_new_release"] = notify_flag
        item["watched_state"] = watched_state
        item["completed_at"] = completed_at
        item["episode_progress"] = ep_prog
        item["current_episode"] = cur_ep
        return item

    def _normalize_pin_orders_locked(self) -> None:
        pinned_items = [x for x in self._items.values() if bool(x.get("pinned"))]
        pinned_items.sort(
            key=lambda x: (
                int(x.get("pin_order")) if int(x.get("pin_order") or 0) > 0 else 999999,
                int(x.get("created_at") or 0),
                str(x.get("id") or ""),
            )
        )
        for idx, it in enumerate(pinned_items, start=1):
            it["pin_order"] = idx
        for it in self._items.values():
            if not bool(it.get("pinned")):
                it["pin_order"] = 0

    def _maybe_backfill_zero_known(self) -> None:
        now_f = time.time()
        with self._lock:
            if self._zero_backfill_running or (now_f - self._last_zero_backfill_ts) < 45.0:
                return
            candidates = [
                dict(x)
                for x in self._items.values()
                if self._is_episodic_item(x) and int(x.get("known_episodes") or 0) <= 0
            ]
            if not candidates:
                return
            self._zero_backfill_running = True
            self._last_zero_backfill_ts = now_f

        def _worker() -> None:
            try:
                changed = False
                for c in candidates:
                    bm_id = str(c.get("id") or "")
                    src = str(c.get("source") or "").lower()
                    known = 0
                    seasons_info: List[Dict[str, int]] = []
                    status_str = ""
                    if src == "anime" and self._au is not None:
                        try:
                            aid = int(str(c.get("media_id") or "").split(":")[0])
                            slug = str(c.get("slug") or "")
                            if aid > 0 and slug:
                                eps = self._au.get_episodes(aid, slug)
                                if isinstance(eps, list) and len(eps) > 0:
                                    known = len(eps)
                        except Exception:
                            pass
                    elif src == "movies_tv" and self._sc is not None:
                        try:
                            tid = int(str(c.get("media_id") or "").split(":")[0])
                            slug = str(c.get("slug") or "")
                            if tid > 0 and slug:
                                detail = self._sc.get_title_detail(tid, slug)
                                tobj = detail.get("title") or {}
                                if tobj.get("type") == "tv":
                                    seasons_info = self._normalize_seasons_info(tobj.get("seasons") or [])
                                    status_str = str(tobj.get("status") or "")
                                    ts = max(1, int(c.get("tracked_season") or 1))
                                    smap = {s["number"]: s["episodes_count"] for s in seasons_info}
                                    known = int(smap.get(ts, 0))
                                    if known <= 0 and seasons_info:
                                        known = int(seasons_info[0].get("episodes_count") or 0)
                        except Exception:
                            pass

                    if known > 0 or seasons_info:
                        with self._lock:
                            it = self._items.get(bm_id)
                            if it is not None:
                                if seasons_info:
                                    it["seasons_info"] = seasons_info
                                    it["known_seasons"] = len(seasons_info)
                                if status_str:
                                    st = classify_series_status(status_str, bool(it.get("is_upcoming")))
                                    it["series_status"] = st
                                    it["is_ongoing"] = st == "ongoing"
                                if known > 0:
                                    it["known_episodes"] = known
                                    w = max(0, int(it.get("watched_episodes") or 0))
                                    unseen = max(0, known - w)
                                    it["unseen_episodes"] = unseen
                                    if unseen > 0:
                                        it["has_new_release"] = True
                                        it["release_badge"] = self._format_release_badge(
                                            unseen,
                                            max(1, int(it.get("tracked_season") or 1)),
                                            int(it.get("known_seasons") or 0),
                                        )
                                changed = True
                if changed:
                    with self._lock:
                        self._save()
            finally:
                with self._lock:
                    self._zero_backfill_running = False

        threading.Thread(target=_worker, daemon=True, name="scena-bm-zero-backfill").start()

    TWITCH_FRESH_TTL_SEC = 30.0
    TWITCH_STALE_TTL_SEC = 900.0  # 15 minuti

    def _lookup_twitch_cache(self, uid: str, login: str) -> Optional[Dict[str, Any]]:
        if uid:
            hit = self._twitch_status_cache.get(f"id:{uid}")
            if isinstance(hit, dict):
                return hit
        if login:
            hit = self._twitch_status_cache.get(login)
            if isinstance(hit, dict):
                return hit
        return None

    def _enrich_twitch_bookmarks(
        self,
        items: List[Dict[str, Any]],
        force: bool = False,
        cfg: Optional[Dict[str, Any]] = None,
    ) -> None:
        active_cfg = cfg if isinstance(cfg, dict) else load_local_config()
        v2_enabled = bool(active_cfg.get("bookmarks_twitch_v2", True))
        refresh_sec = int(active_cfg.get("bookmarks_twitch_refresh_sec", 60) or 0)

        targets: List[Dict[str, str]] = []
        streamer_items: List[Dict[str, Any]] = []
        for it in items:
            if str(it.get("source") or "").lower() != "twitch":
                continue
            extra = it.get("extra") if isinstance(it.get("extra"), dict) else {}
            if extra.get("vodId"):
                continue
            uid = str(extra.get("twitch_user_id") or "").strip()
            if not uid.isdigit():
                uid = ""
            lg = str(extra.get("twitch_login") or it.get("media_id") or it.get("slug") or "").strip().lower()
            if not uid and not lg:
                continue
            streamer_items.append(it)
            key = f"id:{uid}" if uid else lg
            targets.append({"key": key, "user_id": uid, "login": lg})

        if not streamer_items:
            return

        if not v2_enabled:
            # Fallback legacy / controllo disattivato: nessuna chiamata di rete, non forza offline
            for it in streamer_items:
                it["twitch_status_pending"] = True
                it["twitch_status_stale"] = False
            return

        now = time.time()
        missing_or_expired = False
        for t in targets:
            cached = self._lookup_twitch_cache(t["user_id"], t["login"])
            if not isinstance(cached, dict):
                missing_or_expired = True
                break
            fetched_at = float(cached.get("_fetched_at") or 0.0)
            if (now - fetched_at) > self.TWITCH_FRESH_TTL_SEC:
                missing_or_expired = True
                break

        allow_auto_fetch = refresh_sec > 0
        should_fetch = force or (allow_auto_fetch and (missing_or_expired or (now - self._twitch_status_ts) > self.TWITCH_FRESH_TTL_SEC))
        fetch_failed = False

        if should_fetch:
            tw = self._tw
            if tw is not None and hasattr(tw, "get_channels_bookmark_info"):
                try:
                    fetched = tw.get_channels_bookmark_info(targets)
                    if isinstance(fetched, dict) and fetched:
                        stamp_now = time.time()
                        for k, v in fetched.items():
                            if isinstance(v, dict):
                                entry = dict(v)
                                entry["_fetched_at"] = stamp_now
                                self._twitch_status_cache[k] = entry
                        self._twitch_status_ts = stamp_now
                        self._twitch_last_error = ""
                    else:
                        fetch_failed = True
                        self._twitch_last_error = "Risposta Twitch vuota"
                except Exception as exc:
                    fetch_failed = True
                    self._twitch_last_error = str(exc)
            else:
                fetch_failed = True
                self._twitch_last_error = "Modulo Twitch non disponibile"

        now_after = time.time()
        persist_needed = False

        for it in streamer_items:
            extra = dict(it.get("extra")) if isinstance(it.get("extra"), dict) else {}
            uid = str(extra.get("twitch_user_id") or "").strip()
            if not uid.isdigit():
                uid = ""
            lg = str(extra.get("twitch_login") or it.get("media_id") or it.get("slug") or "").strip().lower()
            info = self._lookup_twitch_cache(uid, lg)

            # [scena-fix] avatar persistente: la foto profilo non scade come lo stato live.
            # Va mostrata anche se lo stato è pending/stale e viene salvata nel bookmark (extra)
            # così resta disponibile per gli streamer offline anche quando Twitch non risponde.
            _av = str(info.get("avatar_url") or "").strip() if isinstance(info, dict) else ""
            if not _av:
                _av = str(extra.get("twitch_avatar_url") or "").strip()
            if _av:
                it["twitch_avatar_url"] = _av
                if extra.get("twitch_avatar_url") != _av:
                    extra["twitch_avatar_url"] = _av
                    it["extra"] = extra
                    if it.get("id"):
                        with self._lock:
                            _stored = self._items.get(str(it["id"]))
                            if isinstance(_stored, dict):
                                _st_extra = dict(_stored.get("extra")) if isinstance(_stored.get("extra"), dict) else {}
                                _st_extra["twitch_avatar_url"] = _av
                                _stored["extra"] = _st_extra
                        persist_needed = True

            if not isinstance(info, dict):
                it["twitch_status_pending"] = True
                it["twitch_status_stale"] = bool(fetch_failed)
                continue

            age = max(0.0, now_after - float(info.get("_fetched_at") or 0.0))
            if age > self.TWITCH_STALE_TTL_SEC:
                # Oltre lo stale TTL di 15 minuti: non usare più un vecchio stato come offline confermato
                it["twitch_status_pending"] = True
                it["twitch_status_stale"] = True
                continue

            is_stale = bool(fetch_failed or age > self.TWITCH_FRESH_TTL_SEC)
            resolved_uid = str(info.get("user_id") or uid or "").strip()
            resolved_lg = str(info.get("login") or lg or "").strip().lower()

            if resolved_uid and extra.get("twitch_user_id") != resolved_uid:
                extra["twitch_user_id"] = resolved_uid
                persist_needed = True
            if resolved_lg and extra.get("twitch_login") != resolved_lg:
                extra["twitch_login"] = resolved_lg
                persist_needed = True
            it["extra"] = extra

            if persist_needed and it.get("id"):
                with self._lock:
                    stored = self._items.get(str(it["id"]))
                    if isinstance(stored, dict):
                        st_extra = dict(stored.get("extra")) if isinstance(stored.get("extra"), dict) else {}
                        if resolved_uid:
                            st_extra["twitch_user_id"] = resolved_uid
                        if resolved_lg:
                            st_extra["twitch_login"] = resolved_lg
                        stored["extra"] = st_extra

            avatar = str(info.get("avatar_url") or "").strip()
            if avatar:
                it["twitch_avatar_url"] = avatar
            if resolved_uid:
                it["twitch_user_id"] = resolved_uid
            if resolved_lg:
                it["twitch_login"] = resolved_lg
            it["twitch_display_name"] = str(info.get("display_name") or it.get("title") or resolved_lg or lg)
            it["twitch_is_live"] = bool(info.get("is_live", False))
            it["twitch_viewers"] = int(info.get("viewers") or 0)
            it["twitch_stream_title"] = str(info.get("stream_title") or "")
            it["twitch_category"] = str(info.get("category") or "")
            it["twitch_started_at"] = str(info.get("started_at") or "")
            it["twitch_status_pending"] = False
            it["twitch_status_stale"] = is_stale

        if persist_needed:
            with self._lock:
                try:
                    self._save()
                except Exception:
                    pass

    @staticmethod
    def _is_twitch_streamer_bookmark(item: Dict[str, Any]) -> bool:
        if str(item.get("source") or "").lower() != "twitch":
            return False
        extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
        return not bool(extra.get("vodId"))

    @classmethod
    def _is_live_twitch_streamer(cls, item: Dict[str, Any]) -> bool:
        return cls._is_twitch_streamer_bookmark(item) and bool(item.get("twitch_is_live", False))

    @classmethod
    def _is_offline_twitch_streamer(cls, item: Dict[str, Any]) -> bool:
        if not cls._is_twitch_streamer_bookmark(item):
            return False
        if bool(item.get("twitch_is_live", False)):
            return False
        # Mai spostare in fondo come offline se lo stato è pending o stale!
        if bool(item.get("twitch_status_pending", False)) or bool(item.get("twitch_status_stale", False)):
            return False
        return True

    def list_all(self, force_twitch: bool = False) -> Dict[str, Any]:
        self._maybe_backfill_zero_known()
        cfg = load_local_config()
        live_on_top = bool(cfg.get("bookmarks_twitch_live_on_top", True))
        with self._lock:
            self._normalize_pin_orders_locked()
            items = [self._ensure_episode_fields(dict(x)) for x in self._items.values()]
            new_count = sum(
                1 for x in items if x.get("notify_new_release") and x.get("watched_state") != "watched"
            )
            watched_count = sum(1 for x in items if x.get("watched_state") == "watched")
        self._enrich_twitch_bookmarks(items, force=force_twitch, cfg=cfg)

        def _sort_key(x: Dict[str, Any]) -> Any:
            if self._is_offline_twitch_streamer(x):
                return (
                    3,
                    0 if bool(x.get("pinned")) else 1,
                    int(x.get("pin_order") or 999999),
                    -int(x.get("updated_at") or x.get("created_at") or 0),
                )
            if bool(x.get("pinned")):
                return (0, int(x.get("pin_order") or 999999), int(x.get("created_at") or 0), 0)
            if live_on_top and self._is_live_twitch_streamer(x):
                return (1, -int(x.get("twitch_viewers") or 0), -int(x.get("updated_at") or x.get("created_at") or 0), 0)
            return (
                2,
                0 if bool(x.get("notify_new_release")) else 1,
                0 if bool(x.get("has_new_release")) else 1,
                -int(x.get("updated_at") or x.get("created_at") or 0),
            )

        items.sort(key=_sort_key)
        return {
            "ok": True,
            "items": items,
            "new_releases_count": new_count,
            "notify_releases_count": new_count,
            "watched_count": watched_count,
            "in_progress_count": len(items) - watched_count,
            "last_check_ts": self._last_check_ts,
            "checking": self._checking,
            "twitch_last_error": self._twitch_last_error,
        }

    def upsert(self, data: Dict[str, Any]) -> Dict[str, Any]:
        source = str(data.get("source") or "").strip().lower()
        media_id = str(data.get("media_id") or "").strip()
        if not source or not media_id:
            raise ValueError("Campi source e media_id obbligatori per salvare un bookmark.")

        bm_id = str(data.get("id") or f"{source}:{media_id}")
        now = int(time.time())

        # Per gli anime, se il catalogo non aveva il conteggio episodi (0), risolvi subito gli episodi disponibili
        # fuori dal lock così nei Bookmark compare immediatamente 0/N o 1/N.
        resolved_anime_eps = 0
        resolved_anime_status = ""
        req_known = int(data.get("known_episodes") or 0) if data.get("known_episodes") is not None else 0
        if source == "anime" and req_known <= 0:
            with self._lock:
                prev_snap = self._items.get(bm_id) or {}
                prev_known = int(prev_snap.get("known_episodes") or 0)
                slug_lookup = str(data.get("slug") or prev_snap.get("slug") or media_id.split(":")[0]).strip()
            if prev_known <= 0 and slug_lookup and self._au is not None:
                try:
                    ep_res = self._au.get_episodes(slug_lookup)
                    eps_list = (ep_res or {}).get("episodes") or []
                    resolved_anime_eps = len(eps_list)
                except Exception:
                    resolved_anime_eps = 0
                if resolved_anime_eps <= 0:
                    try:
                        det_res = self._au.get_detail(slug_lookup)
                        an_obj = (det_res or {}).get("anime") or {}
                        resolved_anime_eps = max(
                            int(an_obj.get("episode_count") or 0),
                            len((det_res or {}).get("episodes") or []),
                        )
                        resolved_anime_status = str(an_obj.get("status_raw") or an_obj.get("status") or "").strip()
                    except Exception:
                        pass

        with self._lock:
            prev = self._items.get(bm_id) or {}
            category = str(data.get("category") or prev.get("category") or self._infer_category(source, data))
            known_ep_val = int(
                data.get("known_episodes") if data.get("known_episodes") is not None else prev.get("known_episodes", 0)
            )
            if source == "anime" and known_ep_val <= 0 and resolved_anime_eps > 0:
                known_ep_val = resolved_anime_eps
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
                or resolved_anime_status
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
                "current_episode": data.get("current_episode") if isinstance(data.get("current_episode"), dict) else prev.get("current_episode"),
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
                "watched_state": str(
                    data.get("watched_state")
                    if data.get("watched_state") in ("in_progress", "watched")
                    else prev.get("watched_state", "in_progress")
                ),
                "completed_at": (
                    data.get("completed_at")
                    if "completed_at" in data
                    else prev.get("completed_at")
                ),
                "episode_progress": dict(
                    data.get("episode_progress")
                    if isinstance(data.get("episode_progress"), dict)
                    else (prev.get("episode_progress") or {})
                ),
                "current_episode": (
                    data.get("current_episode")
                    if isinstance(data.get("current_episode"), dict)
                    else prev.get("current_episode")
                ),
                "pinned": bool(data.get("pinned") if "pinned" in data else prev.get("pinned", False)),
                "extra": dict(data.get("extra") or prev.get("extra") or {}),
                "created_at": int(prev.get("created_at") or now),
                "updated_at": now,
            }
            self._ensure_episode_fields(item)
            self._items[bm_id] = item
            self._save()
        self._notify_sync("upsert", item)
        return {"ok": True, "item": item}

    def toggle_pin(self, bm_id: str, pinned: Optional[bool] = None) -> Dict[str, Any]:
        target = str(bm_id or "").strip()
        with self._lock:
            self._normalize_pin_orders_locked()
            item = self._items.get(target)
            if item is not None:
                next_pin = (not bool(item.get("pinned", False))) if pinned is None else bool(pinned)
                was_pinned = bool(item.get("pinned", False))
                item["pinned"] = next_pin
                if next_pin and not was_pinned:
                    max_order = max((int(x.get("pin_order") or 0) for x in self._items.values() if bool(x.get("pinned")) and x is not item), default=0)
                    item["pin_order"] = max_order + 1
                elif not next_pin:
                    item["pin_order"] = 0
                self._normalize_pin_orders_locked()
                item["updated_at"] = int(time.time())
                self._save()
                changed_item = dict(item)
            else:
                changed_item = None
        if changed_item is not None:
            self._notify_sync("upsert", changed_item)
        return self.list_all()

    def reorder_pinned(self, bm_id: str, direction: str) -> Dict[str, Any]:
        target = str(bm_id or "").strip()
        dir_norm = str(direction or "").strip().lower()
        if dir_norm not in ("up", "down"):
            return self.list_all()
        with self._lock:
            self._normalize_pin_orders_locked()
            pinned_items = [x for x in self._items.values() if bool(x.get("pinned"))]
            pinned_items.sort(key=lambda x: (int(x.get("pin_order") or 999999), int(x.get("created_at") or 0), str(x.get("id") or "")))
            idx = next((i for i, x in enumerate(pinned_items) if str(x.get("id") or "") == target), -1)
            if idx >= 0:
                swap_idx = idx - 1 if dir_norm == "up" else idx + 1
                if 0 <= swap_idx < len(pinned_items):
                    pinned_items[idx], pinned_items[swap_idx] = pinned_items[swap_idx], pinned_items[idx]
                    for order_i, it in enumerate(pinned_items, start=1):
                        it["pin_order"] = order_i
                        it["updated_at"] = int(time.time())
                    self._save()
                    reordered_snap = [dict(it) for it in pinned_items]
                else:
                    reordered_snap = []
            else:
                reordered_snap = []
        for snap_it in reordered_snap:
            self._notify_sync("upsert", snap_it)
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
        if removed is not None:
            self._notify_sync("delete", removed)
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
                seen_snap = dict(item)
            else:
                seen_snap = None
        if seen_snap is not None:
            self._notify_sync("upsert", seen_snap)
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
                    and (
                        not item.get("seasons_info")
                        or (time.time() - float(item.get("seasons_checked_at") or 0)) > 600
                    )
                    and self._sc is not None
                ):
                    need_sc_detail = {
                        "media_id": item.get("media_id"),
                        "slug": item.get("slug"),
                        "season": max(1, int(season)),
                    }

        fetched_seasons: List[Dict[str, int]] = []
        fetched_status: str = ""
        fetched_title_obj: Dict[str, Any] = {}
        if need_sc_detail is not None and self._sc is not None:
            try:
                tid = int(str(need_sc_detail["media_id"]).split(":")[0])
                try:
                    detail = self._sc.get_title_detail(
                        tid, need_sc_detail["slug"], season_number=need_sc_detail["season"]
                    )
                except TypeError:
                    detail = self._sc.get_title_detail(tid, need_sc_detail["slug"])
                title_obj = detail.get("title") or {}
                if title_obj.get("type") == "tv":
                    fetched_seasons = self._normalize_seasons_info(title_obj.get("seasons") or [])
                    fetched_status = str(title_obj.get("status") or "")
                    fetched_title_obj = title_obj
            except Exception:
                fetched_seasons = []

        with self._lock:
            item = self._items.get(target)
            if item is not None:
                if fetched_seasons:
                    # Mai ridurre i conteggi gia' salvati; considera anche gli episodi realmente caricati.
                    fetched_seasons = self._merge_season_counts(
                        fetched_seasons, item.get("seasons_info"), fetched_title_obj, max(1, int(season or 1))
                    )
                    item["seasons_info"] = fetched_seasons
                    item["known_seasons"] = len(fetched_seasons)
                    item["seasons_checked_at"] = int(time.time())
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
                    ep_prog_map = dict(item.get("episode_progress") or {})
                    prev_cur = item.get("current_episode") or {}
                    prev_s = int(prev_cur.get("season") or item.get("tracked_season") or 1)
                    prev_e = int(prev_cur.get("episode") or 0)
                    if prev_e >= 1 and int(item.get("progress_sec") or 0) > 0:
                        pk = f"s{prev_s}:e{prev_e}"
                        prev_rec = dict(ep_prog_map.get(pk) or {})
                        prev_rec["progress_sec"] = int(item.get("progress_sec") or 0)
                        if int(item.get("duration_sec") or 0) > 0:
                            prev_rec["duration_sec"] = int(item.get("duration_sec") or 0)
                        ep_prog_map[pk] = prev_rec
                        item["episode_progress"] = ep_prog_map

                    item["watched_by_season"] = wbs
                    item["known_episodes"] = known
                    item["watched_episodes"] = new_watched
                    next_ep = (min(known, new_watched + 1) if known > 0 else max(1, new_watched + 1))
                    nk = f"s{new_season}:e{next_ep}"
                    saved_next = ep_prog_map.get(nk) or {}
                    item["current_episode"] = {
                        "season": new_season,
                        "episode": next_ep,
                        "episode_id": saved_next.get("episode_id"),
                    }
                    ex["episodeNumber"] = next_ep
                    item["extra"] = ex
                    item["progress_sec"] = int(saved_next.get("progress_sec") or 0)
                    item["duration_sec"] = int(saved_next.get("duration_sec") or 0)
                    item["progress_label"] = f"Ep. {next_ep}" if item.get("source") == "anime" else f"S{new_season:02d} E{next_ep:02d}"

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
                    ep_prog_map = dict(item.get("episode_progress") or {})
                    prev_cur = item.get("current_episode") or {}
                    prev_s = int(prev_cur.get("season") or tracked_season)
                    prev_e = int(prev_cur.get("episode") or 0)
                    if prev_e >= 1 and int(item.get("progress_sec") or 0) > 0:
                        pk = f"s{prev_s}:e{prev_e}"
                        prev_rec = dict(ep_prog_map.get(pk) or {})
                        prev_rec["progress_sec"] = int(item.get("progress_sec") or 0)
                        if int(item.get("duration_sec") or 0) > 0:
                            prev_rec["duration_sec"] = int(item.get("duration_sec") or 0)
                        ep_prog_map[pk] = prev_rec
                        item["episode_progress"] = ep_prog_map

                    wbs = dict(item.get("watched_by_season") or {})
                    wbs[str(tracked_season)] = new_watched
                    unseen = max(0, known - new_watched)
                    item["watched_by_season"] = wbs
                    item["watched_episodes"] = new_watched
                    item["unseen_episodes"] = unseen

                    next_ep = (min(known, new_watched + 1) if known > 0 else max(1, new_watched + 1))
                    nk = f"s{tracked_season}:e{next_ep}"
                    saved_next = ep_prog_map.get(nk) or {}
                    item["current_episode"] = {
                        "season": tracked_season,
                        "episode": next_ep,
                        "episode_id": saved_next.get("episode_id"),
                    }
                    ex = dict(item.get("extra") or {})
                    ex["seasonNumber"] = tracked_season
                    ex["episodeNumber"] = next_ep
                    item["extra"] = ex
                    item["progress_sec"] = int(saved_next.get("progress_sec") or 0)
                    item["duration_sec"] = int(saved_next.get("duration_sec") or 0)
                    item["progress_label"] = f"Ep. {next_ep}" if item.get("source") == "anime" else f"S{tracked_season:02d} E{next_ep:02d}"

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
            watched_snap = dict(item) if item is not None else None
        if watched_snap is not None:
            self._notify_sync("upsert", watched_snap)
        return self.list_all()

    def _is_episodic_item(self, item: Dict[str, Any]) -> bool:
        src = str(item.get("source") or "").lower()
        cat = str(item.get("category") or "").lower()
        extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
        if src == "anime" or cat in ("tv", "anime"):
            return True
        if src == "movies_tv" and (
            str(extra.get("type") or "").lower() == "tv"
            or bool(item.get("seasons_info"))
            or int(item.get("known_seasons") or 0) > 0
            or int(item.get("known_episodes") or 0) > 0
        ):
            return True
        return False

    def _all_known_episodes_watched(self, item: Dict[str, Any]) -> bool:
        seasons_info = item.get("seasons_info") or []
        wbs = item.get("watched_by_season") or {}
        if seasons_info:
            total_eps = sum(max(0, int(s.get("episodes_count") or 0)) for s in seasons_info)
            if total_eps <= 0:
                return False
            for s in seasons_info:
                snum = str(s["number"])
                cnt = max(0, int(s.get("episodes_count") or 0))
                if cnt > 0 and int(wbs.get(snum) or 0) < cnt:
                    return False
            return True
        known = int(item.get("known_episodes") or 0)
        watched = int(item.get("watched_episodes") or 0)
        return known > 0 and watched >= known

    def set_watched_state(self, bm_id: str, watched_state: str) -> Dict[str, Any]:
        target = str(bm_id or "").strip()
        next_state = "watched" if str(watched_state or "").strip().lower() == "watched" else "in_progress"
        now = int(time.time())
        with self._lock:
            item = self._items.get(target)
            if item is not None:
                self._ensure_episode_fields(item)
                item["watched_state"] = next_state
                if next_state == "watched":
                    item["completed_at"] = now
                    item["has_new_release"] = False
                    item["notify_new_release"] = False
                    item["release_badge"] = ""
                    if self._is_episodic_item(item):
                        seasons_info = item.get("seasons_info") or []
                        wbs = dict(item.get("watched_by_season") or {})
                        if seasons_info:
                            for s in seasons_info:
                                wbs[str(s["number"])] = max(0, int(s.get("episodes_count") or 0))
                            last_s = seasons_info[-1]
                            item["tracked_season"] = last_s["number"]
                            item["known_episodes"] = max(0, int(last_s.get("episodes_count") or 0))
                            item["watched_episodes"] = item["known_episodes"]
                        else:
                            known = int(item.get("known_episodes") or 0)
                            skey = str(int(item.get("tracked_season") or 1))
                            wbs[skey] = known
                            item["watched_episodes"] = known
                        item["watched_by_season"] = wbs
                        item["unseen_episodes"] = 0
                    else:
                        item["progress_label"] = "Visto"
                else:
                    item["completed_at"] = None
                    if item.get("progress_label") == "Visto":
                        item["progress_label"] = ""
                item["updated_at"] = now
                self._save()
                ws_snap = dict(item)
            else:
                ws_snap = None
        if ws_snap is not None:
            self._notify_sync("upsert", ws_snap)
        return self.list_all()

    def update_progress(
        self,
        bm_id: str,
        progress_sec: int,
        duration_sec: int = 0,
        season_number: Optional[int] = None,
        episode_number: Optional[int] = None,
        episode_id: Optional[int] = None,
        completed: bool = False,
        force: bool = False,
    ) -> Dict[str, Any]:
        target = str(bm_id or "").strip()
        prog = max(0, int(progress_sec or 0))
        dur = max(0, int(duration_sec or 0))
        now = int(time.time())
        updated = False

        with self._lock:
            item = self._items.get(target)
            if item is None:
                res = self.list_all()
                res["updated"] = False
                return res

            self._ensure_episode_fields(item)
            is_episodic = self._is_episodic_item(item)
            reached_end = bool(completed) or is_media_completed(prog, dur)

            if is_episodic and episode_number is not None and int(episode_number) >= 1:
                s_num = max(1, int(season_number or item.get("tracked_season") or 1))
                ep_num = max(1, int(episode_number))
                ep_key = f"s{s_num}:e{ep_num}"

                ep_prog_map = dict(item.get("episode_progress") or {})
                prev_ep = ep_prog_map.get(ep_key) or {}
                prev_ep_prog = int(prev_ep.get("progress_sec") or 0)
                eff_prog = prog if (prog > 0 or force or reached_end) else prev_ep_prog
                eff_dur = dur if dur > 0 else int(prev_ep.get("duration_sec") or 0)

                ep_prog_map[ep_key] = {
                    "progress_sec": eff_prog,
                    "duration_sec": eff_dur,
                    "completed": bool(prev_ep.get("completed")) or reached_end,
                    "updated_at": now,
                }
                item["episode_progress"] = ep_prog_map

                if eff_prog >= 3 or force or reached_end:
                    item["tracked_season"] = s_num
                    item["current_episode"] = {
                        "season": s_num,
                        "episode": ep_num,
                        "episode_id": int(episode_id) if episode_id is not None else None,
                    }
                    ex = dict(item.get("extra") or {})
                    ex["seasonNumber"] = s_num
                    ex["episodeNumber"] = ep_num
                    if episode_id is not None:
                        ex["episodeId"] = int(episode_id)
                    item["extra"] = ex
                    item["progress_sec"] = 0 if reached_end else eff_prog
                    item["duration_sec"] = eff_dur
                    item["progress_label"] = f"Ep. {ep_num}" if item.get("source") == "anime" else f"S{s_num:02d} E{ep_num:02d}"

                if reached_end:
                    wbs = dict(item.get("watched_by_season") or {})
                    seasons_info = item.get("seasons_info") or []
                    season_map = {s["number"]: s["episodes_count"] for s in seasons_info}
                    known = int(season_map.get(s_num, item.get("known_episodes") or 0))
                    prev_w = max(0, int(wbs.get(str(s_num), item.get("watched_episodes") or 0)))
                    next_w = max(prev_w, ep_num)
                    if known > 0:
                        next_w = min(known, next_w)
                    wbs[str(s_num)] = next_w
                    item["watched_by_season"] = wbs
                    item["known_episodes"] = known
                    item["watched_episodes"] = next_w
                    unseen = max(0, known - next_w)
                    item["unseen_episodes"] = unseen
                    next_ep = (min(known, next_w + 1) if known > 0 else max(1, next_w + 1))
                    nk = f"s{s_num}:e{next_ep}"
                    saved_next = ep_prog_map.get(nk) or {}
                    item["current_episode"] = {
                        "season": s_num,
                        "episode": next_ep,
                        "episode_id": saved_next.get("episode_id"),
                    }
                    ex2 = dict(item.get("extra") or {})
                    ex2["seasonNumber"] = s_num
                    ex2["episodeNumber"] = next_ep
                    item["extra"] = ex2
                    item["progress_sec"] = int(saved_next.get("progress_sec") or 0)
                    item["duration_sec"] = int(saved_next.get("duration_sec") or 0)
                    item["progress_label"] = f"Ep. {next_ep}" if item.get("source") == "anime" else f"S{s_num:02d} E{next_ep:02d}"

                    if unseen == 0:
                        item["has_new_release"] = False
                        item["notify_new_release"] = False
                        item["release_badge"] = ""
                    else:
                        item["release_badge"] = self._format_release_badge(unseen, s_num, int(item.get("known_seasons") or 0))

                    series_status = str(item.get("series_status") or "unknown")
                    if series_status == "completed" and self._all_known_episodes_watched(item):
                        item["watched_state"] = "watched"
                        item["completed_at"] = now
                    elif series_status == "ongoing":
                        item["watched_state"] = "in_progress"
                        item["completed_at"] = None

                item["updated_at"] = now
                self._save()
                updated = True
            else:
                prev_prog = int(item.get("progress_sec") or 0)
                if prog >= 3 or force or reached_end:
                    item["progress_sec"] = prog if (prog > 0 or force) else prev_prog
                    if dur > 0:
                        item["duration_sec"] = dur
                    if reached_end:
                        item["watched_state"] = "watched"
                        item["completed_at"] = now
                        item["progress_label"] = "Visto"
                        item["has_new_release"] = False
                        item["notify_new_release"] = False
                        item["release_badge"] = ""
                    elif item.get("watched_state") == "watched" and prog >= 30 and dur > 0 and not is_media_completed(prog, dur):
                        item["watched_state"] = "in_progress"
                        item["completed_at"] = None
                        item["progress_label"] = ""
                    item["updated_at"] = now
                    self._save()
                    updated = True
            prog_snap = dict(item) if updated else None

        if prog_snap is not None:
            self._notify_sync("upsert", prog_snap)
        res = self.list_all()
        res["updated"] = updated
        return res

    @staticmethod
    def _merge_season_counts(
        fresh: List[Dict[str, int]], previous: Any, title_obj: Dict[str, Any], target_season: int
    ) -> List[Dict[str, int]]:
        """Unisce i conteggi stagione freschi con quelli salvati senza mai ridurli, usando anche la lista episodi caricata."""
        prev_map = {s["number"]: s["episodes_count"] for s in BookmarkManager._normalize_seasons_info(previous)}
        valid = [s["number"] for s in fresh]
        target = target_season if target_season in valid else (valid[-1] if valid else target_season)
        loaded_eps = title_obj.get("episodes") or []
        try:
            loaded_s = int(title_obj.get("current_season") or target)
        except Exception:
            loaded_s = target
        out: List[Dict[str, int]] = []
        for s in fresh:
            cnt = int(s["episodes_count"])
            if s["number"] == target and loaded_s == target and len(loaded_eps) > cnt:
                cnt = len(loaded_eps)
            cnt = max(cnt, int(prev_map.get(s["number"], 0)))
            out.append({"number": s["number"], "episodes_count": cnt})
        return out

    def _refresh_counts_only(self, item: Dict[str, Any]) -> None:
        """Aggiorna i totali episodi di un bookmark senza notifiche, badge o cambi di stato (tracking spento)."""
        bm_id = item.get("id")
        source = item.get("source")
        try:
            if source == "anime" and item.get("slug"):
                if self._au is None:
                    return
                res = self._au.get_episodes(item["slug"])
                ep_count = len((res or {}).get("episodes") or [])
                with self._lock:
                    cur = self._items.get(bm_id)
                    if cur is not None and ep_count > int(cur.get("known_episodes") or 0):
                        cur["known_episodes"] = ep_count
                        self._ensure_episode_fields(cur)
            elif source == "movies_tv" and item.get("slug"):
                if self._sc is None:
                    return
                tid = int(str(item["media_id"]).split(":")[0])
                req_season = max(1, int(item.get("tracked_season") or 1))
                try:
                    detail = self._sc.get_title_detail(tid, item["slug"], season_number=req_season)
                except TypeError:
                    detail = self._sc.get_title_detail(tid, item["slug"])
                title_obj = (detail or {}).get("title") or {}
                if title_obj.get("type") != "tv":
                    return
                fresh = self._normalize_seasons_info(title_obj.get("seasons") or [])
                if not fresh:
                    return
                with self._lock:
                    cur = self._items.get(bm_id)
                    if cur is None:
                        return
                    merged = self._merge_season_counts(fresh, cur.get("seasons_info"), title_obj, req_season)
                    cur["seasons_info"] = merged
                    cur["known_seasons"] = len(merged)
                    self._ensure_episode_fields(cur)
        except Exception:
            pass

    def simulate_new_episode(self, bm_id: str = "", delta: int = 1) -> Dict[str, Any]:
        """Simula l'uscita di nuovi episodi su un bookmark anime/TV per testare a comando le notifiche."""
        now = int(time.time())
        target_id = str(bm_id or "").strip()
        step = max(0, int(delta if delta is not None else 1))
        chosen_title = ""
        with self._lock:
            target = self._items.get(target_id) if target_id else None
            if target is None:
                for it in self._items.values():
                    src = str(it.get("source") or "").lower()
                    cat = str(it.get("category") or "").lower()
                    if src == "anime" or cat in ("anime", "tv"):
                        target = it
                        target_id = str(it.get("id") or "")
                        break
            if target is None:
                return {"ok": False, "error": "Nessun bookmark anime o serie TV trovato da simulare."}
            cur = self._ensure_episode_fields(target)
            w = max(0, int(cur.get("watched_episodes") or 0))
            k = max(w, int(cur.get("known_episodes") or 0)) + step
            if k <= w:
                k = w + 1
            unseen = max(1, k - w)
            s_num = max(1, int(cur.get("tracked_season") or 1))
            cur["known_episodes"] = k
            cur["unseen_episodes"] = unseen
            cur["watched_state"] = "in_progress"
            cur["has_new_release"] = True
            cur["notify_new_release"] = True
            cur["release_badge"] = self._format_release_badge(
                unseen, s_num, int(cur.get("known_seasons") or 0)
            )
            cur["updated_at"] = now
            self._items[target_id] = cur
            chosen_title = str(cur.get("title") or target_id)
            self._save()
        res = self.list_all()
        res["simulated_id"] = target_id
        res["simulated_title"] = chosen_title
        return res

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
                        # Tracking spento: nessuna notifica, ma i totali episodi/stagioni restano aggiornati
                        # (prima questi bookmark non venivano mai ricontrollati e restavano fermi, es. 5/5 con 6 ep).
                        self._refresh_counts_only(item)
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
                                else:
                                    if "watched_episodes" not in cur or cur["watched_episodes"] is None:
                                        cur["watched_episodes"] = 0
                                    self._ensure_episode_fields(cur)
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
                                if cur.get("watched_state") == "watched":
                                    cur["watched_state"] = "in_progress"
                                    cur["completed_at"] = None
                                if is_completed:
                                    cur["series_status"] = "ongoing"
                                    cur["is_ongoing"] = True
                                new_found += 1
                                cur["notify_new_release"] = True

                    elif source == "movies_tv" and item.get("slug"):
                        if self._sc is None:
                            continue
                        tid = int(str(item["media_id"]).split(":")[0])
                        req_season = max(1, int(item.get("tracked_season") or 1))
                        try:
                            detail = self._sc.get_title_detail(tid, item["slug"], season_number=req_season)
                        except TypeError:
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
                            tracked_season = req_season
                            if valid_nums and tracked_season not in valid_nums:
                                tracked_season = valid_nums[-1]
                            loaded_eps = title_obj.get("episodes") or []
                            loaded_s_num = int(title_obj.get("current_season") or tracked_season)
                            season_eps = season_map.get(tracked_season, total_eps)
                            if loaded_s_num == tracked_season and len(loaded_eps) > season_eps:
                                season_eps = len(loaded_eps)
                                for s_entry in seasons_norm:
                                    if s_entry["number"] == tracked_season:
                                        s_entry["episodes_count"] = season_eps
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
                                    # Se sono effettivamente usciti nuovi episodi rispetto a known_eps, notifica sempre (la serie sta ricevendo episodi!)
                                    if cur.get("watched_state") == "watched":
                                        cur["watched_state"] = "in_progress"
                                        cur["completed_at"] = None
                                    if is_completed:
                                        cur["series_status"] = "ongoing"
                                        cur["is_ongoing"] = True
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