import ctypes
import ctypes.wintypes as wt
import sys
import tkinter as tk
import customtkinter as ctk

from . import _state
from .anim import (
    _win_toplevel_hwnd,
    animate_toplevel_pop_in,
    animate_toplevel_pop_out,
    cancel_widget_anim,
)
from .theme import THEME


INFO_SECTIONS = (
    (
        "_icon_shield",
        False,
        "Live senza pubblicità e sempre alla massima qualità (1080p60)",
        (
            (
                "Blocco pubblicità locale (Ad-Stripper)",
                "un proxy HLS integrato analizza la playlist in tempo reale e rimuove pre-roll, mid-roll e inserzioni stitched-ad (Amazon, Adform, DCM) prima che raggiungano il player, mantenendo la sequenza video continua senza salti indietro.",
            ),
            (
                "Nessun calo di qualità",
                "sorgente principale e backup vengono caricati in parallelo e filtrati sulla fascia di risoluzione più alta disponibile, evitando cali improvvisi a 480p, 360p o solo audio durante gli ad-break o i cambi sorgente.",
            ),
            (
                "Failover automatico e tenuta di rete",
                "se una sorgente rallenta o viene colpita da pubblicità, Twixy passa automaticamente a flussi puliti di riserva (incluso il profilo PS4 a 1080p60) e assorbe fino a 1-2% di perdita pacchetti senza bloccare la visione.",
            ),
        ),
    ),
    (
        "_star_vod_icon",
        True,
        "Archivio VOD (inclusi VOD solo per Sub) e Chat Replay",
        (
            (
                "Accesso anche ai VOD Sub-Only",
                "nell'Archivio VOD di ogni canale trovi e puoi riprodurre direttamente nel player anche le repliche contrassegnate come SUB-ONLY.",
            ),
            (
                "Apertura immediata da qualsiasi punto",
                "apri l'Archivio VOD dal tasto VOD sulle schede streamer, dal pulsante Archivio VOD nella barra inferiore oppure premi Apri il VOD durante una diretta per rivedere la live in corso dall'inizio (00:00:00).",
            ),
            (
                "Chat Replay e navigazione precisa",
                "la chat registrata scorre sincronizzata al secondo anche dopo pause o spostamenti nella timeline, con tasti Indietro 10s e Avanti 30s dotati di accumulo multi-click.",
            ),
            (
                "Ritorno rapido alla diretta",
                "se stai guardando un VOD mentre lo streamer è live, il suo avatar nella barra info mostra un anello viola cliccabile per passare subito alla diretta.",
            ),
        ),
    ),
    (
        "_icon_gift",
        False,
        "Drop Mining automatico e Punti Canale (Twitch Drops Miner)",
        (
            (
                "Miner integrato in 4 schede",
                "dal menu utente in alto a destra apri Twitch Drops per accedere a Miner, Inventario, Impostazioni e Guida senza programmi esterni.",
            ),
            (
                "Avanzamento in background",
                "ogni 20 secondi invia segnali HLS a banda minima sul canale idoneo e riceve i progressi in tempo reale tramite WebSocket PubSub dedicato.",
            ),
            (
                "Coda e priorità su misura",
                "aggiungi o rimuovi giochi dalla coda, imposta liste di Priorità o Esclusi, scegli la strategia automatica (Solo priorità, Scadenza più vicina, Disponibilità più bassa) e decidi se dare precedenza alla live che stai già guardando.",
            ),
            (
                "Riscatto automatico",
                "riscatta in automatico sia i Drop completati (aprendo l'Inventario nel browser solo se Twitch richiede verifica di integrità) sia i bonus da +50 Punti Canale.",
            ),
        ),
    ),
    (
        "_icon_gamepad",
        False,
        "Modalità Gaming (Consumo RAM al minimo)",
        (
            (
                "Solo il video, zero distrazioni",
                "attivandola dal pulsante Gaming Mode nella barra del player, l'intera finestra mostra esclusivamente la live o il VOD con 3 controlli essenziali in basso a destra (Disattiva Gaming Mode, PiP e Schermo Intero).",
            ),
            (
                "Zero interruzioni",
                "motore video, proxy, qualità e stream in riproduzione restano identici senza ricaricare la live.",
            ),
            (
                "Taglio risorse e RAM",
                "spegne chat (IRC e VOD replay), Drop Mining, PubSub, Hype Train, menu e controlli in background, svuota le cache grafiche (sfondi, emote animate, miniature) e comprime la memoria RAM del processo; disattivandola tutto torna allo stato precedente.",
            ),
        ),
    ),
    (
        "_icon_multiview_idle",
        False,
        "MultiLive (fino a 4 dirette contemporanee)",
        (
            (
                "Griglia 2-4 stream",
                "dal tasto MultiLive nella sidebar o nella barra controlli puoi comporre una griglia con un minimo di 2 e un massimo di 4 dirette contemporanee.",
            ),
            (
                "Selezione rapida",
                "aggiungi canali dai Preferiti o Seguiti online, dal menu azioni sulle schede oppure digitando manualmente il nome del canale Twitch.",
            ),
            (
                "Chat multi-canale",
                "cambia al volo il canale attivo nella chat mentre guardi la griglia ed esci in qualsiasi momento con Fine Multilive.",
            ),
        ),
    ),
    (
        "_icon_watch_party",
        False,
        "Modalità Sync Watch-Party (Stanza condivisa e Chat privata)",
        (
            (
                "Stanza con invito cifrato e ruolo Leader",
                "premi Watch Party nella barra controlli o nella sidebar destra per creare una stanza (generando un invito ad alta sicurezza da 80 bit con chiave pubblica Ed25519 del Leader) oppure incolla l'invito ricevuto da un amico per entrare come Ospite.",
            ),
            (
                "Cambio live del Leader e Pausa condivisa",
                "il Leader sceglie quale live o VOD trasmettere e quando cambia canale tutti i partecipanti lo seguono automaticamente; chiunque nella stanza può mettere in pausa o riprendere la visione per tutti, mentre il volume audio resta sempre personale.",
            ),
            (
                "Sincronizzazione intelligente VOD e Dirette",
                "sulle dirette sincronizza canale e pausa lasciando intatta la latenza ottimale di ciascun utente; sui VOD compensa lo scarto d'orologio tra i PC, corregge dolcemente la velocità (0,98x / 1,02x) per piccoli scarti (0,3s–1,5s) ed esegue il salto diretto oltre 1,5 secondi.",
            ),
            (
                "Chat privata E2E e gestione stanza",
                "comunica nella chat privata della stanza (cifrata End-to-End con HKDF-SHA256; i broker MQTT pubblici vedono solo metadati di rete come IP, orario e dimensione pacchetti), usa Ignora (locale) per silenziare un partecipante o Ricrea stanza per generare un nuovo invito.",
            ),
        ),
    ),
    (
        "_icon_settings",
        False,
        "Modalità Turbo 0 Delay",
        (
            (
                "Off",
                "configurazione standard, massima stabilità e priorità al blocco pubblicità (rimettendola su Off vengono ripristinati automaticamente motore, proxy e buffer precedenti).",
            ),
            (
                "Livello 1 (Bilanciato)",
                "imposta MPV low-latency con Xtra Direct (Embed), accorcia la coda HLS, riduce il buffer a circa 0,45 secondi e usa un leggero catch-up (1,06x) per restare vicino alla diretta.",
            ),
            (
                "Livello 2 (Estremo)",
                "aggancia l'ultimo segmento live (-1), aggiorna la playlist ogni 0,20 secondi, porta il buffer video a circa 0,15 secondi (audio 0,03s) e accelera il catch-up a 1,08x per una latenza vicinissima all'app telefono.",
            ),
            (
                "Avvertenza",
                "con Turbo attivo (soprattutto al Livello 2) possono comparire occasionalmente pubblicità o micro-scatti se la connessione perde pacchetti.",
            ),
        ),
    ),
    (
        "_icon_clip",
        False,
        "Salvataggio Clip in locale (Clip Studio)",
        (
            (
                "Ritaglio diretto sul PC",
                "premi il tasto Clip nella barra del player per aprire il Clip Studio integrato.",
            ),
            (
                "Buffer continuo fino a 30 minuti",
                "registra in locale la diretta per permetterti di salvare clip degli ultimi 30 secondi oppure spezzoni più lunghi (fino a oltre 2 minuti) senza passare dal sito Twitch.",
            ),
        ),
    ),
    (
        "_icon_bookmark_idle",
        False,
        "Salvataggio minutaggio e VOD Salvati",
        (
            (
                "Ripresa automatica al secondo",
                "guardando un VOD per almeno 5 secondi, Twixy memorizza automaticamente il minutaggio in locale (fino a 60 voci recenti) e riparte da quel punto anche se lo riapri dall'Archivio VOD.",
            ),
            (
                "Salvataggio manuale (Segnalibro)",
                "con il pulsante Salva accanto al menu qualità puoi fissare manualmente sia un VOD sia una live in corso (Twixy recupera in background il relativo VOD e ne salva il minutaggio).",
            ),
            (
                "Accesso rapido e archivio completo",
                "nella Home Dashboard trovi la sezione VOD da recuperare con i tuoi VOD recenti e la barra di avanzamento; cliccando Mostra tutti si apre l'elenco completo con filtro per canale, gioco o titolo.",
            ),
        ),
    ),
    (
        "_icon_settings",
        False,
        "Motori Video integrati e Proxy Anti-Ad",
        (
            (
                "MPV (GPU Engine)",
                "già incluso a 64-bit; sfrutta l'accelerazione hardware GPU per la massima fluidità con basso utilizzo CPU, usa 6 secondi di readahead live (96 MB) e 20 secondi sui VOD (128 MB) ed è il motore richiesto dalla modalità Turbo 0 Delay.",
            ),
            (
                "VLC (LibVLC)",
                "già incluso a 64-bit; motore alternativo ad alta stabilità con decodifica software (evita i blocchi hardware D3D11VA sui cambi risoluzione HLS di Twitch), audio DirectSound, cache da circa 2,5 secondi sulle live e 3,5 secondi sui VOD con riconnessione HTTP.",
            ),
            (
                "Xtra Direct (Embed No-Ad) [Consigliato]",
                "connessione diretta Embed/Popout anonima da Twitch per avvio rapido a 1080p60 e zero stalli, con sorgenti PS4 e Proxy pronte in parallelo come backup.",
            ),
            (
                "Proxy Luminous (1080p60 No-Ad)",
                "usa i proxy europei Luminous (eu ed eu2 in parallelo, con fallback as) e passa automaticamente su Embed/PS4 in caso di rallentamenti.",
            ),
            (
                "Xtra Direct Usher (Android)",
                "flussi diretti dai server Usher di Twitch senza proxy esterni, con pubblicità filtrate localmente dall'Ad-Stripper.",
            ),
        ),
    ),
    (
        "_icon_user_accent",
        False,
        "Accesso all'account Twitch",
        (
            (
                "Modalità Ospite o Account",
                "Twixy funziona anche senza login per vedere live, VOD e categorie, mentre accedendo sblocchi la lista Seguiti, l'invio di messaggi in chat, il Drop Mining, il riscatto automatico dei Punti Canale, le Notifiche e lo stato Segui sincronizzato.",
            ),
            (
                "Procedura di accesso",
                "clicca su Accedi in alto a destra (accanto a questo pulsante Info), seleziona Account e Login e completa l'accesso nella scheda Account. A login completato vedrai il tuo nome utente in alto a destra.",
            ),
            (
                "Conferma link esterni",
                "per operazioni protette da Twitch che richiedono il browser (collegamento account per i Drop o alcune azioni di follow/riscatto), Twixy chiede sempre conferma prima di aprire la pagina esterna.",
            ),
        ),
    ),
    (
        "_icon_chat",
        False,
        "Extra, Chat potenziata e Controlli rapidi",
        (
            (
                "Chat avanzata ed Emote",
                "connessione IRC/WSS con riconnessione automatica, badge ufficiali ed emote statiche e animate di Twitch, 7TV, BetterTTV e FrankerFaceZ con Emote Picker filtrabile per sorgente; se scorri verso l'alto, lo scorrimento si mette in pausa e compare il tasto rapido per tornare in fondo.",
            ),
            (
                "Eventi Live in cima alla chat",
                "banner in tempo reale per Treno dell'Hype, Treno del Tesoro (con stato sconto sub), Golden Kappa Train e Messaggi Fissati (alternabili tra loro se presenti insieme), oltre a Sondaggi, Pronostici (Bet) e menu Ricompense Punti Canale.",
            ),
            (
                "Ricerca Categorie globale",
                "in Categorie -> ESPLORA cerchi qualsiasi gioco o categoria esistente su Twitch (anche con piccoli errori di battitura) e puoi sfogliare fino a 100 live per categoria.",
            ),
            (
                "Modalità schermo e scorciatoie",
                "Schermo Intero istantaneo senza sfarfallii (doppio click sul video, tasto F o ESC per uscire, cursore nascosto dopo 2 secondi di inattività, Spazio per pausa), Modalità Teatro, Picture-in-Picture (PiP) ridimensionabile e cambio immediato tra Tema Scuro (Obsidian Viola) e Tema Chiaro dalle impostazioni.",
            ),
        ),
    ),
)


