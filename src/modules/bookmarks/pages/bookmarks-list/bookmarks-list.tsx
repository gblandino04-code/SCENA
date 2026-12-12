import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bell,
  BellRing,
  Check,
  CheckCheck,
  ChevronDown,
  ChevronUp,
  Minus,
  MoreHorizontal,
  Pin,
  Play,
  Plus,
  Radio,
  RefreshCw,
  RotateCcw,
  Star,
  Trash2,
  Users,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { buildPlayerUrl } from '@/modules/player';
import { useSettings } from '@/modules/settings/hooks/useSettings';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { IBookmarkItem, ITwitchStreamCard } from '@/shared/types/scena.types';
import { formatDuration, formatRelativeCheck, formatViewers, getSourceLabel } from '@/shared/utils/format';
import { bookmarkKeys } from '../../hooks/bookmarkKeys';
import { useBookmarkMutations, useBookmarks } from '../../hooks/useBookmarks';
import { type BookmarkFilterTab, useBookmarksUiStore } from '../../stores/bookmarks.store';
import styles from './bookmarks-list.module.css';
import { MangaBookmarkRow, buildMangaBookmarkItems, getMangaEntryFromItem, useMangaOverviewForBookmarks } from '../../components/MangaBookmarksSection';

const FILTER_TABS: Array<{ id: BookmarkFilterTab; label: string }> = [
  { id: 'all', label: 'In corso' },
  { id: 'anime', label: 'Anime' },
  { id: 'movies', label: 'Film' },
  { id: 'tv', label: 'Serie TV' },
  { id: 'sport', label: 'Sport' },
  { id: 'twitch', label: 'Twitch' },
  { id: 'youtube', label: 'YouTube' },
  { id: 'manga', label: 'Manga' },
  { id: 'watched', label: 'Visti' },
];

