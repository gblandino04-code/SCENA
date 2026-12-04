==================== FILE: electron\main.js ====================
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

==================== FILE: electron\preload.js ====================
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('scena', {
  getBackendInfo: () => ipcRenderer.invoke('scena:get-backend-info'),
  onStartupStatus: (callback) => {
    const listener = (_ev, payload) => callback(payload);
    ipcRenderer.on('scena:startup-status', listener);
    return () => ipcRenderer.removeListener('scena:startup-status', listener);
  },
  onNavCommand: (callback) => {
    const listener = (_ev, cmd) => callback(cmd);
    ipcRenderer.on('scena:nav-command', listener);
    return () => ipcRenderer.removeListener('scena:nav-command', listener);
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
    syncAccountSubscriptions: () => ipcRenderer.invoke('scena:yt-sync-subs'),
    getVideoEngagement: (videoId) => ipcRenderer.invoke('scena:yt-video-engagement', videoId),
    rateVideo: (videoId, rating) => ipcRenderer.invoke('scena:yt-rate-video', videoId, rating),
    getVideoComments: (videoId) => ipcRenderer.invoke('scena:yt-comments', videoId),
    postVideoComment: (videoId, text) => ipcRenderer.invoke('scena:yt-post-comment', videoId, text),
    reportPlayback: (videoId, posSec) => ipcRenderer.invoke('scena:yt-report-playback', videoId, posSec),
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

==================== FILE: modules_src\youtube\manifest.json ====================
{
    "id":  "youtube",
    "name":  "YouTube",
    "description":  "Video, Shorts, Live, Iscrizioni e Playlist stile FreeTube con WatchParty sincronizzato.",
    "icon":  "icon.png",
    "category":  "video",
    "version":  "1.0.3",
    "min_core":  "0.1.0",
    "watchparty_protocol":  1,
    "ui_page":  "youtube",
    "entry":  {
                  "electron":  "youtube_service.js"
              },
    "permissions":  [
                        "network",
                        "proxy_media",
                        "proxy_hls",
                        "local_storage",
                        "ipc_main",
                        "watch_party"
                    ],
    "dependencies":  [
                         "electron",
                         "youtubei.js"
                     ],
    "files":  {

              },
    "changelog":  "Ricerca senza filtri etÃ  UE, accesso OAuth2 con codice dispositivo (+18), tendenze per regione reale e merge cronologico delle iscrizioni."
}


==================== FILE: modules_src\youtube\youtube_service.js ====================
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


==================== FILE: src\modules\player\pages\player-view\player-view.tsx ====================
import {
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';
import Hls from 'hls.js';
import {
  Bell,
  BellRing,
  Bookmark,
  Cast,
  Check,
  Copy,
  ExternalLink,
  Film,
  FolderOpen,
  Maximize,
  Maximize2,
  MessageSquare,
  Minimize,
  Pause,
  PictureInPicture2,
  Play,
  Radio,
  RotateCcw,
  RotateCw,
  Scissors,
  Send,
  Settings,
  ThumbsDown,
  ThumbsUp,
  Users,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { TwitchChatPanel, TwixySettingsModal } from '@/modules/twitch';
import {
  YouTubeAuthModal,
  useYouTubeComments,
  useYouTubeMutations,
  useYouTubeVideoEngagement,
} from '@/modules/youtube';
import {
  WatchPartyBar,
  subscribeWatchPartyRemoteEvent,
  useWatchPartyActions,
  useWatchPartyState,
} from '@/modules/watch-party';
import { ScenaApiException, scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { watchHistoryKeys } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type {
  ICastMediaPayload,
  ICastSession,
  ISportMatchDetails,
  ITwitchClipResult,
  IYouTubeComment,
  YouTubeRating,
} from '@/shared/types/scena.types';
import { formatDuration, getSourceLabel } from '@/shared/utils/format';
import { CastModal } from '../../components/CastModal';
import {
  useAnimeEpisodesForPlayer,
  usePlayerStream,
  useScTitleDetailForPlayer,
  useTwitchVodsForPlayer,
} from '../../hooks/usePlayerData';
import { usePlayerUiStore } from '../../stores/player.store';
import { buildPlayerUrl, parsePlayerTarget } from '../../utils/playerUrl';
import styles from './player-view.module.css';

interface ITrackOption {
  index: number;
  label: string;
}

const MINI_WIDTH = 344;
const MINI_HEIGHT = 194;

function getModuleHomePath(source: string): string {
  switch (source) {
    case 'youtube':
      return '/youtube';
    case 'twitch':
      return '/twitch';
    case 'sport':
      return '/sport';
    case 'anime':
      return '/anime';
    case 'movies_tv':
      return '/movies-tv';
    default:
      return '/';
  }
}

function clampMiniPosition(x: number, y: number): { x: number; y: number } {
  const maxX = Math.max(12, window.innerWidth - MINI_WIDTH - 12);
  const maxY = Math.max(68, window.innerHeight - MINI_HEIGHT - 12);
  return {
    x: Math.max(12, Math.min(maxX, Math.round(x))),
    y: Math.max(68, Math.min(maxY, Math.round(y))),
  };
}

export function PlayerPage() {
  const location = useLocation();
  const navigate = useNavigate();

  const isPlayerRoute = location.pathname === '/player';
  const currentPlayerUrl = isPlayerRoute ? `/player${location.search}` : '';
  const urlTarget = useMemo(
    () => (isPlayerRoute ? parsePlayerTarget(location.search) : null),
    [isPlayerRoute, location.search]
  );

  const playerExitBehavior = useAppShellStore((s) => s.playerExitBehavior);

  const volume = usePlayerUiStore((s) => s.volume);
  const muted = usePlayerUiStore((s) => s.muted);
  const preferredTwitchQuality = usePlayerUiStore((s) => s.preferredTwitchQuality);
  const selectedSportStreamIndex = usePlayerUiStore((s) => s.selectedSportStreamIndex);
  const showTwitchVodsFallback = usePlayerUiStore((s) => s.showTwitchVodsFallback);
  const activeTarget = usePlayerUiStore((s) => s.activeTarget);
  const activePlayerUrl = usePlayerUiStore((s) => s.activePlayerUrl);
  const miniPlayerPos = usePlayerUiStore((s) => s.miniPlayerPos);
  const setVolume = usePlayerUiStore((s) => s.setVolume);
  const setMuted = usePlayerUiStore((s) => s.setMuted);
  const setPreferredTwitchQuality = usePlayerUiStore((s) => s.setPreferredTwitchQuality);
  const setSelectedSportStreamIndex = usePlayerUiStore((s) => s.setSelectedSportStreamIndex);
  const setShowTwitchVodsFallback = usePlayerUiStore((s) => s.setShowTwitchVodsFallback);
  const setActivePlayback = usePlayerUiStore((s) => s.setActivePlayback);
  const closePlayback = usePlayerUiStore((s) => s.closePlayback);
  const setMiniPlayerPos = usePlayerUiStore((s) => s.setMiniPlayerPos);

  // Sincronizza l'URL di /player nello store persistente (mantiene lo stesso target senza ricaricare al ritorno dal mini-player)
  useEffect(() => {
    if (isPlayerRoute && urlTarget && currentPlayerUrl && activePlayerUrl !== currentPlayerUrl) {
      setActivePlayback(urlTarget, currentPlayerUrl);
    }
  }, [isPlayerRoute, urlTarget, currentPlayerUrl, activePlayerUrl, setActivePlayback]);

  // Mantiene referenza stabile di target quando si entra/esce dal mini-player per lo stesso contenuto
  const target = useMemo(() => {
    if (isPlayerRoute) {
      if (urlTarget && activeTarget && activePlayerUrl === currentPlayerUrl) {
        return activeTarget;
      }
      return urlTarget;
    }
    return activeTarget;
  }, [isPlayerRoute, urlTarget, activeTarget, activePlayerUrl, currentPlayerUrl]);

  const isMiniMode = !isPlayerRoute && Boolean(target);

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const ytIframeRef = useRef<HTMLIFrameElement | null>(null);
  const ytTimeRef = useRef<number>(0);
  const ytTimeAtRef = useRef<number>(0);
  const ytPausedRef = useRef<boolean>(false);
  const ytReadyRef = useRef<boolean>(false);
  const pendingYtSyncRef = useRef<{
    cmd: 'play' | 'pause' | 'seek' | 'sync';
    sec?: number;
    paused?: boolean;
    threshold?: number;
    forceSeek?: boolean;
  } | null>(null);
  const wpLeaderAnchorRef = useRef<{
    baseSec: number;
    receivedAtMs: number;
    paused: boolean;
  } | null>(null);
  const pendingPostSeekCatchupRef = useRef<boolean>(false);
  const leaderSeekPendingPlayRef = useRef<boolean>(false);
  const frameRef = useRef<HTMLDivElement | null>(null);
  const hlsRef = useRef<Hls | null>(null);
  const suppressSyncRef = useRef(false);
  const lastBroadcastTargetKeyRef = useRef('');
  const pausedAtRef = useRef<number>(0);
  const hudTimerRef = useRef<number | null>(null);
  const seekFeedbackTimerRef = useRef<number | null>(null);
  const seekAccumRef = useRef<number>(0);
  const hudHoveringControlsRef = useRef(false);
  const vodSectionRef = useRef<HTMLElement | null>(null);
  const resumePromptPendingRef = useRef(false);
  const resumeCheckedKeyRef = useRef('');
  const wasOnPlayerRouteRef = useRef<boolean>(isPlayerRoute);
  const explicitCloseRef = useRef<boolean>(false);
  const dragStateRef = useRef<{
    active: boolean;
    offsetX: number;
    offsetY: number;
    moved: boolean;
  }>({ active: false, offsetX: 0, offsetY: 0, moved: false });

  const [resumePromptSec, setResumePromptSec] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isPip, setIsPip] = useState(false);
  const [showTwitchChat, setShowTwitchChat] = useState(true);
  const [showTwixySettings, setShowTwixySettings] = useState(false);
  const [showYtAuthModal, setShowYtAuthModal] = useState(false);
  const [ytAuthModalReason, setYtAuthModalReason] = useState<string | undefined>(undefined);
  const [showCastModal, setShowCastModal] = useState(false);
  const [castSession, setCastSession] = useState<ICastSession | null>(null);
  const [showTwitchVodsDrawer, setShowTwitchVodsDrawer] = useState(false);
  const [liveLatencySec, setLiveLatencySec] = useState<number | null>(null);
  const [hudVisible, setHudVisible] = useState(true);
  const [seekFeedback, setSeekFeedback] = useState('');
  const [clipStudioOpen, setClipStudioOpen] = useState(false);
  const [clipDurationSec, setClipDurationSec] = useState(30);
  const [clipBufferSec, setClipBufferSec] = useState<number | null>(null);
  const [clipCreating, setClipCreating] = useState(false);
  const [clipResult, setClipResult] = useState<ITwitchClipResult | null>(null);
  const [clipError, setClipError] = useState('');
  const [clipCopied, setClipCopied] = useState(false);
  const [showWpChat, setShowWpChat] = useState(false);
  const [wpChatDraft, setWpChatDraft] = useState('');
  const [sportDetails, setSportDetails] = useState<ISportMatchDetails | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [playbackError, setPlaybackError] = useState<string | null>(null);
  const [hlsLevels, setHlsLevels] = useState<ITrackOption[]>([]);
  const [activeHlsLevel, setActiveHlsLevel] = useState(-1);
  const [audioTracks, setAudioTracks] = useState<ITrackOption[]>([]);
  const [activeAudioTrack, setActiveAudioTrack] = useState(-1);
  const [subtitleTracks, setSubtitleTracks] = useState<ITrackOption[]>([]);
  const [activeSubtitleTrack, setActiveSubtitleTrack] = useState(-1);
  const [youtubeOverrideUrl, setYoutubeOverrideUrl] = useState('');
  const [youtubeUseEmbedFallback, setYoutubeUseEmbedFallback] = useState(false);
  const [youtubeRuntimeFallbackReason, setYoutubeRuntimeFallbackReason] = useState('');
  const [diagOpen, setDiagOpen] = useState(false);
  const [diagHlsErrors, setDiagHlsErrors] = useState<string[]>([]);
  const [diagHttpStatuses, setDiagHttpStatuses] = useState<string[]>([]);
  const [twitchBackupUrl, setTwitchBackupUrl] = useState('');
  const [resolvingDomain, setResolvingDomain] = useState(false);

  // Stato interazione YouTube (Mi piace / Non mi piace / Commenti)
  const [localYtRating, setLocalYtRating] = useState<YouTubeRating | null>(null);
  const [ytRatingErr, setYtRatingErr] = useState('');
  const [commentDraft, setCommentDraft] = useState('');
  const [commentNotice, setCommentNotice] = useState('');
  const [localComments, setLocalComments] = useState<IYouTubeComment[]>([]);

  const { data: wpState } = useWatchPartyState();
  const isWpGuest = Boolean(wpState?.connected && !wpState.is_leader);
  const { sendMedia, sendControl, sendChat } = useWatchPartyActions();
  const sendMediaRef = useRef(sendMedia);
  const sendControlRef = useRef(sendControl);
  sendMediaRef.current = sendMedia;
  sendControlRef.current = sendControl;
  const { data: bookmarksData } = useBookmarks();
  const { upsert: upsertBookmark, remove: removeBookmark } = useBookmarkMutations();
  const queryClient = useQueryClient();

  const streamQuery = usePlayerStream(target, preferredTwitchQuality, selectedSportStreamIndex);
  const scDetailQuery = useScTitleDetailForPlayer(target);
  const animeEpisodesQuery = useAnimeEpisodesForPlayer(target);

  const ytVideoId = target?.source === 'youtube' ? target.mediaId : '';
  const ytEngagementQuery = useYouTubeVideoEngagement(ytVideoId, Boolean(ytVideoId) && !isMiniMode);
  const ytCommentsQuery = useYouTubeComments(ytVideoId, Boolean(ytVideoId) && !isMiniMode);
  const { rateVideo, postComment } = useYouTubeMutations();

  const apiErr = streamQuery.error instanceof ScenaApiException ? streamQuery.error : null;
  const isTwitchOffline = target?.source === 'twitch' && apiErr?.code === 'CHANNEL_OFFLINE';
  const twitchVodsQuery = useTwitchVodsForPlayer(
    target?.source === 'twitch' ? target.mediaId : '',
    target?.source === 'twitch' && !isMiniMode && ((isTwitchOffline && showTwitchVodsFallback) || showTwitchVodsDrawer)
  );

  // Reset stato locale commenti/like al cambio video YouTube
  useEffect(() => {
    setLocalYtRating(null);
    setYtRatingErr('');
    setCommentDraft('');
    setCommentNotice('');
    setLocalComments([]);
  }, [ytVideoId]);

  // Calcola l'ID cronologia coerente con backend/watch_history.py
  const currentHistoryEntryId = useMemo(() => {
    if (!target) return '';
    if (target.source === 'twitch') {
      return target.vodId
        ? `twitch:vod:${target.vodId}`
        : `twitch:live:${target.mediaId.toLowerCase()}`;
    }
    if (target.source === 'anime') {
      const base = target.slug || target.mediaId.split(':')[0];
      return target.episodeNumber ? `anime:${base}:ep:${target.episodeNumber}` : `anime:${target.mediaId}`;
    }
    if (target.source === 'movies_tv') {
      const cleanId = target.mediaId.split(':')[0];
      const isTv =
        target.mediaType === 'tv' ||
        scDetailQuery.data?.title?.type === 'tv' ||
        Boolean(target.episodeId || target.episodeNumber);
      if (isTv) {
        const s = target.seasonNumber || scDetailQuery.data?.title?.current_season || 1;
        if (target.episodeNumber) return `movies_tv:tv:${cleanId}:s${s}:e${target.episodeNumber}`;
        if (target.episodeId) return `movies_tv:tv:${cleanId}:ep${target.episodeId}`;
      }
      return `movies_tv:movie:${cleanId}`;
    }
    return `${target.source}:${target.mediaId}`;
  }, [
    target,
    scDetailQuery.data?.title?.type,
    scDetailQuery.data?.title?.current_season,
  ]);

  // Prompt "Vuoi riprendere da X?" se esiste un minutaggio salvato
  useEffect(() => {
    if (!target || !currentHistoryEntryId || isMiniMode) {
      setResumePromptSec(null);
      resumePromptPendingRef.current = false;
      return;
    }
    if (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv' && !target.episodeId) {
      return;
    }
    const isLive = Boolean(streamQuery.data?.isLive || (target.source === 'twitch' && !target.vodId) || target.source === 'sport');
    const isWpPeer = Boolean(wpState?.connected && !wpState.is_leader);
    if (isLive || isWpPeer || (target.startPosSec && target.startPosSec > 0)) {
      setResumePromptSec(null);
      resumePromptPendingRef.current = false;
      return;
    }

    const checkKey = `${currentHistoryEntryId}:${target.startPosSec || 0}`;
    if (resumeCheckedKeyRef.current === checkKey) return;
    resumeCheckedKeyRef.current = checkKey;

    let alive = true;
    scenaClient
      .getWatchHistory(target.source, 250)
      .then((res) => {
        if (!alive) return;
        const found = (res.items || []).find((it) => it.id === currentHistoryEntryId);
        if (!found) return;
        const savedSec = Number(found.progress_sec || 0);
        const durSec = Number(found.duration_sec || 0);
        const alreadyFinished = durSec > 60 && savedSec >= durSec - 10;
        if (savedSec >= 8 && !alreadyFinished) {
          resumePromptPendingRef.current = true;
          setResumePromptSec(savedSec);
        }
      })
      .catch(() => { });

    return () => {
      alive = false;
    };
  }, [
    target,
    currentHistoryEntryId,
    isMiniMode,
    streamQuery.data?.isLive,
    scDetailQuery.data?.title?.type,
    wpState?.connected,
    wpState?.is_leader,
  ]);

  // Cronologia locale + sincronizzazione cronologia account YouTube
  useEffect(() => {
    if (!target) return;
    if (target.source === 'movies_tv' && scDetailQuery.data?.title?.type === 'tv' && !target.episodeId) {
      return;
    }

    const isLive = Boolean(streamQuery.data?.isLive || (target.source === 'twitch' && !target.vodId) || target.source === 'sport');

    const buildPayload = (progSec: number, durSec: number, forceProgress = false) => {
      const isTv =
        target.source === 'movies_tv' &&
        (target.mediaType === 'tv' ||
          scDetailQuery.data?.title?.type === 'tv' ||
          Boolean(target.episodeId || target.episodeNumber));
      const cleanId =
        target.source === 'movies_tv' ? target.mediaId.split(':')[0] : target.mediaId;
      const scSeason = target.seasonNumber || scDetailQuery.data?.title?.current_season || 1;
      const scEpObj =
        isTv && target.episodeId
          ? scDetailQuery.data?.title?.episodes?.find((e) => e.id === target.episodeId)
          : undefined;
      const computedTitle =
        target.source === 'movies_tv'
          ? scDetailQuery.data?.title?.name || target.title
          : streamQuery.data?.title || target.title;
      const computedSubtitle =
        target.source === 'anime'
          ? target.episodeNumber
            ? `Episodio ${target.episodeNumber}${target.lang ? ` · ${target.lang}` : ''}`
            : target.subtitle || 'Anime'
          : isTv
            ? `S${String(scSeason).padStart(2, '0')} E${String(target.episodeNumber || scEpObj?.number || 1).padStart(2, '0')}${scEpObj?.name ? ` · ${scEpObj.name}` : ''}`
            : target.source === 'movies_tv'
              ? 'Film'
              : target.source === 'twitch' && target.vodId
                ? target.subtitle || `${target.mediaId} · VOD Twitch`
                : streamQuery.data?.subtitle || target.subtitle || target.mediaId;

      return {
        source: target.source,
        kind:
          target.source === 'twitch'
            ? target.vodId
              ? 'vod'
              : 'live'
            : target.source === 'anime'
              ? 'episode'
              : isTv
                ? 'episode'
                : target.source === 'movies_tv'
                  ? 'movie'
                  : 'video',
        media_id: cleanId,
        title: computedTitle,
        subtitle: computedSubtitle,
        cover_url:
          target.coverUrl ||
          scDetailQuery.data?.title?.poster_url ||
          '',
        slug: target.slug || scDetailQuery.data?.title?.slug || '',
        media_type: target.source === 'movies_tv' ? (isTv ? 'tv' : 'movie') : target.mediaType || '',
        season_number: isTv ? scSeason : null,
        episode_id: isTv ? (target.episodeId ?? null) : null,
        episode_number:
          target.source === 'anime' || isTv ? (target.episodeNumber ?? scEpObj?.number ?? null) : null,
        lang: target.lang || '',
        vod_id: target.vodId || '',
        channel: target.source === 'twitch' ? target.mediaId : '',
        progress_sec: Math.max(0, Math.floor(progSec)),
        duration_sec: Math.max(0, Math.floor(durSec)),
        ...(forceProgress ? { force_progress: true } : {}),
        extra: {
          sportType: target.sportType,
          sportStreamIndex: target.sportStreamIndex,
        },
      };
    };

    const readPosition = (): { cur: number; dur: number } => {
      if (isLive) return { cur: 0, dur: 0 };
      if (target.source === 'youtube' && ytTimeRef.current > 0 && (!videoRef.current || !videoRef.current.currentTime)) {
        return { cur: ytTimeRef.current, dur: Number(streamQuery.data?.durationSec || 0) };
      }
      const videoEl = videoRef.current;
      const cur = videoEl && Number.isFinite(videoEl.currentTime) ? videoEl.currentTime : 0;
      const dur =
        videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0
          ? videoEl.duration
          : Number(streamQuery.data?.durationSec || 0);
      return { cur, dur };
    };

    const pushProgress = (allowWhenPromptOpen = false) => {
      if (!allowWhenPromptOpen && resumePromptPendingRef.current) return;
      const { cur, dur } = readPosition();
      const sendCur = resumePromptPendingRef.current ? 0 : cur;
      scenaClient
        .recordWatchHistory(buildPayload(sendCur, dur))
        .then((res) => {
          if (res.recorded) {
            queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
          }
        })
        .catch(() => { });
      if (target.source === 'youtube' && sendCur > 5) {
        scenaClient.reportYouTubePlayback(target.mediaId, Math.floor(sendCur)).catch(() => { });
      }
    };

    pushProgress(true);
    if (target.source === 'youtube') {
      scenaClient.reportYouTubePlayback(target.mediaId, 0).catch(() => { });
    }

    const videoEl = videoRef.current;
    const onImmediateSave = () => {
      if (isLive || resumePromptPendingRef.current) return;
      const { cur, dur } = readPosition();
      if (cur > 2) {
        scenaClient
          .recordWatchHistory(buildPayload(cur, dur, true))
          .then((res) => {
            if (res.recorded) {
              queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
            }
          })
          .catch(() => { });
        if (target.source === 'youtube') {
          scenaClient.reportYouTubePlayback(target.mediaId, Math.floor(cur)).catch(() => { });
        }
      }
    };

    if (!isLive && videoEl) {
      videoEl.addEventListener('pause', onImmediateSave);
      videoEl.addEventListener('seeked', onImmediateSave);
    }
    window.addEventListener('beforeunload', onImmediateSave);

    const timer = isLive ? null : window.setInterval(() => pushProgress(false), 10_000);

    return () => {
      if (timer !== null) window.clearInterval(timer);
      if (videoEl) {
        videoEl.removeEventListener('pause', onImmediateSave);
        videoEl.removeEventListener('seeked', onImmediateSave);
      }
      window.removeEventListener('beforeunload', onImmediateSave);
      if (!isLive && !resumePromptPendingRef.current) {
        const { cur, dur } = readPosition();
        if (cur > 2) {
          scenaClient
            .recordWatchHistory(buildPayload(cur, dur, true))
            .then(() => {
              queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
            })
            .catch(() => { });
        }
      }
    };
  }, [
    target?.source,
    target?.mediaId,
    target?.slug,
    target?.mediaType,
    target?.seasonNumber,
    target?.episodeId,
    target?.episodeNumber,
    target?.lang,
    target?.vodId,
    target?.title,
    target?.subtitle,
    target?.coverUrl,
    streamQuery.data?.title,
    streamQuery.data?.subtitle,
    streamQuery.data?.isLive,
    streamQuery.data?.durationSec,
    scDetailQuery.data?.title?.name,
    scDetailQuery.data?.title?.type,
    scDetailQuery.data?.title?.poster_url,
    queryClient,
  ]);

  // Controlla se esiste già una sessione Cast attiva
  useEffect(() => {
    scenaClient
      .getCastStatus()
      .then((res) => setCastSession(res.session || null))
      .catch(() => { });
  }, []);

  // Reset per-target overrides
  useEffect(() => {
    setYoutubeOverrideUrl('');
    setYoutubeUseEmbedFallback(false);
    setYoutubeRuntimeFallbackReason('');
    setDiagHlsErrors([]);
    setDiagHttpStatuses([]);
    setPlaybackError(null);
    setTwitchBackupUrl('');
    setShowTwitchVodsFallback(false);
    setClipStudioOpen(false);
    setClipResult(null);
    setClipError('');
    setClipBufferSec(null);
    setResumePromptSec(null);
    resumePromptPendingRef.current = false;
    resumeCheckedKeyRef.current = '';
    ytReadyRef.current = false;
    ytTimeRef.current = target?.startPosSec || 0;
    ytTimeAtRef.current = 0;
    ytPausedRef.current = Boolean(target?.startPaused);
    pendingYtSyncRef.current = null;
    wpLeaderAnchorRef.current = null;
    pendingPostSeekCatchupRef.current = false;
    leaderSeekPendingPlayRef.current = false;
  }, [target?.source, target?.mediaId, target?.episodeId, target?.episodeNumber, target?.vodId, setShowTwitchVodsFallback]);

  // Se l'utente apre una Serie TV senza episodeId, seleziona automaticamente il 1° episodio della stagione
  useEffect(() => {
    if (
      isPlayerRoute &&
      target?.source === 'movies_tv' &&
      !target.episodeId &&
      scDetailQuery.data?.title?.type === 'tv' &&
      scDetailQuery.data.title.episodes.length > 0
    ) {
      const firstEp = scDetailQuery.data.title.episodes[0];
      navigate(
        buildPlayerUrl({
          ...target,
          mediaType: 'tv',
          seasonNumber: scDetailQuery.data.title.current_season || 1,
          episodeId: firstEp.id,
          episodeNumber: firstEp.number,
          subtitle: `S${String(scDetailQuery.data.title.current_season || 1).padStart(2, '0')} E${String(firstEp.number).padStart(2, '0')} · ${firstEp.name}`,
        }),
        { replace: true }
      );
    }
  }, [isPlayerRoute, target, scDetailQuery.data, navigate]);

  const effectiveUrl = twitchBackupUrl || youtubeOverrideUrl || streamQuery.data?.playbackUrl || '';
  const streamType = streamQuery.data?.streamType || 'hls';
  const audioUrl = streamQuery.data?.audioUrl || '';
  const useYouTubeIframe =
    target?.source === 'youtube' && (streamType === 'embed' || youtubeUseEmbedFallback);
  const rawYoutubeEmbed =
    streamQuery.data?.embedUrl ||
    (target?.source === 'youtube'
      ? `https://www.youtube-nocookie.com/embed/${encodeURIComponent(target.mediaId)}?autoplay=1&rel=0`
      : '');
  const youtubeEmbedSrc = useMemo(() => {
    if (target?.source === 'youtube' && target.mediaId) {
      const bridgeUrl = scenaClient.buildYouTubeEmbedBridgeUrl(
        target.mediaId,
        target.startPosSec || 0,
        Boolean(target.startPaused)
      );
      if (bridgeUrl) return bridgeUrl;
    }
    if (!rawYoutubeEmbed) return '';
    try {
      const u = new URL(rawYoutubeEmbed);
      u.searchParams.set('enablejsapi', '1');
      if (window.location.origin.startsWith('http')) {
        u.searchParams.set('origin', window.location.origin);
      } else {
        u.searchParams.delete('origin');
      }
      if (target?.startPosSec && target.startPosSec > 0) {
        u.searchParams.set('start', String(Math.floor(target.startPosSec)));
      }
      return u.toString();
    } catch {
      const sep = rawYoutubeEmbed.includes('?') ? '&' : '?';
      return `${rawYoutubeEmbed}${sep}enablejsapi=1`;
    }
  }, [rawYoutubeEmbed, target?.source, target?.mediaId, target?.startPosSec, target?.startPaused]);

  const activeModeLabel = useYouTubeIframe ? 'iframe' : streamType;
  const fallbackReasonLabel =
    youtubeRuntimeFallbackReason ||
    streamQuery.data?.fallbackReason ||
    (useYouTubeIframe ? 'Embed YouTube attivo' : 'Nessuno (flusso diretto)');

  const sanitizedDiagUrl = useMemo(() => {
    const raw = useYouTubeIframe ? youtubeEmbedSrc : effectiveUrl;
    if (!raw) return '—';
    try {
      const u = new URL(raw);
      u.searchParams.delete('token');
      const inner = u.searchParams.get('url');
      if (inner) {
        try {
          const iu = new URL(inner);
          iu.searchParams.delete('token');
          iu.searchParams.delete('sig');
          u.searchParams.set('url', iu.toString());
        } catch { }
      }
      return u.toString();
    } catch {
      return raw.replace(/([?&]token=)[^&]+/gi, '$1***');
    }
  }, [effectiveUrl, useYouTubeIframe, youtubeEmbedSrc]);

  const bumpHud = useCallback(() => {
    setHudVisible(true);
    if (hudTimerRef.current !== null) {
      window.clearTimeout(hudTimerRef.current);
      hudTimerRef.current = null;
    }
    hudTimerRef.current = window.setTimeout(() => {
      if (!hudHoveringControlsRef.current) {
        setHudVisible(false);
      }
    }, 2000);
  }, []);

  const sendYtBridgeCommand = useCallback(
    (payload: {
      cmd: 'play' | 'pause' | 'seek' | 'sync';
      sec?: number;
      paused?: boolean;
      threshold?: number;
      forceSeek?: boolean;
    }) => {
      const win = ytIframeRef.current?.contentWindow;
      if (!win || !ytReadyRef.current) {
        pendingYtSyncRef.current = payload;
        return;
      }
      try {
        win.postMessage({ scenaYt: true, ...payload }, '*');
        if (typeof payload.sec === 'number' && Number.isFinite(payload.sec) && payload.sec >= 0) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'seekTo', args: [payload.sec, true] }), '*');
        }
        if (payload.cmd === 'pause' || payload.paused === true) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'pauseVideo', args: [] }), '*');
        } else if (payload.cmd === 'play' || payload.paused === false) {
          win.postMessage(JSON.stringify({ event: 'command', func: 'playVideo', args: [] }), '*');
        }
      } catch { }
    },
    []
  );

  const handleTogglePip = useCallback(
    async (forceEnter = false) => {
      const videoEl = videoRef.current;
      if (useYouTubeIframe && target?.source === 'youtube') {
        try {
          if (isPip && !forceEnter) {
            await window.scena?.youtube?.closePipWindow?.();
            setIsPip(false);
            return;
          }
          if (isPip && forceEnter) return;
          const startSec = Math.max(0, Math.floor(ytTimeRef.current || 0));
          const pipUrl =
            scenaClient.buildYouTubeEmbedBridgeUrl(target.mediaId, startSec, false) || youtubeEmbedSrc;
          if (pipUrl && window.scena?.youtube?.openPipWindow) {
            sendYtBridgeCommand({ cmd: 'pause' });
            const res = await window.scena.youtube.openPipWindow({
              embedUrl: pipUrl,
              title: streamQuery.data?.title || target.title,
            });
            if (res?.ok) setIsPip(true);
          }
        } catch { }
        return;
      }

      if (!videoEl) return;
      try {
        if (document.pictureInPictureElement) {
          if (!forceEnter) await document.exitPictureInPicture();
        } else if (typeof videoEl.requestPictureInPicture === 'function') {
          await videoEl.requestPictureInPicture();
        }
      } catch {
        if (target?.source === 'youtube' && window.scena?.youtube?.openPipWindow) {
          const curSec = Math.max(0, Math.floor(videoEl.currentTime || 0));
          const pipUrl =
            scenaClient.buildYouTubeEmbedBridgeUrl(target.mediaId, curSec, false) || youtubeEmbedSrc;
          if (pipUrl) {
            videoEl.pause();
            const res = await window.scena.youtube.openPipWindow({
              embedUrl: pipUrl,
              title: streamQuery.data?.title || target.title,
            });
            if (res?.ok) setIsPip(true);
          }
        }
      }
    },
    [isPip, sendYtBridgeCommand, streamQuery.data?.title, target, useYouTubeIframe, youtubeEmbedSrc]
  );

  // Tasto esplicito "Chiudi": ferma lo stream e distrugge il player senza aprire il mini-player
  const handleClosePlayback = useCallback(() => {
    explicitCloseRef.current = true;
    const returnPath = target ? getModuleHomePath(target.source) : '/';
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => { });
    }
    if (document.pictureInPictureElement) {
      document.exitPictureInPicture().catch(() => { });
    }
    window.scena?.youtube?.closePipWindow?.().catch(() => { });
    setIsPip(false);
    closePlayback();
    if (isPlayerRoute) {
      navigate(returnPath);
    }
  }, [closePlayback, isPlayerRoute, navigate, target]);

  // Comportamento all'uscita dalla pagina /player senza premere "Chiudi" (su TUTTI i moduli)
  useEffect(() => {
    const wasOnPlayer = wasOnPlayerRouteRef.current;
    wasOnPlayerRouteRef.current = isPlayerRoute;

    if (wasOnPlayer && !isPlayerRoute) {
      if (explicitCloseRef.current) {
        explicitCloseRef.current = false;
        return;
      }
      if (!target) return;
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => { });
      }
      if (playerExitBehavior === 'stop') {
        closePlayback();
      } else if (playerExitBehavior === 'system_pip') {
        void handleTogglePip(true);
      }
      // Se 'mini_player' (default), il player resta attivo e si riduce nel mini-player in basso a destra
    } else if (!wasOnPlayer && isPlayerRoute) {
      explicitCloseRef.current = false;
      if (document.pictureInPictureElement) {
        document.exitPictureInPicture().catch(() => { });
      }
    }
  }, [isPlayerRoute, target, playerExitBehavior, closePlayback, handleTogglePip]);

  // Riposiziona il mini-player dentro la finestra se viene ridimensionata
  useEffect(() => {
    if (!isMiniMode || !miniPlayerPos) return;
    const onResize = () => {
      const clamped = clampMiniPosition(miniPlayerPos.x, miniPlayerPos.y);
      if (clamped.x !== miniPlayerPos.x || clamped.y !== miniPlayerPos.y) {
        setMiniPlayerPos(clamped);
      }
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [isMiniMode, miniPlayerPos, setMiniPlayerPos]);

  const castMediaPayload = useMemo<ICastMediaPayload | null>(() => {
    if (!target) return null;
    if (!effectiveUrl && !youtubeEmbedSrc) return null;
    return {
      source: target.source,
      title: streamQuery.data?.title || target.title,
      stream_type: useYouTubeIframe ? 'embed' : streamType,
      playback_url: effectiveUrl,
      audio_url: audioUrl || undefined,
      embed_url: youtubeEmbedSrc || undefined,
      is_live: Boolean(streamQuery.data?.isLive),
    };
  }, [
    target,
    effectiveUrl,
    youtubeEmbedSrc,
    streamQuery.data?.title,
    streamQuery.data?.isLive,
    useYouTubeIframe,
    streamType,
    audioUrl,
  ]);

  // Montaggio media su HTML5 <video> + hls.js (+ <audio> per YouTube split adaptive)
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (!videoEl || !effectiveUrl || useYouTubeIframe) return;

    setPlaybackError(null);
    setHlsLevels([]);
    setActiveHlsLevel(-1);
    setAudioTracks([]);
    setActiveAudioTrack(-1);
    setSubtitleTracks([]);
    setActiveSubtitleTrack(-1);

    if (hlsRef.current) {
      hlsRef.current.destroy();
      hlsRef.current = null;
    }

    const startSec = target?.startPosSec || 0;
    const startPaused = Boolean(target?.startPaused);

    const ensureUnmutedPlay = () => {
      if (streamType === 'split' && audioEl && audioUrl) {
        videoEl.muted = true;
        audioEl.muted = muted;
        audioEl.volume = volume > 0 ? volume : 0.9;
      } else {
        videoEl.muted = muted;
        videoEl.volume = volume > 0 ? volume : 0.9;
      }
      if (startPaused) {
        videoEl.pause();
        return;
      }
      videoEl.play().catch(() => {
        videoEl.muted = true;
        videoEl
          .play()
          .then(() => {
            if (!muted && streamType !== 'split') {
              videoEl.muted = false;
              videoEl.volume = volume > 0 ? volume : 0.9;
            }
          })
          .catch(() => { });
      });
    };

    let netRetryTimer: number | null = null;

    if (streamType === 'hls' && Hls.isSupported()) {
      const isLiveStream = Boolean(streamQuery.data?.isLive);
      const isTwitchLiveSource = isLiveStream && target?.source === 'twitch';
      const hls = new Hls(
        isTwitchLiveSource
          ? {
            enableWorker: true,
            lowLatencyMode: false,
            liveSyncDuration: 4.0,
            liveMaxLatencyDuration: 9.0,
            liveDurationInfinity: true,
            maxLiveSyncPlaybackRate: 1.0,
            backBufferLength: 20,
            maxBufferLength: 16,
            maxMaxBufferLength: 30,
            maxBufferHole: 0.6,
            highBufferWatchdogPeriod: 3,
            nudgeOffset: 0.2,
            nudgeMaxRetry: 10,
            fragLoadingMaxRetry: 6,
            levelLoadingMaxRetry: 6,
            capLevelToPlayerSize: false,
            abrEwmaDefaultEstimate: 20_000_000,
          }
          : isLiveStream
            ? {
              enableWorker: true,
              lowLatencyMode: false,
              backBufferLength: 30,
              maxBufferLength: 30,
              maxMaxBufferLength: 60,
              fragLoadingMaxRetry: 6,
              manifestLoadingMaxRetry: 6,
              levelLoadingMaxRetry: 6,
            }
            : {
              enableWorker: true,
              lowLatencyMode: false,
              maxBufferLength: 30,
              startPosition: startSec > 0 ? startSec : -1,
            }
      );
      hlsRef.current = hls;

      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        setHlsLevels(
          hls.levels.map((lvl, index) => ({
            index,
            label: lvl.height ? `${lvl.height}p` : `Livello ${index + 1}`,
          }))
        );
        if (target?.source === 'twitch' && hls.levels.length > 0) {
          const topIdx = hls.levels.length - 1;
          hls.currentLevel = topIdx;
          hls.loadLevel = topIdx;
          setActiveHlsLevel(topIdx);
        } else {
          setActiveHlsLevel(hls.currentLevel);
        }
        if (hls.audioTracks && hls.audioTracks.length > 0 && hls.audioTrack < 0) {
          hls.audioTrack = 0;
        }
        if (startSec > 0 && !streamQuery.data?.isLive) {
          videoEl.currentTime = startSec;
        }
        ensureUnmutedPlay();
      });

      hls.on(Hls.Events.AUDIO_TRACKS_UPDATED, () => {
        setAudioTracks(
          hls.audioTracks.map((tr, index) => ({
            index,
            label: tr.name || tr.lang || `Audio ${index + 1}`,
          }))
        );
        if (hls.audioTracks.length > 0 && hls.audioTrack < 0) {
          hls.audioTrack = 0;
        }
        setActiveAudioTrack(hls.audioTrack);
      });

      hls.on(Hls.Events.SUBTITLE_TRACKS_UPDATED, () => {
        setSubtitleTracks(
          hls.subtitleTracks.map((tr, index) => ({
            index,
            label: tr.name || tr.lang || `Sottotitoli ${index + 1}`,
          }))
        );
        setActiveSubtitleTrack(hls.subtitleTrack);
      });

      hls.on(Hls.Events.MANIFEST_LOADED, (_ev, data) => {
        const code = (data.networkDetails as { status?: number } | undefined)?.status;
        if (code) {
          setDiagHttpStatuses((prev) => [`MANIFEST HTTP ${code}`, ...prev].slice(0, 6));
        }
      });

      hls.on(Hls.Events.FRAG_LOADED, (_ev, data) => {
        const code = (data.networkDetails as { status?: number } | undefined)?.status;
        if (code) {
          setDiagHttpStatuses((prev) => {
            const label = `FRAG HTTP ${code}`;
            return prev[0] === label ? prev : [label, ...prev].slice(0, 6);
          });
        }
      });

      hls.on(Hls.Events.ERROR, (_ev, data) => {
        const httpCode = data.response?.code;
        if (httpCode) {
          setDiagHttpStatuses((prev) => [`ERR HTTP ${httpCode} (${data.details})`, ...prev].slice(0, 6));
        }
        setDiagHlsErrors((prev) =>
          [`[${data.fatal ? 'FATAL' : 'WARN'}] ${data.type}/${data.details}${httpCode ? ` HTTP ${httpCode}` : ''}`, ...prev].slice(0, 6)
        );
        if (data.fatal) {
          if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
            if (netRetryTimer) window.clearTimeout(netRetryTimer);
            netRetryTimer = window.setTimeout(() => {
              if (hlsRef.current === hls) hls.startLoad();
            }, 600);
          } else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
            hls.recoverMediaError();
          } else if (
            target?.source === 'twitch' &&
            streamQuery.data?.backupPlaybackUrl &&
            !twitchBackupUrl
          ) {
            setTwitchBackupUrl(streamQuery.data.backupPlaybackUrl);
          } else if (target?.source === 'youtube') {
            setYoutubeRuntimeFallbackReason(`Errore HLS fatale: ${data.details}`);
            setYoutubeUseEmbedFallback(true);
          } else {
            setPlaybackError(`Errore riproduzione HLS (${data.details}).`);
          }
        }
      });

      hls.loadSource(effectiveUrl);
      hls.attachMedia(videoEl);
    } else {
      videoEl.src = effectiveUrl;
      videoEl.load();
      if (streamType === 'split' && audioEl && audioUrl) {
        audioEl.src = audioUrl;
        audioEl.load();
      }
      const onLoaded = () => {
        if (startSec > 0 && !streamQuery.data?.isLive) {
          videoEl.currentTime = startSec;
          if (streamType === 'split' && audioEl && audioUrl) {
            audioEl.currentTime = startSec;
          }
        }
        ensureUnmutedPlay();
      };
      videoEl.addEventListener('loadedmetadata', onLoaded, { once: true });
    }

    return () => {
      if (netRetryTimer) window.clearTimeout(netRetryTimer);
      if (hlsRef.current) {
        hlsRef.current.destroy();
        hlsRef.current = null;
      }
      videoEl.pause();
      videoEl.removeAttribute('src');
      videoEl.load();
      if (audioEl) {
        audioEl.pause();
        audioEl.removeAttribute('src');
        audioEl.load();
      }
    };
  }, [
    effectiveUrl,
    streamType,
    audioUrl,
    streamQuery.data?.isLive,
    streamQuery.data?.backupPlaybackUrl,
    target?.startPosSec,
    target?.source,
    target?.mediaId,
    target?.vodId,
    selectedSportStreamIndex,
    twitchBackupUrl,
    useYouTubeIframe,
  ]);

  // Volume & Mute sync
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (streamType === 'split' && audioEl && audioUrl) {
      if (videoEl) videoEl.muted = true;
      audioEl.volume = volume;
      audioEl.muted = muted;
    } else if (videoEl) {
      videoEl.volume = volume;
      videoEl.muted = muted;
    }
    if (useYouTubeIframe && ytIframeRef.current?.contentWindow) {
      try {
        ytIframeRef.current.contentWindow.postMessage(
          JSON.stringify({ event: 'command', func: 'setVolume', args: [Math.round(volume * 100)] }),
          '*'
        );
        ytIframeRef.current.contentWindow.postMessage(
          JSON.stringify({ event: 'command', func: muted ? 'mute' : 'unMute', args: [] }),
          '*'
        );
      } catch { }
    }
  }, [volume, muted, streamType, audioUrl, useYouTubeIframe]);

  // Eventi video + sincronizzazione audio split + controllo WatchParty Leader
  useEffect(() => {
    const videoEl = videoRef.current;
    const audioEl = audioRef.current;
    if (!videoEl || useYouTubeIframe) return;

    const isLeaderConnected = Boolean(wpState?.connected && wpState.is_leader);
    const isPeerConnected = Boolean(wpState?.connected && !wpState.is_leader);

    const isTimeBuffered = (sec: number): boolean => {
      try {
        const b = videoEl.buffered;
        for (let i = 0; i < b.length; i += 1) {
          if (sec >= b.start(i) - 0.15 && sec <= b.end(i) + 0.15) return true;
        }
      } catch { }
      return false;
    };

    const getExpectedLeaderSec = (): number | null => {
      const anchor = wpLeaderAnchorRef.current;
      if (!anchor) return null;
      return anchor.paused
        ? anchor.baseSec
        : Math.max(0, anchor.baseSec + (Date.now() - anchor.receivedAtMs) / 1000);
    };

    const onPlay = () => {
      setIsPlaying(true);
      if (streamType === 'split' && audioEl && audioUrl) {
        if (Math.abs(audioEl.currentTime - videoEl.currentTime) > 0.25) {
          audioEl.currentTime = videoEl.currentTime;
        }
        audioEl.play().catch(() => { });
      }
      if (isLeaderConnected && !suppressSyncRef.current) {
        sendControlRef.current.mutate({
          action: 'play',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: false,
        });
      }
    };

    const onPlaying = () => {
      if (isLeaderConnected && leaderSeekPendingPlayRef.current && !suppressSyncRef.current) {
        leaderSeekPendingPlayRef.current = false;
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: videoEl.paused,
        });
      }
      if (isPeerConnected && pendingPostSeekCatchupRef.current && !streamQuery.data?.isLive) {
        pendingPostSeekCatchupRef.current = false;
        const expected = getExpectedLeaderSec();
        const anchor = wpLeaderAnchorRef.current;
        if (expected !== null && anchor && !anchor.paused) {
          const drift = expected - (videoEl.currentTime || 0);
          if (Math.abs(drift) > 0.35 && Math.abs(drift) < 12 && (isTimeBuffered(expected) || drift > 0.5)) {
            suppressSyncRef.current = true;
            videoEl.currentTime = expected;
            if (audioEl && streamType === 'split') {
              audioEl.currentTime = expected;
            }
            window.setTimeout(() => {
              suppressSyncRef.current = false;
            }, 350);
          }
        }
      }
    };

    const onPause = () => {
      setIsPlaying(false);
      if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
      if (streamType === 'split' && audioEl) {
        audioEl.pause();
      }
      if (isLeaderConnected && !suppressSyncRef.current) {
        sendControlRef.current.mutate({
          action: 'pause',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: true,
        });
      }
    };

    const onTimeUpdate = () => {
      setCurrentTime(videoEl.currentTime || 0);
      if (Number.isFinite(videoEl.duration)) {
        setDuration(videoEl.duration);
      }
      if (streamType === 'split' && audioEl && audioUrl && !videoEl.paused) {
        if (Math.abs(audioEl.currentTime - videoEl.currentTime) > 0.35) {
          audioEl.currentTime = videoEl.currentTime;
        }
      }
      if (isPeerConnected && !streamQuery.data?.isLive && videoEl.playbackRate !== 1) {
        const expected = getExpectedLeaderSec();
        if (expected === null || Math.abs(expected - (videoEl.currentTime || 0)) <= 0.16) {
          videoEl.playbackRate = 1;
        }
      }
    };

    const onSeeked = () => {
      if (streamType === 'split' && audioEl && audioUrl) {
        audioEl.currentTime = videoEl.currentTime;
      }
      if (isLeaderConnected && !suppressSyncRef.current) {
        leaderSeekPendingPlayRef.current = !videoEl.paused;
        sendControlRef.current.mutate({
          action: 'seek',
          pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
          paused: videoEl.paused,
        });
      }
    };

    const onEnterPip = () => setIsPip(true);
    const onLeavePip = () => {
      setIsPip(false);
      if (!isPlayerRoute && playerExitBehavior === 'system_pip') {
        closePlayback();
      }
    };

    const onError = () => {
      if (target?.source === 'youtube') {
        setYoutubeRuntimeFallbackReason('Errore elemento <video> HTML5 (codec/proxy)');
        setYoutubeUseEmbedFallback(true);
        return;
      }
      setDiagHlsErrors((prev) => ['[FATAL] HTML5 <video> error', ...prev].slice(0, 6));
      setPlaybackError('Impossibile decodificare o riprodurre il flusso video selezionato.');
    };

    videoEl.addEventListener('play', onPlay);
    videoEl.addEventListener('playing', onPlaying);
    videoEl.addEventListener('pause', onPause);
    videoEl.addEventListener('timeupdate', onTimeUpdate);
    videoEl.addEventListener('seeked', onSeeked);
    videoEl.addEventListener('enterpictureinpicture', onEnterPip);
    videoEl.addEventListener('leavepictureinpicture', onLeavePip);
    videoEl.addEventListener('error', onError);

    return () => {
      if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
      videoEl.removeEventListener('play', onPlay);
      videoEl.removeEventListener('playing', onPlaying);
      videoEl.removeEventListener('pause', onPause);
      videoEl.removeEventListener('timeupdate', onTimeUpdate);
      videoEl.removeEventListener('seeked', onSeeked);
      videoEl.removeEventListener('enterpictureinpicture', onEnterPip);
      videoEl.removeEventListener('leavepictureinpicture', onLeavePip);
      videoEl.removeEventListener('error', onError);
    };
  }, [
    streamType,
    audioUrl,
    wpState?.connected,
    wpState?.is_leader,
    streamQuery.data?.isLive,
    target?.source,
    useYouTubeIframe,
    isPlayerRoute,
    playerExitBehavior,
    closePlayback,
  ]);

  // Applica sportStreamIndex da URL
  useEffect(() => {
    if (target?.source === 'sport') {
      setSelectedSportStreamIndex(typeof target.sportStreamIndex === 'number' ? target.sportStreamIndex : 0);
    }
  }, [target?.source, target?.mediaId, target?.sportStreamIndex, setSelectedSportStreamIndex]);

  // Leader: invia automaticamente evento WatchParty `media`
  useEffect(() => {
    if (!target || !wpState?.connected || !wpState.is_leader) return;
    const sportIdx = target.source === 'sport' ? selectedSportStreamIndex : undefined;
    const key = `${wpState.room_code}:${target.source}:${target.mediaId}:${target.episodeId || ''}:${target.episodeNumber || ''}:${target.vodId || ''}:${sportIdx ?? ''}`;
    if (lastBroadcastTargetKeyRef.current === key) return;
    lastBroadcastTargetKeyRef.current = key;

    const videoEl = videoRef.current;
    const curPosSec = useYouTubeIframe
      ? ytTimeRef.current || target.startPosSec || 0
      : (videoEl && videoEl.currentTime > 0 ? videoEl.currentTime : target.startPosSec) || 0;
    const curPaused = useYouTubeIframe ? ytPausedRef.current : Boolean(videoEl ? videoEl.paused : false);
    sendMediaRef.current.mutate({
      source: target.source,
      media_id: target.mediaId,
      title: streamQuery.data?.title || target.title,
      pos_ms: Math.round(curPosSec * 1000),
      paused: curPaused,
      extra: {
        slug: target.slug,
        seasonNumber: target.seasonNumber,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
        sportType: target.sportType,
        sportStreamIndex: sportIdx,
        vodId: target.vodId,
        coverUrl: target.coverUrl,
      },
    });
  }, [target, selectedSportStreamIndex, wpState?.connected, wpState?.is_leader, wpState?.room_code, streamQuery.data?.title, useYouTubeIframe]);

  // YouTube Embed Bridge + IFrame Player API
  useEffect(() => {
    if (!useYouTubeIframe) return;
    const isLeaderConnected = Boolean(wpState?.connected && wpState.is_leader);

    const handleYtStateUpdate = (curTime: number | undefined, dur: number | undefined, playerState: number | undefined) => {
      const prevTime = ytTimeRef.current;
      const prevAt = ytTimeAtRef.current;
      const prevPaused = ytPausedRef.current;

      if (typeof dur === 'number' && Number.isFinite(dur) && dur > 0) {
        setDuration(dur);
      }

      if (typeof curTime === 'number' && Number.isFinite(curTime)) {
        const now = Date.now();
        const elapsed = prevAt > 0 && !prevPaused ? (now - prevAt) / 1000 : 0;
        const expected = prevTime + elapsed;
        const jumped = prevAt > 0 && Math.abs(curTime - expected) > 1.6;
        ytTimeRef.current = curTime;
        ytTimeAtRef.current = now;
        setCurrentTime(curTime);
        if (jumped && isLeaderConnected && !suppressSyncRef.current) {
          sendControlRef.current.mutate({
            action: 'seek',
            pos_ms: Math.round(curTime * 1000),
            paused: ytPausedRef.current,
          });
        }
      }

      if (typeof playerState === 'number') {
        if (playerState === 1) {
          ytPausedRef.current = false;
          setIsPlaying(true);
          if (isLeaderConnected && !suppressSyncRef.current && prevPaused) {
            sendControlRef.current.mutate({
              action: 'play',
              pos_ms: Math.round(ytTimeRef.current * 1000),
              paused: false,
            });
          }
        } else if (playerState === 2) {
          ytPausedRef.current = true;
          setIsPlaying(false);
          if (isLeaderConnected && !suppressSyncRef.current && !prevPaused) {
            sendControlRef.current.mutate({
              action: 'pause',
              pos_ms: Math.round(ytTimeRef.current * 1000),
              paused: true,
            });
          }
        }
      }
    };

    const onMessage = (ev: MessageEvent) => {
      let data: unknown = ev.data;
      if (typeof data === 'string') {
        try {
          data = JSON.parse(data);
        } catch {
          return;
        }
      }
      if (!data || typeof data !== 'object') return;
      const obj = data as Record<string, unknown>;

      if (obj.scenaYt === true) {
        if (obj.type === 'activity') {
          bumpHud();
          return;
        }
        if (obj.type === 'ready') {
          ytReadyRef.current = true;
          if (pendingYtSyncRef.current) {
            const pending = pendingYtSyncRef.current;
            pendingYtSyncRef.current = null;
            sendYtBridgeCommand(pending);
          }
          return;
        }
        if (obj.type === 'state') {
          ytReadyRef.current = true;
          handleYtStateUpdate(
            typeof obj.currentTime === 'number' ? obj.currentTime : undefined,
            typeof obj.duration === 'number' ? obj.duration : undefined,
            typeof obj.playerState === 'number' ? obj.playerState : undefined
          );
          return;
        }
      }

      if (typeof ev.origin === 'string' && !ev.origin.includes('youtube')) return;
      const info = obj.info as Record<string, unknown> | undefined;
      if (!info || typeof info !== 'object') return;
      ytReadyRef.current = true;
      handleYtStateUpdate(
        typeof info.currentTime === 'number' ? info.currentTime : undefined,
        typeof info.duration === 'number' ? info.duration : undefined,
        typeof info.playerState === 'number' ? info.playerState : undefined
      );
    };

    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [useYouTubeIframe, wpState?.connected, wpState?.is_leader, sendYtBridgeCommand, bumpHud]);

  // Leader: heartbeat periodico WatchParty ogni 3s
  useEffect(() => {
    if (!wpState?.connected || !wpState.is_leader || streamQuery.data?.isLive) return;
    const timer = window.setInterval(() => {
      if (suppressSyncRef.current) return;
      if (useYouTubeIframe) {
        if (ytPausedRef.current) return;
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round(ytTimeRef.current * 1000),
          paused: false,
        });
        return;
      }
      const videoEl = videoRef.current;
      if (!videoEl || videoEl.paused) return;
      sendControlRef.current.mutate({
        action: 'sync',
        pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
        paused: false,
      });
    }, 3_000);
    return () => window.clearInterval(timer);
  }, [wpState?.connected, wpState?.is_leader, useYouTubeIframe, streamQuery.data?.isLive]);

  // Leader: invia posizione esatta su join / req_sync
  useEffect(() => {
    if (!wpState?.connected || !wpState.is_leader) return;
    return subscribeWatchPartyRemoteEvent((msg) => {
      const ev = msg.event?.event;
      if (ev !== 'join' && ev !== 'req_sync') return;
      if (useYouTubeIframe) {
        sendControlRef.current.mutate({
          action: 'sync',
          pos_ms: Math.round(ytTimeRef.current * 1000),
          paused: ytPausedRef.current,
        });
        return;
      }
      const videoEl = videoRef.current;
      if (!videoEl) return;
      sendControlRef.current.mutate({
        action: 'sync',
        pos_ms: Math.round((videoEl.currentTime || 0) * 1000),
        paused: videoEl.paused,
      });
    });
  }, [wpState?.connected, wpState?.is_leader, useYouTubeIframe]);

  // Peer: ricevi comandi playback WatchParty
  useEffect(() => {
    return subscribeWatchPartyRemoteEvent((msg) => {
      if (msg.state?.is_leader) return;
      const ev = msg.event?.event;
      const pkt = msg.event?.packet || {};

      if (ev === 'play' || ev === 'pause' || ev === 'seek' || ev === 'sync' || ev === 'media') {
        let targetSec = Math.max(0, Number(pkt.pos_ms || 0) / 1000);
        const shouldPause = Boolean(pkt.paused);
        const isLiveNow = Boolean(streamQuery.data?.isLive);
        if (!shouldPause && pkt.ts && !isLiveNow) {
          const offset = Number(msg.state?.clock_offset_sec || 0);
          const transit = Date.now() / 1000 + offset - Number(pkt.ts);
          if (transit > 0 && transit < 4) {
            targetSec += transit;
          }
        }

        wpLeaderAnchorRef.current = {
          baseSec: targetSec,
          receivedAtMs: Date.now(),
          paused: shouldPause,
        };

        const isExplicitSeek = ev === 'seek' || ev === 'pause' || ev === 'media';
        suppressSyncRef.current = true;

        if (useYouTubeIframe) {
          const driftThreshold = isExplicitSeek ? 0.45 : 0.9;
          sendYtBridgeCommand({
            cmd: shouldPause ? 'pause' : ev === 'seek' ? 'seek' : ev === 'play' ? 'play' : 'sync',
            sec: !isLiveNow ? targetSec : undefined,
            paused: shouldPause,
            threshold: driftThreshold,
            forceSeek: isExplicitSeek && !isLiveNow && Math.abs(ytTimeRef.current - targetSec) > driftThreshold,
          });
          if (!isLiveNow && Math.abs(ytTimeRef.current - targetSec) > driftThreshold) {
            ytTimeRef.current = targetSec;
            ytTimeAtRef.current = Date.now();
          }
          ytPausedRef.current = shouldPause;
          window.setTimeout(() => {
            suppressSyncRef.current = false;
          }, 550);
          return;
        }

        const videoEl = videoRef.current;
        if (!videoEl) {
          suppressSyncRef.current = false;
          return;
        }

        if (isLiveNow) {
          if (!shouldPause && (ev === 'sync' || ev === 'play')) {
            const hls = hlsRef.current;
            if (hls && typeof hls.liveSyncPosition === 'number' && Number.isFinite(hls.liveSyncPosition)) {
              const behind = hls.liveSyncPosition - (videoEl.currentTime || 0);
              if (behind > 2.5) {
                videoEl.currentTime = hls.liveSyncPosition;
              }
            }
          }
          if (shouldPause && !videoEl.paused) {
            videoEl.pause();
          } else if (!shouldPause && videoEl.paused) {
            videoEl.play().catch(() => { });
          }
          window.setTimeout(() => {
            suppressSyncRef.current = false;
          }, 400);
          return;
        }

        const curSec = videoEl.currentTime || 0;
        const drift = targetSec - curSec;
        const absDrift = Math.abs(drift);
        const isBuffered = (() => {
          try {
            const b = videoEl.buffered;
            for (let i = 0; i < b.length; i += 1) {
              if (targetSec >= b.start(i) - 0.15 && targetSec <= b.end(i) + 0.15) return true;
            }
          } catch { }
          return false;
        })();

        if (isExplicitSeek) {
          videoEl.playbackRate = 1;
          if (absDrift > 0.35) {
            videoEl.currentTime = targetSec;
            if (audioRef.current && streamType === 'split') {
              audioRef.current.currentTime = targetSec;
            }
            pendingPostSeekCatchupRef.current = !shouldPause && !isBuffered;
          }
        } else {
          if (absDrift <= 0.35) {
            if (videoEl.playbackRate !== 1) videoEl.playbackRate = 1;
          } else if (absDrift > 1.6 || (absDrift > 0.8 && isBuffered)) {
            videoEl.playbackRate = 1;
            videoEl.currentTime = targetSec;
            if (audioRef.current && streamType === 'split') {
              audioRef.current.currentTime = targetSec;
            }
            pendingPostSeekCatchupRef.current = !shouldPause && !isBuffered;
          } else if (!shouldPause) {
            videoEl.playbackRate = drift > 0 ? 1.08 : 0.92;
          }
        }

        if (shouldPause && !videoEl.paused) {
          videoEl.playbackRate = 1;
          videoEl.pause();
        } else if (!shouldPause && videoEl.paused) {
          videoEl.play().catch(() => { });
        }
        window.setTimeout(() => {
          suppressSyncRef.current = false;
        }, 400);
      }
    });
  }, [streamQuery.data?.isLive, streamType, useYouTubeIframe, sendYtBridgeCommand]);

  // Sport VAZN extra
  useEffect(() => {
    if (target?.source !== 'sport' || isMiniMode) {
      setSportDetails(null);
      return;
    }
    let alive = true;
    const mid = Number(target.mediaId);
    const st = target.sportType || 1;
    if (!Number.isFinite(mid) || mid <= 0) return;
    const load = () => {
      scenaClient
        .getSportMatchDetails(mid, st)
        .then((res) => {
          if (alive) setSportDetails(res);
        })
        .catch(() => { });
    };
    load();
    const t = window.setInterval(load, 25_000);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [target?.source, target?.mediaId, target?.sportType, isMiniMode]);

  // Live latency readout
  useEffect(() => {
    if (!streamQuery.data?.isLive) {
      setLiveLatencySec(null);
      return;
    }
    const timer = window.setInterval(() => {
      const hls = hlsRef.current;
      if (hls && typeof hls.latency === 'number' && Number.isFinite(hls.latency) && hls.latency >= 0) {
        setLiveLatencySec(Math.round(hls.latency * 10) / 10);
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [streamQuery.data?.isLive]);

  useEffect(() => {
    bumpHud();
  }, [target?.source, target?.mediaId, target?.episodeId, target?.vodId, isPlaying, bumpHud]);

  useEffect(() => {
    return () => {
      if (hudTimerRef.current !== null) window.clearTimeout(hudTimerRef.current);
      if (seekFeedbackTimerRef.current !== null) window.clearTimeout(seekFeedbackTimerRef.current);
    };
  }, []);

  const snapToLiveEdge = useCallback((forceReload = false) => {
    const videoEl = videoRef.current;
    const hls = hlsRef.current;
    if (!videoEl) return;
    if (hls) {
      if (forceReload || (typeof hls.latency === 'number' && hls.latency > 4.5)) {
        hls.startLoad(-1);
      }
      if (typeof hls.liveSyncPosition === 'number' && Number.isFinite(hls.liveSyncPosition)) {
        videoEl.currentTime = hls.liveSyncPosition;
      } else if (videoEl.seekable && videoEl.seekable.length > 0) {
        videoEl.currentTime = Math.max(0, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
      }
    } else if (videoEl.seekable && videoEl.seekable.length > 0) {
      videoEl.currentTime = Math.max(0, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
    }
    videoEl.play().catch(() => { });
  }, []);

  const handleTogglePlay = useCallback(() => {
    if (isWpGuest) return;
    bumpHud();
    if (useYouTubeIframe) {
      const nextPaused = !ytPausedRef.current;
      ytPausedRef.current = nextPaused;
      setIsPlaying(!nextPaused);
      sendYtBridgeCommand({ cmd: nextPaused ? 'pause' : 'play', paused: nextPaused });
      return;
    }
    const videoEl = videoRef.current;
    if (!videoEl) return;
    if (videoEl.paused) {
      if (streamQuery.data?.isLive) {
        const pausedMs = pausedAtRef.current ? Date.now() - pausedAtRef.current : 0;
        pausedAtRef.current = 0;
        snapToLiveEdge(pausedMs > 3500);
      } else {
        videoEl.play().catch(() => { });
      }
    } else {
      if (streamQuery.data?.isLive) {
        pausedAtRef.current = Date.now();
      }
      videoEl.pause();
    }
  }, [bumpHud, isWpGuest, snapToLiveEdge, streamQuery.data?.isLive, useYouTubeIframe, sendYtBridgeCommand]);

  const handleSeekRelative = useCallback(
    (deltaSec: number) => {
      if (isWpGuest) return;
      bumpHud();
      if (useYouTubeIframe) {
        if (streamQuery.data?.isLive) return;
        const dur = duration || Number(streamQuery.data?.durationSec || 0) || 0;
        const next = Math.max(0, dur > 0 ? Math.min(dur, ytTimeRef.current + deltaSec) : ytTimeRef.current + deltaSec);
        ytTimeRef.current = next;
        ytTimeAtRef.current = Date.now();
        setCurrentTime(next);
        sendYtBridgeCommand({ cmd: 'seek', sec: next, forceSeek: true });
      } else {
        const videoEl = videoRef.current;
        if (!videoEl) return;
        if (streamQuery.data?.isLive) {
          if (!videoEl.seekable || videoEl.seekable.length === 0) return;
          const minS = videoEl.seekable.start(0);
          const maxS = Math.max(minS, videoEl.seekable.end(videoEl.seekable.length - 1) - 0.35);
          if (maxS - minS < 2) return;
          const next = Math.max(minS, Math.min(maxS, (videoEl.currentTime || maxS) + deltaSec));
          videoEl.currentTime = next;
          setCurrentTime(next);
        } else {
          const dur = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : duration || 0;
          const next = Math.max(0, dur > 0 ? Math.min(dur, videoEl.currentTime + deltaSec) : videoEl.currentTime + deltaSec);
          videoEl.currentTime = next;
          if (audioRef.current && streamType === 'split') {
            audioRef.current.currentTime = next;
          }
          setCurrentTime(next);
        }
      }

      if (
        (deltaSec < 0 && seekAccumRef.current < 0) ||
        (deltaSec > 0 && seekAccumRef.current > 0)
      ) {
        seekAccumRef.current += deltaSec;
      } else {
        seekAccumRef.current = deltaSec;
      }
      const tot = seekAccumRef.current;
      setSeekFeedback(tot < 0 ? `« ${tot}s` : `+${tot}s »`);
      if (seekFeedbackTimerRef.current !== null) {
        window.clearTimeout(seekFeedbackTimerRef.current);
      }
      seekFeedbackTimerRef.current = window.setTimeout(() => {
        seekAccumRef.current = 0;
        setSeekFeedback('');
      }, 950);
    },
    [bumpHud, duration, isWpGuest, streamQuery.data?.durationSec, streamQuery.data?.isLive, streamType, useYouTubeIframe, sendYtBridgeCommand]
  );

  // Fullscreen & scorciatoie tastiera (attive solo quando si è sulla pagina /player)
  useEffect(() => {
    const onFsChange = () => {
      hudHoveringControlsRef.current = false;
      setIsFullscreen(Boolean(document.fullscreenElement));
      bumpHud();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (!isPlayerRoute) return;
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'd') {
        e.preventDefault();
        setDiagOpen((v) => !v);
        return;
      }
      if (e.altKey) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (!useYouTubeIframe && !videoRef.current) return;
      if (e.code === 'Space' || e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (!isWpGuest) handleTogglePlay();
      } else if (e.key.toLowerCase() === 'm' && !useYouTubeIframe) {
        setMuted(!muted);
        bumpHud();
      } else if (e.key.toLowerCase() === 'f') {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
        else frameRef.current?.requestFullscreen().catch(() => { });
      } else if (e.key.toLowerCase() === 'p') {
        e.preventDefault();
        void handleTogglePip();
      } else if (e.key === 'ArrowRight' || e.key.toLowerCase() === 'l') {
        e.preventDefault();
        if (!isWpGuest) handleSeekRelative(streamQuery.data?.isLive ? 10 : 30);
      } else if (e.key === 'ArrowLeft' || e.key.toLowerCase() === 'j') {
        e.preventDefault();
        if (!isWpGuest) handleSeekRelative(-10);
      } else if (isWpGuest && (/^[0-9]$/.test(e.key) || e.key === 'Home' || e.key === 'End')) {
        e.preventDefault();
      }
    };
    document.addEventListener('fullscreenchange', onFsChange);
    window.addEventListener('keydown', onKeyDown);

    const onRemoteFs = (ev: Event) => {
      const mode = String((ev as CustomEvent)?.detail?.mode || 'toggle').toLowerCase();
      if (mode === 'exit') {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
        else window.scena?.setWindowFullscreen?.(false).catch(() => { });
      } else if (mode === 'enter') {
        if (!document.fullscreenElement) {
          const el = frameRef.current;
          if (el) {
            el.requestFullscreen().catch(() => {
              window.scena?.setWindowFullscreen?.(true).catch(() => { });
            });
          } else {
            window.scena?.setWindowFullscreen?.(true).catch(() => { });
          }
        }
      } else {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
        else
          frameRef.current?.requestFullscreen().catch(() => {
            window.scena?.setWindowFullscreen?.(true).catch(() => { });
          });
      }
    };

    const onRemotePlayback = (ev: Event) => {
      if (isWpGuest) return;
      const mode = String((ev as CustomEvent)?.detail?.mode || 'toggle').toLowerCase();
      if (mode === 'toggle') {
        handleTogglePlay();
      } else if (mode === 'pause') {
        if (useYouTubeIframe) sendYtBridgeCommand({ cmd: 'pause', paused: true });
        else videoRef.current?.pause();
      } else if (mode === 'play') {
        if (useYouTubeIframe) sendYtBridgeCommand({ cmd: 'play', paused: false });
        else videoRef.current?.play().catch(() => { });
      }
    };

    window.addEventListener('scena:remote-fullscreen', onRemoteFs);
    window.addEventListener('scena:remote-playback', onRemotePlayback);

    let autoFsTimer: number | null = null;
    if (isPlayerRoute && window.__scenaAutoFullscreen) {
      window.__scenaAutoFullscreen = false;
      autoFsTimer = window.setTimeout(() => {
        if (!document.fullscreenElement) {
          frameRef.current?.requestFullscreen().catch(() => {
            window.scena?.setWindowFullscreen?.(true).catch(() => { });
          });
        }
      }, 450);
    }

    return () => {
      if (autoFsTimer !== null) window.clearTimeout(autoFsTimer);
      document.removeEventListener('fullscreenchange', onFsChange);
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scena:remote-fullscreen', onRemoteFs);
      window.removeEventListener('scena:remote-playback', onRemotePlayback);
    };
  }, [
    bumpHud,
    handleSeekRelative,
    handleTogglePip,
    handleTogglePlay,
    isPlayerRoute,
    isWpGuest,
    muted,
    setMuted,
    streamQuery.data?.isLive,
    useYouTubeIframe,
    sendYtBridgeCommand,
    target?.mediaId,
  ]);

  // Ascolta la chiusura della finestra PiP flottante YouTube
  useEffect(() => {
    const off = window.scena?.youtube?.onPipClosed?.((payload) => {
      setIsPip(false);
      const sec = Number(payload?.time || 0);
      if (!isPlayerRoute && playerExitBehavior === 'system_pip') {
        closePlayback();
        return;
      }
      if (sec > 0) {
        ytTimeRef.current = sec;
        ytTimeAtRef.current = Date.now();
        if (useYouTubeIframe) {
          sendYtBridgeCommand({ cmd: 'seek', sec, paused: false, forceSeek: true });
        } else if (videoRef.current) {
          videoRef.current.currentTime = sec;
          videoRef.current.play().catch(() => { });
        }
      }
    });
    return () => {
      off?.();
    };
  }, [closePlayback, isPlayerRoute, playerExitBehavior, useYouTubeIframe, sendYtBridgeCommand]);

  // Chiude eventuale finestra PiP YouTube quando cambia video
  useEffect(() => {
    return () => {
      window.scena?.youtube?.closePipWindow?.().catch(() => { });
    };
  }, [target?.source, target?.mediaId]);

  // Drag del mini-player con salvataggio posizione
  const handleMiniDragStart = (e: ReactPointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('button')) return;
    const shell = e.currentTarget.closest(`.${styles.miniPlayerShell}`) as HTMLElement | null;
    if (!shell) return;
    const rect = shell.getBoundingClientRect();
    dragStateRef.current = {
      active: true,
      offsetX: e.clientX - rect.left,
      offsetY: e.clientY - rect.top,
      moved: false,
    };
    const onMove = (ev: PointerEvent) => {
      if (!dragStateRef.current.active) return;
      dragStateRef.current.moved = true;
      const next = clampMiniPosition(
        ev.clientX - dragStateRef.current.offsetX,
        ev.clientY - dragStateRef.current.offsetY
      );
      setMiniPlayerPos(next);
    };
    const onUp = () => {
      dragStateRef.current.active = false;
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  };

  const allYtComments = useMemo(() => {
    const remote = ytCommentsQuery.data?.comments || [];
    const seen = new Set<string>();
    const merged: IYouTubeComment[] = [];
    for (const c of [...localComments, ...remote]) {
      if (!c || seen.has(c.id)) continue;
      seen.add(c.id);
      merged.push(c);
    }
    return merged;
  }, [localComments, ytCommentsQuery.data?.comments]);

  // Se non siamo su /player e non c'è nessun video attivo in background, non montare nulla
  if (!isPlayerRoute && !target) {
    return null;
  }

  if (isPlayerRoute && !target) {
    return (
      <ErrorCard
        variant="empty"
        title="Nessun contenuto selezionato"
        detail="Scegli un video, una live, una partita, un anime o un film da una delle sorgenti SCENA."
        primaryLabel="Torna alla Home"
        onPrimary={() => navigate('/')}
      />
    );
  }

  if (!target) return null;

  const bookmarkId =
    target.source === 'anime'
      ? `anime:${target.slug || target.mediaId.split(':')[0]}`
      : target.source === 'movies_tv'
        ? `movies_tv:${target.mediaId.split(':')[0]}`
        : target.source === 'twitch' && target.vodId
          ? `twitch:vod:${target.vodId}`
          : `${target.source}:${target.mediaId}`;
  const savedBookmarkIds = new Set((bookmarksData?.items || []).map((b) => b.id));
  const existingBookmark = bookmarksData?.items.find((b) => b.id === bookmarkId);
  const isBookmarked = Boolean(existingBookmark);
  const isTrackingReleases = Boolean(existingBookmark?.track_releases);
  const canTrackReleases = target.source === 'anime' || target.source === 'movies_tv';

  const handleToggleTrackReleases = () => {
    const cleanId = target.mediaId.split(':')[0];
    upsertBookmark.mutate({
      id: bookmarkId,
      source: target.source,
      media_id: target.source === 'anime' ? target.slug || cleanId : cleanId,
      slug: target.slug || (target.source === 'anime' ? cleanId : ''),
      title: scDetailQuery.data?.title?.name || target.title,
      aspect: '2:3',
      cover_url: target.coverUrl || '',
      category:
        target.source === 'anime'
          ? 'anime'
          : target.mediaType === 'tv' || scDetailQuery.data?.title?.type === 'tv'
            ? 'tv'
            : 'saved',
      known_episodes:
        target.source === 'anime'
          ? animeEpisodesQuery.data?.episodes.length || existingBookmark?.known_episodes || 0
          : scDetailQuery.data?.title?.episodes.length || existingBookmark?.known_episodes || 0,
      known_seasons: scDetailQuery.data?.title?.seasons.length || existingBookmark?.known_seasons || 0,
      track_releases: !isTrackingReleases,
      extra: {
        ...(existingBookmark?.extra || {}),
        type: target.mediaType || scDetailQuery.data?.title?.type,
        seasonNumber: target.seasonNumber || scDetailQuery.data?.title?.current_season,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
      },
    });
  };

  const handleToggleBookmark = () => {
    if (isBookmarked) {
      removeBookmark.mutate(bookmarkId);
      return;
    }
    const progressLabel =
      target.source === 'movies_tv' && target.seasonNumber && target.episodeNumber
        ? `S${String(target.seasonNumber).padStart(2, '0')} E${String(target.episodeNumber).padStart(2, '0')}`
        : target.source === 'anime' && target.episodeNumber
          ? `Ep. ${target.episodeNumber}`
          : currentTime > 5
            ? formatDuration(currentTime)
            : '';

    upsertBookmark.mutate({
      id: bookmarkId,
      source: target.source,
      media_id: target.mediaId,
      slug: target.slug || '',
      title: streamQuery.data?.title || target.title,
      aspect: target.source === 'anime' || target.source === 'movies_tv' ? '2:3' : '16:9',
      cover_url: target.coverUrl || '',
      progress_label: progressLabel,
      progress_sec: Math.floor(currentTime),
      duration_sec: Math.floor(duration),
      category:
        target.source === 'anime'
          ? 'anime'
          : target.source === 'movies_tv' && target.mediaType === 'tv'
            ? 'tv'
            : 'saved',
      extra: {
        type: target.mediaType,
        seasonNumber: target.seasonNumber,
        episodeId: target.episodeId,
        episodeNumber: target.episodeNumber,
        lang: target.lang,
        sportType: target.sportType,
        vodId: target.vodId,
        channel: target.source === 'twitch' ? target.mediaId : undefined,
        kind: target.source === 'twitch' && target.vodId ? 'vod' : undefined,
      },
    });
  };

  const handleSeekChange = (val: number) => {
    if (isWpGuest) return;
    const videoEl = videoRef.current;
    if (!videoEl) return;
    videoEl.currentTime = val;
    if (audioRef.current && streamType === 'split') {
      audioRef.current.currentTime = val;
    }
    setCurrentTime(val);
  };

  const handleToggleClipStudio = () => {
    if (target.source !== 'twitch' || !target.mediaId) return;
    setClipStudioOpen((prev) => {
      const next = !prev;
      if (next) {
        setClipError('');
        scenaClient
          .getTwitchClipStatus(target.mediaId)
          .then((st) => setClipBufferSec(st.buffered_sec))
          .catch(() => { });
      }
      return next;
    });
  };

  const handleCreateClip = async (secOverride?: number) => {
    if (target.source !== 'twitch' || !target.mediaId || clipCreating) return;
    const dur = secOverride ?? clipDurationSec;
    setClipCreating(true);
    setClipError('');
    setClipResult(null);
    setClipCopied(false);
    try {
      const res = await scenaClient.createTwitchClip(target.mediaId, '', dur);
      setClipResult(res);
      if (typeof res.buffered_sec === 'number') setClipBufferSec(res.buffered_sec);
    } catch (err) {
      setClipError(err instanceof Error ? err.message : 'Impossibile salvare la clip locale.');
    } finally {
      setClipCreating(false);
    }
  };

  const handleCopyClipUrl = async (url: string) => {
    if (!url) return;
    try {
      if (window.scena?.copyText) await window.scena.copyText(url);
      else await navigator.clipboard.writeText(url);
      setClipCopied(true);
      window.setTimeout(() => setClipCopied(false), 2000);
    } catch { }
  };

  const handleToggleTwitchVods = () => {
    if (isFullscreen && document.fullscreenElement) {
      document.exitFullscreen().catch(() => { });
    }
    setShowTwitchVodsDrawer((prev) => {
      const next = !prev;
      if (next) {
        window.setTimeout(() => {
          vodSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }, 120);
      }
      return next;
    });
  };

  const handleToggleFullscreen = () => {
    hudHoveringControlsRef.current = false;
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => { });
    } else {
      frameRef.current?.requestFullscreen().catch(() => { });
    }
  };

  const handleSendWpChat = (e: FormEvent) => {
    e.preventDefault();
    const txt = wpChatDraft.trim();
    if (!txt) return;
    sendChat.mutate(txt);
    setWpChatDraft('');
  };

  // Azioni YouTube: Mi piace / Non mi piace & Invio commento
  const currentYtRating: YouTubeRating = localYtRating ?? ytEngagementQuery.data?.rating ?? 'none';
  const ytAuthenticated = Boolean(ytEngagementQuery.data?.authenticated);

  const handleRateYouTube = (kind: 'like' | 'dislike') => {
    if (!ytVideoId) return;
    if (!ytAuthenticated) {
      setYtAuthModalReason('Accedi al tuo account YouTube per mettere Mi piace o Non mi piace.');
      setShowYtAuthModal(true);
      return;
    }
    const nextRating: YouTubeRating = currentYtRating === kind ? 'none' : kind;
    setYtRatingErr('');
    setLocalYtRating(nextRating);
    rateVideo.mutate(
      { videoId: ytVideoId, rating: nextRating },
      {
        onError: (err) => {
          setLocalYtRating(null);
          const msg = err instanceof Error ? err.message : 'Errore valutazione YouTube.';
          setYtRatingErr(msg);
          if (err instanceof ScenaApiException && err.code === 'YOUTUBE_AUTH_REQUIRED') {
            setYtAuthModalReason(msg);
            setShowYtAuthModal(true);
          }
        },
      }
    );
  };

  const handlePostComment = (e: FormEvent) => {
    e.preventDefault();
    if (!ytVideoId) return;
    const text = commentDraft.trim();
    if (!text) return;
    if (!ytAuthenticated) {
      setYtAuthModalReason('Accedi al tuo account YouTube con codice dispositivo per pubblicare un commento.');
      setShowYtAuthModal(true);
      return;
    }
    setCommentNotice('');
    postComment.mutate(
      { videoId: ytVideoId, text },
      {
        onSuccess: (res) => {
          setCommentDraft('');
          setLocalComments((prev) => [res.comment, ...prev]);
          setCommentNotice('Commento pubblicato su YouTube.');
        },
        onError: (err) => {
          const msg = err instanceof Error ? err.message : 'Impossibile inviare il commento.';
          setCommentNotice(msg);
          if (err instanceof ScenaApiException && err.code === 'YOUTUBE_AUTH_REQUIRED') {
            setYtAuthModalReason(msg);
            setShowYtAuthModal(true);
          }
        },
      }
    );
  };



  const isTwitchLive = target.source === 'twitch' && !target.vodId;
  const isTwitchVod = target.source === 'twitch' && Boolean(target.vodId);
  const hidePlayerCursor =
    !isMiniMode &&
    !hudVisible &&
    !showTwixySettings &&
    !showCastModal &&
    !clipStudioOpen &&
    !clipResult &&
    !clipError &&
    !diagOpen &&
    !playbackError &&
    !streamQuery.isLoading &&
    resumePromptSec === null;
  const hideFsControls =
    !isMiniMode &&
    isFullscreen &&
    !hudVisible &&
    !showTwixySettings &&
    !showCastModal &&
    !clipStudioOpen &&
    !clipResult &&
    !clipError &&
    !diagOpen &&
    resumePromptSec === null;
  const showVodOnScreenHud =
    !isMiniMode &&
    !useYouTubeIframe &&
    !streamQuery.data?.isLive &&
    !streamQuery.isLoading &&
    !playbackError &&
    !hideFsControls &&
    (hudVisible || !isPlaying);

  const handleResolveScDomain = async () => {
    setResolvingDomain(true);
    try {
      await scenaClient.resolveScDomain(true);
      await streamQuery.refetch();
    } finally {
      setResolvingDomain(false);
    }
  };

  const miniDisplayTitle =
    target.source === 'twitch' && !target.vodId
      ? target.mediaId
      : streamQuery.data?.title || target.title;

  const isMiniHiddenForSystemPip = isMiniMode && playerExitBehavior === 'system_pip';
  const rootClassName = isMiniMode
    ? isMiniHiddenForSystemPip
      ? styles.miniPlayerHiddenHost
      : styles.miniPlayerShell
    : styles.page;

  const miniInlineStyle =
    isMiniMode && !isMiniHiddenForSystemPip
      ? miniPlayerPos
        ? { left: miniPlayerPos.x, top: miniPlayerPos.y }
        : { right: 20, bottom: 20 }
      : undefined;

  return (
    <div className={rootClassName} style={miniInlineStyle}>
      {!isMiniMode ? <WatchPartyBar state={wpState} /> : null}

      {streamQuery.error && !isMiniMode ? (
        apiErr?.code === 'DOMAIN_UNREACHABLE' ? (
          <ErrorCard
            variant="domain_unreachable"
            title="Dominio non raggiungibile"
            detail={apiErr.message}
            urlHint={String(apiErr.details?.domain || '')}
            primaryLabel="Aggiorna dominio da Telegram"
            onPrimary={handleResolveScDomain}
            primaryLoading={resolvingDomain}
            secondaryLabel="Imposta dominio manualmente"
            onSecondary={() => navigate('/settings')}
            secondaryAsLink
          />
        ) : (
          <ErrorCard
            variant="offline"
            title={isTwitchOffline ? 'Canale attualmente offline' : 'Flusso non disponibile'}
            detail={apiErr?.message || (streamQuery.error instanceof Error ? streamQuery.error.message : 'Errore riproduzione.')}
            primaryLabel="Riprova"
            onPrimary={() => streamQuery.refetch()}
            secondaryLabel={isTwitchOffline ? 'Apri VOD' : undefined}
            onSecondary={isTwitchOffline ? () => setShowTwitchVodsFallback(true) : undefined}
          />
        )
      ) : (
        <div
          ref={frameRef}
          className={
            isMiniMode
              ? styles.miniPlayerStage
              : `${styles.stageLayout} ${isFullscreen ? styles.stageLayoutFullscreen : ''} ${hideFsControls ? styles.stageCursorHidden : ''}`
          }
          onMouseMove={!isMiniMode ? bumpHud : undefined}
          onMouseEnter={!isMiniMode ? bumpHud : undefined}
        >
          <div className={styles.playerColumn}>
            <div
              className={`${styles.playerFrame} ${hidePlayerCursor ? styles.playerCursorHidden : ''}`}
              onMouseMove={!isMiniMode ? bumpHud : undefined}
              onMouseEnter={!isMiniMode ? bumpHud : undefined}
              onMouseLeave={() => {
                if (!isMiniMode && !isFullscreen) setHudVisible(true);
              }}
            >
              {useYouTubeIframe ? (
                <>
                  <iframe
                    ref={ytIframeRef}
                    className={styles.video}
                    src={youtubeEmbedSrc}
                    title={streamQuery.data?.title || target.title}
                    allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                    allowFullScreen
                    referrerPolicy="strict-origin-when-cross-origin"
                    style={{ border: 'none' }}
                    onLoad={() => {
                      const win = ytIframeRef.current?.contentWindow;
                      if (!win) return;
                      try {
                        win.postMessage(JSON.stringify({ event: 'listening' }), '*');
                        win.postMessage(
                          JSON.stringify({ event: 'command', func: 'addEventListener', args: ['onStateChange'] }),
                          '*'
                        );
                      } catch { }
                    }}
                  />
                  {isWpGuest && !isMiniMode ? (
                    <div
                      style={{ position: 'absolute', inset: 0, zIndex: 10, cursor: 'default' }}
                      onDoubleClick={handleToggleFullscreen}
                      title="Riproduzione controllata dall'host del Watch Party"
                    />
                  ) : null}
                </>
              ) : (
                <>
                  <video
                    ref={videoRef}
                    className={styles.video}
                    playsInline
                    onClick={isMiniMode || isWpGuest ? undefined : handleTogglePlay}
                    onDoubleClick={isMiniMode ? undefined : handleToggleFullscreen}
                  />
                  <audio ref={audioRef} className={styles.hiddenAudio} />
                </>
              )}

              {/* Overlay Mini-Player trascinabile (visibile fuori da /player su tutti i moduli) */}
              {isMiniMode && !isMiniHiddenForSystemPip ? (
                <div
                  className={`${styles.miniPlayerOverlay} ${!isPlaying ? styles.miniPlayerOverlayVisible : ''}`}
                  onPointerDown={handleMiniDragStart}
                  title="Trascina per spostare il mini-player"
                >
                  <div className={styles.miniPlayerTopBar}>
                    <div className={styles.miniPlayerTitleGroup}>
                      {streamQuery.data?.isLive ? <span className={styles.miniLiveDot} aria-hidden="true" /> : null}
                      <span className={styles.miniPlayerTitle} title={miniDisplayTitle}>
                        {miniDisplayTitle}
                      </span>
                    </div>
                    <div className={styles.miniPlayerTopBtns}>
                      <button
                        type="button"
                        className={styles.miniCircleBtn}
                        onClick={() => {
                          if (activePlayerUrl) navigate(activePlayerUrl);
                          else navigate(buildPlayerUrl(target));
                        }}
                        title="Torna al player"
                        aria-label="Ingrandisci e torna al player"
                      >
                        <Maximize2 size={13} />
                      </button>
                      <button
                        type="button"
                        className={`${styles.miniCircleBtn} ${styles.miniCloseBtn}`}
                        onClick={handleClosePlayback}
                        title="Chiudi video"
                        aria-label="Chiudi video"
                      >
                        <X size={14} />
                      </button>
                    </div>
                  </div>

                  <button
                    type="button"
                    className={styles.miniCenterPlayBtn}
                    onClick={handleTogglePlay}
                    disabled={isWpGuest}
                    title={isPlaying ? 'Pausa' : 'Riproduci'}
                    aria-label={isPlaying ? 'Pausa' : 'Riproduci'}
                  >
                    {isPlaying ? <Pause size={20} /> : <Play size={20} />}
                  </button>
                </div>
              ) : null}

              {/* Banner video +18 YouTube */}
              {!isMiniMode && target.source === 'youtube' && streamQuery.data?.requiresAuth ? (
                <div
                  style={{
                    position: 'absolute',
                    top: 12,
                    left: '50%',
                    transform: 'translateX(-50%)',
                    zIndex: 25,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    padding: '8px 14px',
                    borderRadius: 8,
                    backgroundColor: 'rgba(18, 18, 18, 0.92)',
                    border: '1px solid rgba(255, 255, 255, 0.16)',
                    boxShadow: '0 6px 20px rgba(0,0,0,0.45)',
                    color: '#fff',
                    fontSize: 13,
                  }}
                >
                  <span>Video con limiti di età (+18): accedi con codice YouTube per sbloccarlo.</span>
                  <button
                    type="button"
                    className="sc-btn-primary"
                    style={{ height: 30, fontSize: 12, whiteSpace: 'nowrap' }}
                    onClick={() => {
                      setYtAuthModalReason(
                        'Questo video YouTube ha limiti di età (+18). Inserisci il codice dispositivo per collegare il tuo account e sbloccare la riproduzione diretta.'
                      );
                      setShowYtAuthModal(true);
                    }}
                  >
                    Accedi con codice
                  </button>
                </div>
              ) : null}

              {/* Pannello diagnostico player (Ctrl+Shift+D) */}
              {!isMiniMode && diagOpen ? (
                <div
                  role="region"
                  aria-label="Diagnostica Player"
                  onClick={(e) => e.stopPropagation()}
                  style={{
                    position: 'absolute',
                    top: 12,
                    left: 12,
                    zIndex: 40,
                    maxWidth: 520,
                    background: 'rgba(12, 10, 22, 0.92)',
                    border: '1px solid rgba(168, 85, 247, 0.55)',
                    borderRadius: 10,
                    padding: '12px 14px',
                    color: '#f3f0ff',
                    fontSize: 12,
                    fontFamily: 'monospace',
                    lineHeight: 1.5,
                    boxShadow: '0 8px 28px rgba(124, 58, 237, 0.28)',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                    <strong>DIAGNOSTICA PLAYER (Ctrl+Shift+D)</strong>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 22, padding: '0 6px', fontSize: 11 }}
                      onClick={() => setDiagOpen(false)}
                    >
                      Chiudi
                    </button>
                  </div>
                  <div>
                    Sorgente: {target.source} · Modalità attiva: <strong>{activeModeLabel}</strong>
                  </div>
                  {target.source === 'youtube' ? <div>Fallback YouTube: {fallbackReasonLabel}</div> : null}
                  {target.source === 'movies_tv' ? (
                    <div>Dominio risolto: {streamQuery.data?.resolvedDomain || scDetailQuery.data?.domain || 'auto'}</div>
                  ) : null}
                  <div style={{ wordBreak: 'break-all' }}>URL (senza token): {sanitizedDiagUrl}</div>
                  <div>
                    Stato proxy / HTTP:{' '}
                    {diagHttpStatuses.length > 0
                      ? diagHttpStatuses.join(' | ')
                      : effectiveUrl.includes('/api/v1/proxy/')
                        ? 'Proxy attivo (in attesa richieste)'
                        : 'Diretto'}
                  </div>
                  <div>
                    Errori hls.js / video:{' '}
                    {diagHlsErrors.length > 0 ? diagHlsErrors.join(' ; ') : playbackError || 'Nessuno'}
                  </div>
                </div>
              ) : null}

              {/* Controlli on-screen VOD */}
              {!isMiniMode && !useYouTubeIframe && !streamQuery.data?.isLive && !streamQuery.isLoading && !playbackError ? (
                <div
                  className={`${styles.vodOverlayHud} ${!showVodOnScreenHud ? styles.vodOverlayHudHidden : ''}`}
                  aria-hidden={!showVodOnScreenHud}
                >
                  <button
                    type="button"
                    className={styles.vodHudBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleSeekRelative(-10);
                    }}
                    title="Indietro 10 secondi (←)"
                    aria-label="Indietro 10 secondi"
                  >
                    <RotateCcw size={22} />
                    <span>-10s</span>
                  </button>
                  <button
                    type="button"
                    className={`${styles.vodHudBtn} ${styles.vodHudBtnCenter}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleTogglePlay();
                    }}
                    title={isPlaying ? 'Pausa (Spazio)' : 'Riproduci (Spazio)'}
                    aria-label={isPlaying ? 'Pausa' : 'Riproduci'}
                  >
                    {isPlaying ? <Pause size={28} /> : <Play size={28} />}
                  </button>
                  <button
                    type="button"
                    className={styles.vodHudBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleSeekRelative(30);
                    }}
                    title="Avanti 30 secondi (→)"
                    aria-label="Avanti 30 secondi"
                  >
                    <RotateCw size={22} />
                    <span>+30s</span>
                  </button>
                </div>
              ) : null}

              {!isMiniMode && seekFeedback ? <div className={styles.seekFeedbackBadge}>{seekFeedback}</div> : null}

              {/* Clip Studio locale */}
              {!isMiniMode && (clipStudioOpen || clipResult || clipError) ? (
                <div className={styles.clipToast} role="dialog" aria-label="Clip Studio" onClick={(e) => e.stopPropagation()}>
                  <div className={styles.clipToastHeader}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <Scissors size={14} />
                      {clipResult ? 'Clip salvata sul PC!' : 'Clip Studio (Locale)'}
                    </span>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 24, padding: '0 6px' }}
                      onClick={() => {
                        setClipStudioOpen(false);
                        setClipResult(null);
                        setClipError('');
                      }}
                      aria-label="Chiudi Clip Studio"
                    >
                      <X size={12} />
                    </button>
                  </div>

                  {clipStudioOpen && !clipResult ? (
                    <>
                      <p style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
                        Ritaglia gli ultimi secondi dal buffer live in MP4
                        {clipBufferSec !== null ? ` · Buffer pronto: ${Math.round(clipBufferSec)}s` : ''}
                      </p>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                        {[15, 30, 60, 90, 120].map((sec) => (
                          <button
                            key={sec}
                            type="button"
                            className={clipDurationSec === sec ? 'sc-btn-primary' : 'sc-btn-secondary'}
                            style={{ height: 28, padding: '0 9px', fontSize: 12 }}
                            onClick={() => setClipDurationSec(sec)}
                            disabled={clipCreating}
                          >
                            {sec}s
                          </button>
                        ))}
                      </div>
                      <div className={styles.clipToastActions}>
                        <button
                          type="button"
                          className="sc-btn-primary"
                          style={{ height: 32, fontSize: 12, width: '100%', justifyContent: 'center' }}
                          onClick={() => void handleCreateClip(clipDurationSec)}
                          disabled={clipCreating}
                        >
                          <Scissors size={13} />
                          {clipCreating ? 'Esportazione MP4 in corso…' : `Salva ultimi ${clipDurationSec}s (.mp4)`}
                        </button>
                      </div>
                    </>
                  ) : null}

                  {clipError ? (
                    <p style={{ fontSize: 12, color: 'var(--accent-fg)', lineHeight: 1.4 }}>{clipError}</p>
                  ) : null}

                  {clipResult ? (
                    <>
                      <p style={{ fontSize: 12, color: 'var(--secondary-text-color)', wordBreak: 'break-all' }}>
                        <strong>{clipResult.file_name || clipResult.title}</strong>
                        {clipResult.duration_sec ? ` · ${clipResult.duration_sec}s` : ''}
                        {clipResult.size_bytes ? ` · ${(clipResult.size_bytes / (1024 * 1024)).toFixed(1)} MB` : ''}
                      </p>
                      <p style={{ fontSize: 11, color: 'var(--tertiary-text-color)', wordBreak: 'break-all' }}>
                        {clipResult.file_path || clipResult.clip_url}
                      </p>
                      <div className={styles.clipToastActions}>
                        {clipResult.file_path ? (
                          <>
                            <button
                              type="button"
                              className="sc-btn-primary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                if (clipResult.file_path && window.scena?.openPath) {
                                  void window.scena.openPath(clipResult.file_path);
                                }
                              }}
                            >
                              <Play size={13} />
                              Apri video
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                if (clipResult.file_path && window.scena?.showItemInFolder) {
                                  void window.scena.showItemInFolder(clipResult.file_path);
                                }
                              }}
                            >
                              <FolderOpen size={13} />
                              Cartella
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => void handleCopyClipUrl(clipResult.file_path || clipResult.clip_url)}
                            >
                              {clipCopied ? <Check size={13} /> : <Copy size={13} />}
                              {clipCopied ? 'Copiato' : 'Percorso'}
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="sc-btn-primary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => void handleCopyClipUrl(clipResult.clip_url)}
                            >
                              {clipCopied ? <Check size={13} /> : <Copy size={13} />}
                              {clipCopied ? 'Link copiato' : 'Copia link'}
                            </button>
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 30, fontSize: 12 }}
                              onClick={() => {
                                const u = clipResult.edit_url || clipResult.clip_url;
                                if (window.scena?.openExternal) window.scena.openExternal(u);
                                else window.open(u, '_blank', 'noopener,noreferrer');
                              }}
                            >
                              <ExternalLink size={13} />
                              Apri
                            </button>
                          </>
                        )}
                      </div>
                    </>
                  ) : null}
                </div>
              ) : null}

              {!isMiniMode && resumePromptSec !== null ? (
                <div className={styles.resumePromptBar} role="dialog" aria-label="Riprendi riproduzione">
                  <span className={styles.resumePromptText}>
                    Vuoi riprendere da <strong>{formatDuration(resumePromptSec)}</strong>?
                  </span>
                  <div className={styles.resumePromptActions}>
                    <button
                      type="button"
                      className="sc-btn-primary"
                      style={{ height: 30, padding: '0 12px', fontSize: 12 }}
                      onClick={() => {
                        const sec = resumePromptSec;
                        setResumePromptSec(null);
                        resumePromptPendingRef.current = false;
                        if (useYouTubeIframe) {
                          sendYtBridgeCommand({
                            cmd: 'play',
                            sec,
                            paused: false,
                            forceSeek: true,
                          });
                          ytTimeRef.current = sec;
                          ytTimeAtRef.current = Date.now();
                          setCurrentTime(sec);
                        } else if (videoRef.current) {
                          videoRef.current.currentTime = sec;
                          if (audioRef.current && streamType === 'split') {
                            audioRef.current.currentTime = sec;
                          }
                          setCurrentTime(sec);
                          videoRef.current.play().catch(() => { });
                        }
                      }}
                    >
                      Riprendi da {formatDuration(resumePromptSec)}
                    </button>
                    <button
                      type="button"
                      className="sc-btn-secondary"
                      style={{ height: 30, padding: '0 10px', fontSize: 12 }}
                      onClick={() => {
                        setResumePromptSec(null);
                        resumePromptPendingRef.current = false;
                      }}
                    >
                      Dall&apos;inizio
                    </button>
                  </div>
                </div>
              ) : null}

              {streamQuery.isLoading ? (
                <div className={styles.loadingOverlay}>Estrazione flusso video in corso…</div>
              ) : playbackError && !useYouTubeIframe && !isMiniMode ? (
                <div className={styles.loadingOverlay}>
                  <p>{playbackError}</p>
                  <button type="button" className="sc-btn-primary" onClick={() => streamQuery.refetch()}>
                    Riprova
                  </button>
                </div>
              ) : null}
            </div>

            {!isMiniMode ? (
              <div
                className={`${styles.controlsBar} ${hideFsControls ? styles.controlsBarHidden : ''}`}
                onMouseEnter={() => {
                  hudHoveringControlsRef.current = true;
                  setHudVisible(true);
                }}
                onMouseLeave={() => {
                  hudHoveringControlsRef.current = false;
                  bumpHud();
                }}
              >
                {!useYouTubeIframe ? (
                  <div className={styles.seekRow}>
                    {streamQuery.data?.isLive ? (
                      <button
                        type="button"
                        className={`${styles.livePillBtn} ${liveLatencySec !== null && liveLatencySec > 4.5 ? styles.livePillBtnBehind : ''}`}
                        onClick={() => {
                          if (!isWpGuest) snapToLiveEdge(true);
                        }}
                        disabled={isWpGuest}
                        title={
                          isWpGuest
                            ? 'Diretta sincronizzata con l’host del Watch Party'
                            : 'Clicca per riagganciare istantaneamente la diretta'
                        }
                      >
                        <span>● LIVE</span>
                        {liveLatencySec !== null ? <span>· {liveLatencySec.toFixed(1)}s</span> : null}
                      </button>
                    ) : (
                      <>
                        <span className={styles.timeText}>{formatDuration(currentTime)}</span>
                        <input
                          type="range"
                          className={styles.seekRange}
                          min={0}
                          max={duration > 0 ? duration : 100}
                          step={1}
                          value={Math.min(currentTime, duration || 100)}
                          disabled={isWpGuest}
                          tabIndex={isWpGuest ? -1 : 0}
                          style={isWpGuest ? { pointerEvents: 'none', opacity: 0.7 } : undefined}
                          onChange={(e) => {
                            if (!isWpGuest) handleSeekChange(Number(e.target.value));
                          }}
                          aria-label={
                            isWpGuest ? 'Avanzamento riproduzione (controllato dall’host)' : 'Avanzamento riproduzione'
                          }
                        />
                        <span className={styles.timeText}>{formatDuration(duration)}</span>
                      </>
                    )}
                  </div>
                ) : null}

                <div className={styles.controlsRow}>
                  <div className={styles.controlsLeft}>
                    {isWpGuest ? (
                      <span
                        style={{
                          fontSize: 12,
                          fontWeight: 600,
                          color: 'var(--accent-fg)',
                          padding: '4px 10px',
                          borderRadius: 6,
                          backgroundColor: 'var(--search-bar-color)',
                          border: '1px solid var(--border-subtle-color)',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        Sincronizzato con l’host
                      </span>
                    ) : (
                      <>
                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => handleSeekRelative(-10)}
                          title="Indietro 10s (←)"
                          aria-label="Indietro 10 secondi"
                        >
                          <RotateCcw size={14} />
                          -10s
                        </button>

                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={handleTogglePlay}
                          aria-label={isPlaying ? 'Pausa' : 'Riproduci'}
                          title={
                            streamQuery.data?.isLive && !isPlaying
                              ? 'Riprendi dalla diretta'
                              : isPlaying
                                ? 'Pausa (Spazio)'
                                : 'Riproduci (Spazio)'
                          }
                        >
                          {isPlaying ? <Pause size={15} /> : <Play size={15} />}
                          {isPlaying ? 'Pausa' : streamQuery.data?.isLive ? 'Diretta' : 'Play'}
                        </button>

                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => handleSeekRelative(streamQuery.data?.isLive ? 10 : 30)}
                          title={streamQuery.data?.isLive ? 'Avanti 10s (→)' : 'Avanti 30s (→)'}
                          aria-label={streamQuery.data?.isLive ? 'Avanti 10 secondi' : 'Avanti 30 secondi'}
                        >
                          {streamQuery.data?.isLive ? '+10s' : '+30s'}
                          <RotateCw size={14} />
                        </button>
                      </>
                    )}

                    {!useYouTubeIframe ? (
                      <>
                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => setMuted(!muted)}
                          aria-label={muted ? 'Riattiva audio' : 'Disattiva audio'}
                        >
                          {muted || volume === 0 ? <VolumeX size={15} /> : <Volume2 size={15} />}
                        </button>

                        <input
                          type="range"
                          className={styles.volumeRange}
                          min={0}
                          max={1}
                          step={0.05}
                          value={muted ? 0 : volume}
                          onChange={(e) => {
                            const v = Number(e.target.value);
                            setVolume(v);
                            if (v > 0 && muted) setMuted(false);
                          }}
                          aria-label="Volume"
                        />
                      </>
                    ) : null}
                  </div>

                  <div className={styles.controlsRight}>
                    {!useYouTubeIframe && hlsLevels.length > 1 ? (
                      <select
                        className={styles.select}
                        aria-label="Qualità video"
                        value={activeHlsLevel}
                        onChange={(e) => {
                          const lvl = Number(e.target.value);
                          setActiveHlsLevel(lvl);
                          if (hlsRef.current) hlsRef.current.currentLevel = lvl;
                        }}
                      >
                        <option value={-1}>Qualità: Auto</option>
                        {hlsLevels.map((l) => (
                          <option key={l.index} value={l.index}>
                            {l.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    {!useYouTubeIframe && hlsLevels.length <= 1 && (streamQuery.data?.explicitQualities.length || 0) > 1 ? (
                      <select
                        className={styles.select}
                        aria-label="Qualità o feed"
                        value={
                          target.source === 'youtube'
                            ? youtubeOverrideUrl || streamQuery.data?.activeQualityValue || ''
                            : streamQuery.data?.activeQualityValue || ''
                        }
                        onChange={(e) => {
                          const val = e.target.value;
                          if (target.source === 'twitch') {
                            setPreferredTwitchQuality(val);
                          } else if (target.source === 'sport') {
                            setSelectedSportStreamIndex(Number(val) || 0);
                          } else if (target.source === 'youtube') {
                            setYoutubeOverrideUrl(val);
                          }
                        }}
                      >
                        {streamQuery.data?.explicitQualities.map((q) => (
                          <option key={q.label} value={q.value}>
                            {q.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    {!useYouTubeIframe && audioTracks.length > 1 ? (
                      <select
                        className={styles.select}
                        aria-label="Traccia audio"
                        value={activeAudioTrack}
                        onChange={(e) => {
                          const idx = Number(e.target.value);
                          setActiveAudioTrack(idx);
                          if (hlsRef.current) hlsRef.current.audioTrack = idx;
                        }}
                      >
                        {audioTracks.map((tr) => (
                          <option key={tr.index} value={tr.index}>
                            Audio: {tr.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    {!useYouTubeIframe && subtitleTracks.length > 0 ? (
                      <select
                        className={styles.select}
                        aria-label="Sottotitoli"
                        value={activeSubtitleTrack}
                        onChange={(e) => {
                          const idx = Number(e.target.value);
                          setActiveSubtitleTrack(idx);
                          if (hlsRef.current) hlsRef.current.subtitleTrack = idx;
                        }}
                      >
                        <option value={-1}>Sottotitoli: Off</option>
                        {subtitleTracks.map((tr) => (
                          <option key={tr.index} value={tr.index}>
                            Sub: {tr.label}
                          </option>
                        ))}
                      </select>
                    ) : null}

                    <button
                      type="button"
                      className={`${styles.ctrlBtn} ${isBookmarked ? styles.ctrlBtnActive : ''}`}
                      onClick={handleToggleBookmark}
                    >
                      <Bookmark size={14} fill={isBookmarked ? 'currentColor' : 'none'} />
                      {isTwitchVod
                        ? isBookmarked
                          ? 'VOD salvato'
                          : 'Salva VOD'
                        : isBookmarked
                          ? 'Salvato'
                          : 'Salva'}
                    </button>

                    <button
                      type="button"
                      className={`${styles.ctrlBtn} ${castSession?.active ? styles.ctrlBtnActive : ''}`}
                      onClick={() => setShowCastModal(true)}
                      disabled={!effectiveUrl && !youtubeEmbedSrc}
                      title={
                        castSession?.active
                          ? `In trasmissione su ${castSession.device_name}`
                          : 'Trasmetti su Chromecast, Smart TV, Firestick, Kodi o rete locale'
                      }
                    >
                      <Cast size={14} />
                      {castSession?.active ? 'In trasmissione' : 'Trasmetti'}
                    </button>

                    <button
                      type="button"
                      className={`${styles.wpMiniPill} ${wpState?.connected ? styles.wpMiniPillActive : ''}`}
                      onClick={() => navigate('/watch-party')}
                    >
                      <Users size={14} />
                      {wpState?.connected ? `${wpState.peers.length} in stanza` : 'WatchParty'}
                    </button>

                    {wpState?.connected ? (
                      <button
                        type="button"
                        className={`${styles.ctrlBtn} ${showWpChat ? styles.ctrlBtnActive : ''}`}
                        onClick={() => setShowWpChat((v) => !v)}
                        title="Chat WatchParty"
                      >
                        <MessageSquare size={14} />
                        Chat WP
                      </button>
                    ) : null}

                    {target.source === 'twitch' ? (
                      <>
                        {isTwitchLive ? (
                          <button
                            type="button"
                            className={`${styles.ctrlBtn} ${clipStudioOpen ? styles.ctrlBtnActive : ''}`}
                            onClick={handleToggleClipStudio}
                            disabled={clipCreating}
                            title="Clip Studio locale (salva ultimi 15s-120s in MP4)"
                          >
                            <Scissors size={14} />
                            {clipCreating ? 'Esporto…' : 'Clip'}
                          </button>
                        ) : null}
                        {isTwitchVod ? (
                          <button
                            type="button"
                            className={styles.ctrlBtn}
                            onClick={() =>
                              navigate(
                                buildPlayerUrl({
                                  source: 'twitch',
                                  mediaId: target.mediaId,
                                  title: target.mediaId,
                                  coverUrl: target.coverUrl,
                                })
                              )
                            }
                            title="Torna alla diretta del canale"
                          >
                            <Radio size={14} />
                            Live
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className={`${styles.ctrlBtn} ${showTwitchVodsDrawer ? styles.ctrlBtnActive : ''}`}
                          onClick={handleToggleTwitchVods}
                          title="Sfoglia i VOD di questo canale"
                        >
                          <Film size={14} />
                          VOD
                        </button>
                        {isTwitchLive ? (
                          <button
                            type="button"
                            className={`${styles.ctrlBtn} ${showTwitchChat ? styles.ctrlBtnActive : ''}`}
                            onClick={() => setShowTwitchChat((v) => !v)}
                            title="Mostra/nascondi chat live Twitch"
                          >
                            <MessageSquare size={14} />
                            Chat
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className={styles.ctrlBtn}
                          onClick={() => setShowTwixySettings(true)}
                          title="Impostazioni Twixy (Qualità, Proxy Ad-Free, Chat & Emote)"
                          aria-label="Impostazioni Twixy"
                        >
                          <Settings size={14} />
                        </button>
                      </>
                    ) : null}

                    <button
                      type="button"
                      className={`${styles.ctrlBtn} ${isPip ? styles.ctrlBtnActive : ''}`}
                      onClick={() => void handleTogglePip(false)}
                      title="Picture-in-Picture di sistema (tasto P)"
                      aria-label="Picture-in-Picture"
                    >
                      <PictureInPicture2 size={15} />
                      PiP
                    </button>

                    <button
                      type="button"
                      className={styles.ctrlBtn}
                      onClick={handleToggleFullscreen}
                      aria-label={isFullscreen ? 'Esci da schermo intero' : 'Schermo intero'}
                      title={isFullscreen ? 'Esci da schermo intero (F)' : 'Schermo intero (F)'}
                    >
                      {isFullscreen ? <Minimize size={15} /> : <Maximize size={15} />}
                    </button>

                    <span className={styles.controlsDivider} aria-hidden="true" />

                    <button
                      type="button"
                      className={styles.closePlayerBtn}
                      onClick={handleClosePlayback}
                      title="Ferma e chiudi il player (senza mini-player)"
                      aria-label="Chiudi video"
                    >
                      <X size={14} />
                      <span>Chiudi</span>
                    </button>
                  </div>
                </div>
              </div>
            ) : null}
          </div>

          {!isMiniMode && isTwitchLive && showTwitchChat ? (
            <TwitchChatPanel channel={target.mediaId} onOpenSettings={() => setShowTwixySettings(true)} />
          ) : null}

          {!isMiniMode && wpState?.connected && showWpChat ? (
            <aside className={`ft-card ${styles.wpChatPanel}`} aria-label="Chat WatchParty">
              <h2>Chat WatchParty ({wpState.peers.length})</h2>
              <div className={styles.wpChatMessages}>
                {(wpState.chat_messages || []).length === 0 ? (
                  <p className={styles.sourceMeta}>Nessun messaggio ancora nella stanza.</p>
                ) : (
                  (wpState.chat_messages || []).map((m) => (
                    <div key={m.id}>
                      <strong style={{ color: m.is_leader ? 'var(--accent-fg)' : 'var(--primary-text-color)' }}>
                        {m.nick}:{' '}
                      </strong>
                      <span>{m.text}</span>
                    </div>
                  ))
                )}
              </div>
              <form className={styles.wpChatForm} onSubmit={handleSendWpChat}>
                <input
                  type="text"
                  className={styles.wpChatInput}
                  value={wpChatDraft}
                  onChange={(e) => setWpChatDraft(e.target.value)}
                  placeholder="Scrivi nella stanza…"
                  maxLength={500}
                />
                <button
                  type="submit"
                  className="sc-btn-primary"
                  style={{ height: 32, padding: '0 10px' }}
                  disabled={!wpChatDraft.trim()}
                >
                  <Send size={13} />
                </button>
              </form>
            </aside>
          ) : null}

          {!isMiniMode ? (
            <>
              <TwixySettingsModal open={showTwixySettings} onClose={() => setShowTwixySettings(false)} />
              <YouTubeAuthModal
                open={showYtAuthModal}
                onClose={() => {
                  setShowYtAuthModal(false);
                  setYtAuthModalReason(undefined);
                }}
                reason={ytAuthModalReason}
                onSuccess={() => {
                  setYoutubeUseEmbedFallback(false);
                  streamQuery.refetch();
                  ytEngagementQuery.refetch();
                  ytCommentsQuery.refetch();
                }}
              />
              {showCastModal && castMediaPayload ? (
                <CastModal
                  media={castMediaPayload}
                  activeSession={castSession}
                  onSessionChange={setCastSession}
                  onClose={() => setShowCastModal(false)}
                />
              ) : null}
            </>
          ) : null}
        </div>
      )}

      {!isMiniMode && ((isTwitchOffline && showTwitchVodsFallback) || (target.source === 'twitch' && showTwitchVodsDrawer)) ? (
        <section ref={vodSectionRef} className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>VOD disponibili di {target.mediaId}</h2>
            {showTwitchVodsDrawer ? (
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 28, padding: '0 8px', fontSize: 12 }}
                onClick={() => setShowTwitchVodsDrawer(false)}
              >
                <X size={13} />
                Chiudi VOD
              </button>
            ) : null}
          </div>
          {twitchVodsQuery.isLoading ? (
            <p className={styles.sourceMeta}>Caricamento VOD…</p>
          ) : (twitchVodsQuery.data?.vods.length || 0) === 0 ? (
            <p className={styles.sourceMeta}>Nessun VOD pubblico trovato per questo canale.</p>
          ) : (
            <div className={styles.vodGrid}>
              {twitchVodsQuery.data?.vods.map((vod) => {
                const vodBmId = `twitch:vod:${vod.id}`;
                const vodSaved = savedBookmarkIds.has(vodBmId);
                return (
                  <MediaCard
                    key={vod.id}
                    title={vod.title}
                    subtitle={vod.game || vod.display_name}
                    meta={vod.created_at}
                    thumbnailUrl={vod.thumbnail_url}
                    badgeText={formatDuration(vod.duration)}
                    isBookmarked={vodSaved}
                    onToggleBookmark={() => {
                      if (vodSaved) {
                        removeBookmark.mutate(vodBmId);
                      } else {
                        upsertBookmark.mutate({
                          id: vodBmId,
                          source: 'twitch',
                          media_id: target.mediaId,
                          title: vod.title,
                          aspect: '16:9',
                          cover_url: vod.thumbnail_url,
                          duration_sec: vod.duration,
                          category: 'saved',
                          extra: {
                            vodId: vod.id,
                            channel: target.mediaId,
                            displayName: vod.display_name,
                            game: vod.game,
                            createdAt: vod.created_at,
                            kind: 'vod',
                          },
                        });
                      }
                    }}
                    onOpen={() => {
                      setShowTwitchVodsDrawer(false);
                      navigate(
                        buildPlayerUrl({
                          source: 'twitch',
                          mediaId: target.mediaId,
                          vodId: vod.id,
                          title: vod.title,
                          subtitle: `${vod.display_name || target.mediaId} · VOD Twitch`,
                          coverUrl: vod.thumbnail_url,
                        })
                      );
                    }}
                  />
                );
              })}
            </div>
          )}
        </section>
      ) : null}

      {!isMiniMode ? (
        <section className={`ft-card ${styles.metaCard}`}>
          <div className={styles.metaTop}>
            <div className={styles.metaTextCol}>
              <h1>{streamQuery.data?.title || target.title}</h1>
              <p className={styles.sourceMeta}>
                {getSourceLabel(target.source)}
                {target.source === 'youtube' && (streamQuery.data?.channelId || streamQuery.data?.subtitle || target.subtitle) ? (
                  <>
                    {' · '}
                    <button
                      type="button"
                      className="sc-btn-link"
                      style={{ fontSize: 'inherit', padding: 0 }}
                      onClick={() =>
                        navigate(
                          `/youtube?channel=${encodeURIComponent(
                            streamQuery.data?.channelId || streamQuery.data?.subtitle || target.subtitle || ''
                          )}`
                        )
                      }
                      title="Apri il profilo del canale YouTube"
                    >
                      {streamQuery.data?.subtitle || target.subtitle}
                    </button>
                  </>
                ) : streamQuery.data?.subtitle ? (
                  ` · ${streamQuery.data.subtitle}`
                ) : target.subtitle ? (
                  ` · ${target.subtitle}`
                ) : (
                  ''
                )}
              </p>
            </div>

            {target.source === 'youtube' ? (
              <div className={styles.ytActionsRow}>
                <div className={styles.ytRateGroup} role="group" aria-label="Valutazione video YouTube">
                  <button
                    type="button"
                    className={`${styles.ytRateBtn} ${currentYtRating === 'like' ? styles.ytRateBtnActive : ''}`}
                    onClick={() => handleRateYouTube('like')}
                    disabled={rateVideo.isPending}
                    title="Mi piace"
                    aria-pressed={currentYtRating === 'like'}
                  >
                    <ThumbsUp size={15} fill={currentYtRating === 'like' ? 'currentColor' : 'none'} />
                    <span>{ytEngagementQuery.data?.like_count_text || 'Mi piace'}</span>
                  </button>
                  <span className={styles.ytRateDivider} aria-hidden="true" />
                  <button
                    type="button"
                    className={`${styles.ytRateBtn} ${currentYtRating === 'dislike' ? styles.ytRateBtnActive : ''}`}
                    onClick={() => handleRateYouTube('dislike')}
                    disabled={rateVideo.isPending}
                    title="Non mi piace"
                    aria-label="Non mi piace"
                    aria-pressed={currentYtRating === 'dislike'}
                  >
                    <ThumbsDown size={15} fill={currentYtRating === 'dislike' ? 'currentColor' : 'none'} />
                  </button>
                </div>
              </div>
            ) : null}

            {canTrackReleases ? (
              <button
                type="button"
                className={isTrackingReleases ? 'sc-btn-primary' : 'sc-btn-secondary'}
                style={{ height: 32, fontSize: 12, flexShrink: 0 }}
                onClick={handleToggleTrackReleases}
                title="Traccia nuove uscite ed episodi nella sezione Bookmark"
              >
                {isTrackingReleases ? <BellRing size={14} /> : <Bell size={14} />}
                {isTrackingReleases ? 'Tracking attivo' : 'Segui nuovi episodi'}
              </button>
            ) : null}
          </div>

          {ytRatingErr ? (
            <p style={{ fontSize: 12, color: 'var(--destructive-color)' }}>{ytRatingErr}</p>
          ) : null}

          {streamQuery.data?.description || scDetailQuery.data?.title?.plot ? (
            <p className={styles.description}>
              {streamQuery.data?.description || scDetailQuery.data?.title?.plot}
            </p>
          ) : null}
        </section>
      ) : null}

      {/* Commenti YouTube (lettura e pubblicazione) */}
      {!isMiniMode && target.source === 'youtube' ? (
        <section className={`ft-card ${styles.commentsSection}`} aria-label="Commenti YouTube">
          <div className={styles.commentsHeader}>
            <h2>
              Commenti
              {ytCommentsQuery.data?.total_text
                ? ` (${ytCommentsQuery.data.total_text})`
                : allYtComments.length > 0
                  ? ` (${allYtComments.length})`
                  : ''}
            </h2>
            {!ytAuthenticated ? (
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 30, fontSize: 12 }}
                onClick={() => {
                  setYtAuthModalReason('Accedi al tuo account YouTube per commentare e mettere Mi piace.');
                  setShowYtAuthModal(true);
                }}
              >
                Accedi per commentare
              </button>
            ) : null}
          </div>

          <form className={styles.commentForm} onSubmit={handlePostComment}>
            <input
              type="text"
              className={styles.commentInput}
              value={commentDraft}
              onChange={(e) => setCommentDraft(e.target.value)}
              placeholder={
                ytAuthenticated
                  ? 'Aggiungi un commento pubblico su YouTube…'
                  : 'Accedi a YouTube per scrivere un commento…'
              }
              maxLength={2000}
              disabled={postComment.isPending}
            />
            <button
              type="submit"
              className="sc-btn-primary"
              style={{ height: 36 }}
              disabled={postComment.isPending || !commentDraft.trim()}
            >
              <Send size={14} />
              {postComment.isPending ? 'Invio…' : 'Commenta'}
            </button>
          </form>

          {commentNotice ? (
            <p style={{ fontSize: 12, color: postComment.isError ? 'var(--destructive-color)' : 'var(--accent-fg)' }}>
              {commentNotice}
            </p>
          ) : null}

          {ytCommentsQuery.isLoading ? (
            <p className={styles.sourceMeta}>Caricamento commenti…</p>
          ) : ytCommentsQuery.error ? (
            <p className={styles.sourceMeta}>
              Impossibile caricare i commenti per questo video.
            </p>
          ) : allYtComments.length === 0 ? (
            <p className={styles.sourceMeta}>Nessun commento disponibile per questo video.</p>
          ) : (
            <div className={styles.commentsList}>
              {allYtComments.map((c) => (
                <div key={c.id} className={styles.commentRow}>
                  {c.avatar_url ? (
                    <img className={styles.commentAvatar} src={c.avatar_url} alt={c.author} loading="lazy" />
                  ) : (
                    <div className={styles.commentAvatar} />
                  )}
                  <div className={styles.commentBody}>
                    <div className={styles.commentMeta}>
                      <button
                        type="button"
                        className={styles.commentAuthorBtn}
                        onClick={() => {
                          if (c.author_id || c.author) {
                            navigate(`/youtube?channel=${encodeURIComponent(c.author_id || c.author)}`);
                          }
                        }}
                      >
                        {c.author}
                      </button>
                      {c.published_text ? <span>{c.published_text}</span> : null}
                      {c.is_pinned ? <span className={styles.pinnedTag}>Fissato</span> : null}
                    </div>
                    <p className={styles.commentText}>{c.text}</p>
                    {c.likes_text || (c.reply_count && c.reply_count > 0) ? (
                      <span className={styles.commentLikes}>
                        {c.likes_text ? (
                          <>
                            <ThumbsUp size={11} />
                            <span>{c.likes_text}</span>
                          </>
                        ) : null}
                        {c.reply_count && c.reply_count > 0 ? (
                          <span> · {c.reply_count} risposte</span>
                        ) : null}
                      </span>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {!isMiniMode && target.source === 'movies_tv' && scDetailQuery.data?.title?.seasons && scDetailQuery.data.title.seasons.length > 0 ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>Episodi</h2>
            <select
              className={styles.select}
              aria-label="Seleziona stagione"
              value={target.seasonNumber || scDetailQuery.data.title.current_season || 1}
              onChange={(e) => {
                const sn = Number(e.target.value);
                navigate(
                  buildPlayerUrl({
                    ...target,
                    mediaType: 'tv',
                    seasonNumber: sn,
                    episodeId: undefined,
                    episodeNumber: undefined,
                  })
                );
              }}
            >
              {scDetailQuery.data.title.seasons.map((s) => (
                <option key={s.id} value={s.number}>
                  {s.name || `Stagione ${s.number}`} ({s.episodes_count} ep.)
                </option>
              ))}
            </select>
          </div>

          <div className={styles.episodeGrid}>
            {scDetailQuery.data.title.episodes.map((ep) => {
              const active = ep.id === target.episodeId;
              const sn = target.seasonNumber || scDetailQuery.data.title.current_season || 1;
              return (
                <button
                  key={ep.id}
                  type="button"
                  className={`${styles.episodeBtn} ${active ? styles.episodeBtnActive : ''}`}
                  onClick={() =>
                    navigate(
                      buildPlayerUrl({
                        ...target,
                        mediaType: 'tv',
                        seasonNumber: sn,
                        episodeId: ep.id,
                        episodeNumber: ep.number,
                        subtitle: `S${String(sn).padStart(2, '0')} E${String(ep.number).padStart(2, '0')} · ${ep.name}`,
                      })
                    )
                  }
                >
                  <span className={styles.episodeNum}>
                    S{String(sn).padStart(2, '0')} E{String(ep.number).padStart(2, '0')}
                  </span>
                  <span className={styles.episodeTitle}>{ep.name}</span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {!isMiniMode && target.source === 'anime' && (animeEpisodesQuery.data?.episodes.length || 0) > 0 ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <div className={styles.episodeHeader}>
            <h2>Episodi ({animeEpisodesQuery.data?.episodes.length})</h2>
            <select
              className={styles.select}
              aria-label="Lingua anime"
              value={target.lang || 'SUB_ITA'}
              onChange={(e) =>
                navigate(
                  buildPlayerUrl({
                    ...target,
                    lang: e.target.value,
                  })
                )
              }
            >
              <option value="SUB_ITA">SUB ITA</option>
              <option value="DUB_ITA">DUB ITA</option>
            </select>
          </div>

          <div className={styles.episodeGrid}>
            {animeEpisodesQuery.data?.episodes.map((ep) => {
              const active = ep.number === (target.episodeNumber || 1);
              return (
                <button
                  key={ep.id || ep.number}
                  type="button"
                  className={`${styles.episodeBtn} ${active ? styles.episodeBtnActive : ''}`}
                  onClick={() =>
                    navigate(
                      buildPlayerUrl({
                        ...target,
                        episodeNumber: ep.number,
                        mediaId: `${target.slug || target.mediaId.split(':')[0]}:${ep.number}`,
                      })
                    )
                  }
                >
                  <span className={styles.episodeNum}>Episodio {ep.number}</span>
                  <span className={styles.episodeTitle}>{ep.title}</span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {!isMiniMode && target.source === 'sport' && sportDetails && (sportDetails.stats.length > 0 || sportDetails.events.length > 0) ? (
        <section className={`ft-card ${styles.episodeSection}`}>
          <h2>Statistiche &amp; Cronaca Live (VAZN)</h2>
          {sportDetails.stats.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {sportDetails.stats.slice(0, 12).map((st, idx) => (
                <div
                  key={idx}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '64px 1fr 64px',
                    gap: 8,
                    padding: '6px 10px',
                    borderRadius: 4,
                    backgroundColor: 'var(--search-bar-color)',
                    fontSize: 12,
                  }}
                >
                  <strong className="tabular-nums">{String(st.home ?? st.home_value ?? '-')}</strong>
                  <span style={{ textAlign: 'center', color: 'var(--secondary-text-color)' }}>
                    {String(st.name ?? st.label ?? st.type ?? 'Stat')}
                  </span>
                  <strong className="tabular-nums" style={{ textAlign: 'right' }}>
                    {String(st.away ?? st.away_value ?? '-')}
                  </strong>
                </div>
              ))}
            </div>
          ) : null}
          {sportDetails.events.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
              {sportDetails.events.slice(0, 15).map((ev, idx) => (
                <div
                  key={idx}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '5px 8px',
                    borderRadius: 4,
                    backgroundColor: 'var(--search-bar-color)',
                    fontSize: 12,
                  }}
                >
                  <span className="tabular-nums" style={{ color: 'var(--accent-fg)', minWidth: 34 }}>
                    {String(ev.minute ?? ev.time ?? '')}
                  </span>
                  <strong>{String(ev.player ?? ev.text ?? ev.type ?? 'Evento')}</strong>
                  <span style={{ marginLeft: 'auto', color: 'var(--tertiary-text-color)' }}>
                    {String(ev.type ?? ev.kind ?? '')}
                  </span>
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}

      {!isMiniMode && streamQuery.error ? (
        <TwixySettingsModal open={showTwixySettings} onClose={() => setShowTwixySettings(false)} />
      ) : null}
    </div>
  );
}

==================== FILE: src\modules\youtube\components\YouTubeAuthModal.tsx ====================
import { type FormEvent, useEffect, useState } from 'react';
import { Check, Copy, ExternalLink, KeyRound, RefreshCw, ShieldCheck, X } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IYouTubeDeviceAuthStart } from '@/shared/types/scena.types';
import { youtubeKeys } from '../hooks/youtubeKeys';

interface IYouTubeAuthModalProps {
  open: boolean;
  onClose: () => void;
  onSuccess?: () => void;
  reason?: string;
}

export function YouTubeAuthModal({ open, onClose, onSuccess, reason }: IYouTubeAuthModalProps) {
  const queryClient = useQueryClient();
  const [flow, setFlow] = useState<IYouTubeDeviceAuthStart | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);

  // Login manuale da F12 (Cookie o Token OAuth, stile Twixy)
  const [manualAuthInput, setManualAuthInput] = useState('');
  const [manualBusy, setManualBusy] = useState(false);
  const [manualError, setManualError] = useState('');

  const startFlow = async () => {
    setLoading(true);
    setError('');
    setCopied(false);
    setFlow(null);
    try {
      const res = await scenaClient.startYouTubeDeviceAuth();
      setFlow(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Impossibile generare il codice YouTube.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) {
      setFlow(null);
      setError('');
      setCopied(false);
      setManualAuthInput('');
      setManualError('');
      setManualBusy(false);
      return;
    }
    void startFlow();
  }, [open]);

  useEffect(() => {
    if (!open || !flow?.user_code) return;
    const intervalMs = Math.max(3500, (flow.interval || 5) * 1000);
    const timer = window.setInterval(async () => {
      try {
        const res = await scenaClient.pollYouTubeDeviceAuth();
        if (res.status === 'authorized') {
          window.clearInterval(timer);
          await queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
          onSuccess?.();
          onClose();
        } else if (res.status === 'expired') {
          window.clearInterval(timer);
          setFlow(null);
          setError('Codice scaduto. Genera un nuovo codice oppure usa il login F12 qui sotto.');
        } else if (res.status === 'error') {
          window.clearInterval(timer);
          setFlow(null);
          setError(res.message || 'Errore durante l’autenticazione YouTube.');
        }
      } catch {
        // Continua polling fino alla scadenza
      }
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [open, flow, queryClient, onClose, onSuccess]);

  if (!open) return null;

  const handleCopyAndOpen = async () => {
    if (!flow) return;
    try {
      if (window.scena?.copyText) {
        await window.scena.copyText(flow.user_code);
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(flow.user_code);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // ignora
    }
    const targetUrl = flow.verification_url || 'https://www.google.com/device';
    if (window.scena?.openExternal) {
      await window.scena.openExternal(targetUrl);
    } else {
      window.open(targetUrl, '_blank', 'noopener,noreferrer');
    }
  };

  const handleOpenYouTube = () => {
    const url = 'https://www.youtube.com';
    if (window.scena?.openExternal) {
      void window.scena.openExternal(url);
    } else {
      window.open(url, '_blank', 'noopener,noreferrer');
    }
  };

  const handleManualSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const raw = manualAuthInput.trim();
    if (!raw || manualBusy) return;
    setManualBusy(true);
    setManualError('');
    try {
      await scenaClient.loginYouTubeWithToken(raw);
      await queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
      setManualAuthInput('');
      onSuccess?.();
      onClose();
    } catch (err) {
      setManualError(err instanceof Error ? err.message : 'Cookie o token YouTube non valido.');
    } finally {
      setManualBusy(false);
    }
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        backgroundColor: 'rgba(0,0,0,0.68)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 90,
        padding: 16,
      }}
      onClick={onClose}
      role="presentation"
    >
      <div
        className="ft-card"
        style={{
          width: '100%',
          maxWidth: 490,
          maxHeight: '90vh',
          overflowY: 'auto',
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
        }}
        role="dialog"
        aria-modal="true"
        aria-label="Accedi a YouTube"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={18} style={{ color: 'var(--accent-fg)' }} />
            <h2>Accedi a YouTube</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Chiudi"
            style={{ background: 'transparent', border: 'none', color: 'var(--tertiary-text-color)', cursor: 'pointer' }}
          >
            <X size={16} />
          </button>
        </div>

        <p style={{ fontSize: 13, color: 'var(--secondary-text-color)', lineHeight: 1.45 }}>
          {reason ||
            'Collega il tuo account YouTube per sincronizzare i canali seguiti, aggiornare la cronologia su YouTube, mettere Mi piace/Non mi piace, commentare e sbloccare i video +18.'}
        </p>

        {/* Metodo 1: Codice dispositivo */}
        {loading ? (
          <div style={{ padding: '14px 0', textAlign: 'center', color: 'var(--secondary-text-color)', fontSize: 13 }}>
            Generazione codice dispositivo YouTube…
          </div>
        ) : flow ? (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 10,
              padding: 14,
              borderRadius: 8,
              backgroundColor: 'var(--search-bar-color)',
              border: '1px solid var(--border-subtle-color)',
            }}
          >
            <span style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
              1. Inserisci questo codice su <strong>{flow.verification_url.replace(/^https?:\/\//, '')}</strong>
            </span>
            <div
              style={{
                fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
                fontSize: 24,
                fontWeight: 700,
                letterSpacing: '0.12em',
                color: 'var(--primary-text-color)',
                padding: '6px 14px',
                borderRadius: 6,
                backgroundColor: 'var(--card-bg-color)',
                border: '1px solid var(--border-subtle-color)',
                userSelect: 'all',
              }}
            >
              {flow.user_code}
            </div>
            <button type="button" className="sc-btn-primary" onClick={handleCopyAndOpen} style={{ width: '100%', justifyContent: 'center' }}>
              {copied ? <Check size={14} /> : <Copy size={14} />}
              {copied ? 'Codice copiato! Apro google.com/device…' : 'Copia codice e apri google.com/device'}
              <ExternalLink size={13} />
            </button>
            <span style={{ fontSize: 11, color: 'var(--tertiary-text-color)', display: 'flex', alignItems: 'center', gap: 6 }}>
              <ShieldCheck size={13} />
              In attesa di conferma dal browser…
            </span>
          </div>
        ) : null}

        {error ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <p style={{ fontSize: 12, color: 'var(--destructive-color)' }}>{error}</p>
            <button type="button" className="sc-btn-secondary" onClick={startFlow}>
              <RefreshCw size={13} />
              Rigenera codice dispositivo
            </button>
          </div>
        ) : null}

        {/* Metodo 2: Auth Cookie / Token da F12 (stile Twixy) */}
        <form
          onSubmit={handleManualSubmit}
          style={{
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            paddingTop: 12,
            borderTop: '1px solid var(--border-subtle-color)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <label htmlFor="yt-f12-auth-input" style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--primary-text-color)' }}>
              Oppure accedi con Auth Cookie / Token da F12 (come Twixy)
            </label>
            <button
              type="button"
              className="sc-btn-link"
              style={{ fontSize: 11.5 }}
              onClick={handleOpenYouTube}
            >
              Apri youtube.com ↗
            </button>
          </div>

          <p style={{ fontSize: 11.5, color: 'var(--tertiary-text-color)', lineHeight: 1.45, margin: 0 }}>
            Su <strong>youtube.com</strong> (meglio in finestra in incognito loggata) premi <strong>F12</strong> →{' '}
            <strong>Rete (Network)</strong> → clicca una richiesta verso <code>youtube.com</code> →{' '}
            <strong>Intestazioni richiesta</strong> → copia il valore di <strong><code>cookie</code></strong> (o <em>Copy as cURL</em>) e incollalo qui:
          </p>

          <div style={{ display: 'flex', gap: 8 }}>
            <input
              id="yt-f12-auth-input"
              type="password"
              value={manualAuthInput}
              onChange={(e) => {
                setManualAuthInput(e.target.value);
                if (manualError) setManualError('');
              }}
              placeholder="Incolla header cookie di youtube.com o token OAuth…"
              disabled={manualBusy}
              style={{
                flex: 1,
                minWidth: 0,
                height: 36,
                padding: '0 10px',
                borderRadius: 6,
                border: '1px solid var(--border-subtle-color)',
                backgroundColor: 'var(--search-bar-color)',
                color: 'var(--primary-text-color)',
                fontSize: 12.5,
              }}
            />
            <button
              type="submit"
              className="sc-btn-secondary"
              style={{ height: 36, whiteSpace: 'nowrap' }}
              disabled={manualBusy || !manualAuthInput.trim()}
            >
              {manualBusy ? 'Verifico…' : 'Connetti'}
            </button>
          </div>

          {manualError ? (
            <p style={{ fontSize: 12, color: 'var(--destructive-color)', margin: 0 }}>{manualError}</p>
          ) : null}
        </form>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="sc-btn-secondary" onClick={onClose}>
            Annulla
          </button>
        </div>
      </div>
    </div>
  );
}

==================== FILE: src\modules\youtube\hooks\useYouTube.ts ====================
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  IYouTubeChannelSummary,
  IYouTubeFreeTubeSettings,
  IYouTubeStoreState,
  IYouTubeVideo,
  YouTubeContentTab,
  YouTubeRating,
} from '@/shared/types/scena.types';
import { youtubeKeys } from './youtubeKeys';

export function useYouTubeState() {
  return useQuery({
    queryKey: youtubeKeys.state(),
    queryFn: () => scenaClient.getYouTubeState(),
    staleTime: 30_000,
  });
}

export function useYouTubeFeed(
  query: string,
  tab: YouTubeContentTab = 'videos',
  enabled = true,
  region = 'IT'
) {
  const q = query.trim();
  return useQuery({
    queryKey: q ? youtubeKeys.search(q, tab) : youtubeKeys.home(tab, region),
    queryFn: () => (q ? scenaClient.searchYouTube(q, tab) : scenaClient.getYouTubeHome(tab)),
    enabled,
    staleTime: 120_000,
  });
}

export function useYouTubeSubscriptionsFeed(tab: YouTubeContentTab, hasSubscriptions: boolean, enabled = true) {
  return useQuery({
    queryKey: youtubeKeys.subsFeed(tab),
    queryFn: () => scenaClient.getYouTubeSubscriptionsFeed(tab, false),
    enabled: enabled && hasSubscriptions,
    staleTime: 120_000,
  });
}

export function useYouTubeChannel(channelId: string, tab: YouTubeContentTab, enabled = true) {
  return useQuery({
    queryKey: youtubeKeys.channel(channelId, tab),
    queryFn: () => scenaClient.getYouTubeChannel(channelId, tab),
    enabled: enabled && Boolean(channelId),
    staleTime: 120_000,
  });
}

export function useYouTubeChannelSearch(query: string, enabled = true) {
  const q = query.trim();
  return useQuery({
    queryKey: youtubeKeys.search(q, 'channels'),
    queryFn: () => scenaClient.searchYouTube(q, 'channels'),
    enabled: enabled && Boolean(q),
    staleTime: 120_000,
  });
}

export function useYouTubeVideoEngagement(videoId: string, enabled = true) {
  return useQuery({
    queryKey: [...youtubeKeys.all, 'engagement', videoId] as const,
    queryFn: () => scenaClient.getYouTubeVideoEngagement(videoId),
    enabled: enabled && Boolean(videoId),
    staleTime: 30_000,
  });
}

export function useYouTubeComments(videoId: string, enabled = true) {
  return useQuery({
    queryKey: [...youtubeKeys.all, 'comments', videoId] as const,
    queryFn: () => scenaClient.getYouTubeComments(videoId),
    enabled: enabled && Boolean(videoId),
    staleTime: 60_000,
  });
}

export function useYouTubeMutations() {
  const queryClient = useQueryClient();
  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: youtubeKeys.state() });
  };

  const toggleSubscription = useMutation({
    mutationFn: (channel: IYouTubeChannelSummary) => scenaClient.toggleYouTubeSubscription(channel),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, subscriptions: res.subscriptions } : prev
      );
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const syncAccountSubscriptions = useMutation({
    mutationFn: () => scenaClient.syncYouTubeAccountSubscriptions(),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, subscriptions: res.subscriptions, account_subscriptions: res.subscriptions } : prev
      );
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const createPlaylist = useMutation({
    mutationFn: (name: string) => scenaClient.createYouTubePlaylist(name),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, playlists: res.playlists } : prev
      );
      invalidateAll();
    },
  });

  const deletePlaylist = useMutation({
    mutationFn: (id: string) => scenaClient.deleteYouTubePlaylist(id),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, playlists: res.playlists } : prev
      );
      invalidateAll();
    },
  });

  const togglePlaylistVideo = useMutation({
    mutationFn: (vars: { playlistId: string; video: IYouTubeVideo }) =>
      scenaClient.toggleYouTubePlaylistVideo(vars.playlistId, vars.video),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, playlists: res.playlists } : prev
      );
      invalidateAll();
    },
  });

  const clearHistory = useMutation({
    mutationFn: (videoId?: string) => scenaClient.clearYouTubeHistory(videoId || ''),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, history: res.history } : prev
      );
      invalidateAll();
    },
  });

  const updateSettings = useMutation({
    mutationFn: (patch: Partial<IYouTubeFreeTubeSettings>) => scenaClient.updateYouTubeSettings(patch),
    onSuccess: (_data, vars) => {
      invalidateAll();
      if (vars && ('region' in vars || 'lang' in vars)) {
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'home'] });
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
      }
    },
  });

  const logoutYouTube = useMutation({
    mutationFn: () => scenaClient.logoutYouTubeAuth(),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'home'] });
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const importFreeTube = useMutation({
    mutationFn: () => scenaClient.importFromFreeTube(),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const rateVideo = useMutation({
    mutationFn: (vars: { videoId: string; rating: YouTubeRating }) =>
      scenaClient.rateYouTubeVideo(vars.videoId, vars.rating),
    onSuccess: (_data, vars) => {
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'engagement', vars.videoId] });
    },
  });

  const postComment = useMutation({
    mutationFn: (vars: { videoId: string; text: string }) =>
      scenaClient.postYouTubeComment(vars.videoId, vars.text),
    onSuccess: (_data, vars) => {
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'comments', vars.videoId] });
    },
  });

  return {
    toggleSubscription,
    syncAccountSubscriptions,
    createPlaylist,
    deletePlaylist,
    togglePlaylistVideo,
    clearHistory,
    updateSettings,
    logoutYouTube,
    importFreeTube,
    rateVideo,
    postComment,
  };
}

==================== FILE: src\modules\youtube\hooks\youtubeKeys.ts ====================
export const youtubeKeys = {
  all: ['youtube'] as const,
  state: () => [...youtubeKeys.all, 'state'] as const,
  home: (tab: string, region = 'IT') => [...youtubeKeys.all, 'home', tab, region] as const,
  subsFeed: (tab: string) => [...youtubeKeys.all, 'subs-feed', tab] as const,
  channel: (channelId: string, tab: string) => [...youtubeKeys.all, 'channel', channelId, tab] as const,
  search: (query: string, tab: string) => [...youtubeKeys.all, 'search', query, tab] as const,
} as const;


==================== FILE: src\modules\youtube\index.ts ====================
export { YouTubePage } from './pages/youtube-feed';
export { YouTubeAuthModal } from './components/YouTubeAuthModal';
export { youtubeKeys } from './hooks/youtubeKeys';
export {
    useYouTubeFeed,
    useYouTubeState,
    useYouTubeVideoEngagement,
    useYouTubeComments,
    useYouTubeMutations,
} from './hooks/useYouTube';

==================== FILE: src\modules\youtube\pages\youtube-feed\index.ts ====================
export { YouTubePage } from './youtube-feed';


==================== FILE: src\modules\youtube\pages\youtube-feed\youtube-feed.tsx ====================
import { type FormEvent, useEffect, useMemo, useState } from 'react';
import {
  ArrowLeft,
  Bell,
  BellOff,
  Clock,
  Download,
  Film,
  Flame,
  KeyRound,
  ListVideo,
  LogOut,
  MessageSquare,
  Plus,
  Radio,
  RefreshCw,
  Search,
  Settings,
  Trash2,
  Tv,
  Users,
  Video,
} from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { useWatchHistory, useWatchHistoryMutations } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import { formatDuration } from '@/shared/utils/format';
import type {
  IYouTubeChannelSummary,
  IYouTubePost,
  IYouTubeVideo,
  YouTubeContentTab,
  YouTubeSidebarSection,
} from '@/shared/types/scena.types';
import {
  useYouTubeChannel,
  useYouTubeChannelSearch,
  useYouTubeFeed,
  useYouTubeMutations,
  useYouTubeState,
  useYouTubeSubscriptionsFeed,
} from '../../hooks/useYouTube';
import { YouTubeAuthModal } from '../../components/YouTubeAuthModal';
import styles from './youtube-feed.module.css';

const TOP_TABS: Array<{ id: YouTubeContentTab; label: string; icon: typeof Video }> = [
  { id: 'videos', label: 'Video', icon: Video },
  { id: 'shorts', label: 'Video brevi', icon: Film },
  { id: 'live', label: 'Dal vivo', icon: Radio },
  { id: 'posts', label: 'Post', icon: MessageSquare },
];

type SubsViewMode = 'channels' | 'feed';

export function YouTubePage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const [section, setSection] = useState<YouTubeSidebarSection>('trending');
  const [subsViewMode, setSubsViewMode] = useState<SubsViewMode>('feed');
  const [contentTab, setContentTab] = useState<YouTubeContentTab>('videos');
  const [activeChannelId, setActiveChannelId] = useState('');
  const [showFullChannelDesc, setShowFullChannelDesc] = useState(false);
  const [channelQueryInput, setChannelQueryInput] = useState('');
  const [channelSearchCommitted, setChannelSearchCommitted] = useState('');
  const [selectedPlaylistId, setSelectedPlaylistId] = useState('');
  const [newPlaylistName, setNewPlaylistName] = useState('');
  const [playlistFeedback, setPlaylistFeedback] = useState('');
  const [historyFilter, setHistoryFilter] = useState('');
  const [importNotice, setImportNotice] = useState('');
  const [syncNotice, setSyncNotice] = useState('');
  const [ytAuthModalOpen, setYtAuthModalOpen] = useState(false);

  useEffect(() => {
    const chParam = (searchParams.get('channel') || '').trim();
    if (chParam) {
      setActiveChannelId(chParam);
      setContentTab('videos');
      setShowFullChannelDesc(false);
    }
  }, [searchParams]);

  useEffect(() => {
    if (committedSearch) {
      setActiveChannelId('');
    }
  }, [committedSearch]);

  const stateQuery = useYouTubeState();
  const ytState = stateQuery.data;
  const subscriptions = ytState?.subscriptions || [];
  const playlists = ytState?.playlists || [];
  const history = ytState?.history || [];
  const ytSettings = ytState?.settings;
  const ytAuth = ytState?.auth;
  const isYtAuthenticated = Boolean(ytAuth?.authenticated);

  const isGlobalSearching = Boolean(committedSearch);
  const hasSubs = subscriptions.length > 0;

  const visibleTopTabs = useMemo(
    () =>
      TOP_TABS.filter((t) => {
        if (t.id === 'shorts' && ytSettings?.hideShorts) return false;
        if (t.id === 'live' && ytSettings?.hideLive) return false;
        if (t.id === 'posts' && ytSettings?.hidePosts) return false;
        return true;
      }),
    [ytSettings?.hideShorts, ytSettings?.hideLive, ytSettings?.hidePosts]
  );

  const homeOrSearchQuery = useYouTubeFeed(
    committedSearch,
    contentTab,
    isGlobalSearching || (!activeChannelId && section === 'trending'),
    ytSettings?.region || 'IT'
  );
  const subsFeedQuery = useYouTubeSubscriptionsFeed(
    contentTab,
    hasSubs || isYtAuthenticated,
    !isGlobalSearching && !activeChannelId && section === 'subscriptions' && subsViewMode === 'feed'
  );
  const channelQuery = useYouTubeChannel(activeChannelId, contentTab, Boolean(activeChannelId));
  const channelSearchQuery = useYouTubeChannelSearch(
    channelSearchCommitted,
    !activeChannelId && section === 'subscriptions' && Boolean(channelSearchCommitted)
  );

  const {
    toggleSubscription,
    syncAccountSubscriptions,
    createPlaylist,
    deletePlaylist,
    togglePlaylistVideo,
    clearHistory,
    updateSettings,
    logoutYouTube,
    importFreeTube,
  } = useYouTubeMutations();

  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const { data: ytBackendHistory } = useWatchHistory('youtube');
  const { remove: removeBackendHistory, clear: clearBackendHistory } = useWatchHistoryMutations();
  const ytProgressById = useMemo(() => {
    const map = new Map<string, { progress_sec: number; duration_sec: number }>();
    for (const item of ytBackendHistory?.items || []) {
      if (item.media_id) {
        map.set(item.media_id, {
          progress_sec: Number(item.progress_sec || 0),
          duration_sec: Number(item.duration_sec || 0),
        });
      }
    }
    return map;
  }, [ytBackendHistory?.items]);
  const savedBookmarkIds = new Set((bookmarksData?.items || []).map((b) => b.id));
  const subscribedIds = useMemo(() => new Set(subscriptions.map((s) => s.id)), [subscriptions]);

  const activePlaylist = useMemo(
    () => playlists.find((p) => p.id === selectedPlaylistId) || playlists[0] || null,
    [playlists, selectedPlaylistId]
  );

  const handleOpenVideo = (video: IYouTubeVideo, fromHistory = false) => {
    const saved = ytProgressById.get(video.id);
    const savedSec = saved?.progress_sec || video.progress_sec || 0;
    navigate(
      buildPlayerUrl({
        source: 'youtube',
        mediaId: video.id,
        title: video.title,
        subtitle: video.author,
        coverUrl: video.thumbnail_url,
        startPosSec: fromHistory && savedSec > 5 ? savedSec : undefined,
      })
    );
  };

  const handleToggleBookmark = (video: IYouTubeVideo) => {
    const id = `youtube:${video.id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'youtube',
        media_id: video.id,
        title: video.title,
        aspect: '16:9',
        cover_url: video.thumbnail_url,
        category: 'saved',
      });
    }
  };

  const openChannelView = (channelIdOrName: string) => {
    const target = String(channelIdOrName || '').trim();
    if (!target) return;
    setActiveChannelId(target);
    setContentTab('videos');
    setShowFullChannelDesc(false);
    if (searchParams.has('channel')) {
      const next = new URLSearchParams(searchParams);
      next.delete('channel');
      setSearchParams(next, { replace: true });
    }
  };

  const closeChannelView = () => {
    setActiveChannelId('');
    setShowFullChannelDesc(false);
    if (searchParams.has('channel')) {
      const next = new URLSearchParams(searchParams);
      next.delete('channel');
      setSearchParams(next, { replace: true });
    }
  };

  const handleImportFreeTube = () => {
    setImportNotice('');
    importFreeTube.mutate(undefined, {
      onSuccess: (res) => {
        setImportNotice(
          `Importati da FreeTube: ${res.imported.subscriptions} iscrizioni, ${res.imported.playlists} playlist, ${res.imported.history} elementi cronologia.`
        );
      },
      onError: (err) => {
        setImportNotice(err instanceof Error ? err.message : 'Impossibile importare da FreeTube.');
      },
    });
  };

  const handleSyncYouTubeSubs = () => {
    setSyncNotice('');
    syncAccountSubscriptions.mutate(undefined, {
      onSuccess: (res) => {
        setSyncNotice(`Sincronizzati ${res.synced} canali dal tuo account YouTube.`);
      },
      onError: (err) => {
        setSyncNotice(err instanceof Error ? err.message : 'Errore sincronizzazione iscrizioni YouTube.');
      },
    });
  };

  const handleCreatePlaylist = (e: FormEvent) => {
    e.preventDefault();
    const nm = newPlaylistName.trim();
    setPlaylistFeedback('');
    if (!nm) {
      setPlaylistFeedback('Scrivi prima il nome della playlist.');
      return;
    }
    createPlaylist.mutate(nm, {
      onSuccess: (res) => {
        setNewPlaylistName('');
        if (res.playlist?.id) {
          setSelectedPlaylistId(res.playlist.id);
        }
        setPlaylistFeedback(`Playlist «${res.playlist?.name || nm}» creata.`);
      },
      onError: (err) => {
        setPlaylistFeedback(
          err instanceof Error ? err.message : 'Impossibile creare la playlist.'
        );
      },
    });
  };

  const renderPostsList = (posts: IYouTubePost[]) => {
    if (posts.length === 0) {
      return (
        <ErrorCard
          variant="empty"
          title="Nessun post della community trovato"
          detail="I post vengono caricati dai canali a cui sei iscritto o dal canale aperto."
          primaryLabel="Vai alle Iscrizioni"
          onPrimary={() => {
            closeChannelView();
            setSection('subscriptions');
          }}
        />
      );
    }
    return (
      <div className={styles.postsList}>
        {posts.map((p) => (
          <article key={p.id} className={`ft-card ${styles.postCard}`}>
            <div className={styles.postHeader}>
              {p.avatar_url ? <img className={styles.postAvatar} src={p.avatar_url} alt={p.author} /> : null}
              <div>
                <button
                  type="button"
                  className={styles.channelNameBtn}
                  onClick={() => openChannelView(p.author_id || p.author)}
                >
                  {p.author}
                </button>
                <p className={styles.dim}>
                  {p.published_text}
                  {p.likes_text ? ` · 👍 ${p.likes_text}` : ''}
                </p>
              </div>
            </div>
            {p.text ? <p className={styles.postText}>{p.text}</p> : null}
            {p.image_url ? <img className={styles.postImg} src={p.image_url} alt="" loading="lazy" /> : null}
          </article>
        ))}
      </div>
    );
  };

  const renderVideoGrid = (videos: IYouTubeVideo[], playlistContextId?: string, isHistoryList = false) => {
    const targetPl = activePlaylist || playlists[0];
    return (
      <div className={styles.grid}>
        {videos.map((video) => {
          const savedProg = ytProgressById.get(video.id);
          const savedSec = savedProg?.progress_sec || video.progress_sec || 0;
          const metaParts = [
            isHistoryList && savedSec > 5 ? `Riprendi da ${formatDuration(savedSec)}` : '',
            video.views_text,
            video.published_text,
          ].filter(Boolean);
          const inTargetPl = Boolean(targetPl?.videos.some((v) => v.id === video.id));
          const channelTarget = video.author_id || video.author;
          return (
            <div key={video.id} className={styles.videoCardWrap}>
              <MediaCard
                title={video.title}
                subtitle={video.author}
                meta={metaParts.join(' · ')}
                thumbnailUrl={video.thumbnail_url}
                badgeText={video.duration_text}
                isLive={video.is_live}
                isBookmarked={savedBookmarkIds.has(`youtube:${video.id}`)}
                onOpen={() => handleOpenVideo(video, isHistoryList)}
                onToggleBookmark={() => handleToggleBookmark(video)}
              />
              <div className={styles.cardQuickRow}>
                {channelTarget ? (
                  <button
                    type="button"
                    className={styles.authorLink}
                    onClick={() => openChannelView(channelTarget)}
                    title={`Apri profilo YouTube di ${video.author || channelTarget}`}
                  >
                    {video.author || 'Apri canale'}
                  </button>
                ) : (
                  <span className={styles.dim}>YouTube</span>
                )}
                <div style={{ display: 'flex', gap: 4 }}>
                  {playlistContextId ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => togglePlaylistVideo.mutate({ playlistId: playlistContextId, video })}
                      title="Rimuovi dalla playlist"
                    >
                      <Trash2 size={11} />
                    </button>
                  ) : isHistoryList ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => {
                        clearHistory.mutate(video.id);
                        removeBackendHistory.mutate(`youtube:${video.id}`);
                      }}
                      title="Rimuovi dalla cronologia"
                    >
                      <Trash2 size={11} />
                    </button>
                  ) : targetPl ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => togglePlaylistVideo.mutate({ playlistId: targetPl.id, video })}
                      title={inTargetPl ? `Rimuovi da ${targetPl.name}` : `Aggiungi a ${targetPl.name}`}
                    >
                      <ListVideo size={11} />
                      {inTargetPl ? 'In playlist' : '+ Playlist'}
                    </button>
                  ) : null}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    );
  };

  const renderTopTabsBar = () => (
    <div className={styles.topTabs} role="tablist" aria-label="Tipo contenuti YouTube">
      {visibleTopTabs.map((tab) => {
        const Icon = tab.icon;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={contentTab === tab.id}
            className={`${styles.topTabBtn} ${contentTab === tab.id ? styles.topTabBtnActive : ''}`}
            onClick={() => setContentTab(tab.id)}
          >
            <Icon size={14} />
            <span>{tab.label}</span>
          </button>
        );
      })}
    </div>
  );

  const renderChannelCard = (ch: IYouTubeChannelSummary) => {
    const isSub = subscribedIds.has(ch.id);
    const metaLine = [ch.handle, ch.subscribers_text].filter(Boolean).join(' · ');
    return (
      <article key={ch.id} className={`ft-card ${styles.channelCard}`}>
        <button
          type="button"
          className={styles.channelAvatarBtn}
          onClick={() => openChannelView(ch.id || ch.name)}
          aria-label={`Apri canale ${ch.name}`}
        >
          {ch.avatar_url ? (
            <img className={styles.channelAvatar} src={ch.avatar_url} alt={ch.name} loading="lazy" />
          ) : (
            <div className={styles.channelAvatar} />
          )}
        </button>
        <div className={styles.channelInfo}>
          <button
            type="button"
            className={styles.channelNameBtn}
            onClick={() => openChannelView(ch.id || ch.name)}
          >
            {ch.name}
          </button>
          {metaLine ? <span className={styles.dim}>{metaLine}</span> : null}
          {ch.description ? (
            <span className={styles.dim} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {ch.description}
            </span>
          ) : null}
        </div>
        <button
          type="button"
          className={isSub ? 'sc-btn-secondary' : 'sc-btn-primary'}
          style={{ height: 30, padding: '0 10px', fontSize: 12 }}
          onClick={() => toggleSubscription.mutate(ch)}
        >
          {isSub ? <BellOff size={13} /> : <Bell size={13} />}
          {isSub ? 'Iscritto' : 'Iscriviti'}
        </button>
      </article>
    );
  };

  const navItems: Array<{ id: YouTubeSidebarSection; label: string; icon: typeof Flame; count?: number }> = [
    { id: 'trending', label: 'Tendenze', icon: Flame },
    { id: 'subscriptions', label: 'Iscrizioni', icon: Tv, count: subscriptions.length },
    { id: 'playlists', label: 'Playlist', icon: ListVideo, count: playlists.length },
    { id: 'history', label: 'Cronologia', icon: Clock, count: history.length },
    { id: 'settings', label: 'Impostazioni', icon: Settings },
  ];

  const feedVideos = homeOrSearchQuery.data?.videos || [];
  const feedPosts = homeOrSearchQuery.data?.posts || [];
  const searchChannels =
    isGlobalSearching && 'channels' in (homeOrSearchQuery.data || {})
      ? (homeOrSearchQuery.data as { channels?: IYouTubeChannelSummary[] }).channels || []
      : [];

  const filteredHistory = useMemo(() => {
    const q = historyFilter.trim().toLowerCase();
    if (!q) return history;
    return history.filter((v) => v.title.toLowerCase().includes(q) || v.author.toLowerCase().includes(q));
  }, [history, historyFilter]);

  const channelMetaParts = useMemo(() => {
    const ch = channelQuery.data?.channel;
    if (!ch) return [];
    return [ch.handle, ch.subscribers_text, ch.video_count_text].filter(Boolean);
  }, [channelQuery.data?.channel]);

  return (
    <div className={styles.layout}>
      <aside className={styles.ytSidebar} aria-label="Menu YouTube">
        <span className={styles.ytNavTitle}>YouTube</span>
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = !activeChannelId && !isGlobalSearching && section === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`${styles.ytNavBtn} ${active ? styles.ytNavBtnActive : ''}`}
              onClick={() => {
                closeChannelView();
                if (isGlobalSearching) clearSearch();
                if (item.id === 'subscriptions') setSubsViewMode('feed');
                setSection(item.id);
              }}
            >
              <Icon size={16} />
              <span>{item.label}</span>
              {typeof item.count === 'number' && item.count > 0 ? (
                <span className={styles.ytNavCount}>{item.count}</span>
              ) : null}
            </button>
          );
        })}

        <div style={{ marginTop: 'auto', paddingTop: 12, borderTop: '1px solid var(--border-subtle-color)', display: 'flex', flexDirection: 'column', gap: 6 }}>
          {isYtAuthenticated ? (
            <>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '2px 6px',
                  fontSize: 12,
                  color: 'var(--primary-text-color)',
                }}
              >
                {ytAuth?.account_avatar ? (
                  <img
                    src={ytAuth.account_avatar}
                    alt=""
                    style={{ width: 22, height: 22, borderRadius: '50%', objectFit: 'cover', flexShrink: 0 }}
                  />
                ) : null}
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {ytAuth?.account_name || 'Account YouTube'}
                </span>
              </div>
              <button
                type="button"
                className={styles.ytNavBtn}
                onClick={() => logoutYouTube.mutate()}
                title="Disconnetti account YouTube"
              >
                <LogOut size={15} />
                <span>Disconnetti</span>
              </button>
            </>
          ) : (
            <button
              type="button"
              className="sc-btn-primary"
              style={{ height: 34, width: '100%', justifyContent: 'center', fontSize: 12.5 }}
              onClick={() => setYtAuthModalOpen(true)}
              title="Accedi con codice dispositivo (sincronizza seguiti, cronologia, commenti e like)"
            >
              <KeyRound size={14} />
              <span>Accedi con codice</span>
            </button>
          )}
        </div>
      </aside>

      <div className={styles.main}>
        {activeChannelId ? (
          <>
            <div className={styles.headerRow}>
              <button type="button" className="sc-btn-secondary" onClick={closeChannelView}>
                <ArrowLeft size={14} />
                Torna indietro
              </button>
              {renderTopTabsBar()}
            </div>

            {channelQuery.isLoading ? (
              <SkeletonGrid variant="video" count={8} />
            ) : channelQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare il profilo canale"
                detail={channelQuery.error instanceof Error ? channelQuery.error.message : 'Errore YouTube.'}
                primaryLabel="Riprova"
                onPrimary={() => channelQuery.refetch()}
              />
            ) : channelQuery.data ? (
              <>
                <section className="ft-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {channelQuery.data.channel.banner_url ? (
                    <img className={styles.channelBanner} src={channelQuery.data.channel.banner_url} alt="" />
                  ) : null}
                  <div className={styles.channelHero}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 14, minWidth: 0 }}>
                      {channelQuery.data.channel.avatar_url ? (
                        <img
                          className={styles.channelAvatarLg}
                          src={channelQuery.data.channel.avatar_url}
                          alt={channelQuery.data.channel.name}
                        />
                      ) : (
                        <div className={styles.channelAvatarLg} />
                      )}
                      <div style={{ minWidth: 0 }}>
                        <h1>{channelQuery.data.channel.name}</h1>
                        {channelMetaParts.length > 0 ? (
                          <p className={styles.dim}>{channelMetaParts.join(' · ')}</p>
                        ) : null}
                      </div>
                    </div>
                    <button
                      type="button"
                      className={subscribedIds.has(channelQuery.data.channel.id) ? 'sc-btn-secondary' : 'sc-btn-primary'}
                      onClick={() => toggleSubscription.mutate(channelQuery.data.channel)}
                    >
                      {subscribedIds.has(channelQuery.data.channel.id) ? <BellOff size={14} /> : <Bell size={14} />}
                      {subscribedIds.has(channelQuery.data.channel.id) ? 'Annulla iscrizione' : 'Iscriviti'}
                    </button>
                  </div>
                  {channelQuery.data.channel.description ? (
                    <p className={styles.channelDesc}>
                      {showFullChannelDesc || channelQuery.data.channel.description.length <= 220
                        ? channelQuery.data.channel.description
                        : `${channelQuery.data.channel.description.slice(0, 220)}…`}
                      {channelQuery.data.channel.description.length > 220 ? (
                        <button
                          type="button"
                          className="sc-btn-link"
                          style={{ marginLeft: 6 }}
                          onClick={() => setShowFullChannelDesc((v) => !v)}
                        >
                          {showFullChannelDesc ? 'Mostra meno' : 'Mostra tutto'}
                        </button>
                      ) : null}
                    </p>
                  ) : null}
                </section>

                {contentTab === 'posts'
                  ? renderPostsList(channelQuery.data.posts || [])
                  : (channelQuery.data.videos || []).length === 0 ? (
                    <ErrorCard
                      variant="empty"
                      title="Nessun contenuto in questa scheda"
                      detail="Questo canale non ha contenuti in questa sezione. Prova un'altra scheda (Video, Video brevi, Dal vivo, Post)."
                      primaryLabel="Vai a Video"
                      onPrimary={() => setContentTab('videos')}
                    />
                  ) : (
                    renderVideoGrid(channelQuery.data.videos)
                  )}
              </>
            ) : null}
          </>
        ) : isGlobalSearching || section === 'trending' ? (
          <>
            <div className={styles.headerRow}>
              <div>
                <h1>{isGlobalSearching ? `YouTube · «${committedSearch}»` : 'Tendenze'}</h1>
                {!isGlobalSearching ? (
                  <p className={styles.dim}>
                    Homepage YouTube · Clicca il nome di un canale o cercalo per aprire il profilo completo.
                  </p>
                ) : null}
              </div>

              <div className={styles.filterControls}>
                {renderTopTabsBar()}
                {isGlobalSearching ? (
                  <button type="button" className="sc-btn-link" onClick={clearSearch}>
                    Pulisci ricerca
                  </button>
                ) : null}
              </div>
            </div>

            {homeOrSearchQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare YouTube"
                detail={
                  homeOrSearchQuery.error instanceof Error
                    ? homeOrSearchQuery.error.message
                    : 'Impossibile contattare YouTube.'
                }
                primaryLabel="Riprova"
                onPrimary={() => homeOrSearchQuery.refetch()}
              />
            ) : homeOrSearchQuery.isLoading ? (
              <SkeletonGrid variant="video" count={12} />
            ) : contentTab === 'posts' ? (
              renderPostsList(feedPosts)
            ) : (
              <>
                {isGlobalSearching && searchChannels.length > 0 ? (
                  <section className={styles.searchChannelsBlock}>
                    <h2 className={styles.sectionHeading}>Canali ({searchChannels.length})</h2>
                    <div className={styles.channelsGrid}>{searchChannels.map(renderChannelCard)}</div>
                  </section>
                ) : null}

                {feedVideos.length === 0 && searchChannels.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Nessun contenuto trovato"
                    detail="Prova a cambiare scheda in alto (Video, Video brevi, Dal vivo, Post) oppure cambia ricerca."
                    primaryLabel="Mostra Video"
                    onPrimary={() => setContentTab('videos')}
                  />
                ) : feedVideos.length > 0 ? (
                  <>
                    {isGlobalSearching && searchChannels.length > 0 ? (
                      <h2 className={styles.sectionHeading}>Video</h2>
                    ) : null}
                    {renderVideoGrid(feedVideos)}
                  </>
                ) : null}
              </>
            )}
          </>
        ) : section === 'subscriptions' ? (
          <>
            <div className={styles.headerRow}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <div>
                  <h1>Iscrizioni ({subscriptions.length})</h1>
                  {isYtAuthenticated ? (
                    <p className={styles.dim}>
                      Sincronizzate dal tuo account YouTube ({ytAuth?.account_name || 'Connesso'})
                    </p>
                  ) : null}
                </div>
                <div className={styles.topTabs} role="tablist" aria-label="Vista Iscrizioni">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={subsViewMode === 'feed'}
                    className={`${styles.topTabBtn} ${subsViewMode === 'feed' ? styles.topTabBtnActive : ''}`}
                    onClick={() => setSubsViewMode('feed')}
                  >
                    <Video size={14} />
                    <span>Ultimi video</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={subsViewMode === 'channels'}
                    className={`${styles.topTabBtn} ${subsViewMode === 'channels' ? styles.topTabBtnActive : ''}`}
                    onClick={() => setSubsViewMode('channels')}
                  >
                    <Tv size={14} />
                    <span>Canali seguiti</span>
                  </button>
                </div>
              </div>

              <div className={styles.filterControls}>
                {subsViewMode === 'feed' ? (
                  renderTopTabsBar()
                ) : (
                  <form
                    style={{ display: 'flex', gap: 8 }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      setChannelSearchCommitted(channelQueryInput.trim());
                    }}
                  >
                    <input
                      type="search"
                      className={styles.input}
                      value={channelQueryInput}
                      onChange={(e) => setChannelQueryInput(e.target.value)}
                      placeholder="Cerca canale YouTube (@handle o nome)…"
                      style={{ width: 270 }}
                    />
                    <button type="submit" className="sc-btn-primary" style={{ height: 34 }}>
                      <Search size={14} />
                      Cerca
                    </button>
                  </form>
                )}

                {isYtAuthenticated ? (
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={handleSyncYouTubeSubs}
                    disabled={syncAccountSubscriptions.isPending}
                    title="Aggiorna la lista dei canali seguiti dal tuo account YouTube"
                  >
                    <RefreshCw size={14} />
                    {syncAccountSubscriptions.isPending ? 'Sincronizzo…' : 'Sincronizza YouTube'}
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      className="sc-btn-primary"
                      onClick={() => setYtAuthModalOpen(true)}
                    >
                      <KeyRound size={14} />
                      Accedi con codice
                    </button>
                    {!hasSubs ? (
                      <button
                        type="button"
                        className="sc-btn-secondary"
                        onClick={handleImportFreeTube}
                        disabled={importFreeTube.isPending}
                      >
                        <Download size={14} />
                        Importa da FreeTube
                      </button>
                    ) : null}
                  </>
                )}
              </div>
            </div>

            {syncNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{syncNotice}</p> : null}
            {importNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{importNotice}</p> : null}

            {subsViewMode === 'feed' ? (
              !hasSubs && !isYtAuthenticated ? (
                <ErrorCard
                  variant="empty"
                  title="Nessuna iscrizione salvata"
                  detail="Accedi al tuo account YouTube con codice dispositivo per sincronizzare tutti i tuoi canali seguiti, oppure importa il profilo da FreeTube."
                  primaryLabel="Accedi con codice YouTube"
                  onPrimary={() => setYtAuthModalOpen(true)}
                  secondaryLabel="Importa da FreeTube"
                  onSecondary={handleImportFreeTube}
                />
              ) : subsFeedQuery.error ? (
                <ErrorCard
                  variant="offline"
                  title="Impossibile caricare il feed iscrizioni"
                  detail={subsFeedQuery.error instanceof Error ? subsFeedQuery.error.message : 'Errore YouTube.'}
                  primaryLabel="Riprova"
                  onPrimary={() => subsFeedQuery.refetch()}
                />
              ) : subsFeedQuery.isLoading ? (
                <SkeletonGrid variant="video" count={12} />
              ) : contentTab === 'posts' ? (
                renderPostsList(subsFeedQuery.data?.posts || [])
              ) : (subsFeedQuery.data?.videos || []).length === 0 ? (
                <ErrorCard
                  variant="empty"
                  title="Nessun contenuto recente"
                  detail="Nessun elemento trovato per questa scheda nei tuoi canali seguiti."
                  primaryLabel={isYtAuthenticated ? 'Sincronizza YouTube' : 'Vai a Video'}
                  onPrimary={() => (isYtAuthenticated ? handleSyncYouTubeSubs() : setContentTab('videos'))}
                />
              ) : (
                renderVideoGrid(subsFeedQuery.data?.videos || [])
              )
            ) : (
              <>
                {channelSearchCommitted ? (
                  <section style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <h2>Risultati canali per «{channelSearchCommitted}»</h2>
                      <button
                        type="button"
                        className="sc-btn-link"
                        onClick={() => {
                          setChannelQueryInput('');
                          setChannelSearchCommitted('');
                        }}
                      >
                        Chiudi ricerca
                      </button>
                    </div>
                    {channelSearchQuery.isLoading ? (
                      <p className={styles.dim}>Ricerca canali…</p>
                    ) : (channelSearchQuery.data?.channels || []).length === 0 ? (
                      <p className={styles.dim}>Nessun canale trovato.</p>
                    ) : (
                      <div className={styles.channelsGrid}>
                        {(channelSearchQuery.data?.channels || []).map(renderChannelCard)}
                      </div>
                    )}
                  </section>
                ) : null}

                {subscriptions.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title={
                      isYtAuthenticated
                        ? 'Nessun canale trovato sul tuo account YouTube'
                        : 'Non segui ancora nessun canale'
                    }
                    detail={
                      isYtAuthenticated
                        ? 'Premi «Sincronizza YouTube» per ricaricare i canali a cui sei iscritto su YouTube.'
                        : 'Accedi con il codice dispositivo YouTube oppure cerca un canale qui sopra.'
                    }
                    primaryLabel={isYtAuthenticated ? 'Sincronizza YouTube' : 'Accedi con codice'}
                    onPrimary={() => (isYtAuthenticated ? handleSyncYouTubeSubs() : setYtAuthModalOpen(true))}
                  />
                ) : (
                  <div className={styles.channelsGrid}>{subscriptions.map(renderChannelCard)}</div>
                )}
              </>
            )}
          </>
        ) : section === 'playlists' ? (
          <>
            <div className={styles.headerRow}>
              <h1>Playlist ({playlists.length})</h1>
              <form style={{ display: 'flex', gap: 8 }} onSubmit={handleCreatePlaylist}>
                <input
                  type="text"
                  className={styles.input}
                  value={newPlaylistName}
                  onChange={(e) => {
                    setNewPlaylistName(e.target.value);
                    if (playlistFeedback) setPlaylistFeedback('');
                  }}
                  placeholder="Nome nuova playlist…"
                  maxLength={64}
                />
                <button
                  type="submit"
                  className="sc-btn-primary"
                  style={{ height: 34 }}
                  disabled={createPlaylist.isPending}
                >
                  <Plus size={14} />
                  {createPlaylist.isPending ? 'Creo…' : 'Crea'}
                </button>
              </form>
            </div>

            {playlistFeedback ? (
              <p style={{ fontSize: 12, color: createPlaylist.isError ? 'var(--destructive-color)' : 'var(--accent-fg)' }}>
                {playlistFeedback}
              </p>
            ) : null}

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {playlists.map((pl) => (
                <button
                  key={pl.id}
                  type="button"
                  className={`${styles.topTabBtn} ${activePlaylist?.id === pl.id ? styles.topTabBtnActive : ''}`}
                  style={{ border: '1px solid var(--border-subtle-color)' }}
                  onClick={() => setSelectedPlaylistId(pl.id)}
                >
                  <ListVideo size={13} />
                  {pl.name} ({pl.videos.length})
                </button>
              ))}
            </div>

            {activePlaylist ? (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <h2>{activePlaylist.name}</h2>
                  {playlists.length > 1 ? (
                    <button
                      type="button"
                      className="sc-btn-destructive"
                      style={{ height: 30, fontSize: 12 }}
                      onClick={() => deletePlaylist.mutate(activePlaylist.id)}
                    >
                      <Trash2 size={13} />
                      Elimina playlist
                    </button>
                  ) : null}
                </div>
                {activePlaylist.videos.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Playlist vuota"
                    detail="Usa il pulsante «+ Playlist» sotto qualsiasi video YouTube per aggiungerlo qui."
                    primaryLabel="Vai a Tendenze"
                    onPrimary={() => setSection('trending')}
                  />
                ) : (
                  renderVideoGrid(activePlaylist.videos, activePlaylist.id)
                )}
              </>
            ) : null}
          </>
        ) : section === 'history' ? (
          <>
            <div className={styles.headerRow}>
              <h1>Cronologia ({history.length})</h1>
              <div style={{ display: 'flex', gap: 8 }}>
                <input
                  type="search"
                  className={styles.input}
                  value={historyFilter}
                  onChange={(e) => setHistoryFilter(e.target.value)}
                  placeholder="Filtra cronologia…"
                />
                {history.length > 0 ? (
                  <button
                    type="button"
                    className="sc-btn-destructive"
                    style={{ height: 34 }}
                    onClick={() => {
                      clearHistory.mutate('');
                      clearBackendHistory.mutate('youtube');
                    }}
                  >
                    <Trash2 size={14} />
                    Svuota
                  </button>
                ) : null}
              </div>
            </div>

            {filteredHistory.length === 0 ? (
              <ErrorCard
                variant="empty"
                title="Cronologia YouTube vuota"
                detail="I video YouTube che guardi in SCENA vengono salvati automaticamente qui (e sul tuo account YouTube se sei connesso)."
                primaryLabel="Importa da FreeTube"
                onPrimary={handleImportFreeTube}
              />
            ) : (
              renderVideoGrid(filteredHistory, undefined, true)
            )}
          </>
        ) : (
          <section className={`ft-card ${styles.settingsGrid}`}>
            <h1>Impostazioni YouTube</h1>

            <div className={styles.settingRow}>
              <div>
                <strong>Account YouTube (Accesso con codice stile Twixy)</strong>
                <p className={styles.dim}>
                  {isYtAuthenticated
                    ? `Connesso come ${ytAuth?.account_name || 'Account YouTube'}${ytAuth?.account_handle ? ` (${ytAuth.account_handle})` : ''} — Seguiti, cronologia, commenti e Mi piace sincronizzati.`
                    : 'Accedi con codice dispositivo per sincronizzare i seguiti, aggiornare la cronologia su YouTube, commentare, mettere Mi piace e sbloccare i video +18.'}
                </p>
              </div>
              {isYtAuthenticated ? (
                <div style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={handleSyncYouTubeSubs}
                    disabled={syncAccountSubscriptions.isPending}
                  >
                    <RefreshCw size={14} />
                    {syncAccountSubscriptions.isPending ? 'Sincronizzo…' : 'Sincronizza seguiti'}
                  </button>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={() => logoutYouTube.mutate()}
                    disabled={logoutYouTube.isPending}
                  >
                    <LogOut size={14} />
                    Disconnetti
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => setYtAuthModalOpen(true)}
                >
                  <KeyRound size={14} />
                  Accedi con codice
                </button>
              )}
            </div>
            {syncNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{syncNotice}</p> : null}

            <div className={styles.settingRow}>
              <div>
                <strong>Importa profilo FreeTube locale</strong>
                <p className={styles.dim}>Importa iscrizioni, playlist e cronologia da %APPDATA%\FreeTube.</p>
              </div>
              <button
                type="button"
                className="sc-btn-secondary"
                onClick={handleImportFreeTube}
                disabled={importFreeTube.isPending}
              >
                <Download size={14} />
                {importFreeTube.isPending ? 'Importazione…' : 'Importa da FreeTube'}
              </button>
            </div>
            {importNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{importNotice}</p> : null}

            {ytSettings ? (
              <>
                <div className={styles.settingRow}>
                  <span>Regione feed / tendenze</span>
                  <select
                    className={styles.select}
                    value={ytSettings.region}
                    onChange={(e) => updateSettings.mutate({ region: e.target.value })}
                  >
                    <option value="IT">Italia (IT)</option>
                    <option value="US">Stati Uniti (US)</option>
                    <option value="GB">Regno Unito (GB)</option>
                    <option value="DE">Germania (DE)</option>
                    <option value="FR">Francia (FR)</option>
                    <option value="ES">Spagna (ES)</option>
                    <option value="JP">Giappone (JP)</option>
                  </select>
                </div>

                <div className={styles.settingRow}>
                  <span>Qualità video predefinita</span>
                  <select
                    className={styles.select}
                    value={ytSettings.defaultQuality}
                    onChange={(e) => updateSettings.mutate({ defaultQuality: e.target.value })}
                  >
                    <option value="2160">4K (2160p)</option>
                    <option value="1440">1440p</option>
                    <option value="1080">Full HD (1080p)</option>
                    <option value="720">HD (720p)</option>
                    <option value="480">480p</option>
                    <option value="360">360p</option>
                  </select>
                </div>

                <label className={styles.settingRow}>
                  <span>Riproduzione automatica (Autoplay)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.autoplay}
                    onChange={(e) => updateSettings.mutate({ autoplay: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Salva video visti nella cronologia locale</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.rememberHistory}
                    onChange={(e) => updateSettings.mutate({ rememberHistory: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Video brevi» (Shorts)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hideShorts}
                    onChange={(e) => updateSettings.mutate({ hideShorts: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Dal vivo»</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hideLive}
                    onChange={(e) => updateSettings.mutate({ hideLive: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Post»</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hidePosts}
                    onChange={(e) => updateSettings.mutate({ hidePosts: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Usa sempre player embed YouTube No-Cookie (se i flussi diretti falliscono)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.useEmbedFallback}
                    onChange={(e) => updateSettings.mutate({ useEmbedFallback: e.target.checked })}
                  />
                </label>
              </>
            ) : null}

            <div className={styles.dim} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Users size={13} />
              <span>
                Iscrizioni: {subscriptions.length} · Playlist: {playlists.length} · Cronologia: {history.length}
              </span>
            </div>
          </section>
        )}
      </div>

      <YouTubeAuthModal
        open={ytAuthModalOpen}
        onClose={() => setYtAuthModalOpen(false)}
        onSuccess={() => {
          setSyncNotice('Account YouTube collegato e iscrizioni sincronizzate.');
        }}
      />
    </div>
  );
}

==================== FILE: src\shared\api-client\scenaClient.ts ====================
import type {
  IAnimeCalendarResponse,
  IAnimeDetail,
  IAnimeEpisode,
  IAnimeFiltersResponse,
  IAnimeRelation,
  IAnimeItem,
  IAnimeLatestEpisode,
  IAnimeStreamPlayback,
  IBackendInfo,
  IBookmarkItem,
  IBookmarksResponse,
  ICastDevice,
  ICastMediaPayload,
  ICastPreparedUrls,
  ICastSession,
  IMovieTvArchiveResponse,
  IMovieTvFiltersResponse,
  IMovieTvSlider,
  IMovieTvStreamPlayback,
  IMovieTvTitle,
  IMovieTvTitleDetail,
  IScenaApiError,
  ISettingsData,
  ISettingsResponse,
  ISportCategory,
  ISportMatch,
  ISportMatchDetails,
  ISportStreamPlayback,
  IStoreOverview,
  ITwitchAuthStatus,
  ITwitchCategory,
  ITwitchChatMessage,
  ITwitchChatSseFrame,
  ITwitchClipBufferStatus,
  ITwitchClipResult,
  ITwitchDeviceStart,
  ITwitchEmoteCatalog,
  ITwitchLiveExtras,
  ITwitchStreamCard,
  ITwitchStreamPlayback,
  ITwitchVod,
  ITwixySettings,
  IWatchHistoryItem,
  IWatchHistoryResponse,
  IWatchPartySseMessage,
  IWatchPartyState,
  IYouTubeAuthStatus,
  IYouTubeChannelSummary,
  IYouTubeComment,
  IYouTubeCommentsResponse,
  IYouTubeDeviceAuthPoll,
  IYouTubeDeviceAuthStart,
  IYouTubeFreeTubeSettings,
  IYouTubePlaylist,
  IYouTubePost,
  IYouTubeStoreState,
  IYouTubeStream,
  IYouTubeVideo,
  IYouTubeVideoEngagement,
  ScenaSource,
  YouTubeContentTab,
  YouTubeRating,
} from '@/shared/types/scena.types';

export class ScenaApiException extends Error {
  public readonly code: string;
  public readonly retryable: boolean;
  public readonly details?: Record<string, unknown>;

  constructor(err: IScenaApiError) {
    super(err.message || 'Errore sconosciuto');
    this.name = 'ScenaApiException';
    this.code = err.error_code || 'INTERNAL_ERROR';
    this.retryable = Boolean(err.retryable);
    this.details = err.details;
  }
}

class ScenaApiClient {
  private baseUrl = '';
  private token = '';
  private pythonVersion = '';

  public configure(info: IBackendInfo): void {
    this.baseUrl = info.baseUrl.replace(/\/+$/, '');
    this.token = info.token;
    this.pythonVersion = info.python;
  }

  public isConfigured(): boolean {
    return Boolean(this.baseUrl && this.token);
  }

  public getPythonVersion(): string {
    return this.pythonVersion;
  }

  public buildYouTubeEmbedBridgeUrl(videoId: string, startSec = 0, paused = false): string {
    if (!this.isConfigured() || !videoId) return '';
    const params = new URLSearchParams({
      v: videoId,
      autoplay: paused ? '0' : '1',
      paused: paused ? '1' : '0',
      start: String(Math.max(0, Math.floor(startSec || 0))),
      token: this.token,
    });
    return `${this.baseUrl}/api/v1/youtube/embed?${params.toString()}`;
  }

  private async request<T>(method: 'GET' | 'POST' | 'DELETE', path: string, body?: unknown): Promise<T> {
    if (!this.isConfigured()) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'BACKEND_NOT_READY',
        message: 'Backend locale non ancora inizializzato.',
        retryable: true,
      });
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers: {
          'X-Scena-Token': this.token,
          ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch (err) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'OFFLINE',
        message: `Connessione assente o backend locale non raggiungibile: ${err instanceof Error ? err.message : String(err)}`,
        retryable: true,
      });
    }

    let data: unknown;
    try {
      data = await response.json();
    } catch {
      throw new ScenaApiException({
        ok: false,
        error_code: 'INVALID_RESPONSE',
        message: `Risposta HTTP ${response.status} non valida dal backend.`,
        retryable: true,
      });
    }

    if (!response.ok || (typeof data === 'object' && data !== null && (data as { ok?: boolean }).ok === false)) {
      const apiErr = data as Partial<IScenaApiError>;
      throw new ScenaApiException({
        ok: false,
        error_code: apiErr.error_code || `HTTP_${response.status}`,
        message: apiErr.message || `Errore HTTP ${response.status}`,
        retryable: apiErr.retryable ?? true,
        details: apiErr.details,
      });
    }

    return data as T;
  }

  /* --- Settings --- */
  public getSettings(): Promise<ISettingsResponse> {
    return this.request<ISettingsResponse>('GET', '/api/v1/settings');
  }

  public updateSettings(patch: Partial<ISettingsData>): Promise<ISettingsResponse> {
    return this.request<ISettingsResponse>('POST', '/api/v1/settings', patch);
  }

  /* --- YouTube (Electron IPC — FreeTube parity + OAuth sync/engagement/comments) --- */
  private requireYouTubeBridge() {
    if (!window.scena?.youtube) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Bridge Electron YouTube non disponibile.',
        retryable: false,
      });
    }
    return window.scena.youtube;
  }

  public async getYouTubeHome(tab: YouTubeContentTab = 'videos'): Promise<{ ok: true; tab?: string; videos: IYouTubeVideo[]; posts?: IYouTubePost[] }> {
    const res = await this.requireYouTubeBridge().getHome(tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async searchYouTube(
    query: string,
    tab: YouTubeContentTab | 'channels' = 'videos'
  ): Promise<{ ok: true; query: string; tab?: string; videos: IYouTubeVideo[]; channels?: IYouTubeChannelSummary[]; posts?: IYouTubePost[] }> {
    const res = await this.requireYouTubeBridge().search(query, tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeChannel(
    channelId: string,
    tab: YouTubeContentTab = 'videos'
  ): Promise<{ ok: true; tab: string; channel: IYouTubeChannelSummary; videos: IYouTubeVideo[]; posts: IYouTubePost[] }> {
    const res = await this.requireYouTubeBridge().getChannel(channelId, tab);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeSubscriptionsFeed(
    tab: YouTubeContentTab = 'videos',
    force = false
  ): Promise<{ ok: true; tab: string; subscriptions_count: number; videos: IYouTubeVideo[]; posts: IYouTubePost[] }> {
    const res = await this.requireYouTubeBridge().getSubscriptionsFeed(tab, force);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeState(): Promise<IYouTubeStoreState> {
    const res = await this.requireYouTubeBridge().getState();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeAuthStatus(): Promise<IYouTubeAuthStatus> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.getAuthStatus) {
      return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
    }
    const res = await bridge.getAuthStatus();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async startYouTubeDeviceAuth(): Promise<IYouTubeDeviceAuthStart> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.startDeviceAuth) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Login YouTube con codice non disponibile in questa versione del modulo.',
        retryable: false,
      });
    }
    const res = await bridge.startDeviceAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async pollYouTubeDeviceAuth(): Promise<IYouTubeDeviceAuthPoll> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.pollDeviceAuth) {
      return { ok: true, status: 'idle', authenticated: false };
    }
    const res = await bridge.pollDeviceAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }
  public async loginYouTubeWithToken(rawInput: string): Promise<IYouTubeAuthStatus> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.loginWithToken) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Login YouTube con cookie/token F12 non disponibile in questa versione del modulo.',
        retryable: false,
      });
    }
    const res = await bridge.loginWithToken(rawInput);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async logoutYouTubeAuth(): Promise<IYouTubeAuthStatus> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.logoutAuth) {
      return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
    }
    const res = await bridge.logoutAuth();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async syncYouTubeAccountSubscriptions(): Promise<{ ok: true; synced: number; subscriptions: IYouTubeChannelSummary[] }> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.syncAccountSubscriptions) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Sincronizzazione iscrizioni YouTube non disponibile.',
        retryable: false,
      });
    }
    const res = await bridge.syncAccountSubscriptions();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeVideoEngagement(videoId: string): Promise<IYouTubeVideoEngagement> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.getVideoEngagement) {
      return { ok: true, video_id: videoId, authenticated: false, like_count_text: '', rating: 'none' };
    }
    const res = await bridge.getVideoEngagement(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async rateYouTubeVideo(videoId: string, rating: YouTubeRating): Promise<{ ok: true; video_id: string; rating: YouTubeRating }> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.rateVideo) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Funzione Mi piace / Non mi piace non disponibile.',
        retryable: false,
      });
    }
    const res = await bridge.rateVideo(videoId, rating);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeComments(videoId: string): Promise<IYouTubeCommentsResponse> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.getVideoComments) {
      return { ok: true, video_id: videoId, comments: [] };
    }
    const res = await bridge.getVideoComments(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async postYouTubeComment(videoId: string, text: string): Promise<{ ok: true; comment: IYouTubeComment }> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.postVideoComment) {
      throw new ScenaApiException({
        ok: false,
        error_code: 'IPC_UNAVAILABLE',
        message: 'Invio commenti non disponibile.',
        retryable: false,
      });
    }
    const res = await bridge.postVideoComment(videoId, text);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async reportYouTubePlayback(videoId: string, posSec = 0): Promise<{ ok: true; reported: boolean }> {
    const bridge = this.requireYouTubeBridge();
    if (!bridge.reportPlayback) {
      return { ok: true, reported: false };
    }
    const res = await bridge.reportPlayback(videoId, posSec);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async toggleYouTubeSubscription(
    channel: IYouTubeChannelSummary
  ): Promise<{ ok: true; subscribed: boolean; subscriptions: IYouTubeChannelSummary[] }> {
    const res = await this.requireYouTubeBridge().toggleSubscription(channel);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async createYouTubePlaylist(name: string): Promise<{ ok: true; playlist: IYouTubePlaylist; playlists: IYouTubePlaylist[] }> {
    const res = await this.requireYouTubeBridge().createPlaylist(name);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async deleteYouTubePlaylist(id: string): Promise<{ ok: true; playlists: IYouTubePlaylist[] }> {
    const res = await this.requireYouTubeBridge().deletePlaylist(id);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async toggleYouTubePlaylistVideo(
    playlistId: string,
    video: IYouTubeVideo
  ): Promise<{ ok: true; added: boolean; playlists: IYouTubePlaylist[] }> {
    const res = await this.requireYouTubeBridge().togglePlaylistVideo(playlistId, video);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async clearYouTubeHistory(videoId = ''): Promise<{ ok: true; history: IYouTubeVideo[] }> {
    const res = await this.requireYouTubeBridge().clearHistory(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async updateYouTubeSettings(
    patch: Partial<IYouTubeFreeTubeSettings>
  ): Promise<{ ok: true; settings: IYouTubeFreeTubeSettings }> {
    const res = await this.requireYouTubeBridge().updateSettings(patch);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async importFromFreeTube(): Promise<IYouTubeStoreState & { imported: { subscriptions: number; playlists: number; history: number } }> {
    const res = await this.requireYouTubeBridge().importFromFreeTube();
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  public async getYouTubeStream(videoId: string): Promise<IYouTubeStream> {
    const res = await this.requireYouTubeBridge().getStream(videoId);
    if (!res.ok) throw new ScenaApiException(res);
    return res;
  }

  /* --- Twitch --- */
  public getTwitchAuthStatus(): Promise<ITwitchAuthStatus> {
    return this.request('GET', '/api/v1/twitch/auth/status');
  }

  public startTwitchDeviceAuth(): Promise<ITwitchDeviceStart> {
    return this.request('POST', '/api/v1/twitch/auth/device', {});
  }

  public pollTwitchDeviceAuth(deviceCode: string): Promise<{
    ok: true;
    status: 'pending' | 'authorized' | 'expired';
    message?: string;
    authenticated?: boolean;
    user?: ITwitchAuthStatus['user'];
  }> {
    return this.request('POST', '/api/v1/twitch/auth/poll', { device_code: deviceCode });
  }

  public loginTwitchWithToken(token: string): Promise<ITwitchAuthStatus> {
    return this.request('POST', '/api/v1/twitch/auth/token', { token });
  }

  public logoutTwitch(): Promise<ITwitchAuthStatus> {
    return this.request('POST', '/api/v1/twitch/auth/logout', {});
  }

  public getTwitchFollowed(): Promise<{
    ok: true;
    authenticated: boolean;
    streams: ITwitchStreamCard[];
  }> {
    return this.request('GET', '/api/v1/twitch/followed');
  }

  public getTwitchFavorites(): Promise<{
    ok: true;
    favorites: string[];
    streams: ITwitchStreamCard[];
  }> {
    return this.request('GET', '/api/v1/twitch/favorites');
  }

  public toggleTwitchFavorite(channel: string): Promise<{
    ok: true;
    channel: string;
    is_favorite: boolean;
    favorites: string[];
  }> {
    return this.request('POST', '/api/v1/twitch/favorites/toggle', { channel });
  }

  public getTwitchCategories(query = '', limit = 60): Promise<{
    ok: true;
    query: string;
    categories: ITwitchCategory[];
  }> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (query.trim()) params.set('q', query.trim());
    return this.request('GET', `/api/v1/twitch/categories?${params.toString()}`);
  }

  public getTwitchHome(category = '', limit = 36): Promise<{
    ok: true;
    active_category: string;
    categories: ITwitchCategory[];
    streams: ITwitchStreamCard[];
  }> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (category) params.set('category', category);
    return this.request('GET', `/api/v1/twitch/home?${params.toString()}`);
  }

  public searchTwitch(query: string): Promise<{ ok: true; query: string; streams: ITwitchStreamCard[] }> {
    return this.request('GET', `/api/v1/twitch/search?q=${encodeURIComponent(query)}`);
  }

  public getTwitchVods(channel: string): Promise<{ ok: true; channel: string; vods: ITwitchVod[] }> {
    return this.request('GET', `/api/v1/twitch/vods?channel=${encodeURIComponent(channel)}`);
  }

  public getTwitchLiveStream(channel: string, quality = ''): Promise<ITwitchStreamPlayback> {
    const params = new URLSearchParams({ channel });
    if (quality) params.set('quality', quality);
    return this.request('GET', `/api/v1/twitch/stream?${params.toString()}`);
  }

  public getTwitchVodStream(vodId: string, channel = '', quality = ''): Promise<ITwitchStreamPlayback> {
    const params = new URLSearchParams({ vod_id: vodId });
    if (channel) params.set('channel', channel);
    if (quality) params.set('quality', quality);
    return this.request('GET', `/api/v1/twitch/vod-stream?${params.toString()}`);
  }

  public getTwixySettings(): Promise<{ ok: true; settings: ITwixySettings }> {
    return this.request('GET', '/api/v1/twitch/settings');
  }

  public updateTwixySettings(patch: Partial<ITwixySettings>): Promise<{ ok: true; settings: ITwixySettings }> {
    return this.request('POST', '/api/v1/twitch/settings', patch);
  }

  public getTwitchEmotes(channel: string): Promise<ITwitchEmoteCatalog> {
    return this.request('GET', `/api/v1/twitch/emotes?channel=${encodeURIComponent(channel)}`);
  }

  public getTwitchLiveExtras(channel: string): Promise<ITwitchLiveExtras> {
    return this.request('GET', `/api/v1/twitch/live-extras?channel=${encodeURIComponent(channel)}`);
  }

  public sendTwitchChatMessage(channel: string, text: string): Promise<{ ok: true; message: ITwitchChatMessage }> {
    return this.request('POST', '/api/v1/twitch/chat/send', { channel, text });
  }

  public getTwitchClipStatus(channel: string): Promise<ITwitchClipBufferStatus> {
    return this.request('GET', `/api/v1/twitch/clip/status?channel=${encodeURIComponent(channel)}`);
  }

  public createTwitchClip(channel: string, title = '', durationSec = 30): Promise<ITwitchClipResult> {
    return this.request('POST', '/api/v1/twitch/clip', { channel, title, duration_sec: durationSec });
  }

  public subscribeTwitchChat(channel: string, onFrame: (frame: ITwitchChatSseFrame) => void): () => void {
    if (!this.isConfigured() || !channel) return () => { };
    const url = `${this.baseUrl}/api/v1/twitch/chat/events?channel=${encodeURIComponent(channel)}&token=${encodeURIComponent(this.token)}`;
    const es = new EventSource(url);
    const handle = (ev: MessageEvent) => {
      try {
        onFrame(JSON.parse(ev.data) as ITwitchChatSseFrame);
      } catch { }
    };
    es.addEventListener('chat', handle);
    return () => es.close();
  }

  /* --- Sport --- */
  public getSportMatches(opts: { sportType?: number; italyOnly?: boolean; query?: string; liveOnly?: boolean; force?: boolean } = {}): Promise<{
    ok: true;
    counts: Record<string, number>;
    italian_count?: number;
    all_count?: number;
    sports: ISportCategory[];
    matches: ISportMatch[];
    total: number;
  }> {
    const params = new URLSearchParams();
    if (opts.sportType) params.set('sport_type', String(opts.sportType));
    if (opts.italyOnly) params.set('italy_only', '1');
    if (opts.query) params.set('q', opts.query);
    if (opts.liveOnly) params.set('live_only', '1');
    if (opts.force) params.set('force', '1');
    const qs = params.toString();
    return this.request('GET', `/api/v1/sport/matches${qs ? `?${qs}` : ''}`);
  }

  public getSportMatchDetails(matchId: number, sportType = 1): Promise<ISportMatchDetails> {
    const params = new URLSearchParams({ match_id: String(matchId), sport_type: String(sportType) });
    return this.request('GET', `/api/v1/sport/match-details?${params.toString()}`);
  }

  public getSportStream(matchId: number, sportType = 1, streamIndex = 0): Promise<ISportStreamPlayback> {
    const params = new URLSearchParams({
      match_id: String(matchId),
      sport_type: String(sportType),
      stream_index: String(streamIndex),
    });
    return this.request('GET', `/api/v1/sport/stream?${params.toString()}`);
  }

  /* --- Anime --- */
  public getAnimeHome(page = 1): Promise<{
    ok: true;
    page?: number;
    latest_has_more?: boolean;
    recent_has_more?: boolean;
    latest_episodes: IAnimeLatestEpisode[];
    recently_added: IAnimeItem[];
    popular?: IAnimeItem[];
    ongoing?: IAnimeItem[];
  }> {
    return this.request('GET', `/api/v1/anime/home?page=${page}`);
  }

  public getAnimeGenres(): Promise<{ ok: true; genres: string[] }> {
    return this.request('GET', '/api/v1/anime/genres');
  }

  public getAnimeFilters(force = false): Promise<IAnimeFiltersResponse> {
    return this.request('GET', `/api/v1/anime/filters${force ? '?force=1' : ''}`);
  }

  public getAnimeArchive(filters: {
    query?: string;
    status?: string;
    genre?: string;
    studio?: string;
    letter?: string;
    format?: string;
    season?: string;
    year?: string;
    lang?: string;
    sort?: string;
    page?: number;
  }): Promise<{ ok: true; page: number; total?: number; has_more?: boolean; results: IAnimeItem[] }> {
    const params = new URLSearchParams();
    if (filters.query) params.set('q', filters.query);
    if (filters.status) params.set('status', filters.status);
    if (filters.genre) params.set('genre', filters.genre);
    if (filters.studio) params.set('studio', filters.studio);
    if (filters.letter) params.set('letter', filters.letter);
    if (filters.format) params.set('format', filters.format);
    if (filters.season) params.set('season', filters.season);
    if (filters.year) params.set('year', filters.year);
    if (filters.lang) params.set('lang', filters.lang);
    if (filters.sort) params.set('sort', filters.sort);
    if (filters.page) params.set('page', String(filters.page));
    return this.request('GET', `/api/v1/anime/archive?${params.toString()}`);
  }

  public getAnimeCalendar(weekOffset = 0): Promise<IAnimeCalendarResponse> {
    return this.request('GET', `/api/v1/anime/calendar?week_offset=${encodeURIComponent(String(weekOffset))}`);
  }

  public searchAnime(query: string): Promise<{ ok: true; query: string; results: IAnimeItem[] }> {
    return this.request('GET', `/api/v1/anime/search?q=${encodeURIComponent(query)}`);
  }

  public getAnimeDetail(slug: string): Promise<{
    ok: true;
    anime: IAnimeDetail;
    relations: IAnimeRelation[];
    debug_keys: string[];
  }> {
    return this.request('GET', `/api/v1/anime/detail?slug=${encodeURIComponent(slug)}`);
  }

  public getAnimeEpisodes(slug: string): Promise<{ ok: true; slug: string; episodes: IAnimeEpisode[] }> {
    return this.request('GET', `/api/v1/anime/episodes?slug=${encodeURIComponent(slug)}`);
  }

  public getAnimeStream(slug: string, episode: number, lang = 'SUB_ITA'): Promise<IAnimeStreamPlayback> {
    const params = new URLSearchParams({
      slug,
      episode: String(episode),
      lang,
    });
    return this.request('GET', `/api/v1/anime/stream?${params.toString()}`);
  }

  /* --- Film & Serie TV (StreamingCommunity) --- */
  public resolveScDomain(force = true): Promise<{ ok: true; domain: string; candidates: string[] }> {
    return this.request('GET', `/api/v1/sc/domain?force=${force ? '1' : '0'}`);
  }

  public getScHome(): Promise<{ ok: true; domain: string; sliders: IMovieTvSlider[] }> {
    return this.request('GET', '/api/v1/sc/home');
  }

  public getScFilters(force = false): Promise<IMovieTvFiltersResponse> {
    return this.request('GET', `/api/v1/sc/filters${force ? '?force=1' : ''}`);
  }

  public getScArchive(filters: {
    query?: string;
    type?: string;
    genre?: string;
    country?: string;
    year?: string;
    score?: string;
    service?: string;
    sort?: string;
    page?: number;
    limit?: number;
  }): Promise<IMovieTvArchiveResponse> {
    const params = new URLSearchParams();
    if (filters.query) params.set('q', filters.query);
    if (filters.type) params.set('type', filters.type);
    if (filters.genre) params.set('genre', filters.genre);
    if (filters.country) params.set('country', filters.country);
    if (filters.year) params.set('year', filters.year);
    if (filters.score) params.set('score', filters.score);
    if (filters.service) params.set('service', filters.service);
    if (filters.sort) params.set('sort', filters.sort);
    if (filters.page) params.set('page', String(filters.page));
    if (filters.limit) params.set('limit', String(filters.limit));
    return this.request('GET', `/api/v1/sc/archive?${params.toString()}`);
  }

  public getScUpcoming(): Promise<{ ok: true; domain: string; titles: IMovieTvTitle[] }> {
    return this.request('GET', '/api/v1/sc/upcoming');
  }

  public searchSc(query: string): Promise<{ ok: true; domain: string; query: string; total: number; titles: IMovieTvTitle[] }> {
    return this.request('GET', `/api/v1/sc/search?q=${encodeURIComponent(query)}`);
  }

  public getScTitleDetail(titleId: number, slug: string, season?: number): Promise<{
    ok: true;
    domain: string;
    title: IMovieTvTitleDetail;
  }> {
    const params = new URLSearchParams({ title_id: String(titleId), slug });
    if (season !== undefined) params.set('season', String(season));
    return this.request('GET', `/api/v1/sc/title?${params.toString()}`);
  }

  public getScStream(titleId: number, episodeId?: number): Promise<IMovieTvStreamPlayback> {
    const params = new URLSearchParams({ title_id: String(titleId) });
    if (episodeId !== undefined) params.set('episode_id', String(episodeId));
    return this.request('GET', `/api/v1/sc/stream?${params.toString()}`);
  }

  /* --- Bookmarks --- */
  public getBookmarks(): Promise<IBookmarksResponse> {
    return this.request('GET', '/api/v1/bookmarks');
  }

  public upsertBookmark(payload: Partial<IBookmarkItem> & { source: ScenaSource; media_id: string }): Promise<{ ok: true; item: IBookmarkItem }> {
    return this.request('POST', '/api/v1/bookmarks', payload);
  }

  public deleteBookmark(id: string): Promise<IBookmarksResponse & { removed: boolean; id: string }> {
    return this.request('POST', '/api/v1/bookmarks/remove', { id });
  }

  public toggleBookmarkPin(id: string, pinned?: boolean): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/pin', {
      id,
      ...(typeof pinned === 'boolean' ? { pinned } : {}),
    });
  }

  public checkBookmarksNow(): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/check', {});
  }

  public markBookmarkSeen(id: string): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/mark-seen', { id });
  }

  public updateBookmarkWatched(
    id: string,
    delta = 1,
    markAll = false,
    reset = false,
    season?: number
  ): Promise<IBookmarksResponse> {
    return this.request('POST', '/api/v1/bookmarks/watched', {
      id,
      delta,
      mark_all: markAll,
      reset,
      ...(typeof season === 'number' ? { season } : {}),
    });
  }

  /* --- WatchParty --- */
  public getWatchPartyState(): Promise<IWatchPartyState> {
    return this.request('GET', '/api/v1/watchparty/state');
  }

  public createWatchPartyRoom(nickname: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/create', { nickname });
  }

  public joinWatchPartyRoom(invite: string, nickname: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/join', { invite, nickname });
  }

  public leaveWatchPartyRoom(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/leave', {});
  }

  public reconnectWatchParty(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/reconnect', {});
  }

  public requestWatchPartySync(): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/req-sync', {});
  }

  public sendWatchPartyMedia(payload: {
    source: ScenaSource;
    media_id: string;
    title: string;
    pos_ms: number;
    paused: boolean;
    extra?: Record<string, unknown>;
  }): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/media', payload);
  }

  public sendWatchPartyControl(payload: {
    action: 'play' | 'pause' | 'seek' | 'sync';
    pos_ms: number;
    paused: boolean;
  }): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/control', payload);
  }

  public sendWatchPartyChat(text: string): Promise<IWatchPartyState> {
    return this.request('POST', '/api/v1/watchparty/chat', { text });
  }

  public subscribeWatchPartyEvents(onMessage: (msg: IWatchPartySseMessage) => void): () => void {
    if (!this.isConfigured()) return () => { };
    const url = `${this.baseUrl}/api/v1/watchparty/events?token=${encodeURIComponent(this.token)}`;
    const es = new EventSource(url);

    const handle = (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(ev.data) as IWatchPartySseMessage;
        onMessage(parsed);
      } catch {
        // Ignora frame SSE non JSON
      }
    };

    es.addEventListener('state', handle);
    es.addEventListener('wp', handle);

    return () => {
      es.close();
    };
  }

  /* --- Cronologia visualizzazioni per app --- */
  public getWatchHistory(source = '', limit = 250): Promise<IWatchHistoryResponse> {
    const params = new URLSearchParams();
    if (source) params.set('source', source);
    if (limit) params.set('limit', String(limit));
    const qs = params.toString();
    return this.request('GET', `/api/v1/history${qs ? `?${qs}` : ''}`);
  }

  public recordWatchHistory(payload: Partial<IWatchHistoryItem> & { source: ScenaSource; media_id: string }): Promise<{
    ok: true;
    recorded: boolean;
    disabled?: boolean;
    item?: IWatchHistoryItem;
  }> {
    return this.request('POST', '/api/v1/history/record', payload);
  }

  public removeWatchHistoryItem(entryId: string): Promise<{ ok: true; removed: boolean; counts: Record<string, number> }> {
    return this.request('DELETE', `/api/v1/history/${encodeURIComponent(entryId)}`);
  }

  public clearWatchHistory(source = ''): Promise<{ ok: true; cleared: number; source: string; counts: Record<string, number> }> {
    return this.request('POST', '/api/v1/history/clear', { source });
  }

  /* --- Global Cast --- */
  public getCastStatus(): Promise<{ ok: true; lan_ip: string; relay_port: number; session: ICastSession | null; prepared: boolean }> {
    return this.request('GET', '/api/v1/cast/status');
  }

  public discoverCastDevices(): Promise<{ ok: true; lan_ip: string; devices: ICastDevice[]; active_session: ICastSession | null }> {
    return this.request('GET', '/api/v1/cast/devices');
  }

  public prepareCastStream(media: ICastMediaPayload): Promise<ICastPreparedUrls> {
    return this.request('POST', '/api/v1/cast/prepare', { media });
  }

  public startCast(device: ICastDevice, media: ICastMediaPayload): Promise<{ ok: true; session: ICastSession }> {
    return this.request('POST', '/api/v1/cast/start', { device, media });
  }

  public stopCast(): Promise<{ ok: true; session: null }> {
    return this.request('POST', '/api/v1/cast/stop', {});
  }

  public addManualCastDevice(name: string, ip: string, port = 5555): Promise<{ ok: true; device: ICastDevice; devices: ICastDevice[] }> {
    return this.request('POST', '/api/v1/cast/manual', { name, ip, port });
  }

  public removeManualCastDevice(ip: string): Promise<{ ok: true; devices: ICastDevice[] }> {
    return this.request('DELETE', `/api/v1/cast/manual/${encodeURIComponent(ip)}`);
  }

  /* --- Store & Moduli --- */
  public getStoreOverview(opts: { refresh?: boolean; markSeen?: boolean } = {}): Promise<IStoreOverview> {
    const params = new URLSearchParams();
    if (opts.refresh) params.set('refresh', '1');
    if (opts.markSeen) params.set('mark_seen', '1');
    const qs = params.toString();
    return this.request('GET', `/api/v1/store/overview${qs ? `?${qs}` : ''}`);
  }

  public installStoreModule(moduleId: string): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/install', { module_id: moduleId });
  }

  public updateAllStoreModules(): Promise<{
    ok: true;
    updated: string[];
    failed: Array<{ id: string; error: string }>;
    overview: IStoreOverview;
  }> {
    return this.request('POST', '/api/v1/store/update-all', {});
  }

  public uninstallStoreModule(moduleId: string): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/uninstall', { module_id: moduleId });
  }

  public installStoreModuleZip(zipPath: string, sigB64 = ''): Promise<{ ok: true; overview: IStoreOverview }> {
    return this.request('POST', '/api/v1/store/install-zip', { zip_path: zipPath, sig_b64: sigB64 });
  }

  public getStoreModuleIconUrl(moduleId: string): string {
    if (!this.isConfigured() || !moduleId) return '';
    return `${this.baseUrl}/api/v1/store/icon?id=${encodeURIComponent(moduleId)}&token=${encodeURIComponent(this.token)}`;
  }

  public getGenericModuleHome(moduleId: string): Promise<{ ok: true; items: Array<Record<string, unknown>> }> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/home`);
  }

  public searchGenericModule(moduleId: string, query: string): Promise<{ ok: true; items: Array<Record<string, unknown>> }> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/search?q=${encodeURIComponent(query)}`);
  }

  public resolveGenericModule(moduleId: string, mediaId: string): Promise<Record<string, unknown>> {
    return this.request('GET', `/api/v1/modules/${encodeURIComponent(moduleId)}/resolve?id=${encodeURIComponent(mediaId)}`);
  }
}

