# 01_config_e_entry.md

## FILE: backend_entry.py
```python
"""Entrypoint PyInstaller per il backend locale SCENA."""

from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path

# Assicura che vendor/twixy e vendor/vazn siano nel sys.path prima degli import
if getattr(sys, "frozen", False):
    _exe_dir = Path(sys.executable).resolve().parent
    _res_dir = Path(os.environ.get("SCENA_RESOURCES_DIR") or _exe_dir.parent.parent)
    for _sub in (_res_dir / "vendor" / "twixy", _res_dir / "vendor" / "vazn"):
        if _sub.is_dir() and str(_sub) not in sys.path:
            sys.path.insert(0, str(_sub))

from backend.server import main


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
```

## FILE: DESIGN.md
```markdown
# DESIGN.md — SCENA Design System (FreeTube-Inspired)

> **Source of Truth** per lo stile visivo di **SCENA**.
> Tutti i token base derivano direttamente dall'ispezione dei sorgenti di **FreeTube** (`D:\Progetti\FreeTube-development\src\renderer\themes.css`, `App.css`, `TopNav.scss`, `SideNav.css`, `ft-card.css`, `FtListVideo.scss`, `_ft-list-item.scss`).
> Ogni misura ha un **singolo valore esatto** (nessun intervallo) e ogni componente è etichettato **[MVP]** oppure **[Fase 2]**.

---

## 1. Visual Theme & Atmosphere

- **Stance estetica (Anti-AI-Slop):** *Utilitarian Open-Source Desktop Media Client*.
- **Atmosfera:** Piatta, calma, funzionale e leggibile, fedele a FreeTube e alle utility desktop open-source su GitHub.
- **Vincoli negativi espliciti:**
  - Vietati gradienti neon, glassmorphism, glow diffusi attorno alle card e splash screen decorativi.
  - Vietato l'uso di font monospace a scopo puramente estetico (consentito `tabular-nums` solo su numeri allineati).
  - Vietati colori hex hardcoded nei componenti: ogni colore deve referenziare un token CSS (`var(--...)`).
- **Identità SCENA:** Icona [logo.png](file:///D:/Progetti/SCENA/logo.png) e wordmark [scritta\_SCENA.webp](file:///D:/Progetti/SCENA/scritta_SCENA.webp) nel loading screen e nella TopBar.

---

## 2. Color Palette & Themes (Token Unificati)

Tutti e tre i temi espongono esattamente lo **stesso set di token CSS**.
**Regola d'uso dell'accento:** `--primary-color` (`#673ab7`) è riservato **esclusivamente alle superfici piene** (pulsanti primari, pill/badge pieni). Per **barre di avanzamento, bordi hover, focus ring, link e testo d'accento** si usa sempre `--accent-fg` (`#9575cd` su Dark e Black, `#5e35b1` su Light).

### 2.1 Tema Dark (Predefinito — FreeTube `.dark`) `[MVP]`
| Token CSS | Nome Descrittivo | Valore | Ruolo |
| :--- | :--- | :--- | :--- |
| `--bg-color` | Charcoal Matte | `#212121` | Sfondo area contenuti principale |
| `--side-nav-color` | Graphite Rail | `#262626` | Sfondo sidebar sinistra |
| `--card-bg-color` | Elevated Slate | `#303030` | TopBar, card, pannelli, modali |
| `--secondary-card-bg-color` | Translucent Ink | `rgb(0 0 0 / 75%)` | Badge durata, pill metadati |
| `--border-subtle-color` | Hairline Charcoal | `#3a3a3a` | Divisori e bordi discreti |
| `--side-nav-hover-color` | Recessed Charcoal | `#212121` | Sfondo hover sidebar e pulsanti icona |
| `--side-nav-active-color` | Active Slate | `#303030` | Voce selezionata/attiva in sidebar |
| `--search-bar-color` | Graphite Input | `#262626` | Campo di ricerca TopBar e input |
| `--primary-text-color` | Crisp Off-White | `#eeeeee` | Titoli, etichette primarie, testo UI |
| `--secondary-text-color` | Soft Silver | `#dddddd` | Sottotitoli, canali, descrizioni |
| `--tertiary-text-color` | Muted Ash | `#999999` | Metadati, date, contatori, stati secondari |
| `--primary-color` | Deep Purple Surface | `#673ab7` | **Solo superfici piene** (bottoni primari, badge pieni) |
| `--primary-color-text` | Pure White | `#ffffff` | Testo sopra `--primary-color` |
| `--accent-fg` | Soft Lavender Accent | `#9575cd` | Barre di avanzamento, bordi hover, focus ring, testo/link d'accento |
| `--scrollbar-color` | Quiet Gray | `#414141` | Scrollbar idle |
| `--scrollbar-color-hover` | Mid Gray | `#757575` | Scrollbar hover |
| `--primary-shadow-color` | Subtle Elevation Shadow | `rgb(0 0 0 / 75%)` | Ombra netta TopBar e SideNav |

