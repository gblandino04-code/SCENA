"""SCENA Global WatchParty Engine (MQTT TLS/WSS/TCP multi-broker + topic casuali HKDF-SHA256 + Ed25519).

Riutilizza le primitive crittografiche e il framing MQTT di `vendor/twixy/twixy_ui/watch_party.py`
estendendolo a tutte e 5 le sorgenti SCENA (`youtube`, `twitch`, `sport`, `anime`, `movies_tv`).
"""

from __future__ import annotations

import base64
import collections
import hashlib
import secrets
import hmac
import json
import os
import queue
import re
import socket
import ssl
import statistics
import struct
import threading
import time
import urllib.parse
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .config import WATCHPARTY_PROTOCOL, load_local_config

# Primitive crittografiche (HKDF, Encrypt-then-MAC, Ed25519) e framing MQTT/WSS core (zero dipendenze UI)
from . import wp_proto as _tw_wp
from .wp_proto import _connect_tcp_prefer_ipv4

SCENA_HKDF_SALT = b"scena-watch-party-hkdf-salt-v1"
ALLOWED_SOURCES = frozenset(("youtube", "twitch", "sport", "anime", "movies_tv"))
_RE_SOURCE_ID = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_RE_MODULE_VERSION = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")


def is_valid_wp_source(source: Any) -> bool:
    s = str(source or "").strip().lower()
    return bool(_RE_SOURCE_ID.match(s))


def _sanitize_module_version(val: Any) -> str:
    s = str(val or "").strip()
    return s if _RE_MODULE_VERSION.match(s) else ""


def _sanitize_wp_protocol(val: Any, default: int = WATCHPARTY_PROTOCOL) -> int:
    if val is None or isinstance(val, bool):
        return int(default)
    try:
        iv = int(val)
    except (TypeError, ValueError):
        return int(default)
    return iv if 1 <= iv <= 999 else int(default)
ALLOWED_WP_TYPES = frozenset((
    "join",
    "hello",
    "leave",
    "req_sync",
    "media",
    "sync",
    "play",
    "pause",
    "seek",
    "chat",
    "ping",
    "pong",
))
LEADER_SIGNED_TYPES = frozenset(("media", "sync", "play", "pause", "seek"))
HANDSHAKE_TYPES = frozenset(("join", "hello", "req_sync", "ping", "pong"))
_MAX_CHAT_PER_SEC = 4
_MAX_PKTS_PER_SEC = 10
_MAX_ROOM_PKTS_PER_SEC = 50
_HANDSHAKE_GRACE_SEC = 3.0
_PEER_TIMEOUT_SEC = 45.0
_TS_WINDOW_SEC = 300.0
_MAX_POS_MS = 360_000_000
_EXTRA_STR_LIMITS: Dict[str, int] = {"slug": 120, "lang": 24, "vodId": 40, "coverUrl": 512}
_EXTRA_INT_KEYS = frozenset(("seasonNumber", "episodeId", "episodeNumber", "sportType", "sportStreamIndex"))


def _sanitize_text(val: Any, max_len: int, single_line: bool = True) -> str:
    clean = _tw_wp._sanitize_plain_text(val, max_len)
    return clean.replace("\n", " ").strip()[:max_len] if single_line else clean


