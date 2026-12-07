import { useCallback, useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { sportKeys } from './sportKeys';

export function useSportCatalog(opts: { autoRefresh?: boolean; liveRefreshSec?: number } = {}) {
  const queryClient = useQueryClient();
  const autoRefresh = opts.autoRefresh !== false;
  const liveRefreshSec = Math.max(15, Number(opts.liveRefreshSec || 30));
  const [isLiveRefreshing, setIsLiveRefreshing] = useState(false);

  const query = useQuery({
    queryKey: sportKeys.catalog(),
    queryFn: () => scenaClient.getSportMatches({}),
    staleTime: 30_000,
    refetchInterval: autoRefresh ? 180_000 : false,
  });

  // Aggiornamento prioritario in background dei soli punteggi/stati LIVE
  useEffect(() => {
    if (!autoRefresh) return;
    let cancelled = false;
    const id = window.setInterval(async () => {
      if (cancelled || document.visibilityState === 'hidden') return;
      setIsLiveRefreshing(true);
      try {
        const freshLive = await scenaClient.getSportMatches({ liveRefresh: true });
        if (!cancelled && freshLive?.ok) {
          queryClient.setQueryData(sportKeys.catalog(), freshLive);
        }
      } catch {
        // Mantiene cache SWR corrente senza errori invasivi
      } finally {
        if (!cancelled) setIsLiveRefreshing(false);
      }
    }, liveRefreshSec * 1000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [autoRefresh, liveRefreshSec, queryClient]);

  const forceRefresh = useCallback(async () => {
    setIsLiveRefreshing(true);
    try {
      const fresh = await scenaClient.getSportMatches({ force: true });
      queryClient.setQueryData(sportKeys.catalog(), fresh);
    } finally {
      setIsLiveRefreshing(false);
    }
  }, [queryClient]);

  return {
    ...query,
    isLiveRefreshing,
    forceRefresh,
  };
}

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
