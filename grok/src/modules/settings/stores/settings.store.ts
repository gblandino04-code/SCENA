import { create } from 'zustand';

export interface ISettingsUiState {
  overrideDraft: string;
  statusMessage: string;
  setOverrideDraft: (value: string) => void;
  setStatusMessage: (value: string) => void;
  reset: () => void;
}

export const useSettingsUiStore = create<ISettingsUiState>()((set) => ({
  overrideDraft: '',
  statusMessage: '',
  setOverrideDraft: (overrideDraft) => set({ overrideDraft }),
  setStatusMessage: (statusMessage) => set({ statusMessage }),
  reset: () => set({ overrideDraft: '', statusMessage: '' }),
}));
