import { create } from 'zustand';

export type TwitchPrimaryTab = 'followed' | 'favorites' | 'categories' | 'saved_vods' | 'history';
export type TwitchStatusFilter = 'all' | 'live';
export type TwitchSortBy = 'viewers' | 'name';

export interface ITwitchUiState {
  primaryTab: TwitchPrimaryTab;
  selectedCategory: string;
  categorySearch: string;
  statusFilter: TwitchStatusFilter;
  sortBy: TwitchSortBy;
  setPrimaryTab: (tab: TwitchPrimaryTab) => void;
  setSelectedCategory: (cat: string) => void;
  setCategorySearch: (q: string) => void;
  setStatusFilter: (f: TwitchStatusFilter) => void;
  setSortBy: (s: TwitchSortBy) => void;
  reset: () => void;
}

export const useTwitchUiStore = create<ITwitchUiState>()((set) => ({
  primaryTab: 'followed',
  selectedCategory: '',
  categorySearch: '',
  statusFilter: 'all',
  sortBy: 'viewers',
  setPrimaryTab: (primaryTab) => set({ primaryTab, selectedCategory: '' }),
  setSelectedCategory: (selectedCategory) => set({ selectedCategory }),
  setCategorySearch: (categorySearch) => set({ categorySearch }),
  setStatusFilter: (statusFilter) => set({ statusFilter }),
  setSortBy: (sortBy) => set({ sortBy }),
  reset: () =>
    set({
      primaryTab: 'followed',
      selectedCategory: '',
      categorySearch: '',
      statusFilter: 'all',
      sortBy: 'viewers',
    }),
}));
