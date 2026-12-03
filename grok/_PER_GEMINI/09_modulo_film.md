# 09_modulo_film.md

## FILE: modules_src/movies_tv/adapter.py
```python
"""Entry point del modulo SCENA Film & Serie TV (StreamingCommunity)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from streaming_community import (  # type: ignore
    DomainUnreachableError,
    StreamNotFoundError,
    StreamingCommunityClient,
)


class MoviesTvModuleAdapter(StreamingCommunityClient):
    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.DomainUnreachableError = DomainUnreachableError
        self.StreamNotFoundError = StreamNotFoundError

    def health(self) -> dict:
        return {"ok": True, "engine": f"StreamingCommunity ({self.domain})"}

    def home(self) -> dict:
        return self.get_home()

    def details(self, media_id: str, slug: str = "", season: int | None = None) -> dict:
        return self.get_title_detail(int(media_id), slug, season=season)

    def resolve(self, media_id: str, extra: dict | None = None) -> dict:
        ex = extra or {}
        ep_id = int(ex["episodeId"]) if ex.get("episodeId") else None
        return self.extract_stream(int(media_id.split(":")[0]), episode_id=ep_id)


def create_adapter(ctx: Any) -> MoviesTvModuleAdapter:
    return MoviesTvModuleAdapter(ctx)
```

## FILE: modules_src/movies_tv/manifest.json
```json
{
  "id": "movies_tv",
  "name": "Film & Serie TV",
  "description": "Catalogo Film e Serie TV con auto-risoluzione dominio, stagioni/episodi e flussi HLS Full HD.",
  "icon": "icon.png",
  "category": "movies_tv",
  "version": "1.0.0",
  "min_core": "0.1.0",
  "watchparty_protocol": 1,
  "ui_page": "movies_tv",
  "entry": {
    "backend": "adapter.py"
  },
  "permissions": ["network", "proxy_hls", "local_storage", "watch_party"],
  "dependencies": ["requests", "urllib3"],
  "files": {},
  "changelog": "Modulo Film & Serie TV iniziale con diagnostica dominio/HLS."
}
```

## FILE: modules_src/movies_tv/streaming_community.py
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

from backend.config import load_local_config, save_local_config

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

## FILE: src/modules/movies-tv/hooks/moviesTvKeys.ts
```typescript
export const moviesTvKeys = {
  all: ['movies-tv'] as const,
  home: () => [...moviesTvKeys.all, 'home'] as const,
  upcoming: () => [...moviesTvKeys.all, 'upcoming'] as const,
  search: (query: string) => [...moviesTvKeys.all, 'search', query] as const,
} as const;
```

## FILE: src/modules/movies-tv/hooks/useMoviesTv.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { moviesTvKeys } from './moviesTvKeys';

export function useScHome(enabled = true) {
  return useQuery({
    queryKey: moviesTvKeys.home(),
    queryFn: () => scenaClient.getScHome(),
    enabled,
    staleTime: 180_000,
    retry: 0,
  });
}

export function useScUpcoming(enabled = true) {
  return useQuery({
    queryKey: moviesTvKeys.upcoming(),
    queryFn: () => scenaClient.getScUpcoming(),
    enabled,
    staleTime: 180_000,
    retry: 0,
  });
}

export function useScSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: moviesTvKeys.search(q),
    queryFn: () => scenaClient.searchSc(q),
    enabled: Boolean(q),
    staleTime: 120_000,
    retry: 0,
  });
}

export function useResolveScDomain() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => scenaClient.resolveScDomain(true),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: moviesTvKeys.all });
    },
  });
}
```

## FILE: src/modules/movies-tv/index.ts
```typescript
export { MoviesTvPage } from './pages/movies-tv-catalog';
export { moviesTvKeys } from './hooks/moviesTvKeys';
export { useScHome, useScUpcoming, useScSearch, useResolveScDomain } from './hooks/useMoviesTv';
export { useMoviesTvUiStore } from './stores/moviesTv.store';
export type { IMoviesTvUiState, MoviesTvTab } from './stores/moviesTv.store';
```

## FILE: src/modules/movies-tv/pages/movies-tv-catalog/index.ts
```typescript
export { MoviesTvPage } from './movies-tv-catalog';
```

## FILE: src/modules/movies-tv/pages/movies-tv-catalog/movies-tv-catalog.module.css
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

.domainTag {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.filterControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.tabBtn {
  height: 32px;
  padding: 0 12px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 500;
}

.tabBtn:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.tabBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.tabBtnActive:hover {
  color: var(--primary-color-text);
}

.select {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
  max-width: 240px;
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
```

