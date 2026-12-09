"""Automated test suite for Phase 2: Account SCENA + Cloud Sync + RLS + Secure Token Store.

Covers:
1. Windows DPAPI encryption round-trip (SecureTokenStore) — zero plaintext tokens on disk.
2. Hard service_role key block (assert_not_service_role_key).
3. Static SQL audit of supabase/migrations/001_scena_account_and_sync.sql (RLS + FORCE RLS + server updated_at + cascade).
4. Simulated Supabase Auth + PostgREST server enforcing exact `auth.uid() = user_id` RLS policies:
   - Register, login, anti-enumeration OTP recovery, OTP confirm, global logout, cascade delete_my_account('ELIMINA').
   - Strict cross-user RLS isolation (User A cannot read, insert, or overwrite User B's rows).
   - Paused Supabase Free project (>7d inactivity HTTP 540) clear detection.
5. First-login bidirectional merge, bookmarks.before_cloud_merge.json backup & 1-click restore,
   offline outbox persistence, tombstone propagation (`deleted_at`), LWW metadata + `max()` monotonic progress,
   Tipo B vs Tipo A settings isolation, and zero token/cookie/credential/local-path leakage.
"""

from __future__ import annotations

import base64
import copy
import datetime
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import backend.bookmarks as bm_mod
import backend.config as cfg_mod
from backend.account_sync import (
    ANTI_ENUMERATION_RECOVERY_MSG,
    AccountSyncError,
    AccountSyncManager,
    assert_not_service_role_key,
    compute_canonical_bookmark_id,
)
from backend.bookmarks import BookmarkManager
from backend.secure_token_store import SecureTokenStore


def _make_jwt(payload: Dict[str, Any]) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    bdy = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{hdr}.{bdy}.fakesig"


class FakeHTTPResponse:
    def __init__(self, status_code: int, body: Any = None) -> None:
        self.status_code = status_code
        if body is None:
            self.content = b""
            self.text = ""
        elif isinstance(body, str):
            self.text = body
            self.content = body.encode("utf-8")
        else:
            self.text = json.dumps(body, ensure_ascii=False)
            self.content = self.text.encode("utf-8")

    def json(self) -> Any:
        return json.loads(self.text) if self.text else {}


