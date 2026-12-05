import { useQuery } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IPlayerTarget } from '@/shared/types/scena.types';
import { playerKeys } from './playerKeys';

export interface INormalizedPlayback {
  streamType: 'hls' | 'mp4' | 'split' | 'embed';
  fallbackReason?: string;
  ageRestricted?: boolean;
  requiresAuth?: boolean;
  resolvedDomain?: string;
  playbackUrl: string;
  backupPlaybackUrl?: string;
  embedUrl?: string;
  audioUrl?: string;
  isLive: boolean;
  durationSec?: number;
  title: string;
  subtitle: string;
  channelId?: string;
  description?: string;
  explicitQualities: Array<{ label: string; value: string }>;
  activeQualityValue: string;
  twitchDisplayName?: string;
  twitchGame?: string;
  twitchViewers?: number;
  twitchAvatarUrl?: string;
  twitchTags?: string[];
  twitchIsVerified?: boolean;
  twitchStartedAt?: string;
}

export function usePlayerStream(
  target: IPlayerTarget | null,
  preferredTwitchQuality: string,
  sportStreamIndex: number
) {
  const isLiveTarget =
    (target?.source === 'twitch' && !target.vodId) || target?.source === 'sport';
  return useQuery<INormalizedPlayback>({
    queryKey: playerKeys.stream(target, preferredTwitchQuality, sportStreamIndex),
    enabled: Boolean(target),
    retry: 0,
    staleTime: isLiveTarget ? 0 : 60_000,
    gcTime: isLiveTarget ? 0 : 5 * 60_000,
    refetchOnMount: isLiveTarget ? 'always' : true,
    queryFn: async () => {
      if (!target) throw new Error('Nessun contenuto selezionato.');

      if (target.source === 'youtube') {
        const res = await scenaClient.getYouTubeStream(target.mediaId);
        return {
          streamType: res.stream_type,
          fallbackReason: res.fallback_reason || '',
          ageRestricted: Boolean(res.age_restricted),
          requiresAuth: Boolean(res.requires_auth),
          playbackUrl: res.playback_url,
          embedUrl: res.embed_url,
          audioUrl: res.audio_url,
          isLive: res.is_live,
          durationSec: res.duration_sec || 0,
          title: res.title || target.title,
          subtitle: res.author || target.subtitle || 'YouTube',
          channelId: res.channel_id || '',
          description: res.description,
          explicitQualities: res.qualities.map((q) => ({ label: q.label, value: q.url })),
          activeQualityValue: res.playback_url,
        };
      }

      if (target.source === 'twitch') {
        if (target.vodId) {
          const res = await scenaClient.getTwitchVodStream(target.vodId, target.mediaId, preferredTwitchQuality);
          return {
            streamType: 'hls',
            playbackUrl: res.playback_url,
            isLive: false,
            title: target.title,
            subtitle: `${target.mediaId} · VOD Twitch`,
            explicitQualities: res.qualities.map((q) => ({ label: q, value: q })),
            activeQualityValue: res.quality,
          };
        }
        const res = await scenaClient.getTwitchLiveStream(target.mediaId, preferredTwitchQuality);
        return {
          streamType: 'hls',
          playbackUrl: res.playback_url,
          backupPlaybackUrl: res.backup_playback_url,
          isLive: true,
          title: res.title || target.title,
          subtitle: `${res.display_name || target.mediaId}${res.game ? ` · ${res.game}` : ''}`,
          explicitQualities: res.qualities.map((q) => ({ label: q, value: q })),
          activeQualityValue: res.quality,
          twitchDisplayName: res.display_name || target.mediaId,
          twitchGame: res.game || '',
          twitchViewers: res.viewers || 0,
          twitchAvatarUrl: res.avatar_url || target.coverUrl || '',
          twitchTags: Array.isArray(res.tags) ? res.tags : [],
          twitchIsVerified: Boolean(res.is_verified),
          twitchStartedAt: res.started_at || '',
        };
      }

      if (target.source === 'sport') {
        const matchId = Number(target.mediaId);
        const res = await scenaClient.getSportStream(matchId, target.sportType || 1, sportStreamIndex);
        return {
          streamType: res.stream_type,
          playbackUrl: res.playback_url,
          isLive: Boolean(res.match?.is_live ?? true),
          title: res.match?.event_title || target.title,
          subtitle: res.match?.league_name || target.subtitle || 'Sport Live',
          explicitQualities: res.available_streams.map((s) => ({
            label: s.label,
            value: String(s.index),
          })),
          activeQualityValue: String(res.stream_index),
        };
      }

      if (target.source === 'anime') {
        const slug = target.slug || target.mediaId.split(':')[0];
        const epNum = target.episodeNumber || Number(target.mediaId.split(':')[1]) || 1;
        const lang = target.lang || 'SUB_ITA';
        const res = await scenaClient.getAnimeStream(slug, epNum, lang);
        return {
          streamType: res.stream_type,
          playbackUrl: res.playback_url,
          isLive: false,
          title: `${res.title} — Ep. ${res.episode_number}`,
          subtitle: `${res.episode_title} · ${res.language.replace('_', ' ')}${res.quality ? ` · ${res.quality}` : ''}`,
          explicitQualities: [],
          activeQualityValue: res.quality || 'Auto',
        };
      }

      if (target.source === 'movies_tv') {
        const titleId = Number(target.mediaId.split(':')[0]);
        const res = await scenaClient.getScStream(titleId, target.episodeId);
        return {
          streamType: 'hls',
          resolvedDomain: (res as unknown as { domain?: string }).domain || '',
          playbackUrl: res.playback_url,
          isLive: false,
          title: target.title,
          subtitle: target.subtitle || (res.can_play_fhd ? 'StreamingCommunity · Full HD' : 'StreamingCommunity'),
          explicitQualities: [],
          activeQualityValue: 'Auto',
        };
      }

      // Qualsiasi futuro modulo generico installato dallo Store
      const gen = await scenaClient.resolveGenericModule(target.source, target.mediaId);
      return {
        streamType: (gen.stream_type as INormalizedPlayback['streamType']) || 'hls',
        playbackUrl: String(gen.playback_url || ''),
        isLive: Boolean(gen.is_live),
        title: String(gen.title || target.title),
        subtitle: String(gen.subtitle || target.source),
        explicitQualities: [],
        activeQualityValue: 'Auto',
      };
    },
  });
}

