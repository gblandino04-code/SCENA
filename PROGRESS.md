# SCENA — Store & Moduli — PROGRESS

- **Branch:** `store-modules` (tag baseline: `pre-store`)
- **Fase corrente:** Fase 10 — Build installer Core leggero, smoke test frozen e audit di sicurezza (COMPLETATE TUTTE LE FASI 0–10)

## Inventario del codice per sorgente (Fase 0)

| Sorgente | File backend / main | File frontend (core UI) | Dipendenze Python / npm | Risorse pesanti | Note / Parti condivise |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Core** | `backend/server.py`, `backend/config.py`, `backend/bookmarks.py`, `backend/cast_manager.py`, `backend/watch_party.py`, `electron/main.js`, `electron/preload.js` | `src/App.tsx`, `src/routes/`, `src/shared/`, `src/modules/home`, `src/modules/bookmarks`, `src/modules/watch-party`, `src/modules/settings`, `src/modules/player` | Python: `requests`, `urllib3`, `certifi`, `tzdata`, `cryptography`, `pycryptodomex`, `pillow` · npm: `react`, `react-router-dom`, `hls.js`, `zustand`, `@tanstack/react-query`, `lucide-react`, `electron` | Electron runtime (~192 MB) | `watch_party.py` importava `vendor/twixy/twixy_ui/watch_party.py` (trascina `tkinter`/`customtkinter`) — da staccare in Fase 1 |
| **YouTube** (`youtube`) | `electron/youtube_service.js` | `src/modules/youtube/` | npm: `youtubei.js` (usato dal main Electron) | Nessuna (~2 MB JS) | Proxy media locale in `backend/server.py` (`/api/v1/proxy/media`, `/api/v1/proxy/hls`); fallback iframe non sincronizzato nel Watch Party (fix Fase 3) |
| **Twitch** (`twitch`) | `backend/twitch_adapter.py`, `backend/twitch_chat.py`, `vendor/twixy/xtra_gui_core.pyc`, `vendor/twixy/emote_engine.py`, `vendor/twixy/twixy_ui/irc_chat.py` | `src/modules/twitch/` | Python: `requests`, `pycryptodomex`, `vlc` (solo import legacy in `xtra_gui_core.pyc`, NON usato da SCENA) | `ffmpeg.exe` (217 MB full → solo per Clip Studio remux; essentials ~80 MB) | Bug noto: `libvlc.dll` mancante su PC senza VLC (fix Fase 5) |
| **Sport** (`sport`) | `backend/sport_adapter.py`, `vendor/vazn/vazn_gui.py`, `vendor/vazn/match_ranking.py`, `vendor/vazn/sports_data/` | `src/modules/sport/` | Python: `requests`, `difflib`, `tzdata`, `zoneinfo` | `logos_clean` (12.599 PNG, 72,85 MB → da impacchettare in `logos_clean.zip` `ZIP_STORED` dentro il modulo sport) | `vazn_gui.py` ha import top-level `vlc`/`tkinter`/`customtkinter` da isolare/stubbare |
| **Anime** (`anime`) | `backend/anime_union.py` | `src/modules/anime/` | Python: `requests`, `zoneinfo`, `tzdata` | Nessuna | Solo HTTP/API + proxy HLS del core |
| **Film & Serie TV** (`movies_tv`) | `backend/streaming_community.py` | `src/modules/movies-tv/` | Python: `requests` | Nessuna | `rewrite_m3u8_for_proxy` è condivisa col proxy HLS del core; schermo nero su 2° PC da diagnosticare (Fase 5) |

## Stato fasi
- [x] **Fase 0** — Tag `pre-store`, branch `store-modules`, inventario, 5 icone app in `public/app-icons/`, `PROGRESS.md`
- [x] **Fase 1** — Staccare Watch Party dal vendor (`backend/wp_proto.py`), rimuovere `tkinter`/`customtkinter`/`vlc`/`Cryptodome.SelfTest` da `scena_backend.spec`
- [x] **Fase 2** — Contratto moduli (`manifest.json`), loader backend (`backend/module_manager.py`), `docs/MODULE_TEMPLATE`
- [x] **Fase 3** — Modulo pilota YouTube + sync iframe `enablejsapi=1` + pannello diagnostico player
- [x] **Fase 4** — Store, catalogo remoto firmato Ed25519, Home vuota launcher, restyling viola 3 temi + 5 card icone
- [x] **Fase 5** — Migrazione moduli Twitch (`libvlc` fix + FFmpeg check), Anime, Film/Serie TV (diagnostica), Sport (`logos_clean.zip` + sync `selectedSportStreamIndex`)
- [x] **Fase 6** — Watch Party integrato con versioni moduli (`Installa il modulo X` / `Aggiorna SCENA`)
- [x] **Fase 7** — Link HTTPS cliccabile (`docs/join.html` GitHub Pages) + protocollo NSIS + validazione whitelist & cambio stanza
- [x] **Fase 8** — Auto-updater del Core (`electron-updater` + GitHub Releases, mai durante Watch Party attivo)
- [x] **Fase 9** — Strumenti di rilascio (`scripts/release_tools.py`) + `RELEASE.md`
- [x] **Fase 10** — Build installer Core leggero (<150 MB, <2000 file), audit sicurezza (`npm audit`, `pip-audit`, no segreti), verifica finale

