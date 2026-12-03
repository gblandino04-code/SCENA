import { create } from 'zustand';
import type { IPlayerTarget } from '@/shared/types/scena.types';

const MINI_POS_STORAGE_KEY = 'scena_mini_player_pos_v1';

export interface IMiniPlayerPos {
  x: number;
  y: number;
}

function loadSavedMiniPos(): IMiniPlayerPos | null {
  try {
    const raw = window.localStorage.getItem(MINI_POS_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { x?: unknown; y?: unknown };
    if (typeof parsed.x === 'number' && typeof parsed.y === 'number' && Number.isFinite(parsed.x) && Number.isFinite(parsed.y)) {
      return { x: parsed.x, y: parsed.y };
    }
  } catch {
    // localStorage non disponibile
  }
  return null;
}

function saveMiniPos(pos: IMiniPlayerPos | null): void {
  try {
    if (!pos) {
      window.localStorage.removeItem(MINI_POS_STORAGE_KEY);
    } else {
      window.localStorage.setItem(MINI_POS_STORAGE_KEY, JSON.stringify(pos));
    }
  } catch {
    // ignora
  }
}

export interface IPlayerUiState {
  volume: number;
  muted: boolean;
  preferredTwitchQuality: string;
  selectedSportStreamIndex: number;
  showTwitchVodsFallback: boolean;
  activeTarget: IPlayerTarget | null;
  activePlayerUrl: string;
  miniPlayerPos: IMiniPlayerPos | null;
  setVolume: (volume: number) => void;
  setMuted: (muted: boolean) => void;
  setPreferredTwitchQuality: (q: string) => void;
  setSelectedSportStreamIndex: (idx: number) => void;
  setShowTwitchVodsFallback: (show: boolean) => void;
  setActivePlayback: (target: IPlayerTarget, playerUrl: string) => void;
  closePlayback: () => void;
  setMiniPlayerPos: (pos: IMiniPlayerPos | null) => void;
  reset: () => void;
}

const INITIAL_STATE = {
  volume: 0.9,
  muted: false,
  preferredTwitchQuality: '',
  selectedSportStreamIndex: 0,
  showTwitchVodsFallback: false,
  activeTarget: null as IPlayerTarget | null,
  activePlayerUrl: '',
  miniPlayerPos: loadSavedMiniPos(),
};

export const usePlayerUiStore = create<IPlayerUiState>()((set) => ({
  ...INITIAL_STATE,
  setVolume: (volume) => set({ volume: Math.max(0, Math.min(1, volume)) }),
  setMuted: (muted) => set({ muted }),
  setPreferredTwitchQuality: (preferredTwitchQuality) => set({ preferredTwitchQuality }),
  setSelectedSportStreamIndex: (selectedSportStreamIndex) => set({ selectedSportStreamIndex }),
  setShowTwitchVodsFallback: (showTwitchVodsFallback) => set({ showTwitchVodsFallback }),
  setActivePlayback: (activeTarget, activePlayerUrl) => set({ activeTarget, activePlayerUrl }),
  closePlayback: () => set({ activeTarget: null, activePlayerUrl: '' }),
  setMiniPlayerPos: (miniPlayerPos) => {
    saveMiniPos(miniPlayerPos);
    set({ miniPlayerPos });
  },
  reset: () =>
    set({
      ...INITIAL_STATE,
      miniPlayerPos: loadSavedMiniPos(),
    }),
}));