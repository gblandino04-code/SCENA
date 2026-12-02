import { Bookmark, Film, PlaySquare, Sparkles, Trophy, Tv, Users } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useBookmarks } from '@/modules/bookmarks';
import { useWatchPartyState } from '@/modules/watch-party';
import styles from './home-selector.module.css';

const SOURCES = [
  {
    to: '/youtube',
    title: 'YouTube',
    engine: 'FreeTube',
    description: 'Video, live e ricerca senza tracciamento tramite InnerTube locale.',
    icon: PlaySquare,
  },
  {
    to: '/twitch',
    title: 'Twitch',
    engine: 'Twixy',
    description: 'Seguiti, Preferiti, Categorie per spettatori, ricerca live e stream HLS senza interruzioni.',
    icon: Tv,
  },
  {
    to: '/sport',
    title: 'Sport',
    engine: 'VAZN',
    description: 'Partite live e calendario multi-sport con stemmi squadre, punteggi e feed multipli.',
    icon: Trophy,
  },
  {
    to: '/anime',
    title: 'Anime',
    engine: 'AnimeUnion',
    description: 'Ultimi episodi, catalogo SUB ITA e DUB ITA con riproduzione diretta.',
    icon: Sparkles,
  },
  {
    to: '/movies-tv',
    title: 'Film & Serie TV',
    engine: 'StreamingCommunity',
    description: 'Catalogo film, serie TV e prossime uscite con risoluzione automatica dominio.',
    icon: Film,
  },
] as const;

export function HomePage() {
  const navigate = useNavigate();
  const { data: bookmarksData } = useBookmarks();
  const { data: wpState } = useWatchPartyState();

  const savedCount = bookmarksData?.items?.length || 0;
  const newCount = bookmarksData?.new_releases_count || 0;

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <img className={styles.wordmark} src="./scritta_SCENA.webp" alt="SCENA" />
        <p className={styles.subtitle}>
          Client desktop unificato: player unico HTML5/HLS, Bookmark con notifiche uscite e WatchParty sincronizzato.
        </p>
      </header>

      <section className={styles.grid} aria-label="Sorgenti disponibili">
        {SOURCES.map((src) => {
          const Icon = src.icon;
          return (
            <button
              key={src.to}
              type="button"
              className={styles.sourceCard}
              onClick={() => navigate(src.to)}
            >
              <div className={styles.cardTop}>
                <span className={styles.iconBox} aria-hidden="true">
                  <Icon size={20} />
                </span>
                <span className={styles.engineTag}>{src.engine}</span>
              </div>
              <span className={styles.cardTitle}>{src.title}</span>
              <span className={styles.cardDesc}>{src.description}</span>
            </button>
          );
        })}
      </section>

      <section className={styles.quickRow} aria-label="Strumenti rapidi">
        <button type="button" className={styles.quickCard} onClick={() => navigate('/bookmarks')}>
          <Bookmark size={18} className={styles.quickIcon} />
          <div className={styles.quickText}>
            <strong>Bookmark & Uscite</strong>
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
