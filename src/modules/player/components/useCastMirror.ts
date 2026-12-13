import { type MutableRefObject, useCallback, useEffect, useRef, useState } from 'react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { ICastSession, ICastState } from '@/shared/types/scena.types';

export type CastAction = 'play' | 'pause' | 'seek' | 'volume' | 'mute' | 'unmute';

/** Stato e posizione della TV: unica sorgente per l'overlay e per la timeline del player. */
export function useCastMirror(
  session: ICastSession | null,
  isLive: boolean,
  startAtRef: MutableRefObject<number>,
  onSessionChange: (session: ICastSession | null) => void
) {
  const key = session?.active ? `${session.ip}|${session.started_at}|${session.title}` : '';
  const [state, setState] = useState<ICastState | null>(null);
  const [position, setPosition] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [muted, setMuted] = useState(false);
  const anchor = useRef({ pos: null as number | null, at: 0, reported: -1, playing: false });
  const live = useRef({ session, isLive, state });
  live.current = { session, isLive, state };
  const seekTimer = useRef(0);

  const estimate = useCallback(() => {
    const a = anchor.current;
    if (a.pos == null) return null;
    const value = a.pos + (a.playing ? (Date.now() - a.at) / 1000 : 0);
    const dur = live.current.state?.duration_sec || 0;
    return dur > 0 ? Math.min(value, dur) : value;
  }, []);

  const move = useCallback((pos: number | null, playing: boolean) => {
    anchor.current = { ...anchor.current, pos, playing, at: Date.now() };
    setPosition(pos);
  }, []);

  const send = useCallback(async (action: CastAction, opts: { position_sec?: number; value?: number } = {}) => {
    setError('');
    try {
      const res = await scenaClient.castControl(action, opts);
      if (res.message) setError(res.message);
      else if (action === 'mute' || action === 'unmute') setMuted(action === 'mute');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'La TV ha rifiutato il comando.');
    }
  }, []);

  const seek = useCallback(
    (target: number) => {
      if (live.current.isLive || !live.current.session?.capabilities?.supportsSeek) return;
      const pos = Math.max(0, target);
      move(pos, anchor.current.playing);
      window.clearTimeout(seekTimer.current);
      seekTimer.current = window.setTimeout(() => void send('seek', { position_sec: pos }), 350);
    },
    [move, send]
  );

  const seekBy = useCallback((delta: number) => seek((estimate() ?? 0) + delta), [estimate, seek]);

  const toggle = useCallback(() => {
    const play = live.current.state?.status === 'paused';
    move(estimate(), play);
    setState((s) => (s ? { ...s, status: play ? 'playing' : 'paused' } : s));
    void send(play ? 'play' : 'pause');
  }, [estimate, move, send]);

  useEffect(() => {
    anchor.current = { pos: null, at: 0, reported: -1, playing: false };
    setState(null);
    setPosition(null);
    setError('');
    if (!key) return undefined;
    let cancelled = false;
    let timer = 0;
    const poll = async () => {
      try {
        const res = await scenaClient.getCastStatus();
        if (cancelled) return;
        if (!res.session) {
          onSessionChange(null);
          return;
        }
        const st = res.provider_state || null;
        setState(st);
        const playing = st?.status === 'playing';
        const startAt = playing ? startAtRef.current : 0;
        if (playing) startAtRef.current = 0;
        if (startAt > 5 && !live.current.isLive && live.current.session?.capabilities?.supportsSeek) {
          move(startAt, true);
          void send('seek', { position_sec: startAt });
        } else if (st?.position_sec != null && Math.abs(st.position_sec - anchor.current.reported) > 0.2) {
          anchor.current.reported = st.position_sec;
          move(st.position_sec, playing);
        } else {
          // La TV non aggiorna la posizione (capita con diverse TV): si stima dal tempo trascorso
          move(estimate() ?? (playing ? 0 : null), playing);
        }
      } catch {
        // backend momentaneamente occupato: si riprova
      }
      if (!cancelled) timer = window.setTimeout(poll, 2000);
    };
    void poll();
    const tick = window.setInterval(() => {
      if (anchor.current.playing) setPosition(estimate());
    }, 500);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      window.clearInterval(tick);
    };
  }, [key, onSessionChange, startAtRef, estimate, move, send]);

  return { state, position, error, muted, send, seek, seekBy, toggle };
}

export type CastMirror = ReturnType<typeof useCastMirror>;
