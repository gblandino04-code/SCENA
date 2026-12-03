# Codice SCENA per Gemini

Cartella con i file di codice dell app (YouTube, Anime, Sport, Twitch, Film).
Non copiati: node_modules, vendor, data utente, token, build, test.

## Come incollare in Gemini

Apri la cartella _PER_GEMINI e incolla i markdown uno alla volta (Gemini ha un limite di contesto).
Ordine consigliato:

1. 01_config_e_entry.md
2. 02_frontend_src.md
3. 03_backend.md
4. 04_electron.md
5. Poi solo il modulo che vuoi modificare (05-09)

I dump 05-09 ripetono i file del modulo (frontend + adapter) per modifiche mirate.

## Dump Gemini

- 01_config_e_entry.md: 6 file, 23.2 KB
- 02_frontend_src.md: 143 file, 780.4 KB
- 03_backend.md: 17 file, 587 KB
- 04_electron.md: 5 file, 137.2 KB
- 05_modulo_youtube.md: 11 file, 142.8 KB
- 06_modulo_anime.md: 14 file, 192.8 KB
- 07_modulo_sport.md: 13 file, 101.7 KB
- 08_modulo_twitch.md: 16 file, 198.2 KB
- 09_modulo_film.md: 12 file, 34.3 KB

## File copiati (187)

