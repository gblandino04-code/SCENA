import { type FormEvent, useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  Bookmark, Check, ChevronDown, ChevronRight, Clock, Copy, Download, EyeOff, ListVideo, Music, Play, Plus, Trash2, User,
} from 'lucide-react';
import type { IYouTubePlaylist, IYouTubeVideo } from '@/shared/types/scena.types';
import styles from './YouTubeVideoContextMenu.module.css';

export interface IYouTubeVideoContextMenuProps {
  video: IYouTubeVideo;
  x: number;
  y: number;
  playlists: IYouTubePlaylist[];
  isBookmarked: boolean;
  playlistContextId?: string;
  isHistoryList?: boolean;
  onClose: () => void;
  onWatchNow: (video: IYouTubeVideo) => void;
  onToggleWatchLater: (video: IYouTubeVideo) => void;
  onTogglePlaylistVideo: (playlistId: string, video: IYouTubeVideo) => void;
  onCreatePlaylistAndAdd: (name: string, video: IYouTubeVideo) => Promise<void> | void;
  onToggleBookmark: (video: IYouTubeVideo) => void;
  onOpenChannel: (channelTarget: string) => void;
  onCopyLink: (video: IYouTubeVideo) => void;
  onDownload: (video: IYouTubeVideo, format: 'mp4' | 'mp3') => void;
  onHideChannel?: (channelKey: string, channelName: string) => void;
  onRemoveFromHistory?: (video: IYouTubeVideo) => void;
}

