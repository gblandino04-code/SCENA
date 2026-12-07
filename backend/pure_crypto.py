"""Fallback crittografici in Python puro (Ed25519 RFC 8032 + AES-128/192/256 CBC FIPS 197).

Usati automaticamente solo su piattaforme (es. iOS Python.xcframework) dove il pacchetto C/Rust
`cryptography` non è presente, mantenendo verifica firma catalogo Ed25519 e cifratura Sport/VAZN
100% identiche byte-per-byte senza estensioni binarie di terze parti.
"""

from __future__ import annotations

import hashlib
from typing import List, Tuple

# =====================================================================
# 1. Ed25519 Verify (RFC 8032) — Pure Python
# =====================================================================
_B = 256
_Q = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _Q - 2, _Q)) % _Q
_I = pow(2, (_Q - 1) // 4, _Q)

_BY = (4 * pow(5, _Q - 2, _Q)) % _Q
_BX = 15112221349535400772501151409588531511454012693041857206046113283949847762202
_BASE = (_BX % _Q, _BY % _Q, 1, (_BX * _BY) % _Q)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _Q - 2, _Q) % _Q
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q != 0:
        x = (x * _I) % _Q
    if (x * x - xx) % _Q != 0:
        raise ValueError("Punto Ed25519 non valido")
    if x & 1:
        x = _Q - x
    return x


