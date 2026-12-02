"""Test offline di sicurezza per il protocollo SCENA WatchParty (Task 3)."""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.server import _public_custom_broker
from backend.watch_party import (
    ScenaWatchPartySession,
    _tw_wp,
    build_scena_invite,
    derive_scena_room_crypto,
    generate_random_room_code,
    parse_custom_broker_hint,
    parse_scena_invite,
    validate_scena_invite_token,
)


def _make_pair() -> tuple[ScenaWatchPartySession, ScenaWatchPartySession]:
    code = generate_random_room_code()
    sk, pk = _tw_wp.ed25519_generate_keypair()
    _, topic, enc_key, mac_key = derive_scena_room_crypto(code)

    leader = ScenaWatchPartySession()
    leader._running = True
    leader.is_leader = True
    leader.topic = topic
    leader._enc_key = enc_key
    leader._mac_key = mac_key
    leader._leader_sk = sk
    leader._leader_pk = pk
    leader._verified_leader_sender_id = leader.client_id

    peer = ScenaWatchPartySession()
    peer._running = True
    peer.is_leader = False
    peer.topic = topic
    peer._enc_key = enc_key
    peer._mac_key = mac_key
    peer._leader_pk = pk
    return leader, peer


def _enc(session: ScenaWatchPartySession, pkt: dict) -> bytes:
    return _tw_wp._encrypt_wp_payload(session._enc_key, session._mac_key, pkt)


def test_chat_spoofed_is_leader() -> None:
    leader, peer = _make_pair()
    # 1) Peer malevolo invia chat con is_leader=True falso
    spoof = {
        "v": 1,
        "type": "chat",
        "mid": uuid.uuid4().hex[:16],
        "sender_id": "scn_attacker01",
        "nick": "Attaccante",
        "seq": 1,
        "ts": time.time(),
        "is_leader": True,
        "text": "Sono il leader!",
    }
    peer._handle_incoming_payload(_enc(peer, spoof))
    assert len(peer.chat_messages) == 1
    assert peer.chat_messages[-1]["is_leader"] is False
    assert peer.peers["scn_attacker01"]["is_leader"] is False

    # 2) Vero leader invia media firmato Ed25519 -> viene verificato il suo sender_id
    signed_media = _tw_wp.sign_leader_packet(
        {
            "v": 1,
            "type": "media",
            "mid": uuid.uuid4().hex[:16],
            "sender_id": leader.client_id,
            "nick": "VeroLeader",
            "seq": 1,
            "ts": time.time(),
            "source": "youtube",
            "media_id": "dQw4w9WgXcQ",
            "title": "Test",
            "pos_ms": 0,
            "paused": False,
            "extra": {},
        },
        leader._leader_sk,
        leader._leader_pk,
        topic=leader.topic,
    )
    peer._handle_incoming_payload(_enc(peer, signed_media))
    leader_chat = {
        "v": 1,
        "type": "chat",
        "mid": uuid.uuid4().hex[:16],
        "sender_id": leader.client_id,
        "nick": "VeroLeader",
        "seq": 2,
        "ts": time.time(),
        "is_leader": False,  # anche se omesso/falso, si usa sender_id verificato
        "text": "Ciao a tutti",
    }
    peer._handle_incoming_payload(_enc(peer, leader_chat))
    assert peer.chat_messages[-1]["is_leader"] is True


