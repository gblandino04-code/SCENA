'use strict';
// Test Node per electron/youtube_service.js (stati Home: ok / empty / auth scaduta / tab vuota + diagnostica sanitizzata).
// Le fixture in tests/fixtures/youtube/ sono SINTETICHE.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'scena-yt-test-'));
process.env.SCENA_DATA_DIR = dataDir;
const svc = require('../electron/youtube_service.js');

const FIX = path.join(__dirname, 'fixtures', 'youtube');
const fix = (n) => JSON.parse(fs.readFileSync(path.join(FIX, `${n}.json`), 'utf8'));

function writeStore(auth) {
  fs.writeFileSync(
    path.join(dataDir, 'youtube_store.json'),
    JSON.stringify({ auth, settings: { region: 'IT', lang: 'it' } })
  );
}

function fakeYtLib(anonPayload) {
  return async () => ({
    Log: { Level: { NONE: 0 }, setLevel() {} },
    UniversalCache: class {},
    Innertube: {
      create: async () => ({
        session: { context: { client: {} } },
        actions: { execute: async () => ({ data: anonPayload || {} }) },
        search: async () => ({}),
        getHomeFeed: async () => ({}),
      }),
    },
  });
}

let browseCalls = 0;
function mockFetch(handler) {
  browseCalls = 0;
  globalThis.fetch = async (url, init) => {
    const body = init && init.body ? JSON.parse(String(init.body)) : {};
    if (body.browseId) browseCalls += 1;
    return handler(String(url), body);
  };
}
const okJson = (payload) => ({ ok: true, status: 200, url: '', json: async () => payload, text: async () => JSON.stringify(payload) });
const failStatus = (status) => ({ ok: false, status, url: '', json: async () => ({}), text: async () => '' });

const OAUTH = { authenticated: true, mode: 'oauth', cookie: '', credentials: { access_token: 'ya29.testtoken' } };

test.beforeEach(() => {
  svc.setYoutubeiLoader(fakeYtLib(fix('anonymous')));
  svc.clearDiagnosticLogs();
});

test('loggato con tab Live vuota: ok:true, nessun errore, nessun retry', async () => {
  writeStore(OAUTH);
  mockFetch(() => okJson(fix('tv_logged_in')));
  const res = await svc.getRecommendedHome('live');
  assert.equal(res.ok, true);
  assert.deepEqual(res.videos, []);
  assert.equal(browseCalls, 1);
});

test('loggato con feed vuoto: feed_state empty, nessun video generico', async () => {
  writeStore(OAUTH);
  mockFetch(() => okJson(fix('empty_feed')));
  const res = await svc.getRecommendedHome('videos');
  assert.equal(res.ok, true);
  assert.equal(res.feed_state, 'empty');
  assert.deepEqual(res.videos, []);
});

test('loggato con feed TV: video presenti e feed_state ok', async () => {
  writeStore(OAUTH);
  mockFetch(() => okJson(fix('tv_logged_in')));
  const res = await svc.getRecommendedHome('videos');
  assert.equal(res.ok, true);
  assert.equal(res.feed_state, 'ok');
  assert.ok(res.videos.length >= 1);
});

test('auth scaduta (401): YOUTUBE_AUTH_EXPIRED, auth_required, non ritentabile, senza retry', async () => {
  writeStore(OAUTH);
  mockFetch(() => failStatus(401));
  const res = await svc.getRecommendedHome('videos');
  assert.equal(res.ok, false);
  assert.equal(res.error_code, 'YOUTUBE_AUTH_EXPIRED');
  assert.equal(res.auth_required, true);
  assert.equal(res.retryable, false);
  assert.equal(browseCalls, 1);
});

test('logged_in=0 nella risposta: YOUTUBE_AUTH_EXPIRED', async () => {
  writeStore(OAUTH);
  mockFetch(() =>
    okJson({ responseContext: { serviceTrackingParams: [{ params: [{ key: 'logged_in', value: '0' }] }] } })
  );
  const res = await svc.getRecommendedHome('videos');
  assert.equal(res.error_code, 'YOUTUBE_AUTH_EXPIRED');
});

test('diagnostica: nessun token/cookie/email nei log', () => {
  svc.diag('test', {
    status: 401,
    reason: 'Bearer ya29.SECRET SAPISID=abc123 mario.rossi@example.com 1//refreshSecret',
  });
  const logs = svc.getDiagnosticLogs().logs.join('\n');
  assert.ok(logs.length > 0);
  assert.ok(!/ya29\.SECRET|abc123|mario\.rossi|refreshSecret/.test(logs), logs);
});
