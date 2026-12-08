import { Navigate, Route, Routes } from 'react-router-dom';
import { AnimeDetailPage, AnimePage } from '@/modules/anime';
import { BookmarksPage } from '@/modules/bookmarks';
import { HomePage } from '@/modules/home';
import { MangaPage } from '@/modules/manga';
import { MoviesTvDetailPage, MoviesTvPage } from '@/modules/movies-tv';
import { PlayerPage } from '@/modules/player';
import { SettingsPage } from '@/modules/settings';
import { SportPage } from '@/modules/sport';
import { GenericModulePage, StorePage } from '@/modules/store';
import { TwitchPage } from '@/modules/twitch';
import { WatchPartyPage } from '@/modules/watch-party';
import { YouTubePage } from '@/modules/youtube';

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
      <Route path="/store" element={<StorePage />} />
      <Route path="/app/:moduleId" element={<GenericModulePage />} />
      <Route path="/youtube" element={<YouTubePage />} />
      <Route path="/twitch" element={<TwitchPage />} />
      <Route path="/sport" element={<SportPage />} />
      <Route path="/anime" element={<AnimePage />} />
      <Route path="/anime/:slug" element={<AnimeDetailPage />} />
      <Route path="/movies-tv" element={<MoviesTvPage />} />
      <Route path="/movies-tv/:idSlug" element={<MoviesTvDetailPage />} />
      <Route path="/manga" element={<MangaPage />} />
      <Route path="/bookmarks" element={<BookmarksPage />} />
      <Route path="/watch-party" element={<WatchPartyPage />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="/player" element={<PlayerPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