- backend/__init__.py
- backend/anime_union.py
- backend/bookmarks.py
- backend/cast_manager.py
- backend/config.py
- backend/firestick_cast.py
- backend/headless_stubs.py
- backend/hls_utils.py
- backend/module_manager.py
- backend/server.py
- backend/sport_adapter.py
- backend/streaming_community.py
- backend/twitch_adapter.py
- backend/twitch_chat.py
- backend/watch_history.py
- backend/watch_party.py
- backend/wp_proto.py
- backend_entry.py
- DESIGN.md
- electron/main.js
- electron/preload.js
- electron/spike_player.html
- electron/spike_test.js
- electron/youtube_service.js
- index.html
- modules_src/anime/adapter.py
- modules_src/anime/anime_union.py
- modules_src/anime/manifest.json
- modules_src/movies_tv/adapter.py
- modules_src/movies_tv/manifest.json
- modules_src/movies_tv/streaming_community.py
- modules_src/sport/adapter.py
- modules_src/sport/logo_lookup.py
- modules_src/sport/manifest.json
- modules_src/sport/sport_adapter.py
- modules_src/twitch/adapter.py
- modules_src/twitch/manifest.json
- modules_src/twitch/twitch_adapter.py
- modules_src/twitch/twitch_chat.py
- modules_src/youtube/manifest.json
- modules_src/youtube/youtube_service.js
- package.json
- src/App.tsx
- src/main.tsx
- src/modules/anime/hooks/animeKeys.ts
- src/modules/anime/hooks/useAnime.ts
- src/modules/anime/index.ts
- src/modules/anime/pages/anime-catalog/anime-catalog.module.css
- src/modules/anime/pages/anime-catalog/anime-catalog.tsx
- src/modules/anime/pages/anime-catalog/index.ts
- src/modules/anime/pages/anime-catalog/README.md
- src/modules/anime/pages/anime-detail/anime-detail.module.css
- src/modules/anime/pages/anime-detail/anime-detail.tsx
- src/modules/anime/pages/anime-detail/index.ts
- src/modules/anime/README.md
- src/modules/bookmarks/hooks/bookmarkKeys.ts
- src/modules/bookmarks/hooks/useBookmarks.ts
- src/modules/bookmarks/index.ts
- src/modules/bookmarks/pages/bookmarks-list/bookmarks-list.module.css
- src/modules/bookmarks/pages/bookmarks-list/bookmarks-list.tsx
- src/modules/bookmarks/pages/bookmarks-list/index.ts
- src/modules/bookmarks/pages/bookmarks-list/README.md
- src/modules/bookmarks/README.md
- src/modules/bookmarks/stores/bookmarks.store.ts
- src/modules/home/index.ts
- src/modules/home/pages/home-selector/home-selector.module.css
- src/modules/home/pages/home-selector/home-selector.tsx
- src/modules/home/pages/home-selector/index.ts
- src/modules/home/pages/home-selector/README.md
- src/modules/home/README.md
- src/modules/movies-tv/hooks/moviesTvKeys.ts
- src/modules/movies-tv/hooks/useMoviesTv.ts
- src/modules/movies-tv/index.ts
- src/modules/movies-tv/pages/movies-tv-catalog/index.ts
- src/modules/movies-tv/pages/movies-tv-catalog/movies-tv-catalog.module.css
- src/modules/movies-tv/pages/movies-tv-catalog/movies-tv-catalog.tsx
- src/modules/movies-tv/pages/movies-tv-catalog/README.md
- src/modules/movies-tv/README.md
- src/modules/movies-tv/stores/moviesTv.store.ts
- src/modules/player/components/CastModal.module.css
- src/modules/player/components/CastModal.tsx
- src/modules/player/hooks/playerKeys.ts
- src/modules/player/hooks/usePlayerData.ts
- src/modules/player/index.ts
- src/modules/player/pages/player-view/index.ts
- src/modules/player/pages/player-view/player-view.module.css
- src/modules/player/pages/player-view/player-view.tsx
- src/modules/player/pages/player-view/README.md
- src/modules/player/README.md
- src/modules/player/stores/player.store.ts
- src/modules/player/utils/playerUrl.ts
- src/modules/settings/hooks/settingsKeys.ts
- src/modules/settings/hooks/useSettings.ts
- src/modules/settings/index.ts
- src/modules/settings/pages/settings-main/index.ts
- src/modules/settings/pages/settings-main/README.md
- src/modules/settings/pages/settings-main/settings-main.module.css
- src/modules/settings/pages/settings-main/settings-main.tsx
- src/modules/settings/README.md
- src/modules/settings/stores/settings.store.ts
- src/modules/sport/hooks/sportKeys.ts
- src/modules/sport/hooks/useSport.ts
- src/modules/sport/index.ts
- src/modules/sport/pages/sport-matches/index.ts
- src/modules/sport/pages/sport-matches/README.md
- src/modules/sport/pages/sport-matches/sport-matches.module.css
- src/modules/sport/pages/sport-matches/sport-matches.tsx
- src/modules/sport/README.md
- src/modules/sport/stores/sport.store.ts
- src/modules/store/hooks/useStore.ts
- src/modules/store/index.ts
- src/modules/store/pages/generic-module/generic-module.tsx
- src/modules/store/pages/store-hub/store-hub.module.css
- src/modules/store/pages/store-hub/store-hub.tsx
- src/modules/twitch/components/TwitchChatPanel.module.css
- src/modules/twitch/components/TwitchChatPanel.tsx
- src/modules/twitch/components/TwixySettingsModal.tsx
- src/modules/twitch/hooks/twitchKeys.ts
- src/modules/twitch/hooks/useTwitch.ts
- src/modules/twitch/index.ts
- src/modules/twitch/pages/twitch-live/index.ts
- src/modules/twitch/pages/twitch-live/README.md
- src/modules/twitch/pages/twitch-live/twitch-live.module.css
- src/modules/twitch/pages/twitch-live/twitch-live.tsx
- src/modules/twitch/README.md
- src/modules/twitch/stores/twitch.store.ts
- src/modules/watch-party/components/WatchPartyBar/index.ts
- src/modules/watch-party/components/WatchPartyBar/WatchPartyBar.module.css
- src/modules/watch-party/components/WatchPartyBar/WatchPartyBar.tsx
- src/modules/watch-party/hooks/useWatchParty.ts
- src/modules/watch-party/hooks/watchPartyKeys.ts
- src/modules/watch-party/index.ts
- src/modules/watch-party/pages/watch-party-room/index.ts
- src/modules/watch-party/pages/watch-party-room/README.md
- src/modules/watch-party/pages/watch-party-room/watch-party-room.module.css
- src/modules/watch-party/pages/watch-party-room/watch-party-room.tsx
- src/modules/watch-party/README.md
- src/modules/watch-party/stores/watchParty.store.ts
- src/modules/watch-party/utils/deepLink.ts
- src/modules/watch-party/utils/moduleCheck.ts
- src/modules/youtube/components/YouTubeAuthModal.tsx
- src/modules/youtube/hooks/useYouTube.ts
- src/modules/youtube/hooks/youtubeKeys.ts
- src/modules/youtube/index.ts
- src/modules/youtube/pages/youtube-feed/index.ts
- src/modules/youtube/pages/youtube-feed/README.md
- src/modules/youtube/pages/youtube-feed/youtube-feed.module.css
- src/modules/youtube/pages/youtube-feed/youtube-feed.tsx
- src/modules/youtube/README.md
- src/routes/AppRoutes.tsx
- src/shared/api-client/scenaClient.ts
- src/shared/components/AppShell/AppShell.module.css
- src/shared/components/AppShell/AppShell.tsx
- src/shared/components/AppShell/index.ts
- src/shared/components/CommandPalette/CommandPalette.module.css
- src/shared/components/CommandPalette/CommandPalette.tsx
- src/shared/components/CommandPalette/index.ts
- src/shared/components/ErrorCard/ErrorCard.module.css
- src/shared/components/ErrorCard/ErrorCard.tsx
- src/shared/components/ErrorCard/index.ts
- src/shared/components/MediaCard/index.ts
- src/shared/components/MediaCard/MediaCard.module.css
- src/shared/components/MediaCard/MediaCard.tsx
- src/shared/components/PosterCard/index.ts
- src/shared/components/PosterCard/PosterCard.module.css
- src/shared/components/PosterCard/PosterCard.tsx
- src/shared/components/SkeletonGrid/index.ts
- src/shared/components/SkeletonGrid/SkeletonGrid.module.css
- src/shared/components/SkeletonGrid/SkeletonGrid.tsx
- src/shared/components/SportMatchCard/index.ts
- src/shared/components/SportMatchCard/SportMatchCard.module.css
- src/shared/components/SportMatchCard/SportMatchCard.tsx
- src/shared/components/StartupScreen/index.ts
- src/shared/components/StartupScreen/StartupScreen.module.css
- src/shared/components/StartupScreen/StartupScreen.tsx
- src/shared/components/WatchHistorySection/index.ts
- src/shared/components/WatchHistorySection/WatchHistorySection.module.css
- src/shared/components/WatchHistorySection/WatchHistorySection.tsx
- src/shared/hooks/useWatchHistory.ts
- src/shared/store/appShell.store.ts
- src/shared/styles/global.css
- src/shared/styles/tokens.css
- src/shared/types/scena.types.ts
- src/shared/utils/format.ts
- src/vite-env.d.ts
- tsconfig.json
- vite.config.ts