### 2.2 Tema Black / OLED (FreeTube `.black`) `[MVP]`
| Token CSS | Nome Descrittivo | Valore | Ruolo |
| :--- | :--- | :--- | :--- |
| `--bg-color` | True OLED Black | `#000000` | Sfondo area contenuti principale |
| `--side-nav-color` | True OLED Black | `#000000` | Sfondo sidebar sinistra |
| `--card-bg-color` | True OLED Black | `#000000` | TopBar, card, pannelli (delimitati da `--border-subtle-color`) |
| `--secondary-card-bg-color` | Translucent Ink | `rgb(0 0 0 / 75%)` | Badge durata, pill metadati |
| `--border-subtle-color` | OLED Hairline | `#262626` | Separazione tra superfici nere |
| `--side-nav-hover-color` | Dark Charcoal | `#212121` | Sfondo hover sidebar e pulsanti icona |
| `--side-nav-active-color` | Active Slate | `#303030` | Voce selezionata/attiva in sidebar |
| `--search-bar-color` | Deep Graphite | `#262626` | Campo di ricerca TopBar e input |
| `--primary-text-color` | Crisp Off-White | `#eeeeee` | Titoli, etichette primarie, testo UI |
| `--secondary-text-color` | Soft Silver | `#dddddd` | Sottotitoli, canali, descrizioni |
| `--tertiary-text-color` | Neutral Ash | `#a3a3a3` | Metadati, date, contatori |
| `--primary-color` | Deep Purple Surface | `#673ab7` | **Solo superfici piene** (bottoni primari, badge pieni) |
| `--primary-color-text` | Pure White | `#ffffff` | Testo sopra `--primary-color` |
| `--accent-fg` | Soft Lavender Accent | `#9575cd` | Barre di avanzamento, bordi hover, focus ring, testo/link d'accento |
| `--scrollbar-color` | Steel Gray | `#515151` | Scrollbar idle |
| `--scrollbar-color-hover` | Muted Slate | `#424242` | Scrollbar hover |
| `--primary-shadow-color` | OLED Divider Shadow | `rgb(38 38 38 / 90%)` | Separazione TopBar e SideNav |

