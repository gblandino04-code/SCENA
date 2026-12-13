import { useCallback, useEffect, useState } from 'react';
import { RotateCcw } from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { CastProviderId, ICastDevice, ISettingsData } from '@/shared/types/scena.types';
import { copyToClipboard, isElectronDesktop } from '@/shared/utils/platformBridge';
import { useSettings, useSettingsMutations } from '../hooks/useSettings';
import styles from '../pages/settings-main/settings-main.module.css';

const PROVIDERS: Array<{ id: CastProviderId; label: string; desc: string }> = [
  { id: 'chromecast', label: 'Chromecast', desc: 'Chromecast e Google TV' },
  { id: 'firestick', label: 'Firestick', desc: 'Fire TV, Android TV e Kodi' },
  { id: 'dlna', label: 'TV (DLNA)', desc: 'Samsung, LG, Sony e altre smart TV' },
];

const errText = (err: unknown) => (err instanceof Error ? err.message : String(err));

export function CastSettingsSection() {
  const { data } = useSettings();
  const { updateSettings, resetSettingsSection } = useSettingsMutations();
  const s = data?.settings;
  const [saved, setSaved] = useState<ICastDevice[]>([]);
  const [ip, setIp] = useState('');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [log, setLog] = useState('');

  const save = (patch: Partial<ISettingsData>) => updateSettings.mutate(patch);
  const enabled = (id: CastProviderId) => s?.[`cast_provider_${id}_enabled`] !== false;
  const quick = s?.cast_quick_providers ?? PROVIDERS.map((p) => p.id);

  const loadSaved = useCallback(() => {
    scenaClient
      .getCastProviders()
      .then((res) => setSaved(res.manual_dlna || []))
      .catch((err) => setNotice(errText(err)));
  }, []);

  useEffect(loadSaved, [loadSaved]);

  const run = async (task: () => Promise<string>) => {
    setBusy(true);
    setNotice('');
    try {
      setNotice(await task());
    } catch (err) {
      setNotice(errText(err));
    } finally {
      setBusy(false);
    }
  };

  const testTv = (target: string) =>
    run(async () => {
      const r = await scenaClient.testDlnaDevice(target);
      const state = r.transport_error || r.transport_state || 'sconosciuto';
      return `La TV risponde: ${r.name} (${r.model}). Stato player: ${state}. IP del telefono/PC usato: ${r.local_ip || 'nessuno nella stessa rete'}.`;
    });

  const addTv = () =>
    run(async () => {
      const r = await scenaClient.addDlnaDevice(ip.trim(), name.trim());
      setIp('');
      setName('');
      loadSaved();
      return `TV salvata: ${r.device.name} (${r.device.ip}).`;
    });

  const removeTv = (target: string) =>
    run(async () => {
      await scenaClient.removeDlnaDevice(target);
      loadSaved();
      return 'TV rimossa.';
    });

  const loadLog = async () => {
    const r = await scenaClient.getCastDiagnostics();
    const text = [
      `Interfacce: ${JSON.stringify(r.interfaces)}`,
      `Preferenza rete: ${r.network_pref}`,
      `Stato DLNA: ${JSON.stringify(r.dlna_state)}`,
      ...r.logs,
    ].join('\n');
    setLog(text);
    return text;
  };

  const numberSelect = (label: string, value: number, options: number[], onChange: (v: number) => void) => (
    <label className={styles.fieldBox}>
      <span>{label}</span>
      <select className={styles.selectInput} value={value} onChange={(e) => onChange(Number(e.target.value))}>
        {options.map((o) => (
          <option key={o} value={o}>
            {o} secondi
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <section className={`ft-card ${styles.section}`}>
      <div className={styles.sectionHeaderRow}>
        <div>
          <h2>Trasmissione</h2>
          <p className={styles.hint}>Scegli i dispositivi disponibili nel tasto Trasmetti e configura la TV DLNA.</p>
        </div>
        <button
          type="button"
          className="sc-btn-secondary"
          disabled={resetSettingsSection.isPending}
          onClick={() => resetSettingsSection.mutate('cast', { onSuccess: () => setNotice('Impostazioni ripristinate.') })}
        >
          <RotateCcw size={14} />
          <span>Ripristina predefiniti</span>
        </button>
      </div>

      {notice ? <p className={styles.notice}>{notice}</p> : null}

      <div className={styles.toggleStack}>
        {PROVIDERS.map((p) => (
          <label key={p.id} className={styles.toggleRow}>
            <div>
              <strong>{p.label} attivo</strong>
              <span>{p.desc}</span>
            </div>
            <input
              type="checkbox"
              checked={enabled(p.id)}
              onChange={(e) => save({ [`cast_provider_${p.id}_enabled`]: e.target.checked })}
            />
          </label>
        ))}
        {PROVIDERS.filter((p) => enabled(p.id)).map((p) => (
          <label key={`quick-${p.id}`} className={styles.toggleRow}>
            <div>
              <strong>Mostra {p.label} nel menu rapido</strong>
            </div>
            <input
              type="checkbox"
              checked={quick.includes(p.id)}
              onChange={(e) =>
                save({ cast_quick_providers: e.target.checked ? [...quick, p.id] : quick.filter((q) => q !== p.id) })
              }
            />
          </label>
        ))}
      </div>

      <div className={styles.selectGrid}>
        <label className={styles.fieldBox}>
          <span>Provider predefinito</span>
          <select
            className={styles.selectInput}
            value={s?.cast_default_provider || 'last'}
            onChange={(e) => save({ cast_default_provider: e.target.value as 'last' | CastProviderId })}
          >
            <option value="last">Ultimo usato</option>
            {PROVIDERS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
        {!isElectronDesktop() ? (
          <label className={styles.fieldBox}>
            <span>Rete da usare per la TV DLNA</span>
            <select
              className={styles.selectInput}
              value={s?.cast_network_iface || 'auto'}
              onChange={(e) => save({ cast_network_iface: e.target.value as 'auto' | 'wifi' | 'hotspot' })}
            >
              <option value="auto">Automatica</option>
              <option value="wifi">Wi-Fi</option>
              <option value="hotspot">Hotspot del telefono</option>
            </select>
          </label>
        ) : null}
        <label className={styles.fieldBox}>
          <span>Modalità flusso DLNA</span>
          <select
            className={styles.selectInput}
            value={s?.cast_dlna_flow_mode || 'auto'}
            onChange={(e) => save({ cast_dlna_flow_mode: e.target.value as 'auto' | 'direct' | 'proxy' | 'ts' })}
          >
            <option value="auto">Automatica (prova in sequenza)</option>
            <option value="direct">Diretta (URL originale)</option>
            <option value="proxy">Tramite SCENA</option>
            <option value="ts">TS continuo</option>
          </select>
        </label>
        <label className={styles.fieldBox}>
          <span>Porta server DLNA (0 = automatica)</span>
          <input
            key={s?.cast_dlna_port ?? 0}
            type="number"
            min={0}
            max={65535}
            className={styles.selectInput}
            defaultValue={s?.cast_dlna_port ?? 0}
            onBlur={(e) => save({ cast_dlna_port: Number(e.target.value) || 0 })}
          />
        </label>
        {numberSelect('Attesa avvio TV', s?.cast_dlna_start_timeout_sec ?? 8, [5, 8, 12, 20, 30], (v) =>
          save({ cast_dlna_start_timeout_sec: v })
        )}
        {numberSelect('Durata ricerca dispositivi', s?.cast_search_timeout_sec ?? 3, [2, 3, 5, 10], (v) =>
          save({ cast_search_timeout_sec: v })
        )}
      </div>

      <div className={styles.toggleStack}>
        <label className={styles.toggleRow}>
          <div>
            <strong>Ricerca diretta per IP salvato</strong>
            <span>Interroga la TV salvata anche quando la ricerca multicast non la trova (utile con hotspot).</span>
          </div>
          <input
            type="checkbox"
            checked={s?.cast_dlna_unicast_search !== false}
            onChange={(e) => save({ cast_dlna_unicast_search: e.target.checked })}
          />
        </label>
      </div>

      <div className={styles.sourcesList}>
        {saved.map((d) => (
          <div key={d.ip} className={styles.sourceRow}>
            <div className={styles.sourceInfo}>
              <strong>{d.name}</strong>
              <span className={styles.helper}>{d.ip}</span>
            </div>
            <button type="button" className="sc-btn-secondary" disabled={busy} onClick={() => void testTv(d.ip)}>
              Prova connessione
            </button>
            <button type="button" className="sc-btn-secondary" disabled={busy} onClick={() => void removeTv(d.ip)}>
              Rimuovi
            </button>
          </div>
        ))}
        <div className={styles.sourceRow}>
          <input className={styles.selectInput} placeholder="Nome TV" value={name} onChange={(e) => setName(e.target.value)} />
          <input className={styles.selectInput} placeholder="IP della TV" value={ip} onChange={(e) => setIp(e.target.value)} />
          <button type="button" className="sc-btn-secondary" disabled={busy || !ip.trim()} onClick={() => void addTv()}>
            Salva TV
          </button>
          <button type="button" className="sc-btn-secondary" disabled={busy || !ip.trim()} onClick={() => void testTv(ip.trim())}>
            Prova connessione
          </button>
        </div>
      </div>

      <div className={styles.sourcesList}>
        <strong>Diagnostica trasmissione</strong>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => void run(async () => ((await loadLog()), 'Log aggiornato.'))}
          >
            Aggiorna log
          </button>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() =>
              void run(async () =>
                (await copyToClipboard(await loadLog()))
                  ? 'Log copiato.'
                  : 'Copia non riuscita: seleziona il testo qui sotto.'
              )
            }
          >
            Copia log
          </button>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() =>
              void run(async () => {
                await scenaClient.clearCastDiagnostics();
                setLog('');
                return 'Log svuotato.';
              })
            }
          >
            Svuota
          </button>
        </div>
        {log ? (
          <textarea className={styles.selectInput} readOnly rows={14} value={log} style={{ width: '100%', height: 'auto', fontFamily: 'monospace', fontSize: 11 }} />
        ) : null}
      </div>
    </section>
  );
}
