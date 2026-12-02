/**
 * Verifica E2E Electron Fase 1:
 * Avvia la vera app Electron (dist/index.html + preload.js + backend Python 3.12 + youtube_service.js)
 * e verifica: sicurezza sandbox, geometria DESIGN.md (TopBar 60px, SideNav 200px/80px),
 * 3 temi (Dark/Black/Light), 5 card Home e navigazione su tutte le rotte senza errori JS.
 */

const { app, BrowserWindow, clipboard, ipcMain, nativeTheme } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const path = require('path');

const youtubeService = require('../electron/youtube_service');

const PROJECT_ROOT = path.resolve(__dirname, '..');
const BACKEND_TOKEN = crypto.randomBytes(32).toString('hex');

let pyProc = null;
let backendInfo = null;

function startBackend() {
  return new Promise((resolve, reject) => {
    pyProc = spawn('python', ['-m', 'backend.server'], {
      cwd: PROJECT_ROOT,
      env: { ...process.env, SCENA_BACKEND_TOKEN: BACKEND_TOKEN, PYTHONUNBUFFERED: '1' },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let buf = '';
    let err = '';
    const timer = setTimeout(() => reject(new Error(`Timeout backend: ${err}`)), 15000);
    pyProc.stdout.on('data', (c) => {
      buf += c.toString('utf-8');
      const nl = buf.indexOf('\n');
      if (nl >= 0) {
        clearTimeout(timer);
        const hs = JSON.parse(buf.slice(0, nl).trim());
        backendInfo = {
          ok: true,
          baseUrl: `http://${hs.host || '127.0.0.1'}:${hs.port}`,
          port: hs.port,
          token: BACKEND_TOKEN,
          python: hs.python,
        };
        resolve(backendInfo);
      }
    });
    pyProc.stderr.on('data', (c) => (err += c.toString('utf-8')));
  });
}

function stopBackend() {
  if (pyProc && !pyProc.killed) {
    try { pyProc.kill(); } catch (_) {}
  }
}

app.whenReady().then(async () => {
  const consoleErrors = [];
  const pageErrors = [];
  try {
    await startBackend();

    ipcMain.handle('scena:get-backend-info', async () => backendInfo);
    ipcMain.handle('scena:yt-home', async () => youtubeService.getHome());
    ipcMain.handle('scena:yt-search', async (_e, q) => youtubeService.search(q));
    ipcMain.handle('scena:yt-stream', async (_e, id) => youtubeService.getVideoStream(id));
    ipcMain.handle('scena:copy-text', (_e, t) => { clipboard.writeText(String(t || '')); return true; });
    ipcMain.handle('scena:set-theme', (_e, t) => { nativeTheme.themeSource = t === 'light' ? 'light' : 'dark'; return true; });

    const win = new BrowserWindow({
      width: 1280,
      height: 820,
      show: false,
      paintWhenInitiallyHidden: true,
      webPreferences: {
        preload: path.join(PROJECT_ROOT, 'electron', 'preload.js'),
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        offscreen: true,
        backgroundThrottling: false,
      },
    });

    win.webContents.on('console-message', (_ev, level, msg) => {
      if (level >= 3) consoleErrors.push(msg);
    });
    win.webContents.on('render-process-gone', (_ev, details) => {
      pageErrors.push(`render-process-gone: ${details.reason}`);
    });

    await win.loadFile(path.join(PROJECT_ROOT, 'dist', 'index.html'));

    const result = await win.webContents.executeJavaScript(`(async () => {
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      // Attendi scomparsa startup screen e montaggio AppShell
      for (let i = 0; i < 40; i++) {
        if (document.querySelector('header') && document.querySelector('nav')) break;
        await sleep(150);
      }

      const security = {
        nodeIntegrationDisabled: typeof window.require === 'undefined' && typeof process === 'undefined',
        contextIsolationEnabled: typeof window.scena === 'object' && window.scena !== null,
      };

      const headerRect = document.querySelector('header').getBoundingClientRect();
      const navEl = document.querySelector('nav');
      const expandedWidth = Math.round(navEl.getBoundingClientRect().width);

      // Toggle sidebar compact
      const hamburger = document.querySelector('header button[aria-expanded]');
      const navClassBefore = navEl.className;
      hamburger.click();
      await sleep(350);
      const ariaExpandedAfterToggle = hamburger.getAttribute('aria-expanded');
      const navClassAfter = navEl.className;
      const computedWidthAfter = getComputedStyle(navEl).width;
      const compactWidth = Math.round(navEl.getBoundingClientRect().width);
      hamburger.click();
      await sleep(350);

      // Verifica 5 card sorgente in Home
      const homeCards = Array.from(document.querySelectorAll('main button')).map((b) => b.textContent.trim());

      // Verifica 3 temi e colori computed
      const themeRadios = Array.from(document.querySelectorAll('header [role="radio"]'));
      const themesChecked = {};
      for (const label of ['Chiaro', 'Nero', 'Scuro']) {
        const btn = themeRadios.find((b) => b.textContent.trim() === label);
        btn.click();
        await sleep(80);
        themesChecked[label] = {
          htmlClass: document.documentElement.className,
          bgColor: getComputedStyle(document.body).backgroundColor,
        };
      }

      // Verifica navigazione su tutte le rotte principali
      const routes = ['#/youtube', '#/twitch', '#/sport', '#/anime', '#/movies-tv', '#/bookmarks', '#/watch-party', '#/settings', '#/'];
      const visited = [];
      for (const r of routes) {
        window.location.hash = r;
        await sleep(180);
        const h1 = document.querySelector('main h1')?.textContent?.trim() || '';
        visited.push({ route: r, h1 });
      }

      return {
        security,
        topBarHeight: Math.round(headerRect.height),
        sideNavExpandedWidth: expandedWidth,
        sideNavCompactWidth: compactWidth,
        ariaExpandedAfterToggle,
        navClassBefore,
        navClassAfter,
        computedWidthAfter,
        homeCardCount: homeCards.length,
        themesChecked,
        visited,
      };
    })()`, true);

    const ok =
      result.security.nodeIntegrationDisabled &&
      result.security.contextIsolationEnabled &&
      result.topBarHeight === 60 &&
      result.sideNavExpandedWidth === 200 &&
      result.sideNavCompactWidth === 80 &&
      result.homeCardCount === 5 &&
      result.themesChecked.Chiaro.bgColor === 'rgb(241, 241, 241)' &&
      result.themesChecked.Nero.bgColor === 'rgb(0, 0, 0)' &&
      result.themesChecked.Scuro.bgColor === 'rgb(33, 33, 33)' &&
      consoleErrors.length === 0 &&
      pageErrors.length === 0;

    console.log(JSON.stringify({ ok, result, consoleErrors, pageErrors }, null, 2));
    stopBackend();
    app.exit(ok ? 0 : 1);
  } catch (err) {
    console.error('E2E_FATAL:', err);
    stopBackend();
    app.exit(1);
  }
});
