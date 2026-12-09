(function (root) {
  const GQL_URL = 'https://gql.twitch.tv/gql';
  const CLIENT_ID = 'kimne78kx3ncx6brgo4mv6wki5h1ko';
  const AD_MARKERS = [
    'twitch-stitched-ad',
    'stitched-ad',
    'Amazon|',
    'X-TV-TWITCH-AD-',
    'twitch-ad-quartile',
    'twitch-ad-quartz',
    'amazon-adsystem',
  ];

  // Profili ordinati per tasso di pulizia reale su ingresso (frontpage 97.4%, embed 95.8%, thunderdome 95.8%, popout 95.6%)
  const SHADOW_PRIMARY_PAIR = [
    { platform: 'web', playerType: 'frontpage' },
    { platform: 'web', playerType: 'embed' },
  ];
  const SHADOW_FALLBACK_LIST = [
    { platform: 'web', playerType: 'thunderdome' },
    { platform: 'web', playerType: 'popout' },
  ];

  function createState(initialChannel) {
    return {
      channel: String(initialChannel || '').trim().toLowerCase(),
      mainVariants: [],
      shadowVariants: [],
      shadowSource: '',
      shadowOpening: null,
      shadowCooldownUntil: 0,
      lastSeq: 0,
      lastRawSeq: 0,
      adsBlocked: 0,
      shadowSwaps: 0,
      inShadow: false,
      firstMediaSeen: false,
    };
  }

  function randomHex32() {
    let out = '';
    for (let i = 0; i < 32; i++) out += Math.floor(Math.random() * 16).toString(16);
    return out;
  }

  function hasAds(text) {
    if (!text) return false;
    for (let i = 0; i < AD_MARKERS.length; i++) {
      if (text.indexOf(AD_MARKERS[i]) !== -1) return true;
    }
    return false;
  }

  function parseMasterVariants(text) {
    const lines = String(text || '').split(/\r?\n/);
    const variants = [];
    for (let i = 0; i < lines.length; i++) {
      const ln = lines[i].trim();
      if (ln.indexOf('#EXT-X-STREAM-INF:') === 0) {
        const bwMatch = ln.match(/BANDWIDTH=(\d+)/);
        const resMatch = ln.match(/RESOLUTION=(\d+x\d+)/);
        let j = i + 1;
        while (j < lines.length && lines[j].trim().indexOf('#') === 0) j++;
        const uri = (lines[j] || '').trim();
        if (uri.indexOf('http') === 0) {
          variants.push({
            bandwidth: bwMatch ? parseInt(bwMatch[1], 10) : 0,
            resolution: resMatch ? resMatch[1] : '',
            url: uri,
          });
        }
      }
    }
    variants.sort(function (a, b) { return b.bandwidth - a.bandwidth; });
    return variants;
  }

  function enforceMonotonicSeq(playlistText, state, switched, floorSeq) {
    let out = playlistText;
    const m = out.match(/#EXT-X-MEDIA-SEQUENCE:(\d+)/);
    if (m) {
      const cur = parseInt(m[1], 10);
      const targetMin = Math.max(state.lastSeq || 0, floorSeq || 0);
      let nextSeq = cur;
      if (cur < targetMin) {
        if (targetMin > (state.lastSeq || 0)) {
          nextSeq = targetMin;
        } else if (state.lastRawSeq && cur > state.lastRawSeq) {
          nextSeq = (state.lastSeq || 0) + (cur - state.lastRawSeq);
        } else {
          nextSeq = targetMin;
        }
        out = out.replace(/#EXT-X-MEDIA-SEQUENCE:\d+/, '#EXT-X-MEDIA-SEQUENCE:' + nextSeq);
      }
      state.lastSeq = Math.max(state.lastSeq || 0, nextSeq);
      state.lastRawSeq = cur;
    }
    if (switched && out.indexOf('#EXT-X-DISCONTINUITY') === -1) {
      out = out.replace(/(#EXTINF:)/, '#EXT-X-DISCONTINUITY\n$1');
    }
    return out;
  }

  function stripAdsFallback(text) {
    const lines = String(text || '').split(/\r?\n/);
    const headers = [];
    const segs = [];
    let removed = 0;
    for (let i = 0; i < lines.length; i++) {
      const ln = lines[i].trim();
      if (!ln) continue;
      if (ln.indexOf('#EXT-X-DATERANGE') === 0 && hasAds(ln)) { removed++; continue; }
      if (ln.indexOf('#EXT-X-TWITCH-PREFETCH') === 0 && hasAds(ln)) { removed++; continue; }
      if (ln.indexOf('#EXTINF:') === 0) {
        let j = i + 1;
        while (j < lines.length && lines[j].trim().indexOf('#') === 0) j++;
        const uri = (lines[j] || '').trim();
        const isAdTitle = hasAds(ln) || (/^#EXTINF:[^,]+,\s*\d+\s*$/.test(ln));
        if (isAdTitle || hasAds(uri) || uri.indexOf('/ad/') !== -1) {
          removed++;
        } else if (uri.indexOf('http') === 0) {
          segs.push([ln, uri]);
        }
        i = j;
        continue;
      }
      if (ln.indexOf('#') === 0) headers.push(ln);
    }
    if (segs.length === 0) return { text: text, removed: 0, empty: true };
    const out = headers.slice();
    for (let k = 0; k < segs.length; k++) {
      out.push(segs[k][0]);
      out.push(segs[k][1]);
    }
    return { text: out.join('\n') + '\n', removed: removed, empty: false };
  }

  async function fetchCandidateMaster(channel, prof, origFetch) {
    const query =
      'query StreamPlaybackAccessToken($login: String!, $platform: String!,$playerType: String!) {' +
      ' streamPlaybackAccessToken(channelName: $login, params: {platform: $platform, playerBackend: "mediaplayer", playerType: $playerType}) {' +
      ' value signature } }';

    const gRes = await origFetch(GQL_URL, {
      method: 'POST',
      headers: {
        'Client-ID': CLIENT_ID,
        'X-Device-Id': randomHex32(),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        query: query,
        variables: { login: channel, platform: prof.platform, playerType: prof.playerType },
      }),
    });
    if (!gRes.ok) throw new Error('GQL HTTP ' + gRes.status);
    const gJson = await gRes.json();
    const tok = gJson && gJson.data && gJson.data.streamPlaybackAccessToken;
    if (!tok || !tok.value || !tok.signature) throw new Error('Token vuoto');

    const qs = new URLSearchParams({
      allow_source: 'true',
      allow_audio_only: 'false',
      fast_bread: 'true',
      include_unavailable: 'true',
      p: String(Math.floor(100000 + Math.random() * 9000000)),
      platform: prof.platform,
      player_backend: 'mediaplayer',
      playlist_include_framerate: 'true',
      reassignments_supported: 'true',
      supported_codecs: 'h264',
      sig: tok.signature,
      token: tok.value,
    });
    const uRes = await origFetch('https://usher.ttvnw.net/api/channel/hls/' + encodeURIComponent(channel) + '.m3u8?' + qs.toString());
    if (!uRes.ok) throw new Error('Usher HTTP ' + uRes.status);
    const master = await uRes.text();
    const vars = parseMasterVariants(master);
    if (vars.length === 0) throw new Error('Master vuota');
    return { variants: vars, source: prof.platform + '/' + prof.playerType };
  }

  async function openShadowStream(channel, origFetch) {
    try {
      const winner = await Promise.any(
        SHADOW_PRIMARY_PAIR.map(function (p) { return fetchCandidateMaster(channel, p, origFetch); })
      );
      if (winner && winner.variants.length > 0) return winner;
    } catch (_) {}

    for (let i = 0; i < SHADOW_FALLBACK_LIST.length; i++) {
      try {
        const res = await fetchCandidateMaster(channel, SHADOW_FALLBACK_LIST[i], origFetch);
        if (res && res.variants.length > 0) return res;
      } catch (_) {}
    }
    return { variants: [], source: '' };
  }

  function ensureShadow(state, origFetch, force, logFn) {
    if (!state.channel) return Promise.resolve([]);
    if (!force && state.shadowVariants.length > 0) return Promise.resolve(state.shadowVariants);
    const now = Date.now();
    if (!force && now < state.shadowCooldownUntil) return Promise.resolve([]);
    if (state.shadowOpening) return state.shadowOpening;

    state.shadowOpening = openShadowStream(state.channel, origFetch)
      .then(function (res) {
        state.shadowVariants = res.variants || [];
        state.shadowSource = res.source || '';
        if (state.shadowVariants.length === 0) {
          state.shadowCooldownUntil = Date.now() + 8000;
        } else if (logFn) {
          logFn('Shadow pronto (' + state.shadowSource + ', ' + state.shadowVariants.length + ' varianti)');
        }
        return state.shadowVariants;
      })
      .catch(function () {
        state.shadowCooldownUntil = Date.now() + 8000;
        return [];
      })
      .finally(function () {
        state.shadowOpening = null;
      });
    return state.shadowOpening;
  }

  function withTimeout(promise, ms) {
    return Promise.race([
      promise,
      new Promise(function (resolve) { setTimeout(function () { resolve([]); }, ms); }),
    ]);
  }

  function pickMatchingShadowUrl(state, mainUrl) {
    if (state.shadowVariants.length === 0) return '';
    const mainVar = state.mainVariants.find(function (v) { return v.url === mainUrl; });
    if (mainVar && mainVar.resolution) {
      const exact = state.shadowVariants.find(function (v) { return v.resolution === mainVar.resolution; });
      if (exact) return exact.url;
    }
    return state.shadowVariants[0].url;
  }

  async function filterManifest(text, ctx) {
    try {
      const url = String((ctx && ctx.url) || '');
      const state = ctx.state;
      const origFetch = ctx.origFetch;
      const logFn = ctx.log;

      // 1. Master playlist Usher -> registra varianti e avvia shadow non bloccante
      if (url.indexOf('usher.ttvnw.net/api/channel/hls/') !== -1) {
        const m = url.match(/\/api\/channel\/hls\/([^.?/]+)\.m3u8/i);
        if (m && m[1]) {
          const ch = decodeURIComponent(m[1]).toLowerCase();
          if (ch !== state.channel) {
            state.channel = ch;
            state.shadowVariants = [];
            state.lastSeq = 0;
            state.inShadow = false;
            state.firstMediaSeen = false;
          }
          state.mainVariants = parseMasterVariants(text);
          ensureShadow(state, origFetch, true, logFn);
        }
        return text;
      }

      // 2. Media playlist (.m3u8 su *.ttvnw.net)
      if (url.indexOf('.ttvnw.net') === -1 || !/\.m3u8(\?|$)/i.test(url)) {
        return text;
      }

      const isFirst = !state.firstMediaSeen;
      state.firstMediaSeen = true;

      const mainSeqMatch = text.match(/#EXT-X-MEDIA-SEQUENCE:(\d+)/);
      const mainSeq = mainSeqMatch ? parseInt(mainSeqMatch[1], 10) : 0;

      // Pulita: passthrough 100% intatto (mantiene #EXT-X-TWITCH-PREFETCH e ~2s di latenza)
      if (!hasAds(text)) {
        const returning = state.inShadow;
        state.inShadow = false;
        if (returning || (mainSeq > 0 && mainSeq < state.lastSeq)) {
          return enforceMonotonicSeq(text, state, returning, mainSeq);
        }
        if (mainSeq > 0) {
          state.lastSeq = mainSeq;
          state.lastRawSeq = mainSeq;
        }
        return text;
      }

      // Ad rilevato -> usa flusso ombra (attesa limitata: 2800ms su pre-roll, 900ms su mid-roll)
      state.adsBlocked += 1;
      const waitMs = isFirst ? 2800 : 900;
      let shadowVars = await withTimeout(ensureShadow(state, origFetch, false, logFn), waitMs);
      if (!shadowVars || shadowVars.length === 0) {
        shadowVars = await withTimeout(ensureShadow(state, origFetch, true, logFn), waitMs);
      }

      const shUrl = pickMatchingShadowUrl(state, url);
      if (shUrl && origFetch) {
        try {
          const shRes = await origFetch(shUrl);
          if (shRes && shRes.ok) {
            const shText = await shRes.text();
            if (!hasAds(shText) && shText.indexOf('#EXTINF') !== -1) {
              const switched = !state.inShadow;
              state.inShadow = true;
              state.shadowSwaps += 1;
              if (logFn && (switched || state.shadowSwaps % 10 === 1)) {
                logFn('AD bloccato #' + state.adsBlocked + ' -> swap ombra (' + state.shadowSource + ')');
              }
              return enforceMonotonicSeq(shText, state, switched, mainSeq);
            }
          } else {
            state.shadowVariants = [];
          }
        } catch (_) {
          state.shadowVariants = [];
        }
      }

      // Fallback deterministico -> se vuota fail-open (mai bloccare il player)
      const stripped = stripAdsFallback(text);
      if (!stripped.empty && stripped.removed > 0) {
        if (logFn) logFn('AD rimosso via strip fallback (' + stripped.removed + ' tag/seg)');
        return stripped.text;
      }
      return text;
    } catch (_) {
      return text; // fail-open sempre
    }
  }

  root.ScenaRetoldFilter = {
    createState: createState,
    hasAds: hasAds,
    parseMasterVariants: parseMasterVariants,
    stripAdsFallback: stripAdsFallback,
    enforceMonotonicSeq: enforceMonotonicSeq,
    ensureShadow: ensureShadow,
    filterManifest: filterManifest,
  };
})(typeof self !== 'undefined' ? self : globalThis);
