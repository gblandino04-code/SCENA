import { type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { NavLink, useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  BookOpen,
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
import { resolveModuleRoute } from '@/modules/store';
import { AppSourceIcon } from '@/shared/components/AppSourceIcon';
import { CommandPalette } from '@/shared/components/CommandPalette';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { ICoreUpdateStatus, IStoreOverview, IWatchPartyState, ScenaTheme } from '@/shared/types/scena.types';
import {
  getSearchPlaceholderByPath,
  getSectionLabelByPath,
  getSectionPathByLocation,
} from '@/shared/utils/format';
import styles from './AppShell.module.css';
import './AppShell.minimal.css';

interface IAppShellProps {
  children: ReactNode;
  newReleasesCount: number;
  hasUnseenBookmarks?: boolean;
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
  manga: 'Manga',
};

function readHistoryIdx(): number {
  const st = window.history.state as { idx?: unknown } | null;
  return typeof st?.idx === 'number' && Number.isFinite(st.idx) ? st.idx : 0;
}

export function AppShell({
  children,
  newReleasesCount: _newReleasesCount,
  hasUnseenBookmarks = false,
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
  const installedApps = useMemo(() => {
    const list = [...(storeOverview?.installed || [])];
    if (!list.some((m) => m.id === 'manga')) {
      list.push({
        id: 'manga',
        name: 'Manga',
        description: 'Manga, manhwa e manhua da browser isolato con tracking e sync.',
        icon: 'icon.png',
        category: 'manga',
        version: '1.0.0',
        min_core: '0.1.0',
        watchparty_protocol: 1,
        ui_page: 'manga',
        permissions: ['network', 'local_storage'],
        dependencies: [],
        changelog: 'App Manga globale con Comix.to, AsuraScans e MangaUnion.',
        installed: true,
        previous_versions: [],
      });
    }
    return list;
  }, [storeOverview?.installed]);
  const moduleUpdates = storeOverview?.updates || [];
  const storeBadgeCount = storeOverview?.badge_count || 0;
  const wpConnected = Boolean(watchPartyState?.connected);
  const isWpGuest = Boolean(
    watchPartyState &&
      watchPartyState.room_code &&
      watchPartyState.status !== 'disconnected' &&
      !watchPartyState.is_leader
  );
  const currentTheme = useAppShellStore((s) => s.theme);
  const location = useLocation();
  const navigate = useNavigate();
  const navigationType = useNavigationType();

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState('');
  const searchFormRef = useRef<HTMLFormElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (paletteOpen) {
      setPaletteQuery('');
      window.setTimeout(() => searchInputRef.current?.focus(), 10);
    } else {
      setPaletteQuery('');
    }
  }, [paletteOpen]);

  useEffect(() => {
    if (!paletteOpen) return;
    const onOutside = (e: MouseEvent) => {
      if (searchFormRef.current && !searchFormRef.current.contains(e.target as Node)) {
        setPaletteOpen(false);
      }
    };
    document.addEventListener('mousedown', onOutside);
    return () => document.removeEventListener('mousedown', onOutside);
  }, [paletteOpen]);
  const [updatesOpen, setUpdatesOpen] = useState(false);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [activeDownloadsCount, setActiveDownloadsCount] = useState(0);
  const activeDownloadIdsRef = useRef<Set<string>>(new Set());
  const updatesWrapRef = useRef<HTMLDivElement | null>(null);

  // Tracciamento reale della cronologia per abilitare/spegnere ← e →
  const [histIdx, setHistIdx] = useState<number>(() => readHistoryIdx());
  const [histMaxIdx, setHistMaxIdx] = useState<number>(() => readHistoryIdx());

  // Sincronizza sempre l'attributo tema sul documento e il colore della titlebar Windows (light / dark / black)
  useEffect(() => {
    const t = currentTheme === 'light' || currentTheme === 'black' ? currentTheme : 'dark';
    document.documentElement.setAttribute('data-scena-theme', t);
    document.documentElement.setAttribute('data-theme', t);
    window.scena?.setNativeTheme?.(t).catch(() => { });
  }, [currentTheme]);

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
    const off = window.scena?.youtube?.onDownloadProgress?.((prog) => {
      if (!prog?.downloadId) return;
      if (prog.status === 'downloading' || prog.status === 'converting') {
        activeDownloadIdsRef.current.add(prog.downloadId);
      } else {
        activeDownloadIdsRef.current.delete(prog.downloadId);
      }
      setActiveDownloadsCount(activeDownloadIdsRef.current.size);
    });
    return () => {
      off?.();
    };
  }, []);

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

  const rawSidebarExpanded = useAppShellStore((s) => s.sidebarExpanded);
  const sidebarExpanded = rawSidebarExpanded !== false;
  const searchInput = useAppShellStore((s) => s.searchInput);
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const toggleSidebar = useAppShellStore((s) => s.toggleSidebar);
  const setSidebarExpanded = useAppShellStore((s) => s.setSidebarExpanded);
  const setSearchInput = useAppShellStore((s) => s.setSearchInput);
  const commitSearch = useAppShellStore((s) => s.commitSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  // Su smartphone chiude automaticamente il drawer laterale quando si cambia schermata
  useEffect(() => {
    if (typeof window !== 'undefined' && window.innerWidth <= 768) {
      setSidebarExpanded(false);
    }
  }, [location.pathname, setSidebarExpanded]);

  // Scorciatoie globali: Ctrl+K, Alt+← / Alt+→ e tasti laterali mouse (4 e 5) — disabilitate per ospite WatchParty
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isWpGuest) return;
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
      if (isWpGuest) return;
      if (e.button === 3) {
        e.preventDefault();
        if (readHistoryIdx() > 0) navigate(-1);
      } else if (e.button === 4) {
        e.preventDefault();
        navigate(1);
      }
    };

    const offNavCmd = window.scena?.onNavCommand?.((cmd) => {
      if (isWpGuest) return;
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
  }, [navigate, isWpGuest]);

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
        sourceId: src,
        rootLabel,
        rootPath: activeSectionPath !== '/' ? activeSectionPath : '/',
        leafLabel: leaf,
      };
    }

    if (location.pathname.startsWith('/anime/') && location.pathname.length > 7) {
      const slugRaw = decodeURIComponent(location.pathname.slice(7)).replace(/-/g, ' ');
      return {
        sourceId: 'anime',
        rootLabel: 'Anime',
        rootPath: '/anime',
        leafLabel: slugRaw,
      };
    }

    if (location.pathname.startsWith('/movies-tv/') && location.pathname.length > 11) {
      const idSlugRaw = decodeURIComponent(location.pathname.slice(11));
      const cleanTitle = idSlugRaw.replace(/^\d+-/, '').replace(/-/g, ' ');
      return {
        sourceId: 'movies_tv',
        rootLabel: 'Film & Serie TV',
        rootPath: '/movies-tv',
        leafLabel: cleanTitle,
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
                : location.pathname.startsWith('/manga')
                  ? 'manga'
                  : '';

    return {
      sourceId: sectionModuleId,
      rootLabel: sectionLabel,
      rootPath: activeSectionPath || '/',
      leafLabel: committedSearch ? `«${committedSearch}»` : '',
    };
  }, [location.pathname, location.search, sectionLabel, activeSectionPath, committedSearch]);

  const handleSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (paletteOpen) return;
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



  const showCustomWinTitlebar = typeof window !== 'undefined' && Boolean(window.scena);

  return (
    <div className={`${styles.shell} sc-min-shell`}>
      {showCustomWinTitlebar ? (
        <div className="sc-win-titlebar" aria-hidden="true">
          <img className="sc-win-titlebar-icon" src="./logo.png" alt="" width={16} height={16} />
          <span className="sc-win-titlebar-text">SCENA</span>
        </div>
      ) : null}
      <header className={`${styles.topBar} sc-min-top-bar`}>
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
              onClick={() => !isWpGuest && canGoBack && navigate(-1)}
              disabled={isWpGuest || !canGoBack}
              aria-label="Indietro (Alt+←)"
              title="Indietro (Alt+←)"
            >
              <ArrowLeft size={17} />
            </button>
            <span className={styles.historySplit} aria-hidden="true" />
            <button
              type="button"
              className={styles.navArrowBtn}
              onClick={() => !isWpGuest && canGoForward && navigate(1)}
              disabled={isWpGuest || !canGoForward}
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
              onClick={() => {
                if (!isWpGuest) navigate(breadcrumb.rootPath);
              }}
              disabled={isWpGuest}
              title={isWpGuest ? 'Modalità ospite WatchParty' : `Vai a ${breadcrumb.rootLabel}`}
            >
              {breadcrumb.sourceId ? (
                <span className="sc-min-breadcrumb-icon">
                  <AppSourceIcon source={breadcrumb.sourceId} size={18} strokeWidth={1.75} />
                </span>
              ) : null}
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
          <form
            ref={searchFormRef}
            className={styles.searchForm}
            style={{ position: 'relative' }}
            onSubmit={handleSearchSubmit}
            role="search"
          >
            <input
              ref={searchInputRef}
              type="search"
              className={styles.searchInput}
              value={isWpGuest ? '' : paletteOpen ? paletteQuery : searchInput}
              onChange={(e) => {
                if (isWpGuest) return;
                if (paletteOpen) {
                  setPaletteQuery(e.target.value);
                } else {
                  setSearchInput(e.target.value);
                }
              }}
              disabled={isWpGuest}
              placeholder={
                isWpGuest
                  ? 'Ospite WatchParty — contenuto controllato dal Leader'
                  : paletteOpen
                    ? 'Salta a una sezione o cerca ovunque in SCENA…'
                    : searchPlaceholder
              }
              aria-label={paletteOpen ? 'Salta a una sezione o cerca ovunque in SCENA' : searchPlaceholder}
            />
            {paletteOpen ? (
              <button
                type="button"
                className={styles.shortcutBadge}
                onClick={() => setPaletteOpen(false)}
                title="Chiudi ricerca rapida (ESC)"
              >
                ESC
              </button>
            ) : searchInput ? (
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

            <CommandPalette
              open={paletteOpen}
              query={paletteQuery}
              onClose={() => setPaletteOpen(false)}
            />
          </form>

          {/* Lato destro: solo Aggiornamenti / Changelog */}
          <div className={styles.topRight}>
            <div className={styles.updatesWrap} ref={updatesWrapRef}>
              <button
                type="button"
                className={`${styles.iconActionBtn} sc-min-dl-btn ${updatesOpen ? styles.iconActionBtnActive : ''}`}
                onClick={() => setUpdatesOpen((v) => !v)}
                aria-label={`Download e aggiornamenti${activeDownloadsCount > 0 ? ` (${activeDownloadsCount} download attivi)` : ''}${totalPendingUpdates > 0 ? ` (${totalPendingUpdates} aggiornamenti)` : ''}`}
                aria-expanded={updatesOpen}
                title={
                  activeDownloadsCount > 0
                    ? `${activeDownloadsCount} download in corso · Aggiornamenti SCENA`
                    : totalPendingUpdates > 0
                      ? `${totalPendingUpdates} aggiornamenti disponibili · SCENA`
                      : 'Aggiornamenti SCENA e stato download'
                }
              >
                <Download size={18} strokeWidth={1.75} />
                {activeDownloadsCount > 0 ? (
                  <span className="sc-min-dl-pill">{activeDownloadsCount}</span>
                ) : null}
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
                                <span
                                  style={{
                                    width: 24,
                                    height: 24,
                                    borderRadius: 6,
                                    background: 'var(--surface-2)',
                                    display: 'inline-flex',
                                    alignItems: 'center',
                                    justifyContent: 'center',
                                    color: 'var(--text-2)',
                                    flexShrink: 0,
                                  }}
                                >
                                  <AppSourceIcon source={upd.id} size={15} strokeWidth={1.75} />
                                </span>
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

      <div className={`${styles.bodyRow} sc-min-body-row`}>
        {sidebarExpanded ? (
          <div
            className="sc-min-mobile-backdrop"
            aria-hidden="true"
            onClick={() => setSidebarExpanded(false)}
          />
        ) : null}
        <nav
          className={`${styles.sideNav} sc-min-side-nav ${sidebarExpanded ? styles.sideNavExpanded : styles.sideNavHidden}`}
          data-sc-sidebar-open={sidebarExpanded ? 'true' : 'false'}
          aria-label="Navigazione principale"
          aria-hidden={!sidebarExpanded}
        >
          <div className={styles.navTopGroup}>
            <ul className={styles.navList}>
              <li style={isWpGuest ? { pointerEvents: 'none', opacity: 0.38 } : undefined}>
                <NavLink
                  to="/"
                  end
                  tabIndex={sidebarExpanded && !isWpGuest ? 0 : -1}
                  className={({ isActive }) =>
                    `${styles.navItem} ${styles.navItemExpanded} sc-min-nav-item ${isActive ? 'sc-min-nav-active' : ''}`
                  }
                  title="Home"
                >
                  <Home size={19} strokeWidth={1.75} aria-hidden="true" />
                  <span className={styles.navLabelExpanded}>Home</span>
                </NavLink>
              </li>

              {installedApps.map((mod) => {
                const to = resolveModuleRoute(mod);
                const playerMatchesSection =
                  location.pathname.startsWith('/player') && to !== '/' && activeSectionPath === to;
                return (
                  <li key={mod.id} style={isWpGuest ? { pointerEvents: 'none', opacity: 0.38 } : undefined}>
                    <NavLink
                      to={to}
                      tabIndex={sidebarExpanded && !isWpGuest ? 0 : -1}
                      className={({ isActive }) =>
                        `${styles.navItem} ${styles.navItemExpanded} sc-min-nav-item ${
                          isActive || playerMatchesSection ? 'sc-min-nav-active' : ''
                        }`
                      }
                      title={mod.name}
                    >
                      <AppSourceIcon source={mod.id} size={19} strokeWidth={1.75} />
                      <span className={styles.navLabelExpanded}>{mod.name}</span>
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>

          <div className={`${styles.navBottomGroup} sc-min-nav-bottom`}>
            <hr className={`${styles.navDivider} sc-min-nav-divider`} />
            <ul className={styles.navList}>
              {UTILITY_NAV.map((item) => {
                const Icon = item.icon;
                const showStoreBadge = item.to === '/store' && storeBadgeCount > 0;
                const showBookmarkDot = item.to === '/bookmarks' && Boolean(hasUnseenBookmarks);
                const showWpDot = item.to === '/watch-party' && wpConnected;
                return (
                  <li
                    key={item.to}
                    style={isWpGuest && item.to !== '/watch-party' ? { pointerEvents: 'none', opacity: 0.38 } : undefined}
                  >
                    <NavLink
                      to={item.to}
                      tabIndex={sidebarExpanded && (!isWpGuest || item.to === '/watch-party') ? 0 : -1}
                      className={({ isActive }) =>
                        `${styles.navItem} ${styles.navItemExpanded} sc-min-nav-item ${isActive ? 'sc-min-nav-active' : ''}`
                      }
                      title={item.label}
                    >
                      <Icon size={19} strokeWidth={1.75} aria-hidden="true" />
                      <span className={styles.navLabelExpanded}>{item.label}</span>
                      {showStoreBadge ? <span className={styles.storeSideBadge}>{storeBadgeCount}</span> : null}
                      {showBookmarkDot ? (
                        <span
                          className="sc-min-bm-dot"
                          title="Nuovi episodi da vedere nei Bookmark"
                          aria-label="Nuovi episodi da vedere"
                        />
                      ) : null}
                      {showWpDot ? <span className={styles.wpSideDot} title="Connesso a WatchParty" /> : null}
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>
        </nav>

        <main className={`${styles.contentArea} sc-min-content-area`}>
          <div className={styles.contentInner}>{children}</div>
        </main>
      </div>

      {!location.pathname.startsWith('/player') ? (
        <nav className="sc-mobile-bottom-nav" aria-label="Navigazione rapida">
          <NavLink
            to="/"
            end
            className={({ isActive }) => `sc-mobile-tab ${isActive ? 'sc-mobile-tab-active' : ''}`}
          >
            <Home size={19} strokeWidth={1.85} />
            <span>Home</span>
          </NavLink>
          <NavLink
            to="/manga"
            className={({ isActive }) => `sc-mobile-tab ${isActive ? 'sc-mobile-tab-active' : ''}`}
            style={isWpGuest ? { pointerEvents: 'none', opacity: 0.38 } : undefined}
          >
            <BookOpen size={19} strokeWidth={1.85} />
            <span>Manga</span>
          </NavLink>
          {UTILITY_NAV.map((item) => {
            const Icon = item.icon;
            const showStoreBadge = item.to === '/store' && storeBadgeCount > 0;
            const showWpDot = item.to === '/watch-party' && wpConnected;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isActive }) => `sc-mobile-tab ${isActive ? 'sc-mobile-tab-active' : ''}`}
                style={isWpGuest && item.to !== '/watch-party' ? { pointerEvents: 'none', opacity: 0.38 } : undefined}
              >
                <span className="sc-mobile-tab-icon">
                  <Icon size={19} strokeWidth={1.85} />
                  {showStoreBadge ? <span className="sc-mobile-tab-badge">{storeBadgeCount}</span> : null}
                  {showWpDot ? <span className="sc-mobile-tab-dot" /> : null}
                </span>
                <span>{item.label === 'Impostazioni' ? 'Opzioni' : item.label}</span>
              </NavLink>
            );
          })}
        </nav>
      ) : null}
    </div>
  );
}