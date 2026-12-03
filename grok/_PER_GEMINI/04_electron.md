# 04_electron.md

## FILE: electron/main.js
```javascript
/**
 * SCENA Electron Main Process
 * - Avvia il backend Python 3.12 su 127.0.0.1:0 con token segreto 256-bit
 * - Sblocca autoplay audio Chromium per stream Twitch/HLS
 * - Instrada i flussi YouTube (HLS, MP4 e split adaptive) tramite proxy locale con supporto Range
 */

const { app, BrowserWindow, clipboard, dialog, ipcMain, nativeTheme, Notification, screen, session, shell } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const path = require('path');

let autoUpdater = null;
try {
  ({ autoUpdater } = require('electron-updater'));
} catch (_) {
  autoUpdater = null;
}

const PROJECT_ROOT = path.resolve(__dirname, '..');
const BACKEND_TOKEN = crypto.randomBytes(32).toString('hex');
const CONTROL_TOKEN = crypto.randomBytes(24).toString('hex');
const STARTED_IN_BACKGROUND = process.argv.includes('--background');
let controlServer = null;
let controlPort = 0;
let rendererReady = false;
let ytPipWindow = null;
let backgroundExitTimer = null;
let releaseNotifyTimer = null;
const notifiedReleaseKeys = new Set();

if (process.platform === 'win32') {
  try {
    app.setAppUserModelId('app.scena.desktop');
  } catch (_) {}
}

let cachedYouTubeService = null;
let cachedYouTubePath = '';

function resolvePortableBaseDir() {
  if (process.env.PORTABLE_EXECUTABLE_DIR && String(process.env.PORTABLE_EXECUTABLE_DIR).trim()) {
    return path.join(String(process.env.PORTABLE_EXECUTABLE_DIR).trim(), 'SCENA_Data');
  }
  if (process.env.SCENA_PORTABLE === '1') {
    const base = app.isPackaged ? path.dirname(process.execPath) : PROJECT_ROOT;
    return path.join(base, 'SCENA_Data');
  }
  if (app.isPackaged) {
    const exeDir = path.dirname(process.execPath);
    if (fs.existsSync(path.join(exeDir, 'portable.flag')) || fs.existsSync(path.join(exeDir, 'SCENA_Data'))) {
      return path.join(exeDir, 'SCENA_Data');
    }
  }
  return '';
}

const PORTABLE_BASE_DIR = resolvePortableBaseDir();
const IS_PORTABLE_MODE = Boolean(PORTABLE_BASE_DIR);

if (IS_PORTABLE_MODE) {
  try {
    const profileDir = path.join(PORTABLE_BASE_DIR, 'electron_profile');
    fs.mkdirSync(profileDir, { recursive: true });
    app.setPath('userData', profileDir);
  } catch (_) {}
}

function getRuntimePaths() {
  const isPackaged = Boolean(app.isPackaged);
  const resourcesDir = isPackaged ? process.resourcesPath : PROJECT_ROOT;
  const userBase = IS_PORTABLE_MODE ? PORTABLE_BASE_DIR : isPackaged ? app.getPath('userData') : PROJECT_ROOT;
  const dataDir = path.join(userBase, 'data');
  const modulesDir = process.env.SCENA_MODULES_DIR
    ? path.resolve(process.env.SCENA_MODULES_DIR)
    : isPackaged || IS_PORTABLE_MODE
      ? path.join(userBase, 'modules')
      : path.join(dataDir, 'modules');
  const configPath = path.join(userBase, 'config.local.json');
  const bundledExeCandidates = [
    path.join(resourcesDir, 'backend', 'scena_backend', 'scena_backend.exe'),
    path.join(resourcesDir, 'backend', 'scena_backend.exe'),
  ];
  const backendExe = bundledExeCandidates.find((p) => fs.existsSync(p)) || '';
  const binDir = path.join(resourcesDir, 'bin');
  return { isPackaged, isPortable: IS_PORTABLE_MODE, resourcesDir, dataDir, modulesDir, configPath, backendExe, binDir };
}

function loadYouTubeModule(forceReload = false) {
  const rp = getRuntimePaths();
  const activeFile = path.join(rp.modulesDir, 'youtube', 'active.json');
  if (!fs.existsSync(activeFile)) {
    cachedYouTubeService = null;
    cachedYouTubePath = '';
    return null;
  }
  try {
    const activeMeta = JSON.parse(fs.readFileSync(activeFile, 'utf-8'));
    const ver = String(activeMeta?.active || '').trim();
    if (!ver) return null;
    const modDir = path.join(rp.modulesDir, 'youtube', ver);
    const mfPath = path.join(modDir, 'manifest.json');
    if (!fs.existsSync(mfPath)) return null;
    const mf = JSON.parse(fs.readFileSync(mfPath, 'utf-8'));
    const entryRel = String(mf?.entry?.electron || 'youtube_service.js').trim();
    const resolvedEntry = path.resolve(modDir, entryRel);
    if (!resolvedEntry.startsWith(path.resolve(modDir) + path.sep) || !fs.existsSync(resolvedEntry)) {
      return null;
    }
    if (!forceReload && cachedYouTubeService && cachedYouTubePath === resolvedEntry) {
      return cachedYouTubeService;
    }
    try {
      delete require.cache[require.resolve(resolvedEntry)];
    } catch (_) {}
    const svc = require(resolvedEntry);
    if (svc && typeof svc.setYoutubeiLoader === 'function') {
      svc.setYoutubeiLoader(() => import('youtubei.js'));
    }
    cachedYouTubeService = svc;
    cachedYouTubePath = resolvedEntry;
    return svc;
  } catch (_) {
    cachedYouTubeService = null;
    cachedYouTubePath = '';
    return null;
  }
}

function callYouTubeModule(method, ...args) {
  const svc = loadYouTubeModule();
  if (!svc || typeof svc[method] !== 'function') {
    return {
      ok: false,
      error_code: 'MODULE_NOT_INSTALLED',
      message: 'Installa il modulo YouTube dallo Store per guardare contenuti YouTube.',
      retryable: false,
    };
  }
  return svc[method](...args);
}

app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');

let mainWindow = null;
let pyProc = null;
let backendReadyPromise = null;
let backendInfo = null;
let pendingDeepLinkUrl = null;
let watchPartyActive = false;
let coreUpdateTimer = null;
let coreUpdateState = {
  status: 'idle',
  currentVersion: app.getVersion() || '0.1.0',
  availableVersion: '',
  progress: 0,
  message: '',
  releaseNotes: '',
  releaseName: '',
  releaseDate: '',
};

function formatReleaseNotes(raw) {
  if (!raw) return '';
  let text = '';
  if (typeof raw === 'string') {
    text = raw;
  } else if (Array.isArray(raw)) {
    text = raw
      .map((entry) => {
        if (!entry) return '';
        if (typeof entry === 'string') return entry;
        const ver = entry.version ? `v${entry.version}\n` : '';
        return `${ver}${String(entry.note || '')}`;
      })
      .filter(Boolean)
      .join('\n\n');
  }
  return text
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|li|h[1-6])>/gi, '\n')
    .replace(/<li[^>]*>/gi, '• ')
    .replace(/<[^>]+>/g, '')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function broadcastCoreUpdateState(patch) {
  coreUpdateState = {
    ...coreUpdateState,
    currentVersion: app.getVersion() || '0.1.0',
    ...patch,
  };
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('scena:core-update-status', coreUpdateState);
  }
}

function isWatchPartyActiveAsync() {
  if (watchPartyActive) return Promise.resolve(true);
  if (!backendInfo || !backendInfo.port || !backendInfo.token) {
    return Promise.resolve(false);
  }
  return new Promise((resolve) => {
    const req = http.get(
      {
        hostname: '127.0.0.1',
        port: backendInfo.port,
        path: '/api/v1/watchparty/state',
        headers: { 'X-Scena-Token': backendInfo.token },
        timeout: 1500,
      },
      (res) => {
        let body = '';
        res.on('data', (chunk) => {
          body += chunk.toString('utf-8');
        });
        res.on('end', () => {
          try {
            const parsed = JSON.parse(body);
            resolve(Boolean(parsed && parsed.room_code && parsed.status && parsed.status !== 'disconnected'));
          } catch (_) {
            resolve(false);
          }
        });
      }
    );
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
  });
}

function setupCoreAutoUpdater() {
  if (IS_PORTABLE_MODE) {
    broadcastCoreUpdateState({
      status: 'dev',
      message: `Modalità Portable attiva (dati salvati in ${PORTABLE_BASE_DIR}).`,
    });
    return;
  }
  if (!app.isPackaged || !autoUpdater) {
    broadcastCoreUpdateState({
      status: 'dev',
      message: 'Auto-updater attivo solo nella build installata (.exe).',
    });
    return;
  }
  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.allowPrerelease = false;

  autoUpdater.on('checking-for-update', () => {
    broadcastCoreUpdateState({ status: 'checking', message: 'Controllo aggiornamenti SCENA…' });
  });
  autoUpdater.on('update-available', (info) => {
    const ver = String(info?.version || '');
    const notes = formatReleaseNotes(info?.releaseNotes);
    broadcastCoreUpdateState({
      status: 'available',
      availableVersion: ver,
      progress: 0,
      releaseNotes: notes || coreUpdateState.releaseNotes,
      releaseName: String(info?.releaseName || (ver ? `SCENA v${ver}` : '')),
      releaseDate: String(info?.releaseDate || ''),
      message: ver ? `Nuova versione SCENA ${ver} trovata. Download in corso…` : 'Aggiornamento trovato…',
    });
  });
  autoUpdater.on('download-progress', (prog) => {
    const pct = Math.max(0, Math.min(100, Math.round(Number(prog?.percent || 0))));
    broadcastCoreUpdateState({
      status: 'downloading',
      progress: pct,
      message: `Download aggiornamento SCENA (${pct}%)…`,
    });
  });
  autoUpdater.on('update-downloaded', (info) => {
    const ver = String(info?.version || coreUpdateState.availableVersion || '');
    const notes = formatReleaseNotes(info?.releaseNotes);
    broadcastCoreUpdateState({
      status: 'downloaded',
      availableVersion: ver,
      progress: 100,
      releaseNotes: notes || coreUpdateState.releaseNotes,
      releaseName: String(info?.releaseName || coreUpdateState.releaseName || (ver ? `SCENA v${ver}` : '')),
      releaseDate: String(info?.releaseDate || coreUpdateState.releaseDate || ''),
      message: ver
        ? `SCENA ${ver} scaricato. Riavvia quando vuoi (mai forzato durante un Watch Party).`
        : 'Aggiornamento scaricato. Pronto al riavvio.',
    });
  });
  autoUpdater.on('update-not-available', () => {
    broadcastCoreUpdateState({
      status: 'not-available',
      availableVersion: '',
      progress: 0,
      releaseNotes: '',
      releaseName: '',
      releaseDate: '',
      message: 'SCENA è già aggiornato all’ultima versione.',
    });
  });
  autoUpdater.on('error', (err) => {
    broadcastCoreUpdateState({
      status: 'error',
      message: err?.message ? `Controllo aggiornamenti non riuscito: ${err.message}` : 'Errore controllo aggiornamenti.',
    });
  });

  setTimeout(() => {
    autoUpdater.checkForUpdates().catch(() => {});
  }, 3_500);
  coreUpdateTimer = setInterval(() => {
    autoUpdater.checkForUpdates().catch(() => {});
  }, 6 * 60 * 60 * 1000);
}

function extractWatchPartyDeepLink(argv) {
  if (!Array.isArray(argv)) return null;
  const hit = argv.find(
    (arg) => typeof arg === 'string' && arg.length <= 420 && arg.trim().toLowerCase().startsWith('scena://wp/')
  );
  return hit ? hit.trim() : null;
}

function registerDeepLinkProtocol() {
  if (process.defaultApp && process.argv.length >= 2) {
    app.setAsDefaultProtocolClient('scena', process.execPath, [path.resolve(process.argv[1])]);
  } else {
    app.setAsDefaultProtocolClient('scena');
  }
}

function dispatchDeepLink(rawUrl) {
  if (!rawUrl || typeof rawUrl !== 'string' || rawUrl.length > 420) return;
  if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.webContents.isLoading()) {
    // Svuota subito la coda pendente per evitare doppia modale se il renderer chiama consumeDeepLink()
    pendingDeepLinkUrl = null;
    mainWindow.webContents.send('scena:deep-link', rawUrl);
  } else {
    pendingDeepLinkUrl = rawUrl;
  }
}

const gotTheLock = app.requestSingleInstanceLock();
if (!gotTheLock) {
  app.quit();
} else {
  pendingDeepLinkUrl = extractWatchPartyDeepLink(process.argv);
  app.on('second-instance', (_event, commandLine) => {
    const url = extractWatchPartyDeepLink(commandLine);
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
    if (url) dispatchDeepLink(url);
  });
}

function emitStartupStatus(message, progress) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('scena:startup-status', { message, progress });
  }
}

function wrapBackendMediaProxy(rawUrl, kind = 'media') {
  if (!rawUrl || !backendInfo || typeof rawUrl !== 'string') return rawUrl;
  const mediaBase = backendInfo.mediaBaseUrl || backendInfo.baseUrl;
  if (rawUrl.startsWith(backendInfo.baseUrl) || rawUrl.startsWith(mediaBase)) return rawUrl;
  if (!rawUrl.startsWith('http://') && !rawUrl.startsWith('https://')) return rawUrl;

  const endpoint = kind === 'hls' ? '/api/v1/proxy/hls' : '/api/v1/proxy/media';
  const params = new URLSearchParams({
    url: rawUrl,
    referer: 'https://www.youtube.com/',
    origin: 'https://www.youtube.com',
    token: backendInfo.token,
  });
  return `${mediaBase}${endpoint}?${params.toString()}`;
}

function startBackend() {
  if (backendReadyPromise) return backendReadyPromise;

  backendReadyPromise = new Promise((resolve, reject) => {
    const rp = getRuntimePaths();
    process.env.SCENA_DATA_DIR = rp.dataDir;
    emitStartupStatus('Avvio backend SCENA locale…', 25);

    const pathSep = process.platform === 'win32' ? ';' : ':';
    const nextPath = fs.existsSync(rp.binDir)
      ? `${rp.binDir}${pathSep}${process.env.PATH || ''}`
      : process.env.PATH || '';

    const env = {
      ...process.env,
      PATH: nextPath,
      SCENA_BACKEND_TOKEN: BACKEND_TOKEN,
      SCENA_DATA_DIR: rp.dataDir,
      SCENA_MODULES_DIR: rp.modulesDir,
      SCENA_CONFIG_PATH: rp.configPath,
      SCENA_RESOURCES_DIR: rp.resourcesDir,
      SCENA_CORE_VERSION: app.getVersion() || '0.1.0',
      PYTHONUNBUFFERED: '1',
    };

    const useBundledExe = Boolean(rp.backendExe && (rp.isPackaged || process.env.SCENA_USE_BUNDLED_BACKEND === '1'));
    const spawnCmd = useBundledExe ? rp.backendExe : 'python';
    const spawnArgs = useBundledExe ? [] : ['-m', 'backend.server'];
    const spawnCwd = useBundledExe ? path.dirname(rp.backendExe) : PROJECT_ROOT;

    pyProc = spawn(spawnCmd, spawnArgs, {
      cwd: spawnCwd,
      env,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    let stdoutBuf = '';
    let stderrBuf = '';
    let settled = false;

    const timeoutMs = useBundledExe ? 28000 : 18000;
    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        reject(new Error(`Timeout avvio backend (${Math.round(timeoutMs / 1000)}s). ${stderrBuf.trim()}`));
      }
    }, timeoutMs);

    pyProc.stdout.on('data', (chunk) => {
      if (settled) return;
      stdoutBuf += chunk.toString('utf-8');
      const nl = stdoutBuf.indexOf('\n');
      if (nl >= 0) {
        clearTimeout(timer);
        const line = stdoutBuf.slice(0, nl).trim();
        try {
          const hs = JSON.parse(line);
          const host = hs.host || '127.0.0.1';
          backendInfo = {
            baseUrl: `http://${host}:${hs.port}`,
            mediaBaseUrl: `http://${host}:${hs.media_port || hs.port}`,
            port: hs.port,
            mediaPort: hs.media_port || hs.port,
            token: BACKEND_TOKEN,
            python: hs.python || '3.12',
          };
          settled = true;
          emitStartupStatus('Connessione ai servizi locali…', 85);
          writeRemoteControlState();
          resolve(backendInfo);
        } catch (err) {
          settled = true;
          reject(new Error(`Handshake backend non valido: ${line}`));
        }
      }
    });

    pyProc.stderr.on('data', (chunk) => {
      stderrBuf += chunk.toString('utf-8');
    });

    pyProc.on('error', (err) => {
      if (!settled) {
        clearTimeout(timer);
        settled = true;
        reject(new Error(`Impossibile avviare python: ${err.message}`));
      }
    });

    pyProc.on('exit', (code) => {
      if (!settled) {
        clearTimeout(timer);
        settled = true;
        reject(new Error(`Backend Python terminato (codice ${code}): ${stderrBuf.trim()}`));
      }
    });
  });

  return backendReadyPromise;
}

function stopBackend() {
  if (pyProc && !pyProc.killed) {
    try {
      pyProc.kill();
    } catch (_) {}
  }
  pyProc = null;
}

function getRemoteControlFilePath() {
  const rp = getRuntimePaths();
  return path.join(rp.dataDir, 'remote_control.json');
}