def _bind_win32_owner(win, app):
    if not sys.platform.startswith("win"):
        return
    try:
        win_root = int(_win_toplevel_hwnd(win) or win.winfo_id() or 0)
        app_root = int(_win_toplevel_hwnd(app) or app.winfo_id() or 0)
        if win_root and app_root and win_root != app_root:
            u32 = ctypes.windll.user32
            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            set_wl = u32.SetWindowLongPtrW if is_64 else u32.SetWindowLongW
            set_wl.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
            set_wl.restype = ctypes.c_void_p
            set_wl(win_root, -8, app_root)
    except Exception:
        pass


def _compute_sheet_geometry(app):
    app.update_idletasks()
    ax = int(app.winfo_rootx() or 0)
    ay = int(app.winfo_rooty() or 0)
    aw = int(app.winfo_width() or 1280)
    ah = int(app.winfo_height() or 720)
    w = min(860, max(560, aw - 140))
    h = min(760, max(460, ah - 110))
    x = ax + max(16, (aw - w) // 2)
    y = ay + max(16, (ah - h) // 2)
    return w, h, x, y


def is_info_sheet_open(app):
    win = getattr(app, "_info_sheet_win", None)
    if win is None:
        return False
    try:
        return bool(getattr(app, "_info_sheet_open", False) and win.winfo_exists())
    except Exception:
        return False


def _sync_info_btn_active(app, active):
    btn = getattr(app, "info_help_btn", None)
    if btn is None:
        return
    try:
        if not btn.winfo_exists():
            return
        if active:
            btn.configure(
                fg_color=("#EDE9FE", "#2B1E4E"),
                hover_color=("#DDD6FE", "#362563"),
                border_width=1,
                border_color=THEME["accent"],
                text_color=THEME["accent"],
            )
            ico = getattr(app, "_icon_info_q", None)
            if ico is not None:
                btn.configure(image=ico, text="")
        else:
            btn.configure(
                fg_color="transparent",
                hover_color=("#EDE9FE", "#261B44"),
                border_width=0,
                border_color=THEME["border"],
                text_color=THEME["accent"],
            )
            ico = getattr(app, "_icon_info_q", None)
            if ico is not None:
                btn.configure(image=ico, text="")
    except Exception:
        pass


def close_info_sheet(self, immediate=False):
    self._info_sheet_open = False
    _sync_info_btn_active(self, False)
    win = getattr(self, "_info_sheet_win", None)
    self._info_sheet_win = None
    if win is None:
        return
    try:
        if not win.winfo_exists():
            return
    except Exception:
        return
    if immediate:
        cancel_widget_anim(win)
        try:
            win.destroy()
        except Exception:
            pass
        return
    animate_toplevel_pop_out(win, end_dy=-18, duration_ms=130)


def open_info_sheet(self, animate=True):
    if hasattr(self, "_dismiss_all_tooltips"):
        self._dismiss_all_tooltips()
    if hasattr(self, "_close_account_bubble"):
        self._close_account_bubble()
    if getattr(self, "_inapp_menu_open", False) and hasattr(self, "close_inapp_menu"):
        self.close_inapp_menu()

    close_info_sheet(self, immediate=True)

    is_light = str(ctk.get_appearance_mode()).strip().lower() == "light"
    sheet_bg = ("#F6F4FC", "#0F0D18")
    card_bg = ("#FFFFFF", "#171426")
    hdr_bg = ("#EFEAFC", "#151126")
    outer_hex = "#F6F4FC" if is_light else "#0F0D18"

    w, h, x, y = _compute_sheet_geometry(self)

    win = tk.Toplevel(self)
    win.withdraw()
    win.overrideredirect(True)
    win.configure(bg=outer_hex)
    win._deactivate_windows_window_header_manipulation = True
    try:
        win.transient(self)
    except Exception:
        pass
    self._info_sheet_win = win
    self._info_sheet_open = True
    _sync_info_btn_active(self, True)

    shell = ctk.CTkFrame(
        win,
        fg_color=sheet_bg,
        corner_radius=16,
        border_width=2,
        border_color=THEME["border_glow"],
    )
    shell.pack(fill="both", expand=True)

    header = ctk.CTkFrame(
        shell,
        fg_color=hdr_bg,
        height=68,
        corner_radius=14,
        border_width=1,
        border_color=THEME["border"],
    )
    header.pack(fill="x", padx=12, pady=(12, 8))
    header.pack_propagate(False)

    h_left = ctk.CTkFrame(header, fg_color="transparent")
    h_left.pack(side="left", fill="y", padx=(14, 10), pady=10)

    logo_img = getattr(self, "logo_ctk_image", None)
    if logo_img is not None:
        ctk.CTkLabel(
            h_left, text="", image=logo_img, fg_color="transparent"
        ).pack(side="left", padx=(0, 10))

    h_txt = ctk.CTkFrame(h_left, fg_color="transparent")
    h_txt.pack(side="left", fill="y")

    ctk.CTkLabel(
        h_txt,
        text="Guida a Twixy Desktop",
        font=ctk.CTkFont("Segoe UI", 18, "bold"),
        text_color=THEME["text_main"],
        anchor="w",
    ).pack(anchor="w")

    ctk.CTkLabel(
        h_txt,
        text="Client desktop standalone per Windows — funzioni, motori video e controlli",
        font=ctk.CTkFont("Segoe UI", 11),
        text_color=THEME["text_dim"],
        anchor="w",
    ).pack(anchor="w")

    ctk.CTkButton(
        header,
        text="Chiudi",
        width=84,
        height=34,
        corner_radius=10,
        fg_color=THEME["live_red"],
        hover_color="#EF4444",
        text_color="#FFFFFF",
        font=ctk.CTkFont("Segoe UI", 12, "bold"),
        command=lambda: close_info_sheet(self),
    ).pack(side="right", padx=(8, 14))

    scroll = ctk.CTkScrollableFrame(
        shell,
        fg_color="transparent",
        corner_radius=10,
        scrollbar_button_color=THEME["bg_btn_sec_alt"],
        scrollbar_button_hover_color=THEME["accent"],
    )
    scroll.pack(fill="both", expand=True, padx=12, pady=(0, 8))

    if hasattr(self, "_install_clean_scroll"):
        try:
            self._install_clean_scroll(scroll, extra_widgets=(win, shell))
        except Exception:
            pass

    wrap_w = max(400, w - 110)

    intro_card = ctk.CTkFrame(
        scroll,
        fg_color=card_bg,
        corner_radius=12,
        border_width=1,
        border_color=THEME["border_glow"],
    )
    intro_card.pack(fill="x", padx=4, pady=(2, 10))

    ctk.CTkLabel(
        intro_card,
        text=(
            "Twixy è il client desktop standalone per Windows pensato per offrirti il massimo controllo "
            "su Twitch: zero pubblicità, massima qualità, funzioni avanzate già integrate e nessuna "
            "dipendenza esterna da installare."
        ),
        font=ctk.CTkFont("Segoe UI", 13),
        text_color=THEME["text_main"],
        justify="left",
        anchor="w",
        wraplength=wrap_w,
    ).pack(fill="x", padx=16, pady=12)

    for icon_attr, use_accent_pill, sec_title, bullets in INFO_SECTIONS:
        card = ctk.CTkFrame(
            scroll,
            fg_color=card_bg,
            corner_radius=12,
            border_width=1,
            border_color=THEME["border"],
        )
        card.pack(fill="x", padx=4, pady=(0, 10))

        sec_hdr = ctk.CTkFrame(card, fg_color="transparent")
        sec_hdr.pack(fill="x", padx=14, pady=(12, 6))

        ico_img = getattr(self, icon_attr, None)
        if ico_img is not None:
            ico_box = ctk.CTkFrame(
                sec_hdr,
                width=30,
                height=30,
                corner_radius=8,
                fg_color=THEME["accent"] if use_accent_pill else THEME["bg_tag"],
                border_width=0 if use_accent_pill else 1,
                border_color=THEME["border"],
            )
            ico_box.pack(side="left", padx=(0, 10))
            ico_box.pack_propagate(False)
            ctk.CTkLabel(ico_box, text="", image=ico_img, fg_color="transparent").pack(expand=True)
        else:
            dot_box = ctk.CTkFrame(sec_hdr, width=6, height=20, corner_radius=3, fg_color=THEME["accent"])
            dot_box.pack(side="left", padx=(0, 10))
            dot_box.pack_propagate(False)

        ctk.CTkLabel(
            sec_hdr,
            text=sec_title,
            font=ctk.CTkFont("Segoe UI", 14, "bold"),
            text_color=THEME["text_main"],
            anchor="w",
            justify="left",
            wraplength=wrap_w - 44,
        ).pack(side="left", fill="x", expand=True)

        ctk.CTkFrame(card, fg_color=THEME["border"], height=1).pack(fill="x", padx=14, pady=(0, 8))

        for idx_b, (lead, body_txt) in enumerate(bullets):
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=(0, 8 if idx_b < len(bullets) - 1 else 12))

            ctk.CTkLabel(
                row,
                text="•",
                font=ctk.CTkFont("Segoe UI", 13, "bold"),
                text_color=THEME["text_purple"],
                width=14,
                anchor="nw",
            ).pack(side="left", anchor="n", padx=(0, 6))

            txt_col = ctk.CTkFrame(row, fg_color="transparent")
            txt_col.pack(side="left", fill="x", expand=True)

            ctk.CTkLabel(
                txt_col,
                text=f"{lead}:",
                font=ctk.CTkFont("Segoe UI", 12, "bold"),
                text_color=THEME["text_main"],
                anchor="w",
                justify="left",
                wraplength=wrap_w - 30,
            ).pack(fill="x", anchor="w")

            ctk.CTkLabel(
                txt_col,
                text=body_txt,
                font=ctk.CTkFont("Segoe UI", 12),
                text_color=THEME["text_dim"],
                anchor="w",
                justify="left",
                wraplength=wrap_w - 30,
            ).pack(fill="x", anchor="w", pady=(1, 0))

    footer = ctk.CTkFrame(shell, fg_color="transparent", height=34)
    footer.pack(fill="x", padx=16, pady=(0, 10))
    footer.pack_propagate(False)

    ctk.CTkLabel(
        footer,
        text="Scorri per leggere tutta la guida • Premi ESC o clicca fuori per chiudere",
        font=ctk.CTkFont("Segoe UI", 11),
        text_color=THEME["text_dim"],
        anchor="w",
    ).pack(side="left")

    win.bind("<Escape>", lambda _e: close_info_sheet(self))

    win.geometry(f"{w}x{h}+{x}+{y}")
    win.update_idletasks()
    _bind_win32_owner(win, self)

    if not getattr(self, "_info_sheet_root_sync_bound", False):
        self._info_sheet_root_sync_bound = True

        def _on_root_cfg(e):
            if getattr(e, "widget", None) is self and is_info_sheet_open(self):
                w_cur = getattr(self, "_info_sheet_win", None)
                if w_cur is not None and w_cur.winfo_exists():
                    nw, nh, nx, ny = _compute_sheet_geometry(self)
                    w_cur.geometry(f"{nw}x{nh}+{nx}+{ny}")

        def _on_root_unmap(e):
            if getattr(e, "widget", None) is self and is_info_sheet_open(self):
                close_info_sheet(self, immediate=True)

        self.bind("<Configure>", _on_root_cfg, add="+")
        self.bind("<Unmap>", _on_root_unmap, add="+")

    if animate:
        animate_toplevel_pop_in(win, start_dy=-22, duration_ms=195, start_alpha=0.08)
    else:
        win.deiconify()
        win.lift()
    try:
        win.focus_force()
    except Exception:
        pass


def toggle_info_sheet(self):
    if is_info_sheet_open(self):
        close_info_sheet(self)
    else:
        open_info_sheet(self, animate=True)


def refresh_info_sheet_theme(self):
    if is_info_sheet_open(self):
        open_info_sheet(self, animate=False)
    else:
        _sync_info_btn_active(self, False)
