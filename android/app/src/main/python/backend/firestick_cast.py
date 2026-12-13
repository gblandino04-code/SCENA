"""Supporto cast Wi-Fi per Amazon Fire TV / Firestick (Lite, 4K, ecc.).

Combina:
1. Discovery SSDP/DIAL (namespace-agnostic per DIAL + DLNA AVTransport) e mDNS (_amzn-wplay._tcp.local.).
2. Scansione rapida ARP / porte ADB (5555) e Kodi JSON-RPC (8080), piu IP manuali salvati.
3. Client ADB Wi-Fi puro Python (nessun adb.exe o libreria esterna richiesta) con chiavi RSA-2048 persistenti.
4. Avvio automatico su player installato nella Firestick (VLC, Kodi, MX, Nova) oppure Amazon Silk Browser
   tramite la pagina HTML5/HLS locale `/cast-player` servita da VaznHLSProxy.
"""

import base64
import json
import os
import re
import secrets
import shlex
import socket
import struct
import subprocess
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

# Costanti protocollo ADB
A_SYNC = 0x434E5953
A_CNXN = 0x4E584E43
A_OPEN = 0x4E45504F
A_OKAY = 0x59414B4F
A_CLSE = 0x45534C43
A_WRTE = 0x45545257
A_AUTH = 0x48545541

A_VERSION = 0x01000000
ADB_DEFAULT_MAXDATA = 256 * 1024

ADB_AUTH_TOKEN = 1
ADB_AUTH_SIGNATURE = 2
ADB_AUTH_RSAPUBLICKEY = 3

# ASN.1 DigestInfo prefix per SHA-1 usato in ADB AUTH_SIGNATURE
_SHA1_DIGESTINFO_PREFIX = bytes.fromhex("3021300906052b0e03021a05000414")

_SMALL_PRIMES = (
    3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73,
    79, 83, 89, 97, 101, 103, 107, 109, 113, 127, 131, 137, 139, 149, 151, 157,
    163, 167, 173, 179, 181, 191, 193, 197, 199, 211, 223, 227, 229, 233, 239,
    241, 251, 257, 263, 269, 271, 277, 281, 283, 293, 307, 311, 313, 317, 331,
    337, 347, 349, 353, 359, 367, 373, 379, 383, 389, 397, 401, 409, 419, 421,
    431, 433, 439, 443, 449, 457, 461, 463, 467, 479, 487, 491, 499,
)

# Pacchetti player video riconosciuti su Fire OS (in ordine di priorita)
FIRESTICK_NATIVE_PLAYERS = (
    ("org.videolan.vlc", "VLC"),
    ("org.xbmc.kodi", "Kodi"),
    ("com.mxtech.videoplayer.pro", "MX Player Pro"),
    ("com.mxtech.videoplayer.ad", "MX Player"),
    ("com.courville.nova", "Nova Video Player"),
)

FIRESTICK_WEB_PLAYERS = (
    ("com.amazon.cloud9", "Amazon Silk"),
    ("com.android.chrome", "Chrome"),
)

_SSDP_AMAZON_HINTS = ("amazon", "fire tv", "firetv", "firestick", "aft")


class FirestickError(RuntimeError):
    """Errore leggibile per l'utente durante cast su Firestick."""


# ---------------------------------------------------------------------
# RSA-2048 puro Python per autenticazione ADB Wi-Fi
# ---------------------------------------------------------------------
def _is_probable_prime(n, rounds=24):
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n == p:
            return True
        if n % p == 0:
            return False
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = (x * x) % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _gen_prime(bits):
    while True:
        cand = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        # Pre-filtro veloce sui piccoli primi prima di Miller-Rabin
        if any(cand % p == 0 for p in _SMALL_PRIMES):
            continue
        if _is_probable_prime(cand):
            return cand


