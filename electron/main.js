/**
 * SCENA Electron Main Process
 * - Avvia il backend Python 3.12 su 127.0.0.1:0 con token segreto 256-bit
 * - Sblocca autoplay audio Chromium per stream Twitch/HLS
 * - Instrada i flussi YouTube (HLS, MP4 e split adaptive) tramite proxy locale con supporto Range
 */

const { app, BrowserWindow, clipboard, dialog, ipcMain, nativeTheme, Notification, screen, session, shell, WebContentsView } = require('electron');
const { spawn, spawnSync } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const https = require('https');
const os = require('os');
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
let ytNativePipActive = false;
let ytNativePipSilentExit = false;
let ytNativePipWatchdog = null;
let backgroundExitTimer = null;
let releaseNotifyTimer = null;
const notifiedKnownBySeries = new Map();

if (process.platform === 'win32') {
  try {
    app.setAppUserModelId('app.scena.desktop');
  } catch (_) { }
}

let cachedYouTubeService = null;
let cachedYouTubePath = '';
let cachedYouTubeLoadError = '';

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
  let resolvedEntry = '';
  const devSrcEntry = !app.isPackaged ? path.join(PROJECT_ROOT, 'modules_src', 'youtube', 'youtube_service.js') : '';
  const activeFile = path.join(rp.modulesDir, 'youtube', 'active.json');

  try {
    if (devSrcEntry && fs.existsSync(devSrcEntry)) {
      resolvedEntry = devSrcEntry;
    } else {
      if (!fs.existsSync(activeFile)) {
        cachedYouTubeService = null;
        cachedYouTubePath = '';
        return null;
      }
      const activeMeta = JSON.parse(fs.readFileSync(activeFile, 'utf-8'));
      const ver = String(activeMeta?.active || '').trim();
      if (!ver) return null;
      const modDir = path.join(rp.modulesDir, 'youtube', ver);
      const mfPath = path.join(modDir, 'manifest.json');
      if (!fs.existsSync(mfPath)) return null;
      const mf = JSON.parse(fs.readFileSync(mfPath, 'utf-8'));
      const entryRel = String(mf?.entry?.electron || 'youtube_service.js').trim();
      resolvedEntry = path.resolve(modDir, entryRel);
      if (!resolvedEntry.startsWith(path.resolve(modDir) + path.sep) || !fs.existsSync(resolvedEntry)) {
        return null;
      }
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
    cachedYouTubeLoadError = '';
    return svc;
  } catch (err) {
    cachedYouTubeService = null;
    cachedYouTubePath = '';
    cachedYouTubeLoadError = err?.message || String(err);
    console.error('[SCENA] Errore caricamento modulo YouTube:', err);
    return null;
  }
}

function callYouTubeModule(method, ...args) {
  const svc = loadYouTubeModule();
  if (!svc || typeof svc[method] !== 'function') {
    if (cachedYouTubeLoadError) {
      return {
        ok: false,
        error_code: 'YOUTUBE_MODULE_LOAD_ERROR',
        message: `Errore caricamento modulo YouTube: ${cachedYouTubeLoadError}`,
        retryable: true,
      };
    }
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
let mpvOverlayWindow = null;
let mpvOverlayReady = false;
let mpvOverlayLastState = null;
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
  autoUpdater.autoDownload = false;
  autoUpdater.autoInstallOnAppQuit = false;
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
      message: ver
        ? `Nuova versione SCENA ${ver} disponibile. Scegli «Scarica ora» per iniziare il download.`
        : 'Aggiornamento disponibile. Scegli «Scarica ora» per iniziare il download.',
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
        ? `SCENA ${ver} scaricato e pronto. Clicca «Installa e riavvia» quando vuoi (nessuna installazione automatica alla chiusura).`
        : 'Aggiornamento scaricato e pronto. Clicca «Installa e riavvia» quando vuoi.',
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
    if (backgroundExitTimer) {
      clearTimeout(backgroundExitTimer);
      backgroundExitTimer = null;
    }
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      if (!mainWindow.isVisible()) mainWindow.show();
      mainWindow.focus();
    } else {
      createMainWindow({ forceShow: true });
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

function stopBackend(syncTreeKill = false) {
  if (pyProc) {
    const pid = pyProc.pid;
    try {
      if (process.platform === 'win32' && pid && syncTreeKill) {
        spawnSync('taskkill', ['/F', '/T', '/PID', String(pid)], {
          windowsHide: true,
          timeout: 4500,
        });
      } else if (!pyProc.killed) {
        pyProc.kill();
        if (process.platform === 'win32' && pid) {
          spawn('taskkill', ['/F', '/T', '/PID', String(pid)], {
            windowsHide: true,
            stdio: 'ignore',
          });
        }
      }
    } catch (_) { }
  }
  pyProc = null;
}

const activeYtDownloads = new Map();

function findFfmpegBinary() {
  const rp = getRuntimePaths();
  const exeName = process.platform === 'win32' ? 'ffmpeg.exe' : 'ffmpeg';
  const candidates = [
    path.join(rp.binDir, exeName),
    path.join(rp.dataDir, 'bin', exeName),
    path.join(rp.modulesDir, 'youtube', 'bin', exeName),
    path.join(rp.modulesDir, 'twitch', 'bin', exeName),
    path.join(rp.resourcesDir, exeName),
    path.join(PROJECT_ROOT, 'build_assets', 'bin', exeName),
    path.join(PROJECT_ROOT, 'vendor', 'ffmpeg', exeName),
    path.join(PROJECT_ROOT, 'vendor', 'twixy', exeName),
  ];
  if (process.platform === 'win32') {
    const localApp = process.env.LOCALAPPDATA || '';
    if (localApp) {
      candidates.push(path.join(localApp, 'Microsoft', 'WinGet', 'Links', 'ffmpeg.exe'));
    }
    candidates.push('C:\\ffmpeg\\bin\\ffmpeg.exe');
  }
  for (const c of candidates) {
    try {
      if (c && fs.existsSync(c) && fs.statSync(c).size > 1_000_000) return c;
    } catch (_) { }
  }
  try {
    const cmd = process.platform === 'win32' ? 'where' : 'which';
    const res = spawnSync(cmd, [exeName], { encoding: 'utf-8', windowsHide: true, timeout: 2000 });
    if (res && res.status === 0 && res.stdout) {
      const first = res.stdout.split(/\r?\n/).map((s) => s.trim()).find(Boolean);
      if (first && fs.existsSync(first)) return first;
    }
  } catch (_) { }
  return '';
}

let ffmpegDownloadPromise = null;
const ffmpegStatusListeners = new Set();
let ffmpegLastStatus = { msg: 'Scarico FFmpeg automaticamente (solo la prima volta)…', pct: 6 };

function broadcastFfmpegStatus(msg, pct) {
  ffmpegLastStatus = { msg, pct };
  for (const fn of ffmpegStatusListeners) {
    try { fn(msg, pct); } catch (_) { }
  }
}

function downloadBinaryWithStallTimeout(rawUrl, destPath, onProgress, redirectCount = 0) {
  return new Promise((resolve, reject) => {
    if (redirectCount > 8) {
      reject(new Error('Troppi redirect durante il download di FFmpeg.'));
      return;
    }
    let u;
    try { u = new URL(rawUrl); } catch (_) {
      reject(new Error('URL FFmpeg non valido.'));
      return;
    }
    const client = u.protocol === 'http:' ? http : https;
    let settled = false;
    let stallTimer = null;
    let out = null;
    const finish = (err) => {
      if (settled) return;
      settled = true;
      if (stallTimer) { clearTimeout(stallTimer); stallTimer = null; }
      if (out) { try { out.destroy(); } catch (_) { } }
      if (err) reject(err);
      else resolve(destPath);
    };
    const bumpStall = (reqRef) => {
      if (stallTimer) clearTimeout(stallTimer);
      stallTimer = setTimeout(() => {
        try { reqRef.destroy(new Error('Timeout inattività durante il download di FFmpeg.')); } catch (_) { }
        finish(new Error('Timeout inattività durante il download di FFmpeg.'));
      }, 25_000);
    };
    const req = client.get(
      {
        hostname: u.hostname,
        port: u.port || (u.protocol === 'http:' ? 80 : 443),
        path: u.pathname + u.search,
        headers: { 'User-Agent': 'SCENA-Desktop/2.1', Accept: '*/*' },
        timeout: 20_000,
      },
      (res) => {
        const status = Number(res.statusCode || 0);
        if ([301, 302, 303, 307, 308].includes(status) && res.headers.location) {
          res.resume();
          if (stallTimer) { clearTimeout(stallTimer); stallTimer = null; }
          const nextUrl = new URL(res.headers.location, rawUrl).toString();
          downloadBinaryWithStallTimeout(nextUrl, destPath, onProgress, redirectCount + 1).then(
            () => finish(null),
            (e) => finish(e)
          );
          return;
        }
        if (status < 200 || status >= 300) {
          res.resume();
          finish(new Error(`Download FFmpeg fallito (HTTP ${status}).`));
          return;
        }
        const totalBytes = Number(res.headers['content-length'] || 0) || 0;
        let receivedBytes = 0;
        let lastEmitAt = 0;
        out = fs.createWriteStream(destPath);
        out.on('error', (err) => finish(err));
        res.on('data', (chunk) => {
          receivedBytes += chunk.length;
          bumpStall(req);
          const now = Date.now();
          if (onProgress && (now - lastEmitAt >= 250 || (totalBytes > 0 && receivedBytes >= totalBytes))) {
            lastEmitAt = now;
            onProgress(receivedBytes, totalBytes);
          }
        });
        res.on('error', (err) => finish(err));
        out.on('finish', () => {
          out = null;
          finish(null);
        });
        res.pipe(out);
      }
    );
    bumpStall(req);
    req.on('timeout', () => {
      try { req.destroy(new Error('Timeout connessione download FFmpeg.')); } catch (_) { }
      finish(new Error('Timeout connessione download FFmpeg.'));
    });
    req.on('error', (err) => finish(err));
  });
}

function extractFfmpegFromZipAsync(tmpZip, destPath) {
  return new Promise((resolve, reject) => {
    const destDir = path.dirname(destPath);
    const ffprobeDest = path.join(destDir, 'ffprobe.exe');
    const psCmd = [
      "Add-Type -AssemblyName System.IO.Compression.FileSystem;",
      `$z=[System.IO.Compression.ZipFile]::OpenRead('${tmpZip.replace(/'/g, "''")}');`,
      "$e=$z.Entries | Where-Object { $_.Name -ieq 'ffmpeg.exe' } | Select-Object -First 1;",
      "if(-not $e){ $z.Dispose(); exit 2 };",
      `[System.IO.Compression.ZipFileExtensions]::ExtractToFile($e, '${destPath.replace(/'/g, "''")}', $true);`,
      "$p=$z.Entries | Where-Object { $_.Name -ieq 'ffprobe.exe' } | Select-Object -First 1;",
      `if($p){ try { [System.IO.Compression.ZipFileExtensions]::ExtractToFile($p, '${ffprobeDest.replace(/'/g, "''")}', $true) } catch {} };`,
      "$z.Dispose();"
    ].join(' ');
    const child = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', psCmd], {
      windowsHide: true,
      stdio: 'ignore',
    });
    const timer = setTimeout(() => {
      try { child.kill('SIGKILL'); } catch (_) { }
      reject(new Error('Timeout estrazione FFmpeg.'));
    }, 90_000);
    child.on('error', (err) => {
      clearTimeout(timer);
      reject(err);
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      if (code === 0 && fs.existsSync(destPath) && fs.statSync(destPath).size > 1_000_000) {
        resolve(destPath);
      } else {
        reject(new Error(`Estrazione di ffmpeg.exe non riuscita (codice ${code}).`));
      }
    });
  });
}

async function ensureFfmpegBinary(ctrl = null, onStatus = null) {
  const existing = findFfmpegBinary();
  if (existing) return existing;
  if (process.platform !== 'win32') return '';

  if (typeof onStatus === 'function') {
    ffmpegStatusListeners.add(onStatus);
  }
  const cleanupListener = () => {
    if (typeof onStatus === 'function') ffmpegStatusListeners.delete(onStatus);
  };

  if (ffmpegDownloadPromise) {
    if (typeof onStatus === 'function') {
      onStatus(ffmpegLastStatus.msg || 'Scarico FFmpeg automaticamente…', ffmpegLastStatus.pct || 8);
    }
    try {
      return await ffmpegDownloadPromise;
    } finally {
      cleanupListener();
    }
  }

  const rp = getRuntimePaths();
  const binDir = path.join(rp.dataDir, 'bin');
  const destPath = path.join(binDir, 'ffmpeg.exe');
  const tmpZip = path.join(os.tmpdir(), `scena_ffmpeg_${Date.now()}.zip`);

  ffmpegDownloadPromise = (async () => {
    try {
      fs.mkdirSync(binDir, { recursive: true });
      try {
        if (fs.existsSync(destPath) && fs.statSync(destPath).size <= 1_000_000) fs.unlinkSync(destPath);
      } catch (_) { }
      const urls = [
        'https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip',
        'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip',
        'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip',
      ];
      let downloaded = false;
      let lastErr = null;
      for (const u of urls) {
        try {
          broadcastFfmpegStatus('Scarico FFmpeg automaticamente (solo la prima volta)…', 6);
          await downloadBinaryWithStallTimeout(u, tmpZip, (rec, tot) => {
            if (tot > 0) {
              const p = Math.round((rec / tot) * 100);
              const barPct = Math.min(24, Math.max(6, 6 + Math.round((rec / tot) * 18)));
              broadcastFfmpegStatus(`Scarico FFmpeg (${p}%)…`, barPct);
            } else {
              const mb = (rec / (1024 * 1024)).toFixed(1);
              broadcastFfmpegStatus(`Scarico FFmpeg (${mb} MB)…`, 14);
            }
          });
          downloaded = true;
          break;
        } catch (err) {
          lastErr = err;
          try { if (fs.existsSync(tmpZip)) fs.unlinkSync(tmpZip); } catch (_) { }
        }
      }
      if (!downloaded) {
        throw lastErr || new Error('Impossibile scaricare FFmpeg automaticamente.');
      }
      broadcastFfmpegStatus('Estrazione FFmpeg in corso…', 25);
      await extractFfmpegFromZipAsync(tmpZip, destPath);
      return destPath;
    } finally {
      try { if (fs.existsSync(tmpZip)) fs.unlinkSync(tmpZip); } catch (_) { }
      ffmpegDownloadPromise = null;
    }
  })();

  try {
    return await ffmpegDownloadPromise;
  } finally {
    cleanupListener();
  }
}

function sanitizeDownloadFilename(rawTitle, ext) {
  const base = String(rawTitle || 'youtube_video')
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 120) || 'youtube_video';
  const cleanExt = String(ext || 'mp4').replace(/[^a-z0-9]/gi, '').toLowerCase() || 'mp4';
  return `${base}.${cleanExt}`;
}

function uniqueFilePath(dir, filename) {
  const parsed = path.parse(filename);
  let candidate = path.join(dir, filename);
  let idx = 1;
  while (fs.existsSync(candidate) && idx < 500) {
    candidate = path.join(dir, `${parsed.name} (${idx})${parsed.ext}`);
    idx += 1;
  }
  return candidate;
}

function resolveDownloadDir() {
  try {
    const rp = getRuntimePaths();
    if (rp.configPath && fs.existsSync(rp.configPath)) {
      const cfg = JSON.parse(fs.readFileSync(rp.configPath, 'utf-8'));
      const custom = String(cfg?.download_dir || '').trim();
      if (custom) {
        fs.mkdirSync(custom, { recursive: true });
        return custom;
      }
    }
  } catch (_) { }
  try {
    return app.getPath('downloads');
  } catch (_) {
    return os.homedir();
  }
}

function emitYtDownloadProgress(payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('scena:yt-download-progress', payload);
  }
}

function findYtDlpBinary() {
  const rp = getRuntimePaths();
  const exeName = process.platform === 'win32' ? 'yt-dlp.exe' : 'yt-dlp';
  const candidates = [
    path.join(rp.binDir, exeName),
    path.join(rp.dataDir, 'bin', exeName),
    path.join(rp.modulesDir, 'youtube', 'bin', exeName),
    path.join(PROJECT_ROOT, 'vendor', exeName),
  ];
  if (process.platform === 'win32') {
    const localApp = process.env.LOCALAPPDATA || '';
    if (localApp) candidates.push(path.join(localApp, 'Microsoft', 'WinGet', 'Links', 'yt-dlp.exe'));
  }
  for (const c of candidates) {
    try { if (c && fs.existsSync(c) && fs.statSync(c).size > 1_000_000) return c; } catch (_) { }
  }
  try {
    const cmd = process.platform === 'win32' ? 'where' : 'which';
    const res = spawnSync(cmd, [exeName], { encoding: 'utf-8', windowsHide: true, timeout: 2000 });
    if (res && res.status === 0 && res.stdout) {
      const first = res.stdout.split(/\r?\n/).map((s) => s.trim()).find(Boolean);
      if (first && fs.existsSync(first) && fs.statSync(first).size > 1_000_000) return first;
    }
  } catch (_) { }
  return '';
}

let ytdlpDownloadPromise = null;

