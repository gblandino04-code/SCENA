import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IStoreOverview } from '@/shared/types/scena.types';

export const storeKeys = {
  all: ['store'] as const,
  overview: () => [...storeKeys.all, 'overview'] as const,
};

export const BUILTIN_APP_ICONS: Record<string, string> = {
  youtube: './app-icons/youtube.png',
  twitch: './app-icons/twitch.png',
  sport: './app-icons/sport.png',
  anime: './app-icons/anime.png',
  movies_tv: './app-icons/movies_tv.png',
  manga: './app-icons/manga.png?v=6',
};

export function resolveModuleRoute(mod: { id: string; ui_page?: string }): string {
  const ui = mod.ui_page || mod.id;
  if (ui === 'youtube') return '/youtube';
  if (ui === 'twitch') return '/twitch';
  if (ui === 'sport') return '/sport';
  if (ui === 'anime') return '/anime';
  if (ui === 'movies_tv') return '/movies-tv';
  if (ui === 'manga') return '/manga';
  return `/app/${encodeURIComponent(mod.id)}`;
}

export function resolveModuleIcon(modId: string, installed = false): string {
  if (BUILTIN_APP_ICONS[modId]) return BUILTIN_APP_ICONS[modId];
  if (installed) return scenaClient.getStoreModuleIconUrl(modId) || './logo.png';
  return './logo.png';
}

export function useStoreOverview(enabled = true) {
  return useQuery<IStoreOverview>({
    queryKey: storeKeys.overview(),
    queryFn: () => scenaClient.getStoreOverview({ refresh: false, markSeen: false }),
    enabled,
    staleTime: 60_000,
    refetchInterval: 6 * 60 * 60 * 1000, // Controllo automatico ogni 6 ore
  });
}

export function useStoreActions() {
  const queryClient = useQueryClient();

  const applyOverview = async (overview: IStoreOverview) => {
    queryClient.setQueryData<IStoreOverview>(storeKeys.overview(), overview);
    await window.scena?.reloadElectronModules?.().catch(() => {});
  };

  const checkUpdates = useMutation({
    mutationFn: (markSeen?: boolean) => scenaClient.getStoreOverview({ refresh: true, markSeen: Boolean(markSeen) }),
    onSuccess: (ov) => queryClient.setQueryData<IStoreOverview>(storeKeys.overview(), ov),
  });

  const markSeen = useMutation({
    mutationFn: () => scenaClient.getStoreOverview({ refresh: false, markSeen: true }),
    onSuccess: (ov) => queryClient.setQueryData<IStoreOverview>(storeKeys.overview(), ov),
  });

  const installModule = useMutation({
    mutationFn: (moduleId: string) => scenaClient.installStoreModule(moduleId),
    onSuccess: (res) => applyOverview(res.overview),
  });

  const updateAll = useMutation({
    mutationFn: () => scenaClient.updateAllStoreModules(),
    onSuccess: (res) => applyOverview(res.overview),
  });

  const uninstallModule = useMutation({
    mutationFn: (moduleId: string) => scenaClient.uninstallStoreModule(moduleId),
    onSuccess: (res) => applyOverview(res.overview),
  });

  const installZip = useMutation({
    mutationFn: (vars: { zipPath: string; sigB64?: string }) =>
      scenaClient.installStoreModuleZip(vars.zipPath, vars.sigB64 || ''),
    onSuccess: (res) => applyOverview(res.overview),
  });

  return {
    checkUpdates,
    markSeen,
    installModule,
    updateAll,
    uninstallModule,
    installZip,
  };
}