### 2.3 Tema Light (FreeTube `.light`) `[MVP]`
| Token CSS | Nome Descrittivo | Valore | Ruolo |
| :--- | :--- | :--- | :--- |
| `--bg-color` | Soft Paper Gray | `#f1f1f1` | Sfondo area contenuti principale |
| `--side-nav-color` | Pure White | `#ffffff` | Sfondo sidebar sinistra |
| `--card-bg-color` | Pure White | `#ffffff` | TopBar, card, pannelli |
| `--secondary-card-bg-color` | Light Mist | `#eeeeee` | Tag secondari e chips |
| `--border-subtle-color` | Soft Gray Border | `#dcdcdc` | Divisori e bordi discreti |
| `--side-nav-hover-color` | Pale Gray | `#e0e0e0` | Sfondo hover sidebar e pulsanti icona |
| `--side-nav-active-color` | Neutral Gray | `#d0d0d0` | Voce selezionata/attiva in sidebar |
| `--search-bar-color` | Subtle Off-White | `#f5f5f5` | Campo di ricerca TopBar e input |
| `--primary-text-color` | Deep Charcoal | `#212121` | Titoli, etichette primarie, testo UI |
| `--secondary-text-color` | Dark Slate | `#424242` | Sottotitoli, canali, descrizioni |
| `--tertiary-text-color` | Medium Gray | `#757575` | Metadati, date, contatori |
| `--primary-color` | Deep Purple Surface | `#673ab7` | **Solo superfici piene** (bottoni primari, badge pieni) |
| `--primary-color-text` | Pure White | `#ffffff` | Testo sopra `--primary-color` |
| `--accent-fg` | Deep Violet Ink | `#5e35b1` | Barre di avanzamento, bordi hover, focus ring, testo/link d'accento |
| `--scrollbar-color` | Light Silver | `#cccccc` | Scrollbar idle |
| `--scrollbar-color-hover` | Warm Silver | `#bdbdbd` | Scrollbar hover |
| `--primary-shadow-color` | Soft Mist Shadow | `rgb(200 200 200 / 75%)` | Ombra sottile TopBar e SideNav |

### 2.4 Token Semantici Globali (Condivisi tra i 3 Temi) `[MVP]`
| Token CSS | Nome Descrittivo | Valore | Ruolo |
| :--- | :--- | :--- | :--- |
| `--live-color` | Broadcast Red | `#ff2222` | Badge `LIVE` (testo `#ffffff`) |
| `--destructive-color` | Material Red | `#f44336` | Azioni distruttive ed errori critici (hover `#e53935`) |
| `--success-color` | Utility Green | `#4caf50` | Stato connesso WatchParty, nuova uscita nei Bookmark |
| `--warning-color` | Amber Notice | `#ff9800` | Cambio dominio in corso, buffering peer, riconnessione |

---

## 3. Typography (Valori Singoli Esatti) `[MVP]`

- **Font stack:** `Roboto, 'Segoe UI', system-ui, sans-serif` (osservato in FreeTube `App.css`).
- **Allineamento numerico:** `font-variant-numeric: tabular-nums` su durate, orari partite, punteggi, contatori spettatori e offset WatchParty.

| Ruolo | Dimensione | Peso | Line Height | Note |
| :--- | :--- | :--- | :--- | :--- |
| Titolo pagina (`h1`) | `20px` | `600` | `1.25` | Letter-spacing `-0.01em` |
| Titolo sezione (`h2`) | `16px` | `600` | `1.3` | Intestazioni blocchi e pannelli |
| Titolo card | `14px` | `500` | `1.3` | Max 2 righe con ellissi (`-webkit-line-clamp: 2`) |
| Testo UI / corpo | `14px` | `400` | `1.45` | Descrizioni, pulsanti, campi input |
| Voce sidebar espansa | `15px` | `400` | `1.2` | Allineata a sinistra (`margin-inline-start: 12px`) |
| Voce sidebar compatta | `11px` | `400` | `1.2` | Centrata sotto l'icona |
| Metadati card / stato | `12px` | `400` | `1.35` | Colore `--tertiary-text-color` |
| Badge / tag / durata | `11px` | `500` | `1.2` | `tabular-nums` per durate e punteggi |

---

## 4. Layout & Geometry (Valori Singoli Esatti)

### 4.1 Shell Persistente `[MVP]`
- **TopBar (`height: 60px`, sticky `top: 0`, `z-index: 4`):**
  - Sfondo `--card-bg-color`, ombra `0 2px 1px 0 var(--primary-shadow-color)`.
  - Griglia desktop (`>= 961px`): `1fr 440px 1fr`.
  - **Sinistra:** Pulsante hamburger circolare (`40px × 40px`, `border-radius: 50%`), frecce Indietro/Avanti (`36px × 36px`), icona `logo.png` (`24px × 24px`) + etichetta sezione attiva (`14px`, peso `600`).
  - **Centro:** Barra di ricerca contestuale (`width: 440px`, `height: 38px`, `border-radius: 6px`, sfondo `--search-bar-color`, bordo `1px solid var(--border-subtle-color)`, focus `1px solid var(--accent-fg)`).
  - **Destra:** Pill stato WatchParty (`height: 32px`, `border-radius: 6px`), icona Bookmark con badge numerico nuove uscite (`18px`), selettore rapido tema (`Chiaro / Scuro / Nero`).
