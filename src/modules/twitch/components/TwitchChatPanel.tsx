import { type FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  ChevronDown,
  ChevronUp,
  Coins,
  Flame,
  Gift,
  Pin,
  RefreshCw,
  Settings,
  Smile,
  Sparkles,
  X,
} from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  ITwitchChannelPoints,
  ITwitchChannelReward,
  ITwitchChatMessage,
  ITwitchEmoteCatalog,
  ITwitchLiveExtras,
  ITwixySettings,
} from '@/shared/types/scena.types';
import styles from './TwitchChatPanel.module.css';

interface ITwitchChatPanelProps {
  channel: string;
  onOpenSettings?: () => void;
  embedded?: boolean;
}

function fmtMmSs(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
}

function fmtTime(ts: number): string {
  try {
    const d = new Date(ts * 1000);
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  } catch {
    return '';
  }
}

export function TwitchChatPanel({ channel, onOpenSettings, embedded = false }: ITwitchChatPanelProps) {
  const cleanChannel = channel.trim().toLowerCase();
  const [messages, setMessages] = useState<ITwitchChatMessage[]>([]);
  const [connected, setConnected] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [input, setInput] = useState('');
  const [sendErr, setSendErr] = useState('');
  const [sending, setSending] = useState(false);

  const [extras, setExtras] = useState<ITwitchLiveExtras | null>(null);
  const [hypeCollapsed, setHypeCollapsed] = useState(false);
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(() => new Set());
  const [pinIndex, setPinIndex] = useState(0);
  const [hypeRemSec, setHypeRemSec] = useState(0);

  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerTab, setPickerTab] = useState<'channel' | 'global' | 'emoji'>('channel');
  const [pointsData, setPointsData] = useState<ITwitchChannelPoints | null>(null);
  const [pointsOpen, setPointsOpen] = useState(false);
  const [pointsBusyId, setPointsBusyId] = useState('');
  const [pointsNotice, setPointsNotice] = useState('');
  const [rewardInputTarget, setRewardInputTarget] = useState<ITwitchChannelReward | null>(null);
  const [rewardInputText, setRewardInputText] = useState('');
  const [pickerSearch, setPickerSearch] = useState('');
  const [emoteCatalog, setEmoteCatalog] = useState<ITwitchEmoteCatalog | null>(null);
  const [twixySettings, setTwixySettings] = useState<ITwixySettings | null>(null);

  const [autoScroll, setAutoScroll] = useState(true);
  const listRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  // Carica impostazioni Twixy e catalogo emote
  useEffect(() => {
    if (!cleanChannel) return;
    let alive = true;
    scenaClient.getTwixySettings().then((r) => {
      if (alive) setTwixySettings(r.settings);
    }).catch(() => {});
    scenaClient.getTwitchEmotes(cleanChannel).then((r) => {
      if (alive) setEmoteCatalog(r);
    }).catch(() => {});
    return () => {
      alive = false;
    };
  }, [cleanChannel]);

  // Connessione SSE IRC chat live
  useEffect(() => {
    if (!cleanChannel) return;
    setMessages([]);
    setConnected(false);
    setSendErr('');
    const unsub = scenaClient.subscribeTwitchChat(cleanChannel, (frame) => {
      if (frame.type === 'init') {
        setMessages(frame.history || []);
        if (frame.status) {
          setConnected(Boolean(frame.status.connected));
          setAuthenticated(Boolean(frame.status.authenticated));
        }
      } else if (frame.type === 'status' && frame.data) {
        setConnected(Boolean(frame.data.connected));
        setAuthenticated(Boolean(frame.data.authenticated));
      } else if (frame.type === 'message' && frame.data) {
        setMessages((prev) => {
          const next = [...prev, frame.data as ITwitchChatMessage];
          return next.length > 180 ? next.slice(-140) : next;
        });
      }
    });
    return unsub;
  }, [cleanChannel]);

  // Polling Hype Train, Sondaggi, Pronostici e Messaggi Fissati ogni 10s
  useEffect(() => {
    if (!cleanChannel) return;
    let alive = true;
    const load = () => {
      scenaClient
        .getTwitchLiveExtras(cleanChannel)
        .then((res) => {
          if (!alive) return;
          setExtras(res);
          setHypeRemSec(res.hype_train?.remaining_seconds || 0);
        })
        .catch(() => {});
    };
    load();
    const timer = window.setInterval(load, 10_000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [cleanChannel]);

  // Countdown 1s per Hype Train
  useEffect(() => {
    if (hypeRemSec <= 0) return;
    const t = window.setInterval(() => {
      setHypeRemSec((s) => (s > 0 ? s - 1 : 0));
    }, 1000);
    return () => window.clearInterval(t);
  }, [hypeRemSec > 0]);

  // Auto-scroll chat
  useEffect(() => {
    if (!autoScroll || !listRef.current) return;
    listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [messages, autoScroll]);

  const handleScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    setAutoScroll(atBottom);
  };

  const loadChannelPoints = () => {
    if (!cleanChannel) return;
    scenaClient
      .getTwitchChannelPoints(cleanChannel)
      .then((res) => setPointsData(res))
      .catch(() => {});
  };

  useEffect(() => {
    if (!cleanChannel) return;
    setPointsData(null);
    setPointsOpen(false);
    setPointsNotice('');
    setRewardInputTarget(null);
    setRewardInputText('');
    loadChannelPoints();
    const timer = window.setInterval(loadChannelPoints, 30_000);
    return () => window.clearInterval(timer);
  }, [cleanChannel]);

  const handleClaimBonus = async () => {
    if (!pointsData?.channel_id || !pointsData?.claim_id) return;
    setPointsBusyId('__bonus__');
    setPointsNotice('');
    try {
      const res = await scenaClient.claimTwitchPointsBonus(pointsData.channel_id, pointsData.claim_id);
      setPointsData((prev) =>
        prev ? { ...prev, claim_id: '', balance: prev.balance + (res.bonus || 50) } : prev
      );
      setPointsNotice(`+${res.bonus || 50} ${pointsData.points_name} riscattati!`);
    } catch (err) {
      setPointsNotice(err instanceof Error ? err.message : 'Errore riscatto bonus.');
    } finally {
      setPointsBusyId('');
    }
  };

  const handleRedeemReward = async (rw: ITwitchChannelReward, textInput = '') => {
    if (!pointsData?.channel_id) return;
    if (rw.is_user_input_required && !textInput.trim()) {
      setRewardInputTarget(rw);
      setRewardInputText('');
      return;
    }
    setPointsBusyId(rw.id);
    setPointsNotice('');
    try {
      await scenaClient.redeemTwitchReward({
        channel_id: pointsData.channel_id,
        reward_id: rw.id,
        title: rw.title,
        cost: rw.cost,
        text_input: textInput.trim() || undefined,
      });
      setPointsData((prev) =>
        prev ? { ...prev, balance: Math.max(0, prev.balance - rw.cost) } : prev
      );
      setRewardInputTarget(null);
      setRewardInputText('');
      setPointsNotice(`Ricompensa «${rw.title}» riscattata!`);
    } catch (err) {
      setPointsNotice(err instanceof Error ? err.message : 'Riscatto non riuscito.');
    } finally {
      setPointsBusyId('');
    }
  };

  const handleSend = async (e: FormEvent) => {
    e.preventDefault();
    const txt = input.trim();
    if (!txt || sending) return;
    setSendErr('');
    setSending(true);
    try {
      await scenaClient.sendTwitchChatMessage(cleanChannel, txt);
      setInput('');
      setPickerOpen(false);
    } catch (err) {
      setSendErr(err instanceof Error ? err.message : 'Impossibile inviare il messaggio.');
    } finally {
      setSending(false);
    }
  };

  const insertToken = (tok: string) => {
    setInput((prev) => {
      const sep = prev && !prev.endsWith(' ') ? ' ' : '';
      return `${prev}${sep}${tok} `;
    });
    inputRef.current?.focus();
  };

  const dismiss = (id: string) => {
    setDismissedIds((prev) => {
      const next = new Set(prev);
      next.add(id);
      return next;
    });
  };

  const restoreAllBanners = () => setDismissedIds(new Set());

  const hype = extras?.hype_train && hypeRemSec > 0 && !dismissedIds.has(`hype:${extras.hype_train.id}`)
    ? extras.hype_train
    : null;

  const visiblePins = (extras?.pinned_messages || []).filter((p) => !dismissedIds.has(`pin:${p.id}`));
  const activePin = visiblePins.length > 0 ? visiblePins[pinIndex % visiblePins.length] : null;

  const poll = extras?.active_poll && !dismissedIds.has(`poll:${extras.active_poll.id}`)
    ? extras.active_poll
    : null;

  const pred = extras?.active_prediction && !dismissedIds.has(`pred:${extras.active_prediction.id}`)
    ? extras.active_prediction
    : null;

  const hasDismissedActive =
    (extras?.hype_train && hypeRemSec > 0 && dismissedIds.has(`hype:${extras.hype_train.id}`)) ||
    (extras?.pinned_messages || []).some((p) => dismissedIds.has(`pin:${p.id}`)) ||
    (extras?.active_poll && dismissedIds.has(`poll:${extras.active_poll.id}`)) ||
    (extras?.active_prediction && dismissedIds.has(`pred:${extras.active_prediction.id}`));

  const filteredPickerEmotes = useMemo(() => {
    const q = pickerSearch.trim().toLowerCase();
    const list =
      pickerTab === 'channel'
        ? emoteCatalog?.channel_emotes || []
        : emoteCatalog?.global_emotes || [];
    if (!q) return list;
    return list.filter((e) => e.name.toLowerCase().includes(q));
  }, [emoteCatalog, pickerTab, pickerSearch]);

  const showBadges = twixySettings?.chat_show_badges ?? true;
  const showTs = twixySettings?.chat_show_timestamps ?? false;
  const fontSize = twixySettings?.chat_font_size ?? 13;

  return (
    <aside className={`${styles.panel} ${embedded ? styles.panelEmbedded : ''}`} aria-label={`Chat live di ${cleanChannel}`}>
      <header className={`${styles.header} ${embedded ? styles.headerTwixy : ''}`}>
        <div className={styles.headerLeft}>
          {!embedded ? <span className={`${styles.dot} ${connected ? styles.dotOn : ''}`} /> : null}
          <strong className={styles.title}>Chat</strong>
          <span className={styles.channelSub}>{cleanChannel}</span>
        </div>
        <div className={styles.headerActions}>
          {hasDismissedActive ? (
            <button
              type="button"
              className={styles.restorePillBtn}
              onClick={restoreAllBanners}
              title="Mostra nuovamente gli avvisi chiusi (Messaggi fissati, Sondaggi, Bet, Treni)"
            >
              <Pin size={11} />
              <span>Mostra</span>
            </button>
          ) : null}
          <button
            type="button"
            className={styles.clearBtn}
            onClick={() => setMessages([])}
            title="Pulisci i messaggi della chat"
          >
            Pulisci
          </button>
          {!embedded && onOpenSettings ? (
            <button type="button" className={styles.iconBtn} onClick={onOpenSettings} title="Impostazioni Twixy">
              <Settings size={14} />
            </button>
          ) : null}
        </div>
      </header>

      {/* Banner Hype Train / Treno del Tesoro / Golden Kappa */}
      {hype ? (
        <div
          className={`${styles.banner} ${
            hype.kind === 'treasure'
              ? styles.bannerTreasure
              : hype.kind === 'golden'
                ? styles.bannerGolden
                : styles.bannerHype
          }`}
        >
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Flame size={12} />
              {hype.kind === 'treasure'
                ? 'Treno del Tesoro'
                : hype.kind === 'golden'
                  ? 'Golden Kappa'
                  : 'Hype Train'}
            </span>
            <span className={styles.lvlPill}>LVL {hype.level}</span>
            <span className={`${styles.timerText} tabular-nums`}>{fmtMmSs(hypeRemSec)}</span>
            <div className={styles.bannerBtns}>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => setHypeCollapsed((v) => !v)}
                aria-label={hypeCollapsed ? 'Espandi treno' : 'Comprimi treno'}
              >
                {hypeCollapsed ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
              </button>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => dismiss(`hype:${hype.id}`)}
                aria-label="Chiudi banner treno"
              >
                <X size={13} />
              </button>
            </div>
          </div>
          {!hypeCollapsed ? (
            <div className={styles.bannerBody}>
              <div className={styles.progressRow}>
                <div className={styles.progressTrack}>
                  <div className={styles.progressFill} style={{ width: `${hype.pct}%` }} />
                </div>
                <span className="tabular-nums">{hype.pct}%</span>
              </div>
              <div className={styles.hypeMeta}>
                {hype.conductor ? (
                  <span className={styles.conductorRow}>
                    {hype.conductor.avatar_url ? (
                      <img className={styles.miniAvatar} src={hype.conductor.avatar_url} alt="" />
                    ) : null}
                    Conduttore: <strong>{hype.conductor.name}</strong>
                  </span>
                ) : (
                  <span>Totale: {hype.total}</span>
                )}
                {hype.reward_emote_urls.length > 0 ? (
                  <span className={styles.rewardRow}>
                    {hype.reward_emote_urls.map((u) => (
                      <img key={u} className={styles.emoteImg} src={u} alt="Premio" />
                    ))}
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Banner Messaggio Fissato */}
      {activePin ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Pin size={11} />
              Fissato
            </span>
            <strong
              className={styles.pinSender}
              style={activePin.sender_color ? { color: activePin.sender_color } : undefined}
            >
              {activePin.sender_name}
            </strong>
            <div className={styles.bannerBtns}>
              {visiblePins.length > 1 ? (
                <button
                  type="button"
                  className={styles.tinyBtn}
                  onClick={() => setPinIndex((i) => i + 1)}
                >
                  {(pinIndex % visiblePins.length) + 1}/{visiblePins.length}
                </button>
              ) : null}
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => dismiss(`pin:${activePin.id}`)}
                aria-label="Chiudi messaggio fissato"
              >
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pinText}>
            {activePin.fragments.length > 0
              ? activePin.fragments.map((f, i) =>
                  f.emote_url ? (
                    <img key={i} className={styles.emoteImg} src={f.emote_url} alt={f.text} title={f.text} />
                  ) : (
                    <span key={i}>{f.text}</span>
                  )
                )
              : activePin.text}
          </p>
          {activePin.pinned_by ? <span className={styles.dimNote}>Fissato da {activePin.pinned_by}</span> : null}
        </div>
      ) : null}

      {/* Banner Sondaggio */}
      {poll ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <BarChart3 size={11} />
              {poll.status === 'COMPLETED' ? 'Sondaggio concluso' : 'Sondaggio'}
            </span>
            <span className={`${styles.dimNote} tabular-nums`}>{poll.total_voters} voti</span>
            <div className={styles.bannerBtns}>
              <button type="button" className={styles.iconBtn} onClick={() => dismiss(`poll:${poll.id}`)}>
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pollTitle}>{poll.title}</p>
          <div className={styles.pollChoices}>
            {poll.choices.map((c) => (
              <div key={c.id} className={styles.pollChoice}>
                <div className={styles.pollChoiceTop}>
                  <span>{c.title}</span>
                  <span className="tabular-nums">{c.pct}%</span>
                </div>
                <div className={styles.progressTrack}>
                  <div className={styles.progressFill} style={{ width: `${c.pct}%` }} />
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* Banner Pronostico (Bet) */}
      {pred ? (
        <div className={styles.banner}>
          <div className={styles.bannerHeader}>
            <span className={styles.bannerBadge}>
              <Sparkles size={11} />
              Pronostico
            </span>
            <span className={styles.dimNote}>{pred.status}</span>
            <div className={styles.bannerBtns}>
              <button type="button" className={styles.iconBtn} onClick={() => dismiss(`pred:${pred.id}`)}>
                <X size={13} />
              </button>
            </div>
          </div>
          <p className={styles.pollTitle}>{pred.title}</p>
          <div className={styles.pollChoices}>
            {pred.outcomes.map((o) => {
              const won = pred.winning_outcome_id && pred.winning_outcome_id === o.id;
              return (
                <div key={o.id} className={`${styles.pollChoice} ${won ? styles.predWinner : ''}`}>
                  <div className={styles.pollChoiceTop}>
                    <span>{won ? `🏆 ${o.title}` : o.title}</span>
                    <span className="tabular-nums">{o.pct}%</span>
                  </div>
                  <div className={styles.progressTrack}>
                    <div
                      className={styles.progressFill}
                      style={{
                        width: `${o.pct}%`,
                        backgroundColor: o.color === 'PINK' ? '#ec4899' : '#3b82f6',
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}

      {/* Feed Messaggi Chat */}
      <div
        ref={listRef}
        className={styles.messages}
        style={{ fontSize: `${fontSize}px` }}
        onScroll={handleScroll}
      >
        {messages.map((m) => (
          <div
            key={m.id}
            className={`${styles.msgRow} ${m.is_system ? styles.msgSystem : ''} ${m.is_first_msg ? styles.msgFirst : ''}`}
          >
            {m.reply_to_user ? (
              <div className={styles.replyHint}>↳ In risposta a @{m.reply_to_user}: {m.reply_to_text}</div>
            ) : null}
            <div className={styles.msgLine}>
              {showTs ? <span className={styles.ts}>{fmtTime(m.ts)}</span> : null}
              {showBadges && m.badges?.length > 0 ? (
                <span className={styles.badges}>
                  {m.badges.map((b, i) => (
                    <img key={`${b.id}-${i}`} className={styles.badgeImg} src={b.url} alt={b.title} title={b.title} />
                  ))}
                </span>
              ) : null}
              <strong className={styles.user} style={m.color ? { color: m.color } : undefined}>
                {m.user}
              </strong>
              <span className={styles.colon}>{m.is_action ? ' ' : ': '}</span>
              <span className={m.is_action ? styles.actionText : styles.msgText}>
                {(m.segments || []).map((seg, idx) =>
                  seg.type === 'emote' && seg.url ? (
                    <img
                      key={idx}
                      className={styles.emoteImg}
                      src={seg.url}
                      alt={seg.text}
                      title={`${seg.text} (${seg.source || 'Emote'})`}
                      loading="lazy"
                    />
                  ) : (
                    <span key={idx}>{seg.text}</span>
                  )
                )}
              </span>
            </div>
          </div>
        ))}
      </div>

      {!autoScroll ? (
        <button
          type="button"
          className={styles.resumeScrollBtn}
          onClick={() => {
            setAutoScroll(true);
            if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
          }}
        >
          Riprendi scorrimento chat ↓
        </button>
      ) : null}

      {/* Popover Emote & Emoji Picker */}
      {pickerOpen ? (
        <div className={styles.pickerPopover}>
          <div className={styles.pickerTabs}>
            {(['channel', 'global', 'emoji'] as const).map((t) => (
              <button
                key={t}
                type="button"
                className={`${styles.pickerTabBtn} ${pickerTab === t ? styles.pickerTabBtnActive : ''}`}
                onClick={() => setPickerTab(t)}
              >
                {t === 'channel'
                  ? `Canale (${emoteCatalog?.channel_emotes.length || 0})`
                  : t === 'global'
                    ? 'Globali'
                    : 'Emoji'}
              </button>
            ))}
            <button type="button" className={styles.iconBtn} onClick={() => setPickerOpen(false)}>
              <X size={13} />
            </button>
          </div>
          {pickerTab !== 'emoji' ? (
            <input
              type="search"
              className={styles.pickerSearch}
              value={pickerSearch}
              onChange={(e) => setPickerSearch(e.target.value)}
              placeholder="Filtra emote (7TV, BTTV, FFZ, Twitch)…"
            />
          ) : null}
          <div className={styles.pickerGrid}>
            {pickerTab === 'emoji' ? (
              (emoteCatalog?.emojis || []).map((em, i) => (
                <button
                  key={`${em}-${i}`}
                  type="button"
                  className={styles.emojiBtn}
                  onClick={() => insertToken(em)}
                >
                  {em}
                </button>
              ))
            ) : filteredPickerEmotes.length === 0 ? (
              <span className={styles.dimNote}>Nessuna emote trovata.</span>
            ) : (
              filteredPickerEmotes.slice(0, 120).map((em) => (
                <button
                  key={`${em.source}-${em.name}`}
                  type="button"
                  className={styles.emotePickBtn}
                  onClick={() => insertToken(em.name)}
                  title={`${em.name} (${em.source})`}
                >
                  <img className={styles.emotePickImg} src={em.url} alt={em.name} loading="lazy" />
                </button>
              ))
            )}
          </div>
        </div>
      ) : null}

      {/* Composer invio messaggi */}
      <form className={styles.composer} onSubmit={handleSend}>
        {sendErr ? <p className={styles.sendErr}>{sendErr}</p> : null}
        <div className={styles.composerRow}>
          <input
            ref={inputRef}
            type="text"
            className={styles.chatInput}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={authenticated ? 'Scrivi in chat...' : 'Accedi con Twitch per scrivere...'}
            maxLength={500}
            disabled={sending}
          />
          <button
            type="button"
            className={`${styles.iconBtn} ${pickerOpen ? styles.iconBtnActive : ''}`}
            onClick={() => setPickerOpen((v) => !v)}
            title="Emote & Emoji (Twitch, 7TV, BTTV, FFZ)"
            aria-label="Apri selettore emote ed emoji"
          >
            <Smile size={16} />
          </button>
          <button
            type="submit"
            className={styles.sendTextBtn}
            disabled={sending || !input.trim()}
            aria-label="Invia messaggio"
          >
            Invia
          </button>
        </div>
      </form>

      {/* Popover Punti Canale & Ricompense */}
      {pointsOpen ? (
        <div className={styles.pointsPopover} role="dialog" aria-label="Punti Canale e Ricompense">
          <div className={styles.pointsPopHeader}>
            <div className={styles.pointsPopTitleRow}>
              <Coins size={14} className={styles.pointsIcon} />
              <strong>
                {pointsData?.authenticated
                  ? `${pointsData.balance.toLocaleString('it-IT')} ${pointsData.points_name}`
                  : 'Punti Canale'}
              </strong>
            </div>
            <div className={styles.pointsPopActions}>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={loadChannelPoints}
                title="Aggiorna punti e ricompense"
              >
                <RefreshCw size={12} />
              </button>
              <button
                type="button"
                className={styles.iconBtn}
                onClick={() => setPointsOpen(false)}
                aria-label="Chiudi Punti Canale"
              >
                <X size={13} />
              </button>
            </div>
          </div>

          {pointsNotice ? <p className={styles.pointsNotice}>{pointsNotice}</p> : null}

          {pointsData?.claim_id ? (
            <button
              type="button"
              className={styles.bonusClaimBtn}
              disabled={pointsBusyId === '__bonus__'}
              onClick={() => void handleClaimBonus()}
            >
              <Gift size={13} />
              <span>{pointsBusyId === '__bonus__' ? 'Riscatto bonus…' : 'Riscatta cassa bonus (+50)'}</span>
            </button>
          ) : null}

          {!pointsData?.authenticated ? (
            <p className={styles.dimNote} style={{ padding: '8px 4px' }}>
              Accedi con il tuo account Twitch per vedere il saldo e riscattare le ricompense del canale.
            </p>
          ) : rewardInputTarget ? (
            <form
              className={styles.rewardInputForm}
              onSubmit={(e) => {
                e.preventDefault();
                void handleRedeemReward(rewardInputTarget, rewardInputText);
              }}
            >
              <strong style={{ fontSize: 12 }}>{rewardInputTarget.title}</strong>
              {rewardInputTarget.prompt ? <span className={styles.dimNote}>{rewardInputTarget.prompt}</span> : null}
              <input
                type="text"
                className={styles.chatInput}
                value={rewardInputText}
                onChange={(e) => setRewardInputText(e.target.value)}
                placeholder="Inserisci il testo richiesto…"
                maxLength={500}
                autoFocus
              />
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
                <button
                  type="button"
                  className={styles.clearBtn}
                  onClick={() => setRewardInputTarget(null)}
                >
                  Annulla
                </button>
                <button
                  type="submit"
                  className={styles.sendTextBtn}
                  disabled={!rewardInputText.trim() || pointsBusyId === rewardInputTarget.id}
                >
                  Riscatta ({rewardInputTarget.cost.toLocaleString('it-IT')})
                </button>
              </div>
            </form>
          ) : (pointsData.rewards || []).length === 0 ? (
            <p className={styles.dimNote} style={{ padding: '8px 4px' }}>
              Nessuna ricompensa personalizzata attiva su questo canale.
            </p>
          ) : (
            <div className={styles.rewardsList}>
              {pointsData.rewards.map((rw) => {
                const canAfford = pointsData.balance >= rw.cost;
                const disabled = !canAfford || rw.is_paused || !rw.is_in_stock || pointsBusyId === rw.id;
                return (
                  <div key={rw.id} className={styles.rewardRow}>
                    <div
                      className={styles.rewardCostBadge}
                      style={{ backgroundColor: rw.background_color || '#7c3aed' }}
                    >
                      {rw.image_url ? <img src={rw.image_url} alt="" className={styles.rewardIcon} /> : null}
                      <span>{rw.cost.toLocaleString('it-IT')}</span>
                    </div>
                    <div className={styles.rewardMeta}>
                      <span className={styles.rewardTitle}>{rw.title}</span>
                      {rw.prompt ? <span className={styles.rewardPrompt}>{rw.prompt}</span> : null}
                    </div>
                    <button
                      type="button"
                      className={styles.rewardRedeemBtn}
                      disabled={disabled}
                      onClick={() => void handleRedeemReward(rw)}
                      title={
                        rw.is_paused
                          ? 'Ricompensa in pausa'
                          : !rw.is_in_stock
                            ? 'Esaurita'
                            : !canAfford
                              ? 'Punti insufficienti'
                              : `Riscatta per ${rw.cost.toLocaleString('it-IT')} punti`
                      }
                    >
                      {pointsBusyId === rw.id ? '…' : 'Riscatta'}
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {/* Barra Punti Canale in fondo (stile Twixy) */}
      <div className={styles.pointsBarWrap}>
        <button
          type="button"
          className={`${styles.pointsBarBtn} ${pointsOpen ? styles.pointsBarBtnActive : ''}`}
          onClick={() => {
            setPickerOpen(false);
            setPointsOpen((v) => !v);
          }}
          title="Apri Punti Canale e Ricompense"
        >
          <Coins size={13} className={styles.pointsIcon} />
          <span>
            {pointsData?.authenticated
              ? `${pointsData.balance.toLocaleString('it-IT')} ${pointsData.points_name}${
                  pointsData.rewards.length > 0 ? ` · ${pointsData.rewards.length} Ricompense` : ''
                }`
              : 'Punti Canale'}
          </span>
        </button>
        {pointsData?.claim_id ? (
          <button
            type="button"
            className={styles.pointsBonusPill}
            disabled={pointsBusyId === '__bonus__'}
            onClick={() => void handleClaimBonus()}
            title="Riscatta cassa bonus (+50 Punti Canale)"
          >
            <Gift size={12} />
            <span>+50</span>
          </button>
        ) : null}
      </div>
    </aside>
  );
}