async function ensureYtDlpBinary(ctrl, onStatus) {
  const existing = findYtDlpBinary();
  if (existing) return existing;
  if (ytdlpDownloadPromise) {
    if (onStatus) onStatus('Scarico motore download yt-dlp…', 12);
    return ytdlpDownloadPromise;
  }
  const rp = getRuntimePaths();
  const exeName = process.platform === 'win32' ? 'yt-dlp.exe' : 'yt-dlp';
  const binDir = path.join(rp.dataDir, 'bin');
  const destPath = path.join(binDir, exeName);
  const tmpPath = `${destPath}.${Date.now()}.part`;
  const dlUrl = process.platform === 'win32'
    ? 'https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe'
    : 'https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp';

  ytdlpDownloadPromise = (async () => {
    try {
      fs.mkdirSync(binDir, { recursive: true });
      try {
        if (fs.existsSync(destPath) && fs.statSync(destPath).size <= 1_000_000) fs.unlinkSync(destPath);
      } catch (_) { }
      if (onStatus) onStatus('Scarico motore download yt-dlp (solo la prima volta)…', 8);
      await downloadBinaryWithStallTimeout(dlUrl, tmpPath, (rec, tot) => {
        if (onStatus && tot > 0) {
          const pct = Math.min(25, Math.max(8, 8 + Math.round((rec / tot) * 17)));
          onStatus(`Scarico motore download yt-dlp (${Math.round((rec / tot) * 100)}%)…`, pct);
        }
      });
      if (!fs.existsSync(tmpPath) || fs.statSync(tmpPath).size < 1_000_000) {
        throw new Error('Download yt-dlp incompleto.');
      }
      if (process.platform !== 'win32') {
        try { fs.chmodSync(tmpPath, 0o755); } catch (_) { }
      }
      fs.renameSync(tmpPath, destPath);
      return destPath;
    } finally {
      try { if (fs.existsSync(tmpPath)) fs.unlinkSync(tmpPath); } catch (_) { }
      ytdlpDownloadPromise = null;
    }
  })();

  return ytdlpDownloadPromise;
}

function runYtDlpAsync(ytdlpBin, args, ctrl, onProgress) {
  return new Promise((resolve, reject) => {
    if (ctrl.canceled) {
      reject(new Error('DOWNLOAD_CANCELED'));
      return;
    }
    const child = spawn(ytdlpBin, args, { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    ctrl.activeChild = child;
    let errBuf = '';
    let outBuf = '';
    const parseLine = (line) => {
      const m = line.match(/\[download\]\s+(\d+(?:\.\d+)?)%/i);
      if (m && onProgress) {
        const pct = Math.max(5, Math.min(96, Math.round(parseFloat(m[1]))));
        onProgress(pct, `Download in corso (${pct}%)…`);
      } else if (/\[ExtractAudio\]|\[Merger\]|\[Fixup/i.test(line) && onProgress) {
        onProgress(95, 'Finalizzazione file con FFmpeg…');
      }
    };
    child.stdout.on('data', (d) => {
      outBuf += d.toString('utf-8');
      const lines = outBuf.split(/\r?\n/);
      outBuf = lines.pop() || '';
      for (const ln of lines) parseLine(ln);
    });
    child.stderr.on('data', (d) => {
      const s = d.toString('utf-8');
      errBuf += s;
      if (errBuf.length > 4000) errBuf = errBuf.slice(-4000);
      for (const ln of s.split(/\r?\n/)) parseLine(ln);
    });
    child.on('error', (err) => reject(err));
    child.on('exit', (code) => {
      ctrl.activeChild = null;
      if (ctrl.canceled) {
        reject(new Error('DOWNLOAD_CANCELED'));
      } else if (code === 0) {
        resolve(true);
      } else {
        reject(new Error(`yt-dlp terminato con codice ${code}: ${errBuf.trim().slice(-240)}`));
      }
    });
  });
}

function buildGooglevideoHeaders(rawUrl, cookieHeader = '', altMode = false) {
  let cParam = '';
  try { cParam = String(new URL(rawUrl).searchParams.get('c') || '').toUpperCase(); } catch (_) { }
  if (altMode) {
    return {
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36',
      Accept: '*/*',
      Range: 'bytes=0-',
    };
  }
  if (cParam.includes('ANDROID_VR')) {
    return {
      'User-Agent': 'com.google.android.apps.youtube.vr.oculus/1.60.19 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip',
      Accept: '*/*',
      Range: 'bytes=0-',
    };
  }
  if (cParam.includes('ANDROID')) {
    return {
      'User-Agent': 'com.google.android.youtube/19.29.37 (Linux; U; Android 14) gzip',
      Accept: '*/*',
      Range: 'bytes=0-',
    };
  }
  if (cParam.includes('IOS')) {
    return {
      'User-Agent': 'com.google.ios.youtube/19.29.1 (iPhone16,2; U; CPU iOS 17_5_1 like Mac OS X;)',
      Accept: '*/*',
      Range: 'bytes=0-',
    };
  }
  if (cParam.includes('TV')) {
    return {
      'User-Agent': 'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/Version',
      Referer: 'https://www.youtube.com/tv',
      Origin: 'https://www.youtube.com',
      Accept: '*/*',
      Range: 'bytes=0-',
      ...(cookieHeader ? { Cookie: cookieHeader } : {}),
    };
  }
  return {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36',
    Referer: 'https://www.youtube.com/',
    Origin: 'https://www.youtube.com',
    Accept: '*/*',
    Range: 'bytes=0-',
    ...(cookieHeader ? { Cookie: cookieHeader } : {}),
  };
}

function downloadStreamToFile(rawUrl, destPath, ctrl, onProgress, redirectCount = 0, cookieHeader = '', altMode = false) {
  return new Promise((resolve, reject) => {
    if (ctrl.canceled) {
      reject(new Error('DOWNLOAD_CANCELED'));
      return;
    }
    if (redirectCount > 6) {
      reject(new Error('Troppi redirect HTTP durante il download.'));
      return;
    }
    let u;
    try {
      u = new URL(rawUrl);
    } catch (_) {
      reject(new Error('URL sorgente non valido.'));
      return;
    }
    const client = u.protocol === 'http:' ? http : https;
    const req = client.get(
      {
        hostname: u.hostname,
        port: u.port || (u.protocol === 'http:' ? 80 : 443),
        path: u.pathname + u.search,
        headers: buildGooglevideoHeaders(rawUrl, cookieHeader, altMode),
        timeout: 30_000,
      },
      (res) => {
        const status = Number(res.statusCode || 0);
        if ([301, 302, 303, 307, 308].includes(status) && res.headers.location) {
          res.resume();
          const nextUrl = new URL(res.headers.location, rawUrl).toString();
          downloadStreamToFile(nextUrl, destPath, ctrl, onProgress, redirectCount + 1, cookieHeader, altMode).then(resolve, reject);
          return;
        }
        if (status === 403 && !altMode) {
          res.resume();
          downloadStreamToFile(rawUrl, destPath, ctrl, onProgress, redirectCount, cookieHeader, true).then(resolve, reject);
          return;
        }
        if (status < 200 || status >= 300) {
          res.resume();
          reject(new Error(`YouTube ha risposto con HTTP ${status} durante il download.`));
          return;
        }
        const totalBytes = Number(res.headers['content-length'] || 0) || 0;
        let receivedBytes = 0;
        const ws = fs.createWriteStream(destPath);
        ctrl.activeReq = req;
        ctrl.activeStream = ws;

        res.on('data', (chunk) => {
          if (ctrl.canceled) {
            try { req.destroy(); } catch (_) { }
            try { ws.destroy(); } catch (_) { }
            return;
          }
          receivedBytes += chunk.length;
          if (onProgress) onProgress(receivedBytes, totalBytes);
        });
        res.on('error', (err) => {
          try { ws.destroy(); } catch (_) { }
          reject(err);
        });
        ws.on('error', (err) => {
          try { req.destroy(); } catch (_) { }
          reject(err);
        });
        ws.on('finish', () => {
          if (ctrl.canceled) {
            reject(new Error('DOWNLOAD_CANCELED'));
          } else if (receivedBytes < 4096) {
            reject(new Error('Flusso sorgente vuoto o bloccato da YouTube (0 byte).'));
          } else {
            resolve({ bytes: receivedBytes });
          }
        });
        res.pipe(ws);
      }
    );
    ctrl.activeReq = req;
    req.on('timeout', () => {
      try { req.destroy(); } catch (_) { }
      reject(new Error('Timeout connessione durante il download.'));
    });
    req.on('error', (err) => {
      if (ctrl.canceled) reject(new Error('DOWNLOAD_CANCELED'));
      else reject(err);
    });
  });
}

function runFfmpegAsync(ffmpegBin, args, ctrl) {
  return new Promise((resolve, reject) => {
    if (ctrl.canceled) {
      reject(new Error('DOWNLOAD_CANCELED'));
      return;
    }
    const child = spawn(ffmpegBin, args, { windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] });
    ctrl.activeChild = child;
    let errBuf = '';
    child.stderr.on('data', (d) => {
      errBuf += d.toString('utf-8');
      if (errBuf.length > 4000) errBuf = errBuf.slice(-4000);
    });
    child.on('error', (err) => reject(err));
    child.on('exit', (code) => {
      ctrl.activeChild = null;
      if (ctrl.canceled) {
        reject(new Error('DOWNLOAD_CANCELED'));
      } else if (code === 0) {
        resolve(true);
      } else {
        reject(new Error(`FFmpeg terminato con codice ${code}: ${errBuf.trim().slice(-240)}`));
      }
    });
  });
}

async function startYouTubeDownload(opts = {}) {
  const videoId = String(opts.videoId || '').trim();
  const format = String(opts.format || 'mp4').toLowerCase() === 'mp3' ? 'mp3' : 'mp4';
  const requestedQuality = String(opts.quality || '1080p').trim();
  if (!videoId) {
    return { ok: false, error_code: 'BAD_REQUEST', message: 'ID video YouTube mancante.' };
  }

  const dlOpts = await callYouTubeModule('getDownloadOptions', videoId);
  if (!dlOpts || !dlOpts.ok) {
    return dlOpts || { ok: false, error_code: 'YOUTUBE_DOWNLOAD_UNAVAILABLE', message: 'Impossibile ottenere gli stream per il download.' };
  }

  let ffmpegBin = findFfmpegBinary();
  const canAutoFfmpeg = Boolean(ffmpegBin) || process.platform === 'win32';
  const safeTitle = String(opts.title || dlOpts.title || videoId).trim();

  let videoUrl = '';
  let audioUrl = String(dlOpts.best_audio_url || '').trim();
  let audioExt = String(dlOpts.best_audio_ext || 'm4a').trim() || 'm4a';
  let needsMux = false;
  let finalExt = format;

  if (format === 'mp3') {
    if (!audioUrl) {
      const progFallback = (dlOpts.progressive || [])[0];
      if (progFallback && progFallback.url) audioUrl = progFallback.url;
    }
    if (!canAutoFfmpeg) {
      return {
        ok: false,
        error_code: 'FFMPEG_REQUIRED',
        message: 'FFmpeg non disponibile su questa piattaforma.',
      };
    }
  } else {
    const adaptiveList = Array.isArray(dlOpts.adaptive_video) ? dlOpts.adaptive_video : [];
    const progList = Array.isArray(dlOpts.progressive) ? dlOpts.progressive : [];
    const matchProg = progList.find((q) => q.label === requestedQuality);
    const matchAdap = adaptiveList.find((q) => q.label === requestedQuality);

    if (matchAdap && audioUrl && canAutoFfmpeg) {
      videoUrl = matchAdap.url;
      needsMux = true;
    } else if (matchProg) {
      videoUrl = matchProg.url;
      needsMux = false;
    } else if (canAutoFfmpeg && adaptiveList.length > 0 && audioUrl) {
      videoUrl = adaptiveList[0].url;
      needsMux = true;
    } else if (progList.length > 0) {
      videoUrl = progList[0].url;
      needsMux = false;
    }
    // Se nessuno stream diretto e' disponibile (es. video musicali/SABR), prosegue usando yt-dlp come fallback
  }

  const downloadsDir = resolveDownloadDir();
  const defaultFileName = sanitizeDownloadFilename(safeTitle, finalExt);
  let targetPath = uniqueFilePath(downloadsDir, defaultFileName);

  if (opts.askPath) {
    const dlg = await dialog.showSaveDialog(mainWindow || undefined, {
      title: format === 'mp3' ? 'Salva audio MP3' : 'Salva video MP4',
      defaultPath: targetPath,
      filters: format === 'mp3' ? [{ name: 'Audio MP3', extensions: ['mp3'] }] : [{ name: 'Video MP4', extensions: ['mp4'] }],
    });
    if (dlg.canceled || !dlg.filePath) {
      return { ok: false, canceled: true, message: 'Download annullato.' };
    }
    targetPath = dlg.filePath;
  }

  const downloadId = `ytdl_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
  const ctrl = { canceled: false, activeReq: null, activeStream: null, activeChild: null, tempFiles: [] };
  activeYtDownloads.set(downloadId, ctrl);

  const cleanupTemp = () => {
    for (const tf of ctrl.tempFiles) {
      try { if (tf && fs.existsSync(tf)) fs.unlinkSync(tf); } catch (_) { }
    }
    ctrl.tempFiles = [];
  };

  (async () => {
    try {
      if (!ffmpegBin && (format === 'mp3' || needsMux)) {
        ffmpegBin = await ensureFfmpegBinary(ctrl, (msg, pct) => {
          emitYtDownloadProgress({ downloadId, videoId, format, status: 'downloading', progress: pct, message: msg, filePath: targetPath });
        });
      }
      emitYtDownloadProgress({
        downloadId, videoId, format, status: 'downloading', progress: 2,
        message: format === 'mp3' ? 'Download traccia audio…' : needsMux ? 'Download video HD…' : 'Download MP4…',
        filePath: targetPath,
      });

      const cookieHeader = String(dlOpts.cookie_header || '');
      const hlsUrl = String(dlOpts.hls_manifest_url || '').trim();
      const audioCands = [
        ...(Array.isArray(dlOpts.audio_candidates) ? dlOpts.audio_candidates.map((x) => x.url).filter(Boolean) : []),
        ...(audioUrl ? [audioUrl] : []),
      ].filter((v, idx, arr) => arr.indexOf(v) === idx);
      const videoCands = [
        ...(videoUrl ? [videoUrl] : []),
        ...(Array.isArray(dlOpts.adaptive_video) ? dlOpts.adaptive_video.filter((q) => q.label === requestedQuality).map((q) => q.url) : []),
        ...(Array.isArray(dlOpts.progressive) ? dlOpts.progressive.map((q) => q.url) : []),
      ].filter((v, idx, arr) => Boolean(v) && arr.indexOf(v) === idx);

      const downloadAnyCandidate = async (urls, dest, onProg) => {
        let lastErr = null;
        for (const u of urls) {
          try {
            await downloadStreamToFile(u, dest, ctrl, onProg, 0, cookieHeader, false);
            return true;
          } catch (err) {
            if (ctrl.canceled || err?.message === 'DOWNLOAD_CANCELED') throw err;
            lastErr = err;
          }
        }
        throw lastErr || new Error('Nessun URL scaricabile ha risposto correttamente.');
      };

      const tryFallbackHlsOrYtDlp = async () => {
        if (hlsUrl && ffmpegBin) {
          try {
            emitYtDownloadProgress({ downloadId, videoId, format, status: 'converting', progress: 55, message: format === 'mp3' ? 'Download e conversione MP3 da flusso HLS…' : 'Download MP4 da flusso HLS…', filePath: targetPath });
            const ffArgs = format === 'mp3'
              ? ['-y', '-v', 'error', '-i', hlsUrl, '-vn', '-codec:a', 'libmp3lame', '-b:a', '192k', targetPath]
              : ['-y', '-v', 'error', '-i', hlsUrl, '-c', 'copy', '-movflags', '+faststart', targetPath];
            await runFfmpegAsync(ffmpegBin, ffArgs, ctrl);
            if (fs.existsSync(targetPath) && fs.statSync(targetPath).size > 0) return true;
          } catch (hlsErr) {
            if (ctrl.canceled || hlsErr?.message === 'DOWNLOAD_CANCELED') throw hlsErr;
          }
        }
        if (!ffmpegBin && process.platform === 'win32') {
          try {
            ffmpegBin = await ensureFfmpegBinary(ctrl, (msg, pct) => {
              emitYtDownloadProgress({ downloadId, videoId, format, status: 'downloading', progress: pct, message: msg, filePath: targetPath });
            });
          } catch (_) { }
        }
        const ytdlpBin = await ensureYtDlpBinary(ctrl, (msg, pct) => {
          emitYtDownloadProgress({ downloadId, videoId, format, status: 'downloading', progress: pct, message: msg, filePath: targetPath });
        });
        if (ytdlpBin) {
          emitYtDownloadProgress({ downloadId, videoId, format, status: 'downloading', progress: 26, message: `Download ${format.toUpperCase()} tramite yt-dlp…`, filePath: targetPath });
          const ytUrl = `https://www.youtube.com/watch?v=${videoId}`;
          const parsedQ = parseInt(requestedQuality.replace(/[^\d]/g, ''), 10) || 1080;
          // Usa template senza estensione fissa (.%(ext)s) così yt-dlp non crea mai file .mp3.mp3 o .mp4.webm
          const baseNoExt = targetPath.replace(/\.(mp3|mp4)$/i, '');
          const outTpl = `${baseNoExt}.%(ext)s`;
          const mp4FormatSel = ffmpegBin
            ? `bestvideo[height<=${parsedQ}][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=${parsedQ}]+bestaudio/best[ext=mp4]/best`
            : `best[height<=${parsedQ}][ext=mp4]/best[ext=mp4]/best`;
          const ytdlpArgs = format === 'mp3'
            ? [
              '--no-playlist', '--newline', '--progress', '--force-overwrites',
              '-x', '--audio-format', 'mp3', '--audio-quality', '192K',
              '-o', outTpl,
              ...(ffmpegBin ? ['--ffmpeg-location', path.dirname(ffmpegBin)] : []),
              ytUrl,
            ]
            : [
              '--no-playlist', '--newline', '--progress', '--force-overwrites',
              '-f', mp4FormatSel,
              ...(ffmpegBin ? ['--merge-output-format', 'mp4', '--remux-video', 'mp4', '--ffmpeg-location', path.dirname(ffmpegBin)] : []),
              '-o', outTpl,
              ytUrl,
            ];
          await runYtDlpAsync(ytdlpBin, ytdlpArgs, ctrl, (pct, msg) => {
            emitYtDownloadProgress({ downloadId, videoId, format, status: pct >= 95 ? 'converting' : 'downloading', progress: pct, message: msg, filePath: targetPath });
          });
          if (!fs.existsSync(targetPath) || fs.statSync(targetPath).size <= 0) {
            // Se yt-dlp ha salvato con estensione alternativa (es. .webm / .mkv / .m4a), rinomina o remuxa su targetPath
            const altExts = format === 'mp3' ? ['.mp3.mp3', '.m4a', '.opus', '.webm'] : ['.mp4.mp4', '.mkv', '.webm', '.mov'];
            for (const ext of altExts) {
              const cand = ext.startsWith(`.${format}.`) ? `${baseNoExt}${ext}` : `${baseNoExt}${ext}`;
              if (fs.existsSync(cand) && fs.statSync(cand).size > 0) {
                if (ext === `.${format}.${format}` || !ffmpegBin) {
                  fs.renameSync(cand, targetPath);
                } else if (format === 'mp3') {
                  await runFfmpegAsync(ffmpegBin, ['-y', '-v', 'error', '-i', cand, '-vn', '-codec:a', 'libmp3lame', '-b:a', '192k', targetPath], ctrl);
                  try { fs.unlinkSync(cand); } catch (_) { }
                } else {
                  await runFfmpegAsync(ffmpegBin, ['-y', '-v', 'error', '-i', cand, '-c', 'copy', '-movflags', '+faststart', targetPath], ctrl);
                  try { fs.unlinkSync(cand); } catch (_) { }
                }
                break;
              }
            }
          }
          return fs.existsSync(targetPath) && fs.statSync(targetPath).size > 0;
        }
        return false;
      };

      try {
        if (format === 'mp3') {
          if (!ffmpegBin) throw new Error('FFmpeg non disponibile per la conversione MP3.');
          if (audioCands.length === 0) throw new Error('Nessun URL audio diretto, uso yt-dlp.');
          const tmpAudio = path.join(os.tmpdir(), `${downloadId}_audio.${audioExt}`);
          ctrl.tempFiles.push(tmpAudio);
          await downloadAnyCandidate(audioCands, tmpAudio, (rec, tot) => {
            const pct = tot > 0 ? Math.min(82, Math.max(2, Math.round((rec / tot) * 82))) : 40;
            emitYtDownloadProgress({ downloadId, videoId, format, status: 'downloading', progress: pct, message: `Download audio (${pct}%)…`, filePath: targetPath });
          });
          emitYtDownloadProgress({ downloadId, videoId, format, status: 'converting', progress: 88, message: 'Conversione in MP3 (192 kbps)…', filePath: targetPath });
          await runFfmpegAsync(ffmpegBin, ['-y', '-v', 'error', '-i', tmpAudio, '-vn', '-codec:a', 'libmp3lame', '-b:a', '192k', targetPath], ctrl);
        } else if (needsMux) {
          if (!ffmpegBin) throw new Error('FFmpeg non disponibile per unire video e audio.');
          if (videoCands.length === 0 || audioCands.length === 0) throw new Error('Stream HD diretti mancanti, uso yt-dlp.');
          const tmpVideo = path.join(os.tmpdir(), `${downloadId}_video.mp4`);
          const tmpAudio = path.join(os.tmpdir(), `${downloadId}_audio.${audioExt}`);
          ctrl.tempFiles.push(tmpVideo, tmpAudio);
          await downloadAnyCandidate(videoCands, tmpVideo, (rec, tot) => {
            const pct = tot > 0 ? Math.min(68, Math.max(2, Math.round((rec / tot) * 68))) : 34;
            emitYtDownloadProgress({ downloadId, videoId, format, status: 'downloading', progress: pct, message: `Download video (${pct}%)…`, filePath: targetPath });
          });
          await downloadAnyCandidate(audioCands, tmpAudio, (rec, tot) => {
            const pct = tot > 0 ? Math.min(88, 68 + Math.round((rec / tot) * 20)) : 78;
            emitYtDownloadProgress({ downloadId, videoId, format, status: 'downloading', progress: pct, message: `Download audio (${pct}%)…`, filePath: targetPath });
          });
          emitYtDownloadProgress({ downloadId, videoId, format, status: 'converting', progress: 92, message: 'Unione video e audio in MP4…', filePath: targetPath });
          await runFfmpegAsync(ffmpegBin, ['-y', '-v', 'error', '-i', tmpVideo, '-i', tmpAudio, '-c', 'copy', '-movflags', '+faststart', targetPath], ctrl);
        } else {
          if (videoCands.length === 0) throw new Error('Nessun URL MP4 diretto, uso yt-dlp.');
          const tmpDirect = `${targetPath}.part`;
          ctrl.tempFiles.push(tmpDirect);
          await downloadAnyCandidate(videoCands, tmpDirect, (rec, tot) => {
            const pct = tot > 0 ? Math.min(98, Math.max(2, Math.round((rec / tot) * 98))) : 50;
            emitYtDownloadProgress({ downloadId, videoId, format, status: 'downloading', progress: pct, message: `Download MP4 (${pct}%)…`, filePath: targetPath });
          });
          if (!fs.existsSync(tmpDirect) || fs.statSync(tmpDirect).size < 4096) {
            throw new Error('Download diretto MP4 vuoto, uso yt-dlp.');
          }
          fs.renameSync(tmpDirect, targetPath);
          ctrl.tempFiles = ctrl.tempFiles.filter((x) => x !== tmpDirect);
        }
      } catch (primaryErr) {
        if (ctrl.canceled || primaryErr?.message === 'DOWNLOAD_CANCELED') throw primaryErr;
        const recovered = await tryFallbackHlsOrYtDlp();
        if (!recovered) throw primaryErr;
      }

      cleanupTemp();
      if (!fs.existsSync(targetPath) || fs.statSync(targetPath).size <= 0) {
        throw new Error('Il file scaricato risulta vuoto o non creato.');
      }
      emitYtDownloadProgress({ downloadId, videoId, format, status: 'completed', progress: 100, message: `Download completato: ${path.basename(targetPath)}`, filePath: targetPath, fileName: path.basename(targetPath) });
    } catch (err) {
      cleanupTemp();
      const canceled = ctrl.canceled || err?.message === 'DOWNLOAD_CANCELED';
      if (canceled) {
        try { if (fs.existsSync(targetPath)) fs.unlinkSync(targetPath); } catch (_) { }
      }
      emitYtDownloadProgress({ downloadId, videoId, format, status: canceled ? 'canceled' : 'error', progress: 0, message: canceled ? 'Download annullato.' : err?.message || 'Errore durante il download.', filePath: targetPath });
    } finally {
      activeYtDownloads.delete(downloadId);
    }
  })();

  return { ok: true, downloadId, filePath: targetPath, fileName: path.basename(targetPath), format, usedFfmpeg: Boolean(ffmpegBin && (format === 'mp3' || needsMux)) };
}