function formatLiveUptime(startedAt?: string, nowMs = Date.now()): string {
  if (!startedAt) return '';
  const ts = Date.parse(startedAt);
  if (!Number.isFinite(ts) || ts <= 0) return '';
  const sec = Math.max(0, Math.floor((nowMs - ts) / 1000));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m`;
  return `${Math.max(1, m)}m`;
}

function isTwitchStreamerBookmark(item: IBookmarkItem): boolean {
  if (item.source !== 'twitch') return false;
  const extra = (item.extra || {}) as Record<string, unknown>;
  return !extra.vodId;
}

function isLiveTwitchStreamer(item: IBookmarkItem): boolean {
  return isTwitchStreamerBookmark(item) && Boolean(item.twitch_is_live);
}

function isOfflineTwitchStreamer(item: IBookmarkItem): boolean {
  if (!isTwitchStreamerBookmark(item)) return false;
  if (Boolean(item.twitch_is_live)) return false;
  // Mai trattare come offline confermato (né spostare in fondo) se lo stato è pending o stale
  if (Boolean(item.twitch_status_pending) || Boolean(item.twitch_status_stale)) return false;
  return true;
}

/** Login Twitch del bookmark streamer (per recuperare l'immagine profilo anche quando è offline). */
function resolveStreamerLogin(item: IBookmarkItem): string {
  const extra = (item.extra || {}) as Record<string, unknown>;
  return String(item.twitch_login || extra.twitch_login || item.media_id || item.slug || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_]/g, '');
}

/** Anteprime temporanee della live: a stream finito Twitch restituisce il riquadro grigio con la telecamera. */
function isTwitchTempPreview(url: string): boolean {
  return /previews-ttv\/live_user_|404_preview|404_processing|\/_404\//i.test(url || '');
}

function isTvBookmark(item: IBookmarkItem): boolean {
  if (item.source !== 'movies_tv') return false;
  if (item.category === 'tv') return true;
  if (String(item.extra?.type || '').toLowerCase() === 'tv') return true;
  if ((item.seasons_info?.length || 0) > 0) return true;
  if ((item.known_seasons || 0) > 0) return true;
  return false;
}

function isWatchedBookmark(item: IBookmarkItem): boolean {
  return item.watched_state === 'watched';
}

function matchesTab(item: IBookmarkItem, tab: BookmarkFilterTab): boolean {
  if (tab === 'watched') return isWatchedBookmark(item);
  if (isWatchedBookmark(item)) return false;
  // «In corso»: i manga di serie concluse restano solo nella scheda «Manga»
  if (tab === 'all') return !(item.source === 'manga' && item.series_status === 'completed');
  if (tab === 'anime') return item.source === 'anime';
  if (tab === 'tv') return isTvBookmark(item);
  if (tab === 'movies') return item.source === 'movies_tv' && !isTvBookmark(item);
  if (tab === 'sport') return item.source === 'sport';
  if (tab === 'twitch') return item.source === 'twitch';
  if (tab === 'youtube') return item.source === 'youtube';
  if (tab === 'manga') return item.source === 'manga';
  return true;
}

function getCategoryLabel(item: IBookmarkItem, isTv: boolean): string {
  if (item.source === 'movies_tv') {
    return isTv ? 'Serie TV' : 'Film';
  }
  return getSourceLabel(item.source);
}

export function BookmarksPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const activeTab = useBookmarksUiStore((s) => s.activeTab);
  const setActiveTab = useBookmarksUiStore((s) => s.setActiveTab);

  const { data: settingsResp } = useSettings();
  const twitchV2Enabled = settingsResp?.settings?.bookmarks_twitch_v2 !== false;
  const twitchRefreshSec = settingsResp?.settings?.bookmarks_twitch_refresh_sec ?? 60;
  const twitchLiveOnTop = settingsResp?.settings?.bookmarks_twitch_live_on_top !== false;
  const showStaleBadge = settingsResp?.settings?.bookmarks_twitch_show_stale_badge !== false;
  const autoPollMs: number | false = twitchV2Enabled && twitchRefreshSec > 0 ? twitchRefreshSec * 1000 : false;

  const { data, isLoading, error, refetch } = useBookmarks(true, autoPollMs);
  const { upsert, remove, togglePin, reorderPinned, checkNow, markSeen, updateWatched, setWatchedState } = useBookmarkMutations();
  const [editingPinned, setEditingPinned] = useState(false);
  const [refreshingTwitch, setRefreshingTwitch] = useState(false);
  const [liveClockMs, setLiveClockMs] = useState(() => Date.now());

  useEffect(() => {
    const id = window.setInterval(() => setLiveClockMs(Date.now()), 30000);
    return () => window.clearInterval(id);
  }, []);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [confirmRemoveId, setConfirmRemoveId] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!openMenuId) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (target?.closest('[data-bm-menu-root="true"]')) return;
      setOpenMenuId(null);
      setConfirmRemoveId(null);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpenMenuId(null);
        setConfirmRemoveId(null);
      }
    };
    document.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [openMenuId]);

  const twitchFavsQuery = useQuery({
    queryKey: ['twitch', 'favorites'],
    queryFn: () => scenaClient.getTwitchFavorites(),
    staleTime: 30_000,
    refetchInterval: autoPollMs,
    enabled: twitchV2Enabled,
  });

  const toggleTwitchFav = useMutation({
    mutationFn: (channel: string) => scenaClient.toggleTwitchFavorite(channel),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['twitch', 'favorites'] });
    },
  });

  // Manga seguiti nella stessa lista dei Bookmark: stesso ordinamento (pinnati → novità → ultima attività)
  const mangaOverview = useMangaOverviewForBookmarks();
  const items = [...(data?.items ?? []), ...buildMangaBookmarkItems(mangaOverview.data)];
  const query = committedSearch.toLowerCase();

  // Immagine profilo dei canali Twitch salvati: il backend la recupera anche per i canali offline,
  // così non si vedono più le iniziali al posto della foto.
  const [brokenAvatars, setBrokenAvatars] = useState<Record<string, boolean>>({});
  const streamerLogins = Array.from(
    new Set(items.filter(isTwitchStreamerBookmark).map(resolveStreamerLogin).filter(Boolean))
  )
    .sort()
    .slice(0, 40);
  const twitchAvatarsQuery = useQuery({
    queryKey: ['bookmarks', 'twitch-avatars', streamerLogins.join(',')],
    queryFn: () => scenaClient.getTwitchCovers(streamerLogins.map((lg) => ({ key: lg, login: lg }))),
    enabled: streamerLogins.length > 0,
    staleTime: 3_600_000,
    retry: 1,
  });
  const twitchAvatarByLogin: Record<string, string> = {};
  for (const [lg, info] of Object.entries(twitchAvatarsQuery.data?.covers || {})) {
    if (info?.avatar_url) twitchAvatarByLogin[lg] = info.avatar_url;
  }

  const allLiveFavorites = (twitchFavsQuery.data?.streams ?? []).filter((s) => s.is_live);
  const filteredLiveFavorites = allLiveFavorites.filter((s) => {
    if (!query) return true;
    return (
      s.display_name.toLowerCase().includes(query) ||
      s.login.toLowerCase().includes(query) ||
      s.title.toLowerCase().includes(query) ||
      s.game.toLowerCase().includes(query)
    );
  });

  const handleToggleTracking = (item: IBookmarkItem) => {
    upsert.mutate({
      ...item,
      track_releases: !item.track_releases,
    });
  };

  const tabCounts: Record<BookmarkFilterTab, number> = {
    all: items.filter((it) => matchesTab(it, 'all')).length,
    anime: items.filter((it) => matchesTab(it, 'anime')).length,
    movies: items.filter((it) => matchesTab(it, 'movies')).length,
    tv: items.filter((it) => matchesTab(it, 'tv')).length,
    sport: items.filter((it) => matchesTab(it, 'sport')).length,
    twitch: items.filter((it) => matchesTab(it, 'twitch')).length + allLiveFavorites.length,
    youtube: items.filter((it) => matchesTab(it, 'youtube')).length,
    manga: items.filter((it) => matchesTab(it, 'manga')).length,
    watched: items.filter((it) => matchesTab(it, 'watched')).length,
  };

  const filtered = items
    .filter((item) => {
      if (!matchesTab(item, activeTab)) return false;
      if (query && !item.title.toLowerCase().includes(query)) return false;
      return true;
    })
    .sort((a, b) => {
      const aOffline = isOfflineTwitchStreamer(a);
      const bOffline = isOfflineTwitchStreamer(b);
      if (aOffline !== bOffline) return aOffline ? 1 : -1;

      const aPin = Boolean(a.pinned);
      const bPin = Boolean(b.pinned);
      if (aPin !== bPin) return bPin ? 1 : -1;
      if (aPin && bPin) {
        const ao = a.pin_order && a.pin_order > 0 ? a.pin_order : 999999;
        const bo = b.pin_order && b.pin_order > 0 ? b.pin_order : 999999;
        if (ao !== bo) return ao - bo;
        return (a.created_at || 0) - (b.created_at || 0);
      }
      if (twitchLiveOnTop) {
        const aLive = isLiveTwitchStreamer(a);
        const bLive = isLiveTwitchStreamer(b);
        if (aLive !== bLive) return aLive ? -1 : 1;
        if (aLive && bLive) {
          const vDiff = (b.twitch_viewers || 0) - (a.twitch_viewers || 0);
          if (vDiff !== 0) return vDiff;
        }
      }
      const notifDiff = Number(Boolean(b.notify_new_release)) - Number(Boolean(a.notify_new_release));
      if (notifDiff !== 0) return notifDiff;
      const relDiff = Number(Boolean(b.has_new_release)) - Number(Boolean(a.has_new_release));
      if (relDiff !== 0) return relDiff;
      return (b.updated_at || b.created_at || 0) - (a.updated_at || a.created_at || 0);
    });

  const pinnedFiltered = filtered.filter((x) => Boolean(x.pinned) && !isOfflineTwitchStreamer(x));

  const handleWatchStreamer = (stream: ITwitchStreamCard) => {
    navigate(
      buildPlayerUrl({
        source: 'twitch',
        mediaId: stream.login,
        title: stream.title || stream.display_name,
        subtitle: stream.game || stream.display_name,
        coverUrl: stream.thumbnail_url || stream.avatar_url,
      })
    );
  };

  const resolveNextEpisodeInfo = (item: IBookmarkItem) => {
    const isTv = isTvBookmark(item);
    const isEpisodic = item.source === 'anime' || isTv;
    const extra = item.extra || {};
    const trackedSeason = Math.max(1, item.tracked_season || Number(extra.seasonNumber || 1) || 1);
    const knownEps = Math.max(0, item.known_episodes || 0);
    const watchedEps = Math.max(0, item.watched_episodes ?? 0);
    const curEp = item.current_episode;

    if (!isEpisodic) {
      return {
        isEpisodic: false,
        season: undefined as number | undefined,
        episode: undefined as number | undefined,
        episodeId: undefined as number | undefined,
        startPosSec: !isWatchedBookmark(item) && item.progress_sec > 3 ? item.progress_sec : 0,
      };
    }

    const nextUnseenEp =
      knownEps > 0
        ? watchedEps < knownEps
          ? watchedEps + 1
          : knownEps
        : watchedEps > 0
          ? watchedEps + 1
          : 1;

    const epKey = `s${trackedSeason}:e${nextUnseenEp}`;
    const epProg = item.episode_progress?.[epKey];
    const isSameAsCurrent =
      curEp &&
      (curEp.season || trackedSeason) === trackedSeason &&
      curEp.episode === nextUnseenEp;

    let startSec = 0;
    let epId: number | undefined = undefined;
    if (!isWatchedBookmark(item)) {
      if (epProg && !epProg.completed && epProg.progress_sec > 3) {
        startSec = epProg.progress_sec;
      } else if (isSameAsCurrent && item.progress_sec > 3) {
        startSec = item.progress_sec;
      }
      if (isSameAsCurrent && curEp?.episode_id) {
        epId = curEp.episode_id;
      } else if (
        Number(extra.seasonNumber || trackedSeason) === trackedSeason &&
        Number(extra.episodeNumber || 0) === nextUnseenEp &&
        extra.episodeId
      ) {
        epId = Number(extra.episodeId);
      }
    }

    return {
      isEpisodic: true,
      season: trackedSeason,
      episode: nextUnseenEp,
      episodeId: epId,
      startPosSec: startSec,
    };
  };

  const handleWatch = (item: IBookmarkItem) => {
    const isTv = isTvBookmark(item);
    const info = resolveNextEpisodeInfo(item);
    if (item.has_new_release && !info.isEpisodic) markSeen.mutate(item.id);
    const extra = item.extra || {};
    const mediaId =
      item.source === 'anime' && info.episode
        ? `${item.slug || item.media_id.split(':')[0]}:${info.episode}`
        : isTwitchStreamerBookmark(item) && item.twitch_login
          ? item.twitch_login
          : item.media_id;
    const params = new URLSearchParams({ source: item.source, mediaId, title: item.title });
    if (item.slug) params.set('slug', item.slug);
    if (item.cover_url) params.set('coverUrl', item.cover_url);
    if (info.startPosSec > 0) params.set('startPosSec', String(info.startPosSec));
    if (extra.type) params.set('mediaType', String(extra.type));
    if (info.season && isTv) params.set('seasonNumber', String(info.season));
    if (info.episodeId) params.set('episodeId', String(info.episodeId));
    if (info.episode) params.set('episodeNumber', String(info.episode));
    if (extra.lang) params.set('lang', String(extra.lang));
    if (extra.sportType) params.set('sportType', String(extra.sportType));
    if (extra.vodId) params.set('vodId', String(extra.vodId));
    navigate(`/player?${params.toString()}`);
  };

  const showLiveStreamersSection =
    (activeTab === 'all' || activeTab === 'twitch') && filteredLiveFavorites.length > 0;

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <div className={styles.headerMeta}>
          <h1>Bookmark</h1>
          <p className={styles.subtitle}>
            Controllo automatico ogni 15 minuti (notifiche solo per serie e anime in corso) · Ultimo controllo:{' '}
            {formatRelativeCheck(data?.last_check_ts || 0)}
          </p>
        </div>

        <button
          type="button"
          className="sc-btn-primary"
          onClick={async () => {
            checkNow.mutate();
            void twitchFavsQuery.refetch();
            setRefreshingTwitch(true);
            try {
              const fresh = await scenaClient.getBookmarks(true);
              queryClient.setQueryData(bookmarkKeys.list(), fresh);
            } catch {
              void refetch();
            } finally {
              setRefreshingTwitch(false);
            }
          }}
          disabled={checkNow.isPending || refreshingTwitch || Boolean(data?.checking)}
        >
          <RefreshCw size={15} />
          {checkNow.isPending || refreshingTwitch || data?.checking ? 'Controllo in corso…' : 'Controlla ora'}
        </button>
      </div>

      <div className={styles.tabs} role="tablist" aria-label="Filtri Bookmark">
        {FILTER_TABS.map((tab) => {
          const count = tabCounts[tab.id];
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              className={`${styles.tabBtn} ${activeTab === tab.id ? styles.tabBtnActive : ''}`}
              onClick={() => setActiveTab(tab.id)}
            >
              {tab.label}
              {count > 0 ? ` (${count})` : ''}
            </button>
          );
        })}
        <button
          type="button"
          className={`${styles.editPinnedBtn} ${editingPinned ? styles.editPinnedBtnActive : ''}`}
          onClick={() => setEditingPinned((v) => !v)}
          title="Riordina i contenuti pinnati"
        >
          {editingPinned ? 'Fine' : 'Modifica'}
        </button>
      </div>

      {remove.error ? (
        <div className={styles.errorBanner} role="alert">
          Impossibile rimuovere il bookmark:{' '}
          {remove.error instanceof Error ? remove.error.message : 'errore imprevisto.'}
        </div>
      ) : null}

      {showLiveStreamersSection ? (
        <section className={styles.liveSection} aria-label="Streamer preferiti in live">
          <div className={styles.liveSectionHeader}>
            <h2 className={styles.liveSectionTitle}>
              <Radio size={16} className={styles.liveDotIcon} />
              <span>Streamer preferiti in live</span>
              <span className={styles.liveCountPill}>{filteredLiveFavorites.length}</span>
            </h2>
            <button
              type="button"
              className="sc-btn-link"
              onClick={() => navigate('/twitch')}
              style={{ fontSize: 12 }}
            >
              Vai a Twitch →
            </button>
          </div>

          <div className={styles.liveGrid}>
            {filteredLiveFavorites.map((st) => (
              <article key={st.login} className={`ft-card ${styles.liveCard}`}>
                <button
                  type="button"
                  className={styles.liveThumbBtn}
                  onClick={() => handleWatchStreamer(st)}
                  aria-label={`Guarda ${st.display_name} in diretta`}
                >
                  {st.thumbnail_url ? (
                    <img
                      className={styles.liveThumbImg}
                      src={st.thumbnail_url}
                      alt={st.display_name}
                      loading="lazy"
                    />
                  ) : (
                    <div className={styles.liveThumbFallback}>{st.display_name}</div>
                  )}
                  <span className={styles.liveBadge}>● LIVE</span>
                  <span className={styles.liveViewersBadge}>
                    <Users size={11} />
                    {formatViewers(st.viewers)}
                  </span>
                </button>

                <div className={styles.liveCardBody}>
                  <div className={styles.liveCardTop}>
                    {st.avatar_url ? (
                      <img className={styles.liveAvatar} src={st.avatar_url} alt={st.display_name} loading="lazy" />
                    ) : null}
                    <div className={styles.liveMetaCol}>
                      <button
                        type="button"
                        className={styles.liveNameBtn}
                        onClick={() => handleWatchStreamer(st)}
                        title={st.display_name}
                      >
                        {st.display_name}
                      </button>
                      <span className={styles.liveGame}>{st.game || 'Twitch Live'}</span>
                    </div>
                    <button
                      type="button"
                      className={styles.unfavBtn}
                      onClick={() => toggleTwitchFav.mutate(st.login)}
                      title="Rimuovi dai preferiti Twitch"
                      aria-label={`Rimuovi ${st.display_name} dai preferiti`}
                    >
                      <Star size={14} fill="currentColor" />
                    </button>
                  </div>
                  {st.title ? (
                    <p className={styles.liveStreamTitle} title={st.title}>
                      {st.title}
                    </p>
                  ) : null}
                </div>
              </article>
            ))}
          </div>
        </section>
      ) : null}

      {error ? (
        <ErrorCard
          variant="offline"
          title="Impossibile caricare i Bookmark"
          detail={error instanceof Error ? error.message : 'Errore di comunicazione con il backend locale.'}
          primaryLabel="Riprova"
          onPrimary={() => refetch()}
        />
      ) : isLoading ? (
        <p className={styles.subtitle}>Caricamento segnalibri…</p>
      ) : filtered.length === 0 ? (
        showLiveStreamersSection ? null : (
          <ErrorCard
            variant="empty"
            title={committedSearch ? `Nessun risultato per «${committedSearch}»` : 'Nessun Bookmark in questa categoria'}
            detail={
              committedSearch
                ? 'Nessun contenuto salvato corrisponde alla ricerca corrente.'
                : 'Salva film, serie TV, anime, partite, canali o video dalle schede sorgente o dal Player per ritrovarli qui.'
            }
            primaryLabel={committedSearch ? 'Pulisci ricerca' : 'Vai alla Home'}
            onPrimary={committedSearch ? clearSearch : () => navigate('/')}
          />
        )
      ) : (
        <div className={styles.list} ref={listRef}>
          {filtered.map((item) => {
            const mangaEntry = getMangaEntryFromItem(item, mangaOverview.data);
            if (mangaEntry) {
              return <MangaBookmarkRow key={item.id} entry={mangaEntry} classes={styles} />;
            }
            const progressText =
              item.progress_label || (item.progress_sec > 0 ? formatDuration(item.progress_sec) : '');
            const isTwitchStreamer = isTwitchStreamerBookmark(item);
            const twitchLive = isTwitchStreamer && Boolean(item.twitch_is_live);
            // Foto profilo: dato del bookmark → salvata in extra → recuperata dal backend → copertina (se non è un'anteprima live)
            const twitchAvatarCandidates = isTwitchStreamer
              ? [
                  item.twitch_avatar_url || '',
                  String((item.extra || {}).twitch_avatar_url || ''),
                  twitchAvatarByLogin[resolveStreamerLogin(item)] || '',
                  !isTwitchTempPreview(item.cover_url || '') ? item.cover_url || '' : '',
                ].filter((u) => Boolean(u) && !brokenAvatars[u])
              : [];
            const twitchAvatarSrc = twitchAvatarCandidates[0] || '';
            const twitchUptime = twitchLive ? formatLiveUptime(item.twitch_started_at, liveClockMs) : '';
            const coverClass = item.aspect === '2:3' ? styles.cover2x3 : styles.cover16x9;
            const isTv = isTvBookmark(item);
            const showEpTracker = item.source === 'anime' || isTv;
            const canTrack = item.source === 'movies_tv' || item.source === 'anime';

            const seasonsInfo = Array.isArray(item.seasons_info) ? item.seasons_info : [];
            const rawTracked = Math.max(1, item.tracked_season || Number(item.extra?.seasonNumber || 1) || 1);
            const validSeasonNums = seasonsInfo.map((s) => s.number);
            const maxRealSeason =
              validSeasonNums.length > 0
                ? validSeasonNums[validSeasonNums.length - 1]
                : Math.max(1, item.known_seasons || rawTracked);
            const trackedSeason =
              validSeasonNums.length > 0
                ? validSeasonNums.includes(rawTracked)
                  ? rawTracked
                  : validSeasonNums[validSeasonNums.length - 1]
                : Math.min(rawTracked, maxRealSeason);

            const totalSeasons = seasonsInfo.length > 0 ? seasonsInfo.length : maxRealSeason;
            const seasonOptions: Array<{ number: number; label: string }> =
              seasonsInfo.length > 0
                ? seasonsInfo.map((s) => ({
                  number: s.number,
                  label:
                    s.episodes_count > 0
                      ? `Stagione ${s.number} di ${totalSeasons} (${s.episodes_count} ep.)`
                      : `Stagione ${s.number} di ${totalSeasons}`,
                }))
                : Array.from({ length: maxRealSeason }, (_, idx) => ({
                  number: idx + 1,
                  label: totalSeasons > 1 ? `Stagione ${idx + 1} di ${totalSeasons}` : `Stagione ${idx + 1}`,
                }));

            const knownEps = Math.max(0, item.known_episodes || 0);
            const watchedEps = Math.max(0, item.watched_episodes ?? 0);
            const unseenEps =
              typeof item.unseen_episodes === 'number'
                ? Math.max(0, item.unseen_episodes)
                : Math.max(0, knownEps - watchedEps);
            const epProgressPct = knownEps > 0 ? Math.min(100, Math.max(0, (watchedEps / knownEps) * 100)) : 0;

            const isPinned = Boolean(item.pinned);
            const isWatched = isWatchedBookmark(item);
            const isMenuOpen = openMenuId === item.id;
            const isConfirmingRemove = confirmRemoveId === item.id;

            const nextInfo = resolveNextEpisodeInfo(item);
            const watchBtnLabel = isWatched
              ? 'Riguarda'
              : showEpTracker && nextInfo.episode
                ? nextInfo.startPosSec > 3
                  ? isTv
                    ? `Continua S${nextInfo.season || trackedSeason} · E${nextInfo.episode} (${formatDuration(nextInfo.startPosSec)})`
                    : `Continua Ep. ${nextInfo.episode} (${formatDuration(nextInfo.startPosSec)})`
                  : unseenEps > 0 || watchedEps > 0
                    ? isTv
                      ? `Continua S${nextInfo.season || trackedSeason} · E${nextInfo.episode}`
                      : `Continua Ep. ${nextInfo.episode}`
                    : 'Guarda'
                : nextInfo.startPosSec > 3
                  ? `Riprendi (${formatDuration(nextInfo.startPosSec)})`
                  : 'Guarda';

            const trackingStatusLabel =
              item.series_status === 'completed'
                ? 'Conclusa'
                : item.is_upcoming
                  ? 'In uscita'
                  : 'In corso';

            const trackingStatusClass =
              item.series_status === 'completed'
                ? styles.metaStatusMuted
                : item.is_upcoming
                  ? styles.metaStatusUpcoming
                  : styles.metaStatusLive;

            const epStatusText =
              unseenEps > 0
                ? `+${unseenEps} da vedere`
                : knownEps > 0 && (item.series_status === 'ongoing' || item.is_ongoing)
                  ? 'In attesa di nuovi episodi'
                  : knownEps > 0 && watchedEps >= knownEps
                    ? 'Completato'
                    : '0 nuovi';

            const pinIdx = isPinned ? pinnedFiltered.findIndex((x) => x.id === item.id) : -1;
            const canMoveUp = isPinned && pinIdx > 0;
            const canMoveDown = isPinned && pinIdx >= 0 && pinIdx < pinnedFiltered.length - 1;

            return (
              <article
                key={item.id}
                className={`${styles.row} ${isPinned ? styles.rowPinned : ''} ${isMenuOpen ? styles.rowMenuOpen : ''}`}
              >
                <div className={styles.mediaCluster}>
                  {editingPinned && isPinned ? (
                    <div className={styles.pinOrderControls}>
                      <button
                        type="button"
                        className={styles.pinOrderBtn}
                        disabled={!canMoveUp || reorderPinned.isPending}
                        onClick={() => reorderPinned.mutate({ id: item.id, direction: 'up' })}
                        title="Sposta in alto"
                        aria-label={`Sposta ${item.title} in alto`}
                      >
                        <ChevronUp size={15} />
                      </button>
                      <button
                        type="button"
                        className={styles.pinOrderBtn}
                        disabled={!canMoveDown || reorderPinned.isPending}
                        onClick={() => reorderPinned.mutate({ id: item.id, direction: 'down' })}
                        title="Sposta in basso"
                        aria-label={`Sposta ${item.title} in basso`}
                      >
                        <ChevronDown size={15} />
                      </button>
                    </div>
                  ) : null}

                  {isTwitchStreamer ? (
                    twitchAvatarSrc ? (
                      <img
                        className={`${styles.coverTwitchAvatar} ${twitchLive ? styles.coverTwitchAvatarLive : ''}`}
                        src={twitchAvatarSrc}
                        alt={item.twitch_display_name || item.title}
                        loading="lazy"
                        referrerPolicy="no-referrer"
                        onError={() => setBrokenAvatars((prev) => ({ ...prev, [twitchAvatarSrc]: true }))}
                      />
                    ) : (
                      <div className={`${styles.coverTwitchAvatar} ${styles.coverFallback}`}>
                        {(item.twitch_display_name || item.title || 'TW').slice(0, 2).toUpperCase()}
                      </div>
                    )
                  ) : item.cover_url ? (
                    <img className={coverClass} src={item.cover_url} alt={item.title} loading="lazy" />
                  ) : (
                    <div className={`${coverClass} ${styles.coverFallback}`}>{getSourceLabel(item.source)}</div>
                  )}
                </div>

                <div className={styles.info}>
                  <div className={styles.titleRow} title={item.twitch_display_name || item.title}>
                    {isPinned ? <Pin size={13} className={styles.titlePinIcon} aria-hidden="true" /> : null}
                    <span className={styles.title}>{isTwitchStreamer ? (item.twitch_display_name || item.title) : item.title}</span>
                    {twitchLive ? (
                      <span className={styles.bmTwitchLiveBadge}>
                        <span className={styles.bmTwitchLiveDot} aria-hidden="true" />
                        LIVE
                      </span>
                    ) : null}
                    {isTwitchStreamer && showStaleBadge && item.twitch_status_stale ? (
                      <span className={styles.bmTwitchStaleBadge} title="Impossibile aggiornare da Twitch: viene mostrato l'ultimo stato noto">
                        Stato non aggiornato
                      </span>
                    ) : null}
                  </div>

                  {twitchLive && item.twitch_stream_title ? (
                    <div className={styles.bmTwitchStreamTitle} title={item.twitch_stream_title}>
                      {item.twitch_stream_title}
                    </div>
                  ) : null}

                  <div className={styles.meta}>
                    {isTwitchStreamer ? (
                      twitchLive ? (
                        <>
                          {item.twitch_category ? <span>{item.twitch_category}</span> : <span>Twitch</span>}
                          <span className={styles.metaDot} aria-hidden="true">·</span>
                          <span className={styles.bmTwitchViewers}>
                            <Users size={12} aria-hidden="true" />
                            <span>{formatViewers(item.twitch_viewers || 0)}</span>
                          </span>
                          {twitchUptime ? (
                            <>
                              <span className={styles.metaDot} aria-hidden="true">·</span>
                              <span>In live da {twitchUptime}</span>
                            </>
                          ) : null}
                        </>
                      ) : !twitchV2Enabled ? (
                        <>
                          <span>Twitch</span>
                          <span className={styles.metaDot} aria-hidden="true">·</span>
                          <span className={styles.metaStatusMuted}>Controllo live disattivato</span>
                        </>
                      ) : item.twitch_status_pending ? (
                        <>
                          <span>Twitch</span>
                          <span className={styles.metaDot} aria-hidden="true">·</span>
                          <span className={styles.metaStatusMuted}>
                            {item.twitch_status_stale ? 'Stato non disponibile' : 'Verifica stato…'}
                          </span>
                        </>
                      ) : (
                        <>
                          <span>Twitch</span>
                          <span className={styles.metaDot} aria-hidden="true">·</span>
                          <span className={styles.metaStatusMuted}>Offline</span>
                        </>
                      )
                    ) : (
                      <span>{getCategoryLabel(item, isTv)}</span>
                    )}

                    {!showEpTracker && progressText ? (
                      <>
                        <span className={styles.metaDot} aria-hidden="true">·</span>
                        <span>{progressText}</span>
                      </>
                    ) : null}

                    {isTv && seasonOptions.length > 1 ? (
                      <>
                        <span className={styles.metaDot} aria-hidden="true">·</span>
                        <select
                          className={styles.seasonSelect}
                          value={trackedSeason}
                          aria-label={`Seleziona stagione per ${item.title}`}
                          onChange={(e) => {
                            const nextSeason = Number(e.target.value);
                            if (Number.isFinite(nextSeason) && nextSeason >= 1) {
                              updateWatched.mutate({ id: item.id, season: nextSeason });
                            }
                          }}
                        >
                          {seasonOptions.map((opt) => (
                            <option key={opt.number} value={opt.number}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </>
                    ) : isTv && totalSeasons === 1 ? (
                      <>
                        <span className={styles.metaDot} aria-hidden="true">·</span>
                        <span>Stagione 1</span>
                      </>
                    ) : null}

                    {item.track_releases ? (
                      <>
                        <span className={styles.metaDot} aria-hidden="true">·</span>
                        <span
                          className={trackingStatusClass}
                          title={
                            item.series_status === 'completed'
                              ? 'Serie conclusa — nessuna notifica automatica'
                              : 'Controllo automatico nuove uscite attivo'
                          }
                        >
                          <Bell size={12} aria-hidden="true" />
                          <span>{trackingStatusLabel}</span>
                        </span>
                      </>
                    ) : null}
                  </div>

                  {showEpTracker ? (
                    <div className={styles.progRow}>
                      <div className={styles.stepper}>
                        <button
                          type="button"
                          className={styles.stepperBtn}
                          onClick={() => updateWatched.mutate({ id: item.id, delta: -1 })}
                          disabled={watchedEps <= 0}
                          title="Un episodio in meno"
                          aria-label="Un episodio in meno"
                        >
                          <Minus size={14} />
                        </button>
                        <b className={styles.stepperValue}>
                          {watchedEps}
                          {knownEps > 0 ? `/${knownEps}` : ''}
                        </b>
                        <button
                          type="button"
                          className={styles.stepperBtn}
                          onClick={() => updateWatched.mutate({ id: item.id, delta: 1 })}
                          disabled={knownEps > 0 && watchedEps >= knownEps}
                          title="Ho visto un episodio"
                          aria-label="Ho visto un episodio"
                        >
                          <Plus size={14} />
                        </button>
                      </div>

                      <div className={styles.progressBar} aria-hidden="true">
                        <span className={styles.progressBarFill} style={{ width: `${epProgressPct}%` }} />
                      </div>

                      <span className={unseenEps > 0 ? styles.epStatusNew : styles.epStatusMuted}>
                        {epStatusText}
                      </span>
                    </div>
                  ) : null}
                </div>

                <div className={styles.actions}>
                  <button
                    type="button"
                    className={`${styles.iconBtn} ${isPinned ? styles.iconBtnActive : ''}`}
                    onClick={() => togglePin.mutate({ id: item.id, pinned: !isPinned })}
                    title={isPinned ? 'Rimuovi PIN' : 'Fissa in alto'}
                    aria-label={isPinned ? 'Rimuovi PIN' : 'Fissa in alto'}
                    aria-pressed={isPinned}
                  >
                    <Pin size={16} />
                  </button>

                  {canTrack ? (
                    <button
                      type="button"
                      className={`${styles.iconBtn} ${item.track_releases ? styles.iconBtnActive : ''}`}
                      onClick={() => handleToggleTracking(item)}
                      title={item.track_releases ? 'Disattiva tracking nuove uscite' : 'Segui nuove uscite'}
                      aria-label={item.track_releases ? 'Disattiva tracking nuove uscite' : 'Segui nuove uscite'}
                      aria-pressed={Boolean(item.track_releases)}
                    >
                      {item.track_releases ? <BellRing size={16} /> : <Bell size={16} />}
                    </button>
                  ) : null}

                  <button
                    type="button"
                    className={`${styles.iconBtn} ${isWatched ? styles.iconBtnDone : ''}`}
                    onClick={() =>
                      setWatchedState.mutate({
                        id: item.id,
                        watchedState: isWatched ? 'in_progress' : 'watched',
                      })
                    }
                    title={isWatched ? 'Riporta nei contenuti in corso' : 'Segna come visto'}
                    aria-label={isWatched ? 'Riporta nei contenuti in corso' : 'Segna come visto'}
                    aria-pressed={isWatched}
                  >
                    <Check size={16} />
                  </button>

                  <div className={styles.menuWrap} data-bm-menu-root="true">
                    <button
                      type="button"
                      className={`${styles.iconBtn} ${isMenuOpen ? styles.iconBtnOpen : ''}`}
                      onClick={() => {
                        setOpenMenuId((prev) => (prev === item.id ? null : item.id));
                        setConfirmRemoveId(null);
                      }}
                      title="Altre azioni"
                      aria-label="Altre azioni"
                      aria-haspopup="menu"
                      aria-expanded={isMenuOpen}
                    >
                      <MoreHorizontal size={16} />
                    </button>

                    {isMenuOpen ? (
                      <div className={styles.menu} role="menu">
                        {showEpTracker ? (
                          <>
                            <button
                              type="button"
                              role="menuitem"
                              className={styles.menuItem}
                              disabled={knownEps > 0 && watchedEps >= knownEps}
                              onClick={() => {
                                updateWatched.mutate({ id: item.id, markAll: true });
                                setOpenMenuId(null);
                                setConfirmRemoveId(null);
                              }}
                            >
                              <CheckCheck size={15} />
                              <span>Segna tutti come visti</span>
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              className={styles.menuItem}
                              disabled={watchedEps <= 0}
                              onClick={() => {
                                updateWatched.mutate({ id: item.id, reset: true });
                                setOpenMenuId(null);
                                setConfirmRemoveId(null);
                              }}
                            >
                              <RotateCcw size={15} />
                              <span>Ricomincia dall&apos;inizio</span>
                            </button>
                            <hr className={styles.menuDivider} />
                          </>
                        ) : null}

                        <button
                          type="button"
                          role="menuitem"
                          className={`${styles.menuItem} ${styles.menuItemDanger}`}
                          onClick={() => {
                            if (!isConfirmingRemove) {
                              setConfirmRemoveId(item.id);
                              return;
                            }
                            remove.mutate(item.id);
                            setOpenMenuId(null);
                            setConfirmRemoveId(null);
                          }}
                        >
                          <Trash2 size={15} />
                          <span>{isConfirmingRemove ? 'Conferma rimozione' : 'Rimuovi'}</span>
                        </button>
                      </div>
                    ) : null}
                  </div>

                  <button
                    type="button"
                    className={styles.goBtn}
                    onClick={() => handleWatch(item)}
                    title={watchBtnLabel}
                  >
                    <Play size={14} fill="currentColor" />
                    <span className={styles.goBtnLabel}>{watchBtnLabel}</span>
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
