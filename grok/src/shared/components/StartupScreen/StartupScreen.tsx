import { useAppShellStore } from '@/shared/store/appShell.store';
import styles from './StartupScreen.module.css';

interface IStartupScreenProps {
  message: string;
  progress: number;
  error: string | null;
  onRetry: () => void;
}

export function StartupScreen({ message, progress, error, onRetry }: IStartupScreenProps) {
  const theme = useAppShellStore((s) => s.theme);
  const wordmarkSrc = theme === 'light' ? './scritta_SCENA_black.png' : './scritta_SCENA.webp';
  return (
    <div className={styles.overlay} role="status" aria-live="polite">
      <div className={styles.brandRow}>
        <img className={styles.logo} src="./logo.png" alt="Logo SCENA" width={64} height={64} />
        <img className={styles.wordmark} src={wordmarkSrc} alt="SCENA" height={28} />
      </div>

      {!error ? (
        <>
          <progress className={styles.progress} value={Math.min(100, Math.max(5, progress))} max={100} />
          <p className={styles.status}>{message}</p>
        </>
      ) : (
        <div className={`ft-card ${styles.errorBox}`}>
          <h2>Impossibile avviare il backend locale</h2>
          <p className={styles.errorDetail}>{error}</p>
          <button type="button" className="sc-btn-primary" onClick={onRetry}>
            Riprova avvio
          </button>
        </div>
      )}
    </div>
  );
}
