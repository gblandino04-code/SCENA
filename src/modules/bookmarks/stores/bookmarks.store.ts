import { create } from 'zustand';

export type BookmarkFilterTab = 'all' | 'live_streamers' | 'new' | 'tv' | 'upcoming_movie' | 'anime' | 'saved';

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
