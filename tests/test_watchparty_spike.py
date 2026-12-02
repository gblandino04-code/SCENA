"""Prova 4b: Sincronizzazione WatchParty globale tra 2 istanze indipendenti su MQTT reale
(topic casuali HKDF, cifratura E2E, firma Ed25519, cambio sorgente cross-app e failover al 2° broker)."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import assert_python_312
from backend.watch_party import DEFAULT_BROKERS, ScenaWatchPartySession, derive_scena_room_crypto, generate_random_room_code


def wait_until(pred, timeout: float = 10.0, step: float = 0.08) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step)
    return False


def main() -> int:
    py_ver = assert_python_312()
    results = {"python": py_ver, "random_topics": {}, "live_sync": {}, "broker_failover": {}}

    # 1) Verifica topic MQTT casuali ad alta entropia
    c1, c2 = generate_random_room_code(), generate_random_room_code()
    _, t1, _, _ = derive_scena_room_crypto(c1)
    _, t2, _, _ = derive_scena_room_crypto(c2)
    assert c1 != c2 and t1 != t2 and t1.startswith("scena/wp_v1/") and len(t1.split("/")[-1]) == 32
    results["random_topics"] = {"ok": True, "sample_topic_1": t1, "sample_topic_2": t2}

    # 2) Test live 2 istanze indipendenti (Leader + Peer) sul broker primario reale
    peer_events = []
    leader_events = []
    leader = ScenaWatchPartySession(brokers=DEFAULT_BROKERS, on_event=lambda e: leader_events.append(e))
    peer = ScenaWatchPartySession(brokers=DEFAULT_BROKERS, on_event=lambda e: peer_events.append(e))
    try:
        st_l = leader.create_room(nickname="Alice_Leader", wait_connected=10.0)
        assert st_l["connected"], f"Leader non connesso: {st_l}"
        st_p = peer.join_room(st_l["invite_token"], nickname="Bob_Peer", wait_connected=10.0)
        assert st_p["connected"], f"Peer non connesso: {st_p}"
        assert st_l["topic"] == st_p["topic"]

        # Attendi mutua scoperta peer
        joined_ok = wait_until(lambda: len(leader.peers) >= 2 and len(peer.peers) >= 2, timeout=8.0)

        # Leader avvia Film su StreamingCommunity
        leader.send_media(
            source="movies_tv",
            media_id="66660",
            title="Chiara (StreamingCommunity)",
            pos_ms=120000,
            paused=False,
        )
        sc_synced = wait_until(
            lambda: peer.current_media.get("source") == "movies_tv" and peer.current_media.get("media_id") == "66660",
            timeout=6.0,
        )

        # Leader mette in pausa + seek a 05:00
        leader.send_playback_control("seek", pos_ms=300000, paused=True)
        seek_synced = wait_until(
            lambda: peer.current_media.get("pos_ms") == 300000 and peer.current_media.get("paused") is True,
            timeout=6.0,
        )

        # Leader cambia sorgente su AnimeUnion (cross-app switch!)
        leader.send_media(
            source="anime",
            media_id="naruto:1",
            title="Naruto Ep. 1 (AnimeUnion)",
            pos_ms=45000,
            paused=False,
            extra={"lang": "SUB_ITA"},
        )
        anime_synced = wait_until(
            lambda: peer.current_media.get("source") == "anime" and peer.current_media.get("media_id") == "naruto:1",
            timeout=6.0,
        )

        # Verifica sicurezza: il Peer NON può inviare comandi Leader
        peer_blocked = False
        try:
            peer.send_media(source="youtube", media_id="forged", title="Fake")
        except PermissionError:
            peer_blocked = True

        # Verifica ping/pong clock offset
        clock_ok = wait_until(lambda: any(e.get("event") == "pong" for e in peer_events), timeout=5.0)

        results["live_sync"] = {
            "ok": bool(joined_ok and sc_synced and seek_synced and anime_synced and peer_blocked),
            "broker": st_l["broker"],
            "transport": st_l["transport"],
            "topic": st_l["topic"],
            "peers_discovered": joined_ok,
            "streamingcommunity_media_synced": sc_synced,
            "seek_and_pause_synced": seek_synced,
            "cross_app_switch_to_anime_synced": anime_synced,
            "peer_leader_spoof_blocked": peer_blocked,
            "clock_offset_pong_received": clock_ok,
            "clock_offset_sec": peer.clock_offset_sec,
        }
    finally:
        peer.leave()
        leader.leave()

    # 3) Test Failover automatico al 2° broker di ripiego (simulando broker #1 irraggiungibile)
    broken_primary = {
        "name": "broken_primary",
        "host": "127.0.0.1",
        "endpoints": (("tcp", 1, ""),),
    }
    failover_brokers = [broken_primary, DEFAULT_BROKERS[1], DEFAULT_BROKERS[2]]
    l_fb = ScenaWatchPartySession(brokers=failover_brokers, connect_timeout=2.5)
    p_fb = ScenaWatchPartySession(brokers=failover_brokers, connect_timeout=2.5)
    try:
        st_l2 = l_fb.create_room(nickname="Leader_FB", wait_connected=12.0)
        st_p2 = p_fb.join_room(st_l2["invite_token"], nickname="Peer_FB", wait_connected=12.0)
        l_fb.send_media(source="twitch", media_id="testlive", title="Live Twitch Sync", pos_ms=0, paused=False)
        fb_synced = wait_until(
            lambda: p_fb.current_media.get("source") == "twitch" and p_fb.current_media.get("media_id") == "testlive",
            timeout=6.0,
        )
        results["broker_failover"] = {
            "ok": bool(st_l2["connected"] and st_p2["connected"] and st_l2["broker"] != "broken_primary" and fb_synced),
            "fallback_broker_used": st_l2["broker"],
            "transport": st_l2["transport"],
            "sync_on_fallback_ok": fb_synced,
        }
    finally:
        p_fb.leave()
        l_fb.leave()

    print("SPIKE_4B_JSON_START")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    print("SPIKE_4B_JSON_END")
    all_ok = results["random_topics"]["ok"] and results["live_sync"]["ok"] and results["broker_failover"]["ok"]
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
