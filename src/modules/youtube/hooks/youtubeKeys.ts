export const youtubeKeys = {
  all: ['youtube'] as const,
  state: () => [...youtubeKeys.all, 'state'] as const,
  recommendedHome: (tab: string, region = 'IT', authKey = 'anon') =>
    [...youtubeKeys.all, 'recommended-home', tab, region, authKey] as const,
  home: (tab: string, region = 'IT') => [...youtubeKeys.all, 'home', tab, region] as const,
  subsFeed: (tab: string) => [...youtubeKeys.all, 'subs-feed', tab] as const,
  channel: (channelId: string, tab: string) => [...youtubeKeys.all, 'channel', channelId, tab] as const,
  search: (query: string, tab: string) => [...youtubeKeys.all, 'search', query, tab] as const,
} as const;


