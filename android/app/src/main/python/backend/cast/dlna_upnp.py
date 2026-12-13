"""UPnP AV: SSDP per interfaccia, device description, sonda unicast, client SOAP con errori leggibili."""

from __future__ import annotations

import re
import select
import socket
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

import requests

from .provider import CastError

AVT = "urn:schemas-upnp-org:service:AVTransport:1"
RCS = "urn:schemas-upnp-org:service:RenderingControl:1"

SSDP_TARGETS = (
    "urn:schemas-upnp-org:device:MediaRenderer:1",
    "urn:schemas-upnp-org:service:AVTransport:1",
)

UPNP_ERRORS = {
    401: "Azione non valida per la TV.",
    402: "Parametri non validi inviati alla TV.",
    501: "La TV non è riuscita a eseguire l'azione.",
    701: "Operazione non disponibile nello stato attuale della TV.",
    702: "La TV dice che non c'è nessun contenuto da riprodurre.",
    703: "La TV non riesce a leggere il contenuto.",
    704: "Formato non supportato dalla TV.",
    705: "Il player della TV è bloccato.",
    710: "La TV non supporta questa modalità di ricerca (seek).",
    711: "Posizione di ricerca (seek) non valida.",
    712: "Modalità di riproduzione non supportata dalla TV.",
    714: "Tipo di contenuto (MIME) non accettato dalla TV.",
    715: "La TV è occupata con un altro contenuto.",
    716: "La TV non riesce a raggiungere il contenuto (risorsa non trovata o rete diversa).",
    717: "Velocità di riproduzione non supportata.",
    718: "Istanza del player della TV non valida.",
    737: "La TV non riesce a risolvere il nome del server.",
    738: "Nome di dominio non valido per la TV.",
    739: "Errore del server contattato dalla TV.",
}


def _log(msg: str) -> None:
    try:
        from ..cast_manager import cast_log

        cast_log(msg)
    except Exception:
        pass


class DlnaError(CastError):
    def __init__(self, message: str, upnp_code: int = 0, raw: str = "") -> None:
        super().__init__(message, code=f"DLNA_{upnp_code}" if upnp_code else "DLNA_ERROR", retryable=True)
        self.upnp_code = upnp_code
        self.raw = raw


def _strip(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _child_text(el: ET.Element, name: str) -> str:
    for c in el:
        if _strip(c.tag) == name:
            return (c.text or "").strip()
    return ""


# ---------------------------------------------------------------------------
# SOAP
# ---------------------------------------------------------------------------
def soap_call(control_url: str, service: str, action: str, args: Dict[str, Any], timeout: float = 5.0) -> Dict[str, str]:
    inner = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in args.items())
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{service}">{inner}</u:{action}>'
        "</s:Body></s:Envelope>"
    )
    try:
        resp = requests.post(
            control_url,
            data=envelope.encode("utf-8"),
            headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{service}#{action}"'},
            timeout=timeout,
        )
    except requests.Timeout:
        _log(f"SOAP {action} timeout su {control_url}")
        raise DlnaError("La TV non risponde (timeout). Controlla che sia accesa e sulla stessa rete.")
    except requests.RequestException as exc:
        _log(f"SOAP {action} errore rete su {control_url}: {exc}")
        raise DlnaError(f"TV non raggiungibile: {exc}")
    body = resp.text or ""
    _log(f"SOAP {action} -> {control_url} HTTP {resp.status_code}\n  req: {inner[:900]}\n  resp: {body[:900]}")
    if resp.status_code >= 400:
        m = re.search(r"<(?:\w+:)?errorCode>\s*(\d+)\s*<", body)
        d = re.search(r"<(?:\w+:)?errorDescription>([^<]*)<", body)
        code = int(m.group(1)) if m else 0
        human = UPNP_ERRORS.get(code) or (d.group(1).strip() if d else f"Errore HTTP {resp.status_code} dalla TV.")
        raise DlnaError(f"{human}" + (f" (codice UPnP {code})" if code else ""), upnp_code=code, raw=body[:500])
    out: Dict[str, str] = {}
    try:
        root = ET.fromstring(body)
        for el in root.iter():
            if len(el) == 0 and el.text is not None and _strip(el.tag) not in ("Envelope", "Body"):
                out[_strip(el.tag)] = el.text
    except ET.ParseError:
        pass
    return out


