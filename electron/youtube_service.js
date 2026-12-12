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
const crypto = require('crypto');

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

const HOME_DISCOVERY_POOLS = {
  IT: [
    ['documentari italia', 'tecnologia recensioni italia'],
    ['gaming gameplay italia', 'scienza curiosità italia'],
    ['cinema serie tv recensioni italia', 'podcast interviste italia'],
    ['sport calcio highlights italia', 'motori auto italia'],
    ['musica nuova italia', 'intrattenimento comedy italia'],
    ['informatica programmazione ai italia', 'viaggi vlog cucina italia'],
    ['storia geopolitica italia', 'esports tornei italia'],
    ['anime manga recensioni italia', 'misteri crime italia'],
  ],
  US: [
    ['science documentary', 'tech reviews'],
    ['gaming highlights', 'movie video essay'],
    ['interesting podcasts', 'space astronomy'],
    ['sports highlights', 'new music videos'],
    ['coding programming ai', 'travel food vlog'],
    ['history documentary', 'comedy sketches'],
  ],
  GB: [
    ['science documentary uk', 'tech reviews uk'],
    ['gaming uk', 'football highlights uk'],
    ['cinema video essay', 'interesting podcasts uk'],
  ],
  DE: [
    ['dokumentation deutsch', 'technik tests deutsch'],
    ['gaming deutsch', 'wissenschaft deutsch'],
    ['podcast deutsch', 'kino kritik deutsch'],
  ],
  FR: [
    ['documentaire france', 'tech tests france'],
    ['gaming france', 'science vulgarisation france'],
    ['podcast france', 'cinéma critique france'],
  ],
  ES: [
    ['documentales español', 'tecnología reviews español'],
    ['gaming español', 'ciencia curiosidades español'],
    ['podcast español', 'cine reseñas español'],
  ],
  JP: [
    ['科学 ドキュメンタリー', 'ガジェット レビュー'],
    ['ゲーム実況 人気', '音楽 最新'],
  ],
};

function getRegionProfile(regionCode) {
  const reg = String(regionCode || 'IT').trim().toUpperCase() || 'IT';
  return {
    region: reg,
    ...(REGION_PROFILES[reg] || REGION_PROFILES.US),
    discoveryPool: HOME_DISCOVERY_POOLS[reg] || HOME_DISCOVERY_POOLS.US,
  };
}

let pendingAuthFlow = null;

let ytBrowsePromise = null;
let ytBrowseKey = '';
let ytBrowseCreatedAt = 0;
let ytAnonBrowsePromise = null;
let ytAnonBrowseKey = '';
let ytAnonBrowseCreatedAt = 0;
let ytPlayerPromise = null;
let ytPlayerKey = '';
let ytPlayerCreatedAt = 0;
let ytFastStreamPromise = null;
let ytFastStreamKey = '';
let ytFastStreamCreatedAt = 0;
let ytOAuthPromise = null;
let ytOAuthKey = '';
let ytOAuthCreatedAt = 0;
const YT_INSTANCE_TTL_MS = 35 * 60 * 1000;
const subFeedCache = new Map();
const rssSubCache = new Map();
const nativeSubsCache = new Map();
let accountIdentityRefreshed = false;
let accountIdentityPromise = null;
const MAX_DIAG_LOGS = 100;
const diagLogs = [];

