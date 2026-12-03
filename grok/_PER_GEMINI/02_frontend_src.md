# 02_frontend_src.md

## FILE: src/App.tsx
```tsx
import { useCallback, useEffect, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { HashRouter, useLocation, useNavigate } from 'react-router-dom';
import { useBookmarks } from '@/modules/bookmarks';
import { useSettings, useSettingsMutations } from '@/modules/settings';
import { resolveModuleIcon, storeKeys, useStoreActions, useStoreOverview } from '@/modules/store';
import {
  checkWatchPartyMediaAccess,
  parseWatchPartyDeepLink,
  subscribeWatchPartyRemoteEvent,
  useWatchPartyActions,
  useWatchPartySseBridge,
  useWatchPartyState,
  type ParsedWatchPartyDeepLink,
  type WatchPartyMediaCheck,
} from '@/modules/watch-party';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { AppShell } from '@/shared/components/AppShell';
import { StartupScreen } from '@/shared/components/StartupScreen';
import { applyThemeToDocument, useAppShellStore } from '@/shared/store/appShell.store';
import { usePlayerUiStore } from '@/modules/player/stores/player.store';
import type { ICoreUpdateStatus, IWatchPartyMedia, ScenaSource, ScenaTheme } from '@/shared/types/scena.types';
import { AppRoutes } from '@/routes/AppRoutes';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

function ScenaWorkspace() {
  const navigate = useNavigate();
  const location = useLocation();

  const backendReady = useAppShellStore((s) => s.backendReady);
  const startupMessage = useAppShellStore((s) => s.startupMessage);
  const startupProgress = useAppShellStore((s) => s.startupProgress);
  const backendError = useAppShellStore((s) => s.backendError);
  const setTheme = useAppShellStore((s) => s.setTheme);
  const clearSearch = useAppShellStore((s) => s.clearSearch);
  const setStartupProgress = useAppShellStore((s) => s.setStartupProgress);
  const setBackendReady = useAppShellStore((s) => s.setBackendReady);
  const setBackendError = useAppShellStore((s) => s.setBackendError);

  const bootstrapBackend = useCallback(async () => {
    setBackendError(null);
    setStartupProgress('Avvio servizi locali SCENA…', 20);

    if (!window.scena?.getBackendInfo) {
      setBackendError('Bridge Electron non trovato. Avvia SCENA tramite Electron (`npm start`).');
      return;
    }

    const res = await window.scena.getBackendInfo();
    if (!res.ok) {
      setBackendError(res.message || 'Errore avvio backend Python.');
      return;
    }

    scenaClient.configure(res);
    setStartupProgress('Caricamento configurazione…', 90);
    try {
      const cfg = await scenaClient.getSettings();
      if (cfg.settings?.theme) {
        setTheme(cfg.settings.theme);
      }
    } catch {
      applyThemeToDocument('dark');
    }
    setBackendReady();
    window.scena?.notifyRendererReady?.().catch(() => {});
  }, [setBackendError, setBackendReady, setStartupProgress, setTheme]);

  useEffect(() => {
    const offStatus = window.scena?.onStartupStatus(({ message, progress }) => {
      setStartupProgress(message, progress);
    });
    bootstrapBackend();
    return () => {
      offStatus?.();
    };
  }, [bootstrapBackend, setStartupProgress]);

  // Pulisci la ricerca contestuale quando si cambia sezione principale (tranne redirect da ricerca in-player)
  useEffect(() => {
    const st = location.state as { preserveSearch?: boolean } | null;
    if (st?.preserveSearch) return;
    clearSearch();
  }, [location.pathname, location.state, clearSearch]);

  const { data: settingsData } = useSettings(backendReady);
  const { updateSettings } = useSettingsMutations();
  const { data: bookmarksData } = useBookmarks(backendReady);
  const { data: wpState } = useWatchPartyState(backendReady);
  const { data: storeOverview } = useStoreOverview(backendReady);
  const { installModule } = useStoreActions();
  const { joinRoom, leaveRoom } = useWatchPartyActions();
  const [pendingDeepLink, setPendingDeepLink] = useState<ParsedWatchPartyDeepLink | null>(null);
  const [wpModulePrompt, setWpModulePrompt] = useState<WatchPartyMediaCheck | null>(null);
  const [coreUpdate, setCoreUpdate] = useState<ICoreUpdateStatus | null>(null);
  const [coreUpdateDismissed, setCoreUpdateDismissed] = useState(false);
  const isInActiveRoom = Boolean(wpState && wpState.room_code && wpState.status !== 'disconnected');
  const [wpInstallError, setWpInstallError] = useState<string | null>(null);
  const storeOverviewRef = useRef(storeOverview);
  useEffect(() => {
    storeOverviewRef.current = storeOverview;
  }, [storeOverview]);
  useEffect(() => {
    window.scena?.setWatchPartyActive?.(isInActiveRoom).catch(() => {});
  }, [isInActiveRoom]);
  useEffect(() => {
    window.scena?.getCoreUpdateStatus?.().then((st) => setCoreUpdate(st)).catch(() => {});
    return window.scena?.onCoreUpdateStatus?.((st) => {
      setCoreUpdate(st);
      if (st.status === 'available' || st.status === 'downloaded') {
        setCoreUpdateDismissed(false);
      }
    });
  }, []);
  useWatchPartySseBridge(backendReady);

  useEffect(() => {
    if (!backendReady) return;
    window.scena?.notifyRendererReady?.().catch(() => {});
    window.__scenaRemoteExec = async (cmd: Record<string, unknown>) => {
      const action = String(cmd?.action || '').trim().toLowerCase();
      if (action === 'navigate') {
        const route = String(cmd.route || '/').trim() || '/';
        if (document.fullscreenElement) {
          await document.exitFullscreen().catch(() => {});
        }
        navigate(route);
        if (cmd.fullscreen) {
          await window.scena?.setWindowFullscreen?.(true);
        }
        return { ok: true, route };
      }
      if (action === 'play') {
        const url = String(cmd.url || '').trim();
        if (!url) return { ok: false, error: 'missing_url' };
        window.__scenaAutoFullscreen = Boolean(cmd.fullscreen);
        navigate(url);
        return { ok: true, url, fullscreen: Boolean(cmd.fullscreen) };
      }
      if (action === 'volume') {
        const mode = String(cmd.mode || 'set').toLowerCase();
        const st = usePlayerUiStore.getState();
        let nextVol = st.volume;
        let nextMuted = st.muted;
        if (mode === 'mute') {
          nextMuted = true;
        } else if (mode === 'unmute') {
          nextMuted = false;
        } else if (mode === 'set') {
          const lvl = Math.max(0, Math.min(100, Number(cmd.level ?? 50)));
          nextVol = lvl / 100;
          nextMuted = lvl === 0;
        } else if (mode === 'up') {
          const delta = Math.max(1, Math.min(100, Number(cmd.level ?? 15)));
          nextVol = Math.min(1, st.volume + delta / 100);
          nextMuted = false;
        } else if (mode === 'down') {
          const delta = Math.max(1, Math.min(100, Number(cmd.level ?? 15)));
          nextVol = Math.max(0, st.volume - delta / 100);
          if (nextVol === 0) nextMuted = true;
        }
        st.setVolume(nextVol);
        st.setMuted(nextMuted);
        return { ok: true, volume: Math.round(nextVol * 100), muted: nextMuted };
      }
      if (action === 'fullscreen') {
        const mode = String(cmd.mode || 'toggle').toLowerCase();
        const isPlayer = location.pathname === '/player';
        if (isPlayer) {
          window.dispatchEvent(new CustomEvent('scena:remote-fullscreen', { detail: { mode } }));
          return { ok: true, scope: 'player', mode };
        }
        const want = mode === 'enter' ? true : mode === 'exit' ? false : !Boolean(document.fullscreenElement);
        await window.scena?.setWindowFullscreen?.(want);
        return { ok: true, scope: 'window', fullscreen: want };
      }
      if (action === 'playback') {
        const mode = String(cmd.mode || 'toggle').toLowerCase();
        window.dispatchEvent(new CustomEvent('scena:remote-playback', { detail: { mode } }));
        return { ok: true, mode };
      }
      if (action === 'status') {
        const st = usePlayerUiStore.getState();
        return {
          ok: true,
          ready: true,
          route: location.pathname,
          volume: Math.round(st.volume * 100),
          muted: st.muted,
          fullscreen: Boolean(document.fullscreenElement),
        };
      }
      return { ok: false, error: `unknown_action:${action}` };
    };
    return () => {
      delete window.__scenaRemoteExec;
    };
  }, [backendReady, navigate, location.pathname]);

  useEffect(() => {
    if (!backendReady) return;
    const handleUrl = (rawUrl: string | null) => {
      if (!rawUrl) return;
      const parsed = parseWatchPartyDeepLink(rawUrl);
      if (parsed) setPendingDeepLink(parsed);
    };
    window.scena?.consumeDeepLink?.().then(handleUrl).catch(() => {});
    return window.scena?.onDeepLink?.(handleUrl);
  }, [backendReady]);

  // WatchParty Peer: navigazione automatica cross-app quando il Leader cambia sorgente/contenuto
  useEffect(() => {
    if (!backendReady) return;
    return subscribeWatchPartyRemoteEvent((msg) => {
      if (msg.state?.is_leader) return;
      if (msg.event?.event !== 'media') return;
      const pkt = msg.event.packet || {};
      const source = String(pkt.source || '').trim().toLowerCase() as ScenaSource;
      const mediaId = String(pkt.media_id || '');
      if (!source || !mediaId) return;

      const extra = (pkt.extra || {}) as Record<string, unknown>;
      const mediaObj: IWatchPartyMedia = {
        source,
        media_id: mediaId,
        title: String(pkt.title || mediaId),
        pos_ms: Number(pkt.pos_ms || 0),
        paused: Boolean(pkt.paused),
        extra,
        module_version: pkt.module_version ? String(pkt.module_version) : undefined,
        watchparty_protocol:
          pkt.watchparty_protocol !== undefined ? Number(pkt.watchparty_protocol) : undefined,
      };

      const handleMediaWithOverview = async () => {
        let ov = storeOverviewRef.current;
        if (!ov) {
          try {
            ov = await scenaClient.getStoreOverview({ refresh: false, markSeen: false });
            queryClient.setQueryData(storeKeys.overview(), ov);
            storeOverviewRef.current = ov;
          } catch {
            // procedi con controllo locale
          }
        }

        let check = checkWatchPartyMediaAccess(mediaObj, ov);
        if (check.status === 'missing_module' && !check.canInstallFromCatalog) {
          try {
            const fresh = await scenaClient.getStoreOverview({ refresh: true, markSeen: false });
            queryClient.setQueryData(storeKeys.overview(), fresh);
            storeOverviewRef.current = fresh;
            check = checkWatchPartyMediaAccess(mediaObj, fresh);
          } catch {
            // catalogo offline: mostra comunque il prompt di installazione
          }
        }

        if (check.status !== 'ready') {
          setWpInstallError(null);
          setWpModulePrompt(check);
          return;
        }

        setWpModulePrompt(null);

        // Se il Peer è già sul player con esattamente lo stesso contenuto, lascia gestire il sync in-place a PlayerPage
        if (location.pathname === '/player') {
          const curParams = new URLSearchParams(location.search);
          const sameSource = curParams.get('source') === source;
          const sameMedia = curParams.get('mediaId') === mediaId;
          const sameEpId = (curParams.get('episodeId') || '') === (extra.episodeId ? String(extra.episodeId) : '');
          const sameEpNum =
            (curParams.get('episodeNumber') || '') === (extra.episodeNumber ? String(extra.episodeNumber) : '');
          const sameVod = (curParams.get('vodId') || '') === (extra.vodId ? String(extra.vodId) : '');
          const sameSportIdx =
            (curParams.get('sportStreamIndex') || '') ===
            (extra.sportStreamIndex !== undefined ? String(extra.sportStreamIndex) : '');
          if (sameSource && sameMedia && sameEpId && sameEpNum && sameVod && sameSportIdx) {
            return;
          }
        }

        navigate(check.playerUrl);
      };

      void handleMediaWithOverview();
    });
  }, [backendReady, navigate, location.pathname, location.search]);

  const handleThemeChange = (nextTheme: ScenaTheme) => {
    setTheme(nextTheme);
    if (backendReady) {
      updateSettings.mutate({ theme: nextTheme });
    }
  };

  const handleCheckAllUpdates = useCallback(async () => {
    try {
      await Promise.allSettled([
        window.scena?.checkCoreUpdate?.(),
        scenaClient
          .getStoreOverview({ refresh: true, markSeen: false })
          .then((ov) => {
            queryClient.setQueryData(storeKeys.overview(), ov);
            storeOverviewRef.current = ov;
          }),
      ]);
    } catch {
      // ignora errori rete
    }
  }, []);

  const handleInstallModuleFromPanel = useCallback(
    (moduleId: string) => {
      installModule.mutate(moduleId);
    },
    [installModule]
  );

  if (!backendReady) {
    return (
      <StartupScreen
        message={startupMessage}
        progress={startupProgress}
        error={backendError}
        onRetry={bootstrapBackend}
      />
    );
  }

  const hasCoreUpdate = Boolean(
    coreUpdate &&
      (coreUpdate.status === 'available' ||
        coreUpdate.status === 'downloading' ||
        coreUpdate.status === 'downloaded')
  );

  return (
    <AppShell
      newReleasesCount={bookmarksData?.new_releases_count || 0}
      watchPartyState={wpState}
      storeOverview={storeOverview}
      coreUpdate={coreUpdate}
      isWatchPartyActive={isInActiveRoom}
      updatingModuleId={installModule.isPending ? String(installModule.variables || '') : ''}
      onCheckAllUpdates={handleCheckAllUpdates}
      onInstallCoreUpdate={() => {
        window.scena?.installCoreUpdate?.().catch(() => {});
      }}
      onInstallModuleUpdate={handleInstallModuleFromPanel}
      onThemeChange={handleThemeChange}
    >
      <AppRoutes />
      {hasCoreUpdate && !coreUpdateDismissed ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Aggiornamento SCENA disponibile"
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0,0,0,0.68)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 9998,
            padding: 16,
          }}
        >
          <div className="ft-card" style={{ padding: 24, maxWidth: 480, width: '100%', display: 'grid', gap: 14 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
              <h2 style={{ margin: 0, fontSize: 18 }}>
                Nuovo aggiornamento di SCENA{coreUpdate?.availableVersion ? ` v${coreUpdate.availableVersion}` : ''}
              </h2>
              {coreUpdate?.currentVersion && coreUpdate?.availableVersion ? (
                <span style={{ fontSize: 12, opacity: 0.72, whiteSpace: 'nowrap' }}>
                  v{coreUpdate.currentVersion} → v{coreUpdate.availableVersion}
                </span>
              ) : null}
            </div>

            <p style={{ margin: 0, fontSize: 13.5, opacity: 0.88 }}>
              {coreUpdate?.status === 'downloaded'
                ? isInActiveRoom
                  ? 'Aggiornamento scaricato. Il riavvio è sospeso finché sei in una stanza Watch Party.'
                  : 'L’aggiornamento è stato scaricato ed è pronto per essere installato.'
                : coreUpdate?.status === 'downloading'
                  ? `Download in corso (${coreUpdate.progress || 0}%)…`
                  : 'È disponibile una nuova versione dell’app SCENA. Download automatico avviato…'}
            </p>

            {coreUpdate?.status === 'downloading' ? (
              <div
                style={{
                  height: 6,
                  borderRadius: 999,
                  background: 'var(--search-bar-color)',
                  overflow: 'hidden',
                }}
              >
                <div
                  style={{
                    width: `${Math.max(5, Math.min(100, coreUpdate.progress || 0))}%`,
                    height: '100%',
                    background: 'var(--accent)',
                    transition: 'width 200ms ease',
                  }}
                />
              </div>
            ) : null}

            {coreUpdate?.releaseNotes ? (
              <div
                style={{
                  maxHeight: 200,
                  overflowY: 'auto',
                  padding: '10px 12px',
                  borderRadius: 6,
                  background: 'var(--search-bar-color)',
                  border: '1px solid var(--border-subtle-color)',
                  fontSize: 12.5,
                  lineHeight: 1.5,
                  whiteSpace: 'pre-wrap',
                }}
              >
                {coreUpdate.releaseNotes}
              </div>
            ) : null}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="sc-btn-secondary" onClick={() => setCoreUpdateDismissed(true)}>
                Più tardi
              </button>
              {coreUpdate?.status === 'downloaded' ? (
                <button
                  type="button"
                  className="sc-btn-primary"
                  disabled={isInActiveRoom}
                  title={isInActiveRoom ? 'Esci prima dal Watch Party per riavviare e aggiornare' : undefined}
                  onClick={() => {
                    window.scena?.installCoreUpdate?.().catch(() => {});
                  }}
                >
                  Riavvia e aggiorna
                </button>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
      {pendingDeepLink ? (
        <div
          role="dialog"
          aria-modal="true"
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0,0,0,0.65)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 9999,
          }}
        >
          <div className="ft-card" style={{ padding: 24, maxWidth: 440, width: '90%', display: 'grid', gap: 16 }}>
            <h2 style={{ margin: 0, fontSize: 18 }}>
              {isInActiveRoom
                ? `Uscire dalla stanza attuale ed entrare in quella di ${pendingDeepLink.nick}?`
                : `Entrare nella stanza di ${pendingDeepLink.nick}?`}
            </h2>
            <p style={{ margin: 0, fontSize: 13, opacity: 0.82 }}>
              Il link contiene l&apos;invito cifrato della stanza Watch Party. Conferma solo se proviene da un amico fidato.
            </p>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="sc-btn-secondary" onClick={() => setPendingDeepLink(null)}>
                Annulla
              </button>
              <button
                type="button"
                className="sc-btn-primary"
                disabled={joinRoom.isPending || leaveRoom.isPending}
                onClick={async () => {
                  const target = pendingDeepLink;
                  setPendingDeepLink(null);
                  if (isInActiveRoom) {
                    try {
                      await leaveRoom.mutateAsync();
                    } catch {
                      // procedi comunque con il join della nuova stanza
                    }
                  }
                  joinRoom.mutate({
                    invite: target.invite,
                    nickname: settingsData?.settings?.watch_party_nickname || 'Partecipante',
                  });
                  navigate('/watch-party');
                }}
              >
                {isInActiveRoom ? 'Esci ed entra' : 'Entra'}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {wpModulePrompt ? (
        <div
          role="dialog"
          aria-modal="true"
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0,0,0,0.68)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 9998,
          }}
        >
          <div className="ft-card" style={{ padding: 24, maxWidth: 460, width: '92%', display: 'grid', gap: 14 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <img
                src={resolveModuleIcon(wpModulePrompt.source, false)}
                alt={wpModulePrompt.moduleName}
                style={{ width: 44, height: 44, borderRadius: 12, objectFit: 'contain' }}
              />
              <div>
                <h2 style={{ margin: 0, fontSize: 18 }}>
                  {wpModulePrompt.status === 'upgrade_core'
                    ? 'Aggiorna SCENA'
                    : `Installa il modulo ${wpModulePrompt.moduleName} per guardare`}
                </h2>
                <div style={{ fontSize: 12.5, opacity: 0.78, marginTop: 2 }}>
                  In riproduzione dal Leader: {wpModulePrompt.title}
                </div>
              </div>
            </div>
            <p style={{ margin: 0, fontSize: 13.5, lineHeight: 1.45, opacity: 0.9 }}>
              {wpModulePrompt.reason}
              {' '}Resterai comunque connesso alla stanza Watch Party.
            </p>
            {wpInstallError ? (
              <div
                role="alert"
                style={{
                  padding: '8px 12px',
                  borderRadius: 10,
                  background: 'rgba(239,68,68,0.14)',
                  border: '1px solid rgba(239,68,68,0.4)',
                  fontSize: 12.5,
                }}
              >
                {wpInstallError}
              </div>
            ) : null}
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="sc-btn-secondary"
                onClick={() => {
                  setWpModulePrompt(null);
                  setWpInstallError(null);
                }}
              >
                Resta nella stanza
              </button>
              {wpModulePrompt.status === 'upgrade_core' ? (
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => {
                    setWpModulePrompt(null);
                    navigate('/settings');
                  }}
                >
                  Aggiorna SCENA
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={() => {
                      setWpModulePrompt(null);
                      navigate('/store');
                    }}
                  >
                    Apri Store
                  </button>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={installModule.isPending}
                    onClick={async () => {
                      const prompt = wpModulePrompt;
                      setWpInstallError(null);
                      try {
                        await installModule.mutateAsync(prompt.source);
                        setWpModulePrompt(null);
                        navigate(prompt.playerUrl);
                      } catch (err) {
                        setWpInstallError(
                          err instanceof Error
                            ? err.message
                            : `Impossibile installare il modulo ${prompt.moduleName}.`,
                        );
                      }
                    }}
                  >
                    {installModule.isPending ? 'Installazione…' : 'Installa'}
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      ) : null}
    </AppShell>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <HashRouter>
        <ScenaWorkspace />
      </HashRouter>
    </QueryClientProvider>
  );
}
```

## FILE: src/main.tsx
```tsx
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@/shared/styles/tokens.css';
import '@/shared/styles/global.css';
import { App } from './App';

const rootEl = document.getElementById('root');
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <App />
    </StrictMode>
  );
}
```

## FILE: src/modules/anime/hooks/animeKeys.ts
```typescript
export const animeKeys = {
  all: ['anime'] as const,
  home: () => [...animeKeys.all, 'home'] as const,
  genres: () => [...animeKeys.all, 'genres'] as const,
  filters: () => [...animeKeys.all, 'filters'] as const,
  search: (query: string) => [...animeKeys.all, 'search', query] as const,
  archive: (filters: Record<string, string | number | undefined>) => [...animeKeys.all, 'archive', filters] as const,
  calendar: (weekOffset = 0) => [...animeKeys.all, 'calendar', weekOffset] as const,
  detail: (slug: string) => [...animeKeys.all, 'detail', slug] as const,
  episodes: (slug: string) => [...animeKeys.all, 'episodes', slug] as const,
} as const;
```

## FILE: src/modules/anime/hooks/useAnime.ts
```typescript
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { animeKeys } from './animeKeys';

export interface IAnimeArchiveFilters {
  query?: string;
  status?: string;
  genre?: string;
  studio?: string;
  letter?: string;
  format?: string;
  season?: string;
  year?: string;
  lang?: string;
  sort?: string;
}

export function useAnimeHome(enabled = true) {
  return useQuery({
    queryKey: [...animeKeys.home(), 'single'],
    queryFn: () => scenaClient.getAnimeHome(1),
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: animeKeys.search(q),
    queryFn: () => scenaClient.searchAnime(q),
    enabled: Boolean(q),
    staleTime: 120_000,
  });
}

export function useAnimeHomeInfinite(enabled = true) {
  return useInfiniteQuery({
    queryKey: animeKeys.home(),
    queryFn: ({ pageParam }) => scenaClient.getAnimeHome(pageParam),
    initialPageParam: 1,
    getNextPageParam: (lastPage, allPages) => {
      const more = lastPage.latest_has_more ?? lastPage.recent_has_more ?? (lastPage.latest_episodes.length >= 12 || lastPage.recently_added.length >= 12);
      return more ? allPages.length + 1 : undefined;
    },
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeGenres() {
  return useQuery({
    queryKey: animeKeys.genres(),
    queryFn: () => scenaClient.getAnimeGenres(),
    staleTime: 600_000,
  });
}

export function useAnimeFilters(enabled = true) {
  return useQuery({
    queryKey: animeKeys.filters(),
    queryFn: () => scenaClient.getAnimeFilters(false),
    enabled,
    staleTime: 180_000,
    refetchOnWindowFocus: true,
  });
}

export function useAnimeArchiveInfinite(filters: IAnimeArchiveFilters, enabled = true) {
  return useInfiniteQuery({
    queryKey: animeKeys.archive(filters as Record<string, string | number | undefined>),
    queryFn: ({ pageParam }) => scenaClient.getAnimeArchive({ ...filters, page: pageParam }),
    initialPageParam: 1,
    getNextPageParam: (lastPage, allPages) => {
      const more = lastPage.has_more ?? lastPage.results.length >= 12;
      return more ? allPages.length + 1 : undefined;
    },
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeDetail(slug: string) {
  return useQuery({
    queryKey: animeKeys.detail(slug),
    queryFn: () => scenaClient.getAnimeDetail(slug),
    enabled: Boolean(slug),
    staleTime: 300_000,
  });
}

export function useAnimeEpisodes(slug: string) {
  return useQuery({
    queryKey: animeKeys.episodes(slug),
    queryFn: () => scenaClient.getAnimeEpisodes(slug),
    enabled: Boolean(slug),
    staleTime: 300_000,
  });
}

export function useAnimeCalendar(enabled = true, weekOffset = 0) {
  return useQuery({
    queryKey: animeKeys.calendar(weekOffset),
    queryFn: () => scenaClient.getAnimeCalendar(weekOffset),
    enabled,
    staleTime: 180_000,
  });
}
```

## FILE: src/modules/anime/index.ts
```typescript
export { AnimePage } from './pages/anime-catalog';
export { AnimeDetailPage } from './pages/anime-detail';
export { animeKeys } from './hooks/animeKeys';
export {
  useAnimeArchiveInfinite,
  useAnimeCalendar,
  useAnimeDetail,
  useAnimeEpisodes,
  useAnimeFilters,
  useAnimeGenres,
  useAnimeHome,
  useAnimeHomeInfinite,
  useAnimeSearch,
} from './hooks/useAnime';
```

## FILE: src/modules/anime/pages/anime-catalog/anime-catalog.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 18px;
  width: 100%;
}

.headerRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.filterControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.pills {
  display: inline-flex;
  gap: 4px;
}

.chip {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 500;
}

.chip:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.chipActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 14px;
  justify-content: center;
}

.listaPanel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px;
  border-radius: 8px;
  background-color: var(--bg-color);
  border: 1px solid var(--border-subtle-color);
}

.listaTopRow {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.listaTitle {
  font-size: 28px;
  font-weight: 800;
  letter-spacing: -0.02em;
  line-height: 1.15;
  color: var(--primary-text-color);
  margin: 0;
}

.listaCount {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.listaTopActions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.spin {
  animation: scSpin 0.9s linear infinite;
}

@keyframes scSpin {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}

.listaSearchRow {
  display: flex;
  align-items: stretch;
  gap: 8px;
}

.listaSearchInputWrap {
  position: relative;
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
}

.listaSearchInput {
  width: 100%;
  height: 40px;
  padding: 0 34px 0 12px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 13px;
  outline: none;
}

.listaSearchInput:focus {
  border-color: #63c76a;
}

.listaSearchInput::placeholder {
  color: var(--tertiary-text-color);
}

.listaSearchClear {
  position: absolute;
  right: 8px;
  width: 24px;
  height: 24px;
  border: none;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 4px;
  cursor: pointer;
}

.listaSearchClear:hover {
  color: var(--primary-text-color);
  background-color: var(--search-bar-color);
}

.listaSearchBtn {
  height: 40px;
  padding: 0 20px;
  border-radius: 6px;
  border: none;
  background-color: #63c76a;
  color: #0e1a10;
  font-size: 13px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  flex-shrink: 0;
}

.listaSearchBtn:hover {
  background-color: #53b85a;
}

.listaSelectGrid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}

@media (max-width: 960px) {
  .listaSelectGrid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .listaSelectGrid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.listaField {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.listaFieldLabel {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--tertiary-text-color);
}

.listaSelect {
  height: 38px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 13px;
  outline: none;
}

.listaSelect:focus {
  border-color: #63c76a;
}

.letterBlock {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.letterBar {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.letterBtn {
  min-width: 30px;
  height: 30px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.letterBtn:hover {
  border-color: #63c76a;
  color: var(--primary-text-color);
}

.letterBtnActive {
  background-color: #63c76a;
  border-color: #63c76a;
  color: #0e1a10;
  font-weight: 700;
}

.facetColumns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

@media (max-width: 780px) {
  .facetColumns {
    grid-template-columns: 1fr;
  }
}

.facetBox {
  display: flex;
  flex-direction: column;
  border-radius: 8px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  overflow: hidden;
}

.facetHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border-subtle-color);
}

.facetTitle {
  font-size: 14px;
  font-weight: 700;
  color: var(--primary-text-color);
}

.facetClearLink {
  border: none;
  background: transparent;
  color: #63c76a;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  padding: 2px 4px;
}

.facetClearLink:hover {
  text-decoration: underline;
}

.facetSearchWrap {
  padding: 10px 12px 8px;
}

.facetSearchInput {
  width: 100%;
  height: 34px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
  outline: none;
}

.facetSearchInput:focus {
  border-color: #63c76a;
}

.facetSearchInput::placeholder {
  color: var(--tertiary-text-color);
}

.facetScrollList {
  display: flex;
  flex-direction: column;
  max-height: 248px;
  overflow-y: auto;
  padding: 2px 6px 8px;
}

.facetRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 8px;
  border-radius: 5px;
  color: var(--secondary-text-color);
  font-size: 13px;
  cursor: pointer;
  user-select: none;
}

.facetRow:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.facetRowActive {
  background-color: rgba(99, 199, 106, 0.14);
  color: var(--primary-text-color);
}

.facetStudioBtn {
  width: 100%;
  border: none;
  background: transparent;
  text-align: left;
}

.facetRowLeft {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.facetCheckbox {
  width: 15px;
  height: 15px;
  accent-color: #63c76a;
  cursor: pointer;
  flex-shrink: 0;
}

.facetName {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.facetCount {
  padding: 2px 7px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  color: var(--tertiary-text-color);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.facetRowActive .facetCount {
  background-color: rgba(99, 199, 106, 0.25);
  color: #8ce092;
}

.facetEmpty {
  padding: 14px 10px;
  margin: 0;
  font-size: 12px;
  color: var(--tertiary-text-color);
  text-align: center;
}

.sectionHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.sectionTitle {
  font-size: 23px;
  font-weight: 700;
  letter-spacing: -0.015em;
  line-height: 1.25;
  color: var(--primary-text-color);
  margin: 0;
}

.loadMoreWrap {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 10px 0 4px;
}

.loadMoreMeta {
  font-size: 12px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.select {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.calendarGrid {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.calTopBar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.calTitleGroup {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.weekSwitcher {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.weekArrowBtn {
  width: 32px;
  height: 32px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.weekArrowBtn:hover {
  border-color: var(--accent-fg);
  background-color: var(--side-nav-hover-color);
}

.weekRangeLabel {
  min-width: 132px;
  text-align: center;
  font-size: 14px;
  font-weight: 700;
  color: var(--primary-text-color);
  font-variant-numeric: tabular-nums;
}

.calBoard {
  display: grid;
  grid-template-columns: repeat(7, minmax(170px, 1fr));
  gap: 10px;
  overflow-x: auto;
  padding-bottom: 6px;
}

.calColumn {
  display: flex;
  flex-direction: column;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 8px;
  overflow: hidden;
  min-height: 460px;
  max-height: 74vh;
}

.calColumnToday {
  border-color: #2e7d32;
}

.calColHead {
  display: flex;
  align-items: baseline;
  justify-content: center;
  gap: 6px;
  padding: 10px 8px;
  background-color: var(--search-bar-color);
  border-bottom: 1px solid var(--border-subtle-color);
}

.calColHeadToday {
  background-color: rgba(46, 125, 50, 0.22);
  border-bottom-color: #2e7d32;
}

.calColDayName {
  font-size: 16px;
  font-weight: 800;
  color: var(--primary-text-color);
}

.calColHeadToday .calColDayName {
  color: #81c784;
}

.calColDayNum {
  font-size: 14px;
  font-weight: 600;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.calColBody {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px;
  overflow-y: auto;
  flex: 1;
}

.calEmptyCol {
  font-size: 12px;
  color: var(--tertiary-text-color);
  text-align: center;
  padding: 16px 6px;
}

.calCompactCard {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 7px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--bg-color);
  text-align: left;
  color: var(--primary-text-color);
}

.calCompactCard:hover {
  border-color: var(--accent-fg);
}

.calCompactMain {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  min-width: 0;
}

.calCompactThumb {
  width: 44px;
  height: 62px;
  border-radius: 4px;
  object-fit: cover;
  background-color: var(--search-bar-color);
  flex-shrink: 0;
}

.calCompactInfo {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  flex: 1;
}

.calCompactTitle {
  font-size: 12px;
  font-weight: 600;
  line-height: 1.25;
  color: var(--primary-text-color);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.calCompactTime {
  font-size: 12px;
  font-weight: 700;
  color: #f59e0b;
  font-variant-numeric: tabular-nums;
}

.calCompactLang {
  display: inline-block;
  align-self: flex-start;
  padding: 1px 5px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  font-size: 10px;
  font-weight: 600;
}

.calHiatusBadge {
  display: block;
  padding: 3px 6px;
  border-radius: 4px;
  background-color: rgba(245, 158, 11, 0.18);
  border: 1px solid rgba(245, 158, 11, 0.45);
  color: #fbbf24;
  font-size: 11px;
  font-weight: 600;
  text-align: center;
}

.calDayNav {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.calendarDaySection {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border-subtle-color);
}

.calendarDayHeader {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 24px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--primary-text-color);
  margin: 0;
}

.calendarDayAccent {
  width: 4px;
  height: 24px;
  border-radius: 2px;
  background-color: var(--primary-color);
  flex-shrink: 0;
}

.calendarDayAccentToday {
  background-color: #4caf50;
}

.todayPill {
  padding: 3px 8px;
  border-radius: 5px;
  background-color: #2e7d32;
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.05em;
}

.dayCount {
  font-size: 13px;
  color: var(--tertiary-text-color);
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.calCardWrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.calTimeBanner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 6px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
}

.calTimeValue {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  font-weight: 700;
  color: var(--accent-fg);
  font-variant-numeric: tabular-nums;
}

.calEpPill {
  padding: 1px 6px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
```

## FILE: src/modules/anime/pages/anime-catalog/anime-catalog.tsx
```tsx
import { type FormEvent, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Columns3,
  LayoutGrid,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { PosterCard } from '@/shared/components/PosterCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { WatchHistorySection } from '@/shared/components/WatchHistorySection';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { IAnimeFilterFacet, IAnimeItem, IAnimeLatestEpisode } from '@/shared/types/scena.types';
import { animeKeys } from '../../hooks/animeKeys';
import {
  type IAnimeArchiveFilters,
  useAnimeArchiveInfinite,
  useAnimeCalendar,
  useAnimeFilters,
  useAnimeHomeInfinite,
} from '../../hooks/useAnime';
import styles from './anime-catalog.module.css';

type AnimeLangFilter = 'all' | 'SUB_ITA' | 'DUB_ITA';
type AnimeTab = 'home' | 'latest' | 'ongoing' | 'popular' | 'archive' | 'calendar' | 'history';

// Fallback offline esatto dei 39 generi AnimeUnion (usato SOLO se /api/v1/anime/filters non è ancora pronto)
const FALLBACK_GENRES_39: IAnimeFilterFacet[] = [
  'Arti Marziali', 'Avventura', 'Azione', 'Bambini', 'Commedia', 'Demoni', 'Drammatico',
  'Ecchi', 'Fantasy', 'Gioco', 'Harem', 'Horror', 'Isekai', 'Josei', 'Magia', 'Mecha',
  'Militare', 'Mistero', 'Musica', 'Parodia', 'Poliziesco', 'Psicologico', 'Samurai',
  'Sci-Fi', 'Scolastico', 'Seinen', 'Sentimentale', 'Shoujo', 'Shoujo Ai', 'Shounen',
  'Shounen Ai', 'Slice of Life', 'Soprannaturale', 'Spazio', 'Sport', 'Storico',
  'Superpoteri', 'Thriller', 'Vampiri',
].map((label) => ({
  id: label,
  slug: label.toLowerCase().replace(/\s+/g, '-'),
  name: label,
  label,
  count: 0,
}));

const INITIAL_LETTERS = [
  '#', 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M',
  'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z',
] as const;

const TYPE_LABELS_IT: Record<string, string> = {
  TV: 'TV',
  MOVIE: 'Film',
  OVA: 'OVA',
  ONA: 'ONA',
  SPECIAL: 'Speciale',
  TV_SHORT: 'TV Corto',
  MUSIC: 'Musica',
};

function formatTypeLabel(code: string): string {
  return TYPE_LABELS_IT[code.toUpperCase()] || code;
}

function formatLangBadge(langs: string[] | undefined, fallback = 'SUB ITA'): string {
  if (!langs || langs.length === 0) return fallback;
  const upper = langs.map((l) => String(l).toUpperCase());
  const hasD = upper.some((l) => l.includes('DUB') || l === 'ITA');
  const hasS = upper.some((l) => l.includes('SUB'));
  if (hasD && hasS) return 'SUB/DUB';
  if (hasD) return 'DUB ITA';
  return 'SUB ITA';
}

function hasDub(langs: string[] | undefined): boolean {
  return (langs || []).some((l) => {
    const u = String(l).toUpperCase();
    return u.includes('DUB') || u === 'ITA';
  });
}

function buildAnimeMeta(an: IAnimeItem, episodePrefix?: string): string {
  const parts: string[] = [];
  if (episodePrefix) parts.push(episodePrefix);
  if (an.format) parts.push(an.format);
  if (an.year) parts.push(String(an.year));
  if (!episodePrefix && an.episode_count > 0) parts.push(`${an.episode_count} ep.`);
  return parts.join(' · ') || 'Anime';
}

function buildAnimeSubMeta(an: IAnimeItem): string {
  if (an.genres && an.genres.length > 0) {
    return an.genres.slice(0, 3).join(', ');
  }
  return an.season ? `${an.season}${an.duration ? ` · ${an.duration}m` : ''}` : '';
}

function dedupeAnime(items: IAnimeItem[]): IAnimeItem[] {
  const seen = new Set<string>();
  const out: IAnimeItem[] = [];
  for (const it of items) {
    const key = it.slug || it.id;
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push(it);
  }
  return out;
}

export function AnimePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const [activeTab, setActiveTab] = useState<AnimeTab>('home');
  const [langFilter, setLangFilter] = useState<AnimeLangFilter>('all');
  const [selectedCalDay, setSelectedCalDay] = useState<string>('all');
  const [calendarWeekOffset, setCalendarWeekOffset] = useState(0);
  const [calendarLayout, setCalendarLayout] = useState<'grid' | 'columns'>('columns');

  // Sistema filtri completo "Lista Anime" stile AnimeUnion (collegato live all'archivio)
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [localQueryInput, setLocalQueryInput] = useState('');
  const [localCommittedQuery, setLocalCommittedQuery] = useState('');
  const [selectedGenres, setSelectedGenres] = useState<string[]>([]);
  const [selectedStudio, setSelectedStudio] = useState('');
  const [archLetter, setArchLetter] = useState('');
  const [archStatus, setArchStatus] = useState('');
  const [archFormat, setArchFormat] = useState('');
  const [archSeason, setArchSeason] = useState('');
  const [archYear, setArchYear] = useState('');
  const [archSort, setArchSort] = useState('popularity');
  const [genreSearch, setGenreSearch] = useState('');
  const [studioSearch, setStudioSearch] = useState('');
  const [refreshingArchive, setRefreshingArchive] = useState(false);

  const effectiveSearchQuery = (localCommittedQuery || committedSearch || '').trim();
  const isSearching = Boolean(effectiveSearchQuery);

  const activeFilterCount =
    selectedGenres.length +
    (selectedStudio ? 1 : 0) +
    (archLetter ? 1 : 0) +
    (archStatus ? 1 : 0) +
    (archFormat ? 1 : 0) +
    (archSeason ? 1 : 0) +
    (archYear ? 1 : 0) +
    (localCommittedQuery ? 1 : 0) +
    (langFilter !== 'all' ? 1 : 0) +
    (archSort !== 'popularity' ? 1 : 0);

  // Se l'utente applica filtri specifici o è su In corso / Lista Anime / Ricerca, usa il catalogo filtrato paginato
  const hasExplicitArchiveFilters =
    selectedGenres.length > 0 ||
    Boolean(selectedStudio) ||
    Boolean(archLetter) ||
    Boolean(archStatus) ||
    Boolean(archFormat) ||
    Boolean(archSeason) ||
    Boolean(archYear) ||
    Boolean(localCommittedQuery) ||
    archSort !== 'popularity';

  const useCatalogArchiveMode =
    isSearching ||
    activeTab === 'archive' ||
    activeTab === 'ongoing' ||
    (hasExplicitArchiveFilters && activeTab !== 'calendar' && activeTab !== 'history');

  const effectiveFilters = useMemo<IAnimeArchiveFilters>(() => {
    const status =
      activeTab === 'ongoing' && !archStatus
        ? 'RELEASING'
        : archStatus;
    const sort =
      activeTab === 'popular' && archSort === 'popularity'
        ? 'views'
        : archSort || 'popularity';
    return {
      query: effectiveSearchQuery || undefined,
      status: status || undefined,
      genre: selectedGenres.length > 0 ? selectedGenres.join(',') : undefined,
      studio: selectedStudio || undefined,
      letter: archLetter || undefined,
      format: archFormat || undefined,
      season: archSeason || undefined,
      year: archYear || undefined,
      lang: langFilter === 'all' ? undefined : langFilter,
      sort: sort || undefined,
    };
  }, [
    activeTab,
    archStatus,
    archSort,
    effectiveSearchQuery,
    selectedGenres,
    selectedStudio,
    archLetter,
    archFormat,
    archSeason,
    archYear,
    langFilter,
  ]);

  const filtersQuery = useAnimeFilters(true);
  const availableGenres: IAnimeFilterFacet[] = useMemo(() => {
    if (filtersQuery.data?.genres && filtersQuery.data.genres.length > 0) {
      return filtersQuery.data.genres;
    }
    return FALLBACK_GENRES_39;
  }, [filtersQuery.data?.genres]);

  const availableStudios: IAnimeFilterFacet[] = useMemo(
    () => filtersQuery.data?.studios || [],
    [filtersQuery.data?.studios]
  );

  const filteredGenres = useMemo(() => {
    const q = genreSearch.trim().toLowerCase();
    if (!q) return availableGenres;
    return availableGenres.filter(
      (g) => g.label.toLowerCase().includes(q) || g.name.toLowerCase().includes(q)
    );
  }, [availableGenres, genreSearch]);

  const filteredStudios = useMemo(() => {
    const q = studioSearch.trim().toLowerCase();
    if (!q) return availableStudios;
    return availableStudios.filter(
      (s) => s.label.toLowerCase().includes(q) || s.name.toLowerCase().includes(q)
    );
  }, [availableStudios, studioSearch]);

  const homeQuery = useAnimeHomeInfinite(!useCatalogArchiveMode && activeTab !== 'calendar' && activeTab !== 'history');
  const archiveQuery = useAnimeArchiveInfinite(effectiveFilters, useCatalogArchiveMode);
  const calendarQuery = useAnimeCalendar(!isSearching && activeTab === 'calendar', calendarWeekOffset);
  const { data: animeHistoryData } = useWatchHistory('anime');

  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedMap = useMemo(
    () => new Map((bookmarksData?.items || []).map((b) => [b.id, b])),
    [bookmarksData?.items]
  );
  const savedIds = useMemo(() => new Set(savedMap.keys()), [savedMap]);

  const filterByLang = (list: IAnimeItem[]) => {
    if (langFilter === 'all') return list;
    return list.filter((an) => (langFilter === 'DUB_ITA' ? hasDub(an.languages) : !hasDub(an.languages)));
  };

  const allHomeLatest = useMemo(() => {
    const seen = new Set<string>();
    const out: IAnimeLatestEpisode[] = [];
    for (const page of homeQuery.data?.pages || []) {
      for (const ep of page.latest_episodes || []) {
        const k = `${ep.anime.slug}:${ep.episode_number}:${ep.episode_id}`;
        if (seen.has(k)) continue;
        seen.add(k);
        out.push(ep);
      }
    }
    if (langFilter === 'all') return out;
    return out.filter((ep) => {
      const isDub = ep.language.toUpperCase().includes('DUB');
      return langFilter === 'DUB_ITA' ? isDub : !isDub;
    });
  }, [homeQuery.data?.pages, langFilter]);

  const allHomeRecent = useMemo(() => {
    const flat = (homeQuery.data?.pages || []).flatMap((p) => p.recently_added || []);
    return filterByLang(dedupeAnime(flat));
  }, [homeQuery.data?.pages, langFilter]);

  const homePopular = useMemo(() => {
    const first = homeQuery.data?.pages?.[0]?.popular || [];
    return filterByLang(dedupeAnime(first));
  }, [homeQuery.data?.pages, langFilter]);

  const homeOngoing = useMemo(() => {
    const first = homeQuery.data?.pages?.[0]?.ongoing || [];
    return filterByLang(dedupeAnime(first));
  }, [homeQuery.data?.pages, langFilter]);

  const allArchiveItems = useMemo(() => {
    const flat = (archiveQuery.data?.pages || []).flatMap((p) => p.results || []);
    return filterByLang(dedupeAnime(flat));
  }, [archiveQuery.data?.pages, langFilter]);

  const archiveTotal = archiveQuery.data?.pages?.[0]?.total || 0;

  const ensureArchiveView = () => {
    if (activeTab === 'calendar') {
      setActiveTab('archive');
    }
  };

  const openAnime = (anime: IAnimeItem) => {
    navigate(`/anime/${encodeURIComponent(anime.slug)}`);
  };

  const toggleGenre = (label: string) => {
    ensureArchiveView();
    setSelectedGenres((prev) => (prev.includes(label) ? prev.filter((x) => x !== label) : [...prev, label]));
  };

  const toggleStudio = (label: string) => {
    ensureArchiveView();
    setSelectedStudio((prev) => (prev === label ? '' : label));
  };

  const toggleLetter = (ch: string) => {
    ensureArchiveView();
    setArchLetter((prev) => (prev === ch ? '' : ch));
  };

  const handleLocalSearchSubmit = (e: FormEvent) => {
    e.preventDefault();
    ensureArchiveView();
    setLocalCommittedQuery(localQueryInput.trim());
  };

  const handleRefreshArchive = async () => {
    if (refreshingArchive) return;
    setRefreshingArchive(true);
    try {
      const fresh = await scenaClient.getAnimeFilters(true);
      queryClient.setQueryData(animeKeys.filters(), fresh);
      await queryClient.invalidateQueries({ queryKey: animeKeys.all });
    } catch {
      await filtersQuery.refetch();
      await archiveQuery.refetch();
    } finally {
      setRefreshingArchive(false);
    }
  };

  const resetAllFilters = () => {
    setLocalQueryInput('');
    setLocalCommittedQuery('');
    setSelectedGenres([]);
    setSelectedStudio('');
    setArchLetter('');
    setArchStatus('');
    setArchFormat('');
    setArchSeason('');
    setArchYear('');
    setArchSort('popularity');
    setGenreSearch('');
    setStudioSearch('');
    setLangFilter('all');
    if (committedSearch) clearSearch();
  };

  const toggleBookmark = (anime: IAnimeItem, epCount = 0) => {
    const id = `anime:${anime.slug}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      const statusLow = (anime.status || '').toLowerCase();
      const isUpcoming = statusLow.includes('arrivo');
      upsert.mutate({
        id,
        source: 'anime',
        media_id: anime.slug,
        slug: anime.slug,
        title: anime.title,
        aspect: '2:3',
        cover_url: anime.cover_url,
        category: 'anime',
        known_episodes: epCount || anime.episode_count || 0,
        is_upcoming: isUpcoming,
        track_releases: statusLow.includes('corso') || isUpcoming,
        extra: { episodeNumber: 1, lang: 'SUB_ITA' },
      });
    }
  };

  const toggleTrackAnime = (anime: IAnimeItem, epCount = 0) => {
    const id = `anime:${anime.slug}`;
    const existing = savedMap.get(id);
    const statusLow = (anime.status || '').toLowerCase();
    const isUpcoming = statusLow.includes('arrivo');
    const currentlyTracking = Boolean(existing?.track_releases);
    upsert.mutate({
      id,
      source: 'anime',
      media_id: anime.slug,
      slug: anime.slug,
      title: anime.title,
      aspect: '2:3',
      cover_url: anime.cover_url,
      category: 'anime',
      known_episodes: epCount || anime.episode_count || existing?.known_episodes || 0,
      is_upcoming: isUpcoming,
      track_releases: !currentlyTracking,
      extra: { ...(existing?.extra || {}), episodeNumber: existing?.extra?.episodeNumber || 1, lang: 'SUB_ITA' },
    });
  };

  const renderAnimeCard = (an: IAnimeItem, keyPrefix: string, epPrefix?: string, badgeOverride?: string) => {
    const id = `anime:${an.slug}`;
    const statusLow = (an.status || '').toLowerCase();
    const isCompleted = statusLow.includes('complet');
    return (
      <PosterCard
        key={`${keyPrefix}-${an.slug}`}
        title={an.title}
        meta={buildAnimeMeta(an, epPrefix)}
        subMeta={buildAnimeSubMeta(an)}
        posterUrl={an.cover_url}
        statusBadge={an.status || undefined}
        badgeText={badgeOverride || formatLangBadge(an.languages)}
        scoreText={an.score ? `★ ${an.score}` : undefined}
        isBookmarked={savedIds.has(id)}
        isTracking={Boolean(savedMap.get(id)?.track_releases)}
        trackTitle={isCompleted ? 'Segui eventuali nuovi episodi in Bookmark' : 'Segui nuovi episodi in Bookmark'}
        onOpen={() => openAnime(an)}
        onToggleBookmark={() => toggleBookmark(an)}
        onToggleTrack={!isCompleted ? () => toggleTrackAnime(an) : undefined}
      />
    );
  };

  const renderLoadMoreButton = (
    hasNextPage: boolean | undefined,
    isFetchingNextPage: boolean,
    onLoadMore: () => void,
    shownCount: number,
    totalCount = 0
  ) => {
    if (!hasNextPage) return null;
    return (
      <div className={styles.loadMoreWrap}>
        <button
          type="button"
          className="sc-btn-secondary"
          style={{ height: 38, padding: '0 22px', fontSize: 13 }}
          onClick={onLoadMore}
          disabled={isFetchingNextPage}
        >
          <ChevronDown size={15} />
          {isFetchingNextPage ? 'Caricamento altri anime…' : 'Carica di più'}
        </button>
        <span className={styles.loadMoreMeta}>
          Mostrati {shownCount}
          {totalCount > shownCount ? ` di ${totalCount}` : ''}
        </span>
      </div>
    );
  };

  const activeQuery = useCatalogArchiveMode
    ? archiveQuery
    : activeTab === 'calendar'
      ? calendarQuery
      : homeQuery;

  const currentYear = new Date().getFullYear();
  const years = useMemo(() => {
    if (filtersQuery.data?.years && filtersQuery.data.years.length > 0) {
      return filtersQuery.data.years.map((y) => String(y));
    }
    return Array.from({ length: Math.max(45, currentYear - 1969) }, (_, i) => String(currentYear - i));
  }, [filtersQuery.data?.years, currentYear]);

  const availableTypes = useMemo(() => {
    if (filtersQuery.data?.types && filtersQuery.data.types.length > 0) {
      return filtersQuery.data.types;
    }
    return ['TV', 'MOVIE', 'OVA', 'ONA', 'SPECIAL', 'TV_SHORT', 'MUSIC'];
  }, [filtersQuery.data?.types]);

  const showFiltersPanel = filtersOpen;
  const liveTotalCount = useCatalogArchiveMode
    ? archiveTotal > 0
      ? archiveTotal
      : allArchiveItems.length
    : filtersQuery.data?.total_anime || 0;

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <h1>
          {isSearching
            ? `Anime · «${effectiveSearchQuery}»`
            : hasExplicitArchiveFilters && activeTab !== 'archive'
              ? 'Anime · Risultati filtrati'
              : 'Anime (AnimeUnion)'}
        </h1>

        <div className={styles.filterControls}>
          {!committedSearch ? (
            <div className={styles.pills} role="tablist" aria-label="Sezioni AnimeUnion">
              {(
                [
                  ['home', 'Home'],
                  ['latest', 'Ultimi episodi'],
                  ['ongoing', 'In corso'],
                  ['popular', 'Più visti oggi'],
                  ['archive', 'Lista Anime'],
                  ['calendar', 'Calendario'],
                  ['history', 'Cronologia'],
                ] as Array<[AnimeTab, string]>
              ).map(([tab, label]) => (
                <button
                  key={tab}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === tab}
                  className={`${styles.chip} ${activeTab === tab ? styles.chipActive : ''}`}
                  onClick={() => {
                    setActiveTab(tab);
                    if (tab === 'archive') setFiltersOpen(true);
                    else if (tab === 'history') setFiltersOpen(false);
                  }}
                >
                  {label}
                  {tab === 'history' && (animeHistoryData?.items?.length || 0) > 0
                    ? ` (${animeHistoryData?.items?.length})`
                    : ''}
                </button>
              ))}
            </div>
          ) : null}

          <button
            type="button"
            className={`${styles.chip} ${showFiltersPanel || activeFilterCount > 0 ? styles.chipActive : ''}`}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
            onClick={() => setFiltersOpen((v) => !v)}
            title="Apri/chiudi i filtri avanzati Lista Anime"
          >
            <SlidersHorizontal size={13} />
            <span>Filtri{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}</span>
          </button>

          <div className={styles.pills}>
            {(['all', 'SUB_ITA', 'DUB_ITA'] as const).map((lf) => (
              <button
                key={lf}
                type="button"
                className={`${styles.chip} ${langFilter === lf ? styles.chipActive : ''}`}
                onClick={() => setLangFilter(lf)}
              >
                {lf === 'all' ? 'Tutte' : lf === 'SUB_ITA' ? 'SUB ITA' : 'DUB ITA'}
              </button>
            ))}
          </div>

          {committedSearch ? (
            <button type="button" className="sc-btn-link" onClick={clearSearch}>
              Pulisci ricerca
            </button>
          ) : null}
        </div>
      </div>

      {/* Sistema Filtri completo "Lista Anime" stile AnimeUnion */}
      {showFiltersPanel ? (
        <section className={styles.listaPanel} aria-label="Lista Anime — Filtri avanzati">
          <div className={styles.listaTopRow}>
            <div>
              <h2 className={styles.listaTitle}>Lista Anime</h2>
              <p className={styles.listaCount}>
                {useCatalogArchiveMode && archiveQuery.isLoading
                  ? 'Caricamento risultati…'
                  : liveTotalCount > 0
                    ? `${liveTotalCount} risultati`
                    : 'Archivio live AnimeUnion'}
              </p>
            </div>

            <div className={styles.listaTopActions}>
              {activeFilterCount > 0 || isSearching ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  style={{ height: 32, padding: '0 10px', fontSize: 12 }}
                  onClick={resetAllFilters}
                >
                  <RotateCcw size={12} />
                  Resetta filtri
                </button>
              ) : null}
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 32, padding: '0 10px', fontSize: 12 }}
                onClick={() => void handleRefreshArchive()}
                disabled={refreshingArchive}
                title="Sincronizza subito generi, studi e titoli aggiornati dal sito"
              >
                <RefreshCw size={12} className={refreshingArchive ? styles.spin : ''} />
                {refreshingArchive ? 'Aggiornamento…' : 'Aggiorna archivio'}
              </button>
            </div>
          </div>

          {/* Barra ricerca titolo dedicata + tasto Cerca */}
          <form className={styles.listaSearchRow} onSubmit={handleLocalSearchSubmit}>
            <div className={styles.listaSearchInputWrap}>
              <input
                type="text"
                className={styles.listaSearchInput}
                value={localQueryInput}
                onChange={(e) => setLocalQueryInput(e.target.value)}
                placeholder="Cerca per titolo (italiano, inglese, romaji)..."
                aria-label="Cerca per titolo (italiano, inglese, romaji)"
              />
              {localQueryInput || localCommittedQuery ? (
                <button
                  type="button"
                  className={styles.listaSearchClear}
                  onClick={() => {
                    setLocalQueryInput('');
                    setLocalCommittedQuery('');
                  }}
                  aria-label="Pulisci titolo"
                  title="Pulisci titolo"
                >
                  <X size={14} />
                </button>
              ) : null}
            </div>
            <button type="submit" className={styles.listaSearchBtn}>
              <Search size={14} />
              <span>Cerca</span>
            </button>
          </form>

          {/* 5 dropdown etichettati: TIPO, STATO, STAGIONE, ANNO, ORDINA PER */}
          <div className={styles.listaSelectGrid}>
            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>TIPO</span>
              <select
                className={styles.listaSelect}
                value={archFormat}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchFormat(e.target.value);
                }}
              >
                <option value="">Tutti i tipi</option>
                {availableTypes.map((tp) => (
                  <option key={tp} value={tp}>
                    {formatTypeLabel(tp)}
                  </option>
                ))}
              </select>
            </label>

            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>STATO</span>
              <select
                className={styles.listaSelect}
                value={archStatus}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchStatus(e.target.value);
                }}
              >
                <option value="">Tutti gli stati</option>
                <option value="RELEASING">In corso</option>
                <option value="FINISHED">Completato</option>
                <option value="NOT_YET_RELEASED">In arrivo</option>
                <option value="HIATUS">In pausa</option>
              </select>
            </label>

            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>STAGIONE</span>
              <select
                className={styles.listaSelect}
                value={archSeason}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchSeason(e.target.value);
                }}
              >
                <option value="">Tutte le stagioni</option>
                <option value="WINTER">Inverno</option>
                <option value="SPRING">Primavera</option>
                <option value="SUMMER">Estate</option>
                <option value="FALL">Autunno</option>
              </select>
            </label>

            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>ANNO</span>
              <select
                className={styles.listaSelect}
                value={archYear}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchYear(e.target.value);
                }}
              >
                <option value="">Tutti gli anni</option>
                {years.map((y) => (
                  <option key={y} value={y}>
                    {y}
                  </option>
                ))}
              </select>
            </label>

            <label className={styles.listaField}>
              <span className={styles.listaFieldLabel}>ORDINA PER</span>
              <select
                className={styles.listaSelect}
                value={archSort}
                onChange={(e) => {
                  ensureArchiveView();
                  setArchSort(e.target.value);
                }}
              >
                <option value="popularity">Popolarità</option>
                <option value="views">Più visti</option>
                <option value="recent">Più recenti</option>
                <option value="score">Voto ↓</option>
                <option value="year_desc">Anno ↓</option>
                <option value="title">Titolo A–Z</option>
              </select>
            </label>
          </div>

          {/* INIZIALE DEL TITOLO (#, A..Z) */}
          <div className={styles.letterBlock}>
            <span className={styles.listaFieldLabel}>INIZIALE DEL TITOLO</span>
            <div className={styles.letterBar} role="group" aria-label="Iniziale del titolo">
              {INITIAL_LETTERS.map((ch) => {
                const active = archLetter === ch;
                return (
                  <button
                    key={ch}
                    type="button"
                    aria-pressed={active}
                    className={`${styles.letterBtn} ${active ? styles.letterBtnActive : ''}`}
                    onClick={() => toggleLetter(ch)}
                  >
                    {ch}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Due pannelli affiancati: Generi (39 live) & Studio (live con conteggi) */}
          <div className={styles.facetColumns}>
            <div className={styles.facetBox}>
              <div className={styles.facetHeader}>
                <span className={styles.facetTitle}>Generi</span>
                {selectedGenres.length > 0 ? (
                  <button
                    type="button"
                    className={styles.facetClearLink}
                    onClick={() => setSelectedGenres([])}
                  >
                    {selectedGenres.length} selezionati · Pulisci
                  </button>
                ) : null}
              </div>

              <div className={styles.facetSearchWrap}>
                <input
                  type="text"
                  className={styles.facetSearchInput}
                  value={genreSearch}
                  onChange={(e) => setGenreSearch(e.target.value)}
                  placeholder={`Cerca tra ${availableGenres.length} generi...`}
                  aria-label="Cerca tra i generi"
                />
              </div>

              <div className={styles.facetScrollList} role="group" aria-label="Elenco generi">
                {filteredGenres.length === 0 ? (
                  <p className={styles.facetEmpty}>Nessun genere trovato.</p>
                ) : (
                  filteredGenres.map((g) => {
                    const checked = selectedGenres.includes(g.label);
                    return (
                      <label
                        key={g.id || g.label}
                        className={`${styles.facetRow} ${checked ? styles.facetRowActive : ''}`}
                      >
                        <span className={styles.facetRowLeft}>
                          <input
                            type="checkbox"
                            className={styles.facetCheckbox}
                            checked={checked}
                            onChange={() => toggleGenre(g.label)}
                          />
                          <span className={styles.facetName}>{g.label}</span>
                        </span>
                        {g.count > 0 ? (
                          <span className={styles.facetCount}>{g.count}</span>
                        ) : null}
                      </label>
                    );
                  })
                )}
              </div>
            </div>

            <div className={styles.facetBox}>
              <div className={styles.facetHeader}>
                <span className={styles.facetTitle}>Studio</span>
                {selectedStudio ? (
                  <button
                    type="button"
                    className={styles.facetClearLink}
                    onClick={() => setSelectedStudio('')}
                  >
                    {selectedStudio} ×
                  </button>
                ) : null}
              </div>

              <div className={styles.facetSearchWrap}>
                <input
                  type="text"
                  className={styles.facetSearchInput}
                  value={studioSearch}
                  onChange={(e) => setStudioSearch(e.target.value)}
                  placeholder={
                    filtersQuery.isLoading && availableStudios.length === 0
                      ? 'Caricamento studi...'
                      : `Cerca tra ${availableStudios.length} studi...`
                  }
                  aria-label="Cerca tra gli studi"
                />
              </div>

              <div className={styles.facetScrollList} role="listbox" aria-label="Elenco studi">
                {filtersQuery.isLoading && availableStudios.length === 0 ? (
                  <p className={styles.facetEmpty}>Caricamento elenco studi live…</p>
                ) : filteredStudios.length === 0 ? (
                  <p className={styles.facetEmpty}>
                    {availableStudios.length === 0
                      ? 'Nessuno studio disponibile al momento. Premi «Aggiorna archivio».'
                      : 'Nessuno studio trovato.'}
                  </p>
                ) : (
                  filteredStudios.map((st) => {
                    const selected = selectedStudio === st.label;
                    return (
                      <button
                        key={st.id || st.label}
                        type="button"
                        role="option"
                        aria-selected={selected}
                        className={`${styles.facetRow} ${styles.facetStudioBtn} ${selected ? styles.facetRowActive : ''}`}
                        onClick={() => toggleStudio(st.label)}
                      >
                        <span className={styles.facetName}>{st.label}</span>
                        {st.count > 0 ? (
                          <span className={styles.facetCount}>{st.count}</span>
                        ) : null}
                      </button>
                    );
                  })
                )}
              </div>
            </div>
          </div>
        </section>
      ) : null}

      {!isSearching && activeTab === 'history' ? (
        <WatchHistorySection
          source="anime"
          title="Cronologia episodi Anime"
          aspect="2:3"
          emptyDetail="Ogni episodio anime che guarderai verrà salvato qui così potrai riprenderlo dal punto esatto."
        />
      ) : activeQuery.error ? (
        <ErrorCard
          variant="domain_unreachable"
          title="AnimeUnion non raggiungibile"
          detail={activeQuery.error instanceof Error ? activeQuery.error.message : 'Servizio temporaneamente non disponibile.'}
          urlHint="https://animeunion.tv"
          primaryLabel="Riprova"
          onPrimary={() => activeQuery.refetch()}
        />
      ) : activeQuery.isLoading ? (
        <SkeletonGrid variant="poster" count={14} />
      ) : useCatalogArchiveMode ? (
        allArchiveItems.length === 0 ? (
          <ErrorCard
            variant="empty"
            title={isSearching ? `Nessun risultato per «${effectiveSearchQuery}»` : 'Nessun anime trovato con questi filtri'}
            detail="Prova a rimuovere uno o più generi, lo studio o l'iniziale selezionata."
            primaryLabel="Resetta filtri"
            onPrimary={resetAllFilters}
          />
        ) : (
          <>
            <div className={styles.grid}>
              {allArchiveItems.map((an) => renderAnimeCard(an, 'cat'))}
            </div>
            {renderLoadMoreButton(
              archiveQuery.hasNextPage,
              archiveQuery.isFetchingNextPage,
              () => void archiveQuery.fetchNextPage(),
              allArchiveItems.length,
              archiveTotal
            )}
          </>
        )
      ) : activeTab === 'calendar' ? (
        <div className={styles.calendarGrid}>
          <div className={styles.calTopBar}>
            <div className={styles.calTitleGroup}>
              <h2 className={styles.sectionTitle}>Calendario Uscite</h2>
              <div className={styles.pills} role="group" aria-label="Vista calendario">
                <button
                  type="button"
                  className={`${styles.chip} ${calendarLayout === 'columns' ? styles.chipActive : ''}`}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  onClick={() => setCalendarLayout('columns')}
                  title="Vista 7 colonne come su AnimeUnion"
                >
                  <Columns3 size={13} />
                  <span>7 colonne</span>
                </button>
                <button
                  type="button"
                  className={`${styles.chip} ${calendarLayout === 'grid' ? styles.chipActive : ''}`}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  onClick={() => setCalendarLayout('grid')}
                  title="Vista griglia poster grandi"
                >
                  <LayoutGrid size={13} />
                  <span>Griglia</span>
                </button>
              </div>
            </div>

            <div className={styles.weekSwitcher}>
              {calendarWeekOffset !== 0 ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  style={{ height: 32, padding: '0 10px', fontSize: 12 }}
                  onClick={() => setCalendarWeekOffset(0)}
                >
                  Questa settimana
                </button>
              ) : null}
              <button
                type="button"
                className={styles.weekArrowBtn}
                onClick={() => setCalendarWeekOffset((w) => Math.max(-12, w - 1))}
                aria-label="Settimana precedente"
                title="Settimana precedente"
              >
                <ChevronLeft size={16} />
              </button>
              <span className={styles.weekRangeLabel}>
                {calendarQuery.data?.week_label || 'Settimana corrente'}
              </span>
              <button
                type="button"
                className={styles.weekArrowBtn}
                onClick={() => setCalendarWeekOffset((w) => Math.min(12, w + 1))}
                aria-label="Settimana successiva"
                title="Settimana successiva"
              >
                <ChevronRight size={16} />
              </button>
            </div>
          </div>

          {calendarLayout === 'columns' ? (
            <div className={styles.calBoard}>
              {(calendarQuery.data?.days || []).map((dayObj) => {
                const filteredItems =
                  langFilter === 'all'
                    ? dayObj.items
                    : dayObj.items.filter((it) => {
                        const l = String(it.language || '').toUpperCase();
                        const isDub = l ? l.includes('DUB') || l === 'ITA' : hasDub(it.anime.languages);
                        return langFilter === 'DUB_ITA' ? isDub : !isDub;
                      });
                return (
                  <section
                    key={dayObj.day}
                    className={`${styles.calColumn} ${dayObj.is_today ? styles.calColumnToday : ''}`}
                  >
                    <header
                      className={`${styles.calColHead} ${dayObj.is_today ? styles.calColHeadToday : ''}`}
                    >
                      <span className={styles.calColDayName}>
                        {dayObj.day_short || dayObj.day.slice(0, 3)}
                      </span>
                      {dayObj.day_num ? (
                        <span className={styles.calColDayNum}>
                          {dayObj.day_num} {dayObj.month_short || ''}
                        </span>
                      ) : null}
                    </header>

                    <div className={styles.calColBody}>
                      {filteredItems.length === 0 ? (
                        <p className={styles.calEmptyCol}>Nessuna uscita</p>
                      ) : (
                        filteredItems.map((it, idx) => {
                          const clockMatch = String(it.air_time || '').match(/\b(\d{1,2}:\d{2})\b/);
                          const cleanTime = clockMatch ? clockMatch[1] : '';
                          const langLabel = it.language
                            ? it.language.includes('DUB') || it.language === 'ITA'
                              ? 'DUB ITA'
                              : 'SUB ITA'
                            : formatLangBadge(it.anime.languages);
                          return (
                            <button
                              key={`col-${dayObj.day}-${it.anime.slug}-${idx}`}
                              type="button"
                              className={styles.calCompactCard}
                              onClick={() => openAnime(it.anime)}
                              title={`${it.anime.title}${cleanTime ? ` · ${cleanTime}` : ''}`}
                            >
                              <div className={styles.calCompactMain}>
                                {it.anime.cover_url ? (
                                  <img
                                    className={styles.calCompactThumb}
                                    src={it.anime.cover_url}
                                    alt={it.anime.title}
                                    loading="lazy"
                                  />
                                ) : (
                                  <div className={styles.calCompactThumb} />
                                )}
                                <div className={styles.calCompactInfo}>
                                  <span className={styles.calCompactTitle}>{it.anime.title}</span>
                                  <span className={styles.calCompactTime}>
                                    {cleanTime || '--:--'}
                                    {it.next_episode ? ` · Ep ${it.next_episode}` : ''}
                                  </span>
                                  <span className={styles.calCompactLang}>{langLabel}</span>
                                </div>
                              </div>
                              {it.hiatus_note ? (
                                <span className={styles.calHiatusBadge}>{it.hiatus_note}</span>
                              ) : null}
                            </button>
                          );
                        })
                      )}
                    </div>
                  </section>
                );
              })}
            </div>
          ) : (
            <>
              <div className={styles.calDayNav} role="tablist" aria-label="Filtra giorno della settimana">
                <button
                  type="button"
                  role="tab"
                  aria-selected={selectedCalDay === 'all'}
                  className={`${styles.chip} ${selectedCalDay === 'all' ? styles.chipActive : ''}`}
                  onClick={() => setSelectedCalDay('all')}
                >
                  Tutta la settimana
                </button>
                {(calendarQuery.data?.days || []).map((d) => (
                  <button
                    key={d.day}
                    type="button"
                    role="tab"
                    aria-selected={selectedCalDay === d.day}
                    className={`${styles.chip} ${selectedCalDay === d.day ? styles.chipActive : ''}`}
                    onClick={() => setSelectedCalDay(d.day)}
                  >
                    {d.day_short || d.day} {d.day_num ? `${d.day_num}` : ''}
                    {d.is_today ? ' · Oggi' : ''} ({d.items.length})
                  </button>
                ))}
              </div>

              {(calendarQuery.data?.days || [])
                .filter((d) => selectedCalDay === 'all' || d.day === selectedCalDay)
                .map((dayObj) => {
                  const filteredItems =
                    langFilter === 'all'
                      ? dayObj.items
                      : dayObj.items.filter((it) => {
                          const l = String(it.language || '').toUpperCase();
                          const isDub = l ? l.includes('DUB') || l === 'ITA' : hasDub(it.anime.languages);
                          return langFilter === 'DUB_ITA' ? isDub : !isDub;
                        });
                  return (
                    <section key={dayObj.day} className={styles.calendarDaySection}>
                      <h2 className={styles.calendarDayHeader}>
                        <span
                          className={`${styles.calendarDayAccent} ${dayObj.is_today ? styles.calendarDayAccentToday : ''}`}
                          aria-hidden="true"
                        />
                        <span>
                          {dayObj.day}
                          {dayObj.day_num ? ` ${dayObj.day_num} ${dayObj.month_short || ''}` : ''}
                        </span>
                        {dayObj.is_today ? <span className={styles.todayPill}>OGGI</span> : null}
                        <span className={styles.dayCount}>
                          {filteredItems.length} {filteredItems.length === 1 ? 'uscita' : 'uscite'}
                        </span>
                      </h2>
                      {filteredItems.length === 0 ? (
                        <p style={{ fontSize: 13, color: 'var(--tertiary-text-color)' }}>
                          Nessuna uscita programmata.
                        </p>
                      ) : (
                        <div className={styles.grid}>
                          {filteredItems.map((it, idx) => {
                            const clockMatch = String(it.air_time || '').match(/\b(\d{1,2}:\d{2})\b/);
                            const cleanTime = clockMatch ? clockMatch[1] : '';
                            const langBadge = it.language
                              ? it.language.includes('DUB') || it.language === 'ITA'
                                ? 'DUB ITA'
                                : 'SUB ITA'
                              : undefined;
                            return (
                              <div
                                key={`cal-wrap-${dayObj.day}-${it.anime.slug}-${idx}`}
                                className={styles.calCardWrap}
                              >
                                <div className={styles.calTimeBanner}>
                                  <span className={styles.calTimeValue}>
                                    <Clock size={14} />
                                    {cleanTime || 'Orario N/D'}
                                  </span>
                                  {it.next_episode ? (
                                    <span className={styles.calEpPill}>Ep. {it.next_episode}</span>
                                  ) : null}
                                </div>
                                {it.hiatus_note ? (
                                  <span className={styles.calHiatusBadge}>{it.hiatus_note}</span>
                                ) : null}
                                {renderAnimeCard(
                                  it.anime,
                                  `cal-${dayObj.day}-${idx}`,
                                  it.next_episode ? `Ep. ${it.next_episode}` : undefined,
                                  langBadge
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </section>
                  );
                })}
            </>
          )}
        </div>
      ) : (
        <>
          {(activeTab === 'home' || activeTab === 'latest') && allHomeLatest.length > 0 ? (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}>Ultimi episodi</h2>
                {activeTab === 'home' ? (
                  <button type="button" className="sc-btn-link" onClick={() => setActiveTab('latest')}>
                    Esplora tutti →
                  </button>
                ) : null}
              </div>
              <div className={styles.grid}>
                {allHomeLatest.map((ep) => {
                  const langNorm = ep.language.toUpperCase().includes('DUB') ? 'DUB ITA' : 'SUB ITA';
                  return renderAnimeCard(
                    ep.anime,
                    `lat-${ep.episode_id}-${ep.episode_number}`,
                    `Episodio ${ep.episode_number}`,
                    langNorm
                  );
                })}
              </div>
              {renderLoadMoreButton(
                homeQuery.hasNextPage,
                homeQuery.isFetchingNextPage,
                () => void homeQuery.fetchNextPage(),
                allHomeLatest.length
              )}
            </section>
          ) : null}

          {activeTab === 'home' && homeOngoing.length > 0 ? (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}>In corso questa stagione</h2>
                <button type="button" className="sc-btn-link" onClick={() => setActiveTab('ongoing')}>
                  Vedi tutti →
                </button>
              </div>
              <div className={styles.grid}>
                {homeOngoing.slice(0, 12).map((an) => renderAnimeCard(an, 'home-ong'))}
              </div>
            </section>
          ) : null}

          {(activeTab === 'home' || activeTab === 'popular') && (homePopular.length > 0 || activeTab === 'popular') ? (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}>Più visti oggi</h2>
                {activeTab === 'home' ? (
                  <button type="button" className="sc-btn-link" onClick={() => setActiveTab('popular')}>
                    Vedi tutti →
                  </button>
                ) : null}
              </div>
              {homePopular.length === 0 ? (
                <ErrorCard
                  variant="empty"
                  title="Nessun anime tra i più visti oggi con questo filtro lingua"
                  detail="Prova a selezionare «Tutte» nei filtri lingua."
                  primaryLabel="Mostra tutte le lingue"
                  onPrimary={() => setLangFilter('all')}
                />
              ) : (
                <div className={styles.grid}>
                  {(activeTab === 'popular' ? homePopular : homePopular.slice(0, 12)).map((an) =>
                    renderAnimeCard(an, 'home-pop')
                  )}
                </div>
              )}
            </section>
          ) : null}

          {activeTab === 'home' && allHomeRecent.length > 0 ? (
            <section className={styles.section}>
              <h2 className={styles.sectionTitle}>Aggiunti di recente</h2>
              <div className={styles.grid}>
                {allHomeRecent.map((an) => renderAnimeCard(an, 'home-rec'))}
              </div>
              {renderLoadMoreButton(
                homeQuery.hasNextPage,
                homeQuery.isFetchingNextPage,
                () => void homeQuery.fetchNextPage(),
                allHomeRecent.length
              )}
            </section>
          ) : null}
        </>
      )}
    </div>
  );
}
```

## FILE: src/modules/anime/pages/anime-catalog/index.ts
```typescript
export { AnimePage } from './anime-catalog';
```

## FILE: src/modules/anime/pages/anime-catalog/README.md
```markdown
# Page: `anime-catalog`

- **Route:** `/anime`
- **Deps:** `useAnimeHome`, `useAnimeSearch`, `PosterCard`, `useBookmarks`, `buildPlayerUrl`
```

## FILE: src/modules/anime/pages/anime-detail/anime-detail.module.css
```css
.page { display: flex; flex-direction: column; gap: 22px; width: 100%; }
.hero {
  display: flex; gap: 20px; padding: 20px; border-radius: 10px;
  background-color: var(--card-bg-color); background-size: cover; background-position: center;
}
.cover { width: 190px; height: 285px; object-fit: cover; border-radius: 8px; flex-shrink: 0; }
.info { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.info h1 { margin: 0; }
.orig, .meta { margin: 0; color: var(--secondary-text-color); font-size: 13px; }
.synopsis { margin: 4px 0; font-size: 14px; line-height: 1.5; max-width: 820px; }
.tags { display: flex; flex-wrap: wrap; gap: 6px; }
.tag { padding: 2px 10px; border-radius: 999px; font-size: 12px; border: 1px solid var(--border-subtle-color); background: rgba(0,0,0,0.25); }
.airingTagRow { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 2px 0; }
.airingTag {
  display: inline-flex; align-items: center; gap: 7px; padding: 5px 11px; border-radius: 6px;
  font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums;
  border: 1px solid rgba(99, 199, 106, 0.45); background: rgba(99, 199, 106, 0.14); color: #8ce092;
}
.airingTagToday {
  border-color: rgba(245, 158, 11, 0.55); background: rgba(245, 158, 11, 0.16); color: #fbbf24;
}
.hiatusTag {
  display: inline-flex; align-items: center; padding: 5px 10px; border-radius: 6px;
  font-size: 12px; font-weight: 600;
  border: 1px solid rgba(245, 158, 11, 0.45); background: rgba(245, 158, 11, 0.14); color: #fbbf24;
}
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
.primaryBtn {
  display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 14px; border-radius: 6px;
  background: var(--primary-color); color: var(--primary-color-text); font-weight: 600; border: none;
}
.chip {
  display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 12px; border-radius: 6px;
  border: 1px solid var(--border-subtle-color); background: var(--card-bg-color);
  color: var(--secondary-text-color); font-size: 12px; font-weight: 500;
}
.chip:hover { border-color: var(--accent-fg); color: var(--primary-text-color); }
.chipActive { background: var(--primary-color); border-color: var(--primary-color); color: var(--primary-color-text); }
.section { display: flex; flex-direction: column; gap: 10px; }
.epGrid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 8px; }
.epBtn {
  display: flex; align-items: center; gap: 8px; padding: 8px 10px; text-align: left; border-radius: 6px;
  border: 1px solid var(--border-subtle-color); background: var(--card-bg-color); color: var(--primary-text-color);
}
.epBtn:hover { border-color: var(--accent-fg); }
.epBtn strong { min-width: 28px; }
.epBtn span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: var(--secondary-text-color); }
.epBtn em { font-size: 10px; opacity: 0.7; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); gap: 14px; }
@media (max-width: 720px) { .hero { flex-direction: column; } .cover { width: 140px; height: 210px; } }
```

## FILE: src/modules/anime/pages/anime-detail/anime-detail.tsx
```tsx
import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Bell, BellRing, Bookmark, CalendarClock, Film, Play, Search } from 'lucide-react';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { PosterCard } from '@/shared/components/PosterCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import type { IAnimeItem, IAnimeNextAiring } from '@/shared/types/scena.types';
import { useAnimeDetail, useAnimeEpisodes } from '../../hooks/useAnime';
import styles from './anime-detail.module.css';

type Lang = 'SUB_ITA' | 'DUB_ITA';

function formatNextAiringTag(nextAiring: IAnimeNextAiring | null | undefined, nowMs: number): string {
  if (!nextAiring || !nextAiring.airing_at) return '';
  const targetMs = nextAiring.airing_ts ? nextAiring.airing_ts * 1000 : Date.parse(nextAiring.airing_at);
  if (!Number.isFinite(targetMs)) return '';

  const diffSec = Math.round((targetMs - nowMs) / 1000);
  const epLabel = nextAiring.episode > 0 ? `Episodio ${nextAiring.episode}` : 'Prossimo episodio';

  if (diffSec <= 0) {
    if (diffSec >= -15 * 60) {
      return `${epLabel} in uscita ora (${nextAiring.air_time})`;
    }
    return '';
  }

  const nowDate = new Date(nowMs);
  const targetDate = new Date(targetMs);
  const isSameDay =
    nowDate.getFullYear() === targetDate.getFullYear() &&
    nowDate.getMonth() === targetDate.getMonth() &&
    nowDate.getDate() === targetDate.getDate();

  if (isSameDay) {
    const totalMin = Math.max(1, Math.ceil(diffSec / 60));
    const hours = Math.floor(totalMin / 60);
    const mins = totalMin % 60;
    if (hours >= 1) {
      const hPart = `${hours} ${hours === 1 ? 'ora' : 'ore'}`;
      const mPart = mins > 0 ? ` e ${mins} min` : '';
      return `${epLabel} in arrivo tra ${hPart}${mPart} (ore ${nextAiring.air_time})`;
    }
    return `${epLabel} in arrivo tra ${totalMin} ${totalMin === 1 ? 'minuto' : 'minuti'} (ore ${nextAiring.air_time})`;
  }

  return `${epLabel} in arrivo giorno ${nextAiring.date_it} ore ${nextAiring.air_time}`;
}

function extractYouTubeVideoId(rawUrl: string | undefined): string {
  const s = String(rawUrl || '').trim();
  if (!s) return '';
  if (/^[A-Za-z0-9_-]{11}$/.test(s)) return s;
  try {
    const u = new URL(s.startsWith('http') ? s : `https://${s}`);
    const host = u.hostname.replace(/^www\./, '').toLowerCase();
    if (host === 'youtu.be') {
      const id = u.pathname.replace(/^\/+/, '').split('/')[0];
      if (id && id.length >= 6) return id;
    }
    if (host.includes('youtube.com') || host.includes('youtube-nocookie.com')) {
      const v = u.searchParams.get('v');
      if (v && v.length >= 6) return v;
      const m = u.pathname.match(/\/(?:embed|shorts|live|v)\/([A-Za-z0-9_-]{6,})/);
      if (m) return m[1];
    }
  } catch {
    const m = s.match(/(?:v=|youtu\.be\/|embed\/|shorts\/)([A-Za-z0-9_-]{11})/);
    if (m) return m[1];
  }
  return '';
}

function langsAvailable(langs: string[] | undefined): Lang[] {
  const up = (langs || []).map((l) => String(l).toUpperCase());
  const out: Lang[] = [];
  if (up.length === 0 || up.some((l) => l.includes('SUB'))) out.push('SUB_ITA');
  if (up.some((l) => l.includes('DUB') || l === 'ITA')) out.push('DUB_ITA');
  return out.length ? out : ['SUB_ITA'];
}

export function AnimeDetailPage() {
  const { slug = '' } = useParams();
  const navigate = useNavigate();
  const detailQuery = useAnimeDetail(slug);
  const episodesQuery = useAnimeEpisodes(slug);
  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedMap = useMemo(
    () => new Map((bookmarksData?.items || []).map((b) => [b.id, b])),
    [bookmarksData?.items]
  );
  const savedIds = useMemo(() => new Set(savedMap.keys()), [savedMap]);
  const [lang, setLang] = useState<Lang | null>(null);
  const [showAllSynopsis, setShowAllSynopsis] = useState(false);
  const [epSearch, setEpSearch] = useState('');
  const [epRangeIdx, setEpRangeIdx] = useState(0);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const anime = detailQuery.data?.anime;
  const relations = detailQuery.data?.relations || [];
  const episodes = episodesQuery.data?.episodes || [];
  const langs = useMemo(() => langsAvailable(anime?.languages), [anime?.languages]);
  const activeLang: Lang = lang && langs.includes(lang) ? lang : langs[0];

  const hasNextAiring = Boolean(anime?.next_airing?.airing_at);
  useEffect(() => {
    if (!hasNextAiring) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, [hasNextAiring, slug]);

  const nextAiringLabel = useMemo(
    () => formatNextAiringTag(anime?.next_airing, nowMs),
    [anime?.next_airing, nowMs]
  );

  const EP_PAGE_SIZE = 50;
  const filteredEpisodes = useMemo(() => {
    const q = epSearch.trim().toLowerCase();
    if (q) {
      return episodes.filter(
        (ep) => String(ep.number).includes(q) || ep.title.toLowerCase().includes(q)
      );
    }
    if (episodes.length <= EP_PAGE_SIZE) return episodes;
    const start = epRangeIdx * EP_PAGE_SIZE;
    return episodes.slice(start, start + EP_PAGE_SIZE);
  }, [episodes, epSearch, epRangeIdx]);

  const epRanges = useMemo(() => {
    if (episodes.length <= EP_PAGE_SIZE) return [];
    const chunks: Array<{ idx: number; label: string }> = [];
    for (let i = 0; i < episodes.length; i += EP_PAGE_SIZE) {
      const from = episodes[i]?.number ?? i + 1;
      const to = episodes[Math.min(episodes.length - 1, i + EP_PAGE_SIZE - 1)]?.number ?? i + EP_PAGE_SIZE;
      chunks.push({ idx: i / EP_PAGE_SIZE, label: `${from}–${to}` });
    }
    return chunks;
  }, [episodes]);

  const groups = useMemo(() => {
    const map = new Map<string, IAnimeItem[]>();
    for (const r of relations) {
      const arr = map.get(r.label) || [];
      arr.push(r.anime);
      map.set(r.label, arr);
    }
    return Array.from(map.entries());
  }, [relations]);

  const play = (episodeNumber: number) => {
    if (!anime) return;
    navigate(
      buildPlayerUrl({
        source: 'anime',
        mediaId: `${anime.slug}:${episodeNumber}`,
        slug: anime.slug,
        episodeNumber,
        lang: activeLang,
        title: anime.title,
        subtitle: `Episodio ${episodeNumber} · ${activeLang.replace('_', ' ')}`,
        coverUrl: anime.cover_url,
      })
    );
  };

  const toggleBookmark = () => {
    if (!anime) return;
    const id = `anime:${anime.slug}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      const statusLow = (anime.status || '').toLowerCase();
      const isUpcoming = statusLow.includes('arrivo');
      upsert.mutate({
        id,
        source: 'anime',
        media_id: anime.slug,
        slug: anime.slug,
        title: anime.title,
        aspect: '2:3',
        cover_url: anime.cover_url,
        category: 'anime',
        known_episodes: episodes.length || anime.episode_count || 0,
        is_upcoming: isUpcoming,
        track_releases: statusLow.includes('corso') || isUpcoming,
        extra: { episodeNumber: 1, lang: activeLang },
      });
    }
  };

  const toggleTrackEpisodes = () => {
    if (!anime) return;
    const id = `anime:${anime.slug}`;
    const existing = savedMap.get(id);
    const statusLow = (anime.status || '').toLowerCase();
    const isUpcoming = statusLow.includes('arrivo');
    const currentlyTracking = Boolean(existing?.track_releases);
    upsert.mutate({
      id,
      source: 'anime',
      media_id: anime.slug,
      slug: anime.slug,
      title: anime.title,
      aspect: '2:3',
      cover_url: anime.cover_url,
      category: 'anime',
      known_episodes: episodes.length || anime.episode_count || existing?.known_episodes || 0,
      is_upcoming: isUpcoming,
      track_releases: !currentlyTracking,
      extra: { ...(existing?.extra || {}), episodeNumber: existing?.extra?.episodeNumber || 1, lang: activeLang },
    });
  };

  const openTrailerInApp = () => {
    if (!anime?.trailer_url) return;
    const ytId = extractYouTubeVideoId(anime.trailer_url);
    if (ytId) {
      navigate(
        buildPlayerUrl({
          source: 'youtube',
          mediaId: ytId,
          title: `${anime.title} — Trailer`,
          subtitle: 'YouTube · Trailer Anime',
          coverUrl: anime.cover_url,
        })
      );
      return;
    }
    if (window.scena?.openExternal) window.scena.openExternal(anime.trailer_url);
    else window.open(anime.trailer_url, '_blank', 'noopener,noreferrer');
  };

  if (detailQuery.isLoading) return <SkeletonGrid variant="poster" count={8} />;
  if (detailQuery.error || !anime) {
    return (
      <ErrorCard
        variant="domain_unreachable"
        title="Scheda anime non disponibile"
        detail={detailQuery.error instanceof Error ? detailQuery.error.message : 'Impossibile caricare i dettagli.'}
        urlHint="https://animeunion.tv"
        primaryLabel="Riprova"
        onPrimary={() => detailQuery.refetch()}
      />
    );
  }

  const meta = [
    anime.format,
    anime.year ? String(anime.year) : '',
    anime.season,
    anime.status,
    anime.episode_count ? `${anime.episode_count} episodi` : '',
    anime.duration ? `${anime.duration} min` : '',
    anime.score ? `★ ${anime.score}` : '',
  ].filter(Boolean);
  const synopsis = anime.synopsis || '';
  const longSynopsis = synopsis.length > 420;

  return (
    <div className={styles.page}>
      <section
        className={styles.hero}
        style={anime.banner_url ? { backgroundImage: `linear-gradient(to top, var(--card-bg-color), rgba(0,0,0,0.55)), url(${anime.banner_url})` } : undefined}
      >
        {anime.cover_url ? <img className={styles.cover} src={anime.cover_url} alt={anime.title} /> : null}
        <div className={styles.info}>
          <h1>{anime.title}</h1>
          {anime.title_orig && anime.title_orig !== anime.title ? <p className={styles.orig}>{anime.title_orig}</p> : null}
          {nextAiringLabel ? (
            <div className={styles.airingTagRow}>
              <span
                className={`${styles.airingTag} ${anime.next_airing?.is_today ? styles.airingTagToday : ''}`}
              >
                <CalendarClock size={14} />
                <span>{nextAiringLabel}</span>
              </span>
              {anime.next_airing?.hiatus_note ? (
                <span className={styles.hiatusTag}>{anime.next_airing.hiatus_note}</span>
              ) : null}
            </div>
          ) : null}
          {meta.length ? <p className={styles.meta}>{meta.join(' · ')}</p> : null}
          {anime.genres.length ? (
            <div className={styles.tags}>
              {anime.genres.map((g) => (
                <span key={g} className={styles.tag}>{g}</span>
              ))}
            </div>
          ) : null}
          {anime.studios.length ? <p className={styles.meta}>Studio: {anime.studios.join(', ')}</p> : null}
          {synopsis ? (
            <p className={styles.synopsis}>
              {showAllSynopsis || !longSynopsis ? synopsis : `${synopsis.slice(0, 420)}…`}
              {longSynopsis ? (
                <button type="button" className="sc-btn-link" onClick={() => setShowAllSynopsis((v) => !v)}>
                  {showAllSynopsis ? ' Mostra meno' : ' Leggi tutto'}
                </button>
              ) : null}
            </p>
          ) : null}
          <div className={styles.actions}>
            <button type="button" className={styles.primaryBtn} onClick={() => play(episodes[0]?.number || 1)}>
              <Play size={16} /> Guarda ep. {episodes[0]?.number || 1}
            </button>
            {langs.length > 1
              ? langs.map((l) => (
                  <button
                    key={l}
                    type="button"
                    className={`${styles.chip} ${activeLang === l ? styles.chipActive : ''}`}
                    onClick={() => setLang(l)}
                  >
                    {l === 'DUB_ITA' ? 'DUB ITA' : 'SUB ITA'}
                  </button>
                ))
              : null}
            <button type="button" className={styles.chip} onClick={toggleBookmark}>
              <Bookmark size={14} /> {savedIds.has(`anime:${anime.slug}`) ? 'Salvato' : 'Salva'}
            </button>
            <button
              type="button"
              className={`${styles.chip} ${savedMap.get(`anime:${anime.slug}`)?.track_releases ? styles.chipActive : ''}`}
              onClick={toggleTrackEpisodes}
              title="Ricevi notifica in Bookmark quando escono nuovi episodi"
            >
              {savedMap.get(`anime:${anime.slug}`)?.track_releases ? <BellRing size={14} /> : <Bell size={14} />}
              {savedMap.get(`anime:${anime.slug}`)?.track_releases ? 'Tracking episodi attivo' : 'Segui nuovi episodi'}
            </button>
            {anime.trailer_url ? (
              <button
                type="button"
                className={styles.chip}
                onClick={openTrailerInApp}
                title="Riproduci trailer nel player YouTube di SCENA"
              >
                <Film size={14} /> Trailer
              </button>
            ) : null}
          </div>
          {anime.alt_titles && anime.alt_titles.length > 0 ? (
            <p className={styles.meta}>Titoli alternativi: {anime.alt_titles.join(' · ')}</p>
          ) : null}
        </div>
      </section>

      <section className={styles.section}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <h2>Episodi{episodes.length ? ` (${episodes.length})` : ''}</h2>
          {episodes.length > 12 ? (
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
              {epRanges.length > 0 && !epSearch ? (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {epRanges.map((rg) => (
                    <button
                      key={rg.idx}
                      type="button"
                      className={`${styles.chip} ${epRangeIdx === rg.idx ? styles.chipActive : ''}`}
                      style={{ height: 28, padding: '0 8px' }}
                      onClick={() => setEpRangeIdx(rg.idx)}
                    >
                      {rg.label}
                    </button>
                  ))}
                </div>
              ) : null}
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '0 8px', height: 30, borderRadius: 6, border: '1px solid var(--border-subtle-color)', backgroundColor: 'var(--search-bar-color)' }}>
                <Search size={13} />
                <input
                  type="search"
                  value={epSearch}
                  onChange={(e) => setEpSearch(e.target.value)}
                  placeholder="Cerca ep…"
                  style={{ border: 'none', background: 'transparent', outline: 'none', width: 110, fontSize: 12 }}
                />
              </label>
            </div>
          ) : null}
        </div>
        {episodesQuery.isLoading ? (
          <p className={styles.meta}>Caricamento episodi…</p>
        ) : filteredEpisodes.length === 0 ? (
          <p className={styles.meta}>Nessun episodio disponibile per questo filtro.</p>
        ) : (
          <div className={styles.epGrid}>
            {filteredEpisodes.map((ep) => (
              <button key={ep.id || ep.number} type="button" className={styles.epBtn} onClick={() => play(ep.number)} title={ep.title}>
                <strong>{ep.number}</strong>
                <span>{ep.title}</span>
                {ep.is_filler ? <em>filler</em> : null}
              </button>
            ))}
          </div>
        )}
      </section>

      {groups.map(([label, items]) => (
        <section key={label} className={styles.section}>
          <h2>{label}</h2>
          <div className={styles.grid}>
            {items.map((an) => (
              <PosterCard
                key={`${label}-${an.slug}`}
                title={an.title}
                meta={[an.format, an.year ? String(an.year) : '', an.episode_count > 0 ? `${an.episode_count} ep.` : ''].filter(Boolean).join(' · ') || 'Anime'}
                subMeta={(an.genres || []).slice(0, 2).join(', ') || undefined}
                posterUrl={an.cover_url}
                statusBadge={an.status || undefined}
                badgeText={label}
                scoreText={an.score ? `★ ${an.score}` : undefined}
                onOpen={() => navigate(`/anime/${encodeURIComponent(an.slug)}`)}
              />
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
```

## FILE: src/modules/anime/pages/anime-detail/index.ts
```typescript
export { AnimeDetailPage } from './anime-detail';
```

## FILE: src/modules/anime/README.md
```markdown
# Module: `anime`

- **Owns:** Catalogo anime da AnimeUnion (`Ultimi episodi`, `Aggiunti di recente`, ricerca) con poster `2:3` e badge lingua `SUB ITA` / `DUB ITA`.
- **Routes:** `/anime`
- **Data deps:** `/api/v1/anime/home`, `/api/v1/anime/search`
```

## FILE: src/modules/bookmarks/hooks/bookmarkKeys.ts
```typescript
export const bookmarkKeys = {
  all: ['bookmarks'] as const,
  list: () => [...bookmarkKeys.all, 'list'] as const,
} as const;
```

## FILE: src/modules/bookmarks/hooks/useBookmarks.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IBookmarkItem, IBookmarksResponse, ScenaSource } from '@/shared/types/scena.types';
import { bookmarkKeys } from './bookmarkKeys';

export function useBookmarks(enabled = true) {
  return useQuery({
    queryKey: bookmarkKeys.list(),
    queryFn: () => scenaClient.getBookmarks(),
    enabled,
    staleTime: 30_000,
    refetchInterval: 60_000,
  });
}

export function useBookmarkMutations() {
  const queryClient = useQueryClient();

  const upsert = useMutation({
    mutationFn: (payload: Partial<IBookmarkItem> & { source: ScenaSource; media_id: string }) =>
      scenaClient.upsertBookmark(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
    },
  });

  const remove = useMutation({
    mutationFn: (id: string) => scenaClient.deleteBookmark(id),
    onMutate: async (id: string) => {
      await queryClient.cancelQueries({ queryKey: bookmarkKeys.list() });
      const prev = queryClient.getQueryData<IBookmarksResponse>(bookmarkKeys.list());
      if (prev) {
        const nextItems = prev.items.filter((it) => it.id !== id);
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), {
          ...prev,
          items: nextItems,
          new_releases_count: nextItems.filter((it) => it.has_new_release).length,
        });
      }
      return { prev };
    },
    onError: (_err, _id, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), ctx.prev);
      }
    },
    onSuccess: (data) => {
      if (data && Array.isArray(data.items)) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
      } else {
        queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
      }
    },
  });

  const checkNow = useMutation({
    mutationFn: () => scenaClient.checkBookmarksNow(),
    onSuccess: (data) => {
      queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
    },
  });

  const markSeen = useMutation({
    mutationFn: (id: string) => scenaClient.markBookmarkSeen(id),
    onSuccess: (data) => {
      if (data && Array.isArray(data.items)) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
      } else {
        queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
      }
    },
  });

  const updateWatched = useMutation({
    mutationFn: (payload: { id: string; delta?: number; markAll?: boolean; reset?: boolean; season?: number }) =>
      scenaClient.updateBookmarkWatched(
        payload.id,
        payload.delta ?? 1,
        Boolean(payload.markAll),
        Boolean(payload.reset),
        payload.season
      ),
    onMutate: async (payload) => {
      await queryClient.cancelQueries({ queryKey: bookmarkKeys.list() });
      const prev = queryClient.getQueryData<IBookmarksResponse>(bookmarkKeys.list());
      if (prev) {
        const nextItems = prev.items.map((it) => {
          if (it.id !== payload.id) return it;
          if (typeof payload.season === 'number') {
            const nextS = Math.max(1, payload.season);
            const sInfo = (it.seasons_info || []).find((s) => s.number === nextS);
            const known = sInfo ? Math.max(0, sInfo.episodes_count) : Math.max(0, it.known_episodes || 0);
            const wbs = { ...(it.watched_by_season || {}) };
            const rawW = wbs[String(nextS)] ?? 0;
            const nextW = known > 0 ? Math.min(known, rawW) : rawW;
            const unseen = Math.max(0, known - nextW);
            const ks = Math.max(it.known_seasons || 0, nextS);
            const epPart = unseen === 1 ? '+1 nuovo ep.' : `+${unseen} nuovi ep.`;
            return {
              ...it,
              tracked_season: nextS,
              known_seasons: ks,
              known_episodes: known,
              watched_episodes: nextW,
              unseen_episodes: unseen,
              watched_by_season: { ...wbs, [String(nextS)]: nextW },
              has_new_release: unseen > 0,
              release_badge: unseen === 0 ? '' : ks > 1 || nextS > 1 ? `S${nextS} · ${epPart}` : epPart,
            };
          }
          const curS = Math.max(1, it.tracked_season || 1);
          const known = Math.max(0, it.known_episodes || 0);
          const curW = Math.max(0, it.watched_episodes ?? 0);
          const nextW = payload.reset
            ? 0
            : payload.markAll
              ? known
              : Math.max(0, known > 0 ? Math.min(known, curW + (payload.delta ?? 1)) : curW + (payload.delta ?? 1));
          const unseen = Math.max(0, known - nextW);
          const ks = Math.max(it.known_seasons || 0, curS);
          const epPart = unseen === 1 ? '+1 nuovo ep.' : `+${unseen} nuovi ep.`;
          return {
            ...it,
            watched_episodes: nextW,
            unseen_episodes: unseen,
            watched_by_season: { ...(it.watched_by_season || {}), [String(curS)]: nextW },
            has_new_release: unseen > 0,
            release_badge: unseen === 0 ? '' : ks > 1 || curS > 1 ? `S${curS} · ${epPart}` : epPart,
          };
        });
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), {
          ...prev,
          items: nextItems,
          new_releases_count: nextItems.filter((it) => it.has_new_release).length,
        });
      }
      return { prev };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), ctx.prev);
      }
    },
    onSuccess: (data) => {
      if (data && Array.isArray(data.items)) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
      } else {
        queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
      }
    },
  });

  return { upsert, remove, checkNow, markSeen, updateWatched };
}
```

## FILE: src/modules/bookmarks/index.ts
```typescript
// Pages
export { BookmarksPage } from './pages/bookmarks-list';

// Hooks
export { useBookmarks, useBookmarkMutations } from './hooks/useBookmarks';
export { bookmarkKeys } from './hooks/bookmarkKeys';

// Store
export { useBookmarksUiStore } from './stores/bookmarks.store';
export type { BookmarkFilterTab, IBookmarksUiState } from './stores/bookmarks.store';
```

## FILE: src/modules/bookmarks/pages/bookmarks-list/bookmarks-list.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.headerRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.headerMeta {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.subtitle {
  font-size: 12px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.tabBtn {
  height: 32px;
  padding: 0 12px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 13px;
  font-weight: 500;
}

.tabBtn:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.tabBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.tabBtnActive:hover {
  color: var(--primary-color-text);
}

.list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

/* Voce Bookmark (§5.5: .ft-card, padding 12px, gap 12px) */
.row {
  padding: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.rowLeft {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  flex: 1;
}

.cover2x3 {
  width: 48px;
  height: 64px;
  border-radius: 4px;
  object-fit: cover;
  background-color: var(--search-bar-color);
  flex-shrink: 0;
}

.cover16x9 {
  width: 88px;
  height: 50px;
  border-radius: 4px;
  object-fit: cover;
  background-color: var(--search-bar-color);
  flex-shrink: 0;
}

.coverFallback {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--tertiary-text-color);
  font-size: 11px;
}

.info {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.titleRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.title {
  font-size: 14px;
  font-weight: 500;
  color: var(--primary-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Badge verde piatto (§5.5) */
.releaseBadge {
  padding: 2px 7px;
  border-radius: 4px;
  background-color: var(--success-color);
  color: var(--primary-color-text);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.trackingPill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--accent-fg);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.meta {
  font-size: 12px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.epTrackerRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
}

.seasonSelect {
  height: 24px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.seasonSelect:hover,
.seasonSelect:focus {
  border-color: var(--accent-fg);
  outline: none;
}

.epCounterLabel {
  font-size: 12px;
  color: var(--secondary-text-color);
  font-variant-numeric: tabular-nums;
}

.epStatusNew {
  padding: 2px 7px;
  border-radius: 4px;
  background-color: rgba(46, 125, 50, 0.24);
  border: 1px solid #2e7d32;
  color: #81c784;
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.epStatusZero {
  padding: 2px 7px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  color: var(--tertiary-text-color);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.epBtnGroup {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.epStepBtn {
  height: 24px;
  padding: 0 8px;
  border-radius: 5px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 11px;
  font-weight: 600;
}

.epStepBtn:hover:not(:disabled) {
  border-color: var(--accent-fg);
}

.epStepBtn:disabled {
  opacity: 0.42;
  cursor: not-allowed;
}

.epPlusBtn {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.epPlusBtn:hover:not(:disabled) {
  filter: brightness(1.08);
}

.actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.errorBanner {
  padding: 10px 12px;
  border-radius: 6px;
  border: 1px solid #d32f2f;
  background-color: rgba(211, 47, 47, 0.14);
  color: var(--primary-text-color);
  font-size: 13px;
}

.liveSection {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.liveSectionHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.liveSectionTitle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
  font-weight: 700;
  color: var(--primary-text-color);
  margin: 0;
}

.liveDotIcon {
  color: #ef4444;
}

.liveCountPill {
  padding: 1px 7px;
  border-radius: 999px;
  background-color: rgba(239, 68, 68, 0.18);
  color: #f87171;
  font-size: 12px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.liveGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 12px;
}

.liveCard {
  padding: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.liveThumbBtn {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  border: none;
  padding: 0;
  background-color: var(--search-bar-color);
  overflow: hidden;
}

.liveThumbImg {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.liveThumbFallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--tertiary-text-color);
  font-size: 13px;
}

.liveBadge {
  position: absolute;
  top: 8px;
  left: 8px;
  padding: 2px 6px;
  border-radius: 4px;
  background-color: #d32f2f;
  color: #ffffff;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.04em;
}

.liveViewersBadge {
  position: absolute;
  bottom: 8px;
  left: 8px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border-radius: 4px;
  background-color: rgba(0, 0, 0, 0.78);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.liveCardBody {
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.liveCardTop {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.liveAvatar {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  object-fit: cover;
  flex-shrink: 0;
}

.liveMetaCol {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.liveNameBtn {
  border: none;
  background: transparent;
  padding: 0;
  text-align: left;
  font-size: 14px;
  font-weight: 600;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.liveNameBtn:hover {
  color: var(--accent-fg);
}

.liveGame {
  font-size: 11px;
  color: var(--tertiary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.unfavBtn {
  width: 28px;
  height: 28px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background: transparent;
  color: #f59e0b;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.unfavBtn:hover {
  border-color: #d32f2f;
  color: #ef4444;
}

.liveStreamTitle {
  font-size: 12px;
  color: var(--secondary-text-color);
  margin: 0;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  line-height: 1.35;
}
```

## FILE: src/modules/bookmarks/pages/bookmarks-list/bookmarks-list.tsx
```tsx
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bell, BellRing, Play, Radio, RefreshCw, Star, Trash2, Users } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { buildPlayerUrl } from '@/modules/player';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { IBookmarkItem, ITwitchStreamCard } from '@/shared/types/scena.types';
import { formatDuration, formatRelativeCheck, formatViewers, getSourceLabel } from '@/shared/utils/format';
import { useBookmarkMutations, useBookmarks } from '../../hooks/useBookmarks';
import { type BookmarkFilterTab, useBookmarksUiStore } from '../../stores/bookmarks.store';
import styles from './bookmarks-list.module.css';

const FILTER_TABS: Array<{ id: BookmarkFilterTab; label: string }> = [
  { id: 'all', label: 'Tutti' },
  { id: 'live_streamers', label: 'Streamer Live' },
  { id: 'new', label: 'Nuove uscite' },
  { id: 'tv', label: 'Serie TV' },
  { id: 'upcoming_movie', label: 'Film in uscita' },
  { id: 'anime', label: 'Anime' },
  { id: 'saved', label: 'Salvati' },
];

export function BookmarksPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const activeTab = useBookmarksUiStore((s) => s.activeTab);
  const setActiveTab = useBookmarksUiStore((s) => s.setActiveTab);

  const { data, isLoading, error, refetch } = useBookmarks();
  const { upsert, remove, checkNow, markSeen, updateWatched } = useBookmarkMutations();

  const twitchFavsQuery = useQuery({
    queryKey: ['twitch', 'favorites'],
    queryFn: () => scenaClient.getTwitchFavorites(),
    staleTime: 45_000,
    refetchInterval: 60_000,
  });

  const toggleTwitchFav = useMutation({
    mutationFn: (channel: string) => scenaClient.toggleTwitchFavorite(channel),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['twitch', 'favorites'] });
    },
  });

  const items = data?.items ?? [];
  const newReleasesCount = items.filter((it) => it.has_new_release).length;
  const query = committedSearch.toLowerCase();

  const allLiveFavorites = (twitchFavsQuery.data?.streams ?? []).filter((s) => s.is_live);
  const filteredLiveFavorites = allLiveFavorites.filter((s) => {
    if (!query) return true;
    return (
      s.display_name.toLowerCase().includes(query) ||
      s.login.toLowerCase().includes(query) ||
      s.title.toLowerCase().includes(query) ||
      s.game.toLowerCase().includes(query)
    );
  });

  const handleToggleTracking = (item: IBookmarkItem) => {
    upsert.mutate({
      ...item,
      track_releases: !item.track_releases,
    });
  };

  const filtered = items.filter((item) => {
    if (activeTab === 'live_streamers') return false;
    if (activeTab === 'new' && !item.has_new_release) return false;
    if (activeTab !== 'all' && activeTab !== 'new' && item.category !== activeTab) return false;
    if (query && !item.title.toLowerCase().includes(query)) return false;
    return true;
  });

  const handleWatchStreamer = (stream: ITwitchStreamCard) => {
    navigate(
      buildPlayerUrl({
        source: 'twitch',
        mediaId: stream.login,
        title: stream.title || stream.display_name,
        subtitle: stream.game || stream.display_name,
        coverUrl: stream.thumbnail_url || stream.avatar_url,
      })
    );
  };

  const handleWatch = (item: IBookmarkItem) => {
    const isEpisodic =
      item.source === 'anime' ||
      (item.source === 'movies_tv' && (item.category === 'tv' || item.known_episodes > 0));
    if (item.has_new_release && !isEpisodic) {
      markSeen.mutate(item.id);
    }
    const params = new URLSearchParams({
      source: item.source,
      mediaId: item.media_id,
      title: item.title,
    });
    if (item.slug) params.set('slug', item.slug);
    if (item.cover_url) params.set('coverUrl', item.cover_url);
    if (item.progress_sec > 0) params.set('startPosSec', String(item.progress_sec));
    const extra = item.extra || {};
    if (extra.type) params.set('mediaType', String(extra.type));
    const effectiveSeason = item.tracked_season || extra.seasonNumber;
    if (effectiveSeason) params.set('seasonNumber', String(effectiveSeason));
    if (extra.episodeId) params.set('episodeId', String(extra.episodeId));
    if (extra.episodeNumber) params.set('episodeNumber', String(extra.episodeNumber));
    if (extra.lang) params.set('lang', String(extra.lang));
    if (extra.sportType) params.set('sportType', String(extra.sportType));
    if (extra.vodId) params.set('vodId', String(extra.vodId));
    navigate(`/player?${params.toString()}`);
  };

  const showLiveStreamersSection =
    activeTab === 'live_streamers' || (activeTab === 'all' && filteredLiveFavorites.length > 0);

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <div className={styles.headerMeta}>
          <h1>Bookmark</h1>
          <p className={styles.subtitle}>
            Controllo automatico ogni 15 minuti · Ultimo controllo: {formatRelativeCheck(data?.last_check_ts || 0)}
          </p>
        </div>

        <button
          type="button"
          className="sc-btn-primary"
          onClick={() => {
            checkNow.mutate();
            void twitchFavsQuery.refetch();
          }}
          disabled={checkNow.isPending || Boolean(data?.checking)}
        >
          <RefreshCw size={15} />
          {checkNow.isPending || data?.checking ? 'Controllo in corso…' : 'Controlla ora'}
        </button>
      </div>

      <div className={styles.tabs} role="tablist" aria-label="Filtri Bookmark">
        {FILTER_TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.id}
            className={`${styles.tabBtn} ${activeTab === tab.id ? styles.tabBtnActive : ''}`}
            onClick={() => setActiveTab(tab.id)}
          >
            {tab.label}
            {tab.id === 'live_streamers' && allLiveFavorites.length > 0 ? ` (${allLiveFavorites.length})` : ''}
            {tab.id === 'new' && newReleasesCount > 0 ? ` (${newReleasesCount})` : ''}
          </button>
        ))}
      </div>

      {remove.error ? (
        <div className={styles.errorBanner} role="alert">
          Impossibile rimuovere il bookmark:{' '}
          {remove.error instanceof Error ? remove.error.message : 'errore imprevisto.'}
        </div>
      ) : null}

      {showLiveStreamersSection ? (
        <section className={styles.liveSection} aria-label="Streamer preferiti in live">
          <div className={styles.liveSectionHeader}>
            <h2 className={styles.liveSectionTitle}>
              <Radio size={16} className={styles.liveDotIcon} />
              <span>Streamer preferiti in live</span>
              <span className={styles.liveCountPill}>{filteredLiveFavorites.length}</span>
            </h2>
            <button
              type="button"
              className="sc-btn-link"
              onClick={() => navigate('/twitch')}
              style={{ fontSize: 12 }}
            >
              Vai a Twitch →
            </button>
          </div>

          {twitchFavsQuery.isLoading ? (
            <p className={styles.subtitle}>Verifica streamer preferiti in diretta…</p>
          ) : filteredLiveFavorites.length === 0 ? (
            <ErrorCard
              variant="empty"
              title={
                (twitchFavsQuery.data?.favorites?.length || 0) === 0
                  ? 'Nessuno streamer preferito salvato'
                  : 'Nessuno streamer preferito è in live in questo momento'
              }
              detail="Aggiungi i tuoi streamer preferiti con la stella ★ nella sezione Twitch per vederli apparire qui appena vanno in diretta."
              primaryLabel="Apri Twitch"
              onPrimary={() => navigate('/twitch')}
            />
          ) : (
            <div className={styles.liveGrid}>
              {filteredLiveFavorites.map((st) => (
                <article key={st.login} className={`ft-card ${styles.liveCard}`}>
                  <button
                    type="button"
                    className={styles.liveThumbBtn}
                    onClick={() => handleWatchStreamer(st)}
                    aria-label={`Guarda ${st.display_name} in diretta`}
                  >
                    {st.thumbnail_url ? (
                      <img
                        className={styles.liveThumbImg}
                        src={st.thumbnail_url}
                        alt={st.display_name}
                        loading="lazy"
                      />
                    ) : (
                      <div className={styles.liveThumbFallback}>{st.display_name}</div>
                    )}
                    <span className={styles.liveBadge}>● LIVE</span>
                    <span className={styles.liveViewersBadge}>
                      <Users size={11} />
                      {formatViewers(st.viewers)}
                    </span>
                  </button>

                  <div className={styles.liveCardBody}>
                    <div className={styles.liveCardTop}>
                      {st.avatar_url ? (
                        <img className={styles.liveAvatar} src={st.avatar_url} alt={st.display_name} loading="lazy" />
                      ) : null}
                      <div className={styles.liveMetaCol}>
                        <button
                          type="button"
                          className={styles.liveNameBtn}
                          onClick={() => handleWatchStreamer(st)}
                          title={st.display_name}
                        >
                          {st.display_name}
                        </button>
                        <span className={styles.liveGame}>{st.game || 'Twitch Live'}</span>
                      </div>
                      <button
                        type="button"
                        className={styles.unfavBtn}
                        onClick={() => toggleTwitchFav.mutate(st.login)}
                        title="Rimuovi dai preferiti Twitch"
                        aria-label={`Rimuovi ${st.display_name} dai preferiti`}
                      >
                        <Star size={14} fill="currentColor" />
                      </button>
                    </div>
                    {st.title ? (
                      <p className={styles.liveStreamTitle} title={st.title}>
                        {st.title}
                      </p>
                    ) : null}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {activeTab === 'live_streamers' ? null : error ? (
        <ErrorCard
          variant="offline"
          title="Impossibile caricare i Bookmark"
          detail={error instanceof Error ? error.message : 'Errore di comunicazione con il backend locale.'}
          primaryLabel="Riprova"
          onPrimary={() => refetch()}
        />
      ) : isLoading ? (
        <p className={styles.subtitle}>Caricamento segnalibri…</p>
      ) : filtered.length === 0 ? (
        activeTab === 'all' && filteredLiveFavorites.length > 0 ? null : (
          <ErrorCard
            variant="empty"
            title={committedSearch ? `Nessun risultato per «${committedSearch}»` : 'Nessun Bookmark in questa sezione'}
            detail={
              committedSearch
                ? 'Nessun contenuto salvato corrisponde alla ricerca corrente.'
                : 'Salva film, serie TV, anime o video dalle schede sorgente o dal Player per ritrovarli qui e ricevere notifiche sulle nuove uscite.'
            }
            primaryLabel={committedSearch ? 'Pulisci ricerca' : 'Vai alla Home'}
            onPrimary={committedSearch ? clearSearch : () => navigate('/')}
          />
        )
      ) : (
        <div className={styles.list}>
          {filtered.map((item) => {
            const progressText =
              item.progress_label || (item.progress_sec > 0 ? formatDuration(item.progress_sec) : '');
            const coverClass = item.aspect === '2:3' ? styles.cover2x3 : styles.cover16x9;
            const showEpTracker = item.source === 'anime' || item.source === 'movies_tv';
            const trackedSeason = Math.max(1, item.tracked_season || Number(item.extra?.seasonNumber || 1) || 1);
            const seasonsInfo = Array.isArray(item.seasons_info) ? item.seasons_info : [];
            const maxSeasonOpt = Math.max(
              seasonsInfo.reduce((acc, s) => Math.max(acc, s.number), 0),
              item.known_seasons || 0,
              seasonsInfo.length > 0 ? trackedSeason : trackedSeason + 1,
              2
            );
            const seasonOptions: Array<{ number: number; label: string }> =
              seasonsInfo.length > 0
                ? seasonsInfo.map((s) => ({
                    number: s.number,
                    label: s.episodes_count > 0 ? `Stagione ${s.number} (${s.episodes_count} ep.)` : `Stagione ${s.number}`,
                  }))
                : Array.from({ length: maxSeasonOpt }, (_, idx) => ({
                    number: idx + 1,
                    label: `Stagione ${idx + 1}`,
                  }));
            if (!seasonOptions.some((o) => o.number === trackedSeason)) {
              seasonOptions.push({ number: trackedSeason, label: `Stagione ${trackedSeason}` });
              seasonOptions.sort((a, b) => a.number - b.number);
            }
            const knownEps = Math.max(0, item.known_episodes || 0);
            const watchedEps = Math.max(0, item.watched_episodes ?? 0);
            const unseenEps =
              typeof item.unseen_episodes === 'number'
                ? Math.max(0, item.unseen_episodes)
                : Math.max(0, knownEps - watchedEps);

            return (
              <article key={item.id} className={`ft-card ${styles.row}`}>
                <div className={styles.rowLeft}>
                  {item.cover_url ? (
                    <img className={coverClass} src={item.cover_url} alt={item.title} loading="lazy" />
                  ) : (
                    <div className={`${coverClass} ${styles.coverFallback}`}>{getSourceLabel(item.source)}</div>
                  )}

                  <div className={styles.info}>
                    <div className={styles.titleRow}>
                      <span className={styles.title} title={item.title}>
                        {item.title}
                      </span>
                      {item.has_new_release && item.release_badge ? (
                        <span className={styles.releaseBadge}>{item.release_badge}</span>
                      ) : null}
                      {item.track_releases ? (
                        <span className={styles.trackingPill} title="Controllo automatico nuove uscite attivo">
                          <BellRing size={11} />
                          {item.is_upcoming ? 'Tracking uscita' : 'Tracking episodi'}
                        </span>
                      ) : null}
                    </div>
                    <p className={styles.meta}>
                      {getSourceLabel(item.source)}
                      {progressText ? ` · ${progressText}` : ''}
                      {showEpTracker && (item.known_seasons > 1 || trackedSeason > 1)
                        ? ` · Stagione ${trackedSeason}${item.known_seasons > 1 ? ` di ${item.known_seasons}` : ''}`
                        : ''}
                      {knownEps > 0 ? ` · ${watchedEps}/${knownEps} ep.` : ''}
                    </p>

                    {showEpTracker ? (
                      <div className={styles.epTrackerRow}>
                        <select
                          className={styles.seasonSelect}
                          value={trackedSeason}
                          aria-label={`Seleziona stagione per ${item.title}`}
                          onChange={(e) => {
                            const nextSeason = Number(e.target.value);
                            if (Number.isFinite(nextSeason) && nextSeason >= 1) {
                              updateWatched.mutate({ id: item.id, season: nextSeason });
                            }
                          }}
                        >
                          {seasonOptions.map((opt) => (
                            <option key={opt.number} value={opt.number}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                        <span className={styles.epCounterLabel}>
                          Stagione {trackedSeason} ·{' '}
                          <strong>
                            {watchedEps}
                            {knownEps > 0 ? `/${knownEps}` : ''}
                          </strong>
                          {knownEps > 0 ? ' ep.' : ' visti'}
                        </span>
                        <span
                          className={
                            unseenEps > 0 ? styles.epStatusNew : styles.epStatusZero
                          }
                        >
                          {unseenEps > 0 ? `+${unseenEps} da vedere` : '0 nuovi'}
                        </span>
                        <div className={styles.epBtnGroup}>
                          {watchedEps > 0 ? (
                            <button
                              type="button"
                              className={styles.epStepBtn}
                              onClick={() => updateWatched.mutate({ id: item.id, reset: true })}
                              title="Reimposta gli episodi visti a 0"
                            >
                              Inizio
                            </button>
                          ) : null}
                          <button
                            type="button"
                            className={styles.epStepBtn}
                            onClick={() => updateWatched.mutate({ id: item.id, delta: -1 })}
                            disabled={watchedEps <= 0}
                            title="Segna 1 episodio in meno (-1)"
                          >
                            -1
                          </button>
                          <button
                            type="button"
                            className={`${styles.epStepBtn} ${styles.epPlusBtn}`}
                            onClick={() => updateWatched.mutate({ id: item.id, delta: 1 })}
                            disabled={knownEps > 0 && watchedEps >= knownEps}
                            title="Ho visto un episodio (+1)"
                          >
                            +1
                          </button>
                          {unseenEps > 1 ? (
                            <button
                              type="button"
                              className={styles.epStepBtn}
                              onClick={() => updateWatched.mutate({ id: item.id, markAll: true })}
                              title="Segna tutti gli episodi usciti come visti (porta nuovi a 0)"
                            >
                              Tutti visti
                            </button>
                          ) : null}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </div>

                <div className={styles.actions}>
                  {item.source === 'movies_tv' || item.source === 'anime' ? (
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      onClick={() => handleToggleTracking(item)}
                      title={item.track_releases ? 'Disattiva tracking nuove uscite' : 'Attiva tracking nuove uscite'}
                    >
                      {item.track_releases ? <BellRing size={14} /> : <Bell size={14} />}
                      {item.track_releases ? 'Tracking' : 'Segui uscite'}
                    </button>
                  ) : null}
                  <button type="button" className="sc-btn-primary" onClick={() => handleWatch(item)}>
                    <Play size={14} />
                    Guarda
                  </button>
                  <button
                    type="button"
                    className="sc-btn-destructive"
                    onClick={() => remove.mutate(item.id)}
                  >
                    <Trash2 size={14} />
                    Rimuovi
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
```

## FILE: src/modules/bookmarks/pages/bookmarks-list/index.ts
```typescript
export { BookmarksPage } from './bookmarks-list';
```

## FILE: src/modules/bookmarks/pages/bookmarks-list/README.md
```markdown
# Page: `bookmarks-list`

- **Route:** `/bookmarks`
- **Deps:** `useBookmarks`, `useBookmarkMutations`, `useBookmarksUiStore`
```

## FILE: src/modules/bookmarks/README.md
```markdown
# Module: `bookmarks`

- **Owns:** Segnalibri utente cross-sorgente, filtraggio per categoria, controllo manuale (`Controlla ora`) e badge nuove uscite (`Nuovo episodio` / `Disponibile ora`).
- **Routes:** `/bookmarks`
- **Data deps:** `/api/v1/bookmarks`, `/api/v1/bookmarks/check`, `/api/v1/bookmarks/mark-seen`
```

## FILE: src/modules/bookmarks/stores/bookmarks.store.ts
```typescript
import { create } from 'zustand';

export type BookmarkFilterTab = 'all' | 'live_streamers' | 'new' | 'tv' | 'upcoming_movie' | 'anime' | 'saved';

export interface IBookmarksUiState {
  activeTab: BookmarkFilterTab;
  setActiveTab: (tab: BookmarkFilterTab) => void;
  reset: () => void;
}

export const useBookmarksUiStore = create<IBookmarksUiState>()((set) => ({
  activeTab: 'all',
  setActiveTab: (activeTab) => set({ activeTab }),
  reset: () => set({ activeTab: 'all' }),
}));
```

## FILE: src/modules/home/index.ts
```typescript
export { HomePage } from './pages/home-selector';
```

## FILE: src/modules/home/pages/home-selector/home-selector.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 26px;
  width: 100%;
  max-width: 1200px;
  min-height: calc(100vh - var(--topbar-height) - 64px);
  margin: 0 auto;
}

.header {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 10px;
}

.wordmark {
  height: 40px;
  width: auto;
  object-fit: contain;
  filter: drop-shadow(0 0 18px rgb(168 85 247 / 32%));
}

.subtitle {
  font-size: 13px;
  color: var(--tertiary-text-color);
  max-width: 640px;
}

.emptyHero {
  width: 100%;
  max-width: 680px;
  padding: 32px 28px;
  border-radius: 16px;
  background-color: var(--card-bg-color);
  background-image: var(--purple-sheen);
  border: 1px solid var(--purple-outline);
  box-shadow: var(--purple-glow);
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 16px;
}

.emptyIconRow {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  flex-wrap: wrap;
}

.previewLogo {
  width: 48px;
  height: 48px;
  object-fit: contain;
  border-radius: 12px;
  padding: 5px;
  background: radial-gradient(circle at 30% 30%, rgb(168 85 247 / 24%), rgb(14 10 26 / 80%));
  border: 1px solid var(--purple-outline);
  box-shadow: 0 4px 16px rgb(124 58 237 / 24%);
}

.emptyTitle {
  font-size: 20px;
  font-weight: 700;
  color: var(--primary-text-color);
}

.emptyDesc {
  font-size: 14px;
  line-height: 1.55;
  color: var(--secondary-text-color);
  max-width: 520px;
}

.grid {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 16px;
  justify-content: center;
}

.sourceCard {
  position: relative;
  background-color: var(--card-bg-color);
  background-image: var(--purple-sheen);
  border: 1px solid var(--purple-outline);
  border-radius: 14px;
  padding: 20px;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 12px;
  box-shadow: 0 3px 14px var(--card-shadow-color);
  transition: transform 180ms ease, border-color 180ms ease, box-shadow 180ms ease;
}

.sourceCard:hover {
  transform: translateY(-3px);
  border-color: var(--purple-outline-hover);
  box-shadow: var(--purple-glow);
}

.cardTop {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.logoTile {
  width: 56px;
  height: 56px;
  border-radius: 14px;
  padding: 6px;
  background: radial-gradient(circle at 30% 25%, rgb(168 85 247 / 26%), rgb(14 10 26 / 84%));
  border: 1px solid var(--purple-outline);
  box-shadow: 0 4px 16px rgb(124 58 237 / 26%);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  transition: transform 180ms ease, border-color 180ms ease;
}

.sourceCard:hover .logoTile {
  transform: scale(1.05);
  border-color: var(--purple-outline-hover);
}

.logoImg {
  width: 100%;
  height: 100%;
  object-fit: contain;
  border-radius: 8px;
}

.engineTag {
  font-size: 11px;
  font-weight: 600;
  color: var(--purple-badge-fg);
  padding: 3px 8px;
  border-radius: 999px;
  background-color: var(--purple-badge-bg);
  border: 1px solid var(--purple-outline);
}

.cardTitle {
  font-size: 17px;
  font-weight: 700;
  color: var(--primary-text-color);
}

.cardDesc {
  font-size: 13px;
  line-height: 1.5;
  color: var(--secondary-text-color);
}

.quickRow {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
  gap: 14px;
}

.quickCard {
  background-color: var(--card-bg-color);
  background-image: var(--purple-sheen);
  border: 1px solid var(--purple-outline);
  border-radius: 12px;
  padding: 14px 16px;
  display: flex;
  align-items: center;
  gap: 12px;
  text-align: left;
  transition: border-color 160ms ease, box-shadow 160ms ease, transform 160ms ease;
}

.quickCard:hover {
  transform: translateY(-1px);
  border-color: var(--purple-outline-hover);
  box-shadow: var(--purple-glow);
}

.quickIcon {
  color: var(--accent-fg);
  flex-shrink: 0;
}

.quickText {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.quickText strong {
  font-size: 14px;
  font-weight: 600;
  color: var(--primary-text-color);
}

.quickText span {
  font-size: 12px;
  color: var(--tertiary-text-color);
}
```

## FILE: src/modules/home/pages/home-selector/home-selector.tsx
```tsx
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
```

## FILE: src/modules/home/pages/home-selector/index.ts
```typescript
export { HomePage } from './home-selector';
```

## FILE: src/modules/home/pages/home-selector/README.md
```markdown
# Page: `home-selector`

- **Route:** `/`
- **Deps:** React Router navigation
```

## FILE: src/modules/home/README.md
```markdown
# Module: `home`

- **Owns:** Selettore Contenuti iniziale con le 5 card sorgente SCENA (§5.2).
- **Routes:** `/`
```

## FILE: src/modules/movies-tv/hooks/moviesTvKeys.ts
```typescript
export const moviesTvKeys = {
  all: ['movies-tv'] as const,
  home: () => [...moviesTvKeys.all, 'home'] as const,
  upcoming: () => [...moviesTvKeys.all, 'upcoming'] as const,
  search: (query: string) => [...moviesTvKeys.all, 'search', query] as const,
} as const;
```

## FILE: src/modules/movies-tv/hooks/useMoviesTv.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { moviesTvKeys } from './moviesTvKeys';

export function useScHome(enabled = true) {
  return useQuery({
    queryKey: moviesTvKeys.home(),
    queryFn: () => scenaClient.getScHome(),
    enabled,
    staleTime: 180_000,
    retry: 0,
  });
}

export function useScUpcoming(enabled = true) {
  return useQuery({
    queryKey: moviesTvKeys.upcoming(),
    queryFn: () => scenaClient.getScUpcoming(),
    enabled,
    staleTime: 180_000,
    retry: 0,
  });
}

export function useScSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: moviesTvKeys.search(q),
    queryFn: () => scenaClient.searchSc(q),
    enabled: Boolean(q),
    staleTime: 120_000,
    retry: 0,
  });
}

export function useResolveScDomain() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => scenaClient.resolveScDomain(true),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: moviesTvKeys.all });
    },
  });
}
```

## FILE: src/modules/movies-tv/index.ts
```typescript
export { MoviesTvPage } from './pages/movies-tv-catalog';
export { moviesTvKeys } from './hooks/moviesTvKeys';
export { useScHome, useScUpcoming, useScSearch, useResolveScDomain } from './hooks/useMoviesTv';
export { useMoviesTvUiStore } from './stores/moviesTv.store';
export type { IMoviesTvUiState, MoviesTvTab } from './stores/moviesTv.store';
```

## FILE: src/modules/movies-tv/pages/movies-tv-catalog/index.ts
```typescript
export { MoviesTvPage } from './movies-tv-catalog';
```

## FILE: src/modules/movies-tv/pages/movies-tv-catalog/movies-tv-catalog.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 18px;
  width: 100%;
}

.headerRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.domainTag {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.filterControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.tabBtn {
  height: 32px;
  padding: 0 12px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 500;
}

.tabBtn:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.tabBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.tabBtnActive:hover {
  color: var(--primary-color-text);
}

.select {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
  max-width: 240px;
}

.section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 14px;
  justify-content: center;
}
```

## FILE: src/modules/movies-tv/pages/movies-tv-catalog/movies-tv-catalog.tsx
```tsx
import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ScenaApiException } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { PosterCard } from '@/shared/components/PosterCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { WatchHistorySection } from '@/shared/components/WatchHistorySection';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { IMovieTvTitle } from '@/shared/types/scena.types';
import { useResolveScDomain, useScHome, useScSearch, useScUpcoming } from '../../hooks/useMoviesTv';
import { useMoviesTvUiStore } from '../../stores/moviesTv.store';
import styles from './movies-tv-catalog.module.css';

type MediaKindFilter = 'all' | 'movie' | 'tv';

export function MoviesTvPage() {
  const navigate = useNavigate();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const activeTab = useMoviesTvUiStore((s) => s.activeTab);
  const setActiveTab = useMoviesTvUiStore((s) => s.setActiveTab);

  const [kindFilter, setKindFilter] = useState<MediaKindFilter>('all');
  const [selectedSlider, setSelectedSlider] = useState('');

  const isSearching = Boolean(committedSearch);
  const homeQuery = useScHome(!isSearching && activeTab === 'catalog');
  const upcomingQuery = useScUpcoming(!isSearching && activeTab === 'upcoming');
  const searchQuery = useScSearch(committedSearch);
  const resolveDomain = useResolveScDomain();
  const { data: moviesHistoryData } = useWatchHistory('movies_tv');

  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedMap = useMemo(
    () => new Map((bookmarksData?.items || []).map((b) => [b.id, b])),
    [bookmarksData?.items]
  );
  const savedIds = useMemo(() => new Set(savedMap.keys()), [savedMap]);

  const activeQuery = isSearching ? searchQuery : activeTab === 'upcoming' ? upcomingQuery : homeQuery;
  const activeDomain = homeQuery.data?.domain || upcomingQuery.data?.domain || searchQuery.data?.domain || '';

  const filterByKind = (titles: IMovieTvTitle[]) => {
    if (kindFilter === 'all') return titles;
    return titles.filter((t) => (kindFilter === 'tv' ? t.type === 'tv' : t.type !== 'tv'));
  };

  const allSliders = useMemo(
    () => (homeQuery.data?.sliders || []).filter((sl) => sl.titles.length > 0),
    [homeQuery.data?.sliders]
  );

  const visibleSliders = useMemo(() => {
    const base = selectedSlider
      ? allSliders.filter((sl) => (sl.name || sl.label) === selectedSlider)
      : allSliders;
    return base
      .map((sl) => ({ ...sl, titles: filterByKind(sl.titles) }))
      .filter((sl) => sl.titles.length > 0);
  }, [allSliders, selectedSlider, kindFilter]);

  const openTitle = (item: IMovieTvTitle) => {
    navigate(
      buildPlayerUrl({
        source: 'movies_tv',
        mediaId: String(item.id),
        slug: item.slug,
        mediaType: item.type,
        seasonNumber: item.type === 'tv' ? 1 : undefined,
        title: item.name,
        subtitle: item.type === 'tv' ? `Serie TV · ${item.seasons_count || 1} stagioni` : 'Film',
        coverUrl: item.poster_url,
      })
    );
  };

  const toggleBookmark = (item: IMovieTvTitle, isUpcoming = false) => {
    const id = `movies_tv:${item.id}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'movies_tv',
        media_id: String(item.id),
        slug: item.slug,
        title: item.name,
        aspect: '2:3',
        cover_url: item.poster_url,
        category: isUpcoming ? 'upcoming_movie' : item.type === 'tv' ? 'tv' : 'saved',
        is_upcoming: isUpcoming,
        track_releases: isUpcoming || item.type === 'tv',
        known_seasons: item.seasons_count || 0,
        extra: { type: item.type, seasonNumber: item.type === 'tv' ? 1 : undefined },
      });
    }
  };

  const toggleTrackTitle = (item: IMovieTvTitle, isUpcoming = false) => {
    const id = `movies_tv:${item.id}`;
    const existing = savedMap.get(id);
    const currentlyTracking = Boolean(existing?.track_releases);
    upsert.mutate({
      id,
      source: 'movies_tv',
      media_id: String(item.id),
      slug: item.slug,
      title: item.name,
      aspect: '2:3',
      cover_url: item.poster_url,
      category: isUpcoming ? 'upcoming_movie' : item.type === 'tv' ? 'tv' : 'saved',
      is_upcoming: isUpcoming,
      track_releases: !currentlyTracking,
      known_seasons: item.seasons_count || existing?.known_seasons || 0,
      extra: { ...(existing?.extra || {}), type: item.type, seasonNumber: item.type === 'tv' ? 1 : undefined },
    });
  };

  const apiErr = activeQuery.error instanceof ScenaApiException ? activeQuery.error : null;

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <div>
          <h1>{isSearching ? `Film & Serie TV · «${committedSearch}»` : 'Film & Serie TV'}</h1>
          {activeDomain ? <span className={styles.domainTag}>Dominio attivo: {activeDomain}</span> : null}
        </div>

        <div className={styles.filterControls}>
          <div className={styles.tabs}>
            {(['all', 'movie', 'tv'] as const).map((k) => (
              <button
                key={k}
                type="button"
                className={`${styles.tabBtn} ${kindFilter === k ? styles.tabBtnActive : ''}`}
                onClick={() => setKindFilter(k)}
              >
                {k === 'all' ? 'Tutti' : k === 'movie' ? 'Film' : 'Serie TV'}
              </button>
            ))}
          </div>

          {!isSearching && activeTab === 'catalog' && allSliders.length > 0 ? (
            <select
              className={styles.select}
              aria-label="Filtra categoria catalogo"
              value={selectedSlider}
              onChange={(e) => setSelectedSlider(e.target.value)}
            >
              <option value="">Tutte le categorie ({allSliders.length})</option>
              {allSliders.map((sl) => (
                <option key={sl.name || sl.label} value={sl.name || sl.label}>
                  {sl.label || sl.name}
                </option>
              ))}
            </select>
          ) : null}

          {isSearching ? (
            <button type="button" className="sc-btn-link" onClick={clearSearch}>
              Pulisci ricerca
            </button>
          ) : (
            <div className={styles.tabs} role="tablist" aria-label="Vista Film e Serie TV">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'catalog'}
                className={`${styles.tabBtn} ${activeTab === 'catalog' ? styles.tabBtnActive : ''}`}
                onClick={() => setActiveTab('catalog')}
              >
                Catalogo
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'upcoming'}
                className={`${styles.tabBtn} ${activeTab === 'upcoming' ? styles.tabBtnActive : ''}`}
                onClick={() => setActiveTab('upcoming')}
              >
                In uscita
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'history'}
                className={`${styles.tabBtn} ${activeTab === 'history' ? styles.tabBtnActive : ''}`}
                onClick={() => setActiveTab('history')}
              >
                Cronologia
                {(moviesHistoryData?.items?.length || 0) > 0
                  ? ` (${moviesHistoryData?.items?.length})`
                  : ''}
              </button>
            </div>
          )}
        </div>
      </div>

      {!isSearching && activeTab === 'history' ? (
        <WatchHistorySection
          source="movies_tv"
          title="Cronologia Film & Serie TV"
          aspect="2:3"
          emptyDetail="Ogni film ed episodio di serie TV che guarderai verrà salvato qui con stagione, episodio e minutaggio."
        />
      ) : activeQuery.error ? (
        apiErr?.code === 'DOMAIN_UNREACHABLE' ? (
          <ErrorCard
            variant="domain_unreachable"
            title="Dominio non raggiungibile"
            detail={apiErr.message}
            urlHint={String(apiErr.details?.domain || activeDomain || 'streamingcommunity')}
            primaryLabel="Aggiorna dominio da Telegram"
            onPrimary={() => resolveDomain.mutate()}
            primaryLoading={resolveDomain.isPending}
            secondaryLabel="Imposta dominio manualmente"
            onSecondary={() => navigate('/settings')}
            secondaryAsLink
          />
        ) : (
          <ErrorCard
            variant="offline"
            title="Catalogo non disponibile"
            detail={activeQuery.error instanceof Error ? activeQuery.error.message : 'Connessione assente.'}
            primaryLabel="Riprova"
            onPrimary={() => activeQuery.refetch()}
          />
        )
      ) : activeQuery.isLoading ? (
        <SkeletonGrid variant="poster" count={14} />
      ) : isSearching ? (
        filterByKind(searchQuery.data?.titles || []).length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessun risultato per «${committedSearch}»`}
            detail="Nessun film o serie TV trovato per i filtri selezionati."
            primaryLabel="Pulisci ricerca"
            onPrimary={clearSearch}
          />
        ) : (
          <div className={styles.grid}>
            {filterByKind(searchQuery.data?.titles || []).map((t) => {
              const bid = `movies_tv:${t.id}`;
              return (
                <PosterCard
                  key={t.id}
                  title={t.name}
                  meta={t.type === 'tv' ? `Serie TV · ${t.seasons_count || 1} st.` : 'Film'}
                  posterUrl={t.poster_url}
                  badgeText={t.sub_ita ? 'SUB ITA' : undefined}
                  isBookmarked={savedIds.has(bid)}
                  isTracking={Boolean(savedMap.get(bid)?.track_releases)}
                  trackTitle={t.type === 'tv' ? 'Segui nuovi episodi in Bookmark' : 'Segui uscita in Bookmark'}
                  onOpen={() => openTitle(t)}
                  onToggleBookmark={() => toggleBookmark(t, false)}
                  onToggleTrack={() => toggleTrackTitle(t, false)}
                />
              );
            })}
          </div>
        )
      ) : activeTab === 'upcoming' ? (
        <div className={styles.grid}>
          {filterByKind(upcomingQuery.data?.titles || []).map((t) => {
            const bid = `movies_tv:${t.id}`;
            return (
              <PosterCard
                key={t.id}
                title={t.name}
                meta={t.last_air_date || (t.type === 'tv' ? 'Serie TV' : 'Film')}
                posterUrl={t.poster_url}
                badgeText="IN USCITA"
                isUpcoming
                isBookmarked={savedIds.has(bid)}
                isTracking={Boolean(savedMap.get(bid)?.track_releases)}
                trackTitle="Avvisami in Bookmark appena esce"
                onOpen={() => openTitle(t)}
                onToggleBookmark={() => toggleBookmark(t, true)}
                onToggleTrack={() => toggleTrackTitle(t, true)}
              />
            );
          })}
        </div>
      ) : (
        visibleSliders.map((slider) => (
          <section key={slider.name || slider.label} className={styles.section}>
            <h2>{slider.label || slider.name}</h2>
            <div className={styles.grid}>
              {slider.titles.slice(0, 24).map((t) => {
                const bid = `movies_tv:${t.id}`;
                return (
                  <PosterCard
                    key={`${slider.name}-${t.id}`}
                    title={t.name}
                    meta={t.type === 'tv' ? `Serie TV · ${t.seasons_count || 1} st.` : 'Film'}
                    posterUrl={t.poster_url}
                    badgeText={t.sub_ita ? 'SUB ITA' : undefined}
                    isBookmarked={savedIds.has(bid)}
                    isTracking={Boolean(savedMap.get(bid)?.track_releases)}
                    trackTitle={t.type === 'tv' ? 'Segui nuovi episodi in Bookmark' : 'Segui uscita in Bookmark'}
                    onOpen={() => openTitle(t)}
                    onToggleBookmark={() => toggleBookmark(t, false)}
                    onToggleTrack={t.type === 'tv' ? () => toggleTrackTitle(t, false) : undefined}
                  />
                );
              })}
            </div>
          </section>
        ))
      )}
    </div>
  );
}
```

## FILE: src/modules/movies-tv/pages/movies-tv-catalog/README.md
```markdown
# Page: `movies-tv-catalog`

- **Route:** `/movies-tv`
- **Deps:** `useScHome`, `useScUpcoming`, `useScSearch`, `useResolveScDomain`, `PosterCard`, `buildPlayerUrl`
```

## FILE: src/modules/movies-tv/README.md
```markdown
# Module: `movies-tv`

- **Owns:** Catalogo Film, Serie TV e Prossime Uscite da StreamingCommunity con auto-risoluzione dominio Telegram e gestione errore `DOMAIN_UNREACHABLE`.
- **Routes:** `/movies-tv`
- **Data deps:** `/api/v1/sc/home`, `/api/v1/sc/upcoming`, `/api/v1/sc/search`, `/api/v1/sc/domain`
```

## FILE: src/modules/movies-tv/stores/moviesTv.store.ts
```typescript
import { create } from 'zustand';

export type MoviesTvTab = 'catalog' | 'upcoming' | 'history';

export interface IMoviesTvUiState {
  activeTab: MoviesTvTab;
  setActiveTab: (tab: MoviesTvTab) => void;
  reset: () => void;
}

export const useMoviesTvUiStore = create<IMoviesTvUiState>()((set) => ({
  activeTab: 'catalog',
  setActiveTab: (activeTab) => set({ activeTab }),
  reset: () => set({ activeTab: 'catalog' }),
}));
```

## FILE: src/modules/player/components/CastModal.module.css
```css
.backdrop {
  position: fixed;
  inset: 0;
  background-color: rgb(0 0 0 / 68%);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  z-index: 95;
}

.modal {
  width: 100%;
  max-width: 560px;
  max-height: 86vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.titleWrap {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.sub {
  font-size: 12px;
  color: var(--tertiary-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.activeBanner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 6px;
  border: 1px solid var(--accent-fg);
  background-color: var(--side-nav-active-color);
}

.activeInfo {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
}

.section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sectionHead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.sectionTitle {
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--tertiary-text-color);
}

.deviceList {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.deviceRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
}

.deviceMeta {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
}

.deviceText {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.deviceName {
  font-size: 13px;
  font-weight: 600;
  color: var(--primary-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.deviceSub {
  font-size: 11px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.deviceActions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.manualForm {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.input {
  height: 32px;
  padding: 0 9px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.urlRow {
  display: flex;
  align-items: center;
  gap: 6px;
}

.urlBox {
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0 9px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.errorBox {
  padding: 9px 11px;
  border-radius: 6px;
  border: 1px solid var(--destructive-color);
  background-color: rgb(211 47 47 / 12%);
  color: var(--primary-text-color);
  font-size: 12px;
  line-height: 1.45;
  white-space: pre-line;
}

.notice {
  font-size: 12px;
  color: var(--accent-fg);
}
```

## FILE: src/modules/player/components/CastModal.tsx
```tsx
import { type FormEvent, useCallback, useEffect, useState } from 'react';
import { Cast, Check, Copy, Plus, RefreshCw, Square, Trash2, Tv, Wifi, X } from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  ICastDevice,
  ICastMediaPayload,
  ICastPreparedUrls,
  ICastSession,
} from '@/shared/types/scena.types';
import { getSourceLabel } from '@/shared/utils/format';
import styles from './CastModal.module.css';

interface ICastModalProps {
  media: ICastMediaPayload;
  activeSession: ICastSession | null;
  onSessionChange: (session: ICastSession | null) => void;
  onClose: () => void;
}

export function CastModal({ media, activeSession, onSessionChange, onClose }: ICastModalProps) {
  const [devices, setDevices] = useState<ICastDevice[]>([]);
  const [lanIp, setLanIp] = useState('');
  const [prepared, setPrepared] = useState<ICastPreparedUrls | null>(null);
  const [scanning, setScanning] = useState(false);
  const [castingDeviceId, setCastingDeviceId] = useState('');
  const [stopping, setStopping] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [notice, setNotice] = useState('');
  const [copiedKey, setCopiedKey] = useState('');

  const [manualName, setManualName] = useState('');
  const [manualIp, setManualIp] = useState('');
  const [manualPort, setManualPort] = useState('8009');

  const scanDevices = useCallback(async () => {
    setScanning(true);
    setErrorMsg('');
    try {
      const res = await scenaClient.discoverCastDevices();
      setDevices(res.devices || []);
      setLanIp(res.lan_ip || '');
      if (res.active_session !== undefined) {
        onSessionChange(res.active_session);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Errore scansione dispositivi sulla rete.');
    } finally {
      setScanning(false);
    }
  }, [onSessionChange]);

  useEffect(() => {
    void scanDevices();
    scenaClient
      .prepareCastStream(media)
      .then((res) => {
        setPrepared(res);
        if (res.lan_ip) setLanIp(res.lan_ip);
      })
      .catch((err) => {
        setErrorMsg(err instanceof Error ? err.message : 'Impossibile preparare il link LAN.');
      });
  }, [media, scanDevices]);

  const handleCastToDevice = async (dev: ICastDevice) => {
    setCastingDeviceId(dev.id);
    setErrorMsg('');
    setNotice('');
    try {
      const res = await scenaClient.startCast(dev, media);
      onSessionChange(res.session);
      setNotice(`Trasmissione avviata su ${res.session.device_name} (${res.session.player_label}).`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Impossibile avviare la trasmissione.');
    } finally {
      setCastingDeviceId('');
    }
  };

  const handleStopCast = async () => {
    setStopping(true);
    setErrorMsg('');
    try {
      await scenaClient.stopCast();
      onSessionChange(null);
      setNotice('Trasmissione interrotta.');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Errore interruzione trasmissione.');
    } finally {
      setStopping(false);
    }
  };

  const handleAddManual = async (e: FormEvent) => {
    e.preventDefault();
    const ip = manualIp.trim();
    if (!ip) return;
    setErrorMsg('');
    setNotice('');
    try {
      const added = await scenaClient.addManualCastDevice(manualName.trim(), ip, Number(manualPort) || 5555);
      if (added?.device) {
        setDevices((prev) => {
          const rest = prev.filter((d) => d.id !== added.device.id && d.ip !== added.device.ip);
          return [added.device, ...rest];
        });
        setNotice(`Dispositivo aggiunto: ${added.device.name} (${added.device.ip}:${added.device.port})`);
      }
      setManualName('');
      setManualIp('');
      await scanDevices();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Errore salvataggio dispositivo manuale.');
    }
  };

  const handleRemoveManual = async (ip: string) => {
    try {
      await scenaClient.removeManualCastDevice(ip);
      await scanDevices();
    } catch {
      // Ignora errori minori di rimozione
    }
  };

  const handleCopy = async (key: string, value: string) => {
    if (!value) return;
    try {
      if (window.scena?.copyText) await window.scena.copyText(value);
      else await navigator.clipboard.writeText(value);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(''), 1800);
    } catch {
      // Clipboard non disponibile
    }
  };

  return (
    <div className={styles.backdrop} onClick={onClose} role="presentation">
      <div
        className={`ft-card ${styles.modal}`}
        role="dialog"
        aria-modal="true"
        aria-label="Trasmetti contenuto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className={styles.header}>
          <div className={styles.titleWrap}>
            <h2 style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              <Cast size={16} />
              Trasmetti su TV / Dispositivo
            </h2>
            <p className={styles.sub} title={media.title}>
              {getSourceLabel(media.source)} · {media.title}
              {lanIp ? ` · LAN ${lanIp}` : ''}
            </p>
          </div>
          <button
            type="button"
            className="sc-btn-secondary"
            style={{ height: 30, padding: '0 8px' }}
            onClick={onClose}
            aria-label="Chiudi finestra Trasmetti"
          >
            <X size={14} />
          </button>
        </div>

        {activeSession?.active ? (
          <div className={styles.activeBanner}>
            <div className={styles.activeInfo}>
              <strong>
                In trasmissione su {activeSession.device_name} ({activeSession.player_label})
              </strong>
              <span className={styles.sub}>{activeSession.title}</span>
            </div>
            <button
              type="button"
              className="sc-btn-destructive"
              style={{ height: 32, fontSize: 12 }}
              onClick={handleStopCast}
              disabled={stopping}
            >
              <Square size={12} />
              {stopping ? 'Interruzione…' : 'Interrompi'}
            </button>
          </div>
        ) : null}

        {errorMsg ? <div className={styles.errorBox}>{errorMsg}</div> : null}
        {notice ? <p className={styles.notice}>{notice}</p> : null}

        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <span className={styles.sectionTitle}>Dispositivi sulla rete Wi-Fi</span>
            <button
              type="button"
              className="sc-btn-secondary"
              style={{ height: 28, padding: '0 9px', fontSize: 12 }}
              onClick={() => void scanDevices()}
              disabled={scanning}
            >
              <RefreshCw size={12} />
              {scanning ? 'Scansione…' : 'Aggiorna'}
            </button>
          </div>

          {scanning && devices.length === 0 ? (
            <p className={styles.sub}>Ricerca Chromecast / Google TV, Smart TV (DLNA), Fire TV Stick e Kodi…</p>
          ) : devices.length === 0 ? (
            <p className={styles.sub}>
              Nessun dispositivo rilevato automaticamente. Verifica che PC e Chromecast/TV siano sulla stessa rete Wi-Fi
              oppure aggiungi l&apos;IP manualmente qui sotto.
            </p>
          ) : (
            <div className={styles.deviceList}>
              {devices.map((dev) => {
                const isBusy = castingDeviceId === dev.id;
                const isCurrent = Boolean(activeSession?.active && activeSession.ip === dev.ip);
                return (
                  <div key={dev.id} className={styles.deviceRow}>
                    <div className={styles.deviceMeta}>
                      {dev.kind === 'chromecast' ? (
                        <Cast size={16} />
                      ) : dev.kind === 'dlna' ? (
                        <Tv size={16} />
                      ) : (
                        <Wifi size={16} />
                      )}
                      <div className={styles.deviceText}>
                        <span className={styles.deviceName}>{dev.name}</span>
                        <span className={styles.deviceSub}>
                          {dev.model} · {dev.ip}:{dev.port}
                        </span>
                      </div>
                    </div>
                    <div className={styles.deviceActions}>
                      {dev.manual ? (
                        <button
                          type="button"
                          className="sc-btn-secondary"
                          style={{ height: 30, padding: '0 8px' }}
                          onClick={() => void handleRemoveManual(dev.ip)}
                          title="Rimuovi dispositivo salvato"
                        >
                          <Trash2 size={12} />
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="sc-btn-primary"
                        style={{ height: 30, padding: '0 10px', fontSize: 12 }}
                        onClick={() => void handleCastToDevice(dev)}
                        disabled={Boolean(castingDeviceId)}
                      >
                        <Cast size={12} />
                        {isBusy ? 'Invio…' : isCurrent ? 'Rinvia' : 'Trasmetti'}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section className={styles.section}>
          <span className={styles.sectionTitle}>Aggiungi Chromecast / Firestick / Android TV / Kodi per IP</span>
          <form className={styles.manualForm} onSubmit={handleAddManual}>
            <input
              type="text"
              className={styles.input}
              style={{ flex: '1 1 130px' }}
              value={manualName}
              onChange={(e) => setManualName(e.target.value)}
              placeholder="Nome (es. Chromecast Salotto)"
            />
            <input
              type="text"
              className={styles.input}
              style={{ width: 136 }}
              value={manualIp}
              onChange={(e) => setManualIp(e.target.value)}
              placeholder="IP (192.168.1.x)"
              required
            />
            <select
              className={styles.input}
              aria-label="Tipo / Porta dispositivo"
              value={manualPort}
              onChange={(e) => setManualPort(e.target.value)}
            >
              <option value="8009">Chromecast (8009)</option>
              <option value="5555">Firestick / ADB (5555)</option>
              <option value="8080">Kodi (8080)</option>
            </select>
            <button type="submit" className="sc-btn-secondary" style={{ height: 32, fontSize: 12 }}>
              <Plus size={13} />
              Salva
            </button>
          </form>
        </section>

        {prepared ? (
          <section className={styles.section}>
            <span className={styles.sectionTitle}>Link diretto LAN (Browser TV / VLC / Tablet)</span>
            <div className={styles.urlRow}>
              <input
                type="text"
                readOnly
                className={styles.urlBox}
                value={prepared.player_page_url}
                aria-label="URL Player TV LAN"
                onFocus={(e) => e.currentTarget.select()}
              />
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 32, padding: '0 10px', fontSize: 12 }}
                onClick={() => void handleCopy('player', prepared.player_page_url)}
              >
                {copiedKey === 'player' ? <Check size={13} /> : <Copy size={13} />}
                {copiedKey === 'player' ? 'Copiato' : 'Player TV'}
              </button>
            </div>
            {media.stream_type !== 'embed' ? (
              <div className={styles.urlRow}>
                <input
                  type="text"
                  readOnly
                  className={styles.urlBox}
                  value={prepared.stream_url}
                  aria-label="URL Stream diretto LAN"
                  onFocus={(e) => e.currentTarget.select()}
                />
                <button
                  type="button"
                  className="sc-btn-secondary"
                  style={{ height: 32, padding: '0 10px', fontSize: 12 }}
                  onClick={() => void handleCopy('stream', prepared.stream_url)}
                >
                  {copiedKey === 'stream' ? <Check size={13} /> : <Copy size={13} />}
                  {copiedKey === 'stream' ? 'Copiato' : 'Stream VLC'}
                </button>
              </div>
            ) : null}
          </section>
        ) : null}
      </div>
    </div>
  );
}
```

## FILE: src/modules/player/hooks/playerKeys.ts
```typescript
import type { IPlayerTarget } from '@/shared/types/scena.types';

export const playerKeys = {
  all: ['player'] as const,
  stream: (target: IPlayerTarget | null, quality: string, sportStreamIdx: number) =>
    [...playerKeys.all, 'stream', target, quality, sportStreamIdx] as const,
  scDetail: (titleId: number, slug: string, season?: number) =>
    [...playerKeys.all, 'sc-detail', titleId, slug, season ?? 1] as const,
  animeEpisodes: (slug: string) => [...playerKeys.all, 'anime-episodes', slug] as const,
  twitchVods: (channel: string) => [...playerKeys.all, 'twitch-vods', channel] as const,
} as const;
```

## FILE: src/modules/player/hooks/usePlayerData.ts
```typescript
import { useQuery } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IPlayerTarget } from '@/shared/types/scena.types';
import { playerKeys } from './playerKeys';

export interface INormalizedPlayback {
  streamType: 'hls' | 'mp4' | 'split' | 'embed';
  fallbackReason?: string;
  ageRestricted?: boolean;
  requiresAuth?: boolean;
  resolvedDomain?: string;
  playbackUrl: string;
  backupPlaybackUrl?: string;
  embedUrl?: string;
  audioUrl?: string;
  isLive: boolean;
  durationSec?: number;
  title: string;
  subtitle: string;
  channelId?: string;
  description?: string;
  explicitQualities: Array<{ label: string; value: string }>;
  activeQualityValue: string;
}

export function usePlayerStream(
  target: IPlayerTarget | null,
  preferredTwitchQuality: string,
  sportStreamIndex: number
) {
  const isLiveTarget =
    (target?.source === 'twitch' && !target.vodId) || target?.source === 'sport';
  return useQuery<INormalizedPlayback>({
    queryKey: playerKeys.stream(target, preferredTwitchQuality, sportStreamIndex),
    enabled: Boolean(target),
    retry: 0,
    staleTime: isLiveTarget ? 0 : 60_000,
    gcTime: isLiveTarget ? 0 : 5 * 60_000,
    refetchOnMount: isLiveTarget ? 'always' : true,
    queryFn: async () => {
      if (!target) throw new Error('Nessun contenuto selezionato.');

      if (target.source === 'youtube') {
        const res = await scenaClient.getYouTubeStream(target.mediaId);
        return {
          streamType: res.stream_type,
          fallbackReason: res.fallback_reason || '',
          ageRestricted: Boolean(res.age_restricted),
          requiresAuth: Boolean(res.requires_auth),
          playbackUrl: res.playback_url,
          embedUrl: res.embed_url,
          audioUrl: res.audio_url,
          isLive: res.is_live,
          durationSec: res.duration_sec || 0,
          title: res.title || target.title,
          subtitle: res.author || target.subtitle || 'YouTube',
          channelId: res.channel_id || '',
          description: res.description,
          explicitQualities: res.qualities.map((q) => ({ label: q.label, value: q.url })),
          activeQualityValue: res.playback_url,
        };
      }

      if (target.source === 'twitch') {
        if (target.vodId) {
          const res = await scenaClient.getTwitchVodStream(target.vodId, target.mediaId, preferredTwitchQuality);
          return {
            streamType: 'hls',
            playbackUrl: res.playback_url,
            isLive: false,
            title: target.title,
            subtitle: `${target.mediaId} · VOD Twitch`,
            explicitQualities: res.qualities.map((q) => ({ label: q, value: q })),
            activeQualityValue: res.quality,
          };
        }
        const res = await scenaClient.getTwitchLiveStream(target.mediaId, preferredTwitchQuality);
        return {
          streamType: 'hls',
          playbackUrl: res.playback_url,
          backupPlaybackUrl: res.backup_playback_url,
          isLive: true,
          title: res.title || target.title,
          subtitle: `${res.display_name || target.mediaId}${res.game ? ` · ${res.game}` : ''}`,
          explicitQualities: res.qualities.map((q) => ({ label: q, value: q })),
          activeQualityValue: res.quality,
        };
      }

      if (target.source === 'sport') {
        const matchId = Number(target.mediaId);
        const res = await scenaClient.getSportStream(matchId, target.sportType || 1, sportStreamIndex);
        return {
          streamType: res.stream_type,
          playbackUrl: res.playback_url,
          isLive: Boolean(res.match?.is_live ?? true),
          title: res.match?.event_title || target.title,
          subtitle: res.match?.league_name || target.subtitle || 'Sport Live',
          explicitQualities: res.available_streams.map((s) => ({
            label: s.label,
            value: String(s.index),
          })),
          activeQualityValue: String(res.stream_index),
        };
      }

      if (target.source === 'anime') {
        const slug = target.slug || target.mediaId.split(':')[0];
        const epNum = target.episodeNumber || Number(target.mediaId.split(':')[1]) || 1;
        const lang = target.lang || 'SUB_ITA';
        const res = await scenaClient.getAnimeStream(slug, epNum, lang);
        return {
          streamType: res.stream_type,
          playbackUrl: res.playback_url,
          isLive: false,
          title: `${res.title} — Ep. ${res.episode_number}`,
          subtitle: `${res.episode_title} · ${res.language.replace('_', ' ')}${res.quality ? ` · ${res.quality}` : ''}`,
          explicitQualities: [],
          activeQualityValue: res.quality || 'Auto',
        };
      }

      if (target.source === 'movies_tv') {
        const titleId = Number(target.mediaId.split(':')[0]);
        const res = await scenaClient.getScStream(titleId, target.episodeId);
        return {
          streamType: 'hls',
          resolvedDomain: (res as unknown as { domain?: string }).domain || '',
          playbackUrl: res.playback_url,
          isLive: false,
          title: target.title,
          subtitle: target.subtitle || (res.can_play_fhd ? 'StreamingCommunity · Full HD' : 'StreamingCommunity'),
          explicitQualities: [],
          activeQualityValue: 'Auto',
        };
      }

      // Qualsiasi futuro modulo generico installato dallo Store
      const gen = await scenaClient.resolveGenericModule(target.source, target.mediaId);
      return {
        streamType: (gen.stream_type as INormalizedPlayback['streamType']) || 'hls',
        playbackUrl: String(gen.playback_url || ''),
        isLive: Boolean(gen.is_live),
        title: String(gen.title || target.title),
        subtitle: String(gen.subtitle || target.source),
        explicitQualities: [],
        activeQualityValue: 'Auto',
      };
    },
  });
}

export function useScTitleDetailForPlayer(target: IPlayerTarget | null) {
  const titleId = target?.source === 'movies_tv' ? Number(target.mediaId.split(':')[0]) : 0;
  const slug = target?.slug || '';
  return useQuery({
    queryKey: playerKeys.scDetail(titleId, slug, target?.seasonNumber),
    enabled: Boolean(target?.source === 'movies_tv' && titleId > 0 && slug),
    staleTime: 120_000,
    queryFn: () => scenaClient.getScTitleDetail(titleId, slug, target?.seasonNumber),
  });
}

export function useAnimeEpisodesForPlayer(target: IPlayerTarget | null) {
  const slug = target?.source === 'anime' ? target.slug || target.mediaId.split(':')[0] : '';
  return useQuery({
    queryKey: playerKeys.animeEpisodes(slug),
    enabled: Boolean(target?.source === 'anime' && slug),
    staleTime: 120_000,
    queryFn: () => scenaClient.getAnimeEpisodes(slug),
  });
}

export function useTwitchVodsForPlayer(channel: string, enabled: boolean) {
  return useQuery({
    queryKey: playerKeys.twitchVods(channel),
    enabled: Boolean(channel && enabled),
    staleTime: 120_000,
    queryFn: () => scenaClient.getTwitchVods(channel),
  });
}
```

## FILE: src/modules/player/index.ts
```typescript
// Pages
export { PlayerPage } from './pages/player-view';

// Store
export { usePlayerUiStore } from './stores/player.store';
export type { IPlayerUiState } from './stores/player.store';

// URL helpers
export { buildPlayerUrl, parsePlayerTarget } from './utils/playerUrl';
```

## FILE: src/modules/player/pages/player-view/index.ts
```typescript
export { PlayerPage } from './player-view';
```

## FILE: src/modules/player/pages/player-view/player-view.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 1460px;
  margin: 0 auto;
  width: 100%;
}

.stageLayout {
  position: relative;
  display: flex;
  align-items: stretch;
  gap: 12px;
  width: 100%;
}

.stageLayoutFullscreen {
  position: relative;
  width: 100vw;
  height: 100vh;
  background-color: #000000;
  gap: 0;
  overflow: hidden;
}

.playerColumn {
  position: relative;
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.stageLayoutFullscreen .playerColumn {
  height: 100%;
  gap: 0;
}

.stageLayoutFullscreen > aside {
  height: 100vh;
  max-height: 100vh;
  border-radius: 0;
  border-top: none;
  border-bottom: none;
  border-right: none;
}

.stageLayoutFullscreen .playerFrame {
  aspect-ratio: auto;
  flex: 1;
  width: 100%;
  height: 100%;
  border: none;
  border-radius: 0;
  background-color: #000000;
}

.stageLayoutFullscreen .controlsBar {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 30;
  border: none;
  border-top: 1px solid rgb(255 255 255 / 12%);
  border-radius: 0;
  padding: 18px 18px 14px;
  background: linear-gradient(to top, rgb(10 10 14 / 94%) 0%, rgb(10 10 14 / 80%) 72%, rgb(10 10 14 / 0%) 100%);
  transition: opacity 200ms ease, transform 200ms ease;
}

.controlsBarHidden {
  opacity: 0;
  transform: translateY(10px);
  pointer-events: none;
}

.vodOverlayHud {
  position: absolute;
  inset: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 44px;
  pointer-events: none;
  transition: opacity 180ms ease;
}

.vodOverlayHudHidden {
  opacity: 0;
}

.vodHudBtn {
  pointer-events: auto;
  width: 68px;
  height: 68px;
  border-radius: 50%;
  border: 1px solid rgb(255 255 255 / 22%);
  background-color: rgb(15 15 22 / 72%);
  color: #ffffff;
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
  transition: transform 120ms ease, background-color 120ms ease, border-color 120ms ease;
}

.vodHudBtn:hover {
  transform: scale(1.08);
  background-color: rgb(103 58 183 / 88%);
  border-color: var(--accent-fg);
}

.vodHudBtnCenter {
  width: 78px;
  height: 78px;
}

.seekFeedbackBadge {
  position: absolute;
  top: 20px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 25;
  padding: 6px 14px;
  border-radius: 6px;
  background-color: rgb(15 15 22 / 86%);
  border: 1px solid var(--accent-fg);
  color: #ffffff;
  font-size: 13px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}

.clipToast {
  position: absolute;
  top: 16px;
  right: 16px;
  z-index: 40;
  width: min(360px, calc(100% - 32px));
  padding: 12px;
  border-radius: 6px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--accent-fg);
  display: flex;
  flex-direction: column;
  gap: 8px;
  box-shadow: 0 8px 24px rgb(0 0 0 / 55%);
}

.clipToastHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
}

.clipToastActions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.livePillBtn {
  border: none;
  padding: 3px 8px;
  border-radius: 4px;
  background-color: var(--live-color);
  color: var(--on-media-text-color);
  font-size: 11px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  font-variant-numeric: tabular-nums;
}

.livePillBtnBehind {
  background-color: var(--search-bar-color);
  border: 1px solid var(--live-color);
  color: var(--primary-text-color);
}

.stageCursorHidden,
.stageCursorHidden *,
.playerCursorHidden,
.playerCursorHidden * {
  cursor: none !important;
}

.wpChatPanel {
  width: 310px;
  min-width: 280px;
  max-height: 620px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wpChatMessages {
  flex: 1;
  min-height: 220px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  font-size: 13px;
}

.wpChatForm {
  display: flex;
  gap: 6px;
}

.wpChatInput {
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 13px;
}

@media (max-width: 1040px) {
  .stageLayout {
    flex-direction: column;
  }
  .wpChatPanel {
    width: 100%;
    max-height: 320px;
  }
}

.playerFrame {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  background-color: var(--player-backdrop-color);
  border-radius: 6px;
  overflow: hidden;
  border: 1px solid var(--border-subtle-color);
  display: flex;
  flex-direction: column;
}

.video {
  width: 100%;
  height: 100%;
  display: block;
  object-fit: contain;
  background-color: var(--player-backdrop-color);
}

.hiddenAudio {
  display: none;
}

.loadingOverlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  background-color: var(--player-backdrop-color);
  color: var(--on-media-text-color);
  font-size: 13px;
}

.controlsBar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
}

.seekRow {
  display: flex;
  align-items: center;
  gap: 10px;
}

.seekRange {
  flex: 1;
  height: 6px;
  accent-color: var(--accent-fg);
  cursor: pointer;
}

.timeText {
  font-size: 12px;
  color: var(--secondary-text-color);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.livePill {
  padding: 2px 6px;
  border-radius: 4px;
  background-color: var(--live-color);
  color: var(--on-media-text-color);
  font-size: 11px;
  font-weight: 500;
}

.controlsRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.controlsLeft,
.controlsRight {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ctrlBtn {
  height: 32px;
  min-width: 32px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
}

.ctrlBtn:hover:not(:disabled) {
  border-color: var(--accent-fg);
}

.ctrlBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.volumeRange {
  width: 84px;
  accent-color: var(--accent-fg);
  cursor: pointer;
}

.select {
  height: 32px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.select:focus {
  outline: none;
  border-color: var(--accent-fg);
}

.metaCard {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.metaTop {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.metaTextCol {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sourceMeta {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.description {
  font-size: 14px;
  color: var(--secondary-text-color);
  line-height: 1.45;
  white-space: pre-line;
  max-height: 120px;
  overflow-y: auto;
}

.episodeSection {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.episodeHeader {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.episodeGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 8px;
}

.episodeBtn {
  padding: 10px 12px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.episodeBtn:hover {
  border-color: var(--accent-fg);
}

.episodeBtnActive {
  border-color: var(--accent-fg);
  background-color: var(--side-nav-active-color);
}

.episodeNum {
  font-size: 11px;
  font-weight: 600;
  color: var(--accent-fg);
  font-variant-numeric: tabular-nums;
}

.episodeTitle {
  font-size: 13px;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.vodGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}

.wpMiniPill {
  height: 32px;
  padding: 0 10px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.wpMiniPillActive {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.resumePromptBar {
  position: absolute;
  left: 50%;
  bottom: 18px;
  transform: translateX(-50%);
  z-index: 25;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-radius: 12px;
  background: rgba(18, 13, 32, 0.94);
  border: 1px solid var(--purple-outline-hover);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.58), 0 0 20px rgba(168, 85, 247, 0.3);
  backdrop-filter: blur(8px);
}

.resumePromptText {
  font-size: 13px;
  color: #f5f3ff;
  white-space: nowrap;
}

.resumePromptActions {
  display: flex;
  align-items: center;
  gap: 8px;
}
```

## FILE: src/modules/player/pages/player-view/player-view.tsx
```tsx
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import Hls from 'hls.js';
import {
  Bell,
  BellRing,
  Bookmark,
  Cast,
  Check,
  Copy,
  ExternalLink,
  Film,
  FolderOpen,
  Maximize,
  MessageSquare,
  Minimize,
  Pause,
  PictureInPicture2,
  Play,
  Radio,
  RotateCcw,
  RotateCw,
  Scissors,
  Send,
  Settings,
  Users,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { TwitchChatPanel, TwixySettingsModal } from '@/modules/twitch';
import { YouTubeAuthModal } from '@/modules/youtube';
import {
  WatchPartyBar,
  subscribeWatchPartyRemoteEvent,
  useWatchPartyActions,
  useWatchPartyState,
} from '@/modules/watch-party';
import { ScenaApiException, scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { watchHistoryKeys } from '@/shared/hooks/useWatchHistory';
import type {
  ICastMediaPayload,
  ICastSession,
  ISportMatchDetails,
  ITwitchClipResult,
} from '@/shared/types/scena.types';
import { formatDuration, getSourceLabel } from '@/shared/utils/format';
import { CastModal } from '../../components/CastModal';
import {
  useAnimeEpisodesForPlayer,
  usePlayerStream,
  useScTitleDetailForPlayer,
  useTwitchVodsForPlayer,
} from '../../hooks/usePlayerData';
import { usePlayerUiStore } from '../../stores/player.store';
import { buildPlayerUrl, parsePlayerTarget } from '../../utils/playerUrl';
import styles from './player-view.module.css';

interface ITrackOption {
  index: number;
  label: string;
}

export function PlayerPage() {
  const location = useLocation();
  const navigate = useNavigate();

  const target = useMemo(() => parsePlayerTarget(location.search), [location.search]);

  const volume = usePlayerUiStore((s) => s.volume);
  const muted = usePlayerUiStore((s) => s.muted);
  const preferredTwitchQuality = usePlayerUiStore((s) => s.preferredTwitchQuality);
  const selectedSportStreamIndex = usePlayerUiStore((s) => s.selectedSportStreamIndex);
  const showTwitchVodsFallback = usePlayerUiStore((s) => s.showTwitchVodsFallback);
  const setVolume = usePlayerUiStore((s) => s.setVolume);
  const setMuted = usePlayerUiStore((s) => s.setMuted);
  const setPreferredTwitchQuality = usePlayerUiStore((s) => s.setPreferredTwitchQuality);
  const setSelectedSportStreamIndex = usePlayerUiStore((s) => s.setSelectedSportStreamIndex);
  const setShowTwitchVodsFallback = usePlayerUiStore((s) => s.setShowTwitchVodsFallback);

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const ytIframeRef = useRef<HTMLIFrameElement | null>(null);
  const ytTimeRef = useRef<number>(0);
  const ytTimeAtRef = useRef<number>(0);
  const ytPausedRef = useRef<boolean>(false);
  const ytReadyRef = useRef<boolean>(false);
  const pendingYtSyncRef = useRef<{
    cmd: 'play' | 'pause' | 'seek' | 'sync';
    sec?: number;
    paused?: boolean;
    threshold?: number;
    forceSeek?: boolean;
  } | null>(null);
  const wpLeaderAnchorRef = useRef<{
    baseSec: number;
    receivedAtMs: number;
    paused: boolean;
  } | null>(null);
  const pendingPostSeekCatchupRef = useRef<boolean>(false);
  const leaderSeekPendingPlayRef = useRef<boolean>(false);
  const frameRef = useRef<HTMLDivElement | null>(null);
  const hlsRef = useRef<Hls | null>(null);
  const suppressSyncRef = useRef(false);
  const lastBroadcastTargetKeyRef = useRef('');
  const pausedAtRef = useRef<number>(0);
  const hudTimerRef = useRef<number | null>(null);
  const seekFeedbackTimerRef = useRef<number | null>(null);
  const seekAccumRef = useRef<number>(0);
  const hudHoveringControlsRef = useRef(false);
  const vodSectionRef = useRef<HTMLElement | null>(null);
  const resumePromptPendingRef = useRef(false);
  const resumeCheckedKeyRef = useRef('');

  const [resumePromptSec, setResumePromptSec] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isPip, setIsPip] = useState(false);
  const [showTwitchChat, setShowTwitchChat] = useState(true);
  const [showTwixySettings, setShowTwixySettings] = useState(false);
  const [showYtAuthModal, setShowYtAuthModal] = useState(false);
  const [showCastModal, setShowCastModal] = useState(false);
  const [castSession, setCastSession] = useState<ICastSession | null>(null);
  const [showTwitchVodsDrawer, setShowTwitchVodsDrawer] = useState(false);
  const [liveLatencySec, setLiveLatencySec] = useState<number | null>(null);
  const [hudVisible, setHudVisible] = useState(true);
  const [seekFeedback, setSeekFeedback] = useState('');
  const [clipStudioOpen, setClipStudioOpen] = useState(false);
  const [clipDurationSec, setClipDurationSec] = useState(30);
  const [clipBufferSec, setClipBufferSec] = useState<number | null>(null);
  const [clipCreating, setClipCreating] = useState(false);
  const [clipResult, setClipResult] = useState<ITwitchClipResult | null>(null);
  const [clipError, setClipError] = useState('');
  const [clipCopied, setClipCopied] = useState(false);
  const [showWpChat, setShowWpChat] = useState(false);
  const [wpChatDraft, setWpChatDraft] = useState('');
  const [sportDetails, setSportDetails] = useState<ISportMatchDetails | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [playbackError, setPlaybackError] = useState<string | null>(null);
  const [hlsLevels, setHlsLevels] = useState<ITrackOption[]>([]);
  const [activeHlsLevel, setActiveHlsLevel] = useState(-1);
  const [audioTracks, setAudioTracks] = useState<ITrackOption[]>([]);
  const [activeAudioTrack, setActiveAudioTrack] = useState(-1);
  const [subtitleTracks, setSubtitleTracks] = useState<ITrackOption[]>([]);
  const [activeSubtitleTrack, setActiveSubtitleTrack] = useState(-1);
  const [youtubeOverrideUrl, setYoutubeOverrideUrl] = useState('');
  const [youtubeUseEmbedFallback, setYoutubeUseEmbedFallback] = useState(false);
  const [youtubeRuntimeFallbackReason, setYoutubeRuntimeFallbackReason] = useState('');
  const [diagOpen, setDiagOpen] = useState(false);
  const [diagHlsErrors, setDiagHlsErrors] = useState<string[]>([]);
  const [diagHttpStatuses, setDiagHttpStatuses] = useState<string[]>([]);
  const [twitchBackupUrl, setTwitchBackupUrl] = useState('');
  const [resolvingDomain, setResolvingDomain] = useState(false);

  const { data: wpState } = useWatchPartyState();
  const isWpGuest = Boolean(wpState?.connected && !wpState.is_leader);
  const { sendMedia, sendControl, sendChat } = useWatchPartyActions();
  const sendMediaRef = useRef(sendMedia);
  const sendControlRef = useRef(sendControl);
  sendMediaRef.current = sendMedia;
  sendControlRef.current = sendControl;
  const { data: bookmarksData } = useBookmarks();
  const { upsert: upsertBookmark, remove: removeBookmark } = useBookmarkMutations();
  const queryClient = useQueryClient();

  const streamQuery = usePlayerStream(target, preferredTwitchQuality, selectedSportStreamIndex);
  const scDetailQuery = useScTitleDetailForPlayer(target);
  const animeEpisodesQuery = useAnimeEpisodesForPlayer(target);

  const apiErr = streamQuery.error instanceof ScenaApiException ? streamQuery.error : null;
  const isTwitchOffline = target?.source === 'twitch' && apiErr?.code === 'CHANNEL_OFFLINE';
  const twitchVodsQuery = useTwitchVodsForPlayer(
    target?.source === 'twitch' ? target.mediaId : '',
    target?.source === 'twitch' && ((isTwitchOffline && showTwitchVodsFallback) || showTwitchVodsDrawer)
  );

  // Calcola l'ID cronologia coerente con backend/watch_history.py
  const currentHistoryEntryId = useMemo(() => {
    if (!target) return '';
    if (target.source === 'twitch') {
      return target.vodId
        ? `twitch:vod:${target.vodId}`
        : `twitch:live:${target.mediaId.toLowerCase()}`;
    }
    if (target.source === 'anime') {
      const base = target.slug || target.mediaId.split(':')[0];
      return target.episodeNumber ? `anime:${base}:ep:${target.episodeNumber}` : `anime:${target.mediaId}`;
    }
    if (target.source === 'movies_tv') {
      const cleanId = target.mediaId.split(':')[0];
      const isTv =
        target.mediaType === 'tv' ||
        scDetailQuery.data?.title?.type === 'tv' ||
        Boolean(target.episodeId || target.episodeNumber);
      if (isTv) {
        const s = target.seasonNumber || scDetailQuery.data?.title?.current_season || 1;
        if (target.episodeNumber) return `movies_tv:tv:${cleanId}:s${s}:e${target.episodeNumber}`;
        if (target.episodeId) return `movies_tv:tv:${cleanId}:ep${target.episodeId}`;
      }
      return `movies_tv:movie:${cleanId}`;
    }
    return `${target.source}:${target.mediaId}`;
  }, [
    target,
    scDetailQuery.data?.title?.type,
    scDetailQuery.data?.title?.current_season,
  ]);

  // Se l'utente apre un contenuto NON dalla cronologia (startPosSec assente), controlla se esiste un minutaggio salvato e chiedi "Vuoi riprendere da X?"
  useEffect(() => {
    if (!target || !currentHistoryEntryId) {
      setResumePromptSec(null);
      resumePromptPendingRef.current = false;
      return;
    }
    if (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv' && !target.episodeId) {
      return;
    }
    const isLive = Boolean(streamQuery.data?.isLive || (target.source === 'twitch' && !target.vodId) || target.source === 'sport');
    const isWpPeer = Boolean(wpState?.connected && !wpState.is_leader);
    if (isLive || isWpPeer || (target.startPosSec && target.startPosSec > 0)) {
      setResumePromptSec(null);
      resumePromptPendingRef.current = false;
      return;
    }

    const checkKey = `${currentHistoryEntryId}:${target.startPosSec || 0}`;
    if (resumeCheckedKeyRef.current === checkKey) return;
    resumeCheckedKeyRef.current = checkKey;

    let alive = true;
    scenaClient
      .getWatchHistory(target.source, 250)
      .then((res) => {
        if (!alive) return;
        const found = (res.items || []).find((it) => it.id === currentHistoryEntryId);
        if (!found) return;
        const savedSec = Number(found.progress_sec || 0);
        const durSec = Number(found.duration_sec || 0);
        const alreadyFinished = durSec > 60 && savedSec >= durSec - 10;
        if (savedSec >= 8 && !alreadyFinished) {
          resumePromptPendingRef.current = true;
          setResumePromptSec(savedSec);
        }
      })
      .catch(() => {});

    return () => {
      alive = false;
    };
  }, [
    target,
    currentHistoryEntryId,
    streamQuery.data?.isLive,
    scDetailQuery.data?.title?.type,
    wpState?.connected,
    wpState?.is_leader,
  ]);

  // Registra automaticamente nella cronologia per-app (YouTube, Twitch Live/VOD, Anime per episodio, Film & Serie TV per episodio, Sport)
  // Salva subito su pausa, seek, chiusura e ogni 8 secondi per riprendere sempre dal punto esatto
  useEffect(() => {
    if (!target) return;
    if (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv' && !target.episodeId) {
      return;
    }

    const isLive = Boolean(streamQuery.data?.isLive || (target.source === 'twitch' && !target.vodId) || target.source === 'sport');

    const buildPayload = (progSec: number, durSec: number, forceProgress = false) => {
      const isTv =
        target.source === 'movies_tv' &&
        (target.mediaType === 'tv' ||
          scDetailQuery.data?.title?.type === 'tv' ||
          Boolean(target.episodeId || target.episodeNumber));
      const cleanId =
        target.source === 'movies_tv' ? target.mediaId.split(':')[0] : target.mediaId;
      const scSeason = target.seasonNumber || scDetailQuery.data?.title?.current_season || 1;
      const scEpObj =
        isTv && target.episodeId
          ? scDetailQuery.data?.title?.episodes?.find((e) => e.id === target.episodeId)
          : undefined;
      const computedTitle =
        target.source === 'movies_tv'
          ? scDetailQuery.data?.title?.name || target.title
          : streamQuery.data?.title || target.title;
      const computedSubtitle =
        target.source === 'anime'
          ? target.episodeNumber
            ? `Episodio ${target.episodeNumber}${target.lang ? ` · ${target.lang}` : ''}`
            : target.subtitle || 'Anime'
          : isTv
            ? `S${String(scSeason).padStart(2, '0')} E${String(target.episodeNumber || scEpObj?.number || 1).padStart(2, '0')}${scEpObj?.name ? ` · ${scEpObj.name}` : ''}`
            : target.source === 'movies_tv'
              ? 'Film'
              : target.source === 'twitch' && target.vodId
                ? target.subtitle || `${target.mediaId} · VOD Twitch`
                : streamQuery.data?.subtitle || target.subtitle || target.mediaId;

      return {
        source: target.source,
        kind:
          target.source === 'twitch'
            ? target.vodId
              ? 'vod'
              : 'live'
            : target.source === 'anime'
              ? 'episode'
              : isTv
                ? 'episode'
                : target.source === 'movies_tv'
                  ? 'movie'
                  : 'video',
        media_id: cleanId,
        title: computedTitle,
        subtitle: computedSubtitle,
        cover_url:
          target.coverUrl ||
          scDetailQuery.data?.title?.poster_url ||
          '',
        slug: target.slug || scDetailQuery.data?.title?.slug || '',
        media_type: target.source === 'movies_tv' ? (isTv ? 'tv' : 'movie') : target.mediaType || '',
        season_number: isTv ? scSeason : null,
        episode_id: isTv ? (target.episodeId ?? null) : null,
        episode_number:
          target.source === 'anime' || isTv ? (target.episodeNumber ?? scEpObj?.number ?? null) : null,
        lang: target.lang || '',
        vod_id: target.vodId || '',
        channel: target.source === 'twitch' ? target.mediaId : '',
        progress_sec: Math.max(0, Math.floor(progSec)),
        duration_sec: Math.max(0, Math.floor(durSec)),
        ...(forceProgress ? { force_progress: true } : {}),
        extra: {
          sportType: target.sportType,
          sportStreamIndex: target.sportStreamIndex,
        },
      };
    };

    const readPosition = (): { cur: number; dur: number } => {
      if (isLive) return { cur: 0, dur: 0 };
      if (target.source === 'youtube' && ytTimeRef.current > 0 && (!videoRef.current || !videoRef.current.currentTime)) {
        return { cur: ytTimeRef.current, dur: Number(streamQuery.data?.durationSec || 0) };
      }
      const videoEl = videoRef.current;
      const cur = videoEl && Number.isFinite(videoEl.currentTime) ? videoEl.currentTime : 0;
      const dur =
        videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0
          ? videoEl.duration
          : Number(streamQuery.data?.durationSec || 0);
      return { cur, dur };
    };

    const pushProgress = (allowWhenPromptOpen = false) => {
      if (!allowWhenPromptOpen && resumePromptPendingRef.current) return;
      const { cur, dur } = readPosition();
      const sendCur = resumePromptPendingRef.current ? 0 : cur;
      scenaClient
        .recordWatchHistory(buildPayload(sendCur, dur))
        .then((res) => {
          if (res.recorded) {
            queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
          }
        })
        .catch(() => {});
    };

    // Prima registrazione (non sovrascrive un progress_sec esistente se cur=0)
    pushProgress(true);

    const videoEl = videoRef.current;
    const onImmediateSave = () => {
      if (isLive || resumePromptPendingRef.current) return;
      const { cur, dur } = readPosition();
      if (cur > 2) {
        scenaClient
          .recordWatchHistory(buildPayload(cur, dur, true))
          .then((res) => {
            if (res.recorded) {
              queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
            }
          })
          .catch(() => {});
      }
    };

    if (!isLive && videoEl) {
      videoEl.addEventListener('pause', onImmediateSave);
      videoEl.addEventListener('seeked', onImmediateSave);
    }
    window.addEventListener('beforeunload', onImmediateSave);

    const timer = isLive ? null : window.setInterval(() => pushProgress(false), 8_000);

    return () => {
      if (timer !== null) window.clearInterval(timer);
      if (videoEl) {
        videoEl.removeEventListener('pause', onImmediateSave);
        videoEl.removeEventListener('seeked', onImmediateSave);
      }
      window.removeEventListener('beforeunload', onImmediateSave);
      if (!isLive && !resumePromptPendingRef.current) {
        const { cur, dur } = readPosition();
        if (cur > 2) {
          scenaClient
            .recordWatchHistory(buildPayload(cur, dur, true))
            .then(() => {
              queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
            })
            .catch(() => {});
        }
      }
    };
  }, [
    target?.source,
    target?.mediaId,
    target?.slug,
    target?.mediaType,
    target?.seasonNumber,
    target?.episodeId,
    target?.episodeNumber,
    target?.lang,
    target?.vodId,
    target?.title,
    target?.subtitle,
    target?.coverUrl,
    streamQuery.data?.title,
    streamQuery.data?.subtitle,
    streamQuery.data?.isLive,
    streamQuery.data?.durationSec,
    scDetailQuery.data?.title?.name,
    scDetailQuery.data?.title?.type,
    scDetailQuery.data?.title?.poster_url,
    queryClient,
  ]);

  // Controlla se esiste già una sessione Cast attiva
  useEffect(() => {
    scenaClient
      .getCastStatus()
      .then((res) => setCastSession(res.session || null))
      .catch(() => {});
  }, []);

  // Reset per-target overrides
  useEffect(() => {
    setYoutubeOverrideUrl('');
    setYoutubeUseEmbedFallback(false);
    setYoutubeRuntimeFallbackReason('');
    setDiagHlsErrors([]);
    setDiagHttpStatuses([]);
    setPlaybackError(null);
    setTwitchBackupUrl('');
    setShowTwitchVodsFallback(false);
    setClipStudioOpen(false);
    setClipResult(null);
    setClipError('');
    setClipBufferSec(null);
    setResumePromptSec(null);
    resumePromptPendingRef.current = false;
    resumeCheckedKeyRef.current = '';
    ytReadyRef.current = false;
    ytTimeRef.current = target?.startPosSec || 0;
    ytTimeAtRef.current = 0;
    ytPausedRef.current = Boolean(target?.startPaused);
    pendingYtSyncRef.current = null;
    wpLeaderAnchorRef.current = null;
    pendingPostSeekCatchupRef.current = false;
    leaderSeekPendingPlayRef.current = false;
  }, [target?.source, target?.mediaId, target?.episodeId, target?.episodeNumber, target?.vodId, setShowTwitchVodsFallback]);

  // Se l'utente apre una Serie TV senza episodeId, seleziona automaticamente il 1° episodio della stagione
  useEffect(() => {
    if (
      target?.source === 'movies_tv' &&
      !target.episodeId &&
      scDetailQuery.data?.title?.type === 'tv' &&
      scDetailQuery.data.title.episodes.length > 0
    ) {
      const firstEp = scDetailQuery.data.title.episodes[0];
      navigate(
        buildPlayerUrl({
          ...target,
          mediaType: 'tv',
          seasonNumber: scDetailQuery.data.title.current_season || 1,
          episodeId: firstEp.id,
          episodeNumber: firstEp.number,
          subtitle: `S${String(scDetailQuery.data.title.current_season || 1).padStart(2, '0')} E${String(firstEp.number).padStart(2, '0')} · ${firstEp.name}`,
        }),
        { replace: true }
      );
    }
  }, [target, scDetailQuery.data, navigate]);

  const effectiveUrl = twitchBackupUrl || youtubeOverrideUrl || streamQuery.data?.playbackUrl || '';
  const streamType = streamQuery.data?.streamType || 'hls';
  const audioUrl = streamQuery.data?.audioUrl || '';
  const useYouTubeIframe =
    target?.source === 'youtube' && (streamType === 'embed' || youtubeUseEmbedFallback);
  const rawYoutubeEmbed =
    streamQuery.data?.embedUrl ||
    (target?.source === 'youtube'
      ? `https://www.youtube-nocookie.com/embed/${encodeURIComponent(target.mediaId)}?autoplay=1&rel=0`
      : '');
  const youtubeEmbedSrc = useMemo(() => {
    if (target?.source === 'youtube' && target.mediaId) {
      const bridgeUrl = scenaClient.buildYouTubeEmbedBridgeUrl(
        target.mediaId,
        target.startPosSec || 0,
        Boolean(target.startPaused)
      );
      if (bridgeUrl) return bridgeUrl;
    }
    if (!rawYoutubeEmbed) return '';
    try {
      const u = new URL(rawYoutubeEmbed);
      u.searchParams.set('enablejsapi', '1');
      if (window.location.origin.startsWith('http')) {
        u.searchParams.set('origin', window.location.origin);
      } else {
        u.searchParams.delete('origin');
      }
      if (target?.startPosSec && target.startPosSec > 0) {
        u.searchParams.set('start', String(Math.floor(target.startPosSec)));
      }
      return u.toString();
    } catch {
      const sep = rawYoutubeEmbed.includes('?') ? '&' : '?';
      return `${rawYoutubeEmbed}${sep}enablejsapi=1`;
    }
  }, [rawYoutubeEmbed, target?.source, target?.mediaId, target?.startPosSec, target?.startPaused]);

  const activeModeLabel = useYouTubeIframe ? 'iframe' : streamType;
  const fallbackReasonLabel =
    youtubeRuntimeFallbackReason ||
    streamQuery.data?.fallbackReason ||
    (useYouTubeIframe ? 'Embed YouTube attivo' : 'Nessuno (flusso diretto)');

  const sanitizedDiagUrl = useMemo(() => {
    const raw = useYouTubeIframe ? youtubeEmbedSrc : effectiveUrl;
    if (!raw) return '—';
    try {
      const u = new URL(raw);
      u.searchParams.delete('token');
      const inner = u.searchParams.get('url');
      if (inner) {
        try {
          const iu = new URL(inner);
          iu.searchParams.delete('token');
          iu.searchParams.delete('sig');
          u.searchParams.set('url', iu.toString());
        } catch {
          // mantieni inner originale se non URL standard
        }
      }
      return u.toString();
    } catch {
      return raw.replace(/([?&]token=)[^&]+/gi, '$1***');
    }
  }, [effectiveUrl, useYouTubeIframe, youtubeEmbedSrc]);

  const bumpHud = useCallback(() => {
    setHudVisible(true);
    if (hudTimerRef.current !== null) {
      window.clearTimeout(hudTimerRef.current);
      hudTimerRef.current = null;
    }
    hudTimerRef.current = window.setTimeout(() => {
      if (!hudHoveringControlsRef.current) {
        setHudVisible(false);
      }
    }, 2000);
  }, []);

  const sendYtBridgeCommand = useCallback(
    (payload: {
      cmd: 'play' | 'pause' | 'seek' | 'sync';
      sec?: number;
      paused?: boolean;
      threshold?: number;
      forceSeek?: boolean;
    }) => {
      const win = ytIframeRef.current?.contentWindow;
      if (!win || !ytReadyRef.current) {
        pendingYtSyncRef.current = payload;
        return;
      }
      try {
        // Invia al bridge HTTP locale SCENA (YT.Player API)
        win.postMessage({ scenaYt: true, ...payload }, '*');
        // Compatibilità fallback se iframe diretto youtube-nocookie
        if (typeof payload.sec === 'number' && Number.isFinite(payload.sec) && payload.sec >= 0) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'seekTo', args: [payload.sec, true] }), '*');
        }
        if (payload.cmd === 'pause' || payload.paused === true) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'pauseVideo', args: [] }), '*');
        } else if (payload.cmd === 'play' || payload.paused === false) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'playVideo', args: [] }), '*');
        }
      } catch {
        // ignora errori postMessage prima del mount
      }
    },
    []
  );

  const castMediaPayload = useMemo<ICastMediaPayload | null>(() => {
    if (!target) return null;
    if (!effectiveUrl && !youtubeEmbedSrc) return null;
    return {
      source: target.source,
      title: streamQuery.data?.title || target.title,
      stream_type: useYouTubeIframe ? 'embed' : streamType,
      playback_url: effectiveUrl,
      audio_url: audioUrl || undefined,
      embed_url: youtubeEmbedSrc || undefined,
      is_live: Boolean(streamQuery.data?.isLive),
    };
  }, [
    target,
    effectiveUrl,
    youtubeEmbedSrc,
    streamQuery.data?.title,
    streamQuery.data?.isLive,
    useYouTubeIframe,
    streamType,
    audioUrl,
  ]);

  // Montaggio media su HTML5 <video> + hls.js (+ <audio> per YouTube split adaptive)
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (!videoEl || !effectiveUrl || useYouTubeIframe) return;

    setPlaybackError(null);
    setHlsLevels([]);
    setActiveHlsLevel(-1);
    setAudioTracks([]);
    setActiveAudioTrack(-1);
    setSubtitleTracks([]);
    setActiveSubtitleTrack(-1);

    if (hlsRef.current) {
      hlsRef.current.destroy();
      hlsRef.current = null;
    }

    const startSec = target?.startPosSec || 0;
    const startPaused = Boolean(target?.startPaused);

    const ensureUnmutedPlay = () => {
      if (streamType === 'split' && audioEl && audioUrl) {
        videoEl.muted = true;
        audioEl.muted = muted;
        audioEl.volume = volume > 0 ? volume : 0.9;
      } else {
        videoEl.muted = muted;
        videoEl.volume = volume > 0 ? volume : 0.9;
      }
      if (startPaused) {
        videoEl.pause();
        return;
      }
      videoEl.play().catch(() => {
        // Solo in caso estremo di blocco sistema, avvia e poi riattiva audio
        videoEl.muted = true;
        videoEl.play()
          .then(() => {
            if (!muted && streamType !== 'split') {
              videoEl.muted = false;
              videoEl.volume = volume > 0 ? volume : 0.9;
            }
          })
          .catch(() => {});
      });
    };

    let netRetryTimer: number | null = null;

    if (streamType === 'hls' && Hls.isSupported()) {
      const isLiveStream = Boolean(streamQuery.data?.isLive);
      const isTwitchLiveSource = isLiveStream && target?.source === 'twitch';
      const hls = new Hls(
        isTwitchLiveSource
          ? {
              // Profilo Twitch Live fluido desktop/portatile: bassa latenza stabile (~4s), zero micro-scatti da playbackRate 1.04x
              enableWorker: true,
              lowLatencyMode: false,
              liveSyncDuration: 4.0,
              liveMaxLatencyDuration: 9.0,
              liveDurationInfinity: true,
              maxLiveSyncPlaybackRate: 1.0,
              backBufferLength: 20,
              maxBufferLength: 16,
              maxMaxBufferLength: 30,
              maxBufferHole: 0.6,
              highBufferWatchdogPeriod: 3,
              nudgeOffset: 0.2,
              nudgeMaxRetry: 10,
              fragLoadingMaxRetry: 6,
              levelLoadingMaxRetry: 6,
              capLevelToPlayerSize: false,
              abrEwmaDefaultEstimate: 20_000_000,
            }
          : isLiveStream
            ? {
                // Sport (VAZN DVR) / altre dirette: profilo pulito compatibile con playlist DVR progressiva (evita stallo rs=0/1 su liveMaxLatencyDuration)
                enableWorker: true,
                lowLatencyMode: false,
                backBufferLength: 30,
                maxBufferLength: 30,
                maxMaxBufferLength: 60,
                fragLoadingMaxRetry: 6,
                manifestLoadingMaxRetry: 6,
                levelLoadingMaxRetry: 6,
              }
            : {
                enableWorker: true,
                lowLatencyMode: false,
                maxBufferLength: 30,
                startPosition: startSec > 0 ? startSec : -1,
              }
      );
      hlsRef.current = hls;

      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        setHlsLevels(
          hls.levels.map((lvl, index) => ({
            index,
            label: lvl.height ? `${lvl.height}p` : `Livello ${index + 1}`,
          }))
        );
        if (target?.source === 'twitch' && hls.levels.length > 0) {
          // Stile Twixy (--hls-bitrate=max): blocca la qualità più alta evitando drop ABR automatici
          const topIdx = hls.levels.length - 1;
          hls.currentLevel = topIdx;
          hls.loadLevel = topIdx;
          setActiveHlsLevel(topIdx);
        } else {
          setActiveHlsLevel(hls.currentLevel);
        }
        if (hls.audioTracks && hls.audioTracks.length > 0 && hls.audioTrack < 0) {
          hls.audioTrack = 0;
        }
        if (startSec > 0 && !streamQuery.data?.isLive) {
          videoEl.currentTime = startSec;
        }
        ensureUnmutedPlay();
      });

      hls.on(Hls.Events.AUDIO_TRACKS_UPDATED, () => {
        setAudioTracks(
          hls.audioTracks.map((tr, index) => ({
            index,
            label: tr.name || tr.lang || `Audio ${index + 1}`,
          }))
        );
        if (hls.audioTracks.length > 0 && hls.audioTrack < 0) {
          hls.audioTrack = 0;
        }
        setActiveAudioTrack(hls.audioTrack);
      });

      hls.on(Hls.Events.SUBTITLE_TRACKS_UPDATED, () => {
        setSubtitleTracks(
          hls.subtitleTracks.map((tr, index) => ({
            index,
            label: tr.name || tr.lang || `Sottotitoli ${index + 1}`,
          }))
        );
        setActiveSubtitleTrack(hls.subtitleTrack);
      });

      hls.on(Hls.Events.MANIFEST_LOADED, (_ev, data) => {
        const code = (data.networkDetails as { status?: number } | undefined)?.status;
        if (code) {
          setDiagHttpStatuses((prev) => [`MANIFEST HTTP ${code}`, ...prev].slice(0, 6));
        }
      });

      hls.on(Hls.Events.FRAG_LOADED, (_ev, data) => {
        const code = (data.networkDetails as { status?: number } | undefined)?.status;
        if (code) {
          setDiagHttpStatuses((prev) => {
            const label = `FRAG HTTP ${code}`;
            return prev[0] === label ? prev : [label, ...prev].slice(0, 6);
          });
        }
      });

      hls.on(Hls.Events.ERROR, (_ev, data) => {
        const httpCode = data.response?.code;
        if (httpCode) {
          setDiagHttpStatuses((prev) => [`ERR HTTP ${httpCode} (${data.details})`, ...prev].slice(0, 6));
        }
        setDiagHlsErrors((prev) =>
          [`[${data.fatal ? 'FATAL' : 'WARN'}] ${data.type}/${data.details}${httpCode ? ` HTTP ${httpCode}` : ''}`, ...prev].slice(0, 6)
        );
        if (data.fatal) {
          if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
            if (netRetryTimer) window.clearTimeout(netRetryTimer);
            netRetryTimer = window.setTimeout(() => {
              if (hlsRef.current === hls) hls.startLoad();
            }, 600);
          } else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
            hls.recoverMediaError();
          } else if (
            target?.source === 'twitch' &&
            streamQuery.data?.backupPlaybackUrl &&
            !twitchBackupUrl
          ) {
            setTwitchBackupUrl(streamQuery.data.backupPlaybackUrl);
          } else if (target?.source === 'youtube') {
            setYoutubeRuntimeFallbackReason(`Errore HLS fatale: ${data.details}`);
            setYoutubeUseEmbedFallback(true);
          } else {
            setPlaybackError(`Errore riproduzione HLS (${data.details}).`);
          }
        }
      });

      hls.loadSource(effectiveUrl);
      hls.attachMedia(videoEl);
    } else {
      videoEl.src = effectiveUrl;
      videoEl.load();
      if (streamType === 'split' && audioEl && audioUrl) {
        audioEl.src = audioUrl;
        audioEl.load();
      }
      const onLoaded = () => {
        if (startSec > 0 && !streamQuery.data?.isLive) {
          videoEl.currentTime = startSec;
          if (streamType === 'split' && audioEl && audioUrl) {
            audioEl.currentTime = startSec;
          }
        }
        ensureUnmutedPlay();
      };
      videoEl.addEventListener('loadedmetadata', onLoaded, { once: true });
    }

    return () => {
      if (netRetryTimer) window.clearTimeout(netRetryTimer);
      if (hlsRef.current) {
        hlsRef.current.destroy();
        hlsRef.current = null;
      }
      videoEl.pause();
      videoEl.removeAttribute('src');
      videoEl.load();
      if (audioEl) {
        audioEl.pause();
        audioEl.removeAttribute('src');
        audioEl.load();
      }
    };
  }, [
    effectiveUrl,
    streamType,
    audioUrl,
    streamQuery.data?.isLive,
    streamQuery.data?.backupPlaybackUrl,
    target?.startPosSec,
    target?.source,
    target?.mediaId,
    target?.vodId,
    selectedSportStreamIndex,
    twitchBackupUrl,
    useYouTubeIframe,
  ]);

  // Volume & Mute sync su video (e audio separato se split, più iframe YouTube)
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (streamType === 'split' && audioEl && audioUrl) {
      if (videoEl) videoEl.muted = true;
      audioEl.volume = volume;
      audioEl.muted = muted;
    } else if (videoEl) {
      videoEl.volume = volume;
      videoEl.muted = muted;
    }
    if (useYouTubeIframe && ytIframeRef.current?.contentWindow) {
      try {
        ytIframeRef.current.contentWindow.postMessage(
          JSON.stringify({ event: 'command', func: 'setVolume', args: [Math.round(volume * 100)] }),
          '*'
        );
        ytIframeRef.current.contentWindow.postMessage(
          JSON.stringify({ event: 'command', func: muted ? 'mute' : 'unMute', args: [] }),
          '*'
        );
      } catch {
        // ignora
      }
    }
  }, [volume, muted, streamType, audioUrl, useYouTubeIframe]);

  // Eventi video + sincronizzazione audio split + controllo WatchParty Leader
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (!videoEl || useYouTubeIframe) return;

    const isLeaderConnected = Boolean(wpState?.connected && wpState.is_leader);
    const isPeerConnected = Boolean(wpState?.connected && !wpState.is_leader);

    const isTimeBuffered = (sec: number): boolean => {
      try {
        const b = videoEl.buffered;
        for (let i = 0; i < b.length; i += 1) {
          if (sec >= b.start(i) - 0.15 && sec <= b.end(i) + 0.15) return true;
        }
      } catch {
        // ignora
      }
      return false;
    };

    const getExpectedLeaderSec = (): number | null => {
      const anchor = wpLeaderAnchorRef.current;
      if (!anchor) return null;
      return anchor.paused
        ? anchor.baseSec
        : Math.max(0, anchor.baseSec + (Date.now() - anchor.receivedAtMs) / 1000);
    };

    const onPlay = () => {
      setIsPlaying(true);
      if (streamType === 'split' && audioEl && audioUrl) {
        if (Math.abs(audioEl.currentTime - videoEl.currentTime) > 0.25) {
          audioEl.currentTime = videoEl.currentTime;
        }
        audioEl.play().catch(() => {});
      }
      if (isLeaderConnected && !suppressSyncRef.current) {
        sendControlRef.current.mutate({
          action: 'play',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: false,
        });
      }
    };

    const onPlaying = () => {
      // Leader: dopo uno skip su HLS (es. VOD Twitch) invia un sync di conferma appena il nuovo segmento riparte
      if (isLeaderConnected && leaderSeekPendingPlayRef.current && !suppressSyncRef.current) {
        leaderSeekPendingPlayRef.current = false;
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: videoEl.paused,
        });
      }
      // Peer: compensa subito il ritardo di buffering dopo uno skip (il segmento HLS è ora già in buffer -> seek 0ms!)
      if (isPeerConnected && pendingPostSeekCatchupRef.current && !streamQuery.data?.isLive) {
        pendingPostSeekCatchupRef.current = false;
        const expected = getExpectedLeaderSec();
        const anchor = wpLeaderAnchorRef.current;
        if (expected !== null && anchor && !anchor.paused) {
          const drift = expected - (videoEl.currentTime || 0);
          if (Math.abs(drift) > 0.35 && Math.abs(drift) < 12 && (isTimeBuffered(expected) || drift > 0.5)) {
            suppressSyncRef.current = true;
            videoEl.currentTime = expected;
            if (audioEl && streamType === 'split') {
              audioEl.currentTime = expected;
            }
            window.setTimeout(() => {
              suppressSyncRef.current = false;
            }, 350);
          }
        }
      }
    };

    const onPause = () => {
      setIsPlaying(false);
      if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
      if (streamType === 'split' && audioEl) {
        audioEl.pause();
      }
      if (isLeaderConnected && !suppressSyncRef.current) {
        sendControlRef.current.mutate({
          action: 'pause',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: true,
        });
      }
    };

    const onTimeUpdate = () => {
      setCurrentTime(videoEl.currentTime || 0);
      if (Number.isFinite(videoEl.duration)) {
        setDuration(videoEl.duration);
      }
      if (streamType === 'split' && audioEl && audioUrl && !videoEl.paused) {
        if (Math.abs(audioEl.currentTime - videoEl.currentTime) > 0.35) {
          audioEl.currentTime = videoEl.currentTime;
        }
      }
      // Peer: ripristina playbackRate a 1.0x non appena il micro-recupero aggancia il Leader
      if (isPeerConnected && !streamQuery.data?.isLive && videoEl.playbackRate !== 1) {
        const expected = getExpectedLeaderSec();
        if (expected === null || Math.abs(expected - (videoEl.currentTime || 0)) <= 0.16) {
          videoEl.playbackRate = 1;
        }
      }
    };

    const onSeeked = () => {
      if (streamType === 'split' && audioEl && audioUrl) {
        audioEl.currentTime = videoEl.currentTime;
      }
      if (isLeaderConnected && !suppressSyncRef.current) {
        leaderSeekPendingPlayRef.current = !videoEl.paused;
        sendControlRef.current.mutate({
          action: 'seek',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: videoEl.paused,
        });
      }
    };

    const onEnterPip = () => setIsPip(true);
    const onLeavePip = () => setIsPip(false);

    const onError = () => {
      if (target?.source === 'youtube') {
        setYoutubeRuntimeFallbackReason('Errore elemento <video> HTML5 (codec/proxy)');
        setYoutubeUseEmbedFallback(true);
        return;
      }
      setDiagHlsErrors((prev) => ['[FATAL] HTML5 <video> error', ...prev].slice(0, 6));
      setPlaybackError('Impossibile decodificare o riprodurre il flusso video selezionato.');
    };

    videoEl.addEventListener('play', onPlay);
    videoEl.addEventListener('playing', onPlaying);
    videoEl.addEventListener('pause', onPause);
    videoEl.addEventListener('timeupdate', onTimeUpdate);
    videoEl.addEventListener('seeked', onSeeked);
    videoEl.addEventListener('enterpictureinpicture', onEnterPip);
    videoEl.addEventListener('leavepictureinpicture', onLeavePip);
    videoEl.addEventListener('error', onError);

    return () => {
      if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
      videoEl.removeEventListener('play', onPlay);
      videoEl.removeEventListener('playing', onPlaying);
      videoEl.removeEventListener('pause', onPause);
      videoEl.removeEventListener('timeupdate', onTimeUpdate);
      videoEl.removeEventListener('seeked', onSeeked);
      videoEl.removeEventListener('enterpictureinpicture', onEnterPip);
      videoEl.removeEventListener('leavepictureinpicture', onLeavePip);
      videoEl.removeEventListener('error', onError);
    };
  }, [streamType, audioUrl, wpState?.connected, wpState?.is_leader, streamQuery.data?.isLive, target?.source, useYouTubeIframe]);

  // Applica sportStreamIndex da URL (o resetta a 0 al cambio partita per evitare feed stantii)
  useEffect(() => {
    if (target?.source === 'sport') {
      setSelectedSportStreamIndex(typeof target.sportStreamIndex === 'number' ? target.sportStreamIndex : 0);
    }
  }, [target?.source, target?.mediaId, target?.sportStreamIndex, setSelectedSportStreamIndex]);

  // Leader: invia automaticamente evento WatchParty `media` al cambio contenuto, feed sport o stanza
  useEffect(() => {
    if (!target || !wpState?.connected || !wpState.is_leader) return;
    const sportIdx = target.source === 'sport' ? selectedSportStreamIndex : undefined;
    const key = `${wpState.room_code}:${target.source}:${target.mediaId}:${target.episodeId || ''}:${target.episodeNumber || ''}:${target.vodId || ''}:${sportIdx ?? ''}`;
    if (lastBroadcastTargetKeyRef.current === key) return;
    lastBroadcastTargetKeyRef.current = key;

    const videoEl = videoRef.current;
    const curPosSec = useYouTubeIframe
      ? ytTimeRef.current || target.startPosSec || 0
      : (videoEl && videoEl.currentTime > 0 ? videoEl.currentTime : target.startPosSec) || 0;
    const curPaused = useYouTubeIframe ? ytPausedRef.current : Boolean(videoEl ? videoEl.paused : false);
    sendMediaRef.current.mutate({
      source: target.source,
      media_id: target.mediaId,
      title: streamQuery.data?.title || target.title,
      pos_ms: Math.round(curPosSec * 1000),
      paused: curPaused,
      extra: {
        slug: target.slug,
        seasonNumber: target.seasonNumber,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
        sportType: target.sportType,
        sportStreamIndex: sportIdx,
        vodId: target.vodId,
        coverUrl: target.coverUrl,
      },
    });
  }, [target, selectedSportStreamIndex, wpState?.connected, wpState?.is_leader, wpState?.room_code, streamQuery.data?.title, useYouTubeIframe]);

  // YouTube Embed Bridge + IFrame Player API: sincronizzazione bidirezionale Leader <-> Peer affidabile anche su file://
  useEffect(() => {
    if (!useYouTubeIframe) return;
    const isLeaderConnected = Boolean(wpState?.connected && wpState.is_leader);

    const handleYtStateUpdate = (curTime: number | undefined, dur: number | undefined, playerState: number | undefined) => {
      const prevTime = ytTimeRef.current;
      const prevAt = ytTimeAtRef.current;
      const prevPaused = ytPausedRef.current;

      if (typeof dur === 'number' && Number.isFinite(dur) && dur > 0) {
        setDuration(dur);
      }

      if (typeof curTime === 'number' && Number.isFinite(curTime)) {
        const now = Date.now();
        const elapsed = prevAt > 0 && !prevPaused ? (now - prevAt) / 1000 : 0;
        const expected = prevTime + elapsed;
        const jumped = prevAt > 0 && Math.abs(curTime - expected) > 1.6;
        ytTimeRef.current = curTime;
        ytTimeAtRef.current = now;
        setCurrentTime(curTime);
        if (jumped && isLeaderConnected && !suppressSyncRef.current) {
          sendControlRef.current.mutate({
            action: 'seek',
            pos_ms: Math.round(curTime * 1000),
            paused: ytPausedRef.current,
          });
        }
      }

      if (typeof playerState === 'number') {
        if (playerState === 1) {
          ytPausedRef.current = false;
          setIsPlaying(true);
          if (isLeaderConnected && !suppressSyncRef.current && prevPaused) {
            sendControlRef.current.mutate({
              action: 'play',
              pos_ms: Math.round(ytTimeRef.current * 1000),
              paused: false,
            });
          }
        } else if (playerState === 2) {
          ytPausedRef.current = true;
          setIsPlaying(false);
          if (isLeaderConnected && !suppressSyncRef.current && !prevPaused) {
            sendControlRef.current.mutate({
              action: 'pause',
              pos_ms: Math.round(ytTimeRef.current * 1000),
              paused: true,
            });
          }
        }
      }
    };

    const onMessage = (ev: MessageEvent) => {
      let data: unknown = ev.data;
      if (typeof data === 'string') {
        try {
          data = JSON.parse(data);
        } catch {
          return;
        }
      }
      if (!data || typeof data !== 'object') return;
      const obj = data as Record<string, unknown>;

      // 1) Messaggi dal bridge HTTP locale SCENA (/api/v1/youtube/embed)
      if (obj.scenaYt === true) {
        if (obj.type === 'activity') {
          bumpHud();
          return;
        }
        if (obj.type === 'ready') {
          ytReadyRef.current = true;
          if (pendingYtSyncRef.current) {
            const pending = pendingYtSyncRef.current;
            pendingYtSyncRef.current = null;
            sendYtBridgeCommand(pending);
          }
          return;
        }
        if (obj.type === 'state') {
          ytReadyRef.current = true;
          handleYtStateUpdate(
            typeof obj.currentTime === 'number' ? obj.currentTime : undefined,
            typeof obj.duration === 'number' ? obj.duration : undefined,
            typeof obj.playerState === 'number' ? obj.playerState : undefined
          );
          return;
        }
      }

      // 2) Fallback: messaggi grezzi youtube-nocookie infoDelivery
      if (typeof ev.origin === 'string' && !ev.origin.includes('youtube')) return;
      const info = obj.info as Record<string, unknown> | undefined;
      if (!info || typeof info !== 'object') return;
      ytReadyRef.current = true;
      handleYtStateUpdate(
        typeof info.currentTime === 'number' ? info.currentTime : undefined,
        typeof info.duration === 'number' ? info.duration : undefined,
        typeof info.playerState === 'number' ? info.playerState : undefined
      );
    };

    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [useYouTubeIframe, wpState?.connected, wpState?.is_leader, sendYtBridgeCommand, bumpHud]);

  // Leader: heartbeat periodico WatchParty ogni 3s per mantenere i peer agganciati entro ~0.35s (anche su VOD Twitch & YouTube)
  useEffect(() => {
    if (!wpState?.connected || !wpState.is_leader || streamQuery.data?.isLive) return;
    const timer = window.setInterval(() => {
      if (suppressSyncRef.current) return;
      if (useYouTubeIframe) {
        if (ytPausedRef.current) return;
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round(ytTimeRef.current * 1000),
          paused: false,
        });
        return;
      }
      const videoEl = videoRef.current;
      if (!videoEl || videoEl.paused) return;
      sendControlRef.current.mutate({
        action: 'sync',
        pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
        paused: false,
      });
    }, 3_000);
    return () => window.clearInterval(timer);
  }, [wpState?.connected, wpState?.is_leader, useYouTubeIframe, streamQuery.data?.isLive]);

  // Leader: quando un Peer entra o chiede req_sync, invia subito la posizione ESATTA corrente del player
  useEffect(() => {
    if (!wpState?.connected || !wpState.is_leader) return;
    return subscribeWatchPartyRemoteEvent((msg) => {
      const ev = msg.event?.event;
      if (ev !== 'join' && ev !== 'req_sync') return;
      if (useYouTubeIframe) {
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round(ytTimeRef.current * 1000),
          paused: ytPausedRef.current,
        });
        return;
      }
      const videoEl = videoRef.current;
      if (!videoEl) return;
      sendControlRef.current.mutate({
        action: 'sync',
        pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
        paused: videoEl.paused,
      });
    });
  }, [wpState?.connected, wpState?.is_leader, useYouTubeIframe]);

  // Peer: ricevi comandi playback (media/play/pause/seek/sync) con compensazione buffering VOD, playbackRate catch-up e live-edge snap
  useEffect(() => {
    return subscribeWatchPartyRemoteEvent((msg) => {
      if (msg.state?.is_leader) return;
      const ev = msg.event?.event;
      const pkt = msg.event?.packet || {};

      if (ev === 'play' || ev === 'pause' || ev === 'seek' || ev === 'sync' || ev === 'media') {
        let targetSec = Math.max(0, Number(pkt.pos_ms || 0) / 1000);
        const shouldPause = Boolean(pkt.paused);
        const isLiveNow = Boolean(streamQuery.data?.isLive);
        // Compensa latenza di rete se in riproduzione
        if (!shouldPause && pkt.ts && !isLiveNow) {
          const offset = Number(msg.state?.clock_offset_sec || 0);
          const transit = Date.now() / 1000 + offset - Number(pkt.ts);
          if (transit > 0 && transit < 4) {
            targetSec += transit;
          }
        }

        wpLeaderAnchorRef.current = {
          baseSec: targetSec,
          receivedAtMs: Date.now(),
          paused: shouldPause,
        };

        const isExplicitSeek = ev === 'seek' || ev === 'pause' || ev === 'media';
        suppressSyncRef.current = true;

        if (useYouTubeIframe) {
          const driftThreshold = isExplicitSeek ? 0.45 : 0.9;
          sendYtBridgeCommand({
            cmd: shouldPause ? 'pause' : ev === 'seek' ? 'seek' : ev === 'play' ? 'play' : 'sync',
            sec: !isLiveNow ? targetSec : undefined,
            paused: shouldPause,
            threshold: driftThreshold,
            forceSeek: isExplicitSeek && !isLiveNow && Math.abs(ytTimeRef.current - targetSec) > driftThreshold,
          });
          if (!isLiveNow && Math.abs(ytTimeRef.current - targetSec) > driftThreshold) {
            ytTimeRef.current = targetSec;
            ytTimeAtRef.current = Date.now();
          }
          ytPausedRef.current = shouldPause;
          window.setTimeout(() => {
            suppressSyncRef.current = false;
          }, 550);
          return;
        }

        const videoEl = videoRef.current;
        if (!videoEl) {
          suppressSyncRef.current = false;
          return;
        }

        if (isLiveNow) {
          // Dirette (Sport / Twitch Live): sincronizza play/pause e su "Sincronizza ora" riaggancia il live-edge
          if (!shouldPause && (ev === 'sync' || ev === 'play')) {
            const hls = hlsRef.current;
            if (hls && typeof hls.liveSyncPosition === 'number' && Number.isFinite(hls.liveSyncPosition)) {
              const behind = hls.liveSyncPosition - (videoEl.currentTime || 0);
              if (behind > 2.5) {
                videoEl.currentTime = hls.liveSyncPosition;
              }
            }
          }
          if (shouldPause && !videoEl.paused) {
            videoEl.pause();
          } else if (!shouldPause && videoEl.paused) {
            videoEl.play().catch(() => {});
          }
          window.setTimeout(() => {
            suppressSyncRef.current = false;
          }, 400);
          return;
        }

        const curSec = videoEl.currentTime || 0;
        const drift = targetSec - curSec;
        const absDrift = Math.abs(drift);
        const isBuffered = (() => {
          try {
            const b = videoEl.buffered;
            for (let i = 0; i < b.length; i += 1) {
              if (targetSec >= b.start(i) - 0.15 && targetSec <= b.end(i) + 0.15) return true;
            }
          } catch {
            // ignora
          }
          return false;
        })();

        if (isExplicitSeek) {
          videoEl.playbackRate = 1;
          if (absDrift > 0.35) {
            videoEl.currentTime = targetSec;
            if (audioRef.current && streamType === 'split') {
              audioRef.current.currentTime = targetSec;
            }
            // Se non è già nel buffer (tipico dopo seek su VOD Twitch con segmenti 10s), compensa il ritardo appena parte
            pendingPostSeekCatchupRef.current = !shouldPause && !isBuffered;
          }
        } else {
          // Heartbeat `sync` / `play`: aggancio ultra-preciso (< 0.35s) senza loop di rebuffering
          if (absDrift <= 0.35) {
            if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
          } else if (absDrift > 1.6 || (absDrift > 0.8 && isBuffered)) {
            videoEl.playbackRate = 1;
            videoEl.currentTime = targetSec;
            if (audioRef.current && streamType === 'split') {
              audioRef.current.currentTime = targetSec;
            }
            pendingPostSeekCatchupRef.current = !shouldPause && !isBuffered;
          } else if (!shouldPause) {
            // Micro-drift 0.35s..1.6s: catch-up fluido via playbackRate (zero micro-blocchi, zero rebuffer)
            videoEl.playbackRate = drift > 0 ? 1.08 : 0.92;
          }
        }

        if (shouldPause && !videoEl.paused) {
          videoEl.playbackRate = 1;
          videoEl.pause();
        } else if (!shouldPause && videoEl.paused) {
          videoEl.play().catch(() => {});
        }
        window.setTimeout(() => {
          suppressSyncRef.current = false;
        }, 400);
      }
    });
  }, [streamQuery.data?.isLive, streamType, useYouTubeIframe, sendYtBridgeCommand]);

  // Sport VAZN extra: carica statistiche & eventi live della partita in riproduzione
  useEffect(() => {
    if (target?.source !== 'sport') {
      setSportDetails(null);
      return;
    }
    let alive = true;
    const mid = Number(target.mediaId);
    const st = target.sportType || 1;
    if (!Number.isFinite(mid) || mid <= 0) return;
    const load = () => {
      scenaClient
        .getSportMatchDetails(mid, st)
        .then((res) => {
          if (alive) setSportDetails(res);
        })
        .catch(() => {});
    };
    load();
    const t = window.setInterval(load, 25_000);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [target?.source, target?.mediaId, target?.sportType]);

  // Live latency readout stile Twixy (aggiorna ogni 1s da hls.latency)
  useEffect(() => {
    if (!streamQuery.data?.isLive) {
      setLiveLatencySec(null);
      return;
    }
    const timer = window.setInterval(() => {
      const hls = hlsRef.current;
      if (hls && typeof hls.latency === 'number' && Number.isFinite(hls.latency) && hls.latency >= 0) {
        setLiveLatencySec(Math.round(hls.latency * 10) / 10);
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [streamQuery.data?.isLive]);

  // Avvia subito il timer di 2s per nascondere cursore/HUD anche se il puntatore resta fermo sul video all'apertura
  useEffect(() => {
    bumpHud();
  }, [target?.source, target?.mediaId, target?.episodeId, target?.vodId, isPlaying, bumpHud]);

  useEffect(() => {
    return () => {
      if (hudTimerRef.current !== null) window.clearTimeout(hudTimerRef.current);
      if (seekFeedbackTimerRef.current !== null) window.clearTimeout(seekFeedbackTimerRef.current);
    };
  }, []);

  const snapToLiveEdge = useCallback((forceReload = false) => {
    const videoEl = videoRef.current;
    const hls = hlsRef.current;
    if (!videoEl) return;
    if (hls) {
      if (forceReload || (typeof hls.latency === 'number' && hls.latency > 4.5)) {
        hls.startLoad(-1);
      }
      if (typeof hls.liveSyncPosition === 'number' && Number.isFinite(hls.liveSyncPosition)) {
        videoEl.currentTime = hls.liveSyncPosition;
      } else if (videoEl.seekable && videoEl.seekable.length > 0) {
        videoEl.currentTime = Math.max(0, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
      }
    } else if (videoEl.seekable && videoEl.seekable.length > 0) {
      videoEl.currentTime = Math.max(0, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
    }
    videoEl.play().catch(() => {});
  }, []);

  const handleTogglePlay = useCallback(() => {
    if (isWpGuest) return;
    bumpHud();
    if (useYouTubeIframe) {
      const nextPaused = !ytPausedRef.current;
      ytPausedRef.current = nextPaused;
      setIsPlaying(!nextPaused);
      sendYtBridgeCommand({ cmd: nextPaused ? 'pause' : 'play', paused: nextPaused });
      return;
    }
    const videoEl = videoRef.current;
    if (!videoEl) return;
    if (videoEl.paused) {
      if (streamQuery.data?.isLive) {
        const pausedMs = pausedAtRef.current ? Date.now() - pausedAtRef.current : 0;
        pausedAtRef.current = 0;
        snapToLiveEdge(pausedMs > 3500);
      } else {
        videoEl.play().catch(() => {});
      }
    } else {
      if (streamQuery.data?.isLive) {
        pausedAtRef.current = Date.now();
      }
      videoEl.pause();
    }
  }, [bumpHud, isWpGuest, snapToLiveEdge, streamQuery.data?.isLive, useYouTubeIframe, sendYtBridgeCommand]);

  const handleSeekRelative = useCallback(
    (deltaSec: number) => {
      if (isWpGuest) return;
      bumpHud();
      if (useYouTubeIframe) {
        if (streamQuery.data?.isLive) return;
        const dur = duration || Number(streamQuery.data?.durationSec || 0) || 0;
        const next = Math.max(0, dur > 0 ? Math.min(dur, ytTimeRef.current + deltaSec) : ytTimeRef.current + deltaSec);
        ytTimeRef.current = next;
        ytTimeAtRef.current = Date.now();
        setCurrentTime(next);
        sendYtBridgeCommand({ cmd: 'seek', sec: next, forceSeek: true });
      } else {
        const videoEl = videoRef.current;
        if (!videoEl) return;
        if (streamQuery.data?.isLive) {
          // DVR live (Sport VAZN / Twitch Live): sposta avanti/indietro dentro la finestra seekable disponibile
          if (!videoEl.seekable || videoEl.seekable.length === 0) return;
          const minS = videoEl.seekable.start(0);
          const maxS = Math.max(minS, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
          if (maxS - minS < 2) return;
          const next = Math.max(minS, Math.min(maxS, (videoEl.currentTime || maxS) + deltaSec));
          videoEl.currentTime = next;
          setCurrentTime(next);
        } else {
          const dur = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : duration || 0;
          const next = Math.max(0, dur > 0 ? Math.min(dur, videoEl.currentTime + deltaSec) : videoEl.currentTime + deltaSec);
          videoEl.currentTime = next;
          if (audioRef.current && streamType === 'split') {
            audioRef.current.currentTime = next;
          }
          setCurrentTime(next);
        }
      }

      // Accumulatore feedback rapido stile Twixy (es. -10s, -20s / +10s, +30s)
      if (
        (deltaSec < 0 && seekAccumRef.current < 0) ||
        (deltaSec > 0 && seekAccumRef.current > 0)
      ) {
        seekAccumRef.current += deltaSec;
      } else {
        seekAccumRef.current = deltaSec;
      }
      const tot = seekAccumRef.current;
      setSeekFeedback(tot < 0 ? `« ${tot}s` : `+${tot}s »`);
      if (seekFeedbackTimerRef.current !== null) {
        window.clearTimeout(seekFeedbackTimerRef.current);
      }
      seekFeedbackTimerRef.current = window.setTimeout(() => {
        seekAccumRef.current = 0;
        setSeekFeedback('');
      }, 950);
    },
    [bumpHud, duration, isWpGuest, streamQuery.data?.durationSec, streamQuery.data?.isLive, streamType, useYouTubeIframe, sendYtBridgeCommand]
  );

  // Fullscreen & scorciatoie tastiera stile Twixy
  useEffect(() => {
    const onFsChange = () => {
      hudHoveringControlsRef.current = false;
      setIsFullscreen(Boolean(document.fullscreenElement));
      bumpHud();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'd') {
        e.preventDefault();
        setDiagOpen((v) => !v);
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (!useYouTubeIframe && !videoRef.current) return;
      if (e.code === 'Space' || e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (!isWpGuest) handleTogglePlay();
      } else if (e.key.toLowerCase() === 'm' && !useYouTubeIframe) {
        setMuted(!muted);
        bumpHud();
      } else if (e.key.toLowerCase() === 'f') {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
        else frameRef.current?.requestFullscreen().catch(() => {});
      } else if (e.key.toLowerCase() === 'p') {
        e.preventDefault();
        void handleTogglePip();
      } else if (e.key === 'ArrowRight' || e.key.toLowerCase() === 'l') {
        e.preventDefault();
        if (!isWpGuest) handleSeekRelative(streamQuery.data?.isLive ? 10 : 30);
      } else if (e.key === 'ArrowLeft' || e.key.toLowerCase() === 'j') {
        e.preventDefault();
        if (!isWpGuest) handleSeekRelative(-10);
      } else if (isWpGuest && (/^[0-9]$/.test(e.key) || e.key === 'Home' || e.key === 'End')) {
        e.preventDefault();
      }
    };
    document.addEventListener('fullscreenchange', onFsChange);
    window.addEventListener('keydown', onKeyDown);

    const onRemoteFs = (ev: Event) => {
      const mode = String((ev as CustomEvent)?.detail?.mode || 'toggle').toLowerCase();
      if (mode === 'exit') {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
        else window.scena?.setWindowFullscreen?.(false).catch(() => {});
      } else if (mode === 'enter') {
        if (!document.fullscreenElement) {
          const el = frameRef.current;
          if (el) {
            el.requestFullscreen().catch(() => {
              window.scena?.setWindowFullscreen?.(true).catch(() => {});
            });
          } else {
            window.scena?.setWindowFullscreen?.(true).catch(() => {});
          }
        }
      } else {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
        else frameRef.current?.requestFullscreen().catch(() => {
          window.scena?.setWindowFullscreen?.(true).catch(() => {});
        });
      }
    };

    const onRemotePlayback = (ev: Event) => {
      if (isWpGuest) return;
      const mode = String((ev as CustomEvent)?.detail?.mode || 'toggle').toLowerCase();
      if (mode === 'toggle') {
        handleTogglePlay();
      } else if (mode === 'pause') {
        if (useYouTubeIframe) sendYtBridgeCommand({ cmd: 'pause', paused: true });
        else videoRef.current?.pause();
      } else if (mode === 'play') {
        if (useYouTubeIframe) sendYtBridgeCommand({ cmd: 'play', paused: false });
        else videoRef.current?.play().catch(() => {});
      }
    };

    window.addEventListener('scena:remote-fullscreen', onRemoteFs);
    window.addEventListener('scena:remote-playback', onRemotePlayback);

    let autoFsTimer: number | null = null;
    if (window.__scenaAutoFullscreen) {
      window.__scenaAutoFullscreen = false;
      autoFsTimer = window.setTimeout(() => {
        if (!document.fullscreenElement) {
          frameRef.current?.requestFullscreen().catch(() => {
            window.scena?.setWindowFullscreen?.(true).catch(() => {});
          });
        }
      }, 450);
    }

    return () => {
      if (autoFsTimer !== null) window.clearTimeout(autoFsTimer);
      document.removeEventListener('fullscreenchange', onFsChange);
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scena:remote-fullscreen', onRemoteFs);
      window.removeEventListener('scena:remote-playback', onRemotePlayback);
    };
  }, [bumpHud, handleSeekRelative, handleTogglePlay, muted, setMuted, streamQuery.data?.isLive, useYouTubeIframe, sendYtBridgeCommand, target?.mediaId]);

  if (!target) {
    return (
      <ErrorCard
        variant="empty"
        title="Nessun contenuto selezionato"
        detail="Scegli un video, una live, una partita, un anime o un film da una delle 5 sorgenti SCENA."
        primaryLabel="Torna alla Home"
        onPrimary={() => navigate('/')}
      />
    );
  }

  const bookmarkId =
    target.source === 'anime'
      ? `anime:${target.slug || target.mediaId.split(':')[0]}`
      : target.source === 'movies_tv'
        ? `movies_tv:${target.mediaId.split(':')[0]}`
        : target.source === 'twitch' && target.vodId
          ? `twitch:vod:${target.vodId}`
          : `${target.source}:${target.mediaId}`;
  const savedBookmarkIds = new Set((bookmarksData?.items || []).map((b) => b.id));
  const existingBookmark = bookmarksData?.items.find((b) => b.id === bookmarkId);
  const isBookmarked = Boolean(existingBookmark);
  const isTrackingReleases = Boolean(existingBookmark?.track_releases);
  const canTrackReleases =
    target.source === 'anime' || target.source === 'movies_tv';

  const handleToggleTrackReleases = () => {
    const cleanId = target.mediaId.split(':')[0];
    upsertBookmark.mutate({
      id: bookmarkId,
      source: target.source,
      media_id: target.source === 'anime' ? (target.slug || cleanId) : cleanId,
      slug: target.slug || (target.source === 'anime' ? cleanId : ''),
      title: scDetailQuery.data?.title?.name || target.title,
      aspect: '2:3',
      cover_url: target.coverUrl || '',
      category:
        target.source === 'anime'
          ? 'anime'
          : target.mediaType === 'tv' || scDetailQuery.data?.title?.type === 'tv'
            ? 'tv'
            : 'saved',
      known_episodes:
        target.source === 'anime'
          ? animeEpisodesQuery.data?.episodes.length || existingBookmark?.known_episodes || 0
          : scDetailQuery.data?.title?.episodes.length || existingBookmark?.known_episodes || 0,
      known_seasons: scDetailQuery.data?.title?.seasons.length || existingBookmark?.known_seasons || 0,
      track_releases: !isTrackingReleases,
      extra: {
        ...(existingBookmark?.extra || {}),
        type: target.mediaType || scDetailQuery.data?.title?.type,
        seasonNumber: target.seasonNumber || scDetailQuery.data?.title?.current_season,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
      },
    });
  };

  const handleToggleBookmark = () => {
    if (isBookmarked) {
      removeBookmark.mutate(bookmarkId);
      return;
    }
    const progressLabel =
      target.source === 'movies_tv' && target.seasonNumber && target.episodeNumber
        ? `S${String(target.seasonNumber).padStart(2, '0')} E${String(target.episodeNumber).padStart(2, '0')}`
        : target.source === 'anime' && target.episodeNumber
          ? `Ep. ${target.episodeNumber}`
          : currentTime > 5
            ? formatDuration(currentTime)
            : '';

    upsertBookmark.mutate({
      id: bookmarkId,
      source: target.source,
      media_id: target.mediaId,
      slug: target.slug || '',
      title: streamQuery.data?.title || target.title,
      aspect: target.source === 'anime' || target.source === 'movies_tv' ? '2:3' : '16:9',
      cover_url: target.coverUrl || '',
      progress_label: progressLabel,
      progress_sec: Math.floor(currentTime),
      duration_sec: Math.floor(duration),
      category:
        target.source === 'anime'
          ? 'anime'
          : target.source === 'movies_tv' && target.mediaType === 'tv'
            ? 'tv'
            : 'saved',
      extra: {
        type: target.mediaType,
        seasonNumber: target.seasonNumber,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
        sportType: target.sportType,
        vodId: target.vodId,
        channel: target.source === 'twitch' ? target.mediaId : undefined,
        kind: target.source === 'twitch' && target.vodId ? 'vod' : undefined,
      },
    });
  };

  const handleSeekChange = (val: number) => {
    if (isWpGuest) return;
    const videoEl = videoRef.current;
    if (!videoEl) return;
    videoEl.currentTime = val;
    if (audioRef.current && streamType === 'split') {
      audioRef.current.currentTime = val;
    }
    setCurrentTime(val);
  };

  const handleToggleClipStudio = () => {
    if (target.source !== 'twitch' || !target.mediaId) return;
    setClipStudioOpen((prev) => {
      const next = !prev;
      if (next) {
        setClipError('');
        scenaClient
          .getTwitchClipStatus(target.mediaId)
          .then((st) => setClipBufferSec(st.buffered_sec))
          .catch(() => {});
      }
      return next;
    });
  };

  const handleCreateClip = async (secOverride?: number) => {
    if (target.source !== 'twitch' || !target.mediaId || clipCreating) return;
    const dur = secOverride ?? clipDurationSec;
    setClipCreating(true);
    setClipError('');
    setClipResult(null);
    setClipCopied(false);
    try {
      const res = await scenaClient.createTwitchClip(target.mediaId, '', dur);
      setClipResult(res);
      if (typeof res.buffered_sec === 'number') setClipBufferSec(res.buffered_sec);
    } catch (err) {
      setClipError(err instanceof Error ? err.message : 'Impossibile salvare la clip locale.');
    } finally {
      setClipCreating(false);
    }
  };

  const handleCopyClipUrl = async (url: string) => {
    if (!url) return;
    try {
      if (window.scena?.copyText) await window.scena.copyText(url);
      else await navigator.clipboard.writeText(url);
      setClipCopied(true);
      window.setTimeout(() => setClipCopied(false), 2000);
    } catch {}
  };

  const handleToggleTwitchVods = () => {
    if (isFullscreen && document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    }
    setShowTwitchVodsDrawer((prev) => {
      const next = !prev;
      if (next) {
        window.setTimeout(() => {
          vodSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }, 120);
      }
      return next;
    });
  };

  const handleToggleFullscreen = () => {
    hudHoveringControlsRef.current = false;
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    } else {
      frameRef.current?.requestFullscreen().catch(() => {});
    }
  };

  // Ascolta la chiusura della finestra PiP flottante YouTube e riprende dal minutaggio aggiornato
  useEffect(() => {
    const off = window.scena?.youtube?.onPipClosed?.((payload) => {
      setIsPip(false);
      const sec = Number(payload?.time || 0);
      if (sec > 0) {
        ytTimeRef.current = sec;
        ytTimeAtRef.current = Date.now();
        if (useYouTubeIframe) {
          sendYtBridgeCommand({ cmd: 'seek', sec, paused: false, forceSeek: true });
        } else if (videoRef.current) {
          videoRef.current.currentTime = sec;
          videoRef.current.play().catch(() => {});
        }
      }
    });
    return () => {
      off?.();
    };
  }, [useYouTubeIframe, sendYtBridgeCommand]);

  // Chiude eventuale finestra PiP YouTube quando si esce dal player o si cambia video
  useEffect(() => {
    return () => {
      window.scena?.youtube?.closePipWindow?.().catch(() => {});
    };
  }, [target?.source, target?.mediaId]);

  const handleTogglePip = async () => {
    const videoEl = videoRef.current;
    // Per YouTube in modalità iframe (o se PiP nativo fallisce) usa la finestra flottante Electron always-on-top
    if (useYouTubeIframe && target?.source === 'youtube') {
      try {
        if (isPip) {
          await window.scena?.youtube?.closePipWindow?.();
          setIsPip(false);
          return;
        }
        const startSec = Math.max(0, Math.floor(ytTimeRef.current || 0));
        const pipUrl =
          scenaClient.buildYouTubeEmbedBridgeUrl(target.mediaId, startSec, false) || youtubeEmbedSrc;
        if (pipUrl && window.scena?.youtube?.openPipWindow) {
          sendYtBridgeCommand({ cmd: 'pause' });
          const res = await window.scena.youtube.openPipWindow({
            embedUrl: pipUrl,
            title: streamQuery.data?.title || target.title,
          });
          if (res?.ok) setIsPip(true);
        }
      } catch {
        // ignora
      }
      return;
    }

    if (!videoEl) return;
    try {
      if (document.pictureInPictureElement) {
        await document.exitPictureInPicture();
      } else if (typeof videoEl.requestPictureInPicture === 'function') {
        await videoEl.requestPictureInPicture();
      }
    } catch {
      // Fallback Electron PiP window per YouTube se il PiP HTML5 viene rifiutato
      if (target?.source === 'youtube' && window.scena?.youtube?.openPipWindow) {
        const curSec = Math.max(0, Math.floor(videoEl.currentTime || 0));
        const pipUrl =
          scenaClient.buildYouTubeEmbedBridgeUrl(target.mediaId, curSec, false) || youtubeEmbedSrc;
        if (pipUrl) {
          videoEl.pause();
          const res = await window.scena.youtube.openPipWindow({
            embedUrl: pipUrl,
            title: streamQuery.data?.title || target.title,
          });
          if (res?.ok) setIsPip(true);
        }
      }
    }
  };

  const handleSendWpChat = (e: FormEvent) => {
    e.preventDefault();
    const txt = wpChatDraft.trim();
    if (!txt) return;
    sendChat.mutate(txt);
    setWpChatDraft('');
  };

  const isTwitchLive = target.source === 'twitch' && !target.vodId;
  const isTwitchVod = target.source === 'twitch' && Boolean(target.vodId);
  const hidePlayerCursor =
    !hudVisible &&
    !showTwixySettings &&
    !showCastModal &&
    !clipStudioOpen &&
    !clipResult &&
    !clipError &&
    !diagOpen &&
    !playbackError &&
    !streamQuery.isLoading &&
    resumePromptSec === null;
  const hideFsControls =
    isFullscreen &&
    !hudVisible &&
    !showTwixySettings &&
    !showCastModal &&
    !clipStudioOpen &&
    !clipResult &&
    !clipError &&
    !diagOpen &&
    resumePromptSec === null;
  const showVodOnScreenHud =
    !useYouTubeIframe &&
    !streamQuery.data?.isLive &&
    !streamQuery.isLoading &&
    !playbackError &&
    !hideFsControls &&
    (hudVisible || !isPlaying);

  const handleResolveScDomain = async () => {
    setResolvingDomain(true);
    try {
      await scenaClient.resolveScDomain(true);
      await streamQuery.refetch();
    } finally {
      setResolvingDomain(false);
    }
  };

  return (
    <div className={styles.page}>
      <WatchPartyBar state={wpState} />

      {streamQuery.error ? (
        apiErr?.code === 'DOMAIN_UNREACHABLE' ? (
          <ErrorCard
            variant="domain_unreachable"
            title="Dominio non raggiungibile"
            detail={apiErr.message}
            urlHint={String(apiErr.details?.domain || '')}
            primaryLabel="Aggiorna dominio da Telegram"
            onPrimary={handleResolveScDomain}
            primaryLoading={resolvingDomain}
            secondaryLabel="Imposta dominio manualmente"
            onSecondary={() => navigate('/settings')}
            secondaryAsLink
          />
        ) : (
          <ErrorCard
            variant="offline"
            title={isTwitchOffline ? 'Canale attualmente offline' : 'Flusso non disponibile'}
            detail={apiErr?.message || (streamQuery.error instanceof Error ? streamQuery.error.message : 'Errore riproduzione.')}
            primaryLabel="Riprova"
            onPrimary={() => streamQuery.refetch()}
            secondaryLabel={isTwitchOffline ? 'Apri VOD' : undefined}
            onSecondary={isTwitchOffline ? () => setShowTwitchVodsFallback(true) : undefined}
          />
        )
      ) : (
        <div
          ref={frameRef}
          className={`${styles.stageLayout} ${isFullscreen ? styles.stageLayoutFullscreen : ''} ${hideFsControls ? styles.stageCursorHidden : ''}`}
          onMouseMove={bumpHud}
          onMouseEnter={bumpHud}
        >
          <div className={styles.playerColumn}>
            <div
              className={`${styles.playerFrame} ${hidePlayerCursor ? styles.playerCursorHidden : ''}`}
              onMouseMove={bumpHud}
              onMouseEnter={bumpHud}
              onMouseLeave={() => {
                if (!isFullscreen) setHudVisible(true);
              }}
            >
              {useYouTubeIframe ? (
                <>
                  <iframe
                    ref={ytIframeRef}
                    className={styles.video}
                    src={youtubeEmbedSrc}
                    title={streamQuery.data?.title || target.title}
                    allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                    allowFullScreen
                    referrerPolicy="strict-origin-when-cross-origin"
                    style={{ border: 'none' }}
                    onLoad={() => {
                      const win = ytIframeRef.current?.contentWindow;
                      if (!win) return;
                      try {
                        win.postMessage(JSON.stringify({ event: 'listening' }), '*');
                        win.postMessage(
                          JSON.stringify({ event: 'command', func: 'addEventListener', args: ['onStateChange'] }),
                          '*'
                        );
                      } catch {
                        // ignora
                      }
                    }}
                  />
                  {isWpGuest ? (
                    <div
                      style={{ position: 'absolute', inset: 0, zIndex: 10, cursor: 'default' }}
                      onDoubleClick={handleToggleFullscreen}
                      title="Riproduzione controllata dall'host del Watch Party"
                    />
                  ) : null}
                </>
              ) : (
                <>
                  <video
                    ref={videoRef}
                    className={styles.video}
                    playsInline
                    onClick={isWpGuest ? undefined : handleTogglePlay}
                    onDoubleClick={handleToggleFullscreen}
                  />
                  <audio ref={audioRef} className={styles.hiddenAudio} />
                </>
              )}

              {/* Banner video +18 YouTube che richiede accesso con codice dispositivo */}
              {target?.source === 'youtube' && streamQuery.data?.requiresAuth ? (
                <div
                  style={{
                    position: 'absolute',
                    top: 12,
                    left: '50%',
                    transform: 'translateX(-50%)',
                    zIndex: 25,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    padding: '8px 14px',
                    borderRadius: 8,
                    backgroundColor: 'rgba(18, 18, 18, 0.92)',
                    border: '1px solid rgba(255, 255, 255, 0.16)',
                    boxShadow: '0 6px 20px rgba(0,0,0,0.45)',
                    color: '#fff',
                    fontSize: 13,
                  }}
                >
                  <span>Video con limiti di età (+18): accedi con codice YouTube per sbloccarlo.</span>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    style={{ height: 30, fontSize: 12, whiteSpace: 'nowrap' }}
                    onClick={() => setShowYtAuthModal(true)}
                  >
                    Accedi con codice
                  </button>
                </div>
              ) : null}

              {/* Pannello diagnostico player (scorciatoia Ctrl+Shift+D) */}
              {diagOpen ? (
                <div
                  role="region"
                  aria-label="Diagnostica Player"
                  onClick={(e) => e.stopPropagation()}
                  style={{
                    position: 'absolute',
                    top: 12,
                    left: 12,
                    zIndex: 40,
                    maxWidth: 520,
                    background: 'rgba(12, 10, 22, 0.92)',
                    border: '1px solid rgba(168, 85, 247, 0.55)',
                    borderRadius: 10,
                    padding: '12px 14px',
                    color: '#f3f0ff',
                    fontSize: 12,
                    fontFamily: 'monospace',
                    lineHeight: 1.5,
                    boxShadow: '0 8px 28px rgba(124, 58, 237, 0.28)',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                    <strong>DIAGNOSTICA PLAYER (Ctrl+Shift+D)</strong>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 22, padding: '0 6px', fontSize: 11 }}
                      onClick={() => setDiagOpen(false)}
                    >
                      Chiudi
                    </button>
                  </div>
                  <div>Sorgente: {target.source} · Modalità attiva: <strong>{activeModeLabel}</strong></div>
                  {target.source === 'youtube' ? <div>Fallback YouTube: {fallbackReasonLabel}</div> : null}
                  {target.source === 'movies_tv' ? (
                    <div>Dominio risolto: {streamQuery.data?.resolvedDomain || scDetailQuery.data?.domain || 'auto'}</div>
                  ) : null}
                  <div style={{ wordBreak: 'break-all' }}>URL (senza token): {sanitizedDiagUrl}</div>
                  <div>
                    Stato proxy / HTTP: {diagHttpStatuses.length > 0 ? diagHttpStatuses.join(' | ') : (effectiveUrl.includes('/api/v1/proxy/') ? 'Proxy attivo (in attesa richieste)' : 'Diretto')}
                  </div>
                  <div>
                    Errori hls.js / video: {diagHlsErrors.length > 0 ? diagHlsErrors.join(' ; ') : (playbackError || 'Nessuno')}
                  </div>
                </div>
              ) : null}

              {/* Controlli on-screen VOD stile Twixy: Indietro (-10s), Pausa/Play, Avanti (+30s) */}
              {!useYouTubeIframe && !streamQuery.data?.isLive && !streamQuery.isLoading && !playbackError ? (
                <div
                  className={`${styles.vodOverlayHud} ${!showVodOnScreenHud ? styles.vodOverlayHudHidden : ''}`}
                  aria-hidden={!showVodOnScreenHud}
                >
                  <button
                    type="button"
                    className={styles.vodHudBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleSeekRelative(-10);
                    }}
                    title="Indietro 10 secondi (←)"
                    aria-label="Indietro 10 secondi"
                  >
                    <RotateCcw size={22} />
                    <span>-10s</span>
                  </button>
                  <button
                    type="button"
                    className={`${styles.vodHudBtn} ${styles.vodHudBtnCenter}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleTogglePlay();
                    }}
                    title={isPlaying ? 'Pausa (Spazio)' : 'Riproduci (Spazio)'}
                    aria-label={isPlaying ? 'Pausa' : 'Riproduci'}
                  >
                    {isPlaying ? <Pause size={28} /> : <Play size={28} />}
                  </button>
                  <button
                    type="button"
                    className={styles.vodHudBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleSeekRelative(30);
                    }}
                    title="Avanti 30 secondi (→)"
                    aria-label="Avanti 30 secondi"
                  >
                    <RotateCw size={22} />
                    <span>+30s</span>
                  </button>
                </div>
              ) : null}

              {seekFeedback ? <div className={styles.seekFeedbackBadge}>{seekFeedback}</div> : null}

              {/* Clip Studio locale stile Twixy Claude (visibile anche a schermo intero!) */}
              {clipStudioOpen || clipResult || clipError ? (
                <div className={styles.clipToast} role="dialog" aria-label="Clip Studio" onClick={(e) => e.stopPropagation()}>
                  <div className={styles.clipToastHeader}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <Scissors size={14} />
                      {clipResult ? 'Clip salvata sul PC!' : 'Clip Studio (Locale)'}
                    </span>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 24, padding: '0 6px' }}
                      onClick={() => {
                        setClipStudioOpen(false);
                        setClipResult(null);
                        setClipError('');
                      }}
                      aria-label="Chiudi Clip Studio"
                    >
                      <X size={12} />
                    </button>
                  </div>

                  {clipStudioOpen && !clipResult ? (
                    <>
                      <p style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
                        Ritaglia gli ultimi secondi dal buffer live in MP4
                        {clipBufferSec !== null ? ` · Buffer pronto: ${Math.round(clipBufferSec)}s` : ''}
                      </p>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                        {[15, 30, 60, 90, 120].map((sec) => (
                          <button
                            key={sec}
                            type="button"
                            className={clipDurationSec === sec ? 'sc-btn-primary' : 'sc-btn-secondary'}
                            style={{ height: 28, padding: '0 9px', fontSize: 12 }}
                            onClick={() => setClipDurationSec(sec)}
                            disabled={clipCreating}
                          >
                            {sec}s
                          </button>
                        ))}
                      </div>
                      <div className={styles.clipToastActions}>
                        <button
                          type="button"
                          className="sc-btn-primary"
                          style={{ height: 32, fontSize: 12, width: '100%', justifyContent: 'center' }}
                          onClick={() => void handleCreateClip(clipDurationSec)}
                          disabled={clipCreating}
                        >
                          <Scissors size={13} />
                          {clipCreating ? 'Esportazione MP4 in corso…' : `Salva ultimi ${clipDurationSec}s (.mp4)`}
                        </button>
                      </div>
                    </>
                  ) : null}

                  {clipError ? (
                    <p style={{ fontSize: 12, color: 'var(--accent-fg)', lineHeight: 1.4 }}>{clipError}</p>
                  ) : null}

                  {clipResult ? (
                    <>
                      <p style={{ fontSize: 12, color: 'var(--secondary-text-color)', wordBreak: 'break-all' }}>
                        <strong>{clipResult.file_name || clipResult.title}</strong>
                        {clipResult.duration_sec ? ` · ${clipResult.duration_sec}s` : ''}
                        {clipResult.size_bytes ? ` · ${(clipResult.size_bytes / (1024 * 1024)).toFixed(1)} MB` : ''}
                      </p>
                      <p style={{ fontSize: 11, color: 'var(--tertiary-text-color)', wordBreak: 'break-all' }}>
                        {clipResult.file_path || clipResult.clip_url}
                      </p>
                      <div className={styles.clipToastActions}>
                        {clipResult.file_path ? (
                          <>
                            <button
                              type="button"
                              className="sc-btn-primary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                if (clipResult.file_path && window.scena?.openPath) {
                                  void window.scena.openPath(clipResult.file_path);
                                }
                              }}
                            >
                              <Play size={13} />
                              Apri video
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                if (clipResult.file_path && window.scena?.showItemInFolder) {
                                  void window.scena.showItemInFolder(clipResult.file_path);
                                }
                              }}
                            >
                              <FolderOpen size={13} />
                              Cartella
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => void handleCopyClipUrl(clipResult.file_path || clipResult.clip_url)}
                            >
                              {clipCopied ? <Check size={13} /> : <Copy size={13} />}
                              {clipCopied ? 'Copiato' : 'Percorso'}
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="sc-btn-primary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => void handleCopyClipUrl(clipResult.clip_url)}
                            >
                              {clipCopied ? <Check size={13} /> : <Copy size={13} />}
                              {clipCopied ? 'Link copiato' : 'Copia link'}
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                const u = clipResult.edit_url || clipResult.clip_url;
                                if (window.scena?.openExternal) window.scena.openExternal(u);
                                else window.open(u, '_blank', 'noopener,noreferrer');
                              }}
                            >
                              <ExternalLink size={13} />
                              Apri
                            </button>
                          </>
                        )}
                      </div>
                    </>
                  ) : null}
                </div>
              ) : null}

              {resumePromptSec !== null ? (
                <div className={styles.resumePromptBar} role="dialog" aria-label="Riprendi riproduzione">
                  <span className={styles.resumePromptText}>
                    Vuoi riprendere da <strong>{formatDuration(resumePromptSec)}</strong>?
                  </span>
                  <div className={styles.resumePromptActions}>
                    <button
                      type="button"
                      className="sc-btn-primary"
                      style={{ height: 30, padding: '0 12px', fontSize: 12 }}
                      onClick={() => {
                        const sec = resumePromptSec;
                        setResumePromptSec(null);
                        resumePromptPendingRef.current = false;
                        if (useYouTubeIframe) {
                          sendYtBridgeCommand({
                            cmd: 'play',
                            sec,
                            paused: false,
                            forceSeek: true,
                          });
                          ytTimeRef.current = sec;
                          ytTimeAtRef.current = Date.now();
                          setCurrentTime(sec);
                        } else if (videoRef.current) {
                          videoRef.current.currentTime = sec;
                          if (audioRef.current && streamType === 'split') {
                            audioRef.current.currentTime = sec;
                          }
                          setCurrentTime(sec);
                          videoRef.current.play().catch(() => {});
                        }
                      }}
                    >
                      Riprendi da {formatDuration(resumePromptSec)}
                    </button>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 30, padding: '0 10px', fontSize: 12 }}
                      onClick={() => {
                        setResumePromptSec(null);
                        resumePromptPendingRef.current = false;
                      }}
                    >
                      Dall&apos;inizio
                    </button>
                  </div>
                </div>
              ) : null}

              {streamQuery.isLoading ? (
                <div className={styles.loadingOverlay}>Estrazione flusso video in corso…</div>
              ) : playbackError && !useYouTubeIframe ? (
                <div className={styles.loadingOverlay}>
                  <p>{playbackError}</p>
                  <button type="button" className="sc-btn-primary" onClick={() => streamQuery.refetch()}>
                    Riprova
                  </button>
                </div>
              ) : null}
            </div>

            <div
              className={`${styles.controlsBar} ${hideFsControls ? styles.controlsBarHidden : ''}`}
              onMouseEnter={() => {
                hudHoveringControlsRef.current = true;
                setHudVisible(true);
              }}
              onMouseLeave={() => {
                hudHoveringControlsRef.current = false;
                bumpHud();
              }}
            >
            {!useYouTubeIframe ? (
              <div className={styles.seekRow}>
                {streamQuery.data?.isLive ? (
                  <button
                    type="button"
                    className={`${styles.livePillBtn} ${liveLatencySec !== null && liveLatencySec > 4.5 ? styles.livePillBtnBehind : ''}`}
                    onClick={() => {
                      if (!isWpGuest) snapToLiveEdge(true);
                    }}
                    disabled={isWpGuest}
                    title={
                      isWpGuest
                        ? 'Diretta sincronizzata con l’host del Watch Party'
                        : 'Clicca per riagganciare istantaneamente la diretta (latenza Twixy)'
                    }
                  >
                    <span>● LIVE</span>
                    {liveLatencySec !== null ? <span>· {liveLatencySec.toFixed(1)}s</span> : null}
                  </button>
                ) : (
                  <>
                    <span className={styles.timeText}>{formatDuration(currentTime)}</span>
                    <input
                      type="range"
                      className={styles.seekRange}
                      min={0}
                      max={duration > 0 ? duration : 100}
                      step={1}
                      value={Math.min(currentTime, duration || 100)}
                      disabled={isWpGuest}
                      tabIndex={isWpGuest ? -1 : 0}
                      style={isWpGuest ? { pointerEvents: 'none', opacity: 0.7 } : undefined}
                      onChange={(e) => {
                        if (!isWpGuest) handleSeekChange(Number(e.target.value));
                      }}
                      aria-label={isWpGuest ? 'Avanzamento riproduzione (controllato dall’host)' : 'Avanzamento riproduzione'}
                    />
                    <span className={styles.timeText}>{formatDuration(duration)}</span>
                  </>
                )}
              </div>
            ) : null}

            <div className={styles.controlsRow}>
              <div className={styles.controlsLeft}>
                {isWpGuest ? (
                  <span
                    style={{
                      fontSize: 12,
                      fontWeight: 600,
                      color: 'var(--accent-fg)',
                      padding: '4px 10px',
                      borderRadius: 6,
                      backgroundColor: 'var(--search-bar-color)',
                      border: '1px solid var(--border-subtle-color)',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    Sincronizzato con l’host
                  </span>
                ) : (
                  <>
                    <button
                      type="button"
                      className={styles.ctrlBtn}
                      onClick={() => handleSeekRelative(-10)}
                      title="Indietro 10s (←)"
                      aria-label="Indietro 10 secondi"
                    >
                      <RotateCcw size={14} />
                      -10s
                    </button>

                    <button
                      type="button"
                      className={styles.ctrlBtn}
                      onClick={handleTogglePlay}
                      aria-label={isPlaying ? 'Pausa' : 'Riproduci'}
                      title={
                        streamQuery.data?.isLive && !isPlaying
                          ? 'Riprendi dalla diretta'
                          : isPlaying
                            ? 'Pausa (Spazio)'
                            : 'Riproduci (Spazio)'
                      }
                    >
                      {isPlaying ? <Pause size={15} /> : <Play size={15} />}
                      {isPlaying ? 'Pausa' : streamQuery.data?.isLive ? 'Diretta' : 'Play'}
                    </button>

                    <button
                      type="button"
                      className={styles.ctrlBtn}
                      onClick={() => handleSeekRelative(streamQuery.data?.isLive ? 10 : 30)}
                      title={streamQuery.data?.isLive ? 'Avanti 10s (→)' : 'Avanti 30s (→)'}
                      aria-label={streamQuery.data?.isLive ? 'Avanti 10 secondi' : 'Avanti 30 secondi'}
                    >
                      {streamQuery.data?.isLive ? '+10s' : '+30s'}
                      <RotateCw size={14} />
                    </button>
                  </>
                )}

                {!useYouTubeIframe ? (
                  <>
                    <button
                      type="button"
                      className={styles.ctrlBtn}
                      onClick={() => setMuted(!muted)}
                      aria-label={muted ? 'Riattiva audio' : 'Disattiva audio'}
                    >
                      {muted || volume === 0 ? <VolumeX size={15} /> : <Volume2 size={15} />}
                    </button>

                    <input
                      type="range"
                      className={styles.volumeRange}
                      min={0}
                      max={1}
                      step={0.05}
                      value={muted ? 0 : volume}
                      onChange={(e) => {
                        const v = Number(e.target.value);
                        setVolume(v);
                        if (v > 0 && muted) setMuted(false);
                      }}
                      aria-label="Volume"
                    />
                  </>
                ) : null}
              </div>

              <div className={styles.controlsRight}>
                {!useYouTubeIframe && hlsLevels.length > 1 ? (
                  <select
                    className={styles.select}
                    aria-label="Qualità video"
                    value={activeHlsLevel}
                    onChange={(e) => {
                      const lvl = Number(e.target.value);
                      setActiveHlsLevel(lvl);
                      if (hlsRef.current) hlsRef.current.currentLevel = lvl;
                    }}
                  >
                    <option value={-1}>Qualità: Auto</option>
                    {hlsLevels.map((l) => (
                      <option key={l.index} value={l.index}>
                        {l.label}
                      </option>
                    ))}
                  </select>
                ) : null}

                {!useYouTubeIframe && hlsLevels.length <= 1 && (streamQuery.data?.explicitQualities.length || 0) > 1 ? (
                  <select
                    className={styles.select}
                    aria-label="Qualità o feed"
                    value={
                      target.source === 'youtube'
                        ? youtubeOverrideUrl || streamQuery.data?.activeQualityValue || ''
                        : streamQuery.data?.activeQualityValue || ''
                    }
                    onChange={(e) => {
                      const val = e.target.value;
                      if (target.source === 'twitch') {
                        setPreferredTwitchQuality(val);
                      } else if (target.source === 'sport') {
                        setSelectedSportStreamIndex(Number(val) || 0);
                      } else if (target.source === 'youtube') {
                        setYoutubeOverrideUrl(val);
                      }
                    }}
                  >
                    {streamQuery.data?.explicitQualities.map((q) => (
                      <option key={q.label} value={q.value}>
                        {q.label}
                      </option>
                    ))}
                  </select>
                ) : null}

                {!useYouTubeIframe && audioTracks.length > 1 ? (
                  <select
                    className={styles.select}
                    aria-label="Traccia audio"
                    value={activeAudioTrack}
                    onChange={(e) => {
                      const idx = Number(e.target.value);
                      setActiveAudioTrack(idx);
                      if (hlsRef.current) hlsRef.current.audioTrack = idx;
                    }}
                  >
                    {audioTracks.map((tr) => (
                      <option key={tr.index} value={tr.index}>
                        Audio: {tr.label}
                      </option>
                    ))}
                  </select>
                ) : null}

                {!useYouTubeIframe && subtitleTracks.length > 0 ? (
                  <select
                    className={styles.select}
                    aria-label="Sottotitoli"
                    value={activeSubtitleTrack}
                    onChange={(e) => {
                      const idx = Number(e.target.value);
                      setActiveSubtitleTrack(idx);
                      if (hlsRef.current) hlsRef.current.subtitleTrack = idx;
                    }}
                  >
                    <option value={-1}>Sottotitoli: Off</option>
                    {subtitleTracks.map((tr) => (
                      <option key={tr.index} value={tr.index}>
                        Sub: {tr.label}
                      </option>
                    ))}
                  </select>
                ) : null}

                <button
                  type="button"
                  className={`${styles.ctrlBtn} ${isBookmarked ? styles.ctrlBtnActive : ''}`}
                  onClick={handleToggleBookmark}
                >
                  <Bookmark size={14} fill={isBookmarked ? 'currentColor' : 'none'} />
                  {isTwitchVod
                    ? isBookmarked
                      ? 'VOD salvato'
                      : 'Salva VOD'
                    : isBookmarked
                      ? 'Salvato'
                      : 'Salva in Bookmark'}
                </button>

                <button
                  type="button"
                  className={`${styles.ctrlBtn} ${castSession?.active ? styles.ctrlBtnActive : ''}`}
                  onClick={() => setShowCastModal(true)}
                  disabled={!effectiveUrl && !youtubeEmbedSrc}
                  title={
                    castSession?.active
                      ? `In trasmissione su ${castSession.device_name}`
                      : 'Trasmetti su Chromecast, Smart TV, Firestick, Kodi o rete locale'
                  }
                >
                  <Cast size={14} />
                  {castSession?.active ? 'In trasmissione' : 'Trasmetti'}
                </button>

                <button
                  type="button"
                  className={`${styles.wpMiniPill} ${wpState?.connected ? styles.wpMiniPillActive : ''}`}
                  onClick={() => navigate('/watch-party')}
                >
                  <Users size={14} />
                  {wpState?.connected ? `${wpState.peers.length} in stanza` : 'WatchParty'}
                </button>

                {wpState?.connected ? (
                  <button
                    type="button"
                    className={`${styles.ctrlBtn} ${showWpChat ? styles.ctrlBtnActive : ''}`}
                    onClick={() => setShowWpChat((v) => !v)}
                    title="Chat WatchParty"
                  >
                    <MessageSquare size={14} />
                    Chat WP
                  </button>
                ) : null}

                {target.source === 'twitch' ? (
                  <>
                    {isTwitchLive ? (
                      <button
                        type="button"
                        className={`${styles.ctrlBtn} ${clipStudioOpen ? styles.ctrlBtnActive : ''}`}
                        onClick={handleToggleClipStudio}
                        disabled={clipCreating}
                        title="Clip Studio locale (salva ultimi 15s-120s in MP4 come Twixy)"
                      >
                        <Scissors size={14} />
                        {clipCreating ? 'Esporto…' : 'Clip'}
                      </button>
                    ) : null}
                    {isTwitchVod ? (
                      <button
                        type="button"
                        className={styles.ctrlBtn}
                        onClick={() =>
                          navigate(
                            buildPlayerUrl({
                              source: 'twitch',
                              mediaId: target.mediaId,
                              title: target.mediaId,
                              coverUrl: target.coverUrl,
                            })
                          )
                        }
                        title="Torna alla diretta del canale"
                      >
                        <Radio size={14} />
                        Live
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className={`${styles.ctrlBtn} ${showTwitchVodsDrawer ? styles.ctrlBtnActive : ''}`}
                      onClick={handleToggleTwitchVods}
                      title="Sfoglia i VOD di questo canale"
                    >
                      <Film size={14} />
                      VOD
                    </button>
                    {isTwitchLive ? (
                      <button
                        type="button"
                        className={`${styles.ctrlBtn} ${showTwitchChat ? styles.ctrlBtnActive : ''}`}
                        onClick={() => setShowTwitchChat((v) => !v)}
                        title="Mostra/nascondi chat live Twitch"
                      >
                        <MessageSquare size={14} />
                        Chat
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className={styles.ctrlBtn}
                      onClick={() => setShowTwixySettings(true)}
                      title="Impostazioni Twixy (Qualità, Proxy Ad-Free, Chat & Emote)"
                      aria-label="Impostazioni Twixy"
                    >
                      <Settings size={14} />
                      Impostazioni
                    </button>
                  </>
                ) : null}

                <button
                  type="button"
                  className={`${styles.ctrlBtn} ${isPip ? styles.ctrlBtnActive : ''}`}
                  onClick={handleTogglePip}
                  title="Picture-in-Picture (tasto P)"
                  aria-label="Picture-in-Picture"
                >
                  <PictureInPicture2 size={15} />
                  PiP
                </button>

                <button
                  type="button"
                  className={styles.ctrlBtn}
                  onClick={handleToggleFullscreen}
                  aria-label={isFullscreen ? 'Esci da schermo intero' : 'Schermo intero'}
                >
                  {isFullscreen ? <Minimize size={15} /> : <Maximize size={15} />}
                </button>
              </div>
            </div>
          </div>
          </div>

          {isTwitchLive && showTwitchChat ? (
            <TwitchChatPanel channel={target.mediaId} onOpenSettings={() => setShowTwixySettings(true)} />
          ) : null}

          {wpState?.connected && showWpChat ? (
            <aside className={`ft-card ${styles.wpChatPanel}`} aria-label="Chat WatchParty">
              <h2>Chat WatchParty ({wpState.peers.length})</h2>
              <div className={styles.wpChatMessages}>
                {(wpState.chat_messages || []).length === 0 ? (
                  <p className={styles.sourceMeta}>Nessun messaggio ancora nella stanza.</p>
                ) : (
                  (wpState.chat_messages || []).map((m) => (
                    <div key={m.id}>
                      <strong style={{ color: m.is_leader ? 'var(--accent-fg)' : 'var(--primary-text-color)' }}>
                        {m.nick}:{' '}
                      </strong>
                      <span>{m.text}</span>
                    </div>
                  ))
                )}
              </div>
              <form className={styles.wpChatForm} onSubmit={handleSendWpChat}>
                <input
                  type="text"
                  className={styles.wpChatInput}
                  value={wpChatDraft}
                  onChange={(e) => setWpChatDraft(e.target.value)}
                  placeholder="Scrivi nella stanza…"
                  maxLength={500}
                />
                <button type="submit" className="sc-btn-primary" style={{ height: 32, padding: '0 10px' }} disabled={!wpChatDraft.trim()}>
                  <Send size={13} />
                </button>
              </form>
            </aside>
          ) : null}

          {/* Modali montate dentro frameRef così restano visibili anche a schermo intero! */}
          <TwixySettingsModal open={showTwixySettings} onClose={() => setShowTwixySettings(false)} />
      <YouTubeAuthModal
        open={showYtAuthModal}
        onClose={() => setShowYtAuthModal(false)}
        reason="Questo video YouTube ha limiti di età (+18). Inserisci il codice dispositivo per collegare il tuo account e sbloccare la riproduzione diretta."
        onSuccess={() => {
          setYoutubeUseEmbedFallback(false);
          streamQuery.refetch();
        }}
      />
          {showCastModal && castMediaPayload ? (
            <CastModal
              media={castMediaPayload}
              activeSession={castSession}
              onSessionChange={setCastSession}
              onClose={() => setShowCastModal(false)}
            />
          ) : null}
        </div>
      )}

      {((isTwitchOffline && showTwitchVodsFallback) || (target.source === 'twitch' && showTwitchVodsDrawer)) ? (
        <section ref={vodSectionRef} className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>VOD disponibili di {target.mediaId}</h2>
            {showTwitchVodsDrawer ? (
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 28, padding: '0 8px', fontSize: 12 }}
                onClick={() => setShowTwitchVodsDrawer(false)}
              >
                <X size={13} />
                Chiudi VOD
              </button>
            ) : null}
          </div>
          {twitchVodsQuery.isLoading ? (
            <p className={styles.sourceMeta}>Caricamento VOD…</p>
          ) : (twitchVodsQuery.data?.vods.length || 0) === 0 ? (
            <p className={styles.sourceMeta}>Nessun VOD pubblico trovato per questo canale.</p>
          ) : (
            <div className={styles.vodGrid}>
              {twitchVodsQuery.data?.vods.map((vod) => {
                const vodBmId = `twitch:vod:${vod.id}`;
                const vodSaved = savedBookmarkIds.has(vodBmId);
                return (
                  <MediaCard
                    key={vod.id}
                    title={vod.title}
                    subtitle={vod.game || vod.display_name}
                    meta={vod.created_at}
                    thumbnailUrl={vod.thumbnail_url}
                    badgeText={formatDuration(vod.duration)}
                    isBookmarked={vodSaved}
                    onToggleBookmark={() => {
                      if (vodSaved) {
                        removeBookmark.mutate(vodBmId);
                      } else {
                        upsertBookmark.mutate({
                          id: vodBmId,
                          source: 'twitch',
                          media_id: target.mediaId,
                          title: vod.title,
                          aspect: '16:9',
                          cover_url: vod.thumbnail_url,
                          duration_sec: vod.duration,
                          category: 'saved',
                          extra: {
                            vodId: vod.id,
                            channel: target.mediaId,
                            displayName: vod.display_name,
                            game: vod.game,
                            createdAt: vod.created_at,
                            kind: 'vod',
                          },
                        });
                      }
                    }}
                    onOpen={() => {
                      setShowTwitchVodsDrawer(false);
                      navigate(
                        buildPlayerUrl({
                          source: 'twitch',
                          mediaId: target.mediaId,
                          vodId: vod.id,
                          title: vod.title,
                          subtitle: `${vod.display_name || target.mediaId} · VOD Twitch`,
                          coverUrl: vod.thumbnail_url,
                        })
                      );
                    }}
                  />
                );
              })}
            </div>
          )}
        </section>
      ) : null}

      <section className={`ft-card ${styles.metaCard}`}>
        <div className={styles.metaTop}>
          <div className={styles.metaTextCol}>
            <h1>{streamQuery.data?.title || target.title}</h1>
            <p className={styles.sourceMeta}>
              {getSourceLabel(target.source)}
              {target.source === 'youtube' && (streamQuery.data?.channelId || streamQuery.data?.subtitle || target.subtitle) ? (
                <>
                  {' · '}
                  <button
                    type="button"
                    className="sc-btn-link"
                    style={{ fontSize: 'inherit', padding: 0 }}
                    onClick={() =>
                      navigate(
                        `/youtube?channel=${encodeURIComponent(
                          streamQuery.data?.channelId || streamQuery.data?.subtitle || target.subtitle || ''
                        )}`
                      )
                    }
                    title="Apri il profilo del canale YouTube"
                  >
                    {streamQuery.data?.subtitle || target.subtitle}
                  </button>
                </>
              ) : streamQuery.data?.subtitle ? (
                ` · ${streamQuery.data.subtitle}`
              ) : target.subtitle ? (
                ` · ${target.subtitle}`
              ) : (
                ''
              )}
            </p>
          </div>
          {canTrackReleases ? (
            <button
              type="button"
              className={isTrackingReleases ? 'sc-btn-primary' : 'sc-btn-secondary'}
              style={{ height: 32, fontSize: 12, flexShrink: 0 }}
              onClick={handleToggleTrackReleases}
              title="Traccia nuove uscite ed episodi nella sezione Bookmark"
            >
              {isTrackingReleases ? <BellRing size={14} /> : <Bell size={14} />}
              {isTrackingReleases ? 'Tracking attivo' : 'Segui nuovi episodi'}
            </button>
          ) : null}
        </div>

        {(streamQuery.data?.description || scDetailQuery.data?.title?.plot) ? (
          <p className={styles.description}>
            {streamQuery.data?.description || scDetailQuery.data?.title?.plot}
          </p>
        ) : null}
      </section>

      {target.source === 'movies_tv' && scDetailQuery.data?.title?.seasons && scDetailQuery.data.title.seasons.length > 0 ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>Episodi</h2>
            <select
              className={styles.select}
              aria-label="Seleziona stagione"
              value={target.seasonNumber || scDetailQuery.data.title.current_season || 1}
              onChange={(e) => {
                const sn = Number(e.target.value);
                navigate(
                  buildPlayerUrl({
                    ...target,
                    mediaType: 'tv',
                    seasonNumber: sn,
                    episodeId: undefined,
                    episodeNumber: undefined,
                  })
                );
              }}
            >
              {scDetailQuery.data.title.seasons.map((s) => (
                <option key={s.id} value={s.number}>
                  {s.name || `Stagione ${s.number}`} ({s.episodes_count} ep.)
                </option>
              ))}
            </select>
          </div>

          <div className={styles.episodeGrid}>
            {scDetailQuery.data.title.episodes.map((ep) => {
              const active = ep.id === target.episodeId;
              const sn = target.seasonNumber || scDetailQuery.data.title.current_season || 1;
              return (
                <button
                  key={ep.id}
                  type="button"
                  className={`${styles.episodeBtn} ${active ? styles.episodeBtnActive : ''}`}
                  onClick={() =>
                    navigate(
                      buildPlayerUrl({
                        ...target,
                        mediaType: 'tv',
                        seasonNumber: sn,
                        episodeId: ep.id,
                        episodeNumber: ep.number,
                        subtitle: `S${String(sn).padStart(2, '0')} E${String(ep.number).padStart(2, '0')} · ${ep.name}`,
                      })
                    )
                  }
                >
                  <span className={styles.episodeNum}>
                    S{String(sn).padStart(2, '0')} E{String(ep.number).padStart(2, '0')}
                  </span>
                  <span className={styles.episodeTitle}>{ep.name}</span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {target.source === 'anime' && (animeEpisodesQuery.data?.episodes.length || 0) > 0 ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>Episodi ({animeEpisodesQuery.data?.episodes.length})</h2>
            <select
              className={styles.select}
              aria-label="Lingua anime"
              value={target.lang || 'SUB_ITA'}
              onChange={(e) =>
                navigate(
                  buildPlayerUrl({
                    ...target,
                    lang: e.target.value,
                  })
                )
              }
            >
              <option value="SUB_ITA">SUB ITA</option>
              <option value="DUB_ITA">DUB ITA</option>
            </select>
          </div>

          <div className={styles.episodeGrid}>
            {animeEpisodesQuery.data?.episodes.map((ep) => {
              const active = ep.number === (target.episodeNumber || 1);
              return (
                <button
                  key={ep.id || ep.number}
                  type="button"
                  className={`${styles.episodeBtn} ${active ? styles.episodeBtnActive : ''}`}
                  onClick={() =>
                    navigate(
                      buildPlayerUrl({
                        ...target,
                        episodeNumber: ep.number,
                        mediaId: `${target.slug || target.mediaId.split(':')[0]}:${ep.number}`,
                      })
                    )
                  }
                >
                  <span className={styles.episodeNum}>Episodio {ep.number}</span>
                  <span className={styles.episodeTitle}>{ep.title}</span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}
      {target.source === 'sport' && sportDetails && (sportDetails.stats.length > 0 || sportDetails.events.length > 0) ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <h2>Statistiche & Cronaca Live (VAZN)</h2>
          {sportDetails.stats.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {sportDetails.stats.slice(0, 12).map((st, idx) => (
                <div
                  key={idx}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '64px 1fr 64px',
                    gap: 8,
                    padding: '6px 10px',
                    borderRadius: 4,
                    backgroundColor: 'var(--search-bar-color)',
                    fontSize: 12,
                  }}
                >
                  <strong className="tabular-nums">{String(st.home ?? st.home_value ?? '-')}</strong>
                  <span style={{ textAlign: 'center', color: 'var(--secondary-text-color)' }}>
                    {String(st.name ?? st.label ?? st.type ?? 'Stat')}
                  </span>
                  <strong className="tabular-nums" style={{ textAlign: 'right' }}>
                    {String(st.away ?? st.away_value ?? '-')}
                  </strong>
                </div>
              ))}
            </div>
          ) : null}
          {sportDetails.events.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              {sportDetails.events.slice(0, 15).map((ev, idx) => (
                <div
                  key={idx}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '5px 8px',
                    borderRadius: 4,
                    backgroundColor: 'var(--search-bar-color)',
                    fontSize: 12,
                  }}
                >
                  <span className="tabular-nums" style={{ color: 'var(--accent-fg)', minWidth: 34 }}>
                    {String(ev.minute ?? ev.time ?? '')}
                  </span>
                  <strong>{String(ev.player ?? ev.text ?? ev.type ?? 'Evento')}</strong>
                  <span style={{ marginLeft: 'auto', color: 'var(--tertiary-text-color)' }}>
                    {String(ev.type ?? ev.kind ?? '')}
                  </span>
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}

      {streamQuery.error ? (
        <TwixySettingsModal open={showTwixySettings} onClose={() => setShowTwixySettings(false)} />
      ) : null}
    </div>
  );
}
```

## FILE: src/modules/player/pages/player-view/README.md
```markdown
# Page: `player-view`

- **Route:** `/player`
- **Query params:** `source`, `mediaId`, `title`, plus optional `slug`, `seasonNumber`, `episodeId`, `episodeNumber`, `lang`, `sportType`, `vodId`, `startPosSec`
- **Deps:** `usePlayerStream`, `useScTitleDetailForPlayer`, `useAnimeEpisodesForPlayer`, `useTwitchVodsForPlayer`, `WatchPartyBar`, `useBookmarks`
```

## FILE: src/modules/player/README.md
```markdown
# Module: `player`

- **Owns:** Player unificato HTML5 + `hls.js` + audio adaptive sincronizzato (YouTube), controlli uniformi in stile FreeTube, selettore stagioni/episodi per Serie TV e Anime, salvataggio Bookmark e sincronizzazione playback WatchParty.
- **Routes:** `/player`
- **Data deps:** Stream endpoints di tutte le 5 sorgenti + `@/modules/watch-party` + `@/modules/bookmarks`
```

## FILE: src/modules/player/stores/player.store.ts
```typescript
import { create } from 'zustand';

export interface IPlayerUiState {
  volume: number;
  muted: boolean;
  preferredTwitchQuality: string;
  selectedSportStreamIndex: number;
  showTwitchVodsFallback: boolean;
  setVolume: (volume: number) => void;
  setMuted: (muted: boolean) => void;
  setPreferredTwitchQuality: (q: string) => void;
  setSelectedSportStreamIndex: (idx: number) => void;
  setShowTwitchVodsFallback: (show: boolean) => void;
  reset: () => void;
}

const INITIAL_STATE = {
  volume: 0.9,
  muted: false,
  preferredTwitchQuality: '',
  selectedSportStreamIndex: 0,
  showTwitchVodsFallback: false,
};

export const usePlayerUiStore = create<IPlayerUiState>()((set) => ({
  ...INITIAL_STATE,
  setVolume: (volume) => set({ volume: Math.max(0, Math.min(1, volume)) }),
  setMuted: (muted) => set({ muted }),
  setPreferredTwitchQuality: (preferredTwitchQuality) => set({ preferredTwitchQuality }),
  setSelectedSportStreamIndex: (selectedSportStreamIndex) => set({ selectedSportStreamIndex }),
  setShowTwitchVodsFallback: (showTwitchVodsFallback) => set({ showTwitchVodsFallback }),
  reset: () => set({ ...INITIAL_STATE }),
}));
```

## FILE: src/modules/player/utils/playerUrl.ts
```typescript
import type { IPlayerTarget, ScenaSource } from '@/shared/types/scena.types';

const VALID_SOURCE_RX = /^[a-z][a-z0-9_]{1,31}$/;

export function buildPlayerUrl(target: IPlayerTarget): string {
  const params = new URLSearchParams({
    source: target.source,
    mediaId: target.mediaId,
    title: target.title,
  });
  if (target.subtitle) params.set('subtitle', target.subtitle);
  if (target.coverUrl) params.set('coverUrl', target.coverUrl);
  if (target.slug) params.set('slug', target.slug);
  if (target.mediaType) params.set('mediaType', target.mediaType);
  if (target.seasonNumber !== undefined) params.set('seasonNumber', String(target.seasonNumber));
  if (target.episodeId !== undefined) params.set('episodeId', String(target.episodeId));
  if (target.episodeNumber !== undefined) params.set('episodeNumber', String(target.episodeNumber));
  if (target.lang) params.set('lang', target.lang);
  if (target.sportType !== undefined) params.set('sportType', String(target.sportType));
  if (target.sportStreamIndex !== undefined) params.set('sportStreamIndex', String(target.sportStreamIndex));
  if (target.vodId) params.set('vodId', target.vodId);
  if (target.startPosSec && target.startPosSec > 0) params.set('startPosSec', String(Math.floor(target.startPosSec)));
  if (target.startPaused) params.set('startPaused', '1');
  return `/player?${params.toString()}`;
}

export function parsePlayerTarget(search: string): IPlayerTarget | null {
  const params = new URLSearchParams(search);
  const rawSource = (params.get('source') || '').trim().toLowerCase() as ScenaSource;
  const mediaId = params.get('mediaId') || '';
  if (!VALID_SOURCE_RX.test(rawSource) || !mediaId) return null;

  const num = (key: string): number | undefined => {
    const v = params.get(key);
    if (!v) return undefined;
    const n = Number(v);
    return Number.isFinite(n) ? n : undefined;
  };

  return {
    source: rawSource,
    mediaId,
    title: params.get('title') || mediaId,
    subtitle: params.get('subtitle') || undefined,
    coverUrl: params.get('coverUrl') || undefined,
    slug: params.get('slug') || undefined,
    mediaType: params.get('mediaType') || undefined,
    seasonNumber: num('seasonNumber'),
    episodeId: num('episodeId'),
    episodeNumber: num('episodeNumber'),
    lang: params.get('lang') || undefined,
    sportType: num('sportType'),
    sportStreamIndex: num('sportStreamIndex'),
    vodId: params.get('vodId') || undefined,
    startPosSec: num('startPosSec'),
    startPaused: params.get('startPaused') === '1',
  };
}
```

## FILE: src/modules/settings/hooks/settingsKeys.ts
```typescript
export const settingsKeys = {
  all: ['settings'] as const,
  detail: () => [...settingsKeys.all, 'detail'] as const,
} as const;
```

## FILE: src/modules/settings/hooks/useSettings.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { ISettingsData } from '@/shared/types/scena.types';
import { settingsKeys } from './settingsKeys';

export function useSettings(enabled = true) {
  return useQuery({
    queryKey: settingsKeys.detail(),
    queryFn: () => scenaClient.getSettings(),
    enabled,
    staleTime: 60_000,
  });
}

export function useSettingsMutations() {
  const queryClient = useQueryClient();

  const updateSettings = useMutation({
    mutationFn: (patch: Partial<ISettingsData>) => scenaClient.updateSettings(patch),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: settingsKeys.all });
    },
  });

  const refreshDomainFromTelegram = useMutation({
    mutationFn: () => scenaClient.resolveScDomain(true),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: settingsKeys.all });
    },
  });

  return { updateSettings, refreshDomainFromTelegram };
}
```

## FILE: src/modules/settings/index.ts
```typescript
export { SettingsPage } from './pages/settings-main';
export { settingsKeys } from './hooks/settingsKeys';
export { useSettings, useSettingsMutations } from './hooks/useSettings';
export { useSettingsUiStore } from './stores/settings.store';
export type { ISettingsUiState } from './stores/settings.store';
```

## FILE: src/modules/settings/pages/settings-main/index.ts
```typescript
export { SettingsPage } from './settings-main';
```

## FILE: src/modules/settings/pages/settings-main/README.md
```markdown
# Page: `settings-main`

- **Route:** `/settings`
- **Deps:** `useSettings`, `useSettingsMutations`, `useSettingsUiStore`, `useAppShellStore`
```

## FILE: src/modules/settings/pages/settings-main/settings-main.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 820px;
}

.section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.helper {
  font-size: 13px;
  color: var(--tertiary-text-color);
}

.themeOptions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.themeCard {
  min-width: 140px;
  padding: 10px 14px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.themeCard:hover {
  border-color: var(--accent-fg);
}

.themeCardActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.themeCardSub {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.themeCardActive .themeCardSub {
  color: var(--primary-color-text);
  opacity: 0.9;
}

.row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.domainBadge {
  padding: 6px 10px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  font-size: 13px;
  font-weight: 500;
  color: var(--primary-text-color);
}

.input {
  flex: 1;
  min-width: 220px;
  height: 36px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
}

.input:focus {
  outline: none;
  border-color: var(--accent-fg);
}

.notice {
  font-size: 13px;
  color: var(--accent-fg);
}

.sourcesList {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sourceRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
}

.sourceInfo {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sourceName {
  font-size: 14px;
  font-weight: 500;
  color: var(--primary-text-color);
}

.sourceEngine {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.pillOk {
  padding: 2px 8px;
  border-radius: 4px;
  background-color: var(--success-color);
  color: var(--primary-color-text);
  font-size: 11px;
  font-weight: 500;
}

.pillErr {
  padding: 2px 8px;
  border-radius: 4px;
  background-color: var(--destructive-color);
  color: var(--primary-color-text);
  font-size: 11px;
  font-weight: 500;
}

.historyRowControls {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.switchWrap {
  position: relative;
  display: inline-flex;
  align-items: center;
  width: 44px;
  height: 24px;
  cursor: pointer;
}

.switchInput {
  opacity: 0;
  width: 0;
  height: 0;
  position: absolute;
}

.switchSlider {
  position: absolute;
  inset: 0;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.35);
  border: 1px solid var(--border-subtle-color);
  transition: background 160ms ease, border-color 160ms ease;
}

.switchSlider::before {
  content: '';
  position: absolute;
  left: 2px;
  top: 2px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #ffffff;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.35);
  transition: transform 160ms ease;
}

.switchInput:checked + .switchSlider {
  background: linear-gradient(135deg, #7c3aed, #a855f7);
  border-color: var(--purple-outline-hover);
}

.switchInput:checked + .switchSlider::before {
  transform: translateX(20px);
}

.switchInput:focus-visible + .switchSlider {
  box-shadow: 0 0 0 2px var(--accent-fg);
}
```

## FILE: src/modules/settings/pages/settings-main/settings-main.tsx
```tsx
import { type FormEvent, useEffect, useState } from 'react';
import { Bell, Download, RefreshCw, Save, Trash2 } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { useWatchPartyState } from '@/modules/watch-party';
import { useWatchHistory, useWatchHistoryMutations, watchHistoryKeys } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { ICoreUpdateStatus, ScenaTheme } from '@/shared/types/scena.types';
import { useSettings, useSettingsMutations } from '../../hooks/useSettings';
import { useSettingsUiStore } from '../../stores/settings.store';
import styles from './settings-main.module.css';

const HISTORY_APPS: Array<{ id: string; label: string; desc: string }> = [
  { id: 'youtube', label: 'YouTube', desc: 'Cronologia video guardati su YouTube' },
  { id: 'twitch', label: 'Twitch', desc: 'Cronologia dirette Live e VOD guardati' },
  { id: 'anime', label: 'Anime', desc: 'Cronologia episodio per episodio' },
  { id: 'movies_tv', label: 'Film & Serie TV', desc: 'Cronologia film ed episodi di serie TV' },
  { id: 'sport', label: 'Sport', desc: 'Cronologia dirette sportive guardate' },
];

function formatCacheBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

const THEMES: Array<{ value: ScenaTheme; label: string; desc: string }> = [
  { value: 'dark', label: 'Scuro', desc: 'Charcoal Matte (FreeTube Dark)' },
  { value: 'black', label: 'Nero', desc: 'True OLED Black' },
  { value: 'light', label: 'Chiaro', desc: 'Soft Paper Gray (FreeTube Light)' },
];

const SOURCE_LABELS: Record<string, string> = {
  youtube: 'YouTube (FreeTube)',
  twitch: 'Twitch (Twixy)',
  sport: 'Sport (VAZN)',
  anime: 'Anime (AnimeUnion)',
  movies_tv: 'Film & Serie TV (StreamingCommunity)',
};

export function SettingsPage() {
  const theme = useAppShellStore((s) => s.theme);
  const setTheme = useAppShellStore((s) => s.setTheme);

  const overrideDraft = useSettingsUiStore((s) => s.overrideDraft);
  const statusMessage = useSettingsUiStore((s) => s.statusMessage);
  const setOverrideDraft = useSettingsUiStore((s) => s.setOverrideDraft);
  const setStatusMessage = useSettingsUiStore((s) => s.setStatusMessage);

  const queryClient = useQueryClient();
  const { data } = useSettings();
  const { data: wpState } = useWatchPartyState();
  const { data: historyData } = useWatchHistory('');
  const { clear: clearHistory } = useWatchHistoryMutations();
  const { updateSettings, refreshDomainFromTelegram } = useSettingsMutations();
  const [brokerHost, setBrokerHost] = useState('');
  const [brokerPort, setBrokerPort] = useState('8883');
  const [brokerUser, setBrokerUser] = useState('');
  const [brokerPass, setBrokerPass] = useState('');
  const [brokerNotice, setBrokerNotice] = useState('');
  const [wpLinkBase, setWpLinkBase] = useState('');
  const [catalogUrl, setCatalogUrl] = useState('');
  const [linksNotice, setLinksNotice] = useState('');
  const [historyNotice, setHistoryNotice] = useState('');
  const [ytHistoryCount, setYtHistoryCount] = useState<number>(0);
  const [ytHistoryBytes, setYtHistoryBytes] = useState<number>(0);
  const [coreUpdate, setCoreUpdate] = useState<ICoreUpdateStatus | null>(null);
  const [coreUpdateBusy, setCoreUpdateBusy] = useState(false);
  const [coreUpdateFeedback, setCoreUpdateFeedback] = useState('');
  const [startupNotify, setStartupNotify] = useState(false);
  const [startupNotifySupported, setStartupNotifySupported] = useState(true);
  const [startupNotifyMsg, setStartupNotifyMsg] = useState('');
  const isInActiveWatchParty = Boolean(wpState && wpState.room_code && wpState.status !== 'disconnected');

  useEffect(() => {
    window.scena?.getStartupNotify?.()
      .then((res) => {
        if (res && res.ok) {
          setStartupNotify(Boolean(res.openAtLogin));
          setStartupNotifySupported(Boolean(res.supported));
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    window.scena?.youtube
      ?.getState?.()
      .then((res) => {
        if (res && res.ok) {
          const hist = res.history || [];
          setYtHistoryCount(hist.length);
          try {
            setYtHistoryBytes(hist.length > 0 ? new Blob([JSON.stringify(hist)]).size : 0);
          } catch {
            setYtHistoryBytes(0);
          }
        }
      })
      .catch(() => {});
  }, []);

  const historyEnabledMap: Record<string, boolean> = {
    youtube: true,
    twitch: true,
    anime: true,
    movies_tv: true,
    sport: true,
    ...(data?.settings?.history_enabled || {}),
  };

  const handleToggleAppHistory = async (appId: string, nextEnabled: boolean) => {
    setHistoryNotice('');
    updateSettings.mutate(
      { history_enabled: { ...historyEnabledMap, [appId]: nextEnabled } },
      {
        onSuccess: () => {
          queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
          const appName = HISTORY_APPS.find((a) => a.id === appId)?.label || appId;
          setHistoryNotice(
            nextEnabled
              ? `Cronologia attivata per ${appName}.`
              : `Cronologia disattivata per ${appName}.`
          );
        },
      }
    );
    if (appId === 'youtube') {
      try {
        await window.scena?.youtube?.updateSettings?.({ rememberHistory: nextEnabled });
      } catch {
        // ignora se il modulo YouTube non è installato
      }
    }
  };

  const handleClearAppHistory = async (appId: string, label: string) => {
    setHistoryNotice('');
    if (appId === 'youtube') {
      try {
        await window.scena?.youtube?.clearHistory?.();
        setYtHistoryCount(0);
        setYtHistoryBytes(0);
      } catch {
        // modulo YouTube non installato
      }
      clearHistory.mutate('youtube', {
        onSettled: () => setHistoryNotice(`Cronologia di ${label} svuotata.`),
      });
      return;
    }
    clearHistory.mutate(appId, {
      onSuccess: () => setHistoryNotice(`Cronologia di ${label} svuotata.`),
      onError: () => setHistoryNotice(`Impossibile svuotare la cronologia di ${label}.`),
    });
  };

  const handleClearAllHistory = async () => {
    setHistoryNotice('');
    try {
      await window.scena?.youtube?.clearHistory?.();
      setYtHistoryCount(0);
      setYtHistoryBytes(0);
    } catch {
      // ignora se YouTube non è installato
    }
    clearHistory.mutate('', {
      onSuccess: () => setHistoryNotice('Tutta la cronologia e la cache visualizzazioni sono state cancellate.'),
      onError: () => setHistoryNotice('Errore durante la cancellazione della cronologia.'),
    });
  };

  useEffect(() => {
    window.scena?.getCoreUpdateStatus?.().then((st) => setCoreUpdate(st)).catch(() => {});
    return window.scena?.onCoreUpdateStatus?.((st) => setCoreUpdate(st));
  }, []);

  const handleCheckCoreUpdate = async () => {
    setCoreUpdateBusy(true);
    setCoreUpdateFeedback('');
    try {
      const res = await window.scena?.checkCoreUpdate?.();
      if (res?.state) setCoreUpdate(res.state);
      if (res && !res.ok && res.message) setCoreUpdateFeedback(res.message);
    } finally {
      setCoreUpdateBusy(false);
    }
  };

  const handleInstallCoreUpdate = async () => {
    setCoreUpdateFeedback('');
    const res = await window.scena?.installCoreUpdate?.();
    if (res && !res.ok && res.message) {
      setCoreUpdateFeedback(res.message);
    }
  };

  useEffect(() => {
    if (data?.settings) {
      setOverrideDraft(data.settings.streaming_community_override || '');
      setWpLinkBase(data.settings.watch_party_link_base_url || '');
      setCatalogUrl(data.settings.store_catalog_url || '');
      const cb = data.settings.watch_party_custom_broker;
      if (cb) {
        setBrokerHost(cb.host || '');
        setBrokerPort(String(cb.port || 8883));
        setBrokerUser(cb.username || '');
      }
    }
  }, [data?.settings, setOverrideDraft]);

  const handleSaveLinks = (e: FormEvent) => {
    e.preventDefault();
    setLinksNotice('');
    const cleanWp = wpLinkBase.trim();
    const cleanCat = catalogUrl.trim();
    if (cleanWp && !cleanWp.startsWith('https://')) {
      setLinksNotice('Il link base WatchParty deve iniziare con https:// (oppure resta vuoto per scena://).');
      return;
    }
    if (cleanCat && !cleanCat.startsWith('https://')) {
      setLinksNotice('L\'URL del catalogo Store deve iniziare con https://.');
      return;
    }
    updateSettings.mutate(
      {
        watch_party_link_base_url: cleanWp,
        store_catalog_url: cleanCat,
      },
      {
        onSuccess: () => setLinksNotice('Impostazioni link e catalogo salvate.'),
        onError: (err) => setLinksNotice(err instanceof Error ? err.message : 'Errore nel salvataggio.'),
      },
    );
  };

  const handleSaveBroker = (e: FormEvent) => {
    e.preventDefault();
    setBrokerNotice('');
    updateSettings.mutate(
      {
        watch_party_custom_broker: {
          host: brokerHost.trim(),
          port: Number(brokerPort) || 8883,
          username: brokerUser.trim(),
          ...(brokerPass ? { password: brokerPass } : {}),
        },
      },
      {
        onSuccess: () => {
          setBrokerPass('');
          setBrokerNotice(brokerHost.trim() ? 'Broker TLS salvato.' : 'Broker personale rimosso.');
        },
      }
    );
  };

  const handleSelectTheme = (nextTheme: ScenaTheme) => {
    setTheme(nextTheme);
    updateSettings.mutate({ theme: nextTheme });
  };

  const handleSaveOverride = (e: FormEvent) => {
    e.preventDefault();
    updateSettings.mutate(
      { streaming_community_override: overrideDraft.trim() },
      {
        onSuccess: (res) => {
          setStatusMessage(
            res.settings.streaming_community_override
              ? `Override manuale attivo: ${res.settings.streaming_community_domain}`
              : `Override rimosso. Dominio attivo: ${res.settings.streaming_community_domain}`
          );
        },
      }
    );
  };

  const handleRefreshTelegram = () => {
    setStatusMessage('');
    refreshDomainFromTelegram.mutate(undefined, {
      onSuccess: (res) => {
        setStatusMessage(`Dominio aggiornato da Telegram: ${res.domain}`);
      },
      onError: (err) => {
        setStatusMessage(err instanceof Error ? err.message : 'Impossibile aggiornare il dominio da Telegram.');
      },
    });
  };

  const sources = data?.sources || {};

  return (
    <div className={styles.page}>
      <h1>Impostazioni</h1>

      <section className={`ft-card ${styles.section}`}>
        <h2>Tema interfaccia</h2>
        <p className={styles.helper}>
          Scegli una delle tre palette ufficiali SCENA ispirate a FreeTube. Il cambio è istantaneo e sincronizzato con la barra superiore.
        </p>
        <div className={styles.themeOptions} role="radiogroup" aria-label="Tema applicazione">
          {THEMES.map((item) => (
            <button
              key={item.value}
              type="button"
              role="radio"
              aria-checked={theme === item.value}
              className={`${styles.themeCard} ${theme === item.value ? styles.themeCardActive : ''}`}
              onClick={() => handleSelectTheme(item.value)}
            >
              <strong>{item.label}</strong>
              <span className={styles.themeCardSub}>{item.desc}</span>
            </button>
          ))}
        </div>
      </section>

      <section className={`ft-card ${styles.section}`}>
        <div className={styles.row} style={{ justifyContent: 'space-between' }}>
          <div>
            <h2>Cronologia e cache visualizzazioni</h2>
            <p className={styles.helper}>
              Attiva o disattiva il registro cronologia per ogni singola app, oppure cancella i dati salvati · Cache totale:{' '}
              <strong>{formatCacheBytes((historyData?.sizes_bytes?.total || 0) + ytHistoryBytes)}</strong>
            </p>
          </div>
          <button
            type="button"
            className="sc-btn-secondary"
            disabled={clearHistory.isPending}
            onClick={() => void handleClearAllHistory()}
          >
            <Trash2 size={14} />
            Cancella tutta la cronologia
          </button>
        </div>

        <ul className={styles.sourcesList}>
          {HISTORY_APPS.map((app) => {
            const enabled = historyEnabledMap[app.id] !== false;
            const backendCount = historyData?.counts?.[app.id] || 0;
            const count = app.id === 'youtube' ? Math.max(ytHistoryCount, backendCount) : backendCount;
            const cacheBytes =
              app.id === 'youtube'
                ? ytHistoryBytes + (historyData?.sizes_bytes?.youtube || 0)
                : historyData?.sizes_bytes?.[app.id] || 0;
            return (
              <li key={app.id} className={styles.sourceRow}>
                <div className={styles.sourceInfo}>
                  <span className={styles.sourceName}>{app.label}</span>
                  <span className={styles.sourceEngine}>
                    {app.desc} ·{' '}
                    {enabled
                      ? `${count} elementi · Cache: ${formatCacheBytes(cacheBytes)}`
                      : `Registrazione disattivata · Cache: ${formatCacheBytes(cacheBytes)}`}
                  </span>
                </div>
                <div className={styles.historyRowControls}>
                  <span className={styles.domainBadge} style={{ fontSize: 11.5, padding: '3px 8px' }}>
                    {formatCacheBytes(cacheBytes)}
                  </span>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    style={{ height: 30, padding: '0 10px', fontSize: 12 }}
                    disabled={(count === 0 && cacheBytes === 0) || clearHistory.isPending}
                    onClick={() => void handleClearAppHistory(app.id, app.label)}
                    title={`Svuota cronologia di ${app.label}`}
                  >
                    <Trash2 size={12} />
                    Svuota
                  </button>
                  <label
                    className={styles.switchWrap}
                    title={enabled ? `Disattiva cronologia ${app.label}` : `Attiva cronologia ${app.label}`}
                  >
                    <input
                      type="checkbox"
                      role="switch"
                      className={styles.switchInput}
                      checked={enabled}
                      aria-label={`Cronologia ${app.label}`}
                      onChange={(e) => void handleToggleAppHistory(app.id, e.target.checked)}
                    />
                    <span className={styles.switchSlider} />
                  </label>
                </div>
              </li>
            );
          })}
        </ul>
        {historyNotice ? <p className={styles.notice}>{historyNotice}</p> : null}
      </section>

      <section className={`ft-card ${styles.section}`}>
        <h2>Dominio StreamingCommunity</h2>
        <p className={styles.helper}>
          SCENA rileva automaticamente il dominio più recente dal canale Telegram pubblico, oppure permette un override manuale.
        </p>

        <div className={styles.row}>
          <span className={styles.domainBadge}>
            Dominio attivo: {data?.settings.streaming_community_domain || '—'}
          </span>
          <button
            type="button"
            className="sc-btn-primary"
            onClick={handleRefreshTelegram}
            disabled={refreshDomainFromTelegram.isPending}
          >
            <RefreshCw size={15} />
            {refreshDomainFromTelegram.isPending ? 'Verifica Telegram…' : 'Aggiorna da Telegram'}
          </button>
        </div>

        <form className={styles.row} onSubmit={handleSaveOverride}>
          <input
            type="text"
            className={styles.input}
            value={overrideDraft}
            onChange={(e) => setOverrideDraft(e.target.value)}
            placeholder="Override manuale (es. streamingcommunityz.racing) — lascia vuoto per auto"
            aria-label="Override manuale dominio StreamingCommunity"
          />
          <button type="submit" className="sc-btn-secondary" disabled={updateSettings.isPending}>
            <Save size={15} />
            Salva override
          </button>
        </form>

        {statusMessage ? <p className={styles.notice}>{statusMessage}</p> : null}
      </section>

      <section className={`ft-card ${styles.section}`}>
        <h2>Broker WatchParty personale (TLS)</h2>
        <p className={styles.helper}>
          Configura un tuo Mosquitto TLS (es. porta 8883). L&apos;invito includerà solo host e porta; la password non viene mai riletta.
        </p>
        <form className={styles.row} onSubmit={handleSaveBroker} style={{ flexWrap: 'wrap' }}>
          <input
            type="text"
            className={styles.input}
            value={brokerHost}
            onChange={(e) => setBrokerHost(e.target.value)}
            placeholder="Host (es. mqtt.tuodominio.it)"
          />
          <input
            type="number"
            className={styles.input}
            style={{ maxWidth: 110 }}
            value={brokerPort}
            onChange={(e) => setBrokerPort(e.target.value)}
            placeholder="8883"
          />
          <input
            type="text"
            className={styles.input}
            value={brokerUser}
            onChange={(e) => setBrokerUser(e.target.value)}
            placeholder="Utente (opzionale)"
          />
          <input
            type="password"
            className={styles.input}
            value={brokerPass}
            onChange={(e) => setBrokerPass(e.target.value)}
            placeholder={
              data?.settings.watch_party_custom_broker?.has_password
                ? '•••••••• (salvata, scrivi per cambiare)'
                : 'Password (opzionale)'
            }
          />
          <button type="submit" className="sc-btn-secondary" disabled={updateSettings.isPending}>
            <Save size={15} />
            Salva broker
          </button>
          {data?.settings.watch_party_custom_broker?.has_password ? (
            <button
              type="button"
              className="sc-btn-secondary"
              disabled={updateSettings.isPending}
              onClick={() =>
                updateSettings.mutate(
                  {
                    watch_party_custom_broker: {
                      host: brokerHost.trim(),
                      port: Number(brokerPort) || 8883,
                      username: brokerUser.trim(),
                      clear_password: true,
                    },
                  },
                  { onSuccess: () => setBrokerNotice('Password broker rimossa.') }
                )
              }
            >
              Rimuovi password
            </button>
          ) : null}
        </form>
        {brokerNotice ? <p className={styles.notice}>{brokerNotice}</p> : null}
      </section>

      <section className={`ft-card ${styles.section}`}>
        <h2>Link invito WatchParty &amp; Catalogo Store</h2>
        <p className={styles.helper}>
          URL HTTPS della pagina redirect WatchParty (il codice stanza viaggia solo nel frammento <code>#...</code> e non viene mai inviato al server) e URL del catalogo remoto firmato.
        </p>
        <form className={styles.row} onSubmit={handleSaveLinks} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 10 }}>
          <input
            type="url"
            className={styles.input}
            value={wpLinkBase}
            onChange={(e) => setWpLinkBase(e.target.value)}
            placeholder="https://gblandino04-code.github.io/SCENA/join.html"
            aria-label="URL pagina invito WatchParty"
          />
          <input
            type="url"
            className={styles.input}
            value={catalogUrl}
            onChange={(e) => setCatalogUrl(e.target.value)}
            placeholder="Catalogo Store personalizzato (lascia vuoto per il catalogo ufficiale GitHub Releases)"
            aria-label="URL catalogo Store"
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <button type="submit" className="sc-btn-secondary" disabled={updateSettings.isPending}>
              <Save size={15} />
              Salva link e catalogo
            </button>
          </div>
        </form>
        {linksNotice ? <p className={styles.notice}>{linksNotice}</p> : null}
      </section>

      <section className={`ft-card ${styles.section}`}>
        <h2>Notifiche nuovi episodi all&apos;avvio del PC</h2>
        <p className={styles.helper}>
          Avvia SCENA in background all&apos;accensione di Windows per controllare i nuovi episodi dei tuoi Bookmark e mostrare una notifica in basso a destra (si chiude automaticamente se non cliccata).
        </p>
        <div className={styles.row} style={{ flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: startupNotifySupported ? 'pointer' : 'not-allowed' }}>
            <input
              type="checkbox"
              checked={startupNotify}
              disabled={!startupNotifySupported}
              onChange={async (e) => {
                const next = e.target.checked;
                setStartupNotify(next);
                setStartupNotifyMsg('');
                const res = await window.scena?.setStartupNotify?.(next);
                if (res?.ok) {
                  setStartupNotifyMsg(
                    next
                      ? 'Attivato: riceverai le notifiche dei nuovi episodi in basso a destra all’avvio del PC.'
                      : 'Disattivato: SCENA non si avvierà automaticamente con Windows.'
                  );
                } else {
                  setStartupNotify(!next);
                  setStartupNotifyMsg(res?.message || 'Impossibile aggiornare l’avvio automatico.');
                }
              }}
            />
            <span>Controlla nuovi episodi all&apos;avvio di Windows e notifica in basso a destra</span>
          </label>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={async () => {
              setStartupNotifyMsg('');
              const res = await window.scena?.testEpisodeNotification?.();
              if (res?.message) setStartupNotifyMsg(res.message);
            }}
          >
            <Bell size={15} />
            Testa notifica
          </button>
        </div>
        {startupNotifyMsg ? <p className={styles.notice}>{startupNotifyMsg}</p> : null}
      </section>

      <section className={`ft-card ${styles.section}`}>
        <h2>Aggiornamenti Core SCENA</h2>
        <p className={styles.helper}>
          Controlla gli aggiornamenti dell&apos;applicazione principale da GitHub Releases. Un aggiornamento non interrompe mai una sessione Watch Party attiva.
        </p>
        <div className={styles.row} style={{ flexWrap: 'wrap' }}>
          <span className={styles.domainBadge}>
            Versione Core: v{coreUpdate?.currentVersion || '0.1.0'}
          </span>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={handleCheckCoreUpdate}
            disabled={coreUpdateBusy || coreUpdate?.status === 'checking' || coreUpdate?.status === 'downloading'}
          >
            <RefreshCw size={15} />
            {coreUpdateBusy || coreUpdate?.status === 'checking'
              ? 'Controllo…'
              : coreUpdate?.status === 'downloading'
                ? `Download ${coreUpdate.progress}%…`
                : 'Controlla aggiornamenti SCENA'}
          </button>
          {coreUpdate?.status === 'downloaded' ? (
            <button
              type="button"
              className="sc-btn-primary"
              disabled={isInActiveWatchParty}
              title={isInActiveWatchParty ? 'Esci dalla stanza Watch Party per riavviare' : undefined}
              onClick={handleInstallCoreUpdate}
            >
              <Download size={15} />
              Riavvia e aggiorna {coreUpdate.availableVersion ? `a v${coreUpdate.availableVersion}` : ''}
            </button>
          ) : null}
        </div>
        {coreUpdate?.message ? <p className={styles.notice}>{coreUpdate.message}</p> : null}
        {coreUpdateFeedback ? <p className={styles.notice}>{coreUpdateFeedback}</p> : null}
      </section>

      <section className={`ft-card ${styles.section}`}>
        <h2>Stato connessione sorgenti</h2>
        <ul className={styles.sourcesList}>
          {Object.entries(SOURCE_LABELS).map(([key, label]) => {
            const info = sources[key];
            const ok = info ? info.ok : true;
            return (
              <li key={key} className={styles.sourceRow}>
                <div className={styles.sourceInfo}>
                  <span className={styles.sourceName}>{label}</span>
                  <span className={styles.sourceEngine}>
                    {info?.error || info?.engine || 'Motore locale pronto'}
                  </span>
                </div>
                <span className={ok ? styles.pillOk : styles.pillErr}>{ok ? 'Pronto' : 'Errore'}</span>
              </li>
            );
          })}
        </ul>
      </section>
    </div>
  );
}
```

## FILE: src/modules/settings/README.md
```markdown
# Module: `settings`

- **Owns:** Selezione tema (`Scuro / Nero / Chiaro`), gestione dominio StreamingCommunity (auto-Telegram + override manuale) e stato connessione delle 5 sorgenti (§5.7).
- **Routes:** `/settings`
- **Data deps:** `/api/v1/settings`, `/api/v1/sc/domain`
```

## FILE: src/modules/settings/stores/settings.store.ts
```typescript
import { create } from 'zustand';

export interface ISettingsUiState {
  overrideDraft: string;
  statusMessage: string;
  setOverrideDraft: (value: string) => void;
  setStatusMessage: (value: string) => void;
  reset: () => void;
}

export const useSettingsUiStore = create<ISettingsUiState>()((set) => ({
  overrideDraft: '',
  statusMessage: '',
  setOverrideDraft: (overrideDraft) => set({ overrideDraft }),
  setStatusMessage: (statusMessage) => set({ statusMessage }),
  reset: () => set({ overrideDraft: '', statusMessage: '' }),
}));
```

## FILE: src/modules/sport/hooks/sportKeys.ts
```typescript
export const sportKeys = {
  all: ['sport'] as const,
  matches: (sportType: number, italyOnly: boolean, query: string, liveOnly: boolean) =>
    [...sportKeys.all, 'matches', sportType, italyOnly, query, liveOnly] as const,
} as const;
```

## FILE: src/modules/sport/hooks/useSport.ts
```typescript
import { useQuery } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { sportKeys } from './sportKeys';

export function useSportMatches(sportType: number, italyOnly: boolean, query: string, liveOnly: boolean) {
  const q = query.trim();
  return useQuery({
    queryKey: sportKeys.matches(sportType, italyOnly, q, liveOnly),
    queryFn: () =>
      scenaClient.getSportMatches({
        sportType: sportType > 0 ? sportType : undefined,
        italyOnly,
        query: q || undefined,
        liveOnly,
      }),
    staleTime: 25_000,
    refetchInterval: 45_000,
  });
}
```

## FILE: src/modules/sport/index.ts
```typescript
export { SportPage } from './pages/sport-matches';
export { sportKeys } from './hooks/sportKeys';
export { useSportMatches } from './hooks/useSport';
export { useSportUiStore } from './stores/sport.store';
export type { ISportUiState } from './stores/sport.store';
```

## FILE: src/modules/sport/pages/sport-matches/index.ts
```typescript
export { SportPage } from './sport-matches';
```

## FILE: src/modules/sport/pages/sport-matches/README.md
```markdown
# Page: `sport-matches`

- **Route:** `/sport`
- **Deps:** `useSportMatches`, `useSportUiStore`, `SportMatchCard`, `buildPlayerUrl`
```

## FILE: src/modules/sport/pages/sport-matches/sport-matches.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  width: 100%;
}

.headerRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.filtersRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.scopeSwitch {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  padding: 2px;
  gap: 2px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
}

.scopeBtn {
  height: 28px;
  padding: 0 10px;
  border-radius: 4px;
  border: none;
  background: transparent;
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.scopeBtn:hover {
  color: var(--primary-text-color);
  background-color: var(--side-nav-hover-color);
}

.scopeBtnActive {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.scopeBtnActive:hover {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.italyFlag {
  display: inline-flex;
  width: 15px;
  height: 10px;
  border-radius: 2px;
  overflow: hidden;
  flex-shrink: 0;
}

.italyFlag > span:nth-child(1) { flex: 1; background: #009246; }
.italyFlag > span:nth-child(2) { flex: 1; background: #ffffff; }
.italyFlag > span:nth-child(3) { flex: 1; background: #ce2b37; }

.italyCount {
  font-size: 11px;
  opacity: 0.85;
  font-variant-numeric: tabular-nums;
}

.detailsBackdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.65);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 80;
  padding: 16px;
}

.detailsModal {
  width: 100%;
  max-width: 600px;
  max-height: 80vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.detailsHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.detailsList {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.statRow {
  display: grid;
  grid-template-columns: 56px 1fr 56px;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  font-size: 12px;
}

.statLabel {
  text-align: center;
  color: var(--secondary-text-color);
}

.eventRow {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 8px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  font-size: 12px;
}

.chip {
  height: 32px;
  padding: 0 12px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 13px;
  font-weight: 500;
}

.chip:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.chipActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.chipActive:hover {
  color: var(--primary-color-text);
}

.select {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
  max-width: 220px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(310px, 1fr));
  gap: 14px;
  justify-content: center;
}

.upcomingSection,
.matchesSection {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sectionHeader {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.sectionTitleWrap {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.sectionAccentBar {
  width: 4px;
  height: 20px;
  border-radius: 2px;
  background-color: var(--primary-color);
  flex-shrink: 0;
}

.sectionTitle {
  margin: 0;
  font-size: 19px;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: var(--primary-text-color);
}

.sectionCount {
  font-size: 12px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.upcomingList {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.upcomingRow {
  display: grid;
  grid-template-columns: 74px minmax(140px, 210px) 1fr auto;
  align-items: center;
  gap: 12px;
  padding: 9px 14px;
  border-radius: 7px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  cursor: pointer;
  transition: border-color 140ms ease, background-color 140ms ease;
}

.upcomingRow:hover {
  border-color: var(--accent-fg);
  background-color: var(--side-nav-hover-color);
}

.upTimeCol {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.upTime {
  font-size: 14px;
  font-weight: 700;
  color: var(--primary-text-color);
  font-variant-numeric: tabular-nums;
}

.upDay {
  font-size: 11px;
  color: var(--tertiary-text-color);
}

.upLeagueCol {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.upLeagueLogo {
  width: 16px;
  height: 16px;
  object-fit: contain;
  flex-shrink: 0;
}

.upLeagueText {
  font-size: 12px;
  color: var(--secondary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.upMatchCol {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.upTeamHome {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  min-width: 0;
}

.upTeamAway {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 8px;
  min-width: 0;
}

.upTeamName {
  font-size: 13px;
  font-weight: 600;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.upVsPill {
  padding: 2px 7px;
  border-radius: 5px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  color: var(--tertiary-text-color);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.04em;
  flex-shrink: 0;
}

.upSingleEvent {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-width: 0;
}

.upActions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.upRemindBtn {
  height: 30px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.upRemindBtn:hover {
  border-color: var(--accent-fg);
}

.upRemindBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.upIconBtn {
  width: 30px;
  height: 30px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.upIconBtn:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.upPlayBtn {
  width: 30px;
  height: 30px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.upFooterRow {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding-top: 2px;
}

@media (max-width: 960px) {
  .upcomingRow {
    grid-template-columns: 64px 1fr auto;
    gap: 8px;
  }

  .upLeagueCol {
    display: none;
  }
}
```

## FILE: src/modules/sport/pages/sport-matches/sport-matches.tsx
```tsx
import { useMemo, useState } from 'react';
import {
  ArrowRight,
  BarChart2,
  Bell,
  BellRing,
  ChevronDown,
  ChevronUp,
  Globe,
  Play,
  RefreshCw,
  X,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { SportFlagImg, SportMatchCard, SportTeamCrest } from '@/shared/components/SportMatchCard';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { ISportMatch, ISportMatchDetails } from '@/shared/types/scena.types';
import { useSportMatches } from '../../hooks/useSport';
import { useSportUiStore } from '../../stores/sport.store';
import styles from './sport-matches.module.css';

type MatchStatusFilter = 'all' | 'live' | 'upcoming' | 'finished';
type MatchSortBy = 'default' | 'time' | 'league';

const IT_WEEKDAYS = ['Dom', 'Lun', 'Mar', 'Mer', 'Gio', 'Ven', 'Sab'];
const IT_MONTHS = ['gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic'];

function formatUpcomingDay(matchDateMs: number): string {
  if (!matchDateMs) return 'Oggi';
  const dt = new Date(matchDateMs);
  if (Number.isNaN(dt.getTime())) return 'Oggi';
  const now = new Date();
  const startNow = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startDt = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate()).getTime();
  const diffDays = Math.round((startDt - startNow) / 86_400_000);
  if (diffDays === 0) return 'Oggi';
  if (diffDays === 1) return 'Domani';
  return `${IT_WEEKDAYS[dt.getDay()]} ${dt.getDate()} ${IT_MONTHS[dt.getMonth()]}`;
}

export function SportPage() {
  const navigate = useNavigate();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const selectedSportType = useSportUiStore((s) => s.selectedSportType);
  const italyOnly = useSportUiStore((s) => s.italyOnly);
  const setSelectedSportType = useSportUiStore((s) => s.setSelectedSportType);
  const setItalyOnly = useSportUiStore((s) => s.setItalyOnly);

  const [statusFilter, setStatusFilter] = useState<MatchStatusFilter>('all');
  const [selectedLeague, setSelectedLeague] = useState('');
  const [sortBy, setSortBy] = useState<MatchSortBy>('default');
  const [upcomingLimit, setUpcomingLimit] = useState(12);
  const [detailsMatch, setDetailsMatch] = useState<ISportMatch | null>(null);
  const [detailsData, setDetailsData] = useState<ISportMatchDetails | null>(null);
  const [detailsLoading, setDetailsLoading] = useState(false);

  const openDetails = (m: ISportMatch) => {
    setDetailsMatch(m);
    setDetailsData(null);
    setDetailsLoading(true);
    scenaClient
      .getSportMatchDetails(m.match_id, m.sport_type)
      .then((res) => setDetailsData(res))
      .catch(() => setDetailsData(null))
      .finally(() => setDetailsLoading(false));
  };

  const { data, isLoading, error, refetch, isFetching } = useSportMatches(
    selectedSportType,
    italyOnly,
    committedSearch,
    statusFilter === 'live'
  );
  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const savedIds = new Set((bookmarksData?.items || []).map((b) => b.id));

  const rawMatches = data?.matches ?? [];
  const sports = data?.sports ?? [];

  const leagues = useMemo(() => {
    const set = new Set<string>();
    for (const m of rawMatches) {
      if (m.league_name) set.add(m.league_name);
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b, 'it'));
  }, [rawMatches]);

  const matches = useMemo(() => {
    let list = [...rawMatches];
    if (statusFilter === 'live') {
      list = list.filter((m) => m.is_live);
    } else if (statusFilter === 'upcoming') {
      list = list.filter((m) => !m.is_live && !m.is_finished);
    } else if (statusFilter === 'finished') {
      list = list.filter((m) => m.is_finished);
    }
    if (selectedLeague) {
      list = list.filter((m) => m.league_name === selectedLeague);
    }
    if (sortBy === 'time') {
      list.sort((a, b) => (a.match_date_ms || 0) - (b.match_date_ms || 0));
    } else if (sortBy === 'league') {
      list.sort((a, b) => a.league_name.localeCompare(b.league_name, 'it'));
    }
    return list;
  }, [rawMatches, statusFilter, selectedLeague, sortBy]);

  const upcomingEvents = useMemo(() => {
    let list = rawMatches.filter((m) => !m.is_live && !m.is_finished);
    if (selectedLeague) {
      list = list.filter((m) => m.league_name === selectedLeague);
    }
    list.sort((a, b) => (a.match_date_ms || 0) - (b.match_date_ms || 0) || a.match_id - b.match_id);
    return list;
  }, [rawMatches, selectedLeague]);

  const liveCount = useMemo(() => matches.filter((m) => m.is_live).length, [matches]);
  const showUpcomingSection = !committedSearch && statusFilter === 'all' && upcomingEvents.length > 0;
  const visibleUpcoming = upcomingEvents.slice(0, upcomingLimit);

  const handleWatch = (m: ISportMatch) => {
    navigate(
      buildPlayerUrl({
        source: 'sport',
        mediaId: String(m.match_id),
        sportType: m.sport_type,
        title: m.event_title,
        subtitle: `${m.sport_name}${m.league_name ? ` · ${m.league_name}` : ''}`,
      })
    );
  };

  const handleToggleBookmark = (m: ISportMatch) => {
    const id = `sport:${m.match_id}`;
    if (savedIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'sport',
        media_id: String(m.match_id),
        title: m.event_title,
        aspect: '16:9',
        category: 'saved',
        extra: { sportType: m.sport_type },
      });
    }
  };

  return (
    <div className={styles.page}>
      <div className={styles.headerRow}>
        <h1>{committedSearch ? `Sport · «${committedSearch}»` : 'Sport'}</h1>

        <div className={styles.controls}>
          {(['all', 'live', 'upcoming', 'finished'] as const).map((st) => (
            <button
              key={st}
              type="button"
              className={`${styles.chip} ${statusFilter === st ? styles.chipActive : ''}`}
              onClick={() => setStatusFilter(st)}
            >
              {st === 'all'
                ? 'Tutti'
                : st === 'live'
                  ? 'Solo LIVE'
                  : st === 'upcoming'
                    ? 'In programma'
                    : 'Conclusi'}
            </button>
          ))}

          {leagues.length > 0 ? (
            <select
              className={styles.select}
              aria-label="Filtra per competizione"
              value={selectedLeague}
              onChange={(e) => setSelectedLeague(e.target.value)}
            >
              <option value="">Tutte le leghe ({leagues.length})</option>
              {leagues.map((lg) => (
                <option key={lg} value={lg}>
                  {lg}
                </option>
              ))}
            </select>
          ) : null}

          <select
            className={styles.select}
            aria-label="Ordina eventi"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as MatchSortBy)}
          >
            <option value="default">Ordina: Live prima</option>
            <option value="time">Ordina: Orario</option>
            <option value="league">Ordina: Competizione</option>
          </select>

          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => refetch()}
            disabled={isFetching}
          >
            <RefreshCw size={14} />
            Aggiorna
          </button>
        </div>
      </div>

      <div className={styles.filtersRow} role="tablist" aria-label="Sport">
        <button
          type="button"
          role="tab"
          aria-selected={selectedSportType === 0}
          className={`${styles.chip} ${selectedSportType === 0 ? styles.chipActive : ''}`}
          onClick={() => {
            setSelectedSportType(0);
            setSelectedLeague('');
          }}
        >
          Tutti gli sport
        </button>
        {sports.map((sp) => (
          <button
            key={sp.sport_type}
            type="button"
            role="tab"
            aria-selected={selectedSportType === sp.sport_type}
            className={`${styles.chip} ${selectedSportType === sp.sport_type ? styles.chipActive : ''}`}
            onClick={() => {
              setSelectedSportType(sp.sport_type);
              setSelectedLeague('');
            }}
          >
            {sp.name}
          </button>
        ))}

        {/* Switcher stile VAZN in alto a destra: ITALIA (preimpostato) | Tutti (internazionali), combinabile con ogni sport */}
        <div className={styles.scopeSwitch} role="group" aria-label="Filtro geografico Sport">
          <button
            type="button"
            aria-pressed={italyOnly}
            className={`${styles.scopeBtn} ${italyOnly ? styles.scopeBtnActive : ''}`}
            onClick={() => {
              setItalyOnly(true);
              setSelectedLeague('');
            }}
            title="Solo squadre, competizioni (Serie A, B, C, D, Coppa Italia...) e atleti italiani"
          >
            <span className={styles.italyFlag} aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <span>ITALIA</span>
            {typeof data?.italian_count === 'number' ? (
              <span className={styles.italyCount}>({data.italian_count})</span>
            ) : null}
          </button>
          <button
            type="button"
            aria-pressed={!italyOnly}
            className={`${styles.scopeBtn} ${!italyOnly ? styles.scopeBtnActive : ''}`}
            onClick={() => {
              setItalyOnly(false);
              setSelectedLeague('');
            }}
            title="Tutte le partite e competizioni internazionali"
          >
            <Globe size={13} />
            <span>Tutti</span>
            {typeof data?.all_count === 'number' ? (
              <span className={styles.italyCount}>({data.all_count})</span>
            ) : null}
          </button>
        </div>
      </div>

      {error ? (
        <ErrorCard
          variant="offline"
          title="Servizio Sport non raggiungibile"
          detail={error instanceof Error ? error.message : 'Impossibile recuperare le partite.'}
          primaryLabel="Riprova"
          onPrimary={() => refetch()}
        />
      ) : isLoading ? (
        <SkeletonGrid variant="match" count={9} />
      ) : matches.length === 0 ? (
        <ErrorCard
          variant="empty"
          title={
            committedSearch
              ? `Nessun risultato per «${committedSearch}»`
              : italyOnly
                ? 'Nessun evento ITALIA attivo con i filtri correnti'
                : 'Nessun evento sportivo trovato'
          }
          detail={
            italyOnly
              ? 'Al momento non ci sono squadre o atleti italiani con questi filtri. Passa a «Tutti» per vedere le partite internazionali.'
              : 'Modifica i filtri attivi o aggiorna la lista degli eventi.'
          }
          primaryLabel={italyOnly ? 'Mostra tutte le partite (Tutti)' : 'Resetta filtri'}
          onPrimary={() => {
            clearSearch();
            setStatusFilter('all');
            setSelectedLeague('');
            if (italyOnly) {
              setItalyOnly(false);
            }
          }}
        />
      ) : (
        <>
          {/* Sezione "Eventi in arrivo" stile VAZN (estesa per mostrare più partite con loghi e bandiere) */}
          {showUpcomingSection ? (
            <section className={styles.upcomingSection} aria-label="Eventi in arrivo">
              <div className={styles.sectionHeader}>
                <div className={styles.sectionTitleWrap}>
                  <span className={styles.sectionAccentBar} aria-hidden="true" />
                  <h2 className={styles.sectionTitle}>Eventi in arrivo</h2>
                  <span className={styles.sectionCount}>
                    {visibleUpcoming.length} di {upcomingEvents.length}
                  </span>
                </div>
                <button
                  type="button"
                  className="sc-btn-link"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  onClick={() => setStatusFilter('upcoming')}
                >
                  <span>Vedi tutti in programma</span>
                  <ArrowRight size={14} />
                </button>
              </div>

              <div className={styles.upcomingList}>
                {visibleUpcoming.map((m) => {
                  const isSaved = savedIds.has(`sport:${m.match_id}`);
                  const hasTeams = Boolean(m.home_name && m.away_name);
                  const showLeagueImg = Boolean(m.league_logo && m.league_logo !== m.country_flag);
                  return (
                    <div
                      key={`up-${m.match_id}`}
                      className={styles.upcomingRow}
                      onClick={() => openDetails(m)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          openDetails(m);
                        }
                      }}
                    >
                      <div className={styles.upTimeCol}>
                        <span className={styles.upTime}>{m.time_str || '--:--'}</span>
                        <span className={styles.upDay}>{formatUpcomingDay(m.match_date_ms)}</span>
                      </div>

                      <div className={styles.upLeagueCol}>
                        <SportFlagImg flagUrl={m.country_flag} alt={m.country_name} />
                        {showLeagueImg ? (
                          <img
                            className={styles.upLeagueLogo}
                            src={m.league_logo}
                            alt=""
                            loading="lazy"
                            decoding="async"
                            onError={(e) => {
                              (e.currentTarget as HTMLImageElement).style.display = 'none';
                            }}
                          />
                        ) : null}
                        <span
                          className={styles.upLeagueText}
                          title={[m.country_name, m.league_name || m.sport_name].filter(Boolean).join(' · ')}
                        >
                          {m.league_name || m.sport_name}
                        </span>
                      </div>

                      <div className={styles.upMatchCol}>
                        {hasTeams ? (
                          <>
                            <div className={styles.upTeamHome}>
                              <SportFlagImg flagUrl={m.home_flag} alt="" compact />
                              <span className={styles.upTeamName} title={m.home_name}>
                                {m.home_name}
                              </span>
                              <SportTeamCrest logoUrl={m.home_logo} name={m.home_name} size={28} />
                            </div>
                            <span className={styles.upVsPill}>VS</span>
                            <div className={styles.upTeamAway}>
                              <SportTeamCrest logoUrl={m.away_logo} name={m.away_name} size={28} />
                              <span className={styles.upTeamName} title={m.away_name}>
                                {m.away_name}
                              </span>
                              <SportFlagImg flagUrl={m.away_flag} alt="" compact />
                            </div>
                          </>
                        ) : (
                          <div className={styles.upSingleEvent}>
                            <SportTeamCrest
                              logoUrl={m.home_logo || m.country_flag}
                              name={m.event_title}
                              size={26}
                            />
                            <span className={styles.upTeamName}>{m.event_title}</span>
                          </div>
                        )}
                      </div>

                      <div className={styles.upActions} onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          className={`${styles.upRemindBtn} ${isSaved ? styles.upRemindBtnActive : ''}`}
                          onClick={() => handleToggleBookmark(m)}
                          title={isSaved ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark / Avvisa'}
                        >
                          {isSaved ? <BellRing size={13} /> : <Bell size={13} />}
                          <span>{isSaved ? 'Salvato' : 'Avvisa'}</span>
                        </button>
                        <button
                          type="button"
                          className={styles.upIconBtn}
                          onClick={() => openDetails(m)}
                          title="Dettagli e statistiche VAZN"
                          aria-label="Dettagli evento"
                        >
                          <BarChart2 size={14} />
                        </button>
                        {m.has_stream ? (
                          <button
                            type="button"
                            className={`sc-btn-primary ${styles.upPlayBtn}`}
                            onClick={() => handleWatch(m)}
                            title="Apri player stream"
                          >
                            <Play size={12} />
                          </button>
                        ) : null}
                      </div>
                    </div>
                  );
                })}
              </div>

              {upcomingEvents.length > 12 ? (
                <div className={styles.upFooterRow}>
                  {upcomingLimit < upcomingEvents.length ? (
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 32, padding: '0 14px', fontSize: 12 }}
                      onClick={() => setUpcomingLimit((n) => Math.min(upcomingEvents.length, n + 12))}
                    >
                      <ChevronDown size={14} />
                      Mostra altre partite ({upcomingEvents.length - upcomingLimit} rimanenti)
                    </button>
                  ) : null}
                  {upcomingLimit > 12 ? (
                    <button
                      type="button"
                      className="sc-btn-link"
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}
                      onClick={() => setUpcomingLimit(12)}
                    >
                      <ChevronUp size={14} />
                      Riduci
                    </button>
                  ) : null}
                </div>
              ) : null}
            </section>
          ) : null}

          <section className={styles.matchesSection}>
            <div className={styles.sectionHeader}>
              <div className={styles.sectionTitleWrap}>
                <span className={styles.sectionAccentBar} aria-hidden="true" />
                <h2 className={styles.sectionTitle}>
                  {statusFilter === 'live'
                    ? 'In diretta ora'
                    : statusFilter === 'upcoming'
                      ? 'Tutti gli eventi in programma'
                      : statusFilter === 'finished'
                        ? 'Partite concluse'
                        : 'In diretta & tutte le partite'}
                </h2>
                <span className={styles.sectionCount}>
                  {liveCount > 0 ? `${liveCount} LIVE · ` : ''}
                  {matches.length} eventi
                </span>
              </div>
            </div>

            <div className={styles.grid}>
              {matches.map((match) => (
                <SportMatchCard
                  key={match.match_id}
                  match={match}
                  isBookmarked={savedIds.has(`sport:${match.match_id}`)}
                  onWatch={() => handleWatch(match)}
                  onDetails={() => openDetails(match)}
                  onToggleBookmark={() => handleToggleBookmark(match)}
                />
              ))}
            </div>
          </section>
        </>
      )}

      {/* Modale Extra VAZN: Statistiche, Cronaca Live & Formazioni */}
      {detailsMatch ? (
        <div className={styles.detailsBackdrop} onClick={() => setDetailsMatch(null)} role="presentation">
          <div
            className={`ft-card ${styles.detailsModal}`}
            role="dialog"
            aria-modal="true"
            aria-label={detailsMatch.event_title}
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.detailsHeader}>
              <div>
                <h2>{detailsMatch.event_title}</h2>
                <p style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
                  {detailsMatch.sport_name}
                  {detailsMatch.league_name ? ` · ${detailsMatch.league_name}` : ''}
                  {detailsMatch.is_live && detailsMatch.minute_str ? ` · LIVE ${detailsMatch.minute_str}` : ''}
                </p>
              </div>
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 30, padding: '0 8px' }}
                onClick={() => setDetailsMatch(null)}
                aria-label="Chiudi dettagli"
              >
                <X size={14} />
              </button>
            </div>

            {detailsLoading ? (
              <p style={{ fontSize: 13, color: 'var(--tertiary-text-color)' }}>Caricamento statistiche VAZN…</p>
            ) : (
              <>
                {(detailsData?.stats || []).length > 0 ? (
                  <div className={styles.detailsList}>
                    <strong style={{ fontSize: 12 }}>Statistiche</strong>
                    {detailsData!.stats.map((st, idx) => (
                      <div key={idx} className={styles.statRow}>
                        <strong className="tabular-nums">{String(st.home ?? st.home_value ?? '-')}</strong>
                        <span className={styles.statLabel}>{String(st.name ?? st.label ?? st.type ?? 'Stat')}</span>
                        <strong className="tabular-nums" style={{ textAlign: 'right' }}>
                          {String(st.away ?? st.away_value ?? '-')}
                        </strong>
                      </div>
                    ))}
                  </div>
                ) : null}

                {(detailsData?.events || []).length > 0 ? (
                  <div className={styles.detailsList}>
                    <strong style={{ fontSize: 12 }}>Eventi live</strong>
                    {detailsData!.events.map((ev, idx) => (
                      <div key={idx} className={styles.eventRow}>
                        <span className="tabular-nums" style={{ color: 'var(--accent-fg)', minWidth: 34 }}>
                          {String(ev.minute ?? ev.time ?? '')}
                        </span>
                        <strong>{String(ev.player ?? ev.text ?? ev.type ?? 'Evento')}</strong>
                        <span style={{ marginLeft: 'auto', color: 'var(--tertiary-text-color)' }}>
                          {String(ev.type ?? ev.kind ?? '')}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : null}

                {(detailsData?.stats || []).length === 0 && (detailsData?.events || []).length === 0 ? (
                  <p style={{ fontSize: 13, color: 'var(--tertiary-text-color)' }}>
                    Statistiche live e cronaca non ancora pubblicate dal provider per questo evento.
                  </p>
                ) : null}
              </>
            )}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button
                type="button"
                className="sc-btn-primary"
                disabled={!detailsMatch.has_stream && !detailsMatch.is_live}
                onClick={() => {
                  const m = detailsMatch;
                  setDetailsMatch(null);
                  handleWatch(m);
                }}
              >
                <Play size={14} />
                Guarda Diretta
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
```

## FILE: src/modules/sport/README.md
```markdown
# Module: `sport`

- **Owns:** Eventi sportivi live e in programma via adapter VAZN (`vendor/vazn`) renderizzati in card piatte stile FreeTube (§5.3).
- **Routes:** `/sport`
- **Data deps:** `/api/v1/sport/matches`
```

## FILE: src/modules/sport/stores/sport.store.ts
```typescript
import { create } from 'zustand';

export interface ISportUiState {
  selectedSportType: number;
  italyOnly: boolean;
  liveOnly: boolean;
  setSelectedSportType: (sportType: number) => void;
  setItalyOnly: (italyOnly: boolean) => void;
  toggleLiveOnly: () => void;
  reset: () => void;
}

export const useSportUiStore = create<ISportUiState>()((set) => ({
  selectedSportType: 0,
  italyOnly: true,
  liveOnly: false,
  setSelectedSportType: (selectedSportType) => set({ selectedSportType }),
  setItalyOnly: (italyOnly) => set({ italyOnly }),
  toggleLiveOnly: () => set((s) => ({ liveOnly: !s.liveOnly })),
  reset: () => set({ selectedSportType: 0, italyOnly: true, liveOnly: false }),
}));
```

## FILE: src/modules/store/hooks/useStore.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IStoreOverview } from '@/shared/types/scena.types';

export const storeKeys = {
  all: ['store'] as const,
  overview: () => [...storeKeys.all, 'overview'] as const,
};

export const BUILTIN_APP_ICONS: Record<string, string> = {
  youtube: './app-icons/youtube.png',
  twitch: './app-icons/twitch.png',
  sport: './app-icons/sport.png',
  anime: './app-icons/anime.png',
  movies_tv: './app-icons/movies_tv.png',
};

export function resolveModuleRoute(mod: { id: string; ui_page?: string }): string {
  const ui = mod.ui_page || mod.id;
  if (ui === 'youtube') return '/youtube';
  if (ui === 'twitch') return '/twitch';
  if (ui === 'sport') return '/sport';
  if (ui === 'anime') return '/anime';
  if (ui === 'movies_tv') return '/movies-tv';
  return `/app/${encodeURIComponent(mod.id)}`;
}

export function resolveModuleIcon(modId: string, installed = false): string {
  if (BUILTIN_APP_ICONS[modId]) return BUILTIN_APP_ICONS[modId];
  if (installed) return scenaClient.getStoreModuleIconUrl(modId) || './logo.png';
  return './logo.png';
}

export function useStoreOverview(enabled = true) {
  return useQuery<IStoreOverview>({
    queryKey: storeKeys.overview(),
    queryFn: () => scenaClient.getStoreOverview({ refresh: false, markSeen: false }),
    enabled,
    staleTime: 60_000,
    refetchInterval: 6 * 60 * 60 * 1000, // Controllo automatico ogni 6 ore
  });
}

export function useStoreActions() {
  const queryClient = useQueryClient();

  const applyOverview = async (overview: IStoreOverview) => {
    queryClient.setQueryData<IStoreOverview>(storeKeys.overview(), overview);
    await window.scena?.reloadElectronModules?.().catch(() => {});
  };

  const checkUpdates = useMutation({
    mutationFn: (markSeen?: boolean) => scenaClient.getStoreOverview({ refresh: true, markSeen: Boolean(markSeen) }),
    onSuccess: (ov) => queryClient.setQueryData<IStoreOverview>(storeKeys.overview(), ov),
  });

  const markSeen = useMutation({
    mutationFn: () => scenaClient.getStoreOverview({ refresh: false, markSeen: true }),
    onSuccess: (ov) => queryClient.setQueryData<IStoreOverview>(storeKeys.overview(), ov),
  });

  const installModule = useMutation({
    mutationFn: (moduleId: string) => scenaClient.installStoreModule(moduleId),
    onSuccess: (res) => applyOverview(res.overview),
  });

  const updateAll = useMutation({
    mutationFn: () => scenaClient.updateAllStoreModules(),
    onSuccess: (res) => applyOverview(res.overview),
  });

  const uninstallModule = useMutation({
    mutationFn: (moduleId: string) => scenaClient.uninstallStoreModule(moduleId),
    onSuccess: (res) => applyOverview(res.overview),
  });

  const installZip = useMutation({
    mutationFn: (vars: { zipPath: string; sigB64?: string }) =>
      scenaClient.installStoreModuleZip(vars.zipPath, vars.sigB64 || ''),
    onSuccess: (res) => applyOverview(res.overview),
  });

  return {
    checkUpdates,
    markSeen,
    installModule,
    updateAll,
    uninstallModule,
    installZip,
  };
}
```

## FILE: src/modules/store/index.ts
```typescript
export { StorePage } from './pages/store-hub/store-hub';
export { GenericModulePage } from './pages/generic-module/generic-module';
export {
  BUILTIN_APP_ICONS,
  resolveModuleIcon,
  resolveModuleRoute,
  storeKeys,
  useStoreActions,
  useStoreOverview,
} from './hooks/useStore';
```

## FILE: src/modules/store/pages/generic-module/generic-module.tsx
```tsx
import { useEffect, useState } from 'react';
import { Play, Search } from 'lucide-react';
import { useNavigate, useParams } from 'react-router-dom';
import { buildPlayerUrl } from '@/modules/player';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { ScenaSource } from '@/shared/types/scena.types';

export function GenericModulePage() {
  const { moduleId = '' } = useParams();
  const navigate = useNavigate();
  const [items, setItems] = useState<Array<Record<string, unknown>>>([]);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!moduleId) return;
    setLoading(true);
    setError('');
    scenaClient
      .getGenericModuleHome(moduleId)
      .then((res) => setItems(res.items || []))
      .catch((err) => setError(err instanceof Error ? err.message : 'Modulo non disponibile.'))
      .finally(() => setLoading(false));
  }, [moduleId]);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (!moduleId || !query.trim()) return;
    setLoading(true);
    scenaClient
      .searchGenericModule(moduleId, query.trim())
      .then((res) => setItems(res.items || []))
      .catch((err) => setError(err instanceof Error ? err.message : 'Ricerca non riuscita.'))
      .finally(() => setLoading(false));
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
        <h1>{moduleId}</h1>
        <form onSubmit={handleSearch} style={{ display: 'flex', gap: 8 }}>
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={`Cerca in ${moduleId}…`}
            style={{
              height: 36,
              padding: '0 12px',
              borderRadius: 8,
              border: '1px solid var(--purple-outline)',
              background: 'var(--search-bar-color)',
            }}
          />
          <button type="submit" className="sc-btn-primary">
            <Search size={14} />
            Cerca
          </button>
        </form>
      </div>

      {error ? (
        <div className="ft-card">
          <p>{error}</p>
          <button type="button" className="sc-btn-primary" style={{ marginTop: 10 }} onClick={() => navigate('/store')}>
            Apri lo Store
          </button>
        </div>
      ) : loading ? (
        <div className="ft-card">Caricamento contenuti…</div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))', gap: 14 }}>
          {items.map((it, idx) => (
            <button
              key={String(it.id || idx)}
              type="button"
              className="ft-card"
              style={{ textAlign: 'left', display: 'flex', flexDirection: 'column', gap: 8 }}
              onClick={() =>
                navigate(
                  buildPlayerUrl({
                    source: moduleId as ScenaSource,
                    mediaId: String(it.id || idx),
                    title: String(it.title || it.id || moduleId),
                  })
                )
              }
            >
              <strong>{String(it.title || it.id || 'Contenuto')}</strong>
              <span style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
                <Play size={12} style={{ verticalAlign: '-2px', marginRight: 4 }} />
                {String(it.subtitle || moduleId)}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
```

## FILE: src/modules/store/pages/store-hub/store-hub.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 22px;
  max-width: 1220px;
  margin: 0 auto;
}

.header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}

.headerLeft {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.subtitle {
  font-size: 13px;
  color: var(--tertiary-text-color);
}

.headerActions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.bannerWarn {
  padding: 10px 14px;
  border-radius: 8px;
  border: 1px solid rgb(255 152 0 / 45%);
  background: rgb(255 152 0 / 10%);
  color: var(--primary-text-color);
  font-size: 13px;
}

.bannerErr {
  padding: 10px 14px;
  border-radius: 8px;
  border: 1px solid rgb(244 67 54 / 50%);
  background: rgb(244 67 54 / 12%);
  color: var(--primary-text-color);
  font-size: 13px;
}

.bannerOk {
  padding: 10px 14px;
  border-radius: 8px;
  border: 1px solid var(--purple-outline-hover);
  background: var(--purple-badge-bg);
  color: var(--purple-badge-fg);
  font-size: 13px;
}

.section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sectionHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 16px;
}

.appCard {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 18px;
  border-radius: 14px;
  background-color: var(--card-bg-color);
  background-image: var(--purple-sheen);
  border: 1px solid var(--purple-outline);
  box-shadow: 0 2px 12px var(--card-shadow-color);
  transition: transform 170ms ease, border-color 170ms ease, box-shadow 170ms ease;
}

.appCard:hover {
  transform: translateY(-2px);
  border-color: var(--purple-outline-hover);
  box-shadow: var(--purple-glow);
}

.cardTop {
  display: flex;
  align-items: center;
  gap: 14px;
}

.appLogoWrap {
  width: 58px;
  height: 58px;
  border-radius: 14px;
  padding: 6px;
  background: radial-gradient(circle at 30% 30%, rgb(168 85 247 / 24%), rgb(15 10 28 / 78%));
  border: 1px solid var(--purple-outline);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  overflow: hidden;
  box-shadow: 0 4px 16px rgb(124 58 237 / 22%);
}

.appLogo {
  width: 100%;
  height: 100%;
  object-fit: contain;
  border-radius: 8px;
}

.cardTitleCol {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  flex: 1;
}

.titleRow {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cardTitle {
  font-size: 16px;
  font-weight: 700;
  color: var(--primary-text-color);
}

.newBadge {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  padding: 2px 7px;
  border-radius: 999px;
  background: linear-gradient(135deg, #7c3aed, #a855f7);
  color: #ffffff;
  box-shadow: 0 0 10px rgb(168 85 247 / 55%);
}

.verBadge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--purple-badge-bg);
  color: var(--purple-badge-fg);
}

.metaRow {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sizeBadge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--purple-outline);
  background: var(--purple-badge-bg);
  color: var(--primary-text-color);
  white-space: nowrap;
}

.metaText {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.cardDesc {
  font-size: 13px;
  line-height: 1.5;
  color: var(--secondary-text-color);
  flex: 1;
}

.cardFooter {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle-color);
}

.emptyBox {
  padding: 24px;
  text-align: center;
  color: var(--tertiary-text-color);
}
```

## FILE: src/modules/store/pages/store-hub/store-hub.tsx
```tsx
import { useEffect, useState } from 'react';
import {
  Download,
  ExternalLink,
  FolderArchive,
  HardDrive,
  RefreshCw,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import {
  resolveModuleIcon,
  resolveModuleRoute,
  useStoreActions,
  useStoreOverview,
} from '../../hooks/useStore';
import styles from './store-hub.module.css';

function formatBytes(bytes: number | undefined): string {
  if (!bytes || bytes <= 0) return '—';
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function StorePage() {
  const navigate = useNavigate();
  const { data: overview, isLoading } = useStoreOverview();
  const { checkUpdates, markSeen, installModule, updateAll, uninstallModule, installZip } = useStoreActions();
  const [busyId, setBusyId] = useState<string>('');
  const [notice, setNotice] = useState<string>('');
  const [errMsg, setErrMsg] = useState<string>('');

  useEffect(() => {
    if (overview && overview.unread_new_count > 0) {
      markSeen.mutate();
    }
  }, [overview?.unread_new_count]);

  const handleInstall = (moduleId: string, label: string) => {
    setBusyId(moduleId);
    setNotice('');
    setErrMsg('');
    installModule.mutate(moduleId, {
      onSuccess: () => setNotice(`${label} installato/aggiornato con successo.`),
      onError: (err) => setErrMsg(err instanceof Error ? err.message : 'Installazione non riuscita.'),
      onSettled: () => setBusyId(''),
    });
  };

  const handleUninstall = (moduleId: string, label: string) => {
    setBusyId(moduleId);
    setNotice('');
    setErrMsg('');
    uninstallModule.mutate(moduleId, {
      onSuccess: () => setNotice(`${label} disinstallato.`),
      onError: (err) => setErrMsg(err instanceof Error ? err.message : 'Disinstallazione non riuscita.'),
      onSettled: () => setBusyId(''),
    });
  };

  const handleUpdateAll = () => {
    setNotice('');
    setErrMsg('');
    updateAll.mutate(undefined, {
      onSuccess: (res) => {
        if (res.failed.length > 0) {
          setErrMsg(`Aggiornati: ${res.updated.length}. Falliti: ${res.failed.map((f) => `${f.id} (${f.error})`).join(', ')}`);
        } else {
          setNotice(`Aggiornamento completato (${res.updated.length} app).`);
        }
      },
      onError: (err) => setErrMsg(err instanceof Error ? err.message : 'Errore durante Aggiorna tutto.'),
    });
  };

  const handleInstallFromZip = async () => {
    setNotice('');
    setErrMsg('');
    const pick = await window.scena?.pickModuleZip?.();
    if (!pick || pick.canceled || !pick.filePath) return;
    installZip.mutate(
      { zipPath: pick.filePath },
      {
        onSuccess: () => setNotice('Modulo installato da file .zip firmato.'),
        onError: (err) => setErrMsg(err instanceof Error ? err.message : 'Verifica o installazione .zip fallita.'),
      }
    );
  };

  const installed = overview?.installed || [];
  const updates = overview?.updates || [];
  const discover = overview?.discover || [];

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerLeft}>
          <h1>Store &amp; Le mie app</h1>
          <p className={styles.subtitle}>
            SCENA Core v{overview?.core_version || '0.1.0'} · Scarica, aggiorna o rimuovi ogni app dal catalogo firmato GitHub.
          </p>
        </div>

        <div className={styles.headerActions}>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => {
              setNotice('');
              setErrMsg('');
              checkUpdates.mutate(true);
            }}
            disabled={checkUpdates.isPending}
          >
            <RefreshCw size={15} />
            {checkUpdates.isPending ? 'Controllo…' : 'Controlla aggiornamenti'}
          </button>

          <button
            type="button"
            className="sc-btn-secondary"
            onClick={handleInstallFromZip}
            disabled={installZip.isPending}
            title="Installa un pacchetto .zip firmato (.zip + .zip.sig)"
          >
            <FolderArchive size={15} />
            Installa da file (.zip)
          </button>
        </div>
      </header>

      {overview?.offline ? (
        <div className={styles.bannerWarn} role="status">
          Catalogo remoto non raggiungibile ({overview.catalog_error || 'offline'}). Le app già installate continuano a funzionare normalmente.
        </div>
      ) : null}
      {errMsg ? <div className={styles.bannerErr} role="alert">{errMsg}</div> : null}
      {notice ? <div className={styles.bannerOk} role="status">{notice}</div> : null}

      {updates.length > 0 ? (
        <section className={styles.section} aria-label="Aggiornamenti disponibili">
          <div className={styles.sectionHeader}>
            <h2>Aggiornamenti disponibili ({updates.length})</h2>
            <button
              type="button"
              className="sc-btn-primary"
              onClick={handleUpdateAll}
              disabled={updateAll.isPending}
            >
              <Download size={15} />
              {updateAll.isPending ? 'Aggiornamento…' : 'Aggiorna tutto'}
            </button>
          </div>

          <div className={styles.grid}>
            {updates.map((app) => (
              <article key={app.id} className={styles.appCard}>
                <div className={styles.cardTop}>
                  <span className={styles.appLogoWrap}>
                    <img className={styles.appLogo} src={resolveModuleIcon(app.id, true)} alt={app.name} />
                  </span>
                  <div className={styles.cardTitleCol}>
                    <div className={styles.titleRow}>
                      <span className={styles.cardTitle}>{app.name}</span>
                      <span className={styles.verBadge}>
                        v{app.installed_version} → v{app.version}
                      </span>
                    </div>
                    <div className={styles.metaRow}>
                      <span className={styles.metaText}>{app.category}</span>
                      <span className={styles.sizeBadge} title="Dimensione download pacchetto">
                        <Download size={11} />
                        {formatBytes(app.size)}
                      </span>
                    </div>
                  </div>
                </div>
                <p className={styles.cardDesc}>{app.changelog || app.description}</p>
                <div className={styles.cardFooter}>
                  <span className={styles.metaText}>
                    {app.core_compatible ? `Core >= ${app.min_core}` : app.core_requirement_message}
                  </span>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={!app.core_compatible || busyId === app.id}
                    onClick={() => handleInstall(app.id, app.name)}
                  >
                    <Download size={14} />
                    {!app.core_compatible
                      ? app.core_requirement_message
                      : busyId === app.id
                        ? 'Aggiorno…'
                        : 'Aggiorna'}
                  </button>
                </div>
              </article>
            ))}
          </div>
        </section>
      ) : null}

      <section className={styles.section} aria-label="App installate">
        <div className={styles.sectionHeader}>
          <h2>App installate ({installed.length})</h2>
          {installed.length > 0 && overview?.total_installed_size ? (
            <span className={styles.sizeBadge}>
              <HardDrive size={12} />
              Totale su disco: {formatBytes(overview.total_installed_size)}
            </span>
          ) : null}
        </div>

        {installed.length === 0 ? (
          <div className={`ft-card ${styles.emptyBox}`}>
            Nessuna app installata sul dispositivo. Scegli le app che desideri dalla sezione <strong>Scopri / Nuove app</strong> qui sotto.
          </div>
        ) : (
          <div className={styles.grid}>
            {installed.map((mod) => (
              <article key={mod.id} className={styles.appCard}>
                <div className={styles.cardTop}>
                  <span className={styles.appLogoWrap}>
                    <img className={styles.appLogo} src={resolveModuleIcon(mod.id, true)} alt={mod.name} />
                  </span>
                  <div className={styles.cardTitleCol}>
                    <div className={styles.titleRow}>
                      <span className={styles.cardTitle}>{mod.name}</span>
                      <span className={styles.verBadge}>v{mod.version}</span>
                    </div>
                    <div className={styles.metaRow}>
                      <span className={styles.metaText}>{mod.category}</span>
                      <span className={styles.sizeBadge} title="Spazio occupato sul disco">
                        <HardDrive size={11} />
                        {formatBytes(mod.size)}
                      </span>
                    </div>
                  </div>
                </div>
                <p className={styles.cardDesc}>{mod.description}</p>
                <div className={styles.cardFooter}>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    onClick={() => navigate(resolveModuleRoute(mod))}
                  >
                    <ExternalLink size={14} />
                    Apri
                  </button>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    disabled={busyId === mod.id}
                    onClick={() => handleUninstall(mod.id, mod.name)}
                  >
                    <Trash2 size={14} />
                    {busyId === mod.id ? 'Rimozione…' : 'Disinstalla'}
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      <section className={styles.section} aria-label="Scopri nuove app">
        <div className={styles.sectionHeader}>
          <h2>
            <Sparkles size={16} style={{ verticalAlign: '-2px', marginRight: 6, color: 'var(--accent-fg)' }} />
            Scopri / Nuove app ({discover.length})
          </h2>
        </div>

        {isLoading ? (
          <div className={`ft-card ${styles.emptyBox}`}>Caricamento catalogo remoto…</div>
        ) : discover.length === 0 ? (
          <div className={`ft-card ${styles.emptyBox}`}>
            {overview?.offline
              ? 'Impossibile caricare il catalogo remoto (verifica connessione o URL catalogo in Impostazioni).'
              : 'Hai già installato tutte le app disponibili nel catalogo!'}
          </div>
        ) : (
          <div className={styles.grid}>
            {discover.map((app) => (
              <article key={app.id} className={styles.appCard}>
                <div className={styles.cardTop}>
                  <span className={styles.appLogoWrap}>
                    <img className={styles.appLogo} src={resolveModuleIcon(app.id, false)} alt={app.name} />
                  </span>
                  <div className={styles.cardTitleCol}>
                    <div className={styles.titleRow}>
                      <span className={styles.cardTitle}>{app.name}</span>
                      {app.is_new ? <span className={styles.newBadge}>Nuovo</span> : null}
                      <span className={styles.verBadge}>v{app.version}</span>
                    </div>
                    <div className={styles.metaRow}>
                      <span className={styles.metaText}>{app.category}</span>
                      <span className={styles.sizeBadge} title="Dimensione download pacchetto">
                        <HardDrive size={11} />
                        {formatBytes(app.size)}
                      </span>
                    </div>
                  </div>
                </div>
                <p className={styles.cardDesc}>{app.description}</p>
                <div className={styles.cardFooter}>
                  <span className={styles.metaText}>
                    {app.core_compatible ? `SCENA >= ${app.min_core}` : app.core_requirement_message}
                  </span>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={!app.core_compatible || busyId === app.id}
                    onClick={() => handleInstall(app.id, app.name)}
                  >
                    <Download size={14} />
                    {!app.core_compatible
                      ? app.core_requirement_message
                      : busyId === app.id
                        ? 'Installazione…'
                        : 'Installa'}
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
```

## FILE: src/modules/twitch/components/TwitchChatPanel.module.css
```css
.panel {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 340px;
  min-width: 300px;
  max-height: 680px;
  height: 100%;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  overflow: hidden;
}

.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-subtle-color);
  background-color: var(--side-nav-color);
}

.headerLeft {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.headerActions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--warning-color);
  flex-shrink: 0;
}

.dotOn {
  background-color: var(--success-color);
}

.title {
  font-size: 13px;
  font-weight: 600;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.banner {
  margin: 6px 8px 0;
  padding: 7px 9px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.bannerHype {
  border-color: var(--accent-fg);
}

.bannerTreasure {
  border-color: #f59e0b;
}

.bannerGolden {
  border-color: #eab308;
}

.bannerHeader {
  display: flex;
  align-items: center;
  gap: 6px;
}

.bannerBadge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border-radius: 4px;
  background-color: var(--primary-color);
  color: var(--primary-color-text);
  font-size: 10px;
  font-weight: 600;
  white-space: nowrap;
}

.lvlPill {
  padding: 2px 6px;
  border-radius: 4px;
  background-color: var(--side-nav-active-color);
  color: var(--accent-fg);
  font-size: 10px;
  font-weight: 700;
}

.timerText {
  font-size: 11px;
  font-weight: 600;
  color: var(--accent-fg);
}

.bannerBtns {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 2px;
}

.bannerBody {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.progressRow {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--secondary-text-color);
}

.progressTrack {
  flex: 1;
  height: 6px;
  border-radius: 3px;
  background-color: var(--border-subtle-color);
  overflow: hidden;
}

.progressFill {
  height: 100%;
  background-color: var(--accent-fg);
  border-radius: 3px;
  transition: width 250ms ease;
}

.hypeMeta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 11px;
  color: var(--secondary-text-color);
}

.conductorRow,
.rewardRow {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.miniAvatar {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  object-fit: cover;
}

.pinSender {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pinText {
  font-size: 12px;
  color: var(--primary-text-color);
  line-height: 1.4;
  word-break: break-word;
}

.pollTitle {
  font-size: 12px;
  font-weight: 600;
  color: var(--primary-text-color);
}

.pollChoices {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.pollChoice {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.pollChoiceTop {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: var(--secondary-text-color);
}

.predWinner {
  color: var(--success-color);
}

.dimNote {
  font-size: 11px;
  color: var(--tertiary-text-color);
}

.messages {
  flex: 1;
  min-height: 280px;
  overflow-y: auto;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  line-height: 1.45;
}

.msgRow {
  word-break: break-word;
}

.msgSystem {
  padding: 4px 6px;
  border-radius: 4px;
  background-color: var(--search-bar-color);
  border-left: 2px solid var(--accent-fg);
  font-size: 12px;
}

.msgFirst {
  padding: 3px 6px;
  border-radius: 4px;
  border-left: 2px solid var(--warning-color);
}

.replyHint {
  font-size: 11px;
  color: var(--tertiary-text-color);
  margin-bottom: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.msgLine {
  display: block;
}

.ts {
  font-size: 11px;
  color: var(--tertiary-text-color);
  margin-right: 5px;
  font-variant-numeric: tabular-nums;
}

.badges {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-right: 4px;
  vertical-align: middle;
}

.badgeImg {
  width: 16px;
  height: 16px;
  vertical-align: -3px;
}

.user {
  font-weight: 600;
  color: var(--accent-fg);
}

.colon {
  color: var(--tertiary-text-color);
}

.msgText {
  color: var(--primary-text-color);
}

.actionText {
  font-style: italic;
  color: var(--secondary-text-color);
}

.emoteImg {
  height: 22px;
  width: auto;
  vertical-align: middle;
  margin: 0 2px;
}

.resumeScrollBtn {
  align-self: center;
  margin: 0 8px 6px;
  padding: 4px 10px;
  border-radius: 12px;
  border: 1px solid var(--accent-fg);
  background-color: var(--side-nav-color);
  color: var(--primary-text-color);
  font-size: 11px;
}

.pickerPopover {
  position: absolute;
  left: 8px;
  right: 8px;
  bottom: 54px;
  max-height: 260px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  background-color: var(--side-nav-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  box-shadow: 0 4px 14px var(--primary-shadow-color);
  z-index: 20;
}

.pickerTabs {
  display: flex;
  align-items: center;
  gap: 4px;
}

.pickerTabBtn {
  flex: 1;
  height: 26px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 11px;
  font-weight: 500;
}

.pickerTabBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.pickerSearch {
  height: 28px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.pickerGrid {
  flex: 1;
  overflow-y: auto;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(36px, 1fr));
  gap: 4px;
}

.emotePickBtn,
.emojiBtn {
  height: 34px;
  border-radius: 4px;
  border: 1px solid transparent;
  background: transparent;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
}

.emotePickBtn:hover,
.emojiBtn:hover {
  background-color: var(--side-nav-hover-color);
  border-color: var(--accent-fg);
}

.emotePickImg {
  max-width: 28px;
  max-height: 28px;
  object-fit: contain;
}

.composer {
  padding: 8px;
  border-top: 1px solid var(--border-subtle-color);
  background-color: var(--side-nav-color);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.composerRow {
  display: flex;
  align-items: center;
  gap: 6px;
}

.chatInput {
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0 8px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 13px;
}

.chatInput:focus {
  outline: none;
  border-color: var(--accent-fg);
}

.sendErr {
  font-size: 11px;
  color: var(--destructive-color);
}

.iconBtn {
  width: 26px;
  height: 26px;
  border-radius: 4px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--secondary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.iconBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.iconBtnActive {
  border-color: var(--accent-fg);
  color: var(--accent-fg);
}

.tinyBtn {
  height: 22px;
  padding: 0 6px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 10px;
}
```

## FILE: src/modules/twitch/components/TwitchChatPanel.tsx
```tsx
import { type FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  ChevronDown,
  ChevronUp,
  Flame,
  Pin,
  Send,
  Settings,
  Smile,
  Sparkles,
  X,
} from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  ITwitchChatMessage,
  ITwitchEmoteCatalog,
  ITwitchLiveExtras,
  ITwixySettings,
} from '@/shared/types/scena.types';
import styles from './TwitchChatPanel.module.css';

interface ITwitchChatPanelProps {
  channel: string;
  onOpenSettings?: () => void;
}

function fmtMmSs(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
}

function fmtTime(ts: number): string {
  try {
    const d = new Date(ts * 1000);
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  } catch {
    return '';
  }
}

export function TwitchChatPanel({ channel, onOpenSettings }: ITwitchChatPanelProps) {
  const cleanChannel = channel.trim().toLowerCase();
  const [messages, setMessages] = useState<ITwitchChatMessage[]>([]);
  const [connected, setConnected] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [input, setInput] = useState('');
  const [sendErr, setSendErr] = useState('');
  const [sending, setSending] = useState(false);

  const [extras, setExtras] = useState<ITwitchLiveExtras | null>(null);
  const [hypeCollapsed, setHypeCollapsed] = useState(false);
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(() => new Set());
  const [pinIndex, setPinIndex] = useState(0);
  const [hypeRemSec, setHypeRemSec] = useState(0);

  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerTab, setPickerTab] = useState<'channel' | 'global' | 'emoji'>('channel');
  const [pickerSearch, setPickerSearch] = useState('');
  const [emoteCatalog, setEmoteCatalog] = useState<ITwitchEmoteCatalog | null>(null);
  const [twixySettings, setTwixySettings] = useState<ITwixySettings | null>(null);

  const [autoScroll, setAutoScroll] = useState(true);
  const listRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  // Carica impostazioni Twixy e catalogo emote
  useEffect(() => {
    if (!cleanChannel) return;
    let alive = true;
    scenaClient.getTwixySettings().then((r) => {
      if (alive) setTwixySettings(r.settings);
    }).catch(() => {});
    scenaClient.getTwitchEmotes(cleanChannel).then((r) => {
      if (alive) setEmoteCatalog(r);
    }).catch(() => {});
    return () => {
      alive = false;
    };
  }, [cleanChannel]);

  // Connessione SSE IRC chat live
  useEffect(() => {
    if (!cleanChannel) return;
    setMessages([]);
    setConnected(false);
    setSendErr('');
    const unsub = scenaClient.subscribeTwitchChat(cleanChannel, (frame) => {
      if (frame.type === 'init') {
        setMessages(frame.history || []);
        if (frame.status) {
          setConnected(Boolean(frame.status.connected));
          setAuthenticated(Boolean(frame.status.authenticated));
        }
      } else if (frame.type === 'status' && frame.data) {
        setConnected(Boolean(frame.data.connected));
        setAuthenticated(Boolean(frame.data.authenticated));
      } else if (frame.type === 'message' && frame.data) {
        setMessages((prev) => {
          const next = [...prev, frame.data as ITwitchChatMessage];
          return next.length > 180 ? next.slice(-140) : next;
        });
      }
    });
    return unsub;
  }, [cleanChannel]);

  // Polling Hype Train, Sondaggi, Pronostici e Messaggi Fissati ogni 10s
  useEffect(() => {
    if (!cleanChannel) return;
    let alive = true;
    const load = () => {
      scenaClient
        .getTwitchLiveExtras(cleanChannel)
        .then((res) => {
          if (!alive) return;
          setExtras(res);
          setHypeRemSec(res.hype_train?.remaining_seconds || 0);
        })
        .catch(() => {});
    };
    load();
    const timer = window.setInterval(load, 10_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [cleanChannel]);

  // Countdown 1s per Hype Train
  useEffect(() => {
    if (hypeRemSec <= 0) return;
    const t = window.setInterval(() => {
      setHypeRemSec((s) => (s > 0 ? s - 1 : 0));
    }, 1000);
    return () => window.clearInterval(t);
  }, [hypeRemSec > 0]);

  // Auto-scroll chat
  useEffect(() => {
    if (!autoScroll || !listRef.current) return;
    listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [messages, autoScroll]);

  const handleScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    setAutoScroll(atBottom);
  };

  const handleSend = async (e: FormEvent) => {
    e.preventDefault();
    const txt = input.trim();
    if (!txt || sending) return;
    setSendErr('');
    setSending(true);
    try {
      await scenaClient.sendTwitchChatMessage(cleanChannel, txt);
      setInput('');
      setPickerOpen(false);
    } catch (err) {
      setSendErr(err instanceof Error ? err.message : 'Impossibile inviare il messaggio.');
    } finally {
      setSending(false);
    }
  };

  const insertToken = (tok: string) => {
    setInput((prev) => {
      const sep = prev && !prev.endsWith(' ') ? ' ' : '';
      return `${prev}${sep}${tok} `;
    });
    inputRef.current?.focus();
  };

  const dismiss = (id: string) => {
    setDismissedIds((prev) => {
      const next = new Set(prev);
      next.add(id);
      return next;
    });
  };

  const restoreAllBanners = () => setDismissedIds(new Set());

  const hype = extras?.hype_train && hypeRemSec > 0 && !dismissedIds.has(`hype:${extras.hype_train.id}`)
    ? extras.hype_train
    : null;

  const visiblePins = (extras?.pinned_messages || []).filter((p) => !dismissedIds.has(`pin:${p.id}`));
  const activePin = visiblePins.length > 0 ? visiblePins[pinIndex % visiblePins.length] : null;

  const poll = extras?.active_poll && !dismissedIds.has(`poll:${extras.active_poll.id}`)
    ? extras.active_poll
    : null;

  const pred = extras?.active_prediction && !dismissedIds.has(`pred:${extras.active_prediction.id}`)
    ? extras.active_prediction
    : null;

  const hasDismissedActive =
    (extras?.hype_train && hypeRemSec > 0 && dismissedIds.has(`hype:${extras.hype_train.id}`)) ||
    (extras?.pinned_messages || []).some((p) => dismissedIds.has(`pin:${p.id}`)) ||
    (extras?.active_poll && dismissedIds.has(`poll:${extras.active_poll.id}`)) ||
    (extras?.active_prediction && dismissedIds.has(`pred:${extras.active_prediction.id}`));

  const filteredPickerEmotes = useMemo(() => {
    const q = pickerSearch.trim().toLowerCase();
    const list =
      pickerTab === 'channel'
        ? emoteCatalog?.channel_emotes || []
        : emoteCatalog?.global_emotes || [];
    if (!q) return list;
    return list.filter((e) => e.name.toLowerCase().includes(q));
  }, [emoteCatalog, pickerTab, pickerSearch]);

  const showBadges = twixySettings?.chat_show_badges ?? true;
  const showTs = twixySettings?.chat_show_timestamps ?? false;
  const fontSize = twixySettings?.chat_font_size ?? 13;

  return (
    <aside className={styles.panel} aria-label={`Chat live di ${cleanChannel}`}>
      <header className={styles.header}>
        <div className={styles.headerLeft}>
          <span className={`${styles.dot} ${connected ? styles.dotOn : ''}`} />
          <strong className={styles.title}>Chat · #{cleanChannel}</strong>
        </div>
        <div className={styles.headerActions}>
          {hasDismissedActive ? (
            <button type="button" className={styles.tinyBtn} onClick={restoreAllBanners} title="Mostra banner nascosti">
              Mostra banner
            </button>
          ) : null}
          {onOpenSettings ? (
            <button type="button" className={styles.iconBtn} onClick={onOpenSettings} title="Impostazioni Twixy">
              <Settings size={14} />
            </button>
          ) : null}
        </div>
      </header>

      {/* Banner Hype Train / Treno del Tesoro / Golden Kappa */}
      {hype ? (
        <div
          className={`${styles.banner} ${
            hype.kind === 'treasure'
              ? styles.bannerTreasure
              : hype.kind === 'golden'
                ? styles.bannerGolden
                : styles.bannerHype
          }`}
        >
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Flame size={12} />
              {hype.kind === 'treasure'
                ? 'Treno del Tesoro'
                : hype.kind === 'golden'
                  ? 'Golden Kappa'
                  : 'Hype Train'}
            </span>
            <span className={styles.lvlPill}>LVL {hype.level}</span>
            <span className={`${styles.timerText} tabular-nums`}>{fmtMmSs(hypeRemSec)}</span>
            <div className={styles.bannerBtns}>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => setHypeCollapsed((v) => !v)}
                aria-label={hypeCollapsed ? 'Espandi treno' : 'Comprimi treno'}
              >
                {hypeCollapsed ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
              </button>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => dismiss(`hype:${hype.id}`)}
                aria-label="Chiudi banner treno"
              >
                <X size={13} />
              </button>
            </div>
          </div>
          {!hypeCollapsed ? (
            <div className={styles.bannerBody}>
              <div className={styles.progressRow}>
                <div className={styles.progressTrack}>
                  <div className={styles.progressFill} style={{ width: `${hype.pct}%` }} />
                </div>
                <span className="tabular-nums">{hype.pct}%</span>
              </div>
              <div className={styles.hypeMeta}>
                {hype.conductor ? (
                  <span className={styles.conductorRow}>
                    {hype.conductor.avatar_url ? (
                      <img className={styles.miniAvatar} src={hype.conductor.avatar_url} alt="" />
                    ) : null}
                    Conduttore: <strong>{hype.conductor.name}</strong>
                  </span>
                ) : (
                  <span>Totale: {hype.total}</span>
                )}
                {hype.reward_emote_urls.length > 0 ? (
                  <span className={styles.rewardRow}>
                    {hype.reward_emote_urls.map((u) => (
                      <img key={u} className={styles.emoteImg} src={u} alt="Premio" />
                    ))}
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Banner Messaggio Fissato */}
      {activePin ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Pin size={11} />
              Fissato
            </span>
            <strong
              className={styles.pinSender}
              style={activePin.sender_color ? { color: activePin.sender_color } : undefined}
            >
              {activePin.sender_name}
            </strong>
            <div className={styles.bannerBtns}>
              {visiblePins.length > 1 ? (
                <button
                  type="button"
                  className={styles.tinyBtn}
                  onClick={() => setPinIndex((i) => i + 1)}
                >
                  {(pinIndex % visiblePins.length) + 1}/{visiblePins.length}
                </button>
              ) : null}
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => dismiss(`pin:${activePin.id}`)}
                aria-label="Chiudi messaggio fissato"
              >
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pinText}>
            {activePin.fragments.length > 0
              ? activePin.fragments.map((f, i) =>
                  f.emote_url ? (
                    <img key={i} className={styles.emoteImg} src={f.emote_url} alt={f.text} title={f.text} />
                  ) : (
                    <span key={i}>{f.text}</span>
                  )
                )
              : activePin.text}
          </p>
          {activePin.pinned_by ? <span className={styles.dimNote}>Fissato da {activePin.pinned_by}</span> : null}
        </div>
      ) : null}

      {/* Banner Sondaggio */}
      {poll ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <BarChart3 size={11} />
              {poll.status === 'COMPLETED' ? 'Sondaggio concluso' : 'Sondaggio'}
            </span>
            <span className={`${styles.dimNote} tabular-nums`}>{poll.total_voters} voti</span>
            <div className={styles.bannerBtns}>
              <button type="button" className={styles.iconBtn} onClick={() => dismiss(`poll:${poll.id}`)}>
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pollTitle}>{poll.title}</p>
          <div className={styles.pollChoices}>
            {poll.choices.map((c) => (
              <div key={c.id} className={styles.pollChoice}>
                <div className={styles.pollChoiceTop}>
                  <span>{c.title}</span>
                  <span className="tabular-nums">{c.pct}%</span>
                </div>
                <div className={styles.progressTrack}>
                  <div className={styles.progressFill} style={{ width: `${c.pct}%` }} />
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* Banner Pronostico (Bet) */}
      {pred ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Sparkles size={11} />
              Pronostico
            </span>
            <span className={styles.dimNote}>{pred.status}</span>
            <div className={styles.bannerBtns}>
              <button type="button" className={styles.iconBtn} onClick={() => dismiss(`pred:${pred.id}`)}>
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pollTitle}>{pred.title}</p>
          <div className={styles.pollChoices}>
            {pred.outcomes.map((o) => {
              const won = pred.winning_outcome_id && pred.winning_outcome_id === o.id;
              return (
                <div key={o.id} className={`${styles.pollChoice} ${won ? styles.predWinner : ''}`}>
                  <div className={styles.pollChoiceTop}>
                    <span>{won ? `🏆 ${o.title}` : o.title}</span>
                    <span className="tabular-nums">{o.pct}%</span>
                  </div>
                  <div className={styles.progressTrack}>
                    <div
                      className={styles.progressFill}
                      style={{
                        width: `${o.pct}%`,
                        backgroundColor: o.color === 'PINK' ? '#ec4899' : '#3b82f6',
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}

      {/* Feed Messaggi Chat */}
      <div
        ref={listRef}
        className={styles.messages}
        style={{ fontSize: `${fontSize}px` }}
        onScroll={handleScroll}
      >
        {messages.map((m) => (
          <div
            key={m.id}
            className={`${styles.msgRow} ${m.is_system ? styles.msgSystem : ''} ${m.is_first_msg ? styles.msgFirst : ''}`}
          >
            {m.reply_to_user ? (
              <div className={styles.replyHint}>↳ In risposta a @{m.reply_to_user}: {m.reply_to_text}</div>
            ) : null}
            <div className={styles.msgLine}>
              {showTs ? <span className={styles.ts}>{fmtTime(m.ts)}</span> : null}
              {showBadges && m.badges?.length > 0 ? (
                <span className={styles.badges}>
                  {m.badges.map((b, i) => (
                    <img key={`${b.id}-${i}`} className={styles.badgeImg} src={b.url} alt={b.title} title={b.title} />
                  ))}
                </span>
              ) : null}
              <strong className={styles.user} style={m.color ? { color: m.color } : undefined}>
                {m.user}
              </strong>
              <span className={styles.colon}>{m.is_action ? ' ' : ': '}</span>
              <span className={m.is_action ? styles.actionText : styles.msgText}>
                {(m.segments || []).map((seg, idx) =>
                  seg.type === 'emote' && seg.url ? (
                    <img
                      key={idx}
                      className={styles.emoteImg}
                      src={seg.url}
                      alt={seg.text}
                      title={`${seg.text} (${seg.source || 'Emote'})`}
                      loading="lazy"
                    />
                  ) : (
                    <span key={idx}>{seg.text}</span>
                  )
                )}
              </span>
            </div>
          </div>
        ))}
      </div>

      {!autoScroll ? (
        <button
          type="button"
          className={styles.resumeScrollBtn}
          onClick={() => {
            setAutoScroll(true);
            if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
          }}
        >
          Riprendi scorrimento chat ↓
        </button>
      ) : null}

      {/* Popover Emote & Emoji Picker */}
      {pickerOpen ? (
        <div className={styles.pickerPopover}>
          <div className={styles.pickerTabs}>
            {(['channel', 'global', 'emoji'] as const).map((t) => (
              <button
                key={t}
                type="button"
                className={`${styles.pickerTabBtn} ${pickerTab === t ? styles.pickerTabBtnActive : ''}`}
                onClick={() => setPickerTab(t)}
              >
                {t === 'channel'
                  ? `Canale (${emoteCatalog?.channel_emotes.length || 0})`
                  : t === 'global'
                    ? 'Globali'
                    : 'Emoji'}
              </button>
            ))}
            <button type="button" className={styles.iconBtn} onClick={() => setPickerOpen(false)}>
              <X size={13} />
            </button>
          </div>
          {pickerTab !== 'emoji' ? (
            <input
              type="search"
              className={styles.pickerSearch}
              value={pickerSearch}
              onChange={(e) => setPickerSearch(e.target.value)}
              placeholder="Filtra emote (7TV, BTTV, FFZ, Twitch)…"
            />
          ) : null}
          <div className={styles.pickerGrid}>
            {pickerTab === 'emoji' ? (
              (emoteCatalog?.emojis || []).map((em, i) => (
                <button
                  key={`${em}-${i}`}
                  type="button"
                  className={styles.emojiBtn}
                  onClick={() => insertToken(em)}
                >
                  {em}
                </button>
              ))
            ) : filteredPickerEmotes.length === 0 ? (
              <span className={styles.dimNote}>Nessuna emote trovata.</span>
            ) : (
              filteredPickerEmotes.slice(0, 120).map((em) => (
                <button
                  key={`${em.source}-${em.name}`}
                  type="button"
                  className={styles.emotePickBtn}
                  onClick={() => insertToken(em.name)}
                  title={`${em.name} (${em.source})`}
                >
                  <img className={styles.emotePickImg} src={em.url} alt={em.name} loading="lazy" />
                </button>
              ))
            )}
          </div>
        </div>
      ) : null}

      {/* Composer invio messaggi */}
      <form className={styles.composer} onSubmit={handleSend}>
        {sendErr ? <p className={styles.sendErr}>{sendErr}</p> : null}
        <div className={styles.composerRow}>
          <button
            type="button"
            className={`${styles.iconBtn} ${pickerOpen ? styles.iconBtnActive : ''}`}
            onClick={() => setPickerOpen((v) => !v)}
            title="Emote & Emoji (Twitch, 7TV, BTTV, FFZ)"
            aria-label="Apri selettore emote ed emoji"
          >
            <Smile size={16} />
          </button>
          <input
            ref={inputRef}
            type="text"
            className={styles.chatInput}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              authenticated
                ? `Invia un messaggio su #${cleanChannel}…`
                : 'Accedi con Twitch per scrivere in chat…'
            }
            maxLength={500}
            disabled={sending}
          />
          <button
            type="submit"
            className="sc-btn-primary"
            style={{ height: 32, padding: '0 10px' }}
            disabled={sending || !input.trim()}
            aria-label="Invia messaggio"
          >
            <Send size={13} />
          </button>
        </div>
      </form>
    </aside>
  );
}
```

## FILE: src/modules/twitch/components/TwixySettingsModal.tsx
```tsx
import { useEffect, useState } from 'react';
import { Save, X } from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { ITwixySettings } from '@/shared/types/scena.types';

interface ITwixySettingsModalProps {
  open: boolean;
  onClose: () => void;
}

const DEFAULT_TWIXY: ITwixySettings = {
  stream_mode: 'direct_embed',
  default_quality: '',
  ad_stripper_enabled: true,
  chat_show_timestamps: false,
  chat_show_badges: true,
  chat_enable_third_party_emotes: true,
  chat_font_size: 13,
};

export function TwixySettingsModal({ open, onClose }: ITwixySettingsModalProps) {
  const [form, setForm] = useState<ITwixySettings>(DEFAULT_TWIXY);
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState('');

  useEffect(() => {
    if (!open) return;
    setSavedNotice('');
    scenaClient
      .getTwixySettings()
      .then((res) => setForm(res.settings))
      .catch(() => {});
  }, [open]);

  if (!open) return null;

  const handleSave = async () => {
    setSaving(true);
    setSavedNotice('');
    try {
      const res = await scenaClient.updateTwixySettings(form);
      setForm(res.settings);
      setSavedNotice('Impostazioni Twixy salvate.');
      window.setTimeout(() => onClose(), 650);
    } catch (err) {
      setSavedNotice(err instanceof Error ? err.message : 'Errore salvataggio.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        backgroundColor: 'rgba(0,0,0,0.65)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 80,
        padding: 16,
      }}
      onClick={onClose}
      role="presentation"
    >
      <div
        className="ft-card"
        style={{ width: '100%', maxWidth: 480, display: 'flex', flexDirection: 'column', gap: 14 }}
        role="dialog"
        aria-modal="true"
        aria-label="Impostazioni Twixy"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <h2>Impostazioni Twixy</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Chiudi"
            style={{ background: 'transparent', border: 'none', color: 'var(--tertiary-text-color)' }}
          >
            <X size={16} />
          </button>
        </div>

        <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span style={{ fontSize: 12, color: 'var(--secondary-text-color)' }}>Modalità stream ad-free</span>
          <select
            value={form.stream_mode}
            onChange={(e) =>
              setForm((f) => ({ ...f, stream_mode: e.target.value as ITwixySettings['stream_mode'] }))
            }
            style={{
              height: 36,
              padding: '0 10px',
              borderRadius: 6,
              border: '1px solid var(--border-subtle-color)',
              backgroundColor: 'var(--search-bar-color)',
              color: 'var(--primary-text-color)',
            }}
          >
            <option value="direct_embed">Xtra Direct Embed (Consigliato)</option>
            <option value="proxy_first">Proxy Luminous (Ad-Free prioritario)</option>
            <option value="xtra_direct">Xtra Direct Usher</option>
          </select>
        </label>

        <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span style={{ fontSize: 12, color: 'var(--secondary-text-color)' }}>Qualità predefinita</span>
          <select
            value={form.default_quality}
            onChange={(e) => setForm((f) => ({ ...f, default_quality: e.target.value }))}
            style={{
              height: 36,
              padding: '0 10px',
              borderRadius: 6,
              border: '1px solid var(--border-subtle-color)',
              backgroundColor: 'var(--search-bar-color)',
              color: 'var(--primary-text-color)',
            }}
          >
            <option value="">Auto (Migliore disponibile)</option>
            <option value="1080p60">1080p60</option>
            <option value="1080p">1080p</option>
            <option value="720p60">720p60</option>
            <option value="720p">720p</option>
            <option value="480p">480p</option>
            <option value="360p">360p</option>
          </select>
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Filtro anti-pubblicità HLS locale (AdStripper)</span>
          <input
            type="checkbox"
            checked={form.ad_stripper_enabled}
            onChange={(e) => setForm((f) => ({ ...f, ad_stripper_enabled: e.target.checked }))}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Emote 7TV / BetterTTV / FrankerFaceZ in chat</span>
          <input
            type="checkbox"
            checked={form.chat_enable_third_party_emotes}
            onChange={(e) => setForm((f) => ({ ...f, chat_enable_third_party_emotes: e.target.checked }))}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Mostra badge ufficiali Twitch in chat</span>
          <input
            type="checkbox"
            checked={form.chat_show_badges}
            onChange={(e) => setForm((f) => ({ ...f, chat_show_badges: e.target.checked }))}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Mostra orario (timestamp) nei messaggi chat</span>
          <input
            type="checkbox"
            checked={form.chat_show_timestamps}
            onChange={(e) => setForm((f) => ({ ...f, chat_show_timestamps: e.target.checked }))}
          />
        </label>

        <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
          <span>Dimensione testo chat ({form.chat_font_size}px)</span>
          <input
            type="range"
            min={11}
            max={18}
            step={1}
            value={form.chat_font_size}
            onChange={(e) => setForm((f) => ({ ...f, chat_font_size: Number(e.target.value) }))}
            style={{ width: 140, accentColor: 'var(--accent-fg)' }}
          />
        </label>

        {savedNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{savedNotice}</p> : null}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="sc-btn-secondary" onClick={onClose}>
            Annulla
          </button>
          <button type="button" className="sc-btn-primary" onClick={handleSave} disabled={saving}>
            <Save size={14} />
            {saving ? 'Salvataggio…' : 'Salva'}
          </button>
        </div>
      </div>
    </div>
  );
}
```

## FILE: src/modules/twitch/hooks/twitchKeys.ts
```typescript
export const twitchKeys = {
  all: ['twitch'] as const,
  authStatus: () => [...twitchKeys.all, 'auth'] as const,
  followed: () => [...twitchKeys.all, 'followed'] as const,
  favorites: () => [...twitchKeys.all, 'favorites'] as const,
  categories: (query: string) => [...twitchKeys.all, 'categories', query] as const,
  home: (category: string) => [...twitchKeys.all, 'home', category] as const,
  search: (query: string) => [...twitchKeys.all, 'search', query] as const,
} as const;
```

## FILE: src/modules/twitch/hooks/useTwitch.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { twitchKeys } from './twitchKeys';

export function useTwitchAuthStatus() {
  return useQuery({
    queryKey: twitchKeys.authStatus(),
    queryFn: () => scenaClient.getTwitchAuthStatus(),
    staleTime: 60_000,
  });
}

export function useTwitchFollowed(enabled = true) {
  return useQuery({
    queryKey: twitchKeys.followed(),
    queryFn: () => scenaClient.getTwitchFollowed(),
    enabled,
    staleTime: 45_000,
  });
}

export function useTwitchFavorites(enabled = true) {
  return useQuery({
    queryKey: twitchKeys.favorites(),
    queryFn: () => scenaClient.getTwitchFavorites(),
    enabled,
    staleTime: 30_000,
  });
}

export function useTwitchCategories(query: string, enabled = true) {
  const q = query.trim();
  return useQuery({
    queryKey: twitchKeys.categories(q),
    queryFn: () => scenaClient.getTwitchCategories(q, 60),
    enabled,
    staleTime: 60_000,
  });
}

export function useTwitchHome(category: string, enabled = true) {
  return useQuery({
    queryKey: twitchKeys.home(category),
    queryFn: () => scenaClient.getTwitchHome(category, 36),
    enabled,
    staleTime: 45_000,
  });
}

export function useTwitchSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: twitchKeys.search(q),
    queryFn: () => scenaClient.searchTwitch(q),
    enabled: Boolean(q),
    staleTime: 45_000,
  });
}

export function useTwitchMutations() {
  const queryClient = useQueryClient();

  const toggleFavorite = useMutation({
    mutationFn: (channel: string) => scenaClient.toggleTwitchFavorite(channel),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.favorites() });
    },
  });

  const logout = useMutation({
    mutationFn: () => scenaClient.logoutTwitch(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
      queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
    },
  });

  const loginWithToken = useMutation({
    mutationFn: (token: string) => scenaClient.loginTwitchWithToken(token),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
      queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
    },
  });

  return { toggleFavorite, logout, loginWithToken };
}
```

## FILE: src/modules/twitch/index.ts
```typescript
export { TwitchPage } from './pages/twitch-live';
export { TwitchChatPanel } from './components/TwitchChatPanel';
export { TwixySettingsModal } from './components/TwixySettingsModal';
export { twitchKeys } from './hooks/twitchKeys';
export { useTwitchHome, useTwitchSearch } from './hooks/useTwitch';
export { useTwitchUiStore } from './stores/twitch.store';
export type { ITwitchUiState } from './stores/twitch.store';
```

## FILE: src/modules/twitch/pages/twitch-live/index.ts
```typescript
export { TwitchPage } from './twitch-live';
```

## FILE: src/modules/twitch/pages/twitch-live/README.md
```markdown
# Page: `twitch-live`

- **Route:** `/twitch`
- **Deps:** `useTwitchHome`, `useTwitchSearch`, `useTwitchUiStore`, `useBookmarks`, `buildPlayerUrl`
```

## FILE: src/modules/twitch/pages/twitch-live/twitch-live.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  width: 100%;
}

.topHeader {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.titleAndTabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
}

.primaryTabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
}

.primaryTabBtn {
  height: 32px;
  padding: 0 12px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--secondary-text-color);
  font-size: 13px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: background-color 150ms ease, color 150ms ease;
}

.primaryTabBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.primaryTabBtnActive {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.primaryTabBtnActive:hover {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.tabCount {
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 9px;
  background-color: rgb(0 0 0 / 28%);
  font-variant-numeric: tabular-nums;
}

.authArea {
  display: flex;
  align-items: center;
  gap: 8px;
}

.userPill {
  height: 34px;
  padding: 0 6px 0 8px;
  border-radius: 6px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.userAvatar {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  object-fit: cover;
}

.userName {
  font-size: 13px;
  font-weight: 500;
  color: var(--primary-text-color);
}

.logoutBtn {
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.logoutBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--destructive-color);
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.catSearchBox {
  flex: 1;
  min-width: 260px;
  max-width: 480px;
  height: 36px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
}

.catSearchBox:focus-within {
  border-color: var(--accent-fg);
}

.catSearchIcon {
  color: var(--tertiary-text-color);
  flex-shrink: 0;
}

.catSearchInput {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: none;
  background: transparent;
  color: var(--primary-text-color);
  outline: none;
}

.clearCatBtn {
  width: 24px;
  height: 24px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.leftContext {
  display: flex;
  align-items: center;
  gap: 8px;
}

.contextHint {
  font-size: 13px;
  color: var(--tertiary-text-color);
}

.filterControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.filterPills {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.filterChip {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 500;
}

.filterChip:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.filterChipActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.sortSelect {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.categoriesGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 14px;
  justify-content: center;
}

.categoryCard {
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  text-align: left;
  transition: border-color 150ms ease;
}

.categoryCard:hover {
  border-color: var(--accent-fg);
}

.categoryArtWrap {
  position: relative;
  width: 100%;
  aspect-ratio: 3 / 4;
  border-radius: 4px;
  overflow: hidden;
  background-color: var(--search-bar-color);
}

.categoryArt {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.categoryFallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 8px;
  text-align: center;
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.categoryViewersBadge {
  position: absolute;
  left: 6px;
  bottom: 6px;
  padding: 2px 6px;
  border-radius: 4px;
  background-color: var(--secondary-card-bg-color);
  color: var(--on-media-text-color);
  font-size: 11px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.categoryTitle {
  font-size: 13px;
  font-weight: 600;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.streamsGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(275px, 1fr));
  gap: 14px;
  justify-content: center;
}

.streamCardWrap {
  position: relative;
  display: flex;
  flex-direction: column;
}

.streamCardWrap > article {
  flex: 1;
}

.favStarBtn {
  position: absolute;
  top: 16px;
  left: 16px;
  z-index: 3;
  width: 28px;
  height: 28px;
  border-radius: 5px;
  border: 1px solid rgb(255 255 255 / 18%);
  background-color: rgb(15 15 20 / 78%);
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.vodQuickBtn {
  position: absolute;
  top: 16px;
  left: 50px;
  z-index: 3;
  height: 28px;
  padding: 0 8px;
  border-radius: 5px;
  border: 1px solid rgb(255 255 255 / 18%);
  background-color: rgb(15 15 20 / 78%);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.vodQuickBtn:hover {
  border-color: var(--accent-fg);
  background-color: var(--primary-color);
}

.vodModalCard {
  width: 100%;
  max-width: 860px;
  max-height: 82vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.vodModalGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(235px, 1fr));
  gap: 12px;
}

.favStarBtn:hover {
  border-color: var(--accent-fg);
}

.favStarBtnActive {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.authCallout {
  max-width: 520px;
  margin: 24px auto;
  padding: 28px 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 12px;
}

.calloutIcon {
  color: var(--accent-fg);
}

.authCallout p {
  font-size: 13px;
  color: var(--secondary-text-color);
}

.modalBackdrop {
  position: fixed;
  inset: 0;
  z-index: 25;
  background-color: rgb(0 0 0 / 65%);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
}

.authModal {
  width: 100%;
  max-width: 440px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.modalHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.closeModalBtn {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.closeModalBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.modalDesc {
  font-size: 13px;
  color: var(--secondary-text-color);
}

.deviceBox {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.codeDisplay {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
}

.deviceCodeText {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: 0.14em;
  color: var(--accent-fg);
  font-variant-numeric: tabular-nums;
}

.pollingHint {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.tokenForm {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 10px;
  border-top: 1px solid var(--border-subtle-color);
}

.tokenLabel {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

.tokenRow {
  display: flex;
  gap: 8px;
}

.tokenInput {
  flex: 1;
  min-width: 0;
  height: 36px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
}

.authErrorText {
  font-size: 12px;
  color: var(--destructive-color);
}
```

## FILE: src/modules/twitch/pages/twitch-live/twitch-live.tsx
```tsx
import { useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Bookmark,
  Check,
  Clock,
  Copy,
  ExternalLink,
  Film,
  Heart,
  LogIn,
  LogOut,
  RefreshCw,
  Search,
  Settings,
  Star,
  Tv,
  Users,
  X,
} from 'lucide-react';
import { TwixySettingsModal } from '../../components/TwixySettingsModal';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { WatchHistorySection } from '@/shared/components/WatchHistorySection';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type {
  ITwitchCategory,
  ITwitchDeviceStart,
  ITwitchStreamCard,
  ITwitchVod,
  IWatchHistoryItem,
} from '@/shared/types/scena.types';
import { formatDuration, formatViewers } from '@/shared/utils/format';
import { twitchKeys } from '../../hooks/twitchKeys';
import {
  useTwitchAuthStatus,
  useTwitchCategories,
  useTwitchFavorites,
  useTwitchFollowed,
  useTwitchHome,
  useTwitchMutations,
  useTwitchSearch,
} from '../../hooks/useTwitch';
import { type TwitchPrimaryTab, useTwitchUiStore } from '../../stores/twitch.store';
import styles from './twitch-live.module.css';

const PRIMARY_TABS: Array<{ id: TwitchPrimaryTab; label: string }> = [
  { id: 'followed', label: 'Seguiti' },
  { id: 'favorites', label: 'Preferiti' },
  { id: 'categories', label: 'Categorie' },
  { id: 'saved_vods', label: 'VOD salvati' },
  { id: 'history', label: 'Cronologia' },
];

export function TwitchPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const primaryTab = useTwitchUiStore((s) => s.primaryTab);
  const selectedCategory = useTwitchUiStore((s) => s.selectedCategory);
  const categorySearch = useTwitchUiStore((s) => s.categorySearch);
  const statusFilter = useTwitchUiStore((s) => s.statusFilter);
  const sortBy = useTwitchUiStore((s) => s.sortBy);

  const setPrimaryTab = useTwitchUiStore((s) => s.setPrimaryTab);
  const setSelectedCategory = useTwitchUiStore((s) => s.setSelectedCategory);
  const setCategorySearch = useTwitchUiStore((s) => s.setCategorySearch);
  const setStatusFilter = useTwitchUiStore((s) => s.setStatusFilter);
  const setSortBy = useTwitchUiStore((s) => s.setSortBy);

  // Auth & Twixy settings modal state
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [twixySettingsOpen, setTwixySettingsOpen] = useState(false);
  const [vodModalChannel, setVodModalChannel] = useState<ITwitchStreamCard | null>(null);
  const [vodModalItems, setVodModalItems] = useState<ITwitchVod[]>([]);
  const [vodModalLoading, setVodModalLoading] = useState(false);
  const [vodModalError, setVodModalError] = useState('');
  const [deviceFlow, setDeviceFlow] = useState<ITwitchDeviceStart | null>(null);
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState('');
  const [copiedCode, setCopiedCode] = useState(false);
  const [manualToken, setManualToken] = useState('');

  const authQuery = useTwitchAuthStatus();
  const isAuthenticated = Boolean(authQuery.data?.authenticated);
  const authUser = authQuery.data?.user;

  const isGlobalChannelSearching = Boolean(committedSearch);
  const followedQuery = useTwitchFollowed(!isGlobalChannelSearching && primaryTab === 'followed');
  const favoritesQuery = useTwitchFavorites(true);
  const categoriesQuery = useTwitchCategories(
    categorySearch,
    !isGlobalChannelSearching && primaryTab === 'categories' && !selectedCategory
  );
  const categoryStreamsQuery = useTwitchHome(
    selectedCategory,
    !isGlobalChannelSearching && primaryTab === 'categories' && Boolean(selectedCategory)
  );
  const searchQuery = useTwitchSearch(committedSearch);

  const { toggleFavorite, logout, loginWithToken } = useTwitchMutations();
  const { data: bookmarksData } = useBookmarks();
  const { data: twitchHistoryData } = useWatchHistory('twitch');
  const { upsert, remove } = useBookmarkMutations();

  const savedBookmarkIds = useMemo(
    () => new Set((bookmarksData?.items || []).map((b) => b.id)),
    [bookmarksData?.items]
  );
  const savedTwitchVods = useMemo(
    () =>
      (bookmarksData?.items || []).filter(
        (b) => b.source === 'twitch' && Boolean(b.extra?.vodId)
      ),
    [bookmarksData?.items]
  );
  const favoriteLogins = useMemo(
    () => new Set((favoritesQuery.data?.favorites || []).map((f) => f.toLowerCase())),
    [favoritesQuery.data?.favorites]
  );

  // Device OAuth polling loop
  useEffect(() => {
    if (!authModalOpen || !deviceFlow?.device_code) return;
    const intervalMs = Math.max(4000, (deviceFlow.interval || 5) * 1000);
    const timer = window.setInterval(async () => {
      try {
        const res = await scenaClient.pollTwitchDeviceAuth(deviceFlow.device_code);
        if (res.status === 'authorized') {
          window.clearInterval(timer);
          setDeviceFlow(null);
          setAuthModalOpen(false);
          queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
          queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
        } else if (res.status === 'expired') {
          window.clearInterval(timer);
          setDeviceFlow(null);
          setAuthError('Codice scaduto. Avvia di nuovo la procedura di accesso.');
        }
      } catch {
        // Continua polling fino alla scadenza
      }
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [authModalOpen, deviceFlow, queryClient]);

  const handleOpenAuthModal = async () => {
    setAuthModalOpen(true);
    setAuthError('');
    setCopiedCode(false);
    setAuthLoading(true);
    try {
      const flow = await scenaClient.startTwitchDeviceAuth();
      setDeviceFlow(flow);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Impossibile avviare il login Twitch.');
    } finally {
      setAuthLoading(false);
    }
  };

  const handleCopyAndActivate = async () => {
    if (!deviceFlow) return;
    try {
      await window.scena?.copyText(deviceFlow.user_code);
      setCopiedCode(true);
      window.setTimeout(() => setCopiedCode(false), 2500);
    } catch {}
    const targetUri = deviceFlow.verification_uri || 'https://www.twitch.tv/activate';
    if (window.scena?.openExternal) {
      await window.scena.openExternal(targetUri);
    } else {
      window.open(targetUri, '_blank', 'noopener,noreferrer');
    }
  };

  const handleManualTokenSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const tok = manualToken.trim();
    if (!tok) return;
    setAuthError('');
    loginWithToken.mutate(tok, {
      onSuccess: () => {
        setManualToken('');
        setDeviceFlow(null);
        setAuthModalOpen(false);
      },
      onError: (err) => {
        setAuthError(err instanceof Error ? err.message : 'Token OAuth non valido.');
      },
    });
  };

  const handleOpenStream = (stream: ITwitchStreamCard) => {
    navigate(
      buildPlayerUrl({
        source: 'twitch',
        mediaId: stream.login,
        title: stream.title || stream.display_name,
        subtitle: `${stream.display_name}${stream.game ? ` · ${stream.game}` : ''}`,
        coverUrl: stream.thumbnail_url || stream.avatar_url,
      })
    );
  };

  const handleOpenChannelVods = (stream: ITwitchStreamCard) => {
    setVodModalChannel(stream);
    setVodModalItems([]);
    setVodModalError('');
    setVodModalLoading(true);
    scenaClient
      .getTwitchVods(stream.login)
      .then((res) => setVodModalItems(res.vods || []))
      .catch((err) => setVodModalError(err instanceof Error ? err.message : 'Impossibile caricare i VOD.'))
      .finally(() => setVodModalLoading(false));
  };

  const handleToggleBookmark = (stream: ITwitchStreamCard) => {
    const id = `twitch:${stream.login}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: stream.login,
        title: stream.display_name,
        aspect: '16:9',
        cover_url: stream.thumbnail_url || stream.avatar_url,
        category: 'saved',
      });
    }
  };

  const handleToggleVodBookmark = (vod: ITwitchVod, channelLogin: string) => {
    const id = `twitch:vod:${vod.id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: channelLogin,
        title: vod.title,
        aspect: '16:9',
        cover_url: vod.thumbnail_url,
        duration_sec: vod.duration,
        category: 'saved',
        extra: {
          vodId: vod.id,
          channel: channelLogin,
          displayName: vod.display_name,
          game: vod.game,
          createdAt: vod.created_at,
          subOnly: vod.sub_only,
          kind: 'vod',
        },
      });
    }
  };

  const handleToggleHistoryVodBookmark = (item: IWatchHistoryItem) => {
    if (!item.vod_id) return;
    const id = `twitch:vod:${item.vod_id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: item.media_id,
        title: item.title,
        aspect: '16:9',
        cover_url: item.cover_url,
        progress_sec: item.progress_sec,
        duration_sec: item.duration_sec,
        category: 'saved',
        extra: {
          vodId: item.vod_id,
          channel: item.channel || item.media_id,
          displayName: item.subtitle || item.media_id,
          kind: 'vod',
        },
      });
    }
  };

  const applyStreamFilters = (rawList: ITwitchStreamCard[]): ITwitchStreamCard[] => {
    let list = [...rawList];
    if (statusFilter === 'live') {
      list = list.filter((s) => s.is_live);
    }
    if (sortBy === 'name') {
      list.sort((a, b) => a.display_name.localeCompare(b.display_name, 'it'));
    } else {
      list.sort((a, b) => Number(b.is_live) - Number(a.is_live) || b.viewers - a.viewers);
    }
    return list;
  };

  const categoriesList: ITwitchCategory[] = useMemo(() => {
    const cats = [...(categoriesQuery.data?.categories || [])];
    if (sortBy === 'name') {
      cats.sort((a, b) => a.display_name.localeCompare(b.display_name, 'it'));
    } else {
      cats.sort((a, b) => b.viewers - a.viewers);
    }
    return cats;
  }, [categoriesQuery.data?.categories, sortBy]);

  const activeStreams: ITwitchStreamCard[] = useMemo(() => {
    if (isGlobalChannelSearching) {
      return applyStreamFilters(searchQuery.data?.streams || []);
    }
    if (primaryTab === 'followed') {
      return applyStreamFilters(followedQuery.data?.streams || []);
    }
    if (primaryTab === 'favorites') {
      return applyStreamFilters(favoritesQuery.data?.streams || []);
    }
    if (primaryTab === 'categories' && selectedCategory) {
      return applyStreamFilters(categoryStreamsQuery.data?.streams || []);
    }
    return [];
  }, [
    isGlobalChannelSearching,
    searchQuery.data?.streams,
    primaryTab,
    followedQuery.data?.streams,
    favoritesQuery.data?.streams,
    selectedCategory,
    categoryStreamsQuery.data?.streams,
    statusFilter,
    sortBy,
  ]);

  const renderStreamGrid = (streams: ITwitchStreamCard[]) => (
    <div className={styles.streamsGrid}>
      {streams.map((st) => {
        const isFav = favoriteLogins.has(st.login.toLowerCase());
        return (
          <div key={st.login} className={styles.streamCardWrap}>
            <button
              type="button"
              className={`${styles.favStarBtn} ${isFav ? styles.favStarBtnActive : ''}`}
              onClick={() => toggleFavorite.mutate(st.login)}
              title={isFav ? 'Rimuovi dai Preferiti Twitch' : 'Aggiungi ai Preferiti Twitch'}
              aria-label={isFav ? 'Rimuovi dai Preferiti Twitch' : 'Aggiungi ai Preferiti Twitch'}
            >
              <Star size={14} fill={isFav ? 'currentColor' : 'none'} />
            </button>
            <button
              type="button"
              className={styles.vodQuickBtn}
              onClick={() => handleOpenChannelVods(st)}
              title={`Guarda i VOD di ${st.display_name}`}
              aria-label={`Apri VOD di ${st.display_name}`}
            >
              <Film size={12} />
              VOD
            </button>
            <MediaCard
              title={st.title || st.display_name}
              subtitle={st.display_name}
              meta={`${st.game || 'Twitch'}${st.is_live ? ` · ${formatViewers(st.viewers)} spettatori` : ' · Offline'}`}
              thumbnailUrl={st.thumbnail_url || st.avatar_url}
              badgeText={st.is_live ? `LIVE · ${formatViewers(st.viewers)}` : 'OFFLINE'}
              isLive={st.is_live}
              isBookmarked={savedBookmarkIds.has(`twitch:${st.login}`)}
              onOpen={() => handleOpenStream(st)}
              onToggleBookmark={() => handleToggleBookmark(st)}
            />
          </div>
        );
      })}
    </div>
  );

  return (
    <div className={styles.page}>
      {/* Top Header Twitch: Tabs [Seguiti | Preferiti | Categorie] + Login OAuth */}
      <div className={styles.topHeader}>
        <div className={styles.titleAndTabs}>
          <h1>{isGlobalChannelSearching ? `Twitch · «${committedSearch}»` : 'Twitch'}</h1>

          {isGlobalChannelSearching ? (
            <button type="button" className="sc-btn-link" onClick={clearSearch}>
              Torna a Twitch
            </button>
          ) : (
            <div className={styles.primaryTabs} role="tablist" aria-label="Sezioni Twitch">
              {PRIMARY_TABS.map((tab) => {
                const count =
                  tab.id === 'followed' && followedQuery.data?.streams
                    ? followedQuery.data.streams.length
                    : tab.id === 'favorites' && favoritesQuery.data?.favorites
                      ? favoritesQuery.data.favorites.length
                      : tab.id === 'saved_vods'
                        ? savedTwitchVods.length
                        : tab.id === 'history'
                          ? twitchHistoryData?.items?.length || 0
                          : null;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={primaryTab === tab.id}
                    className={`${styles.primaryTabBtn} ${primaryTab === tab.id ? styles.primaryTabBtnActive : ''}`}
                    onClick={() => setPrimaryTab(tab.id)}
                  >
                    {tab.id === 'followed' ? <Heart size={14} /> : null}
                    {tab.id === 'favorites' ? <Star size={14} /> : null}
                    {tab.id === 'categories' ? <Tv size={14} /> : null}
                    {tab.id === 'saved_vods' ? <Bookmark size={14} /> : null}
                    {tab.id === 'history' ? <Clock size={14} /> : null}
                    <span>{tab.label}</span>
                    {count !== null && count > 0 ? <span className={styles.tabCount}>{count}</span> : null}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className={styles.authArea}>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => setTwixySettingsOpen(true)}
            title="Impostazioni Twixy (Proxy Ad-Free, Qualità, Chat & Emote)"
          >
            <Settings size={14} />
            Twixy
          </button>
          {isAuthenticated && authUser ? (
            <div className={styles.userPill}>
              {authUser.avatar_url ? (
                <img className={styles.userAvatar} src={authUser.avatar_url} alt={authUser.display_name} />
              ) : null}
              <span className={styles.userName}>{authUser.display_name || authUser.login}</span>
              <button
                type="button"
                className={styles.logoutBtn}
                onClick={() => logout.mutate()}
                title="Disconnetti account Twitch"
                aria-label="Disconnetti account Twitch"
              >
                <LogOut size={14} />
              </button>
            </div>
          ) : (
            <button type="button" className="sc-btn-primary" onClick={handleOpenAuthModal}>
              <LogIn size={15} />
              Accedi con Twitch
            </button>
          )}
        </div>
      </div>

      {/* Barra Filtri & Ricerca Categorie */}
      {!isGlobalChannelSearching && primaryTab !== 'saved_vods' && primaryTab !== 'history' ? (
        <div className={styles.toolbar}>
          {primaryTab === 'categories' && !selectedCategory ? (
            <div className={styles.catSearchBox}>
              <Search size={15} className={styles.catSearchIcon} />
              <input
                type="search"
                className={styles.catSearchInput}
                value={categorySearch}
                onChange={(e) => setCategorySearch(e.target.value)}
                placeholder="Cerca tra tutte le categorie live (es. Just Chatting, VALORANT, Minecraft, IRL…)"
                aria-label="Cerca categorie live Twitch"
              />
              {categorySearch ? (
                <button
                  type="button"
                  className={styles.clearCatBtn}
                  onClick={() => setCategorySearch('')}
                  aria-label="Pulisci ricerca categorie"
                >
                  <X size={14} />
                </button>
              ) : null}
            </div>
          ) : (
            <div className={styles.leftContext}>
              {primaryTab === 'categories' && selectedCategory ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => setSelectedCategory('')}
                >
                  <ArrowLeft size={14} />
                  Tutte le categorie · <strong>{selectedCategory}</strong>
                </button>
              ) : (
                <span className={styles.contextHint}>
                  {primaryTab === 'followed'
                    ? 'Canali che segui attualmente in diretta'
                    : 'I tuoi streamer preferiti salvati (live e offline)'}
                </span>
              )}
            </div>
          )}

          <div className={styles.filterControls}>
            {(primaryTab !== 'categories' || Boolean(selectedCategory)) ? (
              <div className={styles.filterPills}>
                <button
                  type="button"
                  className={`${styles.filterChip} ${statusFilter === 'all' ? styles.filterChipActive : ''}`}
                  onClick={() => setStatusFilter('all')}
                >
                  Tutti
                </button>
                <button
                  type="button"
                  className={`${styles.filterChip} ${statusFilter === 'live' ? styles.filterChipActive : ''}`}
                  onClick={() => setStatusFilter('live')}
                >
                  Solo Live
                </button>
              </div>
            ) : null}

            <select
              className={styles.sortSelect}
              aria-label="Ordina risultati"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as 'viewers' | 'name')}
            >
              <option value="viewers">Ordina: Spettatori ↓</option>
              <option value="name">Ordina: Nome A–Z</option>
            </select>

            <button
              type="button"
              className="sc-btn-secondary"
              onClick={() => {
                if (primaryTab === 'followed') followedQuery.refetch();
                else if (primaryTab === 'favorites') favoritesQuery.refetch();
                else if (selectedCategory) categoryStreamsQuery.refetch();
                else categoriesQuery.refetch();
              }}
              aria-label="Aggiorna Twitch"
            >
              <RefreshCw size={14} />
            </button>
          </div>
        </div>
      ) : null}

      {/* Contenuto Principale */}
      {isGlobalChannelSearching ? (
        searchQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : searchQuery.error ? (
          <ErrorCard
            variant="offline"
            title="Errore ricerca Twitch"
            detail={searchQuery.error instanceof Error ? searchQuery.error.message : 'Servizio non disponibile.'}
            primaryLabel="Riprova"
            onPrimary={() => searchQuery.refetch()}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessun canale trovato per «${committedSearch}»`}
            detail="Prova a cercare un altro streamer oppure esplora le categorie live."
            primaryLabel="Pulisci ricerca"
            onPrimary={clearSearch}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : primaryTab === 'followed' ? (
        !isAuthenticated && !authQuery.isLoading ? (
          <div className={`ft-card ${styles.authCallout}`}>
            <Users size={24} className={styles.calloutIcon} />
            <h2>Connetti il tuo account Twitch</h2>
            <p>
              Effettua il login con Twitch OAuth per visualizzare subito tutte le dirette dei canali che segui ordinate per spettatori.
            </p>
            <button type="button" className="sc-btn-primary" onClick={handleOpenAuthModal}>
              <LogIn size={15} />
              Accedi con Twitch
            </button>
          </div>
        ) : followedQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : followedQuery.error ? (
          <ErrorCard
            variant="offline"
            title="Impossibile caricare i canali seguiti"
            detail={followedQuery.error instanceof Error ? followedQuery.error.message : 'Errore Twitch.'}
            primaryLabel="Riprova"
            onPrimary={() => followedQuery.refetch()}
            secondaryLabel="Riconnetti Twitch"
            onSecondary={handleOpenAuthModal}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun canale seguito è in diretta ora"
            detail="Esplora le Categorie live per trovare nuovi stream oppure aggiungi canali ai tuoi Preferiti."
            primaryLabel="Vai alle Categorie"
            onPrimary={() => setPrimaryTab('categories')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : primaryTab === 'saved_vods' ? (
        savedTwitchVods.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun VOD salvato"
            detail="Apri i VOD di qualsiasi canale Twitch e clicca sull'icona segnalibro per salvarli qui e riprenderli quando vuoi."
            primaryLabel="Torna ai canali"
            onPrimary={() => setPrimaryTab('followed')}
          />
        ) : (
          <div className={styles.streamsGrid}>
            {savedTwitchVods.map((bm) => {
              const vodId = String(bm.extra?.vodId || '');
              const channel = String(bm.extra?.channel || bm.media_id || '');
              const displayName = String(bm.extra?.displayName || channel);
              const game = String(bm.extra?.game || '');
              return (
                <MediaCard
                  key={bm.id}
                  title={bm.title}
                  subtitle={game ? `${displayName} · ${game}` : displayName}
                  meta={
                    bm.progress_sec > 5
                      ? `Riprendi da ${formatDuration(bm.progress_sec)}${bm.duration_sec > 0 ? ` / ${formatDuration(bm.duration_sec)}` : ''}`
                      : String(bm.extra?.createdAt || 'VOD salvato')
                  }
                  thumbnailUrl={bm.cover_url}
                  badgeText={bm.duration_sec > 0 ? `VOD · ${formatDuration(bm.duration_sec)}` : 'VOD'}
                  isBookmarked
                  onToggleBookmark={() => remove.mutate(bm.id)}
                  onOpen={() =>
                    navigate(
                      buildPlayerUrl({
                        source: 'twitch',
                        mediaId: channel,
                        vodId,
                        title: bm.title,
                        subtitle: `${displayName} · VOD Twitch`,
                        coverUrl: bm.cover_url,
                        startPosSec: bm.progress_sec > 5 ? bm.progress_sec : undefined,
                      })
                    )
                  }
                />
              );
            })}
          </div>
        )
      ) : primaryTab === 'history' ? (
        <WatchHistorySection
          source="twitch"
          title="Cronologia Twitch (Live e VOD)"
          aspect="16:9"
          emptyDetail="Le dirette e i VOD Twitch che guarderai appariranno qui automaticamente."
          savedVodIds={savedBookmarkIds}
          onToggleSaveVod={handleToggleHistoryVodBookmark}
        />
      ) : primaryTab === 'favorites' ? (
        favoritesQuery.isLoading ? (
          <SkeletonGrid variant="video" count={8} />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun canale nei Preferiti Twitch"
            detail="Clicca sull'icona stella (★) su qualsiasi scheda streamer per aggiungerlo ai Preferiti e monitorarne lo stato live."
            primaryLabel="Esplora Categorie"
            onPrimary={() => setPrimaryTab('categories')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : selectedCategory ? (
        categoryStreamsQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : categoryStreamsQuery.error ? (
          <ErrorCard
            variant="offline"
            title={`Errore caricamento ${selectedCategory}`}
            detail={categoryStreamsQuery.error instanceof Error ? categoryStreamsQuery.error.message : 'Errore Twitch.'}
            primaryLabel="Riprova"
            onPrimary={() => categoryStreamsQuery.refetch()}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessuna live attiva in ${selectedCategory}`}
            detail="Torna all'elenco completo delle categorie ordinate per spettatori."
            primaryLabel="Tutte le categorie"
            onPrimary={() => setSelectedCategory('')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : categoriesQuery.isLoading ? (
        <SkeletonGrid variant="poster" count={16} />
      ) : categoriesQuery.error ? (
        <ErrorCard
          variant="offline"
          title="Impossibile caricare le categorie Twitch"
          detail={categoriesQuery.error instanceof Error ? categoriesQuery.error.message : 'Connessione assente.'}
          primaryLabel="Riprova"
          onPrimary={() => categoriesQuery.refetch()}
        />
      ) : categoriesList.length === 0 ? (
        <ErrorCard
          variant="empty"
          title={categorySearch ? `Nessuna categoria trovata per «${categorySearch}»` : 'Nessuna categoria disponibile'}
          detail="Prova con un altro termine di ricerca."
          primaryLabel="Mostra tutte le categorie"
          onPrimary={() => setCategorySearch('')}
        />
      ) : (
        <div className={styles.categoriesGrid}>
          {categoriesList.map((cat) => (
            <button
              key={cat.id || cat.name}
              type="button"
              className={styles.categoryCard}
              onClick={() => setSelectedCategory(cat.name)}
            >
              <div className={styles.categoryArtWrap}>
                {cat.box_art_url ? (
                  <img
                    className={styles.categoryArt}
                    src={cat.box_art_url}
                    alt={cat.display_name}
                    loading="lazy"
                    decoding="async"
                  />
                ) : (
                  <div className={styles.categoryFallback}>{cat.display_name}</div>
                )}
                {cat.viewers > 0 ? (
                  <span className={styles.categoryViewersBadge}>
                    {formatViewers(cat.viewers)} spettatori
                  </span>
                ) : null}
              </div>
              <span className={styles.categoryTitle} title={cat.display_name}>
                {cat.display_name}
              </span>
            </button>
          ))}
        </div>
      )}

      {/* Modale Login OAuth Twitch (Device Code Flow + Token diretto) */}
      {authModalOpen ? (
        <div className={styles.modalBackdrop} onClick={() => setAuthModalOpen(false)} role="presentation">
          <div
            className={`ft-card ${styles.authModal}`}
            role="dialog"
            aria-modal="true"
            aria-label="Accedi con Twitch"
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.modalHeader}>
              <h2>Accedi con Twitch</h2>
              <button
                type="button"
                className={styles.closeModalBtn}
                onClick={() => setAuthModalOpen(false)}
                aria-label="Chiudi"
              >
                <X size={16} />
              </button>
            </div>

            {authLoading ? (
              <p className={styles.modalDesc}>Generazione codice dispositivo Twitch in corso…</p>
            ) : deviceFlow ? (
              <div className={styles.deviceBox}>
                <p className={styles.modalDesc}>
                  1. Copia il codice qui sotto e inseriscilo su <strong>twitch.tv/activate</strong> per autorizzare SCENA:
                </p>

                <div className={styles.codeDisplay}>
                  <code className={styles.deviceCodeText}>{deviceFlow.user_code}</code>
                  <button type="button" className="sc-btn-secondary" onClick={handleCopyAndActivate}>
                    {copiedCode ? <Check size={14} /> : <Copy size={14} />}
                    {copiedCode ? 'Copiato!' : 'Copia'}
                  </button>
                </div>

                <button type="button" className="sc-btn-primary" onClick={handleCopyAndActivate}>
                  <ExternalLink size={15} />
                  Copia codice e apri Twitch Activate
                </button>

                <p className={styles.pollingHint}>
                  In attesa di conferma dal browser… L&apos;accesso si completerà automaticamente.
                </p>
              </div>
            ) : null}

            <form className={styles.tokenForm} onSubmit={handleManualTokenSubmit}>
              <label className={styles.tokenLabel} htmlFor="twitch-oauth-token-input">
                Oppure incolla direttamente un token OAuth Twitch:
              </label>
              <div className={styles.tokenRow}>
                <input
                  id="twitch-oauth-token-input"
                  type="password"
                  className={styles.tokenInput}
                  value={manualToken}
                  onChange={(e) => setManualToken(e.target.value)}
                  placeholder="Token OAuth Twitch…"
                />
                <button type="submit" className="sc-btn-secondary" disabled={loginWithToken.isPending}>
                  Connetti
                </button>
              </div>
            </form>

            {authError ? <p className={styles.authErrorText}>{authError}</p> : null}
          </div>
        </div>
      ) : null}
      {vodModalChannel ? (
        <div className={styles.modalBackdrop} onClick={() => setVodModalChannel(null)} role="presentation">
          <div
            className={`ft-card ${styles.vodModalCard}`}
            role="dialog"
            aria-modal="true"
            aria-label={`VOD di ${vodModalChannel.display_name}`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.modalHeader}>
              <h2>VOD di {vodModalChannel.display_name}</h2>
              <button
                type="button"
                className={styles.closeModalBtn}
                onClick={() => setVodModalChannel(null)}
                aria-label="Chiudi VOD"
              >
                <X size={16} />
              </button>
            </div>
            {vodModalLoading ? (
              <p className={styles.contextHint}>Caricamento VOD di {vodModalChannel.display_name}…</p>
            ) : vodModalError ? (
              <p className={styles.authErrorText}>{vodModalError}</p>
            ) : vodModalItems.length === 0 ? (
              <p className={styles.contextHint}>Nessun VOD pubblico trovato per questo canale.</p>
            ) : (
              <div className={styles.vodModalGrid}>
                {vodModalItems.map((vod) => (
                  <MediaCard
                    key={vod.id}
                    title={vod.title}
                    subtitle={vod.game || vod.display_name}
                    meta={`${vod.created_at}${vod.sub_only ? ' · Solo abbonati' : ''}`}
                    thumbnailUrl={vod.thumbnail_url}
                    badgeText={formatDuration(vod.duration)}
                    isBookmarked={savedBookmarkIds.has(`twitch:vod:${vod.id}`)}
                    onToggleBookmark={() => handleToggleVodBookmark(vod, vodModalChannel.login)}
                    onOpen={() => {
                      const ch = vodModalChannel.login;
                      setVodModalChannel(null);
                      navigate(
                        buildPlayerUrl({
                          source: 'twitch',
                          mediaId: ch,
                          vodId: vod.id,
                          title: vod.title,
                          subtitle: `${vod.display_name} · VOD Twitch`,
                          coverUrl: vod.thumbnail_url,
                        })
                      );
                    }}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}

      <TwixySettingsModal open={twixySettingsOpen} onClose={() => setTwixySettingsOpen(false)} />
    </div>
  );
}
```

## FILE: src/modules/twitch/README.md
```markdown
# Module: `twitch`

- **Owns:** Dirette Twitch per categoria e ricerca canali via adapter Twixy (`vendor/twixy`).
- **Routes:** `/twitch`
- **Data deps:** `/api/v1/twitch/home`, `/api/v1/twitch/search`
```

## FILE: src/modules/twitch/stores/twitch.store.ts
```typescript
import { create } from 'zustand';

export type TwitchPrimaryTab = 'followed' | 'favorites' | 'categories' | 'saved_vods' | 'history';
export type TwitchStatusFilter = 'all' | 'live';
export type TwitchSortBy = 'viewers' | 'name';

export interface ITwitchUiState {
  primaryTab: TwitchPrimaryTab;
  selectedCategory: string;
  categorySearch: string;
  statusFilter: TwitchStatusFilter;
  sortBy: TwitchSortBy;
  setPrimaryTab: (tab: TwitchPrimaryTab) => void;
  setSelectedCategory: (cat: string) => void;
  setCategorySearch: (q: string) => void;
  setStatusFilter: (f: TwitchStatusFilter) => void;
  setSortBy: (s: TwitchSortBy) => void;
  reset: () => void;
}

export const useTwitchUiStore = create<ITwitchUiState>()((set) => ({
  primaryTab: 'followed',
  selectedCategory: '',
  categorySearch: '',
  statusFilter: 'all',
  sortBy: 'viewers',
  setPrimaryTab: (primaryTab) => set({ primaryTab, selectedCategory: '' }),
  setSelectedCategory: (selectedCategory) => set({ selectedCategory }),
  setCategorySearch: (categorySearch) => set({ categorySearch }),
  setStatusFilter: (statusFilter) => set({ statusFilter }),
  setSortBy: (sortBy) => set({ sortBy }),
  reset: () =>
    set({
      primaryTab: 'followed',
      selectedCategory: '',
      categorySearch: '',
      statusFilter: 'all',
      sortBy: 'viewers',
    }),
}));
```

## FILE: src/modules/watch-party/components/WatchPartyBar/index.ts
```typescript
export { WatchPartyBar } from './WatchPartyBar';
```

## FILE: src/modules/watch-party/components/WatchPartyBar/WatchPartyBar.module.css
```css
/* Barra persistente WatchParty sopra il player (§5.6, §6: height 36px) */
.bar {
  height: var(--wp-bar-height);
  padding: 0 12px;
  border-radius: 6px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--accent-fg);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.barWarning {
  border-color: var(--warning-color);
}

.barError {
  border-color: var(--destructive-color);
}

.left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  overflow: hidden;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--success-color);
  flex-shrink: 0;
}

.dotWarning {
  background-color: var(--warning-color);
}

.dotError {
  background-color: var(--destructive-color);
}

.code {
  font-size: 12px;
  font-weight: 600;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.roleBadge {
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 500;
  background-color: var(--primary-color);
  color: var(--primary-color-text);
  white-space: nowrap;
}

.statusText {
  font-size: 12px;
  color: var(--tertiary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.smallBtn {
  height: 26px;
  padding: 0 10px;
  font-size: 12px;
}
```

## FILE: src/modules/watch-party/components/WatchPartyBar/WatchPartyBar.tsx
```tsx
import { RefreshCw, LogOut } from 'lucide-react';
import type { IWatchPartyState } from '@/shared/types/scena.types';
import { useWatchPartyActions } from '../../hooks/useWatchParty';
import { useWatchPartyUiStore } from '../../stores/watchParty.store';
import styles from './WatchPartyBar.module.css';

interface IWatchPartyBarProps {
  state?: IWatchPartyState;
}

export function WatchPartyBar({ state }: IWatchPartyBarProps) {
  const syncStatusText = useWatchPartyUiStore((s) => s.syncStatusText);
  const { requestSync, reconnectRoom, leaveRoom } = useWatchPartyActions();

  if (!state || !state.room_code) {
    return null;
  }

  const isReconnecting = state.status === 'reconnecting' || state.status === 'connecting';
  const isDisconnected = !state.connected && !isReconnecting;

  return (
    <div
      className={`${styles.bar} ${isReconnecting ? styles.barWarning : ''} ${isDisconnected ? styles.barError : ''}`}
      role="status"
      aria-live="polite"
    >
      <div className={styles.left}>
        <span
          className={`${styles.dot} ${isReconnecting ? styles.dotWarning : ''} ${isDisconnected ? styles.dotError : ''}`}
          aria-hidden="true"
        />
        <span className={styles.code}>{state.room_code || 'WatchParty'}</span>
        <span className={styles.roleBadge}>{state.is_leader ? 'Leader' : 'Partecipante'}</span>
        <span className={`${styles.statusText} tabular-nums`}>
          {isReconnecting
            ? 'Riconnessione in corso…'
            : isDisconnected
              ? 'WatchParty disconnesso (riproduzione locale attiva)'
              : state.clock_skew_warning
                ? 'Controlla data e ora del PC'
                : !state.is_leader && state.leader_disconnected
                  ? 'Il leader si è disconnesso'
                  : `${syncStatusText} · ${state.peers.length} partecipanti`}
        </span>
      </div>

      <div className={styles.actions}>
        {isDisconnected || isReconnecting ? (
          <button
            type="button"
            className={`sc-btn-primary ${styles.smallBtn}`}
            onClick={() => reconnectRoom.mutate()}
            disabled={reconnectRoom.isPending}
          >
            <RefreshCw size={12} />
            Riconnetti
          </button>
        ) : (
          <button
            type="button"
            className={`sc-btn-secondary ${styles.smallBtn}`}
            onClick={() => requestSync.mutate()}
            disabled={requestSync.isPending}
          >
            <RefreshCw size={12} />
            Sincronizza ora
          </button>
        )}

        <button
          type="button"
          className={`sc-btn-secondary ${styles.smallBtn}`}
          onClick={() => leaveRoom.mutate()}
          disabled={leaveRoom.isPending}
        >
          <LogOut size={12} />
          Esci
        </button>
      </div>
    </div>
  );
}
```

## FILE: src/modules/watch-party/hooks/useWatchParty.ts
```typescript
import { useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IWatchPartySseMessage, IWatchPartyState, ScenaSource } from '@/shared/types/scena.types';
import { useWatchPartyUiStore } from '../stores/watchParty.store';
import { watchPartyKeys } from './watchPartyKeys';

type WatchPartyEventListener = (msg: IWatchPartySseMessage) => void;
const listeners = new Set<WatchPartyEventListener>();

export function subscribeWatchPartyRemoteEvent(listener: WatchPartyEventListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useWatchPartyState(enabled = true) {
  return useQuery({
    queryKey: watchPartyKeys.state(),
    queryFn: () => scenaClient.getWatchPartyState(),
    enabled,
    staleTime: 3_000,
    refetchInterval: 15_000,
  });
}

export function useWatchPartySseBridge(enabled: boolean) {
  const queryClient = useQueryClient();
  const setSyncStatusText = useWatchPartyUiStore((s) => s.setSyncStatusText);

  useEffect(() => {
    if (!enabled || !scenaClient.isConfigured()) return;

    const unsubscribe = scenaClient.subscribeWatchPartyEvents((msg) => {
      if (msg.state) {
        queryClient.setQueryData<IWatchPartyState>(watchPartyKeys.state(), msg.state);
      }
      const evName = msg.event?.event;
      if (evName === 'connected') {
        setSyncStatusText('In sync');
      } else if (evName === 'disconnected') {
        setSyncStatusText('Riconnessione…');
      } else if (evName === 'media' || evName === 'seek' || evName === 'sync') {
        setSyncStatusText('Sincronizzazione…');
        window.setTimeout(() => setSyncStatusText('In sync'), 1200);
      }

      for (const fn of listeners) {
        try {
          fn(msg);
        } catch {
          // Non bloccare gli altri listener
        }
      }
    });

    return unsubscribe;
  }, [enabled, queryClient, setSyncStatusText]);
}

export function useWatchPartyActions() {
  const queryClient = useQueryClient();

  const updateCache = (state: IWatchPartyState) => {
    queryClient.setQueryData<IWatchPartyState>(watchPartyKeys.state(), state);
  };

  const createRoom = useMutation({
    mutationFn: (nickname: string) => scenaClient.createWatchPartyRoom(nickname),
    onSuccess: updateCache,
  });

  const joinRoom = useMutation({
    mutationFn: (vars: { invite: string; nickname: string }) =>
      scenaClient.joinWatchPartyRoom(vars.invite, vars.nickname),
    onSuccess: updateCache,
  });

  const leaveRoom = useMutation({
    mutationFn: () => scenaClient.leaveWatchPartyRoom(),
    onMutate: () => {
      const prev = queryClient.getQueryData<IWatchPartyState>(watchPartyKeys.state());
      if (prev) {
        queryClient.setQueryData<IWatchPartyState>(watchPartyKeys.state(), {
          ...prev,
          status: 'disconnected',
          connected: false,
          is_leader: false,
          room_code: '',
          invite_token: '',
          topic: '',
          peers: [],
          leader_disconnected: false,
        });
      }
      window.scena?.setWatchPartyActive?.(false).catch(() => {});
    },
    onSuccess: (st) => {
      updateCache({
        ...st,
        status: 'disconnected',
        connected: false,
        room_code: '',
        invite_token: '',
      });
      window.scena?.setWatchPartyActive?.(false).catch(() => {});
    },
  });

  const reconnectRoom = useMutation({
    mutationFn: () => scenaClient.reconnectWatchParty(),
    onSuccess: updateCache,
  });

  const requestSync = useMutation({
    mutationFn: () => scenaClient.requestWatchPartySync(),
    onSuccess: updateCache,
  });

  const sendMedia = useMutation({
    mutationFn: (payload: {
      source: ScenaSource;
      media_id: string;
      title: string;
      pos_ms: number;
      paused: boolean;
      extra?: Record<string, unknown>;
    }) => scenaClient.sendWatchPartyMedia(payload),
    onSuccess: updateCache,
  });

  const sendControl = useMutation({
    mutationFn: (payload: { action: 'play' | 'pause' | 'seek' | 'sync'; pos_ms: number; paused: boolean }) =>
      scenaClient.sendWatchPartyControl(payload),
    onSuccess: updateCache,
  });

  const sendChat = useMutation({
    mutationFn: (text: string) => scenaClient.sendWatchPartyChat(text),
    onSuccess: updateCache,
  });

  return {
    createRoom,
    joinRoom,
    leaveRoom,
    reconnectRoom,
    requestSync,
    sendMedia,
    sendControl,
    sendChat,
  };
}
```

## FILE: src/modules/watch-party/hooks/watchPartyKeys.ts
```typescript
export const watchPartyKeys = {
  all: ['watch-party'] as const,
  state: () => [...watchPartyKeys.all, 'state'] as const,
} as const;
```

## FILE: src/modules/watch-party/index.ts
```typescript
// Pages
export { WatchPartyPage } from './pages/watch-party-room';

// Shared module components
export { WatchPartyBar } from './components/WatchPartyBar';

// Hooks & SSE bridge
export {
  useWatchPartyState,
  useWatchPartySseBridge,
  useWatchPartyActions,
  subscribeWatchPartyRemoteEvent,
} from './hooks/useWatchParty';
export { watchPartyKeys } from './hooks/watchPartyKeys';

// Store
export { useWatchPartyUiStore } from './stores/watchParty.store';
export type { IWatchPartyUiState } from './stores/watchParty.store';

// Module compatibility & deep-link helpers
export { buildWatchPartyPlayerUrl, checkWatchPartyMediaAccess } from './utils/moduleCheck';
export type { WatchPartyMediaCheck } from './utils/moduleCheck';
export {
  buildWatchPartyShareLink,
  isValidScenaInviteToken,
  parseWatchPartyDeepLink,
  sanitizePlainNick,
} from './utils/deepLink';
export type { ParsedWatchPartyDeepLink } from './utils/deepLink';
```

## FILE: src/modules/watch-party/pages/watch-party-room/index.ts
```typescript
export { WatchPartyPage } from './watch-party-room';
```

## FILE: src/modules/watch-party/pages/watch-party-room/README.md
```markdown
# Page: `watch-party-room`

- **Route:** `/watch-party`
- **Deps:** `useWatchPartyState`, `useWatchPartyActions`, `useWatchPartyUiStore`
```

## FILE: src/modules/watch-party/pages/watch-party-room/watch-party-room.module.css
```css
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 920px;
}

.header {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.subtitle {
  font-size: 13px;
  color: var(--tertiary-text-color);
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 12px;
}

.card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.label {
  font-size: 12px;
  font-weight: 500;
  color: var(--secondary-text-color);
}

.input {
  height: 38px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
}

.input:focus {
  outline: none;
  border-color: var(--accent-fg);
}

.errorInline {
  padding: 8px 10px;
  border-radius: 6px;
  border: 1px solid var(--destructive-color);
  color: var(--primary-text-color);
  font-size: 13px;
}

.activeCard {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.statusRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.statusBadges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.badgeSuccess {
  padding: 3px 8px;
  border-radius: 4px;
  background-color: var(--success-color);
  color: var(--primary-color-text);
  font-size: 11px;
  font-weight: 500;
}

.badgeWarning {
  padding: 3px 8px;
  border-radius: 4px;
  background-color: var(--warning-color);
  color: var(--primary-color-text);
  font-size: 11px;
  font-weight: 500;
}

.badgePrimary {
  padding: 3px 8px;
  border-radius: 4px;
  background-color: var(--primary-color);
  color: var(--primary-color-text);
  font-size: 11px;
  font-weight: 500;
}

.metaText {
  font-size: 12px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.inviteBox {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
}

.inviteValue {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  color: var(--primary-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  user-select: all;
}

.peersList {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.peerItem {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
}

.peerName {
  font-size: 14px;
  font-weight: 500;
  color: var(--primary-text-color);
}

.actionsRow {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.chatBox {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 200px;
  overflow-y: auto;
  padding: 10px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
}

.chatLine {
  display: flex;
  gap: 8px;
  font-size: 13px;
  line-height: 1.4;
  word-break: break-word;
}

.chatNick {
  color: var(--primary-text-color);
  flex-shrink: 0;
}

.chatNickLeader {
  color: var(--accent-fg);
  flex-shrink: 0;
}

.chatForm {
  display: flex;
  gap: 8px;
}

.chatInput {
  flex: 1;
  min-width: 0;
}
```

## FILE: src/modules/watch-party/pages/watch-party-room/watch-party-room.tsx
```tsx
import { type FormEvent, useState } from 'react';
import { Check, Copy, Download, Link2, LogOut, MessageSquare, Play, RefreshCw, Send, Users } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useSettings } from '@/modules/settings';
import { useStoreActions, useStoreOverview } from '@/modules/store';
import { useWatchPartyActions, useWatchPartyState } from '../../hooks/useWatchParty';
import { useWatchPartyUiStore } from '../../stores/watchParty.store';
import { buildWatchPartyShareLink } from '../../utils/deepLink';
import { checkWatchPartyMediaAccess } from '../../utils/moduleCheck';
import styles from './watch-party-room.module.css';

export function WatchPartyPage() {
  const navigate = useNavigate();
  const { data: state } = useWatchPartyState();
  const { data: settingsData } = useSettings();
  const { data: storeOverview } = useStoreOverview();
  const { installModule } = useStoreActions();
  const { createRoom, joinRoom, leaveRoom, reconnectRoom, requestSync, sendChat } = useWatchPartyActions();

  const nicknameDraft = useWatchPartyUiStore((s) => s.nicknameDraft);
  const inviteDraft = useWatchPartyUiStore((s) => s.inviteDraft);
  const copiedInvite = useWatchPartyUiStore((s) => s.copiedInvite);
  const setNicknameDraft = useWatchPartyUiStore((s) => s.setNicknameDraft);
  const setInviteDraft = useWatchPartyUiStore((s) => s.setInviteDraft);
  const setCopiedInvite = useWatchPartyUiStore((s) => s.setCopiedInvite);
  const [chatInput, setChatInput] = useState('');
  const [copiedLink, setCopiedLink] = useState(false);

  const isInRoom = Boolean(state && state.room_code && state.status !== 'disconnected');

  const handleSendChat = (e: FormEvent) => {
    e.preventDefault();
    const txt = chatInput.trim();
    if (!txt) return;
    sendChat.mutate(txt);
    setChatInput('');
  };

  const handleCreate = (e: FormEvent) => {
    e.preventDefault();
    createRoom.mutate(nicknameDraft.trim() || 'Leader');
  };

  const handleJoin = (e: FormEvent) => {
    e.preventDefault();
    if (!inviteDraft.trim()) return;
    joinRoom.mutate({
      invite: inviteDraft.trim(),
      nickname: nicknameDraft.trim() || 'Partecipante',
    });
  };

  const handleCopyInvite = async () => {
    if (!state?.invite_token) return;
    if (window.scena?.copyText) {
      await window.scena.copyText(state.invite_token);
    } else if (navigator.clipboard) {
      await navigator.clipboard.writeText(state.invite_token);
    }
    setCopiedInvite(true);
    window.setTimeout(() => setCopiedInvite(false), 1800);
  };

  const handleCopyLink = async () => {
    if (!state?.invite_token) return;
    const leaderNick =
      state.peers.find((p) => p.is_leader)?.nick || nicknameDraft.trim() || 'Leader';
    const link = buildWatchPartyShareLink(
      state.invite_token,
      leaderNick,
      settingsData?.settings?.watch_party_link_base_url,
    );
    if (window.scena?.copyText) {
      await window.scena.copyText(link);
    } else if (navigator.clipboard) {
      await navigator.clipboard.writeText(link);
    }
    setCopiedLink(true);
    window.setTimeout(() => setCopiedLink(false), 1800);
  };

  const mutationError = createRoom.error || joinRoom.error;

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1>WatchParty</h1>
        <p className={styles.subtitle}>
          Sincronizzazione cifrata end-to-end (HKDF-SHA256 + Ed25519) su tutte le 5 sorgenti SCENA.
        </p>
      </header>

      {mutationError ? (
        <div className={styles.errorInline} role="alert">
          {mutationError instanceof Error ? mutationError.message : 'Operazione WatchParty non riuscita.'}
        </div>
      ) : null}

      {isInRoom && state ? (
        <section className={`ft-card ${styles.activeCard}`}>
          <div className={styles.statusRow}>
            <div className={styles.statusBadges}>
              <span className={state.connected ? styles.badgeSuccess : styles.badgeWarning}>
                {state.connected ? 'Connesso' : 'Riconnessione in corso…'}
              </span>
              <span className={styles.badgePrimary}>{state.is_leader ? 'Leader' : 'Partecipante'}</span>
              <span className={styles.metaText}>
                Broker: {state.broker || 'auto'} ({state.transport || '-'}) · Offset: {state.clock_offset_sec}s
              </span>
            </div>

            <div className={styles.actionsRow}>
              {!state.connected ? (
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => reconnectRoom.mutate()}
                  disabled={reconnectRoom.isPending}
                >
                  <RefreshCw size={15} />
                  Riconnetti
                </button>
              ) : (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => requestSync.mutate()}
                  disabled={requestSync.isPending}
                >
                  <RefreshCw size={15} />
                  Sincronizza ora
                </button>
              )}

              {state.is_leader ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => {
                    const nick = state.peers.find((p) => p.is_leader)?.nick || nicknameDraft.trim() || 'Leader';
                    createRoom.mutate(nick);
                  }}
                  disabled={createRoom.isPending}
                >
                  <RefreshCw size={15} />
                  Cambia codice stanza
                </button>
              ) : null}

              <button
                type="button"
                className="sc-btn-destructive"
                onClick={() => leaveRoom.mutate()}
                disabled={leaveRoom.isPending}
              >
                <LogOut size={15} />
                Esci dalla stanza
              </button>
            </div>
          </div>

          {state.clock_skew_warning ? (
            <div className={styles.errorInline} role="alert">
              Controlla data e ora del PC
            </div>
          ) : null}
          {!state.is_leader && state.leader_disconnected ? (
            <div className={styles.errorInline} role="alert">
              Il leader si è disconnesso
            </div>
          ) : null}

          <div className={styles.field}>
            <span className={styles.label}>Codice invito completo (condividi con gli amici)</span>
            <div className={styles.inviteBox}>
              <span className={styles.inviteValue}>{state.invite_token}</span>
              <button type="button" className="sc-btn-primary" onClick={handleCopyInvite}>
                {copiedInvite ? <Check size={15} /> : <Copy size={15} />}
                {copiedInvite ? 'Copiato' : 'Copia invito'}
              </button>
              {state.is_leader ? (
                <button type="button" className="sc-btn-secondary" onClick={handleCopyLink}>
                  {copiedLink ? <Check size={15} /> : <Link2 size={15} />}
                  {copiedLink ? 'Link copiato' : 'Copia link'}
                </button>
              ) : null}
            </div>
          </div>

          {state.current_media?.source && state.current_media?.media_id ? (() => {
            const mediaCheck = checkWatchPartyMediaAccess(state.current_media, storeOverview);
            return (
              <div className={styles.field}>
                <span className={styles.label}>Contenuto attivo in stanza</span>
                <div className={styles.peerItem}>
                  <span className={styles.peerName}>
                    {state.current_media.title || state.current_media.media_id}
                    {mediaCheck.status !== 'ready' ? ` · (${mediaCheck.reason})` : ''}
                  </span>
                  {mediaCheck.status === 'ready' ? (
                    <button
                      type="button"
                      className="sc-btn-primary"
                      onClick={() => navigate(mediaCheck.playerUrl)}
                    >
                      <Play size={14} />
                      Apri nel Player
                    </button>
                  ) : mediaCheck.status === 'upgrade_core' ? (
                    <button
                      type="button"
                      className="sc-btn-primary"
                      onClick={() => navigate('/settings')}
                    >
                      Aggiorna SCENA
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="sc-btn-primary"
                      disabled={installModule.isPending}
                      onClick={async () => {
                        try {
                          await installModule.mutateAsync(mediaCheck.source);
                          navigate(mediaCheck.playerUrl);
                        } catch {
                          navigate('/store');
                        }
                      }}
                    >
                      <Download size={14} />
                      {installModule.isPending ? 'Installazione…' : `Installa ${mediaCheck.moduleName}`}
                    </button>
                  )}
                </div>
              </div>
            );
          })() : null}

          <div className={styles.field}>
            <span className={styles.label}>Partecipanti ({state.peers.length})</span>
            <ul className={styles.peersList}>
              {state.peers.map((peer, idx) => (
                <li key={`${peer.nick}-${idx}`} className={styles.peerItem}>
                  <span className={styles.peerName}>{peer.nick}</span>
                  <span className={styles.metaText}>{peer.is_leader ? 'Leader' : 'Partecipante'}</span>
                </li>
              ))}
            </ul>
          </div>

          <div className={styles.field}>
            <span className={styles.label}>
              <MessageSquare size={12} style={{ verticalAlign: '-2px', marginRight: 4 }} />
              Chat stanza cifrata E2E
            </span>
            <div className={styles.chatBox}>
              {(state.chat_messages || []).length === 0 ? (
                <p className={styles.metaText}>
                  Invia un messaggio per verificare subito la connessione con gli altri partecipanti.
                </p>
              ) : (
                (state.chat_messages || []).map((m) => (
                  <div key={m.id} className={styles.chatLine}>
                    <strong className={m.is_leader ? styles.chatNickLeader : styles.chatNick}>{m.nick}</strong>
                    <span>{m.text}</span>
                  </div>
                ))
              )}
            </div>
            <form className={styles.chatForm} onSubmit={handleSendChat}>
              <input
                type="text"
                className={`${styles.input} ${styles.chatInput}`}
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                placeholder="Scrivi nella chat WatchParty…"
                maxLength={500}
              />
              <button type="submit" className="sc-btn-primary" disabled={!state.connected || !chatInput.trim()}>
                <Send size={14} />
                Invia
              </button>
            </form>
            {sendChat.error ? (
              <p className={styles.errorInline} role="alert">
                {sendChat.error instanceof Error ? sendChat.error.message : 'Stai scrivendo troppo in fretta'}
              </p>
            ) : null}
          </div>
        </section>
      ) : (
        <div className={styles.grid}>
          <form className={`ft-card ${styles.card}`} onSubmit={handleCreate}>
            <h2>Crea stanza</h2>
            <p className={styles.subtitle}>
              Genera un codice invito monouso con chiave Ed25519 del Leader. Ogni cambio contenuto o seek viene sincronizzato automaticamente.
            </p>
            <label className={styles.field}>
              <span className={styles.label}>Il tuo nickname</span>
              <input
                type="text"
                className={styles.input}
                value={nicknameDraft}
                onChange={(e) => setNicknameDraft(e.target.value)}
                maxLength={32}
                placeholder="Es. Marco"
              />
            </label>
            <button type="submit" className="sc-btn-primary" disabled={createRoom.isPending}>
              <Users size={15} />
              {createRoom.isPending ? 'Connessione al broker…' : 'Crea stanza'}
            </button>
          </form>

          <form className={`ft-card ${styles.card}`} onSubmit={handleJoin}>
            <h2>Entra in stanza</h2>
            <p className={styles.subtitle}>
              Incolla il codice invito completo ricevuto dal Leader (`SCN-XXXX-...&lt;pubkey&gt;`).
            </p>
            <label className={styles.field}>
              <span className={styles.label}>Codice invito</span>
              <input
                type="text"
                className={styles.input}
                value={inviteDraft}
                onChange={(e) => setInviteDraft(e.target.value)}
                placeholder="SCN-XXXX-XXXX-XXXX-XXXX.PUBKEY"
                required
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Il tuo nickname</span>
              <input
                type="text"
                className={styles.input}
                value={nicknameDraft}
                onChange={(e) => setNicknameDraft(e.target.value)}
                maxLength={32}
                placeholder="Es. Giulia"
              />
            </label>
            <button type="submit" className="sc-btn-primary" disabled={joinRoom.isPending || !inviteDraft.trim()}>
              {joinRoom.isPending ? 'Accesso in corso…' : 'Entra in stanza'}
            </button>
          </form>
        </div>
      )}
    </div>
  );
}
```

## FILE: src/modules/watch-party/README.md
```markdown
# Module: `watch-party`

- **Owns:** Creazione/accesso stanze WatchParty MQTT cifrate, lista partecipanti, barra persistente sopra il player e bridge SSE per la sincronizzazione cross-app.
- **Routes:** `/watch-party`
- **Data deps:** `/api/v1/watchparty/*` (REST + SSE)
```

## FILE: src/modules/watch-party/stores/watchParty.store.ts
```typescript
import { create } from 'zustand';

export interface IWatchPartyUiState {
  nicknameDraft: string;
  inviteDraft: string;
  copiedInvite: boolean;
  syncStatusText: string;
  setNicknameDraft: (val: string) => void;
  setInviteDraft: (val: string) => void;
  setCopiedInvite: (val: boolean) => void;
  setSyncStatusText: (val: string) => void;
  reset: () => void;
}

const INITIAL_STATE = {
  nicknameDraft: 'Utente',
  inviteDraft: '',
  copiedInvite: false,
  syncStatusText: 'In sync',
};

export const useWatchPartyUiStore = create<IWatchPartyUiState>()((set) => ({
  ...INITIAL_STATE,
  setNicknameDraft: (nicknameDraft) => set({ nicknameDraft }),
  setInviteDraft: (inviteDraft) => set({ inviteDraft }),
  setCopiedInvite: (copiedInvite) => set({ copiedInvite }),
  setSyncStatusText: (syncStatusText) => set({ syncStatusText }),
  reset: () => set({ ...INITIAL_STATE }),
}));
```

## FILE: src/modules/watch-party/utils/deepLink.ts
```typescript
const CONTROL_AND_BIDI_RX = /[\u0000-\u001F\u007F\u200B-\u200F\u202A-\u202E\u2060-\u2069\uFEFF]/g;

// Whitelist rigorosa formato invito SCENA:
// SCN-<16..32 char Base32 con trattini>.<48..60 char Base32 Ed25519>[@broker | @custom:host[:porta]]
const SCENA_INVITE_WHITELIST_RX =
  /^SCN-[2-9A-HJ-NP-Z-]{16,40}\.[2-9A-HJ-NP-Z]{48,60}(?:@(?:[a-z0-9_-]{2,24}|custom:[a-z0-9.-]{1,120}(?::[1-9]\d{0,4})?))?$/;

export const MAX_INVITE_TOKEN_LENGTH = 240;
export const MAX_NICK_LENGTH = 32;

export function sanitizePlainNick(raw: string | null | undefined, fallback = 'Leader'): string {
  const clean = String(raw || '')
    .replace(CONTROL_AND_BIDI_RX, '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, MAX_NICK_LENGTH);
  return clean || fallback;
}

export function isValidScenaInviteToken(rawToken: string): boolean {
  const token = String(rawToken || '').trim();
  if (!token || token.length > MAX_INVITE_TOKEN_LENGTH) return false;
  if (!SCENA_INVITE_WHITELIST_RX.test(token)) return false;

  const [beforeAt, brokerHint = ''] = token.split('@');
  const [codePart] = beforeAt.split('.');
  const cleanCode = codePart.slice(4).replace(/-/g, '');
  if (cleanCode.length < 16 || cleanCode.length > 32) return false;

  if (brokerHint.startsWith('custom:')) {
    const rest = brokerHint.slice('custom:'.length);
    const colonIdx = rest.lastIndexOf(':');
    const host = colonIdx >= 0 ? rest.slice(0, colonIdx) : rest;
    const portStr = colonIdx >= 0 ? rest.slice(colonIdx + 1) : '';
    if (!host || host.includes('..') || host.startsWith('.') || host.endsWith('.')) return false;
    if (portStr) {
      const port = Number(portStr);
      if (!Number.isInteger(port) || port < 1 || port > 65535) return false;
    }
  }
  return true;
}

export interface ParsedWatchPartyDeepLink {
  invite: string;
  token: string;
  nick: string;
}

export function parseWatchPartyDeepLink(rawUrl: string): ParsedWatchPartyDeepLink | null {
  const s = String(rawUrl || '').trim();
  if (!s || s.length > 420) return null;

  let rest = '';
  if (s.toLowerCase().startsWith('scena://wp/')) {
    rest = s.slice('scena://wp/'.length);
  } else if (s.toLowerCase().startsWith('https://')) {
    const hashIdx = s.indexOf('#');
    if (hashIdx < 0) return null;
    rest = s.slice(hashIdx + 1);
  } else {
    return null;
  }

  const qIdx = rest.indexOf('?');
  const rawToken = (qIdx >= 0 ? rest.slice(0, qIdx) : rest).replace(/^\/+|\/+$/g, '');
  if (!isValidScenaInviteToken(rawToken)) return null;

  const params = new URLSearchParams(qIdx >= 0 ? rest.slice(qIdx + 1) : '');
  const nick = sanitizePlainNick(params.get('nick'), 'Leader');
  return {
    invite: `scena://wp/${rawToken}`,
    token: rawToken,
    nick,
  };
}

export function buildWatchPartyShareLink(
  inviteToken: string,
  leaderNick: string,
  linkBaseUrl?: string | null,
): string {
  const token = String(inviteToken || '').trim();
  const safeNick = sanitizePlainNick(leaderNick, 'Leader');
  const encodedNick = encodeURIComponent(safeNick);
  const base = String(linkBaseUrl || '').trim();
  if (base.startsWith('https://')) {
    const cleanBase = base.split('#')[0];
    return `${cleanBase}#${token}?nick=${encodedNick}`;
  }
  return `scena://wp/${token}?nick=${encodedNick}`;
}
```

## FILE: src/modules/watch-party/utils/moduleCheck.ts
```typescript
import { buildPlayerUrl } from '@/modules/player';
import type { IStoreOverview, IWatchPartyMedia, ScenaSource } from '@/shared/types/scena.types';
import { getSourceLabel } from '@/shared/utils/format';

export interface WatchPartyMediaCheck {
  status: 'ready' | 'missing_module' | 'upgrade_core';
  source: string;
  moduleName: string;
  title: string;
  reason: string;
  canInstallFromCatalog: boolean;
  playerUrl: string;
}

export function buildWatchPartyPlayerUrl(media: IWatchPartyMedia): string {
  const source = String(media.source || '') as ScenaSource;
  const mediaId = String(media.media_id || '');
  const extra = (media.extra || {}) as Record<string, unknown>;
  return buildPlayerUrl({
    source,
    mediaId,
    title: String(media.title || mediaId),
    slug: extra.slug ? String(extra.slug) : undefined,
    seasonNumber: extra.seasonNumber ? Number(extra.seasonNumber) : undefined,
    episodeId: extra.episodeId ? Number(extra.episodeId) : undefined,
    episodeNumber: extra.episodeNumber ? Number(extra.episodeNumber) : undefined,
    lang: extra.lang ? String(extra.lang) : undefined,
    sportType: extra.sportType ? Number(extra.sportType) : undefined,
    sportStreamIndex:
      extra.sportStreamIndex !== undefined ? Number(extra.sportStreamIndex) : undefined,
    vodId: extra.vodId ? String(extra.vodId) : undefined,
    coverUrl: extra.coverUrl ? String(extra.coverUrl) : undefined,
    startPosSec: Math.floor(Number(media.pos_ms || 0) / 1000),
    startPaused: Boolean(media.paused),
  });
}

export function checkWatchPartyMediaAccess(
  media: IWatchPartyMedia,
  overview: IStoreOverview | null | undefined,
): WatchPartyMediaCheck {
  const source = String(media.source || '').trim().toLowerCase();
  const title = String(media.title || media.media_id || source);
  const playerUrl = buildWatchPartyPlayerUrl(media);
  const localProto = Number(overview?.watchparty_protocol ?? 1);
  const remoteProto = Number(media.watchparty_protocol ?? 1);

  const installedMod = overview?.installed?.find((m) => m.id === source);
  const catalogMod = [...(overview?.discover || []), ...(overview?.updates || [])].find((c) => c.id === source);
  const moduleName = installedMod?.name || catalogMod?.name || getSourceLabel(source as ScenaSource);

  if (remoteProto > localProto) {
    return {
      status: 'upgrade_core',
      source,
      moduleName,
      title,
      reason: `Il Leader sta usando una versione più recente di SCENA (protocollo Watch Party v${remoteProto}). Aggiorna SCENA per guardare insieme.`,
      canInstallFromCatalog: false,
      playerUrl,
    };
  }

  if (installedMod) {
    return {
      status: 'ready',
      source,
      moduleName,
      title,
      reason: '',
      canInstallFromCatalog: false,
      playerUrl,
    };
  }

  if (catalogMod && !catalogMod.core_compatible) {
    return {
      status: 'upgrade_core',
      source,
      moduleName,
      title,
      reason:
        catalogMod.core_requirement_message ||
        `Aggiorna SCENA per installare il modulo ${moduleName}.`,
      canInstallFromCatalog: false,
      playerUrl,
    };
  }

  return {
    status: 'missing_module',
    source,
    moduleName,
    title,
    reason: `Installa il modulo ${moduleName} per guardare`,
    canInstallFromCatalog: Boolean(catalogMod),
    playerUrl,
  };
}
```

## FILE: src/modules/youtube/components/YouTubeAuthModal.tsx
```tsx
import { useEffect, useState } from 'react';
import { Check, Copy, ExternalLink, KeyRound, RefreshCw, ShieldCheck, X } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IYouTubeDeviceAuthStart } from '@/shared/types/scena.types';
import { youtubeKeys } from '../hooks/youtubeKeys';

interface IYouTubeAuthModalProps {
  open: boolean;
  onClose: () => void;
  onSuccess?: () => void;
  reason?: string;
}

export function YouTubeAuthModal({ open, onClose, onSuccess, reason }: IYouTubeAuthModalProps) {
  const queryClient = useQueryClient();
  const [flow, setFlow] = useState<IYouTubeDeviceAuthStart | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);

  const startFlow = async () => {
    setLoading(true);
    setError('');
    setCopied(false);
    setFlow(null);
    try {
      const res = await scenaClient.startYouTubeDeviceAuth();
      setFlow(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Impossibile generare il codice YouTube.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) {
      setFlow(null);
      setError('');
      setCopied(false);
      return;
    }
    void startFlow();
  }, [open]);

  useEffect(() => {
    if (!open || !flow?.user_code) return;
    const intervalMs = Math.max(3500, (flow.interval || 5) * 1000);
    const timer = window.setInterval(async () => {
      try {
        const res = await scenaClient.pollYouTubeDeviceAuth();
        if (res.status === 'authorized') {
          window.clearInterval(timer);
          queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
          onSuccess?.();
          onClose();
        } else if (res.status === 'expired') {
          window.clearInterval(timer);
          setFlow(null);
          setError('Codice scaduto. Genera un nuovo codice.');
        } else if (res.status === 'error') {
          window.clearInterval(timer);
          setFlow(null);
          setError(res.message || 'Errore durante l’autenticazione YouTube.');
        }
      } catch {
        // Continua polling fino alla scadenza
      }
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [open, flow, queryClient, onClose, onSuccess]);

  if (!open) return null;

  const handleCopyAndOpen = async () => {
    if (!flow) return;
    try {
      if (window.scena?.copyText) {
        await window.scena.copyText(flow.user_code);
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(flow.user_code);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // ignora
    }
    const targetUrl = flow.verification_url || 'https://www.google.com/device';
    if (window.scena?.openExternal) {
      await window.scena.openExternal(targetUrl);
    } else {
      window.open(targetUrl, '_blank', 'noopener,noreferrer');
    }
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        backgroundColor: 'rgba(0,0,0,0.68)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 90,
        padding: 16,
      }}
      onClick={onClose}
      role="presentation"
    >
      <div
        className="ft-card"
        style={{ width: '100%', maxWidth: 460, display: 'flex', flexDirection: 'column', gap: 14 }}
        role="dialog"
        aria-modal="true"
        aria-label="Accedi a YouTube con codice dispositivo"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={18} style={{ color: 'var(--accent-fg)' }} />
            <h2>Accesso YouTube con codice</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Chiudi"
            style={{ background: 'transparent', border: 'none', color: 'var(--tertiary-text-color)', cursor: 'pointer' }}
          >
            <X size={16} />
          </button>
        </div>

        <p style={{ fontSize: 13, color: 'var(--secondary-text-color)', lineHeight: 1.45 }}>
          {reason ||
            'Collega il tuo account YouTube tramite codice dispositivo (stile Twixy) per sbloccare video con limiti di età (+18) e rimuovere i filtri di ricerca.'}
        </p>

        {loading ? (
          <div style={{ padding: '20px 0', textAlign: 'center', color: 'var(--secondary-text-color)', fontSize: 13 }}>
            Generazione codice dispositivo YouTube…
          </div>
        ) : flow ? (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 12,
              padding: 16,
              borderRadius: 8,
              backgroundColor: 'var(--search-bar-color)',
              border: '1px solid var(--border-subtle-color)',
            }}
          >
            <span style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
              1. Inserisci questo codice su <strong>{flow.verification_url.replace(/^https?:\/\//, '')}</strong>
            </span>
            <div
              style={{
                fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
                fontSize: 26,
                fontWeight: 700,
                letterSpacing: '0.12em',
                color: 'var(--primary-text-color)',
                padding: '8px 16px',
                borderRadius: 6,
                backgroundColor: 'var(--card-bg-color)',
                border: '1px solid var(--border-subtle-color)',
                userSelect: 'all',
              }}
            >
              {flow.user_code}
            </div>
            <button type="button" className="sc-btn-primary" onClick={handleCopyAndOpen} style={{ width: '100%', justifyContent: 'center' }}>
              {copied ? <Check size={14} /> : <Copy size={14} />}
              {copied ? 'Codice copiato! Apro google.com/device…' : 'Copia codice e apri google.com/device'}
              <ExternalLink size={13} />
            </button>
            <span style={{ fontSize: 11, color: 'var(--tertiary-text-color)', display: 'flex', alignItems: 'center', gap: 6 }}>
              <ShieldCheck size={13} />
              In attesa di conferma dal browser… questa finestra si chiuderà automaticamente.
            </span>
          </div>
        ) : null}

        {error ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <p style={{ fontSize: 12, color: '#ff6b6b' }}>{error}</p>
            <button type="button" className="sc-btn-secondary" onClick={startFlow}>
              <RefreshCw size={13} />
              Genera nuovo codice
            </button>
          </div>
        ) : null}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="sc-btn-secondary" onClick={onClose}>
            Annulla
          </button>
        </div>
      </div>
    </div>
  );
}
```

## FILE: src/modules/youtube/hooks/useYouTube.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  IYouTubeChannelSummary,
  IYouTubeFreeTubeSettings,
  IYouTubeVideo,
  YouTubeContentTab,
} from '@/shared/types/scena.types';
import { youtubeKeys } from './youtubeKeys';

export function useYouTubeState() {
  return useQuery({
    queryKey: youtubeKeys.state(),
    queryFn: () => scenaClient.getYouTubeState(),
    staleTime: 30_000,
  });
}

export function useYouTubeFeed(
  query: string,
  tab: YouTubeContentTab = 'videos',
  enabled = true,
  region = 'IT'
) {
  const q = query.trim();
  return useQuery({
    queryKey: q ? youtubeKeys.search(q, tab) : youtubeKeys.home(tab, region),
    queryFn: () => (q ? scenaClient.searchYouTube(q, tab) : scenaClient.getYouTubeHome(tab)),
    enabled,
    staleTime: 120_000,
  });
}

export function useYouTubeSubscriptionsFeed(tab: YouTubeContentTab, hasSubscriptions: boolean, enabled = true) {
  return useQuery({
    queryKey: youtubeKeys.subsFeed(tab),
    queryFn: () => scenaClient.getYouTubeSubscriptionsFeed(tab, false),
    enabled: enabled && hasSubscriptions,
    staleTime: 120_000,
  });
}

export function useYouTubeChannel(channelId: string, tab: YouTubeContentTab, enabled = true) {
  return useQuery({
    queryKey: youtubeKeys.channel(channelId, tab),
    queryFn: () => scenaClient.getYouTubeChannel(channelId, tab),
    enabled: enabled && Boolean(channelId),
    staleTime: 120_000,
  });
}

export function useYouTubeChannelSearch(query: string, enabled = true) {
  const q = query.trim();
  return useQuery({
    queryKey: youtubeKeys.search(q, 'channels'),
    queryFn: () => scenaClient.searchYouTube(q, 'channels'),
    enabled: enabled && Boolean(q),
    staleTime: 120_000,
  });
}

export function useYouTubeMutations() {
  const queryClient = useQueryClient();
  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: youtubeKeys.state() });
  };

  const toggleSubscription = useMutation({
    mutationFn: (channel: IYouTubeChannelSummary) => scenaClient.toggleYouTubeSubscription(channel),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const createPlaylist = useMutation({
    mutationFn: (name: string) => scenaClient.createYouTubePlaylist(name),
    onSuccess: invalidateAll,
  });

  const deletePlaylist = useMutation({
    mutationFn: (id: string) => scenaClient.deleteYouTubePlaylist(id),
    onSuccess: invalidateAll,
  });

  const togglePlaylistVideo = useMutation({
    mutationFn: (vars: { playlistId: string; video: IYouTubeVideo }) =>
      scenaClient.toggleYouTubePlaylistVideo(vars.playlistId, vars.video),
    onSuccess: invalidateAll,
  });

  const clearHistory = useMutation({
    mutationFn: (videoId?: string) => scenaClient.clearYouTubeHistory(videoId || ''),
    onSuccess: invalidateAll,
  });

  const updateSettings = useMutation({
    mutationFn: (patch: Partial<IYouTubeFreeTubeSettings>) => scenaClient.updateYouTubeSettings(patch),
    onSuccess: (_data, vars) => {
      invalidateAll();
      if (vars && ('region' in vars || 'lang' in vars)) {
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'home'] });
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
      }
    },
  });

  const logoutYouTube = useMutation({
    mutationFn: () => scenaClient.logoutYouTubeAuth(),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'home'] });
    },
  });

  const importFreeTube = useMutation({
    mutationFn: () => scenaClient.importFromFreeTube(),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  return {
    toggleSubscription,
    createPlaylist,
    deletePlaylist,
    togglePlaylistVideo,
    clearHistory,
    updateSettings,
    logoutYouTube,
    importFreeTube,
  };
}
```

## FILE: src/modules/youtube/hooks/youtubeKeys.ts
```typescript
export const youtubeKeys = {
  all: ['youtube'] as const,
  state: () => [...youtubeKeys.all, 'state'] as const,
  home: (tab: string, region = 'IT') => [...youtubeKeys.all, 'home', tab, region] as const,
  subsFeed: (tab: string) => [...youtubeKeys.all, 'subs-feed', tab] as const,
  channel: (channelId: string, tab: string) => [...youtubeKeys.all, 'channel', channelId, tab] as const,
  search: (query: string, tab: string) => [...youtubeKeys.all, 'search', query, tab] as const,
} as const;
```

## FILE: src/modules/youtube/index.ts
```typescript
export { YouTubePage } from './pages/youtube-feed';
export { YouTubeAuthModal } from './components/YouTubeAuthModal';
export { youtubeKeys } from './hooks/youtubeKeys';
export { useYouTubeFeed } from './hooks/useYouTube';
```

## FILE: src/modules/youtube/pages/youtube-feed/index.ts
```typescript
export { YouTubePage } from './youtube-feed';
```

## FILE: src/modules/youtube/pages/youtube-feed/README.md
```markdown
# Page: `youtube-feed`

- **Route:** `/youtube`
- **Deps:** `useYouTubeFeed`, `useBookmarks`, `useBookmarkMutations`, `buildPlayerUrl`
```

## FILE: src/modules/youtube/pages/youtube-feed/youtube-feed.module.css
```css
.layout {
  display: flex;
  gap: 16px;
  width: 100%;
  min-height: 100%;
  align-items: flex-start;
}

.ytSidebar {
  width: 196px;
  flex-shrink: 0;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  position: sticky;
  top: 0;
}

.ytNavTitle {
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--tertiary-text-color);
  padding: 6px 8px 4px;
}

.ytNavBtn {
  height: 36px;
  padding: 0 10px;
  border-radius: 6px;
  border: none;
  background: transparent;
  color: var(--secondary-text-color);
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: 13px;
  font-weight: 500;
  text-align: left;
}

.ytNavBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.ytNavBtnActive {
  background-color: var(--side-nav-active-color);
  color: var(--primary-text-color);
  border-left: 3px solid var(--accent-fg);
}

.ytNavCount {
  margin-left: auto;
  font-size: 11px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.headerRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.topTabs {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
  padding: 3px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
}

.topTabBtn {
  height: 32px;
  padding: 0 12px;
  border-radius: 4px;
  border: none;
  background: transparent;
  color: var(--secondary-text-color);
  font-size: 13px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.topTabBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.topTabBtnActive {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.filterControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.select {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(268px, 1fr));
  gap: 14px;
}

.videoCardWrap {
  position: relative;
  display: flex;
  flex-direction: column;
}

.cardQuickRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 4px;
  padding: 0 2px;
}

.authorLink {
  border: none;
  background: transparent;
  padding: 0;
  color: var(--accent-fg);
  font-size: 12px;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.authorLink:hover {
  text-decoration: underline;
}

.miniAction {
  height: 24px;
  padding: 0 7px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.miniAction:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.channelsGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}

.channelCard {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
}

.channelAvatar {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  object-fit: cover;
  background-color: var(--search-bar-color);
  flex-shrink: 0;
}

.channelAvatarBtn {
  border: none;
  padding: 0;
  background: transparent;
  border-radius: 50%;
  cursor: pointer;
  display: inline-flex;
  flex-shrink: 0;
}

.channelAvatarLg {
  width: 64px;
  height: 64px;
  border-radius: 50%;
  object-fit: cover;
  background-color: var(--search-bar-color);
  flex-shrink: 0;
}

.channelDesc {
  font-size: 13px;
  line-height: 1.45;
  color: var(--secondary-text-color);
  white-space: pre-line;
  margin-top: 4px;
}

.searchChannelsBlock {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sectionHeading {
  font-size: 14px;
  font-weight: 600;
  color: var(--secondary-text-color);
}

.channelInfo {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.channelNameBtn {
  border: none;
  background: transparent;
  padding: 0;
  text-align: left;
  font-size: 14px;
  font-weight: 600;
  color: var(--primary-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.channelNameBtn:hover {
  color: var(--accent-fg);
}

.channelBanner {
  width: 100%;
  height: 120px;
  object-fit: cover;
  border-radius: 6px;
}

.channelHero {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.postsList {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 760px;
}

.postCard {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.postHeader {
  display: flex;
  align-items: center;
  gap: 10px;
}

.postAvatar {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  object-fit: cover;
}

.postText {
  font-size: 14px;
  line-height: 1.5;
  white-space: pre-wrap;
  color: var(--primary-text-color);
}

.postImg {
  max-width: 100%;
  max-height: 380px;
  object-fit: contain;
  border-radius: 6px;
  align-self: flex-start;
}

.settingsGrid {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 680px;
}

.settingRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 0;
  border-bottom: 1px solid var(--border-subtle-color);
}

.input {
  height: 34px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 13px;
}

.dim {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

@media (max-width: 820px) {
  .layout {
    flex-direction: column;
  }
  .ytSidebar {
    width: 100%;
    position: static;
    flex-direction: row;
    flex-wrap: wrap;
  }
}
```

## FILE: src/modules/youtube/pages/youtube-feed/youtube-feed.tsx
```tsx
import { type FormEvent, useEffect, useMemo, useState } from 'react';
import {
  ArrowLeft,
  Bell,
  BellOff,
  Clock,
  Download,
  Film,
  Flame,
  KeyRound,
  ListVideo,
  LogOut,
  MessageSquare,
  Plus,
  Radio,
  Search,
  Settings,
  Trash2,
  Tv,
  Users,
  Video,
} from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { useWatchHistory, useWatchHistoryMutations } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import { formatDuration } from '@/shared/utils/format';
import type {
  IYouTubeChannelSummary,
  IYouTubePost,
  IYouTubeVideo,
  YouTubeContentTab,
  YouTubeSidebarSection,
} from '@/shared/types/scena.types';
import {
  useYouTubeChannel,
  useYouTubeChannelSearch,
  useYouTubeFeed,
  useYouTubeMutations,
  useYouTubeState,
  useYouTubeSubscriptionsFeed,
} from '../../hooks/useYouTube';
import { YouTubeAuthModal } from '../../components/YouTubeAuthModal';
import styles from './youtube-feed.module.css';

const TOP_TABS: Array<{ id: YouTubeContentTab; label: string; icon: typeof Video }> = [
  { id: 'videos', label: 'Video', icon: Video },
  { id: 'shorts', label: 'Video brevi', icon: Film },
  { id: 'live', label: 'Dal vivo', icon: Radio },
  { id: 'posts', label: 'Post', icon: MessageSquare },
];

type SubsViewMode = 'channels' | 'feed';

export function YouTubePage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  // FreeTube: Tendenze in alto come homepage predefinita; Iscrizioni apre su Ultimi video
  const [section, setSection] = useState<YouTubeSidebarSection>('trending');
  const [subsViewMode, setSubsViewMode] = useState<SubsViewMode>('feed');
  const [contentTab, setContentTab] = useState<YouTubeContentTab>('videos');
  const [activeChannelId, setActiveChannelId] = useState('');
  const [showFullChannelDesc, setShowFullChannelDesc] = useState(false);
  const [channelQueryInput, setChannelQueryInput] = useState('');
  const [channelSearchCommitted, setChannelSearchCommitted] = useState('');
  const [selectedPlaylistId, setSelectedPlaylistId] = useState('');
  const [newPlaylistName, setNewPlaylistName] = useState('');
  const [historyFilter, setHistoryFilter] = useState('');
  const [importNotice, setImportNotice] = useState('');
  const [ytAuthModalOpen, setYtAuthModalOpen] = useState(false);

  // Supporta navigazione diretta a un profilo canale via /youtube?channel=<id> (es. dal Player)
  useEffect(() => {
    const chParam = (searchParams.get('channel') || '').trim();
    if (chParam) {
      setActiveChannelId(chParam);
      setContentTab('videos');
      setShowFullChannelDesc(false);
    }
  }, [searchParams]);

  // Quando parte una nuova ricerca globale dalla barra in alto, chiudi il profilo canale per mostrare i risultati
  useEffect(() => {
    if (committedSearch) {
      setActiveChannelId('');
    }
  }, [committedSearch]);

  const stateQuery = useYouTubeState();
  const ytState = stateQuery.data;
  const subscriptions = ytState?.subscriptions || [];
  const playlists = ytState?.playlists || [];
  const history = ytState?.history || [];
  const ytSettings = ytState?.settings;
  const ytAuth = ytState?.auth;
  const isYtAuthenticated = Boolean(ytAuth?.authenticated);

  const isGlobalSearching = Boolean(committedSearch);
  const hasSubs = subscriptions.length > 0;

  const visibleTopTabs = useMemo(
    () =>
      TOP_TABS.filter((t) => {
        if (t.id === 'shorts' && ytSettings?.hideShorts) return false;
        if (t.id === 'live' && ytSettings?.hideLive) return false;
        if (t.id === 'posts' && ytSettings?.hidePosts) return false;
        return true;
      }),
    [ytSettings?.hideShorts, ytSettings?.hideLive, ytSettings?.hidePosts]
  );

  const homeOrSearchQuery = useYouTubeFeed(
    committedSearch,
    contentTab,
    isGlobalSearching || (!activeChannelId && section === 'trending'),
    ytSettings?.region || 'IT'
  );
  const subsFeedQuery = useYouTubeSubscriptionsFeed(
    contentTab,
    hasSubs,
    !isGlobalSearching && !activeChannelId && section === 'subscriptions' && subsViewMode === 'feed'
  );
  const channelQuery = useYouTubeChannel(activeChannelId, contentTab, Boolean(activeChannelId));
  const channelSearchQuery = useYouTubeChannelSearch(
    channelSearchCommitted,
    !activeChannelId && section === 'subscriptions' && Boolean(channelSearchCommitted)
  );

  const {
    toggleSubscription,
    createPlaylist,
    deletePlaylist,
    togglePlaylistVideo,
    clearHistory,
    updateSettings,
    logoutYouTube,
    importFreeTube,
  } = useYouTubeMutations();

  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const { data: ytBackendHistory } = useWatchHistory('youtube');
  const { remove: removeBackendHistory, clear: clearBackendHistory } = useWatchHistoryMutations();
  const ytProgressById = useMemo(() => {
    const map = new Map<string, { progress_sec: number; duration_sec: number }>();
    for (const item of ytBackendHistory?.items || []) {
      if (item.media_id) {
        map.set(item.media_id, {
          progress_sec: Number(item.progress_sec || 0),
          duration_sec: Number(item.duration_sec || 0),
        });
      }
    }
    return map;
  }, [ytBackendHistory?.items]);
  const savedBookmarkIds = new Set((bookmarksData?.items || []).map((b) => b.id));
  const subscribedIds = useMemo(() => new Set(subscriptions.map((s) => s.id)), [subscriptions]);

  const activePlaylist = useMemo(
    () => playlists.find((p) => p.id === selectedPlaylistId) || playlists[0] || null,
    [playlists, selectedPlaylistId]
  );

  const handleOpenVideo = (video: IYouTubeVideo, fromHistory = false) => {
    const saved = ytProgressById.get(video.id);
    const savedSec = saved?.progress_sec || video.progress_sec || 0;
    navigate(
      buildPlayerUrl({
        source: 'youtube',
        mediaId: video.id,
        title: video.title,
        subtitle: video.author,
        coverUrl: video.thumbnail_url,
        startPosSec: fromHistory && savedSec > 5 ? savedSec : undefined,
      })
    );
  };

  const handleToggleBookmark = (video: IYouTubeVideo) => {
    const id = `youtube:${video.id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'youtube',
        media_id: video.id,
        title: video.title,
        aspect: '16:9',
        cover_url: video.thumbnail_url,
        category: 'saved',
      });
    }
  };

  const openChannelView = (channelIdOrName: string) => {
    const target = String(channelIdOrName || '').trim();
    if (!target) return;
    setActiveChannelId(target);
    setContentTab('videos');
    setShowFullChannelDesc(false);
    if (searchParams.has('channel')) {
      const next = new URLSearchParams(searchParams);
      next.delete('channel');
      setSearchParams(next, { replace: true });
    }
  };

  const closeChannelView = () => {
    setActiveChannelId('');
    setShowFullChannelDesc(false);
    if (searchParams.has('channel')) {
      const next = new URLSearchParams(searchParams);
      next.delete('channel');
      setSearchParams(next, { replace: true });
    }
  };

  const handleImportFreeTube = () => {
    setImportNotice('');
    importFreeTube.mutate(undefined, {
      onSuccess: (res) => {
        setImportNotice(
          `Importati da FreeTube: ${res.imported.subscriptions} iscrizioni, ${res.imported.playlists} playlist, ${res.imported.history} elementi cronologia.`
        );
      },
      onError: (err) => {
        setImportNotice(err instanceof Error ? err.message : 'Impossibile importare da FreeTube.');
      },
    });
  };

  const handleCreatePlaylist = (e: FormEvent) => {
    e.preventDefault();
    const nm = newPlaylistName.trim();
    if (!nm) return;
    createPlaylist.mutate(nm, {
      onSuccess: (res) => {
        setNewPlaylistName('');
        setSelectedPlaylistId(res.playlist.id);
      },
    });
  };

  const renderPostsList = (posts: IYouTubePost[]) => {
    if (posts.length === 0) {
      return (
        <ErrorCard
          variant="empty"
          title="Nessun post della community trovato"
          detail="I post vengono caricati dai canali a cui sei iscritto o dal canale aperto."
          primaryLabel="Vai alle Iscrizioni"
          onPrimary={() => {
            closeChannelView();
            setSection('subscriptions');
          }}
        />
      );
    }
    return (
      <div className={styles.postsList}>
        {posts.map((p) => (
          <article key={p.id} className={`ft-card ${styles.postCard}`}>
            <div className={styles.postHeader}>
              {p.avatar_url ? <img className={styles.postAvatar} src={p.avatar_url} alt={p.author} /> : null}
              <div>
                <button
                  type="button"
                  className={styles.channelNameBtn}
                  onClick={() => openChannelView(p.author_id || p.author)}
                >
                  {p.author}
                </button>
                <p className={styles.dim}>
                  {p.published_text}
                  {p.likes_text ? ` · 👍 ${p.likes_text}` : ''}
                </p>
              </div>
            </div>
            {p.text ? <p className={styles.postText}>{p.text}</p> : null}
            {p.image_url ? <img className={styles.postImg} src={p.image_url} alt="" loading="lazy" /> : null}
          </article>
        ))}
      </div>
    );
  };

  const renderVideoGrid = (videos: IYouTubeVideo[], playlistContextId?: string, isHistoryList = false) => {
    const targetPl = playlists[0];
    return (
      <div className={styles.grid}>
        {videos.map((video) => {
          const savedProg = ytProgressById.get(video.id);
          const savedSec = savedProg?.progress_sec || video.progress_sec || 0;
          const metaParts = [
            isHistoryList && savedSec > 5 ? `Riprendi da ${formatDuration(savedSec)}` : '',
            video.views_text,
            video.published_text,
          ].filter(Boolean);
          const inWatchLater = Boolean(targetPl?.videos.some((v) => v.id === video.id));
          const channelTarget = video.author_id || video.author;
          return (
            <div key={video.id} className={styles.videoCardWrap}>
              <MediaCard
                title={video.title}
                subtitle={video.author}
                meta={metaParts.join(' · ')}
                thumbnailUrl={video.thumbnail_url}
                badgeText={video.duration_text}
                isLive={video.is_live}
                isBookmarked={savedBookmarkIds.has(`youtube:${video.id}`)}
                onOpen={() => handleOpenVideo(video, isHistoryList)}
                onToggleBookmark={() => handleToggleBookmark(video)}
              />
              <div className={styles.cardQuickRow}>
                {channelTarget ? (
                  <button
                    type="button"
                    className={styles.authorLink}
                    onClick={() => openChannelView(channelTarget)}
                    title={`Apri profilo YouTube di ${video.author || channelTarget}`}
                  >
                    {video.author || 'Apri canale'}
                  </button>
                ) : (
                  <span className={styles.dim}>YouTube</span>
                )}
                <div style={{ display: 'flex', gap: 4 }}>
                  {playlistContextId ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => togglePlaylistVideo.mutate({ playlistId: playlistContextId, video })}
                      title="Rimuovi dalla playlist"
                    >
                      <Trash2 size={11} />
                    </button>
                  ) : isHistoryList ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => {
                        clearHistory.mutate(video.id);
                        removeBackendHistory.mutate(`youtube:${video.id}`);
                      }}
                      title="Rimuovi dalla cronologia"
                    >
                      <Trash2 size={11} />
                    </button>
                  ) : targetPl ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => togglePlaylistVideo.mutate({ playlistId: targetPl.id, video })}
                      title={inWatchLater ? `Rimuovi da ${targetPl.name}` : `Aggiungi a ${targetPl.name}`}
                    >
                      <ListVideo size={11} />
                      {inWatchLater ? 'In playlist' : '+ Playlist'}
                    </button>
                  ) : null}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    );
  };

  const renderTopTabsBar = () => (
    <div className={styles.topTabs} role="tablist" aria-label="Tipo contenuti YouTube">
      {visibleTopTabs.map((tab) => {
        const Icon = tab.icon;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={contentTab === tab.id}
            className={`${styles.topTabBtn} ${contentTab === tab.id ? styles.topTabBtnActive : ''}`}
            onClick={() => setContentTab(tab.id)}
          >
            <Icon size={14} />
            <span>{tab.label}</span>
          </button>
        );
      })}
    </div>
  );

  const renderChannelCard = (ch: IYouTubeChannelSummary) => {
    const isSub = subscribedIds.has(ch.id);
    const metaLine = [ch.handle, ch.subscribers_text].filter(Boolean).join(' · ');
    return (
      <article key={ch.id} className={`ft-card ${styles.channelCard}`}>
        <button
          type="button"
          className={styles.channelAvatarBtn}
          onClick={() => openChannelView(ch.id || ch.name)}
          aria-label={`Apri canale ${ch.name}`}
        >
          {ch.avatar_url ? (
            <img className={styles.channelAvatar} src={ch.avatar_url} alt={ch.name} loading="lazy" />
          ) : (
            <div className={styles.channelAvatar} />
          )}
        </button>
        <div className={styles.channelInfo}>
          <button
            type="button"
            className={styles.channelNameBtn}
            onClick={() => openChannelView(ch.id || ch.name)}
          >
            {ch.name}
          </button>
          {metaLine ? <span className={styles.dim}>{metaLine}</span> : null}
          {ch.description ? (
            <span className={styles.dim} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {ch.description}
            </span>
          ) : null}
        </div>
        <button
          type="button"
          className={isSub ? 'sc-btn-secondary' : 'sc-btn-primary'}
          style={{ height: 30, padding: '0 10px', fontSize: 12 }}
          onClick={() => toggleSubscription.mutate(ch)}
        >
          {isSub ? <BellOff size={13} /> : <Bell size={13} />}
          {isSub ? 'Iscritto' : 'Iscriviti'}
        </button>
      </article>
    );
  };

  // Sidebar esatta stile FreeTube: Tendenze in alto (homepage), Iscrizioni, Playlist, Cronologia, Impostazioni
  const navItems: Array<{ id: YouTubeSidebarSection; label: string; icon: typeof Flame; count?: number }> = [
    { id: 'trending', label: 'Tendenze', icon: Flame },
    { id: 'subscriptions', label: 'Iscrizioni', icon: Tv, count: subscriptions.length },
    { id: 'playlists', label: 'Playlist', icon: ListVideo, count: playlists.length },
    { id: 'history', label: 'Cronologia', icon: Clock, count: history.length },
    { id: 'settings', label: 'Impostazioni', icon: Settings },
  ];

  const feedVideos = homeOrSearchQuery.data?.videos || [];
  const feedPosts = homeOrSearchQuery.data?.posts || [];
  const searchChannels =
    isGlobalSearching && 'channels' in (homeOrSearchQuery.data || {})
      ? (homeOrSearchQuery.data as { channels?: IYouTubeChannelSummary[] }).channels || []
      : [];

  const filteredHistory = useMemo(() => {
    const q = historyFilter.trim().toLowerCase();
    if (!q) return history;
    return history.filter((v) => v.title.toLowerCase().includes(q) || v.author.toLowerCase().includes(q));
  }, [history, historyFilter]);

  const channelMetaParts = useMemo(() => {
    const ch = channelQuery.data?.channel;
    if (!ch) return [];
    return [ch.handle, ch.subscribers_text, ch.video_count_text].filter(Boolean);
  }, [channelQuery.data?.channel]);

  return (
    <div className={styles.layout}>
      {/* Sidebar stile FreeTube: Tendenze, Iscrizioni, Playlist, Cronologia, Impostazioni */}
      <aside className={styles.ytSidebar} aria-label="Menu YouTube FreeTube">
        <span className={styles.ytNavTitle}>FreeTube</span>
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = !activeChannelId && !isGlobalSearching && section === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`${styles.ytNavBtn} ${active ? styles.ytNavBtnActive : ''}`}
              onClick={() => {
                closeChannelView();
                if (isGlobalSearching) clearSearch();
                if (item.id === 'subscriptions') setSubsViewMode('feed');
                setSection(item.id);
              }}
            >
              <Icon size={16} />
              <span>{item.label}</span>
              {typeof item.count === 'number' && item.count > 0 ? (
                <span className={styles.ytNavCount}>{item.count}</span>
              ) : null}
            </button>
          );
        })}

        <div style={{ marginTop: 'auto', paddingTop: 12, borderTop: '1px solid var(--border-subtle-color)', display: 'flex', flexDirection: 'column', gap: 6 }}>
          {isYtAuthenticated ? (
            <>
              <div style={{ fontSize: 12, color: 'var(--secondary-text-color)', padding: '0 6px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {ytAuth?.account_name || 'Account YouTube'}
              </div>
              <button
                type="button"
                className={styles.ytNavBtn}
                onClick={() => logoutYouTube.mutate()}
                title="Disconnetti account YouTube"
              >
                <LogOut size={15} />
                <span>Disconnetti</span>
              </button>
            </>
          ) : (
            <button
              type="button"
              className={styles.ytNavBtn}
              onClick={() => setYtAuthModalOpen(true)}
              title="Accedi con codice dispositivo (sblocca video +18)"
            >
              <KeyRound size={15} />
              <span>Accedi (+18)</span>
            </button>
          )}
        </div>
      </aside>

      <div className={styles.main}>
        {/* Vista Profilo Canale stile FreeTube (Banner, Avatar, Handle, Iscritti, Bio, Video | Video brevi | Dal vivo | Post) */}
        {activeChannelId ? (
          <>
            <div className={styles.headerRow}>
              <button
                type="button"
                className="sc-btn-secondary"
                onClick={closeChannelView}
              >
                <ArrowLeft size={14} />
                Torna indietro
              </button>
              {renderTopTabsBar()}
            </div>

            {channelQuery.isLoading ? (
              <SkeletonGrid variant="video" count={8} />
            ) : channelQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare il profilo canale"
                detail={channelQuery.error instanceof Error ? channelQuery.error.message : 'Errore YouTube.'}
                primaryLabel="Riprova"
                onPrimary={() => channelQuery.refetch()}
              />
            ) : channelQuery.data ? (
              <>
                <section className="ft-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {channelQuery.data.channel.banner_url ? (
                    <img className={styles.channelBanner} src={channelQuery.data.channel.banner_url} alt="" />
                  ) : null}
                  <div className={styles.channelHero}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 14, minWidth: 0 }}>
                      {channelQuery.data.channel.avatar_url ? (
                        <img
                          className={styles.channelAvatarLg}
                          src={channelQuery.data.channel.avatar_url}
                          alt={channelQuery.data.channel.name}
                        />
                      ) : (
                        <div className={styles.channelAvatarLg} />
                      )}
                      <div style={{ minWidth: 0 }}>
                        <h1>{channelQuery.data.channel.name}</h1>
                        {channelMetaParts.length > 0 ? (
                          <p className={styles.dim}>{channelMetaParts.join(' · ')}</p>
                        ) : null}
                      </div>
                    </div>
                    <button
                      type="button"
                      className={subscribedIds.has(channelQuery.data.channel.id) ? 'sc-btn-secondary' : 'sc-btn-primary'}
                      onClick={() => toggleSubscription.mutate(channelQuery.data.channel)}
                    >
                      {subscribedIds.has(channelQuery.data.channel.id) ? <BellOff size={14} /> : <Bell size={14} />}
                      {subscribedIds.has(channelQuery.data.channel.id) ? 'Annulla iscrizione' : 'Iscriviti'}
                    </button>
                  </div>
                  {channelQuery.data.channel.description ? (
                    <p className={styles.channelDesc}>
                      {showFullChannelDesc || channelQuery.data.channel.description.length <= 220
                        ? channelQuery.data.channel.description
                        : `${channelQuery.data.channel.description.slice(0, 220)}…`}
                      {channelQuery.data.channel.description.length > 220 ? (
                        <button
                          type="button"
                          className="sc-btn-link"
                          style={{ marginLeft: 6 }}
                          onClick={() => setShowFullChannelDesc((v) => !v)}
                        >
                          {showFullChannelDesc ? 'Mostra meno' : 'Mostra tutto'}
                        </button>
                      ) : null}
                    </p>
                  ) : null}
                </section>

                {contentTab === 'posts'
                  ? renderPostsList(channelQuery.data.posts || [])
                  : (channelQuery.data.videos || []).length === 0 ? (
                      <ErrorCard
                        variant="empty"
                        title="Nessun contenuto in questa scheda"
                        detail="Questo canale non ha contenuti in questa sezione. Prova un'altra scheda (Video, Video brevi, Dal vivo, Post)."
                        primaryLabel="Vai a Video"
                        onPrimary={() => setContentTab('videos')}
                      />
                    ) : (
                      renderVideoGrid(channelQuery.data.videos)
                    )}
              </>
            ) : null}
          </>
        ) : isGlobalSearching || section === 'trending' ? (
          /* Homepage Tendenze & Ricerca globale (con risultati Canali + Video stile FreeTube) */
          <>
            <div className={styles.headerRow}>
              <div>
                <h1>
                  {isGlobalSearching ? `YouTube · «${committedSearch}»` : 'Tendenze'}
                </h1>
                {!isGlobalSearching ? (
                  <p className={styles.dim}>
                    Homepage YouTube · Clicca il nome di un canale o cercalo per aprire il profilo completo.
                  </p>
                ) : null}
              </div>

              <div className={styles.filterControls}>
                {renderTopTabsBar()}
                {isGlobalSearching ? (
                  <button type="button" className="sc-btn-link" onClick={clearSearch}>
                    Pulisci ricerca
                  </button>
                ) : null}
              </div>
            </div>

            {homeOrSearchQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare YouTube"
                detail={
                  homeOrSearchQuery.error instanceof Error
                    ? homeOrSearchQuery.error.message
                    : 'Impossibile contattare YouTube.'
                }
                primaryLabel="Riprova"
                onPrimary={() => homeOrSearchQuery.refetch()}
              />
            ) : homeOrSearchQuery.isLoading ? (
              <SkeletonGrid variant="video" count={12} />
            ) : contentTab === 'posts' ? (
              renderPostsList(feedPosts)
            ) : (
              <>
                {isGlobalSearching && searchChannels.length > 0 ? (
                  <section className={styles.searchChannelsBlock}>
                    <h2 className={styles.sectionHeading}>Canali ({searchChannels.length})</h2>
                    <div className={styles.channelsGrid}>{searchChannels.map(renderChannelCard)}</div>
                  </section>
                ) : null}

                {feedVideos.length === 0 && searchChannels.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Nessun contenuto trovato"
                    detail="Prova a cambiare scheda in alto (Video, Video brevi, Dal vivo, Post) oppure cambia ricerca."
                    primaryLabel="Mostra Video"
                    onPrimary={() => setContentTab('videos')}
                  />
                ) : feedVideos.length > 0 ? (
                  <>
                    {isGlobalSearching && searchChannels.length > 0 ? (
                      <h2 className={styles.sectionHeading}>Video</h2>
                    ) : null}
                    {renderVideoGrid(feedVideos)}
                  </>
                ) : null}
              </>
            )}
          </>
        ) : section === 'subscriptions' ? (
          /* Sezione Iscrizioni (rinominata da Canali): canali seguiti, ricerca canali e feed iscrizioni */
          <>
            <div className={styles.headerRow}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <h1>Iscrizioni ({subscriptions.length})</h1>
                <div className={styles.topTabs} role="tablist" aria-label="Vista Iscrizioni">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={subsViewMode === 'feed'}
                    className={`${styles.topTabBtn} ${subsViewMode === 'feed' ? styles.topTabBtnActive : ''}`}
                    onClick={() => setSubsViewMode('feed')}
                  >
                    <Video size={14} />
                    <span>Ultimi video</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={subsViewMode === 'channels'}
                    className={`${styles.topTabBtn} ${subsViewMode === 'channels' ? styles.topTabBtnActive : ''}`}
                    onClick={() => setSubsViewMode('channels')}
                  >
                    <Tv size={14} />
                    <span>Canali seguiti</span>
                  </button>
                </div>
              </div>

              <div className={styles.filterControls}>
                {subsViewMode === 'feed' ? (
                  renderTopTabsBar()
                ) : (
                  <form
                    style={{ display: 'flex', gap: 8 }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      setChannelSearchCommitted(channelQueryInput.trim());
                    }}
                  >
                    <input
                      type="search"
                      className={styles.input}
                      value={channelQueryInput}
                      onChange={(e) => setChannelQueryInput(e.target.value)}
                      placeholder="Cerca canale YouTube (@handle o nome)…"
                      style={{ width: 270 }}
                    />
                    <button type="submit" className="sc-btn-primary" style={{ height: 34 }}>
                      <Search size={14} />
                      Cerca
                    </button>
                  </form>
                )}
                {!hasSubs ? (
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={handleImportFreeTube}
                    disabled={importFreeTube.isPending}
                  >
                    <Download size={14} />
                    Importa da FreeTube
                  </button>
                ) : null}
              </div>
            </div>

            {importNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{importNotice}</p> : null}

            {subsViewMode === 'feed' ? (
              !hasSubs ? (
                <ErrorCard
                  variant="empty"
                  title="Nessuna iscrizione salvata"
                  detail="Iscriviti a uno o più canali oppure importa automaticamente il tuo profilo da FreeTube."
                  primaryLabel="Importa da FreeTube"
                  onPrimary={handleImportFreeTube}
                />
              ) : subsFeedQuery.error ? (
                <ErrorCard
                  variant="offline"
                  title="Impossibile caricare il feed iscrizioni"
                  detail={subsFeedQuery.error instanceof Error ? subsFeedQuery.error.message : 'Errore YouTube.'}
                  primaryLabel="Riprova"
                  onPrimary={() => subsFeedQuery.refetch()}
                />
              ) : subsFeedQuery.isLoading ? (
                <SkeletonGrid variant="video" count={12} />
              ) : contentTab === 'posts' ? (
                renderPostsList(subsFeedQuery.data?.posts || [])
              ) : (subsFeedQuery.data?.videos || []).length === 0 ? (
                <ErrorCard
                  variant="empty"
                  title="Nessun contenuto recente"
                  detail="Nessun elemento trovato per questa scheda nei tuoi canali seguiti."
                  primaryLabel="Vai a Video"
                  onPrimary={() => setContentTab('videos')}
                />
              ) : (
                renderVideoGrid(subsFeedQuery.data?.videos || [])
              )
            ) : (
              <>
                {channelSearchCommitted ? (
                  <section style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <h2>Risultati canali per «{channelSearchCommitted}»</h2>
                      <button
                        type="button"
                        className="sc-btn-link"
                        onClick={() => {
                          setChannelQueryInput('');
                          setChannelSearchCommitted('');
                        }}
                      >
                        Chiudi ricerca
                      </button>
                    </div>
                    {channelSearchQuery.isLoading ? (
                      <p className={styles.dim}>Ricerca canali…</p>
                    ) : (channelSearchQuery.data?.channels || []).length === 0 ? (
                      <p className={styles.dim}>Nessun canale trovato.</p>
                    ) : (
                      <div className={styles.channelsGrid}>
                        {(channelSearchQuery.data?.channels || []).map(renderChannelCard)}
                      </div>
                    )}
                  </section>
                ) : null}

                {subscriptions.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Non segui ancora nessun canale"
                    detail="Cerca un canale qui sopra oppure importa automaticamente le tue iscrizioni da FreeTube."
                    primaryLabel="Importa da FreeTube"
                    onPrimary={handleImportFreeTube}
                  />
                ) : (
                  <div className={styles.channelsGrid}>{subscriptions.map(renderChannelCard)}</div>
                )}
              </>
            )}
          </>
        ) : section === 'playlists' ? (
          <>
            <div className={styles.headerRow}>
              <h1>Playlist ({playlists.length})</h1>
              <form style={{ display: 'flex', gap: 8 }} onSubmit={handleCreatePlaylist}>
                <input
                  type="text"
                  className={styles.input}
                  value={newPlaylistName}
                  onChange={(e) => setNewPlaylistName(e.target.value)}
                  placeholder="Nuova playlist…"
                />
                <button type="submit" className="sc-btn-primary" style={{ height: 34 }}>
                  <Plus size={14} />
                  Crea
                </button>
              </form>
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {playlists.map((pl) => (
                <button
                  key={pl.id}
                  type="button"
                  className={`${styles.topTabBtn} ${activePlaylist?.id === pl.id ? styles.topTabBtnActive : ''}`}
                  style={{ border: '1px solid var(--border-subtle-color)' }}
                  onClick={() => setSelectedPlaylistId(pl.id)}
                >
                  <ListVideo size={13} />
                  {pl.name} ({pl.videos.length})
                </button>
              ))}
            </div>

            {activePlaylist ? (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <h2>{activePlaylist.name}</h2>
                  {playlists.length > 1 ? (
                    <button
                      type="button"
                      className="sc-btn-destructive"
                      style={{ height: 30, fontSize: 12 }}
                      onClick={() => deletePlaylist.mutate(activePlaylist.id)}
                    >
                      <Trash2 size={13} />
                      Elimina playlist
                    </button>
                  ) : null}
                </div>
                {activePlaylist.videos.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Playlist vuota"
                    detail="Usa il pulsante «+ Playlist» sotto qualsiasi video YouTube per aggiungerlo qui."
                    primaryLabel="Vai a Tendenze"
                    onPrimary={() => setSection('trending')}
                  />
                ) : (
                  renderVideoGrid(activePlaylist.videos, activePlaylist.id)
                )}
              </>
            ) : null}
          </>
        ) : section === 'history' ? (
          <>
            <div className={styles.headerRow}>
              <h1>Cronologia ({history.length})</h1>
              <div style={{ display: 'flex', gap: 8 }}>
                <input
                  type="search"
                  className={styles.input}
                  value={historyFilter}
                  onChange={(e) => setHistoryFilter(e.target.value)}
                  placeholder="Filtra cronologia…"
                />
                {history.length > 0 ? (
                  <button
                    type="button"
                    className="sc-btn-destructive"
                    style={{ height: 34 }}
                    onClick={() => {
                      clearHistory.mutate('');
                      clearBackendHistory.mutate('youtube');
                    }}
                  >
                    <Trash2 size={14} />
                    Svuota
                  </button>
                ) : null}
              </div>
            </div>

            {filteredHistory.length === 0 ? (
              <ErrorCard
                variant="empty"
                title="Cronologia YouTube vuota"
                detail="I video YouTube che guardi in SCENA vengono salvati automaticamente qui (puoi anche importarli da FreeTube)."
                primaryLabel="Importa da FreeTube"
                onPrimary={handleImportFreeTube}
              />
            ) : (
              renderVideoGrid(filteredHistory, undefined, true)
            )}
          </>
        ) : (
          /* Impostazioni FreeTube */
          <section className={`ft-card ${styles.settingsGrid}`}>
            <h1>Impostazioni YouTube (FreeTube)</h1>

            <div className={styles.settingRow}>
              <div>
                <strong>Account YouTube (Accesso con codice stile Twixy)</strong>
                <p className={styles.dim}>
                  {isYtAuthenticated
                    ? `Connesso come ${ytAuth?.account_name || 'Account YouTube'}${ytAuth?.account_handle ? ` (${ytAuth.account_handle})` : ''} — Video +18 sbloccati.`
                    : 'Accedi con codice dispositivo per sbloccare video con limiti di età (+18) e rimuovere i filtri.'}
                </p>
              </div>
              {isYtAuthenticated ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => logoutYouTube.mutate()}
                  disabled={logoutYouTube.isPending}
                >
                  <LogOut size={14} />
                  Disconnetti
                </button>
              ) : (
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => setYtAuthModalOpen(true)}
                >
                  <KeyRound size={14} />
                  Accedi con codice
                </button>
              )}
            </div>

            <div className={styles.settingRow}>
              <div>
                <strong>Importa profilo FreeTube locale</strong>
                <p className={styles.dim}>Importa iscrizioni, playlist e cronologia da %APPDATA%\FreeTube.</p>
              </div>
              <button
                type="button"
                className="sc-btn-primary"
                onClick={handleImportFreeTube}
                disabled={importFreeTube.isPending}
              >
                <Download size={14} />
                {importFreeTube.isPending ? 'Importazione…' : 'Importa da FreeTube'}
              </button>
            </div>
            {importNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{importNotice}</p> : null}

            {ytSettings ? (
              <>
                <div className={styles.settingRow}>
                  <span>Regione feed / tendenze</span>
                  <select
                    className={styles.select}
                    value={ytSettings.region}
                    onChange={(e) => updateSettings.mutate({ region: e.target.value })}
                  >
                    <option value="IT">Italia (IT)</option>
                    <option value="US">Stati Uniti (US)</option>
                    <option value="GB">Regno Unito (GB)</option>
                    <option value="DE">Germania (DE)</option>
                    <option value="FR">Francia (FR)</option>
                    <option value="ES">Spagna (ES)</option>
                    <option value="JP">Giappone (JP)</option>
                  </select>
                </div>

                <div className={styles.settingRow}>
                  <span>Qualità video predefinita</span>
                  <select
                    className={styles.select}
                    value={ytSettings.defaultQuality}
                    onChange={(e) => updateSettings.mutate({ defaultQuality: e.target.value })}
                  >
                    <option value="2160">4K (2160p)</option>
                    <option value="1440">1440p</option>
                    <option value="1080">Full HD (1080p)</option>
                    <option value="720">HD (720p)</option>
                    <option value="480">480p</option>
                    <option value="360">360p</option>
                  </select>
                </div>

                <label className={styles.settingRow}>
                  <span>Riproduzione automatica (Autoplay)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.autoplay}
                    onChange={(e) => updateSettings.mutate({ autoplay: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Salva video visti nella cronologia locale</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.rememberHistory}
                    onChange={(e) => updateSettings.mutate({ rememberHistory: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Video brevi» (Shorts)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hideShorts}
                    onChange={(e) => updateSettings.mutate({ hideShorts: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Dal vivo»</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hideLive}
                    onChange={(e) => updateSettings.mutate({ hideLive: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Post»</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hidePosts}
                    onChange={(e) => updateSettings.mutate({ hidePosts: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Usa sempre player embed YouTube No-Cookie (se i flussi diretti falliscono)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.useEmbedFallback}
                    onChange={(e) => updateSettings.mutate({ useEmbedFallback: e.target.checked })}
                  />
                </label>
              </>
            ) : null}

            <div className={styles.dim} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Users size={13} />
              <span>
                Iscrizioni: {subscriptions.length} · Playlist: {playlists.length} · Cronologia: {history.length}
              </span>
            </div>
          </section>
        )}
      </div>

      <YouTubeAuthModal
        open={ytAuthModalOpen}
        onClose={() => setYtAuthModalOpen(false)}
      />
    </div>
  );
}
```

## FILE: src/modules/youtube/README.md
```markdown
# Module: `youtube`

- **Owns:** Feed YouTube locale (FreeTube-style via `youtubei.js` IPC) e ricerca contestuale video `16:9`.
- **Routes:** `/youtube`
- **Data deps:** `window.scena.youtube.getHome`, `window.scena.youtube.search`
```

## FILE: src/routes/AppRoutes.tsx
```tsx
import { Navigate, Route, Routes } from 'react-router-dom';
import { AnimeDetailPage, AnimePage } from '@/modules/anime';
import { BookmarksPage } from '@/modules/bookmarks';
import { HomePage } from '@/modules/home';
import { MoviesTvPage } from '@/modules/movies-tv';
import { PlayerPage } from '@/modules/player';
import { SettingsPage } from '@/modules/settings';
import { SportPage } from '@/modules/sport';
import { GenericModulePage, StorePage } from '@/modules/store';
import { TwitchPage } from '@/modules/twitch';
import { WatchPartyPage } from '@/modules/watch-party';
import { YouTubePage } from '@/modules/youtube';

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
      <Route path="/store" element={<StorePage />} />
      <Route path="/app/:moduleId" element={<GenericModulePage />} />
      <Route path="/youtube" element={<YouTubePage />} />
      <Route path="/twitch" element={<TwitchPage />} />
      <Route path="/sport" element={<SportPage />} />
      <Route path="/anime" element={<AnimePage />} />
      <Route path="/anime/:slug" element={<AnimeDetailPage />} />
      <Route path="/movies-tv" element={<MoviesTvPage />} />
      <Route path="/bookmarks" element={<BookmarksPage />} />
      <Route path="/watch-party" element={<WatchPartyPage />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="/player" element={<PlayerPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
```

## FILE: src/shared/api-client/scenaClient.ts
```typescript
import type {
  IAnimeCalendarResponse,
  IAnimeDetail,
  IAnimeEpisode,
  IAnimeFiltersResponse,
  IAnimeRelation,
  IAnimeItem,
  IAnimeLatestEpisode,
  IAnimeStreamPlayback,
  IBackendInfo,
  IBookmarkItem,
  IBookmarksResponse,
  ICastDevice,
  ICastMediaPayload,
  ICastPreparedUrls,
  ICastSession,
  IMovieTvSlider,
  IMovieTvStreamPlayback,
  IMovieTvTitle,
  IMovieTvTitleDetail,
  IScenaApiError,
  ISettingsData,
  ISettingsResponse,
  ISportCategory,
  ISportMatch,
  ISportMatchDetails,
  ISportStreamPlayback,
  IStoreOverview,
  ITwitchAuthStatus,
  ITwitchCategory,
  ITwitchChatMessage,
  ITwitchChatSseFrame,
  ITwitchClipBufferStatus,
  ITwitchClipResult,
  ITwitchDeviceStart,
  ITwitchEmoteCatalog,
  ITwitchLiveExtras,
  ITwitchStreamCard,
  ITwitchStreamPlayback,
  ITwitchVod,
  ITwixySettings,
  IWatchHistoryItem,
  IWatchHistoryResponse,
  IWatchPartySseMessage,
  IWatchPartyState,
  IYouTubeAuthStatus,
  IYouTubeChannelSummary,
  IYouTubeDeviceAuthPoll,
  IYouTubeDeviceAuthStart,
  IYouTubeFreeTubeSettings,
  IYouTubePlaylist,
  IYouTubePost,
  IYouTubeStoreState,
  IYouTubeStream,
  IYouTubeVideo,
  ScenaSource,
  YouTubeContentTab,
} from '@/shared/types/scena.types';

export class ScenaApiException extends Error {
  public readonly code: string;
  public readonly retryable: boolean;
  public readonly details?: Record<string, unknown>;

  constructor(err: IScenaApiError) {
    super(err.message || 'Errore sconosciuto');
    this.name = 'ScenaApiException';
    this.code = err.error_code || 'INTERNAL_ERROR';
    this.retryable = Boolean(err.retryable);
    this.details = err.details;
  }
}

class ScenaApiClient {
  private baseUrl = '';
  private token = '';
  private pythonVersion = '';

  public configure(info: IBackendInfo): void {
    this.baseUrl = info.baseUrl.replace(/\/+$/, '');
    this.token = info.token;
    this.pythonVersion = info.python;
  }

  public isConfigured(): boolean {
    return Boolean(this.baseUrl && this.token);
  }

  public getPythonVersion(): string {
    return this.pythonVersion;
  }

  public buildYouTubeEmbedBridgeUrl(videoId: string, startSec = 0, paused = false): string {
    if (!this.isConfigured() || !videoId) return '';
    const params = new URLSearchParams({
      v: videoId,
      autoplay: paused ? '0' : '1',
      paused: paused ? '1' : '0',
      start: String(Math.max(0, Math.floor(startSec || 0))),
      token: this.token,
    });
    return `${this.baseUrl}/api/v1/youtube/embed?${params.toString()}`;
  }

  private async request<T>(method: 'GET' | 'POST' | 'DELETE', path: string, body?: unknown): Promise<T> {
    if (!this.isConfigured()) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'BACKEND_NOT_READY',
        message: 'Backend locale non ancora inizializzato.',
        retryable: true,
      });
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers: {
          'X-Scena-Token': this.token,
          ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch (err) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'OFFLINE',
        message: `Connessione assente o backend locale non raggiungibile: ${err instanceof Error ? err.message : String(err)}`,
        retryable: true,
      });
    }

    let data: unknown;
    try {
      data = await response.json();
    } catch {
      throw new ScenaApiException({
        ok: false,
        error_code: 'INVALID_RESPONSE',
        message: `Risposta HTTP ${response.status} non valida dal backend.`,
        retryable: true,
      });
    }

    if (!response.ok || (typeof data === 'object' && data !== null && (data as { ok?: boolean }).ok === false)) {
      const apiErr = data as Partial<IScenaApiError>;
      throw new ScenaApiException({
        ok: false,
        error_code: apiErr.error_code || `HTTP_${response.status}`,
        message: apiErr.message || `Errore HTTP ${response.status}`,
        retryable: apiErr.retryable ?? true,
        details: apiErr.details,
      });
    }

    return data as T;
  }

  /* --- Settings --- */
  public getSettings(): Promise<ISettingsResponse> {
    return this.request<ISettingsResponse>('GET', '/api/v1/settings');
  }

  public updateSettings(patch: Partial<ISettingsData>): Promise<ISettingsResponse> {
    return this.request<ISettingsResponse>('POST', '/api/v1/settings', patch);
  }

  /* --- YouTube (Electron IPC — FreeTube parity) --- */
  private requireYouTubeBridge() {
    if (!window.scena?.youtube) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Bridge Electron YouTube non disponibile.',
        retryable: false,
      });
    }
    return window.scena.youtube;
  }

  public async getYouTubeHome(tab: YouTubeContentTab = 'videos'): Promise<{ ok: true; tab?: string; videos: IYouTubeVideo[]; posts?: IYouTubePost[] }> {
    const res = await this.requireYouTubeBridge().getHome(tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async searchYouTube(
    query: string,
    tab: YouTubeContentTab | 'channels' = 'videos'
  ): Promise<{ ok: true; query: string; tab?: string; videos: IYouTubeVideo[]; channels?: IYouTubeChannelSummary[]; posts?: IYouTubePost[] }> {
    const res = await this.requireYouTubeBridge().search(query, tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeChannel(
    channelId: string,
    tab: YouTubeContentTab = 'videos'
  ): Promise<{ ok: true; tab: string; channel: IYouTubeChannelSummary; videos: IYouTubeVideo[]; posts: IYouTubePost[] }> {
    const res = await this.requireYouTubeBridge().getChannel(channelId, tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeSubscriptionsFeed(
    tab: YouTubeContentTab = 'videos',
    force = false
  ): Promise<{ ok: true; tab: string; subscriptions_count: number; videos: IYouTubeVideo[]; posts: IYouTubePost[] }> {
    const res = await this.requireYouTubeBridge().getSubscriptionsFeed(tab, force);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeState(): Promise<IYouTubeStoreState> {
    const res = await this.requireYouTubeBridge().getState();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeAuthStatus(): Promise<IYouTubeAuthStatus> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.getAuthStatus) {
      return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
    }
    const res = await bridge.getAuthStatus();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async startYouTubeDeviceAuth(): Promise<IYouTubeDeviceAuthStart> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.startDeviceAuth) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Login YouTube con codice non disponibile in questa versione del modulo.',
        retryable: false,
      });
    }
    const res = await bridge.startDeviceAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async pollYouTubeDeviceAuth(): Promise<IYouTubeDeviceAuthPoll> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.pollDeviceAuth) {
      return { ok: true, status: 'idle', authenticated: false };
    }
    const res = await bridge.pollDeviceAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async logoutYouTubeAuth(): Promise<IYouTubeAuthStatus> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.logoutAuth) {
      return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
    }
    const res = await bridge.logoutAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async toggleYouTubeSubscription(
    channel: IYouTubeChannelSummary
  ): Promise<{ ok: true; subscribed: boolean; subscriptions: IYouTubeChannelSummary[] }> {
    const res = await this.requireYouTubeBridge().toggleSubscription(channel);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async createYouTubePlaylist(name: string): Promise<{ ok: true; playlist: IYouTubePlaylist; playlists: IYouTubePlaylist[] }> {
    const res = await this.requireYouTubeBridge().createPlaylist(name);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async deleteYouTubePlaylist(id: string): Promise<{ ok: true; playlists: IYouTubePlaylist[] }> {
    const res = await this.requireYouTubeBridge().deletePlaylist(id);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async toggleYouTubePlaylistVideo(
    playlistId: string,
    video: IYouTubeVideo
  ): Promise<{ ok: true; added: boolean; playlists: IYouTubePlaylist[] }> {
    const res = await this.requireYouTubeBridge().togglePlaylistVideo(playlistId, video);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async clearYouTubeHistory(videoId = ''): Promise<{ ok: true; history: IYouTubeVideo[] }> {
    const res = await this.requireYouTubeBridge().clearHistory(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async updateYouTubeSettings(
    patch: Partial<IYouTubeFreeTubeSettings>
  ): Promise<{ ok: true; settings: IYouTubeFreeTubeSettings }> {
    const res = await this.requireYouTubeBridge().updateSettings(patch);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async importFromFreeTube(): Promise<IYouTubeStoreState & { imported: { subscriptions: number; playlists: number; history: number } }> {
    const res = await this.requireYouTubeBridge().importFromFreeTube();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeStream(videoId: string): Promise<IYouTubeStream> {
    const res = await this.requireYouTubeBridge().getStream(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  /* --- Twitch --- */
  public getTwitchAuthStatus(): Promise<ITwitchAuthStatus> {
    return this.request('GET', '/api/v1/twitch/auth/status');
  }

  public startTwitchDeviceAuth(): Promise<ITwitchDeviceStart> {
    return this.request('POST', '/api/v1/twitch/auth/device', {});
  }

  public pollTwitchDeviceAuth(deviceCode: string): Promise<{
    ok: true;
    status: 'pending' | 'authorized' | 'expired';
    message?: string;
    authenticated?: boolean;
    user?: ITwitchAuthStatus['user'];
  }> {
    return this.request('POST', '/api/v1/twitch/auth/poll', { device_code: deviceCode });
  }

  public loginTwitchWithToken(token: string): Promise<ITwitchAuthStatus> {
    return this.request('POST', '/api/v1/twitch/auth/token', { token });
  }

  public logoutTwitch(): Promise<ITwitchAuthStatus> {
    return this.request('POST', '/api/v1/twitch/auth/logout', {});
  }

  public getTwitchFollowed(): Promise<{
    ok: true;
    authenticated: boolean;
    streams: ITwitchStreamCard[];
  }> {
    return this.request('GET', '/api/v1/twitch/followed');
  }

  public getTwitchFavorites(): Promise<{
    ok: true;
    favorites: string[];
    streams: ITwitchStreamCard[];
  }> {
    return this.request('GET', '/api/v1/twitch/favorites');
  }

  public toggleTwitchFavorite(channel: string): Promise<{
    ok: true;
    channel: string;
    is_favorite: boolean;
    favorites: string[];
  }> {
    return this.request('POST', '/api/v1/twitch/favorites/toggle', { channel });
  }

  public getTwitchCategories(query = '', limit = 60): Promise<{
    ok: true;
    query: string;
    categories: ITwitchCategory[];
  }> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (query.trim()) params.set('q', query.trim());
    return this.request('GET', `/api/v1/twitch/categories?${params.toString()}`);
  }

  public getTwitchHome(category = '', limit = 36): Promise<{
    ok: true;
    active_category: string;
    categories: ITwitchCategory[];
    streams: ITwitchStreamCard[];
  }> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (category) params.set('category', category);
    return this.request('GET', `/api/v1/twitch/home?${params.toString()}`);
  }

  public searchTwitch(query: string): Promise<{ ok: true; query: string; streams: ITwitchStreamCard[] }> {
    return this.request('GET', `/api/v1/twitch/search?q=${encodeURIComponent(query)}`);
  }

  public getTwitchVods(channel: string): Promise<{ ok: true; channel: string; vods: ITwitchVod[] }> {
    return this.request('GET', `/api/v1/twitch/vods?channel=${encodeURIComponent(channel)}`);
  }

  public getTwitchLiveStream(channel: string, quality = ''): Promise<ITwitchStreamPlayback> {
    const params = new URLSearchParams({ channel });
    if (quality) params.set('quality', quality);
    return this.request('GET', `/api/v1/twitch/stream?${params.toString()}`);
  }

  public getTwitchVodStream(vodId: string, channel = '', quality = ''): Promise<ITwitchStreamPlayback> {
    const params = new URLSearchParams({ vod_id: vodId });
    if (channel) params.set('channel', channel);
    if (quality) params.set('quality', quality);
    return this.request('GET', `/api/v1/twitch/vod-stream?${params.toString()}`);
  }

  public getTwixySettings(): Promise<{ ok: true; settings: ITwixySettings }> {
    return this.request('GET', '/api/v1/twitch/settings');
  }

  public updateTwixySettings(patch: Partial<ITwixySettings>): Promise<{ ok: true; settings: ITwixySettings }> {
    return this.request('POST', '/api/v1/twitch/settings', patch);
  }

  public getTwitchEmotes(channel: string): Promise<ITwitchEmoteCatalog> {
    return this.request('GET', `/api/v1/twitch/emotes?channel=${encodeURIComponent(channel)}`);
  }

  public getTwitchLiveExtras(channel: string): Promise<ITwitchLiveExtras> {
    return this.request('GET', `/api/v1/twitch/live-extras?channel=${encodeURIComponent(channel)}`);
  }

  public sendTwitchChatMessage(channel: string, text: string): Promise<{ ok: true; message: ITwitchChatMessage }> {
    return this.request('POST', '/api/v1/twitch/chat/send', { channel, text });
  }

  public getTwitchClipStatus(channel: string): Promise<ITwitchClipBufferStatus> {
    return this.request('GET', `/api/v1/twitch/clip/status?channel=${encodeURIComponent(channel)}`);
  }

  public createTwitchClip(channel: string, title = '', durationSec = 30): Promise<ITwitchClipResult> {
    return this.request('POST', '/api/v1/twitch/clip', { channel, title, duration_sec: durationSec });
  }

  public subscribeTwitchChat(channel: string, onFrame: (frame: ITwitchChatSseFrame) => void): () => void {
    if (!this.isConfigured() || !channel) return () => {};
    const url = `${this.baseUrl}/api/v1/twitch/chat/events?channel=${encodeURIComponent(channel)}&token=${encodeURIComponent(this.token)}`;
    const es = new EventSource(url);
    const handle = (ev: MessageEvent) => {
      try {
        onFrame(JSON.parse(ev.data) as ITwitchChatSseFrame);
      } catch {}
    };
    es.addEventListener('chat', handle);
    return () => es.close();
  }

  /* --- Sport --- */
  public getSportMatches(opts: { sportType?: number; italyOnly?: boolean; query?: string; liveOnly?: boolean; force?: boolean } = {}): Promise<{
    ok: true;
    counts: Record<string, number>;
    italian_count?: number;
    all_count?: number;
    sports: ISportCategory[];
    matches: ISportMatch[];
    total: number;
  }> {
    const params = new URLSearchParams();
    if (opts.sportType) params.set('sport_type', String(opts.sportType));
    if (opts.italyOnly) params.set('italy_only', '1');
    if (opts.query) params.set('q', opts.query);
    if (opts.liveOnly) params.set('live_only', '1');
    if (opts.force) params.set('force', '1');
    const qs = params.toString();
    return this.request('GET', `/api/v1/sport/matches${qs ? `?${qs}` : ''}`);
  }

  public getSportMatchDetails(matchId: number, sportType = 1): Promise<ISportMatchDetails> {
    const params = new URLSearchParams({ match_id: String(matchId), sport_type: String(sportType) });
    return this.request('GET', `/api/v1/sport/match-details?${params.toString()}`);
  }

  public getSportStream(matchId: number, sportType = 1, streamIndex = 0): Promise<ISportStreamPlayback> {
    const params = new URLSearchParams({
      match_id: String(matchId),
      sport_type: String(sportType),
      stream_index: String(streamIndex),
    });
    return this.request('GET', `/api/v1/sport/stream?${params.toString()}`);
  }

  /* --- Anime --- */
  public getAnimeHome(page = 1): Promise<{
    ok: true;
    page?: number;
    latest_has_more?: boolean;
    recent_has_more?: boolean;
    latest_episodes: IAnimeLatestEpisode[];
    recently_added: IAnimeItem[];
    popular?: IAnimeItem[];
    ongoing?: IAnimeItem[];
  }> {
    return this.request('GET', `/api/v1/anime/home?page=${page}`);
  }

  public getAnimeGenres(): Promise<{ ok: true; genres: string[] }> {
    return this.request('GET', '/api/v1/anime/genres');
  }

  public getAnimeFilters(force = false): Promise<IAnimeFiltersResponse> {
    return this.request('GET', `/api/v1/anime/filters${force ? '?force=1' : ''}`);
  }

  public getAnimeArchive(filters: {
    query?: string;
    status?: string;
    genre?: string;
    studio?: string;
    letter?: string;
    format?: string;
    season?: string;
    year?: string;
    lang?: string;
    sort?: string;
    page?: number;
  }): Promise<{ ok: true; page: number; total?: number; has_more?: boolean; results: IAnimeItem[] }> {
    const params = new URLSearchParams();
    if (filters.query) params.set('q', filters.query);
    if (filters.status) params.set('status', filters.status);
    if (filters.genre) params.set('genre', filters.genre);
    if (filters.studio) params.set('studio', filters.studio);
    if (filters.letter) params.set('letter', filters.letter);
    if (filters.format) params.set('format', filters.format);
    if (filters.season) params.set('season', filters.season);
    if (filters.year) params.set('year', filters.year);
    if (filters.lang) params.set('lang', filters.lang);
    if (filters.sort) params.set('sort', filters.sort);
    if (filters.page) params.set('page', String(filters.page));
    return this.request('GET', `/api/v1/anime/archive?${params.toString()}`);
  }

  public getAnimeCalendar(weekOffset = 0): Promise<IAnimeCalendarResponse> {
    return this.request('GET', `/api/v1/anime/calendar?week_offset=${encodeURIComponent(String(weekOffset))}`);
  }

  public searchAnime(query: string): Promise<{ ok: true; query: string; results: IAnimeItem[] }> {
    return this.request('GET', `/api/v1/anime/search?q=${encodeURIComponent(query)}`);
  }

  public getAnimeDetail(slug: string): Promise<{
    ok: true;
    anime: IAnimeDetail;
    relations: IAnimeRelation[];
    debug_keys: string[];
  }> {
    return this.request('GET', `/api/v1/anime/detail?slug=${encodeURIComponent(slug)}`);
  }

  public getAnimeEpisodes(slug: string): Promise<{ ok: true; slug: string; episodes: IAnimeEpisode[] }> {
    return this.request('GET', `/api/v1/anime/episodes?slug=${encodeURIComponent(slug)}`);
  }

  public getAnimeStream(slug: string, episode: number, lang = 'SUB_ITA'): Promise<IAnimeStreamPlayback> {
    const params = new URLSearchParams({
      slug,
      episode: String(episode),
      lang,
    });
    return this.request('GET', `/api/v1/anime/stream?${params.toString()}`);
  }

  /* --- Film & Serie TV (StreamingCommunity) --- */
  public resolveScDomain(force = true): Promise<{ ok: true; domain: string; candidates: string[] }> {
    return this.request('GET', `/api/v1/sc/domain?force=${force ? '1' : '0'}`);
  }

  public getScHome(): Promise<{ ok: true; domain: string; sliders: IMovieTvSlider[] }> {
    return this.request('GET', '/api/v1/sc/home');
  }

  public getScUpcoming(): Promise<{ ok: true; domain: string; titles: IMovieTvTitle[] }> {
    return this.request('GET', '/api/v1/sc/upcoming');
  }

  public searchSc(query: string): Promise<{ ok: true; domain: string; query: string; total: number; titles: IMovieTvTitle[] }> {
    return this.request('GET', `/api/v1/sc/search?q=${encodeURIComponent(query)}`);
  }

  public getScTitleDetail(titleId: number, slug: string, season?: number): Promise<{
    ok: true;
    domain: string;
    title: IMovieTvTitleDetail;
  }> {
    const params = new URLSearchParams({ title_id: String(titleId), slug });
    if (season !== undefined) params.set('season', String(season));
    return this.request('GET', `/api/v1/sc/title?${params.toString()}`);
  }

  public getScStream(titleId: number, episodeId?: number): Promise<IMovieTvStreamPlayback> {
    const params = new URLSearchParams({ title_id: String(titleId) });
    if (episodeId !== undefined) params.set('episode_id', String(episodeId));
    return this.request('GET', `/api/v1/sc/stream?${params.toString()}`);
  }

  /* --- Bookmarks --- */
  public getBookmarks(): Promise<IBookmarksResponse> {
    return this.request('GET', '/api/v1/bookmarks');
  }

  public upsertBookmark(payload: Partial<IBookmarkItem> & { source: ScenaSource; media_id: string }): Promise<{ ok: true; item: IBookmarkItem }> {
    return this.request('POST', '/api/v1/bookmarks', payload);
  }

  public deleteBookmark(id: string): Promise<IBookmarksResponse & { removed: boolean; id: string }> {
    return this.request('POST', '/api/v1/bookmarks/remove', { id });
  }

  public checkBookmarksNow(): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/check', {});
  }

  public markBookmarkSeen(id: string): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/mark-seen', { id });
  }

  public updateBookmarkWatched(
    id: string,
    delta = 1,
    markAll = false,
    reset = false,
    season?: number
  ): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/watched', {
      id,
      delta,
      mark_all: markAll,
      reset,
      ...(typeof season === 'number' ? { season } : {}),
    });
  }

  /* --- WatchParty --- */
  public getWatchPartyState(): Promise<IWatchPartyState> {
    return this.request('GET', '/api/v1/watchparty/state');
  }

  public createWatchPartyRoom(nickname: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/create', { nickname });
  }

  public joinWatchPartyRoom(invite: string, nickname: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/join', { invite, nickname });
  }

  public leaveWatchPartyRoom(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/leave', {});
  }

  public reconnectWatchParty(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/reconnect', {});
  }

  public requestWatchPartySync(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/req-sync', {});
  }

  public sendWatchPartyMedia(payload: {
    source: ScenaSource;
    media_id: string;
    title: string;
    pos_ms: number;
    paused: boolean;
    extra?: Record<string, unknown>;
  }): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/media', payload);
  }

  public sendWatchPartyControl(payload: {
    action: 'play' | 'pause' | 'seek' | 'sync';
    pos_ms: number;
    paused: boolean;
  }): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/control', payload);
  }

  public sendWatchPartyChat(text: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/chat', { text });
  }

  public subscribeWatchPartyEvents(onMessage: (msg: IWatchPartySseMessage) => void): () => void {
    if (!this.isConfigured()) return () => {};
    const url = `${this.baseUrl}/api/v1/watchparty/events?token=${encodeURIComponent(this.token)}`;
    const es = new EventSource(url);

    const handle = (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(ev.data) as IWatchPartySseMessage;
        onMessage(parsed);
      } catch {
        // Ignora frame SSE non JSON
      }
    };

    es.addEventListener('state', handle);
    es.addEventListener('wp', handle);

    return () => {
      es.close();
    };
  }

  /* --- Cronologia visualizzazioni per app --- */
  public getWatchHistory(source = '', limit = 250): Promise<IWatchHistoryResponse> {
    const params = new URLSearchParams();
    if (source) params.set('source', source);
    if (limit) params.set('limit', String(limit));
    const qs = params.toString();
    return this.request('GET', `/api/v1/history${qs ? `?${qs}` : ''}`);
  }

  public recordWatchHistory(payload: Partial<IWatchHistoryItem> & { source: ScenaSource; media_id: string }): Promise<{
    ok: true;
    recorded: boolean;
    disabled?: boolean;
    item?: IWatchHistoryItem;
  }> {
    return this.request('POST', '/api/v1/history/record', payload);
  }

  public removeWatchHistoryItem(entryId: string): Promise<{ ok: true; removed: boolean; counts: Record<string, number> }> {
    return this.request('DELETE', `/api/v1/history/${encodeURIComponent(entryId)}`);
  }

  public clearWatchHistory(source = ''): Promise<{ ok: true; cleared: number; source: string; counts: Record<string, number> }> {
    return this.request('POST', '/api/v1/history/clear', { source });
  }

  /* --- Global Cast --- */
  public getCastStatus(): Promise<{ ok: true; lan_ip: string; relay_port: number; session: ICastSession | null; prepared: boolean }> {
    return this.request('GET', '/api/v1/cast/status');
  }

  public discoverCastDevices(): Promise<{ ok: true; lan_ip: string; devices: ICastDevice[]; active_session: ICastSession | null }> {
    return this.request('GET', '/api/v1/cast/devices');
  }

  public prepareCastStream(media: ICastMediaPayload): Promise<ICastPreparedUrls> {
    return this.request('POST', '/api/v1/cast/prepare', { media });
  }

  public startCast(device: ICastDevice, media: ICastMediaPayload): Promise<{ ok: true; session: ICastSession }> {
    return this.request('POST', '/api/v1/cast/start', { device, media });
  }

  public stopCast(): Promise<{ ok: true; session: null }> {
    return this.request('POST', '/api/v1/cast/stop', {});
  }

  public addManualCastDevice(name: string, ip: string, port = 5555): Promise<{ ok: true; device: ICastDevice; devices: ICastDevice[] }> {
    return this.request('POST', '/api/v1/cast/manual', { name, ip, port });
  }

  public removeManualCastDevice(ip: string): Promise<{ ok: true; devices: ICastDevice[] }> {
    return this.request('DELETE', `/api/v1/cast/manual/${encodeURIComponent(ip)}`);
  }

  /* --- Store & Moduli --- */
  public getStoreOverview(opts: { refresh?: boolean; markSeen?: boolean } = {}): Promise<IStoreOverview> {
    const params = new URLSearchParams();
    if (opts.refresh) params.set('refresh', '1');
    if (opts.markSeen) params.set('mark_seen', '1');
    const qs = params.toString();
    return this.request('GET', `/api/v1/store/overview${qs ? `?${qs}` : ''}`);
  }

  public installStoreModule(moduleId: string): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/install', { module_id: moduleId });
  }

  public updateAllStoreModules(): Promise<{
    ok: true;
    updated: string[];
    failed: Array<{ id: string; error: string }>;
    overview: IStoreOverview;
  }> {
    return this.request('POST', '/api/v1/store/update-all', {});
  }

  public uninstallStoreModule(moduleId: string): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/uninstall', { module_id: moduleId });
  }

  public installStoreModuleZip(zipPath: string, sigB64 = ''): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/install-zip', { zip_path: zipPath, sig_b64: sigB64 });
  }

  public getStoreModuleIconUrl(moduleId: string): string {
    if (!this.isConfigured() || !moduleId) return '';
    return `${this.baseUrl}/api/v1/store/icon?id=${encodeURIComponent(moduleId)}&token=${encodeURIComponent(this.token)}`;
  }

  public getGenericModuleHome(moduleId: string): Promise<{ ok: true; items: Array<Record<string, unknown>> }> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/home`);
  }

  public searchGenericModule(moduleId: string, query: string): Promise<{ ok: true; items: Array<Record<string, unknown>> }> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/search?q=${encodeURIComponent(query)}`);
  }

  public resolveGenericModule(moduleId: string, mediaId: string): Promise<Record<string, unknown>> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/resolve?id=${encodeURIComponent(mediaId)}`);
  }
}

export const scenaClient = new ScenaApiClient();
```

## FILE: src/shared/components/AppShell/AppShell.module.css
```css
.shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background-color: var(--bg-color);
}

.topBar {
  position: sticky;
  top: 0;
  z-index: 4;
  height: var(--topbar-height);
  background-color: var(--card-bg-color);
  box-shadow: 0 2px 1px 0 var(--primary-shadow-color);
  display: grid;
  grid-template-columns: 1fr 440px 1fr;
  align-items: center;
  padding: 0 12px;
  gap: 12px;
}

.topLeft {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.hamburgerBtn {
  width: 40px;
  height: 40px;
  border-radius: 50%;
  border: none;
  background: transparent;
  color: var(--primary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: background-color 150ms ease;
}

.hamburgerBtn:hover {
  background-color: var(--side-nav-hover-color);
}

.navArrowBtn {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  border: none;
  background: transparent;
  color: var(--secondary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: background-color 150ms ease, color 150ms ease;
}

.navArrowBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.sectionHomeBtn {
  height: 30px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
  transition: border-color 150ms ease, background-color 150ms ease;
}

.sectionHomeBtn:hover {
  border-color: var(--accent-fg);
  background-color: var(--side-nav-hover-color);
}

.brandTrigger {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: none;
  background: transparent;
  padding: 4px 8px;
  border-radius: 6px;
  min-width: 0;
}

.brandTrigger:hover {
  background-color: var(--side-nav-hover-color);
}

.brandLogo {
  width: 24px;
  height: 24px;
  object-fit: contain;
  flex-shrink: 0;
}

.sectionLabel {
  font-size: 14px;
  font-weight: 600;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.searchForm {
  width: 100%;
  max-width: 440px;
  height: 38px;
  display: flex;
  align-items: center;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  padding: 0 8px 0 12px;
  gap: 6px;
  transition: border-color 150ms ease;
}

.searchForm:focus-within {
  border-color: var(--accent-fg);
}

.searchInput {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: none;
  background: transparent;
  color: var(--primary-text-color);
  outline: none;
}

.searchInput::placeholder {
  color: var(--tertiary-text-color);
}

.shortcutBadge {
  height: 22px;
  padding: 0 6px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--tertiary-text-color);
  font-size: 11px;
  font-weight: 500;
  flex-shrink: 0;
}

.shortcutBadge:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.searchIconBtn {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.searchIconBtn:hover {
  color: var(--primary-text-color);
  background-color: var(--side-nav-hover-color);
}

.topRight {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  min-width: 0;
}

.wpPill {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  transition: border-color 150ms ease;
}

.wpPill:hover {
  border-color: var(--accent-fg);
}

.wpPillConnected {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.wpDot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--tertiary-text-color);
  flex-shrink: 0;
}

.wpDotConnected {
  background-color: var(--success-color);
}

.wpDotReconnecting {
  background-color: var(--warning-color);
}

.iconActionBtn {
  position: relative;
  width: 36px;
  height: 36px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--secondary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.iconActionBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.iconActionBtnActive {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
  border-color: var(--border-subtle-color);
}

.updatesWrap {
  position: relative;
}

.updatesBadge {
  position: absolute;
  top: 2px;
  right: 1px;
  min-width: 18px;
  height: 18px;
  padding: 0 4px;
  border-radius: 999px;
  background-color: var(--accent);
  color: #ffffff;
  font-size: 10px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  line-height: 1;
}

.updatesPopover {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  width: 390px;
  max-width: calc(100vw - 24px);
  max-height: 78vh;
  display: flex;
  flex-direction: column;
  z-index: 60;
  box-shadow: 0 12px 32px rgb(0 0 0 / 45%);
  overflow: hidden;
}

.updatesHeader {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--border-subtle-color);
  font-size: 14px;
}

.updatesBody {
  padding: 12px 14px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.updatesSection {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.updatesSectionTitle {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--tertiary-text-color);
}

.updatesSubLabel {
  font-size: 11px;
  font-weight: 600;
  color: var(--tertiary-text-color);
  margin-top: 4px;
}

.updateItemCard {
  padding: 10px 12px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.updateItemTop {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.updateItemName {
  font-size: 13px;
  font-weight: 600;
  color: var(--primary-text-color);
}

.updateItemVer {
  font-size: 11.5px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.updateChangelog {
  font-size: 12px;
  line-height: 1.45;
  color: var(--secondary-text-color);
  white-space: pre-wrap;
  max-height: 140px;
  overflow-y: auto;
  padding-top: 6px;
  border-top: 1px solid var(--border-subtle-color);
}

.updatePillAccent {
  font-size: 11px;
  font-weight: 700;
  padding: 3px 8px;
  border-radius: 999px;
  background-color: var(--accent);
  color: #ffffff;
  white-space: nowrap;
}

.updatePillOk {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--success-color);
  white-space: nowrap;
}

.updateEmptyNote {
  font-size: 12.5px;
  color: var(--secondary-text-color);
}

.installedChangelogList {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 2px;
}

.installedMiniRow {
  padding: 8px 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.installedMiniHead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.installedMiniName {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--primary-text-color);
}

.installedMiniNotes {
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--tertiary-text-color);
}

.updatesFooter {
  padding: 10px 14px;
  border-top: 1px solid var(--border-subtle-color);
  display: flex;
  justify-content: flex-end;
}

.bookmarkBadge {
  position: absolute;
  top: 2px;
  right: 1px;
  min-width: 18px;
  height: 18px;
  padding: 0 4px;
  border-radius: 9px;
  background-color: var(--success-color);
  color: var(--primary-color-text);
  font-size: 11px;
  font-weight: 600;
  line-height: 18px;
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.themeGroup {
  display: inline-flex;
  align-items: center;
  height: 32px;
  padding: 2px;
  border-radius: 6px;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  gap: 2px;
}

.themeBtn {
  height: 26px;
  padding: 0 8px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--tertiary-text-color);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}

.themeBtn:hover {
  color: var(--primary-text-color);
}

.themeBtnActive {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.themeBtnActive:hover {
  color: var(--primary-color-text);
}

.bodyRow {
  flex: 1;
  display: flex;
  min-height: calc(100vh - var(--topbar-height));
}

/* SideNav bilanciata: blocco sorgenti in alto e utility ancorate in basso (zero spazi morti) */
.sideNav {
  position: sticky;
  top: var(--topbar-height);
  height: calc(100vh - var(--topbar-height));
  z-index: 3;
  flex-shrink: 0;
  background-color: var(--side-nav-color);
  box-shadow: 1px -1px 1px -1px var(--primary-shadow-color);
  overflow-y: auto;
  overflow-x: hidden;
  padding: 10px 0;
  transition: width 150ms ease-in-out;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}

.sideNavExpanded {
  width: var(--sidenav-expanded-width);
}

.sideNavCompact {
  width: var(--sidenav-compact-width);
}

.navTopGroup {
  display: flex;
  flex-direction: column;
}

.navBottomGroup {
  margin-top: auto;
  display: flex;
  flex-direction: column;
}

.navList {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.navItem {
  position: relative;
  display: flex;
  align-items: center;
  width: 100%;
  border: none;
  background: transparent;
  color: var(--secondary-text-color);
  text-decoration: none;
  transition: background-color 150ms ease, color 150ms ease;
}

.navItem:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
  text-decoration: none;
}

.navItemActive {
  background-color: var(--side-nav-active-color);
  color: var(--primary-text-color);
}

.navItemActive::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: linear-gradient(180deg, #c084fc, #7c3aed);
  box-shadow: 0 0 10px rgb(168 85 247 / 65%);
}

.navAppIcon {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  object-fit: contain;
  flex-shrink: 0;
}

.storeSideBadge {
  margin-inline-start: auto;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: linear-gradient(135deg, #7c3aed, #a855f7);
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
  text-align: center;
  box-shadow: 0 0 10px rgb(168 85 247 / 50%);
}

.navItemExpanded {
  height: 44px;
  padding: 0 16px;
  justify-content: flex-start;
}

.navItemCompact {
  min-height: 56px;
  padding: 8px 4px;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
}

.navLabelExpanded {
  margin-inline-start: 12px;
  font-size: 15px;
  font-weight: 400;
  line-height: 1.2;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.navLabelCompact {
  font-size: 11px;
  font-weight: 400;
  line-height: 1.2;
  text-align: center;
  max-width: 72px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.navDivider {
  height: 1px;
  width: 86%;
  margin: 8px auto;
  background-color: var(--border-subtle-color);
  border: none;
}

.contentArea {
  flex: 1;
  min-width: 0;
  padding: 20px 24px 32px;
  overflow-x: hidden;
  display: flex;
  justify-content: center;
}

.contentInner {
  width: 100%;
  max-width: 1480px;
  margin: 0 auto;
}

@media (max-width: 960px) {
  .topBar {
    grid-template-columns: auto 1fr auto;
  }

  .themeGroup {
    display: none;
  }
}
```

## FILE: src/shared/components/AppShell/AppShell.tsx
```tsx
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  CheckCircle2,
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
  onInstallCoreUpdate?: () => void;
  onInstallModuleUpdate?: (moduleId: string) => void;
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
  coreUpdate,
  isWatchPartyActive = false,
  updatingModuleId = '',
  onCheckAllUpdates,
  onInstallCoreUpdate,
  onInstallModuleUpdate,
  onThemeChange,
}: IAppShellProps) {
  const installedApps = storeOverview?.installed || [];
  const moduleUpdates = storeOverview?.updates || [];
  const storeBadgeCount = storeOverview?.badge_count || 0;
  const location = useLocation();
  const navigate = useNavigate();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [updatesOpen, setUpdatesOpen] = useState(false);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const updatesWrapRef = useRef<HTMLDivElement | null>(null);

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

          <div className={styles.updatesWrap} ref={updatesWrapRef}>
            <button
              type="button"
              className={`${styles.iconActionBtn} ${updatesOpen ? styles.iconActionBtnActive : ''}`}
              onClick={() => setUpdatesOpen((v) => !v)}
              aria-label={`Aggiornamenti${totalPendingUpdates > 0 ? ` (${totalPendingUpdates} disponibili)` : ''}`}
              aria-expanded={updatesOpen}
              title="Aggiornamenti SCENA e App (novità e changelog)"
            >
              <Download size={18} />
              {totalPendingUpdates > 0 ? <span className={styles.updatesBadge}>{totalPendingUpdates}</span> : null}
            </button>

            {updatesOpen ? (
              <div className={`ft-card ${styles.updatesPopover}`} role="dialog" aria-label="Centro aggiornamenti">
                <div className={styles.updatesHeader}>
                  <strong>Aggiornamenti</strong>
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
                              : `Versione attuale: v${coreUpdate?.currentVersion || storeOverview?.core_version || '0.1.2'}`}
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
                            Riavvia e aggiorna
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
```

## FILE: src/shared/components/AppShell/index.ts
```typescript
export { AppShell } from './AppShell';
```

## FILE: src/shared/components/CommandPalette/CommandPalette.module.css
```css
.backdrop {
  position: fixed;
  inset: 0;
  z-index: 30;
  background-color: rgb(0 0 0 / 60%);
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 76px 16px 16px;
}

.dialog {
  width: 100%;
  max-width: 560px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 8px;
  box-shadow: 0 10px 28px var(--primary-shadow-color);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.inputRow {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 14px;
  height: 48px;
  border-bottom: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
}

.input {
  flex: 1;
  min-width: 0;
  border: none;
  background: transparent;
  color: var(--primary-text-color);
  font-size: 14px;
  outline: none;
}

.input::placeholder {
  color: var(--tertiary-text-color);
}

.escTag {
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  color: var(--tertiary-text-color);
  background-color: var(--card-bg-color);
}

.list {
  max-height: 360px;
  overflow-y: auto;
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.item {
  width: 100%;
  border: none;
  border-radius: 6px;
  padding: 9px 12px;
  background: transparent;
  color: var(--primary-text-color);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  text-align: left;
  transition: background-color 120ms ease;
}

.item:hover,
.itemActive {
  background-color: var(--side-nav-active-color);
}

.itemLeft {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.itemIcon {
  color: var(--accent-fg);
  flex-shrink: 0;
}

.itemLabel {
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.itemHint {
  font-size: 12px;
  color: var(--tertiary-text-color);
  flex-shrink: 0;
}
```

## FILE: src/shared/components/CommandPalette/CommandPalette.tsx
```tsx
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
```

## FILE: src/shared/components/CommandPalette/index.ts
```typescript
export { CommandPalette } from './CommandPalette';
```

## FILE: src/shared/components/ErrorCard/ErrorCard.module.css
```css
.card {
  max-width: 480px;
  width: 100%;
  margin: 32px auto;
  padding: 24px;
  border-radius: 6px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  box-shadow: 0 1px 2px var(--card-shadow-color);
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 12px;
}

.warning {
  border-color: var(--warning-color);
}

.destructive {
  border-color: var(--destructive-color);
}

.neutral {
  border-color: var(--border-subtle-color);
}

.icon {
  color: var(--tertiary-text-color);
}

.warning .icon {
  color: var(--warning-color);
}

.destructive .icon {
  color: var(--destructive-color);
}

.title {
  font-size: 16px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--primary-text-color);
}

.detail {
  font-size: 14px;
  line-height: 1.45;
  color: var(--secondary-text-color);
}

.urlHint {
  font-size: 12px;
  color: var(--tertiary-text-color);
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 4px;
  padding: 4px 8px;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 10px;
  margin-top: 6px;
}
```

## FILE: src/shared/components/ErrorCard/ErrorCard.tsx
```tsx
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
```

## FILE: src/shared/components/ErrorCard/index.ts
```typescript
export { ErrorCard } from './ErrorCard';
export type { ErrorCardVariant } from './ErrorCard';
```

## FILE: src/shared/components/MediaCard/index.ts
```typescript
export { MediaCard } from './MediaCard';
```

## FILE: src/shared/components/MediaCard/MediaCard.module.css
```css
.card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  background-color: var(--card-bg-color);
  background-image: var(--purple-sheen);
  border: 1px solid var(--purple-outline);
  border-radius: 10px;
  padding: 10px;
  transition: transform 160ms ease, border-color 160ms ease, box-shadow 160ms ease;
}

.card:hover {
  transform: translateY(-2px);
  border-color: var(--purple-outline-hover);
  box-shadow: var(--purple-glow);
}

.thumbButton {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  padding: 0;
  border: none;
  border-radius: 4px;
  overflow: hidden;
  background-color: var(--search-bar-color);
  display: block;
  text-align: left;
}

.thumbButton:hover {
  outline: 2px solid var(--accent-fg);
  outline-offset: -2px;
}

.thumbImg {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.thumbFallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--tertiary-text-color);
  font-size: 12px;
}

.badge {
  position: absolute;
  right: 6px;
  bottom: 6px;
  border-radius: 4px;
  padding: 3px 5px;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.2;
  background-color: var(--secondary-card-bg-color);
  color: var(--on-media-text-color);
  font-variant-numeric: tabular-nums;
}

.badgeLive {
  background-color: var(--live-color);
  color: var(--on-media-text-color);
}

.progress {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  width: 100%;
  height: 3px;
  appearance: none;
  border: none;
  background-color: transparent;
}

.progress::-webkit-progress-bar {
  background-color: transparent;
}

.progress::-webkit-progress-value {
  background-color: var(--accent-fg);
}

.body {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.textCol {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.titleBtn {
  padding: 0;
  border: none;
  background: transparent;
  text-align: left;
  font-size: 14px;
  font-weight: 500;
  line-height: 1.3;
  color: var(--primary-text-color);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.titleBtn:hover {
  color: var(--accent-fg);
}

.subtitle {
  font-size: 12px;
  line-height: 1.35;
  color: var(--secondary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.meta {
  font-size: 12px;
  line-height: 1.35;
  color: var(--tertiary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-variant-numeric: tabular-nums;
}

.bookmarkBtn {
  width: 30px;
  height: 30px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: border-color 150ms ease, color 150ms ease, background-color 150ms ease;
}

.bookmarkBtn:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.bookmarkBtnSaved {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.bookmarkBtnSaved:hover {
  color: var(--primary-color-text);
}
```

## FILE: src/shared/components/MediaCard/MediaCard.tsx
```tsx
import { Bookmark } from 'lucide-react';
import styles from './MediaCard.module.css';

interface IMediaCardProps {
  title: string;
  subtitle?: string;
  meta?: string;
  thumbnailUrl?: string;
  badgeText?: string;
  isLive?: boolean;
  progressPercent?: number;
  isBookmarked?: boolean;
  onOpen: () => void;
  onToggleBookmark?: () => void;
}

export function MediaCard({
  title,
  subtitle,
  meta,
  thumbnailUrl,
  badgeText,
  isLive = false,
  progressPercent = 0,
  isBookmarked = false,
  onOpen,
  onToggleBookmark,
}: IMediaCardProps) {
  return (
    <article className={styles.card}>
      <button type="button" className={styles.thumbButton} onClick={onOpen} aria-label={`Riproduci ${title}`}>
        {thumbnailUrl ? (
          <img className={styles.thumbImg} src={thumbnailUrl} alt={title} loading="lazy" decoding="async" />
        ) : (
          <div className={styles.thumbFallback}>Anteprima non disponibile</div>
        )}

        {badgeText ? (
          <span className={`${styles.badge} ${isLive ? styles.badgeLive : ''}`}>{badgeText}</span>
        ) : null}

        {progressPercent > 0 ? (
          <progress className={styles.progress} value={Math.min(100, Math.max(0, progressPercent))} max={100} />
        ) : null}
      </button>

      <div className={styles.body}>
        <div className={styles.textCol}>
          <button type="button" className={styles.titleBtn} onClick={onOpen} title={title}>
            {title}
          </button>
          {subtitle ? <p className={styles.subtitle}>{subtitle}</p> : null}
          {meta ? <p className={styles.meta}>{meta}</p> : null}
        </div>

        {onToggleBookmark ? (
          <button
            type="button"
            className={`${styles.bookmarkBtn} ${isBookmarked ? styles.bookmarkBtnSaved : ''}`}
            onClick={onToggleBookmark}
            aria-label={isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}
            title={isBookmarked ? 'Salvato nei Bookmark' : 'Salva nei Bookmark'}
          >
            <Bookmark size={15} fill={isBookmarked ? 'currentColor' : 'none'} />
          </button>
        ) : null}
      </div>
    </article>
  );
}
```

## FILE: src/shared/components/PosterCard/index.ts
```typescript
export { PosterCard } from './PosterCard';
```

## FILE: src/shared/components/PosterCard/PosterCard.module.css
```css
.card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  background-color: var(--card-bg-color);
  background-image: var(--purple-sheen);
  border: 1px solid var(--purple-outline);
  border-radius: 10px;
  padding: 8px;
  transition: transform 160ms ease, border-color 160ms ease, box-shadow 160ms ease;
}

.card:hover {
  transform: translateY(-2px);
  border-color: var(--purple-outline-hover);
  box-shadow: var(--purple-glow);
}

.posterBtn {
  position: relative;
  width: 100%;
  aspect-ratio: 2 / 3;
  padding: 0;
  border: none;
  border-radius: 4px;
  overflow: hidden;
  background-color: var(--search-bar-color);
  display: block;
}

.posterBtn:hover {
  outline: 2px solid var(--accent-fg);
  outline-offset: -2px;
}

.posterImg {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.posterFallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 8px;
  text-align: center;
  color: var(--tertiary-text-color);
  font-size: 12px;
}

.badge {
  position: absolute;
  top: 6px;
  right: 6px;
  border-radius: 4px;
  padding: 2px 5px;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.2;
  background-color: var(--secondary-card-bg-color);
  color: var(--on-media-text-color);
}

.badgeUpcoming {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.statusBadge {
  position: absolute;
  top: 6px;
  left: 6px;
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.25;
  background-color: var(--secondary-card-bg-color);
  color: var(--on-media-text-color);
}

.statusCompleted {
  background-color: #2e7d32;
  color: #ffffff;
}

.statusOngoing {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.statusUpcoming {
  background-color: #b45309;
  color: #ffffff;
}

.scoreBadge {
  position: absolute;
  bottom: 6px;
  left: 6px;
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 11px;
  font-weight: 600;
  background-color: rgb(0 0 0 / 78%);
  color: #facc15;
  font-variant-numeric: tabular-nums;
}

.subMeta {
  font-size: 11px;
  line-height: 1.3;
  color: var(--secondary-text-color);
  opacity: 0.85;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.footer {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 6px;
}

.textCol {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.titleBtn {
  padding: 0;
  border: none;
  background: transparent;
  text-align: left;
  font-size: 14px;
  font-weight: 500;
  line-height: 1.3;
  color: var(--primary-text-color);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.titleBtn:hover {
  color: var(--accent-fg);
}

.meta {
  font-size: 12px;
  line-height: 1.35;
  color: var(--tertiary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.footerActions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.bookmarkBtn {
  width: 28px;
  height: 28px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.bookmarkBtn:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.bookmarkBtnSaved {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}

.bookmarkBtnSaved:hover {
  color: var(--primary-color-text);
}

.trackBtnActive {
  background-color: var(--success-color);
  border-color: var(--success-color);
  color: #ffffff;
}

.trackBtnActive:hover {
  color: #ffffff;
}
```

## FILE: src/shared/components/PosterCard/PosterCard.tsx
```tsx
import { Bell, BellRing, Bookmark } from 'lucide-react';
import styles from './PosterCard.module.css';

interface IPosterCardProps {
  title: string;
  meta?: string;
  subMeta?: string;
  posterUrl?: string;
  badgeText?: string;
  statusBadge?: string;
  scoreText?: string;
  isUpcoming?: boolean;
  isBookmarked?: boolean;
  isTracking?: boolean;
  trackTitle?: string;
  onOpen: () => void;
  onToggleBookmark?: () => void;
  onToggleTrack?: () => void;
}

export function PosterCard({
  title,
  meta,
  subMeta,
  posterUrl,
  badgeText,
  statusBadge,
  scoreText,
  isUpcoming = false,
  isBookmarked = false,
  isTracking = false,
  trackTitle,
  onOpen,
  onToggleBookmark,
  onToggleTrack,
}: IPosterCardProps) {
  const statusLow = (statusBadge || '').toLowerCase();
  const statusClass =
    statusLow.includes('complet')
      ? styles.statusCompleted
      : statusLow.includes('corso')
        ? styles.statusOngoing
        : statusLow.includes('arrivo')
          ? styles.statusUpcoming
          : '';

  return (
    <article className={styles.card}>
      <button type="button" className={styles.posterBtn} onClick={onOpen} aria-label={`Apri ${title}`}>
        {posterUrl ? (
          <img className={styles.posterImg} src={posterUrl} alt={title} loading="lazy" decoding="async" />
        ) : (
          <div className={styles.posterFallback}>{title}</div>
        )}
        {statusBadge ? (
          <span className={`${styles.statusBadge} ${statusClass}`}>{statusBadge}</span>
        ) : null}
        {badgeText ? (
          <span className={`${styles.badge} ${isUpcoming ? styles.badgeUpcoming : ''}`}>{badgeText}</span>
        ) : null}
        {scoreText ? <span className={styles.scoreBadge}>{scoreText}</span> : null}
      </button>

      <div className={styles.footer}>
        <div className={styles.textCol}>
          <button type="button" className={styles.titleBtn} onClick={onOpen} title={title}>
            {title}
          </button>
          {meta ? <p className={styles.meta}>{meta}</p> : null}
          {subMeta ? <p className={styles.subMeta} title={subMeta}>{subMeta}</p> : null}
        </div>

        {onToggleTrack || onToggleBookmark ? (
          <div className={styles.footerActions}>
            {onToggleTrack ? (
              <button
                type="button"
                className={`${styles.bookmarkBtn} ${isTracking ? styles.trackBtnActive : ''}`}
                onClick={onToggleTrack}
                aria-label={isTracking ? 'Disattiva tracking nuove uscite' : trackTitle || 'Segui nuovi episodi in Bookmark'}
                title={isTracking ? 'Tracking attivo: nuove uscite in Bookmark' : trackTitle || 'Segui nuovi episodi in Bookmark'}
              >
                {isTracking ? <BellRing size={14} /> : <Bell size={14} />}
              </button>
            ) : null}
            {onToggleBookmark ? (
              <button
                type="button"
                className={`${styles.bookmarkBtn} ${isBookmarked ? styles.bookmarkBtnSaved : ''}`}
                onClick={onToggleBookmark}
                aria-label={isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}
                title={isBookmarked ? 'Salvato nei Bookmark' : 'Salva nei Bookmark'}
              >
                <Bookmark size={14} fill={isBookmarked ? 'currentColor' : 'none'} />
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </article>
  );
}
```

## FILE: src/shared/components/SkeletonGrid/index.ts
```typescript
export { SkeletonGrid } from './SkeletonGrid';
```

## FILE: src/shared/components/SkeletonGrid/SkeletonGrid.module.css
```css
.grid16x9 {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}

.grid2x3 {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: 12px;
}

.gridMatch {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 12px;
}

.card {
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.thumb16x9 {
  width: 100%;
  aspect-ratio: 16 / 9;
  border-radius: 4px;
  background-color: var(--border-subtle-color);
  opacity: 0.45;
}

.thumb2x3 {
  width: 100%;
  aspect-ratio: 2 / 3;
  border-radius: 4px;
  background-color: var(--border-subtle-color);
  opacity: 0.45;
}

.lineLong {
  height: 14px;
  width: 85%;
  border-radius: 3px;
  background-color: var(--border-subtle-color);
  opacity: 0.45;
}

.lineShort {
  height: 12px;
  width: 55%;
  border-radius: 3px;
  background-color: var(--border-subtle-color);
  opacity: 0.35;
}

.matchBox {
  height: 104px;
  border-radius: 6px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  padding: 12px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}
```

## FILE: src/shared/components/SkeletonGrid/SkeletonGrid.tsx
```tsx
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
```

## FILE: src/shared/components/SportMatchCard/index.ts
```typescript
export { SportFlagImg, SportMatchCard, SportTeamCrest } from './SportMatchCard';
```

## FILE: src/shared/components/SportMatchCard/SportMatchCard.module.css
```css
.card {
  background-color: var(--card-bg-color);
  background-image: var(--purple-sheen);
  border: 1px solid var(--purple-outline);
  border-radius: 10px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 10px;
  transition: transform 160ms ease, border-color 160ms ease, box-shadow 160ms ease;
}

.card:hover {
  transform: translateY(-2px);
  border-color: var(--purple-outline-hover);
  box-shadow: var(--purple-glow);
}

.topRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.leagueRow {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.countryFlag {
  width: 18px;
  height: 13px;
  object-fit: cover;
  border-radius: 2px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  flex-shrink: 0;
}

.leagueLogo {
  width: 16px;
  height: 16px;
  object-fit: contain;
  flex-shrink: 0;
}

.league {
  font-size: 12px;
  color: var(--tertiary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.statusBadge {
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.2;
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.statusLive {
  background-color: var(--live-color);
  color: var(--on-media-text-color);
}

.teams {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.teamRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.teamInfo {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.teamLogo {
  width: 26px;
  height: 26px;
  object-fit: contain;
  flex-shrink: 0;
  border-radius: 3px;
}

.teamFlag {
  width: 16px;
  height: 11px;
  object-fit: cover;
  border-radius: 2px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  flex-shrink: 0;
}

.teamCrestFallback {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background-color: var(--search-bar-color);
  border: 1px solid var(--border-subtle-color);
  color: var(--accent-fg);
  font-size: 9px;
  font-weight: 600;
  letter-spacing: 0.02em;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.teamName {
  font-size: 14px;
  font-weight: 500;
  color: var(--primary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.score {
  font-size: 14px;
  font-weight: 600;
  color: var(--primary-text-color);
  font-variant-numeric: tabular-nums;
  min-width: 20px;
  text-align: right;
}

.bottomRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle-color);
}

.meta {
  font-size: 12px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.watchBtn {
  height: 30px;
  padding: 0 12px;
  font-size: 13px;
}

.bookmarkBtn {
  width: 30px;
  height: 30px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--tertiary-text-color);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.bookmarkBtn:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.bookmarkBtnSaved {
  background-color: var(--primary-color);
  border-color: var(--primary-color);
  color: var(--primary-color-text);
}
```

## FILE: src/shared/components/SportMatchCard/SportMatchCard.tsx
```tsx
import { useEffect, useState } from 'react';
import { BarChart2, Bookmark, Play } from 'lucide-react';
import type { ISportMatch } from '@/shared/types/scena.types';
import styles from './SportMatchCard.module.css';

interface ISportMatchCardProps {
  match: ISportMatch;
  isBookmarked?: boolean;
  onWatch: () => void;
  onDetails?: () => void;
  onToggleBookmark?: () => void;
}

function getInitials(name: string): string {
  const words = name
    .replace(/[^a-zA-Z0-9\s]/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return 'VS';
  if (words.length === 1) return words[0].slice(0, 3).toUpperCase();
  return words
    .slice(0, 3)
    .map((w) => w[0])
    .join('')
    .toUpperCase();
}

export function SportTeamCrest({
  logoUrl,
  name,
  size = 26,
}: {
  logoUrl?: string;
  name: string;
  size?: number;
}) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [logoUrl]);

  if (logoUrl && !failed) {
    return (
      <img
        className={styles.teamLogo}
        style={{ width: size, height: size }}
        src={logoUrl}
        alt={name}
        loading="lazy"
        decoding="async"
        onError={() => setFailed(true)}
      />
    );
  }

  return (
    <span
      className={styles.teamCrestFallback}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      {getInitials(name)}
    </span>
  );
}

export function SportFlagImg({
  flagUrl,
  alt = '',
  compact = false,
}: {
  flagUrl?: string;
  alt?: string;
  compact?: boolean;
}) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [flagUrl]);

  if (!flagUrl || failed) return null;
  return (
    <img
      className={compact ? styles.teamFlag : styles.countryFlag}
      src={flagUrl}
      alt={alt}
      title={alt || undefined}
      loading="lazy"
      decoding="async"
      onError={() => setFailed(true)}
    />
  );
}

export function SportMatchCard({
  match,
  isBookmarked = false,
  onWatch,
  onDetails,
  onToggleBookmark,
}: ISportMatchCardProps) {
  const hasTeams = Boolean(match.home_name && match.away_name);
  const showDistinctLeagueLogo = Boolean(match.league_logo && match.league_logo !== match.country_flag);
  const badgeText = match.is_live
    ? `LIVE${match.minute_str ? ` · ${match.minute_str}` : ''}`
    : match.is_finished
      ? 'Terminata'
      : match.date_str || match.time_str;

  return (
    <article className={styles.card}>
      <div className={styles.topRow}>
        <div className={styles.leagueRow}>
          <SportFlagImg flagUrl={match.country_flag} alt={match.country_name} />
          {showDistinctLeagueLogo ? (
            <img
              className={styles.leagueLogo}
              src={match.league_logo}
              alt=""
              loading="lazy"
              decoding="async"
              onError={(e) => {
                (e.currentTarget as HTMLImageElement).style.display = 'none';
              }}
            />
          ) : null}
          <span
            className={styles.league}
            title={[match.country_name, match.sport_name, match.league_name].filter(Boolean).join(' · ')}
          >
            {match.sport_name}
            {match.league_name ? ` · ${match.league_name}` : ''}
          </span>
        </div>
        <span className={`${styles.statusBadge} ${match.is_live ? styles.statusLive : ''}`}>
          {badgeText}
        </span>
      </div>

      <div className={styles.teams}>
        {hasTeams ? (
          <>
            <div className={styles.teamRow}>
              <div className={styles.teamInfo}>
                <SportTeamCrest logoUrl={match.home_logo} name={match.home_name} size={26} />
                <span className={styles.teamName} title={match.home_name}>
                  {match.home_name}
                </span>
                <SportFlagImg flagUrl={match.home_flag} alt="" compact />
              </div>
              <span className={styles.score}>{match.home_score ?? '-'}</span>
            </div>
            <div className={styles.teamRow}>
              <div className={styles.teamInfo}>
                <SportTeamCrest logoUrl={match.away_logo} name={match.away_name} size={26} />
                <span className={styles.teamName} title={match.away_name}>
                  {match.away_name}
                </span>
                <SportFlagImg flagUrl={match.away_flag} alt="" compact />
              </div>
              <span className={styles.score}>{match.away_score ?? '-'}</span>
            </div>
          </>
        ) : (
          <div className={styles.teamRow}>
            <div className={styles.teamInfo}>
              <SportTeamCrest
                logoUrl={match.home_logo || match.country_flag}
                name={match.event_title}
                size={26}
              />
              <span className={styles.teamName} title={match.event_title}>
                {match.event_title}
              </span>
              <SportFlagImg flagUrl={match.home_flag} alt="" compact />
            </div>
          </div>
        )}
      </div>

      <div className={styles.bottomRow}>
        <span className={styles.meta}>
          {match.has_stream ? `${Math.max(1, match.streams_count)} feed disponibili` : 'In attesa di feed'}
        </span>
        <div className={styles.actions}>
          {onDetails ? (
            <button
              type="button"
              className={styles.bookmarkBtn}
              onClick={onDetails}
              title="Statistiche, eventi e formazioni (VAZN)"
              aria-label="Dettagli evento"
            >
              <BarChart2 size={14} />
            </button>
          ) : null}
          {onToggleBookmark ? (
            <button
              type="button"
              className={`${styles.bookmarkBtn} ${isBookmarked ? styles.bookmarkBtnSaved : ''}`}
              onClick={onToggleBookmark}
              aria-label={isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}
            >
              <Bookmark size={14} fill={isBookmarked ? 'currentColor' : 'none'} />
            </button>
          ) : null}
          <button
            type="button"
            className={`sc-btn-primary ${styles.watchBtn}`}
            onClick={onWatch}
            disabled={!match.has_stream && !match.is_live}
          >
            <Play size={13} />
            Guarda
          </button>
        </div>
      </div>
    </article>
  );
}
```

## FILE: src/shared/components/StartupScreen/index.ts
```typescript
export { StartupScreen } from './StartupScreen';
```

## FILE: src/shared/components/StartupScreen/StartupScreen.module.css
```css
.overlay {
  min-height: 100vh;
  width: 100%;
  background-color: var(--bg-color);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 24px;
}

.brandRow {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 20px;
}

.logo {
  width: 64px;
  height: 64px;
  object-fit: contain;
  display: block;
}

.wordmark {
  height: 28px;
  width: auto;
  object-fit: contain;
  display: block;
}

.progress {
  width: 240px;
  height: 3px;
  appearance: none;
  border: none;
  border-radius: 2px;
  overflow: hidden;
  background-color: var(--card-bg-color);
  margin-bottom: 12px;
}

.progress::-webkit-progress-bar {
  background-color: var(--card-bg-color);
}

.progress::-webkit-progress-value {
  background-color: var(--accent-fg);
  transition: width 150ms ease;
}

.status {
  height: 18px;
  max-width: 360px;
  font-size: 12px;
  font-weight: 400;
  line-height: 1.35;
  color: var(--tertiary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  text-align: center;
}

.errorBox {
  margin-top: 20px;
  max-width: 480px;
  width: 100%;
  padding: 24px;
  border: 1px solid var(--destructive-color);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.errorDetail {
  font-size: 12px;
  color: var(--secondary-text-color);
  word-break: break-word;
}
```

## FILE: src/shared/components/StartupScreen/StartupScreen.tsx
```tsx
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
```

## FILE: src/shared/components/WatchHistorySection/index.ts
```typescript
export { WatchHistorySection } from './WatchHistorySection';
```

## FILE: src/shared/components/WatchHistorySection/WatchHistorySection.module.css
```css
.wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.headerLeft {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.title {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  color: var(--primary-text-color);
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.countPill {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--purple-badge-bg);
  color: var(--purple-badge-fg);
  border: 1px solid var(--purple-outline);
}

.headerRight {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.filterGroup {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  border-radius: 10px;
  background: var(--card-bg-color);
  border: 1px solid var(--purple-outline);
}

.filterBtn {
  border: 0;
  background: transparent;
  color: var(--secondary-text-color);
  font-size: 12px;
  font-weight: 600;
  padding: 5px 10px;
  border-radius: 7px;
  cursor: pointer;
  transition: background 140ms ease, color 140ms ease;
}

.filterBtn:hover {
  color: var(--primary-text-color);
}

.filterBtnActive {
  background: var(--purple-badge-bg);
  color: var(--purple-badge-fg);
}

.disabledBanner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 16px;
  border-radius: 12px;
  border: 1px solid var(--purple-outline);
  background: var(--purple-badge-bg);
  color: var(--primary-text-color);
  font-size: 13px;
}

.gridWide {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(265px, 1fr));
  gap: 16px;
}

.gridPoster {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(185px, 1fr));
  gap: 16px;
}

.card {
  position: relative;
  display: flex;
  flex-direction: column;
  border-radius: 12px;
  overflow: hidden;
  background: var(--card-bg-color);
  border: 1px solid var(--purple-outline);
  box-shadow: 0 2px 10px var(--card-shadow-color);
  transition: transform 160ms ease, border-color 160ms ease, box-shadow 160ms ease;
}

.card:hover {
  transform: translateY(-2px);
  border-color: var(--purple-outline-hover);
  box-shadow: var(--purple-glow);
}

.thumbBtn {
  position: relative;
  display: block;
  width: 100%;
  padding: 0;
  border: 0;
  background: #14121d;
  cursor: pointer;
  overflow: hidden;
}

.aspectWide {
  aspect-ratio: 16 / 9;
}

.aspectPoster {
  aspect-ratio: 2 / 3;
}

.thumbImg {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.thumbFallback {
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  padding: 12px;
  font-size: 13px;
  font-weight: 700;
  color: var(--secondary-text-color);
  background: linear-gradient(135deg, rgb(124 58 237 / 22%), rgb(15 12 28 / 90%));
  text-align: center;
}

.badge {
  position: absolute;
  left: 8px;
  bottom: 10px;
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 700;
  background: rgba(15, 10, 26, 0.86);
  color: #f5f3ff;
  border: 1px solid rgba(192, 132, 252, 0.45);
}

.badgeLive {
  background: rgba(220, 38, 38, 0.92);
  border-color: rgba(254, 202, 202, 0.5);
  color: #ffffff;
}

.progressTrack {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 4px;
  background: rgba(255, 255, 255, 0.22);
}

.progressFill {
  height: 100%;
  background: linear-gradient(90deg, #9333ea, #c084fc);
}

.cardActionsOverlay {
  position: absolute;
  top: 8px;
  right: 8px;
  display: flex;
  gap: 6px;
  z-index: 2;
}

.iconBtn {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  border: 1px solid rgba(192, 132, 252, 0.4);
  background: rgba(15, 10, 26, 0.82);
  color: #f5f3ff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background 140ms ease, transform 140ms ease;
}

.iconBtn:hover {
  background: rgba(147, 51, 234, 0.9);
  transform: scale(1.06);
}

.iconBtnSaved {
  background: rgba(147, 51, 234, 0.92);
  border-color: #d8b4fe;
}

.body {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px 12px;
  flex: 1;
}

.cardTitle {
  border: 0;
  background: transparent;
  padding: 0;
  text-align: left;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--primary-text-color);
  cursor: pointer;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.cardTitle:hover {
  color: var(--accent-fg);
}

.cardSub {
  font-size: 12px;
  font-weight: 600;
  color: var(--secondary-text-color);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.cardMeta {
  margin-top: auto;
  padding-top: 4px;
  font-size: 11px;
  color: var(--tertiary-text-color);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
```

## FILE: src/shared/components/WatchHistorySection/WatchHistorySection.tsx
```tsx
import { useMemo, useState } from 'react';
import { Bookmark, Clock, Settings, Trash2, X } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { useWatchHistory, useWatchHistoryMutations } from '@/shared/hooks/useWatchHistory';
import type { IWatchHistoryItem, ScenaSource } from '@/shared/types/scena.types';
import { formatDuration } from '@/shared/utils/format';
import styles from './WatchHistorySection.module.css';

interface IWatchHistorySectionProps {
  source: ScenaSource;
  title: string;
  aspect?: '16:9' | '2:3';
  emptyDetail?: string;
  savedVodIds?: Set<string>;
  onToggleSaveVod?: (item: IWatchHistoryItem) => void;
}

function formatWatchedAt(tsSec: number): string {
  if (!tsSec) return '';
  const d = new Date(tsSec * 1000);
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  const hhmm = d.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
  if (sameDay) return `Oggi, ${hhmm}`;
  const ddmm = d.toLocaleDateString('it-IT', { day: '2-digit', month: '2-digit' });
  return `${ddmm} · ${hhmm}`;
}

function getItemBadge(item: IWatchHistoryItem): { label: string; isLive?: boolean } {
  if (item.source === 'twitch') {
    if (item.vod_id || item.kind === 'vod') {
      return { label: item.duration_sec > 0 ? `VOD · ${formatDuration(item.duration_sec)}` : 'VOD' };
    }
    return { label: 'LIVE', isLive: true };
  }
  if (item.source === 'anime') {
    if (item.episode_number) {
      return { label: `Ep. ${item.episode_number}${item.lang ? ` · ${item.lang}` : ''}` };
    }
    return { label: 'Anime' };
  }
  if (item.source === 'movies_tv') {
    if (item.kind === 'episode' || item.media_type === 'tv' || item.episode_number) {
      const s = String(item.season_number || 1).padStart(2, '0');
      const e = String(item.episode_number || 1).padStart(2, '0');
      return { label: `S${s} E${e}` };
    }
    return { label: 'FILM' };
  }
  return { label: item.kind.toUpperCase() };
}

export function WatchHistorySection({
  source,
  title,
  aspect = '16:9',
  emptyDetail,
  savedVodIds,
  onToggleSaveVod,
}: IWatchHistorySectionProps) {
  const navigate = useNavigate();
  const { data, isLoading } = useWatchHistory(source);
  const { remove, clear } = useWatchHistoryMutations();
  const [kindFilter, setKindFilter] = useState<'all' | 'live' | 'vod' | 'movie' | 'episode'>('all');

  const items = data?.items || [];
  const historyEnabled = data?.history_enabled ? data.history_enabled[source] !== false : true;

  const filteredItems = useMemo(() => {
    if (kindFilter === 'all') return items;
    if (source === 'twitch') {
      return items.filter((it) =>
        kindFilter === 'vod' ? Boolean(it.vod_id || it.kind === 'vod') : !it.vod_id && it.kind !== 'vod'
      );
    }
    if (source === 'movies_tv') {
      return items.filter((it) => {
        const isTv = it.kind === 'episode' || it.media_type === 'tv' || Boolean(it.episode_number);
        return kindFilter === 'episode' ? isTv : !isTv;
      });
    }
    return items;
  }, [items, kindFilter, source]);

  const handleOpenItem = (item: IWatchHistoryItem) => {
    const isLive = item.source === 'twitch' && !item.vod_id && item.kind !== 'vod';
    navigate(
      buildPlayerUrl({
        source: item.source,
        mediaId: item.media_id,
        title: item.title,
        subtitle: item.subtitle || undefined,
        coverUrl: item.cover_url || undefined,
        slug: item.slug || undefined,
        mediaType: item.media_type || undefined,
        seasonNumber: item.season_number ?? undefined,
        episodeId: item.episode_id ?? undefined,
        episodeNumber: item.episode_number ?? undefined,
        lang: item.lang || undefined,
        vodId: item.vod_id || undefined,
        startPosSec: !isLive && item.progress_sec > 5 ? item.progress_sec : undefined,
      })
    );
  };

  return (
    <section className={styles.wrap} aria-label={title}>
      <div className={styles.header}>
        <div className={styles.headerLeft}>
          <h2 className={styles.title}>
            <Clock size={17} />
            {title}
          </h2>
          <span className={styles.countPill}>{filteredItems.length}</span>
        </div>

        <div className={styles.headerRight}>
          {source === 'twitch' ? (
            <div className={styles.filterGroup} role="group" aria-label="Filtra cronologia Twitch">
              {(
                [
                  ['all', 'Tutti'],
                  ['live', 'Live'],
                  ['vod', 'VOD'],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`${styles.filterBtn} ${kindFilter === id ? styles.filterBtnActive : ''}`}
                  onClick={() => setKindFilter(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          ) : source === 'movies_tv' ? (
            <div className={styles.filterGroup} role="group" aria-label="Filtra cronologia Film e Serie TV">
              {(
                [
                  ['all', 'Tutti'],
                  ['movie', 'Film'],
                  ['episode', 'Serie TV'],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`${styles.filterBtn} ${kindFilter === id ? styles.filterBtnActive : ''}`}
                  onClick={() => setKindFilter(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          ) : null}

          {items.length > 0 ? (
            <button
              type="button"
              className="sc-btn-secondary"
              disabled={clear.isPending}
              onClick={() => clear.mutate(source)}
            >
              <Trash2 size={14} />
              Svuota cronologia
            </button>
          ) : null}
        </div>
      </div>

      {!historyEnabled ? (
        <div className={styles.disabledBanner} role="status">
          <span>La registrazione della cronologia per questa app è disattivata nelle Impostazioni globali.</span>
          <button type="button" className="sc-btn-secondary" onClick={() => navigate('/settings')}>
            <Settings size={14} />
            Gestisci in Impostazioni
          </button>
        </div>
      ) : null}

      {isLoading ? (
        <p className={styles.cardSub}>Caricamento cronologia…</p>
      ) : filteredItems.length === 0 ? (
        <ErrorCard
          variant="empty"
          title="Cronologia vuota"
          detail={
            emptyDetail ||
            'I contenuti che guarderai appariranno qui automaticamente con il punto esatto in cui ti sei fermato.'
          }
        />
      ) : (
        <div className={aspect === '2:3' ? styles.gridPoster : styles.gridWide}>
          {filteredItems.map((item) => {
            const badge = getItemBadge(item);
            const pct =
              item.duration_sec > 0 && item.progress_sec > 0
                ? Math.min(100, Math.round((item.progress_sec / item.duration_sec) * 100))
                : 0;
            const isTwitchVod = item.source === 'twitch' && Boolean(item.vod_id);
            const isVodSaved = isTwitchVod && Boolean(savedVodIds?.has(`twitch:vod:${item.vod_id}`));

            return (
              <article key={item.id} className={styles.card}>
                <div className={styles.cardActionsOverlay}>
                  {isTwitchVod && onToggleSaveVod ? (
                    <button
                      type="button"
                      className={`${styles.iconBtn} ${isVodSaved ? styles.iconBtnSaved : ''}`}
                      title={isVodSaved ? 'Rimuovi dai VOD salvati' : 'Salva VOD'}
                      aria-label={isVodSaved ? 'Rimuovi dai VOD salvati' : 'Salva VOD'}
                      onClick={(e) => {
                        e.stopPropagation();
                        onToggleSaveVod(item);
                      }}
                    >
                      <Bookmark size={13} fill={isVodSaved ? 'currentColor' : 'none'} />
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className={styles.iconBtn}
                    title="Rimuovi dalla cronologia"
                    aria-label={`Rimuovi ${item.title} dalla cronologia`}
                    onClick={(e) => {
                      e.stopPropagation();
                      remove.mutate(item.id);
                    }}
                  >
                    <X size={13} />
                  </button>
                </div>

                <button
                  type="button"
                  className={`${styles.thumbBtn} ${aspect === '2:3' ? styles.aspectPoster : styles.aspectWide}`}
                  onClick={() => handleOpenItem(item)}
                >
                  {item.cover_url ? (
                    <img className={styles.thumbImg} src={item.cover_url} alt={item.title} loading="lazy" />
                  ) : (
                    <div className={styles.thumbFallback}>{item.title}</div>
                  )}
                  <span className={`${styles.badge} ${badge.isLive ? styles.badgeLive : ''}`}>
                    {badge.label}
                  </span>
                  {pct > 0 ? (
                    <div className={styles.progressTrack}>
                      <div className={styles.progressFill} style={{ width: `${pct}%` }} />
                    </div>
                  ) : null}
                </button>

                <div className={styles.body}>
                  <button
                    type="button"
                    className={styles.cardTitle}
                    onClick={() => handleOpenItem(item)}
                    title={item.title}
                  >
                    {item.title}
                  </button>
                  {item.subtitle ? (
                    <span className={styles.cardSub} title={item.subtitle}>
                      {item.subtitle}
                    </span>
                  ) : null}
                  <div className={styles.cardMeta}>
                    <span>{formatWatchedAt(item.watched_at)}</span>
                    {item.progress_sec > 5 ? (
                      <span>
                        {formatDuration(item.progress_sec)}
                        {item.duration_sec > 0 ? ` / ${formatDuration(item.duration_sec)}` : ''}
                      </span>
                    ) : null}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
```

## FILE: src/shared/hooks/useWatchHistory.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IWatchHistoryItem, IWatchHistoryResponse, ScenaSource } from '@/shared/types/scena.types';

export const watchHistoryKeys = {
  all: ['watch-history'] as const,
  bySource: (source: string) => [...watchHistoryKeys.all, source || 'all'] as const,
};

export function useWatchHistory(source = '', enabled = true) {
  return useQuery<IWatchHistoryResponse>({
    queryKey: watchHistoryKeys.bySource(source),
    queryFn: () => scenaClient.getWatchHistory(source),
    enabled,
    staleTime: 15_000,
  });
}

export function useWatchHistoryMutations() {
  const queryClient = useQueryClient();

  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
  };

  const record = useMutation({
    mutationFn: (payload: Partial<IWatchHistoryItem> & { source: ScenaSource; media_id: string }) =>
      scenaClient.recordWatchHistory(payload),
    onSuccess: invalidateAll,
  });

  const remove = useMutation({
    mutationFn: (entryId: string) => scenaClient.removeWatchHistoryItem(entryId),
    onSuccess: invalidateAll,
  });

  const clear = useMutation({
    mutationFn: (source?: string) => scenaClient.clearWatchHistory(source || ''),
    onSuccess: invalidateAll,
  });

  return { record, remove, clear };
}
```

## FILE: src/shared/store/appShell.store.ts
```typescript
import { create } from 'zustand';
import type { ScenaTheme } from '@/shared/types/scena.types';

export interface IAppShellUiState {
  theme: ScenaTheme;
  sidebarExpanded: boolean;
  searchInput: string;
  committedSearch: string;
  backendReady: boolean;
  startupMessage: string;
  startupProgress: number;
  backendError: string | null;
  setTheme: (theme: ScenaTheme) => void;
  toggleSidebar: () => void;
  setSearchInput: (value: string) => void;
  commitSearch: (value: string) => void;
  clearSearch: () => void;
  setStartupProgress: (message: string, progress: number) => void;
  setBackendReady: () => void;
  setBackendError: (error: string | null) => void;
  reset: () => void;
}

const INITIAL_STATE = {
  theme: 'dark' as ScenaTheme,
  sidebarExpanded: true,
  searchInput: '',
  committedSearch: '',
  backendReady: false,
  startupMessage: 'Inizializzazione SCENA…',
  startupProgress: 12,
  backendError: null as string | null,
};

export function applyThemeToDocument(theme: ScenaTheme): void {
  const root = document.documentElement;
  root.classList.remove('dark', 'black', 'light');
  root.classList.add(theme);
  window.scena?.setNativeTheme(theme).catch(() => {});
}

export const useAppShellStore = create<IAppShellUiState>()((set) => ({
  ...INITIAL_STATE,
  setTheme: (theme) => {
    applyThemeToDocument(theme);
    set({ theme });
  },
  toggleSidebar: () => set((s) => ({ sidebarExpanded: !s.sidebarExpanded })),
  setSearchInput: (searchInput) => set({ searchInput }),
  commitSearch: (value) => set({ searchInput: value, committedSearch: value.trim() }),
  clearSearch: () => set({ searchInput: '', committedSearch: '' }),
  setStartupProgress: (startupMessage, startupProgress) => set({ startupMessage, startupProgress }),
  setBackendReady: () => set({ backendReady: true, backendError: null, startupProgress: 100 }),
  setBackendError: (backendError) => set({ backendError }),
  reset: () => set({ ...INITIAL_STATE }),
}));
```

## FILE: src/shared/styles/global.css
```css
/* SCENA Global Base Styles — Utilitarian Open-Source Desktop Media Client */

*,
*::before,
*::after {
  box-sizing: border-box;
}

html,
body,
#root {
  height: 100%;
  margin: 0;
  padding: 0;
  background-color: var(--bg-color);
  color: var(--primary-text-color);
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 400;
  line-height: 1.45;
  -webkit-font-smoothing: antialiased;
}

h1 {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
  line-height: 1.25;
  letter-spacing: -0.01em;
  color: var(--primary-text-color);
}

h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--primary-text-color);
}

p {
  margin: 0;
}

a {
  color: var(--accent-fg);
  text-decoration: none;
}

a:hover {
  text-decoration: underline;
}

button,
input,
select {
  font-family: inherit;
  font-size: 14px;
  color: inherit;
}

button {
  cursor: pointer;
}

:focus-visible {
  outline: 2px solid var(--accent-fg);
  outline-offset: 2px;
}

/* Scrollbar 10px (§4.1) */
::-webkit-scrollbar {
  width: 10px;
  height: 10px;
}

::-webkit-scrollbar-track {
  background: var(--bg-color);
}

::-webkit-scrollbar-thumb {
  background: var(--scrollbar-color);
  border-radius: 5px;
}

::-webkit-scrollbar-thumb:hover {
  background: var(--scrollbar-color-hover);
}

/* Card contenitore con riflessi e bordi viola sui 3 temi */
.ft-card {
  background-color: var(--card-bg-color);
  background-image: var(--purple-sheen);
  border-radius: 10px;
  padding: 14px 18px 18px 18px;
  border: 1px solid var(--purple-outline);
  box-shadow: 0 2px 10px var(--card-shadow-color);
  transition: border-color 180ms ease, box-shadow 180ms ease;
}

.ft-card:hover {
  border-color: var(--purple-outline-hover);
}

.tabular-nums {
  font-variant-numeric: tabular-nums;
}

/* Pulsanti riutilizzabili con glow viola elegante */
.sc-btn-primary {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 36px;
  padding: 0 14px;
  border: 1px solid rgb(192 132 252 / 40%);
  border-radius: 8px;
  background: linear-gradient(135deg, var(--primary-color) 0%, #9333ea 100%);
  color: var(--primary-color-text);
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  box-shadow: 0 2px 12px rgb(124 58 237 / 28%);
  transition: filter 150ms ease, transform 150ms ease, box-shadow 150ms ease;
}

.sc-btn-primary:hover:not(:disabled) {
  filter: brightness(1.1);
  box-shadow: 0 4px 18px rgb(147 51 234 / 44%);
}

.sc-btn-primary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.sc-btn-secondary {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 36px;
  padding: 0 14px;
  border: 1px solid var(--purple-outline);
  border-radius: 8px;
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  transition: border-color 150ms ease, background-color 150ms ease, box-shadow 150ms ease;
}

.sc-btn-secondary:hover:not(:disabled) {
  border-color: var(--purple-outline-hover);
  background-color: var(--side-nav-hover-color);
  box-shadow: 0 0 0 1px rgb(168 85 247 / 22%);
}

.sc-btn-secondary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.sc-btn-destructive {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 36px;
  padding: 0 14px;
  border: none;
  border-radius: 6px;
  background-color: var(--destructive-color);
  color: var(--primary-color-text);
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  transition: background-color 150ms ease;
}

.sc-btn-destructive:hover:not(:disabled) {
  background-color: var(--destructive-hover-color);
}

.sc-btn-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 6px;
  border: none;
  background: transparent;
  color: var(--accent-fg);
  font-size: 14px;
  font-weight: 500;
}

.sc-btn-link:hover {
  text-decoration: underline;
}

@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
  }
}
```

## FILE: src/shared/styles/tokens.css
```css
/* SCENA Design Tokens — Source of Truth: DESIGN.md (FreeTube-Inspired) */

:root {
  /* Token semantici globali condivisi tra i 3 temi (§2.4) */
  --live-color: #ff2222;
  --destructive-color: #f44336;
  --destructive-hover-color: #e53935;
  --success-color: #4caf50;
  --warning-color: #ff9800;
  --player-backdrop-color: #000000;
  --on-media-text-color: #ffffff;

  /* Tipografia & geometria (§3, §4) */
  --font-sans: Roboto, 'Segoe UI', system-ui, sans-serif;
  --topbar-height: 60px;
  --sidenav-expanded-width: 200px;
  --sidenav-compact-width: 80px;
  --wp-bar-height: 36px;
}

/* 2.1 Tema Dark (Predefinito — stessi fondi, dettagli e riflessi viola leggibili) */
:root,
html.dark {
  color-scheme: dark;
  --bg-color: #212121;
  --side-nav-color: #262626;
  --card-bg-color: #303030;
  --secondary-card-bg-color: rgb(0 0 0 / 75%);
  --border-subtle-color: rgb(168 85 247 / 24%);
  --side-nav-hover-color: rgb(147 51 234 / 14%);
  --side-nav-active-color: rgb(147 51 234 / 22%);
  --search-bar-color: #262626;
  --primary-text-color: #f4f1ff;
  --secondary-text-color: #ddd6f3;
  --tertiary-text-color: #a69ec2;
  --primary-color: #7c3aed;
  --primary-color-text: #ffffff;
  --accent-fg: #c084fc;
  --purple-outline: rgb(168 85 247 / 32%);
  --purple-outline-hover: rgb(192 132 252 / 78%);
  --purple-glow: 0 0 0 1px rgb(168 85 247 / 28%), 0 8px 24px -6px rgb(124 58 237 / 34%);
  --purple-sheen: linear-gradient(135deg, rgb(168 85 247 / 13%) 0%, rgb(124 58 237 / 3%) 48%, rgb(192 132 252 / 10%) 100%);
  --purple-badge-bg: rgb(147 51 234 / 26%);
  --purple-badge-fg: #e9d5ff;
  --scrollbar-color: #4c3b68;
  --scrollbar-color-hover: #7c3aed;
  --primary-shadow-color: rgb(0 0 0 / 75%);
  --card-shadow-color: rgb(15 8 30 / 28%);
}

/* 2.2 Tema Black / OLED (stesso fondo nero puro #000000, riflessi e bordi viola) */
html.black {
  color-scheme: dark;
  --bg-color: #000000;
  --side-nav-color: #000000;
  --card-bg-color: #000000;
  --secondary-card-bg-color: rgb(0 0 0 / 82%);
  --border-subtle-color: rgb(168 85 247 / 32%);
  --side-nav-hover-color: rgb(147 51 234 / 16%);
  --side-nav-active-color: rgb(147 51 234 / 26%);
  --search-bar-color: #0c0814;
  --primary-text-color: #f5f3ff;
  --secondary-text-color: #ddd6fe;
  --tertiary-text-color: #a89ec9;
  --primary-color: #8b5cf6;
  --primary-color-text: #ffffff;
  --accent-fg: #c4b5fd;
  --purple-outline: rgb(168 85 247 / 40%);
  --purple-outline-hover: rgb(196 181 253 / 88%);
  --purple-glow: 0 0 0 1px rgb(168 85 247 / 42%), 0 10px 28px -6px rgb(139 92 246 / 45%);
  --purple-sheen: linear-gradient(135deg, rgb(168 85 247 / 16%) 0%, rgb(124 58 237 / 4%) 52%, rgb(192 132 252 / 14%) 100%);
  --purple-badge-bg: rgb(139 92 246 / 30%);
  --purple-badge-fg: #f3e8ff;
  --scrollbar-color: #3f2d5e;
  --scrollbar-color-hover: #8b5cf6;
  --primary-shadow-color: rgb(124 58 237 / 24%);
  --card-shadow-color: rgb(139 92 246 / 14%);
}

/* 2.3 Tema Light (stesso fondo chiaro #f1f1f1 / #ffffff, accenti viola ad alto contrasto) */
html.light {
  color-scheme: light;
  --bg-color: #f1f1f1;
  --side-nav-color: #ffffff;
  --card-bg-color: #ffffff;
  --secondary-card-bg-color: #f5f0ff;
  --border-subtle-color: rgb(124 58 237 / 24%);
  --side-nav-hover-color: rgb(124 58 237 / 9%);
  --side-nav-active-color: rgb(124 58 237 / 16%);
  --search-bar-color: #f7f4ff;
  --primary-text-color: #1f1930;
  --secondary-text-color: #3e3456;
  --tertiary-text-color: #655980;
  --primary-color: #6d28d9;
  --primary-color-text: #ffffff;
  --accent-fg: #6d28d9;
  --purple-outline: rgb(109 40 217 / 28%);
  --purple-outline-hover: rgb(109 40 217 / 78%);
  --purple-glow: 0 0 0 1px rgb(109 40 217 / 24%), 0 10px 24px -8px rgb(109 40 217 / 26%);
  --purple-sheen: linear-gradient(135deg, rgb(139 92 246 / 10%) 0%, rgb(255 255 255 / 0%) 55%, rgb(168 85 247 / 11%) 100%);
  --purple-badge-bg: rgb(109 40 217 / 12%);
  --purple-badge-fg: #5b21b6;
  --scrollbar-color: #c8b6e8;
  --scrollbar-color-hover: #7c3aed;
  --primary-shadow-color: rgb(109 40 217 / 16%);
  --card-shadow-color: rgb(91 33 182 / 10%);
}
```

## FILE: src/shared/types/scena.types.ts
```typescript
export type ScenaTheme = 'dark' | 'black' | 'light';

export type ScenaSource = 'youtube' | 'twitch' | 'sport' | 'anime' | 'movies_tv' | (string & {});

export type BookmarkCategory = 'tv' | 'upcoming_movie' | 'anime' | 'saved';

export interface IScenaApiError {
  ok: false;
  error_code: string;
  message: string;
  retryable: boolean;
  details?: Record<string, unknown>;
}

export interface IBackendInfo {
  ok: true;
  baseUrl: string;
  port: number;
  token: string;
  python: string;
}

export interface IStartupStatus {
  message: string;
  progress: number;
}

/* --- YouTube (FreeTube parity) --- */
export type YouTubeContentTab = 'videos' | 'shorts' | 'live' | 'posts';
export type YouTubeSidebarSection = 'trending' | 'subscriptions' | 'playlists' | 'history' | 'settings';

export interface IYouTubeVideo {
  source: 'youtube';
  id: string;
  title: string;
  author: string;
  author_id: string;
  thumbnail_url: string;
  duration_sec: number;
  duration_text: string;
  views_text: string;
  published_text: string;
  is_live: boolean;
  is_short?: boolean;
  watched_at?: number;
  progress_sec?: number;
}

export interface IYouTubeChannelSummary {
  id: string;
  name: string;
  handle?: string;
  avatar_url?: string;
  banner_url?: string;
  subscribers_text?: string;
  video_count_text?: string;
  description?: string;
  added_at?: number;
}

export interface IYouTubePost {
  id: string;
  author: string;
  author_id: string;
  avatar_url: string;
  text: string;
  published_text: string;
  likes_text: string;
  image_url: string;
}

export interface IYouTubePlaylist {
  id: string;
  name: string;
  videos: IYouTubeVideo[];
  created_at: number;
}

export interface IYouTubeFreeTubeSettings {
  region: string;
  lang: string;
  defaultQuality: string;
  autoplay: boolean;
  rememberHistory: boolean;
  hideShorts: boolean;
  hideLive: boolean;
  hidePosts: boolean;
  useEmbedFallback: boolean;
}

export interface IYouTubeAuthStatus {
  ok: true;
  authenticated: boolean;
  account_name: string;
  account_handle: string;
  account_avatar: string;
}

export interface IYouTubeDeviceAuthStart {
  ok: true;
  user_code: string;
  verification_url: string;
  expires_in: number;
  interval: number;
}

export interface IYouTubeDeviceAuthPoll {
  ok: true;
  status: 'pending' | 'authorized' | 'expired' | 'error' | 'idle';
  authenticated?: boolean;
  account_name?: string;
  account_handle?: string;
  account_avatar?: string;
  message?: string;
}

export interface IYouTubeStoreState {
  ok: true;
  subscriptions: IYouTubeChannelSummary[];
  playlists: IYouTubePlaylist[];
  history: IYouTubeVideo[];
  settings: IYouTubeFreeTubeSettings;
  auth?: {
    authenticated: boolean;
    account_name: string;
    account_handle: string;
    account_avatar: string;
  };
}

export interface IYouTubeStream {
  ok: true;
  source: 'youtube';
  video_id: string;
  title: string;
  author: string;
  channel_id: string;
  description: string;
  duration_sec: number;
  view_count: number;
  is_live: boolean;
  thumbnail_url: string;
  stream_type: 'hls' | 'mp4' | 'split' | 'embed';
  fallback_reason?: string;
  age_restricted?: boolean;
  requires_auth?: boolean;
  playback_url: string;
  embed_url?: string;
  audio_url?: string;
  qualities: Array<{ label: string; url: string; mime_type: string }>;
}

/* --- Twitch --- */
export interface ITwitchAuthUser {
  id: string;
  login: string;
  display_name: string;
  avatar_url: string;
}

export interface ITwitchAuthStatus {
  ok: true;
  authenticated: boolean;
  user: ITwitchAuthUser | null;
}

export interface ITwitchDeviceStart {
  ok: true;
  device_code: string;
  user_code: string;
  verification_uri: string;
  expires_in: number;
  interval: number;
}

export interface ITwitchCategory {
  id: string;
  name: string;
  display_name: string;
  box_art_url: string;
  viewers: number;
}

export interface ITwitchStreamCard {
  source: 'twitch';
  login: string;
  display_name: string;
  title: string;
  game: string;
  viewers: number;
  is_live: boolean;
  has_vods: boolean;
  avatar_url: string;
  thumbnail_url: string;
  tags: string[];
}

export interface ITwitchVod {
  id: string;
  channel: string;
  display_name: string;
  title: string;
  duration: number;
  views: number;
  created_at: string;
  game: string;
  thumbnail_url: string;
  avatar_url: string;
  sub_only: boolean;
}

export interface ITwitchClipResult {
  ok: true;
  mode?: 'local' | 'twitch' | string;
  channel: string;
  display_name: string;
  slug: string;
  clip_url: string;
  edit_url: string;
  file_path?: string;
  file_name?: string;
  folder_path?: string;
  duration_sec?: number;
  buffered_sec?: number;
  size_bytes?: number;
  used_ffmpeg?: boolean;
  title: string;
}

export interface ITwitchClipBufferStatus {
  ok: true;
  channel: string;
  buffered_sec: number;
  segments_count: number;
  has_ffmpeg: boolean;
  clips_dir: string;
}

export interface ITwitchStreamPlayback {
  ok: true;
  source: 'twitch';
  channel: string;
  vod_id?: string;
  display_name?: string;
  title?: string;
  game?: string;
  viewers?: number;
  stream_type: 'hls';
  is_live: boolean;
  quality: string;
  qualities: string[];
  mode_label?: string;
  playback_url: string;
  backup_playback_url?: string;
}

export interface ITwixySettings {
  stream_mode: 'proxy_first' | 'direct_embed' | 'xtra_direct';
  default_quality: string;
  ad_stripper_enabled: boolean;
  chat_show_timestamps: boolean;
  chat_show_badges: boolean;
  chat_enable_third_party_emotes: boolean;
  chat_font_size: number;
}

export interface ITwitchChatSegment {
  type: 'text' | 'emote';
  text: string;
  url?: string;
  source?: string;
}

export interface ITwitchChatBadge {
  id: string;
  version: string;
  url: string;
  title: string;
}

export interface ITwitchChatMessage {
  id: string;
  user: string;
  login: string;
  color: string;
  text: string;
  segments: ITwitchChatSegment[];
  badges: ITwitchChatBadge[];
  is_action: boolean;
  is_first_msg: boolean;
  is_mod: boolean;
  is_sub: boolean;
  reply_to_user?: string;
  reply_to_text?: string;
  ts: number;
  is_system: boolean;
  is_self?: boolean;
}

export type ITwitchChatSseFrame =
  | {
      type: 'init';
      status?: { channel: string; connected: boolean; authenticated: boolean; username: string };
      history?: ITwitchChatMessage[];
    }
  | {
      type: 'status';
      data: { channel: string; connected: boolean; authenticated: boolean; username: string };
    }
  | {
      type: 'message';
      data: ITwitchChatMessage;
    };

export interface ITwitchEmoteItem {
  name: string;
  url: string;
  source: string;
}

export interface ITwitchEmoteCatalog {
  ok: true;
  channel: string;
  channel_emotes: ITwitchEmoteItem[];
  global_emotes: ITwitchEmoteItem[];
  emojis: string[];
}

export interface ITwitchHypeTrain {
  id: string;
  kind: 'normal' | 'treasure' | 'golden';
  level: number;
  progression: number;
  goal: number;
  total: number;
  pct: number;
  remaining_seconds: number;
  expires_at?: string;
  all_time_high_level: number;
  conductor: { name: string; avatar_url: string; source: string } | null;
  reward_emote_urls: string[];
}

export interface ITwitchPinnedMessage {
  id: string;
  type: string;
  sender_name: string;
  sender_color: string;
  pinned_by: string;
  text: string;
  fragments: Array<{ text: string; emote_url?: string }>;
}

export interface ITwitchPoll {
  id: string;
  title: string;
  status: string;
  total_voters: number;
  remaining_seconds: number;
  choices: Array<{ id: string; title: string; votes: number; pct: number }>;
}

export interface ITwitchPrediction {
  id: string;
  title: string;
  status: string;
  winning_outcome_id: string;
  total_points: number;
  outcomes: Array<{ id: string; title: string; color: string; users: number; points: number; pct: number }>;
}

export interface ITwitchLiveExtras {
  ok: true;
  channel: string;
  hype_train: ITwitchHypeTrain | null;
  pinned_messages: ITwitchPinnedMessage[];
  active_poll: ITwitchPoll | null;
  active_prediction: ITwitchPrediction | null;
}

/* --- Sport --- */
export interface ISportCategory {
  sport_type: number;
  name: string;
}

export interface ISportMatch {
  source: 'sport';
  match_id: number;
  sport_type: number;
  sport_name: string;
  league_name: string;
  league_logo: string;
  country_name: string;
  country_flag?: string;
  event_title: string;
  home_name: string;
  home_logo: string;
  home_flag?: string;
  home_score: number | string | null;
  away_name: string;
  away_logo: string;
  away_flag?: string;
  away_score: number | string | null;
  is_live: boolean;
  is_finished: boolean;
  minute_str: string;
  time_str: string;
  date_str: string;
  match_date_ms: number;
  has_stream: boolean;
  streams_count: number;
  hot: boolean;
  is_italian?: boolean;
}

export interface ISportMatchDetails {
  ok: true;
  match: ISportMatch | null;
  streams_count: number;
  events: Array<Record<string, unknown>>;
  stats: Array<Record<string, unknown>>;
  lineups: Record<string, unknown>;
}

export interface ISportStreamPlayback {
  ok: true;
  source: 'sport';
  match: ISportMatch;
  stream_type: 'hls' | 'mp4';
  playback_url: string;
  stream_index: number;
  available_streams: Array<{ index: number; label: string; stream_id: number }>;
}

/* --- Anime --- */
export interface IAnimeItem {
  source: 'anime';
  id: string;
  slug: string;
  title: string;
  title_orig: string;
  synopsis: string;
  cover_url: string;
  episode_count: number;
  status: string;
  status_raw?: string;
  format?: string;
  season?: string;
  score?: number | string | null;
  duration?: number | string | null;
  genres?: string[];
  studios?: string[];
  languages: string[];
  year?: number | string | null;
}

export interface IAnimeFilterFacet {
  id: string;
  slug: string;
  name: string;
  label: string;
  count: number;
}

export interface IAnimeFiltersResponse {
  ok: true;
  total_anime: number;
  genres: IAnimeFilterFacet[];
  studios: IAnimeFilterFacet[];
  years: number[];
  types: string[];
}

export interface IAnimeCalendarEntry {
  day: string;
  date_iso?: string;
  air_time: string;
  next_episode: number;
  language?: string;
  hiatus_note?: string;
  anime: IAnimeItem;
}

export interface IAnimeCalendarDay {
  day: string;
  day_short?: string;
  day_num?: number;
  month_short?: string;
  date_iso?: string;
  is_today?: boolean;
  items: IAnimeCalendarEntry[];
}

export interface IAnimeCalendarResponse {
  ok: true;
  week_offset?: number;
  week_start?: string;
  week_end?: string;
  week_label?: string;
  source?: string;
  today?: string;
  days: IAnimeCalendarDay[];
}

export interface IAnimeNextAiring {
  episode: number;
  airing_at: string;
  airing_ts: number;
  date_iso: string;
  date_it: string;
  air_time: string;
  is_today: boolean;
  hiatus_note?: string;
}

export interface IAnimeDetail extends IAnimeItem {
  banner_url: string;
  genres: string[];
  studios: string[];
  score?: number | string | null;
  format: string;
  season: string;
  duration?: number | string | null;
  trailer_url: string;
  alt_titles: string[];
  next_airing?: IAnimeNextAiring | null;
}

export interface IAnimeRelation {
  label: string;
  anime: IAnimeItem;
}

export interface IAnimeLatestEpisode {
  source: 'anime';
  episode_id: string;
  episode_number: number;
  language: string;
  languages: string[];
  created_at: string;
  anime: IAnimeItem;
}

export interface IAnimeEpisode {
  id: string;
  number: number;
  title: string;
  is_filler: boolean;
  air_date: string;
}

export interface IAnimeStreamPlayback {
  ok: true;
  source: 'anime';
  slug: string;
  title: string;
  episode_number: number;
  episode_title: string;
  stream_type: 'mp4' | 'hls';
  playback_url: string;
  language: string;
  quality: string;
  available_streams: Array<{ url: string; language: string; quality: string; server: string }>;
}

/* --- Film & Serie TV (StreamingCommunity) --- */
export interface IMovieTvTitle {
  source: 'movies_tv';
  id: number;
  slug: string;
  name: string;
  type: 'movie' | 'tv' | string;
  score?: number | string | null;
  sub_ita: boolean;
  seasons_count: number;
  last_air_date: string;
  poster_url: string;
  backdrop_url: string;
}

export interface IMovieTvSlider {
  name: string;
  label: string;
  titles: IMovieTvTitle[];
}

export interface IMovieTvSeason {
  id: number;
  number: number;
  name: string;
  episodes_count: number;
}

export interface IMovieTvEpisode {
  id: number;
  number: number;
  name: string;
  plot: string;
  duration?: number | null;
  thumbnail_url: string;
}

export interface IMovieTvTitleDetail extends IMovieTvTitle {
  plot: string;
  status: string;
  quality: string;
  seasons: IMovieTvSeason[];
  current_season: number;
  episodes: IMovieTvEpisode[];
}

export interface IMovieTvStreamPlayback {
  ok: true;
  source: 'movies_tv';
  title_id: number;
  episode_id: number | null;
  stream_type: 'hls';
  playback_url: string;
  can_play_fhd: boolean;
}

/* --- Bookmarks --- */
export interface IBookmarkItem {
  id: string;
  source: ScenaSource;
  media_id: string;
  slug: string;
  title: string;
  category: BookmarkCategory;
  aspect: '16:9' | '2:3';
  cover_url: string;
  progress_label: string;
  progress_sec: number;
  duration_sec: number;
  known_episodes: number;
  watched_episodes?: number;
  unseen_episodes?: number;
  known_seasons: number;
  tracked_season?: number;
  seasons_info?: Array<{ number: number; episodes_count: number }>;
  watched_by_season?: Record<string, number>;
  track_releases?: boolean;
  is_upcoming: boolean;
  has_new_release: boolean;
  release_badge: string;
  extra: Record<string, unknown>;
  created_at: number;
  updated_at: number;
}

export interface IBookmarksResponse {
  ok: true;
  items: IBookmarkItem[];
  new_releases_count: number;
  last_check_ts: number;
  checking: boolean;
}

/* --- WatchParty --- */
export interface IWatchPartyPeer {
  nick: string;
  is_leader: boolean;
  last_seen: number;
}

export interface IWatchPartyMedia {
  source?: ScenaSource | '';
  media_id?: string;
  title?: string;
  pos_ms?: number;
  paused?: boolean;
  extra?: Record<string, unknown>;
  module_version?: string;
  watchparty_protocol?: number;
}

export interface IWatchPartyChatMessage {
  id: string;
  sender_id: string;
  nick: string;
  is_leader: boolean;
  text: string;
  ts: number;
  is_self?: boolean;
}

export interface IWatchPartyState {
  ok: true;
  status: 'disconnected' | 'connecting' | 'connected' | 'reconnecting' | string;
  connected: boolean;
  is_leader: boolean;
  room_code: string;
  invite_token: string;
  topic: string;
  broker: string;
  transport: string;
  peers: IWatchPartyPeer[];
  current_media: IWatchPartyMedia;
  chat_messages?: IWatchPartyChatMessage[];
  clock_offset_sec: number;
  clock_skew_warning?: boolean;
  leader_disconnected?: boolean;
  watchparty_protocol?: number;
  last_error: string;
}

export interface IWatchPartySseMessage {
  event: {
    event: string;
    sender_id?: string;
    nick?: string;
    packet?: Record<string, unknown>;
    error?: string;
  };
  state: IWatchPartyState;
}

/* --- Global Cast (Chromecast, Smart TV DLNA, Firestick/Android TV, Kodi, LAN URL) --- */
export interface ICastDevice {
  id: string;
  name: string;
  model: string;
  kind: 'chromecast' | 'dlna' | 'firestick' | string;
  ip: string;
  port: number;
  control_url?: string;
  adb_ready?: boolean;
  kodi_ready?: boolean;
  video_capable?: boolean;
  manual?: boolean;
}

export interface ICastMediaPayload {
  source: ScenaSource;
  title: string;
  stream_type: 'hls' | 'mp4' | 'split' | 'embed';
  fallback_reason?: string;
  playback_url: string;
  audio_url?: string;
  embed_url?: string;
  is_live?: boolean;
}

export interface ICastSession {
  active: boolean;
  kind: 'chromecast' | 'dlna' | 'firestick' | string;
  mode: string;
  device_name: string;
  ip: string;
  port: number;
  player_label: string;
  title: string;
  source: string;
  stream_url: string;
  player_page_url: string;
}

export interface ICastPreparedUrls {
  ok: true;
  sid: string;
  lan_ip: string;
  relay_port: number;
  stream_url: string;
  player_page_url: string;
  stream_type: string;
}

/* --- Cronologia visualizzazioni per app --- */
export interface IWatchHistoryItem {
  id: string;
  source: ScenaSource;
  kind: 'live' | 'vod' | 'episode' | 'movie' | 'video' | string;
  media_id: string;
  title: string;
  subtitle: string;
  cover_url: string;
  slug?: string;
  media_type?: string;
  season_number?: number | null;
  episode_id?: number | null;
  episode_number?: number | null;
  lang?: string;
  vod_id?: string;
  channel?: string;
  progress_sec: number;
  duration_sec: number;
  watched_at: number;
  extra?: Record<string, unknown>;
}

export interface IWatchHistoryResponse {
  ok: true;
  items: IWatchHistoryItem[];
  counts: Record<string, number>;
  sizes_bytes?: Record<string, number>;
  history_enabled: Record<string, boolean>;
}

/* --- Settings --- */
export interface ISettingsData {
  theme: ScenaTheme;
  streaming_community_domain: string;
  streaming_community_override: string;
  streaming_community_domain_checked_at: number;
  watch_party_nickname: string;
  watch_party_custom_broker?: {
    host: string;
    port: number;
    username: string;
    has_password?: boolean;
    password?: string;
    clear_password?: boolean;
  };
  watch_party_link_base_url?: string;
  store_catalog_url?: string;
  store_channel?: 'stable' | 'beta';
  bookmarks_check_interval_min: number;
  history_enabled?: Record<string, boolean>;
}

/* --- Store & Moduli --- */
export interface IInstalledModule {
  id: string;
  name: string;
  description: string;
  icon: string;
  category: string;
  version: string;
  min_core: string;
  watchparty_protocol: number;
  ui_page: 'generic' | 'youtube' | 'twitch' | 'sport' | 'anime' | 'movies_tv' | string;
  permissions: string[];
  dependencies: string[];
  changelog: string;
  installed: true;
  size?: number;
  previous_versions: string[];
  load_error?: string;
}

export interface ICatalogAppCard {
  id: string;
  name: string;
  description: string;
  icon: string;
  category: string;
  version: string;
  installed_version?: string;
  min_core: string;
  core_compatible: boolean;
  core_requirement_message: string;
  size: number;
  changelog: string;
  channel: string;
  is_new: boolean;
}

export interface IStoreOverview {
  ok: true;
  core_version: string;
  watchparty_protocol: number;
  offline: boolean;
  catalog_error: string;
  checked_at: number;
  installed: IInstalledModule[];
  total_installed_size?: number;
  updates: ICatalogAppCard[];
  discover: ICatalogAppCard[];
  badge_count: number;
  updates_count: number;
  unread_new_count: number;
}

export interface ISourceHealth {
  ok: boolean;
  engine: string;
  error?: string;
}

export interface ISettingsResponse {
  ok: true;
  settings: ISettingsData;
  sources?: Record<string, ISourceHealth>;
}

/* --- Player target --- */
export interface IPlayerTarget {
  source: ScenaSource;
  mediaId: string;
  title: string;
  subtitle?: string;
  coverUrl?: string;
  slug?: string;
  mediaType?: string;
  seasonNumber?: number;
  episodeId?: number;
  episodeNumber?: number;
  lang?: string;
  sportType?: number;
  sportStreamIndex?: number;
  vodId?: string;
  startPosSec?: number;
  startPaused?: boolean;
}

export interface ICoreUpdateStatus {
  status: 'idle' | 'checking' | 'available' | 'downloading' | 'downloaded' | 'not-available' | 'error' | 'dev' | string;
  currentVersion: string;
  availableVersion: string;
  progress: number;
  message: string;
  releaseNotes?: string;
  releaseName?: string;
  releaseDate?: string;
}

/* --- Electron preload bridge --- */
export interface IScenaElectronBridge {
  getBackendInfo: () => Promise<IBackendInfo | IScenaApiError>;
  onStartupStatus: (cb: (payload: IStartupStatus) => void) => () => void;
  youtube: {
    getHome: (tab?: YouTubeContentTab) => Promise<{ ok: true; tab?: string; videos: IYouTubeVideo[]; posts?: IYouTubePost[] } | IScenaApiError>;
    search: (query: string, tab?: YouTubeContentTab | 'channels') => Promise<{ ok: true; query: string; tab?: string; videos: IYouTubeVideo[]; channels?: IYouTubeChannelSummary[]; posts?: IYouTubePost[] } | IScenaApiError>;
    getChannel: (channelId: string, tab?: YouTubeContentTab) => Promise<{ ok: true; tab: string; channel: IYouTubeChannelSummary; videos: IYouTubeVideo[]; posts: IYouTubePost[] } | IScenaApiError>;
    getSubscriptionsFeed: (tab?: YouTubeContentTab, force?: boolean) => Promise<{ ok: true; tab: string; subscriptions_count: number; videos: IYouTubeVideo[]; posts: IYouTubePost[] } | IScenaApiError>;
    getState: () => Promise<IYouTubeStoreState | IScenaApiError>;
    getAuthStatus?: () => Promise<IYouTubeAuthStatus | IScenaApiError>;
    startDeviceAuth?: () => Promise<IYouTubeDeviceAuthStart | IScenaApiError>;
    pollDeviceAuth?: () => Promise<IYouTubeDeviceAuthPoll | IScenaApiError>;
    logoutAuth?: () => Promise<IYouTubeAuthStatus | IScenaApiError>;
    openPipWindow?: (opts: { embedUrl: string; title?: string }) => Promise<{ ok: boolean; message?: string }>;
    closePipWindow?: () => Promise<{ ok: boolean }>;
    onPipClosed?: (cb: (payload: { time: number }) => void) => () => void;
    toggleSubscription: (channel: IYouTubeChannelSummary) => Promise<{ ok: true; subscribed: boolean; subscriptions: IYouTubeChannelSummary[] } | IScenaApiError>;
    createPlaylist: (name: string) => Promise<{ ok: true; playlist: IYouTubePlaylist; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    deletePlaylist: (id: string) => Promise<{ ok: true; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    togglePlaylistVideo: (playlistId: string, video: IYouTubeVideo) => Promise<{ ok: true; added: boolean; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    clearHistory: (videoId?: string) => Promise<{ ok: true; history: IYouTubeVideo[] } | IScenaApiError>;
    updateSettings: (patch: Partial<IYouTubeFreeTubeSettings>) => Promise<{ ok: true; settings: IYouTubeFreeTubeSettings } | IScenaApiError>;
    importFromFreeTube: () => Promise<(IYouTubeStoreState & { imported: { subscriptions: number; playlists: number; history: number } }) | IScenaApiError>;
    getStream: (videoId: string) => Promise<IYouTubeStream | IScenaApiError>;
  };
  copyText: (text: string) => Promise<boolean>;
  openExternal?: (url: string) => Promise<boolean>;
  showItemInFolder?: (filePath: string) => Promise<boolean>;
  openPath?: (filePath: string) => Promise<boolean>;
  setNativeTheme: (theme: ScenaTheme) => Promise<boolean>;
  notifyRendererReady?: () => Promise<boolean>;
  setWindowFullscreen?: (fs: boolean) => Promise<boolean>;
  consumeDeepLink?: () => Promise<string | null>;
  onDeepLink?: (cb: (url: string) => void) => () => void;
  reloadElectronModules?: () => Promise<{ ok: boolean; youtubeLoaded?: boolean }>;
  pickModuleZip?: () => Promise<{ ok: boolean; filePath?: string; canceled?: boolean }>;
  setWatchPartyActive?: (active: boolean) => Promise<boolean>;
  getCoreUpdateStatus?: () => Promise<ICoreUpdateStatus>;
  isPortable?: () => Promise<{ portable: boolean; dataDir: string }>;
  getStartupNotify?: () => Promise<{ ok: boolean; openAtLogin: boolean; supported: boolean; portable?: boolean }>;
  setStartupNotify?: (enabled: boolean) => Promise<{ ok: boolean; openAtLogin?: boolean; message?: string }>;
  testEpisodeNotification?: () => Promise<{ ok: boolean; message?: string }>;
  checkCoreUpdate?: () => Promise<{ ok: boolean; state?: ICoreUpdateStatus; message?: string }>;
  installCoreUpdate?: () => Promise<{ ok: boolean; blockedByWatchParty?: boolean; message?: string }>;
  onCoreUpdateStatus?: (cb: (status: ICoreUpdateStatus) => void) => () => void;
}

declare global {
  interface Window {
    scena?: IScenaElectronBridge;
    __scenaRemoteExec?: (cmd: Record<string, unknown>) => Promise<Record<string, unknown>> | Record<string, unknown>;
    __scenaAutoFullscreen?: boolean;
  }
}
```

## FILE: src/shared/utils/format.ts
```typescript
import type { ScenaSource } from '@/shared/types/scena.types';

export function formatDuration(seconds: number | undefined | null): string {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  if (!total) return '0:00';
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

export function formatViewers(count: number | undefined | null): string {
  const n = Math.max(0, Math.floor(Number(count) || 0));
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

export function formatRelativeCheck(tsSec: number): string {
  if (!tsSec) return 'Mai controllato';
  const d = new Date(tsSec * 1000);
  return d.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
}

export function getSourceLabel(source: ScenaSource): string {
  switch (source) {
    case 'youtube':
      return 'YouTube';
    case 'twitch':
      return 'Twitch';
    case 'sport':
      return 'Sport';
    case 'anime':
      return 'Anime';
    case 'movies_tv':
      return 'Film & Serie TV';
    default: {
      const s = String(source || '').trim();
      if (!s) return 'App';
      return s
        .split('_')
        .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ''))
        .join(' ');
    }
  }
}

export function getSectionPathByLocation(pathname: string, search = ''): string {
  if (pathname.startsWith('/player')) {
    const params = new URLSearchParams(search || '');
    const src = (params.get('source') || '').toLowerCase();
    if (src === 'youtube') return '/youtube';
    if (src === 'twitch') return '/twitch';
    if (src === 'sport') return '/sport';
    if (src === 'anime') return '/anime';
    if (src === 'movies_tv') return '/movies-tv';
    if (src) return `/app/${encodeURIComponent(src)}`;
    return '/';
  }
  if (pathname.startsWith('/store')) return '/store';
  if (pathname.startsWith('/app/')) return pathname;
  if (pathname.startsWith('/youtube')) return '/youtube';
  if (pathname.startsWith('/twitch')) return '/twitch';
  if (pathname.startsWith('/sport')) return '/sport';
  if (pathname.startsWith('/anime')) return '/anime';
  if (pathname.startsWith('/movies-tv')) return '/movies-tv';
  if (pathname.startsWith('/bookmarks')) return '/bookmarks';
  if (pathname.startsWith('/watch-party')) return '/watch-party';
  if (pathname.startsWith('/settings')) return '/settings';
  return '/';
}

export function getSectionLabelByPath(pathname: string, search = ''): string {
  const sec = getSectionPathByLocation(pathname, search);
  if (sec === '/store') return 'Store';
  if (sec.startsWith('/app/')) return decodeURIComponent(sec.slice(5));
  if (sec === '/youtube') return 'YouTube';
  if (sec === '/twitch') return 'Twitch';
  if (sec === '/sport') return 'Sport';
  if (sec === '/anime') return 'Anime';
  if (sec === '/movies-tv') return 'Film & Serie TV';
  if (sec === '/bookmarks') return 'Bookmark';
  if (sec === '/watch-party') return 'WatchParty';
  if (sec === '/settings') return 'Impostazioni';
  if (pathname.startsWith('/player')) return 'Player';
  return 'Home';
}

export function getSearchPlaceholderByPath(pathname: string, search = ''): string {
  const sec = getSectionPathByLocation(pathname, search);
  if (sec === '/youtube') return 'Cerca su YouTube…';
  if (sec === '/twitch') return 'Cerca canali live su Twitch…';
  if (sec === '/sport') return 'Filtra squadre, leghe o eventi…';
  if (sec === '/anime') return 'Cerca anime su AnimeUnion…';
  if (sec === '/movies-tv') return 'Cerca film e serie TV…';
  if (sec === '/bookmarks') return 'Filtra nei tuoi Bookmark…';
  return 'Cerca in SCENA (apre YouTube)…';
}
```

## FILE: src/vite-env.d.ts
```typescript
/// <reference types="vite/client" />
```

