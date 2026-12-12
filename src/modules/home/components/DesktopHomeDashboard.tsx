import { useEffect, useMemo, useState } from 'react';
import { BookOpen, Clock, Eye, Play, SlidersHorizontal, Star, Trash2, Users, X } from 'lucide-react';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { resolveModuleIcon, resolveModuleRoute, useStoreOverview } from '@/modules/store';
import { useWatchPartyState } from '@/modules/watch-party';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { AppSourceIcon } from '@/shared/components/AppSourceIcon';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import type {
  IBookmarkItem,
  IInstalledModule,
  IWatchHistoryItem,
  ScenaSource,
} from '@/shared/types/scena.types';
import { formatDuration, getSourceLabel } from '@/shared/utils/format';
import styles from './DesktopHomeDashboard.module.css';

const BANNER_CFG_KEY = 'scena_home_banner_cfg_v1';
const HOME_DISMISSED_KEY = 'scena_home_dismissed_continue_v1';
const MANGA_PINNED_KEY = 'scena_home_pinned_manga_v1';

type BannerMode = 'series' | 'live' | 'anime' | 'wp';
type ActivityFilter = 'Tutto' | 'Anime' | 'Manga' | 'Twitch';
type BookmarkCat =
  | 'Preferiti'
  | 'Anime'
  | 'Film'
  | 'Serie TV'
  | 'Sport'
  | 'Twitch'
  | 'Youtube'
  | 'Manga'
  | 'Completati';

const ACTIVITY_FILTERS: ActivityFilter[] = ['Tutto', 'Anime', 'Manga', 'Twitch'];
const BOOKMARK_CATS: BookmarkCat[] = [
  'Preferiti',
  'Anime',
  'Film',
  'Serie TV',
  'Sport',
  'Twitch',
  'Youtube',
  'Manga',
  'Completati',
];

interface IBannerConfig {
  mode: BannerMode;
  seriesId: string;
  animeId: string;
  showWatchParty: boolean;
}

interface IAppMeta {
  order: number;
  label: string;
  route: string;
  iconPath: string;
}

const APP_META: Record<string, IAppMeta> = {
  anime: { order: 0, label: 'Anime', route: '/anime', iconPath: './app-icons/anime.png?v=3' },
  manga: { order: 1, label: 'Manga', route: '/manga', iconPath: './app-icons/manga.png?v=6' },
  movies_tv: { order: 2, label: 'Film & Serie TV', route: '/movies-tv', iconPath: './app-icons/movies_tv.png?v=3' },
  sport: { order: 3, label: 'Sport', route: '/sport', iconPath: './app-icons/sport.png?v=3' },
  twitch: { order: 4, label: 'Twitch', route: '/twitch', iconPath: './app-icons/twitch.png?v=3' },
  youtube: { order: 5, label: 'YouTube', route: '/youtube', iconPath: './app-icons/youtube.png?v=3' },
};

interface IContinueCard {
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
  channel?: string;
  mangaUrl?: string;
  mangaChapter?: string;
  readPct?: number;
  posterCover?: boolean;
  progressSec: number;
  durationSec: number;
  unseenEpisodes: number;
  updatedAt: number;
}

interface ILiveRowItem {
  login: string;
  displayName: string;
  game: string;
  title: string;
  thumbUrl: string;
  viewers: number;
  startedAt: string;
  uptimeSec: number;
}

interface IRightBookmarkEntry {
  id: string;
  kind: 'bookmark' | 'manga';
  category: Exclude<BookmarkCat, 'Preferiti' | 'Completati'>;
  title: string;
  detail: string;
  thumbUrl: string;
  pinned: boolean;
  completed: boolean;
  rawBookmark?: IBookmarkItem;
  mangaUrl?: string;
}

function readBannerConfig(): IBannerConfig {
  try {
    const raw = window.localStorage.getItem(BANNER_CFG_KEY);
    if (raw) {
      const p = JSON.parse(raw) as Partial<IBannerConfig>;
      const mode: BannerMode =
        p.mode === 'series' || p.mode === 'live' || p.mode === 'anime' || p.mode === 'wp'
          ? p.mode
          : 'series';
      return {
        mode,
        seriesId: String(p.seriesId || ''),
        animeId: String(p.animeId || ''),
        showWatchParty: p.showWatchParty !== false,
      };
    }
  } catch {
    // fallback default
  }
  return { mode: 'series', seriesId: '', animeId: '', showWatchParty: true };
}

function readDismissedMap(): Record<string, number> {
  try {
    const raw = window.localStorage.getItem(HOME_DISMISSED_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, number>) : {};
  } catch {
    return {};
  }
}

