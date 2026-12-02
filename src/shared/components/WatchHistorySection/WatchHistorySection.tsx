import { useMemo, useState } from 'react';
import { Bookmark, Clock, Settings, Trash2, X } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { useWatchHistory, useWatchHistoryMutations } from '@/shared/hooks/useWatchHistory';
import type { IWatchHistoryItem, ScenaSource } from '@/shared/types/scena.types';
import { formatDuration } from '@/shared/utils/format';
import styles from './WatchHistorySection.module.css';

interface IWatchHistorySectionProps {
  source: ScenaSource;
  title: string;
  aspect?: '16:9' | '2:3';
  emptyDetail?: string;
  savedVodIds?: Set<string>;
  onToggleSaveVod?: (item: IWatchHistoryItem) => void;
}

function formatWatchedAt(tsSec: number): string {
  if (!tsSec) return '';
  const d = new Date(tsSec * 1000);
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  const hhmm = d.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
  if (sameDay) return `Oggi, ${hhmm}`;
  const ddmm = d.toLocaleDateString('it-IT', { day: '2-digit', month: '2-digit' });
  return `${ddmm} · ${hhmm}`;
}

function getItemBadge(item: IWatchHistoryItem): { label: string; isLive?: boolean } {
  if (item.source === 'twitch') {
    if (item.vod_id || item.kind === 'vod') {
      return { label: item.duration_sec > 0 ? `VOD · ${formatDuration(item.duration_sec)}` : 'VOD' };
    }
    return { label: 'LIVE', isLive: true };
  }
  if (item.source === 'anime') {
    if (item.episode_number) {
      return { label: `Ep. ${item.episode_number}${item.lang ? ` · ${item.lang}` : ''}` };
    }
    return { label: 'Anime' };
  }
  if (item.source === 'movies_tv') {
    if (item.kind === 'episode' || item.media_type === 'tv' || item.episode_number) {
      const s = String(item.season_number || 1).padStart(2, '0');
      const e = String(item.episode_number || 1).padStart(2, '0');
      return { label: `S${s} E${e}` };
    }
    return { label: 'FILM' };
  }
  return { label: item.kind.toUpperCase() };
}

