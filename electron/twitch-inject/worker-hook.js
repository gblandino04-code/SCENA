(function () {
  if (window.__scenaRetoldMainLoaded) return;
  window.__scenaRetoldMainLoaded = true;

  const PAYLOAD = __WORKER_PAYLOAD__;
  const OrigWorker = window.Worker;

  function detectChannel() {
    try {
      const qs = new URLSearchParams(window.location.search);
      const ch = qs.get('channel');
      if (ch) return ch.trim().toLowerCase();
    } catch (_) {}
    return '';
  }

  window.Worker = class ScenaRetoldWorker extends OrigWorker {
    constructor(scriptURL, options) {
      if (options && options.type === 'module') {
        super(scriptURL, options);
        return;
      }
      try {
        const rawHref = String(scriptURL);
        const targetUrl = rawHref.indexOf('blob:') === 0
          ? rawHref
          : new URL(rawHref, window.location.href).href;
        const ch = detectChannel();
        const header = 'self.__SCENA_INITIAL_CHANNEL__ = ' + JSON.stringify(ch) + ';\n';
        const wrappedCode = header + PAYLOAD + '\nimportScripts(' + JSON.stringify(targetUrl) + ');\n';
        const blobUrl = URL.createObjectURL(new Blob([wrappedCode], { type: 'text/javascript' }));
        super(blobUrl, options);
      } catch (_err) {
        super(scriptURL, options);
      }
    }
  };

  try { console.log('[SCENA-RetoldShield] Main-world Worker override installato'); } catch (_) {}

  // CSS pulito player + auto-click gate 18+
  const injectUiFixes = function () {
    try {
      const style = document.createElement('style');
      style.textContent =
        'html, body { width:100% !important; height:100% !important; background:#000 !important; overflow:hidden !important; margin:0 !important; padding:0 !important; }' +
        '[data-a-target="player-twitch-logo-button"], .tw-callout, .stream-display-ad__wrapper, .ad-banner { display:none !important; }';
      (document.head || document.documentElement).appendChild(style);
    } catch (_) {}
  };

  const clickMatureGate = function () {
    try {
      const btn = document.querySelector('[data-a-target="content-classification-gate-overlay-start-watching-button"]');
      if (btn) btn.click();
    } catch (_) {}
  };

  injectUiFixes();
  window.addEventListener('DOMContentLoaded', function () {
    injectUiFixes();
    clickMatureGate();
    if (document.body) {
      new MutationObserver(clickMatureGate).observe(document.body, { childList: true, subtree: true });
    }
  });

  // Risveglia l'overlay player SCENA in fullscreen quando muovi il mouse o tocchi lo schermo dentro la live
  (function () {
    let lastSent = 0;
    let lastX = -9999;
    let lastY = -9999;
    const notify = function (force) {
      const now = Date.now();
      if (!force && now - lastSent < 120) return;
      lastSent = now;
      try { console.debug('__SCENA_WV_ACTIVITY__'); } catch (_) {}
    };
    window.addEventListener('pointermove', function (e) {
      if (Math.abs(e.clientX - lastX) < 2 && Math.abs(e.clientY - lastY) < 2) return;
      lastX = e.clientX;
      lastY = e.clientY;
      notify(false);
    }, { capture: true, passive: true });
    window.addEventListener('mousemove', function (e) {
      if (Math.abs(e.clientX - lastX) < 2 && Math.abs(e.clientY - lastY) < 2) return;
      lastX = e.clientX;
      lastY = e.clientY;
      notify(false);
    }, { capture: true, passive: true });
    window.addEventListener('pointerdown', function () { notify(true); }, { capture: true, passive: true });
    window.addEventListener('touchstart', function () { notify(true); }, { capture: true, passive: true });
    window.addEventListener('click', function () { notify(true); }, { capture: true, passive: true });
  })();
})();