function sanitizeYouTubeDiagnosticText(raw) {
  let s = String(raw || '');
  if (!s) return '';
  s = s.replace(/(Bearer\s+)[A-Za-z0-9._\-~+/]+=*/gi, '$1<REDACTED>');
  s = s.replace(/(SAPISID(?:1P|3P)?HASH\s+)[0-9A-Za-z_]+/gi, '$1<REDACTED>');
  s = s.replace(/\b(ya29\.[A-Za-z0-9._-]+|1\/\/[A-Za-z0-9._-]+)\b/gi, '<REDACTED_TOKEN>');
  s = s.replace(
    /\b(SID|HSID|SSID|APISID|SAPISID|LOGIN_INFO|__Secure-[0-9A-Za-z_-]+)\s*=\s*[^;\s"']+/gi,
    '$1=<REDACTED>'
  );
  s = s.replace(/("(?:access_token|refresh_token|cookie)"\s*:\s*")[^"]+(")/gi, '$1<REDACTED>$2');
  s = s.replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, '<EMAIL_REDACTED>');
  return s.slice(0, 400);
}

function diag(step, info = {}) {
  try {
    const parts = [String(step || 'yt')];
    if (info && typeof info === 'object') {
      if (info.status !== undefined && info.status !== '') parts.push(`status=${String(info.status)}`);
      if (info.count !== undefined && info.count !== null) parts.push(`count=${Number(info.count)}`);
      if (info.reason !== undefined && info.reason !== '') parts.push(`reason=${String(info.reason)}`);
    }
    const clean = sanitizeYouTubeDiagnosticText(parts.join(' '));
    if (!clean) return;
    const d = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    const ts = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
    diagLogs.push(`[${ts}] ${clean}`);
    if (diagLogs.length > MAX_DIAG_LOGS) {
      diagLogs.splice(0, diagLogs.length - MAX_DIAG_LOGS);
    }
  } catch (_) {}
}

function getDiagnosticLogs() {
  return { ok: true, logs: [...diagLogs] };
}

function clearDiagnosticLogs() {
  diagLogs.length = 0;
  return { ok: true, logs: [] };
}

function responseIndicatesLoggedOut(rawData) {
  if (!rawData || typeof rawData !== 'object') return false;
  const tracking = rawData?.responseContext?.serviceTrackingParams;
  if (Array.isArray(tracking)) {
    for (const svc of tracking) {
      const params = Array.isArray(svc?.params) ? svc.params : [];
      for (const p of params) {
        if (String(p?.key || '') === 'logged_in' && String(p?.value ?? '') === '0') {
          return true;
        }
      }
    }
  }
  return false;
}

function isHttpAuthError(err) {
  const st = Number(err?.status || err?.statusCode || 0);
  if (st === 401 || st === 403) return true;
  const msg = String(err?.message || '');
  return /\bstatus\s*(401|403)\b/i.test(msg) || /\b(UNAUTHENTICATED|PERMISSION_DENIED)\b/i.test(msg);
}

let browserHomeSessionCache = {
  cookieHash: '',
  apiKey: '',
  context: null,
  visitorData: '',
  ts: 0,
};

function resetInnertube() {
  ytBrowsePromise = null;
  ytBrowseCreatedAt = 0;
  ytAnonBrowsePromise = null;
  ytAnonBrowseCreatedAt = 0;
  ytPlayerPromise = null;
  ytPlayerCreatedAt = 0;
  ytFastStreamPromise = null;
  ytFastStreamCreatedAt = 0;
  ytOAuthPromise = null;
  ytOAuthCreatedAt = 0;
  nativeSubsCache.clear();
  rssSubCache.clear();
  accountIdentityRefreshed = false;
  accountIdentityPromise = null;
  if (typeof browserHomeSessionCache === 'object' && browserHomeSessionCache) {
    browserHomeSessionCache.ts = 0;
    browserHomeSessionCache.context = null;
  }
}

function hasCookieAuth(store) {
  return Boolean(store?.auth?.cookie && String(store.auth.cookie).trim());
}

function hasOAuthAuth(store) {
  return Boolean(store?.auth?.credentials?.access_token);
}

function isUserAuthenticated(store) {
  return hasCookieAuth(store) || hasOAuthAuth(store);
}

/**
 * Fetch resiliente per youtubei.js v13:
 * normalizza sempre Request undici -> globalThis.fetch con timeout e fallback electron.net.fetch.
 */
async function scenaFetch(input, init) {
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
  const setHdr = (k, v) => {
    const low = String(k || '').toLowerCase();
    for (const existing of Object.keys(hdrs)) {
      if (existing.toLowerCase() === low && existing !== k) {
        delete hdrs[existing];
      }
    }
    hdrs[k] = v;
  };
  const collectHeaders = (rawHeaders) => {
    if (!rawHeaders) return;
    if (typeof rawHeaders.forEach === 'function') {
      rawHeaders.forEach((v, k) => setHdr(k, v));
    } else if (Array.isArray(rawHeaders)) {
      for (const [k, v] of rawHeaders) setHdr(k, v);
    } else if (typeof rawHeaders === 'object') {
      for (const [k, v] of Object.entries(rawHeaders)) setHdr(k, v);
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


function extractCookieValue(cookieStr, name) {
  const escaped = String(name || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const rx = new RegExp('(?:^|;\\s*)' + escaped + '=([^;]+)');
  const m = String(cookieStr || '').match(rx);
  return m && m[1] ? m[1].trim() : '';
}

function buildYouTubeCookieAuthHeaders(cookieStr, origin = 'https://www.youtube.com') {
  const cookie = String(cookieStr || '').trim();
  if (!cookie) return {};
  const ts = Math.floor(Date.now() / 1000);
  const hashPart = (scheme, val) => {
    if (!val) return '';
    const digest = crypto.createHash('sha1').update(`${ts} ${val} ${origin}`).digest('hex');
    return `${scheme} ${ts}_${digest}`;
  };
  const sapisid = extractCookieValue(cookie, 'SAPISID') || extractCookieValue(cookie, '__Secure-3PAPISID');
  const p1 = extractCookieValue(cookie, '__Secure-1PAPISID');
  const p3 = extractCookieValue(cookie, '__Secure-3PAPISID') || sapisid;
  const authParts = [
    hashPart('SAPISIDHASH', sapisid),
    hashPart('SAPISID1PHASH', p1),
    hashPart('SAPISID3PHASH', p3),
  ].filter(Boolean);

  return {
    Cookie: cookie,
    Origin: origin,
    'X-Origin': origin,
    Referer: `${origin}/`,
    'X-Goog-AuthUser': '0',
    'X-Youtube-Bootstrap-Logged-In': 'true',
    ...(authParts.length > 0 ? { Authorization: authParts.join(' ') } : {}),
  };
}

async function executeAuthenticatedYouTubePost(yt, endpoint, payload, store) {
  try {
    return await yt.actions.execute(endpoint, payload);
  } catch (primaryErr) {
    const cookieStr = hasCookieAuth(store) ? String(store.auth.cookie).trim() : '';
    if (!cookieStr) throw primaryErr;

    const cleanEp = String(endpoint || '').startsWith('/') ? endpoint : `/${endpoint}`;
    const apiKey = String(yt?.session?.key || '').trim();
    const qs = apiKey ? `key=${encodeURIComponent(apiKey)}&prettyPrint=false` : 'prettyPrint=false';
    const url = `https://www.youtube.com/youtubei/v1${cleanEp}?${qs}`;
    const baseCtx = yt?.session?.context || {
      client: {
        clientName: 'WEB',
        clientVersion: '2.20251201.00.00',
        hl: store?.settings?.lang || 'it',
        gl: store?.settings?.region || 'IT',
      },
    };
    const authHdrs = buildYouTubeCookieAuthHeaders(cookieStr, 'https://www.youtube.com');
    const visitorData = yt?.session?.context?.client?.visitorData;
    const reqHeaders = {
      'Content-Type': 'application/json',
      'User-Agent':
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36',
      'X-YouTube-Client-Name': '1',
      'X-YouTube-Client-Version': String(baseCtx?.client?.clientVersion || '2.20251201.00.00'),
      ...(visitorData ? { 'X-Goog-Visitor-Id': String(visitorData) } : {}),
      ...authHdrs,
    };

    const res = await scenaFetch(url, {
      method: 'POST',
      headers: reqHeaders,
      body: JSON.stringify({ context: baseCtx, ...payload }),
    });
    if (!res.ok) {
      let detail = '';
      try {
        const errJson = await res.json();
        detail = errJson?.error?.message || '';
      } catch (_) {}
      const err = new Error(
        `Request to ${url} failed with status ${res.status}${detail ? ` (${detail})` : ''}`
      );
      err.status = res.status;
      throw err;
    }
    const data = await res.json();
    return { data };
  }
}

function loadStore() {
  const base = {
    subscriptions: [],
    account_subscriptions: [],
    playlists: [{ id: 'watch-later', name: 'Guarda più tardi', videos: [], created_at: Date.now() }],
    history: [],
    settings: { ...DEFAULT_SETTINGS },
    auth: {
      authenticated: false,
      mode: '',
      cookie: '',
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
        base.account_subscriptions = Array.isArray(raw.account_subscriptions) ? raw.account_subscriptions : [];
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
  ytLibCache = null;
  resetInnertube();
}

async function loadYoutubeiLib() {
  if (ytLibCache) return ytLibCache;
  if (externalYtLoader) {
    ytLibCache = await externalYtLoader();
    return ytLibCache;
  }
  try {
    ytLibCache = await import('youtubei.js');
    return ytLibCache;
  } catch (localErr) {
    throw localErr;
  }
}

async function applySavedOAuth(yt) {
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
        mode: cur.auth?.cookie ? 'cookie' : 'oauth',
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
 * Client WEB per tendenze, ricerca, canali e commenti:
 * - Se l'utente ha fatto login con Cookie F12 (e forceAnon=false), passa cookie nativamente al client WEB.
 * - Se l'utente ha fatto login con Codice Dispositivo (OAuth TV), NON passa mai il token TV su WEB
 *   perché YouTube rifiuta i Bearer token TV su /browse, /search e /next di WEB!
 */
async function getInnertube({ withPlayer = false, forceAnon = false } = {}) {
  const store = loadStore();
  const profile = getRegionProfile(store.settings?.region);
  const region = profile.region;
  const lang = profile.lang || String(store.settings?.lang || 'it').trim() || 'it';
  const cookieStr = !forceAnon && hasCookieAuth(store) ? String(store.auth.cookie).trim() : '';
  const cookieHash = cookieStr ? crypto.createHash('sha1').update(cookieStr).digest('hex').slice(0, 10) : 'anon';
  const key = `${lang}:${region}:${cookieHash}`;

  const createClient = async (retrievePlayer) => {
    const mod = await loadYoutubeiLib();
    ytLibCache = mod;
    const { Innertube, Log, UniversalCache } = mod;
    if (Log && Log.Level) Log.setLevel(Log.Level.NONE);
    const baseOpts = {
      lang,
      location: region,
      enable_safety_mode: false,
      enable_session_cache: false,
      retrieve_player: Boolean(retrievePlayer),
      fetch: scenaFetch,
      cache: retrievePlayer ? new UniversalCache(false) : undefined,
      ...(cookieStr ? { cookie: cookieStr } : {}),
    };
    try {
      return await Innertube.create({
        ...baseOpts,
        generate_session_locally: false,
        retrieve_innertube_config: true,
      });
    } catch (err) {
      return await Innertube.create({
        ...baseOpts,
        generate_session_locally: true,
        retrieve_innertube_config: false,
      });
    }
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
      return getInnertube({ withPlayer: false, forceAnon });
    }
  }

  if (forceAnon) {
    const expired = ytAnonBrowseCreatedAt > 0 && Date.now() - ytAnonBrowseCreatedAt > YT_INSTANCE_TTL_MS;
    if (!ytAnonBrowsePromise || ytAnonBrowseKey !== key || expired) {
      ytAnonBrowseKey = key;
      ytAnonBrowseCreatedAt = Date.now();
      ytAnonBrowsePromise = createClient(false).catch((err) => {
        ytAnonBrowsePromise = null;
        ytAnonBrowseCreatedAt = 0;
        throw err;
      });
    }
    return ytAnonBrowsePromise;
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
 * Istanza dedicata esclusivamente al token OAuth2 TV (codice dispositivo):
 * usata solo per stream +18 (TV), feed/sync iscrizioni TV, Mi piace e cronologia.
 */
async function getOAuthInnertube() {
  const store = loadStore();
  if (!hasOAuthAuth(store)) return null;
  const profile = getRegionProfile(store.settings?.region);
  const region = profile.region;
  const lang = profile.lang || String(store.settings?.lang || 'it').trim() || 'it';
  const tokHash = crypto.createHash('sha1').update(String(store.auth.credentials.access_token)).digest('hex').slice(0, 10);
  const key = `${lang}:${region}:${tokHash}`;
  const expired = ytOAuthCreatedAt > 0 && Date.now() - ytOAuthCreatedAt > YT_INSTANCE_TTL_MS;

  if (!ytOAuthPromise || ytOAuthKey !== key || expired) {
    ytOAuthKey = key;
    ytOAuthCreatedAt = Date.now();
    ytOAuthPromise = (async () => {
      const mod = await loadYoutubeiLib();
      ytLibCache = mod;
      const { Innertube, Log, ClientType } = mod;
      if (Log && Log.Level) Log.setLevel(Log.Level.NONE);
      let yt;
      try {
        yt = await Innertube.create({
          lang,
          location: region,
          client_type: ClientType?.TV || 'TV',
          enable_safety_mode: false,
          generate_session_locally: true,
          retrieve_innertube_config: false,
          enable_session_cache: false,
          retrieve_player: false,
          fetch: scenaFetch,
        });
      } catch (_) {
        yt = await Innertube.create({
          lang,
          location: region,
          enable_safety_mode: false,
          generate_session_locally: true,
          retrieve_innertube_config: false,
          enable_session_cache: false,
          retrieve_player: false,
          fetch: scenaFetch,
        });
      }
      await applySavedOAuth(yt);
      return yt;
    })().catch((err) => {
      ytOAuthPromise = null;
      ytOAuthCreatedAt = 0;
      throw err;
    });
  }
  return ytOAuthPromise;
}

/**
 * Istanza rapida per estrazione stream (IOS / TV) senza OAuth TV mischiato su IOS.
 */
async function getFastStreamInnertube() {
  const store = loadStore();
  const profile = getRegionProfile(store.settings?.region);
  const region = profile.region;
  const lang = profile.lang || String(store.settings?.lang || 'it').trim() || 'it';
  const cookieStr = hasCookieAuth(store) ? String(store.auth.cookie).trim() : '';
  const authMode = cookieStr ? `cookie:${crypto.createHash('sha1').update(cookieStr).digest('hex').slice(0, 8)}` : 'anon';
  const key = `${lang}:${region}:${authMode}`;
  const expired = ytFastStreamCreatedAt > 0 && Date.now() - ytFastStreamCreatedAt > YT_INSTANCE_TTL_MS;
  if (!ytFastStreamPromise || ytFastStreamKey !== key || expired) {
    ytFastStreamKey = key;
    ytFastStreamCreatedAt = Date.now();
    ytFastStreamPromise = (async () => {
      const mod = await loadYoutubeiLib();
      ytLibCache = mod;
      const { Innertube, Log } = mod;
      if (Log && Log.Level) Log.setLevel(Log.Level.NONE);
      return Innertube.create({
        lang,
        location: region,
        enable_safety_mode: false,
        generate_session_locally: true,
        retrieve_innertube_config: false,
        enable_session_cache: false,
        retrieve_player: false,
        fetch: scenaFetch,
        ...(cookieStr ? { cookie: cookieStr } : {}),
      });
    })().catch((err) => {
      ytFastStreamPromise = null;
      ytFastStreamCreatedAt = 0;
      throw err;
    });
  }
  return ytFastStreamPromise;
}

function decodeHtmlEntities(str) {
  return String(str || '')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&#x([0-9a-f]+);/gi, (_, hex) => {
      const cp = parseInt(hex, 16);
      return Number.isFinite(cp) ? String.fromCodePoint(cp) : _;
    })
    .replace(/&#(\d+);/g, (_, dec) => {
      const cp = parseInt(dec, 10);
      return Number.isFinite(cp) ? String.fromCodePoint(cp) : _;
    });
}

function fixMojibake(str) {
  const s = String(str || '');
  if (!s) return '';
  if (/Ã[\x80-\xBF]|â€|ðŸ|Â[\x80-\xBF]/.test(s)) {
    try {
      const repaired = Buffer.from(s, 'latin1').toString('utf8');
      if (repaired && !repaired.includes('\uFFFD')) {
        return repaired;
      }
    } catch (_) {}
  }
  return s;
}

function cleanText(raw) {
  return decodeHtmlEntities(fixMojibake(String(raw || ''))).trim();
}

function readText(node) {
  if (!node) return '';
  if (typeof node === 'string') return cleanText(node);
  if (typeof node.content === 'string') return cleanText(node.content);
  if (node.content && typeof node.content === 'object') {
    const inner = readText(node.content);
    if (inner) return inner;
  }
  if (typeof node.toString === 'function' && node.text !== undefined) return cleanText(node.text);
  if (Array.isArray(node.runs)) return cleanText(node.runs.map((r) => r?.text || '').join(''));
  if (typeof node.simpleText === 'string') return cleanText(node.simpleText);
  if (typeof node.toString === 'function') {
    const s = node.toString();
    return s === '[object Object]' ? '' : cleanText(s);
  }
  return '';
}

async function fetchVideoOEmbed(videoId) {
  try {
    const u = `https://www.youtube.com/oembed?url=${encodeURIComponent(`https://www.youtube.com/watch?v=${videoId}`)}&format=json`;
    const res = await scenaFetch(u, { method: 'GET' });
    if (!res || !res.ok) return null;
    const data = await res.json();
    if (!data || typeof data !== 'object') return null;
    return {
      title: cleanText(data.title || ''),
      author: cleanText(data.author_name || ''),
      thumbnail_url: typeof data.thumbnail_url === 'string' ? data.thumbnail_url : '',
    };
  } catch (_) {
    return null;
  }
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
  let overlaySaysShort = false;
  const ovLists = [raw.thumbnail_overlays, raw.overlays, raw.content_image?.overlays];
  for (const ovArr of ovLists) {
    if (!Array.isArray(ovArr)) continue;
    for (const ov of ovArr) {
      const styleStr = String(ov?.style || ov?.time_status_style || '').toUpperCase();
      const txtStr = readText(ov?.text || ov?.label || '').toUpperCase();
      if (styleStr === 'SHORTS' || txtStr === 'SHORTS' || txtStr === 'SHORT') {
        overlaySaysShort = true;
        break;
      }
      if (Array.isArray(ov?.badges)) {
        for (const b of ov.badges) {
          const bt = readText(b?.text || b?.label || '').toUpperCase();
          if (bt === 'SHORTS' || bt === 'SHORT') {
            overlaySaysShort = true;
            break;
          }
        }
      }
    }
  }
  const tapUrls = [
    raw.endpoint?.metadata?.url,
    raw.on_tap?.metadata?.url,
    raw.on_tap_endpoint?.metadata?.url,
    raw.navigation_endpoint?.metadata?.url,
    raw.renderer_context?.command_context?.on_tap?.innertube_command?.commandMetadata?.webCommandMetadata?.url,
  ]
    .filter((u) => typeof u === 'string')
    .join(' ');
  const hasReelEndpoint = Boolean(
    raw.endpoint?.name === 'reelWatchEndpoint' ||
      raw.on_tap?.name === 'reelWatchEndpoint' ||
      raw.on_tap_endpoint?.name === 'reelWatchEndpoint' ||
      raw.endpoint?.metadata?.api_url?.includes?.('reel') ||
      raw.renderer_context?.command_context?.on_tap?.innertube_command?.reelWatchEndpoint
  );
  const isShort = Boolean(
    forceShort ||
      overlaySaysShort ||
      hasReelEndpoint ||
      nodeType === 'ShortsLockupView' ||
      nodeType === 'ReelItem' ||
      nodeType === 'ShortsVideo' ||
      /^shorts?$/i.test(durText) ||
      tapUrls.includes('/shorts/') ||
      (!isLive && durSec > 0 && durSec <= 62 && /#shorts?\b/i.test(title))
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

function walkFeedNodes(root, visitor, maxDepth = 8) {
  const visited = new Set();
  const walk = (node, depth, inShortsShelf) => {
    if (!node || typeof node !== 'object' || depth > maxDepth || visited.has(node)) return;
    visited.add(node);

    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth, inShortsShelf);
      return;
    }

    const nType = String(safeGet(node, 'type') || '');
    let nextShorts = Boolean(inShortsShelf);
    if (nType === 'ReelShelf' || nType === 'ShortsShelf') {
      nextShorts = true;
    } else if (nType === 'RichShelf' || nType === 'Shelf') {
      const shelfTitle = readText(safeGet(node, 'title') || safeGet(node, 'header')?.title);
      if (/\bshorts\b|video brevi/i.test(shelfTitle)) {
        nextShorts = true;
      }
    }

    try {
      visitor(node, nextShorts);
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
        walk(child, depth + 1, nextShorts || k === 'shorts');
      }
    }
  };
  walk(root, 0, false);
}

function extractVideosFromFeed(feed, fallbackAuthor = '', fallbackAuthorId = '', forceShort = false) {
  const out = [];
  const seen = new Set();

  walkFeedNodes(feed, (node, inShortsShelf) => {
    const norm = normalizeVideo(node, fallbackAuthor, fallbackAuthorId, Boolean(forceShort || inShortsShelf));
    if (norm && !seen.has(norm.id)) {
      seen.add(norm.id);
      out.push(norm);
    }
  });
  return out;
}

function extractPostsFromRawJson(rawRoot, fallbackAuthor = '', fallbackAuthorId = '', fallbackAvatar = '') {
  const out = [];
  const seen = new Set();
  const visited = new Set();

  const walk = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
    visited.add(node);
    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth + 1);
      return;
    }

    const bp = node.backstagePostRenderer || node.sharedPostRenderer;
    if (bp && typeof bp === 'object') {
      const id = String(bp.postId || '').trim();
      const text = readText(bp.contentText || bp.content);
      const author = readText(bp.authorText) || fallbackAuthor || 'Canale';
      const authorId =
        bp.authorEndpoint?.browseEndpoint?.browseId ||
        bp.authorText?.runs?.[0]?.navigationEndpoint?.browseEndpoint?.browseId ||
        fallbackAuthorId ||
        '';
      const avatar = pickThumbnail(bp.authorThumbnail, '') || fallbackAvatar || '';
      const published = readText(bp.publishedTimeText) || '';
      const likes = readText(bp.voteCount) || '';
      let imageUrl = '';
      const att = bp.backstageAttachment;
      if (att) {
        imageUrl =
          pickThumbnail(att.backstageImageRenderer?.image, '') ||
          pickThumbnail(att.postMultiImageRenderer?.images?.[0]?.backstageImageRenderer?.image, '') ||
          pickThumbnail(att.videoRenderer?.thumbnail, '') ||
          '';
      }
      if (id && (text || imageUrl) && !seen.has(id)) {
        seen.add(id);
        out.push({
          id,
          author,
          author_id: authorId,
          avatar_url: avatar,
          text,
          published_text: published,
          likes_text: likes,
          image_url: imageUrl,
        });
      }
      return;
    }

    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') walk(v, depth + 1);
    }
  };
  walk(rawRoot, 0);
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

  const walkRaw = (node, depth, inShortsShelf) => {
    if (!node || typeof node !== 'object' || depth > 24 || visited.has(node)) return;
    visited.add(node);

    if (Array.isArray(node)) {
      for (const el of node) walkRaw(el, depth + 1, inShortsShelf);
      return;
    }

    let nextShorts = Boolean(inShortsShelf);
    if (node.reelShelfRenderer) {
      nextShorts = true;
    } else if (node.richShelfRenderer) {
      const shTitle = readText(node.richShelfRenderer.title);
      if (/\bshorts\b|video brevi/i.test(shTitle)) {
        nextShorts = true;
      }
    }

    // 0) shortsLockupViewModel / reelItemRenderer (Shorts dedicati)
    const slv = node.shortsLockupViewModel;
    if (slv && typeof slv === 'object') {
      const id =
        slv.onTap?.innertubeCommand?.reelWatchEndpoint?.videoId ||
        slv.entityId?.replace?.(/^shorts-shelf-item-/, '') ||
        '';
      const title =
        readText(slv.overlayMetadata?.primaryText) ||
        readText(slv.accessibilityText) ||
        '';
      if (id && /^[A-Za-z0-9_-]{11}$/.test(id) && title && !seen.has(id)) {
        seen.add(id);
        const viewsText = readText(slv.overlayMetadata?.secondaryText) || '';
        out.push({
          source: 'youtube',
          id,
          title,
          author: fallbackAuthor,
          author_id: fallbackAuthorId || '',
          thumbnail_url: pickThumbnail(slv.thumbnail, id),
          duration_sec: 0,
          duration_text: 'SHORT',
          views_text: viewsText,
          published_text: '',
          is_live: false,
          is_short: true,
        });
      }
      return;
    }

    const ri = node.reelItemRenderer;
    if (ri && typeof ri === 'object' && typeof ri.videoId === 'string') {
      const id = ri.videoId;
      const title = readText(ri.headline);
      if (id.length >= 6 && id.length <= 20 && title && !seen.has(id)) {
        seen.add(id);
        out.push({
          source: 'youtube',
          id,
          title,
          author: fallbackAuthor,
          author_id: fallbackAuthorId || '',
          thumbnail_url: pickThumbnail(ri.thumbnail, id),
          duration_sec: 0,
          duration_text: 'SHORT',
          views_text: readText(ri.viewCountText),
          published_text: '',
          is_live: false,
          is_short: true,
        });
      }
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
        const navUrl = String(vr.navigationEndpoint?.commandMetadata?.webCommandMetadata?.url || '');
        const hasShortOverlay =
          Array.isArray(vr.thumbnailOverlays) &&
          vr.thumbnailOverlays.some((ov) => {
            const ts = ov?.thumbnailOverlayTimeStatusRenderer;
            return String(ts?.style || '').toUpperCase() === 'SHORTS' || /^shorts?$/i.test(readText(ts?.text));
          });
        const isShort = Boolean(
          forceShort ||
            nextShorts ||
            hasShortOverlay ||
            vr.navigationEndpoint?.reelWatchEndpoint ||
            navUrl.includes('/shorts/') ||
            /^shorts?$/i.test(durText)
        );
        out.push({
          source: 'youtube',
          id,
          title,
          author,
          author_id: authorId,
          thumbnail_url: pickThumbnail(vr.thumbnail, id),
          duration_sec: 0,
          duration_text: isLive ? 'LIVE' : isShort ? 'SHORT' : durText,
          views_text: viewsText,
          published_text: publishedText,
          is_live: isLive,
          is_short: isShort,
        });
      }
      return;
    }

    // 2) lockupViewModel (formato YouTube 2025/2026)
    const lv = node.lockupViewModel;
    if (lv && typeof lv === 'object' && lv.contentType !== 'LOCKUP_CONTENT_TYPE_PLAYLIST') {
      const tapCmd = lv.rendererContext?.commandContext?.onTap?.innertubeCommand;
      const id =
        (typeof lv.contentId === 'string' && !lv.contentId.startsWith('PL') && !lv.contentId.startsWith('UC') ? lv.contentId : '') ||
        tapCmd?.watchEndpoint?.videoId ||
        tapCmd?.reelWatchEndpoint?.videoId ||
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
        let badgeShort = false;
        const overlays = lv.contentImage?.thumbnailViewModel?.overlays || [];
        for (const ov of overlays) {
          for (const b of ov?.thumbnailBottomOverlayViewModel?.badges || []) {
            const bt = String(b?.thumbnailBadgeViewModel?.text || '').trim();
            if (/^shorts?$/i.test(bt)) badgeShort = true;
            if (bt && !durText) {
              durText = bt;
            }
          }
        }
        const isLive = /dal vivo|live/i.test(durText);
        const isShort = Boolean(
          forceShort ||
            nextShorts ||
            badgeShort ||
            tapCmd?.reelWatchEndpoint ||
            String(lv.contentType || '').toUpperCase().includes('SHORT') ||
            String(tapCmd?.commandMetadata?.webCommandMetadata?.url || '').includes('/shorts/')
        );
        out.push({
          source: 'youtube',
          id,
          title,
          author,
          author_id: authorId,
          thumbnail_url: pickThumbnail(lv.contentImage?.thumbnailViewModel?.image, id),
          duration_sec: 0,
          duration_text: isLive ? 'LIVE' : isShort ? 'SHORT' : durText,
          views_text: viewsText,
          published_text: publishedText,
          is_live: isLive,
          is_short: isShort,
        });
      }
      return;
    }

    // 3) tileRenderer (formato YouTube TV / OAuth FEsubscriptions)
    const tr = node.tileRenderer;
    if (tr && typeof tr === 'object') {
      const id =
        tr.onSelectCommand?.watchEndpoint?.videoId ||
        tr.onSelectCommand?.reelWatchEndpoint?.videoId ||
        (typeof tr.contentId === 'string' && /^[A-Za-z0-9_-]{11}$/.test(tr.contentId) ? tr.contentId : '') ||
        '';
      const meta = tr.metadata?.tileMetadataRenderer;
      const title = readText(meta?.title);
      if (id && id.length >= 6 && id.length <= 20 && title && !seen.has(id)) {
        seen.add(id);
        let author = fallbackAuthor;
        let viewsText = '';
        let publishedText = '';
        const lines = Array.isArray(meta?.lines) ? meta.lines : [];
        const parts = [];
        for (const ln of lines) {
          for (const item of ln?.lineRenderer?.items || []) {
            const txt = readText(item?.lineItemRenderer?.text);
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
        let durText = '';
        let badgeShort = false;
        const overlays = tr.header?.tileHeaderRenderer?.thumbnailOverlays || [];
        for (const ov of overlays) {
          const ts = ov?.thumbnailOverlayTimeStatusRenderer;
          if (String(ts?.style || '').toUpperCase() === 'SHORTS') badgeShort = true;
          const dt = readText(ts?.text);
          if (dt) {
            durText = dt;
            if (/^shorts?$/i.test(dt)) badgeShort = true;
            break;
          }
        }
        const isLive = /dal vivo|live/i.test(durText);
        const isShort = Boolean(forceShort || nextShorts || badgeShort || tr.onSelectCommand?.reelWatchEndpoint);
        out.push({
          source: 'youtube',
          id,
          title,
          author,
          author_id: fallbackAuthorId || '',
          thumbnail_url: pickThumbnail(tr.header?.tileHeaderRenderer?.thumbnail, id),
          duration_sec: 0,
          duration_text: isLive ? 'LIVE' : isShort ? 'SHORT' : durText,
          views_text: viewsText,
          published_text: publishedText,
          is_live: isLive,
          is_short: isShort,
        });
      }
      return;
    }

    for (const val of Object.values(node)) {
      if (val && typeof val === 'object') {
        walkRaw(val, depth + 1, nextShorts);
      }
    }
  };

  walkRaw(rawRoot, 0, false);
  return out;
}

function extractYtCfgFromHtml(html) {
  if (!html || typeof html !== 'string') return null;
  let idx = 0;
  while (idx >= 0) {
    idx = html.indexOf('ytcfg.set(', idx);
    if (idx < 0) break;
    const obj = extractBalancedJsonAfter(html.slice(idx, idx + 45000), 'ytcfg.set(');
    if (obj && (obj.INNERTUBE_CONTEXT || obj.INNERTUBE_API_KEY)) {
      return obj;
    }
    idx += 10;
  }
  return null;
}

async function fetchRealBrowserHomeData(cookieStr, profile) {
  if (!cookieStr) return null;
  const langHdr = profile?.lang === 'en' ? 'en-US,en;q=0.9' : `${profile?.lang || 'it'}-${profile?.region || 'IT'},${profile?.lang || 'it'};q=0.9,en;q=0.8`;
  const res = await scenaFetch('https://www.youtube.com/', {
    method: 'GET',
    headers: {
      Cookie: cookieStr,
      'User-Agent':
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36',
      'Accept-Language': langHdr,
      Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    },
  });
  if (!res) return null;
  const finalUrl = String(res.url || '');
  if (/consent\.(youtube|google)\.com/i.test(finalUrl)) {
    diag('home.consent_wall', { status: res.status || 302, reason: 'eu_consent_redirect' });
    return null;
  }
  if (!res.ok) {
    diag('home.browser_html', { status: res.status, reason: 'http_error' });
    if (res.status === 401 || res.status === 403) {
      const authErr = new Error(`HTTP ${res.status} on browser home`);
      authErr.status = res.status;
      throw authErr;
    }
    return null;
  }
  const html = await res.text();
  if (!html) return null;

  const initData =
    extractBalancedJsonAfter(html, 'var ytInitialData =') ||
    extractBalancedJsonAfter(html, 'window["ytInitialData"] =') ||
    extractBalancedJsonAfter(html, 'ytInitialData =');
  if (!initData) {
    diag('home.browser_html', { status: 200, reason: 'missing_ytInitialData' });
    return null;
  }

  const cfg = extractYtCfgFromHtml(html);
  const cHash = crypto.createHash('sha1').update(cookieStr).digest('hex').slice(0, 12);
  if (cfg) {
    browserHomeSessionCache = {
      cookieHash: cHash,
      apiKey: String(cfg.INNERTUBE_API_KEY || ''),
      context: cfg.INNERTUBE_CONTEXT || null,
      visitorData: String(cfg.VISITOR_DATA || cfg.INNERTUBE_CONTEXT?.client?.visitorData || ''),
      ts: Date.now(),
    };
  }
  return initData;
}

async function fetchRealBrowserContinuation(continuation, cookieStr, yt, store) {
  if (cookieStr) {
    const cHash = crypto.createHash('sha1').update(cookieStr).digest('hex').slice(0, 12);
    const hasFreshCfg =
      browserHomeSessionCache.cookieHash === cHash &&
      browserHomeSessionCache.context &&
      Date.now() - browserHomeSessionCache.ts < 30 * 60 * 1000;
    if (hasFreshCfg) {
      try {
        const qs = browserHomeSessionCache.apiKey
          ? `key=${encodeURIComponent(browserHomeSessionCache.apiKey)}&prettyPrint=false`
          : 'prettyPrint=false';
        const url = `https://www.youtube.com/youtubei/v1/browse?${qs}`;
        const authHdrs = buildYouTubeCookieAuthHeaders(cookieStr, 'https://www.youtube.com');
        const reqHeaders = {
          'Content-Type': 'application/json',
          'User-Agent':
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36',
          'X-YouTube-Client-Name': '1',
          'X-YouTube-Client-Version': String(browserHomeSessionCache.context?.client?.clientVersion || '2.20251201.00.00'),
          ...(browserHomeSessionCache.visitorData ? { 'X-Goog-Visitor-Id': browserHomeSessionCache.visitorData } : {}),
          ...authHdrs,
        };
        const res = await scenaFetch(url, {
          method: 'POST',
          headers: reqHeaders,
          body: JSON.stringify({ context: browserHomeSessionCache.context, continuation }),
        });
        if (res && res.ok) {
          return await res.json();
        }
        if (res && (res.status === 401 || res.status === 403)) {
          const authErr = new Error(`HTTP ${res.status} on continuation`);
          authErr.status = res.status;
          throw authErr;
        }
      } catch (err) {
        if (isHttpAuthError(err)) throw err;
        diag('home.browser_cont_cached', { status: 'error', reason: err?.message || 'cached_cont_failed' });
      }
    }
    const resp = await executeAuthenticatedYouTubePost(yt, '/browse', { continuation }, store);
    return resp?.data || resp;
  }
  const resp = await yt.actions.execute('/browse', { continuation });
  return resp?.data || resp;
}

async function getRecommendedHome(tab = 'videos', continuation = '', _retry = false, _forceAnon = false) {
  try {
    const store = loadStore();
    const profile = getRegionProfile(store.settings?.region);
    const yt = await getInnertube({ withPlayer: false, forceAnon: _forceAnon });
    const t = String(tab || 'videos').toLowerCase();
    const cont = String(continuation || '').trim();

    if (t === 'posts') {
      const pRes = await getSubscriptionsFeed('posts', false);
      return { ...pRes, continuation: '', has_more: false, feed_state: (pRes?.posts?.length || 0) > 0 ? 'ok' : 'empty' };
    }

    const pool = profile.discoveryPool || HOME_DISCOVERY_POOLS.US;

    const runDiscoveryPage = async (pageNum, mode) => {
      const idx = Math.max(0, (pageNum - 1) % pool.length);
      const queries = pool[idx] || pool[0];
      const found = [];
      for (const baseQ of queries) {
        if (found.length >= 28) break;
        const q = mode === 'shorts' ? `${baseQ} #shorts` : mode === 'live' ? `${baseQ} live` : baseQ;
        try {
          const opts = mode === 'live' ? { type: 'video', features: ['live'] } : { type: 'video' };
          const res = await yt.search(q, opts);
          let batch = extractVideosFromFeed(res, '', '', mode === 'shorts');
          if (batch.length === 0) batch = extractVideosFromRawJson(res?.page || res, '', '', mode === 'shorts');
          found.push(...batch);
        } catch (err) {
          diag('home.discovery_search', { status: 'error', reason: err?.message || 'search_failed' });
        }
      }
      if (found.length === 0 && queries[0]) {
        try {
          const m = await searchViaYouTubeMusicFallback(yt, queries[0]);
          found.push(...m);
        } catch (err) {
          diag('home.discovery_music_fallback', { status: 'error', reason: err?.message || 'music_fallback_failed' });
        }
      }
      const dedup = [];
      const seen = new Set();
      for (const v of found) {
        if (mode === 'videos' && v.is_short) continue;
        if (!seen.has(v.id)) {
          seen.add(v.id);
          dedup.push(
            mode === 'shorts'
              ? { ...v, is_short: true, duration_text: 'SHORT' }
              : mode === 'live'
                ? { ...v, is_live: true, duration_text: 'LIVE' }
                : v
          );
        }
      }
      const nextNum = pageNum + 1;
      return {
        ok: true,
        tab: mode,
        region: profile.region,
        videos: dedup.slice(0, 36),
        posts: [],
        continuation: nextNum <= 15 ? `page:${nextNum}` : '',
        has_more: nextNum <= 15,
        feed_state: 'ok',
      };
    };

    // Paginazione sintetica ("page:N") per Carica altri anonimo
    if (cont.startsWith('page:')) {
      const pageNum = Math.max(1, parseInt(cont.slice(5), 10) || 2);
      return runDiscoveryPage(pageNum, t);
    }

    const isLoggedIn = !_forceAnon && (hasCookieAuth(store) || hasOAuthAuth(store));
    const cookieStr = !_forceAnon && hasCookieAuth(store) ? String(store.auth.cookie).trim() : '';

    // Continuation reale di InnerTube / Browser Home FEwhat_to_watch
    if (cont) {
      try {
        let rawData = null;
        if (cookieStr) {
          rawData = await fetchRealBrowserContinuation(cont, cookieStr, yt, store);
        } else if (!_forceAnon && hasOAuthAuth(store)) {
          const tok = String(store.auth?.credentials?.access_token || '').trim();
          if (tok) {
            rawData = await executeDirectOAuthTvPost('/browse', { continuation: cont }, tok, profile, { throwOnError: true });
          }
          if (!rawData) {
            const oauthYt = await getOAuthInnertube();
            const resp = oauthYt
              ? await oauthYt.actions.execute('/browse', { continuation: cont })
              : await yt.actions.execute('/browse', { continuation: cont });
            rawData = resp?.data || resp;
          }
        } else {
          const resp = await yt.actions.execute('/browse', { continuation: cont });
          rawData = resp?.data || resp;
        }
        if (isLoggedIn && responseIndicatesLoggedOut(rawData)) {
          diag('home.continuation_auth', { status: 401, reason: 'logged_in=0' });
          return {
            ok: false,
            error_code: 'YOUTUBE_AUTH_EXPIRED',
            auth_required: true,
            retryable: false,
            message: 'Sessione YouTube scaduta o non valida. Ricollega il tuo account.',
          };
        }
        const vids = extractVideosFromRawJson(rawData, '', '', t === 'shorts');
        const filtered = [];
        const seen = new Set();
        for (const v of vids) {
          if (t === 'videos' && v.is_short) continue;
          if (t === 'shorts' && !v.is_short) continue;
          if (t === 'live' && !v.is_live) continue;
          if (!seen.has(v.id)) {
            seen.add(v.id);
            filtered.push(v);
          }
        }
        const nextCont = findNextContinuationToken(rawData);
        if (filtered.length > 0 || isLoggedIn) {
          return {
            ok: true,
            tab: t,
            region: profile.region,
            videos: filtered.slice(0, 48),
            posts: [],
            continuation: nextCont || (isLoggedIn ? '' : 'page:2'),
            has_more: isLoggedIn ? Boolean(nextCont) : true,
            feed_state: 'ok',
          };
        }
      } catch (err) {
        if (isLoggedIn && isHttpAuthError(err)) {
          diag('home.continuation_auth', { status: err?.status || 401, reason: err?.message || 'auth_expired' });
          return {
            ok: false,
            error_code: 'YOUTUBE_AUTH_EXPIRED',
            auth_required: true,
            retryable: false,
            message: 'Sessione YouTube scaduta o non valida. Ricollega il tuo account.',
          };
        }
        diag('home.continuation', { status: 'error', reason: err?.message || 'continuation_failed' });
      }
      if (isLoggedIn) {
        return {
          ok: true,
          tab: t,
          region: profile.region,
          videos: [],
          posts: [],
          continuation: '',
          has_more: false,
          feed_state: 'ok',
        };
      }
      return runDiscoveryPage(2, t);
    }

    // Pagina 1: vera Home di YouTube (identica al browser!) + continuation reale
    let videos = [];
    let nextCont = '';
    let gotRealPersonalizedHome = false;
    let rawPersonalizedCount = 0;
    let authExpired = false;

    // 1) Se loggato con Cookie: carica direttamente https://www.youtube.com/ (ytInitialData)
    if (cookieStr) {
      try {
        const initData = await fetchRealBrowserHomeData(cookieStr, profile);
        if (initData) {
          if (responseIndicatesLoggedOut(initData)) {
            authExpired = true;
            diag('home.browser_html', { status: 401, reason: 'logged_in=0' });
          } else {
            const webVids = extractVideosFromRawJson(initData);
            gotRealPersonalizedHome = true;
            videos = webVids;
            rawPersonalizedCount = webVids.length;
            nextCont = findNextContinuationToken(initData);
            diag('home.browser_html', { status: 'ok', count: webVids.length });
          }
        }
      } catch (err) {
        if (isHttpAuthError(err)) authExpired = true;
        diag('home.browser_html', { status: err?.status || 'error', reason: err?.message || 'browser_home_failed' });
      }
    }

    // 2) Fallback autenticato Cookie su /browse FEwhat_to_watch con tutti e 3 gli hash SAPISID
    if (!authExpired && !gotRealPersonalizedHome && cookieStr) {
      try {
        const resp = await executeAuthenticatedYouTubePost(yt, '/browse', { browseId: 'FEwhat_to_watch' }, store);
        const rawData = resp?.data || resp;
        if (responseIndicatesLoggedOut(rawData)) {
          authExpired = true;
          diag('home.cookie_browse', { status: 401, reason: 'logged_in=0' });
        } else if (rawData && typeof rawData === 'object' && (rawData.contents || rawData.responseContext)) {
          const rawVids = extractVideosFromRawJson(rawData);
          gotRealPersonalizedHome = true;
          videos = rawVids;
          rawPersonalizedCount = rawVids.length;
          nextCont = findNextContinuationToken(rawData);
          diag('home.cookie_browse', { status: 'ok', count: rawVids.length });
        }
      } catch (err) {
        if (isHttpAuthError(err)) authExpired = true;
        diag('home.cookie_browse', { status: err?.status || 'error', reason: err?.message || 'cookie_browse_failed' });
      }
    }

    // 3) Se loggato con OAuth TV (codice dispositivo): chiama direttamente InnerTube TV autenticato con Bearer token!
    if (!authExpired && !gotRealPersonalizedHome && !_forceAnon && hasOAuthAuth(store)) {
      const tok = String(store.auth?.credentials?.access_token || '').trim();
      if (tok) {
        try {
          const directHome = await executeDirectOAuthTvPost(
            '/browse',
            { browseId: 'FEwhat_to_watch' },
            tok,
            profile,
            { throwOnError: true }
          );
          if (directHome) {
            if (responseIndicatesLoggedOut(directHome)) {
              authExpired = true;
              diag('home.oauth_tv_direct', { status: 401, reason: 'logged_in=0' });
            } else if (directHome.contents || directHome.responseContext) {
              const directVids = extractVideosFromRawJson(directHome);
              gotRealPersonalizedHome = true;
              videos = directVids;
              rawPersonalizedCount = directVids.length;
              nextCont = findNextContinuationToken(directHome);
              diag('home.oauth_tv_direct', { status: 'ok', count: directVids.length });
            }
          }
        } catch (err) {
          if (isHttpAuthError(err)) authExpired = true;
          diag('home.oauth_tv_direct', { status: err?.status || 'error', reason: err?.message || 'oauth_tv_failed' });
        }
      }
    }
    if (!authExpired && !gotRealPersonalizedHome && !_forceAnon && hasOAuthAuth(store)) {
      try {
        const oauthYt = await getOAuthInnertube();
        if (oauthYt) {
          const resp = await oauthYt.actions.execute('/browse', { browseId: 'FEwhat_to_watch' });
          const rawData = resp?.data || resp;
          if (responseIndicatesLoggedOut(rawData)) {
            authExpired = true;
            diag('home.oauth_innertube', { status: 401, reason: 'logged_in=0' });
          } else {
            let rawVids = extractVideosFromRawJson(rawData);
            if (rawVids.length === 0 && ytLibCache?.Mixins?.Feed) {
              try {
                const feed = new ytLibCache.Mixins.Feed(oauthYt.actions, resp);
                rawVids = extractVideosFromFeed(feed);
              } catch (err) {
                diag('home.oauth_feed_mixin', { status: 'error', reason: err?.message || 'mixin_failed' });
              }
            }
            if (rawVids.length === 0 && typeof oauthYt.getHomeFeed === 'function') {
              try {
                const homeFeed = await oauthYt.getHomeFeed();
                rawVids = extractVideosFromFeed(homeFeed);
                if (rawVids.length === 0) rawVids = extractVideosFromRawJson(homeFeed?.page || homeFeed);
              } catch (err) {
                diag('home.oauth_getHomeFeed', { status: 'error', reason: err?.message || 'homefeed_failed' });
              }
            }
            if ((rawData && (rawData.contents || rawData.responseContext)) || rawVids.length > 0) {
              gotRealPersonalizedHome = true;
              videos = rawVids;
              rawPersonalizedCount = rawVids.length;
              nextCont = findNextContinuationToken(rawData);
              diag('home.oauth_innertube', { status: 'ok', count: rawVids.length });
            }
          }
        }
      } catch (err) {
        if (isHttpAuthError(err)) authExpired = true;
        diag('home.oauth_innertube', { status: err?.status || 'error', reason: err?.message || 'oauth_innertube_failed' });
      }
    }

    // 4) Fallback anonimo youtubei.js: CONSENTITO SOLO SE L'UTENTE NON HA UN ACCOUNT YOUTUBE LOGGATO!
    if (videos.length === 0 && !isLoggedIn) {
      try {
        const resp = await yt.actions.execute('/browse', { browseId: 'FEwhat_to_watch' });
        const rawData = resp?.data || resp;
        const rawVids = extractVideosFromRawJson(rawData);
        let feedVids = [];
        if (ytLibCache?.Mixins?.Feed) {
          try {
            const feed = new ytLibCache.Mixins.Feed(yt.actions, resp);
            feedVids = extractVideosFromFeed(feed);
          } catch (err) {
            diag('home.anon_mixin', { status: 'error', reason: err?.message || 'mixin_failed' });
          }
        }
        const feedById = new Map(feedVids.map((v) => [v.id, v]));
        const merged = rawVids.length > 0 ? rawVids : feedVids;
        for (const v of merged) {
          const fv = feedById.get(v.id);
          videos.push(
            fv
              ? {
                  ...fv,
                  ...v,
                  author: v.author || fv.author,
                  author_id: v.author_id || fv.author_id,
                  is_short: Boolean(v.is_short || fv.is_short),
                  is_live: Boolean(v.is_live || fv.is_live),
                }
              : v
          );
        }
        nextCont = findNextContinuationToken(rawData);
        diag('home.anon_browse', { status: 'ok', count: videos.length });
      } catch (err) {
        diag('home.anon_browse', { status: 'error', reason: err?.message || 'anon_browse_failed' });
      }
    }

    if (videos.length === 0 && !isLoggedIn && typeof yt.getHomeFeed === 'function') {
      try {
        const home = await yt.getHomeFeed();
        videos = extractVideosFromFeed(home);
        if (videos.length === 0) videos = extractVideosFromRawJson(home?.page || home);
        if (!nextCont) nextCont = findNextContinuationToken(home?.page || home);
        diag('home.anon_getHomeFeed', { status: 'ok', count: videos.length });
      } catch (err) {
        diag('home.anon_getHomeFeed', { status: 'error', reason: err?.message || 'anon_homefeed_failed' });
      }
    }

    const dedup = [];
    const seen = new Set();
    const appendFiltered = (list) => {
      for (const v of list) {
        if (t === 'videos' && v.is_short) continue;
        if (t === 'shorts' && !v.is_short) continue;
        if (t === 'live' && !v.is_live) continue;
        if (!seen.has(v.id)) {
          seen.add(v.id);
          dedup.push(
            t === 'shorts'
              ? { ...v, is_short: true, duration_text: 'SHORT' }
              : t === 'live'
                ? { ...v, is_live: true, duration_text: 'LIVE' }
                : v
          );
        }
      }
    };
    appendFiltered(videos);

    // Se abbiamo la vera Home personalizzata con video ma la 1a pagina ha pochi video nella tab scelta, segui 1 continuation REALE
    if (gotRealPersonalizedHome && rawPersonalizedCount > 0 && dedup.length < 16 && nextCont) {
      try {
        let moreRaw = null;
        if (cookieStr) {
          moreRaw = await fetchRealBrowserContinuation(nextCont, cookieStr, yt, store);
        } else if (!_forceAnon && hasOAuthAuth(store)) {
          const tok = String(store.auth?.credentials?.access_token || '').trim();
          if (tok) {
            moreRaw = await executeDirectOAuthTvPost('/browse', { continuation: nextCont }, tok, profile).catch(() => null);
          }
          if (!moreRaw) {
            const oauthInst = await getOAuthInnertube();
            if (oauthInst) {
              const moreResp = await oauthInst.actions.execute('/browse', { continuation: nextCont });
              moreRaw = moreResp?.data || moreResp || null;
            }
          }
        }
        if (moreRaw) {
          appendFiltered(extractVideosFromRawJson(moreRaw, '', '', t === 'shorts'));
          const c2 = findNextContinuationToken(moreRaw);
          if (c2) nextCont = c2;
        }
      } catch (err) {
        diag('home.personalized_cont_fill', { status: 'error', reason: err?.message || 'cont_fill_failed' });
      }
    }

    // Usa la discovery sintetica generica SOLO se l'utente NON è loggato con un account YouTube!
    if (!isLoggedIn && !gotRealPersonalizedHome && dedup.length < 12) {
      const disc = await runDiscoveryPage(1, t);
      for (const v of disc.videos || []) {
        if (!seen.has(v.id)) {
          seen.add(v.id);
          dedup.push(v);
        }
      }
      if (!nextCont) nextCont = 'page:2';
    }

    if (isLoggedIn && authExpired) {
      return {
        ok: false,
        error_code: 'YOUTUBE_AUTH_EXPIRED',
        auth_required: true,
        retryable: false,
        message: 'Sessione YouTube scaduta o non valida. Ricollega il tuo account.',
      };
    }

    // Se l'utente è loggato ma la Home personalizzata non è arrivata, MAI fare fallback anonimo:
    // riprova 1 volta autenticato azzerando le cache client, poi segnala errore pulito.
    if (isLoggedIn && !gotRealPersonalizedHome) {
      if (!_retry) {
        browserHomeSessionCache.cookieHash = '';
        resetInnertube();
        diag('home.auth_retry', { status: 'retry', reason: 'personalized_home_missing' });
        return getRecommendedHome(tab, continuation, true, false);
      }
      return {
        ok: false,
        error_code: 'YOUTUBE_AUTH_HOME_FAILED',
        auth_required: true,
        retryable: true,
        message: 'Impossibile caricare la Home personalizzata del tuo account YouTube. Riprova o ricollega l’account.',
      };
    }

    if (isLoggedIn && gotRealPersonalizedHome && rawPersonalizedCount === 0) {
      return {
        ok: true,
        tab: t,
        region: profile.region,
        videos: [],
        posts: [],
        continuation: '',
        has_more: false,
        feed_state: 'empty',
      };
    }

    if (!isLoggedIn && dedup.length === 0 && !_retry) {
      resetInnertube();
      return getRecommendedHome(tab, continuation, true, true);
    }

    return {
      ok: true,
      tab: t,
      region: profile.region,
      videos: dedup.slice(0, 36),
      posts: [],
      continuation: nextCont || (isLoggedIn ? '' : 'page:2'),
      has_more: isLoggedIn ? Boolean(nextCont) : true,
      feed_state: 'ok',
    };
  } catch (err) {
    const storeNow = loadStore();
    const stillLoggedIn = !_forceAnon && (hasCookieAuth(storeNow) || hasOAuthAuth(storeNow));
    diag('home.fatal', { status: err?.status || 'error', reason: err?.message || String(err) });
    if (stillLoggedIn && isHttpAuthError(err)) {
      return {
        ok: false,
        error_code: 'YOUTUBE_AUTH_EXPIRED',
        auth_required: true,
        retryable: false,
        message: 'Sessione YouTube scaduta o non valida. Ricollega il tuo account.',
      };
    }
    if (stillLoggedIn) {
      if (!_retry) {
        browserHomeSessionCache.cookieHash = '';
        resetInnertube();
        return getRecommendedHome(tab, continuation, true, false);
      }
      return {
        ok: false,
        error_code: 'YOUTUBE_AUTH_HOME_FAILED',
        auth_required: true,
        retryable: true,
        message: `Impossibile caricare la Home personalizzata del tuo account YouTube: ${err?.message || String(err)}`,
      };
    }
    if (!_forceAnon) return getRecommendedHome(tab, continuation, _retry, true);
    if (!_retry) {
      resetInnertube();
      return getRecommendedHome(tab, continuation, true, true);
    }
    return {
      ok: false,
      error_code: 'YOUTUBE_HOME_ERROR',
      message: `Impossibile caricare la Home di YouTube: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

async function getHome(tab = 'videos', _retry = false, _forceAnon = false) {
  try {
    const store = loadStore();
    const profile = getRegionProfile(store.settings?.region);
    const yt = await getInnertube({ withPlayer: false, forceAnon: _forceAnon });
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
          } catch (err) {
            diag('explore.ft_mixin', { status: 'error', reason: err?.message || 'mixin_failed' });
          }
        }
        if (found.length === 0 && resp?.data) {
          found = extractVideosFromRawJson(resp.data);
        }
        videos = [...videos, ...found];
      } catch (err) {
        diag('explore.ft_tab', { status: 'error', reason: err?.message || 'ft_tab_failed' });
      }
    }

    // 2) HomeFeed anonimo
    if (videos.length < 18) {
      try {
        const home = await yt.getHomeFeed();
        let found = extractVideosFromFeed(home);
        if (found.length === 0) found = extractVideosFromRawJson(home?.page || home);
        videos = [...videos, ...found];
      } catch (err) {
        diag('explore.homefeed', { status: 'error', reason: err?.message || 'homefeed_failed' });
      }
    }

    // 3) Fallback ricerca esplora localizzata per la regione scelta (FEtrending rimossa da YouTube nel 2025)
    if (videos.length < 12) {
      for (const q of profile.trendingQueries) {
        if (videos.length >= 24) break;
        try {
          const res = await yt.search(q, { type: 'video' });
          let found = extractVideosFromFeed(res);
          if (found.length === 0) found = extractVideosFromRawJson(res?.page || res);
          videos = [...videos, ...found];
        } catch (err) {
          diag('explore.search', { status: 'error', reason: err?.message || 'search_failed' });
        }
        if (videos.length < 12) {
          try {
            const rawSearch = await yt.actions.execute('/search', { query: q });
            if (rawSearch?.data) {
              videos = [...videos, ...extractVideosFromRawJson(rawSearch.data)];
            }
          } catch (err) {
            diag('explore.raw_search', { status: 'error', reason: err?.message || 'raw_search_failed' });
          }
        }
      }
    }

    // 4) Ultimo paracadute: ricerca YouTube Music InnerTube
    if (videos.length === 0 && profile.trendingQueries?.[0]) {
      try {
        videos = await searchViaYouTubeMusicFallback(yt, profile.trendingQueries[0]);
      } catch (err) {
        diag('explore.music_fallback', { status: 'error', reason: err?.message || 'music_fallback_failed' });
      }
    }

    const dedup = [];
    const seen = new Set();
    for (const v of videos) {
      if (v.is_short) continue;
      if (!seen.has(v.id)) {
        seen.add(v.id);
        dedup.push(v);
      }
    }
    if (dedup.length === 0 && !_forceAnon && hasCookieAuth(store)) {
      return getHome(tab, _retry, true);
    }
    if (dedup.length === 0 && !_retry) {
      resetInnertube();
      return getHome(tab, true, true);
    }
    return { ok: true, tab: 'videos', region: profile.region, videos: dedup.slice(0, 36), posts: [], feed_state: 'ok' };
  } catch (err) {
    if (!_forceAnon) {
      return getHome(tab, _retry, true);
    }
    if (!_retry) {
      resetInnertube();
      return getHome(tab, true, true);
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
        posts = extractPostsFromRawJson(tabCh?.page || tabCh, info.name, info.id, info.avatar_url);
      }
      if (posts.length === 0) {
        try {
          const comm = await tabCh.getCommunity();
          posts = extractPostsFromFeed(comm, info.name, info.id, info.avatar_url);
          if (posts.length === 0) {
            posts = extractPostsFromRawJson(comm?.page || comm, info.name, info.id, info.avatar_url);
          }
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

    if (t === 'videos') {
      videos = videos.filter((v) => !v.is_short);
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

function formatRelativeAgeIt(ageSec) {
  const s = Math.max(0, Math.floor(Number(ageSec) || 0));
  if (s < 60) return 'Adesso';
  if (s < 3600) {
    const m = Math.floor(s / 60);
    return m === 1 ? '1 minuto fa' : `${m} minuti fa`;
  }
  if (s < 86400) {
    const h = Math.floor(s / 3600);
    return h === 1 ? '1 ora fa' : `${h} ore fa`;
  }
  if (s < 604800) {
    const d = Math.floor(s / 86400);
    return d === 1 ? '1 giorno fa' : `${d} giorni fa`;
  }
  if (s < 2592000) {
    const w = Math.floor(s / 604800);
    return w === 1 ? '1 settimana fa' : `${w} settimane fa`;
  }
  if (s < 31536000) {
    const mo = Math.floor(s / 2592000);
    return mo === 1 ? '1 mese fa' : `${mo} mesi fa`;
  }
  const y = Math.floor(s / 31536000);
  return y === 1 ? '1 anno fa' : `${y} anni fa`;
}

function parseAtomFeedXml(xmlText, fallbackAuthor = '', fallbackAuthorId = '') {
  const entries = [];
  if (!xmlText || typeof xmlText !== 'string') return entries;
  const entryMatches = xmlText.match(/<entry>[\s\S]*?<\/entry>/g);
  if (!entryMatches) return entries;
  const now = Date.now();

  for (const block of entryMatches) {
    const vidMatch = block.match(/<yt:videoId>([^<]+)<\/yt:videoId>/);
    const id = vidMatch ? vidMatch[1].trim() : '';
    if (!id || id.length < 6 || id.length > 20) continue;

    const titleMatch = block.match(/<title>([\s\S]*?)<\/title>/);
    const title = cleanText(titleMatch ? titleMatch[1] : '');
    if (!title) continue;

    const chIdMatch = block.match(/<yt:channelId>([^<]+)<\/yt:channelId>/);
    const authorMatch = block.match(/<author>\s*<name>([\s\S]*?)<\/name>/);
    const pubMatch = block.match(/<published>([^<]+)<\/published>/);
    const linkMatch = block.match(/<link[^>]+href="([^"]+)"/);
    const thumbMatch = block.match(/<media:thumbnail[^>]+url="([^"]+)"/);
    const viewsMatch = block.match(/<media:statistics[^>]+views="(\d+)"/);

    const publishedMs = pubMatch ? Date.parse(pubMatch[1].trim()) : NaN;
    const hasTs = Number.isFinite(publishedMs) && publishedMs > 0;
    const ageSec = hasTs ? Math.max(0, Math.floor((now - publishedMs) / 1000)) : Number.MAX_SAFE_INTEGER;
    const linkHref = linkMatch ? linkMatch[1] : '';
    const isShort = /\/shorts\//i.test(linkHref);
    const viewsNum = viewsMatch ? Number(viewsMatch[1]) : 0;

    entries.push({
      source: 'youtube',
      id,
      title,
      author: cleanText(authorMatch ? authorMatch[1] : fallbackAuthor),
      author_id: (chIdMatch ? chIdMatch[1].trim() : '') || fallbackAuthorId || '',
      thumbnail_url: thumbMatch ? thumbMatch[1] : `https://i.ytimg.com/vi/${id}/hqdefault.jpg`,
      duration_sec: 0,
      duration_text: isShort ? 'SHORT' : '',
      views_text: viewsNum > 0 ? `${viewsNum.toLocaleString('it-IT')} vis.` : '',
      published_text: hasTs ? formatRelativeAgeIt(ageSec) : '',
      published_ms: hasTs ? publishedMs : 0,
      is_live: false,
      is_short: isShort,
    });
  }
  return entries;
}

async function fetchChannelRss(sub) {
  const cid = String(sub?.id || '').trim();
  if (!cid.startsWith('UC')) return [];
  const url = `https://www.youtube.com/feeds/videos.xml?channel_id=${encodeURIComponent(cid)}`;
  const ctrl = new AbortController();
  const tmr = setTimeout(() => ctrl.abort(), 4500);
  try {
    const res = await globalThis.fetch(url, {
      method: 'GET',
      headers: { 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)' },
      signal: ctrl.signal,
    });
    if (!res || !res.ok) return [];
    const xml = await res.text();
    return parseAtomFeedXml(xml, sub?.name || '', cid);
  } catch (_) {
    return [];
  } finally {
    clearTimeout(tmr);
  }
}

async function fetchSubscriptionsRssBundle(subs, force = false) {
  const ucSubs = (subs || []).filter((s) => typeof s?.id === 'string' && s.id.startsWith('UC'));
  if (ucSubs.length === 0) {
    return { entries: [], byId: new Map(), activeChannelIds: [] };
  }
  const cacheKey = ucSubs.map((s) => s.id).sort().join(',');
  const cached = rssSubCache.get(cacheKey);
  if (!force && cached && Date.now() - cached.ts < 180_000) {
    return cached.data;
  }

  const allEntries = [];
  const byId = new Map();
  const latestPerChannel = new Map();

  // Scansiona TUTTI i canali iscritti (anche 175+) a batch paralleli da 25 via Atom XML leggero
  for (let i = 0; i < ucSubs.length; i += 25) {
    const chunk = ucSubs.slice(i, i + 25);
    const batch = await Promise.all(chunk.map((sub) => fetchChannelRss(sub)));
    for (let k = 0; k < batch.length; k += 1) {
      const list = batch[k];
      const cid = chunk[k].id;
      for (const item of list) {
        if (!byId.has(item.id)) {
          byId.set(item.id, item);
          allEntries.push(item);
        }
        const prevTs = latestPerChannel.get(cid) || 0;
        if (item.published_ms > prevTs) {
          latestPerChannel.set(cid, item.published_ms);
        }
      }
    }
  }

  allEntries.sort((a, b) => (b.published_ms || 0) - (a.published_ms || 0));
  const activeChannelIds = [...latestPerChannel.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([cid]) => cid);

  const data = { entries: allEntries, byId, activeChannelIds };
  rssSubCache.set(cacheKey, { ts: Date.now(), data });
  return data;
}

function findNextContinuationToken(rawRoot) {
  let token = '';
  const visited = new Set();
  const walk = (node, depth) => {
    if (token || !node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
    visited.add(node);
    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth + 1);
      return;
    }
    const ct = node.continuationItemRenderer?.continuationEndpoint?.continuationCommand?.token;
    if (typeof ct === 'string' && ct) {
      token = ct;
      return;
    }
    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') walk(v, depth + 1);
    }
  };
  walk(rawRoot, 0);
  return token;
}

