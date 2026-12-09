import { type FormEvent, useEffect, useMemo, useState } from 'react';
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

type AnimeTab = 'home' | 'ongoing' | 'popular' | 'archive' | 'calendar' | 'history';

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
  const [selectedCalDay, setSelectedCalDay] = useState<string>('all');
  const [calendarWeekOffset, setCalendarWeekOffset] = useState(0);
  const [calendarLayout, setCalendarLayout] = useState<'grid' | 'columns'>('columns');

  // Sistema filtri completo del "Catalogo" stile AnimeUnion (collegato live all'archivio)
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
    (archSort !== 'popularity' ? 1 : 0);

  // Se l'utente applica filtri specifici o è su In corso / Catalogo / Ricerca, usa il catalogo filtrato paginato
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
    return out;
  }, [homeQuery.data?.pages]);

  const allHomeRecent = useMemo(() => {
    const flat = (homeQuery.data?.pages || []).flatMap((p) => p.recently_added || []);
    return dedupeAnime(flat);
  }, [homeQuery.data?.pages]);

  const homePopular = useMemo(() => {
    const first = homeQuery.data?.pages?.[0]?.popular || [];
    return dedupeAnime(first);
  }, [homeQuery.data?.pages]);

  const homeOngoing = useMemo(() => {
    const first = homeQuery.data?.pages?.[0]?.ongoing || [];
    return dedupeAnime(first);
  }, [homeQuery.data?.pages]);

  const allArchiveItems = useMemo(() => {
    const flat = (archiveQuery.data?.pages || []).flatMap((p) => p.results || []);
    return dedupeAnime(flat);
  }, [archiveQuery.data?.pages]);

  const archiveTotal = archiveQuery.data?.pages?.[0]?.total || 0;

  // Il filtro (es. Film) viene applicato dal backend sulla singola pagina: può restare 1 solo titolo.
  // Carica pagine in automatico finché ce ne sono almeno MIN_ARCHIVE_VISIBLE o non ce n'è più.
  const MIN_ARCHIVE_VISIBLE = 24;
  const MAX_AUTO_ARCHIVE_PAGES = 12;
  const archivePagesLoaded = archiveQuery.data?.pages?.length || 0;
  const autoFilling =
    useCatalogArchiveMode &&
    !archiveQuery.isLoading &&
    !archiveQuery.isError &&
    !archiveQuery.isFetchNextPageError &&
    Boolean(archiveQuery.hasNextPage) &&
    archivePagesLoaded < MAX_AUTO_ARCHIVE_PAGES &&
    allArchiveItems.length < MIN_ARCHIVE_VISIBLE;

  useEffect(() => {
    if (autoFilling && !archiveQuery.isFetchingNextPage) {
      void archiveQuery.fetchNextPage();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoFilling, archiveQuery.isFetchingNextPage, archivePagesLoaded]);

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

  const resetCatalogFilters = () => {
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
  };

  const resetAllFilters = () => {
    resetCatalogFilters();
    if (committedSearch) clearSearch();
  };

  // Uscendo dal Catalogo i filtri vengono azzerati, così non restano attivi sulle altre schede
  const selectTab = (tab: AnimeTab) => {
    if (activeTab === 'archive' && tab !== 'archive') resetCatalogFilters();
    setActiveTab(tab);
  };

  const toggleAnimeBell = (anime: IAnimeItem, epCount = 0) => {
    const id = `anime:${anime.slug}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
      return;
    }
    const statusLow = (anime.status || '').toLowerCase();
    const isUpcoming = statusLow.includes('arrivo');
    const isCompleted = statusLow.includes('complet');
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
      series_status: anime.status_raw || anime.status || undefined,
      track_releases: !isCompleted || isUpcoming,
      watched_episodes: 0,
      tracked_season: 1,
      current_episode: { season: 1, episode: 1 },
      extra: { episodeNumber: 1, lang: 'SUB_ITA' },
    });
  };

  const renderAnimeCard = (an: IAnimeItem, keyPrefix: string, epPrefix?: string, badgeOverride?: string) => {
    const id = `anime:${an.slug}`;
    const isSaved = savedIds.has(id);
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
        isTracking={isSaved}
        trackTitle={
          isSaved
            ? 'Rimuovi dai Bookmark'
            : isCompleted
              ? 'Salva nei Bookmark'
              : 'Salva nei Bookmark e segui nuovi episodi'
        }
        onOpen={() => openAnime(an)}
        onToggleTrack={() => toggleAnimeBell(an)}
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

  const showFiltersPanel = activeTab === 'archive';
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

          {committedSearch ? (
            <button type="button" className="sc-btn-link" onClick={clearSearch}>
              Pulisci ricerca
            </button>
          ) : null}
        </div>
      </div>

      {!committedSearch ? (
        <div className={styles.tabsRow} role="tablist" aria-label="Sezioni AnimeUnion">
          {(
            [
              ['home', 'Home'],
              ['ongoing', 'In corso'],
              ['popular', 'Più visti oggi'],
              ['archive', 'Catalogo'],
              ['calendar', 'Calendario'],
              ['history', 'Cronologia'],
            ] as Array<[AnimeTab, string]>
          ).map(([tab, label]) => (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={activeTab === tab}
              className={`${styles.tabBtn} ${activeTab === tab ? styles.tabBtnActive : ''}`}
              onClick={() => selectTab(tab)}
            >
              {label}
              {tab === 'archive' && activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}
              {tab === 'history' && (animeHistoryData?.items?.length || 0) > 0
                ? ` (${animeHistoryData?.items?.length})`
                : ''}
            </button>
          ))}
        </div>
      ) : null}

      {/* Sistema Filtri completo del Catalogo stile AnimeUnion */}
      {showFiltersPanel ? (
        <section className={styles.listaPanel} aria-label="Catalogo — Filtri avanzati">
          <div className={styles.listaTopRow}>
            <div>
              <h2 className={styles.listaTitle}>Catalogo</h2>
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
        allArchiveItems.length === 0 && autoFilling ? (
          <SkeletonGrid variant="poster" count={14} />
        ) : allArchiveItems.length === 0 ? (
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
                const filteredItems = dayObj.items;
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
                  const filteredItems = dayObj.items;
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
          {activeTab === 'home' && allHomeLatest.length > 0 ? (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}>Ultimi episodi</h2>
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
                <button type="button" className="sc-btn-link" onClick={() => selectTab('ongoing')}>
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
                  <button type="button" className="sc-btn-link" onClick={() => selectTab('popular')}>
                    Vedi tutti →
                  </button>
                ) : null}
              </div>
              {homePopular.length === 0 ? (
                <ErrorCard
                  variant="empty"
                  title="Nessun anime tra i più visti oggi"
                  detail="Riprova tra poco."
                  primaryLabel="Aggiorna"
                  onPrimary={() => void homeQuery.refetch()}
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