# ---------------------------------------------------------------------------
# Descrizione dispositivo
# ---------------------------------------------------------------------------
def parse_description(xml_text: str, location: str) -> Optional[Dict[str, Any]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    url_base = ""
    for el in root.iter():
        if _strip(el.tag) == "URLBase" and (el.text or "").strip():
            url_base = el.text.strip()
            break
    base = url_base or location
    best: Optional[Dict[str, Any]] = None
    for dev in root.iter():
        if _strip(dev.tag) != "device":
            continue
        avt = rcs = ""
        for svc in dev.iter():
            if _strip(svc.tag) != "service":
                continue
            stype = _child_text(svc, "serviceType")
            ctl = _child_text(svc, "controlURL")
            if not ctl:
                continue
            if "AVTransport" in stype:
                avt = urllib.parse.urljoin(base, ctl)
            elif "RenderingControl" in stype:
                rcs = urllib.parse.urljoin(base, ctl)
        if not avt:
            continue
        cand = {
            "name": _child_text(dev, "friendlyName"),
            "model": _child_text(dev, "modelName"),
            "manufacturer": _child_text(dev, "manufacturer"),
            "udn": _child_text(dev, "UDN"),
            "device_type": _child_text(dev, "deviceType"),
            "control_url": avt,
            "rendering_control_url": rcs,
            "location": location,
        }
        if best is None or ("MediaRenderer" in cand["device_type"]):
            best = cand
    return best


def fetch_description(location: str, timeout: float = 2.5) -> Optional[Dict[str, Any]]:
    try:
        r = requests.get(location, timeout=timeout)
        if r.status_code != 200:
            _log(f"Descrizione {location} -> HTTP {r.status_code}")
            return None
        dev = parse_description(r.text, location)
        if dev:
            host = urllib.parse.urlsplit(location)
            dev["ip"] = host.hostname or ""
            dev["port"] = host.port or 80
            _log(f"Descrizione {location}: {dev['name']!r} {dev['manufacturer']} {dev['model']} AVT={dev['control_url']} RCS={dev['rendering_control_url']}")
        else:
            _log(f"Descrizione {location}: nessun servizio AVTransport")
        return dev
    except Exception as exc:
        _log(f"Descrizione {location} errore: {exc}")
        return None


# ---------------------------------------------------------------------------
# SSDP per interfaccia
# ---------------------------------------------------------------------------
def _msearch(st: str) -> bytes:
    return (
        "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\nMX: 2\r\n'
        f"ST: {st}\r\nUSER-AGENT: SCENA/3 UPnP/1.1\r\n\r\n"
    ).encode("ascii")


def ssdp_search(ifaces: List[Dict[str, Any]], timeout: float = 3.0, unicast_to: str = "") -> Dict[str, Dict[str, str]]:
    """M-SEARCH su ogni interfaccia candidata (un socket legato a ciascun IP locale)."""
    socks: List[Tuple[socket.socket, Dict[str, Any]]] = []
    for i in ifaces:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((i["ip"], 0))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(i["ip"]))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
            socks.append((s, i))
        except Exception as exc:
            _log(f"SSDP: socket su {i.get('name')} {i.get('ip')} non utilizzabile: {exc}")
            s.close()
    found: Dict[str, Dict[str, str]] = {}
    dest = (unicast_to, 1900) if unicast_to else ("239.255.255.250", 1900)
    try:
        for rep in range(2):
            for s, i in socks:
                for st in SSDP_TARGETS:
                    try:
                        s.sendto(_msearch(st), dest)
                    except Exception as exc:
                        _log(f"SSDP: invio da {i['ip']} ({i['name']}) fallito: {exc}")
            time.sleep(0.05)
        deadline = time.time() + max(0.8, timeout)
        sockmap = {s: i for s, i in socks}
        while time.time() < deadline and socks:
            ready, _, _ = select.select(list(sockmap.keys()), [], [], 0.25)
            for s in ready:
                try:
                    data, addr = s.recvfrom(4096)
                except Exception:
                    continue
                text = data.decode("utf-8", errors="replace")
                hdrs = {}
                for line in text.splitlines()[1:]:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        hdrs[k.strip().lower()] = v.strip()
                loc = hdrs.get("location", "")
                if loc and loc not in found:
                    found[loc] = {"src_ip": addr[0], "usn": hdrs.get("usn", ""), "via_iface": sockmap[s]["name"], "via_ip": sockmap[s]["ip"]}
                    _log(f"SSDP risposta da {addr[0]} via {sockmap[s]['name']}({sockmap[s]['ip']}) LOCATION={loc} USN={hdrs.get('usn', '')}")
    finally:
        for s, _ in socks:
            try:
                s.close()
            except Exception:
                pass
    return found


COMMON_DESC_PATHS: List[Tuple[int, str]] = [
    (9197, "/dmr"),  # Samsung DMR
    (7676, "/smp_2_"),
    (49152, "/description.xml"),
    (49153, "/description.xml"),
    (8080, "/description.xml"),
    (55000, "/dmr"),
    (52235, "/dmr/SamsungMRDesc.xml"),
    (1400, "/xml/device_description.xml"),
    (8008, "/ssdp/device-desc.xml"),
    (8000, "/description.xml"),
    (80, "/description.xml"),
    (2869, "/upnphost/udhisapi.dll?content=uuid:"),
    (7000, "/description.xml"),
]


def probe_unicast(ip: str, local_ip: str = "", known_location: str = "") -> Optional[Dict[str, Any]]:
    """Cerca la descrizione UPnP di una TV di cui si conosce solo l'IP."""
    ip = ip.strip()
    cands: List[str] = []
    if known_location:
        cands.append(known_location)
    if local_ip:
        found = ssdp_search([{"name": "probe", "ip": local_ip}], timeout=1.8, unicast_to=ip)
        cands.extend(loc for loc in found.keys())
    for port, path in COMMON_DESC_PATHS:
        cands.append(f"http://{ip}:{port}{path}")
    seen: List[str] = []
    for c in cands:
        if c not in seen:
            seen.append(c)

    def _try(loc: str) -> Optional[Dict[str, Any]]:
        return fetch_description(loc, timeout=1.6)

    with ThreadPoolExecutor(max_workers=8) as pool:
        for dev in pool.map(_try, seen):
            if dev:
                _log(f"Sonda unicast {ip}: trovata descrizione {dev['location']}")
                return dev
    _log(f"Sonda unicast {ip}: nessuna descrizione UPnP trovata")
    return None


def format_hms(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def parse_hms(text: str) -> float:
    m = re.match(r"^\s*(\d+):(\d{1,2}):(\d{1,2})(?:\.\d+)?\s*$", text or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