export const scenaClient = new ScenaApiClient();

==================== FILE: src\shared\types\scena.types.ts ====================
export type ScenaTheme = 'dark' | 'black' | 'light';

export type PlayerExitBehavior = 'mini_player' | 'system_pip' | 'stop';

export type ScenaSource = 'youtube' | 'twitch' | 'sport' | 'anime' | 'movies_tv' | (string & {});

export type BookmarkCategory = 'tv' | 'upcoming_movie' | 'anime' | 'saved';

export interface IScenaApiError {
  ok: false;
  error_code: string;
  message: string;
  retryable: boolean;
  details?: Record<string, unknown>;
}

export interface IBackendInfo {
  ok: true;
  baseUrl: string;
  port: number;
  token: string;
  python: string;
}

export interface IStartupStatus {
  message: string;
  progress: number;
}

/* --- YouTube (FreeTube parity + OAuth sync/engagement/comments) --- */
export type YouTubeContentTab = 'videos' | 'shorts' | 'live' | 'posts';
export type YouTubeSidebarSection = 'trending' | 'subscriptions' | 'playlists' | 'history' | 'settings';
export type YouTubeRating = 'like' | 'dislike' | 'none';

export interface IYouTubeVideo {
  source: 'youtube';
  id: string;
  title: string;
  author: string;
  author_id: string;
  thumbnail_url: string;
  duration_sec: number;
  duration_text: string;
  views_text: string;
  published_text: string;
  is_live: boolean;
  is_short?: boolean;
  watched_at?: number;
  progress_sec?: number;
}

