export const moviesTvKeys = {
  all: ['movies-tv'] as const,
  home: () => [...moviesTvKeys.all, 'home'] as const,
  upcoming: () => [...moviesTvKeys.all, 'upcoming'] as const,
  search: (query: string) => [...moviesTvKeys.all, 'search', query] as const,
} as const;