function writeRemoteControlState() {
  try {
    const filePath = getRemoteControlFilePath();
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
    const payload = {
      pid: process.pid,
      control_port: controlPort,
      control_token: CONTROL_TOKEN,
      backend_port: backendInfo?.port || 0,
      backend_token: backendInfo?.token || '',
      ready: Boolean(rendererReady && backendInfo && controlPort),
      updated_at: Date.now(),
    };
    fs.writeFileSync(filePath, JSON.stringify(payload, null, 2), 'utf-8');
  } catch (_) {}
}

function cleanupRemoteControlState() {
  try {
    const filePath = getRemoteControlFilePath();
    if (!fs.existsSync(filePath)) return;
    const raw = JSON.parse(fs.readFileSync(filePath, 'utf-8'));
    if (raw && raw.pid === process.pid) {
      fs.unlinkSync(filePath);
    }
  } catch (_) {}
}

function startRemoteControlServer() {
  if (controlServer) return;
  controlServer = http.createServer((req, res) => {
    const sendJson = (code, obj) => {
      const body = JSON.stringify(obj);
      res.writeHead(code, {
        'Content-Type': 'application/json; charset=utf-8',
        'Content-Length': Buffer.byteLength(body),
      });
      res.end(body);
    };

    const tok = String(req.headers['x-scena-control-token'] || '').trim();
    if (!tok || tok !== CONTROL_TOKEN) {
      sendJson(401, { ok: false, error: 'unauthorized' });
      return;
    }

    if (req.method === 'GET' && req.url === '/status') {
      sendJson(200, {
        ok: true,
        ready: Boolean(rendererReady && backendInfo),
        pid: process.pid,
        backend_port: backendInfo?.port || 0,
        backend_token: backendInfo?.token || '',
      });
      return;
    }

    if (req.method === 'POST' && req.url === '/remote') {
      let rawBody = '';
      req.on('data', (chunk) => {
        rawBody += chunk.toString('utf-8');
        if (rawBody.length > 1024 * 256) req.destroy();
      });
      req.on('end', async () => {
        try {
          const payload = rawBody ? JSON.parse(rawBody) : {};
          const action = String(payload.action || '').trim().toLowerCase();

          if (action === 'youtube_search') {
            const ytRes = await callYouTubeModule('search', String(payload.query || ''), payload.tab || 'videos');
            sendJson(200, ytRes || { ok: false, error: 'yt_failed' });
            return;
          }

          if (!mainWindow || mainWindow.isDestroyed()) {
            sendJson(503, { ok: false, error: 'window_not_ready' });
            return;
          }

          if (action !== 'volume' && action !== 'status' && action !== 'playback') {
            if (mainWindow.isMinimized()) mainWindow.restore();
            mainWindow.show();
            mainWindow.focus();
          }

          if (action === 'window_fullscreen') {
            const mode = String(payload.mode || 'toggle');
            const next = mode === 'enter' ? true : mode === 'exit' ? false : !mainWindow.isFullScreen();
            mainWindow.setFullScreen(next);
            sendJson(200, { ok: true, fullscreen: next });
            return;
          }

          const js = `window.__scenaRemoteExec ? window.__scenaRemoteExec(${JSON.stringify(payload)}) : { ok: false, error: 'renderer_not_ready' }`;
          const result = await mainWindow.webContents.executeJavaScript(js, true);
          sendJson(200, result && typeof result === 'object' ? result : { ok: true, result });
        } catch (err) {
          sendJson(500, { ok: false, error: err?.message || String(err) });
        }
      });
      return;
    }

    sendJson(404, { ok: false, error: 'not_found' });
  });

  controlServer.listen(0, '127.0.0.1', () => {
    const addr = controlServer.address();
    controlPort = addr && typeof addr === 'object' ? addr.port : 0;
    writeRemoteControlState();
  });
}

function closeYouTubePipWindow() {
  if (ytPipWindow && !ytPipWindow.isDestroyed()) {
    try {
      ytPipWindow.close();
    } catch (_) {}
  }
  ytPipWindow = null;
}

function openYouTubePipWindow({ embedUrl, title }) {
  const cleanUrl = String(embedUrl || '').trim();
  if (!cleanUrl || (!cleanUrl.startsWith('http://') && !cleanUrl.startsWith('https://'))) {
    return { ok: false, message: 'URL embed YouTube non valido per PiP.' };
  }
  closeYouTubePipWindow();

  const workArea = screen.getPrimaryDisplay().workArea;
  const pipW = 480;
  const pipH = 270;
  const x = Math.max(workArea.x + 16, workArea.x + workArea.width - pipW - 24);
  const y = Math.max(workArea.y + 16, workArea.y + workArea.height - pipH - 24);

  ytPipWindow = new BrowserWindow({
    width: pipW,
    height: pipH,
    minWidth: 320,
    minHeight: 180,
    x,
    y,
    title: title ? `PiP · ${title}` : 'SCENA PiP',
    backgroundColor: '#000000',
    frame: false,
    alwaysOnTop: true,
    resizable: true,
    skipTaskbar: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  ytPipWindow.setAlwaysOnTop(true, 'floating');
  ytPipWindow.setAspectRatio(16 / 9);
  ytPipWindow.loadURL(cleanUrl);

  let lastKnownTime = 0;
  ytPipWindow.webContents.on('did-finish-load', () => {
    if (!ytPipWindow || ytPipWindow.isDestroyed()) return;
    const safeTitle = JSON.stringify(String(title || 'YouTube PiP'));
    ytPipWindow.webContents
      .executeJavaScript(
        `(() => {
          if (document.getElementById('scena-pip-bar')) return;
          const style = document.createElement('style');
          style.textContent = \`
            #scena-pip-bar {
              position: fixed; top: 0; left: 0; right: 0; height: 30px; z-index: 999999;
              display: flex; align-items: center; justify-content: space-between;
              padding: 0 8px 0 10px; background: linear-gradient(180deg, rgba(0,0,0,0.82), rgba(0,0,0,0));
              color: #fff; font: 600 12px/1 system-ui, sans-serif;
              -webkit-app-region: drag; opacity: 0; transition: opacity 160ms ease;
            }
            body:hover #scena-pip-bar, #scena-pip-bar:hover { opacity: 1; }
            #scena-pip-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 78%; text-shadow: 0 1px 2px #000; }
            #scena-pip-close {
              -webkit-app-region: no-drag; cursor: pointer; border: none; border-radius: 4px;
              background: rgba(20,20,20,0.85); color: #fff; padding: 3px 8px; font-size: 11px; font-weight: 600;
            }
            #scena-pip-close:hover { background: #e53935; }
          \`;
          document.head.appendChild(style);
          const bar = document.createElement('div');
          bar.id = 'scena-pip-bar';
          const lbl = document.createElement('span');
          lbl.id = 'scena-pip-title';
          lbl.textContent = ${safeTitle};
          const btn = document.createElement('button');
          btn.id = 'scena-pip-close';
          btn.textContent = '✕ Chiudi PiP';
          btn.onclick = () => window.close();
          bar.appendChild(lbl);
          bar.appendChild(btn);
          document.body.appendChild(bar);
        })();`
      )
      .catch(() => {});
  });

  const pollTimer = setInterval(() => {
    if (!ytPipWindow || ytPipWindow.isDestroyed()) {
      clearInterval(pollTimer);
      return;
    }
    ytPipWindow.webContents
      .executeJavaScript(
        `(() => {
          try {
            if (window.player && typeof window.player.getCurrentTime === 'function') {
              return Number(window.player.getCurrentTime() || 0);
            }
          } catch (_) {}
          return 0;
        })()`
      )
      .then((t) => {
        if (typeof t === 'number' && Number.isFinite(t) && t > 0) {
          lastKnownTime = t;
        }
      })
      .catch(() => {});
  }, 1500);

  ytPipWindow.on('closed', () => {
    clearInterval(pollTimer);
    ytPipWindow = null;
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('scena:yt-pip-closed', { time: lastKnownTime });
    }
  });

  return { ok: true };
}

function showMainWindowAndNavigate(hashRoute = '') {
  if (backgroundExitTimer) {
    clearTimeout(backgroundExitTimer);
    backgroundExitTimer = null;
  }
  if (!mainWindow || mainWindow.isDestroyed()) {
    createMainWindow(true);
  }
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
    if (hashRoute) {
      const safeRoute = JSON.stringify(String(hashRoute));
      mainWindow.webContents
        .executeJavaScript(`window.location.hash = ${safeRoute};`)
        .catch(() => {});
    }
  }
}

function getNotificationIconPath() {
  const rp = getRuntimePaths();
  const candidates = [
    path.join(rp.resourcesDir, 'logo.png'),
    path.join(rp.resourcesDir, 'logo.ico'),
    path.join(PROJECT_ROOT, 'logo.png'),
    path.join(PROJECT_ROOT, 'logo.ico'),
  ];
  return candidates.find((p) => fs.existsSync(p));
}

function showNativeEpisodeNotification(title, body, route = '#/bookmarks') {
  if (!Notification || typeof Notification.isSupported !== 'function' || !Notification.isSupported()) {
    return false;
  }
  try {
    const icon = getNotificationIconPath();
    const notif = new Notification({
      title: String(title || 'SCENA · Nuovi episodi'),
      body: String(body || ''),
      icon,
      silent: false,
    });
    notif.on('click', () => {
      showMainWindowAndNavigate(route);
    });
    notif.show();
    return true;
  } catch (_) {
    return false;
  }
}

function backendJsonRequest(method, apiPath, payload = null, timeoutMs = 25000) {
  return new Promise((resolve, reject) => {
    if (!backendInfo || !backendInfo.port || !backendInfo.token) {
      reject(new Error('backend_not_ready'));
      return;
    }
    const bodyStr = payload !== null ? JSON.stringify(payload) : '';
    const headers = {
      'X-Scena-Token': backendInfo.token,
    };
    if (bodyStr) {
      headers['Content-Type'] = 'application/json; charset=utf-8';
      headers['Content-Length'] = Buffer.byteLength(bodyStr);
    }
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port: backendInfo.port,
        path: apiPath,
        method,
        headers,
        timeout: timeoutMs,
      },
      (res) => {
        let raw = '';
        res.on('data', (c) => {
          raw += c.toString('utf-8');
        });
        res.on('end', () => {
          try {
            resolve(JSON.parse(raw || '{}'));
          } catch (e) {
            reject(e);
          }
        });
      }
    );
    req.on('error', reject);
    req.on('timeout', () => {
      req.destroy();
      reject(new Error('timeout'));
    });
    if (bodyStr) req.write(bodyStr);
    req.end();
  });
}

async function checkBookmarksAndNotify({ forceCheck = false } = {}) {
  try {
    await startBackend();
    const data = forceCheck
      ? await backendJsonRequest('POST', '/api/v1/bookmarks/check', {}, 45000)
      : await backendJsonRequest('GET', '/api/v1/bookmarks', null, 15000);
    const items = Array.isArray(data?.items) ? data.items : [];
    const fresh = [];
    for (const it of items) {
      if (!it || !it.has_new_release) continue;
      const key = `${it.id}:${it.tracked_season || 1}:${it.known_episodes || 0}:${it.release_badge || ''}`;
      if (!notifiedReleaseKeys.has(key)) {
        notifiedReleaseKeys.add(key);
        fresh.push(it);
      }
    }
    if (fresh.length === 0) return { ok: true, notified: 0 };

    if (fresh.length === 1) {
      const it = fresh[0];
      const sNum = Number(it.tracked_season || 1);
      const w = Number(it.watched_episodes || 0);
      const k = Number(it.known_episodes || 0);
      const detail =
        k > 0
          ? `Stagione ${sNum} · ${w}/${k} ep.${it.release_badge ? ` (${it.release_badge})` : ''}`
          : it.release_badge || 'Nuova uscita disponibile!';
      showNativeEpisodeNotification(`SCENA · ${it.title}`, detail, '#/bookmarks');
    } else {
      const lines = fresh.slice(0, 4).map((it) => {
        const sNum = Number(it.tracked_season || 1);
        const w = Number(it.watched_episodes || 0);
        const k = Number(it.known_episodes || 0);
        const progress = k > 0 ? `S${sNum} ${w}/${k}` : it.release_badge || 'Nuovo';
        return `• ${it.title} (${progress})`;
      });
      if (fresh.length > 4) {
        lines.push(`…e altri ${fresh.length - 4} titoli nei Bookmark`);
      }
      showNativeEpisodeNotification(
        `SCENA · ${fresh.length} nuove uscite nei Bookmark`,
        lines.join('\n'),
        '#/bookmarks'
      );
    }
    return { ok: true, notified: fresh.length };
  } catch (_) {
    return { ok: false, notified: 0 };
  }
}

function createMainWindow(forceShow = false) {
  const rp = getRuntimePaths();
  process.env.SCENA_DATA_DIR = rp.dataDir;
  const iconCandidates = [
    path.join(rp.resourcesDir, 'logo.ico'),
    path.join(rp.resourcesDir, 'logo.png'),
    path.join(PROJECT_ROOT, 'logo.ico'),
    path.join(PROJECT_ROOT, 'logo.png'),
  ];
  const iconPath = iconCandidates.find((p) => fs.existsSync(p));
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 960,
    minHeight: 620,
    show: forceShow || !STARTED_IN_BACKGROUND,
    title: 'SCENA',
    backgroundColor: '#212121',
    autoHideMenuBar: true,
    icon: iconPath,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://') || url.startsWith('http://')) {
      shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  const devUrl = process.env.SCENA_DEV_URL;
  if (devUrl) {
    mainWindow.loadURL(devUrl);
  } else {
    mainWindow.loadFile(path.join(PROJECT_ROOT, 'dist', 'index.html'));
  }

  mainWindow.on('closed', () => {
    closeYouTubePipWindow();
    mainWindow = null;
  });
}

