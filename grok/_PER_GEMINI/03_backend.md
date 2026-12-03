# 03_backend.md

## FILE: backend/__init__.py
```python
"""SCENA local backend package (Python 3.12 pinned)."""
```

## FILE: backend/anime_union.py
```python
"""Client AnimeUnion completo (https://animeunion.tv + https://api.animeunion.tv/api/v1)."""

from __future__ import annotations

import datetime as _dt
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo as _ZoneInfo
except Exception:
    _ZoneInfo = None  # type: ignore

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ANIMEUNION_WEB = "https://animeunion.tv"
ANIMEUNION_API = "https://api.animeunion.tv/api/v1"
ANILIST_GQL_URL = "https://graphql.anilist.co"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_STATUS_MAP: Dict[str, str] = {
    "FINISHED": "Completato",
    "COMPLETED": "Completato",
    "FINITO": "Completato",
    "COMPLETATO": "Completato",
    "RELEASING": "In corso",
    "ONGOING": "In corso",
    "AIRING": "In corso",
    "IN_CORSO": "In corso",
    "CURRENTLY_AIRING": "In corso",
    "NOT_YET_RELEASED": "In arrivo",
    "UPCOMING": "In arrivo",
    "ANNOUNCED": "In arrivo",
    "IN_ARRIVO": "In arrivo",
    "HIATUS": "In pausa",
    "CANCELLED": "Cancellato",
}

_FORMAT_MAP: Dict[str, str] = {
    "TV": "TV",
    "TV_SHORT": "TV Corto",
    "MOVIE": "Film",
    "FILM": "Film",
    "OVA": "OVA",
    "ONA": "ONA",
    "SPECIAL": "Speciale",
    "MUSIC": "Musica",
}

_SEASON_MAP: Dict[str, str] = {
    "WINTER": "Inverno",
    "SPRING": "Primavera",
    "SUMMER": "Estate",
    "FALL": "Autunno",
    "AUTUMN": "Autunno",
}

_DAYS_IT = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
_DAYS_SHORT_IT = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]
_MONTHS_SHORT_IT = [
    "", "gen", "feb", "mar", "apr", "mag", "giu",
    "lug", "ago", "set", "ott", "nov", "dic",
]


# Esatti 39 generi AnimeUnion (usati SOLO come fallback offline se l'API /genres /filters è irraggiungibile)
_DEFAULT_GENRES_IT: List[str] = [
    "Arti Marziali", "Avventura", "Azione", "Bambini", "Commedia", "Demoni", "Drammatico",
    "Ecchi", "Fantasy", "Gioco", "Harem", "Horror", "Isekai", "Josei", "Magia",
    "Mecha", "Militare", "Mistero", "Musica", "Parodia", "Poliziesco", "Psicologico",
    "Romantico", "Samurai", "Sci-Fi", "Scolastico", "Seinen", "Sentimentale", "Shoujo",
    "Shoujo Ai", "Shounen", "Shounen Ai", "Slice of Life", "Soprannaturale", "Spazio",
    "Sport", "Storico", "Superpoteri", "Vampiri",
]

_GENRE_IT_TO_EN: Dict[str, List[str]] = {
    "azione": ["Action", "action", "azione"],
    "avventura": ["Adventure", "adventure", "avventura"],
    "arti marziali": ["Martial Arts", "martial-arts", "martial arts", "arti-marziali"],
    "bambini": ["Kids", "kids", "bambini"],
    "commedia": ["Comedy", "comedy", "commedia"],
    "demoni": ["Demons", "Demon", "demons", "demoni"],
    "drammatico": ["Drama", "drama", "drammatico"],
    "ecchi": ["Ecchi", "ecchi"],
    "fantasy": ["Fantasy", "fantasy", "fantastico"],
    "gioco": ["Game", "Games", "game", "gioco"],
    "harem": ["Harem", "harem"],
    "horror": ["Horror", "horror"],
    "isekai": ["Isekai", "isekai"],
    "josei": ["Josei", "josei"],
    "magia": ["Magic", "magic", "magia"],
    "mecha": ["Mecha", "mecha"],
    "militare": ["Military", "military", "militare"],
    "mistero": ["Mystery", "mystery", "mistero"],
    "musica": ["Music", "music", "musica"],
    "parodia": ["Parody", "parody", "parodia"],
    "poliziesco": ["Police", "Detective", "police", "poliziesco"],
    "psicologico": ["Psychological", "psychological", "psicologico"],
    "romantico": ["Romance", "romance", "romantico", "sentimentale"],
    "sentimentale": ["Romance", "romance", "sentimentale", "romantico"],
    "samurai": ["Samurai", "samurai"],
    "sci-fi": ["Sci-Fi", "sci-fi", "scifi", "fantascienza"],
    "fantascienza": ["Sci-Fi", "sci-fi", "fantascienza"],
    "scolastico": ["School", "school", "scolastico"],
    "seinen": ["Seinen", "seinen"],
    "shoujo": ["Shoujo", "shoujo"],
    "shoujo ai": ["Shoujo Ai", "Girls Love", "shoujo-ai"],
    "shounen": ["Shounen", "shounen"],
    "shounen ai": ["Shounen Ai", "Boys Love", "shounen-ai"],
    "slice of life": ["Slice of Life", "slice-of-life", "slice of life"],
    "soprannaturale": ["Supernatural", "supernatural", "soprannaturale"],
    "spazio": ["Space", "space", "spazio"],
    "sport": ["Sports", "Sport", "sports", "sport"],
    "storico": ["Historical", "historical", "storico"],
    "superpoteri": ["Super Power", "Superpower", "super-power", "superpoteri"],
    "thriller": ["Thriller", "Suspense", "thriller"],
    "vampiri": ["Vampire", "Vampires", "vampire", "vampiri"],
}

class AnimeUnionError(RuntimeError):
    pass


class AnimeUnionClient:
    """Gestisce home, archivio filtrato, calendario, dettagli, correlati (prequel/sequel), episodi e stream."""

    def __init__(self) -> None:
        self.session = requests.Session()
        retry_cfg = Retry(
            total=3,
            connect=3,
            read=2,
            backoff_factor=0.15,
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset(["GET", "HEAD"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=retry_cfg)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Referer": f"{ANIMEUNION_WEB}/",
            "Origin": ANIMEUNION_WEB,
        })
        self._calendar_cache: Dict[int, Tuple[float, Dict[str, Any]]] = {}
        self._filters_cache: Optional[Tuple[float, Dict[str, Any]]] = None
        self._discovered_cal_paths: Optional[List[str]] = None
        self._discovered_pop_paths: Optional[List[str]] = None
        self._discovered_filter_paths: Optional[List[str]] = None
        self._genre_meta_by_key: Dict[str, List[str]] = {}
        self._studio_meta_by_key: Dict[str, List[str]] = {}

    def _get_json(self, url: str, timeout: float = 10.0) -> Any:
        try:
            r = self.session.get(url, timeout=timeout)
        except requests.RequestException as exc:
            raise AnimeUnionError(f"AnimeUnion non raggiungibile: {exc}") from exc
        if r.status_code != 200:
            raise AnimeUnionError(f"Errore AnimeUnion HTTP {r.status_code} su {url}")
        try:
            return r.json()
        except Exception as exc:
            raise AnimeUnionError(f"Risposta JSON non valida da AnimeUnion: {exc}") from exc

    def _get_json_soft(self, url: str, timeout: float = 8.0) -> Any:
        try:
            return self._get_json(url, timeout=timeout)
        except Exception:
            return None

    @staticmethod
    def _normalize_status(raw_status: Any) -> str:
        s = str(raw_status or "").strip()
        if not s:
            return ""
        key = re.sub(r"[^A-Za-z]+", "_", s).strip("_").upper()
        return _STATUS_MAP.get(key, s)

    @staticmethod
    def _normalize_format(raw_fmt: Any) -> str:
        s = str(raw_fmt or "").strip()
        if not s:
            return ""
        key = re.sub(r"[^A-Za-z]+", "_", s).strip("_").upper()
        return _FORMAT_MAP.get(key, s)

    @staticmethod
    def _normalize_season(raw_season: Any) -> str:
        s = str(raw_season or "").strip()
        if not s:
            return ""
        key = s.upper()
        return _SEASON_MAP.get(key, s)

    @classmethod
    def _name(cls, x: Any) -> str:
        if isinstance(x, str):
            return x.strip()
        if isinstance(x, dict):
            # Supporta anche tabelle join Prisma tipo { genre: { name, nameIta, slug } }
            for nested_k in ("genre", "tag", "studio", "category"):
                if isinstance(x.get(nested_k), dict):
                    sub = cls._name(x[nested_k])
                    if sub:
                        return sub
            for k in ("nameIta", "name", "titleIta", "title", "label", "slug"):
                if x.get(k):
                    return str(x[k]).strip()
        return ""

    @classmethod
    def _names(cls, v: Any) -> List[str]:
        if isinstance(v, (str, dict)):
            v = [v]
        return [n for n in (cls._name(i) for i in (v or [])) if n]

    def _genre_query_candidates(self, g_label: str) -> List[str]:
        """Restituisce i valori candidati da inviare a AnimeUnion per un genere (slug/nome API, inglese AniList, italiano)."""
        raw = str(g_label or "").strip()
        if not raw:
            return []
        low = raw.lower()
        cands: List[str] = []
        if low in self._genre_meta_by_key:
            cands.extend(self._genre_meta_by_key[low])
        if low in _GENRE_IT_TO_EN:
            cands.extend(_GENRE_IT_TO_EN[low])
        cands.append(raw)
        cands.append(low)
        cands.append(re.sub(r"\s+", "-", low))
        return list(dict.fromkeys([c for c in cands if c]))

    def _genre_match_tokens(self, g_label: str) -> set[str]:
        return {c.lower() for c in self._genre_query_candidates(g_label)}

    @classmethod
    def _serialize_anime(cls, raw: Dict[str, Any]) -> Dict[str, Any]:
        raw_status = str(raw.get("status") or raw.get("airingStatus") or "").strip()
        status_label = cls._normalize_status(raw_status)
        score_raw = raw.get("score") or raw.get("rating") or raw.get("averageScore") or raw.get("malScore")
        if isinstance(score_raw, (int, float)) and score_raw > 10:
            score_raw = round(score_raw / 10.0, 1)
        ep_count = int(raw.get("episodeCount") or raw.get("totalEpisodes") or raw.get("episodesCount") or 0)
        langs = raw.get("languages") or raw.get("animeLanguages") or []
        if isinstance(langs, str):
            langs = [langs]
        return {
            "source": "anime",
            "id": str(raw.get("id") or ""),
            "slug": str(raw.get("slug") or ""),
            "title": str(raw.get("titleIta") or raw.get("title") or ""),
            "title_orig": str(raw.get("title") or ""),
            "synopsis": str(raw.get("synopsis") or raw.get("description") or ""),
            "cover_url": str(raw.get("coverImage") or raw.get("posterImage") or raw.get("bannerImage") or ""),
            "episode_count": ep_count,
            "status": status_label,
            "status_raw": raw_status,
            "format": cls._normalize_format(raw.get("format") or raw.get("type")),
            "season": cls._normalize_season(raw.get("season")),
            "score": score_raw,
            "duration": raw.get("duration") or raw.get("episodeDuration"),
            "genres": cls._names(raw.get("genres") or raw.get("animeGenres") or raw.get("tags"))[:8],
            "studios": cls._names(raw.get("studios") or raw.get("animeStudios") or raw.get("studio"))[:6],
            "languages": list(langs),
            "year": raw.get("year") or raw.get("releaseYear") or raw.get("seasonYear"),
        }

    @staticmethod
    def _extract_rows(payload: Any) -> List[Dict[str, Any]]:
        if isinstance(payload, list):
            return [x for x in payload if isinstance(x, dict)]
        if isinstance(payload, dict):
            for k in ("items", "data", "results", "animes", "anime"):
                val = payload.get(k)
                if isinstance(val, list):
                    return [x for x in val if isinstance(x, dict)]
        return []

    @staticmethod
    def _extract_facet_count(entry: Dict[str, Any]) -> int:
        for k in ("count", "animeCount", "animesCount", "total", "totalAnime"):
            v = entry.get(k)
            if isinstance(v, (int, float)):
                return int(v)
        cnt_obj = entry.get("_count")
        if isinstance(cnt_obj, dict):
            for k in ("animes", "anime", "animeGenres", "animeStudios", "entries", "items", "total"):
                v = cnt_obj.get(k)
                if isinstance(v, (int, float)):
                    return int(v)
            for v in cnt_obj.values():
                if isinstance(v, (int, float)):
                    return int(v)
        return 0

    def _serialize_facet(self, entry: Any, inner_key: str) -> Optional[Dict[str, Any]]:
        if isinstance(entry, str):
            s = entry.strip()
            if not s:
                return None
            return {"id": s, "slug": re.sub(r"\s+", "-", s.lower()), "name": s, "label": s, "count": 0}
        if not isinstance(entry, dict):
            return None
        inner = entry.get(inner_key) if isinstance(entry.get(inner_key), dict) else entry
        label = str(inner.get("nameIta") or inner.get("name") or inner.get("label") or inner.get("title") or "").strip()
        if not label:
            return None
        slug = str(inner.get("slug") or "").strip()
        raw_name = str(inner.get("name") or label).strip()
        fid = str(inner.get("id") or slug or raw_name).strip()
        cnt = self._extract_facet_count(entry) or self._extract_facet_count(inner)
        return {
            "id": fid,
            "slug": slug or re.sub(r"\s+", "-", raw_name.lower()),
            "name": raw_name,
            "label": label,
            "count": max(0, int(cnt)),
        }

    def get_filters(self, force: bool = False) -> Dict[str, Any]:
        """Recupera live da AnimeUnion i filtri esatti dell'archivio (39 generi con conteggio, studi con conteggio, anni, tipi)."""
        now_m = time.monotonic()
        if not force and self._filters_cache is not None and (now_m - self._filters_cache[0]) < 180.0:
            return self._filters_cache[1]

        _, _, disc_filters = self._discover_web_api_paths_all()
        genres_list: List[Dict[str, Any]] = []
        studios_list: List[Dict[str, Any]] = []
        years_list: List[int] = []
        types_list: List[str] = []
        total_anime = 0

        # 1) Prova endpoint aggregati /anime/filters, /filters, /anime/meta, ecc.
        agg_candidates = list(dict.fromkeys([
            *[f"{ANIMEUNION_API}{p if p.startswith('/') else '/' + p}" for p in disc_filters],
            f"{ANIMEUNION_API}/anime/filters",
            f"{ANIMEUNION_API}/filters",
            f"{ANIMEUNION_API}/catalog/filters",
            f"{ANIMEUNION_API}/anime/meta",
        ]))
        for ep in agg_candidates:
            raw = self._get_json_soft(ep, timeout=5.0)
            if not isinstance(raw, dict):
                continue
            root = raw.get("data") if isinstance(raw.get("data"), dict) else raw
            if not isinstance(root, dict):
                continue
            if not genres_list and isinstance(root.get("genres"), list):
                parsed_g = [x for x in (self._serialize_facet(it, "genre") for it in root["genres"]) if x]
                if parsed_g:
                    genres_list = parsed_g
            if not studios_list and isinstance(root.get("studios"), list):
                parsed_s = [x for x in (self._serialize_facet(it, "studio") for it in root["studios"]) if x]
                if parsed_s:
                    studios_list = parsed_s
            if not years_list and isinstance(root.get("years"), list):
                years_list = sorted({int(y) for y in root["years"] if str(y).isdigit()}, reverse=True)
            if not types_list:
                for tk in ("types", "formats"):
                    if isinstance(root.get(tk), list):
                        types_list = [str(t.get("value") or t.get("name") or t) if isinstance(t, dict) else str(t) for t in root[tk] if t]
                        break
            if not total_anime:
                total_anime = int(root.get("total") or root.get("totalAnime") or root.get("count") or 0)
            if genres_list and studios_list:
                break

        # 2) Endpoint dedicati generi e studi in parallelo se ancora mancanti
        def _fetch_genres_direct() -> List[Dict[str, Any]]:
            for ep in (f"{ANIMEUNION_API}/genres", f"{ANIMEUNION_API}/anime/genres", f"{ANIMEUNION_API}/catalog/genres"):
                raw = self._get_json_soft(ep, timeout=5.5)
                rows = raw if isinstance(raw, list) else (
                    next((raw[k] for k in ("genres", "items", "data", "results") if isinstance(raw, dict) and isinstance(raw.get(k), list)), [])
                )
                parsed = [x for x in (self._serialize_facet(it, "genre") for it in rows) if x]
                if parsed:
                    return parsed
            return []

        def _fetch_studios_direct() -> List[Dict[str, Any]]:
            for ep in (
                f"{ANIMEUNION_API}/studios?limit=1000",
                f"{ANIMEUNION_API}/studios",
                f"{ANIMEUNION_API}/anime/studios?limit=1000",
                f"{ANIMEUNION_API}/anime/studios",
                f"{ANIMEUNION_API}/catalog/studios",
            ):
                raw = self._get_json_soft(ep, timeout=6.0)
                rows = raw if isinstance(raw, list) else (
                    next((raw[k] for k in ("studios", "items", "data", "results") if isinstance(raw, dict) and isinstance(raw.get(k), list)), [])
                )
                parsed = [x for x in (self._serialize_facet(it, "studio") for it in rows) if x]
                if parsed:
                    return parsed
            return []

        with ThreadPoolExecutor(max_workers=2) as pool:
            fg = pool.submit(_fetch_genres_direct) if not genres_list else None
            fs = pool.submit(_fetch_studios_direct) if not studios_list else None
            if fg is not None:
                genres_list = fg.result()
            if fs is not None:
                studios_list = fs.result()

        # Usa SOLO i generi esatti del sito se disponibili (nessun genere extra inventato!); fallback offline solo se API vuota
        if not genres_list:
            genres_list = [
                {"id": g, "slug": re.sub(r"\s+", "-", g.lower()), "name": g, "label": g, "count": 0}
                for g in _DEFAULT_GENRES_IT
            ]

        # Aggiorna mappe lookup reali per query server-side esatte su get_archive()
        for g in genres_list:
            vals = list(dict.fromkeys([v for v in (g["slug"], g["name"], g["label"], g["id"]) if v]))
            for k in (g["label"].lower(), g["name"].lower(), g["slug"].lower(), g["id"].lower()):
                if k:
                    self._genre_meta_by_key[k] = vals
        for s in studios_list:
            vals = list(dict.fromkeys([v for v in (s["slug"], s["name"], s["label"], s["id"]) if v]))
            for k in (s["label"].lower(), s["name"].lower(), s["slug"].lower(), s["id"].lower()):
                if k:
                    self._studio_meta_by_key[k] = vals

        genres_list.sort(key=lambda x: x["label"].lower())
        studios_list.sort(key=lambda x: (-int(x.get("count") or 0), x["label"].lower()))

        if not years_list:
            cur_y = _dt.datetime.now().year
            years_list = list(range(cur_y, 1969, -1))

        res = {
            "ok": True,
            "total_anime": total_anime,
            "genres": genres_list,
            "studios": studios_list,
            "years": years_list,
            "types": types_list or ["TV", "MOVIE", "OVA", "ONA", "SPECIAL", "TV_SHORT", "MUSIC"],
        }
        self._filters_cache = (now_m, res)
        return res

    def get_genres(self) -> Dict[str, Any]:
        """Compatibilità: restituisce i nomi dei generi live da get_filters()."""
        f = self.get_filters()
        return {"ok": True, "genres": [g["label"] for g in f.get("genres") or []]}

    @staticmethod
    def _extract_has_more(payload: Any, raw_count: int, page: int, limit: int) -> tuple[bool, int]:
        total = 0
        if isinstance(payload, dict):
            meta = payload.get("pagination") or payload.get("meta") or payload
            if isinstance(meta, dict):
                if isinstance(meta.get("hasNextPage"), bool):
                    return meta["hasNextPage"], int(meta.get("total") or meta.get("totalItems") or 0)
                if isinstance(meta.get("hasMore"), bool):
                    return meta["hasMore"], int(meta.get("total") or meta.get("totalItems") or 0)
                total = int(meta.get("total") or meta.get("totalItems") or meta.get("count") or 0)
                total_pages = int(meta.get("totalPages") or meta.get("lastPage") or meta.get("pages") or 0)
                if total_pages > 0:
                    return page < total_pages, total
                if total > 0:
                    return (page * limit) < total, total
        return raw_count >= max(8, limit // 2), total

    def get_home(self, page: int = 1) -> Dict[str, Any]:
        p = max(1, int(page))
        latest = self._get_json(f"{ANIMEUNION_API}/home/latest-episodes?page={p}")
        recent = self._get_json(f"{ANIMEUNION_API}/home/recently-added?page={p}")

        latest_raw_rows = self._extract_rows(latest)
        latest_items = []
        for it in latest_raw_rows:
            an = it.get("anime") or {}
            latest_items.append({
                "source": "anime",
                "episode_id": str(it.get("id") or ""),
                "episode_number": int(it.get("number") or 0),
                "language": str(it.get("latestLanguage") or "SUB_ITA"),
                "languages": list(it.get("episodeLanguages") or []),
                "created_at": str(it.get("createdAt") or ""),
                "anime": self._serialize_anime(an),
            })

        recent_raw_rows = self._extract_rows(recent)
        recent_items = [self._serialize_anime(x) for x in recent_raw_rows]

        latest_has_more, _ = self._extract_has_more(latest, len(latest_raw_rows), p, 18)
        recent_has_more, _ = self._extract_has_more(recent, len(recent_raw_rows), p, 18)

        # Sezioni extra stile AnimeUnion: Più visti oggi + In corso (caricate alla pagina 1)
        popular_items: List[Dict[str, Any]] = []
        ongoing_items: List[Dict[str, Any]] = []
        if p == 1:
            def _looks_like_ancient_db_order(items_list: List[Dict[str, Any]]) -> bool:
                """Rileva se l'API ha ignorato il sort e restituito anime anni '70/'80 in ordine di inserimento DB."""
                yrs = []
                for it in items_list[:12]:
                    try:
                        y = int(it.get("year") or 0)
                        if y > 1950:
                            yrs.append(y)
                    except Exception:
                        pass
                if len(yrs) >= 4:
                    yrs.sort()
                    median_y = yrs[len(yrs) // 2]
                    return median_y < 2008
                return False

            def _extract_anime_list(raw_obj: Any) -> List[Dict[str, Any]]:
                out_p: List[Dict[str, Any]] = []
                for x in self._extract_rows(raw_obj):
                    an_x = x.get("anime") if isinstance(x.get("anime"), dict) else x
                    if isinstance(an_x, dict) and (an_x.get("slug") or an_x.get("title")):
                        out_p.append(self._serialize_anime(an_x))
                return out_p

            def _fetch_ongoing_season() -> List[Dict[str, Any]]:
                raw_o = (
                    self._get_json_soft(f"{ANIMEUNION_API}/anime?status=RELEASING&limit=24", timeout=6.0)
                    or self._get_json_soft(f"{ANIMEUNION_API}/anime?status=ONGOING&limit=24", timeout=6.0)
                )
                return [self._serialize_anime(x) for x in self._extract_rows(raw_o)][:24]

            def _fetch_popular_today(ong_fallback: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
                # 1) Controlla eventuale endpoint aggregato /home
                home_agg = self._get_json_soft(f"{ANIMEUNION_API}/home", timeout=4.5)
                if isinstance(home_agg, dict):
                    for hk in ("mostViewedToday", "mostViewed", "topToday", "trending", "popular", "mostWatched", "dailyTop"):
                        sub = home_agg.get(hk)
                        if isinstance(sub, (list, dict)) and sub:
                            cand_list = _extract_anime_list(sub)
                            if cand_list and not _looks_like_ancient_db_order(cand_list):
                                return cand_list[:24]

                # 2) Endpoint scoperti dai bundle di animeunion.tv + path reali /home/...
                _, disc_pop = self._discover_web_api_paths()
                disc_urls = [
                    f"{ANIMEUNION_API}{ep if ep.startswith('/') else '/' + ep}"
                    for ep in disc_pop
                ]
                for ep_url in list(dict.fromkeys([
                    *disc_urls,
                    f"{ANIMEUNION_API}/home/most-viewed-today",
                    f"{ANIMEUNION_API}/home/most-viewed?period=today",
                    f"{ANIMEUNION_API}/home/most-viewed?period=day",
                    f"{ANIMEUNION_API}/home/most-watched",
                    f"{ANIMEUNION_API}/home/top-today",
                    f"{ANIMEUNION_API}/home/daily-top",
                    f"{ANIMEUNION_API}/home/trending",
                    f"{ANIMEUNION_API}/home/hot",
                    f"{ANIMEUNION_API}/home/popular",
                    f"{ANIMEUNION_API}/home/most-viewed",
                    f"{ANIMEUNION_API}/anime/trending",
                    f"{ANIMEUNION_API}/anime/popular",
                ])):
                    raw_p = self._get_json_soft(ep_url, timeout=4.5)
                    if not raw_p:
                        continue
                    cand_list = _extract_anime_list(raw_p)
                    if cand_list and not _looks_like_ancient_db_order(cand_list):
                        return cand_list[:24]

                # 3) Fallback intelligente (MAI anni '80!): combina ultimi episodi usciti oggi + anime In corso,
                #    ordinati per popolarità/tendenza (AniList TRENDING_DESC + voto + anno recente)
                pool_by_slug: Dict[str, Dict[str, Any]] = {}
                for ep in latest_items:
                    an = ep.get("anime") or {}
                    sl = an.get("slug")
                    if sl and sl not in pool_by_slug:
                        pool_by_slug[sl] = an
                for an in ong_fallback:
                    sl = an.get("slug")
                    if sl and sl not in pool_by_slug:
                        pool_by_slug[sl] = an
                for an in recent_items:
                    sl = an.get("slug")
                    if sl and sl not in pool_by_slug:
                        pool_by_slug[sl] = an

                # Chiedi ad AniList i top 50 TRENDING oggi per ordinare esattamente gli anime più seguiti oggi!
                trending_rank: Dict[str, int] = {}
                try:
                    rq = requests.post(
                        ANILIST_GQL_URL,
                        json={
                            "query": """
                            query {
                              Page(page: 1, perPage: 50) {
                                media(type: ANIME, sort: TRENDING_DESC) {
                                  title { romaji english }
                                }
                              }
                            }
                            """,
                        },
                        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
                        timeout=5.0,
                    )
                    if rq.status_code == 200 and rq.content:
                        m_list = (((rq.json() or {}).get("data") or {}).get("Page") or {}).get("media") or []
                        for idx_t, m_obj in enumerate(m_list):
                            t_obj = (m_obj or {}).get("title") or {}
                            for nm in (t_obj.get("romaji"), t_obj.get("english")):
                                nk = self._norm_title_key(nm)
                                if nk and nk not in trending_rank:
                                    trending_rank[nk] = idx_t
                except Exception:
                    pass

                ranked = list(pool_by_slug.values())
                def _pop_sort_key(an: Dict[str, Any]) -> Tuple[int, float, int]:
                    k1 = self._norm_title_key(an.get("title_orig"))
                    k2 = self._norm_title_key(an.get("title"))
                    t_idx = trending_rank.get(k1, trending_rank.get(k2, 999))
                    sc = float(an.get("score") or 0)
                    yr = int(an.get("year") or 0)
                    return (t_idx, -sc, -yr)

                ranked.sort(key=_pop_sort_key)
                return ranked[:24]

            ongoing_items = _fetch_ongoing_season()
            popular_items = _fetch_popular_today(ongoing_items)

        return {
            "ok": True,
            "page": p,
            "latest_has_more": latest_has_more,
            "recent_has_more": recent_has_more,
            "latest_episodes": latest_items,
            "recently_added": recent_items,
            "popular": popular_items,
            "ongoing": ongoing_items,
        }

    def get_archive(
        self,
        query: str = "",
        status: str = "",
        genre: str = "",
        studio: str = "",
        letter: str = "",
        fmt: str = "",
        season: str = "",
        year: str = "",
        lang: str = "",
        sort: str = "",
        page: int = 1,
        limit: int = 30,
    ) -> Dict[str, Any]:
        p = max(1, int(page))
        lim = max(12, min(60, int(limit)))
        q_clean = query.strip()
        st_clean = status.strip()
        fmt_clean = fmt.strip()
        sea_clean = season.strip().upper()
        yr_clean = year.strip()
        lang_clean = lang.strip()
        sort_clean = sort.strip()
        letter_clean = letter.strip().upper()
        studio_clean = studio.strip()
        genre_list = [g.strip() for g in str(genre or "").split(",") if g.strip()]

        # Assicura che i metadati live di generi & studi API siano caricati
        if (genre_list and not self._genre_meta_by_key) or (studio_clean and not self._studio_meta_by_key):
            try:
                self.get_filters()
            except Exception:
                pass

        # Mappa eventuali alias status accettati da AnimeUnion (evita HTTP 500 su enum non riconosciuti)
        status_alts: Dict[str, List[str]] = {
            "RELEASING": ["RELEASING", "ONGOING", "AIRING"],
            "ONGOING": ["ONGOING", "RELEASING"],
            "FINISHED": ["FINISHED", "COMPLETED"],
            "NOT_YET_RELEASED": ["NOT_YET_RELEASED", "UPCOMING"],
            "HIATUS": ["HIATUS"],
        }
        primary_genre_cands = self._genre_query_candidates(genre_list[0])[:4] if genre_list else [""]
        all_genres_slugs = ",".join(
            (self._genre_query_candidates(g)[0] if self._genre_query_candidates(g) else g)
            for g in genre_list
        ) if len(genre_list) > 1 else ""
        studio_cands: List[str] = [""]
        if studio_clean:
            s_low = studio_clean.lower()
            studio_cands = list(dict.fromkeys([
                *(self._studio_meta_by_key.get(s_low) or []),
                studio_clean,
                re.sub(r"\s+", "-", s_low),
            ]))[:3]

        sort_map: Dict[str, str] = {
            "popularity": "popularity",
            "views": "views",
            "score": "score",
            "title": "title",
            "year_desc": "year",
            "recent": "",
        }
        api_sort_val = sort_map.get(sort_clean.lower(), "")

        def _build_params(
            pg_num: int,
            *,
            include_sort: bool = True,
            include_extra: bool = True,
            status_val: str = "",
            genre_val: str = "",
            studio_val: str = "",
            use_type_key: bool = False,
            letter_key: str = "letter",
            use_multi_genres: bool = False,
        ) -> Dict[str, Any]:
            pr: Dict[str, Any] = {"page": pg_num, "limit": lim}
            if q_clean:
                pr["q"] = q_clean
            if status_val:
                pr["status"] = status_val
            if include_extra:
                if use_multi_genres and all_genres_slugs:
                    pr["genres"] = all_genres_slugs
                elif genre_val:
                    pr["genre"] = genre_val
                if studio_val:
                    pr["studio"] = studio_val
                if letter_clean:
                    pr[letter_key] = letter_clean
                if fmt_clean:
                    pr["type" if use_type_key else "format"] = fmt_clean
                if sea_clean:
                    pr["season"] = sea_clean
                if yr_clean:
                    pr["year"] = yr_clean
                if lang_clean:
                    pr["language"] = lang_clean
            if include_sort and api_sort_val:
                pr["sort"] = api_sort_val
            return pr

        def _try_fetch_params(pr: Dict[str, Any]) -> Optional[Any]:
            url = f"{ANIMEUNION_API}/anime?{urllib.parse.urlencode(pr)}"
            try:
                r = self.session.get(url, timeout=10.0)
            except requests.RequestException as exc:
                raise AnimeUnionError(f"AnimeUnion non raggiungibile: {exc}") from exc
            if r.status_code == 200:
                try:
                    return r.json()
                except Exception:
                    return None
            if r.status_code in (400, 404, 422, 500, 502):
                return None
            raise AnimeUnionError(f"Errore AnimeUnion HTTP {r.status_code} su {url}")

        # Tentativi progressivi resilienti: prova varianti reali di genere, studio, iniziale, formato e sort
        st_candidates = status_alts.get(st_clean.upper(), [st_clean]) if st_clean else [""]
        # (params, is_client_fb, server_has_genre, server_has_studio, server_has_letter)
        attempt_plans: List[Tuple[Dict[str, Any], bool, bool, bool, bool]] = []

        # 1) Full params (prima multi-genere se >1, poi singolo genere + varianti studio/status)
        if len(genre_list) > 1:
            attempt_plans.append((
                _build_params(
                    p, include_sort=True, include_extra=True, status_val=st_candidates[0],
                    studio_val=studio_cands[0], use_multi_genres=True,
                ),
                False, True, bool(studio_cands[0]), bool(letter_clean),
            ))
        for gv in primary_genre_cands:
            for stv in studio_cands:
                for sv in st_candidates:
                    attempt_plans.append((
                        _build_params(p, include_sort=True, include_extra=True, status_val=sv, genre_val=gv, studio_val=stv),
                        False, bool(gv), bool(stv), bool(letter_clean),
                    ))
                    if fmt_clean:
                        attempt_plans.append((
                            _build_params(p, include_sort=True, include_extra=True, status_val=sv, genre_val=gv, studio_val=stv, use_type_key=True),
                            False, bool(gv), bool(stv), bool(letter_clean),
                        ))
        # 2) Senza sort (se sort causa 500)
        if api_sort_val:
            for gv in primary_genre_cands:
                for stv in studio_cands:
                    for sv in st_candidates:
                        attempt_plans.append((
                            _build_params(p, include_sort=False, include_extra=True, status_val=sv, genre_val=gv, studio_val=stv),
                            False, bool(gv), bool(stv), bool(letter_clean),
                        ))
        # 3) Varianti chiave iniziale (`startsWith` / `initial`) se `letter` non è supportato
        if letter_clean:
            for lk in ("startsWith", "initial"):
                attempt_plans.append((
                    _build_params(p, include_sort=False, include_extra=True, status_val=st_candidates[0], genre_val=primary_genre_cands[0], studio_val=studio_cands[0], letter_key=lk),
                    False, bool(primary_genre_cands[0]), bool(studio_cands[0]), True,
                ))
        # 4) Solo filtri core (q + status + genre/studio) se format/season/year/letter causa 500
        if genre_list or studio_clean:
            for gv in primary_genre_cands:
                for stv in studio_cands:
                    pr_core: Dict[str, Any] = {"page": p, "limit": lim}
                    if q_clean:
                        pr_core["q"] = q_clean
                    if st_candidates[0]:
                        pr_core["status"] = st_candidates[0]
                    if gv:
                        pr_core["genre"] = gv
                    if stv:
                        pr_core["studio"] = stv
                    attempt_plans.append((pr_core, True, bool(gv), bool(stv), False))
        # 5) Solo q + status (filtri extra client-side)
        for sv in st_candidates:
            attempt_plans.append((_build_params(p, include_sort=False, include_extra=False, status_val=sv), True, False, False, False))
        # 6) Solo page + limit (+ q se presente)
        if st_clean:
            attempt_plans.append((_build_params(p, include_sort=False, include_extra=False, status_val=""), True, False, False, False))

        def _anime_matches_letter(an: Dict[str, Any], want_ch: str) -> bool:
            t1 = str(an.get("title") or "").strip()
            t2 = str(an.get("title_orig") or "").strip()
            for t in (t1, t2):
                if not t:
                    continue
                first = t[0].upper()
                if want_ch == "#":
                    if not first.isalpha():
                        return True
                elif first == want_ch:
                    return True
            return False

        data: Any = None
        used_client_fallback = False
        server_filtered_genre = False
        server_filtered_studio = False
        server_filtered_letter = False
        used_params: Dict[str, Any] = {}
        empty_valid_data: Any = None
        ignored_letter_fallback: Optional[Tuple[Any, bool, bool, bool, Dict[str, Any]]] = None
        seen_qs: set[str] = set()
        for pr, is_fb, has_g, has_s, has_l in attempt_plans:
            qs_key = urllib.parse.urlencode(sorted(pr.items()))
            if qs_key in seen_qs:
                continue
            seen_qs.add(qs_key)
            res = _try_fetch_params(pr)
            if res is None:
                continue
            r_rows = self._extract_rows(res)
            if r_rows:
                # Verifica che il parametro iniziale (`letter` / `startsWith` / `initial`) sia davvero stato rispettato dal server
                if letter_clean and has_l:
                    sample_ser = [self._serialize_anime(x) for x in r_rows[:10]]
                    matched_cnt = sum(1 for x in sample_ser if _anime_matches_letter(x, letter_clean))
                    if matched_cnt < max(1, len(sample_ser) // 2):
                        if ignored_letter_fallback is None:
                            ignored_letter_fallback = (res, is_fb, has_g, has_s, pr)
                        continue
                data = res
                used_client_fallback = is_fb
                server_filtered_genre = has_g
                server_filtered_studio = has_s
                server_filtered_letter = has_l
                used_params = pr
                break
            if empty_valid_data is None:
                empty_valid_data = res
                used_params = pr

        if data is None and ignored_letter_fallback is not None:
            data, used_client_fallback, server_filtered_genre, server_filtered_studio, used_params = ignored_letter_fallback
            server_filtered_letter = False

        if data is None and empty_valid_data is not None:
            data = empty_valid_data

        if data is None:
            raise AnimeUnionError("Impossibile caricare il catalogo filtrato da AnimeUnion.")

        raw_rows = self._extract_rows(data)
        has_more, total = self._extract_has_more(data, len(raw_rows), p, lim)
        rows = [self._serialize_anime(x) for x in raw_rows]

        def _anime_matches_genre(an_genres: List[str], wanted_label: str) -> bool:
            want_toks = self._genre_match_tokens(wanted_label)
            for rg in an_genres:
                rg_l = rg.lower().strip()
                if rg_l in want_toks:
                    return True
                if any(wt in rg_l or rg_l in wt for wt in want_toks if len(wt) >= 3):
                    return True
            return False

        def _anime_matches_studio(an_studios: List[str], wanted_studio: str) -> bool:
            wl = wanted_studio.lower().strip()
            wtoks = {wl, *(v.lower() for v in (self._studio_meta_by_key.get(wl) or []))}
            for st_n in an_studios:
                sl = st_n.lower().strip()
                if sl in wtoks or wl in sl or sl in wl:
                    return True
            return False

        def _apply_client_filters(items: List[Dict[str, Any]], strict: bool) -> List[Dict[str, Any]]:
            out = list(items)
            if st_clean:
                want_st = self._normalize_status(st_clean).lower()
                f_st = [r for r in out if r["status"].lower() == want_st or st_clean.lower() in r["status_raw"].lower()]
                if f_st or strict:
                    out = f_st
            if fmt_clean:
                want_fmt = self._normalize_format(fmt_clean).lower()
                f_fmt = [r for r in out if r["format"].lower() == want_fmt]
                if f_fmt or strict:
                    out = f_fmt
            if sea_clean:
                want_sea = self._normalize_season(sea_clean).lower()
                f_sea = [r for r in out if r["season"].lower() == want_sea]
                if f_sea or strict:
                    out = f_sea
            if yr_clean:
                f_yr = [r for r in out if str(r.get("year") or "") == yr_clean]
                if f_yr or strict:
                    out = f_yr
            if letter_clean:
                f_l = [r for r in out if _anime_matches_letter(r, letter_clean)]
                if f_l or not server_filtered_letter or strict:
                    out = f_l
            if studio_clean:
                has_studio_data = any(bool(r.get("studios")) for r in out)
                if has_studio_data:
                    f_s = [r for r in out if _anime_matches_studio(r.get("studios") or [], studio_clean)]
                    if f_s or (strict and not server_filtered_studio):
                        out = f_s
            if genre_list:
                has_genre_data = any(bool(r.get("genres")) for r in out)
                if has_genre_data:
                    to_check = genre_list[1:] if server_filtered_genre and len(genre_list) > 1 else genre_list
                    f_g = [
                        r for r in out
                        if all(_anime_matches_genre(r.get("genres") or [], wg) for wg in to_check)
                    ]
                    if f_g or (strict and not server_filtered_genre):
                        out = f_g
            if lang_clean:
                want_l = lang_clean.upper()
                f_lang = [
                    r for r in out
                    if any(want_l in str(x).upper() or (want_l == "DUB_ITA" and str(x).upper() == "ITA") for x in r["languages"])
                ]
                if f_lang or strict:
                    out = f_lang
            return out

        need_client_scan = (
            used_client_fallback
            or len(genre_list) > 1
            or (bool(letter_clean) and not server_filtered_letter)
            or (bool(studio_clean) and not server_filtered_studio)
        )
        filtered = _apply_client_filters(rows, strict=need_client_scan)

        # Se il filtraggio client-side ha ridotto troppo i risultati e ci sono altre pagine, carica fino a 3 pagine extra
        if need_client_scan and len(filtered) < 12 and has_more:
            seen_sl = {r["slug"] for r in filtered if r.get("slug")}
            for extra_pg in (p + 1, p + 2, p + 3):
                pr_extra = dict(used_params)
                pr_extra["page"] = extra_pg
                ex_data = _try_fetch_params(pr_extra)
                if not ex_data:
                    break
                ex_raw = self._extract_rows(ex_data)
                if not ex_raw:
                    has_more = False
                    break
                ex_ser = [self._serialize_anime(x) for x in ex_raw]
                for item in _apply_client_filters(ex_ser, strict=True):
                    sl = item.get("slug") or item.get("id")
                    if sl and sl not in seen_sl:
                        seen_sl.add(sl)
                        filtered.append(item)
                has_more, _ = self._extract_has_more(ex_data, len(ex_raw), extra_pg, lim)
                if len(filtered) >= 24 or not has_more:
                    break

        rows = filtered

        # Ordinamento locale coerente se richiesto
        s_low = sort_clean.lower()
        if s_low == "score":
            rows.sort(key=lambda r: float(r.get("score") or 0), reverse=True)
        elif s_low == "title":
            rows.sort(key=lambda r: (r.get("title") or "").lower())
        elif s_low == "year_desc":
            rows.sort(key=lambda r: int(r.get("year") or 0), reverse=True)

        return {
            "ok": True,
            "page": p,
            "limit": lim,
            "total": 0 if need_client_scan else total,
            "has_more": has_more,
            "results": rows,
        }

    @staticmethod
    def _rome_tz() -> _dt.tzinfo:
        if _ZoneInfo is not None:
            try:
                return _ZoneInfo("Europe/Rome")
            except Exception:
                pass
        return _dt.timezone(_dt.timedelta(hours=1))

    @classmethod
    def _to_rome_dt(cls, value: Any) -> Optional[_dt.datetime]:
        if value is None or value == "":
            return None
        tz = cls._rome_tz()
        if isinstance(value, (int, float)):
            ts = float(value)
            if ts > 1e12:
                ts /= 1000.0
            if ts <= 0:
                return None
            return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).astimezone(tz)
        s = str(value).strip()
        if not s:
            return None
        if s.isdigit():
            return cls._to_rome_dt(int(s))
        try:
            dt = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_dt.timezone.utc)
            return dt.astimezone(tz)
        except Exception:
            return None

    @staticmethod
    def _norm_title_key(text: Any) -> str:
        s = str(text or "").lower().strip()
        if not s:
            return ""
        s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s)
        s = re.sub(r"\b(ita|sub|dub|tv|ova|ona|movie|film|uncensored|censored)\b", " ", s)
        s = re.sub(r"[^a-z0-9]+", " ", s).strip()
        return re.sub(r"\s+", " ", s)

    @classmethod
    def _title_tokens(cls, text: Any) -> set[str]:
        norm = cls._norm_title_key(text)
        return {w for w in norm.split() if len(w) >= 2}

    def _discover_web_api_paths(self) -> Tuple[List[str], List[str]]:
        c, p, _ = self._discover_web_api_paths_all()
        return c, p

    def _discover_web_api_paths_all(self) -> Tuple[List[str], List[str], List[str]]:
        """Scansiona gli script pubblici di animeunion.tv una sola volta per trovare gli endpoint reali di calendario, più visti e filtri."""
        if (
            self._discovered_cal_paths is not None
            and self._discovered_pop_paths is not None
            and self._discovered_filter_paths is not None
        ):
            return self._discovered_cal_paths, self._discovered_pop_paths, self._discovered_filter_paths

        cal_paths: List[str] = []
        pop_paths: List[str] = []
        flt_paths: List[str] = []
        try:
            html_pages: List[str] = []
            for page_url in (f"{ANIMEUNION_WEB}/calendario", f"{ANIMEUNION_WEB}/lista-anime", f"{ANIMEUNION_WEB}/anime", f"{ANIMEUNION_WEB}/"):
                try:
                    r = self.session.get(page_url, headers={"Accept": "text/html,*/*"}, timeout=5.0)
                    if r.status_code == 200 and r.text:
                        html_pages.append(r.text)
                except Exception:
                    continue

            script_urls: List[str] = []
            seen_s: set[str] = set()
            for h in html_pages:
                for m in re.finditer(r'src=["\']([^"\']+\.js(?:\?[^"\']*)?)["\']', h, re.I):
                    su = urllib.parse.urljoin(ANIMEUNION_WEB, m.group(1))
                    if ANIMEUNION_WEB in su and su not in seen_s:
                        seen_s.add(su)
                        script_urls.append(su)

            script_urls.sort(
                key=lambda u: 0 if any(k in u.lower() for k in ("calendar", "calendario", "lista", "anime", "filter", "page", "index", "app", "main")) else 1
            )

            texts_to_scan = list(html_pages)
            def _fetch_js(u: str) -> str:
                try:
                    rj = self.session.get(u, headers={"Accept": "*/*"}, timeout=4.0)
                    return rj.text if rj.status_code == 200 else ""
                except Exception:
                    return ""

            if script_urls:
                with ThreadPoolExecutor(max_workers=6) as pool:
                    for txt in pool.map(_fetch_js, script_urls[:16]):
                        if txt:
                            texts_to_scan.append(txt)

            path_rx = re.compile(r'["\'`](/[a-zA-Z0-9_\-/]*(?:home/[a-zA-Z0-9_\-]+|filter|genre|studio|calendar|calendario|schedule|simulcast|release|airing|weekly|most-viewed|most_viewed|most-watched|popular|trending|top-today|daily|views|hot)[a-zA-Z0-9_\-/]*)["\'`?]', re.I)
            for blob in texts_to_scan:
                for m in path_rx.finditer(blob):
                    p = m.group(1).strip()
                    if len(p) < 3 or len(p) > 80 or "." in p:
                        continue
                    if p.startswith("/api/v1/"):
                        p = p[len("/api/v1"):]
                    elif p.startswith("/api/"):
                        p = p[len("/api"):]
                    pl = p.lower()
                    if any(k in pl for k in ("calendar", "calendario", "schedule", "simulcast", "release", "airing", "weekly")):
                        if p not in cal_paths:
                            cal_paths.append(p)
                    if (
                        any(k in pl for k in ("most-viewed", "most_viewed", "most-watched", "popular", "trending", "top-today", "daily", "views", "hot"))
                        or (pl.startswith("/home/") and "latest-episodes" not in pl and "recently-added" not in pl and "calendar" not in pl)
                    ):
                        if p not in pop_paths:
                            pop_paths.append(p)
                    if any(k in pl for k in ("filter", "meta", "facet")):
                        if p not in flt_paths:
                            flt_paths.append(p)
        except Exception:
            pass

        self._discovered_cal_paths = cal_paths[:10]
        self._discovered_pop_paths = pop_paths[:10]
        self._discovered_filter_paths = flt_paths[:10]
        return self._discovered_cal_paths, self._discovered_pop_paths, self._discovered_filter_paths

    def _fetch_anilist_week_schedule(self, start_ts: int, end_ts: int) -> List[Dict[str, Any]]:
        """Recupera da AniList GraphQL (pubblico, senza auth) tutti gli episodi in uscita nella settimana richiesta."""
        query = """
        query ($page: Int, $start: Int, $end: Int) {
          Page(page: $page, perPage: 50) {
            pageInfo { hasNextPage }
            airingSchedules(airingAt_greater: $start, airingAt_lesser: $end, sort: TIME) {
              airingAt
              episode
              media {
                id
                idMal
                title { romaji english native }
                synonyms
              }
            }
          }
        }
        """
        out: List[Dict[str, Any]] = []
        for pg in range(1, 5):
            try:
                r = requests.post(
                    ANILIST_GQL_URL,
                    json={"query": query, "variables": {"page": pg, "start": int(start_ts), "end": int(end_ts)}},
                    headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT},
                    timeout=7.5,
                )
                if r.status_code != 200 or not r.content:
                    break
                page_obj = ((r.json() or {}).get("data") or {}).get("Page") or {}
                rows = page_obj.get("airingSchedules") or []
                for row in rows:
                    if isinstance(row, dict) and row.get("airingAt"):
                        out.append(row)
                if not ((page_obj.get("pageInfo") or {}).get("hasNextPage")):
                    break
            except Exception:
                break
        return out

    @classmethod
    def _extract_clock_hhmm(cls, *candidates: Any) -> str:
        """Restituisce SEMPRE un orario stimato pulito in formato HH:MM (ora italiana), MAI un countdown."""
        now_rome = _dt.datetime.now(cls._rome_tz())
        for raw in candidates:
            if raw is None or raw == "":
                continue
            # Numero: Unix timestamp (> 1e9) oppure secondi rimanenti (countdown timeUntilAiring)
            if isinstance(raw, (int, float)):
                val = float(raw)
                if val > 1_000_000_000:
                    dt_v = cls._to_rome_dt(val)
                    if dt_v:
                        return dt_v.strftime("%H:%M")
                elif 0 < val <= 8 * 86400:
                    dt_est = now_rome + _dt.timedelta(seconds=val)
                    # Arrotonda al multiplo di 5 minuti più vicino per orario pulito (es. 17:30)
                    mins = (dt_est.minute + 2) // 5 * 5
                    dt_est = dt_est.replace(minute=0, second=0, microsecond=0) + _dt.timedelta(minutes=mins)
                    return dt_est.strftime("%H:%M")
                continue

            s = str(raw).strip()
            if not s:
                continue

            # 1) Orario esplicito HH:MM o HH:MM:SS (es. "17:30", "~17:30", "17:30:00")
            m_hm = re.match(r"^[~≈\s]*(\d{1,2}):(\d{2})(?::\d{2})?\s*$", s)
            if m_hm:
                hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
                if 0 <= hh <= 23 and 0 <= mm <= 59:
                    return f"{hh:02d}:{mm:02d}"

            # 2) ISO timestamp / data completa (es. "2026-12-01T16:30:00Z")
            if "T" in s or re.match(r"^\d{4}-\d{2}-\d{2}", s) or s.isdigit():
                dt_iso = cls._to_rome_dt(s)
                if dt_iso:
                    return dt_iso.strftime("%H:%M")

            # 3) Testo con countdown (es. "2g 4h 15m", "3d 5h", "tra 2 ore 30 min") -> converti in orario stimato HH:MM!
            d_m = re.search(r"(\d+)\s*(?:g|gg|giorn[oi]|d|days?)\b", s, re.I)
            h_m = re.search(r"(\d+)\s*(?:h|or[ae]|hrs?|hours?)\b", s, re.I)
            m_m = re.search(r"(\d+)\s*(?:m|min|minut[oi]|mins?)\b", s, re.I)
            if d_m or h_m or m_m:
                delta_sec = (
                    (int(d_m.group(1)) * 86400 if d_m else 0)
                    + (int(h_m.group(1)) * 3600 if h_m else 0)
                    + (int(m_m.group(1)) * 60 if m_m else 0)
                )
                if 0 < delta_sec <= 8 * 86400:
                    dt_est = now_rome + _dt.timedelta(seconds=delta_sec)
                    mins = (dt_est.minute + 2) // 5 * 5
                    dt_est = dt_est.replace(minute=0, second=0, microsecond=0) + _dt.timedelta(minutes=mins)
                    return dt_est.strftime("%H:%M")

            # 4) Fallback: cerca un pattern HH:MM dentro una frase (es. "Ogni lunedì alle 17:30")
            m_any = re.search(r"\b(\d{1,2}):(\d{2})\b", s)
            if m_any:
                hh, mm = int(m_any.group(1)), int(m_any.group(2))
                if 0 <= hh <= 23 and 0 <= mm <= 59:
                    return f"{hh:02d}:{mm:02d}"
        return ""

    @staticmethod
    def _round_clock_15m(hhmm: str) -> str:
        """Arrotonda un orario HH:MM al quarto d'ora più vicino (es. 15:23 -> 15:30) per fallback stimati puliti."""
        m = re.match(r"^(\d{2}):(\d{2})$", str(hhmm or "").strip())
        if not m:
            return ""
        total_min = int(m.group(1)) * 60 + int(m.group(2))
        rounded = ((total_min + 7) // 15) * 15
        rounded %= (24 * 60)
        return f"{rounded // 60:02d}:{rounded % 60:02d}"

    def get_calendar(self, week_offset: int = 0) -> Dict[str, Any]:
        """Calendario uscite settimanali con cambio settimana (week_offset), giorni del mese e orari puliti del sito."""
        offset = max(-12, min(12, int(week_offset or 0)))
        now_mono = time.monotonic()
        cached = self._calendar_cache.get(offset)
        if cached is not None and (now_mono - cached[0]) < 600.0:
            return cached[1]

        tz = self._rome_tz()
        now_rome = _dt.datetime.now(tz)
        today_date = now_rome.date()
        current_monday = today_date - _dt.timedelta(days=today_date.weekday())
        week_monday = current_monday + _dt.timedelta(days=offset * 7)
        week_dates = [week_monday + _dt.timedelta(days=i) for i in range(7)]
        week_sunday = week_dates[6]

        monday_iso = week_monday.isoformat()
        sunday_iso = week_sunday.isoformat()
        if week_monday.month == week_sunday.month:
            week_label = f"{week_monday.day} – {week_sunday.day} {_MONTHS_SHORT_IT[week_sunday.month]}"
        else:
            week_label = (
                f"{week_monday.day} {_MONTHS_SHORT_IT[week_monday.month]} – "
                f"{week_sunday.day} {_MONTHS_SHORT_IT[week_sunday.month]}"
            )

        date_to_day_idx = {d.isoformat(): idx for idx, d in enumerate(week_dates)}
        days_map: Dict[str, List[Dict[str, Any]]] = {d: [] for d in _DAYS_IT}
        seen_entries: set[Tuple[str, str, str, str]] = set()
        seen_slugs_global: set[str] = set()
        entry_by_slug: Dict[str, Dict[str, Any]] = {}

        en_to_it = {
            "monday": "Lunedì", "mon": "Lunedì", "lunedi": "Lunedì", "lun": "Lunedì",
            "tuesday": "Martedì", "tue": "Martedì", "martedi": "Martedì", "mar": "Martedì",
            "wednesday": "Mercoledì", "wed": "Mercoledì", "mercoledi": "Mercoledì", "mer": "Mercoledì",
            "thursday": "Giovedì", "thu": "Giovedì", "giovedi": "Giovedì", "gio": "Giovedì",
            "friday": "Venerdì", "fri": "Venerdì", "venerdi": "Venerdì", "ven": "Venerdì",
            "saturday": "Sabato", "sat": "Sabato", "sabato": "Sabato", "sab": "Sabato",
            "sunday": "Domenica", "sun": "Domenica", "domenica": "Domenica", "dom": "Domenica",
        }

        def _parse_day_name(raw_day: Any, strict_week: bool = False) -> Optional[str]:
            if isinstance(raw_day, int):
                return _DAYS_IT[raw_day % 7]
            s = str(raw_day or "").strip()
            if not s:
                return None
            # ISO date "YYYY-MM-DD" o timestamp ISO
            m_iso = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
            if m_iso:
                iso_d = m_iso.group(1)
                if iso_d in date_to_day_idx:
                    return _DAYS_IT[date_to_day_idx[iso_d]]
                if strict_week:
                    return None
                try:
                    parsed_d = _dt.date.fromisoformat(iso_d)
                    return _DAYS_IT[parsed_d.weekday()]
                except Exception:
                    return None
            if s.isdigit():
                return _DAYS_IT[int(s) % 7]
            low = s.lower().replace("ì", "i").replace("í", "i").replace("è", "e").replace("é", "e")
            clean = re.sub(r"[^a-z]", "", low)
            return en_to_it.get(clean)

        def _format_hiatus_note(it: Dict[str, Any], an: Dict[str, Any]) -> str:
            for k in ("hiatusNote", "pauseNote", "delayNote", "statusNote", "note"):
                val = str(it.get(k) or an.get(k) or "").strip()
                if val and ("pausa" in val.lower() or "hiatus" in val.lower() or "rinvi" in val.lower()):
                    return val
            for k in ("hiatusUntil", "pausedUntil", "pauseUntil", "resumeDate", "resumesAt"):
                val = it.get(k) or an.get(k)
                if val:
                    dt_h = self._to_rome_dt(val)
                    if dt_h:
                        return f"In pausa fino al {dt_h.strftime('%d/%m')}"
                    m_d = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(val))
                    if m_d:
                        return f"In pausa fino al {m_d.group(3)}/{m_d.group(2)}"
            return ""

        def _add_entry(
            day_name: str,
            anime_ser: Dict[str, Any],
            air_time: str,
            next_ep: int,
            language: str = "",
            hiatus_note: str = "",
        ) -> None:
            sl = str(anime_ser.get("slug") or anime_ser.get("id") or "").strip()
            if not sl or day_name not in days_map:
                return
            clean_t = self._extract_clock_hhmm(air_time)
            lang_norm = str(language or "").strip().upper()
            dedupe_key = (day_name, sl, lang_norm, clean_t)
            if dedupe_key in seen_entries:
                return
            # Evita duplicati con stessa lingua nello stesso giorno se uno non ha orario
            if (day_name, sl, lang_norm, "") in seen_entries and clean_t:
                for prev in days_map[day_name]:
                    if prev["anime"].get("slug") == sl and prev.get("language", "") == lang_norm and not prev.get("air_time"):
                        prev["air_time"] = clean_t
                        if not prev.get("next_episode") and next_ep:
                            prev["next_episode"] = max(0, int(next_ep or 0))
                        seen_entries.add(dedupe_key)
                        return
            seen_entries.add(dedupe_key)
            seen_slugs_global.add(sl)
            day_idx = _DAYS_IT.index(day_name)
            item_obj = {
                "day": day_name,
                "date_iso": week_dates[day_idx].isoformat(),
                "air_time": clean_t,
                "next_episode": max(0, int(next_ep or 0)),
                "language": lang_norm,
                "hiatus_note": str(hiatus_note or "").strip(),
                "anime": anime_ser,
            }
            entry_by_slug.setdefault(sl, item_obj)
            days_map[day_name].append(item_obj)

        def _extract_item_fields(it: Dict[str, Any], an: Dict[str, Any]) -> Tuple[str, int, Optional[_dt.datetime], str, str]:
            nae = it.get("nextAiringEpisode") if isinstance(it.get("nextAiringEpisode"), dict) else {}
            an_nae = an.get("nextAiringEpisode") if isinstance(an.get("nextAiringEpisode"), dict) else {}
            dt_a = self._to_rome_dt(
                it.get("airingAt")
                or it.get("scheduledAt")
                or it.get("releaseAt")
                or it.get("nextAiringAt")
                or it.get("airDate")
                or it.get("releaseDate")
                or it.get("date")
                or nae.get("airingAt")
                or an_nae.get("airingAt")
                or an.get("nextAiringAt")
                or an.get("airingAt")
            )
            air_t = self._extract_clock_hhmm(
                it.get("airTime"),
                it.get("time"),
                it.get("broadcastTime"),
                it.get("releaseTime"),
                it.get("scheduleTime"),
                it.get("scheduledAt"),
                it.get("releaseAt"),
                it.get("airingAt"),
                it.get("nextAiringAt"),
                it.get("airDate"),
                it.get("timeUntilAiring"),
                nae.get("airingAt"),
                an.get("broadcastTime"),
                an.get("airTime"),
                an_nae.get("airingAt"),
                dt_a.strftime("%H:%M") if dt_a and (dt_a.hour != 0 or dt_a.minute != 0) else "",
            )
            ep_n = int(
                it.get("nextEpisode")
                or it.get("episodeNumber")
                or it.get("episode")
                or it.get("number")
                or nae.get("episode")
                or an_nae.get("episode")
                or an.get("nextEpisode")
                or 0
            )
            lang = str(
                it.get("language")
                or it.get("latestLanguage")
                or it.get("audioLanguage")
                or (it.get("languages")[0] if isinstance(it.get("languages"), list) and it.get("languages") else "")
                or ""
            )
            hiatus = _format_hiatus_note(it, an)
            return air_t, ep_n, dt_a, lang, hiatus

        def _inspect_cal_payload(payload: Any) -> Tuple[set[str], Tuple[Tuple[str, int, str], ...]]:
            """Estrae date ISO presenti nel payload e fingerprint (slug, episodio, giorno) per verificare se il server cambia davvero settimana."""
            found_dates: set[str] = set()
            fp_items: List[Tuple[str, int, str]] = []

            def _scan(node: Any, depth: int = 0) -> None:
                if depth > 7:
                    return
                if isinstance(node, dict):
                    for k, v in node.items():
                        ks = str(k)
                        m_kd = re.match(r"^(\d{4}-\d{2}-\d{2})", ks)
                        if m_kd:
                            found_dates.add(m_kd.group(1))
                        if ks in ("date", "airDate", "releaseDate", "scheduledAt", "airingAt", "releaseAt", "nextAiringAt", "weekStart", "startDate"):
                            if isinstance(v, str):
                                m_vd = re.match(r"^(\d{4}-\d{2}-\d{2})", v.strip())
                                if m_vd:
                                    found_dates.add(m_vd.group(1))
                            elif isinstance(v, (int, float)) and v > 1_000_000_000:
                                dt_v = self._to_rome_dt(v)
                                if dt_v:
                                    found_dates.add(dt_v.date().isoformat())
                    # Fingerprint voce episodio/anime
                    an_sub = node.get("anime") if isinstance(node.get("anime"), dict) else None
                    sl_v = str((an_sub.get("slug") if an_sub else node.get("slug")) or "").strip()
                    if sl_v:
                        ep_v = int(
                            node.get("nextEpisode")
                            or node.get("episodeNumber")
                            or node.get("episode")
                            or node.get("number")
                            or 0
                        )
                        day_v = str(node.get("date") or node.get("airDate") or node.get("day") or node.get("dayOfWeek") or "")
                        fp_items.append((sl_v, ep_v, day_v))
                    for v in node.values():
                        if isinstance(v, (dict, list)):
                            _scan(v, depth + 1)
                elif isinstance(node, list):
                    for el in node[:160]:
                        if isinstance(el, (dict, list)):
                            _scan(el, depth + 1)

            _scan(payload, 0)
            return found_dates, tuple(sorted(set(fp_items)))

        def _ingest_cal_payload(payload: Any, strict_week: bool = False) -> bool:
            before_cnt = len(seen_entries)
            if isinstance(payload, dict):
                # Possibile wrapper { data: ... } / { calendar: ... } / { schedule: ... } / { days: [...] }
                for wrap_k in ("days", "calendar", "schedule", "schedules", "releases", "data"):
                    sub = payload.get(wrap_k)
                    if isinstance(sub, (dict, list)) and sub:
                        _ingest_cal_payload(sub, strict_week=strict_week)
                        if len(seen_entries) > before_cnt:
                            return True
                # Dict con chiavi date ISO ("2026-11-30") o giorni settimana ("monday", "lunedi")
                for k, v in payload.items():
                    dk = _parse_day_name(k, strict_week=strict_week)
                    if dk and isinstance(v, list):
                        for it in v:
                            if not isinstance(it, dict):
                                continue
                            an = it.get("anime") if isinstance(it.get("anime"), dict) else it
                            ser = self._serialize_anime(an)
                            air_t, ep_n, dt_a, lang, hiatus = _extract_item_fields(it, an)
                            if strict_week and dt_a and not (week_monday <= dt_a.date() <= week_sunday):
                                continue
                            _add_entry(dk, ser, air_t, ep_n, language=lang, hiatus_note=hiatus)
                if len(seen_entries) == before_cnt:
                    for it in self._extract_rows(payload):
                        an = it.get("anime") if isinstance(it.get("anime"), dict) else it
                        air_t, ep_n, dt_a, lang, hiatus = _extract_item_fields(it, an)
                        if strict_week and dt_a and not (week_monday <= dt_a.date() <= week_sunday):
                            continue
                        dk = _parse_day_name(
                            it.get("date") or it.get("airDate") or it.get("releaseDate")
                            or (it.get("dayOfWeek") if it.get("dayOfWeek") is not None else it.get("day")),
                            strict_week=strict_week,
                        )
                        if not dk and dt_a:
                            if not strict_week or (week_monday <= dt_a.date() <= week_sunday):
                                dk = _DAYS_IT[dt_a.weekday()]
                        if dk:
                            _add_entry(dk, self._serialize_anime(an), air_t, ep_n, language=lang, hiatus_note=hiatus)
            elif isinstance(payload, list):
                for it in payload:
                    if not isinstance(it, dict):
                        continue
                    # Elemento giorno: { date: "2026-11-30", items/entries/releases/episodes: [...] }
                    nested_list = None
                    for lk in ("items", "entries", "releases", "episodes", "animes", "anime", "schedule"):
                        if isinstance(it.get(lk), list):
                            nested_list = it[lk]
                            break
                    if nested_list is not None:
                        dk = _parse_day_name(
                            it.get("date") or it.get("day") or it.get("dayOfWeek") or it.get("weekday"),
                            strict_week=strict_week,
                        )
                        if dk:
                            for sub_it in nested_list:
                                if not isinstance(sub_it, dict):
                                    continue
                                an = sub_it.get("anime") if isinstance(sub_it.get("anime"), dict) else sub_it
                                ser = self._serialize_anime(an)
                                air_t, ep_n, dt_a, lang, hiatus = _extract_item_fields(sub_it, an)
                                if strict_week and dt_a and not (week_monday <= dt_a.date() <= week_sunday):
                                    continue
                                _add_entry(dk, ser, air_t, ep_n, language=lang, hiatus_note=hiatus)
                            continue
                    # Elemento singolo episodio/uscita
                    an = it.get("anime") if isinstance(it.get("anime"), dict) else it
                    air_t, ep_n, dt_a, lang, hiatus = _extract_item_fields(it, an)
                    if strict_week and dt_a and not (week_monday <= dt_a.date() <= week_sunday):
                        continue
                    dk = _parse_day_name(
                        it.get("date") or it.get("airDate") or it.get("releaseDate")
                        or (it.get("dayOfWeek") if it.get("dayOfWeek") is not None else it.get("day")),
                        strict_week=strict_week,
                    )
                    if not dk and dt_a:
                        if not strict_week or (week_monday <= dt_a.date() <= week_sunday):
                            dk = _DAYS_IT[dt_a.weekday()]
                    if dk:
                        _add_entry(dk, self._serialize_anime(an), air_t, ep_n, language=lang, hiatus_note=hiatus)
            return len(seen_entries) > before_cnt

        # 1) Auto-discovery degli endpoint reali da animeunion.tv + verifica REALE del cambio settimana
        cal_source = "anilist_sync"
        disc_cal, _ = self._discover_web_api_paths()
        candidate_bases = list(dict.fromkeys([
            *disc_cal,
            "/calendar",
            "/home/calendar",
            "/releases/calendar",
            "/schedule",
            "/home/schedule",
            "/schedules",
            "/anime/calendar",
            "/anime/schedule",
        ]))
        iso_year, iso_week_num, _ = week_monday.isocalendar()
        week_qs_variants = [
            f"start={monday_iso}&end={sunday_iso}",
            f"from={monday_iso}&to={sunday_iso}",
            f"startDate={monday_iso}&endDate={sunday_iso}",
            f"weekStart={monday_iso}",
            f"date={monday_iso}",
            f"week={monday_iso}",
            f"weekOffset={offset}",
            f"offset={offset}",
            f"week={offset}",
            f"week={iso_year}-W{iso_week_num:02d}",
        ]

        found_native = False
        native_base_payload: Any = None
        for base_p in candidate_bases:
            if found_native:
                break
            clean_p = base_p if base_p.startswith("/") else f"/{base_p}"

            # Verifica prima se l'endpoint esiste senza parametri (serve sia da test 404 che da baseline settimana 0)
            base_cand = self._get_json_soft(f"{ANIMEUNION_API}{clean_p}", timeout=4.5)
            if base_cand is None:
                # Alcuni endpoint richiedono obbligatoriamente start/end -> prova solo la 1a variante
                first_cand = self._get_json_soft(f"{ANIMEUNION_API}{clean_p}?{week_qs_variants[0]}", timeout=4.5)
                if first_cand is None:
                    continue
                base_cand = first_cand

            base_dates, base_fp = _inspect_cal_payload(base_cand)
            if not base_fp and not base_dates:
                continue

            if offset == 0:
                if _ingest_cal_payload(base_cand, strict_week=bool(base_dates)):
                    found_native = True
                    cal_source = "animeunion_api"
                    break
                continue

            # Per settimane diverse da quella corrente (offset != 0), verifica che la variante cambi DAVVERO settimana!
            native_base_payload = base_cand
            for qs_v in week_qs_variants:
                url_try = f"{ANIMEUNION_API}{clean_p}?{qs_v}"
                cand = self._get_json_soft(url_try, timeout=4.5)
                if not cand:
                    continue
                cand_dates, cand_fp = _inspect_cal_payload(cand)
                if cand_dates:
                    has_target_week = any(monday_iso <= d <= sunday_iso for d in cand_dates)
                    if not has_target_week:
                        continue
                    if _ingest_cal_payload(cand, strict_week=True):
                        found_native = True
                        cal_source = "animeunion_api"
                        break
                elif cand_fp and cand_fp != base_fp:
                    if _ingest_cal_payload(cand, strict_week=False):
                        found_native = True
                        cal_source = "animeunion_api"
                        break
            if not found_native:
                # L'endpoint nativo esiste ma ignora i parametri settimana: esci dal loop e sincronizza la settimana reale via AniList
                break

        # 2) Se l'endpoint nativo AnimeUnion non ha risposto o ha giorni vuoti, usa AniList per la SETTIMANA ESATTA [monday..sunday] + anime In corso su AnimeUnion
        non_empty_days = sum(1 for v in days_map.values() if v)
        missing_times = sum(1 for item in entry_by_slug.values() if not item.get("air_time"))
        if not found_native or non_empty_days < 6 or missing_times > 0:
            week_start_dt = _dt.datetime.combine(week_monday, _dt.time(0, 0, 0), tzinfo=tz)
            week_end_dt = _dt.datetime.combine(week_sunday, _dt.time(23, 59, 59), tzinfo=tz)
            week_start_ts = int(week_start_dt.timestamp())
            week_end_ts = int(week_end_dt.timestamp())

            def _fetch_ongoing_page(pg: int) -> List[Dict[str, Any]]:
                res = self._get_json_soft(f"{ANIMEUNION_API}/anime?status=RELEASING&page={pg}&limit=36", timeout=7.0)
                return self._extract_rows(res)

            def _fetch_latest_page(pg: int) -> List[Dict[str, Any]]:
                res = self._get_json_soft(f"{ANIMEUNION_API}/home/latest-episodes?page={pg}", timeout=7.0)
                return self._extract_rows(res)

            ongoing_raw_all: List[Dict[str, Any]] = []
            latest_raw_all: List[Dict[str, Any]] = []
            anilist_rows: List[Dict[str, Any]] = []

            with ThreadPoolExecutor(max_workers=6) as pool:
                ong_futs = [pool.submit(_fetch_ongoing_page, pg) for pg in (1, 2, 3, 4)]
                lat_futs = [pool.submit(_fetch_latest_page, pg) for pg in (1, 2, 3, 4)]
                al_fut = pool.submit(self._fetch_anilist_week_schedule, week_start_ts, week_end_ts)
                for f in ong_futs:
                    ongoing_raw_all.extend(f.result())
                for f in lat_futs:
                    latest_raw_all.extend(f.result())
                anilist_rows = al_fut.result()

            # Indicizza palinsesto AniList per id / malId / titolo normalizzato (orari ESATTI di trasmissione, es. 15:00, 15:30, 17:15!)
            al_by_id: Dict[int, Dict[str, Any]] = {}
            al_by_mal: Dict[int, Dict[str, Any]] = {}
            al_by_title: Dict[str, Dict[str, Any]] = {}
            al_token_entries: List[Tuple[set[str], Dict[str, Any]]] = []

            for row in anilist_rows:
                media = row.get("media") if isinstance(row.get("media"), dict) else {}
                dt_al = self._to_rome_dt(row.get("airingAt"))
                if not dt_al:
                    continue
                entry = {
                    "day": _DAYS_IT[dt_al.weekday()],
                    "air_time": dt_al.strftime("%H:%M"),
                    "next_episode": int(row.get("episode") or 0),
                }
                if media.get("id"):
                    al_by_id.setdefault(int(media["id"]), entry)
                if media.get("idMal"):
                    al_by_mal.setdefault(int(media["idMal"]), entry)
                titles_obj = media.get("title") if isinstance(media.get("title"), dict) else {}
                all_names = [
                    titles_obj.get("romaji"),
                    titles_obj.get("english"),
                    titles_obj.get("native"),
                    *(media.get("synonyms") or []),
                ]
                for nm in all_names:
                    k = self._norm_title_key(nm)
                    if k:
                        al_by_title.setdefault(k, entry)
                        toks = self._title_tokens(nm)
                        if len(toks) >= 2:
                            al_token_entries.append((toks, entry))

            # Ultimi episodi AnimeUnion: usati SOLO come fallback di ultima istanza (e arrotondati ai 15 min, mai minuti sfusi!)
            latest_by_slug: Dict[str, Dict[str, Any]] = {}
            for ep_row in latest_raw_all:
                an_r = ep_row.get("anime") if isinstance(ep_row.get("anime"), dict) else {}
                sl = str(an_r.get("slug") or "").strip()
                if not sl or sl in latest_by_slug:
                    continue
                dt_ep = self._to_rome_dt(ep_row.get("createdAt") or ep_row.get("airDate") or ep_row.get("updatedAt"))
                if dt_ep:
                    ep_num = int(ep_row.get("number") or 0)
                    ep_shifted = ep_num + offset + (1 if (now_rome - dt_ep).total_seconds() > 14 * 3600 else 0)
                    if ep_num > 0 and ep_shifted < 1:
                        continue
                    latest_by_slug[sl] = {
                        "day": _DAYS_IT[dt_ep.weekday()],
                        "air_time": self._round_clock_15m(dt_ep.strftime("%H:%M")),
                        "next_episode": max(1, ep_shifted) if ep_num > 0 else 0,
                        "anime_raw": an_r,
                    }

            def _match_anilist(raw_an: Dict[str, Any], ser_an: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                for id_k in ("anilistId", "aniListId", "anilist_id"):
                    v = raw_an.get(id_k)
                    if v and str(v).isdigit() and int(v) in al_by_id:
                        return al_by_id[int(v)]
                for mal_k in ("malId", "myAnimeListId", "mal_id"):
                    v = raw_an.get(mal_k)
                    if v and str(v).isdigit() and int(v) in al_by_mal:
                        return al_by_mal[int(v)]

                cand_names = [
                    raw_an.get("title"),
                    raw_an.get("titleRomaji"),
                    raw_an.get("titleEnglish"),
                    raw_an.get("titleIta"),
                    ser_an.get("title_orig"),
                    ser_an.get("title"),
                ]
                for nm in cand_names:
                    k = self._norm_title_key(nm)
                    if k and k in al_by_title:
                        return al_by_title[k]

                best_score = 0.0
                best_match: Optional[Dict[str, Any]] = None
                for nm in cand_names:
                    toks = self._title_tokens(nm)
                    if len(toks) < 2:
                        continue
                    for al_toks, ent in al_token_entries:
                        inter = len(toks & al_toks)
                        if inter < 2:
                            continue
                        ratio = inter / float(min(len(toks), len(al_toks)))
                        jaccard = inter / float(len(toks | al_toks))
                        score = (ratio * 0.65) + (jaccard * 0.35)
                        if score >= 0.78 and score > best_score:
                            best_score = score
                            best_match = ent
                return best_match

            # 2a) Popola da TUTTI gli anime in corso (status=RELEASING): USA SEMPRE l'orario pulito AniList (mai sovrascrivere con createdAt!)
            has_anilist_week = len(anilist_rows) > 0
            seen_ongoing_raw: set[str] = set()
            for raw_an in ongoing_raw_all:
                sl = str(raw_an.get("slug") or "").strip()
                if not sl or sl in seen_ongoing_raw:
                    continue
                seen_ongoing_raw.add(sl)
                ser = self._serialize_anime(raw_an)
                existing_item = entry_by_slug.get(sl)
                if existing_item is not None and existing_item.get("air_time"):
                    continue

                al_hit = _match_anilist(raw_an, ser)
                lat_hit = latest_by_slug.get(sl)

                if al_hit:
                    ep_n = al_hit["next_episode"] or (lat_hit["next_episode"] if lat_hit else (ser["episode_count"] + 1 if ser["episode_count"] else 0))
                    _add_entry(al_hit["day"], ser, al_hit["air_time"], ep_n)
                elif offset != 0 and has_anilist_week:
                    # Quando cambiamo settimana e AniList ha risposto per quella settimana esatta,
                    # non duplicare serie che non hanno episodi in uscita in questa specifica settimana
                    # (es. anime non ancora iniziato o già concluso / in pausa)!
                    continue
                elif lat_hit:
                    _add_entry(lat_hit["day"], ser, lat_hit["air_time"], lat_hit["next_episode"])
                else:
                    dt_fb = self._to_rome_dt(
                        raw_an.get("nextAiringAt")
                        or raw_an.get("airingAt")
                        or raw_an.get("airDate")
                        or raw_an.get("lastEpisodeAt")
                    )
                    dk_fb = _parse_day_name(raw_an.get("broadcastDay") or raw_an.get("airingDay") or raw_an.get("dayOfWeek"))
                    if not dk_fb and dt_fb:
                        dk_fb = _DAYS_IT[dt_fb.weekday()]
                    if dk_fb:
                        air_t = self._extract_clock_hhmm(raw_an.get("broadcastTime"), raw_an.get("airTime"))
                        if not air_t and dt_fb:
                            air_t = self._round_clock_15m(dt_fb.strftime("%H:%M"))
                        base_ep = int(raw_an.get("nextEpisode") or (ser["episode_count"] + 1 if ser["episode_count"] else 0))
                        ep_n = max(1, base_ep + offset) if base_ep > 0 else 0
                        if base_ep > 0 and (base_ep + offset) < 1:
                            continue
                        _add_entry(dk_fb, ser, air_t, ep_n)

            # 2b) Eventuali anime in corso usciti negli ultimi episodi non ancora presenti
            for sl, lat_hit in latest_by_slug.items():
                existing_item = entry_by_slug.get(sl)
                if existing_item is not None and existing_item.get("air_time"):
                    continue
                an_raw = lat_hit["anime_raw"]
                ser = self._serialize_anime(an_raw)
                st_low = (ser.get("status") or "").lower()
                if existing_item is None and "complet" in st_low and (ser.get("episode_count") or 0) > 0:
                    continue
                al_hit = _match_anilist(an_raw, ser)
                if al_hit:
                    _add_entry(al_hit["day"], ser, al_hit["air_time"], al_hit["next_episode"] or lat_hit["next_episode"])
                elif offset == 0 or not has_anilist_week:
                    if lat_hit["next_episode"] >= 1:
                        _add_entry(lat_hit["day"], ser, lat_hit["air_time"], lat_hit["next_episode"])

            # 2b-bis) Se offset != 0 e avevamo una baseline nativa ma nessun risultato AniList, usa baseline con episodi shiftati
            if offset != 0 and len(seen_entries) == 0 and native_base_payload is not None:
                _ingest_cal_payload(native_base_payload, strict_week=False)
                for d_name in _DAYS_IT:
                    shifted_list: List[Dict[str, Any]] = []
                    for item_obj in days_map[d_name]:
                        ep_orig = int(item_obj.get("next_episode") or 0)
                        if ep_orig > 0:
                            ep_new = ep_orig + offset
                            if ep_new < 1:
                                continue
                            item_obj["next_episode"] = ep_new
                        shifted_list.append(item_obj)
                    days_map[d_name] = shifted_list

            # 2c) Completa eventuali orari mancanti via AniList
            for sl, item_obj in list(entry_by_slug.items()):
                if item_obj.get("air_time"):
                    continue
                an_ser = item_obj.get("anime") or {}
                al_hit = _match_anilist(an_ser, an_ser)
                if al_hit and al_hit.get("air_time"):
                    item_obj["air_time"] = self._extract_clock_hhmm(al_hit["air_time"])
                    if not item_obj.get("next_episode") and al_hit.get("next_episode"):
                        item_obj["next_episode"] = int(al_hit["next_episode"])

        # Ordina ogni giorno per orario crescente (HH:MM)
        for d_name in _DAYS_IT:
            days_map[d_name].sort(
                key=lambda x: (
                    0 if re.match(r"^\d{2}:\d{2}$", str(x.get("air_time") or "")) else 1,
                    str(x.get("air_time") or "99:99"),
                    str((x.get("anime") or {}).get("title") or "").lower(),
                )
            )

        days = [
            {
                "day": d,
                "day_short": _DAYS_SHORT_IT[idx],
                "day_num": week_dates[idx].day,
                "month_short": _MONTHS_SHORT_IT[week_dates[idx].month],
                "date_iso": week_dates[idx].isoformat(),
                "is_today": week_dates[idx] == today_date,
                "items": days_map[d],
            }
            for idx, d in enumerate(_DAYS_IT)
        ]
        result = {
            "ok": True,
            "week_offset": offset,
            "week_start": monday_iso,
            "week_end": sunday_iso,
            "week_label": week_label,
            "source": cal_source,
            "today": _DAYS_IT[today_date.weekday()],
            "days": days,
        }
        self._calendar_cache[offset] = (now_mono, result)
        return result

    def search(self, query: str, limit: int = 24) -> Dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            return {"ok": True, "query": "", "results": []}
        data = self._get_json(f"{ANIMEUNION_API}/anime?q={urllib.parse.quote_plus(q)}&limit={int(limit)}")
        rows = self._extract_rows(data)
        return {
            "ok": True,
            "query": q,
            "results": [self._serialize_anime(x) for x in rows],
        }

    def get_episodes(self, slug: str) -> Dict[str, Any]:
        clean_slug = urllib.parse.quote(str(slug or "").strip(), safe="")
        data = self._get_json(f"{ANIMEUNION_API}/anime/{clean_slug}/episodes")
        rows = self._extract_rows(data)
        eps = [
            {
                "id": str(e.get("id") or ""),
                "number": int(e.get("number") or 0),
                "title": str(e.get("titleIta") or e.get("title") or f"Episodio {e.get('number')}"),
                "is_filler": bool(e.get("isFiller")),
                "air_date": e.get("airDate") or e.get("createdAt") or "",
            }
            for e in rows
        ]
        return {"ok": True, "slug": slug, "episodes": eps}

    def extract_episode_stream(self, slug: str, episode_number: int, preferred_lang: str = "SUB_ITA") -> Dict[str, Any]:
        clean_slug = urllib.parse.quote(str(slug or "").strip(), safe="")
        payload = self._get_json(f"{ANIMEUNION_API}/anime/{clean_slug}/episodes/{int(episode_number)}")
        ep = payload.get("episode") or {}
        anime = payload.get("anime") or {}
        links = [x for x in (ep.get("streamLinks") or []) if isinstance(x, dict) and x.get("url") and x.get("isActive", True)]
        if not links:
            raise AnimeUnionError(f"Nessun flusso video trovato per {slug} episodio {episode_number}.")

        def _rank(item: Dict[str, Any]) -> tuple:
            lang_match = 1 if str(item.get("language") or "").upper() == preferred_lang.upper() else 0
            q_str = str(item.get("quality") or "").upper()
            q_score = 1080 if "1080" in q_str else (720 if "720" in q_str else (480 if "480" in q_str else 360))
            return (lang_match, q_score)

        links.sort(key=_rank, reverse=True)
        chosen = links[0]
        return {
            "ok": True,
            "source": "anime",
            "slug": str(anime.get("slug") or slug),
            "title": str(anime.get("titleIta") or anime.get("title") or slug),
            "episode_number": int(ep.get("number") or episode_number),
            "episode_title": str(ep.get("titleIta") or ep.get("title") or f"Episodio {episode_number}"),
            "stream_type": "mp4" if ".mp4" in str(chosen["url"]).lower() else "hls",
            "video_url": str(chosen["url"]),
            "language": str(chosen.get("language") or preferred_lang),
            "quality": str(chosen.get("quality") or ""),
            "referer": f"{ANIMEUNION_WEB}/",
            "available_streams": [
                {
                    "url": str(x["url"]),
                    "language": str(x.get("language") or ""),
                    "quality": str(x.get("quality") or ""),
                    "server": str(x.get("server") or ""),
                }
                for x in links
            ],
        }

    # ------------------------------------------------------------------
    # Scheda anime: dettagli completi + correlati (prequel, sequel, spin-off, consigliati)
    # ------------------------------------------------------------------

    _REL_LABELS = {
        "PREQUEL": "Prequel",
        "SEQUEL": "Sequel",
        "SIDE_STORY": "Storia parallela",
        "SPIN_OFF": "Spin-off",
        "SPINOFF": "Spin-off",
        "PARENT": "Storia principale",
        "PARENT_STORY": "Storia principale",
        "ALTERNATIVE": "Versione alternativa",
        "ALTERNATIVE_VERSION": "Versione alternativa",
        "ALTERNATIVE_SETTING": "Ambientazione alternativa",
        "SUMMARY": "Riassunto",
        "FULL_STORY": "Storia completa",
        "CHARACTER": "Stessi personaggi",
        "OTHER": "Altro",
        "RECOMMENDATION": "Consigliati",
        "SIMILAR": "Simili",
    }

    @classmethod
    def _rel_label(cls, hint: str) -> str:
        key = re.sub(r"[^A-Za-z]+", "_", str(hint or "")).strip("_").upper()
        if key in cls._REL_LABELS:
            return cls._REL_LABELS[key]
        low = key.lower()
        for frag, lab in (
            ("prequel", "Prequel"), ("sequel", "Sequel"), ("spin", "Spin-off"),
            ("side", "Storia parallela"), ("recommend", "Consigliati"),
            ("similar", "Simili"), ("alternat", "Versione alternativa"),
            ("season", "Stagioni"), ("franchise", "Stessa serie"),
        ):
            if frag in low:
                return lab
        return "Correlati"

    def _collect_relations(self, node: Any, hint: str, out: List[Dict[str, Any]], depth: int = 0) -> None:
        if depth > 4 or node is None:
            return
        if isinstance(node, list):
            for it in node:
                self._collect_relations(it, hint, out, depth + 1)
            return
        if not isinstance(node, dict):
            return
        rel_hint = node.get("relationType") or node.get("relation") or node.get("type") or hint
        inner = None
        for k in ("anime", "relatedAnime", "target", "related", "node", "targetAnime"):
            if isinstance(node.get(k), dict) and node[k].get("slug"):
                inner = node[k]
                break
        if inner is None and node.get("slug"):
            inner = node
        if inner is not None:
            out.append({"label": self._rel_label(str(rel_hint)), "anime": self._serialize_anime(inner)})
            return
        for k, v in node.items():
            if isinstance(v, (list, dict)):
                self._collect_relations(v, k, out, depth + 1)

    def _find_next_airing_for_detail(self, slug: str, root: Dict[str, Any], base: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Trova la prossima uscita programmata nel calendario per la scheda anime (stesso giorno o giorni successivi)."""
        st_low = str(base.get("status") or "").lower()
        if "complet" in st_low or "cancell" in st_low:
            return None

        tz = self._rome_tz()
        now_rome = _dt.datetime.now(tz)
        today_date = now_rome.date()
        clean_slug = str(slug or "").strip().lower()

        def _build_obj(dt_air: _dt.datetime, ep_num: int, hiatus: str = "") -> Dict[str, Any]:
            return {
                "episode": max(0, int(ep_num or 0)),
                "airing_at": dt_air.isoformat(),
                "airing_ts": int(dt_air.timestamp()),
                "date_iso": dt_air.date().isoformat(),
                "date_it": dt_air.strftime("%d/%m/%Y"),
                "air_time": dt_air.strftime("%H:%M"),
                "is_today": dt_air.date() == today_date,
                "hiatus_note": str(hiatus or "").strip(),
            }

        # 1) Controlla prima eventuali campi diretti esposti da /anime/{slug}
        nae = root.get("nextAiringEpisode") if isinstance(root.get("nextAiringEpisode"), dict) else {}
        dt_direct = self._to_rome_dt(
            nae.get("airingAt")
            or root.get("nextAiringAt")
            or root.get("airingAt")
        )
        if dt_direct and dt_direct > now_rome - _dt.timedelta(minutes=15):
            ep_d = int(nae.get("episode") or root.get("nextEpisode") or 0)
            return _build_obj(dt_direct, ep_d)

        # 2) Cerca nel calendario (settimana corrente e, se già uscito o non trovato, settimana prossima)
        best: Optional[Tuple[_dt.datetime, Dict[str, Any]]] = None
        for wk_off in (0, 1):
            try:
                cal = self.get_calendar(week_offset=wk_off)
            except Exception:
                continue
            for day_obj in cal.get("days") or []:
                for it in day_obj.get("items") or []:
                    an = it.get("anime") if isinstance(it.get("anime"), dict) else {}
                    if str(an.get("slug") or "").strip().lower() != clean_slug:
                        continue
                    d_iso = str(it.get("date_iso") or day_obj.get("date_iso") or "").strip()
                    t_str = str(it.get("air_time") or "").strip()
                    m_hm = re.match(r"^(\d{1,2}):(\d{2})$", t_str)
                    if not d_iso or not m_hm:
                        continue
                    try:
                        d_parsed = _dt.date.fromisoformat(d_iso[:10])
                        dt_air = _dt.datetime(
                            d_parsed.year,
                            d_parsed.month,
                            d_parsed.day,
                            int(m_hm.group(1)),
                            int(m_hm.group(2)),
                            tzinfo=tz,
                        )
                    except Exception:
                        continue
                    if dt_air <= now_rome - _dt.timedelta(minutes=15):
                        continue
                    ep_n = int(it.get("next_episode") or 0)
                    cand_obj = _build_obj(dt_air, ep_n, hiatus=str(it.get("hiatus_note") or ""))
                    if best is None or dt_air < best[0]:
                        best = (dt_air, cand_obj)
            if best is not None:
                break

        return best[1] if best is not None else None

    def get_detail(self, slug: str) -> Dict[str, Any]:
        clean_slug = urllib.parse.quote(str(slug or "").strip(), safe="")
        raw = self._get_json(f"{ANIMEUNION_API}/anime/{clean_slug}")
        root: Any = raw
        if isinstance(root, dict) and isinstance(root.get("data"), dict):
            root = root["data"]
        if isinstance(root, dict) and isinstance(root.get("anime"), dict):
            extra_root = root
            root = root["anime"]
        else:
            extra_root = root
        if not isinstance(root, dict):
            raise AnimeUnionError("Scheda anime non valida.")

        base = self._serialize_anime(root)
        if not base["slug"]:
            base["slug"] = str(slug)
        raw_trailer = root.get("trailerUrl") or root.get("trailer")
        trailer_url = ""
        if isinstance(raw_trailer, dict):
            t_id = str(raw_trailer.get("id") or raw_trailer.get("videoId") or "").strip()
            t_url = str(raw_trailer.get("url") or "").strip()
            t_site = str(raw_trailer.get("site") or "youtube").lower()
            if t_url:
                trailer_url = t_url
            elif t_id and "youtube" in t_site:
                trailer_url = f"https://www.youtube.com/watch?v={t_id}"
        elif isinstance(raw_trailer, str):
            trailer_url = raw_trailer.strip()

        base.update({
            "banner_url": str(root.get("bannerImage") or root.get("banner") or ""),
            "genres": self._names(root.get("genres") or root.get("tags")),
            "studios": self._names(root.get("studios") or root.get("studio")),
            "score": base.get("score"),
            "format": base.get("format") or "",
            "season": base.get("season") or "",
            "duration": base.get("duration"),
            "trailer_url": trailer_url,
            "alt_titles": [
                t for t in {
                    str(root.get(k) or "").strip()
                    for k in ("titleEnglish", "titleJapanese", "titleRomaji", "title")
                }
                if t and t != base["title"]
            ],
            "next_airing": self._find_next_airing_for_detail(base["slug"], root, base),
        })

        relations: List[Dict[str, Any]] = []
        sources = [root] + ([extra_root] if extra_root is not root else [])
        for src in sources:
            for k, v in src.items():
                lk = k.lower()
                if any(w in lk for w in ("relat", "prequel", "sequel", "spin", "recommend", "similar", "franchise", "season")):
                    if isinstance(v, (list, dict)):
                        self._collect_relations(v, k, relations)

        # Interroga anche endpoint dedicati AnimeUnion per relations / recommendations se disponibili
        for sub_ep, hint in (("relations", "Correlati"), ("related", "Correlati"), ("recommendations", "Consigliati")):
            sub = self._get_json_soft(f"{ANIMEUNION_API}/anime/{clean_slug}/{sub_ep}", timeout=6.0)
            if sub is not None:
                self._collect_relations(sub, hint, relations)

        seen = set()
        uniq: List[Dict[str, Any]] = []
        for r in relations:
            sl = r["anime"]["slug"]
            if not sl or sl == base["slug"] or (sl, r["label"]) in seen:
                continue
            seen.add((sl, r["label"]))
            uniq.append(r)

        # Fallback intelligente: ricerca per radice titolo se la API non espone relazioni esplicite
        if not uniq:
            stem_src = base["title_orig"] or base["title"]
            stem = re.split(r"(?i)\b(season|stagione|part|parte|2nd|3rd|\d+(st|nd|rd|th))\b|[:\-–(]", stem_src)[0]
            words = stem.split()[:3]
            if words:
                try:
                    for it in self.search(" ".join(words), limit=24).get("results", []):
                        if it["slug"] and it["slug"] != base["slug"]:
                            uniq.append({"label": "Correlati", "anime": it})
                except AnimeUnionError:
                    pass

        order = [
            "Prequel", "Sequel", "Storia principale", "Storia parallela", "Spin-off",
            "Stagioni", "Stessa serie", "Versione alternativa", "Correlati",
            "Consigliati", "Simili",
        ]
        uniq.sort(key=lambda r: order.index(r["label"]) if r["label"] in order else 99)
        return {"ok": True, "anime": base, "relations": uniq, "debug_keys": sorted(root.keys())}
```

## FILE: backend/bookmarks.py
```python
"""Gestione Bookmark SCENA + verifica automatica nuove uscite ogni 15 minuti."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import DATA_DIR, load_local_config

BOOKMARKS_PATH = DATA_DIR / "bookmarks.json"


class BookmarkManager:
    """Persistenza locale dei segnalibri e controllo periodico nuovi episodi / film in uscita."""

    def __init__(
        self,
        sc_client: Any,
        au_client: Any,
        on_update: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._sc_ref = sc_client
        self._au_ref = au_client
        self._on_update = on_update
        self._lock = threading.RLock()
        self._items: Dict[str, Dict[str, Any]] = {}
        self._last_check_ts: int = 0
        self._checking: bool = False
        self._stop_ev = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._load()

    @property
    def _sc(self) -> Any:
        return self._sc_ref() if callable(self._sc_ref) else self._sc_ref

    @property
    def _au(self) -> Any:
        return self._au_ref() if callable(self._au_ref) else self._au_ref

    def _load(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not BOOKMARKS_PATH.is_file():
            return
        try:
            raw = json.loads(BOOKMARKS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._last_check_ts = int(raw.get("last_check_ts") or 0)
                for it in raw.get("items") or []:
                    if isinstance(it, dict) and it.get("id"):
                        self._items[str(it["id"])] = it
        except Exception:
            pass

    def _save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "last_check_ts": self._last_check_ts,
            "items": list(self._items.values()),
        }
        tmp = BOOKMARKS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        for attempt in range(4):
            try:
                os.replace(tmp, BOOKMARKS_PATH)
                return
            except PermissionError:
                if attempt == 3:
                    BOOKMARKS_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                    try:
                        tmp.unlink(missing_ok=True)
                    except Exception:
                        pass
                    return
                time.sleep(0.06)

    def start_background_checker(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()

    def _loop(self) -> None:
        # Attesa breve all'avvio per non rallentare lo startup, poi ogni N minuti (default 15)
        if self._stop_ev.wait(timeout=30.0):
            return
        while not self._stop_ev.is_set():
            try:
                if self._items:
                    self.check_releases()
            except Exception:
                pass
            cfg = load_local_config()
            interval_min = max(5, int(cfg.get("bookmarks_check_interval_min") or 15))
            if self._stop_ev.wait(timeout=interval_min * 60.0):
                break

    @staticmethod
    def _normalize_seasons_info(raw_seasons: Any) -> List[Dict[str, int]]:
        if not isinstance(raw_seasons, list):
            return []
        out: List[Dict[str, int]] = []
        seen = set()
        for idx, s in enumerate(raw_seasons):
            if not isinstance(s, dict):
                continue
            num = int(s.get("number") or (idx + 1))
            if num < 1 or num in seen:
                continue
            seen.add(num)
            ep_cnt = max(0, int(s.get("episodes_count") or s.get("episodes") or 0))
            out.append({"number": num, "episodes_count": ep_cnt})
        out.sort(key=lambda x: x["number"])
        return out

    @staticmethod
    def _format_release_badge(unseen: int, tracked_season: int, known_seasons: int) -> str:
        if unseen <= 0:
            return ""
        ep_part = "+1 nuovo ep." if unseen == 1 else f"+{unseen} nuovi ep."
        if known_seasons > 1 or tracked_season > 1:
            return f"S{tracked_season} · {ep_part}"
        return ep_part

    @classmethod
    def _ensure_episode_fields(cls, item: Dict[str, Any]) -> Dict[str, Any]:
        """Garantisce tracked_season, seasons_info, watched_by_season, watched_episodes e unseen_episodes coerenti."""
        extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
        seasons_info = cls._normalize_seasons_info(item.get("seasons_info"))
        item["seasons_info"] = seasons_info

        raw_ts = item.get("tracked_season")
        if raw_ts is None:
            raw_ts = extra.get("seasonNumber") or 1
        tracked_season = max(1, int(raw_ts or 1))
        item["tracked_season"] = tracked_season

        known_seasons = max(int(item.get("known_seasons") or 0), len(seasons_info))
        item["known_seasons"] = known_seasons

        season_map = {s["number"]: s["episodes_count"] for s in seasons_info}
        if tracked_season in season_map:
            known = max(0, int(season_map[tracked_season]))
        else:
            known = max(0, int(item.get("known_episodes") or 0))

        raw_wbs = item.get("watched_by_season")
        watched_by_season: Dict[str, int] = {}
        if isinstance(raw_wbs, dict):
            for k, v in raw_wbs.items():
                try:
                    watched_by_season[str(int(k))] = max(0, int(v or 0))
                except Exception:
                    continue

        skey = str(tracked_season)
        if skey in watched_by_season:
            watched = watched_by_season[skey]
        elif "watched_episodes" in item and item["watched_episodes"] is not None:
            watched = max(0, int(item.get("watched_episodes") or 0))
        else:
            if item.get("has_new_release") and known > 0:
                m = re.search(r"\+(\d+)", str(item.get("release_badge") or ""))
                diff = int(m.group(1)) if m else 1
                watched = max(0, known - diff)
            else:
                watched = known

        if known > 0 and watched > known:
            watched = known
        watched_by_season[skey] = watched
        unseen = max(0, known - watched)

        item["watched_by_season"] = watched_by_season
        item["known_episodes"] = known
        item["watched_episodes"] = watched
        item["unseen_episodes"] = unseen
        return item

    def list_all(self) -> Dict[str, Any]:
        with self._lock:
            items = [
                self._ensure_episode_fields(dict(x))
                for x in sorted(
                    self._items.values(),
                    key=lambda x: (
                        not bool(x.get("has_new_release")),
                        -int(x.get("updated_at") or x.get("created_at") or 0),
                    ),
                )
            ]
            new_count = sum(1 for x in items if x.get("has_new_release"))
            return {
                "ok": True,
                "items": items,
                "new_releases_count": new_count,
                "last_check_ts": self._last_check_ts,
                "checking": self._checking,
            }

    def upsert(self, data: Dict[str, Any]) -> Dict[str, Any]:
        source = str(data.get("source") or "").strip().lower()
        media_id = str(data.get("media_id") or "").strip()
        if not source or not media_id:
            raise ValueError("Campi source e media_id obbligatori per salvare un bookmark.")

        bm_id = str(data.get("id") or f"{source}:{media_id}")
        now = int(time.time())
        with self._lock:
            prev = self._items.get(bm_id) or {}
            category = str(data.get("category") or prev.get("category") or self._infer_category(source, data))
            known_ep_val = int(data.get("known_episodes") if data.get("known_episodes") is not None else prev.get("known_episodes", 0))
            is_episodic = category in ("tv", "anime") or source == "anime" or (source == "movies_tv" and known_ep_val > 0)
            if "watched_episodes" in data and data.get("watched_episodes") is not None:
                watched_ep_val = max(0, int(data.get("watched_episodes") or 0))
            elif "watched_episodes" in prev and prev.get("watched_episodes") is not None:
                watched_ep_val = max(0, int(prev.get("watched_episodes") or 0))
            elif is_episodic:
                # Nuovi bookmark Serie TV / Anime partono sempre da 0 episodi visti
                watched_ep_val = 0
            else:
                watched_ep_val = known_ep_val

            item: Dict[str, Any] = {
                "id": bm_id,
                "source": source,
                "media_id": media_id,
                "slug": str(data.get("slug") or prev.get("slug") or ""),
                "title": str(data.get("title") or prev.get("title") or "Contenuto salvato"),
                "category": category,
                "aspect": str(data.get("aspect") or prev.get("aspect") or ("2:3" if source in ("anime", "movies_tv") else "16:9")),
                "cover_url": str(data.get("cover_url") or prev.get("cover_url") or ""),
                "progress_label": str(data.get("progress_label") if data.get("progress_label") is not None else prev.get("progress_label", "")),
                "progress_sec": int(data.get("progress_sec") if data.get("progress_sec") is not None else prev.get("progress_sec", 0)),
                "duration_sec": int(data.get("duration_sec") if data.get("duration_sec") is not None else prev.get("duration_sec", 0)),
                "known_episodes": known_ep_val,
                "watched_episodes": watched_ep_val,
                "known_seasons": int(data.get("known_seasons") if data.get("known_seasons") is not None else prev.get("known_seasons", 0)),
                "tracked_season": int(
                    data.get("tracked_season")
                    if data.get("tracked_season") is not None
                    else (
                        (data.get("extra") or {}).get("seasonNumber")
                        if isinstance(data.get("extra"), dict) and (data.get("extra") or {}).get("seasonNumber")
                        else prev.get("tracked_season", 1)
                    )
                ),
                "seasons_info": self._normalize_seasons_info(
                    data.get("seasons_info") if "seasons_info" in data else prev.get("seasons_info")
                ),
                "watched_by_season": dict(
                    data.get("watched_by_season")
                    if isinstance(data.get("watched_by_season"), dict)
                    else (prev.get("watched_by_season") or {})
                ),
                "track_releases": bool(
                    data.get("track_releases")
                    if "track_releases" in data
                    else prev.get("track_releases", category in ("tv", "upcoming_movie", "anime"))
                ),
                "is_upcoming": bool(data.get("is_upcoming") if "is_upcoming" in data else prev.get("is_upcoming", category == "upcoming_movie")),
                "has_new_release": bool(data.get("has_new_release") if "has_new_release" in data else prev.get("has_new_release", False)),
                "release_badge": str(data.get("release_badge") if "release_badge" in data else prev.get("release_badge", "")),
                "extra": dict(data.get("extra") or prev.get("extra") or {}),
                "created_at": int(prev.get("created_at") or now),
                "updated_at": now,
            }
            self._ensure_episode_fields(item)
            self._items[bm_id] = item
            self._save()
        return {"ok": True, "item": item}

    @staticmethod
    def _infer_category(source: str, data: Dict[str, Any]) -> str:
        if source == "anime":
            return "anime"
        if source == "movies_tv":
            if data.get("is_upcoming"):
                return "upcoming_movie"
            t = str((data.get("extra") or {}).get("type") or data.get("media_type") or "").lower()
            if t == "tv":
                return "tv"
            return "saved"
        return "saved"

    def remove(self, bm_id: str) -> Dict[str, Any]:
        target = str(bm_id or "").strip()
        with self._lock:
            removed = self._items.pop(target, None)
            if removed is None and target:
                # Fallback resiliente: controlla corrispondenza case-insensitive o per media_id/slug
                t_low = target.lower()
                match_key = None
                for k, v in self._items.items():
                    if k.lower() == t_low or str(v.get("id") or "").lower() == t_low:
                        match_key = k
                        break
                    src = str(v.get("source") or "").lower()
                    mid = str(v.get("media_id") or "").lower()
                    if src and mid and f"{src}:{mid}" == t_low:
                        match_key = k
                        break
                if match_key is not None:
                    removed = self._items.pop(match_key, None)
            if removed is not None:
                self._save()
        res = self.list_all()
        res["removed"] = removed is not None
        res["id"] = target
        return res

    def mark_seen(self, bm_id: str) -> Dict[str, Any]:
        with self._lock:
            item = self._items.get(str(bm_id))
            if item:
                self._ensure_episode_fields(item)
                known = int(item.get("known_episodes") or 0)
                skey = str(int(item.get("tracked_season") or 1))
                wbs = dict(item.get("watched_by_season") or {})
                wbs[skey] = known
                item["watched_by_season"] = wbs
                item["watched_episodes"] = known
                item["unseen_episodes"] = 0
                item["has_new_release"] = False
                item["release_badge"] = ""
                item["updated_at"] = int(time.time())
                self._save()
        return self.list_all()

    def update_watched(
        self,
        bm_id: str,
        delta: int = 1,
        mark_all: bool = False,
        reset: bool = False,
        season: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Aggiorna stagione tracciata e/o episodi visti (+1 / -1 / tutti visti / inizio=0) ricalcolando i nuovi episodi."""
        target = str(bm_id or "").strip()
        need_sc_detail: Optional[Dict[str, Any]] = None
        with self._lock:
            item = self._items.get(target)
            if item is not None and season is not None:
                if item.get("source") == "movies_tv" and item.get("slug") and not item.get("seasons_info") and self._sc is not None:
                    need_sc_detail = {"media_id": item.get("media_id"), "slug": item.get("slug")}

        fetched_seasons: List[Dict[str, int]] = []
        if need_sc_detail is not None and self._sc is not None:
            try:
                tid = int(str(need_sc_detail["media_id"]).split(":")[0])
                detail = self._sc.get_title_detail(tid, need_sc_detail["slug"])
                title_obj = detail.get("title") or {}
                if title_obj.get("type") == "tv":
                    fetched_seasons = self._normalize_seasons_info(title_obj.get("seasons") or [])
            except Exception:
                fetched_seasons = []

        with self._lock:
            item = self._items.get(target)
            if item is not None:
                if fetched_seasons:
                    item["seasons_info"] = fetched_seasons
                    item["known_seasons"] = max(int(item.get("known_seasons") or 0), len(fetched_seasons))
                self._ensure_episode_fields(item)

                if season is not None:
                    new_season = max(1, int(season))
                    item["tracked_season"] = new_season
                    item["known_seasons"] = max(int(item.get("known_seasons") or 0), new_season)
                    ex = dict(item.get("extra") or {})
                    ex["seasonNumber"] = new_season
                    item["extra"] = ex
                    season_map = {s["number"]: s["episodes_count"] for s in (item.get("seasons_info") or [])}
                    known = int(season_map.get(new_season, 0)) if season_map else int(item.get("known_episodes") or 0)
                    wbs = dict(item.get("watched_by_season") or {})
                    new_watched = max(0, int(wbs.get(str(new_season), 0)))
                    if known > 0:
                        new_watched = min(known, new_watched)
                    wbs[str(new_season)] = new_watched
                    item["watched_by_season"] = wbs
                    item["known_episodes"] = known
                    item["watched_episodes"] = new_watched
                    unseen = max(0, known - new_watched)
                    item["unseen_episodes"] = unseen
                    if unseen == 0:
                        item["has_new_release"] = False
                        item["release_badge"] = ""
                    else:
                        item["has_new_release"] = True
                        item["release_badge"] = self._format_release_badge(
                            unseen, new_season, int(item.get("known_seasons") or 0)
                        )
                    item["updated_at"] = int(time.time())
                    self._save()
                else:
                    tracked_season = max(1, int(item.get("tracked_season") or 1))
                    known = int(item.get("known_episodes") or 0)
                    cur_watched = int(item.get("watched_episodes") or 0)
                    if reset:
                        new_watched = 0
                    elif mark_all:
                        new_watched = known
                    else:
                        new_watched = max(0, cur_watched + int(delta or 0))
                        if known > 0:
                            new_watched = min(known, new_watched)
                    wbs = dict(item.get("watched_by_season") or {})
                    wbs[str(tracked_season)] = new_watched
                    unseen = max(0, known - new_watched)
                    item["watched_by_season"] = wbs
                    item["watched_episodes"] = new_watched
                    item["unseen_episodes"] = unseen
                    if unseen == 0:
                        item["has_new_release"] = False
                        item["release_badge"] = ""
                    else:
                        item["has_new_release"] = True
                        item["release_badge"] = self._format_release_badge(
                            unseen, tracked_season, int(item.get("known_seasons") or 0)
                        )
                    item["updated_at"] = int(time.time())
                    self._save()
        return self.list_all()

    def check_releases(self) -> Dict[str, Any]:
        with self._lock:
            if self._checking:
                return self.list_all()
            self._checking = True
            snapshot = list(self._items.values())

        new_found = 0
        try:
            for item in snapshot:
                bm_id = item["id"]
                source = item.get("source")
                if not item.get("track_releases", item.get("category") in ("tv", "upcoming_movie", "anime")):
                    # Se known_episodes è ancora 0 su anime/serie, aggiorna comunque il conteggio episodi usciti
                    if not (source in ("anime", "movies_tv") and int(item.get("known_episodes") or 0) == 0):
                        continue
                try:
                    if source == "anime" and item.get("slug"):
                        if self._au is None:
                            continue
                        res = self._au.get_episodes(item["slug"])
                        eps_list = res.get("episodes") or []
                        ep_count = len(eps_list)
                        latest_num = max((int(e.get("number") or 0) for e in eps_list), default=ep_count)
                        known = int(item.get("known_episodes") or 0)
                        if known == 0 and ep_count > 0:
                            with self._lock:
                                if bm_id in self._items:
                                    cur = self._items[bm_id]
                                    cur["known_episodes"] = ep_count
                                    if item.get("is_upcoming"):
                                        new_found += 1
                                        cur["is_upcoming"] = False
                                        cur["watched_episodes"] = 0
                                        cur["unseen_episodes"] = ep_count
                                        cur["has_new_release"] = True
                                        cur["release_badge"] = f"+{ep_count} nuovo ep." if ep_count == 1 else f"+{ep_count} nuovi ep."
                                        cur["updated_at"] = int(time.time())
                                    elif "watched_episodes" not in cur or cur["watched_episodes"] is None:
                                        cur["watched_episodes"] = 0
                                        cur["unseen_episodes"] = ep_count
                        elif ep_count > known:
                            new_found += 1
                            with self._lock:
                                if bm_id in self._items:
                                    cur = self._items[bm_id]
                                    self._ensure_episode_fields(cur)
                                    prev_watched = int(cur.get("watched_episodes") or known)
                                    cur["known_episodes"] = ep_count
                                    cur["watched_episodes"] = prev_watched
                                    unseen = max(1, ep_count - prev_watched)
                                    cur["unseen_episodes"] = unseen
                                    cur["has_new_release"] = True
                                    cur["release_badge"] = "+1 nuovo ep." if unseen == 1 else f"+{unseen} nuovi ep."
                                    ex = dict(cur.get("extra") or {})
                                    ex["episodeNumber"] = latest_num
                                    cur["extra"] = ex
                                    cur["updated_at"] = int(time.time())
                    elif source == "movies_tv" and item.get("slug"):
                        if self._sc is None:
                            continue
                        tid = int(str(item["media_id"]).split(":")[0])
                        detail = self._sc.get_title_detail(tid, item["slug"])
                        title_obj = detail.get("title") or {}
                        if title_obj.get("type") == "tv":
                            seasons_norm = self._normalize_seasons_info(title_obj.get("seasons") or [])
                            season_map = {s["number"]: s["episodes_count"] for s in seasons_norm}
                            total_eps = sum(s["episodes_count"] for s in seasons_norm)
                            tracked_season = max(1, int(item.get("tracked_season") or 1))
                            season_eps = season_map.get(tracked_season, total_eps)
                            prev_seasons_info = self._normalize_seasons_info(item.get("seasons_info"))
                            prev_season_map = {s["number"]: s["episodes_count"] for s in prev_seasons_info}
                            known_eps = prev_season_map.get(tracked_season, int(item.get("known_episodes") or 0))
                            known_seasons = int(item.get("known_seasons") or 0)
                            if (item.get("is_upcoming") or item.get("category") == "upcoming_movie") and season_eps > 0:
                                new_found += 1
                                with self._lock:
                                    if bm_id in self._items:
                                        cur = self._items[bm_id]
                                        cur["is_upcoming"] = False
                                        cur["category"] = "tv"
                                        cur["seasons_info"] = seasons_norm
                                        cur["tracked_season"] = tracked_season
                                        cur["known_episodes"] = season_eps
                                        wbs = dict(cur.get("watched_by_season") or {})
                                        wbs[str(tracked_season)] = 0
                                        cur["watched_by_season"] = wbs
                                        cur["watched_episodes"] = 0
                                        cur["unseen_episodes"] = season_eps
                                        cur["known_seasons"] = len(seasons_norm)
                                        cur["has_new_release"] = True
                                        cur["release_badge"] = self._format_release_badge(season_eps, tracked_season, len(seasons_norm))
                                        cur["updated_at"] = int(time.time())
                            elif known_eps == 0 and season_eps > 0:
                                with self._lock:
                                    if bm_id in self._items:
                                        cur = self._items[bm_id]
                                        cur["seasons_info"] = seasons_norm
                                        cur["tracked_season"] = tracked_season
                                        cur["known_episodes"] = season_eps
                                        cur["known_seasons"] = len(seasons_norm)
                                        wbs = dict(cur.get("watched_by_season") or {})
                                        if str(tracked_season) not in wbs:
                                            wbs[str(tracked_season)] = 0
                                        cur["watched_by_season"] = wbs
                                        cur["watched_episodes"] = wbs[str(tracked_season)]
                                        cur["unseen_episodes"] = max(0, season_eps - wbs[str(tracked_season)])
                            elif season_eps > known_eps or len(seasons_norm) > known_seasons:
                                new_found += 1
                                with self._lock:
                                    if bm_id in self._items:
                                        cur = self._items[bm_id]
                                        self._ensure_episode_fields(cur)
                                        cur["seasons_info"] = seasons_norm
                                        cur["known_seasons"] = len(seasons_norm)
                                        wbs = dict(cur.get("watched_by_season") or {})
                                        prev_watched = int(wbs.get(str(tracked_season), cur.get("watched_episodes") or known_eps))
                                        cur["known_episodes"] = season_eps
                                        cur["watched_episodes"] = min(prev_watched, season_eps) if season_eps > 0 else prev_watched
                                        wbs[str(tracked_season)] = cur["watched_episodes"]
                                        cur["watched_by_season"] = wbs
                                        unseen = max(0, season_eps - cur["watched_episodes"])
                                        cur["unseen_episodes"] = unseen
                                        cur["has_new_release"] = True
                                        if unseen > 0:
                                            cur["release_badge"] = self._format_release_badge(unseen, tracked_season, len(seasons_norm))
                                        else:
                                            cur["release_badge"] = f"Stagione {len(seasons_norm)} disponibile!"
                                        cur["updated_at"] = int(time.time())
                            elif seasons_norm and seasons_norm != prev_seasons_info:
                                with self._lock:
                                    if bm_id in self._items:
                                        cur = self._items[bm_id]
                                        cur["seasons_info"] = seasons_norm
                                        cur["known_seasons"] = max(int(cur.get("known_seasons") or 0), len(seasons_norm))
                                        self._ensure_episode_fields(cur)
                        elif item.get("is_upcoming") or item.get("category") == "upcoming_movie":
                            # Film in uscita: verifica se lo stream è ora disponibile
                            try:
                                self._sc.extract_stream(tid)
                                new_found += 1
                                with self._lock:
                                    if bm_id in self._items:
                                        self._items[bm_id]["is_upcoming"] = False
                                        self._items[bm_id]["has_new_release"] = True
                                        self._items[bm_id]["release_badge"] = "Disponibile ora"
                                        self._items[bm_id]["updated_at"] = int(time.time())
                            except Exception:
                                pass
                except Exception:
                    continue
        finally:
            with self._lock:
                self._checking = False
                self._last_check_ts = int(time.time())
                self._save()
                result = self.list_all()
                result["new_found_in_run"] = new_found

        if callable(self._on_update):
            try:
                self._on_update(result)
            except Exception:
                pass
        return result
```

## FILE: backend/cast_manager.py
```python
"""Motore Trasmetti (Cast) globale per SCENA.

Supporta trasmissione LAN di QUALSIASI contenuto in riproduzione:
- YouTube (MP4, HLS, Split video+audio, Embed)
- Twitch (Live e VOD HLS)
- Sport (VAZN HLS / MP4)
- Anime (AnimeUnion HLS / MP4)
- Film & Serie TV (StreamingCommunity HLS)

Protocolli supportati:
1. Google Chromecast / Google TV / Android TV Cast built-in (mDNS _googlecast._tcp + CastV2 TLS :8009)
2. Smart TV DLNA / UPnP AVTransport (Samsung, LG, Sony, Philips, Hisense, AirScreen, ecc.)
3. Amazon Fire TV Stick / Android TV via ADB Wi-Fi (VLC, Kodi, MX, Nova, Amazon Silk)
4. Kodi JSON-RPC (:8080)
5. URL LAN diretto (/cast/<sid>/player) apribile da qualsiasi browser Smart TV, tablet o VLC in rete locale.

Un server HTTP relay LAN dedicato (0.0.0.0:porta casuale) espone SOLO lo stream in trasmissione
senza mai esporre le API SCENA né il token segreto locale.
"""

from __future__ import annotations

import html
import json
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from .config import DATA_DIR, ensure_vendor_paths, load_local_config, save_local_config


def _rewrite_m3u8_lan(
    m3u8_text: str,
    source_url: str,
    mk_proxy_fn: Callable[[str, bool], str],
) -> str:
    """Riscrive tutte le URI (playlist, segmenti, chiavi AES, init map) di un M3U8 verso il relay LAN."""
    def _wrap(raw_uri: str, force_playlist: bool = False) -> str:
        abs_u = urllib.parse.urljoin(source_url, raw_uri.strip())
        low = abs_u.split("?", 1)[0].lower()
        is_pl = force_playlist or low.endswith(".m3u8") or low.endswith(".m3u")
        return mk_proxy_fn(abs_u, is_pl)

    out_lines: List[str] = []
    for line in (m3u8_text or "").splitlines():
        st = line.strip()
        if not st:
            out_lines.append(line)
            continue
        if st.startswith("#"):
            is_media_pl = st.startswith(("#EXT-X-MEDIA:", "#EXT-X-I-FRAME-STREAM-INF:"))
            rewritten = re.sub(
                r'URI="([^"]+)"',
                lambda m: f'URI="{_wrap(m.group(1), force_playlist=is_media_pl)}"',
                line,
            )
            out_lines.append(rewritten)
        else:
            out_lines.append(_wrap(st))
    return "\n".join(out_lines) + "\n"

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class _DaemonLanServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _detect_lan_ip(target_ip: str = "") -> str:
    """Rileva l'IP LAN privato del PC raggiungibile dalla rete domestica."""
    probes = [target_ip] if target_ip else []
    probes.extend(["192.168.1.1", "192.168.0.1", "10.0.0.1", "8.8.8.8"])
    for host in probes:
        if not host:
            continue
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((host, 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            continue
        finally:
            try:
                s.close()
            except Exception:
                pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def _build_scena_cast_player_html(
    stream_url: str,
    title: str,
    source_label: str,
    stream_type: str = "hls",
    is_live: bool = False,
    audio_url: str = "",
    embed_url: str = "",
) -> str:
    safe_title = html.escape(str(title or "SCENA TV"))
    safe_source = html.escape(str(source_label or "SCENA"))
    js_url = json.dumps(str(stream_url or ""))
    js_audio = json.dumps(str(audio_url or ""))
    js_embed = json.dumps(str(embed_url or ""))
    js_type = json.dumps(str(stream_type or "hls").lower())
    badge_text = "LIVE" if is_live else safe_source.upper()

    return f"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_title} — SCENA Cast</title>
<style>
  html, body {{
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: #000; color: #f5f5f5; font-family: system-ui, -apple-system, sans-serif;
    overflow: hidden;
  }}
  #wrap {{ position: relative; width: 100vw; height: 100vh; background: #000; }}
  video, iframe {{ width: 100%; height: 100%; border: 0; object-fit: contain; background: #000; }}
  #hud {{
    position: absolute; top: 18px; left: 22px; right: 22px;
    display: flex; justify-content: space-between; align-items: center; gap: 12px;
    padding: 10px 16px; border-radius: 8px;
    background: rgba(18, 18, 22, 0.82); border: 1px solid rgba(255,255,255,0.14);
    transition: opacity 0.35s ease; pointer-events: none; z-index: 5;
  }}
  #hud.hidden {{ opacity: 0; }}
  #badge {{
    padding: 3px 8px; border-radius: 4px;
    background: {'#d32f2f' if is_live else '#673ab7'};
    color: #fff; font-weight: 700; font-size: 12px; letter-spacing: 0.04em;
  }}
  #playbtn {{
    position: absolute; inset: 0; margin: auto; width: 240px; height: 64px;
    border-radius: 10px; border: 2px solid #9575cd; background: rgba(20,20,26,0.92);
    color: #fff; font-size: 18px; font-weight: 700; cursor: pointer; display: none; z-index: 6;
  }}
</style>
<script src="https://cdn.jsdelivr.net/npm/hls.js@1.5.17/dist/hls.min.js"></script>
</head>
<body>
<div id="wrap">
  <video id="v" autoplay playsinline controls></video>
  <audio id="a" style="display:none"></audio>
  <iframe id="emb" style="display:none" allow="autoplay; fullscreen; encrypted-media" allowfullscreen></iframe>
  <div id="hud">
    <span><strong>SCENA</strong> &bull; {safe_title}</span>
    <span id="badge">{badge_text}</span>
  </div>
  <button id="playbtn" onclick="startPlay()">&#9654; Avvia Riproduzione</button>
</div>
<script>
const STREAM_URL = {js_url};
const AUDIO_URL = {js_audio};
const EMBED_URL = {js_embed};
const STREAM_TYPE = {js_type};
const video = document.getElementById('v');
const audio = document.getElementById('a');
const emb = document.getElementById('emb');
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
  if (STREAM_TYPE === 'split' && AUDIO_URL) {{
    video.muted = true;
    audio.currentTime = video.currentTime || 0;
    audio.play().catch(() => {{}});
  }}
  if (p && typeof p.catch === 'function') {{
    p.then(() => {{ btn.style.display = 'none'; flashHud(); }})
     .catch(() => {{ btn.style.display = 'block'; }});
  }}
}}

function startPlay() {{
  btn.style.display = 'none';
  if (STREAM_TYPE === 'embed' && EMBED_URL) {{
    video.style.display = 'none';
    emb.style.display = 'block';
    emb.src = EMBED_URL;
    flashHud();
    return;
  }}
  if (STREAM_TYPE === 'hls' && window.Hls && Hls.isSupported()) {{
    if (window._hls) {{ try {{ window._hls.destroy(); }} catch (e) {{}} }}
    const hls = new Hls({{ lowLatencyMode: {'true' if is_live else 'false'}, backBufferLength: 60 }});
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
    if (STREAM_TYPE === 'split' && AUDIO_URL) {{
      audio.src = AUDIO_URL;
      video.addEventListener('pause', () => audio.pause());
      video.addEventListener('play', () => {{ audio.currentTime = video.currentTime || 0; audio.play().catch(() => {{}}); }});
      video.addEventListener('seeked', () => {{ audio.currentTime = video.currentTime || 0; }});
    }}
    tryAutoPlay();
  }}
}}

document.addEventListener('keydown', (e) => {{
  flashHud();
  if (e.key === 'Enter' || e.key === ' ' || e.key === 'MediaPlayPause') {{
    if (video.paused) tryAutoPlay(); else video.pause();
  }} else if (e.key === 'ArrowRight') {{
    video.currentTime = Math.min(video.duration || 0, (video.currentTime || 0) + 10);
  }} else if (e.key === 'ArrowLeft') {{
    video.currentTime = Math.max(0, (video.currentTime || 0) - 10);
  }}
}});
video.addEventListener('playing', flashHud);
startPlay();
</script>
</body>
</html>
"""


def _dlna_soap_call(control_url: str, action: str, inner_xml: str, timeout: float = 5.0) -> None:
    service = "urn:schemas-upnp-org:service:AVTransport:1"
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        "<s:Body>"
        f'<u:{action} xmlns:u="{service}">{inner_xml}</u:{action}>'
        "</s:Body></s:Envelope>"
    )
    resp = requests.post(
        control_url,
        data=envelope.encode("utf-8"),
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{service}#{action}"',
        },
        timeout=timeout,
    )
    resp.raise_for_status()


def _dlna_cast(control_url: str, media_url: str, title: str, mime_type: str) -> None:
    safe_uri = html.escape(media_url, quote=True)
    safe_title = html.escape(title or "SCENA", quote=True)
    didl = (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<item id="0" parentID="-1" restricted="1">'
        f"<dc:title>{safe_title}</dc:title>"
        "<upnp:class>object.item.videoItem</upnp:class>"
        f'<res protocolInfo="http-get:*:{mime_type}:*">{safe_uri}</res>'
        "</item></DIDL-Lite>"
    )
    meta_escaped = html.escape(didl, quote=True)
    try:
        _dlna_soap_call(control_url, "Stop", "<InstanceID>0</InstanceID>", timeout=2.5)
    except Exception:
        pass
    _dlna_soap_call(
        control_url,
        "SetAVTransportURI",
        f"<InstanceID>0</InstanceID><CurrentURI>{safe_uri}</CurrentURI>"
        f"<CurrentURIMetaData>{meta_escaped}</CurrentURIMetaData>",
        timeout=6.0,
    )
    _dlna_soap_call(
        control_url,
        "Play",
        "<InstanceID>0</InstanceID><Speed>1</Speed>",
        timeout=5.0,
    )


def _dlna_stop(control_url: str) -> None:
    if not control_url:
        return
    try:
        _dlna_soap_call(control_url, "Stop", "<InstanceID>0</InstanceID>", timeout=3.0)
    except Exception:
        pass


# ---------------------------------------------------------------------
# Supporto nativo Google Chromecast / Google TV (mDNS + CastV2 TLS :8009)
# ---------------------------------------------------------------------
_CAST_DEFAULT_RECEIVER_APP_ID = "CC1AD845"
_CAST_NS_CONN = "urn:x-cast:com.google.cast.tp.connection"
_CAST_NS_HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
_CAST_NS_RECEIVER = "urn:x-cast:com.google.cast.receiver"
_CAST_NS_MEDIA = "urn:x-cast:com.google.cast.media"


def _pb_encode_varint(value: int) -> bytes:
    out = bytearray()
    n = int(value)
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_decode_varint(buf: bytes, pos: int) -> Tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 63:
            break
    return result, pos


def _pb_encode_string(field_num: int, text: str) -> bytes:
    raw = text.encode("utf-8")
    return _pb_encode_varint((field_num << 3) | 2) + _pb_encode_varint(len(raw)) + raw


def _castv2_encode_msg(
    source_id: str,
    destination_id: str,
    namespace: str,
    payload: Dict[str, Any],
) -> bytes:
    body = (
        b"\x08\x00"  # protocol_version = CASTV2_1_0 (0)
        + _pb_encode_string(2, source_id)
        + _pb_encode_string(3, destination_id)
        + _pb_encode_string(4, namespace)
        + b"\x28\x00"  # payload_type = STRING (0)
        + _pb_encode_string(6, json.dumps(payload, separators=(",", ":")))
    )
    return struct.pack(">I", len(body)) + body


def _castv2_decode_msg(buf: bytes) -> Dict[str, Any]:
    pos = 0
    end = len(buf)
    out: Dict[str, Any] = {
        "source_id": "",
        "destination_id": "",
        "namespace": "",
        "payload": {},
    }
    while pos < end:
        tag, pos = _pb_decode_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            _, pos = _pb_decode_varint(buf, pos)
        elif wire_type == 2:
            ln, pos = _pb_decode_varint(buf, pos)
            chunk = buf[pos : pos + ln]
            pos += ln
            if field_num == 2:
                out["source_id"] = chunk.decode("utf-8", errors="replace")
            elif field_num == 3:
                out["destination_id"] = chunk.decode("utf-8", errors="replace")
            elif field_num == 4:
                out["namespace"] = chunk.decode("utf-8", errors="replace")
            elif field_num == 6:
                txt = chunk.decode("utf-8", errors="replace")
                try:
                    parsed = json.loads(txt)
                    if isinstance(parsed, dict):
                        out["payload"] = parsed
                except Exception:
                    out["payload"] = {}
        elif wire_type == 1:
            pos += 8
        elif wire_type == 5:
            pos += 4
        else:
            break
    return out


def _castv2_recv_exact(sock: ssl.SSLSocket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Connessione CastV2 chiusa dal Chromecast.")
        buf.extend(chunk)
    return bytes(buf)


def _castv2_read_msg(sock: ssl.SSLSocket) -> Dict[str, Any]:
    hdr = _castv2_recv_exact(sock, 4)
    (length,) = struct.unpack(">I", hdr)
    if length <= 0 or length > 2 * 1024 * 1024:
        raise ConnectionError(f"Frame CastV2 non valido ({length} byte).")
    body = _castv2_recv_exact(sock, length)
    return _castv2_decode_msg(body)


def _castv2_connect_tls(ip: str, port: int = 8009, timeout: float = 5.0) -> ssl.SSLSocket:
    raw = socket.create_connection((ip, int(port or 8009)), timeout=timeout)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    tls_sock = ctx.wrap_socket(raw, server_hostname=ip)
    tls_sock.settimeout(timeout)
    return tls_sock


def _chromecast_cast(
    ip: str,
    port: int,
    stream_url: str,
    title: str,
    mime_type: str,
    is_live: bool = False,
) -> Dict[str, str]:
    """Lancia il Default Media Receiver (CC1AD845) sul Chromecast e carica lo stream LAN."""
    sender_id = "sender-scena-0"
    sock = _castv2_connect_tls(ip, port, timeout=6.0)
    try:
        sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_CONN, {"type": "CONNECT", "origin": {}}))
        sock.sendall(
            _castv2_encode_msg(
                sender_id,
                "receiver-0",
                _CAST_NS_RECEIVER,
                {"type": "LAUNCH", "appId": _CAST_DEFAULT_RECEIVER_APP_ID, "requestId": 1},
            )
        )

        transport_id = ""
        session_id = ""
        deadline = time.time() + 12.0
        while time.time() < deadline:
            sock.settimeout(max(0.5, deadline - time.time()))
            msg = _castv2_read_msg(sock)
            ns = msg.get("namespace") or ""
            pl = msg.get("payload") or {}
            mtype = str(pl.get("type") or "")

            if ns == _CAST_NS_HEARTBEAT and mtype == "PING":
                sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_HEARTBEAT, {"type": "PONG"}))
                continue

            if ns == _CAST_NS_RECEIVER and mtype == "LAUNCH_ERROR":
                raise RuntimeError(f"Chromecast non ha avviato il player: {pl.get('reason') or 'LAUNCH_ERROR'}")

            if ns == _CAST_NS_RECEIVER and mtype == "RECEIVER_STATUS":
                apps = ((pl.get("status") or {}).get("applications") or [])
                for app_info in apps:
                    if isinstance(app_info, dict) and app_info.get("appId") == _CAST_DEFAULT_RECEIVER_APP_ID:
                        transport_id = str(app_info.get("transportId") or "")
                        session_id = str(app_info.get("sessionId") or transport_id)
                        if transport_id:
                            break
                if transport_id:
                    break

        if not transport_id:
            raise RuntimeError(
                f"Timeout avvio Default Media Receiver sul Chromecast ({ip}:{port}). "
                "Verifica che Chromecast e PC siano sulla stessa rete Wi-Fi."
            )

        sock.sendall(_castv2_encode_msg(sender_id, transport_id, _CAST_NS_CONN, {"type": "CONNECT", "origin": {}}))
        load_payload: Dict[str, Any] = {
            "type": "LOAD",
            "requestId": 2,
            "autoplay": True,
            "currentTime": 0,
            "media": {
                "contentId": stream_url,
                "streamType": "LIVE" if is_live else "BUFFERED",
                "contentType": mime_type or "application/x-mpegurl",
                "metadata": {
                    "metadataType": 0,
                    "title": title or "SCENA",
                },
            },
        }
        sock.sendall(_castv2_encode_msg(sender_id, transport_id, _CAST_NS_MEDIA, load_payload))

        load_deadline = time.time() + 8.0
        while time.time() < load_deadline:
            try:
                sock.settimeout(max(0.4, load_deadline - time.time()))
                msg = _castv2_read_msg(sock)
            except socket.timeout:
                break
            ns = msg.get("namespace") or ""
            pl = msg.get("payload") or {}
            mtype = str(pl.get("type") or "")
            if ns == _CAST_NS_HEARTBEAT and mtype == "PING":
                sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_HEARTBEAT, {"type": "PONG"}))
                continue
            if ns == _CAST_NS_MEDIA and mtype in ("LOAD_FAILED", "INVALID_REQUEST", "LOAD_CANCELLED"):
                reason = pl.get("detailedErrorCode") or pl.get("reason") or mtype
                raise RuntimeError(
                    f"Chromecast non riesce a riprodurre lo stream ({reason}). "
                    "Verifica che Windows Firewall consenta connessioni sulla rete privata LAN."
                )
            if ns == _CAST_NS_MEDIA and mtype == "MEDIA_STATUS":
                statuses = pl.get("status") or []
                if isinstance(statuses, list) and statuses:
                    break

        return {"transport_id": transport_id, "session_id": session_id}
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _chromecast_stop(ip: str, port: int = 8009, session_id: str = "") -> None:
    if not ip:
        return
    sender_id = "sender-scena-stop"
    try:
        sock = _castv2_connect_tls(ip, port, timeout=3.5)
    except Exception:
        return
    try:
        sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_CONN, {"type": "CONNECT", "origin": {}}))
        sid = str(session_id or "").strip()
        if not sid:
            sock.sendall(
                _castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_RECEIVER, {"type": "GET_STATUS", "requestId": 10})
            )
            deadline = time.time() + 2.5
            while time.time() < deadline:
                try:
                    msg = _castv2_read_msg(sock)
                except Exception:
                    break
                pl = msg.get("payload") or {}
                if msg.get("namespace") == _CAST_NS_RECEIVER and pl.get("type") == "RECEIVER_STATUS":
                    for app_info in ((pl.get("status") or {}).get("applications") or []):
                        if isinstance(app_info, dict) and app_info.get("sessionId"):
                            sid = str(app_info["sessionId"])
                            break
                    break
        stop_pl: Dict[str, Any] = {"type": "STOP", "requestId": 11}
        if sid:
            stop_pl["sessionId"] = sid
        sock.sendall(_castv2_encode_msg(sender_id, "receiver-0", _CAST_NS_RECEIVER, stop_pl))
        time.sleep(0.15)
    except Exception:
        pass
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _dns_read_name(pkt: bytes, offset: int) -> Tuple[str, int]:
    labels: List[str] = []
    pos = offset
    jumped = False
    end_pos = offset
    seen_ptrs: set[int] = set()
    while pos < len(pkt):
        length = pkt[pos]
        if length == 0:
            if not jumped:
                end_pos = pos + 1
            break
        if (length & 0xC0) == 0xC0:
            if pos + 1 >= len(pkt):
                break
            ptr = ((length & 0x3F) << 8) | pkt[pos + 1]
            if ptr in seen_ptrs or ptr >= len(pkt):
                break
            seen_ptrs.add(ptr)
            if not jumped:
                end_pos = pos + 2
                jumped = True
            pos = ptr
        else:
            pos += 1
            labels.append(pkt[pos : pos + length].decode("utf-8", errors="replace"))
            pos += length
            if not jumped:
                end_pos = pos
    return ".".join(labels), end_pos


def _build_mdns_ptr_query(service_name: str, unicast: bool = True) -> bytes:
    header = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0)
    qname = b"".join(
        bytes([len(part)]) + part.encode("ascii")
        for part in service_name.strip(".").split(".")
        if part
    ) + b"\x00"
    qclass = 0x8001 if unicast else 0x0001
    return header + qname + struct.pack(">HH", 12, qclass)


def _fetch_chromecast_eureka_info(ip: str, timeout: float = 0.7) -> Tuple[str, str]:
    """Interroga /setup/eureka_info (:8008 HTTP o :8443 HTTPS) per nome e modello del Chromecast."""
    for url, verify in (
        (f"http://{ip}:8008/setup/eureka_info?options=detail", True),
        (f"https://{ip}:8443/setup/eureka_info?options=detail", False),
    ):
        try:
            r = requests.get(url, timeout=timeout, verify=verify)
            if r.status_code == 200 and r.content:
                data = r.json()
                if isinstance(data, dict):
                    name = str(data.get("name") or "").strip()
                    detail = data.get("detail") if isinstance(data.get("detail"), dict) else {}
                    model = str(detail.get("model_name") or data.get("model_name") or "Chromecast").strip()
                    if name or model:
                        return name, model
        except Exception:
            continue
    return "", ""


def _discover_chromecasts_mdns(timeout: float = 1.4, lan_ip: str = "") -> List[Dict[str, Any]]:
    """Scopre dispositivi Chromecast / Google TV / Android TV Cast via mDNS (_googlecast._tcp.local.)."""
    services: Dict[str, Dict[str, Any]] = {}
    host_ips: Dict[str, str] = {}

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        if lan_ip and not lan_ip.startswith("127."):
            try:
                sock.bind((lan_ip, 0))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lan_ip))
            except Exception:
                pass
        sock.settimeout(0.25)
        for unicast in (True, False):
            try:
                sock.sendto(_build_mdns_ptr_query("_googlecast._tcp.local", unicast=unicast), ("224.0.0.251", 5353))
            except Exception:
                pass

        deadline = time.time() + max(0.6, min(2.5, float(timeout)))
        while time.time() < deadline:
            try:
                pkt, addr = sock.recvfrom(8192)
            except socket.timeout:
                continue
            except Exception:
                break
            if len(pkt) < 12:
                continue
            src_ip = addr[0]
            _, _, qdcount, ancount, nscount, arcount = struct.unpack(">HHHHHH", pkt[:12])
            pos = 12
            for _ in range(qdcount):
                _, pos = _dns_read_name(pkt, pos)
                pos += 4
            for _ in range(ancount + nscount + arcount):
                if pos >= len(pkt):
                    break
                rname, pos = _dns_read_name(pkt, pos)
                if pos + 10 > len(pkt):
                    break
                rtype, _rclass, _ttl, rdlen = struct.unpack(">HHIH", pkt[pos : pos + 10])
                pos += 10
                rdata_start = pos
                rdata_end = min(len(pkt), pos + rdlen)
                pos = rdata_end

                rname_low = rname.lower()
                if rtype == 1 and rdlen == 4:  # A record
                    ip_str = socket.inet_ntoa(pkt[rdata_start : rdata_start + 4])
                    host_ips[rname_low] = ip_str
                elif rtype == 12 and "_googlecast._tcp.local" in rname_low:  # PTR
                    target, _ = _dns_read_name(pkt, rdata_start)
                    t_low = target.lower()
                    ent = services.setdefault(t_low, {"fallback_ip": src_ip, "port": 8009, "txt": {}})
                    ent["fallback_ip"] = ent.get("fallback_ip") or src_ip
                elif rtype == 33 and "_googlecast._tcp.local" in rname_low and rdlen >= 6:  # SRV
                    _prio, _weight, srv_port = struct.unpack(">HHH", pkt[rdata_start : rdata_start + 6])
                    target_host, _ = _dns_read_name(pkt, rdata_start + 6)
                    ent = services.setdefault(rname_low, {"fallback_ip": src_ip, "port": 8009, "txt": {}})
                    ent["port"] = int(srv_port or 8009)
                    ent["host"] = target_host.lower()
                    ent["fallback_ip"] = src_ip
                elif rtype == 16 and "_googlecast._tcp.local" in rname_low:  # TXT
                    ent = services.setdefault(rname_low, {"fallback_ip": src_ip, "port": 8009, "txt": {}})
                    txt_map = ent.setdefault("txt", {})
                    tpos = rdata_start
                    while tpos < rdata_end:
                        tlen = pkt[tpos]
                        tpos += 1
                        if tlen == 0 or tpos + tlen > rdata_end:
                            break
                        kv = pkt[tpos : tpos + tlen].decode("utf-8", errors="replace")
                        tpos += tlen
                        if "=" in kv:
                            k, v = kv.split("=", 1)
                            txt_map[k] = v
    finally:
        try:
            sock.close()
        except Exception:
            pass

    results: List[Dict[str, Any]] = []
    seen_ips: set[str] = set()
    for srv_name, info in services.items():
        ip = host_ips.get(str(info.get("host") or "")) or str(info.get("fallback_ip") or "")
        if not ip or ip in seen_ips:
            continue
        seen_ips.add(ip)
        txt = info.get("txt") or {}
        fn = str(txt.get("fn") or "").strip()
        md = str(txt.get("md") or "").strip()
        ca_val = -1
        try:
            if "ca" in txt:
                ca_val = int(str(txt["ca"]))
        except Exception:
            ca_val = -1
        is_video = (ca_val < 0) or bool(ca_val & 1)
        if not fn:
            e_name, e_model = _fetch_chromecast_eureka_info(ip, timeout=0.6)
            fn = e_name or srv_name.split("._googlecast", 1)[0] or f"Chromecast ({ip})"
            if not md and e_model:
                md = e_model
        model_label = md or "Chromecast"
        if not is_video and "audio" not in model_label.lower():
            model_label = f"{model_label} (Audio)"
        results.append({
            "id": f"chromecast:{ip}",
            "name": fn,
            "model": f"{model_label} • Google Cast",
            "kind": "chromecast",
            "ip": ip,
            "port": int(info.get("port") or 8009),
            "control_url": "",
            "video_capable": is_video,
        })
    return results


class CastManager:
    """Gestore trasmissione globale SCENA (LAN relay + SSDP/DLNA + Fire TV Stick / Kodi)."""

    def __init__(self, local_backend_base_fn: Any, local_backend_token: str) -> None:
        self._local_backend_base_fn = local_backend_base_fn
        self._local_backend_token = local_backend_token
        self._lock = threading.Lock()
        self._relay_server: Optional[_DaemonLanServer] = None
        self._relay_port: int = 0
        self._active_stream: Optional[Dict[str, Any]] = None
        self._active_session: Optional[Dict[str, Any]] = None
        self._adb_key_path = str(DATA_DIR / "scena_adb_key.json")
        self._firestick_mod: Any = None

    def _ensure_firestick_mod(self) -> Any:
        if self._firestick_mod is None:
            try:
                from . import firestick_cast  # type: ignore
                self._firestick_mod = firestick_cast
            except Exception:
                ensure_vendor_paths()
                import firestick_cast  # type: ignore
                self._firestick_mod = firestick_cast
        return self._firestick_mod

    def _ensure_relay(self) -> int:
        with self._lock:
            if self._relay_server is not None and self._relay_port > 0:
                return self._relay_port

            mgr = self

            class RelayHandler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def _cors(self) -> None:
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Allow-Headers", "Range, Origin, Accept")
                    self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
                    self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Range, Accept-Ranges")

                def do_OPTIONS(self) -> None:
                    self.send_response(204)
                    self._cors()
                    self.send_header("Content-Length", "0")
                    self.end_headers()

                def _get_stream_if_valid(self, sid: str) -> Optional[Dict[str, Any]]:
                    with mgr._lock:
                        st = mgr._active_stream
                    if not st or st.get("sid") != sid:
                        return None
                    return st

                def _resolve_upstream(self, raw_url: str, st: Dict[str, Any]) -> tuple[str, Dict[str, str]]:
                    u = str(raw_url or "").strip()
                    hdrs = {"User-Agent": _BROWSER_UA}
                    if st.get("referer"):
                        hdrs["Referer"] = str(st["referer"])
                    if st.get("origin"):
                        hdrs["Origin"] = str(st["origin"])

                    # Se l'URL punta al backend locale SCENA (127.0.0.1), estrai l'URL upstream reale o inoltra con token locale
                    pu = urllib.parse.urlsplit(u)
                    if pu.hostname in ("127.0.0.1", "localhost"):
                        qs = urllib.parse.parse_qs(pu.query)
                        if pu.path in ("/api/v1/proxy/hls", "/api/v1/proxy/media") and qs.get("url"):
                            real_u = qs["url"][0]
                            if qs.get("referer") and qs["referer"][0]:
                                hdrs["Referer"] = qs["referer"][0]
                            if qs.get("origin") and qs["origin"][0]:
                                hdrs["Origin"] = qs["origin"][0]
                            return real_u, hdrs
                        # Altri proxy locali (es. Twixy / VAZN locale): mantieni locale
                        return u, {"User-Agent": _BROWSER_UA}
                    return u, hdrs

                def _proxy_binary(self, target_url: str, hdrs: Dict[str, str], head_only: bool = False) -> None:
                    req_hdrs = dict(hdrs)
                    rng = self.headers.get("Range")
                    if rng:
                        req_hdrs["Range"] = rng
                    r = requests.get(target_url, headers=req_hdrs, stream=True, timeout=25)
                    try:
                        self.send_response(r.status_code)
                        self._cors()
                        ct = r.headers.get("Content-Type", "application/octet-stream")
                        self.send_header("Content-Type", ct)
                        if r.headers.get("Content-Length"):
                            self.send_header("Content-Length", r.headers["Content-Length"])
                        if r.headers.get("Content-Range"):
                            self.send_header("Content-Range", r.headers["Content-Range"])
                        self.send_header("Accept-Ranges", r.headers.get("Accept-Ranges", "bytes"))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        if not head_only:
                            for chunk in r.iter_content(chunk_size=65536):
                                if chunk:
                                    self.wfile.write(chunk)
                    finally:
                        r.close()

                def _handle_request(self, head_only: bool = False) -> None:
                    parsed = urllib.parse.urlsplit(self.path)
                    parts = [p for p in parsed.path.split("/") if p]
                    qs = urllib.parse.parse_qs(parsed.query)

                    if len(parts) < 3 or parts[0] != "cast":
                        self.send_response(404)
                        self._cors()
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return

                    sid = parts[1]
                    action = parts[2]
                    st = self._get_stream_if_valid(sid)
                    if not st:
                        self.send_response(404)
                        self._cors()
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return

                    host_hdr = self.headers.get("Host") or f"{_detect_lan_ip()}:{mgr._relay_port}"
                    base_lan = f"http://{host_hdr}/cast/{sid}"

                    try:
                        if action == "player":
                            st_type = str(st.get("stream_type") or "hls").lower()
                            stream_lan = (
                                f"{base_lan}/stream.m3u8"
                                if st_type == "hls"
                                else f"{base_lan}/media"
                            )
                            audio_lan = f"{base_lan}/audio" if st.get("audio_url") else ""
                            page = _build_scena_cast_player_html(
                                stream_url=stream_lan,
                                title=str(st.get("title") or "SCENA"),
                                source_label=str(st.get("source") or "SCENA"),
                                stream_type=st_type,
                                is_live=bool(st.get("is_live")),
                                audio_url=audio_lan,
                                embed_url=str(st.get("embed_url") or ""),
                            ).encode("utf-8")
                            self.send_response(200)
                            self._cors()
                            self.send_header("Content-Type", "text/html; charset=utf-8")
                            self.send_header("Content-Length", str(len(page)))
                            self.send_header("Cache-Control", "no-store")
                            self.end_headers()
                            if not head_only:
                                self.wfile.write(page)
                            return

                        if action in ("stream.m3u8", "hls"):
                            raw_u = (qs.get("url") or [st.get("playback_url") or ""])[0]
                            upstream_u, hdrs = self._resolve_upstream(raw_u, st)
                            r = requests.get(upstream_u, headers=hdrs, timeout=18)
                            r.raise_for_status()
                            ct = r.headers.get("Content-Type", "")
                            is_m3u8 = (
                                "mpegurl" in ct.lower()
                                or upstream_u.split("?")[0].lower().endswith(".m3u8")
                                or r.text.lstrip().startswith("#EXTM3U")
                            )
                            if is_m3u8:
                                ref = hdrs.get("Referer", "")
                                orig = hdrs.get("Origin", "")

                                def _mk_proxy(abs_url: str, is_playlist: bool) -> str:
                                    sub = "hls" if is_playlist else "seg"
                                    return f"{base_lan}/{sub}?" + urllib.parse.urlencode({
                                        "url": abs_url,
                                        "referer": ref,
                                        "origin": orig,
                                    })

                                rewritten = _rewrite_m3u8_lan(r.text, r.url or upstream_u, _mk_proxy).encode("utf-8")
                                self.send_response(200)
                                self._cors()
                                self.send_header("Content-Type", "application/vnd.apple.mpegurl; charset=utf-8")
                                self.send_header("Content-Length", str(len(rewritten)))
                                self.send_header("Cache-Control", "no-store")
                                self.end_headers()
                                if not head_only:
                                    self.wfile.write(rewritten)
                                return

                            body = r.content
                            self.send_response(200)
                            self._cors()
                            self.send_header("Content-Type", ct or "application/octet-stream")
                            self.send_header("Content-Length", str(len(body)))
                            self.end_headers()
                            if not head_only:
                                self.wfile.write(body)
                            return

                        if action == "seg":
                            raw_u = (qs.get("url") or [""])[0]
                            ref = (qs.get("referer") or [""])[0]
                            orig = (qs.get("origin") or [""])[0]
                            upstream_u, hdrs = self._resolve_upstream(raw_u, st)
                            if ref:
                                hdrs["Referer"] = ref
                            if orig:
                                hdrs["Origin"] = orig
                            self._proxy_binary(upstream_u, hdrs, head_only=head_only)
                            return

                        if action == "media":
                            raw_u = str(st.get("playback_url") or "")
                            upstream_u, hdrs = self._resolve_upstream(raw_u, st)
                            self._proxy_binary(upstream_u, hdrs, head_only=head_only)
                            return

                        if action == "audio":
                            raw_u = str(st.get("audio_url") or "")
                            upstream_u, hdrs = self._resolve_upstream(raw_u, st)
                            self._proxy_binary(upstream_u, hdrs, head_only=head_only)
                            return

                        self.send_response(404)
                        self._cors()
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass
                    except Exception:
                        try:
                            self.send_response(502)
                            self._cors()
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                        except Exception:
                            pass

                def do_GET(self) -> None:
                    self._handle_request(head_only=False)

                def do_HEAD(self) -> None:
                    self._handle_request(head_only=True)

                def log_message(self, format: str, *args: Any) -> None:
                    pass

            srv = _DaemonLanServer(("0.0.0.0", 0), RelayHandler)
            self._relay_server = srv
            self._relay_port = int(srv.server_address[1])
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            return self._relay_port

    def _saved_manual_devices(self) -> List[Dict[str, Any]]:
        cfg = load_local_config()
        raw = cfg.get("cast_manual_devices")
        if isinstance(raw, list):
            return [d for d in raw if isinstance(d, dict) and d.get("ip")]
        return []

    def add_manual_device(self, name: str, ip: str, port: int = 5555) -> Dict[str, Any]:
        clean_ip = str(ip or "").strip()
        if not clean_ip:
            raise ValueError("Inserisci un indirizzo IP valido (es. 192.168.1.50).")
        clean_port = int(port or 5555)
        is_cc = clean_port == 8009
        kind = "chromecast" if is_cc else "firestick"
        if is_cc:
            model_txt = "Manuale (Chromecast)"
            default_name = f"Chromecast ({clean_ip})"
        elif clean_port == 8080:
            model_txt = "Manuale (Kodi)"
            default_name = f"Kodi ({clean_ip})"
        else:
            model_txt = "Manuale (ADB Wi-Fi)"
            default_name = f"TV / Firestick ({clean_ip})"
        clean_name = str(name or "").strip() or default_name
        cfg = load_local_config()
        devs = [d for d in self._saved_manual_devices() if d.get("ip") != clean_ip]
        entry = {
            "id": f"{kind}:{clean_ip}",
            "name": clean_name,
            "model": model_txt,
            "kind": kind,
            "ip": clean_ip,
            "port": clean_port,
            "control_url": "",
            "manual": True,
        }
        devs.insert(0, entry)
        cfg["cast_manual_devices"] = devs[:16]
        save_local_config(cfg)
        return {"ok": True, "device": entry, "devices": devs}

    def remove_manual_device(self, ip: str) -> Dict[str, Any]:
        clean_ip = str(ip or "").strip()
        cfg = load_local_config()
        devs = [d for d in self._saved_manual_devices() if d.get("ip") != clean_ip]
        cfg["cast_manual_devices"] = devs
        save_local_config(cfg)
        return {"ok": True, "devices": devs}

    def discover_devices(self, timeout: float = 2.2) -> Dict[str, Any]:
        """Scansiona la rete LAN cercando Chromecast, Smart TV DLNA, Fire TV Stick / Android TV (ADB :5555) e Kodi (:8080)."""
        fmod = None
        try:
            fmod = self._ensure_firestick_mod()
        except Exception:
            fmod = None
        lan_ip = _detect_lan_ip()
        devices_by_id: Dict[str, Dict[str, Any]] = {}
        seen_ips: set[str] = set()
        chromecast_ips: set[str] = set()

        # 0) Discovery Chromecast / Google TV / Cast built-in via mDNS (_googlecast._tcp.local.) in parallelo
        cc_future_res: List[Dict[str, Any]] = []

        def _run_mdns() -> None:
            try:
                cc_future_res.extend(_discover_chromecasts_mdns(timeout=min(1.8, float(timeout)), lan_ip=lan_ip))
            except Exception:
                pass

        mdns_thread = threading.Thread(target=_run_mdns, daemon=True)
        mdns_thread.start()

        # 1) SSDP M-SEARCH (DLNA AVTransport + DIAL / Amazon Fire TV)
        locations: Dict[str, tuple[str, str]] = {}
        targets = (
            "urn:schemas-upnp-org:service:AVTransport:1",
            "urn:dial-multiscreen-org:service:dial:1",
            "ssdp:all",
        )
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            if lan_ip and not lan_ip.startswith("127."):
                try:
                    sock.bind((lan_ip, 0))
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lan_ip))
                except Exception:
                    pass
            sock.settimeout(0.35)
            for st in targets:
                msg = (
                    "M-SEARCH * HTTP/1.1\r\n"
                    "HOST: 239.255.255.250:1900\r\n"
                    'MAN: "ssdp:discover"\r\n'
                    "MX: 1\r\n"
                    f"ST: {st}\r\n\r\n"
                ).encode("ascii")
                try:
                    sock.sendto(msg, ("239.255.255.250", 1900))
                except Exception:
                    pass

            deadline = time.time() + max(0.8, min(3.5, float(timeout)))
            while time.time() < deadline:
                try:
                    data, addr = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except Exception:
                    break
                text = data.decode("utf-8", errors="replace")
                loc = ""
                for line in text.splitlines():
                    if line.lower().startswith("location:"):
                        loc = line.split(":", 1)[1].strip()
                        break
                if loc and loc not in locations:
                    locations[loc] = (addr[0], text)
        finally:
            try:
                sock.close()
            except Exception:
                pass

        for loc, (src_ip, hdrs_txt) in list(locations.items())[:24]:
            try:
                r = requests.get(loc, timeout=1.2)
                if r.status_code != 200:
                    continue
                if fmod is not None:
                    dlna_dev, fire_dev = fmod.parse_ssdp_device_xml(r.text, loc, src_ip, hdrs_txt)
                    if dlna_dev:
                        devices_by_id[dlna_dev["id"]] = dlna_dev
                        if dlna_dev.get("ip"):
                            seen_ips.add(dlna_dev["ip"])
                    if fire_dev:
                        devices_by_id[fire_dev["id"]] = fire_dev
                        if fire_dev.get("ip"):
                            seen_ips.add(fire_dev["ip"])
                # DIAL di Chromecast / Google TV / Android TV Cast
                low_xml = (r.text + " " + hdrs_txt).lower()
                if ("chromecast" in low_xml or "eureka" in low_xml or "google cast" in low_xml) and src_ip:
                    can_cc = fmod.probe_tcp_port(src_ip, 8009, timeout=0.35) if fmod is not None else True
                    if src_ip not in chromecast_ips and can_cc:
                        e_name, e_model = _fetch_chromecast_eureka_info(src_ip, timeout=0.6)
                        devices_by_id[f"chromecast:{src_ip}"] = {
                            "id": f"chromecast:{src_ip}",
                            "name": e_name or f"Chromecast ({src_ip})",
                            "model": f"{e_model or 'Chromecast'} • Google Cast",
                            "kind": "chromecast",
                            "ip": src_ip,
                            "port": 8009,
                            "control_url": "",
                        }
                        chromecast_ips.add(src_ip)
                        seen_ips.add(src_ip)
            except Exception:
                continue

        mdns_thread.join(timeout=1.2)
        for cc in cc_future_res:
            devices_by_id[cc["id"]] = cc
            if cc.get("ip"):
                chromecast_ips.add(cc["ip"])
                seen_ips.add(cc["ip"])

        # 2) Dispositivi manuali salvati: SEMPRE inclusi in lista anche se spenti/in standby
        saved = self._saved_manual_devices()
        saved_fire: List[Dict[str, Any]] = []
        for d in saved:
            ip = str(d.get("ip") or "").strip()
            if not ip:
                continue
            port_val = int(d.get("port") or 5555)
            if str(d.get("kind") or "") == "chromecast" or port_val == 8009:
                devices_by_id[f"chromecast:{ip}"] = {
                    **d,
                    "id": f"chromecast:{ip}",
                    "kind": "chromecast",
                    "port": port_val or 8009,
                    "manual": True,
                }
                chromecast_ips.add(ip)
                seen_ips.add(ip)
            else:
                entry = {
                    **d,
                    "id": str(d.get("id") or f"firestick:{ip}"),
                    "kind": str(d.get("kind") or "firestick"),
                    "port": port_val,
                    "manual": True,
                }
                devices_by_id[entry["id"]] = entry
                seen_ips.add(ip)
                saved_fire.append(entry)

        # Fallback ARP su porta 8009 per Chromecast (utile se mDNS multicast è bloccato dal router)
        if fmod is not None:
            try:
                arp_ips = [ip for ip in fmod.arp_neighbor_ips(max_hosts=64) if ip not in chromecast_ips]
                if arp_ips:
                    def _probe_cc(cand_ip: str) -> Optional[Dict[str, Any]]:
                        if not fmod.probe_tcp_port(cand_ip, 8009, timeout=0.28):
                            return None
                        e_name, e_model = _fetch_chromecast_eureka_info(cand_ip, timeout=0.6)
                        return {
                            "id": f"chromecast:{cand_ip}",
                            "name": e_name or f"Chromecast ({cand_ip})",
                            "model": f"{e_model or 'Chromecast'} • Google Cast",
                            "kind": "chromecast",
                            "ip": cand_ip,
                            "port": 8009,
                            "control_url": "",
                        }

                    with ThreadPoolExecutor(max_workers=min(20, len(arp_ips))) as pool:
                        for item in pool.map(_probe_cc, arp_ips):
                            if item is not None:
                                devices_by_id[item["id"]] = item
                                chromecast_ips.add(item["ip"])
                                seen_ips.add(item["ip"])
            except Exception:
                pass

            try:
                fire_cands = fmod.scan_firestick_candidates(existing_ips=seen_ips, saved_devices=saved_fire, timeout=0.35)
                for d in fire_cands:
                    devices_by_id[d["id"]] = d
            except Exception:
                pass

        kind_order = {"chromecast": 0, "dlna": 1, "firestick": 2}
        devices = list(devices_by_id.values())
        devices.sort(key=lambda d: (kind_order.get(str(d.get("kind") or ""), 3), str(d.get("name") or "").lower()))
        return {
            "ok": True,
            "lan_ip": lan_ip,
            "devices": devices,
            "active_session": self._active_session,
        }

    def prepare_stream(self, media: Dict[str, Any], target_ip: str = "") -> Dict[str, Any]:
        """Prepara gli URL LAN del relay per il contenuto attualmente in riproduzione."""
        playback_url = str(media.get("playback_url") or "").strip()
        embed_url = str(media.get("embed_url") or "").strip()
        stream_type = str(media.get("stream_type") or "hls").lower()
        if not playback_url and not embed_url:
            raise ValueError("Nessun flusso media attivo da trasmettere.")

        port = self._ensure_relay()
        lan_ip = _detect_lan_ip(target_ip)
        sid = secrets.token_urlsafe(8)
        st_obj = {
            "sid": sid,
            "source": str(media.get("source") or "scena"),
            "title": str(media.get("title") or "SCENA"),
            "stream_type": stream_type,
            "playback_url": playback_url,
            "audio_url": str(media.get("audio_url") or ""),
            "embed_url": embed_url,
            "is_live": bool(media.get("is_live", False)),
            "referer": str(media.get("referer") or ""),
            "origin": str(media.get("origin") or ""),
            "created_at": time.time(),
        }
        with self._lock:
            self._active_stream = st_obj

        base = f"http://{lan_ip}:{port}/cast/{sid}"
        stream_lan_url = f"{base}/stream.m3u8" if stream_type == "hls" else f"{base}/media"
        player_page_url = f"{base}/player"
        return {
            "ok": True,
            "sid": sid,
            "lan_ip": lan_ip,
            "relay_port": port,
            "stream_url": stream_lan_url,
            "player_page_url": player_page_url,
            "stream_type": stream_type,
        }

    def start_cast(self, device: Dict[str, Any], media: Dict[str, Any]) -> Dict[str, Any]:
        """Trasmette il contenuto attivo al dispositivo selezionato (Chromecast, DLNA TV, Firestick/Android TV, Kodi)."""
        if not isinstance(device, dict):
            raise ValueError("Dispositivo di destinazione non valido.")
        kind = str(device.get("kind") or "firestick").lower()
        ip = str(device.get("ip") or "").strip()
        default_port = 8009 if kind == "chromecast" else (5555 if kind == "firestick" else 80)
        port = int(device.get("port") or default_port)
        name = str(device.get("name") or ip or "TV")
        ctrl_url = str(device.get("control_url") or "").strip()

        prep = self.prepare_stream(media, target_ip=ip)
        stream_url = prep["stream_url"]
        player_page_url = prep["player_page_url"]
        st_type = prep["stream_type"]
        title = str(media.get("title") or "SCENA")
        mime = "application/x-mpegurl" if st_type == "hls" else "video/mp4"

        if kind == "chromecast":
            if not ip:
                raise ValueError("Indirizzo IP Chromecast mancante.")
            if st_type == "embed":
                raise ValueError(
                    "Questo video YouTube è in modalità Embed iframe e non può essere inviato via CastV2 diretto."
                )
            cc_res = _chromecast_cast(
                ip=ip,
                port=port,
                stream_url=stream_url,
                title=title,
                mime_type=mime,
                is_live=bool(media.get("is_live", False)),
            )
            session = {
                "active": True,
                "kind": "chromecast",
                "mode": "castv2",
                "device_name": name,
                "ip": ip,
                "port": port,
                "session_id": cc_res.get("session_id", ""),
                "transport_id": cc_res.get("transport_id", ""),
                "player_label": "Chromecast (Google Cast)",
                "title": title,
                "source": str(media.get("source") or ""),
                "stream_url": stream_url,
                "player_page_url": player_page_url,
            }
        elif kind == "dlna":
            if not ctrl_url:
                raise ValueError("URL di controllo DLNA mancante per questa Smart TV.")
            if st_type == "embed":
                raise ValueError(
                    "Questo video YouTube è in modalità Embed iframe e non è supportato da DLNA diretto. "
                    "Apri il link TV nel browser della Smart TV oppure usa una Firestick/Android TV."
                )
            _dlna_cast(ctrl_url, stream_url, title, mime)
            session = {
                "active": True,
                "kind": "dlna",
                "mode": "dlna",
                "device_name": name,
                "ip": ip,
                "port": port,
                "control_url": ctrl_url,
                "player_label": "Smart TV (DLNA)",
                "title": title,
                "source": str(media.get("source") or ""),
                "stream_url": stream_url,
                "player_page_url": player_page_url,
            }
        else:
            fmod = self._ensure_firestick_mod()
            # Per YouTube split/embed su Firestick usa la pagina player Silk/Chrome che gestisce audio+video
            launch_stream = player_page_url if st_type in ("split", "embed") else stream_url
            res = fmod.cast_to_firestick(
                ip=ip,
                port=port,
                stream_url=launch_stream,
                player_page_url=player_page_url,
                content_type=mime,
                title=title,
                key_path=self._adb_key_path,
            )
            session = {
                "active": True,
                "kind": "firestick",
                "mode": res.get("mode", "adb"),
                "device_name": name,
                "ip": ip,
                "port": res.get("port", port),
                "package": res.get("package", ""),
                "player_label": res.get("label", "Fire TV"),
                "title": title,
                "source": str(media.get("source") or ""),
                "stream_url": stream_url,
                "player_page_url": player_page_url,
            }

        with self._lock:
            self._active_session = session
        return {"ok": True, "session": session}

    def stop_cast(self) -> Dict[str, Any]:
        with self._lock:
            sess = self._active_session
            self._active_session = None
        if isinstance(sess, dict):
            if sess.get("kind") == "chromecast":
                _chromecast_stop(
                    str(sess.get("ip") or ""),
                    int(sess.get("port") or 8009),
                    str(sess.get("session_id") or ""),
                )
            elif sess.get("kind") == "dlna":
                _dlna_stop(str(sess.get("control_url") or ""))
            else:
                try:
                    fmod = self._ensure_firestick_mod()
                    fmod.stop_firestick_cast(sess, key_path=self._adb_key_path)
                except Exception:
                    pass
        return {"ok": True, "session": None}

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            sess = self._active_session
            st = self._active_stream
        return {
            "ok": True,
            "lan_ip": _detect_lan_ip(),
            "relay_port": self._relay_port,
            "session": sess,
            "prepared": bool(st),
        }

    def shutdown(self) -> None:
        try:
            self.stop_cast()
        except Exception:
            pass
        with self._lock:
            srv = self._relay_server
            self._relay_server = None
            self._relay_port = 0
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
```

## FILE: backend/config.py
```python
"""Configurazione locale (git-ignored), pin Python 3.12 e caricamento isolato di vendor/."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

IS_FROZEN = bool(getattr(sys, "frozen", False))
if IS_FROZEN:
    _EXE_DIR = Path(sys.executable).resolve().parent
    PROJECT_ROOT = Path(getattr(sys, "_MEIPASS", _EXE_DIR))
else:
    _EXE_DIR = Path(__file__).resolve().parent.parent
    PROJECT_ROOT = _EXE_DIR

_env_res = os.environ.get("SCENA_RESOURCES_DIR", "").strip()
if _env_res:
    RESOURCES_DIR = Path(_env_res)
elif IS_FROZEN:
    # In Electron packaged: resources/backend/scena_backend/scena_backend.exe -> resources/
    RESOURCES_DIR = _EXE_DIR.parent.parent if _EXE_DIR.parent.name.lower() == "backend" else _EXE_DIR.parent
else:
    RESOURCES_DIR = PROJECT_ROOT

VENDOR_DIR = (RESOURCES_DIR / "vendor") if (RESOURCES_DIR / "vendor").is_dir() else (PROJECT_ROOT / "vendor")
VENDOR_TWIXY_DIR = VENDOR_DIR / "twixy"
VENDOR_VAZN_DIR = VENDOR_DIR / "vazn"

_env_data = os.environ.get("SCENA_DATA_DIR", "").strip()
if _env_data:
    DATA_DIR = Path(_env_data)
elif IS_FROZEN:
    DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "SCENA" / "data"
else:
    DATA_DIR = PROJECT_ROOT / "data"

_env_cfg = os.environ.get("SCENA_CONFIG_PATH", "").strip()
if _env_cfg:
    LOCAL_CONFIG_PATH = Path(_env_cfg)
elif IS_FROZEN:
    LOCAL_CONFIG_PATH = DATA_DIR.parent / "config.local.json"
else:
    LOCAL_CONFIG_PATH = PROJECT_ROOT / "config.local.json"

_env_mods = os.environ.get("SCENA_MODULES_DIR", "").strip()
if _env_mods:
    MODULES_DIR = Path(_env_mods)
elif IS_FROZEN:
    MODULES_DIR = DATA_DIR.parent / "modules"
else:
    MODULES_DIR = DATA_DIR / "modules"

CORE_VERSION = os.environ.get("SCENA_CORE_VERSION", "").strip() or "0.1.1"
WATCHPARTY_PROTOCOL = 1
DEFAULT_CATALOG_URL = "https://github.com/gblandino04-code/SCENA/releases/latest/download/index.json"
DEFAULT_WP_LINK_BASE_URL = "https://gblandino04-code.github.io/SCENA/join.html"

DEFAULT_HISTORY_ENABLED: Dict[str, bool] = {
    "youtube": True,
    "twitch": True,
    "anime": True,
    "movies_tv": True,
    "sport": True,
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "theme": "dark",
    "streaming_community_domain": "streamingcommunityz.racing",
    "streaming_community_override": "",
    "streaming_community_domain_checked_at": 0,
    "watch_party_nickname": "Utente",
    "watch_party_custom_broker": "",
    "watch_party_link_base_url": DEFAULT_WP_LINK_BASE_URL,
    "store_catalog_url": "",
    "store_channel": "stable",
    "store_seen_apps": [],
    "history_enabled": dict(DEFAULT_HISTORY_ENABLED),
    "twitch_oauth_token": "",
    "twitch_refresh_token": "",
    "twitch_client_id": "",
    "twitch_username": "",
    "twitch_display_name": "",
    "twitch_user_id": "",
    "twitch_avatar_url": "",
    "twitch_favorites": [],
    "twitch_stream_mode": "direct_embed",
    "twitch_stream_mode_user_set": False,
    "twitch_default_quality": "",
    "twitch_ad_stripper_enabled": True,
    "twitch_chat_show_timestamps": False,
    "twitch_chat_show_badges": True,
    "twitch_chat_enable_third_party_emotes": True,
    "twitch_chat_font_size": 13,
    "bookmarks_check_interval_min": 15,
}


def assert_python_312() -> str:
    """Verifica che il runtime sia Python 3.12 (richiesto da vendor/twixy/xtra_gui_core.pyc)."""
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError(
            f"SCENA richiede Python 3.12 (trovato {sys.version_info.major}.{sys.version_info.minor}). "
            "Il modulo vendor/twixy/xtra_gui_core.pyc è compilato per Python 3.12."
        )
    return f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"


def ensure_vendor_paths() -> None:
    """Aggiunge esclusivamente vendor/twixy e vendor/vazn interni al progetto SCENA."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    for p in (VENDOR_TWIXY_DIR, VENDOR_VAZN_DIR):
        sp = str(p)
        if p.is_dir() and sp not in sys.path:
            sys.path.insert(0, sp)


def load_local_config() -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if LOCAL_CONFIG_PATH.is_file():
        try:
            raw = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    if not isinstance(cfg.get("twitch_favorites"), list):
        cfg["twitch_favorites"] = []
    raw_he = cfg.get("history_enabled")
    merged_he = dict(DEFAULT_HISTORY_ENABLED)
    if isinstance(raw_he, dict):
        for k, v in raw_he.items():
            merged_he[str(k).strip().lower()] = bool(v)
    cfg["history_enabled"] = merged_he
    if not cfg.get("twitch_stream_mode_user_set") and cfg.get("twitch_stream_mode") == "proxy_first":
        cfg["twitch_stream_mode"] = "direct_embed"
    return cfg


def save_local_config(cfg: Dict[str, Any]) -> None:
    merged = dict(DEFAULT_CONFIG)
    merged.update(cfg or {})
    LOCAL_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = LOCAL_CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, LOCAL_CONFIG_PATH)


def api_error(error_code: str, message: str, retryable: bool = True, details: Any = None) -> Dict[str, Any]:
    """Formato di errore uniforme per servizi di terzi (mai schermata vuota in UI)."""
    out: Dict[str, Any] = {
        "ok": False,
        "error_code": str(error_code),
        "message": str(message),
        "retryable": bool(retryable),
    }
    if details is not None:
        out["details"] = details
    return out
```

## FILE: backend/firestick_cast.py
```python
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

    for pkg, label in FIRESTICK_NATIVE_PLAYERS:
        if pkg in pkgs:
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
```

## FILE: backend/headless_stubs.py
```python
"""Stub headless sicuri per moduli vendor legacy che importano vlc/tkinter/customtkinter a top-level.

SCENA usa Electron (<video> + hls.js) per UI e riproduzione: VLC e Tkinter non sono mai usati a runtime.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from typing import Any


class _DummyAttr:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __call__(self, *args: Any, **kwargs: Any) -> "_DummyAttr":
        return _DummyAttr()

    def __getattr__(self, name: str) -> "_DummyAttr":
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return _DummyAttr()

    def __bool__(self) -> bool:
        return False


def _make_stub_module(name: str, is_pkg: bool = False) -> types.ModuleType:
    mod = types.ModuleType(name)
    if is_pkg:
        mod.__path__ = []  # type: ignore[attr-defined]
    mod.__getattr__ = lambda attr: _DummyAttr()  # type: ignore[attr-defined]
    return mod


def install_headless_stubs() -> None:
    """Installa stub sicuri per vlc, tkinter e customtkinter se assenti o se manca libvlc.dll."""
    # 1) vlc: può esistere il pacchetto python-vlc ma fallire con OSError su PC senza libvlc.dll
    if "vlc" not in sys.modules:
        try:
            import vlc  # type: ignore  # noqa: F401
        except Exception:
            sys.modules["vlc"] = _make_stub_module("vlc")

    # 2) tkinter & sotto-moduli (esclusi dal Core PyInstaller in Fase 1)
    for tk_name in (
        "tkinter",
        "tkinter.font",
        "tkinter.messagebox",
        "tkinter.filedialog",
        "tkinter.colorchooser",
        "tkinter.ttk",
    ):
        if tk_name not in sys.modules:
            try:
                if importlib.util.find_spec(tk_name) is None:
                    sys.modules[tk_name] = _make_stub_module(tk_name, is_pkg=(tk_name == "tkinter"))
            except Exception:
                sys.modules[tk_name] = _make_stub_module(tk_name, is_pkg=(tk_name == "tkinter"))

    # 3) customtkinter (escluso dal Core PyInstaller in Fase 1)
    if "customtkinter" not in sys.modules:
        try:
            if importlib.util.find_spec("customtkinter") is None:
                ctk_mod = _make_stub_module("customtkinter", is_pkg=True)
                for cls_name in ("CTk", "CTkFrame", "CTkToplevel", "CTkLabel", "CTkButton", "CTkScrollableFrame"):
                    # Sottoclasse distinta per evitare che monkey-patch di un widget muti _DummyAttr.__init__
                    sub_cls = type(cls_name, (_DummyAttr,), {})
                    setattr(ctk_mod, cls_name, sub_cls)
                sys.modules["customtkinter"] = ctk_mod
        except Exception:
            sys.modules["customtkinter"] = _make_stub_module("customtkinter", is_pkg=True)

    # 4) PIL.ImageTk (importato a top-level da emote_engine / vazn_gui, ma non usato da SCENA)
    if "PIL.ImageTk" not in sys.modules:
        try:
            import PIL.ImageTk  # type: ignore  # noqa: F401
        except Exception:
            sys.modules["PIL.ImageTk"] = _make_stub_module("PIL.ImageTk")
```

## FILE: backend/hls_utils.py
```python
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
```

## FILE: backend/module_manager.py
```python
"""Gestore Moduli & Store SCENA: contratto manifest, verifica Ed25519/SHA256, estrazione sicura, loader importlib e rollback."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .config import (
    CORE_VERSION,
    DEFAULT_CATALOG_URL,
    MODULES_DIR,
    WATCHPARTY_PROTOCOL,
    load_local_config,
    save_local_config,
)

# Chiave pubblica Ed25519 (base64, 32 byte raw) del catalogo ufficiale SCENA.
# Generabile e aggiornabile via `scripts/release_tools.py keygen`; la chiave privata NON sta mai nel repo.
CATALOG_PUBLIC_KEY_B64 = os.environ.get("SCENA_CATALOG_PUBKEY_B64", "").strip() or (
    "KUrYGF08dyOcDU0s5/S83Y8NJOaKl1d0N3yq3LUi7Uk="
)

_RE_MOD_ID = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_RE_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_RE_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")

ALLOWED_CATEGORIES = frozenset(("video", "live", "sport", "anime", "movies_tv", "other"))
ALLOWED_PERMISSIONS = frozenset((
    "network",
    "proxy_hls",
    "proxy_media",
    "local_storage",
    "ipc_main",
    "watch_party",
))
ALLOWED_UI_PAGES = frozenset(("generic", "youtube", "twitch", "sport", "anime", "movies_tv"))

# Librerie Python e runtime condivisi garantiti nel Core di SCENA
CORE_SHARED_DEPS = frozenset((
    "requests",
    "urllib3",
    "certifi",
    "tzdata",
    "pillow",
    "pil",
    "cryptography",
    "pycryptodomex",
    "cryptodome",
    "electron",
    "youtubei.js",
))


class ModuleError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def parse_semver(ver: str) -> Tuple[int, int, int]:
    m = _RE_SEMVER.match(str(ver or "").strip())
    if not m:
        raise ValueError(f"Versione semver non valida: {ver!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def compare_semver(a: str, b: str) -> int:
    va, vb = parse_semver(a), parse_semver(b)
    return -1 if va < vb else (1 if va > vb else 0)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_ed25519_sig(data: bytes, sig_b64: str, pubkey_b64: str) -> bool:
    try:
        pub_raw = base64.b64decode(pubkey_b64.strip(), validate=True)
        sig_raw = base64.b64decode(sig_b64.strip(), validate=True)
        if len(pub_raw) != 32 or len(sig_raw) != 64:
            return False
        if pub_raw == b"\x00" * 32:
            return False
        Ed25519PublicKey.from_public_bytes(pub_raw).verify(sig_raw, data)
        return True
    except (ValueError, InvalidSignature, Exception):
        return False


def _is_safe_rel_path(rel: str) -> bool:
    if not rel or "\x00" in rel:
        return False
    norm = rel.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[a-zA-Z]:", norm):
        return False
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return False
    return True


def check_declared_dependencies(deps: Sequence[str]) -> List[str]:
    """Restituisce l'elenco delle dipendenze dichiarate dal modulo che mancano nel Core."""
    stdlib = getattr(sys, "stdlib_module_names", frozenset())
    missing: List[str] = []
    for raw in deps:
        dep = str(raw or "").strip()
        if not dep:
            continue
        low = dep.lower()
        if low in CORE_SHARED_DEPS or dep in stdlib or low in stdlib:
            continue
        # Verifica anche se importabile nel runtime Python del Core
        if importlib.util.find_spec(dep) is not None:
            continue
        missing.append(dep)
    return missing


def validate_manifest(data: Any, core_version: str = CORE_VERSION) -> Dict[str, Any]:
    """Valida rigorosamente il manifest.json di un modulo SCENA."""
    if not isinstance(data, dict):
        raise ModuleError("INVALID_MANIFEST", "manifest.json non è un oggetto JSON valido.")

    mod_id = str(data.get("id") or "").strip()
    if not _RE_MOD_ID.match(mod_id):
        raise ModuleError("INVALID_MANIFEST", f"ID modulo non valido: {mod_id!r}")

    name = str(data.get("name") or "").strip()
    if not name or len(name) > 60:
        raise ModuleError("INVALID_MANIFEST", "Campo 'name' mancante o troppo lungo (max 60).")

    description = str(data.get("description") or "").strip()[:280]
    icon = str(data.get("icon") or "").strip()
    if icon and not _is_safe_rel_path(icon):
        raise ModuleError("INVALID_MANIFEST", f"Percorso icona non sicuro: {icon!r}")

    category = str(data.get("category") or "other").strip().lower()
    if category not in ALLOWED_CATEGORIES:
        raise ModuleError("INVALID_MANIFEST", f"Categoria non valida: {category!r}")

    version = str(data.get("version") or "").strip()
    min_core = str(data.get("min_core") or "0.1.0").strip()
    try:
        parse_semver(version)
        parse_semver(min_core)
    except ValueError as exc:
        raise ModuleError("INVALID_MANIFEST", str(exc)) from exc

    if compare_semver(core_version, min_core) < 0:
        raise ModuleError("CORE_TOO_OLD", f"Richiede SCENA {min_core} (attuale {core_version}).")

    wp_proto_raw = data.get("watchparty_protocol", WATCHPARTY_PROTOCOL)
    if isinstance(wp_proto_raw, bool) or not isinstance(wp_proto_raw, int) or wp_proto_raw < 1:
        raise ModuleError("INVALID_MANIFEST", "Campo 'watchparty_protocol' deve essere un intero >= 1.")

    entry = data.get("entry")
    if not isinstance(entry, dict):
        raise ModuleError("INVALID_MANIFEST", "Campo 'entry' mancante o non valido.")
    backend_entry = str(entry.get("backend") or "").strip()
    electron_entry = str(entry.get("electron") or "").strip()
    if not backend_entry and not electron_entry:
        raise ModuleError("INVALID_MANIFEST", "Il modulo deve dichiarare almeno 'entry.backend' o 'entry.electron'.")
    if backend_entry and not _is_safe_rel_path(backend_entry):
        raise ModuleError("INVALID_MANIFEST", f"entry.backend non sicuro: {backend_entry!r}")
    if electron_entry and not _is_safe_rel_path(electron_entry):
        raise ModuleError("INVALID_MANIFEST", f"entry.electron non sicuro: {electron_entry!r}")

    ui_page = str(data.get("ui_page") or "generic").strip().lower()
    if ui_page not in ALLOWED_UI_PAGES:
        ui_page = "generic"

    perms = data.get("permissions") or []
    if not isinstance(perms, list) or any(str(p) not in ALLOWED_PERMISSIONS for p in perms):
        raise ModuleError("INVALID_MANIFEST", "Campo 'permissions' contiene permessi non riconosciuti.")

    deps = data.get("dependencies") or []
    if not isinstance(deps, list):
        raise ModuleError("INVALID_MANIFEST", "Campo 'dependencies' deve essere una lista.")
    missing_deps = check_declared_dependencies(deps)
    if missing_deps:
        raise ModuleError(
            "MISSING_DEPENDENCIES",
            f"Il modulo '{mod_id}' richiede librerie assenti dal Core: {', '.join(missing_deps)}",
        )

    files_map = data.get("files") or {}
    if not isinstance(files_map, dict):
        raise ModuleError("INVALID_MANIFEST", "Campo 'files' (mappa sha256) non valido.")
    clean_files: Dict[str, str] = {}
    for rel, digest in files_map.items():
        if not _is_safe_rel_path(str(rel)) or not _RE_SHA256.match(str(digest or "")):
            raise ModuleError("INVALID_MANIFEST", f"Voce 'files' non valida: {rel!r}")
        clean_files[str(rel).replace("\\", "/")] = str(digest).lower()

    return {
        "id": mod_id,
        "name": name,
        "description": description,
        "icon": icon.replace("\\", "/") if icon else "",
        "category": category,
        "version": version,
        "min_core": min_core,
        "watchparty_protocol": int(wp_proto_raw),
        "entry": {"backend": backend_entry, "electron": electron_entry},
        "ui_page": ui_page,
        "permissions": [str(p) for p in perms],
        "dependencies": [str(d) for d in deps],
        "files": clean_files,
        "changelog": str(data.get("changelog") or "").strip()[:1000],
    }


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Estrae uno zip bloccando path traversal (..), percorsi assoluti, drive letter e symlink."""
    dest_resolved = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            raw_name = info.filename
            # Blocca symlink POSIX nello zip
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode):
                raise ModuleError("UNSAFE_ZIP", f"Symlink non consentito nello zip: {raw_name!r}")
            if raw_name.endswith("/"):
                clean_dir = raw_name.rstrip("/")
                if clean_dir and not _is_safe_rel_path(clean_dir):
                    raise ModuleError("UNSAFE_ZIP", f"Percorso cartella non sicuro nello zip: {raw_name!r}")
                continue
            if not _is_safe_rel_path(raw_name):
                raise ModuleError("UNSAFE_ZIP", f"Path traversal rilevato nello zip: {raw_name!r}")
            target = (dest_resolved / raw_name).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise ModuleError("UNSAFE_ZIP", f"Percorso fuori destinazione nello zip: {raw_name!r}") from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src_f, target.open("wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f)


def verify_manifest_file_hashes(module_dir: Path, manifest: Dict[str, Any]) -> None:
    files_map = manifest.get("files") or {}
    for rel, expected_hash in files_map.items():
        fp = (module_dir / rel).resolve()
        try:
            fp.relative_to(module_dir.resolve())
        except ValueError as exc:
            raise ModuleError("HASH_MISMATCH", f"Percorso file non valido: {rel}") from exc
        if not fp.is_file():
            raise ModuleError("HASH_MISMATCH", f"File dichiarato nel manifest mancante: {rel}")
        actual = sha256_file(fp)
        if actual.lower() != expected_hash.lower():
            raise ModuleError("HASH_MISMATCH", f"SHA256 non corrispondente per {rel}")


class ModuleContext:
    """Contesto passato al modulo Python al caricamento (`create_adapter(ctx)`)."""

    def __init__(self, module_id: str, version: str, module_dir: Path, core_version: str) -> None:
        self.module_id = module_id
        self.version = version
        self.module_dir = module_dir
        self.core_version = core_version


class ModuleManager:
    """Gestisce moduli installati su disco, loader dinamico isolato, catalogo remoto firmato e rollback."""

    def __init__(
        self,
        modules_dir: Optional[Path] = None,
        core_version: str = CORE_VERSION,
        catalog_pubkey_b64: Optional[str] = None,
        allow_insecure_test_urls: bool = False,
    ) -> None:
        self.modules_dir = Path(modules_dir or MODULES_DIR)
        self.modules_dir.mkdir(parents=True, exist_ok=True)
        self.core_version = core_version
        self.catalog_pubkey_b64 = (
            catalog_pubkey_b64 if catalog_pubkey_b64 is not None else CATALOG_PUBLIC_KEY_B64
        )
        self.allow_insecure_test_urls = allow_insecure_test_urls

        self._lock = threading.RLock()
        self._adapters: Dict[str, Any] = {}
        self._manifests: Dict[str, Dict[str, Any]] = {}
        self._errors: Dict[str, str] = {}

        self._catalog_cache: Dict[str, Any] = {}
        self._catalog_checked_at: float = 0.0
        self._catalog_error: str = ""
        self._http = requests.Session()
        self._http.headers.update({"User-Agent": f"SCENA/{core_version}"})

        self.load_all_installed()

    # --- Puntatore versione attiva ---
    def _active_file(self, module_id: str) -> Path:
        return self.modules_dir / module_id / "active.json"

    def _read_active_meta(self, module_id: str) -> Dict[str, Any]:
        af = self._active_file(module_id)
        if not af.is_file():
            return {}
        try:
            raw = json.loads(af.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _write_active_meta(self, module_id: str, active_ver: str, previous: List[str]) -> None:
        af = self._active_file(module_id)
        af.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "active": active_ver,
            "previous": [v for v in previous if v and v != active_ver][:5],
            "updated_at": int(time.time()),
        }
        tmp = af.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, af)

    def get_active_dir(self, module_id: str) -> Optional[Path]:
        meta = self._read_active_meta(module_id)
        ver = str(meta.get("active") or "").strip()
        if not ver:
            return None
        p = self.modules_dir / module_id / ver
        return p if p.is_dir() else None

    # --- Caricamento isolato con importlib ---
    def load_all_installed(self) -> None:
        with self._lock:
            if not self.modules_dir.is_dir():
                return
            for sub in sorted(self.modules_dir.iterdir()):
                if not sub.is_dir() or not _RE_MOD_ID.match(sub.name):
                    continue
                if not self._active_file(sub.name).is_file():
                    continue
                try:
                    self._load_module_locked(sub.name)
                except Exception as exc:
                    self._errors[sub.name] = str(exc)

    def _load_module_locked(self, module_id: str) -> Dict[str, Any]:
        mod_dir = self.get_active_dir(module_id)
        if mod_dir is None:
            raise ModuleError("NOT_INSTALLED", f"Modulo '{module_id}' non installato.")
        mf_path = mod_dir / "manifest.json"
        if not mf_path.is_file():
            raise ModuleError("INVALID_MANIFEST", f"manifest.json mancante per '{module_id}'.")
        manifest = validate_manifest(json.loads(mf_path.read_text(encoding="utf-8")), core_version=self.core_version)
        if manifest["id"] != module_id:
            raise ModuleError("INVALID_MANIFEST", f"ID manifest '{manifest['id']}' diverso da cartella '{module_id}'.")
        verify_manifest_file_hashes(mod_dir, manifest)

        backend_entry = manifest["entry"].get("backend") or ""
        adapter_obj: Any = None
        if backend_entry:
            entry_path = (mod_dir / backend_entry).resolve()
            if not entry_path.is_file():
                raise ModuleError("ENTRY_NOT_FOUND", f"Entry backend mancante: {backend_entry}")
            # Assicura che il modulo possa importare i propri file interni
            mod_dir_str = str(mod_dir)
            if mod_dir_str not in sys.path:
                sys.path.insert(0, mod_dir_str)
            py_mod_name = f"scena_mod_{module_id}_{manifest['version'].replace('.', '_')}"
            spec = importlib.util.spec_from_file_location(py_mod_name, str(entry_path))
            if spec is None or spec.loader is None:
                raise ModuleError("LOAD_FAILED", f"Impossibile creare spec importlib per {entry_path}")
            py_mod = importlib.util.module_from_spec(spec)
            sys.modules[py_mod_name] = py_mod
            spec.loader.exec_module(py_mod)
            ctx = ModuleContext(module_id, manifest["version"], mod_dir, self.core_version)
            if callable(getattr(py_mod, "create_adapter", None)):
                adapter_obj = py_mod.create_adapter(ctx)
            elif getattr(py_mod, "Adapter", None) is not None:
                adapter_obj = py_mod.Adapter(ctx)
            else:
                raise ModuleError("LOAD_FAILED", "Il modulo backend deve esporre create_adapter(ctx) o Adapter(ctx).")
            if callable(getattr(adapter_obj, "health", None)):
                h = adapter_obj.health()
                if isinstance(h, dict) and h.get("ok") is False:
                    raise ModuleError("HEALTH_FAILED", str(h.get("error") or "Healthcheck modulo fallito."))

        self._manifests[module_id] = manifest
        if adapter_obj is not None:
            self._adapters[module_id] = adapter_obj
        else:
            self._adapters.pop(module_id, None)
        self._errors.pop(module_id, None)
        return manifest

    def get_adapter(self, module_id: str) -> Optional[Any]:
        with self._lock:
            return self._adapters.get(module_id)

    def get_manifest(self, module_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            m = self._manifests.get(module_id)
            return dict(m) if m else None

    def is_installed(self, module_id: str) -> bool:
        with self._lock:
            return module_id in self._manifests

    @staticmethod
    def _dir_size_bytes(root: Path) -> int:
        if not root.is_dir():
            return 0
        total = 0
        try:
            for fp in root.rglob("*"):
                if fp.is_file():
                    try:
                        total += fp.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def list_installed(self) -> List[Dict[str, Any]]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for mid, mf in sorted(self._manifests.items()):
                meta = self._read_active_meta(mid)
                active_dir = self.get_active_dir(mid)
                item = dict(mf)
                item["installed"] = True
                item["active_dir"] = str(active_dir or "")
                item["size"] = self._dir_size_bytes(self.modules_dir / mid)
                item["previous_versions"] = list(meta.get("previous") or [])
                item["load_error"] = self._errors.get(mid, "")
                out.append(item)
            return out

    # --- Installazione sicura + rollback automatico ---
    def install_from_zip(
        self,
        zip_path: Path,
        expected_sha256: str = "",
        min_version: str = "",
        sig_b64: str = "",
        require_signature: bool = True,
    ) -> Dict[str, Any]:
        zp = Path(zip_path)
        if not zp.is_file():
            raise ModuleError("FILE_NOT_FOUND", f"Archivio modulo non trovato: {zp}")

        zip_bytes = zp.read_bytes()
        actual_sha = hashlib.sha256(zip_bytes).hexdigest()
        if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
            raise ModuleError("HASH_MISMATCH", "SHA256 dell'archivio .zip non valido (file corrotto o alterato).")

        if require_signature:
            if not sig_b64:
                raise ModuleError("INVALID_SIGNATURE", "Firma Ed25519 mancante per l'installazione del modulo.")
            if not verify_ed25519_sig(zip_bytes, sig_b64, self.catalog_pubkey_b64):
                raise ModuleError("INVALID_SIGNATURE", "Firma Ed25519 dell'archivio .zip non valida.")

        tmp_root = Path(tempfile.mkdtemp(prefix="scena_mod_"))
        try:
            safe_extract_zip(zp, tmp_root)
            mf_path = tmp_root / "manifest.json"
            if not mf_path.is_file():
                raise ModuleError("INVALID_MANIFEST", "Archivio .zip privo di manifest.json alla radice.")
            manifest = validate_manifest(
                json.loads(mf_path.read_text(encoding="utf-8")),
                core_version=self.core_version,
            )
            verify_manifest_file_hashes(tmp_root, manifest)

            mod_id = manifest["id"]
            new_ver = manifest["version"]

            if min_version:
                if compare_semver(new_ver, min_version) < 0:
                    raise ModuleError(
                        "DOWNGRADE_BLOCKED",
                        f"Downgrade bloccato: versione {new_ver} inferiore alla minima consentita ({min_version}).",
                    )

            with self._lock:
                prev_meta = self._read_active_meta(mod_id)
                prev_active = str(prev_meta.get("active") or "")
                prev_list = list(prev_meta.get("previous") or [])
                if prev_active and compare_semver(new_ver, prev_active) < 0 and min_version:
                    raise ModuleError(
                        "DOWNGRADE_BLOCKED",
                        f"Downgrade bloccato ({new_ver} < {prev_active}).",
                    )

                target_dir = self.modules_dir / mod_id / new_ver
                if target_dir.exists():
                    shutil.rmtree(target_dir)
                target_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(tmp_root), str(target_dir))

                next_prev = ([prev_active] if prev_active and prev_active != new_ver else []) + [
                    v for v in prev_list if v not in (prev_active, new_ver)
                ]
                self._write_active_meta(mod_id, new_ver, next_prev)

                try:
                    loaded_mf = self._load_module_locked(mod_id)
                    return {
                        "ok": True,
                        "module": loaded_mf,
                        "rolled_back": False,
                        "previous_version": prev_active or None,
                    }
                except Exception as load_exc:
                    # Rollback automatico alla versione precedente funzionante
                    shutil.rmtree(target_dir, ignore_errors=True)
                    if prev_active and (self.modules_dir / mod_id / prev_active).is_dir():
                        self._write_active_meta(mod_id, prev_active, prev_list)
                        try:
                            self._load_module_locked(mod_id)
                        except Exception:
                            pass
                        raise ModuleError(
                            "INSTALL_ROLLED_BACK",
                            f"Avvio di {mod_id} v{new_ver} fallito ({load_exc}): ripristinata v{prev_active}.",
                        ) from load_exc
                    af = self._active_file(mod_id)
                    if af.is_file():
                        af.unlink(missing_ok=True)
                    self._manifests.pop(mod_id, None)
                    self._adapters.pop(mod_id, None)
                    raise ModuleError(
                        "INSTALL_FAILED",
                        f"Avvio di {mod_id} v{new_ver} fallito: {load_exc}",
                    ) from load_exc
        finally:
            if tmp_root.exists():
                shutil.rmtree(tmp_root, ignore_errors=True)

    def uninstall_module(self, module_id: str) -> Dict[str, Any]:
        mid = str(module_id or "").strip()
        if not _RE_MOD_ID.match(mid):
            raise ModuleError("INVALID_ID", f"ID modulo non valido: {mid!r}")
        with self._lock:
            self._adapters.pop(mid, None)
            self._manifests.pop(mid, None)
            self._errors.pop(mid, None)
            mod_root = self.modules_dir / mid
            if mod_root.exists():
                shutil.rmtree(mod_root, ignore_errors=True)
        return {"ok": True, "uninstalled": mid}

    # --- Catalogo remoto firmato Ed25519 ---
    def _validate_remote_url(self, url: str) -> str:
        u = str(url or "").strip()
        parsed = urllib.parse.urlsplit(u)
        if parsed.scheme == "https" and parsed.netloc:
            return u
        if self.allow_insecure_test_urls and (
            parsed.scheme == "file" or (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"))
        ):
            return u
        raise ModuleError("INSECURE_URL", f"URL non consentito (solo HTTPS): {u!r}")

    def _read_url_bytes(self, url: str, timeout: float = 12.0) -> bytes:
        u = self._validate_remote_url(url)
        parsed = urllib.parse.urlsplit(u)
        if parsed.scheme == "file":
            local_p = Path(urllib.request.url2pathname(parsed.path))
            return local_p.read_bytes()
        r = self._http.get(u, timeout=timeout)
        if r.status_code != 200:
            raise ModuleError("NETWORK_ERROR", f"HTTP {r.status_code} su {u}")
        return r.content

    def fetch_catalog(self, catalog_url: str = "", force: bool = False) -> Dict[str, Any]:
        with self._lock:
            if not force and self._catalog_cache and (time.time() - self._catalog_checked_at) < 21600:
                return {"ok": True, "catalog": self._catalog_cache, "offline": False, "error": ""}

        cfg = load_local_config()
        url = str(catalog_url or cfg.get("store_catalog_url") or DEFAULT_CATALOG_URL).strip()
        sig_url = url + ".sig"
        try:
            raw_index = self._read_url_bytes(url, timeout=10.0)
            raw_sig = self._read_url_bytes(sig_url, timeout=10.0).decode("utf-8").strip()
            if not verify_ed25519_sig(raw_index, raw_sig, self.catalog_pubkey_b64):
                raise ModuleError("INVALID_SIGNATURE", "Firma Ed25519 del catalogo index.json non valida.")
            parsed = json.loads(raw_index.decode("utf-8"))
            if not isinstance(parsed, dict) or not isinstance(parsed.get("modules"), list):
                raise ModuleError("INVALID_CATALOG", "Struttura index.json non valida.")
            # Valida che tutti gli URL dei moduli siano HTTPS (o test override)
            for item in parsed["modules"]:
                if isinstance(item, dict) and item.get("url"):
                    self._validate_remote_url(str(item["url"]))
            with self._lock:
                self._catalog_cache = parsed
                self._catalog_checked_at = time.time()
                self._catalog_error = ""
            return {"ok": True, "catalog": parsed, "offline": False, "error": ""}
        except Exception as exc:
            with self._lock:
                self._catalog_error = str(exc)
            return {
                "ok": False,
                "catalog": self._catalog_cache or {"modules": []},
                "offline": True,
                "error": str(exc),
            }

    def install_from_catalog(self, module_id: str, catalog_url: str = "") -> Dict[str, Any]:
        mid = str(module_id or "").strip()
        if not self._catalog_cache:
            self.fetch_catalog(catalog_url=catalog_url, force=True)
        modules = list((self._catalog_cache or {}).get("modules") or [])
        entry = next((m for m in modules if isinstance(m, dict) and m.get("id") == mid), None)
        if not entry:
            raise ModuleError("MODULE_NOT_IN_CATALOG", f"Modulo '{mid}' non presente nel catalogo firmato.")

        min_core = str(entry.get("min_core") or "0.1.0")
        if compare_semver(self.core_version, min_core) < 0:
            raise ModuleError("CORE_TOO_OLD", f"Richiede SCENA {min_core}")

        url = self._validate_remote_url(str(entry.get("url") or ""))
        expected_sha = str(entry.get("sha256") or "").strip().lower()
        if not _RE_SHA256.match(expected_sha):
            raise ModuleError("INVALID_CATALOG", f"SHA256 mancante nel catalogo per '{mid}'.")
        min_ver = str(entry.get("min_version") or entry.get("version") or "").strip()

        raw_zip = self._read_url_bytes(url, timeout=60.0)
        fd, tmp_name = tempfile.mkstemp(prefix=f"scena_{mid}_", suffix=".zip")
        os.close(fd)
        tmp_zip = Path(tmp_name)
        try:
            tmp_zip.write_bytes(raw_zip)
            # L'autenticità è garantita dalla firma Ed25519 su index.json + SHA256 esatto dello zip elencato
            return self.install_from_zip(
                tmp_zip,
                expected_sha256=expected_sha,
                min_version=min_ver,
                require_signature=False,
            )
        finally:
            tmp_zip.unlink(missing_ok=True)

    def get_store_overview(self, refresh: bool = False, mark_seen: bool = False) -> Dict[str, Any]:
        cat_res = self.fetch_catalog(force=refresh)
        catalog = cat_res.get("catalog") or {"modules": []}
        cfg = load_local_config()
        channel = str(cfg.get("store_channel") or "stable").strip().lower()
        seen_set = set(str(x) for x in (cfg.get("store_seen_apps") or []))

        installed_list = self.list_installed()
        installed_map = {m["id"]: m for m in installed_list}

        updates: List[Dict[str, Any]] = []
        discover: List[Dict[str, Any]] = []
        all_catalog_ids: List[str] = []

        for raw in (catalog.get("modules") or []):
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            item_ch = str(raw.get("channel") or "stable").strip().lower()
            if channel == "stable" and item_ch == "beta":
                continue
            mid = str(raw["id"])
            all_catalog_ids.append(mid)
            min_core = str(raw.get("min_core") or "0.1.0")
            core_ok = True
            try:
                core_ok = compare_semver(self.core_version, min_core) >= 0
            except ValueError:
                core_ok = False
            card = {
                "id": mid,
                "name": str(raw.get("name") or mid),
                "description": str(raw.get("description") or ""),
                "icon": str(raw.get("icon") or f"app-icons/{mid}.png"),
                "category": str(raw.get("category") or "other"),
                "version": str(raw.get("version") or "0.1.0"),
                "min_core": min_core,
                "core_compatible": core_ok,
                "core_requirement_message": "" if core_ok else f"Richiede SCENA {min_core}",
                "size": int(raw.get("size") or 0),
                "changelog": str(raw.get("changelog") or ""),
                "channel": item_ch,
                "is_new": mid not in seen_set,
            }
            if mid in installed_map:
                cur_ver = installed_map[mid]["version"]
                try:
                    if compare_semver(card["version"], cur_ver) > 0:
                        card["installed_version"] = cur_ver
                        updates.append(card)
                except ValueError:
                    pass
            else:
                discover.append(card)

        if mark_seen and all_catalog_ids:
            merged_seen = sorted(seen_set.union(all_catalog_ids))
            if merged_seen != sorted(seen_set):
                cfg["store_seen_apps"] = merged_seen
                save_local_config(cfg)

        unread_new_count = sum(1 for c in discover if c.get("is_new"))
        total_installed_size = sum(int(m.get("size") or 0) for m in installed_list)
        return {
            "ok": True,
            "core_version": self.core_version,
            "watchparty_protocol": WATCHPARTY_PROTOCOL,
            "offline": bool(cat_res.get("offline")),
            "catalog_error": str(cat_res.get("error") or ""),
            "checked_at": int(self._catalog_checked_at),
            "installed": installed_list,
            "total_installed_size": total_installed_size,
            "updates": updates,
            "discover": discover,
            "badge_count": len(updates) + unread_new_count,
            "updates_count": len(updates),
            "unread_new_count": unread_new_count,
        }
```

## FILE: backend/server.py
```python
"""Server HTTP locale SCENA su 127.0.0.1 con porta effimera casuale e autenticazione a token segreto."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import queue
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .bookmarks import BookmarkManager
from .cast_manager import CastManager
from .config import (
    DEFAULT_WP_LINK_BASE_URL,
    WATCHPARTY_PROTOCOL,
    api_error,
    assert_python_312,
    ensure_vendor_paths,
    load_local_config,
    save_local_config,
)
from .hls_utils import rewrite_m3u8_for_proxy
from .module_manager import ModuleError, ModuleManager
from .watch_history import WatchHistoryManager
from .watch_party import ScenaWatchPartySession, parse_custom_broker


def _public_custom_broker(raw: Any) -> Dict[str, Any]:
    try:
        prof = parse_custom_broker(raw)
    except Exception:
        prof = None
    if not prof:
        return {"host": "", "port": 8883, "username": "", "has_password": False}
    ep = (prof.get("endpoints") or (("tls", 8883, ""),))[0]
    return {
        "host": str(prof.get("host") or ""),
        "port": int(ep[1] or 8883),
        "username": str(prof.get("username") or ""),
        "has_password": bool(prof.get("password")),
    }


def _trim_live_m3u8_tail(m3u8_text: str, keep_segments: int = 3) -> str:
    """Taglia una playlist HLS live (senza ENDLIST) agli ultimi N segmenti per latenza stile Twixy."""
    if not m3u8_text or "#EXT-X-ENDLIST" in m3u8_text or "#EXT-X-STREAM-INF" in m3u8_text:
        return m3u8_text
    lines = m3u8_text.splitlines()
    header: List[str] = []
    segments: List[List[str]] = []
    pending_tags: List[str] = []
    media_seq = 0
    has_media_seq = False
    in_segments = False

    for ln in lines:
        s = ln.strip()
        if not in_segments:
            if s.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                has_media_seq = True
                try:
                    media_seq = int(s.split(":", 1)[1].strip())
                except Exception:
                    media_seq = 0
                header.append(ln)
                continue
            if s.startswith(("#EXTINF:", "#EXT-X-PROGRAM-DATE-TIME:", "#EXT-X-DISCONTINUITY", "#EXT-X-DATERANGE:")):
                in_segments = True
                pending_tags.append(ln)
            elif s and not s.startswith("#"):
                in_segments = True
                segments.append([ln])
            else:
                header.append(ln)
        else:
            if s.startswith("#"):
                pending_tags.append(ln)
            elif s:
                pending_tags.append(ln)
                segments.append(pending_tags)
                pending_tags = []

    if len(segments) <= keep_segments:
        return m3u8_text

    drop = len(segments) - keep_segments
    kept = segments[-keep_segments:]
    new_seq = media_seq + drop
    out_header: List[str] = []
    for h in header:
        if h.strip().startswith("#EXT-X-MEDIA-SEQUENCE:"):
            out_header.append(f"#EXT-X-MEDIA-SEQUENCE:{new_seq}")
        else:
            out_header.append(h)
    if not has_media_seq:
        out_header.append(f"#EXT-X-MEDIA-SEQUENCE:{new_seq}")

    out: List[str] = list(out_header)
    for seg in kept:
        out.extend(seg)
    if pending_tags:
        out.extend(pending_tags)
    return "\n".join(out) + "\n"


class _DaemonHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class ScenaBackendServer:
    """Backend autenticato su 127.0.0.1:0 condiviso tra Electron e i motori locali."""

    def __init__(self, secret_token: str, host: str = "127.0.0.1", port: int = 0) -> None:
        if not secret_token or len(secret_token) < 16:
            raise ValueError("SCENA_BACKEND_TOKEN obbligatorio (minimo 16 caratteri).")
        self.python_version = assert_python_312()
        ensure_vendor_paths()

        self.secret_token = secret_token
        self.host = host
        self.port = port
        self.media_port: int = 0
        self.server: Optional[_DaemonHTTPServer] = None
        self.media_server: Optional[_DaemonHTTPServer] = None
        self._sse_lock = threading.Lock()
        self._wp_sse_clients: List["queue.Queue[Dict[str, Any]]"] = []
        self._img_lock = threading.Lock()
        self._img_cache: Dict[str, Tuple[bytes, str]] = {}
        self._proxy_tls = threading.local()

        self.module_manager = ModuleManager()
        self.watch_history = WatchHistoryManager()
        self.bookmarks = BookmarkManager(
            lambda: self.module_manager.get_adapter("movies_tv"),
            lambda: self.module_manager.get_adapter("anime"),
        )
        self.wp_session = ScenaWatchPartySession(on_event=self._broadcast_wp_event)
        self.cast_manager = CastManager(self.base_url, self.secret_token)
        self._catalog_stop_ev = threading.Event()
        self._catalog_thread: Optional[threading.Thread] = None

    @property
    def sc_client(self) -> Any:
        ad = self.module_manager.get_adapter("movies_tv")
        if ad is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Film & Serie TV dallo Store.")
        return ad

    @property
    def au_client(self) -> Any:
        ad = self.module_manager.get_adapter("anime")
        if ad is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Anime dallo Store.")
        return ad

    @property
    def twitch_adapter(self) -> Any:
        b = self.module_manager.get_adapter("twitch")
        if b is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Twitch dallo Store.")
        return getattr(b, "adapter", b)

    @property
    def twitch_chat(self) -> Any:
        b = self.module_manager.get_adapter("twitch")
        if b is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Twitch dallo Store.")
        return b.chat

    @property
    def sport_adapter(self) -> Any:
        ad = self.module_manager.get_adapter("sport")
        if ad is None:
            raise ModuleError("MODULE_NOT_INSTALLED", "Installa il modulo Sport dallo Store.")
        return ad

    def _safe_sc_domain(self) -> str:
        ad = self.module_manager.get_adapter("movies_tv")
        if ad is not None:
            return str(getattr(ad, "domain", "") or "")
        return str(load_local_config().get("streaming_community_domain") or "")

    def _safe_source_health(self, mod_id: str, fallback_name: str) -> Dict[str, Any]:
        if not self.module_manager.is_installed(mod_id):
            return {"ok": False, "engine": f"{fallback_name} (non installato)", "installed": False}
        ad = self.module_manager.get_adapter(mod_id)
        if ad is not None and callable(getattr(ad, "health", None)):
            try:
                res = ad.health()
                if isinstance(res, dict):
                    return {**res, "installed": True}
            except Exception as exc:
                return {"ok": False, "engine": fallback_name, "error": str(exc), "installed": True}
        return {"ok": True, "engine": fallback_name, "installed": True}

    def _start_catalog_poller(self) -> None:
        if self._catalog_thread and self._catalog_thread.is_alive():
            return
        self._catalog_stop_ev.clear()

        def _loop() -> None:
            # Controllo iniziale all'avvio + ogni 6 ore (21600s)
            while not self._catalog_stop_ev.is_set():
                try:
                    self.module_manager.fetch_catalog(force=True)
                except Exception:
                    pass
                self._catalog_stop_ev.wait(timeout=21600.0)

        self._catalog_thread = threading.Thread(target=_loop, daemon=True)
        self._catalog_thread.start()

    def _get_proxy_http(self) -> requests.Session:
        """Restituisce una Session thread-local dedicata (evita corruzione pool urllib3 tra thread concorrenti)."""
        sess = getattr(self._proxy_tls, "session", None)
        if sess is None:
            sess = requests.Session()
            try:
                retry_cfg = Retry(
                    total=2,
                    connect=2,
                    read=1,
                    backoff_factor=0.15,
                    status_forcelist=(502, 503, 504),
                    allowed_methods=frozenset(["GET", "HEAD"]),
                    raise_on_status=False,
                )
                adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=retry_cfg)
            except Exception:
                adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
            sess.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            })
            self._proxy_tls.session = sess
        return sess

    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def media_base_url(self) -> str:
        p = self.media_port or self.port
        return f"http://{self.host}:{p}"

    def _broadcast_wp_event(self, evt: Dict[str, Any]) -> None:
        payload = {
            "event": evt,
            "state": self.wp_session.get_state(),
        }
        with self._sse_lock:
            dead: List[queue.Queue] = []
            for q in self._wp_sse_clients:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                try:
                    self._wp_sse_clients.remove(q)
                except ValueError:
                    pass

    def _add_wp_sse_client(self) -> "queue.Queue[Dict[str, Any]]":
        q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=64)
        with self._sse_lock:
            self._wp_sse_clients.append(q)
        return q

    def _remove_wp_sse_client(self, q: "queue.Queue[Dict[str, Any]]") -> None:
        with self._sse_lock:
            try:
                self._wp_sse_clients.remove(q)
            except ValueError:
                pass

    def _verify_token(self, headers: Any, qs: Dict[str, Any]) -> bool:
        hdr_tok = str(headers.get("X-Scena-Token") or "").strip()
        qs_tok = str((qs.get("token") or [""])[0]).strip()
        cand = hdr_tok or qs_tok
        return bool(cand) and hmac.compare_digest(cand, self.secret_token)

    def _build_hls_proxy_url(self, upstream_url: str, referer: str = "", origin: str = "", live_edge: bool = False) -> str:
        params = {
            "url": upstream_url,
            "referer": referer,
            "origin": origin,
            "token": self.secret_token,
        }
        if live_edge:
            params["live_edge"] = "1"
        return f"{self.media_base_url()}/api/v1/proxy/hls?" + urllib.parse.urlencode(params)

    def _build_media_proxy_url(self, upstream_url: str, referer: str = "", origin: str = "") -> str:
        return f"{self.media_base_url()}/api/v1/proxy/media?" + urllib.parse.urlencode({
            "url": upstream_url,
            "referer": referer,
            "origin": origin,
            "token": self.secret_token,
        })

    def _build_image_proxy_url(self, raw_url: str, referer: str = "") -> str:
        val = str(raw_url or "").strip()
        if not val or val.startswith("data:"):
            return val
        if val.startswith("clean:"):
            rel = val[len("clean:") :].lstrip("/")
            if not rel:
                return ""
            return f"{self.media_base_url()}/api/v1/sport/logo?" + urllib.parse.urlencode({
                "rel": rel,
                "token": self.secret_token,
            })
        if "/api/v1/proxy/image?" in val or "/api/v1/sport/logo?" in val:
            return val
        normalized = self.sport_adapter.normalize_logo_url(val)
        if not normalized.startswith(("http://", "https://")):
            return ""
        return f"{self.media_base_url()}/api/v1/proxy/image?" + urllib.parse.urlencode({
            "url": normalized,
            "referer": referer or f"{self.sport_adapter.get_site_origin()}/",
            "token": self.secret_token,
        })

    def _wrap_sport_match_images(self, match_obj: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(match_obj)
        ref = f"{self.sport_adapter.get_site_origin()}/"
        for field in ("home_logo", "away_logo", "league_logo", "country_flag", "home_flag", "away_flag"):
            if out.get(field):
                out[field] = self._build_image_proxy_url(str(out[field]), referer=ref)
        return out

    def start(self) -> int:
        app = self
        self.bookmarks.start_background_checker()
        self._start_catalog_poller()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 25.0

            def _cors_headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Scena-Token, Range")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
                self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Range, Accept-Ranges")

            def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self._cors_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> Dict[str, Any]:
                ln = int(self.headers.get("Content-Length") or 0)
                if ln <= 0:
                    return {}
                return json.loads(self.rfile.read(ln).decode("utf-8"))

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self._cors_headers()
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/") or "/"
                qs = urllib.parse.parse_qs(parsed.query)

                if not app._verify_token(self.headers, qs):
                    self._send_json(401, api_error("UNAUTHORIZED", "Token backend mancante o non valido.", retryable=False))
                    return

                try:
                    if path == "/api/v1/health":
                        self._send_json(200, {
                            "ok": True,
                            "python": app.python_version,
                            "sc_domain": app._safe_sc_domain(),
                            "sources": {
                                "streaming_community": app._safe_source_health("movies_tv", "StreamingCommunity"),
                                "anime_union": app._safe_source_health("anime", "AnimeUnion"),
                                "twitch": app._safe_source_health("twitch", "Twitch"),
                                "sport": app._safe_source_health("sport", "Sport"),
                            },
                        })
                        return

                    # --- Settings ---
                    if path == "/api/v1/settings":
                        cfg = load_local_config()
                        self._send_json(200, {
                            "ok": True,
                            "settings": {
                                "theme": cfg.get("theme", "dark"),
                                "streaming_community_domain": app._safe_sc_domain(),
                                "streaming_community_override": cfg.get("streaming_community_override", ""),
                                "streaming_community_domain_checked_at": cfg.get("streaming_community_domain_checked_at", 0),
                                "watch_party_nickname": cfg.get("watch_party_nickname", "Utente"),
                                "watch_party_custom_broker": _public_custom_broker(cfg.get("watch_party_custom_broker")),
                                "watch_party_link_base_url": cfg.get("watch_party_link_base_url", DEFAULT_WP_LINK_BASE_URL),
                                "store_catalog_url": cfg.get("store_catalog_url", ""),
                                "store_channel": cfg.get("store_channel", "stable"),
                                "bookmarks_check_interval_min": cfg.get("bookmarks_check_interval_min", 15),
                                "history_enabled": app.watch_history.get_enabled_map(),
                            },
                            "sources": {
                                "youtube": app._safe_source_health("youtube", "YouTube"),
                                "twitch": app._safe_source_health("twitch", "Twitch"),
                                "sport": app._safe_source_health("sport", "Sport"),
                                "anime": app._safe_source_health("anime", "AnimeUnion"),
                                "movies_tv": app._safe_source_health("movies_tv", "StreamingCommunity"),
                            },
                        })
                        return

                    # --- StreamingCommunity ---
                    if path == "/api/v1/sc/domain":
                        force = (qs.get("force") or ["0"])[0] == "1"
                        dom, cands = app.sc_client.resolve_domain_from_telegram(force=force)
                        self._send_json(200, {"ok": True, "domain": dom, "candidates": cands})
                        return

                    if path == "/api/v1/sc/home":
                        self._send_json(200, app.sc_client.get_home())
                        return

                    if path == "/api/v1/sc/search":
                        q = (qs.get("q") or [""])[0]
                        self._send_json(200, app.sc_client.search(q))
                        return

                    if path == "/api/v1/sc/upcoming":
                        self._send_json(200, app.sc_client.get_upcoming())
                        return

                    if path == "/api/v1/sc/title":
                        tid = int((qs.get("title_id") or ["0"])[0])
                        slug = (qs.get("slug") or [""])[0]
                        season_raw = (qs.get("season") or [""])[0]
                        season_num = int(season_raw) if season_raw else None
                        self._send_json(200, app.sc_client.get_title_detail(tid, slug, season_number=season_num))
                        return

                    if path == "/api/v1/sc/stream":
                        tid = int((qs.get("title_id") or ["0"])[0])
                        ep_raw = (qs.get("episode_id") or [""])[0]
                        ep_id = int(ep_raw) if ep_raw else None
                        info = app.sc_client.extract_stream(tid, episode_id=ep_id)
                        info["playback_url"] = app._build_hls_proxy_url(
                            info["master_url"],
                            referer=info["referer"],
                            origin=info["origin"],
                        )
                        self._send_json(200, info)
                        return

                    # --- AnimeUnion ---
                    if path == "/api/v1/anime/home":
                        page = int((qs.get("page") or ["1"])[0])
                        self._send_json(200, app.au_client.get_home(page=page))
                        return

                    if path == "/api/v1/anime/search":
                        q = (qs.get("q") or [""])[0]
                        self._send_json(200, app.au_client.search(q))
                        return

                    if path == "/api/v1/anime/genres":
                        self._send_json(200, app.au_client.get_genres())
                        return

                    if path == "/api/v1/anime/filters":
                        force = (qs.get("force") or ["0"])[0] == "1"
                        self._send_json(200, app.au_client.get_filters(force=force))
                        return

                    if path == "/api/v1/anime/archive":
                        self._send_json(
                            200,
                            app.au_client.get_archive(
                                query=(qs.get("q") or [""])[0],
                                status=(qs.get("status") or [""])[0],
                                genre=(qs.get("genre") or [""])[0],
                                studio=(qs.get("studio") or [""])[0],
                                letter=(qs.get("letter") or [""])[0],
                                fmt=(qs.get("format") or [""])[0],
                                season=(qs.get("season") or [""])[0],
                                year=(qs.get("year") or [""])[0],
                                lang=(qs.get("lang") or [""])[0],
                                sort=(qs.get("sort") or [""])[0],
                                page=int((qs.get("page") or ["1"])[0]),
                            ),
                        )
                        return

                    if path == "/api/v1/anime/calendar":
                        wo_raw = (qs.get("week_offset") or ["0"])[0]
                        try:
                            wo = int(wo_raw)
                        except ValueError:
                            wo = 0
                        self._send_json(200, app.au_client.get_calendar(week_offset=wo))
                        return

                    if path == "/api/v1/anime/detail":
                        slug = (qs.get("slug") or [""])[0]
                        self._send_json(200, app.au_client.get_detail(slug))
                        return

                    if path == "/api/v1/anime/episodes":
                        slug = (qs.get("slug") or [""])[0]
                        self._send_json(200, app.au_client.get_episodes(slug))
                        return

                    if path == "/api/v1/anime/stream":
                        slug = (qs.get("slug") or [""])[0]
                        ep_num = int((qs.get("episode") or ["1"])[0])
                        lang = (qs.get("lang") or ["SUB_ITA"])[0]
                        info = app.au_client.extract_episode_stream(slug, ep_num, preferred_lang=lang)
                        if info["stream_type"] == "hls":
                            info["playback_url"] = app._build_hls_proxy_url(info["video_url"], referer=info["referer"])
                        else:
                            info["playback_url"] = app._build_media_proxy_url(info["video_url"], referer=info["referer"])
                        self._send_json(200, info)
                        return

                    # --- Twitch (Twixy + OAuth + Seguiti + Preferiti + Categorie) ---
                    if path == "/api/v1/twitch/auth/status":
                        self._send_json(200, app.twitch_adapter.get_auth_status())
                        return

                    if path == "/api/v1/twitch/followed":
                        self._send_json(200, app.twitch_adapter.get_followed_streams())
                        return

                    if path == "/api/v1/twitch/favorites":
                        self._send_json(200, app.twitch_adapter.get_favorites())
                        return

                    if path == "/api/v1/twitch/categories":
                        q = (qs.get("q") or [""])[0]
                        lim = int((qs.get("limit") or ["60"])[0])
                        self._send_json(200, app.twitch_adapter.get_categories(query=q, limit=lim))
                        return

                    if path == "/api/v1/twitch/home":
                        cat = (qs.get("category") or [""])[0]
                        lim = int((qs.get("limit") or ["36"])[0])
                        self._send_json(200, app.twitch_adapter.get_home(category=cat, limit=lim))
                        return

                    if path == "/api/v1/twitch/search":
                        q = (qs.get("q") or [""])[0]
                        self._send_json(200, app.twitch_adapter.search(q))
                        return

                    if path == "/api/v1/twitch/vods":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_adapter.get_channel_vods(ch))
                        return

                    if path == "/api/v1/twitch/stream":
                        ch = (qs.get("channel") or [""])[0]
                        qual = (qs.get("quality") or [""])[0]
                        info = app.twitch_adapter.extract_live_stream(ch, preferred_quality=qual)
                        cb = f"&_ch={urllib.parse.quote(ch)}&_ts={int(time.time() * 1000)}"
                        info["playback_url"] = app._build_hls_proxy_url(
                            info["upstream_url"],
                            referer=info.get("referer", ""),
                            origin=info.get("origin", ""),
                            live_edge=True,
                        ) + cb
                        if info.get("backup_upstream_url"):
                            info["backup_playback_url"] = app._build_hls_proxy_url(
                                info["backup_upstream_url"],
                                referer=info.get("referer", ""),
                                origin=info.get("origin", ""),
                                live_edge=True,
                            ) + cb
                        self._send_json(200, info)
                        return

                    if path == "/api/v1/twitch/vod-stream":
                        vid = (qs.get("vod_id") or [""])[0]
                        ch = (qs.get("channel") or [""])[0]
                        qual = (qs.get("quality") or [""])[0]
                        info = app.twitch_adapter.extract_vod_stream(vid, channel=ch, preferred_quality=qual)
                        info["playback_url"] = app._build_hls_proxy_url(
                            info["upstream_url"],
                            referer=info.get("referer", ""),
                            origin=info.get("origin", ""),
                        )
                        self._send_json(200, info)
                        return

                    if path == "/api/v1/twitch/settings":
                        self._send_json(200, app.twitch_adapter.get_twixy_settings())
                        return

                    if path == "/api/v1/twitch/emotes":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_chat.get_emotes(ch))
                        return

                    if path == "/api/v1/twitch/live-extras":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_chat.get_live_extras(ch))
                        return

                    if path == "/api/v1/twitch/clip/status":
                        ch = (qs.get("channel") or [""])[0]
                        self._send_json(200, app.twitch_adapter.get_clip_buffer_status(ch))
                        return

                    if path == "/api/v1/twitch/chat/events":
                        ch = (qs.get("channel") or [""])[0].strip().lower()
                        if not ch:
                            self._send_json(400, api_error("BAD_REQUEST", "Canale Twitch mancante.", retryable=False))
                            return
                        sess = app.twitch_chat.get_or_start_session(ch)
                        self.close_connection = True
                        try:
                            self.connection.settimeout(None)
                        except Exception:
                            pass
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "keep-alive")
                        self.end_headers()
                        q_sub = sess.add_subscriber()
                        try:
                            init_payload = {
                                "type": "init",
                                "status": sess.get_status(),
                                "history": sess.get_history(),
                            }
                            self.wfile.write(
                                ("event: chat\ndata: " + json.dumps(init_payload, ensure_ascii=False) + "\n\n").encode("utf-8")
                            )
                            self.wfile.flush()
                            while True:
                                try:
                                    frame_obj = q_sub.get(timeout=15.0)
                                    self.wfile.write(
                                        ("event: chat\ndata: " + json.dumps(frame_obj, ensure_ascii=False) + "\n\n").encode("utf-8")
                                    )
                                    self.wfile.flush()
                                except queue.Empty:
                                    self.wfile.write(b": heartbeat\n\n")
                                    self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                            pass
                        finally:
                            sess.remove_subscriber(q_sub)
                        return

                    # --- Sport (VAZN + logos_clean.zip + ITALIA + match details) ---
                    if path == "/api/v1/sport/logo":
                        rel = (qs.get("rel") or [""])[0].replace("\\", "/").lstrip("/")
                        logo_res = app.sport_adapter.read_logo_bytes(rel) if rel else None
                        if not logo_res:
                            self.send_response(404)
                            self._cors_headers()
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        img_bytes, ct = logo_res
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", ct)
                        self.send_header("Content-Length", str(len(img_bytes)))
                        self.send_header("Cache-Control", "public, max-age=604800, immutable")
                        self.end_headers()
                        self.wfile.write(img_bytes)
                        return

                    if path == "/api/v1/sport/matches":
                        st_raw = (qs.get("sport_type") or [""])[0]
                        st_id = int(st_raw) if st_raw.isdigit() else None
                        q = (qs.get("q") or [""])[0]
                        live_only = (qs.get("live_only") or ["0"])[0] == "1"
                        italy_only = (qs.get("italy_only") or ["0"])[0] == "1"
                        force = (qs.get("force") or ["0"])[0] == "1"
                        payload = app.sport_adapter.get_matches(
                            sport_type=st_id, query=q, live_only=live_only, italy_only=italy_only, force=force
                        )
                        payload["matches"] = [app._wrap_sport_match_images(m) for m in payload.get("matches") or []]
                        self._send_json(200, payload)
                        return

                    if path == "/api/v1/sport/match-details":
                        mid = int((qs.get("match_id") or ["0"])[0])
                        st_id = int((qs.get("sport_type") or ["1"])[0])
                        det = app.sport_adapter.get_match_details(mid, sport_type=st_id)
                        if isinstance(det.get("match"), dict):
                            det["match"] = app._wrap_sport_match_images(det["match"])
                        self._send_json(200, det)
                        return

                    if path == "/api/v1/sport/stream":
                        mid = int((qs.get("match_id") or ["0"])[0])
                        st_id = int((qs.get("sport_type") or ["1"])[0])
                        sidx = int((qs.get("stream_index") or ["0"])[0])
                        info = app.sport_adapter.extract_match_stream(mid, sport_type=st_id, stream_index=sidx)
                        if isinstance(info.get("match"), dict):
                            info["match"] = app._wrap_sport_match_images(info["match"])
                        cb = f"&_m={mid}&_s={sidx}&_ts={int(time.time() * 1000)}"
                        if info["stream_type"] == "hls":
                            info["playback_url"] = app._build_hls_proxy_url(
                                info["upstream_url"],
                                referer=info.get("referer", ""),
                                origin=info.get("origin", ""),
                            ) + cb
                        else:
                            info["playback_url"] = app._build_media_proxy_url(
                                info["upstream_url"],
                                referer=info.get("referer", ""),
                            ) + cb
                        self._send_json(200, info)
                        return

                    # --- Bookmarks ---
                    if path == "/api/v1/bookmarks":
                        self._send_json(200, app.bookmarks.list_all())
                        return

                    # --- Proxy Immagini (stemmi squadre VAZN con Referer & cache) ---
                    if path == "/api/v1/proxy/image":
                        raw_target = (qs.get("url") or [""])[0]
                        target_url = app.sport_adapter.normalize_logo_url(raw_target)
                        ref = (qs.get("referer") or [""])[0]
                        if not target_url.startswith(("http://", "https://")):
                            self.send_response(400)
                            self._cors_headers()
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return

                        cache_key = hashlib.sha256(target_url.encode("utf-8")).hexdigest()
                        with app._img_lock:
                            cached = app._img_cache.get(cache_key)
                        if cached is not None:
                            img_bytes, ct = cached
                            self.send_response(200)
                            self._cors_headers()
                            self.send_header("Content-Type", ct)
                            self.send_header("Content-Length", str(len(img_bytes)))
                            self.send_header("Cache-Control", "public, max-age=86400")
                            self.end_headers()
                            self.wfile.write(img_bytes)
                            return

                        u_parts = urllib.parse.urlsplit(target_url)
                        hdrs = {
                            "Accept": "image/avif,image/webp,image/png,image/svg+xml,image/*,*/*;q=0.8",
                            "Referer": ref or f"{u_parts.scheme}://{u_parts.netloc}/",
                        }
                        up = app._get_proxy_http().get(target_url, headers=hdrs, timeout=(4.0, 8.0))
                        if up.status_code != 200 or not up.content:
                            self.send_response(404)
                            self._cors_headers()
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return

                        ct = str(up.headers.get("Content-Type") or "image/png").split(";")[0].strip()
                        if not ct.startswith("image/"):
                            ct = "image/svg+xml" if target_url.lower().endswith(".svg") else "image/png"
                        img_bytes = up.content
                        with app._img_lock:
                            if len(app._img_cache) >= 600:
                                app._img_cache.pop(next(iter(app._img_cache)))
                            app._img_cache[cache_key] = (img_bytes, ct)

                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", ct)
                        self.send_header("Content-Length", str(len(img_bytes)))
                        self.send_header("Cache-Control", "public, max-age=86400")
                        self.end_headers()
                        self.wfile.write(img_bytes)
                        return

                    # --- Proxy HLS (riscrive m3u8 e inoltra segmenti con Referer/Origin + CORS + Low-Latency live_edge) ---
                    if path == "/api/v1/proxy/hls":
                        target_url = (qs.get("url") or [""])[0]
                        ref = (qs.get("referer") or [""])[0]
                        orig = (qs.get("origin") or [""])[0]
                        live_edge = (qs.get("live_edge") or ["0"])[0] == "1"
                        if not target_url.startswith(("http://", "https://")):
                            self._send_json(400, api_error("BAD_URL", "URL proxy non valido.", retryable=False))
                            return
                        hdrs: Dict[str, str] = {}
                        if ref:
                            hdrs["Referer"] = ref
                        if orig:
                            hdrs["Origin"] = orig
                        up = app._get_proxy_http().get(target_url, headers=hdrs, timeout=(4.0, 12.0), stream=True)
                        try:
                            ct = str(up.headers.get("Content-Type") or "application/octet-stream")
                            target_path = urllib.parse.urlsplit(target_url).path.lower()
                            is_m3u8 = (
                                "mpegurl" in ct.lower()
                                or target_path.endswith(".m3u8")
                                or "/playlist/" in target_path
                            )
                            if is_m3u8 and up.status_code == 200:
                                text = up.text
                                if "#EXTM3U" in text:
                                    if live_edge:
                                        text = _trim_live_m3u8_tail(text, keep_segments=8)
                                    rewritten = rewrite_m3u8_for_proxy(
                                        text, target_url, app.media_base_url(), app.secret_token, ref, orig
                                    ).encode("utf-8")
                                    self.send_response(up.status_code)
                                    self._cors_headers()
                                    self.send_header("Content-Type", "application/vnd.apple.mpegurl; charset=utf-8")
                                    self.send_header("Content-Length", str(len(rewritten)))
                                    self.send_header("Cache-Control", "no-store")
                                    self.end_headers()
                                    try:
                                        self.wfile.write(rewritten)
                                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                                        self.close_connection = True
                                    return
                            cl = up.headers.get("Content-Length")
                            self.send_response(up.status_code)
                            self._cors_headers()
                            self.send_header("Content-Type", ct)
                            if cl:
                                self.send_header("Content-Length", cl)
                                self.send_header("Cache-Control", "no-store")
                                self.end_headers()
                                try:
                                    for chunk in up.iter_content(chunk_size=65536):
                                        if chunk:
                                            self.wfile.write(chunk)
                                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                                    self.close_connection = True
                            else:
                                data = up.content
                                self.send_header("Content-Length", str(len(data)))
                                self.send_header("Cache-Control", "no-store")
                                self.end_headers()
                                try:
                                    self.wfile.write(data)
                                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                                    self.close_connection = True
                        finally:
                            up.close()
                        return

                    # --- Proxy MP4/Media con supporto completo HTTP Range (seek istantaneo + YouTube) ---
                    if path == "/api/v1/proxy/media":
                        target_url = (qs.get("url") or [""])[0]
                        ref = (qs.get("referer") or [""])[0]
                        orig = (qs.get("origin") or [""])[0]
                        if not target_url.startswith(("http://", "https://")):
                            self._send_json(400, api_error("BAD_URL", "URL media non valido.", retryable=False))
                            return
                        hdrs = {}
                        if ref:
                            hdrs["Referer"] = ref
                        if orig:
                            hdrs["Origin"] = orig
                        if self.headers.get("Range"):
                            hdrs["Range"] = self.headers["Range"]
                        self.close_connection = True
                        up = app._get_proxy_http().get(target_url, headers=hdrs, timeout=(4.5, 16.0), stream=True)
                        self.send_response(up.status_code)
                        self._cors_headers()
                        self.send_header("Connection", "close")
                        for h_name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                            if up.headers.get(h_name):
                                self.send_header(h_name, up.headers[h_name])
                        if not up.headers.get("Accept-Ranges"):
                            self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                        try:
                            for chunk in up.iter_content(chunk_size=65536):
                                if chunk:
                                    self.wfile.write(chunk)
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                            pass
                        finally:
                            up.close()
                        return

                    # --- Bridge YouTube Embed (origine HTTP locale per IFrame API affidabile anche su file://) ---
                    if path == "/api/v1/youtube/embed":
                        raw_vid = (qs.get("v") or [""])[0].strip()
                        if not raw_vid or len(raw_vid) > 32 or not all(c.isalnum() or c in "-_" for c in raw_vid):
                            self._send_json(400, api_error("BAD_REQUEST", "ID video YouTube non valido.", retryable=False))
                            return
                        autoplay = 0 if (qs.get("paused") or ["0"])[0] == "1" else (1 if (qs.get("autoplay") or ["1"])[0] != "0" else 0)
                        try:
                            start_sec = max(0, int(float((qs.get("start") or ["0"])[0] or 0)))
                        except Exception:
                            start_sec = 0
                        vid_json = json.dumps(raw_vid)
                        html = f"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8" />
<meta name="referrer" content="strict-origin-when-cross-origin" />
<style>
  html, body, #yt-root {{
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: #000; overflow: hidden;
  }}
  body.hide-cursor, body.hide-cursor * {{ cursor: none !important; }}
  #yt-root iframe {{ width: 100%; height: 100%; border: 0; display: block; }}
</style>
</head>
<body>
<div id="yt-root"></div>
<script>
(function() {{
  var videoId = {vid_json};
  var autoplay = {autoplay};
  var startSec = {start_sec};
  var player = null;
  var ready = false;
  var pendingCmd = null;
  var cursorTimer = null;

  var lastActivityAt = 0;
  function bumpCursor() {{
    document.body.classList.remove('hide-cursor');
    var now = Date.now();
    if (now - lastActivityAt > 300) {{
      lastActivityAt = now;
      postToParent({{ type: 'activity' }});
    }}
    if (cursorTimer) clearTimeout(cursorTimer);
    cursorTimer = setTimeout(function() {{
      document.body.classList.add('hide-cursor');
    }}, 2000);
  }}
  window.addEventListener('mousemove', bumpCursor, {{ passive: true }});
  window.addEventListener('mousedown', bumpCursor, {{ passive: true }});
  bumpCursor();

  function postToParent(payload) {{
    try {{
      window.parent.postMessage(Object.assign({{ scenaYt: true }}, payload), '*');
    }} catch (e) {{}}
  }}

  function emitState(extra) {{
    if (!player || !ready) return;
    try {{
      var cur = Number(player.getCurrentTime ? player.getCurrentTime() : 0) || 0;
      var dur = Number(player.getDuration ? player.getDuration() : 0) || 0;
      var st = Number(player.getPlayerState ? player.getPlayerState() : -1);
      postToParent(Object.assign({{ type: 'state', currentTime: cur, duration: dur, playerState: st }}, extra || {{}}));
    }} catch (e) {{}}
  }}

  function applyCommand(msg) {{
    if (!msg || !msg.cmd) return;
    if (!ready || !player) {{
      pendingCmd = msg;
      return;
    }}
    try {{
      if (typeof msg.sec === 'number' && isFinite(msg.sec) && msg.sec >= 0) {{
        var cur = Number(player.getCurrentTime ? player.getCurrentTime() : 0) || 0;
        var thr = typeof msg.threshold === 'number' ? msg.threshold : 0.45;
        if (msg.forceSeek || Math.abs(cur - msg.sec) > thr) {{
          player.seekTo(msg.sec, true);
        }}
      }}
      if (msg.cmd === 'pause' || msg.paused === true) {{
        player.pauseVideo();
      }} else if (msg.cmd === 'play' || msg.paused === false) {{
        player.playVideo();
      }}
    }} catch (e) {{}}
  }}

  window.addEventListener('message', function(ev) {{
    var data = ev.data;
    if (typeof data === 'string') {{
      try {{ data = JSON.parse(data); }} catch (e) {{ return; }}
    }}
    if (!data || typeof data !== 'object' || !data.scenaYt) return;
    applyCommand(data);
  }});

  window.onYouTubeIframeAPIReady = function() {{
    player = new YT.Player('yt-root', {{
      videoId: videoId,
      host: 'https://www.youtube-nocookie.com',
      playerVars: {{
        autoplay: autoplay,
        rel: 0,
        enablejsapi: 1,
        playsinline: 1,
        origin: window.location.origin,
        start: startSec > 0 ? startSec : undefined
      }},
      events: {{
        onReady: function() {{
          ready = true;
          postToParent({{ type: 'ready' }});
          if (pendingCmd) {{
            var cmd = pendingCmd;
            pendingCmd = null;
            applyCommand(cmd);
          }} else if (autoplay === 0) {{
            try {{ player.pauseVideo(); }} catch (e) {{}}
          }}
          emitState();
          setInterval(function() {{ emitState(); }}, 250);
        }},
        onStateChange: function(ev) {{
          emitState({{ playerState: ev.data }});
        }}
      }}
    }});
  }};

  var tag = document.createElement('script');
  tag.src = 'https://www.youtube.com/iframe_api';
  document.head.appendChild(tag);
}})();
</script>
</body>
</html>
""".encode("utf-8")
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(html)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(html)
                        return

                    # --- WatchParty State & SSE ---
                    if path == "/api/v1/watchparty/state":
                        self._send_json(200, app.wp_session.get_state())
                        return

                    if path == "/api/v1/watchparty/events":
                        self.close_connection = True
                        try:
                            self.connection.settimeout(None)
                        except Exception:
                            pass
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "keep-alive")
                        self.end_headers()
                        q = app._add_wp_sse_client()
                        try:
                            init_frame = (
                                "event: state\ndata: "
                                + json.dumps({"event": {"event": "init"}, "state": app.wp_session.get_state()}, ensure_ascii=False)
                                + "\n\n"
                            ).encode("utf-8")
                            self.wfile.write(init_frame)
                            self.wfile.flush()
                            while True:
                                try:
                                    payload = q.get(timeout=15.0)
                                    frame = (
                                        "event: wp\ndata: "
                                        + json.dumps(payload, ensure_ascii=False)
                                        + "\n\n"
                                    ).encode("utf-8")
                                    self.wfile.write(frame)
                                    self.wfile.flush()
                                except queue.Empty:
                                    self.wfile.write(b": heartbeat\n\n")
                                    self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                            pass
                        finally:
                            app._remove_wp_sse_client(q)
                        return

                    # --- Store & Moduli (GET) ---
                    if path == "/api/v1/store/overview":
                        refresh = (qs.get("refresh") or ["0"])[0] == "1"
                        mark_seen = (qs.get("mark_seen") or ["0"])[0] == "1"
                        self._send_json(200, app.module_manager.get_store_overview(refresh=refresh, mark_seen=mark_seen))
                        return

                    if path == "/api/v1/store/icon":
                        mid = (qs.get("id") or [""])[0].strip()
                        mdir = app.module_manager.get_active_dir(mid) if mid else None
                        mf = app.module_manager.get_manifest(mid) if mid else None
                        icon_rel = str((mf or {}).get("icon") or "icon.png")
                        icon_fp = (mdir / icon_rel).resolve() if mdir else None
                        if mdir and icon_fp and icon_fp.is_file():
                            try:
                                icon_fp.relative_to(mdir.resolve())
                                data = icon_fp.read_bytes()
                                self.send_response(200)
                                self._cors_headers()
                                self.send_header("Content-Type", "image/png")
                                self.send_header("Content-Length", str(len(data)))
                                self.send_header("Cache-Control", "public, max-age=3600")
                                self.end_headers()
                                self.wfile.write(data)
                                return
                            except Exception:
                                pass
                        self.send_response(404)
                        self._cors_headers()
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return

                    if path.startswith("/api/v1/modules/"):
                        parts = [p for p in path[len("/api/v1/modules/") :].split("/") if p]
                        if len(parts) == 2:
                            mod_id, action = parts[0], parts[1]
                            adapter = app.module_manager.get_adapter(mod_id)
                            if adapter is None:
                                self._send_json(
                                    404,
                                    api_error("MODULE_NOT_INSTALLED", f"Modulo '{mod_id}' non installato.", retryable=False),
                                )
                                return
                            if action == "home" and callable(getattr(adapter, "home", None)):
                                self._send_json(200, adapter.home())
                                return
                            if action == "search" and callable(getattr(adapter, "search", None)):
                                q = (qs.get("q") or [""])[0]
                                self._send_json(200, adapter.search(q))
                                return
                            if action == "details" and callable(getattr(adapter, "details", None)):
                                item_id = (qs.get("id") or [""])[0]
                                self._send_json(200, adapter.details(item_id))
                                return
                            if action == "resolve" and callable(getattr(adapter, "resolve", None)):
                                item_id = (qs.get("id") or [""])[0]
                                self._send_json(200, adapter.resolve(item_id, {}))
                                return

                    # --- Global Cast (Smart TV DLNA, Firestick ADB, Kodi, LAN URL) ---
                    if path == "/api/v1/history":
                        src = (qs.get("source") or [""])[0].strip().lower()
                        limit = int((qs.get("limit") or ["250"])[0] or 250)
                        self._send_json(200, app.watch_history.list_items(source=src, limit=limit))
                        return

                    if path == "/api/v1/cast/status":
                        self._send_json(200, app.cast_manager.get_status())
                        return

                    if path == "/api/v1/cast/devices":
                        self._send_json(200, app.cast_manager.discover_devices())
                        return

                    self._send_json(404, api_error("NOT_FOUND", f"Endpoint sconosciuto: {path}", retryable=False))
                except ModuleError as exc:
                    status_code = 404 if exc.code == "MODULE_NOT_INSTALLED" else 400
                    self._send_json(status_code, api_error(exc.code, exc.message, retryable=False))
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    self.close_connection = True
                except Exception as exc:
                    ename = type(exc).__name__
                    if ename == "DomainUnreachableError":
                        self._send_json(
                            503,
                            api_error(
                                "DOMAIN_UNREACHABLE",
                                str(exc),
                                retryable=True,
                                details={"domain": getattr(exc, "domain", "") or app._safe_sc_domain()},
                            ),
                        )
                    elif ename == "TwitchOfflineError":
                        self._send_json(
                            404,
                            api_error("CHANNEL_OFFLINE", str(exc), retryable=True, details={"channel": getattr(exc, "channel", "")}),
                        )
                    elif ename == "SportOfflineError":
                        self._send_json(404, api_error("CHANNEL_OFFLINE", str(exc), retryable=True))
                    elif ename == "StreamNotFoundError":
                        self._send_json(404, api_error("STREAM_NOT_FOUND", str(exc), retryable=True))
                    elif ename == "AnimeUnionError":
                        self._send_json(502, api_error("ANIMEUNION_ERROR", str(exc), retryable=True))
                    elif ename in ("TwitchAdapterError", "SportAdapterError"):
                        self._send_json(502, api_error("SOURCE_UNAVAILABLE", str(exc), retryable=True))
                    else:
                        self._send_json(500, api_error("INTERNAL_ERROR", str(exc), retryable=True))

            def do_POST(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/")
                qs = urllib.parse.parse_qs(parsed.query)
                if not app._verify_token(self.headers, qs):
                    self._send_json(401, api_error("UNAUTHORIZED", "Token backend mancante o non valido.", retryable=False))
                    return
                try:
                    body = self._read_json()

                    # --- Twitch OAuth & Favorites ---
                    if path == "/api/v1/twitch/auth/device":
                        self._send_json(200, app.twitch_adapter.start_device_auth())
                        return

                    if path == "/api/v1/twitch/auth/poll":
                        res = app.twitch_adapter.poll_device_auth(str(body.get("device_code") or ""))
                        if res.get("status") == "authorized":
                            app.twitch_chat.reconnect_all_for_auth_change()
                        self._send_json(200, res)
                        return

                    if path == "/api/v1/twitch/auth/token":
                        res = app.twitch_adapter.login_with_token(str(body.get("token") or ""))
                        app.twitch_chat.reconnect_all_for_auth_change()
                        self._send_json(200, res)
                        return

                    if path == "/api/v1/twitch/auth/logout":
                        res = app.twitch_adapter.logout()
                        app.twitch_chat.reconnect_all_for_auth_change()
                        self._send_json(200, res)
                        return

                    if path == "/api/v1/twitch/favorites/toggle":
                        self._send_json(200, app.twitch_adapter.toggle_favorite(str(body.get("channel") or "")))
                        return

                    if path == "/api/v1/twitch/settings":
                        self._send_json(200, app.twitch_adapter.update_twixy_settings(body))
                        return

                    if path == "/api/v1/twitch/chat/send":
                        ch = str(body.get("channel") or "")
                        txt = str(body.get("text") or "")
                        self._send_json(200, app.twitch_chat.send_message(ch, txt))
                        return

                    if path == "/api/v1/twitch/clip":
                        ch = str(body.get("channel") or "")
                        title = str(body.get("title") or "")
                        dur = int(body.get("duration_sec") or 30)
                        self._send_json(200, app.twitch_adapter.create_clip(ch, title=title, duration_sec=dur))
                        return

                    # --- Settings ---
                    if path == "/api/v1/settings":
                        cfg = load_local_config()
                        if "theme" in body and body["theme"] in ("dark", "black", "light"):
                            cfg["theme"] = body["theme"]
                        if "watch_party_nickname" in body:
                            cfg["watch_party_nickname"] = str(body["watch_party_nickname"] or "Utente")[:32]
                        if "watch_party_link_base_url" in body:
                            cfg["watch_party_link_base_url"] = str(body["watch_party_link_base_url"] or "").strip()[:240]
                        if "store_catalog_url" in body:
                            cfg["store_catalog_url"] = str(body["store_catalog_url"] or "").strip()[:300]
                        if "store_channel" in body and body["store_channel"] in ("stable", "beta"):
                            cfg["store_channel"] = body["store_channel"]
                        if "watch_party_custom_broker" in body:
                            raw_cb = body["watch_party_custom_broker"]
                            if isinstance(raw_cb, dict):
                                prev = parse_custom_broker(cfg.get("watch_party_custom_broker")) if cfg.get("watch_party_custom_broker") else None
                                host = str(raw_cb.get("host") or "").strip()
                                if not host:
                                    cfg["watch_party_custom_broker"] = ""
                                else:
                                    new_pw = str(raw_cb.get("password") or "")
                                    if raw_cb.get("clear_password"):
                                        pw_final = ""
                                    elif new_pw:
                                        pw_final = new_pw
                                    else:
                                        pw_final = str((prev or {}).get("password") or "")
                                    cfg["watch_party_custom_broker"] = {
                                        "host": host,
                                        "port": int(raw_cb.get("port") or 8883),
                                        "mode": "tls",
                                        "username": str(raw_cb.get("username") or "").strip(),
                                        "password": pw_final,
                                    }
                            else:
                                cfg["watch_party_custom_broker"] = str(raw_cb or "").strip()
                        if "bookmarks_check_interval_min" in body:
                            cfg["bookmarks_check_interval_min"] = max(5, int(body["bookmarks_check_interval_min"] or 15))
                        if "history_enabled" in body and isinstance(body["history_enabled"], dict):
                            cur_he = dict(app.watch_history.get_enabled_map())
                            for k, v in body["history_enabled"].items():
                                cur_he[str(k).strip().lower()] = bool(v)
                            cfg["history_enabled"] = cur_he
                        save_local_config(cfg)
                        if "streaming_community_override" in body:
                            sc_ad = app.module_manager.get_adapter("movies_tv")
                            if sc_ad is not None and callable(getattr(sc_ad, "set_domain_override", None)):
                                sc_ad.set_domain_override(str(body["streaming_community_override"] or ""))
                            else:
                                cfg["streaming_community_override"] = str(body["streaming_community_override"] or "").strip()
                                save_local_config(cfg)
                        cfg = load_local_config()
                        self._send_json(200, {
                            "ok": True,
                            "settings": {
                                "theme": cfg.get("theme", "dark"),
                                "streaming_community_domain": app._safe_sc_domain(),
                                "streaming_community_override": cfg.get("streaming_community_override", ""),
                                "streaming_community_domain_checked_at": cfg.get("streaming_community_domain_checked_at", 0),
                                "watch_party_nickname": cfg.get("watch_party_nickname", "Utente"),
                                "watch_party_custom_broker": _public_custom_broker(cfg.get("watch_party_custom_broker")),
                                "watch_party_link_base_url": cfg.get("watch_party_link_base_url", DEFAULT_WP_LINK_BASE_URL),
                                "store_catalog_url": cfg.get("store_catalog_url", ""),
                                "store_channel": cfg.get("store_channel", "stable"),
                                "bookmarks_check_interval_min": cfg.get("bookmarks_check_interval_min", 15),
                                "history_enabled": app.watch_history.get_enabled_map(),
                            },
                        })
                        return

                    # --- Cronologia visualizzazioni ---
                    if path == "/api/v1/history/record":
                        self._send_json(200, app.watch_history.record(body))
                        return

                    if path == "/api/v1/history/clear":
                        self._send_json(200, app.watch_history.clear(str(body.get("source") or "")))
                        return

                    # --- Bookmarks ---
                    if path == "/api/v1/bookmarks":
                        self._send_json(200, app.bookmarks.upsert(body))
                        return

                    if path == "/api/v1/bookmarks/check":
                        self._send_json(200, app.bookmarks.check_releases())
                        return

                    if path == "/api/v1/bookmarks/mark-seen":
                        self._send_json(200, app.bookmarks.mark_seen(str(body.get("id") or "")))
                        return

                    if path == "/api/v1/bookmarks/remove":
                        self._send_json(200, app.bookmarks.remove(str(body.get("id") or "")))
                        return

                    if path == "/api/v1/bookmarks/watched":
                        raw_season = body.get("season")
                        season_val = int(raw_season) if raw_season is not None and str(raw_season).strip() != "" else None
                        self._send_json(
                            200,
                            app.bookmarks.update_watched(
                                str(body.get("id") or ""),
                                delta=int(body.get("delta") if body.get("delta") is not None else 1),
                                mark_all=bool(body.get("mark_all", False)),
                                reset=bool(body.get("reset", False)),
                                season=season_val,
                            ),
                        )
                        return

                    # --- WatchParty ---
                    if path == "/api/v1/watchparty/create":
                        st = app.wp_session.create_room(nickname=str(body.get("nickname") or "Leader"))
                        self._send_json(200, st)
                        return
                    if path == "/api/v1/watchparty/join":
                        st = app.wp_session.join_room(
                            invite_or_code=str(body.get("invite") or ""),
                            nickname=str(body.get("nickname") or "Peer"),
                        )
                        self._send_json(200, st)
                        return
                    if path == "/api/v1/watchparty/leave":
                        app.wp_session.leave()
                        self._send_json(200, app.wp_session.get_state())
                        return
                    if path == "/api/v1/watchparty/reconnect":
                        st = app.wp_session.reconnect()
                        self._send_json(200, st)
                        return
                    if path == "/api/v1/watchparty/req-sync":
                        app.wp_session.request_sync()
                        self._send_json(200, app.wp_session.get_state())
                        return
                    if path == "/api/v1/watchparty/media":
                        src_id = str(body.get("source") or "").strip().lower()
                        mf = app.module_manager.get_manifest(src_id) if src_id else None
                        mod_ver = str(body.get("module_version") or (mf or {}).get("version") or "").strip()
                        raw_proto = body.get("watchparty_protocol")
                        if raw_proto is None:
                            raw_proto = (mf or {}).get("watchparty_protocol", WATCHPARTY_PROTOCOL)
                        app.wp_session.send_media(
                            source=src_id,
                            media_id=str(body.get("media_id") or ""),
                            title=str(body.get("title") or ""),
                            pos_ms=int(body.get("pos_ms") or 0),
                            paused=bool(body.get("paused", False)),
                            extra=body.get("extra"),
                            module_version=mod_ver,
                            watchparty_protocol=int(raw_proto or WATCHPARTY_PROTOCOL),
                        )
                        self._send_json(200, app.wp_session.get_state())
                        return
                    if path == "/api/v1/watchparty/control":
                        app.wp_session.send_playback_control(
                            action=str(body.get("action") or "sync"),
                            pos_ms=int(body.get("pos_ms") or 0),
                            paused=bool(body.get("paused", False)),
                        )
                        self._send_json(200, app.wp_session.get_state())
                        return
                    if path == "/api/v1/watchparty/chat":
                        txt = str(body.get("text") or "").strip()
                        if txt and not app.wp_session.send_chat(txt):
                            self._send_json(
                                429,
                                api_error("CHAT_RATE_LIMIT", "Stai scrivendo troppo in fretta", retryable=True),
                            )
                            return
                        self._send_json(200, app.wp_session.get_state())
                        return

                    # --- Store & Moduli (POST) ---
                    if path == "/api/v1/store/install":
                        mid = str(body.get("module_id") or "").strip()
                        res = app.module_manager.install_from_catalog(mid)
                        self._send_json(200, {**res, "overview": app.module_manager.get_store_overview()})
                        return
                    if path == "/api/v1/store/update-all":
                        ov = app.module_manager.get_store_overview(refresh=True)
                        updated: List[str] = []
                        failed: List[Dict[str, str]] = []
                        for upd in ov.get("updates") or []:
                            if not upd.get("core_compatible"):
                                failed.append({"id": upd["id"], "error": upd.get("core_requirement_message", "Core non compatibile")})
                                continue
                            try:
                                app.module_manager.install_from_catalog(upd["id"])
                                updated.append(upd["id"])
                            except Exception as exc:
                                failed.append({"id": upd["id"], "error": str(exc)})
                        self._send_json(200, {
                            "ok": True,
                            "updated": updated,
                            "failed": failed,
                            "overview": app.module_manager.get_store_overview(),
                        })
                        return
                    if path == "/api/v1/store/uninstall":
                        mid = str(body.get("module_id") or "").strip()
                        res = app.module_manager.uninstall_module(mid)
                        self._send_json(200, {**res, "overview": app.module_manager.get_store_overview()})
                        return
                    if path == "/api/v1/store/install-zip":
                        zp = Path(str(body.get("zip_path") or "").strip())
                        sig_b64 = str(body.get("sig_b64") or "").strip()
                        if not sig_b64:
                            sig_fp = Path(str(zp) + ".sig")
                            if sig_fp.is_file():
                                sig_b64 = sig_fp.read_text(encoding="utf-8").strip()
                        res = app.module_manager.install_from_zip(zp, sig_b64=sig_b64, require_signature=True)
                        self._send_json(200, {**res, "overview": app.module_manager.get_store_overview()})
                        return

                    # --- Global Cast (POST) ---
                    if path == "/api/v1/cast/prepare":
                        self._send_json(200, app.cast_manager.prepare_stream(body.get("media") or body))
                        return
                    if path == "/api/v1/cast/start":
                        self._send_json(
                            200,
                            app.cast_manager.start_cast(body.get("device") or {}, body.get("media") or {}),
                        )
                        return
                    if path == "/api/v1/cast/stop":
                        self._send_json(200, app.cast_manager.stop_cast())
                        return
                    if path == "/api/v1/cast/manual":
                        self._send_json(
                            200,
                            app.cast_manager.add_manual_device(
                                name=str(body.get("name") or ""),
                                ip=str(body.get("ip") or ""),
                                port=int(body.get("port") or 5555),
                            ),
                        )
                        return

                    self._send_json(404, api_error("NOT_FOUND", f"Endpoint sconosciuto: {path}", retryable=False))
                except ModuleError as exc:
                    status_code = 404 if exc.code == "MODULE_NOT_INSTALLED" else 400
                    self._send_json(status_code, api_error(exc.code, exc.message, retryable=False))
                except Exception as exc:
                    ename = type(exc).__name__
                    code = "TWITCH_ERROR" if ename == "TwitchAdapterError" else "BAD_REQUEST"
                    self._send_json(400, api_error(code, str(exc), retryable=True))

            def do_DELETE(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = parsed.path.rstrip("/")
                qs = urllib.parse.parse_qs(parsed.query)
                if not app._verify_token(self.headers, qs):
                    self._send_json(401, api_error("UNAUTHORIZED", "Token backend mancante o non valido.", retryable=False))
                    return
                try:
                    if path.startswith("/api/v1/bookmarks/"):
                        bm_id = urllib.parse.unquote(path[len("/api/v1/bookmarks/") :])
                        self._send_json(200, app.bookmarks.remove(bm_id))
                        return
                    if path.startswith("/api/v1/history/"):
                        hid = urllib.parse.unquote(path[len("/api/v1/history/") :])
                        self._send_json(200, app.watch_history.remove(hid))
                        return
                    if path.startswith("/api/v1/cast/manual/"):
                        ip_val = urllib.parse.unquote(path[len("/api/v1/cast/manual/") :])
                        self._send_json(200, app.cast_manager.remove_manual_device(ip_val))
                        return

                    self._send_json(404, api_error("NOT_FOUND", f"Endpoint sconosciuto: {path}", retryable=False))
                except Exception as exc:
                    self._send_json(400, api_error("BAD_REQUEST", str(exc), retryable=True))

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = _DaemonHTTPServer((self.host, self.port), Handler)
        self.port = int(self.server.server_address[1])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

        # Porta dedicata al proxy HLS/Media/Immagini: isola il pool di 6 connessioni HTTP/1.1 di Chromium da API e SSE
        self.media_server = _DaemonHTTPServer((self.host, 0), Handler)
        self.media_port = int(self.media_server.server_address[1])
        threading.Thread(target=self.media_server.serve_forever, daemon=True).start()
        return self.port

    def shutdown(self) -> None:
        self._catalog_stop_ev.set()
        self.cast_manager.shutdown()
        self.bookmarks.stop()
        self.wp_session.leave()
        tw = self.module_manager.get_adapter("twitch")
        if tw is not None and callable(getattr(tw, "shutdown", None)):
            try:
                tw.shutdown()
            except Exception:
                pass
        sp = self.module_manager.get_adapter("sport")
        if sp is not None and callable(getattr(sp, "close", None)):
            try:
                sp.close()
            except Exception:
                pass
        for srv_attr in ("media_server", "server"):
            srv_obj = getattr(self, srv_attr, None)
            if srv_obj is not None:
                try:
                    srv_obj.shutdown()
                    srv_obj.server_close()
                except Exception:
                    pass
                setattr(self, srv_attr, None)


def main() -> None:
    token = os.environ.get("SCENA_BACKEND_TOKEN", "").strip()
    srv = ScenaBackendServer(secret_token=token, host="127.0.0.1", port=0)
    port = srv.start()
    print(
        json.dumps({
            "ok": True,
            "host": "127.0.0.1",
            "port": port,
            "media_port": srv.media_port,
            "python": srv.python_version,
        }),
        flush=True,
    )
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()


if __name__ == "__main__":
    main()
```

## FILE: backend/sport_adapter.py
```python
"""Adapter SCENA per Sport Live & Calendario (VAZN FctvEngine + logos_clean + Detector ITALIA + Extra VAZN)."""

from __future__ import annotations

import json
import re
import sys
import threading
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import PROJECT_ROOT, RESOURCES_DIR, VENDOR_VAZN_DIR, ensure_vendor_paths


class SportAdapterError(RuntimeError):
    pass


class SportOfflineError(RuntimeError):
    pass


def _norm_text(text: Any) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _has_phrase(hay: str, phrase: str) -> bool:
    if not hay or not phrase:
        return False
    return re.search(rf"(?:^| ){re.escape(phrase)}(?:$| )", hay) is not None


# Mapping sport_type FCTV33 -> cartella sport reale di VAZN logos_clean (identico a vazn_gui.py)
_SPORT_TYPE_TO_LOGO_SLUG: Dict[int, str] = {
    1: "soccer",
    2: "basketball",
    3: "tennis",
    4: "baseball",
    6: "cricket",
    7: "motorsport",
    8: "rugby",
    9: "american-football",
    11: "hockey",
    13: "volleyball",
    14: "mma",
    15: "cycling",
    16: "handball",
    17: "golf",
}

_INDIVIDUAL_SPORT_KEYWORDS = (
    "tennis", "box", "mma", "ufc", "golf", "dart", "snooker",
    "f1", "moto", "motor", "cicl", "cycl", "ping", "table", "combatt",
)

_TEAM_LOGO_ALIASES: Dict[str, Tuple[str, ...]] = {
    "psg": ("paris saint germain", "paris sg"),
    "paris sg": ("paris saint germain", "psg"),
    "paris saint germain": ("psg", "paris sg"),
    "roma": ("as roma",),
    "as roma": ("roma",),
    "inter": ("inter milan", "internazionale", "fc internazionale"),
    "internazionale": ("inter", "inter milan"),
    "milan": ("ac milan",),
    "ac milan": ("milan",),
    "juve": ("juventus",),
    "juventus": ("juve",),
    "napoli": ("ssc napoli",),
    "lazio": ("ss lazio",),
    "barca": ("barcelona", "fc barcelona"),
    "barcelona": ("barca", "fc barcelona"),
    "barcellona": ("barcelona", "fc barcelona"),
    "real": ("real madrid",),
    "real madrid": ("real madrid cf",),
    "man utd": ("manchester united", "man united"),
    "man united": ("manchester united", "man utd"),
    "man city": ("manchester city",),
    "spurs": ("tottenham hotspur", "tottenham"),
    "bayern": ("bayern munich", "bayern monaco", "fc bayern munich"),
    "bayern monaco": ("bayern munich", "bayern"),
    "atletico": ("atletico madrid",),
    "marsiglia": ("olympique marseille", "marseille"),
    "lione": ("olympique lyonnais", "lyon"),
    "lipsia": ("rb leipzig",),
    "stella rossa": ("crvena zvezda",),
    "siviglia": ("sevilla",),
    "stoccarda": ("vfb stuttgart",),
    "francoforte": ("eintracht frankfurt",),
    "friburgo": ("sc freiburg",),
    "salisburgo": ("red bull salzburg",),
    "basilea": ("fc basel",),
    "copenaghen": ("fc copenhagen",),
    "dinamo kiev": ("dynamo kyiv",),
    "dinamo zagabria": ("dinamo zagreb",),
    "sparta praga": ("sparta prague",),
    "slavia praga": ("slavia prague",),
    "sporting lisbona": ("sporting cp",),
    "bruges": ("club brugge",),
    "lakers": ("los angeles lakers", "la lakers"),
    "celtics": ("boston celtics",),
    "warriors": ("golden state warriors",),
    "bulls": ("chicago bulls",),
    "knicks": ("new york knicks",),
    "heat": ("miami heat",),
    "nets": ("brooklyn nets",),
    "clippers": ("la clippers", "los angeles clippers"),
    "sixers": ("philadelphia 76ers",),
    "mavs": ("dallas mavericks",),
    "nuggets": ("denver nuggets",),
    "bucks": ("milwaukee bucks",),
    "suns": ("phoenix suns",),
    "thunder": ("oklahoma city thunder",),
}

_COUNTRY_ISO2_FALLBACK: Dict[str, str] = {
    "italy": "it", "italia": "it", "italian": "it", "ita": "it",
    "england": "gb-eng", "inghilterra": "gb-eng", "english": "gb-eng", "eng": "gb-eng",
    "scotland": "gb-sct", "scozia": "gb-sct", "scottish": "gb-sct", "sco": "gb-sct",
    "wales": "gb-wls", "galles": "gb-wls", "welsh": "gb-wls",
    "northern ireland": "gb-nir", "irlanda del nord": "gb-nir",
    "uk": "gb", "united kingdom": "gb", "great britain": "gb", "regno unito": "gb", "gbr": "gb",
    "spain": "es", "spagna": "es", "spanish": "es", "espana": "es", "esp": "es",
    "france": "fr", "francia": "fr", "french": "fr", "fra": "fr",
    "germany": "de", "germania": "de", "german": "de", "deutschland": "de", "ger": "de", "deu": "de",
    "portugal": "pt", "portogallo": "pt", "portuguese": "pt", "por": "pt",
    "netherlands": "nl", "olanda": "nl", "paesi bassi": "nl", "holland": "nl", "dutch": "nl", "ned": "nl",
    "belgium": "be", "belgio": "be", "belgian": "be", "bel": "be",
    "switzerland": "ch", "svizzera": "ch", "swiss": "ch", "sui": "ch",
    "austria": "at", "austrian": "at", "aut": "at",
    "brazil": "br", "brasile": "br", "brasil": "br", "brazilian": "br", "bra": "br",
    "argentina": "ar", "argentine": "ar", "arg": "ar",
    "usa": "us", "united states": "us", "stati uniti": "us", "american": "us",
    "canada": "ca", "canadian": "ca", "can": "ca",
    "mexico": "mx", "messico": "mx", "mexican": "mx", "mex": "mx",
    "uruguay": "uy", "colombia": "co", "chile": "cl", "cile": "cl", "peru": "pe", "ecuador": "ec", "paraguay": "py", "venezuela": "ve", "bolivia": "bo",
    "croatia": "hr", "croazia": "hr", "croatian": "hr", "cro": "hr",
    "serbia": "rs", "serbian": "rs", "srb": "rs",
    "poland": "pl", "polonia": "pl", "polish": "pl", "pol": "pl",
    "sweden": "se", "svezia": "se", "swedish": "se", "swe": "se",
    "norway": "no", "norvegia": "no", "norwegian": "no", "nor": "no",
    "denmark": "dk", "danimarca": "dk", "danish": "dk", "den": "dk",
    "finland": "fi", "finlandia": "fi", "finnish": "fi", "fin": "fi",
    "ireland": "ie", "irlanda": "ie", "republic of ireland": "ie", "irish": "ie", "irl": "ie",
    "greece": "gr", "grecia": "gr", "greek": "gr", "gre": "gr",
    "turkey": "tr", "turchia": "tr", "turkiye": "tr", "turkish": "tr", "tur": "tr",
    "ukraine": "ua", "ucraina": "ua", "ukrainian": "ua", "ukr": "ua",
    "russia": "ru", "russian": "ru", "rus": "ru",
    "czech republic": "cz", "czechia": "cz", "repubblica ceca": "cz", "cechia": "cz", "cze": "cz",
    "slovakia": "sk", "slovacchia": "sk", "svk": "sk",
    "slovenia": "si", "slo": "si",
    "hungary": "hu", "ungheria": "hu", "hun": "hu",
    "romania": "ro", "rou": "ro",
    "bulgaria": "bg", "bul": "bg",
    "bosnia": "ba", "bosnia and herzegovina": "ba", "bosnia erzegovina": "ba", "bih": "ba",
    "albania": "al", "albanian": "al", "alb": "al",
    "montenegro": "me", "north macedonia": "mk", "macedonia del nord": "mk", "kosovo": "xk",
    "iceland": "is", "islanda": "is", "cyprus": "cy", "cipro": "cy", "malta": "mt", "luxembourg": "lu", "lussemburgo": "lu",
    "israel": "il", "israele": "il", "georgia": "ge", "armenia": "am", "azerbaijan": "az", "kazakhstan": "kz",
    "japan": "jp", "giappone": "jp", "japanese": "jp", "jpn": "jp",
    "south korea": "kr", "corea del sud": "kr", "korea republic": "kr", "kor": "kr",
    "china": "cn", "cina": "cn", "chinese": "cn", "chn": "cn",
    "australia": "au", "australian": "au", "aus": "au",
    "new zealand": "nz", "nuova zelanda": "nz", "nzl": "nz",
    "india": "in", "ind": "in",
    "saudi arabia": "sa", "arabia saudita": "sa", "ksa": "sa", "qatar": "qa", "uae": "ae", "united arab emirates": "ae", "iran": "ir", "iraq": "iq",
    "morocco": "ma", "marocco": "ma", "mar": "ma",
    "egypt": "eg", "egitto": "eg", "egy": "eg",
    "algeria": "dz", "tunisia": "tn", "nigeria": "ng", "senegal": "sn", "ghana": "gh",
    "cameroon": "cm", "camerun": "cm", "ivory coast": "ci", "costa d avorio": "ci", "cote d ivoire": "ci",
    "south africa": "za", "sudafrica": "za", "rsa": "za",
    "europe": "eu", "europa": "eu", "uefa": "eu",
}

_PAREN_CODE_RX = re.compile(r"[\(\[]\s*([A-Za-z]{2,3})\s*[\)\]]")

_ITALY_COUNTRIES = frozenset(("italy", "italia", "italien", "italie", "ita"))

_ITALY_LEAGUE_PHRASES = (
    "coppa italia",
    "supercoppa italiana",
    "supercoppa italia",
    "serie a italia",
    "serie a enilive",
    "serie a tim",
    "serie bkt",
    "serie b italia",
    "serie c",
    "campionato primavera",
    "primavera 1",
    "primavera 2",
    "serie a femminile",
    "lega basket",
    "lba",
    "serie a2 basket",
    "superlega",
    "serie a1 femminile",
    "serie a1 volley",
    "serie a2 volley",
    "giro d italia",
    "milano sanremo",
    "tirreno adriatico",
    "strade bianche",
    "il lombardia",
    "internazionali bnl",
    "italian open",
    "atp roma",
    "wta roma",
    "atp finals turin",
    "atp finals torino",
    "gp d italia",
    "italian gp",
    "italian grand prix",
    "monza",
    "imola",
    "emilia romagna gp",
    "mugello",
    "misano",
    "san marino gp",
    "campionato italiano",
    "coppa italia serie c",
    "serie d",
)

# Squadre e scuderie italiane (nomi esatti normalizzati)
_ITALIAN_EXACT_NAMES: Set[str] = {
    "italy", "italia", "azzurri", "azzurre",
    "inter", "milan", "roma", "lazio", "napoli", "juventus", "juve", "atalanta",
    "fiorentina", "bologna", "torino", "udinese", "genoa", "cagliari", "empoli",
    "verona", "parma", "como", "lecce", "monza", "venezia", "sassuolo", "pisa",
    "spezia", "cremonese", "palermo", "bari", "brescia", "sampdoria", "salernitana",
    "frosinone", "modena", "cesena", "catanzaro", "cosenza", "reggiana", "mantova",
    "carrarese", "sudtirol", "cittadella", "vicenza", "padova", "triestina", "catania",
    "avellino", "benevento", "foggia", "pescara", "perugia", "ternana", "ascoli",
    "spal", "livorno", "novara", "trapani", "taranto", "potenza", "crotone", "messina",
    "rimini", "arezzo", "lucchese", "pontedera", "pineto", "entella", "torres", "lecco",
    "trento", "feralpisalo", "lumezzane", "renate", "pergolettese", "arzignano",
    "pianese", "gubbio", "carpi", "campobasso", "monopoli", "picerno", "giugliano",
    "sorrento", "casertana", "cavese", "altamura", "latina", "turris", "treviso",
    "piacenza", "civitanova", "conegliano", "scandicci", "chieri", "bergamo", "firenze",
    "pinerolo", "cuneo", "varese", "scafati", "pistoia", "cremona", "tortona", "sassari",
    "brindisi", "pesaro", "schio", "cantù", "cantu", "udine", "trieste", "zebre",
    "ferrari", "ducati", "aprilia", "lamborghini", "maserati", "prema", "trident",
}

# Frasi club, nazionali e scuderie italiane
_ITALIAN_TEAM_PHRASES: Tuple[str, ...] = (
    "inter milan", "fc internazionale", "internazionale milano", "ac milan", "as roma",
    "ss lazio", "ssc napoli", "juventus fc", "atalanta bc", "acf fiorentina", "bologna fc",
    "torino fc", "udinese calcio", "genoa cfc", "cagliari calcio", "empoli fc",
    "hellas verona", "parma calcio", "como 1907", "us lecce", "ac monza", "venezia fc",
    "us sassuolo", "pisa sc", "spezia calcio", "us cremonese", "palermo fc", "ssc bari",
    "brescia calcio", "uc sampdoria", "us salernitana", "frosinone calcio", "modena fc",
    "cesena fc", "us catanzaro", "cosenza calcio", "ac reggiana", "mantova 1911",
    "carrarese calcio", "fc sudtirol", "as cittadella", "juve stabia", "lr vicenza",
    "calcio padova", "us triestina", "catania fc", "us avellino", "benevento calcio",
    "calcio foggia", "delfino pescara", "ac perugia", "ternana calcio", "ascoli calcio",
    "virtus entella", "audace cerignola", "vis pesaro", "sestri levante", "giana erminio",
    "pro patria", "pro vercelli", "union clodiense", "alcione milano", "atalanta u23",
    "milan futuro", "juventus next gen", "italy u21", "italy u20", "italy u19", "italy u17",
    "italia u21", "italia u20", "italia u19", "italy women", "italia femminile",
    # Basket LBA / Eurolega
    "olimpia milano", "ea7 emporio armani", "armani milano", "virtus bologna",
    "virtus segafredo", "reyer venezia", "umana reyer", "dinamo sassari", "banco di sardegna",
    "pallacanestro brescia", "germani brescia", "aquila trento", "dolomiti energia",
    "derthona", "bertram tortona", "pallacanestro reggiana", "unahotels reggio",
    "pallacanestro varese", "openjobmetis varese", "trapani shark", "givova scafati",
    "napoli basket", "vanoli cremona", "nutribullet treviso", "fortitudo bologna",
    "famila schio", "virtus roma", "pallacanestro trieste", "pistoia basket",
    # Volley SuperLega / Serie A1
    "sir susa", "sir safety perugia", "itas trentino", "trentino volley", "lube civitanova",
    "cucine lube", "gas sales piacenza", "modena volley", "verona volley", "allianz milano",
    "vero volley", "mint vero volley", "padova volley", "cisterna volley", "prisma taranto",
    "imoco conegliano", "prosecco doc imoco", "savino del bene", "igor gorgonzola novara",
    "busto arsizio", "vallefoglia", "roma volley",
    # Rugby / Pallanuoto / Hockey
    "benetton treviso", "benetton rugby", "zebre parma", "petrarca padova", "femi cz rovigo",
    "pro recco", "an brescia", "rari nantes savona", "hc bolzano", "hc pustertal", "asiago hockey",
    # Motorsport
    "scuderia ferrari", "ferrari af corse", "ducati lenovo", "gresini racing", "vr46 racing",
    "pertamina enduro vr46", "aprilia racing", "trackhouse aprilia", "pramac", "racing bulls",
)

# Atleti italiani (Tennis ATP/WTA, MotoGP/SBK, F1/F2/F3, Ciclismo, Sci, Nuoto, Atletica, NBA, MMA, Golf)
_ITALIAN_ATHLETE_PHRASES: Tuple[str, ...] = (
    # Tennis ATP
    "sinner", "jannik sinner", "musetti", "lorenzo musetti", "berrettini", "matteo berrettini",
    "cobolli", "flavio cobolli", "arnaldi", "matteo arnaldi", "sonego", "lorenzo sonego",
    "darderi", "luciano darderi", "luca nardi", "nardi", "mattia bellucci", "fognini",
    "fabio fognini", "passaro", "francesco passaro", "matteo gigante", "zeppieri",
    "giulio zeppieri", "vavassori", "andrea vavassori", "bolelli", "simone bolelli",
    "cecchinato", "marco cecchinato", "travaglia", "stefano travaglia", "maestrelli",
    "francesco maestrelli", "pellegrino", "andrea pellegrino", "federico cina",
    "stefano napolitano", "dalla valle", "brancaccio", "bonadio", "agamenone",
    "mager", "gianluca mager", "federico gaio", "arnaboldi", "vasami",
    # Tennis WTA
    "paolini", "jasmine paolini", "errani", "sara errani", "bronzetti", "lucia bronzetti",
    "cocciaretto", "elisabetta cocciaretto", "martina trevisan", "trevisan",
    "lucrezia stefanini", "stefanini", "camila giorgi", "giorgia pedone",
    "nuria brancaccio", "tyra grant", "lisa pigato", "angelica moratelli", "zantedeschi",
    # MotoGP / Moto2 / Moto3 / WSBK
    "bagnaia", "francesco bagnaia", "bastianini", "enea bastianini", "bezzecchi",
    "marco bezzecchi", "di giannantonio", "fabio di giannantonio", "morbidelli",
    "franco morbidelli", "luca marini", "celestino vietti", "vietti", "arbolino",
    "tony arbolino", "dennis foggia", "stefano nepa", "matteo bertele", "luca lunetta",
    "nicola carraro", "nicolo bulega", "bulega", "andrea locatelli", "andrea iannone",
    "danilo petrucci", "axel bassani", "michael ruben rinaldi", "yari montella",
    "stefano manzi", "nicholas spinelli", "alberto surra", "guido pini", "zannoni",
    # F1 / F2 / F3 / WEC
    "kimi antonelli", "andrea kimi antonelli", "antonelli", "leonardo fornaroli", "fornaroli",
    "gabriele mini", "antonio giovinazzi", "giovinazzi", "antonio fuoco", "alessandro pier guidi",
    "mirko bortolotti", "alessio rovera", "raffaele marciello", "brando badoer",
    # Ciclismo / Sci / Nuoto / Atletica / NBA / MMA / Golf
    "filippo ganna", "giulio ciccone", "antonio tiberi", "jonathan milan", "matteo trentin",
    "alberto bettiol", "andrea bagioli", "giulio pellizzari", "filippo zana",
    "elisa longo borghini", "elisa balsamo", "chiara consanni", "federica brignone",
    "sofia goggia", "marta bassino", "dominik paris", "mattia casse", "alex vinatzer",
    "thomas ceccon", "nicolo martinenghi", "gregorio paltrinieri", "simona quadarella",
    "benedetta pilato", "gianmarco tamberi", "marcell jacobs", "mattia furlani",
    "nadia battocletti", "leonardo fabbri", "filippo tortu", "zaynab dosso",
    "simone fontecchio", "danilo gallinari", "marvin vettori", "alessio di chirico",
    "matteo manassero", "francesco molinari", "edoardo molinari", "guido migliozzi",
    "andrea pavan", "francesco laporta",
)

_ITA_TAG_RX = re.compile(r"[\(\[\{]\s*ita\s*[\)\]\}]|\bitalia\b", re.I)


class SportAdapter:
    """Espone eventi sportivi live/in programma, loghi locali VAZN logos_clean, categoria ITALIA e dettagli match."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: Any = None
        self._logos: Any = None
        self._logos_root: Optional[Path] = None
        self._logos_loaded = False
        self._catalog_italian_names: Set[str] = set()
        self._ranker_fn: Any = None
        self._score_fn: Any = None
        self._vazn_is_italian_fn: Any = None
        self._cached_matches: Dict[int, Dict[str, Any]] = {}
        self._logo_rel_cache: Dict[Tuple[str, ...], str] = {}
        self._sport_team_maps: Dict[str, Dict[str, str]] = {}
        self._athlete_nationalities: Dict[str, str] = {}

    @staticmethod
    def _harden_engine_http(eng: Any) -> None:
        for attr in ("session", "http", "_session"):
            sess = getattr(eng, attr, None)
            if sess is not None and hasattr(sess, "mount"):
                try:
                    retry_cfg = Retry(
                        total=3,
                        connect=3,
                        read=2,
                        backoff_factor=0.15,
                        status_forcelist=(502, 503, 504),
                        allowed_methods=frozenset(["GET", "HEAD", "POST"]),
                        raise_on_status=False,
                    )
                    adapter = HTTPAdapter(pool_connections=20, pool_maxsize=40, max_retries=retry_cfg)
                    sess.mount("http://", adapter)
                    sess.mount("https://", adapter)
                except Exception:
                    pass

    def _ensure_engine(self) -> Any:
        with self._lock:
            if self._engine is None:
                ensure_vendor_paths()
                import vazn_gui  # type: ignore

                self._engine = vazn_gui.FctvEngine()
                self._harden_engine_http(self._engine)
                try:
                    import match_ranking  # type: ignore
                    self._ranker_fn = getattr(match_ranking, "rank_top_matches", None)
                    self._score_fn = getattr(match_ranking, "compute_match_importance_score", None)
                    self._vazn_is_italian_fn = getattr(match_ranking, "is_italian_match", None)
                except Exception:
                    self._ranker_fn = None
                    self._score_fn = None
                    self._vazn_is_italian_fn = None
            return self._engine

    def _find_logos_root(self) -> Optional[Path]:
        candidates = [
            RESOURCES_DIR / "logos_clean",
            VENDOR_VAZN_DIR / "logos_clean",
            PROJECT_ROOT / "logos_clean",
            PROJECT_ROOT / "build_assets" / "logos_clean",
            PROJECT_ROOT.parent / "VAZN" / "logos_clean",
        ]
        for p in candidates:
            if p.is_dir() and (p / "index.json").is_file():
                return p
        return None

    def _ensure_logos(self) -> Tuple[Any, Optional[Path]]:
        with self._lock:
            if self._logos_loaded:
                return self._logos, self._logos_root
            self._logos_loaded = True
            root = self._find_logos_root()
            self._logos_root = root
            if root is None:
                return None, None
            try:
                sp = str(root)
                if sp not in sys.path:
                    sys.path.insert(0, sp)
                import logo_lookup  # type: ignore

                self._logos = logo_lookup.Logos(str(root))
                # Pre-indicizza eventuali nazionalità atleti da index.json (es. "jannik sinner|nationality": "it")
                ath_ix = (getattr(self._logos, "ix", None) or {}).get("athletes") or {}
                for k, v in ath_ix.items():
                    if isinstance(k, str) and k.endswith("|nationality") and v:
                        self._athlete_nationalities[k[:-len("|nationality")]] = str(v)
            except Exception:
                self._logos = None

            # Estrai dinamicamente SOLO squadre/atleti con country esplicitamente Italia dal catalog.json di VAZN logos_clean
            cat_path = root / "catalog.json"
            if cat_path.is_file():
                try:
                    cat = json.loads(cat_path.read_text(encoding="utf-8"))
                    for item in (cat.get("teams") or []):
                        if not isinstance(item, dict):
                            continue
                        ctry = _norm_text(item.get("country") or "")
                        if ctry in _ITALY_COUNTRIES:
                            for nm in [item.get("name")] + list(item.get("aliases") or []):
                                n = _norm_text(nm)
                                if len(n) >= 4:
                                    self._catalog_italian_names.add(n)
                    for item in (cat.get("athletes") or []):
                        if not isinstance(item, dict):
                            continue
                        ctry = _norm_text(item.get("country") or item.get("nationality") or "")
                        if ctry in _ITALY_COUNTRIES:
                            for nm in [item.get("name")] + list(item.get("aliases") or []):
                                n = _norm_text(nm)
                                if len(n) >= 4:
                                    self._catalog_italian_names.add(n)
                except Exception:
                    pass
            return self._logos, self._logos_root

    def get_logos_root(self) -> Optional[Path]:
        _, root = self._ensure_logos()
        return root

    @staticmethod
    def _sport_to_pack_slug(sport_type: int = 1, sport_name: str = "") -> str:
        sn = _norm_text(sport_name)
        if sn:
            if any(k in sn for k in ("calcio", "soccer", "football")) and "usa" not in sn and "american" not in sn:
                return "soccer"
            if "basket" in sn or "nba" in sn:
                return "basketball"
            if "usa" in sn or "nfl" in sn or "american" in sn:
                return "american-football"
            if "hockey" in sn or "nhl" in sn:
                return "hockey"
            if "baseball" in sn or "mlb" in sn:
                return "baseball"
            if "rugby" in sn:
                return "rugby"
            if "tennis" in sn:
                return "tennis"
            if "cricket" in sn:
                return "cricket"
            if "motor" in sn or "f1" in sn or "moto" in sn:
                return "motorsport"
            if "volley" in sn or "pallavol" in sn:
                return "volleyball"
            if "pallaman" in sn or "handball" in sn:
                return "handball"
            if "golf" in sn:
                return "golf"
            if "cicl" in sn or "cycl" in sn:
                return "cycling"
            if any(k in sn for k in ("mma", "ufc", "box", "combatt")):
                return "mma"
        return _SPORT_TYPE_TO_LOGO_SLUG.get(int(sport_type or 1), "")

    @staticmethod
    def _team_name_candidates(names: List[str]) -> List[str]:
        out: List[str] = []
        seen: Set[str] = set()

        def _add(v: str) -> None:
            s = str(v or "").strip()
            if not s:
                return
            k = _norm_text(s)
            if k and k not in seen:
                seen.add(k)
                out.append(s)

        for raw in names:
            q = str(raw or "").strip()
            if not q:
                continue
            _add(q)
            cleaned = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", q).strip()
            if cleaned:
                _add(cleaned)
            nk = _norm_text(cleaned or q)
            if nk:
                _add(nk)
                stripped = re.sub(
                    r"\b(u\d{2}|women|femminile|fc|cf|ac|as|ss|ssc|sc|afc|cd|ud|sk|fk|bk|ca|cs|rc|cfc|srl|b)\b",
                    " ",
                    nk,
                )
                stripped = re.sub(r"\s+", " ", stripped).strip()
                if stripped:
                    _add(stripped)
        for base in list(out):
            bn = _norm_text(base)
            for al in _TEAM_LOGO_ALIASES.get(bn, ()):
                _add(al)
        return out

    def _get_sport_team_map(self, logos: Any, sport_slug: str) -> Dict[str, str]:
        if not sport_slug or not hasattr(logos, "ix"):
            return {}
        cached = self._sport_team_maps.get(sport_slug)
        if cached is not None:
            return cached
        prefix = f"{sport_slug}:"
        teams_ix = (getattr(logos, "ix", None) or {}).get("teams") or {}
        smap = {k[len(prefix):]: rel for k, rel in teams_ix.items() if isinstance(k, str) and k.startswith(prefix)}
        self._sport_team_maps[sport_slug] = smap
        return smap

    def _to_rel_posix(self, found: Any, root: Path) -> str:
        if not found:
            return ""
        try:
            p = Path(str(found))
            if not p.is_absolute():
                p = root / p
            if not p.is_file():
                return ""
            return p.resolve().relative_to(root.resolve()).as_posix()
        except Exception:
            return ""

    def resolve_flag_url(self, country_names: List[str], fallback_names: Optional[List[str]] = None) -> str:
        """Risolve la bandiera nazionale da VAZN logos_clean/flags (locale istantaneo) con fallback FlagCDN."""
        raw_list = [str(x or "").strip() for x in (country_names or []) if str(x or "").strip()]
        # Estrae eventuali codici paese tipo "(ITA)" o "[ESP]" dai nomi squadra/atleta
        for nm in (fallback_names or []):
            s = str(nm or "").strip()
            if not s:
                continue
            m = _PAREN_CODE_RX.search(s)
            if m:
                raw_list.append(m.group(1))
            nk_a = _norm_text(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s))
            if nk_a and nk_a in self._athlete_nationalities:
                raw_list.append(self._athlete_nationalities[nk_a])

        if not raw_list:
            return ""

        ck = ("flag_url", *tuple(x.lower() for x in raw_list[:6]))
        cached = self._logo_rel_cache.get(ck)
        if cached is not None:
            return cached

        logos, root = self._ensure_logos()
        res_url = ""

        # 1) Pack locale VAZN logos_clean/flags (exact O(1) poi fuzzy)
        if logos is not None and root is not None:
            for cand in raw_list:
                nk = _norm_text(cand)
                iso_try = _COUNTRY_ISO2_FALLBACK.get(nk, "")
                for q in (cand, iso_try):
                    if not q:
                        continue
                    try:
                        found = logos.flag(q, fuzzy=False)
                    except TypeError:
                        found = logos.flag(q)
                    except Exception:
                        found = None
                    rel = self._to_rel_posix(found, root)
                    if rel:
                        res_url = f"clean:{rel}"
                        break
                if res_url:
                    break
            if not res_url:
                for cand in raw_list[:2]:
                    try:
                        found = logos.flag(cand, fuzzy=True)
                    except Exception:
                        found = None
                    rel = self._to_rel_posix(found, root)
                    if rel:
                        res_url = f"clean:{rel}"
                        break

        # 2) Fallback FlagCDN tramite codice ISO-2 (esattamente come VAZN _request_flag_photo)
        if not res_url:
            iso2 = ""
            for cand in raw_list:
                nk = _norm_text(cand)
                if not nk:
                    continue
                if nk in _COUNTRY_ISO2_FALLBACK:
                    iso2 = _COUNTRY_ISO2_FALLBACK[nk]
                    break
                if len(nk) == 2 and nk.isalpha():
                    iso2 = nk
                    break
                words = nk.split()
                if len(words) >= 2 and f"{words[0]} {words[1]}" in _COUNTRY_ISO2_FALLBACK:
                    iso2 = _COUNTRY_ISO2_FALLBACK[f"{words[0]} {words[1]}"]
                    break
                if words and words[0] in _COUNTRY_ISO2_FALLBACK:
                    iso2 = _COUNTRY_ISO2_FALLBACK[words[0]]
                    break
            if iso2:
                res_url = f"https://flagcdn.com/w40/{iso2}.png"

        if len(self._logo_rel_cache) < 6000:
            self._logo_rel_cache[ck] = res_url
        return res_url

    def resolve_clean_logo_rel(
        self,
        name: str,
        sport_type: int = 1,
        is_flag: bool = False,
        extra_names: Optional[List[str]] = None,
        sport_name: str = "",
    ) -> str:
        """Risolve il percorso relativo PNG dentro VAZN logos_clean replicando esattamente _local_pack_lookup di VAZN."""
        all_raw = [str(name or "").strip()] + [str(x or "").strip() for x in (extra_names or []) if str(x or "").strip()]
        all_raw = [x for x in all_raw if x]
        if not all_raw:
            return ""
        logos, root = self._ensure_logos()
        if logos is None or root is None:
            return ""

        sport_slug = self._sport_to_pack_slug(sport_type, sport_name)
        s_low = f"{sport_slug} {sport_name}".lower()
        is_individual = any(k in s_low for k in _INDIVIDUAL_SPORT_KEYWORDS)
        ck = ("flag" if is_flag else sport_slug or "any", *tuple(x.lower() for x in all_raw[:4]))
        cached = self._logo_rel_cache.get(ck)
        if cached is not None:
            return cached

        rel = ""
        try:
            if is_flag:
                for q in all_raw:
                    found = logos.flag(q, fuzzy=False)
                    rel = self._to_rel_posix(found, root)
                    if rel:
                        break
                if not rel:
                    rel = self._to_rel_posix(logos.flag(all_raw[0], fuzzy=True), root)
            else:
                cands = self._team_name_candidates(all_raw)
                # 1) Match veloce sport-scoped su teams (identico a VAZN _get_sport_team_map)
                if not is_individual and sport_slug:
                    smap = self._get_sport_team_map(logos, sport_slug)
                    if smap:
                        for c in cands:
                            cn = _norm_text(c)
                            hit_rel = smap.get(cn)
                            if hit_rel:
                                rel = self._to_rel_posix(hit_rel, root)
                                if rel:
                                    break
                            if len(cn) >= 4 and " " not in cn:
                                suffix_hits = [r for k, r in smap.items() if k.endswith(" " + cn)]
                                if len(suffix_hits) == 1:
                                    rel = self._to_rel_posix(suffix_hits[0], root)
                                    if rel:
                                        break

                # 2) Exact O(1) lookup su athletes/teams (e fallback incrociato)
                if not rel:
                    for c in cands:
                        if is_individual:
                            rel = self._to_rel_posix(logos.athlete(c, sport=sport_slug or None, fuzzy=False), root)
                            if not rel:
                                rel = self._to_rel_posix(logos.athlete(c, fuzzy=False), root)
                            if not rel:
                                rel = self._to_rel_posix(logos.team(c, sport=sport_slug or None, fuzzy=False), root)
                        else:
                            if sport_slug:
                                rel = self._to_rel_posix(logos.team(c, sport=sport_slug, fuzzy=False), root)
                            if not rel:
                                rel = self._to_rel_posix(logos.team(c, fuzzy=False), root)
                            if not rel:
                                rel = self._to_rel_posix(logos.athlete(c, fuzzy=False), root)
                        if rel:
                            break

                # 3) Se è una nazionale (es. Italia, Spagna, Francia U21), usa la bandiera da logos_clean/flags
                if not rel:
                    for c in cands[:3]:
                        rel = self._to_rel_posix(logos.flag(c, fuzzy=False), root)
                        if rel:
                            break

                # 4) Fuzzy match controllato sui primi 2 candidati
                if not rel:
                    for c in cands[:2]:
                        if is_individual:
                            rel = self._to_rel_posix(logos.athlete(c, fuzzy=True), root)
                        else:
                            rel = self._to_rel_posix(logos.team(c, sport=sport_slug or None, fuzzy=True), root)
                        if rel:
                            break
        except Exception:
            rel = ""

        if len(self._logo_rel_cache) < 6000:
            self._logo_rel_cache[ck] = rel
        return rel

    def get_site_origin(self) -> str:
        try:
            eng = self._ensure_engine()
            origins = getattr(eng, "site_origins", None) or []
            if origins:
                return str(origins[0]).rstrip("/")
        except Exception:
            pass
        return "https://fctv33.live"

    def normalize_logo_url(self, raw_logo: Any) -> str:
        val = str(raw_logo or "").strip()
        if not val:
            return ""
        if val.startswith("clean:"):
            return val
        if val.startswith("//"):
            return "https:" + val
        if val.startswith("/"):
            return f"{self.get_site_origin()}{val}"
        if not val.startswith(("http://", "https://")) and "." in val.split("/")[0]:
            return f"https://{val}"
        return val

    def is_italian_match(self, raw: Dict[str, Any]) -> bool:
        """Usa il detector autorevole di VAZN (match_ranking.is_italian_match) + Serie A/B/C/D, atleti e squadre italiane senza falsi positivi esteri."""
        self._ensure_logos()
        if callable(self._vazn_is_italian_fn):
            try:
                if self._vazn_is_italian_fn(raw):
                    return True
            except Exception:
                pass

        home = raw.get("home") or {}
        away = raw.get("away") or {}
        home_raw = str(home.get("name") or "")
        away_raw = str(away.get("name") or "")
        title_raw = str(raw.get("event_title") or "")

        # 1) Tag (ITA) / [ITA] esplicito su atleti o titoli (Tennis, Motorsport, Ciclismo, ecc.)
        for txt in (home_raw, away_raw, title_raw):
            if txt and _ITA_TAG_RX.search(txt):
                return True

        # 2) Country della competizione (controlla country_name + country_all_names)
        country_parts = [_norm_text(raw.get("country_name") or "")] + [
            _norm_text(c) for c in (raw.get("country_all_names") or []) if c
        ]
        country_parts = [c for c in country_parts if c]
        is_italy_country = any(c in _ITALY_COUNTRIES for c in country_parts)
        is_intl_country = any(
            c in ("europe", "europa", "uefa", "world", "mondo", "international", "internazionale", "fifa")
            for c in country_parts
        )
        is_explicit_foreign_league = bool(country_parts) and not is_italy_country and not is_intl_country

        league_parts = [_norm_text(raw.get("league_name") or "")] + [
            _norm_text(lg) for lg in (raw.get("league_all_names") or []) if lg
        ]
        league_blob = " | ".join(p for p in league_parts if p)

        if is_italy_country:
            # Qualsiasi competizione domestica italiana (Serie A, B, C, D, Coppa Italia, Primavera, LBA, SuperLega, ecc.)
            if league_blob and any(
                _has_phrase(league_blob, ph)
                for ph in (
                    "serie a", "serie b", "serie c", "serie d", "coppa italia", "supercoppa",
                    "primavera", "eccellenza", "promozione", "lega pro", "lega basket", "lba",
                    "serie a1", "serie a2", "superlega", "campionato italiano",
                )
            ):
                return True
            # Escludi solo tornei globali ospitati in Italia (es. ATP Finals senza italiani), ma includi i campionati locali
            if not re.search(r"\b(?:atp|wta|itf|challenger|uefa|fifa|formula 1|f1|motogp|world cup)\b", league_blob):
                return True

        if not is_explicit_foreign_league and league_blob:
            for ph in _ITALY_LEAGUE_PHRASES:
                if ph in ("serie c", "serie d"):
                    # Per Serie C / Serie D senza country, richiedi riferimento italiano esplicito ("girone", "italia", "lega pro")
                    if _has_phrase(league_blob, ph) and (
                        "girone" in league_blob or "italia" in league_blob or "italy" in league_blob or "lega pro" in league_blob
                    ):
                        return True
                elif _has_phrase(league_blob, ph):
                    return True

        # 3) Controlla squadre / atleti (home, away) rispettando eventuale country estero esplicito della squadra
        def _side_is_explicit_foreign(side: Any) -> bool:
            if not isinstance(side, dict):
                return False
            sc = [_norm_text(side.get("country") or "")] + [
                _norm_text(x) for x in (side.get("country_all_names") or []) if x
            ]
            sc = [x for x in sc if x]
            if not sc:
                return False
            if any(x in _ITALY_COUNTRIES for x in sc):
                return False
            if any(x in ("europe", "europa", "world", "mondo", "international", "internazionale") for x in sc):
                return False
            return True

        for side in (home, away):
            if not isinstance(side, dict):
                continue
            if _side_is_explicit_foreign(side):
                continue
            side_names = [str(side.get("name") or "")] + [str(x) for x in (side.get("all_names") or []) if x]
            for raw_nm in side_names:
                n = _norm_text(raw_nm)
                if not n:
                    continue
                # Se la lega è esplicitamente estera (es. campionato albanese/brasiliano), non usare match su nomi corti generici
                if not is_explicit_foreign_league:
                    if n in _ITALIAN_EXACT_NAMES or n in self._catalog_italian_names:
                        return True
                    for ph in _ITALIAN_TEAM_PHRASES:
                        if _has_phrase(n, ph):
                            return True
                for ph in _ITALIAN_ATHLETE_PHRASES:
                    if _has_phrase(n, ph):
                        return True

        return False

    def _serialize_match(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        home = raw.get("home") or {}
        away = raw.get("away") or {}
        sport_type = int(raw.get("sport_type") or 1)
        sport_name = str(raw.get("sport_name") or "Sport")
        home_name = str(home.get("name") or "")
        away_name = str(away.get("name") or "")
        league_name = str(raw.get("league_name") or "")
        country_name = str(raw.get("country_name") or "")
        event_title = str(raw.get("event_title") or "")
        if not event_title:
            event_title = f"{home_name} - {away_name}".strip(" -") or f"Evento #{raw.get('match_id')}"

        home_all_names = [str(x) for x in (home.get("all_names") or []) if x]
        away_all_names = [str(x) for x in (away.get("all_names") or []) if x]
        country_all_names = [country_name] + [str(x) for x in (raw.get("country_all_names") or []) if x]
        home_countries = [str(home.get("country") or "")] + [str(x) for x in (home.get("country_all_names") or []) if x]
        away_countries = [str(away.get("country") or "")] + [str(x) for x in (away.get("country_all_names") or []) if x]

        # Bandiere nazionali VAZN (competizione + squadre/atleti)
        country_flag = self.resolve_flag_url(country_all_names) or self.normalize_logo_url(raw.get("country_logo"))
        home_flag = self.resolve_flag_url(home_countries, fallback_names=[home_name, *home_all_names])
        away_flag = self.resolve_flag_url(away_countries, fallback_names=[away_name, *away_all_names])

        # Loghi squadre/atleti da VAZN logos_clean (con fallback logo feed / bandiera per sport individuali)
        home_rel = self.resolve_clean_logo_rel(home_name, sport_type=sport_type, extra_names=home_all_names, sport_name=sport_name)
        away_rel = self.resolve_clean_logo_rel(away_name, sport_type=sport_type, extra_names=away_all_names, sport_name=sport_name)
        league_rel = self.resolve_clean_logo_rel(league_name, sport_type=sport_type, sport_name=sport_name)

        s_low = sport_name.lower()
        is_individual = any(k in s_low for k in _INDIVIDUAL_SPORT_KEYWORDS)
        home_logo = f"clean:{home_rel}" if home_rel else (self.normalize_logo_url(home.get("logo")) or (home_flag if is_individual else ""))
        away_logo = f"clean:{away_rel}" if away_rel else (self.normalize_logo_url(away.get("logo")) or (away_flag if is_individual else ""))
        league_logo = f"clean:{league_rel}" if league_rel else (self.normalize_logo_url(raw.get("league_logo")) or country_flag)

        # Evita duplicare la stessa identica bandiera sia come crest che come flag secondaria
        if home_flag and home_logo == home_flag:
            home_flag = ""
        if away_flag and away_logo == away_flag:
            away_flag = ""

        streams = raw.get("streams") or []
        return {
            "source": "sport",
            "match_id": int(raw.get("match_id") or 0),
            "sport_type": sport_type,
            "sport_name": sport_name,
            "league_name": league_name,
            "league_logo": league_logo,
            "country_name": country_name,
            "country_flag": country_flag,
            "event_title": event_title,
            "home_name": home_name,
            "home_logo": home_logo,
            "home_flag": home_flag,
            "home_score": raw.get("home_score"),
            "away_name": away_name,
            "away_logo": away_logo,
            "away_flag": away_flag,
            "away_score": raw.get("away_score"),
            "is_live": bool(raw.get("is_live")),
            "is_finished": bool(raw.get("is_finished")),
            "minute_str": str(raw.get("minute_str") or ""),
            "time_str": str(raw.get("time_str") or "--:--"),
            "date_str": str(raw.get("date_str") or ""),
            "match_date_ms": int(raw.get("match_date_ms") or 0),
            "has_stream": bool(raw.get("has_stream") or streams),
            "streams_count": len(streams),
            "hot": bool(raw.get("hot")),
            "is_italian": self.is_italian_match(raw),
        }

    def health(self) -> Dict[str, Any]:
        try:
            self._ensure_engine()
            _, logos_root = self._ensure_logos()
            suffix = " + logos_clean" if logos_root else ""
            return {"ok": True, "engine": f"VAZN FctvEngine{suffix}"}
        except Exception as exc:
            return {"ok": False, "engine": "VAZN FctvEngine", "error": str(exc)}

    def get_matches(
        self,
        sport_type: Optional[int] = None,
        query: str = "",
        live_only: bool = False,
        italy_only: bool = False,
        force: bool = False,
    ) -> Dict[str, Any]:
        try:
            eng = self._ensure_engine()
            counts, raw_matches = eng.fetch_all_catalog_matches(lang_id=8, include_schedule=True, force=force)
        except Exception as exc:
            raise SportAdapterError(f"Impossibile caricare gli eventi sportivi: {exc}") from exc

        with self._lock:
            for m in raw_matches:
                mid = int(m.get("match_id") or 0)
                if mid:
                    self._cached_matches[mid] = m

        # Ranking VAZN se disponibile (porta in cima i big match e le dirette)
        ordered_raw = list(raw_matches)
        if callable(self._ranker_fn):
            try:
                ranked = self._ranker_fn(ordered_raw)
                if isinstance(ranked, list) and len(ranked) == len(ordered_raw):
                    ordered_raw = ranked
            except Exception:
                pass

        q = str(query or "").strip().lower()
        filtered: List[Dict[str, Any]] = []
        sports_seen: Dict[int, str] = {}
        italian_total = 0
        all_scope_total = 0

        for idx, m in enumerate(ordered_raw):
            st = int(m.get("sport_type") or 1)
            sn = str(m.get("sport_name") or "Sport")
            if st not in sports_seen:
                sports_seen[st] = sn

            if live_only and not m.get("is_live"):
                continue
            if sport_type is not None and sport_type > 0 and st != sport_type:
                continue
            if q:
                blob = str(m.get("search_blob") or "").lower()
                title = f"{(m.get('home') or {}).get('name', '')} {(m.get('away') or {}).get('name', '')} {m.get('league_name', '')} {m.get('event_title', '')}".lower()
                if q not in blob and q not in title:
                    continue

            is_ita = self.is_italian_match(m)
            all_scope_total += 1
            if is_ita:
                italian_total += 1

            if italy_only and not is_ita:
                continue

            ser = self._serialize_match(m)
            ser["is_italian"] = is_ita
            ser["_rank_idx"] = idx
            filtered.append(ser)

        # Priorità VAZN: Live prima, poi importanza VAZN (Serie A/Champions/Serie B/C/D...), poi orario
        filtered.sort(
            key=lambda x: (
                0 if x["is_live"] else (1 if not x["is_finished"] else 2),
                x.get("_rank_idx", 999999),
                x["match_date_ms"] or 0,
            )
        )
        for x in filtered:
            x.pop("_rank_idx", None)

        sports = [{"sport_type": k, "name": v} for k, v in sorted(sports_seen.items())]
        return {
            "ok": True,
            "counts": counts or {},
            "italian_count": italian_total,
            "all_count": all_scope_total,
            "sports": sports,
            "matches": filtered[:400],
            "total": len(filtered),
        }

    def get_match_details(self, match_id: int, sport_type: int = 1) -> Dict[str, Any]:
        """Extra VAZN: recupera dettagli evento, statistiche, cronaca live e formazioni."""
        eng = self._ensure_engine()
        mid = int(match_id)
        st_id = int(sport_type or 1)
        match_obj = None
        streams: List[Dict[str, Any]] = []
        try:
            match_obj, streams = eng.fetch_match_detail(mid, sport_type=st_id, lang_id=8)
        except Exception:
            with self._lock:
                match_obj = self._cached_matches.get(mid)

        events: List[Dict[str, Any]] = []
        stats: List[Dict[str, Any]] = []
        lineups: Dict[str, Any] = {}

        # Prova i metodi VAZN di statistiche/eventi/formazioni su FctvEngine o ProviderRegistry
        for attr_name, target in (
            ("fetch_match_events", "events"),
            ("fetch_match_incidents", "events"),
            ("fetch_match_stats", "stats"),
            ("fetch_match_statistics", "stats"),
            ("fetch_match_lineups", "lineups"),
        ):
            fn = getattr(eng, attr_name, None)
            if callable(fn):
                try:
                    res = fn(mid, sport_type=st_id)
                    if target == "events" and isinstance(res, list) and not events:
                        events = res[:60]
                    elif target == "stats" and isinstance(res, list) and not stats:
                        stats = res[:30]
                    elif target == "lineups" and isinstance(res, dict) and not lineups:
                        lineups = res
                except Exception:
                    pass

        # Fallback su sports_data.registry di VAZN se eventi/statistiche ancora vuoti
        if not events and not stats and isinstance(match_obj, dict):
            try:
                from sports_data.registry import ProviderRegistry  # type: ignore

                reg = ProviderRegistry({})
                snap = reg.fetch_match_snapshot(match_obj, force=False)
                if isinstance(snap, dict):
                    events = list(snap.get("events") or [])[:60]
                    stats = list(snap.get("stats") or [])[:30]
                    lineups = dict(snap.get("lineups") or {})
            except Exception:
                pass

        return {
            "ok": True,
            "match": self._serialize_match(match_obj) if isinstance(match_obj, dict) else None,
            "streams_count": len(streams or []),
            "events": events,
            "stats": stats,
            "lineups": lineups,
        }

    def extract_match_stream(
        self,
        match_id: int,
        sport_type: int = 1,
        stream_index: int = 0,
    ) -> Dict[str, Any]:
        eng = self._ensure_engine()
        try:
            match_obj, streams = eng.fetch_match_detail(int(match_id), sport_type=int(sport_type or 1), lang_id=8)
        except Exception:
            # Sessione HTTP VAZN potenzialmente scaduta dopo uso prolungato: ricrea engine e riprova 1 volta
            try:
                with self._lock:
                    self._engine = None
                eng = self._ensure_engine()
                match_obj, streams = eng.fetch_match_detail(int(match_id), sport_type=int(sport_type or 1), lang_id=8)
            except Exception as exc:
                raise SportAdapterError(f"Errore caricamento dettaglio evento #{match_id}: {exc}") from exc

        if not streams:
            with self._lock:
                cached = self._cached_matches.get(int(match_id))
            if cached and cached.get("streams"):
                streams = list(cached["streams"])
                match_obj = match_obj or cached

        if not streams:
            raise SportOfflineError("Nessun flusso live attualmente disponibile per questo evento.")

        idx = max(0, min(int(stream_index), len(streams) - 1))
        chosen = streams[idx]
        try:
            proxy_url, direct_url, _cands, headers, _page_url, stream_kind = eng.fetch_stream_playback_urls(
                int(match_id),
                int(sport_type or (match_obj or {}).get("sport_type") or 1),
                chosen,
            )
        except Exception as exc:
            raise SportOfflineError(f"Flusso evento attualmente offline o non riproducibile: {exc}") from exc

        serialized_match = self._serialize_match(match_obj) if match_obj else {
            "match_id": int(match_id),
            "sport_type": int(sport_type or 1),
            "event_title": f"Evento #{match_id}",
            "league_name": "",
            "is_live": True,
        }
        return {
            "ok": True,
            "source": "sport",
            "match": serialized_match,
            "stream_type": "hls" if str(stream_kind or "hls").lower() != "mp4" else "mp4",
            "upstream_url": str(proxy_url or direct_url),
            "referer": str((headers or {}).get("Referer") or ""),
            "origin": str((headers or {}).get("Origin") or ""),
            "stream_index": idx,
            "available_streams": [
                {
                    "index": i,
                    "label": str(s.get("name") or s.get("label") or f"Feed {i + 1}"),
                    "stream_id": s.get("stream_id"),
                }
                for i, s in enumerate(streams)
            ],
        }
```

## FILE: backend/streaming_community.py
```python
"""Client StreamingCommunity: auto-risoluzione dominio da Telegram, catalogo Inertia ed estrazione HLS VixCloud."""

from __future__ import annotations

import html
import json
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests

from .config import load_local_config, save_local_config

TELEGRAM_CHANNEL_URL = "https://t.me/s/Streaming_community_sito"
DEFAULT_SC_DOMAIN = "streamingcommunityz.racing"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class DomainUnreachableError(RuntimeError):
    def __init__(self, message: str, domain: str = "") -> None:
        super().__init__(message)
        self.domain = domain


class StreamNotFoundError(RuntimeError):
    pass


class StreamingCommunityClient:
    """Gestisce auto-discovery dominio, browsing, ricerca, stagioni/episodi e flussi HLS VixCloud."""

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
        })
        cfg = load_local_config()
        self._domain: str = str(
            cfg.get("streaming_community_override")
            or cfg.get("streaming_community_domain")
            or DEFAULT_SC_DOMAIN
        ).strip().lower()
        self._cdn_url: str = f"https://cdn.{self._domain}"
        self._last_domain_check: float = float(cfg.get("streaming_community_domain_checked_at") or 0)

    @property
    def domain(self) -> str:
        return self._domain

    def set_domain_override(self, raw_domain: str) -> str:
        """Imposta o rimuove l'override manuale del dominio StreamingCommunity."""
        clean = str(raw_domain or "").strip().lower()
        clean = re.sub(r"^https?://", "", clean).split("/")[0].strip()
        cfg = load_local_config()
        cfg["streaming_community_override"] = clean
        if clean:
            self._domain = clean
            self._cdn_url = f"https://cdn.{clean}"
        else:
            self._domain = str(cfg.get("streaming_community_domain") or DEFAULT_SC_DOMAIN).strip().lower()
            self._cdn_url = f"https://cdn.{self._domain}"
        save_local_config(cfg)
        return self._domain

    def base_url(self) -> str:
        return f"https://{self._domain}"

    def resolve_domain_from_telegram(self, force: bool = False) -> Tuple[str, List[str]]:
        """Legge il canale pubblico Telegram per ottenere il dominio attivo piu' recente."""
        cfg = load_local_config()
        override = str(cfg.get("streaming_community_override") or "").strip().lower()
        if override and not force:
            self._domain = override
            self._cdn_url = f"https://cdn.{self._domain}"
            return self._domain, [override]

        now = time.time()
        if not force and self._domain and (now - self._last_domain_check) < 21600:
            return self._domain, [self._domain]

        candidates: List[str] = []
        try:
            r = self.session.get(TELEGRAM_CHANNEL_URL, timeout=8)
            if r.status_code == 200 and r.text:
                # L'ordine nel feed t.me/s/ va dal vecchio al piu' recente: invertiamo per provare l'ultimo per primo
                raw_matches = re.findall(
                    r"streamingcommunity[a-z0-9\-]*\.[a-z]{2,10}",
                    r.text,
                    re.I,
                )
                seen = set()
                for dom in reversed(raw_matches):
                    d = dom.lower().strip(".")
                    if d not in seen and not d.startswith("cdn."):
                        seen.add(d)
                        candidates.append(d)
        except Exception:
            pass

        for fallback in (self._domain, DEFAULT_SC_DOMAIN):
            if fallback and fallback not in candidates:
                candidates.append(fallback)

        chosen = ""
        for cand in candidates:
            try:
                probe = self.session.get(f"https://{cand}/it", timeout=6, allow_redirects=True)
                if probe.status_code == 200 and "data-page=" in probe.text:
                    final_host = urllib.parse.urlsplit(probe.url).netloc.lower()
                    chosen = final_host or cand
                    break
            except Exception:
                continue

        if not chosen:
            raise DomainUnreachableError(
                f"Nessun dominio StreamingCommunity raggiungibile (provati: {', '.join(candidates[:4])}).",
                domain=candidates[0] if candidates else self._domain,
            )

        self._domain = chosen
        self._cdn_url = f"https://cdn.{chosen}"
        self._last_domain_check = now
        cfg["streaming_community_domain"] = chosen
        cfg["streaming_community_domain_checked_at"] = int(now)
        save_local_config(cfg)
        return chosen, candidates

    def _fetch_inertia_page(self, path: str, retry_domain: bool = True) -> Dict[str, Any]:
        url = f"{self.base_url()}{path}"
        try:
            r = self.session.get(url, timeout=10, allow_redirects=True)
            if r.status_code >= 500 or "data-page=" not in r.text:
                raise DomainUnreachableError(f"Risposta non valida ({r.status_code}) da {self._domain}", self._domain)
            m = re.search(r'data-page="([^"]+)"', r.text)
            if not m:
                raise DomainUnreachableError(f"Contenuto pagina non riconosciuto su {self._domain}", self._domain)
            page = json.loads(html.unescape(m.group(1)))
            props = page.get("props") or {}
            if props.get("cdn_url"):
                self._cdn_url = str(props["cdn_url"]).rstrip("/")
            return page
        except (requests.RequestException, DomainUnreachableError) as exc:
            if retry_domain:
                self.resolve_domain_from_telegram(force=True)
                return self._fetch_inertia_page(path, retry_domain=False)
            raise DomainUnreachableError(
                f"Dominio StreamingCommunity non raggiungibile ({self._domain}): {exc}",
                domain=self._domain,
            ) from exc

    def _build_image_url(self, images: List[Dict[str, Any]], pref_types: Tuple[str, ...]) -> str:
        by_type = {}
        for img in images or []:
            t = str(img.get("type") or "").lower()
            fn = str(img.get("filename") or "").strip()
            if t and fn and t not in by_type:
                by_type[t] = f"{self._cdn_url}/images/{fn}"
        for pt in pref_types:
            if pt in by_type:
                return by_type[pt]
        return next(iter(by_type.values()), "")

    def _serialize_title(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        imgs = raw.get("images") or []
        return {
            "source": "movies_tv",
            "id": raw.get("id"),
            "slug": str(raw.get("slug") or ""),
            "name": str(raw.get("name") or ""),
            "type": str(raw.get("type") or "movie"),
            "score": raw.get("score"),
            "sub_ita": bool(raw.get("sub_ita")),
            "seasons_count": int(raw.get("seasons_count") or 0),
            "last_air_date": raw.get("last_air_date") or raw.get("last_air_date_it") or "",
            "poster_url": self._build_image_url(imgs, ("poster", "cover", "cover_mobile", "background")),
            "backdrop_url": self._build_image_url(imgs, ("background", "cover", "poster")),
        }

    def get_home(self) -> Dict[str, Any]:
        page = self._fetch_inertia_page("/it")
        props = page.get("props") or {}
        sliders_out = []
        for sl in props.get("sliders") or []:
            sliders_out.append({
                "name": str(sl.get("name") or ""),
                "label": str(sl.get("label") or ""),
                "titles": [self._serialize_title(t) for t in (sl.get("titles") or [])],
            })
        return {"ok": True, "domain": self._domain, "sliders": sliders_out}

    def get_upcoming(self) -> Dict[str, Any]:
        page = self._fetch_inertia_page("/it/browse/upcoming")
        props = page.get("props") or {}
        return {
            "ok": True,
            "domain": self._domain,
            "titles": [self._serialize_title(t) for t in (props.get("titles") or [])],
        }

    def search(self, query: str) -> Dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            return {"ok": True, "domain": self._domain, "query": "", "titles": []}
        page = self._fetch_inertia_page(f"/it/search?q={urllib.parse.quote_plus(q)}")
        props = page.get("props") or {}
        return {
            "ok": True,
            "domain": self._domain,
            "query": q,
            "total": int(props.get("totalCount") or len(props.get("titles") or [])),
            "titles": [self._serialize_title(t) for t in (props.get("titles") or [])],
        }

    def get_title_detail(self, title_id: int, slug: str, season_number: Optional[int] = None) -> Dict[str, Any]:
        path = f"/it/titles/{int(title_id)}-{slug}"
        if season_number is not None:
            path += f"/season-{int(season_number)}"
        page = self._fetch_inertia_page(path)
        props = page.get("props") or {}
        t_raw = props.get("title") or {}
        loaded_season = props.get("loadedSeason") or {}
        seasons = [
            {
                "id": s.get("id"),
                "number": int(s.get("number") or 0),
                "name": str(s.get("name") or f"Stagione {s.get('number')}"),
                "episodes_count": int(s.get("episodes_count") or 0),
            }
            for s in (t_raw.get("seasons") or [])
        ]
        episodes = [
            {
                "id": ep.get("id"),
                "number": int(ep.get("number") or 0),
                "name": str(ep.get("name") or f"Episodio {ep.get('number')}"),
                "plot": str(ep.get("plot") or ""),
                "duration": ep.get("duration"),
                "thumbnail_url": self._build_image_url(ep.get("images") or [], ("cover", "background", "poster")),
            }
            for ep in (loaded_season.get("episodes") or [])
        ]
        out = self._serialize_title(t_raw)
        out.update({
            "plot": str(t_raw.get("plot") or ""),
            "status": str(t_raw.get("status") or ""),
            "quality": str(t_raw.get("quality") or ""),
            "seasons": seasons,
            "current_season": int(loaded_season.get("number") or (seasons[0]["number"] if seasons else 0)),
            "episodes": episodes,
        })
        return {"ok": True, "domain": self._domain, "title": out}

    def extract_stream(self, title_id: int, episode_id: Optional[int] = None) -> Dict[str, Any]:
        """Estrae la master playlist HLS reale da VixCloud per un film o un episodio di serie TV."""
        qs = f"?episode_id={int(episode_id)}" if episode_id else ""
        iframe_page_url = f"{self.base_url()}/it/iframe/{int(title_id)}{qs}"
        try:
            rw = self.session.get(iframe_page_url, timeout=10)
        except requests.RequestException as exc:
            self.resolve_domain_from_telegram(force=True)
            iframe_page_url = f"{self.base_url()}/it/iframe/{int(title_id)}{qs}"
            rw = self.session.get(iframe_page_url, timeout=10)

        if rw.status_code != 200:
            raise StreamNotFoundError(f"Pagina player non disponibile (HTTP {rw.status_code}).")

        m_ifr = re.search(r'<iframe[^>]+src="([^"]+)"', rw.text, re.I)
        if not m_ifr:
            raise StreamNotFoundError("Nessun player VixCloud trovato per questo titolo.")

        vix_url = html.unescape(m_ifr.group(1))
        rv = self.session.get(vix_url, headers={"Referer": f"{self.base_url()}/"}, timeout=10)
        if rv.status_code != 200:
            raise StreamNotFoundError(f"Embed VixCloud non disponibile (HTTP {rv.status_code}).")

        m_url = re.search(r"window\.masterPlaylist\s*=\s*\{.*?url:\s*'([^']+)'", rv.text, re.S)
        m_tok = re.search(r"'token':\s*'([^']*)'", rv.text)
        m_exp = re.search(r"'expires':\s*'([^']*)'", rv.text)
        m_asn = re.search(r"'asn':\s*'([^']*)'", rv.text)
        m_fhd = re.search(r"window\.canPlayFHD\s*=\s*(true|false)", rv.text)

        if not m_url or not m_tok or not m_exp:
            raise StreamNotFoundError("Impossibile estrarre masterPlaylist/token da VixCloud.")

        base_pl = m_url.group(1).strip()
        params: Dict[str, str] = {
            "token": m_tok.group(1).strip(),
            "expires": m_exp.group(1).strip(),
        }
        if m_asn and m_asn.group(1).strip():
            params["asn"] = m_asn.group(1).strip()
        if m_fhd and m_fhd.group(1) == "true":
            params["h"] = "1"

        sep = "&" if "?" in base_pl else "?"
        master_url = f"{base_pl}{sep}{urllib.parse.urlencode(params)}"
        vix_origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(vix_url))
        return {
            "ok": True,
            "source": "movies_tv",
            "title_id": int(title_id),
            "episode_id": int(episode_id) if episode_id else None,
            "stream_type": "hls",
            "master_url": master_url,
            "referer": f"{vix_origin}/",
            "origin": vix_origin,
            "can_play_fhd": bool(m_fhd and m_fhd.group(1) == "true"),
        }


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
            # Riscrive URI="..." dentro #EXT-X-MEDIA, #EXT-X-KEY, #EXT-X-MAP, #EXT-X-I-FRAME-STREAM-INF
            rewritten = re.sub(
                r'URI="([^"]+)"',
                lambda m: f'URI="{_wrap(m.group(1))}"',
                line,
            )
            out_lines.append(rewritten)
        else:
            out_lines.append(_wrap(st))
    return "\n".join(out_lines) + "\n"
```

## FILE: backend/twitch_adapter.py
```python
"""Adapter SCENA per Twitch (TwixyEngine + GQL + OAuth Device Flow)."""

from __future__ import annotations

import datetime
import inspect
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import PROJECT_ROOT, RESOURCES_DIR, ensure_vendor_paths, load_local_config, save_local_config

TWITCH_GQL_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
TWITCH_TV_CLIENT_ID = "ue6666qo983tsx6so1t0vnawi233wa"
TWITCH_ANDROID_CLIENT_ID = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"
TWITCH_DEVICE_CLIENT_ID = TWITCH_TV_CLIENT_ID
TWITCH_OAUTH_URL = "https://id.twitch.tv/oauth2"
TWITCH_GQL_URL = "https://gql.twitch.tv/gql"

_CLIENT_PROFILES: Dict[str, Dict[str, str]] = {
    "kimne78kx3ncx6brgo4mv6wki5h1ko": {
        "origin": "https://www.twitch.tv",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
    "ue6666qo983tsx6so1t0vnawi233wa": {
        "origin": "https://android.tv.twitch.tv",
        "ua": "Mozilla/5.0 (Linux; Android 7.1; Smart Box C1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
    "kd1unb4b3q4t58fwlpcbzcbnm76a8fp": {
        "origin": "https://www.twitch.tv",
        "ua": "Dalvik/2.1.0 (Linux; U; Android 16; SM-S911B Build/TP1A.220624.014) tv.twitch.android.app/31.8.0/3108006",
    },
    "r8s4dac0uhzifbpu9sjdiwzctle17ff": {
        "origin": "https://m.twitch.tv",
        "ua": "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    },
}


class TwitchOfflineError(RuntimeError):
    def __init__(self, message: str, channel: str = "") -> None:
        super().__init__(message)
        self.channel = channel


class TwitchAdapterError(RuntimeError):
    pass


class TwitchAdapter:
    """Espone catalogo live, categorie, seguiti, preferiti, OAuth, VOD e flussi HLS ad-free."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine: Any = None
        self._ad_server: Any = None
        self._active_live_channel: str = ""
        self._active_live_primary_url: str = ""
        self._active_live_slot_id: str = "main"
        self._device_client_id: str = TWITCH_DEVICE_CLIENT_ID
        self._http = requests.Session()
        _retry = Retry(
            total=3,
            connect=3,
            read=2,
            backoff_factor=0.15,
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset(["GET", "HEAD", "POST"]),
            raise_on_status=False,
        )
        _adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=_retry)
        self._http.mount("http://", _adapter)
        self._http.mount("https://", _adapter)
        self._http.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        })

    def _validate_oauth_token(self, token: str) -> Dict[str, Any]:
        """Valida il token tramite id.twitch.tv/oauth2/validate e restituisce client_id, login, user_id, scopes."""
        tok = str(token or "").strip()
        if not tok:
            return {}
        try:
            r = self._http.get(
                f"{TWITCH_OAUTH_URL}/validate",
                headers={"Authorization": f"OAuth {tok}"},
                timeout=8,
            )
            if r.status_code == 200 and r.content:
                data = r.json()
                if isinstance(data, dict) and data.get("login"):
                    return data
        except Exception:
            pass
        return {}

    @staticmethod
    def _mount_resilient_pool(sess: Any) -> None:
        if sess is None or not hasattr(sess, "mount"):
            return
        try:
            retry_cfg = Retry(
                total=3,
                connect=3,
                read=2,
                backoff_factor=0.15,
                status_forcelist=(502, 503, 504),
                allowed_methods=frozenset(["GET", "HEAD", "POST"]),
                raise_on_status=False,
            )
            adapter = HTTPAdapter(pool_connections=24, pool_maxsize=48, max_retries=retry_cfg)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
        except Exception:
            pass

    def _ensure_engine(self) -> Any:
        with self._lock:
            if self._engine is None:
                ensure_vendor_paths()
                import xtra_gui_core  # type: ignore

                self._engine = xtra_gui_core.TwixyEngine()
                self._mount_resilient_pool(getattr(self._engine, "session", None))
            cfg = load_local_config()
            tok = str(cfg.get("twitch_oauth_token") or "").strip()
            cid = str(cfg.get("twitch_client_id") or "").strip()
            uid = str(cfg.get("twitch_user_id") or "").strip()
            uname = str(cfg.get("twitch_username") or "").strip().lower()
            if hasattr(self._engine, "oauth_token"):
                self._engine.oauth_token = tok
            if cid and hasattr(self._engine, "auth_client_id"):
                self._engine.auth_client_id = cid
            if uid and hasattr(self._engine, "user_id"):
                self._engine.user_id = uid
            if uname:
                setattr(self._engine, "_user_login", uname)
            if not getattr(self._engine, "device_id", ""):
                setattr(self._engine, "device_id", uuid.uuid4().hex)
            return self._engine

    def _ensure_ad_server(self) -> Any:
        with self._lock:
            if self._ad_server is None:
                ensure_vendor_paths()
                import xtra_gui_core  # type: ignore

                self._ad_server = xtra_gui_core.AdStripperHLSServer()
                self._mount_resilient_pool(getattr(self._ad_server, "http", None))
                # Allinea il proxy AdStripper ai parametri Turbo Low-Latency + buffer 30m di Twixy Claude
                try:
                    self._ad_server.MAX_LIVE_BUFFER_SEC = 1800.0
                    self._ad_server._turbo_zero_delay = True
                    self._ad_server._turbo_zero_delay_level = 1
                    if hasattr(self._ad_server, "set_live_delay_ms"):
                        self._ad_server.set_live_delay_ms(150)
                except Exception:
                    pass
            return self._ad_server

    def _gql(
        self,
        query: str,
        variables: Optional[Dict[str, Any]] = None,
        use_auth: bool = False,
        client_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        cid = str(client_id or TWITCH_GQL_CLIENT_ID).strip() or TWITCH_GQL_CLIENT_ID
        prof = _CLIENT_PROFILES.get(cid, _CLIENT_PROFILES[TWITCH_GQL_CLIENT_ID])
        headers: Dict[str, str] = {
            "Client-Id": cid,
            "Content-Type": "application/json",
            "User-Agent": prof["ua"],
            "Origin": prof["origin"],
            "Referer": prof["origin"] + "/",
        }
        if use_auth and token:
            headers["Authorization"] = f"OAuth {token}"

        payload: Dict[str, Any] = {"query": query}
        if variables is not None:
            payload["variables"] = variables

        r = self._http.post(TWITCH_GQL_URL, json=payload, headers=headers, timeout=10)
        if r.status_code != 200:
            raise TwitchAdapterError(f"Twitch GQL HTTP {r.status_code}")
        return r.json() if r.content else {}

    @staticmethod
    def _serialize_stream(raw: Dict[str, Any]) -> Dict[str, Any]:
        login = str(raw.get("login") or raw.get("channel") or "").strip().lower()
        thumb = str(raw.get("thumbnail_url") or raw.get("thumb_url") or "").strip()
        is_live = bool(raw.get("is_live", False))
        if not thumb and login and is_live:
            thumb = f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{login}-640x360.jpg"
        return {
            "source": "twitch",
            "login": login,
            "display_name": str(raw.get("display_name") or login),
            "title": str(raw.get("title") or ""),
            "game": str(raw.get("game") or ""),
            "viewers": int(raw.get("viewers") or 0),
            "is_live": is_live,
            "has_vods": bool(raw.get("has_vods", True)),
            "avatar_url": str(raw.get("avatar_url") or ""),
            "thumbnail_url": thumb,
            "tags": list(raw.get("tags") or [])[:4],
        }

    @staticmethod
    def _serialize_category(raw: Dict[str, Any]) -> Dict[str, Any]:
        name = str(raw.get("name") or raw.get("displayName") or "").strip()
        display_name = str(raw.get("display_name") or raw.get("displayName") or name).strip()
        box = str(raw.get("box_art_url") or raw.get("boxArtURL") or raw.get("avatar_url") or "").strip()
        box = box.replace("{width}", "285").replace("{height}", "380")
        if not box and name:
            box = f"https://static-cdn.jtvnw.net/ttv-boxart/{urllib.parse.quote(name)}-285x380.jpg"
        return {
            "id": str(raw.get("id") or name),
            "name": name,
            "display_name": display_name,
            "box_art_url": box,
            "viewers": int(raw.get("viewers") or raw.get("viewersCount") or 0),
        }

    def health(self) -> Dict[str, Any]:
        try:
            self._ensure_engine()
            return {"ok": True, "engine": "TwixyEngine"}
        except Exception as exc:
            return {"ok": False, "engine": "TwixyEngine", "error": str(exc)}

    # --- OAuth Authentication ---

    def get_auth_status(self) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            return {"ok": True, "authenticated": False, "user": None, "scopes": []}

        val = self._validate_oauth_token(token)
        val_cid = str(val.get("client_id") or cfg.get("twitch_client_id") or "").strip()
        scopes = [str(s) for s in (val.get("scopes") or [])]

        try:
            res = self._gql(
                "query { currentUser { id login displayName profileImageURL(width: 70) } }",
                use_auth=True,
                client_id=val_cid or TWITCH_GQL_CLIENT_ID,
            )
            cu = ((res or {}).get("data") or {}).get("currentUser")
            if not (isinstance(cu, dict) and cu.get("login")) and val_cid and val_cid != TWITCH_GQL_CLIENT_ID:
                res = self._gql(
                    "query { currentUser { id login displayName profileImageURL(width: 70) } }",
                    use_auth=True,
                    client_id=TWITCH_GQL_CLIENT_ID,
                )
                cu = ((res or {}).get("data") or {}).get("currentUser")
            if isinstance(cu, dict) and cu.get("login"):
                login = str(cu["login"]).strip().lower()
                display = str(cu.get("displayName") or login).strip()
                avatar = str(cu.get("profileImageURL") or "").strip()
                uid = str(cu.get("id") or val.get("user_id") or "").strip()
                if (
                    cfg.get("twitch_username") != login
                    or cfg.get("twitch_display_name") != display
                    or cfg.get("twitch_avatar_url") != avatar
                    or (val_cid and cfg.get("twitch_client_id") != val_cid)
                ):
                    cfg["twitch_username"] = login
                    cfg["twitch_display_name"] = display
                    cfg["twitch_avatar_url"] = avatar
                    cfg["twitch_user_id"] = uid
                    if val_cid:
                        cfg["twitch_client_id"] = val_cid
                    save_local_config(cfg)
                return {
                    "ok": True,
                    "authenticated": True,
                    "scopes": scopes,
                    "can_chat": (not scopes) or ("chat:edit" in scopes),
                    "user": {
                        "id": uid,
                        "login": login,
                        "display_name": display,
                        "avatar_url": avatar,
                    },
                }
        except Exception:
            pass

        if val.get("login"):
            login = str(val["login"]).strip().lower()
            uid = str(val.get("user_id") or "").strip()
            cfg["twitch_username"] = login
            cfg["twitch_display_name"] = cfg.get("twitch_display_name") or login
            cfg["twitch_user_id"] = uid
            if val_cid:
                cfg["twitch_client_id"] = val_cid
            save_local_config(cfg)
            return {
                "ok": True,
                "authenticated": True,
                "scopes": scopes,
                "can_chat": (not scopes) or ("chat:edit" in scopes),
                "user": {
                    "id": uid,
                    "login": login,
                    "display_name": str(cfg.get("twitch_display_name") or login),
                    "avatar_url": str(cfg.get("twitch_avatar_url") or ""),
                },
            }

        if cfg.get("twitch_username"):
            return {
                "ok": True,
                "authenticated": True,
                "scopes": scopes,
                "can_chat": True,
                "user": {
                    "id": str(cfg.get("twitch_user_id") or ""),
                    "login": str(cfg.get("twitch_username") or ""),
                    "display_name": str(cfg.get("twitch_display_name") or cfg.get("twitch_username") or ""),
                    "avatar_url": str(cfg.get("twitch_avatar_url") or ""),
                },
            }
        return {"ok": True, "authenticated": False, "user": None, "scopes": []}

    def start_device_auth(self) -> Dict[str, Any]:
        # Usa prima i client ID first-party Android TV / Android con scopes vuoto (come Twixy/Xtra/TDM):
        # concedono accesso completo a GQL (followedLiveUsers, currentUser, Drops) + IRC chat.
        attempts = [
            (TWITCH_TV_CLIENT_ID, ""),
            (TWITCH_ANDROID_CLIENT_ID, ""),
            (TWITCH_TV_CLIENT_ID, "user:read:follows chat:read chat:edit"),
            (TWITCH_GQL_CLIENT_ID, ""),
        ]
        last_err = ""
        for cid, sc in attempts:
            try:
                form_data: Dict[str, str] = {"client_id": cid}
                if sc:
                    form_data["scopes"] = sc
                prof = _CLIENT_PROFILES.get(cid, _CLIENT_PROFILES[TWITCH_GQL_CLIENT_ID])
                r = self._http.post(
                    f"{TWITCH_OAUTH_URL}/device",
                    data=form_data,
                    headers={"User-Agent": prof["ua"]},
                    timeout=10,
                )
                if r.status_code == 200:
                    data = r.json()
                    self._device_client_id = cid
                    return {
                        "ok": True,
                        "device_code": str(data.get("device_code") or ""),
                        "user_code": str(data.get("user_code") or ""),
                        "verification_uri": str(data.get("verification_uri") or "https://www.twitch.tv/activate"),
                        "expires_in": int(data.get("expires_in") or 1800),
                        "interval": int(data.get("interval") or 5),
                    }
                last_err = f"HTTP {r.status_code}: {r.text[:160]}"
            except Exception as exc:
                last_err = str(exc)
        raise TwitchAdapterError(f"Impossibile avviare il login Twitch: {last_err}")

    def poll_device_auth(self, device_code: str) -> Dict[str, Any]:
        dc = str(device_code or "").strip()
        if not dc:
            raise TwitchAdapterError("device_code mancante.")
        try:
            cid = self._device_client_id or TWITCH_DEVICE_CLIENT_ID
            r = self._http.post(
                f"{TWITCH_OAUTH_URL}/token",
                data={
                    "client_id": cid,
                    "device_code": dc,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
                timeout=10,
            )
            data = r.json() if r.content else {}
            if r.status_code != 200:
                err_msg = str(data.get("message") or "authorization_pending")
                if "expired" in err_msg.lower() or "denied" in err_msg.lower():
                    return {"ok": True, "status": "expired", "message": err_msg}
                return {"ok": True, "status": "pending", "message": err_msg}

            access_token = str(data.get("access_token") or "").strip()
            refresh_token = str(data.get("refresh_token") or "").strip()
            if not access_token:
                return {"ok": True, "status": "pending", "message": "Token non ancora disponibile"}

            cfg = load_local_config()
            cfg["twitch_client_id"] = cid
            save_local_config(cfg)
            return self.login_with_token(access_token, refresh_token=refresh_token)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore verifica autorizzazione Twitch: {exc}") from exc

    def login_with_token(self, raw_token: str, refresh_token: str = "") -> Dict[str, Any]:
        token = str(raw_token or "").strip()
        if token.lower().startswith("oauth:"):
            token = token[6:].strip()
        elif token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise TwitchAdapterError("Token OAuth Twitch non valido.")

        cfg = load_local_config()
        cfg["twitch_oauth_token"] = token
        if refresh_token:
            cfg["twitch_refresh_token"] = refresh_token
        save_local_config(cfg)

        status = self.get_auth_status()
        if not status.get("authenticated"):
            cfg["twitch_oauth_token"] = ""
            cfg["twitch_refresh_token"] = ""
            save_local_config(cfg)
            raise TwitchAdapterError("Token OAuth Twitch scaduto o non valido.")

        try:
            self._ensure_engine()
        except Exception:
            pass

        return {
            "ok": True,
            "status": "authorized",
            "authenticated": True,
            "user": status.get("user"),
        }

    def logout(self) -> Dict[str, Any]:
        cfg = load_local_config()
        cfg["twitch_oauth_token"] = ""
        cfg["twitch_refresh_token"] = ""
        cfg["twitch_client_id"] = ""
        cfg["twitch_username"] = ""
        cfg["twitch_display_name"] = ""
        cfg["twitch_user_id"] = ""
        cfg["twitch_avatar_url"] = ""
        save_local_config(cfg)
        if self._engine is not None and hasattr(self._engine, "oauth_token"):
            self._engine.oauth_token = ""
        return {"ok": True, "authenticated": False, "user": None, "scopes": []}

    # --- Followed, Favorites, Twixy Settings & Categories ---

    def _extract_stream_list(self, raw: Any) -> Optional[List[Dict[str, Any]]]:
        if isinstance(raw, tuple) and raw:
            for part in raw:
                found = self._extract_stream_list(part)
                if found is not None:
                    return found
            return None
        if isinstance(raw, dict):
            for k in ("live", "streams", "channels", "followed", "items", "data"):
                if isinstance(raw.get(k), list):
                    raw = raw[k]
                    break
            else:
                return None
        if not isinstance(raw, list):
            return None
        out: List[Dict[str, Any]] = []
        for x in raw:
            if isinstance(x, dict) and (x.get("login") or x.get("channel") or x.get("user_login")):
                if not x.get("login") and x.get("user_login"):
                    x = {**x, "login": x["user_login"]}
                out.append(self._serialize_stream(x))
        return out

    def _followed_via_twixy_engine(self, token: str, token_cid: str, user_id: str, username: str) -> Optional[List[Dict[str, Any]]]:
        eng = self._ensure_engine()
        if hasattr(eng, "oauth_token"):
            eng.oauth_token = token
        if token_cid and hasattr(eng, "auth_client_id"):
            eng.auth_client_id = token_cid
        if user_id and hasattr(eng, "user_id"):
            eng.user_id = user_id
        if username:
            setattr(eng, "_user_login", username)

        # Scopri dinamicamente il metodo reale di TwixyEngine che carica i seguiti
        candidates: List[str] = []
        for name in dir(eng):
            low = name.lower()
            if "follow" not in low or name.startswith("__"):
                continue
            if any(skip in low for skip in ("toggle", "unfollow", "is_", "check", "set_", "button", "state")):
                continue
            if callable(getattr(eng, name, None)):
                candidates.append(name)

        # Ordina dando priorità ai metodi fetch_/get_ live
        candidates.sort(key=lambda n: (0 if ("live" in n.lower() or n.lower().startswith(("fetch_", "get_"))) else 1, n))

        for meth_name in candidates:
            fn = getattr(eng, meth_name, None)
            if not callable(fn):
                continue
            try:
                sig = inspect.signature(fn)
                req_params = [
                    p for p in sig.parameters.values()
                    if p.default is inspect.Parameter.empty and p.kind in (
                        inspect.Parameter.POSITIONAL_ONLY,
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    )
                ]
                if len(req_params) > 0:
                    continue
                res = fn()
                parsed = self._extract_stream_list(res)
                if parsed is not None:
                    return parsed
            except Exception:
                continue
        return None

    def _followed_via_helix(self, token: str, user_id: str, client_id: str) -> List[Dict[str, Any]]:
        headers = {
            "Client-Id": client_id or TWITCH_GQL_CLIENT_ID,
            "Authorization": f"Bearer {token}",
        }
        r = self._http.get(
            "https://api.twitch.tv/helix/streams/followed",
            params={"user_id": user_id, "first": 100},
            headers=headers,
            timeout=10,
        )
        if r.status_code != 200:
            raise TwitchAdapterError(f"Helix HTTP {r.status_code}: {r.text[:160]}")
        out: List[Dict[str, Any]] = []
        for it in (r.json() or {}).get("data") or []:
            if not isinstance(it, dict) or it.get("type") not in (None, "", "live"):
                continue
            thumb = str(it.get("thumbnail_url") or "").replace("{width}", "640").replace("{height}", "360")
            out.append(self._serialize_stream({
                "login": it.get("user_login"),
                "display_name": it.get("user_name"),
                "thumbnail_url": thumb,
                "title": it.get("title"),
                "viewers": it.get("viewer_count"),
                "game": it.get("game_name") or "",
                "is_live": True,
                "tags": it.get("tags") or [],
            }))
        return out

    def _followed_via_gql_live_edges(self, client_id: str = "") -> List[Dict[str, Any]]:
        q = """
        query ($first: Int!, $after: Cursor) {
          currentUser {
            id
            login
            displayName
            followedLiveUsers(first: $first, after: $after) {
              pageInfo { hasNextPage }
              edges {
                cursor
                node {
                  id
                  login
                  displayName
                  profileImageURL(width: 70)
                  stream {
                    id
                    title
                    viewersCount
                    createdAt
                    game { name displayName }
                  }
                }
              }
            }
          }
        }
        """
        out: List[Dict[str, Any]] = []
        seen: set = set()
        after: Optional[str] = None
        for _ in range(3):
            res = self._gql(
                q,
                variables={"first": 30, "after": after},
                use_auth=True,
                client_id=client_id or TWITCH_GQL_CLIENT_ID,
            )
            if (res or {}).get("errors"):
                raise TwitchAdapterError(f"GQL followedLiveUsers: {str(res['errors'])[:140]}")
            cu = ((res or {}).get("data") or {}).get("currentUser")
            if not isinstance(cu, dict):
                raise TwitchAdapterError("GQL: currentUser nullo")
            flu = cu.get("followedLiveUsers") or {}
            edges = flu.get("edges") or []
            for ed in edges:
                nd = (ed or {}).get("node") or {}
                lg = str(nd.get("login") or "").strip().lower()
                st = nd.get("stream")
                if not lg or lg in seen or not isinstance(st, dict):
                    continue
                seen.add(lg)
                gm = st.get("game") or {}
                out.append(self._serialize_stream({
                    "login": lg,
                    "display_name": nd.get("displayName") or lg,
                    "avatar_url": nd.get("profileImageURL") or "",
                    "title": st.get("title") or "",
                    "viewers": st.get("viewersCount") or 0,
                    "game": gm.get("displayName") or gm.get("name") or "",
                    "is_live": True,
                }))
            if not (flu.get("pageInfo") or {}).get("hasNextPage") or not edges:
                break
            after = edges[-1].get("cursor")
            if not after:
                break
        return out

    def _followed_via_gql_user_follows(self, username: str, client_id: str = "") -> List[Dict[str, Any]]:
        """Interroga i canali seguiti tramite GQL `user(login) { follows(...) }` (funziona anche senza scope Helix!)."""
        q = """
        query ($login: String!, $cursor: Cursor) {
          user(login: $login) {
            follows(first: 100, after: $cursor) {
              pageInfo { hasNextPage }
              edges {
                cursor
                node {
                  login
                  displayName
                  profileImageURL(width: 70)
                  stream {
                    id
                    title
                    viewersCount
                    previewImageURL(width: 640, height: 360)
                    game { name displayName }
                  }
                }
              }
            }
          }
        }
        """
        out: List[Dict[str, Any]] = []
        seen: set = set()
        cursor: Optional[str] = None
        for _ in range(3):
            res = self._gql(
                q,
                variables={"login": username, "cursor": cursor},
                use_auth=True,
                client_id=client_id or TWITCH_GQL_CLIENT_ID,
            )
            if (res or {}).get("errors"):
                raise TwitchAdapterError(f"GQL follows: {str(res['errors'])[:140]}")
            user_obj = ((res or {}).get("data") or {}).get("user")
            if not isinstance(user_obj, dict):
                raise TwitchAdapterError("GQL: utente non trovato")
            follows = user_obj.get("follows") or {}
            edges = follows.get("edges") or []
            for ed in edges:
                nd = (ed or {}).get("node") or {}
                lg = str(nd.get("login") or "").strip().lower()
                if not lg or lg in seen:
                    continue
                seen.add(lg)
                st = nd.get("stream")
                is_live = isinstance(st, dict) and bool(st.get("id") or st.get("title") or st.get("viewersCount") is not None)
                gm = (st.get("game") or {}) if isinstance(st, dict) else {}
                out.append(self._serialize_stream({
                    "login": lg,
                    "display_name": nd.get("displayName") or lg,
                    "avatar_url": nd.get("profileImageURL") or "",
                    "thumbnail_url": st.get("previewImageURL") if isinstance(st, dict) else "",
                    "title": st.get("title") if isinstance(st, dict) else "",
                    "viewers": st.get("viewersCount") if isinstance(st, dict) else 0,
                    "game": gm.get("displayName") or gm.get("name") or "",
                    "is_live": is_live,
                }))
            has_next = bool((follows.get("pageInfo") or {}).get("hasNextPage"))
            if not has_next or not edges:
                break
            cursor = edges[-1].get("cursor")
            if not cursor:
                break
        return out

    def get_followed_streams(self) -> Dict[str, Any]:
        cfg = load_local_config()
        token = str(cfg.get("twitch_oauth_token") or "").strip()
        if not token:
            return {"ok": True, "authenticated": False, "streams": []}

        val = self._validate_oauth_token(token)
        token_cid = str(val.get("client_id") or cfg.get("twitch_client_id") or "").strip()
        scopes = [str(s) for s in (val.get("scopes") or [])]
        user_id = str(val.get("user_id") or cfg.get("twitch_user_id") or "").strip()
        username = str(val.get("login") or cfg.get("twitch_username") or "").strip().lower()
        if not user_id or not username:
            try:
                self.get_auth_status()
                cfg = load_local_config()
                user_id = user_id or str(cfg.get("twitch_user_id") or "").strip()
                username = username or str(cfg.get("twitch_username") or "").strip().lower()
            except Exception:
                pass

        errors: List[str] = []
        streams: Optional[List[Dict[str, Any]]] = None

        # Ordine Client-ID: PRIMA il client_id reale del token (fondamentale per Twitch GQL!)
        ordered_cids = list(dict.fromkeys([
            c for c in (token_cid, TWITCH_TV_CLIENT_ID, TWITCH_ANDROID_CLIENT_ID, TWITCH_GQL_CLIENT_ID) if c
        ]))

        # 1) TwixyEngine nativo (usa lo stesso identico metodo di Twixy!)
        try:
            eng_res = self._followed_via_twixy_engine(token, token_cid, user_id, username)
            if eng_res is not None:
                streams = eng_res
        except Exception as exc:
            errors.append(f"Twixy: {exc}")

        # 2) GQL currentUser.followedLiveUsers (first: 30 paginato) col Client-ID abbinato al token
        if streams is None:
            for cid in ordered_cids:
                try:
                    streams = self._followed_via_gql_live_edges(client_id=cid)
                    break
                except Exception as exc:
                    errors.append(f"GQL live({cid[:6]}): {exc}")

        # 3) Helix /helix/streams/followed col Client-ID reale del token
        if streams is None and user_id:
            try:
                streams = self._followed_via_helix(token, user_id, token_cid or TWITCH_TV_CLIENT_ID)
            except Exception as exc:
                errors.append(f"Helix: {exc}")

        # 4) Fallback GQL user(login) { follows(...) }
        if streams is None and username:
            for cid in ordered_cids[:2]:
                try:
                    streams = self._followed_via_gql_user_follows(username, client_id=cid)
                    break
                except Exception as exc:
                    errors.append(f"GQL follows({cid[:6]}): {exc}")

        if streams is None:
            hint = ""
            if token_cid == TWITCH_GQL_CLIENT_ID and "user:read:follows" not in scopes:
                hint = " Il token salvato non ha i permessi per i seguiti: clicca «Riconnetti Twitch» per rifare l'accesso."
            raise TwitchAdapterError(
                "Errore caricamento canali seguiti." + hint + " [" + (" | ".join(errors[:3]) or "sconosciuto") + "]"
            )
        streams.sort(key=lambda s: (not s["is_live"], -s["viewers"], s["login"]))
        return {"ok": True, "authenticated": True, "streams": streams}

    def get_twixy_settings(self) -> Dict[str, Any]:
        cfg = load_local_config()
        return {
            "ok": True,
            "settings": {
                "stream_mode": str(cfg.get("twitch_stream_mode") or "direct_embed"),
                "default_quality": str(cfg.get("twitch_default_quality") or ""),
                "ad_stripper_enabled": bool(cfg.get("twitch_ad_stripper_enabled", True)),
                "chat_show_timestamps": bool(cfg.get("twitch_chat_show_timestamps", False)),
                "chat_show_badges": bool(cfg.get("twitch_chat_show_badges", True)),
                "chat_enable_third_party_emotes": bool(cfg.get("twitch_chat_enable_third_party_emotes", True)),
                "chat_font_size": int(cfg.get("twitch_chat_font_size") or 13),
            },
        }

    def update_twixy_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        cfg = load_local_config()
        if "stream_mode" in patch and patch["stream_mode"] in ("proxy_first", "direct_embed", "xtra_direct"):
            cfg["twitch_stream_mode"] = patch["stream_mode"]
            cfg["twitch_stream_mode_user_set"] = True
        if "default_quality" in patch:
            cfg["twitch_default_quality"] = str(patch["default_quality"] or "")[:24]
        if "ad_stripper_enabled" in patch:
            cfg["twitch_ad_stripper_enabled"] = bool(patch["ad_stripper_enabled"])
        if "chat_show_timestamps" in patch:
            cfg["twitch_chat_show_timestamps"] = bool(patch["chat_show_timestamps"])
        if "chat_show_badges" in patch:
            cfg["twitch_chat_show_badges"] = bool(patch["chat_show_badges"])
        if "chat_enable_third_party_emotes" in patch:
            cfg["twitch_chat_enable_third_party_emotes"] = bool(patch["chat_enable_third_party_emotes"])
        if "chat_font_size" in patch:
            cfg["twitch_chat_font_size"] = max(11, min(18, int(patch["chat_font_size"] or 13)))
        save_local_config(cfg)
        return self.get_twixy_settings()

    def get_favorites(self) -> Dict[str, Any]:
        cfg = load_local_config()
        favs = [str(x).strip().lower() for x in (cfg.get("twitch_favorites") or []) if str(x).strip()]
        favs = list(dict.fromkeys(favs))
        if not favs:
            return {"ok": True, "favorites": [], "streams": []}

        status_by_login: Dict[str, Dict[str, Any]] = {}
        try:
            eng = self._ensure_engine()
            rows = eng.get_channels_status(favs) or []
            for r in rows:
                if isinstance(r, dict):
                    ser = self._serialize_stream(r)
                    if ser["login"]:
                        status_by_login[ser["login"]] = ser
        except Exception:
            pass

        streams: List[Dict[str, Any]] = []
        for login in favs:
            if login in status_by_login:
                streams.append(status_by_login[login])
            else:
                streams.append(self._serialize_stream({
                    "login": login,
                    "display_name": login,
                    "is_live": False,
                    "viewers": 0,
                }))

        streams.sort(key=lambda s: (not s["is_live"], -s["viewers"], s["login"]))
        return {"ok": True, "favorites": favs, "streams": streams}

    def toggle_favorite(self, channel: str) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale mancante.")
        cfg = load_local_config()
        favs = [str(x).strip().lower() for x in (cfg.get("twitch_favorites") or []) if str(x).strip()]
        favs = list(dict.fromkeys(favs))
        if ch in favs:
            favs.remove(ch)
            is_fav = False
        else:
            favs.insert(0, ch)
            is_fav = True
        cfg["twitch_favorites"] = favs
        save_local_config(cfg)
        return {"ok": True, "channel": ch, "is_favorite": is_fav, "favorites": favs}

    def get_categories(self, query: str = "", limit: int = 60) -> Dict[str, Any]:
        q = str(query or "").strip()
        lim = max(12, min(80, int(limit or 60)))
        seen: Dict[str, Dict[str, Any]] = {}

        def _add_cat(raw: Any) -> None:
            if not isinstance(raw, dict):
                return
            ser = self._serialize_category(raw)
            key = ser["name"].lower()
            if not key:
                return
            prev = seen.get(key)
            if prev is None or ser["viewers"] > prev["viewers"]:
                seen[key] = ser

        if q:
            try:
                res1 = self._gql(
                    """
                    query ($q: String!) {
                      searchFor(userQuery: $q, platform: "web") {
                        games {
                          items {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"q": q},
                    use_auth=False,
                )
                items = (((res1 or {}).get("data") or {}).get("searchFor") or {}).get("games") or {}
                for it in items.get("items") or []:
                    _add_cat(it)
            except Exception:
                pass

            try:
                res2 = self._gql(
                    """
                    query ($q: String!, $first: Int!) {
                      searchCategories(query: $q, first: $first) {
                        edges {
                          node {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"q": q, "first": 40},
                    use_auth=False,
                )
                edges = (((res2 or {}).get("data") or {}).get("searchCategories") or {}).get("edges") or []
                for ed in edges:
                    _add_cat((ed or {}).get("node"))
            except Exception:
                pass
        else:
            try:
                res_top = self._gql(
                    """
                    query ($first: Int!) {
                      gameTop(first: $first) {
                        edges {
                          node {
                            id
                            name
                            displayName
                            viewersCount
                            boxArtURL(width: 285, height: 380)
                          }
                        }
                      }
                    }
                    """,
                    variables={"first": lim},
                    use_auth=False,
                )
                edges = (((res_top or {}).get("data") or {}).get("gameTop") or {}).get("edges") or []
                for ed in edges:
                    _add_cat((ed or {}).get("node"))
            except Exception:
                pass

            if len(seen) < 20:
                try:
                    eng = self._ensure_engine()
                    for c in eng.fetch_top_categories(limit=lim) or []:
                        _add_cat(c)
                except Exception:
                    pass

        categories = sorted(seen.values(), key=lambda c: (-c["viewers"], c["display_name"].lower()))
        return {"ok": True, "query": q, "categories": categories[:lim]}

    def get_home(self, category: str = "", limit: int = 36) -> Dict[str, Any]:
        try:
            eng = self._ensure_engine()
            cats_res = self.get_categories(limit=60)
            categories = cats_res.get("categories") or []

            target_cat = str(category or "").strip()
            if not target_cat:
                target_cat = categories[0]["name"] if categories else "Just Chatting"

            raw_streams = eng.fetch_category_streams(target_cat, limit=max(12, min(60, int(limit or 36)))) or []
            streams = [self._serialize_stream(s) for s in raw_streams if isinstance(s, dict)]
            streams.sort(key=lambda s: s["viewers"], reverse=True)
            return {
                "ok": True,
                "active_category": target_cat,
                "categories": categories,
                "streams": streams,
            }
        except Exception as exc:
            raise TwitchAdapterError(f"Errore caricamento Twitch: {exc}") from exc

    def search(self, query: str) -> Dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            return {"ok": True, "query": "", "streams": []}
        try:
            eng = self._ensure_engine()
            raw = eng.search_channels(q, limit=30) or []
            streams = [self._serialize_stream(s) for s in raw if isinstance(s, dict)]
            streams.sort(key=lambda s: (not s["is_live"], -s["viewers"]))
            return {"ok": True, "query": q, "streams": streams}
        except Exception as exc:
            raise TwitchAdapterError(f"Errore ricerca Twitch: {exc}") from exc

    def get_channel_vods(self, channel: str, limit: int = 24) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")
        try:
            eng = self._ensure_engine()
            raw_vods = eng.get_channel_vods(ch, limit=int(limit)) or []
            vods = [
                {
                    "id": str(v.get("id") or ""),
                    "channel": ch,
                    "display_name": str(v.get("display_name") or ch),
                    "title": str(v.get("title") or "VOD Twitch"),
                    "duration": int(v.get("duration") or 0),
                    "views": int(v.get("views") or 0),
                    "created_at": str(v.get("created_at") or ""),
                    "game": str(v.get("game") or ""),
                    "thumbnail_url": str(v.get("thumb_url") or ""),
                    "avatar_url": str(v.get("avatar_url") or ""),
                    "sub_only": bool(v.get("sub_only")),
                }
                for v in raw_vods
                if isinstance(v, dict) and v.get("id")
            ]
            return {"ok": True, "channel": ch, "vods": vods}
        except Exception as exc:
            raise TwitchAdapterError(f"Impossibile recuperare i VOD di {ch}: {exc}") from exc

    def extract_live_stream(self, channel: str, preferred_quality: str = "") -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")
        cfg = load_local_config()
        stream_mode = str(cfg.get("twitch_stream_mode") or "direct_embed")
        ad_stripper_on = bool(cfg.get("twitch_ad_stripper_enabled", True))
        if not preferred_quality:
            preferred_quality = str(cfg.get("twitch_default_quality") or "")
        try:
            eng = self._ensure_engine()
            res = eng.get_live_stream_qualities(ch, mode=stream_mode)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore connessione Twitch per {ch}: {exc}") from exc

        primary_map: Dict[str, str] = {}
        backup_map: Dict[str, str] = {}
        mode_label = ""
        if isinstance(res, tuple):
            if len(res) >= 1 and isinstance(res[0], dict):
                primary_map = res[0]
            if len(res) >= 2 and isinstance(res[1], dict):
                backup_map = res[1]
            if len(res) >= 3:
                mode_label = str(res[2] or "")
        elif isinstance(res, dict):
            primary_map = res

        if not primary_map:
            raise TwitchOfflineError(f"Il canale {ch} è attualmente offline.", channel=ch)

        qualities = [
            k for k in primary_map.keys()
            if "audio" not in k.lower() and "video only" not in k.lower()
        ]
        if not qualities:
            qualities = list(primary_map.keys())
        chosen_q = preferred_quality if preferred_quality in primary_map else qualities[0]
        primary_url = str(primary_map[chosen_q])

        def _q_height(label: str) -> int:
            low = str(label or "").lower()
            if "audio" in low or "video only" in low:
                return 0
            m = re.search(r"(\d{3,4})p", low)
            if m:
                return int(m.group(1))
            if "source" in low or "chunked" in low or "best" in low:
                return 1080
            return 0

        def _same_tier_backups(bmap: Dict[str, str], target_q: str, skip_url: str) -> List[str]:
            if not bmap:
                return []
            target_h = _q_height(target_q)
            min_h = 900 if target_h >= 900 else (720 if target_h >= 720 else target_h)
            out: List[str] = []
            exact = str(bmap.get(target_q) or "")
            if exact and exact != skip_url:
                out.append(exact)
            ranked = sorted(bmap.items(), key=lambda kv: _q_height(kv[0]), reverse=True)
            for k, u in ranked:
                if not u or u == skip_url or u in out:
                    continue
                kh = _q_height(k)
                if kh <= 0:
                    continue
                if min_h > 0 and kh < min_h:
                    continue
                out.append(str(u))
                if len(out) >= 4:
                    break
            return out

        extra_backups = _same_tier_backups(backup_map, chosen_q, primary_url)
        backup_url = extra_backups[0] if extra_backups else ""

        upstream_url = primary_url
        slot_id = "main"
        if ad_stripper_on:
            try:
                ad_srv = self._ensure_ad_server()

                def _refresh_cb() -> tuple:
                    try:
                        if hasattr(eng, "refresh_slot_urls"):
                            return eng.refresh_slot_urls(ch, chosen_q)
                        r_new = eng.get_live_stream_qualities(ch, mode=stream_mode)
                        pm = r_new[0] if isinstance(r_new, tuple) and r_new and isinstance(r_new[0], dict) else {}
                        bm = r_new[1] if isinstance(r_new, tuple) and len(r_new) >= 2 and isinstance(r_new[1], dict) else {}
                        np = pm.get(chosen_q) or (next(iter(pm.values()), None) if pm else None)
                        nb = _same_tier_backups(bm, chosen_q, str(np or ""))
                        return np, nb
                    except Exception:
                        return None, []

                try:
                    local_ad_free = ad_srv.set_target_stream(
                        primary_url,
                        backup_url=backup_url or (extra_backups[0] if extra_backups else None),
                        backup_urls=extra_backups,
                        is_vod=False,
                        slot_id=slot_id,
                        refresh_cb=_refresh_cb,
                    )
                except TypeError:
                    local_ad_free = ad_srv.set_target_stream(
                        primary_url,
                        backup_url=backup_url,
                        is_vod=False,
                        slot_id=slot_id,
                    )
                if isinstance(local_ad_free, str) and local_ad_free.startswith("http"):
                    upstream_url = local_ad_free
            except Exception:
                upstream_url = primary_url

        with self._lock:
            self._active_live_channel = ch
            self._active_live_primary_url = primary_url
            self._active_live_slot_id = slot_id

        status_info: Dict[str, Any] = {}
        try:
            st_list = eng.get_channels_status([ch]) or []
            if st_list and isinstance(st_list[0], dict):
                status_info = self._serialize_stream(st_list[0])
        except Exception:
            pass

        return {
            "ok": True,
            "source": "twitch",
            "channel": ch,
            "display_name": status_info.get("display_name") or ch,
            "title": status_info.get("title") or f"{ch} — Live su Twitch",
            "game": status_info.get("game") or "",
            "viewers": status_info.get("viewers") or 0,
            "avatar_url": status_info.get("avatar_url") or "",
            "stream_type": "hls",
            "is_live": True,
            "quality": chosen_q,
            "qualities": qualities,
            "mode_label": mode_label,
            "upstream_url": upstream_url,
            "backup_upstream_url": primary_url if upstream_url != primary_url else backup_url,
            "referer": "https://www.twitch.tv/",
            "origin": "https://www.twitch.tv",
        }

    def extract_vod_stream(self, vod_id: str, channel: str = "", preferred_quality: str = "") -> Dict[str, Any]:
        vid = str(vod_id or "").strip()
        if not vid:
            raise TwitchAdapterError("ID VOD Twitch mancante.")
        try:
            eng = self._ensure_engine()
            vod_info = {"id": vid, "channel": str(channel or "").strip().lower()}
            res = eng.get_vod_qualities(vod_info)
        except Exception as exc:
            raise TwitchAdapterError(f"Errore estrazione VOD {vid}: {exc}") from exc

        qual_map: Dict[str, str] = {}
        if isinstance(res, tuple) and res and isinstance(res[0], dict):
            qual_map = res[0]
        elif isinstance(res, dict):
            qual_map = res

        if not qual_map:
            raise TwitchAdapterError(f"Flusso VOD {vid} non disponibile (potrebbe essere riservato agli abbonati).")

        qualities = [k for k in qual_map.keys() if "audio" not in k.lower()] or list(qual_map.keys())
        chosen_q = preferred_quality if preferred_quality in qual_map else qualities[0]
        return {
            "ok": True,
            "source": "twitch",
            "vod_id": vid,
            "channel": str(channel or "").strip().lower(),
            "stream_type": "hls",
            "is_live": False,
            "quality": chosen_q,
            "qualities": qualities,
            "upstream_url": str(qual_map[chosen_q]),
            "referer": "https://www.twitch.tv/",
            "origin": "https://www.twitch.tv",
        }

    @staticmethod
    def _find_ffmpeg_bin() -> str:
        found = shutil.which("ffmpeg")
        if found:
            return found
        candidates = [
            RESOURCES_DIR / "bin" / "ffmpeg.exe",
            RESOURCES_DIR / "ffmpeg.exe",
            PROJECT_ROOT / "build_assets" / "bin" / "ffmpeg.exe",
            PROJECT_ROOT / "vendor" / "twixy" / "ffmpeg.exe",
            PROJECT_ROOT / "vendor" / "ffmpeg" / "ffmpeg.exe",
            PROJECT_ROOT.parent / "Twixy Claude" / "ffmpeg.exe",
            PROJECT_ROOT.parent / "Twixy Complete" / "ffmpeg.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
        ]
        for cand in candidates:
            try:
                if cand.is_file():
                    return str(cand)
            except Exception:
                continue
        return ""

    @staticmethod
    def _clips_output_dir() -> Path:
        home = Path.home()
        videos_dir = home / "Videos"
        base = videos_dir if videos_dir.is_dir() else home
        out_dir = base / "SCENA Clips"
        out_dir.mkdir(parents=True, exist_ok=True)
        return out_dir

    def _get_buffered_live_segments(self, channel: str) -> List[Dict[str, Any]]:
        ch = str(channel or "").strip().lower()
        ad_srv = self._ad_server
        if ad_srv is None:
            return []
        try:
            lock = getattr(ad_srv, "_lock", None)
            slots = getattr(ad_srv, "slots", None)
            if not isinstance(slots, dict):
                return []
            if lock is not None:
                with lock:
                    sl = slots.get("main") or slots.get(f"scena_{ch}")
                    segs = list((sl or {}).get("live_segments") or [])
            else:
                sl = slots.get("main") or slots.get(f"scena_{ch}")
                segs = list((sl or {}).get("live_segments") or [])
            if self._active_live_channel and ch and self._active_live_channel != ch and slots.get(f"scena_{ch}") is None:
                return []
            return [dict(s) for s in segs if isinstance(s, dict)]
        except Exception:
            return []

    def get_clip_buffer_status(self, channel: str) -> Dict[str, Any]:
        ch = str(channel or "").strip().lower()
        segs = self._get_buffered_live_segments(ch)
        total_sec = sum(float(s.get("duration") or 2.0) for s in segs)
        return {
            "ok": True,
            "channel": ch,
            "buffered_sec": round(total_sec, 1),
            "segments_count": len(segs),
            "has_ffmpeg": bool(self._find_ffmpeg_bin()),
            "clips_dir": str(self._clips_output_dir()),
        }

    def _fetch_live_segments_direct(self, channel: str) -> List[Dict[str, Any]]:
        """Fallback se il buffer locale AdStripper è ancora vuoto: legge i segmenti correnti dalla playlist live."""
        ch = str(channel or "").strip().lower()
        pl_url = ""
        with self._lock:
            if self._active_live_channel == ch and self._active_live_primary_url:
                pl_url = self._active_live_primary_url
        if not pl_url:
            eng = self._ensure_engine()
            cfg = load_local_config()
            mode = str(cfg.get("twitch_stream_mode") or "direct_embed")
            res = eng.get_live_stream_qualities(ch, mode=mode)
            qmap = res[0] if isinstance(res, tuple) and res and isinstance(res[0], dict) else (res if isinstance(res, dict) else {})
            if qmap:
                pl_url = str(next(iter(qmap.values())))
        if not pl_url:
            return []

        r = self._http.get(pl_url, timeout=10)
        if r.status_code != 200 or "#EXTM3U" not in r.text:
            return []

        base_url = r.url or pl_url
        segs: List[Dict[str, Any]] = []
        cur_dur = 2.0
        cur_map = ""
        for raw_ln in r.text.splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            if ln.startswith("#EXT-X-MAP:"):
                m = re.search(r'URI="([^"]+)"', ln)
                if m:
                    cur_map = urllib.parse.urljoin(base_url, m.group(1))
            elif ln.startswith("#EXTINF:"):
                try:
                    cur_dur = float(ln.split(":", 1)[1].split(",", 1)[0].strip())
                except Exception:
                    cur_dur = 2.0
            elif not ln.startswith("#"):
                seg_u = urllib.parse.urljoin(base_url, ln)
                ext = ".m4s" if ".m4s" in seg_u.lower() or ".mp4" in seg_u.lower() else ".ts"
                segs.append({
                    "url": seg_u,
                    "duration": cur_dur,
                    "ext": ext,
                    "map_url": cur_map,
                    "local_path": "",
                    "map_local_path": "",
                })
                cur_dur = 2.0
        return segs

    def create_clip(self, channel: str, title: str = "", duration_sec: int = 30) -> Dict[str, Any]:
        """Sistema Clip Studio locale identico a Twixy Claude: ritaglia dal buffer HLS live ed esporta .mp4 (o .ts) su PC."""
        ch = str(channel or "").strip().lower()
        if not ch:
            raise TwitchAdapterError("Canale Twitch mancante.")

        target_sec = max(5.0, min(180.0, float(duration_sec or 30)))

        # 1) Recupera i segmenti dal buffer locale continuo di AdStripperHLSServer (come Twixy Claude)
        segs = self._get_buffered_live_segments(ch)
        if not segs and self._ad_server is not None:
            try:
                self._ad_server.fetch_and_strip_ads("main", from_poller=True)
                time.sleep(0.25)
                segs = self._get_buffered_live_segments(ch)
            except Exception:
                pass
        if not segs:
            segs = self._fetch_live_segments_direct(ch)
        if not segs:
            raise TwitchAdapterError(
                f"Buffer live non ancora disponibile per {ch}. Attendi qualche secondo di riproduzione e riprova."
            )

        # 2) Seleziona gli ultimi N segmenti che coprono target_sec
        selected: List[Dict[str, Any]] = []
        acc = 0.0
        for ent in reversed(segs):
            selected.append(ent)
            acc += max(0.5, float(ent.get("duration") or 2.0))
            if acc >= target_sec:
                break
        selected.reverse()

        # 3) Assicura che ogni segmento esista localmente su disco
        tmp_dir = Path(tempfile.mkdtemp(prefix="scena_clip_"))
        local_files: List[Path] = []
        init_map_path: Optional[Path] = None
        is_fmp4 = False

        try:
            for idx, ent in enumerate(selected):
                lp_raw = str(ent.get("local_path") or "").strip()
                ext_raw = str(ent.get("ext") or "").strip().lower()
                seg_url = str(ent.get("url") or "").strip()
                if not ext_raw:
                    ext_raw = ".m4s" if (".m4s" in seg_url.lower() or ".mp4" in seg_url.lower()) else ".ts"
                if ext_raw in (".m4s", ".mp4", "m4s", "mp4"):
                    is_fmp4 = True
                if not ext_raw.startswith("."):
                    ext_raw = "." + ext_raw

                # Eventuale init segment fMP4 (#EXT-X-MAP)
                if init_map_path is None:
                    mlp = str(ent.get("map_local_path") or "").strip()
                    if mlp and os.path.isfile(mlp) and os.path.getsize(mlp) > 0:
                        init_map_path = Path(mlp)
                    elif ent.get("map_url"):
                        try:
                            rm = self._http.get(str(ent["map_url"]), timeout=6)
                            if rm.status_code == 200 and rm.content:
                                mp_dst = tmp_dir / "init.mp4"
                                mp_dst.write_bytes(rm.content)
                                init_map_path = mp_dst
                                is_fmp4 = True
                        except Exception:
                            pass

                if lp_raw and os.path.isfile(lp_raw) and os.path.getsize(lp_raw) > 0:
                    local_files.append(Path(lp_raw))
                    continue

                if seg_url:
                    try:
                        rs = self._http.get(seg_url, timeout=8)
                        if rs.status_code == 200 and rs.content:
                            dst = tmp_dir / f"seg_{idx:04d}{ext_raw}"
                            dst.write_bytes(rs.content)
                            local_files.append(dst)
                    except Exception:
                        continue

            if not local_files:
                raise TwitchAdapterError(
                    f"Nessun segmento video pronto per la clip su {ch}. Riprova tra 2-3 secondi."
                )

            # 4) Costruisci nome file in ~/Videos/SCENA Clips/
            out_dir = self._clips_output_dir()
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_title = re.sub(r"[^a-zA-Z0-9_\- ]+", "", str(title or "").strip()).strip().replace(" ", "_")[:36]
            base_name = f"{ch}_{safe_title}_{stamp}" if safe_title else f"{ch}_{stamp}_{int(round(acc))}s"

            ffmpeg_bin = self._find_ffmpeg_bin()
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            out_path: Optional[Path] = None

            if ffmpeg_bin:
                mp4_target = out_dir / f"{base_name}.mp4"
                if is_fmp4 and init_map_path and init_map_path.is_file():
                    raw_fmp4 = tmp_dir / "combined.mp4"
                    with raw_fmp4.open("wb") as wf:
                        wf.write(init_map_path.read_bytes())
                        for lf in local_files:
                            wf.write(lf.read_bytes())
                    cmd = [
                        ffmpeg_bin, "-y", "-v", "error",
                        "-i", str(raw_fmp4),
                        "-c", "copy", "-movflags", "+faststart",
                        str(mp4_target),
                    ]
                    proc = subprocess.run(cmd, capture_output=True, timeout=45, creationflags=creationflags)
                    if proc.returncode == 0 and mp4_target.is_file() and mp4_target.stat().st_size > 0:
                        out_path = mp4_target
                else:
                    concat_txt = tmp_dir / "concat.txt"
                    lines = []
                    for lf in local_files:
                        escaped = lf.resolve().as_posix().replace("'", "'\\''")
                        lines.append(f"file '{escaped}'")
                    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")

                    for extra_flags in (
                        ["-c", "copy", "-movflags", "+faststart"],
                        ["-fflags", "+genpts", "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart"],
                    ):
                        cmd = [
                            ffmpeg_bin, "-y", "-v", "error",
                            "-f", "concat", "-safe", "0",
                            "-i", str(concat_txt),
                            *extra_flags,
                            str(mp4_target),
                        ]
                        proc = subprocess.run(cmd, capture_output=True, timeout=45, creationflags=creationflags)
                        if proc.returncode == 0 and mp4_target.is_file() and mp4_target.stat().st_size > 0:
                            out_path = mp4_target
                            break

            # Fallback senza FFmpeg (o se remux fallisce): salva direttamente stream concatenato .ts / .mp4
            if out_path is None:
                ext_out = ".mp4" if (is_fmp4 and init_map_path) else ".ts"
                fb_target = out_dir / f"{base_name}{ext_out}"
                with fb_target.open("wb") as wf:
                    if is_fmp4 and init_map_path and init_map_path.is_file():
                        wf.write(init_map_path.read_bytes())
                    for lf in local_files:
                        wf.write(lf.read_bytes())
                out_path = fb_target

            size_bytes = out_path.stat().st_size if out_path.is_file() else 0
            total_buffered = sum(float(s.get("duration") or 2.0) for s in segs)
            return {
                "ok": True,
                "mode": "local",
                "channel": ch,
                "display_name": ch,
                "slug": out_path.stem,
                "clip_url": str(out_path),
                "edit_url": str(out_path.parent),
                "file_path": str(out_path),
                "file_name": out_path.name,
                "folder_path": str(out_path.parent),
                "duration_sec": round(acc, 1),
                "buffered_sec": round(total_buffered, 1),
                "size_bytes": int(size_bytes),
                "used_ffmpeg": bool(ffmpeg_bin and out_path.suffix.lower() == ".mp4"),
                "title": str(title or "").strip() or f"Clip {ch} ({int(round(acc))}s)",
            }
        finally:
            try:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass

    def shutdown(self) -> None:
        if self._ad_server is not None:
            try:
                self._ad_server.shutdown()
            except Exception:
                pass
            self._ad_server = None
```

## FILE: backend/twitch_chat.py
```python
"""Motore live chat IRC Twitch, emote (Twitch/7TV/BTTV/FFZ), Hype Train, Sondaggi, Pronostici e Messaggi Fissati.

Riutilizza il trasporto IRC resiliente (WSS :443 + TLS :6697) e le query GQL di `vendor/twixy/`.
"""

from __future__ import annotations

import datetime
import queue
import random
import re
import socket
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import requests

from .config import ensure_vendor_paths, load_local_config

ensure_vendor_paths()

TWITCH_GQL_URL = "https://gql.twitch.tv/gql"
TWITCH_GQL_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"

DEFAULT_TWITCH_GLOBALS: List[Tuple[str, str]] = [
    ("Kappa", "25"),
    ("LUL", "425618"),
    ("PogChamp", "305954156"),
    ("Keepo", "1902"),
    ("BibleThump", "86"),
    ("DansGame", "33"),
    ("Kreygasm", "41"),
    ("4Head", "354"),
    ("ResidentSleeper", "245"),
    ("WutFace", "28087"),
    ("FailFish", "360"),
    ("NotLikeThis", "58765"),
    ("SeemsGood", "64138"),
    ("VoHiYo", "81274"),
    ("HeyGuys", "30259"),
    ("BabyRage", "22639"),
    ("PJSalt", "36"),
    ("SwiftRage", "34"),
    ("SMOrc", "52"),
    ("TriHard", "120232"),
    ("CoolCat", "58127"),
    ("CurseLit", "114836"),
    ("StinkyCheese", "90076"),
    ("bleedPurple", "166266"),
    ("PopCorn", "115233"),
    ("OSFrog", "55338"),
    ("KonCha", "160400"),
    ("TehePelo", "160404"),
]

UNICODE_EMOJIS: List[str] = [
    "😂", "🔥", "❤️", "😍", "😭", "💀", "🤣", "👏", "🙌", "😎",
    "😱", "🤯", "🤩", "🥳", "👀", "💯", "✨", "⚡", "🏆", "👑",
    "🎮", "⚽", "🇮🇹", "🍿", "🫡", "🤝", "💪", "🙏", "😤", "🥶",
    "🤡", "🐐", "💎", "🚀", "🎉", "🫶", "😈", "👀", "🤔", "😴",
]

_HYPE_AND_PINS_GQL = """
query ($login: String!) {
  channel(name: $login) {
    id
    name
    pinnedChatMessages(first: 5) {
      edges {
        node {
          id
          type
          startsAt
          endsAt
          pinnedBy { id login displayName }
          pinnedMessage {
            id
            sender { id login displayName chatColor }
            content {
              text
              fragments {
                text
                content {
                  __typename
                  ... on Emote { id token }
                }
              }
            }
          }
        }
      }
    }
    hypeTrain {
      execution {
        id
        isGoldenKappaTrain
        isTreasureTrain
        startedAt
        expiresAt
        progress {
          level { value goal rewards { id type } }
          goal
          total
          remainingSeconds
          progression
        }
        allTimeHigh { level { value } total }
        conductors {
          source
          user { id login displayName profileImageURL(width: 70) }
        }
      }
    }
  }
}
"""

_POLLS_AND_PREDS_GQL = """
query GetChannelPollsAndPredictions($login: String!) {
  user(login: $login) {
    channel {
      activePoll {
        id title status endedAt totalVoters remainingDurationMilliseconds
        choices { id title totalVoters }
      }
      polls(first: 1) {
        edges {
          node {
            id title status endedAt totalVoters remainingDurationMilliseconds
            choices { id title totalVoters }
          }
        }
      }
      activePredictionEvents {
        id title status predictionWindowSeconds createdAt lockedAt endedAt
        winningOutcome { id title }
        outcomes { id title color totalUsers totalPoints }
      }
      resolvedPredictionEvents(first: 1) {
        edges {
          node {
            id title status endedAt
            winningOutcome { id title }
            outcomes { id title color totalUsers totalPoints }
          }
        }
      }
    }
  }
}
"""


def _parse_iso_ts(iso_str: Any) -> float:
    s = str(iso_str or "").strip()
    if not s:
        return 0.0
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        if "." in s:
            head, tail = s.split(".", 1)
            tz = ""
            for sep in ("+", "-"):
                if sep in tail:
                    frac, rest = tail.split(sep, 1)
                    tz = sep + rest
                    tail = frac
                    break
            s = f"{head}.{tail[:6]}{tz}"
        return datetime.datetime.fromisoformat(s).timestamp()
    except Exception:
        return 0.0


def _unescape_irc_tag(val: str) -> str:
    return (
        val.replace(r"\s", " ")
        .replace(r"\:", ";")
        .replace(r"\r", "\r")
        .replace(r"\n", "\n")
        .replace(r"\\", "\\")
    )


def _parse_irc_tags(tag_str: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not tag_str:
        return out
    for part in tag_str.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = _unescape_irc_tag(v)
        elif part:
            out[part] = ""
    return out


def _extract_7tv_url(em: Dict[str, Any]) -> str:
    data = em.get("data") or {}
    host = data.get("host") or {}
    base_u = str(host.get("url") or "").strip()
    if base_u.startswith("//"):
        base_u = "https:" + base_u
    if not base_u:
        eid = em.get("id")
        if eid:
            base_u = f"https://cdn.7tv.app/emote/{eid}"
        else:
            return ""
    files = host.get("files") or []
    avail = {str(f.get("name") or "") for f in files if isinstance(f, dict)}
    chosen = "1x.webp"
    for cand in ("1x.webp", "1x.gif", "1x.png", "2x.webp", "2x.gif", "2x.png"):
        if cand in avail:
            chosen = cand
            break
    return f"{base_u.rstrip('/')}/{chosen}"


class TwitchEmoteCatalog:
    """Catalogo thread-safe di emote (Twitch, 7TV, BTTV, FFZ) e badge globali + per canale."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._http = requests.Session()
        self._http.headers.update({"User-Agent": "SCENA/2.0"})

        self._globals_loaded = False
        self.global_emotes: Dict[str, Dict[str, str]] = {
            name: {
                "name": name,
                "url": f"https://static-cdn.jtvnw.net/emoticons/v2/{eid}/default/dark/1.0",
                "source": "Twitch",
            }
            for name, eid in DEFAULT_TWITCH_GLOBALS
        }
        self.global_badges: Dict[Tuple[str, str], Dict[str, str]] = {}
        self._channel_cache: Dict[str, Dict[str, Any]] = {}

    def ensure_globals_async(self) -> None:
        with self._lock:
            if self._globals_loaded:
                return
            self._globals_loaded = True
        threading.Thread(target=self._load_globals, daemon=True).start()

    def _load_globals(self) -> None:
        # 1) Twitch Global Badges via GQL
        try:
            q = {
                "query": """
                query GlobalBadges {
                  badges { setID version image1x: imageURL(size: NORMAL) title }
                }
                """
            }
            r = self._http.post(
                TWITCH_GQL_URL, json=q, headers={"Client-ID": TWITCH_GQL_CLIENT_ID}, timeout=8
            )
            if r.status_code == 200:
                badges = ((r.json().get("data") or {}).get("badges")) or []
                gb = {}
                for b in badges:
                    sid, ver, url = str(b.get("setID") or ""), str(b.get("version") or ""), str(b.get("image1x") or "")
                    if sid and ver and url:
                        gb[(sid, ver)] = {"url": url, "title": str(b.get("title") or sid)}
                if gb:
                    with self._lock:
                        self.global_badges.update(gb)
        except Exception:
            pass

        # 2) 7TV Global
        try:
            r = self._http.get("https://7tv.io/v3/emote-sets/global", timeout=6)
            if r.status_code == 200:
                items = {}
                for em in (r.json().get("emotes") or []):
                    name = str(em.get("name") or "")
                    url = _extract_7tv_url(em)
                    if name and url:
                        items[name] = {"name": name, "url": url, "source": "7TV"}
                if items:
                    with self._lock:
                        self.global_emotes.update(items)
        except Exception:
            pass

        # 3) BTTV Global
        try:
            r = self._http.get("https://api.betterttv.net/3/cached/emotes/global", timeout=6)
            if r.status_code == 200:
                items = {}
                for em in (r.json() or []):
                    code, eid = str(em.get("code") or ""), str(em.get("id") or "")
                    if code and eid:
                        items[code] = {
                            "name": code,
                            "url": f"https://cdn.betterttv.net/emote/{eid}/1x",
                            "source": "BTTV",
                        }
                if items:
                    with self._lock:
                        self.global_emotes.update(items)
        except Exception:
            pass

        # 4) FFZ Global
        try:
            r = self._http.get("https://api.frankerfacez.com/v1/set/global", timeout=6)
            if r.status_code == 200:
                sets = r.json().get("sets") or {}
                items = {}
                for sdata in sets.values():
                    for em in (sdata.get("emoticons") or []):
                        name = str(em.get("name") or "")
                        urls = em.get("urls") or {}
                        u = str(urls.get("1") or urls.get("2") or urls.get("4") or "")
                        if name and u:
                            if u.startswith("//"):
                                u = "https:" + u
                            items[name] = {"name": name, "url": u, "source": "FFZ"}
                if items:
                    with self._lock:
                        self.global_emotes.update(items)
        except Exception:
            pass

    def load_channel(self, channel_login: str, force: bool = False) -> Dict[str, Any]:
        self.ensure_globals_async()
        login = str(channel_login or "").strip().lower()
        if not login:
            return {"channel_id": "", "emotes": {}, "badges": {}}

        now = time.time()
        with self._lock:
            cached = self._channel_cache.get(login)
            if cached and not force and (now - cached.get("ts", 0)) < 600:
                return cached

        ch_id = ""
        ch_badges: Dict[Tuple[str, str], Dict[str, str]] = {}
        ch_emotes: Dict[str, Dict[str, str]] = {}

        # 1) Twitch GQL: channel_id + channel badges + subscriber emotes
        try:
            q = {
                "query": """
                query ChannelAssets($login: String!) {
                  user(login: $login) {
                    id
                    broadcastBadges { setID version image1x: imageURL(size: NORMAL) title }
                    subscriptionProducts {
                      emotes { id token }
                    }
                  }
                }
                """,
                "variables": {"login": login},
            }
            r = self._http.post(
                TWITCH_GQL_URL, json=q, headers={"Client-ID": TWITCH_GQL_CLIENT_ID}, timeout=8
            )
            if r.status_code == 200:
                u = ((r.json().get("data") or {}).get("user")) or {}
                ch_id = str(u.get("id") or "")
                for b in (u.get("broadcastBadges") or []):
                    sid, ver, url = str(b.get("setID") or ""), str(b.get("version") or ""), str(b.get("image1x") or "")
                    if sid and ver and url:
                        ch_badges[(sid, ver)] = {"url": url, "title": str(b.get("title") or sid)}
                for prod in (u.get("subscriptionProducts") or []):
                    for em in ((prod or {}).get("emotes") or []):
                        tok, eid = str(em.get("token") or ""), str(em.get("id") or "")
                        if tok and eid:
                            ch_emotes[tok] = {
                                "name": tok,
                                "url": f"https://static-cdn.jtvnw.net/emoticons/v2/{eid}/default/dark/1.0",
                                "source": "Twitch",
                            }
        except Exception:
            pass

        if ch_id:
            # 2) 7TV Channel Emotes
            try:
                r = self._http.get(f"https://7tv.io/v3/users/twitch/{ch_id}", timeout=6)
                if r.status_code == 200:
                    eset = r.json().get("emote_set") or {}
                    for em in (eset.get("emotes") or []):
                        name = str(em.get("name") or "")
                        url = _extract_7tv_url(em)
                        if name and url:
                            ch_emotes[name] = {"name": name, "url": url, "source": "7TV"}
            except Exception:
                pass

            # 3) BTTV Channel + Shared
            try:
                r = self._http.get(f"https://api.betterttv.net/3/cached/users/twitch/{ch_id}", timeout=6)
                if r.status_code == 200:
                    j = r.json() or {}
                    for em in (j.get("channelEmotes") or []) + (j.get("sharedEmotes") or []):
                        code, eid = str(em.get("code") or ""), str(em.get("id") or "")
                        if code and eid:
                            ch_emotes[code] = {
                                "name": code,
                                "url": f"https://cdn.betterttv.net/emote/{eid}/1x",
                                "source": "BTTV",
                            }
            except Exception:
                pass

            # 4) FFZ Channel
            try:
                r = self._http.get(f"https://api.frankerfacez.com/v1/room/id/{ch_id}", timeout=6)
                if r.status_code == 200:
                    sets = r.json().get("sets") or {}
                    for sdata in sets.values():
                        for em in (sdata.get("emoticons") or []):
                            name = str(em.get("name") or "")
                            urls = em.get("urls") or {}
                            u = str(urls.get("1") or urls.get("2") or urls.get("4") or "")
                            if name and u:
                                if u.startswith("//"):
                                    u = "https:" + u
                                ch_emotes[name] = {"name": name, "url": u, "source": "FFZ"}
            except Exception:
                pass

        entry = {"channel_id": ch_id, "emotes": ch_emotes, "badges": ch_badges, "ts": now}
        with self._lock:
            if len(self._channel_cache) > 25:
                oldest = min(self._channel_cache.items(), key=lambda kv: kv[1].get("ts", 0))[0]
                self._channel_cache.pop(oldest, None)
            self._channel_cache[login] = entry
        return entry

    def get_badge_info(self, channel_login: str, set_id: str, version: str) -> Optional[Dict[str, str]]:
        login = str(channel_login or "").strip().lower()
        key = (str(set_id), str(version))
        fallback = (str(set_id), "1")
        with self._lock:
            ch = self._channel_cache.get(login)
            if ch:
                res = ch["badges"].get(key) or ch["badges"].get(fallback)
                if res:
                    return res
            return self.global_badges.get(key) or self.global_badges.get(fallback)

    def get_emote_map(self, channel_login: str, include_third_party: bool = True) -> Dict[str, Dict[str, str]]:
        login = str(channel_login or "").strip().lower()
        with self._lock:
            out = dict(self.global_emotes)
            ch = self._channel_cache.get(login)
            if ch:
                out.update(ch["emotes"])
        if not include_third_party:
            return {k: v for k, v in out.items() if v.get("source") == "Twitch"}
        return out

    def get_picker_payload(self, channel_login: str) -> Dict[str, Any]:
        ch = self.load_channel(channel_login)
        with self._lock:
            globs = list(self.global_emotes.values())
        ch_list = list((ch.get("emotes") or {}).values())
        ch_list.sort(key=lambda x: (x.get("source", ""), x.get("name", "").lower()))
        globs.sort(key=lambda x: (0 if x.get("source") == "Twitch" else 1, x.get("name", "").lower()))
        return {
            "ok": True,
            "channel": str(channel_login or "").strip().lower(),
            "channel_emotes": ch_list[:220],
            "global_emotes": globs[:180],
            "emojis": UNICODE_EMOJIS,
        }


class _ChannelIRCSession:
    """Singola connessione IRC resiliente (WSS :443 / TLS :6697) verso un canale Twitch."""

    def __init__(self, channel: str, catalog: TwitchEmoteCatalog) -> None:
        self.channel = channel.strip().lower()
        self.catalog = catalog
        self._lock = threading.Lock()
        self._running = False
        self._connected = False
        self._authenticated = False
        self._username = ""
        self._adapter: Any = None
        self._raw_sock: Any = None
        self._thread: Optional[threading.Thread] = None
        self._messages: List[Dict[str, Any]] = []
        self._subscribers: List["queue.Queue[Dict[str, Any]]"] = []
        self.last_activity = time.time()

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._run, daemon=True, name=f"scena_irc_{self.channel}")
            self._thread.start()
        threading.Thread(target=self.catalog.load_channel, args=(self.channel,), daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._connected = False
            ad = self._adapter
            rs = self._raw_sock
            self._adapter = None
            self._raw_sock = None
        for s in (ad, rs):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass

    def add_subscriber(self) -> "queue.Queue[Dict[str, Any]]":
        q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=128)
        with self._lock:
            self._subscribers.append(q)
            self.last_activity = time.time()
        return q

    def remove_subscriber(self, q: "queue.Queue[Dict[str, Any]]") -> None:
        with self._lock:
            try:
                self._subscribers.remove(q)
            except ValueError:
                pass

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def get_history(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._messages)

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "channel": self.channel,
                "connected": self._connected,
                "authenticated": self._authenticated,
                "username": self._username,
            }

    def _broadcast(self, event_type: str, payload: Dict[str, Any]) -> None:
        frame = {"type": event_type, "data": payload}
        with self._lock:
            if event_type == "message":
                self._messages.append(payload)
                if len(self._messages) > 150:
                    self._messages = self._messages[-120:]
            dead: List[queue.Queue] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(frame)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                try:
                    self._subscribers.remove(q)
                except ValueError:
                    pass

    def _build_segments(self, text: str, irc_emotes_tag: str) -> List[Dict[str, Any]]:
        cfg = load_local_config()
        use_3p = bool(cfg.get("twitch_chat_enable_third_party_emotes", True))
        # 1) Posizioni emote native Twitch dal tag IRC `emotes=25:0-4,12-16/425618:6-8`
        native_spans: List[Tuple[int, int, str]] = []
        if irc_emotes_tag:
            for item in irc_emotes_tag.split("/"):
                if ":" not in item:
                    continue
                eid, spans = item.split(":", 1)
                for sp in spans.split(","):
                    if "-" not in sp:
                        continue
                    try:
                        s_i, e_i = sp.split("-", 1)
                        native_spans.append((int(s_i), int(e_i), eid))
                    except ValueError:
                        continue
        native_spans.sort(key=lambda x: x[0])

        emote_map = self.catalog.get_emote_map(self.channel, include_third_party=use_3p)
        segments: List[Dict[str, Any]] = []

        def _append_plain_with_3p(chunk: str) -> None:
            if not chunk:
                return
            for tok in re.split(r"(\s+)", chunk):
                if not tok:
                    continue
                if tok.isspace():
                    segments.append({"type": "text", "text": tok})
                else:
                    info = emote_map.get(tok)
                    if info:
                        segments.append({
                            "type": "emote",
                            "text": tok,
                            "url": info["url"],
                            "source": info.get("source", "7TV"),
                        })
                    else:
                        segments.append({"type": "text", "text": tok})

        cursor = 0
        for start_i, end_i, eid in native_spans:
            if start_i < cursor or end_i >= len(text):
                continue
            if start_i > cursor:
                _append_plain_with_3p(text[cursor:start_i])
            tok = text[start_i : end_i + 1]
            segments.append({
                "type": "emote",
                "text": tok,
                "url": f"https://static-cdn.jtvnw.net/emoticons/v2/{eid}/default/dark/1.0",
                "source": "Twitch",
            })
            cursor = end_i + 1
        if cursor < len(text):
            _append_plain_with_3p(text[cursor:])
        return segments

    def _parse_badges(self, badges_tag: str) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        if not badges_tag:
            return out
        for pair in badges_tag.split(","):
            if "/" not in pair:
                continue
            sid, ver = pair.split("/", 1)
            info = self.catalog.get_badge_info(self.channel, sid, ver)
            if info and info.get("url"):
                out.append({"id": sid, "version": ver, "url": info["url"], "title": info.get("title") or sid})
        return out

    def _handle_line(self, line: str) -> None:
        if line.startswith("PING"):
            ad = self._adapter
            if ad is not None:
                try:
                    ad.sendall(line.replace("PING", "PONG", 1).encode("utf-8") + b"\r\n")
                except Exception:
                    pass
            return

        tags: Dict[str, str] = {}
        rest = line
        if rest.startswith("@"):
            parts = rest.split(" ", 1)
            if len(parts) < 2:
                return
            tags = _parse_irc_tags(parts[0][1:])
            rest = parts[1]

        if " PRIVMSG #" in rest:
            prefix, after = rest.split(" PRIVMSG #", 1)
            if " :" not in after:
                return
            msg_ch, text = after.split(" :", 1)
            if msg_ch.strip().lower() != self.channel:
                return
            is_action = False
            if text.startswith("\x01ACTION ") and text.endswith("\x01"):
                text = text[8:-1]
                is_action = True
            login = prefix.lstrip(":").split("!", 1)[0].strip().lower()
            display = tags.get("display-name") or login or "Utente"
            color = tags.get("color") or ""
            msg = {
                "id": tags.get("id") or uuid.uuid4().hex[:12],
                "user": display,
                "login": login,
                "color": color,
                "text": text,
                "segments": self._build_segments(text, tags.get("emotes", "")),
                "badges": self._parse_badges(tags.get("badges", "")),
                "is_action": is_action,
                "is_first_msg": tags.get("first-msg") == "1",
                "is_mod": tags.get("mod") == "1",
                "is_sub": tags.get("subscriber") == "1",
                "reply_to_user": tags.get("reply-parent-display-name") or "",
                "reply_to_text": tags.get("reply-parent-msg-body") or "",
                "ts": time.time(),
                "is_system": False,
            }
            self._broadcast("message", msg)
            return

        if " USERNOTICE #" in rest:
            sys_msg = tags.get("system-msg") or ""
            after = rest.split(" USERNOTICE #", 1)[1]
            user_txt = after.split(" :", 1)[1] if " :" in after else ""
            combined = f"{sys_msg}{(' — ' + user_txt) if user_txt else ''}".strip()
            if combined:
                self._broadcast("message", {
                    "id": tags.get("id") or uuid.uuid4().hex[:12],
                    "user": tags.get("display-name") or "Twitch",
                    "login": tags.get("login") or "system",
                    "color": "#9575cd",
                    "text": combined,
                    "segments": self._build_segments(combined, tags.get("emotes", "")),
                    "badges": self._parse_badges(tags.get("badges", "")),
                    "is_action": False,
                    "is_first_msg": False,
                    "is_mod": False,
                    "is_sub": True,
                    "ts": time.time(),
                    "is_system": True,
                })
            return

        if " NOTICE #" in rest:
            after = rest.split(" NOTICE #", 1)[1]
            notice_txt = after.split(" :", 1)[1] if " :" in after else ""
            if notice_txt:
                self._broadcast("message", {
                    "id": uuid.uuid4().hex[:12],
                    "user": "Twitch",
                    "login": "twitch",
                    "color": "#ff9800",
                    "text": notice_txt,
                    "segments": [{"type": "text", "text": notice_txt}],
                    "badges": [],
                    "is_action": False,
                    "is_first_msg": False,
                    "is_mod": False,
                    "is_sub": False,
                    "ts": time.time(),
                    "is_system": True,
                })

    def send_message(self, text: str) -> Dict[str, Any]:
        clean = re.sub(r"[\r\n]+", " ", str(text or "")).strip()[:500]
        if not clean:
            raise ValueError("Messaggio vuoto.")

        cfg = load_local_config()
        tok = str(cfg.get("twitch_oauth_token") or "").strip()
        user = str(cfg.get("twitch_username") or "").strip().lower()
        display = str(cfg.get("twitch_display_name") or user or "Tu").strip()
        if not tok or not user:
            raise PermissionError("Effettua prima l'accesso con il tuo account Twitch per scrivere in chat.")

        with self._lock:
            ad = self._adapter
            is_auth = self._authenticated
        if not is_auth or ad is None:
            # Riconnetti con le credenziali autenticate
            self.stop()
            self.start()
            deadline = time.time() + 5.0
            while time.time() < deadline:
                with self._lock:
                    if self._connected and self._authenticated and self._adapter is not None:
                        ad = self._adapter
                        break
                time.sleep(0.15)
        if ad is None:
            raise RuntimeError("Connessione IRC chat Twitch non ancora pronta. Riprova tra un secondo.")

        ad.sendall(f"PRIVMSG #{self.channel} :{clean}\r\n".encode("utf-8"))
        # Echo immediato locale
        msg = {
            "id": uuid.uuid4().hex[:12],
            "user": display,
            "login": user,
            "color": "#9575cd",
            "text": clean,
            "segments": self._build_segments(clean, ""),
            "badges": [],
            "is_action": False,
            "is_first_msg": False,
            "is_mod": False,
            "is_sub": False,
            "ts": time.time(),
            "is_system": False,
            "is_self": True,
        }
        self._broadcast("message", msg)
        return msg

    def _run(self) -> None:
        from twixy_ui.irc_chat import _race_open_irc_socket, _ws_recv_frame, _ws_send_frame  # type: ignore

        failures = 0
        while self._running:
            raw_sock = None
            adapter = None
            try:
                raw_sock, adapter, is_wss = _race_open_irc_socket(timeout=8.0)
                if not self._running:
                    break
                raw_sock.settimeout(1.0)
                cfg = load_local_config()
                tok = str(cfg.get("twitch_oauth_token") or "").strip()
                user = str(cfg.get("twitch_username") or "").strip().lower()
                is_auth = bool(tok and user)
                nick = user if is_auth else f"justinfan{random.randint(10000, 99999)}"

                adapter.sendall(b"CAP REQ :twitch.tv/tags twitch.tv/commands twitch.tv/membership\r\n")
                if is_auth:
                    clean_tok = tok.replace("oauth:", "")
                    adapter.sendall(f"PASS oauth:{clean_tok}\r\n".encode("utf-8"))
                adapter.sendall(f"NICK {nick}\r\n".encode("utf-8"))
                adapter.sendall(f"JOIN #{self.channel}\r\n".encode("utf-8"))

                with self._lock:
                    self._raw_sock = raw_sock
                    self._adapter = adapter
                    self._connected = True
                    self._authenticated = is_auth
                    self._username = nick

                failures = 0
                self._broadcast("status", self.get_status())
                self._broadcast("message", {
                    "id": uuid.uuid4().hex[:12],
                    "user": "SCENA",
                    "login": "scena",
                    "color": "#4caf50",
                    "text": f"Connesso alla chat live di #{self.channel}" + (" (sola lettura — accedi con Twitch per scrivere)" if not is_auth else ""),
                    "segments": [{"type": "text", "text": f"Connesso alla chat live di #{self.channel}" + (" (sola lettura — accedi con Twitch per scrivere)" if not is_auth else "")}],
                    "badges": [],
                    "is_action": False,
                    "is_first_msg": False,
                    "is_mod": False,
                    "is_sub": False,
                    "ts": time.time(),
                    "is_system": True,
                })

                buf = ""
                while self._running:
                    try:
                        if is_wss:
                            op, payload = _ws_recv_frame(raw_sock)
                            if op == 0x8:
                                break
                            if op == 0x9:
                                _ws_send_frame(raw_sock, 0xA, payload)
                                continue
                            if op != 0x1:
                                continue
                            data = payload
                        else:
                            data = raw_sock.recv(4096)
                    except (socket.timeout, TimeoutError):
                        continue
                    if not data:
                        break
                    buf += data.decode("utf-8", errors="ignore")
                    while "\r\n" in buf:
                        line, buf = buf.split("\r\n", 1)
                        if line:
                            self._handle_line(line)
            except Exception:
                failures += 1
            finally:
                with self._lock:
                    self._connected = False
                    self._adapter = None
                    self._raw_sock = None
                for s in (adapter, raw_sock):
                    if s is not None:
                        try:
                            s.close()
                        except Exception:
                            pass
                if self._running:
                    self._broadcast("status", self.get_status())
                    time.sleep(min(6.0, 1.5 * max(1, failures)))


class TwitchChatManager:
    """Gestisce sessioni IRC per canale, emote picker e live extras (Hype Train, Sondaggi, Pronostici, Pin)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.catalog = TwitchEmoteCatalog()
        self.catalog.ensure_globals_async()
        self._sessions: Dict[str, _ChannelIRCSession] = {}
        self._http = requests.Session()
        self._http.headers.update({"User-Agent": "SCENA/2.0"})

    def get_or_start_session(self, channel: str) -> _ChannelIRCSession:
        ch = str(channel or "").strip().lower()
        if not ch:
            raise ValueError("Canale Twitch mancante.")
        with self._lock:
            # Limita a max 3 sessioni IRC contemporanee per leggerezza
            if ch not in self._sessions and len(self._sessions) >= 3:
                idle = [k for k, v in self._sessions.items() if v.subscriber_count() == 0]
                target_rm = idle[0] if idle else min(self._sessions.items(), key=lambda kv: kv[1].last_activity)[0]
                old = self._sessions.pop(target_rm)
                old.stop()
            sess = self._sessions.get(ch)
            if sess is None:
                sess = _ChannelIRCSession(ch, self.catalog)
                self._sessions[ch] = sess
                sess.start()
            return sess

    def reconnect_all_for_auth_change(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        for s in sessions:
            s.stop()
            s.start()

    def send_message(self, channel: str, text: str) -> Dict[str, Any]:
        sess = self.get_or_start_session(channel)
        msg = sess.send_message(text)
        return {"ok": True, "message": msg}

    def get_emotes(self, channel: str) -> Dict[str, Any]:
        return self.catalog.get_picker_payload(channel)

    def get_live_extras(self, channel: str) -> Dict[str, Any]:
        """Recupera Hype Train / Treno del Tesoro / Golden Kappa, Messaggi Fissati, Sondaggi e Pronostici."""
        login = str(channel or "").strip().lower()
        if not login:
            return {"ok": True, "channel": "", "hype_train": None, "pinned_messages": [], "active_poll": None, "active_prediction": None}

        headers = {"Client-ID": TWITCH_GQL_CLIENT_ID, "Content-Type": "application/json"}
        now_t = time.time()

        hype_out: Optional[Dict[str, Any]] = None
        pins_out: List[Dict[str, Any]] = []
        poll_out: Optional[Dict[str, Any]] = None
        pred_out: Optional[Dict[str, Any]] = None

        # 1) Hype Train + Messaggi Fissati
        try:
            r1 = self._http.post(
                TWITCH_GQL_URL,
                json={"query": _HYPE_AND_PINS_GQL, "variables": {"login": login}},
                headers=headers,
                timeout=8,
            )
            if r1.status_code == 200:
                ch = ((r1.json().get("data") or {}).get("channel")) or {}
                ex = (ch.get("hypeTrain") or {}).get("execution")
                if isinstance(ex, dict) and ex.get("id"):
                    prog = ex.get("progress") or {}
                    rem_s = int(prog.get("remainingSeconds") or 0)
                    exp_ts = _parse_iso_ts(ex.get("expiresAt"))
                    if rem_s <= 0 and exp_ts > now_t:
                        rem_s = int(round(exp_ts - now_t))
                    if rem_s > 0:
                        lvl_obj = prog.get("level") or {}
                        lvl = max(1, int(lvl_obj.get("value") or 1))
                        goal = max(1, int(prog.get("goal") or lvl_obj.get("goal") or 1))
                        cur_prog = max(0, int(prog.get("progression") or 0))
                        pct = min(100, int(round((cur_prog / float(goal)) * 100)))
                        kind = "treasure" if ex.get("isTreasureTrain") else ("golden" if ex.get("isGoldenKappaTrain") else "normal")
                        conds = ex.get("conductors") or []
                        top_c = conds[0] if conds else None
                        cond_obj = None
                        if isinstance(top_c, dict) and isinstance(top_c.get("user"), dict):
                            u = top_c["user"]
                            cond_obj = {
                                "name": str(u.get("displayName") or u.get("login") or ""),
                                "avatar_url": str(u.get("profileImageURL") or ""),
                                "source": str(top_c.get("source") or ""),
                            }
                        rewards = [
                            f"https://static-cdn.jtvnw.net/emoticons/v2/{rw['id']}/default/dark/1.0"
                            for rw in (lvl_obj.get("rewards") or [])
                            if isinstance(rw, dict) and rw.get("id") and str(rw.get("type") or "").upper() == "EMOTE"
                        ][:4]
                        ath = ((ex.get("allTimeHigh") or {}).get("level") or {}).get("value") or 0
                        hype_out = {
                            "id": str(ex["id"]),
                            "kind": kind,
                            "level": lvl,
                            "progression": cur_prog,
                            "goal": goal,
                            "total": int(prog.get("total") or 0),
                            "pct": pct,
                            "remaining_seconds": rem_s,
                            "expires_at": ex.get("expiresAt"),
                            "all_time_high_level": int(ath),
                            "conductor": cond_obj,
                            "reward_emote_urls": rewards,
                        }

                for ed in ((ch.get("pinnedChatMessages") or {}).get("edges")) or []:
                    nd = (ed or {}).get("node")
                    if not isinstance(nd, dict) or not nd.get("id"):
                        continue
                    ends_ts = _parse_iso_ts(nd.get("endsAt"))
                    if ends_ts > 0 and ends_ts <= now_t:
                        continue
                    pm = nd.get("pinnedMessage") or {}
                    content = pm.get("content") or {}
                    frags_raw = content.get("fragments") or []
                    text = str(content.get("text") or "").strip() or "".join(str((f or {}).get("text") or "") for f in frags_raw).strip()
                    if not text:
                        continue
                    sender = pm.get("sender") or {}
                    pby = nd.get("pinnedBy") or {}
                    frags = []
                    for fr in frags_raw:
                        if not isinstance(fr, dict):
                            continue
                        fc = fr.get("content") or {}
                        em_id = str(fc.get("id") or "") if isinstance(fc, dict) and fc.get("__typename") == "Emote" else ""
                        frags.append({
                            "text": str(fr.get("text") or ""),
                            "emote_url": f"https://static-cdn.jtvnw.net/emoticons/v2/{em_id}/default/dark/1.0" if em_id else "",
                        })
                    pins_out.append({
                        "id": str(nd["id"]),
                        "type": str(nd.get("type") or "MOD"),
                        "sender_name": str(sender.get("displayName") or sender.get("login") or "Utente"),
                        "sender_color": str(sender.get("chatColor") or ""),
                        "pinned_by": str(pby.get("displayName") or pby.get("login") or ""),
                        "text": text,
                        "fragments": frags,
                    })
        except Exception:
            pass

        # 2) Sondaggi + Pronostici (Bet)
        try:
            r2 = self._http.post(
                TWITCH_GQL_URL,
                json={"query": _POLLS_AND_PREDS_GQL, "variables": {"login": login}},
                headers=headers,
                timeout=8,
            )
            if r2.status_code == 200:
                ch2 = (((r2.json().get("data") or {}).get("user") or {}).get("channel")) or {}
                cand_poll = ch2.get("activePoll")
                if not isinstance(cand_poll, dict) or not cand_poll.get("id"):
                    p_edges = ((ch2.get("polls") or {}).get("edges")) or []
                    if p_edges and isinstance(p_edges[0], dict):
                        cand_poll = p_edges[0].get("node")
                if isinstance(cand_poll, dict) and cand_poll.get("id"):
                    st_p = str(cand_poll.get("status") or "")
                    end_ts = _parse_iso_ts(cand_poll.get("endedAt"))
                    if st_p == "ACTIVE" or (st_p == "COMPLETED" and (end_ts <= 0 or (now_t - end_ts) <= 60.0)):
                        total_v = int(cand_poll.get("totalVoters") or 0)
                        choices = []
                        for c in (cand_poll.get("choices") or []):
                            if not isinstance(c, dict):
                                continue
                            cv = int(c.get("totalVoters") or 0)
                            choices.append({
                                "id": str(c.get("id") or ""),
                                "title": str(c.get("title") or ""),
                                "votes": cv,
                                "pct": int(round((cv / float(total_v)) * 100)) if total_v > 0 else 0,
                            })
                        poll_out = {
                            "id": str(cand_poll["id"]),
                            "title": str(cand_poll.get("title") or ""),
                            "status": st_p,
                            "total_voters": total_v,
                            "remaining_seconds": max(0, int((cand_poll.get("remainingDurationMilliseconds") or 0) // 1000)),
                            "choices": choices,
                        }

                cand_pred = None
                act_preds = ch2.get("activePredictionEvents") or []
                if isinstance(act_preds, list) and act_preds and isinstance(act_preds[0], dict):
                    cand_pred = act_preds[0]
                else:
                    r_edges = ((ch2.get("resolvedPredictionEvents") or {}).get("edges")) or []
                    if r_edges and isinstance(r_edges[0], dict):
                        node = r_edges[0].get("node") or {}
                        end_ts = _parse_iso_ts(node.get("endedAt"))
                        if node.get("id") and end_ts > 0 and (now_t - end_ts) <= 60.0:
                            cand_pred = node
                if isinstance(cand_pred, dict) and cand_pred.get("id"):
                    raw_outcomes = [o for o in (cand_pred.get("outcomes") or []) if isinstance(o, dict)]
                    tot_pts = sum(int(o.get("totalPoints") or 0) for o in raw_outcomes)
                    outcomes = []
                    for o in raw_outcomes:
                        pts = int(o.get("totalPoints") or 0)
                        outcomes.append({
                            "id": str(o.get("id") or ""),
                            "title": str(o.get("title") or ""),
                            "color": str(o.get("color") or "BLUE"),
                            "users": int(o.get("totalUsers") or 0),
                            "points": pts,
                            "pct": int(round((pts / float(tot_pts)) * 100)) if tot_pts > 0 else 0,
                        })
                    pred_out = {
                        "id": str(cand_pred["id"]),
                        "title": str(cand_pred.get("title") or ""),
                        "status": str(cand_pred.get("status") or ""),
                        "winning_outcome_id": str(((cand_pred.get("winningOutcome") or {}).get("id")) or ""),
                        "total_points": tot_pts,
                        "outcomes": outcomes,
                    }
        except Exception:
            pass

        return {
            "ok": True,
            "channel": login,
            "hype_train": hype_out,
            "pinned_messages": pins_out,
            "active_poll": poll_out,
            "active_prediction": pred_out,
        }

    def shutdown(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.stop()
```

## FILE: backend/watch_history.py
```python
"""Gestore Cronologia Visualizzazioni SCENA (Twitch Live/VOD, Anime per episodio, Film & Serie TV per episodio, Sport).

Persistenza atomica locale in DATA_DIR/watch_history.json con controllo per singola app
tramite `history_enabled` in config.local.json.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import DATA_DIR, DEFAULT_HISTORY_ENABLED, load_local_config

HISTORY_PATH = DATA_DIR / "watch_history.json"
MAX_ITEMS_PER_SOURCE = 400


def _clean_str(val: Any, max_len: int = 240) -> str:
    return str(val or "").strip()[:max_len]


def _clean_opt_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        iv = int(val)
        return iv if iv >= 0 else None
    except (TypeError, ValueError):
        return None


def build_history_entry_id(data: Dict[str, Any]) -> str:
    source = _clean_str(data.get("source"), 32).lower()
    media_id = _clean_str(data.get("media_id"), 160)
    vod_id = _clean_str(data.get("vod_id"), 64)
    slug = _clean_str(data.get("slug"), 160)
    media_type = _clean_str(data.get("media_type"), 16).lower()
    season_num = _clean_opt_int(data.get("season_number"))
    ep_num = _clean_opt_int(data.get("episode_number"))
    ep_id = _clean_opt_int(data.get("episode_id"))

    if source == "twitch":
        if vod_id:
            return f"twitch:vod:{vod_id}"
        return f"twitch:live:{media_id.lower()}"

    if source == "anime":
        base = slug or media_id.split(":", 1)[0]
        if ep_num is not None:
            return f"anime:{base}:ep:{ep_num}"
        return f"anime:{media_id}"

    if source == "movies_tv":
        if media_type == "tv" or ep_id is not None or ep_num is not None:
            s_part = season_num if season_num is not None else 1
            if ep_num is not None:
                return f"movies_tv:tv:{media_id}:s{s_part}:e{ep_num}"
            if ep_id is not None:
                return f"movies_tv:tv:{media_id}:ep{ep_id}"
        return f"movies_tv:movie:{media_id}"

    return f"{source}:{media_id}"


class WatchHistoryManager:
    """Archivio cronologia per-app persistente su disco, con toggle per singola app."""

    def __init__(self, history_path: Optional[Path] = None) -> None:
        self._path = history_path or HISTORY_PATH
        self._lock = threading.RLock()
        self._items: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for it in raw.get("items") or []:
                    if isinstance(it, dict) and it.get("id") and it.get("source"):
                        self._items[str(it["id"])] = it
        except Exception:
            pass

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"items": list(self._items.values())}
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        for attempt in range(4):
            try:
                os.replace(tmp, self._path)
                return
            except PermissionError:
                if attempt == 3:
                    self._path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                    tmp.unlink(missing_ok=True)
                    return
                time.sleep(0.05)

    @staticmethod
    def get_enabled_map() -> Dict[str, bool]:
        cfg = load_local_config()
        raw = cfg.get("history_enabled")
        merged = dict(DEFAULT_HISTORY_ENABLED)
        if isinstance(raw, dict):
            for k, v in raw.items():
                merged[str(k).strip().lower()] = bool(v)
        return merged

    def is_enabled(self, source: str) -> bool:
        src = str(source or "").strip().lower()
        return bool(self.get_enabled_map().get(src, True))

    def _counts_locked(self) -> Dict[str, int]:
        counts: Dict[str, int] = {k: 0 for k in DEFAULT_HISTORY_ENABLED}
        for it in self._items.values():
            src = str(it.get("source") or "").strip().lower()
            if src:
                counts[src] = counts.get(src, 0) + 1
        counts["total"] = len(self._items)
        return counts

    def _sizes_bytes_locked(self) -> Dict[str, int]:
        grouped: Dict[str, List[Dict[str, Any]]] = {k: [] for k in DEFAULT_HISTORY_ENABLED}
        for it in self._items.values():
            src = str(it.get("source") or "").strip().lower()
            if src:
                grouped.setdefault(src, []).append(it)
        sizes: Dict[str, int] = {}
        total_b = 0
        for src, lst in grouped.items():
            b = len(json.dumps(lst, ensure_ascii=False).encode("utf-8")) if lst else 0
            sizes[src] = b
            total_b += b
        sizes["total"] = total_b
        return sizes

    def list_items(self, source: str = "", limit: int = 250) -> Dict[str, Any]:
        src_filter = str(source or "").strip().lower()
        cap = max(1, min(1000, int(limit or 250)))
        with self._lock:
            vals = list(self._items.values())
            if src_filter:
                vals = [x for x in vals if str(x.get("source") or "").lower() == src_filter]
            vals.sort(key=lambda x: -int(x.get("watched_at") or 0))
            return {
                "ok": True,
                "items": [dict(x) for x in vals[:cap]],
                "counts": self._counts_locked(),
                "sizes_bytes": self._sizes_bytes_locked(),
                "history_enabled": self.get_enabled_map(),
            }

    def record(self, data: Dict[str, Any]) -> Dict[str, Any]:
        source = _clean_str(data.get("source"), 32).lower()
        media_id = _clean_str(data.get("media_id"), 160)
        if not source or not media_id:
            raise ValueError("Campi source e media_id obbligatori per la cronologia.")

        if not self.is_enabled(source):
            return {"ok": True, "recorded": False, "disabled": True}

        entry_id = _clean_str(data.get("id"), 200) or build_history_entry_id(data)
        now = int(time.time())
        vod_id = _clean_str(data.get("vod_id"), 64)
        media_type = _clean_str(data.get("media_type"), 16).lower()
        season_num = _clean_opt_int(data.get("season_number"))
        ep_id = _clean_opt_int(data.get("episode_id"))
        ep_num = _clean_opt_int(data.get("episode_number"))

        kind = _clean_str(data.get("kind"), 24).lower()
        if not kind:
            if source == "twitch":
                kind = "vod" if vod_id else "live"
            elif source == "anime":
                kind = "episode"
            elif source == "movies_tv":
                kind = "episode" if (media_type == "tv" or ep_id is not None or ep_num is not None) else "movie"
            else:
                kind = "video"

        with self._lock:
            prev = self._items.get(entry_id) or {}
            prog_in = _clean_opt_int(data.get("progress_sec"))
            dur_in = _clean_opt_int(data.get("duration_sec"))
            prev_prog = int(prev.get("progress_sec") or 0)
            prev_dur = int(prev.get("duration_sec") or 0)
            # Non azzerare progress_sec con 0 al primo mount se esiste già un progresso precedente
            if prog_in is None:
                progress_sec = prev_prog
            elif prog_in == 0 and prev_prog > 0 and not data.get("force_progress"):
                progress_sec = prev_prog
            else:
                progress_sec = prog_in
            duration_sec = dur_in if (dur_in is not None and dur_in > 0) else prev_dur

            extra_prev = prev.get("extra") if isinstance(prev.get("extra"), dict) else {}
            extra_in = data.get("extra") if isinstance(data.get("extra"), dict) else {}
            merged_extra = {**extra_prev, **extra_in}

            entry: Dict[str, Any] = {
                "id": entry_id,
                "source": source,
                "kind": kind,
                "media_id": media_id,
                "title": _clean_str(data.get("title"), 220) or str(prev.get("title") or media_id),
                "subtitle": _clean_str(data.get("subtitle"), 220) or str(prev.get("subtitle") or ""),
                "cover_url": _clean_str(data.get("cover_url"), 600) or str(prev.get("cover_url") or ""),
                "slug": _clean_str(data.get("slug"), 160) or str(prev.get("slug") or ""),
                "media_type": media_type or str(prev.get("media_type") or ""),
                "season_number": season_num if season_num is not None else prev.get("season_number"),
                "episode_id": ep_id if ep_id is not None else prev.get("episode_id"),
                "episode_number": ep_num if ep_num is not None else prev.get("episode_number"),
                "lang": _clean_str(data.get("lang"), 24) or str(prev.get("lang") or ""),
                "vod_id": vod_id or str(prev.get("vod_id") or ""),
                "channel": _clean_str(data.get("channel"), 80) or str(prev.get("channel") or (media_id if source == "twitch" else "")),
                "progress_sec": progress_sec,
                "duration_sec": duration_sec,
                "watched_at": now,
                "extra": merged_extra,
            }
            self._items[entry_id] = entry

            # Mantieni al massimo MAX_ITEMS_PER_SOURCE elementi per singola sorgente
            same_src = [
                (k, int(v.get("watched_at") or 0))
                for k, v in self._items.items()
                if str(v.get("source") or "").lower() == source
            ]
            if len(same_src) > MAX_ITEMS_PER_SOURCE:
                same_src.sort(key=lambda kv: kv[1], reverse=True)
                for old_k, _ in same_src[MAX_ITEMS_PER_SOURCE:]:
                    self._items.pop(old_k, None)

            self._save()
            return {"ok": True, "recorded": True, "item": dict(entry)}

    def remove(self, entry_id: str) -> Dict[str, Any]:
        eid = str(entry_id or "").strip()
        with self._lock:
            removed = self._items.pop(eid, None) is not None
            if removed:
                self._save()
            return {
                "ok": True,
                "removed": removed,
                "counts": self._counts_locked(),
            }

    def clear(self, source: str = "") -> Dict[str, Any]:
        src = str(source or "").strip().lower()
        with self._lock:
            if not src:
                cleared = len(self._items)
                self._items.clear()
            else:
                to_del = [k for k, v in self._items.items() if str(v.get("source") or "").lower() == src]
                cleared = len(to_del)
                for k in to_del:
                    self._items.pop(k, None)
            if cleared > 0:
                self._save()
            return {
                "ok": True,
                "cleared": cleared,
                "source": src or "all",
                "counts": self._counts_locked(),
            }
```

## FILE: backend/watch_party.py
```python
"""SCENA Global WatchParty Engine (MQTT TLS/WSS/TCP multi-broker + topic casuali HKDF-SHA256 + Ed25519).

Riutilizza le primitive crittografiche e il framing MQTT di `vendor/twixy/twixy_ui/watch_party.py`
estendendolo a tutte e 5 le sorgenti SCENA (`youtube`, `twitch`, `sport`, `anime`, `movies_tv`).
"""

from __future__ import annotations

import collections
import hashlib
import hmac
import json
import os
import queue
import re
import socket
import ssl
import statistics
import struct
import threading
import time
import urllib.parse
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .config import WATCHPARTY_PROTOCOL, load_local_config

# Primitive crittografiche (HKDF, Encrypt-then-MAC, Ed25519) e framing MQTT/WSS core (zero dipendenze UI)
from . import wp_proto as _tw_wp
from .wp_proto import _connect_tcp_prefer_ipv4

SCENA_HKDF_SALT = b"scena-watch-party-hkdf-salt-v1"
ALLOWED_SOURCES = frozenset(("youtube", "twitch", "sport", "anime", "movies_tv"))
_RE_SOURCE_ID = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_RE_MODULE_VERSION = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")


def is_valid_wp_source(source: Any) -> bool:
    s = str(source or "").strip().lower()
    return bool(_RE_SOURCE_ID.match(s))


def _sanitize_module_version(val: Any) -> str:
    s = str(val or "").strip()
    return s if _RE_MODULE_VERSION.match(s) else ""


def _sanitize_wp_protocol(val: Any, default: int = WATCHPARTY_PROTOCOL) -> int:
    if val is None or isinstance(val, bool):
        return int(default)
    try:
        iv = int(val)
    except (TypeError, ValueError):
        return int(default)
    return iv if 1 <= iv <= 999 else int(default)
ALLOWED_WP_TYPES = frozenset((
    "join",
    "hello",
    "leave",
    "req_sync",
    "media",
    "sync",
    "play",
    "pause",
    "seek",
    "chat",
    "ping",
    "pong",
))
LEADER_SIGNED_TYPES = frozenset(("media", "sync", "play", "pause", "seek"))
HANDSHAKE_TYPES = frozenset(("join", "hello", "req_sync", "ping", "pong"))
_MAX_CHAT_PER_SEC = 4
_MAX_PKTS_PER_SEC = 10
_MAX_ROOM_PKTS_PER_SEC = 50
_HANDSHAKE_GRACE_SEC = 3.0
_PEER_TIMEOUT_SEC = 45.0
_TS_WINDOW_SEC = 300.0
_MAX_POS_MS = 360_000_000
_EXTRA_STR_LIMITS: Dict[str, int] = {"slug": 120, "lang": 24, "vodId": 40, "coverUrl": 512}
_EXTRA_INT_KEYS = frozenset(("seasonNumber", "episodeId", "episodeNumber", "sportType", "sportStreamIndex"))


def _sanitize_text(val: Any, max_len: int, single_line: bool = True) -> str:
    clean = _tw_wp._sanitize_plain_text(val, max_len)
    return clean.replace("\n", " ").strip()[:max_len] if single_line else clean


def _sanitize_extra(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    for k, max_len in _EXTRA_STR_LIMITS.items():
        if k in raw and raw[k] is not None:
            v = _sanitize_text(raw[k], max_len, single_line=True)
            if k == "coverUrl" and not v.startswith("https://"):
                continue
            if v:
                out[k] = v
    for k in _EXTRA_INT_KEYS:
        if k in raw and raw[k] is not None and not isinstance(raw[k], bool):
            try:
                iv = int(raw[k])
                if iv >= 0:
                    out[k] = iv
            except (TypeError, ValueError):
                pass
    return out


def _allow_rate(buckets: Dict[str, collections.deque], key: str, limit: int, window: float = 1.0) -> bool:
    now = time.monotonic()
    dq = buckets.get(key)
    if dq is None:
        dq = collections.deque()
        buckets[key] = dq
    while dq and (now - dq[0]) >= window:
        dq.popleft()
    if len(dq) >= limit:
        return False
    dq.append(now)
    return True

# Broker pubblici di default (solo TLS 8883 o WSS, nessun TCP 1883 in chiaro)
DEFAULT_BROKERS: Tuple[Dict[str, Any], ...] = (
    {
        "name": "emqx",
        "host": "broker.emqx.io",
        "endpoints": (("tls", 8883, ""), ("wss", 8084, "/mqtt")),
    },
    {
        "name": "hivemq",
        "host": "broker.hivemq.com",
        "endpoints": (("tls", 8883, ""), ("wss", 8884, "/mqtt")),
    },
    {
        "name": "mosquitto",
        "host": "test.mosquitto.org",
        "endpoints": (("tls", 8883, ""), ("wss", 8081, "/mqtt")),
    },
)


def _mqtt_build_connect_auth(
    client_id: str,
    keepalive: int = 20,
    username: str = "",
    password: str = "",
    will_topic: str = "",
    will_payload: bytes = b"",
) -> bytes:
    flags = 0x02  # CleanSession
    payload = _tw_wp._mqtt_encode_str(client_id)
    if will_topic:
        flags |= 0x04  # Will Flag (QoS 0)
        wp = bytes(will_payload or b"")
        payload += _tw_wp._mqtt_encode_str(will_topic) + struct.pack("!H", len(wp)) + wp
    if username:
        flags |= 0x80
        payload += _tw_wp._mqtt_encode_str(username)
        if password:
            flags |= 0x40
            payload += _tw_wp._mqtt_encode_str(password)
    var_hdr = _tw_wp._mqtt_encode_str("MQTT") + bytes([0x04, flags]) + struct.pack("!H", int(keepalive))
    body = var_hdr + payload
    return bytes([0x10]) + _tw_wp._mqtt_encode_varlen(len(body)) + body


def parse_custom_broker(raw: Any) -> Optional[Dict[str, Any]]:
    """Converte watch_party_custom_broker (dict o URI mqtts:// / wss:// / host:port) in profilo TLS/WSS."""
    if not raw:
        return None
    host = ""
    port = 8883
    mode = "tls"
    path = ""
    username = ""
    password = ""
    if isinstance(raw, dict):
        host = str(raw.get("host") or "").strip()
        if not host:
            return None
        mode = str(raw.get("mode") or "tls").strip().lower()
        if mode not in ("tls", "wss"):
            raise ValueError("watch_party_custom_broker supporta solo mode 'tls' o 'wss'.")
        port = int(raw.get("port") or (8084 if mode == "wss" else 8883))
        path = str(raw.get("path") or ("/mqtt" if mode == "wss" else "")).strip()
        username = str(raw.get("username") or "").strip()
        password = str(raw.get("password") or "")
    else:
        s = str(raw).strip()
        if not s:
            return None
        if "://" not in s:
            s = f"mqtts://{s}"
        parsed = urllib.parse.urlsplit(s)
        scheme = (parsed.scheme or "mqtts").lower()
        if scheme in ("mqtts", "tls", "ssl"):
            mode = "tls"
            default_port = 8883
        elif scheme == "wss":
            mode = "wss"
            default_port = 8084
        else:
            raise ValueError("watch_party_custom_broker deve usare schema mqtts://, tls:// o wss:// (no TCP in chiaro).")
        host = (parsed.hostname or "").strip()
        if not host:
            return None
        port = int(parsed.port or default_port)
        path = parsed.path or ("/mqtt" if mode == "wss" else "")
        username = urllib.parse.unquote(parsed.username or "")
        password = urllib.parse.unquote(parsed.password or "")
    return {
        "name": "custom",
        "host": host,
        "endpoints": ((mode, port, path),),
        "username": username,
        "password": password,
    }


def generate_random_room_code() -> str:
    """Genera un segreto casuale da 128 bit (26 caratteri Base32 -> topic MQTT casuale imprevedibile)."""
    raw = os.urandom(16)
    b32 = _tw_wp._encode_b32_custom(raw)[:24]
    groups = [b32[i : i + 4] for i in range(0, len(b32), 4)]
    return "SCN-" + "-".join(groups)


def derive_scena_room_crypto(raw_code: str) -> Tuple[str, str, bytes, bytes]:
    """Deriva un topic MQTT casuale + chiavi enc/mac separate con HKDF-SHA256."""
    code_part, _, _ = _split_scena_invite(raw_code)
    raw_up = code_part.upper().strip()
    clean = "".join(ch for ch in raw_up if ch.isalnum())
    if clean.startswith("SCN") and len(clean) >= 19:
        clean = clean[3:]
    if len(clean) < 16 or any(ch not in _tw_wp._B32_VAL for ch in clean):
        raise ValueError("Codice WatchParty non valido (minimo 16 caratteri Base32 / 80 bit).")
    ikm = _tw_wp._decode_b32_custom(clean)
    prk = _tw_wp.hkdf_extract(SCENA_HKDF_SALT, ikm)
    topic_rand = _tw_wp.hkdf_expand(prk, b"scena-wp/topic", 16).hex()
    enc_key = _tw_wp.hkdf_expand(prk, b"scena-wp/enc", 32)
    mac_key = _tw_wp.hkdf_expand(prk, b"scena-wp/mac", 32)
    topic = f"scena/wp_v1/{topic_rand}"
    return clean, topic, enc_key, mac_key


_RE_INVITE_WHITELIST = re.compile(
    r"^SCN-[2-9A-HJ-NP-Z-]{16,40}\.[2-9A-HJ-NP-Z]{48,60}"
    r"(?:@(?:[a-z0-9_-]{2,24}|custom:[a-z0-9.-]{1,120}(?::[1-9]\d{0,4})?))?$"
)


def validate_scena_invite_token(raw_invite: str) -> Optional[str]:
    """Valida con whitelist rigorosa un invito (codice, scena://wp/... o link https://...#...)."""
    s = str(raw_invite or "").strip()
    if not s or len(s) > 420:
        return None
    if s.lower().startswith("https://"):
        if "#" not in s:
            return None
        s = s.split("#", 1)[1].strip()
    if s.lower().startswith("scena://wp/"):
        s = s[len("scena://wp/") :].strip("/")
    if "?" in s:
        s = s.split("?", 1)[0].strip()
    if not s or len(s) > 240 or not _RE_INVITE_WHITELIST.match(s):
        return None
    before_at, _, broker_hint = s.partition("@")
    code_part = before_at.split(".", 1)[0]
    clean_code = code_part[4:].replace("-", "")
    if not (16 <= len(clean_code) <= 32):
        return None
    if broker_hint.startswith("custom:"):
        hp = parse_custom_broker_hint(broker_hint)
        if hp is None:
            return None
        host, _port = hp
        if ".." in host or host.startswith(".") or host.endswith("."):
            return None
    return s


def _split_scena_invite(raw_invite: str) -> Tuple[str, str, str]:
    s = str(raw_invite or "").strip()
    if s.lower().startswith("https://") and "#" in s:
        s = s.split("#", 1)[1].strip()
    if s.lower().startswith("scena://wp/"):
        s = s[len("scena://wp/") :].strip("/")
    if "?" in s:
        s = s.split("?", 1)[0].strip()
    broker_hint = ""
    if "@" in s:
        s, broker_hint = s.rsplit("@", 1)
        broker_hint = "".join(ch for ch in broker_hint.strip().lower() if ch.isalnum() or ch in ("-", "_", ".", ":"))
    pk_b32 = ""
    if "." in s:
        s, pk_b32 = s.split(".", 1)
    pk_clean = "".join(ch for ch in pk_b32.upper() if ch in _tw_wp._B32_VAL)
    return s.strip(), pk_clean, broker_hint


def build_scena_invite(room_code: str, leader_pk: bytes, broker_name: str = "") -> str:
    clean, _, _, _ = derive_scena_room_crypto(room_code)
    fmt = "SCN-" + "-".join(clean[i : i + 4] for i in range(0, len(clean), 4))
    pk_b32 = _tw_wp._encode_b32_custom(bytes(leader_pk))
    base = f"{fmt}.{pk_b32}"
    b = "".join(ch for ch in str(broker_name or "").strip().lower() if ch.isalnum() or ch in ("-", "_", ".", ":"))
    return f"{base}@{b}" if b else base


def parse_custom_broker_hint(hint: str) -> Optional[Tuple[str, int]]:
    """Estrae (host, port) da un broker hint del tipo `custom:host:8883`."""
    h = str(hint or "").strip().lower()
    if not h.startswith("custom:"):
        return None
    rest = h[len("custom:") :]
    if ":" in rest:
        host, port_s = rest.rsplit(":", 1)
        try:
            port = int(port_s)
        except ValueError:
            return None
    else:
        host, port = rest, 8883
    if not host or not (1 <= port <= 65535):
        return None
    return host, port


def parse_scena_invite(raw_invite: str) -> Tuple[str, Optional[bytes], str]:
    code_part, pk_b32, broker_hint = _split_scena_invite(raw_invite)
    clean, _, _, _ = derive_scena_room_crypto(code_part)
    fmt = "SCN-" + "-".join(clean[i : i + 4] for i in range(0, len(clean), 4))
    pk = _tw_wp._decode_b32_custom(pk_b32, expected_bytes=32) if pk_b32 else None
    return fmt, pk, broker_hint


class ScenaWatchPartySession:
    """Sessione WatchParty globale cross-app (Leader o Peer) con multi-broker failover automatico."""

    def __init__(
        self,
        brokers: Optional[Sequence[Dict[str, Any]]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        connect_timeout: float = 4.5,
    ) -> None:
        self._brokers_override: Optional[List[Dict[str, Any]]] = list(brokers) if brokers is not None else None
        self._brokers: List[Dict[str, Any]] = list(brokers or DEFAULT_BROKERS)
        self._on_event = on_event
        self._connect_timeout = float(connect_timeout)

        self._lock = threading.Lock()
        self._running = False
        self._connected = False
        self._thread: Optional[threading.Thread] = None
        self._send_q: "queue.Queue[Optional[bytes]]" = queue.Queue(maxsize=128)
        self._stream: Any = None
        self._stop_ev = threading.Event()

        self.client_id: str = f"scn_{uuid.uuid4().hex[:12]}"
        self.nickname: str = "Utente"
        self.is_leader: bool = False
        self.room_code: str = ""
        self.invite_token: str = ""
        self.topic: str = ""
        self._enc_key: bytes = b""
        self._mac_key: bytes = b""
        self._leader_sk: Optional[bytes] = None
        self._leader_pk: Optional[bytes] = None

        self.active_broker: str = ""
        self.active_transport: str = ""
        self.locked_broker: str = ""
        self.status: str = "disconnected"
        self.last_error: str = ""
        self.seq_out: int = 0
        self._seen_mids: collections.deque = collections.deque(maxlen=4096)
        self._last_seq_by_sender: Dict[str, int] = {}
        self._verified_leader_sender_id: str = ""
        self._in_room_rate: Dict[str, collections.deque] = {}
        self._in_pkt_rate: Dict[str, collections.deque] = {}
        self._in_chat_rate: Dict[str, collections.deque] = {}
        self._out_chat_rate: Dict[str, collections.deque] = {}
        self._peer_first_seen: Dict[str, float] = {}
        self._clock_samples: collections.deque = collections.deque(maxlen=7)
        self.clock_skew_warning: bool = False
        self.leader_disconnected: bool = False
        self.peers: Dict[str, Dict[str, Any]] = {}
        self.current_media: Dict[str, Any] = {}
        self._current_media_ts: float = 0.0
        self.chat_messages: List[Dict[str, Any]] = []
        self.clock_offset_sec: float = 0.0
        self.events_log: List[Dict[str, Any]] = []
        self._ready_ev = threading.Event()

    def _emit(self, evt: Dict[str, Any]) -> None:
        evt_copy = dict(evt)
        evt_copy.setdefault("ts_local", time.time())
        with self._lock:
            self.events_log.append(evt_copy)
            if len(self.events_log) > 200:
                self.events_log = self.events_log[-120:]
        if callable(self._on_event):
            try:
                self._on_event(evt_copy)
            except Exception:
                pass

    def _refresh_brokers(self) -> Optional[Dict[str, Any]]:
        if self._brokers_override is not None:
            self._brokers = list(self._brokers_override)
            return next((b for b in self._brokers if str(b.get("name") or "").lower() == "custom"), None)
        custom = parse_custom_broker(load_local_config().get("watch_party_custom_broker"))
        self._brokers = ([custom] if custom else []) + list(DEFAULT_BROKERS)
        return custom

    def create_room(self, nickname: str = "Leader", wait_connected: float = 10.0) -> Dict[str, Any]:
        self.leave()
        custom = self._refresh_brokers()
        code = generate_random_room_code()
        sk, pk = _tw_wp.ed25519_generate_keypair()
        clean, topic, enc_key, mac_key = derive_scena_room_crypto(code)
        self.nickname = str(nickname or "Leader")[:32]
        self.is_leader = True
        self.room_code = "SCN-" + "-".join(clean[i : i + 4] for i in range(0, len(clean), 4))
        self.locked_broker = "custom" if custom else ""
        self.invite_token = build_scena_invite(self.room_code, pk, broker_name=self.locked_broker)
        self.topic = topic
        self._enc_key = enc_key
        self._mac_key = mac_key
        self._leader_sk = sk
        self._leader_pk = pk
        self.current_media = {}
        self._current_media_ts = 0.0
        self.chat_messages = []
        st = self._start(wait_connected=wait_connected)
        if not self._connected:
            err = self.last_error or "timeout connessione al broker"
            self.leave()
            raise RuntimeError(f"Impossibile creare la stanza sul broker: {err}")
        return st

    def join_room(self, invite_or_code: str, nickname: str = "Peer", wait_connected: float = 10.0) -> Dict[str, Any]:
        self.leave()
        custom = self._refresh_brokers()
        fmt_code, leader_pk, broker_hint = parse_scena_invite(invite_or_code)
        if leader_pk is None:
            raise ValueError("L'invito deve includere la chiave pubblica del Leader (codice completo).")
        custom_hp = parse_custom_broker_hint(broker_hint)
        if custom_hp is not None:
            host, port = custom_hp
            creds_u = str((custom or {}).get("username") or "")
            creds_p = str((custom or {}).get("password") or "")
            self._brokers = [
                {
                    "name": "custom",
                    "host": host,
                    "endpoints": (("tls", port, ""),),
                    "username": creds_u,
                    "password": creds_p,
                }
            ]
            target_broker = "custom"
        else:
            target_broker = broker_hint or ("custom" if custom else "")
            if not target_broker:
                raise ValueError("L'invito non indica il broker della stanza (es. @emqx o @custom:host:8883).")
            if not any(str(b.get("name") or "").lower() == target_broker for b in self._brokers):
                raise ValueError(f"Broker '{target_broker}' non configurato o non supportato.")
        _, topic, enc_key, mac_key = derive_scena_room_crypto(fmt_code)
        self.nickname = str(nickname or "Peer")[:32]
        self.is_leader = False
        self.room_code = fmt_code
        self.locked_broker = target_broker
        self.invite_token = str(invite_or_code).strip()
        self.topic = topic
        self._enc_key = enc_key
        self._mac_key = mac_key
        self._leader_sk = None
        self._leader_pk = leader_pk
        self.current_media = {}
        self._current_media_ts = 0.0
        self.chat_messages = []
        st = self._start(wait_connected=wait_connected)
        if not self._connected:
            err = self.last_error or "timeout connessione"
            self.leave()
            raise RuntimeError(f"Impossibile connettersi al broker '{target_broker}' della stanza: {err}")
        return st

    def _start(self, wait_connected: float = 10.0) -> Dict[str, Any]:
        self._send_q = queue.Queue(maxsize=128)
        self._stop_ev.clear()
        self._running = True
        self._connected = False
        self.status = "connecting"
        self.last_error = ""
        self.seq_out = 0
        self._seen_mids.clear()
        self._last_seq_by_sender.clear()
        self._verified_leader_sender_id = self.client_id if self.is_leader else ""
        self._in_room_rate.clear()
        self._in_pkt_rate.clear()
        self._in_chat_rate.clear()
        self._out_chat_rate.clear()
        self._peer_first_seen.clear()
        self._clock_samples.clear()
        self.clock_offset_sec = 0.0
        self.clock_skew_warning = False
        self.leader_disconnected = False
        self.peers = {self.client_id: {"nick": self.nickname, "is_leader": self.is_leader, "last_seen": time.time()}}
        self._ready_ev.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        if wait_connected > 0:
            self._ready_ev.wait(timeout=wait_connected)
        return self.get_state()

    def leave(self) -> None:
        was_running = self._running
        if self._running and self._connected:
            try:
                self._publish_packet({"type": "leave"})
                time.sleep(0.08)
            except Exception:
                pass
        self._running = False
        self._connected = False
        self._stop_ev.set()
        self.status = "disconnected"
        self.room_code = ""
        self.invite_token = ""
        self.topic = ""
        self.is_leader = False
        self.locked_broker = ""
        self.active_broker = ""
        self.active_transport = ""
        self.leader_disconnected = False
        self.peers = {}
        self.current_media = {}
        self._current_media_ts = 0.0
        self._close_stream()
        if was_running:
            try:
                self._send_q.put_nowait(None)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._emit({"event": "left"})
        with self._lock:
            self.room_code = ""
            self.invite_token = ""
            self.topic = ""
            self.is_leader = False
            self.leader_disconnected = False
            self.peers.clear()
            self.current_media = {}
            self.last_error = ""
            self.active_broker = ""
            self.active_transport = ""
            self.locked_broker = ""
        self._emit({"event": "left"})

    def _close_stream(self) -> None:
        st = self._stream
        self._stream = None
        if st is not None:
            try:
                st.close()
            except Exception:
                pass

    def _open_broker_endpoint(self, host: str, mode: str, port: int, path: str) -> Any:
        if mode == "wss":
            return _tw_wp._open_wss_mqtt_stream(host, port, path=path or "/mqtt", timeout=self._connect_timeout)
        if mode == "tls":
            raw = _connect_tcp_prefer_ipv4(host, port, timeout=self._connect_timeout)
            ctx = ssl.create_default_context()
            tls = ctx.wrap_socket(raw, server_hostname=host)
            tls.settimeout(self._connect_timeout)
            return tls
        raise ValueError(f"Trasporto MQTT in chiaro '{mode}' non consentito (usa solo tls o wss).")

    def _target_brokers(self) -> List[Dict[str, Any]]:
        if self.locked_broker:
            locked = self.locked_broker.lower()
            matched = [b for b in self._brokers if str(b.get("name") or "").lower() == locked]
            if not matched:
                raise RuntimeError(f"Broker '{self.locked_broker}' non disponibile.")
            return matched
        return list(self._brokers)

    def _connect_with_failover(self) -> Tuple[Any, str, str]:
        errors = []
        for profile in self._target_brokers():
            if not self._running:
                break
            b_name = str(profile.get("name") or profile.get("host"))
            host = str(profile["host"])
            username = str(profile.get("username") or "")
            password = str(profile.get("password") or "")
            for mode, port, path in profile.get("endpoints") or ():
                if not self._running:
                    break
                st = None
                try:
                    st = self._open_broker_endpoint(host, mode, int(port), str(path))
                    will_topic = ""
                    will_payload = b""
                    if self.is_leader and self.topic and self._enc_key and self._mac_key:
                        lwt_pkt = {
                            "v": 1,
                            "type": "leave",
                            "mid": f"lwt_{uuid.uuid4().hex[:12]}",
                            "sender_id": self.client_id,
                            "nick": _sanitize_text(self.nickname, 32) or "Leader",
                            "seq": 999_999_999,
                            "ts": round(time.time(), 3),
                            "lwt": True,
                        }
                        will_topic = self.topic
                        will_payload = _tw_wp._encrypt_wp_payload(self._enc_key, self._mac_key, lwt_pkt)
                    st.sendall(
                        _mqtt_build_connect_auth(
                            self.client_id,
                            keepalive=20,
                            username=username,
                            password=password,
                            will_topic=will_topic,
                            will_payload=will_payload,
                        )
                    )
                    b0, payload = _tw_wp._mqtt_recv_packet(st)
                    pkt_type = (b0 >> 4) & 0x0F
                    if pkt_type != 2 or len(payload) < 2 or payload[1] != 0:
                        raise RuntimeError(f"CONNACK rifiutato ({pkt_type}, {payload!r})")
                    st.sendall(_tw_wp._mqtt_build_subscribe(1, [self.topic], qos=0))
                    # Attendi brevemente SUBACK per evitare che il primo messaggio si perda
                    st.settimeout(1.2)
                    try:
                        for _ in range(3):
                            sb0, spayload = _tw_wp._mqtt_recv_packet(st)
                            spkt = (sb0 >> 4) & 0x0F
                            if spkt == 9:  # SUBACK
                                break
                            if spkt == 3 and len(spayload) >= 2:
                                tlen = (spayload[0] << 8) | spayload[1]
                                off = 2 + tlen + (2 if ((sb0 >> 1) & 0x03) > 0 else 0)
                                if off <= len(spayload):
                                    self._handle_incoming_payload(spayload[off:])
                    except (socket.timeout, TimeoutError):
                        pass
                    st.settimeout(0.35)
                    return st, b_name, f"{mode}:{port}"
                except Exception as exc:
                    errors.append(f"{b_name}({mode}:{port}): {exc}")
                    if st is not None:
                        try:
                            st.close()
                        except Exception:
                            pass
        raise RuntimeError("Nessun broker WatchParty raggiungibile: " + "; ".join(errors[:4]))

    def _publish_packet(self, fields: Dict[str, Any]) -> bool:
        if not self._running or not self._enc_key:
            return False
        ptype = str(fields.get("type") or "")
        if ptype == "chat" and not _allow_rate(self._out_chat_rate, self.client_id, _MAX_CHAT_PER_SEC):
            return False
        with self._lock:
            self.seq_out += 1
            seq = self.seq_out
        pkt: Dict[str, Any] = {
            "v": 1,
            "type": ptype,
            "mid": uuid.uuid4().hex[:16],
            "sender_id": self.client_id,
            "nick": _sanitize_text(self.nickname, 32) or "Utente",
            "seq": seq,
            "ts": round(time.time(), 3),
        }
        for k, v in fields.items():
            if k not in pkt:
                pkt[k] = v

        if pkt["type"] in LEADER_SIGNED_TYPES:
            if not self.is_leader or not self._leader_sk or not self._leader_pk:
                raise PermissionError("Solo il Leader può inviare comandi di controllo riproduzione.")
            pkt = _tw_wp.sign_leader_packet(pkt, self._leader_sk, self._leader_pk, topic=self.topic)

        ct = _tw_wp._encrypt_wp_payload(self._enc_key, self._mac_key, pkt)
        frame = _tw_wp._mqtt_build_publish(self.topic, ct, retain=False)
        try:
            self._send_q.put_nowait(frame)
            return True
        except queue.Full:
            return False

    def _estimated_current_media(self) -> Dict[str, Any]:
        if not self.current_media:
            return {}
        media = dict(self.current_media)
        if not media.get("paused") and self._current_media_ts > 0:
            elapsed_ms = max(0, int((time.time() - self._current_media_ts) * 1000))
            media["pos_ms"] = max(0, int(media.get("pos_ms") or 0)) + elapsed_ms
        return media

    # --- Comandi di controllo pubblici (Leader) ---
    def send_media(
        self,
        source: str,
        media_id: str,
        title: str = "",
        pos_ms: int = 0,
        paused: bool = False,
        extra: Optional[Dict[str, Any]] = None,
        module_version: str = "",
        watchparty_protocol: int = WATCHPARTY_PROTOCOL,
    ) -> bool:
        src = str(source or "").strip().lower()
        if not is_valid_wp_source(src):
            raise ValueError(f"Sorgente WatchParty non valida: {src}")
        media = {
            "source": src,
            "media_id": _sanitize_text(media_id, 128),
            "title": _sanitize_text(title, 160),
            "pos_ms": max(0, min(_MAX_POS_MS, int(pos_ms))),
            "paused": bool(paused),
            "extra": _sanitize_extra(extra),
            "module_version": _sanitize_module_version(module_version),
            "watchparty_protocol": _sanitize_wp_protocol(watchparty_protocol, default=WATCHPARTY_PROTOCOL),
        }
        self.current_media = media
        self._current_media_ts = time.time()
        return self._publish_packet({"type": "media", **media})

    def send_playback_control(self, action: str, pos_ms: int, paused: bool) -> bool:
        if action not in ("play", "pause", "seek", "sync"):
            raise ValueError(f"Azione WatchParty non valida: {action}")
        if self.current_media:
            self.current_media["pos_ms"] = max(0, int(pos_ms))
            self.current_media["paused"] = bool(paused)
            self._current_media_ts = time.time()
        return self._publish_packet({
            "type": action,
            "pos_ms": max(0, int(pos_ms)),
            "paused": bool(paused),
            "source": self.current_media.get("source", ""),
            "media_id": self.current_media.get("media_id", ""),
        })

    def send_chat(self, text: str) -> bool:
        clean = _sanitize_text(text, 500, single_line=False)
        if not clean or not self._running:
            return False
        ok = self._publish_packet({"type": "chat", "text": clean})
        if ok:
            msg_item = {
                "id": uuid.uuid4().hex[:12],
                "sender_id": self.client_id,
                "nick": self.nickname,
                "is_leader": self.is_leader,
                "text": clean,
                "ts": round(time.time(), 3),
                "is_self": True,
            }
            with self._lock:
                self.chat_messages.append(msg_item)
                if len(self.chat_messages) > 80:
                    self.chat_messages = self.chat_messages[-60:]
            self._emit({"event": "chat", "sender_id": self.client_id, "nick": self.nickname, "packet": msg_item})
        return ok

    def request_sync(self) -> bool:
        if self.is_leader and self.current_media:
            return self._publish_packet({"type": "media", **self._estimated_current_media()})
        return self._publish_packet({"type": "req_sync"})

    def reconnect(self, wait_connected: float = 8.0) -> Dict[str, Any]:
        if not self.room_code:
            return self.get_state()
        self._close_stream()
        if not self._running:
            return self._start(wait_connected=wait_connected)
        self._ready_ev.clear()
        self._ready_ev.wait(timeout=wait_connected)
        return self.get_state()

    def prune_stale_peers(self, max_age_sec: float = _PEER_TIMEOUT_SEC, now: Optional[float] = None) -> List[str]:
        t_now = time.time() if now is None else float(now)
        removed: List[str] = []
        for pid in list(self.peers.keys()):
            if pid == self.client_id:
                continue
            last_seen = float(self.peers[pid].get("last_seen") or 0.0)
            if (t_now - last_seen) > max_age_sec:
                self.peers.pop(pid, None)
                removed.append(pid)
                if not self.is_leader and self._verified_leader_sender_id and pid == self._verified_leader_sender_id:
                    self.leader_disconnected = True
        return removed

    def _handle_incoming_payload(self, raw_bytes: bytes) -> None:
        if not raw_bytes or len(raw_bytes) > 8192:
            return
        try:
            pkt = _tw_wp._decrypt_wp_payload(self._enc_key, self._mac_key, raw_bytes)
        except Exception:
            return
        if not isinstance(pkt, dict):
            return
        sender = str(pkt.get("sender_id") or "").strip()
        if not sender or len(sender) > 48 or sender == self.client_id:
            return
        ptype = str(pkt.get("type") or "")
        if ptype not in ALLOWED_WP_TYPES:
            return
        if not _allow_rate(self._in_room_rate, "room", _MAX_ROOM_PKTS_PER_SEC):
            return
        now_m = time.monotonic()
        first_seen = self._peer_first_seen.setdefault(sender, now_m)
        in_handshake_grace = ptype in HANDSHAKE_TYPES and (now_m - first_seen) <= _HANDSHAKE_GRACE_SEC
        if not in_handshake_grace:
            if not _allow_rate(self._in_pkt_rate, sender, _MAX_PKTS_PER_SEC):
                return
            if ptype == "chat" and not _allow_rate(self._in_chat_rate, sender, _MAX_CHAT_PER_SEC):
                return
        mid = str(pkt.get("mid") or "").strip()
        if not mid or len(mid) > 80 or mid in self._seen_mids:
            return
        try:
            ts = float(pkt.get("ts"))  # type: ignore[arg-type]
            seq = int(pkt.get("seq"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return
        if ts <= 0 or seq <= self._last_seq_by_sender.get(sender, 0):
            return
        if ptype not in ("join", "hello", "ping", "pong", "req_sync", "leave"):
            adjusted_now = time.time() + self.clock_offset_sec
            if abs(adjusted_now - ts) > _TS_WINDOW_SEC:
                if ptype in LEADER_SIGNED_TYPES or (
                    self._verified_leader_sender_id and sender == self._verified_leader_sender_id
                ):
                    self.clock_skew_warning = True
                    self._emit({"event": "clock_skew", "error": "Controlla data e ora del PC"})
                return
        if ptype in LEADER_SIGNED_TYPES:
            if not self._leader_pk or not _tw_wp.verify_leader_packet(pkt, self._leader_pk, topic=self.topic):
                return
            self._verified_leader_sender_id = sender
            self.leader_disconnected = False

        # Validazione rigorosa campi media / playback prima di aggiornare stato
        clean_media: Optional[Dict[str, Any]] = None
        clean_pos_ms = 0
        if ptype == "media":
            src = str(pkt.get("source") or "").strip().lower()
            mid_val = _sanitize_text(pkt.get("media_id"), 128)
            if not is_valid_wp_source(src) or not mid_val:
                return
            try:
                clean_pos_ms = int(pkt.get("pos_ms") or 0)
            except (TypeError, ValueError):
                return
            if clean_pos_ms < 0 or clean_pos_ms > _MAX_POS_MS:
                return
            clean_media = {
                "source": src,
                "media_id": mid_val,
                "title": _sanitize_text(pkt.get("title"), 160),
                "pos_ms": clean_pos_ms,
                "paused": bool(pkt.get("paused")),
                "extra": _sanitize_extra(pkt.get("extra")),
                "module_version": _sanitize_module_version(pkt.get("module_version")),
                "watchparty_protocol": _sanitize_wp_protocol(pkt.get("watchparty_protocol"), default=1),
            }
        elif ptype in ("play", "pause", "seek", "sync"):
            try:
                clean_pos_ms = int(pkt.get("pos_ms") or 0)
            except (TypeError, ValueError):
                return
            if clean_pos_ms < 0 or clean_pos_ms > _MAX_POS_MS:
                return

        self._seen_mids.append(mid)
        self._last_seq_by_sender[sender] = seq
        nick = _sanitize_text(pkt.get("nick") or "Peer", 32) or "Peer"
        sender_is_leader = bool(self._verified_leader_sender_id and sender == self._verified_leader_sender_id)
        if ptype == "leave":
            self.peers.pop(sender, None)
            if not self.is_leader and sender_is_leader:
                self.leader_disconnected = True
        else:
            self.peers[sender] = {"nick": nick, "is_leader": sender_is_leader, "last_seen": time.time()}
            if sender_is_leader:
                self.leader_disconnected = False

        out_pkt: Dict[str, Any] = pkt
        if ptype == "join":
            self._publish_packet({"type": "hello"})
            if self.is_leader and self.current_media:
                self._publish_packet({"type": "media", **self._estimated_current_media()})
        elif ptype == "req_sync" and self.is_leader and self.current_media:
            self._publish_packet({"type": "media", **self._estimated_current_media()})
        elif ptype == "ping":
            if self.is_leader:
                self._publish_packet({"type": "pong", "t0": pkt.get("t0"), "t1": time.time()})
        elif ptype == "pong" and pkt.get("t0") is not None and pkt.get("t1") is not None:
            try:
                t0 = float(pkt["t0"])
                t1 = float(pkt["t1"])
            except (TypeError, ValueError):
                return
            t2 = time.time()
            rtt = max(0.0, t2 - t0)
            sample = t1 - (t0 + rtt / 2.0)
            self._clock_samples.append(sample)
            if len(self._clock_samples) >= 3:
                self.clock_offset_sec = float(statistics.median(self._clock_samples))
        elif ptype == "media" and clean_media is not None:
            self.current_media = clean_media
            self._current_media_ts = time.time()
            out_pkt = {**clean_media, "type": "media", "ts": ts}
        elif ptype in ("play", "pause", "seek", "sync"):
            self.current_media.update({
                "pos_ms": clean_pos_ms,
                "paused": bool(pkt.get("paused")),
            })
            self._current_media_ts = time.time()
            out_pkt = {"type": ptype, "pos_ms": clean_pos_ms, "paused": bool(pkt.get("paused")), "ts": ts}
        elif ptype == "chat":
            msg_text = _sanitize_text(pkt.get("text"), 500, single_line=False)
            if msg_text:
                msg_item = {
                    "id": mid,
                    "sender_id": sender,
                    "nick": nick,
                    "is_leader": sender_is_leader,
                    "text": msg_text,
                    "ts": round(time.time(), 3),
                    "is_self": False,
                }
                out_pkt = msg_item
                with self._lock:
                    self.chat_messages.append(msg_item)
                    if len(self.chat_messages) > 80:
                        self.chat_messages = self.chat_messages[-60:]

        self._emit({"event": ptype, "sender_id": sender, "nick": nick, "packet": out_pkt})

    def _run_loop(self) -> None:
        backoff = 1.5
        ever_connected = False
        while self._running:
            try:
                self.status = "reconnecting" if ever_connected else "connecting"
                st, b_name, tr = self._connect_with_failover()
                self._stream = st
                self.active_broker = b_name
                self.active_transport = tr
                if not self.locked_broker:
                    self.locked_broker = b_name
                if self.is_leader and self._leader_pk and self.room_code:
                    broker_tag = b_name
                    if b_name == "custom":
                        cprof = next((b for b in self._brokers if str(b.get("name") or "").lower() == "custom"), None)
                        if cprof and cprof.get("host"):
                            cport = int((cprof.get("endpoints") or (("tls", 8883, ""),))[0][1])
                            broker_tag = f"custom:{cprof['host']}:{cport}"
                    self.invite_token = build_scena_invite(self.room_code, self._leader_pk, broker_name=broker_tag)
                was_reconnecting = ever_connected
                self._connected = True
                ever_connected = True
                backoff = 1.5
                self.status = "connected"
                self.last_error = ""
                self._ready_ev.set()
                self._emit({"event": "connected", "broker": b_name, "transport": tr, "topic": self.topic})
                self._publish_packet({"type": "join"})
                if self.is_leader and was_reconnecting and self.current_media:
                    est = self._estimated_current_media()
                    self._publish_packet({"type": "media", **est})
                    self._publish_packet({
                        "type": "sync",
                        "pos_ms": int(est.get("pos_ms") or 0),
                        "paused": bool(est.get("paused")),
                        "source": est.get("source", ""),
                        "media_id": est.get("media_id", ""),
                    })
                peer_followup_at = 0.0
                peer_ping_times: List[float] = []
                if not self.is_leader:
                    now_m = time.monotonic()
                    self._publish_packet({"type": "ping", "t0": time.time()})
                    peer_ping_times = [now_m + 0.4, now_m + 0.8]
                    self._publish_packet({"type": "req_sync"})
                    peer_followup_at = now_m + 1.5

                last_ping = time.monotonic()
                last_presence = time.monotonic()
                while self._running:
                    if peer_ping_times and time.monotonic() >= peer_ping_times[0]:
                        peer_ping_times.pop(0)
                        self._publish_packet({"type": "ping", "t0": time.time()})
                    if peer_followup_at > 0 and time.monotonic() >= peer_followup_at:
                        peer_followup_at = 0.0
                        if not self.is_leader and not self.current_media:
                            self._publish_packet({"type": "req_sync"})
                    if (time.monotonic() - last_presence) >= 20.0:
                        last_presence = time.monotonic()
                        self._publish_packet({"type": "hello"})
                        if self.prune_stale_peers():
                            self._emit({"event": "peers_pruned"})
                    # Invia coda outbound
                    while True:
                        try:
                            frame = self._send_q.get_nowait()
                        except queue.Empty:
                            break
                        if frame is None:
                            return
                        st.sendall(frame)

                    if (time.monotonic() - last_ping) >= 12.0:
                        st.sendall(b"\xc0\x00")  # MQTT PINGREQ
                        last_ping = time.monotonic()

                    # Leggi inbound non-bloccante (timeout 0.35s)
                    try:
                        b0, payload = _tw_wp._mqtt_recv_packet(st)
                    except (socket.timeout, TimeoutError):
                        continue
                    pkt_type = (b0 >> 4) & 0x0F
                    flags = b0 & 0x0F
                    if pkt_type == 3:  # PUBLISH
                        if len(payload) >= 2:
                            tlen = (payload[0] << 8) | payload[1]
                            off = 2 + tlen
                            qos = (flags >> 1) & 0x03
                            if qos > 0:
                                off += 2
                            if off <= len(payload):
                                self._handle_incoming_payload(payload[off:])
            except Exception as exc:
                self._connected = False
                self._close_stream()
                self.last_error = str(exc)
                if not self._running:
                    break
                if not ever_connected:
                    self._ready_ev.set()
                    break
                self.status = "reconnecting"
                self._emit({"event": "disconnected", "error": str(exc)})
                self._stop_ev.wait(timeout=backoff)
                backoff = min(backoff * 2.0, 30.0)

    def get_state(self) -> Dict[str, Any]:
        self.prune_stale_peers()
        with self._lock:
            chats = list(self.chat_messages)
        return {
            "ok": True,
            "status": self.status,
            "connected": self._connected,
            "is_leader": self.is_leader,
            "room_code": self.room_code,
            "invite_token": self.invite_token,
            "topic": self.topic,
            "broker": self.active_broker,
            "transport": self.active_transport,
            "peers": list(self.peers.values()),
            "current_media": self._estimated_current_media(),
            "chat_messages": chats,
            "clock_offset_sec": round(self.clock_offset_sec, 4),
            "clock_skew_warning": self.clock_skew_warning,
            "leader_disconnected": self.leader_disconnected,
            "watchparty_protocol": WATCHPARTY_PROTOCOL,
            "last_error": self.last_error,
        }
```

## FILE: backend/wp_proto.py
```python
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
```

