"""Test automatico Punto 1 — Bookmarks Twitch LIVE mostrati offline (4 casi + verifica reale Twitch)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "modules_src" / "twitch") not in sys.path:
    sys.path.insert(0, str(ROOT / "modules_src" / "twitch"))


class FakeTwitchBundle:
    """Simula TwitchModuleBundle restituito da module_manager.get_adapter('twitch')."""

    def __init__(self, adapter):
        self.adapter = adapter
        self.chat = None


class TestFix1BookmarksTwitch(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        import backend.bookmarks as bm_mod
        import backend.config as cfg_mod

        self._orig_bm_path = bm_mod.BOOKMARKS_PATH
        self._orig_data_dir = bm_mod.DATA_DIR
        self._orig_cfg_path = cfg_mod.LOCAL_CONFIG_PATH

        bm_mod.DATA_DIR = self.tmp_path
        bm_mod.BOOKMARKS_PATH = self.tmp_path / "bookmarks.json"
        cfg_mod.LOCAL_CONFIG_PATH = self.tmp_path / "config.local.json"

    def tearDown(self):
        import backend.bookmarks as bm_mod
        import backend.config as cfg_mod

        bm_mod.BOOKMARKS_PATH = self._orig_bm_path
        bm_mod.DATA_DIR = self._orig_data_dir
        cfg_mod.LOCAL_CONFIG_PATH = self._orig_cfg_path
        self._tmpdir.cleanup()

    def _make_adapter_and_manager(self):
        import twitch_adapter as ta_mod
        import backend.bookmarks as bm_mod

        adapter = ta_mod.TwitchAdapter()
        bundle = FakeTwitchBundle(adapter)
        mgr = bm_mod.BookmarkManager(
            sc_client=lambda: None,
            au_client=lambda: None,
            twitch_client=lambda: bundle,
        )
        return adapter, bundle, mgr

    def test_case_1_and_2_live_and_offline_via_bundle(self):
        """Caso 1 (LIVE) e Caso 2 (OFFLINE): bundle.adapter + _gql restituiscono stato live, started_at, twitch_user_id e offline valido."""
        adapter, _bundle, mgr = self._make_adapter_and_manager()
        mgr.upsert({
            "source": "twitch",
            "media_id": "LiveStreamer",
            "slug": "livestreamer",
            "title": "LiveStreamer",
            "category": "saved",
            "aspect": "16:9",
            "cover_url": "",
            "extra": {},
        })
        mgr.upsert({
            "source": "twitch",
            "media_id": "offlinestreamer",
            "slug": "offlinestreamer",
            "title": "OfflineStreamer",
            "category": "saved",
            "aspect": "16:9",
            "cover_url": "",
            "extra": {},
        })

        def fake_gql(query_or_payload, variables=None, use_auth=False, client_id=None):
            return {
                "data": {
                    "u0": {
                        "id": "111000",
                        "login": "livestreamer",
                        "displayName": "LiveStreamer",
                        "profileImageURL": "https://static-cdn.jtvnw.net/avatar_live.png",
                        "stream": {
                            "id": "9991",
                            "title": "Maratona Ranked",
                            "viewersCount": 4321,
                            "createdAt": "2026-12-07T14:00:00Z",
                            "game": {"displayName": "Just Chatting"},
                        },
                    },
                    "u1": {
                        "id": "222000",
                        "login": "offlinestreamer",
                        "displayName": "OfflineStreamer",
                        "profileImageURL": "https://static-cdn.jtvnw.net/avatar_off.png",
                        "stream": None,
                    },
                }
            }

        with patch.object(adapter, "_gql", side_effect=fake_gql):
            res = mgr.list_all()

        by_id = {it["id"]: it for it in res["items"]}
        live_it = by_id["twitch:LiveStreamer"]
        off_it = by_id["twitch:offlinestreamer"]

        self.assertTrue(live_it.get("twitch_is_live"), "Streamer LIVE non deve risultare offline")
        self.assertEqual(live_it.get("twitch_viewers"), 4321)
        self.assertEqual(live_it.get("twitch_started_at"), "2026-12-07T14:00:00Z")
        self.assertEqual(live_it.get("extra", {}).get("twitch_user_id"), "111000")

        self.assertFalse(off_it.get("twitch_is_live"), "Streamer con stream=None deve risultare offline")
        self.assertFalse(off_it.get("twitch_status_pending", False))
        self.assertFalse(off_it.get("twitch_status_stale", False))
        self.assertEqual(off_it.get("extra", {}).get("twitch_user_id"), "222000")

        # Ordinamento: il canale LIVE viene prima del canale OFFLINE
        ids_order = [it["id"] for it in res["items"]]
        self.assertLess(ids_order.index("twitch:LiveStreamer"), ids_order.index("twitch:offlinestreamer"))

    def test_case_3_casing_and_rename_via_twitch_user_id(self):
        """Caso 3 (Casing + Rinomina): bookmark salvato col vecchio login MixedCase ma con twitch_user_id immutabile."""
        adapter, _bundle, mgr = self._make_adapter_and_manager()
        mgr.upsert({
            "source": "twitch",
            "media_id": "OldChannelName",
            "slug": "OldChannelName",
            "title": "OldChannelName",
            "category": "saved",
            "aspect": "16:9",
            "cover_url": "",
            "extra": {"twitch_user_id": "777888"},
        })

        def fake_gql(query_or_payload, variables=None, use_auth=False, client_id=None):
            q_str = str(query_or_payload)
            self.assertIn('id: "777888"', q_str, "Deve interrogare per user(id: ...) quando twitch_user_id è presente")
            return {
                "data": {
                    "u0": {
                        "id": "777888",
                        "login": "newchannelname",
                        "displayName": "NewChannelName",
                        "profileImageURL": "https://static-cdn.jtvnw.net/avatar_new.png",
                        "stream": {
                            "id": "8882",
                            "title": "Nuovo Nome Live!",
                            "viewersCount": 950,
                            "createdAt": "2026-12-07T15:10:00Z",
                            "game": {"displayName": "Minecraft"},
                        },
                    }
                }
            }

        with patch.object(adapter, "_gql", side_effect=fake_gql):
            res = mgr.list_all()

        it = res["items"][0]
        self.assertTrue(it.get("twitch_is_live"))
        self.assertEqual(it.get("twitch_display_name"), "NewChannelName")
        self.assertEqual(it.get("twitch_viewers"), 950)

    def test_case_4_network_error_never_turns_into_offline(self):
        """Caso 4 (Errore di rete): con cache previa mantiene is_live=True + stale=True; senza cache segna pending=True e non lo sposta in fondo come offline."""
        adapter, _bundle, mgr = self._make_adapter_and_manager()
        mgr.upsert({
            "source": "twitch",
            "media_id": "netstreamer",
            "slug": "netstreamer",
            "title": "NetStreamer",
            "category": "saved",
            "aspect": "16:9",
            "cover_url": "",
            "extra": {},
        })
        mgr.upsert({
            "source": "twitch",
            "media_id": "trulyoffline",
            "slug": "trulyoffline",
            "title": "TrulyOffline",
            "category": "saved",
            "aspect": "16:9",
            "cover_url": "",
            "extra": {},
        })

        # 4a) Errore totale al primo avvio (nessuna cache): entrambi devono risultare pending, NON offline confermati
        with patch.object(adapter, "_gql", side_effect=ConnectionError("DNS failure")), patch.object(
            adapter, "_ensure_engine", side_effect=ConnectionError("DNS failure")
        ):
            res_cold_err = mgr.list_all(force_twitch=True) if "force_twitch" in mgr.list_all.__code__.co_varnames else mgr.list_all()

        by_id_cold = {it["id"]: it for it in res_cold_err["items"]}
        self.assertTrue(
            by_id_cold["twitch:netstreamer"].get("twitch_status_pending"),
            "Su errore di rete a freddo deve esporre twitch_status_pending=True",
        )

        # 4b) Ora un fetch va a buon fine (netstreamer=LIVE, trulyoffline=OFFLINE), poi la rete cade dopo scadenza fresh TTL
        def ok_gql(query_or_payload, variables=None, use_auth=False, client_id=None):
            return {
                "data": {
                    "u0": {
                        "id": "5551",
                        "login": "netstreamer",
                        "displayName": "NetStreamer",
                        "profileImageURL": "https://static-cdn.jtvnw.net/a1.png",
                        "stream": {
                            "id": "1",
                            "title": "Live Prima del Down",
                            "viewersCount": 1200,
                            "createdAt": "2026-12-07T13:00:00Z",
                            "game": {"displayName": "Valorant"},
                        },
                    },
                    "u1": {
                        "id": "5552",
                        "login": "trulyoffline",
                        "displayName": "TrulyOffline",
                        "profileImageURL": "https://static-cdn.jtvnw.net/a2.png",
                        "stream": None,
                    },
                }
            }

        with patch.object(adapter, "_gql", side_effect=ok_gql):
            mgr._enrich_twitch_bookmarks(list(mgr._items.values()), force=True)

        # Simula scadenza del fresh TTL (45s passati, dentro stale TTL 15m) + errore di rete
        mgr._twitch_status_ts -= 45.0
        for entry in mgr._twitch_status_cache.values():
            if isinstance(entry, dict) and "_fetched_at" in entry:
                entry["_fetched_at"] -= 45.0

        with patch.object(adapter, "_gql", side_effect=ConnectionError("Timeout Twitch")), patch.object(
            adapter, "_ensure_engine", side_effect=ConnectionError("Timeout fallback")
        ):
            res_stale = mgr.list_all()

        by_id_stale = {it["id"]: it for it in res_stale["items"]}
        self.assertTrue(by_id_stale["twitch:netstreamer"].get("twitch_is_live"), "Non deve perdere is_live su errore rete entro stale TTL")
        self.assertTrue(by_id_stale["twitch:netstreamer"].get("twitch_status_stale"), "Deve esporre twitch_status_stale=True")

    def test_case_5_gql_error_falls_back_to_get_channels_status_and_schema_v2(self):
        """Caso 5: fallback automatico su eng.get_channels_status() se _gql fallisce + schema config v2 (Tipo A vs Tipo B e reset sezione)."""
        adapter, _bundle, mgr = self._make_adapter_and_manager()
        mgr.upsert({
            "source": "twitch",
            "media_id": "fallbacklive",
            "slug": "fallbacklive",
            "title": "FallbackLive",
            "category": "saved",
            "aspect": "16:9",
            "cover_url": "",
            "extra": {},
        })

        class FakeEngine:
            def get_channels_status(self, logins):
                return [{
                    "login": "fallbacklive",
                    "display_name": "FallbackLive",
                    "avatar_url": "https://static-cdn.jtvnw.net/fb.png",
                    "is_live": True,
                    "viewers": 777,
                    "title": "Live via Engine Fallback",
                    "game": "Counter-Strike",
                }]

        with patch.object(adapter, "_gql", side_effect=RuntimeError("GQL 503")), patch.object(
            adapter, "_ensure_engine", return_value=FakeEngine()
        ):
            res = mgr.list_all(force_twitch=True)

        it = res["items"][0]
        self.assertTrue(it.get("twitch_is_live"))
        self.assertEqual(it.get("twitch_viewers"), 777)
        self.assertEqual(it.get("twitch_stream_title"), "Live via Engine Fallback")

        # Verifica schema v2: migrazione, reset sezione e isolamento Tipo B (nessun token/segreto o Tipo A)
        from backend.config import (
            apply_settings_patch,
            extract_syncable_user_preferences,
            migrate_and_validate_config,
            reset_settings_section,
        )

        cfg = migrate_and_validate_config({"twitch_oauth_token": "SUPER_SECRET", "download_dir": "C:/Privata"})
        apply_settings_patch(cfg, {"bookmarks_twitch_v2": False, "bookmarks_twitch_live_on_top": False})
        self.assertFalse(cfg["bookmarks_twitch_v2"])
        self.assertFalse(cfg["bookmarks_twitch_live_on_top"])

        sync_prefs = extract_syncable_user_preferences(cfg)
        self.assertIn("bookmarks_twitch_live_on_top", sync_prefs)
        self.assertNotIn("bookmarks_twitch_v2", sync_prefs)
        self.assertNotIn("twitch_oauth_token", sync_prefs)
        self.assertNotIn("download_dir", sync_prefs)

        reset_keys = reset_settings_section(cfg, "bookmarks")
        self.assertIn("bookmarks_twitch_v2", reset_keys)
        self.assertTrue(cfg["bookmarks_twitch_v2"])
        self.assertTrue(cfg["bookmarks_twitch_live_on_top"])
        self.assertEqual(cfg["twitch_oauth_token"], "SUPER_SECRET")


if __name__ == "__main__":
    unittest.main(verbosity=2)
