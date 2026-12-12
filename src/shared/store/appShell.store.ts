import { create } from 'zustand';
import type { PlayerExitBehavior, ScenaTheme } from '@/shared/types/scena.types';

const SIDEBAR_STORAGE_KEY = 'scena_sidebar_expanded_v1';

function readInitialSidebarExpanded(): boolean {
  if (typeof window === 'undefined') return true;
  if (window.scena) {
    try {
      const saved = window.localStorage.getItem(SIDEBAR_STORAGE_KEY);
      if (saved === '0' || saved === 'false') return false;
      if (saved === '1' || saved === 'true') return true;
    } catch {
      // ignora errori storage
    }
    return window.innerWidth > 900;
  }
  return window.innerWidth >= 768;
}

function persistSidebarExpanded(expanded: boolean): void {
  if (typeof window === 'undefined' || !window.scena) return;
  try {
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, expanded ? '1' : '0');
  } catch {
    // ignora errori storage
  }
}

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
  sidebarExpanded: readInitialSidebarExpanded(),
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
  toggleSidebar: () =>
    set((s) => {
      const next = !s.sidebarExpanded;
      persistSidebarExpanded(next);
      return { sidebarExpanded: next };
    }),
  setSidebarExpanded: (sidebarExpanded) => {
    persistSidebarExpanded(sidebarExpanded);
    set({ sidebarExpanded });
  },
  setSearchInput: (searchInput) => set({ searchInput }),
  commitSearch: (value) => set({ searchInput: value, committedSearch: value.trim() }),
  clearSearch: () => set({ searchInput: '', committedSearch: '' }),
  setStartupProgress: (startupMessage, startupProgress) => set({ startupMessage, startupProgress }),
  setBackendReady: () => set({ backendReady: true, backendError: null, startupProgress: 100 }),
  setBackendError: (backendError) => set({ backendError }),
  reset: () => set({ ...INITIAL_STATE }),
}));
