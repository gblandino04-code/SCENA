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
