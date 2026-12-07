export const sportKeys = {
  all: ['sport'] as const,
  catalog: () => [...sportKeys.all, 'catalog'] as const,
  cacheStatus: () => [...sportKeys.all, 'cache-status'] as const,
  matches: (sportType: number, italyOnly: boolean, query: string, liveOnly: boolean) =>
    [...sportKeys.all, 'matches', sportType, italyOnly, query, liveOnly] as const,
} as const;
