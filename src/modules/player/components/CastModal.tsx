import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import { Cast, Check, Copy, Plus, RefreshCw, Square, Trash2, Tv, Wifi, X } from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  CastProviderId,
  ICastDevice,
  ICastMediaPayload,
  ICastPreparedUrls,
  ICastProviderInfo,
  ICastSession,
  ICastState,
} from '@/shared/types/scena.types';
import { getSourceLabel } from '@/shared/utils/format';
import styles from './CastModal.module.css';
import extra from './CastModalExtra.module.css';

const DEFAULT_PORT: Record<CastProviderId, string> = { chromecast: '8009', firestick: '5555', dlna: '80' };

function formatTime(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  const ss = String(s % 60).padStart(2, '0');
  return s >= 3600 ? `${Math.floor(s / 3600)}:${mm}:${ss}` : `${mm}:${ss}`;
}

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

  const [providers, setProviders] = useState<ICastProviderInfo[]>([]);
  const [providerId, setProviderId] = useState<CastProviderId | ''>('');
  const [providersLoaded, setProvidersLoaded] = useState(false);
  const [castState, setCastState] = useState<ICastState | null>(null);
  const [seekDraft, setSeekDraft] = useState<number | null>(null);
  const [volumeDraft, setVolumeDraft] = useState<number | null>(null);
  const [muted, setMuted] = useState(false);
  const scanIdRef = useRef(0);
  const sessionRef = useRef(activeSession);
  sessionRef.current = activeSession;

  const scanDevices = useCallback(async () => {
    if (!providerId) return;
    const scanId = ++scanIdRef.current;
    setScanning(true);
    setErrorMsg('');
    try {
      const res = await scenaClient.discoverCastDevices(providerId);
      if (scanId !== scanIdRef.current) return;
      setDevices(res.devices || []);
      setLanIp(res.lan_ip || '');
      if (res.active_session !== undefined) {
        onSessionChange(res.active_session);
      }
    } catch (err) {
      if (scanId === scanIdRef.current) {
        setErrorMsg(err instanceof Error ? err.message : 'Errore scansione dispositivi sulla rete.');
      }
    } finally {
      if (scanId === scanIdRef.current) setScanning(false);
    }
  }, [providerId, onSessionChange]);

  useEffect(() => {
    scenaClient
      .getCastProviders()
      .then((res) => {
        setProviders(res.providers.filter((p) => res.quick.includes(p.id)));
        setProviderId(res.selected);
      })
      .catch((err) => setErrorMsg(err instanceof Error ? err.message : 'Impossibile leggere i dispositivi abilitati.'))
      .finally(() => setProvidersLoaded(true));
  }, []);

  useEffect(() => {
    if (!providerId) return;
    setDevices([]);
    setManualPort(DEFAULT_PORT[providerId]);
    void scanDevices();
  }, [providerId, scanDevices]);

  // Il link LAN usa il relay Chromecast/Firestick: non serve per la TV DLNA
  const needsLanLinks = providerId === 'chromecast' || providerId === 'firestick';
  useEffect(() => {
    if (!needsLanLinks) return;
    scenaClient
      .prepareCastStream(media)
      .then((res) => {
        setPrepared(res);
        if (res.lan_ip) setLanIp(res.lan_ip);
      })
      .catch((err) => {
        setErrorMsg(err instanceof Error ? err.message : 'Impossibile preparare il link LAN.');
      });
  }, [media, needsLanLinks]);

  // Stato reale della TV (solo provider che lo supportano)
  const hasState = Boolean(activeSession?.active && activeSession.capabilities?.supportsState);
  useEffect(() => {
    if (!hasState) {
      setCastState(null);
      return undefined;
    }
    let cancelled = false;
    const poll = () => {
      scenaClient
        .getCastStatus()
        .then((res) => {
          if (cancelled) return;
          setCastState(res.provider_state || null);
          if (!res.session && sessionRef.current) {
            onSessionChange(null);
            setNotice(res.provider_state?.message || 'La TV ha interrotto la riproduzione.');
          }
        })
        .catch(() => {});
    };
    poll();
    const timer = window.setInterval(poll, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [hasState, onSessionChange]);

  const sendControl = async (
    action: 'play' | 'pause' | 'seek' | 'volume' | 'mute' | 'unmute',
    opts: { position_sec?: number; value?: number } = {}
  ) => {
    setErrorMsg('');
    try {
      const res = await scenaClient.castControl(action, opts);
      if (res.message) setNotice(res.message);
      if (action === 'mute' || action === 'unmute') setMuted(action === 'mute');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'La TV ha rifiutato il comando.');
    }
  };

  const handleCastToDevice = async (dev: ICastDevice) => {
    setCastingDeviceId(dev.id);
    setErrorMsg('');
    setNotice('');
    try {
      const res = await scenaClient.startCast(dev, media);
      onSessionChange(res.session);
      setNotice(
        res.session.capabilities?.supportsState
          ? `Comando inviato a ${res.session.device_name}: attendo la conferma dalla TV…`
          : `Trasmissione avviata su ${res.session.device_name} (${res.session.player_label}).`
      );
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
      const added =
        providerId === 'dlna'
          ? await scenaClient.addDlnaDevice(ip, manualName.trim())
          : await scenaClient.addManualCastDevice(manualName.trim(), ip, Number(manualPort) || 5555);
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
      if (providerId === 'dlna') await scenaClient.removeDlnaDevice(ip);
      else await scenaClient.removeManualCastDevice(ip);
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
                {castState?.status === 'loading'
                  ? 'Avvio in corso su'
                  : castState?.status === 'paused'
                    ? 'In pausa su'
                    : castState?.status === 'error'
                      ? 'Errore su'
                      : 'In trasmissione su'}{' '}
                {activeSession.device_name} ({activeSession.player_label})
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

        {activeSession?.active && castState ? (
          <div className={extra.controls}>
            {castState.message ? (
              <p className={castState.status === 'error' ? styles.errorBox : styles.notice}>{castState.message}</p>
            ) : null}
            {castState.status === 'playing' || castState.status === 'paused' ? (
              <>
                <div className={extra.row}>
                  {activeSession.capabilities?.supportsPause ? (
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      onClick={() => void sendControl(castState.status === 'paused' ? 'play' : 'pause')}
                    >
                      {castState.status === 'paused' ? 'Riprendi' : 'Pausa'}
                    </button>
                  ) : null}
                  {activeSession.capabilities?.supportsSeek && !media.is_live && (castState.duration_sec || 0) > 0 ? (
                    <>
                      <span>{formatTime(seekDraft ?? castState.position_sec ?? 0)}</span>
                      <input
                        type="range"
                        className={extra.range}
                        aria-label="Posizione"
                        min={0}
                        max={castState.duration_sec || 0}
                        value={seekDraft ?? castState.position_sec ?? 0}
                        onChange={(e) => setSeekDraft(Number(e.target.value))}
                        onPointerUp={(e) => {
                          void sendControl('seek', { position_sec: Number(e.currentTarget.value) });
                          setSeekDraft(null);
                        }}
                        onKeyUp={(e) => {
                          void sendControl('seek', { position_sec: Number(e.currentTarget.value) });
                          setSeekDraft(null);
                        }}
                      />
                      <span>{formatTime(castState.duration_sec || 0)}</span>
                    </>
                  ) : null}
                </div>
                {activeSession.capabilities?.supportsVolume && castState.volume != null ? (
                  <div className={extra.row}>
                    <span>Volume</span>
                    <input
                      type="range"
                      className={extra.range}
                      aria-label="Volume TV"
                      min={0}
                      max={100}
                      value={volumeDraft ?? castState.volume}
                      onChange={(e) => setVolumeDraft(Number(e.target.value))}
                      onPointerUp={(e) => {
                        void sendControl('volume', { value: Number(e.currentTarget.value) });
                        setVolumeDraft(null);
                      }}
                      onKeyUp={(e) => {
                        void sendControl('volume', { value: Number(e.currentTarget.value) });
                        setVolumeDraft(null);
                      }}
                    />
                    {activeSession.capabilities?.supportsMute ? (
                      <button type="button" className="sc-btn-secondary" onClick={() => void sendControl(muted ? 'unmute' : 'mute')}>
                        {muted ? 'Riattiva audio' : 'Muto'}
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </>
            ) : null}
          </div>
        ) : null}

        {errorMsg ? <div className={styles.errorBox}>{errorMsg}</div> : null}
        {notice ? <p className={styles.notice}>{notice}</p> : null}

        {providersLoaded && providers.length === 0 ? (
          <p className={styles.sub}>Nessun dispositivo nel menu rapido: abilitalo in Impostazioni &gt; Trasmissione.</p>
        ) : (
          <div className={extra.tabs} role="tablist">
            {providers.map((p) => (
              <button
                key={p.id}
                type="button"
                role="tab"
                aria-selected={p.id === providerId}
                className={p.id === providerId ? 'sc-btn-primary' : 'sc-btn-secondary'}
                title={p.subtitle}
                onClick={() => setProviderId(p.id)}
              >
                {p.name}
              </button>
            ))}
          </div>
        )}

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
            <p className={styles.sub}>Ricerca dispositivi in corso…</p>
          ) : devices.length === 0 ? (
            <p className={styles.sub}>
              Nessun dispositivo rilevato automaticamente. Verifica che la TV sia sulla stessa rete Wi-Fi o sul tuo
              hotspot, oppure aggiungi l&apos;IP manualmente qui sotto.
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
          <span className={styles.sectionTitle}>Aggiungi per IP</span>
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
            {providerId === 'firestick' ? (
              <select
                className={styles.input}
                aria-label="Tipo / Porta dispositivo"
                value={manualPort}
                onChange={(e) => setManualPort(e.target.value)}
              >
                <option value="5555">Firestick / ADB (5555)</option>
                <option value="8080">Kodi (8080)</option>
              </select>
            ) : null}
            <button type="submit" className="sc-btn-secondary" style={{ height: 32, fontSize: 12 }}>
              <Plus size={13} />
              Salva
            </button>
          </form>
        </section>

        {prepared && needsLanLinks ? (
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