- **SideNav (sticky `top: 60px`, `height: calc(100vh - 60px)`, `z-index: 3`):**
  - Larghezza espansa: `200px`.
  - Larghezza compatta: `80px`.
  - Transizione: `150ms ease-in-out`.
  - Ombra: `1px -1px 1px -1px var(--primary-shadow-color)`.
  - Voce attiva: sfondo `var(--side-nav-active-color)` + indicatore verticale sinistro `3px` in `var(--accent-fg)`.
  - Divisore interno: `height: 1px`, `width: 90%`, colore `var(--border-subtle-color)`.
  - **Voci fisse `[MVP]`:** `Home`, `YouTube`, `Twitch`, `Sport`, `Anime`, `Film & Serie TV` → divisore → `Bookmark`, `WatchParty`, `Impostazioni`.
  - **Sezione contestuale sotto il divisore `[Fase 2]`:** iscrizioni YouTube, streamer Twitch live (`35px × 35px` avatar circolare), categorie Sport rapide, lista "Continua a guardare".
- **Area Contenuti (`routerView`) `[MVP]`:**
  - Margine verticale `18px`, margine orizzontale `16px`.
  - Scrollbar `10px`.
  - Card contenitore `.ft-card`: sfondo `--card-bg-color`, `border-radius: 6px`, padding `12px 16px 16px 16px`, margine `8px`, bordo `1px solid var(--border-subtle-color)`, ombra `0 1px 2px rgb(0 0 0 / 10%)`.

---

## 5. Component Specifications (MVP vs Fase 2)

### 5.1 Startup Loading Screen `[MVP]`
- Sfondo pieno `--bg-color`, centrato verticalmente e orizzontalmente.
- Elementi: `logo.png` (`64px × 64px`), `scritta_SCENA.webp` (`height: 28px`, gap `12px`), barra piatta (`width: 240px`, `height: 3px`, traccia `--card-bg-color`, fill `--accent-fg`), singola riga stato (`12px`, `--tertiary-text-color`).
- Scompare immediatamente al completamento dell'inizializzazione backend.

### 5.2 Selettore Contenuti (Home)
- **Griglia 5 card sorgente `[MVP]`:** 5 card `.ft-card` (`border-radius: 6px`, gap `12px`, bordo idle `1px solid var(--border-subtle-color)`, bordo hover `1px solid var(--accent-fg)`): **YouTube** (`FreeTube`), **Twitch** (`Twixy`), **Sport** (`VAZN`), **Anime** (`AnimeUnion`), **Film & Serie TV** (`StreamingCommunity`).
- **Strisce rapide Home `[Fase 2]`:** "Novità nei Bookmark" e "Continua a guardare" sotto il selettore.

### 5.3 Schede Sorgente & Media Cards
- **Card Video / Live `16:9` (YouTube, Twitch, Sport) `[MVP]`:**
  - Griglia responsive (`minmax(260px, 1fr)`, gap `12px`).
  - Thumbnail `aspect-ratio: 16 / 9`, `border-radius: 4px`, outline hover `2px solid var(--accent-fg)`.
  - Badge durata in basso a destra: `border-radius: 4px`, padding `3px 5px`, `font-size: 11px`, sfondo `--secondary-card-bg-color`, testo `#ffffff`; variante live: sfondo `--live-color`, testo `#ffffff`.
  - Barra progresso guardato sul bordo inferiore thumbnail: `height: 3px`, fill `--accent-fg`.
  - Pulsante Bookmark nella card/dettaglio per salvare nei segnalibri `[MVP]` (overlay hover rapido stile FreeTube in `[Fase 2]`).
