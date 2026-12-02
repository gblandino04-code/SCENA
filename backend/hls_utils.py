"""Utility HLS condivise dal Core (proxy m3u8 senza dipendenze da moduli sorgente)."""

from __future__ import annotations

import re
import urllib.parse
from typing import List


def rewrite_m3u8_for_proxy(
    m3u8_text: str,
    source_url: str,
    proxy_base_url: str,
    token: str,
    referer: str,
    origin: str = "",
) -> str:
    """Riscrive tutti i link assoluti/relativi e URI="..." di una playlist HLS verso il proxy locale autenticato."""

    def _wrap(raw_uri: str) -> str:
        abs_u = urllib.parse.urljoin(source_url, raw_uri.strip())
        qs = urllib.parse.urlencode({
            "url": abs_u,
            "referer": referer,
            "origin": origin,
            "token": token,
        })
        return f"{proxy_base_url}/api/v1/proxy/hls?{qs}"

    out_lines: List[str] = []
    for line in (m3u8_text or "").splitlines():
        st = line.strip()
        if not st:
            out_lines.append(line)
            continue
        if st.startswith("#"):
            rewritten = re.sub(
                r'URI="([^"]+)"',
                lambda m: f'URI="{_wrap(m.group(1))}"',
                line,
            )
            out_lines.append(rewritten)
        else:
            out_lines.append(_wrap(st))
    return "\n".join(out_lines) + "\n"
