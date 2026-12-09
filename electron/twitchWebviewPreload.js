const { webFrame } = require('electron');
const fs = require('node:fs');
const path = require('node:path');

try {
  const injectDir = path.join(__dirname, 'twitch-inject');
  const filterJs = fs.readFileSync(path.join(injectDir, 'manifest-filter.js'), 'utf8').replace(/^\uFEFF/, '');
  const payloadJs = fs.readFileSync(path.join(injectDir, 'worker-payload.js'), 'utf8').replace(/^\uFEFF/, '');
  const hookJs = fs.readFileSync(path.join(injectDir, 'worker-hook.js'), 'utf8').replace(/^\uFEFF/, '');

  const combinedPayload = filterJs + '\n' + payloadJs;
  const finalHook = hookJs.replace('__WORKER_PAYLOAD__', () => JSON.stringify(combinedPayload));
  webFrame.executeJavaScript(finalHook);
} catch (err) {
  console.error('[SCENA-RetoldShield] Preload error:', err);
}
