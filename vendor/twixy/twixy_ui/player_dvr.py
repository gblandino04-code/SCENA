"""Gestione Live DVR locale, accumulatore seek multi-click, controlli playback e chiusura processi MPV."""

import os
import sys
import tkinter as tk
import customtkinter as ctk

from . import _state
from .anim import animate_toplevel_pop_in, animate_toplevel_pop_out, cancel_widget_anim
from .theme import (
    THEME,
    _confirm_external_link,
    _format_viewers_compact,
)

_DECK_TOP_LEFT_VOD = (("badge_live_lbl", (0, 3)), ("seek_back_btn", (0, 2)), ("play_btn", (0, 2)), ("seek_fwd_btn", (0, 6)))
_DECK_TOP_LEFT_LIVE = (("badge_live_lbl", (0, 3)), ("play_btn", (0, 4)), ("open_live_vod_btn", (0, 6)))
_DECK_TOP_LEFT = _DECK_TOP_LEFT_VOD
_DECK_TOP_RIGHT = (("deck_vol_box", (2, 0)), ("time_lbl", (4, 6)))
_DECK_BOTTOM_LEFT = (
    ("deck_chat_btn", (0, 6)),
    ("deck_theater_btn", (0, 6)),
    ("deck_multiview_btn", (0, 6)),
    ("deck_pip_btn", (0, 6)),
    ("clip_btn", (0, 6)),
    ("watch_party_btn", (0, 6)),
)
_DECK_BOTTOM_RIGHT = (
    ("deck_fs_btn", (2, 0)),
    ("quality_menu", (6, 0)),
    ("gaming_mode_btn", (6, 0)),
    ("save_vod_btn", (6, 0)),
    ("share_vod_btn", (6, 0)),
)
_DECK_ALWAYS_SHOWN = frozenset((
    "badge_live_lbl", "seek_back_btn", "play_btn", "seek_fwd_btn", "open_live_vod_btn",
    "deck_vol_box", "time_lbl",
    "deck_chat_btn", "deck_theater_btn", "deck_multiview_btn", "deck_pip_btn", "clip_btn", "watch_party_btn",
    "quality_menu", "deck_fs_btn", "gaming_mode_btn", "save_vod_btn", "share_vod_btn",
))


def _dvr_log(msg):
    """Log diagnostico su file (%TEMP%/twixy_dvr.log), utile perche' l'app non ha console."""
    try:
        import tempfile, time
        path = os.path.join(tempfile.gettempdir(), "twixy_dvr.log")
        try:
            if os.path.getsize(path) > 400000:
                os.remove(path)
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S") + " " + str(msg) + "\n")
    except Exception:
        pass


def _archive_unusable(self):
    """True se l'archivio live non e' utilizzabile in questa sessione.

    Il flag `_live_archive_gave_up` e' permanente: il recupero archivio in background (core) puo' concludersi dopo
    il ripiego e rimettere `_live_archive_unavailable=False`, riportando la timeline alla scala di 28h mentre si guarda
    il buffer locale (cursore in fondo alla timeline).
    """
    return bool(getattr(self, "_live_archive_unavailable", False) or getattr(self, "_live_archive_gave_up", False))


# Il player (VLC e mpv) sull'archivio di una live lunga riporta a volte una posizione/durata con uno scarto FISSO enorme
# (nei log ~95.4 milioni di ms = 26.5h) rispetto al punto realmente riprodotto: il video e' quello giusto, ma il tempo
# letto e' sfalsato. Fidarsi di quel valore porta cursore e timer in fondo e fa scattare riavvii a vuoto. Qui la
# posizione letta viene confrontata con quella attesa (punto richiesto + tempo trascorso) e lo scarto viene tolto.
_ARCH_OFFSET_MIN_MS = 600000


def _archive_set_anchor(self, ms):
    """Registra il punto logico richiesto (click/seek) da cui calcolare la posizione attesa in archivio."""
    import time
    now_m = time.monotonic()
    self._live_archive_anchor_ms = None if ms is None else max(0, int(ms))
    self._live_archive_anchor_mono = now_m
    self._live_archive_anchor_last = now_m
    self._live_archive_off_cand = None
    self._live_archive_off_hits = 0
    self._live_archive_off_last_mono = 0.0


def _archive_expected_ms(self, now_m=None):
    """Posizione logica attesa (ancora + tempo di riproduzione); None se non c'e' un'ancora valida."""
    import time
    a_ms = getattr(self, "_live_archive_anchor_ms", None)
    a_m = getattr(self, "_live_archive_anchor_mono", None)
    if a_ms is None or a_m is None:
        return None
    if now_m is None:
        now_m = time.monotonic()
    last = float(getattr(self, "_live_archive_anchor_last", a_m) or a_m)
    if getattr(self, "is_paused", False):
        # In pausa la posizione attesa non avanza: sposta l'ancora in avanti del tempo trascorso
        a_m = float(a_m) + max(0.0, now_m - last)
        self._live_archive_anchor_mono = a_m
    self._live_archive_anchor_last = now_m
    return int(a_ms + max(0.0, now_m - float(a_m)) * 1000.0)


def _archive_learn_offset(self, total_off_ms, now_m):
    """Impara lo scarto del player solo se si ripresenta uguale in 3 letture distanziate di almeno 1s."""
    if now_m - float(getattr(self, "_live_archive_off_last_mono", 0.0) or 0.0) < 1.0:
        return
    self._live_archive_off_last_mono = now_m
    cand = getattr(self, "_live_archive_off_cand", None)
    if cand is not None and abs(int(total_off_ms) - int(cand)) <= 15000:
        self._live_archive_off_hits = int(getattr(self, "_live_archive_off_hits", 0) or 0) + 1
    else:
        self._live_archive_off_hits = 1
    self._live_archive_off_cand = int(total_off_ms)
    if self._live_archive_off_hits >= 3:
        self._live_archive_pos_offset_ms = int(total_off_ms)
        _dvr_log(f"archive: scarto posizione player rilevato = {int(total_off_ms)} ms (tolto da posizione e durata)")


def _archive_norm_curr(self, now_m=None, display=False):
    """Posizione corrente in archivio sulla scala logica della live (senza lo scarto del player).

    display=True (solo per cursore/timer): nei primi secondi dopo il click il player riporta ancora 0 mentre carica la
    playlist enorme; per la grafica si resta sul punto richiesto invece di far scattare il cursore all'inizio.
    """
    import time
    if now_m is None:
        now_m = time.monotonic()
    raw = int(getattr(self, "_bg_curr_ms", 0) or 0)
    off = int(getattr(self, "_live_archive_pos_offset_ms", 0) or 0)
    exp = _archive_expected_ms(self, now_m)
    if exp is not None and (getattr(self, "_live_archive_restart_pending", False) or getattr(self, "_live_archive_seek_queued", None) is not None):
        return exp  # il player sta ancora mostrando il video precedente: vale il punto appena richiesto
    if exp is not None and _archive_seek_busy(self, now_m):
        return exp  # lettura ferma sul valore che abbiamo impostato noi: il video procede, il timer no
    cur = max(0, raw - off) if off > 0 else raw
    if exp is not None and off > 0 and abs(raw - exp) < abs(cur - exp):
        cur = raw  # il player ha momentaneamente smesso di applicare lo scarto
    if display and exp is not None and cur < exp - 60000:
        a_m = getattr(self, "_live_archive_anchor_mono", None)
        if a_m is not None and (now_m - float(a_m)) < 25.0:
            return exp
    if exp is not None and cur - exp >= _ARCH_OFFSET_MIN_MS:
        # Lettura impossibile (molto oltre il punto atteso): e' lo scarto del player, non la posizione vera.
        # Si impara solo da un player gia' pronto e senza riavvio in attesa (altrimenti e' la posizione del vecchio video).
        if off <= 0 and getattr(self, "_live_archive_ready_mono", None) is not None and not getattr(self, "_live_archive_restart_pending", False):
            _archive_learn_offset(self, raw - exp, now_m)
        return exp
    return cur


def _archive_norm_total(self, raw_total_ms):
    off = int(getattr(self, "_live_archive_pos_offset_ms", 0) or 0)
    t = int(raw_total_ms or 0)
    return max(0, t - off) if off > 0 else t


_ARCH_SEEK_BUSY_MAX_S = 20.0


def _archive_seek_busy(self, now_m=None):
    """True mentre l'ultimo seek sul posto non e' ancora stato "visto" dal player.

    Nei log, dopo set_time sulla playlist enorme la lettura della posizione resta ferma sul valore impostato da noi per
    ~7s (le chiamate a libvlc restano bloccate) mentre il video continua. Quel valore fermo non e' un errore di posizione.
    """
    import time
    w = getattr(self, "_live_archive_seek_raw", None)
    t_w = getattr(self, "_live_archive_seek_mono", None)
    if w is None or t_w is None:
        return False
    if now_m is None:
        now_m = time.monotonic()
    if now_m - float(t_w) > _ARCH_SEEK_BUSY_MAX_S:
        return False
    return int(getattr(self, "_bg_curr_ms", 0) or 0) == int(w)


def _archive_poll_queued_seek(self, seq):
    try:
        if seq != int(getattr(self, "_live_archive_throttle_seq", 0) or 0):
            return  # superato da un'altra richiesta o annullato
        tgt = getattr(self, "_live_archive_seek_queued", None)
        if tgt is None or not getattr(self, "_live_archive_active", False):
            return
        if _archive_seek_busy(self):
            self.after(400, lambda sq=seq: _archive_poll_queued_seek(self, sq))
            return
        self._live_archive_seek_queued = None
        _archive_seek_in_place(self, int(tgt))
    except Exception:
        pass


def _archive_can_seek_in_place(self):
    """Seek sul posto (come nella versione vecchia): possibile se il player e' vivo, senza riavvii."""
    if not getattr(self, "_live_archive_active", False) or getattr(self, "_live_archive_restart_pending", False):
        return False
    if "MPV" in str(self.engine_var.get()):
        mp = getattr(self, "mpv_proc", None)
        return bool(mp is not None and mp.poll() is None)
    return getattr(self, "vlc_player", None) is not None


def _archive_seek_to_player_time(self, logical_ms):
    """Manda al player un seek alla posizione logica indicata, nella SUA scala temporale (logica + scarto)."""
    import time
    phys_ms = max(0, int(logical_ms))  # il seek usa la scala logica (come la versione vecchia); lo scarto vale solo in lettura
    self._bg_curr_ms = phys_ms
    self._live_archive_seek_raw = phys_ms
    self._live_archive_seek_mono = time.monotonic()
    if "MPV" in str(self.engine_var.get()) and getattr(self, "mpv_proc", None):
        self._send_mpv_ipc(["seek", phys_ms / 1000.0, "absolute"])
        if not getattr(self, "is_paused", False):
            self._send_mpv_ipc(["set_property", "pause", False])
    elif getattr(self, "vlc_player", None):
        import threading
        threading.Thread(target=lambda ms=int(phys_ms): self.vlc_player.set_time(ms), daemon=True).start()
    return phys_ms


def _archive_seek_in_place(self, target_ms):
    """Salto dentro l'archivio senza riavviare il player (il riavvio ricarica la playlist enorme e spesso si blocca)."""
    import time
    now_m = time.monotonic()
    target_ms = max(0, int(target_ms))
    self._live_archive_throttle_seq = int(getattr(self, "_live_archive_throttle_seq", 0) or 0) + 1
    self._live_archive_restart_pending = False
    if _archive_seek_busy(self, now_m):
        # Il seek precedente e' ancora in corso: accoda solo l'ultimo punto (seek sovrapposti mandavano il player a fine playlist)
        self._live_archive_seek_queued = target_ms
        _archive_set_anchor(self, target_ms)
        _dvr_log(f"archive: seek accodato (precedente in corso) target_ms={target_ms}")
        try:
            self.after(400, lambda sq=int(self._live_archive_throttle_seq): _archive_poll_queued_seek(self, sq))
        except Exception:
            pass
        return
    self._live_archive_seek_queued = None
    self._live_archive_want_start_ms = None
    self._live_archive_target_ms = target_ms
    self._live_archive_verify_target_ms = target_ms
    self._live_archive_verify_mono = now_m
    self._live_archive_verify_stage = 0
    self._live_archive_verify_retries = 0
    self._live_archive_watch_done = True
    self._live_seek_lock_until = now_m + 1.2
    self._live_user_timeshifted = True
    _archive_set_anchor(self, target_ms)
    phys = _archive_seek_to_player_time(self, target_ms)
    _dvr_log(f"archive: seek sul posto target_ms={target_ms} player_ms={phys} scarto={int(getattr(self, '_live_archive_pos_offset_ms', 0) or 0)}")


_ARCH_MIN_RESTART_S = 3.0
_ARCH_MAX_WAIT_S = 20.0


def _archive_track_ready(self):
    """Segna quando il player ha davvero caricato l'archivio (la posizione letta cambia rispetto a quella impostata da noi)."""
    import time
    if getattr(self, "_live_archive_ready_mono", None) is not None:
        return
    set_raw = getattr(self, "_live_archive_enter_raw", None)
    raw = int(getattr(self, "_bg_curr_ms", 0) or 0)
    if set_raw is None or raw == int(set_raw):
        return
    now_m = time.monotonic()
    self._live_archive_ready_mono = now_m
    _dvr_log(f"archive: player pronto dopo {now_m - float(getattr(self, '_live_archive_enter_mono', now_m) or now_m):.1f}s raw={raw} engine={'MPV' if 'MPV' in str(self.engine_var.get()) else 'VLC'}")


def _archive_restart_ready(self, now_m):
    """True se si puo' riavviare il player: il caricamento precedente e' finito (o e' passato troppo tempo)."""
    last = float(getattr(self, "_live_archive_last_enter_mono", 0.0) or 0.0)
    age = now_m - last
    if age >= _ARCH_MAX_WAIT_S:
        return True
    if age < _ARCH_MIN_RESTART_S:
        return False
    rdy = getattr(self, "_live_archive_ready_mono", None)
    return rdy is not None and (now_m - float(rdy)) >= 1.0


def _archive_enter_throttled(self, target_ms):
    """Riavvio archivio da un seek dell'utente: aspetta che il caricamento precedente sia finito.

    Riavviare il player mentre sta ancora caricando la playlist enorme lo lascia bloccato con schermo nero (VLC e mpv).
    Il cursore va subito sul punto scelto; il player riparte appena il precedente e' pronto, solo con l'ultimo punto.
    """
    import time
    now_m = time.monotonic()
    target_ms = max(0, int(target_ms))
    if _archive_restart_ready(self, now_m):
        self._enter_live_archive_at(target_ms)
        return
    seq = int(getattr(self, "_live_archive_throttle_seq", 0) or 0) + 1
    self._live_archive_throttle_seq = seq
    self._live_archive_restart_pending = True
    _dvr_log(f"archive: riavvio in attesa del caricamento precedente target_ms={target_ms}")
    # Feedback immediato: il cursore va sul punto richiesto (vedi _archive_norm_curr). Non si toccano blocco lettura
    # (_live_seek_lock_until) e target del player: tenerli attivi impediva di accorgersi che il player era pronto.
    _archive_set_anchor(self, target_ms)

    def _poll(sq=seq, tgt=target_ms):
        try:
            if sq != int(getattr(self, "_live_archive_throttle_seq", 0) or 0):
                return  # superata da una richiesta piu' recente o annullata
            if not getattr(self, "_live_archive_active", False):
                return
            t_now = time.monotonic()
            if _archive_restart_ready(self, t_now):
                self._live_archive_verify_retries = 0
                self._enter_live_archive_at(tgt)
                return
            self.after(400, _poll)
        except Exception:
            pass

    try:
        self.after(400, _poll)
    except Exception:
        pass


def _archive_recover_via_live(self, target_ms):
    """Player bloccato sull'archivio: riparte dal live (percorso che funziona) e poi rientra nel punto richiesto."""
    _dvr_log(f"archive: ripristino via live, poi rientro a target_ms={target_ms}")
    self._live_archive_internal_retry = True
    self._jump_to_live_edge(force=True)
    seq = int(getattr(self, "_live_archive_throttle_seq", 0) or 0)

    def _again(sq=seq, tgt=int(target_ms)):
        try:
            if sq != int(getattr(self, "_live_archive_throttle_seq", 0) or 0):
                return  # l'utente ha gia' fatto altro
            if getattr(self, "_live_archive_active", False) or getattr(self, "_live_dvr_active", False):
                return
            if getattr(self, "is_playing_vod", False) or _archive_unusable(self):
                return
            self._enter_live_archive_at(tgt)
        except Exception:
            pass

    try:
        self.after(5000, _again)
    except Exception:
        pass



def _archive_watchdog(self):
    """Se l'archivio live non parte (live molto lunghe: playlist enorme), ripiega sul buffer DVR locale."""
    import time
    if not getattr(self, "_live_archive_active", False) or getattr(self, "_live_archive_watch_done", False):
        return
    if getattr(self, "_live_archive_restart_pending", False) or getattr(self, "_live_archive_seek_queued", None) is not None:
        return
    age = time.monotonic() - float(getattr(self, "_live_archive_enter_mono", 0.0) or 0.0)
    if age < 12.0:
        return
    if age > 45.0:
        self._live_archive_watch_done = True
        return
    if getattr(self, "is_paused", False):
        return
    playing = bool(getattr(self, "_bg_is_playing", True))
    total_ms = int(getattr(self, "_bg_total_ms", 0) or 0)
    curr_ms = _archive_norm_curr(self)
    entry_tgt = int(getattr(self, "_live_archive_entry_target_ms", -1))
    if playing and entry_tgt >= 0 and abs(curr_ms - entry_tgt) >= 1500:
        # Il player avanza dal punto d'ingresso: l'archivio funziona (anche se la durata non e' ancora nota)
        self._live_archive_watch_done = True
        return
    stuck = entry_tgt >= 0 and abs(curr_ms - entry_tgt) < 1000 and age >= 15.0
    if (not playing) or total_ms <= 0 or stuck:
        _mp = getattr(self, "mpv_proc", None)
        _dvr_log(
            f"archive watchdog: FALLITO age={age:.1f} playing={playing} total={total_ms} curr={curr_ms} entry_tgt={entry_tgt} "
            f"engine={'MPV' if 'MPV' in str(self.engine_var.get()) else 'VLC'} "
            f"mpv_alive={(_mp is not None and _mp.poll() is None)} ready={getattr(self, '_live_archive_ready_mono', None) is not None} "
            f"raw_curr={getattr(self, '_bg_curr_ms', 0)}"
        )
        self._live_archive_watch_done = True
        retries_w = int(getattr(self, "_live_archive_verify_retries", 0) or 0)
        if retries_w < 1 and entry_tgt >= 0:
            # Prima un solo nuovo tentativo dallo stesso punto (blocco transitorio dopo riavvii ravvicinati)
            self._live_archive_verify_retries = retries_w + 1
            self._live_archive_internal_retry = True
            _archive_recover_via_live(self, entry_tgt)
        else:
            _on_archive_playback_failed(self)


