import styles from './SkeletonGrid.module.css';

interface ISkeletonGridProps {
  variant: 'video' | 'poster' | 'match';
  count?: number;
}

export function SkeletonGrid({ variant, count = 12 }: ISkeletonGridProps) {
  const items = Array.from({ length: count }, (_, idx) => idx);

  if (variant === 'match') {
    return (
      <div className={styles.gridMatch} aria-busy="true" aria-label="Caricamento eventi">
        {items.map((i) => (
          <div key={i} className={styles.matchBox}>
            <div className={styles.lineShort} />
            <div className={styles.lineLong} />
            <div className={styles.lineShort} />
          </div>
        ))}
      </div>
    );
  }

  return (
    <div
      className={variant === 'poster' ? styles.grid2x3 : styles.grid16x9}
      aria-busy="true"
      aria-label="Caricamento contenuti"
    >
      {items.map((i) => (
        <div key={i} className={styles.card}>
          <div className={variant === 'poster' ? styles.thumb2x3 : styles.thumb16x9} />
          <div className={styles.lineLong} />
          <div className={styles.lineShort} />
        </div>
      ))}
    </div>
  );
}
