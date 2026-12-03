import { useQuery } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { sportKeys } from './sportKeys';

export function useSportMatches(sportType: number, italyOnly: boolean, query: string, liveOnly: boolean) {
  const q = query.trim();
  return useQuery({
    queryKey: sportKeys.matches(sportType, italyOnly, q, liveOnly),
    queryFn: () =>
      scenaClient.getSportMatches({
        sportType: sportType > 0 ? sportType : undefined,
        italyOnly,
        query: q || undefined,
        liveOnly,
      }),
    staleTime: 25_000,
    refetchInterval: 45_000,
  });
}
