import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, CheckCheck, Trash2, Pin } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useStoreOverview } from '@/modules/store';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IBookmarkItem } from '@/shared/types/scena.types';
import localStyles from './MangaBookmarksSection.module.css';

type MangaOverview = Awaited<ReturnType<typeof scenaClient.getMangaOverview>>;
export type MangaSeriesEntry = NonNullable<MangaOverview['ongoing_series']>[number];

const MANGA_ITEM_PREFIX = 'manga:';
const MANGA_PINNED_KEY = 'scena_home_pinned_manga_v1';

function readPinnedMangaMap(): Record<string, boolean> {
  try {
    const raw = window.localStorage.getItem(MANGA_PINNED_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, boolean>) : {};
  } catch {
    return {};
  }
}

function isMangaSeriesPinned(seriesId: string): boolean {
  return Boolean(readPinnedMangaMap()[seriesId]);
}

function toggleMangaSeriesPin(seriesId: string): boolean {
  const map = readPinnedMangaMap();
  const next = !Boolean(map[seriesId]);
  if (next) map[seriesId] = true;
  else delete map[seriesId];
  try {
    window.localStorage.setItem(MANGA_PINNED_KEY, JSON.stringify(map));
  } catch {
    // ignora errori storage
  }
  return next;
}

/** Overview Manga condivisa con la pagina Manga e la Home (stessa chiave di cache). */
export function useMangaOverviewForBookmarks() {
  const { data: storeOverview } = useStoreOverview();
  const installed = Boolean(storeOverview?.installed?.some((m) => m.id === 'manga' || m.ui_page === 'manga'));
  const query = useQuery({
    queryKey: ['manga', 'overview'],
    queryFn: () => scenaClient.getMangaOverview(),
    enabled: installed,
    staleTime: 30_000,
  });
  return { installed, data: installed ? query.data : undefined, isLoading: installed && query.isLoading };
}

function isoToSec(raw: unknown): number {
  const ms = Date.parse(String(raw || ''));
  return Number.isFinite(ms) && ms > 0 ? Math.floor(ms / 1000) : 0;
}

/** Legge un campo che il backend invia ma che potrebbe non essere dichiarato nel tipo TS. */
function field(obj: unknown, key: string): unknown {
  return obj && typeof obj === 'object' ? (obj as Record<string, unknown>)[key] : undefined;
}

function allSeries(data: MangaOverview | undefined): MangaSeriesEntry[] {
  if (!data) return [];
  return [...(data.ongoing_series || []), ...(data.completed_series || [])];
}

/**
 * Trasforma le serie Manga seguite in voci della lista Bookmark, così vengono ordinate
 * con le stesse regole degli altri contenuti (pinnati → notifiche/novità → ultima attività).
 * Le serie concluse hanno series_status «completed»: compaiono nella scheda «Manga» ma non in «In corso».
 */
export function buildMangaBookmarkItems(data: MangaOverview | undefined): IBookmarkItem[] {
  return allSeries(data).map((entry) => {
    const rel = entry.release_info;
    const pubStatus = String(entry.library?.publication_status || entry.series?.publication_status || 'ongoing');
    const hasNew = Boolean(rel?.has_new_chapters);
    const notify = hasNew && field(entry.library, 'notify_enabled') !== false && pubStatus !== 'completed';
    const lastActivity = Math.max(
      isoToSec(field(entry.last_read, 'updated_at')),
      isoToSec(field(entry.progress, 'updated_at')),
      isoToSec(field(entry.library, 'updated_at')),
    );
    const created = isoToSec(field(entry.library, 'created_at')) || lastActivity;
    return {
      id: `${MANGA_ITEM_PREFIX}${entry.series.id}`,
      source: 'manga',
      media_id: entry.series.id,
      slug: '',
      title: entry.series.title,
      category: 'saved',
      aspect: '2:3',
      cover_url: entry.series.cover_url || '',
      progress_label: '',
      progress_sec: 0,
      duration_sec: 0,
      known_episodes: 0,
      known_seasons: 0,
      watched_state: 'in_progress',
      is_upcoming: false,
      series_status: pubStatus === 'completed' ? 'completed' : 'ongoing',
      is_ongoing: pubStatus !== 'completed',
      has_new_release: hasNew,
      notify_new_release: notify,
      release_badge: '',
      pinned: isMangaSeriesPinned(entry.series.id),
      extra: { mangaSeriesId: entry.series.id },
      created_at: created,
      updated_at: lastActivity || created,
    } as IBookmarkItem;
  });
}

/** Se la voce della lista è un manga, restituisce la serie corrispondente. */
export function getMangaEntryFromItem(item: IBookmarkItem, data: MangaOverview | undefined): MangaSeriesEntry | null {
  if (item.source !== 'manga' || !item.id.startsWith(MANGA_ITEM_PREFIX)) return null;
  const sid = item.id.slice(MANGA_ITEM_PREFIX.length);
  return allSeries(data).find((e) => e.series.id === sid) || null;
}

