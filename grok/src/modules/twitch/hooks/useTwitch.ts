import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { twitchKeys } from './twitchKeys';

export function useTwitchAuthStatus() {
  return useQuery({
    queryKey: twitchKeys.authStatus(),
    queryFn: () => scenaClient.getTwitchAuthStatus(),
    staleTime: 60_000,
  });
}

export function useTwitchFollowed(enabled = true) {
  return useQuery({
    queryKey: twitchKeys.followed(),
    queryFn: () => scenaClient.getTwitchFollowed(),
    enabled,
    staleTime: 45_000,
  });
}

export function useTwitchFavorites(enabled = true) {
  return useQuery({
    queryKey: twitchKeys.favorites(),
    queryFn: () => scenaClient.getTwitchFavorites(),
    enabled,
    staleTime: 30_000,
  });
}

export function useTwitchCategories(query: string, enabled = true) {
  const q = query.trim();
  return useQuery({
    queryKey: twitchKeys.categories(q),
    queryFn: () => scenaClient.getTwitchCategories(q, 60),
    enabled,
    staleTime: 60_000,
  });
}

export function useTwitchHome(category: string, enabled = true) {
  return useQuery({
    queryKey: twitchKeys.home(category),
    queryFn: () => scenaClient.getTwitchHome(category, 36),
    enabled,
    staleTime: 45_000,
  });
}

export function useTwitchSearch(query: string) {
  const q = query.trim();
  return useQuery({
    queryKey: twitchKeys.search(q),
    queryFn: () => scenaClient.searchTwitch(q),
    enabled: Boolean(q),
    staleTime: 45_000,
  });
}

export function useTwitchMutations() {
  const queryClient = useQueryClient();

  const toggleFavorite = useMutation({
    mutationFn: (channel: string) => scenaClient.toggleTwitchFavorite(channel),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.favorites() });
    },
  });

  const logout = useMutation({
    mutationFn: () => scenaClient.logoutTwitch(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
      queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
    },
  });

  const loginWithToken = useMutation({
    mutationFn: (token: string) => scenaClient.loginTwitchWithToken(token),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
      queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
    },
  });

  return { toggleFavorite, logout, loginWithToken };
}