class SimulatedSupabaseServerSession:
    """In-memory Supabase GoTrue Auth + PostgREST simulator enforcing `auth.uid() = user_id` RLS & server clock `updated_at`."""

    def __init__(self) -> None:
        self.paused = False
        self.offline = False
        self._clock = 1796600000.0
        self.users: Dict[str, Dict[str, Any]] = {}  # email -> {id, email, password}
        self.tokens: Dict[str, str] = {}  # access_token -> user_id
        self.refresh_tokens: Dict[str, str] = {}  # refresh_token -> user_id
        self.otps: Dict[str, str] = {}  # email -> numeric_code
        self.bookmarks_table: Dict[tuple[str, str], Dict[str, Any]] = {}
        self.user_prefs_table: Dict[str, Dict[str, Any]] = {}
        self.global_logout_calls: List[str] = []

    def _next_server_iso(self) -> str:
        self._clock += 1.0
        return datetime.datetime.fromtimestamp(self._clock, tz=datetime.timezone.utc).isoformat().replace("+00:00", "Z")

    def _uid_from_headers(self, headers: Optional[Dict[str, str]]) -> Optional[str]:
        auth = str((headers or {}).get("Authorization") or "")
        if auth.startswith("Bearer "):
            tok = auth[7:].strip()
            return self.tokens.get(tok)
        return None

    def get(self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 10.0) -> FakeHTTPResponse:
        return self.request("GET", url, json=None, headers=headers, timeout=timeout)

    def post(self, url: str, json: Any = None, headers: Optional[Dict[str, str]] = None, timeout: float = 10.0) -> FakeHTTPResponse:
        return self.request("POST", url, json=json, headers=headers, timeout=timeout)

    def request(
        self,
        method: str,
        url: str,
        json: Any = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 10.0,
    ) -> FakeHTTPResponse:
        if self.offline:
            raise ConnectionError("Network unreachable (simulated offline mode)")
        if self.paused:
            return FakeHTTPResponse(540, {"message": "Project is paused due to inactivity"})

        parsed = urllib.parse.urlsplit(url)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        method = method.upper()

        # --- GoTrue Auth ---
        if path == "/auth/v1/signup" and method == "POST":
            email = str((json or {}).get("email") or "").strip().lower()
            pw = str((json or {}).get("password") or "")
            if email in self.users:
                return FakeHTTPResponse(400, {"msg": "User already registered"})
            uid = f"00000000-0000-4000-8000-{len(self.users) + 1:012d}"
            self.users[email] = {"id": uid, "email": email, "password": pw}
            atok = f"atok_{uid}_{int(self._clock)}"
            rtok = f"rtok_{uid}_{int(self._clock)}"
            self.tokens[atok] = uid
            self.refresh_tokens[rtok] = uid
            return FakeHTTPResponse(200, {
                "access_token": atok,
                "refresh_token": rtok,
                "expires_in": 3600,
                "user": {"id": uid, "email": email},
            })

        if path == "/auth/v1/token" and method == "POST":
            grant = (qs.get("grant_type") or [""])[0]
            if grant == "password":
                email = str((json or {}).get("email") or "").strip().lower()
                pw = str((json or {}).get("password") or "")
                u = self.users.get(email)
                if not u or u["password"] != pw:
                    return FakeHTTPResponse(400, {"error_description": "Invalid login credentials"})
                uid = u["id"]
                self._clock += 1
                atok = f"atok_{uid}_{int(self._clock)}"
                rtok = f"rtok_{uid}_{int(self._clock)}"
                self.tokens[atok] = uid
                self.refresh_tokens[rtok] = uid
                return FakeHTTPResponse(200, {
                    "access_token": atok,
                    "refresh_token": rtok,
                    "expires_in": 3600,
                    "user": {"id": uid, "email": email},
                })
            if grant == "refresh_token":
                rtok = str((json or {}).get("refresh_token") or "")
                uid = self.refresh_tokens.pop(rtok, None)
                if not uid:
                    return FakeHTTPResponse(400, {"error_description": "Invalid Refresh Token: Already Used"})
                email = next((u["email"] for u in self.users.values() if u["id"] == uid), "")
                self._clock += 1
                new_atok = f"atok_{uid}_{int(self._clock)}"
                new_rtok = f"rtok_{uid}_{int(self._clock)}"
                self.tokens[new_atok] = uid
                self.refresh_tokens[new_rtok] = uid
                return FakeHTTPResponse(200, {
                    "access_token": new_atok,
                    "refresh_token": new_rtok,
                    "expires_in": 3600,
                    "user": {"id": uid, "email": email},
                })

        if path == "/auth/v1/recover" and method == "POST":
            email = str((json or {}).get("email") or "").strip().lower()
            if email in self.users:
                self.otps[email] = "482915"
            # Anti-enumeration: GoTrue returns 200 empty JSON for both existing and non-existing emails
            return FakeHTTPResponse(200, {})

        if path == "/auth/v1/verify" and method == "POST":
            email = str((json or {}).get("email") or "").strip().lower()
            code = str((json or {}).get("token") or "").strip()
            if self.otps.get(email) != code or email not in self.users:
                return FakeHTTPResponse(400, {"msg": "Token has expired or is invalid"})
            # Single-use OTP consumption
            self.otps.pop(email, None)
            u = self.users[email]
            self._clock += 1
            atok = f"atok_rec_{u['id']}_{int(self._clock)}"
            rtok = f"rtok_rec_{u['id']}_{int(self._clock)}"
            self.tokens[atok] = u["id"]
            self.refresh_tokens[rtok] = u["id"]
            return FakeHTTPResponse(200, {
                "access_token": atok,
                "refresh_token": rtok,
                "expires_in": 3600,
                "user": {"id": u["id"], "email": email},
            })

        if path == "/auth/v1/user" and method == "PUT":
            uid = self._uid_from_headers(headers)
            if not uid:
                return FakeHTTPResponse(401, {"msg": "Unauthorized"})
            for u in self.users.values():
                if u["id"] == uid:
                    if "password" in (json or {}):
                        u["password"] = str(json["password"])
                    return FakeHTTPResponse(200, {"id": uid, "email": u["email"]})
            return FakeHTTPResponse(404, {"msg": "User not found"})

        if path == "/auth/v1/logout" and method == "POST":
            uid = self._uid_from_headers(headers)
            scope = (qs.get("scope") or ["local"])[0]
            if uid and scope == "global":
                self.global_logout_calls.append(uid)
                self.tokens = {k: v for k, v in self.tokens.items() if v != uid}
                self.refresh_tokens = {k: v for k, v in self.refresh_tokens.items() if v != uid}
            elif uid:
                auth = str((headers or {}).get("Authorization") or "")[7:].strip()
                self.tokens.pop(auth, None)
            return FakeHTTPResponse(204)

        # --- PostgREST + RLS (`auth.uid() = user_id`) ---
        auth_uid = self._uid_from_headers(headers)
        if not auth_uid:
            return FakeHTTPResponse(401, {"message": "JWT expired or missing"})

        if path == "/rest/v1/rpc/delete_my_account" and method == "POST":
            # ON DELETE CASCADE across auth.users, bookmarks, user_preferences
            self.users = {em: u for em, u in self.users.items() if u["id"] != auth_uid}
            self.bookmarks_table = {k: v for k, v in self.bookmarks_table.items() if k[0] != auth_uid}
            self.user_prefs_table.pop(auth_uid, None)
            self.tokens = {k: v for k, v in self.tokens.items() if v != auth_uid}
            self.refresh_tokens = {k: v for k, v in self.refresh_tokens.items() if v != auth_uid}
            return FakeHTTPResponse(200, {"ok": True, "deleted_user_id": auth_uid})

        if path == "/rest/v1/bookmarks":
            if method == "GET":
                # RLS USING (auth.uid() = user_id)
                rows = [copy.deepcopy(r) for (r_uid, _cid), r in self.bookmarks_table.items() if r_uid == auth_uid]
                if "user_id" in qs:
                    f_val = qs["user_id"][0]
                    if f_val.startswith("eq."):
                        target_uid = f_val[3:]
                        rows = [r for r in rows if r["user_id"] == target_uid]
                if "updated_at" in qs:
                    u_val = qs["updated_at"][0]
                    if u_val.startswith("gt."):
                        cursor = u_val[3:]
                        rows = [r for r in rows if str(r.get("updated_at") or "") > cursor]
                rows.sort(key=lambda r: str(r.get("updated_at") or ""))
                return FakeHTTPResponse(200, rows)

            if method == "POST":
                incoming = json if isinstance(json, list) else [json]
                saved: List[Dict[str, Any]] = []
                for row in incoming:
                    # RLS WITH CHECK (auth.uid() = user_id)
                    if str(row.get("user_id") or "") != auth_uid:
                        return FakeHTTPResponse(403, {"message": "new row violates row-level security policy for table \"bookmarks\""})
                    rec = copy.deepcopy(row)
                    # Trigger trg_bookmarks_updated_at sets server clock updated_at
                    rec["updated_at"] = self._next_server_iso()
                    self.bookmarks_table[(auth_uid, str(rec["canonical_id"]))] = rec
                    saved.append(copy.deepcopy(rec))
                return FakeHTTPResponse(201, saved)

        if path == "/rest/v1/user_preferences":
            if method == "GET":
                # RLS USING (auth.uid() = user_id)
                own = self.user_prefs_table.get(auth_uid)
                rows = [copy.deepcopy(own)] if own else []
                if "user_id" in qs and qs["user_id"][0].startswith("eq."):
                    req_uid = qs["user_id"][0][3:]
                    rows = [r for r in rows if r["user_id"] == req_uid]
                return FakeHTTPResponse(200, rows)

            if method == "POST":
                incoming = json if isinstance(json, list) else [json]
                for row in incoming:
                    if str(row.get("user_id") or "") != auth_uid:
                        return FakeHTTPResponse(403, {"message": "new row violates row-level security policy for table \"user_preferences\""})
                    rec = {
                        "user_id": auth_uid,
                        "prefs": copy.deepcopy(row.get("prefs") or {}),
                        "updated_at": self._next_server_iso(),
                    }
                    self.user_prefs_table[auth_uid] = rec
                return FakeHTTPResponse(201, [copy.deepcopy(self.user_prefs_table[auth_uid])])

        return FakeHTTPResponse(404, {"message": f"Unknown route {method} {path}"})


