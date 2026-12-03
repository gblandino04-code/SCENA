import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronUp, RotateCcw, Star, X } from 'lucide-react';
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
import type { IMovieTvFilterOption, IMovieTvTitle } from '@/shared/types/scena.types';
import {
  type IMovieTvArchiveFilters,
  useResolveScDomain,
  useScArchiveInfinite,
  useScFilters,
  useScHome,
  useScSearch,
  useScUpcoming,
} from '../../hooks/useMoviesTv';
import { useMoviesTvUiStore } from '../../stores/moviesTv.store';
import styles from './movies-tv-catalog.module.css';

type FilterDropdownKey = 'type' | 'genre' | 'country' | 'year' | 'score' | 'service';

const FALLBACK_TYPES: IMovieTvFilterOption[] = [
  { id: 'tv', name: 'Serie TV' },
  { id: 'movie', name: 'Film' },
];

const FALLBACK_GENRES: IMovieTvFilterOption[] = [
  'Azione', 'Action & Adventure', 'Avventura', 'Animazione', 'Commedia', 'Crime',
  'Documentario', 'Dramma', 'Famiglia', 'Fantasy', 'Storia', 'Horror', 'Kids',
  'Korean drama', 'Musica', 'Mistero', 'Reality', 'Romance', 'Sci-Fi & Fantasy',
  'Fantascienza', 'Soap', 'Thriller', 'televisione film', 'Guerra',
  'War & Politics', 'Western',
].map((name, idx) => ({ id: String(idx + 1), name }));

const FALLBACK_COUNTRIES: string[] = [
  'Argentina', 'Australia', 'Belgium', 'Brazil', 'Canada', 'China',
  'Denmark', 'France', 'Germany', 'Hong Kong', 'India', 'Ireland',
  'Italy', 'Japan', 'Mexico', 'Netherlands', 'New Zealand', 'Norway',
  'Philippines', 'Poland', 'Russia', 'South Africa', 'South Korea',
  'Spain', 'Sweden', 'Switzerland', 'Thailand', 'Turkey',
  'United Kingdom', 'United States',
];

const FALLBACK_YEARS: string[] = [
  '2026', '2025', '2024', '2023', '2022', '2021', '2020', '2019', '2018', '2017',
  '2016', '2015', '2014', '2013', '2012', '2011', '2010', '2009', '2008', '2007',
  '2006', '2005', '2004', '2003', '2002', '2001', '2000',
  '1990', '1980', '1970', '1960', '1950', '1940', '1930', '1920', '1910',
];

const FALLBACK_SERVICES: IMovieTvFilterOption[] = [
  { id: 'netflix', name: 'Netflix' },
  { id: 'prime', name: 'PrimeVideo' },
  { id: 'disney', name: 'Disney+' },
  { id: 'apple', name: 'AppleTV+' },
  { id: 'now', name: 'NowTV' },
  { id: 'hbo', name: 'HBOMax' },
];

const FALLBACK_SCORES = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];

function dedupeTitles(list: IMovieTvTitle[]): IMovieTvTitle[] {
  const seen = new Set<number>();
  const out: IMovieTvTitle[] = [];
  for (const t of list) {
    if (!t || seen.has(t.id)) continue;
    seen.add(t.id);
    out.push(t);
  }
  return out;
}

