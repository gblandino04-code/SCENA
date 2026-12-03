import { create } from 'zustand';

export interface IWatchPartyUiState {
  nicknameDraft: string;
  inviteDraft: string;
  copiedInvite: boolean;
  syncStatusText: string;
  setNicknameDraft: (val: string) => void;
  setInviteDraft: (val: string) => void;
  setCopiedInvite: (val: boolean) => void;
  setSyncStatusText: (val: string) => void;
  reset: () => void;
}

const INITIAL_STATE = {
  nicknameDraft: 'Utente',
  inviteDraft: '',
  copiedInvite: false,
  syncStatusText: 'In sync',
};

export const useWatchPartyUiStore = create<IWatchPartyUiState>()((set) => ({
  ...INITIAL_STATE,
  setNicknameDraft: (nicknameDraft) => set({ nicknameDraft }),
  setInviteDraft: (inviteDraft) => set({ inviteDraft }),
  setCopiedInvite: (copiedInvite) => set({ copiedInvite }),
  setSyncStatusText: (syncStatusText) => set({ syncStatusText }),
  reset: () => set({ ...INITIAL_STATE }),
}));
