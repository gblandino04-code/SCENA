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
  turbo_level: 1,
  player_engine: 'mpv',
  chat_show_timestamps: false,
  chat_show_badges: true,
  chat_enable_third_party_emotes: true,
  chat_font_size: 13,
};

export function TwixySettingsModal({ open, onClose }: ITwixySettingsModalProps) {
  useEffect(() => {
    window.dispatchEvent(new CustomEvent('scena:mpv-modal-block', { detail: { open: Boolean(open) } }));
    return () => {
      if (open) {
        window.dispatchEvent(new CustomEvent('scena:mpv-modal-block', { detail: { open: false } }));
      }
    };
  }, [open]);

  const [form, setForm] = useState<ITwixySettings>(DEFAULT_TWIXY);
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState('');

  useEffect(() => {
    if (!open) return;
    setSavedNotice('');
    scenaClient
      .getTwixySettings()
      .then((res) => setForm({ ...DEFAULT_TWIXY, ...res.settings }))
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

        <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span style={{ fontSize: 12, color: 'var(--secondary-text-color)' }}>Modalità Turbo Low-Latency</span>
          <select
            value={form.turbo_level}
            onChange={(e) => {
              const lvl = Number(e.target.value) as 0 | 1 | 2;
              setForm((f) => ({ ...f, turbo_level: lvl }));
            }}
            style={{
              height: 36,
              padding: '0 10px',
              borderRadius: 6,
              border: '1px solid var(--border-subtle-color)',
              backgroundColor: 'var(--search-bar-color)',
              color: 'var(--primary-text-color)',
            }}
          >
            <option value={0}>Disattivato (Buffer standard stabile)</option>
            <option value={1}>Turbo Liv. 1 (Low-Latency · Predefinito)</option>
            <option value={2}>Turbo Liv. 2 (Bassa latenza spinta · Integrato)</option>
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