async function fetchNativeSubscriptionsBundle(store, force = false) {
  const mode = hasCookieAuth(store) ? 'cookie' : hasOAuthAuth(store) ? 'oauth' : '';
  if (!mode) return { videos: [], shorts: [], live: [], posts: [] };

  const cacheKey = `${mode}:${store.settings?.region || 'IT'}:${store.auth?.account_name || ''}`;
  const cached = nativeSubsCache.get(cacheKey);
  if (!force && cached && Date.now() - cached.ts < 120_000) {
    return cached.data;
  }

  const allVideos = [];
  const allPosts = [];
  const seenV = new Set();
  const seenP = new Set();

  const collectFromRawAndFeed = (rawData, parsedFeed) => {
    const rawVids = rawData ? extractVideosFromRawJson(rawData) : [];
    const feedVids = parsedFeed ? extractVideosFromFeed(parsedFeed) : [];
    // Preferisci rawVids per il rilevamento preciso di Shorts/reelWatchEndpoint, integrando eventuali campi da feedVids
    const feedById = new Map(feedVids.map((v) => [v.id, v]));
    const merged = rawVids.length > 0 ? rawVids : feedVids;
    for (const v of merged) {
      const fv = feedById.get(v.id);
      const item = fv
        ? {
            ...fv,
            ...v,
            author: v.author || fv.author,
            author_id: v.author_id || fv.author_id,
            duration_text: v.duration_text || fv.duration_text,
            views_text: v.views_text || fv.views_text,
            published_text: v.published_text || fv.published_text,
            is_short: Boolean(v.is_short || fv.is_short),
            is_live: Boolean(v.is_live || fv.is_live),
          }
        : v;
      if (!seenV.has(item.id)) {
        seenV.add(item.id);
        allVideos.push(item);
      }
    }
    for (const fv of feedVids) {
      if (!seenV.has(fv.id)) {
        seenV.add(fv.id);
        allVideos.push(fv);
      }
    }

    const rawPosts = rawData ? extractPostsFromRawJson(rawData) : [];
    const feedPosts = parsedFeed ? extractPostsFromFeed(parsedFeed) : [];
    for (const p of [...rawPosts, ...feedPosts]) {
      if (!seenP.has(p.id)) {
        seenP.add(p.id);
        allPosts.push(p);
      }
    }
  };

  try {
    const yt = mode === 'cookie' ? await getInnertube({ withPlayer: false }) : await getOAuthInnertube();
    if (yt) {
      let resp = await yt.actions.execute('/browse', { browseId: 'FEsubscriptions' });
      let parsedFeed = null;
      if (ytLibCache?.Mixins?.Feed) {
        try {
          parsedFeed = new ytLibCache.Mixins.Feed(yt.actions, resp);
        } catch (_) {}
      }
      collectFromRawAndFeed(resp?.data || resp, parsedFeed);

      // Segue 1 pagina di continuazione per avere ~60-90 elementi recenti reali su tutte le 175 iscrizioni
      const contTok = findNextContinuationToken(resp?.data || resp);
      if (contTok) {
        try {
          const resp2 = await yt.actions.execute('/browse', { continuation: contTok });
          collectFromRawAndFeed(resp2?.data || resp2, null);
        } catch (_) {}
      }
    }
  } catch (_) {}

  const videos = allVideos.filter((v) => !v.is_short);
  const shorts = allVideos.filter((v) => v.is_short).map((v) => ({ ...v, is_short: true, duration_text: 'SHORT' }));
  const live = allVideos.filter(
    (v) => !v.is_short && (v.is_live || /trasmess|streamed|in diretta|dal vivo/i.test(v.published_text || ''))
  );
  const data = { videos, shorts, live, posts: allPosts };
  nativeSubsCache.set(cacheKey, { ts: Date.now(), data });
  return data;
}