function cancelYouTubeDownload(downloadId) {
  const ctrl = activeYtDownloads.get(String(downloadId || ''));
  if (!ctrl) return { ok: false };
  ctrl.canceled = true;
  try { ctrl.activeReq?.destroy(); } catch (_) { }
  try { ctrl.activeStream?.destroy(); } catch (_) { }
  try { ctrl.activeChild?.kill('SIGKILL'); } catch (_) { }
  return { ok: true };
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

function stopNativePipWatchdog() {
  if (ytNativePipWatchdog) {
    clearInterval(ytNativePipWatchdog);
    ytNativePipWatchdog = null;
  }
}

function handleNativeYouTubePipLeave(data = {}) {
  const wasSilent = ytNativePipSilentExit;
  ytNativePipSilentExit = false;
  ytNativePipActive = false;
  stopNativePipWatchdog();
  if (mainWindow && !mainWindow.isDestroyed()) {
    const paused = Boolean(data?.paused);
    const time = typeof data?.time === 'number' && Number.isFinite(data.time) ? data.time : -1;
    if (!wasSilent && !paused) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
    mainWindow.webContents.send('scena:yt-pip-closed', {
      native: true,
      time,
      paused,
      restore: !wasSilent && !paused,
    });
  }
}

function startNativePipWatchdog() {
  stopNativePipWatchdog();
  ytNativePipWatchdog = setInterval(async () => {
    if (!ytNativePipActive || !mainWindow || mainWindow.isDestroyed()) {
      stopNativePipWatchdog();
      return;
    }
    const wc = mainWindow.webContents;
    if (!wc || wc.isDestroyed() || !wc.mainFrame) {
      stopNativePipWatchdog();
      return;
    }
    const frames = Array.isArray(wc.mainFrame.framesInSubtree)
      ? wc.mainFrame.framesInSubtree
      : [wc.mainFrame];
    let stillActive = false;
    for (const frame of frames) {
      if (!frame || frame.isDestroyed()) continue;
      try {
        const hasPip = await frame.executeJavaScript('Boolean(document.pictureInPictureElement)', false);
        if (hasPip) {
          stillActive = true;
          break;
        }
      } catch (_) { }
    }
    if (!stillActive && ytNativePipActive) {
      handleNativeYouTubePipLeave({ paused: true, time: -1 });
    }
  }, 1000);
}

async function closeYouTubePipWindow(silent = true) {
  ytNativePipSilentExit = Boolean(silent);
  ytNativePipActive = false;
  stopNativePipWatchdog();
  if (!mainWindow || mainWindow.isDestroyed()) return { ok: true };
  const wc = mainWindow.webContents;
  if (!wc || wc.isDestroyed() || !wc.mainFrame) return { ok: true };
  const frames = Array.isArray(wc.mainFrame.framesInSubtree)
    ? wc.mainFrame.framesInSubtree
    : [wc.mainFrame];
  for (const frame of frames) {
    if (!frame || frame.isDestroyed()) continue;
    try {
      await frame.executeJavaScript(
        `(() => {
          if (document.pictureInPictureElement && typeof document.exitPictureInPicture === 'function') {
            return document.exitPictureInPicture().catch(() => {});
          }
          return null;
        })()`,
        false
      );
    } catch (_) { }
  }
  return { ok: true };
}

async function openYouTubePipWindow({ videoId = '' } = {}) {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return { ok: false, message: 'Finestra SCENA non pronta per PiP.' };
  }
  const wc = mainWindow.webContents;
  if (!wc || wc.isDestroyed() || !wc.mainFrame) {
    return { ok: false, message: 'Player YouTube non pronto per PiP.' };
  }

  const allFrames = Array.isArray(wc.mainFrame.framesInSubtree)
    ? wc.mainFrame.framesInSubtree
    : [wc.mainFrame];

  const cleanVid = String(videoId || '').trim();
  const rankedFrames = allFrames
    .filter((f) => f && !f.isDestroyed() && f !== wc.mainFrame)
    .sort((a, b) => {
      const score = (f) => {
        const u = String(f.url || '');
        let s = 0;
        if (u.includes('youtube.com/embed/') || u.includes('youtube-nocookie.com/embed/')) s += 10;
        else if (u.includes('youtube.com') || u.includes('youtube-nocookie.com')) s += 5;
        if (cleanVid && u.includes(cleanVid)) s += 4;
        return s;
      };
      return score(b) - score(a);
    });

  const enterPipScript = `(async () => {
    const v = document.querySelector('video');
    if (!v) return { ok: false, reason: 'no_video' };
    if (document.pictureInPictureElement === v) {
      return { ok: true, already: true };
    }
    try {
      v.disablePictureInPicture = false;
      v.removeAttribute('disablepictureinpicture');
    } catch (_) {}
    if (v.readyState < 1) {
      try { await v.play(); } catch (_) {}
      await new Promise((resolve) => {
        if (v.readyState >= 1) return resolve();
        const done = () => {
          v.removeEventListener('loadedmetadata', done);
          v.removeEventListener('canplay', done);
          resolve();
        };
        v.addEventListener('loadedmetadata', done, { once: true });
        v.addEventListener('canplay', done, { once: true });
        setTimeout(done, 1500);
      });
    }
    if (!v.__scenaNativePipBound) {
      v.__scenaNativePipBound = true;
      v.addEventListener('enterpictureinpicture', () => {
        try {
          console.log('__SCENA_YT_NATIVE_PIP__:' + JSON.stringify({ event: 'enter' }));
        } catch (_) {}
      });
      v.addEventListener('leavepictureinpicture', () => {
        try {
          console.log('__SCENA_YT_NATIVE_PIP__:' + JSON.stringify({
            event: 'leave',
            time: Number.isFinite(v.currentTime) ? Number(v.currentTime) : -1,
            paused: Boolean(v.paused),
          }));
        } catch (_) {}
      });
    }
    if (typeof v.requestPictureInPicture !== 'function') {
      return { ok: false, reason: 'unsupported' };
    }
    try {
      await v.requestPictureInPicture();
      return { ok: true };
    } catch (err) {
      return { ok: false, reason: err?.message || String(err) };
    }
  })()`;

  let lastReason = 'Player video YouTube non trovato nel frame.';
  for (const frame of rankedFrames) {
    try {
      const res = await frame.executeJavaScript(enterPipScript, true);
      if (res && res.ok) {
        ytNativePipSilentExit = false;
        ytNativePipActive = true;
        startNativePipWatchdog();
        return { ok: true, native: true };
      }
      if (res && res.reason && res.reason !== 'no_video') {
        lastReason = res.reason;
      }
    } catch (err) {
      lastReason = err?.message || String(err);
    }
  }

  return { ok: false, message: `Impossibile attivare il PiP nativo YouTube: ${lastReason}` };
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

function compactTitle(title, maxLen = 22) {
  const s = String(title || '').trim();
  if (s.length <= maxLen) return s;
  return `${s.slice(0, maxLen - 1).trimEnd()}…`;
}

function showNativeEpisodeNotification(title, body, route = '#/bookmarks', { silent = false } = {}) {
  if (!Notification || typeof Notification.isSupported !== 'function' || !Notification.isSupported()) {
    return false;
  }
  try {
    const icon = getNotificationIconPath();
    const safeTitle = String(title || 'SCENA · Nuovi episodi');
    const safeBody = String(body || '');
    const notif = new Notification({
      title: safeTitle,
      body: safeBody,
      icon,
      silent: Boolean(silent),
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

async function getNotificationPreferences() {
  try {
    const res = await backendJsonRequest('GET', '/api/v1/settings', null, 8000);
    const s = res?.settings || {};
    return {
      enabled: s.notify_enabled !== false,
      onAppOpen: s.notify_on_app_open !== false,
      keepBackground: s.notify_keep_background !== false,
      checkIntervalMin: Math.max(5, Number(s.bookmarks_check_interval_min || 15)),
      sound: s.notify_sound !== false,
      groupMode: s.notify_group_mode === 'individual' ? 'individual' : 'grouped',
      maxSeries: Math.max(1, Math.min(4, Number(s.notify_max_series || 4))),
      showCounts: s.notify_show_counts !== false,
      types: s.notify_types === 'anime' || s.notify_types === 'tv' ? s.notify_types : 'all',
      selectedIds: Array.isArray(s.notify_selected_ids)
        ? s.notify_selected_ids.map((x) => String(x || '').trim()).filter(Boolean).slice(0, 4)
        : [],
    };
  } catch (_) {
    return {
      enabled: true,
      onAppOpen: true,
      keepBackground: true,
      checkIntervalMin: 15,
      sound: true,
      groupMode: 'grouped',
      maxSeries: 4,
      showCounts: true,
      types: 'all',
      selectedIds: [],
    };
  }
}

function scheduleNextBackgroundEpisodeCheck() {
  if (releaseNotifyTimer) {
    clearTimeout(releaseNotifyTimer);
    releaseNotifyTimer = null;
  }
  getNotificationPreferences()
    .then((prefs) => {
      const delayMs = Math.max(5, prefs.checkIntervalMin) * 60 * 1000;
      releaseNotifyTimer = setTimeout(async () => {
        try {
          await checkBookmarksAndNotify({ forceCheck: true, isStartup: false });
        } catch (_) { }
        scheduleNextBackgroundEpisodeCheck();
      }, delayMs);
    })
    .catch(() => {
      releaseNotifyTimer = setTimeout(async () => {
        try {
          await checkBookmarksAndNotify({ forceCheck: true, isStartup: false });
        } catch (_) { }
        scheduleNextBackgroundEpisodeCheck();
      }, 15 * 60 * 1000);
    });
}

async function checkBookmarksAndNotify({ forceCheck = false, ignoreCache = false, isStartup = false } = {}) {
  try {
    await startBackend();
    const prefs = await getNotificationPreferences();
    if (!ignoreCache) {
      if (!prefs.enabled) return { ok: true, notified: 0 };
      if (isStartup && !prefs.onAppOpen) return { ok: true, notified: 0 };
    }
    const data = forceCheck
      ? await backendJsonRequest('POST', '/api/v1/bookmarks/check', {}, 45000)
      : await backendJsonRequest('GET', '/api/v1/bookmarks', null, 15000);
    const items = Array.isArray(data?.items) ? data.items : [];
    const fresh = [];
    const isEpisodicItem = (it) => {
      const src = String(it?.source || '').toLowerCase();
      const cat = String(it?.category || '').toLowerCase();
      const extraType = String(it?.extra?.type || '').toLowerCase();
      return (
        src === 'anime' ||
        cat === 'tv' ||
        cat === 'anime' ||
        extraType === 'tv' ||
        (Array.isArray(it?.seasons_info) && it.seasons_info.length > 0) ||
        Number(it?.known_seasons || 0) > 0
      );
    };

    const isTvItem = (it) => {
      if (String(it?.source || '').toLowerCase() !== 'movies_tv') return false;
      return isEpisodicItem(it);
    };

    const hasManualSelection = Array.isArray(prefs.selectedIds) && prefs.selectedIds.length > 0;

    const considerItem = (it) => {
      if (!it) return;
      const k = Math.max(0, Number(it.known_episodes || 0));
      const w = Math.max(0, Number(it.watched_episodes || 0));
      const unseen = typeof it.unseen_episodes === 'number' ? Math.max(0, it.unseen_episodes) : Math.max(0, k - w);
      const seriesKey = `${it.id}:${it.tracked_season || 1}`;
      const prevNotifiedK = notifiedKnownBySeries.get(seriesKey);

      // Le serie in pari (0 episodi da vedere) non vengono mai mostrate,
      // ma memorizziamo il loro k attuale così se esce un nuovo episodio (k > prev) lo notifichiamo subito.
      if (k <= 0 || unseen <= 0) {
        if (k > 0 && (prevNotifiedK === undefined || k > prevNotifiedK)) {
          notifiedKnownBySeries.set(seriesKey, k);
        }
        return;
      }

      if (ignoreCache) {
        notifiedKnownBySeries.set(seriesKey, Math.max(prevNotifiedK || 0, k));
        fresh.push(it);
        return;
      }

      // Notifica 1 sola volta per episodio uscito:
      // - All'avvio PC o apertura app: notifica tutte le serie con >= 1 ep. da vedere non ancora notificate
      // - Nei controlli periodici successivi: notifica SOLO se è uscito almeno un nuovo episodio (k > prevNotifiedK)
      if (prevNotifiedK === undefined || k > prevNotifiedK) {
        notifiedKnownBySeries.set(seriesKey, k);
        fresh.push(it);
      }
    };

    if (hasManualSelection) {
      // Modalità selezione manuale (max 4 serie/anime): mostra solo quelle con almeno 1 ep. da vedere
      const byId = new Map(items.filter(Boolean).map((it) => [String(it.id), it]));
      for (const id of prefs.selectedIds.slice(0, 4)) {
        considerItem(byId.get(String(id)));
      }
    } else {
      for (const it of items) {
        if (!it || !it.notify_new_release) continue;
        if (it.watched_state === 'watched') continue;
        const episodic = isEpisodicItem(it);
        const tv = isTvItem(it);
        const isAnime = String(it?.source || '').toLowerCase() === 'anime' || String(it?.category || '').toLowerCase() === 'anime';
        if (prefs.types === 'anime' && !isAnime) continue;
        if (prefs.types === 'tv' && !tv) continue;
        if (!episodic) continue;
        considerItem(it);
      }
    }
    if (fresh.length === 0) return { ok: true, notified: 0 };

    const silent = !prefs.sound;

    const formatSingleDetail = (it) => {
      const sNum = Math.max(1, Number(it.tracked_season || 1));
      const w = Math.max(0, Number(it.watched_episodes || 0));
      const k = Math.max(0, Number(it.known_episodes || 0));
      const unseen = typeof it.unseen_episodes === 'number' ? Math.max(0, it.unseen_episodes) : Math.max(0, k - w);
      const tv = isTvItem(it);
      const epWord = k === 1 ? 'episodio' : 'episodi';
      const todoWord = unseen === 1 ? 'episodio da vedere' : 'episodi da vedere';
      if (k <= 0) return it.release_badge || 'Nessun episodio rilevato';
      if (unseen <= 0) {
        return tv
          ? `Stagione ${sNum} · In pari (${w}/${k} visti)`
          : `In pari (${w}/${k} visti)`;
      }
      if (!prefs.showCounts) {
        return tv
          ? `Stagione ${sNum} · ${unseen} ${todoWord}`
          : `${unseen} ${todoWord}`;
      }
      return tv
        ? `Stagione ${sNum} · ${unseen} da vedere (${w}/${k} visti)`
        : `${unseen} da vedere (${w}/${k} visti · ${k} ${epWord})`;
    };

    if (fresh.length === 1 || prefs.groupMode === 'individual') {
      const toSend = fresh.slice(0, prefs.maxSeries);
      toSend.forEach((it) => {
        showNativeEpisodeNotification(`SCENA · ${it.title}`, formatSingleDetail(it), '#/bookmarks', { silent });
      });
    } else {
      // Metti sempre in cima le serie con episodi da vedere (unseen > 0) rispetto a quelle "In pari"
      const ordered = [...fresh].sort((a, b) => {
        const ak = Math.max(0, Number(a.known_episodes || 0));
        const aw = Math.max(0, Number(a.watched_episodes || 0));
        const au = typeof a.unseen_episodes === 'number' ? Math.max(0, a.unseen_episodes) : Math.max(0, ak - aw);
        const bk = Math.max(0, Number(b.known_episodes || 0));
        const bw = Math.max(0, Number(b.watched_episodes || 0));
        const bu = typeof b.unseen_episodes === 'number' ? Math.max(0, b.unseen_episodes) : Math.max(0, bk - bw);
        if ((bu > 0) !== (au > 0)) return bu > 0 ? 1 : -1;
        return 0;
      });
      const maxRows = prefs.maxSeries;
      const sliced = ordered.slice(0, maxRows);
      const rows = sliced.map((it) => {
        const sNum = Math.max(1, Number(it.tracked_season || 1));
        const w = Math.max(0, Number(it.watched_episodes || 0));
        const k = Math.max(0, Number(it.known_episodes || 0));
        const unseen = typeof it.unseen_episodes === 'number' ? Math.max(0, it.unseen_episodes) : Math.max(0, k - w);
        const tv = isTvItem(it);
        const prefix = tv ? `S${sNum} · ` : '';
        if (k > 0) {
          if (unseen <= 0) {
            return { left: compactTitle(it.title, 20), right: `${prefix}In pari (${w}/${k})` };
          }
          return {
            left: compactTitle(it.title, 20),
            right: prefs.showCounts ? `${prefix}+${unseen} (${w}/${k})` : `${prefix}${unseen} da vedere`,
          };
        }
        return { left: compactTitle(it.title, 20), right: it.release_badge || 'Disponibile' };
      });
      if (ordered.length > maxRows) {
        rows.push({ left: `…e altre ${ordered.length - maxRows} serie`, right: 'Bookmark' });
      }
      const lines = rows.slice(0, 4).map((r) => `• ${r.left} — ${r.right}`);
      const baseTitle = hasManualSelection
        ? `SCENA · Episodi da vedere (${sliced.length} serie)`
        : `SCENA · Nuovi episodi disponibili (${sliced.length} serie)`;
      showNativeEpisodeNotification(baseTitle, lines.join('\n'), '#/bookmarks', { silent });
    }
    return { ok: true, notified: fresh.length };
  } catch (_) {
    return { ok: false, notified: 0 };
  }
}

const WINDOW_THEME_PALETTES = {
  dark: { bg: '#141418', topbar: '#141418', symbol: '#ececf1' },
  light: { bg: '#f5f6f8', topbar: '#f5f6f8', symbol: '#111318' },
  black: { bg: '#000000', topbar: '#000000', symbol: '#f4f4f8' },
};

function normalizeScenaTheme(rawTheme) {
  const t = String(rawTheme || '').trim().toLowerCase();
  return t === 'light' || t === 'black' ? t : 'dark';
}

function readSavedTheme(dataDir) {
  try {
    const cfgPath = path.join(dataDir, 'config.json');
    if (fs.existsSync(cfgPath)) {
      const cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf-8'));
      const t = cfg?.settings?.theme || cfg?.theme;
      if (t) return normalizeScenaTheme(t);
    }
  } catch (_) { }
  return 'dark';
}

function applyMainWindowTheme(rawTheme) {
  const t = normalizeScenaTheme(rawTheme);
  const pal = WINDOW_THEME_PALETTES[t] || WINDOW_THEME_PALETTES.dark;
  nativeTheme.themeSource = t === 'light' ? 'light' : 'dark';
  if (mainWindow && !mainWindow.isDestroyed()) {
    try {
      mainWindow.setBackgroundColor(pal.bg);
    } catch (_) { }
    if (process.platform === 'win32' && typeof mainWindow.setTitleBarOverlay === 'function') {
      try {
        mainWindow.setTitleBarOverlay({
          color: pal.topbar,
          symbolColor: pal.symbol,
          height: 32,
        });
      } catch (_) { }
    }
  }
  return t;
}


function extractYouTubeEmbedVideoId(rawUrl) {
  const u = String(rawUrl || '');
  const m = u.match(/youtube(?:-nocookie)?\.com\/embed\/([A-Za-z0-9_-]{11})/i);
  return m ? m[1] : '';
}

async function injectYouTubeSkipAndTimeline(frame, videoId) {
  if (!frame || frame.isDestroyed() || !videoId) return;
  try {
    let segs = [];
    try {
      const res = await backendJsonRequest(
        'GET',
        `/api/v1/skip-segments?source=youtube&media_id=${encodeURIComponent(videoId)}`,
        null,
        7000
      );
      if (Array.isArray(res?.segments)) segs = res.segments;
    } catch (_) { }

    let cfg = { introSkipEnabled: true, sponsorSkipEnabled: true, isWpGuest: false };
    try {
      if (mainWindow && !mainWindow.isDestroyed()) {
        const hostCfg = await mainWindow.webContents.executeJavaScript(`(() => {
          try {
            const c = window.__scenaYtSkipConfig || {};
            const rawIntro = window.localStorage.getItem('scena_player_intro_skip_v1');
            const rawSponsor = window.localStorage.getItem('scena_player_sponsor_skip_v1');
            return {
              introSkipEnabled: typeof c.introSkipEnabled === 'boolean' ? c.introSkipEnabled : (rawIntro === null ? true : rawIntro === '1'),
              sponsorSkipEnabled: typeof c.sponsorSkipEnabled === 'boolean' ? c.sponsorSkipEnabled : (rawSponsor === null ? true : rawSponsor === '1'),
              isWpGuest: Boolean(c.isWpGuest),
              segments: Array.isArray(c.segments) && c.videoId === ${JSON.stringify(videoId)} ? c.segments : null
            };
          } catch (_) { return { introSkipEnabled: true, sponsorSkipEnabled: true, isWpGuest: false, segments: null }; }
        })()`, false);
        if (hostCfg) {
          cfg.introSkipEnabled = Boolean(hostCfg.introSkipEnabled);
          cfg.sponsorSkipEnabled = Boolean(hostCfg.sponsorSkipEnabled);
          cfg.isWpGuest = Boolean(hostCfg.isWpGuest);
          if (Array.isArray(hostCfg.segments) && hostCfg.segments.length > 0 && segs.length === 0) {
            segs = hostCfg.segments;
          }
        }
      }
    } catch (_) { }

    const initPayload = JSON.stringify({
      videoId,
      segments: segs,
      introSkipEnabled: cfg.introSkipEnabled,
      sponsorSkipEnabled: cfg.sponsorSkipEnabled,
      isWpGuest: cfg.isWpGuest,
    });

    const script = `(() => {
      const INIT = ${initPayload};
      const STATE = (window.__scenaSbState = window.__scenaSbState || {
        videoId: '',
        segments: [],
        introSkipEnabled: true,
        sponsorSkipEnabled: true,
        isWpGuest: false,
        skippedIds: new Set(),
        bound: false,
        act: Date.now(),
        out: false,
        mouse: null,
        raf: 0,
        rafAt: 0,
        ah: false,
        opPrev: 1,
        dbg: null,
        err: '',
      });
      if (typeof STATE.act !== 'number') { STATE.act = Date.now(); STATE.out = false; STATE.mouse = null; STATE.raf = 0; }
      if (typeof STATE.rafAt !== 'number') { STATE.rafAt = 0; STATE.ah = false; STATE.opPrev = 1; STATE.dbg = null; STATE.err = ''; }

      if (STATE.videoId !== INIT.videoId) {
        STATE.videoId = INIT.videoId;
        STATE.skippedIds = new Set();
        STATE.segments = [];
      }
      if (Array.isArray(INIT.segments) && INIT.segments.length > 0) {
        STATE.segments = INIT.segments;
      } else if (!Array.isArray(STATE.segments)) {
        STATE.segments = [];
      }
      STATE.introSkipEnabled = Boolean(INIT.introSkipEnabled);
      STATE.sponsorSkipEnabled = Boolean(INIT.sponsorSkipEnabled);
      STATE.isWpGuest = Boolean(INIT.isWpGuest);

      function findScenaTrack() {
        const host =
          document.querySelector('.ytp-progress-bar') ||
          document.querySelector('.ytp-progress-list') ||
          document.querySelector('[class*="ytPlayerProgressBarHost"]') ||
          document.querySelector('[class*="ProgressBarHost"]');
        if (!host) return null;
        const hr = host.getBoundingClientRect();
        if (hr.width < 50) return null;
        let best = null;
        const stack = [host];
        let guard = 0;
        while (stack.length && guard++ < 500) {
          const el = stack.pop();
          if (el !== host && el.getBoundingClientRect) {
            const r = el.getBoundingClientRect();
            if (r.height >= 2 && r.height <= 14 && r.width >= hr.width * 0.9) {
              if (!best || r.height < best.h) best = { x: r.left, y: r.top, w: r.width, h: r.height };
            }
          }
          if (el.children) for (const k of Array.from(el.children)) stack.push(k);
          if (el.shadowRoot) for (const k of Array.from(el.shadowRoot.children)) stack.push(k);
        }
        if (!best) {
          const h = Math.min(Math.max(hr.height, 3), 5);
          best = { x: hr.left, y: hr.bottom - h, w: hr.width, h: h };
        }
        best.host = host;
        return best;
      }

      const TIP_LIFT = 44; // distanza in px del tooltip sopra la barra (aumenta se copre l'anteprima di YouTube)

      function fmtTime(sec) {
        sec = Math.max(0, Math.floor(Number(sec) || 0));
        const h = Math.floor(sec / 3600);
        const mi = Math.floor((sec % 3600) / 60);
        const s = sec % 60;
        const p = (n) => (n < 10 ? '0' + n : String(n));
        return h > 0 ? h + ':' + p(mi) + ':' + p(s) : mi + ':' + p(s);
      }

      function hideTip() {
        const tip = document.getElementById('scena-sb-tip');
        if (tip) tip.style.display = 'none';
      }

      function updateTip(t, dur) {
        const m = STATE.mouse;
        let hit = null;
        if (m && !STATE.out && m.y >= t.y - 10 && m.y <= t.y + t.h + 10 && m.x >= t.x && m.x <= t.x + t.w) {
          for (const seg of STATE.segments) {
            const sx = t.x + (Math.max(0, Number(seg.start || 0)) / dur) * t.w;
            const ex = t.x + (Math.min(dur, Number(seg.end || 0)) / dur) * t.w;
            const mid = (sx + ex) / 2;
            if (m.x >= Math.min(sx, mid - 4) && m.x <= Math.max(ex, mid + 4)) { hit = seg; break; }
          }
        }
        if (!hit) { hideTip(); return; }
        let tip = document.getElementById('scena-sb-tip');
        if (!tip) {
          tip = document.createElement('div');
          tip.id = 'scena-sb-tip';
          (document.body || document.documentElement).appendChild(tip);
        }
        if (!tip.dataset.init) {
          tip.dataset.init = '1';
          tip.style.cssText =
            'position:fixed;z-index:2147483647;pointer-events:none;white-space:nowrap;display:block;' +
            'background:rgba(18,18,22,0.96);color:#fff;font:600 12px/1.3 system-ui,sans-serif;' +
            'padding:5px 9px;border-radius:6px;box-shadow:0 2px 8px rgba(0,0,0,0.5);';
        }
        tip.style.display = 'block';
        tip.style.borderLeft = '3px solid ' + (hit.color || '#00d400');
        // Scrive il testo solo se cambia: una scrittura a ogni render farebbe scattare il
        // MutationObserver in loop infinito e bloccherebbe l'iframe.
        const txt = (hit.label || 'Segmento') + '  ' + fmtTime(hit.start) + ' - ' + fmtTime(hit.end);
        if (tip.textContent !== txt) tip.textContent = txt;
        const w = tip.offsetWidth;
        const left = Math.min(Math.max(m.x - w / 2, 4), Math.max(4, window.innerWidth - w - 4));
        tip.style.left = left + 'px';
        tip.style.top = Math.max(4, t.y - TIP_LIFT) + 'px';
      }

      function scheduleRender() {
        if (STATE.raf && (Date.now() - STATE.rafAt) < 500) return;
        STATE.rafAt = Date.now();
        STATE.raf = requestAnimationFrame(() => { STATE.raf = 0; renderTimelineOverlay(); });
      }

      function renderTimelineOverlay() {
        try { renderTimelineOverlayInner(); STATE.err = ''; } catch (e) { STATE.err = String((e && e.message) || e); }
      }

      function renderTimelineOverlayInner() {
        const v = document.querySelector('video');
        if (!v) return;
        const dur = Number(v.duration || 0);
        if (!Number.isFinite(dur) || dur <= 0) return;

        let wrap = document.getElementById('scena-sb-overlay');
        if (!wrap) {
          wrap = document.createElement('div');
          wrap.id = 'scena-sb-overlay';
          wrap.style.cssText =
            'position:fixed;left:0;top:0;width:0;height:4px;pointer-events:none;z-index:2147483647;overflow:visible;display:none;';
          (document.body || document.documentElement).appendChild(wrap);
        }

        const sig = STATE.videoId + '|' + Math.round(dur) + '|' + STATE.segments.map((s) => s.id + ':' + s.start + '-' + s.end).join(',');
        if (wrap.dataset.sig !== sig) {
          wrap.dataset.sig = sig;
          while (wrap.firstChild) wrap.removeChild(wrap.firstChild);
          for (const seg of STATE.segments) {
            const s = Math.max(0, Number(seg.start || 0));
            const e = Math.min(dur, Number(seg.end || 0));
            if (e <= s + 0.2) continue;
            const leftPct = (s / dur) * 100;
            const widthPct = Math.max(0.4, ((e - s) / dur) * 100);
            const mark = document.createElement('div');
            mark.style.cssText =
              'position:absolute;top:0;bottom:0;pointer-events:none;border-radius:2px;' +
              'left:' + leftPct.toFixed(4) + '%;' +
              'width:' + Math.min(100 - leftPct, widthPct).toFixed(4) + '%;' +
              'background:' + (seg.color || '#00d400') + ';';
            wrap.appendChild(mark);
          }
        }

        let t = findScenaTrack();
        if (t) {
          STATE.lt = { x: t.x, y: t.y, w: t.w, h: t.h, iw: window.innerWidth, ih: window.innerHeight };
        } else if (STATE.lt && STATE.lt.iw === window.innerWidth && STATE.lt.ih === window.innerHeight) {
          // Barra non presente nel DOM (controlli nascosti): usa l'ultima posizione nota, stessa dimensione finestra
          t = { x: STATE.lt.x, y: STATE.lt.y, w: STATE.lt.w, h: STATE.lt.h, host: null };
        }
        if (!t) { wrap.style.display = 'none'; hideTip(); return; }

        // Visibilita': segue la UI di YouTube (si nasconde quando i controlli spariscono)
        let op = 1;
        for (let n = t.host || null; n && n !== document.documentElement; n = n.parentElement) {
          op *= parseFloat(window.getComputedStyle(n).opacity || '1');
        }
        const player = document.querySelector('.html5-video-player') || document.querySelector('#movie_player');
        const autohidden = Boolean(player && player.classList && player.classList.contains('ytp-autohide'));
        // Segnali propri di YouTube: se i suoi controlli ricompaiono (autohide tolto o opacita' risale)
        // conta come attivita', anche se l'iframe non riceve gli eventi del mouse.
        if (STATE.ah && !autohidden) { STATE.act = Date.now(); STATE.out = false; }
        if (STATE.opPrev < 0.05 && op >= 0.05) { STATE.act = Date.now(); STATE.out = false; }
        STATE.ah = autohidden;
        STATE.opPrev = op;
        const m = STATE.mouse;
        const overControls = Boolean(m && !STATE.out && m.y >= t.y - 20 && m.y <= t.y + 56);
        const recent = (Date.now() - STATE.act) < 2600;
        // Niente piu' vincoli su autohide/opacita' di YouTube: se restavano "bloccati" dopo l'uscita
        // del mouse l'overlay non tornava mai. Conta solo l'attivita' reale (o la pausa).
        const shown = Boolean(v.paused || recent || overControls);
        STATE.dbg = { shown: shown, op: op, autohidden: autohidden, paused: Boolean(v.paused), recent: recent, overControls: overControls, out: STATE.out, ageMs: Date.now() - STATE.act, t: Date.now() };
        if (!shown) { wrap.style.display = 'none'; hideTip(); return; }

        wrap.style.display = 'block';
        wrap.style.opacity = '1';
        wrap.style.left = t.x + 'px';
        wrap.style.top = t.y + 'px';
        wrap.style.width = t.w + 'px';
        wrap.style.height = t.h + 'px';
        updateTip(t, dur);
      }

      function checkAutoSkip() {
        if (STATE.isWpGuest || !STATE.segments.length) return;
        const v = document.querySelector('video');
        if (!v || v.readyState < 1) return;
        const cur = Number(v.currentTime || 0);
        for (const seg of STATE.segments) {
          if (!seg || seg.verified === false) continue;
          const cat = String(seg.category || '').toLowerCase();
          const isIntro = cat === 'intro' || cat === 'recap' || cat === 'preview';
          const isSponsor = cat === 'sponsor' || cat === 'selfpromo' || cat === 'interaction' || cat === 'music_offtopic';
          const enabled = (isIntro && STATE.introSkipEnabled) || (isSponsor && STATE.sponsorSkipEnabled);
          if (!enabled) continue;
          if (cur >= Number(seg.start || 0) && cur < Number(seg.end || 0) - 0.35) {
            if (STATE.skippedIds.has(seg.id)) continue;
            STATE.skippedIds.add(seg.id);
            try {
              v.currentTime = Number(seg.end || cur);
              window.parent.postMessage({
                scenaYtSkip: true,
                id: seg.id,
                label: seg.label || 'Segmento',
                fromSec: Number(seg.start || 0),
                toSec: Number(seg.end || 0),
              }, '*');
            } catch (_) {}
            break;
          }
        }
      }

      if (!STATE.bound) {
        STATE.bound = true;
        const onAct = (ev) => {
          STATE.out = false;
          STATE.act = Date.now();
          if (ev && typeof ev.clientX === 'number') STATE.mouse = { x: ev.clientX, y: ev.clientY };
          scheduleRender();
        };
        for (const n of ['mousemove', 'pointermove', 'mouseover', 'pointerover', 'mousedown', 'touchstart', 'keydown', 'wheel']) {
          window.addEventListener(n, onAct, true);
          document.addEventListener(n, onAct, true);
        }
        document.addEventListener('mouseout', (ev) => {
          if (ev.relatedTarget) return;
          const x = Number(ev.clientX);
          const y = Number(ev.clientY);
          const outside = !(x > 0 && y > 0 && x < window.innerWidth - 1 && y < window.innerHeight - 1);
          if (outside) { STATE.out = true; STATE.act = 0; scheduleRender(); }
        }, true);

        window.addEventListener('message', (ev) => {
          const d = ev && ev.data;
          if (!d || typeof d !== 'object' || !d.scenaYtSkipConfig) return;
          if (typeof d.introSkipEnabled === 'boolean') STATE.introSkipEnabled = d.introSkipEnabled;
          if (typeof d.sponsorSkipEnabled === 'boolean') STATE.sponsorSkipEnabled = d.sponsorSkipEnabled;
          if (typeof d.isWpGuest === 'boolean') STATE.isWpGuest = d.isWpGuest;
          if (Array.isArray(d.segments)) {
            const sameVid = !d.videoId || d.videoId === STATE.videoId;
            if (d.segments.length > 0 || !sameVid || !STATE.segments.length) STATE.segments = d.segments;
          }
          renderTimelineOverlay();
          checkAutoSkip();
        });

        const attachVideo = () => {
          const v = document.querySelector('video');
          if (!v || v.dataset.scenaSbBound) return;
          v.dataset.scenaSbBound = '1';
          v.addEventListener('loadedmetadata', renderTimelineOverlay);
          v.addEventListener('durationchange', renderTimelineOverlay);
          v.addEventListener('play', renderTimelineOverlay);
          v.addEventListener('timeupdate', checkAutoSkip);
        };
        attachVideo();
        const mo = new MutationObserver((muts) => {
          // Ignora le modifiche fatte da noi (overlay e tooltip), altrimenti si innesca un loop.
          let external = false;
          for (const mu of muts) {
            const tg = mu.target;
            const own = tg && tg.nodeType === 1 && (tg.id === 'scena-sb-overlay' || tg.id === 'scena-sb-tip' || (tg.closest && tg.closest('#scena-sb-overlay,#scena-sb-tip')));
            if (!own) { external = true; break; }
          }
          if (!external) return;
          attachVideo();
          scheduleRender();
        });
        mo.observe(document.documentElement || document.body, { childList: true, subtree: true });
        setInterval(() => {
          attachVideo();
          renderTimelineOverlay();
        }, 300);
      }

      // Posizione del cursore inviata dal processo principale di Electron: non dipende dagli eventi
      // del mouse dentro l'iframe (che con il player reale possono non arrivare dopo un'uscita).
      window.__scenaSbFeed = (x, y, inside) => {
        if (inside) {
          STATE.out = false;
          STATE.act = Date.now();
          STATE.mouse = { x: Number(x), y: Number(y) };
        } else {
          STATE.out = true;
          STATE.act = 0;
        }
        scheduleRender();
      };

      renderTimelineOverlay();
      checkAutoSkip();
    })();`;

    if (!frame.isDestroyed()) {
      await frame.executeJavaScript(script, false);
    }
  } catch (_) { }
}

let ytCursorTimer = null;
let ytCursorBusy = false;
const ytCursorLast = { x: -99999, y: -99999, inside: false, rect: null, rectAt: 0 };

async function pollYouTubeCursor() {
  if (ytCursorBusy) return;
  if (!mainWindow || mainWindow.isDestroyed() || mainWindow.isMinimized() || !mainWindow.isVisible()) return;
  const wc = mainWindow.webContents;
  const frames = Array.isArray(wc.mainFrame && wc.mainFrame.framesInSubtree) ? wc.mainFrame.framesInSubtree : [];
  const ytFrames = frames.filter((f) => f && !f.isDestroyed() && /youtube(?:-nocookie)?\.com\/embed\//i.test(String(f.url || '')));
  if (!ytFrames.length) { ytCursorLast.inside = false; return; }
  const pt = screen.getCursorScreenPoint();
  const cb = mainWindow.getContentBounds();
  const zoom = wc.getZoomFactor() || 1;
  const x = (pt.x - cb.x) / zoom;
  const y = (pt.y - cb.y) / zoom;
  const moved = Math.abs(x - ytCursorLast.x) >= 1 || Math.abs(y - ytCursorLast.y) >= 1;
  if (!moved) return;
  ytCursorBusy = true;
  try {
    ytCursorLast.x = x;
    ytCursorLast.y = y;
    const now = Date.now();
    if (!ytCursorLast.rect || now - ytCursorLast.rectAt > 700) {
      ytCursorLast.rect = await wc.executeJavaScript(`(() => {
        const f = Array.from(document.querySelectorAll('iframe')).find((e) => /youtube/i.test(e.src || ''));
        if (!f) return null;
        const r = f.getBoundingClientRect();
        return { l: r.left, t: r.top, w: r.width, h: r.height };
      })()`, false);
      ytCursorLast.rectAt = now;
    }
    const r = ytCursorLast.rect;
    const inside = Boolean(r && x >= r.l && x <= r.l + r.w && y >= r.t && y <= r.t + r.h);
    if (inside || ytCursorLast.inside) {
      const lx = Math.round(r ? x - r.l : 0);
      const ly = Math.round(r ? y - r.t : 0);
      for (const f of ytFrames) {
        if (f.isDestroyed()) continue;
        f.executeJavaScript(`window.__scenaSbFeed && window.__scenaSbFeed(${lx}, ${ly}, ${inside ? 'true' : 'false'})`, false).catch(() => { });
      }
    }
    ytCursorLast.inside = inside;
  } catch (_) {
    ytCursorLast.rect = null;
  } finally {
    ytCursorBusy = false;
  }
}

function startYouTubeCursorFeed() {
  if (ytCursorTimer) return;
  ytCursorTimer = setInterval(() => { pollYouTubeCursor().catch(() => { }); }, 100);
}

function createMainWindow(forceShow = false) {
  const rp = getRuntimePaths();
  process.env.SCENA_DATA_DIR = rp.dataDir;
  const iconCandidates = [
    path.join(rp.resourcesDir, 'logo.ico'),
    path.join(PROJECT_ROOT, 'logo.ico'),
    path.join(rp.resourcesDir, 'logo.png'),
    path.join(PROJECT_ROOT, 'logo.png'),
  ];
  const iconPath = iconCandidates.find((p) => fs.existsSync(p));
  if (process.platform === 'win32' && typeof app.setAppUserModelId === 'function') {
    try { app.setAppUserModelId('com.scena.app'); } catch (_) { }
  }
  const initTheme = readSavedTheme(rp.dataDir);
  const initPal = WINDOW_THEME_PALETTES[initTheme] || WINDOW_THEME_PALETTES.dark;
  nativeTheme.themeSource = initTheme === 'light' ? 'light' : 'dark';
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 960,
    minHeight: 620,
    show: forceShow || !STARTED_IN_BACKGROUND,
    title: 'SCENA',
    backgroundColor: initPal.bg,
    autoHideMenuBar: true,
    icon: iconPath,
    ...(process.platform === 'win32'
      ? {
        titleBarStyle: 'hidden',
        titleBarOverlay: {
          color: initPal.topbar,
          symbolColor: initPal.symbol,
          height: 32,
        },
      }
      : {}),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webviewTag: true,
    },
  });

  // [SCENA-TWITCH-WEBVIEW-RETOLDSHIELD]
  {
    const twitchSess = session.fromPartition('persist:scena-twitch');
    if (!twitchSess.__scenaRetoldConfigured) {
      twitchSess.__scenaRetoldConfigured = true;
      const csaiBlockHosts = [
        'imasdk.googleapis.com',
        'doubleclick.net',
        'googlesyndication.com',
        'amazon-adsystem.com',
        'scorecardresearch.com',
      ];
      twitchSess.webRequest.onBeforeRequest({ urls: ['*://*/*'] }, (details, callback) => {
        const u = String(details.url || '').toLowerCase();
        if (csaiBlockHosts.some((h) => u.includes(h))) {
          return callback({ cancel: true });
        }
        return callback({});
      });
      twitchSess.webRequest.onBeforeSendHeaders(
        { urls: ['https://player.twitch.tv/*', 'https://*.twitch.tv/*'] },
        (details, callback) => {
          const reqHeaders = { ...(details.requestHeaders || {}) };
          if (String(details.url || '').startsWith('https://player.twitch.tv/')) {
            reqHeaders.Referer = 'https://player.twitch.tv/';
          }
          callback({ requestHeaders: reqHeaders });
        }
      );
      twitchSess.webRequest.onHeadersReceived(
        { urls: ['https://player.twitch.tv/*', 'https://*.twitch.tv/*'] },
        (details, callback) => {
          const headers = { ...(details.responseHeaders || {}) };
          for (const key of Object.keys(headers)) {
            const lk = key.toLowerCase();
            if (lk === 'x-frame-options') {
              delete headers[key];
            } else if (lk === 'content-security-policy') {
              headers[key] = (headers[key] || []).map((val) => {
                let s = String(val).replace(/frame-ancestors[^;]*(;|$)/gi, '');
                if (/worker-src/i.test(s)) {
                  if (!/worker-src[^;]*blob:/i.test(s)) s = s.replace(/worker-src/i, 'worker-src blob:');
                } else {
                  s += '; worker-src blob: https:';
                }
                if (/script-src/i.test(s) && !/script-src[^;]*blob:/i.test(s)) {
                  s = s.replace(/script-src/i, 'script-src blob:');
                }
                return s;
              });
            }
          }
          callback({ responseHeaders: headers });
        }
      );
    }

    mainWindow.webContents.on('will-attach-webview', (event, webPreferences, params) => {
      const part = String(params?.partition || '');
      const src = String(params?.src || '');
      if (part !== 'persist:scena-twitch' || !src.startsWith('https://player.twitch.tv/')) {
        event.preventDefault();
        return;
      }
      webPreferences.preload = path.join(__dirname, 'twitchWebviewPreload.js');
      webPreferences.nodeIntegration = false;
      webPreferences.contextIsolation = true;
      webPreferences.sandbox = false;
      webPreferences.backgroundThrottling = false;
    });

    mainWindow.webContents.on('did-attach-webview', (_ev, wc) => {
      wc.on('console-message', (_e, _level, message) => {
        const msg = String(message || '');
        if (msg === '__SCENA_WV_ACTIVITY__') {
          if (mainWindow && !mainWindow.isDestroyed()) {
            mainWindow.webContents.send('scena:twitch-wv-activity');
          }
          return;
        }
        if (msg.includes('[SCENA-RetoldShield]')) {
          console.log(msg);
        }
      });
    });
  }

  // Tasti laterali del mouse (4 e 5) su Windows -> Indietro / Avanti nella cronologia SCENA
  mainWindow.on('app-command', (_ev, cmd) => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (cmd === 'browser-backward') {
      mainWindow.webContents.send('scena:nav-command', 'back');
    } else if (cmd === 'browser-forward') {
      mainWindow.webContents.send('scena:nav-command', 'forward');
    }
  });

  if (iconPath && typeof mainWindow.setIcon === 'function') {
    try { mainWindow.setIcon(iconPath); } catch (_) { }
  }

  const scanAndInjectYouTubeFrames = () => {
    try {
      const allFrames = Array.isArray(mainWindow?.webContents?.mainFrame?.framesInSubtree)
        ? mainWindow.webContents.mainFrame.framesInSubtree
        : [];
      for (const f of allFrames) {
        if (!f || f.isDestroyed() || f === mainWindow.webContents.mainFrame) continue;
        const vid = extractYouTubeEmbedVideoId(f.url);
        if (vid) {
          injectYouTubeSkipAndTimeline(f, vid).catch(() => { });
        }
      }
    } catch (_) { }
  };

  startYouTubeCursorFeed();

  mainWindow.webContents.on('did-frame-finish-load', (_event, isMainFrame) => {
    if (isMainFrame) return;
    setTimeout(scanAndInjectYouTubeFrames, 350);
    setTimeout(scanAndInjectYouTubeFrames, 1600);
    setTimeout(scanAndInjectYouTubeFrames, 3500);
  });

  mainWindow.webContents.on('did-frame-navigate', (_event, url, _httpCode, _httpText, isMainFrame) => {
    if (isMainFrame) return;
    if (extractYouTubeEmbedVideoId(url)) {
      setTimeout(scanAndInjectYouTubeFrames, 500);
      setTimeout(scanAndInjectYouTubeFrames, 2000);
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

  mainWindow.webContents.on('console-message', (ev, _level, legacyMsg) => {
    const msg = typeof legacyMsg === 'string' ? legacyMsg : typeof ev?.message === 'string' ? ev.message : '';
    if (!msg.startsWith('__SCENA_YT_NATIVE_PIP__:')) return;
    try {
      const data = JSON.parse(msg.slice('__SCENA_YT_NATIVE_PIP__:'.length));
      if (data?.event === 'enter') {
        ytNativePipActive = true;
        startNativePipWatchdog();
      } else if (data?.event === 'leave') {
        handleNativeYouTubePipLeave(data);
      }
    } catch (_) { }
  });

  mainWindow.on('minimize', () => {
    if (mpvOverlayWindow && !mpvOverlayWindow.isDestroyed()) {
      mpvOverlayWindow.hide();
    }
  });

  mainWindow.on('leave-full-screen', () => {
    if (mpvOverlayWindow && !mpvOverlayWindow.isDestroyed()) {
      mpvOverlayWindow.setIgnoreMouseEvents(true);
      mpvOverlayWindow.hide();
    }
  });

  mainWindow.on('closed', () => {
    destroyMpvOverlayWindow();
    stopNativePipWatchdog();
    ytNativePipActive = false;
    mainWindow = null;
  });
}

const MPV_OVERLAY_HTML = `<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; user-select: none; }
  html, body {
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: transparent; overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }
  .wrap {
    width: 100%; height: 100%;
    display: flex; align-items: flex-end;
    padding: 0 18px 12px;
    background: linear-gradient(to top, rgba(8, 8, 12, 0.90) 0%, rgba(8, 8, 12, 0.56) 62%, rgba(8, 8, 12, 0.0) 100%);
    opacity: 1;
    transition: opacity 200ms ease;
  }
  .wrap.hidden { opacity: 0; pointer-events: none; }
  .wrap.hide-cursor { cursor: none; }
  .bar {
    width: 100%; height: 52px;
    display: flex; align-items: center; gap: 10px;
    padding: 0 14px;
    border-radius: 12px;
    background: rgba(18, 18, 26, 0.88);
    border: 1px solid rgba(139, 92, 246, 0.34);
    color: #f4f4f5;
  }
  button, select {
    height: 32px; border-radius: 8px;
    border: 1px solid rgba(255,255,255,0.14);
    background: rgba(255,255,255,0.07);
    color: #f4f4f5; font-size: 12.5px; font-weight: 600;
    padding: 0 11px; cursor: pointer;
    display: inline-flex; align-items: center; gap: 6px;
  }
  button:hover, select:hover { background: rgba(139, 92, 246, 0.25); border-color: rgba(139, 92, 246, 0.55); }
  select option { background: #181822; color: #f4f4f5; }
  .live-pill {
    background: rgba(235, 4, 0, 0.22);
    border-color: rgba(235, 4, 0, 0.55);
    color: #ff6b6b; font-weight: 700; letter-spacing: 0.04em;
  }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: #eb0400; display: inline-block; }
  .title {
    flex: 1; min-width: 0; font-size: 13px; font-weight: 600;
    color: #e4e4e7; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    margin: 0 6px;
  }
  .vol { width: 84px; accent-color: #8b5cf6; cursor: pointer; }
</style>
</head>
<body>
  <div id="wrap" class="wrap">
    <div id="bar" class="bar">
      <button id="btnLive" class="live-pill" title="Clicca per riagganciare il live edge"><span class="dot"></span>LIVE</button>
      <button id="btnPlay" title="Pausa / Riprendi">⏸ Pausa</button>
      <button id="btnMute" title="Audio On/Off">🔊</button>
      <input id="rngVol" class="vol" type="range" min="0" max="100" value="100" title="Volume" />
      <span id="txtTitle" class="title">Twitch Live</span>
      <button id="btnFit" title="Adattamento video 16:9">Adatta</button>
      <select id="selQual" title="Qualità stream"></select>
      <button id="btnChat" title="Mostra / Nascondi chat Twitch">Chat</button>
      <button id="btnExitFs" title="Esci da schermo intero (Esc)">⤡ Esci</button>
    </div>
  </div>
<script>
  const api = window.scenaMpvOverlay;
  const wrap = document.getElementById('wrap');
  const bar = document.getElementById('bar');
  const btnLive = document.getElementById('btnLive');
  const btnPlay = document.getElementById('btnPlay');
  const btnMute = document.getElementById('btnMute');
  const rngVol = document.getElementById('rngVol');
  const txtTitle = document.getElementById('txtTitle');
  const btnFit = document.getElementById('btnFit');
  const selQual = document.getElementById('selQual');
  const btnChat = document.getElementById('btnChat');
  const btnExitFs = document.getElementById('btnExitFs');
  let lastMoveSent = 0;

  window.addEventListener('mousemove', () => {
    const now = Date.now();
    if (now - lastMoveSent > 140) {
      lastMoveSent = now;
      api.sendCommand({ type: 'mouseMove' });
    }
  });
  bar.addEventListener('mouseenter', () => api.sendCommand({ type: 'hoverChange', hovering: true }));
  bar.addEventListener('mouseleave', () => api.sendCommand({ type: 'hoverChange', hovering: false }));
  btnLive.addEventListener('click', () => api.sendCommand({ type: 'reloadLive' }));
  btnPlay.addEventListener('click', () => api.sendCommand({ type: 'togglePause' }));
  btnMute.addEventListener('click', () => api.sendCommand({ type: 'toggleMute' }));
  rngVol.addEventListener('input', (e) => api.sendCommand({ type: 'setVolume', value: Number(e.target.value) }));
  btnFit.addEventListener('click', () => api.sendCommand({ type: 'toggleFit' }));
  selQual.addEventListener('change', (e) => api.sendCommand({ type: 'setQuality', value: e.target.value }));
  btnChat.addEventListener('click', () => api.sendCommand({ type: 'toggleChat' }));
  btnExitFs.addEventListener('click', () => api.sendCommand({ type: 'exitFullscreen' }));

  api.onState((st) => {
    if (!st) return;
    wrap.classList.toggle('hidden', !st.visible);
    wrap.classList.toggle('hide-cursor', Boolean(!st.visible && st.hideCursor));
    btnPlay.textContent = st.paused ? '▶ Riprendi' : '⏸ Pausa';
    btnMute.textContent = st.muted || st.volume <= 0 ? '🔇' : '🔊';
    if (document.activeElement !== rngVol) {
      rngVol.value = String(Math.round(st.volume ?? 100));
    }
    txtTitle.textContent = st.title || st.channel || 'Twitch Live';
    btnFit.textContent = st.videoFit === 'fill' ? 'Riempi' : 'Adatta';
    btnChat.textContent = st.chatOpen ? 'Chat ✓' : 'Chat';
    const quals = Array.isArray(st.qualities) ? st.qualities : [];
    const curSig = quals.join('|');
    if (selQual.dataset.sig !== curSig) {
      selQual.dataset.sig = curSig;
      selQual.innerHTML = '';
      for (const q of quals) {
        const opt = document.createElement('option');
        opt.value = q;
        opt.textContent = q;
        selQual.appendChild(opt);
      }
    }
    selQual.style.display = quals.length > 0 ? '' : 'none';
    if (st.quality && quals.includes(st.quality) && document.activeElement !== selQual) {
      selQual.value = st.quality;
    }
  });
</script>
</body>
</html>`;

function destroyMpvOverlayWindow() {
  mpvOverlayReady = false;
  mpvOverlayLastState = null;
  if (mpvOverlayWindow && !mpvOverlayWindow.isDestroyed()) {
    try {
      mpvOverlayWindow.destroy();
    } catch (_) { }
  }
  mpvOverlayWindow = null;
}

async function ensureMpvOverlayWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) return null;
  if (mpvOverlayWindow && !mpvOverlayWindow.isDestroyed()) {
    return mpvOverlayWindow;
  }
  mpvOverlayReady = false;
  mpvOverlayWindow = new BrowserWindow({
    parent: mainWindow,
    x: 0,
    y: 0,
    width: 640,
    height: 88,
    frame: false,
    transparent: true,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    closable: false,
    focusable: false,
    skipTaskbar: true,
    hasShadow: false,
    show: false,
    backgroundColor: '#00000000',
    webPreferences: {
      preload: path.join(__dirname, 'mpvOverlayPreload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });
  mpvOverlayWindow.setIgnoreMouseEvents(true, { forward: true });
  mpvOverlayWindow.on('closed', () => {
    mpvOverlayWindow = null;
    mpvOverlayReady = false;
  });
  await mpvOverlayWindow.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(MPV_OVERLAY_HTML));
  mpvOverlayReady = true;
  if (mpvOverlayLastState && mpvOverlayWindow && !mpvOverlayWindow.isDestroyed()) {
    mpvOverlayWindow.webContents.send('scena:mpv-overlay-state', mpvOverlayLastState);
  }
  return mpvOverlayWindow;
}

async function syncMpvOverlayWindow(state) {
  return { ok: true, disabled: true };
  mpvOverlayLastState = state || null;
  if (!state || !state.active || !mainWindow || mainWindow.isDestroyed() || mainWindow.isMinimized()) {
    if (mpvOverlayWindow && !mpvOverlayWindow.isDestroyed()) {
      mpvOverlayWindow.setIgnoreMouseEvents(true);
      mpvOverlayWindow.hide();
    }
    return { ok: true, shown: false };
  }
  const win = await ensureMpvOverlayWindow();
  if (!win || win.isDestroyed() || !mainWindow || mainWindow.isDestroyed()) {
    return { ok: false, shown: false };
  }
  const cb = mainWindow.getContentBounds();
  const rel = state.bounds || {};
  const overlayH = 88;
  const relLeft = Math.max(0, Math.round(Number(rel.left) || 0));
  const relWidth = Math.max(200, Math.min(cb.width - relLeft, Math.round(Number(rel.width) || cb.width)));
  const relBottom = Math.max(overlayH, Math.min(cb.height, Math.round(Number(rel.bottom) || cb.height)));
  const targetBounds = {
    x: cb.x + relLeft,
    y: cb.y + relBottom - overlayH,
    width: relWidth,
    height: overlayH,
  };
  const cur = win.getBounds();
  if (
    cur.x !== targetBounds.x ||
    cur.y !== targetBounds.y ||
    cur.width !== targetBounds.width ||
    cur.height !== targetBounds.height
  ) {
    win.setBounds(targetBounds, false);
  }
  if (state.visible) {
    win.setIgnoreMouseEvents(false);
  } else {
    win.setIgnoreMouseEvents(true, { forward: true });
  }
  if (!win.isVisible()) {
    win.showInactive();
  }
  if (mpvOverlayReady) {
    win.webContents.send('scena:mpv-overlay-state', state);
  }
  return { ok: true, shown: true, visible: Boolean(state.visible) };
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

  ipcMain.handle('scena:yt-recommended-home', async (_ev, tab, continuation) =>
    callYouTubeModule('getRecommendedHome', tab, continuation)
  );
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
  ipcMain.handle('scena:yt-auth-login-token', async (_ev, rawToken) =>
    callYouTubeModule('loginWithToken', rawToken)
  );
  ipcMain.handle('scena:yt-auth-logout', async () => callYouTubeModule('logoutAuth'));
  ipcMain.handle('scena:yt-sync-subs', async () => callYouTubeModule('syncAccountSubscriptions'));
  ipcMain.handle('scena:yt-test-connection', async () => callYouTubeModule('testConnection'));
  ipcMain.handle('scena:yt-diagnostics', async () => callYouTubeModule('getDiagnosticLogs'));
  ipcMain.handle('scena:yt-diagnostics-clear', async () => callYouTubeModule('clearDiagnosticLogs'));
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
  ipcMain.handle('scena:yt-comment-replies', async (_ev, videoId, commentId, continuation) =>
    callYouTubeModule('getCommentReplies', videoId, commentId, continuation)
  );
  ipcMain.handle('scena:yt-reply-comment', async (_ev, videoId, commentId, replyParams, text) =>
    callYouTubeModule('replyToComment', videoId, commentId, replyParams, text)
  );
  ipcMain.handle('scena:yt-like-comment', async (_ev, videoId, commentId, likeAction, liked) =>
    callYouTubeModule('likeComment', videoId, commentId, likeAction, liked)
  );
  ipcMain.handle('scena:yt-delete-comment', async (_ev, videoId, commentId, deleteAction, parentCommentId) =>
    callYouTubeModule('deleteComment', videoId, commentId, deleteAction, parentCommentId)
  );
  ipcMain.handle('scena:yt-download-options', async (_ev, videoId) => {
    const res = await callYouTubeModule('getDownloadOptions', videoId);
    if (res && res.ok) return { ...res, has_ffmpeg: Boolean(findFfmpegBinary()) || process.platform === 'win32' };
    return res;
  });
  ipcMain.handle('scena:yt-download-start', async (_ev, opts) => startYouTubeDownload(opts || {}));
  ipcMain.handle('scena:yt-download-cancel', (_ev, downloadId) => cancelYouTubeDownload(downloadId));
  ipcMain.handle('scena:yt-report-playback', async (_ev, videoId, posSec) =>
    callYouTubeModule('reportPlayback', videoId, posSec)
  );
  ipcMain.handle('scena:open-yt-pip', async (_ev, opts) => openYouTubePipWindow(opts || {}));
  ipcMain.handle('scena:close-yt-pip', async (_ev, opts) =>
    closeYouTubePipWindow(opts && typeof opts.silent === 'boolean' ? opts.silent : true)
  );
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

  ipcMain.handle('scena:test-episode-notification', async (_ev, opts = {}) => {
    const mode = String(opts?.mode || 'auto').toLowerCase();
    const prefs = await getNotificationPreferences();
    const silent = !prefs.sound;

    // Recupera le serie reali dai Bookmark dell'utente
    const loadRealBookmarkSeries = async () => {
      try {
        await startBackend();
        const data = await backendJsonRequest('GET', '/api/v1/bookmarks', null, 15000);
        const raw = Array.isArray(data?.items) ? data.items : [];
        const episodic = raw.filter((it) => {
          if (!it) return false;
          const src = String(it.source || '').toLowerCase();
          const cat = String(it.category || '').toLowerCase();
          const extraType = String(it.extra?.type || '').toLowerCase();
          const isAnime = src === 'anime' || cat === 'anime';
          const isTv = src === 'movies_tv' && (cat === 'tv' || extraType === 'tv' || Number(it.known_seasons || 0) > 0);
          if (!isAnime && !isTv) return false;
          if (prefs.types === 'anime' && !isAnime) return false;
          if (prefs.types === 'tv' && !isTv) return false;
          return true;
        });
        const hasSelected = Array.isArray(prefs.selectedIds) && prefs.selectedIds.length > 0;
        let pool;
        if (hasSelected) {
          const byId = new Map(raw.filter(Boolean).map((it) => [String(it.id), it]));
          pool = prefs.selectedIds.map((id) => byId.get(String(id))).filter(Boolean);
        } else {
          const inProgress = episodic.filter((it) => it.watched_state !== 'watched');
          pool = inProgress.length > 0 ? inProgress : episodic;
          pool.sort((a, b) => {
            const au = Math.max(0, Number(a.unseen_episodes ?? (Number(a.known_episodes || 0) - Number(a.watched_episodes || 0))));
            const bu = Math.max(0, Number(b.unseen_episodes ?? (Number(b.known_episodes || 0) - Number(b.watched_episodes || 0))));
            if (bu !== au) return bu - au;
            return Number(b.updated_at || 0) - Number(a.updated_at || 0);
          });
        }
        return pool
          .map((it) => {
            const src = String(it.source || '').toLowerCase();
            const tv = src === 'movies_tv';
            const s = Math.max(1, Number(it.tracked_season || 1));
            const w = Math.max(0, Number(it.watched_episodes || 0));
            const k = Math.max(0, Number(it.known_episodes || 0));
            const u = typeof it.unseen_episodes === 'number' ? Math.max(0, it.unseen_episodes) : Math.max(0, k - w);
            return { title: String(it.title || it.media_id || 'Serie'), tv, s, w, k, u, hasRealNew: u > 0 };
          })
          .filter((it) => it.k > 0 && it.u > 0)
          .slice(0, 4);
      } catch (_) {
        return [];
      }
    };

    const formatRowSingle = (it) => {
      if (it.u <= 0) {
        return it.tv ? `Stagione ${it.s} · In pari (${it.w}/${it.k} visti)` : `In pari (${it.w}/${it.k} visti)`;
      }
      const todoWord = it.u === 1 ? 'episodio da vedere' : 'episodi da vedere';
      if (!prefs.showCounts) {
        return it.tv ? `Stagione ${it.s} · ${it.u} ${todoWord}` : `${it.u} ${todoWord}`;
      }
      return it.tv
        ? `Stagione ${it.s} · ${it.u} da vedere (${it.w}/${it.k} visti)`
        : `${it.u} da vedere (${it.w}/${it.k} visti)`;
    };

    if (mode === 'single') {
      const realList = await loadRealBookmarkSeries();
      if (realList.length === 0) {
        return {
          ok: false,
          message: 'Nessun anime o serie TV trovato nei Bookmark (con il filtro attuale). Aggiungine uno prima di provare.',
        };
      }
      const it = realList[0];
      const shown = showNativeEpisodeNotification(`SCENA · ${it.title}`, formatRowSingle(it), '#/bookmarks', { silent });
      return {
        ok: shown,
        message: shown
          ? `Notifica di prova inviata per "${it.title}" (${it.hasRealNew ? 'nuovi episodi reali rilevati' : 'simulato +1 ep. sul tuo bookmark'}).`
          : 'Notifiche di sistema non supportate o disattivate su Windows.',
      };
    }

    if (mode === 'multi') {
      const realList = await loadRealBookmarkSeries();
      if (realList.length === 0) {
        return {
          ok: false,
          message: 'Nessun anime o serie TV trovato nei Bookmark (con il filtro attuale). Aggiungine almeno uno prima di provare.',
        };
      }
      if (prefs.groupMode === 'individual') {
        let anyShown = false;
        realList.slice(0, Math.min(3, prefs.maxSeries)).forEach((it) => {
          if (showNativeEpisodeNotification(`SCENA · ${it.title}`, formatRowSingle(it), '#/bookmarks', { silent })) {
            anyShown = true;
          }
        });
        return {
          ok: anyShown,
          message: anyShown
            ? `Inviate notifiche separate di prova per ${Math.min(realList.length, Math.min(3, prefs.maxSeries))} serie reali dai tuoi Bookmark.`
            : 'Notifiche di sistema non supportate o disattivate su Windows.',
        };
      }
      const ordered = [...realList].sort((a, b) => {
        if ((b.u > 0) !== (a.u > 0)) return b.u > 0 ? 1 : -1;
        return 0;
      });
      const sliced = ordered.slice(0, prefs.maxSeries);
      const rows = sliced.map((it) => {
        const prefix = it.tv ? `S${it.s} · ` : '';
        if (it.u <= 0) {
          return { left: compactTitle(it.title, 20), right: `${prefix}In pari (${it.w}/${it.k})` };
        }
        return {
          left: compactTitle(it.title, 20),
          right: prefs.showCounts ? `${prefix}+${it.u} (${it.w}/${it.k})` : `${prefix}${it.u} da vedere`,
        };
      });
      if (ordered.length > prefs.maxSeries) {
        rows.push({ left: `…e altre ${ordered.length - prefs.maxSeries} serie`, right: 'Bookmark' });
      }
      const lines = rows.slice(0, 4).map((r) => `• ${r.left} — ${r.right}`);
      const baseTitle = `SCENA · Episodi da vedere (${sliced.length} serie)`;
      const shown = showNativeEpisodeNotification(baseTitle, lines.join('\n'), '#/bookmarks', { silent });
      return {
        ok: shown,
        message: shown
          ? `Notifica multi-serie inviata con ${Math.min(realList.length, prefs.maxSeries)}/${realList.length} serie reali dai tuoi Bookmark.`
          : 'Notifiche di sistema non supportate o disattivate su Windows.',
      };
    }

    const res = await checkBookmarksAndNotify({ forceCheck: true, ignoreCache: true });
    if (res.notified > 0) {
      return { ok: true, message: `Rilevati nuovi episodi reali! Inviata notifica per ${res.notified} serie/anime.` };
    }
    const shown = showNativeEpisodeNotification(
      'SCENA · Nessun nuovo episodio al momento',
      'Controllo completato sui tuoi Bookmark: sei già in pari con tutti gli episodi usciti.',
      '#/bookmarks',
      { silent }
    );
    return {
      ok: shown,
      message: shown
        ? 'Controllo completato: nessun nuovo episodio reale nei Bookmark al momento.'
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

  ipcMain.handle('scena:pick-download-dir', async () => {
    const res = await dialog.showOpenDialog(mainWindow || undefined, {
      title: 'Scegli cartella di destinazione per i download',
      defaultPath: resolveDownloadDir(),
      properties: ['openDirectory', 'createDirectory'],
    });
    if (res.canceled || !res.filePaths || res.filePaths.length === 0) {
      return { ok: false, canceled: true };
    }
    return { ok: true, dirPath: res.filePaths[0] };
  });

  ipcMain.handle('scena:get-default-download-dir', () => ({
    ok: true,
    dirPath: app.getPath('downloads'),
    activeDirPath: resolveDownloadDir(),
  }));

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
    applyMainWindowTheme(theme);
    return true;
  });

  ipcMain.handle('scena:renderer-ready', () => {
    rendererReady = true;
    writeRemoteControlState();
    return true;
  });

  ipcMain.handle('scena:get-native-window-handle', () => {
    if (!mainWindow || mainWindow.isDestroyed()) {
      return { ok: false, hwnd: 0, dpr: 1 };
    }
    try {
      const buf = mainWindow.getNativeWindowHandle();
      const hwnd = buf.length >= 8 ? Number(buf.readBigUInt64LE(0)) : buf.readUInt32LE(0);
      const disp = screen.getDisplayMatching(mainWindow.getBounds());
      return { ok: true, hwnd, dpr: disp?.scaleFactor || 1 };
    } catch (_) {
      return { ok: false, hwnd: 0, dpr: 1 };
    }
  });

  ipcMain.handle('scena:set-window-fullscreen', (_ev, fsFlag) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mangaView && mangaViewAttached) {
        return setMangaFullscreen(Boolean(fsFlag));
      }
      mainWindow.setFullScreen(Boolean(fsFlag));
      if (!fsFlag && mpvOverlayWindow && !mpvOverlayWindow.isDestroyed()) {
        mpvOverlayWindow.setIgnoreMouseEvents(true);
        mpvOverlayWindow.hide();
      }
      return mainWindow.isFullScreen();
    }
    return false;
  });

  ipcMain.handle('scena:mpv-overlay-sync', async (_ev, state) => {
    try {
      return await syncMpvOverlayWindow(state);
    } catch (err) {
      return { ok: false, message: err?.message || String(err) };
    }
  });

  ipcMain.on('scena:mpv-overlay-action', (_ev, payload) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('scena:mpv-overlay-cmd', payload || {});
    }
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
    if (IS_PORTABLE_MODE) {
      broadcastCoreUpdateState({
        status: 'dev',
        message: `Modalità Portable attiva (dati salvati in ${PORTABLE_BASE_DIR}). Scarica la nuova release Portable da GitHub per aggiornare.`,
      });
      return { ok: true, state: coreUpdateState };
    }
    if (!app.isPackaged || !autoUpdater) {
      broadcastCoreUpdateState({ status: 'dev', message: 'Auto-updater attivo solo nella build installata (.exe).' });
      return { ok: true, state: coreUpdateState };
    }
    try {
      await autoUpdater.checkForUpdates();
      return { ok: true, state: coreUpdateState };
    } catch (err) {
      broadcastCoreUpdateState({ status: 'error', message: err?.message || String(err) });
      return { ok: false, state: coreUpdateState, message: coreUpdateState.message };
    }
  });

  ipcMain.handle('scena:download-core-update', async () => {
    if (IS_PORTABLE_MODE) {
      return { ok: false, state: coreUpdateState, message: 'In modalità Portable gli aggiornamenti non si installano tramite auto-updater.' };
    }
    if (!app.isPackaged || !autoUpdater) {
      return { ok: false, state: coreUpdateState, message: 'Auto-updater attivo solo nella build installata (.exe).' };
    }
    if (coreUpdateState.status === 'downloading' || coreUpdateState.status === 'downloaded') {
      return { ok: true, state: coreUpdateState };
    }
    try {
      broadcastCoreUpdateState({ status: 'downloading', progress: Math.max(1, coreUpdateState.progress || 0), message: 'Avvio download aggiornamento SCENA…' });
      await autoUpdater.downloadUpdate();
      return { ok: true, state: coreUpdateState };
    } catch (err) {
      broadcastCoreUpdateState({ status: 'error', message: err?.message ? `Download aggiornamento non riuscito: ${err.message}` : 'Errore download aggiornamento.' });
      return { ok: false, state: coreUpdateState, message: coreUpdateState.message };
    }
  });

  ipcMain.handle('scena:install-core-update', async () => {
    if (IS_PORTABLE_MODE) {
      return { ok: false, blockedByWatchParty: false, message: 'In modalità Portable aggiorna manualmente sostituendo i file della cartella Portable.' };
    }
    const wpBusy = await isWatchPartyActiveAsync();
    if (wpBusy) {
      return { ok: false, blockedByWatchParty: true, message: 'Aggiornamento rimandato: non è possibile riavviare SCENA mentre sei in una stanza Watch Party.' };
    }
    if (!app.isPackaged || !autoUpdater || coreUpdateState.status !== 'downloaded') {
      return { ok: false, blockedByWatchParty: false, message: 'Nessun aggiornamento scaricato pronto per l’installazione.' };
    }
    try { await closeYouTubePipWindow(true); } catch (_) { }
    if (releaseNotifyTimer) { clearTimeout(releaseNotifyTimer); releaseNotifyTimer = null; }
    if (coreUpdateTimer) { clearInterval(coreUpdateTimer); coreUpdateTimer = null; }
    cleanupRemoteControlState();
    if (controlServer) { try { controlServer.close(); } catch (_) { } controlServer = null; }
    stopBackend(true);
    setTimeout(() => {
      try {
        for (const win of BrowserWindow.getAllWindows()) {
          if (win && !win.isDestroyed()) win.removeAllListeners('close');
        }
      } catch (_) { }
      autoUpdater.quitAndInstall(false, true);
    }, 180);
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
          // Avvio silenzioso all'accensione del PC: nessuna finestra visibile, controllo immediato e permanenza in background
          setTimeout(async () => {
            try {
              await checkBookmarksAndNotify({ forceCheck: false, isStartup: true });
              await checkBookmarksAndNotify({ forceCheck: true, isStartup: true });
            } catch (_) { }
            const prefs = await getNotificationPreferences();
            if (prefs.enabled && prefs.keepBackground) {
              scheduleNextBackgroundEpisodeCheck();
            } else if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isVisible()) {
              backgroundExitTimer = setTimeout(() => {
                if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isVisible()) {
                  app.quit();
                }
              }, 25_000);
            }
          }, 400);
        } else {
          // 1) Notifica istantanea (0ms) se ci sono già nuovi episodi noti nei Bookmark
          checkBookmarksAndNotify({ forceCheck: false, isStartup: true }).catch(() => { });
          // 2) Controllo online immediato (300ms) per intercettare subito eventuali uscite appena pubblicate
          setTimeout(() => {
            checkBookmarksAndNotify({ forceCheck: true, isStartup: true }).catch(() => { });
          }, 300);
          if (process.platform === 'win32' && !findFfmpegBinary()) {
            setTimeout(() => {
              ensureFfmpegBinary().catch(() => { });
            }, 12000);
          }
          scheduleNextBackgroundEpisodeCheck();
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

// =============================================================================
// App Manga (Fase 3) — Browser isolato (WebContentsView partition persist:scena-manga)
// =============================================================================
let mangaView = null;
let mangaViewAttached = false;
let mangaAllowedHosts = new Set(['comix.li', 'www.comix.li', 'comix.to', 'www.comix.to', 'asurascans.com', 'www.asurascans.com', 'asuracomic.net', 'www.asuracomic.net', 'mangaunion.com', 'www.mangaunion.com']);
let mangaAdBlockDomains = new Set(['doubleclick.net', 'googlesyndication.com', 'popads.net', 'popcash.net', 'exoclick.com', 'juicyads.com', 'adsterra.com', 'onclickalgo.com', 'tsyndicate.com', 'mgid.com', 'taboola.com', 'propellerads.com']);
let mangaAdblockEnabled = true;
let mangaSessionHooked = false;
let mangaFullscreen = false;
let mangaLastNormalBounds = null;
let mangaWinHooked = false;

function applyMangaFullscreenBounds() {
  if (!mangaFullscreen || !mangaView || !mangaViewAttached || !mainWindow || mainWindow.isDestroyed()) return;
  try {
    const [w, h] = mainWindow.getContentSize();
    if (w > 0 && h > 0) {
      mangaView.setBounds({ x: 0, y: 0, width: w, height: h });
    }
  } catch (_) { }
}

function syncMangaFullscreenUi() {
  if (!mangaView) return;
  const wc = mangaView.webContents;
  if (!wc || wc.isDestroyed()) return;
  if (mangaFullscreen) {
    const injectBtnJs = `(function(){
      try {
        var existing = document.getElementById('__scena_manga_exit_fs_btn');
        if (!existing) {
          var btn = document.createElement('button');
          btn.id = '__scena_manga_exit_fs_btn';
          btn.type = 'button';
          btn.title = 'Esci da schermo intero (Esc) · trascina per spostare';
          btn.setAttribute('aria-label', 'Esci da schermo intero');
          btn.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 3v3a2 2 0 0 1-2 2H3"/><path d="M21 8h-3a2 2 0 0 1-2-2V3"/><path d="M3 16h3a2 2 0 0 1 2 2v3"/><path d="M16 21v-3a2 2 0 0 1 2-2h3"/></svg>';
          btn.style.cssText = [
            'position:fixed',
            'top:12px',
            'right:14px',
            'z-index:2147483647',
            'width:34px',
            'height:34px',
            'border-radius:999px',
            'border:1px solid rgba(255,255,255,0.22)',
            'background:rgba(15,17,23,0.58)',
            'color:#ffffff',
            'display:flex',
            'align-items:center',
            'justify-content:center',
            'cursor:grab',
            'opacity:0.28',
            'backdrop-filter:blur(8px)',
            '-webkit-backdrop-filter:blur(8px)',
            'box-shadow:0 4px 14px rgba(0,0,0,0.4)',
            'transition:opacity 160ms ease, transform 140ms ease, background 160ms ease',
            'padding:0',
            'margin:0',
            'outline:none'
          ].join(';') + ';';
          btn.addEventListener('mouseenter', function(){
            btn.style.opacity = '0.96';
            btn.style.background = 'rgba(20,22,30,0.88)';
            btn.style.transform = 'scale(1.06)';
          });
          btn.addEventListener('mouseleave', function(){
            btn.style.opacity = '0.28';
            btn.style.background = 'rgba(15,17,23,0.58)';
            btn.style.transform = 'scale(1)';
          });
          var POS_KEY = '__scena_manga_fs_btn_pos';
          function clampPos(x, y) {
            var w = btn.offsetWidth || 34, h = btn.offsetHeight || 34;
            return { x: Math.min(Math.max(0, x), Math.max(0, window.innerWidth - w)), y: Math.min(Math.max(0, y), Math.max(0, window.innerHeight - h)) };
          }
          function placeBtn(x, y) {
            var p = clampPos(x, y);
            btn.style.left = p.x + 'px';
            btn.style.top = p.y + 'px';
            btn.style.right = 'auto';
          }
          btn.style.touchAction = 'none';
          var drag = null;
          btn.addEventListener('pointerdown', function(ev){
            if (ev.button !== undefined && ev.button !== 0) return;
            var r = btn.getBoundingClientRect();
            drag = { dx: ev.clientX - r.left, dy: ev.clientY - r.top, sx: ev.clientX, sy: ev.clientY, moved: false };
            try { btn.setPointerCapture(ev.pointerId); } catch (_) {}
          });
          btn.addEventListener('pointermove', function(ev){
            if (!drag) return;
            if (!drag.moved && Math.abs(ev.clientX - drag.sx) + Math.abs(ev.clientY - drag.sy) < 5) return;
            drag.moved = true;
            btn.style.cursor = 'grabbing';
            btn.style.transition = 'opacity 160ms ease, background 160ms ease';
            placeBtn(ev.clientX - drag.dx, ev.clientY - drag.dy);
          });
          function endDrag(ev) {
            if (!drag) return;
            var d = drag;
            drag = null;
            btn.style.cursor = 'grab';
            try { btn.releasePointerCapture(ev.pointerId); } catch (_) {}
            if (d.moved) {
              btn.__scenaDragAt = Date.now();
              try {
                var r2 = btn.getBoundingClientRect();
                localStorage.setItem(POS_KEY, JSON.stringify({ x: Math.round(r2.left), y: Math.round(r2.top) }));
              } catch (_) {}
            }
          }
          btn.addEventListener('pointerup', endDrag);
          btn.addEventListener('pointercancel', endDrag);
          window.addEventListener('resize', function(){
            if (btn.style.left) { var r3 = btn.getBoundingClientRect(); placeBtn(r3.left, r3.top); }
          });
          try {
            var saved = JSON.parse(localStorage.getItem(POS_KEY) || 'null');
            if (saved && typeof saved.x === 'number' && typeof saved.y === 'number') placeBtn(saved.x, saved.y);
          } catch (_) {}
          btn.addEventListener('click', function(ev){
            ev.preventDefault();
            ev.stopPropagation();
            if (btn.__scenaDragAt && Date.now() - btn.__scenaDragAt < 350) return;
            if (window.__scenaMangaBridge && typeof window.__scenaMangaBridge.exitFullscreen === 'function') {
              window.__scenaMangaBridge.exitFullscreen();
            }
          });
          (document.body || document.documentElement).appendChild(btn);
        }
        if (!window.__scenaMangaFsKeyBound) {
          window.__scenaMangaFsKeyBound = true;
          window.addEventListener('keydown', function(ev){
            if (ev.key === 'Escape' || ev.key === 'F11') {
              if (document.getElementById('__scena_manga_exit_fs_btn') && window.__scenaMangaBridge && typeof window.__scenaMangaBridge.exitFullscreen === 'function') {
                ev.preventDefault();
                window.__scenaMangaBridge.exitFullscreen();
              }
            }
          }, true);
        }
      } catch (_) {}
    })();`;
    wc.executeJavaScript(injectBtnJs, true).catch(() => { });
  } else {
    wc.executeJavaScript("(function(){try{var b=document.getElementById('__scena_manga_exit_fs_btn');if(b)b.remove();}catch(_){}})()", true).catch(() => { });
  }
}

function setMangaFullscreen(enabled, opts = {}) {
  const next = Boolean(enabled);
  const fromWin = Boolean(opts.fromWindowEvent);
  if (!mainWindow || mainWindow.isDestroyed()) return false;
  if (next && (!mangaView || !mangaViewAttached)) return false;

  mangaFullscreen = next;
  if (next) {
    if (!fromWin && !mainWindow.isFullScreen()) {
      try { mainWindow.setFullScreen(true); } catch (_) { }
    }
    applyMangaFullscreenBounds();
    setTimeout(applyMangaFullscreenBounds, 80);
    setTimeout(applyMangaFullscreenBounds, 220);
    syncMangaFullscreenUi();
    setTimeout(syncMangaFullscreenUi, 140);
  } else {
    syncMangaFullscreenUi();
    if (!fromWin) {
      if (mainWindow.isFullScreen()) {
        try { mainWindow.setFullScreen(false); } catch (_) { }
      }
      try {
        mainWindow.webContents.executeJavaScript('if (document.fullscreenElement) document.exitFullscreen().catch(()=>{});', true).catch(() => { });
      } catch (_) { }
    }
    const restore = () => {
      if (mangaFullscreen || !mangaView || !mangaViewAttached || !mangaLastNormalBounds) return;
      try { mangaView.setBounds(mangaLastNormalBounds); } catch (_) { }
    };
    restore();
    setTimeout(restore, 100);
    setTimeout(restore, 260);
  }
  try {
    mainWindow.webContents.send('scena:manga-fullscreen-changed', mangaFullscreen);
  } catch (_) { }
  return mangaFullscreen;
}

function isHostInSet(host, setObj) {
  const h = String(host || '').toLowerCase().trim();
  if (!h) return false;
  for (const item of setObj) {
    if (h === item || h.endsWith('.' + item)) return true;
  }
  return false;
}

function sendMangaStateToRenderer() {
  if (!mainWindow || mainWindow.isDestroyed() || !mangaView) return;
  try {
    const wc = mangaView.webContents;
    if (!wc || wc.isDestroyed()) return;
    mainWindow.webContents.send('scena:manga-state', {
      url: wc.getURL() || '',
      title: wc.getTitle() || '',
      canGoBack: wc.navigationHistory ? wc.navigationHistory.canGoBack() : wc.canGoBack(),
      canGoForward: wc.navigationHistory ? wc.navigationHistory.canGoForward() : wc.canGoForward(),
      loading: wc.isLoading(),
    });
  } catch (_) { }
}

function fetchBackendJsonLocal(method, apiPath, bodyObj = null) {
  return new Promise((resolve) => {
    // FIX: qui si usava `backendPort`, variabile mai dichiarata -> ReferenceError silenziosa:
    // il tracker non veniva mai iniettato e l'evento di chiusura non arrivava mai al backend.
    const backendPort = backendInfo && backendInfo.port ? backendInfo.port : 0;
    const backendToken = (backendInfo && backendInfo.token) || BACKEND_TOKEN;
    if (!backendPort) {
      console.log('[SCENA-MangaDbg] backend non pronto: porta sconosciuta per ' + method + ' ' + apiPath);
      return resolve(null);
    }
    const payload = bodyObj ? Buffer.from(JSON.stringify(bodyObj), 'utf-8') : null;
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port: backendPort,
        path: apiPath,
        method,
        headers: {
          'X-Scena-Token': backendToken,
          ...(payload ? { 'Content-Type': 'application/json', 'Content-Length': payload.length } : {}),
        },
        timeout: 6000,
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          try {
            resolve(JSON.parse(Buffer.concat(chunks).toString('utf-8')));
          } catch (_) {
            resolve(null);
          }
        });
      }
    );
    req.on('error', () => resolve(null));
    req.on('timeout', () => {
      try { req.destroy(); } catch (_) { }
      resolve(null);
    });
    if (payload) req.write(payload);
    req.end();
  });
}

