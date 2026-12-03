# 05_modulo_youtube.md

## FILE: modules_src/youtube/manifest.json
```json
{
  "id": "youtube",
  "name": "YouTube",
  "description": "Video, Shorts, Live, Iscrizioni e Playlist stile FreeTube con WatchParty sincronizzato.",
  "icon": "icon.png",
  "category": "video",
  "version": "1.0.2",
  "min_core": "0.1.0",
  "watchparty_protocol": 1,
  "ui_page": "youtube",
  "entry": {
    "electron": "youtube_service.js"
  },
  "permissions": ["network", "proxy_media", "proxy_hls", "local_storage", "ipc_main", "watch_party"],
  "dependencies": ["electron", "youtubei.js"],
  "files": {},
  "changelog": "Ricerca senza filtri età UE, accesso OAuth2 con codice dispositivo (+18), tendenze per regione reale e merge cronologico delle iscrizioni."
}
```

## FILE: modules_src/youtube/youtube_service.js
```javascript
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

function getRegionProfile(regionCode) {
  const reg = String(regionCode || 'IT').trim().toUpperCase() || 'IT';
  return {
    region: reg,
    ...(REGION_PROFILES[reg] || REGION_PROFILES.US),
  };
}

let pendingAuthFlow = null;

let ytBrowsePromise = null;
let ytBrowseKey = '';
let ytBrowseCreatedAt = 0;
let ytPlayerPromise = null;
let ytPlayerKey = '';
let ytPlayerCreatedAt = 0;
let ytFastStreamPromise = null;
let ytFastStreamKey = '';
let ytFastStreamCreatedAt = 0;
const YT_INSTANCE_TTL_MS = 35 * 60 * 1000;
const subFeedCache = new Map();

function resetInnertube() {
  ytBrowsePromise = null;
  ytBrowseCreatedAt = 0;
  ytPlayerPromise = null;
  ytPlayerCreatedAt = 0;
  ytFastStreamPromise = null;
  ytFastStreamCreatedAt = 0;
}

/**
 * Fetch resiliente per youtubei.js v13:
 * usa `globalThis.fetch` (piena compatibilità con `Platform.shim.Request` di youtubei.js) con timeout esplicito,
 * e se fallisce a livello di rete/DNS/proxy fa fallback automatico allo stack Chromium nativo di Electron (`net.fetch`).
 */
async function scenaFetch(input, init) {
  // youtubei.js v13 crea oggetti Request con il proprio `undici` (diverso da globalThis.Request):
  // normalizziamo sempre URL, headers e body prima di chiamare globalThis.fetch o electron.net.fetch!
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
  const collectHeaders = (rawHeaders) => {
    if (!rawHeaders) return;
    if (typeof rawHeaders.forEach === 'function') {
      rawHeaders.forEach((v, k) => {
        hdrs[k] = v;
      });
    } else if (Array.isArray(rawHeaders)) {
      for (const [k, v] of rawHeaders) {
        hdrs[k] = v;
      }
    } else if (typeof rawHeaders === 'object') {
      Object.assign(hdrs, rawHeaders);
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
    // Fallback allo stack rete Chromium nativo di Electron (proxy di sistema, IPv4/IPv6 happy-eyeballs)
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

function loadStore() {
  const base = {
    subscriptions: [],
    playlists: [{ id: 'watch-later', name: 'Guarda più tardi', videos: [], created_at: Date.now() }],
    history: [],
    settings: { ...DEFAULT_SETTINGS },
    auth: {
      authenticated: false,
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
}

async function loadYoutubeiLib() {
  if (ytLibCache) return ytLibCache;
  try {
    ytLibCache = await import('youtubei.js');
    return ytLibCache;
  } catch (localErr) {
    if (externalYtLoader) {
      ytLibCache = await externalYtLoader();
      return ytLibCache;
    }
    throw localErr;
  }
}

async function applySavedAuth(yt) {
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
 * Crea/riusa sessione InnerTube seguendo esattamente il pattern FreeTube (`local.js`).
 */
async function getInnertube({ withPlayer = false } = {}) {
  const store = loadStore();
  const profile = getRegionProfile(store.settings?.region);
  const region = profile.region;
  const lang = profile.lang || String(store.settings?.lang || 'it').trim() || 'it';
  const authKey = store.auth?.credentials?.access_token ? 'auth' : 'anon';
  const key = `${lang}:${region}:${authKey}`;

  const createClient = async (retrievePlayer) => {
    const mod = await loadYoutubeiLib();
    ytLibCache = mod;
    const { Innertube, Log, UniversalCache } = mod;
    if (Log && Log.Level) {
      Log.setLevel(Log.Level.NONE);
    }
    const yt = await Innertube.create({
      lang,
      location: region,
      enable_safety_mode: false,
      // Recupera sempre clientVersion e visitorData aggiornati da YouTube (sw.js_data)
      // perché la versione hardcoded in youtubei.js v13 (2025) viene rifiutata da /browse e /search!
      generate_session_locally: false,
      retrieve_innertube_config: true,
      enable_session_cache: false,
      retrieve_player: Boolean(retrievePlayer),
      fetch: scenaFetch,
      cache: retrievePlayer ? new UniversalCache(false) : undefined,
    });
    await applySavedAuth(yt);
    return yt;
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
      // Se Player.create() fallisce (es. modifica YouTube base.js), continua comunque senza player JS
      return getInnertube({ withPlayer: false });
    }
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
 * Istanza InnerTube ultra-rapida per l'estrazione stream (IOS HLS / TV):
 * non scarica `sw.js_data` né `base.js` (evitando UND_ERR_HEADERS_OVERFLOW e 4-8s di attesa).
 */
async function getFastStreamInnertube() {
  const store = loadStore();
  const profile = getRegionProfile(store.settings?.region);
  const region = profile.region;
  const lang = profile.lang || String(store.settings?.lang || 'it').trim() || 'it';
  const authKey = store.auth?.credentials?.access_token ? 'auth' : 'anon';
  const key = `${lang}:${region}:${authKey}`;
  const expired = ytFastStreamCreatedAt > 0 && Date.now() - ytFastStreamCreatedAt > YT_INSTANCE_TTL_MS;
  if (!ytFastStreamPromise || ytFastStreamKey !== key || expired) {
    ytFastStreamKey = key;
    ytFastStreamCreatedAt = Date.now();
    ytFastStreamPromise = (async () => {
      const mod = await loadYoutubeiLib();
      ytLibCache = mod;
      const { Innertube, Log } = mod;
      if (Log && Log.Level) {
        Log.setLevel(Log.Level.NONE);
      }
      const yt = await Innertube.create({
        lang,
        location: region,
        enable_safety_mode: false,
        generate_session_locally: true,
        retrieve_innertube_config: false,
        enable_session_cache: false,
        retrieve_player: false,
        fetch: scenaFetch,
      });
      await applySavedAuth(yt);
      return yt;
    })().catch((err) => {
      ytFastStreamPromise = null;
      ytFastStreamCreatedAt = 0;
      throw err;
    });
  }
  return ytFastStreamPromise;
}

function readText(node) {
  if (!node) return '';
  if (typeof node === 'string') return node;
  if (typeof node.toString === 'function' && node.text !== undefined) return String(node.text || '');
  if (Array.isArray(node.runs)) return node.runs.map((r) => r.text || '').join('');
  if (typeof node.simpleText === 'string') return node.simpleText;
  if (typeof node.toString === 'function') {
    const s = node.toString();
    return s === '[object Object]' ? '' : s;
  }
  return '';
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
  const isShort = Boolean(
    forceShort ||
      nodeType === 'ShortsLockupView' ||
      nodeType === 'ReelItem' ||
      String(raw.endpoint?.metadata?.url || raw.on_tap?.metadata?.url || '').includes('/shorts/') ||
      (!isLive && durSec > 0 && durSec <= 62 && title.toLowerCase().includes('#short'))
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

function walkFeedNodes(root, visitor, maxDepth = 7) {
  const visited = new Set();
  const walk = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > maxDepth || visited.has(node)) return;
    visited.add(node);

    if (Array.isArray(node)) {
      for (const el of node) walk(el, depth);
      return;
    }

    try {
      visitor(node);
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
        walk(child, depth + 1);
      }
    }
  };
  walk(root, 0);
}

function extractVideosFromFeed(feed, fallbackAuthor = '', fallbackAuthorId = '', forceShort = false) {
  const out = [];
  const seen = new Set();

  walkFeedNodes(feed, (node) => {
    const norm = normalizeVideo(node, fallbackAuthor, fallbackAuthorId, forceShort);
    if (norm && !seen.has(norm.id)) {
      seen.add(norm.id);
      out.push(norm);
    }
  });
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

  const walkRaw = (node, depth) => {
    if (!node || typeof node !== 'object' || depth > 22 || visited.has(node)) return;
    visited.add(node);

    if (Array.isArray(node)) {
      for (const el of node) walkRaw(el, depth + 1);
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
        out.push({
          source: 'youtube',
          id,
          title,
          author,
          author_id: authorId,
          thumbnail_url: pickThumbnail(vr.thumbnail, id),
          duration_sec: 0,
          duration_text: isLive ? 'LIVE' : forceShort ? 'SHORT' : durText,
          views_text: viewsText,
          published_text: publishedText,
          is_live: isLive,
          is_short: Boolean(forceShort),
        });
      }
      return;
    }

    // 2) lockupViewModel (formato YouTube 2025/2026)
    const lv = node.lockupViewModel;
    if (lv && typeof lv === 'object' && lv.contentType !== 'LOCKUP_CONTENT_TYPE_PLAYLIST') {
      const id =
        (typeof lv.contentId === 'string' && !lv.contentId.startsWith('PL') && !lv.contentId.startsWith('UC') ? lv.contentId : '') ||
        lv.rendererContext?.commandContext?.onTap?.innertubeCommand?.watchEndpoint?.videoId ||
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
        const overlays = lv.contentImage?.thumbnailViewModel?.overlays || [];
        for (const ov of overlays) {
          for (const b of ov?.thumbnailBottomOverlayViewModel?.badges || []) {
            const bt = String(b?.thumbnailBadgeViewModel?.text || '').trim();
            if (bt) {
              durText = bt;
              break;
            }
          }
        }
        const isLive = /dal vivo|live/i.test(durText);
        out.push({
          source: 'youtube',
          id,
          title,
          author,
          author_id: authorId,
          thumbnail_url: pickThumbnail(lv.contentImage?.thumbnailViewModel?.image, id),
          duration_sec: 0,
          duration_text: isLive ? 'LIVE' : forceShort ? 'SHORT' : durText,
          views_text: viewsText,
          published_text: publishedText,
          is_live: isLive,
          is_short: Boolean(forceShort),
        });
      }
      return;
    }

    for (const val of Object.values(node)) {
      if (val && typeof val === 'object') {
        walkRaw(val, depth + 1);
      }
    }
  };

  walkRaw(rawRoot, 0);
  return out;
}

async function getHome(tab = 'videos', _retry = false) {
  try {
    const store = loadStore();
    const profile = getRegionProfile(store.settings?.region);
    const yt = await getInnertube({ withPlayer: false });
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
          } catch (_) {}
        }
        if (found.length === 0 && resp?.data) {
          found = extractVideosFromRawJson(resp.data);
        }
        videos = [...videos, ...found];
      } catch (_) {}
    }

    // 2) HomeFeed (homepage YouTube)
    if (videos.length < 18) {
      try {
        const home = await yt.getHomeFeed();
        let found = extractVideosFromFeed(home);
        if (found.length === 0) found = extractVideosFromRawJson(home?.page || home);
        videos = [...videos, ...found];
      } catch (_) {}
    }

    // 3) yt.getTrending() (se ancora attivo nella regione)
    if (videos.length < 18) {
      try {
        const trending = await yt.getTrending();
        let found = extractVideosFromFeed(trending);
        if (found.length === 0) found = extractVideosFromRawJson(trending?.page || trending);
        videos = [...videos, ...found];
      } catch (_) {}
    }

    // 4) Fallback ricerca tendenze localizzate per la regione scelta (parsed + raw /search JSON)
    if (videos.length < 12) {
      for (const q of profile.trendingQueries) {
        if (videos.length >= 24) break;
        try {
          const res = await yt.search(q, { type: 'video' });
          let found = extractVideosFromFeed(res);
          if (found.length === 0) found = extractVideosFromRawJson(res?.page || res);
          videos = [...videos, ...found];
        } catch (_) {}
        if (videos.length < 12) {
          try {
            const rawSearch = await yt.actions.execute('/search', { query: q });
            if (rawSearch?.data) {
              videos = [...videos, ...extractVideosFromRawJson(rawSearch.data)];
            }
          } catch (_) {}
        }
      }
    }

    const dedup = [];
    const seen = new Set();
    for (const v of videos) {
      if (!seen.has(v.id)) {
        seen.add(v.id);
        dedup.push(v);
      }
    }
    if (dedup.length === 0 && !_retry) {
      resetInnertube();
      return getHome(tab, true);
    }
    return { ok: true, tab: 'videos', region: profile.region, videos: dedup.slice(0, 36), posts: [] };
  } catch (err) {
    if (!_retry) {
      resetInnertube();
      return getHome(tab, true);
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
        try {
          const comm = await tabCh.getCommunity();
          posts = extractPostsFromFeed(comm, info.name, info.id, info.avatar_url);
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

async function getSubscriptionsFeed(tab = 'videos', force = false) {
  const store = loadStore();
  const subs = store.subscriptions || [];
  const t = String(tab || 'videos').toLowerCase();
  if (subs.length === 0) {
    return { ok: true, tab: t, subscriptions_count: 0, videos: [], posts: [] };
  }

  const cacheKey = `${t}:${store.settings?.region || 'IT'}:${subs.map((s) => s.id).join(',')}`;
  const cached = subFeedCache.get(cacheKey);
  if (!force && cached && Date.now() - cached.ts < 240_000) {
    return cached.data;
  }

  // Carica fino a 24 canali in parallelo a batch di 6 e unisce cronologicamente (merge per data di uscita)
  const batchSubs = subs.slice(0, 24);
  const allVideos = [];
  const allPosts = [];
  const seenV = new Set();
  const seenP = new Set();

  for (let i = 0; i < batchSubs.length; i += 6) {
    const chunk = batchSubs.slice(i, i + 6);
    const results = await Promise.all(
      chunk.map((sub) =>
        getChannel(sub.id, t).catch(() => ({ ok: false, videos: [], posts: [] }))
      )
    );
    for (const r of results) {
      if (!r || !r.ok) continue;
      const chVids = (r.videos || []).slice(0, 8);
      chVids.forEach((v, idx) => {
        if (!seenV.has(v.id)) {
          seenV.add(v.id);
          allVideos.push({
            video: v,
            ageSec: parsePublishedAgeSec(v.published_text, v.is_live),
            rankInChannel: idx,
          });
        }
      });
      const chPosts = (r.posts || []).slice(0, 5);
      chPosts.forEach((p, idx) => {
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

  // Merge cronologico: dal più recente al più vecchio (a parità di data, alterna i creator con rankInChannel)
  allVideos.sort((a, b) => {
    if (a.ageSec !== b.ageSec) return a.ageSec - b.ageSec;
    return a.rankInChannel - b.rankInChannel;
  });
  allPosts.sort((a, b) => {
    if (a.ageSec !== b.ageSec) return a.ageSec - b.ageSec;
    return a.rankInChannel - b.rankInChannel;
  });

  const payload = {
    ok: true,
    tab: t,
    subscriptions_count: subs.length,
    videos: allVideos.map((x) => x.video).slice(0, 80),
    posts: allPosts.map((x) => x.post).slice(0, 50),
  };
  subFeedCache.set(cacheKey, { ts: Date.now(), data: payload });
  return payload;
}

// --- Gestione FreeTube Store (Iscrizioni, Playlist, Cronologia, Impostazioni, Importazione FreeTube) ---

function getState() {
  const store = loadStore();
  return {
    ok: true,
    subscriptions: store.subscriptions,
    playlists: store.playlists,
    history: store.history,
    settings: store.settings,
    auth: {
      authenticated: Boolean(store.auth?.credentials?.access_token),
      account_name: String(store.auth?.account_name || ''),
      account_handle: String(store.auth?.account_handle || ''),
      account_avatar: String(store.auth?.account_avatar || ''),
    },
  };
}

function getAuthStatus() {
  const store = loadStore();
  return {
    ok: true,
    authenticated: Boolean(store.auth?.credentials?.access_token),
    account_name: String(store.auth?.account_name || ''),
    account_handle: String(store.auth?.account_handle || ''),
    account_avatar: String(store.auth?.account_avatar || ''),
  };
}

async function startDeviceAuth() {
  try {
    const mod = await loadYoutubeiLib();
    ytLibCache = mod;
    const { Innertube, Log } = mod;
    if (Log && Log.Level) {
      Log.setLevel(Log.Level.NONE);
    }
    const store = loadStore();
    const profile = getRegionProfile(store.settings?.region);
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
        flowState.expires_at = Date.now() + (Number(data?.expires_in || 900) * 1000);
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
            const acc = await yt.account.getInfo();
            const first = acc?.contents?.contents?.[0] || acc?.contents?.[0] || acc;
            accountName =
              readText(first?.account_name) ||
              readText(first?.name) ||
              readText(acc?.account_name) ||
              accountName;
            accountHandle = readText(first?.channel_handle) || readText(first?.handle) || '';
            accountAvatar = pickThumbnail(first?.account_photo || first?.avatar || first, '');
          } catch (_) {}

          const cur = loadStore();
          cur.auth = {
            authenticated: true,
            credentials,
            account_name: accountName,
            account_handle: accountHandle,
            account_avatar: accountAvatar,
          };
          saveStore(cur);
          resetInnertube();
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
    credentials: null,
    account_name: '',
    account_handle: '',
    account_avatar: '',
  };
  saveStore(store);
  resetInnertube();
  return { ok: true, authenticated: false, account_name: '', account_handle: '', account_avatar: '' };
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
  store.history = store.history.filter((h) => h.id !== video.id);
  store.history.unshift({
    ...video,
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
    const isAuth = Boolean(store.auth?.credentials?.access_token);
    const prefQ = String(store.settings?.defaultQuality || '1080');
    let yt = null;
    let info = null;

    // 1) Percorso rapido (~300ms): se autenticato usa TV prima (supporta OAuth e sblocca video +18!), altrimenti IOS HLS -> TV
    const fastClients = isAuth ? ['TV', 'IOS'] : ['IOS', 'TV'];
    if (!store.settings?.useEmbedFallback) {
      try {
        const fastYt = await getFastStreamInnertube();
        for (const fastClient of fastClients) {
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
      } catch (_) {
        // Procedi al percorso completo con player JS
      }
    }

    // 2) Fallback completo InnerTube (solo se il percorso rapido non ha trovato HLS/URL diretti)
    const hasFastStream = Boolean(
      info?.streaming_data?.hls_manifest_url ||
        (Array.isArray(info?.streaming_data?.formats) && info.streaming_data.formats.some((f) => f && f.url)) ||
        (Array.isArray(info?.streaming_data?.adaptive_formats) && info.streaming_data.adaptive_formats.some((f) => f && f.url))
    );
    if (!hasFastStream) {
      try {
        const fullYt = await getInnertube({ withPlayer: !store.settings?.useEmbedFallback });
        yt = fullYt;
        const fullClients = isAuth ? ['TV', 'IOS', 'ANDROID', 'WEB', 'MWEB'] : ['IOS', 'ANDROID', 'WEB', 'MWEB'];
        for (const client of fullClients) {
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
      } catch (_) {
        // Se fallisce tutto ma abbiamo almeno metadata o vid, usiamo embed fallback
      }
    }

    if (!info) {
      const embedUrl = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(vid)}?autoplay=${store.settings?.autoplay ? 1 : 0}&rel=0`;
      return {
        ok: true,
        source: 'youtube',
        video_id: vid,
        title: vid,
        author: '',
        channel_id: '',
        description: '',
        duration_sec: 0,
        view_count: 0,
        is_live: false,
        thumbnail_url: `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
        stream_type: 'embed',
        fallback_reason: 'Fallback embed diretto (InnerTube non disponibile)',
        playback_url: embedUrl,
        embed_url: embedUrl,
        audio_url: '',
        qualities: [],
      };
    }

    const bi = info.basic_info || {};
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
      title: bi.title || vid,
      author: bi.author || '',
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
        title: bi.title || vid,
        author: bi.author || '',
        channel_id: bi.channel_id || '',
        description: bi.short_description || '',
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
      title: bi.title || vid,
      author: bi.author || '',
      channel_id: bi.channel_id || '',
      description: bi.short_description || '',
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

module.exports = {
  getHome,
  search,
  getChannel,
  getSubscriptionsFeed,
  getState,
  getAuthStatus,
  startDeviceAuth,
  pollDeviceAuth,
  logoutAuth,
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
};
```

## FILE: src/modules/youtube/components/YouTubeAuthModal.tsx
```tsx
import { useEffect, useState } from 'react';
import { Check, Copy, ExternalLink, KeyRound, RefreshCw, ShieldCheck, X } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IYouTubeDeviceAuthStart } from '@/shared/types/scena.types';
import { youtubeKeys } from '../hooks/youtubeKeys';

interface IYouTubeAuthModalProps {
  open: boolean;
  onClose: () => void;
  onSuccess?: () => void;
  reason?: string;
}

export function YouTubeAuthModal({ open, onClose, onSuccess, reason }: IYouTubeAuthModalProps) {
  const queryClient = useQueryClient();
  const [flow, setFlow] = useState<IYouTubeDeviceAuthStart | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);

  const startFlow = async () => {
    setLoading(true);
    setError('');
    setCopied(false);
    setFlow(null);
    try {
      const res = await scenaClient.startYouTubeDeviceAuth();
      setFlow(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Impossibile generare il codice YouTube.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) {
      setFlow(null);
      setError('');
      setCopied(false);
      return;
    }
    void startFlow();
  }, [open]);

  useEffect(() => {
    if (!open || !flow?.user_code) return;
    const intervalMs = Math.max(3500, (flow.interval || 5) * 1000);
    const timer = window.setInterval(async () => {
      try {
        const res = await scenaClient.pollYouTubeDeviceAuth();
        if (res.status === 'authorized') {
          window.clearInterval(timer);
          queryClient.invalidateQueries({ queryKey: youtubeKeys.all });
          onSuccess?.();
          onClose();
        } else if (res.status === 'expired') {
          window.clearInterval(timer);
          setFlow(null);
          setError('Codice scaduto. Genera un nuovo codice.');
        } else if (res.status === 'error') {
          window.clearInterval(timer);
          setFlow(null);
          setError(res.message || 'Errore durante l’autenticazione YouTube.');
        }
      } catch {
        // Continua polling fino alla scadenza
      }
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [open, flow, queryClient, onClose, onSuccess]);

  if (!open) return null;

  const handleCopyAndOpen = async () => {
    if (!flow) return;
    try {
      if (window.scena?.copyText) {
        await window.scena.copyText(flow.user_code);
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(flow.user_code);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // ignora
    }
    const targetUrl = flow.verification_url || 'https://www.google.com/device';
    if (window.scena?.openExternal) {
      await window.scena.openExternal(targetUrl);
    } else {
      window.open(targetUrl, '_blank', 'noopener,noreferrer');
    }
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        backgroundColor: 'rgba(0,0,0,0.68)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 90,
        padding: 16,
      }}
      onClick={onClose}
      role="presentation"
    >
      <div
        className="ft-card"
        style={{ width: '100%', maxWidth: 460, display: 'flex', flexDirection: 'column', gap: 14 }}
        role="dialog"
        aria-modal="true"
        aria-label="Accedi a YouTube con codice dispositivo"
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <KeyRound size={18} style={{ color: 'var(--accent-fg)' }} />
            <h2>Accesso YouTube con codice</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Chiudi"
            style={{ background: 'transparent', border: 'none', color: 'var(--tertiary-text-color)', cursor: 'pointer' }}
          >
            <X size={16} />
          </button>
        </div>

        <p style={{ fontSize: 13, color: 'var(--secondary-text-color)', lineHeight: 1.45 }}>
          {reason ||
            'Collega il tuo account YouTube tramite codice dispositivo (stile Twixy) per sbloccare video con limiti di età (+18) e rimuovere i filtri di ricerca.'}
        </p>

        {loading ? (
          <div style={{ padding: '20px 0', textAlign: 'center', color: 'var(--secondary-text-color)', fontSize: 13 }}>
            Generazione codice dispositivo YouTube…
          </div>
        ) : flow ? (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 12,
              padding: 16,
              borderRadius: 8,
              backgroundColor: 'var(--search-bar-color)',
              border: '1px solid var(--border-subtle-color)',
            }}
          >
            <span style={{ fontSize: 12, color: 'var(--tertiary-text-color)' }}>
              1. Inserisci questo codice su <strong>{flow.verification_url.replace(/^https?:\/\//, '')}</strong>
            </span>
            <div
              style={{
                fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
                fontSize: 26,
                fontWeight: 700,
                letterSpacing: '0.12em',
                color: 'var(--primary-text-color)',
                padding: '8px 16px',
                borderRadius: 6,
                backgroundColor: 'var(--card-bg-color)',
                border: '1px solid var(--border-subtle-color)',
                userSelect: 'all',
              }}
            >
              {flow.user_code}
            </div>
            <button type="button" className="sc-btn-primary" onClick={handleCopyAndOpen} style={{ width: '100%', justifyContent: 'center' }}>
              {copied ? <Check size={14} /> : <Copy size={14} />}
              {copied ? 'Codice copiato! Apro google.com/device…' : 'Copia codice e apri google.com/device'}
              <ExternalLink size={13} />
            </button>
            <span style={{ fontSize: 11, color: 'var(--tertiary-text-color)', display: 'flex', alignItems: 'center', gap: 6 }}>
              <ShieldCheck size={13} />
              In attesa di conferma dal browser… questa finestra si chiuderà automaticamente.
            </span>
          </div>
        ) : null}

        {error ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <p style={{ fontSize: 12, color: '#ff6b6b' }}>{error}</p>
            <button type="button" className="sc-btn-secondary" onClick={startFlow}>
              <RefreshCw size={13} />
              Genera nuovo codice
            </button>
          </div>
        ) : null}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="sc-btn-secondary" onClick={onClose}>
            Annulla
          </button>
        </div>
      </div>
    </div>
  );
}
```

## FILE: src/modules/youtube/hooks/useYouTube.ts
```typescript
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  IYouTubeChannelSummary,
  IYouTubeFreeTubeSettings,
  IYouTubeVideo,
  YouTubeContentTab,
} from '@/shared/types/scena.types';
import { youtubeKeys } from './youtubeKeys';

export function useYouTubeState() {
  return useQuery({
    queryKey: youtubeKeys.state(),
    queryFn: () => scenaClient.getYouTubeState(),
    staleTime: 30_000,
  });
}

export function useYouTubeFeed(
  query: string,
  tab: YouTubeContentTab = 'videos',
  enabled = true,
  region = 'IT'
) {
  const q = query.trim();
  return useQuery({
    queryKey: q ? youtubeKeys.search(q, tab) : youtubeKeys.home(tab, region),
    queryFn: () => (q ? scenaClient.searchYouTube(q, tab) : scenaClient.getYouTubeHome(tab)),
    enabled,
    staleTime: 120_000,
  });
}

export function useYouTubeSubscriptionsFeed(tab: YouTubeContentTab, hasSubscriptions: boolean, enabled = true) {
  return useQuery({
    queryKey: youtubeKeys.subsFeed(tab),
    queryFn: () => scenaClient.getYouTubeSubscriptionsFeed(tab, false),
    enabled: enabled && hasSubscriptions,
    staleTime: 120_000,
  });
}

export function useYouTubeChannel(channelId: string, tab: YouTubeContentTab, enabled = true) {
  return useQuery({
    queryKey: youtubeKeys.channel(channelId, tab),
    queryFn: () => scenaClient.getYouTubeChannel(channelId, tab),
    enabled: enabled && Boolean(channelId),
    staleTime: 120_000,
  });
}

export function useYouTubeChannelSearch(query: string, enabled = true) {
  const q = query.trim();
  return useQuery({
    queryKey: youtubeKeys.search(q, 'channels'),
    queryFn: () => scenaClient.searchYouTube(q, 'channels'),
    enabled: enabled && Boolean(q),
    staleTime: 120_000,
  });
}

export function useYouTubeMutations() {
  const queryClient = useQueryClient();
  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: youtubeKeys.state() });
  };

  const toggleSubscription = useMutation({
    mutationFn: (channel: IYouTubeChannelSummary) => scenaClient.toggleYouTubeSubscription(channel),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const createPlaylist = useMutation({
    mutationFn: (name: string) => scenaClient.createYouTubePlaylist(name),
    onSuccess: invalidateAll,
  });

  const deletePlaylist = useMutation({
    mutationFn: (id: string) => scenaClient.deleteYouTubePlaylist(id),
    onSuccess: invalidateAll,
  });

  const togglePlaylistVideo = useMutation({
    mutationFn: (vars: { playlistId: string; video: IYouTubeVideo }) =>
      scenaClient.toggleYouTubePlaylistVideo(vars.playlistId, vars.video),
    onSuccess: invalidateAll,
  });

  const clearHistory = useMutation({
    mutationFn: (videoId?: string) => scenaClient.clearYouTubeHistory(videoId || ''),
    onSuccess: invalidateAll,
  });

  const updateSettings = useMutation({
    mutationFn: (patch: Partial<IYouTubeFreeTubeSettings>) => scenaClient.updateYouTubeSettings(patch),
    onSuccess: (_data, vars) => {
      invalidateAll();
      if (vars && ('region' in vars || 'lang' in vars)) {
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'home'] });
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
      }
    },
  });

  const logoutYouTube = useMutation({
    mutationFn: () => scenaClient.logoutYouTubeAuth(),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'home'] });
    },
  });

  const importFreeTube = useMutation({
    mutationFn: () => scenaClient.importFromFreeTube(),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  return {
    toggleSubscription,
    createPlaylist,
    deletePlaylist,
    togglePlaylistVideo,
    clearHistory,
    updateSettings,
    logoutYouTube,
    importFreeTube,
  };
}
```

## FILE: src/modules/youtube/hooks/youtubeKeys.ts
```typescript
export const youtubeKeys = {
  all: ['youtube'] as const,
  state: () => [...youtubeKeys.all, 'state'] as const,
  home: (tab: string, region = 'IT') => [...youtubeKeys.all, 'home', tab, region] as const,
  subsFeed: (tab: string) => [...youtubeKeys.all, 'subs-feed', tab] as const,
  channel: (channelId: string, tab: string) => [...youtubeKeys.all, 'channel', channelId, tab] as const,
  search: (query: string, tab: string) => [...youtubeKeys.all, 'search', query, tab] as const,
} as const;
```

## FILE: src/modules/youtube/index.ts
```typescript
export { YouTubePage } from './pages/youtube-feed';
export { YouTubeAuthModal } from './components/YouTubeAuthModal';
export { youtubeKeys } from './hooks/youtubeKeys';
export { useYouTubeFeed } from './hooks/useYouTube';
```

## FILE: src/modules/youtube/pages/youtube-feed/index.ts
```typescript
export { YouTubePage } from './youtube-feed';
```

## FILE: src/modules/youtube/pages/youtube-feed/README.md
```markdown
# Page: `youtube-feed`

- **Route:** `/youtube`
- **Deps:** `useYouTubeFeed`, `useBookmarks`, `useBookmarkMutations`, `buildPlayerUrl`
```

## FILE: src/modules/youtube/pages/youtube-feed/youtube-feed.module.css
```css
.layout {
  display: flex;
  gap: 16px;
  width: 100%;
  min-height: 100%;
  align-items: flex-start;
}

.ytSidebar {
  width: 196px;
  flex-shrink: 0;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  position: sticky;
  top: 0;
}

.ytNavTitle {
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--tertiary-text-color);
  padding: 6px 8px 4px;
}

.ytNavBtn {
  height: 36px;
  padding: 0 10px;
  border-radius: 6px;
  border: none;
  background: transparent;
  color: var(--secondary-text-color);
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: 13px;
  font-weight: 500;
  text-align: left;
}

.ytNavBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.ytNavBtnActive {
  background-color: var(--side-nav-active-color);
  color: var(--primary-text-color);
  border-left: 3px solid var(--accent-fg);
}

.ytNavCount {
  margin-left: auto;
  font-size: 11px;
  color: var(--tertiary-text-color);
  font-variant-numeric: tabular-nums;
}

.main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.headerRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.topTabs {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
  padding: 3px;
  background-color: var(--card-bg-color);
  border: 1px solid var(--border-subtle-color);
  border-radius: 6px;
}

.topTabBtn {
  height: 32px;
  padding: 0 12px;
  border-radius: 4px;
  border: none;
  background: transparent;
  color: var(--secondary-text-color);
  font-size: 13px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.topTabBtn:hover {
  background-color: var(--side-nav-hover-color);
  color: var(--primary-text-color);
}

.topTabBtnActive {
  background-color: var(--primary-color);
  color: var(--primary-color-text);
}

.filterControls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.select {
  height: 32px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--card-bg-color);
  color: var(--primary-text-color);
  font-size: 12px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(268px, 1fr));
  gap: 14px;
}

.videoCardWrap {
  position: relative;
  display: flex;
  flex-direction: column;
}

.cardQuickRow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 4px;
  padding: 0 2px;
}

.authorLink {
  border: none;
  background: transparent;
  padding: 0;
  color: var(--accent-fg);
  font-size: 12px;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.authorLink:hover {
  text-decoration: underline;
}

.miniAction {
  height: 24px;
  padding: 0 7px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--secondary-text-color);
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.miniAction:hover {
  border-color: var(--accent-fg);
  color: var(--primary-text-color);
}

.channelsGrid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}

.channelCard {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
}

.channelAvatar {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  object-fit: cover;
  background-color: var(--search-bar-color);
  flex-shrink: 0;
}

.channelAvatarBtn {
  border: none;
  padding: 0;
  background: transparent;
  border-radius: 50%;
  cursor: pointer;
  display: inline-flex;
  flex-shrink: 0;
}

.channelAvatarLg {
  width: 64px;
  height: 64px;
  border-radius: 50%;
  object-fit: cover;
  background-color: var(--search-bar-color);
  flex-shrink: 0;
}

.channelDesc {
  font-size: 13px;
  line-height: 1.45;
  color: var(--secondary-text-color);
  white-space: pre-line;
  margin-top: 4px;
}

.searchChannelsBlock {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sectionHeading {
  font-size: 14px;
  font-weight: 600;
  color: var(--secondary-text-color);
}

.channelInfo {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.channelNameBtn {
  border: none;
  background: transparent;
  padding: 0;
  text-align: left;
  font-size: 14px;
  font-weight: 600;
  color: var(--primary-text-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.channelNameBtn:hover {
  color: var(--accent-fg);
}

.channelBanner {
  width: 100%;
  height: 120px;
  object-fit: cover;
  border-radius: 6px;
}

.channelHero {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.postsList {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 760px;
}

.postCard {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.postHeader {
  display: flex;
  align-items: center;
  gap: 10px;
}

.postAvatar {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  object-fit: cover;
}

.postText {
  font-size: 14px;
  line-height: 1.5;
  white-space: pre-wrap;
  color: var(--primary-text-color);
}

.postImg {
  max-width: 100%;
  max-height: 380px;
  object-fit: contain;
  border-radius: 6px;
  align-self: flex-start;
}

.settingsGrid {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 680px;
}

.settingRow {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 0;
  border-bottom: 1px solid var(--border-subtle-color);
}

.input {
  height: 34px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border-subtle-color);
  background-color: var(--search-bar-color);
  color: var(--primary-text-color);
  font-size: 13px;
}

.dim {
  font-size: 12px;
  color: var(--tertiary-text-color);
}

@media (max-width: 820px) {
  .layout {
    flex-direction: column;
  }
  .ytSidebar {
    width: 100%;
    position: static;
    flex-direction: row;
    flex-wrap: wrap;
  }
}
```

## FILE: src/modules/youtube/pages/youtube-feed/youtube-feed.tsx
```tsx
import { type FormEvent, useEffect, useMemo, useState } from 'react';
import {
  ArrowLeft,
  Bell,
  BellOff,
  Clock,
  Download,
  Film,
  Flame,
  KeyRound,
  ListVideo,
  LogOut,
  MessageSquare,
  Plus,
  Radio,
  Search,
  Settings,
  Trash2,
  Tv,
  Users,
  Video,
} from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { useWatchHistory, useWatchHistoryMutations } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import { formatDuration } from '@/shared/utils/format';
import type {
  IYouTubeChannelSummary,
  IYouTubePost,
  IYouTubeVideo,
  YouTubeContentTab,
  YouTubeSidebarSection,
} from '@/shared/types/scena.types';
import {
  useYouTubeChannel,
  useYouTubeChannelSearch,
  useYouTubeFeed,
  useYouTubeMutations,
  useYouTubeState,
  useYouTubeSubscriptionsFeed,
} from '../../hooks/useYouTube';
import { YouTubeAuthModal } from '../../components/YouTubeAuthModal';
import styles from './youtube-feed.module.css';

const TOP_TABS: Array<{ id: YouTubeContentTab; label: string; icon: typeof Video }> = [
  { id: 'videos', label: 'Video', icon: Video },
  { id: 'shorts', label: 'Video brevi', icon: Film },
  { id: 'live', label: 'Dal vivo', icon: Radio },
  { id: 'posts', label: 'Post', icon: MessageSquare },
];

type SubsViewMode = 'channels' | 'feed';

export function YouTubePage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  // FreeTube: Tendenze in alto come homepage predefinita; Iscrizioni apre su Ultimi video
  const [section, setSection] = useState<YouTubeSidebarSection>('trending');
  const [subsViewMode, setSubsViewMode] = useState<SubsViewMode>('feed');
  const [contentTab, setContentTab] = useState<YouTubeContentTab>('videos');
  const [activeChannelId, setActiveChannelId] = useState('');
  const [showFullChannelDesc, setShowFullChannelDesc] = useState(false);
  const [channelQueryInput, setChannelQueryInput] = useState('');
  const [channelSearchCommitted, setChannelSearchCommitted] = useState('');
  const [selectedPlaylistId, setSelectedPlaylistId] = useState('');
  const [newPlaylistName, setNewPlaylistName] = useState('');
  const [historyFilter, setHistoryFilter] = useState('');
  const [importNotice, setImportNotice] = useState('');
  const [ytAuthModalOpen, setYtAuthModalOpen] = useState(false);

  // Supporta navigazione diretta a un profilo canale via /youtube?channel=<id> (es. dal Player)
  useEffect(() => {
    const chParam = (searchParams.get('channel') || '').trim();
    if (chParam) {
      setActiveChannelId(chParam);
      setContentTab('videos');
      setShowFullChannelDesc(false);
    }
  }, [searchParams]);

  // Quando parte una nuova ricerca globale dalla barra in alto, chiudi il profilo canale per mostrare i risultati
  useEffect(() => {
    if (committedSearch) {
      setActiveChannelId('');
    }
  }, [committedSearch]);

  const stateQuery = useYouTubeState();
  const ytState = stateQuery.data;
  const subscriptions = ytState?.subscriptions || [];
  const playlists = ytState?.playlists || [];
  const history = ytState?.history || [];
  const ytSettings = ytState?.settings;
  const ytAuth = ytState?.auth;
  const isYtAuthenticated = Boolean(ytAuth?.authenticated);

  const isGlobalSearching = Boolean(committedSearch);
  const hasSubs = subscriptions.length > 0;

  const visibleTopTabs = useMemo(
    () =>
      TOP_TABS.filter((t) => {
        if (t.id === 'shorts' && ytSettings?.hideShorts) return false;
        if (t.id === 'live' && ytSettings?.hideLive) return false;
        if (t.id === 'posts' && ytSettings?.hidePosts) return false;
        return true;
      }),
    [ytSettings?.hideShorts, ytSettings?.hideLive, ytSettings?.hidePosts]
  );

  const homeOrSearchQuery = useYouTubeFeed(
    committedSearch,
    contentTab,
    isGlobalSearching || (!activeChannelId && section === 'trending'),
    ytSettings?.region || 'IT'
  );
  const subsFeedQuery = useYouTubeSubscriptionsFeed(
    contentTab,
    hasSubs,
    !isGlobalSearching && !activeChannelId && section === 'subscriptions' && subsViewMode === 'feed'
  );
  const channelQuery = useYouTubeChannel(activeChannelId, contentTab, Boolean(activeChannelId));
  const channelSearchQuery = useYouTubeChannelSearch(
    channelSearchCommitted,
    !activeChannelId && section === 'subscriptions' && Boolean(channelSearchCommitted)
  );

  const {
    toggleSubscription,
    createPlaylist,
    deletePlaylist,
    togglePlaylistVideo,
    clearHistory,
    updateSettings,
    logoutYouTube,
    importFreeTube,
  } = useYouTubeMutations();

  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const { data: ytBackendHistory } = useWatchHistory('youtube');
  const { remove: removeBackendHistory, clear: clearBackendHistory } = useWatchHistoryMutations();
  const ytProgressById = useMemo(() => {
    const map = new Map<string, { progress_sec: number; duration_sec: number }>();
    for (const item of ytBackendHistory?.items || []) {
      if (item.media_id) {
        map.set(item.media_id, {
          progress_sec: Number(item.progress_sec || 0),
          duration_sec: Number(item.duration_sec || 0),
        });
      }
    }
    return map;
  }, [ytBackendHistory?.items]);
  const savedBookmarkIds = new Set((bookmarksData?.items || []).map((b) => b.id));
  const subscribedIds = useMemo(() => new Set(subscriptions.map((s) => s.id)), [subscriptions]);

  const activePlaylist = useMemo(
    () => playlists.find((p) => p.id === selectedPlaylistId) || playlists[0] || null,
    [playlists, selectedPlaylistId]
  );

  const handleOpenVideo = (video: IYouTubeVideo, fromHistory = false) => {
    const saved = ytProgressById.get(video.id);
    const savedSec = saved?.progress_sec || video.progress_sec || 0;
    navigate(
      buildPlayerUrl({
        source: 'youtube',
        mediaId: video.id,
        title: video.title,
        subtitle: video.author,
        coverUrl: video.thumbnail_url,
        startPosSec: fromHistory && savedSec > 5 ? savedSec : undefined,
      })
    );
  };

  const handleToggleBookmark = (video: IYouTubeVideo) => {
    const id = `youtube:${video.id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'youtube',
        media_id: video.id,
        title: video.title,
        aspect: '16:9',
        cover_url: video.thumbnail_url,
        category: 'saved',
      });
    }
  };

  const openChannelView = (channelIdOrName: string) => {
    const target = String(channelIdOrName || '').trim();
    if (!target) return;
    setActiveChannelId(target);
    setContentTab('videos');
    setShowFullChannelDesc(false);
    if (searchParams.has('channel')) {
      const next = new URLSearchParams(searchParams);
      next.delete('channel');
      setSearchParams(next, { replace: true });
    }
  };

  const closeChannelView = () => {
    setActiveChannelId('');
    setShowFullChannelDesc(false);
    if (searchParams.has('channel')) {
      const next = new URLSearchParams(searchParams);
      next.delete('channel');
      setSearchParams(next, { replace: true });
    }
  };

  const handleImportFreeTube = () => {
    setImportNotice('');
    importFreeTube.mutate(undefined, {
      onSuccess: (res) => {
        setImportNotice(
          `Importati da FreeTube: ${res.imported.subscriptions} iscrizioni, ${res.imported.playlists} playlist, ${res.imported.history} elementi cronologia.`
        );
      },
      onError: (err) => {
        setImportNotice(err instanceof Error ? err.message : 'Impossibile importare da FreeTube.');
      },
    });
  };

  const handleCreatePlaylist = (e: FormEvent) => {
    e.preventDefault();
    const nm = newPlaylistName.trim();
    if (!nm) return;
    createPlaylist.mutate(nm, {
      onSuccess: (res) => {
        setNewPlaylistName('');
        setSelectedPlaylistId(res.playlist.id);
      },
    });
  };

  const renderPostsList = (posts: IYouTubePost[]) => {
    if (posts.length === 0) {
      return (
        <ErrorCard
          variant="empty"
          title="Nessun post della community trovato"
          detail="I post vengono caricati dai canali a cui sei iscritto o dal canale aperto."
          primaryLabel="Vai alle Iscrizioni"
          onPrimary={() => {
            closeChannelView();
            setSection('subscriptions');
          }}
        />
      );
    }
    return (
      <div className={styles.postsList}>
        {posts.map((p) => (
          <article key={p.id} className={`ft-card ${styles.postCard}`}>
            <div className={styles.postHeader}>
              {p.avatar_url ? <img className={styles.postAvatar} src={p.avatar_url} alt={p.author} /> : null}
              <div>
                <button
                  type="button"
                  className={styles.channelNameBtn}
                  onClick={() => openChannelView(p.author_id || p.author)}
                >
                  {p.author}
                </button>
                <p className={styles.dim}>
                  {p.published_text}
                  {p.likes_text ? ` · 👍 ${p.likes_text}` : ''}
                </p>
              </div>
            </div>
            {p.text ? <p className={styles.postText}>{p.text}</p> : null}
            {p.image_url ? <img className={styles.postImg} src={p.image_url} alt="" loading="lazy" /> : null}
          </article>
        ))}
      </div>
    );
  };

  const renderVideoGrid = (videos: IYouTubeVideo[], playlistContextId?: string, isHistoryList = false) => {
    const targetPl = playlists[0];
    return (
      <div className={styles.grid}>
        {videos.map((video) => {
          const savedProg = ytProgressById.get(video.id);
          const savedSec = savedProg?.progress_sec || video.progress_sec || 0;
          const metaParts = [
            isHistoryList && savedSec > 5 ? `Riprendi da ${formatDuration(savedSec)}` : '',
            video.views_text,
            video.published_text,
          ].filter(Boolean);
          const inWatchLater = Boolean(targetPl?.videos.some((v) => v.id === video.id));
          const channelTarget = video.author_id || video.author;
          return (
            <div key={video.id} className={styles.videoCardWrap}>
              <MediaCard
                title={video.title}
                subtitle={video.author}
                meta={metaParts.join(' · ')}
                thumbnailUrl={video.thumbnail_url}
                badgeText={video.duration_text}
                isLive={video.is_live}
                isBookmarked={savedBookmarkIds.has(`youtube:${video.id}`)}
                onOpen={() => handleOpenVideo(video, isHistoryList)}
                onToggleBookmark={() => handleToggleBookmark(video)}
              />
              <div className={styles.cardQuickRow}>
                {channelTarget ? (
                  <button
                    type="button"
                    className={styles.authorLink}
                    onClick={() => openChannelView(channelTarget)}
                    title={`Apri profilo YouTube di ${video.author || channelTarget}`}
                  >
                    {video.author || 'Apri canale'}
                  </button>
                ) : (
                  <span className={styles.dim}>YouTube</span>
                )}
                <div style={{ display: 'flex', gap: 4 }}>
                  {playlistContextId ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => togglePlaylistVideo.mutate({ playlistId: playlistContextId, video })}
                      title="Rimuovi dalla playlist"
                    >
                      <Trash2 size={11} />
                    </button>
                  ) : isHistoryList ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => {
                        clearHistory.mutate(video.id);
                        removeBackendHistory.mutate(`youtube:${video.id}`);
                      }}
                      title="Rimuovi dalla cronologia"
                    >
                      <Trash2 size={11} />
                    </button>
                  ) : targetPl ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => togglePlaylistVideo.mutate({ playlistId: targetPl.id, video })}
                      title={inWatchLater ? `Rimuovi da ${targetPl.name}` : `Aggiungi a ${targetPl.name}`}
                    >
                      <ListVideo size={11} />
                      {inWatchLater ? 'In playlist' : '+ Playlist'}
                    </button>
                  ) : null}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    );
  };

  const renderTopTabsBar = () => (
    <div className={styles.topTabs} role="tablist" aria-label="Tipo contenuti YouTube">
      {visibleTopTabs.map((tab) => {
        const Icon = tab.icon;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={contentTab === tab.id}
            className={`${styles.topTabBtn} ${contentTab === tab.id ? styles.topTabBtnActive : ''}`}
            onClick={() => setContentTab(tab.id)}
          >
            <Icon size={14} />
            <span>{tab.label}</span>
          </button>
        );
      })}
    </div>
  );

  const renderChannelCard = (ch: IYouTubeChannelSummary) => {
    const isSub = subscribedIds.has(ch.id);
    const metaLine = [ch.handle, ch.subscribers_text].filter(Boolean).join(' · ');
    return (
      <article key={ch.id} className={`ft-card ${styles.channelCard}`}>
        <button
          type="button"
          className={styles.channelAvatarBtn}
          onClick={() => openChannelView(ch.id || ch.name)}
          aria-label={`Apri canale ${ch.name}`}
        >
          {ch.avatar_url ? (
            <img className={styles.channelAvatar} src={ch.avatar_url} alt={ch.name} loading="lazy" />
          ) : (
            <div className={styles.channelAvatar} />
          )}
        </button>
        <div className={styles.channelInfo}>
          <button
            type="button"
            className={styles.channelNameBtn}
            onClick={() => openChannelView(ch.id || ch.name)}
          >
            {ch.name}
          </button>
          {metaLine ? <span className={styles.dim}>{metaLine}</span> : null}
          {ch.description ? (
            <span className={styles.dim} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {ch.description}
            </span>
          ) : null}
        </div>
        <button
          type="button"
          className={isSub ? 'sc-btn-secondary' : 'sc-btn-primary'}
          style={{ height: 30, padding: '0 10px', fontSize: 12 }}
          onClick={() => toggleSubscription.mutate(ch)}
        >
          {isSub ? <BellOff size={13} /> : <Bell size={13} />}
          {isSub ? 'Iscritto' : 'Iscriviti'}
        </button>
      </article>
    );
  };

  // Sidebar esatta stile FreeTube: Tendenze in alto (homepage), Iscrizioni, Playlist, Cronologia, Impostazioni
  const navItems: Array<{ id: YouTubeSidebarSection; label: string; icon: typeof Flame; count?: number }> = [
    { id: 'trending', label: 'Tendenze', icon: Flame },
    { id: 'subscriptions', label: 'Iscrizioni', icon: Tv, count: subscriptions.length },
    { id: 'playlists', label: 'Playlist', icon: ListVideo, count: playlists.length },
    { id: 'history', label: 'Cronologia', icon: Clock, count: history.length },
    { id: 'settings', label: 'Impostazioni', icon: Settings },
  ];

  const feedVideos = homeOrSearchQuery.data?.videos || [];
  const feedPosts = homeOrSearchQuery.data?.posts || [];
  const searchChannels =
    isGlobalSearching && 'channels' in (homeOrSearchQuery.data || {})
      ? (homeOrSearchQuery.data as { channels?: IYouTubeChannelSummary[] }).channels || []
      : [];

  const filteredHistory = useMemo(() => {
    const q = historyFilter.trim().toLowerCase();
    if (!q) return history;
    return history.filter((v) => v.title.toLowerCase().includes(q) || v.author.toLowerCase().includes(q));
  }, [history, historyFilter]);

  const channelMetaParts = useMemo(() => {
    const ch = channelQuery.data?.channel;
    if (!ch) return [];
    return [ch.handle, ch.subscribers_text, ch.video_count_text].filter(Boolean);
  }, [channelQuery.data?.channel]);

  return (
    <div className={styles.layout}>
      {/* Sidebar stile FreeTube: Tendenze, Iscrizioni, Playlist, Cronologia, Impostazioni */}
      <aside className={styles.ytSidebar} aria-label="Menu YouTube FreeTube">
        <span className={styles.ytNavTitle}>FreeTube</span>
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = !activeChannelId && !isGlobalSearching && section === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`${styles.ytNavBtn} ${active ? styles.ytNavBtnActive : ''}`}
              onClick={() => {
                closeChannelView();
                if (isGlobalSearching) clearSearch();
                if (item.id === 'subscriptions') setSubsViewMode('feed');
                setSection(item.id);
              }}
            >
              <Icon size={16} />
              <span>{item.label}</span>
              {typeof item.count === 'number' && item.count > 0 ? (
                <span className={styles.ytNavCount}>{item.count}</span>
              ) : null}
            </button>
          );
        })}

        <div style={{ marginTop: 'auto', paddingTop: 12, borderTop: '1px solid var(--border-subtle-color)', display: 'flex', flexDirection: 'column', gap: 6 }}>
          {isYtAuthenticated ? (
            <>
              <div style={{ fontSize: 12, color: 'var(--secondary-text-color)', padding: '0 6px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {ytAuth?.account_name || 'Account YouTube'}
              </div>
              <button
                type="button"
                className={styles.ytNavBtn}
                onClick={() => logoutYouTube.mutate()}
                title="Disconnetti account YouTube"
              >
                <LogOut size={15} />
                <span>Disconnetti</span>
              </button>
            </>
          ) : (
            <button
              type="button"
              className={styles.ytNavBtn}
              onClick={() => setYtAuthModalOpen(true)}
              title="Accedi con codice dispositivo (sblocca video +18)"
            >
              <KeyRound size={15} />
              <span>Accedi (+18)</span>
            </button>
          )}
        </div>
      </aside>

      <div className={styles.main}>
        {/* Vista Profilo Canale stile FreeTube (Banner, Avatar, Handle, Iscritti, Bio, Video | Video brevi | Dal vivo | Post) */}
        {activeChannelId ? (
          <>
            <div className={styles.headerRow}>
              <button
                type="button"
                className="sc-btn-secondary"
                onClick={closeChannelView}
              >
                <ArrowLeft size={14} />
                Torna indietro
              </button>
              {renderTopTabsBar()}
            </div>

            {channelQuery.isLoading ? (
              <SkeletonGrid variant="video" count={8} />
            ) : channelQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare il profilo canale"
                detail={channelQuery.error instanceof Error ? channelQuery.error.message : 'Errore YouTube.'}
                primaryLabel="Riprova"
                onPrimary={() => channelQuery.refetch()}
              />
            ) : channelQuery.data ? (
              <>
                <section className="ft-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {channelQuery.data.channel.banner_url ? (
                    <img className={styles.channelBanner} src={channelQuery.data.channel.banner_url} alt="" />
                  ) : null}
                  <div className={styles.channelHero}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 14, minWidth: 0 }}>
                      {channelQuery.data.channel.avatar_url ? (
                        <img
                          className={styles.channelAvatarLg}
                          src={channelQuery.data.channel.avatar_url}
                          alt={channelQuery.data.channel.name}
                        />
                      ) : (
                        <div className={styles.channelAvatarLg} />
                      )}
                      <div style={{ minWidth: 0 }}>
                        <h1>{channelQuery.data.channel.name}</h1>
                        {channelMetaParts.length > 0 ? (
                          <p className={styles.dim}>{channelMetaParts.join(' · ')}</p>
                        ) : null}
                      </div>
                    </div>
                    <button
                      type="button"
                      className={subscribedIds.has(channelQuery.data.channel.id) ? 'sc-btn-secondary' : 'sc-btn-primary'}
                      onClick={() => toggleSubscription.mutate(channelQuery.data.channel)}
                    >
                      {subscribedIds.has(channelQuery.data.channel.id) ? <BellOff size={14} /> : <Bell size={14} />}
                      {subscribedIds.has(channelQuery.data.channel.id) ? 'Annulla iscrizione' : 'Iscriviti'}
                    </button>
                  </div>
                  {channelQuery.data.channel.description ? (
                    <p className={styles.channelDesc}>
                      {showFullChannelDesc || channelQuery.data.channel.description.length <= 220
                        ? channelQuery.data.channel.description
                        : `${channelQuery.data.channel.description.slice(0, 220)}…`}
                      {channelQuery.data.channel.description.length > 220 ? (
                        <button
                          type="button"
                          className="sc-btn-link"
                          style={{ marginLeft: 6 }}
                          onClick={() => setShowFullChannelDesc((v) => !v)}
                        >
                          {showFullChannelDesc ? 'Mostra meno' : 'Mostra tutto'}
                        </button>
                      ) : null}
                    </p>
                  ) : null}
                </section>

                {contentTab === 'posts'
                  ? renderPostsList(channelQuery.data.posts || [])
                  : (channelQuery.data.videos || []).length === 0 ? (
                      <ErrorCard
                        variant="empty"
                        title="Nessun contenuto in questa scheda"
                        detail="Questo canale non ha contenuti in questa sezione. Prova un'altra scheda (Video, Video brevi, Dal vivo, Post)."
                        primaryLabel="Vai a Video"
                        onPrimary={() => setContentTab('videos')}
                      />
                    ) : (
                      renderVideoGrid(channelQuery.data.videos)
                    )}
              </>
            ) : null}
          </>
        ) : isGlobalSearching || section === 'trending' ? (
          /* Homepage Tendenze & Ricerca globale (con risultati Canali + Video stile FreeTube) */
          <>
            <div className={styles.headerRow}>
              <div>
                <h1>
                  {isGlobalSearching ? `YouTube · «${committedSearch}»` : 'Tendenze'}
                </h1>
                {!isGlobalSearching ? (
                  <p className={styles.dim}>
                    Homepage YouTube · Clicca il nome di un canale o cercalo per aprire il profilo completo.
                  </p>
                ) : null}
              </div>

              <div className={styles.filterControls}>
                {renderTopTabsBar()}
                {isGlobalSearching ? (
                  <button type="button" className="sc-btn-link" onClick={clearSearch}>
                    Pulisci ricerca
                  </button>
                ) : null}
              </div>
            </div>

            {homeOrSearchQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare YouTube"
                detail={
                  homeOrSearchQuery.error instanceof Error
                    ? homeOrSearchQuery.error.message
                    : 'Impossibile contattare YouTube.'
                }
                primaryLabel="Riprova"
                onPrimary={() => homeOrSearchQuery.refetch()}
              />
            ) : homeOrSearchQuery.isLoading ? (
              <SkeletonGrid variant="video" count={12} />
            ) : contentTab === 'posts' ? (
              renderPostsList(feedPosts)
            ) : (
              <>
                {isGlobalSearching && searchChannels.length > 0 ? (
                  <section className={styles.searchChannelsBlock}>
                    <h2 className={styles.sectionHeading}>Canali ({searchChannels.length})</h2>
                    <div className={styles.channelsGrid}>{searchChannels.map(renderChannelCard)}</div>
                  </section>
                ) : null}

                {feedVideos.length === 0 && searchChannels.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Nessun contenuto trovato"
                    detail="Prova a cambiare scheda in alto (Video, Video brevi, Dal vivo, Post) oppure cambia ricerca."
                    primaryLabel="Mostra Video"
                    onPrimary={() => setContentTab('videos')}
                  />
                ) : feedVideos.length > 0 ? (
                  <>
                    {isGlobalSearching && searchChannels.length > 0 ? (
                      <h2 className={styles.sectionHeading}>Video</h2>
                    ) : null}
                    {renderVideoGrid(feedVideos)}
                  </>
                ) : null}
              </>
            )}
          </>
        ) : section === 'subscriptions' ? (
          /* Sezione Iscrizioni (rinominata da Canali): canali seguiti, ricerca canali e feed iscrizioni */
          <>
            <div className={styles.headerRow}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <h1>Iscrizioni ({subscriptions.length})</h1>
                <div className={styles.topTabs} role="tablist" aria-label="Vista Iscrizioni">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={subsViewMode === 'feed'}
                    className={`${styles.topTabBtn} ${subsViewMode === 'feed' ? styles.topTabBtnActive : ''}`}
                    onClick={() => setSubsViewMode('feed')}
                  >
                    <Video size={14} />
                    <span>Ultimi video</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={subsViewMode === 'channels'}
                    className={`${styles.topTabBtn} ${subsViewMode === 'channels' ? styles.topTabBtnActive : ''}`}
                    onClick={() => setSubsViewMode('channels')}
                  >
                    <Tv size={14} />
                    <span>Canali seguiti</span>
                  </button>
                </div>
              </div>

              <div className={styles.filterControls}>
                {subsViewMode === 'feed' ? (
                  renderTopTabsBar()
                ) : (
                  <form
                    style={{ display: 'flex', gap: 8 }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      setChannelSearchCommitted(channelQueryInput.trim());
                    }}
                  >
                    <input
                      type="search"
                      className={styles.input}
                      value={channelQueryInput}
                      onChange={(e) => setChannelQueryInput(e.target.value)}
                      placeholder="Cerca canale YouTube (@handle o nome)…"
                      style={{ width: 270 }}
                    />
                    <button type="submit" className="sc-btn-primary" style={{ height: 34 }}>
                      <Search size={14} />
                      Cerca
                    </button>
                  </form>
                )}
                {!hasSubs ? (
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={handleImportFreeTube}
                    disabled={importFreeTube.isPending}
                  >
                    <Download size={14} />
                    Importa da FreeTube
                  </button>
                ) : null}
              </div>
            </div>

            {importNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{importNotice}</p> : null}

            {subsViewMode === 'feed' ? (
              !hasSubs ? (
                <ErrorCard
                  variant="empty"
                  title="Nessuna iscrizione salvata"
                  detail="Iscriviti a uno o più canali oppure importa automaticamente il tuo profilo da FreeTube."
                  primaryLabel="Importa da FreeTube"
                  onPrimary={handleImportFreeTube}
                />
              ) : subsFeedQuery.error ? (
                <ErrorCard
                  variant="offline"
                  title="Impossibile caricare il feed iscrizioni"
                  detail={subsFeedQuery.error instanceof Error ? subsFeedQuery.error.message : 'Errore YouTube.'}
                  primaryLabel="Riprova"
                  onPrimary={() => subsFeedQuery.refetch()}
                />
              ) : subsFeedQuery.isLoading ? (
                <SkeletonGrid variant="video" count={12} />
              ) : contentTab === 'posts' ? (
                renderPostsList(subsFeedQuery.data?.posts || [])
              ) : (subsFeedQuery.data?.videos || []).length === 0 ? (
                <ErrorCard
                  variant="empty"
                  title="Nessun contenuto recente"
                  detail="Nessun elemento trovato per questa scheda nei tuoi canali seguiti."
                  primaryLabel="Vai a Video"
                  onPrimary={() => setContentTab('videos')}
                />
              ) : (
                renderVideoGrid(subsFeedQuery.data?.videos || [])
              )
            ) : (
              <>
                {channelSearchCommitted ? (
                  <section style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <h2>Risultati canali per «{channelSearchCommitted}»</h2>
                      <button
                        type="button"
                        className="sc-btn-link"
                        onClick={() => {
                          setChannelQueryInput('');
                          setChannelSearchCommitted('');
                        }}
                      >
                        Chiudi ricerca
                      </button>
                    </div>
                    {channelSearchQuery.isLoading ? (
                      <p className={styles.dim}>Ricerca canali…</p>
                    ) : (channelSearchQuery.data?.channels || []).length === 0 ? (
                      <p className={styles.dim}>Nessun canale trovato.</p>
                    ) : (
                      <div className={styles.channelsGrid}>
                        {(channelSearchQuery.data?.channels || []).map(renderChannelCard)}
                      </div>
                    )}
                  </section>
                ) : null}

                {subscriptions.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Non segui ancora nessun canale"
                    detail="Cerca un canale qui sopra oppure importa automaticamente le tue iscrizioni da FreeTube."
                    primaryLabel="Importa da FreeTube"
                    onPrimary={handleImportFreeTube}
                  />
                ) : (
                  <div className={styles.channelsGrid}>{subscriptions.map(renderChannelCard)}</div>
                )}
              </>
            )}
          </>
        ) : section === 'playlists' ? (
          <>
            <div className={styles.headerRow}>
              <h1>Playlist ({playlists.length})</h1>
              <form style={{ display: 'flex', gap: 8 }} onSubmit={handleCreatePlaylist}>
                <input
                  type="text"
                  className={styles.input}
                  value={newPlaylistName}
                  onChange={(e) => setNewPlaylistName(e.target.value)}
                  placeholder="Nuova playlist…"
                />
                <button type="submit" className="sc-btn-primary" style={{ height: 34 }}>
                  <Plus size={14} />
                  Crea
                </button>
              </form>
            </div>

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {playlists.map((pl) => (
                <button
                  key={pl.id}
                  type="button"
                  className={`${styles.topTabBtn} ${activePlaylist?.id === pl.id ? styles.topTabBtnActive : ''}`}
                  style={{ border: '1px solid var(--border-subtle-color)' }}
                  onClick={() => setSelectedPlaylistId(pl.id)}
                >
                  <ListVideo size={13} />
                  {pl.name} ({pl.videos.length})
                </button>
              ))}
            </div>

            {activePlaylist ? (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <h2>{activePlaylist.name}</h2>
                  {playlists.length > 1 ? (
                    <button
                      type="button"
                      className="sc-btn-destructive"
                      style={{ height: 30, fontSize: 12 }}
                      onClick={() => deletePlaylist.mutate(activePlaylist.id)}
                    >
                      <Trash2 size={13} />
                      Elimina playlist
                    </button>
                  ) : null}
                </div>
                {activePlaylist.videos.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Playlist vuota"
                    detail="Usa il pulsante «+ Playlist» sotto qualsiasi video YouTube per aggiungerlo qui."
                    primaryLabel="Vai a Tendenze"
                    onPrimary={() => setSection('trending')}
                  />
                ) : (
                  renderVideoGrid(activePlaylist.videos, activePlaylist.id)
                )}
              </>
            ) : null}
          </>
        ) : section === 'history' ? (
          <>
            <div className={styles.headerRow}>
              <h1>Cronologia ({history.length})</h1>
              <div style={{ display: 'flex', gap: 8 }}>
                <input
                  type="search"
                  className={styles.input}
                  value={historyFilter}
                  onChange={(e) => setHistoryFilter(e.target.value)}
                  placeholder="Filtra cronologia…"
                />
                {history.length > 0 ? (
                  <button
                    type="button"
                    className="sc-btn-destructive"
                    style={{ height: 34 }}
                    onClick={() => {
                      clearHistory.mutate('');
                      clearBackendHistory.mutate('youtube');
                    }}
                  >
                    <Trash2 size={14} />
                    Svuota
                  </button>
                ) : null}
              </div>
            </div>

            {filteredHistory.length === 0 ? (
              <ErrorCard
                variant="empty"
                title="Cronologia YouTube vuota"
                detail="I video YouTube che guardi in SCENA vengono salvati automaticamente qui (puoi anche importarli da FreeTube)."
                primaryLabel="Importa da FreeTube"
                onPrimary={handleImportFreeTube}
              />
            ) : (
              renderVideoGrid(filteredHistory, undefined, true)
            )}
          </>
        ) : (
          /* Impostazioni FreeTube */
          <section className={`ft-card ${styles.settingsGrid}`}>
            <h1>Impostazioni YouTube (FreeTube)</h1>

            <div className={styles.settingRow}>
              <div>
                <strong>Account YouTube (Accesso con codice stile Twixy)</strong>
                <p className={styles.dim}>
                  {isYtAuthenticated
                    ? `Connesso come ${ytAuth?.account_name || 'Account YouTube'}${ytAuth?.account_handle ? ` (${ytAuth.account_handle})` : ''} — Video +18 sbloccati.`
                    : 'Accedi con codice dispositivo per sbloccare video con limiti di età (+18) e rimuovere i filtri.'}
                </p>
              </div>
              {isYtAuthenticated ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => logoutYouTube.mutate()}
                  disabled={logoutYouTube.isPending}
                >
                  <LogOut size={14} />
                  Disconnetti
                </button>
              ) : (
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => setYtAuthModalOpen(true)}
                >
                  <KeyRound size={14} />
                  Accedi con codice
                </button>
              )}
            </div>

            <div className={styles.settingRow}>
              <div>
                <strong>Importa profilo FreeTube locale</strong>
                <p className={styles.dim}>Importa iscrizioni, playlist e cronologia da %APPDATA%\FreeTube.</p>
              </div>
              <button
                type="button"
                className="sc-btn-primary"
                onClick={handleImportFreeTube}
                disabled={importFreeTube.isPending}
              >
                <Download size={14} />
                {importFreeTube.isPending ? 'Importazione…' : 'Importa da FreeTube'}
              </button>
            </div>
            {importNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{importNotice}</p> : null}

            {ytSettings ? (
              <>
                <div className={styles.settingRow}>
                  <span>Regione feed / tendenze</span>
                  <select
                    className={styles.select}
                    value={ytSettings.region}
                    onChange={(e) => updateSettings.mutate({ region: e.target.value })}
                  >
                    <option value="IT">Italia (IT)</option>
                    <option value="US">Stati Uniti (US)</option>
                    <option value="GB">Regno Unito (GB)</option>
                    <option value="DE">Germania (DE)</option>
                    <option value="FR">Francia (FR)</option>
                    <option value="ES">Spagna (ES)</option>
                    <option value="JP">Giappone (JP)</option>
                  </select>
                </div>

                <div className={styles.settingRow}>
                  <span>Qualità video predefinita</span>
                  <select
                    className={styles.select}
                    value={ytSettings.defaultQuality}
                    onChange={(e) => updateSettings.mutate({ defaultQuality: e.target.value })}
                  >
                    <option value="2160">4K (2160p)</option>
                    <option value="1440">1440p</option>
                    <option value="1080">Full HD (1080p)</option>
                    <option value="720">HD (720p)</option>
                    <option value="480">480p</option>
                    <option value="360">360p</option>
                  </select>
                </div>

                <label className={styles.settingRow}>
                  <span>Riproduzione automatica (Autoplay)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.autoplay}
                    onChange={(e) => updateSettings.mutate({ autoplay: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Salva video visti nella cronologia locale</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.rememberHistory}
                    onChange={(e) => updateSettings.mutate({ rememberHistory: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Video brevi» (Shorts)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hideShorts}
                    onChange={(e) => updateSettings.mutate({ hideShorts: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Dal vivo»</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hideLive}
                    onChange={(e) => updateSettings.mutate({ hideLive: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Post»</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hidePosts}
                    onChange={(e) => updateSettings.mutate({ hidePosts: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Usa sempre player embed YouTube No-Cookie (se i flussi diretti falliscono)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.useEmbedFallback}
                    onChange={(e) => updateSettings.mutate({ useEmbedFallback: e.target.checked })}
                  />
                </label>
              </>
            ) : null}

            <div className={styles.dim} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Users size={13} />
              <span>
                Iscrizioni: {subscriptions.length} · Playlist: {playlists.length} · Cronologia: {history.length}
              </span>
            </div>
          </section>
        )}
      </div>

      <YouTubeAuthModal
        open={ytAuthModalOpen}
        onClose={() => setYtAuthModalOpen(false)}
      />
    </div>
  );
}
```

## FILE: src/modules/youtube/README.md
```markdown
# Module: `youtube`

- **Owns:** Feed YouTube locale (FreeTube-style via `youtubei.js` IPC) e ricerca contestuale video `16:9`.
- **Routes:** `/youtube`
- **Data deps:** `window.scena.youtube.getHome`, `window.scena.youtube.search`
```

