import { type FormEvent, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Bell,
  Bookmark,
  Check,
  Copy,
  Download,
  Globe,
  KeyRound,
  LogOut,
  Palette,
  PlaySquare,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Trophy,
  Tv,
  Users,
} from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useBookmarks } from '@/modules/bookmarks';
import { useWatchPartyUiStore } from '@/modules/watch-party';
import { YouTubeAuthModal } from '@/modules/youtube';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { applyThemeToDocument, useAppShellStore } from '@/shared/store/appShell.store';
import type { ICoreUpdateStatus, PlayerExitBehavior, ScenaTheme } from '@/shared/types/scena.types';
import { copyToClipboard, isElectronDesktop } from '@/shared/utils/platformBridge';
import { useSettings, useSettingsMutations } from '../../hooks/useSettings';
import styles from './settings-main.module.css';

type SettingsSectionId =
  | 'appearance'
  | 'bookmarks'
  | 'sport'
  | 'twitch'
  | 'youtube'
  | 'notifications'
  | 'history_downloads'
  | 'watchparty_store'
  | 'sources'
  | 'system';

const SETTINGS_NAV: Array<{
  id: SettingsSectionId;
  label: string;
  desc: string;
  icon: typeof Palette;
  androidOnly?: boolean;
}> = [
  { id: 'appearance', label: 'Aspetto & Player', desc: 'Tema, uscita video e scorciatoie', icon: Palette },
  { id: 'bookmarks', label: 'Bookmarks', desc: 'Stato live Twitch, frequenza e ordine', icon: Bookmark },
  { id: 'sport', label: 'Sport', desc: 'Filtro Italia/Tutti, cache SWR e loghi', icon: Trophy },
  { id: 'twitch', label: 'Twitch', desc: 'Adatta/Riempi, profili MPV e blocco ad', icon: Tv },
  { id: 'youtube', label: 'YouTube', desc: 'Accesso Device Flow, test e diagnostica', icon: PlaySquare, androidOnly: true },
  { id: 'notifications', label: 'Notifiche', desc: 'Nuovi episodi, background e anteprima', icon: Bell },
  { id: 'history_downloads', label: 'Cronologia & Download', desc: 'Cache visualizzazioni e cartella', icon: Download },
  { id: 'watchparty_store', label: 'WatchParty & Store', desc: 'Nickname, broker TLS e catalogo', icon: Users },
  { id: 'sources', label: 'Sorgenti & Dominio', desc: 'StreamingCommunity e stato moduli', icon: Globe },
  { id: 'system', label: 'Sistema & Update', desc: 'Versione Core SCENA e aggiornamenti', icon: ShieldCheck },
];

