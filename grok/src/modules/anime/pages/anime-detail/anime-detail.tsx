import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Bell, BellRing, Bookmark, CalendarClock, Film, Play, Search } from 'lucide-react';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { PosterCard } from '@/shared/components/PosterCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import type { IAnimeItem, IAnimeNextAiring } from '@/shared/types/scena.types';
import { useAnimeDetail, useAnimeEpisodes } from '../../hooks/useAnime';
import styles from './anime-detail.module.css';

type Lang = 'SUB_ITA' | 'DUB_ITA';

function formatNextAiringTag(nextAiring: IAnimeNextAiring | null | undefined, nowMs: number): string {
  if (!nextAiring || !nextAiring.airing_at) return '';
  const targetMs = nextAiring.airing_ts ? nextAiring.airing_ts * 1000 : Date.parse(nextAiring.airing_at);
  if (!Number.isFinite(targetMs)) return '';

  const diffSec = Math.round((targetMs - nowMs) / 1000);
  const epLabel = nextAiring.episode > 0 ? `Episodio ${nextAiring.episode}` : 'Prossimo episodio';

  if (diffSec <= 0) {
    if (diffSec >= -15 * 60) {
      return `${epLabel} in uscita ora (${nextAiring.air_time})`;
    }
    return '';
  }

  const nowDate = new Date(nowMs);
  const targetDate = new Date(targetMs);
  const isSameDay =
    nowDate.getFullYear() === targetDate.getFullYear() &&
    nowDate.getMonth() === targetDate.getMonth() &&
    nowDate.getDate() === targetDate.getDate();

  if (isSameDay) {
    const totalMin = Math.max(1, Math.ceil(diffSec / 60));
    const hours = Math.floor(totalMin / 60);
    const mins = totalMin % 60;
    if (hours >= 1) {
      const hPart = `${hours} ${hours === 1 ? 'ora' : 'ore'}`;
      const mPart = mins > 0 ? ` e ${mins} min` : '';
      return `${epLabel} in arrivo tra ${hPart}${mPart} (ore ${nextAiring.air_time})`;
    }
    return `${epLabel} in arrivo tra ${totalMin} ${totalMin === 1 ? 'minuto' : 'minuti'} (ore ${nextAiring.air_time})`;
  }

  return `${epLabel} in arrivo giorno ${nextAiring.date_it} ore ${nextAiring.air_time}`;
}

function extractYouTubeVideoId(rawUrl: string | undefined): string {
  const s = String(rawUrl || '').trim();
  if (!s) return '';
  if (/^[A-Za-z0-9_-]{11}$/.test(s)) return s;
  try {
    const u = new URL(s.startsWith('http') ? s : `https://${s}`);
    const host = u.hostname.replace(/^www\./, '').toLowerCase();
    if (host === 'youtu.be') {
      const id = u.pathname.replace(/^\/+/, '').split('/')[0];
      if (id && id.length >= 6) return id;
    }
    if (host.includes('youtube.com') || host.includes('youtube-nocookie.com')) {
      const v = u.searchParams.get('v');
      if (v && v.length >= 6) return v;
      const m = u.pathname.match(/\/(?:embed|shorts|live|v)\/([A-Za-z0-9_-]{6,})/);
      if (m) return m[1];
    }
  } catch {
    const m = s.match(/(?:v=|youtu\.be\/|embed\/|shorts\/)([A-Za-z0-9_-]{11})/);
    if (m) return m[1];
  }
  return '';
}

function langsAvailable(langs: string[] | undefined): Lang[] {
  const up = (langs || []).map((l) => String(l).toUpperCase());
  const out: Lang[] = [];
  if (up.length === 0 || up.some((l) => l.includes('SUB'))) out.push('SUB_ITA');
  if (up.some((l) => l.includes('DUB') || l === 'ITA')) out.push('DUB_ITA');
  return out.length ? out : ['SUB_ITA'];
}

