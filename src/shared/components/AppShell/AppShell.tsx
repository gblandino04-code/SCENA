import { type FormEvent, type ReactNode, useEffect, useState } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  Home,
  Menu,
  Search,
  Settings,
  Store,
  Users,
  X,
} from 'lucide-react';
import { resolveModuleIcon, resolveModuleRoute } from '@/modules/store';
import { CommandPalette } from '@/shared/components/CommandPalette';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { IStoreOverview, IWatchPartyState, ScenaTheme } from '@/shared/types/scena.types';
import {
  getSearchPlaceholderByPath,
  getSectionLabelByPath,
  getSectionPathByLocation,
} from '@/shared/utils/format';
import styles from './AppShell.module.css';

interface IAppShellProps {
  children: ReactNode;
  newReleasesCount: number;
  watchPartyState?: IWatchPartyState;
  storeOverview?: IStoreOverview;
  onThemeChange: (theme: ScenaTheme) => void;
}

const UTILITY_NAV = [
  { to: '/store', label: 'Store', icon: Store },
  { to: '/bookmarks', label: 'Bookmark', icon: Bookmark },
  { to: '/watch-party', label: 'WatchParty', icon: Users },
  { to: '/settings', label: 'Impostazioni', icon: Settings },
] as const;

const THEME_OPTIONS: Array<{ value: ScenaTheme; label: string }> = [
  { value: 'light', label: 'Chiaro' },
  { value: 'dark', label: 'Scuro' },
  { value: 'black', label: 'Nero' },
];