## FILE: src/modules/movies-tv/pages/movies-tv-catalog/movies-tv-catalog.tsx
```tsx
import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ScenaApiException } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { PosterCard } from '@/shared/components/PosterCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { WatchHistorySection } from '@/shared/components/WatchHistorySection';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { IMovieTvTitle } from '@/shared/types/scena.types';
import { useResolveScDomain, useScHome, useScSearch, useScUpcoming } from '../../hooks/useMoviesTv';
import { useMoviesTvUiStore } from '../../stores/moviesTv.store';
import styles from './movies-tv-catalog.module.css';

type MediaKindFilter = 'all' | 'movie' | 'tv';

export function MoviesTvPage() {
  const navigate = useNavigate();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const activeTab = useMoviesTvUiStore((s) => s.activeTab);
  const setActiveTab = useMoviesTvUiStore((s) => s.setActiveTab);

  const [kindFilter, setKindFilter] = useState<MediaKindFilter>('all');
  const [selectedSlider, setSelectedSlider] = useState('');

  const isSearching = Boolean(committedSearch);
  const homeQuery = useScHome(!isSearching && activeTab === 'catalog');
  const upcomingQuery = useScUpcoming(!isSearching && activeTab === 'upcoming');
  const searchQuery = useScSearch(committedSearch);
  const resolveDomain = useResolveScDomain();
  const { data: moviesHistoryData } = useWatchHistory('movies_tv');

  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedMap = useMemo(
    () => new Map((bookmarksData?.items || []).map((b) => [b.id, b])),
    [bookmarksData?.items]
  );
  const savedIds = useMemo(() => new Set(savedMap.keys()), [savedMap]);

  const activeQuery = isSearching ? searchQuery : activeTab === 'upcoming' ? upcomingQuery : homeQuery;
  const activeDomain = homeQuery.data?.domain || upcomingQuery.data?.domain || searchQuery.data?.domain || '';

  const filterByKind = (titles: IMovieTvTitle[]) => {
    if (kindFilter === 'all') return titles;
    return titles.filter((t) => (kindFilter === 'tv' ? t.type === 'tv' : t.type !== 'tv'));
  };

  const allSliders = useMemo(
    () => (homeQuery.data?.sliders || []).filter((sl) => sl.titles.length > 0),
    [homeQuery.data?.sliders]
  );

  const visibleSliders = useMemo(() => {
    const base = selectedSlider
      ? allSliders.filter((sl) => (sl.name || sl.label) === selectedSlider)
      : allSliders;
    return base
      .map((sl) => ({ ...sl, titles: filterByKind(sl.titles) }))
      .filter((sl) => sl.titles.length > 0);
  }, [allSliders, selectedSlider, kindFilter]);

  const openTitle = (item: IMovieTvTitle) => {
    navigate(
      buildPlayerUrl({
        source: 'movies_tv',
        mediaId: String(item.id),
        slug: item.slug,
        mediaType: item.type,
        seasonNumber: item.type === 'tv' ? 1 : undefined,
        title: item.name,
        subtitle: item.type === 'tv' ? `Serie TV · ${item.seasons_count || 1} stagioni` : 'Film',
        coverUrl: item.poster_url,
      })
    );
  };

  const toggleBookmark = (item: IMovieTvTitle, isUpcoming = false) => {
    const id = `movies_tv:${item.id}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'movies_tv',
        media_id: String(item.id),
        slug: item.slug,
        title: item.name,
        aspect: '2:3',
        cover_url: item.poster_url,
        category: isUpcoming ? 'upcoming_movie' : item.type === 'tv' ? 'tv' : 'saved',
        is_upcoming: isUpcoming,
        track_releases: isUpcoming || item.type === 'tv',
        known_seasons: item.seasons_count || 0,
        extra: { type: item.type, seasonNumber: item.type === 'tv' ? 1 : undefined },
      });
    }
  };

  const toggleTrackTitle = (item: IMovieTvTitle, isUpcoming = false) => {
    const id = `movies_tv:${item.id}`;
    const existing = savedMap.get(id);
    const currentlyTracking = Boolean(existing?.track_releases);
    upsert.mutate({
      id,
      source: 'movies_tv',
      media_id: String(item.id),
      slug: item.slug,
      title: item.name,
      aspect: '2:3',
      cover_url: item.poster_url,
      category: isUpcoming ? 'upcoming_movie' : item.type === 'tv' ? 'tv' : 'saved',
      is_upcoming: isUpcoming,
      track_releases: !currentlyTracking,
      known_seasons: item.seasons_count || existing?.known_seasons || 0,
      extra: { ...(existing?.extra || {}), type: item.type, seasonNumber: item.type === 'tv' ? 1 : undefined },
    });
  };

  const apiErr = activeQuery.error instanceof ScenaApiException ? activeQuery.error : null;

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <div>
          <h1>{isSearching ? `Film & Serie TV · «${committedSearch}»` : 'Film & Serie TV'}</h1>
          {activeDomain ? <span className={styles.domainTag}>Dominio attivo: {activeDomain}</span> : null}
        </div>

        <div className={styles.filterControls}>
          <div className={styles.tabs}>
            {(['all', 'movie', 'tv'] as const).map((k) => (
              <button
                key={k}
                type="button"
                className={`${styles.tabBtn} ${kindFilter === k ? styles.tabBtnActive : ''}`}
                onClick={() => setKindFilter(k)}
              >
                {k === 'all' ? 'Tutti' : k === 'movie' ? 'Film' : 'Serie TV'}
              </button>
            ))}
          </div>

          {!isSearching && activeTab === 'catalog' && allSliders.length > 0 ? (
            <select
              className={styles.select}
              aria-label="Filtra categoria catalogo"
              value={selectedSlider}
              onChange={(e) => setSelectedSlider(e.target.value)}
            >
              <option value="">Tutte le categorie ({allSliders.length})</option>
              {allSliders.map((sl) => (
                <option key={sl.name || sl.label} value={sl.name || sl.label}>
                  {sl.label || sl.name}
                </option>
              ))}
            </select>
          ) : null}

          {isSearching ? (
            <button type="button" className="sc-btn-link" onClick={clearSearch}>
              Pulisci ricerca
            </button>
          ) : (
            <div className={styles.tabs} role="tablist" aria-label="Vista Film e Serie TV">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'catalog'}
                className={`${styles.tabBtn} ${activeTab === 'catalog' ? styles.tabBtnActive : ''}`}
                onClick={() => setActiveTab('catalog')}
              >
                Catalogo
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'upcoming'}
                className={`${styles.tabBtn} ${activeTab === 'upcoming' ? styles.tabBtnActive : ''}`}
                onClick={() => setActiveTab('upcoming')}
              >
                In uscita
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'history'}
                className={`${styles.tabBtn} ${activeTab === 'history' ? styles.tabBtnActive : ''}`}
                onClick={() => setActiveTab('history')}
              >
                Cronologia
                {(moviesHistoryData?.items?.length || 0) > 0
                  ? ` (${moviesHistoryData?.items?.length})`
                  : ''}
              </button>
            </div>
          )}
        </div>
      </div>

      {!isSearching && activeTab === 'history' ? (
        <WatchHistorySection
          source="movies_tv"
          title="Cronologia Film & Serie TV"
          aspect="2:3"
          emptyDetail="Ogni film ed episodio di serie TV che guarderai verrà salvato qui con stagione, episodio e minutaggio."
        />
      ) : activeQuery.error ? (
        apiErr?.code === 'DOMAIN_UNREACHABLE' ? (
          <ErrorCard
            variant="domain_unreachable"
            title="Dominio non raggiungibile"
            detail={apiErr.message}
            urlHint={String(apiErr.details?.domain || activeDomain || 'streamingcommunity')}
            primaryLabel="Aggiorna dominio da Telegram"
            onPrimary={() => resolveDomain.mutate()}
            primaryLoading={resolveDomain.isPending}
            secondaryLabel="Imposta dominio manualmente"
            onSecondary={() => navigate('/settings')}
            secondaryAsLink
          />
        ) : (
          <ErrorCard
            variant="offline"
            title="Catalogo non disponibile"
            detail={activeQuery.error instanceof Error ? activeQuery.error.message : 'Connessione assente.'}
            primaryLabel="Riprova"
            onPrimary={() => activeQuery.refetch()}
          />
        )
      ) : activeQuery.isLoading ? (
        <SkeletonGrid variant="poster" count={14} />
      ) : isSearching ? (
        filterByKind(searchQuery.data?.titles || []).length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessun risultato per «${committedSearch}»`}
            detail="Nessun film o serie TV trovato per i filtri selezionati."
            primaryLabel="Pulisci ricerca"
            onPrimary={clearSearch}
          />
        ) : (
          <div className={styles.grid}>
            {filterByKind(searchQuery.data?.titles || []).map((t) => {
              const bid = `movies_tv:${t.id}`;
              return (
                <PosterCard
                  key={t.id}
                  title={t.name}
                  meta={t.type === 'tv' ? `Serie TV · ${t.seasons_count || 1} st.` : 'Film'}
                  posterUrl={t.poster_url}
                  badgeText={t.sub_ita ? 'SUB ITA' : undefined}
                  isBookmarked={savedIds.has(bid)}
                  isTracking={Boolean(savedMap.get(bid)?.track_releases)}
                  trackTitle={t.type === 'tv' ? 'Segui nuovi episodi in Bookmark' : 'Segui uscita in Bookmark'}
                  onOpen={() => openTitle(t)}
                  onToggleBookmark={() => toggleBookmark(t, false)}
                  onToggleTrack={() => toggleTrackTitle(t, false)}
                />
              );
            })}
          </div>
        )
      ) : activeTab === 'upcoming' ? (
        <div className={styles.grid}>
          {filterByKind(upcomingQuery.data?.titles || []).map((t) => {
            const bid = `movies_tv:${t.id}`;
            return (
              <PosterCard
                key={t.id}
                title={t.name}
                meta={t.last_air_date || (t.type === 'tv' ? 'Serie TV' : 'Film')}
                posterUrl={t.poster_url}
                badgeText="IN USCITA"
                isUpcoming
                isBookmarked={savedIds.has(bid)}
                isTracking={Boolean(savedMap.get(bid)?.track_releases)}
                trackTitle="Avvisami in Bookmark appena esce"
                onOpen={() => openTitle(t)}
                onToggleBookmark={() => toggleBookmark(t, true)}
                onToggleTrack={() => toggleTrackTitle(t, true)}
              />
            );
          })}
        </div>
      ) : (
        visibleSliders.map((slider) => (
          <section key={slider.name || slider.label} className={styles.section}>
            <h2>{slider.label || slider.name}</h2>
            <div className={styles.grid}>
              {slider.titles.slice(0, 24).map((t) => {
                const bid = `movies_tv:${t.id}`;
                return (
                  <PosterCard
                    key={`${slider.name}-${t.id}`}
                    title={t.name}
                    meta={t.type === 'tv' ? `Serie TV · ${t.seasons_count || 1} st.` : 'Film'}
                    posterUrl={t.poster_url}
                    badgeText={t.sub_ita ? 'SUB ITA' : undefined}
                    isBookmarked={savedIds.has(bid)}
                    isTracking={Boolean(savedMap.get(bid)?.track_releases)}
                    trackTitle={t.type === 'tv' ? 'Segui nuovi episodi in Bookmark' : 'Segui uscita in Bookmark'}
                    onOpen={() => openTitle(t)}
                    onToggleBookmark={() => toggleBookmark(t, false)}
                    onToggleTrack={t.type === 'tv' ? () => toggleTrackTitle(t, false) : undefined}
                  />
                );
              })}
            </div>
          </section>
        ))
      )}
    </div>
  );
}
```

## FILE: src/modules/movies-tv/pages/movies-tv-catalog/README.md
```markdown
# Page: `movies-tv-catalog`

- **Route:** `/movies-tv`
- **Deps:** `useScHome`, `useScUpcoming`, `useScSearch`, `useResolveScDomain`, `PosterCard`, `buildPlayerUrl`
```

## FILE: src/modules/movies-tv/README.md
```markdown
# Module: `movies-tv`

- **Owns:** Catalogo Film, Serie TV e Prossime Uscite da StreamingCommunity con auto-risoluzione dominio Telegram e gestione errore `DOMAIN_UNREACHABLE`.
- **Routes:** `/movies-tv`
- **Data deps:** `/api/v1/sc/home`, `/api/v1/sc/upcoming`, `/api/v1/sc/search`, `/api/v1/sc/domain`
```

## FILE: src/modules/movies-tv/stores/moviesTv.store.ts
```typescript
import { create } from 'zustand';

export type MoviesTvTab = 'catalog' | 'upcoming' | 'history';

export interface IMoviesTvUiState {
  activeTab: MoviesTvTab;
  setActiveTab: (tab: MoviesTvTab) => void;
  reset: () => void;
}

export const useMoviesTvUiStore = create<IMoviesTvUiState>()((set) => ({
  activeTab: 'catalog',
  setActiveTab: (activeTab) => set({ activeTab }),
  reset: () => set({ activeTab: 'catalog' }),
}));
```