def _sanitize_extra(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    for k, max_len in _EXTRA_STR_LIMITS.items():
        if k in raw and raw[k] is not None:
            v = _sanitize_text(raw[k], max_len, single_line=True)
            if k == "coverUrl" and not v.startswith("https://"):
                continue
            if v:
                out[k] = v
    for k in _EXTRA_INT_KEYS:
        if k in raw and raw[k] is not None and not isinstance(raw[k], bool):
            try:
                iv = int(raw[k])
                if iv >= 0:
                    out[k] = iv
            except (TypeError, ValueError):
                pass
    return out


def _allow_rate(buckets: Dict[str, collections.deque], key: str, limit: int, window: float = 1.0) -> bool:
    now = time.monotonic()
    dq = buckets.get(key)
    if dq is None:
        dq = collections.deque()
        buckets[key] = dq
    while dq and (now - dq[0]) >= window:
        dq.popleft()
    if len(dq) >= limit:
        return False
    dq.append(now)
    return True

# Broker pubblici di default (solo TLS 8883 o WSS, nessun TCP 1883 in chiaro)
DEFAULT_BROKERS: Tuple[Dict[str, Any], ...] = (
    {
        "name": "emqx",
        "host": "broker.emqx.io",
        "endpoints": (("tls", 8883, ""), ("wss", 8084, "/mqtt")),
    },
    {
        "name": "hivemq",
        "host": "broker.hivemq.com",
        "endpoints": (("tls", 8883, ""), ("wss", 8884, "/mqtt")),
    },
    {
        "name": "mosquitto",
        "host": "test.mosquitto.org",
        "endpoints": (("tls", 8883, ""), ("wss", 8081, "/mqtt")),
    },
)


def _mqtt_build_connect_auth(
    client_id: str,
    keepalive: int = 20,
    username: str = "",
    password: str = "",
    will_topic: str = "",
    will_payload: bytes = b"",
) -> bytes:
    flags = 0x02  # CleanSession
    payload = _tw_wp._mqtt_encode_str(client_id)
    if will_topic:
        flags |= 0x04  # Will Flag (QoS 0)
        wp = bytes(will_payload or b"")
        payload += _tw_wp._mqtt_encode_str(will_topic) + struct.pack("!H", len(wp)) + wp
    if username:
        flags |= 0x80
        payload += _tw_wp._mqtt_encode_str(username)
        if password:
            flags |= 0x40
            payload += _tw_wp._mqtt_encode_str(password)
    var_hdr = _tw_wp._mqtt_encode_str("MQTT") + bytes([0x04, flags]) + struct.pack("!H", int(keepalive))
    body = var_hdr + payload
    return bytes([0x10]) + _tw_wp._mqtt_encode_varlen(len(body)) + body


def parse_custom_broker(raw: Any) -> Optional[Dict[str, Any]]:
    """Converte watch_party_custom_broker (dict o URI mqtts:// / wss:// / host:port) in profilo TLS/WSS."""
    if not raw:
        return None
    host = ""
    port = 8883
    mode = "tls"
    path = ""
    username = ""
    password = ""
    if isinstance(raw, dict):
        host = str(raw.get("host") or "").strip()
        if not host:
            return None
        mode = str(raw.get("mode") or "tls").strip().lower()
        if mode not in ("tls", "wss"):
            raise ValueError("watch_party_custom_broker supporta solo mode 'tls' o 'wss'.")
        port = int(raw.get("port") or (8084 if mode == "wss" else 8883))
        path = str(raw.get("path") or ("/mqtt" if mode == "wss" else "")).strip()
        username = str(raw.get("username") or "").strip()
        password = str(raw.get("password") or "")
    else:
        s = str(raw).strip()
        if not s:
            return None
        if "://" not in s:
            s = f"mqtts://{s}"
        parsed = urllib.parse.urlsplit(s)
        scheme = (parsed.scheme or "mqtts").lower()
        if scheme in ("mqtts", "tls", "ssl"):
            mode = "tls"
            default_port = 8883
        elif scheme == "wss":
            mode = "wss"
            default_port = 8084
        else:
            raise ValueError("watch_party_custom_broker deve usare schema mqtts://, tls:// o wss:// (no TCP in chiaro).")
        host = (parsed.hostname or "").strip()
        if not host:
            return None
        port = int(parsed.port or default_port)
        path = parsed.path or ("/mqtt" if mode == "wss" else "")
        username = urllib.parse.unquote(parsed.username or "")
        password = urllib.parse.unquote(parsed.password or "")
    return {
        "name": "custom",
        "host": host,
        "endpoints": ((mode, port, path),),
        "username": username,
        "password": password,
    }


def generate_random_room_code() -> str:
    """Genera un segreto casuale da 128 bit (26 caratteri Base32 -> topic MQTT casuale imprevedibile)."""
    raw = os.urandom(16)
    b32 = _tw_wp._encode_b32_custom(raw)[:24]
    groups = [b32[i : i + 4] for i in range(0, len(b32), 4)]
    return "SCN-" + "-".join(groups)


def derive_scena_room_crypto(raw_code: str) -> Tuple[str, str, bytes, bytes]:
    """Deriva un topic MQTT casuale + chiavi enc/mac separate con HKDF-SHA256."""
    code_part, _, _ = _split_scena_invite(raw_code)
    raw_up = code_part.upper().strip()
    clean = "".join(ch for ch in raw_up if ch.isalnum())
    if clean.startswith("SCN") and len(clean) >= 19:
        clean = clean[3:]
    if len(clean) < 16 or any(ch not in _tw_wp._B32_VAL for ch in clean):
        raise ValueError("Codice WatchParty non valido (minimo 16 caratteri Base32 / 80 bit).")
    ikm = _tw_wp._decode_b32_custom(clean)
    prk = _tw_wp.hkdf_extract(SCENA_HKDF_SALT, ikm)
    topic_rand = _tw_wp.hkdf_expand(prk, b"scena-wp/topic", 16).hex()
    enc_key = _tw_wp.hkdf_expand(prk, b"scena-wp/enc", 32)
    mac_key = _tw_wp.hkdf_expand(prk, b"scena-wp/mac", 32)
    topic = f"scena/wp_v1/{topic_rand}"
    return clean, topic, enc_key, mac_key


_RE_INVITE_WHITELIST = re.compile(
    r"^SCN-[2-9A-HJ-NP-Z-]{16,40}\.[2-9A-HJ-NP-Z]{48,60}"
    r"(?:@(?:[a-z0-9_-]{2,24}|custom:[a-z0-9.-]{1,120}(?::[1-9]\d{0,4})?))?$"
)


def validate_scena_invite_token(raw_invite: str) -> Optional[str]:
    """Valida con whitelist rigorosa un invito (codice, scena://wp/... o link https://...#...)."""
    s = str(raw_invite or "").strip()
    if not s or len(s) > 420:
        return None
    if s.lower().startswith("https://"):
        if "#" not in s:
            return None
        s = s.split("#", 1)[1].strip()
    if s.lower().startswith("scena://wp/"):
        s = s[len("scena://wp/") :].strip("/")
    if "?" in s:
        s = s.split("?", 1)[0].strip()
    if not s or len(s) > 240 or not _RE_INVITE_WHITELIST.match(s):
        return None
    before_at, _, broker_hint = s.partition("@")
    code_part = before_at.split(".", 1)[0]
    clean_code = code_part[4:].replace("-", "")
    if not (16 <= len(clean_code) <= 32):
        return None
    if broker_hint.startswith("custom:"):
        hp = parse_custom_broker_hint(broker_hint)
        if hp is None:
            return None
        host, _port = hp
        if ".." in host or host.startswith(".") or host.endswith("."):
            return None
    return s


def _split_scena_invite(raw_invite: str) -> Tuple[str, str, str]:
    s = str(raw_invite or "").strip()
    if s.lower().startswith("https://") and "#" in s:
        s = s.split("#", 1)[1].strip()
    if s.lower().startswith("scena://wp/"):
        s = s[len("scena://wp/") :].strip("/")
    if "?" in s:
        s = s.split("?", 1)[0].strip()
    broker_hint = ""
    if "@" in s:
        s, broker_hint = s.rsplit("@", 1)
        broker_hint = "".join(ch for ch in broker_hint.strip().lower() if ch.isalnum() or ch in ("-", "_", ".", ":"))
    pk_b32 = ""
    if "." in s:
        s, pk_b32 = s.split(".", 1)
    pk_clean = "".join(ch for ch in pk_b32.upper() if ch in _tw_wp._B32_VAL)
    return s.strip(), pk_clean, broker_hint


def build_scena_invite(room_code: str, leader_pk: bytes, broker_name: str = "") -> str:
    clean, _, _, _ = derive_scena_room_crypto(room_code)
    fmt = "SCN-" + "-".join(clean[i : i + 4] for i in range(0, len(clean), 4))
    pk_b32 = _tw_wp._encode_b32_custom(bytes(leader_pk))
    base = f"{fmt}.{pk_b32}"
    b = "".join(ch for ch in str(broker_name or "").strip().lower() if ch.isalnum() or ch in ("-", "_", ".", ":"))
    return f"{base}@{b}" if b else base


def parse_custom_broker_hint(hint: str) -> Optional[Tuple[str, int]]:
    """Estrae (host, port) da un broker hint del tipo `custom:host:8883`."""
    h = str(hint or "").strip().lower()
    if not h.startswith("custom:"):
        return None
    rest = h[len("custom:") :]
    if ":" in rest:
        host, port_s = rest.rsplit(":", 1)
        try:
            port = int(port_s)
        except ValueError:
            return None
    else:
        host, port = rest, 8883
    if not host or not (1 <= port <= 65535):
        return None
    return host, port


def parse_scena_invite(raw_invite: str) -> Tuple[str, Optional[bytes], str]:
    code_part, pk_b32, broker_hint = _split_scena_invite(raw_invite)
    clean, _, _, _ = derive_scena_room_crypto(code_part)
    fmt = "SCN-" + "-".join(clean[i : i + 4] for i in range(0, len(clean), 4))
    pk = _tw_wp._decode_b32_custom(pk_b32, expected_bytes=32) if pk_b32 else None
    return fmt, pk, broker_hint



_SHORT_CODE_TTL_SEC = 600.0  # 10 minuti
_RE_SHORT_CODE = re.compile(r"^\d{6}$")


def generate_short_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def normalize_short_code(raw: str) -> str:
    digits = re.sub(r"[\s\-]+", "", str(raw or "").strip())
    return digits if _RE_SHORT_CODE.match(digits) else ""


def build_rendezvous_topic(short_code: str) -> str:
    h = hashlib.sha256(f"scena-wp-rv-v1:{short_code}".encode("utf-8")).hexdigest()[:32]
    return f"scena/wp/rv1/{h}"


def _x25519_generate() -> Tuple[Any, bytes]:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    sk = X25519PrivateKey.generate()
    return sk, sk.public_key().public_bytes_raw()


def _x25519_derive_aes_key(sk: Any, peer_pk_bytes: bytes, short_code: str, kid: str) -> bytes:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    shared = sk.exchange(X25519PublicKey.from_public_bytes(peer_pk_bytes))
    return hashlib.sha256(
        b"scena-wp-rv-aes-v1:" + shared + b":" + short_code.encode("utf-8") + b":" + kid.encode("utf-8")
    ).digest()


def _rv_encrypt_invite(aes_key: bytes, invite_token: str, kid: str) -> Tuple[str, str]:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    pt = json.dumps({"invite": invite_token}, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(aes_key).encrypt(nonce, pt, kid.encode("utf-8"))
    return base64.b64encode(nonce).decode("ascii"), base64.b64encode(ct).decode("ascii")


def _rv_decrypt_invite(aes_key: bytes, nonce_b64: str, ct_b64: str, kid: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = base64.b64decode(nonce_b64)
    ct = base64.b64decode(ct_b64)
    pt = AESGCM(aes_key).decrypt(nonce, ct, kid.encode("utf-8"))
    obj = json.loads(pt.decode("utf-8"))
    return str(obj.get("invite") or "").strip()


class ScenaWatchPartySession:
    """Sessione WatchParty globale cross-app (Leader o Peer) con multi-broker failover automatico."""

    def __init__(
        self,
        brokers: Optional[Sequence[Dict[str, Any]]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        connect_timeout: float = 4.5,
    ) -> None:
        self._brokers_override: Optional[List[Dict[str, Any]]] = list(brokers) if brokers is not None else None
        self._brokers: List[Dict[str, Any]] = list(brokers or DEFAULT_BROKERS)
        self._on_event = on_event
        self._connect_timeout = float(connect_timeout)

        self._lock = threading.Lock()
        self._running = False
        self._connected = False
        self._thread: Optional[threading.Thread] = None
        self._send_q: "queue.Queue[Optional[bytes]]" = queue.Queue(maxsize=128)
        self._stream: Any = None
        self._stop_ev = threading.Event()

        self.client_id: str = f"scn_{uuid.uuid4().hex[:12]}"
        self.nickname: str = "Utente"
        self.is_leader: bool = False
        self.room_code: str = ""
        self.invite_token: str = ""
        self.short_code: str = ""
        self.short_code_expires_at: float = 0.0
        self.room_mode: str = "open"
        self._rendezvous_topic: str = ""
        self._pending_knocks: Dict[str, Dict[str, Any]] = {}
        self._rv_rate: Dict[str, collections.deque] = {}
        self.topic: str = ""
        self._enc_key: bytes = b""
        self._mac_key: bytes = b""
        self._leader_sk: Optional[bytes] = None
        self._leader_pk: Optional[bytes] = None

        self.active_broker: str = ""
        self.active_transport: str = ""
        self.locked_broker: str = ""
        self.status: str = "disconnected"
        self.last_error: str = ""
        self.seq_out: int = 0
        self._seen_mids: collections.deque = collections.deque(maxlen=4096)
        self._last_seq_by_sender: Dict[str, int] = {}
        self._verified_leader_sender_id: str = ""
        self._in_room_rate: Dict[str, collections.deque] = {}
        self._in_pkt_rate: Dict[str, collections.deque] = {}
        self._in_chat_rate: Dict[str, collections.deque] = {}
        self._out_chat_rate: Dict[str, collections.deque] = {}
        self._peer_first_seen: Dict[str, float] = {}
        self._clock_samples: collections.deque = collections.deque(maxlen=7)
        self.clock_skew_warning: bool = False
        self.leader_disconnected: bool = False
        self.peers: Dict[str, Dict[str, Any]] = {}
        self.current_media: Dict[str, Any] = {}
        self._current_media_ts: float = 0.0
        self.chat_messages: List[Dict[str, Any]] = []
        self.clock_offset_sec: float = 0.0
        self.events_log: List[Dict[str, Any]] = []
        self._ready_ev = threading.Event()

    def _emit(self, evt: Dict[str, Any]) -> None:
        evt_copy = dict(evt)
        evt_copy.setdefault("ts_local", time.time())
        with self._lock:
            self.events_log.append(evt_copy)
            if len(self.events_log) > 200:
                self.events_log = self.events_log[-120:]
        if callable(self._on_event):
            try:
                self._on_event(evt_copy)
            except Exception:
                pass

    def _refresh_brokers(self) -> Optional[Dict[str, Any]]:
        if self._brokers_override is not None:
            self._brokers = list(self._brokers_override)
            return next((b for b in self._brokers if str(b.get("name") or "").lower() == "custom"), None)
        custom = parse_custom_broker(load_local_config().get("watch_party_custom_broker"))
        self._brokers = ([custom] if custom else []) + list(DEFAULT_BROKERS)
        return custom

    def create_room(
        self,
        nickname: str = "Leader",
        wait_connected: float = 10.0,
        room_mode: str = "open",
    ) -> Dict[str, Any]:
        self.leave()
        custom = self._refresh_brokers()
        code = generate_random_room_code()
        sk, pk = _tw_wp.ed25519_generate_keypair()
        clean, topic, enc_key, mac_key = derive_scena_room_crypto(code)
        self.nickname = str(nickname or "Leader")[:32]
        self.is_leader = True
        self.room_mode = "private" if str(room_mode or "").strip().lower() == "private" else "open"
        self.short_code = generate_short_code()
        self.short_code_expires_at = time.time() + _SHORT_CODE_TTL_SEC
        self._rendezvous_topic = build_rendezvous_topic(self.short_code)
        self._pending_knocks = {}
        self._rv_rate = {}
        self.room_code = "SCN-" + "-".join(clean[i : i + 4] for i in range(0, len(clean), 4))
        self.locked_broker = "custom" if custom else ""
        self.invite_token = build_scena_invite(self.room_code, pk, broker_name=self.locked_broker)
        self.topic = topic
        self._enc_key = enc_key
        self._mac_key = mac_key
        self._leader_sk = sk
        self._leader_pk = pk
        self.current_media = {}
        self._current_media_ts = 0.0
        self.chat_messages = []
        st = self._start(wait_connected=wait_connected)
        if not self._connected:
            err = self.last_error or "timeout connessione al broker"
            self.leave()
            raise RuntimeError(f"Impossibile creare la stanza sul broker: {err}")
        return st

    def _join_via_short_code(self, short_code: str, nickname: str, wait_connected: float = 10.0) -> Dict[str, Any]:
        """Handshake X25519 ECDH sul topic di rendezvous per ottenere invite_token (room_key 256-bit) cifrato."""
        self.leave()
        self._refresh_brokers()
        rv_topic = build_rendezvous_topic(short_code)
        kid = uuid.uuid4().hex[:12]
        peer_sk, peer_pk = _x25519_generate()
        peer_pk_b64 = base64.b64encode(peer_pk).decode("ascii")
        clean_nick = _sanitize_text(nickname or "Peer", 32) or "Peer"
        knock_payload = json.dumps(
            {"t": "knock", "kid": kid, "nick": clean_nick, "pk": peer_pk_b64},
            separators=(",", ":"),
        ).encode("utf-8")

        self.status = "waiting_approval"
        self.last_error = ""
        self._emit({"event": "waiting_approval", "short_code": short_code})

        errors: List[str] = []
        leader_found_on_broker = False
        for profile in self._target_brokers():
            b_name = str(profile.get("name") or profile.get("host"))
            host = str(profile["host"])
            username = str(profile.get("username") or "")
            password = str(profile.get("password") or "")
            for mode, port, path in profile.get("endpoints") or ():
                st = None
                try:
                    st = self._open_broker_endpoint(host, mode, int(port), str(path))
                    rv_cid = f"scn_rv_{uuid.uuid4().hex[:10]}"
                    st.sendall(_mqtt_build_connect_auth(rv_cid, keepalive=30, username=username, password=password))
                    b0, payload = _tw_wp._mqtt_recv_packet(st)
                    pkt_type = (b0 >> 4) & 0x0F
                    if pkt_type != 2 or len(payload) < 2 or payload[1] != 0:
                        raise RuntimeError(f"CONNACK rifiutato ({pkt_type})")
                    st.sendall(_tw_wp._mqtt_build_subscribe(1, [rv_topic], qos=0))
                    st.settimeout(1.2)
                    try:
                        for _ in range(3):
                            sb0, _ = _tw_wp._mqtt_recv_packet(st)
                            if ((sb0 >> 4) & 0x0F) == 9:
                                break
                    except (socket.timeout, TimeoutError):
                        pass

                    st.sendall(_tw_wp._mqtt_build_publish(rv_topic, knock_payload, retain=False))
                    # 4s iniziali per scoprire se il Leader è su questo broker; se risponde 'pending' estende a 60s
                    deadline = time.monotonic() + 4.5
                    last_ping = time.monotonic()
                    st.settimeout(0.45)
                    while time.monotonic() < deadline:
                        if (time.monotonic() - last_ping) >= 10.0:
                            last_ping = time.monotonic()
                            st.sendall(b"\xc0\x00")
                        try:
                            rb0, rpayload = _tw_wp._mqtt_recv_packet(st)
                        except (socket.timeout, TimeoutError):
                            continue
                        if ((rb0 >> 4) & 0x0F) != 3 or len(rpayload) < 2:
                            continue
                        tlen = (rpayload[0] << 8) | rpayload[1]
                        off = 2 + tlen + (2 if ((rb0 >> 1) & 0x03) > 0 else 0)
                        if off > len(rpayload):
                            continue
                        try:
                            msg = json.loads(rpayload[off:].decode("utf-8"))
                        except Exception:
                            continue
                        if not isinstance(msg, dict) or str(msg.get("kid") or "") != kid:
                            continue
                        mtype = str(msg.get("t") or "")
                        if mtype == "pending":
                            leader_found_on_broker = True
                            deadline = max(deadline, time.monotonic() + 60.0)
                            self._emit({"event": "waiting_approval", "short_code": short_code, "pending": True})
                            continue
                        if mtype == "reject":
                            leader_found_on_broker = True
                            raise RuntimeError("Il Leader ha rifiutato la richiesta di ingresso.")
                        if mtype == "accept":
                            leader_found_on_broker = True
                            lpk_bytes = base64.b64decode(str(msg.get("lpk") or ""))
                            aes_key = _x25519_derive_aes_key(peer_sk, lpk_bytes, short_code, kid)
                            invite_tok = _rv_decrypt_invite(
                                aes_key,
                                str(msg.get("n") or ""),
                                str(msg.get("ct") or ""),
                                kid,
                            )
                            if not invite_tok:
                                raise RuntimeError("Risposta di approvazione non valida dal Leader.")
                            try:
                                st.close()
                            except Exception:
                                pass
                            return self.join_room(invite_tok, nickname=clean_nick, wait_connected=wait_connected)
                    if leader_found_on_broker:
                        raise RuntimeError("Il Leader non ha approvato la richiesta in tempo.")
                    errors.append(f"{b_name}: nessuna stanza su questo broker")
                    if st is not None:
                        try:
                            st.close()
                        except Exception:
                            pass
                    break  # passa al broker successivo
                except RuntimeError as exc:
                    if st is not None:
                        try:
                            st.close()
                        except Exception:
                            pass
                    if leader_found_on_broker:
                        self.status = "disconnected"
                        self.last_error = str(exc)
                        raise
                    errors.append(f"{b_name}: {exc}")
                except Exception as exc:
                    if st is not None:
                        try:
                            st.close()
                        except Exception:
                            pass
                    errors.append(f"{b_name}: {exc}")
        self.status = "disconnected"
        self.last_error = "Stanza non trovata o codice a 6 cifre scaduto."
        raise RuntimeError(self.last_error)

    def join_room(self, invite_or_code: str, nickname: str = "Peer", wait_connected: float = 10.0) -> Dict[str, Any]:
        short_c = normalize_short_code(invite_or_code)
        if short_c:
            return self._join_via_short_code(short_c, nickname=nickname, wait_connected=wait_connected)
        self.leave()
        custom = self._refresh_brokers()
        fmt_code, leader_pk, broker_hint = parse_scena_invite(invite_or_code)
        if leader_pk is None:
            raise ValueError("L'invito deve includere la chiave pubblica del Leader (codice completo).")
        custom_hp = parse_custom_broker_hint(broker_hint)
        if custom_hp is not None:
            host, port = custom_hp
            creds_u = str((custom or {}).get("username") or "")
            creds_p = str((custom or {}).get("password") or "")
            self._brokers = [
                {
                    "name": "custom",
                    "host": host,
                    "endpoints": (("tls", port, ""),),
                    "username": creds_u,
                    "password": creds_p,
                }
            ]
            target_broker = "custom"
        else:
            target_broker = broker_hint or ("custom" if custom else "")
            if not target_broker:
                raise ValueError("L'invito non indica il broker della stanza (es. @emqx o @custom:host:8883).")
            if not any(str(b.get("name") or "").lower() == target_broker for b in self._brokers):
                raise ValueError(f"Broker '{target_broker}' non configurato o non supportato.")
        _, topic, enc_key, mac_key = derive_scena_room_crypto(fmt_code)
        self.nickname = str(nickname or "Peer")[:32]
        self.is_leader = False
        self.room_code = fmt_code
        self.locked_broker = target_broker
        self.invite_token = str(invite_or_code).strip()
        self.topic = topic
        self._enc_key = enc_key
        self._mac_key = mac_key
        self._leader_sk = None
        self._leader_pk = leader_pk
        self.current_media = {}
        self._current_media_ts = 0.0
        self.chat_messages = []
        st = self._start(wait_connected=wait_connected)
        if not self._connected:
            err = self.last_error or "timeout connessione"
            self.leave()
            raise RuntimeError(f"Impossibile connettersi al broker '{target_broker}' della stanza: {err}")
        return st

    def _start(self, wait_connected: float = 10.0) -> Dict[str, Any]:
        self._send_q = queue.Queue(maxsize=128)
        self._stop_ev.clear()
        self._running = True
        self._connected = False
        self.status = "connecting"
        self.last_error = ""
        self.seq_out = 0
        self._seen_mids.clear()
        self._last_seq_by_sender.clear()
        self._verified_leader_sender_id = self.client_id if self.is_leader else ""
        self._in_room_rate.clear()
        self._in_pkt_rate.clear()
        self._in_chat_rate.clear()
        self._out_chat_rate.clear()
        self._peer_first_seen.clear()
        self._clock_samples.clear()
        self.clock_offset_sec = 0.0
        self.clock_skew_warning = False
        self.leader_disconnected = False
        self.peers = {self.client_id: {"nick": self.nickname, "is_leader": self.is_leader, "last_seen": time.time()}}
        self._ready_ev.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        if wait_connected > 0:
            self._ready_ev.wait(timeout=wait_connected)
        return self.get_state()

    def leave(self) -> None:
        was_running = self._running
        if self._running and self._connected:
            try:
                self._publish_packet({"type": "leave"})
                time.sleep(0.08)
            except Exception:
                pass
        self._running = False
        self._connected = False
        self._stop_ev.set()
        self.status = "disconnected"
        self.short_code = ""
        self.short_code_expires_at = 0.0
        self._rendezvous_topic = ""
        self._pending_knocks = {}
        self.room_code = ""
        self.invite_token = ""
        self.topic = ""
        self.is_leader = False
        self.locked_broker = ""
        self.active_broker = ""
        self.active_transport = ""
        self.leader_disconnected = False
        self.peers = {}
        self.current_media = {}
        self._current_media_ts = 0.0
        self._close_stream()
        if was_running:
            try:
                self._send_q.put_nowait(None)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._emit({"event": "left"})
        with self._lock:
            self.room_code = ""
            self.invite_token = ""
            self.topic = ""
            self.is_leader = False
            self.leader_disconnected = False
            self.peers.clear()
            self.current_media = {}
            self.last_error = ""
            self.active_broker = ""
            self.active_transport = ""
            self.locked_broker = ""
        self._emit({"event": "left"})

    def _close_stream(self) -> None:
        st = self._stream
        self._stream = None
        if st is not None:
            try:
                st.close()
            except Exception:
                pass

    def _open_broker_endpoint(self, host: str, mode: str, port: int, path: str) -> Any:
        if mode == "wss":
            return _tw_wp._open_wss_mqtt_stream(host, port, path=path or "/mqtt", timeout=self._connect_timeout)
        if mode == "tls":
            raw = _connect_tcp_prefer_ipv4(host, port, timeout=self._connect_timeout)
            ctx = ssl.create_default_context()
            tls = ctx.wrap_socket(raw, server_hostname=host)
            tls.settimeout(self._connect_timeout)
            return tls
        raise ValueError(f"Trasporto MQTT in chiaro '{mode}' non consentito (usa solo tls o wss).")

    def _target_brokers(self) -> List[Dict[str, Any]]:
        if self.locked_broker:
            locked = self.locked_broker.lower()
            matched = [b for b in self._brokers if str(b.get("name") or "").lower() == locked]
            if not matched:
                raise RuntimeError(f"Broker '{self.locked_broker}' non disponibile.")
            return matched
        return list(self._brokers)

    def _connect_with_failover(self) -> Tuple[Any, str, str]:
        errors = []
        for profile in self._target_brokers():
            if not self._running:
                break
            b_name = str(profile.get("name") or profile.get("host"))
            host = str(profile["host"])
            username = str(profile.get("username") or "")
            password = str(profile.get("password") or "")
            for mode, port, path in profile.get("endpoints") or ():
                if not self._running:
                    break
                st = None
                try:
                    st = self._open_broker_endpoint(host, mode, int(port), str(path))
                    will_topic = ""
                    will_payload = b""
                    if self.is_leader and self.topic and self._enc_key and self._mac_key:
                        lwt_pkt = {
                            "v": 1,
                            "type": "leave",
                            "mid": f"lwt_{uuid.uuid4().hex[:12]}",
                            "sender_id": self.client_id,
                            "nick": _sanitize_text(self.nickname, 32) or "Leader",
                            "seq": 999_999_999,
                            "ts": round(time.time(), 3),
                            "lwt": True,
                        }
                        will_topic = self.topic
                        will_payload = _tw_wp._encrypt_wp_payload(self._enc_key, self._mac_key, lwt_pkt)
                    st.sendall(
                        _mqtt_build_connect_auth(
                            self.client_id,
                            keepalive=20,
                            username=username,
                            password=password,
                            will_topic=will_topic,
                            will_payload=will_payload,
                        )
                    )
                    b0, payload = _tw_wp._mqtt_recv_packet(st)
                    pkt_type = (b0 >> 4) & 0x0F
                    if pkt_type != 2 or len(payload) < 2 or payload[1] != 0:
                        raise RuntimeError(f"CONNACK rifiutato ({pkt_type}, {payload!r})")
                    st.sendall(_tw_wp._mqtt_build_subscribe(1, [self.topic], qos=0))
                    if self.is_leader and self._rendezvous_topic:
                        st.sendall(_tw_wp._mqtt_build_subscribe(2, [self._rendezvous_topic], qos=0))
                    # Attendi brevemente SUBACK per evitare che il primo messaggio si perda
                    st.settimeout(1.2)
                    try:
                        for _ in range(3):
                            sb0, spayload = _tw_wp._mqtt_recv_packet(st)
                            spkt = (sb0 >> 4) & 0x0F
                            if spkt == 9:  # SUBACK
                                break
                            if spkt == 3 and len(spayload) >= 2:
                                tlen = (spayload[0] << 8) | spayload[1]
                                pub_t = spayload[2 : 2 + tlen].decode("utf-8", errors="ignore")
                                off = 2 + tlen + (2 if ((sb0 >> 1) & 0x03) > 0 else 0)
                                if off <= len(spayload):
                                    if self.is_leader and self._rendezvous_topic and pub_t == self._rendezvous_topic:
                                        self._handle_rendezvous_payload(spayload[off:])
                                    else:
                                        self._handle_incoming_payload(spayload[off:])
                    except (socket.timeout, TimeoutError):
                        pass
                    st.settimeout(0.35)
                    return st, b_name, f"{mode}:{port}"
                except Exception as exc:
                    errors.append(f"{b_name}({mode}:{port}): {exc}")
                    if st is not None:
                        try:
                            st.close()
                        except Exception:
                            pass
        raise RuntimeError("Nessun broker WatchParty raggiungibile: " + "; ".join(errors[:4]))

    def _publish_packet(self, fields: Dict[str, Any]) -> bool:
        if not self._running or not self._enc_key:
            return False
        ptype = str(fields.get("type") or "")
        if ptype == "chat" and not _allow_rate(self._out_chat_rate, self.client_id, _MAX_CHAT_PER_SEC):
            return False
        with self._lock:
            self.seq_out += 1
            seq = self.seq_out
        pkt: Dict[str, Any] = {
            "v": 1,
            "type": ptype,
            "mid": uuid.uuid4().hex[:16],
            "sender_id": self.client_id,
            "nick": _sanitize_text(self.nickname, 32) or "Utente",
            "seq": seq,
            "ts": round(time.time(), 3),
        }
        for k, v in fields.items():
            if k not in pkt:
                pkt[k] = v

        if pkt["type"] in LEADER_SIGNED_TYPES:
            if not self.is_leader or not self._leader_sk or not self._leader_pk:
                raise PermissionError("Solo il Leader può inviare comandi di controllo riproduzione.")
            pkt = _tw_wp.sign_leader_packet(pkt, self._leader_sk, self._leader_pk, topic=self.topic)

        ct = _tw_wp._encrypt_wp_payload(self._enc_key, self._mac_key, pkt)
        frame = _tw_wp._mqtt_build_publish(self.topic, ct, retain=False)
        try:
            self._send_q.put_nowait(frame)
            return True
        except queue.Full:
            return False

    def _estimated_current_media(self) -> Dict[str, Any]:
        if not self.current_media:
            return {}
        media = dict(self.current_media)
        if not media.get("paused") and self._current_media_ts > 0:
            elapsed_ms = max(0, int((time.time() - self._current_media_ts) * 1000))
            media["pos_ms"] = max(0, int(media.get("pos_ms") or 0)) + elapsed_ms
        return media

    # --- Comandi di controllo pubblici (Leader) ---
    def send_media(
        self,
        source: str,
        media_id: str,
        title: str = "",
        pos_ms: int = 0,
        paused: bool = False,
        extra: Optional[Dict[str, Any]] = None,
        module_version: str = "",
        watchparty_protocol: int = WATCHPARTY_PROTOCOL,
    ) -> bool:
        src = str(source or "").strip().lower()
        if not is_valid_wp_source(src):
            raise ValueError(f"Sorgente WatchParty non valida: {src}")
        media = {
            "source": src,
            "media_id": _sanitize_text(media_id, 128),
            "title": _sanitize_text(title, 160),
            "pos_ms": max(0, min(_MAX_POS_MS, int(pos_ms))),
            "paused": bool(paused),
            "extra": _sanitize_extra(extra),
            "module_version": _sanitize_module_version(module_version),
            "watchparty_protocol": _sanitize_wp_protocol(watchparty_protocol, default=WATCHPARTY_PROTOCOL),
        }
        self.current_media = media
        self._current_media_ts = time.time()
        return self._publish_packet({"type": "media", **media})

    def send_playback_control(self, action: str, pos_ms: int, paused: bool) -> bool:
        if action not in ("play", "pause", "seek", "sync"):
            raise ValueError(f"Azione WatchParty non valida: {action}")
        if self.current_media:
            self.current_media["pos_ms"] = max(0, int(pos_ms))
            self.current_media["paused"] = bool(paused)
            self._current_media_ts = time.time()
        return self._publish_packet({
            "type": action,
            "pos_ms": max(0, int(pos_ms)),
            "paused": bool(paused),
            "source": self.current_media.get("source", ""),
            "media_id": self.current_media.get("media_id", ""),
        })

    def send_chat(self, text: str) -> bool:
        clean = _sanitize_text(text, 500, single_line=False)
        if not clean or not self._running:
            return False
        ok = self._publish_packet({"type": "chat", "text": clean})
        if ok:
            msg_item = {
                "id": uuid.uuid4().hex[:12],
                "sender_id": self.client_id,
                "nick": self.nickname,
                "is_leader": self.is_leader,
                "text": clean,
                "ts": round(time.time(), 3),
                "is_self": True,
            }
            with self._lock:
                self.chat_messages.append(msg_item)
                if len(self.chat_messages) > 80:
                    self.chat_messages = self.chat_messages[-60:]
            self._emit({"event": "chat", "sender_id": self.client_id, "nick": self.nickname, "packet": msg_item})
        return ok

    def request_sync(self) -> bool:
        if self.is_leader and self.current_media:
            return self._publish_packet({"type": "media", **self._estimated_current_media()})
        return self._publish_packet({"type": "req_sync"})

    def reconnect(self, wait_connected: float = 8.0) -> Dict[str, Any]:
        if not self.room_code:
            return self.get_state()
        self._close_stream()
        if not self._running:
            return self._start(wait_connected=wait_connected)
        self._ready_ev.clear()
        self._ready_ev.wait(timeout=wait_connected)
        return self.get_state()

    def prune_stale_peers(self, max_age_sec: float = _PEER_TIMEOUT_SEC, now: Optional[float] = None) -> List[str]:
        t_now = time.time() if now is None else float(now)
        removed: List[str] = []
        for pid in list(self.peers.keys()):
            if pid == self.client_id:
                continue
            last_seen = float(self.peers[pid].get("last_seen") or 0.0)
            if (t_now - last_seen) > max_age_sec:
                self.peers.pop(pid, None)
                removed.append(pid)
                if not self.is_leader and self._verified_leader_sender_id and pid == self._verified_leader_sender_id:
                    self.leader_disconnected = True
        return removed

    def _handle_incoming_payload(self, raw_bytes: bytes) -> None:
        if not raw_bytes or len(raw_bytes) > 8192:
            return
        try:
            pkt = _tw_wp._decrypt_wp_payload(self._enc_key, self._mac_key, raw_bytes)
        except Exception:
            return
        if not isinstance(pkt, dict):
            return
        sender = str(pkt.get("sender_id") or "").strip()
        if not sender or len(sender) > 48 or sender == self.client_id:
            return
        ptype = str(pkt.get("type") or "")
        if ptype not in ALLOWED_WP_TYPES:
            return
        if not _allow_rate(self._in_room_rate, "room", _MAX_ROOM_PKTS_PER_SEC):
            return
        now_m = time.monotonic()
        first_seen = self._peer_first_seen.setdefault(sender, now_m)
        in_handshake_grace = ptype in HANDSHAKE_TYPES and (now_m - first_seen) <= _HANDSHAKE_GRACE_SEC
        if not in_handshake_grace:
            if not _allow_rate(self._in_pkt_rate, sender, _MAX_PKTS_PER_SEC):
                return
            if ptype == "chat" and not _allow_rate(self._in_chat_rate, sender, _MAX_CHAT_PER_SEC):
                return
        mid = str(pkt.get("mid") or "").strip()
        if not mid or len(mid) > 80 or mid in self._seen_mids:
            return
        try:
            ts = float(pkt.get("ts"))  # type: ignore[arg-type]
            seq = int(pkt.get("seq"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return
        if ts <= 0 or seq <= self._last_seq_by_sender.get(sender, 0):
            return
        if ptype not in ("join", "hello", "ping", "pong", "req_sync", "leave"):
            adjusted_now = time.time() + self.clock_offset_sec
            if abs(adjusted_now - ts) > _TS_WINDOW_SEC:
                if ptype in LEADER_SIGNED_TYPES or (
                    self._verified_leader_sender_id and sender == self._verified_leader_sender_id
                ):
                    self.clock_skew_warning = True
                    self._emit({"event": "clock_skew", "error": "Controlla data e ora del PC"})
                return
        if ptype in LEADER_SIGNED_TYPES:
            if not self._leader_pk or not _tw_wp.verify_leader_packet(pkt, self._leader_pk, topic=self.topic):
                return
            self._verified_leader_sender_id = sender
            self.leader_disconnected = False

        # Validazione rigorosa campi media / playback prima di aggiornare stato
        clean_media: Optional[Dict[str, Any]] = None
        clean_pos_ms = 0
        if ptype == "media":
            src = str(pkt.get("source") or "").strip().lower()
            mid_val = _sanitize_text(pkt.get("media_id"), 128)
            if not is_valid_wp_source(src) or not mid_val:
                return
            try:
                clean_pos_ms = int(pkt.get("pos_ms") or 0)
            except (TypeError, ValueError):
                return
            if clean_pos_ms < 0 or clean_pos_ms > _MAX_POS_MS:
                return
            clean_media = {
                "source": src,
                "media_id": mid_val,
                "title": _sanitize_text(pkt.get("title"), 160),
                "pos_ms": clean_pos_ms,
                "paused": bool(pkt.get("paused")),
                "extra": _sanitize_extra(pkt.get("extra")),
                "module_version": _sanitize_module_version(pkt.get("module_version")),
                "watchparty_protocol": _sanitize_wp_protocol(pkt.get("watchparty_protocol"), default=1),
            }
        elif ptype in ("play", "pause", "seek", "sync"):
            try:
                clean_pos_ms = int(pkt.get("pos_ms") or 0)
            except (TypeError, ValueError):
                return
            if clean_pos_ms < 0 or clean_pos_ms > _MAX_POS_MS:
                return

        self._seen_mids.append(mid)
        self._last_seq_by_sender[sender] = seq
        nick = _sanitize_text(pkt.get("nick") or "Peer", 32) or "Peer"
        sender_is_leader = bool(self._verified_leader_sender_id and sender == self._verified_leader_sender_id)
        if ptype == "leave":
            self.peers.pop(sender, None)
            if not self.is_leader and sender_is_leader:
                self.leader_disconnected = True
        else:
            self.peers[sender] = {"nick": nick, "is_leader": sender_is_leader, "last_seen": time.time()}
            if sender_is_leader:
                self.leader_disconnected = False

        out_pkt: Dict[str, Any] = pkt
        if ptype == "join":
            self._publish_packet({"type": "hello"})
            if self.is_leader and self.current_media:
                self._publish_packet({"type": "media", **self._estimated_current_media()})
        elif ptype == "req_sync" and self.is_leader and self.current_media:
            self._publish_packet({"type": "media", **self._estimated_current_media()})
        elif ptype == "ping":
            if self.is_leader:
                self._publish_packet({"type": "pong", "t0": pkt.get("t0"), "t1": time.time()})
        elif ptype == "pong" and pkt.get("t0") is not None and pkt.get("t1") is not None:
            try:
                t0 = float(pkt["t0"])
                t1 = float(pkt["t1"])
            except (TypeError, ValueError):
                return
            t2 = time.time()
            rtt = max(0.0, t2 - t0)
            sample = t1 - (t0 + rtt / 2.0)
            self._clock_samples.append(sample)
            if len(self._clock_samples) >= 3:
                self.clock_offset_sec = float(statistics.median(self._clock_samples))
        elif ptype == "media" and clean_media is not None:
            self.current_media = clean_media
            self._current_media_ts = time.time()
            out_pkt = {**clean_media, "type": "media", "ts": ts}
        elif ptype in ("play", "pause", "seek", "sync"):
            self.current_media.update({
                "pos_ms": clean_pos_ms,
                "paused": bool(pkt.get("paused")),
            })
            self._current_media_ts = time.time()
            out_pkt = {"type": ptype, "pos_ms": clean_pos_ms, "paused": bool(pkt.get("paused")), "ts": ts}
        elif ptype == "chat":
            msg_text = _sanitize_text(pkt.get("text"), 500, single_line=False)
            if msg_text:
                msg_item = {
                    "id": mid,
                    "sender_id": sender,
                    "nick": nick,
                    "is_leader": sender_is_leader,
                    "text": msg_text,
                    "ts": round(time.time(), 3),
                    "is_self": False,
                }
                out_pkt = msg_item
                with self._lock:
                    self.chat_messages.append(msg_item)
                    if len(self.chat_messages) > 80:
                        self.chat_messages = self.chat_messages[-60:]

        self._emit({"event": ptype, "sender_id": sender, "nick": nick, "packet": out_pkt})

    def _run_loop(self) -> None:
        backoff = 1.5
        ever_connected = False
        while self._running:
            try:
                self.status = "reconnecting" if ever_connected else "connecting"
                st, b_name, tr = self._connect_with_failover()
                self._stream = st
                self.active_broker = b_name
                self.active_transport = tr
                if not self.locked_broker:
                    self.locked_broker = b_name
                if self.is_leader and self._leader_pk and self.room_code:
                    broker_tag = b_name
                    if b_name == "custom":
                        cprof = next((b for b in self._brokers if str(b.get("name") or "").lower() == "custom"), None)
                        if cprof and cprof.get("host"):
                            cport = int((cprof.get("endpoints") or (("tls", 8883, ""),))[0][1])
                            broker_tag = f"custom:{cprof['host']}:{cport}"
                    self.invite_token = build_scena_invite(self.room_code, self._leader_pk, broker_name=broker_tag)
                was_reconnecting = ever_connected
                self._connected = True
                ever_connected = True
                backoff = 1.5
                self.status = "connected"
                self.last_error = ""
                self._ready_ev.set()
                self._emit({"event": "connected", "broker": b_name, "transport": tr, "topic": self.topic})
                self._publish_packet({"type": "join"})
                if self.is_leader and was_reconnecting and self.current_media:
                    est = self._estimated_current_media()
                    self._publish_packet({"type": "media", **est})
                    self._publish_packet({
                        "type": "sync",
                        "pos_ms": int(est.get("pos_ms") or 0),
                        "paused": bool(est.get("paused")),
                        "source": est.get("source", ""),
                        "media_id": est.get("media_id", ""),
                    })
                peer_followup_at = 0.0
                peer_ping_times: List[float] = []
                if not self.is_leader:
                    now_m = time.monotonic()
                    self._publish_packet({"type": "ping", "t0": time.time()})
                    peer_ping_times = [now_m + 0.4, now_m + 0.8]
                    self._publish_packet({"type": "req_sync"})
                    peer_followup_at = now_m + 1.5

                last_ping = time.monotonic()
                last_presence = time.monotonic()
                while self._running:
                    if peer_ping_times and time.monotonic() >= peer_ping_times[0]:
                        peer_ping_times.pop(0)
                        self._publish_packet({"type": "ping", "t0": time.time()})
                    if peer_followup_at > 0 and time.monotonic() >= peer_followup_at:
                        peer_followup_at = 0.0
                        if not self.is_leader and not self.current_media:
                            self._publish_packet({"type": "req_sync"})
                    if (time.monotonic() - last_presence) >= 20.0:
                        last_presence = time.monotonic()
                        self._publish_packet({"type": "hello"})
                        if self.prune_stale_peers():
                            self._emit({"event": "peers_pruned"})
                    # Invia coda outbound
                    while True:
                        try:
                            frame = self._send_q.get_nowait()
                        except queue.Empty:
                            break
                        if frame is None:
                            return
                        st.sendall(frame)

                    if (time.monotonic() - last_ping) >= 12.0:
                        st.sendall(b"\xc0\x00")  # MQTT PINGREQ
                        last_ping = time.monotonic()

                    # Leggi inbound non-bloccante (timeout 0.35s)
                    try:
                        b0, payload = _tw_wp._mqtt_recv_packet(st)
                    except (socket.timeout, TimeoutError):
                        continue
                    pkt_type = (b0 >> 4) & 0x0F
                    flags = b0 & 0x0F
                    if pkt_type == 3:  # PUBLISH
                        if len(payload) >= 2:
                            tlen = (payload[0] << 8) | payload[1]
                            pub_topic = payload[2 : 2 + tlen].decode("utf-8", errors="ignore")
                            off = 2 + tlen
                            qos = (flags >> 1) & 0x03
                            if qos > 0:
                                off += 2
                            if off <= len(payload):
                                if self.is_leader and self._rendezvous_topic and pub_topic == self._rendezvous_topic:
                                    self._handle_rendezvous_payload(payload[off:])
                                else:
                                    self._handle_incoming_payload(payload[off:])
            except Exception as exc:
                self._connected = False
                self._close_stream()
                self.last_error = str(exc)
                if not self._running:
                    break
                if not ever_connected:
                    self._ready_ev.set()
                    break
                self.status = "reconnecting"
                self._emit({"event": "disconnected", "error": str(exc)})
                self._stop_ev.wait(timeout=backoff)
                backoff = min(backoff * 2.0, 30.0)

    def _send_knock_approval(self, kid: str, peer_pk_bytes: bytes) -> bool:
        if not self.is_leader or not self._rendezvous_topic or not self.invite_token:
            return False
        try:
            l_sk, l_pk = _x25519_generate()
            aes_key = _x25519_derive_aes_key(l_sk, peer_pk_bytes, self.short_code, kid)
            nonce_b64, ct_b64 = _rv_encrypt_invite(aes_key, self.invite_token, kid)
            resp = json.dumps(
                {
                    "t": "accept",
                    "kid": kid,
                    "lpk": base64.b64encode(l_pk).decode("ascii"),
                    "n": nonce_b64,
                    "ct": ct_b64,
                },
                separators=(",", ":"),
            ).encode("utf-8")
            frame = _tw_wp._mqtt_build_publish(self._rendezvous_topic, resp, retain=False)
            self._send_q.put_nowait(frame)
            return True
        except Exception:
            return False

    def _handle_rendezvous_payload(self, raw_bytes: bytes) -> None:
        if not self.is_leader or not self.short_code:
            return
        if time.time() > self.short_code_expires_at:
            return
        if not _allow_rate(self._rv_rate, "rv", limit=10, window=60.0):
            return
        try:
            msg = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            return
        if not isinstance(msg, dict) or str(msg.get("t") or "") != "knock":
            return
        kid = _sanitize_text(msg.get("kid"), 24)
        nick = _sanitize_text(msg.get("nick"), 32) or "Ospite"
        pk_b64 = str(msg.get("pk") or "").strip()
        if not kid or not pk_b64:
            return
        try:
            pk_bytes = base64.b64decode(pk_b64)
            if len(pk_bytes) != 32:
                return
        except Exception:
            return

        if self.room_mode == "open":
            self._send_knock_approval(kid, pk_bytes)
            return

        with self._lock:
            if len(self._pending_knocks) >= 20 and kid not in self._pending_knocks:
                return
            self._pending_knocks[kid] = {
                "id": kid,
                "nick": nick,
                "pk_b64": pk_b64,
                "ts": time.time(),
            }
        # Invia subito 'pending' al Peer così estende il timeout a 60s in attesa di approvazione
        try:
            pend = json.dumps({"t": "pending", "kid": kid}, separators=(",", ":")).encode("utf-8")
            self._send_q.put_nowait(_tw_wp._mqtt_build_publish(self._rendezvous_topic, pend, retain=False))
        except Exception:
            pass
        self._emit({"event": "knock", "nick": nick, "knock_id": kid})

    def approve_knock(self, knock_id: str) -> Dict[str, Any]:
        kid = str(knock_id or "").strip()
        with self._lock:
            item = self._pending_knocks.pop(kid, None)
        if item and item.get("pk_b64"):
            try:
                pk_bytes = base64.b64decode(str(item["pk_b64"]))
                self._send_knock_approval(kid, pk_bytes)
            except Exception:
                pass
        self._emit({"event": "knock_resolved", "knock_id": kid, "approved": True})
        return self.get_state()

    def reject_knock(self, knock_id: str) -> Dict[str, Any]:
        kid = str(knock_id or "").strip()
        with self._lock:
            self._pending_knocks.pop(kid, None)
        if self.is_leader and self._rendezvous_topic and kid:
            try:
                resp = json.dumps({"t": "reject", "kid": kid}, separators=(",", ":")).encode("utf-8")
                self._send_q.put_nowait(_tw_wp._mqtt_build_publish(self._rendezvous_topic, resp, retain=False))
            except Exception:
                pass
        self._emit({"event": "knock_resolved", "knock_id": kid, "approved": False})
        return self.get_state()

    def regenerate_short_code(self) -> Dict[str, Any]:
        if not self.is_leader or not self._connected:
            return self.get_state()
        self.short_code = generate_short_code()
        self.short_code_expires_at = time.time() + _SHORT_CODE_TTL_SEC
        self._rendezvous_topic = build_rendezvous_topic(self.short_code)
        with self._lock:
            self._pending_knocks.clear()
        try:
            self._send_q.put_nowait(_tw_wp._mqtt_build_subscribe(2, [self._rendezvous_topic], qos=0))
        except Exception:
            pass
        self._emit({"event": "short_code_updated", "short_code": self.short_code})
        return self.get_state()

    def get_state(self) -> Dict[str, Any]:
        self.prune_stale_peers()
        with self._lock:
            chats = list(self.chat_messages)
            knocks = [
                {"id": k["id"], "nick": k["nick"], "ts": k["ts"]}
                for k in self._pending_knocks.values()
            ]
        return {
            "ok": True,
            "status": self.status,
            "connected": self._connected,
            "is_leader": self.is_leader,
            "room_code": self.room_code,
            "invite_token": self.invite_token,
            "short_code": self.short_code,
            "short_code_expires_at": int(self.short_code_expires_at) if self.short_code_expires_at else 0,
            "room_mode": self.room_mode,
            "pending_knocks": knocks,
            "topic": self.topic,
            "broker": self.active_broker,
            "transport": self.active_transport,
            "peers": list(self.peers.values()),
            "current_media": self._estimated_current_media(),
            "chat_messages": chats,
            "clock_offset_sec": round(self.clock_offset_sec, 4),
            "clock_skew_warning": self.clock_skew_warning,
            "leader_disconnected": self.leader_disconnected,
            "watchparty_protocol": WATCHPARTY_PROTOCOL,
            "last_error": self.last_error,
        }
