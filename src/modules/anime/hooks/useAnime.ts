import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { animeKeys } from './animeKeys';

export interface IAnimeArchiveFilters {
  query?: string;
  status?: string;
  genre?: string;
  studio?: string;
  letter?: string;
  format?: string;
  season?: string;
  year?: string;
  lang?: string;
  sort?: string;
}

export function useAnimeHome(enabled = true) {
  return useQuery({
    queryKey: [...animeKeys.home(), 'single'],
    queryFn: () => scenaClient.getAnimeHome(1),
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: animeKeys.search(q),
    queryFn: () => scenaClient.searchAnime(q),
    enabled: Boolean(q),
    staleTime: 120_000,
  });
}

export function useAnimeHomeInfinite(enabled = true) {
  return useInfiniteQuery({
    queryKey: animeKeys.home(),
    queryFn: ({ pageParam }) => scenaClient.getAnimeHome(pageParam),
    initialPageParam: 1,
    getNextPageParam: (lastPage, allPages) => {
      const more = lastPage.latest_has_more ?? lastPage.recent_has_more ?? (lastPage.latest_episodes.length >= 12 || lastPage.recently_added.length >= 12);
      return more ? allPages.length + 1 : undefined;
    },
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeGenres() {
  return useQuery({
    queryKey: animeKeys.genres(),
    queryFn: () => scenaClient.getAnimeGenres(),
    staleTime: 600_000,
  });
}

export function useAnimeFilters(enabled = true) {
  return useQuery({
    queryKey: animeKeys.filters(),
    queryFn: () => scenaClient.getAnimeFilters(false),
    enabled,
    staleTime: 180_000,
    refetchOnWindowFocus: true,
  });
}

export function useAnimeArchiveInfinite(filters: IAnimeArchiveFilters, enabled = true) {
  return useInfiniteQuery({
    queryKey: animeKeys.archive(filters as Record<string, string | number | undefined>),
    queryFn: ({ pageParam }) => scenaClient.getAnimeArchive({ ...filters, page: pageParam }),
    initialPageParam: 1,
    getNextPageParam: (lastPage, allPages) => {
      const more = lastPage.has_more ?? lastPage.results.length >= 12;
      return more ? allPages.length + 1 : undefined;
    },
    enabled,
    staleTime: 120_000,
  });
}

export function useAnimeDetail(slug: string) {
  return useQuery({
    queryKey: animeKeys.detail(slug),
    queryFn: () => scenaClient.getAnimeDetail(slug),
    enabled: Boolean(slug),
    staleTime: 300_000,
  });
}

export function useAnimeEpisodes(slug: string) {
  return useQuery({
    queryKey: animeKeys.episodes(slug),
    queryFn: () => scenaClient.getAnimeEpisodes(slug),
    enabled: Boolean(slug),
    staleTime: 300_000,
  });
}

export function useAnimeCalendar(enabled = true, weekOffset = 0) {
  return useQuery({
    queryKey: animeKeys.calendar(weekOffset),
    queryFn: () => scenaClient.getAnimeCalendar(weekOffset),
    enabled,
    staleTime: 180_000,
  });
}