function sortVideosChronologically(items, rssById = null) {
  const now = Date.now();
  const enriched = items.map((entry, idx) => {
    const v = entry.video || entry;
    const rss = rssById ? rssById.get(v.id) : null;
    const pubMs = Number(v.published_ms || rss?.published_ms || 0);
    const hasExactMs = pubMs > 0;
    const ageSec = v.is_live
      ? -1
      : hasExactMs
        ? Math.max(0, Math.floor((now - pubMs) / 1000))
        : parsePublishedAgeSec(v.published_text, v.is_live);
    const finalVideo = {
      ...v,
      published_text: v.published_text || rss?.published_text || '',
    };
    delete finalVideo.published_ms;
    return {
      video: finalVideo,
      isLive: Boolean(v.is_live),
      ageSec,
      rankInChannel: typeof entry.rankInChannel === 'number' ? entry.rankInChannel : idx,
      origIdx: idx,
    };
  });

  enriched.sort((a, b) => {
    if (a.isLive !== b.isLive) return a.isLive ? -1 : 1;
    if (a.ageSec !== b.ageSec) return a.ageSec - b.ageSec;
    if (a.rankInChannel !== b.rankInChannel) return a.rankInChannel - b.rankInChannel;
    return a.origIdx - b.origIdx;
  });

  return enriched.map((x) => x.video);
}

async function getSubscriptionsFeed(tab = 'videos', force = false) {
  let store = loadStore();
  const t = String(tab || 'videos').toLowerCase();

  if ((store.subscriptions || []).length === 0 && isUserAuthenticated(store)) {
    try {
      await syncAccountSubscriptions();
      store = loadStore();
    } catch (_) {}
  }

  const subs = store.subscriptions || [];
  if (subs.length === 0 && !isUserAuthenticated(store)) {
    return { ok: true, tab: t, subscriptions_count: 0, videos: [], posts: [] };
  }

  const cacheKey = `${t}:${store.settings?.region || 'IT'}:${subs.length}:${store.auth?.mode || 'anon'}`;
  const cached = subFeedCache.get(cacheKey);
  if (!force && cached && Date.now() - cached.ts < 120_000) {
    return cached.data;
  }

  // Avvia in parallelo FEsubscriptions (se loggato) e RSS Atom su TUTTE le 175 iscrizioni (timestamp esatti al secondo)
  const [nativeBundle, rssBundle] = await Promise.all([
    fetchNativeSubscriptionsBundle(store, force).catch(() => ({ videos: [], shorts: [], live: [], posts: [] })),
    fetchSubscriptionsRssBundle(subs, force).catch(() => ({ entries: [], byId: new Map(), activeChannelIds: [] })),
  ]);

  // Canali ordinati per attività recente reale (invece dei primi 24 in ordine alfabetico!)
  const activeChannelSet = new Set(rssBundle.activeChannelIds || []);
  const orderedSubs = [
    ...(rssBundle.activeChannelIds || []).map((cid) => subs.find((s) => s.id === cid)).filter(Boolean),
    ...subs.filter((s) => !activeChannelSet.has(s.id)),
  ];

  // --- TAB: VIDEO (esclusivamente video lunghi/normali, ZERO Shorts, ordinati dal più recente in alto) ---
  if (t === 'videos') {
    const mergedMap = new Map();

    // Prima quelli di FEsubscriptions (hanno durata reale e stato live), escludendo qualsiasi Short (sia da InnerTube sia da RSS /shorts/)
    for (const v of nativeBundle.videos || []) {
      const rssHit = rssBundle.byId.get(v.id);
      if (v.is_short || rssHit?.is_short) continue;
      mergedMap.set(v.id, {
        ...v,
        published_text: v.published_text || rssHit?.published_text || '',
        published_ms: rssHit?.published_ms || 0,
      });
    }

    // Poi integra i video RSS non-Short di tutte le 175 iscrizioni
    for (const e of rssBundle.entries || []) {
      if (e.is_short) continue;
      if (!mergedMap.has(e.id)) {
        mergedMap.set(e.id, e);
      }
    }

    const sortedVideos = sortVideosChronologically([...mergedMap.values()], rssBundle.byId)
      .filter((v) => !v.is_short)
      .slice(0, 80);

    const payload = {
      ok: true,
      tab: t,
      subscriptions_count: subs.length || sortedVideos.length,
      videos: sortedVideos,
      posts: [],
    };
    subFeedCache.set(cacheKey, { ts: Date.now(), data: payload });
    return payload;
  }

  // --- TAB: VIDEO BREVI / SHORTS (esclusivamente Shorts, ordinati dal più recente in alto) ---
  if (t === 'shorts') {
    const mergedMap = new Map();

    // 1) Shorts da RSS di TUTTI i 175 canali (hanno timestamp esatto al secondo!)
    for (const e of rssBundle.entries || []) {
      if (!e.is_short) continue;
      mergedMap.set(e.id, { ...e, is_short: true, duration_text: 'SHORT' });
    }

    // 2) Shorts dallo scaffale di FEsubscriptions (arricchiti col timestamp RSS se presente)
    for (const v of nativeBundle.shorts || []) {
      const rssHit = rssBundle.byId.get(v.id);
      if (mergedMap.has(v.id)) {
        const cur = mergedMap.get(v.id);
        mergedMap.set(v.id, {
          ...cur,
          views_text: v.views_text || cur.views_text,
          author: v.author || cur.author,
          author_id: v.author_id || cur.author_id,
          is_short: true,
          duration_text: 'SHORT',
        });
      } else {
        mergedMap.set(v.id, {
          ...v,
          published_text: v.published_text || rssHit?.published_text || '',
          published_ms: rssHit?.published_ms || 0,
          is_short: true,
          duration_text: 'SHORT',
        });
      }
    }

    // 3) Solo se pochissimi Shorts trovati, integra dai canali più attivi (max 3 per canale, interlacciati)
    const fallbackEntries = [];
    if (mergedMap.size < 16 && orderedSubs.length > 0) {
      const sampleSubs = orderedSubs.slice(0, 18);
      for (let i = 0; i < sampleSubs.length; i += 6) {
        const chunk = sampleSubs.slice(i, i + 6);
        const results = await Promise.all(
          chunk.map((sub) => getChannel(sub.id, 'shorts').catch(() => ({ ok: false, videos: [] })))
        );
        for (const r of results) {
          if (!r?.ok) continue;
          (r.videos || []).slice(0, 3).forEach((v, idx) => {
            if (!mergedMap.has(v.id)) {
              const rssHit = rssBundle.byId.get(v.id);
              const item = {
                ...v,
                published_text: v.published_text || rssHit?.published_text || '',
                published_ms: rssHit?.published_ms || 0,
                is_short: true,
                duration_text: 'SHORT',
              };
              mergedMap.set(v.id, item);
              fallbackEntries.push({ video: item, rankInChannel: idx });
            }
          });
        }
      }
    }

    const combinedEntries = [];
    const fallbackIds = new Set(fallbackEntries.map((x) => x.video.id));
    for (const v of mergedMap.values()) {
      if (!fallbackIds.has(v.id)) {
        combinedEntries.push({ video: v, rankInChannel: 0 });
      }
    }
    combinedEntries.push(...fallbackEntries);

    const sortedShorts = sortVideosChronologically(combinedEntries, rssBundle.byId)
      .map((v) => ({ ...v, is_short: true, duration_text: 'SHORT' }))
      .slice(0, 80);

    const payload = {
      ok: true,
      tab: t,
      subscriptions_count: subs.length,
      videos: sortedShorts,
      posts: [],
    };
    subFeedCache.set(cacheKey, { ts: Date.now(), data: payload });
    return payload;
  }

  // --- TAB: DAL VIVO (prima chi è LIVE ora, poi le dirette passate più recenti in ordine cronologico) ---
  if (t === 'live') {
    const liveEntries = [];
    const seenV = new Set();

    for (const v of nativeBundle.live || []) {
      if (v.is_short || seenV.has(v.id)) continue;
      seenV.add(v.id);
      const rssHit = rssBundle.byId.get(v.id);
      liveEntries.push({
        video: {
          ...v,
          published_text: v.published_text || rssHit?.published_text || '',
          published_ms: rssHit?.published_ms || 0,
        },
        rankInChannel: 0,
      });
    }

    // Interroga i canali più attivi (fino a 30, a batch paralleli da 10) per trovare sia live attive che recenti VOD live
    const liveCandidates = orderedSubs.slice(0, 30);
    for (let i = 0; i < liveCandidates.length; i += 10) {
      const chunk = liveCandidates.slice(i, i + 10);
      const results = await Promise.all(
        chunk.map((sub) => getChannel(sub.id, 'live').catch(() => ({ ok: false, videos: [] })))
      );
      for (const r of results) {
        if (!r?.ok) continue;
        (r.videos || [])
          .filter((v) => !v.is_short)
          .slice(0, 4)
          .forEach((v, idx) => {
            if (!seenV.has(v.id)) {
              seenV.add(v.id);
              const rssHit = rssBundle.byId.get(v.id);
              liveEntries.push({
                video: {
                  ...v,
                  published_text: v.published_text || rssHit?.published_text || '',
                  published_ms: rssHit?.published_ms || 0,
                },
                rankInChannel: idx,
              });
            }
          });
      }
    }

    const sortedLive = sortVideosChronologically(liveEntries, rssBundle.byId).slice(0, 80);
    const payload = {
      ok: true,
      tab: t,
      subscriptions_count: subs.length,
      videos: sortedLive,
      posts: [],
    };
    subFeedCache.set(cacheKey, { ts: Date.now(), data: payload });
    return payload;
  }

  // --- TAB: POST (Community posts dai canali più attivi, rigorosamente dal più recente in alto) ---
  const allPosts = [];
  const seenP = new Set();

  for (const p of nativeBundle.posts || []) {
    if (!seenP.has(p.id)) {
      seenP.add(p.id);
      allPosts.push({
        post: p,
        ageSec: parsePublishedAgeSec(p.published_text, false),
        rankInChannel: 0,
      });
    }
  }

  const postCandidates = orderedSubs.slice(0, 36);
  for (let i = 0; i < postCandidates.length; i += 12) {
    const chunk = postCandidates.slice(i, i + 12);
    const results = await Promise.all(
      chunk.map((sub) => getChannel(sub.id, 'posts').catch(() => ({ ok: false, posts: [] })))
    );
    for (const r of results) {
      if (!r?.ok) continue;
      (r.posts || []).slice(0, 4).forEach((p, idx) => {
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

  allPosts.sort((a, b) => {
    if (a.ageSec !== b.ageSec) return a.ageSec - b.ageSec;
    return a.rankInChannel - b.rankInChannel;
  });

  const payload = {
    ok: true,
    tab: t,
    subscriptions_count: subs.length,
    videos: [],
    posts: allPosts.map((x) => x.post).slice(0, 60),
  };
  subFeedCache.set(cacheKey, { ts: Date.now(), data: payload });
  return payload;
}

// --- Gestione FreeTube Store (Iscrizioni, Playlist, Cronologia, Impostazioni, Importazione FreeTube) ---

const IDENTITY_SCHEMA_VERSION = 3;

async function ensureFreshAccountIdentity(force = false) {
  const store = loadStore();
  if (!isUserAuthenticated(store)) return;
  const needsUpgrade = Number(store.auth?.identity_version || 0) < IDENTITY_SCHEMA_VERSION;
  if (!force && !needsUpgrade && accountIdentityRefreshed) return;
  if (accountIdentityPromise) {
    await accountIdentityPromise;
    return;
  }
  accountIdentityRefreshed = true;
  accountIdentityPromise = (async () => {
    try {
      const yt = hasCookieAuth(store) ? await getInnertube({ withPlayer: false }) : await getOAuthInnertube();
      if (!yt) return;
      const cookieStr = hasCookieAuth(store) ? String(store.auth.cookie).trim() : '';
      const info = await fetchActiveAccountIdentity(yt, cookieStr);
      if (info.name || info.avatar) {
        const cur = loadStore();
        const nameChanged = Boolean(info.name && info.name !== cur.auth?.account_name);
        cur.auth = {
          ...(cur.auth || {}),
          account_name: info.name || cur.auth?.account_name || 'Account YouTube',
          account_handle: info.handle || (nameChanged ? '' : cur.auth?.account_handle || ''),
          account_avatar: info.avatar || (nameChanged ? '' : cur.auth?.account_avatar || ''),
          identity_version: IDENTITY_SCHEMA_VERSION,
        };
        saveStore(cur);
      }
    } catch (_) {}
  })();
  try {
    await accountIdentityPromise;
  } finally {
    accountIdentityPromise = null;
  }
}

async function getState() {
  await ensureFreshAccountIdentity();
  const store = loadStore();
  return {
    ok: true,
    subscriptions: store.subscriptions,
    account_subscriptions: store.account_subscriptions || store.subscriptions,
    playlists: store.playlists,
    history: store.history,
    settings: store.settings,
    auth: {
      authenticated: isUserAuthenticated(store),
      account_name: String(store.auth?.account_name || ''),
      account_handle: String(store.auth?.account_handle || ''),
      account_avatar: String(store.auth?.account_avatar || ''),
    },
  };
}

async function getAuthStatus() {
  await ensureFreshAccountIdentity();
  const store = loadStore();
  return {
    ok: true,
    authenticated: isUserAuthenticated(store),
    account_name: String(store.auth?.account_name || ''),
    account_handle: String(store.auth?.account_handle || ''),
    account_avatar: String(store.auth?.account_avatar || ''),
  };
}

function parseCookieOrTokenInput(rawInput) {
  let raw = String(rawInput || '').trim();
  if (!raw) return { kind: 'empty' };

  if (raw.startsWith('{') && raw.endsWith('}')) {
    try {
      const parsed = JSON.parse(raw);
      if (parsed && parsed.access_token) {
        return { kind: 'oauth', credentials: parsed };
      }
      if (parsed && typeof parsed.cookie === 'string') {
        raw = parsed.cookie;
      }
    } catch (_) {}
  }

  if (/^ya29\.[A-Za-z0-9._-]+$/.test(raw)) {
    return { kind: 'oauth', credentials: { access_token: raw, token_type: 'Bearer' } };
  }

  // Estrazione da Copy as cURL (bash / cmd / PowerShell) o Copy as fetch
  if (/^curl\s/i.test(raw) || /\b-H\s+['"^]*cookie:/i.test(raw) || /\b(?:-b|--cookie)\s/i.test(raw) || /"cookie"\s*:\s*"/i.test(raw)) {
    const cleanedCmd = raw.replace(/\^\r?\n/g, ' ').replace(/\^([&"<>|^%])/g, '$1');
    const patterns = [
      /(?:-b|--cookie)\s+['"]([^'"]+)['"]/i,
      /-H\s+['"]cookie:\s*([^'"]+)['"]/i,
      /"cookie"\s*:\s*"([^"]+)"/i,
      /cookie:\s*([^\r\n]+)/i,
    ];
    for (const rx of patterns) {
      const m = cleanedCmd.match(rx);
      if (m && m[1]) {
        raw = m[1].trim();
        break;
      }
    }
  }

  raw = raw
    .replace(/^cookie\s*:\s*/i, '')
    .replace(/^['"]|['"]$/g, '')
    .replace(/[\r\n]+/g, ' ')
    .trim();

  // Auto-alias SAPISID da __Secure-3PAPISID / __Secure-1PAPISID se manca (richiesto da youtubei.js per SAPISIDHASH)
  const hasSapisid = /(?:^|;\s*)SAPISID=([^;]+)/.test(raw);
  if (!hasSapisid) {
    const m3p = raw.match(/(?:^|;\s*)__Secure-3PAPISID=([^;]+)/) || raw.match(/(?:^|;\s*)__Secure-1PAPISID=([^;]+)/);
    if (m3p && m3p[1]) {
      raw = `${raw}; SAPISID=${m3p[1].trim()}`;
    }
  }

  const hasAuthCookie = /(?:^|;\s*)(?:SAPISID|__Secure-3PAPISID|__Secure-1PAPISID|SID|__Secure-3PSID|LOGIN_INFO)=[^;]+/i.test(raw);
  if (!hasAuthCookie) {
    return {
      kind: 'invalid',
      message:
        'Header cookie non valido o non loggato: copia il valore completo di "cookie" da una richiesta su youtube.com da loggato (deve contenere SAPISID / __Secure-3PAPISID / SID).',
    };
  }
  return { kind: 'cookie', cookie: raw };
}

function isGenericYouTubeLabel(txt) {
  const s = cleanText(txt).toLowerCase();
  if (!s) return true;
  return /^(tu|you|raccolta|library|home|youtube|account|account youtube|impostazioni|settings|menu account|accedi|sign in|visualizza canale|view channel)$/.test(s);
}

function extractBalancedJsonAfter(text, marker) {
  const idx = text.indexOf(marker);
  if (idx < 0) return null;
  const start = text.indexOf('{', idx + marker.length);
  if (start < 0) return null;
  let depth = 0;
  let inStr = false;
  let esc = false;
  for (let i = start; i < text.length; i += 1) {
    const ch = text[i];
    if (inStr) {
      if (esc) esc = false;
      else if (ch === '\\') esc = true;
      else if (ch === '"') inStr = false;
      continue;
    }
    if (ch === '"') {
      inStr = true;
    } else if (ch === '{') {
      depth += 1;
    } else if (ch === '}') {
      depth -= 1;
      if (depth === 0) {
        try {
          return JSON.parse(text.slice(start, i + 1));
        } catch (_) {
          return null;
        }
      }
    }
  }
  return null;
}

function extractTopbarAvatarFromRaw(raw) {
  const btns = raw?.topbar?.desktopTopbarRenderer?.topbarButtons;
  if (Array.isArray(btns)) {
    for (const b of btns) {
      const m = b?.topbarMenuButtonRenderer;
      if (m && m.avatar) {
        const url = pickThumbnail(m.avatar, '');
        if (url) return url;
      }
    }
  }
  return '';
}

function extractProfileFromYouPageRaw(raw) {
  if (!raw || typeof raw !== 'object') return { name: '', handle: '', avatar: '' };
  let name = '';
  let handle = '';
  let avatar = '';

  // 1) pageHeaderRenderer -> pageHeaderViewModel (pagina "Tu" / FEyou di YouTube 2024-2026)
  const phr = raw?.header?.pageHeaderRenderer;
  if (phr && typeof phr === 'object') {
    const vm = phr.content?.pageHeaderViewModel || {};
    const vmTitle = readText(vm.title?.dynamicTextViewModel?.text || vm.title);
    const pageTitle = cleanText(phr.pageTitle || '');
    if (vmTitle && !isGenericYouTubeLabel(vmTitle)) name = vmTitle;
    else if (pageTitle && !isGenericYouTubeLabel(pageTitle)) name = pageTitle;

    avatar =
      pickThumbnail(vm.image?.decoratedAvatarViewModel?.avatar?.avatarViewModel?.image, '') ||
      pickThumbnail(vm.image?.decoratedAvatarViewModel?.avatar, '') ||
      pickThumbnail(vm.image, '') ||
      '';

    const rows = vm.metadata?.contentMetadataViewModel?.metadataRows || [];
    for (const r of rows) {
      for (const mp of r?.metadataParts || []) {
        const txt = readText(mp?.text?.content || mp?.text);
        if (txt && txt.startsWith('@') && !handle) {
          handle = txt;
        }
      }
    }
  }

  // 2) c4TabbedHeaderRenderer (layout classico)
  const c4 = raw?.header?.c4TabbedHeaderRenderer;
  if (c4 && typeof c4 === 'object') {
    const c4Title = cleanText(c4.title || '');
    if (!name && c4Title && !isGenericYouTubeLabel(c4Title)) name = c4Title;
    if (!avatar) avatar = pickThumbnail(c4.avatar, '');
  }

  // 3) channelMetadataRenderer
  const cm = raw?.metadata?.channelMetadataRenderer;
  if (cm && typeof cm === 'object') {
    const cmTitle = cleanText(cm.title || '');
    if (!name && cmTitle && !isGenericYouTubeLabel(cmTitle)) name = cmTitle;
    if (!avatar) avatar = pickThumbnail(cm.avatar, '');
  }

  // 4) Topbar avatar dell'account attivo in alto a destra su YouTube
  const topbarAvatar = extractTopbarAvatarFromRaw(raw);
  if (!avatar && topbarAvatar) avatar = topbarAvatar;

  return { name, handle, avatar };
}

function extractAccountInfoFromRaw(raw) {
  let activeName = '';
  let activeHandle = '';
  let activeAvatar = '';
  let selectedName = '';
  let selectedHandle = '';
  let selectedAvatar = '';
  let firstName = '';
  let firstHandle = '';
  let firstAvatar = '';
  const visited = new Set();

  const walk = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 20 || visited.has(node)) return;
    visited.add(node);
    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth + 1);
      return;
    }

    // 1) Header dell'account ATTIVO nel menu YouTube (priorità assoluta)
    const hdr = node.activeAccountHeaderRenderer;
    if (hdr && typeof hdr === 'object') {
      const nm = readText(hdr.accountName);
      if (nm && !isGenericYouTubeLabel(nm)) activeName = activeName || nm;
      activeHandle = activeHandle || readText(hdr.channelHandle);
      activeAvatar = activeAvatar || pickThumbnail(hdr.accountPhoto, '');
      return;
    }

    // 1b) googleAccountHeaderRenderer (YouTube TV OAuth accounts_list)
    const gHdr = node.googleAccountHeaderRenderer;
    if (gHdr && typeof gHdr === 'object') {
      const nm = readText(gHdr.name || gHdr.email);
      if (nm && !isGenericYouTubeLabel(nm)) firstName = firstName || nm;
      firstHandle = firstHandle || readText(gHdr.email);
    }

    // 2) accountItemRenderer: priorità a isSelected === true, altrimenti primo account valido (YouTube TV OAuth spesso omette isSelected)
    const item = node.accountItemRenderer;
    if (item && typeof item === 'object') {
      const nm = readText(item.accountName);
      const hdl = readText(item.channelHandle || item.accountByline);
      const av = pickThumbnail(item.accountPhoto, '');
      if (item.isSelected === true && !selectedName) {
        if (nm && !isGenericYouTubeLabel(nm)) {
          selectedName = nm;
          selectedHandle = hdl;
          selectedAvatar = av;
        }
      } else if (!firstName && nm && !isGenericYouTubeLabel(nm)) {
        firstName = nm;
        firstHandle = hdl;
        firstAvatar = av;
      }
      return;
    }

    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') walk(v, depth + 1);
    }
  };
  walk(raw, 0);

  if (activeName) {
    return { name: activeName, handle: activeHandle, avatar: activeAvatar };
  }
  if (selectedName) {
    return { name: selectedName, handle: selectedHandle, avatar: selectedAvatar };
  }
  return { name: firstName, handle: firstHandle, avatar: firstAvatar };
}

async function fetchIdentityFromYouTubeWebHtml(cookieStr) {
  if (!cookieStr) return { name: '', handle: '', avatar: '' };
  try {
    const res = await scenaFetch('https://www.youtube.com/feed/you', {
      method: 'GET',
      headers: {
        Cookie: cookieStr,
        'User-Agent':
          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36',
        'Accept-Language': 'it-IT,it;q=0.9,en;q=0.8',
      },
    });
    if (!res || !res.ok) return { name: '', handle: '', avatar: '' };
    const html = await res.text();
    const initData =
      extractBalancedJsonAfter(html, 'var ytInitialData =') ||
      extractBalancedJsonAfter(html, 'window["ytInitialData"] =') ||
      extractBalancedJsonAfter(html, 'ytInitialData =');
    if (initData) {
      const prof = extractProfileFromYouPageRaw(initData);
      if (prof.name || prof.avatar) return prof;
    }
  } catch (_) {}
  return { name: '', handle: '', avatar: '' };
}



async function executeDirectOAuthTvPost(endpoint, payload, accessToken, profile, opts = {}) {
  const tok = String(accessToken || '').trim();
  if (!tok) return null;
  const lang = profile?.lang || 'it';
  const region = profile?.region || 'IT';
  const ep = String(endpoint || '/browse').startsWith('/') ? endpoint : `/${endpoint}`;
  const url = `https://www.youtube.com/youtubei/v1${ep}?prettyPrint=false`;
  const body = {
    context: {
      client: {
        clientName: 'TVHTML5',
        clientVersion: '7.20250219.16.00',
        hl: lang,
        gl: region,
        utcOffsetMinutes: 60,
      },
    },
    ...(payload || {}),
  };
  const resp = await scenaFetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      Authorization: `Bearer ${tok}`,
      'X-Goog-AuthUser': '0',
      'X-Youtube-Client-Name': '7',
      'X-Youtube-Client-Version': '7.20250219.16.00',
    },
    body: JSON.stringify(body),
  });
  if (!resp.ok) {
    if (opts?.throwOnError) {
      const err = new Error(`Request to ${url} failed with status ${resp.status}`);
      err.status = resp.status;
      throw err;
    }
    return null;
  }
  return resp.json();
}