export function useScTitleDetailForPlayer(target: IPlayerTarget | null) {
  const titleId = target?.source === 'movies_tv' ? Number(target.mediaId.split(':')[0]) : 0;
  const slug = target?.slug || '';
  return useQuery({
    queryKey: playerKeys.scDetail(titleId, slug, target?.seasonNumber),
    enabled: Boolean(target?.source === 'movies_tv' && titleId > 0 && slug),
    staleTime: 120_000,
    queryFn: () => scenaClient.getScTitleDetail(titleId, slug, target?.seasonNumber),
  });
}

export function useAnimeEpisodesForPlayer(target: IPlayerTarget | null) {
  const slug = target?.source === 'anime' ? target.slug || target.mediaId.split(':')[0] : '';
  return useQuery({
    queryKey: playerKeys.animeEpisodes(slug),
    enabled: Boolean(target?.source === 'anime' && slug),
    staleTime: 120_000,
    queryFn: () => scenaClient.getAnimeEpisodes(slug),
  });
}

export function useTwitchVodsForPlayer(channel: string, enabled: boolean) {
  return useQuery({
    queryKey: playerKeys.twitchVods(channel),
    enabled: Boolean(channel && enabled),
    staleTime: 120_000,
    queryFn: () => scenaClient.getTwitchVods(channel),
  });
}
