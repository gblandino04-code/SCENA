# SCENA Mobile & Cross-Platform (Android, macOS, iOS)

## Architettura condivisa (1 sola codebase per tutte le piattaforme)
- **Frontend UI (100% condiviso):** `src/` (React + TypeScript + Vite) gira su Windows, macOS, Android e iOS.
- **Motore Streaming + Cast globale (`backend/`):**
  - Su **Windows / macOS**: gira via Electron + PyInstaller (`build_exe.py`).
  - Su **Android**: gira **in locale senza PC acceso** tramite **Chaquopy** dentro `ScenaBackendService.kt` (Foreground Service con `WifiManager.MulticastLock` per scoperta TV mDNS/SSDP).
  - Include già tutti i protocolli di `backend/cast_manager.py`: Chromecast/Google TV, Smart TV DLNA/UPnP (Samsung, LG, Sony, Philips, Hisense), Fire TV Stick (ADB Wi-Fi), Kodi JSON-RPC e URL LAN diretto.
- **YouTube su Mobile:** usa `youtubei.js` con `CapacitorHttp` abilitato in `capacitor.config.ts` (niente Electron/Node.js richiesto).
- **Player Video su Android:** usa `hls.js` / `<video>` HTML5 nativo (al posto di `mpv.exe` Win32).

## Prossimi passi per piattaforma
1. **Android (subito):**
   - `npm install @capacitor/core @capacitor/cli @capacitor/android`
   - `npx cap add android`
   - Aggiungi il plugin Chaquopy (`id("com.chaquo.python") version "16.0.0"`) in `android/app/build.gradle` con dipendenze pip (`requests`, `urllib3`, `certifi`, `pycryptodomex`, `cryptography`, `tzdata`).
   - Copia `ScenaBackendService.kt` e `ScenaBridgePlugin.kt` in `android/app/src/main/java/com/scena/app/`.
   - Lancia il workflow GitHub Actions **Build SCENA Android APK** per ottenere l'APK pronto da installare.
2. **macOS (futuro):**
   - Electron è già multipiattaforma: basta aggiungere un job `macos-latest` in GitHub Actions con `pyinstaller` + `npx electron-builder --mac --universal`.
3. **iOS (futuro):**
   - `npm install @capacitor/ios && npx cap add ios` usando la stessa UI React + `CapacitorHttp` per le API e AirPlay/Chromecast nativo.
