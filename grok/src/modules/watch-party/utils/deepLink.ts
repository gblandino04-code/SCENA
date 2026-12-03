const CONTROL_AND_BIDI_RX = /[\u0000-\u001F\u007F\u200B-\u200F\u202A-\u202E\u2060-\u2069\uFEFF]/g;

// Whitelist rigorosa formato invito SCENA:
// SCN-<16..32 char Base32 con trattini>.<48..60 char Base32 Ed25519>[@broker | @custom:host[:porta]]
const SCENA_INVITE_WHITELIST_RX =
  /^SCN-[2-9A-HJ-NP-Z-]{16,40}\.[2-9A-HJ-NP-Z]{48,60}(?:@(?:[a-z0-9_-]{2,24}|custom:[a-z0-9.-]{1,120}(?::[1-9]\d{0,4})?))?$/;

export const MAX_INVITE_TOKEN_LENGTH = 240;
export const MAX_NICK_LENGTH = 32;

export function sanitizePlainNick(raw: string | null | undefined, fallback = 'Leader'): string {
  const clean = String(raw || '')
    .replace(CONTROL_AND_BIDI_RX, '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, MAX_NICK_LENGTH);
  return clean || fallback;
}

export function isValidScenaInviteToken(rawToken: string): boolean {
  const token = String(rawToken || '').trim();
  if (!token || token.length > MAX_INVITE_TOKEN_LENGTH) return false;
  if (!SCENA_INVITE_WHITELIST_RX.test(token)) return false;

  const [beforeAt, brokerHint = ''] = token.split('@');
  const [codePart] = beforeAt.split('.');
  const cleanCode = codePart.slice(4).replace(/-/g, '');
  if (cleanCode.length < 16 || cleanCode.length > 32) return false;

  if (brokerHint.startsWith('custom:')) {
    const rest = brokerHint.slice('custom:'.length);
    const colonIdx = rest.lastIndexOf(':');
    const host = colonIdx >= 0 ? rest.slice(0, colonIdx) : rest;
    const portStr = colonIdx >= 0 ? rest.slice(colonIdx + 1) : '';
    if (!host || host.includes('..') || host.startsWith('.') || host.endsWith('.')) return false;
    if (portStr) {
      const port = Number(portStr);
      if (!Number.isInteger(port) || port < 1 || port > 65535) return false;
    }
  }
  return true;
}

export interface ParsedWatchPartyDeepLink {
  invite: string;
  token: string;
  nick: string;
}

export function parseWatchPartyDeepLink(rawUrl: string): ParsedWatchPartyDeepLink | null {
  const s = String(rawUrl || '').trim();
  if (!s || s.length > 420) return null;

  let rest = '';
  if (s.toLowerCase().startsWith('scena://wp/')) {
    rest = s.slice('scena://wp/'.length);
  } else if (s.toLowerCase().startsWith('https://')) {
    const hashIdx = s.indexOf('#');
    if (hashIdx < 0) return null;
    rest = s.slice(hashIdx + 1);
  } else {
    return null;
  }

  const qIdx = rest.indexOf('?');
  const rawToken = (qIdx >= 0 ? rest.slice(0, qIdx) : rest).replace(/^\/+|\/+$/g, '');
  if (!isValidScenaInviteToken(rawToken)) return null;

  const params = new URLSearchParams(qIdx >= 0 ? rest.slice(qIdx + 1) : '');
  const nick = sanitizePlainNick(params.get('nick'), 'Leader');
  return {
    invite: `scena://wp/${rawToken}`,
    token: rawToken,
    nick,
  };
}

export function buildWatchPartyShareLink(
  inviteToken: string,
  leaderNick: string,
  linkBaseUrl?: string | null,
): string {
  const token = String(inviteToken || '').trim();
  const safeNick = sanitizePlainNick(leaderNick, 'Leader');
  const encodedNick = encodeURIComponent(safeNick);
  const base = String(linkBaseUrl || '').trim();
  if (base.startsWith('https://')) {
    const cleanBase = base.split('#')[0];
    return `${cleanBase}#${token}?nick=${encodedNick}`;
  }
  return `scena://wp/${token}?nick=${encodedNick}`;
}