export interface IYouTubeChannelSummary {
  id: string;
  name: string;
  handle?: string;
  avatar_url?: string;
  banner_url?: string;
  subscribers_text?: string;
  video_count_text?: string;
  description?: string;
  added_at?: number;
}

export interface IYouTubePost {
  id: string;
  author: string;
  author_id: string;
  avatar_url: string;
  text: string;
  published_text: string;
  likes_text: string;
  image_url: string;
}

export interface IYouTubeComment {
  id: string;
  author: string;
  author_id: string;
  avatar_url: string;
  text: string;
  published_text: string;
  likes_text: string;
  reply_count?: number;
  is_pinned?: boolean;
}

export interface IYouTubeCommentsResponse {
  ok: true;
  video_id: string;
  total_text?: string;
  comments: IYouTubeComment[];
}

export interface IYouTubeVideoEngagement {
  ok: true;
  video_id: string;
  authenticated: boolean;
  like_count_text: string;
  rating: YouTubeRating;
}

export interface IYouTubePlaylist {
  id: string;
  name: string;
  videos: IYouTubeVideo[];
  created_at: number;
}

export interface IYouTubeFreeTubeSettings {
  region: string;
  lang: string;
  defaultQuality: string;
  autoplay: boolean;
  rememberHistory: boolean;
  hideShorts: boolean;
  hideLive: boolean;
  hidePosts: boolean;
  useEmbedFallback: boolean;
}

