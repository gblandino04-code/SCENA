import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BookOpen, ChevronLeft, ChevronRight, Trash2, X } from 'lucide-react';
import { useQueries, useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { resolveModuleIcon, resolveModuleRoute, useStoreOverview } from '@/modules/store';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { AppSourceIcon } from '@/shared/components/AppSourceIcon';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import type { IBookmarkItem, IInstalledModule, IWatchHistoryItem, ScenaSource } from '@/shared/types/scena.types';
import { formatDuration, getSourceLabel } from '@/shared/utils/format';
import { isElectronDesktop } from '@/shared/utils/platformBridge';
import { DesktopHomeDashboard } from '../../components/DesktopHomeDashboard';
import styles from './home-dashboard.module.css';

interface IAppCardMeta {
  order: number;
  label: string;
  desc: string;
  route: string;
  iconPath: string;
}

const APP_CARDS_META: Record<string, IAppCardMeta> = {
  anime: {
    order: 0,
    label: 'Anime',
    desc: 'Anime, nuove uscite e stagioni',
    route: '/anime',
    iconPath: './app-icons/anime.png?v=3',
  },
  sport: {
    order: 1,
    label: 'Sport',
    desc: 'Partite, competizioni e dirette live',
    route: '/sport',
    iconPath: './app-icons/sport.png?v=3',
  },
  movies_tv: {
    order: 2,
    label: 'Film & Serie TV',
    desc: 'Film, serie TV e intrattenimento',
    route: '/movies-tv',
    iconPath: './app-icons/movies_tv.png?v=3',
  },
  twitch: {
    order: 3,
    label: 'Twitch',
    desc: 'Live streaming, chat e VOD',
    route: '/twitch',
    iconPath: './app-icons/twitch.png?v=3',
  },
  youtube: {
    order: 4,
    label: 'YouTube',
    desc: 'Video, canali e dirette',
    route: '/youtube',
    iconPath: './app-icons/youtube.png?v=3',
  },
  manga: {
    order: 5,
    label: 'Manga',
    desc: 'Manga, manhwa e manhua da browser con tracking',
    route: '/manga',
    iconPath: './app-icons/manga.png?v=6',
  },
};

/** Quante card Twitch (live/VOD) di «La tua attività» ricevono la copertina aggiornata dal backend. */
const TWITCH_FRESH_COVERS_MAX = 10;
/** Quante serie lette compaiono al massimo in «La tua attività». */
const MANGA_ACTIVITY_MAX = 12;

interface IContinueCardItem {
  key: string;
  source: ScenaSource;
  mediaId: string;
  titleIdNum: number;
  slug: string;
  title: string;
  subtitle: string;
  coverUrl: string;
  isEpisodic: boolean;
  isTv: boolean;
  seasonNumber?: number;
  episodeNumber?: number;
  episodeId?: number;
  lang?: string;
  vodId?: string;
  /** Login del canale Twitch (per recuperare anteprima live o miniatura VOD aggiornata). */
  channel?: string;
  /** Manga: indirizzo del capitolo da riaprire nel reader. */
  mangaUrl?: string;
  /** Manga: capitolo letto e percentuale di lettura (0–100). */
  mangaChapter?: string;
  readPct?: number;
  /** Copertine verticali (manga): mostrate intere su sfondo sfocato. */
  posterCover?: boolean;
  progressSec: number;
  durationSec: number;
  unseenEpisodes: number;
  updatedAt: number;
}

function toTimestampSec(raw: number | undefined): number {
  const n = Number(raw || 0);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return n > 1e12 ? Math.floor(n / 1000) : Math.floor(n);
}

function isoToTimestampSec(raw: unknown): number {
  if (typeof raw === 'number') return toTimestampSec(raw);
  const ms = Date.parse(String(raw || ''));
  return Number.isFinite(ms) && ms > 0 ? Math.floor(ms / 1000) : 0;
}

/** Anteprime Twitch «temporanee» che, a live finita, diventano il riquadro grigio con la telecamera. */
function isTwitchTempPreview(url: string): boolean {
  return /previews-ttv\/live_user_|404_preview|404_processing|\/_404\//i.test(url || '');
}

function getHistoryCanonicalKey(item: IWatchHistoryItem): string {
  if (item.source === 'anime') {
    return `anime:${item.slug || item.media_id.split(':')[0]}`;
  }
  if (item.source === 'movies_tv') {
    return `movies_tv:${item.media_id.split(':')[0]}`;
  }
  if (item.source === 'twitch' && item.vod_id) {
    return `twitch:vod:${item.vod_id}`;
  }
  return `${item.source}:${item.media_id}`;
}

function isBookmarkTv(bm: IBookmarkItem): boolean {
  if (bm.source !== 'movies_tv') return false;
  return (
    bm.category === 'tv' ||
    String(bm.extra?.type || '').toLowerCase() === 'tv' ||
    (bm.seasons_info?.length || 0) > 0 ||
    (bm.known_seasons || 0) > 0 ||
    Boolean(bm.current_episode)
  );
}

function isHistoryTv(item: IWatchHistoryItem): boolean {
  if (item.source !== 'movies_tv') return false;
  return (
    item.media_type === 'tv' ||
    item.kind === 'episode' ||
    Boolean(item.season_number || item.episode_number || item.episode_id)
  );
}

const HOME_DISMISSED_KEY = 'scena_home_dismissed_continue_v1';

function readDismissedContinueMap(): Record<string, number> {
  try {
    const raw = window.localStorage.getItem(HOME_DISMISSED_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, number>) : {};
  } catch {
    return {};
  }
}

function parseFootballTeams(rawTitle: string): [string, string] | null {
  const clean = String(rawTitle || '')
    .replace(/\s*\([^)]*\)\s*/g, ' ')
    .replace(/\s*\[[^\]]*\]\s*/g, ' ')
    .trim();
  const m = clean.match(/^(.{2,28}?)\s+(?:vs\.?|v\.?)\s+(.{2,28})$/i);
  if (m) return [m[1].trim(), m[2].trim()];
  const mDash = clean.match(/^(.{2,24}?)\s+[-–—]\s+(.{2,24})$/);
  if (mDash && !/^(serie|champions|europa|coppa|premier|liga|bundesliga|ligue|sky|dazn)/i.test(mDash[1])) {
    return [mDash[1].trim(), mDash[2].trim()];
  }
  return null;
}