export function YouTubeVideoContextMenu({
  video, x, y, playlists, isBookmarked, playlistContextId, isHistoryList, onClose,
  onWatchNow, onToggleWatchLater, onTogglePlaylistVideo, onCreatePlaylistAndAdd,
  onToggleBookmark, onOpenChannel, onCopyLink, onDownload, onHideChannel, onRemoveFromHistory,
}: IYouTubeVideoContextMenuProps) {
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [pos, setPos] = useState({ left: x, top: y });
  const [showPlaylists, setShowPlaylists] = useState(false);
  const [newPlName, setNewPlName] = useState('');

  const watchLaterPl =
    playlists.find((p) => p.id === 'watch-later' || p.name.toLowerCase().includes('guarda più tardi')) || playlists[0];
  const inWatchLater = Boolean(watchLaterPl?.videos.some((v) => v.id === video.id));
  const channelTarget = video.author_id || video.author || '';

  useLayoutEffect(() => {
    const el = menuRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const pad = 10;
    setPos({
      left: Math.max(pad, Math.min(x, window.innerWidth - rect.width - pad)),
      top: Math.max(pad, Math.min(y, window.innerHeight - rect.height - pad)),
    });
  }, [x, y, showPlaylists]);

  useEffect(() => {
    const onDown = (ev: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(ev.target as Node)) onClose();
    };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') { ev.preventDefault(); onClose(); }
      else if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
        const el = menuRef.current;
        if (!el) return;
        const focusables = Array.from(el.querySelectorAll<HTMLButtonElement>('button[role="menuitem"]'));
        if (focusables.length === 0) return;
        const idx = focusables.indexOf(document.activeElement as HTMLButtonElement);
        const dir = ev.key === 'ArrowDown' ? 1 : -1;
        ev.preventDefault();
        focusables[(idx + dir + focusables.length) % focusables.length]?.focus();
      }
    };
    const onScroll = () => onClose();
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', onScroll);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', onScroll);
    };
  }, [onClose]);

  const handleCreatePlaylist = async (e: FormEvent) => {
    e.preventDefault();
    const clean = newPlName.trim();
    if (!clean) return;
    setNewPlName('');
    await onCreatePlaylistAndAdd(clean, video);
    onClose();
  };

  return (
    <div ref={menuRef} className={styles.menu} style={{ left: pos.left, top: pos.top }} role="menu" aria-label={`Azioni per ${video.title}`} onContextMenu={(e) => e.preventDefault()}>
      <div className={styles.header}>
        <span className={styles.headerTitle} title={video.title}>{video.title}</span>
        {video.author ? <span className={styles.headerAuthor}>{video.author}</span> : null}
      </div>
      <button type="button" role="menuitem" className={styles.item} onClick={() => { onWatchNow(video); onClose(); }}>
        <Play size={14} /><span>Guarda ora</span>
      </button>
      {watchLaterPl ? (
        <button type="button" role="menuitem" className={styles.item} onClick={() => { onToggleWatchLater(video); onClose(); }}>
          <Clock size={14} /><span>{inWatchLater ? 'Rimuovi da Guarda più tardi' : 'Aggiungi a Guarda più tardi'}</span>
        </button>
      ) : null}
      <button type="button" role="menuitem" className={styles.item} aria-expanded={showPlaylists} onClick={() => setShowPlaylists((v) => !v)}>
        <ListVideo size={14} /><span>Aggiungi a playlist</span>
        <span className={styles.itemRight}>{showPlaylists ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</span>
      </button>
      {showPlaylists ? (
        <div className={styles.submenuWrap}>
          {playlists.map((pl) => {
            const exists = pl.videos.some((v) => v.id === video.id);
            return (
              <button key={pl.id} type="button" role="menuitem" className={styles.item} onClick={() => { onTogglePlaylistVideo(pl.id, video); onClose(); }}>
                {exists ? <Check size={13} /> : <Plus size={13} />}
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{pl.name}</span>
              </button>
            );
          })}
          <form className={styles.playlistCreateForm} onSubmit={(e) => void handleCreatePlaylist(e)}>
            <input type="text" className={styles.playlistInput} value={newPlName} onChange={(e) => setNewPlName(e.target.value)} placeholder="Nuova playlist…" maxLength={64} />
            <button type="submit" className="sc-btn-primary" style={{ height: 28, padding: '0 8px', fontSize: 11.5 }} disabled={!newPlName.trim()}>Crea</button>
          </form>
        </div>
      ) : null}
      <button type="button" role="menuitem" className={styles.item} onClick={() => { onToggleBookmark(video); onClose(); }}>
        <Bookmark size={14} fill={isBookmarked ? 'currentColor' : 'none'} /><span>{isBookmarked ? 'Rimuovi dai Bookmark' : 'Salva nei Bookmark'}</span>
      </button>
      {channelTarget ? (
        <button type="button" role="menuitem" className={styles.item} onClick={() => { onOpenChannel(channelTarget); onClose(); }}>
          <User size={14} /><span>Vai al canale</span>
        </button>
      ) : null}
      <div className={styles.divider} role="separator" />
      <button type="button" role="menuitem" className={styles.item} onClick={() => { onCopyLink(video); onClose(); }}>
        <Copy size={14} /><span>Copia link YouTube</span>
      </button>
      {!video.is_live ? (
        <>
          <button type="button" role="menuitem" className={styles.item} onClick={() => { onDownload(video, 'mp4'); onClose(); }}>
            <Download size={14} /><span>Scarica MP4</span>
          </button>
          <button type="button" role="menuitem" className={styles.item} onClick={() => { onDownload(video, 'mp3'); onClose(); }}>
            <Music size={14} /><span>Scarica MP3</span>
          </button>
        </>
      ) : null}
      {playlistContextId ? (
        <>
          <div className={styles.divider} role="separator" />
          <button type="button" role="menuitem" className={`${styles.item} ${styles.itemDanger}`} onClick={() => { onTogglePlaylistVideo(playlistContextId, video); onClose(); }}>
            <Trash2 size={14} /><span>Rimuovi da questa playlist</span>
          </button>
        </>
      ) : null}
      {isHistoryList && onRemoveFromHistory ? (
        <>
          <div className={styles.divider} role="separator" />
          <button type="button" role="menuitem" className={`${styles.item} ${styles.itemDanger}`} onClick={() => { onRemoveFromHistory(video); onClose(); }}>
            <Trash2 size={14} /><span>Rimuovi dalla cronologia</span>
          </button>
        </>
      ) : null}
      {onHideChannel && channelTarget ? (
        <>
          <div className={styles.divider} role="separator" />
          <button type="button" role="menuitem" className={styles.item} onClick={() => { onHideChannel(channelTarget.toLowerCase(), video.author || channelTarget); onClose(); }}>
            <EyeOff size={14} /><span>Non mostrare questo canale</span>
          </button>
        </>
      ) : null}
    </div>
  );
}
