export const animeKeys = {
  all: ['anime'] as const,
  home: () => [...animeKeys.all, 'home'] as const,
  genres: () => [...animeKeys.all, 'genres'] as const,
  filters: () => [...animeKeys.all, 'filters'] as const,
  search: (query: string) => [...animeKeys.all, 'search', query] as const,
  archive: (filters: Record<string, string | number | undefined>) => [...animeKeys.all, 'archive', filters] as const,
  calendar: (weekOffset = 0) => [...animeKeys.all, 'calendar', weekOffset] as const,
  detail: (slug: string) => [...animeKeys.all, 'detail', slug] as const,
  episodes: (slug: string) => [...animeKeys.all, 'episodes', slug] as const,
} as const;
