import { Pause, Play, RotateCcw, RotateCw, Square, Tv, Volume2, VolumeX } from 'lucide-react';
import { useState } from 'react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { ICastSession } from '@/shared/types/scena.types';
import type { CastMirror } from './useCastMirror';
import styles from './CastOverlay.module.css';

function fmt(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  const ss = String(s % 60).padStart(2, '0');
  return s >= 3600 ? `${Math.floor(s / 3600)}:${mm}:${ss}` : `${mm}:${ss}`;
}

interface ICastOverlayProps {
  session: ICastSession;
  mirror: CastMirror;
  duration: number;
  isLive: boolean;
  compact: boolean;
  onSessionChange: (session: ICastSession | null) => void;
  onChangeDevice: () => void;
}

export function CastOverlay({ session, mirror, duration, isLive, compact, onSessionChange, onChangeDevice }: ICastOverlayProps) {
  const { state, send, muted } = mirror;
  const [stopError, setStopError] = useState('');
  const error = stopError || mirror.error;
  const caps = session.capabilities;

  const stop = async () => {
    try {
      await scenaClient.stopCast();
      onSessionChange(null);
    } catch (err) {
      setStopError(err instanceof Error ? err.message : 'Impossibile interrompere.');
    }
  };

  const status = state?.status || 'loading';
  const pos = mirror.position ?? 0;
  const dur = duration;
  const canSeek = Boolean(caps?.supportsSeek) && !isLive && mirror.position != null;
  const isMuted = state?.muted ?? muted;
  const commitSeek = mirror.seek;

  return (
    <div
      className={`${styles.overlay} ${compact ? styles.compact : ''}`}
      onClick={(e) => e.stopPropagation()}
      onDoubleClick={(e) => e.stopPropagation()}
    >
      <Tv size={compact ? 22 : 44} />
      <strong className={styles.heading}>
        {status === 'loading' ? 'Avvio in TV…' : status === 'error' ? 'Problema con la TV' : 'Trasmesso in TV'}
      </strong>
      <span className={styles.sub}>
        {session.device_name}
        {compact ? '' : ` · ${session.title}`}
      </span>
      {state?.message || error ? <p className={styles.error}>{error || state?.message}</p> : null}

      {!compact && canSeek && dur > 0 ? (
        <div className={styles.row}>
          <span>{fmt(pos)}</span>
          <input
            type="range"
            aria-label="Posizione"
            className={styles.range}
            min={0}
            max={dur}
            value={pos}
            onChange={(e) => commitSeek(Number(e.target.value))}
          />
          <span>{fmt(dur)}</span>
        </div>
      ) : null}

      <div className={styles.row}>
        {canSeek ? (
          <button type="button" className={styles.btn} title="Indietro 10 secondi" onClick={() => commitSeek(Math.max(0, pos - 10))}>
            <RotateCcw size={16} /> 10
          </button>
        ) : null}
        {caps?.supportsPause ? (
          <button type="button" className={styles.btn} title={status === 'paused' ? 'Riprendi' : 'Pausa'} onClick={mirror.toggle}>
            {status === 'paused' ? <Play size={18} /> : <Pause size={18} />}
          </button>
        ) : null}
        {canSeek ? (
          <button type="button" className={styles.btn} title="Avanti 30 secondi" onClick={() => commitSeek(pos + 30)}>
            30 <RotateCw size={16} />
          </button>
        ) : null}
        {caps?.supportsMute ? (
          <button type="button" className={styles.btn} title={isMuted ? 'Riattiva audio' : 'Muto'} onClick={() => void send(isMuted ? 'unmute' : 'mute')}>
            {isMuted ? <VolumeX size={16} /> : <Volume2 size={16} />}
          </button>
        ) : null}
        {!compact && caps?.supportsVolume && state?.volume != null ? (
          <input
            key={state.volume}
            type="range"
            aria-label="Volume TV"
            className={styles.volume}
            min={0}
            max={100}
            defaultValue={state.volume}
            onPointerUp={(e) => void send('volume', { value: Number(e.currentTarget.value) })}
            onKeyUp={(e) => void send('volume', { value: Number(e.currentTarget.value) })}
          />
        ) : null}
        <button type="button" className={styles.btn} title="Interrompi trasmissione" onClick={() => void stop()}>
          <Square size={16} />
          {compact ? null : ' Interrompi'}
        </button>
      </div>
      {!compact ? (
        <button type="button" className={styles.link} onClick={onChangeDevice}>
          Cambia dispositivo
        </button>
      ) : null}
    </div>
  );
}
