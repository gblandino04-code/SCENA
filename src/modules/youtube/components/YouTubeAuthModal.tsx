import { useEffect, useState } from 'react';
import { Check, Copy, ExternalLink, KeyRound, RefreshCw, ShieldCheck, X } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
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
  const [flow, setFlow] = useState<IYouTubeDeviceAuthStart | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);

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
          queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
          onSuccess?.();
          onClose();
        } else if (res.status === 'expired') {
          window.clearInterval(timer);
          setFlow(null);
          setError('Codice scaduto. Genera un nuovo codice.');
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
    try {
      if (window.scena?.copyText) {
        await window.scena.copyText(flow.user_code);
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(flow.user_code);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // ignora
    }
    const targetUrl = flow.verification_url || 'https://www.google.com/device';
    if (window.scena?.openExternal) {
      await window.scena.openExternal(targetUrl);
    } else {
      window.open(targetUrl, '_blank', 'noopener,noreferrer');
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
        style={{ width: '100%', maxWidth: 460, display: 'flex', flexDirection: 'column', gap: 14 }}
        role="dialog"
        aria-modal="true"
        aria-label="Accedi a YouTube con codice dispositivo"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={18} style={{ color: 'var(--accent-fg)' }} />
            <h2>Accesso YouTube con codice</h2>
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
            'Collega il tuo account YouTube tramite codice dispositivo (stile Twixy) per sbloccare video con limiti di età (+18) e rimuovere i filtri di ricerca.'}
        </p>

        {loading ? (
          <div style={{ padding: '20px 0', textAlign: 'center', color: 'var(--secondary-text-color)', fontSize: 13 }}>
            Generazione codice dispositivo YouTube…
          </div>
        ) : flow ? (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 12,
              padding: 16,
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
                fontSize: 26,
                fontWeight: 700,
                letterSpacing: '0.12em',
                color: 'var(--primary-text-color)',
                padding: '8px 16px',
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
              In attesa di conferma dal browser… questa finestra si chiuderà automaticamente.
            </span>
          </div>
        ) : null}

        {error ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <p style={{ fontSize: 12, color: '#ff6b6b' }}>{error}</p>
            <button type="button" className="sc-btn-secondary" onClick={startFlow}>
              <RefreshCw size={13} />
              Genera nuovo codice
            </button>
          </div>
        ) : null}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="sc-btn-secondary" onClick={onClose}>
            Annulla
          </button>
        </div>
      </div>
    </div>
  );
}