async function injectMangaTrackerForCurrentPage() {
  if (!mangaView) return;
  const wc = mangaView.webContents;
  if (!wc || wc.isDestroyed()) return;
  const curUrl = wc.getURL() || '';
  if (!curUrl.startsWith('http://') && !curUrl.startsWith('https://')) return;
  try {
    const host = new URL(curUrl).hostname.toLowerCase();
    if (mangaAllowedHosts.size > 0 && !isHostInSet(host, mangaAllowedHosts)) return;
  } catch (_) {
    return;
  }
  const resp = await fetchBackendJsonLocal('GET', `/api/v1/manga/tracker-script?url=${encodeURIComponent(curUrl)}`);
  console.log('[SCENA-MangaDbg] tracker-script url=' + curUrl + ' ok=' + Boolean(resp && resp.ok) + ' len=' + ((resp && resp.script && resp.script.length) || 0));
  if (resp && resp.ok && typeof resp.script === 'string' && resp.script.length > 0) {
    try {
      await wc.executeJavaScript(resp.script, true);
      console.log('[SCENA-MangaDbg] tracker iniettato su ' + curUrl);
    } catch (e) {
      console.log('[SCENA-MangaDbg] errore executeJavaScript: ' + (e && e.message ? e.message : e));
    }
  }
}