- **Card Catalogo `2:3` (Anime, Film & Serie TV) `[MVP]`:**
  - Griglia responsive (`minmax(160px, 1fr)`, gap `12px`).
  - Poster `aspect-ratio: 2 / 3`, `border-radius: 4px`, outline hover `2px solid var(--accent-fg)`.
  - Badge sobrio in alto a destra (`SUB ITA`, `DUB ITA`, `IN USCITA`): `border-radius: 4px`, padding `2px 5px`, `font-size: 11px`.
- **Card Partita Sport (VAZN in stile FreeTube) `[MVP]`:**
  - Card piatta `.ft-card` (`padding: 12px`, `border-radius: 6px`), nomi/loghi squadre, punteggio e minuto in `tabular-nums`, badge `LIVE` (`--live-color`) oppure orario d'inizio, lega/competizione e pulsante **Guarda**.

### 5.4 Player Unificato
- **Player Base `[MVP]`:**
  - Video `16:9` (`background: #000000`) con barra controlli uniforme: Play/Pause, barra di avanzamento (traccia `--border-subtle-color`, fill `--accent-fg`), tempo corrente / totale (`tabular-nums`), volume/mute, selettore qualità, selettore tracce audio/sottotitoli (per Film/Serie/Anime), fullscreen, pulsante **Salva in Bookmark** (`--primary-color` quando attivo), indicatore compatto stato **WatchParty**.
  - Blocco titolo e metadati sotto il player in `.ft-card`; selettore stagione/episodio per Serie TV e Anime `[MVP]`.
- **Funzioni Player Avanzate `[Fase 2]`:**
  - Pannello destro contestuale (`width: 360px`, richiudibile): Chat IRC live Twitch con emote 7TV/BTTV/FFZ, Statistiche/Formazioni/Eventi live Sport, Commenti YouTube, Video correlati/Playlist.
  - Modalità Teatro, Picture-in-Picture, Multi-View 4 canali, SponsorBlock, scorciatoie tastiera personalizzabili.

### 5.5 Sezione Bookmark & Notifiche Uscite `[MVP]`
- Tab filtraggio: `Tutti`, `Nuove uscite`, `Serie TV`, `Film in uscita`, `Anime`, `Salvati`.
- Pulsante **Controlla ora** (`--primary-color`, testo `#ffffff`) + verifica automatica in background ogni 15 minuti.
- Ogni voce in lista (`.ft-card`, `padding: 12px`, gap `12px`): copertina (`48px × 64px` per `2:3`, `88px × 50px` per `16:9`, `border-radius: 4px`), titolo (`14px`), fonte + progresso (`S02 E04` o `00:34:12`), badge verde piatto **`Nuovo episodio`** / **`Disponibile ora`** (`--success-color`, testo `#ffffff`), pulsanti **Guarda** (`--primary-color`) e **Rimuovi** (`--destructive-color`).

### 5.6 WatchParty Globale
- **WatchParty Base `[MVP]`:**
  - Vista dedicata in sidebar (`.ft-card`): **Crea stanza** (genera codice invito `SCN-XXXX-XXXX-XXXX-XXXX.<pubkey>` con copia 1-click), **Entra in stanza** (campo codice + nickname), stato connessione e lista partecipanti.
  - Barra di stato persistente sopra il player (visibile solo a stanza attiva, `height: 36px`, bordo `1px solid var(--accent-fg)`): nome/codice stanza, ruolo (`Leader` / `Partecipante`), stato sync (`In sync` / `Sincronizzazione…`), pulsante **Sincronizza ora** e **Esci**.
  - Sincronizzazione automatica cross-app: cambio sorgente/contenuto, play, pause, seek, drift correction.
- **WatchParty Avanzato `[Fase 2]`:**
  - Chat testuale dedicata nel pannello destro (`width: 360px`), gestione `buffering` coordinato, lista broker custom nelle Impostazioni.

