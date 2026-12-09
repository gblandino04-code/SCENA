(function () {
  if (self.__scenaRetoldWorkerInstalled) return;
  self.__scenaRetoldWorkerInstalled = true;

  const F = self.ScenaRetoldFilter;
  if (!F) return;

  const origFetch = self.fetch.bind(self);
  const state = F.createState(self.__SCENA_INITIAL_CHANNEL__ || '');
  const log = function (msg) {
    try { console.log('[SCENA-RetoldShield] ' + msg); } catch (_) {}
  };

  log('Worker hook attivo (canale=' + (state.channel || 'auto') + ')');

  // Pre-apre subito lo stream ombra a t=0ms appena il Worker nasce (prima ancora della 1a media playlist!)
  if (state.channel) {
    F.ensureShadow(state, origFetch, true, log);
  }

  self.fetch = async function scenaRetoldFetch(input, init) {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    const res = await origFetch(input, init);
    if (!res || !res.ok) return res;

    const isMaster = url.indexOf('usher.ttvnw.net/api/channel/hls/') !== -1;
    const isMedia = url.indexOf('.ttvnw.net') !== -1 && /\.m3u8(\?|$)/i.test(url);
    if (!isMaster && !isMedia) return res;

    const text = await res.clone().text();
    const cleaned = await F.filterManifest(text, {
      url: url,
      origFetch: origFetch,
      state: state,
      log: log,
    });

    if (cleaned === text) return res;
    return new Response(cleaned, {
      status: res.status,
      statusText: res.statusText,
      headers: res.headers,
    });
  };
})();