function ensureMangaView() {
  if (!mainWindow || mainWindow.isDestroyed()) return null;
  if (!mangaWinHooked) {
    mangaWinHooked = true;
    mainWindow.on('resize', () => {
      if (mangaFullscreen) applyMangaFullscreenBounds();
    });
    mainWindow.on('enter-full-screen', () => {
      if (mangaView && mangaViewAttached && !mangaFullscreen) {
        setMangaFullscreen(true, { fromWindowEvent: true });
      } else if (mangaFullscreen) {
        applyMangaFullscreenBounds();
      }
    });
    mainWindow.on('enter-html-full-screen', () => {
      if (mangaView && mangaViewAttached && !mangaFullscreen) {
        setMangaFullscreen(true, { fromWindowEvent: true });
      } else if (mangaFullscreen) {
        applyMangaFullscreenBounds();
      }
    });
    mainWindow.on('leave-full-screen', () => {
      if (mangaFullscreen) setMangaFullscreen(false, { fromWindowEvent: true });
    });
    mainWindow.on('leave-html-full-screen', () => {
      if (mangaFullscreen) setMangaFullscreen(false, { fromWindowEvent: true });
    });
  }
  const mangaSess = session.fromPartition('persist:scena-manga');
  if (!mangaSessionHooked) {
    mangaSessionHooked = true;
    try {
      mangaSess.webRequest.onBeforeRequest({ urls: ['*://*/*'] }, (details, callback) => {
        if (mangaAdblockEnabled) {
          try {
            const h = new URL(details.url).hostname.toLowerCase();
            if (isHostInSet(h, mangaAdBlockDomains)) {
              return callback({ cancel: true });
            }
          } catch (_) { }
        }
        return callback({});
      });
    } catch (_) { }
  }

  if (!mangaView) {
    mangaView = new WebContentsView({
      webPreferences: {
        partition: 'persist:scena-manga',
        preload: path.join(__dirname, 'mangaPreload.js'),
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
      },
    });
    const wc = mangaView.webContents;
    wc.setWindowOpenHandler(({ url }) => {
      // Blocca popup pubblicitari; se è sullo stesso dominio consentito, apri nella stessa vista
      try {
        const h = new URL(url).hostname.toLowerCase();
        if (isHostInSet(h, mangaAllowedHosts)) {
          wc.loadURL(url).catch(() => { });
        }
      } catch (_) { }
      return { action: 'deny' };
    });
    wc.on('did-start-loading', sendMangaStateToRenderer);
    wc.on('did-stop-loading', sendMangaStateToRenderer);
    wc.on('did-navigate', sendMangaStateToRenderer);
    wc.on('dom-ready', () => {
      sendMangaStateToRenderer();
      injectMangaTrackerForCurrentPage().catch(() => { });
      if (mangaFullscreen) syncMangaFullscreenUi();
    });
    wc.on('did-navigate-in-page', () => {
      sendMangaStateToRenderer();
      injectMangaTrackerForCurrentPage().catch(() => { });
      if (mangaFullscreen) syncMangaFullscreenUi();
    });
    wc.on('page-title-updated', sendMangaStateToRenderer);
    wc.on('did-finish-load', () => {
      sendMangaStateToRenderer();
      injectMangaTrackerForCurrentPage().catch(() => { });
      if (mangaFullscreen) syncMangaFullscreenUi();
    });
  }
  if (!mangaViewAttached) {
    try {
      mainWindow.contentView.addChildView(mangaView);
      mangaViewAttached = true;
    } catch (_) { }
  }
  return mangaView;
}