def generate_rsa_2048():
    """Genera una coppia RSA-2048 (n, e, d) in puro Python."""
    e = 65537
    while True:
        p = _gen_prime(1024)
        q = _gen_prime(1024)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        if phi % e != 0:
            d = pow(e, -1, phi)
            return {"n": p * q, "e": e, "d": d}


def default_adb_key_path():
    base = os.path.dirname(os.path.abspath(__file__))
    cand = os.path.join(base, "vazn_adb_key.json")
    try:
        if os.access(base, os.W_OK):
            return cand
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".vazn_adb_key.json")


def load_or_create_adb_key(key_path=None):
    """Carica da disco (o crea e salva) la chiave RSA-2048 ADB persistente."""
    path = key_path or default_adb_key_path()
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            n = int(data["n"], 16) if isinstance(data.get("n"), str) else int(data["n"])
            e = int(data.get("e", 65537))
            d = int(data["d"], 16) if isinstance(data.get("d"), str) else int(data["d"])
            if n.bit_length() >= 2040 and d > 0:
                return {"n": n, "e": e, "d": d}
    except Exception:
        pass

    key = generate_rsa_2048()
    try:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"n": hex(key["n"]), "e": key["e"], "d": hex(key["d"])}, f)
    except Exception:
        pass
    return key


def android_rsa_pubkey_payload(n, e=65537, label="vazn@pc"):
    """Codifica la chiave pubblica nel formato binario Android RSAPublicKey (524 byte + base64)."""
    num_words = 64  # 2048 bit = 64 parole da 32 bit
    mod_bytes = 256
    r32 = 1 << 32
    n0inv = (r32 - pow(n % r32, -1, r32)) % r32
    rr = pow(2, 2048 * 2, n)
    raw = (
        struct.pack("<II", num_words, n0inv)
        + n.to_bytes(mod_bytes, "little")
        + rr.to_bytes(mod_bytes, "little")
        + struct.pack("<I", int(e))
    )
    b64 = base64.b64encode(raw)
    return b64 + f" {label}\x00".encode("ascii")


def sign_adb_token(token, n, d):
    """Firma il token ADB da 20 byte con RSASSA-PKCS1-v1_5 + ASN.1 SHA-1 DigestInfo."""
    if not token:
        raise ValueError("Token ADB vuoto")
    t_bytes = _SHA1_DIGESTINFO_PREFIX + bytes(token)
    em_len = (n.bit_length() + 7) // 8
    ps_len = em_len - len(t_bytes) - 3
    if ps_len < 8:
        raise ValueError("Chiave RSA troppo corta per firma ADB")
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t_bytes
    m = int.from_bytes(em, "big")
    s = pow(m, d, n)
    return s.to_bytes(em_len, "big")


