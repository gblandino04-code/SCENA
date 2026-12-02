import { create } from 'zustand';

export type MoviesTvTab = 'catalog' | 'upcoming' | 'history';

export interface IMoviesTvUiState {
  activeTab: MoviesTvTab;
  setActiveTab: (tab: MoviesTvTab) => void;
  reset: () => void;
}

export const useMoviesTvUiStore = create<IMoviesTvUiState>()((set) => ({
  activeTab: 'catalog',
  setActiveTab: (activeTab) => set({ activeTab }),
  reset: () => set({ activeTab: 'catalog' }),
}));
