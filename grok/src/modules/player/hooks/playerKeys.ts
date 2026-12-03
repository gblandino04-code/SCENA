import type { IPlayerTarget } from '@/shared/types/scena.types';

export const playerKeys = {
  all: ['player'] as const,
  stream: (target: IPlayerTarget | null, quality: string, sportStreamIdx: number) =>
    [...playerKeys.all, 'stream', target, quality, sportStreamIdx] as const,
  scDetail: (titleId: number, slug: string, season?: number) =>
    [...playerKeys.all, 'sc-detail', titleId, slug, season ?? 1] as const,
  animeEpisodes: (slug: string) => [...playerKeys.all, 'anime-episodes', slug] as const,
  twitchVods: (channel: string) => [...playerKeys.all, 'twitch-vods', channel] as const,
} as const;
