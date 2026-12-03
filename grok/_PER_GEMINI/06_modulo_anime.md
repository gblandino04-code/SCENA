# 06_modulo_anime.md

## FILE: modules_src/anime/adapter.py
```python
"""Entry point del modulo SCENA Anime (AnimeUnion)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from anime_union import AnimeUnionClient  # type: ignore


class AnimeModuleAdapter(AnimeUnionClient):
    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx

    def health(self) -> dict:
        return {"ok": True, "engine": f"AnimeUnion v{self.ctx.version}"}

    def home(self, page: int = 1) -> dict:
        return self.get_home(page=page)

    def details(self, media_id: str) -> dict:
        return self.get_detail(media_id)

    def resolve(self, media_id: str, extra: dict | None = None) -> dict:
        ex = extra or {}
        slug = str(ex.get("slug") or media_id.split(":")[0])
        ep = int(ex.get("episodeNumber") or (media_id.split(":")[1] if ":" in media_id else 1))
        lang = str(ex.get("lang") or "SUB_ITA")
        return self.extract_stream(slug, ep, lang)


def create_adapter(ctx: Any) -> AnimeModuleAdapter:
    return AnimeModuleAdapter(ctx)
```

## FILE: modules_src/anime/anime_union.py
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

## FILE: modules_src/anime/manifest.json
```json
{
  "id": "anime",
  "name": "Anime",
  "description": "Catalogo AnimeUnion SUB ITA e DUB ITA, calendario settimanale, archivio filtri e riproduzione diretta.",
  "icon": "icon.png",
  "category": "anime",
  "version": "1.0.0",
  "min_core": "0.1.0",
  "watchparty_protocol": 1,
  "ui_page": "anime",
  "entry": {
    "backend": "adapter.py"
  },
  "permissions": ["network", "proxy_hls", "proxy_media", "watch_party"],
  "dependencies": ["requests", "urllib3", "tzdata"],
  "files": {},
  "changelog": "Modulo AnimeUnion iniziale."
}
```

## FILE: src/modules/anime/hooks/animeKeys.ts
```typescript
export const animeKeys = {
  all: ['anime'] as const,
  home: () => [...animeKeys.all, 'home'] as const,
  genres: () => [...animeKeys.all, 'genres'] as const,
  filters: () => [...animeKeys.all, 'filters'] as const,
  search: (query: string) => [...animeKeys.all, 'search', query] as const,
  archive: (filters: Record<string, string | number | undefined>) => [...animeKeys.all, 'archive', filters] as const,
  calendar: (weekOffset = 0) => [...animeKeys.all, 'calendar', weekOffset] as const,
  detail: (slug: string) => [...animeKeys.all, 'detail', slug] as const,
  episodes: (slug: string) => [...animeKeys.all, 'episodes', slug] as const,
} as const;
```

## FILE: src/modules/anime/hooks/useAnime.ts
```typescript
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { animeKeys } from './animeKeys';

export interface IAnimeArchiveFilters {
  query?: string;
  status?: string;
  genre?: string;
  studio?: string;
  letter?: string;
  format?: string;
  season?: string;
  year?: string;
  lang?: string;
  sort?: string;
}

export function useAnimeHome(enabled = true) {
  return useQuery({
    queryKey: [...animeKeys.home(), 'single'],
    queryFn: () => scenaClient.getAnimeHome(1),
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: animeKeys.search(q),
    queryFn: () => scenaClient.searchAnime(q),
    enabled: Boolean(q),
    staleTime: 120_000,
  });
}

export function useAnimeHomeInfinite(enabled = true) {
  return useInfiniteQuery({
    queryKey: animeKeys.home(),
    queryFn: ({ pageParam }) => scenaClient.getAnimeHome(pageParam),
    initialPageParam: 1,
    getNextPageParam: (lastPage, allPages) => {
      const more = lastPage.latest_has_more ?? lastPage.recent_has_more ?? (lastPage.latest_episodes.length >= 12 || lastPage.recently_added.length >= 12);
      return more ? allPages.length + 1 : undefined;
    },
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeGenres() {
  return useQuery({
    queryKey: animeKeys.genres(),
    queryFn: () => scenaClient.getAnimeGenres(),
    staleTime: 600_000,
  });
}

export function useAnimeFilters(enabled = true) {
  return useQuery({
    queryKey: animeKeys.filters(),
    queryFn: () => scenaClient.getAnimeFilters(false),
    enabled,
    staleTime: 180_000,
    refetchOnWindowFocus: true,
  });
}

export function useAnimeArchiveInfinite(filters: IAnimeArchiveFilters, enabled = true) {
  return useInfiniteQuery({
    queryKey: animeKeys.archive(filters as Record<string, string | number | undefined>),
    queryFn: ({ pageParam }) => scenaClient.getAnimeArchive({ ...filters, page: pageParam }),
    initialPageParam: 1,
    getNextPageParam: (lastPage, allPages) => {
      const more = lastPage.has_more ?? lastPage.results.length >= 12;
      return more ? allPages.length + 1 : undefined;
    },
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeDetail(slug: string) {
  return useQuery({
    queryKey: animeKeys.detail(slug),
    queryFn: () => scenaClient.getAnimeDetail(slug),
    enabled: Boolean(slug),
    staleTime: 300_000,
  });
}

export function useAnimeEpisodes(slug: string) {
  return useQuery({
    queryKey: animeKeys.episodes(slug),
    queryFn: () => scenaClient.getAnimeEpisodes(slug),
    enabled: Boolean(slug),
    staleTime: 300_000,
  });
}

export function useAnimeCalendar(enabled = true, weekOffset = 0) {
  return useQuery({
    queryKey: animeKeys.calendar(weekOffset),
    queryFn: () => scenaClient.getAnimeCalendar(weekOffset),
    enabled,
    staleTime: 180_000,
  });
}
```

## FILE: src/modules/anime/index.ts
```typescript
export { AnimePage } from './pages/anime-catalog';
export { AnimeDetailPage } from './pages/anime-detail';
export { animeKeys } from './hooks/animeKeys';
export {
  useAnimeArchiveInfinite,
  useAnimeCalendar,
  useAnimeDetail,
  useAnimeEpisodes,
  useAnimeFilters,
  useAnimeGenres,
  useAnimeHome,
  useAnimeHomeInfinite,
  useAnimeSearch,
} from './hooks/useAnime';
```

## FILE: src/modules/anime/pages/anime-catalog/anime-catalog.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 18px;
  width: 100%;
}

.headerRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.filterControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.pills {
  display: inline-flex;
  gap: 4px;
}

.chip {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 500;
}

.chip:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.chipActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 14px;
  justify-content: center;
}

.listaPanel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px;
  border-radius: 8px;
  background-color: var(--bg-color);
  border: 1px solid var(--border-subtle-color);
}

