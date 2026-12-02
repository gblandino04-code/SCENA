"""Test offline per WatchHistoryManager (cronologia per app, episodi, VOD Twitch, toggle per app, pulizia)."""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import config as cfg_mod
from backend.watch_history import WatchHistoryManager


def test_watch_history_per_app_and_toggles() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="scena_hist_test_"))
    orig_cfg_path = cfg_mod.LOCAL_CONFIG_PATH
    try:
        cfg_mod.LOCAL_CONFIG_PATH = tmp / "config.local.json"
        hm = WatchHistoryManager(history_path=tmp / "watch_history.json")

        # 1) Twitch: Live e VOD distinti
        r_live = hm.record({
            "source": "twitch",
            "media_id": "dario_moccia",
            "title": "Live serale",
            "subtitle": "Dario Moccia · Just Chatting",
        })
        r_vod = hm.record({
            "source": "twitch",
            "media_id": "dario_moccia",
            "vod_id": "22334455",
            "title": "Maratona VOD",
            "progress_sec": 620,
            "duration_sec": 7200,
        })
        assert r_live["recorded"] is True and r_vod["recorded"] is True
        tw_items = hm.list_items("twitch")["items"]
        assert len(tw_items) == 2
        assert {it["kind"] for it in tw_items} == {"live", "vod"}

        # 2) Anime: episodi separati (ep 1 e ep 2 dello stesso anime restano entrambi)
        hm.record({
            "source": "anime",
            "media_id": "naruto:1",
            "slug": "naruto",
            "title": "Naruto",
            "episode_number": 1,
            "lang": "SUB_ITA",
            "progress_sec": 420,
            "duration_sec": 1440,
        })
        hm.record({
            "source": "anime",
            "media_id": "naruto:2",
            "slug": "naruto",
            "title": "Naruto",
            "episode_number": 2,
            "lang": "SUB_ITA",
            "progress_sec": 180,
            "duration_sec": 1440,
        })
        an_items = hm.list_items("anime")["items"]
        assert len(an_items) == 2
        assert {it["episode_number"] for it in an_items} == {1, 2}

        # 3) Film & Serie TV: film + episodi S01E01 e S01E02 separati
        hm.record({
            "source": "movies_tv",
            "media_id": "101",
            "media_type": "movie",
            "title": "Inception",
            "progress_sec": 1200,
            "duration_sec": 8880,
        })
        hm.record({
            "source": "movies_tv",
            "media_id": "202",
            "media_type": "tv",
            "title": "Breaking Bad",
            "season_number": 1,
            "episode_number": 1,
            "episode_id": 5001,
            "progress_sec": 900,
            "duration_sec": 3400,
        })
        hm.record({
            "source": "movies_tv",
            "media_id": "202",
            "media_type": "tv",
            "title": "Breaking Bad",
            "season_number": 1,
            "episode_number": 2,
            "episode_id": 5002,
            "progress_sec": 300,
            "duration_sec": 2900,
        })
        mv_items = hm.list_items("movies_tv")["items"]
        assert len(mv_items) == 3
        assert sum(1 for x in mv_items if x["kind"] == "movie") == 1
        assert sum(1 for x in mv_items if x["kind"] == "episode") == 2

        # 4) Disabilita cronologia solo per anime -> anime non registra, twitch sì
        cfg = cfg_mod.load_local_config()
        cfg["history_enabled"]["anime"] = False
        cfg_mod.save_local_config(cfg)

        r_disabled = hm.record({
            "source": "anime",
            "media_id": "naruto:3",
            "slug": "naruto",
            "title": "Naruto",
            "episode_number": 3,
        })
        assert r_disabled["recorded"] is False and r_disabled["disabled"] is True
        assert len(hm.list_items("anime")["items"]) == 2

        r_tw2 = hm.record({
            "source": "twitch",
            "media_id": "other_streamer",
            "title": "Altra live",
        })
        assert r_tw2["recorded"] is True
        assert len(hm.list_items("twitch")["items"]) == 3

        # 5) Verifica sizes_bytes per app e totale + cancellazione singola app e totale
        all_res = hm.list_items("")
        assert all_res["sizes_bytes"]["twitch"] > 0
        assert all_res["sizes_bytes"]["anime"] > 0
        assert all_res["sizes_bytes"]["movies_tv"] > 0
        assert all_res["sizes_bytes"]["total"] == (
            all_res["sizes_bytes"]["twitch"]
            + all_res["sizes_bytes"]["anime"]
            + all_res["sizes_bytes"]["movies_tv"]
        )

        hm.clear("anime")
        assert len(hm.list_items("anime")["items"]) == 0
        assert hm.list_items("")["sizes_bytes"]["anime"] == 0
        assert len(hm.list_items("movies_tv")["items"]) == 3

        hm.clear("")
        assert hm.list_items("")["counts"]["total"] == 0
        assert hm.list_items("")["sizes_bytes"]["total"] == 0
    finally:
        cfg_mod.LOCAL_CONFIG_PATH = orig_cfg_path
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_watch_history_per_app_and_toggles()
    print("ALL_WATCH_HISTORY_TESTS_PASSED")
