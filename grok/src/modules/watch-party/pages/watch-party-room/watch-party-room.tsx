import { type FormEvent, useState } from 'react';
import { Check, Copy, Download, Link2, LogOut, MessageSquare, Play, RefreshCw, Send, Users } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useSettings } from '@/modules/settings';
import { useStoreActions, useStoreOverview } from '@/modules/store';
import { useWatchPartyActions, useWatchPartyState } from '../../hooks/useWatchParty';
import { useWatchPartyUiStore } from '../../stores/watchParty.store';
import { buildWatchPartyShareLink } from '../../utils/deepLink';
import { checkWatchPartyMediaAccess } from '../../utils/moduleCheck';
import styles from './watch-party-room.module.css';

export function WatchPartyPage() {
  const navigate = useNavigate();
  const { data: state } = useWatchPartyState();
  const { data: settingsData } = useSettings();
  const { data: storeOverview } = useStoreOverview();
  const { installModule } = useStoreActions();
  const { createRoom, joinRoom, leaveRoom, reconnectRoom, requestSync, sendChat } = useWatchPartyActions();

  const nicknameDraft = useWatchPartyUiStore((s) => s.nicknameDraft);
  const inviteDraft = useWatchPartyUiStore((s) => s.inviteDraft);
  const copiedInvite = useWatchPartyUiStore((s) => s.copiedInvite);
  const setNicknameDraft = useWatchPartyUiStore((s) => s.setNicknameDraft);
  const setInviteDraft = useWatchPartyUiStore((s) => s.setInviteDraft);
  const setCopiedInvite = useWatchPartyUiStore((s) => s.setCopiedInvite);
  const [chatInput, setChatInput] = useState('');
  const [copiedLink, setCopiedLink] = useState(false);

  const isInRoom = Boolean(state && state.room_code && state.status !== 'disconnected');

  const handleSendChat = (e: FormEvent) => {
    e.preventDefault();
    const txt = chatInput.trim();
    if (!txt) return;
    sendChat.mutate(txt);
    setChatInput('');
  };

  const handleCreate = (e: FormEvent) => {
    e.preventDefault();
    createRoom.mutate(nicknameDraft.trim() || 'Leader');
  };

  const handleJoin = (e: FormEvent) => {
    e.preventDefault();
    if (!inviteDraft.trim()) return;
    joinRoom.mutate({
      invite: inviteDraft.trim(),
      nickname: nicknameDraft.trim() || 'Partecipante',
    });
  };

  const handleCopyInvite = async () => {
    if (!state?.invite_token) return;
    if (window.scena?.copyText) {
      await window.scena.copyText(state.invite_token);
    } else if (navigator.clipboard) {
      await navigator.clipboard.writeText(state.invite_token);
    }
    setCopiedInvite(true);
    window.setTimeout(() => setCopiedInvite(false), 1800);
  };

  const handleCopyLink = async () => {
    if (!state?.invite_token) return;
    const leaderNick =
      state.peers.find((p) => p.is_leader)?.nick || nicknameDraft.trim() || 'Leader';
    const link = buildWatchPartyShareLink(
      state.invite_token,
      leaderNick,
      settingsData?.settings?.watch_party_link_base_url,
    );
    if (window.scena?.copyText) {
      await window.scena.copyText(link);
    } else if (navigator.clipboard) {
      await navigator.clipboard.writeText(link);
    }
    setCopiedLink(true);
    window.setTimeout(() => setCopiedLink(false), 1800);
  };

  const mutationError = createRoom.error || joinRoom.error;

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1>WatchParty</h1>
        <p className={styles.subtitle}>
          Sincronizzazione cifrata end-to-end (HKDF-SHA256 + Ed25519) su tutte le 5 sorgenti SCENA.
        </p>
      </header>

      {mutationError ? (
        <div className={styles.errorInline} role="alert">
          {mutationError instanceof Error ? mutationError.message : 'Operazione WatchParty non riuscita.'}
        </div>
      ) : null}

      {isInRoom && state ? (
        <section className={`ft-card ${styles.activeCard}`}>
          <div className={styles.statusRow}>
            <div className={styles.statusBadges}>
              <span className={state.connected ? styles.badgeSuccess : styles.badgeWarning}>
                {state.connected ? 'Connesso' : 'Riconnessione in corso…'}
              </span>
              <span className={styles.badgePrimary}>{state.is_leader ? 'Leader' : 'Partecipante'}</span>
              <span className={styles.metaText}>
                Broker: {state.broker || 'auto'} ({state.transport || '-'}) · Offset: {state.clock_offset_sec}s
              </span>
            </div>

            <div className={styles.actionsRow}>
              {!state.connected ? (
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => reconnectRoom.mutate()}
                  disabled={reconnectRoom.isPending}
                >
                  <RefreshCw size={15} />
                  Riconnetti
                </button>
              ) : (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => requestSync.mutate()}
                  disabled={requestSync.isPending}
                >
                  <RefreshCw size={15} />
                  Sincronizza ora
                </button>
              )}

              {state.is_leader ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => {
                    const nick = state.peers.find((p) => p.is_leader)?.nick || nicknameDraft.trim() || 'Leader';
                    createRoom.mutate(nick);
                  }}
                  disabled={createRoom.isPending}
                >
                  <RefreshCw size={15} />
                  Cambia codice stanza
                </button>
              ) : null}

              <button
                type="button"
                className="sc-btn-destructive"
                onClick={() => leaveRoom.mutate()}
                disabled={leaveRoom.isPending}
              >
                <LogOut size={15} />
                Esci dalla stanza
              </button>
            </div>
          </div>

          {state.clock_skew_warning ? (
            <div className={styles.errorInline} role="alert">
              Controlla data e ora del PC
            </div>
          ) : null}
          {!state.is_leader && state.leader_disconnected ? (
            <div className={styles.errorInline} role="alert">
              Il leader si è disconnesso
            </div>
          ) : null}

          <div className={styles.field}>
            <span className={styles.label}>Codice invito completo (condividi con gli amici)</span>
            <div className={styles.inviteBox}>
              <span className={styles.inviteValue}>{state.invite_token}</span>
              <button type="button" className="sc-btn-primary" onClick={handleCopyInvite}>
                {copiedInvite ? <Check size={15} /> : <Copy size={15} />}
                {copiedInvite ? 'Copiato' : 'Copia invito'}
              </button>
              {state.is_leader ? (
                <button type="button" className="sc-btn-secondary" onClick={handleCopyLink}>
                  {copiedLink ? <Check size={15} /> : <Link2 size={15} />}
                  {copiedLink ? 'Link copiato' : 'Copia link'}
                </button>
              ) : null}
            </div>
          </div>

          {state.current_media?.source && state.current_media?.media_id ? (() => {
            const mediaCheck = checkWatchPartyMediaAccess(state.current_media, storeOverview);
            return (
              <div className={styles.field}>
                <span className={styles.label}>Contenuto attivo in stanza</span>
                <div className={styles.peerItem}>
                  <span className={styles.peerName}>
                    {state.current_media.title || state.current_media.media_id}
                    {mediaCheck.status !== 'ready' ? ` · (${mediaCheck.reason})` : ''}
                  </span>
                  {mediaCheck.status === 'ready' ? (
                    <button
                      type="button"
                      className="sc-btn-primary"
                      onClick={() => navigate(mediaCheck.playerUrl)}
                    >
                      <Play size={14} />
                      Apri nel Player
                    </button>
                  ) : mediaCheck.status === 'upgrade_core' ? (
                    <button
                      type="button"
                      className="sc-btn-primary"
                      onClick={() => navigate('/settings')}
                    >
                      Aggiorna SCENA
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="sc-btn-primary"
                      disabled={installModule.isPending}
                      onClick={async () => {
                        try {
                          await installModule.mutateAsync(mediaCheck.source);
                          navigate(mediaCheck.playerUrl);
                        } catch {
                          navigate('/store');
                        }
                      }}
                    >
                      <Download size={14} />
                      {installModule.isPending ? 'Installazione…' : `Installa ${mediaCheck.moduleName}`}
                    </button>
                  )}
                </div>
              </div>
            );
          })() : null}

          <div className={styles.field}>
            <span className={styles.label}>Partecipanti ({state.peers.length})</span>
            <ul className={styles.peersList}>
              {state.peers.map((peer, idx) => (
                <li key={`${peer.nick}-${idx}`} className={styles.peerItem}>
                  <span className={styles.peerName}>{peer.nick}</span>
                  <span className={styles.metaText}>{peer.is_leader ? 'Leader' : 'Partecipante'}</span>
                </li>
              ))}
            </ul>
          </div>

          <div className={styles.field}>
            <span className={styles.label}>
              <MessageSquare size={12} style={{ verticalAlign: '-2px', marginRight: 4 }} />
              Chat stanza cifrata E2E
            </span>
            <div className={styles.chatBox}>
              {(state.chat_messages || []).length === 0 ? (
                <p className={styles.metaText}>
                  Invia un messaggio per verificare subito la connessione con gli altri partecipanti.
                </p>
              ) : (
                (state.chat_messages || []).map((m) => (
                  <div key={m.id} className={styles.chatLine}>
                    <strong className={m.is_leader ? styles.chatNickLeader : styles.chatNick}>{m.nick}</strong>
                    <span>{m.text}</span>
                  </div>
                ))
              )}
            </div>
            <form className={styles.chatForm} onSubmit={handleSendChat}>
              <input
                type="text"
                className={`${styles.input} ${styles.chatInput}`}
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                placeholder="Scrivi nella chat WatchParty…"
                maxLength={500}
              />
              <button type="submit" className="sc-btn-primary" disabled={!state.connected || !chatInput.trim()}>
                <Send size={14} />
                Invia
              </button>
            </form>
            {sendChat.error ? (
              <p className={styles.errorInline} role="alert">
                {sendChat.error instanceof Error ? sendChat.error.message : 'Stai scrivendo troppo in fretta'}
              </p>
            ) : null}
          </div>
        </section>
      ) : (
        <div className={styles.grid}>
          <form className={`ft-card ${styles.card}`} onSubmit={handleCreate}>
            <h2>Crea stanza</h2>
            <p className={styles.subtitle}>
              Genera un codice invito monouso con chiave Ed25519 del Leader. Ogni cambio contenuto o seek viene sincronizzato automaticamente.
            </p>
            <label className={styles.field}>
              <span className={styles.label}>Il tuo nickname</span>
              <input
                type="text"
                className={styles.input}
                value={nicknameDraft}
                onChange={(e) => setNicknameDraft(e.target.value)}
                maxLength={32}
                placeholder="Es. Marco"
              />
            </label>
            <button type="submit" className="sc-btn-primary" disabled={createRoom.isPending}>
              <Users size={15} />
              {createRoom.isPending ? 'Connessione al broker…' : 'Crea stanza'}
            </button>
          </form>

          <form className={`ft-card ${styles.card}`} onSubmit={handleJoin}>
            <h2>Entra in stanza</h2>
            <p className={styles.subtitle}>
              Incolla il codice invito completo ricevuto dal Leader (`SCN-XXXX-...&lt;pubkey&gt;`).
            </p>
            <label className={styles.field}>
              <span className={styles.label}>Codice invito</span>
              <input
                type="text"
                className={styles.input}
                value={inviteDraft}
                onChange={(e) => setInviteDraft(e.target.value)}
                placeholder="SCN-XXXX-XXXX-XXXX-XXXX.PUBKEY"
                required
              />
            </label>
            <label className={styles.field}>
              <span className={styles.label}>Il tuo nickname</span>
              <input
                type="text"
                className={styles.input}
                value={nicknameDraft}
                onChange={(e) => setNicknameDraft(e.target.value)}
                maxLength={32}
                placeholder="Es. Giulia"
              />
            </label>
            <button type="submit" className="sc-btn-primary" disabled={joinRoom.isPending || !inviteDraft.trim()}>
              {joinRoom.isPending ? 'Accesso in corso…' : 'Entra in stanza'}
            </button>
          </form>
        </div>
      )}
    </div>
  );
}
