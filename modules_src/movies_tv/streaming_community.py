"""Client StreamingCommunity: auto-risoluzione dominio da Telegram, catalogo Inertia, filtri archivio ed estrazione HLS VixCloud."""

from __future__ import annotations

import html
import json
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests

from backend.config import load_local_config, save_local_config

TELEGRAM_CHANNEL_URL = "https://t.me/s/Streaming_community_sito"
DEFAULT_SC_DOMAIN = "streamingcommunityz.racing"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_FALLBACK_GENRES: List[Dict[str, Any]] = [
    {"id": "1", "name": "Azione"},
    {"id": "2", "name": "Action & Adventure"},
    {"id": "3", "name": "Avventura"},
    {"id": "4", "name": "Animazione"},
    {"id": "5", "name": "Commedia"},
    {"id": "6", "name": "Crime"},
    {"id": "7", "name": "Documentario"},
    {"id": "8", "name": "Dramma"},
    {"id": "9", "name": "Famiglia"},
    {"id": "10", "name": "Fantasy"},
    {"id": "11", "name": "Storia"},
    {"id": "12", "name": "Horror"},
    {"id": "13", "name": "Kids"},
    {"id": "14", "name": "Korean drama"},
    {"id": "15", "name": "Musica"},
    {"id": "16", "name": "Mistero"},
    {"id": "17", "name": "Reality"},
    {"id": "18", "name": "Romance"},
    {"id": "19", "name": "Sci-Fi & Fantasy"},
    {"id": "20", "name": "Fantascienza"},
    {"id": "21", "name": "Soap"},
    {"id": "22", "name": "Thriller"},
    {"id": "23", "name": "televisione film"},
    {"id": "24", "name": "Guerra"},
    {"id": "25", "name": "War & Politics"},
    {"id": "26", "name": "Western"},
]

_FALLBACK_COUNTRIES: List[str] = [
    "Argentina", "Australia", "Belgium", "Brazil", "Canada", "China",
    "Denmark", "France", "Germany", "Hong Kong", "India", "Ireland",
    "Italy", "Japan", "Mexico", "Netherlands", "New Zealand", "Norway",
    "Philippines", "Poland", "Russia", "South Africa", "South Korea",
    "Spain", "Sweden", "Switzerland", "Thailand", "Turkey",
    "United Kingdom", "United States",
]

_FALLBACK_YEARS: List[str] = [
    "2026", "2025", "2024", "2023", "2022", "2021", "2020", "2019", "2018", "2017",
    "2016", "2015", "2014", "2013", "2012", "2011", "2010", "2009", "2008", "2007",
    "2006", "2005", "2004", "2003", "2002", "2001", "2000",
    "1990", "1980", "1970", "1960", "1950", "1940", "1930", "1920", "1910",
]

_FALLBACK_SERVICES: List[Dict[str, str]] = [
    {"id": "netflix", "name": "Netflix"},
    {"id": "prime", "name": "PrimeVideo"},
    {"id": "disney", "name": "Disney+"},
    {"id": "apple", "name": "AppleTV+"},
    {"id": "now", "name": "NowTV"},
    {"id": "hbo", "name": "HBOMax"},
]

_FALLBACK_SCORES: List[int] = list(range(1, 11))


class DomainUnreachableError(RuntimeError):
    def __init__(self, message: str, domain: str = "") -> None:
        super().__init__(message)
        self.domain = domain


class StreamNotFoundError(RuntimeError):
    pass


