import { create } from 'zustand';

export type BookmarkFilterTab =
  | 'all'
  | 'anime'
  | 'movies'
  | 'tv'
  | 'sport'
  | 'twitch'
  | 'youtube'
  | 'manga'
  | 'watched';

export interface IBookmarksUiState {
  activeTab: BookmarkFilterTab;
  setActiveTab: (tab: BookmarkFilterTab) => void;
  reset: () => void;
}

export const useBookmarksUiStore = create<IBookmarksUiState>()((set) => ({
  activeTab: 'all',
  setActiveTab: (activeTab) => set({ activeTab }),
  reset: () => set({ activeTab: 'all' }),
}));