export function WatchHistorySection({
  source,
  title,
  aspect = '16:9',
  emptyDetail,
  savedVodIds,
  onToggleSaveVod,
}: IWatchHistorySectionProps) {
  const navigate = useNavigate();
  const { data, isLoading } = useWatchHistory(source);
  const { remove, clear } = useWatchHistoryMutations();
  const [kindFilter, setKindFilter] = useState<'all' | 'live' | 'vod' | 'movie' | 'episode'>('all');

  const items = data?.items || [];
  const historyEnabled = data?.history_enabled ? data.history_enabled[source] !== false : true;

  const filteredItems = useMemo(() => {
    if (kindFilter === 'all') return items;
    if (source === 'twitch') {
      return items.filter((it) =>
        kindFilter === 'vod' ? Boolean(it.vod_id || it.kind === 'vod') : !it.vod_id && it.kind !== 'vod'
      );
    }
    if (source === 'movies_tv') {
      return items.filter((it) => {
        const isTv = it.kind === 'episode' || it.media_type === 'tv' || Boolean(it.episode_number);
        return kindFilter === 'episode' ? isTv : !isTv;
      });
    }
    return items;
  }, [items, kindFilter, source]);

  const handleOpenItem = (item: IWatchHistoryItem) => {
    const isLive = item.source === 'twitch' && !item.vod_id && item.kind !== 'vod';
    navigate(
      buildPlayerUrl({
        source: item.source,
        mediaId: item.media_id,
        title: item.title,
        subtitle: item.subtitle || undefined,
        coverUrl: item.cover_url || undefined,
        slug: item.slug || undefined,
        mediaType: item.media_type || undefined,
        seasonNumber: item.season_number ?? undefined,
        episodeId: item.episode_id ?? undefined,
        episodeNumber: item.episode_number ?? undefined,
        lang: item.lang || undefined,
        vodId: item.vod_id || undefined,
        startPosSec: !isLive && item.progress_sec > 5 ? item.progress_sec : undefined,
      })
    );
  };

  return (
    <section className={styles.wrap} aria-label={title}>
      <div className={styles.header}>
        <div className={styles.headerLeft}>
          <h2 className={styles.title}>
            <Clock size={17} />
            {title}
          </h2>
          <span className={styles.countPill}>{filteredItems.length}</span>
        </div>

        <div className={styles.headerRight}>
          {source === 'twitch' ? (
            <div className={styles.filterGroup} role="group" aria-label="Filtra cronologia Twitch">
              {(
                [
                  ['all', 'Tutti'],
                  ['live', 'Live'],
                  ['vod', 'VOD'],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`${styles.filterBtn} ${kindFilter === id ? styles.filterBtnActive : ''}`}
                  onClick={() => setKindFilter(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          ) : source === 'movies_tv' ? (
            <div className={styles.filterGroup} role="group" aria-label="Filtra cronologia Film e Serie TV">
              {(
                [
                  ['all', 'Tutti'],
                  ['movie', 'Film'],
                  ['episode', 'Serie TV'],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`${styles.filterBtn} ${kindFilter === id ? styles.filterBtnActive : ''}`}
                  onClick={() => setKindFilter(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          ) : null}

          {items.length > 0 ? (
            <button
              type="button"
              className="sc-btn-secondary"
              disabled={clear.isPending}
              onClick={() => clear.mutate(source)}
            >
              <Trash2 size={14} />
              Svuota cronologia
            </button>
          ) : null}
        </div>
      </div>

      {!historyEnabled ? (
        <div className={styles.disabledBanner} role="status">
          <span>La registrazione della cronologia per questa app è disattivata nelle Impostazioni globali.</span>
          <button type="button" className="sc-btn-secondary" onClick={() => navigate('/settings')}>
            <Settings size={14} />
            Gestisci in Impostazioni
          </button>
        </div>
      ) : null}

      {isLoading ? (
        <p className={styles.cardSub}>Caricamento cronologia…</p>
      ) : filteredItems.length === 0 ? (
        <ErrorCard
          variant="empty"
          title="Cronologia vuota"
          detail={
            emptyDetail ||
            'I contenuti che guarderai appariranno qui automaticamente con il punto esatto in cui ti sei fermato.'
          }
        />
      ) : (
        <div className={aspect === '2:3' ? styles.gridPoster : styles.gridWide}>
          {filteredItems.map((item) => {
            const badge = getItemBadge(item);
            const pct =
              item.duration_sec > 0 && item.progress_sec > 0
                ? Math.min(100, Math.round((item.progress_sec / item.duration_sec) * 100))
                : 0;
            const isTwitchVod = item.source === 'twitch' && Boolean(item.vod_id);
            const isVodSaved = isTwitchVod && Boolean(savedVodIds?.has(`twitch:vod:${item.vod_id}`));

            return (
              <article key={item.id} className={styles.card}>
                <div className={styles.cardActionsOverlay}>
                  {isTwitchVod && onToggleSaveVod ? (
                    <button
                      type="button"
                      className={`${styles.iconBtn} ${isVodSaved ? styles.iconBtnSaved : ''}`}
                      title={isVodSaved ? 'Rimuovi dai VOD salvati' : 'Salva VOD'}
                      aria-label={isVodSaved ? 'Rimuovi dai VOD salvati' : 'Salva VOD'}
                      onClick={(e) => {
                        e.stopPropagation();
                        onToggleSaveVod(item);
                      }}
                    >
                      <Bookmark size={13} fill={isVodSaved ? 'currentColor' : 'none'} />
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className={styles.iconBtn}
                    title="Rimuovi dalla cronologia"
                    aria-label={`Rimuovi ${item.title} dalla cronologia`}
                    onClick={(e) => {
                      e.stopPropagation();
                      remove.mutate(item.id);
                    }}
                  >
                    <X size={13} />
                  </button>
                </div>

                <button
                  type="button"
                  className={`${styles.thumbBtn} ${aspect === '2:3' ? styles.aspectPoster : styles.aspectWide}`}
                  onClick={() => handleOpenItem(item)}
                >
                  {item.cover_url ? (
                    <img className={styles.thumbImg} src={item.cover_url} alt={item.title} loading="lazy" />
                  ) : (
                    <div className={styles.thumbFallback}>{item.title}</div>
                  )}
                  <span className={`${styles.badge} ${badge.isLive ? styles.badgeLive : ''}`}>
                    {badge.label}
                  </span>
                  {pct > 0 ? (
                    <div className={styles.progressTrack}>
                      <div className={styles.progressFill} style={{ width: `${pct}%` }} />
                    </div>
                  ) : null}
                </button>

                <div className={styles.body}>
                  <button
                    type="button"
                    className={styles.cardTitle}
                    onClick={() => handleOpenItem(item)}
                    title={item.title}
                  >
                    {item.title}
                  </button>
                  {item.subtitle ? (
                    <span className={styles.cardSub} title={item.subtitle}>
                      {item.subtitle}
                    </span>
                  ) : null}
                  <div className={styles.cardMeta}>
                    <span>{formatWatchedAt(item.watched_at)}</span>
                    {item.progress_sec > 5 ? (
                      <span>
                        {formatDuration(item.progress_sec)}
                        {item.duration_sec > 0 ? ` / ${formatDuration(item.duration_sec)}` : ''}
                      </span>
                    ) : null}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