function readPinnedMangaIds(): Record<string, boolean> {
  try {
    const raw = window.localStorage.getItem(MANGA_PINNED_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, boolean>) : {};
  } catch {
    return {};
  }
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

function isTwitchTempPreview(url: string): boolean {
  return /previews-ttv\/live_user_|404_preview|404_processing|\/_404\//i.test(url || '');
}

function getHistoryCanonicalKey(item: IWatchHistoryItem): string {
  if (item.source === 'anime') return `anime:${item.slug || item.media_id.split(':')[0]}`;
  if (item.source === 'movies_tv') return `movies_tv:${item.media_id.split(':')[0]}`;
  if (item.source === 'twitch' && item.vod_id) return `twitch:vod:${item.vod_id}`;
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

function formatItalianDate(raw: unknown): string {
  const txt = String(raw || '').trim();
  if (!txt) return '';
  const ts = Date.parse(txt);
  if (!Number.isFinite(ts)) return txt;
  return new Date(ts).toLocaleDateString('it-IT', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
  });
}

function formatViewers(count: number): string {
  const n = Math.max(0, Math.round(Number(count) || 0));
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace('.', ',')}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(n >= 10_000 ? 0 : 1).replace('.', ',')}k`;
  return String(n);
}

function formatLiveUptime(startedAt: string, uptimeSec: number, nowMs: number): string {
  let diffSec = 0;
  if (startedAt) {
    const asNum = Number(startedAt);
    const startMs =
      Number.isFinite(asNum) && asNum > 1e8
        ? asNum > 1e12
          ? asNum
          : asNum * 1000
        : Date.parse(startedAt);
    if (Number.isFinite(startMs) && startMs > 0) {
      diffSec = Math.max(0, Math.floor((nowMs - startMs) / 1000));
    }
  }
  if (diffSec <= 0 && uptimeSec > 0) {
    diffSec = Math.floor(uptimeSec);
  }
  if (diffSec <= 0) return '';
  const totalMin = Math.max(1, Math.floor(diffSec / 60));
  const hours = Math.floor(totalMin / 60);
  const mins = totalMin % 60;
  if (hours <= 0) return `${totalMin}m`;
  return mins > 0 ? `${hours}h ${mins}m` : `${hours}h`;
}

function extractFutureDateFromRecord(rec: Record<string, unknown> | undefined | null): string {
  if (!rec) return '';
  const now = Date.now() - 12 * 3600 * 1000;
  const keys = [
    'next_air_date',
    'next_episode_air_date',
    'next_release_date',
    'next_airing_date',
    'release_date',
    'last_air_date',
  ];
  for (const k of keys) {
    const val = rec[k];
    if (!val) continue;
    const ms = Date.parse(String(val));
    if (Number.isFinite(ms) && ms >= now) {
      return formatItalianDate(val);
    }
  }
  const nested = rec.next_episode_to_air;
  if (nested && typeof nested === 'object') {
    const air = (nested as Record<string, unknown>).air_date;
    if (air) {
      const ms = Date.parse(String(air));
      if (Number.isFinite(ms) && ms >= now) return formatItalianDate(air);
    }
  }
  return '';
}

function normalizeLiveStreams(raw: unknown): ILiveRowItem[] {
  if (!raw || typeof raw !== 'object') return [];
  const obj = raw as Record<string, unknown>;
  const arr = (obj.streams || obj.live || obj.channels || obj.items || []) as unknown[];
  if (!Array.isArray(arr)) return [];
  const out: ILiveRowItem[] = [];
  for (const entry of arr) {
    if (!entry || typeof entry !== 'object') continue;
    const it = entry as Record<string, unknown>;
    if (it.is_live === false) continue;
    const login = String(it.login || it.user_login || it.channel || '').trim();
    if (!login) continue;
    out.push({
      login,
      displayName: String(it.display_name || it.user_name || login),
      game: String(it.game || it.game_name || it.category || 'Live'),
      title: String(it.title || ''),
      thumbUrl: String(it.thumbnail_url || it.avatar_url || ''),
      viewers: Number(it.viewers || it.viewer_count || 0),
      startedAt: String(it.started_at || it.twitch_started_at || it.live_since || it.created_at || ''),
      uptimeSec: Number(it.uptime_sec || it.uptime_seconds || 0),
    });
  }
  return out;
}

export function DesktopHomeDashboard() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: storeOverview } = useStoreOverview();
  const { data: bookmarksData } = useBookmarks();
  const { data: historyData } = useWatchHistory('');
  const { data: wpState } = useWatchPartyState(true);

  const [bannerCfg, setBannerCfg] = useState<IBannerConfig>(() => readBannerConfig());
  const [customizeOpen, setCustomizeOpen] = useState(false);
  const [activityFilter, setActivityFilter] = useState<ActivityFilter>('Tutto');
  const [bmCat, setBmCat] = useState<BookmarkCat>('Preferiti');
  const [dismissedMap, setDismissedMap] = useState<Record<string, number>>(() => readDismissedMap());
  const [pinnedMangaMap, setPinnedMangaMap] = useState<Record<string, boolean>>(() => readPinnedMangaIds());
  const [optimisticPins, setOptimisticPins] = useState<Record<string, boolean>>({});
  const [brokenThumbs, setBrokenThumbs] = useState<Record<string, boolean>>({});
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 60_000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(BANNER_CFG_KEY, JSON.stringify(bannerCfg));
    } catch {
      // ignora errori storage
    }
  }, [bannerCfg]);

  const installedApps = useMemo(() => {
    const raw = [...(storeOverview?.installed || [])];
    return raw.sort((a, b) => {
      const oa = APP_META[a.id]?.order ?? 99;
      const ob = APP_META[b.id]?.order ?? 99;
      if (oa !== ob) return oa - ob;
      return a.name.localeCompare(b.name);
    });
  }, [storeOverview?.installed]);

  const isMangaInstalled = installedApps.some((m) => m.id === 'manga' || m.ui_page === 'manga');
  const isTwitchInstalled = installedApps.some((m) => m.id === 'twitch' || m.ui_page === 'twitch');

  const { data: mangaOverview } = useQuery({
    queryKey: ['manga', 'overview'],
    queryFn: () => scenaClient.getMangaOverview(),
    enabled: isMangaInstalled,
    staleTime: 30_000,
  });

  const { data: twitchFollowedRes } = useQuery({
    queryKey: ['home', 'twitch-followed-live'],
    queryFn: async () => {
      try {
        return await scenaClient.getTwitchFollowed();
      } catch {
        return null;
      }
    },
    enabled: isTwitchInstalled,
    staleTime: 60_000,
    refetchInterval: 120_000,
    retry: 0,
  });

  const { data: twitchFavRes } = useQuery({
    queryKey: ['home', 'twitch-favorites-live'],
    queryFn: async () => {
      try {
        return await scenaClient.getTwitchFavorites();
      } catch {
        return null;
      }
    },
    enabled: isTwitchInstalled,
    staleTime: 60_000,
    retry: 0,
  });

  const mangaActivityItems = useMemo<IContinueCard[]>(() => {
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
    const out: IContinueCard[] = [];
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
      if (out.length >= 12) break;
    }
    return out;
  }, [mangaOverview]);

  const continueItems = useMemo<IContinueCard[]>(() => {
    const historyByKey = new Map<string, IWatchHistoryItem>();
    for (const h of historyData?.items || []) {
      if (h.source === 'manga') continue;
      const key = getHistoryCanonicalKey(h);
      const prev = historyByKey.get(key);
      if (!prev || toTimestampSec(h.watched_at) > toTimestampSec(prev.watched_at)) {
        historyByKey.set(key, h);
      }
    }

    const resultByKey = new Map<string, IContinueCard>();
    const skippedWatchedKeys = new Set<string>();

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

      if (bm.watched_state === 'watched' && unseen === 0) {
        skippedWatchedKeys.add(key);
        continue;
      }

      const hasProgress =
        bm.progress_sec > 3 ||
        Boolean(bm.current_episode) ||
        (bm.watched_episodes || 0) > 0 ||
        unseen > 0;
      if (!hasProgress && !hist) continue;

      const extra = bm.extra || {};
      const curEp = bm.current_episode;
      const seasonNum = isTv
        ? curEp?.season || bm.tracked_season || Number(extra.seasonNumber || 0) || hist?.season_number || 1
        : undefined;

      let epNum: number | undefined;
      let epId: number | undefined;
      let progressSec = bm.progress_sec || 0;
      let durationSec = bm.duration_sec || 0;

      if (isEpisodic) {
        const watchedEps = Math.max(0, bm.watched_episodes || 0);
        const knownEps = Math.max(0, bm.known_episodes || 0);
        epNum =
          knownEps > 0
            ? watchedEps < knownEps
              ? watchedEps + 1
              : knownEps
            : watchedEps > 0
              ? watchedEps + 1
              : 1;
        const epKey = `s${seasonNum || 1}:e${epNum}`;
        const epProg = bm.episode_progress?.[epKey];
        const isCurSame =
          curEp && (curEp.season || seasonNum || 1) === (seasonNum || 1) && curEp.episode === epNum;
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
      const mediaId = bm.source === 'anime' && epNum ? `${slug || baseMediaId}:${epNum}` : bm.media_id;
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

    for (const m of mangaActivityItems) {
      if (!resultByKey.has(m.key)) resultByKey.set(m.key, m);
    }

    return [...resultByKey.values()]
      .filter((it) => {
        const dismissedTs = dismissedMap[it.key];
        return !dismissedTs || it.updatedAt > dismissedTs;
      })
      .sort((a, b) => b.updatedAt - a.updatedAt);
  }, [bookmarksData?.items, historyData?.items, dismissedMap, mangaActivityItems]);

  const filteredActivity = useMemo(() => {
    if (activityFilter === 'Tutto') return continueItems;
    const srcMap: Record<Exclude<ActivityFilter, 'Tutto'>, ScenaSource> = {
      Anime: 'anime',
      Manga: 'manga',
      Twitch: 'twitch',
    };
    const want = srcMap[activityFilter];
    return continueItems.filter((it) => it.source === want);
  }, [continueItems, activityFilter]);

  const twitchCoverTargets = useMemo(
    () =>
      continueItems
        .filter((it) => it.source === 'twitch')
        .slice(0, 10)
        .map((it) => ({ key: it.key, login: it.channel || '', vod_id: it.vodId || '' }))
        .filter((t) => Boolean(t.login || t.vod_id)),
    [continueItems]
  );

  const { data: twitchCoversData } = useQuery({
    queryKey: ['home', 'twitch-covers', twitchCoverTargets.map((t) => `${t.key}|${t.login}|${t.vod_id}`).join(',')],
    queryFn: () => scenaClient.getTwitchCovers(twitchCoverTargets),
    enabled: twitchCoverTargets.length > 0,
    staleTime: 120_000,
    retry: 1,
  });
  const twitchCovers = twitchCoversData?.covers || {};

  const tvActivityToFetch = useMemo(
    () => continueItems.filter((it) => it.isTv && it.titleIdNum > 0 && Boolean(it.slug)).slice(0, 8),
    [continueItems]
  );

  const tvDetailQueries = useQueries({
    queries: tvActivityToFetch.map((it) => ({
      queryKey: ['movies-tv', 'detail', it.titleIdNum, it.slug, it.seasonNumber ?? 1] as const,
      queryFn: () => scenaClient.getScTitleDetail(it.titleIdNum, it.slug, it.seasonNumber ?? 1),
      staleTime: 300_000,
      retry: 0,
    })),
  });

  const episodeThumbByKey = useMemo(() => {
    const map = new Map<string, string>();
    tvActivityToFetch.forEach((it, idx) => {
      const episodes = tvDetailQueries[idx]?.data?.title?.episodes || [];
      if (episodes.length === 0) return;
      const match =
        (it.episodeId ? episodes.find((e) => e.id === it.episodeId) : undefined) ||
        (it.episodeNumber ? episodes.find((e) => e.number === it.episodeNumber) : undefined) ||
        episodes[0];
      if (match?.thumbnail_url) map.set(it.key, match.thumbnail_url);
    });
    return map;
  }, [tvActivityToFetch, tvDetailQueries]);

  const liveChannels = useMemo<ILiveRowItem[]>(() => {
    const byLogin = new Map<string, ILiveRowItem>();
    for (const bm of bookmarksData?.items || []) {
      if (bm.source !== 'twitch' || !bm.twitch_is_live) continue;
      const login = (bm.twitch_login || bm.media_id || '').trim();
      if (!login) continue;
      byLogin.set(login.toLowerCase(), {
        login,
        displayName: bm.twitch_display_name || bm.title || login,
        game: bm.twitch_category || 'Live',
        title: bm.twitch_stream_title || bm.title || '',
        thumbUrl: bm.cover_url || bm.twitch_avatar_url || '',
        viewers: bm.twitch_viewers || 0,
        startedAt: bm.twitch_started_at || '',
        uptimeSec: 0,
      });
    }
    for (const item of [...normalizeLiveStreams(twitchFollowedRes), ...normalizeLiveStreams(twitchFavRes)]) {
      const k = item.login.toLowerCase();
      const prev = byLogin.get(k);
      if (!prev) {
        byLogin.set(k, item);
      } else {
        if (item.thumbUrl && !prev.thumbUrl) prev.thumbUrl = item.thumbUrl;
        if (item.viewers > prev.viewers) prev.viewers = item.viewers;
        if (item.startedAt && !prev.startedAt) prev.startedAt = item.startedAt;
        if (item.uptimeSec > prev.uptimeSec) prev.uptimeSec = item.uptimeSec;
      }
    }
    return [...byLogin.values()].sort((a, b) => b.viewers - a.viewers).slice(0, 4);
  }, [bookmarksData?.items, twitchFollowedRes, twitchFavRes]);

  const tvSeriesOptions = useMemo(() => {
    return (bookmarksData?.items || [])
      .filter((bm) => isBookmarkTv(bm))
      .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)) || (b.updated_at || 0) - (a.updated_at || 0));
  }, [bookmarksData?.items]);

  const animeOptions = useMemo(() => {
    return (bookmarksData?.items || [])
      .filter((bm) => bm.source === 'anime')
      .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)) || (b.updated_at || 0) - (a.updated_at || 0));
  }, [bookmarksData?.items]);

  const selectedSeriesBm = useMemo(() => {
    if (tvSeriesOptions.length === 0) return null;
    return tvSeriesOptions.find((b) => b.id === bannerCfg.seriesId) || tvSeriesOptions[0];
  }, [tvSeriesOptions, bannerCfg.seriesId]);

  const selectedAnimeBm = useMemo(() => {
    if (animeOptions.length === 0) return null;
    return animeOptions.find((b) => b.id === bannerCfg.animeId) || animeOptions[0];
  }, [animeOptions, bannerCfg.animeId]);

  const latestTwitchCard = useMemo(
    () => continueItems.find((it) => it.source === 'twitch') || null,
    [continueItems]
  );

  const bannerSeriesTitleId = selectedSeriesBm ? Number(selectedSeriesBm.media_id.split(':')[0]) || 0 : 0;
  const bannerSeriesSeason = selectedSeriesBm
    ? selectedSeriesBm.current_episode?.season ||
      selectedSeriesBm.tracked_season ||
      Number(selectedSeriesBm.extra?.seasonNumber || 0) ||
      1
    : 1;

  const { data: bannerSeriesDetailRes } = useQuery({
    queryKey: ['movies-tv', 'detail', bannerSeriesTitleId, selectedSeriesBm?.slug || '', bannerSeriesSeason],
    queryFn: () =>
      scenaClient.getScTitleDetail(bannerSeriesTitleId, selectedSeriesBm?.slug || '', bannerSeriesSeason),
    enabled: bannerCfg.mode === 'series' && bannerSeriesTitleId > 0 && Boolean(selectedSeriesBm?.slug),
    staleTime: 300_000,
    retry: 0,
  });

  const bannerAnimeSlug = selectedAnimeBm
    ? selectedAnimeBm.slug || selectedAnimeBm.media_id.split(':')[0]
    : '';

  const { data: bannerAnimeDetailRes } = useQuery({
    queryKey: ['anime', 'detail', bannerAnimeSlug],
    queryFn: () => scenaClient.getAnimeDetail(bannerAnimeSlug),
    enabled: bannerCfg.mode === 'anime' && Boolean(bannerAnimeSlug),
    staleTime: 300_000,
    retry: 0,
  });

  const bannerView = useMemo(() => {
    const mode = bannerCfg.mode;
    if (mode === 'series') {
      const bm = selectedSeriesBm;
      if (!bm) {
        return {
          kicker: 'La mia serie',
          title: 'Nessuna serie salvata',
          sub: 'Aggiungi una serie TV ai Bookmark per seguirla qui in primo piano.',
          ctaLabel: 'Apri Film & Serie TV',
          pct: null as number | null,
          badge: '',
          isLiveBadge: false,
          imageUrl: '',
          fallbackArtTitle: 'Film &\nSerie TV',
          onPrimary: () => navigate('/movies-tv'),
          onSecondary: () => navigate('/watch-party'),
          secondaryLabel: 'Guarda in WatchParty',
        };
      }
      const detail = bannerSeriesDetailRes?.title;
      const seasonNum = bannerSeriesSeason;
      const watched = Math.max(0, bm.watched_episodes || 0);
      const out = Math.max(bm.known_episodes || 0, detail?.episodes?.length || 0);
      const fresh = Math.max(0, out - watched);
      const nextDate =
        extractFutureDateFromRecord(detail as unknown as Record<string, unknown>) ||
        extractFutureDateFromRecord(bm.extra);
      const targetEp = fresh > 0 ? watched + 1 : Math.max(1, watched);
      const epMatch = detail?.episodes?.find((e) => e.number === targetEp);
      const pct = out > 0 ? Math.min(100, Math.round((watched / out) * 100)) : 0;

      const subText =
        fresh > 0
          ? `${watched} di ${out} episodi visti, ${fresh} da vedere`
          : out > 0
            ? `${watched} di ${out} episodi visti.${nextDate ? ` Ep. ${out + 1} esce ${nextDate}` : bm.series_status === 'completed' ? ' Stagione completata' : ' Sei in pari'}`
            : bm.progress_label || 'Serie TV salvata';

      const img = detail?.backdrop_url || detail?.cover_url || bm.cover_url || '';
      const openSeriesEp = () => {
        navigate(
          buildPlayerUrl({
            source: 'movies_tv',
            mediaId: bm.media_id,
            title: bm.title,
            coverUrl: img,
            slug: bm.slug || undefined,
            mediaType: 'tv',
            seasonNumber: seasonNum,
            episodeId: epMatch?.id || bm.current_episode?.episode_id || undefined,
            episodeNumber: targetEp,
          })
        );
      };

      return {
        kicker: `La mia serie · Stagione ${seasonNum}`,
        title: bm.title,
        sub: subText,
        ctaLabel: fresh > 0 ? `Continua ep. ${targetEp}` : `Rivedi ep. ${targetEp}`,
        pct,
        badge: fresh > 0 ? `+${fresh}` : '',
        isLiveBadge: false,
        imageUrl: img,
        fallbackArtTitle: bm.title,
        onPrimary: openSeriesEp,
        onSecondary: () => navigate('/watch-party'),
        secondaryLabel: 'Guarda in WatchParty',
      };
    }

    if (mode === 'anime') {
      const bm = selectedAnimeBm;
      if (!bm) {
        return {
          kicker: 'Un anime',
          title: 'Nessun anime salvato',
          sub: 'Aggiungi un anime ai Bookmark per seguirlo qui con le date reali di uscita.',
          ctaLabel: 'Apri Anime',
          pct: null as number | null,
          badge: '',
          isLiveBadge: false,
          imageUrl: '',
          fallbackArtTitle: 'Anime',
          onPrimary: () => navigate('/anime'),
          onSecondary: () => navigate('/watch-party'),
          secondaryLabel: 'Guarda in WatchParty',
        };
      }
      const detail = bannerAnimeDetailRes?.anime;
      const watched = Math.max(0, bm.watched_episodes || 0);
      const out = Math.max(bm.known_episodes || 0, detail?.episode_count || 0);
      const fresh = Math.max(0, out - watched);
      const nextAiring = detail?.next_airing;
      const nextDateText = nextAiring
        ? nextAiring.is_today
          ? `oggi${nextAiring.air_time ? ` alle ${nextAiring.air_time}` : ''}`
          : nextAiring.date_it || formatItalianDate(nextAiring.date_iso || nextAiring.airing_at)
        : '';
      const targetEp = fresh > 0 ? watched + 1 : Math.max(1, watched);
      const pct = out > 0 ? Math.min(100, Math.round((watched / out) * 100)) : 0;

      const subText =
        fresh > 0
          ? `${watched} di ${out} episodi visti, ${fresh} da vedere`
          : out > 0
            ? `${watched} di ${out} episodi visti.${nextDateText ? ` Ep. ${nextAiring?.episode || out + 1} esce ${nextDateText}` : detail?.status === 'Concluso' ? ' Serie conclusa' : ' Sei in pari'}`
            : bm.progress_label || 'Anime salvato';

      const img = detail?.banner_url || detail?.cover_url || bm.cover_url || '';
      const slug = bm.slug || bm.media_id.split(':')[0];

      return {
        kicker: 'Il mio anime',
        title: bm.title,
        sub: subText,
        ctaLabel: fresh > 0 ? `Continua ep. ${targetEp}` : `Rivedi ep. ${targetEp}`,
        pct,
        badge: fresh > 0 ? `+${fresh}` : '',
        isLiveBadge: false,
        imageUrl: img,
        fallbackArtTitle: bm.title,
        onPrimary: () =>
          navigate(
            buildPlayerUrl({
              source: 'anime',
              mediaId: `${slug}:${targetEp}`,
              title: bm.title,
              coverUrl: img,
              slug,
              episodeNumber: targetEp,
              lang: bm.extra?.lang ? String(bm.extra.lang) : undefined,
            })
          ),
        onSecondary: () => navigate('/watch-party'),
        secondaryLabel: 'Guarda in WatchParty',
      };
    }

    if (mode === 'live') {
      const liveFirst = liveChannels[0];
      if (latestTwitchCard) {
        const twCov = twitchCovers[latestTwitchCard.key];
        const img = twCov?.cover_url || (!isTwitchTempPreview(latestTwitchCard.coverUrl) ? latestTwitchCard.coverUrl : twCov?.avatar_url || '');
        const pct =
          latestTwitchCard.durationSec > 0
            ? Math.min(100, Math.round((latestTwitchCard.progressSec / latestTwitchCard.durationSec) * 100))
            : null;
        const posText =
          latestTwitchCard.progressSec > 3
            ? `fermo a ${formatDuration(latestTwitchCard.progressSec)}`
            : latestTwitchCard.subtitle || 'Twitch';
        return {
          kicker: 'Riprendi da dove eri rimasto su Twitch',
          title: latestTwitchCard.title,
          sub: [latestTwitchCard.channel, posText].filter(Boolean).join(', '),
          ctaLabel: 'Riprendi',
          pct,
          badge: twCov?.is_live ? 'LIVE' : '',
          isLiveBadge: Boolean(twCov?.is_live),
          imageUrl: img,
          fallbackArtTitle: latestTwitchCard.title,
          onPrimary: () =>
            navigate(
              buildPlayerUrl({
                source: 'twitch',
                mediaId: latestTwitchCard.mediaId,
                title: latestTwitchCard.title,
                subtitle: latestTwitchCard.subtitle,
                coverUrl: img,
                vodId: latestTwitchCard.vodId,
                startPosSec: latestTwitchCard.progressSec > 3 ? latestTwitchCard.progressSec : undefined,
              })
            ),
          onSecondary: () => navigate('/watch-party'),
          secondaryLabel: 'Guarda in WatchParty',
        };
      }
      if (liveFirst) {
        return {
          kicker: 'In diretta su Twitch',
          title: liveFirst.title || liveFirst.displayName,
          sub: `${liveFirst.displayName} · ${liveFirst.game}`,
          ctaLabel: 'Guarda live',
          pct: null as number | null,
          badge: 'LIVE',
          isLiveBadge: true,
          imageUrl: liveFirst.thumbUrl,
          fallbackArtTitle: liveFirst.displayName,
          onPrimary: () =>
            navigate(
              buildPlayerUrl({
                source: 'twitch',
                mediaId: liveFirst.login,
                title: liveFirst.title || liveFirst.displayName,
                subtitle: liveFirst.game,
                coverUrl: liveFirst.thumbUrl,
              })
            ),
          onSecondary: () => navigate('/watch-party'),
          secondaryLabel: 'Guarda in WatchParty',
        };
      }
      return {
        kicker: 'Twitch',
        title: 'Nessuna diretta recente',
        sub: 'Apri Twitch per seguire i tuoi streamer preferiti.',
        ctaLabel: 'Apri Twitch',
        pct: null as number | null,
        badge: '',
        isLiveBadge: false,
        imageUrl: '',
        fallbackArtTitle: 'Twitch',
        onPrimary: () => navigate('/twitch'),
        onSecondary: () => navigate('/watch-party'),
        secondaryLabel: 'Guarda in WatchParty',
      };
    }

    const inRoom = Boolean(wpState?.connected && wpState?.room_code);
    return {
      kicker: 'WatchParty',
      title: inRoom ? `Stanza ${wpState?.room_code}` : 'Guarda insieme agli amici',
      sub: inRoom
        ? `${wpState?.peers?.length || 1} partecipanti connessi in sincronia`
        : 'Crea una stanza o entra con un codice invito cifrato',
      ctaLabel: inRoom ? 'Apri stanza' : 'Crea stanza',
      pct: null as number | null,
      badge: inRoom ? 'ATTIVA' : '',
      isLiveBadge: false,
      imageUrl: '',
      fallbackArtTitle: 'WatchParty',
      onPrimary: () => navigate('/watch-party'),
      onSecondary: () => navigate('/watch-party'),
      secondaryLabel: 'Entra con codice',
    };
  }, [
    bannerCfg.mode,
    selectedSeriesBm,
    bannerSeriesDetailRes,
    bannerSeriesSeason,
    selectedAnimeBm,
    bannerAnimeDetailRes,
    latestTwitchCard,
    twitchCovers,
    liveChannels,
    wpState,
    navigate,
  ]);

  const rightBookmarkEntries = useMemo<IRightBookmarkEntry[]>(() => {
    const out: IRightBookmarkEntry[] = [];
    for (const bm of bookmarksData?.items || []) {
      if (bm.source === 'manga') continue;
      let category: IRightBookmarkEntry['category'] = 'Serie TV';
      if (bm.source === 'anime') category = 'Anime';
      else if (bm.source === 'movies_tv') category = isBookmarkTv(bm) ? 'Serie TV' : 'Film';
      else if (bm.source === 'sport') category = 'Sport';
      else if (bm.source === 'twitch') category = 'Twitch';
      else if (bm.source === 'youtube') category = 'Youtube';

      const unseen =
        typeof bm.unseen_episodes === 'number'
          ? Math.max(0, bm.unseen_episodes)
          : Math.max(0, (bm.known_episodes || 0) - (bm.watched_episodes || 0));

      const detail =
        bm.source === 'twitch' && bm.twitch_is_live
          ? `Live · ${bm.twitch_category || 'Twitch'}`
          : unseen > 0
            ? `${unseen} ${unseen === 1 ? 'nuovo episodio' : 'nuovi episodi'}`
            : bm.progress_label || (bm.watched_state === 'watched' ? 'Completato' : getSourceLabel(bm.source));

      const pinned = optimisticPins[bm.id] !== undefined ? optimisticPins[bm.id] : Boolean(bm.pinned);

      out.push({
        id: bm.id,
        kind: 'bookmark',
        category,
        title: bm.title,
        detail,
        thumbUrl: bm.cover_url || bm.twitch_avatar_url || '',
        pinned,
        completed: bm.watched_state === 'watched',
        rawBookmark: bm,
      });
    }

    for (const m of mangaOverview?.library || []) {
      const sid = m.series?.id;
      if (!sid) continue;
      const ch = m.last_read?.chapter_text || m.progress?.chapter_text || '';
      const pct = m.last_read?.ratio ? Math.round(m.last_read.ratio * 100) : m.progress?.ratio ? Math.round(m.progress.ratio * 100) : 0;
      const unread = m.release_info?.unread_count || 0;
      const detail =
        unread > 0
          ? `+${unread} nuovi capitoli`
          : [ch ? `Cap. ${ch}` : '', pct > 0 ? `letto al ${pct}%` : ''].filter(Boolean).join(', ') || 'Manga';

      out.push({
        id: `manga:${sid}`,
        kind: 'manga',
        category: 'Manga',
        title: m.series.title || 'Manga',
        detail,
        thumbUrl: m.series.cover_url || '',
        pinned: Boolean(pinnedMangaMap[sid]),
        completed: m.library?.status === 'completed',
        mangaUrl: m.last_read?.url || m.progress?.url || m.site_series?.[0]?.url || '',
      });
    }

    return out;
  }, [bookmarksData?.items, mangaOverview?.library, optimisticPins, pinnedMangaMap]);

  const visibleBookmarks = useMemo(() => {
    return rightBookmarkEntries.filter((e) => {
      if (bmCat === 'Preferiti') return e.pinned;
      if (bmCat === 'Completati') return e.completed;
      return e.category === bmCat;
    });
  }, [rightBookmarkEntries, bmCat]);

  const handleTogglePin = async (entry: IRightBookmarkEntry) => {
    const nextPinned = !entry.pinned;
    if (entry.kind === 'manga') {
      const sid = entry.id.replace(/^manga:/, '');
      setPinnedMangaMap((prev) => {
        const next = { ...prev, [sid]: nextPinned };
        if (!nextPinned) delete next[sid];
        try {
          window.localStorage.setItem(MANGA_PINNED_KEY, JSON.stringify(next));
        } catch {
          // ignora errori storage
        }
        return next;
      });
      return;
    }

    setOptimisticPins((prev) => ({ ...prev, [entry.id]: nextPinned }));
    try {
      await scenaClient.toggleBookmarkPin(entry.id, nextPinned);
      await queryClient.invalidateQueries({ queryKey: ['bookmarks'] });
    } catch {
      setOptimisticPins((prev) => ({ ...prev, [entry.id]: entry.pinned }));
    }
  };

  const handleOpenBookmark = (entry: IRightBookmarkEntry) => {
    if (entry.kind === 'manga') {
      navigate(entry.mangaUrl ? `/manga?open=${encodeURIComponent(entry.mangaUrl)}` : '/manga');
      return;
    }
    const bm = entry.rawBookmark;
    if (!bm) return;
    if (bm.source === 'anime') {
      const slug = bm.slug || bm.media_id.split(':')[0];
      navigate(`/anime/${encodeURIComponent(slug)}`);
      return;
    }
    if (bm.source === 'movies_tv') {
      const baseId = bm.media_id.split(':')[0];
      navigate(`/movies-tv/${encodeURIComponent(`${baseId}-${bm.slug || baseId}`)}`);
      return;
    }
    navigate(
      buildPlayerUrl({
        source: bm.source,
        mediaId: bm.twitch_login || bm.media_id,
        title: bm.title,
        coverUrl: bm.cover_url,
        vodId: bm.extra?.vodId ? String(bm.extra.vodId) : undefined,
        startPosSec: bm.progress_sec > 3 ? bm.progress_sec : undefined,
      })
    );
  };

  const handleOpenApp = (mod: IInstalledModule) => {
    const route = resolveModuleRoute(mod) || APP_META[mod.id]?.route || '/';
    navigate(route);
  };

  const handleResumeCard = (item: IContinueCard) => {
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

  const handleDismissContinue = (item: IContinueCard) => {
    const ts = Math.max(item.updatedAt, Math.floor(Date.now() / 1000));
    setDismissedMap((prev) => {
      const next = { ...prev, [item.key]: ts };
      try {
        window.localStorage.setItem(HOME_DISMISSED_KEY, JSON.stringify(next));
      } catch {
        // ignora errori storage
      }
      return next;
    });
  };

  const handleClearActivity = () => {
    const nowTs = Math.floor(Date.now() / 1000);
    setDismissedMap((prev) => {
      const next = { ...prev };
      for (const item of filteredActivity) {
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

  return (
    <div className={styles.homeGrid}>
      {/* COLONNA PRINCIPALE */}
      <div className={styles.col}>
        {/* 1. BANNER CONFIGURABILE */}
        <section className={styles.hero} aria-label="In primo piano">
          <div className={styles.art}>
            {bannerView.imageUrl ? (
              <>
                <img className={styles.artImg} src={bannerView.imageUrl} alt={bannerView.title} />
                <div className={styles.artShade} aria-hidden="true" />
              </>
            ) : (
              <div className={styles.artFallbackTitle}>{bannerView.fallbackArtTitle}</div>
            )}
            {bannerView.badge ? (
              <span className={styles.badge}>
                {bannerView.isLiveBadge ? <span className={styles.livePulse} style={{ background: '#ffffff' }} /> : null}
                <span>{bannerView.badge}</span>
              </span>
            ) : null}
          </div>

          <div className={styles.heroBody}>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnCompact} ${styles.heroEdit}`}
              onClick={() => setCustomizeOpen(true)}
            >
              <SlidersHorizontal size={14} />
              <span>Personalizza</span>
            </button>

            <span className={styles.mute}>{bannerView.kicker}</span>
            <h3 className={styles.heroTitle}>{bannerView.title}</h3>
            <span className={styles.mute}>{bannerView.sub}</span>

            {bannerView.pct !== null ? (
              <div className={styles.bar} aria-hidden="true">
                <i className={styles.barFill} style={{ width: `${bannerView.pct}%` }} />
              </div>
            ) : null}

            <div className={styles.row}>
              <button type="button" className={`${styles.btn} ${styles.btnMain}`} onClick={bannerView.onPrimary}>
                <Play size={14} fill="currentColor" />
                <span>{bannerView.ctaLabel}</span>
              </button>
              {bannerCfg.mode === 'wp' || bannerCfg.showWatchParty ? (
                <button type="button" className={styles.btn} onClick={bannerView.onSecondary}>
                  <Users size={14} />
                  <span>{bannerView.secondaryLabel}</span>
                </button>
              ) : null}
            </div>
          </div>
        </section>

        {/* 2. LE TUE APP (6 riquadri su una riga) */}
        <section aria-label="Le tue app">
          <div className={styles.head}>
            <h2 className={styles.sectionTitle}>Le tue app</h2>
          </div>

          {installedApps.length === 0 ? (
            <div className={styles.row}>
              <span className={styles.mute}>Nessuna app installata.</span>
              <button type="button" className={`${styles.btn} ${styles.btnMain}`} onClick={() => navigate('/store')}>
                Apri Store
              </button>
            </div>
          ) : (
            <div className={styles.apps}>
              {installedApps.slice(0, 6).map((mod) => {
                const meta = APP_META[mod.id];
                const iconSrc = meta ? meta.iconPath : resolveModuleIcon(mod.id, true);
                return (
                  <button
                    key={mod.id}
                    type="button"
                    className={styles.appTile}
                    onClick={() => handleOpenApp(mod)}
                  >
                    <span className={styles.appIconBox}>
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
                    </span>
                    <span>{meta?.label || mod.name}</span>
                  </button>
                );
              })}
            </div>
          )}
        </section>

        {/* 3. LA TUA ATTIVITA */}
        <section className={styles.activitySection} aria-label="La tua attività">
          <div className={styles.head}>
            <h2 className={styles.sectionTitle}>La tua attività</h2>
            <div className={styles.chips} role="tablist" aria-label="Filtra attività">
              {ACTIVITY_FILTERS.map((flt) => (
                <button
                  key={flt}
                  type="button"
                  className={`${styles.chip} ${activityFilter === flt ? styles.chipOn : ''}`}
                  onClick={() => setActivityFilter(flt)}
                >
                  {flt}
                </button>
              ))}
            </div>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnCompact}`}
              onClick={handleClearActivity}
              disabled={filteredActivity.length === 0}
            >
              <Trash2 size={13} />
              <span>Pulisci</span>
            </button>
          </div>

          <div className={styles.cardsScroll}>
            {filteredActivity.length === 0 ? (
              <p className={styles.mute}>Nessuna attività. Apri un&apos;app per iniziare.</p>
            ) : (
              <div className={styles.cards}>
                {filteredActivity.slice(0, 8).map((item) => {
                  const isManga = item.source === 'manga';
                  const srcLabel = isManga ? 'Manga' : getSourceLabel(item.source);
                  const epLabel = item.isEpisodic
                    ? item.isTv
                      ? item.seasonNumber && item.episodeNumber
                        ? `S${item.seasonNumber} · Ep. ${item.episodeNumber}`
                        : item.episodeNumber
                          ? `Ep. ${item.episodeNumber}`
                          : ''
                      : item.episodeNumber
                        ? `Episodio ${item.episodeNumber}`
                        : ''
                    : '';
                  const detailLine = isManga
                    ? [item.mangaChapter ? `Capitolo ${item.mangaChapter}` : '', item.subtitle ? `su ${item.subtitle}` : '']
                        .filter(Boolean)
                        .join(' ') || 'Manga'
                    : [
                        epLabel,
                        item.progressSec > 3 ? `Riprendi da ${formatDuration(item.progressSec)}` : '',
                      ]
                        .filter(Boolean)
                        .join(' · ') ||
                      item.subtitle ||
                      srcLabel;

                  const pct = isManga
                    ? item.readPct || 0
                    : item.durationSec > 0
                      ? Math.max(0, Math.min(100, Math.round((item.progressSec / item.durationSec) * 100)))
                      : 0;

                  const twCov = item.source === 'twitch' ? twitchCovers[item.key] : undefined;
                  const epThumb = episodeThumbByKey.get(item.key) || '';
                  let thumb = epThumb || item.coverUrl;
                  if (twCov?.cover_url) thumb = twCov.cover_url;
                  else if (twCov && isTwitchTempPreview(thumb)) thumb = twCov.avatar_url || '';

                  const brokenKey = `${item.key}:${thumb}`;
                  const hasThumb = Boolean(thumb) && !brokenThumbs[brokenKey];

                  return (
                    <article
                      key={item.key}
                      className={styles.card}
                      onClick={() => handleResumeCard(item)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          handleResumeCard(item);
                        }
                      }}
                    >
                      <div className={styles.cardThumbWrap}>
                        {hasThumb && item.posterCover ? (
                          <>
                            <img className={styles.cardPosterBlur} src={thumb} alt="" aria-hidden="true" loading="lazy" />
                            <img
                              className={styles.cardPosterFront}
                              src={thumb}
                              alt={item.title}
                              loading="lazy"
                              onError={() => setBrokenThumbs((p) => ({ ...p, [brokenKey]: true }))}
                            />
                          </>
                        ) : hasThumb ? (
                          <img
                            className={styles.cardImg}
                            src={thumb}
                            alt={item.title}
                            loading="lazy"
                            onError={() => setBrokenThumbs((p) => ({ ...p, [brokenKey]: true }))}
                          />
                        ) : (
                          <div className={styles.cardPlaceholder}>
                            {isManga ? <BookOpen size={24} /> : <AppSourceIcon source={item.source} size={24} />}
                          </div>
                        )}

                        <button
                          type="button"
                          className={styles.cardRemove}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleDismissContinue(item);
                          }}
                          aria-label={`Rimuovi ${item.title}`}
                          title="Rimuovi da La tua attività"
                        >
                          <X size={14} />
                        </button>
                      </div>

                      <div className={styles.bar} aria-hidden="true">
                        <i className={styles.barFill} style={{ width: `${pct}%` }} />
                      </div>

                      <div className={styles.cardBody}>
                        <b className={styles.cardTitle} title={item.title}>
                          {item.title}
                        </b>
                        <span className={styles.cardSub} title={`${srcLabel}, ${detailLine}`}>
                          {srcLabel}, {detailLine}
                        </span>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </div>
        </section>
      </div>

      {/* COLONNA DESTRA (312px) */}
      <div className={styles.col}>
        {/* 1. LIVE ORA */}
        <section className={styles.box} aria-label="Live ora">
          <div className={styles.head} style={{ marginBottom: 4 }}>
            <h2 className={styles.sectionTitle}>Live ora</h2>
            {isTwitchInstalled ? (
              <button
                type="button"
                className={`${styles.btn} ${styles.btnCompact}`}
                onClick={() => navigate('/twitch')}
              >
                Twitch
              </button>
            ) : null}
          </div>

          <div className={styles.liveList}>
            {liveChannels.length === 0 ? (
              <p className={styles.mute} style={{ padding: '6px 0' }}>
                Nessun canale seguito in diretta al momento.
              </p>
            ) : (
              liveChannels.map((ch) => {
                const uptime = formatLiveUptime(ch.startedAt, ch.uptimeSec, nowMs);
                return (
                  <div
                    key={ch.login}
                    className={styles.itemRow}
                    role="button"
                    tabIndex={0}
                    onClick={() =>
                      navigate(
                        buildPlayerUrl({
                          source: 'twitch',
                          mediaId: ch.login,
                          title: ch.title || ch.displayName,
                          subtitle: ch.game,
                          coverUrl: ch.thumbUrl,
                        })
                      )
                    }
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        navigate(
                          buildPlayerUrl({
                            source: 'twitch',
                            mediaId: ch.login,
                            title: ch.title || ch.displayName,
                            subtitle: ch.game,
                            coverUrl: ch.thumbUrl,
                          })
                        );
                      }
                    }}
                  >
                    {ch.thumbUrl ? (
                      <img className={styles.itemThumb} src={ch.thumbUrl} alt={ch.displayName} loading="lazy" />
                    ) : (
                      <span className={styles.itemPh}>
                        <AppSourceIcon source="twitch" size={18} />
                      </span>
                    )}
                    <div className={styles.itemInfo}>
                      <div className={styles.liveTopLine}>
                        <b className={styles.itemTitle} title={ch.displayName}>
                          {ch.displayName}
                        </b>
                        <span className={styles.liveDot}>
                          <span className={styles.livePulse} aria-hidden="true" />
                          <span>Live</span>
                        </span>
                      </div>
                      <span className={styles.itemSub} title={ch.game}>
                        {ch.game}
                      </span>
                      <div className={styles.liveStatsRow}>
                        <span className={styles.liveStat} title="Spettatori in diretta">
                          <Eye size={11} aria-hidden="true" />
                          <span>{formatViewers(ch.viewers)}</span>
                        </span>
                        {uptime ? (
                          <span className={styles.liveStat} title="Durata live">
                            <Clock size={11} aria-hidden="true" />
                            <span>{uptime}</span>
                          </span>
                        ) : null}
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </section>

        {/* 2. BOOKMARK (si allunga fino in fondo e scorre al suo interno) */}
        <section className={`${styles.box} ${styles.bmBox}`} aria-label="Bookmark">
          <div className={styles.head}>
            <h2 className={styles.sectionTitle}>Bookmark</h2>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnCompact}`}
              onClick={() => navigate('/bookmarks')}
            >
              Vedi tutti
            </button>
          </div>

          <div className={styles.bmChips} role="tablist" aria-label="Categorie bookmark">
            {BOOKMARK_CATS.map((cat) => (
              <button
                key={cat}
                type="button"
                className={`${styles.bmChip} ${bmCat === cat ? styles.bmChipOn : ''}`}
                aria-pressed={bmCat === cat}
                onClick={() => setBmCat(cat)}
              >
                {cat}
              </button>
            ))}
          </div>

          <div className={styles.bmList}>
            {visibleBookmarks.length === 0 ? (
              <p className={styles.mute} style={{ padding: '8px 2px' }}>
                {bmCat === 'Preferiti'
                  ? 'Niente qui. Tocca la stella su un titolo in una categoria per aggiungerlo ai preferiti.'
                  : `Nessun elemento salvato in ${bmCat}.`}
              </p>
            ) : (
              visibleBookmarks.map((entry) => (
                <div
                  key={entry.id}
                  className={styles.itemRow}
                  role="button"
                  tabIndex={0}
                  onClick={() => handleOpenBookmark(entry)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      handleOpenBookmark(entry);
                    }
                  }}
                >
                  {entry.thumbUrl ? (
                    <img className={styles.itemThumb} src={entry.thumbUrl} alt={entry.title} loading="lazy" />
                  ) : (
                    <span className={styles.itemPh}>
                      {entry.kind === 'manga' ? <BookOpen size={18} /> : null}
                    </span>
                  )}
                  <div className={styles.itemInfo}>
                    <b className={styles.itemTitle} title={entry.title}>
                      {entry.title}
                    </b>
                    <span className={styles.itemSub} title={entry.detail}>
                      {entry.detail}
                    </span>
                  </div>
                  <button
                    type="button"
                    className={`${styles.pinBtn} ${entry.pinned ? styles.pinBtnOn : ''}`}
                    aria-label={entry.pinned ? 'Togli dai preferiti' : 'Aggiungi ai preferiti'}
                    title={entry.pinned ? 'Togli dai preferiti' : 'Aggiungi ai preferiti'}
                    onClick={(e) => {
                      e.stopPropagation();
                      void handleTogglePin(entry);
                    }}
                  >
                    <Star size={16} fill={entry.pinned ? 'currentColor' : 'none'} strokeWidth={1.9} />
                  </button>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      {/* MODALE PERSONALIZZA BANNER */}
      {customizeOpen ? (
        <div
          className={styles.modalBackdrop}
          role="dialog"
          aria-modal="true"
          aria-label="Personalizza il banner"
          onClick={() => setCustomizeOpen(false)}
        >
          <div className={styles.modalCard} onClick={(e) => e.stopPropagation()}>
            <div className={styles.modalHead}>
              <h2 className={styles.sectionTitle}>Personalizza il banner</h2>
              <button
                type="button"
                className={`${styles.btn} ${styles.btnCompact}`}
                onClick={() => setCustomizeOpen(false)}
                aria-label="Chiudi"
              >
                <X size={14} />
              </button>
            </div>

            <label className={styles.modalLabel}>
              <span>Mostra nel banner</span>
              <select
                className={styles.modalSelect}
                value={bannerCfg.mode}
                onChange={(e) =>
                  setBannerCfg((prev) => ({
                    ...prev,
                    mode: e.target.value as BannerMode,
                  }))
                }
              >
                <option value="series">Una mia serie</option>
                <option value="live">Ultima diretta Twitch</option>
                <option value="anime">Un anime</option>
                <option value="wp">WatchParty</option>
              </select>
            </label>

            {bannerCfg.mode === 'series' && tvSeriesOptions.length > 0 ? (
              <label className={styles.modalLabel}>
                <span>Serie da mostrare</span>
                <select
                  className={styles.modalSelect}
                  value={selectedSeriesBm?.id || ''}
                  onChange={(e) => setBannerCfg((prev) => ({ ...prev, seriesId: e.target.value }))}
                >
                  {tvSeriesOptions.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            {bannerCfg.mode === 'anime' && animeOptions.length > 0 ? (
              <label className={styles.modalLabel}>
                <span>Anime da mostrare</span>
                <select
                  className={styles.modalSelect}
                  value={selectedAnimeBm?.id || ''}
                  onChange={(e) => setBannerCfg((prev) => ({ ...prev, animeId: e.target.value }))}
                >
                  {animeOptions.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.title}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            <label className={styles.modalCheck}>
              <input
                type="checkbox"
                checked={bannerCfg.showWatchParty}
                onChange={(e) =>
                  setBannerCfg((prev) => ({ ...prev, showWatchParty: e.target.checked }))
                }
              />
              <span>Mostra pulsante &ldquo;Guarda in WatchParty&rdquo;</span>
            </label>

            <div className={styles.modalFoot}>
              <button
                type="button"
                className={`${styles.btn} ${styles.btnMain}`}
                onClick={() => setCustomizeOpen(false)}
              >
                Fatto
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
