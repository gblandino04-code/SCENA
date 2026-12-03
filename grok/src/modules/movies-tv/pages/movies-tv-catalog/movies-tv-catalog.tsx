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