def test_chat_and_packet_flood_rate_limit() -> None:
    _, peer = _make_pair()
    # Flood in ingresso: 10 messaggi chat in 1s -> max 4 accettati
    for i in range(1, 11):
        pkt = {
            "v": 1,
            "type": "chat",
            "mid": f"chat_in_{i}",
            "sender_id": "scn_spammer1",
            "nick": "Spammer",
            "seq": i,
            "ts": time.time(),
            "text": f"msg {i}",
        }
        peer._handle_incoming_payload(_enc(peer, pkt))
    assert len(peer.chat_messages) == 4

    # Flood in uscita: 8 send_chat in 1s -> max 4 inviati
    sent = sum(1 for i in range(8) if peer.send_chat(f"out {i}"))
    assert sent == 4

    # Punto 1: i comandi del leader in uscita NON vengono mai limitati dal rate-limit
    leader, _ = _make_pair()
    leader_cmds = sum(1 for i in range(15) if leader.send_playback_control("sync", pos_ms=i * 1000, paused=False))
    assert leader_cmds == 15

    # Punto 2: handshake nei primi 3s (join, hello, req_sync, 3 ping) non viene scartato
    hs_types = ("join", "hello", "req_sync", "ping", "ping", "ping", "hello", "req_sync", "ping", "ping", "ping")
    for idx, t in enumerate(hs_types, start=1):
        pkt = {
            "v": 1,
            "type": t,
            "mid": f"hs_{idx}",
            "sender_id": "scn_newpeer1",
            "nick": "Nuovo",
            "seq": idx,
            "ts": time.time(),
            "t0": time.time(),
        }
        leader._handle_incoming_payload(_enc(leader, pkt))
    assert leader._last_seq_by_sender["scn_newpeer1"] == len(hs_types)


def test_malformed_packet_and_sanitization() -> None:
    leader, peer = _make_pair()
    # Sorgente non valida (path traversal / caratteri vietati) + pos_ms non numerico -> scartati senza crash
    bad_src = _tw_wp.sign_leader_packet(
        {
            "v": 1,
            "type": "media",
            "mid": "bad_src_1",
            "sender_id": leader.client_id,
            "nick": "L",
            "seq": 1,
            "ts": time.time(),
            "source": "../evil_source",
            "media_id": "123",
            "pos_ms": 0,
            "paused": False,
        },
        leader._leader_sk,
        leader._leader_pk,
        topic=leader.topic,
    )
    peer._handle_incoming_payload(_enc(peer, bad_src))
    assert peer.current_media == {}

    bad_pos = _tw_wp.sign_leader_packet(
        {
            "v": 1,
            "type": "media",
            "mid": "bad_pos_2",
            "sender_id": leader.client_id,
            "nick": "L",
            "seq": 2,
            "ts": time.time(),
            "source": "youtube",
            "media_id": "abc",
            "pos_ms": "not_an_int",
            "paused": False,
        },
        leader._leader_sk,
        leader._leader_pk,
        topic=leader.topic,
    )
    peer._handle_incoming_payload(_enc(peer, bad_pos))
    assert peer.current_media == {}

    # Whitelist extra + sanitizzazione caratteri invisibili/bidi
    noisy_media = _tw_wp.sign_leader_packet(
        {
            "v": 1,
            "type": "media",
            "mid": "ok_media_3",
            "sender_id": leader.client_id,
            "nick": "M\u202earco\u200b",
            "seq": 3,
            "ts": time.time(),
            "source": "anime",
            "media_id": "naruto:1",
            "title": "Naruto\u202e\nEp1",
            "pos_ms": 1000,
            "paused": False,
            "extra": {
                "slug": "naruto",
                "episodeNumber": 1,
                "coverUrl": "javascript:alert(1)",
                "injectedParam": "evil",
            },
        },
        leader._leader_sk,
        leader._leader_pk,
        topic=leader.topic,
    )
    peer._handle_incoming_payload(_enc(peer, noisy_media))
    assert peer.current_media["extra"] == {"slug": "naruto", "episodeNumber": 1}
    assert "\u202e" not in peer.current_media["title"]
    assert peer.peers[leader.client_id]["nick"] == "Marco"


