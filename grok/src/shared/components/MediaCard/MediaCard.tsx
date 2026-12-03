import { Bookmark } from 'lucide-react';
import styles from './MediaCard.module.css';

interface IMediaCardProps {
  title: string;
  subtitle?: string;
  meta?: string;
  thumbnailUrl?: string;
  badgeText?: string;
  isLive?: boolean;
  progressPercent?: number;
  isBookmarked?: boolean;
  onOpen: () => void;
  onToggleBookmark?: () => void;
}

export function MediaCard({
  title,
  subtitle,
  meta,
  thumbnailUrl,
  badgeText,
  isLive = false,
  progressPercent = 0,
  isBookmarked = false,
  onOpen,
  onToggleBookmark,
}: IMediaCardProps) {
  return (
    <article className={styles.card}>
      <button type="button" className={styles.thumbButton} onClick={onOpen} aria-label={`Riproduci ${title}`}>
        {thumbnailUrl ? (
          <img className={styles.thumbImg} src={thumbnailUrl} alt={title} loading="lazy" decoding="async" />
        ) : (
          <div className={styles.thumbFallback}>Anteprima non disponibile</div>
        )}

        {badgeText ? (
          <span className={`${styles.badge} ${isLive ? styles.badgeLive : ''}`}>{badgeText}</span>
        ) : null}

        {progressPercent > 0 ? (
          <progress className={styles.progress} value={Math.min(100, Math.max(0, progressPercent))} max={100} />
        ) : null}
      </button>

      <div className={styles.body}>
        <div className={styles.textCol}>
          <button type="button" className={styles.titleBtn} onClick={onOpen} title={title}>
            {title}
          </button>
          {subtitle ? <p className={styles.subtitle}>{subtitle}</p> : null}
          {meta ? <p className={styles.meta}>{meta}</p> : null}
        </div>

        {onToggleBookmark ? (
          <button
            type="button"
            className={`${styles.bookmarkBtn} ${isBookmarked ? styles.bookmarkBtnSaved : ''}`}
            onClick={onToggleBookmark}
            aria-label={isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}
            title={isBookmarked ? 'Salvato nei Bookmark' : 'Salva nei Bookmark'}
          >
            <Bookmark size={15} fill={isBookmarked ? 'currentColor' : 'none'} />
          </button>
        ) : null}
      </div>
    </article>
  );
}
