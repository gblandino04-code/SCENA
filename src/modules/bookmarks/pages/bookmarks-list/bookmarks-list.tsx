import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bell, BellRing, Check, Pin, PinOff, Play, Radio, RefreshCw, RotateCcw, Star, Trash2, Users } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { buildPlayerUrl } from '@/modules/player';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { IBookmarkItem, ITwitchStreamCard } from '@/shared/types/scena.types';
import { formatDuration, formatRelativeCheck, formatViewers, getSourceLabel } from '@/shared/utils/format';
import { useBookmarkMutations, useBookmarks } from '../../hooks/useBookmarks';
import { type BookmarkFilterTab, useBookmarksUiStore } from '../../stores/bookmarks.store';
import styles from './bookmarks-list.module.css';

const FILTER_TABS: Array<{ id: BookmarkFilterTab; label: string }> = [
  { id: 'all', label: 'In corso' },
  { id: 'anime', label: 'Anime' },
  { id: 'movies', label: 'Film' },
  { id: 'tv', label: 'Serie TV' },
  { id: 'sport', label: 'Sport' },
  { id: 'twitch', label: 'Twitch' },
  { id: 'youtube', label: 'YouTube' },
  { id: 'watched', label: 'Visti' },
];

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
  if (tab === 'all') return true;
  if (tab === 'anime') return item.source === 'anime';
  if (tab === 'tv') return isTvBookmark(item);
  if (tab === 'movies') return item.source === 'movies_tv' && !isTvBookmark(item);
  if (tab === 'sport') return item.source === 'sport';
  if (tab === 'twitch') return item.source === 'twitch';
  if (tab === 'youtube') return item.source === 'youtube';
  return true;
}

