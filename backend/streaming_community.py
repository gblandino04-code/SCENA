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
            "cover_url": self._build_image_url(imgs, ("cover", "background", "cover_mobile", "poster")),
            "backdrop_url": self._build_image_url(imgs, ("background", "cover", "cover_mobile", "poster")),
            "logo_url": self._build_exact_image_url(imgs, ("logo",)),
            "views": int(raw.get("views") or 0),
            "runtime": int(raw.get("runtime") or 0),
            "age": raw.get("age"),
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
