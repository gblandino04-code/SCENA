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

_YT_ID_RE = re.compile(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})")
_YT_RAW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _extract_youtube_id(raw_id: str) -> str:
    s = str(raw_id or "").strip()
    if not s:
        return ""
    if s.startswith("youtube:"):
        s = s.split(":", 1)[1].strip()
    if _YT_RAW_ID_RE.match(s):
        return s
    m = _YT_ID_RE.search(s)
    if m:
        return m.group(1)
    if "?" in s:
        head = s.split("?", 1)[0].strip()
        if _YT_RAW_ID_RE.match(head):
            return head
    return s


def _clean_media_title(raw_title: str) -> str:
    t = str(raw_title or "").strip()
    if not t:
        return ""
    t = re.split(r"\s+[—–-]\s+(?:Ep\.?|Episodio|Episode|S\d+E\d+|\d+x\d+)\b", t, maxsplit=1, flags=re.I)[0]
    t = re.sub(r"\s*\((?:SUB\s*ITA|DUB\s*ITA|ITA|ENG|HD|4K|1080p|720p|\d{4})\)\s*", " ", t, flags=re.I)
    t = re.sub(r"\b(?:SUB\s*ITA|DUB\s*ITA|Episodio\s*\d+|Episode\s*\d+|Ep\.?\s*\d+)\b", " ", t, flags=re.I)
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


def _parse_sponsorblock_segments(raw_segments: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw_segments, list):
        return out
    for idx, seg in enumerate(raw_segments):
        if not isinstance(seg, dict):
            continue
        action_type = str(seg.get("actionType") or "skip").lower()
        if action_type not in ("skip", "mute"):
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
    return out


def _fetch_sponsorblock(video_id: str) -> Tuple[Dict[str, Any], bool]:
    vid = _extract_youtube_id(video_id)
    if not vid:
        return {"ok": True, "provider": "sponsorblock", "segments": []}, True
    prefix = hashlib.sha256(vid.encode("utf-8")).hexdigest()[:4]
    cats = json.dumps(["sponsor", "selfpromo", "interaction", "intro", "outro", "preview", "music_offtopic"])
    q_cats = urllib.parse.quote(cats)
    hash_url = f"https://sponsor.ajay.app/api/skipSegments/{prefix}?categories={q_cats}"
    direct_url = f"https://sponsor.ajay.app/api/skipSegments?videoID={urllib.parse.quote(vid)}&categories={q_cats}"

    try:
        r = requests.get(hash_url, headers=_HTTP_HEADERS, timeout=6.0)
        if r.status_code == 200:
            rows = r.json()
            if isinstance(rows, list):
                match = next((row for row in rows if isinstance(row, dict) and str(row.get("videoID") or "") == vid), None)
                if match:
                    return {"ok": True, "provider": "sponsorblock", "segments": _parse_sponsorblock_segments(match.get("segments"))}, True
                return {"ok": True, "provider": "sponsorblock", "segments": []}, True
        elif r.status_code == 404:
            return {"ok": True, "provider": "sponsorblock", "segments": []}, True
    except Exception:
        pass

    try:
        r2 = requests.get(direct_url, headers=_HTTP_HEADERS, timeout=6.0)
        if r2.status_code == 200:
            return {"ok": True, "provider": "sponsorblock", "segments": _parse_sponsorblock_segments(r2.json())}, True
        if r2.status_code == 404:
            return {"ok": True, "provider": "sponsorblock", "segments": []}, True
    except Exception:
        pass

    return {"ok": True, "provider": "sponsorblock", "segments": []}, False


def _resolve_mal_id_anilist(title: str) -> int:
    clean = _clean_media_title(title)
    if not clean:
        return 0
    ck = clean.lower()
    cached = _cache_get(_MAL_CACHE, ck)
    if cached is not None and int(cached) > 0:
        return int(cached)
    gql = "query ($search: String) { Media(search: $search, type: ANIME) { idMal } }"
    try:
        r = requests.post(
            "https://graphql.anilist.co",
            json={"query": gql, "variables": {"search": clean}},
            headers=_HTTP_HEADERS,
            timeout=5.5,
        )
        if r.status_code == 200:
            data = r.json()
            mal_id = int(((data.get("data") or {}).get("Media") or {}).get("idMal") or 0)
            if mal_id > 0:
                _cache_set(_MAL_CACHE, ck, mal_id)
                return mal_id
    except Exception:
        pass
    # Fallback leggero su Jikan se AniList non risponde o non ha idMal
    try:
        jr = requests.get(
            f"https://api.jikan.moe/v4/anime?q={urllib.parse.quote(clean)}&limit=1",
            headers=_HTTP_HEADERS,
            timeout=5.5,
        )
        if jr.status_code == 200:
            jdata = (jr.json() or {}).get("data") or []
            if jdata and isinstance(jdata[0], dict):
                mal_id = int(jdata[0].get("mal_id") or 0)
                if mal_id > 0:
                    _cache_set(_MAL_CACHE, ck, mal_id)
                    return mal_id
    except Exception:
        pass
    return 0