def _edwards_add(P: Tuple[int, int, int, int], Q: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
    x1, y1, z1, t1 = P
    x2, y2, z2, t2 = Q
    a = ((y1 - x1) * (y2 - x2)) % _Q
    b = ((y1 + x1) * (y2 + x2)) % _Q
    c = (t1 * 2 * _D * t2) % _Q
    d = (z1 * 2 * z2) % _Q
    e = (b - a) % _Q
    f = (d - c) % _Q
    g = (d + c) % _Q
    h = (b + a) % _Q
    return (e * f) % _Q, (g * h) % _Q, (f * g) % _Q, (e * h) % _Q


def _edwards_double(P: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
    x1, y1, z1, _ = P
    a = (x1 * x1) % _Q
    b = (y1 * y1) % _Q
    c = (2 * z1 * z1) % _Q
    h = (a + b) % _Q
    x_plus_y = (x1 + y1) % _Q
    e = (h - (x_plus_y * x_plus_y) % _Q) % _Q
    g = (a - b) % _Q
    f = (c + g) % _Q
    return (e * f) % _Q, (g * h) % _Q, (f * g) % _Q, (e * h) % _Q


def _scalarmult(P: Tuple[int, int, int, int], e: int) -> Tuple[int, int, int, int]:
    R = (0, 1, 1, 0)
    Q = P
    while e > 0:
        if e & 1:
            R = _edwards_add(R, Q)
        Q = _edwards_double(Q)
        e >>= 1
    return R


def _encodepoint(P: Tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = P
    zi = pow(z, _Q - 2, _Q)
    x = (x * zi) % _Q
    y = (y * zi) % _Q
    out = bytearray(y.to_bytes(32, "little"))
    if x & 1:
        out[31] |= 0x80
    return bytes(out)


def _decodepoint(s: bytes) -> Tuple[int, int, int, int]:
    if len(s) != 32:
        raise ValueError("Lunghezza punto Ed25519 non valida")
    y_int = int.from_bytes(s, "little")
    sign = (y_int >> 255) & 1
    y = y_int & ((1 << 255) - 1)
    if y >= _Q:
        raise ValueError("Coordinata y fuori campo")
    x = _xrecover(y)
    if x == 0 and sign == 1:
        raise ValueError("Punto Ed25519 non canonico")
    if (x & 1) != sign:
        x = _Q - x
    return x, y, 1, (x * y) % _Q


def ed25519_verify_pure(pubkey: bytes, signature: bytes, message: bytes) -> bool:
    """Verifica firma Ed25519 secondo RFC 8032."""
    try:
        if len(pubkey) != 32 or len(signature) != 64:
            return False
        R_bytes = signature[:32]
        S = int.from_bytes(signature[32:], "little")
        if S >= _L:
            return False
        A = _decodepoint(pubkey)
        R = _decodepoint(R_bytes)
        k = int.from_bytes(hashlib.sha512(R_bytes + pubkey + message).digest(), "little") % _L
        lhs = _scalarmult(_BASE, S)
        rhs = _edwards_add(R, _scalarmult(A, k))
        return _encodepoint(lhs) == _encodepoint(rhs)
    except Exception:
        return False


# =====================================================================
# 2. AES-128/192/256 ECB & CBC (FIPS 197) — Pure Python
# =====================================================================
_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_INV_SBOX = tuple(_SBOX.index(i) for i in range(256))
_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return (((a << 1) ^ 0x1B) & 0xFF) if (a & 0x80) else (a << 1)


def _gf_mul(a: int, b: int) -> int:
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        a = _xtime(a)
        b >>= 1
    return res


def _expand_key(key: bytes) -> List[List[int]]:
    nk = len(key) // 4
    if nk not in (4, 6, 8):
        raise ValueError(f"Lunghezza chiave AES non valida: {len(key)}")
    nr = nk + 6
    w: List[List[int]] = [list(key[4 * i : 4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        temp = list(w[i - 1])
        if i % nk == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[i // nk], _SBOX[temp[2]], _SBOX[temp[3]], _SBOX[temp[0]]]
        elif nk > 6 and i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        w.append([w[i - nk][j] ^ temp[j] for j in range(4)])
    return [[w[4 * r + c][row] for c in range(4) for row in range(4)] for r in range(nr + 1)]


def _encrypt_block(block: bytes, round_keys: List[List[int]]) -> bytes:
    s = [block[i] ^ round_keys[0][i] for i in range(16)]
    nr = len(round_keys) - 1
    for r in range(1, nr):
        s = [_SBOX[b] for b in s]
        # ShiftRows (column-major: idx = 4*col + row)
        s = [
            s[0], s[5], s[10], s[15],
            s[4], s[9], s[14], s[3],
            s[8], s[13], s[2], s[7],
            s[12], s[1], s[6], s[11],
        ]
        # MixColumns
        for c in range(0, 16, 4):
            a0, a1, a2, a3 = s[c], s[c + 1], s[c + 2], s[c + 3]
            t = a0 ^ a1 ^ a2 ^ a3
            s[c] ^= t ^ _xtime(a0 ^ a1)
            s[c + 1] ^= t ^ _xtime(a1 ^ a2)
            s[c + 2] ^= t ^ _xtime(a2 ^ a3)
            s[c + 3] ^= t ^ _xtime(a3 ^ a0)
        rk = round_keys[r]
        for i in range(16):
            s[i] ^= rk[i]
    # Final round
    s = [_SBOX[b] for b in s]
    s = [
        s[0], s[5], s[10], s[15],
        s[4], s[9], s[14], s[3],
        s[8], s[13], s[2], s[7],
        s[12], s[1], s[6], s[11],
    ]
    rk = round_keys[nr]
    return bytes(s[i] ^ rk[i] for i in range(16))


def _decrypt_block(block: bytes, round_keys: List[List[int]]) -> bytes:
    nr = len(round_keys) - 1
    s = [block[i] ^ round_keys[nr][i] for i in range(16)]
    for r in range(nr - 1, 0, -1):
        # InvShiftRows
        s = [
            s[0], s[13], s[10], s[7],
            s[4], s[1], s[14], s[11],
            s[8], s[5], s[2], s[15],
            s[12], s[9], s[6], s[3],
        ]
        s = [_INV_SBOX[b] for b in s]
        rk = round_keys[r]
        for i in range(16):
            s[i] ^= rk[i]
        # InvMixColumns
        for c in range(0, 16, 4):
            a0, a1, a2, a3 = s[c], s[c + 1], s[c + 2], s[c + 3]
            s[c] = _gf_mul(a0, 14) ^ _gf_mul(a1, 11) ^ _gf_mul(a2, 13) ^ _gf_mul(a3, 9)
            s[c + 1] = _gf_mul(a0, 9) ^ _gf_mul(a1, 14) ^ _gf_mul(a2, 11) ^ _gf_mul(a3, 13)
            s[c + 2] = _gf_mul(a0, 13) ^ _gf_mul(a1, 9) ^ _gf_mul(a2, 14) ^ _gf_mul(a3, 11)
            s[c + 3] = _gf_mul(a0, 11) ^ _gf_mul(a1, 13) ^ _gf_mul(a2, 9) ^ _gf_mul(a3, 14)
    s = [
        s[0], s[13], s[10], s[7],
        s[4], s[1], s[14], s[11],
        s[8], s[5], s[2], s[15],
        s[12], s[9], s[6], s[3],
    ]
    s = [_INV_SBOX[b] for b in s]
    rk0 = round_keys[0]
    return bytes(s[i] ^ rk0[i] for i in range(16))


class PureAESCipher:
    """Compatibile con Cryptodome.Cipher.AES (MODE_ECB = 1, MODE_CBC = 2)."""

    def __init__(self, key: bytes, mode: int, iv: bytes | None = None) -> None:
        self._rks = _expand_key(bytes(key))
        self._mode = mode
        if mode == 2:
            if iv is None or len(iv) != 16:
                raise ValueError("AES MODE_CBC richiede iv da 16 byte")
            self._iv = bytes(iv)
        elif mode == 1:
            self._iv = b""
        else:
            raise NotImplementedError(f"Modalità AES pura non supportata: {mode}")

    def encrypt(self, data: bytes) -> bytes:
        raw = bytes(data)
        if len(raw) % 16 != 0:
            raise ValueError("I dati AES devono essere multipli di 16 byte")
        out = bytearray()
        prev = self._iv
        for i in range(0, len(raw), 16):
            blk = raw[i : i + 16]
            if self._mode == 2:
                blk = bytes(blk[j] ^ prev[j] for j in range(16))
            enc = _encrypt_block(blk, self._rks)
            out.extend(enc)
            prev = enc
        if self._mode == 2:
            self._iv = prev
        return bytes(out)

    def decrypt(self, data: bytes) -> bytes:
        raw = bytes(data)
        if len(raw) % 16 != 0:
            raise ValueError("I dati AES devono essere multipli di 16 byte")
        out = bytearray()
        prev = self._iv
        for i in range(0, len(raw), 16):
            blk = raw[i : i + 16]
            dec = _decrypt_block(blk, self._rks)
            if self._mode == 2:
                dec = bytes(dec[j] ^ prev[j] for j in range(16))
                prev = blk
            out.extend(dec)
        if self._mode == 2:
            self._iv = prev
        return bytes(out)