ipcMain.handle('scena:manga-open', async (_ev, opts = {}) => {
  const url = String(opts.url || '').trim();
  if (!url.startsWith('http://') && !url.startsWith('https://')) {
    return { ok: false, error: 'URL non valido' };
  }
  if (typeof opts.adblockEnabled === 'boolean') mangaAdblockEnabled = opts.adblockEnabled;
  if (Array.isArray(opts.allowedHosts) && opts.allowedHosts.length > 0) {
    mangaAllowedHosts = new Set(opts.allowedHosts.map((h) => String(h || '').toLowerCase()).filter(Boolean));
  }
  if (Array.isArray(opts.adBlockDomains) && opts.adBlockDomains.length > 0) {
    for (const d of opts.adBlockDomains) {
      const cd = String(d || '').toLowerCase().trim();
      if (cd) mangaAdBlockDomains.add(cd);
    }
  }
  const view = ensureMangaView();
  if (!view) return { ok: false, error: 'Finestra principale non pronta' };
  if (opts.bounds && typeof opts.bounds === 'object') {
    const b = opts.bounds;
    view.setBounds({
      x: Math.max(0, Math.round(Number(b.x) || 0)),
      y: Math.max(0, Math.round(Number(b.y) || 0)),
      width: Math.max(100, Math.round(Number(b.width) || 800)),
      height: Math.max(100, Math.round(Number(b.height) || 600)),
    });
  }
  try {
    await view.webContents.loadURL(url);
  } catch (_) { }
  sendMangaStateToRenderer();
  return { ok: true };
});