# ---------------------------------------------------------------------
# Client ADB over TCP/Wi-Fi puro Python
# ---------------------------------------------------------------------
class AdbWifiClient:
    """Client ADB minimale su TCP:5555 (CNXN + AUTH RSA + shell)."""

    def __init__(self, host, port=5555, key_path=None):
        self.host = str(host).strip()
        self.port = int(port or 5555)
        self.key_path = key_path
        self.sock = None
        self.peer_maxdata = ADB_DEFAULT_MAXDATA
        self._next_local_id = 1

    @staticmethod
    def _pkt(cmd, arg0, arg1, data=b""):
        payload = data or b""
        crc = sum(payload) & 0xFFFFFFFF
        magic = cmd ^ 0xFFFFFFFF
        return struct.pack("<6I", cmd, arg0, arg1, len(payload), crc, magic) + payload

    def _recv_exact(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("Connessione ADB chiusa dal dispositivo")
            buf.extend(chunk)
        return bytes(buf)

    def _read_packet(self):
        hdr = self._recv_exact(24)
        cmd, arg0, arg1, length, _crc, magic = struct.unpack("<6I", hdr)
        if (cmd ^ 0xFFFFFFFF) != magic:
            raise ConnectionError("Header ADB non valido")
        data = self._recv_exact(length) if length > 0 else b""
        return cmd, arg0, arg1, data

    def _send_packet(self, cmd, arg0, arg1, data=b""):
        self.sock.sendall(self._pkt(cmd, arg0, arg1, data))

    def connect(self, timeout=5.0, auth_prompt_timeout=22.0):
        key = load_or_create_adb_key(self.key_path)
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect((self.host, self.port))
        except Exception:
            s.close()
            raise
        self.sock = s
        self._send_packet(A_CNXN, A_VERSION, ADB_DEFAULT_MAXDATA, b"host::vazn\x00")

        tried_sig = False
        sent_pubkey = False
        while True:
            cmd, arg0, arg1, data = self._read_packet()
            if cmd == A_CNXN:
                if arg1 and arg1 > 0:
                    self.peer_maxdata = min(ADB_DEFAULT_MAXDATA, int(arg1))
                self.sock.settimeout(timeout)
                return data.decode("utf-8", errors="replace").rstrip("\x00")
            if cmd == A_AUTH and arg0 == ADB_AUTH_TOKEN:
                if not tried_sig:
                    tried_sig = True
                    sig = sign_adb_token(data, key["n"], key["d"])
                    self._send_packet(A_AUTH, ADB_AUTH_SIGNATURE, 0, sig)
                elif not sent_pubkey:
                    sent_pubkey = True
                    pub = android_rsa_pubkey_payload(key["n"], key["e"])
                    # L'utente deve premere "Consenti" sullo schermo della Fire TV la prima volta
                    self.sock.settimeout(auth_prompt_timeout)
                    self._send_packet(A_AUTH, ADB_AUTH_RSAPUBLICKEY, 0, pub)
                else:
                    raise FirestickError(
                        "Autorizzazione ADB rifiutata o scaduta sulla TV. "
                        "Premi 'Consenti debug USB' sullo schermo Firestick e riprova."
                    )
            else:
                raise ConnectionError(f"Risposta handshake ADB inattesa: 0x{cmd:08x}")

    def shell(self, command, timeout=6.0):
        if self.sock is None:
            raise RuntimeError("Client ADB non connesso")
        prev_timeout = self.sock.gettimeout()
        self.sock.settimeout(timeout)
        local_id = self._next_local_id
        self._next_local_id += 1
        remote_id = 0
        out = bytearray()
        try:
            svc = f"shell:{command}\x00".encode("utf-8")
            self._send_packet(A_OPEN, local_id, 0, svc)
            while True:
                cmd, arg0, arg1, data = self._read_packet()
                if cmd == A_OKAY and arg1 == local_id:
                    remote_id = arg0
                elif cmd == A_WRTE and arg1 == local_id:
                    if data:
                        out.extend(data)
                    rid = remote_id or arg0
                    self._send_packet(A_OKAY, local_id, rid, b"")
                elif cmd == A_CLSE and arg1 == local_id:
                    if remote_id:
                        try:
                            self._send_packet(A_CLSE, local_id, remote_id, b"")
                        except Exception:
                            pass
                    break
            return out.decode("utf-8", errors="replace")
        finally:
            try:
                self.sock.settimeout(prev_timeout)
            except Exception:
                pass

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


# ---------------------------------------------------------------------
# Discovery SSDP / ARP / Porte Wi-Fi Firestick
# ---------------------------------------------------------------------
def _strip_ns(tag):
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def parse_ssdp_device_xml(xml_text, location, fallback_ip, headers_text=""):
    """Estrae eventuale device DLNA e/o Firestick dall'XML UPnP/DIAL (senza vincoli di namespace)."""
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return None, None

    friendly = ""
    model = ""
    manufacturer = ""
    ctrl_url = ""

    for elem in root.iter():
        lname = _strip_ns(elem.tag).lower()
        val = (elem.text or "").strip()
        if lname == "friendlyname" and not friendly and val:
            friendly = val
        elif lname == "modelname" and not model and val:
            model = val
        elif lname == "manufacturer" and not manufacturer and val:
            manufacturer = val
        elif lname == "service":
            st_val = ""
            cu_val = ""
            for ch in elem:
                cname = _strip_ns(ch.tag).lower()
                cval = (ch.text or "").strip()
                if cname == "servicetype":
                    st_val = cval
                elif cname == "controlurl":
                    cu_val = cval
            if "avtransport" in st_val.lower() and cu_val and not ctrl_url:
                ctrl_url = urllib.parse.urljoin(location, cu_val)

    pu = urllib.parse.urlsplit(location)
    ip = pu.hostname or fallback_ip

    dlna_dev = None
    if ctrl_url:
        dlna_dev = {
            "id": f"dlna:{ip}",
            "name": friendly or "Smart TV",
            "model": model or "DLNA TV",
            "kind": "dlna",
            "ip": ip,
            "port": pu.port or 80,
            "control_url": ctrl_url,
        }

    haystack = " ".join([friendly, model, manufacturer, headers_text or ""]).lower()
    is_fire = any(h in haystack for h in _SSDP_AMAZON_HINTS)
    fire_dev = None
    if is_fire:
        fire_dev = {
            "id": f"firestick:{ip}",
            "name": friendly or "Fire TV Stick",
            "model": model or "Amazon Fire TV",
            "kind": "firestick",
            "ip": ip,
            "port": 5555,
            "control_url": ctrl_url or "",
        }

    return dlna_dev, fire_dev


def probe_tcp_port(ip, port, timeout=0.35):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, int(port))) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def _is_private_lan_ip(ip):
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        a, b, c, d = (int(p) for p in parts)
    except ValueError:
        return False
    if d in (0, 255):
        return False
    if a == 10:
        return True
    if a == 192 and b == 168:
        return True
    if a == 172 and 16 <= b <= 31:
        return True
    return False