export interface IYouTubeAuthStatus {
  ok: true;
  authenticated: boolean;
  account_name: string;
  account_handle: string;
  account_avatar: string;
}

export interface IYouTubeDeviceAuthStart {
  ok: true;
  user_code: string;
  verification_url: string;
  expires_in: number;
  interval: number;
}

export interface IYouTubeDeviceAuthPoll {
  ok: true;
  status: 'pending' | 'authorized' | 'expired' | 'error' | 'idle';
  authenticated?: boolean;
  account_name?: string;
  account_handle?: string;
  account_avatar?: string;
  message?: string;
}

export interface IYouTubeStoreState {
  ok: true;
  subscriptions: IYouTubeChannelSummary[];
  account_subscriptions?: IYouTubeChannelSummary[];
  playlists: IYouTubePlaylist[];
  history: IYouTubeVideo[];
  settings: IYouTubeFreeTubeSettings;
  auth?: {
    authenticated: boolean;
    account_name: string;
    account_handle: string;
    account_avatar: string;
  };
}

export interface IYouTubeStream {
  ok: true;
  source: 'youtube';
  video_id: string;
  title: string;
  author: string;
  channel_id: string;
  description: string;
  duration_sec: number;
  view_count: number;
  is_live: boolean;
  thumbnail_url: string;
  stream_type: 'hls' | 'mp4' | 'split' | 'embed';
  fallback_reason?: string;
  age_restricted?: boolean;
  requires_auth?: boolean;
  playback_url: string;
  embed_url?: string;
  audio_url?: string;
  qualities: Array<{ label: string; url: string; mime_type: string }>;
}

