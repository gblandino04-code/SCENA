import { Bell, BellRing, Bookmark } from 'lucide-react';
import styles from './PosterCard.module.css';

interface IPosterCardProps {
  title: string;
  meta?: string;
  subMeta?: string;
  posterUrl?: string;
  badgeText?: string;
  statusBadge?: string;
  scoreText?: string;
  isUpcoming?: boolean;
  isBookmarked?: boolean;
  isTracking?: boolean;
  trackTitle?: string;
  onOpen: () => void;
  onToggleBookmark?: () => void;
  onToggleTrack?: () => void;
}

export function PosterCard({
  title,
  meta,
  subMeta,
  posterUrl,
  badgeText,
  statusBadge,
  scoreText,
  isUpcoming = false,
  isBookmarked = false,
  isTracking = false,
  trackTitle,
  onOpen,
  onToggleBookmark,
  onToggleTrack,
}: IPosterCardProps) {
  const statusLow = (statusBadge || '').toLowerCase();
  const statusClass =
    statusLow.includes('complet')
      ? styles.statusCompleted
      : statusLow.includes('corso')
        ? styles.statusOngoing
        : statusLow.includes('arrivo')
          ? styles.statusUpcoming
          : '';

  return (
    <article className={styles.card}>
      <button type="button" className={styles.posterBtn} onClick={onOpen} aria-label={`Apri ${title}`}>
        {posterUrl ? (
          <img className={styles.posterImg} src={posterUrl} alt={title} loading="lazy" decoding="async" />
        ) : (
          <div className={styles.posterFallback}>{title}</div>
        )}
        {statusBadge ? (
          <span className={`${styles.statusBadge} ${statusClass}`}>{statusBadge}</span>
        ) : null}
        {badgeText ? (
          <span className={`${styles.badge} ${isUpcoming ? styles.badgeUpcoming : ''}`}>{badgeText}</span>
        ) : null}
        {scoreText ? <span className={styles.scoreBadge}>{scoreText}</span> : null}
      </button>

      <div className={styles.footer}>
        <div className={styles.textCol}>
          <button type="button" className={styles.titleBtn} onClick={onOpen} title={title}>
            {title}
          </button>
          {meta ? <p className={styles.meta}>{meta}</p> : null}
          {subMeta ? <p className={styles.subMeta} title={subMeta}>{subMeta}</p> : null}
        </div>

        {onToggleTrack || onToggleBookmark ? (
          <div className={styles.footerActions}>
            {onToggleTrack ? (
              <button
                type="button"
                className={`${styles.bookmarkBtn} ${isTracking ? styles.trackBtnActive : ''}`}
                onClick={onToggleTrack}
                aria-label={isTracking ? 'Disattiva tracking nuove uscite' : trackTitle || 'Segui nuovi episodi in Bookmark'}
                title={isTracking ? 'Tracking attivo: nuove uscite in Bookmark' : trackTitle || 'Segui nuovi episodi in Bookmark'}
              >
                {isTracking ? <BellRing size={14} /> : <Bell size={14} />}
              </button>
            ) : null}
            {onToggleBookmark ? (
              <button
                type="button"
                className={`${styles.bookmarkBtn} ${isBookmarked ? styles.bookmarkBtnSaved : ''}`}
                onClick={onToggleBookmark}
                aria-label={isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}
                title={isBookmarked ? 'Salvato nei Bookmark' : 'Salva nei Bookmark'}
              >
                <Bookmark size={14} fill={isBookmarked ? 'currentColor' : 'none'} />
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </article>
  );
}
