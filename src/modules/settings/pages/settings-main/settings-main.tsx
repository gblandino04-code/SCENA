import { type FormEvent, useEffect, useState } from 'react';
import { Download, RefreshCw, Save } from 'lucide-react';
import { useWatchPartyState } from '@/modules/watch-party';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type { ICoreUpdateStatus, ScenaTheme } from '@/shared/types/scena.types';
import { useSettings, useSettingsMutations } from '../../hooks/useSettings';
import { useSettingsUiStore } from '../../stores/settings.store';
import styles from './settings-main.module.css';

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

  const { data } = useSettings();
  const { data: wpState } = useWatchPartyState();
  const { updateSettings, refreshDomainFromTelegram } = useSettingsMutations();
  const [brokerHost, setBrokerHost] = useState('');
  const [brokerPort, setBrokerPort] = useState('8883');
  const [brokerUser, setBrokerUser] = useState('');
  const [brokerPass, setBrokerPass] = useState('');
  const [brokerNotice, setBrokerNotice] = useState('');
  const [wpLinkBase, setWpLinkBase] = useState('');
  const [catalogUrl, setCatalogUrl] = useState('');
  const [linksNotice, setLinksNotice] = useState('');
  const [coreUpdate, setCoreUpdate] = useState<ICoreUpdateStatus | null>(null);
  const [coreUpdateBusy, setCoreUpdateBusy] = useState(false);
  const [coreUpdateFeedback, setCoreUpdateFeedback] = useState('');
  const isInActiveWatchParty = Boolean(wpState && wpState.room_code && wpState.status !== 'disconnected');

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
