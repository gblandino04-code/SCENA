import { type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { NavLink, useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  CheckCircle2,
  ChevronRight,
  Download,
  Home,
  Menu,
  RefreshCw,
  Search,
  Settings,
  Store,
  Users,
  X,
} from 'lucide-react';
import { resolveModuleIcon, resolveModuleRoute } from '@/modules/store';
import { CommandPalette } from '@/shared/components/CommandPalette';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { ICoreUpdateStatus, IStoreOverview, IWatchPartyState, ScenaTheme } from '@/shared/types/scena.types';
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
  coreUpdate?: ICoreUpdateStatus | null;
  isWatchPartyActive?: boolean;
  updatingModuleId?: string;
  onCheckAllUpdates?: () => void | Promise<void>;
  onDownloadCoreUpdate?: () => void;
  onInstallCoreUpdate?: () => void;
  onInstallModuleUpdate?: (moduleId: string) => void;
  onThemeChange?: (theme: ScenaTheme) => void;
}

const UTILITY_NAV = [
  { to: '/store', label: 'Store', icon: Store },
  { to: '/bookmarks', label: 'Bookmark', icon: Bookmark },
  { to: '/watch-party', label: 'WatchParty', icon: Users },
  { to: '/settings', label: 'Impostazioni', icon: Settings },
] as const;

const SOURCE_LABELS: Record<string, string> = {
  youtube: 'YouTube',
  twitch: 'Twitch',
  sport: 'Sport',
  anime: 'Anime',
  movies_tv: 'Film & Serie TV',
};

function readHistoryIdx(): number {
  const st = window.history.state as { idx?: unknown } | null;
  return typeof st?.idx === 'number' && Number.isFinite(st.idx) ? st.idx : 0;
}