async function fetchOAuthProfileFromGoogle(accessToken) {
  const tok = String(accessToken || '').trim();
  if (!tok) return { name: '', handle: '', avatar: '' };
  const headers = { Authorization: `Bearer ${tok}`, Accept: 'application/json' };
  let name = '';
  let handle = '';
  let avatar = '';

  // 1) YouTube Data API v3 channels?mine=true (nome canale, handle e foto profilo YouTube)
  try {
    const r = await scenaFetch(
      'https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true',
      { headers }
    );
    if (r.ok) {
      const js = await r.json();
      const ch = Array.isArray(js?.items) ? js.items[0] : null;
      const sn = ch?.snippet || {};
      if (sn.title) name = cleanText(sn.title);
      if (sn.customUrl) handle = cleanText(sn.customUrl);
      avatar =
        sn.thumbnails?.high?.url ||
        sn.thumbnails?.medium?.url ||
        sn.thumbnails?.default?.url ||
        '';
    }
  } catch (_) {}

  // 2) Google OAuth2 userinfo fallback (nome + foto account Google)
  if (!name || !avatar) {
    try {
      const r2 = await scenaFetch('https://www.googleapis.com/oauth2/v3/userinfo', { headers });
      if (r2.ok) {
        const u = await r2.json();
        if (!name && (u?.name || u?.given_name)) name = cleanText(u.name || u.given_name);
        if (!avatar && u?.picture) avatar = String(u.picture);
      }
    } catch (_) {}
  }

  return { name, handle, avatar };
}

async function fetchOAuthSubscriptionsFromGoogle(accessToken) {
  const tok = String(accessToken || '').trim();
  if (!tok) return [];
  const headers = { Authorization: `Bearer ${tok}`, Accept: 'application/json' };
  const out = [];
  const seen = new Set();
  let pageToken = '';

  for (let page = 0; page < 5; page += 1) {
    try {
      const qs = new URLSearchParams({
        part: 'snippet',
        mine: 'true',
        maxResults: '50',
      });
      if (pageToken) qs.set('pageToken', pageToken);
      const r = await scenaFetch(
        `https://www.googleapis.com/youtube/v3/subscriptions?${qs.toString()}`,
        { headers }
      );
      if (!r.ok) break;
      const js = await r.json();
      const items = Array.isArray(js?.items) ? js.items : [];
      for (const it of items) {
        const sn = it?.snippet || {};
        const cid = String(sn?.resourceId?.channelId || '').trim();
        if (!cid || seen.has(cid)) continue;
        seen.add(cid);
        out.push({
          id: cid,
          name: cleanText(sn.title || cid),
          handle: '',
          avatar_url:
            sn.thumbnails?.medium?.url ||
            sn.thumbnails?.default?.url ||
            sn.thumbnails?.high?.url ||
            '',
          subscribers_text: '',
          description: cleanText(sn.description || ''),
          added_at: Date.now(),
        });
      }
      pageToken = String(js?.nextPageToken || '').trim();
      if (!pageToken) break;
    } catch (_) {
      break;
    }
  }
  return out;
}

async function fetchAgeBypassPlayerDirect(videoId, lang = 'it', region = 'IT') {
  const clients = [
    {
      clientName: 'TVHTML5_SIMPLY_EMBEDDED_PLAYER',
      clientVersion: '2.0',
      clientScreen: 'EMBED',
      thirdParty: { embedUrl: 'https://www.youtube.com/' },
    },
    {
      clientName: 'ANDROID_VR',
      clientVersion: '1.60.19',
      androidSdkVersion: 32,
      osName: 'Android',
      osVersion: '12',
    },
  ];
  for (const cl of clients) {
    try {
      const body = {
        videoId,
        contentCheckOk: true,
        racyCheckOk: true,
        context: {
          client: {
            hl: lang,
            gl: region,
            ...cl,
          },
          ...(cl.thirdParty ? { thirdParty: cl.thirdParty } : {}),
        },
      };
      const resp = await scenaFetch('https://www.youtube.com/youtubei/v1/player?prettyPrint=false', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'application/json',
        },
        body: JSON.stringify(body),
      });
      if (!resp.ok) continue;
      const data = await resp.json();
      const sd = data?.streamingData;
      const hasHls = Boolean(sd?.hlsManifestUrl);
      const fmts = Array.isArray(sd?.formats) ? sd.formats.filter((f) => f && f.url) : [];
      const afmts = Array.isArray(sd?.adaptiveFormats) ? sd.adaptiveFormats.filter((f) => f && f.url) : [];
      if (hasHls || fmts.length > 0 || afmts.length > 0) {
        return {
          playability_status: {
            status: data?.playabilityStatus?.status || 'OK',
            reason: data?.playabilityStatus?.reason || '',
          },
          basic_info: {
            title: data?.videoDetails?.title || '',
            author: data?.videoDetails?.author || '',
            channel_id: data?.videoDetails?.channelId || '',
            short_description: data?.videoDetails?.shortDescription || '',
            duration: Number(data?.videoDetails?.lengthSeconds || 0) || 0,
            view_count: Number(data?.videoDetails?.viewCount || 0) || 0,
            is_live: Boolean(data?.videoDetails?.isLiveContent),
            thumbnail: data?.videoDetails?.thumbnail?.thumbnails || [],
          },
          streaming_data: {
            hls_manifest_url: sd?.hlsManifestUrl || '',
            formats: fmts.map((f) => ({
              ...f,
              mime_type: f.mimeType || f.mime_type || '',
              quality_label: f.qualityLabel || f.quality_label || '',
              has_video: Boolean(f.width || /video\//i.test(f.mimeType || '')),
              has_audio: Boolean(f.audioChannels || /audio\//i.test(f.mimeType || '') || f.audioQuality),
            })),
            adaptive_formats: afmts.map((f) => ({
              ...f,
              mime_type: f.mimeType || f.mime_type || '',
              quality_label: f.qualityLabel || f.quality_label || '',
              has_video: Boolean(f.width || /video\//i.test(f.mimeType || '')),
              has_audio: Boolean(f.audioChannels || /audio\//i.test(f.mimeType || '') || f.audioQuality),
            })),
          },
        };
      }
    } catch (_) {}
  }
  return null;
}

async function fetchActiveAccountIdentity(yt, cookieStr = '', accessToken = '') {
  let best = { name: '', handle: '', avatar: '' };
  const merge = (cand) => {
    if (!cand) return;
    if (!best.name && cand.name && !isGenericYouTubeLabel(cand.name)) best.name = cand.name;
    if (!best.handle && cand.handle) best.handle = cand.handle;
    if (!best.avatar && cand.avatar) best.avatar = cand.avatar;
  };

  const storeToken = accessToken || loadStore()?.auth?.credentials?.access_token || '';
  if (storeToken && !cookieStr) {
    const profile = getRegionProfile(loadStore()?.settings?.region);
    try {
      const directAcc = await executeDirectOAuthTvPost('/account/accounts_list', {}, storeToken, profile);
      if (directAcc) {
        merge(extractAccountInfoFromRaw(directAcc));
        if (best.name && best.avatar) return best;
      }
    } catch (_) {}
    try {
      const directMenu = await executeDirectOAuthTvPost('/account/account_menu', {}, storeToken, profile);
      if (directMenu) {
        merge(extractAccountInfoFromRaw(directMenu));
        if (best.name && best.avatar) return best;
      }
    } catch (_) {}
    try {
      merge(await fetchOAuthProfileFromGoogle(storeToken));
      if (best.name && best.avatar) return best;
    } catch (_) {}
    try {
      const listResp = await yt.actions.execute('/account/accounts_list', { client: 'TV' });
      merge(extractAccountInfoFromRaw(listResp?.data || listResp));
      if (best.name && best.avatar) return best;
    } catch (_) {}
    try {
      const listResp2 = await yt.actions.execute('/account/accounts_list', {});
      merge(extractAccountInfoFromRaw(listResp2?.data || listResp2));
      if (best.name && best.avatar) return best;
    } catch (_) {}
    try {
      const accInfo = await yt.account.getInfo();
      merge(extractAccountInfoFromRaw(accInfo?.page || accInfo));
      if (best.name && best.avatar) return best;
    } catch (_) {}
  }

  // 1) InnerTube /browse FEyou ("Tu"): mostra SEMPRE e SOLO il canale YouTube realmente attivo!
  try {
    const youResp = await yt.actions.execute('/browse', { browseId: 'FEyou' });
    merge(extractProfileFromYouPageRaw(youResp?.data || youResp));
    if (best.name && best.avatar) return best;
  } catch (_) {}

  // 2) InnerTube /account/account_menu con payload WEB completo -> activeAccountHeaderRenderer
  try {
    const menuResp = await yt.actions.execute('/account/account_menu', {
      deviceTheme: 'DEVICE_THEME_SUPPORTED',
      userInterfaceTheme: 'USER_INTERFACE_THEME_DARK',
    });
    merge(extractAccountInfoFromRaw(menuResp?.data || menuResp));
    if (best.name && best.avatar) return best;
  } catch (_) {}

  // 3) HTML diretto https://www.youtube.com/feed/you col Cookie (identico al browser reale!)
  if (cookieStr) {
    try {
      merge(await fetchIdentityFromYouTubeWebHtml(cookieStr));
      if (best.name && best.avatar) return best;
    } catch (_) {}
  }

  // 4) Topbar avatar da FEwhat_to_watch se manca ancora solo l'avatar
  if (!best.avatar) {
    try {
      const homeResp = await yt.actions.execute('/browse', { browseId: 'FEwhat_to_watch' });
      const av = extractTopbarAvatarFromRaw(homeResp?.data || homeResp);
      if (av) best.avatar = av;
    } catch (_) {}
  }

  // 5) Ultimo fallback solo se ancora nessun nome: accounts_list filtrando ESCLUSIVAMENTE isSelected === true
  if (!best.name) {
    try {
      const acc = await yt.account.getInfo();
      merge(extractAccountInfoFromRaw(acc?.page || acc));
    } catch (_) {}
  }

  return best;
}

async function loginWithToken(rawInput) {
  const parsed = parseCookieOrTokenInput(rawInput);
  if (parsed.kind === 'empty' || parsed.kind === 'invalid') {
    return {
      ok: false,
      error_code: 'YOUTUBE_INVALID_AUTH',
      message: parsed.message || 'Inserisci un header cookie di youtube.com o un token valido.',
      retryable: false,
    };
  }

  try {
    const mod = await loadYoutubeiLib();
    ytLibCache = mod;
    const { Innertube, Log } = mod;
    if (Log && Log.Level) Log.setLevel(Log.Level.NONE);
    const store = loadStore();
    const profile = getRegionProfile(store.settings?.region);

    let accountName = '';
    let accountHandle = '';
    let accountAvatar = '';

    if (parsed.kind === 'cookie') {
      let yt;
      try {
        yt = await Innertube.create({
          lang: profile.lang,
          location: profile.region,
          cookie: parsed.cookie,
          enable_safety_mode: false,
          generate_session_locally: false,
          retrieve_innertube_config: true,
          enable_session_cache: false,
          retrieve_player: false,
          fetch: scenaFetch,
        });
      } catch (_) {
        yt = await Innertube.create({
          lang: profile.lang,
          location: profile.region,
          cookie: parsed.cookie,
          enable_safety_mode: false,
          generate_session_locally: true,
          retrieve_innertube_config: false,
          enable_session_cache: false,
          retrieve_player: false,
          fetch: scenaFetch,
        });
      }

      try {
        const info = await fetchActiveAccountIdentity(yt, parsed.cookie);
        accountName = info.name || '';
        accountHandle = info.handle || '';
        accountAvatar = info.avatar || '';
      } catch (_) {}

      let verified = Boolean(accountName || yt?.session?.logged_in);
      if (!verified) {
        try {
          const subCheck = await yt.actions.execute('/browse', { browseId: 'FEsubscriptions' });
          const rawStr = JSON.stringify(subCheck?.data || {}).slice(0, 6000);
          if (rawStr.includes('videoRenderer') || rawStr.includes('lockupViewModel')) {
            verified = true;
          }
        } catch (_) {}
      }

      if (!verified) {
        return {
          ok: false,
          error_code: 'YOUTUBE_COOKIE_REJECTED',
          message:
            'YouTube non ha riconosciuto la sessione da questo cookie (potrebbe essere scaduto o copiato da una scheda non loggata). Apri youtube.com in incognito, accedi, copia l’header "cookie" e chiudi la scheda senza fare logout.',
          retryable: true,
        };
      }

      const cur = loadStore();
      cur.auth = {
        authenticated: true,
        mode: 'cookie',
        cookie: parsed.cookie,
        credentials: null,
        account_name: accountName || 'Account YouTube',
        account_handle: accountHandle,
        account_avatar: accountAvatar,
        identity_version: IDENTITY_SCHEMA_VERSION,
      };
      saveStore(cur);
      resetInnertube();
      accountIdentityRefreshed = Boolean(accountName);
      subFeedCache.clear();
      await syncAccountSubscriptions().catch(() => {});
      return getAuthStatus();
    }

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
    await yt.session.signIn(parsed.credentials);
    const cur = loadStore();
    cur.auth = {
      authenticated: true,
      mode: 'oauth',
      cookie: '',
      credentials: parsed.credentials,
      account_name: 'Account YouTube',
      account_handle: '',
      account_avatar: '',
    };
    saveStore(cur);
    resetInnertube();
    subFeedCache.clear();
    await syncAccountSubscriptions().catch(() => {});
    return getAuthStatus();
  } catch (err) {
    return {
      ok: false,
      error_code: 'YOUTUBE_AUTH_FAILED',
      message: `Accesso YouTube non riuscito: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

async function startDeviceAuth() {
  try {
    const mod = await loadYoutubeiLib();
    ytLibCache = mod;
    const { Innertube, Log, ClientType } = mod;
    if (Log && Log.Level) Log.setLevel(Log.Level.NONE);
    const store = loadStore();
    const profile = getRegionProfile(store.settings?.region);
    let yt;
    try {
      yt = await Innertube.create({
        lang: profile.lang,
        location: profile.region,
        client_type: ClientType?.TV || 'TV',
        enable_safety_mode: false,
        generate_session_locally: true,
        retrieve_innertube_config: false,
        enable_session_cache: false,
        retrieve_player: false,
        fetch: scenaFetch,
      });
    } catch (_) {
      yt = await Innertube.create({
        lang: profile.lang,
        location: profile.region,
        enable_safety_mode: false,
        generate_session_locally: true,
        retrieve_innertube_config: false,
        enable_session_cache: false,
        retrieve_player: false,
        fetch: scenaFetch,
      });
    }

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
        flowState.expires_at = Date.now() + Number(data?.expires_in || 900) * 1000;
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
            const info = await fetchActiveAccountIdentity(yt, '', credentials?.access_token || '');
            if (info.name) accountName = info.name;
            accountHandle = info.handle || '';
            accountAvatar = info.avatar || '';
          } catch (_) {}

          const cur = loadStore();
          cur.auth = {
            authenticated: true,
            mode: 'oauth',
            cookie: '',
            credentials,
            account_name: accountName,
            account_handle: accountHandle,
            account_avatar: accountAvatar,
          };
          saveStore(cur);
          resetInnertube();
          subFeedCache.clear();
          await syncAccountSubscriptions().catch(() => {});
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
    mode: '',
    cookie: '',
    credentials: null,
    account_name: '',
    account_handle: '',
    account_avatar: '',
  };
  store.subscriptions = [];
  store.account_subscriptions = [];
  saveStore(store);
  resetInnertube();
  subFeedCache.clear();
  return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
}

function extractChannelsFromRawJson(rawRoot) {
  const out = [];
  const seen = new Set();
  const visited = new Set();

  const pushCh = (id, name, avatar, subs, desc, handle = '') => {
    const cid = String(id || '').trim();
    if (!cid || !cid.startsWith('UC') || seen.has(cid)) return;
    seen.add(cid);
    out.push({
      id: cid,
      name: cleanText(name || cid),
      handle: cleanText(handle),
      avatar_url: avatar || '',
      subscribers_text: cleanText(subs),
      description: cleanText(desc),
      added_at: Date.now(),
    });
  };

  const walk = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
    visited.add(node);
    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth + 1);
      return;
    }

    const cr = node.channelRenderer || node.gridChannelRenderer || node.compactChannelRenderer;
    if (cr && typeof cr === 'object') {
      const id = cr.channelId || cr.navigationEndpoint?.browseEndpoint?.browseId || '';
      const name = readText(cr.title) || readText(cr.shortBylineText);
      const avatar = pickThumbnail(cr.thumbnail, '');
      const subs = readText(cr.subscriberCountText);
      const desc = readText(cr.descriptionSnippet);
      pushCh(id, name, avatar, subs, desc);
      return;
    }

    const ge = node.guideEntryRenderer;
    if (ge && typeof ge === 'object') {
      const id = ge.navigationEndpoint?.browseEndpoint?.browseId || '';
      if (typeof id === 'string' && id.startsWith('UC')) {
        pushCh(id, readText(ge.formattedTitle), pickThumbnail(ge.thumbnail, ''), '', '');
      }
      return;
    }

    const tr = node.tileRenderer;
    if (tr && typeof tr === 'object') {
      const id = tr.onSelectCommand?.browseEndpoint?.browseId || '';
      if (typeof id === 'string' && id.startsWith('UC')) {
        const meta = tr.metadata?.tileMetadataRenderer;
        pushCh(id, readText(meta?.title), pickThumbnail(tr.header?.tileHeaderRenderer?.thumbnail, ''), '', '');
      }
      return;
    }

    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') walk(v, depth + 1);
    }
  };

  walk(rawRoot, 0);
  return out;
}

async function syncAccountSubscriptions() {
  const store = loadStore();
  if (!isUserAuthenticated(store)) {
    return {
      ok: false,
      error_code: 'YOUTUBE_AUTH_REQUIRED',
      message: 'Accedi al tuo account YouTube per sincronizzare le iscrizioni.',
      retryable: false,
    };
  }

  try {
    const yt = hasCookieAuth(store) ? await getInnertube({ withPlayer: false }) : await getOAuthInnertube();
    if (!yt) {
      return { ok: false, error_code: 'YOUTUBE_AUTH_REQUIRED', message: 'Sessione YouTube non attiva.', retryable: false };
    }
    await ensureFreshAccountIdentity(true).catch(() => {});

    const collected = [];
    const seen = new Set();
    const addList = (list) => {
      for (const ch of list || []) {
        if (ch?.id && !seen.has(ch.id)) {
          seen.add(ch.id);
          collected.push({
            id: ch.id,
            name: cleanText(ch.name || ch.id),
            handle: cleanText(ch.handle || ''),
            avatar_url: ch.avatar_url || '',
            subscribers_text: cleanText(ch.subscribers_text || ''),
            description: cleanText(ch.description || ''),
            added_at: Date.now(),
          });
        }
      }
    };

    if (hasOAuthAuth(store) && store.auth?.credentials?.access_token) {
      const tok = String(store.auth.credentials.access_token).trim();
      const profile = getRegionProfile(store.settings?.region);
      for (const bid of ['FEchannels', 'FEsubscriptions']) {
        if (collected.length >= 20) break;
        try {
          const directSub = await executeDirectOAuthTvPost('/browse', { browseId: bid }, tok, profile);
          if (directSub) addList(extractChannelsFromRawJson(directSub));
        } catch (_) {}
      }
      if (collected.length === 0) {
        try {
          const apiSubs = await fetchOAuthSubscriptionsFromGoogle(tok);
          addList(apiSubs);
        } catch (_) {}
      }
    }

    for (const browseId of ['FEchannels', 'FEsubscriptions']) {
      if (collected.length >= 20) break;
      try {
        const resp = await yt.actions.execute('/browse', { browseId });
        addList(extractChannelsFromRawJson(resp?.data || resp));
      } catch (_) {}
    }

    if (collected.length === 0) {
      try {
        const guide = await yt.getGuide();
        addList(extractChannelsFromFeed(guide));
        addList(extractChannelsFromRawJson(guide?.page || guide));
      } catch (_) {}
    }

    if (collected.length === 0) {
      try {
        const feed = await yt.getSubscriptionsFeed();
        const vids = extractVideosFromFeed(feed);
        for (const v of vids) {
          if (v.author_id && v.author_id.startsWith('UC') && !seen.has(v.author_id)) {
            seen.add(v.author_id);
            collected.push({
              id: v.author_id,
              name: v.author || v.author_id,
              avatar_url: '',
              added_at: Date.now(),
            });
          }
        }
      } catch (_) {}
    }

    const cur = loadStore();
    if (collected.length > 0) {
      cur.subscriptions = collected;
      cur.account_subscriptions = collected;
      saveStore(cur);
      subFeedCache.clear();
    }
    return {
      ok: true,
      synced: collected.length,
      subscriptions: cur.subscriptions,
    };
  } catch (err) {
    return {
      ok: false,
      error_code: 'YOUTUBE_SYNC_ERROR',
      message: `Impossibile sincronizzare le iscrizioni YouTube: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

function findCommentsContinuation(rawRoot) {
  let token = '';
  const visited = new Set();
  const walk = (node, depth) => {
    if (token || !node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
    visited.add(node);
    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth + 1);
      return;
    }
    const sec = node.itemSectionRenderer;
    if (sec && (sec.sectionIdentifier === 'comment-item-section' || sec.targetId === 'comments-section')) {
      for (const c of sec.contents || []) {
        const t = c?.continuationItemRenderer?.continuationEndpoint?.continuationCommand?.token;
        if (t) {
          token = t;
          return;
        }
      }
    }
    const ep = node.engagementPanelSectionListRenderer;
    if (ep && (ep.panelIdentifier === 'engagement-panel-comments-section' || ep.targetId === 'engagement-panel-comments-section')) {
      const inner = ep.content?.sectionListRenderer?.contents || [];
      for (const s of inner) walk(s, depth + 1);
      if (token) return;
      const directTok = ep.content?.sectionListRenderer?.continuations?.[0]?.nextContinuationData?.continuation;
      if (directTok) {
        token = directTok;
        return;
      }
    }
    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') walk(v, depth + 1);
    }
  };
  walk(rawRoot, 0);
  return token;
}

function findCreateCommentParams(rawRoot) {
  let params = '';
  const visited = new Set();
  const walk = (node, depth) => {
    if (params || !node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
    visited.add(node);
    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth + 1);
      return;
    }
    if (typeof node.createCommentParams === 'string' && node.createCommentParams) {
      params = node.createCommentParams;
      return;
    }
    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') walk(v, depth + 1);
    }
  };
  walk(rawRoot, 0);
  return params;
}

function findStringFieldDeep(obj, fieldName, maxDepth = 14) {
  if (!obj || typeof obj !== 'object') return '';
  const visited = new Set();
  const stack = [{ node: obj, depth: 0 }];
  while (stack.length > 0) {
    const { node, depth } = stack.pop();
    if (!node || typeof node !== 'object' || depth > maxDepth || visited.has(node)) continue;
    visited.add(node);
    if (Array.isArray(node)) {
      for (let i = node.length - 1; i >= 0; i -= 1) {
        if (node[i] && typeof node[i] === 'object') stack.push({ node: node[i], depth: depth + 1 });
      }
      continue;
    }
    if (typeof node[fieldName] === 'string' && node[fieldName].trim()) {
      return node[fieldName].trim();
    }
    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') stack.push({ node: v, depth: depth + 1 });
    }
  }
  return '';
}

