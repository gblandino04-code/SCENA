import { create } from 'zustand';

export interface IPlayerUiState {
  volume: number;
  muted: boolean;
  preferredTwitchQuality: string;
  selectedSportStreamIndex: number;
  showTwitchVodsFallback: boolean;
  setVolume: (volume: number) => void;
  setMuted: (muted: boolean) => void;
  setPreferredTwitchQuality: (q: string) => void;
  setSelectedSportStreamIndex: (idx: number) => void;
  setShowTwitchVodsFallback: (show: boolean) => void;
  reset: () => void;
}

const INITIAL_STATE = {
  volume: 0.9,
  muted: false,
  preferredTwitchQuality: '',
  selectedSportStreamIndex: 0,
  showTwitchVodsFallback: false,
};

export const usePlayerUiStore = create<IPlayerUiState>()((set) => ({
  ...INITIAL_STATE,
  setVolume: (volume) => set({ volume: Math.max(0, Math.min(1, volume)) }),
  setMuted: (muted) => set({ muted }),
  setPreferredTwitchQuality: (preferredTwitchQuality) => set({ preferredTwitchQuality }),
  setSelectedSportStreamIndex: (selectedSportStreamIndex) => set({ selectedSportStreamIndex }),
  setShowTwitchVodsFallback: (showTwitchVodsFallback) => set({ showTwitchVodsFallback }),
  reset: () => set({ ...INITIAL_STATE }),
}));
