export const youtubeKeys = {
  all: ['youtube'] as const,
  state: () => [...youtubeKeys.all, 'state'] as const,
  home: (tab: string) => [...youtubeKeys.all, 'home', tab] as const,
  subsFeed: (tab: string) => [...youtubeKeys.all, 'subs-feed', tab] as const,
  channel: (channelId: string, tab: string) => [...youtubeKeys.all, 'channel', channelId, tab] as const,
  search: (query: string, tab: string) => [...youtubeKeys.all, 'search', query, tab] as const,
} as const;
