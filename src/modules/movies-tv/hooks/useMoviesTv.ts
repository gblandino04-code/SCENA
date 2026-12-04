import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { moviesTvKeys } from './moviesTvKeys';

export interface IMovieTvArchiveFilters {
  query?: string;
  type?: string;
  genre?: string;
  country?: string;
  year?: string;
  score?: string;
  service?: string;
  sort?: string;
}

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

export function useScFilters(enabled = true) {
  return useQuery({
    queryKey: moviesTvKeys.filters(),
    queryFn: () => scenaClient.getScFilters(false),
    enabled,
    staleTime: 300_000,
    retry: 0,
  });
}

export function useScArchiveInfinite(filters: IMovieTvArchiveFilters, enabled = true) {
  return useInfiniteQuery({
    queryKey: moviesTvKeys.archive(filters as Record<string, string | number | undefined>),
    queryFn: ({ pageParam }) =>
      scenaClient.getScArchive({
        ...filters,
        page: pageParam,
        limit: 24,
      }),
    initialPageParam: 1,
    getNextPageParam: (lastPage, allPages) => {
      if (lastPage.has_more) return allPages.length + 1;
      return undefined;
    },
    enabled,
    staleTime: 120_000,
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

export function useScTitleDetail(titleId: number, slug: string, season?: number, enabled = true) {
  return useQuery({
    queryKey: moviesTvKeys.detail(titleId, slug, season),
    queryFn: () => scenaClient.getScTitleDetail(titleId, slug, season),
    enabled: enabled && titleId > 0 && Boolean(slug),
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