export function MoviesTvPage() {
  const navigate = useNavigate();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const activeTab = useMoviesTvUiStore((s) => s.activeTab);
  const setActiveTab = useMoviesTvUiStore((s) => s.setActiveTab);

  // Filtri completi stile StreamingCommunity
  const [selectedType, setSelectedType] = useState('');
  const [selectedGenre, setSelectedGenre] = useState('');
  const [selectedCountry, setSelectedCountry] = useState('');
  const [selectedYear, setSelectedYear] = useState('');
  const [selectedScore, setSelectedScore] = useState('');
  const [selectedService, setSelectedService] = useState('');
  const [selectedSlider, setSelectedSlider] = useState('');
  const [openMenu, setOpenMenu] = useState<FilterDropdownKey | null>(null);
  const filterBarRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!openMenu) return;
    const onDown = (e: MouseEvent) => {
      if (filterBarRef.current && !filterBarRef.current.contains(e.target as Node)) {
        setOpenMenu(null);
      }
    };
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenMenu(null);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onEsc);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onEsc);
    };
  }, [openMenu]);

  const isSearching = Boolean(committedSearch);
  const hasActiveArchiveFilters = Boolean(
    selectedType ||
    selectedGenre ||
    selectedCountry ||
    selectedYear ||
    selectedScore ||
    selectedService
  );

  const archiveFilters = useMemo<IMovieTvArchiveFilters>(
    () => ({
      type: selectedType || undefined,
      genre: selectedGenre || undefined,
      country: selectedCountry || undefined,
      year: selectedYear || undefined,
      score: selectedScore || undefined,
      service: selectedService || undefined,
    }),
    [selectedType, selectedGenre, selectedCountry, selectedYear, selectedScore, selectedService]
  );

  const filtersQuery = useScFilters(true);
  const homeQuery = useScHome(!isSearching && activeTab === 'catalog' && !hasActiveArchiveFilters);
  const archiveQuery = useScArchiveInfinite(archiveFilters, !isSearching && activeTab === 'catalog');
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

  const typeOptions = filtersQuery.data?.types?.length ? filtersQuery.data.types : FALLBACK_TYPES;
  const genreOptions = filtersQuery.data?.genres?.length ? filtersQuery.data.genres : FALLBACK_GENRES;
  const countryOptions = filtersQuery.data?.countries?.length ? filtersQuery.data.countries : FALLBACK_COUNTRIES;
  const yearOptions = filtersQuery.data?.years?.length ? filtersQuery.data.years : FALLBACK_YEARS;
  const scoreOptions = filtersQuery.data?.scores?.length ? filtersQuery.data.scores : FALLBACK_SCORES;
  const serviceOptions = filtersQuery.data?.services?.length ? filtersQuery.data.services : FALLBACK_SERVICES;

  const activeQuery = isSearching
    ? searchQuery
    : activeTab === 'upcoming'
      ? upcomingQuery
      : hasActiveArchiveFilters
        ? archiveQuery
        : homeQuery;

  const activeDomain =
    homeQuery.data?.domain ||
    archiveQuery.data?.pages?.[0]?.domain ||
    upcomingQuery.data?.domain ||
    searchQuery.data?.domain ||
    filtersQuery.data?.domain ||
    '';

  const filterByTypeClient = (titles: IMovieTvTitle[]) => {
    if (!selectedType) return titles;
    return titles.filter((t) => (selectedType === 'tv' ? t.type === 'tv' : t.type !== 'tv'));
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
      .map((sl) => ({ ...sl, titles: filterByTypeClient(sl.titles) }))
      .filter((sl) => sl.titles.length > 0);
  }, [allSliders, selectedSlider, selectedType]);

  const archiveTitles = useMemo(() => {
    const flat = (archiveQuery.data?.pages || []).flatMap((p) => p.titles || []);
    return dedupeTitles(flat);
  }, [archiveQuery.data?.pages]);

  const archiveTotal = archiveQuery.data?.pages?.[0]?.total || 0;

  const resetAllFilters = () => {
    setSelectedType('');
    setSelectedGenre('');
    setSelectedCountry('');
    setSelectedYear('');
    setSelectedScore('');
    setSelectedService('');
    setSelectedSlider('');
    setOpenMenu(null);
  };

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

  const renderTitleCard = (t: IMovieTvTitle, keyPrefix: string, isUpcoming = false) => {
    const bid = `movies_tv:${t.id}`;
    return (
      <PosterCard
        key={`${keyPrefix}-${t.id}`}
        title={t.name}
        meta={
          isUpcoming
            ? t.last_air_date || (t.type === 'tv' ? 'Serie TV' : 'Film')
            : t.type === 'tv'
              ? `Serie TV · ${t.seasons_count || 1} st.`
              : 'Film'
        }
        posterUrl={t.poster_url}
        badgeText={isUpcoming ? 'IN USCITA' : t.sub_ita ? 'SUB ITA' : undefined}
        scoreText={t.score ? `★ ${t.score}` : undefined}
        isUpcoming={isUpcoming}
        isBookmarked={savedIds.has(bid)}
        isTracking={Boolean(savedMap.get(bid)?.track_releases)}
        trackTitle={
          isUpcoming
            ? 'Avvisami in Bookmark appena esce'
            : t.type === 'tv'
              ? 'Segui nuovi episodi in Bookmark'
              : 'Segui uscita in Bookmark'
        }
        onOpen={() => openTitle(t)}
        onToggleBookmark={() => toggleBookmark(t, isUpcoming)}
        onToggleTrack={isUpcoming || t.type === 'tv' ? () => toggleTrackTitle(t, isUpcoming) : undefined}
      />
    );
  };

  const selectedGenreLabel =
    genreOptions.find((g) => g.id === selectedGenre || g.name === selectedGenre)?.name || selectedGenre;
  const selectedServiceLabel =
    serviceOptions.find((s) => s.id === selectedService || s.name === selectedService)?.name || selectedService;
  const selectedTypeLabel =
    typeOptions.find((t) => t.id === selectedType)?.name || '';

  const apiErr = activeQuery.error instanceof ScenaApiException ? activeQuery.error : null;

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <div>
          <h1>{isSearching ? `Film & Serie TV · «${committedSearch}»` : 'Film & Serie TV'}</h1>
          {activeDomain ? <span className={styles.domainTag}>Dominio attivo: {activeDomain}</span> : null}
        </div>

        <div className={styles.filterControls}>
          {!isSearching && activeTab === 'catalog' && !hasActiveArchiveFilters && allSliders.length > 0 ? (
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

      {/* Barra Filtri completa stile StreamingCommunity: Tipo, Genere, Paese, Anno, Valutazione, Servizio */}
      {!isSearching && activeTab === 'catalog' ? (
        <div ref={filterBarRef} className={styles.scFilterBar} aria-label="Filtri catalogo Film e Serie TV">
          {/* TIPO */}
          <div className={styles.dropdownWrap}>
            <button
              type="button"
              className={`${styles.dropdownTrigger} ${openMenu === 'type' ? styles.dropdownTriggerOpen : ''} ${selectedType ? styles.dropdownTriggerActive : ''}`}
              onClick={() => setOpenMenu((m) => (m === 'type' ? null : 'type'))}
              aria-expanded={openMenu === 'type'}
            >
              <span className={styles.triggerValue}>{selectedTypeLabel || 'Tipo'}</span>
              {openMenu === 'type' ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
            </button>
            {openMenu === 'type' ? (
              <div className={`${styles.dropdownMenu} ${styles.menuCols1}`} role="listbox" aria-label="Tipo">
                {typeOptions.map((opt) => {
                  const active = selectedType === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      role="option"
                      aria-selected={active}
                      className={`${styles.optionItem} ${active ? styles.optionItemActive : ''}`}
                      onClick={() => {
                        setSelectedType((prev) => (prev === opt.id ? '' : opt.id));
                        setOpenMenu(null);
                      }}
                    >
                      <span className={`${styles.radioCircle} ${active ? styles.radioCircleActive : ''}`} />
                      <span>{opt.name}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {/* GENERE */}
          <div className={styles.dropdownWrap}>
            <button
              type="button"
              className={`${styles.dropdownTrigger} ${openMenu === 'genre' ? styles.dropdownTriggerOpen : ''} ${selectedGenre ? styles.dropdownTriggerActive : ''}`}
              onClick={() => setOpenMenu((m) => (m === 'genre' ? null : 'genre'))}
              aria-expanded={openMenu === 'genre'}
            >
              <span className={styles.triggerValue}>{selectedGenreLabel || 'Genere'}</span>
              {openMenu === 'genre' ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
            </button>
            {openMenu === 'genre' ? (
              <div className={`${styles.dropdownMenu} ${styles.menuCols3}`} role="listbox" aria-label="Genere">
                {genreOptions.map((opt) => {
                  const active = selectedGenre === opt.id || selectedGenre === opt.name;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      role="option"
                      aria-selected={active}
                      className={`${styles.optionItem} ${active ? styles.optionItemActive : ''}`}
                      onClick={() => {
                        setSelectedGenre((prev) => (prev === opt.id ? '' : opt.id));
                        setOpenMenu(null);
                      }}
                    >
                      <span className={`${styles.radioCircle} ${active ? styles.radioCircleActive : ''}`} />
                      <span>{opt.name}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {/* PAESE */}
          <div className={styles.dropdownWrap}>
            <button
              type="button"
              className={`${styles.dropdownTrigger} ${openMenu === 'country' ? styles.dropdownTriggerOpen : ''} ${selectedCountry ? styles.dropdownTriggerActive : ''}`}
              onClick={() => setOpenMenu((m) => (m === 'country' ? null : 'country'))}
              aria-expanded={openMenu === 'country'}
            >
              <span className={styles.triggerValue}>{selectedCountry || 'Paese'}</span>
              {openMenu === 'country' ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
            </button>
            {openMenu === 'country' ? (
              <div className={`${styles.dropdownMenu} ${styles.menuCols3}`} role="listbox" aria-label="Paese">
                {countryOptions.map((country) => {
                  const active = selectedCountry === country;
                  return (
                    <button
                      key={country}
                      type="button"
                      role="option"
                      aria-selected={active}
                      className={`${styles.optionItem} ${active ? styles.optionItemActive : ''}`}
                      onClick={() => {
                        setSelectedCountry((prev) => (prev === country ? '' : country));
                        setOpenMenu(null);
                      }}
                    >
                      <span className={`${styles.radioCircle} ${active ? styles.radioCircleActive : ''}`} />
                      <span>{country}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {/* ANNO */}
          <div className={styles.dropdownWrap}>
            <button
              type="button"
              className={`${styles.dropdownTrigger} ${openMenu === 'year' ? styles.dropdownTriggerOpen : ''} ${selectedYear ? styles.dropdownTriggerActive : ''}`}
              onClick={() => setOpenMenu((m) => (m === 'year' ? null : 'year'))}
              aria-expanded={openMenu === 'year'}
            >
              <span className={styles.triggerValue}>{selectedYear || 'Anno'}</span>
              {openMenu === 'year' ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
            </button>
            {openMenu === 'year' ? (
              <div className={`${styles.dropdownMenu} ${styles.menuCols4}`} role="listbox" aria-label="Anno">
                {yearOptions.map((yr) => {
                  const active = selectedYear === yr;
                  return (
                    <button
                      key={yr}
                      type="button"
                      role="option"
                      aria-selected={active}
                      className={`${styles.optionItem} ${active ? styles.optionItemActive : ''}`}
                      onClick={() => {
                        setSelectedYear((prev) => (prev === yr ? '' : yr));
                        setOpenMenu(null);
                      }}
                    >
                      <span className={`${styles.radioCircle} ${active ? styles.radioCircleActive : ''}`} />
                      <span className="tabular-nums">{yr}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {/* VALUTAZIONE */}
          <div className={styles.dropdownWrap}>
            <button
              type="button"
              className={`${styles.dropdownTrigger} ${openMenu === 'score' ? styles.dropdownTriggerOpen : ''} ${selectedScore ? styles.dropdownTriggerActive : ''}`}
              onClick={() => setOpenMenu((m) => (m === 'score' ? null : 'score'))}
              aria-expanded={openMenu === 'score'}
            >
              <span className={styles.triggerValue}>
                {selectedScore ? `★ ${selectedScore}+` : 'Valutazione'}
              </span>
              {openMenu === 'score' ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
            </button>
            {openMenu === 'score' ? (
              <div className={`${styles.dropdownMenu} ${styles.menuCols1}`} role="listbox" aria-label="Valutazione">
                {scoreOptions.map((sc) => {
                  const val = String(sc);
                  const active = selectedScore === val;
                  return (
                    <button
                      key={sc}
                      type="button"
                      role="option"
                      aria-selected={active}
                      className={`${styles.optionItem} ${active ? styles.optionItemActive : ''}`}
                      onClick={() => {
                        setSelectedScore((prev) => (prev === val ? '' : val));
                        setOpenMenu(null);
                      }}
                    >
                      <Star size={14} className={styles.starIcon} fill={active ? 'currentColor' : 'none'} />
                      <span className="tabular-nums">{sc}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {/* SERVIZIO */}
          <div className={styles.dropdownWrap}>
            <button
              type="button"
              className={`${styles.dropdownTrigger} ${openMenu === 'service' ? styles.dropdownTriggerOpen : ''} ${selectedService ? styles.dropdownTriggerActive : ''}`}
              onClick={() => setOpenMenu((m) => (m === 'service' ? null : 'service'))}
              aria-expanded={openMenu === 'service'}
            >
              <span className={styles.triggerValue}>{selectedServiceLabel || 'Servizio'}</span>
              {openMenu === 'service' ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
            </button>
            {openMenu === 'service' ? (
              <div className={`${styles.dropdownMenu} ${styles.menuCols1}`} role="listbox" aria-label="Servizio">
                {serviceOptions.map((srv) => {
                  const active = selectedService === srv.id || selectedService === srv.name;
                  return (
                    <button
                      key={srv.id}
                      type="button"
                      role="option"
                      aria-selected={active}
                      className={`${styles.optionItem} ${active ? styles.optionItemActive : ''}`}
                      onClick={() => {
                        setSelectedService((prev) => (prev === srv.id ? '' : srv.id));
                        setOpenMenu(null);
                      }}
                    >
                      <span className={`${styles.radioCircle} ${active ? styles.radioCircleActive : ''}`} />
                      <span>{srv.name}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {hasActiveArchiveFilters ? (
            <button type="button" className={styles.resetFiltersBtn} onClick={resetAllFilters}>
              <RotateCcw size={13} />
              Resetta filtri
            </button>
          ) : null}
        </div>
      ) : null}

      {/* Riepilogo chip attivi */}
      {!isSearching && activeTab === 'catalog' && hasActiveArchiveFilters ? (
        <div className={styles.activeChipsRow}>
          {selectedType ? (
            <button type="button" className={styles.activeChip} onClick={() => setSelectedType('')}>
              Tipo: {selectedTypeLabel} <X size={12} />
            </button>
          ) : null}
          {selectedGenre ? (
            <button type="button" className={styles.activeChip} onClick={() => setSelectedGenre('')}>
              Genere: {selectedGenreLabel} <X size={12} />
            </button>
          ) : null}
          {selectedCountry ? (
            <button type="button" className={styles.activeChip} onClick={() => setSelectedCountry('')}>
              Paese: {selectedCountry} <X size={12} />
            </button>
          ) : null}
          {selectedYear ? (
            <button type="button" className={styles.activeChip} onClick={() => setSelectedYear('')}>
              Anno: {selectedYear} <X size={12} />
            </button>
          ) : null}
          {selectedScore ? (
            <button type="button" className={styles.activeChip} onClick={() => setSelectedScore('')}>
              Valutazione: ★ {selectedScore}+ <X size={12} />
            </button>
          ) : null}
          {selectedService ? (
            <button type="button" className={styles.activeChip} onClick={() => setSelectedService('')}>
              Servizio: {selectedServiceLabel} <X size={12} />
            </button>
          ) : null}
        </div>
      ) : null}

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
        filterByTypeClient(searchQuery.data?.titles || []).length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessun risultato per «${committedSearch}»`}
            detail="Nessun film o serie TV trovato per i filtri selezionati."
            primaryLabel="Pulisci ricerca"
            onPrimary={clearSearch}
          />
        ) : (
          <div className={styles.grid}>
            {filterByTypeClient(searchQuery.data?.titles || []).map((t) => renderTitleCard(t, 'search'))}
          </div>
        )
      ) : activeTab === 'upcoming' ? (
        <div className={styles.grid}>
          {filterByTypeClient(upcomingQuery.data?.titles || []).map((t) => renderTitleCard(t, 'up', true))}
        </div>
      ) : hasActiveArchiveFilters ? (
        archiveTitles.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun titolo trovato con questi filtri"
            detail="Prova a cambiare o rimuovere uno dei filtri selezionati."
            primaryLabel="Resetta filtri"
            onPrimary={resetAllFilters}
          />
        ) : (
          <section className={styles.section}>
            <div className={styles.sectionHeader}>
              <h2>Risultati catalogo</h2>
              <span className={styles.sectionMeta}>
                {archiveTitles.length}
                {archiveTotal > archiveTitles.length ? ` di ${archiveTotal}` : ''} titoli
              </span>
            </div>
            <div className={styles.grid}>
              {archiveTitles.map((t) => renderTitleCard(t, 'arch'))}
            </div>
            {archiveQuery.hasNextPage ? (
              <div className={styles.loadMoreWrap}>
                <button
                  type="button"
                  className="sc-btn-secondary"
                  style={{ height: 38, padding: '0 22px', fontSize: 13 }}
                  onClick={() => void archiveQuery.fetchNextPage()}
                  disabled={archiveQuery.isFetchingNextPage}
                >
                  <ChevronDown size={15} />
                  {archiveQuery.isFetchingNextPage ? 'Caricamento altri titoli…' : 'Carica altri'}
                </button>
                <span className={styles.loadMoreMeta}>
                  Mostrati {archiveTitles.length}
                  {archiveTotal > archiveTitles.length ? ` di ${archiveTotal}` : ''}
                </span>
              </div>
            ) : null}
          </section>
        )
      ) : (
        <>
          {visibleSliders.map((slider) => (
            <section key={slider.name || slider.label} className={styles.section}>
              <h2>{slider.label || slider.name}</h2>
              <div className={styles.grid}>
                {slider.titles.slice(0, 24).map((t) => renderTitleCard(t, slider.name || 'sl'))}
              </div>
            </section>
          ))}

          {/* Sezione archivio completo in fondo al catalogo con "Carica altri" */}
          {archiveTitles.length > 0 ? (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h2>Esplora tutto il catalogo</h2>
                <span className={styles.sectionMeta}>
                  {archiveTitles.length}
                  {archiveTotal > archiveTitles.length ? ` di ${archiveTotal}` : ''} titoli
                </span>
              </div>
              <div className={styles.grid}>
                {archiveTitles.map((t) => renderTitleCard(t, 'explore'))}
              </div>
              {archiveQuery.hasNextPage ? (
                <div className={styles.loadMoreWrap}>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    style={{ height: 38, padding: '0 22px', fontSize: 13 }}
                    onClick={() => void archiveQuery.fetchNextPage()}
                    disabled={archiveQuery.isFetchingNextPage}
                  >
                    <ChevronDown size={15} />
                    {archiveQuery.isFetchingNextPage ? 'Caricamento altri titoli…' : 'Carica altri'}
                  </button>
                  <span className={styles.loadMoreMeta}>
                    Mostrati {archiveTitles.length}
                    {archiveTotal > archiveTitles.length ? ` di ${archiveTotal}` : ''}
                  </span>
                </div>
              ) : null}
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}