def _archive_seek_verify(self):
    """Verifica che il player sia arrivato dove richiesto: corregge con seek esatto o riparte dal punto richiesto."""
    import time
    if not getattr(self, "_live_archive_active", False) or getattr(self, "_live_archive_restart_pending", False):
        return
    if getattr(self, "_live_archive_seek_queued", None) is not None or _archive_seek_busy(self):
        return
    tgt = getattr(self, "_live_archive_verify_target_ms", None)
    if tgt is None:
        return
    # Finche' l'ingresso in archivio non e' confermato, decide il watchdog (fallback sul DVR locale)
    if not getattr(self, "_live_archive_watch_done", False):
        return
    now_m = time.monotonic()
    age = now_m - float(getattr(self, "_live_archive_verify_mono", 0.0) or 0.0)
    if age < 6.0:
        return
    if age > 30.0 or getattr(self, "is_paused", False) or getattr(self, "seeking_drag", False):
        self._live_archive_verify_target_ms = None
        return
    curr_ms = _archive_norm_curr(self)
    expected = int(tgt) + int(age * 1000.0)
    err = curr_ms - expected
    if abs(err) <= 3000:
        self._live_archive_verify_target_ms = None
        return
    stage = int(getattr(self, "_live_archive_verify_stage", 0) or 0)
    retries = int(getattr(self, "_live_archive_verify_retries", 0) or 0)
    _dvr_log(f"archive posizione fuori target: tgt={tgt} curr={curr_ms} expected={expected} err={err} stage={stage} retries={retries}")
    if stage == 0 and abs(err) <= 120000:
        # Prima correzione sul posto con seek esatto (atterraggio un po' piu' avanti/indietro del punto cliccato)
        want_ms = max(0, expected + 700)
        self._live_archive_verify_stage = 1
        self._live_archive_verify_mono = now_m
        self._live_archive_verify_target_ms = want_ms
        _archive_set_anchor(self, want_ms)
        self._live_seek_lock_until = now_m + 1.2
        _archive_seek_to_player_time(self, want_ms)
        return
    self._live_archive_verify_target_ms = None
    if retries < 1:
        self._live_archive_verify_retries = retries + 1
        self._live_archive_internal_retry = True
        self._enter_live_archive_at(int(tgt))
    else:
        _on_archive_playback_failed(self)


def _archive_tick(self, token):
    """Controllo periodico (1s) finche' siamo nell'archivio live: non dipende da altri timer dell'app."""
    try:
        if token != getattr(self, "_live_archive_tick_token", 0):
            return
        if not getattr(self, "_live_archive_active", False) or getattr(self, "is_playing_vod", False):
            return
        _archive_track_ready(self)
        _archive_watchdog(self)
        if not getattr(self, "_live_archive_active", False):
            return
        if token == getattr(self, "_live_archive_tick_token", 0) and getattr(self, "_live_archive_active", False):
            self.after(1000, lambda t=token: _archive_tick(self, t))
    except Exception:
        pass


def _open_current_live_vod(self):
    """Apre il VOD della live corrente partendo dall'inizio (00:00:00)."""
    import threading
    ch = str(getattr(self, "current_channel", "") or "").strip()
    if not ch or getattr(self, "is_playing_vod", False):
        return
    btn = getattr(self, "open_live_vod_btn", None)

    def _set_btn(txt, state="normal"):
        try:
            if btn is not None and btn.winfo_exists():
                btn.configure(text=txt, state=state)
        except Exception:
            pass

    _set_btn("Carico...", state="disabled")
    cur_info = dict(getattr(self, "current_stream_info", None) or {})

    def _worker():
        vod_entry = None
        try:
            eng = getattr(self, "engine", None)
            if eng is not None:
                vods = []
                if hasattr(eng, "get_channel_vods"):
                    vods = eng.get_channel_vods(ch) or []
                elif hasattr(eng, "get_vods"):
                    vods = eng.get_vods(ch) or []
                if isinstance(vods, list) and vods:
                    # Preferisci l'archivio piu' recente (il VOD della live in corso e' sempre il primo)
                    vod_entry = dict(vods[0])
                    if not vod_entry.get("channel"):
                        vod_entry["channel"] = ch
                    if not vod_entry.get("display_name"):
                        vod_entry["display_name"] = cur_info.get("display_name") or ch
                    if not vod_entry.get("avatar_url"):
                        vod_entry["avatar_url"] = cur_info.get("avatar_url") or ""
        except Exception:
            vod_entry = None

        def _finish():
            if vod_entry and vod_entry.get("id"):
                _set_btn("Apri il VOD", state="normal")
                self.start_vod_stream(vod_entry)
            else:
                _set_btn("Nessun VOD", state="normal")
                try:
                    self.after(2200, lambda: _set_btn("Apri il VOD", state="normal"))
                except Exception:
                    pass

        self._safe_ui(_finish)

    threading.Thread(target=_worker, daemon=True).start()


def _repack_deck_controls(self):
    """Rimette i controlli del deck nell'ordine canonico: in LIVE mostra 'Apri il VOD' al posto di Indietro/Avanti."""
    is_vod = bool(getattr(self, "is_playing_vod", False))

    def _w(name):
        w = getattr(self, name, None)
        try:
            return w if (w is not None and w.winfo_exists()) else None
        except Exception:
            return None

    def _hide(name):
        w = _w(name)
        if w is not None:
            try:
                w.pack_forget()
            except Exception:
                pass

    def _place(name, side, padx):
        w = _w(name)
        if w is None:
            return
        is_spacer = name.startswith("deck_sp")
        if not is_spacer and name not in _DECK_ALWAYS_SHOWN and not w.winfo_manager():
            return
        w.pack_forget()
        if is_spacer:
            w.pack(side="left", fill="x", expand=True)
        else:
            w.pack(side=side, padx=padx)

    if is_vod:
        _hide("open_live_vod_btn")
        top_left = _DECK_TOP_LEFT_VOD
    else:
        _hide("seek_back_btn")
        _hide("seek_fwd_btn")
        top_left = _DECK_TOP_LEFT_LIVE

    for name, padx in top_left:
        _place(name, "left", padx)
    for name, padx in _DECK_TOP_RIGHT:
        _place(name, "right", padx)
    for name, padx in _DECK_BOTTOM_LEFT:
        _place(name, "left", padx)
    for name, padx in _DECK_BOTTOM_RIGHT:
        _place(name, "right", padx)
    sl = _w("seek_slider")
    if sl is not None:
        sl.configure(state="normal" if is_vod else "disabled")
        if not is_vod:
            try:
                sl.set(1000)
            except Exception:
                pass
        sl.pack_forget()
        sl.pack(side="left", fill="x", expand=True, padx=(0, 4))


def _redesigned_set_vod_seek(self, visible):
    try:
        _state.orig._orig_set_vod_seek(self, True)
    except Exception:
        # Il core puo' impacchettare i widget rispetto a fratelli ora su un'altra riga: il ripacchettamento sotto rimette tutto a posto
        pass
    try:
        if getattr(self, "viewers_pill", None) and self.viewers_pill.winfo_exists():
            self.viewers_pill.pack_forget()
        _repack_deck_controls(self)
    except Exception:
        pass

def _atomic_window_transition(self, fn):
    import sys as _sys
    # Nasconde eventuali overlay HUD/VOD prima del cambio geometria così non restano mai duplicati
    try:
        if hasattr(self, "_hide_vod_hover_hud"):
            self._hide_vod_hover_hud()
        if hasattr(self, "_hide_fullscreen_hud"):
            self._hide_fullscreen_hud()
    except Exception:
        pass
    hwnds = []
    root_hwnd = 0
    if _sys.platform.startswith("win"):
        try:
            import ctypes
            from .anim import _win_toplevel_hwnd
            u32 = ctypes.windll.user32
            rh = int(_win_toplevel_hwnd(self) or 0)
            ch = int(self.winfo_id() or 0) if self.winfo_exists() else 0
            ws = getattr(self, "workspace", None)
            wh = int(ws.winfo_id() or 0) if (ws is not None and ws.winfo_exists()) else 0
            root_hwnd = rh or ch
            for h in (rh, ch, wh):
                if h and h not in hwnds:
                    hwnds.append(h)
            for h in hwnds:
                u32.SendMessageW(h, 0x000B, 0, 0)
        except Exception:
            hwnds = []
    try:
        res = fn()
        try:
            from .layout import _apply_redesign_panel_widths
            _apply_redesign_panel_widths(self)
        except Exception:
            pass
        try:
            from .anim import settle_layout
            settle_layout(self)
        except Exception:
            try:
                self.update_idletasks()
            except Exception:
                pass
        try:
            self._layout_video_canvas(force=True)
            self.update_idletasks()
        except Exception:
            pass
        return res
    finally:
        if _sys.platform.startswith("win"):
            try:
                import ctypes
                u32 = ctypes.windll.user32
                for h in reversed(hwnds):
                    u32.SendMessageW(h, 0x000B, 1, 0)
                if root_hwnd:
                    if not u32.IsWindowVisible(root_hwnd):
                        u32.ShowWindow(root_hwnd, 5)
                    u32.RedrawWindow(root_hwnd, None, None, 0x0581)
            except Exception:
                pass


def _get_monitor_rect_for_window(self):
    """Restituisce (x, y, w, h) fisici del monitor su cui si trova la finestra Twixy."""
    import sys as _sys
    if _sys.platform.startswith("win"):
        try:
            import ctypes
            import ctypes.wintypes as wt
            from .anim import _win_toplevel_hwnd

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wt.DWORD),
                    ("rcMonitor", wt.RECT),
                    ("rcWork", wt.RECT),
                    ("dwFlags", wt.DWORD),
                ]

            u32 = ctypes.windll.user32
            u32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
            u32.MonitorFromWindow.restype = wt.HMONITOR
            u32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(_MONITORINFO)]
            u32.GetMonitorInfoW.restype = wt.BOOL
            hwnd = int(_win_toplevel_hwnd(self) or self.winfo_id() or 0)
            if hwnd:
                hmon = u32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
                if hmon:
                    mi = _MONITORINFO()
                    mi.cbSize = ctypes.sizeof(_MONITORINFO)
                    if u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                        r = mi.rcMonitor
                        mw, mh = int(r.right - r.left), int(r.bottom - r.top)
                        if mw > 200 and mh > 150:
                            return int(r.left), int(r.top), mw, mh
        except Exception:
            pass
    return 0, 0, int(self.winfo_screenwidth() or 1920), int(self.winfo_screenheight() or 1080)


def _reposition_fs_video_hwnd(self):
    """Ridimensiona il video_canvas reparentato dentro _fs_host_win rispettando l'aspect ratio e l'eventuale chat laterale."""
    try:
        vc = getattr(self, "video_canvas", None)
        rect = getattr(self, "_fs_host_rect", None)
        if vc is None or not vc.winfo_exists() or not rect:
            return
        _, _, mon_w, mon_h = rect
        chat_w = int(getattr(self, "_fs_chat_px_w", 0) or 0) if getattr(self, "_fs_chat_open", False) else 0
        sw = max(320, int(mon_w) - chat_w)
        sh = int(mon_h)
        ar = max(0.5, min(3.5, float(getattr(self, "video_aspect_ratio", 16.0 / 9.0) or (16.0 / 9.0))))
        if float(sw) / float(sh) > ar:
            fit_h = sh
            fit_w = max(16, int(round(sh * ar)))
        else:
            fit_w = sw
            fit_h = max(9, int(round(sw / ar)))
        fit_x = (sw - fit_w) // 2
        fit_y = (sh - fit_h) // 2
        import ctypes
        import ctypes.wintypes as wt
        u32 = ctypes.windll.user32
        u32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
        u32.MoveWindow.restype = wt.BOOL
        u32.MoveWindow(int(vc.winfo_id()), int(fit_x), int(fit_y), int(fit_w), int(fit_h), True)
    except Exception:
        pass