function registerIpc() {
  ipcMain.handle('scena:get-backend-info', async () => {
    try {
      const info = await startBackend();
      emitStartupStatus('SCENA pronto', 100);
      return { ok: true, ...info };
    } catch (err) {
      return {
        ok: false,
        error_code: 'BACKEND_INIT_FAILED',
        message: err?.message || String(err),
        retryable: true,
      };
    }
  });

  ipcMain.handle('scena:yt-home', async (_ev, tab) => callYouTubeModule('getHome', tab));
  ipcMain.handle('scena:yt-search', async (_ev, query, tab) => callYouTubeModule('search', query, tab));
  ipcMain.handle('scena:yt-channel', async (_ev, channelId, tab) => callYouTubeModule('getChannel', channelId, tab));
  ipcMain.handle('scena:yt-subs-feed', async (_ev, tab, force) =>
    callYouTubeModule('getSubscriptionsFeed', tab, force)
  );
  ipcMain.handle('scena:yt-state', async () => callYouTubeModule('getState'));
  ipcMain.handle('scena:yt-auth-status', async () => callYouTubeModule('getAuthStatus'));
  ipcMain.handle('scena:yt-auth-start', async () => callYouTubeModule('startDeviceAuth'));
  ipcMain.handle('scena:yt-auth-poll', async () => callYouTubeModule('pollDeviceAuth'));
  ipcMain.handle('scena:yt-auth-logout', async () => callYouTubeModule('logoutAuth'));
  ipcMain.handle('scena:open-yt-pip', async (_ev, opts) => openYouTubePipWindow(opts || {}));
  ipcMain.handle('scena:close-yt-pip', async () => {
    closeYouTubePipWindow();
    return { ok: true };
  });
  ipcMain.handle('scena:is-portable', () => ({
    portable: IS_PORTABLE_MODE,
    dataDir: getRuntimePaths().dataDir,
  }));

  ipcMain.handle('scena:get-startup-notify', () => {
    try {
      const st = app.getLoginItemSettings({ args: ['--background'] });
      return {
        ok: true,
        openAtLogin: Boolean(st?.openAtLogin),
        supported: process.platform === 'win32' || process.platform === 'darwin',
        portable: IS_PORTABLE_MODE,
      };
    } catch (_) {
      return { ok: true, openAtLogin: false, supported: false, portable: IS_PORTABLE_MODE };
    }
  });

  ipcMain.handle('scena:set-startup-notify', (_ev, enabled) => {
    try {
      const flag = Boolean(enabled);
      app.setLoginItemSettings({
        openAtLogin: flag,
        args: ['--background'],
      });
      return { ok: true, openAtLogin: flag };
    } catch (err) {
      return { ok: false, message: err?.message || String(err) };
    }
  });

  ipcMain.handle('scena:test-episode-notification', async () => {
    const res = await checkBookmarksAndNotify({ forceCheck: false });
    if (res.notified > 0) {
      return { ok: true, message: `Inviata notifica per ${res.notified} nuove uscite.` };
    }
    const shown = showNativeEpisodeNotification(
      'SCENA · Notifiche episodi attive',
      'Quando esce un nuovo episodio dei tuoi Bookmark, riceverai una notifica qui in basso a destra!',
      '#/bookmarks'
    );
    return {
      ok: shown,
      message: shown
        ? 'Notifica di prova inviata in basso a destra.'
        : 'Notifiche di sistema non supportate o disattivate su Windows.',
    };
  });
  ipcMain.handle('scena:yt-toggle-sub', async (_ev, channel) => callYouTubeModule('toggleSubscription', channel));
  ipcMain.handle('scena:yt-create-playlist', async (_ev, name) => callYouTubeModule('createPlaylist', name));
  ipcMain.handle('scena:yt-delete-playlist', async (_ev, id) => callYouTubeModule('deletePlaylist', id));
  ipcMain.handle('scena:yt-toggle-playlist-video', async (_ev, playlistId, video) =>
    callYouTubeModule('togglePlaylistVideo', playlistId, video)
  );
  ipcMain.handle('scena:yt-clear-history', async (_ev, videoId) => callYouTubeModule('clearHistory', videoId));
  ipcMain.handle('scena:yt-update-settings', async (_ev, patch) => callYouTubeModule('updateSettings', patch));
  ipcMain.handle('scena:yt-import-freetube', async () => callYouTubeModule('importFromFreeTube'));
  ipcMain.handle('scena:yt-stream', async (_ev, videoId) => {
    const res = await callYouTubeModule('getVideoStream', videoId);
    if (res.ok && backendInfo && res.stream_type !== 'embed') {
      const kind = res.stream_type === 'hls' ? 'hls' : 'media';
      res.playback_url = wrapBackendMediaProxy(res.playback_url, kind);
      if (res.audio_url) {
        res.audio_url = wrapBackendMediaProxy(res.audio_url, 'media');
      }
      if (Array.isArray(res.qualities)) {
        res.qualities = res.qualities.map((q) => ({
          ...q,
          url: wrapBackendMediaProxy(q.url, kind),
        }));
      }
    }
    return res;
  });

  ipcMain.handle('scena:reload-electron-modules', () => {
    const yt = loadYouTubeModule(true);
    return { ok: true, youtubeLoaded: Boolean(yt) };
  });

  ipcMain.handle('scena:pick-module-zip', async () => {
    const res = await dialog.showOpenDialog(mainWindow || undefined, {
      title: 'Seleziona pacchetto modulo SCENA (.zip)',
      properties: ['openFile'],
      filters: [{ name: 'Pacchetto modulo SCENA', extensions: ['zip'] }],
    });
    if (res.canceled || !res.filePaths || res.filePaths.length === 0) {
      return { ok: false, canceled: true };
    }
    return { ok: true, filePath: res.filePaths[0] };
  });

  ipcMain.handle('scena:copy-text', (_ev, text) => {
    clipboard.writeText(String(text || ''));
    return true;
  });

  ipcMain.handle('scena:open-external', (_ev, url) => {
    const clean = String(url || '').trim();
    if (clean.startsWith('https://') || clean.startsWith('http://')) {
      shell.openExternal(clean);
      return true;
    }
    return false;
  });

  ipcMain.handle('scena:show-item-in-folder', (_ev, filePath) => {
    const clean = String(filePath || '').trim();
    if (!clean) return false;
    shell.showItemInFolder(clean);
    return true;
  });

  ipcMain.handle('scena:open-path', async (_ev, filePath) => {
    const clean = String(filePath || '').trim();
    if (!clean) return false;
    const err = await shell.openPath(clean);
    return !err;
  });

  ipcMain.handle('scena:set-theme', (_ev, theme) => {
    nativeTheme.themeSource = theme === 'light' ? 'light' : 'dark';
    return true;
  });

  ipcMain.handle('scena:renderer-ready', () => {
    rendererReady = true;
    writeRemoteControlState();
    return true;
  });

  ipcMain.handle('scena:set-window-fullscreen', (_ev, fsFlag) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.setFullScreen(Boolean(fsFlag));
      return mainWindow.isFullScreen();
    }
    return false;
  });

  ipcMain.handle('scena:consume-deep-link', () => {
    const url = pendingDeepLinkUrl;
    pendingDeepLinkUrl = null;
    return url;
  });

  ipcMain.handle('scena:set-watchparty-active', (_ev, active) => {
    watchPartyActive = Boolean(active);
    return true;
  });

  ipcMain.handle('scena:get-core-update-status', () => coreUpdateState);

  ipcMain.handle('scena:check-core-update', async () => {
    if (!app.isPackaged || !autoUpdater) {
      broadcastCoreUpdateState({
        status: 'dev',
        message: 'Auto-updater attivo solo nella build installata (.exe).',
      });
      return { ok: true, state: coreUpdateState };
    }
    try {
      await autoUpdater.checkForUpdates();
      return { ok: true, state: coreUpdateState };
    } catch (err) {
      broadcastCoreUpdateState({
        status: 'error',
        message: err?.message || String(err),
      });
      return { ok: false, state: coreUpdateState, message: coreUpdateState.message };
    }
  });

  ipcMain.handle('scena:install-core-update', async () => {
    const wpBusy = await isWatchPartyActiveAsync();
    if (wpBusy) {
      return {
        ok: false,
        blockedByWatchParty: true,
        message: 'Aggiornamento rimandato: non è possibile riavviare SCENA mentre sei in una stanza Watch Party.',
      };
    }
    if (!app.isPackaged || !autoUpdater || coreUpdateState.status !== 'downloaded') {
      return {
        ok: false,
        blockedByWatchParty: false,
        message: 'Nessun aggiornamento scaricato pronto per l’installazione.',
      };
    }
    stopBackend();
    setImmediate(() => {
      autoUpdater.quitAndInstall(false, true);
    });
    return { ok: true };
  });
}

function setupYouTubeEmbedReferer() {
  // Con loadFile() il renderer ha origine file:// e non invia Referer: l'embed
  // YouTube risponde "Errore 153". Forziamo un Referer https valido sulle richieste embed.
  const filter = {
    urls: [
      'https://www.youtube-nocookie.com/*',
      'https://www.youtube.com/*',
      'https://youtube.com/*',
    ],
  };
  session.defaultSession.webRequest.onBeforeSendHeaders(filter, (details, callback) => {
    const headers = details.requestHeaders;
    if (details.resourceType === 'subFrame' || /\/embed\//.test(details.url)) {
      headers['Referer'] = 'https://scena.app/';
    }
    callback({ requestHeaders: headers });
  });
}

if (gotTheLock) {
  app.whenReady().then(() => {
    if (!IS_PORTABLE_MODE) {
      registerDeepLinkProtocol();
    }
    setupYouTubeEmbedReferer();
    registerIpc();
    setupCoreAutoUpdater();
    startRemoteControlServer();
    startBackend()
      .then(() => {
        if (STARTED_IN_BACKGROUND) {
          // Avvio silenzioso con Windows: controlla nuovi episodi, mostra notifiche in basso a destra e chiude se non cliccata
          setTimeout(() => {
            checkBookmarksAndNotify({ forceCheck: true })
              .finally(() => {
                if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isVisible()) {
                  backgroundExitTimer = setTimeout(() => {
                    if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isVisible()) {
                      app.quit();
                    }
                  }, 25_000);
                }
              });
          }, 2500);
        } else {
          // Avvio normale: notifica eventuali nuovi episodi trovati all'apertura e poi periodicamente
          setTimeout(() => {
            checkBookmarksAndNotify({ forceCheck: false }).catch(() => {});
          }, 5000);
          releaseNotifyTimer = setInterval(() => {
            checkBookmarksAndNotify({ forceCheck: false }).catch(() => {});
          }, 15 * 60 * 1000);
        }
      })
      .catch(() => {});
    createMainWindow();

    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) {
        createMainWindow();
      }
    });
  });
}

app.on('before-quit', () => {
  if (backgroundExitTimer) {
    clearTimeout(backgroundExitTimer);
    backgroundExitTimer = null;
  }
  if (releaseNotifyTimer) {
    clearInterval(releaseNotifyTimer);
    releaseNotifyTimer = null;
  }
  if (coreUpdateTimer) {
    clearInterval(coreUpdateTimer);
    coreUpdateTimer = null;
  }
  cleanupRemoteControlState();
  if (controlServer) {
    try {
      controlServer.close();
    } catch (_) {}
    controlServer = null;
  }
  stopBackend();
});

