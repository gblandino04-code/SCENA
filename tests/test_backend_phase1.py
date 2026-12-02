"""Test integrato Fase 1 del backend locale SCENA (auth, settings, bookmarks, 4 sorgenti Python, WatchParty)."""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.server import ScenaBackendServer


def main() -> int:
    token = secrets.token_hex(32)
    srv = ScenaBackendServer(secret_token=token, host="127.0.0.1", port=0)
    port = srv.start()
    base = f"http://127.0.0.1:{port}"
    hdrs = {"X-Scena-Token": token}
    report = {"port": port, "checks": {}}

    try:
        # 1) Auth check
        r_unauth = requests.get(f"{base}/api/v1/health", timeout=5)
        r_auth = requests.get(f"{base}/api/v1/health", headers=hdrs, timeout=5)
        assert r_unauth.status_code == 401, f"Expected 401, got {r_unauth.status_code}"
        assert r_auth.status_code == 200 and r_auth.json().get("ok") is True
        report["checks"]["auth_and_health"] = {"ok": True, "python": r_auth.json().get("python")}

        # 2) Settings GET/POST (preservando il valore iniziale)
        st0 = requests.get(f"{base}/api/v1/settings", headers=hdrs, timeout=5).json()
        orig_theme = st0["settings"]["theme"]
        st1 = requests.post(f"{base}/api/v1/settings", headers=hdrs, json={"theme": "black"}, timeout=5).json()
        assert st1["ok"] and st1["settings"]["theme"] == "black"
        st2 = requests.post(f"{base}/api/v1/settings", headers=hdrs, json={"theme": orig_theme}, timeout=5).json()
        assert st2["ok"] and st2["settings"]["theme"] == orig_theme
        report["checks"]["settings"] = {"ok": True, "sources": list((st0.get("sources") or {}).keys())}

        # 3) Bookmarks CRUD
        bm_id = "anime:test-phase1-smoke"
        b_add = requests.post(
            f"{base}/api/v1/bookmarks",
            headers=hdrs,
            json={
                "id": bm_id,
                "source": "anime",
                "media_id": "test-phase1-smoke",
                "slug": "test-phase1-smoke",
                "title": "Test Bookmark Fase 1",
                "category": "anime",
                "has_new_release": True,
                "release_badge": "Nuovo episodio",
            },
            timeout=5,
        ).json()
        assert b_add["ok"]
        b_list = requests.get(f"{base}/api/v1/bookmarks", headers=hdrs, timeout=5).json()
        assert any(it["id"] == bm_id for it in b_list["items"])
        assert b_list["new_releases_count"] >= 1
        requests.post(f"{base}/api/v1/bookmarks/mark-seen", headers=hdrs, json={"id": bm_id}, timeout=5)
        b_del = requests.delete(f"{base}/api/v1/bookmarks/{bm_id}", headers=hdrs, timeout=5).json()
        assert b_del["ok"] and b_del["removed"] is True
        report["checks"]["bookmarks_crud"] = {"ok": True}

        # 4) Twitch (TwixyEngine)
        tw = requests.get(f"{base}/api/v1/twitch/home", headers=hdrs, timeout=20).json()
        assert tw.get("ok") and len(tw.get("streams") or []) > 0
        report["checks"]["twitch_home"] = {
            "ok": True,
            "category": tw.get("active_category"),
            "streams_count": len(tw.get("streams") or []),
        }

        # 5) Sport (VAZN FctvEngine)
        sp = requests.get(f"{base}/api/v1/sport/matches", headers=hdrs, timeout=30).json()
        assert sp.get("ok") and isinstance(sp.get("matches"), list)
        report["checks"]["sport_matches"] = {
            "ok": True,
            "matches_count": len(sp.get("matches") or []),
            "sports_count": len(sp.get("sports") or []),
        }

        # 6) Anime (AnimeUnion)
        an = requests.get(f"{base}/api/v1/anime/home", headers=hdrs, timeout=15).json()
        assert an.get("ok") and len(an.get("latest_episodes") or []) > 0
        report["checks"]["anime_home"] = {
            "ok": True,
            "latest_count": len(an.get("latest_episodes") or []),
        }

        # 7) StreamingCommunity (Film & Serie TV)
        sc = requests.get(f"{base}/api/v1/sc/home", headers=hdrs, timeout=20).json()
        assert sc.get("ok") and len(sc.get("sliders") or []) > 0
        report["checks"]["streaming_community_home"] = {
            "ok": True,
            "domain": sc.get("domain"),
            "sliders_count": len(sc.get("sliders") or []),
        }

        # 8) WatchParty State
        wp = requests.get(f"{base}/api/v1/watchparty/state", headers=hdrs, timeout=5).json()
        assert wp.get("ok") and wp.get("status") == "disconnected"
        report["checks"]["watchparty_state"] = {"ok": True}

        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    finally:
        srv.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
