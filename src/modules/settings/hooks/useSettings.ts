import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { ISettingsData } from '@/shared/types/scena.types';
import { settingsKeys } from './settingsKeys';

export function useSettings(enabled = true) {
  return useQuery({
    queryKey: settingsKeys.detail(),
    queryFn: () => scenaClient.getSettings(),
    enabled,
    staleTime: 60_000,
  });
}

export function useSettingsMutations() {
  const queryClient = useQueryClient();

  const updateSettings = useMutation({
    mutationFn: (patch: Partial<ISettingsData>) => scenaClient.updateSettings(patch),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: settingsKeys.all });
    },
  });

  const resetSettingsSection = useMutation({
    mutationFn: (section: string) => scenaClient.resetSettingsSection(section),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: settingsKeys.all });
    },
  });

  const refreshDomainFromTelegram = useMutation({
    mutationFn: () => scenaClient.resolveScDomain(true),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: settingsKeys.all });
    },
  });

  return { updateSettings, resetSettingsSection, refreshDomainFromTelegram };
}