function extractActionCmdFromObject(obj) {
  if (!obj || typeof obj !== 'object') return '';
  const visited = new Set();
  const stack = [{ node: obj, depth: 0 }];
  while (stack.length > 0) {
    const { node, depth } = stack.pop();
    if (!node || typeof node !== 'object' || depth > 14 || visited.has(node)) continue;
    visited.add(node);
    if (Array.isArray(node)) {
      for (let i = node.length - 1; i >= 0; i -= 1) {
        if (node[i] && typeof node[i] === 'object') stack.push({ node: node[i], depth: depth + 1 });
      }
      continue;
    }
    const act = node.performCommentActionEndpoint?.action;
    if (typeof act === 'string' && act.trim()) return act.trim();
    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') stack.push({ node: v, depth: depth + 1 });
    }
  }
  return '';
}

function extractReplyParamsFromObject(obj) {
  if (!obj || typeof obj !== 'object') return '';
  return findStringFieldDeep(obj, 'createReplyParams', 18);
}

function encodeProtobufVarint(value) {
  const bytes = [];
  let v = Number(value) >>> 0;
  while (v > 0x7f) {
    bytes.push((v & 0x7f) | 0x80);
    v >>>= 7;
  }
  bytes.push(v & 0x7f);
  return Buffer.from(bytes);
}

function encodeProtobufString(fieldNumber, str) {
  const data = Buffer.from(String(str || ''), 'utf-8');
  const tag = encodeProtobufVarint((fieldNumber << 3) | 2);
  const len = encodeProtobufVarint(data.length);
  return Buffer.concat([tag, len, data]);
}

function buildCreateReplyParams(videoId, parentCommentId) {
  const vid = String(videoId || '').trim();
  const cid = String(parentCommentId || '').trim();
  if (!vid || !cid) return '';
  // InnerTube protobuf per /comment/create_comment_reply:
  // field 2 (string) = videoId, field 4 (string) = parentCommentId, field 6 (varint) = 1
  const buf = Buffer.concat([
    encodeProtobufString(2, vid),
    encodeProtobufString(4, cid),
    Buffer.from([0x30, 0x01]),
  ]);
  return buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function extractDeleteActionFromObject(obj) {
  if (!obj || typeof obj !== 'object') return '';
  const visited = new Set();
  const stack = [{ node: obj, depth: 0 }];
  while (stack.length > 0) {
    const { node, depth } = stack.pop();
    if (!node || typeof node !== 'object' || depth > 18 || visited.has(node)) continue;
    visited.add(node);
    if (Array.isArray(node)) {
      for (let i = node.length - 1; i >= 0; i -= 1) {
        if (node[i] && typeof node[i] === 'object') stack.push({ node: node[i], depth: depth + 1 });
      }
      continue;
    }
    const item = node.menuServiceItemRenderer || node.menuNavigationItemRenderer || node.listItemViewModel;
    if (item && typeof item === 'object') {
      const iconType = String(
        item.icon?.iconType ||
        item.leadingImage?.sources?.[0]?.clientResource?.imageName ||
        ''
      ).toUpperCase();
      const label = (
        readText(item.text) ||
        readText(item.title) ||
        String(item.accessibility?.accessibilityData?.label || '')
      ).toLowerCase();
      if (iconType.includes('DELETE') || iconType.includes('TRASH') || /\b(elimina|delete|rimuovi)\b/.test(label)) {
        const act = extractActionCmdFromObject(item);
        if (act) return act;
      }
    }
    for (const v of Object.values(node)) {
      if (v && typeof v === 'object') stack.push({ node: v, depth: depth + 1 });
    }
  }
  return '';
}

function extractCommentsFromRawJson(rawRoot) {
  const out = [];
  const byId = new Map();
  let totalText = '';

  const toolbarStateByKey = new Map();
  const surfaceByKey = new Map();
  const commentSurfaceByKey = new Map();
  const threadMetaByCommentKey = new Map();
  const replyParamsAll = [];

  const putKeyVariants = (map, k1, k2, val) => {
    for (const rawK of [k1, k2]) {
      const s = String(rawK || '').trim();
      if (!s) continue;
      map.set(s, val);
      try {
        const dec = decodeURIComponent(s);
        if (dec && dec !== s) map.set(dec, val);
      } catch (_) {}
    }
  };

  const mutations = rawRoot?.frameworkUpdates?.entityBatchUpdate?.mutations;
  if (Array.isArray(mutations)) {
    for (const m of mutations) {
      const ts = m?.payload?.engagementToolbarStateEntityPayload;
      if (ts && typeof ts === 'object') putKeyVariants(toolbarStateByKey, m.entityKey, ts.key, ts);
      const surf = m?.payload?.engagementToolbarSurfaceEntityPayload;
      if (surf && typeof surf === 'object') putKeyVariants(surfaceByKey, m.entityKey, surf.key, surf);
      const csurf = m?.payload?.commentSurfaceEntityPayload;
      if (csurf && typeof csurf === 'object') putKeyVariants(commentSurfaceByKey, m.entityKey, csurf.key, csurf);
    }
  }

  const visitedRp = new Set();
  const collectReplyParams = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 26 || visitedRp.has(node)) return;
    visitedRp.add(node);
    if (Array.isArray(node)) { for (const el of node) collectReplyParams(el, depth + 1); return; }
    if (typeof node.createReplyParams === 'string' && node.createReplyParams.trim()) {
      const tok = node.createReplyParams.trim();
      let decoded = '';
      try {
        const norm = tok.replace(/-/g, '+').replace(/_/g, '/');
        decoded = Buffer.from(norm, 'base64').toString('latin1');
      } catch (_) {}
      replyParamsAll.push({ tok, decoded });
    }
    for (const v of Object.values(node)) { if (v && typeof v === 'object') collectReplyParams(v, depth + 1); }
  };
  collectReplyParams(rawRoot, 0);

  const visitedMeta = new Set();
  const walkThreads = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 24 || visitedMeta.has(node)) return;
    visitedMeta.add(node);
    if (Array.isArray(node)) { for (const el of node) walkThreads(el, depth + 1); return; }
    if (!totalText && node.commentsHeaderRenderer) {
      totalText = readText(node.commentsHeaderRenderer.countText || node.commentsHeaderRenderer.commentsCount);
    }
    const ctr = node.commentThreadRenderer;
    if (ctr && typeof ctr === 'object') {
      const cvm = ctr.commentViewModel?.commentViewModel;
      const cKey = String(cvm?.commentKey || cvm?.commentId || ctr.comment?.commentRenderer?.commentId || '').trim();
      const cId = String(cvm?.commentId || ctr.comment?.commentRenderer?.commentId || '').trim();
      let repliesCont = '';
      for (const rc of ctr.replies?.commentRepliesRenderer?.contents || []) {
        const tok = rc?.continuationItemRenderer?.continuationEndpoint?.continuationCommand?.token;
        if (tok) { repliesCont = tok; break; }
      }
      if (!repliesCont) repliesCont = ctr.replies?.commentRepliesRenderer?.viewReplies?.buttonRenderer?.command?.continuationCommand?.token || '';
      if (!repliesCont) repliesCont = ctr.replies?.commentRepliesRenderer?.subThreads?.[0]?.continuationItemRenderer?.continuationEndpoint?.continuationCommand?.token || '';
      const meta = { repliesCont, surfKey: String(cvm?.toolbarSurfaceKey || ''), cSurfKey: String(cvm?.commentSurfaceKey || ''), stateKey: String(cvm?.toolbarStateKey || ''), commentId: cId };
      if (cKey) threadMetaByCommentKey.set(cKey, meta);
      if (cId) threadMetaByCommentKey.set(cId, meta);
    }
    const cvmOnly = node.commentViewModel;
    if (cvmOnly && typeof cvmOnly === 'object' && (cvmOnly.commentId || cvmOnly.commentKey)) {
      const cId = String(cvmOnly.commentId || '').trim();
      const cKey = String(cvmOnly.commentKey || '').trim();
      const prev = threadMetaByCommentKey.get(cId) || threadMetaByCommentKey.get(cKey) || {};
      const next = { ...prev, surfKey: prev.surfKey || String(cvmOnly.toolbarSurfaceKey || ''), cSurfKey: prev.cSurfKey || String(cvmOnly.commentSurfaceKey || ''), stateKey: prev.stateKey || String(cvmOnly.toolbarStateKey || ''), commentId: cId || prev.commentId || '' };
      if (cId) threadMetaByCommentKey.set(cId, next);
      if (cKey) threadMetaByCommentKey.set(cKey, next);
    }
    for (const v of Object.values(node)) { if (v && typeof v === 'object') walkThreads(v, depth + 1); }
  };
  walkThreads(rawRoot, 0);

  if (Array.isArray(mutations)) {
    for (const m of mutations) {
      const p = m?.payload?.commentEntityPayload;
      if (!p || typeof p !== 'object') continue;
      const props = p.properties || {};
      const id = String(props.commentId || p.key || '').trim();
      const text = readText(props.content);
      if (!id || !text || byId.has(id)) continue;
      const auth = p.author || {};
      const tb = p.toolbar || {};
      const replyNum = parseInt(String(tb.replyCount || '0').replace(/[^\d]/g, ''), 10) || 0;
      const meta =
        threadMetaByCommentKey.get(id) ||
        threadMetaByCommentKey.get(String(m.entityKey || '')) ||
        threadMetaByCommentKey.get(String(p.key || '')) ||
        {};
      const stateObj = (props.toolbarStateKey && toolbarStateByKey.get(String(props.toolbarStateKey))) || (meta.stateKey && toolbarStateByKey.get(meta.stateKey)) || null;
      const surfKey = String(meta.surfKey || props.toolbarSurfaceKey || '');
      const surfObj = (surfKey && surfaceByKey.get(surfKey)) || null;
      const cSurfObj = (meta.cSurfKey && commentSurfaceByKey.get(meta.cSurfKey)) || null;
      const isLiked = String(stateObj?.likeState || '').toUpperCase() === 'TOOLBAR_LIKE_STATE_LIKED';
      const decodedReplyMatch = replyParamsAll.find((x) => x.decoded && x.decoded.includes(id))?.tok || '';
      const replyParamsFound =
        extractReplyParamsFromObject(surfObj?.replyCommand) ||
        extractReplyParamsFromObject(surfObj?.prepareAccountCommand) ||
        extractReplyParamsFromObject(surfObj) ||
        extractReplyParamsFromObject(cSurfObj) ||
        extractReplyParamsFromObject(p) ||
        decodedReplyMatch;
      const deleteActionFound =
        extractDeleteActionFromObject(cSurfObj) ||
        extractDeleteActionFromObject(surfObj) ||
        extractDeleteActionFromObject(p);
      const entry = {
        id,
        author: cleanText(auth.displayName || 'Utente'),
        author_id: String(auth.channelId || ''),
        avatar_url: String(auth.avatarThumbnailUrl || ''),
        text,
        published_text: cleanText(props.publishedTime || ''),
        likes_text: cleanText((isLiked ? tb.likeCountLiked : tb.likeCountNotliked) || tb.likeCountNotliked || tb.likeCountLiked || ''),
        reply_count: replyNum,
        is_pinned: Boolean(p.pinnedText),
        is_liked: isLiked,
        replies_continuation: meta.repliesCont || '',
        reply_params: replyParamsFound,
        like_action: extractActionCmdFromObject(surfObj?.likeCommand) || extractActionCmdFromObject(cSurfObj?.likeCommand),
        unlike_action: extractActionCmdFromObject(surfObj?.unlikeCommand) || extractActionCmdFromObject(cSurfObj?.unlikeCommand),
        delete_action: deleteActionFound,
        can_delete: Boolean(deleteActionFound),
      };
      byId.set(id, entry);
      out.push(entry);
    }
  }

  const visited = new Set();
  const walk = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
    visited.add(node);
    if (Array.isArray(node)) { for (const el of node) walk(el, depth + 1); return; }
    const cr = node.commentRenderer;
    if (cr && typeof cr === 'object') {
      const id = String(cr.commentId || '').trim();
      const text = readText(cr.contentText);
      if (id && text && !byId.has(id)) {
        const ab = cr.actionButtons?.commentActionButtonsRenderer || {};
        const likeBtn = ab.likeButton?.toggleButtonRenderer || {};
        const replyBtn = ab.replyButton?.buttonRenderer || {};
        const meta = threadMetaByCommentKey.get(id) || {};
        const entry = {
          id,
          author: readText(cr.authorText) || 'Utente',
          author_id: String(cr.authorEndpoint?.browseEndpoint?.browseId || ''),
          avatar_url: pickThumbnail(cr.authorThumbnail, ''),
          text,
          published_text: readText(cr.publishedTimeText),
          likes_text: readText(cr.voteCount),
          reply_count: Number(cr.replyCount || 0) || 0,
          is_pinned: Boolean(cr.pinnedCommentBadge),
          is_liked: Boolean(likeBtn.isToggled),
          replies_continuation: meta.repliesCont || '',
          reply_params: extractReplyParamsFromObject(replyBtn),
          like_action: extractActionCmdFromObject(likeBtn.defaultServiceEndpoint),
          unlike_action: extractActionCmdFromObject(likeBtn.toggledServiceEndpoint),
          delete_action: extractDeleteActionFromObject(cr.actionMenu),
          can_delete: Boolean(extractDeleteActionFromObject(cr.actionMenu)),
        };
        byId.set(id, entry);
        out.push(entry);
      }
      return;
    }
    for (const v of Object.values(node)) { if (v && typeof v === 'object') walk(v, depth + 1); }
  };
  walk(rawRoot, 0);

  return { comments: out, totalText };
}

