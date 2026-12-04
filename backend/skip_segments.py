"""Risolutore segmenti Skip (SponsorBlock per YouTube, AniSkip per Anime, IntroDB/TheIntroDB per Serie TV & Film)."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests

_LOCK = threading.RLock()
_CACHE_TTL_SEC = 900.0
_SEG_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_MAL_CACHE: Dict[str, Tuple[float, int]] = {}
_IMDB_CACHE: Dict[str, Tuple[float, str]] = {}

_HTTP_HEADERS = {
    "User-Agent": "SCENA/1.0 (Desktop Media Player)",
    "Accept": "application/json",
}

_SB_CATEGORY_META: Dict[str, Tuple[str, str]] = {
    "sponsor": ("Sponsor", "#00d400"),
    "selfpromo": ("Autopromozione", "#facc15"),
    "interaction": ("Promemoria iscrizione", "#c084fc"),
    "intro": ("Intro", "#22d3ee"),
    "outro": ("Outro", "#3b82f6"),
    "preview": ("Anteprima / Recap", "#38bdf8"),
    "music_offtopic": ("Sezione non musicale", "#fb923c"),
}


def _clean_media_title(raw_title: str) -> str:
    t = str(raw_title or "").strip()
    if not t:
        return ""
    t = re.split(r"\s+[—–-]\s+Ep\.?\s*\d+", t, maxsplit=1, flags=re.I)[0]
    t = re.sub(r"\s*\((?:SUB\s*ITA|DUB\s*ITA|ITA|ENG|HD|4K|1080p|\d{4})\)\s*", " ", t, flags=re.I)
    t = re.sub(r"\b(?:SUB\s*ITA|DUB\s*ITA)\b", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" -–—:")
    return t


def _cache_get(cache: Dict[str, Tuple[float, Any]], key: str) -> Any:
    now = time.monotonic()
    with _LOCK:
        hit = cache.get(key)
        if hit and (now - hit[0]) < _CACHE_TTL_SEC:
            return hit[1]
    return None


def _cache_set(cache: Dict[str, Tuple[float, Any]], key: str, val: Any) -> None:
    with _LOCK:
        if len(cache) > 400:
            oldest = sorted(cache.items(), key=lambda kv: kv[1][0])[:100]
            for k, _ in oldest:
                cache.pop(k, None)
        cache[key] = (time.monotonic(), val)


def _fetch_sponsorblock(video_id: str) -> Dict[str, Any]:
    vid = str(video_id or "").strip()
    if not vid:
        return {"ok": True, "provider": "sponsorblock", "segments": []}
    prefix = hashlib.sha256(vid.encode("utf-8")).hexdigest()[:4]
    cats = json.dumps(["sponsor", "selfpromo", "interaction", "intro", "outro", "preview", "music_offtopic"])
    url = f"https://sponsor.ajay.app/api/skipSegments/{prefix}?categories={urllib.parse.quote(cats)}"
    try:
        r = requests.get(url, headers=_HTTP_HEADERS, timeout=4.5)
        if r.status_code == 404 or r.status_code != 200:
            return {"ok": True, "provider": "sponsorblock", "segments": []}
        rows = r.json()
        if not isinstance(rows, list):
            return {"ok": True, "provider": "sponsorblock", "segments": []}
        match = next((row for row in rows if isinstance(row, dict) and str(row.get("videoID") or "") == vid), None)
        if not match:
            return {"ok": True, "provider": "sponsorblock", "segments": []}
        out: List[Dict[str, Any]] = []
        for idx, seg in enumerate(match.get("segments") or []):
            if not isinstance(seg, dict):
                continue
            arr = seg.get("segment")
            if not isinstance(arr, list) or len(arr) < 2:
                continue
            start = float(arr[0] or 0)
            end = float(arr[1] or 0)
            if end <= start + 0.5:
                continue
            cat = str(seg.get("category") or "sponsor").lower()
            label, color = _SB_CATEGORY_META.get(cat, ("Sponsor", "#00d400"))
            out.append({
                "id": str(seg.get("UUID") or f"sb_{idx}_{int(start)}"),
                "category": cat,
                "label": label,
                "color": color,
                "start": round(start, 2),
                "end": round(end, 2),
                "verified": True,
                "provider": "sponsorblock",
            })
        out.sort(key=lambda s: s["start"])
        return {"ok": True, "provider": "sponsorblock", "segments": out}
    except Exception:
        return {"ok": True, "provider": "sponsorblock", "segments": []}


def _resolve_mal_id_anilist(title: str) -> int:
    clean = _clean_media_title(title)
    if not clean:
        return 0
    ck = clean.lower()
    cached = _cache_get(_MAL_CACHE, ck)
    if cached is not None:
        return int(cached)
    gql = "query ($search: String) { Media(search: $search, type: ANIME) { idMal } }"
    try:
        r = requests.post(
            "https://graphql.anilist.co",
            json={"query": gql, "variables": {"search": clean}},
            headers=_HTTP_HEADERS,
            timeout=4.0,
        )
        if r.status_code == 200:
            data = r.json()
            mal_id = int(((data.get("data") or {}).get("Media") or {}).get("idMal") or 0)
            if mal_id > 0:
                _cache_set(_MAL_CACHE, ck, mal_id)
                return mal_id
    except Exception:
        pass
    _cache_set(_MAL_CACHE, ck, 0)
    return 0


def _fetch_aniskip(title: str, episode: int, duration: float = 0.0) -> Dict[str, Any]:
    if episode < 1:
        return {"ok": True, "provider": "aniskip", "segments": []}
    mal_id = _resolve_mal_id_anilist(title)
    if mal_id <= 0:
        return {"ok": True, "provider": "aniskip", "segments": []}
    qs = f"types=op&types=ed&types=recap&episodeLength={int(max(0, duration))}"
    url = f"https://api.aniskip.com/v2/skip-times/{mal_id}/{int(episode)}?{qs}"
    try:
        r = requests.get(url, headers=_HTTP_HEADERS, timeout=4.5)
        if r.status_code != 200:
            return {"ok": True, "provider": "aniskip", "mal_id": mal_id, "segments": []}
        body = r.json()
        results = body.get("results") if isinstance(body, dict) else None
        if not isinstance(results, list):
            return {"ok": True, "provider": "aniskip", "mal_id": mal_id, "segments": []}
        out: List[Dict[str, Any]] = []
        type_map = {
            "op": ("intro", "Intro", "#22c55e"),
            "ed": ("outro", "Sigla finale", "#3b82f6"),
            "recap": ("recap", "Riepilogo", "#38bdf8"),
        }
        for idx, item in enumerate(results):
            if not isinstance(item, dict):
                continue
            iv = item.get("interval") or {}
            start = float(iv.get("startTime") or 0)
            end = float(iv.get("endTime") or 0)
            if end <= start + 2.0:
                continue
            raw_t = str(item.get("skipType") or "op").lower()
            cat, label, color = type_map.get(raw_t, ("intro", "Intro", "#22c55e"))
            out.append({
                "id": str(item.get("skipId") or f"aniskip_{raw_t}_{idx}"),
                "category": cat,
                "label": label,
                "color": color,
                "start": round(start, 2),
                "end": round(end, 2),
                "verified": True,
                "provider": "aniskip",
            })
        out.sort(key=lambda s: s["start"])
        return {"ok": True, "provider": "aniskip", "mal_id": mal_id, "segments": out}
    except Exception:
        return {"ok": True, "provider": "aniskip", "mal_id": mal_id, "segments": []}


def _resolve_imdb_id(title: str, is_tv: bool = True) -> str:
    clean = _clean_media_title(title)
    if not clean:
        return ""
    ck = f"{'tv' if is_tv else 'mv'}:{clean.lower()}"
    cached = _cache_get(_IMDB_CACHE, ck)
    if cached is not None:
        return str(cached)

    imdb_id = ""
    # 1) TVMaze per Serie TV (veloce, pubblico, restituisce externals.imdb esatto)
    if is_tv:
        try:
            r = requests.get(
                f"https://api.tvmaze.com/singlesearch/shows?q={urllib.parse.quote(clean)}",
                headers=_HTTP_HEADERS,
                timeout=3.5,
            )
            if r.status_code == 200:
                js = r.json()
                cand = str(((js or {}).get("externals") or {}).get("imdb") or "").strip()
                if cand.startswith("tt"):
                    imdb_id = cand
        except Exception:
            pass

    # 2) IMDb public suggestion endpoint (funziona per Film e Serie TV)
    if not imdb_id:
        try:
            q_slug = urllib.parse.quote(clean.lower())
            r = requests.get(
                f"https://v3.sg.media-imdb.com/suggestion/x/{q_slug}.json",
                headers=_HTTP_HEADERS,
                timeout=3.5,
            )
            if r.status_code == 200:
                items = (r.json() or {}).get("d") or []
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    tid = str(it.get("id") or "")
                    if not tid.startswith("tt"):
                        continue
                    qid = str(it.get("qid") or "").lower()
                    if is_tv and ("tv" in qid or "series" in qid):
                        imdb_id = tid
                        break
                    if not is_tv and ("movie" in qid or "film" in qid):
                        imdb_id = tid
                        break
                if not imdb_id and items:
                    first_id = str(items[0].get("id") or "")
                    if first_id.startswith("tt"):
                        imdb_id = first_id
        except Exception:
            pass

    _cache_set(_IMDB_CACHE, ck, imdb_id)
    return imdb_id


def _fetch_tv_movie_intro(title: str, season: Optional[int], episode: Optional[int]) -> Dict[str, Any]:
    is_tv = bool(season and episode and season >= 1 and episode >= 1)
    imdb_id = _resolve_imdb_id(title, is_tv=is_tv)
    if not imdb_id:
        return {"ok": True, "provider": "none", "segments": []}

    out: List[Dict[str, Any]] = []
    provider = "none"

    # 1) IntroDB (serie TV)
    if is_tv:
        try:
            url = f"https://api.introdb.app/intro?imdb_id={urllib.parse.quote(imdb_id)}&season={int(season)}&episode={int(episode)}"
            r = requests.get(url, headers=_HTTP_HEADERS, timeout=4.0)
            if r.status_code == 200:
                js = r.json()
                if isinstance(js, dict):
                    start = float(js.get("start_sec") if js.get("start_sec") is not None else (js.get("start_ms") or 0) / 1000.0)
                    end = float(js.get("end_sec") if js.get("end_sec") is not None else (js.get("end_ms") or 0) / 1000.0)
                    if end > start + 2.0:
                        provider = "introdb"
                        out.append({
                            "id": f"introdb_{imdb_id}_s{season}_e{episode}",
                            "category": "intro",
                            "label": "Intro",
                            "color": "#22c55e",
                            "start": round(start, 2),
                            "end": round(end, 2),
                            "verified": True,
                            "provider": "introdb",
                        })
        except Exception:
            pass

    # 2) TheIntroDB fallback (supporta intro, recap, credits per TV e Film)
    if not out:
        try:
            params = {"imdb_id": imdb_id}
            if is_tv:
                params["season"] = str(int(season))
                params["episode"] = str(int(episode))
            url = f"https://api.theintrodb.org/v1/media?{urllib.parse.urlencode(params)}"
            r = requests.get(url, headers=_HTTP_HEADERS, timeout=4.0)
            if r.status_code == 200:
                js = r.json()
                if isinstance(js, dict):
                    seg_specs = [
                        ("intro", "intro", "Intro", "#22c55e"),
                        ("recap", "recap", "Riepilogo", "#38bdf8"),
                        ("credits", "outro", "Titoli di coda", "#3b82f6"),
                    ]
                    for key, cat, label, color in seg_specs:
                        block = js.get(key)
                        entries = block if isinstance(block, list) else ([block] if isinstance(block, dict) else [])
                        for idx, entry in enumerate(entries):
                            if not isinstance(entry, dict):
                                continue
                            s_ms = entry.get("start_ms")
                            e_ms = entry.get("end_ms")
                            start = float(s_ms) / 1000.0 if s_ms is not None else float(entry.get("start_sec") or 0)
                            end = float(e_ms) / 1000.0 if e_ms is not None else float(entry.get("end_sec") or 0)
                            if end > start + 2.0:
                                provider = "theintrodb"
                                out.append({
                                    "id": f"tidb_{key}_{imdb_id}_{idx}",
                                    "category": cat,
                                    "label": label,
                                    "color": color,
                                    "start": round(start, 2),
                                    "end": round(end, 2),
                                    "verified": True,
                                    "provider": "theintrodb",
                                })
        except Exception:
            pass

    out.sort(key=lambda s: s["start"])
    return {"ok": True, "provider": provider, "imdb_id": imdb_id, "segments": out}


def get_skip_segments(
    source: str,
    media_id: str,
    title: str = "",
    season: Optional[int] = None,
    episode: Optional[int] = None,
    duration: float = 0.0,
) -> Dict[str, Any]:
    src = str(source or "").strip().lower()
    mid = str(media_id or "").strip()
    clean_title = _clean_media_title(title)
    ck = f"{src}:{mid}:{clean_title.lower()}:{season or 0}:{episode or 0}"
    cached = _cache_get(_SEG_CACHE, ck)
    if cached is not None:
        return cached

    if src == "youtube":
        res = _fetch_sponsorblock(mid)
    elif src == "anime":
        res = _fetch_aniskip(clean_title or mid, int(episode or 1), duration=duration)
    elif src == "movies_tv":
        res = _fetch_tv_movie_intro(clean_title or mid, season=season, episode=episode)
    else:
        res = {"ok": True, "provider": "none", "segments": []}

    _cache_set(_SEG_CACHE, ck, res)
    return res