.listaTopRow {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.listaTitle {
  font-size: 28px;
  font-weight: 800;
  letter-spacing: -0.02em;
  line-height: 1.15;
  color: var(--primary-text-color);
  margin: 0;
}

.listaCount {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.listaTopActions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.spin {
  animation: scSpin 0.9s linear infinite;
}

@keyframes scSpin {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}

.listaSearchRow {
  display: flex;
  align-items: stretch;
  gap: 8px;
}

.listaSearchInputWrap {
  position: relative;
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
}

.listaSearchInput {
  width: 100%;
  height: 40px;
  padding: 0 34px 0 12px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 13px;
  outline: none;
}

.listaSearchInput:focus {
  border-color: #63c76a;
}

.listaSearchInput::placeholder {
  color: var(--tertiary-text-color);
}

.listaSearchClear {
  position: absolute;
  right: 8px;
  width: 24px;
  height: 24px;
  border: none;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 4px;
  cursor: pointer;
}

.listaSearchClear:hover {
  color: var(--primary-text-color);
  background-color: var(--search-bar-color);
}

.listaSearchBtn {
  height: 40px;
  padding: 0 20px;
  border-radius: 6px;
  border: none;
  background-color: #63c76a;
  color: #0e1a10;
  font-size: 13px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  flex-shrink: 0;
}

.listaSearchBtn:hover {
  background-color: #53b85a;
}

.listaSelectGrid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}

@media (max-width: 960px) {
  .listaSelectGrid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .listaSelectGrid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.listaField {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.listaFieldLabel {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--tertiary-text-color);
}

.listaSelect {
  height: 38px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 13px;
  outline: none;
}

.listaSelect:focus {
  border-color: #63c76a;
}

.letterBlock {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.letterBar {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.letterBtn {
  min-width: 30px;
  height: 30px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.letterBtn:hover {
  border-color: #63c76a;
  color: var(--primary-text-color);
}

.letterBtnActive {
  background-color: #63c76a;
  border-color: #63c76a;
  color: #0e1a10;
  font-weight: 700;
}

.facetColumns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

@media (max-width: 780px) {
  .facetColumns {
    grid-template-columns: 1fr;
  }
}

.facetBox {
  display: flex;
  flex-direction: column;
  border-radius: 8px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  overflow: hidden;
}

.facetHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border-subtle-color);
}

.facetTitle {
  font-size: 14px;
  font-weight: 700;
  color: var(--primary-text-color);
}

.facetClearLink {
  border: none;
  background: transparent;
  color: #63c76a;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  padding: 2px 4px;
}

.facetClearLink:hover {
  text-decoration: underline;
}

.facetSearchWrap {
  padding: 10px 12px 8px;
}

.facetSearchInput {
  width: 100%;
  height: 34px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
  outline: none;
}

.facetSearchInput:focus {
  border-color: #63c76a;
}

.facetSearchInput::placeholder {
  color: var(--tertiary-text-color);
}

.facetScrollList {
  display: flex;
  flex-direction: column;
  max-height: 248px;
  overflow-y: auto;
  padding: 2px 6px 8px;
}

.facetRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 8px;
  border-radius: 5px;
  color: var(--secondary-text-color);
  font-size: 13px;
  cursor: pointer;
  user-select: none;
}

.facetRow:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.facetRowActive {
  background-color: rgba(99, 199, 106, 0.14);
  color: var(--primary-text-color);
}

.facetStudioBtn {
  width: 100%;
  border: none;
  background: transparent;
  text-align: left;
}

.facetRowLeft {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.facetCheckbox {
  width: 15px;
  height: 15px;
  accent-color: #63c76a;
  cursor: pointer;
  flex-shrink: 0;
}

.facetName {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.facetCount {
  padding: 2px 7px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  color: var(--tertiary-text-color);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.facetRowActive .facetCount {
  background-color: rgba(99, 199, 106, 0.25);
  color: #8ce092;
}

.facetEmpty {
  padding: 14px 10px;
  margin: 0;
  font-size: 12px;
  color: var(--tertiary-text-color);
  text-align: center;
}

.sectionHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.sectionTitle {
  font-size: 23px;
  font-weight: 700;
  letter-spacing: -0.015em;
  line-height: 1.25;
  color: var(--primary-text-color);
  margin: 0;
}

.loadMoreWrap {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 10px 0 4px;
}

.loadMoreMeta {
  font-size: 12px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.select {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.calendarGrid {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.calTopBar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.calTitleGroup {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.weekSwitcher {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.weekArrowBtn {
  width: 32px;
  height: 32px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.weekArrowBtn:hover {
  border-color: var(--accent-fg);
  background-color: var(--side-nav-hover-color);
}

.weekRangeLabel {
  min-width: 132px;
  text-align: center;
  font-size: 14px;
  font-weight: 700;
  color: var(--primary-text-color);
  font-variant-numeric: tabular-nums;
}

.calBoard {
  display: grid;
  grid-template-columns: repeat(7, minmax(170px, 1fr));
  gap: 10px;
  overflow-x: auto;
  padding-bottom: 6px;
}

.calColumn {
  display: flex;
  flex-direction: column;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 8px;
  overflow: hidden;
  min-height: 460px;
  max-height: 74vh;
}

.calColumnToday {
  border-color: #2e7d32;
}

.calColHead {
  display: flex;
  align-items: baseline;
  justify-content: center;
  gap: 6px;
  padding: 10px 8px;
  background-color: var(--search-bar-color);
  border-bottom: 1px solid var(--border-subtle-color);
}

.calColHeadToday {
  background-color: rgba(46, 125, 50, 0.22);
  border-bottom-color: #2e7d32;
}

.calColDayName {
  font-size: 16px;
  font-weight: 800;
  color: var(--primary-text-color);
}

.calColHeadToday .calColDayName {
  color: #81c784;
}

.calColDayNum {
  font-size: 14px;
  font-weight: 600;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.calColBody {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px;
  overflow-y: auto;
  flex: 1;
}

.calEmptyCol {
  font-size: 12px;
  color: var(--tertiary-text-color);
  text-align: center;
  padding: 16px 6px;
}

.calCompactCard {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 7px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--bg-color);
  text-align: left;
  color: var(--primary-text-color);
}

.calCompactCard:hover {
  border-color: var(--accent-fg);
}

.calCompactMain {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  min-width: 0;
}

.calCompactThumb {
  width: 44px;
  height: 62px;
  border-radius: 4px;
  object-fit: cover;
  background-color: var(--search-bar-color);
  flex-shrink: 0;
}

.calCompactInfo {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  flex: 1;
}

.calCompactTitle {
  font-size: 12px;
  font-weight: 600;
  line-height: 1.25;
  color: var(--primary-text-color);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.calCompactTime {
  font-size: 12px;
  font-weight: 700;
  color: #f59e0b;
  font-variant-numeric: tabular-nums;
}

.calCompactLang {
  display: inline-block;
  align-self: flex-start;
  padding: 1px 5px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  font-size: 10px;
  font-weight: 600;
}

.calHiatusBadge {
  display: block;
  padding: 3px 6px;
  border-radius: 4px;
  background-color: rgba(245, 158, 11, 0.18);
  border: 1px solid rgba(245, 158, 11, 0.45);
  color: #fbbf24;
  font-size: 11px;
  font-weight: 600;
  text-align: center;
}

.calDayNav {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.calendarDaySection {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border-subtle-color);
}

.calendarDayHeader {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 24px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--primary-text-color);
  margin: 0;
}

.calendarDayAccent {
  width: 4px;
  height: 24px;
  border-radius: 2px;
  background-color: var(--primary-color);
  flex-shrink: 0;
}

.calendarDayAccentToday {
  background-color: #4caf50;
}

.todayPill {
  padding: 3px 8px;
  border-radius: 5px;
  background-color: #2e7d32;
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.05em;
}

.dayCount {
  font-size: 13px;
  color: var(--tertiary-text-color);
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.calCardWrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.calTimeBanner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 6px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
}

.calTimeValue {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  font-weight: 700;
  color: var(--accent-fg);
  font-variant-numeric: tabular-nums;
}

.calEpPill {
  padding: 1px 6px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
```

## FILE: src/modules/anime/pages/anime-catalog/anime-catalog.tsx
```tsx
import { type FormEvent, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Columns3,
  LayoutGrid,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { PosterCard } from '@/shared/components/PosterCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { WatchHistorySection } from '@/shared/components/WatchHistorySection';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { IAnimeFilterFacet, IAnimeItem, IAnimeLatestEpisode } from '@/shared/types/scena.types';
import { animeKeys } from '../../hooks/animeKeys';
import {
  type IAnimeArchiveFilters,
  useAnimeArchiveInfinite,
  useAnimeCalendar,
  useAnimeFilters,
  useAnimeHomeInfinite,
} from '../../hooks/useAnime';
import styles from './anime-catalog.module.css';

type AnimeLangFilter = 'all' | 'SUB_ITA' | 'DUB_ITA';
type AnimeTab = 'home' | 'latest' | 'ongoing' | 'popular' | 'archive' | 'calendar' | 'history';

// Fallback offline esatto dei 39 generi AnimeUnion (usato SOLO se /api/v1/anime/filters non è ancora pronto)
const FALLBACK_GENRES_39: IAnimeFilterFacet[] = [
  'Arti Marziali', 'Avventura', 'Azione', 'Bambini', 'Commedia', 'Demoni', 'Drammatico',
  'Ecchi', 'Fantasy', 'Gioco', 'Harem', 'Horror', 'Isekai', 'Josei', 'Magia', 'Mecha',
  'Militare', 'Mistero', 'Musica', 'Parodia', 'Poliziesco', 'Psicologico', 'Samurai',
  'Sci-Fi', 'Scolastico', 'Seinen', 'Sentimentale', 'Shoujo', 'Shoujo Ai', 'Shounen',
  'Shounen Ai', 'Slice of Life', 'Soprannaturale', 'Spazio', 'Sport', 'Storico',
  'Superpoteri', 'Thriller', 'Vampiri',
].map((label) => ({
  id: label,
  slug: label.toLowerCase().replace(/\s+/g, '-'),
  name: label,
  label,
  count: 0,
}));

const INITIAL_LETTERS = [
  '#', 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M',
  'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z',
] as const;

const TYPE_LABELS_IT: Record<string, string> = {
  TV: 'TV',
  MOVIE: 'Film',
  OVA: 'OVA',
  ONA: 'ONA',
  SPECIAL: 'Speciale',
  TV_SHORT: 'TV Corto',
  MUSIC: 'Musica',
};

function formatTypeLabel(code: string): string {
  return TYPE_LABELS_IT[code.toUpperCase()] || code;
}

function formatLangBadge(langs: string[] | undefined, fallback = 'SUB ITA'): string {
  if (!langs || langs.length === 0) return fallback;
  const upper = langs.map((l) => String(l).toUpperCase());
  const hasD = upper.some((l) => l.includes('DUB') || l === 'ITA');
  const hasS = upper.some((l) => l.includes('SUB'));
  if (hasD && hasS) return 'SUB/DUB';
  if (hasD) return 'DUB ITA';
  return 'SUB ITA';
}

function hasDub(langs: string[] | undefined): boolean {
  return (langs || []).some((l) => {
    const u = String(l).toUpperCase();
    return u.includes('DUB') || u === 'ITA';
  });
}

function buildAnimeMeta(an: IAnimeItem, episodePrefix?: string): string {
  const parts: string[] = [];
  if (episodePrefix) parts.push(episodePrefix);
  if (an.format) parts.push(an.format);
  if (an.year) parts.push(String(an.year));
  if (!episodePrefix && an.episode_count > 0) parts.push(`${an.episode_count} ep.`);
  return parts.join(' · ') || 'Anime';
}

function buildAnimeSubMeta(an: IAnimeItem): string {
  if (an.genres && an.genres.length > 0) {
    return an.genres.slice(0, 3).join(', ');
  }
  return an.season ? `${an.season}${an.duration ? ` · ${an.duration}m` : ''}` : '';
}

function dedupeAnime(items: IAnimeItem[]): IAnimeItem[] {
  const seen = new Set<string>();
  const out: IAnimeItem[] = [];
  for (const it of items) {
    const key = it.slug || it.id;
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push(it);
  }
  return out;
}

export function AnimePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const [activeTab, setActiveTab] = useState<AnimeTab>('home');
  const [langFilter, setLangFilter] = useState<AnimeLangFilter>('all');
  const [selectedCalDay, setSelectedCalDay] = useState<string>('all');
  const [calendarWeekOffset, setCalendarWeekOffset] = useState(0);
  const [calendarLayout, setCalendarLayout] = useState<'grid' | 'columns'>('columns');

  // Sistema filtri completo "Lista Anime" stile AnimeUnion (collegato live all'archivio)
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [localQueryInput, setLocalQueryInput] = useState('');
  const [localCommittedQuery, setLocalCommittedQuery] = useState('');
  const [selectedGenres, setSelectedGenres] = useState<string[]>([]);
  const [selectedStudio, setSelectedStudio] = useState('');
  const [archLetter, setArchLetter] = useState('');
  const [archStatus, setArchStatus] = useState('');
  const [archFormat, setArchFormat] = useState('');
  const [archSeason, setArchSeason] = useState('');
  const [archYear, setArchYear] = useState('');
  const [archSort, setArchSort] = useState('popularity');
  const [genreSearch, setGenreSearch] = useState('');
  const [studioSearch, setStudioSearch] = useState('');
  const [refreshingArchive, setRefreshingArchive] = useState(false);

  const effectiveSearchQuery = (localCommittedQuery || committedSearch || '').trim();
  const isSearching = Boolean(effectiveSearchQuery);

  const activeFilterCount =
    selectedGenres.length +
    (selectedStudio ? 1 : 0) +
    (archLetter ? 1 : 0) +
    (archStatus ? 1 : 0) +
    (archFormat ? 1 : 0) +
    (archSeason ? 1 : 0) +
    (archYear ? 1 : 0) +
    (localCommittedQuery ? 1 : 0) +
    (langFilter !== 'all' ? 1 : 0) +
    (archSort !== 'popularity' ? 1 : 0);

  // Se l'utente applica filtri specifici o è su In corso / Lista Anime / Ricerca, usa il catalogo filtrato paginato
  const hasExplicitArchiveFilters =
    selectedGenres.length > 0 ||
    Boolean(selectedStudio) ||
    Boolean(archLetter) ||
    Boolean(archStatus) ||
    Boolean(archFormat) ||
    Boolean(archSeason) ||
    Boolean(archYear) ||
    Boolean(localCommittedQuery) ||
    archSort !== 'popularity';

  const useCatalogArchiveMode =
    isSearching ||
    activeTab === 'archive' ||
    activeTab === 'ongoing' ||
    (hasExplicitArchiveFilters && activeTab !== 'calendar' && activeTab !== 'history');

  const effectiveFilters = useMemo<IAnimeArchiveFilters>(() => {
    const status =
      activeTab === 'ongoing' && !archStatus
        ? 'RELEASING'
        : archStatus;
    const sort =
      activeTab === 'popular' && archSort === 'popularity'
        ? 'views'
        : archSort || 'popularity';
    return {
      query: effectiveSearchQuery || undefined,
      status: status || undefined,
      genre: selectedGenres.length > 0 ? selectedGenres.join(',') : undefined,
      studio: selectedStudio || undefined,
      letter: archLetter || undefined,
      format: archFormat || undefined,
      season: archSeason || undefined,
      year: archYear || undefined,
      lang: langFilter === 'all' ? undefined : langFilter,
      sort: sort || undefined,
    };
  }, [
    activeTab,
    archStatus,
    archSort,
    effectiveSearchQuery,
    selectedGenres,
    selectedStudio,
    archLetter,
    archFormat,
    archSeason,
    archYear,
    langFilter,
  ]);

  const filtersQuery = useAnimeFilters(true);
  const availableGenres: IAnimeFilterFacet[] = useMemo(() => {
    if (filtersQuery.data?.genres && filtersQuery.data.genres.length > 0) {
      return filtersQuery.data.genres;
    }
    return FALLBACK_GENRES_39;
  }, [filtersQuery.data?.genres]);

  const availableStudios: IAnimeFilterFacet[] = useMemo(
    () => filtersQuery.data?.studios || [],
    [filtersQuery.data?.studios]
  );

  const filteredGenres = useMemo(() => {
    const q = genreSearch.trim().toLowerCase();
    if (!q) return availableGenres;
    return availableGenres.filter(
      (g) => g.label.toLowerCase().includes(q) || g.name.toLowerCase().includes(q)
    );
  }, [availableGenres, genreSearch]);

  const filteredStudios = useMemo(() => {
    const q = studioSearch.trim().toLowerCase();
    if (!q) return availableStudios;
    return availableStudios.filter(
      (s) => s.label.toLowerCase().includes(q) || s.name.toLowerCase().includes(q)
    );
  }, [availableStudios, studioSearch]);

  const homeQuery = useAnimeHomeInfinite(!useCatalogArchiveMode && activeTab !== 'calendar' && activeTab !== 'history');
  const archiveQuery = useAnimeArchiveInfinite(effectiveFilters, useCatalogArchiveMode);
  const calendarQuery = useAnimeCalendar(!isSearching && activeTab === 'calendar', calendarWeekOffset);
  const { data: animeHistoryData } = useWatchHistory('anime');

  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedMap = useMemo(
    () => new Map((bookmarksData?.items || []).map((b) => [b.id, b])),
    [bookmarksData?.items]
  );
  const savedIds = useMemo(() => new Set(savedMap.keys()), [savedMap]);

  const filterByLang = (list: IAnimeItem[]) => {
    if (langFilter === 'all') return list;
    return list.filter((an) => (langFilter === 'DUB_ITA' ? hasDub(an.languages) : !hasDub(an.languages)));
  };

  const allHomeLatest = useMemo(() => {
    const seen = new Set<string>();
    const out: IAnimeLatestEpisode[] = [];
    for (const page of homeQuery.data?.pages || []) {
      for (const ep of page.latest_episodes || []) {
        const k = `${ep.anime.slug}:${ep.episode_number}:${ep.episode_id}`;
        if (seen.has(k)) continue;
        seen.add(k);
        out.push(ep);
      }
    }
    if (langFilter === 'all') return out;
    return out.filter((ep) => {
      const isDub = ep.language.toUpperCase().includes('DUB');
      return langFilter === 'DUB_ITA' ? isDub : !isDub;
    });
  }, [homeQuery.data?.pages, langFilter]);

  const allHomeRecent = useMemo(() => {
    const flat = (homeQuery.data?.pages || []).flatMap((p) => p.recently_added || []);
    return filterByLang(dedupeAnime(flat));
  }, [homeQuery.data?.pages, langFilter]);

  const homePopular = useMemo(() => {
    const first = homeQuery.data?.pages?.[0]?.popular || [];
    return filterByLang(dedupeAnime(first));
  }, [homeQuery.data?.pages, langFilter]);

  const homeOngoing = useMemo(() => {
    const first = homeQuery.data?.pages?.[0]?.ongoing || [];
    return filterByLang(dedupeAnime(first));
  }, [homeQuery.data?.pages, langFilter]);

  const allArchiveItems = useMemo(() => {
    const flat = (archiveQuery.data?.pages || []).flatMap((p) => p.results || []);
    return filterByLang(dedupeAnime(flat));
  }, [archiveQuery.data?.pages, langFilter]);

  const archiveTotal = archiveQuery.data?.pages?.[0]?.total || 0;

  const ensureArchiveView = () => {
    if (activeTab === 'calendar') {
      setActiveTab('archive');
    }
  };

  const openAnime = (anime: IAnimeItem) => {
    navigate(`/anime/${encodeURIComponent(anime.slug)}`);
  };

  const toggleGenre = (label: string) => {
    ensureArchiveView();
    setSelectedGenres((prev) => (prev.includes(label) ? prev.filter((x) => x !== label) : [...prev, label]));
  };

  const toggleStudio = (label: string) => {
    ensureArchiveView();
    setSelectedStudio((prev) => (prev === label ? '' : label));
  };

  const toggleLetter = (ch: string) => {
    ensureArchiveView();
    setArchLetter((prev) => (prev === ch ? '' : ch));
  };

  const handleLocalSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    ensureArchiveView();
    setLocalCommittedQuery(localQueryInput.trim());
  };

  const handleRefreshArchive = async () => {
    if (refreshingArchive) return;
    setRefreshingArchive(true);
    try {
      const fresh = await scenaClient.getAnimeFilters(true);
      queryClient.setQueryData(animeKeys.filters(), fresh);
      await queryClient.invalidateQueries({ queryKey: animeKeys.all });
    } catch {
      await filtersQuery.refetch();
      await archiveQuery.refetch();
    } finally {
      setRefreshingArchive(false);
    }
  };

  const resetAllFilters = () => {
    setLocalQueryInput('');
    setLocalCommittedQuery('');
    setSelectedGenres([]);
    setSelectedStudio('');
    setArchLetter('');
    setArchStatus('');
    setArchFormat('');
    setArchSeason('');
    setArchYear('');
    setArchSort('popularity');
    setGenreSearch('');
    setStudioSearch('');
    setLangFilter('all');
    if (committedSearch) clearSearch();
  };

  const toggleBookmark = (anime: IAnimeItem, epCount = 0) => {
    const id = `anime:${anime.slug}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      const statusLow = (anime.status || '').toLowerCase();
      const isUpcoming = statusLow.includes('arrivo');
      upsert.mutate({
        id,
        source: 'anime',
        media_id: anime.slug,
        slug: anime.slug,
        title: anime.title,
        aspect: '2:3',
        cover_url: anime.cover_url,
        category: 'anime',
        known_episodes: epCount || anime.episode_count || 0,
        is_upcoming: isUpcoming,
        track_releases: statusLow.includes('corso') || isUpcoming,
        extra: { episodeNumber: 1, lang: 'SUB_ITA' },
      });
    }
  };

  const toggleTrackAnime = (anime: IAnimeItem, epCount = 0) => {
    const id = `anime:${anime.slug}`;
    const existing = savedMap.get(id);
    const statusLow = (anime.status || '').toLowerCase();
    const isUpcoming = statusLow.includes('arrivo');
    const currentlyTracking = Boolean(existing?.track_releases);
    upsert.mutate({
      id,
      source: 'anime',
      media_id: anime.slug,
      slug: anime.slug,
      title: anime.title,
      aspect: '2:3',
      cover_url: anime.cover_url,
      category: 'anime',
      known_episodes: epCount || anime.episode_count || existing?.known_episodes || 0,
      is_upcoming: isUpcoming,
      track_releases: !currentlyTracking,
      extra: { ...(existing?.extra || {}), episodeNumber: existing?.extra?.episodeNumber || 1, lang: 'SUB_ITA' },
    });
  };

  const renderAnimeCard = (an: IAnimeItem, keyPrefix: string, epPrefix?: string, badgeOverride?: string) => {
    const id = `anime:${an.slug}`;
    const statusLow = (an.status || '').toLowerCase();
    const isCompleted = statusLow.includes('complet');
    return (
      <PosterCard
        key={`${keyPrefix}-${an.slug}`}
        title={an.title}
        meta={buildAnimeMeta(an, epPrefix)}
        subMeta={buildAnimeSubMeta(an)}
        posterUrl={an.cover_url}
        statusBadge={an.status || undefined}
        badgeText={badgeOverride || formatLangBadge(an.languages)}
        scoreText={an.score ? `★ ${an.score}` : undefined}
        isBookmarked={savedIds.has(id)}
        isTracking={Boolean(savedMap.get(id)?.track_releases)}
        trackTitle={isCompleted ? 'Segui eventuali nuovi episodi in Bookmark' : 'Segui nuovi episodi in Bookmark'}
        onOpen={() => openAnime(an)}
        onToggleBookmark={() => toggleBookmark(an)}
        onToggleTrack={!isCompleted ? () => toggleTrackAnime(an) : undefined}
      />
    );
  };

  const renderLoadMoreButton = (
    hasNextPage: boolean | undefined,
    isFetchingNextPage: boolean,
    onLoadMore: () => void,
    shownCount: number,
    totalCount = 0
  ) => {
    if (!hasNextPage) return null;
    return (
      <div className={styles.loadMoreWrap}>
        <button
          type="button"
          className="sc-btn-secondary"
          style={{ height: 38, padding: '0 22px', fontSize: 13 }}
          onClick={onLoadMore}
          disabled={isFetchingNextPage}
        >
          <ChevronDown size={15} />
          {isFetchingNextPage ? 'Caricamento altri anime…' : 'Carica di più'}
        </button>
        <span className={styles.loadMoreMeta}>
          Mostrati {shownCount}
          {totalCount > shownCount ? ` di ${totalCount}` : ''}
        </span>
      </div>
    );
  };

  const activeQuery = useCatalogArchiveMode
    ? archiveQuery
    : activeTab === 'calendar'
      ? calendarQuery
      : homeQuery;

  const currentYear = new Date().getFullYear();
  const years = useMemo(() => {
    if (filtersQuery.data?.years && filtersQuery.data.years.length > 0) {
      return filtersQuery.data.years.map((y) => String(y));
    }
    return Array.from({ length: Math.max(45, currentYear - 1969) }, (_, i) => String(currentYear - i));
  }, [filtersQuery.data?.years, currentYear]);

  const availableTypes = useMemo(() => {
    if (filtersQuery.data?.types && filtersQuery.data.types.length > 0) {
      return filtersQuery.data.types;
    }
    return ['TV', 'MOVIE', 'OVA', 'ONA', 'SPECIAL', 'TV_SHORT', 'MUSIC'];
  }, [filtersQuery.data?.types]);

  const showFiltersPanel = filtersOpen;
  const liveTotalCount = useCatalogArchiveMode
    ? archiveTotal > 0
      ? archiveTotal
      : allArchiveItems.length
    : filtersQuery.data?.total_anime || 0;

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <h1>
          {isSearching
            ? `Anime · «${effectiveSearchQuery}»`
            : hasExplicitArchiveFilters && activeTab !== 'archive'
              ? 'Anime · Risultati filtrati'
              : 'Anime (AnimeUnion)'}
        </h1>

        <div className={styles.filterControls}>
          {!committedSearch ? (
            <div className={styles.pills} role="tablist" aria-label="Sezioni AnimeUnion">
              {(
                [
                  ['home', 'Home'],
                  ['latest', 'Ultimi episodi'],
                  ['ongoing', 'In corso'],
                  ['popular', 'Più visti oggi'],
                  ['archive', 'Lista Anime'],
                  ['calendar', 'Calendario'],
                  ['history', 'Cronologia'],
                ] as Array<[AnimeTab, string]>
              ).map(([tab, label]) => (
                <button
                  key={tab}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === tab}
                  className={`${styles.chip} ${activeTab === tab ? styles.chipActive : ''}`}
                  onClick={() => {
                    setActiveTab(tab);
                    if (tab === 'archive') setFiltersOpen(true);
                    else if (tab === 'history') setFiltersOpen(false);
                  }}
                >
                  {label}
                  {tab === 'history' && (animeHistoryData?.items?.length || 0) > 0
                    ? ` (${animeHistoryData?.items?.length})`
                    : ''}
                </button>
              ))}
            </div>
          ) : null}

          <button
            type="button"
            className={`${styles.chip} ${showFiltersPanel || activeFilterCount > 0 ? styles.chipActive : ''}`}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
            onClick={() => setFiltersOpen((v) => !v)}
            title="Apri/chiudi i filtri avanzati Lista Anime"
          >
            <SlidersHorizontal size={13} />
            <span>Filtri{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}</span>
          </button>

          <div className={styles.pills}>
            {(['all', 'SUB_ITA', 'DUB_ITA'] as const).map((lf) => (
              <button
                key={lf}
                type="button"
                className={`${styles.chip} ${langFilter === lf ? styles.chipActive : ''}`}
                onClick={() => setLangFilter(lf)}
              >
                {lf === 'all' ? 'Tutte' : lf === 'SUB_ITA' ? 'SUB ITA' : 'DUB ITA'}
              </button>
            ))}
          </div>

          {committedSearch ? (
            <button type="button" className="sc-btn-link" onClick={clearSearch}>
              Pulisci ricerca
            </button>
          ) : null}
        </div>
      </div>

      {/* Sistema Filtri completo "Lista Anime" stile AnimeUnion */}
      {showFiltersPanel ? (
        <section className={styles.listaPanel} aria-label="Lista Anime — Filtri avanzati">
          <div className={styles.listaTopRow}>
            <div>
              <h2 className={styles.listaTitle}>Lista Anime</h2>
              <p className={styles.listaCount}>
                {useCatalogArchiveMode && archiveQuery.isLoading
                  ? 'Caricamento risultati…'
                  : liveTotalCount > 0
                    ? `${liveTotalCount} risultati`
                    : 'Archivio live AnimeUnion'}
              </p>
            </div>

            <div className={styles.listaTopActions}>
              {activeFilterCount > 0 || isSearching ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  style={{ height: 32, padding: '0 10px', fontSize: 12 }}
                  onClick={resetAllFilters}
                >
                  <RotateCcw size={12} />
                  Resetta filtri
                </button>
              ) : null}
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 32, padding: '0 10px', fontSize: 12 }}
                onClick={() => void handleRefreshArchive()}
                disabled={refreshingArchive}
                title="Sincronizza subito generi, studi e titoli aggiornati dal sito"
              >
                <RefreshCw size={12} className={refreshingArchive ? styles.spin : ''} />
                {refreshingArchive ? 'Aggiornamento…' : 'Aggiorna archivio'}
              </button>
            </div>
          </div>

          {/* Barra ricerca titolo dedicata + tasto Cerca */}
          <form className={styles.listaSearchRow} onSubmit={handleLocalSearchSubmit}>
            <div className={styles.listaSearchInputWrap}>
              <input
                type="text"
                className={styles.listaSearchInput}
                value={localQueryInput}
                onChange={(e) => setLocalQueryInput(e.target.value)}
                placeholder="Cerca per titolo (italiano, inglese, romaji)..."
                aria-label="Cerca per titolo (italiano, inglese, romaji)"
              />
              {localQueryInput || localCommittedQuery ? (
                <button
                  type="button"
                  className={styles.listaSearchClear}
                  onClick={() => {
                    setLocalQueryInput('');
                    setLocalCommittedQuery('');
                  }}
                  aria-label="Pulisci titolo"
                  title="Pulisci titolo"
                >
                  <X size={14} />
                </button>
              ) : null}
            </div>
            <button type="submit" className={styles.listaSearchBtn}>
              <Search size={14} />
              <span>Cerca</span>
            </button>
          </form>

          {/* 5 dropdown etichettati: TIPO, STATO, STAGIONE, ANNO, ORDINA PER */}
          <div className={styles.listaSelectGrid}>
            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>TIPO</span>
              <select
                className={styles.listaSelect}
                value={archFormat}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchFormat(e.target.value);
                }}
              >
                <option value="">Tutti i tipi</option>
                {availableTypes.map((tp) => (
                  <option key={tp} value={tp}>
                    {formatTypeLabel(tp)}
                  </option>
                ))}
              </select>
            </label>

            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>STATO</span>
              <select
                className={styles.listaSelect}
                value={archStatus}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchStatus(e.target.value);
                }}
              >
                <option value="">Tutti gli stati</option>
                <option value="RELEASING">In corso</option>
                <option value="FINISHED">Completato</option>
                <option value="NOT_YET_RELEASED">In arrivo</option>
                <option value="HIATUS">In pausa</option>
              </select>
            </label>

            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>STAGIONE</span>
              <select
                className={styles.listaSelect}
                value={archSeason}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchSeason(e.target.value);
                }}
              >
                <option value="">Tutte le stagioni</option>
                <option value="WINTER">Inverno</option>
                <option value="SPRING">Primavera</option>
                <option value="SUMMER">Estate</option>
                <option value="FALL">Autunno</option>
              </select>
            </label>

            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>ANNO</span>
              <select
                className={styles.listaSelect}
                value={archYear}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchYear(e.target.value);
                }}
              >
                <option value="">Tutti gli anni</option>
                {years.map((y) => (
                  <option key={y} value={y}>
                    {y}
                  </option>
                ))}
              </select>
            </label>

            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>ORDINA PER</span>
              <select
                className={styles.listaSelect}
                value={archSort}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchSort(e.target.value);
                }}
              >
                <option value="popularity">Popolarità</option>
                <option value="views">Più visti</option>
                <option value="recent">Più recenti</option>
                <option value="score">Voto ↓</option>
                <option value="year_desc">Anno ↓</option>
                <option value="title">Titolo A–Z</option>
              </select>
            </label>
          </div>

          {/* INIZIALE DEL TITOLO (#, A..Z) */}
          <div className={styles.letterBlock}>
            <span className={styles.listaFieldLabel}>INIZIALE DEL TITOLO</span>
            <div className={styles.letterBar} role="group" aria-label="Iniziale del titolo">
              {INITIAL_LETTERS.map((ch) => {
                const active = archLetter === ch;
                return (
                  <button
                    key={ch}
                    type="button"
                    aria-pressed={active}
                    className={`${styles.letterBtn} ${active ? styles.letterBtnActive : ''}`}
                    onClick={() => toggleLetter(ch)}
                  >
                    {ch}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Due pannelli affiancati: Generi (39 live) & Studio (live con conteggi) */}
          <div className={styles.facetColumns}>
            <div className={styles.facetBox}>
              <div className={styles.facetHeader}>
                <span className={styles.facetTitle}>Generi</span>
                {selectedGenres.length > 0 ? (
                  <button
                    type="button"
                    className={styles.facetClearLink}
                    onClick={() => setSelectedGenres([])}
                  >
                    {selectedGenres.length} selezionati · Pulisci
                  </button>
                ) : null}
              </div>

              <div className={styles.facetSearchWrap}>
                <input
                  type="text"
                  className={styles.facetSearchInput}
                  value={genreSearch}
                  onChange={(e) => setGenreSearch(e.target.value)}
                  placeholder={`Cerca tra ${availableGenres.length} generi...`}
                  aria-label="Cerca tra i generi"
                />
              </div>

              <div className={styles.facetScrollList} role="group" aria-label="Elenco generi">
                {filteredGenres.length === 0 ? (
                  <p className={styles.facetEmpty}>Nessun genere trovato.</p>
                ) : (
                  filteredGenres.map((g) => {
                    const checked = selectedGenres.includes(g.label);
                    return (
                      <label
                        key={g.id || g.label}
                        className={`${styles.facetRow} ${checked ? styles.facetRowActive : ''}`}
                      >
                        <span className={styles.facetRowLeft}>
                          <input
                            type="checkbox"
                            className={styles.facetCheckbox}
                            checked={checked}
                            onChange={() => toggleGenre(g.label)}
                          />
                          <span className={styles.facetName}>{g.label}</span>
                        </span>
                        {g.count > 0 ? (
                          <span className={styles.facetCount}>{g.count}</span>
                        ) : null}
                      </label>
                    );
                  })
                )}
              </div>
            </div>

            <div className={styles.facetBox}>
              <div className={styles.facetHeader}>
                <span className={styles.facetTitle}>Studio</span>
                {selectedStudio ? (
                  <button
                    type="button"
                    className={styles.facetClearLink}
                    onClick={() => setSelectedStudio('')}
                  >
                    {selectedStudio} ×
                  </button>
                ) : null}
              </div>

              <div className={styles.facetSearchWrap}>
                <input
                  type="text"
                  className={styles.facetSearchInput}
                  value={studioSearch}
                  onChange={(e) => setStudioSearch(e.target.value)}
                  placeholder={
                    filtersQuery.isLoading && availableStudios.length === 0
                      ? 'Caricamento studi...'
                      : `Cerca tra ${availableStudios.length} studi...`
                  }
                  aria-label="Cerca tra gli studi"
                />
              </div>

              <div className={styles.facetScrollList} role="listbox" aria-label="Elenco studi">
                {filtersQuery.isLoading && availableStudios.length === 0 ? (
                  <p className={styles.facetEmpty}>Caricamento elenco studi live…</p>
                ) : filteredStudios.length === 0 ? (
                  <p className={styles.facetEmpty}>
                    {availableStudios.length === 0
                      ? 'Nessuno studio disponibile al momento. Premi «Aggiorna archivio».'
                      : 'Nessuno studio trovato.'}
                  </p>
                ) : (
                  filteredStudios.map((st) => {
                    const selected = selectedStudio === st.label;
                    return (
                      <button
                        key={st.id || st.label}
                        type="button"
                        role="option"
                        aria-selected={selected}
                        className={`${styles.facetRow} ${styles.facetStudioBtn} ${selected ? styles.facetRowActive : ''}`}
                        onClick={() => toggleStudio(st.label)}
                      >
                        <span className={styles.facetName}>{st.label}</span>
                        {st.count > 0 ? (
                          <span className={styles.facetCount}>{st.count}</span>
                        ) : null}
                      </button>
                    );
                  })
                )}
              </div>
            </div>
          </div>
        </section>
      ) : null}

      {!isSearching && activeTab === 'history' ? (
        <WatchHistorySection
          source="anime"
          title="Cronologia episodi Anime"
          aspect="2:3"
          emptyDetail="Ogni episodio anime che guarderai verrà salvato qui così potrai riprenderlo dal punto esatto."
        />
      ) : activeQuery.error ? (
        <ErrorCard
          variant="domain_unreachable"
          title="AnimeUnion non raggiungibile"
          detail={activeQuery.error instanceof Error ? activeQuery.error.message : 'Servizio temporaneamente non disponibile.'}
          urlHint="https://animeunion.tv"
          primaryLabel="Riprova"
          onPrimary={() => activeQuery.refetch()}
        />
      ) : activeQuery.isLoading ? (
        <SkeletonGrid variant="poster" count={14} />
      ) : useCatalogArchiveMode ? (
        allArchiveItems.length === 0 ? (
          <ErrorCard
            variant="empty"
            title={isSearching ? `Nessun risultato per «${effectiveSearchQuery}»` : 'Nessun anime trovato con questi filtri'}
            detail="Prova a rimuovere uno o più generi, lo studio o l'iniziale selezionata."
            primaryLabel="Resetta filtri"
            onPrimary={resetAllFilters}
          />
        ) : (
          <>
            <div className={styles.grid}>
              {allArchiveItems.map((an) => renderAnimeCard(an, 'cat'))}
            </div>
            {renderLoadMoreButton(
              archiveQuery.hasNextPage,
              archiveQuery.isFetchingNextPage,
              () => void archiveQuery.fetchNextPage(),
              allArchiveItems.length,
              archiveTotal
            )}
          </>
        )
      ) : activeTab === 'calendar' ? (
        <div className={styles.calendarGrid}>
          <div className={styles.calTopBar}>
            <div className={styles.calTitleGroup}>
              <h2 className={styles.sectionTitle}>Calendario Uscite</h2>
              <div className={styles.pills} role="group" aria-label="Vista calendario">
                <button
                  type="button"
                  className={`${styles.chip} ${calendarLayout === 'columns' ? styles.chipActive : ''}`}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  onClick={() => setCalendarLayout('columns')}
                  title="Vista 7 colonne come su AnimeUnion"
                >
                  <Columns3 size={13} />
                  <span>7 colonne</span>
                </button>
                <button
                  type="button"
                  className={`${styles.chip} ${calendarLayout === 'grid' ? styles.chipActive : ''}`}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  onClick={() => setCalendarLayout('grid')}
                  title="Vista griglia poster grandi"
                >
                  <LayoutGrid size={13} />
                  <span>Griglia</span>
                </button>
              </div>
            </div>

            <div className={styles.weekSwitcher}>
              {calendarWeekOffset !== 0 ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  style={{ height: 32, padding: '0 10px', fontSize: 12 }}
                  onClick={() => setCalendarWeekOffset(0)}
                >
                  Questa settimana
                </button>
              ) : null}
              <button
                type="button"
                className={styles.weekArrowBtn}
                onClick={() => setCalendarWeekOffset((w) => Math.max(-12, w - 1))}
                aria-label="Settimana precedente"
                title="Settimana precedente"
              >
                <ChevronLeft size={16} />
              </button>
              <span className={styles.weekRangeLabel}>
                {calendarQuery.data?.week_label || 'Settimana corrente'}
              </span>
              <button
                type="button"
                className={styles.weekArrowBtn}
                onClick={() => setCalendarWeekOffset((w) => Math.min(12, w + 1))}
                aria-label="Settimana successiva"
                title="Settimana successiva"
              >
                <ChevronRight size={16} />
              </button>
            </div>
          </div>

          {calendarLayout === 'columns' ? (
            <div className={styles.calBoard}>
              {(calendarQuery.data?.days || []).map((dayObj) => {
                const filteredItems =
                  langFilter === 'all'
                    ? dayObj.items
                    : dayObj.items.filter((it) => {
                        const l = String(it.language || '').toUpperCase();
                        const isDub = l ? l.includes('DUB') || l === 'ITA' : hasDub(it.anime.languages);
                        return langFilter === 'DUB_ITA' ? isDub : !isDub;
                      });
                return (
                  <section
                    key={dayObj.day}
                    className={`${styles.calColumn} ${dayObj.is_today ? styles.calColumnToday : ''}`}
                  >
                    <header
                      className={`${styles.calColHead} ${dayObj.is_today ? styles.calColHeadToday : ''}`}
                    >
                      <span className={styles.calColDayName}>
                        {dayObj.day_short || dayObj.day.slice(0, 3)}
                      </span>
                      {dayObj.day_num ? (
                        <span className={styles.calColDayNum}>
                          {dayObj.day_num} {dayObj.month_short || ''}
                        </span>
                      ) : null}
                    </header>

                    <div className={styles.calColBody}>
                      {filteredItems.length === 0 ? (
                        <p className={styles.calEmptyCol}>Nessuna uscita</p>
                      ) : (
                        filteredItems.map((it, idx) => {
                          const clockMatch = String(it.air_time || '').match(/\b(\d{1,2}:\d{2})\b/);
                          const cleanTime = clockMatch ? clockMatch[1] : '';
                          const langLabel = it.language
                            ? it.language.includes('DUB') || it.language === 'ITA'
                              ? 'DUB ITA'
                              : 'SUB ITA'
                            : formatLangBadge(it.anime.languages);
                          return (
                            <button
                              key={`col-${dayObj.day}-${it.anime.slug}-${idx}`}
                              type="button"
                              className={styles.calCompactCard}
                              onClick={() => openAnime(it.anime)}
                              title={`${it.anime.title}${cleanTime ? ` · ${cleanTime}` : ''}`}
                            >
                              <div className={styles.calCompactMain}>
                                {it.anime.cover_url ? (
                                  <img
                                    className={styles.calCompactThumb}
                                    src={it.anime.cover_url}
                                    alt={it.anime.title}
                                    loading="lazy"
                                  />
                                ) : (
                                  <div className={styles.calCompactThumb} />
                                )}
                                <div className={styles.calCompactInfo}>
                                  <span className={styles.calCompactTitle}>{it.anime.title}</span>
                                  <span className={styles.calCompactTime}>
                                    {cleanTime || '--:--'}
                                    {it.next_episode ? ` · Ep ${it.next_episode}` : ''}
                                  </span>
                                  <span className={styles.calCompactLang}>{langLabel}</span>
                                </div>
                              </div>
                              {it.hiatus_note ? (
                                <span className={styles.calHiatusBadge}>{it.hiatus_note}</span>
                              ) : null}
                            </button>
                          );
                        })
                      )}
                    </div>
                  </section>
                );
              })}
            </div>
          ) : (
            <>
              <div className={styles.calDayNav} role="tablist" aria-label="Filtra giorno della settimana">
                <button
                  type="button"
                  role="tab"
                  aria-selected={selectedCalDay === 'all'}
                  className={`${styles.chip} ${selectedCalDay === 'all' ? styles.chipActive : ''}`}
                  onClick={() => setSelectedCalDay('all')}
                >
                  Tutta la settimana
                </button>
                {(calendarQuery.data?.days || []).map((d) => (
                  <button
                    key={d.day}
                    type="button"
                    role="tab"
                    aria-selected={selectedCalDay === d.day}
                    className={`${styles.chip} ${selectedCalDay === d.day ? styles.chipActive : ''}`}
                    onClick={() => setSelectedCalDay(d.day)}
                  >
                    {d.day_short || d.day} {d.day_num ? `${d.day_num}` : ''}
                    {d.is_today ? ' · Oggi' : ''} ({d.items.length})
                  </button>
                ))}
              </div>

              {(calendarQuery.data?.days || [])
                .filter((d) => selectedCalDay === 'all' || d.day === selectedCalDay)
                .map((dayObj) => {
                  const filteredItems =
                    langFilter === 'all'
                      ? dayObj.items
                      : dayObj.items.filter((it) => {
                          const l = String(it.language || '').toUpperCase();
                          const isDub = l ? l.includes('DUB') || l === 'ITA' : hasDub(it.anime.languages);
                          return langFilter === 'DUB_ITA' ? isDub : !isDub;
                        });
                  return (
                    <section key={dayObj.day} className={styles.calendarDaySection}>
                      <h2 className={styles.calendarDayHeader}>
                        <span
                          className={`${styles.calendarDayAccent} ${dayObj.is_today ? styles.calendarDayAccentToday : ''}`}
                          aria-hidden="true"
                        />
                        <span>
                          {dayObj.day}
                          {dayObj.day_num ? ` ${dayObj.day_num} ${dayObj.month_short || ''}` : ''}
                        </span>
                        {dayObj.is_today ? <span className={styles.todayPill}>OGGI</span> : null}
                        <span className={styles.dayCount}>
                          {filteredItems.length} {filteredItems.length === 1 ? 'uscita' : 'uscite'}
                        </span>
                      </h2>
                      {filteredItems.length === 0 ? (
                        <p style={{ fontSize: 13, color: 'var(--tertiary-text-color)' }}>
                          Nessuna uscita programmata.
                        </p>
                      ) : (
                        <div className={styles.grid}>
                          {filteredItems.map((it, idx) => {
                            const clockMatch = String(it.air_time || '').match(/\b(\d{1,2}:\d{2})\b/);
                            const cleanTime = clockMatch ? clockMatch[1] : '';
                            const langBadge = it.language
                              ? it.language.includes('DUB') || it.language === 'ITA'
                                ? 'DUB ITA'
                                : 'SUB ITA'
                              : undefined;
                            return (
                              <div
                                key={`cal-wrap-${dayObj.day}-${it.anime.slug}-${idx}`}
                                className={styles.calCardWrap}
                              >
                                <div className={styles.calTimeBanner}>
                                  <span className={styles.calTimeValue}>
                                    <Clock size={14} />
                                    {cleanTime || 'Orario N/D'}
                                  </span>
                                  {it.next_episode ? (
                                    <span className={styles.calEpPill}>Ep. {it.next_episode}</span>
                                  ) : null}
                                </div>
                                {it.hiatus_note ? (
                                  <span className={styles.calHiatusBadge}>{it.hiatus_note}</span>
                                ) : null}
                                {renderAnimeCard(
                                  it.anime,
                                  `cal-${dayObj.day}-${idx}`,
                                  it.next_episode ? `Ep. ${it.next_episode}` : undefined,
                                  langBadge
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </section>
                  );
                })}
            </>
          )}
        </div>
      ) : (
        <>
          {(activeTab === 'home' || activeTab === 'latest') && allHomeLatest.length > 0 ? (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}>Ultimi episodi</h2>
                {activeTab === 'home' ? (
                  <button type="button" className="sc-btn-link" onClick={() => setActiveTab('latest')}>
                    Esplora tutti →
                  </button>
                ) : null}
              </div>
              <div className={styles.grid}>
                {allHomeLatest.map((ep) => {
                  const langNorm = ep.language.toUpperCase().includes('DUB') ? 'DUB ITA' : 'SUB ITA';
                  return renderAnimeCard(
                    ep.anime,
                    `lat-${ep.episode_id}-${ep.episode_number}`,
                    `Episodio ${ep.episode_number}`,
                    langNorm
                  );
                })}
              </div>
              {renderLoadMoreButton(
                homeQuery.hasNextPage,
                homeQuery.isFetchingNextPage,
                () => void homeQuery.fetchNextPage(),
                allHomeLatest.length
              )}
            </section>
          ) : null}

          {activeTab === 'home' && homeOngoing.length > 0 ? (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}>In corso questa stagione</h2>
                <button type="button" className="sc-btn-link" onClick={() => setActiveTab('ongoing')}>
                  Vedi tutti →
                </button>
              </div>
              <div className={styles.grid}>
                {homeOngoing.slice(0, 12).map((an) => renderAnimeCard(an, 'home-ong'))}
              </div>
            </section>
          ) : null}

          {(activeTab === 'home' || activeTab === 'popular') && (homePopular.length > 0 || activeTab === 'popular') ? (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}>Più visti oggi</h2>
                {activeTab === 'home' ? (
                  <button type="button" className="sc-btn-link" onClick={() => setActiveTab('popular')}>
                    Vedi tutti →
                  </button>
                ) : null}
              </div>
              {homePopular.length === 0 ? (
                <ErrorCard
                  variant="empty"
                  title="Nessun anime tra i più visti oggi con questo filtro lingua"
                  detail="Prova a selezionare «Tutte» nei filtri lingua."
                  primaryLabel="Mostra tutte le lingue"
                  onPrimary={() => setLangFilter('all')}
                />
              ) : (
                <div className={styles.grid}>
                  {(activeTab === 'popular' ? homePopular : homePopular.slice(0, 12)).map((an) =>
                    renderAnimeCard(an, 'home-pop')
                  )}
                </div>
              )}
            </section>
          ) : null}

          {activeTab === 'home' && allHomeRecent.length > 0 ? (
            <section className={styles.section}>
              <h2 className={styles.sectionTitle}>Aggiunti di recente</h2>
              <div className={styles.grid}>
                {allHomeRecent.map((an) => renderAnimeCard(an, 'home-rec'))}
              </div>
              {renderLoadMoreButton(
                homeQuery.hasNextPage,
                homeQuery.isFetchingNextPage,
                () => void homeQuery.fetchNextPage(),
                allHomeRecent.length
              )}
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}
```

## FILE: src/modules/anime/pages/anime-catalog/index.ts
```typescript
export { AnimePage } from './anime-catalog';
```

## FILE: src/modules/anime/pages/anime-catalog/README.md
```markdown
# Page: `anime-catalog`

- **Route:** `/anime`
- **Deps:** `useAnimeHome`, `useAnimeSearch`, `PosterCard`, `useBookmarks`, `buildPlayerUrl`
```

## FILE: src/modules/anime/pages/anime-detail/anime-detail.module.css
```css
.page { display: flex; flex-direction: column; gap: 22px; width: 100%; }
.hero {
  display: flex; gap: 20px; padding: 20px; border-radius: 10px;
  background-color: var(--card-bg-color); background-size: cover; background-position: center;
}
.cover { width: 190px; height: 285px; object-fit: cover; border-radius: 8px; flex-shrink: 0; }
.info { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.info h1 { margin: 0; }
.orig, .meta { margin: 0; color: var(--secondary-text-color); font-size: 13px; }
.synopsis { margin: 4px 0; font-size: 14px; line-height: 1.5; max-width: 820px; }
.tags { display: flex; flex-wrap: wrap; gap: 6px; }
.tag { padding: 2px 10px; border-radius: 999px; font-size: 12px; border: 1px solid var(--border-subtle-color); background: rgba(0,0,0,0.25); }
.airingTagRow { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 2px 0; }
.airingTag {
  display: inline-flex; align-items: center; gap: 7px; padding: 5px 11px; border-radius: 6px;
  font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums;
  border: 1px solid rgba(99, 199, 106, 0.45); background: rgba(99, 199, 106, 0.14); color: #8ce092;
}
.airingTagToday {
  border-color: rgba(245, 158, 11, 0.55); background: rgba(245, 158, 11, 0.16); color: #fbbf24;
}
.hiatusTag {
  display: inline-flex; align-items: center; padding: 5px 10px; border-radius: 6px;
  font-size: 12px; font-weight: 600;
  border: 1px solid rgba(245, 158, 11, 0.45); background: rgba(245, 158, 11, 0.14); color: #fbbf24;
}
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
.primaryBtn {
  display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 14px; border-radius: 6px;
  background: var(--primary-color); color: var(--primary-color-text); font-weight: 600; border: none;
}
.chip {
  display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 12px; border-radius: 6px;
  border: 1px solid var(--border-subtle-color); background: var(--card-bg-color);
  color: var(--secondary-text-color); font-size: 12px; font-weight: 500;
}
.chip:hover { border-color: var(--accent-fg); color: var(--primary-text-color); }
.chipActive { background: var(--primary-color); border-color: var(--primary-color); color: var(--primary-color-text); }
.section { display: flex; flex-direction: column; gap: 10px; }
.epGrid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 8px; }
.epBtn {
  display: flex; align-items: center; gap: 8px; padding: 8px 10px; text-align: left; border-radius: 6px;
  border: 1px solid var(--border-subtle-color); background: var(--card-bg-color); color: var(--primary-text-color);
}
.epBtn:hover { border-color: var(--accent-fg); }
.epBtn strong { min-width: 28px; }
.epBtn span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: var(--secondary-text-color); }
.epBtn em { font-size: 10px; opacity: 0.7; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); gap: 14px; }
@media (max-width: 720px) { .hero { flex-direction: column; } .cover { width: 140px; height: 210px; } }
```

## FILE: src/modules/anime/pages/anime-detail/anime-detail.tsx
```tsx
import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Bell, BellRing, Bookmark, CalendarClock, Film, Play, Search } from 'lucide-react';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { PosterCard } from '@/shared/components/PosterCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import type { IAnimeItem, IAnimeNextAiring } from '@/shared/types/scena.types';
import { useAnimeDetail, useAnimeEpisodes } from '../../hooks/useAnime';
import styles from './anime-detail.module.css';

type Lang = 'SUB_ITA' | 'DUB_ITA';

function formatNextAiringTag(nextAiring: IAnimeNextAiring | null | undefined, nowMs: number): string {
  if (!nextAiring || !nextAiring.airing_at) return '';
  const targetMs = nextAiring.airing_ts ? nextAiring.airing_ts * 1000 : Date.parse(nextAiring.airing_at);
  if (!Number.isFinite(targetMs)) return '';

  const diffSec = Math.round((targetMs - nowMs) / 1000);
  const epLabel = nextAiring.episode > 0 ? `Episodio ${nextAiring.episode}` : 'Prossimo episodio';

  if (diffSec <= 0) {
    if (diffSec >= -15 * 60) {
      return `${epLabel} in uscita ora (${nextAiring.air_time})`;
    }
    return '';
  }

  const nowDate = new Date(nowMs);
  const targetDate = new Date(targetMs);
  const isSameDay =
    nowDate.getFullYear() === targetDate.getFullYear() &&
    nowDate.getMonth() === targetDate.getMonth() &&
    nowDate.getDate() === targetDate.getDate();

  if (isSameDay) {
    const totalMin = Math.max(1, Math.ceil(diffSec / 60));
    const hours = Math.floor(totalMin / 60);
    const mins = totalMin % 60;
    if (hours >= 1) {
      const hPart = `${hours} ${hours === 1 ? 'ora' : 'ore'}`;
      const mPart = mins > 0 ? ` e ${mins} min` : '';
      return `${epLabel} in arrivo tra ${hPart}${mPart} (ore ${nextAiring.air_time})`;
    }
    return `${epLabel} in arrivo tra ${totalMin} ${totalMin === 1 ? 'minuto' : 'minuti'} (ore ${nextAiring.air_time})`;
  }

  return `${epLabel} in arrivo giorno ${nextAiring.date_it} ore ${nextAiring.air_time}`;
}

function extractYouTubeVideoId(rawUrl: string | undefined): string {
  const s = String(rawUrl || '').trim();
  if (!s) return '';
  if (/^[A-Za-z0-9_-]{11}$/.test(s)) return s;
  try {
    const u = new URL(s.startsWith('http') ? s : `https://${s}`);
    const host = u.hostname.replace(/^www\./, '').toLowerCase();
    if (host === 'youtu.be') {
      const id = u.pathname.replace(/^\/+/, '').split('/')[0];
      if (id && id.length >= 6) return id;
    }
    if (host.includes('youtube.com') || host.includes('youtube-nocookie.com')) {
      const v = u.searchParams.get('v');
      if (v && v.length >= 6) return v;
      const m = u.pathname.match(/\/(?:embed|shorts|live|v)\/([A-Za-z0-9_-]{6,})/);
      if (m) return m[1];
    }
  } catch {
    const m = s.match(/(?:v=|youtu\.be\/|embed\/|shorts\/)([A-Za-z0-9_-]{11})/);
    if (m) return m[1];
  }
  return '';
}

function langsAvailable(langs: string[] | undefined): Lang[] {
  const up = (langs || []).map((l) => String(l).toUpperCase());
  const out: Lang[] = [];
  if (up.length === 0 || up.some((l) => l.includes('SUB'))) out.push('SUB_ITA');
  if (up.some((l) => l.includes('DUB') || l === 'ITA')) out.push('DUB_ITA');
  return out.length ? out : ['SUB_ITA'];
}

export function AnimeDetailPage() {
  const { slug = '' } = useParams();
  const navigate = useNavigate();
  const detailQuery = useAnimeDetail(slug);
  const episodesQuery = useAnimeEpisodes(slug);
  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedMap = useMemo(
    () => new Map((bookmarksData?.items || []).map((b) => [b.id, b])),
    [bookmarksData?.items]
  );
  const savedIds = useMemo(() => new Set(savedMap.keys()), [savedMap]);
  const [lang, setLang] = useState<Lang | null>(null);
  const [showAllSynopsis, setShowAllSynopsis] = useState(false);
  const [epSearch, setEpSearch] = useState('');
  const [epRangeIdx, setEpRangeIdx] = useState(0);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const anime = detailQuery.data?.anime;
  const relations = detailQuery.data?.relations || [];
  const episodes = episodesQuery.data?.episodes || [];
  const langs = useMemo(() => langsAvailable(anime?.languages), [anime?.languages]);
  const activeLang: Lang = lang && langs.includes(lang) ? lang : langs[0];

  const hasNextAiring = Boolean(anime?.next_airing?.airing_at);
  useEffect(() => {
    if (!hasNextAiring) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, [hasNextAiring, slug]);

  const nextAiringLabel = useMemo(
    () => formatNextAiringTag(anime?.next_airing, nowMs),
    [anime?.next_airing, nowMs]
  );

  const EP_PAGE_SIZE = 50;
  const filteredEpisodes = useMemo(() => {
    const q = epSearch.trim().toLowerCase();
    if (q) {
      return episodes.filter(
        (ep) => String(ep.number).includes(q) || ep.title.toLowerCase().includes(q)
      );
    }
    if (episodes.length <= EP_PAGE_SIZE) return episodes;
    const start = epRangeIdx * EP_PAGE_SIZE;
    return episodes.slice(start, start + EP_PAGE_SIZE);
  }, [episodes, epSearch, epRangeIdx]);

  const epRanges = useMemo(() => {
    if (episodes.length <= EP_PAGE_SIZE) return [];
    const chunks: Array<{ idx: number; label: string }> = [];
    for (let i = 0; i < episodes.length; i += EP_PAGE_SIZE) {
      const from = episodes[i]?.number ?? i + 1;
      const to = episodes[Math.min(episodes.length - 1, i + EP_PAGE_SIZE - 1)]?.number ?? i + EP_PAGE_SIZE;
      chunks.push({ idx: i / EP_PAGE_SIZE, label: `${from}–${to}` });
    }
    return chunks;
  }, [episodes]);

  const groups = useMemo(() => {
    const map = new Map<string, IAnimeItem[]>();
    for (const r of relations) {
      const arr = map.get(r.label) || [];
      arr.push(r.anime);
      map.set(r.label, arr);
    }
    return Array.from(map.entries());
  }, [relations]);

  const play = (episodeNumber: number) => {
    if (!anime) return;
    navigate(
      buildPlayerUrl({
        source: 'anime',
        mediaId: `${anime.slug}:${episodeNumber}`,
        slug: anime.slug,
        episodeNumber,
        lang: activeLang,
        title: anime.title,
        subtitle: `Episodio ${episodeNumber} · ${activeLang.replace('_', ' ')}`,
        coverUrl: anime.cover_url,
      })
    );
  };

  const toggleBookmark = () => {
    if (!anime) return;
    const id = `anime:${anime.slug}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      const statusLow = (anime.status || '').toLowerCase();
      const isUpcoming = statusLow.includes('arrivo');
      upsert.mutate({
        id,
        source: 'anime',
        media_id: anime.slug,
        slug: anime.slug,
        title: anime.title,
        aspect: '2:3',
        cover_url: anime.cover_url,
        category: 'anime',
        known_episodes: episodes.length || anime.episode_count || 0,
        is_upcoming: isUpcoming,
        track_releases: statusLow.includes('corso') || isUpcoming,
        extra: { episodeNumber: 1, lang: activeLang },
      });
    }
  };

  const toggleTrackEpisodes = () => {
    if (!anime) return;
    const id = `anime:${anime.slug}`;
    const existing = savedMap.get(id);
    const statusLow = (anime.status || '').toLowerCase();
    const isUpcoming = statusLow.includes('arrivo');
    const currentlyTracking = Boolean(existing?.track_releases);
    upsert.mutate({
      id,
      source: 'anime',
      media_id: anime.slug,
      slug: anime.slug,
      title: anime.title,
      aspect: '2:3',
      cover_url: anime.cover_url,
      category: 'anime',
      known_episodes: episodes.length || anime.episode_count || existing?.known_episodes || 0,
      is_upcoming: isUpcoming,
      track_releases: !currentlyTracking,
      extra: { ...(existing?.extra || {}), episodeNumber: existing?.extra?.episodeNumber || 1, lang: activeLang },
    });
  };

  const openTrailerInApp = () => {
    if (!anime?.trailer_url) return;
    const ytId = extractYouTubeVideoId(anime.trailer_url);
    if (ytId) {
      navigate(
        buildPlayerUrl({
          source: 'youtube',
          mediaId: ytId,
          title: `${anime.title} — Trailer`,
          subtitle: 'YouTube · Trailer Anime',
          coverUrl: anime.cover_url,
        })
      );
      return;
    }
    if (window.scena?.openExternal) window.scena.openExternal(anime.trailer_url);
    else window.open(anime.trailer_url, '_blank', 'noopener,noreferrer');
  };

  if (detailQuery.isLoading) return <SkeletonGrid variant="poster" count={8} />;
  if (detailQuery.error || !anime) {
    return (
      <ErrorCard
        variant="domain_unreachable"
        title="Scheda anime non disponibile"
        detail={detailQuery.error instanceof Error ? detailQuery.error.message : 'Impossibile caricare i dettagli.'}
        urlHint="https://animeunion.tv"
        primaryLabel="Riprova"
        onPrimary={() => detailQuery.refetch()}
      />
    );
  }

  const meta = [
    anime.format,
    anime.year ? String(anime.year) : '',
    anime.season,
    anime.status,
    anime.episode_count ? `${anime.episode_count} episodi` : '',
    anime.duration ? `${anime.duration} min` : '',
    anime.score ? `★ ${anime.score}` : '',
  ].filter(Boolean);
  const synopsis = anime.synopsis || '';
  const longSynopsis = synopsis.length > 420;

  return (
    <div className={styles.page}>
      <section
        className={styles.hero}
        style={anime.banner_url ? { backgroundImage: `linear-gradient(to top, var(--card-bg-color), rgba(0,0,0,0.55)), url(${anime.banner_url})` } : undefined}
      >
        {anime.cover_url ? <img className={styles.cover} src={anime.cover_url} alt={anime.title} /> : null}
        <div className={styles.info}>
          <h1>{anime.title}</h1>
          {anime.title_orig && anime.title_orig !== anime.title ? <p className={styles.orig}>{anime.title_orig}</p> : null}
          {nextAiringLabel ? (
            <div className={styles.airingTagRow}>
              <span
                className={`${styles.airingTag} ${anime.next_airing?.is_today ? styles.airingTagToday : ''}`}
              >
                <CalendarClock size={14} />
                <span>{nextAiringLabel}</span>
              </span>
              {anime.next_airing?.hiatus_note ? (
                <span className={styles.hiatusTag}>{anime.next_airing.hiatus_note}</span>
              ) : null}
            </div>
          ) : null}
          {meta.length ? <p className={styles.meta}>{meta.join(' · ')}</p> : null}
          {anime.genres.length ? (
            <div className={styles.tags}>
              {anime.genres.map((g) => (
                <span key={g} className={styles.tag}>{g}</span>
              ))}
            </div>
          ) : null}
          {anime.studios.length ? <p className={styles.meta}>Studio: {anime.studios.join(', ')}</p> : null}
          {synopsis ? (
            <p className={styles.synopsis}>
              {showAllSynopsis || !longSynopsis ? synopsis : `${synopsis.slice(0, 420)}…`}
              {longSynopsis ? (
                <button type="button" className="sc-btn-link" onClick={() => setShowAllSynopsis((v) => !v)}>
                  {showAllSynopsis ? ' Mostra meno' : ' Leggi tutto'}
                </button>
              ) : null}
            </p>
          ) : null}
          <div className={styles.actions}>
            <button type="button" className={styles.primaryBtn} onClick={() => play(episodes[0]?.number || 1)}>
              <Play size={16} /> Guarda ep. {episodes[0]?.number || 1}
            </button>
            {langs.length > 1
              ? langs.map((l) => (
                  <button
                    key={l}
                    type="button"
                    className={`${styles.chip} ${activeLang === l ? styles.chipActive : ''}`}
                    onClick={() => setLang(l)}
                  >
                    {l === 'DUB_ITA' ? 'DUB ITA' : 'SUB ITA'}
                  </button>
                ))
              : null}
            <button type="button" className={styles.chip} onClick={toggleBookmark}>
              <Bookmark size={14} /> {savedIds.has(`anime:${anime.slug}`) ? 'Salvato' : 'Salva'}
            </button>
            <button
              type="button"
              className={`${styles.chip} ${savedMap.get(`anime:${anime.slug}`)?.track_releases ? styles.chipActive : ''}`}
              onClick={toggleTrackEpisodes}
              title="Ricevi notifica in Bookmark quando escono nuovi episodi"
            >
              {savedMap.get(`anime:${anime.slug}`)?.track_releases ? <BellRing size={14} /> : <Bell size={14} />}
              {savedMap.get(`anime:${anime.slug}`)?.track_releases ? 'Tracking episodi attivo' : 'Segui nuovi episodi'}
            </button>
            {anime.trailer_url ? (
              <button
                type="button"
                className={styles.chip}
                onClick={openTrailerInApp}
                title="Riproduci trailer nel player YouTube di SCENA"
              >
                <Film size={14} /> Trailer
              </button>
            ) : null}
          </div>
          {anime.alt_titles && anime.alt_titles.length > 0 ? (
            <p className={styles.meta}>Titoli alternativi: {anime.alt_titles.join(' · ')}</p>
          ) : null}
        </div>
      </section>

      <section className={styles.section}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <h2>Episodi{episodes.length ? ` (${episodes.length})` : ''}</h2>
          {episodes.length > 12 ? (
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
              {epRanges.length > 0 && !epSearch ? (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {epRanges.map((rg) => (
                    <button
                      key={rg.idx}
                      type="button"
                      className={`${styles.chip} ${epRangeIdx === rg.idx ? styles.chipActive : ''}`}
                      style={{ height: 28, padding: '0 8px' }}
                      onClick={() => setEpRangeIdx(rg.idx)}
                    >
                      {rg.label}
                    </button>
                  ))}
                </div>
              ) : null}
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '0 8px', height: 30, borderRadius: 6, border: '1px solid var(--border-subtle-color)', backgroundColor: 'var(--search-bar-color)' }}>
                <Search size={13} />
                <input
                  type="search"
                  value={epSearch}
                  onChange={(e) => setEpSearch(e.target.value)}
                  placeholder="Cerca ep…"
                  style={{ border: 'none', background: 'transparent', outline: 'none', width: 110, fontSize: 12 }}
                />
              </label>
            </div>
          ) : null}
        </div>
        {episodesQuery.isLoading ? (
          <p className={styles.meta}>Caricamento episodi…</p>
        ) : filteredEpisodes.length === 0 ? (
          <p className={styles.meta}>Nessun episodio disponibile per questo filtro.</p>
        ) : (
          <div className={styles.epGrid}>
            {filteredEpisodes.map((ep) => (
              <button key={ep.id || ep.number} type="button" className={styles.epBtn} onClick={() => play(ep.number)} title={ep.title}>
                <strong>{ep.number}</strong>
                <span>{ep.title}</span>
                {ep.is_filler ? <em>filler</em> : null}
              </button>
            ))}
          </div>
        )}
      </section>

      {groups.map(([label, items]) => (
        <section key={label} className={styles.section}>
          <h2>{label}</h2>
          <div className={styles.grid}>
            {items.map((an) => (
              <PosterCard
                key={`${label}-${an.slug}`}
                title={an.title}
                meta={[an.format, an.year ? String(an.year) : '', an.episode_count > 0 ? `${an.episode_count} ep.` : ''].filter(Boolean).join(' · ') || 'Anime'}
                subMeta={(an.genres || []).slice(0, 2).join(', ') || undefined}
                posterUrl={an.cover_url}
                statusBadge={an.status || undefined}
                badgeText={label}
                scoreText={an.score ? `★ ${an.score}` : undefined}
                onOpen={() => navigate(`/anime/${encodeURIComponent(an.slug)}`)}
              />
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
```

## FILE: src/modules/anime/pages/anime-detail/index.ts
```typescript
export { AnimeDetailPage } from './anime-detail';
```

## FILE: src/modules/anime/README.md
```markdown
# Module: `anime`

- **Owns:** Catalogo anime da AnimeUnion (`Ultimi episodi`, `Aggiunti di recente`, ricerca) con poster `2:3` e badge lingua `SUB ITA` / `DUB ITA`.
- **Routes:** `/anime`
- **Data deps:** `/api/v1/anime/home`, `/api/v1/anime/search`
```