export function AppShell({
  children,
  newReleasesCount,
  watchPartyState,
  storeOverview,
  onThemeChange,
}: IAppShellProps) {
  const installedApps = storeOverview?.installed || [];
  const storeBadgeCount = storeOverview?.badge_count || 0;
  const location = useLocation();
  const navigate = useNavigate();
  const [paletteOpen, setPaletteOpen] = useState(false);

  const theme = useAppShellStore((s) => s.theme);
  const sidebarExpanded = useAppShellStore((s) => s.sidebarExpanded);
  const searchInput = useAppShellStore((s) => s.searchInput);
  const toggleSidebar = useAppShellStore((s) => s.toggleSidebar);
  const setSearchInput = useAppShellStore((s) => s.setSearchInput);
  const commitSearch = useAppShellStore((s) => s.commitSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const activeSectionPath = getSectionPathByLocation(location.pathname, location.search);
  const sectionLabel = getSectionLabelByPath(location.pathname, location.search);
  const searchPlaceholder = getSearchPlaceholderByPath(location.pathname, location.search);
  const isViewingContent =
    location.pathname.startsWith('/player') ||
    (location.pathname.startsWith('/anime/') && location.pathname.length > 7) ||
    (location.pathname.startsWith('/movies-tv/') && location.pathname.length > 11);

  const handleSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = searchInput.trim();
    commitSearch(trimmed);
    if (!trimmed) return;
    if (isViewingContent) {
      const targetSection = activeSectionPath !== '/' ? activeSectionPath : '/youtube';
      navigate(targetSection, { state: { preserveSearch: true } });
    } else if (
      location.pathname === '/' ||
      location.pathname.startsWith('/watch-party') ||
      location.pathname.startsWith('/settings')
    ) {
      navigate('/youtube', { state: { preserveSearch: true } });
    }
  };

  const wpConnected = Boolean(watchPartyState?.connected);
  const wpReconnecting = watchPartyState?.status === 'reconnecting' || watchPartyState?.status === 'connecting';
  const wpLabel = wpConnected
    ? `${watchPartyState?.is_leader ? 'Leader' : 'Peer'} · ${watchPartyState?.peers?.length || 1}`
    : wpReconnecting
      ? 'Riconnessione…'
      : 'WatchParty';

  return (
    <div className={styles.shell}>
      <header className={styles.topBar}>
        <div className={styles.topLeft}>
          <button
            type="button"
            className={styles.hamburgerBtn}
            onClick={toggleSidebar}
            aria-label={sidebarExpanded ? 'Comprimi barra laterale' : 'Espandi barra laterale'}
            aria-expanded={sidebarExpanded}
          >
            <Menu size={20} />
          </button>

          <button
            type="button"
            className={styles.navArrowBtn}
            onClick={() => navigate(-1)}
            aria-label="Indietro"
            title="Indietro nella sezione"
          >
            <ArrowLeft size={18} />
          </button>

          <button
            type="button"
            className={styles.navArrowBtn}
            onClick={() => navigate(1)}
            aria-label="Avanti"
            title="Avanti nella sezione"
          >
            <ArrowRight size={18} />
          </button>

          {isViewingContent && activeSectionPath !== '/' ? (
            <button
              type="button"
              className={styles.sectionHomeBtn}
              onClick={() => navigate(activeSectionPath)}
              title={`Torna alla Home di ${sectionLabel}`}
            >
              <Home size={14} />
              <span>Home</span>
            </button>
          ) : null}

          <button
            type="button"
            className={styles.brandTrigger}
            onClick={() => navigate(isViewingContent && activeSectionPath !== '/' ? activeSectionPath : '/')}
            title={isViewingContent && activeSectionPath !== '/' ? `Home ${sectionLabel}` : 'Torna alla Home SCENA'}
          >
            <img className={styles.brandLogo} src="./logo.png" alt="SCENA" width={24} height={24} />
            <span className={styles.sectionLabel}>{sectionLabel}</span>
          </button>
        </div>

        <form className={styles.searchForm} onSubmit={handleSearchSubmit} role="search">
          <input
            type="search"
            className={styles.searchInput}
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder={searchPlaceholder}
            aria-label={searchPlaceholder}
          />
          {searchInput ? (
            <button
              type="button"
              className={styles.searchIconBtn}
              onClick={clearSearch}
              aria-label="Pulisci ricerca"
            >
              <X size={16} />
            </button>
          ) : (
            <button
              type="button"
              className={styles.shortcutBadge}
              onClick={() => setPaletteOpen(true)}
              title="Ricerca rapida globale (Ctrl+K)"
            >
              Ctrl+K
            </button>
          )}
          <button type="submit" className={styles.searchIconBtn} aria-label="Cerca">
            <Search size={16} />
          </button>
        </form>

        <div className={styles.topRight}>
          <button
            type="button"
            className={`${styles.wpPill} ${wpConnected ? styles.wpPillConnected : ''}`}
            onClick={() => navigate('/watch-party')}
            title="Stato WatchParty"
          >
            <span
              className={`${styles.wpDot} ${
                wpConnected ? styles.wpDotConnected : wpReconnecting ? styles.wpDotReconnecting : ''
              }`}
              aria-hidden="true"
            />
            <span className="tabular-nums">{wpLabel}</span>
          </button>

          <button
            type="button"
            className={styles.iconActionBtn}
            onClick={() => navigate('/bookmarks')}
            aria-label={`Bookmark${newReleasesCount > 0 ? ` (${newReleasesCount} nuove uscite)` : ''}`}
            title="Bookmark e notifiche uscite"
          >
            <Bookmark size={18} />
            {newReleasesCount > 0 ? <span className={styles.bookmarkBadge}>{newReleasesCount}</span> : null}
          </button>

          <div className={styles.themeGroup} role="radiogroup" aria-label="Selezione tema">
            {THEME_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                role="radio"
                aria-checked={theme === opt.value}
                className={`${styles.themeBtn} ${theme === opt.value ? styles.themeBtnActive : ''}`}
                onClick={() => onThemeChange(opt.value)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      </header>

      <div className={styles.bodyRow}>
        <nav
          className={`${styles.sideNav} ${sidebarExpanded ? styles.sideNavExpanded : styles.sideNavCompact}`}
          aria-label="Navigazione principale"
        >
          <div className={styles.navTopGroup}>
            <ul className={styles.navList}>
              <li>
                <NavLink
                  to="/"
                  end
                  className={({ isActive }) =>
                    `${styles.navItem} ${sidebarExpanded ? styles.navItemExpanded : styles.navItemCompact} ${
                      isActive ? styles.navItemActive : ''
                    }`
                  }
                  title="Home"
                >
                  <Home size={20} aria-hidden="true" />
                  <span className={sidebarExpanded ? styles.navLabelExpanded : styles.navLabelCompact}>Home</span>
                </NavLink>
              </li>

              {installedApps.map((mod) => {
                const to = resolveModuleRoute(mod);
                const playerMatchesSection =
                  location.pathname.startsWith('/player') && to !== '/' && activeSectionPath === to;
                return (
                  <li key={mod.id}>
                    <NavLink
                      to={to}
                      className={({ isActive }) =>
                        `${styles.navItem} ${sidebarExpanded ? styles.navItemExpanded : styles.navItemCompact} ${
                          isActive || playerMatchesSection ? styles.navItemActive : ''
                        }`
                      }
                      title={mod.name}
                    >
                      <img
                        src={resolveModuleIcon(mod.id, true)}
                        alt=""
                        aria-hidden="true"
                        className={styles.navAppIcon}
                      />
                      <span className={sidebarExpanded ? styles.navLabelExpanded : styles.navLabelCompact}>
                        {mod.name}
                      </span>
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>

          <div className={styles.navBottomGroup}>
            <hr className={styles.navDivider} />
            <ul className={styles.navList}>
              {UTILITY_NAV.map((item) => {
                const Icon = item.icon;
                const showBadge = item.to === '/store' && storeBadgeCount > 0;
                return (
                  <li key={item.to}>
                    <NavLink
                      to={item.to}
                      className={({ isActive }) =>
                        `${styles.navItem} ${sidebarExpanded ? styles.navItemExpanded : styles.navItemCompact} ${
                          isActive ? styles.navItemActive : ''
                        }`
                      }
                      title={item.label}
                    >
                      <Icon size={20} aria-hidden="true" />
                      <span className={sidebarExpanded ? styles.navLabelExpanded : styles.navLabelCompact}>
                        {item.label}
                      </span>
                      {showBadge ? <span className={styles.storeSideBadge}>{storeBadgeCount}</span> : null}
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>
        </nav>

        <main className={styles.contentArea}>
          <div className={styles.contentInner}>{children}</div>
        </main>
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}
