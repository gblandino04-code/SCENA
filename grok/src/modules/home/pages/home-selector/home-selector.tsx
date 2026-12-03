import { ArrowRight, Bookmark, Store, Users } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useBookmarks } from '@/modules/bookmarks';
import { resolveModuleIcon, resolveModuleRoute, useStoreOverview } from '@/modules/store';
import { useWatchPartyState } from '@/modules/watch-party';
import { useAppShellStore } from '@/shared/store/appShell.store';
import styles from './home-selector.module.css';

const SIMPLE_APP_DESCRIPTIONS: Record<string, string> = {
  youtube: 'Guarda video, canali e playlist.',
  twitch: 'Guarda live, streamer e VOD.',
  movies_tv: 'Guarda film e serie TV.',
  anime: 'Guarda serie ed episodi anime.',
  sport: 'Guarda partite ed eventi in diretta.',
};

function getHomeAppDescription(appId: string, fallback?: string): string {
  if (SIMPLE_APP_DESCRIPTIONS[appId]) return SIMPLE_APP_DESCRIPTIONS[appId];
  const clean = String(fallback || '').trim();
  if (!clean) return 'Apri applicazione.';
  return clean.length > 72 ? `${clean.slice(0, 69)}…` : clean;
}

export function HomePage() {
  const navigate = useNavigate();
  const theme = useAppShellStore((s) => s.theme);
  const { data: bookmarksData } = useBookmarks();
  const { data: wpState } = useWatchPartyState();
  const { data: storeOverview } = useStoreOverview();

  const savedCount = bookmarksData?.items?.length || 0;
  const newCount = bookmarksData?.new_releases_count || 0;
  const installedApps = storeOverview?.installed || [];
  const storeBadge = storeOverview?.badge_count || 0;
  const wordmarkSrc = theme === 'light' ? './scritta_SCENA_black.png' : './scritta_SCENA.webp';

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <img className={styles.wordmark} src={wordmarkSrc} alt="SCENA" />
        <p className={styles.subtitle}>
          Tutte le tue app video in un unico posto, con Bookmark e WatchParty.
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
            Apri lo <strong>Store</strong> per scaricare le app che preferisci e iniziare subito a guardare.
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
              </div>
              <span className={styles.cardTitle}>{app.name}</span>
              <span className={styles.cardDesc}>{getHomeAppDescription(app.id, app.description)}</span>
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