### 5.7 Impostazioni
- **Base `[MVP]`:** Selezione tema (`Scuro / Nero / Chiaro`), dominio StreamingCommunity attivo + pulsante aggiorna da Telegram + override manuale, stato connessione sorgenti (FreeTube / Twixy / VAZN).
- **Avanzate `[Fase 2]`:** Selettore colore accento personalizzato, intervallo controllo Bookmark, broker MQTT custom WatchParty.

---

## 6. Stati di Errore & Vuoti `[MVP]`

Tutti gli stati di errore usano una card centrata `.ft-card` (`max-width: 480px`, `padding: 24px`, `border-radius: 6px`) coerente con i 3 temi (nessun popup modale invasivo bloccante salvo azioni critiche).

| Stato | Dove appare | Colore Bordo / Indicatore | Testo Principale & Dettaglio | Azione Primaria |
| :--- | :--- | :--- | :--- | :--- |
| **Dominio non raggiungibile** | Film & Serie TV / Anime | `1px solid var(--warning-color)` | *"Dominio non raggiungibile"* — mostra l'URL tentato (es. `streamingcommunityz.racing`) e se l'aggiornamento automatico da Telegram è in corso o fallito. | **Aggiorna dominio da Telegram** (`--primary-color`) + link **Imposta dominio manualmente** (`--accent-fg`). |
| **Offline (rete o canale)** | Qualsiasi vista o Player | `1px solid var(--destructive-color)` | *"Connessione assente"* (se manca rete) oppure *"Canale / Evento attualmente offline"* (Twitch/Sport). | **Riprova** (`--primary-color`). Su Twitch offline: pulsante secondario **Apri VOD**. |
| **Nessun risultato** | Ricerca / Cataloghi / Bookmark | `1px solid var(--border-subtle-color)` | *"Nessun risultato per «query»"* nella sorgente selezionata. | **Pulisci ricerca** (`--accent-fg`) + suggerimento rapido per cambiare sorgente. |
| **WatchParty disconnesso** | Barra WatchParty + vista WatchParty | `1px solid var(--warning-color)` (riconnessione) / `var(--destructive-color)` (disconnesso) | Banner inline `height: 36px`: *"WatchParty disconnesso — riconnessione al broker…"* oppure *"Stanza chiusa dal Leader"*. La riproduzione locale continua senza bloccarsi. | **Riconnetti** (`--primary-color`) oppure **Esci dalla stanza**. |

---

## 7. Observed vs. Inferred Notes

- **Osservati direttamente da FreeTube (`D:\Progetti\FreeTube-development`):** palette base `.dark` (`#212121`/`#262626`/`#303030`), `.black` (`#000000`/`#262626`), `.light` (`#f1f1f1`/`#ffffff`), font `Roboto`, altezza TopBar `60px` con griglia `1fr 440px 1fr`, larghezza SideNav `80px` / `200px` (`150ms`), scrollbar `10px`, `.live` `#ff2222`, `--destructive-color` `#f44336`.
- **Adattati per SCENA:** unificazione del token `--side-nav-active-color` su tutti i 3 temi; `--tertiary-text-color: #a3a3a3` nel tema Black; separazione esplicita tra `--primary-color` (`#673ab7`, solo superfici) e `--accent-fg` (`#9575cd` su Dark/Black, `#5e35b1` su Light); stati di errore e scope MVP/Fase 2.
```

## FILE: index.html
```html
<!doctype html>
<html lang="it" class="dark">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <meta
      http-equiv="Content-Security-Policy"
      content="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https: http://127.0.0.1:*; media-src 'self' data: blob: https: http://127.0.0.1:*; frame-src 'self' http://127.0.0.1:* https://www.youtube-nocookie.com https://www.youtube.com; connect-src 'self' http://127.0.0.1:* https://*.googlevideo.com; worker-src 'self' blob:;"
    />
    <title>SCENA</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