def arp_neighbor_ips(max_hosts=48):
    """Restituisce gli IP privati attualmente presenti nella cache ARP di sistema."""
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(["arp", "-a"], timeout=1.5, text=True, errors="replace", **kwargs)
    except Exception:
        return []
    found = []
    seen = set()
    for m in re.finditer(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", out):
        ip = m.group(1)
        if ip not in seen and _is_private_lan_ip(ip):
            seen.add(ip)
            found.append(ip)
            if len(found) >= max_hosts:
                break
    return found


def probe_kodi_rpc(ip, port=8080, timeout=0.4):
    """Verifica se su ip:port risponde Kodi JSON-RPC."""
    if requests is None:
        return False
    try:
        r = requests.post(
            f"http://{ip}:{port}/jsonrpc",
            json={"jsonrpc": "2.0", "id": 1, "method": "JSONRPC.Ping"},
            timeout=timeout,
        )
        return r.status_code == 200 and "pong" in r.text.lower()
    except Exception:
        return False


def scan_firestick_candidates(existing_ips=None, saved_devices=None, timeout=0.35):
    """Controlla ARP + dispositivi salvati cercando porte ADB (5555) o Kodi (8080)."""
    existing = set(existing_ips or ())
    saved_map = {}
    for d in (saved_devices or ()):
        ip = str(d.get("ip") or "").strip()
        if ip:
            saved_map[ip] = d

    candidates = []
    seen = set()
    for ip in list(saved_map.keys()) + arp_neighbor_ips():
        if ip not in seen and ip not in existing:
            seen.add(ip)
            candidates.append(ip)

    results = []

    def _check(ip):
        adb_ok = probe_tcp_port(ip, 5555, timeout=timeout)
        kodi_ok = False if adb_ok else probe_tcp_port(ip, 8080, timeout=timeout) and probe_kodi_rpc(ip, 8080, timeout=timeout)
        saved = saved_map.get(ip)
        if adb_ok or kodi_ok or saved:
            name = (saved or {}).get("name") or ("Firestick / Android TV" if adb_ok else "Kodi Firestick")
            model_parts = ["Fire TV Stick"]
            if adb_ok:
                model_parts.append("ADB Wi-Fi")
            elif kodi_ok:
                model_parts.append("Kodi")
            elif saved:
                model_parts.append("Salvata")
            return {
                "id": f"firestick:{ip}",
                "name": name,
                "model": " • ".join(model_parts),
                "kind": "firestick",
                "ip": ip,
                "port": int((saved or {}).get("port") or (5555 if adb_ok else 8080 if kodi_ok else 5555)),
                "control_url": "",
                "adb_ready": adb_ok,
                "kodi_ready": kodi_ok,
                "manual": bool(saved),
            }
        return None

    if candidates:
        with ThreadPoolExecutor(max_workers=min(16, len(candidates))) as pool:
            for item in pool.map(_check, candidates):
                if item is not None:
                    results.append(item)
    return results


# ---------------------------------------------------------------------
# Pagina Web Player HTML5/HLS + Cast/Stop su Firestick
# ---------------------------------------------------------------------
def build_cast_player_html(stream_url, title="VAZN Live", is_hls=True):
    """Genera una pagina TV fullscreen con hls.js + fallback nativo (ottimizzata per Amazon Silk)."""
    safe_title = (
        str(title or "VAZN Live")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    js_url = json.dumps(str(stream_url or ""))
    js_hls = "true" if is_hls else "false"
    return f"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_title} — VAZN TV</title>
<style>
  html, body {{
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: #000; color: #fff; font-family: system-ui, sans-serif;
    overflow: hidden;
  }}
  #wrap {{ position: relative; width: 100vw; height: 100vh; background: #000; }}
  video {{ width: 100%; height: 100%; object-fit: contain; background: #000; }}
  #hud {{
    position: absolute; top: 20px; left: 24px; right: 24px;
    display: flex; justify-content: space-between; align-items: center;
    padding: 10px 16px; border-radius: 10px;
    background: rgba(15, 17, 23, 0.78); border: 1px solid rgba(255,255,255,0.12);
    transition: opacity 0.4s ease; pointer-events: none;
  }}
  #hud.hidden {{ opacity: 0; }}
  #badge {{ color: #ff5252; font-weight: 700; font-size: 14px; }}
  #playbtn {{
    position: absolute; inset: 0; margin: auto; width: 220px; height: 64px;
    border-radius: 12px; border: 2px solid #ff5252; background: rgba(20,20,28,0.92);
    color: #fff; font-size: 18px; font-weight: 700; cursor: pointer; display: none;
  }}