/* --- Twitch --- */
export interface ITwitchAuthUser {
  id: string;
  login: string;
  display_name: string;
  avatar_url: string;
}

export interface ITwitchAuthStatus {
  ok: true;
  authenticated: boolean;
  user: ITwitchAuthUser | null;
}

export interface ITwitchDeviceStart {
  ok: true;
  device_code: string;
  user_code: string;
  verification_uri: string;
  expires_in: number;
  interval: number;
}

export interface ITwitchCategory {
  id: string;
  name: string;
  display_name: string;
  box_art_url: string;
  viewers: number;
}

export interface ITwitchStreamCard {
  source: 'twitch';
  login: string;
  display_name: string;
  title: string;
  game: string;
  viewers: number;
  is_live: boolean;
  has_vods: boolean;
  avatar_url: string;
  thumbnail_url: string;
  tags: string[];
}

export interface ITwitchVod {
  id: string;
  channel: string;
  display_name: string;
  title: string;
  duration: number;
  views: number;
  created_at: string;
  game: string;
  thumbnail_url: string;
  avatar_url: string;
  sub_only: boolean;
}

export interface ITwitchClipResult {
  ok: true;
  mode?: 'local' | 'twitch' | string;
  channel: string;
  display_name: string;
  slug: string;
  clip_url: string;
  edit_url: string;
  file_path?: string;
  file_name?: string;
  folder_path?: string;
  duration_sec?: number;
  buffered_sec?: number;
  size_bytes?: number;
  used_ffmpeg?: boolean;
  title: string;
}