class TestPhase2AccountSyncAndRLS(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.anon_jwt = _make_jwt({"role": "anon", "iss": "supabase"})
        self.service_jwt = _make_jwt({"role": "service_role", "iss": "supabase"})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_env(self, subdir: str, server: SimulatedSupabaseServerSession) -> tuple[BookmarkManager, AccountSyncManager, Path]:
        d = self.base / subdir
        d.mkdir(parents=True, exist_ok=True)
        cfg_path = d / "config.local.json"
        bm_path = d / "bookmarks.json"
        cfg_data = cfg_mod.migrate_and_validate_config({
            "supabase_url": "https://testproj.supabase.co",
            "supabase_anon_key": self.anon_jwt,
            "sync_auto_enabled": False,  # deterministic manual sync calls in test
            "sport_default_filter": "italy",
            "theme": "dark",
            "download_dir": r"C:\Users\ExampleUser\Downloads\SCENA",
            "twitch_playback_profile": "stable_anti_ad",
        })
        cfg_path.write_text(json.dumps(cfg_data, indent=2), encoding="utf-8")
        with patch.object(bm_mod, "DATA_DIR", d), patch.object(bm_mod, "BOOKMARKS_PATH", bm_path):
            bm = BookmarkManager(None, None)
        mgr = AccountSyncManager(bookmark_manager=bm, data_dir=d, http_session=server)  # type: ignore[arg-type]
        bm.set_sync_listener(
            lambda op, item: mgr.enqueue_bookmark_tombstone(item, trigger_push=False)
            if op == "delete"
            else mgr.enqueue_bookmark_upsert(item, trigger_push=False)
        )
        return bm, mgr, cfg_path

    def test_1_windows_dpapi_encryption_roundtrip_and_zero_plaintext(self) -> None:
        store_dir = self.base / "dpapi_store"
        store = SecureTokenStore(storage_dir=store_dir)
        secret_sess = {
            "access_token": "eyJhbGciOiJIUzI1NiJ9.SUPER_SECRET_ACCESS_TOKEN_998877",
            "refresh_token": "REFRESH_SECRET_TOKEN_445566",
            "expires_at": time.time() + 3600,
            "user_id": "11111111-2222-3333-4444-555555555555",
            "email": "utente.privato@example.com",
        }
        store.save_session(secret_sess)
        enc_file = store_dir / ("scena_account_session.dpapi" if os.name == "nt" else "scena_account_session.enc")
        self.assertTrue(enc_file.is_file())
        raw_disk_bytes = enc_file.read_bytes()
        # Verify ZERO plaintext leakage on disk (both raw and base64-decoded ciphertext)
        self.assertNotIn(b"SUPER_SECRET_ACCESS_TOKEN_998877", raw_disk_bytes)
        self.assertNotIn(b"REFRESH_SECRET_TOKEN_445566", raw_disk_bytes)
        self.assertNotIn(b"utente.privato@example.com", raw_disk_bytes)
        decoded_blob = base64.b64decode(raw_disk_bytes)
        self.assertNotIn(b"SUPER_SECRET_ACCESS_TOKEN_998877", decoded_blob)
        self.assertNotIn(b"REFRESH_SECRET_TOKEN_445566", decoded_blob)

        loaded = store.load_session()
        self.assertEqual(loaded, secret_sess)
        store.clear_session()
        self.assertIsNone(store.load_session())
        self.assertFalse(enc_file.is_file())

    def test_2_service_role_key_hard_block_and_sql_rls_audit(self) -> None:
        from backend.account_sync import load_build_supabase_defaults
        def_url, def_key = load_build_supabase_defaults()
        self.assertTrue(def_url.startswith("https://"))
        self.assertTrue(def_key.startswith("sb_publishable_") or def_key.startswith("eyJ"))
        # Allowed public keys
        assert_not_service_role_key(def_key)
        assert_not_service_role_key(self.anon_jwt)
        assert_not_service_role_key("sb_publishable_abc123")
        # Blocked secret/service_role keys
        with self.assertRaises(AccountSyncError) as ctx1:
            assert_not_service_role_key("sb_secret_live_999")
        self.assertEqual(ctx1.exception.code, "FORBIDDEN_SERVICE_ROLE")
        with self.assertRaises(AccountSyncError) as ctx2:
            assert_not_service_role_key(self.service_jwt)
        self.assertEqual(ctx2.exception.code, "FORBIDDEN_SERVICE_ROLE")

        # Audit SQL migration for RLS, FORCE RLS, server updated_at triggers, and cascade delete RPC
        sql_path = Path(__file__).resolve().parent.parent / "supabase" / "migrations" / "001_scena_account_and_sync.sql"
        self.assertTrue(sql_path.is_file())
        sql_txt = sql_path.read_text(encoding="utf-8").lower()
        for tbl in ("user_preferences", "bookmarks", "watch_history_sync", "manga_library", "manga_progress"):
            self.assertIn(f"alter table public.{tbl} enable row level security;", sql_txt)
            self.assertIn(f"alter table public.{tbl} force row level security;", sql_txt)
        self.assertGreaterEqual(sql_txt.count("using (auth.uid() = user_id)"), 5)
        self.assertGreaterEqual(sql_txt.count("with check (auth.uid() = user_id)"), 5)
        self.assertIn("new.updated_at = now();", sql_txt)
        self.assertIn("create or replace function public.delete_my_account()", sql_txt)
        self.assertIn("on delete cascade", sql_txt)

    def test_3_auth_otp_anti_enumeration_rls_isolation_paused_and_cascade_delete(self) -> None:
        srv = SimulatedSupabaseServerSession()
        bm_a, mgr_a, cfg_a = self._make_env("user_a_dev", srv)
        bm_b, mgr_b, cfg_b = self._make_env("user_b_dev", srv)

        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", cfg_a), patch.object(bm_mod, "BOOKMARKS_PATH", self.base / "user_a_dev" / "bookmarks.json"):
            reg_a = mgr_a.register("alice@example.com", "PasswordSicura123!")
            self.assertTrue(reg_a["authenticated"])
            uid_a = reg_a["user_id"]
            bm_a.upsert({"source": "twitch", "media_id": "ohnepixel", "title": "ohnePixel", "extra": {"twitch_user_id": "43683025"}})
            mgr_a.sync_now(manual=True)

            # Anti-enumeration OTP recovery: exact same response for registered and unregistered emails
            rec_existing = mgr_a.request_password_recovery_otp("alice@example.com")
            rec_unknown = mgr_a.request_password_recovery_otp("nessuno.esiste@example.com")
            self.assertEqual(rec_existing, rec_unknown)
            self.assertEqual(rec_existing["message"], ANTI_ENUMERATION_RECOVERY_MSG)
            self.assertIn("Spam", rec_existing["message"])

            # OTP confirm + single-use enforcement
            upd = mgr_a.confirm_password_recovery_otp("alice@example.com", "482915", "NuovaPassword999!")
            self.assertTrue(upd["authenticated"])
            with self.assertRaises(AccountSyncError) as replay_err:
                mgr_a.confirm_password_recovery_otp("alice@example.com", "482915", "AltraPassword999!")
            self.assertEqual(replay_err.exception.code, "INVALID_OTP")

        # User B registers and tries to read or spoof User A's rows via PostgREST -> blocked by RLS!
        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", cfg_b), patch.object(bm_mod, "BOOKMARKS_PATH", self.base / "user_b_dev" / "bookmarks.json"):
            reg_b = mgr_b.register("bob@example.com", "BobPassword123!")
            uid_b = reg_b["user_id"]
            self.assertNotEqual(uid_a, uid_b)
            tok_b, _, _ = mgr_b._ensure_valid_access_token()
            headers_b = {"apikey": self.anon_jwt, "Authorization": f"Bearer {tok_b}"}

            # Cross-user SELECT attempt for Alice's user_id returns 0 rows under RLS
            r_steal = srv.get(f"https://testproj.supabase.co/rest/v1/bookmarks?user_id=eq.{uid_a}", headers=headers_b)
            self.assertEqual(r_steal.status_code, 200)
            self.assertEqual(r_steal.json(), [])

            # Cross-user INSERT/UPSERT spoofing Alice's user_id fails with 403 RLS violation
            r_spoof = srv.post(
                "https://testproj.supabase.co/rest/v1/bookmarks?on_conflict=user_id,canonical_id",
                json=[{"user_id": uid_a, "canonical_id": "twitch:uid:43683025", "source": "twitch", "media_id": "hacked", "title": "HACKED"}],
                headers=headers_b,
            )
            self.assertEqual(r_spoof.status_code, 403)

            # Paused Supabase Free project (>7 days inactivity) surfaces clear SUPABASE_PROJECT_PAUSED message
            srv.paused = True
            with self.assertRaises(AccountSyncError) as paused_ctx:
                mgr_b.sync_now(manual=True)
            self.assertEqual(paused_ctx.exception.code, "SUPABASE_PROJECT_PAUSED")
            self.assertTrue(mgr_b.get_status()["paused_project"])
            srv.paused = False

            # Global logout revokes all tokens across devices
            mgr_b.logout(global_all_devices=True)
            self.assertIn(uid_b, srv.global_logout_calls)
            self.assertFalse(mgr_b.get_status()["authenticated"])

        # Alice deletes her cloud account (requires 'ELIMINA') -> cascades bookmarks + user_preferences, keeps local guest mode
        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", cfg_a), patch.object(bm_mod, "BOOKMARKS_PATH", self.base / "user_a_dev" / "bookmarks.json"):
            with self.assertRaises(AccountSyncError):
                mgr_a.delete_account("cancella")
            del_res = mgr_a.delete_account("ELIMINA")
            self.assertTrue(del_res["deleted"])
            self.assertTrue(del_res["guest_mode"])
            self.assertEqual([k for k in srv.bookmarks_table if k[0] == uid_a], [])
            self.assertNotIn(uid_a, srv.user_prefs_table)
            # Local guest bookmarks remain intact
            self.assertEqual(len(bm_a.list_all()["items"]), 1)

    def test_4_first_login_merge_backup_restore_lww_max_tombstone_and_secret_scrubbing(self) -> None:
        srv = SimulatedSupabaseServerSession()
        bm1, mgr1, cfg1 = self._make_env("win_pc", srv)
        bm2, mgr2, cfg2 = self._make_env("android_phone", srv)

        # 1) Device 1 (Windows PC) registers and pushes initial bookmarks
        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", cfg1), patch.object(bm_mod, "BOOKMARKS_PATH", self.base / "win_pc" / "bookmarks.json"):
            mgr1.register("syncuser@example.com", "SyncPass1234!")
            bm1.upsert({
                "source": "anime",
                "media_id": "solo-leveling",
                "slug": "solo-leveling",
                "title": "Solo Leveling (Titolo Vecchio)",
                "pinned": False,
                "watched_episodes": 5,
                "progress_sec": 920,
                "duration_sec": 1440,
                "watched_by_season": {"1": 5},
                "episode_progress": {"s1e5": {"progress_sec": 920, "duration_sec": 1440, "completed": False, "updated_at": 100}},
            })
            bm1.upsert({
                "source": "twitch",
                "media_id": "ohnePixel",
                "title": "ohnePixel",
                "extra": {"twitch_user_id": "43683025", "twitch_login": "ohnepixel"},
            })
            mgr1.sync_now(manual=True)

        # 2) Device 2 (Android) has pre-existing guest bookmarks BEFORE logging in, including poisoned secret fields in extra
        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", cfg2), patch.object(bm_mod, "BOOKMARKS_PATH", self.base / "android_phone" / "bookmarks.json"):
            bm2.upsert({
                "source": "anime",
                "media_id": "solo-leveling",
                "slug": "solo-leveling",
                "title": "Solo Leveling S1",
                "pinned": True,
                "watched_episodes": 11,
                "progress_sec": 180,  # lower than PC's 920 -> max() MUST keep 920!
                "duration_sec": 1440,
                "watched_by_season": {"1": 11, "2": 2},
                "episode_progress": {"s1e5": {"progress_sec": 1400, "duration_sec": 1440, "completed": True, "updated_at": 200}},
                "extra": {
                    "mal_id": 52299,
                    "yt_oauth_token": "ya29.a0AfB_SECRET_SHOULD_NEVER_SYNC",
                    "session_cookie": "SID=abc; SAPISID=xyz",
                    "raw_token_val": "ya29.inline_secret",
                    "local_cache": r"C:\Users\ExampleUser\Videos\ep1.mp4",
                },
            })
            # Force newer local updated_at so Device 2 wins LWW metadata (title, pinned=True)
            with bm2._lock:
                bm2._items["anime:solo-leveling"]["updated_at"] = int(srv._clock + 500)
                bm2._save()

            bm2.upsert({
                "source": "movies_tv",
                "media_id": "interstellar-2014",
                "title": "Interstellar",
                "progress_sec": 3600,
                "duration_sec": 10140,
            })

            # Clear pre-login outbox so login triggers _run_first_login_merge_if_needed cleanly from guest state
            mgr2.reset_sync_state()

            # Change Tipo B preferences (`sport_default_filter`='all', `theme`='black') and Tipo A setting (`download_dir`)
            c2 = cfg_mod.load_local_config()
            c2["sport_default_filter"] = "all"
            c2["theme"] = "black"
            c2["download_dir"] = r"D:\LocalOnly\PhoneDownloads"
            cfg_mod.save_local_config(c2)

            # First login on Device 2 -> creates pre-merge backup + bidirectional merge!
            st2 = mgr2.login("syncuser@example.com", "SyncPass1234!")
            self.assertTrue(st2["authenticated"])
            self.assertTrue(st2["has_local_backup"])
            backup_file = self.base / "android_phone" / "bookmarks.before_cloud_merge.json"
            self.assertTrue(backup_file.is_file())
            backup_json = json.loads(backup_file.read_text(encoding="utf-8"))
            self.assertEqual(len(backup_json["items"]), 2)  # exact 2 pre-merge guest items!

            # Verify merged result on Device 2: all 3 items present, LWW metadata + max() progress!
            items2 = {compute_canonical_bookmark_id(x): x for x in bm2.list_all()["items"]}
            self.assertEqual(set(items2.keys()), {"anime:solo-leveling", "twitch:uid:43683025", "movies_tv:interstellar-2014"})
            sl = items2["anime:solo-leveling"]
            self.assertEqual(sl["title"], "Solo Leveling S1")  # LWW newer metadata won
            self.assertTrue(sl["pinned"])  # LWW newer metadata won
            self.assertEqual(sl["watched_episodes"], 11)  # max(5, 11)
            self.assertEqual(sl["progress_sec"], 920)  # max(920, 180) — monotonic progress preserved!
            self.assertEqual(sl["watched_by_season"], {"1": 11, "2": 2})
            self.assertEqual(sl["episode_progress"]["s1e5"]["progress_sec"], 1400)
            self.assertTrue(sl["episode_progress"]["s1e5"]["completed"])

            # Verify ZERO secrets/cookies/tokens/local paths in cloud Postgres table OR user_preferences
            cloud_dump = json.dumps(list(srv.bookmarks_table.values()) + list(srv.user_prefs_table.values()))
            self.assertNotIn("ya29.", cloud_dump)
            self.assertNotIn("SAPISID", cloud_dump)
            self.assertNotIn("yt_oauth_token", cloud_dump)
            self.assertNotIn("session_cookie", cloud_dump)
            self.assertNotIn("LocalOnly", cloud_dump)
            self.assertNotIn("download_dir", cloud_dump)
            self.assertNotIn("twitch_playback_profile", cloud_dump)
            self.assertNotIn("supabase_anon_key", cloud_dump)
            uid = st2["user_id"]
            self.assertEqual(srv.user_prefs_table[uid]["prefs"]["sport_default_filter"], "all")
            self.assertEqual(srv.user_prefs_table[uid]["prefs"]["theme"], "black")

            # 3) Offline outbox + tombstone (`deleted_at`): Device 2 goes offline and deletes Interstellar
            srv.offline = True
            bm2.remove("movies_tv:interstellar-2014")
            self.assertEqual(mgr2.get_status()["pending_outbox_count"], 1)
            with self.assertRaises(AccountSyncError) as net_err:
                mgr2.sync_now(manual=True)
            self.assertEqual(net_err.exception.code, "SYNC_NETWORK_ERROR")
            # Outbox still persisted on disk while offline
            self.assertEqual(mgr2.get_status()["pending_outbox_count"], 1)

            # Back online -> outbox flushes tombstone to cloud
            srv.offline = False
            mgr2.sync_now(manual=True)
            self.assertEqual(mgr2.get_status()["pending_outbox_count"], 0)
            self.assertIsNotNone(srv.bookmarks_table[(uid, "movies_tv:interstellar-2014")]["deleted_at"])

        # 4) Device 1 pulls incrementally -> receives merged Solo Leveling + Tipo B pref + deletes tombstoned Interstellar
        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", cfg1), patch.object(bm_mod, "BOOKMARKS_PATH", self.base / "win_pc" / "bookmarks.json"):
            # Seed Interstellar on Device 1 before pull to prove tombstone deletes it instead of resurrecting it
            with bm1._lock:
                bm1._items["movies_tv:interstellar-2014"] = {
                    "id": "movies_tv:interstellar-2014",
                    "source": "movies_tv",
                    "media_id": "interstellar-2014",
                    "title": "Interstellar",
                    "updated_at": 100,
                }
                bm1._save()
            mgr1.sync_now(manual=True)
            cids1 = {compute_canonical_bookmark_id(x): x for x in bm1.list_all()["items"]}
            self.assertNotIn("movies_tv:interstellar-2014", cids1)  # Tombstone honored!
            self.assertEqual(cids1["anime:solo-leveling"]["watched_episodes"], 11)
            self.assertEqual(cids1["anime:solo-leveling"]["progress_sec"], 920)
            # Tipo B preferences synced to Device 1, while Device 1's Tipo A `download_dir` remained untouched!
            c1_after = cfg_mod.load_local_config()
            self.assertEqual(c1_after["sport_default_filter"], "all")
            self.assertEqual(c1_after["theme"], "black")
            self.assertEqual(c1_after["download_dir"], r"C:\Users\ExampleUser\Downloads\SCENA")

        # 5) 1-click Restore from pre-merge local backup on Device 2
        with patch.object(cfg_mod, "LOCAL_CONFIG_PATH", cfg2), patch.object(bm_mod, "BOOKMARKS_PATH", self.base / "android_phone" / "bookmarks.json"):
            rest = mgr2.restore_from_local_backup()
            self.assertTrue(rest["ok"])
            self.assertEqual(rest["restored_count"], 2)
            restored_ids = {x["id"] for x in bm2.list_all()["items"]}
            self.assertEqual(restored_ids, {"anime:solo-leveling", "movies_tv:interstellar-2014"})


if __name__ == "__main__":
    unittest.main()
