import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IBookmarkItem, IBookmarksResponse, ScenaSource } from '@/shared/types/scena.types';
import { bookmarkKeys } from './bookmarkKeys';

function sortBookmarks(items: IBookmarkItem[]): IBookmarkItem[] {
  return [...items].sort((a, b) => {
    const pinDiff = Number(Boolean(b.pinned)) - Number(Boolean(a.pinned));
    if (pinDiff !== 0) return pinDiff;
    const notifDiff = Number(Boolean(b.notify_new_release)) - Number(Boolean(a.notify_new_release));
    if (notifDiff !== 0) return notifDiff;
    const relDiff = Number(Boolean(b.has_new_release)) - Number(Boolean(a.has_new_release));
    if (relDiff !== 0) return relDiff;
    return (b.updated_at || b.created_at || 0) - (a.updated_at || a.created_at || 0);
  });
}

export function useBookmarks(enabled = true, refetchIntervalMs: number | false = 60_000) {
  return useQuery({
    queryKey: bookmarkKeys.list(),
    queryFn: () => scenaClient.getBookmarks(),
    enabled,
    staleTime: 25_000,
    refetchInterval: refetchIntervalMs,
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
          new_releases_count: nextItems.filter((it) => Boolean(it.notify_new_release)).length,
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

  const togglePin = useMutation({
    mutationFn: (payload: { id: string; pinned?: boolean }) =>
      scenaClient.toggleBookmarkPin(payload.id, payload.pinned),
    onMutate: async (payload) => {
      await queryClient.cancelQueries({ queryKey: bookmarkKeys.list() });
      const prev = queryClient.getQueryData<IBookmarksResponse>(bookmarkKeys.list());
      if (prev) {
        const nextItems = sortBookmarks(
          prev.items.map((it) =>
            it.id === payload.id
              ? { ...it, pinned: payload.pinned ?? !Boolean(it.pinned), updated_at: Math.floor(Date.now() / 1000) }
              : it
          )
        );
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), {
          ...prev,
          items: nextItems,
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
    mutationFn: (payload: { id: string; delta?: number; markAll?: boolean; reset?: boolean; season?: number }) =>
      scenaClient.updateBookmarkWatched(
        payload.id,
        payload.delta ?? 1,
        Boolean(payload.markAll),
        Boolean(payload.reset),
        payload.season
      ),
    onMutate: async (payload) => {
      await queryClient.cancelQueries({ queryKey: bookmarkKeys.list() });
      const prev = queryClient.getQueryData<IBookmarksResponse>(bookmarkKeys.list());
      if (prev) {
        const nextItems = prev.items.map((it) => {
          if (it.id !== payload.id) return it;
          if (typeof payload.season === 'number') {
            const seasonsInfo = Array.isArray(it.seasons_info) ? it.seasons_info : [];
            const validNums = seasonsInfo.map((s) => s.number);
            const maxAllowed =
              validNums.length > 0
                ? validNums[validNums.length - 1]
                : Math.max(1, it.known_seasons || it.tracked_season || 1);
            const clampedS = Math.max(1, Math.min(payload.season, maxAllowed));
            const sInfo = seasonsInfo.find((s) => s.number === clampedS);
            const known = sInfo ? Math.max(0, sInfo.episodes_count) : Math.max(0, it.known_episodes || 0);
            const wbs = { ...(it.watched_by_season || {}) };
            const rawW = wbs[String(clampedS)] ?? 0;
            const nextW = known > 0 ? Math.min(known, rawW) : rawW;
            const unseen = Math.max(0, known - nextW);
            const ks = validNums.length > 0 ? validNums.length : Math.max(1, it.known_seasons || 1);
            const epPart = unseen === 1 ? '+1 nuovo ep.' : `+${unseen} nuovi ep.`;
            return {
              ...it,
              tracked_season: clampedS,
              known_seasons: ks,
              known_episodes: known,
              watched_episodes: nextW,
              unseen_episodes: unseen,
              watched_by_season: { ...wbs, [String(clampedS)]: nextW },
              has_new_release: unseen > 0,
              notify_new_release: unseen > 0 ? Boolean(it.notify_new_release) : false,
              release_badge: unseen === 0 ? '' : ks > 1 || clampedS > 1 ? `S${clampedS} · ${epPart}` : epPart,
            };
          }
          const curS = Math.max(1, it.tracked_season || 1);
          const known = Math.max(0, it.known_episodes || 0);
          const curW = Math.max(0, it.watched_episodes ?? 0);
          const nextW = payload.reset
            ? 0
            : payload.markAll
              ? known
              : Math.max(0, known > 0 ? Math.min(known, curW + (payload.delta ?? 1)) : curW + (payload.delta ?? 1));
          const unseen = Math.max(0, known - nextW);
          const ks = Math.max(it.known_seasons || 0, curS);
          const epPart = unseen === 1 ? '+1 nuovo ep.' : `+${unseen} nuovi ep.`;
          return {
            ...it,
            watched_episodes: nextW,
            unseen_episodes: unseen,
            watched_by_season: { ...(it.watched_by_season || {}), [String(curS)]: nextW },
            has_new_release: unseen > 0,
            notify_new_release: unseen > 0 ? Boolean(it.notify_new_release) : false,
            release_badge: unseen === 0 ? '' : ks > 1 || curS > 1 ? `S${curS} · ${epPart}` : epPart,
          };
        });
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), {
          ...prev,
          items: nextItems,
          new_releases_count: nextItems.filter((it) => Boolean(it.notify_new_release)).length,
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

  const setWatchedState = useMutation({
    mutationFn: (payload: { id: string; watchedState: 'in_progress' | 'watched' }) =>
      scenaClient.setBookmarkWatchedState(payload.id, payload.watchedState),
    onMutate: async (payload) => {
      await queryClient.cancelQueries({ queryKey: bookmarkKeys.list() });
      const prev = queryClient.getQueryData<IBookmarksResponse>(bookmarkKeys.list());
      if (prev) {
        const nowSec = Math.floor(Date.now() / 1000);
        const nextItems = prev.items.map((it) =>
          it.id === payload.id
            ? {
                ...it,
                watched_state: payload.watchedState,
                completed_at: payload.watchedState === 'watched' ? nowSec : null,
                notify_new_release: payload.watchedState === 'watched' ? false : it.notify_new_release,
                updated_at: nowSec,
              }
            : it
        );
        queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), { ...prev, items: nextItems });
      }
      return { prev };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.prev) queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), ctx.prev);
    },
    onSuccess: (data) => {
      if (data && Array.isArray(data.items)) queryClient.setQueryData<IBookmarksResponse>(bookmarkKeys.list(), data);
      else queryClient.invalidateQueries({ queryKey: bookmarkKeys.all });
    },
  });

  const reorderPinned = useMutation({
    mutationFn: ({ id, direction }: { id: string; direction: 'up' | 'down' }) =>
      scenaClient.reorderPinnedBookmark(id, direction),
    onSuccess: (res) => {
      queryClient.setQueryData(bookmarkKeys.list(), res);
    },
  });

  return { upsert, remove, togglePin, reorderPinned, checkNow, markSeen, updateWatched, setWatchedState };
}