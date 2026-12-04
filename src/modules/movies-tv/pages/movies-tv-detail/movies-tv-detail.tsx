import { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, Check, ExternalLink, Play, Plus, Star, Volume2, VolumeX } from 'lucide-react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import type { IMovieTvEpisode, IMovieTvTitle } from '@/shared/types/scena.types';
import { useScTitleDetail } from '../../hooks/useMoviesTv';
import styles from './movies-tv-detail.module.css';

type DetailTab = 'overview' | 'episodes' | 'details' | 'trailer';

function formatViewsCount(views?: number): string {
  const n = Number(views || 0);
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M views`;
  if (n >= 1_000) return `${Math.round(n / 1_000)}K views`;
  return `${n} views`;
}

function formatRuntime(mins?: number): string {
  const m = Number(mins || 0);
  if (!Number.isFinite(m) || m <= 0) return '';
  const h = Math.floor(m / 60);
  const rem = m % 60;
  if (h > 0 && rem > 0) return `${h}h ${rem}m`;
  if (h > 0) return `${h}h`;
  return `${rem} min`;
}

function parseIdSlug(raw: string): { id: number; slug: string } {
  const clean = decodeURIComponent(String(raw || '').trim());
  const m = clean.match(/^(\d+)(?:-(.+))?$/);
  if (!m) return { id: 0, slug: '' };
  return { id: Number(m[1]) || 0, slug: (m[2] || '').trim() };
}

function getScoreColor(score: number): string {
  if (score >= 6.5) return '#22c55e';
  if (score >= 5.0) return '#eab308';
  return '#ef4444';
}

export function MoviesTvDetailPage() {
  const { idSlug = '' } = useParams<{ idSlug: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const preview = (location.state as { preview?: IMovieTvTitle } | null)?.preview;

  const parsed = useMemo(() => parseIdSlug(idSlug), [idSlug]);
  const titleId = parsed.id || preview?.id || 0;
  const slug = parsed.slug || preview?.slug || '';

  const [activeTab, setActiveTab] = useState<DetailTab>('overview');
  const [selectedSeason, setSelectedSeason] = useState<number | undefined>(undefined);
  const [trailerPreviewOn, setTrailerPreviewOn] = useState(false);
  const [selectedTrailerIdx, setSelectedTrailerIdx] = useState(0);

  useEffect(() => {
    setActiveTab('overview');
    setSelectedSeason(undefined);
    setTrailerPreviewOn(false);
    setSelectedTrailerIdx(0);
    window.scrollTo({ top: 0, behavior: 'auto' });
  }, [titleId, slug]);

  const detailQuery = useScTitleDetail(titleId, slug, selectedSeason, titleId > 0 && Boolean(slug));
  const { data: bookmarksData } = useBookmarks();
  const { upsert: upsertBookmark, remove: removeBookmark, togglePin } = useBookmarkMutations();

  const detail = detailQuery.data?.title;
  const displayTitle = detail?.name || preview?.name || slug.replace(/-/g, ' ');
  const mediaType = detail?.type || preview?.type || 'movie';
  const isTv = mediaType === 'tv';
  const seasons = detail?.seasons || [];
  const seasonsCount = seasons.length || detail?.seasons_count || preview?.seasons_count || 0;
  const currentSeason = selectedSeason || detail?.current_season || (seasons[0]?.number ?? 1);
  const episodes = detail?.episodes || [];
  const related = detail?.related || [];
  const trailers = detail?.trailers || [];
  const firstTrailerId = trailers[0]?.youtube_id || '';

  const yearStr = useMemo(() => {
    const rawDate = detail?.release_date || detail?.last_air_date || preview?.release_date || preview?.last_air_date || '';
    const m = String(rawDate).match(/(\d{4})/);
    return m ? m[1] : '';
  }, [detail?.release_date, detail?.last_air_date, preview?.release_date, preview?.last_air_date]);

  const viewsStr = formatViewsCount(detail?.views ?? preview?.views);
  const runtimeStr = !isTv ? formatRuntime(detail?.runtime ?? preview?.runtime) : '';
  const ageVal = detail?.age ?? preview?.age;
  const ageBadge = ageVal !== undefined && ageVal !== null && String(ageVal).trim() !== '' && String(ageVal) !== '0'
    ? String(ageVal).includes('+')
      ? String(ageVal)
      : `${ageVal}+`
    : '';
  const qualityBadge = (detail?.quality || 'HD').toUpperCase();
  const subIta = Boolean(detail?.sub_ita ?? preview?.sub_ita);

  const scoreRaw = detail?.score ?? preview?.score;
  const scoreNum = scoreRaw !== undefined && scoreRaw !== null && scoreRaw !== '' ? Number(scoreRaw) : NaN;
  const hasScore = Number.isFinite(scoreNum) && scoreNum > 0;
  const scorePct = hasScore ? Math.max(0, Math.min(100, (scoreNum / 10) * 100)) : 0;
  const ringRadius = 17;
  const ringCircumference = 2 * Math.PI * ringRadius;
  const ringDashOffset = ringCircumference - (scorePct / 100) * ringCircumference;

  const bookmarkId = `movies_tv:${titleId}`;
  const existingBookmark = (bookmarksData?.items || []).find((b) => b.id === bookmarkId);
  const isBookmarked = Boolean(existingBookmark);
  const isStarred = Boolean(existingBookmark?.pinned);

  const backdropSrc = detail?.backdrop_url || detail?.cover_url || preview?.backdrop_url || preview?.cover_url || detail?.poster_url || preview?.poster_url || '';
  const logoSrc = detail?.logo_url || preview?.logo_url || '';
  const posterSrc = detail?.poster_url || preview?.poster_url || '';
  const castList = detail?.cast || [];
  const genresList = detail?.genres || preview?.genres || [];

  const handlePlayPrimary = () => {
    if (!titleId) return;
    if (isTv) {
      const curEp = existingBookmark?.current_episode;
      const watchedEps = Math.max(0, existingBookmark?.watched_episodes || 0);
      const targetSeason = curEp?.season || existingBookmark?.tracked_season || currentSeason || 1;
      const targetEpNum = curEp?.episode || (watchedEps > 0 ? watchedEps + 1 : episodes[0]?.number || 1);
      const matchedEp = targetSeason === currentSeason ? episodes.find((e) => e.number === targetEpNum) : undefined;
      navigate(
        buildPlayerUrl({
          source: 'movies_tv',
          mediaId: String(titleId),
          slug,
          mediaType: 'tv',
          seasonNumber: targetSeason,
          episodeId: matchedEp?.id || curEp?.episode_id || (targetSeason === currentSeason ? episodes[0]?.id : undefined),
          episodeNumber: matchedEp?.number || targetEpNum,
          startPosSec: existingBookmark && existingBookmark.watched_state !== 'watched' && existingBookmark.progress_sec > 3
            ? existingBookmark.progress_sec
            : undefined,
          title: displayTitle,
          subtitle: matchedEp
            ? `S${String(targetSeason).padStart(2, '0')} E${String(matchedEp.number).padStart(2, '0')} · ${matchedEp.name}`
            : `Serie TV · Stagione ${targetSeason}`,
          coverUrl: posterSrc,
        })
      );
      return;
    }

    navigate(
      buildPlayerUrl({
        source: 'movies_tv',
        mediaId: String(titleId),
        slug,
        mediaType: 'movie',
        startPosSec: existingBookmark && existingBookmark.watched_state !== 'watched' && existingBookmark.progress_sec > 3
          ? existingBookmark.progress_sec
          : undefined,
        title: displayTitle,
        subtitle: 'Film',
        coverUrl: posterSrc,
      })
    );
  };

  const handlePlayEpisode = (ep: IMovieTvEpisode) => {
    navigate(
      buildPlayerUrl({
        source: 'movies_tv',
        mediaId: String(titleId),
        slug,
        mediaType: 'tv',
        seasonNumber: currentSeason,
        episodeId: ep.id,
        episodeNumber: ep.number,
        title: displayTitle,
        subtitle: `S${String(currentSeason).padStart(2, '0')} E${String(ep.number).padStart(2, '0')} · ${ep.name}`,
        coverUrl: posterSrc,
      })
    );
  };

  const handleToggleBookmark = () => {
    if (!titleId) return;
    if (isBookmarked) {
      removeBookmark.mutate(bookmarkId);
      return;
    }
    upsertBookmark.mutate({
      id: bookmarkId,
      source: 'movies_tv',
      media_id: String(titleId),
      slug,
      title: displayTitle,
      aspect: '2:3',
      cover_url: posterSrc,
      category: isTv ? 'tv' : 'saved',
      track_releases: isTv,
      known_seasons: seasonsCount,
      known_episodes: isTv ? episodes.length : 0,
      seasons_info: seasons.map((s) => ({ number: s.number, episodes_count: s.episodes_count })),
      series_status: detail?.status || undefined,
      extra: { type: mediaType, seasonNumber: isTv ? currentSeason : undefined },
    });
  };

  const handleToggleStar = () => {
    if (!titleId) return;
    if (!isBookmarked) {
      upsertBookmark.mutate({
        id: bookmarkId,
        source: 'movies_tv',
        media_id: String(titleId),
        slug,
        title: displayTitle,
        aspect: '2:3',
        cover_url: posterSrc,
        category: isTv ? 'tv' : 'saved',
        track_releases: isTv,
        pinned: true,
        known_seasons: seasonsCount,
        known_episodes: isTv ? episodes.length : 0,
        seasons_info: seasons.map((s) => ({ number: s.number, episodes_count: s.episodes_count })),
        series_status: detail?.status || undefined,
        extra: { type: mediaType, seasonNumber: isTv ? currentSeason : undefined },
      });
    } else {
      togglePin.mutate({ id: bookmarkId, pinned: !isStarred });
    }
  };

  if (!titleId || !slug) {
    return (
      <ErrorCard
        variant="empty"
        title="Titolo non valido"
        detail="Seleziona un film o una serie TV dal catalogo Film & Serie TV."
        primaryLabel="Torna al catalogo"
        onPrimary={() => navigate('/movies-tv')}
      />
    );
  }

  if (detailQuery.error && !preview) {
    return (
      <ErrorCard
        variant="offline"
        title="Impossibile caricare la scheda"
        detail={detailQuery.error instanceof Error ? detailQuery.error.message : 'Errore caricamento titolo.'}
        primaryLabel="Riprova"
        onPrimary={() => detailQuery.refetch()}
        secondaryLabel="Torna al catalogo"
        onSecondary={() => navigate('/movies-tv')}
      />
    );
  }

  const metaItems = [
    yearStr,
    isTv && seasonsCount > 0 ? `${seasonsCount} ${seasonsCount === 1 ? 'stagione' : 'stagioni'}` : runtimeStr,
    viewsStr,
  ].filter(Boolean);

  return (
    <div className={styles.page}>
      <section className={styles.hero}>
        <div className={styles.backdropLayer}>
          {trailerPreviewOn && firstTrailerId ? (
            <iframe
              className={styles.backdropTrailerFrame}
              src={`https://www.youtube-nocookie.com/embed/${encodeURIComponent(firstTrailerId)}?autoplay=1&controls=0&rel=0&modestbranding=1&loop=1&playlist=${encodeURIComponent(firstTrailerId)}`}
              title="Anteprima trailer"
              allow="autoplay; encrypted-media"
            />
          ) : backdropSrc ? (
            <img className={styles.backdropImg} src={backdropSrc} alt={displayTitle} />
          ) : null}
        </div>
        <div className={styles.backdropFadeLeft} aria-hidden="true" />
        <div className={styles.backdropFadeBottom} aria-hidden="true" />

        <div className={styles.heroTopBar}>
          <button type="button" className={styles.backBtn} onClick={() => navigate('/movies-tv')}>
            <ArrowLeft size={14} />
            Catalogo
          </button>
        </div>

        <div className={styles.heroBody}>
          {logoSrc ? (
            <img className={styles.titleLogo} src={logoSrc} alt={displayTitle} />
          ) : (
            <div>
              <div className={styles.typeEyebrow}>
                <span className={styles.typeMark}>S</span>
                <span>{isTv ? 'SERIE' : 'FILM'}</span>
              </div>
              <h1 className={styles.titleHeading}>{displayTitle}</h1>
            </div>
          )}

          <div className={styles.metaRow}>
            {metaItems.map((m, idx) => (
              <span key={`${m}-${idx}`} style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                {idx > 0 ? <span className={styles.metaSep}>-</span> : null}
                <span>{m}</span>
              </span>
            ))}
            {ageBadge ? <span className={styles.metaBox}>{ageBadge}</span> : null}
            {qualityBadge ? <span className={styles.metaBox}>{qualityBadge}</span> : null}
            {subIta ? <span className={styles.metaBox}>SUB</span> : null}
          </div>

          <div className={styles.actionsRow}>
            <button type="button" className={styles.playBtn} onClick={handlePlayPrimary}>
              <Play size={16} fill="currentColor" />
              Riproduci
            </button>

            {hasScore ? (
              <div className={styles.scoreRingWrap} title={`Valutazione: ${scoreNum.toFixed(1)} / 10`}>
                <svg className={styles.scoreSvg} width="40" height="40" viewBox="0 0 40 40">
                  <circle cx="20" cy="20" r={ringRadius} fill="none" stroke="rgba(255,255,255,0.16)" strokeWidth="2.6" />
                  <circle
                    cx="20"
                    cy="20"
                    r={ringRadius}
                    fill="none"
                    stroke={getScoreColor(scoreNum)}
                    strokeWidth="2.6"
                    strokeLinecap="round"
                    strokeDasharray={ringCircumference}
                    strokeDashoffset={ringDashOffset}
                  />
                </svg>
                <span className={styles.scoreValue}>{scoreNum.toFixed(1)}</span>
              </div>
            ) : null}

            <button
              type="button"
              className={`${styles.circleBtn} ${isBookmarked ? styles.circleBtnActive : ''}`}
              onClick={handleToggleBookmark}
              title={isBookmarked ? 'Rimuovi dai Bookmark' : 'Aggiungi ai Bookmark'}
              aria-label={isBookmarked ? 'Rimuovi dai Bookmark' : 'Aggiungi ai Bookmark'}
            >
              {isBookmarked ? <Check size={18} /> : <Plus size={19} />}
            </button>

            <button
              type="button"
              className={`${styles.circleBtn} ${isStarred ? styles.circleBtnStarActive : ''}`}
              onClick={handleToggleStar}
              title={isStarred ? 'Rimuovi dai fissati (PIN)' : 'Fissa nei Bookmark'}
              aria-label={isStarred ? 'Rimuovi dai fissati' : 'Fissa nei Bookmark'}
            >
              <Star size={17} fill={isStarred ? 'currentColor' : 'none'} />
            </button>
          </div>

          {detail?.plot ? (
            <p className={styles.plotText}>{detail.plot}</p>
          ) : detailQuery.isLoading ? (
            <p className={styles.mutedMsg}>Caricamento dettagli…</p>
          ) : null}

          <div className={styles.creditsBlock}>
            {castList.length > 0 ? (
              <div>
                <span className={styles.creditLabel}>Cast:</span>
                <span className={styles.creditValue}>{castList.slice(0, 5).join(', ')}</span>
              </div>
            ) : null}
            {genresList.length > 0 ? (
              <div>
                <span className={styles.creditLabel}>Genere:</span>
                <span className={styles.creditValue}>{genresList.join(', ')}</span>
              </div>
            ) : null}
          </div>
        </div>

        {firstTrailerId ? (
          <button
            type="button"
            className={styles.muteFloatBtn}
            onClick={() => setTrailerPreviewOn((v) => !v)}
            title={trailerPreviewOn ? 'Disattiva anteprima trailer' : 'Riproduci anteprima trailer nello sfondo'}
            aria-label={trailerPreviewOn ? 'Disattiva anteprima trailer' : 'Riproduci anteprima trailer'}
          >
            {trailerPreviewOn ? <Volume2 size={16} /> : <VolumeX size={16} />}
          </button>
        ) : null}

        <nav className={styles.tabsBar} role="tablist" aria-label="Sezioni scheda titolo">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'overview'}
            className={`${styles.tabBtn} ${activeTab === 'overview' ? styles.tabBtnActive : ''}`}
            onClick={() => setActiveTab('overview')}
          >
            Panoramica
          </button>
          {isTv ? (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'episodes'}
              className={`${styles.tabBtn} ${activeTab === 'episodes' ? styles.tabBtnActive : ''}`}
              onClick={() => setActiveTab('episodes')}
            >
              Episodi
            </button>
          ) : null}
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'details'}
            className={`${styles.tabBtn} ${activeTab === 'details' ? styles.tabBtnActive : ''}`}
            onClick={() => setActiveTab('details')}
          >
            Dettagli
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'trailer'}
            className={`${styles.tabBtn} ${activeTab === 'trailer' ? styles.tabBtnActive : ''}`}
            onClick={() => setActiveTab('trailer')}
          >
            Trailer
          </button>
        </nav>
      </section>

      <div className={styles.contentArea}>
        {activeTab === 'overview' ? (
          <>
            <h2 className={styles.sectionHeading}>Correlati</h2>
            {detailQuery.isLoading ? (
              <p className={styles.mutedMsg}>Caricamento titoli correlati…</p>
            ) : related.length === 0 ? (
              <p className={styles.mutedMsg}>Nessun titolo correlato disponibile al momento.</p>
            ) : (
              <div className={styles.relatedRow}>
                {related.map((rel) => {
                  const thumb = rel.cover_url || rel.backdrop_url || rel.poster_url;
                  return (
                    <button
                      key={rel.id}
                      type="button"
                      className={styles.relatedCard}
                      onClick={() =>
                        navigate(`/movies-tv/${rel.id}-${encodeURIComponent(rel.slug || 'titolo')}`, {
                          state: { preview: rel },
                        })
                      }
                      title={rel.name}
                    >
                      {thumb ? <img className={styles.relatedImg} src={thumb} alt={rel.name} loading="lazy" /> : null}
                      <div className={`${styles.relatedOverlay} ${!thumb ? styles.relatedOverlayAlways : ''}`}>
                        <span className={styles.relatedTitle}>{rel.name}</span>
                      </div>
                      {rel.sub_ita ? <span className={styles.subPill}>SUB</span> : null}
                    </button>
                  );
                })}
              </div>
            )}
          </>
        ) : null}

        {activeTab === 'episodes' && isTv ? (
          <>
            <div className={styles.episodesHeader}>
              <h2 className={styles.sectionHeading}>
                Episodi {episodes.length > 0 ? `(${episodes.length})` : ''}
              </h2>
              {seasons.length > 0 ? (
                <select
                  className={styles.seasonSelect}
                  aria-label="Seleziona stagione"
                  value={currentSeason}
                  onChange={(e) => setSelectedSeason(Number(e.target.value))}
                >
                  {seasons.map((s) => (
                    <option key={s.id || s.number} value={s.number}>
                      {s.name || `Stagione ${s.number}`} ({s.episodes_count} ep.)
                    </option>
                  ))}
                </select>
              ) : null}
            </div>

            {detailQuery.isFetching && episodes.length === 0 ? (
              <p className={styles.mutedMsg}>Caricamento episodi…</p>
            ) : episodes.length === 0 ? (
              <p className={styles.mutedMsg}>Nessun episodio disponibile per questa stagione.</p>
            ) : (
              <div className={styles.episodesGrid}>
                {episodes.map((ep) => (
                  <button
                    key={ep.id}
                    type="button"
                    className={styles.episodeCard}
                    onClick={() => handlePlayEpisode(ep)}
                  >
                    <div className={styles.episodeThumbWrap}>
                      {ep.thumbnail_url || backdropSrc ? (
                        <img
                          className={styles.episodeThumb}
                          src={ep.thumbnail_url || backdropSrc}
                          alt={ep.name}
                          loading="lazy"
                        />
                      ) : null}
                      <div className={styles.episodePlayBadge}>
                        <Play size={28} fill="#ffffff" color="#ffffff" />
                      </div>
                      {ep.duration ? <span className={styles.episodeDur}>{ep.duration} min</span> : null}
                    </div>
                    <div className={styles.episodeInfo}>
                      <div className={styles.episodeTitleRow}>
                        <span className={styles.episodeNum}>E{ep.number}</span>
                        <span>{ep.name}</span>
                      </div>
                      {ep.plot ? <p className={styles.episodePlot}>{ep.plot}</p> : null}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </>
        ) : null}

        {activeTab === 'details' ? (
          <>
            <h2 className={styles.sectionHeading}>Dettagli</h2>
            <div className={styles.detailsGrid}>
              <div className={styles.detailBox}>
                <span className={styles.detailBoxLabel}>Titolo</span>
                <span className={styles.detailBoxValue}>
                  {displayTitle}
                  {detail?.original_name && detail.original_name !== displayTitle ? ` (${detail.original_name})` : ''}
                </span>
              </div>
              <div className={styles.detailBox}>
                <span className={styles.detailBoxLabel}>Tipo</span>
                <span className={styles.detailBoxValue}>{isTv ? 'Serie TV' : 'Film'}</span>
              </div>
              {yearStr ? (
                <div className={styles.detailBox}>
                  <span className={styles.detailBoxLabel}>Uscita</span>
                  <span className={styles.detailBoxValue}>{detail?.release_date || yearStr}</span>
                </div>
              ) : null}
              {detail?.status ? (
                <div className={styles.detailBox}>
                  <span className={styles.detailBoxLabel}>Stato</span>
                  <span className={styles.detailBoxValue}>{detail.status}</span>
                </div>
              ) : null}
              {isTv && seasonsCount > 0 ? (
                <div className={styles.detailBox}>
                  <span className={styles.detailBoxLabel}>Stagioni</span>
                  <span className={styles.detailBoxValue}>{seasonsCount}</span>
                </div>
              ) : runtimeStr ? (
                <div className={styles.detailBox}>
                  <span className={styles.detailBoxLabel}>Durata</span>
                  <span className={styles.detailBoxValue}>{runtimeStr}</span>
                </div>
              ) : null}
              {genresList.length > 0 ? (
                <div className={styles.detailBox}>
                  <span className={styles.detailBoxLabel}>Generi</span>
                  <span className={styles.detailBoxValue}>{genresList.join(', ')}</span>
                </div>
              ) : null}
              {castList.length > 0 ? (
                <div className={styles.detailBox}>
                  <span className={styles.detailBoxLabel}>Cast</span>
                  <span className={styles.detailBoxValue}>{castList.join(', ')}</span>
                </div>
              ) : null}
              {(detail?.directors?.length || 0) > 0 ? (
                <div className={styles.detailBox}>
                  <span className={styles.detailBoxLabel}>Regia / Creatori</span>
                  <span className={styles.detailBoxValue}>{detail!.directors!.join(', ')}</span>
                </div>
              ) : null}
              {(detail?.countries?.length || 0) > 0 ? (
                <div className={styles.detailBox}>
                  <span className={styles.detailBoxLabel}>Paese</span>
                  <span className={styles.detailBoxValue}>{detail!.countries!.join(', ')}</span>
                </div>
              ) : null}
              <div className={styles.detailBox}>
                <span className={styles.detailBoxLabel}>Qualità &amp; Audio</span>
                <span className={styles.detailBoxValue}>
                  {qualityBadge}
                  {subIta ? ' · Sottotitoli ITA' : ' · Italiano'}
                </span>
              </div>
            </div>
          </>
        ) : null}

        {activeTab === 'trailer' ? (
          <>
            <h2 className={styles.sectionHeading}>Trailer</h2>
            {trailers.length === 0 ? (
              <p className={styles.mutedMsg}>Nessun trailer disponibile per questo titolo.</p>
            ) : (
              <div className={styles.trailerWrap}>
                {trailers.length > 1 ? (
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    {trailers.map((tr, idx) => (
                      <button
                        key={tr.youtube_id}
                        type="button"
                        className={selectedTrailerIdx === idx ? 'sc-btn-primary' : 'sc-btn-secondary'}
                        style={{ height: 30, fontSize: 12 }}
                        onClick={() => setSelectedTrailerIdx(idx)}
                      >
                        {tr.name || `Trailer ${idx + 1}`}
                      </button>
                    ))}
                  </div>
                ) : null}
                <div className={styles.trailerFrameBox}>
                  <iframe
                    className={styles.trailerIframe}
                    src={`https://www.youtube-nocookie.com/embed/${encodeURIComponent(trailers[selectedTrailerIdx]?.youtube_id || firstTrailerId)}?rel=0`}
                    title={trailers[selectedTrailerIdx]?.name || 'Trailer'}
                    allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                    allowFullScreen
                  />
                </div>
                <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    style={{ height: 30, fontSize: 12 }}
                    onClick={() => {
                      const vid = trailers[selectedTrailerIdx]?.youtube_id || firstTrailerId;
                      const url = `https://www.youtube.com/watch?v=${encodeURIComponent(vid)}`;
                      if (window.scena?.openExternal) void window.scena.openExternal(url);
                      else window.open(url, '_blank', 'noopener,noreferrer');
                    }}
                  >
                    <ExternalLink size={13} />
                    Apri trailer su YouTube
                  </button>
                </div>
              </div>
            )}
          </>
        ) : null}
      </div>
    </div>
  );
}
