import { type FormEvent, useEffect, useRef, useState } from 'react';
import { Check, Copy, Download, Link2, LogOut, MessageSquare, Play, RefreshCw, Send, Users } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useSettings, useSettingsMutations } from '@/modules/settings';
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
  const { updateSettings } = useSettingsMutations();
  const lastSavedNickRef = useRef<string>('');
  const { data: storeOverview } = useStoreOverview();
  const { installModule } = useStoreActions();
  const { createRoom, joinRoom, leaveRoom, reconnectRoom, requestSync, sendChat, approveKnock, rejectKnock, regenerateShortCode } = useWatchPartyActions();

  const nicknameDraft = useWatchPartyUiStore((s) => s.nicknameDraft);
  const inviteDraft = useWatchPartyUiStore((s) => s.inviteDraft);
  const copiedInvite = useWatchPartyUiStore((s) => s.copiedInvite);
  const setNicknameDraft = useWatchPartyUiStore((s) => s.setNicknameDraft);
  const setInviteDraft = useWatchPartyUiStore((s) => s.setInviteDraft);
  const setCopiedInvite = useWatchPartyUiStore((s) => s.setCopiedInvite);
  const [chatInput, setChatInput] = useState('');
  const [copiedLink, setCopiedLink] = useState(false);
  const [roomMode, setRoomMode] = useState<'open' | 'private'>('open');

  const isInRoom = Boolean(state && state.room_code && state.status !== 'disconnected');
  const savedNick = String(settingsData?.settings?.watch_party_nickname || '').trim();

  // Sincronizza automaticamente il nickname salvato dalle Impostazioni al menu WatchParty
  useEffect(() => {
    if (!savedNick) return;
    if (savedNick !== lastSavedNickRef.current) {
      lastSavedNickRef.current = savedNick;
      setNicknameDraft(savedNick);
    }
  }, [savedNick, setNicknameDraft]);

  const persistNicknameIfChanged = (rawNick: string) => {
    const clean = rawNick.trim().slice(0, 32);
    if (!clean) return;
    if (clean !== lastSavedNickRef.current) {
      lastSavedNickRef.current = clean;
      updateSettings.mutate({ watch_party_nickname: clean });
    }
  };

  const handleSendChat = (e: FormEvent) => {
    e.preventDefault();
    const txt = chatInput.trim();
    if (!txt) return;
    sendChat.mutate(txt);
    setChatInput('');
  };

  const handleCreate = (e: FormEvent) => {
    e.preventDefault();
    const nick = nicknameDraft.trim() || savedNick || 'Leader';
    persistNicknameIfChanged(nick);
    createRoom.mutate({ nickname: nick, roomMode });
  };

  const handleJoin = (e: FormEvent) => {
    e.preventDefault();
    if (!inviteDraft.trim()) return;
    const nick = nicknameDraft.trim() || savedNick || 'Partecipante';
    persistNicknameIfChanged(nick);
    joinRoom.mutate({
      invite: inviteDraft.trim(),
      nickname: nick,
    });
  };

  const handleCopyInvite = async () => {
    const codeToCopy = state?.short_code || '';
    if (!codeToCopy) return;
    if (window.scena?.copyText) {
      await window.scena.copyText(codeToCopy);
    } else if (navigator.clipboard) {
      await navigator.clipboard.writeText(codeToCopy);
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
                    createRoom.mutate({ nickname: nick, roomMode: state.room_mode || roomMode });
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
            <span className={styles.label}>
              {state.short_code
                ? `Codice stanza (${state.room_mode === 'private' ? 'Privata · Knock-Knock' : 'Aperta'} · valido 10 min)`
                : 'Stanza WatchParty cifrata E2E'}
            </span>
            <div className={styles.inviteBox}>
              <span
                className={styles.inviteValue}
                style={{
                  fontSize: state.short_code ? 22 : undefined,
                  fontWeight: 700,
                  letterSpacing: state.short_code ? '0.18em' : undefined,
                }}
              >
                {state.short_code
                  ? `${state.short_code.slice(0, 3)} ${state.short_code.slice(3)}`
                  : 'Connesso tramite invito'}
              </span>
              {state.short_code ? (
                <button type="button" className="sc-btn-primary" onClick={handleCopyInvite}>
                  {copiedInvite ? <Check size={15} /> : <Copy size={15} />}
                  {copiedInvite ? 'Copiato' : 'Copia codice'}
                </button>
              ) : null}
              {state.is_leader ? (
                <>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    disabled={regenerateShortCode.isPending}
                    onClick={() => regenerateShortCode.mutate()}
                    title="Genera un nuovo codice a 6 cifre valido altri 10 minuti senza chiudere la stanza"
                  >
                    <RefreshCw size={15} />
                    Rigenera
                  </button>
                  <button type="button" className="sc-btn-secondary" onClick={handleCopyLink}>
                    {copiedLink ? <Check size={15} /> : <Link2 size={15} />}
                    {copiedLink ? 'Link copiato' : 'Copia link'}
                  </button>
                </>
              ) : null}
            </div>
          </div>

          {state.is_leader && state.pending_knocks && state.pending_knocks.length > 0 ? (
            <div className={styles.field}>
              <span className={styles.label}>Richieste di ingresso (Knock-Knock)</span>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {state.pending_knocks.map((k) => (
                  <div key={k.id} className={styles.peerItem} style={{ justifyContent: 'space-between' }}>
                    <span className={styles.peerName}>
                      <strong>{k.nick}</strong> vuole entrare nella stanza
                    </span>
                    <div style={{ display: 'flex', gap: 8 }}>
                      <button
                        type="button"
                        className="sc-btn-primary"
                        disabled={approveKnock.isPending}
                        onClick={() => approveKnock.mutate(k.id)}
                      >
                        Accetta
                      </button>
                      <button
                        type="button"
                        className="sc-btn-secondary"
                        disabled={rejectKnock.isPending}
                        onClick={() => rejectKnock.mutate(k.id)}
                      >
                        Rifiuta
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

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
                onBlur={(e) => persistNicknameIfChanged(e.target.value)}
                maxLength={32}
                placeholder="Es. Marco"
              />
            </label>
            <div className={styles.field}>
              <span className={styles.label}>Modalità accesso stanza</span>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className={roomMode === 'open' ? 'sc-btn-primary' : 'sc-btn-secondary'}
                  onClick={() => setRoomMode('open')}
                >
                  Aperta (accesso con codice)
                </button>
                <button
                  type="button"
                  className={roomMode === 'private' ? 'sc-btn-primary' : 'sc-btn-secondary'}
                  onClick={() => setRoomMode('private')}
                >
                  Privata (Knock-Knock)
                </button>
              </div>
            </div>
            <button type="submit" className="sc-btn-primary" disabled={createRoom.isPending}>
              <Users size={15} />
              {createRoom.isPending ? 'Connessione al broker…' : 'Crea stanza'}
            </button>
          </form>

          <form className={`ft-card ${styles.card}`} onSubmit={handleJoin}>
            <h2>Entra in stanza</h2>
            <p className={styles.subtitle}>
              Inserisci il codice a 6 cifre del Leader oppure incolla un link invito completo.
            </p>
            <label className={styles.field}>
              <span className={styles.label}>Codice stanza (6 cifre) o link invito</span>
              <input
                type="text"
                className={styles.input}
                value={inviteDraft}
                onChange={(e) => setInviteDraft(e.target.value)}
                placeholder="Es. 482 917 oppure link invito"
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
                onBlur={(e) => persistNicknameIfChanged(e.target.value)}
                maxLength={32}
                placeholder="Es. Giulia"
              />
            </label>
            <button type="submit" className="sc-btn-primary" disabled={joinRoom.isPending || !inviteDraft.trim()}>
              {joinRoom.isPending ? 'Connessione / attesa approvazione…' : 'Entra in stanza'}
            </button>
          </form>
        </div>
      )}
    </div>
  );
}