async function getVideoComments(videoId, _forceAnon = false) {
  const vid = String(videoId || '').trim();
  if (!vid) return { ok: true, video_id: '', comments: [] };

  try {
    const yt = await getInnertube({ withPlayer: false, forceAnon: _forceAnon });
    let comments = [];
    let totalText = '';

    // 1) youtubei.js v13 getComments + arricchimento raw per token risposte, reply_params e like_action
    try {
      const res = await yt.getComments(vid);
      totalText = readText(res?.header?.count || res?.header?.comments_count || '');
      const rawParsed = res?.page ? extractCommentsFromRawJson(res.page) : { comments: [], totalText: '' };
      const rawById = new Map((rawParsed.comments || []).map((rc) => [rc.id, rc]));
      totalText = totalText || rawParsed.totalText;
      const threads = Array.isArray(res?.contents) ? res.contents : [];
      const seen = new Set();
      for (const th of threads) {
        const c = th?.comment || th;
        if (!c || typeof c !== 'object') continue;
        const id = String(c.comment_id || c.id || '').trim();
        const text = readText(c.content || c.content_text);
        if (!id || !text || seen.has(id)) continue;
        seen.add(id);
        const rawItem = rawById.get(id) || {};
        comments.push({
          id,
          author: readText(c.author?.name || c.author) || rawItem.author || 'Utente',
          author_id: extractBrowseId(c.author) || String(c.author?.id || '') || rawItem.author_id || '',
          avatar_url: pickThumbnail(c.author, '') || rawItem.avatar_url || '',
          text,
          published_text: readText(c.published || c.published_time) || rawItem.published_text || '',
          likes_text: readText(c.vote_count || c.like_count) || (typeof c.like_count === 'number' && c.like_count > 0 ? String(c.like_count) : '') || rawItem.likes_text || '',
          reply_count: Number(c.reply_count || th?.reply_count || rawItem.reply_count || 0) || 0,
          is_pinned: Boolean(c.is_pinned || rawItem.is_pinned),
          is_liked: Boolean(c.is_liked || rawItem.is_liked),
          replies_continuation: rawItem.replies_continuation || '',
          reply_params: rawItem.reply_params || '',
          like_action: rawItem.like_action || '',
          unlike_action: rawItem.unlike_action || '',
          delete_action: rawItem.delete_action || '',
          can_delete: Boolean(rawItem.can_delete || rawItem.delete_action),
        });
      }
      if (comments.length === 0 && rawParsed.comments.length > 0) comments = rawParsed.comments;
    } catch (_) {}

    // 2) Raw /next -> continuation: carica commenti se vuoti OPPURE arricchisci token like/reply/delete (persi da youtubei.js AST)
    const needsRawEnrich = comments.length === 0 || (
      !_forceAnon &&
      hasCookieAuth(loadStore()) &&
      !comments.some((c) => Boolean(c.like_action || c.reply_params || c.delete_action))
    );
    if (needsRawEnrich) {
      try {
        const next1 = await yt.actions.execute('/next', { videoId: vid });
        const token = findCommentsContinuation(next1?.data || next1);
        if (token) {
          const next2 = await yt.actions.execute('/next', { continuation: token });
          const rawParsed = extractCommentsFromRawJson(next2?.data || next2);
          totalText = totalText || rawParsed.totalText;
          if (comments.length === 0) {
            comments = rawParsed.comments;
          } else if (rawParsed.comments.length > 0) {
            const rawById = new Map(rawParsed.comments.map((rc) => [rc.id, rc]));
            comments = comments.map((c) => {
              const r = rawById.get(c.id);
              if (!r) return c;
              return {
                ...c,
                is_liked: Boolean(c.is_liked || r.is_liked),
                replies_continuation: c.replies_continuation || r.replies_continuation || '',
                reply_params: c.reply_params || r.reply_params || '',
                like_action: c.like_action || r.like_action || '',
                unlike_action: c.unlike_action || r.unlike_action || '',
                delete_action: c.delete_action || r.delete_action || '',
                can_delete: Boolean(c.can_delete || r.can_delete || r.delete_action),
              };
            });
          }
        }
      } catch (_) {}
    }

    if (comments.length === 0 && !_forceAnon && hasCookieAuth(loadStore())) {
      return getVideoComments(vid, true);
    }

    const stAuth = loadStore().auth || {};
    const myName = cleanText(stAuth.account_name || '').toLowerCase();
    const myHandle = cleanText(stAuth.account_handle || '').toLowerCase();
    const tagged = comments.slice(0, 50).map((c) => {
      const aLow = cleanText(c.author || '').toLowerCase();
      const isOwn = Boolean(
        c.can_delete ||
        c.delete_action ||
        (myHandle && aLow === myHandle) ||
        (myName && myName !== 'account youtube' && (aLow === myName || aLow === `@${myName.replace(/\s+/g, '')}`))
      );
      return { ...c, is_own: isOwn, can_delete: Boolean(c.can_delete || c.delete_action || isOwn) };
    });

    return {
      ok: true,
      video_id: vid,
      total_text: totalText,
      comments: tagged,
    };
  } catch (err) {
    if (!_forceAnon) return getVideoComments(vid, true);
    return {
      ok: false,
      error_code: 'YOUTUBE_COMMENTS_ERROR',
      message: `Impossibile caricare i commenti: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

async function postVideoComment(videoId, text) {
  const vid = String(videoId || '').trim();
  const clean = String(text || '').trim();
  if (!vid || !clean) {
    return { ok: false, error_code: 'BAD_REQUEST', message: 'Video o testo commento mancante.', retryable: false };
  }
  const store = loadStore();
  if (!isUserAuthenticated(store)) {
    return {
      ok: false,
      error_code: 'YOUTUBE_AUTH_REQUIRED',
      message: 'Accedi al tuo account YouTube per pubblicare un commento.',
      retryable: false,
    };
  }

  try {
    if (hasCookieAuth(store)) {
      const yt = await getInnertube({ withPlayer: false });
      let posted = false;
      let createdObj = null;
      const next1 = await yt.actions.execute('/next', { videoId: vid });
      const token = findCommentsContinuation(next1?.data || next1);
      const next2 = token ? await yt.actions.execute('/next', { continuation: token }) : next1;
      const createCommentParams = findCreateCommentParams(next2?.data || next2);
      if (createCommentParams) {
        const createResp = await yt.actions.execute('/comment/create_comment', {
          createCommentParams,
          commentText: clean,
        });
        posted = true;
        try {
          const parsedPosted = extractCommentsFromRawJson(createResp?.data || createResp);
          const postedFirst = parsedPosted.comments?.[0];
          if (postedFirst) {
            createdObj = postedFirst;
            if (postedFirst.author && !isGenericYouTubeLabel(postedFirst.author)) {
              const cur = loadStore();
              cur.auth = {
                ...(cur.auth || {}),
                account_name: postedFirst.author,
                account_avatar: postedFirst.avatar_url || cur.auth?.account_avatar || '',
                identity_version: IDENTITY_SCHEMA_VERSION,
              };
              saveStore(cur);
            }
          }
        } catch (_) {}
      }
      if (!posted && yt?.interact && typeof yt.interact.comment === 'function') {
        await yt.interact.comment(vid, clean);
        posted = true;
      }
      if (!posted) {
        throw new Error('Impossibile ottenere i parametri commento (verifica che i commenti siano attivi e il cookie valido).');
      }
      if (createdObj) {
        return {
          ok: true,
          comment: {
            ...createdObj,
            is_own: true,
            can_delete: true,
          },
        };
      }
    } else {
      const oauthYt = await getOAuthInnertube();
      try {
        if (!oauthYt?.interact || typeof oauthYt.interact.comment !== 'function') {
          throw new Error('NOT_SUPPORTED');
        }
        await oauthYt.interact.comment(vid, clean);
      } catch (_) {
        return {
          ok: false,
          error_code: 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS',
          message:
            'YouTube non consente di pubblicare commenti con il solo codice dispositivo TV. Accedi con il Cookie F12 nella finestra «Accedi a YouTube» per poter commentare.',
          retryable: false,
        };
      }
    }

    return {
      ok: true,
      comment: {
        id: `local_${Date.now().toString(36)}`,
        author: store.auth?.account_name || 'Tu',
        author_id: '',
        avatar_url: store.auth?.account_avatar || '',
        text: clean,
        published_text: 'Adesso',
        likes_text: '0',
        reply_count: 0,
        is_pinned: false,
        is_own: true,
        can_delete: true,
      },
    };
  } catch (err) {
    return {
      ok: false,
      error_code: 'YOUTUBE_COMMENT_POST_FAILED',
      message: `Impossibile pubblicare il commento: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

async function getCommentReplies(videoId, commentId, continuation = '') {
  const vid = String(videoId || '').trim();
  const cid = String(commentId || '').trim();
  let cont = String(continuation || '').trim();
  if (!vid || !cid) return { ok: false, error_code: 'BAD_REQUEST', message: 'ID video o commento mancante.', retryable: false };
  try {
    const yt = await getInnertube({ withPlayer: false });
    if (!cont) {
      try {
        const res = await yt.getComments(vid);
        const threads = Array.isArray(res?.contents) ? res.contents : [];
        const matchTh = threads.find((th) => String((th?.comment || th)?.comment_id || (th?.comment || th)?.id || '').trim() === cid);
        if (matchTh && typeof matchTh.getReplies === 'function') {
          const repFeed = await matchTh.getReplies();
          const rawRep = repFeed?.page ? extractCommentsFromRawJson(repFeed.page) : { comments: [] };
          const rawById = new Map((rawRep.comments || []).map((r) => [r.id, r]));
          const repItems = Array.isArray(repFeed?.replies) ? repFeed.replies : Array.isArray(repFeed?.contents) ? repFeed.contents : [];
          const parsed = [];
          const seen = new Set();
          for (const item of repItems) {
            const c = item?.comment || item;
            if (!c || typeof c !== 'object') continue;
            const id = String(c.comment_id || c.id || '').trim();
            const text = readText(c.content || c.content_text);
            if (!id || !text || seen.has(id) || id === cid) continue;
            seen.add(id);
            const ri = rawById.get(id) || {};
            parsed.push({
              id, author: readText(c.author?.name || c.author) || ri.author || 'Utente',
              author_id: extractBrowseId(c.author) || String(c.author?.id || '') || ri.author_id || '',
              avatar_url: pickThumbnail(c.author, '') || ri.avatar_url || '',
              text, published_text: readText(c.published || c.published_time) || ri.published_text || '',
              likes_text: readText(c.vote_count || c.like_count) || (typeof c.like_count === 'number' && c.like_count > 0 ? String(c.like_count) : '') || ri.likes_text || '',
              reply_count: 0, is_pinned: false, is_liked: Boolean(c.is_liked || ri.is_liked),
              like_action: ri.like_action || '', unlike_action: ri.unlike_action || '',
            });
          }
          if (parsed.length > 0) return { ok: true, video_id: vid, comment_id: cid, replies: parsed };
          if (rawRep.comments.length > 0) return { ok: true, video_id: vid, comment_id: cid, replies: rawRep.comments.filter((r) => r.id !== cid) };
        }
        if (res?.page) {
          const found = extractCommentsFromRawJson(res.page).comments.find((c) => c.id === cid);
          if (found?.replies_continuation) cont = found.replies_continuation;
        }
      } catch (_) {}
    }
    if (!cont) {
      const next1 = await yt.actions.execute('/next', { videoId: vid });
      const cTok = findCommentsContinuation(next1?.data || next1);
      if (cTok) {
        const next2 = await yt.actions.execute('/next', { continuation: cTok });
        const found = extractCommentsFromRawJson(next2?.data || next2).comments.find((c) => c.id === cid);
        if (found?.replies_continuation) cont = found.replies_continuation;
      }
    }
    if (!cont) return { ok: true, video_id: vid, comment_id: cid, replies: [] };
    const repResp = await yt.actions.execute('/next', { continuation: cont });
    const rawData = repResp?.data || repResp;
    const stAuth = loadStore().auth || {};
    const myName = cleanText(stAuth.account_name || '').toLowerCase();
    const myHandle = cleanText(stAuth.account_handle || '').toLowerCase();
    const reps = extractCommentsFromRawJson(rawData).comments
      .filter((r) => r.id !== cid)
      .map((r) => {
        const aLow = cleanText(r.author || '').toLowerCase();
        const isOwn = Boolean(
          r.can_delete ||
          r.delete_action ||
          (myHandle && aLow === myHandle) ||
          (myName && myName !== 'account youtube' && (aLow === myName || aLow === `@${myName.replace(/\s+/g, '')}`))
        );
        return { ...r, is_own: isOwn, can_delete: Boolean(r.can_delete || r.delete_action || isOwn) };
      });
    return { ok: true, video_id: vid, comment_id: cid, replies: reps, continuation: findNextContinuationToken(rawData) || '' };
  } catch (err) {
    return { ok: false, error_code: 'YOUTUBE_REPLIES_ERROR', message: `Impossibile caricare le risposte: ${err?.message || String(err)}`, retryable: true };
  }
}

async function replyToComment(videoId, commentId, replyParams, text) {
  const vid = String(videoId || '').trim();
  const cid = String(commentId || '').trim();
  const clean = String(text || '').trim();
  let params = String(replyParams || '').trim();
  if (!vid || !cid || !clean) return { ok: false, error_code: 'BAD_REQUEST', message: 'Dati risposta commento mancanti.', retryable: false };
  const store = loadStore();
  if (!isUserAuthenticated(store)) return { ok: false, error_code: 'YOUTUBE_AUTH_REQUIRED', message: 'Accedi al tuo account YouTube per rispondere ai commenti.', retryable: false };
  if (!hasCookieAuth(store)) return { ok: false, error_code: 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS', message: 'YouTube richiede l’accesso con Cookie F12 per rispondere ai commenti (il codice dispositivo TV non abilita questa azione).', retryable: false };
  try {
    const yt = await getInnertube({ withPlayer: false });
    let replied = false;
    let createdReply = null;

    if (!params) {
      try {
        const res = await yt.getComments(vid);
        const matchTh = (res?.contents || []).find((th) => String((th?.comment || th)?.comment_id || (th?.comment || th)?.id || '').trim() === cid);
        const targetComment = matchTh?.comment || matchTh;
        if (targetComment && typeof targetComment.reply === 'function') {
          const repResp = await targetComment.reply(clean);
          replied = true;
          try {
            const parsed = extractCommentsFromRawJson(repResp?.data || repResp);
            if (parsed.comments?.[0]) createdReply = parsed.comments[0];
          } catch (_) {}
        }
      } catch (_) {}
    }

    if (!replied && !params) {
      try {
        const next1 = await executeAuthenticatedYouTubePost(yt, '/next', { videoId: vid }, store);
        const cTok = findCommentsContinuation(next1?.data || next1);
        if (cTok) {
          const next2 = await executeAuthenticatedYouTubePost(yt, '/next', { continuation: cTok }, store);
          const found = extractCommentsFromRawJson(next2?.data || next2).comments.find((c) => c.id === cid);
          if (found?.reply_params) params = found.reply_params;
        }
      } catch (_) {}
    }

    if (!replied && !params) {
      params = buildCreateReplyParams(vid, cid);
    }

    if (!replied) {
      if (!params) {
        return {
          ok: false,
          error_code: 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS',
          message: 'YouTube non ha restituito i permessi di risposta per questo commento. Aggiorna il Cookie F12 in «Accedi a YouTube» e riprova.',
          retryable: false,
        };
      }
      const repResp = await executeAuthenticatedYouTubePost(
        yt,
        '/comment/create_comment_reply',
        { createReplyParams: params, commentText: clean },
        store
      );
      try {
        const parsed = extractCommentsFromRawJson(repResp?.data || repResp);
        if (parsed.comments?.[0]) createdReply = parsed.comments[0];
      } catch (_) {}
    }

    if (createdReply) {
      return { ok: true, reply: { ...createdReply, is_own: true, can_delete: true } };
    }
    return {
      ok: true,
      reply: {
        id: `local_rep_${Date.now().toString(36)}`,
        author: store.auth?.account_name || 'Tu',
        author_id: '',
        avatar_url: store.auth?.account_avatar || '',
        text: clean,
        published_text: 'Adesso',
        likes_text: '',
        reply_count: 0,
        is_pinned: false,
        is_liked: false,
        is_own: true,
        can_delete: true,
      },
    };
  } catch (err) {
    const rawMsg = err?.message || String(err);
    if (err?.status === 403 || /status 403/i.test(rawMsg)) {
      return {
        ok: false,
        error_code: 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS',
        message: 'YouTube ha rifiutato la risposta (HTTP 403): il Cookie F12 potrebbe essere scaduto o appartenere a un canale diverso. Copia un Cookie F12 aggiornato da youtube.com in «Accedi a YouTube» e riprova.',
        retryable: false,
      };
    }
    return { ok: false, error_code: 'YOUTUBE_REPLY_FAILED', message: `Impossibile inviare la risposta: ${rawMsg}`, retryable: true };
  }
}

async function deleteComment(videoId, commentId, deleteAction = '', parentCommentId = '') {
  const vid = String(videoId || '').trim();
  const cid = String(commentId || '').trim();
  let action = String(deleteAction || '').trim();
  const parentId = String(parentCommentId || '').trim();
  if (!vid || !cid) return { ok: false, error_code: 'BAD_REQUEST', message: 'ID video o commento mancante.', retryable: false };
  if (cid.startsWith('local_')) return { ok: true, comment_id: cid, local_only: true };

  const store = loadStore();
  if (!isUserAuthenticated(store)) {
    return { ok: false, error_code: 'YOUTUBE_AUTH_REQUIRED', message: 'Accedi al tuo account YouTube per eliminare i commenti.', retryable: false };
  }
  if (!hasCookieAuth(store)) {
    return { ok: false, error_code: 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS', message: 'YouTube richiede l’accesso con Cookie F12 per eliminare i commenti.', retryable: false };
  }

  try {
    const yt = await getInnertube({ withPlayer: false });
    let done = false;

    if (action) {
      try {
        await executeAuthenticatedYouTubePost(yt, '/comment/perform_comment_action', { actions: [action] }, store);
        done = true;
      } catch (_) {
        action = '';
      }
    }

    if (!done) {
      try {
        const res = await yt.getComments(vid);
        const threads = Array.isArray(res?.contents) ? res.contents : [];
        if (parentId) {
          const parentTh = threads.find((th) => String((th?.comment || th)?.comment_id || (th?.comment || th)?.id || '').trim() === parentId);
          if (parentTh && typeof parentTh.getReplies === 'function') {
            const repFeed = await parentTh.getReplies();
            const repItems = Array.isArray(repFeed?.replies) ? repFeed.replies : Array.isArray(repFeed?.contents) ? repFeed.contents : [];
            const targetRep = repItems.map((it) => it?.comment || it).find((c) => String(c?.comment_id || c?.id || '').trim() === cid);
            if (targetRep && typeof targetRep.delete === 'function') {
              await targetRep.delete();
              done = true;
            }
          }
        } else {
          const matchTh = threads.find((th) => String((th?.comment || th)?.comment_id || (th?.comment || th)?.id || '').trim() === cid);
          const targetComment = matchTh?.comment || matchTh;
          if (targetComment && typeof targetComment.delete === 'function') {
            await targetComment.delete();
            done = true;
          }
        }
      } catch (_) {}
    }

    if (!done) {
      const next1 = await yt.actions.execute('/next', { videoId: vid });
      const cTok = findCommentsContinuation(next1?.data || next1);
      if (cTok) {
        const next2 = await yt.actions.execute('/next', { continuation: cTok });
        const topComments = extractCommentsFromRawJson(next2?.data || next2).comments;
        if (parentId) {
          const parentObj = topComments.find((c) => c.id === parentId);
          if (parentObj?.replies_continuation) {
            const repResp = await yt.actions.execute('/next', { continuation: parentObj.replies_continuation });
            const repFound = extractCommentsFromRawJson(repResp?.data || repResp).comments.find((r) => r.id === cid);
            if (repFound?.delete_action) {
              await yt.actions.execute('/comment/perform_comment_action', { actions: [repFound.delete_action] });
              done = true;
            }
          }
        } else {
          const found = topComments.find((c) => c.id === cid);
          if (found?.delete_action) {
            await yt.actions.execute('/comment/perform_comment_action', { actions: [found.delete_action] });
            done = true;
          }
        }
      }
    }

    if (!done) {
      throw new Error('Impossibile trovare il permesso di eliminazione per questo commento (puoi eliminare solo i tuoi commenti).');
    }
    return { ok: true, comment_id: cid };
  } catch (err) {
    return { ok: false, error_code: 'YOUTUBE_COMMENT_DELETE_FAILED', message: `Impossibile eliminare il commento: ${err?.message || String(err)}`, retryable: true };
  }
}

async function likeComment(videoId, commentId, likeAction = '', liked = true) {
  const vid = String(videoId || '').trim();
  const cid = String(commentId || '').trim();
  let action = String(likeAction || '').trim();
  const wantLiked = Boolean(liked);
  if (!vid || !cid) return { ok: false, error_code: 'BAD_REQUEST', message: 'ID video o commento mancante.', retryable: false };
  const store = loadStore();
  if (!isUserAuthenticated(store)) return { ok: false, error_code: 'YOUTUBE_AUTH_REQUIRED', message: 'Accedi al tuo account YouTube per mettere Mi piace ai commenti.', retryable: false };
  if (!hasCookieAuth(store)) return { ok: false, error_code: 'YOUTUBE_COOKIE_REQUIRED_FOR_COMMENTS', message: 'YouTube richiede l’accesso con Cookie F12 per mettere Mi piace ai commenti.', retryable: false };
  try {
    const yt = await getInnertube({ withPlayer: false });
    let done = false;
    if (action) {
      try {
        await executeAuthenticatedYouTubePost(yt, '/comment/perform_comment_action', { actions: [action] }, store);
        done = true;
      } catch (_) {
        action = '';
      }
    }
    if (!done) {
      try {
        const res = await yt.getComments(vid);
        const matchTh = (res?.contents || []).find((th) => String((th?.comment || th)?.comment_id || (th?.comment || th)?.id || '').trim() === cid);
        const targetComment = matchTh?.comment || matchTh;
        if (targetComment) {
          if (wantLiked && typeof targetComment.like === 'function') {
            await targetComment.like();
            done = true;
          } else if (!wantLiked && typeof targetComment.unlike === 'function') {
            await targetComment.unlike();
            done = true;
          } else if (typeof targetComment.like === 'function') {
            await targetComment.like();
            done = true;
          }
        }
        if (!done && res?.page) {
          const found = extractCommentsFromRawJson(res.page).comments.find((c) => c.id === cid);
          const fallbackAction = wantLiked ? found?.like_action : found?.unlike_action || found?.like_action;
          if (fallbackAction) {
            await yt.actions.execute('/comment/perform_comment_action', { actions: [fallbackAction] });
            done = true;
          }
        }
      } catch (_) {}
    }
    // Fallback diretto su raw /next con header autenticati completi
    if (!done) {
      const next1 = await executeAuthenticatedYouTubePost(yt, '/next', { videoId: vid }, store);
      const cTok = findCommentsContinuation(next1?.data || next1);
      if (cTok) {
        const next2 = await executeAuthenticatedYouTubePost(yt, '/next', { continuation: cTok }, store);
        const found = extractCommentsFromRawJson(next2?.data || next2).comments.find((c) => c.id === cid);
        const fallbackAction = wantLiked ? found?.like_action : found?.unlike_action || found?.like_action;
        if (fallbackAction) {
          await executeAuthenticatedYouTubePost(yt, '/comment/perform_comment_action', { actions: [fallbackAction] }, store);
          done = true;
        }
      }
    }
    if (!done) throw new Error('Azione Mi piace non disponibile per questo commento.');
    return { ok: true, comment_id: cid, liked: wantLiked };
  } catch (err) {
    return { ok: false, error_code: 'YOUTUBE_COMMENT_LIKE_FAILED', message: `Impossibile aggiornare il Mi piace al commento: ${err?.message || String(err)}`, retryable: true };
  }
}

function extractExactCountFromLabel(label) {
  const s = cleanText(label);
  if (!s) return null;
  // Esempi: "Metti Mi piace a questo video insieme ad altre 12.345 persone", "like this video along with 1,234 other people"
  const m = s.match(/(\d{1,3}(?:[.,\s ]\d{3})+|\d+)/);
  if (!m) return null;
  const n = parseInt(m[1].replace(/[.,\s ]/g, ''), 10);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

async function getVideoEngagement(videoId) {
  const vid = String(videoId || '').trim();
  const store = loadStore();
  const authenticated = isUserAuthenticated(store);
  if (!vid) {
    return { ok: true, video_id: '', authenticated, like_count_text: '', rating: 'none' };
  }

  let defaultTitle = '';
  let toggledTitle = '';
  let defaultExact = null;
  let toggledExact = null;
  let factoidExact = null;
  let entityLikeCount = null;
  let rating = 'none';

  try {
    const yt = await getInnertube({ withPlayer: false });
    const nextResp = await yt.actions.execute('/next', { videoId: vid });
    const raw = nextResp?.data || nextResp;

    // 1) Controlla frameworkUpdates (stato like reale + likeCountEntityPayload)
    const mutations = raw?.frameworkUpdates?.entityBatchUpdate?.mutations;
    if (Array.isArray(mutations)) {
      for (const m of mutations) {
        const ls = m?.payload?.likeStatusEntityPayload?.likeStatus;
        if (ls === 'LIKE') rating = 'like';
        else if (ls === 'DISLIKE') rating = 'dislike';
        else if (ls === 'INDIFFERENT' && rating === 'none') rating = 'none';

        const lc = m?.payload?.likeCountEntityPayload || m?.payload?.likeCountEntity;
        if (lc && typeof lc === 'object') {
          const num = Number(lc.likeCountIfLikedNumber ?? lc.likeCountIfIndifferentNumber);
          if (Number.isFinite(num) && num >= 0 && entityLikeCount === null) {
            entityLikeCount = {
              indifferent: Number(lc.likeCountIfIndifferentNumber),
              liked: Number(lc.likeCountIfLikedNumber),
            };
          }
        }
      }
    }

    const visited = new Set();
    const walk = (node, depth) => {
      if (!node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
      visited.add(node);
      if (Array.isArray(node)) {
        for (const el of node) walk(el, depth + 1);
        return;
      }

      // Factoid della descrizione ("12.345" / "Mi piace") -> numero esatto
      const fr = node.factoidRenderer;
      if (fr && typeof fr === 'object' && factoidExact === null) {
        const lbl = readText(fr.label).toLowerCase();
        if (lbl.includes('mi piace') || lbl === 'likes' || lbl === 'like') {
          const acc = fr.accessibilityText || readText(fr.value);
          const parsed = extractExactCountFromLabel(acc);
          if (parsed !== null) factoidExact = parsed;
        }
      }

      const segVm = node.segmentedLikeDislikeButtonViewModel;
      if (segVm && typeof segVm === 'object') {
        const lvm = segVm.likeButtonViewModel?.likeButtonViewModel;
        const likeBtn = lvm?.toggleButtonViewModel?.toggleButtonViewModel;
        if (likeBtn) {
          if (likeBtn.togglingStatus === 'TOGGLE_BUTTON_STATUS_TOGGLED') {
            rating = 'like';
          }
          const defVm = likeBtn.defaultButtonViewModel?.buttonViewModel;
          const togVm = likeBtn.toggledButtonViewModel?.buttonViewModel;
          if (!defaultTitle && defVm?.title) defaultTitle = cleanText(defVm.title);
          if (!toggledTitle && togVm?.title) toggledTitle = cleanText(togVm.title);
          if (defaultExact === null && defVm?.accessibilityText) {
            defaultExact = extractExactCountFromLabel(defVm.accessibilityText);
          }
          if (toggledExact === null && togVm?.accessibilityText) {
            toggledExact = extractExactCountFromLabel(togVm.accessibilityText);
          }
        }
        const statusEnt = lvm?.likeStatusEntity?.likeStatus;
        if (statusEnt === 'LIKE') rating = 'like';
        else if (statusEnt === 'DISLIKE') rating = 'dislike';
      }

      const segOld = node.segmentedLikeDislikeButtonRenderer;
      if (segOld && typeof segOld === 'object') {
        const lb = segOld.likeButton?.toggleButtonRenderer;
        const db = segOld.dislikeButton?.toggleButtonRenderer;
        if (lb?.isToggled) rating = 'like';
        else if (db?.isToggled) rating = 'dislike';
        if (!defaultTitle) defaultTitle = readText(lb?.defaultText);
        if (!toggledTitle) toggledTitle = readText(lb?.toggledText);
        if (defaultExact === null) {
          defaultExact = extractExactCountFromLabel(lb?.defaultText?.accessibility?.accessibilityData?.label || '');
        }
        if (toggledExact === null) {
          toggledExact = extractExactCountFromLabel(lb?.toggledText?.accessibility?.accessibilityData?.label || '');
        }
      }

      for (const v of Object.values(node)) {
        if (v && typeof v === 'object') walk(v, depth + 1);
      }
    };
    walk(raw, 0);
  } catch (_) {}

  let exactNum = null;
  if (entityLikeCount) {
    const candidate = rating === 'like' ? entityLikeCount.liked : entityLikeCount.indifferent;
    if (Number.isFinite(candidate) && candidate >= 0) exactNum = candidate;
  }
  if (exactNum === null) {
    exactNum = rating === 'like' ? (toggledExact ?? factoidExact ?? defaultExact) : (defaultExact ?? factoidExact ?? toggledExact);
  }

  let likeCountText = '';
  if (exactNum !== null) {
    likeCountText = exactNum.toLocaleString('it-IT');
  } else {
    likeCountText = rating === 'like' ? (toggledTitle || defaultTitle) : (defaultTitle || toggledTitle);
  }

  return {
    ok: true,
    video_id: vid,
    authenticated,
    like_count_text: likeCountText,
    rating,
  };
}

async function rateVideo(videoId, rating = 'like') {
  const vid = String(videoId || '').trim();
  const r = rating === 'dislike' ? 'dislike' : rating === 'none' ? 'none' : 'like';
  const store = loadStore();
  if (!isUserAuthenticated(store)) {
    return {
      ok: false,
      error_code: 'YOUTUBE_AUTH_REQUIRED',
      message: 'Accedi al tuo account YouTube per mettere Mi piace o Non mi piace.',
      retryable: false,
    };
  }
  try {
    const yt = hasCookieAuth(store) ? await getInnertube({ withPlayer: false }) : await getOAuthInnertube();
    let done = false;
    if (yt?.interact) {
      try {
        if (r === 'like' && typeof yt.interact.like === 'function') {
          await yt.interact.like(vid);
          done = true;
        } else if (r === 'dislike' && typeof yt.interact.dislike === 'function') {
          await yt.interact.dislike(vid);
          done = true;
        } else if (r === 'none' && typeof yt.interact.removeRating === 'function') {
          await yt.interact.removeRating(vid);
          done = true;
        }
      } catch (_) {}
    }
    if (!done && yt?.actions) {
      const ep = r === 'like' ? '/like/like' : r === 'dislike' ? '/like/dislike' : '/like/removelike';
      await yt.actions.execute(ep, { target: { videoId: vid } });
    }
    return { ok: true, video_id: vid, rating: r };
  } catch (err) {
    return {
      ok: false,
      error_code: 'YOUTUBE_RATE_ERROR',
      message: `Impossibile inviare la valutazione su YouTube: ${err?.message || String(err)}`,
      retryable: true,
    };
  }
}

async function reportPlayback(videoId, _posSec = 0) {
  const vid = String(videoId || '').trim();
  const store = loadStore();
  if (!vid || !isUserAuthenticated(store)) {
    return { ok: true, reported: false };
  }
  try {
    const yt = hasCookieAuth(store) ? await getInnertube({ withPlayer: false }) : await getOAuthInnertube();
    if (!yt) return { ok: true, reported: false };
    const info = await yt.getBasicInfo(vid);
    if (info && typeof info.addToWatchHistory === 'function') {
      await info.addToWatchHistory();
      return { ok: true, reported: true };
    }
  } catch (_) {}
  return { ok: true, reported: false };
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
  const existing = store.history.find((h) => h.id === video.id);
  const incomingTitle = cleanText(video.title || '');
  const safeTitle =
    incomingTitle && incomingTitle !== video.id
      ? incomingTitle
      : existing?.title && existing.title !== video.id
        ? cleanText(existing.title)
        : incomingTitle || video.id;
  store.history = store.history.filter((h) => h.id !== video.id);
  store.history.unshift({
    ...(existing || {}),
    ...video,
    title: safeTitle,
    author: cleanText(video.author || existing?.author || ''),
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
    const isAuth = isUserAuthenticated(store);
    const hasOAuth = hasOAuthAuth(store);
    const prefQ = String(store.settings?.defaultQuality || '1080');
    const histMatch = (store.history || []).find((h) => h.id === vid);
    let yt = null;
    let info = null;

    // 1) Percorso rapido: se OAuth prova TV dedicato (sblocca +18), poi IOS -> TV su istanza pulita
    if (!store.settings?.useEmbedFallback) {
      if (hasOAuth) {
        try {
          const oauthYt = await getOAuthInnertube();
          if (oauthYt) {
            const candidate = await oauthYt.getBasicInfo(vid, 'TV');
            const sd = candidate?.streaming_data;
            if (
              sd?.hls_manifest_url ||
              (Array.isArray(sd?.formats) && sd.formats.some((f) => f && f.url)) ||
              (Array.isArray(sd?.adaptive_formats) && sd.adaptive_formats.some((f) => f && f.url))
            ) {
              info = candidate;
              yt = oauthYt;
            }
          }
        } catch (_) {}
      }

      if (!info) {
        try {
          const fastYt = await getFastStreamInnertube();
          for (const fastClient of ['IOS', 'TV', 'TV_EMBEDDED', 'ANDROID_VR']) {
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
        } catch (_) {}
      }
    }

    // 2) Fallback completo InnerTube
    const hasFastStream = Boolean(
      info?.streaming_data?.hls_manifest_url ||
        (Array.isArray(info?.streaming_data?.formats) && info.streaming_data.formats.some((f) => f && f.url)) ||
        (Array.isArray(info?.streaming_data?.adaptive_formats) && info.streaming_data.adaptive_formats.some((f) => f && f.url))
    );
    const fastStatus = String(info?.playability_status?.status || '').toUpperCase();
    const fastReason = String(info?.playability_status?.reason || '');
    const fastLooksAgeBlocked = Boolean(
      fastStatus === 'LOGIN_REQUIRED' ||
        fastStatus === 'AGE_CHECK_REQUIRED' ||
        /age|età|18|inappropriate|inappropriat|accedi per confermare|sign in to confirm/i.test(fastReason)
    );

    if ((!hasFastStream || fastLooksAgeBlocked) && !store.settings?.useEmbedFallback) {
      try {
        const profile = getRegionProfile(store.settings?.region);
        const directBypass = await fetchAgeBypassPlayerDirect(vid, profile.lang || 'it', profile.region || 'IT');
        if (directBypass) {
          info = directBypass;
        }
      } catch (_) {}
    }

    const hasBypassStream = Boolean(
      info?.streaming_data?.hls_manifest_url ||
        (Array.isArray(info?.streaming_data?.formats) && info.streaming_data.formats.some((f) => f && f.url)) ||
        (Array.isArray(info?.streaming_data?.adaptive_formats) && info.streaming_data.adaptive_formats.some((f) => f && f.url))
    );

    if (!hasBypassStream) {
      try {
        const fullYt = await getInnertube({ withPlayer: !store.settings?.useEmbedFallback });
        yt = fullYt;
        for (const client of ['IOS', 'ANDROID', 'WEB', 'MWEB']) {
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
      } catch (_) {}
    }

    if (!info) {
      const oembed = await fetchVideoOEmbed(vid);
      const fallbackTitle =
        oembed?.title ||
        (histMatch?.title && histMatch.title !== vid ? cleanText(histMatch.title) : '');
      const fallbackAuthor = oembed?.author || cleanText(histMatch?.author || '');
      const embedUrl = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(vid)}?autoplay=${store.settings?.autoplay ? 1 : 0}&rel=0`;
      return {
        ok: true,
        source: 'youtube',
        video_id: vid,
        title: fallbackTitle,
        author: fallbackAuthor,
        channel_id: '',
        description: '',
        duration_sec: 0,
        view_count: 0,
        is_live: false,
        thumbnail_url: oembed?.thumbnail_url || `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
        stream_type: 'embed',
        fallback_reason: 'Fallback embed diretto (InnerTube non disponibile)',
        playback_url: embedUrl,
        embed_url: embedUrl,
        audio_url: '',
        qualities: [],
      };
    }

    const bi = info.basic_info || {};
    let resolvedTitle = readText(bi.title);
    let resolvedAuthor = readText(bi.author);
    if (!resolvedTitle || resolvedTitle === vid) {
      const oembed = await fetchVideoOEmbed(vid);
      if (oembed?.title) resolvedTitle = oembed.title;
      if (!resolvedAuthor && oembed?.author) resolvedAuthor = oembed.author;
    }
    if ((!resolvedTitle || resolvedTitle === vid) && histMatch?.title && histMatch.title !== vid) {
      resolvedTitle = cleanText(histMatch.title);
    }
    if (!resolvedAuthor && histMatch?.author) {
      resolvedAuthor = cleanText(histMatch.author);
    }
    if (resolvedTitle === vid) resolvedTitle = '';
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
      title: resolvedTitle,
      author: resolvedAuthor,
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
        title: resolvedTitle,
        author: resolvedAuthor,
        channel_id: bi.channel_id || '',
        description: cleanText(bi.short_description || ''),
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
      title: resolvedTitle,
      author: resolvedAuthor,
      channel_id: bi.channel_id || '',
      description: cleanText(bi.short_description || ''),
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

async function getDownloadOptions(videoId) {
  const vid = String(videoId || '').trim();
  if (!vid) return { ok: false, error_code: 'BAD_REQUEST', message: 'ID video YouTube mancante.', retryable: false };
  try {
    const store = loadStore();
    // Carica sempre il player JS così fmt.decipher(player) risolve challenge n/signature evitando HTTP 403
    const ytWithPlayer = await getInnertube({ withPlayer: true }).catch(() => getInnertube({ withPlayer: false }));
    const oauthYt = hasOAuthAuth(store) ? await getOAuthInnertube().catch(() => null) : null;
    const player = ytWithPlayer?.session?.player || oauthYt?.session?.player || null;
    const cookieHeader = hasCookieAuth(store) ? String(store.auth.cookie || '').trim() : '';

    const clientsToTry = ['TV', 'ANDROID_VR', 'ANDROID', 'IOS', 'WEB'];
    const progressive = [];
    const seenProg = new Set();
    const adaptiveVideo = [];
    const seenAdap = new Set();
    const audioCandidates = [];
    const seenAudioUrls = new Set();
    let hlsManifestUrl = '';
    let bestBasicInfo = null;

    for (const client of clientsToTry) {
      try {
        const inst = client === 'TV' && oauthYt ? oauthYt : ytWithPlayer;
        if (!inst) continue;
        const cand = await inst.getBasicInfo(vid, client);
        const bi = cand?.basic_info;
        if (bi && !bestBasicInfo) bestBasicInfo = bi;
        if (bi?.is_live) {
          return { ok: false, error_code: 'YOUTUBE_LIVE_NOT_DOWNLOADABLE', message: 'Le dirette live non possono essere scaricate finché sono in corso.', retryable: false };
        }
        const sd = cand?.streaming_data;
        if (!sd) continue;
        if (!hlsManifestUrl && sd.hls_manifest_url) hlsManifestUrl = String(sd.hls_manifest_url);

        for (const f of [...(sd.formats || [])].filter((x) => x && x.has_video && x.has_audio).sort((a, b) => (b.height || 0) - (a.height || 0))) {
          const url = decipherFormatUrl(f, player);
          const label = f.quality_label || `${f.height || 360}p`;
          if (!url) continue;
          const key = `${label}:${client}`;
          if (seenProg.has(key)) continue;
          seenProg.add(key);
          progressive.push({ label, height: Number(f.height || 0) || 0, url, client, mime_type: String(f.mime_type || 'video/mp4'), content_length: Number(f.content_length || 0) || 0, requires_ffmpeg: false });
        }

        const adapResolved = (sd.adaptive_formats || [])
          .map((f) => ({ f, url: decipherFormatUrl(f, player), mime: String(f?.mime_type || '').toLowerCase() }))
          .filter((x) => Boolean(x.url));

        const mp4H264 = adapResolved.filter((x) => x.f.has_video && !x.f.has_audio && x.mime.includes('video/mp4') && x.mime.includes('avc1')).sort((a, b) => (b.f.height || 0) - (a.f.height || 0));
        const otherVid = adapResolved.filter((x) => x.f.has_video && !x.f.has_audio && x.mime.includes('video/mp4')).sort((a, b) => (b.f.height || 0) - (a.f.height || 0));
        for (const item of [...mp4H264, ...otherVid]) {
          const label = item.f.quality_label || `${item.f.height || 720}p`;
          const key = `${label}:${client}`;
          if (seenAdap.has(key)) continue;
          seenAdap.add(key);
          adaptiveVideo.push({ label, height: Number(item.f.height || 0) || 0, url: item.url, client, mime_type: String(item.f.mime_type || 'video/mp4'), content_length: Number(item.f.content_length || 0) || 0, requires_ffmpeg: true });
        }

        const m4aAudios = adapResolved.filter((x) => x.f.has_audio && !x.f.has_video && x.mime.includes('audio/mp4')).sort((a, b) => (b.f.bitrate || 0) - (a.f.bitrate || 0));
        const allAudios = m4aAudios.length > 0 ? m4aAudios : adapResolved.filter((x) => x.f.has_audio && !x.f.has_video).sort((a, b) => (b.f.bitrate || 0) - (a.f.bitrate || 0));
        for (const a of allAudios.slice(0, 2)) {
          if (seenAudioUrls.has(a.url)) continue;
          seenAudioUrls.add(a.url);
          audioCandidates.push({
            url: a.url,
            client,
            ext: a.mime.includes('webm') ? 'webm' : 'm4a',
            bitrate: Number(a.f.bitrate || 0) || 0,
          });
        }
        // Se abbiamo già trovato TV o ANDROID_VR + HLS o audio, basta raccogliere al massimo 3 client per velocità
        if (audioCandidates.length >= 2 && (progressive.length > 0 || adaptiveVideo.length > 0) && hlsManifestUrl) {
          break;
        }
      } catch (_) {
        continue;
      }
    }

    if (progressive.length === 0 && adaptiveVideo.length === 0 && audioCandidates.length === 0 && !hlsManifestUrl) {
      return { ok: false, error_code: 'YOUTUBE_DOWNLOAD_UNAVAILABLE', message: 'Impossibile estrarre i formati scaricabili per questo video (potrebbe essere live o protetto).', retryable: true };
    }

    const bestAudio = audioCandidates[0] || null;
    const qualityMap = new Map();
    for (const p of progressive) { if (!qualityMap.has(p.label)) qualityMap.set(p.label, p); }
    for (const a of adaptiveVideo) { if (!qualityMap.has(a.label)) qualityMap.set(a.label, a); }
    const videoQualities = [...qualityMap.values()].sort((a, b) => (b.height || 0) - (a.height || 0));

    return {
      ok: true,
      video_id: vid,
      title: readText(bestBasicInfo?.title) || vid,
      author: readText(bestBasicInfo?.author) || '',
      duration_sec: Number(bestBasicInfo?.duration || 0) || 0,
      progressive,
      adaptive_video: adaptiveVideo,
      video_qualities: videoQualities,
      best_audio_url: bestAudio ? bestAudio.url : '',
      best_audio_ext: bestAudio ? bestAudio.ext : 'm4a',
      audio_candidates: audioCandidates,
      hls_manifest_url: hlsManifestUrl,
      cookie_header: cookieHeader,
    };
  } catch (err) {
    return { ok: false, error_code: 'YOUTUBE_DOWNLOAD_ERROR', message: `Impossibile preparare il download: ${err?.message || String(err)}`, retryable: true };
  }
}

async function testConnection() {
  const store = loadStore();
  const profile = getRegionProfile(store.settings?.region);
  const cookie = hasCookieAuth(store) ? String(store.auth.cookie).trim() : '';
  const oauth = hasOAuthAuth(store) ? store.auth.credentials : null;

  if (!cookie && !oauth?.access_token) {
    return {
      ok: true,
      valid: false,
      auth_mode: 'none',
      error_code: 'NOT_AUTHENTICATED',
      message: "Nessun account YouTube collegato. Usa 'Accedi' per collegarlo.",
    };
  }

  if (cookie) {
    try {
      const data = await fetchRealBrowserHomeData(cookie, profile);
      const valid = Boolean(data && !responseIndicatesLoggedOut(data));
      diag('auth.test_connection', { status: valid ? 'ok' : 401, reason: valid ? 'cookie_ok' : 'cookie_expired' });
      return {
        ok: true,
        valid,
        auth_mode: 'cookie',
        error_code: valid ? 'OK' : 'SESSION_EXPIRED',
        account_name: String(store.auth?.account_name || ''),
        account_handle: String(store.auth?.account_handle || ''),
        message: valid
          ? `Connessione Cookie valida${store.auth?.account_name ? `: collegato come ${store.auth.account_name}` : ''}.`
          : 'Sessione Cookie scaduta su YouTube: ricollega l’account.',
      };
    } catch (err) {
      diag('auth.test_connection', { status: err?.status || 'error', reason: err?.message || 'cookie_test_failed' });
      return {
        ok: true,
        valid: false,
        auth_mode: 'cookie',
        error_code: isHttpAuthError(err) ? 'SESSION_EXPIRED' : 'NETWORK_ERROR',
        account_name: String(store.auth?.account_name || ''),
        account_handle: String(store.auth?.account_handle || ''),
        message: isHttpAuthError(err)
          ? 'Sessione Cookie scaduta o rifiutata da YouTube: ricollega l’account.'
          : `Test connessione cookie fallito: ${sanitizeYouTubeDiagnosticText(err?.message || String(err))}`,
      };
    }
  }

  try {
    const data = await executeDirectOAuthTvPost('/browse', { browseId: 'FEwhat_to_watch' }, oauth.access_token, profile, { throwOnError: true });
    const valid = Boolean(data && !responseIndicatesLoggedOut(data));
    diag('auth.test_connection', { status: valid ? 'ok' : 401, reason: valid ? 'oauth_ok' : 'oauth_expired' });
    return {
      ok: true,
      valid,
      auth_mode: 'oauth',
      error_code: valid ? 'OK' : 'OAUTH_EXPIRED',
      account_name: String(store.auth?.account_name || ''),
      account_handle: String(store.auth?.account_handle || ''),
      message: valid
        ? `Connessione OAuth valida${store.auth?.account_name ? `: collegato come ${store.auth.account_name}` : ''}.`
        : 'Token OAuth scaduto o revocato: premi Ricollega.',
    };
  } catch (err) {
    diag('auth.test_connection', { status: err?.status || 'error', reason: err?.message || 'oauth_test_failed' });
    return {
      ok: true,
      valid: false,
      auth_mode: 'oauth',
      error_code: isHttpAuthError(err) ? 'OAUTH_EXPIRED' : 'NETWORK_ERROR',
      account_name: String(store.auth?.account_name || ''),
      account_handle: String(store.auth?.account_handle || ''),
      message: isHttpAuthError(err)
        ? 'Token OAuth scaduto o revocato: ricollega l’account.'
        : `Test connessione OAuth fallito: ${sanitizeYouTubeDiagnosticText(err?.message || String(err))}`,
    };
  }
}

module.exports = {
  getRecommendedHome,
  getHome,
  search,
  getChannel,
  getSubscriptionsFeed,
  getState,
  getAuthStatus,
  startDeviceAuth,
  pollDeviceAuth,
  loginWithToken,
  logoutAuth,
  syncAccountSubscriptions,
  testConnection,
  getDiagnosticLogs,
  clearDiagnosticLogs,
  diag,
  sanitizeYouTubeDiagnosticText,
  getVideoEngagement,
  rateVideo,
  getVideoComments,
  postVideoComment,
  getCommentReplies,
  replyToComment,
  likeComment,
  deleteComment,
  getDownloadOptions,
  reportPlayback,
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
  resetInnertube,
};
