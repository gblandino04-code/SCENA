import { create } from 'zustand';

export interface ISportUiState {
  selectedSportType: number;
  italyOnly: boolean;
  liveOnly: boolean;
  setSelectedSportType: (sportType: number) => void;
  setItalyOnly: (italyOnly: boolean) => void;
  toggleLiveOnly: () => void;
  reset: () => void;
}

export const useSportUiStore = create<ISportUiState>()((set) => ({
  selectedSportType: 0,
  italyOnly: true,
  liveOnly: false,
  setSelectedSportType: (selectedSportType) => set({ selectedSportType }),
  setItalyOnly: (italyOnly) => set({ italyOnly }),
  toggleLiveOnly: () => set((s) => ({ liveOnly: !s.liveOnly })),
  reset: () => set({ selectedSportType: 0, italyOnly: true, liveOnly: false }),
}));