function resolveContinue(entry: MangaSeriesEntry) {
  const rel = entry.release_info;
  const lastReadNum = entry.last_read?.chapter_num ?? -1;
  const progressNum = entry.progress?.chapter_num ?? -1;
  const readCap =
    (progressNum > lastReadNum ? entry.progress?.chapter_text : entry.last_read?.chapter_text) ||
    entry.last_read?.chapter_text ||
    entry.progress?.chapter_text ||
    '';
  // Stesso criterio della pagina Manga: si riapre sempre il sito che stai leggendo
  const readingSiteUrl =
    (progressNum > lastReadNum ? entry.progress?.url : entry.last_read?.url) ||
    entry.last_read?.url ||
    entry.progress?.url ||
    entry.site_series?.[0]?.url ||
    '';
  const isGlobalScope = rel?.source_scope === 'global';
  const nextUrl = rel?.next_unread_chapter_url || '';
  const useNext = !isGlobalScope && Boolean(rel?.has_new_chapters) && /mangaunion\./i.test(nextUrl);
  const continueUrl = useNext ? nextUrl : readingSiteUrl;
  const continueCap = useNext ? rel?.next_unread_chapter_text || readCap : readCap;
  return { readCap, continueUrl, continueCap };
}

interface IMangaBookmarkRowProps {
  entry: MangaSeriesEntry;
  /** Classi della lista Bookmark, così la card ha lo stesso aspetto delle altre righe. */
  classes: Record<string, string>;
}

/** Riga Manga nella lista Bookmark: solo Continua, Segna letto (se ci sono novità) e Smetti di seguire. */
export function MangaBookmarkRow({ entry, classes }: IMangaBookmarkRowProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [pinned, setPinned] = useState(() => isMangaSeriesPinned(entry.series.id));

  const handleTogglePin = () => {
    const next = toggleMangaSeriesPin(entry.series.id);
    setPinned(next);
    queryClient.setQueryData(['manga', 'overview'], (old: MangaOverview | undefined) =>
      old ? { ...old } : old
    );
  };
  const [confirmUnfollow, setConfirmUnfollow] = useState(false);

  const rel = entry.release_info;
  const { readCap, continueUrl, continueCap } = resolveContinue(entry);
  const unread = rel?.has_new_chapters ? Math.max(1, rel.unread_count || 0) : 0;
  const isCompleted =
    String(entry.library?.publication_status || entry.series?.publication_status || '') === 'completed';

  const openReader = () =>
    navigate(continueUrl ? `/manga?open=${encodeURIComponent(continueUrl)}` : '/manga');

  const markRead = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const res = await scenaClient.markMangaSeriesRead(entry.series.id);
      queryClient.setQueryData(['manga', 'overview'], res.overview);
    } catch {
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
    } finally {
      setBusy(false);
    }
  };

  const unfollow = async () => {
    if (!confirmUnfollow) {
      setConfirmUnfollow(true);
      window.setTimeout(() => setConfirmUnfollow(false), 4000);
      return;
    }
    if (busy) return;
    setBusy(true);
    try {
      await scenaClient.trackMangaSeries({ series_id: entry.series.id, tracked: false });
    } finally {
      setBusy(false);
      setConfirmUnfollow(false);
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
    }
  };

  const metaParts = [
    'Manga',
    readCap ? `Letto: cap. ${readCap}` : 'Non ancora iniziato',
    rel?.latest_chapter_text ? `ultimo cap. ${rel.latest_chapter_text}` : '',
  ].filter(Boolean);

  return (
    <article className={classes.row}>
      <div className={classes.mediaCluster}>
        {entry.series.cover_url ? (
          <img className={classes.cover2x3} src={entry.series.cover_url} alt={entry.series.title} loading="lazy" />
        ) : (
          <div className={`${classes.cover2x3} ${classes.coverFallback}`}>Manga</div>
        )}
      </div>

      <div className={classes.info}>
        <div className={classes.titleRow} title={entry.series.title}>
          <span className={classes.title}>{entry.series.title}</span>
          {unread > 0 ? (
            <span className={localStyles.newBadge}>
              +{unread} {unread === 1 ? 'nuovo' : 'nuovi'}
            </span>
          ) : null}
        </div>
        <div className={classes.meta}>
          <span>{metaParts.join(' · ')}</span>
          <span className={isCompleted ? classes.metaStatusMuted : classes.metaStatusLive}>
            {isCompleted ? 'Conclusa' : 'In corso'}
          </span>
        </div>

        <div className={localStyles.actions}>
          <button
          type="button"
          className={`${localStyles.mangaPinBtn} ${pinned ? localStyles.mangaPinBtnActive : ''}`}
          onClick={handleTogglePin}
          aria-pressed={pinned}
          aria-label={pinned ? 'Rimuovi dai pinnati' : 'Fissa in alto'}
          title={pinned ? 'Rimuovi dai pinnati' : 'Fissa in alto'}
        >
          <Pin size={15} fill={pinned ? 'currentColor' : 'none'} />
        </button>
        <button type="button" className="sc-btn-primary" onClick={openReader}>
            <BookOpen size={14} />
            <span>{continueCap ? `Continua cap. ${continueCap}` : 'Inizia a leggere'}</span>
          </button>
          {unread > 0 ? (
            <button
              type="button"
              className="sc-btn-secondary"
              onClick={() => void markRead()}
              disabled={busy}
              title="Segna tutti i capitoli usciti come letti"
            >
              <CheckCheck size={14} />
              <span>Segna letto</span>
            </button>
          ) : null}
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => void unfollow()}
            disabled={busy}
            title="Smetti di seguire questa serie"
            aria-label={`Smetti di seguire ${entry.series.title}`}
          >
            <Trash2 size={14} />
            {confirmUnfollow ? <span>Conferma</span> : null}
          </button>
        </div>
      </div>
    </article>
  );
}
