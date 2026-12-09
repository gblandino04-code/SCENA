const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const dir = path.join(__dirname, '..', 'electron', 'twitch-inject');
const filterJs = fs.readFileSync(path.join(dir, 'manifest-filter.js'), 'utf8');
const payloadJs = fs.readFileSync(path.join(dir, 'worker-payload.js'), 'utf8');
const hookJs = fs.readFileSync(path.join(dir, 'worker-hook.js'), 'utf8');

// 1. Verifica sintassi ESATTA del codice iniettato in main-world e nel Worker
const combinedPayload = filterJs + '\n' + payloadJs;
const finalHook = hookJs.replace('__WORKER_PAYLOAD__', () => JSON.stringify(combinedPayload));
new Function(finalHook);
new Function(combinedPayload);
console.log('OK 1/4: sintassi main-world hook e worker payload valida (0 SyntaxError)');

// 2. Carica manifest-filter e testa passthrough pulito (con #EXT-X-TWITCH-PREFETCH intatto)
new Function(filterJs)();
const F = globalThis.ScenaRetoldFilter;

(async () => {
  const cleanPlaylist = [
    '#EXTM3U',
    '#EXT-X-VERSION:3',
    '#EXT-X-MEDIA-SEQUENCE:100',
    '#EXTINF:2.000,live',
    'https://video-edge.ttvnw.net/v1/segment/100.ts',
    '#EXT-X-TWITCH-PREFETCH:https://video-edge.ttvnw.net/v1/segment/101.ts',
  ].join('\n');

  const st = F.createState('tumblurr');
  const outClean = await F.filterManifest(cleanPlaylist, {
    url: 'https://video-weaver.mil02.hls.ttvnw.net/v1/playlist/abc.m3u8',
    state: st,
    origFetch: async () => ({ ok: false }),
  });
  assert.equal(outClean, cleanPlaylist, 'La playlist pulita deve restare identica byte per byte');
  console.log('OK 2/4: passthrough pulito intatto (#EXT-X-TWITCH-PREFETCH preservato)');

  // 3. Testa playlist con PREROLL Amazon -> swap pulito su flusso ombra
  const adPlaylist = [
    '#EXTM3U',
    '#EXT-X-VERSION:3',
    '#EXT-X-MEDIA-SEQUENCE:101',
    '#EXT-X-DATERANGE:ID="stitched-ad-1",CLASS="twitch-stitched-ad",X-TV-TWITCH-AD-ROLL-TYPE="PREROLL"',
    '#EXTINF:2.000,Amazon|12345',
    'https://video-edge.ttvnw.net/v1/segment/ad1.ts',
  ].join('\n');

  st.shadowVariants = [{ bandwidth: 6000000, resolution: '1920x1080', url: 'https://shadow.ttvnw.net/clean.m3u8' }];
  st.shadowSource = 'web/frontpage';
  const outSwapped = await F.filterManifest(adPlaylist, {
    url: 'https://video-weaver.mil02.hls.ttvnw.net/v1/playlist/abc.m3u8',
    state: st,
    origFetch: async () => ({ ok: true, text: async () => cleanPlaylist }),
  });
  assert.ok(!F.hasAds(outSwapped), 'Nessun ad deve passare dopo lo swap ombra');
  assert.ok(outSwapped.includes('#EXT-X-DISCONTINUITY'), 'Discontinuity aggiunta allo switch');
  assert.ok(outSwapped.includes('#EXT-X-MEDIA-SEQUENCE:101'), 'Sequenza monotona preservata');
  console.log('OK 3/4: swap su flusso ombra (AD rimosso + discontinuity + sequenza monotona)');

  // 4. Fail-open su input corrotto
  const broken = await F.filterManifest('NON_VALIDO', { url: 'https://x.ttvnw.net/a.m3u8', state: null });
  assert.equal(broken, 'NON_VALIDO');
  console.log('OK 4/4: fail-open verificato');
})();