export function AppShell({
  children,
  newReleasesCount,
  watchPartyState,
  storeOverview,
  coreUpdate,
  isWatchPartyActive = false,
  updatingModuleId = '',
  onCheckAllUpdates,
  onDownloadCoreUpdate,
  onInstallCoreUpdate,
  onInstallModuleUpdate,
}: IAppShellProps) {
  const installedApps = storeOverview?.installed || [];
  const moduleUpdates = storeOverview?.updates || [];
  const storeBadgeCount = storeOverview?.badge_count || 0;
  const location = useLocation();
  const navigate = useNavigate();
  const navigationType = useNavigationType();

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [updatesOpen, setUpdatesOpen] = useState(false);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const updatesWrapRef = useRef<HTMLDivElement | null>(null);

  // Tracciamento reale della cronologia per abilitare/spegnere ← e →
  const [histIdx, setHistIdx] = useState<number>(() => readHistoryIdx());
  const [histMaxIdx, setHistMaxIdx] = useState<number>(() => readHistoryIdx());

  useEffect(() => {
    const cur = readHistoryIdx();
    setHistIdx(cur);
    if (navigationType === 'PUSH') {
      setHistMaxIdx(cur);
    } else {
      setHistMaxIdx((prev) => Math.max(prev, cur));
    }
  }, [location.key, location.pathname, location.search, navigationType]);

  const canGoBack = histIdx > 0;
  const canGoForward = histIdx < histMaxIdx;

  const hasCoreUpdate = Boolean(
    coreUpdate &&
    (coreUpdate.status === 'available' ||
      coreUpdate.status === 'downloading' ||
      coreUpdate.status === 'downloaded')
  );
  const totalPendingUpdates = (hasCoreUpdate ? 1 : 0) + moduleUpdates.length;

  useEffect(() => {
    if (!updatesOpen) return;
    const onDown = (e: MouseEvent) => {
      if (updatesWrapRef.current && !updatesWrapRef.current.contains(e.target as Node)) {
        setUpdatesOpen(false);
      }
    };
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setUpdatesOpen(false);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onEsc);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onEsc);
    };
  }, [updatesOpen]);

  const handleRefreshUpdates = async () => {
    if (!onCheckAllUpdates || checkingUpdates) return;
    setCheckingUpdates(true);
    try {
      await onCheckAllUpdates();
    } finally {
      setCheckingUpdates(false);
    }
  };

  const sidebarExpanded = useAppShellStore((s) => s.sidebarExpanded);
  const searchInput = useAppShellStore((s) => s.searchInput);
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const toggleSidebar = useAppShellStore((s) => s.toggleSidebar);
  const setSearchInput = useAppShellStore((s) => s.setSearchInput);
  const commitSearch = useAppShellStore((s) => s.commitSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  // Scorciatoie globali: Ctrl+K, Alt+← / Alt+→ e tasti laterali mouse (4 e 5)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
        return;
      }
      if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
        if (e.key === 'ArrowLeft') {
          e.preventDefault();
          if (readHistoryIdx() > 0) navigate(-1);
        } else if (e.key === 'ArrowRight') {
          e.preventDefault();
          navigate(1);
        }
      }
    };

    const onMouseUp = (e: MouseEvent) => {
      if (e.button === 3) {
        e.preventDefault();
        if (readHistoryIdx() > 0) navigate(-1);
      } else if (e.button === 4) {
        e.preventDefault();
        navigate(1);
      }
    };

    const offNavCmd = window.scena?.onNavCommand?.((cmd) => {
      if (cmd === 'back') {
        if (readHistoryIdx() > 0) navigate(-1);
      } else if (cmd === 'forward') {
        navigate(1);
      }
    });

    window.addEventListener('keydown', onKey);
    window.addEventListener('mouseup', onMouseUp);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('mouseup', onMouseUp);
      offNavCmd?.();
    };
  }, [navigate]);

  const activeSectionPath = getSectionPathByLocation(location.pathname, location.search);
  const sectionLabel = getSectionLabelByPath(location.pathname, location.search);
  const searchPlaceholder = getSearchPlaceholderByPath(location.pathname, location.search);
  const isViewingContent =
    location.pathname.startsWith('/player') ||
    (location.pathname.startsWith('/anime/') && location.pathname.length > 7) ||
    (location.pathname.startsWith('/movies-tv/') && location.pathname.length > 11);

  const breadcrumb = useMemo(() => {
    const params = new URLSearchParams(location.search);
    if (location.pathname.startsWith('/player')) {
      const src = (params.get('source') || '').trim().toLowerCase();
      const mediaId = (params.get('mediaId') || '').trim();
      const title = (params.get('title') || '').trim();
      const vodId = (params.get('vodId') || '').trim();
      const rootLabel = SOURCE_LABELS[src] || sectionLabel;
      const leaf = src === 'twitch' && !vodId ? mediaId || title : title || mediaId;
      return {
        iconSrc: src ? resolveModuleIcon(src, true) : './logo.png',
        rootLabel,
        rootPath: activeSectionPath !== '/' ? activeSectionPath : '/',
        leafLabel: leaf,
      };
    }

    if (location.pathname.startsWith('/anime/') && location.pathname.length > 7) {
      const slugRaw = decodeURIComponent(location.pathname.slice(7)).replace(/-/g, ' ');
      return {
        iconSrc: resolveModuleIcon('anime', true),
        rootLabel: 'Anime',
        rootPath: '/anime',
        leafLabel: slugRaw,
      };
    }

    const sectionModuleId =
      location.pathname.startsWith('/twitch')
        ? 'twitch'
        : location.pathname.startsWith('/youtube')
          ? 'youtube'
          : location.pathname.startsWith('/sport')
            ? 'sport'
            : location.pathname.startsWith('/anime')
              ? 'anime'
              : location.pathname.startsWith('/movies-tv')
                ? 'movies_tv'
                : '';

    return {
      iconSrc: sectionModuleId ? resolveModuleIcon(sectionModuleId, true) : './logo.png',
      rootLabel: sectionLabel,
      rootPath: activeSectionPath || '/',
      leafLabel: committedSearch ? `«${committedSearch}»` : '',
    };
  }, [location.pathname, location.search, sectionLabel, activeSectionPath, committedSearch]);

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

  return (
    <div className={styles.shell}>
      <header className={styles.topBar}>
        {/* Gruppo navigazione fisso nei primi 200px (allineato sopra la sidebar) */}
        <div className={styles.navRailGroup}>
          <button
            type="button"
            className={`${styles.hamburgerBtn} ${sidebarExpanded ? styles.hamburgerBtnActive : ''}`}
            onClick={toggleSidebar}
            aria-label={sidebarExpanded ? 'Nascondi barra laterale' : 'Mostra barra laterale'}
            aria-expanded={sidebarExpanded}
            title={sidebarExpanded ? 'Nascondi barra laterale' : 'Mostra barra laterale'}
          >
            <Menu size={19} />
          </button>

          <span className={styles.navRailDivider} aria-hidden="true" />

          <div className={styles.historyGroup} role="group" aria-label="Cronologia navigazione">
            <button
              type="button"
              className={styles.navArrowBtn}
              onClick={() => canGoBack && navigate(-1)}
              disabled={!canGoBack}
              aria-label="Indietro (Alt+←)"
              title="Indietro (Alt+←)"
            >
              <ArrowLeft size={17} />
            </button>
            <span className={styles.historySplit} aria-hidden="true" />
            <button
              type="button"
              className={styles.navArrowBtn}
              onClick={() => canGoForward && navigate(1)}
              disabled={!canGoForward}
              aria-label="Avanti (Alt+→)"
              title="Avanti (Alt+→)"
            >
              <ArrowRight size={17} />
            </button>
          </div>
        </div>

        <div className={styles.topMainArea}>
          {/* Breadcrumb sezione › contenuto */}
          <nav className={styles.breadcrumb} aria-label="Percorso sezione">
            <button
              type="button"
              className={styles.breadcrumbRootBtn}
              onClick={() => navigate(breadcrumb.rootPath)}
              title={`Vai a ${breadcrumb.rootLabel}`}
            >
              <img className={styles.brandLogo} src={breadcrumb.iconSrc} alt="" width={20} height={20} />
              <span className={breadcrumb.leafLabel ? styles.breadcrumbRootMuted : styles.sectionLabel}>
                {breadcrumb.rootLabel}
              </span>
            </button>
            {breadcrumb.leafLabel ? (
              <>
                <ChevronRight size={14} className={styles.breadcrumbSep} aria-hidden="true" />
                <span className={styles.breadcrumbLeaf} title={breadcrumb.leafLabel}>
                  {breadcrumb.leafLabel}
                </span>
              </>
            ) : null}
          </nav>

          {/* Barra di ricerca centrale */}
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

          {/* Lato destro: solo Aggiornamenti / Changelog */}
          <div className={styles.topRight}>
            <div className={styles.updatesWrap} ref={updatesWrapRef}>
              <button
                type="button"
                className={`${styles.iconActionBtn} ${updatesOpen ? styles.iconActionBtnActive : ''}`}
                onClick={() => setUpdatesOpen((v) => !v)}
                aria-label={`Aggiornamenti e changelog${totalPendingUpdates > 0 ? ` (${totalPendingUpdates} disponibili)` : ''}`}
                aria-expanded={updatesOpen}
                title="Aggiornamenti SCENA e Changelog"
              >
                <Download size={18} />
                {totalPendingUpdates > 0 ? <span className={styles.updatesBadge}>{totalPendingUpdates}</span> : null}
              </button>

              {updatesOpen ? (
                <div className={`ft-card ${styles.updatesPopover}`} role="dialog" aria-label="Centro aggiornamenti">
                  <div className={styles.updatesHeader}>
                    <strong>Aggiornamenti &amp; Changelog</strong>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <button
                        type="button"
                        className="sc-btn-secondary"
                        style={{ height: 26, padding: '0 8px', fontSize: 11.5 }}
                        onClick={() => void handleRefreshUpdates()}
                        disabled={checkingUpdates}
                      >
                        <RefreshCw size={12} />
                        {checkingUpdates ? 'Controllo…' : 'Controlla'}
                      </button>
                      <button
                        type="button"
                        className={styles.searchIconBtn}
                        onClick={() => setUpdatesOpen(false)}
                        aria-label="Chiudi aggiornamenti"
                      >
                        <X size={15} />
                      </button>
                    </div>
                  </div>

                  <div className={styles.updatesBody}>
                    <section className={styles.updatesSection}>
                      <div className={styles.updatesSectionTitle}>SCENA (App principale)</div>
                      <div className={styles.updateItemCard}>
                        <div className={styles.updateItemTop}>
                          <div>
                            <div className={styles.updateItemName}>SCENA</div>
                            <div className={styles.updateItemVer}>
                              {hasCoreUpdate && coreUpdate?.availableVersion
                                ? `v${coreUpdate.currentVersion} → v${coreUpdate.availableVersion}`
                                : `Versione attuale: v${coreUpdate?.currentVersion || storeOverview?.core_version || '0.1.5'}`}
                            </div>
                          </div>
                          {coreUpdate?.status === 'downloaded' ? (
                            <button
                              type="button"
                              className="sc-btn-primary"
                              style={{ height: 28, padding: '0 10px', fontSize: 12 }}
                              disabled={isWatchPartyActive}
                              title={isWatchPartyActive ? 'Esci prima dal Watch Party per riavviare' : undefined}
                              onClick={() => onInstallCoreUpdate?.()}
                            >
                              Installa e riavvia
                            </button>
                          ) : coreUpdate?.status === 'available' ? (
                            <button
                              type="button"
                              className="sc-btn-primary"
                              style={{ height: 28, padding: '0 10px', fontSize: 12 }}
                              onClick={() => onDownloadCoreUpdate?.()}
                            >
                              Scarica ora
                            </button>
                          ) : hasCoreUpdate ? (
                            <span className={styles.updatePillAccent}>
                              {coreUpdate?.status === 'downloading'
                                ? `${coreUpdate.progress || 0}%`
                                : 'Disponibile'}
                            </span>
                          ) : (
                            <span className={styles.updatePillOk}>
                              <CheckCircle2 size={12} />
                              Aggiornato
                            </span>
                          )}
                        </div>
                        {coreUpdate?.releaseNotes ? (
                          <div className={styles.updateChangelog}>{coreUpdate.releaseNotes}</div>
                        ) : coreUpdate?.message && hasCoreUpdate ? (
                          <div className={styles.updateChangelog}>{coreUpdate.message}</div>
                        ) : null}
                      </div>
                    </section>

                    <section className={styles.updatesSection}>
                      <div className={styles.updatesSectionTitle}>
                        App dello Store {moduleUpdates.length > 0 ? `(${moduleUpdates.length} da aggiornare)` : ''}
                      </div>
                      {moduleUpdates.length > 0 ? (
                        moduleUpdates.map((upd) => (
                          <div key={upd.id} className={styles.updateItemCard}>
                            <div className={styles.updateItemTop}>
                              <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                                <img
                                  src={resolveModuleIcon(upd.id, true)}
                                  alt=""
                                  width={22}
                                  height={22}
                                  style={{ borderRadius: 4, flexShrink: 0 }}
                                />
                                <div style={{ minWidth: 0 }}>
                                  <div className={styles.updateItemName}>{upd.name}</div>
                                  <div className={styles.updateItemVer}>
                                    v{upd.installed_version || '—'} → v{upd.version}
                                  </div>
                                </div>
                              </div>
                              <button
                                type="button"
                                className="sc-btn-primary"
                                style={{ height: 28, padding: '0 10px', fontSize: 12, flexShrink: 0 }}
                                disabled={updatingModuleId === upd.id || !upd.core_compatible}
                                onClick={() => onInstallModuleUpdate?.(upd.id)}
                              >
                                {updatingModuleId === upd.id ? 'Aggiorno…' : 'Aggiorna'}
                              </button>
                            </div>
                            {upd.changelog ? (
                              <div className={styles.updateChangelog}>{upd.changelog}</div>
                            ) : null}
                          </div>
                        ))
                      ) : (
                        <div className={styles.updateEmptyNote}>Tutte le app installate sono aggiornate.</div>
                      )}

                      {installedApps.length > 0 ? (
                        <div className={styles.installedChangelogList}>
                          <div className={styles.updatesSubLabel}>Versioni installate e novità</div>
                          {installedApps.map((mod) => (
                            <div key={mod.id} className={styles.installedMiniRow}>
                              <div className={styles.installedMiniHead}>
                                <span className={styles.installedMiniName}>{mod.name}</span>
                                <span className={styles.updateItemVer}>v{mod.version}</span>
                              </div>
                              {mod.changelog ? (
                                <div className={styles.installedMiniNotes}>{mod.changelog}</div>
                              ) : null}
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </section>
                  </div>

                  <div className={styles.updatesFooter}>
                    <button
                      type="button"
                      className="sc-btn-link"
                      style={{ fontSize: 12 }}
                      onClick={() => {
                        setUpdatesOpen(false);
                        navigate('/store');
                      }}
                    >
                      Apri Store completo →
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </header>

      <div className={styles.bodyRow}>
        <nav
          className={`${styles.sideNav} ${sidebarExpanded ? styles.sideNavExpanded : styles.sideNavHidden}`}
          aria-label="Navigazione principale"
          aria-hidden={!sidebarExpanded}
        >
          <div className={styles.navTopGroup}>
            <ul className={styles.navList}>
              <li>
                <NavLink
                  to="/"
                  end
                  tabIndex={sidebarExpanded ? 0 : -1}
                  className={({ isActive }) =>
                    `${styles.navItem} ${styles.navItemExpanded} ${isActive ? styles.navItemActive : ''}`
                  }
                  title="Home"
                >
                  <Home size={20} aria-hidden="true" />
                  <span className={styles.navLabelExpanded}>Home</span>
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
                      tabIndex={sidebarExpanded ? 0 : -1}
                      className={({ isActive }) =>
                        `${styles.navItem} ${styles.navItemExpanded} ${isActive || playerMatchesSection ? styles.navItemActive : ''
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
                      <span className={styles.navLabelExpanded}>{mod.name}</span>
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
                const showStoreBadge = item.to === '/store' && storeBadgeCount > 0;
                const showBookmarkBadge = item.to === '/bookmarks' && newReleasesCount > 0;
                const showWpDot = item.to === '/watch-party' && wpConnected;
                return (
                  <li key={item.to}>
                    <NavLink
                      to={item.to}
                      tabIndex={sidebarExpanded ? 0 : -1}
                      className={({ isActive }) =>
                        `${styles.navItem} ${styles.navItemExpanded} ${isActive ? styles.navItemActive : ''}`
                      }
                      title={item.label}
                    >
                      <Icon size={20} aria-hidden="true" />
                      <span className={styles.navLabelExpanded}>{item.label}</span>
                      {showStoreBadge ? <span className={styles.storeSideBadge}>{storeBadgeCount}</span> : null}
                      {showBookmarkBadge ? (
                        <span className={styles.bookmarkSideBadge}>{newReleasesCount}</span>
                      ) : null}
                      {showWpDot ? <span className={styles.wpSideDot} title="Connesso a WatchParty" /> : null}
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