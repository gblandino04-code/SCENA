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

// Module compatibility & deep-link helpers
export { buildWatchPartyPlayerUrl, checkWatchPartyMediaAccess } from './utils/moduleCheck';
export type { WatchPartyMediaCheck } from './utils/moduleCheck';
export {
  buildWatchPartyShareLink,
  isValidScenaInviteToken,
  parseWatchPartyDeepLink,
  sanitizePlainNick,
} from './utils/deepLink';
export type { ParsedWatchPartyDeepLink } from './utils/deepLink';