</style>
<script src="https://cdn.jsdelivr.net/npm/hls.js@1.5.17/dist/hls.min.js"></script>
</head>
<body>
<div id="wrap">
  <video id="v" autoplay playsinline controls></video>
  <div id="hud">
    <span><strong>VAZN</strong> &bull; {safe_title}</span>
    <span id="badge">LIVE</span>
  </div>
  <button id="playbtn" onclick="startPlay()">&#9654; Avvia Stream</button>
</div>
<script>
const STREAM_URL = {js_url};
const IS_HLS = {js_hls};
const video = document.getElementById('v');
const hud = document.getElementById('hud');
const btn = document.getElementById('playbtn');
let hideTimer = null;

function flashHud() {{
  hud.classList.remove('hidden');
  clearTimeout(hideTimer);
  hideTimer = setTimeout(() => hud.classList.add('hidden'), 4500);
}}

function tryAutoPlay() {{
  const p = video.play();
  if (p && typeof p.catch === 'function') {{
    p.then(() => {{ btn.style.display = 'none'; flashHud(); }})
     .catch(() => {{ btn.style.display = 'block'; }});
  }}
}}

function startPlay() {{
  btn.style.display = 'none';
  if (IS_HLS && window.Hls && Hls.isSupported()) {{
    if (window._hls) {{ try {{ window._hls.destroy(); }} catch (e) {{}} }}
    const hls = new Hls({{ lowLatencyMode: true, backBufferLength: 60 }});
    window._hls = hls;
    hls.loadSource(STREAM_URL);
    hls.attachMedia(video);
    hls.on(Hls.Events.MANIFEST_PARSED, () => tryAutoPlay());
    hls.on(Hls.Events.ERROR, (ev, data) => {{
      if (data && data.fatal) {{
        setTimeout(() => hls.startLoad(), 1500);
      }}
    }});
  }} else {{
    video.src = STREAM_URL;
    tryAutoPlay();
  }}
}}