export function AnimeDetailPage() {
  const { slug = '' } = useParams();
  const navigate = useNavigate();
  const detailQuery = useAnimeDetail(slug);
  const episodesQuery = useAnimeEpisodes(slug);
  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedMap = useMemo(
    () => new Map((bookmarksData?.items || []).map((b) => [b.id, b])),
    [bookmarksData?.items]
  );
  const savedIds = useMemo(() => new Set(savedMap.keys()), [savedMap]);
  const [lang, setLang] = useState<Lang | null>(null);
  const [showAllSynopsis, setShowAllSynopsis] = useState(false);
  const [epSearch, setEpSearch] = useState('');
  const [epRangeIdx, setEpRangeIdx] = useState(0);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const anime = detailQuery.data?.anime;
  const relations = detailQuery.data?.relations || [];
  const episodes = episodesQuery.data?.episodes || [];
  const langs = useMemo(() => langsAvailable(anime?.languages), [anime?.languages]);
  const activeLang: Lang = lang && langs.includes(lang) ? lang : langs[0];

  const hasNextAiring = Boolean(anime?.next_airing?.airing_at);
  useEffect(() => {
    if (!hasNextAiring) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, [hasNextAiring, slug]);

  const nextAiringLabel = useMemo(
    () => formatNextAiringTag(anime?.next_airing, nowMs),
    [anime?.next_airing, nowMs]
  );

  const EP_PAGE_SIZE = 50;
  const filteredEpisodes = useMemo(() => {
    const q = epSearch.trim().toLowerCase();
    if (q) {
      return episodes.filter(
        (ep) => String(ep.number).includes(q) || ep.title.toLowerCase().includes(q)
      );
    }
    if (episodes.length <= EP_PAGE_SIZE) return episodes;
    const start = epRangeIdx * EP_PAGE_SIZE;
    return episodes.slice(start, start + EP_PAGE_SIZE);
  }, [episodes, epSearch, epRangeIdx]);

  const epRanges = useMemo(() => {
    if (episodes.length <= EP_PAGE_SIZE) return [];
    const chunks: Array<{ idx: number; label: string }> = [];
    for (let i = 0; i < episodes.length; i += EP_PAGE_SIZE) {
      const from = episodes[i]?.number ?? i + 1;
      const to = episodes[Math.min(episodes.length - 1, i + EP_PAGE_SIZE - 1)]?.number ?? i + EP_PAGE_SIZE;
      chunks.push({ idx: i / EP_PAGE_SIZE, label: `${from}–${to}` });
    }
    return chunks;
  }, [episodes]);

  const groups = useMemo(() => {
    const map = new Map<string, IAnimeItem[]>();
    for (const r of relations) {
      const arr = map.get(r.label) || [];
      arr.push(r.anime);
      map.set(r.label, arr);
    }
    return Array.from(map.entries());
  }, [relations]);

  const play = (episodeNumber: number) => {
    if (!anime) return;
    navigate(
      buildPlayerUrl({
        source: 'anime',
        mediaId: `${anime.slug}:${episodeNumber}`,
        slug: anime.slug,
        episodeNumber,
        lang: activeLang,
        title: anime.title,
        subtitle: `Episodio ${episodeNumber} · ${activeLang.replace('_', ' ')}`,
        coverUrl: anime.cover_url,
      })
    );
  };

  const toggleBookmark = () => {
    if (!anime) return;
    const id = `anime:${anime.slug}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      const statusLow = (anime.status || '').toLowerCase();
      const isUpcoming = statusLow.includes('arrivo');
      upsert.mutate({
        id,
        source: 'anime',
        media_id: anime.slug,
        slug: anime.slug,
        title: anime.title,
        aspect: '2:3',
        cover_url: anime.cover_url,
        category: 'anime',
        known_episodes: episodes.length || anime.episode_count || 0,
        is_upcoming: isUpcoming,
        track_releases: statusLow.includes('corso') || isUpcoming,
        extra: { episodeNumber: 1, lang: activeLang },
      });
    }
  };

  const toggleTrackEpisodes = () => {
    if (!anime) return;
    const id = `anime:${anime.slug}`;
    const existing = savedMap.get(id);
    const statusLow = (anime.status || '').toLowerCase();
    const isUpcoming = statusLow.includes('arrivo');
    const currentlyTracking = Boolean(existing?.track_releases);
    upsert.mutate({
      id,
      source: 'anime',
      media_id: anime.slug,
      slug: anime.slug,
      title: anime.title,
      aspect: '2:3',
      cover_url: anime.cover_url,
      category: 'anime',
      known_episodes: episodes.length || anime.episode_count || existing?.known_episodes || 0,
      is_upcoming: isUpcoming,
      track_releases: !currentlyTracking,
      extra: { ...(existing?.extra || {}), episodeNumber: existing?.extra?.episodeNumber || 1, lang: activeLang },
    });
  };

  const openTrailerInApp = () => {
    if (!anime?.trailer_url) return;
    const ytId = extractYouTubeVideoId(anime.trailer_url);
    if (ytId) {
      navigate(
        buildPlayerUrl({
          source: 'youtube',
          mediaId: ytId,
          title: `${anime.title} — Trailer`,
          subtitle: 'YouTube · Trailer Anime',
          coverUrl: anime.cover_url,
        })
      );
      return;
    }
    if (window.scena?.openExternal) window.scena.openExternal(anime.trailer_url);
    else window.open(anime.trailer_url, '_blank', 'noopener,noreferrer');
  };

  if (detailQuery.isLoading) return <SkeletonGrid variant="poster" count={8} />;
  if (detailQuery.error || !anime) {
    return (
      <ErrorCard
        variant="domain_unreachable"
        title="Scheda anime non disponibile"
        detail={detailQuery.error instanceof Error ? detailQuery.error.message : 'Impossibile caricare i dettagli.'}
        urlHint="https://animeunion.tv"
        primaryLabel="Riprova"
        onPrimary={() => detailQuery.refetch()}
      />
    );
  }

  const meta = [
    anime.format,
    anime.year ? String(anime.year) : '',
    anime.season,
    anime.status,
    anime.episode_count ? `${anime.episode_count} episodi` : '',
    anime.duration ? `${anime.duration} min` : '',
    anime.score ? `★ ${anime.score}` : '',
  ].filter(Boolean);
  const synopsis = anime.synopsis || '';
  const longSynopsis = synopsis.length > 420;

  return (
    <div className={styles.page}>
      <section
        className={styles.hero}
        style={anime.banner_url ? { backgroundImage: `linear-gradient(to top, var(--card-bg-color), rgba(0,0,0,0.55)), url(${anime.banner_url})` } : undefined}
      >
        {anime.cover_url ? <img className={styles.cover} src={anime.cover_url} alt={anime.title} /> : null}
        <div className={styles.info}>
          <h1>{anime.title}</h1>
          {anime.title_orig && anime.title_orig !== anime.title ? <p className={styles.orig}>{anime.title_orig}</p> : null}
          {nextAiringLabel ? (
            <div className={styles.airingTagRow}>
              <span
                className={`${styles.airingTag} ${anime.next_airing?.is_today ? styles.airingTagToday : ''}`}
              >
                <CalendarClock size={14} />
                <span>{nextAiringLabel}</span>
              </span>
              {anime.next_airing?.hiatus_note ? (
                <span className={styles.hiatusTag}>{anime.next_airing.hiatus_note}</span>
              ) : null}
            </div>
          ) : null}
          {meta.length ? <p className={styles.meta}>{meta.join(' · ')}</p> : null}
          {anime.genres.length ? (
            <div className={styles.tags}>
              {anime.genres.map((g) => (
                <span key={g} className={styles.tag}>{g}</span>
              ))}
            </div>
          ) : null}
          {anime.studios.length ? <p className={styles.meta}>Studio: {anime.studios.join(', ')}</p> : null}
          {synopsis ? (
            <p className={styles.synopsis}>
              {showAllSynopsis || !longSynopsis ? synopsis : `${synopsis.slice(0, 420)}…`}
              {longSynopsis ? (
                <button type="button" className="sc-btn-link" onClick={() => setShowAllSynopsis((v) => !v)}>
                  {showAllSynopsis ? ' Mostra meno' : ' Leggi tutto'}
                </button>
              ) : null}
            </p>
          ) : null}
          <div className={styles.actions}>
            <button type="button" className={styles.primaryBtn} onClick={() => play(episodes[0]?.number || 1)}>
              <Play size={16} /> Guarda ep. {episodes[0]?.number || 1}
            </button>
            {langs.length > 1
              ? langs.map((l) => (
                  <button
                    key={l}
                    type="button"
                    className={`${styles.chip} ${activeLang === l ? styles.chipActive : ''}`}
                    onClick={() => setLang(l)}
                  >
                    {l === 'DUB_ITA' ? 'DUB ITA' : 'SUB ITA'}
                  </button>
                ))
              : null}
            <button type="button" className={styles.chip} onClick={toggleBookmark}>
              <Bookmark size={14} /> {savedIds.has(`anime:${anime.slug}`) ? 'Salvato' : 'Salva'}
            </button>
            <button
              type="button"
              className={`${styles.chip} ${savedMap.get(`anime:${anime.slug}`)?.track_releases ? styles.chipActive : ''}`}
              onClick={toggleTrackEpisodes}
              title="Ricevi notifica in Bookmark quando escono nuovi episodi"
            >
              {savedMap.get(`anime:${anime.slug}`)?.track_releases ? <BellRing size={14} /> : <Bell size={14} />}
              {savedMap.get(`anime:${anime.slug}`)?.track_releases ? 'Tracking episodi attivo' : 'Segui nuovi episodi'}
            </button>
            {anime.trailer_url ? (
              <button
                type="button"
                className={styles.chip}
                onClick={openTrailerInApp}
                title="Riproduci trailer nel player YouTube di SCENA"
              >
                <Film size={14} /> Trailer
              </button>
            ) : null}
          </div>
          {anime.alt_titles && anime.alt_titles.length > 0 ? (
            <p className={styles.meta}>Titoli alternativi: {anime.alt_titles.join(' · ')}</p>
          ) : null}
        </div>
      </section>

      <section className={styles.section}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <h2>Episodi{episodes.length ? ` (${episodes.length})` : ''}</h2>
          {episodes.length > 12 ? (
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
              {epRanges.length > 0 && !epSearch ? (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {epRanges.map((rg) => (
                    <button
                      key={rg.idx}
                      type="button"
                      className={`${styles.chip} ${epRangeIdx === rg.idx ? styles.chipActive : ''}`}
                      style={{ height: 28, padding: '0 8px' }}
                      onClick={() => setEpRangeIdx(rg.idx)}
                    >
                      {rg.label}
                    </button>
                  ))}
                </div>
              ) : null}
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '0 8px', height: 30, borderRadius: 6, border: '1px solid var(--border-subtle-color)', backgroundColor: 'var(--search-bar-color)' }}>
                <Search size={13} />
                <input
                  type="search"
                  value={epSearch}
                  onChange={(e) => setEpSearch(e.target.value)}
                  placeholder="Cerca ep…"
                  style={{ border: 'none', background: 'transparent', outline: 'none', width: 110, fontSize: 12 }}
                />
              </label>
            </div>
          ) : null}
        </div>
        {episodesQuery.isLoading ? (
          <p className={styles.meta}>Caricamento episodi…</p>
        ) : filteredEpisodes.length === 0 ? (
          <p className={styles.meta}>Nessun episodio disponibile per questo filtro.</p>
        ) : (
          <div className={styles.epGrid}>
            {filteredEpisodes.map((ep) => (
              <button key={ep.id || ep.number} type="button" className={styles.epBtn} onClick={() => play(ep.number)} title={ep.title}>
                <strong>{ep.number}</strong>
                <span>{ep.title}</span>
                {ep.is_filler ? <em>filler</em> : null}
              </button>
            ))}
          </div>
        )}
      </section>

      {groups.map(([label, items]) => (
        <section key={label} className={styles.section}>
          <h2>{label}</h2>
          <div className={styles.grid}>
            {items.map((an) => (
              <PosterCard
                key={`${label}-${an.slug}`}
                title={an.title}
                meta={[an.format, an.year ? String(an.year) : '', an.episode_count > 0 ? `${an.episode_count} ep.` : ''].filter(Boolean).join(' · ') || 'Anime'}
                subMeta={(an.genres || []).slice(0, 2).join(', ') || undefined}
                posterUrl={an.cover_url}
                statusBadge={an.status || undefined}
                badgeText={label}
                scoreText={an.score ? `★ ${an.score}` : undefined}
                onOpen={() => navigate(`/anime/${encodeURIComponent(an.slug)}`)}
              />
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
