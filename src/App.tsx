import { useCallback, useEffect, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { HashRouter, useLocation, useNavigate } from 'react-router-dom';
import { useBookmarks } from '@/modules/bookmarks';
import { PlayerPage } from '@/modules/player';
import { useSettings } from '@/modules/settings';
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
import type { ICoreUpdateStatus, IWatchPartyMedia, ScenaSource } from '@/shared/types/scena.types';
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
  const setPlayerExitBehavior = useAppShellStore((s) => s.setPlayerExitBehavior);
  const clearSearch = useAppShellStore((s) => s.clearSearch);
  const setStartupProgress = useAppShellStore((s) => s.setStartupProgress);
  const setBackendReady = useAppShellStore((s) => s.setBackendReady);
  const setBackendError = useAppShellStore((s) => s.setBackendError);

  const bootstrapBackend = useCallback(async () => {
    setBackendError(null);
    setStartupProgress('Avvio servizi locali SCENA…', 20);

    const capBridge = (window as unknown as {
      Capacitor?: {
        Plugins?: {
          ScenaBridge?: {
            getBackendInfo?: () => Promise<{
              ok?: boolean;
              baseUrl?: string;
              port?: number;
              token?: string;
              python?: string;
              ready?: boolean;
              error?: string;
              message?: string;
            }>;
            restartBackend?: () => Promise<{ ok?: boolean }>;
          };
        };
      };
    }).Capacitor?.Plugins?.ScenaBridge;

    let res: Awaited<ReturnType<NonNullable<typeof window.scena>['getBackendInfo']>> | null = null;

    if (window.scena?.getBackendInfo) {
      res = await window.scena.getBackendInfo();
    } else if (capBridge?.getBackendInfo) {
      setStartupProgress('Avvio motore Python su Android (Chaquopy)…', 35);
      try {
        const pre = await capBridge.getBackendInfo();
        if (pre?.error && capBridge.restartBackend) {
          await capBridge.restartBackend();
        }
      } catch { }

      let lastDiag = '';
      for (let attempt = 0; attempt < 120; attempt += 1) {
        try {
          const info = await capBridge.getBackendInfo();
          if (info?.error) {
            setBackendError(`Errore backend Python: ${info.error}`);
            return;
          }
          if (info?.ready && info?.baseUrl && info?.token) {
            // Verifica che il server HTTP locale 127.0.0.1 risponda prima di procedere
            try {
              const health = await fetch(`${info.baseUrl.replace(/\/+$/, '')}/api/v1/health`, {
                headers: { 'X-Scena-Token': info.token },
              });
              if (health.ok) {
                let parsedPort = Number(info.port) || 0;
                if (!parsedPort) {
                  try { parsedPort = Number(new URL(info.baseUrl).port) || 0; } catch { }
                }
                res = {
                  ok: true,
                  baseUrl: info.baseUrl,
                  port: parsedPort,
                  token: info.token,
                  python: info.python || 'chaquopy-3.12',
                };
                break;
              }
              lastDiag = `HTTP ${health.status} su ${info.baseUrl}/api/v1/health`;
            } catch (err) {
              lastDiag = `Fetch fallito su ${info.baseUrl}: ${err instanceof Error ? err.message : String(err)}`;
            }
          }
        } catch (err) {
          lastDiag = `Plugin ScenaBridge: ${err instanceof Error ? err.message : String(err)}`;
        }
        setStartupProgress('Avvio motore Python su Android (primo avvio fino a 60s)…', Math.min(78, 35 + Math.floor(attempt / 3)));
        await new Promise((r) => window.setTimeout(r, 500));
      }
      if (!res) {
        setBackendError(
          lastDiag
            ? `Timeout avvio backend Python su Android (${lastDiag}).`
            : 'Timeout avvio backend Python su Android (Chaquopy).'
        );
        return;
      }
    } else {
      setBackendError('Bridge Electron o Android (Capacitor) non trovato.');
      return;
    }

    if (!res || !res.ok) {
      setBackendError(res?.message || 'Errore avvio backend Python.');
      return;
    }

    scenaClient.configure(res);
    setStartupProgress('Caricamento configurazione…', 84);
    try {
      const cfg = await scenaClient.getSettings();
      if (cfg.settings?.theme) {
        setTheme(cfg.settings.theme);
      }
      if (cfg.settings?.player_exit_behavior) {
        setPlayerExitBehavior(cfg.settings.player_exit_behavior);
      }
    } catch {
      applyThemeToDocument('dark');
    }
    setStartupProgress('Caricamento app installate in Home…', 94);
    try {
      await Promise.race([
        queryClient.prefetchQuery({
          queryKey: storeKeys.overview(),
          queryFn: () => scenaClient.getStoreOverview(),
          staleTime: 30_000,
        }),
        new Promise((resolve) => window.setTimeout(resolve, 2500)),
      ]);
    } catch { }
    setStartupProgress('Pronto!', 100);
    setBackendReady();
    window.scena?.notifyRendererReady?.().catch(() => { });
  }, [setBackendError, setBackendReady, setPlayerExitBehavior, setStartupProgress, setTheme]);

  useEffect(() => {
    const offStatus = window.scena?.onStartupStatus(({ message, progress }) => {
      setStartupProgress(message, progress);
    });
    bootstrapBackend();
    return () => {
      offStatus?.();
    };
  }, [bootstrapBackend, setStartupProgress]);

  useEffect(() => {
    const w = window as unknown as { __scenaHandleAndroidBack?: () => 'handled' | 'exit' };
    w.__scenaHandleAndroidBack = () => {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
        return 'handled';
      }
      const shellState = useAppShellStore.getState();
      if (typeof window !== 'undefined' && window.innerWidth <= 768 && shellState.sidebarExpanded) {
        shellState.setSidebarExpanded(false);
        return 'handled';
      }
      if (location.pathname !== '/') {
        const st = window.history.state as { idx?: unknown } | null;
        if (typeof st?.idx === 'number' && st.idx > 0) {
          navigate(-1);
        } else {
          navigate('/');
        }
        return 'handled';
      }
      return 'exit';
    };
    return () => {
      delete w.__scenaHandleAndroidBack;
    };
  }, [location.pathname, navigate]);

  // Pulisci la ricerca contestuale quando si cambia sezione principale (tranne redirect da ricerca in-player)
  useEffect(() => {
    const st = location.state as { preserveSearch?: boolean } | null;
    if (st?.preserveSearch) return;
    clearSearch();
  }, [location.pathname, location.state, clearSearch]);

  const { data: settingsData } = useSettings(backendReady);
  const { data: bookmarksData } = useBookmarks(backendReady);
  const { data: wpState } = useWatchPartyState(backendReady);
  const { data: storeOverview } = useStoreOverview(backendReady);
  const { installModule } = useStoreActions();
  const { joinRoom, leaveRoom } = useWatchPartyActions();
  const [pendingDeepLink, setPendingDeepLink] = useState<ParsedWatchPartyDeepLink | null>(null);
  const [deepLinkNick, setDeepLinkNick] = useState('');
  const [wpModulePrompt, setWpModulePrompt] = useState<WatchPartyMediaCheck | null>(null);
  const [coreUpdate, setCoreUpdate] = useState<ICoreUpdateStatus | null>(null);
  const [coreUpdateDismissed, setCoreUpdateDismissed] = useState(false);

  const getAndroidCoreBridge = () =>
    (window as unknown as {
      Capacitor?: {
        Plugins?: {
          ScenaBridge?: {
            getAppVersion?: () => Promise<{ ok?: boolean; versionName?: string }>;
            downloadAndInstallApk?: (opts: { url: string; version?: string }) => Promise<{ ok?: boolean; needsPermission?: boolean; message?: string }>;
            openExternal?: (opts: { url: string }) => Promise<unknown>;
            addListener?: (eventName: string, cb: (data: Record<string, unknown>) => void) => { remove?: () => void } | Promise<{ remove?: () => void }>;
          };
        };
      };
    }).Capacitor?.Plugins?.ScenaBridge;

  const checkAndroidCoreUpdate = async () => {
    const bridge = getAndroidCoreBridge();
    if (!bridge) return;
    try {
      const vInfo = await bridge.getAppVersion?.();
      const curV = String(vInfo?.versionName || '').trim();
      const chk = await scenaClient.checkMobileCoreUpdate('android', curV);
      setCoreUpdate({
        status: chk.status === 'up-to-date' ? 'not-available' : chk.status,
        currentVersion: chk.currentVersion || curV || '2.3.3',
        availableVersion: chk.availableVersion || '',
        progress: 0,
        message: chk.message || '',
        releaseNotes: chk.releaseNotes,
        releaseName: chk.releaseName,
        releaseDate: chk.releaseDate,
        downloadUrl: chk.downloadUrl,
        assetName: chk.assetName,
        assetSize: chk.assetSize,
      });
      if (chk.status === 'available') {
        setCoreUpdateDismissed(false);
      }
    } catch { }
  };

  const downloadAndroidCoreUpdate = async () => {
    const bridge = getAndroidCoreBridge();
    const dlUrl = coreUpdate?.downloadUrl || '';
    if (!dlUrl) return;
    if (bridge?.downloadAndInstallApk && dlUrl.toLowerCase().endsWith('.apk')) {
      setCoreUpdate((prev) => (prev ? { ...prev, status: 'downloading', progress: 0, message: 'Avvio download APK\u2026' } : prev));
      const res = await bridge.downloadAndInstallApk({ url: dlUrl, version: coreUpdate?.availableVersion || '' }).catch(() => null);
      setCoreUpdate((prev) =>
        prev
          ? { ...prev, status: 'available', progress: res?.ok ? 100 : 0, message: res?.message || prev.message }
          : prev
      );
      return;
    }
    if (bridge?.openExternal) {
      await bridge.openExternal({ url: dlUrl }).catch(() => { });
    } else {
      window.open(dlUrl, '_blank', 'noopener,noreferrer');
    }
  };

  useEffect(() => {
    if (window.scena?.getCoreUpdateStatus || !backendReady) return;
    const bridge = getAndroidCoreBridge();
    if (!bridge) return;
    let active = true;
    let progressHandle: { remove?: () => void } | null = null;
    void checkAndroidCoreUpdate();
    try {
      const res = bridge.addListener?.('apkDownloadProgress', (data) => {
        if (!active) return;
        const pct = Number(data?.progress ?? 0);
        setCoreUpdate((prev) =>
          prev ? { ...prev, status: 'downloading', progress: pct, message: `Download APK in corso\u2026 ${pct}%` } : prev
        );
      });
      if (res && typeof (res as Promise<{ remove?: () => void }>).then === 'function') {
        (res as Promise<{ remove?: () => void }>).then((h) => { progressHandle = h; }).catch(() => { });
      } else if (res) {
        progressHandle = res as { remove?: () => void };
      }
    } catch { }
    return () => {
      active = false;
      try { progressHandle?.remove?.(); } catch { }
    };
  }, [backendReady]);
  const isInActiveRoom = Boolean(wpState && wpState.room_code && wpState.status !== 'disconnected');
  const isWpGuest = Boolean(isInActiveRoom && wpState && !wpState.is_leader);
  const [wpInstallError, setWpInstallError] = useState<string | null>(null);
  const storeOverviewRef = useRef(storeOverview);

  useEffect(() => {
    if (settingsData?.settings?.player_exit_behavior) {
      setPlayerExitBehavior(settingsData.settings.player_exit_behavior);
    }
  }, [settingsData?.settings?.player_exit_behavior, setPlayerExitBehavior]);

  useEffect(() => {
    storeOverviewRef.current = storeOverview;
  }, [storeOverview]);

  useEffect(() => {
    window.scena?.setWatchPartyActive?.(isInActiveRoom).catch(() => { });
  }, [isInActiveRoom]);

  useEffect(() => {
    window.scena?.getCoreUpdateStatus?.().then((st) => setCoreUpdate(st)).catch(() => { });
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
    window.scena?.notifyRendererReady?.().catch(() => { });
    window.__scenaRemoteExec = async (cmd: Record<string, unknown>) => {
      const action = String(cmd?.action || '').trim().toLowerCase();
      if (action === 'navigate') {
        const route = String(cmd.route || '/').trim() || '/';
        if (document.fullscreenElement) {
          await document.exitFullscreen().catch(() => { });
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
      if (parsed) {
        const saved = String(settingsData?.settings?.watch_party_nickname || '').trim();
        setDeepLinkNick(saved && saved !== 'Utente' ? saved : '');
        setPendingDeepLink(parsed);
      }
    };
    window.scena?.consumeDeepLink?.().then(handleUrl).catch(() => { });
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

  // WatchParty Ospite: resta sempre confinato alla stanza WatchParty / player del Leader
  useEffect(() => {
    if (!backendReady || !isWpGuest) return;
    const allowed = location.pathname === '/watch-party' || location.pathname === '/player';
    if (!allowed) {
      const curPlayerUrl = usePlayerUiStore.getState().activePlayerUrl;
      navigate(curPlayerUrl || '/watch-party', { replace: true });
      return;
    }
    // Se l'ospite entra in stanza mentre il Leader sta già trasmettendo un contenuto, aprilo subito
    const cm = wpState?.current_media;
    if (location.pathname === '/watch-party' && cm?.source && cm?.media_id) {
      const check = checkWatchPartyMediaAccess(cm, storeOverviewRef.current);
      if (check.status === 'ready') {
        navigate(check.playerUrl, { replace: true });
      } else {
        setWpInstallError(null);
        setWpModulePrompt(check);
      }
    }
  }, [
    backendReady,
    isWpGuest,
    location.pathname,
    wpState?.current_media?.source,
    wpState?.current_media?.media_id,
    navigate,
  ]);

  const handleCheckAllUpdates = useCallback(async () => {
    try {
      await Promise.allSettled([
        (window.scena?.checkCoreUpdate ? window.scena.checkCoreUpdate() : checkAndroidCoreUpdate()),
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

  const isPlayerRoute = location.pathname === '/player';

  return (
    <AppShell
      newReleasesCount={bookmarksData?.new_releases_count || 0}
      watchPartyState={wpState}
      storeOverview={storeOverview}
      coreUpdate={coreUpdate}
      isWatchPartyActive={isInActiveRoom}
      updatingModuleId={installModule.isPending ? String(installModule.variables || '') : ''}
      onCheckAllUpdates={handleCheckAllUpdates}
      onDownloadCoreUpdate={() => {
        if (window.scena?.downloadCoreUpdate) { window.scena.downloadCoreUpdate().catch(() => { }); } else { void downloadAndroidCoreUpdate(); }
      }}
      onInstallCoreUpdate={() => {
        window.scena?.installCoreUpdate?.().catch(() => { });
      }}
      onInstallModuleUpdate={handleInstallModuleFromPanel}
    >
      {!isPlayerRoute ? <AppRoutes /> : null}
      <PlayerPage key="scena-persistent-player" />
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
                  : 'L’aggiornamento è stato scaricato ed è pronto. Clicca «Installa e riavvia» quando vuoi (non parte mai da solo alla chiusura).'
                : coreUpdate?.status === 'downloading'
                  ? `Download in corso (${coreUpdate.progress || 0}%)…`
                  : 'È disponibile una nuova versione di SCENA. Scegli «Scarica ora» per iniziare il download oppure «Più tardi» per continuare con la versione attuale.'}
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
                {coreUpdate?.status === 'downloading' ? 'Nascondi' : 'Più tardi'}
              </button>
              {coreUpdate?.status === 'available' ? (
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => {
                    if (window.scena?.downloadCoreUpdate) { window.scena.downloadCoreUpdate().catch(() => { }); } else { void downloadAndroidCoreUpdate(); }
                  }}
                >
                  Scarica ora
                </button>
              ) : null}
              {coreUpdate?.status === 'downloaded' ? (
                <button
                  type="button"
                  className="sc-btn-primary"
                  disabled={isInActiveRoom}
                  title={isInActiveRoom ? 'Esci prima dal Watch Party per riavviare e aggiornare' : undefined}
                  onClick={() => {
                    window.scena?.installCoreUpdate?.().catch(() => { });
                  }}
                >
                  Installa e riavvia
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
          <form
            className="ft-card"
            style={{ padding: 24, maxWidth: 440, width: '90%', display: 'grid', gap: 14 }}
            onSubmit={async (e) => {
              e.preventDefault();
              const target = pendingDeepLink;
              const chosenNick =
                deepLinkNick.trim() ||
                (settingsData?.settings?.watch_party_nickname && settingsData.settings.watch_party_nickname !== 'Utente'
                  ? settingsData.settings.watch_party_nickname
                  : 'Partecipante');
              setPendingDeepLink(null);
              if (deepLinkNick.trim()) {
                scenaClient.updateSettings({ watch_party_nickname: chosenNick }).catch(() => { });
              }
              if (isInActiveRoom) {
                try {
                  await leaveRoom.mutateAsync();
                } catch {
                  // procedi comunque con il join della nuova stanza
                }
              }
              joinRoom.mutate({
                invite: target.invite,
                nickname: chosenNick,
              });
              navigate('/watch-party');
            }}
          >
            <h2 style={{ margin: 0, fontSize: 18 }}>
              {isInActiveRoom
                ? `Uscire dalla stanza attuale ed entrare in quella di ${pendingDeepLink.nick}?`
                : `Entrare nella stanza di ${pendingDeepLink.nick}?`}
            </h2>
            <p style={{ margin: 0, fontSize: 13, opacity: 0.82 }}>
              Il link contiene l&apos;invito cifrato della stanza Watch Party. Scegli il tuo nome prima di entrare.
            </p>
            <label style={{ display: 'grid', gap: 6, fontSize: 12.5, fontWeight: 600 }}>
              <span>Il tuo nome nella stanza</span>
              <input
                type="text"
                value={deepLinkNick}
                onChange={(e) => setDeepLinkNick(e.target.value)}
                placeholder="Inserisci il tuo nome (es. Marco)…"
                maxLength={32}
                autoFocus
                style={{
                  height: 36,
                  padding: '0 10px',
                  borderRadius: 6,
                  border: '1px solid var(--border-subtle-color)',
                  backgroundColor: 'var(--search-bar-color)',
                  color: 'var(--primary-text-color)',
                  fontSize: 13.5,
                }}
              />
            </label>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="sc-btn-secondary" onClick={() => setPendingDeepLink(null)}>
                Annulla
              </button>
              <button
                type="submit"
                className="sc-btn-primary"
                disabled={joinRoom.isPending || leaveRoom.isPending}
              >
                {isInActiveRoom ? 'Esci ed entra' : 'Entra nella stanza'}
              </button>
            </div>
          </form>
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
                src={['anime', 'sport', 'movies_tv', 'twitch', 'youtube'].includes(wpModulePrompt.source) ? `./icons/${wpModulePrompt.source}.png?v=2` : resolveModuleIcon(wpModulePrompt.source, false)}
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