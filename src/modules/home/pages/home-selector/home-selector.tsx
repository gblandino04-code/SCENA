import { ArrowRight, Bookmark, Store, Users } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useBookmarks } from '@/modules/bookmarks';
import { resolveModuleIcon, resolveModuleRoute, useStoreOverview } from '@/modules/store';
import { useWatchPartyState } from '@/modules/watch-party';
import styles from './home-selector.module.css';

export function HomePage() {
  const navigate = useNavigate();
  const { data: bookmarksData } = useBookmarks();
  const { data: wpState } = useWatchPartyState();
  const { data: storeOverview } = useStoreOverview();

  const savedCount = bookmarksData?.items?.length || 0;
  const newCount = bookmarksData?.new_releases_count || 0;
  const installedApps = storeOverview?.installed || [];
  const storeBadge = storeOverview?.badge_count || 0;

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <img className={styles.wordmark} src="./scritta_SCENA.webp" alt="SCENA" />
        <p className={styles.subtitle}>
          Launcher media modulare: installa solo le app che vuoi dallo Store, salva i tuoi Bookmark e guarda insieme con WatchParty.
        </p>
      </header>

      {installedApps.length === 0 ? (
        <section className={styles.emptyHero} aria-label="Nessuna app installata">
          <div className={styles.emptyIconRow} aria-hidden="true">
            <img src="./app-icons/youtube.png" alt="" className={styles.previewLogo} />
            <img src="./app-icons/twitch.png" alt="" className={styles.previewLogo} />
            <img src="./app-icons/movies_tv.png" alt="" className={styles.previewLogo} />
            <img src="./app-icons/anime.png" alt="" className={styles.previewLogo} />
            <img src="./app-icons/sport.png" alt="" className={styles.previewLogo} />
          </div>
          <h2 className={styles.emptyTitle}>Nessuna applicazione installata</h2>
          <p className={styles.emptyDesc}>
            SCENA parte leggera senza app preinstallate. Apri lo <strong>Store</strong> per scaricare YouTube, Twitch, Film &amp; Serie TV, Anime, Sport o qualsiasi nuova app dal catalogo.
          </p>
          <button
            type="button"
            className="sc-btn-primary"
            style={{ height: 42, padding: '0 22px', fontSize: 15 }}
            onClick={() => navigate('/store')}
          >
            <Store size={17} />
            Vai allo Store
            <ArrowRight size={16} />
          </button>
        </section>
      ) : (
        <section className={styles.grid} aria-label="Applicazioni installate">
          {installedApps.map((app) => (
            <button
              key={app.id}
              type="button"
              className={styles.sourceCard}
              onClick={() => navigate(resolveModuleRoute(app))}
            >
              <div className={styles.cardTop}>
                <span className={styles.logoTile} aria-hidden="true">
                  <img className={styles.logoImg} src={resolveModuleIcon(app.id, true)} alt={app.name} />
                </span>
                <span className={styles.engineTag}>v{app.version}</span>
              </div>
              <span className={styles.cardTitle}>{app.name}</span>
              <span className={styles.cardDesc}>{app.description || 'Apri modulo'}</span>
            </button>
          ))}
        </section>
      )}

      <section className={styles.quickRow} aria-label="Strumenti rapidi">
        <button type="button" className={styles.quickCard} onClick={() => navigate('/store')}>
          <Store size={18} className={styles.quickIcon} />
          <div className={styles.quickText}>
            <strong>Store &amp; Le mie app</strong>
            <span>
              {installedApps.length} installate{storeBadge > 0 ? ` · ${storeBadge} novità/aggiornamenti` : ''}
            </span>
          </div>
        </button>

        <button type="button" className={styles.quickCard} onClick={() => navigate('/bookmarks')}>
          <Bookmark size={18} className={styles.quickIcon} />
          <div className={styles.quickText}>
            <strong>Bookmark &amp; Uscite</strong>
            <span>
              {savedCount} salvati{newCount > 0 ? ` · ${newCount} nuove uscite` : ''}
            </span>
          </div>
        </button>

        <button type="button" className={styles.quickCard} onClick={() => navigate('/watch-party')}>
          <Users size={18} className={styles.quickIcon} />
          <div className={styles.quickText}>
            <strong>WatchParty</strong>
            <span>
              {wpState?.connected
                ? `Stanza ${wpState.room_code} · ${wpState.peers.length} connessi`
                : 'Crea o unisciti a una stanza sincronizzata'}
            </span>
          </div>
        </button>
      </section>
    </div>
  );
}