app.on('window-all-closed', () => {
  stopBackend();
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
```

## FILE: electron/preload.js
```javascript
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('scena', {
  getBackendInfo: () => ipcRenderer.invoke('scena:get-backend-info'),
  onStartupStatus: (callback) => {
    const listener = (_ev, payload) => callback(payload);
    ipcRenderer.on('scena:startup-status', listener);
    return () => ipcRenderer.removeListener('scena:startup-status', listener);
  },
  youtube: {
    getHome: (tab) => ipcRenderer.invoke('scena:yt-home', tab),
    search: (query, tab) => ipcRenderer.invoke('scena:yt-search', query, tab),
    getChannel: (channelId, tab) => ipcRenderer.invoke('scena:yt-channel', channelId, tab),
    getSubscriptionsFeed: (tab, force) => ipcRenderer.invoke('scena:yt-subs-feed', tab, force),
    getState: () => ipcRenderer.invoke('scena:yt-state'),
    getAuthStatus: () => ipcRenderer.invoke('scena:yt-auth-status'),
    startDeviceAuth: () => ipcRenderer.invoke('scena:yt-auth-start'),
    pollDeviceAuth: () => ipcRenderer.invoke('scena:yt-auth-poll'),
    logoutAuth: () => ipcRenderer.invoke('scena:yt-auth-logout'),
    openPipWindow: (opts) => ipcRenderer.invoke('scena:open-yt-pip', opts),
    closePipWindow: () => ipcRenderer.invoke('scena:close-yt-pip'),
    onPipClosed: (callback) => {
      const listener = (_ev, payload) => callback(payload);
      ipcRenderer.on('scena:yt-pip-closed', listener);
      return () => ipcRenderer.removeListener('scena:yt-pip-closed', listener);
    },
    toggleSubscription: (channel) => ipcRenderer.invoke('scena:yt-toggle-sub', channel),
    createPlaylist: (name) => ipcRenderer.invoke('scena:yt-create-playlist', name),
    deletePlaylist: (id) => ipcRenderer.invoke('scena:yt-delete-playlist', id),
    togglePlaylistVideo: (playlistId, video) =>
      ipcRenderer.invoke('scena:yt-toggle-playlist-video', playlistId, video),
    clearHistory: (videoId) => ipcRenderer.invoke('scena:yt-clear-history', videoId),
    updateSettings: (patch) => ipcRenderer.invoke('scena:yt-update-settings', patch),
    importFromFreeTube: () => ipcRenderer.invoke('scena:yt-import-freetube'),
    getStream: (videoId) => ipcRenderer.invoke('scena:yt-stream', videoId),
  },
  copyText: (text) => ipcRenderer.invoke('scena:copy-text', text),
  openExternal: (url) => ipcRenderer.invoke('scena:open-external', url),
  showItemInFolder: (filePath) => ipcRenderer.invoke('scena:show-item-in-folder', filePath),
  openPath: (filePath) => ipcRenderer.invoke('scena:open-path', filePath),
  setNativeTheme: (theme) => ipcRenderer.invoke('scena:set-theme', theme),
  notifyRendererReady: () => ipcRenderer.invoke('scena:renderer-ready'),
  setWindowFullscreen: (fsFlag) => ipcRenderer.invoke('scena:set-window-fullscreen', Boolean(fsFlag)),
  consumeDeepLink: () => ipcRenderer.invoke('scena:consume-deep-link'),
  onDeepLink: (callback) => {
    const listener = (_ev, url) => callback(url);
    ipcRenderer.on('scena:deep-link', listener);
    return () => ipcRenderer.removeListener('scena:deep-link', listener);
  },
  reloadElectronModules: () => ipcRenderer.invoke('scena:reload-electron-modules'),
  pickModuleZip: () => ipcRenderer.invoke('scena:pick-module-zip'),
  setWatchPartyActive: (active) => ipcRenderer.invoke('scena:set-watchparty-active', Boolean(active)),
  getCoreUpdateStatus: () => ipcRenderer.invoke('scena:get-core-update-status'),
  isPortable: () => ipcRenderer.invoke('scena:is-portable'),
  getStartupNotify: () => ipcRenderer.invoke('scena:get-startup-notify'),
  setStartupNotify: (enabled) => ipcRenderer.invoke('scena:set-startup-notify', Boolean(enabled)),
  testEpisodeNotification: () => ipcRenderer.invoke('scena:test-episode-notification'),
  checkCoreUpdate: () => ipcRenderer.invoke('scena:check-core-update'),
  installCoreUpdate: () => ipcRenderer.invoke('scena:install-core-update'),
  onCoreUpdateStatus: (callback) => {
    const listener = (_ev, payload) => callback(payload);
    ipcRenderer.on('scena:core-update-status', listener);
    return () => ipcRenderer.removeListener('scena:core-update-status', listener);
  },
});

contextBridge.exposeInMainWorld('scenaSpike', {
  getConfig: () => ipcRenderer.invoke('spike:get-config'),
  reportResult: (payload) => ipcRenderer.send('spike:result', payload),
});
```

## FILE: electron/spike_player.html
```html
<!doctype html>
<html lang="it">
<head>
  <meta charset="utf-8" />
  <title>SCENA Unified Player Spike</title>
  <style>
    body { margin: 0; background: #212121; color: #eee; font-family: Roboto, 'Segoe UI', sans-serif; }
    video { width: 640px; height: 360px; background: #000; display: block; }
  </style>
  <script src="../node_modules/hls.js/dist/hls.min.js"></script>
</head>
<body>
  <video id="player" muted playsinline controls></video>
  <script>
    async function testPlayback(videoEl, url, streamType, label) {
      return new Promise((resolve) => {
        let hls = null;
        let settled = false;
        const startTs = performance.now();
        const details = {
          label,
          streamType,
          ok: false,
          videoWidth: 0,
          videoHeight: 0,
          duration: 0,
          startTime: 0,
          advancedTime: 0,
          seekVerified: false,
          audioTracks: 0,
          subtitleTracks: 0,
          error: null,
        };

        const cleanup = () => {
          videoEl.pause();
          if (hls) {
            try { hls.destroy(); } catch (_) {}
            hls = null;
          }
          videoEl.removeAttribute('src');
          videoEl.load();
        };

        const finish = (ok, errMsg = null) => {
          if (settled) return;
          settled = true;
          details.ok = ok;
          details.error = errMsg;
          details.elapsedMs = Math.round(performance.now() - startTs);
          cleanup();
          resolve(details);
        };

        const timer = setTimeout(() => {
          finish(false, `Timeout riproduzione (${details.videoWidth}x${details.videoHeight}, t=${videoEl.currentTime.toFixed(2)}s)`);
        }, 25000);

        const verifyPlaying = async () => {
          try {
            await videoEl.play();
            const t0 = videoEl.currentTime;
            details.startTime = Number(t0.toFixed(2));
            await new Promise((r) => setTimeout(r, 1500));
            const t1 = videoEl.currentTime;
            details.advancedTime = Number(t1.toFixed(2));
            details.videoWidth = videoEl.videoWidth || 0;
            details.videoHeight = videoEl.videoHeight || 0;
            details.duration = Number.isFinite(videoEl.duration) ? Number(videoEl.duration.toFixed(1)) : 0;
            if (hls) {
              details.audioTracks = (hls.audioTracks || []).length;
              details.subtitleTracks = (hls.subtitleTracks || []).length;
            }
            // Prova seek rapido (+15s) per verificare HTTP Range / HLS seek
            if (details.duration > 30) {
              const targetSeek = Math.min(details.duration - 5, t1 + 15);
              videoEl.currentTime = targetSeek;
              await new Promise((r) => setTimeout(r, 1200));
              details.seekVerified = Math.abs(videoEl.currentTime - targetSeek) < 6.0;
            }
            clearTimeout(timer);
            const playedOk = (details.videoWidth > 0 && details.videoHeight > 0 && t1 > t0 + 0.35);
            finish(playedOk, playedOk ? null : `Video non avanzato (t0=${t0}, t1=${t1}, dim=${details.videoWidth}x${details.videoHeight})`);
          } catch (e) {
            clearTimeout(timer);
            finish(false, `play() fallito: ${e && e.message ? e.message : String(e)}`);
          }
        };

        videoEl.onerror = () => {
          clearTimeout(timer);
          const code = videoEl.error ? videoEl.error.code : 'unknown';
          finish(false, `HTMLMediaElement error code=${code}`);
        };

        if (streamType === 'hls') {
          if (!window.Hls || !window.Hls.isSupported()) {
            clearTimeout(timer);
            finish(false, 'hls.js non supportato in questo contesto');
            return;
          }
          hls = new window.Hls({ enableWorker: true, maxBufferLength: 15 });
          hls.on(window.Hls.Events.ERROR, (_ev, data) => {
            if (data && data.fatal) {
              clearTimeout(timer);
              finish(false, `hls.js fatal error: ${data.type} / ${data.details}`);
            }
          });
          hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
            verifyPlaying();
          });
          hls.loadSource(url);
          hls.attachMedia(videoEl);
        } else {
          videoEl.onloadeddata = () => {
            videoEl.onloadeddata = null;
            verifyPlaying();
          };
          videoEl.src = url;
          videoEl.load();
        }
      });
    }

    (async () => {
      try {
        const cfg = await window.scenaSpike.getConfig();
        const videoEl = document.getElementById('player');
        const results = {
          securityCheck: {
            nodeIntegrationDisabled: typeof window.require === 'undefined' && typeof process === 'undefined',
            contextIsolationEnabled: typeof window.scenaSpike === 'object' && window.scenaSpike !== null,
          },
          streams: [],
        };

        for (const item of cfg.tests) {
          const res = await testPlayback(videoEl, item.playback_url, item.stream_type, item.label);
          results.streams.push({ ...item.meta, ...res });
        }
        window.scenaSpike.reportResult({ ok: true, results });
      } catch (err) {
        window.scenaSpike.reportResult({ ok: false, error: err && err.message ? err.message : String(err) });
      }
    })();
  </script>
</body>
</html>
```

## FILE: electron/spike_test.js
```javascript
/**
 * Prova 4a: Avvia backend Python 3.12 su 127.0.0.1:0 con token segreto,
 * estrae un flusso reale da StreamingCommunity (HLS VixCloud) e uno da AnimeUnion (MP4),
 * e verifica la riproduzione reale nel player unico HTML5 + hls.js dentro Electron
 * con contextIsolation: true e nodeIntegration: false.
 */
const { app, BrowserWindow, ipcMain } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const path = require('path');

const PROJECT_ROOT = path.resolve(__dirname, '..');
const BACKEND_TOKEN = crypto.randomBytes(32).toString('hex');

let pyProc = null;
let backendPort = null;

function startBackend() {
  return new Promise((resolve, reject) => {
    const env = { ...process.env, SCENA_BACKEND_TOKEN: BACKEND_TOKEN, PYTHONUNBUFFERED: '1' };
    pyProc = spawn('python', ['-m', 'backend.server'], {
      cwd: PROJECT_ROOT,
      env,
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    let buf = '';
    let errBuf = '';
    const timer = setTimeout(() => reject(new Error(`Timeout avvio backend Python. stderr=${errBuf}`)), 15000);

    pyProc.stdout.on('data', (chunk) => {
      buf += chunk.toString('utf-8');
      const nl = buf.indexOf('\n');
      if (nl >= 0) {
        clearTimeout(timer);
        const line = buf.slice(0, nl).trim();
        try {
          const info = JSON.parse(line);
          backendPort = info.port;
          resolve(info);
        } catch (e) {
          reject(new Error(`Handshake JSON backend non valido: ${line}`));
        }
      }
    });

    pyProc.stderr.on('data', (chunk) => {
      errBuf += chunk.toString('utf-8');
    });

    pyProc.on('exit', (code) => {
      if (!backendPort) {
        clearTimeout(timer);
        reject(new Error(`Backend Python uscito con codice ${code}: ${errBuf}`));
      }
    });
  });
}

async function apiGet(apiPath, withToken = true) {
  const headers = withToken ? { 'X-Scena-Token': BACKEND_TOKEN } : {};
  const res = await fetch(`http://127.0.0.1:${backendPort}${apiPath}`, { headers });
  const json = await res.json();
  return { status: res.status, json };
}

function stopBackend() {
  if (pyProc && !pyProc.killed) {
    try { pyProc.kill(); } catch (_) {}
  }
}

app.whenReady().then(async () => {
  const report = { authCheck: {}, extractions: {}, playback: null };
  try {
    const hs = await startBackend();
    report.handshake = hs;

    // Verifica autenticazione 401 senza token e 200 con token
    const noTok = await apiGet('/api/v1/health', false);
    const okTok = await apiGet('/api/v1/health', true);
    report.authCheck = {
      withoutTokenStatus: noTok.status,
      withTokenStatus: okTok.status,
      python: okTok.json.python,
      randomPort: backendPort,
    };

    // 1) Estrazione StreamingCommunity (auto-dominio Telegram -> Home -> primo titolo -> VixCloud HLS)
    const domRes = await apiGet('/api/v1/sc/domain?force=1');
    const scHome = await apiGet('/api/v1/sc/home');
    const firstSlider = (scHome.json.sliders || []).find((s) => (s.titles || []).length > 0);
    const sampleMovie = (firstSlider.titles || []).find((t) => t.type === 'movie') || firstSlider.titles[0];
    const scStream = await apiGet(`/api/v1/sc/stream?title_id=${sampleMovie.id}`);
    report.extractions.streamingCommunity = {
      resolvedDomain: domRes.json.domain,
      candidates: domRes.json.candidates,
      title: sampleMovie.name,
      titleId: sampleMovie.id,
      ok: Boolean(scStream.json.ok),
      canPlayFHD: scStream.json.can_play_fhd,
      error: scStream.json.ok ? null : scStream.json.message,
    };

    // 2) Estrazione AnimeUnion (Home latest episodes -> primo episodio -> MP4 diretto)
    const auHome = await apiGet('/api/v1/anime/home');
    const firstEp = (auHome.json.latest_episodes || [])[0];
    const auSlug = firstEp.anime.slug;
    const auEpNum = firstEp.episode_number || 1;
    const auLang = firstEp.language || 'SUB_ITA';
    const auStream = await apiGet(`/api/v1/anime/stream?slug=${encodeURIComponent(auSlug)}&episode=${auEpNum}&lang=${encodeURIComponent(auLang)}`);
    report.extractions.animeUnion = {
      anime: firstEp.anime.title,
      slug: auSlug,
      episode: auEpNum,
      language: auStream.json.language,
      quality: auStream.json.quality,
      ok: Boolean(auStream.json.ok),
      error: auStream.json.ok ? null : auStream.json.message,
    };

    const tests = [];
    if (scStream.json.ok) {
      tests.push({
        label: 'StreamingCommunity (HLS VixCloud)',
        stream_type: scStream.json.stream_type,
        playback_url: scStream.json.playback_url,
        meta: { title: sampleMovie.name, domain: domRes.json.domain },
      });
    }
    if (auStream.json.ok) {
      tests.push({
        label: 'AnimeUnion (MP4 Diretto)',
        stream_type: auStream.json.stream_type,
        playback_url: auStream.json.playback_url,
        meta: { anime: firstEp.anime.title, episode: auEpNum, quality: auStream.json.quality },
      });
    }

    ipcMain.handle('spike:get-config', () => ({ tests }));

    const win = new BrowserWindow({
      width: 680,
      height: 420,
      show: false,
      webPreferences: {
        preload: path.join(__dirname, 'preload.js'),
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
      },
    });

    const playPromise = new Promise((resolve) => {
      ipcMain.once('spike:result', (_ev, payload) => resolve(payload));
    });

    await win.loadFile(path.join(__dirname, 'spike_player.html'));
    const playRes = await playPromise;
    report.playback = playRes;

    console.log('SPIKE_4A_JSON_START');
    console.log(JSON.stringify(report, null, 2));
    console.log('SPIKE_4A_JSON_END');

    const allOk =
      report.authCheck.withoutTokenStatus === 401 &&
      report.authCheck.withTokenStatus === 200 &&
      playRes &&
      playRes.ok &&
      playRes.results.securityCheck.contextIsolationEnabled &&
      playRes.results.securityCheck.nodeIntegrationDisabled &&
      playRes.results.streams.length === 2 &&
      playRes.results.streams.every((s) => s.ok);

    stopBackend();
    app.exit(allOk ? 0 : 1);
  } catch (err) {
    console.error('SPIKE_4A_FATAL:', err);
    stopBackend();
    app.exit(1);
  }
});
```

## FILE: electron/youtube_service.js
```javascript
/**
 * Servizio YouTube locale per SCENA (basato su youtubei.js / InnerTube, stile FreeTube).
 * Supporta:
 * - Feed & Ricerca con tab FreeTube: Video, Video brevi (Shorts), Dal vivo, Post (Community)
 * - Iscrizioni, Canali (con tab Video/Shorts/Live/Post), Playlist, Cronologia e Impostazioni FreeTube
 * - Importazione 1-click da FreeTube locale (%APPDATA%/FreeTube/profiles.db, playlists.db, history.db)
 */

const fs = require('fs');
const os = require('os');
const path = require('path');

const PROJECT_ROOT = path.resolve(__dirname, '..');

function resolveDataDir() {
  if (process.env.SCENA_DATA_DIR && String(process.env.SCENA_DATA_DIR).trim()) {
    return String(process.env.SCENA_DATA_DIR).trim();
  }
  try {
    const electron = require('electron');
    if (electron?.app?.isPackaged) {
      return path.join(electron.app.getPath('userData'), 'data');
    }
  } catch (_) {}
  return path.join(PROJECT_ROOT, 'data');
}

function getStorePath() {
  return path.join(resolveDataDir(), 'youtube_store.json');
}

const DEFAULT_SETTINGS = {
  region: 'IT',
  lang: 'it',
  defaultQuality: '1080',
  autoplay: true,
  rememberHistory: true,
  hideShorts: false,
  hideLive: false,
  hidePosts: false,
  useEmbedFallback: false,
};

const REGION_PROFILES = {
  IT: {
    lang: 'it',
    shortsQuery: 'shorts italia',
    liveQuery: 'live diretta italia',
    trendingQueries: ['tendenze italia', 'video popolari italia'],
  },
  US: {
    lang: 'en',
    shortsQuery: 'trending shorts usa',
    liveQuery: 'live stream usa',
    trendingQueries: ['trending usa', 'popular videos usa'],
  },
  GB: {
    lang: 'en',
    shortsQuery: 'trending shorts uk',
    liveQuery: 'live stream uk',
    trendingQueries: ['trending uk', 'popular videos uk'],
  },
  DE: {
    lang: 'de',
    shortsQuery: 'shorts deutschland',
    liveQuery: 'livestream deutsch',
    trendingQueries: ['trends deutschland', 'beliebte videos deutschland'],
  },
  FR: {
    lang: 'fr',
    shortsQuery: 'shorts france',
    liveQuery: 'en direct france',
    trendingQueries: ['tendances france', 'vidéos populaires france'],
  },
  ES: {
    lang: 'es',
    shortsQuery: 'shorts españa',
    liveQuery: 'en directo españa',
    trendingQueries: ['tendencias españa', 'videos populares españa'],
  },
  JP: {
    lang: 'ja',
    shortsQuery: 'shorts 日本',
    liveQuery: 'ライブ配信 日本',
    trendingQueries: ['急上昇 日本', '人気動画 日本'],
  },
};

function getRegionProfile(regionCode) {
  const reg = String(regionCode || 'IT').trim().toUpperCase() || 'IT';
  return {
    region: reg,
    ...(REGION_PROFILES[reg] || REGION_PROFILES.US),
  };
}

let pendingAuthFlow = null;

let ytBrowsePromise = null;
let ytBrowseKey = '';
let ytBrowseCreatedAt = 0;
let ytPlayerPromise = null;
let ytPlayerKey = '';
let ytPlayerCreatedAt = 0;
let ytFastStreamPromise = null;
let ytFastStreamKey = '';
let ytFastStreamCreatedAt = 0;
const YT_INSTANCE_TTL_MS = 35 * 60 * 1000;
const subFeedCache = new Map();

function resetInnertube() {
  ytBrowsePromise = null;
  ytBrowseCreatedAt = 0;
  ytPlayerPromise = null;
  ytPlayerCreatedAt = 0;
  ytFastStreamPromise = null;
  ytFastStreamCreatedAt = 0;
}

/**
 * Fetch resiliente per youtubei.js v13:
 * usa `globalThis.fetch` (piena compatibilità con `Platform.shim.Request` di youtubei.js) con timeout esplicito,
 * e se fallisce a livello di rete/DNS/proxy fa fallback automatico allo stack Chromium nativo di Electron (`net.fetch`).
 */
async function scenaFetch(input, init) {
  // youtubei.js v13 crea oggetti Request con il proprio `undici` (diverso da globalThis.Request):
  // normalizziamo sempre URL, headers e body prima di chiamare globalThis.fetch o electron.net.fetch!
  const isReqObj = Boolean(input && typeof input === 'object' && !(input instanceof URL) && typeof input.url === 'string');
  const url =
    typeof input === 'string'
      ? input
      : input instanceof URL
        ? input.toString()
        : isReqObj
          ? String(input.url)
          : String(input || '');
  const method = String(init?.method || (isReqObj ? input.method : '') || 'GET').toUpperCase();
  const hdrs = {};
  const collectHeaders = (rawHeaders) => {
    if (!rawHeaders) return;
    if (typeof rawHeaders.forEach === 'function') {
      rawHeaders.forEach((v, k) => {
        hdrs[k] = v;
      });
    } else if (Array.isArray(rawHeaders)) {
      for (const [k, v] of rawHeaders) {
        hdrs[k] = v;
      }
    } else if (typeof rawHeaders === 'object') {
      Object.assign(hdrs, rawHeaders);
    }
  };
  if (isReqObj && input.headers) collectHeaders(input.headers);
  if (init?.headers) collectHeaders(init.headers);

  let body = init?.body;
  if (body === undefined && isReqObj && method !== 'GET' && method !== 'HEAD' && input.body !== null && input.body !== undefined) {
    try {
      body = Buffer.from(await input.clone().arrayBuffer());
    } catch (_) {
      body = undefined;
    }
  }
  const redirect = init?.redirect || (isReqObj ? input.redirect : undefined) || 'follow';
  const reqInit = { method, headers: hdrs, redirect };
  if (body !== undefined && method !== 'GET' && method !== 'HEAD') {
    reqInit.body = body;
  }

  const ctrl = new AbortController();
  const tmr = setTimeout(() => ctrl.abort(), 18_000);
  try {
    return await globalThis.fetch(url, { ...reqInit, signal: ctrl.signal });
  } catch (nodeErr) {
    // Fallback allo stack rete Chromium nativo di Electron (proxy di sistema, IPv4/IPv6 happy-eyeballs)
    try {
      const electron = require('electron');
      if (electron?.net && typeof electron.net.fetch === 'function' && (!electron.app || electron.app.isReady())) {
        const ctrl2 = new AbortController();
        const tmr2 = setTimeout(() => ctrl2.abort(), 18_000);
        try {
          return await electron.net.fetch(url, { ...reqInit, signal: ctrl2.signal });
        } finally {
          clearTimeout(tmr2);
        }
      }
    } catch (_) {}
    throw nodeErr;
  } finally {
    clearTimeout(tmr);
  }
}

function loadStore() {
  const base = {
    subscriptions: [],
    playlists: [{ id: 'watch-later', name: 'Guarda più tardi', videos: [], created_at: Date.now() }],
    history: [],
    settings: { ...DEFAULT_SETTINGS },
    auth: {
      authenticated: false,
      credentials: null,
      account_name: '',
      account_handle: '',
      account_avatar: '',
    },
  };
  const storePath = getStorePath();
  try {
    if (fs.existsSync(storePath)) {
      const raw = JSON.parse(fs.readFileSync(storePath, 'utf-8'));
      if (raw && typeof raw === 'object') {
        base.subscriptions = Array.isArray(raw.subscriptions) ? raw.subscriptions : [];
        base.playlists =
          Array.isArray(raw.playlists) && raw.playlists.length > 0 ? raw.playlists : base.playlists;
        base.history = Array.isArray(raw.history) ? raw.history : [];
        base.settings = { ...DEFAULT_SETTINGS, ...(raw.settings || {}) };
        if (raw.auth && typeof raw.auth === 'object') {
          base.auth = { ...base.auth, ...raw.auth };
        }
      }
    }
  } catch (_) {}
  return base;
}

function saveStore(store) {
  try {
    const dataDir = resolveDataDir();
    const storePath = path.join(dataDir, 'youtube_store.json');
    if (!fs.existsSync(dataDir)) {
      fs.mkdirSync(dataDir, { recursive: true });
    }
    const tmp = `${storePath}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(store, null, 2), 'utf-8');
    fs.renameSync(tmp, storePath);
  } catch (_) {}
}

let ytLibCache = null;
let externalYtLoader = null;
function setYoutubeiLoader(loaderFn) {
  externalYtLoader = typeof loaderFn === 'function' ? loaderFn : null;
}

async function loadYoutubeiLib() {
  if (ytLibCache) return ytLibCache;
  try {
    ytLibCache = await import('youtubei.js');
    return ytLibCache;
  } catch (localErr) {
    if (externalYtLoader) {
      ytLibCache = await externalYtLoader();
      return ytLibCache;
    }
    throw localErr;
  }
}

async function applySavedAuth(yt) {
  const store = loadStore();
  const creds = store.auth?.credentials;
  if (!creds || !creds.access_token) return false;
  try {
    yt.session.on('update-credentials', ({ credentials }) => {
      if (!credentials) return;
      const cur = loadStore();
      cur.auth = {
        ...(cur.auth || {}),
        authenticated: true,
        credentials,
      };
      saveStore(cur);
    });
    await yt.session.signIn(creds);
    return true;
  } catch (_) {
    return false;
  }
}

/**
 * Crea/riusa sessione InnerTube seguendo esattamente il pattern FreeTube (`local.js`).
 */
async function getInnertube({ withPlayer = false } = {}) {
  const store = loadStore();
  const profile = getRegionProfile(store.settings?.region);
  const region = profile.region;
  const lang = profile.lang || String(store.settings?.lang || 'it').trim() || 'it';
  const authKey = store.auth?.credentials?.access_token ? 'auth' : 'anon';
  const key = `${lang}:${region}:${authKey}`;

  const createClient = async (retrievePlayer) => {
    const mod = await loadYoutubeiLib();
    ytLibCache = mod;
    const { Innertube, Log, UniversalCache } = mod;
    if (Log && Log.Level) {
      Log.setLevel(Log.Level.NONE);
    }
    const yt = await Innertube.create({
      lang,
      location: region,
      enable_safety_mode: false,
      // Recupera sempre clientVersion e visitorData aggiornati da YouTube (sw.js_data)
      // perché la versione hardcoded in youtubei.js v13 (2025) viene rifiutata da /browse e /search!
      generate_session_locally: false,
      retrieve_innertube_config: true,
      enable_session_cache: false,
      retrieve_player: Boolean(retrievePlayer),
      fetch: scenaFetch,
      cache: retrievePlayer ? new UniversalCache(false) : undefined,
    });
    await applySavedAuth(yt);
    return yt;
  };

  if (withPlayer) {
    const expired = ytPlayerCreatedAt > 0 && Date.now() - ytPlayerCreatedAt > YT_INSTANCE_TTL_MS;
    if (!ytPlayerPromise || ytPlayerKey !== key || expired) {
      ytPlayerKey = key;
      ytPlayerCreatedAt = Date.now();
      ytPlayerPromise = createClient(true).catch((err) => {
        ytPlayerPromise = null;
        ytPlayerCreatedAt = 0;
        throw err;
      });
    }
    try {
      return await ytPlayerPromise;
    } catch (_) {
      // Se Player.create() fallisce (es. modifica YouTube base.js), continua comunque senza player JS
      return getInnertube({ withPlayer: false });
    }
  }

  const expired = ytBrowseCreatedAt > 0 && Date.now() - ytBrowseCreatedAt > YT_INSTANCE_TTL_MS;
  if (!ytBrowsePromise || ytBrowseKey !== key || expired) {
    ytBrowseKey = key;
    ytBrowseCreatedAt = Date.now();
    ytBrowsePromise = createClient(false).catch((err) => {
      ytBrowsePromise = null;
      ytBrowseCreatedAt = 0;
      throw err;
    });
  }
  return ytBrowsePromise;
}

/**
 * Istanza InnerTube ultra-rapida per l'estrazione stream (IOS HLS / TV):
 * non scarica `sw.js_data` né `base.js` (evitando UND_ERR_HEADERS_OVERFLOW e 4-8s di attesa).
 */
async function getFastStreamInnertube() {
  const store = loadStore();
  const profile = getRegionProfile(store.settings?.region);
  const region = profile.region;
  const lang = profile.lang || String(store.settings?.lang || 'it').trim() || 'it';
  const authKey = store.auth?.credentials?.access_token ? 'auth' : 'anon';
  const key = `${lang}:${region}:${authKey}`;
  const expired = ytFastStreamCreatedAt > 0 && Date.now() - ytFastStreamCreatedAt > YT_INSTANCE_TTL_MS;
  if (!ytFastStreamPromise || ytFastStreamKey !== key || expired) {
    ytFastStreamKey = key;
    ytFastStreamCreatedAt = Date.now();
    ytFastStreamPromise = (async () => {
      const mod = await loadYoutubeiLib();
      ytLibCache = mod;
      const { Innertube, Log } = mod;
      if (Log && Log.Level) {
        Log.setLevel(Log.Level.NONE);
      }
      const yt = await Innertube.create({
        lang,
        location: region,
        enable_safety_mode: false,
        generate_session_locally: true,
        retrieve_innertube_config: false,
        enable_session_cache: false,
        retrieve_player: false,
        fetch: scenaFetch,
      });
      await applySavedAuth(yt);
      return yt;
    })().catch((err) => {
      ytFastStreamPromise = null;
      ytFastStreamCreatedAt = 0;
      throw err;
    });
  }
  return ytFastStreamPromise;
}

function readText(node) {
  if (!node) return '';
  if (typeof node === 'string') return node;
  if (typeof node.toString === 'function' && node.text !== undefined) return String(node.text || '');
  if (Array.isArray(node.runs)) return node.runs.map((r) => r.text || '').join('');
  if (typeof node.simpleText === 'string') return node.simpleText;
  if (typeof node.toString === 'function') {
    const s = node.toString();
    return s === '[object Object]' ? '' : s;
  }
  return '';
}

function pickThumbnail(node, videoId) {
  if (!node) return videoId ? `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg` : '';
  const candidates = [
    node?.thumbnails,
    node?.best_thumbnail,
    node?.thumbnail,
    node?.sources,
    node?.image?.sources,
    node?.image?.thumbnails,
    node?.content_image?.image,
    node?.content_image?.primary_thumbnail?.image,
    node?.avatar?.image?.sources,
    node?.avatar?.thumbnails,
    node?.banner?.image?.sources,
    Array.isArray(node) ? node : null,
  ];
  for (const thumbs of candidates) {
    if (Array.isArray(thumbs) && thumbs.length > 0) {
      const valid = thumbs.filter((t) => t && typeof t.url === 'string' && t.url);
      if (valid.length > 0) {
        const sorted = [...valid].sort((a, b) => (b.width || 0) - (a.width || 0));
        const u = sorted[0].url;
        return u.startsWith('//') ? `https:${u}` : u;
      }
    } else if (thumbs && typeof thumbs === 'object' && typeof thumbs.url === 'string' && thumbs.url) {
      return thumbs.url.startsWith('//') ? `https:${thumbs.url}` : thumbs.url;
    }
  }
  return videoId ? `https://i.ytimg.com/vi/${videoId}/hqdefault.jpg` : '';
}

function extractBrowseId(obj) {
  if (!obj || typeof obj !== 'object') return '';
  const direct =
    obj.id ||
    obj.channel_id ||
    obj.browse_id ||
    obj.browseId ||
    obj.endpoint?.payload?.browseId ||
    obj.navigation_endpoint?.payload?.browseId ||
    obj.on_tap?.payload?.browseId ||
    obj.renderer_context?.command_context?.on_tap?.innertube_command?.browseEndpoint?.browseId ||
    obj.renderer_context?.command_context?.on_tap?.payload?.browseId ||
    '';
  if (typeof direct === 'string' && (direct.startsWith('UC') || direct.startsWith('@'))) {
    return direct;
  }
  const url =
    obj.url ||
    obj.endpoint?.metadata?.url ||
    obj.navigation_endpoint?.metadata?.url ||
    obj.canonical_base_url ||
    '';
  if (typeof url === 'string') {
    const mUc = url.match(/\/channel\/(UC[A-Za-z0-9_-]+)/);
    if (mUc) return mUc[1];
    const mHandle = url.match(/\/(@[^/?#]+)/);
    if (mHandle) return mHandle[1];
  }
  return typeof direct === 'string' ? direct : '';
}

function formatDuration(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  if (!s) return '';
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  return `${m}:${String(rem).padStart(2, '0')}`;
}

function normalizeVideo(raw, fallbackAuthor = '', fallbackAuthorId = '', forceShort = false) {
  if (!raw || typeof raw !== 'object') return null;
  const nodeType = String(raw.type || '');
  if (
    nodeType === 'Channel' ||
    nodeType === 'GridChannel' ||
    nodeType === 'CompactChannel' ||
    nodeType === 'Playlist' ||
    nodeType === 'GridPlaylist' ||
    nodeType === 'BackstagePostThread' ||
    nodeType === 'BackstagePost' ||
    nodeType === 'Post'
  ) {
    return null;
  }
  if (nodeType === 'LockupView' && String(raw.content_type || '').toUpperCase() === 'PLAYLIST') {
    return null;
  }

  const id =
    raw.video_id ||
    raw.content_id ||
    (typeof raw.id === 'string' && !raw.id.startsWith('UC') && !raw.id.startsWith('PL') ? raw.id : '') ||
    raw.endpoint?.payload?.videoId ||
    raw.on_tap?.payload?.videoId ||
    raw.on_tap_endpoint?.payload?.videoId ||
    raw.renderer_context?.command_context?.on_tap?.payload?.videoId ||
    raw.renderer_context?.command_context?.on_tap?.innertube_command?.watchEndpoint?.videoId ||
    raw.renderer_context?.command_context?.on_tap?.innertube_command?.reelWatchEndpoint?.videoId ||
    '';
  if (!id || typeof id !== 'string' || id.length < 6 || id.length > 20 || id.startsWith('UC')) return null;

  const title =
    readText(raw.title) ||
    readText(raw.metadata?.title) ||
    readText(raw.overlay_metadata?.primary_text) ||
    readText(raw.headline) ||
    '';
  if (!title) return null;

  // Estrai metadati da LockupView (nuovo formato youtubei.js v11+)
  let lockupAuthor = '';
  let lockupViews = '';
  let lockupPublished = '';
  const metaRows = raw.metadata?.metadata?.metadata_rows;
  if (Array.isArray(metaRows)) {
    const parts = [];
    for (const row of metaRows) {
      for (const mp of row?.metadata_parts || []) {
        const txt = readText(mp?.text || mp);
        if (txt) parts.push(txt);
      }
    }
    if (parts.length > 0 && !fallbackAuthor) {
      // Se il primo pezzo non sembra "visualizzazioni" né una data relativa, è il canale
      if (!/visualizz|view|fa$|ago$|streamed|trasmess/i.test(parts[0])) {
        lockupAuthor = parts[0];
      }
    }
    for (const p of parts) {
      if (/visualizz|view|spettator|watching/i.test(p) && !lockupViews) lockupViews = p;
      else if (/fa$|ago$|giorn|settiman|mes|ann|or[ae]|minut|day|week|month|year|hour/i.test(p) && !lockupPublished)
        lockupPublished = p;
    }
  }

  const author =
    readText(raw.author?.name) ||
    readText(raw.author) ||
    readText(raw.channel?.name) ||
    lockupAuthor ||
    fallbackAuthor ||
    '';

  const authorId =
    extractBrowseId(raw.author) ||
    extractBrowseId(raw.channel) ||
    extractBrowseId(raw.metadata?.image) ||
    extractBrowseId(raw.metadata?.image?.avatar) ||
    fallbackAuthorId ||
    '';

  const durSec = Number(raw.duration?.seconds || raw.length_seconds || 0) || 0;
  let durText = readText(raw.duration?.text) || readText(raw.duration) || formatDuration(durSec);
  if (!durText && Array.isArray(raw.content_image?.overlays)) {
    for (const ov of raw.content_image.overlays) {
      for (const b of ov?.badges || []) {
        const bt = readText(b?.text || b?.label);
        if (bt && /\d:\d\d/.test(bt)) {
          durText = bt;
          break;
        }
      }
    }
  }
  const viewsText =
    readText(raw.short_view_count) ||
    readText(raw.view_count) ||
    readText(raw.overlay_metadata?.secondary_text) ||
    lockupViews ||
    '';
  const publishedText = readText(raw.published) || lockupPublished || '';
  const isLive = Boolean(
    raw.is_live ||
      raw.is_live_content ||
      /dal vivo|live|spettatori/i.test(durText) ||
      (Array.isArray(raw.badges) &&
        raw.badges.some((b) => String(b?.label || b?.text || b || '').toUpperCase().includes('LIVE')))
  );
  const isShort = Boolean(
    forceShort ||
      nodeType === 'ShortsLockupView' ||
      nodeType === 'ReelItem' ||
      String(raw.endpoint?.metadata?.url || raw.on_tap?.metadata?.url || '').includes('/shorts/') ||
      (!isLive && durSec > 0 && durSec <= 62 && title.toLowerCase().includes('#short'))
  );

  return {
    source: 'youtube',
    id,
    title,
    author,
    author_id: authorId,
    thumbnail_url: pickThumbnail(raw, id),
    duration_sec: durSec,
    duration_text: isLive ? 'LIVE' : isShort ? 'SHORT' : durText,
    views_text: viewsText,
    published_text: publishedText,
    is_live: isLive,
    is_short: isShort,
  };
}

function normalizeChannel(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const nodeType = String(raw.type || '');
  const isChannelNode =
    nodeType === 'Channel' ||
    nodeType === 'GridChannel' ||
    nodeType === 'CompactChannel' ||
    (nodeType === 'LockupView' && String(raw.content_type || '').toUpperCase() === 'CHANNEL') ||
    Boolean(raw.subscriber_count || raw.video_count || (typeof raw.id === 'string' && raw.id.startsWith('UC')));
  if (!isChannelNode) return null;

  const id =
    extractBrowseId(raw) ||
    extractBrowseId(raw.author) ||
    '';
  if (!id || typeof id !== 'string') return null;
  const name =
    readText(raw.author?.name) ||
    readText(raw.title) ||
    readText(raw.metadata?.title) ||
    readText(raw.name) ||
    id;
  const avatar = pickThumbnail(raw.author || raw.thumbnails || raw.metadata?.image || raw, '');
  // Come FreeTube local.js: YouTube spesso mette @handle in subscriber_count e gli iscritti reali in video_count
  const rawSubText = readText(raw.subscriber_count) || readText(raw.subscribers) || '';
  const rawVidText = readText(raw.video_count) || '';
  let subs = rawSubText;
  let handle =
    (typeof raw.canonical_base_url === 'string' && raw.canonical_base_url.includes('@')
      ? raw.canonical_base_url.replace(/^\/+/, '')
      : '') ||
    (typeof raw.endpoint?.metadata?.url === 'string' && raw.endpoint.metadata.url.includes('@')
      ? raw.endpoint.metadata.url.replace(/^\/+/, '')
      : '');
  if (rawSubText.startsWith('@')) {
    if (!handle) handle = rawSubText;
    subs = rawVidText || '';
  }
  const desc = readText(raw.description_snippet) || readText(raw.description) || '';
  return {
    id,
    name,
    handle,
    avatar_url: avatar,
    subscribers_text: subs,
    description: desc,
  };
}

function normalizePost(raw, fallbackAuthor = '', fallbackAuthorId = '', fallbackAvatar = '') {
  if (!raw || typeof raw !== 'object') return null;
  const node = raw.post || raw.content?.post || raw.content || raw;
  const nodeType = String(node.type || raw.type || '');
  const looksLikePost =
    nodeType.includes('Post') ||
    Boolean(node.content_text || node.backstage_attachment || node.vote_count || raw.post);
  if (!looksLikePost) return null;
  const id = String(node.id || node.post_id || Math.random().toString(36).slice(2));
  const text = readText(node.content) || readText(node.content_text) || '';
  const author = readText(node.author?.name) || fallbackAuthor || 'Canale';
  const authorId = extractBrowseId(node.author) || fallbackAuthorId || '';
  const avatar = pickThumbnail(node.author, '') || fallbackAvatar || '';
  const published = readText(node.published) || '';
  const likes = readText(node.vote_count) || readText(node.like_count) || '';
  let imageUrl = '';
  const att = node.attachment || node.backstage_attachment;
  if (att) {
    if (Array.isArray(att.images) && att.images[0]) {
      imageUrl = pickThumbnail(att.images[0], '');
    } else if (att.image) {
      imageUrl = pickThumbnail(att.image, '');
    } else if (att.thumbnail || att.thumbnails) {
      imageUrl = pickThumbnail(att, '');
    }
  }
  if (!text && !imageUrl) return null;
  return {
    id,
    author,
    author_id: authorId,
    avatar_url: avatar,
    text,
    published_text: published,
    likes_text: likes,
    image_url: imageUrl,
  };
}

function safeGet(obj, key) {
  if (!obj || typeof obj !== 'object') return undefined;
  try {
    return obj[key];
  } catch (_) {
    return undefined;
  }
}

function walkFeedNodes(root, visitor, maxDepth = 7) {
  const visited = new Set();
  const walk = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > maxDepth || visited.has(node)) return;
    visited.add(node);

    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth);
      return;
    }

    try {
      visitor(node);
    } catch (_) {}

    const childKeys = [
      'results',
      'videos',
      'items',
      'shorts',
      'streams',
      'posts',
      'channels',
      'contents',
      'content',
      'item',
      'cards',
      'current_tab',
      'page_contents',
      'primary_contents',
      'shelves',
      'section_list',
    ];
    for (const k of childKeys) {
      const child = safeGet(node, k);
      if (child && typeof child === 'object') {
        walk(child, depth + 1);
      }
    }
  };
  walk(root, 0);
}

function extractVideosFromFeed(feed, fallbackAuthor = '', fallbackAuthorId = '', forceShort = false) {
  const out = [];
  const seen = new Set();

  walkFeedNodes(feed, (node) => {
    const norm = normalizeVideo(node, fallbackAuthor, fallbackAuthorId, forceShort);
    if (norm && !seen.has(norm.id)) {
      seen.add(norm.id);
      out.push(norm);
    }
  });
  return out;
}

function extractChannelsFromFeed(feed) {
  const out = [];
  const seen = new Set();

  walkFeedNodes(feed, (node) => {
    const ch = normalizeChannel(node);
    if (ch && !seen.has(ch.id)) {
      seen.add(ch.id);
      out.push(ch);
    }
  });
  return out;
}

function extractPostsFromFeed(feed, fallbackAuthor = '', fallbackAuthorId = '', fallbackAvatar = '') {
  const out = [];
  const seen = new Set();

  walkFeedNodes(feed, (node) => {
    const p = normalizePost(node, fallbackAuthor, fallbackAuthorId, fallbackAvatar);
    if (p && !seen.has(p.id)) {
      seen.add(p.id);
      out.push(p);
    }
  });
  return out;
}

function decipherFormatUrl(fmt, player) {
  if (!fmt) return '';
  try {
    if (typeof fmt.decipher === 'function' && player) {
      const dec = fmt.decipher(player);
      if (dec) return dec;
    }
  } catch (_) {}
  return fmt.url || '';
}

/**
 * Estrae video direttamente dal JSON grezzo di YouTube (`/browse`, `/search`) così funziona anche
 * quando YouTube introduce nuovi renderer (es. `lockupViewModel`) non ancora parsati da youtubei.js v13.
 */
function extractVideosFromRawJson(rawRoot, fallbackAuthor = '', fallbackAuthorId = '', forceShort = false) {
  const out = [];
  const seen = new Set();
  const visited = new Set();

  const walkRaw = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
    visited.add(node);

    if (Array.isArray(node)) {
      for (const el of node) walkRaw(el, depth + 1);
      return;
    }

    // 1) videoRenderer / gridVideoRenderer / compactVideoRenderer
    const vr = node.videoRenderer || node.gridVideoRenderer || node.compactVideoRenderer || node.playlistVideoRenderer;
    if (vr && typeof vr === 'object' && typeof vr.videoId === 'string' && vr.videoId.length >= 6 && vr.videoId.length <= 20) {
      const id = vr.videoId;
      const title = readText(vr.title);
      if (title && !seen.has(id)) {
        seen.add(id);
        const author = readText(vr.ownerText) || readText(vr.longBylineText) || readText(vr.shortBylineText) || fallbackAuthor;
        const authorId =
          vr.ownerText?.runs?.[0]?.navigationEndpoint?.browseEndpoint?.browseId ||
          vr.longBylineText?.runs?.[0]?.navigationEndpoint?.browseEndpoint?.browseId ||
          vr.shortBylineText?.runs?.[0]?.navigationEndpoint?.browseEndpoint?.browseId ||
          fallbackAuthorId ||
          '';
        const durText = readText(vr.lengthText) || '';
        const viewsText = readText(vr.shortViewCountText) || readText(vr.viewCountText) || '';
        const publishedText = readText(vr.publishedTimeText) || '';
        const isLive = Boolean(
          /dal vivo|live|spettatori/i.test(durText) ||
            (Array.isArray(vr.badges) &&
              vr.badges.some((b) => String(b?.metadataBadgeRenderer?.label || '').toUpperCase().includes('LIVE')))
        );
        out.push({
          source: 'youtube',
          id,
          title,
          author,
          author_id: authorId,
          thumbnail_url: pickThumbnail(vr.thumbnail, id),
          duration_sec: 0,
          duration_text: isLive ? 'LIVE' : forceShort ? 'SHORT' : durText,
          views_text: viewsText,
          published_text: publishedText,
          is_live: isLive,
          is_short: Boolean(forceShort),
        });
      }
      return;
    }

    // 2) lockupViewModel (formato YouTube 2025/2026)
    const lv = node.lockupViewModel;
    if (lv && typeof lv === 'object' && lv.contentType !== 'LOCKUP_CONTENT_TYPE_PLAYLIST') {
      const id =
        (typeof lv.contentId === 'string' && !lv.contentId.startsWith('PL') && !lv.contentId.startsWith('UC') ? lv.contentId : '') ||
        lv.rendererContext?.commandContext?.onTap?.innertubeCommand?.watchEndpoint?.videoId ||
        '';
      const meta = lv.metadata?.lockupMetadataViewModel;
      const title = readText(meta?.title?.content || meta?.title);
      if (id && id.length >= 6 && id.length <= 20 && title && !seen.has(id)) {
        seen.add(id);
        let author = fallbackAuthor;
        let viewsText = '';
        let publishedText = '';
        const rows = meta?.metadata?.contentMetadataViewModel?.metadataRows || [];
        const parts = [];
        for (const r of rows) {
          for (const mp of r?.metadataParts || []) {
            const txt = readText(mp?.text?.content || mp?.text);
            if (txt) parts.push(txt);
          }
        }
        if (parts.length > 0 && !author && !/visualizz|view|fa$|ago$/i.test(parts[0])) {
          author = parts[0];
        }
        for (const p of parts) {
          if (/visualizz|view|spettator|watching/i.test(p) && !viewsText) viewsText = p;
          else if (/fa$|ago$|giorn|settiman|mes|ann|or[ae]|minut|day|week|month|year|hour/i.test(p) && !publishedText)
            publishedText = p;
        }
        const authorId =
          meta?.image?.decoratedAvatarViewModel?.rendererContext?.commandContext?.onTap?.innertubeCommand?.browseEndpoint?.browseId ||
          fallbackAuthorId ||
          '';
        let durText = '';
        const overlays = lv.contentImage?.thumbnailViewModel?.overlays || [];
        for (const ov of overlays) {
          for (const b of ov?.thumbnailBottomOverlayViewModel?.badges || []) {
            const bt = String(b?.thumbnailBadgeViewModel?.text || '').trim();
            if (bt) {
              durText = bt;
              break;
            }
          }
        }
        const isLive = /dal vivo|live/i.test(durText);
        out.push({
          source: 'youtube',
          id,
          title,
          author,
          author_id: authorId,
          thumbnail_url: pickThumbnail(lv.contentImage?.thumbnailViewModel?.image, id),
          duration_sec: 0,
          duration_text: isLive ? 'LIVE' : forceShort ? 'SHORT' : durText,
          views_text: viewsText,
          published_text: publishedText,
          is_live: isLive,
          is_short: Boolean(forceShort),
        });
      }
      return;
    }

    for (const val of Object.values(node)) {
      if (val && typeof val === 'object') {
        walkRaw(val, depth + 1);
      }
    }
  };

  walkRaw(rawRoot, 0);
  return out;
}

async function getHome(tab = 'videos', _retry = false) {
  try {
    const store = loadStore();
    const profile = getRegionProfile(store.settings?.region);
    const yt = await getInnertube({ withPlayer: false });
    const t = String(tab || 'videos').toLowerCase();

    if (t === 'shorts') {
      const res = await yt.search(profile.shortsQuery, { type: 'video' });
      let vids = extractVideosFromFeed(res, '', '', true);
      if (vids.length === 0) vids = extractVideosFromRawJson(res?.page || res, '', '', true);
      vids = vids.map((v) => ({ ...v, is_short: true }));
      return { ok: true, tab: 'shorts', region: profile.region, videos: vids.slice(0, 36), posts: [] };
    }

    if (t === 'live') {
      const res = await yt.search(profile.liveQuery, { type: 'video', features: ['live'] });
      let vids = extractVideosFromFeed(res);
      if (vids.length === 0) vids = extractVideosFromRawJson(res?.page || res);
      vids = vids.map((v) => ({ ...v, is_live: true, duration_text: 'LIVE' }));
      return { ok: true, tab: 'live', region: profile.region, videos: vids.slice(0, 36), posts: [] };
    }

    if (t === 'posts') {
      return getSubscriptionsFeed('posts');
    }

    let videos = [];

    // 1) FreeTube Trending /browse endpoints (Gaming, Sports, Podcasts — rispettano gl/hl della regione)
    const ftTabs = [
      { browseId: 'UCOpNcN46UbXVtpKMrmU4Abg', params: 'Egh0cmVuZGluZ7gBAJIDAPIGBAoCMgA' },
      { browseId: 'UCEgdi0XIXXZ-qJOFPf4JSKw', params: 'EglzcG9ydHN0YWK4AQCSAwDyBgQKAjIA' },
      { browseId: 'FEpodcasts_destination', params: 'qgcCCAM%3D' },
    ];
    for (const args of ftTabs) {
      if (videos.length >= 24) break;
      try {
        const resp = await yt.actions.execute('/browse', args);
        let found = [];
        if (ytLibCache?.Mixins?.Feed) {
          try {
            const feed = new ytLibCache.Mixins.Feed(yt.actions, resp);
            const rawVids = safeGet(feed, 'videos');
            found = extractVideosFromFeed(Array.isArray(rawVids) ? rawVids : feed);
          } catch (_) {}
        }
        if (found.length === 0 && resp?.data) {
          found = extractVideosFromRawJson(resp.data);
        }
        videos = [...videos, ...found];
      } catch (_) {}
    }

    // 2) HomeFeed (homepage YouTube)
    if (videos.length < 18) {
      try {
        const home = await yt.getHomeFeed();
        let found = extractVideosFromFeed(home);
        if (found.length === 0) found = extractVideosFromRawJson(home?.page || home);
        videos = [...videos, ...found];
      } catch (_) {}
    }

    // 3) yt.getTrending() (se ancora attivo nella regione)
    if (videos.length < 18) {
      try {
        const trending = await yt.getTrending();
        let found = extractVideosFromFeed(trending);
        if (found.length === 0) found = extractVideosFromRawJson(trending?.page || trending);
        videos = [...videos, ...found];
      } catch (_) {}
    }

    // 4) Fallback ricerca tendenze localizzate per la regione scelta (parsed + raw /search JSON)
    if (videos.length < 12) {
      for (const q of profile.trendingQueries) {
        if (videos.length >= 24) break;
        try {
          const res = await yt.search(q, { type: 'video' });
          let found = extractVideosFromFeed(res);
          if (found.length === 0) found = extractVideosFromRawJson(res?.page || res);
          videos = [...videos, ...found];
        } catch (_) {}
        if (videos.length < 12) {
          try {
            const rawSearch = await yt.actions.execute('/search', { query: q });
            if (rawSearch?.data) {
              videos = [...videos, ...extractVideosFromRawJson(rawSearch.data)];
            }
          } catch (_) {}
        }
      }
    }

    const dedup = [];
    const seen = new Set();
    for (const v of videos) {
      if (!seen.has(v.id)) {
        seen.add(v.id);
        dedup.push(v);
      }
    }
    if (dedup.length === 0 && !_retry) {
      resetInnertube();
      return getHome(tab, true);
    }
    return { ok: true, tab: 'videos', region: profile.region, videos: dedup.slice(0, 36), posts: [] };
  } catch (err) {
    if (!_retry) {
      resetInnertube();
      return getHome(tab, true);
    }
    return {
      ok: false,
      error_code: 'YOUTUBE_UNAVAILABLE',
      message: `Impossibile caricare il feed YouTube: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

/**
 * Fallback ricerca tramite YouTube Music InnerTube:
 * YouTube Web blocca ricerche non autenticate contenenti parole volgari/sensibili (es. "cazzo", "minchia")
 * con un wall "Conferma la tua età" (backgroundPromoRenderer), restituendo 0 video.
 * YouTube Music search non applica quel blocco e restituisce i veri video YouTube!
 */
async function searchViaYouTubeMusicFallback(yt, query) {
  const out = [];
  const seen = new Set();
  const calls = [
    yt.music.search(query, { type: 'video' }).catch(() => null),
    yt.music.search(query).catch(() => null),
  ];
  const results = await Promise.all(calls);
  for (const mRes of results) {
    if (!mRes) continue;
    const sections = Array.isArray(mRes.contents) ? mRes.contents : [];
    for (const sec of sections) {
      const items = Array.isArray(sec?.contents) ? sec.contents : [];
      for (const it of items) {
        if (!it || typeof it !== 'object') continue;
        const vid = String(it.id || it.video_id || '').trim();
        // Accetta solo veri YouTube videoId (11 caratteri alfanumerici/-/_), escludendo album MPREb_, canali UC, playlist PL/VL
        if (!/^[A-Za-z0-9_-]{11}$/.test(vid) || seen.has(vid)) continue;
        const title = readText(it.title) || readText(it.name) || '';
        if (!title) continue;
        seen.add(vid);
        const firstAuthor =
          (Array.isArray(it.authors) && it.authors[0]) ||
          (Array.isArray(it.artists) && it.artists[0]) ||
          it.author ||
          null;
        const author = readText(firstAuthor?.name || firstAuthor) || '';
        const authorId = extractBrowseId(firstAuthor) || String(firstAuthor?.channel_id || '');
        const durSec = Number(it.duration?.seconds || 0) || 0;
        const durText = readText(it.duration?.text) || formatDuration(durSec);
        const viewsText = readText(it.views) || readText(it.short_view_count) || '';
        out.push({
          source: 'youtube',
          id: vid,
          title,
          author,
          author_id: authorId,
          thumbnail_url: pickThumbnail(it.thumbnail || it.thumbnails || it, vid),
          duration_sec: durSec,
          duration_text: durText,
          views_text: viewsText,
          published_text: '',
          is_live: false,
          is_short: false,
        });
      }
    }
  }
  return out;
}

async function search(query, tab = 'videos', _retry = false) {
  const q = String(query || '').trim();
  if (!q) return { ok: true, query: '', tab, videos: [], channels: [], posts: [] };
  try {
    const yt = await getInnertube({ withPlayer: false });
    const t = String(tab || 'videos').toLowerCase();
    if (t === 'channels') {
      const res = await yt.search(q, { type: 'channel' });
      const channels = extractChannelsFromFeed(res);
      return { ok: true, query: q, tab: 'channels', videos: [], channels: channels.slice(0, 24), posts: [] };
    }
    if (t === 'live') {
      const res = await yt.search(q, { type: 'video', features: ['live'] });
      let videos = extractVideosFromFeed(res);
      if (videos.length === 0) videos = extractVideosFromRawJson(res?.page || res);
      videos = videos.map((v) => ({ ...v, is_live: true, duration_text: 'LIVE' }));
      return { ok: true, query: q, tab: 'live', videos: videos.slice(0, 36), channels: [], posts: [] };
    }
    if (t === 'shorts') {
      const res = await yt.search(`${q} #shorts`, { type: 'video' });
      let videos = extractVideosFromFeed(res, '', '', true);
      if (videos.length === 0) videos = extractVideosFromRawJson(res?.page || res, '', '', true);
      if (videos.length === 0) {
        videos = await searchViaYouTubeMusicFallback(yt, q);
      }
      videos = videos.map((v) => ({ ...v, is_short: true }));
      return { ok: true, query: q, tab: 'shorts', videos: videos.slice(0, 36), channels: [], posts: [] };
    }
    // Stile FreeTube: cerca sia canali (per nome preciso / handle) che video in parallelo
    const [mixedRes, chanRes] = await Promise.allSettled([
      yt.search(q),
      yt.search(q, { type: 'channel' }),
    ]);
    const mixed = mixedRes.status === 'fulfilled' ? mixedRes.value : null;
    const chanOnly = chanRes.status === 'fulfilled' ? chanRes.value : null;

    let videos = mixed ? extractVideosFromFeed(mixed) : [];
    if (videos.length === 0 && mixed) {
      videos = extractVideosFromRawJson(mixed?.page || mixed);
    }
    // Se YouTube Web ha filtrato i risultati (es. filtro età/parolacce EU per utenti non loggati),
    // usa il fallback YouTube Music InnerTube che restituisce i video senza filtri!
    if (videos.length === 0) {
      videos = await searchViaYouTubeMusicFallback(yt, q);
    }
    const mergedChannels = [];
    const seenCh = new Set();
    for (const src of [mixed, chanOnly]) {
      if (!src) continue;
      for (const ch of extractChannelsFromFeed(src)) {
        if (!seenCh.has(ch.id)) {
          seenCh.add(ch.id);
          mergedChannels.push(ch);
        }
      }
    }
    // Metti in cima eventuali corrispondenze esatte sul nome/handle
    const qNorm = q.toLowerCase().replace(/^@/, '');
    mergedChannels.sort((a, b) => {
      const aName = (a.name || '').toLowerCase();
      const bName = (b.name || '').toLowerCase();
      const aHandle = (a.handle || '').toLowerCase().replace(/^@/, '');
      const bHandle = (b.handle || '').toLowerCase().replace(/^@/, '');
      const aExact = aName === qNorm || aHandle === qNorm ? 2 : aName.includes(qNorm) || aHandle.includes(qNorm) ? 1 : 0;
      const bExact = bName === qNorm || bHandle === qNorm ? 2 : bName.includes(qNorm) || bHandle.includes(qNorm) ? 1 : 0;
      return bExact - aExact;
    });

    return {
      ok: true,
      query: q,
      tab: 'videos',
      videos: videos.slice(0, 36),
      channels: mergedChannels.slice(0, 8),
      posts: [],
    };
  } catch (err) {
    if (!_retry) {
      resetInnertube();
      return search(query, tab, true);
    }
    return {
      ok: false,
      error_code: 'YOUTUBE_SEARCH_ERROR',
      message: `Ricerca YouTube non riuscita: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

async function resolveChannelId(yt, rawIdOrName) {
  let cid = String(rawIdOrName || '').trim();
  if (!cid) return '';

  const mUc = cid.match(/(UC[A-Za-z0-9_-]{20,})/);
  if (mUc) return mUc[1];

  // Risoluzione URL / @handle con fino a 2 redirect (esatto da FreeTube getLocalChannelId)
  if (cid.startsWith('@') || cid.includes('youtube.com/')) {
    let url = cid.startsWith('http')
      ? cid
      : `https://www.youtube.com/${cid.replace(/^\/+/, '')}`;
    for (let i = 0; i < 2; i++) {
      try {
        const ep = await yt.resolveURL(url);
        if (ep?.metadata?.page_type === 'WEB_PAGE_TYPE_CHANNEL' && ep?.payload?.browseId) {
          return ep.payload.browseId;
        }
        if (ep?.payload?.browseId && String(ep.payload.browseId).startsWith('UC')) {
          return ep.payload.browseId;
        }
        if (ep?.metadata?.page_type === 'WEB_PAGE_TYPE_UNKNOWN' && ep?.payload?.url?.startsWith('https://www.youtube.com/')) {
          url = ep.payload.url;
          continue;
        }
        break;
      } catch (_) {
        break;
      }
    }
  }

  // Fallback: cerca il canale per nome preciso / handle
  try {
    const res = await yt.search(cid, { type: 'channel' });
    const list = extractChannelsFromFeed(res);
    const qLow = cid.toLowerCase().replace(/^@/, '');
    const exact = list.find(
      (c) =>
        (c.name || '').toLowerCase() === qLow ||
        (c.handle || '').toLowerCase().replace(/^@/, '') === qLow
    );
    if (exact?.id) return exact.id;
    if (list[0]?.id) return list[0].id;
  } catch (_) {}

  return cid;
}

// Parametri protobuf esatti usati da FreeTube (src/renderer/helpers/api/local.js) per le schede canale
const FREETUBE_CHANNEL_TAB_PARAMS = {
  videos: 'EgZ2aWRlb3PyBgQKAjoA',
  shorts: 'EgZzaG9ydHPyBgUKA5oBAA%3D%3D',
  live: 'EgdzdHJlYW1z8gYECgJ6AA%3D%3D',
  posts: 'EgVwb3N0c_IGBAoCSgA%3D',
};

function parseChannelHeaderInfo(ch, resolvedId) {
  const meta = safeGet(ch, 'metadata') || {};
  const header = safeGet(ch, 'header') || {};
  const pageContent = safeGet(header, 'content') || {};

  let pageHandle = '';
  let pageSubs = '';
  let pageVideoCount = '';
  const metaRows = pageContent?.metadata?.metadata_rows;
  if (Array.isArray(metaRows)) {
    for (const row of metaRows) {
      for (const mp of row?.metadata_parts || []) {
        const txt = readText(mp?.text || mp).trim();
        if (!txt) continue;
        if (txt.startsWith('@') && !pageHandle) pageHandle = txt;
        else if (/iscritt|subscrib/i.test(txt) && !pageSubs) pageSubs = txt;
        else if (/video/i.test(txt) && !pageVideoCount) pageVideoCount = txt;
      }
    }
  }

  let topicDetails = null;
  if (header?.type === 'CarouselHeader' && Array.isArray(header.contents)) {
    topicDetails = header.contents.find((n) => n?.type === 'TopicChannelDetails') || null;
  }

  const name =
    readText(pageContent?.title?.text) ||
    readText(pageContent?.title) ||
    readText(header?.author?.name) ||
    readText(topicDetails?.title) ||
    readText(header?.title) ||
    readText(meta.title) ||
    resolvedId;

  const avatar =
    pickThumbnail(pageContent?.image?.avatar, '') ||
    pickThumbnail(pageContent?.image, '') ||
    pickThumbnail(header?.author, '') ||
    pickThumbnail(topicDetails?.avatar, '') ||
    pickThumbnail(meta.avatar || meta.thumbnail, '');

  const banner =
    pickThumbnail(pageContent?.banner, '') ||
    pickThumbnail(header?.banner, '') ||
    pickThumbnail(meta.banner, '');

  const description =
    readText(meta.description) ||
    readText(pageContent?.description?.description) ||
    readText(pageContent?.description) ||
    '';

  const subscribersText =
    readText(header?.subscribers) ||
    readText(topicDetails?.subtitle) ||
    pageSubs ||
    '';

  const handle =
    pageHandle ||
    (typeof meta.vanity_channel_url === 'string' && meta.vanity_channel_url.includes('@')
      ? meta.vanity_channel_url.slice(meta.vanity_channel_url.indexOf('@'))
      : '');

  return {
    id: meta.external_id || header?.author?.id || resolvedId,
    name,
    handle,
    description,
    avatar_url: avatar,
    banner_url: banner,
    subscribers_text: subscribersText,
    video_count_text: pageVideoCount,
  };
}

async function fetchChannelTabViaBrowse(yt, cid, tabKey) {
  const params = FREETUBE_CHANNEL_TAB_PARAMS[tabKey];
  if (!params || !ytLibCache?.YT?.Channel) return null;
  const resp = await yt.actions.execute('/browse', { browseId: cid, params });
  return new ytLibCache.YT.Channel(yt.actions, resp);
}

async function getChannel(channelId, tab = 'videos', _retry = false) {
  const rawCid = String(channelId || '').trim();
  if (!rawCid) {
    return { ok: false, error_code: 'BAD_REQUEST', message: 'ID canale YouTube mancante.', retryable: false };
  }
  try {
    const yt = await getInnertube({ withPlayer: false });
    const cid = await resolveChannelId(yt, rawCid);
    const t = String(tab || 'videos').toLowerCase();

    // 1) Carica direttamente la scheda richiesta via /browse + protobuf FreeTube (1 sola chiamata!)
    let tabCh = null;
    try {
      tabCh = await fetchChannelTabViaBrowse(yt, cid, t);
    } catch (_) {
      tabCh = null;
    }
    if (!tabCh) {
      tabCh = await yt.getChannel(cid);
    }

    const info = parseChannelHeaderInfo(tabCh, cid);
    let videos = [];
    let posts = [];

    if (t === 'shorts') {
      const rawVids = safeGet(tabCh, 'videos');
      if (Array.isArray(rawVids) && rawVids.length > 0) {
        videos = extractVideosFromFeed(rawVids, info.name, info.id, true);
      } else {
        videos = extractVideosFromFeed(tabCh, info.name, info.id, true);
      }
      if (videos.length === 0) {
        try {
          const sh = await tabCh.getShorts();
          videos = extractVideosFromFeed(sh, info.name, info.id, true);
        } catch (_) {}
      }
      videos = videos.map((v) => ({ ...v, is_short: true, duration_text: 'SHORT' }));
    } else if (t === 'live') {
      // Workaround FreeTube: YouTube a volte restituisce 0 video nella 1a risposta /streams ma ha has_continuation
      let curLive = tabCh;
      let rawVids = safeGet(curLive, 'videos');
      let guard = 0;
      while (Array.isArray(rawVids) && rawVids.length === 0 && safeGet(curLive, 'has_continuation') && guard < 3) {
        guard += 1;
        try {
          curLive = await curLive.getContinuation();
          rawVids = safeGet(curLive, 'videos');
        } catch (_) {
          break;
        }
      }
      if (Array.isArray(rawVids) && rawVids.length > 0) {
        videos = extractVideosFromFeed(rawVids, info.name, info.id, false);
      } else {
        videos = extractVideosFromFeed(curLive, info.name, info.id, false);
      }
      if (videos.length === 0) {
        try {
          const lv = await tabCh.getLiveStreams();
          videos = extractVideosFromFeed(lv, info.name, info.id, false);
        } catch (_) {}
      }
    } else if (t === 'posts') {
      const rawPosts = safeGet(tabCh, 'posts');
      if (Array.isArray(rawPosts) && rawPosts.length > 0) {
        posts = extractPostsFromFeed(rawPosts, info.name, info.id, info.avatar_url);
      } else {
        posts = extractPostsFromFeed(tabCh, info.name, info.id, info.avatar_url);
      }
      if (posts.length === 0) {
        try {
          const comm = await tabCh.getCommunity();
          posts = extractPostsFromFeed(comm, info.name, info.id, info.avatar_url);
        } catch (_) {}
      }
    } else {
      const rawVids = safeGet(tabCh, 'videos');
      if (Array.isArray(rawVids) && rawVids.length > 0) {
        videos = extractVideosFromFeed(rawVids, info.name, info.id, false);
      } else {
        videos = extractVideosFromFeed(tabCh, info.name, info.id, false);
      }
      if (videos.length === 0) {
        try {
          const vd = await tabCh.getVideos();
          videos = extractVideosFromFeed(vd, info.name, info.id, false);
        } catch (_) {}
      }
      if (videos.length === 0) {
        try {
          const hm = await tabCh.getHome();
          videos = extractVideosFromFeed(hm, info.name, info.id, false);
        } catch (_) {}
      }
      if (videos.length === 0 && info.name && info.name !== info.id) {
        try {
          const s = await yt.search(info.name, { type: 'video' });
          const all = extractVideosFromFeed(s);
          const own = all.filter(
            (v) =>
              v.author_id === info.id ||
              (v.author || '').toLowerCase() === info.name.toLowerCase()
          );
          videos = own.length > 0 ? own : all.slice(0, 12);
        } catch (_) {}
      }
    }

    return {
      ok: true,
      tab: t,
      channel: info,
      videos: videos.slice(0, 60),
      posts: posts.slice(0, 30),
    };
  } catch (err) {
    if (!_retry) {
      resetInnertube();
      return getChannel(channelId, tab, true);
    }
    return {
      ok: false,
      error_code: 'YOUTUBE_CHANNEL_ERROR',
      message: `Impossibile caricare il canale YouTube: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

/**
 * Converte la data relativa di YouTube ("2 ore fa", "3 days ago", "1 settimana fa", "Trasmesso 5 ore fa", ecc.)
 * in secondi approssimativi trascorsi dalla pubblicazione, per fare il merge cronologico di tutti i creator.
 */
function parsePublishedAgeSec(publishedText, isLive = false) {
  if (isLive) return 0;
  const raw = String(publishedText || '').trim().toLowerCase();
  if (!raw) return Number.MAX_SAFE_INTEGER;
  if (/^(in diretta|dal vivo|live now|adesso|just now|ora)$/i.test(raw) || (/watching|spettatori|in diretta|dal vivo/.test(raw) && !/\bfa\b|\bago\b/.test(raw))) {
    return 0;
  }
  if (/\b(ieri|yesterday|gestern|hier|ayer)\b/.test(raw)) {
    return 86400;
  }
  const numMatch = raw.match(/(\d+(?:[.,]\d+)?)/);
  let amount = numMatch ? parseFloat(numMatch[1].replace(',', '.')) : NaN;
  if (!Number.isFinite(amount)) {
    if (/\b(un['’]?|una|uno|a|an|ein(?:e|er|em)?|une)\b/.test(raw)) {
      amount = 1;
    } else {
      return Number.MAX_SAFE_INTEGER;
    }
  }
  if (/second|sec\b|sekund|segund|秒/.test(raw)) return Math.round(amount);
  if (/minut|min\b|分/.test(raw)) return Math.round(amount * 60);
  if (/or[ae]\b|hour|hr\b|stund|heur|hora|時間/.test(raw)) return Math.round(amount * 3600);
  if (/giorn|day|tag|jour|día|dia|日/.test(raw)) return Math.round(amount * 86400);
  if (/settiman|week|woch|semain|seman|週/.test(raw)) return Math.round(amount * 604800);
  if (/mes[ei]\b|month|monat|mois|ヶ月|か月|月/.test(raw)) return Math.round(amount * 2592000);
  if (/ann[oi]\b|year|jahr|año|ano|年|\ban[s]?\b/.test(raw)) return Math.round(amount * 31536000);
  return Number.MAX_SAFE_INTEGER;
}

async function getSubscriptionsFeed(tab = 'videos', force = false) {
  const store = loadStore();
  const subs = store.subscriptions || [];
  const t = String(tab || 'videos').toLowerCase();
  if (subs.length === 0) {
    return { ok: true, tab: t, subscriptions_count: 0, videos: [], posts: [] };
  }

  const cacheKey = `${t}:${store.settings?.region || 'IT'}:${subs.map((s) => s.id).join(',')}`;
  const cached = subFeedCache.get(cacheKey);
  if (!force && cached && Date.now() - cached.ts < 240_000) {
    return cached.data;
  }

  // Carica fino a 24 canali in parallelo a batch di 6 e unisce cronologicamente (merge per data di uscita)
  const batchSubs = subs.slice(0, 24);
  const allVideos = [];
  const allPosts = [];
  const seenV = new Set();
  const seenP = new Set();

  for (let i = 0; i < batchSubs.length; i += 6) {
    const chunk = batchSubs.slice(i, i + 6);
    const results = await Promise.all(
      chunk.map((sub) =>
        getChannel(sub.id, t).catch(() => ({ ok: false, videos: [], posts: [] }))
      )
    );
    for (const r of results) {
      if (!r || !r.ok) continue;
      const chVids = (r.videos || []).slice(0, 8);
      chVids.forEach((v, idx) => {
        if (!seenV.has(v.id)) {
          seenV.add(v.id);
          allVideos.push({
            video: v,
            ageSec: parsePublishedAgeSec(v.published_text, v.is_live),
            rankInChannel: idx,
          });
        }
      });
      const chPosts = (r.posts || []).slice(0, 5);
      chPosts.forEach((p, idx) => {
        if (!seenP.has(p.id)) {
          seenP.add(p.id);
          allPosts.push({
            post: p,
            ageSec: parsePublishedAgeSec(p.published_text, false),
            rankInChannel: idx,
          });
        }
      });
    }
  }

  // Merge cronologico: dal più recente al più vecchio (a parità di data, alterna i creator con rankInChannel)
  allVideos.sort((a, b) => {
    if (a.ageSec !== b.ageSec) return a.ageSec - b.ageSec;
    return a.rankInChannel - b.rankInChannel;
  });
  allPosts.sort((a, b) => {
    if (a.ageSec !== b.ageSec) return a.ageSec - b.ageSec;
    return a.rankInChannel - b.rankInChannel;
  });

  const payload = {
    ok: true,
    tab: t,
    subscriptions_count: subs.length,
    videos: allVideos.map((x) => x.video).slice(0, 80),
    posts: allPosts.map((x) => x.post).slice(0, 50),
  };
  subFeedCache.set(cacheKey, { ts: Date.now(), data: payload });
  return payload;
}

// --- Gestione FreeTube Store (Iscrizioni, Playlist, Cronologia, Impostazioni, Importazione FreeTube) ---

function getState() {
  const store = loadStore();
  return {
    ok: true,
    subscriptions: store.subscriptions,
    playlists: store.playlists,
    history: store.history,
    settings: store.settings,
    auth: {
      authenticated: Boolean(store.auth?.credentials?.access_token),
      account_name: String(store.auth?.account_name || ''),
      account_handle: String(store.auth?.account_handle || ''),
      account_avatar: String(store.auth?.account_avatar || ''),
    },
  };
}

function getAuthStatus() {
  const store = loadStore();
  return {
    ok: true,
    authenticated: Boolean(store.auth?.credentials?.access_token),
    account_name: String(store.auth?.account_name || ''),
    account_handle: String(store.auth?.account_handle || ''),
    account_avatar: String(store.auth?.account_avatar || ''),
  };
}

async function startDeviceAuth() {
  try {
    const mod = await loadYoutubeiLib();
    ytLibCache = mod;
    const { Innertube, Log } = mod;
    if (Log && Log.Level) {
      Log.setLevel(Log.Level.NONE);
    }
    const store = loadStore();
    const profile = getRegionProfile(store.settings?.region);
    const yt = await Innertube.create({
      lang: profile.lang,
      location: profile.region,
      enable_safety_mode: false,
      generate_session_locally: true,
      retrieve_innertube_config: false,
      enable_session_cache: false,
      retrieve_player: false,
      fetch: scenaFetch,
    });

    const flowState = {
      status: 'pending',
      user_code: '',
      verification_url: 'https://www.google.com/device',
      expires_at: Date.now() + 15 * 60 * 1000,
      interval: 5,
      error: '',
      yt,
    };
    pendingAuthFlow = flowState;

    const pendingData = await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        reject(new Error('Timeout generazione codice dispositivo YouTube.'));
      }, 15_000);

      yt.session.once('auth-pending', (data) => {
        clearTimeout(timeout);
        flowState.user_code = String(data?.user_code || '');
        flowState.verification_url = String(data?.verification_url || 'https://www.google.com/device');
        flowState.interval = Number(data?.interval || 5) || 5;
        flowState.expires_at = Date.now() + (Number(data?.expires_in || 900) * 1000);
        resolve(data);
      });

      yt.session.once('auth-error', (err) => {
        clearTimeout(timeout);
        flowState.status = 'error';
        flowState.error = err?.message || String(err);
        reject(err);
      });

      yt.session.once('auth', async ({ credentials }) => {
        try {
          let accountName = 'Account YouTube';
          let accountHandle = '';
          let accountAvatar = '';
          try {
            const acc = await yt.account.getInfo();
            const first = acc?.contents?.contents?.[0] || acc?.contents?.[0] || acc;
            accountName =
              readText(first?.account_name) ||
              readText(first?.name) ||
              readText(acc?.account_name) ||
              accountName;
            accountHandle = readText(first?.channel_handle) || readText(first?.handle) || '';
            accountAvatar = pickThumbnail(first?.account_photo || first?.avatar || first, '');
          } catch (_) {}

          const cur = loadStore();
          cur.auth = {
            authenticated: true,
            credentials,
            account_name: accountName,
            account_handle: accountHandle,
            account_avatar: accountAvatar,
          };
          saveStore(cur);
          resetInnertube();
          flowState.status = 'authorized';
        } catch (saveErr) {
          flowState.status = 'error';
          flowState.error = saveErr?.message || String(saveErr);
        }
      });

      yt.session.on('update-credentials', ({ credentials }) => {
        if (!credentials) return;
        const cur = loadStore();
        cur.auth = { ...(cur.auth || {}), authenticated: true, credentials };
        saveStore(cur);
      });

      yt.session.signIn().catch((err) => {
        clearTimeout(timeout);
        flowState.status = 'error';
        flowState.error = err?.message || String(err);
        reject(err);
      });
    });

    return {
      ok: true,
      user_code: String(pendingData?.user_code || flowState.user_code),
      verification_url: String(pendingData?.verification_url || 'https://www.google.com/device'),
      expires_in: Number(pendingData?.expires_in || 900),
      interval: Number(pendingData?.interval || 5),
    };
  } catch (err) {
    pendingAuthFlow = null;
    return {
      ok: false,
      error_code: 'YOUTUBE_AUTH_START_FAILED',
      message: `Impossibile avviare il login YouTube con codice: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

function pollDeviceAuth() {
  if (!pendingAuthFlow) {
    const st = getAuthStatus();
    return { ok: true, status: st.authenticated ? 'authorized' : 'idle', ...st };
  }
  if (pendingAuthFlow.status === 'authorized') {
    pendingAuthFlow = null;
    const st = getAuthStatus();
    return { ok: true, status: 'authorized', ...st };
  }
  if (pendingAuthFlow.status === 'error') {
    const msg = pendingAuthFlow.error || 'Errore autenticazione YouTube.';
    pendingAuthFlow = null;
    return { ok: true, status: 'error', message: msg, authenticated: false };
  }
  if (Date.now() > pendingAuthFlow.expires_at) {
    pendingAuthFlow = null;
    return { ok: true, status: 'expired', message: 'Codice scaduto.', authenticated: false };
  }
  return { ok: true, status: 'pending', authenticated: false };
}

function logoutAuth() {
  pendingAuthFlow = null;
  const store = loadStore();
  store.auth = {
    authenticated: false,
    credentials: null,
    account_name: '',
    account_handle: '',
    account_avatar: '',
  };
  saveStore(store);
  resetInnertube();
  return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
}

function toggleSubscription(channel) {
  const store = loadStore();
  const cid = String(channel?.id || '').trim();
  if (!cid) return { ok: false, error_code: 'BAD_REQUEST', message: 'ID canale mancante.', retryable: false };
  const idx = store.subscriptions.findIndex((s) => s.id === cid);
  let subscribed = false;
  if (idx >= 0) {
    store.subscriptions.splice(idx, 1);
  } else {
    store.subscriptions.unshift({
      id: cid,
      name: String(channel.name || cid),
      avatar_url: String(channel.avatar_url || ''),
      added_at: Date.now(),
    });
    subscribed = true;
  }
  subFeedCache.clear();
  saveStore(store);
  return { ok: true, subscribed, subscriptions: store.subscriptions };
}

function createPlaylist(name) {
  const clean = String(name || '').trim().slice(0, 64);
  if (!clean) return { ok: false, error_code: 'BAD_REQUEST', message: 'Nome playlist mancante.', retryable: false };
  const store = loadStore();
  const pl = { id: `pl_${Date.now().toString(36)}`, name: clean, videos: [], created_at: Date.now() };
  store.playlists.push(pl);
  saveStore(store);
  return { ok: true, playlist: pl, playlists: store.playlists };
}

function deletePlaylist(playlistId) {
  const store = loadStore();
  store.playlists = store.playlists.filter((p) => p.id !== playlistId);
  if (store.playlists.length === 0) {
    store.playlists.push({ id: 'watch-later', name: 'Guarda più tardi', videos: [], created_at: Date.now() });
  }
  saveStore(store);
  return { ok: true, playlists: store.playlists };
}

function togglePlaylistVideo(playlistId, video) {
  const store = loadStore();
  const pl = store.playlists.find((p) => p.id === playlistId) || store.playlists[0];
  if (!pl || !video?.id) return { ok: false, error_code: 'BAD_REQUEST', message: 'Playlist o video non valido.', retryable: false };
  const idx = pl.videos.findIndex((v) => v.id === video.id);
  let added = false;
  if (idx >= 0) {
    pl.videos.splice(idx, 1);
  } else {
    pl.videos.unshift(video);
    added = true;
  }
  saveStore(store);
  return { ok: true, added, playlists: store.playlists };
}

function recordHistory(video) {
  const store = loadStore();
  if (!store.settings?.rememberHistory || !video?.id) {
    return { ok: true, history: store.history };
  }
  store.history = store.history.filter((h) => h.id !== video.id);
  store.history.unshift({
    ...video,
    source: 'youtube',
    watched_at: Date.now(),
  });
  if (store.history.length > 200) {
    store.history = store.history.slice(0, 200);
  }
  saveStore(store);
  return { ok: true, history: store.history };
}

function clearHistory(videoId = '') {
  const store = loadStore();
  if (videoId) {
    store.history = store.history.filter((h) => h.id !== videoId);
  } else {
    store.history = [];
  }
  saveStore(store);
  return { ok: true, history: store.history };
}

function updateSettings(patch) {
  const store = loadStore();
  const prevRegion = store.settings?.region;
  const prevLang = store.settings?.lang;
  const nextPatch = { ...(patch || {}) };
  if (nextPatch.region && !nextPatch.lang) {
    nextPatch.lang = getRegionProfile(nextPatch.region).lang;
  }
  store.settings = { ...DEFAULT_SETTINGS, ...store.settings, ...nextPatch };
  saveStore(store);
  if (store.settings.region !== prevRegion || store.settings.lang !== prevLang) {
    resetInnertube();
    subFeedCache.clear();
  }
  return { ok: true, settings: store.settings };
}

function _readNedbLines(filePath) {
  if (!fs.existsSync(filePath)) return [];
  const raw = fs.readFileSync(filePath, 'utf-8');
  const rows = [];
  for (const line of raw.split(/\r?\n/)) {
    const t = line.trim();
    if (!t) continue;
    try {
      rows.push(JSON.parse(t));
    } catch (_) {}
  }
  return rows;
}

function importFromFreeTube() {
  try {
    const appData = process.env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming');
    const ftDir = path.join(appData, 'FreeTube');
    if (!fs.existsSync(ftDir)) {
      return {
        ok: false,
        error_code: 'FREETUBE_NOT_FOUND',
        message: `Cartella FreeTube non trovata in ${ftDir}.`,
        retryable: false,
      };
    }

    const store = loadStore();
    let importedSubs = 0;
    let importedPlaylists = 0;
    let importedHistory = 0;

    // 1) profiles.db -> iscrizioni
    const profiles = _readNedbLines(path.join(ftDir, 'profiles.db'));
    const existingSubIds = new Set(store.subscriptions.map((s) => s.id));
    for (const prof of profiles) {
      for (const sub of prof?.subscriptions || []) {
        const cid = String(sub.id || sub.channelId || '').trim();
        if (!cid || existingSubIds.has(cid)) continue;
        existingSubIds.add(cid);
        store.subscriptions.push({
          id: cid,
          name: String(sub.name || cid),
          avatar_url: String(sub.thumbnail || ''),
          added_at: Date.now(),
        });
        importedSubs += 1;
      }
    }

    // 2) playlists.db -> playlist
    const ftPlaylists = _readNedbLines(path.join(ftDir, 'playlists.db'));
    const existingPlNames = new Set(store.playlists.map((p) => p.name.toLowerCase()));
    for (const pl of ftPlaylists) {
      const pname = String(pl.playlistName || pl.name || '').trim();
      if (!pname || existingPlNames.has(pname.toLowerCase())) continue;
      existingPlNames.add(pname.toLowerCase());
      const vids = (pl.videos || [])
        .map((v) => ({
          source: 'youtube',
          id: String(v.videoId || v.id || ''),
          title: String(v.title || v.videoId || ''),
          author: String(v.author || ''),
          author_id: String(v.authorId || ''),
          thumbnail_url: v.videoId ? `https://i.ytimg.com/vi/${v.videoId}/hqdefault.jpg` : '',
          duration_sec: Number(v.lengthSeconds || 0) || 0,
          duration_text: formatDuration(v.lengthSeconds || 0),
          views_text: '',
          published_text: '',
          is_live: false,
        }))
        .filter((v) => v.id);
      store.playlists.push({
        id: `ft_${Date.now().toString(36)}_${importedPlaylists}`,
        name: pname,
        videos: vids,
        created_at: Date.now(),
      });
      importedPlaylists += 1;
    }

    // 3) history.db -> cronologia
    const ftHist = _readNedbLines(path.join(ftDir, 'history.db'));
    const existingHistIds = new Set(store.history.map((h) => h.id));
    ftHist.sort((a, b) => Number(b.timeWatched || 0) - Number(a.timeWatched || 0));
    for (const h of ftHist.slice(0, 80)) {
      const vid = String(h.videoId || h.id || '').trim();
      if (!vid || existingHistIds.has(vid)) continue;
      existingHistIds.add(vid);
      store.history.push({
        source: 'youtube',
        id: vid,
        title: String(h.title || vid),
        author: String(h.author || ''),
        author_id: String(h.authorId || ''),
        thumbnail_url: `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
        duration_sec: Number(h.lengthSeconds || 0) || 0,
        duration_text: formatDuration(h.lengthSeconds || 0),
        views_text: '',
        published_text: '',
        is_live: false,
        watched_at: Number(h.timeWatched || Date.now()),
        progress_sec: Number(h.watchProgress || 0) || 0,
      });
      importedHistory += 1;
    }

    subFeedCache.clear();
    saveStore(store);
    return {
      ok: true,
      imported: {
        subscriptions: importedSubs,
        playlists: importedPlaylists,
        history: importedHistory,
      },
      ...store,
    };
  } catch (err) {
    return {
      ok: false,
      error_code: 'FREETUBE_IMPORT_ERROR',
      message: `Errore importazione FreeTube: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

async function getVideoStream(videoId, _retry = false) {
  const vid = String(videoId || '').trim();
  if (!vid) {
    return { ok: false, error_code: 'BAD_REQUEST', message: 'ID video YouTube mancante.', retryable: false };
  }

  try {
    const store = loadStore();
    const isAuth = Boolean(store.auth?.credentials?.access_token);
    const prefQ = String(store.settings?.defaultQuality || '1080');
    let yt = null;
    let info = null;

    // 1) Percorso rapido (~300ms): se autenticato usa TV prima (supporta OAuth e sblocca video +18!), altrimenti IOS HLS -> TV
    const fastClients = isAuth ? ['TV', 'IOS'] : ['IOS', 'TV'];
    if (!store.settings?.useEmbedFallback) {
      try {
        const fastYt = await getFastStreamInnertube();
        for (const fastClient of fastClients) {
          try {
            const candidate = await fastYt.getBasicInfo(vid, fastClient);
            const sd = candidate?.streaming_data;
            const hasPlayableHls = Boolean(sd?.hls_manifest_url);
            const hasDirectFmt =
              (Array.isArray(sd?.formats) && sd.formats.some((f) => f && f.url)) ||
              (Array.isArray(sd?.adaptive_formats) && sd.adaptive_formats.some((f) => f && f.url));
            if (hasPlayableHls || hasDirectFmt) {
              info = candidate;
              yt = fastYt;
              break;
            }
            if (!info && (candidate?.basic_info?.title || candidate?.playability_status)) {
              info = candidate;
              yt = fastYt;
            }
          } catch (_) {
            continue;
          }
        }
      } catch (_) {
        // Procedi al percorso completo con player JS
      }
    }

    // 2) Fallback completo InnerTube (solo se il percorso rapido non ha trovato HLS/URL diretti)
    const hasFastStream = Boolean(
      info?.streaming_data?.hls_manifest_url ||
        (Array.isArray(info?.streaming_data?.formats) && info.streaming_data.formats.some((f) => f && f.url)) ||
        (Array.isArray(info?.streaming_data?.adaptive_formats) && info.streaming_data.adaptive_formats.some((f) => f && f.url))
    );
    if (!hasFastStream) {
      try {
        const fullYt = await getInnertube({ withPlayer: !store.settings?.useEmbedFallback });
        yt = fullYt;
        const fullClients = isAuth ? ['TV', 'IOS', 'ANDROID', 'WEB', 'MWEB'] : ['IOS', 'ANDROID', 'WEB', 'MWEB'];
        for (const client of fullClients) {
          try {
            const candidate = await fullYt.getBasicInfo(vid, client);
            const sd = candidate?.streaming_data;
            if (
              sd &&
              (sd.hls_manifest_url ||
                (Array.isArray(sd.formats) && sd.formats.length > 0) ||
                (Array.isArray(sd.adaptive_formats) && sd.adaptive_formats.length > 0))
            ) {
              info = candidate;
              break;
            }
            if (!info) info = candidate;
          } catch (_) {
            continue;
          }
        }
      } catch (_) {
        // Se fallisce tutto ma abbiamo almeno metadata o vid, usiamo embed fallback
      }
    }

    if (!info) {
      const embedUrl = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(vid)}?autoplay=${store.settings?.autoplay ? 1 : 0}&rel=0`;
      return {
        ok: true,
        source: 'youtube',
        video_id: vid,
        title: vid,
        author: '',
        channel_id: '',
        description: '',
        duration_sec: 0,
        view_count: 0,
        is_live: false,
        thumbnail_url: `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
        stream_type: 'embed',
        fallback_reason: 'Fallback embed diretto (InnerTube non disponibile)',
        playback_url: embedUrl,
        embed_url: embedUrl,
        audio_url: '',
        qualities: [],
      };
    }

    const bi = info.basic_info || {};
    const sd = info.streaming_data || {};
    const player = yt?.session?.player;
    const qualities = [];

    let streamType = 'mp4';
    let playbackUrl = '';

    const progFormats = Array.isArray(sd.formats) ? sd.formats : [];
    const sortedProg = [...progFormats]
      .filter((f) => f && f.has_video && f.has_audio)
      .sort((a, b) => (b.height || 0) - (a.height || 0));

    for (const fmt of sortedProg) {
      const url = decipherFormatUrl(fmt, player);
      if (url) {
        qualities.push({
          label: fmt.quality_label || `${fmt.height || 360}p`,
          url,
          mime_type: fmt.mime_type || 'video/mp4',
        });
      }
    }

    if (sd.hls_manifest_url) {
      streamType = 'hls';
      playbackUrl = sd.hls_manifest_url;
    }

    let audioUrl = '';
    if (!playbackUrl && Array.isArray(sd.adaptive_formats) && sd.adaptive_formats.length > 0) {
      const resolvedAdaptive = sd.adaptive_formats
        .map((f) => ({ fmt: f, url: decipherFormatUrl(f, player), mime: String(f?.mime_type || '').toLowerCase() }))
        .filter((x) => Boolean(x.url));

      const h264Videos = resolvedAdaptive
        .filter((x) => x.fmt.has_video && !x.fmt.has_audio && x.mime.includes('video/mp4') && x.mime.includes('avc1'))
        .sort((a, b) => (b.fmt.height || 0) - (a.fmt.height || 0));

      const vp9Videos = resolvedAdaptive
        .filter((x) => x.fmt.has_video && !x.fmt.has_audio && x.mime.includes('vp9'))
        .sort((a, b) => (b.fmt.height || 0) - (a.fmt.height || 0));

      const fallbackVideos = resolvedAdaptive
        .filter((x) => x.fmt.has_video && !x.fmt.has_audio)
        .sort((a, b) => (b.fmt.height || 0) - (a.fmt.height || 0));

      const chosenVideos = h264Videos.length > 0 ? h264Videos : vp9Videos.length > 0 ? vp9Videos : fallbackVideos;

      const aacAudios = resolvedAdaptive
        .filter((x) => x.fmt.has_audio && !x.fmt.has_video && x.mime.includes('audio/mp4'))
        .sort((a, b) => (b.fmt.bitrate || 0) - (a.fmt.bitrate || 0));
      const anyAudios =
        aacAudios.length > 0
          ? aacAudios
          : resolvedAdaptive
              .filter((x) => x.fmt.has_audio && !x.fmt.has_video)
              .sort((a, b) => (b.fmt.bitrate || 0) - (a.fmt.bitrate || 0));

      if (chosenVideos.length > 0 && anyAudios.length > 0) {
        const splitQualities = [];
        for (const item of chosenVideos) {
          const lbl = item.fmt.quality_label || `${item.fmt.height || 720}p`;
          if (!splitQualities.some((q) => q.label === lbl)) {
            splitQualities.push({
              label: lbl,
              url: item.url,
              mime_type: item.fmt.mime_type || 'video/mp4',
            });
          }
        }
        const preferred =
          splitQualities.find((q) => q.label.startsWith(prefQ)) ||
          splitQualities.find((q) => q.label.startsWith('1080')) ||
          splitQualities.find((q) => q.label.startsWith('720')) ||
          splitQualities[0];
        streamType = 'split';
        playbackUrl = preferred.url;
        audioUrl = anyAudios[0].url;
        qualities.splice(0, qualities.length, ...splitQualities);
      }
    }

    if (!playbackUrl && qualities.length > 0) {
      streamType = 'mp4';
      playbackUrl = qualities[0].url;
    }

    const embedUrl = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(vid)}?autoplay=${store.settings?.autoplay ? 1 : 0}&rel=0`;

    // Registra automaticamente nella cronologia FreeTube locale
    recordHistory({
      id: vid,
      title: bi.title || vid,
      author: bi.author || '',
      author_id: bi.channel_id || '',
      thumbnail_url: pickThumbnail(bi, vid),
      duration_sec: Number(bi.duration || 0) || 0,
      duration_text: bi.is_live ? 'LIVE' : formatDuration(bi.duration || 0),
      views_text: bi.view_count ? `${Number(bi.view_count).toLocaleString('it-IT')} vis.` : '',
      published_text: '',
      is_live: Boolean(bi.is_live),
    });

    const playabilityStatus = String(info?.playability_status?.status || '').toUpperCase();
    const playabilityReason = String(info?.playability_status?.reason || '');
    const isAgeRestricted = Boolean(
      playabilityStatus === 'LOGIN_REQUIRED' ||
        playabilityStatus === 'AGE_CHECK_REQUIRED' ||
        /age|età|18|inappropriate|inappropriat|accedi per confermare|sign in to confirm/i.test(playabilityReason)
    );

    if (!playbackUrl || store.settings?.useEmbedFallback) {
      const reason = store.settings?.useEmbedFallback
        ? 'Preferenza utente (useEmbedFallback attivo)'
        : isAgeRestricted
          ? 'Video con limiti di età (+18): accedi con il codice YouTube per sbloccarlo'
          : 'Nessun flusso HLS/MP4/split diretto estratto da InnerTube (cipher/SABR o restrizione video)';
      return {
        ok: true,
        source: 'youtube',
        video_id: vid,
        title: bi.title || vid,
        author: bi.author || '',
        channel_id: bi.channel_id || '',
        description: bi.short_description || '',
        duration_sec: Number(bi.duration || 0) || 0,
        view_count: Number(bi.view_count || 0) || 0,
        is_live: Boolean(bi.is_live),
        thumbnail_url: pickThumbnail(bi, vid),
        stream_type: 'embed',
        fallback_reason: reason,
        age_restricted: isAgeRestricted,
        requires_auth: isAgeRestricted && !isAuth,
        playback_url: embedUrl,
        embed_url: embedUrl,
        audio_url: '',
        qualities: [],
      };
    }

    return {
      ok: true,
      source: 'youtube',
      video_id: vid,
      title: bi.title || vid,
      author: bi.author || '',
      channel_id: bi.channel_id || '',
      description: bi.short_description || '',
      duration_sec: Number(bi.duration || 0) || 0,
      view_count: Number(bi.view_count || 0) || 0,
      is_live: Boolean(bi.is_live),
      thumbnail_url: pickThumbnail(bi, vid),
      stream_type: streamType,
      age_restricted: false,
      requires_auth: false,
      playback_url: playbackUrl,
      embed_url: embedUrl,
      audio_url: audioUrl,
      qualities,
    };
  } catch (err) {
    if (!_retry) {
      resetInnertube();
      return getVideoStream(vid, true);
    }
    return {
      ok: false,
      error_code: 'YOUTUBE_STREAM_ERROR',
      message: `Errore estrazione stream YouTube: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

module.exports = {
  getHome,
  search,
  getChannel,
  getSubscriptionsFeed,
  getState,
  getAuthStatus,
  startDeviceAuth,
  pollDeviceAuth,
  logoutAuth,
  toggleSubscription,
  createPlaylist,
  deletePlaylist,
  togglePlaylistVideo,
  recordHistory,
  clearHistory,
  updateSettings,
  importFromFreeTube,
  getVideoStream,
  setYoutubeiLoader,
};
```

