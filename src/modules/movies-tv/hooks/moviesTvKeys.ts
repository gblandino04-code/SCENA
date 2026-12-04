export const moviesTvKeys = {
  all: ['movies-tv'] as const,
  home: () => [...moviesTvKeys.all, 'home'] as const,
  upcoming: () => [...moviesTvKeys.all, 'upcoming'] as const,
  filters: () => [...moviesTvKeys.all, 'filters'] as const,
  archive: (filters: Record<string, string | number | undefined>) =>
    [...moviesTvKeys.all, 'archive', filters] as const,
  search: (query: string) => [...moviesTvKeys.all, 'search', query] as const,
  detail: (titleId: number, slug: string, season?: number) =>
    [...moviesTvKeys.all, 'detail', titleId, slug, season ?? 'default'] as const,
} as const;