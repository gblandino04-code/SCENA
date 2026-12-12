import { type FormEvent, useEffect, useMemo, useState } from 'react';
import {
  ArrowLeft,
  Bell,
  BellOff,
  Clock,
  Download,
  Film,
  Flame,
  FolderOpen,
  Home,
  KeyRound,
  ListVideo,
  LogOut,
  MessageSquare,
  Plus,
  Radio,
  RefreshCw,
  Search,
  Settings,
  Trash2,
  Tv,
  Users,
  Video,
} from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { useWatchHistory, useWatchHistoryMutations } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import { formatDuration } from '@/shared/utils/format';
import type {
  IYouTubeChannelSummary,
  IYouTubeDownloadProgress,
  IYouTubePost,
  IYouTubeVideo,
  YouTubeContentTab,
  YouTubeSidebarSection,
} from '@/shared/types/scena.types';
import {
  useYouTubeChannel,
  useYouTubeChannelSearch,
  useYouTubeFeed,
  useYouTubeMutations,
  useYouTubeRecommendedHome,
  useYouTubeState,
  useYouTubeSubscriptionsFeed,
} from '../../hooks/useYouTube';
import { YouTubeAuthModal } from '../../components/YouTubeAuthModal';
import { YouTubeVideoContextMenu } from '../../components/YouTubeVideoContextMenu';
import styles from './youtube-feed.module.css';

const TOP_TABS: Array<{ id: YouTubeContentTab; label: string; icon: typeof Video }> = [
  { id: 'videos', label: 'Video', icon: Video },
  { id: 'shorts', label: 'Video brevi', icon: Film },
  { id: 'live', label: 'Dal vivo', icon: Radio },
  { id: 'posts', label: 'Post', icon: MessageSquare },
];

type SubsViewMode = 'channels' | 'feed';

