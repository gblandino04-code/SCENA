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
