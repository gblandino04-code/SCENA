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
  } catch (_) { }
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
  } catch (_) { }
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
    } catch (_) { }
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
      message: 'Installa o aggiorna il modulo YouTube dallo Store per usare questa funzione.',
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
    autoUpdater.checkForUpdates().catch(() => { });
  }, 3_500);
  coreUpdateTimer = setInterval(() => {
    autoUpdater.checkForUpdates().catch(() => { });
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
    } catch (_) { }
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
  } catch (_) { }
}

function cleanupRemoteControlState() {
  try {
    const filePath = getRemoteControlFilePath();
    if (!fs.existsSync(filePath)) return;
    const raw = JSON.parse(fs.readFileSync(filePath, 'utf-8'));
    if (raw && raw.pid === process.pid) {
      fs.unlinkSync(filePath);
    }
  } catch (_) { }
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
    } catch (_) { }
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
      .catch(() => { });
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
      .catch(() => { });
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
        .catch(() => { });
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
      // Notifica SOLO per nuovi episodi di serie TV o anime in corso (mai per serie/anime già finiti!)
      if (!it || !it.notify_new_release) continue;
      if (it.series_status === 'completed') continue;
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
          : it.release_badge || 'Nuovo episodio disponibile!';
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
        `SCENA · ${fresh.length} nuovi episodi in corso`,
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

  // Tasti laterali del mouse (4 e 5) su Windows -> Indietro / Avanti nella cronologia SCENA
  mainWindow.on('app-command', (_ev, cmd) => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (cmd === 'browser-backward') {
      mainWindow.webContents.send('scena:nav-command', 'back');
    } else if (cmd === 'browser-forward') {
      mainWindow.webContents.send('scena:nav-command', 'forward');
    }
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
  ipcMain.handle('scena:yt-sync-subs', async () => callYouTubeModule('syncAccountSubscriptions'));
  ipcMain.handle('scena:yt-video-engagement', async (_ev, videoId) =>
    callYouTubeModule('getVideoEngagement', videoId)
  );
  ipcMain.handle('scena:yt-rate-video', async (_ev, videoId, rating) =>
    callYouTubeModule('rateVideo', videoId, rating)
  );
  ipcMain.handle('scena:yt-comments', async (_ev, videoId) =>
    callYouTubeModule('getVideoComments', videoId)
  );
  ipcMain.handle('scena:yt-post-comment', async (_ev, videoId, text) =>
    callYouTubeModule('postVideoComment', videoId, text)
  );
  ipcMain.handle('scena:yt-report-playback', async (_ev, videoId, posSec) =>
    callYouTubeModule('reportPlayback', videoId, posSec)
  );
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
      return { ok: true, message: `Inviata notifica per ${res.notified} nuovi episodi di serie/anime in corso.` };
    }
    const shown = showNativeEpisodeNotification(
      'SCENA · Notifiche episodi attive',
      'Quando esce un nuovo episodio di una serie TV o di un anime in corso, riceverai una notifica qui in basso a destra!',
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
          // Controllo reale all'avvio dell'app (solo serie TV / anime in corso con nuovi episodi)
          setTimeout(() => {
            checkBookmarksAndNotify({ forceCheck: true }).catch(() => { });
          }, 5000);
          releaseNotifyTimer = setInterval(() => {
            checkBookmarksAndNotify({ forceCheck: false }).catch(() => { });
          }, 15 * 60 * 1000);
        }
      })
      .catch(() => { });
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
    } catch (_) { }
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