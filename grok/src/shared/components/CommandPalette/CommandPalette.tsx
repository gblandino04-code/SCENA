import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Bookmark,
  Film,
  Home,
  PlaySquare,
  Search,
  Settings,
  Sparkles,
  Trophy,
  Tv,
  Users,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useAppShellStore } from '@/shared/store/appShell.store';
import styles from './CommandPalette.module.css';

interface ICommandPaletteProps {
  open: boolean;
  onClose: () => void;
}

interface IPaletteAction {
  id: string;
  label: string;
  hint: string;
  icon: typeof Home;
  run: () => void;
}

export function CommandPalette({ open, onClose }: ICommandPaletteProps) {
  const navigate = useNavigate();
  const commitSearch = useAppShellStore((s) => s.commitSearch);
  const [query, setQuery] = useState('');
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIdx(0);
      window.setTimeout(() => inputRef.current?.focus(), 10);
    }
  }, [open]);

  const actions = useMemo<IPaletteAction[]>(() => {
    const q = query.trim();
    const baseNav: IPaletteAction[] = [
      { id: 'nav-home', label: 'Vai a Home', hint: 'Sorgenti', icon: Home, run: () => navigate('/') },
      { id: 'nav-twitch', label: 'Vai a Twitch', hint: 'Seguiti · Preferiti · Categorie', icon: Tv, run: () => navigate('/twitch') },
      { id: 'nav-yt', label: 'Vai a YouTube', hint: 'FreeTube', icon: PlaySquare, run: () => navigate('/youtube') },
      { id: 'nav-sport', label: 'Vai a Sport (VAZN)', hint: 'Live & Calendario', icon: Trophy, run: () => navigate('/sport') },
      { id: 'nav-anime', label: 'Vai a Anime', hint: 'AnimeUnion', icon: Sparkles, run: () => navigate('/anime') },
      { id: 'nav-movies', label: 'Vai a Film & Serie TV', hint: 'StreamingCommunity', icon: Film, run: () => navigate('/movies-tv') },
      { id: 'nav-bookmarks', label: 'Vai a Bookmark', hint: 'Preferiti & Uscite', icon: Bookmark, run: () => navigate('/bookmarks') },
      { id: 'nav-wp', label: 'Vai a WatchParty', hint: 'Stanza sincronizzata', icon: Users, run: () => navigate('/watch-party') },
      { id: 'nav-settings', label: 'Vai a Impostazioni', hint: 'Tema & Domini', icon: Settings, run: () => navigate('/settings') },
    ];

    if (!q) return baseNav;

    const searchActions: IPaletteAction[] = [
      {
        id: 'search-twitch',
        label: `Cerca «${q}» su Twitch`,
        hint: 'Canali & Live',
        icon: Tv,
        run: () => {
          navigate('/twitch');
          window.setTimeout(() => commitSearch(q), 0);
        },
      },
      {
        id: 'search-yt',
        label: `Cerca «${q}» su YouTube`,
        hint: 'Video',
        icon: PlaySquare,
        run: () => {
          navigate('/youtube');
          window.setTimeout(() => commitSearch(q), 0);
        },
      },
      {
        id: 'search-sport',
        label: `Filtra «${q}» in Sport (VAZN)`,
        hint: 'Squadre & Leghe',
        icon: Trophy,
        run: () => {
          navigate('/sport');
          window.setTimeout(() => commitSearch(q), 0);
        },
      },
      {
        id: 'search-anime',
        label: `Cerca «${q}» su AnimeUnion`,
        hint: 'Anime',
        icon: Sparkles,
        run: () => {
          navigate('/anime');
          window.setTimeout(() => commitSearch(q), 0);
        },
      },
      {
        id: 'search-movies',
        label: `Cerca «${q}» in Film & Serie TV`,
        hint: 'Catalogo',
        icon: Film,
        run: () => {
          navigate('/movies-tv');
          window.setTimeout(() => commitSearch(q), 0);
        },
      },
    ];

    const low = q.toLowerCase();
    const matchedNav = baseNav.filter(
      (a) => a.label.toLowerCase().includes(low) || a.hint.toLowerCase().includes(low)
    );
    return [...searchActions, ...matchedNav];
  }, [query, navigate, commitSearch]);

  useEffect(() => {
    setActiveIdx(0);
  }, [actions.length]);

  if (!open) return null;

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      onClose();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIdx((prev) => (actions.length > 0 ? (prev + 1) % actions.length : 0));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIdx((prev) => (actions.length > 0 ? (prev - 1 + actions.length) % actions.length : 0));
    } else if (e.key === 'Enter' && actions[activeIdx]) {
      e.preventDefault();
      actions[activeIdx].run();
      onClose();
    }
  };

  return (
    <div className={styles.backdrop} onClick={onClose} role="presentation">
      <div
        className={styles.dialog}
        role="dialog"
        aria-modal="true"
        aria-label="Ricerca rapida SCENA"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={handleKeyDown}
      >
        <div className={styles.inputRow}>
          <Search size={16} className={styles.itemIcon} />
          <input
            ref={inputRef}
            type="text"
            className={styles.input}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Salta a una sezione o cerca ovunque in SCENA…"
          />
          <span className={styles.escTag}>ESC</span>
        </div>

        <div className={styles.list}>
          {actions.map((act, idx) => {
            const Icon = act.icon;
            return (
              <button
                key={act.id}
                type="button"
                className={`${styles.item} ${idx === activeIdx ? styles.itemActive : ''}`}
                onMouseEnter={() => setActiveIdx(idx)}
                onClick={() => {
                  act.run();
                  onClose();
                }}
              >
                <span className={styles.itemLeft}>
                  <Icon size={16} className={styles.itemIcon} />
                  <span className={styles.itemLabel}>{act.label}</span>
                </span>
                <span className={styles.itemHint}>{act.hint}</span>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
