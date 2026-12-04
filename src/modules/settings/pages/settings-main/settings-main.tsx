import { type FormEvent, useEffect, useState } from 'react';
import { Bell, Download, FolderOpen, RefreshCw, RotateCcw, Save, Trash2 } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { useWatchPartyState } from '@/modules/watch-party';
import { useWatchHistory, useWatchHistoryMutations, watchHistoryKeys } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { ICoreUpdateStatus, PlayerExitBehavior, ScenaTheme } from '@/shared/types/scena.types';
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
  { value: 'light', label: 'Chiaro', desc: 'Soft Paper Gray (FreeTube Light)' },
  { value: 'dark', label: 'Scuro', desc: 'Charcoal Matte (FreeTube Dark)' },
  { value: 'black', label: 'Nero', desc: 'True OLED Black' },
];

const EXIT_BEHAVIORS: Array<{ value: PlayerExitBehavior; label: string; desc: string }> = [
  { value: 'mini_player', label: 'Mini-player', desc: 'Riduce il video in basso a destra (trascinabile)' },
  { value: 'system_pip', label: 'PiP di sistema', desc: 'Apre il Picture-in-Picture del sistema operativo' },
  { value: 'stop', label: 'Ferma', desc: 'Interrompe e chiude subito la riproduzione' },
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
  const playerExitBehavior = useAppShellStore((s) => s.playerExitBehavior);
  const setPlayerExitBehavior = useAppShellStore((s) => s.setPlayerExitBehavior);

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
  const [defaultDownloadDir, setDefaultDownloadDir] = useState('');
  const [downloadDirNotice, setDownloadDirNotice] = useState('');
  const isInActiveWatchParty = Boolean(wpState && wpState.room_code && wpState.status !== 'disconnected');

  useEffect(() => {
    window.scena?.getStartupNotify?.()
      .then((res) => {
        if (res && res.ok) {
          setStartupNotify(Boolean(res.openAtLogin));
          setStartupNotifySupported(Boolean(res.supported));
        }
      })
      .catch(() => { });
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
      .catch(() => { });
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
    window.scena?.getCoreUpdateStatus?.().then((st) => setCoreUpdate(st)).catch(() => { });
    window.scena?.getDefaultDownloadDir?.().then((r) => {
      if (r?.dirPath) setDefaultDownloadDir(r.dirPath);
    }).catch(() => { });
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

  const handleDownloadCoreUpdate = async () => {
    setCoreUpdateFeedback('');
    const res = await window.scena?.downloadCoreUpdate?.();
    if (res?.state) setCoreUpdate(res.state);
    if (res && !res.ok && res.message) setCoreUpdateFeedback(res.message);
  };

  const handleInstallCoreUpdate = async () => {
    setCoreUpdateFeedback('');
    const res = await window.scena?.installCoreUpdate?.();
    if (res && !res.ok && res.message) setCoreUpdateFeedback(res.message);
  };

  useEffect(() => {
    if (data?.settings) {
      setOverrideDraft(data.settings.streaming_community_override || '');
      setWpLinkBase(data.settings.watch_party_link_base_url || '');
      setCatalogUrl(data.settings.store_catalog_url || '');
      if (data.settings.player_exit_behavior) {
        setPlayerExitBehavior(data.settings.player_exit_behavior);
      }
      const cb = data.settings.watch_party_custom_broker;
      if (cb) {
        setBrokerHost(cb.host || '');
        setBrokerPort(String(cb.port || 8883));
        setBrokerUser(cb.username || '');
      }
    }
  }, [data?.settings, setOverrideDraft, setPlayerExitBehavior]);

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
      setLinksNotice("L'URL del catalogo Store deve iniziare con https://.");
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

  const handleSelectExitBehavior = (nextBehavior: PlayerExitBehavior) => {
    setPlayerExitBehavior(nextBehavior);
    updateSettings.mutate({ player_exit_behavior: nextBehavior });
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
          Scegli una delle tre palette ufficiali SCENA (Chiaro, Scuro o Nero OLED). Il cambio è istantaneo.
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
        <h2>Quando esco dal video</h2>
        <p className={styles.helper}>
          Scegli come comportarsi su tutti i moduli (Twitch, YouTube, Sport, Anime, Film &amp; Serie TV) quando cambi pagina senza premere «Chiudi».
        </p>
        <div className={styles.themeOptions} role="radiogroup" aria-label="Comportamento uscita dal video">
          {EXIT_BEHAVIORS.map((item) => (
            <button
              key={item.value}
              type="button"
              role="radio"
              aria-checked={playerExitBehavior === item.value}
              className={`${styles.themeCard} ${playerExitBehavior === item.value ? styles.themeCardActive : ''}`}
              onClick={() => handleSelectExitBehavior(item.value)}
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
        <h2>Cartella download video / audio</h2>
        <p className={styles.helper}>
          Scegli dove salvare i video MP4 e gli audio MP3 scaricati da YouTube. Se non imposti una cartella personalizzata, SCENA usa la cartella Download di sistema.
        </p>
        <div className={styles.row} style={{ flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
          <input
            type="text"
            className={styles.input}
            readOnly
            value={data?.settings.download_dir || defaultDownloadDir || 'Cartella Download di sistema'}
            aria-label="Cartella di destinazione download"
            style={{ flex: 1, minWidth: 240 }}
          />
          <button
            type="button"
            className="sc-btn-primary"
            disabled={updateSettings.isPending}
            onClick={async () => {
              setDownloadDirNotice('');
              const picked = await window.scena?.pickDownloadDir?.();
              if (picked?.ok && picked.dirPath) {
                updateSettings.mutate(
                  { download_dir: picked.dirPath },
                  {
                    onSuccess: () => setDownloadDirNotice(`Cartella download aggiornata: ${picked.dirPath}`),
                    onError: () => setDownloadDirNotice('Impossibile salvare la cartella selezionata.'),
                  }
                );
              }
            }}
          >
            <FolderOpen size={15} />
            Scegli cartella…
          </button>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => {
              const targetDir = data?.settings.download_dir || defaultDownloadDir;
              if (targetDir) void window.scena?.openPath?.(targetDir);
            }}
          >
            <FolderOpen size={15} />
            Apri cartella
          </button>
          {data?.settings.download_dir ? (
            <button
              type="button"
              className="sc-btn-secondary"
              disabled={updateSettings.isPending}
              onClick={() => {
                setDownloadDirNotice('');
                updateSettings.mutate(
                  { download_dir: '' },
                  { onSuccess: () => setDownloadDirNotice('Ripristinata la cartella Download predefinita di sistema.') }
                );
              }}
            >
              <RotateCcw size={14} />
              Ripristina predefinita
            </button>
          ) : null}
        </div>
        {downloadDirNotice ? <p className={styles.notice}>{downloadDirNotice}</p> : null}
      </section>

      <section className={`ft-card ${styles.section}`}>
        <h2>Notifiche nuovi episodi all&apos;avvio del PC</h2>
        <p className={styles.helper}>
          Avvia SCENA in background all&apos;accensione di Windows per controllare i nuovi episodi di serie TV e anime <strong>in corso</strong> nei tuoi Bookmark (nessuna notifica per serie già concluse che stai recuperando pian piano).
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
            Versione Core: v{coreUpdate?.currentVersion || '1.0.1'}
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
          {coreUpdate?.status === 'available' ? (
            <button type="button" className="sc-btn-primary" onClick={handleDownloadCoreUpdate}>
              <Download size={15} />
              Scarica {coreUpdate.availableVersion ? `v${coreUpdate.availableVersion}` : 'aggiornamento'}
            </button>
          ) : null}
          {coreUpdate?.status === 'downloaded' ? (
            <button
              type="button"
              className="sc-btn-primary"
              disabled={isInActiveWatchParty}
              title={isInActiveWatchParty ? 'Esci dalla stanza Watch Party per riavviare' : undefined}
              onClick={handleInstallCoreUpdate}
            >
              <Download size={15} />
              Installa e riavvia {coreUpdate.availableVersion ? `(v${coreUpdate.availableVersion})` : ''}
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