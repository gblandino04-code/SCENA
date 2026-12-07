import { type FormEvent, useEffect, useState } from 'react';
import { Check, Copy, ExternalLink, KeyRound, RefreshCw, ShieldCheck, X } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { useSettings } from '@/modules/settings/hooks/useSettings';
import { copyToClipboard, isElectronDesktop, openExternalUrl } from '@/shared/utils/platformBridge';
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
  const { data: settingsResp } = useSettings(open);
  const preferManualCookie =
    !isElectronDesktop() && settingsResp?.settings?.youtube_android_auth_method === 'cookie_manual';
  const [flow, setFlow] = useState<IYouTubeDeviceAuthStart | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);

  // Login manuale da F12 (Cookie o Token OAuth, stile Twixy)
  const [manualAuthInput, setManualAuthInput] = useState('');
  const [manualBusy, setManualBusy] = useState(false);
  const [manualError, setManualError] = useState('');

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
      setManualAuthInput('');
      setManualError('');
      setManualBusy(false);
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
          await queryClient.resetQueries({ queryKey: youtubeKeys.all });
      await queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
          onSuccess?.();
          onClose();
        } else if (res.status === 'expired') {
          window.clearInterval(timer);
          setFlow(null);
          setError('Codice scaduto. Genera un nuovo codice oppure usa il login F12 qui sotto.');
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
    if (await copyToClipboard(flow.user_code)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    }
    const targetUrl = flow.verification_url || 'https://www.google.com/device';
    await openExternalUrl(targetUrl);
  };

  const handleOpenYouTube = () => {
    void openExternalUrl('https://www.youtube.com');
  };

  const handleManualSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const raw = manualAuthInput.trim();
    if (!raw || manualBusy) return;
    setManualBusy(true);
    setManualError('');
    try {
      await scenaClient.loginYouTubeWithToken(raw);
      await queryClient.resetQueries({ queryKey: youtubeKeys.all });
      await queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
      setManualAuthInput('');
      onSuccess?.();
      onClose();
    } catch (err) {
      setManualError(err instanceof Error ? err.message : 'Cookie o token YouTube non valido.');
    } finally {
      setManualBusy(false);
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
        style={{
          width: '100%',
          maxWidth: 490,
          maxHeight: '90vh',
          overflowY: 'auto',
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
        }}
        role="dialog"
        aria-modal="true"
        aria-label="Accedi a YouTube"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={18} style={{ color: 'var(--accent-fg)' }} />
            <h2>Accedi a YouTube</h2>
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
            'Collega il tuo account YouTube per sincronizzare i canali seguiti, aggiornare la cronologia su YouTube, mettere Mi piace/Non mi piace, commentare e sbloccare i video +18.'}
        </p>

        {/* Metodo 1: Codice dispositivo */}
        {loading ? (
          <div style={{ padding: '14px 0', textAlign: 'center', color: 'var(--secondary-text-color)', fontSize: 13 }}>
            Generazione codice dispositivo YouTube…
          </div>
        ) : flow ? (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 10,
              padding: 14,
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
                fontSize: 24,
                fontWeight: 700,
                letterSpacing: '0.12em',
                color: 'var(--primary-text-color)',
                padding: '6px 14px',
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
              In attesa di conferma dal browser…
            </span>
          </div>
        ) : null}

        {error ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <p style={{ fontSize: 12, color: 'var(--destructive-color)' }}>{error}</p>
            <button type="button" className="sc-btn-secondary" onClick={startFlow}>
              <RefreshCw size={13} />
              Rigenera codice dispositivo
            </button>
          </div>
        ) : null}

        {/* Metodo 2: Auth Cookie manuale sotto Avanzate (richiede SID / __Secure-1PSID + SAPISID) */}
        <details
          open={preferManualCookie}
          style={{
            paddingTop: 10,
            borderTop: '1px solid var(--border-subtle-color)',
          }}
        >
          <summary
            style={{
              cursor: 'pointer',
              fontSize: 12.5,
              fontWeight: 600,
              color: 'var(--secondary-text-color)',
              userSelect: 'none',
            }}
          >
            Avanzate · Cookie manuale (richiede SID o __Secure-1PSID + SAPISID)
          </summary>

          <form
            onSubmit={handleManualSubmit}
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
              paddingTop: 10,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <label htmlFor="yt-f12-auth-input" style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--primary-text-color)' }}>
                Header Cookie completo da Rete (F12)
              </label>
              <button
                type="button"
                className="sc-btn-link"
                style={{ fontSize: 11.5 }}
                onClick={handleOpenYouTube}
              >
                Apri youtube.com ↗
              </button>
            </div>

            <p style={{ fontSize: 11.5, color: 'var(--tertiary-text-color)', lineHeight: 1.45, margin: 0 }}>
              Non usare <code>document.cookie</code> (manca il cookie HttpOnly <code>SID</code>). Da{' '}
              <strong>F12 → Rete</strong> copia l&apos;intero valore dell&apos;intestazione <strong><code>cookie</code></strong>:
            </p>

            <div style={{ display: 'flex', gap: 8 }}>
              <input
                id="yt-f12-auth-input"
                type="password"
                value={manualAuthInput}
                onChange={(e) => {
                  setManualAuthInput(e.target.value);
                  if (manualError) setManualError('');
                }}
                placeholder="Incolla header Cookie completo (con SID e SAPISID)…"
                disabled={manualBusy}
                style={{
                  flex: 1,
                  minWidth: 0,
                  height: 36,
                  padding: '0 10px',
                  borderRadius: 6,
                  border: '1px solid var(--border-subtle-color)',
                  backgroundColor: 'var(--search-bar-color)',
                  color: 'var(--primary-text-color)',
                  fontSize: 12.5,
                }}
              />
              <button
                type="submit"
                className="sc-btn-secondary"
                style={{ height: 36, whiteSpace: 'nowrap' }}
                disabled={manualBusy || !manualAuthInput.trim()}
              >
                {manualBusy ? 'Verifico…' : 'Verifica e salva'}
              </button>
            </div>

            {manualError ? (
              <p style={{ fontSize: 12, color: 'var(--destructive-color)', margin: 0 }}>{manualError}</p>
            ) : null}
          </form>
        </details>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="sc-btn-secondary" onClick={onClose}>
            Annulla
          </button>
        </div>
      </div>
    </div>
  );
}