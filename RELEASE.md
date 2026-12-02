# SCENA — Guida Rilascio (Core, Store & Moduli)

## 1. Chiavi Ed25519 (una sola volta — fuori dal repo!)
```powershell
py -3.12 scripts/release_tools.py keygen --write-pubkey
```
Salva un backup offline di `%USERPROFILE%\.scena-keys\scena_catalog_private.key` (mai su Git!).

## 2. GitHub Pages per i link Watch Party (`docs/join.html`)
Su GitHub → **Settings → Pages → Build and deployment → Deploy from a branch** → branch `main`, cartella `/docs`.
URL attivo: `https://gblandino04-code.github.io/SCENA/join.html`

## 3. Prima release completa (Core + 5 moduli + catalogo firmato)
```powershell
py -3.12 build_exe.py
py -3.12 scripts/release_tools.py pack-all --key "$env:USERPROFILE\.scena-keys\scena_catalog_private.key"
```
Crea una GitHub Release (es. `v0.1.0`) e carica: `release\SCENA Setup 0.1.0.exe`, `release\latest.yml`, `dist_modules\*.zip`, `dist_modules\index.json` e `dist_modules\index.json.sig`.

## 4. Aggiornare una singola app (es. `twitch` → `1.0.1`)
Aggiorna `"version"` e `"changelog"` in `modules_src/twitch/manifest.json`, poi:
```powershell
py -3.12 scripts/release_tools.py pack-module modules_src/twitch --key "$env:USERPROFILE\.scena-keys\scena_catalog_private.key"
py -3.12 scripts/release_tools.py add-module dist_modules/twitch-1.0.1.zip --url "https://github.com/gblandino04-code/SCENA/releases/latest/download/twitch-1.0.1.zip" --key "$env:USERPROFILE\.scena-keys\scena_catalog_private.key"
```
Carica sulla release `latest` il nuovo `.zip`, `index.json` e `index.json.sig`.

## 5. Aggiungere una nuova app allo Store
Copia `docs/MODULE_TEMPLATE` in `modules_src/<nuovo_id>`, compila `manifest.json` e `adapter.py`, poi esegui gli stessi due comandi del punto 4 (`pack-module` + `add-module`) e carica `.zip`, `index.json` e `index.json.sig` sulla release `latest`.
