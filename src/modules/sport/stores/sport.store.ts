import { create } from 'zustand';

export interface ISportUiState {
  selectedSportType: number;
  italyOnly: boolean;
  userToggledScope: boolean;
  appliedDefaultFilter: 'all' | 'italy' | null;
  liveOnly: boolean;
  setSelectedSportType: (sportType: number) => void;
  setItalyOnly: (italyOnly: boolean, fromUser?: boolean) => void;
  syncDefaultFilter: (defaultFilter: 'all' | 'italy') => void;
  toggleLiveOnly: () => void;
  reset: () => void;
}

export const useSportUiStore = create<ISportUiState>()((set) => ({
  selectedSportType: 0,
  italyOnly: true,
  userToggledScope: false,
  appliedDefaultFilter: null,
  liveOnly: false,
  setSelectedSportType: (selectedSportType) => set({ selectedSportType }),
  setItalyOnly: (italyOnly, fromUser = true) =>
    set((s) => ({
      italyOnly,
      userToggledScope: fromUser ? true : s.userToggledScope,
    })),
  syncDefaultFilter: (defaultFilter) =>
    set((s) => {
      if (s.appliedDefaultFilter === defaultFilter) return s;
      const wantItaly = defaultFilter !== 'all';
      if (!s.userToggledScope || s.appliedDefaultFilter !== null) {
        return {
          italyOnly: wantItaly,
          appliedDefaultFilter: defaultFilter,
          userToggledScope: false,
        };
      }
      return { appliedDefaultFilter: defaultFilter };
    }),
  toggleLiveOnly: () => set((s) => ({ liveOnly: !s.liveOnly })),
  reset: () =>
    set({
      selectedSportType: 0,
      italyOnly: true,
      userToggledScope: false,
      appliedDefaultFilter: null,
      liveOnly: false,
    }),
}));
