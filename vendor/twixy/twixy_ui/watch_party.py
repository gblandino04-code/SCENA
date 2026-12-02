"""Modalità Sync Watch-Party a costo zero (MQTT TLS/WSS/TCP multi-broker + HKDF-SHA256 + Ed25519).

Architettura di sicurezza e sincronizzazione (Fasi 1-5):
- Fase 1 (Segreto & HKDF): segreto stanza da almeno 80 bit (16 caratteri Base32 `TWX-XXXX-XXXX-XXXX-XXXX`, fino a 128 bit)
  + link di invito che include la chiave pubblica Ed25519 del Leader (`TWX-XXXX-XXXX-XXXX-XXXX.<leader_pk_b32>`).
  Derivazione separata tramite HKDF-SHA256 (RFC 5869) con etichette `twixy-wp/topic`, `twixy-wp/enc`, `twixy-wp/mac`.
  Cifratura autenticata Encrypt-then-MAC (chiavi `enc_key` e `mac_key` separate, MAC a tempo costante su `nonce + ciphertext`).
  Rifiuto esplicito dei vecchi codici corti (< 16 caratteri Base32 / < 80 bit).
- Fase 2 (Autenticazione Leader Ed25519, Anti-Replay & Validazione):
  Implementazione RFC 8032 Ed25519. Il Leader genera una coppia di chiavi Ed25519 alla creazione della stanza e firma
  tutti i comandi di controllo (`media`, `sync`, `state_retained`, `pause`, `seek`, `channel`). Il campo `is_leader` non è
  mai considerato attendibile senza verifica crittografica Ed25519 contro la chiave pubblica del Leader.
  Anti-replay per `sender_id` con numero di sequenza `seq` strettamente crescente (`seq <= last_seq` scartato),
  deduplicazione `mid` e finestra temporale `ts` (±120s).
  Validazione rigorosa degli input (`channel` regex `^[a-z0-9_]{1,25}$`, `vod_id` solo numerico, `pos_ms` 0..100h,
  whitelist `type`, rimozione campi sconosciuti, pacchetti > 4 KB scartati prima della decifratura, link esterni in chat
  filtrati con `_confirm_external_link`).
- Fase 3 (Chat rate-limit & VOD Sync con Clock Offset e Speed 0.98x/1.02x):
  Chat limitata a 500 caratteri e rate-limit client-side in ingresso/uscita (max 4 msg/s per peer).
  Ping/pong periodico per stimare il clock offset di ogni peer; estrapolazione posizione VOD del Leader;
  soglie: < 0.3s nessuna azione, 0.3s..1.5s correzione graduale velocità (0.98x / 1.02x via MPV IPC con ripristino a 1.0x),
  > 1.5s seek diretto. Gestione stato `buffering` con pausa opzionale degli altri peer.
- Fase 4 (Trasporto 8883 -> WSS -> 1883, Retained State, Last Will, Custom Broker & JSON remoto):
  Fallback automatico per broker nell'ordine TLS :8883 -> WebSocket TLS (WSS con `_ws_send_frame`/`_ws_recv_frame`) -> TCP :1883.
  Stato Retained del Leader su sottotopic dedicato (`{topic}/retained`), accettato una sola volta all'ingresso con scadenza
  lato client e svuotato (`b""` retained) alla chiusura. Last Will (LWT) nel pacchetto CONNECT MQTT.
  Supporto `watch_party_custom_broker` nelle Impostazioni e fetch JSON remoto asincrono con fallback locale.
- Fase 5 (Espulsione onesta & Trasparenza metadati):
  Pulsante "Chiudi e ricrea stanza" (nuovo segreto + nuova chiave Ed25519 + pulizia retained) e "Ignora utente (locale)"
  dichiarato onestamente come filtro locale non crittografico. Informativa chiara sui metadati visibili ai broker pubblici.
"""

import base64
import collections
import hashlib
import hmac
import json
import os
import random
import re
import socket
import ssl
import struct
import threading
import time
import tkinter as tk
import webbrowser
import customtkinter as ctk

from . import _state
from .irc_chat import _connect_tcp_prefer_ipv4, _ws_recv_frame, _ws_send_frame
from .theme import THEME, _confirm_external_link, _install_chat_emoji_support

# =====================================================================
# CONFIGURAZIONE BROKER & COSTANTI DI PROTOCOLLO
# =====================================================================
# Ogni broker definisce gli endpoint in ordine obbligatorio: 8883 (TLS) -> WSS -> 1883 (TCP)
_DEFAULT_BROKER_PROFILES = (
    {
        "name": "emqx",
        "host": "broker.emqx.io",
        "endpoints": (
            ("tls", 8883, ""),
            ("wss", 8084, "/mqtt"),
            ("tcp", 1883, ""),
        ),
    },
    {
        "name": "mosquitto",
        "host": "test.mosquitto.org",
        "endpoints": (
            ("tls", 8883, ""),
            ("wss", 8081, "/mqtt"),
            ("tcp", 1883, ""),
        ),
    },
    {
        "name": "hivemq",
        "host": "broker.hivemq.com",
        "endpoints": (
            ("tls", 8883, ""),
            ("wss", 8884, "/mqtt"),
            ("tcp", 1883, ""),
        ),
    },
)

_REMOTE_BROKERS_JSON_URL = "https://raw.githubusercontent.com/twixy-app/config/main/watch_party_brokers.json"
_CACHED_REMOTE_BROKERS = None
_REMOTE_BROKERS_FETCHED = False

_ROOM_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_B32_VAL = {ch: idx for idx, ch in enumerate(_ROOM_ALPHABET)}
_MIN_SECRET_CHARS = 16  # 16 caratteri Base32 = 80 bit di entropia minima
_HKDF_SALT = b"twixy-watch-party-hkdf-salt-v2"

_MAX_PACKET_BYTES = 4096
_MAX_CHAT_CHARS = 500
_RATE_LIMIT_MAX_MSGS = 4
_RATE_LIMIT_WINDOW_SEC = 1.0
_TS_TOLERANCE_SEC = 120.0  # ±2 minuti per pacchetti normali
_RETAINED_MAX_AGE_SEC = 300.0  # Scadenza stato retained lato client (5 minuti)
_MAX_POS_MS = 360_000_000  # 100 ore in ms

_RE_CHANNEL = re.compile(r"^[a-z0-9_]{1,25}$")
_RE_VOD_ID = re.compile(r"^[0-9]{1,20}$")
_RE_URL = re.compile(r"(https?://[^\s<>\"']+)")

_ALLOWED_PACKET_TYPES = frozenset((
    "join",
    "hello",
    "leave",
    "leave_hint",
    "req_sync",
    "media",
    "sync",
    "state_retained",
    "pause",
    "seek",
    "chat",
    "ping",
    "pong",
    "buffering",
))

_LEADER_SIGNED_TYPES = frozenset((
    "media",
    "sync",
    "state_retained",
    "pause",
    "seek",
    "channel",
    "chat",
))

_BIDI_AND_INVISIBLE_CHARS = frozenset((
    "\u200b", "\u200c", "\u200d", "\u200e", "\u200f",
    "\u202a", "\u202b", "\u202c", "\u202d", "\u202e",
    "\u2060", "\u2061", "\u2062", "\u2063", "\u2064",
    "\u2066", "\u2067", "\u2068", "\u2069", "\ufeff",
))

_PEER_COLORS = (
    "#A78BFA",
    "#38BDF8",
    "#34D399",
    "#F472B6",
    "#FBBF24",
    "#FB923C",
    "#60A5FA",
    "#C084FC",
)


# =====================================================================
# FASE 1: HKDF-SHA256 (RFC 5869), SEGRETO 80+ BIT E AEAD SEPARATO
# =====================================================================
def hkdf_extract(salt, ikm):
    """RFC 5869 HKDF-Extract con HMAC-SHA256."""
    if not salt:
        salt = bytes(32)
    return hmac.new(bytes(salt), bytes(ikm), hashlib.sha256).digest()


def hkdf_expand(prk, info, length=32):
    """RFC 5869 HKDF-Expand con HMAC-SHA256."""
    info_b = info.encode("utf-8") if isinstance(info, str) else bytes(info or b"")
    out = bytearray()
    t_blk = b""
    counter = 1
    while len(out) < length:
        t_blk = hmac.new(bytes(prk), t_blk + info_b + bytes([counter]), hashlib.sha256).digest()
        out.extend(t_blk)
        counter += 1
    return bytes(out[:length])


def hkdf_sha256(ikm, salt, info, length=32):
    """RFC 5869 HKDF completo (Extract + Expand)."""
    return hkdf_expand(hkdf_extract(salt, ikm), info, length=length)


def _encode_b32_custom(raw_bytes):
    bits = 0
    nbits = 0
    out = []
    for b in bytes(raw_bytes):
        bits = (bits << 8) | b
        nbits += 8
        while nbits >= 5:
            nbits -= 5
            out.append(_ROOM_ALPHABET[(bits >> nbits) & 0x1F])
    if nbits > 0:
        out.append(_ROOM_ALPHABET[(bits << (5 - nbits)) & 0x1F])
    return "".join(out)


def _decode_b32_custom(s, expected_bytes=None):
    clean = "".join(ch for ch in str(s or "").upper() if ch in _B32_VAL)
    bits = 0
    nbits = 0
    out = bytearray()
    for ch in clean:
        bits = (bits << 5) | _B32_VAL[ch]
        nbits += 5
        if nbits >= 8:
            nbits -= 8
            out.append((bits >> nbits) & 0xFF)
    res = bytes(out)
    if expected_bytes is not None:
        if len(res) < expected_bytes:
            raise ValueError("Dati Base32 incompleti")
        res = res[:expected_bytes]
    return res


def _split_invite_parts(raw_input):
    """Estrae (code_part, leader_pubkey_b32) da un invito o URL `twixy://wp/TWX-XXXX...<sep><pubkey>`."""
    s = str(raw_input or "").strip()
    if s.lower().startswith("twixy://wp/"):
        s = s[len("twixy://wp/") :].strip("/")
    pub_b32 = ""
    for sep in (".", "#", "?pk=", "&pk="):
        if sep in s:
            s, pub_b32 = s.split(sep, 1)
            break
    pub_clean = "".join(ch for ch in pub_b32.upper() if ch in _B32_VAL)
    return s.strip(), pub_clean


def _normalize_room_code(raw_code):
    code_part, _ = _split_invite_parts(raw_code)
    raw_up = str(code_part or "").strip().upper()
    had_dash_prefix = raw_up.startswith("TWX-")
    s = "".join(ch for ch in raw_up if ch.isalnum())
    if s.startswith("TWX") and (had_dash_prefix or len(s) >= (_MIN_SECRET_CHARS + 3)):
        s = s[3:]
    return s


def _format_room_code(raw_code):
    norm = _normalize_room_code(raw_code)
    if not norm:
        return ""
    groups = [norm[i : i + 4] for i in range(0, len(norm), 4)]
    return "TWX-" + "-".join(groups)


def _generate_room_code(length=16):
    """Genera un codice stanza ad alta entropia: 16 caratteri Base32 = 80 bit (o 26 caratteri = 128 bit)."""
    n_chars = max(_MIN_SECRET_CHARS, int(length or _MIN_SECRET_CHARS))
    n_bytes = (n_chars * 5 + 7) // 8
    secret_b32 = _encode_b32_custom(os.urandom(n_bytes))[:n_chars]
    return _format_room_code(secret_b32)


def build_invite_token(room_code, leader_pk_bytes):
    """Costruisce la stringa di invito completa che incorpora il segreto a 80+ bit e la chiave pubblica Ed25519 del Leader."""
    fmt_code = _format_room_code(room_code)
    if not leader_pk_bytes:
        return fmt_code
    pk_b32 = _encode_b32_custom(bytes(leader_pk_bytes))
    return f"{fmt_code}.{pk_b32}"


def parse_invite_token(raw_invite):
    """Restituisce `(formatted_code, leader_pk_bytes_or_none)` validando il segreto (>= 80 bit) ed eventuale chiave Ed25519."""
    code_part, pk_b32 = _split_invite_parts(raw_invite)
    norm, _topic, _ek, _mk = _derive_room_crypto(code_part)
    leader_pk = None
    if pk_b32:
        leader_pk = _decode_b32_custom(pk_b32, expected_bytes=32)
    return _format_room_code(norm), leader_pk


def _derive_room_crypto(raw_code):
    """Deriva topic MQTT, enc_key e mac_key separati tramite HKDF-SHA256 (RFC 5869) con etichette distinte:
    - `twixy-wp/topic`
    - `twixy-wp/enc`
    - `twixy-wp/mac`
    Rifiuta esplicitamente codici con meno di 80 bit (< 16 caratteri Base32)."""
    norm = _normalize_room_code(raw_code)
    if not norm:
        raise ValueError("Inserisci un codice o invito Watch-Party valido.")
    if len(norm) < _MIN_SECRET_CHARS:
        raise ValueError(
            f"Codice stanza troppo corto ({len(norm)} caratteri, minimo {_MIN_SECRET_CHARS} per 80 bit di sicurezza). "
            "I vecchi codici brevi a 6 caratteri non sono accettati: usa il nuovo invito completo."
        )
    if any(ch not in _B32_VAL for ch in norm):
        raise ValueError("Il codice stanza contiene caratteri non validi (alfabeto Base32 richiesto).")

    ikm = _decode_b32_custom(norm)
    prk = hkdf_extract(_HKDF_SALT, ikm)
    topic_bytes = hkdf_expand(prk, b"twixy-wp/topic", 16)
    enc_key = hkdf_expand(prk, b"twixy-wp/enc", 32)
    mac_key = hkdf_expand(prk, b"twixy-wp/mac", 32)
    topic = f"twixy/wp_v2/{topic_bytes.hex()}"
    return norm, topic, enc_key, mac_key


def _xor_keystream(enc_key, nonce, data_bytes):
    out = bytearray(len(data_bytes))
    n = len(data_bytes)
    offset = 0
    counter = 0
    while offset < n:
        blk = hmac.new(enc_key, b"ctr:" + nonce + struct.pack("!I", counter), hashlib.sha256).digest()
        take = min(32, n - offset)
        for i in range(take):
            out[offset + i] = data_bytes[offset + i] ^ blk[i]
        offset += take
        counter += 1
    return bytes(out)


def _encrypt_wp_payload(enc_key, mac_key, payload_dict):
    """Cifratura autenticata Encrypt-then-MAC con chiavi `enc_key` e `mac_key` separate.
    Il MAC copre `nonce (12B) + ciphertext`."""
    if not isinstance(enc_key, (bytes, bytearray)) or not isinstance(mac_key, (bytes, bytearray)):
        raise TypeError("enc_key e mac_key devono essere bytes separati")
    if hmac.compare_digest(bytes(enc_key), bytes(mac_key)):
        raise ValueError("enc_key e mac_key non possono coincidere")
    raw = json.dumps(payload_dict, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(raw) + 28 > _MAX_PACKET_BYTES:
        raise ValueError("Payload troppo grande (> 4 KB)")
    nonce = os.urandom(12)
    ct = _xor_keystream(enc_key, nonce, raw)
    tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()[:16]
    return nonce + tag + ct


def _decrypt_wp_payload(enc_key, mac_key, packet_bytes):
    """Controlla il limite di 4 KB e verifica il MAC a tempo costante su `nonce + ciphertext` prima di decifrare."""
    if not packet_bytes or len(packet_bytes) <= 28 or len(packet_bytes) > _MAX_PACKET_BYTES:
        return None
    nonce = packet_bytes[:12]
    tag = packet_bytes[12:28]
    ct = packet_bytes[28:]
    exp_tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, exp_tag):
        return None
    try:
        pt = _xor_keystream(enc_key, nonce, ct)
        obj = json.loads(pt.decode("utf-8"))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


