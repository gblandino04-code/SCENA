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
