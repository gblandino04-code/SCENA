import { useCallback, useEffect, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { HashRouter, useLocation, useNavigate } from 'react-router-dom';
import { useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { useSettings, useSettingsMutations } from '@/modules/settings';
import { useStoreOverview } from '@/modules/store';
import {
  subscribeWatchPartyRemoteEvent,
  useWatchPartyActions,
  useWatchPartySseBridge,
  useWatchPartyState,
} from '@/modules/watch-party';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { AppShell } from '@/shared/components/AppShell';
import { StartupScreen } from '@/shared/components/StartupScreen';
import { applyThemeToDocument, useAppShellStore } from '@/shared/store/appShell.store';
import type { ScenaSource, ScenaTheme } from '@/shared/types/scena.types';
import { AppRoutes } from '@/routes/AppRoutes';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

function parseWatchPartyDeepLink(rawUrl: string): { invite: string; nick: string } | null {
  const s = String(rawUrl || '').trim();
  if (!s.toLowerCase().startsWith('scena://wp/')) return null;
  const rest = s.slice('scena://wp/'.length);
  const qIdx = rest.indexOf('?');
  const code = (qIdx >= 0 ? rest.slice(0, qIdx) : rest).replace(/^\/+|\/+$/g, '');
  if (!code) return null;
  const params = new URLSearchParams(qIdx >= 0 ? rest.slice(qIdx + 1) : '');
  const nick = (params.get('nick') || '').trim().slice(0, 32) || 'Leader';
  return { invite: `scena://wp/${code}`, nick };
}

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
  const { joinRoom } = useWatchPartyActions();
  const [pendingDeepLink, setPendingDeepLink] = useState<{ invite: string; nick: string } | null>(null);
  useWatchPartySseBridge(backendReady);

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
      const source = String(pkt.source || '') as ScenaSource;
      const mediaId = String(pkt.media_id || '');
      if (!source || !mediaId) return;

      const extra = (pkt.extra || {}) as Record<string, unknown>;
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

      const url = buildPlayerUrl({
        source,
        mediaId,
        title: String(pkt.title || mediaId),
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
        startPosSec: Math.floor(Number(pkt.pos_ms || 0) / 1000),
        startPaused: Boolean(pkt.paused),
      });
      navigate(url);
    });
  }, [backendReady, navigate, location.pathname, location.search]);

  const handleThemeChange = (nextTheme: ScenaTheme) => {
    setTheme(nextTheme);
    if (backendReady) {
      updateSettings.mutate({ theme: nextTheme });
    }
  };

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

  return (
    <AppShell
      newReleasesCount={bookmarksData?.new_releases_count || 0}
      watchPartyState={wpState}
      storeOverview={storeOverview}
      onThemeChange={handleThemeChange}
    >
      <AppRoutes />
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
          <div className="ft-card" style={{ padding: 24, maxWidth: 420, width: '90%', display: 'grid', gap: 16 }}>
            <h2 style={{ margin: 0, fontSize: 18 }}>Entrare nella stanza di {pendingDeepLink.nick}?</h2>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="sc-btn-secondary" onClick={() => setPendingDeepLink(null)}>
                Annulla
              </button>
              <button
                type="button"
                className="sc-btn-primary"
                disabled={joinRoom.isPending}
                onClick={() => {
                  const target = pendingDeepLink;
                  setPendingDeepLink(null);
                  joinRoom.mutate({
                    invite: target.invite,
                    nickname: settingsData?.settings?.watch_party_nickname || 'Partecipante',
                  });
                  navigate('/watch-party');
                }}
              >
                Entra
              </button>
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
