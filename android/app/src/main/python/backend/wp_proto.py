"""Primitive protocollari WatchParty core (HKDF-SHA256, Encrypt-then-MAC, Ed25519, MQTT/WSS).

Estratto dal vendor senza alcuna dipendenza UI (zero tkinter / customtkinter).
Mantiene invariati crittografia, formato invito e compatibilità wire con il Watch Party esistente.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import socket
import ssl
import struct

_ROOM_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_B32_VAL = {ch: idx for idx, ch in enumerate(_ROOM_ALPHABET)}
_MAX_PACKET_BYTES = 4096

_BIDI_AND_INVISIBLE_CHARS = frozenset((
    "\u200b", "\u200c", "\u200d", "\u200e", "\u200f",
    "\u202a", "\u202b", "\u202c", "\u202d", "\u202e",
    "\u2060", "\u2061", "\u2062", "\u2063", "\u2064",
    "\u2066", "\u2067", "\u2068", "\u2069", "\ufeff",
))


def hkdf_extract(salt, ikm):
    if not salt:
        salt = bytes(32)
    return hmac.new(bytes(salt), bytes(ikm), hashlib.sha256).digest()


def hkdf_expand(prk, info, length=32):
    info_b = info.encode("utf-8") if isinstance(info, str) else bytes(info or b"")
    out = bytearray()
    t_blk = b""
    counter = 1
    while len(out) < length:
        t_blk = hmac.new(bytes(prk), t_blk + info_b + bytes([counter]), hashlib.sha256).digest()
        out.extend(t_blk)
        counter += 1
    return bytes(out[:length])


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


_ED_P = (1 << 255) - 19
_ED_L = (1 << 252) + 27742317777372353535851937790883648493
_ED_D = (-121665 * pow(121666, _ED_P - 2, _ED_P)) % _ED_P
_ED_I = pow(2, (_ED_P - 1) // 4, _ED_P)
_ED_BY = (4 * pow(5, _ED_P - 2, _ED_P)) % _ED_P
_ED_BX = 15112221349535400772501151409588531511454012693041857206046113283949847762202
_ED_B_EXT = (_ED_BX, _ED_BY, 1, (_ED_BX * _ED_BY) % _ED_P)


def _ed_point_add(P, Q):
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
    X, Y, Z, _T = _ed_scalar_mult(8, P)
    return (X % _ED_P) == 0 and (Y % _ED_P) == (Z % _ED_P)


def ed25519_verify(pk_32, msg_bytes, sig_64):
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
        if _ed_encode_point(A) != pk or _ed_encode_point(R) != R_enc:
            return False
        k = int.from_bytes(hashlib.sha512(R_enc + pk + msg).digest(), "little") % _ED_L
        lhs = _ed_scalar_mult(S, _ED_B_EXT)
        rhs = _ed_point_add(R, _ed_scalar_mult(k, A))
        return hmac.compare_digest(_ed_encode_point(lhs), _ed_encode_point(rhs))
    except Exception:
        return False


def _canonical_control_bytes(pkt, topic=""):
    payload_copy = {k: v for k, v in pkt.items() if k != "leader_sig"}
    envelope = {"topic": str(topic or ""), "pkt": payload_copy}
    return json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_leader_packet(pkt, leader_sk, leader_pk, topic=""):
    out = dict(pkt)
    out["v"] = 2
    out["leader_pk"] = _encode_b32_custom(leader_pk)
    out.pop("leader_sig", None)
    msg_b = _canonical_control_bytes(out, topic=topic)
    sig = ed25519_sign(leader_sk, msg_b)
    out["leader_sig"] = _encode_b32_custom(sig)
    return out


def verify_leader_packet(pkt, expected_leader_pk, topic=""):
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
    raw = str(s or "")
    out = []
    for ch in raw:
        if ch in _BIDI_AND_INVISIBLE_CHARS:
            continue
        cp = ord(ch)
        if ch == "\n" or (32 <= cp < 127) or cp >= 160:
            out.append(ch)
    return "".join(out).strip()[:max_len]


def _connect_tcp_prefer_ipv4(host, port, timeout=16.0):
    last_err = None
    for family in (socket.AF_INET, socket.AF_UNSPEC):
        try:
            infos = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
        except OSError as exc:
            last_err = exc
            continue
        for af, socktype, proto, _canon, sa in infos:
            s = None
            try:
                s = socket.socket(af, socktype, proto)
                s.settimeout(timeout)
                s.connect(sa)
                return s
            except OSError as exc:
                last_err = exc
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass
    if last_err is not None:
        raise last_err
    return socket.create_connection((host, port), timeout=timeout)


def _ws_send_frame(sock, opcode, data_bytes):
    mask = os.urandom(4)
    hdr = bytearray([0x80 | (opcode & 0x0F)])
    n = len(data_bytes)
    if n < 126:
        hdr.append(0x80 | n)
    elif n < 65536:
        hdr.append(0x80 | 126)
        hdr.extend(struct.pack("!H", n))
    else:
        hdr.append(0x80 | 127)
        hdr.extend(struct.pack("!Q", n))
    hdr.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data_bytes))
    sock.sendall(bytes(hdr) + masked)


def _ws_recv_frame(sock):
    def _recvn(k):
        out = bytearray()
        while len(out) < k:
            ch = sock.recv(k - len(out))
            if not ch:
                raise EOFError("WSS EOF")
            out.extend(ch)
        return bytes(out)

    b1, b2 = _recvn(2)
    opcode = b1 & 0x0F
    ln = b2 & 0x7F
    if ln == 126:
        ln = struct.unpack("!H", _recvn(2))[0]
    elif ln == 127:
        ln = struct.unpack("!Q", _recvn(8))[0]
    if b2 & 0x80:
        _recvn(4)
    payload = _recvn(ln) if ln > 0 else b""
    return opcode, payload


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
            if op == 0x8:
                return b""
            if op == 0x9:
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
