import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type {
  IYouTubeChannelSummary,
  IYouTubeFreeTubeSettings,
  IYouTubeStoreState,
  IYouTubeVideo,
  YouTubeContentTab,
  YouTubeRating,
} from '@/shared/types/scena.types';
import { youtubeKeys } from './youtubeKeys';

export function useYouTubeState() {
  return useQuery({
    queryKey: youtubeKeys.state(),
    queryFn: () => scenaClient.getYouTubeState(),
    staleTime: 30_000,
  });
}

export function useYouTubeRecommendedHome(
  tab: YouTubeContentTab = 'videos',
  enabled = true,
  region = 'IT',
  authKey = 'anon'
) {
  return useInfiniteQuery({
    queryKey: youtubeKeys.recommendedHome(tab, region, authKey),
    initialPageParam: '',
    queryFn: ({ pageParam }) => scenaClient.getYouTubeRecommendedHome(tab, String(pageParam || '')),
    getNextPageParam: (lastPage) => (lastPage.has_more && lastPage.continuation ? lastPage.continuation : undefined),
    enabled,
    staleTime: 120_000,
    retry: (count, err) => {
      const e = err as { authRequired?: boolean; retryable?: boolean };
      if (e?.authRequired || e?.retryable === false) return false;
      return count < 1;
    },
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

export function useYouTubeVideoEngagement(videoId: string, enabled = true) {
  return useQuery({
    queryKey: [...youtubeKeys.all, 'engagement', videoId] as const,
    queryFn: () => scenaClient.getYouTubeVideoEngagement(videoId),
    enabled: enabled && Boolean(videoId),
    staleTime: 30_000,
  });
}

export function useYouTubeComments(videoId: string, enabled = true) {
  return useQuery({
    queryKey: [...youtubeKeys.all, 'comments', videoId] as const,
    queryFn: () => scenaClient.getYouTubeComments(videoId),
    enabled: enabled && Boolean(videoId),
    staleTime: 60_000,
  });
}

export function useYouTubeMutations() {
  const queryClient = useQueryClient();
  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: youtubeKeys.state() });
  };

  const toggleSubscription = useMutation({
    mutationFn: (channel: IYouTubeChannelSummary) => scenaClient.toggleYouTubeSubscription(channel),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, subscriptions: res.subscriptions } : prev
      );
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const syncAccountSubscriptions = useMutation({
    mutationFn: () => scenaClient.syncYouTubeAccountSubscriptions(),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, subscriptions: res.subscriptions, account_subscriptions: res.subscriptions } : prev
      );
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const createPlaylist = useMutation({
    mutationFn: (name: string) => scenaClient.createYouTubePlaylist(name),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, playlists: res.playlists } : prev
      );
      invalidateAll();
    },
  });

  const deletePlaylist = useMutation({
    mutationFn: (id: string) => scenaClient.deleteYouTubePlaylist(id),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, playlists: res.playlists } : prev
      );
      invalidateAll();
    },
  });

  const togglePlaylistVideo = useMutation({
    mutationFn: (vars: { playlistId: string; video: IYouTubeVideo }) =>
      scenaClient.toggleYouTubePlaylistVideo(vars.playlistId, vars.video),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, playlists: res.playlists } : prev
      );
      invalidateAll();
    },
  });

  const clearHistory = useMutation({
    mutationFn: (videoId?: string) => scenaClient.clearYouTubeHistory(videoId || ''),
    onSuccess: (res) => {
      queryClient.setQueryData<IYouTubeStoreState>(youtubeKeys.state(), (prev) =>
        prev ? { ...prev, history: res.history } : prev
      );
      invalidateAll();
    },
  });

  const updateSettings = useMutation({
    mutationFn: (patch: Partial<IYouTubeFreeTubeSettings>) => scenaClient.updateYouTubeSettings(patch),
    onSuccess: (_data, vars) => {
      invalidateAll();
      if (vars && ('region' in vars || 'lang' in vars)) {
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'recommended-home'] });
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'home'] });
        queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
      }
    },
  });

  const logoutYouTube = useMutation({
    mutationFn: () => scenaClient.logoutYouTubeAuth(),
    onSuccess: () => {
      void queryClient.resetQueries({ queryKey: youtubeKeys.all });
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'recommended-home'] });
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'home'] });
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const importFreeTube = useMutation({
    mutationFn: () => scenaClient.importFromFreeTube(),
    onSuccess: () => {
      invalidateAll();
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'subs-feed'] });
    },
  });

  const rateVideo = useMutation({
    mutationFn: (vars: { videoId: string; rating: YouTubeRating }) =>
      scenaClient.rateYouTubeVideo(vars.videoId, vars.rating),
    onSuccess: (_data, vars) => {
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'engagement', vars.videoId] });
    },
  });

  const postComment = useMutation({
    mutationFn: (vars: { videoId: string; text: string }) => scenaClient.postYouTubeComment(vars.videoId, vars.text),
    onSuccess: (_data, vars) => {
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'comments', vars.videoId] });
    },
  });

  const replyToComment = useMutation({
    mutationFn: (vars: { videoId: string; commentId: string; replyParams: string; text: string }) =>
      scenaClient.replyYouTubeComment(vars.videoId, vars.commentId, vars.replyParams, vars.text),
  });

  const likeComment = useMutation({
    mutationFn: (vars: { videoId: string; commentId: string; likeAction: string; liked: boolean }) =>
      scenaClient.likeYouTubeComment(vars.videoId, vars.commentId, vars.likeAction, vars.liked),
  });

  const deleteComment = useMutation({
    mutationFn: (vars: { videoId: string; commentId: string; deleteAction?: string; parentCommentId?: string }) =>
      scenaClient.deleteYouTubeComment(vars.videoId, vars.commentId, vars.deleteAction || '', vars.parentCommentId || ''),
    onSuccess: (_data, vars) => {
      queryClient.invalidateQueries({ queryKey: [...youtubeKeys.all, 'comments', vars.videoId] });
    },
  });

  return {
    toggleSubscription,
    syncAccountSubscriptions,
    createPlaylist,
    deletePlaylist,
    togglePlaylistVideo,
    clearHistory,
    updateSettings,
    logoutYouTube,
    importFreeTube,
    rateVideo,
    postComment,
    replyToComment,
    likeComment,
    deleteComment,
  };
}