export interface ITwitchClipBufferStatus {
  ok: true;
  channel: string;
  buffered_sec: number;
  segments_count: number;
  has_ffmpeg: boolean;
  clips_dir: string;
}

export interface ITwitchStreamPlayback {
  ok: true;
  source: 'twitch';
  channel: string;
  vod_id?: string;
  display_name?: string;
  title?: string;
  game?: string;
  viewers?: number;
  stream_type: 'hls';
  is_live: boolean;
  quality: string;
  qualities: string[];
  mode_label?: string;
  playback_url: string;
  backup_playback_url?: string;
}

export interface ITwixySettings {
  stream_mode: 'proxy_first' | 'direct_embed' | 'xtra_direct';
  default_quality: string;
  ad_stripper_enabled: boolean;
  chat_show_timestamps: boolean;
  chat_show_badges: boolean;
  chat_enable_third_party_emotes: boolean;
  chat_font_size: number;
}

export interface ITwitchChatSegment {
  type: 'text' | 'emote';
  text: string;
  url?: string;
  source?: string;
}

export interface ITwitchChatBadge {
  id: string;
  version: string;
  url: string;
  title: string;
}

export interface ITwitchChatMessage {
  id: string;
  user: string;
  login: string;
  color: string;
  text: string;
  segments: ITwitchChatSegment[];
  badges: ITwitchChatBadge[];
  is_action: boolean;
  is_first_msg: boolean;
  is_mod: boolean;
  is_sub: boolean;
  reply_to_user?: string;
  reply_to_text?: string;
  ts: number;
  is_system: boolean;
  is_self?: boolean;
}