## Test eseguiti
- Fase 0: `npm run typecheck` (PASS), `py -3.12 tests/test_watchparty_security.py` (`ALL_SECURITY_TESTS_PASSED`)
- Fase 1: `NO_VENDOR_UI_IMPORTS_OK` (verificato che `backend.watch_party` non importa `tkinter`/`customtkinter`/`twixy_ui`), `py -3.12 tests/test_watchparty_security.py` (`ALL_SECURITY_TESTS_PASSED`), `npm run typecheck` (PASS)
- Fase 2: `py -3.12 tests/test_module_manager.py` (`ALL_MODULE_MANAGER_TESTS_PASSED`), `py -3.12 tests/test_watchparty_security.py` (`ALL_SECURITY_TESTS_PASSED`), `npm run typecheck` (PASS)
- Fase 3: `node -c electron/main.js`, `node -c electron/preload.js`, `node -c modules_src/youtube/youtube_service.js`, `npm run typecheck` (PASS), `test_watchparty_security.py` (PASS), `test_module_manager.py` (PASS)
- Fase 4: `npm run typecheck` (PASS), `test_module_manager.py` (`ALL_MODULE_MANAGER_TESTS_PASSED`), `test_watchparty_security.py` (`ALL_SECURITY_TESTS_PASSED`)
- Fase 5: `py -3.12 tests/test_modules_phase5.py` (`ALL_PHASE5_MODULE_TESTS_PASSED` — verificato Twitch & Sport senza `libvlc.dll`/`tkinter`/`customtkinter`, Core vuoto con 0 moduli, lettura `logos_clean.zip` `ZIP_STORED`), `test_module_manager.py` (PASS), `test_watchparty_security.py` (PASS), `npm run typecheck` (PASS)
- Fase 6: `py -3.12 tests/test_watchparty_security.py` (`ALL_SECURITY_TESTS_PASSED` incluso `module_version`/`watchparty_protocol` e sorgenti dinamiche validate), `test_module_manager.py` (PASS), `test_modules_phase5.py` (PASS), `npm run typecheck` (PASS)
- Fase 7: `node -c electron/main.js`, `py -3.12 tests/test_watchparty_security.py` (`ALL_SECURITY_TESTS_PASSED` inclusi deep-link whitelist, frammento HTTPS `#`, `Marco & Co.`, verifica `docs/join.html` `no-referrer`/`noindex`/no `innerHTML`), `test_module_manager.py` (PASS), `test_modules_phase5.py` (PASS), `npm run typecheck` (PASS)
- Fase 8: `node -c electron/main.js`, `node -c electron/preload.js`, `npm run typecheck` (PASS), `test_watchparty_security.py` (PASS), `test_module_manager.py` (PASS), `test_modules_phase5.py` (PASS)
- Fase 9: `py -3.12 tests/test_release_tools.py` (`ALL_RELEASE_TOOLS_TESTS_PASSED` — keygen fuori repo, pack-module SHA256 + `.sig`, add-module + firma `index.json.sig`, verifica e installazione con `ModuleManager`, `RELEASE.md` <= 30 righe), `test_watchparty_security.py` (PASS), `test_module_manager.py` (PASS), `test_modules_phase5.py` (PASS), `npm run typecheck` (PASS)
- Fase 10: `py -3.12 build_exe.py --skip-pip` (`SCENA Setup 0.1.0.exe` = **113,0 MB**, `win-unpacked` = **385,6 MB / 726 file**, `latest.yml` generato), `py -3.12 tests/test_frozen_core_smoke.py` (`FROZEN_CORE_SMOKE_PASSED`, 0 file sensibili su 315 file Git e in `win-unpacked`, avvio Core con 0 moduli + installazione/caricamento dinamico di tutti e 5 i moduli firmati + lettura `logos_clean.zip` + disinstallazione), `node -c` su JS, `npm run typecheck` (PASS), tutta la suite Python (PASS), `npm audit` eseguito (`pip-audit` non installato nell'ambiente Python 3.12)

## Problemi aperti / Verifiche manuali residue
- **Twitch `libvlc.dll` su PC senza VLC:** risolto con `backend/headless_stubs.py` e verificato offline nel binario frozen; resta verifica manuale su un 2° PC Windows senza VLC installato.
- **Film & Serie TV schermo nero su 2° PC:** aggiunto pannello diagnostico (`Ctrl+Shift+D`) con dominio risolto, URL senza token, codici HTTP e errori `hls.js`; logica di risoluzione non alterata in attesa di diagnosi sul 2° PC.
- **YouTube leader sync in modalità iframe:** implementata sincronizzazione IFrame Player API (`enablejsapi=1` + `postMessage` + diagnostica modalità/fallback); resta verifica manuale su 2 PC reali.
- **Chiave pubblica catalogo placeholder:** prima della prima release ufficiale eseguire `py -3.12 scripts/release_tools.py keygen --write-pubkey` e rigenerare il Core installer con la chiave reale.
- **Audit dipendenze:** `npm audit` segnala `electron@35.7.5` (versione obsoleta rispetto a Electron 42+/43+) e `youtubei.js@13.0.0 -> undici/@fastify/busboy` (richiede major bump con breaking changes); `pip-audit` non installato.
