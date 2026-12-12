"""Continua / cronologia / «Imposta capitolo letto» (fix definitivo)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backend.config as cfg_mod
from backend.manga_service import MangaService

BASE = "https://comix.to/title/bastard-swordborne/chapter-"


class TestMangaProgressFix(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.cfg_path = self.dir / "config.local.json"
        cfg = cfg_mod.migrate_and_validate_config({"manga_history_delay_sec": 8, "manga_auto_track_saved": True})
        self.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        self.patch = patch.object(cfg_mod, "LOCAL_CONFIG_PATH", self.cfg_path)
        self.patch.start()
        self.svc = MangaService(data_dir=self.dir)
        self.sid = self.svc.track_series(url="https://comix.to/title/bastard-swordborne", title="Bastard of Swordborne", tracked=True)["series_id"]

    def tearDown(self) -> None:
        self.patch.stop()
        self._tmp.cleanup()

    def _entry(self):
        ov = self.svc.get_overview()
        return next(e for e in ov["library"] if e["series"]["id"] == self.sid)

    def test_close_on_new_chapter_updates_everything(self) -> None:
        self.svc.record_reader_event(url=BASE + "22", img_index=10, total_imgs=10, ratio=1.0, dwell_sec=60, reason="tick")
        self.svc.record_reader_event(url=BASE + "23", img_index=0, total_imgs=10, ratio=0.0, dwell_sec=0, reason="open")
        # evento 'nav' del capitolo lasciato, arrivato in ritardo: non deve riportare l'ultimo letto al 22
        self.svc.record_reader_event(url=BASE + "22", img_index=10, total_imgs=10, ratio=1.0, dwell_sec=60, reason="nav")
        # chiusura dopo pochi secondi sul 23
        self.svc.record_reader_event(url=BASE + "23", img_index=2, total_imgs=10, ratio=0.2, dwell_sec=3, reason="close")
        e = self._entry()
        self.assertEqual(e["last_read"]["chapter_num"], 23.0)
        self.assertTrue(e["last_read"]["url"].endswith("chapter-23"))
        self.assertEqual(e["progress"]["chapter_num"], 23.0)
        hist = self.svc.get_overview()["history"]
        self.assertTrue(any(h["url"].endswith("chapter-23") for h in hist))

    def test_set_progress_forward_and_backward(self) -> None:
        self.svc.record_reader_event(url=BASE + "30", img_index=1, total_imgs=10, ratio=0.3, dwell_sec=10, reason="open")
        self.svc.record_reader_event(url=BASE + "20", img_index=1, total_imgs=10, ratio=0.3, dwell_sec=10, reason="tick")
        res = self.svc.set_series_progress(self.sid, "23")
        self.assertEqual(res["chapter_text"], "23")
        e = next(x for x in res["overview"]["library"] if x["series"]["id"] == self.sid)
        self.assertEqual(e["progress"]["chapter_num"], 23.0)
        self.assertEqual(e["last_read"]["chapter_num"], 23.0)
        res = self.svc.set_series_progress(self.sid, "Capitolo 5")
        e = next(x for x in res["overview"]["library"] if x["series"]["id"] == self.sid)
        self.assertEqual(e["progress"]["chapter_num"], 5.0)
        with self.assertRaises(ValueError):
            self.svc.set_series_progress(self.sid, "abc")
        with self.assertRaises(ValueError):
            self.svc.set_series_progress("inesistente", "3")

    def test_unread_count_after_set(self) -> None:
        self.svc._store["release_checks"][self.sid] = {
            "latest_chapter_num": 124.0, "latest_chapter_text": "124", "latest_chapter_url": "",
            "checked_at": "2026-12-10T10:00:00Z", "source_scope": "global", "latest_chapter_source": "mangaupdates",
        }
        self.svc.set_series_progress(self.sid, "23")
        ri = self._entry()["release_info"]
        self.assertTrue(ri["has_new_chapters"])
        self.assertEqual(ri["unread_count"], 101)

    def test_unread_count_when_only_latest_chapter_is_detected(self) -> None:
        # caso reale: il backend conosce solo il cap. 124 (non i 101 intermedi)
        self.svc._store["release_checks"][self.sid] = {
            "latest_chapter_num": 124.0, "latest_chapter_text": "124", "latest_chapter_url": "https://mangaunion.com/x/chapter-124",
            "checked_at": "2026-12-10T10:00:00Z", "source_scope": "local", "latest_chapter_source": "mangaunion",
            "detected_chapters": {"124": {"chapter_num": 124.0, "url": "https://mangaunion.com/x/chapter-124"}},
        }
        self.svc.set_series_progress(self.sid, "23")
        ri = self._entry()["release_info"]
        self.assertEqual(ri["unread_count"], 101)
        self.svc.set_series_progress(self.sid, "124")
        ri = self._entry()["release_info"]
        self.assertFalse(ri["has_new_chapters"])
        self.assertEqual(ri["unread_count"], 0)


if __name__ == "__main__":
    unittest.main()
