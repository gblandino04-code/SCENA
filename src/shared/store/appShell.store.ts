import { create } from 'zustand';
import type { PlayerExitBehavior, ScenaTheme } from '@/shared/types/scena.types';

export interface IAppShellUiState {
  theme: ScenaTheme;
  playerExitBehavior: PlayerExitBehavior;
  sidebarExpanded: boolean;
  searchInput: string;
  committedSearch: string;
  backendReady: boolean;
  startupMessage: string;
  startupProgress: number;
  backendError: string | null;
  setTheme: (theme: ScenaTheme) => void;
  setPlayerExitBehavior: (behavior: PlayerExitBehavior) => void;
  toggleSidebar: () => void;
  setSidebarExpanded: (expanded: boolean) => void;
  setSearchInput: (value: string) => void;
  commitSearch: (value: string) => void;
  clearSearch: () => void;
  setStartupProgress: (message: string, progress: number) => void;
  setBackendReady: () => void;
  setBackendError: (error: string | null) => void;
  reset: () => void;
}

const INITIAL_STATE = {
  theme: 'dark' as ScenaTheme,
  playerExitBehavior: 'mini_player' as PlayerExitBehavior,
  sidebarExpanded: typeof window !== 'undefined' ? window.innerWidth >= 768 : true,
  searchInput: '',
  committedSearch: '',
  backendReady: false,
  startupMessage: 'Inizializzazione SCENA…',
  startupProgress: 12,
  backendError: null as string | null,
};

export function applyThemeToDocument(theme: ScenaTheme): void {
  const root = document.documentElement;
  root.classList.remove('dark', 'black', 'light');
  root.classList.add(theme);
  window.scena?.setNativeTheme(theme).catch(() => { });
}

export const useAppShellStore = create<IAppShellUiState>()((set) => ({
  ...INITIAL_STATE,
  setTheme: (theme) => {
    applyThemeToDocument(theme);
    set({ theme });
  },
  setPlayerExitBehavior: (playerExitBehavior) => set({ playerExitBehavior }),
  toggleSidebar: () => set((s) => ({ sidebarExpanded: !s.sidebarExpanded })),
  setSidebarExpanded: (sidebarExpanded) => set({ sidebarExpanded }),
  setSearchInput: (searchInput) => set({ searchInput }),
  commitSearch: (value) => set({ searchInput: value, committedSearch: value.trim() }),
  clearSearch: () => set({ searchInput: '', committedSearch: '' }),
  setStartupProgress: (startupMessage, startupProgress) => set({ startupMessage, startupProgress }),
  setBackendReady: () => set({ backendReady: true, backendError: null, startupProgress: 100 }),
  setBackendError: (backendError) => set({ backendError }),
  reset: () => set({ ...INITIAL_STATE }),
}));