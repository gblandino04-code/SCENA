// Pages
export { WatchPartyPage } from './pages/watch-party-room';

// Shared module components
export { WatchPartyBar } from './components/WatchPartyBar';

// Hooks & SSE bridge
export {
  useWatchPartyState,
  useWatchPartySseBridge,
  useWatchPartyActions,
  subscribeWatchPartyRemoteEvent,
} from './hooks/useWatchParty';
export { watchPartyKeys } from './hooks/watchPartyKeys';

// Store
export { useWatchPartyUiStore } from './stores/watchParty.store';
export type { IWatchPartyUiState } from './stores/watchParty.store';

// Module compatibility helper
export { buildWatchPartyPlayerUrl, checkWatchPartyMediaAccess } from './utils/moduleCheck';
export type { WatchPartyMediaCheck } from './utils/moduleCheck';