def _fetch_aniskip(title: str, episode: int, duration: float = 0.0) -> Tuple[Dict[str, Any], bool]:
    if episode < 1:
        return {"ok": True, "provider": "aniskip", "segments": []}, True
    mal_id = _resolve_mal_id_anilist(title)
    if mal_id <= 0:
        return {"ok": True, "provider": "aniskip", "segments": []}, False

    lengths = [int(max(0, duration))]
    if lengths[0] > 0:
        lengths.append(0)

    type_map = {
        "op": ("intro", "Intro", "#22c55e"),
        "ed": ("outro", "Sigla finale", "#3b82f6"),
        "recap": ("recap", "Riepilogo", "#38bdf8"),
    }

    had_ok_response = False
    for ep_len in lengths:
        qs = f"types=op&types=ed&types=recap&episodeLength={ep_len}"
        url = f"https://api.aniskip.com/v2/skip-times/{mal_id}/{int(episode)}?{qs}"
        try:
            r = requests.get(url, headers=_HTTP_HEADERS, timeout=5.5)
            if r.status_code == 429:
                time.sleep(1.1)
                r = requests.get(url, headers=_HTTP_HEADERS, timeout=5.5)
            if r.status_code == 404:
                had_ok_response = True
                continue
            if r.status_code != 200:
                continue
            had_ok_response = True
            body = r.json()
            results = body.get("results") if isinstance(body, dict) else None
            if not isinstance(results, list) or not results:
                continue
            out: List[Dict[str, Any]] = []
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
            if out:
                out.sort(key=lambda s: s["start"])
                return {"ok": True, "provider": "aniskip", "mal_id": mal_id, "segments": out}, True
        except Exception:
            continue

    return {"ok": True, "provider": "aniskip", "mal_id": mal_id, "segments": []}, had_ok_response


def _resolve_imdb_id(title: str, is_tv: bool = True) -> str:
    clean = _clean_media_title(title)
    if not clean:
        return ""
    ck = f"{'tv' if is_tv else 'mv'}:{clean.lower()}"
    cached = _cache_get(_IMDB_CACHE, ck)
    if cached is not None:
        return str(cached)

    imdb_id = ""
    if is_tv:
        try:
            r = requests.get(
                f"https://api.tvmaze.com/singlesearch/shows?q={urllib.parse.quote(clean)}",
                headers=_HTTP_HEADERS,
                timeout=4.5,
            )
            if r.status_code == 200:
                js = r.json()
                cand = str(((js or {}).get("externals") or {}).get("imdb") or "").strip()
                if cand.startswith("tt"):
                    imdb_id = cand
        except Exception:
            pass

    if not imdb_id:
        try:
            q_slug = urllib.parse.quote(clean.lower())
            r = requests.get(
                f"https://v3.sg.media-imdb.com/suggestion/x/{q_slug}.json",
                headers=_HTTP_HEADERS,
                timeout=4.5,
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

    if imdb_id:
        _cache_set(_IMDB_CACHE, ck, imdb_id)
    return imdb_id


def _fetch_tv_movie_intro(title: str, season: Optional[int], episode: Optional[int]) -> Tuple[Dict[str, Any], bool]:
    is_tv = bool(season and episode and season >= 1 and episode >= 1)
    imdb_id = _resolve_imdb_id(title, is_tv=is_tv)
    if not imdb_id:
        return {"ok": True, "provider": "none", "segments": []}, False

    out: List[Dict[str, Any]] = []
    provider = "none"
    had_ok_response = False

    if is_tv:
        try:
            url = f"https://api.introdb.app/intro?imdb_id={urllib.parse.quote(imdb_id)}&season={int(season)}&episode={int(episode)}"
            r = requests.get(url, headers=_HTTP_HEADERS, timeout=5.0)
            if r.status_code in (200, 404):
                had_ok_response = True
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

    if not out:
        try:
            params = {"imdb_id": imdb_id}
            if is_tv:
                params["season"] = str(int(season))
                params["episode"] = str(int(episode))
            url = f"https://api.theintrodb.org/v1/media?{urllib.parse.urlencode(params)}"
            r = requests.get(url, headers=_HTTP_HEADERS, timeout=5.0)
            if r.status_code in (200, 404):
                had_ok_response = True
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
    return {"ok": True, "provider": provider, "imdb_id": imdb_id, "segments": out}, had_ok_response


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
    dur_bucket = int(round(max(0.0, float(duration or 0.0)) / 10.0) * 10)
    ck = f"{src}:{mid}:{clean_title.lower()}:{season or 0}:{episode or 0}:{dur_bucket}"
    cached = _cache_get(_SEG_CACHE, ck)
    if cached is not None and (src != "anime" or bool(cached.get("segments"))):
        return cached

    cacheable = True
    if src == "youtube":
        res, cacheable = _fetch_sponsorblock(mid)
    elif src == "anime":
        res, cacheable = _fetch_aniskip(clean_title or mid, int(episode or 1), duration=duration)
        # Non mettere in cache liste vuote per anime: evita che rate-limit o durata=0 blocchino episodi/riavvii
        if not res.get("segments"):
            cacheable = False
    elif src == "movies_tv":
        res, cacheable = _fetch_tv_movie_intro(clean_title or mid, season=season, episode=episode)
        if not res.get("segments"):
            cacheable = False
    else:
        res = {"ok": True, "provider": "none", "segments": []}

    if cacheable:
        _cache_set(_SEG_CACHE, ck, res)
    return res