def test_anti_replay_and_ping_pong_median() -> None:
    leader, peer = _make_pair()
    assert peer._seen_mids.maxlen == 4096

    # 1) Replay stesso mid
    p1 = {
        "v": 1,
        "type": "chat",
        "mid": "dup_mid_1",
        "sender_id": "scn_peer01",
        "nick": "Bob",
        "seq": 1,
        "ts": time.time(),
        "text": "ciao",
    }
    raw1 = _enc(peer, p1)
    peer._handle_incoming_payload(raw1)
    peer._handle_incoming_payload(raw1)
    assert len(peer.chat_messages) == 1

    # 2) Finestra temporale 300s: pacchetto vecchio di 350s da peer normale scartato senza warning,
    #    da leader verificato scartato + clock_skew_warning=True
    peer._verified_leader_sender_id = leader.client_id
    old_peer_pkt = {
        "v": 1,
        "type": "chat",
        "mid": "old_mid_2",
        "sender_id": "scn_peer01",
        "nick": "Bob",
        "seq": 2,
        "ts": time.time() - 350.0,
        "text": "vecchio",
    }
    peer._handle_incoming_payload(_enc(peer, old_peer_pkt))
    assert len(peer.chat_messages) == 1
    assert peer.clock_skew_warning is False

    old_leader_pkt = {
        "v": 1,
        "type": "chat",
        "mid": "old_mid_leader",
        "sender_id": leader.client_id,
        "nick": "Leader",
        "seq": 2,
        "ts": time.time() - 350.0,
        "text": "vecchio leader",
    }
    peer._handle_incoming_payload(_enc(peer, old_leader_pkt))
    assert len(peer.chat_messages) == 1
    assert peer.clock_skew_warning is True

    # 3) Solo il leader risponde al ping; mediana su >= 3 campioni pong
    ping_pkt = {
        "v": 1,
        "type": "ping",
        "mid": "ping_1",
        "sender_id": "scn_other",
        "nick": "Other",
        "seq": 1,
        "ts": time.time(),
        "t0": time.time(),
    }
    peer._handle_incoming_payload(_enc(peer, ping_pkt))
    assert peer._send_q.empty()  # peer NON risponde
    leader._handle_incoming_payload(_enc(leader, ping_pkt))
    assert not leader._send_q.empty()  # leader risponde

    now = time.time()
    for idx, off in enumerate((1.0, 5.0, 2.0), start=10):
        pong = {
            "v": 1,
            "type": "pong",
            "mid": f"pong_{idx}",
            "sender_id": leader.client_id,
            "nick": "L",
            "seq": idx,
            "ts": now,
            "t0": now,
            "t1": now + off,
        }
        peer._handle_incoming_payload(_enc(peer, pong))
        if idx < 12:
            assert peer.clock_offset_sec == 0.0
    assert abs(peer.clock_offset_sec - 2.0) < 0.05


def test_custom_invite_and_presence_timeout() -> None:
    # Punto 7: invito @custom:host:8883 senza credenziali + GET settings maschera password
    code = generate_random_room_code()
    _, pk = _tw_wp.ed25519_generate_keypair()
    inv = build_scena_invite(code, pk, broker_name="custom:mqtt.example.org:8883")
    assert inv.endswith("@custom:mqtt.example.org:8883")
    _, parsed_pk, hint = parse_scena_invite(inv)
    assert parsed_pk == pk
    assert parse_custom_broker_hint(hint) == ("mqtt.example.org", 8883)
    pub = _public_custom_broker({"host": "mqtt.example.org", "port": 8883, "username": "u", "password": "secret"})
    assert "password" not in pub and pub["has_password"] is True and pub["host"] == "mqtt.example.org"

    # Punto 9: timeout last_seen 45s rimuove peer morti e segnala leader disconnesso
    leader, peer = _make_pair()
    now = time.time()
    peer._verified_leader_sender_id = leader.client_id
    peer.peers[leader.client_id] = {"nick": "Leader", "is_leader": True, "last_seen": now - 50.0}
    peer.peers["scn_alive"] = {"nick": "Vivo", "is_leader": False, "last_seen": now - 10.0}
    removed = peer.prune_stale_peers(max_age_sec=45.0, now=now)
    assert leader.client_id in removed
    assert "scn_alive" in peer.peers
    assert peer.leader_disconnected is True