# =====================================================================
# FASE 2: ED25519 (RFC 8032), FIRMA LEADER, ANTI-REPLAY & VALIDAZIONE
# =====================================================================
_ED_P = (1 << 255) - 19
_ED_L = (1 << 252) + 27742317777372353535851937790883648493
_ED_D = (-121665 * pow(121666, _ED_P - 2, _ED_P)) % _ED_P
_ED_I = pow(2, (_ED_P - 1) // 4, _ED_P)
_ED_BY = (4 * pow(5, _ED_P - 2, _ED_P)) % _ED_P
_ED_BX = 15112221349535400772501151409588531511454012693041857206046113283949847762202
_ED_B_EXT = (_ED_BX, _ED_BY, 1, (_ED_BX * _ED_BY) % _ED_P)


def _ed_point_add(P, Q):
    """Addizione veloce in coordinate estese omogenee (X, Y, Z, T) su curva Twisted Edwards (RFC 8032)."""
    X1, Y1, Z1, T1 = P
    X2, Y2, Z2, T2 = Q
    A = ((Y1 - X1) * (Y2 - X2)) % _ED_P
    B = ((Y1 + X1) * (Y2 + X2)) % _ED_P
    C = (2 * _ED_D * T1 * T2) % _ED_P
    D = (2 * Z1 * Z2) % _ED_P
    E = (B - A) % _ED_P
    F = (D - C) % _ED_P
    G = (D + C) % _ED_P
    H = (B + A) % _ED_P
    return (E * F) % _ED_P, (G * H) % _ED_P, (F * G) % _ED_P, (E * H) % _ED_P


def _ed_scalar_mult(k, P):
    Q = (0, 1, 1, 0)
    cur = P
    n = int(k)
    while n > 0:
        if n & 1:
            Q = _ed_point_add(Q, cur)
        cur = _ed_point_add(cur, cur)
        n >>= 1
    return Q


def _ed_encode_point(P):
    X, Y, Z, _T = P
    zi = pow(Z, _ED_P - 2, _ED_P)
    x = (X * zi) % _ED_P
    y = (Y * zi) % _ED_P
    b = bytearray(int(y).to_bytes(32, "little"))
    if x & 1:
        b[31] |= 0x80
    return bytes(b)


def _ed_decode_point(b):
    if not isinstance(b, (bytes, bytearray)) or len(b) != 32:
        raise ValueError("Ed25519 point must be 32 bytes")
    y_int = int.from_bytes(b, "little")
    x_sign = (y_int >> 255) & 1
    y = y_int & ((1 << 255) - 1)
    if y >= _ED_P:
        raise ValueError("Ed25519 y out of range")
    y2 = (y * y) % _ED_P
    u = (y2 - 1) % _ED_P
    v = (_ED_D * y2 + 1) % _ED_P
    v3 = (v * v * v) % _ED_P
    v7 = (v3 * v3 * v) % _ED_P
    x = (u * v3 * pow(u * v7, (_ED_P - 5) // 8, _ED_P)) % _ED_P
    v_x2 = (v * x * x) % _ED_P
    if v_x2 == u:
        pass
    elif v_x2 == (-u) % _ED_P:
        x = (x * _ED_I) % _ED_P
    else:
        raise ValueError("Point not on Ed25519 curve")
    if x == 0 and x_sign == 1:
        raise ValueError("Invalid x=0 with sign=1")
    if (x & 1) != x_sign:
        x = _ED_P - x
    return (x, y, 1, (x * y) % _ED_P)


def ed25519_generate_keypair(seed_32=None):
    """Genera coppia di chiavi Ed25519 `(sk_32_bytes, pk_32_bytes)` conforme a RFC 8032."""
    sk = bytes(seed_32) if seed_32 is not None else os.urandom(32)
    if len(sk) != 32:
        raise ValueError("Ed25519 secret key seed must be 32 bytes")
    h = bytearray(hashlib.sha512(sk).digest())
    h[0] &= 248
    h[31] &= 127
    h[31] |= 64
    a = int.from_bytes(h[:32], "little")
    A = _ed_scalar_mult(a, _ED_B_EXT)
    return sk, _ed_encode_point(A)


def ed25519_sign(sk_32, msg_bytes):
    """Firma un messaggio con chiave privata Ed25519 (RFC 8032), restituendo 64 byte."""
    sk = bytes(sk_32)
    msg = msg_bytes.encode("utf-8") if isinstance(msg_bytes, str) else bytes(msg_bytes)
    h = bytearray(hashlib.sha512(sk).digest())
    h[0] &= 248
    h[31] &= 127
    h[31] |= 64
    a = int.from_bytes(h[:32], "little")
    prefix = bytes(h[32:64])
    A_enc = _ed_encode_point(_ed_scalar_mult(a, _ED_B_EXT))
    r = int.from_bytes(hashlib.sha512(prefix + msg).digest(), "little") % _ED_L
    R_enc = _ed_encode_point(_ed_scalar_mult(r, _ED_B_EXT))
    k = int.from_bytes(hashlib.sha512(R_enc + A_enc + msg).digest(), "little") % _ED_L
    S = (r + k * a) % _ED_L
    return R_enc + int(S).to_bytes(32, "little")


def _ed_is_small_order(P):
    """Restituisce True se il punto P appartiene al sottogruppo di torsione di ordine <= 8 (cofattore 8)."""
    X, Y, Z, _T = _ed_scalar_mult(8, P)
    return (X % _ED_P) == 0 and (Y % _ED_P) == (Z % _ED_P)


def ed25519_verify(pk_32, msg_bytes, sig_64):
    """Verifica una firma Ed25519 a 64 byte rispetto alla chiave pubblica a 32 byte (RFC 8032).
    Nota: l'aritmetica big-int Python non è a tempo costante su sk, accettabile per firma/verifica di comandi room."""
    try:
        pk = bytes(pk_32)
        sig = bytes(sig_64)
        if len(pk) != 32 or len(sig) != 64:
            return False
        msg = msg_bytes.encode("utf-8") if isinstance(msg_bytes, str) else bytes(msg_bytes)
        R_enc = sig[:32]
        S = int.from_bytes(sig[32:64], "little")
        if S >= _ED_L:
            return False
        A = _ed_decode_point(pk)
        R = _ed_decode_point(R_enc)
        if _ed_is_small_order(A) or _ed_is_small_order(R):
            return False
        # Verifica codifica canonica del punto pubblico e di R
        if _ed_encode_point(A) != pk or _ed_encode_point(R) != R_enc:
            return False
        k = int.from_bytes(hashlib.sha512(R_enc + pk + msg).digest(), "little") % _ED_L
        lhs = _ed_scalar_mult(S, _ED_B_EXT)
        rhs = _ed_point_add(R, _ed_scalar_mult(k, A))
        return hmac.compare_digest(_ed_encode_point(lhs), _ed_encode_point(rhs))
    except Exception:
        return False


def _canonical_control_bytes(pkt, topic=""):
    """Serializzazione canonica senza ambiguità che copre TUTTI i campi del pacchetto (escluso `leader_sig`)
    e vincola la firma al `topic` della stanza (impedendo replay cross-room o alterazione di metadati come titolo/info)."""
    payload_copy = {k: v for k, v in pkt.items() if k != "leader_sig"}
    envelope = {
        "topic": str(topic or ""),
        "pkt": payload_copy,
    }
    return json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_leader_packet(pkt, leader_sk, leader_pk, topic=""):
    """Aggiunge `leader_pk` e `leader_sig` (Ed25519) coprendo l'intero pacchetto e il `topic` della stanza."""
    out = dict(pkt)
    out["v"] = 2
    out["leader_pk"] = _encode_b32_custom(leader_pk)
    out.pop("leader_sig", None)
    msg_b = _canonical_control_bytes(out, topic=topic)
    sig = ed25519_sign(leader_sk, msg_b)
    out["leader_sig"] = _encode_b32_custom(sig)
    return out


def verify_leader_packet(pkt, expected_leader_pk, topic=""):
    """Verifica che l'intero pacchetto `pkt` sia firmato con la chiave Ed25519 del Leader per `topic`."""
    if not expected_leader_pk or not isinstance(pkt, dict):
        return False
    try:
        pkt_pk_b32 = str(pkt.get("leader_pk") or "")
        pkt_sig_b32 = str(pkt.get("leader_sig") or "")
        if not pkt_pk_b32 or not pkt_sig_b32:
            return False
        pkt_pk = _decode_b32_custom(pkt_pk_b32, expected_bytes=32)
        if not hmac.compare_digest(pkt_pk, bytes(expected_leader_pk)):
            return False
        sig = _decode_b32_custom(pkt_sig_b32, expected_bytes=64)
        msg_b = _canonical_control_bytes(pkt, topic=topic)
        return ed25519_verify(expected_leader_pk, msg_b, sig)
    except Exception:
        return False


def _sanitize_plain_text(s, max_len):
    """Rimuove controlli C0 (0x00-0x1F), DEL/C1 (0x7F-0x9F) e caratteri Unicode bidi/invisibili usati per spoofing."""
    raw = str(s or "")
    out = []
    for ch in raw:
        if ch in _BIDI_AND_INVISIBLE_CHARS:
            continue
        cp = ord(ch)
        if ch == "\n" or (32 <= cp < 127) or cp >= 160:
            out.append(ch)
    return "".join(out).strip()[:max_len]


def validate_wp_packet(pkt):
    """Valida e sanitizza rigorosamente un pacchetto di rete decifrato prima che tocchi player, MPV IPC o UI.
    Restituisce un nuovo dizionario con i soli campi in whitelist, oppure `None` se un campo è invalido/malevolo."""
    if not isinstance(pkt, dict):
        return None
    p_type = str(pkt.get("type") or "").strip()
    if p_type not in _ALLOWED_PACKET_TYPES:
        return None

    sender_id = str(pkt.get("sender_id") or "").strip().lower()
    if not re.match(r"^[a-f0-9]{8,24}$", sender_id):
        return None

    mid = str(pkt.get("mid") or "").strip()
    if not mid or len(mid) > 80:
        return None

    try:
        seq = int(pkt.get("seq"))
        if seq < 1 or seq > (1 << 50):
            return None
    except Exception:
        return None

    try:
        ts = float(pkt.get("ts"))
        if ts <= 0:
            return None
    except Exception:
        return None

    sender_nick = _sanitize_plain_text(pkt.get("sender_nick") or "Amico", 22).replace("\n", " ")
    if not sender_nick:
        sender_nick = "Amico"

    clean = {
        "v": int(pkt.get("v") or 2),
        "type": p_type,
        "mid": mid,
        "sender_id": sender_id,
        "sender_nick": sender_nick,
        "seq": seq,
        "ts": round(ts, 3),
    }

    if "leader_pk" in pkt and "leader_sig" in pkt:
        l_pk = "".join(c for c in str(pkt.get("leader_pk") or "").upper() if c in _B32_VAL)
        l_sig = "".join(c for c in str(pkt.get("leader_sig") or "").upper() if c in _B32_VAL)
        if len(l_pk) <= 64 and len(l_sig) <= 120:
            clean["leader_pk"] = l_pk
            clean["leader_sig"] = l_sig

    if p_type in ("media", "sync", "state_retained"):
        mk = str(pkt.get("media_kind") or "none").strip().lower()
        if mk not in ("live", "vod", "none"):
            return None
        ch = str(pkt.get("channel") or "").strip()
        if ch and not _RE_CHANNEL.match(ch):
            return None
        vid = str(pkt.get("vod_id") or "").strip()
        if vid and not _RE_VOD_ID.match(vid):
            return None
        if mk == "live" and not ch:
            return None
        if mk == "vod" and not vid:
            return None
        raw_pos = pkt.get("pos_ms", 0)
        if isinstance(raw_pos, bool):
            return None
        try:
            pos_ms = int(raw_pos or 0)
        except Exception:
            return None
        if pos_ms < 0 or pos_ms > _MAX_POS_MS:
            return None

        clean["media_kind"] = mk
        clean["channel"] = ch
        clean["vod_id"] = vid
        clean["pos_ms"] = pos_ms
        clean["paused"] = bool(pkt.get("paused", False))

        if mk == "live" and isinstance(pkt.get("stream_info"), dict):
            si = pkt["stream_info"]
            clean["stream_info"] = {
                "login": ch,
                "display_name": _sanitize_plain_text(si.get("display_name") or ch, 40).replace("\n", " "),
                "title": _sanitize_plain_text(si.get("title") or "", 180).replace("\n", " "),
                "game": _sanitize_plain_text(si.get("game") or "Live", 80).replace("\n", " "),
            }
        elif mk == "vod" and isinstance(pkt.get("vod_info"), dict):
            vi = pkt["vod_info"]
            clean["vod_info"] = {
                "id": vid,
                "channel": ch,
                "display_name": _sanitize_plain_text(vi.get("display_name") or ch, 40).replace("\n", " "),
                "title": _sanitize_plain_text(vi.get("title") or "VOD", 180).replace("\n", " "),
                "game": _sanitize_plain_text(vi.get("game") or "Archivio VOD", 80).replace("\n", " "),
            }

    elif p_type == "pause":
        try:
            pos_ms = int(pkt.get("pos_ms") or 0)
        except Exception:
            return None
        if pos_ms < 0 or pos_ms > _MAX_POS_MS:
            return None
        clean["paused"] = bool(pkt.get("paused", False))
        clean["is_vod"] = bool(pkt.get("is_vod", False))
        clean["pos_ms"] = pos_ms
        clean["media_kind"] = str(pkt.get("media_kind") or "")
        clean["channel"] = str(pkt.get("channel") or "").lower()
        clean["vod_id"] = str(pkt.get("vod_id") or "")

    elif p_type == "seek":
        try:
            pos_ms = int(pkt.get("pos_ms") or 0)
        except Exception:
            return None
        if pos_ms < 0 or pos_ms > _MAX_POS_MS:
            return None
        clean["pos_ms"] = pos_ms
        clean["media_kind"] = str(pkt.get("media_kind") or "")
        clean["channel"] = str(pkt.get("channel") or "").lower()
        clean["vod_id"] = str(pkt.get("vod_id") or "")
        clean["paused"] = bool(pkt.get("paused", False))

    elif p_type == "chat":
        raw_txt = str(pkt.get("text") or "")
        if len(raw_txt) > _MAX_CHAT_CHARS:
            return None
        txt = _sanitize_plain_text(raw_txt, _MAX_CHAT_CHARS)
        if not txt:
            return None
        clean["text"] = txt

    elif p_type == "ping":
        try:
            clean["t0"] = float(pkt.get("t0"))
        except Exception:
            return None

    elif p_type == "pong":
        try:
            clean["t0"] = float(pkt.get("t0"))
            clean["t1"] = float(pkt.get("t1"))
            clean["target_id"] = str(pkt.get("target_id") or "").strip().lower()[:24]
        except Exception:
            return None

    elif p_type == "buffering":
        try:
            pos_ms = int(pkt.get("pos_ms") or 0)
        except Exception:
            pos_ms = 0
        if pos_ms < 0 or pos_ms > _MAX_POS_MS:
            return None
        clean["buffering"] = bool(pkt.get("buffering", False))
        clean["pos_ms"] = pos_ms

    return clean


class ReplayProtector:
    """Filtro anti-replay basato su `mid`, `seq` strettamente crescente per `sender_id` e finestra `ts` (±2 min)."""

    def __init__(self, ts_tolerance_sec=_TS_TOLERANCE_SEC, max_mids=600):
        self.ts_tolerance_sec = float(ts_tolerance_sec)
        self._seen_mids = set()
        self._seen_order = collections.deque(maxlen=max_mids)
        self._peer_max_seq = {}  # sender_id -> last accepted seq
        self.last_reject_reason = ""
        self.last_clock_skew_sec = 0.0
        self._lock = threading.Lock()

    def reset(self):
        with self._lock:
            self._seen_mids.clear()
            self._seen_order.clear()
            self._peer_max_seq.clear()
            self.last_reject_reason = ""
            self.last_clock_skew_sec = 0.0

    def register_outgoing(self, mid):
        with self._lock:
            if len(self._seen_order) >= self._seen_order.maxlen:
                old = self._seen_order.popleft()
                self._seen_mids.discard(old)
            self._seen_mids.add(mid)
            self._seen_order.append(mid)

    def check_and_accept(self, pkt, now_ts=None, max_age_override=None, peer_clock_offset_sec=0.0):
        if not isinstance(pkt, dict):
            return False
        p_type = str(pkt.get("type") or "")
        mid = str(pkt.get("mid") or "")
        sender_id = str(pkt.get("sender_id") or "")
        if not mid or not sender_id:
            return False

        # Punto 1: `leave_hint` (Last Will del broker) è esentato da finestra ts e non altera _peer_max_seq
        if p_type == "leave_hint":
            with self._lock:
                if mid in self._seen_mids:
                    self.last_reject_reason = "dup_mid"
                    return False
                if len(self._seen_order) >= self._seen_order.maxlen:
                    old = self._seen_order.popleft()
                    self._seen_mids.discard(old)
                self._seen_mids.add(mid)
                self._seen_order.append(mid)
                return True

        try:
            seq = int(pkt.get("seq"))
            ts = float(pkt.get("ts"))
        except Exception:
            return False
        if seq < 1:
            return False

        now = float(now_ts if now_ts is not None else time.time()) + float(peer_clock_offset_sec or 0.0)
        tol = float(max_age_override if max_age_override is not None else self.ts_tolerance_sec)
        skew = abs(now - ts)
        if skew > tol:
            self.last_reject_reason = "clock_skew"
            self.last_clock_skew_sec = skew
            return False

        with self._lock:
            if mid in self._seen_mids:
                self.last_reject_reason = "dup_mid"
                return False
            seq_lane = "ctrl" if p_type in ("media", "sync", "state_retained", "pause", "seek") else "other"
            seq_key = (sender_id, seq_lane)
            last_seq = self._peer_max_seq.get(seq_key, 0)
            if seq <= last_seq:
                self.last_reject_reason = "old_seq"
                return False
            self._peer_max_seq[seq_key] = seq
            if len(self._seen_order) >= self._seen_order.maxlen:
                old = self._seen_order.popleft()
                self._seen_mids.discard(old)
            self._seen_mids.add(mid)
            self._seen_order.append(mid)
            self.last_reject_reason = ""
            return True


class PeerRateLimiter:
    """Rate limiter sliding-window (es. max 4 messaggi/secondo per peer)."""

    def __init__(self, max_events=_RATE_LIMIT_MAX_MSGS, window_sec=_RATE_LIMIT_WINDOW_SEC):
        self.max_events = int(max_events)
        self.window_sec = float(window_sec)
        self._buckets = {}
        self._lock = threading.Lock()

    def allow(self, peer_id, now_mono=None):
        now = float(now_mono if now_mono is not None else time.monotonic())
        key = str(peer_id or "local")
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                dq = collections.deque()
                self._buckets[key] = dq
            cutoff = now - self.window_sec
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_events:
                return False
            dq.append(now)
            return True


# =====================================================================
# FASE 3: CALCOLO OFFSET D'OROLOGIO E SOGLIE SYNC VOD (0.3s / 1.5s)
# =====================================================================
def compute_vod_sync_action(my_pos_ms, leader_pos_ms, leader_sent_ts, now_ts=None, leader_clock_offset_sec=0.0, leader_paused=False):
    """Calcola la posizione VOD attesa dal Leader (compensando tempo di volo e offset d'orologio) e decide l'azione:
    - scarto < 0.3s (300 ms): `('noop', expected_ms, 1.0)`
    - scarto tra 0.3s e 1.5s (300..1500 ms): `('speed', expected_ms, 1.02 o 0.98)`
    - scarto > 1.5s (> 1500 ms): `('seek', expected_ms, 1.0)`
    """
    now = float(now_ts if now_ts is not None else time.time())
    if leader_paused:
        elapsed_sec = 0.0
    else:
        est_leader_now = now + float(leader_clock_offset_sec or 0.0)
        elapsed_sec = max(0.0, min(12.0, est_leader_now - float(leader_sent_ts or now)))
    expected_ms = max(0, min(_MAX_POS_MS, int(round(float(leader_pos_ms) + elapsed_sec * 1000.0))))
    drift_ms = expected_ms - int(my_pos_ms)
    abs_drift = abs(drift_ms)
    if abs_drift < 300:
        return "noop", expected_ms, 1.0
    if abs_drift <= 1500:
        if leader_paused:
            return "seek", expected_ms, 1.0
        spd = 1.02 if drift_ms > 0 else 0.98
        return "speed", expected_ms, spd
    return "seek", expected_ms, 1.0


# =====================================================================
# FASE 4: PROTOCOLLO MQTT v3.1.1 (TLS :8883 -> WSS -> TCP :1883, Retained, LWT)
# =====================================================================
def _mqtt_encode_varlen(length):
    out = bytearray()
    while True:
        digit = length % 128
        length //= 128
        if length > 0:
            digit |= 0x80
        out.append(digit)
        if length == 0:
            break
    return bytes(out)


def _mqtt_encode_str(s):
    b = s.encode("utf-8") if isinstance(s, str) else bytes(s)
    return struct.pack("!H", len(b)) + b


def _mqtt_build_connect(client_id, keepalive=25, will_topic="", will_payload=b"", will_retain=False):
    """Costruisce pacchetto MQTT CONNECT con supporto Last Will and Testament (LWT) e Will Retain."""
    flags = 0x02  # CleanSession
    payload = _mqtt_encode_str(client_id)
    if will_topic:
        flags |= 0x04  # Will Flag (QoS 0)
        if will_retain:
            flags |= 0x20  # Will Retain
        wp = bytes(will_payload or b"")
        payload += _mqtt_encode_str(will_topic) + struct.pack("!H", len(wp)) + wp
    var_hdr = _mqtt_encode_str("MQTT") + bytes([0x04, flags]) + struct.pack("!H", int(keepalive))
    body = var_hdr + payload
    return bytes([0x10]) + _mqtt_encode_varlen(len(body)) + body


def _mqtt_build_subscribe(packet_id, topics, qos=0):
    if isinstance(topics, (str, bytes)):
        topics = [topics]
    body = bytearray(struct.pack("!H", int(packet_id) & 0xFFFF))
    for t in topics:
        body.extend(_mqtt_encode_str(t))
        body.append(int(qos) & 0x03)
    return bytes([0x82]) + _mqtt_encode_varlen(len(body)) + bytes(body)


def _mqtt_build_publish(topic, payload_bytes, retain=False):
    hdr = 0x31 if retain else 0x30
    body = _mqtt_encode_str(topic) + bytes(payload_bytes or b"")
    return bytes([hdr]) + _mqtt_encode_varlen(len(body)) + body


class _WSMQTTTransport:
    """Adattatore stream-like sopra WebSocket TLS (riusa `_ws_send_frame` e `_ws_recv_frame` di `irc_chat.py`)."""

    def __init__(self, tls_sock):
        self._sock = tls_sock
        self._rx_buf = bytearray()

    def settimeout(self, t):
        self._sock.settimeout(t)

    def sendall(self, data):
        _ws_send_frame(self._sock, 0x2, bytes(data))

    def recv(self, n):
        while not self._rx_buf:
            op, payload = _ws_recv_frame(self._sock)
            if op == 0x8:  # Close
                return b""
            if op == 0x9:  # Ping -> Pong
                try:
                    _ws_send_frame(self._sock, 0xA, payload)
                except Exception:
                    pass
                continue
            if payload:
                self._rx_buf.extend(payload)
        take = min(n, len(self._rx_buf))
        out = bytes(self._rx_buf[:take])
        del self._rx_buf[:take]
        return out

    def close(self):
        try:
            _ws_send_frame(self._sock, 0x8, b"")
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass


def _open_wss_mqtt_stream(host, port, path="/mqtt", timeout=6.0):
    raw = _connect_tcp_prefer_ipv4(host, port, timeout=timeout)
    ctx = ssl.create_default_context()
    tls = ctx.wrap_socket(raw, server_hostname=host)
    tls.settimeout(timeout)
    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
    ws_path = path if str(path or "").startswith("/") else f"/{path or 'mqtt'}"
    req = (
        f"GET {ws_path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {ws_key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"Sec-WebSocket-Protocol: mqtt\r\n\r\n"
    )
    tls.sendall(req.encode("ascii"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        ch = tls.recv(4096)
        if not ch:
            tls.close()
            raise EOFError("WSS MQTT handshake EOF")
        buf += ch
    if b"101" not in buf.split(b"\r\n", 1)[0]:
        tls.close()
        raise RuntimeError("WSS MQTT upgrade rejected")
    return _WSMQTTTransport(tls)


def _mqtt_recv_exact(stream, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.recv(n - len(buf))
        if not chunk:
            raise EOFError("MQTT stream closed")
        buf.extend(chunk)
    return bytes(buf)


def _mqtt_recv_packet(stream):
    b0 = _mqtt_recv_exact(stream, 1)[0]
    multiplier = 1
    rem_len = 0
    while True:
        encoded = _mqtt_recv_exact(stream, 1)[0]
        rem_len += (encoded & 127) * multiplier
        if (encoded & 128) == 0:
            break
        multiplier *= 128
        if multiplier > 128 * 128 * 128:
            raise ValueError("Invalid MQTT remaining length")
    if rem_len > _MAX_PACKET_BYTES * 2:
        raise ValueError("MQTT packet exceeds safety limit")
    body = _mqtt_recv_exact(stream, rem_len) if rem_len > 0 else b""
    return b0, body


def _parse_custom_broker_spec(raw_spec):
    """Converte una stringa broker personalizzato (es. `mqtt.miosito.it:8883` o `wss://host:8084/mqtt`) in profilo."""
    s = str(raw_spec or "").strip()
    if not s:
        return None
    scheme = ""
    if "://" in s:
        scheme, s = s.split("://", 1)
        scheme = scheme.lower()
    path = "/mqtt"
    if "/" in s:
        s, p_rest = s.split("/", 1)
        path = "/" + p_rest
    host = s
    port = None
    if ":" in s:
        h_part, p_part = s.rsplit(":", 1)
        try:
            port = int(p_part)
            host = h_part.strip()
        except Exception:
            host = s.strip()
    host = host.strip()
    if not host:
        return None
    if scheme in ("wss", "ws"):
        p = port or 8084
        eps = (("wss", p, path), ("tls", 8883, ""), ("tcp", 1883, ""))
    elif scheme in ("mqtts", "ssl", "tls") or port == 8883:
        p = port or 8883
        eps = (("tls", p, ""), ("wss", 8084, path), ("tcp", 1883, ""))
    elif port is not None:
        eps = (("tls", port, ""), ("tcp", port, ""))
    else:
        eps = (("tls", 8883, ""), ("wss", 8084, path), ("tcp", 1883, ""))
    return {"name": "custom", "host": host, "endpoints": eps}


_ALLOWED_REMOTE_PORTS = frozenset((8883, 8084, 8884, 8081, 443, 1883))
_RE_SAFE_HOSTNAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")


def _is_public_safe_hostname(host):
    """Rifiuta IP privati, loopback, link-local o hostname non FQDN per liste broker scaricate da rete."""
    import ipaddress
    h = str(host or "").strip().lower()
    if not h or h == "localhost" or h.endswith(".local") or h.endswith(".internal"):
        return False
    try:
        ip = ipaddress.ip_address(h)
        return bool(ip.is_global and not ip.is_private and not ip.is_loopback and not ip.is_link_local and not ip.is_reserved)
    except ValueError:
        pass
    return bool(_RE_SAFE_HOSTNAME.match(h))


def validate_remote_broker_list(raw_json_bytes):
    """Punto 4: Valida rigorosamente un JSON di broker remoti (dimensione <= 8 KB, max 4 voci,
    solo hostname pubblici validi, trasporti in ('tls', 'wss', 'tcp') e porte in whitelist)."""
    if not raw_json_bytes or len(raw_json_bytes) > 8192:
        return None
    try:
        data = json.loads(raw_json_bytes.decode("utf-8") if isinstance(raw_json_bytes, (bytes, bytearray)) else str(raw_json_bytes))
    except Exception:
        return None
    if not isinstance(data, list) or not data:
        return None
    valid = []
    for item in data[:4]:
        if not isinstance(item, dict):
            continue
        host = str(item.get("host") or "").strip().lower()
        if not _is_public_safe_hostname(host):
            continue
        raw_eps = item.get("endpoints")
        if not isinstance(raw_eps, list) or not raw_eps:
            continue
        eps = []
        for e in raw_eps[:4]:
            if not isinstance(e, (list, tuple)) or len(e) < 2:
                continue
            tr = str(e[0] or "").strip().lower()
            if tr not in ("tls", "wss", "tcp"):
                continue
            try:
                pt = int(e[1])
            except Exception:
                continue
            if pt not in _ALLOWED_REMOTE_PORTS:
                continue
            path = str(e[2] if len(e) > 2 else "").strip()
            if path and (not path.startswith("/") or len(path) > 32 or any(c in path for c in ("\r", "\n", " "))):
                continue
            eps.append((tr, pt, path))
        if eps:
            valid.append({"name": str(item.get("name") or host)[:24], "host": host, "endpoints": tuple(eps)})
    return tuple(valid) if valid else None


def _fetch_remote_brokers_async(remote_url=""):
    global _CACHED_REMOTE_BROKERS, _REMOTE_BROKERS_FETCHED
    url = str(remote_url or "").strip()
    if not url or not url.startswith("https://") or _REMOTE_BROKERS_FETCHED:
        return
    _REMOTE_BROKERS_FETCHED = True

    def _worker():
        global _CACHED_REMOTE_BROKERS
        try:
            import urllib.request
            ctx = ssl.create_default_context()
            req = urllib.request.Request(url, headers={"User-Agent": "TwixyWatchParty/2.0"})
            with urllib.request.urlopen(req, timeout=2.0, context=ctx) as resp:
                raw = resp.read(8193)
            parsed = validate_remote_broker_list(raw)
            if parsed:
                _CACHED_REMOTE_BROKERS = parsed
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True, name="twixy_wp_broker_list").start()


def _get_active_broker_profiles(app):
    cfg = getattr(app, "config_data", None) or {}
    remote_url = str(cfg.get("watch_party_brokers_json_url") or "").strip()
    if remote_url:
        _fetch_remote_brokers_async(remote_url)
    custom_raw = str(cfg.get("watch_party_custom_broker") or "").strip()
    custom_prof = _parse_custom_broker_spec(custom_raw)
    if custom_prof is not None:
        return (custom_prof,)
    if _CACHED_REMOTE_BROKERS:
        return _CACHED_REMOTE_BROKERS
    return _DEFAULT_BROKER_PROFILES


class _MQTTBrokerLink:
    """Connessione resiliente a un broker MQTT che prova automaticamente 8883 (TLS) -> WSS -> 1883 (TCP)."""

    def __init__(self, profile, topic, retained_topic, will_topic, will_payload, will_retain, on_payload_cb, on_status_cb):
        self.profile = profile
        self.host = str(profile["host"])
        self.endpoints = tuple(profile["endpoints"])
        self.topic = topic
        self.retained_topic = retained_topic
        self.will_topic = will_topic
        self.will_payload = will_payload
        self.will_retain = bool(will_retain)
        self.on_payload_cb = on_payload_cb
        self.on_status_cb = on_status_cb
        self.stream = None
        self.connected = False
        self.active_transport = ""
        self.stopped = False
        self._send_lock = threading.Lock()
        self._client_id = f"twixy_{os.urandom(8).hex()}"

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name=f"twixy_mqtt_{self.host}").start()

    def stop(self):
        self.stopped = True
        self.connected = False
        st = self.stream
        self.stream = None
        if st is not None:
            try:
                with self._send_lock:
                    st.sendall(b"\xe0\x00")
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass

    def publish(self, raw_bytes, topic_override=None, retain=False):
        st = self.stream
        if not self.connected or st is None or self.stopped:
            return False
        tgt = topic_override or self.topic
        pkt = _mqtt_build_publish(tgt, raw_bytes, retain=retain)
        try:
            with self._send_lock:
                st.sendall(pkt)
            return True
        except Exception:
            self.connected = False
            return False

    def _open_endpoint(self, transport, port, path):
        if transport == "wss":
            return _open_wss_mqtt_stream(self.host, port, path=path or "/mqtt", timeout=5.5)
        raw = _connect_tcp_prefer_ipv4(self.host, port, timeout=5.5)
        if transport == "tls":
            ctx = ssl.create_default_context()
            tls = ctx.wrap_socket(raw, server_hostname=self.host)
            tls.settimeout(7.5)
            return tls
        raw.settimeout(7.5)
        return raw

    def _loop(self):
        backoff = 1.0
        ep_idx = 0
        while not self.stopped:
            st = None
            transport, port, path = self.endpoints[ep_idx % len(self.endpoints)]
            try:
                st = self._open_endpoint(transport, port, path)
                if self.stopped:
                    st.close()
                    return

                conn_pkt = _mqtt_build_connect(
                    self._client_id,
                    keepalive=25,
                    will_topic=self.will_topic or "",
                    will_payload=self.will_payload or b"",
                    will_retain=self.will_retain,
                )
                with self._send_lock:
                    st.sendall(conn_pkt)
                p_type, body = _mqtt_recv_packet(st)
                if (p_type & 0xF0) != 0x20 or len(body) < 2 or body[1] != 0:
                    raise RuntimeError("MQTT CONNACK rejected")

                sub_topics = [self.topic, self.retained_topic] if self.retained_topic else [self.topic]
                with self._send_lock:
                    st.sendall(_mqtt_build_subscribe(1, sub_topics, qos=0))
                p_type, _sub_body = _mqtt_recv_packet(st)
                if (p_type & 0xF0) not in (0x90, 0x30):
                    raise RuntimeError("MQTT SUBACK invalid")

                self.stream = st
                self.connected = True
                self.active_transport = f"{transport.upper()}:{port}"
                backoff = 1.5
                try:
                    self.on_status_cb(True)
                except Exception:
                    pass

                if (p_type & 0xF0) == 0x30:
                    self._handle_publish(p_type, _sub_body)

                st.settimeout(12.0)
                last_ping = time.monotonic()
                while not self.stopped and self.connected:
                    now_m = time.monotonic()
                    if (now_m - last_ping) >= 18.0:
                        with self._send_lock:
                            st.sendall(b"\xc0\x00")
                        last_ping = now_m
                    try:
                        pt, pb = _mqtt_recv_packet(st)
                    except socket.timeout:
                        with self._send_lock:
                            st.sendall(b"\xc0\x00")
                        last_ping = time.monotonic()
                        continue
                    top_nib = pt & 0xF0
                    if top_nib == 0x30:
                        self._handle_publish(pt, pb)
                    elif top_nib == 0xD0:
                        pass
                    elif top_nib == 0xE0:
                        break
            except Exception:
                # Passa all'endpoint successivo nell'ordine 8883 -> WSS -> 1883
                ep_idx = (ep_idx + 1) % len(self.endpoints)
            finally:
                was_conn = self.connected
                self.connected = False
                self.stream = None
                if st is not None:
                    try:
                        st.close()
                    except Exception:
                        pass
                if was_conn and not self.stopped:
                    try:
                        self.on_status_cb(False)
                    except Exception:
                        pass
            if self.stopped:
                return
            time.sleep(backoff)
            backoff = min(6.0, backoff * 1.4)

    def _handle_publish(self, hdr_byte, body):
        if len(body) < 2:
            return
        t_len = struct.unpack("!H", body[:2])[0]
        pos = 2 + t_len
        if pos > len(body):
            return
        topic_str = body[2:pos].decode("utf-8", errors="replace")
        qos = (hdr_byte >> 1) & 0x03
        if qos > 0:
            pos += 2
        if pos > len(body):
            return
        payload = body[pos:]
        if not payload or len(payload) > _MAX_PACKET_BYTES:
            return
        is_retained = bool(hdr_byte & 0x01) or (topic_str == self.retained_topic)
        try:
            self.on_payload_cb(payload, is_retained)
        except Exception:
            pass


# =====================================================================
# SESSIONE WATCH-PARTY COMPLETA
# =====================================================================
class WatchPartySession:
    def __init__(self, app):
        self.app = app
        self.active = False
        self.is_leader = False
        self.room_code = ""
        self.invite_token = ""
        self.topic = ""
        self.retained_topic = ""
        self.enc_key = b""
        self.mac_key = b""
        self.peer_id = os.urandom(6).hex()
        self.seq = 0
        self.nick = self._get_default_nick()
        self.leader_sk = b""
        self.leader_pk = b""
        self.expected_leader_pk = None
        self.leader_id = ""
        self.leader_nick = ""
        self.peers = {}  # peer_id -> {"nick", "is_leader", "last_seen", "color", "clock_offsets", "buffering"}
        self.ignored_peers = set()  # peer_id ignorati localmente (Fase 5)
        self.allow_guest_pause = True  # Di default tutti possono mettere pausa (disattivabile se si vuole solo Leader)
        self.pause_on_peer_buffering = True
        self._peer_buffering_paused_us = False
        self._links = []
        self.replay_guard = ReplayProtector()
        self.rate_limiter_in = PeerRateLimiter()
        self.rate_limiter_out = PeerRateLimiter()
        self._lock = threading.Lock()
        self._hb_job = None
        self._speed_restore_job = None
        self._buf_timeout_job = None
        self._peer_buf_cooldowns = {}
        self._clock_skew_warned = False
        self._vod_speed_altered = False
        self._retained_accepted = False
        self._code_hidden = False
        self.unread_count = 0
        self._last_seek_broadcast_mono = 0.0
        self._pending_seek_ms = None
        self._pending_seek_job = None
        self._pending_remote_seek_ms = None
        self._pending_remote_seek_job = None
        self._last_remote_seek_mono = 0.0
        self._last_remote_seek_target_ms = None
        self._last_local_pause_mono = 0.0
        self._last_remote_media_sig = None
        self._last_remote_media_switch_mono = 0.0
        self._last_join_sent_mono = 0.0
        self._pending_remote_pause_job = None
        self._live_watchdog_job = None
        self._live_watchdog_retried_sig = None
        self._consecutive_sync_drift_count = 0
        self._consecutive_sync_drift_sign = 0
        self._last_local_buffering = False

    def _get_default_nick(self):
        cfg = getattr(self.app, "config_data", None) or {}
        saved = _sanitize_plain_text(cfg.get("watch_party_nick") or "", 22).replace("\n", " ")
        if saved:
            return saved
        tw_user = _sanitize_plain_text(cfg.get("username") or "", 22).replace("\n", " ")
        if tw_user:
            return tw_user
        return f"Amico_{random.randint(100, 999)}"

    def set_nick(self, new_nick):
        n = _sanitize_plain_text(new_nick or "", 22).replace("\n", " ")
        if not n:
            return self.nick
        old_nick = self.nick
        self.nick = n
        cfg = getattr(self.app, "config_data", None)
        if isinstance(cfg, dict):
            cfg["watch_party_nick"] = n
            try:
                if hasattr(self.app, "save_config"):
                    self.app.save_config()
            except Exception:
                pass
        if self.active and old_nick != n:
            self.peers[self.peer_id] = {
                "nick": self.nick,
                "is_leader": self.is_leader,
                "last_seen": time.monotonic(),
                "color": self._color_for_peer(self.peer_id),
            }
            if self.is_leader:
                self.leader_nick = self.nick
            self.send_packet({"type": "hello"})
            _refresh_wp_status_widgets(self.app)
        return self.nick

    def _color_for_peer(self, pid):
        h = int(hashlib.md5(str(pid or "").encode("utf-8")).hexdigest()[:6], 16)
        return _PEER_COLORS[h % len(_PEER_COLORS)]

    def connected_brokers_count(self):
        return sum(1 for lnk in self._links if lnk.connected)

    def _next_seq(self):
        with self._lock:
            self.seq += 1
            return self.seq

    def _build_lwt_encrypted_packet(self):
        """Punto 1: Pacchetto `leave_hint` esentato da finestra ts/seq, usato solo come indizio di disconnessione."""
        try:
            pkt = {
                "v": 2,
                "type": "leave_hint",
                "mid": f"{self.peer_id}_lwt_{os.urandom(4).hex()}",
                "sender_id": self.peer_id,
                "sender_nick": self.nick,
                "seq": 1,
                "ts": round(time.time(), 3),
            }
            return _encrypt_wp_payload(self.enc_key, self.mac_key, pkt)
        except Exception:
            return b""

    def start_room(self, raw_invite, as_leader=False, allow_unverified_tofu=False):
        self.stop_room(silent=True)
        fmt_code, invite_pk = parse_invite_token(raw_invite)
        if not as_leader and invite_pk is None and not allow_unverified_tofu:
            raise ValueError(
                "Invito incompleto: manca la chiave pubblica Ed25519 del Leader (.pubkey). "
                "Chiedi al Leader di premere il pulsante 'Copia' per inviarti l'invito completo."
            )
        norm, topic, enc_key, mac_key = _derive_room_crypto(fmt_code)

        self.peer_id = os.urandom(6).hex()
        self.seq = 0
        self.replay_guard.reset()
        self.ignored_peers.clear()
        self._peer_buf_cooldowns.clear()
        self._clock_skew_warned = False
        self._retained_accepted = False
        self.room_code = fmt_code
        self.topic = topic
        self.retained_topic = f"{topic}/retained"
        self.enc_key = enc_key
        self.mac_key = mac_key
        self.is_leader = bool(as_leader)

        if self.is_leader:
            self.leader_sk, self.leader_pk = ed25519_generate_keypair()
            self.expected_leader_pk = self.leader_pk
            self.invite_token = build_invite_token(self.room_code, self.leader_pk)
            self.leader_id = self.peer_id
            self.leader_nick = self.nick
            # Punto 1: per il Leader il Will MQTT pulisce automaticamente il retained state sul broker in caso di crash
            will_topic = self.retained_topic
            will_payload = b""
            will_retain = True
        else:
            self.leader_sk = b""
            self.leader_pk = b""
            self.expected_leader_pk = invite_pk
            self.invite_token = build_invite_token(self.room_code, invite_pk) if invite_pk else self.room_code
            self.leader_id = ""
            self.leader_nick = ""
            will_topic = self.topic
            will_payload = self._build_lwt_encrypted_packet()
            will_retain = False

        self.active = True
        self._last_remote_media_sig = None
        self.peers = {
            self.peer_id: {
                "nick": self.nick,
                "is_leader": self.is_leader,
                "last_seen": time.monotonic(),
                "color": self._color_for_peer(self.peer_id),
            }
        }

        profiles = _get_active_broker_profiles(self.app)
        self._links = []
        for prof in profiles[:2]:
            lnk = _MQTTBrokerLink(
                profile=prof,
                topic=self.topic,
                retained_topic=self.retained_topic,
                will_topic=will_topic,
                will_payload=will_payload,
                will_retain=will_retain,
                on_payload_cb=self._on_raw_mqtt_payload,
                on_status_cb=self._on_broker_status_change,
            )
            self._links.append(lnk)
            lnk.start()

        role_str = "Leader 👑 (Ed25519)" if self.is_leader else (
            "Ospite 🎉 (Leader Ed25519 verificato)" if self.expected_leader_pk else "Ospite 🎉"
        )
        _append_wp_system_msg(
            self.app,
            f"Stanza {self.room_code} attiva ({role_str}). HKDF-SHA256 + Ed25519 attivi.",
        )
        _refresh_wp_status_widgets(self.app)
        _update_deck_wp_button(self.app)
        self._schedule_heartbeat()

    def rotate_room_and_copy(self):
        """Fase 5 (Espulsione onesta): chiude la stanza corrente (svuotando il retained) e ne crea una nuova
        con nuovo segreto a 80 bit e nuova chiave Ed25519, copiando il nuovo invito negli appunti."""
        self.stop_room(silent=False)
        new_code = _generate_room_code()
        self.start_room(new_code, as_leader=True)
        try:
            self.app.clipboard_clear()
            self.app.clipboard_append(self.invite_token)
        except Exception:
            pass
        _append_wp_system_msg(
            self.app,
            "🔄 Vecchia stanza chiusa e nuova stanza creata! Il nuovo invito è stato copiato negli appunti: invialo solo agli amici che vuoi invitare.",
        )

    def toggle_ignore_peer(self, target_peer_id):
        pid = str(target_peer_id or "")
        if not pid or pid == self.peer_id:
            return
        p_info = self.peers.get(pid) or {}
        p_nick = p_info.get("nick") or pid[:6]
        if pid in self.ignored_peers:
            self.ignored_peers.discard(pid)
            _append_wp_system_msg(self.app, f"🔊 Hai riattivato i messaggi di {p_nick} (filtro locale).")
        else:
            self.ignored_peers.add(pid)
            _append_wp_system_msg(
                self.app,
                f"🔇 Hai ignorato {p_nick} (filtro locale: i suoi messaggi chat/pausa sono nascosti sul tuo client).",
            )
        self.app._wp_last_top_sig = None
        _refresh_wp_status_widgets(self.app)

    def _restore_vod_normal_speed(self):
        if self._speed_restore_job is not None:
            try:
                self.app.after_cancel(self._speed_restore_job)
            except Exception:
                pass
            self._speed_restore_job = None
        if self._vod_speed_altered:
            self._vod_speed_altered = False
            try:
                eng_s = str(
                    getattr(self.app, "_cached_engine_str", "")
                    or (self.app.engine_var.get() if getattr(self.app, "engine_var", None) else "")
                )
                if "MPV" in eng_s and getattr(self.app, "mpv_proc", None):
                    self.app._send_mpv_ipc(["set_property", "speed", 1.0])
                elif getattr(self.app, "vlc_player", None) is not None:
                    self.app.vlc_player.set_rate(1.0)
            except Exception:
                pass

    def _cancel_aux_jobs(self):
        for _job_attr in ("_pending_remote_pause_job", "_live_watchdog_job"):
            _jid = getattr(self, _job_attr, None)
            if _jid is not None:
                try:
                    self.app.after_cancel(_jid)
                except Exception:
                    pass
                setattr(self, _job_attr, None)

    def stop_room(self, silent=False):
        for _job_attr in ("_hb_job", "_buf_timeout_job", "_pending_seek_job", "_pending_remote_seek_job", "_pending_remote_pause_job", "_live_watchdog_job"):
            _jid = getattr(self, _job_attr, None)
            if _jid is not None:
                try:
                    self.app.after_cancel(_jid)
                except Exception:
                    pass
                setattr(self, _job_attr, None)
        self._pending_seek_ms = None
        self._pending_remote_seek_ms = None
        self._last_remote_seek_mono = 0.0
        self._last_remote_seek_target_ms = None
        self._last_remote_media_switch_mono = 0.0
        self._last_join_sent_mono = 0.0
        self._live_watchdog_retried_sig = None
        self._consecutive_sync_drift_count = 0
        self._consecutive_sync_drift_sign = 0
        self._peer_buffering_paused_us = False
        self._restore_vod_normal_speed()
        if self.active:
            if self.is_leader and self.retained_topic:
                # Fase 4: svuota il messaggio retained sul broker pubblicando payload vuoto con retain=True
                for lnk in list(self._links):
                    try:
                        lnk.publish(b"", topic_override=self.retained_topic, retain=True)
                    except Exception:
                        pass
            if not silent:
                try:
                    self.send_packet({"type": "leave"})
                except Exception:
                    pass
        links = list(self._links)
        self._links = []
        for lnk in links:
            try:
                lnk.stop()
            except Exception:
                pass
        was_active = self.active
        self.active = False
        self.is_leader = False
        self.room_code = ""
        self.invite_token = ""
        self.topic = ""
        self.retained_topic = ""
        self.enc_key = b""
        self.mac_key = b""
        self.leader_sk = b""
        self.leader_pk = b""
        self.expected_leader_pk = None
        self.peers.clear()
        self.ignored_peers.clear()
        self.replay_guard.reset()
        self._last_remote_media_sig = None
        if was_active and not silent:
            _append_wp_system_msg(self.app, "Sei uscito dal Watch-Party.")
        _refresh_wp_status_widgets(self.app)
        _update_deck_wp_button(self.app)

    def _on_broker_status_change(self, is_up):
        if not self.active:
            return

        def _ui():
            if not self.active:
                return
            _refresh_wp_status_widgets(self.app)
            if is_up:
                now_m = time.monotonic()
                # Debounce `join` tra broker 1 e broker 2 per evitare doppi `media` che uccidono MPV all'avvio!
                if (now_m - float(self._last_join_sent_mono or 0.0)) >= 4.0:
                    self._last_join_sent_mono = now_m
                    self.send_packet({"type": "join"})
                    if self.is_leader:
                        self.broadcast_leader_sync(immediate=True)
                    else:
                        # Misura subito l'offset d'orologio col Leader entro <1s (evita falsi desync al join!)
                        self.send_packet({"type": "ping", "t0": round(time.time(), 4)})
                        try:
                            self.app.after(
                                1200,
                                lambda: self.send_packet({"type": "ping", "t0": round(time.time(), 4)})
                                if (self.active and not self.is_leader)
                                else None,
                            )
                        except Exception:
                            pass

        self._safe_ui(_ui)

    def _safe_ui(self, fn):
        if hasattr(self.app, "_safe_ui"):
            try:
                self.app._safe_ui(fn)
                return
            except Exception:
                pass
        try:
            self.app.after(0, fn)
        except Exception:
            pass

    def send_packet(self, data_dict, retain_on_subtopic=False):
        if not self.active or not self.enc_key or not self.mac_key:
            return False
        p_type = str(data_dict.get("type") or "")
        if p_type == "chat":
            if not self.rate_limiter_out.allow(self.peer_id):
                _append_wp_system_msg(self.app, "⚠ Stai scrivendo troppo velocemente (max 4 messaggi/sec).")
                return False

        pkt = dict(data_dict)
        pkt["v"] = 2
        seq = self._next_seq()
        mid = f"{self.peer_id}_{seq}_{os.urandom(3).hex()}"
        pkt["mid"] = mid
        pkt["sender_id"] = self.peer_id
        pkt["sender_nick"] = self.nick
        pkt["seq"] = seq
        pkt["ts"] = round(time.time(), 3)

        if self.is_leader and self.leader_sk and self.leader_pk and p_type in _LEADER_SIGNED_TYPES:
            pkt = sign_leader_packet(pkt, self.leader_sk, self.leader_pk, topic=self.topic)

        self.replay_guard.register_outgoing(mid)

        try:
            enc = _encrypt_wp_payload(self.enc_key, self.mac_key, pkt)
        except Exception:
            return False

        tgt_topic = self.retained_topic if retain_on_subtopic else self.topic
        sent_any = False
        for lnk in list(self._links):
            if lnk.publish(enc, topic_override=tgt_topic, retain=bool(retain_on_subtopic)):
                sent_any = True
        return sent_any

    def _get_peer_clock_offset(self, peer_id):
        p = self.peers.get(peer_id)
        if not p:
            return 0.0
        offs = list(p.get("clock_offsets") or [])
        if not offs:
            return 0.0
        s_offs = sorted(offs)
        return float(s_offs[len(s_offs) // 2])

    def _on_raw_mqtt_payload(self, raw_bytes, is_retained=False):
        if not self.active or not self.enc_key or not self.mac_key:
            return
        # Ordine controlli in ricezione: 1) Dimensione -> 2) MAC + Decrypt -> 3) Schema/Validazione -> 4) Dedup/Seq/Ts -> 5) Firma Ed25519
        if not raw_bytes or len(raw_bytes) <= 28 or len(raw_bytes) > _MAX_PACKET_BYTES:
            return
        if is_retained and (self.is_leader or self._retained_accepted):
            return

        raw_pkt = _decrypt_wp_payload(self.enc_key, self.mac_key, raw_bytes)
        if not isinstance(raw_pkt, dict):
            return
        pkt = validate_wp_packet(raw_pkt)
        if pkt is None:
            return
        sender_id = pkt["sender_id"]
        if sender_id == self.peer_id:
            return

        max_age = _RETAINED_MAX_AGE_SEC if is_retained else _TS_TOLERANCE_SEC
        peer_off = self._get_peer_clock_offset(sender_id)
        if not self.replay_guard.check_and_accept(pkt, max_age_override=max_age, peer_clock_offset_sec=peer_off):
            if self.replay_guard.last_reject_reason == "clock_skew" and not self._clock_skew_warned:
                self._clock_skew_warned = True
                skew_s = int(self.replay_guard.last_clock_skew_sec)
                self._safe_ui(
                    lambda sk=skew_s: _append_wp_system_msg(
                        self.app,
                        f"⚠ Pacchetto scartato per orologio di sistema non sincronizzato (scarto ~{sk}s > 120s). Verifica l'ora di Windows.",
                    )
                )
            return

        if is_retained:
            self._retained_accepted = True

        self._safe_ui(lambda p=pkt, ret=is_retained: self._handle_packet_ui(p, is_retained=ret))

    def _get_current_media_snapshot(self):
        ch = str(getattr(self.app, "current_channel", "") or "").strip().lower()
        if ch and not _RE_CHANNEL.match(ch):
            ch = ""
        is_vod = bool(getattr(self.app, "is_playing_vod", False))
        paused = bool(getattr(self.app, "is_paused", False))
        if is_vod:
            from .player_dvr import _vod_norm_curr_ms
            pos_ms = max(0, min(_MAX_POS_MS, int(_vod_norm_curr_ms(self.app))))
            v_info = dict(getattr(self.app, "_current_vod_info", None) or {})
            vid = str(getattr(self.app, "current_vod_id", "") or v_info.get("id") or "").strip()
            if vid and not _RE_VOD_ID.match(vid):
                vid = ""
            return {
                "media_kind": "vod" if vid else "none",
                "channel": ch,
                "vod_id": vid,
                "vod_info": {
                    "id": vid,
                    "channel": ch,
                    "display_name": str(v_info.get("display_name") or ch)[:40],
                    "title": str(v_info.get("title") or "VOD")[:180],
                    "game": str(v_info.get("game") or "Archivio VOD")[:80],
                },
                "pos_ms": pos_ms,
                "paused": paused,
            }
        s_info = dict(getattr(self.app, "current_stream_info", None) or {})
        return {
            "media_kind": "live" if ch else "none",
            "channel": ch,
            "vod_id": "",
            "stream_info": {
                "login": ch,
                "display_name": str(s_info.get("display_name") or ch)[:40],
                "title": str(s_info.get("title") or "")[:180],
                "game": str(s_info.get("game") or "Live")[:80],
            },
            "pos_ms": max(0, min(_MAX_POS_MS, int(getattr(self.app, "_bg_curr_ms", 0) or 0))),
            "paused": paused,
        }

    def broadcast_leader_sync(self, immediate=False):
        if not self.active or not self.is_leader:
            return
        if not immediate and getattr(self.app, "seeking_drag", False):
            return
        snap = self._get_current_media_snapshot()
        snap["type"] = "media" if immediate else "sync"
        self.send_packet(snap)
        if immediate and self.retained_topic:
            ret_snap = dict(snap)
            ret_snap["type"] = "state_retained"
            self.send_packet(ret_snap, retain_on_subtopic=True)

    def _check_local_vod_buffering(self):
        if not getattr(self.app, "is_playing_vod", False) or getattr(self.app, "is_paused", False):
            return False
        now_m = time.monotonic()
        # Durante l'avvio VOD o il settle di un seek, MPV/VLC carica i segmenti HLS: NON inviare falsi allarmi buffering!
        if (now_m - float(self._last_remote_media_switch_mono or 0.0)) < 8.0:
            return False
        if (now_m - float(self._last_remote_seek_mono or 0.0)) < 5.0:
            return False
        if now_m < float(getattr(self.app, "_vod_seek_lock_until", 0.0) or 0.0):
            return False
        try:
            eng_s = str(
                getattr(self.app, "_cached_engine_str", "")
                or (self.app.engine_var.get() if getattr(self.app, "engine_var", None) else "")
            )
            if "MPV" in eng_s and getattr(self.app, "mpv_proc", None):
                paused_cache = self.app._query_mpv_ipc_property("paused-for-cache")
                return bool(paused_cache)
        except Exception:
            pass
        return False

    def _schedule_heartbeat(self):
        if self._hb_job is not None:
            try:
                self.app.after_cancel(self._hb_job)
            except Exception:
                pass
            self._hb_job = None
        if not self.active or not getattr(self.app, "app_running", True):
            return

        def _tick():
            self._hb_job = None
            if not self.active or not getattr(self.app, "app_running", True):
                return
            now_m = time.monotonic()
            self.peers[self.peer_id] = {
                "nick": self.nick,
                "is_leader": self.is_leader,
                "last_seen": now_m,
                "color": self._color_for_peer(self.peer_id),
            }
            changed_peers = False
            for pid in list(self.peers.keys()):
                if pid != self.peer_id and (now_m - float(self.peers[pid].get("last_seen", 0.0))) > 22.0:
                    old_p = self.peers.pop(pid, None)
                    changed_peers = True
                    if old_p:
                        _append_wp_system_msg(self.app, f"👋 {old_p.get('nick', 'Utente')} si è disconnesso.")

            if self.is_leader:
                self.broadcast_leader_sync(immediate=False)
            else:
                self.send_packet({"type": "ping", "t0": round(time.time(), 4)})

            # Fase 3: segnala eventuale cambio di stato buffering su VOD
            cur_buf = self._check_local_vod_buffering()
            if cur_buf != self._last_local_buffering:
                self._last_local_buffering = cur_buf
                try:
                    from .player_dvr import _vod_norm_curr_ms
                    buf_pos_ms = max(0, min(_MAX_POS_MS, int(_vod_norm_curr_ms(self.app))))
                except Exception:
                    buf_pos_ms = int(getattr(self.app, "_bg_curr_ms", 0) or 0)
                self.send_packet({"type": "buffering", "buffering": cur_buf, "pos_ms": buf_pos_ms})

            if changed_peers:
                _update_deck_wp_button(self.app)
            _refresh_wp_status_widgets(self.app)
            self._schedule_heartbeat()

        try:
            self._hb_job = self.app.after(3500, _tick)
        except Exception:
            pass

    def _is_verified_leader_pkt(self, pkt):
        """Fase 2: restituisce True SOLO se il pacchetto supera la verifica di firma Ed25519 del Leader sul topic della stanza."""
        if self.is_leader or self.expected_leader_pk is None:
            return False
        return verify_leader_packet(pkt, self.expected_leader_pk, topic=self.topic)

    def _get_leader_clock_offset(self):
        return self._get_peer_clock_offset(self.leader_id)

    def _handle_packet_ui(self, pkt, is_retained=False):
        if not self.active:
            return
        p_type = pkt["type"]
        s_id = pkt["sender_id"]
        s_nick = pkt["sender_nick"]
        now_m = time.monotonic()

        # Punto 1: `leave_hint` da Last Will non rimuove subito il peer (potrebbe essere rigiocato),
        # ma accorcia la finestra di inattività a 6s così se non arriva un heartbeat reale viene rimosso.
        if p_type == "leave_hint":
            if s_id in self.peers:
                self.peers[s_id]["last_seen"] = min(float(self.peers[s_id].get("last_seen", now_m)), now_m - 16.0)
            return

        # Fase 2: la verifica Ed25519 (operazione più costosa) viene eseguita SOLO sui pacchetti che lo richiedono
        verified_leader = False
        if p_type in _LEADER_SIGNED_TYPES and "leader_sig" in pkt:
            verified_leader = self._is_verified_leader_pkt(pkt)
            if verified_leader:
                self.leader_id = s_id
                self.leader_nick = s_nick

        is_new_peer = s_id not in self.peers
        prev_peer = self.peers.get(s_id) or {}
        self.peers[s_id] = {
            "nick": s_nick,
            "is_leader": bool(verified_leader or prev_peer.get("is_leader", False)),
            "last_seen": now_m,
            "color": self._color_for_peer(s_id),
            "clock_offsets": prev_peer.get("clock_offsets") or collections.deque(maxlen=5),
            "buffering": prev_peer.get("buffering", False),
        }

        if is_new_peer and p_type != "leave" and not is_retained:
            role_tag = " (Leader 👑)" if verified_leader else ""
            _append_wp_system_msg(self.app, f"👋 {s_nick}{role_tag} è nella stanza.")
            _update_deck_wp_button(self.app)
            _refresh_wp_status_widgets(self.app)
            if self.is_leader:
                self.broadcast_leader_sync(immediate=True)
            elif p_type == "join":
                self.send_packet({"type": "hello"})

        if p_type == "ping":
            if not self.rate_limiter_in.allow(f"ping_{s_id}"):
                return
            self.send_packet({"type": "pong", "t0": pkt["t0"], "t1": round(time.time(), 4), "target_id": s_id})
            return

        if p_type == "pong":
            if pkt.get("target_id") == self.peer_id:
                t0 = float(pkt["t0"])
                t1 = float(pkt["t1"])
                t2 = time.time()
                rtt = t2 - t0
                if 0.0 <= rtt <= 5.0:
                    offset = ((t1 - t0) + (t1 - t2)) / 2.0
                    dq = self.peers[s_id].setdefault("clock_offsets", collections.deque(maxlen=5))
                    dq.append(offset)
            return

        if p_type == "join":
            if self.is_leader:
                self.broadcast_leader_sync(immediate=True)
            else:
                self.send_packet({"type": "hello"})
            return

        if p_type == "req_sync":
            if self.is_leader and self.rate_limiter_in.allow(f"req_{s_id}"):
                self.broadcast_leader_sync(immediate=True)
            return

        if p_type == "leave":
            removed = self.peers.pop(s_id, None)
            if removed:
                _append_wp_system_msg(self.app, f"👋 {s_nick} è uscito dal Watch-Party.")
                if removed.get("is_leader") and not self.is_leader:
                    _append_wp_system_msg(self.app, "👑 Il Leader ha chiuso o lasciato la stanza.")
            _update_deck_wp_button(self.app)
            _refresh_wp_status_widgets(self.app)
            return

        # Fase 5: filtro locale utenti ignorati
        if s_id in self.ignored_peers and not verified_leader:
            return

        if p_type == "chat":
            if not self.rate_limiter_in.allow(s_id):
                return
            #Il badge 👑 in chat compare SOLO se il messaggio chat stesso ha firma Ed25519 valida del Leader!
            _append_wp_chat_msg(
                self.app,
                s_nick,
                pkt["text"],
                color=self._color_for_peer(s_id),
                is_leader=verified_leader,
            )
            return

        if p_type == "buffering":
            if not self.rate_limiter_in.allow(f"buf_{s_id}"):
                return
            is_buf = bool(pkt.get("buffering", False))
            self.peers[s_id]["buffering"] = is_buf
            if self.pause_on_peer_buffering and getattr(self.app, "is_playing_vod", False):
                if is_buf and not getattr(self.app, "is_paused", False):
                    last_cd = float(self._peer_buf_cooldowns.get(s_id, 0.0) or 0.0)
                    if (now_m - last_cd) < 15.0:
                        return
                    self._peer_buf_cooldowns[s_id] = now_m
                    self._peer_buffering_paused_us = True
                    _append_wp_system_msg(self.app, f"⏳ {s_nick} è in buffering: pausa automatica (max 10s)...")
                    self._apply_remote_pause(True, True, -1)
                    if self._buf_timeout_job is not None:
                        try:
                            self.app.after_cancel(self._buf_timeout_job)
                        except Exception:
                            pass

                    def _auto_unpause_buf():
                        self._buf_timeout_job = None
                        if self.active and self._peer_buffering_paused_us and getattr(self.app, "is_paused", False):
                            self._peer_buffering_paused_us = False
                            _append_wp_system_msg(self.app, "▶️ Timeout attesa buffering (10s): ripresa riproduzione.")
                            self._apply_remote_pause(False, True, int(getattr(self.app, "_bg_curr_ms", 0) or 0))

                    try:
                        self._buf_timeout_job = self.app.after(10000, _auto_unpause_buf)
                    except Exception:
                        pass
                elif not is_buf and self._peer_buffering_paused_us and getattr(self.app, "is_paused", False):
                    if self._buf_timeout_job is not None:
                        try:
                            self.app.after_cancel(self._buf_timeout_job)
                        except Exception:
                            pass
                        self._buf_timeout_job = None
                    self._peer_buffering_paused_us = False
                    _append_wp_system_msg(self.app, f"▶️ {s_nick} ha finito il buffering: ripresa automatica.")
                    self._apply_remote_pause(False, True, -1)
            return

        if p_type == "pause":
            # Se proviene dal Leader deve avere firma Ed25519 valida; se da un ospite è accettato solo se allow_guest_pause è attivo
            if not verified_leader and not self.allow_guest_pause:
                return
            if not verified_leader and not self.rate_limiter_in.allow(f"ctrl_{s_id}"):
                return
            target_paused = bool(pkt.get("paused", False))
            pos_ms = int(pkt.get("pos_ms") or 0)
            is_vod_pkt = bool(pkt.get("is_vod", False))
            act_txt = "ha messo in pausa ⏸️" if target_paused else "ha ripreso la riproduzione ▶️"
            _append_wp_system_msg(self.app, f"{'👑 ' if verified_leader else ''}{s_nick} {act_txt}")
            self._apply_remote_pause(target_paused, is_vod_pkt, pos_ms)
            return

        if p_type == "seek":
            if not verified_leader and not self.allow_guest_pause:
                return
            if not verified_leader and not self.rate_limiter_in.allow(f"ctrl_{s_id}"):
                return
            # Se il Leader ha appena trasmesso un proprio seek, ignora eventuali seek ospite stantii in volo (<1.5s)
            if self.is_leader and not verified_leader:
                if (now_m - float(self._last_seek_broadcast_mono or 0.0)) < 1.5 or self._pending_seek_job is not None:
                    return
            pos_ms = int(pkt.get("pos_ms") or 0)
            if bool(getattr(self.app, "is_playing_vod", False)):
                self._schedule_remote_vod_seek(pos_ms, sender_nick=s_nick, verified_leader=verified_leader)
            return

        if p_type in ("media", "sync", "state_retained"):
            # Fase 2: i comandi di stato/canale/VOD DEVONO essere firmati dal Leader con Ed25519
            if not verified_leader or self.is_leader:
                return
            self._apply_leader_media_state(
                pkt,
                is_explicit=(p_type in ("media", "state_retained")),
                leader_nick=s_nick,
            )

    def _apply_remote_pause(self, target_paused, is_vod_pkt, pos_ms):
        self._restore_vod_normal_speed()
        cur_paused = bool(getattr(self.app, "is_paused", False))
        self.app._wp_applying_remote = True
        try:
            if cur_paused != target_paused:
                self.app.toggle_pause()
            elif not target_paused and not getattr(self.app, "is_playing_vod", False):
                if getattr(self.app, "_live_is_behind", False) or getattr(self.app, "_live_dvr_active", False):
                    self.app._jump_to_live_edge(force=True)
            if is_vod_pkt and getattr(self.app, "is_playing_vod", False) and pos_ms >= 0:
                from .player_dvr import _vod_norm_curr_ms, _vod_seek_logical
                my_pos = int(_vod_norm_curr_ms(self.app))
                if abs(my_pos - pos_ms) > 1500:
                    _vod_seek_logical(self.app, pos_ms)
        except Exception:
            pass
        finally:
            self.app._wp_applying_remote = False

    def _schedule_remote_vod_seek(self, target_ms, sender_nick="", verified_leader=False):
        """Coalesce rapid incoming VOD seeks (100ms trailing) so MPV/VLC never choke and final target always wins."""
        t_ms = max(0, min(_MAX_POS_MS, int(target_ms)))
        now_m = time.monotonic()
        self._pending_remote_seek_ms = t_ms
        self._last_remote_seek_target_ms = t_ms

        def _flush(nick=sender_nick, is_ldr=verified_leader):
            self._pending_remote_seek_job = None
            val = self._pending_remote_seek_ms
            self._pending_remote_seek_ms = None
            if val is None or not self.active or not getattr(self.app, "is_playing_vod", False):
                return
            if nick:
                _fmt = getattr(_state.core, "format_seconds_hms", lambda s: f"{int(s)}s")
                _append_wp_system_msg(self.app, f"⏩ {'👑 ' if is_ldr else ''}{nick} è saltato a {_fmt(val // 1000)}")
            self._apply_remote_vod_seek(val)

        if self._pending_remote_seek_job is not None:
            try:
                self.app.after_cancel(self._pending_remote_seek_job)
            except Exception:
                pass
            self._pending_remote_seek_job = None

        # Primo seek dopo quiete (>350ms): applica subito; seek ravvicinati successivi: coalesce a 100ms
        if (now_m - float(self._last_remote_seek_mono or 0.0)) >= 0.35:
            _flush()
        else:
            try:
                self._pending_remote_seek_job = self.app.after(100, _flush)
            except Exception:
                _flush()

    def _apply_remote_vod_seek(self, target_ms):
        if not getattr(self.app, "is_playing_vod", False):
            return
        t_ms = max(0, min(_MAX_POS_MS, int(target_ms)))
        self._restore_vod_normal_speed()
        self._last_remote_seek_mono = time.monotonic()
        self._last_remote_seek_target_ms = t_ms
        self.app._wp_applying_remote = True
        try:
            from .player_dvr import _vod_norm_curr_ms, _vod_seek_logical
            my_pos = int(_vod_norm_curr_ms(self.app))
            if abs(my_pos - t_ms) > 500:
                _vod_seek_logical(self.app, t_ms)
        except Exception:
            pass
        finally:
            self.app._wp_applying_remote = False

    def _apply_leader_media_state(self, pkt, is_explicit=False, leader_nick="Leader"):
        kind = pkt["media_kind"]
        target_ch = pkt["channel"]
        target_vid = pkt["vod_id"]
        target_paused = pkt["paused"]
        target_pos_ms = pkt["pos_ms"]

        cur_ch = str(getattr(self.app, "current_channel", "") or "").strip()
        cur_is_vod = bool(getattr(self.app, "is_playing_vod", False))
        cur_vid = str(getattr(self.app, "current_vod_id", "") or "").strip()
        now_sync_m = time.monotonic()

        self.app._wp_applying_remote = True
        try:
            if kind == "live" and target_ch:
                self._restore_vod_normal_speed()
                self._consecutive_sync_drift_count = 0
                sig = ("live", target_ch.lower())
                need_switch = cur_is_vod or (cur_ch.lower() != target_ch.lower())
                # Protezione anti-doppio-avvio: se abbiamo appena avviato esattamente questa live (<8s, es. dual-broker
                # state_retained + media), NON uccidere e riavviare MPV a metà boot (causa schermo nero sull'ospite!)
                recently_started_same = (
                    sig == self._last_remote_media_sig
                    and (now_sync_m - float(self._last_remote_media_switch_mono or 0.0)) < 8.0
                )
                if need_switch and not recently_started_same:
                    if sig != self._last_remote_media_sig or is_explicit:
                        self._cancel_aux_jobs()
                        self._last_remote_media_sig = sig
                        self._last_remote_media_switch_mono = now_sync_m
                        self._live_watchdog_retried_sig = None
                        s_info = pkt.get("stream_info") if isinstance(pkt.get("stream_info"), dict) else {}
                        disp = s_info.get("display_name") or target_ch
                        _append_wp_system_msg(self.app, f"👑 {leader_nick} ha messo la live di {disp}")
                        if getattr(self.app, "is_multiview", False) and hasattr(self.app, "_exit_multiview_mode"):
                            try:
                                self.app._exit_multiview_mode()
                            except Exception:
                                pass
                        self.app.start_live_stream(target_ch, s_info)
                        if target_paused:
                            def _delayed_live_pause(exp_sig=sig):
                                self._pending_remote_pause_job = None
                                if self.active and self._last_remote_media_sig == exp_sig:
                                    self._apply_remote_pause(True, False, 0)
                            self._pending_remote_pause_job = self.app.after(900, _delayed_live_pause)
                        # Watchdog anti-schermo nero per l'ospite: se dopo 9.5s il player non è partito, ritenta 1 volta
                        def _guest_live_watchdog(exp_sig=sig, ch_r=target_ch, info_r=dict(s_info)):
                            self._live_watchdog_job = None
                            if not self.active or self.is_leader or self._last_remote_media_sig != exp_sig:
                                return
                            if getattr(self.app, "is_playing_vod", False) or getattr(self.app, "is_paused", False):
                                return
                            if self._live_watchdog_retried_sig == exp_sig:
                                return
                            eng_s = str(
                                getattr(self.app, "_cached_engine_str", "")
                                or (self.app.engine_var.get() if getattr(self.app, "engine_var", None) else "")
                            )
                            player_dead = False
                            if "MPV" in eng_s:
                                mp = getattr(self.app, "mpv_proc", None)
                                try:
                                    player_dead = (mp is None or mp.poll() is not None)
                                except Exception:
                                    player_dead = True
                            else:
                                vp = getattr(self.app, "vlc_player", None)
                                try:
                                    player_dead = (vp is not None and vp.get_media() is None)
                                except Exception:
                                    player_dead = False
                            if player_dead:
                                self._live_watchdog_retried_sig = exp_sig
                                self._last_remote_media_switch_mono = time.monotonic()
                                self.app._wp_applying_remote = True
                                try:
                                    _append_wp_system_msg(self.app, f"🔄 Riconnessione automatica alla live di {info_r.get('display_name') or ch_r}...")
                                    self.app.start_live_stream(ch_r, info_r)
                                except Exception:
                                    pass
                                finally:
                                    self.app._wp_applying_remote = False
                        try:
                            self._live_watchdog_job = self.app.after(9500, _guest_live_watchdog)
                        except Exception:
                            pass
                        _refresh_wp_status_widgets(self.app)
                        return
                # Sulla Live non facciamo MAI seek continuo: allineiamo solo pausa esplicita (dopo il boot)
                if is_explicit and not recently_started_same and bool(getattr(self.app, "is_paused", False)) != target_paused:
                    self._apply_remote_pause(target_paused, False, 0)

            elif kind == "vod" and target_vid:
                sig = ("vod", target_vid)
                need_switch = (not cur_is_vod) or (cur_vid != target_vid)
                recently_started_same = (
                    sig == self._last_remote_media_sig
                    and (now_sync_m - float(self._last_remote_media_switch_mono or 0.0)) < 8.0
                )
                if need_switch and not recently_started_same:
                    self._restore_vod_normal_speed()
                    self._consecutive_sync_drift_count = 0
                    if sig != self._last_remote_media_sig or is_explicit:
                        self._cancel_aux_jobs()
                        self._last_remote_media_sig = sig
                        self._last_remote_media_switch_mono = now_sync_m
                        v_info = dict(pkt.get("vod_info") or {})
                        v_info["id"] = target_vid
                        if target_ch:
                            v_info["channel"] = target_ch
                        # Forza il minutaggio esatto del Leader (anche 00:00) ignorando eventuali vecchi bookmark locali dell'ospite
                        v_info["_wp_force_resume"] = True
                        v_info["_resume_sec"] = int(max(0, target_pos_ms // 1000))
                        _append_wp_system_msg(
                            self.app,
                            f"👑 {leader_nick} ha aperto il VOD: {v_info.get('title') or target_vid}",
                        )
                        if getattr(self.app, "is_multiview", False) and hasattr(self.app, "_exit_multiview_mode"):
                            try:
                                self.app._exit_multiview_mode()
                            except Exception:
                                pass
                        self.app.start_vod_stream(v_info)
                        if target_paused:
                            def _delayed_vod_pause(exp_sig=sig, p_ms=target_pos_ms):
                                self._pending_remote_pause_job = None
                                if self.active and self._last_remote_media_sig == exp_sig:
                                    self._apply_remote_pause(True, True, p_ms)
                            self._pending_remote_pause_job = self.app.after(900, _delayed_vod_pause)
                        _refresh_wp_status_widgets(self.app)
                        return
                elif not need_switch:
                    # Fase 3+: VOD sync anti-desync e anti-salti continui per l'ospite
                    from .player_dvr import _vod_norm_curr_ms, _vod_seek_logical
                    in_vod_startup = (now_sync_m - float(self._last_remote_media_switch_mono or 0.0)) < 7.0
                    # Se il player sta ancora aprendo il VOD (nessun timestamp reale ancora ricevuto entro 12s), NON fare seek!
                    vod_started_m = float(getattr(self.app, "_vod_started_at", 0.0) or 0.0)
                    last_real_m = float(getattr(self.app, "_vod_last_real_player_mono", 0.0) or 0.0)
                    player_booting = (vod_started_m > 0.0 and last_real_m <= 0.0 and (now_sync_m - vod_started_m) < 12.0)

                    my_pos = int(_vod_norm_curr_ms(self.app))
                    action, exp_ms, spd = compute_vod_sync_action(
                        my_pos_ms=my_pos,
                        leader_pos_ms=target_pos_ms,
                        leader_sent_ts=pkt["ts"],
                        leader_clock_offset_sec=self._get_leader_clock_offset(),
                        leader_paused=target_paused,
                    )
                    drift_ms = exp_ms - my_pos
                    abs_drift = abs(drift_ms)
                    in_seek_settle = (
                        in_vod_startup
                        or player_booting
                        or self._pending_remote_seek_job is not None
                        or (now_sync_m - float(self._last_remote_seek_mono or 0.0)) < 5.0
                        or now_sync_m < float(getattr(self.app, "_vod_seek_lock_until", 0.0) or 0.0)
                    )
                    last_tgt = self._last_remote_seek_target_ms
                    big_new_jump = (
                        not in_vod_startup
                        and not player_booting
                        and last_tgt is not None
                        and abs(exp_ms - int(last_tgt)) > 8000
                    )

                    def _apply_smooth_speed(rate_val):
                        eng_s = str(
                            getattr(self.app, "_cached_engine_str", "")
                            or (self.app.engine_var.get() if getattr(self.app, "engine_var", None) else "")
                        )
                        applied = False
                        if "MPV" in eng_s and getattr(self.app, "mpv_proc", None):
                            self.app._send_mpv_ipc(["set_property", "speed", rate_val])
                            applied = True
                        elif getattr(self.app, "vlc_player", None) is not None:
                            try:
                                self.app.vlc_player.set_rate(float(rate_val))
                                applied = True
                            except Exception:
                                pass
                        if applied:
                            self._vod_speed_altered = True
                            if self._speed_restore_job is not None:
                                try:
                                    self.app.after_cancel(self._speed_restore_job)
                                except Exception:
                                    pass
                            delta_rate = max(0.015, abs(float(rate_val) - 1.0))
                            restore_ms = int(min(30000, max(2500, abs_drift / delta_rate)))
                            self._speed_restore_job = self.app.after(restore_ms, self._restore_vod_normal_speed)

                    if not in_seek_settle or is_explicit or big_new_jump:
                        if is_explicit or target_paused:
                            self._consecutive_sync_drift_count = 0
                            if action == "seek":
                                self._restore_vod_normal_speed()
                                self._last_remote_seek_mono = now_sync_m
                                self._last_remote_seek_target_ms = exp_ms
                                _vod_seek_logical(self.app, exp_ms)
                            else:
                                self._restore_vod_normal_speed()
                        elif abs_drift < 350:
                            self._consecutive_sync_drift_count = 0
                            self._restore_vod_normal_speed()
                        elif abs_drift <= 2800:
                            # Fascia morbida 0.35s..2.8s sui sync periodici: recupera dolcemente con velocità senza MAI fare salti!
                            self._consecutive_sync_drift_count = 0
                            soft_spd = (1.04 if drift_ms > 0 else 0.96) if abs_drift > 1500 else spd
                            _apply_smooth_speed(soft_spd)
                        else:
                            # Scarto > 2.8s su sync periodico: se <6s richiedi 2 letture consecutive nella stessa direzione
                            # (evita salti su singoli picchi di rete/buffering); se >=6s riallinea subito!
                            sign = 1 if drift_ms > 0 else -1
                            if sign == self._consecutive_sync_drift_sign:
                                self._consecutive_sync_drift_count += 1
                            else:
                                self._consecutive_sync_drift_sign = sign
                                self._consecutive_sync_drift_count = 1
                            if abs_drift >= 6000 or self._consecutive_sync_drift_count >= 2:
                                self._consecutive_sync_drift_count = 0
                                self._restore_vod_normal_speed()
                                self._last_remote_seek_mono = now_sync_m
                                self._last_remote_seek_target_ms = exp_ms
                                _vod_seek_logical(self.app, exp_ms)
                            else:
                                _apply_smooth_speed(1.05 if drift_ms > 0 else 0.95)

                    # Riconcilia pausa/play anche sui sync periodici (recupera eventuali pacchetti pause persi su MQTT QoS 0)
                    can_reconcile_pause = (
                        (not in_vod_startup)
                        and (
                            is_explicit
                            or (
                                not self._peer_buffering_paused_us
                                and (now_sync_m - float(self._last_local_pause_mono or 0.0)) >= 2.0
                            )
                        )
                    )
                    if can_reconcile_pause and bool(getattr(self.app, "is_paused", False)) != target_paused:
                        self._apply_remote_pause(target_paused, True, exp_ms)
        except Exception:
            pass
        finally:
            self.app._wp_applying_remote = False
        _refresh_wp_status_widgets(self.app)


def _get_wp_session(app):
    sess = getattr(app, "_watch_party_session", None)
    if sess is None:
        sess = WatchPartySession(app)
        app._watch_party_session = sess
    return sess


# =====================================================================
# HOOK DI SINCRONIZZAZIONE CON IL PLAYER TWIXY
# =====================================================================
def wp_check_can_change_media(app):
    sess = getattr(app, "_watch_party_session", None)
    if sess is None or not sess.active:
        return True
    if getattr(app, "_wp_applying_remote", False) or sess.is_leader:
        return True
    _append_wp_system_msg(
        app,
        "👑 Solo il Leader della stanza può cambiare la Live o il VOD (esci dal Watch-Party per cambiare da solo).",
    )
    _switch_sidebar_chat_mode(app, "party")
    return False


def wp_notify_local_live_start(app, channel_name, stream_info=None):
    sess = getattr(app, "_watch_party_session", None)
    if sess is None or not sess.active or getattr(app, "_wp_applying_remote", False):
        return
    if sess.is_leader:
        disp = (stream_info.get("display_name") if isinstance(stream_info, dict) else None) or channel_name
        _append_wp_system_msg(app, f"👑 Hai trasmesso la live di {disp} alla stanza (firmato Ed25519).")
        sess.broadcast_leader_sync(immediate=True)
        _refresh_wp_status_widgets(app)


def wp_notify_local_vod_start(app, vod_info=None):
    sess = getattr(app, "_watch_party_session", None)
    if sess is None or not sess.active or getattr(app, "_wp_applying_remote", False):
        return
    if sess.is_leader:
        title = (vod_info.get("title") if isinstance(vod_info, dict) else None) or "VOD"
        _append_wp_system_msg(app, f"👑 Hai trasmesso il VOD '{title}' alla stanza (firmato Ed25519).")
        sess.broadcast_leader_sync(immediate=True)
        _refresh_wp_status_widgets(app)


def wp_notify_local_pause_toggle(app):
    sess = getattr(app, "_watch_party_session", None)
    if sess is None or not sess.active or getattr(app, "_wp_applying_remote", False):
        return
    paused = bool(getattr(app, "is_paused", False))
    is_vod = bool(getattr(app, "is_playing_vod", False))
    pos_ms = 0
    if is_vod:
        try:
            from .player_dvr import _vod_norm_curr_ms
            pos_ms = max(0, min(_MAX_POS_MS, int(_vod_norm_curr_ms(app))))
        except Exception:
            pos_ms = max(0, min(_MAX_POS_MS, int(getattr(app, "_bg_curr_ms", 0) or 0)))
    sess._last_local_pause_mono = time.monotonic()
    sess.send_packet(
        {
            "type": "pause",
            "paused": paused,
            "is_vod": is_vod,
            "pos_ms": pos_ms,
        }
    )
    act_txt = "Hai messo in pausa ⏸️" if paused else "Hai ripreso la riproduzione ▶️"
    _append_wp_system_msg(app, f"{act_txt} (sincronizzato con la stanza)")


def wp_notify_local_vod_seek(app, target_ms):
    sess = getattr(app, "_watch_party_session", None)
    if sess is None or not sess.active or getattr(app, "_wp_applying_remote", False):
        return
    if not getattr(app, "is_playing_vod", False):
        return
    t_ms = max(0, min(_MAX_POS_MS, int(target_ms)))
    now_m = time.monotonic()

    def _emit_seek(ms_val):
        sess._last_seek_broadcast_mono = time.monotonic()
        sess.send_packet({"type": "seek", "pos_ms": ms_val})
        if sess.is_leader and sess.retained_topic:
            try:
                snap = sess._get_current_media_snapshot()
                snap["pos_ms"] = ms_val
                snap["type"] = "state_retained"
                sess.send_packet(snap, retain_on_subtopic=True)
            except Exception:
                pass

    elapsed = now_m - float(sess._last_seek_broadcast_mono or 0.0)
    if elapsed >= 0.22 and sess._pending_seek_job is None:
        sess._pending_seek_ms = None
        _emit_seek(t_ms)
        return

    # Trailing-edge debounce: durante seek/scrub rapidi l'ultima posizione viene SEMPRE trasmessa (mai scartata!)
    sess._pending_seek_ms = t_ms
    if sess._pending_seek_job is None:
        delay_ms = max(50, int(round((0.22 - min(0.22, elapsed)) * 1000.0)))

        def _flush_pending_seek():
            sess._pending_seek_job = None
            val = sess._pending_seek_ms
            sess._pending_seek_ms = None
            if val is not None and sess.active and getattr(app, "is_playing_vod", False):
                _emit_seek(val)

        try:
            sess._pending_seek_job = app.after(delay_ms, _flush_pending_seek)
        except Exception:
            sess._pending_seek_ms = None
            _emit_seek(t_ms)


def leave_watch_party(app, silent=False):
    sess = getattr(app, "_watch_party_session", None)
    if sess is not None and sess.active:
        sess.stop_room(silent=silent)


# =====================================================================
# ICONA & COMPONENTI UI (Deck Button + Sidebar Switcher + Chat Privata)
# =====================================================================
def _build_watch_party_icon(size=(18, 15), force_white=False):
    try:
        from PIL import Image, ImageDraw

        w, h = size
        s = 4
        iw, ih = w * s, h * s

        def _render(fg_primary, fg_secondary):
            im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.ellipse((iw * 0.54, ih * 0.10, iw * 0.80, ih * 0.42), fill=fg_secondary)
            d.chord((iw * 0.42, ih * 0.46, iw * 0.94, ih * 1.05), start=180, end=360, fill=fg_secondary)
            d.ellipse((iw * 0.20, ih * 0.08, iw * 0.50, ih * 0.44), fill=fg_primary)
            d.chord((iw * 0.06, ih * 0.46, iw * 0.64, ih * 1.08), start=180, end=360, fill=fg_primary)
            return im.resize((w, h), Image.Resampling.LANCZOS)

        im_dark = _render((243, 246, 255, 255), (167, 139, 250, 235))
        im_light = im_dark if force_white else _render((15, 23, 42, 255), (109, 40, 217, 225))
        return ctk.CTkImage(light_image=im_light, dark_image=im_dark, size=(w, h))
    except Exception:
        return None


def _update_deck_wp_button(app):
    btn = getattr(app, "watch_party_btn", None)
    if btn is None:
        return
    try:
        if not btn.winfo_exists():
            return
    except Exception:
        return
    sess = getattr(app, "_watch_party_session", None)
    if sess is not None and sess.active:
        n_peers = max(1, len(sess.peers))
        prefix = "👑" if sess.is_leader else "🎉"
        btn.configure(
            text=f"{prefix} Party ({n_peers})",
            image=getattr(app, "_icon_watch_party_white", None) or getattr(app, "_icon_watch_party", None),
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color="#FFFFFF",
            border_width=0,
        )
    else:
        btn.configure(
            text="Watch Party",
            image=getattr(app, "_icon_watch_party", None),
            fg_color=THEME["bg_btn_sec"],
            hover_color=THEME["bg_btn_sec_alt"],
            text_color=THEME["text_main"],
            border_width=0,
        )


def toggle_watch_party_panel(app):
    if getattr(app, "is_gaming_mode", False):
        return
    if not getattr(app, "chat_visible", True):
        try:
            app.toggle_chat()
        except Exception:
            pass
    cur_mode = getattr(app, "_sidebar_chat_mode", "twitch")
    sess = _get_wp_session(app)
    if cur_mode == "party" and not sess.active:
        _switch_sidebar_chat_mode(app, "twitch")
    else:
        _switch_sidebar_chat_mode(app, "party")


def _switch_sidebar_chat_mode(app, mode):
    mode = "party" if str(mode) == "party" else "twitch"
    app._sidebar_chat_mode = mode
    sess = _get_wp_session(app)

    tw_btn = getattr(app, "_chat_tab_twitch_btn", None)
    wp_btn = getattr(app, "_chat_tab_party_btn", None)
    wp_frame = getattr(app, "_wp_sidebar_frame", None)

    if mode == "party":
        sess.unread_count = 0

    try:
        if tw_btn is not None and tw_btn.winfo_exists():
            is_tw = (mode == "twitch")
            tw_btn.configure(
                fg_color=THEME["accent"] if is_tw else "transparent",
                hover_color=THEME["accent_hover"] if is_tw else THEME["bg_card_hover"],
                text_color="#FFFFFF" if is_tw else THEME["text_main"],
            )
        if wp_btn is not None and wp_btn.winfo_exists():
            is_wp = (mode == "party")
            unread_badge = f" ({sess.unread_count})" if (not is_wp and sess.unread_count > 0) else ""
            status_dot = " ●" if sess.active else ""
            wp_btn.configure(
                text=f"🎉 Watch Party{status_dot}{unread_badge}",
                fg_color=THEME["accent"] if is_wp else "transparent",
                hover_color=THEME["accent_hover"] if is_wp else THEME["bg_card_hover"],
                text_color="#FFFFFF" if is_wp else THEME["text_main"],
            )
    except Exception:
        pass

    if wp_frame is None or not wp_frame.winfo_exists():
        return

    if mode == "party":
        for attr in ("chat_hdr", "points_bar", "chat_bottom", "chat_box", "_chat_scroll_btn"):
            w = getattr(app, attr, None)
            if w is not None:
                try:
                    if w.winfo_exists():
                        if w.winfo_manager() == "pack":
                            w.pack_forget()
                        elif w.winfo_manager() == "place":
                            w.place_forget()
                except Exception:
                    pass
        if not wp_frame.winfo_manager():
            wp_frame.pack(fill="both", expand=True, padx=8, pady=(2, 8))
        _refresh_wp_status_widgets(app)
    else:
        if wp_frame.winfo_manager():
            wp_frame.pack_forget()
        if getattr(app, "chat_hdr", None) and app.chat_hdr.winfo_exists() and not app.chat_hdr.winfo_manager():
            app.chat_hdr.pack(fill="x", padx=12, pady=(4, 4))
        if getattr(app, "points_bar", None) and app.points_bar.winfo_exists() and not app.points_bar.winfo_manager():
            app.points_bar.pack(fill="x", side="bottom", padx=12, pady=(0, 10))
        if getattr(app, "chat_bottom", None) and app.chat_bottom.winfo_exists() and not app.chat_bottom.winfo_manager():
            app.chat_bottom.pack(fill="x", side="bottom", padx=10, pady=(4, 4))
        if getattr(app, "chat_box", None) and app.chat_box.winfo_exists() and not app.chat_box.winfo_manager():
            app.chat_box.pack(fill="both", expand=True, padx=4, pady=2)


def build_watch_party_sidebar_ui(app, panel):
    _get_wp_session(app)
    app._sidebar_chat_mode = "twitch"

    tab_bar = ctk.CTkFrame(
        panel,
        height=38,
        corner_radius=11,
        fg_color=THEME["bg_btn_sec"],
        border_width=1,
        border_color=THEME["border"],
    )
    tab_bar.pack(side="top", fill="x", padx=10, pady=(10, 2))
    tab_bar.pack_propagate(False)
    app._chat_mode_tab_bar = tab_bar

    tw_btn = ctk.CTkButton(
        tab_bar,
        text="💬 Chat Twitch",
        height=28,
        corner_radius=8,
        fg_color=THEME["accent"],
        hover_color=THEME["accent_hover"],
        text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=lambda: _switch_sidebar_chat_mode(app, "twitch"),
    )
    tw_btn.pack(side="left", fill="both", expand=True, padx=(4, 2), pady=4)
    app._chat_tab_twitch_btn = tw_btn

    wp_btn = ctk.CTkButton(
        tab_bar,
        text="🎉 Watch Party",
        height=28,
        corner_radius=8,
        fg_color="transparent",
        hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_main"],
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=lambda: _switch_sidebar_chat_mode(app, "party"),
    )
    wp_btn.pack(side="left", fill="both", expand=True, padx=(2, 4), pady=4)
    app._chat_tab_party_btn = wp_btn

    wp_frame = ctk.CTkFrame(panel, fg_color="transparent", corner_radius=0)
    app._wp_sidebar_frame = wp_frame

    top_card = ctk.CTkFrame(
        wp_frame,
        fg_color=THEME["bg_streamer_card"],
        corner_radius=12,
        border_width=1,
        border_color=THEME["border_glow"],
    )
    top_card.pack(side="top", fill="x", padx=2, pady=(4, 6))
    app._wp_top_card = top_card

    chat_card = ctk.CTkFrame(
        wp_frame,
        fg_color=THEME["bg_card"],
        corner_radius=12,
        border_width=1,
        border_color=THEME["border"],
    )
    chat_card.pack(side="top", fill="both", expand=True, padx=2, pady=(0, 2))
    app._wp_chat_card = chat_card

    ch_hdr = ctk.CTkFrame(chat_card, fg_color="transparent", height=28)
    ch_hdr.pack(side="top", fill="x", padx=10, pady=(6, 2))
    ctk.CTkLabel(
        ch_hdr,
        text="🔒 CHAT STANZA (E2E)",
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        text_color=THEME["text_purple"],
        anchor="w",
    ).pack(side="left")

    ctk.CTkButton(
        ch_hdr,
        text="Pulisci",
        width=50,
        height=22,
        corner_radius=6,
        fg_color=THEME["bg_btn_sec"],
        hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_dim"],
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        command=lambda: _clear_wp_chat(app),
    ).pack(side="right")

    inp_row = ctk.CTkFrame(chat_card, fg_color="transparent", height=40)
    inp_row.pack(side="bottom", fill="x", padx=8, pady=(2, 8))
    inp_row.pack_propagate(False)

    wp_entry = ctk.CTkEntry(
        inp_row,
        placeholder_text="Messaggio (max 500 car.)...",
        fg_color=THEME["bg_btn_sec"],
        border_width=1,
        border_color=THEME["border"],
        text_color=THEME["text_main"],
        height=32,
        corner_radius=15,
        font=ctk.CTkFont("Segoe UI", 12),
    )
    wp_entry.pack(side="left", fill="x", expand=True, padx=(0, 6), pady=3)
    wp_entry.bind("<Return>", lambda _e: _send_wp_chat_from_ui(app))
    app._wp_chat_entry = wp_entry

    ctk.CTkButton(
        inp_row,
        text="Invia",
        width=58,
        height=32,
        corner_radius=11,
        fg_color=THEME["accent"],
        hover_color=THEME["accent_hover"],
        text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=lambda: _send_wp_chat_from_ui(app),
    ).pack(side="right", pady=3)

    wp_text = tk.Text(
        chat_card,
        bg=_state.tk_color(THEME["bg_card"]),
        fg=_state.tk_color(THEME["text_main"]),
        relief=tk.FLAT,
        font=("Segoe UI", 10),
        wrap=tk.WORD,
        state=tk.DISABLED,
        padx=10,
        pady=6,
        spacing1=2,
        spacing3=4,
        highlightthickness=0,
        bd=0,
        insertbackground=_state.tk_color(THEME["text_main"]),
    )
    wp_text.pack(side="top", fill="both", expand=True, padx=3, pady=2)
    _install_chat_emoji_support(wp_text)
    wp_text.tag_configure("wp_sys", foreground="#A78BFA", font=("Segoe UI", 9, "italic"))
    wp_text.tag_configure("wp_time", foreground="#64748B", font=("Segoe UI", 9))
    wp_text.tag_configure("wp_body", foreground=_state.tk_color(THEME["text_main"]), font=("Segoe UI", 10))
    app._wp_chat_box = wp_text

    _append_wp_system_msg(app, "Watch-Party pronto.")
    _refresh_wp_status_widgets(app)


def _refresh_wp_status_widgets(app):
    top_card = getattr(app, "_wp_top_card", None)
    if top_card is None:
        return
    try:
        if not top_card.winfo_exists():
            return
    except Exception:
        return

    sess = _get_wp_session(app)
    n_up = sess.connected_brokers_count() if sess.active else 0
    if sess.active:
        transports = sorted(set(lnk.active_transport.split(":")[0] for lnk in sess._links if lnk.connected and lnk.active_transport))
        has_plain_tcp = ("TCP" in transports) and ("TLS" not in transports) and ("WSS" not in transports)
        if n_up > 0:
            tr_tag = "TCP:1883 • E2E" if has_plain_tcp else "/".join(transports or ["TLS"])
            conn_txt = f"● Online ({tr_tag} • {len(sess.peers)} in stanza)"
            conn_col = "#FBBF24" if has_plain_tcp else "#34D399"
        else:
            conn_txt = "◌ Connessione..."
            conn_col = "#FBBF24"
    else:
        conn_txt, conn_col = "", ""

    disp_code = ("TWX-••••-••••-••••-••••" if sess._code_hidden else sess.room_code) if sess.active else ""
    hide_txt = ("Mostra" if sess._code_hidden else "Nascondi") if sess.active else ""

    # Firma strutturale: ignora cambi canale/VOD e oscillazioni 2->1->2 dei broker che non cambiano il testo visibile
    struct_sig = (
        bool(sess.active),
        bool(sess.is_leader),
        str(sess.room_code),
        tuple(sorted((pid, p.get("nick", ""), bool(p.get("is_leader")), pid in sess.ignored_peers) for pid, p in sess.peers.items())),
    )
    inline_sig = (conn_txt, conn_col, disp_code, hide_txt)

    if struct_sig == getattr(app, "_wp_last_top_sig", None):
        if inline_sig == getattr(app, "_wp_last_inline_sig", None):
            return
        # Aggiornamento IN-PLACE senza distruggere/ricreare widget: zero flash del pannello Watch-Party!
        if sess.active:
            refs = getattr(app, "_wp_top_inline_refs", None) or {}
            conn_lbl = refs.get("conn_lbl")
            code_lbl = refs.get("code_lbl")
            hide_btn = refs.get("hide_btn")
            if (
                conn_lbl is not None and conn_lbl.winfo_exists()
                and code_lbl is not None and code_lbl.winfo_exists()
                and hide_btn is not None and hide_btn.winfo_exists()
            ):
                try:
                    conn_lbl.configure(text=conn_txt, text_color=conn_col)
                    code_lbl.configure(text=disp_code)
                    hide_btn.configure(text=hide_txt)
                    app._wp_last_inline_sig = inline_sig
                    return
                except Exception:
                    pass

    app._wp_last_top_sig = struct_sig
    app._wp_last_inline_sig = inline_sig
    app._wp_top_inline_refs = {}

    for ch in list(top_card.winfo_children()):
        try:
            ch.destroy()
        except Exception:
            pass

    if not sess.active:
        nick_row = ctk.CTkFrame(top_card, fg_color="transparent")
        nick_row.pack(fill="x", padx=10, pady=(8, 4))
        ctk.CTkLabel(
            nick_row,
            text="Il tuo nome:",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=THEME["text_dim"],
        ).pack(side="left")

        nick_ent = ctk.CTkEntry(
            nick_row,
            height=28,
            corner_radius=8,
            fg_color=THEME["bg_card"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text_main"],
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
        )
        nick_ent.insert(0, sess.nick)
        nick_ent.pack(side="left", fill="x", expand=True, padx=(8, 0))

        def _commit_nick():
            sess.set_nick(nick_ent.get())

        nick_ent.bind("<FocusOut>", lambda _e: _commit_nick())
        nick_ent.bind("<Return>", lambda _e: _commit_nick())

        def _on_create():
            _commit_nick()
            code = _generate_room_code()
            sess.start_room(code, as_leader=True)

        ctk.CTkButton(
            top_card,
            text="👑  Crea Stanza Watch-Party (Leader)",
            height=34,
            corner_radius=10,
            fg_color=THEME["accent"],
            hover_color=THEME["accent_hover"],
            text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=_on_create,
        ).pack(fill="x", padx=10, pady=(4, 4))

        ctk.CTkLabel(
            top_card,
            text="Il Leader sceglie e cambia la live (firma Ed25519) • Pausa condivisa • Volume personale",
            font=ctk.CTkFont("Segoe UI", 9),
            text_color=THEME["text_dim"],
            wraplength=290,
            justify="center",
        ).pack(fill="x", padx=10, pady=(0, 6))

        ctk.CTkFrame(top_card, fg_color=THEME["border"], height=1).pack(fill="x", padx=12, pady=(2, 6))

        join_row = ctk.CTkFrame(top_card, fg_color="transparent")
        join_row.pack(fill="x", padx=10, pady=(0, 10))

        code_ent = ctk.CTkEntry(
            join_row,
            placeholder_text="Incolla invito TWX-XXXX-XXXX-XXXX-XXXX...",
            height=32,
            corner_radius=9,
            fg_color=THEME["bg_card"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text_main"],
            font=ctk.CTkFont("Consolas", 11, "bold"),
        )
        code_ent.pack(side="left", fill="x", expand=True, padx=(0, 6))

        def _on_join(_e=None):
            _commit_nick()
            raw = code_ent.get().strip()
            try:
                sess.start_room(raw, as_leader=False)
            except ValueError as err:
                _append_wp_system_msg(app, f"⚠ {err}")

        code_ent.bind("<Return>", _on_join)

        ctk.CTkButton(
            join_row,
            text="Entra",
            width=66,
            height=32,
            corner_radius=9,
            fg_color=THEME["bg_btn_sec_alt"],
            hover_color=THEME["accent"],
            text_color=THEME["text_main"],
            border_width=1,
            border_color=THEME["border_glow"],
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=_on_join,
        ).pack(side="right")
        return

    # ---------------- STANZA ATTIVA ----------------
    hdr_row = ctk.CTkFrame(top_card, fg_color="transparent")
    hdr_row.pack(fill="x", padx=10, pady=(8, 4))

    role_txt = "👑 LEADER" if sess.is_leader else "🎉 OSPITE"
    role_bg = ("#EDE9FE", "#2E1963") if sess.is_leader else ("#E0F2FE", "#102A43")
    role_fg = ("#5B21B6", "#C4B5FD") if sess.is_leader else ("#0369A1", "#38BDF8")
    ctk.CTkLabel(
        hdr_row,
        text=f" {role_txt} ",
        fg_color=role_bg,
        text_color=role_fg,
        corner_radius=7,
        height=22,
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
    ).pack(side="left")

    conn_lbl = ctk.CTkLabel(
        hdr_row,
        text=conn_txt,
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        text_color=conn_col,
    )
    conn_lbl.pack(side="right")

    code_row = ctk.CTkFrame(
        top_card,
        fg_color=THEME["bg_card"],
        corner_radius=9,
        border_width=1,
        border_color=THEME["border"],
    )
    code_row.pack(fill="x", padx=10, pady=(2, 4))

    code_lbl = ctk.CTkLabel(
        code_row,
        text=disp_code,
        font=ctk.CTkFont("Consolas", 10, "bold"),
        text_color=THEME["text_main"],
    )
    code_lbl.pack(side="left", padx=(8, 4), pady=5)

    def _toggle_hide():
        sess._code_hidden = not sess._code_hidden
        _refresh_wp_status_widgets(app)

    def _copy_invite(btn_ref):
        try:
            app.clipboard_clear()
            app.clipboard_append(sess.invite_token or sess.room_code)
            btn_ref.configure(text="✓ Copiato")
            app.after(1400, lambda: btn_ref.configure(text="Copia") if btn_ref.winfo_exists() else None)
        except Exception:
            pass

    copy_btn = ctk.CTkButton(
        code_row,
        text="Copia",
        width=54,
        height=24,
        corner_radius=7,
        fg_color=THEME["accent"],
        hover_color=THEME["accent_hover"],
        text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
    )
    copy_btn.configure(command=lambda b=copy_btn: _copy_invite(b))
    copy_btn.pack(side="right", padx=(2, 5), pady=5)

    hide_btn = ctk.CTkButton(
        code_row,
        text=hide_txt,
        width=54,
        height=24,
        corner_radius=7,
        fg_color=THEME["bg_btn_sec"],
        hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_dim"],
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        command=_toggle_hide,
    )
    hide_btn.pack(side="right", padx=2, pady=5)
    app._wp_top_inline_refs = {"conn_lbl": conn_lbl, "code_lbl": code_lbl, "hide_btn": hide_btn}

    # Elenco partecipanti + tasto filtro locale "Ignora (locale)" per gli altri peer
    peers_box = ctk.CTkFrame(top_card, fg_color="transparent")
    peers_box.pack(fill="x", padx=10, pady=(0, 4))
    peers_sorted = sorted(
        sess.peers.items(),
        key=lambda kv: (0 if kv[1].get("is_leader") else 1, str(kv[1].get("nick") or "").lower()),
    )
    for pid, p in peers_sorted[:6]:
        p_row = ctk.CTkFrame(peers_box, fg_color="transparent")
        p_row.pack(fill="x", pady=1)
        is_ign = pid in sess.ignored_peers
        ico = "👑" if p.get("is_leader") else ("🔇" if is_ign else "👤")
        ctk.CTkLabel(
            p_row,
            text=f"{ico} {p.get('nick')}{' (tu)' if pid == sess.peer_id else ''}",
            font=ctk.CTkFont("Segoe UI", 10, "bold" if p.get("is_leader") else "normal"),
            text_color=THEME["text_dim"] if is_ign else THEME["text_main"],
            anchor="w",
        ).pack(side="left")
        if pid != sess.peer_id and not p.get("is_leader"):
            ctk.CTkButton(
                p_row,
                text="Riattiva (locale)" if is_ign else "Ignora (locale)",
                width=86,
                height=18,
                corner_radius=6,
                fg_color=THEME["bg_btn_sec"],
                hover_color=THEME["bg_card_hover"],
                text_color=THEME["text_dim"],
                font=ctk.CTkFont("Segoe UI", 9),
                command=lambda target_id=pid: sess.toggle_ignore_peer(target_id),
            ).pack(side="right")

    act_row = ctk.CTkFrame(top_card, fg_color="transparent")
    act_row.pack(fill="x", padx=10, pady=(2, 8))

    if sess.is_leader:
        ctk.CTkButton(
            act_row,
            text="📡 Sync",
            width=66,
            height=28,
            corner_radius=8,
            fg_color=THEME["bg_btn_sec_alt"],
            hover_color=THEME["accent"],
            text_color=THEME["text_main"],
            border_width=1,
            border_color=THEME["border_glow"],
            font=ctk.CTkFont("Segoe UI", 10, "bold"),
            command=lambda: (
                sess.broadcast_leader_sync(immediate=True),
                _append_wp_system_msg(app, "📡 Inviato impulso di sincronizzazione firmato Ed25519."),
            ),
        ).pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            act_row,
            text="🔄 Ricrea stanza",
            height=28,
            corner_radius=8,
            fg_color=THEME["bg_btn_sec"],
            hover_color=THEME["accent"],
            text_color=THEME["text_main"],
            border_width=1,
            border_color=THEME["border"],
            font=ctk.CTkFont("Segoe UI", 10, "bold"),
            command=sess.rotate_room_and_copy,
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
    else:
        ctk.CTkButton(
            act_row,
            text="🔄 Risincronizza col Leader",
            height=28,
            corner_radius=8,
            fg_color=THEME["bg_btn_sec_alt"],
            hover_color=THEME["accent"],
            text_color=THEME["text_main"],
            border_width=1,
            border_color=THEME["border_glow"],
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=lambda: (
                setattr(sess, "_last_remote_media_sig", None),
                sess.send_packet({"type": "req_sync"}),
                _append_wp_system_msg(app, "🔄 Richiesta sincronizzazione inviata al Leader..."),
            ),
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))

    ctk.CTkButton(
        act_row,
        text="✕ Esci",
        width=62,
        height=28,
        corner_radius=8,
        fg_color=("#FEE2E2", "#3B1721"),
        hover_color="#DC2626",
        text_color=("#DC2626", "#FCA5A5"),
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=lambda: sess.stop_room(silent=False),
    ).pack(side="right")


def _clear_wp_chat(app):
    box = getattr(app, "_wp_chat_box", None)
    if box is None:
        return
    try:
        if box.winfo_exists():
            box.configure(state=tk.NORMAL)
            box.delete("1.0", tk.END)
            box.configure(state=tk.DISABLED)
    except Exception:
        pass


def _append_wp_system_msg(app, text):
    box = getattr(app, "_wp_chat_box", None)
    if box is None:
        return
    try:
        if not box.winfo_exists():
            return
        ts = time.strftime("%H:%M")
        box.configure(state=tk.NORMAL)
        box.insert(tk.END, f"[{ts}] ", "wp_time")
        box.insert(tk.END, f"{_sanitize_plain_text(text, 600)}\n", "wp_sys")
        box.see(tk.END)
        box.configure(state=tk.DISABLED)
    except Exception:
        pass


def _insert_plain_text_with_safe_links(app, box, text):
    """Inserisce testo semplice senza alcun markup eseguibile; i link HTTP/HTTPS passano da `_confirm_external_link`."""
    safe_txt = _sanitize_plain_text(text, _MAX_CHAT_CHARS)
    last_idx = 0
    for m in _RE_URL.finditer(safe_txt):
        start, end = m.span()
        if start > last_idx:
            box.insert(tk.END, safe_txt[last_idx:start], "wp_body")
        url = m.group(1)
        link_tag = f"wp_lnk_{hashlib.md5(url.encode('utf-8')).hexdigest()[:8]}"
        box.tag_configure(link_tag, foreground="#38BDF8", underline=True)
        box.tag_bind(
            link_tag,
            "<Button-1>",
            lambda _e, u=url: _confirm_external_link(app, u, lambda: webbrowser.open(u)),
        )
        box.tag_bind(link_tag, "<Enter>", lambda _e: box.configure(cursor="hand2"))
        box.tag_bind(link_tag, "<Leave>", lambda _e: box.configure(cursor=""))
        box.insert(tk.END, url, ("wp_body", link_tag))
        last_idx = end
    if last_idx < len(safe_txt):
        box.insert(tk.END, safe_txt[last_idx:], "wp_body")
    box.insert(tk.END, "\n", "wp_body")


def _append_wp_chat_msg(app, sender_nick, text, color="#A78BFA", is_leader=False, is_self=False):
    box = getattr(app, "_wp_chat_box", None)
    if box is None:
        return
    try:
        if not box.winfo_exists():
            return
        ts = time.strftime("%H:%M")
        tag_user = f"wp_u_{hashlib.md5(str(color).encode()).hexdigest()[:6]}"
        box.tag_configure(tag_user, foreground=color, font=("Segoe UI", 10, "bold"))
        prefix = "👑 " if is_leader else ""
        box.configure(state=tk.NORMAL)
        box.insert(tk.END, f"[{ts}] ", "wp_time")
        box.insert(tk.END, f"{prefix}{_sanitize_plain_text(sender_nick, 22)}: ", tag_user)
        _insert_plain_text_with_safe_links(app, box, text)
        box.see(tk.END)
        box.configure(state=tk.DISABLED)

        if not is_self and getattr(app, "_sidebar_chat_mode", "twitch") != "party":
            sess = _get_wp_session(app)
            sess.unread_count += 1
            wp_btn = getattr(app, "_chat_tab_party_btn", None)
            if wp_btn is not None and wp_btn.winfo_exists():
                wp_btn.configure(text=f"🎉 Watch Party ● ({sess.unread_count})")
    except Exception:
        pass


def _send_wp_chat_from_ui(app):
    ent = getattr(app, "_wp_chat_entry", None)
    if ent is None or not ent.winfo_exists():
        return
    raw_txt = str(ent.get() or "").strip()
    if not raw_txt:
        return
    if len(raw_txt) > _MAX_CHAT_CHARS:
        _append_wp_system_msg(app, f"⚠ Messaggio troppo lungo ({len(raw_txt)}/{_MAX_CHAT_CHARS} caratteri max).")
        return
    txt = _sanitize_plain_text(raw_txt, _MAX_CHAT_CHARS)
    if not txt:
        return
    ent.delete(0, tk.END)
    sess = _get_wp_session(app)
    if not sess.active:
        _append_wp_system_msg(app, "⚠ Crea o entra prima in una stanza Watch-Party per chattare.")
        return
    if sess.send_packet({"type": "chat", "text": txt}):
        _append_wp_chat_msg(
            app,
            sess.nick,
            txt,
            color=sess._color_for_peer(sess.peer_id),
            is_leader=sess.is_leader,
            is_self=True,
        )


def refresh_watch_party_theme(app):
    box = getattr(app, "_wp_chat_box", None)
    if box is not None:
        try:
            if box.winfo_exists():
                box.configure(
                    bg=_state.tk_color(THEME["bg_card"]),
                    fg=_state.tk_color(THEME["text_main"]),
                    insertbackground=_state.tk_color(THEME["text_main"]),
                )
                box.tag_configure("wp_body", foreground=_state.tk_color(THEME["text_main"]))
        except Exception:
            pass
    app._wp_last_top_sig = None
    _refresh_wp_status_widgets(app)
    _update_deck_wp_button(app)
