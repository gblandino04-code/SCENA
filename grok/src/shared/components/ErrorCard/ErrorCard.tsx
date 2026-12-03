import { AlertTriangle, SearchX, WifiOff } from 'lucide-react';
import styles from './ErrorCard.module.css';

export type ErrorCardVariant = 'domain_unreachable' | 'offline' | 'empty';

interface IErrorCardProps {
  variant: ErrorCardVariant;
  title: string;
  detail: string;
  urlHint?: string;
  primaryLabel?: string;
  onPrimary?: () => void;
  primaryLoading?: boolean;
  secondaryLabel?: string;
  onSecondary?: () => void;
  secondaryAsLink?: boolean;
}

export function ErrorCard({
  variant,
  title,
  detail,
  urlHint,
  primaryLabel,
  onPrimary,
  primaryLoading = false,
  secondaryLabel,
  onSecondary,
  secondaryAsLink = false,
}: IErrorCardProps) {
  const toneClass =
    variant === 'domain_unreachable'
      ? styles.warning
      : variant === 'offline'
        ? styles.destructive
        : styles.neutral;

  const Icon =
    variant === 'domain_unreachable' ? AlertTriangle : variant === 'offline' ? WifiOff : SearchX;

  return (
    <section className={`${styles.card} ${toneClass}`} role="alert">
      <Icon size={28} className={styles.icon} aria-hidden="true" />
      <h2 className={styles.title}>{title}</h2>
      <p className={styles.detail}>{detail}</p>
      {urlHint ? <div className={styles.urlHint}>{urlHint}</div> : null}

      {(primaryLabel || secondaryLabel) ? (
        <div className={styles.actions}>
          {primaryLabel && onPrimary ? (
            <button
              type="button"
              className="sc-btn-primary"
              onClick={onPrimary}
              disabled={primaryLoading}
            >
              {primaryLoading ? 'Operazione in corso…' : primaryLabel}
            </button>
          ) : null}

          {secondaryLabel && onSecondary ? (
            <button
              type="button"
              className={secondaryAsLink ? 'sc-btn-link' : 'sc-btn-secondary'}
              onClick={onSecondary}
            >
              {secondaryLabel}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