ipcMain.handle('scena:manga-bounds', (_ev, bounds = {}) => {
  if (!mangaView || !mangaViewAttached) return { ok: false };
  try {
    const nextB = {
      x: Math.max(0, Math.round(Number(bounds.x) || 0)),
      y: Math.max(0, Math.round(Number(bounds.y) || 0)),
      width: Math.max(0, Math.round(Number(bounds.width) || 0)),
      height: Math.max(0, Math.round(Number(bounds.height) || 0)),
    };
    if (nextB.width > 40 && nextB.height > 40) {
      mangaLastNormalBounds = nextB;
    }
    if (mangaFullscreen) {
      applyMangaFullscreenBounds();
      return { ok: true, fullscreen: true };
    }
    mangaView.setBounds(nextB);
    return { ok: true };
  } catch (_) {
    return { ok: false };
  }
});

ipcMain.handle('scena:manga-fullscreen', (_ev, enabled) => {
  return { ok: true, fullscreen: setMangaFullscreen(Boolean(enabled)) };
});

ipcMain.on('scena:manga-exit-fullscreen', (ev) => {
  if (!mangaView || ev.sender !== mangaView.webContents) return;
  setMangaFullscreen(false);
});

ipcMain.handle('scena:manga-nav', async (_ev, opts = {}) => {
  if (!mangaView) return { ok: false };
  const wc = mangaView.webContents;
  const action = String(opts.action || '');
  try {
    if (action === 'back') wc.goBack();
    else if (action === 'forward') wc.goForward();
    else if (action === 'reload') wc.reload();
    else if (action === 'load' && opts.url) await wc.loadURL(String(opts.url));
    sendMangaStateToRenderer();
    return { ok: true };
  } catch (_) {
    return { ok: false };
  }
});

