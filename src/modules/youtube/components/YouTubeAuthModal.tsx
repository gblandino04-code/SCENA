import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react';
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

const MAX_CONSECUTIVE_POLL_FAILURES = 5;

interface ICapacitorAppPlugin {
  addListener?: (
    ev: string,
    cb: (state: { isActive?: boolean }) => void
  ) => Promise<{ remove: () => void }> | { remove: () => void };
}

export function YouTubeAuthModal({ open, onClose, onSuccess, reason }: IYouTubeAuthModalProps) {
  const queryClient = useQueryClient();
  const { data: settingsResp, isFetched: settingsFetched } = useSettings(open);
  const isDesktop = isElectronDesktop();
  const preferManualCookie =
    !isDesktop && settingsResp?.settings?.youtube_android_auth_method === 'cookie_manual';
  const settingsReady = isDesktop || settingsFetched;
  const [flow, setFlow] = useState<IYouTubeDeviceAuthStart | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [copied, setCopied] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [pollFailed, setPollFailed] = useState(false);

  const onCloseRef = useRef(onClose);
  const onSuccessRef = useRef(onSuccess);
  useEffect(() => {
    onCloseRef.current = onClose;
    onSuccessRef.current = onSuccess;
  });
  const pollNowRef = useRef<(() => void) | null>(null);
  const expiresAtRef = useRef(0);

  // Login manuale da F12 (Cookie o Token OAuth, stile Twixy)
  const [manualAuthInput, setManualAuthInput] = useState('');
  const [manualBusy, setManualBusy] = useState(false);
  const [manualError, setManualError] = useState('');

  const startFlow = useCallback(async (msg = '') => {
    setLoading(true);
    setError('');
    setNotice(msg);
    setPollFailed(false);
    setCopied(false);
    setFlow(null);
    try {
      const res = await scenaClient.startYouTubeDeviceAuth();
      expiresAtRef.current = Date.now() + Math.max(30, res.expires_in || 900) * 1000;
      setSecondsLeft(Math.max(0, Math.round((expiresAtRef.current - Date.now()) / 1000)));
      setFlow(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Impossibile generare il codice YouTube.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) {
      setFlow(null);
      setError('');
      setNotice('');
      setCopied(false);
      setPollFailed(false);
      setManualAuthInput('');
      setManualError('');
      setManualBusy(false);
      return;
    }
    // Non avviare il device flow se l'utente preferisce il cookie manuale
    if (!settingsReady || preferManualCookie) return;
    void startFlow();
  }, [open, settingsReady, preferManualCookie, startFlow]);

  // Conto alla rovescia di scadenza
  useEffect(() => {
    if (!open || !flow?.user_code) return;
    const t = window.setInterval(() => {
      setSecondsLeft(Math.max(0, Math.round((expiresAtRef.current - Date.now()) / 1000)));
    }, 1000);
    return () => window.clearInterval(t);
  }, [open, flow]);

  // Polling con timeout ricorsivo: interval dinamico (slow_down +5s), ref stabili
  useEffect(() => {
    if (!open || !flow?.user_code) return;
    let cancelled = false;
    let timer = 0;
    let intervalMs = Math.max(3500, (flow.interval || 5) * 1000);
    let failures = 0;
    let inFlight = false;

    const schedule = () => {
      if (cancelled) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(() => void tick(), intervalMs);
    };

    const tick = async () => {
      if (cancelled || inFlight) return;
      inFlight = true;
      try {
        const res = await scenaClient.pollYouTubeDeviceAuth();
        failures = 0;
        setPollFailed(false);
        if (cancelled) return;
        if (res.status === 'authorized') {
          cancelled = true;
          await queryClient.resetQueries({ queryKey: youtubeKeys.all });
          await queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
          try {
            await scenaClient.syncYouTubeAccountSubscriptions();
            await queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
          } catch {
            // la sincronizzazione iscrizioni non blocca il login
          }
          onSuccessRef.current?.();
          onCloseRef.current();
          return;
        }
        if (res.status === 'expired') {
          cancelled = true;
          setFlow(null);
          setError('Codice scaduto. Genera un nuovo codice per continuare.');
          return;
        }
        if (res.status === 'error') {
          cancelled = true;
          setFlow(null);
          setError(res.message || 'Errore durante l\u2019autenticazione YouTube.');
          return;
        }
        if (res.status === 'idle') {
          // Flusso perso (es. processo sospeso/riavviato): rigenera il codice
          cancelled = true;
          void startFlow('Il codice precedente non \u00e8 pi\u00f9 valido: ne ho generato uno nuovo.');
          return;
        }
        if (typeof res.interval === 'number' && res.interval * 1000 > intervalMs) {
          intervalMs = res.interval * 1000;
        }
      } catch {
        failures += 1;
        if (failures >= MAX_CONSECUTIVE_POLL_FAILURES) {
          cancelled = true;
          setPollFailed(true);
          setError('Connessione assente: impossibile verificare l\u2019accesso. Controlla la rete e riprova.');
          return;
        }
      } finally {
        inFlight = false;
      }
      schedule();
    };

    pollNowRef.current = () => {
      if (cancelled) return;
      window.clearTimeout(timer);
      void tick();
    };
    schedule();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      pollNowRef.current = null;
    };
  }, [open, flow, queryClient, startFlow]);

  // Poll immediato al ritorno in primo piano (browser/Custom Tab -> app)
  useEffect(() => {
    if (!open) return;
    const onVisible = () => {
      if (document.visibilityState === 'visible') pollNowRef.current?.();
    };
    document.addEventListener('visibilitychange', onVisible);
    let removeCap: (() => void) | null = null;
    let disposed = false;
    const capApp = (window as unknown as { Capacitor?: { Plugins?: { App?: ICapacitorAppPlugin } } }).Capacitor
      ?.Plugins?.App;
    if (capApp?.addListener) {
      void Promise.resolve(
        capApp.addListener('appStateChange', (st) => {
          if (st?.isActive) pollNowRef.current?.();
        })
      ).then((h) => {
        if (disposed) h?.remove?.();
        else removeCap = () => h?.remove?.();
      });
    }
    return () => {
      disposed = true;
      document.removeEventListener('visibilitychange', onVisible);
      removeCap?.();
    };
  }, [open]);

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
      onSuccessRef.current?.();
      onCloseRef.current();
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
              In attesa di conferma dal browser… {secondsLeft > 0 ? `(scade tra ${Math.floor(secondsLeft / 60)}:${String(secondsLeft % 60).padStart(2, '0')})` : ''}
            </span>
          </div>
        ) : null}

        {notice ? <p style={{ fontSize: 12, color: 'var(--secondary-text-color)', margin: 0 }}>{notice}</p> : null}

        {error ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <p style={{ fontSize: 12, color: 'var(--destructive-color)' }}>{error}</p>
            <button type="button" className="sc-btn-secondary" onClick={() => void startFlow()}>
              <RefreshCw size={13} />
              {pollFailed ? 'Riprova' : 'Rigenera codice dispositivo'}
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
            {isDesktop
              ? 'Avanzate · Cookie manuale (richiede SID o __Secure-1PSID + SAPISID)'
              : 'Avanzate · Accesso con cookie (solo se il codice non funziona)'}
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
                {isDesktop ? 'Header Cookie completo da Rete (F12)' : 'Header Cookie completo'}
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
              {isDesktop ? (
                <>
                  Non usare <code>document.cookie</code> (manca il cookie HttpOnly <code>SID</code>). Da{' '}
                  <strong>F12 → Rete</strong> copia l&apos;intero valore dell&apos;intestazione <strong><code>cookie</code></strong>:
                </>
              ) : (
                <>
                  Incolla l&apos;intero header <strong><code>cookie</code></strong> copiato da youtube.com (ad esempio da un
                  browser sul computer). Sul telefono è consigliato usare il codice qui sopra.
                </>
              )}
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
                placeholder="Incolla Cookie completo, cURL/fetch o token ya29…"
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
          <button type="button" className="sc-btn-secondary" onClick={() => onCloseRef.current()}>
            Annulla
          </button>
        </div>
      </div>
    </div>
  );
}