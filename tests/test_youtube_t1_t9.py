"""Test YouTube T1-T9: parser tileRenderer, feed_state, auth expired, tab vuote, device flow persistente, parita' copie.

NB: le fixture in tests/fixtures/youtube/ sono SINTETICHE (costruite dalla struttura dei renderer Innertube
gia' gestiti dai parser), non catture reali sanitizzate.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIX = ROOT / "tests" / "fixtures" / "youtube"


def load_fix(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.content = json.dumps(payload).encode("utf-8")
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class TestYouTubeT1T9(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        import backend.config as cfg_mod

        self._orig_cfg = cfg_mod.LOCAL_CONFIG_PATH
        cfg_mod.LOCAL_CONFIG_PATH = self.tmp / "config.local.json"
        from backend.youtube_service import YouTubeMobileService

        self.svc = YouTubeMobileService(store_path=self.tmp / "yt_store.json")

    def tearDown(self):
        import backend.config as cfg_mod

        cfg_mod.LOCAL_CONFIG_PATH = self._orig_cfg
        self._tmp.cleanup()

    def _logged_in(self):
        self.svc._is_authenticated = lambda: True  # type: ignore[assignment]

    # ---- T1 ----
    def test_tv_fixture_parses_videos_and_continuation(self):
        from backend.youtube_service import _extract_videos_and_continuation

        vids, cont = _extract_videos_and_continuation(load_fix("tv_logged_in"))
        self.assertGreaterEqual(len(vids), 1)
        self.assertTrue(cont)
        self.assertTrue(any(v["id"] == "TvVid000001" for v in vids))

    def test_web_fixture_parses_videos_and_continuation(self):
        from backend.youtube_service import _extract_videos_and_continuation

        vids, cont = _extract_videos_and_continuation(load_fix("web_logged_in"))
        self.assertGreaterEqual(len(vids), 1)
        self.assertTrue(cont)

    # ---- T2 ----
    def test_logged_in_home_ok_from_tv_fixture(self):
        self._logged_in()
        with patch.object(self.svc, "_innertube_post", return_value=load_fix("tv_logged_in")):
            res = self.svc.get_recommended_home("videos")
        self.assertTrue(res["ok"])
        self.assertEqual(res["feed_state"], "ok")
        self.assertGreaterEqual(len(res["videos"]), 1)

    def test_empty_feed_state_empty_no_fallback(self):
        self._logged_in()
        calls = {"n": 0}

        def fake_post(endpoint, body, **kw):
            calls["n"] += 1
            self.assertEqual(endpoint, "browse")
            self.assertEqual(body.get("browseId"), "FEwhat_to_watch")
            return load_fix("empty_feed")

        with patch.object(self.svc, "_innertube_post", side_effect=fake_post):
            res = self.svc.get_recommended_home("videos")
        self.assertTrue(res["ok"])
        self.assertEqual(res["feed_state"], "empty")
        self.assertEqual(res["videos"], [])
        self.assertEqual(calls["n"], 1)

    def test_empty_live_tab_does_not_mix_types(self):
        self._logged_in()
        with patch.object(self.svc, "_innertube_post", return_value=load_fix("tv_logged_in")):
            res = self.svc.get_recommended_home("live")
        self.assertTrue(res["ok"])
        self.assertEqual(res["videos"], [])
        self.assertEqual(res["feed_state"], "ok")

    def test_filter_by_tab_has_no_all_videos_fallback(self):
        vids = [{"id": "a"}, {"id": "b", "is_short": True}]
        self.assertEqual(self.svc._filter_by_tab(vids, "live"), [])
        self.assertEqual([v["id"] for v in self.svc._filter_by_tab(vids, "shorts")], ["b"])

    def test_auth_expired_no_retry(self):
        self._logged_in()
        calls = {"n": 0}

        def fake_post(*a, **k):
            calls["n"] += 1
            raise RuntimeError("HTTP 401 UNAUTHENTICATED")

        with patch.object(self.svc, "_innertube_post", side_effect=fake_post):
            res = self.svc.get_recommended_home("videos")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "YOUTUBE_AUTH_EXPIRED")
        self.assertTrue(res["auth_required"])
        self.assertFalse(res["retryable"])
        self.assertEqual(calls["n"], 1)

    def test_logged_in_zero_flag_is_auth_expired(self):
        self._logged_in()
        payload = {"responseContext": {"serviceTrackingParams": [{"params": [{"key": "logged_in", "value": "0"}]}]}}
        with patch.object(self.svc, "_innertube_post", return_value=payload):
            res = self.svc.get_recommended_home("videos")
        self.assertEqual(res["error_code"], "YOUTUBE_AUTH_EXPIRED")

    def test_transient_error_single_retry(self):
        self._logged_in()
        calls = {"n": 0}

        def fake_post(*a, **k):
            calls["n"] += 1
            raise RuntimeError("transient network timeout")

        with patch.object(self.svc, "_innertube_post", side_effect=fake_post), patch("time.sleep"):
            res = self.svc.get_recommended_home("videos")
        self.assertEqual(res["error_code"], "YOUTUBE_AUTH_HOME_FAILED")
        self.assertTrue(res["retryable"])
        self.assertEqual(calls["n"], 2)

    # ---- T3 ----
    def test_anonymous_home_is_paginated_and_has_no_trending(self):
        self.svc._is_authenticated = lambda: False  # type: ignore[assignment]
        seen_browse = []

        def fake_post(endpoint, body, **kw):
            if endpoint == "browse":
                seen_browse.append(body.get("browseId"))
                return load_fix("anonymous")
            return load_fix("anonymous")

        with patch.object(self.svc, "_innertube_post", side_effect=fake_post), patch.object(
            self.svc, "_fetch_anon_visitor_data", return_value="VD"
        ):
            res = self.svc.get_recommended_home("videos")
        self.assertTrue(res["ok"])
        self.assertTrue(res["has_more"])
        self.assertTrue(res["continuation"])
        self.assertNotIn("FEtrending", seen_browse)

    def test_no_fixed_socs_in_source(self):
        src = (ROOT / "backend" / "youtube_service.py").read_text(encoding="utf-8")
        self.assertNotIn("SOCS=", src)

    # ---- T7 ----
    def test_device_flow_persisted_survives_restart(self):
        from backend.youtube_service import YouTubeMobileService

        def fake_post(url, data=None, json=None, headers=None, timeout=10.0):
            return FakeResp(200, {
                "device_code": "dev_x",
                "user_code": "ABCD-EFGH",
                "verification_url": "https://www.google.com/device",
                "expires_in": 900,
                "interval": 5,
            })

        with patch.object(self.svc._http, "post", side_effect=fake_post):
            started = self.svc.start_device_auth()
        self.assertTrue(started.get("ok"), started)
        svc2 = YouTubeMobileService(store_path=self.tmp / "yt_store.json")
        with patch.object(svc2._http, "post", return_value=FakeResp(200, {"error": "authorization_pending"})):
            res = svc2.poll_device_auth()
        self.assertEqual(res["status"], "pending")

    def test_poll_idle_without_flow(self):
        self.assertEqual(self.svc.poll_device_auth()["status"], "idle")

    def test_expired_refresh_failure_not_stale_token(self):
        oauth = {"access_token": "ya29.old", "refresh_token": "1//r", "expires_at": 1, "client_id": "c", "client_secret": "s"}
        with patch.object(self.svc._http, "post", return_value=FakeResp(400, {"error": "invalid_grant"})):
            tok = self.svc._ensure_fresh_oauth_token(oauth)
        self.assertEqual(tok, "")
        self.assertIs(self.svc._auth_valid_state, False)

    # ---- T9 ----
    def test_service_copies_identical(self):
        paths = [
            ROOT / "backend" / "youtube_service.py",
            ROOT / "modules_src" / "youtube" / "youtube_service.py",
            ROOT / "android" / "app" / "src" / "main" / "python" / "backend" / "youtube_service.py",
        ]
        hashes = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        self.assertEqual(len(set(hashes.values())), 1, hashes)
        js = [ROOT / "electron" / "youtube_service.js", ROOT / "modules_src" / "youtube" / "youtube_service.js"]
        jh = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in js}
        self.assertEqual(len(set(jh.values())), 1, jh)
        self.assertFalse((ROOT / "modules_src" / "youtube" / "youtube_service.js.bak").exists())

    def test_manifest_version_matches_service(self):
        from backend.youtube_service import SERVICE_VERSION

        mf = json.loads((ROOT / "modules_src" / "youtube" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf["version"], SERVICE_VERSION)

    def test_device_auth_succeeds_when_account_menu_returns_http_400(self):
        """Android Device Flow: account/account_menu spesso risponde HTTP 400 su TVHTML5, non deve bloccare il login."""
        self.svc._device_flow = {
            "device_code": "dev_400",
            "user_code": "WXYZ-1234",
            "verification_url": "https://www.google.com/device",
            "expires_at": 9999999999,
            "interval": 5,
            "client_id": "cid",
            "client_secret": "csec",
            "token_url": "https://oauth2.googleapis.com/token",
        }

        def fake_post(url, data=None, json=None, headers=None, timeout=10.0):
            if "oauth2.googleapis.com/token" in url:
                return FakeResp(200, {
                    "access_token": "ya29.ValidTvToken400Case",
                    "refresh_token": "1//RefreshTv400Case",
                    "expires_in": 3600,
                })
            if "account/account_menu" in url:
                return FakeResp(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT"}})
            if "account/accounts_list" in url:
                return FakeResp(400, {"error": {"code": 400}})
            return FakeResp(200, {
                "responseContext": {"serviceTrackingParams": [{"params": [{"key": "logged_in", "value": "1"}]}]},
                "contents": {},
            })

        def fake_get(url, headers=None, timeout=6.0):
            if "youtube/v3/channels" in url:
                return FakeResp(200, {"items": [{"snippet": {"title": "Canale Test", "customUrl": "@canaletest"}}]})
            return FakeResp(404, {})

        with patch.object(self.svc._http, "post", side_effect=fake_post), patch.object(
            self.svc._http, "get", side_effect=fake_get
        ):
            res = self.svc.poll_device_auth()

        self.assertEqual(res["status"], "authorized", res)
        self.assertTrue(res["authenticated"])
        self.assertEqual(res["account_name"], "Canale Test")
        self.assertEqual(res["account_handle"], "@canaletest")

    def test_server_youtube_log_uses_stderr_preserving_stdout_handshake(self):
        """Windows startup: server._log_youtube_impl non deve mai scrivere su stdout (riservato al JSON handshake)."""
        import contextlib
        import io
        from backend.server import ScenaBackendServer

        dummy = ScenaBackendServer.__new__(ScenaBackendServer)
        dummy._yt_active_desc = ""
        dummy._yt_override_ver = ""
        dummy._yt_override_svc = None
        dummy._yt_Core = self.svc
        dummy.module_manager = type(
            "MM",
            (),
            {"get_active_dir": lambda *_: None, "get_manifest": lambda *_: None},
        )()

        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            _ = dummy.youtube_mobile

        self.assertEqual(out_buf.getvalue(), "")
        self.assertIn("[SCENA][YouTube] active=core", err_buf.getvalue())
        self.assertEqual(
            hashlib.sha256((ROOT / "backend" / "server.py").read_bytes()).hexdigest(),
            hashlib.sha256(
                (ROOT / "android" / "app" / "src" / "main" / "python" / "backend" / "server.py").read_bytes()
            ).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