def _attach_fs_chat_to_overlay(self):
    """Aggancia `right_sidebar` sul lato destro di `_fs_host_win` via Win32 SetParent così la chat è visibile e interattiva in fullscreen."""
    import ctypes
    import ctypes.wintypes as wt

    rs = getattr(self, "right_sidebar", None)
    fs = getattr(self, "_fs_host_win", None)
    rect = getattr(self, "_fs_host_rect", None)
    if rs is None or fs is None or not rect:
        return False
    try:
        if not rs.winfo_exists() or not fs.winfo_exists():
            return False
        _, _, mon_w, mon_h = rect
        cur_w = int(rs.winfo_width() or 0)
        if cur_w < 240:
            try:
                cur_w = int(rs.cget("width") or 340)
            except Exception:
                cur_w = 340
        chat_px_w = max(300, min(420, cur_w, max(300, int(mon_w) // 3)))
        if getattr(self, "_fs_saved_rs_state", None) is None:
            try:
                orig_w = int(rs.cget("width") or 340)
            except Exception:
                orig_w = 340
            try:
                orig_h = int(rs.cget("height") or 200)
            except Exception:
                orig_h = 200
            self._fs_saved_rs_state = {
                "width": orig_w,
                "height": orig_h,
                "was_packed": bool(rs.winfo_manager()),
            }
        scale = 1.0
        try:
            s = float(rs._get_widget_scaling())
            if s > 0.1:
                scale = s
        except Exception:
            scale = 1.0
        try:
            rs.pack_forget()
        except Exception:
            pass
        rs.configure(
            width=max(240, int(round(chat_px_w / scale))),
            height=max(200, int(round(mon_h / scale))),
        )
        rs.place(x=0, y=0)
        rs.update_idletasks()

        u32 = ctypes.windll.user32
        u32.SetParent.argtypes = [wt.HWND, wt.HWND]
        u32.SetParent.restype = wt.HWND
        u32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
        u32.MoveWindow.restype = wt.BOOL
        rs_hwnd = int(rs.winfo_id())
        fs_hwnd = int(fs.winfo_id())
        u32.SetParent(rs_hwnd, fs_hwnd)
        u32.MoveWindow(rs_hwnd, int(mon_w) - int(chat_px_w), 0, int(chat_px_w), int(mon_h), True)
        try:
            u32.ShowWindow(rs_hwnd, 5)  # SW_SHOW
        except Exception:
            pass

        self._fs_chat_px_w = int(chat_px_w)
        self._fs_chat_open = True
        _reposition_fs_video_hwnd(self)
        fs.update_idletasks()
        try:
            if hasattr(self, "_show_fullscreen_hud"):
                self._show_fullscreen_hud()
        except Exception:
            pass
        return True
    except Exception:
        return False


def _detach_fs_chat_from_overlay(self):
    """Riporta `right_sidebar` nella finestra principale (`workspace`) preservando lo stato windowed originale."""
    import ctypes
    import ctypes.wintypes as wt

    was_open = bool(getattr(self, "_fs_chat_open", False))
    saved = getattr(self, "_fs_saved_rs_state", None)
    self._fs_chat_open = False
    self._fs_chat_px_w = 0
    self._fs_saved_rs_state = None
    if not was_open and saved is None:
        return

    rs = getattr(self, "right_sidebar", None)
    ws = getattr(self, "workspace", None) or (rs.master if rs is not None else None)
    if rs is not None and ws is not None:
        try:
            if rs.winfo_exists() and ws.winfo_exists():
                u32 = ctypes.windll.user32
                u32.SetParent.argtypes = [wt.HWND, wt.HWND]
                u32.SetParent.restype = wt.HWND
                u32.SetParent(int(rs.winfo_id()), int(ws.winfo_id()))
                try:
                    rs.place_forget()
                except Exception:
                    pass
                if isinstance(saved, dict):
                    try:
                        rs.configure(width=int(saved.get("width") or 340), height=int(saved.get("height") or 200))
                    except Exception:
                        pass
                should_pack = bool(getattr(self, "_fs_pre_chat_visible", getattr(self, "chat_visible", True)))
                if should_pack:
                    cs = getattr(self, "center_stage", None)
                    if cs is not None and cs.winfo_exists() and cs.winfo_manager():
                        rs.pack(side="right", fill="y", before=cs)
                    else:
                        rs.pack(side="right", fill="y")
                else:
                    rs.pack_forget()
                ws.update_idletasks()
        except Exception:
            pass

    if getattr(self, "_fs_overlay_active", False):
        _reposition_fs_video_hwnd(self)
        try:
            if hasattr(self, "_show_fullscreen_hud"):
                self._show_fullscreen_hud()
        except Exception:
            pass


def _redesigned_toggle_chat_in_fullscreen(self):
    """Mostra o nasconde la chat laterale anche quando è attivo il Fullscreen Win32 overlay."""
    if getattr(self, "is_gaming_mode", False):
        return None
    if getattr(self, "_fs_overlay_active", False):
        if getattr(self, "_fs_chat_open", False):
            _detach_fs_chat_from_overlay(self)
        else:
            _attach_fs_chat_to_overlay(self)
        return None
    orig_fn = getattr(_state.orig, "_orig_toggle_chat_in_fullscreen", None)
    if callable(orig_fn):
        return orig_fn(self)
    return None


def _ensure_fs_host_window(self):
    """Crea (una sola volta) la finestra overlay nera borderless per il Fullscreen zero-rebuild."""
    fs = getattr(self, "_fs_host_win", None)
    if fs is not None:
        try:
            if fs.winfo_exists():
                return fs
        except Exception:
            pass
    import tkinter as _tk
    fs = _tk.Toplevel(self)
    fs.withdraw()
    fs.configure(bg="#000000")
    fs.overrideredirect(True)
    # transient(self) imposta self come owner Win32: Windows garantisce che _fs_host_win resti SEMPRE sopra self
    # (mai in secondo piano al click sinistro!) pur lasciando funzionare Alt+Tab verso altre app!
    try:
        fs.transient(self)
    except Exception:
        pass

    def _keep_fs_front(_e=None):
        if getattr(self, "_fs_overlay_active", False):
            self._fs_last_demoted_fg = 0
            try:
                fs.lift()
                if getattr(self, "fs_hud_visible", False) and getattr(self, "fs_hud", None) is not None and self.fs_hud.winfo_exists():
                    self.fs_hud.lift()
            except Exception:
                pass

    fs.bind("<ButtonPress-1>", _keep_fs_front, add="+")
    fs.bind("<Double-Button-1>", lambda _e: self.toggle_fullscreen())
    fs.bind("<Escape>", lambda _e: self.toggle_fullscreen() if getattr(self, "is_fullscreen", False) else None)
    fs.bind("<KeyPress-f>", lambda _e: self.toggle_fullscreen() if getattr(self, "is_fullscreen", False) else None)
    fs.bind("<KeyPress-F>", lambda _e: self.toggle_fullscreen() if getattr(self, "is_fullscreen", False) else None)
    fs.bind("<space>", lambda _e: self.toggle_pause() if hasattr(self, "toggle_pause") else None)
    if not getattr(self, "_fs_owner_focus_bound", False):
        self._fs_owner_focus_bound = True
        try:
            self.bind("<FocusIn>", lambda _e: _keep_fs_front(), add="+")
            self.bind("<Activate>", lambda _e: _keep_fs_front(), add="+")
        except Exception:
            pass
    self._fs_host_win = fs
    return fs


def _demote_fs_overlay_behind(self, fg_hwnd):
    """Quando l'utente clicca un'altra app dalla Taskbar (o Alt+Tab) mentre Twixy e' in fullscreen overlay,
    abbassa sia la finestra principale sia `_fs_host_win` subito sotto `fg_hwnd` (rimuovendo eventuale TOPMOST)
    cosi' l'altra app appare SEMPRE sopra Twixy."""
    import ctypes
    import sys as _sys
    if not _sys.platform.startswith("win") or not getattr(self, "_fs_overlay_active", False):
        return
    try:
        fg_h = int(fg_hwnd or 0)
        if not fg_h:
            return
        if int(getattr(self, "_fs_last_demoted_fg", 0) or 0) == fg_h:
            return
        self._fs_last_demoted_fg = fg_h
        fs = getattr(self, "_fs_host_win", None)
        if fs is None or not fs.winfo_exists():
            return
        from .anim import _win_toplevel_hwnd
        u32 = ctypes.windll.user32
        app_root = int(_win_toplevel_hwnd(self) or self.winfo_id() or 0)
        fs_root = int(_win_toplevel_hwnd(fs) or fs.winfo_id() or 0)
        if fg_h in (app_root, fs_root):
            return
        hwnd_notopmost = ctypes.c_void_p(-2 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1)).value
        swp_flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
        if app_root:
            u32.SetWindowPos(app_root, hwnd_notopmost, 0, 0, 0, 0, swp_flags)
            u32.SetWindowPos(app_root, fg_h, 0, 0, 0, 0, swp_flags)
        if fs_root:
            u32.SetWindowPos(fs_root, hwnd_notopmost, 0, 0, 0, 0, swp_flags)
            u32.SetWindowPos(fs_root, fg_h, 0, 0, 0, 0, swp_flags)
    except Exception:
        pass


def _enter_overlay_fullscreen(self):
    """Porta il solo video_canvas in un overlay borderless sull'intero monitor senza toccare/ridimensionare il menu principale."""
    import ctypes
    import ctypes.wintypes as wt
    import time as _t

    if getattr(self, "is_pip", False):
        try:
            self.toggle_pip_mode()
        except Exception:
            pass
    try:
        if hasattr(self, "close_inapp_menu"):
            self.close_inapp_menu()
    except Exception:
        pass
    try:
        if hasattr(self, "_close_account_bubble"):
            self._close_account_bubble()
    except Exception:
        pass
    try:
        if hasattr(self, "close_info_sheet"):
            self.close_info_sheet(immediate=True)
        if hasattr(self, "_dismiss_all_tooltips"):
            self._dismiss_all_tooltips()
        # Nasconde subito gli overlay windowed (-10s/Pausa/+30s e fs_hud) PRIMA di aprire l'overlay fullscreen
        # così non compaiono mai duplicati o fuori posizione durante la transizione!
        if hasattr(self, "_hide_vod_hover_hud"):
            self._hide_vod_hover_hud()
        if hasattr(self, "_hide_fullscreen_hud"):
            self._hide_fullscreen_hud()
    except Exception:
        pass

    vc = getattr(self, "video_canvas", None)
    vs = getattr(self, "video_stage", None)
    if vc is None or vs is None or not vc.winfo_exists() or not vs.winfo_exists():
        return False

    # Salva esatta posizione/dimensione di video_canvas dentro video_stage per il ripristino istantaneo
    self._fs_saved_vc_rect = (
        int(vc.winfo_x() or 0),
        int(vc.winfo_y() or 0),
        max(16, int(vc.winfo_width() or 640)),
        max(9, int(vc.winfo_height() or 360)),
    )
    mon_x, mon_y, mon_w, mon_h = _get_monitor_rect_for_window(self)
    self._fs_host_rect = (mon_x, mon_y, mon_w, mon_h)

    fs = _ensure_fs_host_window(self)
    try:
        fs.transient(self)
    except Exception:
        pass
    # Prepara fs invisibile (alpha=0) durante SetParent + MoveWindow così il passaggio a schermo intero è
    # 100% atomico senza un singolo frame di elementi doppi o video fuori scala!
    hid_fs_alpha = False
    try:
        fs.attributes("-alpha", 0.0)
        hid_fs_alpha = True
    except Exception:
        pass
    fs.geometry(f"{mon_w}x{mon_h}+{mon_x}+{mon_y}")
    fs.deiconify()
    fs.lift()
    fs.update_idletasks()
    # Assicura via Win32 che l'owner di _fs_host_win sia l'HWND root reale di self (mai coperto da self al click sinistro!)
    try:
        from .anim import _win_toplevel_hwnd
        fs_root = int(_win_toplevel_hwnd(fs) or fs.winfo_id() or 0)
        app_root = int(_win_toplevel_hwnd(self) or self.winfo_id() or 0)
        if fs_root and app_root and fs_root != app_root:
            u32_o = ctypes.windll.user32
            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            set_wl = u32_o.SetWindowLongPtrW if is_64 else u32_o.SetWindowLongW
            set_wl.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
            set_wl.restype = ctypes.c_void_p
            set_wl(fs_root, -8, app_root)  # GWLP_HWNDPARENT = -8 (owner)
            u32_o.SetWindowPos(fs_root, 0, mon_x, mon_y, mon_w, mon_h, 0x0040)  # HWND_TOP | SWP_SHOWWINDOW
    except Exception:
        pass

    u32 = ctypes.windll.user32
    u32.SetParent.argtypes = [wt.HWND, wt.HWND]
    u32.SetParent.restype = wt.HWND
    vc_hwnd = int(vc.winfo_id())
    fs_hwnd = int(fs.winfo_id())
    u32.SetParent(vc_hwnd, fs_hwnd)
    self._fs_pre_chat_visible = bool(getattr(self, "chat_visible", True))
    self._fs_chat_open = False
    self._fs_chat_px_w = 0
    self._fs_saved_rs_state = None
    self._fs_last_demoted_fg = 0
    self._fs_overlay_active = True
    self.is_fullscreen = True
    _reposition_fs_video_hwnd(self)
    try:
        fs.update_idletasks()
    except Exception:
        pass
    if hid_fs_alpha:
        try:
            fs.attributes("-alpha", 1.0)
        except Exception:
            pass

    try:
        fs.focus_force()
    except Exception:
        pass
    self._last_mouse_move_ts = _t.time()
    try:
        if hasattr(self, "_update_deck_toggle_styles"):
            self._update_deck_toggle_styles()
    except Exception:
        pass
    try:
        if hasattr(self, "_show_fullscreen_hud"):
            self._show_fullscreen_hud()
    except Exception:
        pass
    return True


def _exit_overlay_fullscreen(self):
    """Riporta istantaneamente video_canvas in video_stage e nasconde l'overlay: il menu sotto e' gia' intatto e dipinto (0ms, 0 flash)."""
    import ctypes
    import ctypes.wintypes as wt

    try:
        if hasattr(self, "_hide_fullscreen_hud"):
            self._hide_fullscreen_hud()
    except Exception:
        pass
    try:
        if hasattr(self, "_hide_vod_hover_hud"):
            self._hide_vod_hover_hud()
    except Exception:
        pass

    vc = getattr(self, "video_canvas", None)
    vs = getattr(self, "video_stage", None)
    fs = getattr(self, "_fs_host_win", None)
    self._fs_overlay_active = False
    self.is_fullscreen = False
    _detach_fs_chat_from_overlay(self)

    if vc is not None and vs is not None:
        try:
            if vc.winfo_exists() and vs.winfo_exists():
                u32 = ctypes.windll.user32
                u32.SetParent.argtypes = [wt.HWND, wt.HWND]
                u32.SetParent.restype = wt.HWND
                u32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
                u32.MoveWindow.restype = wt.BOOL
                vc_hwnd = int(vc.winfo_id())
                vs_hwnd = int(vs.winfo_id())
                u32.SetParent(vc_hwnd, vs_hwnd)
                ox, oy, ow, oh = getattr(self, "_fs_saved_vc_rect", (4, 4, max(16, int(vs.winfo_width() or 640) - 8), max(9, int(vs.winfo_height() or 360) - 8)))
                u32.MoveWindow(vc_hwnd, int(ox), int(oy), int(ow), int(oh), True)
        except Exception:
            pass

    if fs is not None:
        try:
            if fs.winfo_exists():
                fs.withdraw()
        except Exception:
            pass
    self._fs_last_demoted_fg = 0
    try:
        from .anim import ensure_window_not_topmost
        ensure_window_not_topmost(self, force=True)
    except Exception:
        pass

    try:
        self._last_video_canvas_sig = None
        self._layout_video_canvas(force=True)
    except Exception:
        pass
    try:
        if hasattr(self, "_update_deck_toggle_styles"):
            self._update_deck_toggle_styles()
    except Exception:
        pass
    try:
        self.focus_set()
    except Exception:
        pass
    return True


def _restore_stage_layout(self):
    if getattr(self, "is_gaming_mode", False):
        try:
            from .gaming_mode import _apply_gaming_mode_layout
            _apply_gaming_mode_layout(self)
        except Exception:
            pass
        return
    try:
        in_mv = bool(getattr(self, "is_multiview", False))
        scene = "multiview" if in_mv else getattr(self, "_center_scene", "video")
        if scene == "home":
            if getattr(self, "center_stage", None) and self.center_stage.winfo_exists():
                self.center_stage.pack_configure(padx=0, pady=0)
            return
        if getattr(self, "center_stage", None) and self.center_stage.winfo_exists():
            self.center_stage.pack_configure(padx=(6, 10), pady=0)
        vs = getattr(self, "video_stage", None)
        mv = getattr(self, "multiview_frame", None)
        anchor_top = vs if (scene == "video" and vs is not None and vs.winfo_exists() and vs.winfo_manager()) else (
            mv if (scene == "multiview" and mv is not None and mv.winfo_exists() and mv.winfo_manager()) else None
        )
        if getattr(self, "info_bar", None) and self.info_bar.winfo_exists():
            pack_kw = {"side": "bottom", "fill": "x", "pady": (8, 14)}
            if anchor_top is not None:
                pack_kw["before"] = anchor_top
            if self.info_bar.winfo_manager():
                self.info_bar.pack_configure(**pack_kw)
            else:
                self.info_bar.pack(**pack_kw)
        if getattr(self, "deck", None) and self.deck.winfo_exists():
            pack_kw = {"side": "bottom", "fill": "x", "pady": (8, 2)}
            if anchor_top is not None:
                pack_kw["before"] = anchor_top
            if self.deck.winfo_manager():
                self.deck.pack_configure(**pack_kw)
            else:
                self.deck.pack(**pack_kw)
        if vs is not None and vs.winfo_exists():
            if scene == "video":
                if vs.cget("corner_radius") != 12:
                    vs.configure(corner_radius=12)
                if vs.winfo_manager():
                    vs.pack_configure(side="top", fill="both", expand=True, pady=(6, 4))
                else:
                    vs.pack(side="top", fill="both", expand=True, pady=(6, 4))
            elif vs.winfo_manager():
                vs.pack_forget()
        if mv is not None and mv.winfo_exists():
            if scene == "multiview":
                if mv.cget("corner_radius") != 12:
                    mv.configure(corner_radius=12)
                if mv.winfo_manager():
                    mv.pack_configure(side="top", fill="both", expand=True, pady=(6, 4))
                else:
                    mv.pack(side="top", fill="both", expand=True, pady=(6, 4))
            elif mv.winfo_manager():
                mv.pack_forget()
    except Exception:
        pass
    try:
        self._layout_video_canvas(force=True)
    except Exception:
        pass
    self.after(60, self._layout_video_canvas)

def _redesigned_layout_video_canvas(self, force=False):
    """Centra video_canvas dentro video_stage mantenendo un margine interno così i bordi arrotondati non vengono mai tagliati."""
    if getattr(self, "_fs_overlay_active", False):
        _reposition_fs_video_hwnd(self)
        return
    if not hasattr(self, "video_stage") or not hasattr(self, "video_canvas"):
        return
    try:
        if not self.video_stage.winfo_exists() or not self.video_canvas.winfo_exists():
            return
        sw = int(self.video_stage.winfo_width() or 0)
        sh = int(self.video_stage.winfo_height() or 0)
        if sw <= 16 or sh <= 16:
            return
        if getattr(self, "is_pip", False) or getattr(self, "is_fullscreen", False) or getattr(self, "is_gaming_mode", False):
            fit_x, fit_y, fit_w, fit_h = 0, 0, sw, sh
            if not getattr(self, "is_pip", False):
                ar = max(0.5, min(3.5, float(getattr(self, "video_aspect_ratio", 16.0 / 9.0) or (16.0 / 9.0))))
                if float(sw) / float(sh) > ar:
                    fit_h = sh
                    fit_w = max(16, int(round(sh * ar)))
                else:
                    fit_w = sw
                    fit_h = max(9, int(round(sw / ar)))
                fit_x = (sw - fit_w) // 2
                fit_y = (sh - fit_h) // 2
        else:
            pad = 2 if getattr(self, "_home_hero_pip_active", False) else 4
            iw = max(16, sw - (pad * 2))
            ih = max(9, sh - (pad * 2))
            ar = max(0.5, min(3.5, float(getattr(self, "video_aspect_ratio", 16.0 / 9.0) or (16.0 / 9.0))))
            if float(iw) / float(ih) > ar:
                fit_h = ih
                fit_w = max(16, int(round(ih * ar)))
            else:
                fit_w = iw
                fit_h = max(9, int(round(iw / ar)))
            fit_x = pad + (iw - fit_w) // 2
            fit_y = pad + (ih - fit_h) // 2
        sig = (fit_x, fit_y, fit_w, fit_h)
        if not force and getattr(self, "_last_video_canvas_sig", None) == sig:
            return
        self._last_video_canvas_sig = sig
        self.video_canvas.place_configure(
            anchor="nw", relx=0.0, rely=0.0, relwidth=0.0, relheight=0.0,
            x=fit_x, y=fit_y, width=fit_w, height=fit_h,
        )
    except Exception:
        pass

def _video_only_layout(self):
    try:
        in_mv = bool(getattr(self, "is_multiview", False))
        scene = "multiview" if in_mv else getattr(self, "_center_scene", "video")
        for w_name in ("info_bar", "deck", "_gaming_bar"):
            w = getattr(self, w_name, None)
            if w is not None and w.winfo_exists():
                w.pack_forget()
        if getattr(self, "center_stage", None) and self.center_stage.winfo_exists():
            self.center_stage.pack_configure(padx=0, pady=0)
        if getattr(self, "video_stage", None) and self.video_stage.winfo_exists():
            if scene == "video":
                self.video_stage.configure(corner_radius=0)
                if self.video_stage.winfo_manager():
                    self.video_stage.pack_configure(pady=0)
            else:
                self.video_stage.pack_forget()
        if getattr(self, "multiview_frame", None) and self.multiview_frame.winfo_exists():
            if scene == "multiview":
                self.multiview_frame.configure(corner_radius=0)
                if self.multiview_frame.winfo_manager():
                    self.multiview_frame.pack_configure(pady=0)
            else:
                self.multiview_frame.pack_forget()
    except Exception:
        pass
    self.after(30, self._layout_video_canvas)

def _redesigned_toggle_fullscreen(self):
    import sys as _sys
    # Su Windows per live/VOD singoli usa l'overlay Win32 SetParent: il menu principale NON viene mai smontato, ridimensionato o ridisegnato!
    if _sys.platform.startswith("win") and not getattr(self, "is_multiview", False):
        if getattr(self, "_fs_overlay_active", False):
            return _exit_overlay_fullscreen(self)
        if not getattr(self, "is_fullscreen", False) and getattr(self, "_center_scene", "video") == "video":
            if _enter_overlay_fullscreen(self):
                return None

    def _do_toggle():
        res = _state.orig._orig_toggle_fullscreen(self)
        if getattr(self, "is_fullscreen", False):
            self._video_only_layout()
        elif not getattr(self, "is_pip", False):
            self._restore_stage_layout()
            try:
                from .anim import ensure_window_not_topmost
                ensure_window_not_topmost(self, force=True)
            except Exception:
                pass
            apply_geom = getattr(self, "_twixy_apply_startup_geometry", None)
            if callable(apply_geom):
                try:
                    apply_geom()
                except Exception:
                    pass
        return res
    return _atomic_window_transition(self, _do_toggle)

def _cancel_seek_accum(self):
    job = getattr(self, "_seek_accum_job", None)
    if job is not None:
        try:
            self.after_cancel(job)
        except Exception:
            pass
        self._seek_accum_job = None
    self._seek_accum_sec = 0.0
    self._seek_accum_vod = None

def _live_dvr_reset_state(self):
    import time
    self._cancel_seek_accum()
    self._live_user_timeshifted = False
    self._live_dvr_active = False
    self._live_dvr_want_start_ms = None
    self._live_dvr_want_end_dist_ms = None
    self._live_dvr_target_behind_ms = 0
    self._live_dvr_verify_dist_sec = None
    self._live_dvr_verify_until = 0.0
    self._live_dvr_verify_attempts = 0
    self._live_dvr_jump_candidate = None
    self._live_dvr_paused_pos_ms = 0
    self._live_dvr_resume_target_ms = 0
    self._live_dvr_resume_until = 0.0
    self._live_dvr_vlc_prog_t = -1
    self._live_dvr_vlc_prog_mono = 0.0
    self._live_dvr_vlc_unstick_ts = 0.0
    self._live_dvr_end_seed_ms = 0
    self._live_dvr_end_mono = None
    self._live_dvr_pts_diff_ms = None
    self._live_dvr_clock_offset_ms = 0
    self._live_dvr_prev_raw_t_ms = -1
    self._live_dvr_curr_seed_ms = 0
    self._live_dvr_curr_mono = None
    self._live_pause_started_mono = None
    self._live_stall_prev_curr_ms = -1
    self._live_stall_frozen_since = None
    self._live_edge_baseline_ms = None
    self._live_first_pos_mono = None
    self._live_head_seed_ms = None
    self._live_head_seed_mono = None
    self._live_tail_gap_ms = None
    self._live_dvr_wall_mono = None
    self._live_dvr_wall_seed_ms = 0
    self._live_is_behind = False
    self._live_lag_sec = 0
    self._live_started_at = 0.0
    self._live_started_at_known = False
    self._live_archive_url = None
    self._live_archive_created_ts = None
    self._live_archive_fetching = False
    self._live_archive_unavailable = False
    self._live_archive_gave_up = False
    self._live_archive_scale_ms = 0
    self._live_archive_scale_mono = None
    self._live_archive_pos_offset_ms = 0
    self._live_archive_anchor_ms = None
    self._live_archive_verify_target_ms = None
    self._live_archive_active = False
    self._live_archive_pending_ms = None
    self._live_archive_pending_until = 0.0
    self._live_archive_fetch_started = 0.0
    self._live_archive_enter_mono = 0.0
    self._live_archive_want_start_ms = None
    self._live_archive_target_ms = 0
    self._live_primary_stream_url = ""
    self._live_primary_backup_url = None
    self._live_archive_session_id = int(getattr(self, "_live_archive_session_id", 0) or 0) + 1
    self._bg_curr_ms = 0
    self._bg_total_ms = 0
    self._hide_behind_live_tooltip()

def _get_live_dvr_timing(self):
    import time
    now_m = time.monotonic()
    srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
    stats = {"buf_ms": 0, "pruned_ms": 0, "seed_ms": 0, "last_ingest_mono": 0.0, "seg_count": 0}
    if srv is not None and hasattr(srv, "get_live_dvr_stats") and not getattr(self, "_live_archive_active", False):
        try:
            stats = srv.get_live_dvr_stats("main")
        except Exception:
            pass

    pruned_ms = int(stats.get("pruned_ms") or 0)
    buf_ms = int(stats.get("buf_ms") or 0)
    seg_count = int(stats.get("seg_count") or 0)

    eng_total_ms = int(getattr(self, "_bg_total_ms", 0) or 0)
    eng_curr_ms = int(getattr(self, "_bg_curr_ms", 0) or 0)
    playable_total_ms = pruned_ms + max(buf_ms, eng_total_ms)

    # Uptime reale della diretta Twitch (continua a scorrere sempre, anche in pausa/rewind)
    started_at = float(getattr(self, "_live_started_at", 0.0) or 0.0)
    if started_at > 1000000000.0:
        self._live_started_at_known = True
    uptime_ms = max(0, int((time.time() - started_at) * 1000.0)) if started_at > 0.0 else playable_total_ms

    # Stato 3: Archivio Live in corso (rewind fino all'inizio della diretta 00:00:00)
    if getattr(self, "_live_archive_active", False):
        abs_curr_ms = max(0, _archive_norm_curr(self, now_m, display=True))
        # Durata del player: tolto lo scarto noto; se resta impossibile (oltre la durata reale della live) si ignora,
        # altrimenti la scala della timeline esplode e il cursore finisce in fondo.
        eng_total_eff = _archive_norm_total(self, eng_total_ms)
        known_up = started_at > 1000000000.0
        up_eff = uptime_ms if known_up else 0
        if known_up and eng_total_eff > up_eff + _ARCH_OFFSET_MIN_MS:
            eng_total_eff = 0
        _sc0 = int(getattr(self, "_live_archive_scale_ms", 0) or 0)
        if _sc0 > 0:
            _el0 = int(max(0.0, now_m - float(getattr(self, "_live_archive_scale_mono", now_m) or now_m)) * 1000.0)
            if eng_total_eff > _sc0 + _el0 + _ARCH_OFFSET_MIN_MS:
                eng_total_eff = 0
        # Scala stabile: se durata del player o inizio live non sono (ancora) noti non deve collassare su "posizione
        # corrente" (cursore in fondo mentre si guarda un punto vecchio). Si riparte dalla scala usata al click.
        scale_c = int(getattr(self, "_live_archive_scale_ms", 0) or 0)
        scale_m = getattr(self, "_live_archive_scale_mono", None)
        if scale_c > 0 and scale_m is not None:
            scale_c += int(max(0.0, now_m - float(scale_m)) * 1000.0)
        display_total_ms = max(abs_curr_ms, up_eff, eng_total_eff, scale_c)
        raw_lag_ms = max(0, display_total_ms - abs_curr_ms)
        is_behind = True
        lag_sec = max(1, int(round(raw_lag_ms / 1000.0)))
        self._live_is_behind = is_behind
        self._live_lag_sec = lag_sec
        return abs_curr_ms, max(abs_curr_ms, eng_total_eff), display_total_ms, 0, is_behind, lag_sec, abs_curr_ms, display_total_ms

    display_total_ms = max(playable_total_ms, uptime_ms)
    self._live_uptime_label_sec = None
    if _archive_unusable(self) and uptime_ms > 0:
        # Senza archivio utilizzabile e' raggiungibile solo il buffer DVR locale (max 30 min): scalare la timeline sull'intera
        # durata della diretta (es. 28h) la schiaccia in pochi pixel a destra e ogni trascinamento sembra "fermo alla fine".
        window_ms = max(buf_ms, eng_total_ms, 1)
        if display_total_ms > window_ms + 5000:
            self._live_uptime_label_sec = int(display_total_ms // 1000)
            display_total_ms = window_ms

    pending_arch_ms = getattr(self, "_live_archive_pending_ms", None)
    if pending_arch_ms is not None:
        pend_until = float(getattr(self, "_live_archive_pending_until", 0.0) or 0.0)
        if pend_until > 0.0 and now_m > pend_until:
            # Recupero archivio fallito/bloccato: sblocca la timeline e ripiega sul buffer DVR locale
            self._live_archive_pending_ms = None
            self._live_archive_pending_until = 0.0
            pending_arch_ms = None
            try:
                self.after(0, self._fallback_seek_earliest_local_dvr)
            except Exception:
                pass
    if pending_arch_ms is not None:
        abs_curr_ms = max(0, min(display_total_ms, int(pending_arch_ms)))
        raw_lag_ms = max(0, display_total_ms - abs_curr_ms)
        is_behind = raw_lag_ms >= 1500
        lag_sec = max(1, int(round(raw_lag_ms / 1000.0))) if is_behind else 0
        self._live_is_behind = is_behind
        self._live_lag_sec = lag_sec
        return abs_curr_ms, playable_total_ms, display_total_ms, pruned_ms, is_behind, lag_sec, abs_curr_ms, display_total_ms

    is_paused = bool(getattr(self, "is_paused", False))
    seek_locked = now_m < float(getattr(self, "_live_seek_lock_until", 0.0) or 0.0)

    # Stato 2: Timeshift locale su buffer DVR SSD (/live_dvr/main.m3u8)
    if getattr(self, "_live_dvr_active", False):
        total_ing_ms = pruned_ms + buf_ms
        pts_diff = getattr(self, "_live_dvr_pts_diff_ms", None)
        ing_end_ms = (total_ing_ms + int(pts_diff)) if (pts_diff is not None and total_ing_ms > 0) else 0
        base_end_ms = max(eng_total_ms, ing_end_ms) if eng_total_ms > 0 else max(buf_ms, ing_end_ms)
        if int(getattr(self, "_live_dvr_end_seed_ms", 0) or 0) <= 0 or base_end_ms > int(getattr(self, "_live_dvr_end_seed_ms", 0) or 0) + 200:
            self._live_dvr_end_seed_ms = base_end_ms
            self._live_dvr_end_mono = now_m
        # Ancoraggio continuo 1.0x per assorbire il dente di sega (+/-1s) degli arrivi discreti HLS ogni 2s
        wall_seed = int(getattr(self, "_live_dvr_wall_seed_ms", 0) or 0)
        wall_mono = getattr(self, "_live_dvr_wall_mono", None)
        if wall_seed <= 0 or wall_mono is None or base_end_ms > wall_seed + int(max(0.0, now_m - float(wall_mono)) * 1000.0):
            self._live_dvr_wall_seed_ms = base_end_ms
            self._live_dvr_wall_mono = now_m
            est_end_ms = base_end_ms
        else:
            wall_now = wall_seed + int(max(0.0, now_m - float(wall_mono)) * 1000.0)
            if wall_now > base_end_ms + 2200:
                # Tra un chunk HLS da 2s e il successivo non superare mai +2.0s sopra il buffer reale
                self._live_dvr_wall_seed_ms = base_end_ms + 2000
                self._live_dvr_wall_mono = now_m
                est_end_ms = self._live_dvr_wall_seed_ms
            else:
                est_end_ms = max(base_end_ms, wall_now)
        live_head_ms = pruned_ms + max(0, est_end_ms - 1500)

        waiting_seek = getattr(self, "_live_dvr_want_end_dist_ms", None) is not None
        if is_paused:
            if getattr(self, "_live_pause_started_mono", None) is None:
                self._live_pause_started_mono = now_m
                self._live_pause_base_lag_ms = max(1500, int(getattr(self, "_live_dvr_target_behind_ms", 0) or 0) or max(1500, (est_end_ms - 1500) - eng_curr_ms))
            paused_ms = int((now_m - float(self._live_pause_started_mono)) * 1000.0)
            raw_lag_ms = int(getattr(self, "_live_pause_base_lag_ms", 0) or 0) + paused_ms
            self._live_dvr_target_behind_ms = raw_lag_ms
        elif waiting_seek or seek_locked:
            self._live_pause_started_mono = None
            raw_lag_ms = max(1500, int(getattr(self, "_live_dvr_target_behind_ms", 10000) or 10000))
        else:
            self._live_pause_started_mono = None
            dist_from_end_ms = max(0, est_end_ms - eng_curr_ms)
            raw_lag_ms = max(1500, dist_from_end_ms - 1500)
            self._live_dvr_target_behind_ms = raw_lag_ms

        is_behind = True
        lag_sec = max(1, int(round(raw_lag_ms / 1000.0)))
        display_curr_ms = max(0, display_total_ms - (lag_sec * 1000))
        dvr_span_ms = max(buf_ms, eng_total_ms, 1)
        earliest_eng_ms = max(0, est_end_ms - dvr_span_ms)
        abs_curr_ms = pruned_ms + max(0, est_end_ms - 1500 - raw_lag_ms - earliest_eng_ms)
        self._live_is_behind = is_behind
        self._live_lag_sec = lag_sec
        return display_curr_ms, max(playable_total_ms, pruned_ms + est_end_ms), display_total_ms, pruned_ms, is_behind, lag_sec, abs_curr_ms, pruned_ms + max(0, buf_ms - 1500)

    # Stato 1: Diretta live nativa (/stream/main.m3u8 via CDN diretto — zero proxy chunk)
    # In diretta il badge resta sempre LIVE (mai INDIETRO per jitter/buffering transitori)
    live_head_ms = pruned_ms + max(0, buf_ms - 1500)
    if is_paused:
        if getattr(self, "_live_pause_started_mono", None) is None:
            self._live_pause_started_mono = now_m
    else:
        self._live_pause_started_mono = None
    self._live_stall_prev_curr_ms = eng_curr_ms if eng_curr_ms > 0 else -1
    self._live_stall_frozen_since = None
    is_behind = False
    raw_lag_ms = 0
    lag_sec = 0
    display_curr_ms = display_total_ms
    abs_curr_ms = max(pruned_ms, live_head_ms)

    self._live_is_behind = False
    self._live_lag_sec = 0
    return display_curr_ms, playable_total_ms, display_total_ms, pruned_ms, is_behind, lag_sec, abs_curr_ms, live_head_ms

def _format_lag_text(lag_sec):
    """Testo del ritardo: secondi (<1 min), minuti (<1 h), altrimenti 06h 53m 20s."""
    t = max(1, int(lag_sec or 1))
    if t < 60:
        return f"Sei in ritardo di {t} second{'o' if t == 1 else 'i'} rispetto alla diretta"
    if t < 3600:
        m = t // 60
        return f"Sei in ritardo di {m} minut{'o' if m == 1 else 'i'} rispetto alla diretta"
    h, r = divmod(t, 3600)
    m, sec = divmod(r, 60)
    return f"Sei in ritardo di {h:02d}h {m:02d}m {sec:02d}s rispetto alla diretta"


def _update_live_badge_state(self):
    lbl = getattr(self, "badge_live_lbl", None)
    if lbl is None or not lbl.winfo_exists():
        return
    is_vod = bool(getattr(self, "is_playing_vod", False))
    if is_vod:
        lbl.configure(text="VOD", fg_color=THEME["accent"], text_color="#FFFFFF", cursor="arrow")
        self._hide_behind_live_tooltip()
        return
    # In modalità live il badge resta sempre LIVE (mai INDIETRO)
    self._live_is_behind = False
    self._live_lag_sec = 0
    lbl.configure(text="LIVE", fg_color=THEME["live_red"], text_color="#FFFFFF", cursor="hand2")
    self._hide_behind_live_tooltip()

def _show_behind_live_tooltip(self, event=None):
    if getattr(self, "is_playing_vod", False) or not getattr(self, "_live_is_behind", False):
        self._hide_behind_live_tooltip()
        return
    try:
        lag_sec = max(1, int(getattr(self, "_live_lag_sec", 1) or 1))
        txt = _format_lag_text(lag_sec)
        is_new_tip = False
        tip = getattr(self, "_behind_live_tip_win", None)
        if tip is None or not tip.winfo_exists():
            is_new_tip = True
            tip = tk.Toplevel(self)
            tip.overrideredirect(True)
            tip.attributes("-topmost", True)
            tip.configure(bg="#EAB308")
            inner = tk.Frame(tip, bg="#070C1B", padx=10, pady=6)
            inner.pack(padx=1, pady=1)
            lbl = tk.Label(
                inner, text=txt, bg="#070C1B", fg="#FDE047",
                font=("Segoe UI", 10, "bold")
            )
            lbl.pack()
            self._behind_live_tip_win = tip
            self._behind_live_tip_lbl = lbl
        else:
            cancel_widget_anim(tip)
            tip._twixy_closing = False
            tip.attributes("-alpha", 1.0)
            self._behind_live_tip_lbl.configure(text=txt)

        tip.update_idletasks()
        tw = max(tip.winfo_reqwidth(), 160)
        th = max(tip.winfo_reqheight(), 28)
        if event is not None and hasattr(event, "x_root") and hasattr(event, "y_root"):
            px, py = int(event.x_root), int(event.y_root)
        else:
            px = int(self.winfo_pointerx())
            py = int(self.winfo_pointery())
        self._behind_live_tip_xy = (px, py)
        sw = self.winfo_screenwidth()
        x = max(8, min(sw - tw - 8, px - (tw // 2)))
        y = max(4, py - th - 14)
        if is_new_tip:
            tip.geometry(f"+{x}+{y}")
            from .layout import _make_win32_clickthrough
            _make_win32_clickthrough(tip)
            tip.deiconify()
            tip.lift()
            animate_toplevel_pop_in(tip, start_dy=10, duration_ms=105, start_alpha=0.1)
        elif getattr(tip, "_twixy_anim_job", None) is None:
            tip.geometry(f"+{x}+{y}")
            tip.deiconify()
            tip.lift()

        if not getattr(self, "_behind_tip_refresh_id", None):
            def _tick_tip():
                self._behind_tip_refresh_id = None
                w = getattr(self, "_behind_live_tip_win", None)
                try:
                    from .player_hud import _is_app_or_hud_foreground
                    fg_ok = _is_app_or_hud_foreground(self)
                except Exception:
                    fg_ok = True
                if w is None or not w.winfo_exists() or not getattr(self, "_live_is_behind", False) or getattr(self, "is_playing_vod", False) or not fg_ok:
                    self._hide_behind_live_tooltip()
                    return
                try:
                    ls = max(1, int(getattr(self, "_live_lag_sec", 1) or 1))
                    self._behind_live_tip_lbl.configure(
                        text=_format_lag_text(ls)
                    )
                    self._behind_tip_refresh_id = self.after(300, _tick_tip)
                except Exception:
                    pass
            self._behind_tip_refresh_id = self.after(300, _tick_tip)
    except Exception:
        pass

def _hide_behind_live_tooltip(self):
    tid = getattr(self, "_behind_tip_refresh_id", None)
    if tid:
        try:
            self.after_cancel(tid)
        except Exception:
            pass
        self._behind_tip_refresh_id = None
    tip = getattr(self, "_behind_live_tip_win", None)
    self._behind_live_tip_win = None
    self._behind_live_tip_lbl = None
    if tip is not None:
        animate_toplevel_pop_out(tip, end_dy=8, duration_ms=80)

def _on_live_badge_click(self):
    if getattr(self, "is_playing_vod", False) or not getattr(self, "current_channel", ""):
        return
    self._jump_to_live_edge(force=True)

def _request_live_archive_at(self, target_display_ms):
    """Mette in attesa (con scadenza) la richiesta di andare su un punto dell'archivio live e avvia il recupero se serve."""
    import time, threading
    if _archive_unusable(self):
        return
    now_m = time.monotonic()
    self._live_archive_pending_ms = int(target_display_ms)
    self._live_archive_pending_until = now_m + 15.0
    self._live_seek_lock_until = now_m + 3.5
    self._live_user_timeshifted = True
    ch_now = getattr(self, "current_channel", "")
    sid_now = int(getattr(self, "_live_archive_session_id", 0) or 0)
    fetching = bool(getattr(self, "_live_archive_fetching", False))
    started = float(getattr(self, "_live_archive_fetch_started", 0.0) or 0.0)
    stale = fetching and (now_m - started) > 20.0
    if ch_now and (not fetching or stale):
        if stale:
            self._live_archive_fetching = False
        try:
            self._cached_quality_str = str(self.quality_var.get() or "") if getattr(self, "quality_var", None) else ""
        except Exception:
            pass
        threading.Thread(target=lambda c=ch_now, s=sid_now: self._fetch_live_archive_sync(c, s), daemon=True).start()

def _on_archive_playback_failed(self):
    """Archivio live non riproducibile subito dopo l'ingresso: ripiega sul DVR locale invece di buttare l'utente sul live."""
    import time
    try:
        if getattr(self, "_live_archive_active", False):
            if True:
                srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
                buf_ms = int((srv.get_live_dvr_stats("main") or {}).get("buf_ms") or 0) if (srv is not None and hasattr(srv, "get_live_dvr_stats")) else 0
                self._live_archive_unavailable = True
                self._live_archive_gave_up = True
                self._live_archive_url = None
                self._live_archive_active = False
                if buf_ms >= 2500 and self._enter_live_dvr_behind(buf_ms):
                    return
    except Exception:
        pass
    # force=True: _live_archive_active e' gia' False qui, senza forzare il player resterebbe sull'archivio mentre
    # l'interfaccia crede di essere sul live (cursore e timer in fondo, video vecchio).
    self._jump_to_live_edge(force=True)

def _enter_live_archive_at(self, target_ms):
    import time
    archive_url = getattr(self, "_live_archive_url", None)
    if not archive_url or getattr(self, "_live_archive_gave_up", False):
        return False
    target_ms = max(0, int(target_ms))
    try:
        # Memorizza la scala della timeline al momento del click (vedi _get_live_dvr_timing, stato archivio)
        _sc = int(self._get_live_dvr_timing()[2])
        if _sc > 0:
            self._live_archive_scale_ms = _sc
            self._live_archive_scale_mono = time.monotonic()
    except Exception:
        pass
    self._live_dvr_active = False
    self._live_dvr_want_start_ms = None
    self._live_dvr_want_end_dist_ms = None
    self._live_dvr_target_behind_ms = 0
    self._live_dvr_verify_dist_sec = None
    self._live_dvr_verify_until = 0.0
    self._live_dvr_verify_attempts = 0
    self._live_dvr_jump_candidate = None
    self._live_dvr_paused_pos_ms = 0
    self._live_dvr_resume_target_ms = 0
    self._live_dvr_resume_until = 0.0
    self._live_dvr_vlc_prog_t = -1
    self._live_dvr_vlc_prog_mono = 0.0
    self._live_dvr_vlc_unstick_ts = 0.0
    self._live_dvr_end_seed_ms = 0
    self._live_dvr_end_mono = None
    self._live_dvr_pts_diff_ms = None
    self._live_dvr_clock_offset_ms = 0
    self._live_dvr_prev_raw_t_ms = -1
    self._live_dvr_curr_seed_ms = 0
    self._live_dvr_curr_mono = None
    self._live_pause_started_mono = None
    self._live_stall_frozen_since = None
    self._live_archive_active = True
    self._live_archive_last_enter_mono = time.monotonic()
    self._live_archive_throttle_seq = int(getattr(self, "_live_archive_throttle_seq", 0) or 0) + 1
    self._live_archive_restart_pending = False
    self._live_archive_seek_queued = None
    self._live_archive_seek_raw = None
    self._live_archive_ready_mono = None
    self._live_archive_enter_raw = target_ms
    _archive_set_anchor(self, target_ms)
    self._live_archive_pending_ms = None
    self._live_archive_pending_until = 0.0
    self._live_archive_enter_mono = time.monotonic()
    self._live_archive_watch_done = False
    self._live_archive_entry_target_ms = target_ms
    self._live_archive_verify_target_ms = target_ms
    self._live_archive_verify_mono = time.monotonic()
    self._live_archive_verify_stage = 0
    if getattr(self, "_live_archive_internal_retry", False):
        self._live_archive_internal_retry = False
    else:
        self._live_archive_verify_retries = 0
    self._live_archive_tick_token = int(getattr(self, "_live_archive_tick_token", 0) or 0) + 1
    _dvr_log(f"enter_archive target_ms={target_ms}")
    try:
        self.after(1500, lambda t=self._live_archive_tick_token: _archive_tick(self, t))
    except Exception:
        pass
    self._live_archive_want_start_ms = target_ms
    self._live_archive_want_set_mono = 0.0
    self._live_archive_want_tries = 0
    self._live_archive_target_ms = target_ms
    self._live_user_timeshifted = True
    self._live_seek_lock_until = time.monotonic() + 1.5
    self._bg_curr_ms = target_ms
    srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
    if srv is not None:
        srv._force_next_is_vod = True
    if getattr(self, "is_paused", False):
        self.is_paused = False
        try:
            self._sync_play_pause_buttons()
        except Exception:
            pass
    req_id = getattr(self, "_stream_request_id", 0)
    try:
        self._play_url(archive_url, start_time_ms=target_ms, backup_url=None, req_id=req_id)
    except TypeError:
        self._play_url(archive_url, start_time_ms=target_ms, backup_url=None)
    self._update_live_badge_state()
    self._sync_live_time_widgets()
    return True

def _enter_live_dvr_behind(self, want_behind_ms):
    import random, time
    srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
    if srv is None or not hasattr(srv, "get_live_dvr_stats"):
        return False
    stats = srv.get_live_dvr_stats("main")
    pruned_ms = int(stats.get("pruned_ms") or 0)
    buf_ms = int(stats.get("buf_ms") or 0)
    seg_count = int(stats.get("seg_count") or 0)
    if seg_count <= 0 or buf_ms < 2500:
        return False
    now_m = time.monotonic()
    max_behind_ms = max(2500, buf_ms - 1800)
    actual_behind_ms = max(2500, min(max_behind_ms, int(want_behind_ms)))
    start_dvr_offset_ms = max(0, (buf_ms - 1500) - actual_behind_ms)

    self._live_dvr_active = True
    self._live_archive_active = False
    self._live_archive_pending_ms = None
    self._live_archive_want_start_ms = None
    self._live_dvr_want_start_ms = None
    self._live_dvr_target_behind_ms = actual_behind_ms
    self._live_dvr_want_end_dist_ms = actual_behind_ms + 1500
    self._live_dvr_enter_mono = now_m
    self._live_dvr_verify_dist_sec = None
    self._live_dvr_verify_until = 0.0
    self._live_dvr_verify_attempts = 0
    self._live_dvr_jump_candidate = None
    self._live_dvr_paused_pos_ms = 0
    self._live_dvr_resume_target_ms = 0
    self._live_dvr_resume_until = 0.0
    self._live_dvr_vlc_prog_t = -1
    self._live_dvr_vlc_prog_mono = 0.0
    self._live_dvr_vlc_unstick_ts = 0.0
    self._live_dvr_end_seed_ms = buf_ms
    self._live_dvr_end_mono = now_m
    self._live_dvr_wall_seed_ms = 0
    self._live_dvr_wall_mono = None
    self._live_dvr_pts_diff_ms = None
    self._live_dvr_clock_offset_ms = 0
    self._live_dvr_prev_raw_t_ms = -1
    self._live_dvr_curr_seed_ms = 0
    self._live_dvr_curr_mono = None
    self._live_user_timeshifted = True
    self._live_pause_started_mono = None
    self._live_stall_frozen_since = None
    self._live_seek_lock_until = now_m + 3.0
    self._live_is_behind = True
    self._live_lag_sec = max(1, int(round(actual_behind_ms / 1000.0)))
    self._bg_curr_ms = start_dvr_offset_ms
    self._bg_total_ms = buf_ms
    if getattr(self, "is_paused", False):
        self.is_paused = False
        try:
            self._sync_play_pause_buttons()
        except Exception:
            pass

    _dvr_log(f"enter_dvr_behind want={want_behind_ms} actual={actual_behind_ms} buf_ms={buf_ms} seg_count={seg_count}")
    dvr_url = f"http://127.0.0.1:{srv.port}/live_dvr/main.m3u8?r={random.randint(1000, 9999)}"
    req_id = getattr(self, "_stream_request_id", 0)
    # Avvia sempre da start_time_ms=0: la telemetria esegue seek esatto relativo alla fine reale del buffer (no --start HLS drift)
    try:
        self._play_url(dvr_url, start_time_ms=0, backup_url=None, req_id=req_id)
    except TypeError:
        self._play_url(dvr_url, start_time_ms=0, backup_url=None)
    self._update_live_badge_state()
    self._sync_live_time_widgets()
    return True

def _fallback_seek_earliest_local_dvr(self):
    import time
    _dvr_log("fallback_seek_earliest_local_dvr")
    self._live_archive_pending_ms = None
    self._live_archive_pending_until = 0.0
    # L'archivio non e' arrivato/utilizzabile: da qui in poi la timeline si scala sul solo buffer locale.
    # Senza questo flag lo slider restava sui 28h e ogni drag rilanciava l'attesa archivio (stato "fantasma").
    self._live_archive_unavailable = True
    self._live_archive_gave_up = True
    self._live_archive_fetching = False
    if getattr(self, "_live_archive_active", False):
        return
    try:
        srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
        buf_ms = int((srv.get_live_dvr_stats("main") or {}).get("buf_ms") or 0) if srv is not None else 0
        if not getattr(self, "_live_dvr_active", False) and buf_ms >= 2500:
            if self._enter_live_dvr_behind(buf_ms):
                return
        if getattr(self, "_live_dvr_active", False):
            self._live_dvr_target_behind_ms = max(2500, buf_ms - 1800)
            self._live_dvr_clock_offset_ms = 0
            self._live_dvr_curr_seed_ms = 0
            self._live_dvr_curr_mono = None
        self._live_seek_lock_until = time.monotonic() + 2.2
        self._live_user_timeshifted = True
        self._bg_curr_ms = 0
        if "MPV" in str(self.engine_var.get()) and getattr(self, "mpv_proc", None):
            self._send_mpv_ipc(["seek", 0.0, "absolute"])
        elif getattr(self, "vlc_player", None):
            import threading
            threading.Thread(target=lambda: self.vlc_player.set_time(0), daemon=True).start()
        self._sync_live_time_widgets()
    except Exception:
        pass

def _jump_to_live_edge(self, force=False):
    import time
    _dvr_log("jump_to_live_edge")
    try:
        self._cancel_seek_accum()
        was_archive = bool(getattr(self, "_live_archive_active", False))
        was_dvr = bool(getattr(self, "_live_dvr_active", False))
        was_paused = bool(getattr(self, "is_paused", False))
        self._live_archive_active = False
        self._live_archive_anchor_ms = None
        self._live_archive_throttle_seq = int(getattr(self, "_live_archive_throttle_seq", 0) or 0) + 1
        self._live_archive_restart_pending = False
        self._live_archive_seek_queued = None
        self._live_archive_seek_raw = None
        self._live_dvr_active = False
        self._live_archive_pending_ms = None
        self._live_archive_want_start_ms = None
        self._live_dvr_want_start_ms = None
        self._live_dvr_want_end_dist_ms = None
        self._live_dvr_target_behind_ms = 0
        self._live_dvr_verify_dist_sec = None
        self._live_dvr_verify_until = 0.0
        self._live_dvr_end_seed_ms = 0
        self._live_dvr_end_mono = None
        self._live_dvr_pts_diff_ms = None
        self._live_dvr_clock_offset_ms = 0
        self._live_dvr_prev_raw_t_ms = -1
        self._live_dvr_curr_seed_ms = 0
        self._live_dvr_curr_mono = None
        self._live_pause_started_mono = None
        self._live_stall_prev_curr_ms = -1
        self._live_stall_frozen_since = None
        now_m = time.monotonic()
        self._live_seek_lock_until = now_m + 2.5
        self._live_user_timeshifted = False
        self._live_first_pos_mono = None
        self._live_head_seed_ms = None
        self._live_head_seed_mono = None
        self._live_tail_gap_ms = None
        self._live_dvr_wall_mono = None
        self._live_dvr_wall_seed_ms = 0
        self._live_is_behind = False
        self._live_lag_sec = 0
        self._bg_curr_ms = 0
        if was_paused:
            try:
                self.is_paused = False
                self._sync_play_pause_buttons()
            except Exception:
                pass
        try:
            from .ad_stripper_dvr import get_live_reopen_source
            primary_url, bk_url, _src_tag = get_live_reopen_source(self)
        except Exception:
            primary_url = getattr(self, "_live_primary_stream_url", "")
            bk_url = getattr(self, "_live_primary_backup_url", None)
        if force or was_archive or was_dvr or was_paused or not getattr(self, "_bg_is_playing", True):
            if primary_url:
                req_id = getattr(self, "_stream_request_id", 0)
                try:
                    self._play_url(primary_url, start_time_ms=0, backup_url=bk_url, req_id=req_id)
                except TypeError:
                    self._play_url(primary_url, start_time_ms=0, backup_url=bk_url)
            elif getattr(self, "current_channel", ""):
                self.start_live_stream(self.current_channel, dict(self.current_stream_info or {}))
        self._update_live_badge_state()
        self._sync_live_time_widgets()
    except Exception:
        pass

def _format_live_timer_text(self, curr_sec, total_sec, is_behind, force_both=False):
    """In diretta mostra SOLO la durata live (centrata nello spazio fisso); dietro o in hold mostra 'pos / durata'."""
    known = bool(getattr(self, "_live_started_at_known", False))
    up_sec = getattr(self, "_live_uptime_label_sec", None)
    if up_sec:
        curr_sec = max(0, int(up_sec) - max(0, int(total_sec) - int(curr_sec)))
        total_sec = int(up_sec)
    if is_behind or force_both:
        if not known and not is_behind and int(total_sec or 0) <= 1:
            return "--:--:-- / --:--:--"
        return f"{_state.core.format_seconds_hms(curr_sec)} / {_state.core.format_seconds_hms(total_sec)}"
    if not known:
        return "--:--:--"
    return f"{_state.core.format_seconds_hms(total_sec)}"


def _redesigned_sync_live_time(self, *args, **kwargs):
    try:
        if getattr(self, "is_playing_vod", False):
            return
        if not getattr(self, "current_channel", ""):
            return
        _archive_watchdog(self)
        curr_ms, playable_total_ms, display_total_ms, _pruned_ms, is_behind, _lag, _abs_ms, _head_ms = self._get_live_dvr_timing()
        total_sec = max(1, int(display_total_ms // 1000))
        curr_sec = max(0, min(total_sec, int(curr_ms // 1000))) if is_behind else total_sec
        pos = (min(1000.0, max(0.0, (curr_sec / float(total_sec)) * 1000.0)) if is_behind else 1000.0) if total_sec > 0 else 1000.0
        holding = bool(getattr(self, "seeking_drag", False))
        if not holding:
            if getattr(self, "seek_slider", None) and self.seek_slider.winfo_exists():
                self.seek_slider.set(pos)
            if getattr(self, "fs_seek_slider", None) and self.fs_seek_slider.winfo_exists():
                self.fs_seek_slider.set(pos)
            txt = _format_live_timer_text(self, curr_sec, total_sec, is_behind, force_both=False)
        else:
            sl = self.fs_seek_slider if (getattr(self, "is_fullscreen", False) and getattr(self, "fs_hud_visible", False) and getattr(self, "fs_seek_slider", None)) else getattr(self, "seek_slider", None)
            drag_pos = float(sl.get()) if (sl is not None and sl.winfo_exists()) else pos
            drag_sec = max(0, min(total_sec, int(round((max(0.0, min(1000.0, drag_pos)) / 1000.0) * total_sec))))
            txt = _format_live_timer_text(self, drag_sec, total_sec, is_behind, force_both=True)
        if getattr(self, "time_lbl", None) and self.time_lbl.winfo_exists():
            self.time_lbl.configure(text=txt)
        if getattr(self, "fs_time_lbl", None) and self.fs_time_lbl.winfo_exists():
            self.fs_time_lbl.configure(text=txt)
        self._update_live_badge_state()
        from .saved_vods import save_current_media_progress, update_active_saved_vod_progress_ui
        update_active_saved_vod_progress_ui(self, curr_sec=curr_sec, total_sec=total_sec)
        save_current_media_progress(self, force=False)
    except Exception:
        pass


_VOD_OFFSET_MIN_MS = 600000
_VOD_LEARN_WINDOW_S = 40.0


def _vod_session_check(self, now_m=None):
    """Azzera lo stato di lettura quando parte un nuovo VOD (chiave: richiesta stream + istante di avvio)."""
    import time
    if now_m is None:
        now_m = time.monotonic()
    key = (int(getattr(self, "_stream_request_id", 0) or 0), float(getattr(self, "_vod_started_at", 0.0) or 0.0))
    if getattr(self, "_vod_sess_key", None) != key:
        self._vod_sess_key = key
        self._vod_sess_mono = now_m
        res_anchor = max(0, int(getattr(self, "_vod_resume_target_sec", 0) or 0) * 1000)
        self._vod_anchor_ms = res_anchor
        self._vod_anchor_mono = now_m
        self._vod_anchor_last = now_m
        self._vod_user_seeked = bool(res_anchor > 0)
        self._vod_pos_offset_ms = 0
        self._vod_off_cand = None
        self._vod_off_hits = 0
        self._vod_off_last_mono = 0.0


def _vod_set_anchor(self, ms):
    """Punto logico richiesto dall'utente (seek): da qui si calcola la posizione attesa."""
    import time
    _vod_session_check(self)
    now_m = time.monotonic()
    self._vod_anchor_ms = max(0, int(ms))
    self._vod_anchor_mono = now_m
    self._vod_anchor_last = now_m
    self._vod_user_seeked = True


def _vod_expected_ms(self, now_m):
    a_ms = int(getattr(self, "_vod_anchor_ms", 0) or 0)
    a_m = float(getattr(self, "_vod_anchor_mono", now_m) or now_m)
    last = float(getattr(self, "_vod_anchor_last", a_m) or a_m)
    if getattr(self, "is_paused", False):
        a_m += max(0.0, now_m - last)  # in pausa la posizione attesa non avanza
        self._vod_anchor_mono = a_m
    self._vod_anchor_last = now_m
    return int(a_ms + max(0.0, now_m - a_m) * 1000.0)


def _vod_norm_curr_ms(self, now_m=None):
    """Posizione corrente del VOD sulla scala logica, senza lo scarto fisso che il player a volte riporta."""
    import time
    if now_m is None:
        now_m = time.monotonic()
    _vod_session_check(self, now_m)
    exp = _vod_expected_ms(self, now_m)
    # Durante il buffering subito dopo un seek, resta ancorato al punto richiesto senza far scattare indietro slider/chat
    if now_m < float(getattr(self, "_vod_seek_lock_until", 0.0) or 0.0):
        return exp
    raw = int(getattr(self, "_bg_curr_ms", 0) or 0)
    off = int(getattr(self, "_vod_pos_offset_ms", 0) or 0)
    cur = max(0, raw - off) if off > 0 else raw
    known_ms = _vod_known_total_sec(self) * 1000
    # Se la posizione riportata rientra nella durata reale del VOD (es. ripresa salvata a 4h52m), non e' mai uno scarto PTS!
    if cur - exp < _VOD_OFFSET_MIN_MS or (off <= 0 and known_ms > 0 and cur <= known_ms + 120000):
        return cur
    # Lettura impossibile (molto oltre il punto atteso): e' lo scarto del player, non la posizione vera.
    # Lo scarto si impara una sola volta, solo all'inizio del VOD e prima di qualsiasi salto dell'utente.
    in_window = (now_m - float(getattr(self, "_vod_sess_mono", now_m) or now_m)) <= _VOD_LEARN_WINDOW_S
    if off <= 0 and in_window and not getattr(self, "_vod_user_seeked", False) \
            and now_m - float(getattr(self, "_vod_off_last_mono", 0.0) or 0.0) >= 1.0:
        self._vod_off_last_mono = now_m
        cand = getattr(self, "_vod_off_cand", None)
        tot = raw - exp
        if cand is not None and abs(tot - int(cand)) <= 15000:
            self._vod_off_hits = int(getattr(self, "_vod_off_hits", 0) or 0) + 1
        else:
            self._vod_off_hits = 1
        self._vod_off_cand = int(tot)
        if self._vod_off_hits >= 3:
            self._vod_pos_offset_ms = int(tot)
            _dvr_log(f"vod: scarto posizione player rilevato = {int(tot)} ms")
    return exp


def _vod_known_total_sec(self):
    return int(max(
        getattr(self, "current_vod_duration_sec", 0) or 0,
        getattr(self, "_redesign_vod_duration_sec", 0) or 0,
    ))


def _vod_seek_logical(self, target_ms, fallback_pct=None, *, notify_wp=True, clear_guards=True):
    """Salto nel VOD al punto logico indicato con lock anti-rimbalzo e resync immediato della chat VOD."""
    import time
    target_ms = max(0, int(target_ms))
    if clear_guards:
        # Un seek esplicito (utente o Watch-Party) annulla sempre eventuali auto-riprese/guardie precedenti,
        # altrimenti _redesigned_sync_vod_time riporterebbe il player indietro al vecchio punto!
        self._vod_resume_target_sec = 0
        self._vod_resume_guard = None
        self._vod_force_zero_pending = False
    self._bg_curr_ms = target_ms
    _vod_set_anchor(self, target_ms)
    self._vod_seek_lock_until = time.monotonic() + 3.0
    self._vod_chat_seek_seq = int(getattr(self, "_vod_chat_seek_seq", 0) or 0) + 1
    try:
        from .saved_vods import save_current_media_progress, update_active_saved_vod_progress_ui
        tot_s = int(self._get_effective_vod_total_seconds() or 0)
        update_active_saved_vod_progress_ui(self, curr_sec=int(target_ms // 1000), total_sec=tot_s)
        save_current_media_progress(self, force=True)
    except Exception:
        pass
    if notify_wp:
        try:
            from .watch_party import wp_notify_local_vod_seek
            wp_notify_local_vod_seek(self, target_ms)
        except Exception:
            pass
    if "MPV" in str(self.engine_var.get()) and getattr(self, "mpv_proc", None):
        if target_ms == 0 and fallback_pct is not None and fallback_pct > 0.01:
            self._send_mpv_ipc(["seek", float(fallback_pct) * 100.0, "absolute-percent"])
        else:
            self._send_mpv_ipc(["seek", target_ms / 1000.0, "absolute"])
        if not getattr(self, "is_paused", False):
            self._send_mpv_ipc(["set_property", "pause", False])
    elif getattr(self, "vlc_player", None):
        import threading
        want_play = not bool(getattr(self, "is_paused", False))

        def _do_vlc_seek(ms=target_ms, wp=want_play, pct=fallback_pct):
            try:
                vp = self.vlc_player
                if vp is not None:
                    v_len = int(vp.get_length() or 0)
                    if v_len > 0 or pct is None:
                        vp.set_time(ms)
                    else:
                        vp.set_position(max(0.0, min(1.0, float(pct))))
                    if wp and not vp.is_playing():
                        vp.play()
            except Exception:
                pass

        threading.Thread(target=_do_vlc_seek, daemon=True).start()


def _redesigned_get_effective_vod_total_seconds(self):
    """Durata del VOD: sui VOD di live in corso cresce dinamicamente in tempo reale col proxy locale e col player."""
    _vod_session_check(self)
    off = int(getattr(self, "_vod_pos_offset_ms", 0) or 0)
    bg_s = int(max(0, int(getattr(self, "_bg_total_ms", 0) or 0) - off) // 1000)
    proxy_tot_s = 0
    is_ongoing_ev = False
    try:
        srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
        if srv is not None and hasattr(srv, "get_vod_proxy_stats"):
            vst = srv.get_vod_proxy_stats("main") or {}
            proxy_tot_s = int(vst.get("live_total_sec") or 0)
            is_ongoing_ev = bool(vst.get("is_ongoing_event", False))
            if proxy_tot_s > 0:
                if proxy_tot_s > int(getattr(self, "current_vod_duration_sec", 0) or 0):
                    self.current_vod_duration_sec = proxy_tot_s
                if proxy_tot_s > int(getattr(self, "_redesign_vod_duration_sec", 0) or 0):
                    self._redesign_vod_duration_sec = proxy_tot_s
    except Exception:
        pass
    known_s = _vod_known_total_sec(self)
    if known_s > 0:
        # Se il VOD è di una live ancora in corso (o la crescita è entro 12h senza scarto PTS anomalo), aggiorna sempre la durata massima!
        if is_ongoing_ev or (off <= 0 and known_s < bg_s <= known_s + 43200):
            best_s = max(known_s, bg_s, proxy_tot_s)
            if best_s > known_s:
                self.current_vod_duration_sec = best_s
                self._redesign_vod_duration_sec = best_s
            return best_s
        return max(known_s, bg_s) if bg_s <= known_s + 120 else known_s
    return max(bg_s, proxy_tot_s) if max(bg_s, proxy_tot_s) > 0 else 0


def _reopen_current_vod_at(self, target_ms):
    """Riapre senza interruzioni visibili della sessione il VOD attivo esattamente a `target_ms` (es. dopo 30+ min di pausa o EOF prematuro)."""
    import time
    target_ms = max(0, int(target_ms))
    target_s = int(target_ms // 1000)
    cur_q = ""
    try:
        cur_q = str(self.quality_var.get() or "")
    except Exception:
        cur_q = ""
    quals = getattr(self, "current_qualities", None) or {}
    vod_u = quals.get(cur_q) or next(iter(quals.values()), None) or str(getattr(self, "_last_vod_play_url", "") or "")
    if not vod_u:
        return False
    self._vod_resume_target_sec = target_s
    self._vod_force_zero_pending = False
    self._bg_curr_ms = target_ms
    self._vod_pos_offset_ms = 0
    _vod_set_anchor(self, target_ms)
    self._vod_seek_lock_until = time.monotonic() + 5.0
    self._stream_request_id = int(getattr(self, "_stream_request_id", 0) or 0) + 1
    new_rid = self._stream_request_id
    try:
        self._play_url(vod_u, start_time_ms=target_ms, backup_url=None, req_id=new_rid)
    except TypeError:
        self._play_url(vod_u, start_time_ms=target_ms, backup_url=None)
    return True


def _redesigned_sync_vod_time(self, *args, **kwargs):
    import time
    # Mentre l'utente trascina il pallino della timeline, non sovrascrivere MAI time_lbl o seek_slider
    if getattr(self, "seeking_drag", False):
        return
    _state.orig._orig_sync_vod_time(self, *args, **kwargs)
    try:
        if not getattr(self, "is_playing_vod", False):
            return
        if getattr(self, "seeking_drag", False):
            return
        now_m = time.monotonic()
        play_started_at = float(getattr(self, "_vod_play_started_mono", 0.0) or 0.0)
        real_ms = int(getattr(self, "_vod_last_real_player_ms", -1))
        real_mono = float(getattr(self, "_vod_last_real_player_mono", 0.0) or 0.0)
        has_real_pos = (play_started_at > 0.0 and real_mono >= play_started_at and real_ms >= 0)

        # Ripresa automatica dal punto salvato: verifica la posizione REALE riportata dal player
        # senza bruciare tentativi finche' il player non ha realmente aperto il VOD (es. VOD 7h o live in corso)
        resume_target_s = int(getattr(self, "_vod_resume_target_sec", 0) or 0)
        if resume_target_s >= 1:
            started_at = float(getattr(self, "_vod_started_at", 0.0) or 0.0)
            elapsed_open = now_m - started_at
            if elapsed_open > 50.0:
                self._vod_resume_target_sec = 0
            elif play_started_at > 0.0:
                elapsed_play = now_m - play_started_at
                attempts = int(getattr(self, "_vod_resume_attempts", 0) or 0)
                last_try = float(getattr(self, "_vod_resume_last_try_mono", 0.0) or 0.0)
                off_ms = int(getattr(self, "_vod_pos_offset_ms", 0) or 0)
                eff_real_s = int(max(0, (real_ms - off_ms) // 1000)) if (has_real_pos and off_ms > 0) else (real_ms // 1000 if has_real_pos else -1)
                if has_real_pos and abs(eff_real_s - resume_target_s) <= 15:
                    # Il player e' realmente atterrato sul minutaggio salvato!
                    self._vod_resume_target_sec = 0
                    self._vod_force_zero_pending = False
                    self._bg_curr_ms = real_ms
                    _vod_set_anchor(self, real_ms if off_ms <= 0 else max(0, real_ms - off_ms))
                    self._vod_chat_seek_seq = int(getattr(self, "_vod_chat_seek_seq", 0) or 0) + 1
                elif has_real_pos and attempts < 6 and (now_m - last_try) >= 1.8:
                    self._vod_resume_attempts = attempts + 1
                    self._vod_resume_last_try_mono = now_m
                    self._vod_force_zero_pending = False
                    self._vod_pos_offset_ms = 0
                    eff_tot = int(self._get_effective_vod_total_seconds() or 0)
                    pct = (resume_target_s / float(eff_tot)) if eff_tot > 0 else None
                    _vod_seek_logical(self, resume_target_s * 1000, fallback_pct=pct, notify_wp=False, clear_guards=False)
                    return
                elif (not has_real_pos) and elapsed_play >= 6.0 and (now_m - last_try) >= 3.5:
                    # Nudge gentile se il player impiega >6s senza segnalare time-pos, senza consumare attempts reali
                    self._vod_resume_last_try_mono = now_m
                    eff_tot = int(self._get_effective_vod_total_seconds() or 0)
                    pct = (resume_target_s / float(eff_tot)) if eff_tot > 0 else None
                    _vod_seek_logical(self, resume_target_s * 1000, fallback_pct=pct, notify_wp=False, clear_guards=False)
                    return
                elif attempts >= 6:
                    self._vod_resume_target_sec = 0
            # Finche' stiamo attendendo l'atterraggio al minutaggio salvato, mantieni UI fissa sul target e non sovrascrivere nulla
            if int(getattr(self, "_vod_resume_target_sec", 0) or 0) >= 1:
                tot_s_r = int(self._get_effective_vod_total_seconds() or 0)
                if tot_s_r > 0 and getattr(self, "seek_slider", None):
                    self.seek_slider.set(int(round(min(tot_s_r, resume_target_s) * 1000.0 / float(tot_s_r))))
                if getattr(self, "time_lbl", None):
                    tot_txt = _state.core.format_seconds_hms(tot_s_r) if tot_s_r > 0 else "--:--:--"
                    self.time_lbl.configure(text=f"{_state.core.format_seconds_hms(resume_target_s)} / {tot_txt}")
                return

        # Guardia post-pausa lunga (es. 30 min su VOD di live in corso): impedisce salti al live-edge o blocchi su socket scaduto
        p_guard = getattr(self, "_vod_resume_guard", None)
        if isinstance(p_guard, dict):
            until_m = float(p_guard.get("until_mono") or 0.0)
            if now_m > until_m:
                self._vod_resume_guard = None
            elif not getattr(self, "is_paused", False):
                res_m = float(p_guard.get("resume_mono") or now_m)
                tgt_base_ms = int(p_guard.get("target_ms") or 0)
                exp_res_ms = max(0, tgt_base_ms + int(max(0.0, now_m - res_m) * 1000.0))
                off_g = int(getattr(self, "_vod_pos_offset_ms", 0) or 0)
                cur_real_ms = max(0, real_ms - off_g) if (has_real_pos and off_g > 0) else (real_ms if has_real_pos else -1)
                last_fix = float(p_guard.get("last_fix_mono") or 0.0)
                fixes = int(p_guard.get("seek_fixes") or 0)
                paused_secs = float(p_guard.get("paused_secs") or 0.0)
                # 1) Il player è saltato altrove (es. verso il live-edge di un VOD EVENT o a 00:00:00)
                if cur_real_ms >= 0 and abs(cur_real_ms - exp_res_ms) > 7000 and (now_m - last_fix) >= 2.0:
                    p_guard["last_fix_mono"] = now_m
                    p_guard["seek_fixes"] = fixes + 1
                    if fixes < 2:
                        _vod_seek_logical(self, exp_res_ms, notify_wp=False, clear_guards=False)
                    elif not p_guard.get("restarted"):
                        p_guard["restarted"] = True
                        self._vod_resume_guard = None
                        _reopen_current_vod_at(self, exp_res_ms)
                    return
                # 2) Dopo una pausa lunga (>=45s), la connessione TCP è morta e il player è rimasto congelato
                if paused_secs >= 45.0 and (now_m - res_m) >= 3.8 and not p_guard.get("restarted"):
                    prog_after_resume = cur_real_ms - tgt_base_ms if cur_real_ms >= 0 else -1
                    dead_proc = ("MPV" in str(self.engine_var.get()) and (getattr(self, "mpv_proc", None) is None or self.mpv_proc.poll() is not None))
                    if dead_proc or (cur_real_ms >= 0 and abs(prog_after_resume) < 200 and (now_m - real_mono) >= 2.5):
                        p_guard["restarted"] = True
                        self._vod_resume_guard = None
                        _reopen_current_vod_at(self, exp_res_ms)
                        return

        # Se MPV/VLC apre un VOD di una live in corso vicino alla fine invece che da 0, riporta subito a 00:00:00
        if getattr(self, "_vod_force_zero_pending", False):
            started_at = float(getattr(self, "_vod_started_at", 0.0) or 0.0)
            if (now_m - started_at) > 18.0:
                self._vod_force_zero_pending = False
            elif has_real_pos:
                if real_ms > 15000:
                    self._vod_force_zero_pending = False
                    self._vod_pos_offset_ms = 0
                    _vod_seek_logical(self, 0, notify_wp=False, clear_guards=False)
                    return
                elif 0 < real_ms <= 15000 and (now_m - play_started_at) >= 1.5:
                    self._vod_force_zero_pending = False
        raw_total = int(self._get_effective_vod_total_seconds() or 0)
        known_s = int(max(
            getattr(self, "current_vod_duration_sec", 0) or 0,
            getattr(self, "_redesign_vod_duration_sec", 0) or 0,
        ))
        curr_sec = int(max(0, _vod_norm_curr_ms(self) // 1000))
        if raw_total <= 0 or (known_s <= 0 and raw_total < 60 and curr_sec < 10):
            # Evita di mostrare 00:00:20 -> 00:00:30 mentre il player sta ancora indicizzando il VOD
            if getattr(self, "time_lbl", None):
                self.time_lbl.configure(text=f"{_state.core.format_seconds_hms(curr_sec)} / --:--:--")
            return
        total_sec = int(max(1, raw_total))
        curr_sec = min(total_sec, curr_sec)
        if not getattr(self, "seeking_drag", False) and getattr(self, "seek_slider", None):
            self.seek_slider.set(int(round(curr_sec * 1000.0 / float(total_sec))))
        if not getattr(self, "seeking_drag", False) and getattr(self, "time_lbl", None):
            self.time_lbl.configure(
                text=f"{_state.core.format_seconds_hms(curr_sec)} / {_state.core.format_seconds_hms(total_sec)}"
            )
        from .saved_vods import save_current_media_progress, update_active_saved_vod_progress_ui
        update_active_saved_vod_progress_ui(self, curr_sec=curr_sec, total_sec=total_sec)
        save_current_media_progress(self, force=False)
    except Exception:
        pass

def _preview_seek_relative(self, total_delta_sec):
    import time
    if getattr(self, "is_playing_vod", False) or not getattr(self, "current_channel", ""):
        return
    try:
        now_m = time.monotonic()
        self._live_seek_lock_until = max(float(getattr(self, "_live_seek_lock_until", 0.0) or 0.0), now_m + 1.2)
        _curr_ms, playable_total_ms, display_total_ms, pruned_ms, _ib, _lag, _abs_ms, _head = self._get_live_dvr_timing()
        total_sec = max(1, int(display_total_ms // 1000))
        srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
        buf_ms = int((srv.get_live_dvr_stats("main") or {}).get("buf_ms") or 0) if (srv and hasattr(srv, "get_live_dvr_stats")) else max(0, playable_total_ms - pruned_ms)
        delta_ms = int(round(float(total_delta_sec) * 1000.0))

        if getattr(self, "_live_archive_active", False):
            prev_curr = max(0, min(display_total_ms, int(_curr_ms) + delta_ms))
            lag_ms = max(0, display_total_ms - prev_curr)
        elif not getattr(self, "_live_dvr_active", False):
            is_p = bool(getattr(self, "is_paused", False))
            p_start = getattr(self, "_live_pause_started_mono", None)
            paused_ms = int((now_m - float(p_start)) * 1000.0) if (is_p and p_start is not None) else 0
            raw_b = paused_ms - delta_ms
            if delta_ms >= 0 and raw_b <= 2200:
                lag_ms = 0
            else:
                max_b = max(2500, buf_ms - 1800) if buf_ms >= 2500 else 0
                lag_ms = max(0, min(max_b, raw_b)) if max_b > 0 else 0
        elif getattr(self, "_live_dvr_want_end_dist_ms", None) is not None:
            cur_b = max(2500, int(self._live_dvr_want_end_dist_ms) - 1500)
            raw_b = cur_b - delta_ms
            if delta_ms > 0 and raw_b <= 2200:
                lag_ms = 0
            else:
                lag_ms = max(2500, min(max(2500, buf_ms - 1800), raw_b))
        else:
            base_end_ms = max(int(playable_total_ms or 0), int(getattr(self, "_bg_total_ms", 0) or 0), int(getattr(self, "_live_dvr_end_seed_ms", 0) or 0), buf_ms)
            earliest_eng_ms = max(0, base_end_ms - max(buf_ms, 1))
            max_eng_ms = max(earliest_eng_ms, base_end_ms - 1500)
            cur_eng_ms = int(getattr(self, "_bg_curr_ms", 0) or 0)
            tgt_eng = max(earliest_eng_ms, min(max_eng_ms, cur_eng_ms + delta_ms))
            if delta_ms > 0 and (base_end_ms - 1500 - tgt_eng) <= 2200:
                lag_ms = 0
            else:
                lag_ms = max(1500, (base_end_ms - 1500) - tgt_eng)

        is_b = lag_ms >= 1500
        lag_s = max(1, int(round(lag_ms / 1000.0))) if is_b else 0
        self._live_is_behind = is_b
        self._live_lag_sec = lag_s
        curr_s = max(0, total_sec - lag_s) if is_b else total_sec
        pos = min(1000.0, max(0.0, (curr_s / float(total_sec)) * 1000.0)) if total_sec > 0 else 1000.0
        if not getattr(self, "seeking_drag", False):
            if getattr(self, "seek_slider", None) and self.seek_slider.winfo_exists():
                self.seek_slider.set(pos)
            if getattr(self, "fs_seek_slider", None) and self.fs_seek_slider.winfo_exists():
                self.fs_seek_slider.set(pos)
        txt = _format_live_timer_text(self, curr_s, total_sec, is_b)
        if getattr(self, "time_lbl", None) and self.time_lbl.winfo_exists():
            self.time_lbl.configure(text=txt)
        if getattr(self, "fs_time_lbl", None) and self.fs_time_lbl.winfo_exists():
            self.fs_time_lbl.configure(text=txt)
        self._update_live_badge_state()
        from .saved_vods import save_current_media_progress, update_active_saved_vod_progress_ui
        update_active_saved_vod_progress_ui(self, curr_sec=curr_s, total_sec=total_sec)
        save_current_media_progress(self, force=False)
    except Exception:
        pass

def _flush_seek_relative(self):
    self._seek_accum_job = None
    total_delta = float(getattr(self, "_seek_accum_sec", 0.0) or 0.0)
    self._seek_accum_sec = 0.0
    self._seek_accum_vod = None
    if abs(total_delta) < 0.05:
        try:
            if getattr(self, "is_playing_vod", False):
                self._sync_vod_time_widgets()
            else:
                self._sync_live_time_widgets()
        except Exception:
            pass
        return None
    return self._apply_seek_relative_now(total_delta)

def _redesigned_seek_relative(self, delta_sec):
    if not getattr(self, "is_playing_vod", False):
        return
    try:
        d = float(delta_sec or 0.0)
    except Exception:
        return
    vod_now = True
    if not vod_now and getattr(self, "_live_archive_pending_ms", None) is not None:
        self._live_archive_pending_ms = None
        self._live_archive_pending_until = 0.0
    prev_vod = getattr(self, "_seek_accum_vod", None)
    if prev_vod is not None and prev_vod != vod_now and getattr(self, "_seek_accum_job", None) is not None:
        try:
            self.after_cancel(self._seek_accum_job)
        except Exception:
            pass
        self._flush_seek_relative()
    self._seek_accum_vod = vod_now
    self._seek_accum_sec = float(getattr(self, "_seek_accum_sec", 0.0) or 0.0) + d
    old_job = getattr(self, "_seek_accum_job", None)
    if old_job is not None:
        try:
            self.after_cancel(old_job)
        except Exception:
            pass
    if not vod_now:
        self._preview_seek_relative(self._seek_accum_sec)
    try:
        self._seek_accum_job = self.after(240, self._flush_seek_relative)
    except Exception:
        return self._flush_seek_relative()

def _apply_seek_relative_now(self, delta_sec):
    import time
    self._vod_force_zero_pending = False
    self.seeking_drag = False
    if not getattr(self, "is_playing_vod", False):
        try:
            if not getattr(self, "current_channel", ""):
                return
            if getattr(self, "_live_archive_active", False):
                curr_ms, _pt, display_total_ms, _pr, _ib, _lag, _abs, _head = self._get_live_dvr_timing()
                target_ms = max(0, int(curr_ms) + int(round(delta_sec * 1000)))
                if delta_sec > 0 and target_ms >= max(0, display_total_ms - 8000):
                    self._jump_to_live_edge()
                    return
                if _archive_can_seek_in_place(self):
                    _archive_seek_in_place(self, target_ms)
                    self._sync_live_time_widgets()
                    self.after(20, self._sync_live_time_widgets)
                    return
                if display_total_ms >= 3 * 3600 * 1000 and getattr(self, "_live_archive_url", None):
                    # Archivio molto lungo senza scarto noto: si riparte dal punto richiesto
                    self._live_archive_verify_retries = 0
                    _archive_enter_throttled(self, target_ms)
                    self._sync_live_time_widgets()
                    return
                self._live_seek_lock_until = time.monotonic() + 2.0
                _archive_set_anchor(self, target_ms)
                _archive_seek_to_player_time(self, target_ms)
                self._sync_live_time_widgets()
                self.after(20, self._sync_live_time_widgets)
                return

            # Stato 1: ancora su diretta nativa (/stream/main.m3u8)
            if not getattr(self, "_live_dvr_active", False):
                is_p = bool(getattr(self, "is_paused", False))
                p_start = getattr(self, "_live_pause_started_mono", None)
                paused_ms = int((time.monotonic() - float(p_start)) * 1000.0) if (is_p and p_start is not None) else 0
                if delta_sec >= 0:
                    if not is_p:
                        return
                    rem_behind_ms = paused_ms - int(round(delta_sec * 1000))
                    if rem_behind_ms <= 2200:
                        self._jump_to_live_edge()
                    elif not self._enter_live_dvr_behind(rem_behind_ms):
                        self._sync_live_time_widgets()
                    return
                want_behind_ms = abs(int(round(delta_sec * 1000))) + max(0, paused_ms)
                if not self._enter_live_dvr_behind(want_behind_ms):
                    self._sync_live_time_widgets()
                return

            # Stato 2 mentre l'apertura iniziale DVR sta ancora caricando: accumula sul target pendente
            if getattr(self, "_live_dvr_want_end_dist_ms", None) is not None:
                srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
                buf_ms = int((srv.get_live_dvr_stats("main") or {}).get("buf_ms") or 0) if (srv and hasattr(srv, "get_live_dvr_stats")) else int(getattr(self, "_bg_total_ms", 0) or 0)
                cur_behind_ms = max(2500, int(self._live_dvr_want_end_dist_ms) - 1500)
                new_behind_ms = cur_behind_ms - int(round(delta_sec * 1000))
                if delta_sec > 0 and new_behind_ms <= 2200:
                    self._jump_to_live_edge()
                    return
                max_behind_ms = max(2500, buf_ms - 1800) if buf_ms > 0 else max(2500, new_behind_ms)
                new_behind_ms = max(2500, min(max_behind_ms, new_behind_ms))
                self._live_dvr_target_behind_ms = new_behind_ms
                self._live_dvr_want_end_dist_ms = new_behind_ms + 1500
                self._live_lag_sec = max(1, int(round(new_behind_ms / 1000.0)))
                if buf_ms > 0:
                    self._bg_curr_ms = max(0, (buf_ms - 1500) - new_behind_ms)
                self._sync_live_time_widgets()
                return

            # Stato 2: già nel buffer DVR locale (/live_dvr/main.m3u8)
            _curr_ms, playable_total_ms, _display_total_ms, pruned_ms, _ib, _lag, _abs, _head = self._get_live_dvr_timing()
            srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
            buf_ms = int((srv.get_live_dvr_stats("main") or {}).get("buf_ms") or 0) if (srv and hasattr(srv, "get_live_dvr_stats")) else max(0, playable_total_ms - pruned_ms)
            base_end_ms = max(int(playable_total_ms or 0), int(getattr(self, "_bg_total_ms", 0) or 0), int(getattr(self, "_live_dvr_end_seed_ms", 0) or 0), buf_ms)
            earliest_eng_ms = max(0, base_end_ms - max(buf_ms, 1))
            max_eng_ms = max(earliest_eng_ms, base_end_ms - 1500)
            cur_eng_ms = int(getattr(self, "_bg_curr_ms", 0) or 0)
            target_eng_ms = max(earliest_eng_ms, min(max_eng_ms, cur_eng_ms + int(round(delta_sec * 1000))))
            if delta_sec > 0 and (base_end_ms - 1500 - target_eng_ms) <= 2200:
                self._jump_to_live_edge()
                return
            new_behind_ms = max(1500, (base_end_ms - 1500) - target_eng_ms)
            now_m = time.monotonic()
            is_mpv_rel = "MPV" in str(self.engine_var.get()) and getattr(self, "mpv_proc", None)
            self._live_dvr_target_behind_ms = new_behind_ms
            self._live_dvr_want_end_dist_ms = None
            if is_mpv_rel or getattr(self, "is_paused", False):
                self._live_dvr_verify_dist_sec = None
            else:
                self._live_dvr_verify_dist_sec = float(new_behind_ms + 1500) / 1000.0
                self._live_dvr_verify_until = now_m + 3.2
                self._live_dvr_verify_attempts = 0
            if getattr(self, "is_paused", False):
                self._live_pause_started_mono = now_m
                self._live_pause_base_lag_ms = new_behind_ms
                self._live_dvr_paused_pos_ms = target_eng_ms
            self._live_seek_lock_until = now_m + 1.4
            self._live_user_timeshifted = True
            self._bg_curr_ms = target_eng_ms
            if is_mpv_rel:
                self._send_mpv_ipc(["seek", target_eng_ms / 1000.0, "absolute"])
            elif getattr(self, "vlc_player", None):
                import threading
                seq_rel = int(getattr(self, "_vlc_rel_seq", 0) or 0) + 1
                self._vlc_rel_seq = seq_rel
                def _vlc_rel(tgt=target_eng_ms, seq_chk=seq_rel):
                    try:
                        if seq_chk != getattr(self, "_vlc_rel_seq", seq_chk):
                            return
                        vp = self.vlc_player
                        v_len = int(vp.get_length() or 0)
                        vlc_ms = max(0, min(max(0, v_len - 1200), int(tgt))) if v_len > 0 else max(0, int(tgt))
                        self._live_dvr_clock_offset_ms = 0
                        self._live_dvr_prev_raw_t_ms = vlc_ms
                        self._live_dvr_curr_seed_ms = 0
                        self._live_dvr_curr_mono = None
                        vp.set_time(int(vlc_ms))
                    except Exception:
                        pass
                threading.Thread(target=_vlc_rel, daemon=True).start()
            self._sync_live_time_widgets()
            self.after(20, self._sync_live_time_widgets)
        except Exception:
            pass
        return
    self._vod_chat_seek_seq = int(getattr(self, "_vod_chat_seek_seq", 0) or 0) + 1
    try:
        total_ms = int(max(0, self._get_effective_vod_total_seconds()) * 1000)
        cur_ms = _vod_norm_curr_ms(self)
        tgt = max(0, cur_ms + int(round(float(delta_sec) * 1000.0)))
        if total_ms > 0:
            tgt = min(tgt, max(0, total_ms - 1000))
        _vod_seek_logical(self, tgt)
        res = None
    except Exception:
        res = _state.orig._orig_seek_relative(self, delta_sec)
    self.after(20, self._sync_vod_time_widgets)
    return res

def _redesigned_toggle_pause(self):
    import time
    if getattr(self, "_seek_accum_job", None) is not None:
        try:
            self.after_cancel(self._seek_accum_job)
        except Exception:
            pass
        self._flush_seek_relative()
    was_live = not getattr(self, "is_playing_vod", False)
    was_paused = bool(getattr(self, "is_paused", False))
    pre_vod_pos_ms = _vod_norm_curr_ms(self) if (not was_live and not was_paused) else int(getattr(self, "_vod_paused_pos_ms", -1))
    res = _state.orig._orig_toggle_pause(self)
    if was_live:
        # In LIVE la chat deve continuare a scorrere sempre, anche con lo stream in pausa
        for _cp_attr in ("chat_paused", "_chat_paused", "_chat_scroll_paused"):
            if hasattr(self, _cp_attr):
                try:
                    setattr(self, _cp_attr, False)
                except Exception:
                    pass
        now_paused = bool(getattr(self, "is_paused", False))
        if now_paused:
            self._live_pause_started_mono = time.monotonic()
        elif was_paused and not now_paused:
            self._live_pause_started_mono = None
            # Al resume dalla pausa su una live, torna sempre subito in diretta (LIVE edge)
            self._jump_to_live_edge(force=True)
            try:
                from .watch_party import wp_notify_local_pause_toggle
                wp_notify_local_pause_toggle(self)
            except Exception:
                pass
            return res
        self.after(20, self._sync_live_time_widgets)
    else:
        now_vod_paused = bool(getattr(self, "is_paused", False))
        if now_vod_paused:
            # Blocca il minutaggio esatto messo in pausa così anche dopo 30+ minuti non andrà mai perso
            saved_p_ms = max(0, int(pre_vod_pos_ms if pre_vod_pos_ms >= 0 else _vod_norm_curr_ms(self)))
            self._vod_paused_pos_ms = saved_p_ms
            self._vod_paused_mono = time.monotonic()
            self._vod_resume_guard = None
            _vod_set_anchor(self, saved_p_ms)
            try:
                from .saved_vods import save_current_media_progress
                save_current_media_progress(self, force=True)
            except Exception:
                pass
        else:
            # In VOD: quando si rimette in play sblocca subito la chat e attiva la guardia anti-salto post-pausa lunga!
            for _cp_attr in ("chat_paused", "_chat_paused", "_chat_scroll_paused"):
                if hasattr(self, _cp_attr):
                    try:
                        setattr(self, _cp_attr, False)
                    except Exception:
                        pass
            if was_paused:
                now_m = time.monotonic()
                p_mono = float(getattr(self, "_vod_paused_mono", 0.0) or 0.0)
                paused_secs = max(0.0, now_m - p_mono) if p_mono > 0.0 else 0.0
                self._vod_paused_mono = 0.0
                tgt_p_ms = int(getattr(self, "_vod_paused_pos_ms", -1))
                if tgt_p_ms >= 0:
                    self._bg_curr_ms = tgt_p_ms
                    _vod_set_anchor(self, tgt_p_ms)
                    self._vod_seek_lock_until = now_m + 1.8
                    # Se dopo molti minuti il processo player si è chiuso o VLC è andato in Ended/Error/Stopped, riapri subito al punto esatto
                    need_reopen = False
                    if "MPV" in str(self.engine_var.get()):
                        proc_v = getattr(self, "mpv_proc", None)
                        if proc_v is None or proc_v.poll() is not None:
                            need_reopen = True
                    else:
                        vp_v = getattr(self, "vlc_player", None)
                        vlc_m = getattr(_state.core, "vlc", None)
                        if vp_v is not None and vlc_m is not None:
                            try:
                                if vp_v.get_state() in (vlc_m.State.Ended, vlc_m.State.Error, vlc_m.State.Stopped, vlc_m.State.NothingSpecial):
                                    need_reopen = True
                            except Exception:
                                pass
                    if need_reopen:
                        self._vod_resume_guard = None
                        _reopen_current_vod_at(self, tgt_p_ms)
                    else:
                        self._vod_resume_guard = {
                            "target_ms": tgt_p_ms,
                            "resume_mono": now_m,
                            "until_mono": now_m + 10.0,
                            "paused_secs": paused_secs,
                            "last_fix_mono": 0.0,
                            "seek_fixes": 0,
                            "restarted": False,
                        }
                        # Su pause >= 90s forza anche un seek esplicito al punto salvato per evitare che FFmpeg/VLC salti avanti sul reconnect HLS EVENT
                        if paused_secs >= 90.0:
                            _vod_seek_logical(self, tgt_p_ms, notify_wp=False, clear_guards=False)
        self.after(20, self._sync_vod_time_widgets)
    try:
        from .watch_party import wp_notify_local_pause_toggle
        wp_notify_local_pause_toggle(self)
    except Exception:
        pass
    return res

def _redesigned_on_seek_press(self, event=None):
    if not getattr(self, "is_playing_vod", False):
        self.seeking_drag = False
        return
    self.seeking_drag = True
    return

def _redesigned_on_seek_drag(self, val):
    if getattr(self, "is_playing_vod", False):
        self.seeking_drag = True
        try:
            pos_val = max(0.0, min(1000.0, float(val)))
            if getattr(self, "seek_slider", None) and self.seek_slider.winfo_exists():
                self.seek_slider.set(pos_val)
            if getattr(self, "fs_seek_slider", None) and self.fs_seek_slider.winfo_exists():
                self.fs_seek_slider.set(pos_val)
            total_sec = int(self._get_effective_vod_total_seconds() or 0)
            if total_sec <= 0 and getattr(self, "vlc_player", None):
                try:
                    total_sec = max(0, int((self.vlc_player.get_length() or 0) // 1000))
                except Exception:
                    total_sec = 0
            if total_sec > 0:
                target_sec = max(0, min(total_sec, int(round((pos_val / 1000.0) * total_sec))))
                txt = f"{_state.core.format_seconds_hms(target_sec)} / {_state.core.format_seconds_hms(total_sec)}"
                gold = getattr(_state.core, "C_GOLD", "#FBBF24")
                if getattr(self, "time_lbl", None) and self.time_lbl.winfo_exists():
                    self.time_lbl.configure(text=txt, text_color=gold)
                if getattr(self, "fs_time_lbl", None) and self.fs_time_lbl.winfo_exists():
                    self.fs_time_lbl.configure(text=txt, text_color=gold)
        except Exception:
            return _state.orig._orig_on_seek_drag(self, val)
        return
    return

def _redesigned_on_seek_release(self, event=None):
    self._vod_force_zero_pending = False
    if not getattr(self, "is_playing_vod", False):
        self.seeking_drag = False
        return
        try:
            if not getattr(self, "current_channel", ""):
                return
            # Nuova richiesta dell'utente: annulla seek relativi e attese archivio precedenti. Senza questo la timeline
            # restava ancorata al vecchio target (stato "fantasma") e il calcolo sotto usava dati dello stato in attesa.
            self._cancel_seek_accum()
            self._live_archive_pending_ms = None
            self._live_archive_pending_until = 0.0
            widget = getattr(event, "widget", None) if event is not None else None
            fs_sl = getattr(self, "fs_seek_slider", None)
            is_fs_w = (widget in (fs_sl, getattr(fs_sl, "_canvas", None))) if fs_sl is not None else False
            slider = fs_sl if (is_fs_w or (getattr(self, "is_fullscreen", False) and getattr(self, "fs_hud_visible", False))) else self.seek_slider
            val = float(slider.get()) if slider is not None else float(self.seek_slider.get())
            pct = max(0.0, min(1.0, val / 1000.0))
            _curr_ms, playable_total_ms, display_total_ms, pruned_ms, _ib, _lag, _abs_ms, live_head_ms = self._get_live_dvr_timing()
            target_display_ms = max(0, int(round(pct * display_total_ms)))
            want_behind_ms = max(0, display_total_ms - target_display_ms)
            max_seek_ms = max(pruned_ms, playable_total_ms - 1500)
            max_behind_ms = max(0, live_head_ms - pruned_ms)
            _dvr_log(
                f"release val={val:.1f} disp_total={display_total_ms} want_behind={want_behind_ms} max_behind={max_behind_ms} "
                f"arch_active={getattr(self, '_live_archive_active', False)} dvr_active={getattr(self, '_live_dvr_active', False)} "
                f"arch_url={bool(getattr(self, '_live_archive_url', None))} arch_unavail={getattr(self, '_live_archive_unavailable', False)} "
                f"engine={'MPV' if 'MPV' in str(self.engine_var.get()) else 'VLC'} bg_curr={getattr(self, '_bg_curr_ms', 0)} bg_total={getattr(self, '_bg_total_ms', 0)}"
            )

            import time
            now_m = time.monotonic()
            dim_col = THEME["text_dim"]
            if getattr(self, "time_lbl", None):
                self.time_lbl.configure(text_color=dim_col)
            if getattr(self, "fs_time_lbl", None):
                self.fs_time_lbl.configure(text_color=dim_col)

            # Vicino all'estremo destro: ritorna al live solo entro 2.5s o proprio sul bordo (non bloccare i drag brevi su live lunghe)
            if want_behind_ms <= 2500 or val >= 999.2:
                if getattr(self, "_live_archive_active", False) or getattr(self, "_live_dvr_active", False) or getattr(self, "_live_is_behind", False) or getattr(self, "is_paused", False):
                    self._jump_to_live_edge()
                else:
                    self._sync_live_time_widgets()
                return

            # Se siamo già nell'archivio VOD della live in corso
            if getattr(self, "_live_archive_active", False):
                if want_behind_ms <= 15000:
                    self._jump_to_live_edge()
                    return
                # Archivio molto lungo (live da ore): il seek sul posto spesso viene ignorato dal player (playlist enorme).
                # Ripartire dal punto richiesto e' il percorso che funziona gia' al primo ingresso, quindi lo si usa sempre.
                if _archive_can_seek_in_place(self):
                    _archive_seek_in_place(self, target_display_ms)
                    self._sync_live_time_widgets()
                    return
                if display_total_ms >= 3 * 3600 * 1000 and getattr(self, "_live_archive_url", None):
                    _dvr_log("archive: seek lungo -> riavvio player dal punto richiesto")
                    self._live_archive_verify_retries = 0
                    _archive_enter_throttled(self, target_display_ms)
                    self._sync_live_time_widgets()
                    return
                self._live_archive_verify_target_ms = target_display_ms
                self._live_archive_verify_mono = now_m
                self._live_archive_verify_stage = 0
                self._live_archive_verify_retries = 0
                self._live_seek_lock_until = now_m + 1.2
                self._live_archive_target_ms = target_display_ms
                _archive_set_anchor(self, target_display_ms)
                _archive_seek_to_player_time(self, target_display_ms)
                self._sync_live_time_widgets()
                return

            # Se il punto richiesto è più indietro del buffer DVR locale: usa l'archivio live fino a 00:00:00!
            if want_behind_ms > (max_behind_ms + 2500):
                if getattr(self, "_live_archive_url", None) and not _archive_unusable(self):
                    self._enter_live_archive_at(target_display_ms)
                    return
                if _archive_unusable(self) or getattr(self, "_live_dvr_active", False):
                    # Gia' nel DVR locale e nessun archivio: non rimettere in attesa, vai al punto piu' vecchio del buffer
                    self._fallback_seek_earliest_local_dvr()
                    return
                # Archivio non ancora recuperato: blocca visualmente lo slider su target (con scadenza) e cercalo in background
                _request_live_archive_at(self, target_display_ms)
                self._sync_live_time_widgets()
                return

            # Se siamo in Stato 1 (diretta nativa), attiva Stato 2 (/live_dvr/main.m3u8) esattamente al punto scelto
            if not getattr(self, "_live_dvr_active", False):
                if self._enter_live_dvr_behind(want_behind_ms):
                    return
                # Buffer DVR locale non ancora pronto: usa l'archivio live invece di tornare alla fine della timeline
                if getattr(self, "_live_archive_url", None) and not _archive_unusable(self):
                    self._enter_live_archive_at(target_display_ms)
                    return
                if not _archive_unusable(self):
                    _request_live_archive_at(self, target_display_ms)
                self._sync_live_time_widgets()
                return

            actual_behind_ms = max(1500, min(want_behind_ms, max_behind_ms))
            srv = getattr(getattr(self, "engine", None), "ad_stripper", None)
            buf_ms = int((srv.get_live_dvr_stats("main") or {}).get("buf_ms") or 0) if (srv and hasattr(srv, "get_live_dvr_stats")) else max(0, playable_total_ms - pruned_ms)
            base_end_ms = max(int(getattr(self, "_bg_total_ms", 0) or 0), int(getattr(self, "_live_dvr_end_seed_ms", 0) or 0), buf_ms)
            earliest_eng_ms = max(0, base_end_ms - max(buf_ms, 1))
            target_eng_ms = max(earliest_eng_ms, min(max(earliest_eng_ms, base_end_ms - 1500), (base_end_ms - 1500) - actual_behind_ms))
            self._live_dvr_target_behind_ms = actual_behind_ms
            self._live_dvr_want_end_dist_ms = None
            self._live_dvr_jump_candidate = None
            is_mpv_eng = bool("MPV" in str(self.engine_var.get()) and getattr(self, "mpv_proc", None))
            if is_mpv_eng or getattr(self, "is_paused", False):
                self._live_dvr_verify_dist_sec = None
            else:
                # Se LibVLC non atterra dove richiesto il telemetry ricontrolla e rifa' il seek (prima restava ignorato)
                self._live_dvr_verify_dist_sec = float(actual_behind_ms + 1500) / 1000.0
                self._live_dvr_verify_until = now_m + 6.0
                self._live_dvr_verify_attempts = 0
            if getattr(self, "is_paused", False):
                self._live_pause_started_mono = now_m
                self._live_pause_base_lag_ms = actual_behind_ms
            self._live_seek_lock_until = now_m + 2.2
            self._live_user_timeshifted = True
            eng_target_sec = max(0.0, target_eng_ms / 1000.0)
            self._bg_curr_ms = int(target_eng_ms)
            if "MPV" in str(self.engine_var.get()) and getattr(self, "mpv_proc", None):
                self._send_mpv_ipc(["seek", eng_target_sec, "absolute"])
                if not getattr(self, "is_paused", False):
                    self._send_mpv_ipc(["set_property", "pause", False])
            elif getattr(self, "vlc_player", None):
                import threading
                def _vlc_seek_live(ab=actual_behind_ms, tgt=target_eng_ms):
                    try:
                        vp = self.vlc_player
                        v_len = int(vp.get_length() or 0)
                        vlc_ms = max(0, min(max(0, v_len - 1500), v_len - 1500 - ab)) if v_len > 0 else int(tgt)
                        self._live_dvr_clock_offset_ms = 0
                        self._live_dvr_prev_raw_t_ms = vlc_ms
                        self._live_dvr_curr_seed_ms = 0
                        self._live_dvr_curr_mono = None
                        vp.set_time(int(vlc_ms))
                    except Exception:
                        pass
                threading.Thread(target=_vlc_seek_live, daemon=True).start()
            self._sync_live_time_widgets()
        except Exception:
            self.seeking_drag = False
        return
    try:
        widget = getattr(event, "widget", None) if event is not None else None
        fs_sl = getattr(self, "fs_seek_slider", None)
        is_fs_w = (widget in (fs_sl, getattr(fs_sl, "_canvas", None))) if fs_sl is not None else False
        slider = fs_sl if (is_fs_w or (getattr(self, "is_fullscreen", False) and getattr(self, "fs_hud_visible", False) and fs_sl is not None)) else self.seek_slider
        val = float(slider.get()) if slider is not None else float(self.seek_slider.get())
        pct = max(0.0, min(1.0, val / 1000.0))
        total_sec = int(self._get_effective_vod_total_seconds() or 0)
        if total_sec <= 0 and getattr(self, "vlc_player", None):
            try:
                total_sec = max(0, int((self.vlc_player.get_length() or 0) // 1000))
            except Exception:
                total_sec = 0
        target_ms = int(round(pct * total_sec)) * 1000 if total_sec > 0 else 0
        self.seeking_drag = False
        _vod_seek_logical(self, target_ms, fallback_pct=pct)
        if getattr(self, "time_lbl", None):
            self.time_lbl.configure(text_color=getattr(_state.core, "C_TEXT_DIM", "#A8A8B3"))
        self._sync_vod_time_widgets()
    except Exception:
        self.seeking_drag = False

def _redesigned_toggle_pip(self):
    if getattr(self, "is_gaming_mode", False) and getattr(self, "is_pip", False):
        def _exit_pip_to_gaming():
            r = _state.orig._orig_toggle_pip(self)
            from .gaming_mode import _apply_gaming_mode_layout
            _apply_gaming_mode_layout(self)
            return r
        return _atomic_window_transition(self, _exit_pip_to_gaming)
    res = _state.orig._orig_toggle_pip(self)
    if getattr(self, "is_pip", False):
        self._video_only_layout()
    elif getattr(self, "is_gaming_mode", False):
        from .gaming_mode import _apply_gaming_mode_layout
        _apply_gaming_mode_layout(self)
    elif not getattr(self, "is_fullscreen", False):
        self._restore_stage_layout()
    if not getattr(self, "is_pip", False):
        try:
            from .anim import ensure_window_not_topmost
            ensure_window_not_topmost(self, force=True)
        except Exception:
            pass
    return res

def _sync_active_player_volume(self):
    try:
        vol = int(max(0, min(100, float(self.vol_slider.get() if getattr(self, "vol_slider", None) else self.config_data.get("volume", 50)))))
        if "MPV" in str(self.engine_var.get()) and getattr(self, "mpv_proc", None) and self.mpv_proc.poll() is None:
            self._send_mpv_ipc(["set_property", "mute", vol == 0])
            self._send_mpv_ipc(["set_property", "volume", vol])
        elif getattr(self, "vlc_player", None):
            self.vlc_player.audio_set_mute(vol == 0)
            self.vlc_player.audio_set_volume(vol)
    except Exception:
        pass

def _redesigned_send_mpv_ipc(self, command_list, pipe_name=None):
    import json, threading, time
    target_pipe = pipe_name or getattr(self, "mpv_ipc_pipe", None)
    if not target_pipe:
        return
    if pipe_name is None:
        proc = getattr(self, "mpv_proc", None)
        if not proc or proc.poll() is not None:
            return
    if not hasattr(self, "_mpv_ipc_write_lock") or self._mpv_ipc_write_lock is None:
        self._mpv_ipc_write_lock = threading.Lock()

    def _ipc_worker():
        payload = (json.dumps({"command": command_list}) + "\n").encode("utf-8")
        for attempt in range(4):
            try:
                with self._mpv_ipc_write_lock:
                    with open(target_pipe, "r+b", buffering=0) as pipe:
                        pipe.write(payload)
                return
            except Exception:
                if attempt < 3:
                    time.sleep(0.025)

    threading.Thread(target=_ipc_worker, daemon=True).start()

def _redesigned_apply_stream_ready(self, *args, **kwargs):
    import time
    # Se l'utente si è già spostato indietro (archivio/DVR) mentre la diretta si stava preparando,
    # non lasciare che il core riavvii il player sulla diretta: aggiorna solo qualità e URL primari.
    timeshifted = (
        getattr(self, "_live_archive_active", False)
        or getattr(self, "_live_dvr_active", False)
        or getattr(self, "_live_archive_pending_ms", None) is not None
    )
    if not getattr(self, "is_playing_vod", False) and timeshifted:
        try:
            qualities_dict = args[0] if args else kwargs.get("qualities_dict")
            is_vod_arg = args[2] if len(args) > 2 else kwargs.get("is_vod", False)
            backup_quals = args[4] if len(args) > 4 else kwargs.get("backup_quals")
            req_id = args[5] if len(args) > 5 else kwargs.get("req_id")
            if req_id is not None and req_id != getattr(self, "_stream_request_id", None):
                return None
            if isinstance(qualities_dict, dict) and qualities_dict and not is_vod_arg:
                self.current_qualities = qualities_dict
                self.current_backup_qualities = backup_quals or {}
                q_names = list(qualities_dict.keys())
                try:
                    self.quality_menu.configure(values=q_names)
                    self.fs_quality_menu.configure(values=q_names)
                except Exception:
                    pass
                cur_q = ""
                try:
                    cur_q = str(self.quality_var.get() or "")
                except Exception:
                    pass
                best_q = cur_q if cur_q in qualities_dict else q_names[0]
                try:
                    self.quality_var.set(best_q)
                except Exception:
                    pass
                self._cached_quality_str = best_q
                self._live_primary_stream_url = qualities_dict[best_q]
                bk = self.current_backup_qualities.get(best_q) or next(iter(self.current_backup_qualities.values()), None) if self.current_backup_qualities else None
                self._live_primary_backup_url = bk
                self._set_vod_seek_controls_visible(True)
                self._sync_info_bar_from_state()
                self._update_live_badge_state()
                self._sync_live_time_widgets()
                return None
        except Exception:
            pass
    # Normalizza sempre la mappa qualità in ordine decrescente (qualità massima per prima)
    try:
        from .ad_stripper_dvr import _normalize_quals_map, _filter_highres_backups
        if args and isinstance(args[0], dict) and args[0]:
            norm_q = _normalize_quals_map(args[0])
            args_list = list(args)
            args_list[0] = norm_q
            if len(args_list) > 4 and isinstance(args_list[4], dict) and args_list[4]:
                args_list[4] = _filter_highres_backups(norm_q, [("Backup", args_list[4])])
            args = tuple(args_list)
        elif isinstance(kwargs.get("qualities_dict"), dict) and kwargs["qualities_dict"]:
            norm_q = _normalize_quals_map(kwargs["qualities_dict"])
            kwargs["qualities_dict"] = norm_q
            if isinstance(kwargs.get("backup_quals"), dict) and kwargs["backup_quals"]:
                kwargs["backup_quals"] = _filter_highres_backups(norm_q, [("Backup", kwargs["backup_quals"])])
    except Exception:
        pass
    res = _state.orig._orig_apply_stream_ready(self, *args, **kwargs)
    if getattr(self, "is_playing_vod", False) and getattr(self, "_vod_force_zero_pending", False):
        self._vod_started_at = time.monotonic()
    try:
        self._set_vod_seek_controls_visible(True)
        self._sync_info_bar_from_state()
        self._update_live_badge_state()
    except Exception:
        pass
    self.after(400, self._sync_active_player_volume)
    self.after(1300, self._sync_active_player_volume)
    return res

def _redesigned_toggle_chat(self):
    if getattr(self, "is_gaming_mode", False):
        return None
    if getattr(self, "_fs_overlay_active", False):
        return _redesigned_toggle_chat_in_fullscreen(self)
    return _state.orig._orig_toggle_chat(self)

def _redesigned_toggle_theater_mode(self):
    if getattr(self, "is_gaming_mode", False):
        return None
    return _atomic_window_transition(self, lambda: _state.orig._orig_toggle_theater(self))

def _redesigned_update_top4(self):
    """Popola le Top 5 categorie in basso a sinistra ordinate per spettatori e ricalcola il font uniforme massimo."""
    if getattr(self, "is_gaming_mode", False):
        return None
    slots = list(getattr(self, "_cat_quick_slots", None) or [])[:5]
    cats = list(getattr(self, "_categories_data", None) or getattr(self, "categories_data", None) or [])
    if slots and cats:
        top_cats = sorted(cats, key=lambda c: -int((c or {}).get("viewers") or 0))[:5]
        for slot, cat in zip(slots, top_cats):
            try:
                c_disp = str(cat.get("display_name") or cat.get("name") or "").strip()
                cat_slug = str(cat.get("name") or c_disp).strip()
                slot["cat_name"] = cat_slug
                slot["disp_name"] = c_disp
                slot["click_fn"] = lambda cn=cat_slug: self._open_category_streams(cn)
                lbl_thumb = slot.get("thumb_lbl")
                if lbl_thumb and lbl_thumb.winfo_exists():
                    lbl_thumb.configure(width=68, height=44)
                    av_url = str(cat.get("avatar_url") or "").strip()
                    if av_url and hasattr(self, "_load_cached_thumb_async"):
                        self._load_cached_thumb_async(
                            lbl_thumb, av_url,
                            size=(68, 44), circle=False, cover=True, corner_radius=6,
                            guard_win=self, keep_text=False,
                        )
            except Exception:
                pass
    else:
        _state.orig._orig_update_top4(self)
        for slot in slots:
            lbl = slot.get("thumb_lbl")
            if lbl and lbl.winfo_exists():
                lbl.configure(width=68, height=44)
    try:
        from .layout import _sync_cat_marquee_theme, recompute_top5_categories_uniform_font
        _sync_cat_marquee_theme(self)
        recompute_top5_categories_uniform_font(self)
    except Exception:
        pass
    try:
        from .home_view import schedule_home_refresh
        schedule_home_refresh(self, delay_ms=140)
    except Exception:
        pass

def _redesigned_claim_drop_reward(self, drop_instance_id):
    """Riscatta un Drop e gestisce eventuale blocco IntegrityCheckFailed di Twitch."""
    if not self.oauth_token or not drop_instance_id:
        return False
    payload = {
        "operationName": "DropsPage_ClaimDropRewards",
        "variables": {"input": {"dropInstanceID": str(drop_instance_id)}},
        "extensions": {
            "persistedQuery": {
                "version": 1,
                "sha256Hash": "a455deea71bdc9015b78eb49f4acfbce8baa7ccbedd28e549bb025bd0f751930",
            }
        },
    }
    try:
        res = self.gql_post(
            payload, use_auth=True,
            custom_client_id=getattr(self, "auth_client_id", "") or getattr(_state.core, "GQL_CLIENT_ID", "")
        )
        if "errors" not in res:
            return True
        # Twitch blocca il riscatto da app esterne (IntegrityCheckFailed):
        # se il click è dell'utente (thread UI) chiediamo conferma con avviso a tema prima di aprire il link.
        import threading
        if threading.current_thread() is threading.main_thread():
            import webbrowser
            url = "https://www.twitch.tv/drops/inventory"
            if getattr(self, "_active_app_ref", None):
                _confirm_external_link(self._active_app_ref, url, lambda: webbrowser.open(url))
            else:
                webbrowser.open(url)
        return False
    except Exception:
        import threading
        if threading.current_thread() is threading.main_thread():
            import webbrowser
            url = "https://www.twitch.tv/drops/inventory"
            if getattr(self, "_active_app_ref", None):
                _confirm_external_link(self._active_app_ref, url, lambda: webbrowser.open(url))
            else:
                webbrowser.open(url)
        return False

def _refresh_viewers_30s(self):
    """Aggiorna ogni 30s il contatore spettatori della live attiva e delle schede sidebar."""
    if not getattr(self, "app_running", True):
        return
    if getattr(self, "is_gaming_mode", False):
        self.after(30000, self._refresh_viewers_30s)
        return

    def _worker():
        try:
            if not hasattr(self, "engine"):
                return
            logins = set()
            cur_ch = (getattr(self, "current_channel", "") or "").strip().lower()
            is_vod = bool(getattr(self, "is_playing_vod", False))
            if cur_ch and not is_vod:
                logins.add(cur_ch)
            for pool in (getattr(self, "fav_data", []), getattr(self, "followed_data", [])):
                for it in (pool or []):
                    if it.get("is_live") and it.get("login"):
                        logins.add(str(it["login"]).strip().lower())
            if not logins:
                return
            # Batch GQL query per tutti i canali live
            fields = " ".join(
                f'u{i}: user(login: "{lg}") {{ login stream {{ viewersCount }} }}'
                for i, lg in enumerate(list(logins)[:35])
            )
            res = self.engine.gql_post({"query": f"query {{ {fields} }}"}, use_auth=False)
            data = (res or {}).get("data") or {}
            counts = {}
            for val in data.values():
                if isinstance(val, dict) and val.get("login"):
                    st = val.get("stream")
                    counts[str(val["login"]).lower()] = int((st or {}).get("viewersCount") or 0) if st else 0

            def _apply():
                try:
                    if cur_ch and not is_vod and cur_ch in counts and getattr(self, "viewers_pill", None):
                        if self.viewers_pill.winfo_exists():
                            self.viewers_pill.configure(text=f" {_format_viewers_compact(counts[cur_ch])}")
                    for pool in (getattr(self, "fav_data", []), getattr(self, "followed_data", [])):
                        for it in (pool or []):
                            lg = str(it.get("login", "")).lower()
                            if lg in counts:
                                it["viewers"] = counts[lg]
                    for lg, lbl in list((getattr(self, "_card_viewer_labels", None) or {}).items()):
                        if lg in counts and lbl is not None and lbl.winfo_exists():
                            lbl.configure(text=_format_viewers_compact(counts[lg]))
                except Exception:
                    pass

            self.after(0, _apply)
        except Exception:
            pass

    import threading
    threading.Thread(target=_worker, daemon=True).start()
    self.after(30000, self._refresh_viewers_30s)

def _kill_proc_hard(proc):
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=0.2)
            except Exception:
                pass
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass

def _kill_child_mpv_processes(app_obj=None):
    import os, sys
    if app_obj is not None:
        _kill_proc_hard(getattr(app_obj, "mpv_proc", None))
        _kill_proc_hard(getattr(app_obj, "_clip_preview_mpv", None))
        for tile in list(getattr(app_obj, "multi_tiles", None) or []):
            if isinstance(tile, dict):
                _kill_proc_hard(tile.get("mpv_proc"))
        for proc in list(getattr(app_obj, "_tracked_mpv_procs", None) or []):
            _kill_proc_hard(proc)
    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes
            TH32CS_SNAPPROCESS = 0x00000002
            PROCESS_TERMINATE = 0x0001
            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(wintypes.ULONG)),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32FirstW.restype = wintypes.BOOL
            k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32NextW.restype = wintypes.BOOL
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            k32.TerminateProcess.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

            INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
            snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
            if snap and snap != INVALID_HANDLE_VALUE:
                try:
                    pe = PROCESSENTRY32W()
                    pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                    my_pid = os.getpid()
                    if k32.Process32FirstW(snap, ctypes.byref(pe)):
                        while True:
                            if pe.th32ParentProcessID == my_pid and str(pe.szExeFile).lower() == "mpv.exe":
                                h = k32.OpenProcess(PROCESS_TERMINATE, False, pe.th32ProcessID)
                                if h and h != INVALID_HANDLE_VALUE:
                                    try:
                                        k32.TerminateProcess(h, 1)
                                    finally:
                                        k32.CloseHandle(h)
                            if not k32.Process32NextW(snap, ctypes.byref(pe)):
                                break
                finally:
                    k32.CloseHandle(snap)
        except Exception:
            pass

def _redesigned_stop_all_engines(self, *args, **kwargs):
    try:
        from .saved_vods import save_current_media_progress
        save_current_media_progress(self, force=True)
    except Exception:
        pass
    # Silenzia e scollega IMMEDIATAMENTE VLC prima di qualsiasi stop (evita audio residuo o sovrapposto su switch MPV<->VLC)
    vp = getattr(self, "vlc_player", None)
    if vp is not None:
        try:
            vp.audio_set_mute(True)
        except Exception:
            pass
        try:
            vp.audio_set_volume(0)
        except Exception:
            pass
        try:
            vp.stop()
        except Exception:
            pass
        try:
            vp.set_media(None)
        except Exception:
            pass
    proc = getattr(self, "mpv_proc", None)
    if proc is not None:
        if not hasattr(self, "_tracked_mpv_procs") or self._tracked_mpv_procs is None:
            self._tracked_mpv_procs = set()
        self._tracked_mpv_procs.add(proc)
    _kill_proc_hard(proc)
    res = _state.orig._orig_stop_all_engines(self, *args, **kwargs) if _state.orig._orig_stop_all_engines else None
    _kill_child_mpv_processes(self)
    # Ricontrolla VLC post-orig nel caso avesse ancora media attaccato
    if vp is not None:
        try:
            vp.audio_set_mute(True)
            vp.set_media(None)
        except Exception:
            pass
    try:
        self.mpv_proc = None
        if hasattr(self, "_tracked_mpv_procs") and isinstance(self._tracked_mpv_procs, set):
            self._tracked_mpv_procs.clear()
    except Exception:
        pass
    try:
        if getattr(self, "app_running", False):
            self.after(30, self._refresh_wallpaper_surfaces)
    except Exception:
        pass
    return res

def _redesigned_on_close(self, *args, **kwargs):
    try:
        from .live_diagnostics import live_diag_on_session_end
        live_diag_on_session_end(reason="app_closed", sync=True)
    except Exception:
        pass
    try:
        if hasattr(self, "close_info_sheet"):
            self.close_info_sheet(immediate=True)
        if hasattr(self, "_dismiss_all_tooltips"):
            self._dismiss_all_tooltips()
    except Exception:
        pass
    if getattr(self, "_fs_overlay_active", False):
        try:
            _exit_overlay_fullscreen(self)
        except Exception:
            pass
    try:
        fs_w = getattr(self, "_fs_host_win", None)
        if fs_w is not None and fs_w.winfo_exists():
            fs_w.destroy()
    except Exception:
        pass
    try:
        from .saved_vods import save_current_media_progress
        save_current_media_progress(self, force=True)
    except Exception:
        pass
    try:
        from .cloud_sync import flush_cloud_sync_on_close
        flush_cloud_sync_on_close(self)
    except Exception:
        pass
    try:
        from .watch_party import leave_watch_party
        leave_watch_party(self, silent=False)
    except Exception:
        pass
    try:
        self.app_running = False
    except Exception:
        pass
    for _job_attr in (
        "_wp_refresh_job",
        "_cat_search_debounce_id",
        "_cat_resize_after",
        "_search_resize_after",
        "_hype_countdown_job",
        "_info_title_fit_job",
    ):
        try:
            _jid = getattr(self, _job_attr, None)
            if _jid is not None:
                setattr(self, _job_attr, None)
                self.after_cancel(_jid)
        except Exception:
            pass
    try:
        miner = getattr(self, "tdm_miner", None)
        if miner is not None:
            miner.stop()
        from .hype_train import stop_hype_train_watcher
        stop_hype_train_watcher(self)
        self._vod_chat_session_id = int(getattr(self, "_vod_chat_session_id", 0) or 0) + 1
        _kill_child_mpv_processes(self)
    except Exception:
        pass
    res = _state.orig._orig_on_close(self, *args, **kwargs) if _state.orig._orig_on_close else None
    try:
        _kill_child_mpv_processes(self)
    except Exception:
        pass
    return res
