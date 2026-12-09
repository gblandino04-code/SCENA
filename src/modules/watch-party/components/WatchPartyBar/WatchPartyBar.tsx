import { RefreshCw, LogOut, MessageSquare } from 'lucide-react';
import type { IWatchPartyState } from '@/shared/types/scena.types';
import { useWatchPartyActions } from '../../hooks/useWatchParty';
import { useWatchPartyUiStore } from '../../stores/watchParty.store';
import styles from './WatchPartyBar.module.css';

interface IWatchPartyBarProps {
  state?: IWatchPartyState;
  chatOpen?: boolean;
  unreadCount?: number;
  onToggleChat?: () => void;
}

export function WatchPartyBar({ state, chatOpen, unreadCount = 0, onToggleChat }: IWatchPartyBarProps) {
  const syncStatusText = useWatchPartyUiStore((s) => s.syncStatusText);
  const { requestSync, reconnectRoom, leaveRoom } = useWatchPartyActions();

  if (!state || !state.room_code) {
    return null;
  }

  const isReconnecting = state.status === 'reconnecting' || state.status === 'connecting';
  const isDisconnected = !state.connected && !isReconnecting;

  return (
    <div
      className={`${styles.bar} ${isReconnecting ? styles.barWarning : ''} ${isDisconnected ? styles.barError : ''}`}
      role="status"
      aria-live="polite"
    >
      <div className={styles.left}>
        <span
          className={`${styles.dot} ${isReconnecting ? styles.dotWarning : ''} ${isDisconnected ? styles.dotError : ''}`}
          aria-hidden="true"
        />
        <span className={styles.code}>{state.room_code || 'WatchParty'}</span>
        <span className={styles.roleBadge}>{state.is_leader ? 'Leader' : 'Partecipante'}</span>
        <span className={`${styles.statusText} tabular-nums`}>
          {isReconnecting
            ? 'Riconnessione in corso…'
            : isDisconnected
              ? 'WatchParty disconnesso (riproduzione locale attiva)'
              : state.clock_skew_warning
                ? 'Controlla data e ora del PC'
                : !state.is_leader && state.leader_disconnected
                  ? 'Il leader si è disconnesso'
                  : `${syncStatusText} · ${state.peers.length} partecipanti`}
        </span>
      </div>

      <div className={styles.actions}>
        {state.connected && onToggleChat ? (
          <button
            type="button"
            className={`${chatOpen ? 'sc-btn-primary' : 'sc-btn-secondary'} ${styles.smallBtn}`}
            onClick={onToggleChat}
          >
            <MessageSquare size={12} />
            Chat{!chatOpen && unreadCount > 0 ? ` (${unreadCount > 9 ? '9+' : unreadCount})` : ''}
          </button>
        ) : null}
        {isDisconnected || isReconnecting ? (
          <button
            type="button"
            className={`sc-btn-primary ${styles.smallBtn}`}
            onClick={() => reconnectRoom.mutate()}
            disabled={reconnectRoom.isPending}
          >
            <RefreshCw size={12} />
            Riconnetti
          </button>
        ) : (
          <button
            type="button"
            className={`sc-btn-secondary ${styles.smallBtn}`}
            onClick={() => requestSync.mutate()}
            disabled={requestSync.isPending}
          >
            <RefreshCw size={12} />
            Sincronizza ora
          </button>
        )}

        <button
          type="button"
          className={`sc-btn-secondary ${styles.smallBtn}`}
          onClick={() => leaveRoom.mutate()}
          disabled={leaveRoom.isPending}
        >
          <LogOut size={12} />
          Esci
        </button>
      </div>
    </div>
  );
}
