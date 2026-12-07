import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  BarChart2,
  Bell,
  BellRing,
  ChevronDown,
  ChevronUp,
  Clock,
  Globe,
  Play,
  RefreshCw,
  X,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { useSettings } from '@/modules/settings/hooks/useSettings';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { SportFlagImg, SportMatchCard, SportTeamCrest } from '@/shared/components/SportMatchCard';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { ISportMatch, ISportMatchDetails } from '@/shared/types/scena.types';
import { useSportCatalog } from '../../hooks/useSport';
import { useSportUiStore } from '../../stores/sport.store';
import styles from './sport-matches.module.css';

type MatchStatusFilter = 'all' | 'live' | 'upcoming' | 'finished';
type MatchSortBy = 'default' | 'time' | 'league';

const CHUNK_SIZE = 36;
const IT_WEEKDAYS = ['Dom', 'Lun', 'Mar', 'Mer', 'Gio', 'Ven', 'Sab'];
const IT_MONTHS = ['gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic'];

function formatUpdatedAgo(updatedAtSec?: number, nowMs = Date.now()): string {
  if (!updatedAtSec || updatedAtSec <= 0) return '';
  const diffSec = Math.max(0, Math.floor(nowMs / 1000) - updatedAtSec);
  if (diffSec < 10) return 'pochi secondi fa';
  if (diffSec < 60) return `${diffSec}s fa`;
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m fa`;
  const hrs = Math.floor(mins / 60);
  return `${hrs}h ${mins % 60}m fa`;
}

function formatUpcomingDay(matchDateMs: number): string {
  if (!matchDateMs) return 'Oggi';
  const dt = new Date(matchDateMs);
  if (Number.isNaN(dt.getTime())) return 'Oggi';
  const now = new Date();
  const startNow = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startDt = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate()).getTime();
  const diffDays = Math.round((startDt - startNow) / 86_400_000);
  if (diffDays === 0) return 'Oggi';
  if (diffDays === 1) return 'Domani';
  return `${IT_WEEKDAYS[dt.getDay()]} ${dt.getDate()} ${IT_MONTHS[dt.getMonth()]}`;
}

export function SportPage() {
  const navigate = useNavigate();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const selectedSportType = useSportUiStore((s) => s.selectedSportType);
  const italyOnly = useSportUiStore((s) => s.italyOnly);
  const setSelectedSportType = useSportUiStore((s) => s.setSelectedSportType);
  const setItalyOnly = useSportUiStore((s) => s.setItalyOnly);
  const syncDefaultFilter = useSportUiStore((s) => s.syncDefaultFilter);

  const { data: settingsResp } = useSettings();
  const sportDefaultFilter = settingsResp?.settings?.sport_default_filter === 'all' ? 'all' : 'italy';
  const sportAutoRefresh = settingsResp?.settings?.sport_auto_refresh !== false;
  const sportLiveRefreshSec = settingsResp?.settings?.sport_live_refresh_sec ?? 30;

  useEffect(() => {
    syncDefaultFilter(sportDefaultFilter);
  }, [sportDefaultFilter, syncDefaultFilter]);

  const [statusFilter, setStatusFilter] = useState<MatchStatusFilter>('all');
  const [selectedLeague, setSelectedLeague] = useState('');
  const [sortBy, setSortBy] = useState<MatchSortBy>('default');
  const [upcomingLimit, setUpcomingLimit] = useState(12);
  const [visibleCount, setVisibleCount] = useState(CHUNK_SIZE);
  const [nowClockMs, setNowClockMs] = useState(() => Date.now());
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const [detailsMatch, setDetailsMatch] = useState<ISportMatch | null>(null);
  const [detailsData, setDetailsData] = useState<ISportMatchDetails | null>(null);
  const [detailsLoading, setDetailsLoading] = useState(false);

  useEffect(() => {
    const id = window.setInterval(() => setNowClockMs(Date.now()), 5000);
    return () => window.clearInterval(id);
  }, []);

  const openDetails = (m: ISportMatch) => {
    setDetailsMatch(m);
    setDetailsData(null);
    setDetailsLoading(true);
    scenaClient
      .getSportMatchDetails(m.match_id, m.sport_type)
      .then((res) => setDetailsData(res))
      .catch(() => setDetailsData(null))
      .finally(() => setDetailsLoading(false));
  };

  const { data, isLoading, error, refetch, isFetching, isLiveRefreshing, forceRefresh } = useSportCatalog({
    autoRefresh: sportAutoRefresh,
    liveRefreshSec: sportLiveRefreshSec,
  });
  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedIds = new Set((bookmarksData?.items || []).map((b) => b.id));

  const catalogMatches = data?.matches ?? [];
  const sports = data?.sports ?? [];
  const qNorm = committedSearch.trim().toLowerCase();

  // Filtro Tutti / Italia + Sport + Ricerca lato client (equivalente al 100% a italy_only=1 sul backend, 0 chiamate HTTP al cambio tab)
  const { rawMatches, italianCount, allCount } = useMemo(() => {
    const scopeList = catalogMatches.filter((m) => {
      if (statusFilter === 'live' && !m.is_live) return false;
      if (selectedSportType > 0 && m.sport_type !== selectedSportType) return false;
      if (qNorm) {
        const hay = `${m.home_name || ''} ${m.away_name || ''} ${m.league_name || ''} ${m.event_title || ''} ${m.country_name || ''}`.toLowerCase();
        if (!hay.includes(qNorm)) return false;
      }
      return true;
    });
    const itaList = scopeList.filter((m) => Boolean(m.is_italian));
    return {
      rawMatches: italyOnly ? itaList : scopeList,
      italianCount: itaList.length,
      allCount: scopeList.length,
    };
  }, [catalogMatches, statusFilter, selectedSportType, qNorm, italyOnly]);

  useEffect(() => {
    setVisibleCount(CHUNK_SIZE);
  }, [italyOnly, selectedSportType, statusFilter, selectedLeague, sortBy, qNorm]);

  const leagues = useMemo(() => {
    const set = new Set<string>();
    for (const m of rawMatches) {
      if (m.league_name) set.add(m.league_name);
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b, 'it'));
  }, [rawMatches]);

  const matches = useMemo(() => {
    let list = [...rawMatches];
    if (statusFilter === 'live') {
      list = list.filter((m) => m.is_live);
    } else if (statusFilter === 'upcoming') {
      list = list.filter((m) => !m.is_live && !m.is_finished);
    } else if (statusFilter === 'finished') {
      list = list.filter((m) => m.is_finished);
    }
    if (selectedLeague) {
      list = list.filter((m) => m.league_name === selectedLeague);
    }
    if (sortBy === 'time') {
      list.sort((a, b) => (a.match_date_ms || 0) - (b.match_date_ms || 0));
    } else if (sortBy === 'league') {
      list.sort((a, b) => a.league_name.localeCompare(b.league_name, 'it'));
    }
    return list;
  }, [rawMatches, statusFilter, selectedLeague, sortBy]);

  const upcomingEvents = useMemo(() => {
    let list = rawMatches.filter((m) => !m.is_live && !m.is_finished);
    if (selectedLeague) {
      list = list.filter((m) => m.league_name === selectedLeague);
    }
    list.sort((a, b) => (a.match_date_ms || 0) - (b.match_date_ms || 0) || a.match_id - b.match_id);
    return list;
  }, [rawMatches, selectedLeague]);

  const liveCount = useMemo(() => matches.filter((m) => m.is_live).length, [matches]);
  const showUpcomingSection = !committedSearch && statusFilter === 'all' && upcomingEvents.length > 0;
  const visibleUpcoming = upcomingEvents.slice(0, upcomingLimit);
  const visibleMatches = useMemo(() => matches.slice(0, visibleCount), [matches, visibleCount]);
  const effectiveUpdatedAt = Math.max(data?.live_updated_at || 0, data?.updated_at || 0);
  const updatedAgoText = formatUpdatedAgo(effectiveUpdatedAt, nowClockMs);
  const isBgSyncing = isFetching || isLiveRefreshing || Boolean(data?.refreshing);

  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || visibleCount >= matches.length) return;
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisibleCount((prev) => Math.min(matches.length, prev + CHUNK_SIZE));
        }
      },
      { rootMargin: '320px 0px' }
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, [visibleCount, matches.length]);

  const handleWatch = (m: ISportMatch) => {
    navigate(
      buildPlayerUrl({
        source: 'sport',
        mediaId: String(m.match_id),
        sportType: m.sport_type,
        title: m.event_title,
        subtitle: `${m.sport_name}${m.league_name ? ` · ${m.league_name}` : ''}`,
      })
    );
  };

  const handleToggleBookmark = (m: ISportMatch) => {
    const id = `sport:${m.match_id}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'sport',
        media_id: String(m.match_id),
        title: m.event_title,
        aspect: '16:9',
        category: 'saved',
        extra: { sportType: m.sport_type },
      });
    }
  };

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <div className={styles.titleBlock}>
          <h1>{committedSearch ? `Sport · «${committedSearch}»` : 'Sport'}</h1>
          {updatedAgoText ? (
            <span className={styles.swrStatusBadge} title="Cache SWR locale + aggiornamento prioritario punteggi LIVE">
              <Clock size={12} aria-hidden="true" />
              <span>Aggiornato {updatedAgoText}</span>
              {isBgSyncing ? <span className={styles.swrSyncDot}>· sync live…</span> : null}
            </span>
          ) : null}
        </div>

        <div className={styles.controls}>
          {(['all', 'live', 'upcoming', 'finished'] as const).map((st) => (
            <button
              key={st}
              type="button"
              className={`${styles.chip} ${statusFilter === st ? styles.chipActive : ''}`}
              onClick={() => setStatusFilter(st)}
            >
              {st === 'all'
                ? 'Tutti'
                : st === 'live'
                  ? 'Solo LIVE'
                  : st === 'upcoming'
                    ? 'In programma'
                    : 'Conclusi'}
            </button>
          ))}

          {leagues.length > 0 ? (
            <select
              className={styles.select}
              aria-label="Filtra per competizione"
              value={selectedLeague}
              onChange={(e) => setSelectedLeague(e.target.value)}
            >
              <option value="">Tutte le leghe ({leagues.length})</option>
              {leagues.map((lg) => (
                <option key={lg} value={lg}>
                  {lg}
                </option>
              ))}
            </select>
          ) : null}

          <select
            className={styles.select}
            aria-label="Ordina eventi"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as MatchSortBy)}
          >
            <option value="default">Ordina: Live prima</option>
            <option value="time">Ordina: Orario</option>
            <option value="league">Ordina: Competizione</option>
          </select>

          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => void forceRefresh()}
            disabled={isFetching || isLiveRefreshing}
          >
            <RefreshCw size={14} />
            Aggiorna
          </button>
        </div>
      </div>

      <div className={styles.filtersRow} role="tablist" aria-label="Sport">
        <button
          type="button"
          role="tab"
          aria-selected={selectedSportType === 0}
          className={`${styles.chip} ${selectedSportType === 0 ? styles.chipActive : ''}`}
          onClick={() => {
            setSelectedSportType(0);
            setSelectedLeague('');
          }}
        >
          Tutti gli sport
        </button>
        {sports.map((sp) => (
          <button
            key={sp.sport_type}
            type="button"
            role="tab"
            aria-selected={selectedSportType === sp.sport_type}
            className={`${styles.chip} ${selectedSportType === sp.sport_type ? styles.chipActive : ''}`}
            onClick={() => {
              setSelectedSportType(sp.sport_type);
              setSelectedLeague('');
            }}
          >
            {sp.name}
          </button>
        ))}

        {/* Switcher stile VAZN in alto a destra: ITALIA (preimpostato) | Tutti (internazionali), combinabile con ogni sport */}
        <div className={styles.scopeSwitch} role="group" aria-label="Filtro geografico Sport">
          <button
            type="button"
            aria-pressed={italyOnly}
            className={`${styles.scopeBtn} ${italyOnly ? styles.scopeBtnActive : ''}`}
            onClick={() => {
              setItalyOnly(true);
              setSelectedLeague('');
            }}
            title="Solo squadre, competizioni (Serie A, B, C, D, Coppa Italia...) e atleti italiani"
          >
            <span className={styles.italyFlag} aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <span>ITALIA</span>
            <span className={styles.italyCount}>({italianCount})</span>
          </button>
          <button
            type="button"
            aria-pressed={!italyOnly}
            className={`${styles.scopeBtn} ${!italyOnly ? styles.scopeBtnActive : ''}`}
            onClick={() => {
              setItalyOnly(false);
              setSelectedLeague('');
            }}
            title="Tutte le partite e competizioni internazionali"
          >
            <Globe size={13} />
            <span>Tutti</span>
            <span className={styles.italyCount}>({allCount})</span>
          </button>
        </div>
      </div>

      {error ? (
        <ErrorCard
          variant="offline"
          title="Servizio Sport non raggiungibile"
          detail={error instanceof Error ? error.message : 'Impossibile recuperare le partite.'}
          primaryLabel="Riprova"
          onPrimary={() => refetch()}
        />
      ) : isLoading ? (
        <SkeletonGrid variant="match" count={9} />
      ) : matches.length === 0 ? (
        <ErrorCard
          variant="empty"
          title={
            committedSearch
              ? `Nessun risultato per «${committedSearch}»`
              : italyOnly
                ? 'Nessun evento ITALIA attivo con i filtri correnti'
                : 'Nessun evento sportivo trovato'
          }
          detail={
            italyOnly
              ? 'Al momento non ci sono squadre o atleti italiani con questi filtri. Passa a «Tutti» per vedere le partite internazionali.'
              : 'Modifica i filtri attivi o aggiorna la lista degli eventi.'
          }
          primaryLabel={italyOnly ? 'Mostra tutte le partite (Tutti)' : 'Resetta filtri'}
          onPrimary={() => {
            clearSearch();
            setStatusFilter('all');
            setSelectedLeague('');
            if (italyOnly) {
              setItalyOnly(false);
            }
          }}
        />
      ) : (
        <>
          {/* Sezione "Eventi in arrivo" stile VAZN (estesa per mostrare più partite con loghi e bandiere) */}
          {showUpcomingSection ? (
            <section className={styles.upcomingSection} aria-label="Eventi in arrivo">
              <div className={styles.sectionHeader}>
                <div className={styles.sectionTitleWrap}>
                  <span className={styles.sectionAccentBar} aria-hidden="true" />
                  <h2 className={styles.sectionTitle}>Eventi in arrivo</h2>
                  <span className={styles.sectionCount}>
                    {visibleUpcoming.length} di {upcomingEvents.length}
                  </span>
                </div>
                <button
                  type="button"
                  className="sc-btn-link"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  onClick={() => setStatusFilter('upcoming')}
                >
                  <span>Vedi tutti in programma</span>
                  <ArrowRight size={14} />
                </button>
              </div>

              <div className={styles.upcomingList}>
                {visibleUpcoming.map((m) => {
                  const isSaved = savedIds.has(`sport:${m.match_id}`);
                  const hasTeams = Boolean(m.home_name && m.away_name);
                  const showLeagueImg = Boolean(m.league_logo && m.league_logo !== m.country_flag);
                  return (
                    <div
                      key={`up-${m.match_id}`}
                      className={styles.upcomingRow}
                      onClick={() => openDetails(m)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          openDetails(m);
                        }
                      }}
                    >
                      <div className={styles.upTimeCol}>
                        <span className={styles.upTime}>{m.time_str || '--:--'}</span>
                        <span className={styles.upDay}>{formatUpcomingDay(m.match_date_ms)}</span>
                      </div>

                      <div className={styles.upLeagueCol}>
                        <SportFlagImg flagUrl={m.country_flag} alt={m.country_name} />
                        {showLeagueImg ? (
                          <img
                            className={styles.upLeagueLogo}
                            src={m.league_logo}
                            alt=""
                            loading="lazy"
                            decoding="async"
                            onError={(e) => {
                              (e.currentTarget as HTMLImageElement).style.display = 'none';
                            }}
                          />
                        ) : null}
                        <span
                          className={styles.upLeagueText}
                          title={[m.country_name, m.league_name || m.sport_name].filter(Boolean).join(' · ')}
                        >
                          {m.league_name || m.sport_name}
                        </span>
                      </div>

                      <div className={styles.upMatchCol}>
                        {hasTeams ? (
                          <>
                            <div className={styles.upTeamHome}>
                              <SportFlagImg flagUrl={m.home_flag} alt="" compact />
                              <span className={styles.upTeamName} title={m.home_name}>
                                {m.home_name}
                              </span>
                              <SportTeamCrest logoUrl={m.home_logo} name={m.home_name} size={28} />
                            </div>
                            <span className={styles.upVsPill}>VS</span>
                            <div className={styles.upTeamAway}>
                              <SportTeamCrest logoUrl={m.away_logo} name={m.away_name} size={28} />
                              <span className={styles.upTeamName} title={m.away_name}>
                                {m.away_name}
                              </span>
                              <SportFlagImg flagUrl={m.away_flag} alt="" compact />
                            </div>
                          </>
                        ) : (
                          <div className={styles.upSingleEvent}>
                            <SportTeamCrest
                              logoUrl={m.home_logo || m.country_flag}
                              name={m.event_title}
                              size={26}
                            />
                            <span className={styles.upTeamName}>{m.event_title}</span>
                          </div>
                        )}
                      </div>

                      <div className={styles.upActions} onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          className={`${styles.upRemindBtn} ${isSaved ? styles.upRemindBtnActive : ''}`}
                          onClick={() => handleToggleBookmark(m)}
                          title={isSaved ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark / Avvisa'}
                        >
                          {isSaved ? <BellRing size={13} /> : <Bell size={13} />}
                          <span>{isSaved ? 'Salvato' : 'Avvisa'}</span>
                        </button>
                        <button
                          type="button"
                          className={styles.upIconBtn}
                          onClick={() => openDetails(m)}
                          title="Dettagli e statistiche VAZN"
                          aria-label="Dettagli evento"
                        >
                          <BarChart2 size={14} />
                        </button>
                        {m.has_stream ? (
                          <button
                            type="button"
                            className={`sc-btn-primary ${styles.upPlayBtn}`}
                            onClick={() => handleWatch(m)}
                            title="Apri player stream"
                          >
                            <Play size={12} />
                          </button>
                        ) : null}
                      </div>
                    </div>
                  );
                })}
              </div>

              {upcomingEvents.length > 12 ? (
                <div className={styles.upFooterRow}>
                  {upcomingLimit < upcomingEvents.length ? (
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 32, padding: '0 14px', fontSize: 12 }}
                      onClick={() => setUpcomingLimit((n) => Math.min(upcomingEvents.length, n + 12))}
                    >
                      <ChevronDown size={14} />
                      Mostra altre partite ({upcomingEvents.length - upcomingLimit} rimanenti)
                    </button>
                  ) : null}
                  {upcomingLimit > 12 ? (
                    <button
                      type="button"
                      className="sc-btn-link"
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}
                      onClick={() => setUpcomingLimit(12)}
                    >
                      <ChevronUp size={14} />
                      Riduci
                    </button>
                  ) : null}
                </div>
              ) : null}
            </section>
          ) : null}

          <section className={styles.matchesSection}>
            <div className={styles.sectionHeader}>
              <div className={styles.sectionTitleWrap}>
                <span className={styles.sectionAccentBar} aria-hidden="true" />
                <h2 className={styles.sectionTitle}>
                  {statusFilter === 'live'
                    ? 'In diretta ora'
                    : statusFilter === 'upcoming'
                      ? 'Tutti gli eventi in programma'
                      : statusFilter === 'finished'
                        ? 'Partite concluse'
                        : 'In diretta & tutte le partite'}
                </h2>
                <span className={styles.sectionCount}>
                  {liveCount > 0 ? `${liveCount} LIVE · ` : ''}
                  {matches.length} eventi
                </span>
              </div>
            </div>

            <div className={styles.grid}>
              {visibleMatches.map((match) => (
                <SportMatchCard
                  key={match.match_id}
                  match={match}
                  isBookmarked={savedIds.has(`sport:${match.match_id}`)}
                  onWatch={() => handleWatch(match)}
                  onDetails={() => openDetails(match)}
                  onToggleBookmark={() => handleToggleBookmark(match)}
                />
              ))}
            </div>
            {visibleCount < matches.length ? (
              <div ref={sentinelRef} className={styles.chunkFooter}>
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => setVisibleCount((prev) => Math.min(matches.length, prev + CHUNK_SIZE))}
                >
                  <ChevronDown size={14} />
                  <span>
                    Mostra altri eventi ({matches.length - visibleCount} rimanenti)
                  </span>
                </button>
              </div>
            ) : null}
          </section>
        </>
      )}

      {/* Modale Extra VAZN: Statistiche, Cronaca Live & Formazioni */}
      {detailsMatch ? (
        <div className={styles.detailsBackdrop} onClick={() => setDetailsMatch(null)} role="presentation">
          <div
            className={`ft-card ${styles.detailsModal}`}
            role="dialog"
            aria-modal="true"
            aria-label={detailsMatch.event_title}
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.detailsHeader}>
              <div>
                <h2>{detailsMatch.event_title}</h2>
                <p style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
                  {detailsMatch.sport_name}
                  {detailsMatch.league_name ? ` · ${detailsMatch.league_name}` : ''}
                  {detailsMatch.is_live && detailsMatch.minute_str ? ` · LIVE ${detailsMatch.minute_str}` : ''}
                </p>
              </div>
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 30, padding: '0 8px' }}
                onClick={() => setDetailsMatch(null)}
                aria-label="Chiudi dettagli"
              >
                <X size={14} />
              </button>
            </div>

            {detailsLoading ? (
              <p style={{ fontSize: 13, color: 'var(--tertiary-text-color)' }}>Caricamento statistiche VAZN…</p>
            ) : (
              <>
                {(detailsData?.stats || []).length > 0 ? (
                  <div className={styles.detailsList}>
                    <strong style={{ fontSize: 12 }}>Statistiche</strong>
                    {detailsData!.stats.map((st, idx) => (
                      <div key={idx} className={styles.statRow}>
                        <strong className="tabular-nums">{String(st.home ?? st.home_value ?? '-')}</strong>
                        <span className={styles.statLabel}>{String(st.name ?? st.label ?? st.type ?? 'Stat')}</span>
                        <strong className="tabular-nums" style={{ textAlign: 'right' }}>
                          {String(st.away ?? st.away_value ?? '-')}
                        </strong>
                      </div>
                    ))}
                  </div>
                ) : null}

                {(detailsData?.events || []).length > 0 ? (
                  <div className={styles.detailsList}>
                    <strong style={{ fontSize: 12 }}>Eventi live</strong>
                    {detailsData!.events.map((ev, idx) => (
                      <div key={idx} className={styles.eventRow}>
                        <span className="tabular-nums" style={{ color: 'var(--accent-fg)', minWidth: 34 }}>
                          {String(ev.minute ?? ev.time ?? '')}
                        </span>
                        <strong>{String(ev.player ?? ev.text ?? ev.type ?? 'Evento')}</strong>
                        <span style={{ marginLeft: 'auto', color: 'var(--tertiary-text-color)' }}>
                          {String(ev.type ?? ev.kind ?? '')}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : null}

                {(detailsData?.stats || []).length === 0 && (detailsData?.events || []).length === 0 ? (
                  <p style={{ fontSize: 13, color: 'var(--tertiary-text-color)' }}>
                    Statistiche live e cronaca non ancora pubblicate dal provider per questo evento.
                  </p>
                ) : null}
              </>
            )}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button
                type="button"
                className="sc-btn-primary"
                disabled={!detailsMatch.has_stream && !detailsMatch.is_live}
                onClick={() => {
                  const m = detailsMatch;
                  setDetailsMatch(null);
                  handleWatch(m);
                }}
              >
                <Play size={14} />
                Guarda Diretta
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