document.addEventListener('keydown', (e) => {{
  flashHud();
  if (e.key === 'Enter' || e.key === ' ' || e.key === 'MediaPlayPause') {{
    if (video.paused) tryAutoPlay(); else video.pause();
  }}
}});
video.addEventListener('playing', flashHud);
startPlay();
</script>
</body>
</html>
"""


def _kodi_play_url(ip, port, media_url, timeout=4.0):
    if requests is None:
        return False
    r = requests.post(
        f"http://{ip}:{port}/jsonrpc",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "Player.Open",
            "params": {"item": {"file": media_url}},
        },
        timeout=timeout,
    )
    r.raise_for_status()
    return "result" in r.json()


def _kodi_stop(ip, port, timeout=2.0):
    if requests is None:
        return
    try:
        r = requests.post(
            f"http://{ip}:{port}/jsonrpc",
            json={"jsonrpc": "2.0", "id": 1, "method": "Player.GetActivePlayers"},
            timeout=timeout,
        )
        for p in (r.json().get("result") or []):
            pid = p.get("playerid")
            if pid is not None:
                requests.post(
                    f"http://{ip}:{port}/jsonrpc",
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "Player.Stop",
                        "params": {"playerid": pid},
                    },
                    timeout=timeout,
                )
    except Exception:
        pass


def choose_firestick_launch_plan(installed_packages, stream_url, player_page_url, content_type):
    """Seleziona il miglior player installato sulla Firestick e costruisce il comando `am start`."""
    pkgs = set(installed_packages or ())
    mime = content_type or "application/x-mpegurl"

    # La pagina player HTML (YouTube split/embed) va aperta in un browser, non in VLC
    for pkg, label in FIRESTICK_NATIVE_PLAYERS:
        if pkg in pkgs and stream_url != player_page_url:
            q_url = shlex.quote(stream_url)
            q_mime = shlex.quote(mime)
            cmd = f"am start -a android.intent.action.VIEW -d {q_url} -t {q_mime} -p {pkg}"
            return {"package": pkg, "label": label, "cmd": cmd, "kind": "native"}

    for pkg, label in FIRESTICK_WEB_PLAYERS:
        if pkg in pkgs:
            target_u = player_page_url or stream_url
            q_url = shlex.quote(target_u)
            cmd = f"am start -a android.intent.action.VIEW -d {q_url} -p {pkg}"
            return {"package": pkg, "label": label, "cmd": cmd, "kind": "web"}

    q_url = shlex.quote(stream_url)
    q_mime = shlex.quote(mime)
    return {
        "package": "",
        "label": "Player Android",
        "cmd": f"am start -a android.intent.action.VIEW -d {q_url} -t {q_mime}",
        "kind": "generic",
    }


def _parse_pm_packages(pm_output):
    pkgs = set()
    for line in (pm_output or "").splitlines():
        s = line.strip()
        if s.startswith("package:"):
            pkgs.add(s[len("package:"):].strip())
    return pkgs


def cast_to_firestick(
    ip,
    port=5555,
    stream_url="",
    player_page_url="",
    content_type="application/x-mpegurl",
    title="VAZN Live",
    key_path=None,
):
    """Avvia la riproduzione dello stream LAN sulla Firestick (Kodi HTTP o ADB Wi-Fi)."""
    if int(port or 5555) == 8080 and probe_kodi_rpc(ip, 8080):
        if _kodi_play_url(ip, 8080, stream_url):
            return {"mode": "kodi", "ip": ip, "port": 8080, "package": "org.xbmc.kodi", "label": "Kodi"}

    adb_port = 5555 if int(port or 5555) == 8080 else int(port or 5555)
    try:
        with AdbWifiClient(ip, adb_port, key_path=key_path) as adb:
            adb.connect(timeout=5.0, auth_prompt_timeout=22.0)
            try:
                adb.shell("input keyevent KEYCODE_WAKEUP", timeout=3.0)
            except Exception:
                pass
            pm_out = adb.shell("pm list packages", timeout=5.0)
            pkgs = _parse_pm_packages(pm_out)
            plan = choose_firestick_launch_plan(pkgs, stream_url, player_page_url, content_type)
            out = adb.shell(plan["cmd"], timeout=6.0)
            low = out.lower()
            if "error:" in low or "unable to resolve intent" in low or "activity not found" in low:
                # Secondo tentativo: per VLC prova senza -t mime o con pagina Silk
                if plan["package"] == "org.videolan.vlc":
                    out2 = adb.shell(
                        f"am start -a android.intent.action.VIEW -d {shlex.quote(stream_url)} -p org.videolan.vlc",
                        timeout=6.0,
                    )
                    if "error:" not in out2.lower():
                        return {
                            "mode": "adb",
                            "ip": ip,
                            "port": adb_port,
                            "package": plan["package"],
                            "label": plan["label"],
                        }
                if "com.amazon.cloud9" in pkgs and player_page_url and plan["package"] != "com.amazon.cloud9":
                    out3 = adb.shell(
                        f"am start -a android.intent.action.VIEW -d {shlex.quote(player_page_url)} -p com.amazon.cloud9",
                        timeout=6.0,
                    )
                    if "error:" not in out3.lower():
                        return {
                            "mode": "adb",
                            "ip": ip,
                            "port": adb_port,
                            "package": "com.amazon.cloud9",
                            "label": "Amazon Silk",
                        }
                raise FirestickError(
                    "Firestick connessa, ma nessun player video compatibile trovato. "
                    "Installa gratis 'VLC' oppure 'Amazon Silk' dall'Appstore Fire TV."
                )
            return {
                "mode": "adb",
                "ip": ip,
                "port": adb_port,
                "package": plan["package"],
                "label": plan["label"],
            }
    except FirestickError:
        raise
    except (ConnectionRefusedError, TimeoutError, socket.timeout, OSError) as e:
        # Ultimo tentativo su Kodi:8080 se attivo
        if probe_kodi_rpc(ip, 8080) and _kodi_play_url(ip, 8080, stream_url):
            return {"mode": "kodi", "ip": ip, "port": 8080, "package": "org.xbmc.kodi", "label": "Kodi"}
        raise FirestickError(
            f"Impossibile connettersi alla Firestick ({ip}:{adb_port}): {e}.\n"
            "Sulla Firestick abilita: Impostazioni -> La mia Fire TV -> Informazioni (clicca 7 volte) "
            "-> Opzioni sviluppatori -> Debug ADB: ON.\n"
            "Oppure installa un'app ricevitore DLNA come AirScreen / Kodi."
        ) from e


def stop_firestick_cast(session_info, key_path=None):
    """Interrompe la riproduzione attiva su Firestick."""
    if not isinstance(session_info, dict):
        return
    ip = session_info.get("ip")
    if not ip:
        return
    if session_info.get("mode") == "kodi":
        _kodi_stop(ip, session_info.get("port", 8080))
        return
    if session_info.get("mode") == "adb":
        pkg = session_info.get("package") or ""
        try:
            with AdbWifiClient(ip, session_info.get("port", 5555), key_path=key_path) as adb:
                adb.connect(timeout=3.0, auth_prompt_timeout=3.0)
                if pkg:
                    adb.shell(f"am force-stop {shlex.quote(pkg)}", timeout=3.0)
                else:
                    adb.shell("input keyevent KEYCODE_HOME", timeout=3.0)
        except Exception:
            pass
