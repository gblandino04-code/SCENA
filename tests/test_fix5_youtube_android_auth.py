"""Test automatico Punto 5 — Android YouTube Auth:
1) TVHTML5 client per Bearer OAuth (mai WEB che genera HTTP 401 UNAUTHENTICATED)
2) X-Goog-AuthUser: 0 + validazione cookie obbligatori (SID o __Secure-1PSID/3PSID + SAPISID)
3) Nessun salvataggio di credenziali non valide o scadute
4) Nessun cookie SOCS fisso iniettato
5) Test connessione con messaggio chiaro ('Cookie incompleto: manca SID') invece di 'HTTP 401'
6) Zero token, cookie o email nei log diagnostici e nelle preferenze cloud."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class FakeHttpResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.content = json.dumps(payload).encode("utf-8")
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class TestFix5YouTubeAndroidAuth(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        import backend.config as cfg_mod

        self._orig_cfg = cfg_mod.LOCAL_CONFIG_PATH
        cfg_mod.LOCAL_CONFIG_PATH = self.tmp_path / "config.local.json"
        cfg_mod.save_local_config({"youtube_diagnostic_logs_enabled": True})

    def tearDown(self):
        import backend.config as cfg_mod

        cfg_mod.LOCAL_CONFIG_PATH = self._orig_cfg
        self._tmpdir.cleanup()

    def test_oauth_bearer_uses_tvhtml5_instead_of_web_preventing_401(self):
        """Simula il comportamento reale Innertube: Bearer token TV su client WEB -> 401; su TVHTML5 -> 200 OK."""
        from backend.youtube_service import YouTubeMobileService

        svc = YouTubeMobileService(store_path=self.tmp_path / "yt_store.json")
        svc._device_flow = {
            "device_code": "dev_123",
            "user_code": "ABCD-EFGH",
            "verification_url": "https://www.google.com/device",
            "expires_at": 9999999999,
            "interval": 5,
        }

        captured_innertube_reqs = []

        def fake_post(url, data=None, json=None, headers=None, timeout=10.0):
            if "oauth2.googleapis.com/token" in url:
                return FakeHttpResponse(200, {
                    "access_token": "ya29.SimulatedSuperSecretTvToken12345",
                    "refresh_token": "1//SimulatedRefreshSecret999",
                    "expires_in": 3600,
                })
            # Innertube endpoint: rifiuta con 401 se un Bearer TV arriva con clientName="WEB" (bug BEFORE), accetta 200 su "TVHTML5"
            captured_innertube_reqs.append({"url": url, "json": json, "headers": dict(headers or {})})
            c_name = ((json or {}).get("context") or {}).get("client", {}).get("clientName")
            if "Bearer " in str((headers or {}).get("Authorization", "")) and c_name == "WEB":
                return FakeHttpResponse(401, {
                    "error": {"code": 401, "status": "UNAUTHENTICATED", "message": "TV OAuth token not valid on WEB client"}
                })
            self.assertEqual(c_name, "TVHTML5")
            self.assertEqual((headers or {}).get("X-YouTube-Client-Name"), "7")
            return FakeHttpResponse(200, {
                "responseContext": {"serviceTrackingParams": [{"params": [{"key": "logged_in", "value": "1"}]}]},
                "actions": [{"openPopupAction": {"popup": {"multiPageMenuRenderer": {"header": {
                    "activeAccountHeaderRenderer": {
                        "accountName": {"simpleText": "Mario Rossi"},
                        "channelHandle": {"simpleText": "@mariorossi"},
                    }
                }}}}}],
            })

        with patch.object(svc._http, "post", side_effect=fake_post):
            poll_res = svc.poll_device_auth()
            subs_res = svc._innertube_post("browse", {"browseId": "FEsubscriptions"}, client_kind="WEB", use_auth=True)

        self.assertEqual(poll_res["status"], "authorized")
        self.assertTrue(poll_res["authenticated"])
        self.assertEqual(poll_res["account_name"], "Mario Rossi")
        self.assertTrue(all(r["json"]["context"]["client"]["clientName"] == "TVHTML5" for r in captured_innertube_reqs))
        self.assertIsInstance(subs_res, dict)

        # Verifica che i log diagnostici NON contengano MAI il token ya29 o il refresh token 1//
        logs_blob = "\n".join(svc.get_diagnostic_logs()["logs"])
        self.assertNotIn("ya29.SimulatedSuperSecretTvToken12345", logs_blob)
        self.assertNotIn("1//SimulatedRefreshSecret999", logs_blob)

    def test_cookie_validation_x_goog_authuser_no_socs_and_never_saves_invalid(self):
        """Rifiuta cookie senza SID (es. document.cookie) senza salvarli su disco; aggiunge X-Goog-AuthUser=0; mai SOCS fisso."""
        from backend.youtube_service import YouTubeMobileService, _build_sapisidhash_headers

        store_file = self.tmp_path / "yt_cookie_store.json"
        svc = YouTubeMobileService(store_path=store_file)

        # 1) Cookie da document.cookie (ha SAPISID ma manca SID / __Secure-1PSID / __Secure-3PSID)
        doc_cookie = "PREF=tz=Europe.Rome; SAPISID=11223344/AABBCCDD"
        with self.assertRaises(ValueError) as ctx:
            svc.login_with_token(doc_cookie)
        self.assertIn("manca SID", str(ctx.exception))
        self.assertFalse(svc.get_auth_status()["authenticated"], "Non deve salvare credenziali incomplete!")
        self.assertFalse(store_file.is_file(), "Non deve scrivere lo store su disco se il cookie è invalido!")

        # 2) Nessun cookie SOCS fisso iniettato negli header
        valid_cookie = "SID=RealSessionSidValue123; __Secure-1PSID=Sec1PsidVal; SAPISID=99887766/FFEEDDCC"
        hdrs = _build_sapisidhash_headers(valid_cookie)
        self.assertEqual(hdrs.get("X-Goog-AuthUser"), "0")
        self.assertNotIn("SOCS=", hdrs.get("Cookie", ""))
        self.assertIn("SAPISIDHASH ", hdrs.get("Authorization", ""))

        # 3) Cookie formalmente completo ma scaduto lato YouTube (logged_in="0"): non viene salvato!
        def fake_expired_post(url, json=None, headers=None, timeout=10.0):
            return FakeHttpResponse(200, {
                "responseContext": {"serviceTrackingParams": [{"params": [{"key": "logged_in", "value": "0"}]}]},
            })

        with patch.object(svc._http, "post", side_effect=fake_expired_post):
            with self.assertRaises(ValueError) as ctx_exp:
                svc.login_with_token(valid_cookie)
            self.assertIn("scaduta", str(ctx_exp.exception).lower())
        self.assertFalse(svc.get_auth_status()["authenticated"])

        # 4) Cookie completo e valido lato YouTube (logged_in="1") + X-Goog-AuthUser="0" verificato -> salvato!
        def fake_valid_post(url, json=None, headers=None, timeout=10.0):
            self.assertEqual((headers or {}).get("X-Goog-AuthUser"), "0")
            return FakeHttpResponse(200, {
                "responseContext": {"serviceTrackingParams": [{"params": [{"key": "logged_in", "value": "1"}]}]},
                "header": {
                    "activeAccountHeaderRenderer": {
                        "accountName": {"simpleText": "Utente Android"},
                        "email": {"simpleText": "privata.utente@gmail.com"},
                    }
                },
            })

        with patch.object(svc._http, "post", side_effect=fake_valid_post):
            st = svc.login_with_token(valid_cookie)
            self.assertTrue(st["authenticated"])
            t_res = svc.test_connection()
            self.assertTrue(t_res["valid"])
            self.assertIn("Utente Android", t_res["message"])

        # 5) Verifica test_connection su cookie salvato corrotto in passato -> messaggio chiaro 'manca SID', mai 'HTTP 401'
        svc._store["auth"]["cookie"] = doc_cookie
        t_broken = svc.test_connection()
        self.assertFalse(t_broken["valid"])
        self.assertEqual(t_broken["error_code"], "MISSING_SID")
        self.assertIn("Cookie incompleto: manca SID", t_broken["message"])

        # 6) Verifica zero fughe nei log diagnostici (né cookie SID/SAPISID né email)
        logs_blob = "\n".join(svc.get_diagnostic_logs()["logs"])
        self.assertNotIn("RealSessionSidValue123", logs_blob)
        self.assertNotIn("99887766/FFEEDDCC", logs_blob)
        self.assertNotIn("privata.utente@gmail.com", logs_blob)

    def test_logged_in_home_never_falls_back_to_anonymous_generic_feed(self):
        """Se l'utente è loggato, un errore/vuoto su FEwhat_to_watch riprova autenticato e NON ricade MAI sulla home generica anonima."""
        from backend.youtube_service import YouTubeMobileService

        store_file = self.tmp_path / "yt_home_auth_store.json"
        svc = YouTubeMobileService(store_path=store_file)
        svc._is_authenticated = lambda: True  # type: ignore[method-assign]
        anon_called = {"count": 0}
        auth_attempts = {"count": 0}

        def fake_get_home(tab: str = "videos"):
            anon_called["count"] += 1
            return {"ok": True, "tab": tab, "videos": [{"id": "GENERIC_ANON_VID"}], "posts": []}

        def fake_post_fail(*args, **kwargs):
            auth_attempts["count"] += 1
            raise RuntimeError("transient network timeout")

        svc.get_home = fake_get_home  # type: ignore[method-assign]
        svc._innertube_post = fake_post_fail  # type: ignore[method-assign]

        res = svc.get_recommended_home(tab="videos")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "YOUTUBE_AUTH_HOME_FAILED")
        self.assertEqual(auth_attempts["count"], 2)  # 1o tentativo + 1 retry autenticato
        self.assertEqual(anon_called["count"], 0)    # MAI fallback alla Home generica anonima!

        # Solo se NON loggato usa la Home generica anonima
        svc._is_authenticated = lambda: False  # type: ignore[method-assign]
        res_guest = svc.get_recommended_home(tab="videos")
        self.assertTrue(res_guest["ok"])
        self.assertEqual(anon_called["count"], 1)
        self.assertEqual(res_guest["videos"][0]["id"], "GENERIC_ANON_VID")


if __name__ == "__main__":
    unittest.main(verbosity=2)