function SportMatchThumb({ title, subtitle }: { title: string; subtitle?: string }) {
  const teams = parseFootballTeams(title);
  return (
    <div className={styles.sportPitchThumb} aria-hidden="true">
      <svg className={styles.sportPitchLines} viewBox="0 0 320 180" preserveAspectRatio="none">
        <rect x="12" y="12" width="296" height="156" rx="4" fill="none" stroke="rgba(255,255,255,0.16)" strokeWidth="1.4" />
        <line x1="160" y1="12" x2="160" y2="168" stroke="rgba(255,255,255,0.16)" strokeWidth="1.4" />
        <circle cx="160" cy="90" r="28" fill="none" stroke="rgba(255,255,255,0.16)" strokeWidth="1.4" />
        <circle cx="160" cy="90" r="2.5" fill="rgba(255,255,255,0.28)" />
        <rect x="12" y="48" width="38" height="84" fill="none" stroke="rgba(255,255,255,0.14)" strokeWidth="1.2" />
        <rect x="270" y="48" width="38" height="84" fill="none" stroke="rgba(255,255,255,0.14)" strokeWidth="1.2" />
      </svg>

      {teams ? (
        <div className={styles.sportMatchVsRow}>
          <span className={styles.sportTeamPill}>{teams[0]}</span>
          <span className={styles.sportVsBadge}>VS</span>
          <span className={styles.sportTeamPill}>{teams[1]}</span>
        </div>
      ) : (
        <div className={styles.sportCenterEmblem}>
          <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="12" cy="12" r="10" />
            <polygon points="12 7 16 10 14.5 14.5 9.5 14.5 8 10" />
            <line x1="12" y1="2" x2="12" y2="7" />
            <line x1="21.5" y1="9" x2="16" y2="10" />
            <line x1="18" y1="20" x2="14.5" y2="14.5" />
            <line x1="6" y1="20" x2="9.5" y2="14.5" />
            <line x1="2.5" y1="9" x2="8" y2="10" />
          </svg>
          <span className={styles.sportMatchSub}>{subtitle || 'Diretta Calcio'}</span>
        </div>
      )}
    </div>
  );
}

export function HomePage() {
  if (isElectronDesktop()) {
    return <DesktopHomeDashboard />;
  }
  return <MobileHomePage />;
}