function formatCacheBytes(bytes = 0): string {
  if (!bytes || bytes <= 0) return '0 KB';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

const HISTORY_SOURCES: Array<{ id: string; label: string }> = [
  { id: 'movies_tv', label: 'Film & Serie TV' },
  { id: 'anime', label: 'Anime' },
  { id: 'youtube', label: 'YouTube' },
  { id: 'twitch', label: 'Twitch' },
  { id: 'sport', label: 'Sport' },
];

const THEME_OPTIONS: Array<{ id: ScenaTheme; label: string; desc: string }> = [
  { id: 'dark', label: 'Scuro (SCENA)', desc: 'Tema predefinito con contrasto morbido' },
  { id: 'black', label: 'Nero OLED', desc: 'Sfondo nero assoluto per schermi OLED' },
  { id: 'light', label: 'Chiaro', desc: 'Interfaccia chiara ad alta leggibilità' },
];

const EXIT_BEHAVIOR_OPTIONS: Array<{ id: PlayerExitBehavior; label: string; desc: string }> = [
  {
    id: 'mini_player',
    label: 'Mini-player in-app (consigliato)',
    desc: 'Quando cambi sezione il video resta attivo in basso a destra dentro SCENA',
  },
  {
    id: 'system_pip',
    label: 'Picture-in-Picture di sistema',
    desc: 'Apre automaticamente la finestra video sempre in primo piano sopra le altre app',
  },
  {
    id: 'stop',
    label: 'Chiudi riproduzione',
    desc: 'Ferma il video e salva subito il punto esatto appena esci dal player',
  },
];

const PREVIEW_MULTI_SAMPLES = [
  { title: 'Solo Leveling', tv: false, s: 2, w: 8, k: 9, u: 1 },
  { title: 'Severance', tv: true, s: 2, w: 6, k: 8, u: 2 },
  { title: 'One Piece', tv: false, s: 1, w: 1120, k: 1121, u: 1 },
  { title: 'The Last of Us', tv: true, s: 2, w: 3, k: 4, u: 1 },
  { title: 'Dandadan', tv: false, s: 1, w: 10, k: 11, u: 1 },
];

export function SettingsPage() {
  const queryClient = useQueryClient();
  const [activeSection, setActiveSection] = useState<SettingsSectionId>('appearance');
  const [previewMode, setPreviewMode] = useState<'single' | 'multi'>('multi');
  const theme = useAppShellStore((s) => s.theme);
  const setTheme = useAppShellStore((s) => s.setTheme);
  const playerExitBehavior = useAppShellStore((s) => s.playerExitBehavior);
  const setPlayerExitBehavior = useAppShellStore((s) => s.setPlayerExitBehavior);
  const { data: settingsData } = useSettings();
  const { data: bookmarksData } = useBookmarks(true);
  const sources = settingsData?.sources || {};
  const { updateSettings, resetSettingsSection, refreshDomainFromTelegram } = useSettingsMutations();
  const [sectionNotice, setSectionNotice] = useState('');
  const [sportCacheBusy, setSportCacheBusy] = useState<'logos' | 'data' | null>(null);
  const sportCacheQuery = useQuery({
    queryKey: ['sport', 'cache-status'],
    queryFn: () => scenaClient.getSportCacheStatus(),
    enabled: activeSection === 'sport',
    staleTime: 10_000,
  });
  const isDesktopPlatform = isElectronDesktop();
  const visibleSettingsNav = SETTINGS_NAV.filter((item) => !item.androidOnly || !isDesktopPlatform);
  const [ytAuthModalOpen, setYtAuthModalOpen] = useState(false);
  const [ytTestBusy, setYtTestBusy] = useState(false);
  const [ytTestMsg, setYtTestMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [ytLogsCopied, setYtLogsCopied] = useState(false);
  const [ytManualCookie, setYtManualCookie] = useState('');
  const [ytManualBusy, setYtManualBusy] = useState(false);

  const ytAuthStatusQuery = useQuery({
    queryKey: ['youtube', 'auth-status'],
    queryFn: () => scenaClient.getYouTubeAuthStatus(),
    enabled: !isDesktopPlatform && activeSection === 'youtube',
    staleTime: 10_000,
  });
  const ytDiagLogsQuery = useQuery({
    queryKey: ['youtube', 'diag-logs'],
    queryFn: () => scenaClient.getYouTubeDiagnosticLogs(),
    enabled: !isDesktopPlatform && activeSection === 'youtube' && Boolean(settingsData?.settings?.youtube_diagnostic_logs_enabled),
    refetchInterval: !isDesktopPlatform && activeSection === 'youtube' && Boolean(settingsData?.settings?.youtube_diagnostic_logs_enabled) ? 5_000 : false,
  });
  const twitchAdblockQuery = useQuery({
    queryKey: ['twitch', 'adblock-status'],
    queryFn: () => scenaClient.getTwitchAdblockStatus(),
    enabled: activeSection === 'twitch' && isDesktopPlatform,
    refetchInterval: activeSection === 'twitch' && isDesktopPlatform ? 6_000 : false,
  });
  const [brokerHost, setBrokerHost] = useState('');
  const [brokerPort, setBrokerPort] = useState('8883');
  const [brokerUser, setBrokerUser] = useState('');
  const [brokerPass, setBrokerPass] = useState('');
  const [brokerNotice, setBrokerNotice] = useState('');
  const [wpNickname, setWpNickname] = useState('');
  const [wpNickNotice, setWpNickNotice] = useState('');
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
  const [defaultDownloadDir, setDefaultDownloadDir] = useState('');
  const [downloadDirNotice, setDownloadDirNotice] = useState('');

  const refreshYtHistoryStats = () => {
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
      .catch(() => { });
  };

  useEffect(() => {
    refreshYtHistoryStats();
  }, []);

  useEffect(() => {
    window.scena?.getStartupNotify?.().then((res) => {
      if (res && res.ok) {
        setStartupNotify(Boolean(res.openAtLogin));
        setStartupNotifySupported(Boolean(res.supported));
      }
    }).catch(() => { });
  }, []);

  useEffect(() => {
    window.scena?.getCoreUpdateStatus?.().then((st) => setCoreUpdate(st)).catch(() => { });
    return window.scena?.onCoreUpdateStatus?.((st) => {
      setCoreUpdate(st);
      if (st.status !== 'checking') setCoreUpdateBusy(false);
    });
  }, []);

  const historyEnabledMap = settingsData?.settings?.history_enabled || {
    movies_tv: true,
    anime: true,
    youtube: true,
    twitch: true,
    sport: true,
  };

  const notifyEnabled = settingsData?.settings?.notify_enabled !== false;
  const notifyOnAppOpen = settingsData?.settings?.notify_on_app_open !== false;
  const notifyKeepBackground = settingsData?.settings?.notify_keep_background !== false;
  const notifySound = settingsData?.settings?.notify_sound !== false;
  const notifyGroupMode = settingsData?.settings?.notify_group_mode === 'individual' ? 'individual' : 'grouped';
  const notifyMaxSeries = Math.max(1, Math.min(4, Number(settingsData?.settings?.notify_max_series || 4)));
  const notifyShowCounts = settingsData?.settings?.notify_show_counts !== false;
  const notifyTypes =
    settingsData?.settings?.notify_types === 'anime' || settingsData?.settings?.notify_types === 'tv'
      ? settingsData.settings.notify_types
      : 'all';
  const checkIntervalMin = Math.max(5, Number(settingsData?.settings?.bookmarks_check_interval_min || 15));
  const notifySelectedIds: string[] = Array.isArray(settingsData?.settings?.notify_selected_ids)
    ? settingsData.settings.notify_selected_ids.slice(0, 4)
    : [];

  const allEpisodicBookmarks = (bookmarksData?.items || []).filter((it) => {
    const src = String(it.source || '').toLowerCase();
    const cat = String(it.category || '').toLowerCase();
    const isAnime = src === 'anime' || cat === 'anime';
    const isTv = src === 'movies_tv' && (cat === 'tv' || Number(it.known_seasons || 0) > 0);
    return isAnime || isTv;
  });

  const handleToggleNotifySeries = (id: string) => {
    const exists = notifySelectedIds.includes(id);
    if (exists) {
      updateSettings.mutate({ notify_selected_ids: notifySelectedIds.filter((x) => x !== id) });
    } else {
      if (notifySelectedIds.length >= 4) return;
      updateSettings.mutate({ notify_selected_ids: [...notifySelectedIds, id] });
    }
  };

  const handleToggleHistorySource = (sourceId: string, nextEnabled: boolean) => {
    setHistoryNotice('');
    updateSettings.mutate(
      { history_enabled: { [sourceId]: nextEnabled } },
      {
        onSuccess: () => {
          setHistoryNotice(
            nextEnabled
              ? `Cronologia riattivata per ${HISTORY_SOURCES.find((x) => x.id === sourceId)?.label || sourceId}.`
              : `Cronologia disattivata per ${HISTORY_SOURCES.find((x) => x.id === sourceId)?.label || sourceId}.`
          );
        },
      }
    );
    if (sourceId === 'youtube') {
      void (async () => {
        await window.scena?.youtube?.updateSettings?.({ rememberHistory: nextEnabled });
      })();
    }
  };

  const handleClearHistory = async (source?: string) => {
    setHistoryNotice('');
    try {
      await scenaClient.clearWatchHistory(source);
      if (!source || source === 'youtube') {
        await window.scena?.youtube?.clearHistory?.();
      }
      queryClient.invalidateQueries({ queryKey: ['watch-history'] });
      refreshYtHistoryStats();
      setHistoryNotice(
        source
          ? `Cronologia svuotata per ${HISTORY_SOURCES.find((x) => x.id === source)?.label || source}.`
          : 'Tutta la cronologia visualizzazioni e la cache YouTube sono state svuotate.'
      );
    } catch (err) {
      setHistoryNotice(err instanceof Error ? err.message : 'Errore durante la pulizia della cronologia.');
    }
  };

  const currentDomain = settingsData?.settings?.streaming_community_domain || '';
  const [domainInput, setDomainInput] = useState(currentDomain);

  useEffect(() => {
    if (currentDomain) {
      setDomainInput(currentDomain);
    }
  }, [currentDomain]);

  useEffect(() => {
    const cb = settingsData?.settings?.watch_party_custom_broker;
    if (cb) {
      setBrokerHost(cb.host || '');
      setBrokerPort(String(cb.port || 8883));
      setBrokerUser(cb.username || '');
    } else {
      setBrokerHost('');
      setBrokerPort('8883');
      setBrokerUser('');
    }
    setWpNickname(settingsData?.settings?.watch_party_nickname || '');
    setWpLinkBase(settingsData?.settings?.watch_party_link_base_url || '');
    setCatalogUrl(settingsData?.settings?.store_catalog_url || '');
    setDefaultDownloadDir(settingsData?.settings?.download_dir || '');
  }, [
    settingsData?.settings?.watch_party_nickname,
    settingsData?.settings?.watch_party_custom_broker,
    settingsData?.settings?.watch_party_link_base_url,
    settingsData?.settings?.store_catalog_url,
    settingsData?.settings?.download_dir,
  ]);

  const handleCheckCoreUpdate = async () => {
    setCoreUpdateBusy(true);
    setCoreUpdateFeedback('');
    try {
      const res = await window.scena?.checkCoreUpdate?.();
      if (res && !res.ok && res.message) {
        setCoreUpdateFeedback(res.message);
      }
    } finally {
      setCoreUpdateBusy(false);
    }
  };

  const handleDownloadCoreUpdate = async () => {
    setCoreUpdateBusy(true);
    setCoreUpdateFeedback('');
    try {
      const res = await window.scena?.downloadCoreUpdate?.();
      if (res && !res.ok && res.message) {
        setCoreUpdateFeedback(res.message);
      }
    } finally {
      setCoreUpdateBusy(false);
    }
  };

  const handleInstallCoreUpdate = async () => {
    await window.scena?.installCoreUpdate?.();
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
          setBrokerNotice(
            brokerHost.trim()
              ? 'Broker personale salvato. Le nuove stanze WatchParty lo useranno con priorità.'
              : 'Broker personale rimosso: verranno usati i broker pubblici di SCENA.'
          );
        },
      }
    );
  };

  const handleSaveWpNickname = (e: FormEvent) => {
    e.preventDefault();
    const clean = wpNickname.trim().slice(0, 32) || 'Utente';
    setWpNickNotice('');
    setWpNickname(clean);
    useWatchPartyUiStore.getState().setNicknameDraft(clean);
    updateSettings.mutate(
      { watch_party_nickname: clean },
      {
        onSuccess: () => {
          setWpNickNotice(`Nickname WatchParty salvato: "${clean}". Verrà usato in automatico nelle nuove stanze.`);
        },
      }
    );
  };

  const handleSaveLinks = (e: FormEvent) => {
    e.preventDefault();
    setLinksNotice('');
    updateSettings.mutate(
      {
        watch_party_link_base_url: wpLinkBase.trim(),
        store_catalog_url: catalogUrl.trim(),
      },
      {
        onSuccess: () => {
          setLinksNotice('URL salvati correttamente.');
        },
      }
    );
  };

  const handleThemeChange = (nextTheme: ScenaTheme) => {
    setTheme(nextTheme);
    applyThemeToDocument(nextTheme);
    updateSettings.mutate({ theme: nextTheme });
  };

  const handleExitBehaviorChange = (nextBehavior: PlayerExitBehavior) => {
    setPlayerExitBehavior(nextBehavior);
    updateSettings.mutate({ player_exit_behavior: nextBehavior });
  };

  const handleDomainSubmit = (e: FormEvent) => {
    e.preventDefault();
    updateSettings.mutate(
      { streaming_community_override: domainInput.trim() },
      {
        onSuccess: () => {
          queryClient.invalidateQueries({ queryKey: ['movies-tv'] });
        },
      }
    );
  };

  const handleTestNotification = async (mode: 'single' | 'multi' | 'auto') => {
    setStartupNotifyMsg('');
    const res = await window.scena?.testEpisodeNotification?.({ mode });
    if (res?.message) setStartupNotifyMsg(res.message);
  };

  const selectedPool =
    notifySelectedIds.length > 0
      ? notifySelectedIds
          .map((id) => allEpisodicBookmarks.find((it) => it.id === id))
          .filter((it): it is NonNullable<typeof it> => Boolean(it))
      : allEpisodicBookmarks.filter((it) => {
          const src = String(it.source || '').toLowerCase();
          const cat = String(it.category || '').toLowerCase();
          const isAnime = src === 'anime' || cat === 'anime';
          const isTv = src === 'movies_tv';
          if (notifyTypes === 'anime' && !isAnime) return false;
          if (notifyTypes === 'tv' && !isTv) return false;
          return it.watched_state !== 'watched';
        });

  const realBookmarkSamples = selectedPool
    .map((it) => {
      const tv = String(it.source || '').toLowerCase() === 'movies_tv';
      const s = Math.max(1, Number(it.tracked_season || 1));
      const w = Math.max(0, Number(it.watched_episodes || 0));
      const k = Math.max(0, Number(it.known_episodes || 0));
      const u = typeof it.unseen_episodes === 'number' ? Math.max(0, it.unseen_episodes) : Math.max(0, k - w);
      return { title: it.title, tv, s, w, k, u };
    })
    .filter((it) => it.k > 0 && it.u > 0)
    .slice(0, 4);

  const filteredPreviewSamples =
    realBookmarkSamples.length > 0
      ? realBookmarkSamples
      : PREVIEW_MULTI_SAMPLES.filter((it) => {
          if (notifyTypes === 'anime') return !it.tv;
          if (notifyTypes === 'tv') return it.tv;
          return true;
        });

  const singleSample = filteredPreviewSamples[0] || PREVIEW_MULTI_SAMPLES[0];
  const previewSingleTitle = singleSample.title;
  const previewSingleBody =
    singleSample.u <= 0
      ? singleSample.tv
        ? `Stagione ${singleSample.s} · In pari (${singleSample.w}/${singleSample.k} visti)`
        : `In pari (${singleSample.w}/${singleSample.k} visti)`
      : notifyShowCounts
        ? singleSample.tv
          ? `Stagione ${singleSample.s} · ${singleSample.u} da vedere (${singleSample.w}/${singleSample.k} visti)`
          : `${singleSample.u} da vedere (${singleSample.w}/${singleSample.k} visti)`
        : singleSample.tv
          ? `Stagione ${singleSample.s} · ${singleSample.u} ${singleSample.u === 1 ? 'episodio da vedere' : 'episodi da vedere'}`
          : `${singleSample.u} ${singleSample.u === 1 ? 'episodio da vedere' : 'episodi da vedere'}`;

  const previewMultiLines = filteredPreviewSamples.slice(0, notifyMaxSeries).map((it) => {
    const prefix = it.tv ? `S${it.s} · ` : '';
    if (it.u <= 0) {
      return `• ${it.title} — ${prefix}In pari (${it.w}/${it.k})`;
    }
    if (!notifyShowCounts) {
      return `• ${it.title} — ${prefix}${it.u} da vedere`;
    }
    return `• ${it.title} — ${prefix}${it.u} da vedere (${it.w}/${it.k} visti)`;
  });
  if (filteredPreviewSamples.length > notifyMaxSeries) {
    previewMultiLines.push(`…e altre ${filteredPreviewSamples.length - notifyMaxSeries} serie nei Bookmark`);
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1>Impostazioni</h1>
        <p>Personalizza aspetto, notifiche episodi, cronologia, WatchParty e sorgenti di SCENA.</p>
      </header>

      <div className={styles.shell}>
        <nav className={styles.sidebar} aria-label="Indice impostazioni">
          {visibleSettingsNav.map((item) => {
            const Icon = item.icon;
            const active = activeSection === item.id;
            return (
              <button
                key={item.id}
                type="button"
                className={`${styles.navBtn} ${active ? styles.navBtnActive : ''}`}
                onClick={() => setActiveSection(item.id)}
              >
                <Icon size={17} className={styles.navIcon} />
                <div className={styles.navText}>
                  <span className={styles.navLabel}>{item.label}</span>
                  <span className={styles.navDesc}>{item.desc}</span>
                </div>
              </button>
            );
          })}
        </nav>

        <div className={styles.content}>
          {activeSection === 'bookmarks' ? (
            <section className={`ft-card ${styles.section}`}>
              <div className={styles.sectionHeaderRow}>
                <div>
                  <h2>Bookmarks &amp; Stato Live Twitch</h2>
                  <p className={styles.hint}>
                    Gestisci controllo live Twitch, frequenza di aggiornamento e ordinamento nella scheda Bookmark. Le modifiche sono immediate.
                  </p>
                </div>
                <button
                  type="button"
                  className="sc-btn-secondary"
                  disabled={resetSettingsSection.isPending}
                  onClick={() => {
                    setSectionNotice('');
                    resetSettingsSection.mutate('bookmarks', {
                      onSuccess: () => {
                        queryClient.invalidateQueries({ queryKey: ['bookmarks'] });
                        setSectionNotice('Impostazioni Bookmarks ripristinate ai valori predefiniti.');
                      },
                    });
                  }}
                >
                  <RotateCcw size={14} />
                  <span>Ripristina predefiniti</span>
                </button>
              </div>

              {sectionNotice ? <p className={styles.notice}>{sectionNotice}</p> : null}

              <div className={styles.toggleStack}>
                <label className={styles.toggleRow}>
                  <div>
                    <strong>
                      Controllo stato live Twitch <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                    </strong>
                    <span>Verifica in batch lo stato live, gli spettatori e da quanto tempo gli streamer salvati sono in diretta.</span>
                  </div>
                  <input
                    type="checkbox"
                    checked={settingsData?.settings?.bookmarks_twitch_v2 !== false}
                    onChange={(e) =>
                      updateSettings.mutate(
                        { bookmarks_twitch_v2: e.target.checked },
                        { onSuccess: () => queryClient.invalidateQueries({ queryKey: ['bookmarks'] }) }
                      )
                    }
                  />
                </label>

                <label className={styles.toggleRow}>
                  <div>
                    <strong>
                      Streamer in live in cima <span className={styles.scopePillB}>Sincronizzata · Tipo B</span>
                    </strong>
                    <span>Mostra automaticamente gli streamer in diretta subito sotto i contenuti pinnati, lasciando gli offline confermati in fondo.</span>
                  </div>
                  <input
                    type="checkbox"
                    checked={settingsData?.settings?.bookmarks_twitch_live_on_top !== false}
                    onChange={(e) =>
                      updateSettings.mutate(
                        { bookmarks_twitch_live_on_top: e.target.checked },
                        { onSuccess: () => queryClient.invalidateQueries({ queryKey: ['bookmarks'] }) }
                      )
                    }
                  />
                </label>

                <label className={styles.toggleRow}>
                  <div>
                    <strong>
                      Mostra badge &laquo;Stato non aggiornato&raquo; <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                    </strong>
                    <span>Avvisa quando la rete o Twitch non rispondono e viene mostrato l&apos;ultimo stato noto senza segnare falsi offline.</span>
                  </div>
                  <input
                    type="checkbox"
                    checked={settingsData?.settings?.bookmarks_twitch_show_stale_badge !== false}
                    onChange={(e) =>
                      updateSettings.mutate({ bookmarks_twitch_show_stale_badge: e.target.checked })
                    }
                  />
                </label>
              </div>

              <div className={styles.selectGrid}>
                <label className={styles.fieldBox}>
                  <span>
                    Frequenza aggiornamento live <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                  </span>
                  <select
                    className={styles.selectInput}
                    value={settingsData?.settings?.bookmarks_twitch_refresh_sec ?? 60}
                    disabled={settingsData?.settings?.bookmarks_twitch_v2 === false}
                    onChange={(e) =>
                      updateSettings.mutate(
                        { bookmarks_twitch_refresh_sec: Number(e.target.value) as 30 | 60 | 300 | 0 },
                        { onSuccess: () => queryClient.invalidateQueries({ queryKey: ['bookmarks'] }) }
                      )
                    }
                  >
                    <option value={30}>Ogni 30 secondi</option>
                    <option value={60}>Ogni 1 minuto (predefinito)</option>
                    <option value={300}>Ogni 5 minuti</option>
                    <option value={0}>Solo manuale (pulsante Controlla ora)</option>
                  </select>
                </label>
              </div>

              <details className={styles.advancedBox}>
                <summary className={styles.advancedSummary}>Avanzate</summary>
                <div className={styles.advancedBody}>
                  <label className={styles.fieldBox}>
                    <span>
                      Intervallo controllo automatico nuovi episodi serie/anime <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                    </span>
                    <select
                      className={styles.selectInput}
                      value={checkIntervalMin}
                      onChange={(e) =>
                        updateSettings.mutate({ bookmarks_check_interval_min: Number(e.target.value) })
                      }
                    >
                      <option value={5}>Ogni 5 minuti</option>
                      <option value={15}>Ogni 15 minuti (predefinito)</option>
                      <option value={30}>Ogni 30 minuti</option>
                      <option value={60}>Ogni 60 minuti</option>
                    </select>
                  </label>
                </div>
              </details>
            </section>
          ) : null}

          {!isDesktopPlatform && activeSection === 'youtube' ? (
            <section className={`ft-card ${styles.section}`}>
              <div className={styles.sectionHeaderRow}>
                <div>
                  <h2>YouTube · Accesso Android &amp; Diagnostica</h2>
                  <p className={styles.hint}>
                    Collega YouTube tramite Device Flow nel browser di sistema (Custom Tab), verifica la sessione e consulta i log sanitizzati.
                  </p>
                </div>
                <button
                  type="button"
                  className="sc-btn-secondary"
                  disabled={resetSettingsSection.isPending}
                  onClick={() => {
                    setSectionNotice('');
                    resetSettingsSection.mutate('youtube', {
                      onSuccess: () => {
                        setSectionNotice('Impostazioni YouTube ripristinate ai valori predefiniti.');
                      },
                    });
                  }}
                >
                  <RotateCcw size={14} />
                  <span>Ripristina predefiniti</span>
                </button>
              </div>

              {sectionNotice ? <p className={styles.notice}>{sectionNotice}</p> : null}

              <div className={styles.sourcesList}>
                <div className={styles.sourceRow}>
                  <div className={styles.sourceInfo}>
                    <strong>
                      Account collegato:{' '}
                      {ytAuthStatusQuery.data?.authenticated
                        ? ytAuthStatusQuery.data.account_name || 'Account YouTube'
                        : ytAuthStatusQuery.data?.has_saved_credentials
                          ? `${ytAuthStatusQuery.data.account_name || 'Account YouTube'} (Scaduto)`
                          : 'Non collegato'}
                    </strong>
                    <span className={styles.helper}>
                      {ytAuthStatusQuery.data?.authenticated ? (
                        <span className={styles.statusPillOk}>
                          Sessione valida ({ytAuthStatusQuery.data.auth_mode === 'oauth' ? 'Device Flow TVHTML5' : 'Cookie'})
                        </span>
                      ) : ytAuthStatusQuery.data?.credential_state === 'expired' ? (
                        <span className={styles.statusPillErr}>
                          {ytAuthStatusQuery.data.last_error || 'Sessione scaduta: premi Ricollega'}
                        </span>
                      ) : (
                        'Token e cookie restano solo sul dispositivo e non vengono mai sincronizzati nel cloud.'
                      )}
                    </span>
                  </div>

                  <div className={styles.row}>
                    <button
                      type="button"
                      className="sc-btn-primary"
                      onClick={() => setYtAuthModalOpen(true)}
                    >
                      <KeyRound size={14} />
                      <span>{ytAuthStatusQuery.data?.has_saved_credentials ? 'Ricollega' : 'Accedi'}</span>
                    </button>

                    <button
                      type="button"
                      className="sc-btn-secondary"
                      disabled={ytTestBusy}
                      onClick={async () => {
                        setYtTestBusy(true);
                        setYtTestMsg(null);
                        try {
                          const res = await scenaClient.testYouTubeConnection();
                          setYtTestMsg({ ok: res.valid, text: res.message });
                          await ytAuthStatusQuery.refetch();
                          if (settingsData?.settings?.youtube_diagnostic_logs_enabled) {
                            await ytDiagLogsQuery.refetch();
                          }
                        } catch (err) {
                          setYtTestMsg({
                            ok: false,
                            text: err instanceof Error ? err.message : 'Impossibile completare il test di connessione.',
                          });
                        } finally {
                          setYtTestBusy(false);
                        }
                      }}
                    >
                      <RefreshCw size={14} />
                      <span>{ytTestBusy ? 'Verifica…' : 'Test connessione'}</span>
                    </button>

                    {ytAuthStatusQuery.data?.has_saved_credentials || ytAuthStatusQuery.data?.authenticated ? (
                      <button
                        type="button"
                        className="sc-btn-secondary"
                        onClick={async () => {
                          await scenaClient.logoutYouTubeAuth();
                          setYtTestMsg({ ok: true, text: 'Disconnesso da YouTube su questo dispositivo.' });
                          await ytAuthStatusQuery.refetch();
                          queryClient.invalidateQueries({ queryKey: ['youtube'] });
                        }}
                      >
                        <LogOut size={14} />
                        <span>Esci</span>
                      </button>
                    ) : null}
                  </div>
                </div>
              </div>

              {ytTestMsg ? (
                <p className={ytTestMsg.ok ? styles.statusPillOk : styles.statusPillErr} style={{ fontSize: 13 }}>
                  {ytTestMsg.text}
                </p>
              ) : null}

              <div className={styles.selectGrid}>
                <label className={styles.fieldBox}>
                  <span>
                    Metodo di accesso predefinito <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                  </span>
                  <select
                    className={styles.selectInput}
                    value={settingsData?.settings?.youtube_android_auth_method || 'device_flow'}
                    onChange={(e) =>
                      updateSettings.mutate({
                        youtube_android_auth_method: e.target.value as 'device_flow' | 'cookie_manual',
                      })
                    }
                  >
                    <option value="device_flow">Device Flow nel browser / Custom Tab (consigliato)</option>
                    <option value="cookie_manual">Cookie manuale (in Avanzate)</option>
                  </select>
                </label>
              </div>

              <div className={styles.toggleStack}>
                <label className={styles.toggleRow}>
                  <div>
                    <strong>
                      Salva log diagnostici (senza dati sensibili) <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                    </strong>
                    <span>Registra codici HTTP ed esiti Innertube oscurando automaticamente token, cookie ed email.</span>
                  </div>
                  <input
                    type="checkbox"
                    checked={Boolean(settingsData?.settings?.youtube_diagnostic_logs_enabled)}
                    onChange={(e) =>
                      updateSettings.mutate({ youtube_diagnostic_logs_enabled: e.target.checked })
                    }
                  />
                </label>
              </div>

              {settingsData?.settings?.youtube_diagnostic_logs_enabled ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div className={styles.row}>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      onClick={async () => {
                        const text = (ytDiagLogsQuery.data?.logs || []).join('\n') || 'Nessun log diagnostico YouTube.';
                        if (await copyToClipboard(text)) {
                          setYtLogsCopied(true);
                          window.setTimeout(() => setYtLogsCopied(false), 2000);
                        }
                      }}
                    >
                      {ytLogsCopied ? <Check size={14} /> : <Copy size={14} />}
                      <span>{ytLogsCopied ? 'Log copiati!' : 'Copia log'}</span>
                    </button>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      onClick={async () => {
                        await scenaClient.clearYouTubeDiagnosticLogs();
                        await ytDiagLogsQuery.refetch();
                      }}
                    >
                      <Trash2 size={14} />
                      <span>Pulisci log</span>
                    </button>
                  </div>
                  <pre className={styles.diagLogBox}>
                    {(ytDiagLogsQuery.data?.logs || []).length > 0
                      ? ytDiagLogsQuery.data!.logs.join('\n')
                      : 'Nessun evento diagnostico registrato.'}
                  </pre>
                </div>
              ) : null}

              <details
                className={styles.advancedBox}
                open={settingsData?.settings?.youtube_android_auth_method === 'cookie_manual'}
              >
                <summary className={styles.advancedSummary}>Avanzate · Inserimento Cookie manuale</summary>
                <div className={styles.advancedBody}>
                  <p className={styles.helper} style={{ margin: 0 }}>
                    Richiede un header <code>Cookie</code> completo contenente <code>SID</code> (o{' '}
                    <code>__Secure-1PSID</code> / <code>__Secure-3PSID</code>) e <code>SAPISID</code>. Credenziali incomplete o scadute non vengono salvate.
                  </p>
                  <div className={styles.row}>
                    <input
                      type="password"
                      className={styles.input}
                      value={ytManualCookie}
                      onChange={(e) => setYtManualCookie(e.target.value)}
                      placeholder="Incolla header Cookie completo da youtube.com…"
                    />
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      disabled={ytManualBusy || !ytManualCookie.trim()}
                      onClick={async () => {
                        setYtManualBusy(true);
                        setYtTestMsg(null);
                        try {
                          await scenaClient.loginYouTubeWithToken(ytManualCookie.trim());
                          setYtManualCookie('');
                          setYtTestMsg({ ok: true, text: 'Cookie YouTube verificato e collegato con successo.' });
                          await ytAuthStatusQuery.refetch();
                          queryClient.invalidateQueries({ queryKey: ['youtube'] });
                        } catch (err) {
                          setYtTestMsg({
                            ok: false,
                            text: err instanceof Error ? err.message : 'Cookie non valido.',
                          });
                        } finally {
                          setYtManualBusy(false);
                        }
                      }}
                    >
                      {ytManualBusy ? 'Verifico…' : 'Verifica e salva'}
                    </button>
                  </div>
                </div>
              </details>

              <YouTubeAuthModal
                open={ytAuthModalOpen}
                onClose={() => setYtAuthModalOpen(false)}
                onSuccess={() => {
                  void ytAuthStatusQuery.refetch();
                  setYtTestMsg({ ok: true, text: 'Account YouTube collegato correttamente.' });
                }}
              />
            </section>
          ) : null}

          {activeSection === 'twitch' ? (
            <section className={`ft-card ${styles.section}`}>
              <div className={styles.sectionHeaderRow}>
                <div>
                  <h2>Twitch &amp; Riproduzione Live</h2>
                  <p className={styles.hint}>
                    Adattamento 16:9 senza tagli, profili di latenza MPV, qualità predefinita e proxy locale anti-pubblicità.
                  </p>
                </div>
                <button
                  type="button"
                  className="sc-btn-secondary"
                  disabled={resetSettingsSection.isPending}
                  onClick={() => {
                    setSectionNotice('');
                    resetSettingsSection.mutate('twitch', {
                      onSuccess: () => {
                        void twitchAdblockQuery.refetch();
                        setSectionNotice('Impostazioni Twitch ripristinate ai valori predefiniti.');
                      },
                    });
                  }}
                >
                  <RotateCcw size={14} />
                  <span>Ripristina predefiniti</span>
                </button>
              </div>

              {sectionNotice ? <p className={styles.notice}>{sectionNotice}</p> : null}

              <div className={styles.selectGrid}>
                {isDesktopPlatform ? (
                  <>
                    <label className={styles.fieldBox}>
                      <span>
                        Adattamento video <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                      </span>
                      <select
                        className={styles.selectInput}
                        value={settingsData?.settings?.twitch_video_fit || 'fit'}
                        onChange={(e) =>
                          updateSettings.mutate({ twitch_video_fit: e.target.value as 'fit' | 'fill' })
                        }
                      >
                        <option value="fit">Adatta — mostra sempre l&apos;intero 16:9 senza tagli (predefinito)</option>
                        <option value="fill">Riempi — riempie il riquadro ritagliando i bordi (panscan)</option>
                      </select>
                    </label>

                    <label className={styles.fieldBox}>
                      <span>
                        Profilo di riproduzione MPV <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                      </span>
                      <select
                        className={styles.selectInput}
                        value={settingsData?.settings?.twitch_playback_profile || 'stable_anti_ad'}
                        onChange={(e) =>
                          updateSettings.mutate({
                            twitch_playback_profile: e.target.value as 'stable_anti_ad' | 'low_latency',
                          })
                        }
                      >
                        <option value="stable_anti_ad">Stabile anti-ad — cuscinetto anti-scatti (~4.7 s, predefinito)</option>
                        <option value="low_latency">Bassa latenza — vicino al tempo reale (~1.8 s)</option>
                      </select>
                    </label>

                    <label className={styles.fieldBox}>
                      <span>
                        Nascondi controlli dopo <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                      </span>
                      <select
                        className={styles.selectInput}
                        value={settingsData?.settings?.twitch_controls_hide_delay_ms ?? 2500}
                        onChange={(e) =>
                          updateSettings.mutate({
                            twitch_controls_hide_delay_ms: Number(e.target.value) as 1000 | 2500 | 5000 | 0,
                          })
                        }
                      >
                        <option value={1000}>1 secondo</option>
                        <option value={2500}>2,5 secondi (predefinito)</option>
                        <option value={5000}>5 secondi</option>
                        <option value={0}>Mai (sempre visibili)</option>
                      </select>
                    </label>
                  </>
                ) : null}

                <label className={styles.fieldBox}>
                  <span>
                    Qualità predefinita <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                  </span>
                  <select
                    className={styles.selectInput}
                    value={settingsData?.settings?.twitch_default_quality ?? ''}
                    onChange={(e) => updateSettings.mutate({ twitch_default_quality: e.target.value })}
                  >
                    <option value="">Auto (migliore disponibile)</option>
                    <option value="source">Sorgente (Source / 1080p60)</option>
                    <option value="1080p">1080p</option>
                    <option value="720p">720p</option>
                    <option value="480p">480p</option>
                  </select>
                </label>
              </div>

              {isDesktopPlatform ? (
                <>
                  <div className={styles.toggleStack}>
                    <label className={styles.toggleRow}>
                      <div>
                        <strong>
                          Controlli sopra il video a schermo intero (sperimentale){' '}
                          <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                        </strong>
                        <span>
                          Mostra la barra controlli in una finestra overlay trasparente sopra MPV senza mai spostare né ridimensionare la live. Disattivala per tornare al comportamento classico.
                        </span>
                      </div>
                      <input
                        type="checkbox"
                        checked={settingsData?.settings?.twitch_overlay_controls_mode !== false}
                        onChange={(e) =>
                          updateSettings.mutate({ twitch_overlay_controls_mode: e.target.checked })
                        }
                      />
                    </label>

                    <label className={styles.toggleRow}>
                      <div>
                        <strong>
                          Nascondi il cursore quando inattivo <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                        </strong>
                        <span>Nasconde automaticamente il puntatore del mouse insieme ai controlli durante la visione.</span>
                      </div>
                      <input
                        type="checkbox"
                        checked={settingsData?.settings?.twitch_hide_cursor_on_idle !== false}
                        onChange={(e) =>
                          updateSettings.mutate({ twitch_hide_cursor_on_idle: e.target.checked })
                        }
                      />
                    </label>

                    <label className={styles.toggleRow}>
                      <div>
                        <strong>
                          Catch-up automatico della velocità <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                        </strong>
                        <span>Recupera dolcemente il ritardo accumulato senza saltare fotogrammi né alterare il tono della voce.</span>
                      </div>
                      <input
                        type="checkbox"
                        checked={settingsData?.settings?.twitch_auto_speed_catchup !== false}
                        onChange={(e) => updateSettings.mutate({ twitch_auto_speed_catchup: e.target.checked })}
                      />
                    </label>

                    <label className={styles.toggleRow}>
                      <div>
                        <strong>
                          Blocco pubblicità (AdStripper locale) <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                        </strong>
                        <span>
                          Filtra gli spot HLS tramite proxy locale{' · '}
                          {twitchAdblockQuery.data?.status === 'active' ? (
                            <strong className={styles.statusPillOk}>
                              Attivo (127.0.0.1:{twitchAdblockQuery.data.port} · {twitchAdblockQuery.data.ads_blocked_count} spot filtrati)
                            </strong>
                          ) : twitchAdblockQuery.data?.status === 'error' ? (
                            <strong className={styles.statusPillErr}>
                              Errore: {twitchAdblockQuery.data.last_error || 'proxy non avviato'}
                            </strong>
                          ) : (
                            <strong className={styles.helper}>Disattivato</strong>
                          )}
                        </span>
                      </div>
                      <input
                        type="checkbox"
                        checked={settingsData?.settings?.twitch_ad_stripper_enabled !== false}
                        onChange={(e) =>
                          updateSettings.mutate(
                            { twitch_ad_stripper_enabled: e.target.checked },
                            { onSuccess: () => void twitchAdblockQuery.refetch() }
                          )
                        }
                      />
                    </label>
                  </div>

                  <details className={styles.advancedBox}>
                    <summary className={styles.advancedSummary}>Avanzate (buffer MPV, catch-up e log anti-ad)</summary>
                    <div className={styles.advancedBody}>
                      <div className={styles.warningBanner}>
                        <AlertTriangle size={15} />
                        <span>Cambiarle può causare scatti o buffering su connessioni instabili.</span>
                        <button
                          type="button"
                          className="sc-btn-secondary"
                          style={{ marginLeft: 'auto', height: 28, padding: '0 10px', fontSize: 12 }}
                          onClick={() =>
                            updateSettings.mutate({
                              twitch_mpv_cache_secs: 12,
                              twitch_mpv_demuxer_max_mb: 48,
                              twitch_max_catchup_speed: 1.08,
                            })
                          }
                        >
                          Ripristina predefiniti
                        </button>
                      </div>

                      <div className={styles.selectGrid}>
                        <label className={styles.fieldBox}>
                          <span>
                            Dimensione cache MPV (secondi) <span className={styles.scopePillA}>Tipo A</span>
                          </span>
                          <select
                            className={styles.selectInput}
                            value={settingsData?.settings?.twitch_mpv_cache_secs ?? 12}
                            onChange={(e) =>
                              updateSettings.mutate({ twitch_mpv_cache_secs: Number(e.target.value) })
                            }
                          >
                            <option value={4}>4 s (minima, rischio scatti)</option>
                            <option value={6}>6 s (bassa latenza)</option>
                            <option value={12}>12 s (predefinito equilibrato)</option>
                            <option value={20}>20 s (rete instabile)</option>
                            <option value={30}>30 s (massima stabilità)</option>
                          </select>
                        </label>

                        <label className={styles.fieldBox}>
                          <span>
                            Buffer readahead demuxer MPV (MB) <span className={styles.scopePillA}>Tipo A</span>
                          </span>
                          <select
                            className={styles.selectInput}
                            value={settingsData?.settings?.twitch_mpv_demuxer_max_mb ?? 48}
                            onChange={(e) =>
                              updateSettings.mutate({ twitch_mpv_demuxer_max_mb: Number(e.target.value) })
                            }
                          >
                            <option value={24}>24 MB</option>
                            <option value={48}>48 MB (predefinito)</option>
                            <option value={96}>96 MB</option>
                            <option value={128}>128 MB</option>
                          </select>
                        </label>

                        <label className={styles.fieldBox}>
                          <span>
                            Velocità massima catch-up <span className={styles.scopePillA}>Tipo A</span>
                          </span>
                          <select
                            className={styles.selectInput}
                            value={String(settingsData?.settings?.twitch_max_catchup_speed ?? 1.08)}
                            disabled={settingsData?.settings?.twitch_auto_speed_catchup === false}
                            onChange={(e) =>
                              updateSettings.mutate({ twitch_max_catchup_speed: Number(e.target.value) })
                            }
                          >
                            <option value="1.04">1.04x (impercettibile)</option>
                            <option value="1.08">1.08x (predefinito)</option>
                            <option value="1.12">1.12x (rapido)</option>
                            <option value="1.18">1.18x (aggressivo)</option>
                          </select>
                        </label>
                      </div>

                      <label className={styles.toggleRow}>
                        <div>
                          <strong>
                            Mostra log blocco pubblicità <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                          </strong>
                          <span>Visualizza gli eventi del proxy HLS locale senza esporre token o credenziali.</span>
                        </div>
                        <input
                          type="checkbox"
                          checked={Boolean(settingsData?.settings?.twitch_show_adblock_logs)}
                          onChange={(e) => updateSettings.mutate({ twitch_show_adblock_logs: e.target.checked })}
                        />
                      </label>

                      {settingsData?.settings?.twitch_show_adblock_logs ? (
                        <pre className={styles.diagLogBox}>
                          {(twitchAdblockQuery.data?.logs || []).length > 0
                            ? twitchAdblockQuery.data!.logs.join('\n')
                            : 'Nessun evento registrato in questa sessione.'}
                        </pre>
                      ) : null}
                    </div>
                  </details>
                </>
              ) : null}
            </section>
          ) : null}

          {activeSection === 'sport' ? (
            <section className={`ft-card ${styles.section}`}>
              <div className={styles.sectionHeaderRow}>
                <div>
                  <h2>Sport · Velocità Home, Live &amp; Cache</h2>
                  <p className={styles.hint}>
                    Configura filtro geografico predefinito, frequenza di aggiornamento dei punteggi live, precaricamento e cache su disco.
                  </p>
                </div>
                <button
                  type="button"
                  className="sc-btn-secondary"
                  disabled={resetSettingsSection.isPending}
                  onClick={() => {
                    setSectionNotice('');
                    resetSettingsSection.mutate('sport', {
                      onSuccess: () => {
                        setSectionNotice('Impostazioni Sport ripristinate ai valori predefiniti.');
                      },
                    });
                  }}
                >
                  <RotateCcw size={14} />
                  <span>Ripristina predefiniti</span>
                </button>
              </div>

              {sectionNotice ? <p className={styles.notice}>{sectionNotice}</p> : null}

              <div className={styles.selectGrid}>
                <label className={styles.fieldBox}>
                  <span>
                    Filtro predefinito all&apos;apertura <span className={styles.scopePillB}>Sincronizzata · Tipo B</span>
                  </span>
                  <select
                    className={styles.selectInput}
                    value={settingsData?.settings?.sport_default_filter || 'italy'}
                    onChange={(e) =>
                      updateSettings.mutate({ sport_default_filter: e.target.value as 'italy' | 'all' })
                    }
                  >
                    <option value="italy">Italia — squadre, serie e atleti italiani (predefinito)</option>
                    <option value="all">Tutti — tutte le competizioni internazionali</option>
                  </select>
                </label>

                <label className={styles.fieldBox}>
                  <span>
                    Intervallo aggiornamento match live <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                  </span>
                  <select
                    className={styles.selectInput}
                    value={settingsData?.settings?.sport_live_refresh_sec ?? 30}
                    disabled={settingsData?.settings?.sport_auto_refresh === false}
                    onChange={(e) =>
                      updateSettings.mutate({ sport_live_refresh_sec: Number(e.target.value) as 15 | 30 | 60 })
                    }
                  >
                    <option value={15}>Ogni 15 secondi</option>
                    <option value={30}>Ogni 30 secondi (predefinito)</option>
                    <option value={60}>Ogni 1 minuto</option>
                  </select>
                </label>
              </div>

              <div className={styles.toggleStack}>
                <label className={styles.toggleRow}>
                  <div>
                    <strong>
                      Aggiornamento automatico <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                    </strong>
                    <span>Aggiorna automaticamente in background i punteggi e i minuti dei match in diretta con priorità.</span>
                  </div>
                  <input
                    type="checkbox"
                    checked={settingsData?.settings?.sport_auto_refresh !== false}
                    onChange={(e) => updateSettings.mutate({ sport_auto_refresh: e.target.checked })}
                  />
                </label>

                <label className={styles.toggleRow}>
                  <div>
                    <strong>
                      Precarica Sport all&apos;avvio <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                    </strong>
                    <span>Riscalda indice loghi e cache SWR in background appena apri SCENA per un&apos;apertura istantanea.</span>
                  </div>
                  <input
                    type="checkbox"
                    checked={settingsData?.settings?.sport_prewarm_on_startup !== false}
                    onChange={(e) => updateSettings.mutate({ sport_prewarm_on_startup: e.target.checked })}
                  />
                </label>
              </div>

              <div className={styles.sourcesList}>
                <div className={styles.sourceRow}>
                  <div className={styles.sourceInfo}>
                    <strong>
                      Cache dei loghi <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                    </strong>
                    <span className={styles.helper}>
                      Dimensione attuale: <strong>{formatCacheBytes(sportCacheQuery.data?.logos_total_bytes)}</strong> (
                      {sportCacheQuery.data?.logos_lookup_entries || 0} lookup salvati incl. negative-hit ·{' '}
                      {sportCacheQuery.data?.logos_http_files || 0} stemmi remoti su disco)
                    </span>
                  </div>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    disabled={sportCacheBusy !== null}
                    onClick={async () => {
                      setSportCacheBusy('logos');
                      setSectionNotice('');
                      try {
                        await scenaClient.clearSportCache('logos');
                        await sportCacheQuery.refetch();
                        setSectionNotice('Cache dei loghi Sport svuotata.');
                      } finally {
                        setSportCacheBusy(null);
                      }
                    }}
                  >
                    <Trash2 size={14} />
                    <span>{sportCacheBusy === 'logos' ? 'Svuotamento…' : 'Svuota cache'}</span>
                  </button>
                </div>

                <div className={styles.sourceRow}>
                  <div className={styles.sourceInfo}>
                    <strong>
                      Cache dei dati sport (SWR) <span className={styles.scopePillA}>Dispositivo · Tipo A</span>
                    </strong>
                    <span className={styles.helper}>
                      Dimensione attuale: <strong>{formatCacheBytes(sportCacheQuery.data?.data_bytes)}</strong> (
                      {sportCacheQuery.data?.data_matches || 0} partite indicizzate su disco)
                    </span>
                  </div>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    disabled={sportCacheBusy !== null}
                    onClick={async () => {
                      setSportCacheBusy('data');
                      setSectionNotice('');
                      try {
                        await scenaClient.clearSportCache('data');
                        queryClient.invalidateQueries({ queryKey: ['sport'] });
                        await sportCacheQuery.refetch();
                        setSectionNotice('Cache SWR dei dati Sport svuotata.');
                      } finally {
                        setSportCacheBusy(null);
                      }
                    }}
                  >
                    <Trash2 size={14} />
                    <span>{sportCacheBusy === 'data' ? 'Svuotamento…' : 'Svuota'}</span>
                  </button>
                </div>
              </div>
            </section>
          ) : null}

          {activeSection === 'appearance' ? (
            <>
              <section className={`ft-card ${styles.section}`}>
                <h2>Tema interfaccia</h2>
                <div className={styles.themeGrid}>
                  {THEME_OPTIONS.map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      className={`${styles.themeCard} ${theme === opt.id ? styles.themeCardActive : ''}`}
                      onClick={() => handleThemeChange(opt.id)}
                    >
                      <strong>{opt.label}</strong>
                      <span>{opt.desc}</span>
                    </button>
                  ))}
                </div>
              </section>

              <section className={`ft-card ${styles.section}`}>
                <h2>Quando esco dal video</h2>
                <p className={styles.hint}>
                  Scegli cosa succede quando cambi sezione (Home, Cerca, Moduli…) mentre stai guardando un contenuto.
                </p>
                <div className={styles.themeGrid}>
                  {EXIT_BEHAVIOR_OPTIONS.map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      className={`${styles.themeCard} ${playerExitBehavior === opt.id ? styles.themeCardActive : ''}`}
                      onClick={() => handleExitBehaviorChange(opt.id)}
                    >
                      <strong>{opt.label}</strong>
                      <span>{opt.desc}</span>
                    </button>
                  ))}
                </div>
              </section>

              <section className={`ft-card ${styles.section}`}>
                <h2>Scorciatoie tastiera rapide</h2>
                <div className={styles.shortcutGrid}>
                  <div className={styles.shortcutRow}><kbd>Ctrl + K</kbd><span>Ricerca rapida ovunque in SCENA</span></div>
                  <div className={styles.shortcutRow}><kbd>Spazio</kbd><span>Pausa / Riprendi riproduzione</span></div>
                  <div className={styles.shortcutRow}><kbd>F</kbd><span>Schermo intero</span></div>
                  <div className={styles.shortcutRow}><kbd>P</kbd><span>Attiva / Disattiva Picture-in-Picture</span></div>
                  <div className={styles.shortcutRow}><kbd>M</kbd><span>Muto / Audio</span></div>
                  <div className={styles.shortcutRow}><kbd>← / →</kbd><span>Indietro / Avanti nel video</span></div>
                </div>
              </section>
            </>
          ) : null}

          {activeSection === 'notifications' ? (
            <>
              <section className={`ft-card ${styles.section}`}>
                <div className={styles.sectionHeadRow}>
                  <div>
                    <h2>Notifiche nuovi episodi</h2>
                    <p className={styles.hint}>
                      Ricevi un avviso su Windows appena escono nuovi episodi di Anime o Serie TV che segui nei Bookmark.
                    </p>
                  </div>
                </div>

                <div className={styles.toggleList}>
                  <label className={styles.toggleRow}>
                    <div>
                      <strong>Abilita notifiche episodi</strong>
                      <span>Mostra le notifiche desktop di Windows quando rileva nuovi episodi non visti.</span>
                    </div>
                    <input
                      type="checkbox"
                      checked={notifyEnabled}
                      onChange={(e) => updateSettings.mutate({ notify_enabled: e.target.checked })}
                    />
                  </label>

                  <label className={styles.toggleRow}>
                    <div>
                      <strong>Controllo istantaneo all&apos;apertura di SCENA</strong>
                      <span>Notifica subito all&apos;avvio dell&apos;app senza attese se ci sono nuovi episodi pronti.</span>
                    </div>
                    <input
                      type="checkbox"
                      checked={notifyOnAppOpen}
                      disabled={!notifyEnabled}
                      onChange={(e) => updateSettings.mutate({ notify_on_app_open: e.target.checked })}
                    />
                  </label>

                  <label className={styles.toggleRow}>
                    <div>
                      <strong>Avvio automatico all&apos;accensione del PC (invisibile)</strong>
                      <span>Avvia SCENA in background all&apos;accensione di Windows senza aprire la finestra, per controllare subito nuovi episodi.</span>
                    </div>
                    <input
                      type="checkbox"
                      checked={startupNotify}
                      disabled={!startupNotifySupported || !notifyEnabled}
                      onChange={async (e) => {
                        const next = e.target.checked;
                        setStartupNotify(next);
                        setStartupNotifyMsg('');
                        const res = await window.scena?.setStartupNotify?.(next);
                        if (res?.ok) {
                          setStartupNotifyMsg(
                            next
                              ? 'Avvio automatico in background attivato.'
                              : 'Avvio automatico in background disattivato.'
                          );
                        } else {
                          setStartupNotify(!next);
                          setStartupNotifyMsg(res?.message || 'Impossibile aggiornare l’avvio automatico.');
                        }
                      }}
                    />
                  </label>

                  <label className={styles.toggleRow}>
                    <div>
                      <strong>Resta in background e controlla periodicamente</strong>
                      <span>
                        Dopo l&apos;avvio del PC rimane attivo in background senza aprire l&apos;app e controlla ogni {checkIntervalMin} min: appena esce un episodio invia subito la notifica.
                      </span>
                    </div>
                    <input
                      type="checkbox"
                      checked={notifyKeepBackground}
                      disabled={!notifyEnabled}
                      onChange={(e) => updateSettings.mutate({ notify_keep_background: e.target.checked })}
                    />
                  </label>

                  <label className={styles.toggleRow}>
                    <div>
                      <strong>Suono notifica Windows</strong>
                      <span>Disattivalo per ricevere notifiche silenziose.</span>
                    </div>
                    <input
                      type="checkbox"
                      checked={notifySound}
                      disabled={!notifyEnabled}
                      onChange={(e) => updateSettings.mutate({ notify_sound: e.target.checked })}
                    />
                  </label>

                  <label className={styles.toggleRow}>
                    <div>
                      <strong>Mostra conteggio dettagliato episodi</strong>
                      <span>Include il progresso (es. <code>8/9 visti · +1 nuovo</code>) invece del solo <code>+1 nuovo</code>.</span>
                    </div>
                    <input
                      type="checkbox"
                      checked={notifyShowCounts}
                      disabled={!notifyEnabled}
                      onChange={(e) => updateSettings.mutate({ notify_show_counts: e.target.checked })}
                    />
                  </label>
                </div>

                <div className={styles.selectGrid}>
                  <label className={styles.fieldBox}>
                    <span>Stile quando escono più serie insieme</span>
                    <select
                      className={styles.selectInput}
                      value={notifyGroupMode}
                      disabled={!notifyEnabled}
                      onChange={(e) =>
                        updateSettings.mutate({
                          notify_group_mode: e.target.value as 'grouped' | 'individual',
                        })
                      }
                    >
                      <option value="grouped">Raggruppate in una sola notifica (consigliato)</option>
                      <option value="individual">Una notifica separata per ogni serie</option>
                    </select>
                  </label>

                  <label className={styles.fieldBox}>
                    <span>Serie massime mostrate nella notifica</span>
                    <select
                      className={styles.selectInput}
                      value={notifyMaxSeries}
                      disabled={!notifyEnabled}
                      onChange={(e) => updateSettings.mutate({ notify_max_series: Number(e.target.value) })}
                    >
                      {[1, 2, 3, 4].map((n) => (
                        <option key={n} value={n}>
                          Fino a {n} serie
                        </option>
                      ))}
                    </select>
                  </label>

                  <label className={styles.fieldBox}>
                    <span>Tipi di contenuti notificati</span>
                    <select
                      className={styles.selectInput}
                      value={notifyTypes}
                      disabled={!notifyEnabled}
                      onChange={(e) =>
                        updateSettings.mutate({
                          notify_types: e.target.value as 'all' | 'anime' | 'tv',
                        })
                      }
                    >
                      <option value="all">Anime e Serie TV</option>
                      <option value="anime">Solo Anime</option>
                      <option value="tv">Solo Serie TV</option>
                    </select>
                  </label>

                  <label className={styles.fieldBox}>
                    <span>Intervallo controllo automatico</span>
                    <select
                      className={styles.selectInput}
                      value={checkIntervalMin}
                      disabled={!notifyEnabled}
                      onChange={(e) =>
                        updateSettings.mutate({ bookmarks_check_interval_min: Number(e.target.value) })
                      }
                    >
                      <option value={5}>Ogni 5 minuti</option>
                      <option value={10}>Ogni 10 minuti</option>
                      <option value={15}>Ogni 15 minuti (predefinito)</option>
                      <option value={30}>Ogni 30 minuti</option>
                      <option value={60}>Ogni ora</option>
                    </select>
                  </label>
                </div>
              </section>

              <section className={`ft-card ${styles.section}`}>
                <div className={styles.sectionHeadRow}>
                  <div>
                    <h2>Serie e Anime scelti per le notifiche ({notifySelectedIds.length}/4)</h2>
                    <p className={styles.hint}>
                      Seleziona fino a <strong>4 anime o serie TV</strong> dai tuoi Bookmark: le serie <strong>in pari</strong> non vengono mostrate, mentre quelle con almeno 1 episodio da vedere compaiono in una sola notifica (e i nuovi episodi vengono notificati una sola volta).
                    </p>
                  </div>
                  {notifySelectedIds.length > 0 ? (
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      onClick={() => updateSettings.mutate({ notify_selected_ids: [] })}
                    >
                      Svuota selezione
                    </button>
                  ) : null}
                </div>

                {allEpisodicBookmarks.length === 0 ? (
                  <p className={styles.hint} style={{ marginTop: 10 }}>
                    Nessun anime o serie TV salvato nei Bookmark al momento.
                  </p>
                ) : (
                  <div className={styles.seriesPickerGrid}>
                    {allEpisodicBookmarks.map((it) => {
                      const checked = notifySelectedIds.includes(it.id);
                      const disabled = !checked && notifySelectedIds.length >= 4;
                      const w = Math.max(0, Number(it.watched_episodes || 0));
                      const k = Math.max(0, Number(it.known_episodes || 0));
                      const unseen =
                        typeof it.unseen_episodes === 'number'
                          ? Math.max(0, it.unseen_episodes)
                          : Math.max(0, k - w);
                      const isTv = String(it.source || '').toLowerCase() === 'movies_tv';
                      return (
                        <label
                          key={it.id}
                          className={`${styles.seriesPickItem} ${checked ? styles.seriesPickItemActive : ''} ${disabled ? styles.seriesPickItemDisabled : ''}`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={disabled}
                            onChange={() => handleToggleNotifySeries(it.id)}
                          />
                          <div className={styles.seriesPickInfo}>
                            <strong title={it.title}>{it.title}</strong>
                            <span>
                              {isTv ? `Serie TV · S${Math.max(1, Number(it.tracked_season || 1))}` : 'Anime'}
                              {' · '}
                              {k > 0
                                ? unseen > 0
                                  ? `${unseen} da vedere (${w}/${k})`
                                  : `In pari (${w}/${k})`
                                : '0 ep. rilevati'}
                            </span>
                          </div>
                        </label>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className={`ft-card ${styles.section}`}>
                <div className={styles.sectionHeadRow}>
                  <div>
                    <h2>
                      <Sparkles size={16} style={{ verticalAlign: 'middle', marginRight: 6 }} />
                      Anteprima notifica Windows
                    </h2>
                    <p className={styles.hint}>
                      Ecco esattamente cosa comparirà in basso a destra quando esce un episodio o quando ne escono più di uno insieme all&apos;apertura dell&apos;app.
                    </p>
                  </div>
                  <div className={styles.previewTabs}>
                    <button
                      type="button"
                      className={`${styles.previewTabBtn} ${previewMode === 'single' ? styles.previewTabBtnActive : ''}`}
                      onClick={() => setPreviewMode('single')}
                    >
                      1 serie
                    </button>
                    <button
                      type="button"
                      className={`${styles.previewTabBtn} ${previewMode === 'multi' ? styles.previewTabBtnActive : ''}`}
                      onClick={() => setPreviewMode('multi')}
                    >
                      Più serie insieme
                    </button>
                  </div>
                </div>

                <div className={styles.toastPreviewWrap}>
                  {previewMode === 'single' ? (
                    <div className={styles.winToast}>
                      <img src="./logo.png" alt="SCENA" className={styles.winToastIcon} />
                      <div className={styles.winToastBody}>
                        <div className={styles.winToastApp}>SCENA · adesso</div>
                        <div className={styles.winToastTitle}>SCENA · {previewSingleTitle}</div>
                        <div className={styles.winToastText}>{previewSingleBody}</div>
                      </div>
                    </div>
                  ) : notifyGroupMode === 'grouped' ? (
                    <div className={styles.winToast}>
                      <img src="./logo.png" alt="SCENA" className={styles.winToastIcon} />
                      <div className={styles.winToastBody}>
                        <div className={styles.winToastApp}>SCENA · adesso</div>
                        <div className={styles.winToastTitle}>
                          SCENA · Nuovi episodi disponibili ({filteredPreviewSamples.length} serie)
                        </div>
                        <div className={styles.winToastText}>
                          {previewMultiLines.map((ln, idx) => (
                            <div key={idx}>{ln}</div>
                          ))}
                        </div>
                      </div>
                    </div>
                  ) : (
                    <div className={styles.winToastStack}>
                      {filteredPreviewSamples.slice(0, Math.min(3, notifyMaxSeries)).map((it) => (
                        <div key={it.title} className={styles.winToast}>
                          <img src="./logo.png" alt="SCENA" className={styles.winToastIcon} />
                          <div className={styles.winToastBody}>
                            <div className={styles.winToastApp}>SCENA · adesso</div>
                            <div className={styles.winToastTitle}>SCENA · {it.title}</div>
                            <div className={styles.winToastText}>
                              {notifyShowCounts
                                ? it.tv
                                  ? `Stagione ${it.s} · ${it.k} episodi (${it.w}/${it.k} visti · +${it.u} ${it.u === 1 ? 'nuovo' : 'nuovi'})`
                                  : `${it.k} episodi disponibili (${it.w}/${it.k} visti · +${it.u} ${it.u === 1 ? 'nuovo' : 'nuovi'})`
                                : it.tv
                                  ? `Stagione ${it.s} · +${it.u} ${it.u === 1 ? 'nuovo episodio' : 'nuovi episodi'}`
                                  : `+${it.u} ${it.u === 1 ? 'nuovo episodio' : 'nuovi episodi'} disponibili`}
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className={styles.actionsRow}>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={!notifyEnabled}
                    onClick={() => void handleTestNotification('single')}
                  >
                    Prova notifica (1 serie)
                  </button>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={!notifyEnabled}
                    onClick={() => void handleTestNotification('multi')}
                  >
                    Prova notifica (più serie)
                  </button>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    disabled={!notifyEnabled}
                    onClick={() => void handleTestNotification('auto')}
                  >
                    Controlla ora i miei Bookmark
                  </button>
                </div>
                {startupNotifyMsg ? <p className={styles.notice}>{startupNotifyMsg}</p> : null}
              </section>
            </>
          ) : null}

          {activeSection === 'history_downloads' ? (
            <>
              <section className={`ft-card ${styles.section}`}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                  <div>
                    <h2>Cronologia e cache visualizzazioni</h2>
                    <p className={styles.hint}>
                      Scegli per quali moduli salvare i contenuti in &ldquo;Continua a guardare&rdquo; o svuota la cronologia locale.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={() => handleClearHistory()}
                  >
                    Svuota tutta la cronologia
                  </button>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 12 }}>
                  {HISTORY_SOURCES.map((src) => {
                    const enabled = historyEnabledMap[src.id] !== false;
                    return (
                      <div
                        key={src.id}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 12,
                          padding: '8px 12px',
                          borderRadius: 10,
                          background: 'var(--bg-color)',
                          border: '1px solid var(--border-subtle-color)',
                        }}
                      >
                        <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', flex: 1 }}>
                          <input
                            type="checkbox"
                            checked={enabled}
                            onChange={(e) => handleToggleHistorySource(src.id, e.target.checked)}
                          />
                          <span style={{ fontWeight: 600 }}>{src.label}</span>
                          {src.id === 'youtube' ? (
                            <span style={{ fontSize: 12, opacity: 0.7 }}>
                              ({ytHistoryCount} video · {(ytHistoryBytes / 1024).toFixed(1)} KB)
                            </span>
                          ) : null}
                        </label>
                        <button
                          type="button"
                          className="sc-btn-secondary"
                          style={{ padding: '4px 10px', fontSize: 12 }}
                          onClick={() => handleClearHistory(src.id)}
                        >
                          Svuota
                        </button>
                      </div>
                    );
                  })}
                </div>
                {historyNotice ? <p className={styles.notice}>{historyNotice}</p> : null}
              </section>

              <section className={`ft-card ${styles.section}`}>
                <h2>Cartella download video / audio</h2>
                <p className={styles.hint}>
                  Quando scarichi un video o un MP3 da YouTube, se imposti una cartella predefinita il file viene salvato
                  subito lì senza chiederti ogni volta dove salvarlo.
                </p>
                <div className={styles.domainRow}>
                  <input
                    className={styles.input}
                    value={defaultDownloadDir}
                    readOnly
                    placeholder="Chiedi ogni volta dove salvare"
                  />
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    disabled={updateSettings.isPending}
                    onClick={async () => {
                      setDownloadDirNotice('');
                      const picked = await window.scena?.pickDownloadDir?.();
                      if (picked?.ok && picked.dirPath) {
                        setDefaultDownloadDir(picked.dirPath);
                        updateSettings.mutate(
                          { download_dir: picked.dirPath },
                          {
                            onSuccess: () => {
                              setDownloadDirNotice(`Cartella predefinita salvata: ${picked.dirPath}`);
                            },
                          }
                        );
                      }
                    }}
                  >
                    Scegli cartella…
                  </button>
                  {defaultDownloadDir ? (
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      onClick={() => {
                        void window.scena?.showItemInFolder?.(defaultDownloadDir);
                      }}
                    >
                      Apri
                    </button>
                  ) : null}
                  {defaultDownloadDir ? (
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      disabled={updateSettings.isPending}
                      onClick={() => {
                        setDefaultDownloadDir('');
                        updateSettings.mutate(
                          { download_dir: '' },
                          {
                            onSuccess: () => {
                              setDownloadDirNotice('Ripristinato: SCENA chiederà dove salvare ogni download.');
                            },
                          }
                        );
                      }}
                    >
                      Chiedi sempre
                    </button>
                  ) : null}
                </div>
                {downloadDirNotice ? <p className={styles.notice}>{downloadDirNotice}</p> : null}
              </section>
            </>
          ) : null}

          {activeSection === 'watchparty_store' ? (
            <>
              <section className={`ft-card ${styles.section}`}>
                <h2>Nickname WatchParty</h2>
                <p className={styles.hint}>
                  Il nome usato in automatico quando crei o entri in una stanza WatchParty. Modificandolo qui o dal menu WatchParty resta sempre sincronizzato.
                </p>
                <form className={styles.domainRow} onSubmit={handleSaveWpNickname}>
                  <input
                    className={styles.input}
                    value={wpNickname}
                    maxLength={32}
                    onChange={(e) => setWpNickname(e.target.value)}
                    placeholder="Es. PeppeZ"
                  />
                  <button type="submit" className="sc-btn-primary" disabled={updateSettings.isPending}>
                    Salva nickname
                  </button>
                </form>
                {wpNickNotice ? <p className={styles.notice}>{wpNickNotice}</p> : null}
              </section>

              <section className={`ft-card ${styles.section}`}>
                <h2>Broker WatchParty personale (TLS)</h2>
                <p className={styles.hint}>
                  Opzionale (es. HiveMQ Cloud gratuito). Se configurato viene usato per primo al posto dei broker pubblici.
                </p>
                <form className={styles.brokerForm} onSubmit={handleSaveBroker}>
                  <div className={styles.brokerGrid}>
                    <input
                      className={styles.input}
                      value={brokerHost}
                      onChange={(e) => setBrokerHost(e.target.value)}
                      placeholder="Host (es. xxx.s1.eu.hivemq.cloud)"
                    />
                    <input
                      className={styles.input}
                      value={brokerPort}
                      onChange={(e) => setBrokerPort(e.target.value)}
                      placeholder="Porta TLS (8883)"
                    />
                    <input
                      className={styles.input}
                      value={brokerUser}
                      onChange={(e) => setBrokerUser(e.target.value)}
                      placeholder="Username"
                    />
                    <input
                      className={styles.input}
                      type="password"
                      value={brokerPass}
                      onChange={(e) => setBrokerPass(e.target.value)}
                      placeholder={
                        settingsData?.settings?.watch_party_custom_broker?.has_password
                          ? 'Password salvata (lascia vuoto per mantenerla)'
                          : 'Password'
                      }
                    />
                  </div>
                  <div className={styles.brokerActions}>
                    <button type="submit" className="sc-btn-secondary" disabled={updateSettings.isPending}>
                      Salva broker personale
                    </button>
                    {settingsData?.settings?.watch_party_custom_broker ? (
                      <button
                        type="button"
                        className="sc-btn-secondary"
                        disabled={updateSettings.isPending}
                        onClick={() => {
                          updateSettings.mutate(
                            { watch_party_custom_broker: { host: '', port: 8883, username: '', clear_password: true } },
                            {
                              onSuccess: () => {
                                setBrokerHost('');
                                setBrokerUser('');
                                setBrokerPass('');
                                setBrokerNotice('Broker personale rimosso.');
                              },
                            }
                          );
                        }}
                      >
                        Rimuovi
                      </button>
                    ) : null}
                  </div>
                  {brokerNotice ? <p className={styles.notice}>{brokerNotice}</p> : null}
                </form>
              </section>

              <section className={`ft-card ${styles.section}`}>
                <h2>Link invito WatchParty &amp; Catalogo Store</h2>
                <p className={styles.hint}>
                  Imposta l&apos;URL della tua pagina invito WatchParty (es. GitHub Pages) e il link al catalogo JSON dei moduli Store.
                </p>
                <form className={styles.brokerForm} onSubmit={handleSaveLinks}>
                  <input
                    className={styles.input}
                    value={wpLinkBase}
                    onChange={(e) => setWpLinkBase(e.target.value)}
                    placeholder="Pagina invito WatchParty (es. https://utente.github.io/SCENA/watchparty/)"
                  />
                  <input
                    className={styles.input}
                    value={catalogUrl}
                    onChange={(e) => setCatalogUrl(e.target.value)}
                    placeholder="URL catalogo Store (lascia vuoto per il catalogo ufficiale SCENA)"
                  />
                  <div className={styles.brokerActions}>
                    <button type="submit" className="sc-btn-secondary" disabled={updateSettings.isPending}>
                      Salva URL
                    </button>
                  </div>
                  {linksNotice ? <p className={styles.notice}>{linksNotice}</p> : null}
                </form>
              </section>
            </>
          ) : null}

          {activeSection === 'sources' ? (
            <>
              <section className={`ft-card ${styles.section}`}>
                <h2>Dominio StreamingCommunity</h2>
                <p className={styles.hint}>
                  Dominio attivo: <strong>{currentDomain || 'Rilevamento automatico'}</strong>
                </p>
                <form className={styles.domainRow} onSubmit={handleDomainSubmit}>
                  <input
                    className={styles.input}
                    value={domainInput}
                    onChange={(e) => setDomainInput(e.target.value)}
                    placeholder="es. streamingunity.so"
                  />
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={refreshDomainFromTelegram.isPending}
                    onClick={() =>
                      refreshDomainFromTelegram.mutate(undefined, {
                        onSuccess: (res) => {
                          if (res.domain) setDomainInput(res.domain);
                          queryClient.invalidateQueries({ queryKey: ['movies-tv'] });
                        },
                      })
                    }
                  >
                    <RefreshCw size={15} />
                    <span>Aggiorna automatico</span>
                  </button>
                  <button type="submit" className="sc-btn-secondary" disabled={updateSettings.isPending}>
                    Salva dominio
                  </button>
                </form>
              </section>

              <section className={`ft-card ${styles.section}`}>
                <h2>Stato connessione sorgenti</h2>
                <div className={styles.healthGrid}>
                  <div className={styles.healthItem}>
                    <span>Film &amp; Serie TV</span>
                    <strong>{sources.movies_tv?.ok === false ? (sources.movies_tv.error || 'Errore') : (currentDomain || 'Online')}</strong>
                  </div>
                  <div className={styles.healthItem}>
                    <span>Anime</span>
                    <strong>{sources.anime?.ok === false ? (sources.anime.error || 'Errore') : 'Online'}</strong>
                  </div>
                  <div className={styles.healthItem}>
                    <span>YouTube</span>
                    <strong>{sources.youtube?.ok === false ? (sources.youtube.error || 'Errore') : 'Online'}</strong>
                  </div>
                  <div className={styles.healthItem}>
                    <span>Twitch</span>
                    <strong>{sources.twitch?.ok === false ? (sources.twitch.error || 'Errore') : 'Online'}</strong>
                  </div>
                  <div className={styles.healthItem}>
                    <span>Sport</span>
                    <strong>{sources.sport?.ok === false ? (sources.sport.error || 'Errore') : 'Online'}</strong>
                  </div>
                </div>
              </section>
            </>
          ) : null}

          {activeSection === 'system' ? (
            <section className={`ft-card ${styles.section}`}>
              <h2>Aggiornamenti Core SCENA</h2>
              <p className={styles.hint}>
                Versione Core installata: <strong>v{coreUpdate?.currentVersion || '2.0.0'}</strong>
                {coreUpdate?.availableVersion ? (
                  <>
                    {' · '}Nuova versione disponibile: <strong>v{coreUpdate.availableVersion}</strong>
                  </>
                ) : null}
              </p>
              <p className={styles.hint}>
                {coreUpdateFeedback ||
                  coreUpdate?.message ||
                  'Il Core SCENA si aggiorna in modo automatico tramite GitHub Releases.'}
              </p>
              <div className={styles.brokerActions}>
                <button
                  type="button"
                  className="sc-btn-secondary"
                  disabled={coreUpdateBusy || coreUpdate?.status === 'checking' || coreUpdate?.status === 'downloading'}
                  onClick={handleCheckCoreUpdate}
                >
                  <RefreshCw size={15} />
                  <span>
                    {coreUpdate?.status === 'checking' ? 'Controllo…' : 'Controlla aggiornamenti'}
                  </span>
                </button>
                {coreUpdate?.status === 'available' ? (
                  <button
                    type="button"
                    className="sc-btn-primary"
                    disabled={coreUpdateBusy}
                    onClick={handleDownloadCoreUpdate}
                  >
                    Scarica v{coreUpdate.availableVersion}
                  </button>
                ) : null}
                {coreUpdate?.status === 'downloaded' ? (
                  <button type="button" className="sc-btn-primary" onClick={handleInstallCoreUpdate}>
                    Riavvia e aggiorna
                  </button>
                ) : null}
              </div>
            </section>
          ) : null}
        </div>
      </div>
    </div>
  );
}
