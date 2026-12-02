# Creare una nuova app (modulo) per SCENA

1. Copia questa cartella `docs/MODULE_TEMPLATE` in `modules_src/<id_modulo>/` (`id`: minuscolo `a-z0-9_`).
2. Aggiorna `manifest.json` (`id`, `name`, `description`, `category`, `version`, `min_core`, `permissions`, `dependencies`).
3. Inserisci un'icona `icon.png` (256x256 PNG) e referenziala in `"icon": "icon.png"`.
4. Implementa in `adapter.py` la funzione `create_adapter(ctx)` che ritorna un oggetto con `health()`, `home()`, `search(query)`, `details(media_id)` e `resolve(media_id, extra)`.
5. Usa `ui_page: "generic"` per sfruttare automaticamente le schermate elenco/ricerca/dettaglio/player del Core senza toccare il Core.
6. Dichiara in `dependencies` solo librerie già nel Core (`requests`, `urllib3`, `pillow`, `cryptography`, `pycryptodomex`, stdlib Python 3.12).
7. Impacchetta e calcola automaticamente gli SHA256 dei file con:
   `py -3.12 scripts/release_tools.py pack-module modules_src/<id_modulo>`
8. Aggiungi o aggiorna la voce nell'indice firmato con:
   `py -3.12 scripts/release_tools.py add-module dist_modules/<id>-<ver>.zip --url https://github.com/gblandino04-code/SCENA/releases/latest/download/<id>-<ver>.zip`
9. Carica lo `.zip`, `index.json` e `index.json.sig` nella GitHub Release `latest`.
10. Tutti gli utenti SCENA vedranno automaticamente la nuova app nello Store con badge **Nuovo** al controllo successivo.
