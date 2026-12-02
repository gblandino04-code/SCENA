import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bell, BellRing, Play, Radio, RefreshCw, Star, Trash2, Users } from 'lucide-react';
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
  { id: 'all', label: 'Tutti' },
  { id: 'live_streamers', label: 'Streamer Live' },
  { id: 'new', label: 'Nuove uscite' },
  { id: 'tv', label: 'Serie TV' },
  { id: 'upcoming_movie', label: 'Film in uscita' },
  { id: 'anime', label: 'Anime' },
  { id: 'saved', label: 'Salvati' },
];

export function BookmarksPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const activeTab = useBookmarksUiStore((s) => s.activeTab);
  const setActiveTab = useBookmarksUiStore((s) => s.setActiveTab);

  const { data, isLoading, error, refetch } = useBookmarks();
  const { upsert, remove, checkNow, markSeen, updateWatched } = useBookmarkMutations();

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
  const newReleasesCount = items.filter((it) => it.has_new_release).length;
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

  const filtered = items.filter((item) => {
    if (activeTab === 'live_streamers') return false;
    if (activeTab === 'new' && !item.has_new_release) return false;
    if (activeTab !== 'all' && activeTab !== 'new' && item.category !== activeTab) return false;
    if (query && !item.title.toLowerCase().includes(query)) return false;
    return true;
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

  const handleWatch = (item: IBookmarkItem) => {
    const isEpisodic =
      item.source === 'anime' ||
      (item.source === 'movies_tv' && (item.category === 'tv' || item.known_episodes > 0));
    if (item.has_new_release && !isEpisodic) {
      markSeen.mutate(item.id);
    }
    const params = new URLSearchParams({
      source: item.source,
      mediaId: item.media_id,
      title: item.title,
    });
    if (item.slug) params.set('slug', item.slug);
    if (item.cover_url) params.set('coverUrl', item.cover_url);
    if (item.progress_sec > 0) params.set('startPosSec', String(item.progress_sec));
    const extra = item.extra || {};
    if (extra.type) params.set('mediaType', String(extra.type));
    const effectiveSeason = item.tracked_season || extra.seasonNumber;
    if (effectiveSeason) params.set('seasonNumber', String(effectiveSeason));
    if (extra.episodeId) params.set('episodeId', String(extra.episodeId));
    if (extra.episodeNumber) params.set('episodeNumber', String(extra.episodeNumber));
    if (extra.lang) params.set('lang', String(extra.lang));
    if (extra.sportType) params.set('sportType', String(extra.sportType));
    if (extra.vodId) params.set('vodId', String(extra.vodId));
    navigate(`/player?${params.toString()}`);
  };

  const showLiveStreamersSection =
    activeTab === 'live_streamers' || (activeTab === 'all' && filteredLiveFavorites.length > 0);

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <div className={styles.headerMeta}>
          <h1>Bookmark</h1>
          <p className={styles.subtitle}>
            Controllo automatico ogni 15 minuti · Ultimo controllo: {formatRelativeCheck(data?.last_check_ts || 0)}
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
        {FILTER_TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.id}
            className={`${styles.tabBtn} ${activeTab === tab.id ? styles.tabBtnActive : ''}`}
            onClick={() => setActiveTab(tab.id)}
          >
            {tab.label}
            {tab.id === 'live_streamers' && allLiveFavorites.length > 0 ? ` (${allLiveFavorites.length})` : ''}
            {tab.id === 'new' && newReleasesCount > 0 ? ` (${newReleasesCount})` : ''}
          </button>
        ))}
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

          {twitchFavsQuery.isLoading ? (
            <p className={styles.subtitle}>Verifica streamer preferiti in diretta…</p>
          ) : filteredLiveFavorites.length === 0 ? (
            <ErrorCard
              variant="empty"
              title={
                (twitchFavsQuery.data?.favorites?.length || 0) === 0
                  ? 'Nessuno streamer preferito salvato'
                  : 'Nessuno streamer preferito è in live in questo momento'
              }
              detail="Aggiungi i tuoi streamer preferiti con la stella ★ nella sezione Twitch per vederli apparire qui appena vanno in diretta."
              primaryLabel="Apri Twitch"
              onPrimary={() => navigate('/twitch')}
            />
          ) : (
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
          )}
        </section>
      ) : null}

      {activeTab === 'live_streamers' ? null : error ? (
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
        activeTab === 'all' && filteredLiveFavorites.length > 0 ? null : (
          <ErrorCard
            variant="empty"
            title={committedSearch ? `Nessun risultato per «${committedSearch}»` : 'Nessun Bookmark in questa sezione'}
            detail={
              committedSearch
                ? 'Nessun contenuto salvato corrisponde alla ricerca corrente.'
                : 'Salva film, serie TV, anime o video dalle schede sorgente o dal Player per ritrovarli qui e ricevere notifiche sulle nuove uscite.'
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
            const showEpTracker = item.source === 'anime' || item.source === 'movies_tv';
            const trackedSeason = Math.max(1, item.tracked_season || Number(item.extra?.seasonNumber || 1) || 1);
            const seasonsInfo = Array.isArray(item.seasons_info) ? item.seasons_info : [];
            const maxSeasonOpt = Math.max(
              seasonsInfo.reduce((acc, s) => Math.max(acc, s.number), 0),
              item.known_seasons || 0,
              seasonsInfo.length > 0 ? trackedSeason : trackedSeason + 1,
              2
            );
            const seasonOptions: Array<{ number: number; label: string }> =
              seasonsInfo.length > 0
                ? seasonsInfo.map((s) => ({
                    number: s.number,
                    label: s.episodes_count > 0 ? `Stagione ${s.number} (${s.episodes_count} ep.)` : `Stagione ${s.number}`,
                  }))
                : Array.from({ length: maxSeasonOpt }, (_, idx) => ({
                    number: idx + 1,
                    label: `Stagione ${idx + 1}`,
                  }));
            if (!seasonOptions.some((o) => o.number === trackedSeason)) {
              seasonOptions.push({ number: trackedSeason, label: `Stagione ${trackedSeason}` });
              seasonOptions.sort((a, b) => a.number - b.number);
            }
            const knownEps = Math.max(0, item.known_episodes || 0);
            const watchedEps = Math.max(0, item.watched_episodes ?? 0);
            const unseenEps =
              typeof item.unseen_episodes === 'number'
                ? Math.max(0, item.unseen_episodes)
                : Math.max(0, knownEps - watchedEps);

            return (
              <article key={item.id} className={`ft-card ${styles.row}`}>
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
                      {item.has_new_release && item.release_badge ? (
                        <span className={styles.releaseBadge}>{item.release_badge}</span>
                      ) : null}
                      {item.track_releases ? (
                        <span className={styles.trackingPill} title="Controllo automatico nuove uscite attivo">
                          <BellRing size={11} />
                          {item.is_upcoming ? 'Tracking uscita' : 'Tracking episodi'}
                        </span>
                      ) : null}
                    </div>
                    <p className={styles.meta}>
                      {getSourceLabel(item.source)}
                      {progressText ? ` · ${progressText}` : ''}
                      {showEpTracker && (item.known_seasons > 1 || trackedSeason > 1)
                        ? ` · Stagione ${trackedSeason}${item.known_seasons > 1 ? ` di ${item.known_seasons}` : ''}`
                        : ''}
                      {knownEps > 0 ? ` · ${watchedEps}/${knownEps} ep.` : ''}
                    </p>

                    {showEpTracker ? (
                      <div className={styles.epTrackerRow}>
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
                        <span className={styles.epCounterLabel}>
                          Stagione {trackedSeason} ·{' '}
                          <strong>
                            {watchedEps}
                            {knownEps > 0 ? `/${knownEps}` : ''}
                          </strong>
                          {knownEps > 0 ? ' ep.' : ' visti'}
                        </span>
                        <span
                          className={
                            unseenEps > 0 ? styles.epStatusNew : styles.epStatusZero
                          }
                        >
                          {unseenEps > 0 ? `+${unseenEps} da vedere` : '0 nuovi'}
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
                              title="Segna tutti gli episodi usciti come visti (porta nuovi a 0)"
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
                  <button type="button" className="sc-btn-primary" onClick={() => handleWatch(item)}>
                    <Play size={14} />
                    Guarda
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