def test_watchparty_module_version_and_protocol() -> None:
    leader, peer = _make_pair()
    # Il leader invia un media da un modulo futuro con module_version e watchparty_protocol
    assert leader.send_media(
        source="raiplay_live",
        media_id="ep_42",
        title="Episodio 42",
        pos_ms=12_000,
        paused=False,
        module_version="1.4.2",
        watchparty_protocol=2,
    )
    frame = leader._send_q.get_nowait()
    assert frame is not None
    # Estrai payload PUBLISH dal frame MQTT
    idx = 1
    while frame[idx] & 0x80:
        idx += 1
    idx += 1
    tlen = (frame[idx] << 8) | frame[idx + 1]
    payload = frame[idx + 2 + tlen :]
    peer._handle_incoming_payload(payload)
    assert peer.current_media["source"] == "raiplay_live"
    assert peer.current_media["module_version"] == "1.4.2"
    assert peer.current_media["watchparty_protocol"] == 2
    assert peer.get_state()["watchparty_protocol"] == 1

    # Versione modulo malformata viene sanitizzata a ""
    bad_ver = _tw_wp.sign_leader_packet(
        {
            "v": 1,
            "type": "media",
            "mid": "bad_ver_99",
            "sender_id": leader.client_id,
            "nick": "Leader",
            "seq": 99,
            "ts": time.time(),
            "source": "youtube",
            "media_id": "dQw4w9WgXcQ",
            "pos_ms": 0,
            "paused": True,
            "module_version": "<script>alert(1)</script>",
            "watchparty_protocol": 1,
        },
        leader._leader_sk,
        leader._leader_pk,
        topic=leader.topic,
    )
    peer._handle_incoming_payload(_enc(peer, bad_ver))
    assert peer.current_media["source"] == "youtube"
    assert peer.current_media["module_version"] == ""
    assert peer.current_media["watchparty_protocol"] == 1


def test_deep_link_whitelist_and_https_fragment() -> None:
    code = generate_random_room_code()
    _, pk = _tw_wp.ed25519_generate_keypair()
    inv_pub = build_scena_invite(code, pk, broker_name="emqx")
    inv_custom = build_scena_invite(code, pk, broker_name="custom:mqtt.example.org:8883")

    # Link validi: raw, scena://wp/... e https://...#... con nick encodato ("Marco & Co.")
    assert validate_scena_invite_token(inv_pub) == inv_pub
    assert validate_scena_invite_token(f"scena://wp/{inv_pub}?nick=Marco%20%26%20Co.") == inv_pub
    https_link = f"https://gblandino04-code.github.io/SCENA/join.html#{inv_custom}?nick=Marco%20%26%20Co."
    assert validate_scena_invite_token(https_link) == inv_custom
    fmt, parsed_pk, hint = parse_scena_invite(https_link)
    assert fmt == code and parsed_pk == pk and hint == "custom:mqtt.example.org:8883"

    # Link malevoli/malformati: rifiutati dalla whitelist
    bad_inputs = [
        "",
        "scena://wp/javascript:alert(1)",
        f"scena://wp/{inv_pub}<script>alert(1)</script>",
        "scena://wp/SCN-SHORT.BAD",
        "scena://wp/SCN-AAAA-BBBB-CCCC-DDDD",  # manca chiave pubblica
        f"scena://wp/{inv_pub}@custom:bad..host:8883",
        f"scena://wp/{inv_pub}@custom:host.org:99999",
        "https://example.org/join.html",  # manca frammento #
        "http://example.org/join.html#" + inv_pub,  # http non consentito
        "scena://wp/" + ("A" * 300),
    ]
    for bad in bad_inputs:
        assert validate_scena_invite_token(bad) is None, f"Doveva rifiutare: {bad!r}"

    # Verifica che docs/join.html contenga no-referrer, noindex e non usi innerHTML
    join_html = (ROOT / "docs" / "join.html").read_text(encoding="utf-8")
    assert 'name="referrer" content="no-referrer"' in join_html
    assert 'name="robots" content="noindex, nofollow"' in join_html
    assert "innerHTML" not in join_html


if __name__ == "__main__":
    test_chat_spoofed_is_leader()
    test_chat_and_packet_flood_rate_limit()
    test_malformed_packet_and_sanitization()
    test_anti_replay_and_ping_pong_median()
    test_custom_invite_and_presence_timeout()
    test_watchparty_module_version_and_protocol()
    test_deep_link_whitelist_and_https_fragment()
    print("ALL_SECURITY_TESTS_PASSED")
