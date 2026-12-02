import type { IPlayerTarget, ScenaSource } from '@/shared/types/scena.types';

const VALID_SOURCE_RX = /^[a-z][a-z0-9_]{1,31}$/;

export function buildPlayerUrl(target: IPlayerTarget): string {
  const params = new URLSearchParams({
    source: target.source,
    mediaId: target.mediaId,
    title: target.title,
  });
  if (target.subtitle) params.set('subtitle', target.subtitle);
  if (target.coverUrl) params.set('coverUrl', target.coverUrl);
  if (target.slug) params.set('slug', target.slug);
  if (target.mediaType) params.set('mediaType', target.mediaType);
  if (target.seasonNumber !== undefined) params.set('seasonNumber', String(target.seasonNumber));
  if (target.episodeId !== undefined) params.set('episodeId', String(target.episodeId));
  if (target.episodeNumber !== undefined) params.set('episodeNumber', String(target.episodeNumber));
  if (target.lang) params.set('lang', target.lang);
  if (target.sportType !== undefined) params.set('sportType', String(target.sportType));
  if (target.sportStreamIndex !== undefined) params.set('sportStreamIndex', String(target.sportStreamIndex));
  if (target.vodId) params.set('vodId', target.vodId);
  if (target.startPosSec && target.startPosSec > 0) params.set('startPosSec', String(Math.floor(target.startPosSec)));
  if (target.startPaused) params.set('startPaused', '1');
  return `/player?${params.toString()}`;
}

export function parsePlayerTarget(search: string): IPlayerTarget | null {
  const params = new URLSearchParams(search);
  const rawSource = (params.get('source') || '').trim().toLowerCase() as ScenaSource;
  const mediaId = params.get('mediaId') || '';
  if (!VALID_SOURCE_RX.test(rawSource) || !mediaId) return null;

  const num = (key: string): number | undefined => {
    const v = params.get(key);
    if (!v) return undefined;
    const n = Number(v);
    return Number.isFinite(n) ? n : undefined;
  };

  return {
    source: rawSource,
    mediaId,
    title: params.get('title') || mediaId,
    subtitle: params.get('subtitle') || undefined,
    coverUrl: params.get('coverUrl') || undefined,
    slug: params.get('slug') || undefined,
    mediaType: params.get('mediaType') || undefined,
    seasonNumber: num('seasonNumber'),
    episodeId: num('episodeId'),
    episodeNumber: num('episodeNumber'),
    lang: params.get('lang') || undefined,
    sportType: num('sportType'),
    sportStreamIndex: num('sportStreamIndex'),
    vodId: params.get('vodId') || undefined,
    startPosSec: num('startPosSec'),
    startPaused: params.get('startPaused') === '1',
  };
}
