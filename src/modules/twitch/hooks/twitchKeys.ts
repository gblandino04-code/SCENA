export const twitchKeys = {
  all: ['twitch'] as const,
  authStatus: () => [...twitchKeys.all, 'auth'] as const,
  followed: () => [...twitchKeys.all, 'followed'] as const,
  favorites: () => [...twitchKeys.all, 'favorites'] as const,
  categories: (query: string) => [...twitchKeys.all, 'categories', query] as const,
  home: (category: string) => [...twitchKeys.all, 'home', category] as const,
  search: (query: string) => [...twitchKeys.all, 'search', query] as const,
} as const;
