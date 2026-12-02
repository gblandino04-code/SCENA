import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IBookmarkItem, IBookmarksResponse, ScenaSource } from '@/shared/types/scena.types';
import { bookmarkKeys } from './bookmarkKeys';

export function useBookmarks(enabled = true) {
  return useQuery({
    queryKey: bookmarkKeys.list(),
    queryFn: () => scenaClient.getBookmarks(),
    enabled,
    staleTime: 30_000,
    refetchInterval: 60_000,
  });
}

export function useBookmarkMutations() {
  const queryClient = useQueryClient();

  const upsert = useMutation({
    mutationFn: (payload: Partial<IBookmarkItem> & { source: ScenaSource; media_id: string }) =>
      scenaClient.upsertBookmark(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
    },
  });

  const remove = useMutation({
    mutationFn: (id: string) => scenaClient.deleteBookmark(id),
    onMutate: async (id: string) => {
      await queryClient.cancelQueries({ queryKey: bookmarkKeys.list() });
      const prev = queryClient.getQueryData<IBookmarksResponse>(bookmarkKeys.list());
      if (prev) {
        const nextItems = prev.items.filter((it) => it.id !== id);
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), {
          ...prev,
          items: nextItems,
          new_releases_count: nextItems.filter((it) => it.has_new_release).length,
        });
      }
      return { prev };
    },
    onError: (_err, _id, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), ctx.prev);
      }
    },
    onSuccess: (data) => {
      if (data && Array.isArray(data.items)) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
      } else {
        queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
      }
    },
  });

  const checkNow = useMutation({
    mutationFn: () => scenaClient.checkBookmarksNow(),
    onSuccess: (data) => {
      queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
    },
  });

  const markSeen = useMutation({
    mutationFn: (id: string) => scenaClient.markBookmarkSeen(id),
    onSuccess: (data) => {
      if (data && Array.isArray(data.items)) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
      } else {
        queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
      }
    },
  });

  const updateWatched = useMutation({
    mutationFn: (payload: { id: string; delta?: number; markAll?: boolean; reset?: boolean }) =>
      scenaClient.updateBookmarkWatched(
        payload.id,
        payload.delta ?? 1,
        Boolean(payload.markAll),
        Boolean(payload.reset)
      ),
    onMutate: async (payload) => {
      await queryClient.cancelQueries({ queryKey: bookmarkKeys.list() });
      const prev = queryClient.getQueryData<IBookmarksResponse>(bookmarkKeys.list());
      if (prev) {
        const nextItems = prev.items.map((it) => {
          if (it.id !== payload.id) return it;
          const known = Math.max(0, it.known_episodes || 0);
          const curW = Math.max(0, it.watched_episodes ?? 0);
          const nextW = payload.reset
            ? 0
            : payload.markAll
              ? known
              : Math.max(0, known > 0 ? Math.min(known, curW + (payload.delta ?? 1)) : curW + (payload.delta ?? 1));
          const unseen = Math.max(0, known - nextW);
          return {
            ...it,
            watched_episodes: nextW,
            unseen_episodes: unseen,
            has_new_release: unseen > 0,
            release_badge: unseen === 0 ? '' : unseen === 1 ? '+1 nuovo ep.' : `+${unseen} nuovi ep.`,
          };
        });
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), {
          ...prev,
          items: nextItems,
          new_releases_count: nextItems.filter((it) => it.has_new_release).length,
        });
      }
      return { prev };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prev) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), ctx.prev);
      }
    },
    onSuccess: (data) => {
      if (data && Array.isArray(data.items)) {
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
      } else {
        queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
      }
    },
  });

  return { upsert, remove, checkNow, markSeen, updateWatched };
}