export function YouTubePage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const [section, setSection] = useState<YouTubeSidebarSection>('home');
  const [subsViewMode, setSubsViewMode] = useState<SubsViewMode>('feed');
  const [contentTab, setContentTab] = useState<YouTubeContentTab>('videos');
  const [activeChannelId, setActiveChannelId] = useState('');
  const [showFullChannelDesc, setShowFullChannelDesc] = useState(false);
  const [channelQueryInput, setChannelQueryInput] = useState('');
  const [channelSearchCommitted, setChannelSearchCommitted] = useState('');
  const [selectedPlaylistId, setSelectedPlaylistId] = useState('');
  const [newPlaylistName, setNewPlaylistName] = useState('');
  const [playlistFeedback, setPlaylistFeedback] = useState('');
  const [historyFilter, setHistoryFilter] = useState('');
  const [importNotice, setImportNotice] = useState('');
  const [syncNotice, setSyncNotice] = useState('');
  const [ytAuthModalOpen, setYtAuthModalOpen] = useState(false);
  const [ctxMenu, setCtxMenu] = useState<{ video: IYouTubeVideo; x: number; y: number; playlistContextId?: string; isHistoryList?: boolean } | null>(null);
  const [actionToast, setActionToast] = useState('');
  const [dlToast, setDlToast] = useState<IYouTubeDownloadProgress | null>(null);
  const [hiddenChannels, setHiddenChannels] = useState<Array<{ key: string; name: string }>>(() => {
    try {
      const raw = window.localStorage.getItem('scena_yt_hidden_channels_v1');
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed : [];
    } catch { return []; }
  });
  const hiddenChannelKeys = useMemo(() => new Set(hiddenChannels.map((c) => c.key.toLowerCase())), [hiddenChannels]);
  const showQuickToast = (msg: string) => {
    setActionToast(msg);
    window.setTimeout(() => setActionToast((cur) => (cur === msg ? '' : cur)), 3200);
  };
  const handleHideChannel = (channelKey: string, channelName: string) => {
    const k = channelKey.trim().toLowerCase();
    if (!k) return;
    setHiddenChannels((prev) => {
      if (prev.some((x) => x.key === k)) return prev;
      const next = [...prev, { key: k, name: channelName || k }];
      try { window.localStorage.setItem('scena_yt_hidden_channels_v1', JSON.stringify(next)); } catch { }
      return next;
    });
    showQuickToast(`Canale "${channelName}" nascosto localmente.`);
  };
  const handleUnhideChannel = (channelKey: string) => {
    setHiddenChannels((prev) => {
      const next = prev.filter((x) => x.key !== channelKey);
      try { window.localStorage.setItem('scena_yt_hidden_channels_v1', JSON.stringify(next)); } catch { }
      return next;
    });
  };
  const handleCopyVideoLink = async (video: IYouTubeVideo) => {
    const url = video.is_short ? `https://www.youtube.com/shorts/${video.id}` : `https://www.youtube.com/watch?v=${video.id}`;
    try {
      if (window.scena?.copyText) await window.scena.copyText(url);
      else await navigator.clipboard.writeText(url);
      showQuickToast('Link YouTube copiato negli appunti.');
    } catch { showQuickToast('Impossibile copiare il link.'); }
  };
  useEffect(() => {
    const off = window.scena?.youtube?.onDownloadProgress?.((prog) => {
      setDlToast(prog);
    });
    return () => {
      off?.();
    };
  }, []);

  const handleQuickDownload = async (video: IYouTubeVideo, format: 'mp4' | 'mp3') => {
    if (!window.scena?.youtube?.startDownload) {
      showQuickToast('Download non disponibile.');
      return;
    }
    setDlToast({
      downloadId: '',
      videoId: video.id,
      format,
      status: 'downloading',
      progress: 1,
      message: `Preparazione download ${format.toUpperCase()}…`,
    });
    const res = await window.scena.youtube.startDownload({
      videoId: video.id,
      title: video.title,
      format,
      quality: '1080p',
    });
    if (!res.ok) {
      if (res.canceled) {
        setDlToast(null);
      } else {
        setDlToast({
          downloadId: '',
          videoId: video.id,
          format,
          status: 'error',
          progress: 0,
          message: res.message || 'Errore avvio download.',
        });
      }
    }
  };

  useEffect(() => {
    const chParam = (searchParams.get('channel') || '').trim();
    if (chParam) {
      setActiveChannelId(chParam);
      setContentTab('videos');
      setShowFullChannelDesc(false);
    }
  }, [searchParams]);

  useEffect(() => {
    if (committedSearch) {
      setActiveChannelId('');
    }
  }, [committedSearch]);

  const stateQuery = useYouTubeState();
  const ytState = stateQuery.data;
  const subscriptions = ytState?.subscriptions || [];
  const playlists = ytState?.playlists || [];
  const history = ytState?.history || [];
  const ytSettings = ytState?.settings;
  const ytAuth = ytState?.auth;
  const isYtAuthenticated = Boolean(ytAuth?.authenticated);

  const isGlobalSearching = Boolean(committedSearch);
  const hasSubs = subscriptions.length > 0;

  const visibleTopTabs = useMemo(
    () =>
      TOP_TABS.filter((t) => {
        if (t.id === 'shorts' && ytSettings?.hideShorts) return false;
        if (t.id === 'live' && ytSettings?.hideLive) return false;
        if (t.id === 'posts' && ytSettings?.hidePosts) return false;
        return true;
      }),
    [ytSettings?.hideShorts, ytSettings?.hideLive, ytSettings?.hidePosts]
  );

  const recommendedHomeQuery = useYouTubeRecommendedHome(
    contentTab,
    !isGlobalSearching && !activeChannelId && section === 'home' && !stateQuery.isLoading,
    ytSettings?.region || 'IT',
    isYtAuthenticated ? `auth:${ytAuth?.account_handle || ytAuth?.account_name || 'user'}` : 'anon'
  );
  const homeError = recommendedHomeQuery.error as (Error & { authRequired?: boolean; code?: string }) | null;
  const homeAuthRequired = Boolean(homeError && (homeError.authRequired || homeError.code === 'YOUTUBE_AUTH_EXPIRED'));
  const homeFeedEmpty = recommendedHomeQuery.data?.pages?.[0]?.feed_state === 'empty';
  const [ytAuthReason, setYtAuthReason] = useState<string | undefined>(undefined);
  const homeOrSearchQuery = useYouTubeFeed(
    committedSearch,
    contentTab,
    isGlobalSearching || (!activeChannelId && section === 'trending'),
    ytSettings?.region || 'IT'
  );
  const subsFeedQuery = useYouTubeSubscriptionsFeed(
    contentTab,
    hasSubs || isYtAuthenticated,
    !isGlobalSearching && !activeChannelId && section === 'subscriptions' && subsViewMode === 'feed'
  );
  const channelQuery = useYouTubeChannel(activeChannelId, contentTab, Boolean(activeChannelId));
  const channelSearchQuery = useYouTubeChannelSearch(
    channelSearchCommitted,
    !activeChannelId && section === 'subscriptions' && Boolean(channelSearchCommitted)
  );

  const {
    toggleSubscription,
    syncAccountSubscriptions,
    createPlaylist,
    deletePlaylist,
    togglePlaylistVideo,
    clearHistory,
    updateSettings,
    logoutYouTube,
    importFreeTube,
  } = useYouTubeMutations();

  const { data: bookmarksData } = useBookmarks();
  const { upsert, remove } = useBookmarkMutations();
  const { data: ytBackendHistory } = useWatchHistory('youtube');
  const { remove: removeBackendHistory, clear: clearBackendHistory } = useWatchHistoryMutations();
  const ytProgressById = useMemo(() => {
    const map = new Map<string, { progress_sec: number; duration_sec: number }>();
    for (const item of ytBackendHistory?.items || []) {
      if (item.media_id) {
        map.set(item.media_id, {
          progress_sec: Number(item.progress_sec || 0),
          duration_sec: Number(item.duration_sec || 0),
        });
      }
    }
    return map;
  }, [ytBackendHistory?.items]);
  const savedBookmarkIds = new Set((bookmarksData?.items || []).map((b) => b.id));
  const subscribedIds = useMemo(() => new Set(subscriptions.map((s) => s.id)), [subscriptions]);

  const activePlaylist = useMemo(
    () => playlists.find((p) => p.id === selectedPlaylistId) || playlists[0] || null,
    [playlists, selectedPlaylistId]
  );

  const handleOpenVideo = (video: IYouTubeVideo, fromHistory = false) => {
    const saved = ytProgressById.get(video.id);
    const savedSec = saved?.progress_sec || video.progress_sec || 0;
    navigate(
      buildPlayerUrl({
        source: 'youtube',
        mediaId: video.id,
        title: video.title,
        subtitle: video.author,
        coverUrl: video.thumbnail_url,
        startPosSec: fromHistory && savedSec > 5 ? savedSec : undefined,
      })
    );
  };

  const handleToggleBookmark = (video: IYouTubeVideo) => {
    const id = `youtube:${video.id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'youtube',
        media_id: video.id,
        title: video.title,
        aspect: '16:9',
        cover_url: video.thumbnail_url,
        category: 'saved',
      });
    }
  };

  const openChannelView = (channelIdOrName: string) => {
    const target = String(channelIdOrName || '').trim();
    if (!target) return;
    setActiveChannelId(target);
    setContentTab('videos');
    setShowFullChannelDesc(false);
    if (searchParams.has('channel')) {
      const next = new URLSearchParams(searchParams);
      next.delete('channel');
      setSearchParams(next, { replace: true });
    }
  };

  const closeChannelView = () => {
    setActiveChannelId('');
    setShowFullChannelDesc(false);
    if (searchParams.has('channel')) {
      const next = new URLSearchParams(searchParams);
      next.delete('channel');
      setSearchParams(next, { replace: true });
    }
  };

  const handleImportFreeTube = () => {
    setImportNotice('');
    importFreeTube.mutate(undefined, {
      onSuccess: (res) => {
        setImportNotice(
          `Importati da FreeTube: ${res.imported.subscriptions} iscrizioni, ${res.imported.playlists} playlist, ${res.imported.history} elementi cronologia.`
        );
      },
      onError: (err) => {
        setImportNotice(err instanceof Error ? err.message : 'Impossibile importare da FreeTube.');
      },
    });
  };

  const handleSyncYouTubeSubs = () => {
    setSyncNotice('');
    syncAccountSubscriptions.mutate(undefined, {
      onSuccess: (res) => {
        setSyncNotice(`Sincronizzati ${res.synced} canali dal tuo account YouTube.`);
      },
      onError: (err) => {
        setSyncNotice(err instanceof Error ? err.message : 'Errore sincronizzazione iscrizioni YouTube.');
      },
    });
  };

  const handleCreatePlaylist = (e: FormEvent) => {
    e.preventDefault();
    const nm = newPlaylistName.trim();
    setPlaylistFeedback('');
    if (!nm) {
      setPlaylistFeedback('Scrivi prima il nome della playlist.');
      return;
    }
    createPlaylist.mutate(nm, {
      onSuccess: (res) => {
        setNewPlaylistName('');
        if (res.playlist?.id) {
          setSelectedPlaylistId(res.playlist.id);
        }
        setPlaylistFeedback(`Playlist «${res.playlist?.name || nm}» creata.`);
      },
      onError: (err) => {
        setPlaylistFeedback(
          err instanceof Error ? err.message : 'Impossibile creare la playlist.'
        );
      },
    });
  };

  const renderPostsList = (posts: IYouTubePost[]) => {
    if (posts.length === 0) {
      return (
        <ErrorCard
          variant="empty"
          title="Nessun post della community trovato"
          detail="I post vengono caricati dai canali a cui sei iscritto o dal canale aperto."
          primaryLabel="Vai alle Iscrizioni"
          onPrimary={() => {
            closeChannelView();
            setSection('subscriptions');
          }}
        />
      );
    }
    return (
      <div className={styles.postsList}>
        {posts.map((p) => (
          <article key={p.id} className={`ft-card ${styles.postCard}`}>
            <div className={styles.postHeader}>
              {p.avatar_url ? <img className={styles.postAvatar} src={p.avatar_url} alt={p.author} /> : null}
              <div>
                <button
                  type="button"
                  className={styles.channelNameBtn}
                  onClick={() => openChannelView(p.author_id || p.author)}
                >
                  {p.author}
                </button>
                <p className={styles.dim}>
                  {p.published_text}
                  {p.likes_text ? ` · 👍 ${p.likes_text}` : ''}
                </p>
              </div>
            </div>
            {p.text ? <p className={styles.postText}>{p.text}</p> : null}
            {p.image_url ? <img className={styles.postImg} src={p.image_url} alt="" loading="lazy" /> : null}
          </article>
        ))}
      </div>
    );
  };

  const renderVideoGrid = (videos: IYouTubeVideo[], playlistContextId?: string, isHistoryList = false) => {
    const targetPl = activePlaylist || playlists[0];
    const shouldFilterHidden = !activeChannelId && !playlistContextId && !isHistoryList;
    const visibleVideos = shouldFilterHidden && hiddenChannelKeys.size > 0
      ? videos.filter((v) => ![v.author_id, v.author].filter(Boolean).map((s) => s.toLowerCase()).some((k) => hiddenChannelKeys.has(k)))
      : videos;
    return (
      <div className={styles.grid}>
        {visibleVideos.map((video) => {
          const savedProg = ytProgressById.get(video.id);
          const savedSec = savedProg?.progress_sec || video.progress_sec || 0;
          const metaParts = [
            isHistoryList && savedSec > 5 ? `Riprendi da ${formatDuration(savedSec)}` : '',
            video.views_text,
            video.published_text,
          ].filter(Boolean);
          const inTargetPl = Boolean(targetPl?.videos.some((v) => v.id === video.id));
          const channelTarget = video.author_id || video.author;
          return (
            <div
              key={video.id}
              className={styles.videoCardWrap}
              onContextMenu={(e) => {
                e.preventDefault();
                setCtxMenu({ video, x: e.clientX, y: e.clientY, playlistContextId, isHistoryList });
              }}
            >
              <MediaCard
                title={video.title}
                subtitle={video.author}
                meta={metaParts.join(' · ')}
                thumbnailUrl={video.thumbnail_url}
                badgeText={video.duration_text}
                isLive={video.is_live}
                isBookmarked={savedBookmarkIds.has(`youtube:${video.id}`)}
                onOpen={() => handleOpenVideo(video, isHistoryList)}
                onToggleBookmark={() => handleToggleBookmark(video)}
              />
              <div className={styles.cardQuickRow}>
                {channelTarget ? (
                  <button
                    type="button"
                    className={styles.authorLink}
                    onClick={() => openChannelView(channelTarget)}
                    title={`Apri profilo YouTube di ${video.author || channelTarget}`}
                  >
                    {video.author || 'Apri canale'}
                  </button>
                ) : (
                  <span className={styles.dim}>YouTube</span>
                )}
                <div style={{ display: 'flex', gap: 4 }}>
                  {playlistContextId ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => togglePlaylistVideo.mutate({ playlistId: playlistContextId, video })}
                      title="Rimuovi dalla playlist"
                    >
                      <Trash2 size={11} />
                    </button>
                  ) : isHistoryList ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => {
                        clearHistory.mutate(video.id);
                        removeBackendHistory.mutate(`youtube:${video.id}`);
                      }}
                      title="Rimuovi dalla cronologia"
                    >
                      <Trash2 size={11} />
                    </button>
                  ) : targetPl ? (
                    <button
                      type="button"
                      className={styles.miniAction}
                      onClick={() => togglePlaylistVideo.mutate({ playlistId: targetPl.id, video })}
                      title={inTargetPl ? `Rimuovi da ${targetPl.name}` : `Aggiungi a ${targetPl.name}`}
                    >
                      <ListVideo size={11} />
                      {inTargetPl ? 'In playlist' : '+ Playlist'}
                    </button>
                  ) : null}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    );
  };

  const renderTopTabsBar = () => (
    <div className={styles.topTabs} role="tablist" aria-label="Tipo contenuti YouTube">
      {visibleTopTabs.map((tab) => {
        const Icon = tab.icon;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={contentTab === tab.id}
            className={`${styles.topTabBtn} ${contentTab === tab.id ? styles.topTabBtnActive : ''}`}
            onClick={() => setContentTab(tab.id)}
          >
            <Icon size={14} />
            <span>{tab.label}</span>
          </button>
        );
      })}
    </div>
  );

  const renderChannelCard = (ch: IYouTubeChannelSummary) => {
    const isSub = subscribedIds.has(ch.id);
    const metaLine = [ch.handle, ch.subscribers_text].filter(Boolean).join(' · ');
    return (
      <article key={ch.id} className={`ft-card ${styles.channelCard}`}>
        <button
          type="button"
          className={styles.channelAvatarBtn}
          onClick={() => openChannelView(ch.id || ch.name)}
          aria-label={`Apri canale ${ch.name}`}
        >
          {ch.avatar_url ? (
            <img className={styles.channelAvatar} src={ch.avatar_url} alt={ch.name} loading="lazy" />
          ) : (
            <div className={styles.channelAvatar} />
          )}
        </button>
        <div className={styles.channelInfo}>
          <button
            type="button"
            className={styles.channelNameBtn}
            onClick={() => openChannelView(ch.id || ch.name)}
          >
            {ch.name}
          </button>
          {metaLine ? <span className={styles.dim}>{metaLine}</span> : null}
          {ch.description ? (
            <span className={styles.dim} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {ch.description}
            </span>
          ) : null}
        </div>
        <button
          type="button"
          className={isSub ? 'sc-btn-secondary' : 'sc-btn-primary'}
          style={{ height: 30, padding: '0 10px', fontSize: 12 }}
          onClick={() => toggleSubscription.mutate(ch)}
        >
          {isSub ? <BellOff size={13} /> : <Bell size={13} />}
          {isSub ? 'Iscritto' : 'Iscriviti'}
        </button>
      </article>
    );
  };

  const navItems: Array<{ id: YouTubeSidebarSection; label: string; icon: typeof Flame; count?: number }> = [
    { id: 'home', label: 'Home', icon: Home },
    { id: 'trending', label: 'Esplora', icon: Flame },
    { id: 'subscriptions', label: 'Iscrizioni', icon: Tv, count: subscriptions.length },
    { id: 'playlists', label: 'Playlist', icon: ListVideo, count: playlists.length },
    { id: 'history', label: 'Cronologia', icon: Clock, count: history.length },
    { id: 'settings', label: 'Impostazioni', icon: Settings },
  ];

  const recommendedVideos = useMemo(() => {
    const pages = recommendedHomeQuery.data?.pages || [];
    const out: IYouTubeVideo[] = [];
    const seen = new Set<string>();
    for (const pg of pages) {
      for (const v of pg.videos || []) {
        if (!seen.has(v.id)) {
          seen.add(v.id);
          out.push(v);
        }
      }
    }
    return out;
  }, [recommendedHomeQuery.data?.pages]);

  const recommendedPosts = useMemo(() => {
    const pages = recommendedHomeQuery.data?.pages || [];
    const out: IYouTubePost[] = [];
    const seen = new Set<string>();
    for (const pg of pages) {
      for (const p of pg.posts || []) {
        if (!seen.has(p.id)) {
          seen.add(p.id);
          out.push(p);
        }
      }
    }
    return out;
  }, [recommendedHomeQuery.data?.pages]);

  const feedVideos = homeOrSearchQuery.data?.videos || [];
  const feedPosts = homeOrSearchQuery.data?.posts || [];
  const searchChannels =
    isGlobalSearching && 'channels' in (homeOrSearchQuery.data || {})
      ? (homeOrSearchQuery.data as { channels?: IYouTubeChannelSummary[] }).channels || []
      : [];

  const filteredHistory = useMemo(() => {
    const q = historyFilter.trim().toLowerCase();
    if (!q) return history;
    return history.filter((v) => v.title.toLowerCase().includes(q) || v.author.toLowerCase().includes(q));
  }, [history, historyFilter]);

  const channelMetaParts = useMemo(() => {
    const ch = channelQuery.data?.channel;
    if (!ch) return [];
    return [ch.handle, ch.subscribers_text, ch.video_count_text].filter(Boolean);
  }, [channelQuery.data?.channel]);

  return (
    <div className={styles.layout}>
      <aside className={styles.ytSidebar} aria-label="Menu YouTube">
        <span className={styles.ytNavTitle}>YouTube</span>
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = !activeChannelId && !isGlobalSearching && section === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`${styles.ytNavBtn} ${active ? styles.ytNavBtnActive : ''}`}
              onClick={() => {
                closeChannelView();
                if (isGlobalSearching) clearSearch();
                if (item.id === 'subscriptions') setSubsViewMode('feed');
                setSection(item.id);
              }}
            >
              <Icon size={16} />
              <span>{item.label}</span>
              {typeof item.count === 'number' && item.count > 0 ? (
                <span className={styles.ytNavCount}>{item.count}</span>
              ) : null}
            </button>
          );
        })}

        <div style={{ marginTop: 'auto', paddingTop: 12, borderTop: '1px solid var(--border-subtle-color)', display: 'flex', flexDirection: 'column', gap: 6 }}>
          {isYtAuthenticated ? (
            <>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '2px 6px',
                  fontSize: 12,
                  color: 'var(--primary-text-color)',
                }}
              >
                {ytAuth?.account_avatar ? (
                  <img
                    src={ytAuth.account_avatar}
                    alt={ytAuth?.account_name || 'Profilo YouTube'}
                    referrerPolicy="no-referrer"
                    style={{ width: 24, height: 24, borderRadius: '50%', objectFit: 'cover', flexShrink: 0 }}
                  />
                ) : (
                  <span
                    aria-hidden="true"
                    style={{
                      width: 24,
                      height: 24,
                      borderRadius: '50%',
                      background: 'var(--primary-color, #8b5cf6)',
                      color: '#fff',
                      display: 'inline-flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      fontSize: 11,
                      fontWeight: 700,
                      flexShrink: 0,
                    }}
                  >
                    {(ytAuth?.account_name || 'Y').trim().charAt(0).toUpperCase()}
                  </span>
                )}
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontWeight: 500 }}>
                  {ytAuth?.account_name || 'Account YouTube'}
                </span>
              </div>
              <button
                type="button"
                className={styles.ytNavBtn}
                onClick={() => logoutYouTube.mutate()}
                title="Disconnetti account YouTube"
              >
                <LogOut size={15} />
                <span>Disconnetti</span>
              </button>
            </>
          ) : (
            <button
              type="button"
              className="sc-btn-primary"
              style={{ height: 34, width: '100%', justifyContent: 'center', fontSize: 12.5 }}
              onClick={() => setYtAuthModalOpen(true)}
              title="Accedi con codice dispositivo (sincronizza seguiti, cronologia, commenti e like)"
            >
              <KeyRound size={14} />
              <span>Accedi con codice</span>
            </button>
          )}
        </div>
      </aside>

      <div className={styles.main}>
        {activeChannelId ? (
          <>
            <div className={styles.headerRow}>
              <button type="button" className="sc-btn-secondary" onClick={closeChannelView}>
                <ArrowLeft size={14} />
                Torna indietro
              </button>
              {renderTopTabsBar()}
            </div>

            {channelQuery.isLoading ? (
              <SkeletonGrid variant="video" count={8} />
            ) : channelQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare il profilo canale"
                detail={channelQuery.error instanceof Error ? channelQuery.error.message : 'Errore YouTube.'}
                primaryLabel="Riprova"
                onPrimary={() => channelQuery.refetch()}
              />
            ) : channelQuery.data ? (
              <>
                <section className="ft-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {channelQuery.data.channel.banner_url ? (
                    <img className={styles.channelBanner} src={channelQuery.data.channel.banner_url} alt="" />
                  ) : null}
                  <div className={styles.channelHero}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 14, minWidth: 0 }}>
                      {channelQuery.data.channel.avatar_url ? (
                        <img
                          className={styles.channelAvatarLg}
                          src={channelQuery.data.channel.avatar_url}
                          alt={channelQuery.data.channel.name}
                        />
                      ) : (
                        <div className={styles.channelAvatarLg} />
                      )}
                      <div style={{ minWidth: 0 }}>
                        <h1>{channelQuery.data.channel.name}</h1>
                        {channelMetaParts.length > 0 ? (
                          <p className={styles.dim}>{channelMetaParts.join(' · ')}</p>
                        ) : null}
                      </div>
                    </div>
                    <button
                      type="button"
                      className={subscribedIds.has(channelQuery.data.channel.id) ? 'sc-btn-secondary' : 'sc-btn-primary'}
                      onClick={() => toggleSubscription.mutate(channelQuery.data.channel)}
                    >
                      {subscribedIds.has(channelQuery.data.channel.id) ? <BellOff size={14} /> : <Bell size={14} />}
                      {subscribedIds.has(channelQuery.data.channel.id) ? 'Annulla iscrizione' : 'Iscriviti'}
                    </button>
                  </div>
                  {channelQuery.data.channel.description ? (
                    <p className={styles.channelDesc}>
                      {showFullChannelDesc || channelQuery.data.channel.description.length <= 220
                        ? channelQuery.data.channel.description
                        : `${channelQuery.data.channel.description.slice(0, 220)}…`}
                      {channelQuery.data.channel.description.length > 220 ? (
                        <button
                          type="button"
                          className="sc-btn-link"
                          style={{ marginLeft: 6 }}
                          onClick={() => setShowFullChannelDesc((v) => !v)}
                        >
                          {showFullChannelDesc ? 'Mostra meno' : 'Mostra tutto'}
                        </button>
                      ) : null}
                    </p>
                  ) : null}
                </section>

                {contentTab === 'posts'
                  ? renderPostsList(channelQuery.data.posts || [])
                  : (channelQuery.data.videos || []).length === 0 ? (
                    <ErrorCard
                      variant="empty"
                      title="Nessun contenuto in questa scheda"
                      detail="Questo canale non ha contenuti in questa sezione. Prova un'altra scheda (Video, Video brevi, Dal vivo, Post)."
                      primaryLabel="Vai a Video"
                      onPrimary={() => setContentTab('videos')}
                    />
                  ) : (
                    renderVideoGrid(channelQuery.data.videos)
                  )}
              </>
            ) : null}
          </>
        ) : !isGlobalSearching && section === 'home' ? (
          <>
            <div className={styles.headerRow}>
              <div>
                <h1>{isYtAuthenticated ? `Per te${ytAuth?.account_name ? ` · ${ytAuth.account_name}` : ''}` : 'Home'}</h1>
                <p className={styles.dim}>
                  {isYtAuthenticated
                    ? 'I video consigliati dal tuo account YouTube.'
                    : 'Video consigliati e interessanti da YouTube · Premi «Carica altri» per scoprirne sempre di nuovi.'}
                </p>
              </div>

              <div className={styles.filterControls}>
                {renderTopTabsBar()}
                <button
                  type="button"
                  className="sc-btn-secondary"
                  style={{ height: 34 }}
                  onClick={() => recommendedHomeQuery.refetch()}
                  disabled={recommendedHomeQuery.isRefetching}
                  title="Aggiorna i video consigliati"
                >
                  <RefreshCw size={14} />
                  {recommendedHomeQuery.isRefetching ? 'Aggiorno…' : 'Aggiorna'}
                </button>
              </div>
            </div>

            {recommendedHomeQuery.error && homeAuthRequired ? (
              <ErrorCard
                variant="offline"
                title="Sessione YouTube scaduta"
                detail="Accedi di nuovo per vedere la Home personalizzata del tuo account."
                primaryLabel="Riaccedi"
                onPrimary={() => {
                  setYtAuthReason('La sessione YouTube è scaduta. Accedi di nuovo per vedere la tua Home personalizzata.');
                  setYtAuthModalOpen(true);
                }}
                secondaryLabel="Riprova"
                onSecondary={() => recommendedHomeQuery.refetch()}
              />
            ) : recommendedHomeQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare la Home di YouTube"
                detail={
                  recommendedHomeQuery.error instanceof Error
                    ? recommendedHomeQuery.error.message
                    : 'Impossibile contattare YouTube.'
                }
                primaryLabel="Riprova"
                onPrimary={() => recommendedHomeQuery.refetch()}
              />
            ) : recommendedHomeQuery.isLoading ? (
              <SkeletonGrid variant="video" count={12} />
            ) : contentTab !== 'posts' && recommendedVideos.length === 0 && homeFeedEmpty ? (
              <ErrorCard
                variant="empty"
                title="Il tuo account non ha ancora video consigliati"
                detail="YouTube non ha ancora una Home personalizzata per questo account. Guarda qualche video, oppure sfoglia Esplora."
                primaryLabel="Vai a Esplora"
                onPrimary={() => setSection('trending')}
                secondaryLabel="Aggiorna"
                onSecondary={() => recommendedHomeQuery.refetch()}
              />
            ) : contentTab === 'posts' ? (
              renderPostsList(recommendedPosts)
            ) : recommendedVideos.length === 0 ? (
              <ErrorCard
                variant="empty"
                title={
                  contentTab === 'shorts'
                    ? 'Nessun video breve nella tua Home'
                    : contentTab === 'live'
                      ? 'Nessuna diretta nella tua Home'
                      : 'Nessun video trovato nella Home'
                }
                detail="Prova ad aggiornare o cambiare scheda in alto (Video, Video brevi, Dal vivo, Post)."
                primaryLabel="Aggiorna"
                onPrimary={() => recommendedHomeQuery.refetch()}
              />
            ) : (
              <>
                {renderVideoGrid(recommendedVideos)}
                {recommendedHomeQuery.hasNextPage ? (
                  <div style={{ display: 'flex', justifyContent: 'center', padding: '18px 0 8px' }}>
                    <button
                      type="button"
                      className="sc-btn-primary"
                      style={{ minWidth: 190, height: 38, justifyContent: 'center' }}
                      onClick={() => recommendedHomeQuery.fetchNextPage()}
                      disabled={recommendedHomeQuery.isFetchingNextPage}
                    >
                      <RefreshCw size={14} />
                      {recommendedHomeQuery.isFetchingNextPage ? 'Caricamento altri video…' : 'Carica altri'}
                    </button>
                  </div>
                ) : null}
              </>
            )}
          </>
        ) : isGlobalSearching || section === 'trending' ? (
          <>
            <div className={styles.headerRow}>
              <div>
                <h1>{isGlobalSearching ? `YouTube · «${committedSearch}»` : 'Esplora'}</h1>
                {!isGlobalSearching ? (
                  <p className={styles.dim}>
                    Homepage YouTube · Clicca il nome di un canale o cercalo per aprire il profilo completo.
                  </p>
                ) : null}
              </div>

              <div className={styles.filterControls}>
                {renderTopTabsBar()}
                {isGlobalSearching ? (
                  <button type="button" className="sc-btn-link" onClick={clearSearch}>
                    Pulisci ricerca
                  </button>
                ) : null}
              </div>
            </div>

            {homeOrSearchQuery.error ? (
              <ErrorCard
                variant="offline"
                title="Impossibile caricare YouTube"
                detail={
                  homeOrSearchQuery.error instanceof Error
                    ? homeOrSearchQuery.error.message
                    : 'Impossibile contattare YouTube.'
                }
                primaryLabel="Riprova"
                onPrimary={() => homeOrSearchQuery.refetch()}
              />
            ) : homeOrSearchQuery.isLoading ? (
              <SkeletonGrid variant="video" count={12} />
            ) : contentTab !== 'posts' && recommendedVideos.length === 0 && homeFeedEmpty ? (
              <ErrorCard
                variant="empty"
                title="Il tuo account non ha ancora video consigliati"
                detail="YouTube non ha ancora una Home personalizzata per questo account. Guarda qualche video, oppure sfoglia Esplora."
                primaryLabel="Vai a Esplora"
                onPrimary={() => setSection('trending')}
                secondaryLabel="Aggiorna"
                onSecondary={() => recommendedHomeQuery.refetch()}
              />
            ) : contentTab === 'posts' ? (
              renderPostsList(feedPosts)
            ) : (
              <>
                {isGlobalSearching && searchChannels.length > 0 ? (
                  <section className={styles.searchChannelsBlock}>
                    <h2 className={styles.sectionHeading}>Canali ({searchChannels.length})</h2>
                    <div className={styles.channelsGrid}>{searchChannels.map(renderChannelCard)}</div>
                  </section>
                ) : null}

                {feedVideos.length === 0 && searchChannels.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Nessun contenuto trovato"
                    detail="Prova a cambiare scheda in alto (Video, Video brevi, Dal vivo, Post) oppure cambia ricerca."
                    primaryLabel="Mostra Video"
                    onPrimary={() => setContentTab('videos')}
                  />
                ) : feedVideos.length > 0 ? (
                  <>
                    {isGlobalSearching && searchChannels.length > 0 ? (
                      <h2 className={styles.sectionHeading}>Video</h2>
                    ) : null}
                    {renderVideoGrid(feedVideos)}
                  </>
                ) : null}
              </>
            )}
          </>
        ) : section === 'subscriptions' ? (
          <>
            <div className={styles.headerRow}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <div>
                  <h1>Iscrizioni ({subscriptions.length})</h1>
                  {isYtAuthenticated ? (
                    <p className={styles.dim}>
                      Sincronizzate dal tuo account YouTube ({ytAuth?.account_name || 'Connesso'})
                    </p>
                  ) : null}
                </div>
                <div className={styles.topTabs} role="tablist" aria-label="Vista Iscrizioni">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={subsViewMode === 'feed'}
                    className={`${styles.topTabBtn} ${subsViewMode === 'feed' ? styles.topTabBtnActive : ''}`}
                    onClick={() => setSubsViewMode('feed')}
                  >
                    <Video size={14} />
                    <span>Ultimi video</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={subsViewMode === 'channels'}
                    className={`${styles.topTabBtn} ${subsViewMode === 'channels' ? styles.topTabBtnActive : ''}`}
                    onClick={() => setSubsViewMode('channels')}
                  >
                    <Tv size={14} />
                    <span>Canali seguiti</span>
                  </button>
                </div>
              </div>

              <div className={styles.filterControls}>
                {subsViewMode === 'feed' ? (
                  renderTopTabsBar()
                ) : (
                  <form
                    style={{ display: 'flex', gap: 8 }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      setChannelSearchCommitted(channelQueryInput.trim());
                    }}
                  >
                    <input
                      type="search"
                      className={styles.input}
                      value={channelQueryInput}
                      onChange={(e) => setChannelQueryInput(e.target.value)}
                      placeholder="Cerca canale YouTube (@handle o nome)…"
                      style={{ width: 270 }}
                    />
                    <button type="submit" className="sc-btn-primary" style={{ height: 34 }}>
                      <Search size={14} />
                      Cerca
                    </button>
                  </form>
                )}

                {isYtAuthenticated ? (
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={handleSyncYouTubeSubs}
                    disabled={syncAccountSubscriptions.isPending}
                    title="Aggiorna la lista dei canali seguiti dal tuo account YouTube"
                  >
                    <RefreshCw size={14} />
                    {syncAccountSubscriptions.isPending ? 'Sincronizzo…' : 'Sincronizza YouTube'}
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      className="sc-btn-primary"
                      onClick={() => setYtAuthModalOpen(true)}
                    >
                      <KeyRound size={14} />
                      Accedi con codice
                    </button>
                    {!hasSubs ? (
                      <button
                        type="button"
                        className="sc-btn-secondary"
                        onClick={handleImportFreeTube}
                        disabled={importFreeTube.isPending}
                      >
                        <Download size={14} />
                        Importa da FreeTube
                      </button>
                    ) : null}
                  </>
                )}
              </div>
            </div>

            {syncNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{syncNotice}</p> : null}
            {importNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{importNotice}</p> : null}

            {subsViewMode === 'feed' ? (
              !hasSubs && !isYtAuthenticated ? (
                <ErrorCard
                  variant="empty"
                  title="Nessuna iscrizione salvata"
                  detail="Accedi al tuo account YouTube con codice dispositivo per sincronizzare tutti i tuoi canali seguiti, oppure importa il profilo da FreeTube."
                  primaryLabel="Accedi con codice YouTube"
                  onPrimary={() => setYtAuthModalOpen(true)}
                  secondaryLabel="Importa da FreeTube"
                  onSecondary={handleImportFreeTube}
                />
              ) : subsFeedQuery.error ? (
                <ErrorCard
                  variant="offline"
                  title="Impossibile caricare il feed iscrizioni"
                  detail={subsFeedQuery.error instanceof Error ? subsFeedQuery.error.message : 'Errore YouTube.'}
                  primaryLabel="Riprova"
                  onPrimary={() => subsFeedQuery.refetch()}
                />
              ) : subsFeedQuery.isLoading ? (
                <SkeletonGrid variant="video" count={12} />
              ) : contentTab !== 'posts' && recommendedVideos.length === 0 && homeFeedEmpty ? (
              <ErrorCard
                variant="empty"
                title="Il tuo account non ha ancora video consigliati"
                detail="YouTube non ha ancora una Home personalizzata per questo account. Guarda qualche video, oppure sfoglia Esplora."
                primaryLabel="Vai a Esplora"
                onPrimary={() => setSection('trending')}
                secondaryLabel="Aggiorna"
                onSecondary={() => recommendedHomeQuery.refetch()}
              />
            ) : contentTab === 'posts' ? (
                renderPostsList(subsFeedQuery.data?.posts || [])
              ) : (subsFeedQuery.data?.videos || []).length === 0 ? (
                <ErrorCard
                  variant="empty"
                  title="Nessun contenuto recente"
                  detail="Nessun elemento trovato per questa scheda nei tuoi canali seguiti."
                  primaryLabel={isYtAuthenticated ? 'Sincronizza YouTube' : 'Vai a Video'}
                  onPrimary={() => (isYtAuthenticated ? handleSyncYouTubeSubs() : setContentTab('videos'))}
                />
              ) : (
                renderVideoGrid(subsFeedQuery.data?.videos || [])
              )
            ) : (
              <>
                {channelSearchCommitted ? (
                  <section style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <h2>Risultati canali per «{channelSearchCommitted}»</h2>
                      <button
                        type="button"
                        className="sc-btn-link"
                        onClick={() => {
                          setChannelQueryInput('');
                          setChannelSearchCommitted('');
                        }}
                      >
                        Chiudi ricerca
                      </button>
                    </div>
                    {channelSearchQuery.isLoading ? (
                      <p className={styles.dim}>Ricerca canali…</p>
                    ) : (channelSearchQuery.data?.channels || []).length === 0 ? (
                      <p className={styles.dim}>Nessun canale trovato.</p>
                    ) : (
                      <div className={styles.channelsGrid}>
                        {(channelSearchQuery.data?.channels || []).map(renderChannelCard)}
                      </div>
                    )}
                  </section>
                ) : null}

                {subscriptions.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title={
                      isYtAuthenticated
                        ? 'Nessun canale trovato sul tuo account YouTube'
                        : 'Non segui ancora nessun canale'
                    }
                    detail={
                      isYtAuthenticated
                        ? 'Premi «Sincronizza YouTube» per ricaricare i canali a cui sei iscritto su YouTube.'
                        : 'Accedi con il codice dispositivo YouTube oppure cerca un canale qui sopra.'
                    }
                    primaryLabel={isYtAuthenticated ? 'Sincronizza YouTube' : 'Accedi con codice'}
                    onPrimary={() => (isYtAuthenticated ? handleSyncYouTubeSubs() : setYtAuthModalOpen(true))}
                  />
                ) : (
                  <div className={styles.channelsGrid}>{subscriptions.map(renderChannelCard)}</div>
                )}
              </>
            )}
          </>
        ) : section === 'playlists' ? (
          <>
            <div className={styles.headerRow}>
              <h1>Playlist ({playlists.length})</h1>
              <form style={{ display: 'flex', gap: 8 }} onSubmit={handleCreatePlaylist}>
                <input
                  type="text"
                  className={styles.input}
                  value={newPlaylistName}
                  onChange={(e) => {
                    setNewPlaylistName(e.target.value);
                    if (playlistFeedback) setPlaylistFeedback('');
                  }}
                  placeholder="Nome nuova playlist…"
                  maxLength={64}
                />
                <button
                  type="submit"
                  className="sc-btn-primary"
                  style={{ height: 34 }}
                  disabled={createPlaylist.isPending}
                >
                  <Plus size={14} />
                  {createPlaylist.isPending ? 'Creo…' : 'Crea'}
                </button>
              </form>
            </div>

            {playlistFeedback ? (
              <p style={{ fontSize: 12, color: createPlaylist.isError ? 'var(--destructive-color)' : 'var(--accent-fg)' }}>
                {playlistFeedback}
              </p>
            ) : null}

            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {playlists.map((pl) => (
                <button
                  key={pl.id}
                  type="button"
                  className={`${styles.topTabBtn} ${activePlaylist?.id === pl.id ? styles.topTabBtnActive : ''}`}
                  style={{ border: '1px solid var(--border-subtle-color)' }}
                  onClick={() => setSelectedPlaylistId(pl.id)}
                >
                  <ListVideo size={13} />
                  {pl.name} ({pl.videos.length})
                </button>
              ))}
            </div>

            {activePlaylist ? (
              <>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <h2>{activePlaylist.name}</h2>
                  {playlists.length > 1 ? (
                    <button
                      type="button"
                      className="sc-btn-destructive"
                      style={{ height: 30, fontSize: 12 }}
                      onClick={() => deletePlaylist.mutate(activePlaylist.id)}
                    >
                      <Trash2 size={13} />
                      Elimina playlist
                    </button>
                  ) : null}
                </div>
                {activePlaylist.videos.length === 0 ? (
                  <ErrorCard
                    variant="empty"
                    title="Playlist vuota"
                    detail="Usa il pulsante «+ Playlist» sotto qualsiasi video YouTube per aggiungerlo qui."
                    primaryLabel="Vai a Esplora"
                    onPrimary={() => setSection('trending')}
                  />
                ) : (
                  renderVideoGrid(activePlaylist.videos, activePlaylist.id)
                )}
              </>
            ) : null}
          </>
        ) : section === 'history' ? (
          <>
            <div className={styles.headerRow}>
              <h1>Cronologia ({history.length})</h1>
              <div style={{ display: 'flex', gap: 8 }}>
                <input
                  type="search"
                  className={styles.input}
                  value={historyFilter}
                  onChange={(e) => setHistoryFilter(e.target.value)}
                  placeholder="Filtra cronologia…"
                />
                {history.length > 0 ? (
                  <button
                    type="button"
                    className="sc-btn-destructive"
                    style={{ height: 34 }}
                    onClick={() => {
                      clearHistory.mutate('');
                      clearBackendHistory.mutate('youtube');
                    }}
                  >
                    <Trash2 size={14} />
                    Svuota
                  </button>
                ) : null}
              </div>
            </div>

            {filteredHistory.length === 0 ? (
              <ErrorCard
                variant="empty"
                title="Cronologia YouTube vuota"
                detail="I video YouTube che guardi in SCENA vengono salvati automaticamente qui (e sul tuo account YouTube se sei connesso)."
                primaryLabel="Importa da FreeTube"
                onPrimary={handleImportFreeTube}
              />
            ) : (
              renderVideoGrid(filteredHistory, undefined, true)
            )}
          </>
        ) : (
          <section className={`ft-card ${styles.settingsGrid}`}>
            <h1>Impostazioni YouTube</h1>

            <div className={styles.settingRow}>
              <div>
                <strong>Account YouTube (Accesso con codice stile Twixy)</strong>
                <p className={styles.dim}>
                  {isYtAuthenticated
                    ? `Connesso come ${ytAuth?.account_name || 'Account YouTube'}${ytAuth?.account_handle ? ` (${ytAuth.account_handle})` : ''} — Seguiti, cronologia, commenti e Mi piace sincronizzati.`
                    : 'Accedi con codice dispositivo per sincronizzare i seguiti, aggiornare la cronologia su YouTube, commentare, mettere Mi piace e sbloccare i video +18.'}
                </p>
              </div>
              {isYtAuthenticated ? (
                <div style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={handleSyncYouTubeSubs}
                    disabled={syncAccountSubscriptions.isPending}
                  >
                    <RefreshCw size={14} />
                    {syncAccountSubscriptions.isPending ? 'Sincronizzo…' : 'Sincronizza seguiti'}
                  </button>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={() => logoutYouTube.mutate()}
                    disabled={logoutYouTube.isPending}
                  >
                    <LogOut size={14} />
                    Disconnetti
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => setYtAuthModalOpen(true)}
                >
                  <KeyRound size={14} />
                  Accedi con codice
                </button>
              )}
            </div>
            {syncNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{syncNotice}</p> : null}

            <div className={styles.settingRow}>
              <div>
                <strong>Importa profilo FreeTube locale</strong>
                <p className={styles.dim}>Importa iscrizioni, playlist e cronologia da %APPDATA%\FreeTube.</p>
              </div>
              <button
                type="button"
                className="sc-btn-secondary"
                onClick={handleImportFreeTube}
                disabled={importFreeTube.isPending}
              >
                <Download size={14} />
                {importFreeTube.isPending ? 'Importazione…' : 'Importa da FreeTube'}
              </button>
            </div>
            {importNotice ? <p style={{ fontSize: 12, color: 'var(--accent-fg)' }}>{importNotice}</p> : null}

            {ytSettings ? (
              <>
                <div className={styles.settingRow}>
                  <span>Regione feed / tendenze</span>
                  <select
                    className={styles.select}
                    value={ytSettings.region}
                    onChange={(e) => updateSettings.mutate({ region: e.target.value })}
                  >
                    <option value="IT">Italia (IT)</option>
                    <option value="US">Stati Uniti (US)</option>
                    <option value="GB">Regno Unito (GB)</option>
                    <option value="DE">Germania (DE)</option>
                    <option value="FR">Francia (FR)</option>
                    <option value="ES">Spagna (ES)</option>
                    <option value="JP">Giappone (JP)</option>
                  </select>
                </div>

                <div className={styles.settingRow}>
                  <span>Qualità video predefinita</span>
                  <select
                    className={styles.select}
                    value={ytSettings.defaultQuality}
                    onChange={(e) => updateSettings.mutate({ defaultQuality: e.target.value })}
                  >
                    <option value="2160">4K (2160p)</option>
                    <option value="1440">1440p</option>
                    <option value="1080">Full HD (1080p)</option>
                    <option value="720">HD (720p)</option>
                    <option value="480">480p</option>
                    <option value="360">360p</option>
                  </select>
                </div>

                <label className={styles.settingRow}>
                  <span>Riproduzione automatica (Autoplay)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.autoplay}
                    onChange={(e) => updateSettings.mutate({ autoplay: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Salva video visti nella cronologia locale</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.rememberHistory}
                    onChange={(e) => updateSettings.mutate({ rememberHistory: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Video brevi» (Shorts)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hideShorts}
                    onChange={(e) => updateSettings.mutate({ hideShorts: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Dal vivo»</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hideLive}
                    onChange={(e) => updateSettings.mutate({ hideLive: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Nascondi scheda «Post»</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.hidePosts}
                    onChange={(e) => updateSettings.mutate({ hidePosts: e.target.checked })}
                  />
                </label>

                <label className={styles.settingRow}>
                  <span>Usa sempre player embed YouTube No-Cookie (se i flussi diretti falliscono)</span>
                  <input
                    type="checkbox"
                    checked={ytSettings.useEmbedFallback}
                    onChange={(e) => updateSettings.mutate({ useEmbedFallback: e.target.checked })}
                  />
                </label>
              </>
            ) : null}

            <div className={styles.dim} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Users size={13} />
              <span>
                Iscrizioni: {subscriptions.length} · Playlist: {playlists.length} · Cronologia: {history.length}
              </span>
            </div>
          </section>
        )}
      </div>

      {actionToast ? (
        <div role="status" style={{ position: 'fixed', right: 20, bottom: dlToast ? 118 : 20, zIndex: 9400, padding: '10px 14px', borderRadius: 8, backgroundColor: 'var(--card-bg-color)', border: '1px solid var(--accent)', color: 'var(--primary-text-color)', fontSize: 12.5, boxShadow: '0 8px 24px rgba(0,0,0,0.42)', maxWidth: 380 }}>
          {actionToast}
        </div>
      ) : null}
      {dlToast ? (
        <div
          role="status"
          style={{
            position: 'fixed',
            right: 20,
            bottom: 20,
            zIndex: 9450,
            padding: '12px 14px',
            borderRadius: 10,
            backgroundColor: 'var(--card-bg-color)',
            border: `1px solid ${dlToast.status === 'error' ? 'var(--destructive-color, #ef4444)' : 'var(--accent)'}`,
            color: 'var(--primary-text-color)',
            fontSize: 12.5,
            boxShadow: '0 10px 28px rgba(0,0,0,0.48)',
            width: 360,
            maxWidth: 'calc(100vw - 40px)',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
            <strong style={{ fontSize: 12.5 }}>
              {dlToast.status === 'completed'
                ? `Download ${dlToast.format.toUpperCase()} completato`
                : dlToast.status === 'error'
                  ? `Errore download ${dlToast.format.toUpperCase()}`
                  : `Download ${dlToast.format.toUpperCase()} (${dlToast.progress || 0}%)`}
            </strong>
            <button
              type="button"
              className="sc-btn-secondary"
              style={{ height: 22, padding: '0 6px', fontSize: 11 }}
              onClick={() => {
                if (dlToast.downloadId && (dlToast.status === 'downloading' || dlToast.status === 'converting')) {
                  void window.scena?.youtube?.cancelDownload?.(dlToast.downloadId);
                }
                setDlToast(null);
              }}
              aria-label="Chiudi notifica download"
            >
              ✕
            </button>
          </div>
          <div style={{ fontSize: 12, color: dlToast.status === 'error' ? 'var(--destructive-color)' : 'var(--secondary-text-color)', wordBreak: 'break-word' }}>
            {dlToast.message}
          </div>
          {dlToast.status === 'downloading' || dlToast.status === 'converting' ? (
            <div style={{ height: 5, borderRadius: 999, backgroundColor: 'rgba(255,255,255,0.12)', overflow: 'hidden' }}>
              <div style={{ height: '100%', width: `${Math.max(4, Math.min(100, dlToast.progress || 0))}%`, backgroundColor: 'var(--accent)', transition: 'width 180ms ease' }} />
            </div>
          ) : null}
          {dlToast.status === 'completed' && dlToast.filePath ? (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="sc-btn-primary"
                style={{ height: 28, padding: '0 10px', fontSize: 12 }}
                onClick={() => void window.scena?.showItemInFolder?.(dlToast.filePath!)}
              >
                <FolderOpen size={13} />
                Apri Cartella
              </button>
              <button
                type="button"
                className="sc-btn-secondary"
                style={{ height: 28, padding: '0 10px', fontSize: 12 }}
                onClick={() => void window.scena?.openPath?.(dlToast.filePath!)}
              >
                Apri file
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
      {hiddenChannels.length > 0 && !activeChannelId ? (
        <div style={{ position: 'fixed', left: 220, bottom: 16, zIndex: 9200, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', padding: '6px 10px', borderRadius: 8, backgroundColor: 'var(--card-bg-color)', border: '1px solid var(--border-subtle-color)', fontSize: 11.5 }}>
          <span className={styles.dim}>Canali nascosti:</span>
          {hiddenChannels.map((ch) => (
            <button key={ch.key} type="button" className="sc-btn-secondary" style={{ height: 22, padding: '0 7px', fontSize: 11 }} onClick={() => handleUnhideChannel(ch.key)} title="Ripristina questo canale nel feed">
              {ch.name} ✕
            </button>
          ))}
        </div>
      ) : null}
      {ctxMenu ? (
        <YouTubeVideoContextMenu
          video={ctxMenu.video}
          x={ctxMenu.x}
          y={ctxMenu.y}
          playlists={playlists}
          isBookmarked={savedBookmarkIds.has(`youtube:${ctxMenu.video.id}`)}
          playlistContextId={ctxMenu.playlistContextId}
          isHistoryList={ctxMenu.isHistoryList}
          onClose={() => setCtxMenu(null)}
          onWatchNow={(v) => handleOpenVideo(v, Boolean(ctxMenu.isHistoryList))}
          onToggleWatchLater={(v) => {
            const wl = playlists.find((p) => p.id === 'watch-later' || p.name.toLowerCase().includes('guarda più tardi')) || playlists[0];
            if (wl) togglePlaylistVideo.mutate({ playlistId: wl.id, video: v });
          }}
          onTogglePlaylistVideo={(plId, v) => togglePlaylistVideo.mutate({ playlistId: plId, video: v })}
          onCreatePlaylistAndAdd={async (name, v) => {
            const created = await createPlaylist.mutateAsync(name);
            if (created?.playlist?.id) togglePlaylistVideo.mutate({ playlistId: created.playlist.id, video: v });
          }}
          onToggleBookmark={(v) => handleToggleBookmark(v)}
          onOpenChannel={(chTarget) => openChannelView(chTarget)}
          onCopyLink={(v) => void handleCopyVideoLink(v)}
          onDownload={(v, fmt) => void handleQuickDownload(v, fmt)}
          onHideChannel={handleHideChannel}
          onRemoveFromHistory={(v) => { clearHistory.mutate(v.id); removeBackendHistory.mutate(`youtube:${v.id}`); }}
        />
      ) : null}
      <YouTubeAuthModal
        open={ytAuthModalOpen}
        reason={ytAuthReason}
        onClose={() => {
          setYtAuthModalOpen(false);
          setYtAuthReason(undefined);
        }}
        onSuccess={() => {
          setSyncNotice('Account YouTube collegato e iscrizioni sincronizzate.');
        }}
      />
    </div>
  );
}