export function BookmarksPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const activeTab = useBookmarksUiStore((s) => s.activeTab);
  const setActiveTab = useBookmarksUiStore((s) => s.setActiveTab);

  const { data, isLoading, error, refetch } = useBookmarks();
  const { upsert, remove, togglePin, checkNow, markSeen, updateWatched, setWatchedState } = useBookmarkMutations();

  const twitchFavsQuery = useQuery({
    queryKey: ['twitch', 'favorites'],
    queryFn: () => scenaClient.getTwitchFavorites(),
    staleTime: 45_000,
    refetchInterval: 60_000,
  });

  const toggleTwitchFav = useMutation({
    mutationFn: (channel: string) => scenaClient.toggleTwitchFavorite(channel),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['twitch', 'favorites'] });
    },
  });

  const items = data?.items ?? [];
  const query = committedSearch.toLowerCase();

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
    watched: items.filter((it) => matchesTab(it, 'watched')).length,
  };

  const filtered = items
    .filter((item) => {
      if (!matchesTab(item, activeTab)) return false;
      if (query && !item.title.toLowerCase().includes(query)) return false;
      return true;
    })
    .sort((a, b) => {
      const pinDiff = Number(Boolean(b.pinned)) - Number(Boolean(a.pinned));
      if (pinDiff !== 0) return pinDiff;
      const notifDiff = Number(Boolean(b.notify_new_release)) - Number(Boolean(a.notify_new_release));
      if (notifDiff !== 0) return notifDiff;
      const relDiff = Number(Boolean(b.has_new_release)) - Number(Boolean(a.has_new_release));
      if (relDiff !== 0) return relDiff;
      return (b.updated_at || b.created_at || 0) - (a.updated_at || a.created_at || 0);
    });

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

    // Primo episodio non visto: es. S2 5/6 -> episodio 6
    const nextUnseenEp =
      knownEps > 0
        ? watchedEps < knownEps
          ? watchedEps + 1
          : knownEps
        : watchedEps > 0
          ? watchedEps + 1
          : 1;

    // Se l'utente ha gia iniziato proprio questo episodio (es. S2 E6 a 3:00), riprendi da quel minutaggio!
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
          onClick={() => {
            checkNow.mutate();
            void twitchFavsQuery.refetch();
          }}
          disabled={checkNow.isPending || Boolean(data?.checking)}
        >
          <RefreshCw size={15} />
          {checkNow.isPending || data?.checking ? 'Controllo in corso…' : 'Controlla ora'}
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
        <div className={styles.list}>
          {filtered.map((item) => {
            const progressText =
              item.progress_label || (item.progress_sec > 0 ? formatDuration(item.progress_sec) : '');
            const coverClass = item.aspect === '2:3' ? styles.cover2x3 : styles.cover16x9;
            const isTv = isTvBookmark(item);
            const showEpTracker = item.source === 'anime' || isTv;

            // Costruisce SOLO le stagioni reali (nessuna stagione +1 inventata!)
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

            const seasonOptions: Array<{ number: number; label: string }> =
              seasonsInfo.length > 0
                ? seasonsInfo.map((s) => ({
                  number: s.number,
                  label: s.episodes_count > 0 ? `Stagione ${s.number} (${s.episodes_count} ep.)` : `Stagione ${s.number}`,
                }))
                : Array.from({ length: maxRealSeason }, (_, idx) => ({
                  number: idx + 1,
                  label: `Stagione ${idx + 1}`,
                }));

            const knownEps = Math.max(0, item.known_episodes || 0);
            const watchedEps = Math.max(0, item.watched_episodes ?? 0);
            const unseenEps =
              typeof item.unseen_episodes === 'number'
                ? Math.max(0, item.unseen_episodes)
                : Math.max(0, knownEps - watchedEps);
            const isPinned = Boolean(item.pinned);
            const isWatched = isWatchedBookmark(item);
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

            return (
              <article key={item.id} className={`ft-card ${styles.row} ${isPinned ? styles.rowPinned : ''}`}>
                <div className={styles.rowLeft}>
                  {item.cover_url ? (
                    <img className={coverClass} src={item.cover_url} alt={item.title} loading="lazy" />
                  ) : (
                    <div className={`${coverClass} ${styles.coverFallback}`}>{getSourceLabel(item.source)}</div>
                  )}

                  <div className={styles.info}>
                    <div className={styles.titleRow}>
                      <span className={styles.title} title={item.title}>
                        {item.title}
                      </span>
                      {isPinned ? (
                        <span className={styles.pinnedPill}>
                          <Pin size={10} />
                          Fissato
                        </span>
                      ) : null}
                      {item.has_new_release && item.release_badge ? (
                        <span className={styles.releaseBadge}>{item.release_badge}</span>
                      ) : null}
                      {item.track_releases ? (
                        <span
                          className={styles.trackingPill}
                          title={
                            item.series_status === 'completed'
                              ? 'Serie conclusa — nessuna notifica automatica'
                              : 'Controllo automatico nuove uscite attivo'
                          }
                        >
                          <BellRing size={11} />
                          {item.series_status === 'completed'
                            ? 'Conclusa'
                            : item.is_upcoming
                              ? 'In uscita'
                              : 'In corso'}
                        </span>
                      ) : null}
                    </div>
                    <p className={styles.meta}>
                      {getSourceLabel(item.source)}
                      {progressText ? ` · ${progressText}` : ''}
                      {isTv && seasonOptions.length > 1
                        ? ` · Stagione ${trackedSeason} di ${seasonOptions.length}`
                        : ''}
                      {showEpTracker && knownEps > 0 ? ` · ${watchedEps}/${knownEps} ep.` : ''}
                    </p>

                    {showEpTracker ? (
                      <div className={styles.epTrackerRow}>
                        {isTv && seasonOptions.length > 1 ? (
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
                        ) : null}
                        <span className={styles.epCounterLabel}>
                          {isTv ? `Stagione ${trackedSeason} · ` : ''}
                          <strong>
                            {watchedEps}
                            {knownEps > 0 ? `/${knownEps}` : ''}
                          </strong>
                          {knownEps > 0 ? ' ep.' : ' visti'}
                        </span>
                        <span className={unseenEps > 0 ? styles.epStatusNew : styles.epStatusZero}>
                          {unseenEps > 0
                            ? `+${unseenEps} da vedere`
                            : item.series_status === 'ongoing' && knownEps > 0
                              ? 'In attesa di nuovi episodi'
                              : '0 nuovi'}
                        </span>
                        <div className={styles.epBtnGroup}>
                          {watchedEps > 0 ? (
                            <button
                              type="button"
                              className={styles.epStepBtn}
                              onClick={() => updateWatched.mutate({ id: item.id, reset: true })}
                              title="Reimposta gli episodi visti a 0"
                            >
                              Inizio
                            </button>
                          ) : null}
                          <button
                            type="button"
                            className={styles.epStepBtn}
                            onClick={() => updateWatched.mutate({ id: item.id, delta: -1 })}
                            disabled={watchedEps <= 0}
                            title="Segna 1 episodio in meno (-1)"
                          >
                            -1
                          </button>
                          <button
                            type="button"
                            className={`${styles.epStepBtn} ${styles.epPlusBtn}`}
                            onClick={() => updateWatched.mutate({ id: item.id, delta: 1 })}
                            disabled={knownEps > 0 && watchedEps >= knownEps}
                            title="Ho visto un episodio (+1)"
                          >
                            +1
                          </button>
                          {unseenEps > 1 ? (
                            <button
                              type="button"
                              className={styles.epStepBtn}
                              onClick={() => updateWatched.mutate({ id: item.id, markAll: true })}
                              title="Segna tutti gli episodi usciti come visti"
                            >
                              Tutti visti
                            </button>
                          ) : null}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </div>

                <div className={styles.actions}>
                  <button
                    type="button"
                    className={`${styles.pinBtn} ${isPinned ? styles.pinBtnActive : ''}`}
                    onClick={() => togglePin.mutate({ id: item.id, pinned: !isPinned })}
                    title={isPinned ? 'Rimuovi PIN' : 'Fissa in alto (PIN)'}
                    aria-label={isPinned ? 'Rimuovi PIN' : 'Fissa in alto'}
                  >
                    {isPinned ? <PinOff size={15} /> : <Pin size={15} />}
                  </button>
                  {item.source === 'movies_tv' || item.source === 'anime' ? (
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      onClick={() => handleToggleTracking(item)}
                      title={item.track_releases ? 'Disattiva tracking nuove uscite' : 'Attiva tracking nuove uscite'}
                    >
                      {item.track_releases ? <BellRing size={14} /> : <Bell size={14} />}
                      {item.track_releases ? 'Tracking' : 'Segui uscite'}
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={() => setWatchedState.mutate({ id: item.id, watchedState: isWatched ? 'in_progress' : 'watched' })}
                    title={isWatched ? 'Riporta nei contenuti in corso' : 'Segna come Visto (sposta nella scheda Visti)'}
                    aria-label={isWatched ? 'Riporta in corso' : 'Segna come Visto'}
                    style={isWatched ? { height: 34, padding: '0 10px', fontSize: 12 } : { height: 34, minWidth: 34, padding: '0 9px', fontWeight: 700 }}
                  >
                    {isWatched ? <><RotateCcw size={13} />Riporta in corso</> : <><Check size={14} />V</>}
                  </button>
                  <button type="button" className="sc-btn-primary" onClick={() => handleWatch(item)}>
                    <Play size={14} />
                    {watchBtnLabel}
                  </button>
                  <button
                    type="button"
                    className="sc-btn-destructive"
                    onClick={() => remove.mutate(item.id)}
                  >
                    <Trash2 size={14} />
                    Rimuovi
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