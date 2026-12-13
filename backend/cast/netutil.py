"""Selezione dell'IP locale per la trasmissione DLNA.

NON sostituisce `_detect_lan_ip()` di cast_manager (usata da Chromecast/Firestick): e' usata solo da DlnaProvider.
Su Android l'elenco interfacce (nome, IP, prefisso) arriva dal bridge Kotlin (`ScenaNetInfo`);
la logica di scelta e' tutta qui e non dipende dal nome dell'interfaccia hotspot.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import struct
from typing import Any, Dict, List, Optional

_MOBILE_RX = re.compile(
    r"^(rmnet|ccmni|pdp|ppp|v4-rmnet|clat|rev_rmnet|usb_rmnet|wwan|radio|seth_|tun|tap|dummy|ifb|ip6tnl|sit|lo)",
    re.IGNORECASE,
)


def _log(msg: str) -> None:
    try:
        from ..cast_manager import cast_log

        cast_log(msg)
    except Exception:
        pass


def _android_interfaces() -> Optional[List[Dict[str, Any]]]:
    try:
        from java import jclass  # type: ignore

        raw = str(jclass("com.scena.app.ScenaNetInfo").interfacesJson())
        data = json.loads(raw)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict) and d.get("ip")]
    except Exception:
        return None
    return None


def _posix_interfaces() -> Optional[List[Dict[str, Any]]]:
    try:
        import fcntl  # type: ignore
    except Exception:
        return None
    out: List[Dict[str, Any]] = []
    for _idx, name in socket.if_nameindex():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            packed = struct.pack("256s", name.encode("utf-8")[:15])
            ip = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, packed)[20:24])
            mask = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x891B, packed)[20:24])
            prefix = ipaddress.ip_network(f"0.0.0.0/{mask}").prefixlen
            out.append({"name": name, "ip": ip, "prefix": prefix})
        except Exception:
            continue
        finally:
            s.close()
    return out or None


def _fallback_interfaces() -> List[Dict[str, Any]]:
    # Windows / host generico: l'API standard non espone la netmask, assumiamo /24 (caso domestico).
    out: List[Dict[str, Any]] = []
    seen = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in seen:
                seen.add(ip)
                out.append({"name": "host", "ip": ip, "prefix": 24})
    except Exception:
        pass
    return out


def get_interfaces() -> List[Dict[str, Any]]:
    """Elenco normalizzato [{name, ip, prefix}] di tutte le interfacce IPv4 attive."""
    raw = _android_interfaces() or _posix_interfaces() or _fallback_interfaces()
    out: List[Dict[str, Any]] = []
    for d in raw:
        try:
            ip = str(d.get("ip") or "")
            ipaddress.IPv4Address(ip)
            prefix = int(d.get("prefix") or 24)
            if not (1 <= prefix <= 32):
                prefix = 24
            out.append(
                {"name": str(d.get("name") or "?"), "ip": ip, "prefix": prefix, "role": str(d.get("role") or "")}
            )
        except Exception:
            continue
    return out


def is_candidate(iface: Dict[str, Any]) -> bool:
    """Interfaccia IPv4 privata, non loopback, non mobile/VPN."""
    try:
        addr = ipaddress.IPv4Address(str(iface.get("ip") or ""))
    except Exception:
        return False
    if addr.is_loopback or addr.is_link_local or not addr.is_private:
        return False
    if str(iface.get("role") or "") == "mobile":
        return False
    return not _MOBILE_RX.match(str(iface.get("name") or ""))


def network_pref() -> str:
    """Preferenza utente: auto | wifi | hotspot (impostazione cast_network_iface)."""
    try:
        from ..config import load_local_config

        v = str(load_local_config().get("cast_network_iface") or "auto").lower()
    except Exception:
        v = "auto"
    return v if v in ("auto", "wifi", "hotspot") else "auto"


def apply_preference(ifaces: List[Dict[str, Any]], pref: str = "auto") -> List[Dict[str, Any]]:
    """Restringe al ruolo scelto (calcolato dal bridge Kotlin); se non c'e' nessuna interfaccia, automatico."""
    if pref not in ("wifi", "hotspot"):
        return ifaces
    chosen = [i for i in ifaces if str(i.get("role") or "") == pref]
    if not chosen:
        _log(f"Preferenza rete '{pref}' senza interfacce corrispondenti: uso la modalita' automatica")
        return ifaces
    return chosen


def candidate_interfaces(
    ifaces: Optional[List[Dict[str, Any]]] = None, pref: Optional[str] = None
) -> List[Dict[str, Any]]:
    base = [i for i in (ifaces if ifaces is not None else get_interfaces()) if is_candidate(i)]
    return apply_preference(base, network_pref() if pref is None else pref)


def choose_local_ip(tv_ip: str = "", ifaces: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """Sceglie l'interfaccia locale nella stessa sottorete della TV (netmask), a prescindere dal nome.

    Senza IP della TV restituisce la prima interfaccia candidata. Ritorna None se nulla e' compatibile.
    """
    ifs = ifaces if ifaces is not None else get_interfaces()
    tv = str(tv_ip or "").strip()
    if tv:
        try:
            tv_addr = ipaddress.IPv4Address(tv)
        except Exception:
            tv_addr = None
        if tv_addr is not None:
            best = None
            for i in ifs:
                try:
                    net = ipaddress.ip_network(f"{i['ip']}/{i['prefix']}", strict=False)
                except Exception:
                    continue
                if tv_addr in net and not ipaddress.IPv4Address(i["ip"]).is_loopback:
                    if best is None or i["prefix"] > best["prefix"]:
                        best = i
            if best is not None:
                _log(f"IP locale scelto per TV {tv}: {best['ip']} su {best['name']}/{best['prefix']} (stessa sottorete)")
                return {**best, "reason": "subnet"}
            _log(f"Nessuna interfaccia nella sottorete di {tv}. Interfacce: {ifs}")
            return None
    cands = candidate_interfaces(ifs)
    if cands:
        _log(f"IP locale scelto senza IP TV: {cands[0]['ip']} su {cands[0]['name']}")
        return {**cands[0], "reason": "first_candidate"}
    return None