ipcMain.handle('scena:manga-close', async () => {
  let closeAck = null;
  let closePayload = null;
  if (mangaView && mangaViewAttached) {
    try {
      const wc = mangaView.webContents;
      if (wc && !wc.isDestroyed()) {
        let payload = await Promise.race([
          wc.executeJavaScript("(function(){try{return window.__scenaMangaFlush ? window.__scenaMangaFlush('close') : null;}catch(e){return null;}})()", true),
          new Promise((r) => setTimeout(() => r(null), 650)),
        ]);
        if (!payload || typeof payload !== 'object' || !payload.url) {
          const fallbackUrl = wc.getURL() || '';
          const fallbackTitle = wc.getTitle() || '';
          if (fallbackUrl.startsWith('http://') || fallbackUrl.startsWith('https://')) {
            try {
              const fh = new URL(fallbackUrl).hostname.toLowerCase();
              if (mangaAllowedHosts.size === 0 || isHostInSet(fh, mangaAllowedHosts)) {
                payload = { url: fallbackUrl, title: fallbackTitle, reason: 'close' };
              }
            } catch (_) { }
          }
        }
        if (payload && typeof payload === 'object' && payload.url) {
          closePayload = { ...payload, reason: 'close' };
          console.log('[SCENA-MangaDbg] chiusura url=' + payload.url + ' img=' + payload.img_index + ' ratio=' + payload.ratio);
          closeAck = await fetchBackendJsonLocal('POST', '/api/v1/manga/event', closePayload);
          console.log('[SCENA-MangaDbg] ack chiusura: ' + JSON.stringify(closeAck ? { series_id: closeAck.series_id, highest_updated: closeAck.highest_updated, tracked: closeAck.series_tracked } : null));
          if (closeAck && closeAck.ok && mainWindow && !mainWindow.isDestroyed()) {
            mainWindow.webContents.send('scena:manga-event-ack', closeAck);
          }
        }
      }
    } catch (e) {
      console.log('[SCENA-MangaDbg] errore chiusura: ' + (e && e.message ? e.message : e));
    }
  }
  if (mangaFullscreen) {
    setMangaFullscreen(false);
  }
  if (mangaView && mangaViewAttached && mainWindow && !mainWindow.isDestroyed()) {
    try {
      mainWindow.contentView.removeChildView(mangaView);
    } catch (_) { }
    mangaViewAttached = false;
  }
  return { ok: true, ack: closeAck, payload: closePayload };
});

ipcMain.handle('scena:manga-clear-data', async () => {
  try {
    const mangaSess = session.fromPartition('persist:scena-manga');
    await mangaSess.clearStorageData();
    await mangaSess.clearCache();
    return { ok: true };
  } catch (err) {
    return { ok: false, error: err?.message || String(err) };
  }
});

ipcMain.on('scena:manga-reader-event', async (ev, payloadStr) => {
  try {
    const senderUrl = ev.sender?.getURL?.() || '';
    const senderHost = senderUrl ? new URL(senderUrl).hostname.toLowerCase() : '';
    if (mangaAllowedHosts.size > 0 && !isHostInSet(senderHost, mangaAllowedHosts)) {
      console.log('[SCENA-MangaDbg] senderHost BLOCCATO da allowlist: ' + senderHost + ' url=' + senderUrl);
      return; // Origin non in allowlist -> ignorato!
    }
    const parsed = JSON.parse(String(payloadStr || '{}'));
    if (!parsed || typeof parsed !== 'object' || !parsed.url) return;
    console.log('[SCENA-MangaDbg] evento reason=' + parsed.reason + ' url=' + parsed.url + ' img=' + parsed.img_index + ' ratio=' + parsed.ratio);
    const ack = await fetchBackendJsonLocal('POST', '/api/v1/manga/event', parsed);
    console.log('[SCENA-MangaDbg] ack event: ' + JSON.stringify(ack || {}));
    if (ack && ack.ok && mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('scena:manga-event-ack', ack);
    }
  } catch (_) { }
});

app.on('before-quit', () => {
  if (backgroundExitTimer) {
    clearTimeout(backgroundExitTimer);
    backgroundExitTimer = null;
  }
  if (releaseNotifyTimer) {
    clearTimeout(releaseNotifyTimer);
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
