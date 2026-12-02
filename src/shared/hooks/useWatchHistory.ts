import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IWatchHistoryItem, IWatchHistoryResponse, ScenaSource } from '@/shared/types/scena.types';

export const watchHistoryKeys = {
  all: ['watch-history'] as const,
  bySource: (source: string) => [...watchHistoryKeys.all, source || 'all'] as const,
};

export function useWatchHistory(source = '', enabled = true) {
  return useQuery<IWatchHistoryResponse>({
    queryKey: watchHistoryKeys.bySource(source),
    queryFn: () => scenaClient.getWatchHistory(source),
    enabled,
    staleTime: 15_000,
  });
}

export function useWatchHistoryMutations() {
  const queryClient = useQueryClient();

  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: watchHistoryKeys.all });
  };

  const record = useMutation({
    mutationFn: (payload: Partial<IWatchHistoryItem> & { source: ScenaSource; media_id: string }) =>
      scenaClient.recordWatchHistory(payload),
    onSuccess: invalidateAll,
  });

  const remove = useMutation({
    mutationFn: (entryId: string) => scenaClient.removeWatchHistoryItem(entryId),
    onSuccess: invalidateAll,
  });

  const clear = useMutation({
    mutationFn: (source?: string) => scenaClient.clearWatchHistory(source || ''),
    onSuccess: invalidateAll,
  });

  return { record, remove, clear };
}