```

## FILE: package.json
```json
{
  "name": "scena",
  "productName": "SCENA",
  "version": "0.1.4",
  "private": true,
  "description": "Minimal desktop media viewer with FreeTube-inspired UI",
  "main": "electron/main.js",
  "engines": {
    "node": ">=20.0.0"
  },
  "scena": {
    "pythonVersion": "3.12"
  },
  "scripts": {
    "dev:renderer": "vite",
    "build": "vite build",
    "typecheck": "tsc --noEmit",
    "start": "electron .",
    "dist:win": "electron-builder --win",
    "dist:exe": "python build_exe.py",
    "dist:portable": "python build_exe.py --portable",
    "test:spike": "electron electron/spike_test.js",
    "test:backend": "python tests/test_backend_phase1.py",
    "test:e2e": "electron tests/test_electron_phase1.js"
  },
  "dependencies": {
    "@tanstack/react-query": "^5.108.4",
    "electron-updater": "^6.8.11",
    "hls.js": "^1.5.20",
    "lucide-react": "^1.85.0",
    "react": "^19.3.1",
    "react-dom": "^19.3.1",
    "react-router-dom": "^7.18.7",
    "youtubei.js": "^13.0.0",
    "zustand": "^5.1.0"
  },
  "devDependencies": {
    "@types/node": "^26.6.11",
    "@types/react": "^19.3.3",
    "@types/react-dom": "^19.3.0",
    "@vitejs/plugin-react": "^6.3.0",
    "electron": "^35.0.0",
    "electron-builder": "^26.0.12",
    "typescript": "^7.0.2",
    "vite": "^8.4.0"
  },
  "build": {
    "appId": "app.scena.desktop",
    "productName": "SCENA",
    "copyright": "SCENA",
    "compression": "normal",
    "electronLanguages": [
      "it",
      "en-US"
    ],
    "asar": true,
    "asarUnpack": [
      "**/*.node"
    ],
    "protocols": [
      {
        "name": "SCENA WatchParty",
        "schemes": [
          "scena"
        ]
      }
    ],
    "publish": [
      {
        "provider": "github",
        "owner": "gblandino04-code",
        "repo": "SCENA"
      }
    ],
    "directories": {
      "output": "release"
    },
    "files": [
      "dist/**/*",
      "electron/**/*",
      "!electron/youtube_service.js",
      "!electron/spike_test.js",
      "package.json",
      "!node_modules/.cache/**/*"
    ],
    "extraResources": [
      {
        "from": "build_assets/backend/scena_backend",
        "to": "backend/scena_backend",
        "filter": [
          "**/*"
        ]
      },
      {
        "from": "build_assets/logo.ico",
        "to": "logo.ico"
      },
      {
        "from": "logo.png",
        "to": "logo.png"
      }
    ],
    "win": {
      "icon": "build_assets/logo.ico",
      "target": [
        {
          "target": "nsis",
          "arch": [
            "x64"
          ]
        },
        {
          "target": "dir",
          "arch": [
            "x64"
          ]
        }
      ]
    },
    "nsis": {
      "oneClick": false,
      "allowToChangeInstallationDirectory": true,
      "createDesktopShortcut": true,
      "createStartMenuShortcut": true,
      "shortcutName": "SCENA"
    },
    "portable": {
      "artifactName": "SCENA Portable ${version}.exe"
    }
  },
  "allowScripts": {
    "electron@35.7.5": true
  }
}
```

## FILE: tsconfig.json
```json
{
  "compilerOptions": {
    "target": "ES2022",
    "useDefineForClassFields": true,
    "lib": ["ES2022", "DOM", "DOM.Iterable"],
    "module": "ESNext",
    "skipLibCheck": true,
    "moduleResolution": "bundler",
    "allowImportingTsExtensions": true,
    "isolatedModules": true,
    "moduleDetection": "force",
    "noEmit": true,
    "jsx": "react-jsx",
    "strict": true,
    "noUnusedLocals": true,
    "noUnusedParameters": true,
    "noFallthroughCasesInSwitch": true,
    "paths": {
      "@/*": ["./src/*"]
    }
  },
  "include": ["src"]
}
```

## FILE: vite.config.ts
```typescript
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';

export default defineConfig({
  plugins: [react()],
  base: './',
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
  },
});
```

