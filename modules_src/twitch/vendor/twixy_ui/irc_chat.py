"""Resilient Twitch IRC chat connection with IPv4-first TLS, auto-reconnect, and WSS :443 fallback."""

import base64
import os
import socket
import ssl
import struct
import time

try:
    from . import _state
except ImportError:
    _state = getattr(_scena_load_local_rel('__init__'), '_state')

_IRC_HOST = "irc.chat.twitch.tv"
_IRC_PORT = 6697
_WSS_HOST = "irc-ws.chat.twitch.tv"
_WSS_PORT = 443


def _connect_tcp_prefer_ipv4(host, port, timeout=16.0):
    """Connect preferring IPv4 (avoids broken/slow IPv6 TLS handshakes on Windows)."""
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
                raise EOFError("WSS IRC EOF")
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


class _WSIrcAdapter:
    """Expose `sendall` and `close` on a WebSocket so `send_chat_message` and `_handle_line` work unchanged."""

    def __init__(self, tls_sock):
        self._sock = tls_sock

    def sendall(self, data):
        _ws_send_frame(self._sock, 0x1, data if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8"))

    def settimeout(self, t):
        self._sock.settimeout(t)

    def close(self):
        try:
            _ws_send_frame(self._sock, 0x8, b"")
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass


def _open_wss_irc_socket(timeout=16.0):
    raw = _connect_tcp_prefer_ipv4(_WSS_HOST, _WSS_PORT, timeout=timeout)
    ctx = ssl.create_default_context()
    tls = ctx.wrap_socket(raw, server_hostname=_WSS_HOST)
    tls.settimeout(timeout)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    req = (
        f"GET / HTTP/1.1\r\n"
        f"Host: {_WSS_HOST}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"Sec-WebSocket-Protocol: irc\r\n"
        f"Origin: https://www.twitch.tv\r\n"
        f"User-Agent: Mozilla/5.0\r\n\r\n"
    )
    tls.sendall(req.encode("ascii"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = tls.recv(4096)
        if not chunk:
            raise EOFError("WSS IRC handshake EOF")
        buf += chunk
    if b"101" not in buf.split(b"\r\n", 1)[0]:
        raise RuntimeError("WSS IRC upgrade failed")
    return tls, _WSIrcAdapter(tls)


def _open_tls_irc_socket(timeout=16.0):
    raw = _connect_tcp_prefer_ipv4(_IRC_HOST, _IRC_PORT, timeout=timeout)
    ctx = ssl.create_default_context()
    tls = ctx.wrap_socket(raw, server_hostname=_IRC_HOST)
    return tls, tls


def _race_open_irc_socket(timeout=8.0):
    """Race IPv4/all endpoints for WSS :443 and TLS :6697 in parallel; return first connected `(raw_tls, adapter, is_wss)`."""
    import queue
    import threading

    targets = []
    for host, port, is_wss in ((_WSS_HOST, _WSS_PORT, True), (_IRC_HOST, _IRC_PORT, False)):
        seen_ips = set()
        for fam in (socket.AF_INET, socket.AF_UNSPEC):
            try:
                infos = socket.getaddrinfo(host, port, fam, socket.SOCK_STREAM)
            except OSError:
                continue
            for af, st, pr, _canon, sa in infos:
                ip = sa[0]
                if (ip, port, is_wss) in seen_ips:
                    continue
                seen_ips.add((ip, port, is_wss))
                targets.append((af, st, pr, sa, host, is_wss))
                if len(seen_ips) >= 4:
                    break

    if not targets:
        raise OSError("DNS lookup failed for Twitch IRC")

    win_q = queue.Queue()
    stop_ev = threading.Event()
    last_errs = []

    def _try_one(af, st, pr, sa, host, is_wss):
        if stop_ev.is_set():
            return
        raw = None
        tls = None
        try:
            raw = socket.socket(af, st, pr)
            raw.settimeout(timeout)
            raw.connect(sa)
            if stop_ev.is_set():
                raw.close()
                return
            ctx = ssl.create_default_context()
            tls = ctx.wrap_socket(raw, server_hostname=host)
            tls.settimeout(timeout)
            if is_wss:
                key = base64.b64encode(os.urandom(16)).decode("ascii")
                req = (
                    f"GET / HTTP/1.1\r\n"
                    f"Host: {host}\r\n"
                    f"Upgrade: websocket\r\n"
                    f"Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    f"Sec-WebSocket-Version: 13\r\n"
                    f"Sec-WebSocket-Protocol: irc\r\n"
                    f"Origin: https://www.twitch.tv\r\n"
                    f"User-Agent: Mozilla/5.0\r\n\r\n"
                )
                tls.sendall(req.encode("ascii"))
                buf = b""
                while b"\r\n\r\n" not in buf:
                    ch = tls.recv(4096)
                    if not ch:
                        raise EOFError("WSS IRC handshake EOF")
                    buf += ch
                if b"101" not in buf.split(b"\r\n", 1)[0]:
                    raise RuntimeError("WSS IRC upgrade failed")
                adapter = _WSIrcAdapter(tls)
            else:
                adapter = tls

            if stop_ev.is_set():
                adapter.close()
                return
            win_q.put((tls, adapter, is_wss))
        except Exception as exc:
            last_errs.append(exc)
            for s in (tls, raw):
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass

    threads = [threading.Thread(target=_try_one, args=t, daemon=True) for t in targets]
    for th in threads:
        th.start()

    try:
        tls, adapter, is_wss = win_q.get(timeout=timeout + 1.0)
        stop_ev.set()
        return tls, adapter, is_wss
    except queue.Empty:
        stop_ev.set()
        if last_errs:
            raise last_errs[0]
        raise TimeoutError("Twitch IRC handshake timed out on all endpoints")


def _irc_run_resilient(self, cid=0):
    """Replace `TwitchIRCChat._run` with parallel Happy-Eyeballs TLS/WSS :443 connect and auto-reconnect."""
    c_green = getattr(_state.core, "C_GREEN", "#10B981")
    c_live = getattr(_state.core, "C_LIVE", "#EF4444")
    announced_connected = False
    reported_offline = False
    failures = 0

    while self.running and cid == self._conn_id:
        sock = None
        is_wss = False
        try:
            sock, adapter, is_wss = _race_open_irc_socket(timeout=8.0)
            self.sock = adapter

            if not self.running or cid != self._conn_id:
                break

            sock.settimeout(1.0)
            tok = str(getattr(self, "oauth_token", "") or "").strip()
            nick = str(getattr(self, "username", "") or "justinfan12345").strip().lower()
            send_target = self.sock

            send_target.sendall(b"CAP REQ :twitch.tv/tags twitch.tv/commands twitch.tv/membership\r\n")
            if tok and not nick.startswith("justinfan"):
                clean_tok = tok.replace("oauth:", "")
                send_target.sendall(f"PASS oauth:{clean_tok}\r\n".encode("utf-8"))
            send_target.sendall(f"NICK {nick}\r\n".encode("utf-8"))
            joined_ch = str(self.current_channel or "").strip().lower()
            send_target.sendall(f"JOIN #{joined_ch}\r\n".encode("utf-8"))

            failures = 0
            reported_offline = False
            if not announced_connected:
                announced_connected = True
                self._enqueue("Twixy", f"Connesso alla chat live di #{joined_ch}", c_green)

            buf = ""
            while self.running and cid == self._conn_id:
                try:
                    if is_wss:
                        op, payload = _ws_recv_frame(sock)
                        if op == 0x8:
                            break
                        if op == 0x9:
                            _ws_send_frame(sock, 0xA, payload)
                            continue
                        if op != 0x1:
                            continue
                        data = payload
                    else:
                        data = sock.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                buf += data.decode("utf-8", errors="ignore")
                while "\r\n" in buf:
                    line, buf = buf.split("\r\n", 1)
                    if not line:
                        continue
                    if not self.running or cid != self._conn_id:
                        break
                    # Filtra eventuali PRIVMSG residui di un altro canale
                    if " PRIVMSG #" in line:
                        try:
                            after_p = line.split(" PRIVMSG #", 1)[1]
                            msg_ch = after_p.split(" ", 1)[0].strip().lower()
                            cur_ch = str(self.current_channel or "").strip().lower()
                            if cur_ch and msg_ch != cur_ch:
                                continue
                        except Exception:
                            pass
                    self._handle_line(line)
        except Exception as exc:
            failures += 1
            if self.running and cid == self._conn_id and failures >= 3 and not reported_offline:
                reported_offline = True
                self._enqueue("Twixy", f"Chat disconnessa ({exc}) - riconnessione...", c_live)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
            if getattr(self, "sock", None) is sock or isinstance(getattr(self, "sock", None), _WSIrcAdapter):
                self.sock = None

        if not self.running or cid != self._conn_id:
            break
        # Brief backoff before auto-reconnect
        wait_s = min(6.0, 1.2 * max(1, failures))
        end_w = time.monotonic() + wait_s
        while time.monotonic() < end_w and self.running and cid == self._conn_id:
            time.sleep(0.2)
