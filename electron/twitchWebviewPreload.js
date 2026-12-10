const { ipcRenderer, webFrame } = require('electron');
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

let scenaAudio = { volume: 1, muted: false, ready: false };
let ignoreVideoEventsUntil = 0;

function setReactRangeValue(input, val) {
  try {
    const desc = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
    if (desc && typeof desc.set === 'function') {
      desc.set.call(input, String(val));
    } else {
      input.value = String(val);
    }
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  } catch (_) {}
}

function syncTwitchUiSlider(vol, mut) {
  try {
    const slider =
      document.querySelector('input[data-a-target="player-volume-slider"]') ||
      document.querySelector('input[type="range"][aria-label*="Volume" i]');
    if (slider) {
      const targetVal = mut ? 0 : vol;
      if (Math.abs(Number(slider.value) - targetVal) > 0.005) {
        setReactRangeValue(slider, targetVal);
      }
    }
  } catch (_) {}
}

function applyAudioFromScena() {
  if (!scenaAudio.ready) return;
  const vol = Math.max(0, Math.min(1, Number(scenaAudio.volume)));
  const mut = Boolean(scenaAudio.muted) || vol === 0;
  ignoreVideoEventsUntil = Date.now() + 250;
  try {
    document.querySelectorAll('video').forEach((v) => {
      if (Math.abs(v.volume - vol) > 0.005) v.volume = vol;
      if (v.muted !== mut) v.muted = mut;
    });
    syncTwitchUiSlider(vol, mut);
  } catch (_) {}
}

ipcRenderer.on('scena:twitch-audio', (_ev, payload) => {
  if (!payload || typeof payload !== 'object') return;
  if (typeof payload.volume === 'number' && Number.isFinite(payload.volume)) {
    scenaAudio.volume = Math.max(0, Math.min(1, payload.volume));
  }
  if (typeof payload.muted === 'boolean') {
    scenaAudio.muted = payload.muted;
  }
  scenaAudio.ready = true;
  applyAudioFromScena();
});

function reportAudioToScena(v) {
  if (!v || Date.now() < ignoreVideoEventsUntil) return;
  const vol = Math.max(0, Math.min(1, Number(v.volume)));
  const mut = Boolean(v.muted);
  scenaAudio = { volume: vol, muted: mut, ready: true };
  try {
    ipcRenderer.sendToHost('scena:twitch-audio-changed', { volume: vol, muted: mut });
  } catch (_) {}
}

window.addEventListener('DOMContentLoaded', () => {
  applyAudioFromScena();
  const obs = new MutationObserver(() => {
    if (scenaAudio.ready && Date.now() < ignoreVideoEventsUntil + 600) {
      applyAudioFromScena();
    }
  });
  obs.observe(document.documentElement, { childList: true, subtree: true });
  document.addEventListener('loadedmetadata', () => applyAudioFromScena(), true);
  document.addEventListener('playing', () => applyAudioFromScena(), true);
  document.addEventListener(
    'volumechange',
    (ev) => {
      if (ev.target && ev.target.tagName === 'VIDEO') {
        reportAudioToScena(ev.target);
      }
    },
    true
  );
});