export type ITwitchChatSseFrame =
  | {
    type: 'init';
    status?: { channel: string; connected: boolean; authenticated: boolean; username: string };
    history?: ITwitchChatMessage[];
  }
  | {
    type: 'status';
    data: { channel: string; connected: boolean; authenticated: boolean; username: string };
  }
  | {
    type: 'message';
    data: ITwitchChatMessage;
  };

export interface ITwitchEmoteItem {
  name: string;
  url: string;
  source: string;
}

export interface ITwitchEmoteCatalog {
  ok: true;
  channel: string;
  channel_emotes: ITwitchEmoteItem[];
  global_emotes: ITwitchEmoteItem[];
  emojis: string[];
}

export interface ITwitchHypeTrain {
  id: string;
  kind: 'normal' | 'treasure' | 'golden';
  level: number;
  progression: number;
  goal: number;
  total: number;
  pct: number;
  remaining_seconds: number;
  expires_at?: string;
  all_time_high_level: number;
  conductor: { name: string; avatar_url: string; source: string } | null;
  reward_emote_urls: string[];
}

export interface ITwitchPinnedMessage {
  id: string;
  type: string;
  sender_name: string;
  sender_color: string;
  pinned_by: string;
  text: string;
  fragments: Array<{ text: string; emote_url?: string }>;
}