class StreamingCommunityClient:
    """Gestisce auto-discovery dominio, browsing, ricerca, filtri archivio, stagioni/episodi e flussi HLS VixCloud."""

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
        self._filters_cache: Optional[Tuple[float, Dict[str, Any]]] = None
        self._genre_id_by_name: Dict[str, str] = {}
        self._service_val_by_name: Dict[str, str] = {}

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
        self._filters_cache = None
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
        self._filters_cache = None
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

    def _build_exact_image_url(self, images: List[Dict[str, Any]], pref_types: Tuple[str, ...]) -> str:
        by_type = {}
        for img in images or []:
            t = str(img.get("type") or "").lower()
            fn = str(img.get("filename") or "").strip()
            if t and fn and t not in by_type:
                by_type[t] = f"{self._cdn_url}/images/{fn}"
        for pt in pref_types:
            if pt in by_type:
                return by_type[pt]
        return ""

    @staticmethod
    def _extract_names_list(raw_list: Any) -> List[str]:
        out: List[str] = []
        seen = set()
        if isinstance(raw_list, dict):
            raw_list = [raw_list]
        if not isinstance(raw_list, list):
            return out
        for item in raw_list:
            name = ""
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("full_name") or item.get("label") or "").strip()
            elif isinstance(item, str):
                name = item.strip()
            if name and name.lower() not in seen:
                seen.add(name.lower())
                out.append(name)
        return out

    def _serialize_title(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        imgs = raw.get("images") or []
        raw_genres = raw.get("genres") or []
        genres_out: List[str] = []
        for g in raw_genres:
            if isinstance(g, dict) and g.get("name"):
                genres_out.append(str(g["name"]))
            elif isinstance(g, str) and g.strip():
                genres_out.append(g.strip())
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
            "release_date": raw.get("release_date") or raw.get("last_air_date") or "",
            "genres": genres_out,
            "poster_url": self._build_image_url(imgs, ("poster", "cover", "cover_mobile", "background")),
            "cover_url": self._build_image_url(imgs, ("cover", "background", "cover_mobile", "poster")),
            "backdrop_url": self._build_image_url(imgs, ("background", "cover", "cover_mobile", "poster")),
            "logo_url": self._build_exact_image_url(imgs, ("logo",)),
            "views": int(raw.get("views") or 0),
            "runtime": int(raw.get("runtime") or 0),
            "age": raw.get("age"),
        }

    def get_filters(self, force: bool = False) -> Dict[str, Any]:
        """Recupera dal vivo i filtri da /it/archive (generi con ID, paesi, anni, servizi, valutazioni) con fallback fedele."""
        now_m = time.monotonic()
        if not force and self._filters_cache is not None and (now_m - self._filters_cache[0]) < 300.0:
            return self._filters_cache[1]

        genres: List[Dict[str, str]] = []
        countries: List[str] = []
        years: List[str] = []
        services: List[Dict[str, str]] = []

        try:
            page = self._fetch_inertia_page("/it/archive")
            props = page.get("props") or {}

            raw_genres = props.get("genres") or []
            if isinstance(raw_genres, list):
                for g in raw_genres:
                    if isinstance(g, dict) and g.get("name"):
                        gid = str(g.get("id") or g.get("slug") or g["name"]).strip()
                        gname = str(g["name"]).strip()
                        genres.append({"id": gid, "name": gname})
                    elif isinstance(g, str) and g.strip():
                        genres.append({"id": g.strip(), "name": g.strip()})

            raw_countries = props.get("countries") or []
            if isinstance(raw_countries, list):
                for c in raw_countries:
                    if isinstance(c, dict):
                        cname = str(c.get("name") or c.get("label") or c.get("code") or "").strip()
                        if cname:
                            countries.append(cname)
                    elif isinstance(c, str) and c.strip():
                        countries.append(c.strip())

            raw_years = props.get("years") or []
            if isinstance(raw_years, list):
                for y in raw_years:
                    ys = str(y.get("year") if isinstance(y, dict) else y).strip()
                    if ys:
                        years.append(ys)

            for sk in ("services", "providers", "streamingServices", "platforms"):
                raw_srv = props.get(sk)
                if isinstance(raw_srv, list) and raw_srv:
                    for sv in raw_srv:
                        if isinstance(sv, dict):
                            sname = str(sv.get("name") or sv.get("label") or sv.get("slug") or "").strip()
                            sid = str(sv.get("slug") or sv.get("id") or sname).strip()
                            if sname:
                                services.append({"id": sid, "name": sname})
                        elif isinstance(sv, str) and sv.strip():
                            services.append({"id": sv.strip().lower(), "name": sv.strip()})
                    break
        except Exception:
            pass

        if not genres:
            genres = [{"id": str(g["id"]), "name": str(g["name"])} for g in _FALLBACK_GENRES]
        if not countries:
            countries = list(_FALLBACK_COUNTRIES)
        if not years:
            years = list(_FALLBACK_YEARS)
        if not services:
            services = [dict(s) for s in _FALLBACK_SERVICES]

        self._genre_id_by_name = {}
        for g in genres:
            self._genre_id_by_name[g["name"].lower()] = g["id"]
            self._genre_id_by_name[g["id"].lower()] = g["id"]

        self._service_val_by_name = {}
        for s in services:
            self._service_val_by_name[s["name"].lower()] = s["id"]
            self._service_val_by_name[s["id"].lower()] = s["id"]

        result = {
            "ok": True,
            "domain": self._domain,
            "types": [
                {"id": "tv", "name": "Serie TV"},
                {"id": "movie", "name": "Film"},
            ],
            "genres": genres,
            "countries": countries,
            "years": years,
            "scores": list(_FALLBACK_SCORES),
            "services": services,
        }
        self._filters_cache = (now_m, result)
        return result

    def get_archive(
        self,
        query: str = "",
        media_type: str = "",
        genre: str = "",
        country: str = "",
        year: str = "",
        score: str = "",
        service: str = "",
        sort: str = "",
        page: int = 1,
        limit: int = 24,
    ) -> Dict[str, Any]:
        """Esplora l'archivio StreamingCommunity con tutti i filtri e paginazione (Carica altri)."""
        p = max(1, int(page or 1))
        lim = max(12, min(60, int(limit or 24)))
        offset = (p - 1) * lim

        if genre and not self._genre_id_by_name:
            try:
                self.get_filters()
            except Exception:
                pass

        q_clean = str(query or "").strip()
        t_clean = str(media_type or "").strip().lower()
        c_clean = str(country or "").strip()
        y_clean = str(year or "").strip()
        sc_clean = str(score or "").strip()
        srv_clean = str(service or "").strip()
        sort_clean = str(sort or "").strip()
        genre_tokens = [g.strip() for g in str(genre or "").split(",") if g.strip()]

        resolved_genres: List[str] = []
        for gt in genre_tokens:
            resolved_genres.append(self._genre_id_by_name.get(gt.lower(), gt))

        resolved_service = self._service_val_by_name.get(srv_clean.lower(), srv_clean) if srv_clean else ""

        params_list: List[Tuple[str, str]] = [("lang", "it"), ("offset", str(offset))]
        if q_clean:
            params_list.append(("q", q_clean))
        if t_clean in ("movie", "tv"):
            params_list.append(("type", t_clean))
        for rg in resolved_genres:
            params_list.append(("genre[]", rg))
        if c_clean:
            params_list.append(("country", c_clean))
        if y_clean:
            params_list.append(("year", y_clean))
        if sc_clean:
            params_list.append(("score", sc_clean))
        if resolved_service:
            params_list.append(("service", resolved_service))
        if sort_clean:
            params_list.append(("sort", sort_clean))

        qs = urllib.parse.urlencode(params_list)
        raw_rows: List[Dict[str, Any]] = []
        total = 0
        has_more = False

        # 1) Endpoint JSON /api/archive (usato nativamente da StreamingCommunity per filtri e scroll infinito)
        api_ok = False
        for retry in (True, False):
            try:
                r = self.session.get(
                    f"{self.base_url()}/api/archive?{qs}",
                    headers={
                        "Accept": "application/json, text/plain, */*",
                        "X-Requested-With": "XMLHttpRequest",
                        "Referer": f"{self.base_url()}/it/archive",
                    },
                    timeout=10,
                )
                if r.status_code == 200 and r.content:
                    data = r.json()
                    if isinstance(data, dict):
                        cand = data.get("records") or data.get("titles") or data.get("data") or []
                        if isinstance(cand, list):
                            raw_rows = [x for x in cand if isinstance(x, dict)]
                            total = int(data.get("total") or data.get("totalCount") or 0)
                            if total > 0:
                                has_more = (offset + len(raw_rows)) < total
                            else:
                                has_more = len(raw_rows) >= min(lim, 20)
                            api_ok = True
                            break
                if r.status_code >= 500 and retry:
                    self.resolve_domain_from_telegram(force=True)
                    continue
                break
            except requests.RequestException:
                if retry:
                    self.resolve_domain_from_telegram(force=True)
                    continue
                break
            except Exception:
                break

        # 2) Fallback pagina Inertia /it/archive?...
        if not api_ok:
            inertia_params = list(params_list)
            if p > 1:
                inertia_params.append(("page", str(p)))
            page_data = self._fetch_inertia_page(f"/it/archive?{urllib.parse.urlencode(inertia_params)}")
            props = page_data.get("props") or {}
            cand = props.get("titles") or props.get("records") or []
            if isinstance(cand, dict) and isinstance(cand.get("data"), list):
                raw_rows = [x for x in cand["data"] if isinstance(x, dict)]
                total = int(cand.get("total") or 0)
                has_more = bool(cand.get("next_page_url")) or (
                    total > 0 and (offset + len(raw_rows)) < total
                )
            elif isinstance(cand, list):
                raw_rows = [x for x in cand if isinstance(x, dict)]
                total = int(props.get("totalCount") or props.get("total") or 0)
                has_more = (offset + len(raw_rows)) < total if total > 0 else len(raw_rows) >= min(lim, 20)

        titles = [self._serialize_title(t) for t in raw_rows]

        # Eventuale affinamento lato client se qualche filtro non è stato applicato dal server
        if t_clean in ("movie", "tv"):
            typed = [t for t in titles if (t["type"] == "tv" if t_clean == "tv" else t["type"] != "tv")]
            if typed or not titles:
                titles = typed
        if sc_clean:
            try:
                min_sc = float(sc_clean)
                scored = [t for t in titles if t.get("score") is not None and float(t["score"]) >= min_sc]
                if scored:
                    titles = scored
            except Exception:
                pass

        return {
            "ok": True,
            "domain": self._domain,
            "page": p,
            "offset": offset,
            "limit": lim,
            "total": total,
            "has_more": has_more,
            "titles": titles,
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


    @staticmethod
    def _extract_youtube_id(raw_val: Any) -> str:
        s = str(raw_val or "").strip()
        if not s:
            return ""
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
            return s
        m = re.search(r"(?:youtube(?:-nocookie)?\.com/(?:watch\?v=|embed/|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})", s)
        if m:
            return m.group(1)
        m2 = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", s)
        return m2.group(1) if m2 else ""

    def _extract_trailers_from_payload(self, *sources: Any) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        seen = set()
        for src in sources:
            if not src:
                continue
            items = src if isinstance(src, list) else [src]
            for tr in items:
                yt_id = ""
                name = "Trailer"
                if isinstance(tr, str):
                    yt_id = self._extract_youtube_id(tr)
                elif isinstance(tr, dict):
                    for key in ("youtube_id", "youtubeId", "video_id", "videoId", "yt_id", "key", "url", "embed_url", "src"):
                        yt_id = self._extract_youtube_id(tr.get(key))
                        if yt_id:
                            break
                    name = str(tr.get("name") or tr.get("title") or "Trailer").strip() or "Trailer"
                if yt_id and yt_id not in seen:
                    seen.add(yt_id)
                    out.append({"youtube_id": yt_id, "name": name})
        return out

    def _search_youtube_trailer_fallback(self, title: str, year: str = "", is_tv: bool = False) -> List[Dict[str, str]]:
        clean = str(title or "").strip()
        if not clean:
            return []
        kind_it = "serie tv" if is_tv else "film"
        queries = [
            f"{clean} {year} trailer ufficiale italiano".strip(),
            f"{clean} {kind_it} official trailer".strip(),
        ]
        found: List[Dict[str, str]] = []
        seen = set()
        for q in queries:
            if len(found) >= 2:
                break
            try:
                r = requests.get(
                    f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}",
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
                        "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
                    },
                    timeout=4.5,
                )
                if r.status_code != 200 or not r.text:
                    continue
                # Cerca prima coppie videoRenderer (videoId + titolo) per scegliere risultati realmente pertinenti
                vr_matches = re.findall(
                    r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})".*?"title":\{"runs":\[\{"text":"([^"]{1,160})"',
                    r.text,
                )
                for vid, vtitle in vr_matches:
                    if vid in seen:
                        continue
                    t_low = vtitle.lower()
                    if "trailer" in t_low or "teaser" in t_low or clean.lower()[:6] in t_low:
                        seen.add(vid)
                        clean_vt = vtitle.encode("utf-8").decode("unicode_escape", errors="ignore")
                        found.append({"youtube_id": vid, "name": clean_vt or "Trailer"})
                        if len(found) >= 2:
                            break
                if not found:
                    for vid in re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', r.text):
                        if vid not in seen:
                            seen.add(vid)
                            found.append({"youtube_id": vid, "name": "Trailer"})
                            if len(found) >= 2:
                                break
            except Exception:
                continue
        return found

    def _fetch_related_titles(self, title_id: int, props: Dict[str, Any], t_raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        related_raw: List[Dict[str, Any]] = []

        # 1) Cerca nei props Inertia in tutte le chiavi note
        for cand in (
            props.get("related"),
            props.get("relatedTitles"),
            props.get("related_titles"),
            props.get("similar"),
            t_raw.get("related"),
            t_raw.get("related_titles"),
        ):
            if isinstance(cand, list) and cand:
                related_raw.extend(cand)
                break

        if not related_raw:
            sliders = props.get("sliders") or []
            if isinstance(sliders, list):
                preferred_sl = next(
                    (
                        s for s in sliders
                        if isinstance(s, dict)
                        and (s.get("titles") or s.get("data"))
                        and any(k in str(s.get("name") or s.get("label") or "").lower() for k in ("related", "correlat", "similar", "piacere"))
                    ),
                    None,
                )
                if preferred_sl is None:
                    preferred_sl = next((s for s in sliders if isinstance(s, dict) and (s.get("titles") or s.get("data"))), None)
                if preferred_sl:
                    related_raw.extend(preferred_sl.get("titles") or preferred_sl.get("data") or [])

        # 2) Prova gli endpoint API dedicati di StreamingCommunity
        if not related_raw:
            for ep in (
                f"{self.base_url()}/api/titles/{int(title_id)}/related",
                f"{self.base_url()}/it/api/titles/{int(title_id)}/related",
            ):
                try:
                    rr = self.session.get(ep, headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}, timeout=3.5)
                    if rr.status_code == 200:
                        js = rr.json()
                        if isinstance(js, list) and js:
                            related_raw.extend(js)
                            break
                        if isinstance(js, dict):
                            arr = js.get("titles") or js.get("related") or js.get("data")
                            if isinstance(arr, list) and arr:
                                related_raw.extend(arr)
                                break
                except Exception:
                    continue

        related: List[Dict[str, Any]] = []
        seen_rel = {int(title_id)}
        for r in related_raw:
            if not isinstance(r, dict) or not r.get("id"):
                continue
            try:
                rid = int(r["id"])
            except Exception:
                continue
            if rid in seen_rel:
                continue
            seen_rel.add(rid)
            related.append(self._serialize_title(r))
            if len(related) >= 18:
                break

        # 3) Fallback garantito tramite archivio StreamingCommunity per stesso tipo + primo genere
        if not related and hasattr(self, "get_archive"):
            media_type = str(t_raw.get("type") or "movie")
            raw_genres = t_raw.get("genres") or []
            genre_id = ""
            for g in raw_genres:
                if isinstance(g, dict) and (g.get("id") or g.get("name")):
                    genre_id = str(g.get("id") or g.get("name") or "").strip()
                    break
                if isinstance(g, str) and g.strip():
                    genre_id = g.strip()
                    break
            for g_arg in ([genre_id, ""] if genre_id else [""]):
                try:
                    arch = self.get_archive(media_type=media_type, genre=g_arg, limit=20)
                    for item in arch.get("titles") or []:
                        rid = int(item.get("id") or 0)
                        if rid and rid not in seen_rel:
                            seen_rel.add(rid)
                            related.append(item)
                            if len(related) >= 18:
                                break
                    if related:
                        break
                except Exception:
                    continue

        # 4) Ultimo fallback: titoli dello stesso tipo dalla home di StreamingCommunity
        if not related:
            media_type = str(t_raw.get("type") or "movie")
            try:
                hm = self.get_home()
                for sl in hm.get("sliders") or []:
                    for item in sl.get("titles") or []:
                        rid = int(item.get("id") or 0)
                        if rid and rid not in seen_rel and str(item.get("type") or "") == media_type:
                            seen_rel.add(rid)
                            related.append(item)
                            if len(related) >= 18:
                                break
                    if len(related) >= 18:
                        break
            except Exception:
                pass

        return related[:18]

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
        cast = self._extract_names_list(t_raw.get("main_actors") or t_raw.get("actors") or t_raw.get("cast"))
        directors = self._extract_names_list(t_raw.get("directors") or t_raw.get("creators"))
        countries = self._extract_names_list(t_raw.get("countries") or t_raw.get("country"))

        trailers = self._extract_trailers_from_payload(
            t_raw.get("trailers"),
            t_raw.get("trailer"),
            props.get("trailers"),
            props.get("trailer"),
            t_raw.get("videos"),
        )
        if not trailers:
            rel_year = ""
            m_yr = re.search(r"(\d{4})", str(t_raw.get("release_date") or t_raw.get("last_air_date") or ""))
            if m_yr:
                rel_year = m_yr.group(1)
            trailers = self._search_youtube_trailer_fallback(
                str(t_raw.get("name") or slug.replace("-", " ")),
                year=rel_year,
                is_tv=(str(t_raw.get("type") or "") == "tv"),
            )

        related = self._fetch_related_titles(title_id, props, t_raw)

        out = self._serialize_title(t_raw)
        out.update({
            "plot": str(t_raw.get("plot") or ""),
            "status": str(t_raw.get("status") or ""),
            "quality": str(t_raw.get("quality") or ""),
            "original_name": str(t_raw.get("original_name") or ""),
            "cast": cast,
            "directors": directors,
            "countries": countries,
            "trailers": trailers,
            "related": related[:24],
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
        except requests.RequestException:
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
            "domain": self._domain,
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
            rewritten = re.sub(
                r'URI="([^"]+)"',
                lambda m: f'URI="{_wrap(m.group(1))}"',
                line,
            )
            out_lines.append(rewritten)
        else:
            out_lines.append(_wrap(st))
    return "\n".join(out_lines) + "\n"