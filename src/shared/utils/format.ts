import type { ScenaSource } from '@/shared/types/scena.types';

export function formatDuration(seconds: number | undefined | null): string {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  if (!total) return '0:00';
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

export function formatViewers(count: number | undefined | null): string {
  const n = Math.max(0, Math.floor(Number(count) || 0));
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

export function formatRelativeCheck(tsSec: number): string {
  if (!tsSec) return 'Mai controllato';
  const d = new Date(tsSec * 1000);
  return d.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
}

export function getSourceLabel(source: ScenaSource): string {
  switch (source) {
    case 'youtube':
      return 'YouTube';
    case 'twitch':
      return 'Twitch';
    case 'sport':
      return 'Sport';
    case 'anime':
      return 'Anime';
    case 'movies_tv':
      return 'Film & Serie TV';
    case 'manga':
      return 'Manga';
    default: {
      const s = String(source || '').trim();
      if (!s) return 'App';
      return s
        .split('_')
        .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ''))
        .join(' ');
    }
  }
}

export function getSectionPathByLocation(pathname: string, search = ''): string {
  if (pathname.startsWith('/player')) {
    const params = new URLSearchParams(search || '');
    const src = (params.get('source') || '').toLowerCase();
    if (src === 'youtube') return '/youtube';
    if (src === 'twitch') return '/twitch';
    if (src === 'sport') return '/sport';
    if (src === 'anime') return '/anime';
    if (src === 'movies_tv') return '/movies-tv';
    if (src) return `/app/${encodeURIComponent(src)}`;
    return '/';
  }
  if (pathname.startsWith('/store')) return '/store';
  if (pathname.startsWith('/app/')) return pathname;
  if (pathname.startsWith('/youtube')) return '/youtube';
  if (pathname.startsWith('/twitch')) return '/twitch';
  if (pathname.startsWith('/sport')) return '/sport';
  if (pathname.startsWith('/anime')) return '/anime';
  if (pathname.startsWith('/movies-tv')) return '/movies-tv';
  if (pathname.startsWith('/manga')) return '/manga';
  if (pathname.startsWith('/bookmarks')) return '/bookmarks';
  if (pathname.startsWith('/watch-party')) return '/watch-party';
  if (pathname.startsWith('/settings')) return '/settings';
  return '/';
}

export function getSectionLabelByPath(pathname: string, search = ''): string {
  const sec = getSectionPathByLocation(pathname, search);
  if (sec === '/store') return 'Store';
  if (sec.startsWith('/app/')) return decodeURIComponent(sec.slice(5));
  if (sec === '/youtube') return 'YouTube';
  if (sec === '/twitch') return 'Twitch';
  if (sec === '/sport') return 'Sport';
  if (sec === '/anime') return 'Anime';
  if (sec === '/movies-tv') return 'Film & Serie TV';
  if (sec === '/manga') return 'Manga';
  if (sec === '/bookmarks') return 'Bookmark';
  if (sec === '/watch-party') return 'WatchParty';
  if (sec === '/settings') return 'Impostazioni';
  if (pathname.startsWith('/player')) return 'Player';
  return 'Home';
}

export function getSearchPlaceholderByPath(pathname: string, search = ''): string {
  const sec = getSectionPathByLocation(pathname, search);
  if (sec === '/youtube') return 'Cerca su YouTube…';
  if (sec === '/twitch') return 'Cerca canali live su Twitch…';
  if (sec === '/sport') return 'Filtra squadre, leghe o eventi…';
  if (sec === '/anime') return 'Cerca anime su AnimeUnion…';
  if (sec === '/movies-tv') return 'Cerca film e serie TV…';
  if (sec === '/manga') return 'Scegli un sito manga o apri la tua libreria…';
  if (sec === '/bookmarks') return 'Filtra nei tuoi Bookmark…';
  return 'Cerca in SCENA (apre YouTube)…';
}
