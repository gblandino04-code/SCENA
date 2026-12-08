"""Automated test suite for Phase 3: App Manga (browser tracking, cross-site unification, bookmarks & sync).

Verifies:
1. Data-only site registry includes comix.to, asurascans.com (asuracomic.net), mangaunion.com + custom sites.
2. URL & chapter parsing for "12.5", "0", "Extra", and all 3 required sites.
3. Reading thresholds: quick scroll (<0.85 or <25s) does NOT mark chapter as read;
   ratio >= 0.85 AND dwell >= 25s marks read and updates highest chapter monotonically (`max(chapter_num)`).
4. Resume by `img_index` (IntersectionObserver) persists and restores exact image index.
5. Two-level `site_series` + canonical `series` unification (AniList / MangaUpdates / MangaDex)
   merges progress across two different sites (`comix.to` + `asurascans.com`) keeping `max(chapter_num)`.
6. Global cross-site chapter bookmarks & bounded history + remote sync conflict resolution.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backend.config as cfg_mod
from backend.manga_service import (
    MangaService,
    build_injected_tracker_script,
    load_manga_sites_registry,
    parse_chapter_number,
    parse_manga_url,
)


class TestPhase3Manga(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.cfg_path = self.dir / "config.local.json"
        cfg = cfg_mod.migrate_and_validate_config({
            "manga_read_scroll_ratio": 0.85,
            "manga_read_dwell_sec": 25,
            "manga_history_delay_sec": 8,
            "manga_auto_track_saved": True,
            "manga_custom_sites": [{"domain": "mycustommanga.org", "url": "https://mycustommanga.org"}],
        })
        self.cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_1_registry_and_url_chapter_parsing_all_3_sites(self) -> None:
        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", self.cfg_path):
            sites = load_manga_sites_registry()
            ids = {s["id"] for s in sites}
            self.assertTrue({"comix", "asurascans", "mangaunion"}.issubset(ids))
            self.assertTrue(any(s["domain"] == "mycustommanga.org" and s["custom"] for s in sites))

            # Chapter number edge cases ("12.5", "0", "Extra")
            self.assertEqual(parse_chapter_number("12.5"), ("12.5", 12.5))
            self.assertEqual(parse_chapter_number("0"), ("0", 0.0))
            self.assertEqual(parse_chapter_number("Extra"), ("Extra", -1.0))

            p1 = parse_manga_url("https://comix.to/title/solo-leveling/chapter-120.5", sites=sites)
            self.assertEqual(p1["site_id"], "comix")
            self.assertEqual(p1["series_slug"], "solo-leveling")
            self.assertEqual(p1["chapter_text"], "120.5")
            self.assertEqual(p1["chapter_num"], 120.5)
            self.assertTrue(p1["is_chapter"])

            p2 = parse_manga_url("https://asuracomic.net/series/solo-leveling-a1b2c3d4/chapter/125", sites=sites)
            self.assertEqual(p2["site_id"], "asurascans")
            self.assertEqual(p2["chapter_text"], "125")
            self.assertEqual(p2["chapter_num"], 125.0)

            p3 = parse_manga_url("https://mangaunion.com/manga/omniscient-reader/chapter-0", sites=sites)
            self.assertEqual(p3["site_id"], "mangaunion")
            self.assertEqual(p3["chapter_text"], "0")
            self.assertEqual(p3["chapter_num"], 0.0)

            script = build_injected_tracker_script(resume_img_index=7, allowed_hosts=["comix.to"])
            self.assertIn("IntersectionObserver", script)
            self.assertIn("RESUME_IMG_INDEX = 7", script)
            self.assertIn("comix.to", script)

    def test_2_thresholds_monotonic_max_img_index_and_cross_site_unification(self) -> None:
        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", self.cfg_path):
            svc = MangaService(data_dir=self.dir)

            # Track series on Comix.to
            t_res = svc.track_series(url="https://comix.to/title/solo-leveling", title="Solo Leveling", tracked=True)
            sid_comix = t_res["series_id"]

            # Quick accidental scroll (ratio=0.95, dwell=6s < 25s) -> NOT history (<8s), NOT read!
            ev_quick = svc.record_reader_event(
                url="https://comix.to/title/solo-leveling/chapter-120",
                img_index=18,
                total_imgs=20,
                ratio=0.95,
                dwell_sec=6,
            )
            self.assertFalse(ev_quick["history_recorded"])
            self.assertFalse(ev_quick["chapter_marked_read"])
            self.assertFalse(ev_quick["highest_updated"])

            # Valid read (ratio=0.90 >= 0.85 AND dwell=30s >= 25s) -> history + read + highest=120!
            ev_ok = svc.record_reader_event(
                url="https://comix.to/title/solo-leveling/chapter-120",
                img_index=17,
                total_imgs=20,
                ratio=0.90,
                dwell_sec=30,
            )
            self.assertTrue(ev_ok["history_recorded"])
            self.assertTrue(ev_ok["chapter_marked_read"])
            self.assertTrue(ev_ok["highest_updated"])

            # Resume position returns exact img_index=17 (NOT scroll pixels)
            res_pos = svc.get_resume_position("https://comix.to/title/solo-leveling/chapter-120")
            self.assertEqual(res_pos["img_index"], 17)

            # Opening an older chapter (cap 50) does NOT regress highest chapter (remains 120!)
            ev_old = svc.record_reader_event(
                url="https://comix.to/title/solo-leveling/chapter-50",
                img_index=19,
                total_imgs=20,
                ratio=0.95,
                dwell_sec=40,
            )
            self.assertTrue(ev_old["chapter_marked_read"])
            self.assertFalse(ev_old["highest_updated"])
            ov = svc.get_overview()
            lib_entry = next(x for x in ov["library"] if x["series"]["id"] == sid_comix)
            self.assertEqual(lib_entry["progress"]["chapter_num"], 120.0)

            # Unify Comix.to + AsuraScans to the same canonical series (al:105398) -> progress keeps max(120, 128) = 128!
            svc.track_series(url="https://asuracomic.net/series/solo-leveling-a1b2c3d4", title="Solo Leveling", tracked=True)
            svc.record_reader_event(
                url="https://asuracomic.net/series/solo-leveling-a1b2c3d4/chapter/128",
                img_index=24,
                total_imgs=25,
                ratio=0.96,
                dwell_sec=35,
            )
            canonical = {
                "canonical_id": "al:105398",
                "al_id": "105398",
                "title": "Solo Leveling",
                "type": "manhwa",
                "cover_url": "https://s4.anilist.co/solo.jpg",
            }
            svc.link_site_series_to_canonical("comix:solo-leveling", canonical)
            svc.link_site_series_to_canonical("asurascans:solo-leveling-a1b2c3d4", canonical)

            ov2 = svc.get_overview()
            unified = next(x for x in ov2["library"] if x["series"]["id"] == "al:105398")
            self.assertEqual(unified["progress"]["chapter_num"], 128.0)
            self.assertEqual({ss["site_id"] for ss in unified["site_series"]}, {"comix", "asurascans"})

            # Cross-site global chapter bookmarks (Comix + MangaUnion together)
            bm1 = svc.save_chapter_bookmark(url="https://comix.to/title/solo-leveling/chapter-120", img_index=17)["bookmark"]
            bm2 = svc.save_chapter_bookmark(url="https://mangaunion.com/manga/omniscient-reader/chapter-42", img_index=9)["bookmark"]
            ov3 = svc.get_overview()
            self.assertEqual({b["id"] for b in ov3["chapter_bookmarks"]}, {bm1["id"], bm2["id"]})
            svc.remove_chapter_bookmark(bm1["id"])
            self.assertEqual(len(svc.get_overview()["chapter_bookmarks"]), 1)

            # Remote sync merge honors max(chapter_num): remote cap 140 overrides 128, remote cap 99 does NOT regress 140
            svc.merge_remote_sync(
                remote_series=[],
                remote_site_series=[],
                remote_library=[],
                remote_progress=[{"series_id": "al:105398", "chapter_text": "140", "chapter_num": 140.0, "img_index": 5, "ratio": 0.9}],
            )
            self.assertEqual(svc._store["progress"]["al:105398"]["chapter_num"], 140.0)
            svc.merge_remote_sync(
                remote_series=[],
                remote_site_series=[],
                remote_library=[],
                remote_progress=[{"series_id": "al:105398", "chapter_text": "99", "chapter_num": 99.0, "img_index": 5, "ratio": 0.9}],
            )
            self.assertEqual(svc._store["progress"]["al:105398"]["chapter_num"], 140.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