function MobileHomePage() {
  const navigate = useNavigate();
  const { data: storeOverview } = useStoreOverview();
  const { data: bookmarksData } = useBookmarks();
  const { data: historyData } = useWatchHistory('');
  const [brokenThumbs, setBrokenThumbs] = useState<Record<string, boolean>>({});
  const [dismissedMap, setDismissedMap] = useState<Record<string, number>>(() => readDismissedContinueMap());

  const isMangaInstalled = Boolean(
    storeOverview?.installed?.some((m) => m.id === 'manga' || m.ui_page === 'manga')
  );

  // Cronologia di lettura Manga (stessa query della pagina Manga, quindi condivisa in cache)
  const { data: mangaOverview } = useQuery({
    queryKey: ['manga', 'overview'],
    queryFn: () => scenaClient.getMangaOverview(),
    enabled: isMangaInstalled,
    staleTime: 30_000,
  });

  const mangaActivityItems = useMemo<IContinueCardItem[]>(() => {
    if (!mangaOverview) return [];
    const coverBySeries = new Map<string, string>();
    for (const e of [
      ...(mangaOverview.library || []),
      ...(mangaOverview.ongoing_series || []),
      ...(mangaOverview.completed_series || []),
    ]) {
      if (e.series?.id && e.series.cover_url) coverBySeries.set(e.series.id, e.series.cover_url);
    }
    const sorted = [...(mangaOverview.history || [])].sort((a, b) =>
      String(b.visited_at).localeCompare(String(a.visited_at))
    );
    const seen = new Set<string>();
    const out: IContinueCardItem[] = [];
    for (const h of sorted) {
      const groupKey = h.series_id || h.url;
      if (!groupKey || seen.has(groupKey)) continue;
      seen.add(groupKey);
      out.push({
        key: `manga:${groupKey}`,
        source: 'manga',
        mediaId: h.url,
        titleIdNum: 0,
        slug: '',
        title: h.series_title || 'Manga',
        subtitle: h.site_name || '',
        coverUrl: (h.series_id && coverBySeries.get(h.series_id)) || '',
        isEpisodic: false,
        isTv: false,
        mangaUrl: h.url,
        mangaChapter: h.chapter_text || '',
        readPct: Math.max(0, Math.min(100, Math.round((Number(h.ratio) || 0) * 100))),
        posterCover: true,
        progressSec: 0,
        durationSec: 0,
        unseenEpisodes: 0,
        updatedAt: isoToTimestampSec(h.visited_at),
      });
      if (out.length >= MANGA_ACTIVITY_MAX) break;
    }
    return out;
  }, [mangaOverview]);

  const handleDismissContinue = (item: IContinueCardItem) => {
    const dismissTs = Math.max(item.updatedAt, Math.floor(Date.now() / 1000));
    setDismissedMap((prev) => {
      const next = { ...prev, [item.key]: dismissTs };
      try {
        window.localStorage.setItem(HOME_DISMISSED_KEY, JSON.stringify(next));
      } catch {
        // ignora errori storage
      }
      return next;
    });
  };

  const handleClearAllContinue = () => {
    const nowTs = Math.floor(Date.now() / 1000);
    setDismissedMap((prev) => {
      const next = { ...prev };
      for (const item of continueItems) {
        next[item.key] = Math.max(item.updatedAt, nowTs);
      }
      try {
        window.localStorage.setItem(HOME_DISMISSED_KEY, JSON.stringify(next));
      } catch {
        // ignora errori storage
      }
      return next;
    });
  };

  const installedApps = useMemo(() => {
    const raw = [...(storeOverview?.installed || [])];
    return raw.sort((a, b) => {
      const oa = APP_CARDS_META[a.id]?.order ?? 99;
      const ob = APP_CARDS_META[b.id]?.order ?? 99;
      if (oa !== ob) return oa - ob;
      return a.name.localeCompare(b.name);
    });
  }, [storeOverview?.installed]);

  // Deduplica «La tua attività»: 1 sola card per serie/contenuto, privilegiando sempre il Bookmark (salvataggio piu recente)
  const continueItems = useMemo<IContinueCardItem[]>(() => {
    const historyByKey = new Map<string, IWatchHistoryItem>();
    for (const h of historyData?.items || []) {
      // Le letture Manga arrivano dalla cronologia del modulo Manga (con copertina e capitolo), non dal player
      if (h.source === 'manga') continue;
      const key = getHistoryCanonicalKey(h);
      const prev = historyByKey.get(key);
      if (!prev || toTimestampSec(h.watched_at) > toTimestampSec(prev.watched_at)) {
        historyByKey.set(key, h);
      }
    }

    const resultByKey = new Map<string, IContinueCardItem>();
    const skippedWatchedKeys = new Set<string>();

    // 1) Prima passa dai Bookmark: per serie TV e anime (e contenuti salvati), il Bookmark e la fonte unica senza doppioni
    for (const bm of bookmarksData?.items || []) {
      if (bm.source === 'manga') continue;
      const key = bm.id;
      const hist = historyByKey.get(key);
      const isTv = isBookmarkTv(bm) || Boolean(hist && isHistoryTv(hist));
      const isEpisodic = bm.source === 'anime' || isTv;
      const unseen =
        typeof bm.unseen_episodes === 'number'
          ? Math.max(0, bm.unseen_episodes)
          : Math.max(0, (bm.known_episodes || 0) - (bm.watched_episodes || 0));

      const bmTs = toTimestampSec(bm.updated_at || bm.created_at);
      const histTs = toTimestampSec(hist?.watched_at);

      // Se il bookmark e gia marcato Visto e non ha nuovi episodi, non riproporlo in «La tua attività»
      if (bm.watched_state === 'watched' && unseen === 0) {
        skippedWatchedKeys.add(key);
        continue;
      }

      const hasBookmarkProgress =
        bm.progress_sec > 3 ||
        Boolean(bm.current_episode) ||
        (bm.watched_episodes || 0) > 0 ||
        unseen > 0;

      if (!hasBookmarkProgress && !hist) {
        continue;
      }

      const extra = bm.extra || {};
      const curEp = bm.current_episode;
      const seasonNum = isTv
        ? curEp?.season || bm.tracked_season || Number(extra.seasonNumber || 0) || hist?.season_number || 1
        : undefined;

      // Se ci sono episodi non visti e nessun progresso parziale su un episodio in corso, mostra il prossimo episodio da vedere
      let epNum: number | undefined;
      let epId: number | undefined;
      let progressSec = bm.progress_sec || 0;
      let durationSec = bm.duration_sec || 0;

      if (isEpisodic) {
        const watchedEps = Math.max(0, bm.watched_episodes || 0);
        const knownEps = Math.max(0, bm.known_episodes || 0);
        const nextUnseenEp =
          knownEps > 0
            ? watchedEps < knownEps
              ? watchedEps + 1
              : knownEps
            : watchedEps > 0
              ? watchedEps + 1
              : 1;

        // Punta sempre all'episodio successivo a quelli visti, ripristinando il minutaggio salvato per quell'episodio
        epNum = nextUnseenEp;
        const epKey = `s${seasonNum || 1}:e${epNum}`;
        const epProg = bm.episode_progress?.[epKey];
        const isCurSame =
          curEp &&
          (curEp.season || seasonNum || 1) === (seasonNum || 1) &&
          curEp.episode === epNum;
        if (epProg && !epProg.completed && epProg.progress_sec > 3) {
          progressSec = epProg.progress_sec;
          durationSec = epProg.duration_sec || durationSec;
        } else if (isCurSame && bm.progress_sec > 3) {
          progressSec = bm.progress_sec;
        } else {
          progressSec = 0;
        }
        if (isCurSame && curEp?.episode_id) {
          epId = curEp.episode_id;
        } else if (
          Number(extra.seasonNumber || seasonNum || 1) === (seasonNum || 1) &&
          Number(extra.episodeNumber || 0) === epNum &&
          extra.episodeId
        ) {
          epId = Number(extra.episodeId);
        }
      } else if (hist && histTs > bmTs && hist.progress_sec > 3) {
        progressSec = hist.progress_sec;
        durationSec = hist.duration_sec || durationSec;
      }

      const baseMediaId = bm.media_id.split(':')[0];
      const titleIdNum = bm.source === 'movies_tv' ? Number(baseMediaId) || 0 : 0;
      const slug = bm.slug || hist?.slug || '';
      const mediaId =
        bm.source === 'anime' && epNum
          ? `${slug || baseMediaId}:${epNum}`
          : bm.media_id;
      const vodId = (extra.vodId ? String(extra.vodId) : undefined) || hist?.vod_id;
      const channel =
        bm.source === 'twitch'
          ? bm.twitch_login ||
            (extra.twitch_login ? String(extra.twitch_login) : '') ||
            hist?.channel ||
            (!vodId ? bm.media_id : '') ||
            undefined
          : undefined;

      resultByKey.set(key, {
        key,
        source: bm.source,
        mediaId,
        titleIdNum,
        slug,
        title: bm.title,
        subtitle: hist?.subtitle || bm.progress_label || '',
        coverUrl: bm.cover_url || hist?.cover_url || '',
        isEpisodic,
        isTv,
        seasonNumber: seasonNum,
        episodeNumber: epNum,
        episodeId: epId,
        lang: (extra.lang ? String(extra.lang) : undefined) || hist?.lang,
        vodId,
        channel,
        progressSec,
        durationSec,
        unseenEpisodes: isEpisodic ? unseen : 0,
        updatedAt: Math.max(bmTs, histTs),
      });
    }

    // 2) Aggiungi i contenuti dalla cronologia NON presenti nei Bookmark (sempre deduplicati 1 volta sola)
    for (const [key, h] of historyByKey.entries()) {
      if (resultByKey.has(key) || skippedWatchedKeys.has(key)) continue;
      const isTv = isHistoryTv(h);
      const isEpisodic = h.source === 'anime' || isTv;
      const baseMediaId = h.media_id.split(':')[0];
      const titleIdNum = h.source === 'movies_tv' ? Number(baseMediaId) || 0 : 0;
      const channel =
        h.source === 'twitch' ? h.channel || (!h.vod_id ? h.media_id : '') || undefined : undefined;

      resultByKey.set(key, {
        key,
        source: h.source,
        mediaId: h.media_id,
        titleIdNum,
        slug: h.slug || '',
        title: h.title,
        subtitle: h.subtitle || '',
        coverUrl: h.cover_url || '',
        isEpisodic,
        isTv,
        seasonNumber: isTv ? h.season_number || 1 : undefined,
        episodeNumber: isEpisodic ? h.episode_number || undefined : undefined,
        episodeId: isTv ? h.episode_id || undefined : undefined,
        lang: h.lang,
        vodId: h.vod_id,
        channel,
        progressSec: h.progress_sec || 0,
        durationSec: h.duration_sec || 0,
        unseenEpisodes: 0,
        updatedAt: toTimestampSec(h.watched_at),
      });
    }

    // 3) Letture Manga (1 card per serie, ultimo capitolo aperto)
    for (const m of mangaActivityItems) {
      if (!resultByKey.has(m.key)) resultByKey.set(m.key, m);
    }

    return [...resultByKey.values()]
      .filter((it) => {
        const dismissedTs = dismissedMap[it.key];
        return !dismissedTs || it.updatedAt > dismissedTs;
      })
      .sort((a, b) => b.updatedAt - a.updatedAt)
      ;
  }, [bookmarksData?.items, historyData?.items, dismissedMap, mangaActivityItems]);

  // Copertine reali per le prime card Twitch (live o VOD): anteprima live attuale se il canale e in onda,
  // altrimenti la miniatura del VOD (personalizzata dal creator o automatica). Evita il riquadro grigio
  // con la telecamera che Twitch restituisce quando l'anteprima temporanea della live non esiste piu.
  const twitchCoverTargets = useMemo(
    () =>
      continueItems
        .filter((it) => it.source === 'twitch')
        .slice(0, TWITCH_FRESH_COVERS_MAX)
        .map((it) => ({ key: it.key, login: it.channel || '', vod_id: it.vodId || '' }))
        .filter((t) => Boolean(t.login || t.vod_id)),
    [continueItems]
  );

  const { data: twitchCoversData } = useQuery({
    queryKey: ['home', 'twitch-covers', twitchCoverTargets.map((t) => `${t.key}|${t.login}|${t.vod_id}`).join(',')],
    queryFn: () => scenaClient.getTwitchCovers(twitchCoverTargets),
    enabled: twitchCoverTargets.length > 0,
    staleTime: 120_000,
    refetchInterval: 300_000,
    retry: 1,
  });
  const twitchCovers = twitchCoversData?.covers || {};

  // Recupera i dettagli della stagione corrente per le Serie TV in «La tua attività» (per usare l'anteprima reale dell'episodio!)
  const tvItemsToFetch = useMemo(
    () => continueItems.filter((it) => it.isTv && it.titleIdNum > 0 && Boolean(it.slug)),
    [continueItems]
  );

  const tvDetailQueries = useQueries({
    queries: tvItemsToFetch.map((it) => ({
      queryKey: ['movies-tv', 'detail', it.titleIdNum, it.slug, it.seasonNumber ?? 1] as const,
      queryFn: () => scenaClient.getScTitleDetail(it.titleIdNum, it.slug, it.seasonNumber ?? 1),
      staleTime: 300_000,
      retry: 0,
    })),
  });

  const episodeThumbByKey = useMemo(() => {
    const map = new Map<string, string>();
    tvItemsToFetch.forEach((it, idx) => {
      const episodes = tvDetailQueries[idx]?.data?.title?.episodes || [];
      if (episodes.length === 0) return;
      const match =
        (it.episodeId ? episodes.find((e) => e.id === it.episodeId) : undefined) ||
        (it.episodeNumber ? episodes.find((e) => e.number === it.episodeNumber) : undefined) ||
        episodes[0];
      if (match?.thumbnail_url) {
        map.set(it.key, match.thumbnail_url);
      }
    });
    return map;
  }, [tvItemsToFetch, tvDetailQueries]);

  const handleOpenApp = (mod: IInstalledModule) => {
    const route = resolveModuleRoute(mod) || APP_CARDS_META[mod.id]?.route || '/';
    navigate(route);
  };

  const resumeScrollRef = useRef<HTMLDivElement | null>(null);
  const [canScrollResumeLeft, setCanScrollResumeLeft] = useState(false);
  const [canScrollResumeRight, setCanScrollResumeRight] = useState(false);

  const updateResumeScrollState = useCallback(() => {
    const el = resumeScrollRef.current;
    if (!el) return;
    setCanScrollResumeLeft(el.scrollLeft > 4);
    setCanScrollResumeRight(el.scrollLeft + el.clientWidth < el.scrollWidth - 4);
  }, []);

  useEffect(() => {
    updateResumeScrollState();
    window.addEventListener('resize', updateResumeScrollState);
    return () => window.removeEventListener('resize', updateResumeScrollState);
  }, [continueItems.length, updateResumeScrollState]);

  const scrollResumeBy = (direction: -1 | 1) => {
    const el = resumeScrollRef.current;
    if (!el) return;
    const step = Math.max(280, Math.round(el.clientWidth * 0.75));
    el.scrollBy({ left: direction * step, behavior: 'smooth' });
  };

  const handleResumeCard = (item: IContinueCardItem) => {
    if (item.source === 'manga') {
      navigate(item.mangaUrl ? `/manga?open=${encodeURIComponent(item.mangaUrl)}` : '/manga');
      return;
    }
    navigate(
      buildPlayerUrl({
        source: item.source,
        mediaId: item.mediaId,
        title: item.title,
        subtitle: item.subtitle,
        coverUrl: item.coverUrl,
        slug: item.slug || undefined,
        mediaType: item.isTv ? 'tv' : item.source === 'movies_tv' ? 'movie' : undefined,
        seasonNumber: item.isTv ? item.seasonNumber : undefined,
        episodeId: item.isTv ? item.episodeId : undefined,
        episodeNumber: item.isEpisodic ? item.episodeNumber : undefined,
        lang: item.lang,
        vodId: item.vodId,
        startPosSec: item.progressSec > 3 ? item.progressSec : undefined,
      })
    );
  };

  return (
    <div className={styles.page}>
      <section className={styles.section} aria-label="Le tue app">
        <div className={styles.sectionHeader}>
          <h1 className={styles.sectionTitle}>Le tue app</h1>
        </div>

        {installedApps.length === 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 12 }}>
            <p className={styles.emptyNote} style={{ margin: 0 }}>
              Nessuna app installata sul dispositivo. Apri lo Store per scaricare YouTube, Twitch, Anime, Film &amp; Serie TV e Sport.
            </p>
            <button type="button" className="sc-btn-primary" onClick={() => navigate('/store')}>
              Apri lo Store
            </button>
          </div>
        ) : (
          <div className={styles.appsGrid}>
            {installedApps.map((mod) => {
              const meta = APP_CARDS_META[mod.id];
              const iconSrc = meta ? meta.iconPath : resolveModuleIcon(mod.id, true);
              return (
                <button
                  key={mod.id}
                  type="button"
                  className={styles.appCard}
                  onClick={() => handleOpenApp(mod)}
                >
                  <div className={styles.appIconFrame}>
                    <img
                      className={styles.appIconImg}
                      src={iconSrc}
                      alt={mod.name}
                      onError={(e) => {
                        const img = e.currentTarget;
                        if (!img.dataset.fallbackUsed) {
                          img.dataset.fallbackUsed = '1';
                          img.src = resolveModuleIcon(mod.id, true);
                        }
                      }}
                    />
                  </div>
                  <div className={styles.appMeta}>
                    <span className={styles.appName}>{mod.name || meta?.label || mod.id}</span>
                    <span className={styles.appDesc}>{meta?.desc || mod.description}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </section>

      {continueItems.length > 0 ? (
        <section className={styles.section} aria-label="La tua attività">
          <div className={styles.sectionHeader}>
            <div className={styles.sectionTitleGroup}>
              <h2 className={styles.sectionTitle}>La tua attività</h2>
              <button
                type="button"
                className={styles.clearContinueBtn}
                onClick={handleClearAllContinue}
                title="Pulisci tutti i contenuti da La tua attività (restano nei Bookmark e nella cronologia Manga)"
                aria-label="Pulisci La tua attività"
              >
                <Trash2 size={13} strokeWidth={2} />
                <span>Pulisci</span>
              </button>
            </div>
          </div>

          <div className={styles.resumeCarouselWrap}>
            {canScrollResumeLeft ? (
              <button
                type="button"
                className={`${styles.resumeArrowBtn} ${styles.resumeArrowLeft}`}
                onClick={() => scrollResumeBy(-1)}
                aria-label="Scorri a sinistra"
                title="Scorri a sinistra"
              >
                <ChevronLeft size={20} strokeWidth={2} />
              </button>
            ) : null}

            <div
              ref={resumeScrollRef}
              className={styles.resumeGrid}
              onScroll={updateResumeScrollState}
            >
            {continueItems.map((item) => {
              const isManga = item.source === 'manga';
              const sourceLabel = isManga ? 'Manga' : getSourceLabel(item.source);
              const epLabel = item.isEpisodic
                ? item.isTv
                  ? item.seasonNumber && item.episodeNumber
                    ? `S${item.seasonNumber} · E${item.episodeNumber}`
                    : item.episodeNumber
                      ? `E${item.episodeNumber}`
                      : item.seasonNumber
                        ? `Stagione ${item.seasonNumber}`
                        : ''
                  : item.episodeNumber
                    ? `Ep. ${item.episodeNumber}`
                    : ''
                : '';

              const resumeLabel =
                item.progressSec > 3 ? `Riprendi da ${formatDuration(item.progressSec)}` : '';

              const metaLine = isManga
                ? [
                    item.mangaChapter ? `Cap. ${item.mangaChapter}` : '',
                    item.readPct ? `${item.readPct}% letto` : '',
                    item.subtitle,
                  ]
                    .filter(Boolean)
                    .join(' · ') || 'Manga'
                : [epLabel, resumeLabel].filter(Boolean).join(' · ') ||
                  item.subtitle ||
                  sourceLabel;

              const pct = isManga
                ? item.readPct || 0
                : item.durationSec > 0
                  ? Math.max(0, Math.min(100, Math.round((item.progressSec / item.durationSec) * 100)))
                  : 0;

              // Twitch: la copertina aggiornata dal backend vince sull'anteprima salvata al momento della visione
              const twCover = item.source === 'twitch' ? twitchCovers[item.key] : undefined;
              const epThumb = episodeThumbByKey.get(item.key) || '';
              let chosenThumb = epThumb || item.coverUrl;
              if (twCover?.cover_url) {
                chosenThumb = twCover.cover_url;
              } else if (twCover && isTwitchTempPreview(chosenThumb)) {
                // L'anteprima temporanea non esiste piu (riquadro grigio): meglio l'avatar del canale
                chosenThumb = '';
              }
              const thumbBrokenKey = `${item.key}:${chosenThumb}`;
              const hasThumb = Boolean(chosenThumb) && !brokenThumbs[thumbBrokenKey];
              const twAvatar = twCover?.avatar_url || '';

              return (
                <div
                  key={item.key}
                  role="button"
                  tabIndex={0}
                  className={styles.resumeCard}
                  onClick={() => handleResumeCard(item)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      handleResumeCard(item);
                    }
                  }}
                  title={item.title}
                >
                  <div className={styles.resumeThumbWrap}>
                    {hasThumb && item.posterCover ? (
                      <>
                        <img
                          className={styles.resumeThumb}
                          src={chosenThumb}
                          alt=""
                          aria-hidden="true"
                          loading="lazy"
                          style={{ filter: 'blur(14px) brightness(0.55)', transform: 'scale(1.15)' }}
                        />
                        <img
                          src={chosenThumb}
                          alt={item.title}
                          loading="lazy"
                          onError={() => setBrokenThumbs((prev) => ({ ...prev, [thumbBrokenKey]: true }))}
                          style={{
                            position: 'absolute',
                            top: 0,
                            bottom: 0,
                            left: '50%',
                            transform: 'translateX(-50%)',
                            height: '100%',
                            width: 'auto',
                            maxWidth: '100%',
                            objectFit: 'contain',
                          }}
                        />
                      </>
                    ) : hasThumb ? (
                      <img
                        className={styles.resumeThumb}
                        src={chosenThumb}
                        alt={item.title}
                        loading="lazy"
                        onError={() => setBrokenThumbs((prev) => ({ ...prev, [thumbBrokenKey]: true }))}
                      />
                    ) : item.source === 'sport' ? (
                      <SportMatchThumb title={item.title} subtitle={item.subtitle} />
                    ) : isManga ? (
                      <div className={styles.resumePlaceholder}>
                        <BookOpen size={28} strokeWidth={1.75} />
                      </div>
                    ) : twAvatar ? (
                      <div className={styles.resumePlaceholder}>
                        <img
                          src={twAvatar}
                          alt=""
                          loading="lazy"
                          style={{ width: 64, height: 64, borderRadius: '50%', objectFit: 'cover' }}
                        />
                      </div>
                    ) : (
                      <div className={styles.resumePlaceholder}>
                        <AppSourceIcon source={item.source} size={28} strokeWidth={1.75} />
                      </div>
                    )}

                    <span className={styles.resumeSourceBadge}>
                      {twCover?.kind === 'live' && twCover.is_live ? '● LIVE' : sourceLabel}
                    </span>

                    <div className={styles.resumeTopRight}>
                      {item.isEpisodic && item.unseenEpisodes > 0 ? (
                        <span
                          className={styles.resumeNewBadge}
                          title={
                            item.unseenEpisodes === 1
                              ? '1 nuovo episodio disponibile'
                              : `${item.unseenEpisodes} nuovi episodi disponibili`
                          }
                        >
                          +{item.unseenEpisodes}
                        </span>
                      ) : null}

                      <button
                        type="button"
                        className={styles.resumeDismissBtn}
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDismissContinue(item);
                        }}
                        title={
                          isManga
                            ? 'Rimuovi da La tua attività (resta nella cronologia Manga)'
                            : 'Rimuovi da La tua attività (resta nei Bookmark)'
                        }
                        aria-label={`Rimuovi ${item.title} da La tua attività`}
                      >
                        <X size={13} strokeWidth={2} />
                      </button>
                    </div>

                    <div className={styles.resumeProgressTrack} aria-hidden="true">
                      <div className={styles.resumeProgressFill} style={{ width: `${pct}%` }} />
                    </div>
                  </div>

                  <div className={styles.resumeInfo}>
                    <span className={styles.resumeTitle}>{item.title}</span>
                    <span className={styles.resumeMeta}>{metaLine}</span>
                  </div>
                </div>
              );
            })}
            </div>

            {canScrollResumeRight ? (
              <button
                type="button"
                className={`${styles.resumeArrowBtn} ${styles.resumeArrowRight}`}
                onClick={() => scrollResumeBy(1)}
                aria-label="Scorri a destra"
                title="Scorri a destra"
              >
                <ChevronRight size={20} strokeWidth={2} />
              </button>
            ) : null}
          </div>
        </section>
      ) : null}
    </div>
  );
}
