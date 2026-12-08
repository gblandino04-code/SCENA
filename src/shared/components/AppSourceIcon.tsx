import { BookOpen, Film, Play, Sparkles, Trophy, Tv, Video } from 'lucide-react';

interface IAppSourceIconProps {
  source: string;
  size?: number;
  strokeWidth?: number;
  className?: string;
}

export function AppSourceIcon({
  source,
  size = 20,
  strokeWidth = 1.75,
  className,
}: IAppSourceIconProps) {
  const key = String(source || '').trim().toLowerCase();
  if (key === 'anime') return <Sparkles size={size} strokeWidth={strokeWidth} className={className} aria-hidden="true" />;
  if (key === 'sport') return <Trophy size={size} strokeWidth={strokeWidth} className={className} aria-hidden="true" />;
  if (key === 'movies_tv') return <Film size={size} strokeWidth={strokeWidth} className={className} aria-hidden="true" />;
  if (key === 'twitch') return <Tv size={size} strokeWidth={strokeWidth} className={className} aria-hidden="true" />;
  if (key === 'youtube') return <Video size={size} strokeWidth={strokeWidth} className={className} aria-hidden="true" />;
  if (key === 'manga') return <BookOpen size={size} strokeWidth={strokeWidth} className={className} aria-hidden="true" />;
  return <Play size={size} strokeWidth={strokeWidth} className={className} aria-hidden="true" />;
}
