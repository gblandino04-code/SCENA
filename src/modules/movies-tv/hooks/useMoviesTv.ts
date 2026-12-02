import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { moviesTvKeys } from './moviesTvKeys';

export function useScHome(enabled = true) {
  return useQuery({
    queryKey: moviesTvKeys.home(),
    queryFn: () => scenaClient.getScHome(),
    enabled,
    staleTime: 180_000,
    retry: 0,
  });
}

export function useScUpcoming(enabled = true) {
  return useQuery({
    queryKey: moviesTvKeys.upcoming(),
    queryFn: () => scenaClient.getScUpcoming(),
    enabled,
    staleTime: 180_000,
    retry: 0,
  });
}

export function useScSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: moviesTvKeys.search(q),
    queryFn: () => scenaClient.searchSc(q),
    enabled: Boolean(q),
    staleTime: 120_000,
    retry: 0,
  });
}

export function useResolveScDomain() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => scenaClient.resolveScDomain(true),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: moviesTvKeys.all });
    },
  });
}