export interface ITwitchPoll {
  id: string;
  title: string;
  status: string;
  total_voters: number;
  remaining_seconds: number;
  choices: Array<{ id: string; title: string; votes: number; pct: number }>;
}

export interface ITwitchPrediction {
  id: string;
  title: string;
  status: string;
  winning_outcome_id: string;
  total_points: number;
  outcomes: Array<{ id: string; title: string; color: string; users: number; points: number; pct: number }>;
}

export interface ITwitchLiveExtras {
  ok: true;
  channel: string;
  hype_train: ITwitchHypeTrain | null;
  pinned_messages: ITwitchPinnedMessage[];
  active_poll: ITwitchPoll | null;
  active_prediction: ITwitchPrediction | null;
}

/* --- Sport --- */
export interface ISportCategory {
  sport_type: number;
  name: string;
}

export interface ISportMatch {
  source: 'sport';
  match_id: number;
  sport_type: number;
  sport_name: string;
  league_name: string;
  league_logo: string;
  country_name: string;
  country_flag?: string;
  event_title: string;
  home_name: string;
  home_logo: string;
  home_flag?: string;
  home_score: number | string | null;
  away_name: string;
  away_logo: string;
  away_flag?: string;
  away_score: number | string | null;
  is_live: boolean;
  is_finished: boolean;
  minute_str: string;
  time_str: string;
  date_str: string;
  match_date_ms: number;
  has_stream: boolean;
  streams_count: number;
  hot: boolean;
  is_italian?: boolean;
}

export interface ISportMatchDetails {
  ok: true;
  match: ISportMatch | null;
  streams_count: number;
  events: Array<Record<string, unknown>>;
  stats: Array<Record<string, unknown>>;
  lineups: Record<string, unknown>;
}

export interface ISportStreamPlayback {
  ok: true;
  source: 'sport';
  match: ISportMatch;
  stream_type: 'hls' | 'mp4';
  playback_url: string;
  stream_index: number;
  available_streams: Array<{ index: number; label: string; stream_id: number }>;
}

/* --- Anime --- */
export interface IAnimeItem {
  source: 'anime';
  id: string;
  slug: string;
  title: string;
  title_orig: string;
  synopsis: string;
  cover_url: string;
  episode_count: number;
  status: string;
  status_raw?: string;
  format?: string;
  season?: string;
  score?: number | string | null;
  duration?: number | string | null;
  genres?: string[];
  studios?: string[];
  languages: string[];
  year?: number | string | null;
}

export interface IAnimeFilterFacet {
  id: string;
  slug: string;
  name: string;
  label: string;
  count: number;
}

export interface IAnimeFiltersResponse {
  ok: true;
  total_anime: number;
  genres: IAnimeFilterFacet[];
  studios: IAnimeFilterFacet[];
  years: number[];
  types: string[];
}

export interface IAnimeCalendarEntry {
  day: string;
  date_iso?: string;
  air_time: string;
  next_episode: number;
  language?: string;
  hiatus_note?: string;
  anime: IAnimeItem;
}

export interface IAnimeCalendarDay {
  day: string;
  day_short?: string;
  day_num?: number;
  month_short?: string;
  date_iso?: string;
  is_today?: boolean;
  items: IAnimeCalendarEntry[];
}

export interface IAnimeCalendarResponse {
  ok: true;
  week_offset?: number;
  week_start?: string;
  week_end?: string;
  week_label?: string;
  source?: string;
  today?: string;
  days: IAnimeCalendarDay[];
}

export interface IAnimeNextAiring {
  episode: number;
  airing_at: string;
  airing_ts: number;
  date_iso: string;
  date_it: string;
  air_time: string;
  is_today: boolean;
  hiatus_note?: string;
}

export interface IAnimeDetail extends IAnimeItem {
  banner_url: string;
  genres: string[];
  studios: string[];
  score?: number | string | null;
  format: string;
  season: string;
  duration?: number | string | null;
  trailer_url: string;
  alt_titles: string[];
  next_airing?: IAnimeNextAiring | null;
}

export interface IAnimeRelation {
  label: string;
  anime: IAnimeItem;
}

export interface IAnimeLatestEpisode {
  source: 'anime';
  episode_id: string;
  episode_number: number;
  language: string;
  languages: string[];
  created_at: string;
  anime: IAnimeItem;
}

export interface IAnimeEpisode {
  id: string;
  number: number;
  title: string;
  is_filler: boolean;
  air_date: string;
}

export interface IAnimeStreamPlayback {
  ok: true;
  source: 'anime';
  slug: string;
  title: string;
  episode_number: number;
  episode_title: string;
  stream_type: 'mp4' | 'hls';
  playback_url: string;
  language: string;
  quality: string;
  available_streams: Array<{ url: string; language: string; quality: string; server: string }>;
}

/* --- Film & Serie TV (StreamingCommunity) --- */
export interface IMovieTvTitle {
  source: 'movies_tv';
  id: number;
  slug: string;
  name: string;
  type: 'movie' | 'tv' | string;
  score?: number | string | null;
  sub_ita: boolean;
  seasons_count: number;
  last_air_date: string;
  release_date?: string;
  genres?: string[];
  poster_url: string;
  backdrop_url: string;
}

export interface IMovieTvFilterOption {
  id: string;
  name: string;
}

export interface IMovieTvFiltersResponse {
  ok: true;
  domain: string;
  types: IMovieTvFilterOption[];
  genres: IMovieTvFilterOption[];
  countries: string[];
  years: string[];
  scores: number[];
  services: IMovieTvFilterOption[];
}

export interface IMovieTvArchiveResponse {
  ok: true;
  domain: string;
  page: number;
  offset: number;
  limit: number;
  total: number;
  has_more: boolean;
  titles: IMovieTvTitle[];
}

export interface IMovieTvSlider {
  name: string;
  label: string;
  titles: IMovieTvTitle[];
}

export interface IMovieTvSeason {
  id: number;
  number: number;
  name: string;
  episodes_count: number;
}

export interface IMovieTvEpisode {
  id: number;
  number: number;
  name: string;
  plot: string;
  duration?: number | null;
  thumbnail_url: string;
}

export interface IMovieTvTitleDetail extends IMovieTvTitle {
  plot: string;
  status: string;
  quality: string;
  seasons: IMovieTvSeason[];
  current_season: number;
  episodes: IMovieTvEpisode[];
}

export interface IMovieTvStreamPlayback {
  ok: true;
  source: 'movies_tv';
  title_id: number;
  episode_id: number | null;
  stream_type: 'hls';
  playback_url: string;
  can_play_fhd: boolean;
}

/* --- Bookmarks --- */
export interface IBookmarkItem {
  id: string;
  source: ScenaSource;
  media_id: string;
  slug: string;
  title: string;
  category: BookmarkCategory;
  aspect: '16:9' | '2:3';
  cover_url: string;
  progress_label: string;
  progress_sec: number;
  duration_sec: number;
  known_episodes: number;
  watched_episodes?: number;
  unseen_episodes?: number;
  known_seasons: number;
  tracked_season?: number;
  seasons_info?: Array<{ number: number; episodes_count: number }>;
  watched_by_season?: Record<string, number>;
  track_releases?: boolean;
  is_upcoming: boolean;
  series_status?: 'ongoing' | 'completed' | 'upcoming' | 'unknown' | string;
  is_ongoing?: boolean;
  has_new_release: boolean;
  notify_new_release?: boolean;
  release_badge: string;
  pinned?: boolean;
  extra: Record<string, unknown>;
  created_at: number;
  updated_at: number;
}

export interface IBookmarksResponse {
  ok: true;
  items: IBookmarkItem[];
  new_releases_count: number;
  notify_releases_count?: number;
  last_check_ts: number;
  checking: boolean;
}

/* --- WatchParty --- */
export interface IWatchPartyPeer {
  nick: string;
  is_leader: boolean;
  last_seen: number;
}

export interface IWatchPartyMedia {
  source?: ScenaSource | '';
  media_id?: string;
  title?: string;
  pos_ms?: number;
  paused?: boolean;
  extra?: Record<string, unknown>;
  module_version?: string;
  watchparty_protocol?: number;
}

export interface IWatchPartyChatMessage {
  id: string;
  sender_id: string;
  nick: string;
  is_leader: boolean;
  text: string;
  ts: number;
  is_self?: boolean;
}

export interface IWatchPartyState {
  ok: true;
  status: 'disconnected' | 'connecting' | 'connected' | 'reconnecting' | string;
  connected: boolean;
  is_leader: boolean;
  room_code: string;
  invite_token: string;
  topic: string;
  broker: string;
  transport: string;
  peers: IWatchPartyPeer[];
  current_media: IWatchPartyMedia;
  chat_messages?: IWatchPartyChatMessage[];
  clock_offset_sec: number;
  clock_skew_warning?: boolean;
  leader_disconnected?: boolean;
  watchparty_protocol?: number;
  last_error: string;
}

export interface IWatchPartySseMessage {
  event: {
    event: string;
    sender_id?: string;
    nick?: string;
    packet?: Record<string, unknown>;
    error?: string;
  };
  state: IWatchPartyState;
}

/* --- Global Cast --- */
export interface ICastDevice {
  id: string;
  name: string;
  model: string;
  kind: 'chromecast' | 'dlna' | 'firestick' | string;
  ip: string;
  port: number;
  control_url?: string;
  adb_ready?: boolean;
  kodi_ready?: boolean;
  video_capable?: boolean;
  manual?: boolean;
}

export interface ICastMediaPayload {
  source: ScenaSource;
  title: string;
  stream_type: 'hls' | 'mp4' | 'split' | 'embed';
  fallback_reason?: string;
  playback_url: string;
  audio_url?: string;
  embed_url?: string;
  is_live?: boolean;
}

export interface ICastSession {
  active: boolean;
  kind: 'chromecast' | 'dlna' | 'firestick' | string;
  mode: string;
  device_name: string;
  ip: string;
  port: number;
  player_label: string;
  title: string;
  source: string;
  stream_url: string;
  player_page_url: string;
}

export interface ICastPreparedUrls {
  ok: true;
  sid: string;
  lan_ip: string;
  relay_port: number;
  stream_url: string;
  player_page_url: string;
  stream_type: string;
}

/* --- Cronologia visualizzazioni per app --- */
export interface IWatchHistoryItem {
  id: string;
  source: ScenaSource;
  kind: 'live' | 'vod' | 'episode' | 'movie' | 'video' | string;
  media_id: string;
  title: string;
  subtitle: string;
  cover_url: string;
  slug?: string;
  media_type?: string;
  season_number?: number | null;
  episode_id?: number | null;
  episode_number?: number | null;
  lang?: string;
  vod_id?: string;
  channel?: string;
  progress_sec: number;
  duration_sec: number;
  watched_at: number;
  extra?: Record<string, unknown>;
}

export interface IWatchHistoryResponse {
  ok: true;
  items: IWatchHistoryItem[];
  counts: Record<string, number>;
  sizes_bytes?: Record<string, number>;
  history_enabled: Record<string, boolean>;
}

/* --- Settings --- */
export interface ISettingsData {
  theme: ScenaTheme;
  player_exit_behavior?: PlayerExitBehavior;
  streaming_community_domain: string;
  streaming_community_override: string;
  streaming_community_domain_checked_at: number;
  watch_party_nickname: string;
  watch_party_custom_broker?: {
    host: string;
    port: number;
    username: string;
    has_password?: boolean;
    password?: string;
    clear_password?: boolean;
  };
  watch_party_link_base_url?: string;
  store_catalog_url?: string;
  store_channel?: 'stable' | 'beta';
  bookmarks_check_interval_min: number;
  history_enabled?: Record<string, boolean>;
}

/* --- Store & Moduli --- */
export interface IInstalledModule {
  id: string;
  name: string;
  description: string;
  icon: string;
  category: string;
  version: string;
  min_core: string;
  watchparty_protocol: number;
  ui_page: 'generic' | 'youtube' | 'twitch' | 'sport' | 'anime' | 'movies_tv' | string;
  permissions: string[];
  dependencies: string[];
  changelog: string;
  installed: true;
  size?: number;
  previous_versions: string[];
  load_error?: string;
}

export interface ICatalogAppCard {
  id: string;
  name: string;
  description: string;
  icon: string;
  category: string;
  version: string;
  installed_version?: string;
  min_core: string;
  core_compatible: boolean;
  core_requirement_message: string;
  size: number;
  changelog: string;
  channel: string;
  is_new: boolean;
}

export interface IStoreOverview {
  ok: true;
  core_version: string;
  watchparty_protocol: number;
  offline: boolean;
  catalog_error: string;
  checked_at: number;
  installed: IInstalledModule[];
  total_installed_size?: number;
  updates: ICatalogAppCard[];
  discover: ICatalogAppCard[];
  badge_count: number;
  updates_count: number;
  unread_new_count: number;
}

export interface ISourceHealth {
  ok: boolean;
  engine: string;
  error?: string;
}

export interface ISettingsResponse {
  ok: true;
  settings: ISettingsData;
  sources?: Record<string, ISourceHealth>;
}

/* --- Player target --- */
export interface IPlayerTarget {
  source: ScenaSource;
  mediaId: string;
  title: string;
  subtitle?: string;
  coverUrl?: string;
  slug?: string;
  mediaType?: string;
  seasonNumber?: number;
  episodeId?: number;
  episodeNumber?: number;
  lang?: string;
  sportType?: number;
  sportStreamIndex?: number;
  vodId?: string;
  startPosSec?: number;
  startPaused?: boolean;
}

export interface ICoreUpdateStatus {
  status: 'idle' | 'checking' | 'available' | 'downloading' | 'downloaded' | 'not-available' | 'error' | 'dev' | string;
  currentVersion: string;
  availableVersion: string;
  progress: number;
  message: string;
  releaseNotes?: string;
  releaseName?: string;
  releaseDate?: string;
}

/* --- Electron preload bridge --- */
export interface IScenaElectronBridge {
  getBackendInfo: () => Promise<IBackendInfo | IScenaApiError>;
  onStartupStatus: (cb: (payload: IStartupStatus) => void) => () => void;
  onNavCommand?: (cb: (cmd: 'back' | 'forward') => void) => () => void;
  youtube: {
    getHome: (tab?: YouTubeContentTab) => Promise<{ ok: true; tab?: string; videos: IYouTubeVideo[]; posts?: IYouTubePost[] } | IScenaApiError>;
    search: (query: string, tab?: YouTubeContentTab | 'channels') => Promise<{ ok: true; query: string; tab?: string; videos: IYouTubeVideo[]; channels?: IYouTubeChannelSummary[]; posts?: IYouTubePost[] } | IScenaApiError>;
    getChannel: (channelId: string, tab?: YouTubeContentTab) => Promise<{ ok: true; tab: string; channel: IYouTubeChannelSummary; videos: IYouTubeVideo[]; posts: IYouTubePost[] } | IScenaApiError>;
    getSubscriptionsFeed: (tab?: YouTubeContentTab, force?: boolean) => Promise<{ ok: true; tab: string; subscriptions_count: number; videos: IYouTubeVideo[]; posts: IYouTubePost[] } | IScenaApiError>;
    getState: () => Promise<IYouTubeStoreState | IScenaApiError>;
    getAuthStatus?: () => Promise<IYouTubeAuthStatus | IScenaApiError>;
    startDeviceAuth?: () => Promise<IYouTubeDeviceAuthStart | IScenaApiError>;
    pollDeviceAuth?: () => Promise<IYouTubeDeviceAuthPoll | IScenaApiError>;
    loginWithToken?: (rawToken: string) => Promise<IYouTubeAuthStatus | IScenaApiError>;
    logoutAuth?: () => Promise<IYouTubeAuthStatus | IScenaApiError>;
    syncAccountSubscriptions?: () => Promise<{ ok: true; synced: number; subscriptions: IYouTubeChannelSummary[] } | IScenaApiError>;
    getVideoEngagement?: (videoId: string) => Promise<IYouTubeVideoEngagement | IScenaApiError>;
    rateVideo?: (videoId: string, rating: YouTubeRating) => Promise<{ ok: true; video_id: string; rating: YouTubeRating } | IScenaApiError>;
    getVideoComments?: (videoId: string) => Promise<IYouTubeCommentsResponse | IScenaApiError>;
    postVideoComment?: (videoId: string, text: string) => Promise<{ ok: true; comment: IYouTubeComment } | IScenaApiError>;
    reportPlayback?: (videoId: string, posSec?: number) => Promise<{ ok: true; reported: boolean } | IScenaApiError>;
    openPipWindow?: (opts: { embedUrl: string; title?: string }) => Promise<{ ok: boolean; message?: string }>;
    closePipWindow?: () => Promise<{ ok: boolean }>;
    onPipClosed?: (cb: (payload: { time: number }) => void) => () => void;
    toggleSubscription: (channel: IYouTubeChannelSummary) => Promise<{ ok: true; subscribed: boolean; subscriptions: IYouTubeChannelSummary[] } | IScenaApiError>;
    createPlaylist: (name: string) => Promise<{ ok: true; playlist: IYouTubePlaylist; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    deletePlaylist: (id: string) => Promise<{ ok: true; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    togglePlaylistVideo: (playlistId: string, video: IYouTubeVideo) => Promise<{ ok: true; added: boolean; playlists: IYouTubePlaylist[] } | IScenaApiError>;
    clearHistory: (videoId?: string) => Promise<{ ok: true; history: IYouTubeVideo[] } | IScenaApiError>;
    updateSettings: (patch: Partial<IYouTubeFreeTubeSettings>) => Promise<{ ok: true; settings: IYouTubeFreeTubeSettings } | IScenaApiError>;
    importFromFreeTube: () => Promise<(IYouTubeStoreState & { imported: { subscriptions: number; playlists: number; history: number } }) | IScenaApiError>;
    getStream: (videoId: string) => Promise<IYouTubeStream | IScenaApiError>;
  };
  copyText: (text: string) => Promise<boolean>;
  openExternal?: (url: string) => Promise<boolean>;
  showItemInFolder?: (filePath: string) => Promise<boolean>;
  openPath?: (filePath: string) => Promise<boolean>;
  setNativeTheme: (theme: ScenaTheme) => Promise<boolean>;
  notifyRendererReady?: () => Promise<boolean>;
  setWindowFullscreen?: (fs: boolean) => Promise<boolean>;
  consumeDeepLink?: () => Promise<string | null>;
  onDeepLink?: (cb: (url: string) => void) => () => void;
  reloadElectronModules?: () => Promise<{ ok: boolean; youtubeLoaded?: boolean }>;
  pickModuleZip?: () => Promise<{ ok: boolean; filePath?: string; canceled?: boolean }>;
  setWatchPartyActive?: (active: boolean) => Promise<boolean>;
  getCoreUpdateStatus?: () => Promise<ICoreUpdateStatus>;
  isPortable?: () => Promise<{ portable: boolean; dataDir: string }>;
  getStartupNotify?: () => Promise<{ ok: boolean; openAtLogin: boolean; supported: boolean; portable?: boolean }>;
  setStartupNotify?: (enabled: boolean) => Promise<{ ok: boolean; openAtLogin?: boolean; message?: string }>;
  testEpisodeNotification?: () => Promise<{ ok: boolean; message?: string }>;
  checkCoreUpdate?: () => Promise<{ ok: boolean; state?: ICoreUpdateStatus; message?: string }>;
  installCoreUpdate?: () => Promise<{ ok: boolean; blockedByWatchParty?: boolean; message?: string }>;
  onCoreUpdateStatus?: (cb: (status: ICoreUpdateStatus) => void) => () => void;
}

declare global {
  interface Window {
    scena?: IScenaElectronBridge;
    __scenaRemoteExec?: (cmd: Record<string, unknown>) => Promise<Record<string, unknown>> | Record<string, unknown>;
    __scenaAutoFullscreen?: boolean;
  }
}


